"""One-prefix Finder resolver and warm transport for the existing FEX launcher."""
from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess as sp
import threading
import time
import unicodedata

SUFFIXES = {".sldprt", ".sldasm", ".slddrw"}
LIMIT_BYTES, LIMIT_FILES = 65536, 16
BRIDGE = r"C:\sw-v3\file-bridge.exe"
BAD_CHARS = frozenset('<>:"/\\|?*')
RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$", re.I | re.ASCII)


class FinderError(RuntimeError):
    pass


def private_dir(configured: str) -> Path:
    raw = Path(configured).expanduser()
    if not raw.is_absolute():
        raise FinderError("Finder state directory must be absolute")
    try:
        private = raw.lstat()
    except OSError as exc:
        raise FinderError("Create a private Finder state directory for this experiment first") from exc
    if not stat.S_ISDIR(private.st_mode) or private.st_uid != os.getuid() or stat.S_IMODE(private.st_mode) != 0o700:
        raise FinderError("Finder state directory must be owned by this user with mode 0700")
    return raw.resolve(strict=True)


class Mapping:
    def __init__(self, prefix: Path, config: dict):
        self.prefix = prefix.resolve(strict=True)
        requested = Path(config["root"]).expanduser()
        drive = config["drive"]
        if not requested.is_absolute() or not isinstance(drive, str) or not re.fullmatch(r"[a-zA-Z]", drive):
            raise FinderError("Use an explicit absolute project root and one existing drive letter")
        self.drive = drive.upper()
        if self.drive in {"C", "Z"}:
            raise FinderError("Finder must not use the system drive or Z:")
        root = requested.resolve(strict=True)
        home = Path.home().resolve()
        if (not root.is_dir() or home.is_relative_to(root) or
                root in {Path("/Users"), Path("/Volumes")}):
            raise FinderError("Finder root must be a narrow project directory, not root/home")
        self.root = root
        self.check_mount()
        self.bridge = self.prefix / "drive_c/sw-v3/file-bridge.exe"
        if not self.bridge.is_file() or self.bridge.resolve() != self.bridge:
            raise FinderError("Install the previously built guest bridge in this experimental prefix")
        endpoint = private_dir(config["state_dir"]) / ("sw-finder-" +
                    hashlib.sha256(os.fsencode(self.prefix) + b"\0" + os.fsencode(root) + drive.upper().encode("ascii")).hexdigest()[:20] + ".sock")
        if len(os.fsencode(endpoint)) >= 104:
            raise FinderError("Finder state directory path is too long for the local socket")
        self.endpoint = endpoint

    def check_mount(self):
        devices = self.prefix / "dosdevices"
        mount = devices / (self.drive.lower() + ":")
        if (devices.resolve() != devices or not mount.is_symlink() or
                mount.resolve() != self.root):
            raise FinderError("The existing drive must map exactly to the approved project root")

    def resolve(self, paths: list[str]) -> list[str]:
        if (not isinstance(paths, list) or not 1 <= len(paths) <= LIMIT_FILES or
                not all(isinstance(item, str) and item and "\0" not in item for item in paths)):
            raise FinderError("Supply 1–16 local file paths")
        self.check_mount()
        mapped = []
        for item in paths:
            raw = Path(item)
            if not raw.is_absolute() or raw.suffix.lower() not in SUFFIXES:
                raise FinderError("Choose local SOLIDWORKS parts, drawings or assemblies")
            try:
                file = raw.resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                raise FinderError("A selected file is no longer available") from exc
            if (not file.is_file() or file.suffix.lower() not in SUFFIXES or
                    not file.is_relative_to(self.root)):
                raise FinderError("A selected file falls outside the approved project folder")
            parts = file.relative_to(self.root).parts
            if any(part.endswith((" ", ".")) or RESERVED.fullmatch(part.split(".")[0].rstrip()) or
                   any(ch in BAD_CHARS or unicodedata.category(ch) in {"Cc", "Cs"} for ch in part)
                   for part in parts):
                raise FinderError("A selected path cannot be represented safely in Windows")
            path = self.drive + ":\\" + "\\".join(parts)
            if path not in mapped:
                mapped.append(path)
        # Win32 CreateProcess command lines are at most 32767 UTF-16 code units.
        if len(sp.list2cmdline(mapped).encode("utf-16-le")) // 2 > 28000:
            raise FinderError("The selected paths are too long for one CAD request")
        return mapped


def _pack(value: object) -> bytes:
    try:
        data = json.dumps(value, ensure_ascii=True).encode("ascii")
    except (TypeError, ValueError) as exc:
        raise FinderError("Invalid Finder message") from exc
    if len(data) > LIMIT_BYTES:
        raise FinderError("Finder message is too large")
    return data


def _read(sock: socket.socket):
    buf = bytearray()
    while len(buf) <= LIMIT_BYTES:
        chunk = sock.recv(min(4096, LIMIT_BYTES + 1 - len(buf)))
        if not chunk:
            break
        buf.extend(chunk)
    if len(buf) > LIMIT_BYTES:
        raise FinderError("Finder message is too large")
    try:
        return json.loads(buf)
    except (ValueError, RecursionError) as exc:
        raise FinderError("Malformed Finder message") from exc


def send_warm(mapping: Mapping, paths: list[str], wait=0.0) -> bool:
    """False only when nothing was sent. Never fall back to cold after a reply timeout."""
    data = _pack(paths)
    end = time.monotonic() + wait
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(120)
        while True:
            try:
                peer.connect(str(mapping.endpoint))
                break
            except OSError as exc:
                if exc.errno not in {errno.ENOENT, errno.ECONNREFUSED}:
                    raise FinderError("Cannot reach the current Finder-enabled CAD session") from exc
                if time.monotonic() >= end:
                    return False
                time.sleep(0.10)
        try:
            peer.sendall(data)
            peer.shutdown(socket.SHUT_WR)
            answer = _read(peer)
        except (OSError, FinderError) as exc:
            raise FinderError("The result is unknown; check the open CAD window before retrying") from exc
    if answer == {"ok": True}:
        return True
    if isinstance(answer, dict) and isinstance(answer.get("error"), str):
        raise FinderError(answer["error"])
    raise FinderError("The CAD session did not confirm the requested document")


class Server:
    """The caller must hold v0.4.0's exclusive prefix/profile lock for this lifetime."""
    def __init__(self, mapping: Mapping, dispatch):
        self.mapping, self.dispatch = mapping, dispatch
        self.sock = socket.socket(socket.AF_UNIX)
        self.stop = threading.Event()

    def __enter__(self):
        # A stale endpoint can be recovered only by the holder of the original launch lock.
        endpoint = self.mapping.endpoint
        try:
            try:
                existing = endpoint.lstat()
            except FileNotFoundError:
                pass
            else:
                if not stat.S_ISSOCK(existing.st_mode) or existing.st_uid != os.getuid():
                    raise FinderError("Refusing to replace an unexpected Finder state entry")
                with socket.socket(socket.AF_UNIX) as peer:
                    peer.settimeout(0.25)
                    try:
                        peer.connect(str(endpoint))
                    except OSError as exc:
                        if exc.errno not in {errno.ECONNREFUSED, errno.ENOENT}:
                            raise FinderError("Cannot validate previous Finder endpoint") from exc
                    else:
                        raise FinderError("An existing Finder session is already listening")
                endpoint.unlink(missing_ok=True)
            self.sock.bind(str(endpoint))
            self.identity = endpoint.lstat()
            endpoint.chmod(0o600)
            self.sock.listen(4)
            self.sock.settimeout(0.2)
            self.thread = threading.Thread(target=self._serve, name="swv3-finder-server")
            self.thread.start()
            return self
        except BaseException:
            self.sock.close()
            self._remove()
            raise

    def _remove(self):
        if not hasattr(self, "identity"):
            return
        try:
            current = self.mapping.endpoint.lstat()
            if os.path.samestat(current, self.identity):
                self.mapping.endpoint.unlink()
        except FileNotFoundError:
            pass

    def _serve(self):
        while not self.stop.is_set():
            try:
                client, _ = self.sock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with client:
                client.settimeout(2)
                try:
                    paths = self.mapping.resolve(_read(client))
                    if self.stop.is_set():
                        raise FinderError("SOLIDWORKS is closing; no file request was sent")
                    self.dispatch(paths)
                    answer = {"ok": True}
                except FinderError as exc:
                    answer = {"error": str(exc)}
                except Exception:
                    answer = {"error": "The CAD file bridge did not confirm the requested documents"}
                try:
                    client.sendall(_pack(answer))
                except OSError:
                    pass

    def __exit__(self, *_):
        self.stop.set()
        self.sock.close()
        self.thread.join()
        self._remove()


def start_cad(mapping: Mapping, wine: Path, command: list, env: dict, cwd: Path):
    # Publish listener only when caller already owns profile lock and CAD started.
    with sp.Popen(command, env=env, cwd=cwd) as cad:
        def dispatch(paths):
            if cad.poll() is not None:
                raise FinderError("SOLIDWORKS closed before it could accept the files")
            bridge_env = {key: value for key, value in env.items()
                          if not key.startswith(("COR_", "CORECLR_", "SWV3_NATIVE_OPEN_"))}
            try:
                done = sp.run([wine, BRIDGE, "open", *paths], env=bridge_env, cwd=cwd, timeout=100)
            except sp.TimeoutExpired as exc:
                raise FinderError("The open result is unknown; check the running CAD window before retrying") from exc
            if done.returncode:
                raise FinderError("SOLIDWORKS did not confirm all selected files")
        try:
            with Server(mapping, dispatch):
                return cad.wait()
        except FinderError as exc:
            # Do not let an optional transport failure force a running CAD to quit.
            print(f"Finder warm routing unavailable for this session: {exc}", flush=True)
            return cad.wait()
        except OSError:
            print("Finder warm routing could not be started", flush=True)
            return cad.wait()
