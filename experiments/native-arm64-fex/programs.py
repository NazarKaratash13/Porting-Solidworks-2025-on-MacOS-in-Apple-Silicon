#!/usr/bin/env python3
"""The program manager of the Mac launcher: installed versions, new installations, moving files.

    programs.py scan PREFIX...
    programs.py install --config CONFIG.json --release DIR --cache DIR --prefix NEW --installer SETUP.exe [--from PREFIX]
    programs.py toolbox --config CONFIG.json --release DIR --cache DIR --prefix PREFIX KIT
    programs.py move --config CONFIG.json SOURCE FOLDER [--name NAME] [--keep-old]
    programs.py restore --config CONFIG.json OLD
    programs.py discard --config CONFIG.json OLD
    programs.py recover --config CONFIG.json
    programs.py prepare --config CONFIG.json --release DIR --cache DIR --prefix PREFIX [--plan | --undo]

Every command prints one JSON object per line; the last one holds "finished" or "error". Nothing is
downloaded: `install` runs an installer the user got from SOLIDWORKS, in a prefix of its own, and `toolbox`
unpacks the Toolbox models of such an installation kit."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, suppress
import errno
import fcntl
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import struct
import subprocess as sp
import sys
import tempfile
import time
import unicodedata
import zipfile

from launcher_runtime import write_json
import native_images
from product import EXECUTABLE, Product, YEARS
from windows_image import Image

VERSION_RESOURCE = 16
MOVING = "moving"
MOVED = "moved"  # folders left at their old place by `move --keep-old`: [{"from", "to", "id"}]
INSTALL_SPACE = 25 << 30  # the installer's files and the installation
PREPARE_SPACE = 2 << 30  # native images take a few hundred megabytes
PREPARED = ".port-native-images.json"  # in the prefix: what `prepare` has compiled and what it could not
COMPILE_TIMEOUT = 600
WORKER, WORKER_TIMEOUT = "mscorsvw.exe", 60  # ngen's workers can stay behind and keep Wine running
SERVER_STOP_TIMEOUT = 20  # pinned wineserver -k normally waits at most about 10.5 seconds
# Wine's settings in the prefix the port is tested with: sharp text and lines on Retina displays, and no
# Windows dialog offering Wine's own .NET and browser while the prefix is made.
NEW_PREFIX = (
    "[HKEY_CURRENT_USER\\Software\\Wine\\Mac Driver]", '"RetinaMode"="y"', "",
    "[HKEY_CURRENT_USER\\Control Panel\\Desktop]", '"LogPixels"=dword:000000c0', "",
    "[HKEY_CURRENT_USER\\Software\\Wine\\Fonts]", '"LogPixels"=dword:000000c0', "",
)
TOOLBOX_DATA = r"C:\SOLIDWORKS Data"
TOOLBOX_INDEX = "ToolboxFiles.index"
# The add-in of the Toolbox tree in the Design Library, as "Start Up" in Tools > Add-Ins records it.
TOOLBOX_START = (r"[HKEY_CURRENT_USER\Software\SolidWorks\Startup\Applications\SOLIDWORKS Toolbox Browser]",
                 '@="{ED783340-D5DB-11d4-BD5A-00C04F019809}"', "")


class Problem(Exception):
    """A refusal the launcher has a translated text for: `code`, with what it is about."""

    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.code, self.detail = code, detail


def tell(**message):
    print(json.dumps(message), flush=True)


# Installed versions

def file_version(path):
    """(major, minor, build, revision) of a Windows module."""
    with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for _, offset, size in Image(data).resource(VERSION_RESOURCE):
            block = data[offset:offset + size]
            fixed = block.find(struct.pack("<I", 0xFEEF04BD))
            if fixed >= 0:
                high, low = struct.unpack_from("<II", block, fixed + 8)
                return high >> 16, high & 0xFFFF, low >> 16, low & 0xFFFF
    return None


def release_year(version):
    """SOLIDWORKS 2025 is version 33 of the program."""
    return version[0] + 1992 if version and version[0] + 1992 in YEARS else None


def installed(prefix):
    """The SOLIDWORKS versions in a prefix, newest first."""
    programs = Path(prefix) / "drive_c/Program Files"
    found = {}
    for pattern in (EXECUTABLE, "*/" + EXECUTABLE, "*/*/" + EXECUTABLE):
        for path in programs.glob(pattern):
            try:
                version = file_version(path)
            except (OSError, ValueError, struct.error):
                continue
            year = release_year(version)
            if year:
                found[path] = {"year": year, "version": ".".join(map(str, version[:2])),
                               "program": path.relative_to(prefix).as_posix()}
    return sorted(found.values(), key=lambda item: (-item["year"], item["program"]))


# Locks

def entries(config):
    """The configurations of all installed programs: the main one and `programs`."""
    return [config, *(item for item in config.get("programs", []) if isinstance(item, dict))]


def lock_path(entry):
    return Path(entry["lock"]).expanduser() if entry.get("lock") else Path(entry["prefix"]).expanduser() / ".swv3-fex.lock"


def prefix_lock_paths(config, prefix):
    """All configured launch locks for this prefix, plus the default lock.

    Canonicalize parent directories and reject hard-linked lock names to avoid
    taking the same flock twice. Do not follow the final component: lock()
    rejects symlinks.
    """
    place = os.path.realpath(os.path.expanduser(str(prefix)))
    paths = [Path(place) / ".swv3-fex.lock"]
    for entry in entries(config):
        value = entry.get("prefix")
        if value and os.path.realpath(os.path.expanduser(str(value))) == place:
            paths.append(lock_path(entry))
    canonical = sorted({path.parent.resolve() / path.name for path in paths}, key=os.fspath)
    result, identities = [], set()
    for path in canonical:
        try:
            info = path.lstat()
        except FileNotFoundError:
            info = None
        if info and stat.S_ISREG(info.st_mode):
            identity = (info.st_dev, info.st_ino)
            if identity in identities:
                raise RuntimeError(f"Multiple lock paths refer to the same file: {path}")
            identities.add(identity)
        result.append(path)
    return result


def idle_lock(path):
    """Hold a prefix's launch lock (launch.py), so that nothing starts in it."""
    try:
        file = os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "w")
    except FileNotFoundError:
        return None  # its folder is gone: nothing can run there
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        raise Problem("busy") from None
    return file


# Moving

def inside(path, folder):
    return path == folder or folder in path.parents


def rewritten(value, source, target):
    """The configuration with every path in `source` led to `target`."""
    if isinstance(value, dict):
        return {key: rewritten(item, source, target) for key, item in value.items()}
    if isinstance(value, list):
        return [rewritten(item, source, target) for item in value]
    if isinstance(value, str) and value.startswith("/"):
        for path in Path(value), Path(os.path.realpath(value)):
            if inside(path, source):
                return str(target / path.relative_to(source))
    return value


def walk(root):
    """Every item in a folder: (relative path, lstat)."""
    stack = [root]
    while stack:
        with os.scandir(stack.pop()) as items:
            for item in items:
                state = item.stat(follow_symlinks=False)
                yield os.path.relpath(item.path, root), state
                if stat.S_ISDIR(state.st_mode):
                    stack.append(item.path)


def contents(path):
    """SHA-256 of a file as it is on the disk, not in the cache the copy has just filled."""
    with open(path, "rb", buffering=0) as file:
        fcntl.fcntl(file, fcntl.F_NOCACHE, 1)
        return hashlib.file_digest(file, "sha256").digest()


def described(root):
    """What has to be the same in a copy. Finder's .DS_Store files may change at any time, and an HFS+
    disk spells accented names its own way."""
    items = {}
    for name, state in walk(root):
        if os.path.basename(name) == ".DS_Store":
            continue
        name = unicodedata.normalize("NFC", name)
        kind = stat.S_IFMT(state.st_mode)
        if kind == stat.S_IFLNK:
            items[name] = (kind, os.readlink(os.path.join(root, name)))
        elif kind == stat.S_IFREG:
            items[name] = (kind, stat.S_IMODE(state.st_mode), state.st_size)
        elif kind == stat.S_IFDIR:
            items[name] = (kind, stat.S_IMODE(state.st_mode))
        # A socket or a pipe has no content: ditto leaves it out and Wine makes it again.
    return items


def verify(source, target):
    """Compare a finished copy with its source, file by file."""
    items = described(source)
    if items != described(target):
        raise Problem("verify")
    files = [name for name, item in items.items() if item[0] == stat.S_IFREG]
    total, done, told = sum(items[name][2] for name in files), 0, 0.0

    def equal(name):
        return name, contents(os.path.join(source, name)) == contents(os.path.join(target, name))

    with ThreadPoolExecutor(4) as pool:
        for name, same in pool.map(equal, files):
            if not same:
                raise Problem("verify", name)
            done += items[name][2]
            if time.monotonic() - told > 0.25:
                told = time.monotonic()
                tell(stage="verify", bytes=done, total=total)


def copy(source, target):
    """ditto keeps links, permissions, extended attributes and signatures."""
    total = sum(state.st_size for _, state in walk(source) if stat.S_ISREG(state.st_mode))
    done, told = 0, 0.0
    with sp.Popen(["/usr/bin/ditto", "-V", source, target], stdout=sp.DEVNULL, stderr=sp.PIPE,
                  text=True, errors="replace") as process:
        try:
            for line in process.stderr:
                size = re.search(r"(\d+) bytes", line)
                done += int(size[1]) if size else 0
                if time.monotonic() - told > 0.25:
                    told = time.monotonic()
                    tell(stage="copy", bytes=min(done, total), total=total)
        except BaseException:
            process.kill()
            raise
    if process.returncode:
        raise Problem("copy")


def relink(root, source, target):
    """Lead the absolute links that pointed into the moved folder to its new place."""
    changed = []
    for name, state in walk(root):
        if stat.S_ISLNK(state.st_mode):
            path = Path(root) / name
            link = Path(os.readlink(path))
            if link.is_absolute() and inside(link, source):
                path.unlink()
                path.symlink_to(target / link.relative_to(source))
                changed.append(path)
    return changed


def check_destination(source, folder, target):
    if not source.exists():
        raise Problem("missing", str(source))
    if not folder.is_dir():
        raise Problem("missing", str(folder))
    if target.exists() or target.is_symlink():
        raise Problem("exists", str(target))
    if inside(folder, source):
        raise Problem("inside", str(folder))
    synced = Path.home() / "Library/Mobile Documents", Path.home() / "Library/CloudStorage"
    if inside(folder, Path("/Applications")) or any(inside(folder, place) for place in synced):
        raise Problem("place", str(folder))  # launch.py refuses one, iCloud would take files away
    try:
        # What a prefix needs of its disk: links, permissions, and names that differ only in their script.
        with tempfile.TemporaryDirectory(prefix=".solidworks-check-", dir=folder) as temp:
            probe = Path(temp) / "probe"
            probe.write_bytes(b"")
            probe.chmod(0o700)
            (Path(temp) / "link").symlink_to("probe")
            (Path(temp) / "hard").hardlink_to(probe)
            private = stat.S_IMODE(probe.stat().st_mode) == 0o700
    except OSError as error:
        raise Problem("disk" if error.errno in (errno.ENOTSUP, errno.EPERM, errno.EINVAL) else "write",
                      str(folder)) from None
    if not private:
        raise Problem("disk", str(folder))
    if source.stat().st_dev != folder.stat().st_dev:
        needed = sum(state.st_blocks * 512 for _, state in walk(source))
        if shutil.disk_usage(folder).free < needed + (1 << 30):
            raise Problem("space", str(needed + (1 << 30)))


def lock_programs(stack, config):
    """Hold the locks of all installed programs: none runs, and none starts meanwhile."""
    # A lock may lie in the folder that moves, so it is held through its file, not its name.
    paths = set()
    for entry in entries(config):
        if entry.get("prefix"):
            paths.update(prefix_lock_paths(config, entry["prefix"]))
    for path in paths:
        held = idle_lock(path)
        if held:
            stack.enter_context(held)


def redirected(config, source, target, kept=()):
    """The configuration led from `source` to `target`, with `kept` added to the old folders that remain."""
    old = config.get(MOVED, [])
    changed = rewritten({key: value for key, value in config.items() if key != MOVED}, source, target)
    # Only where a folder has gone to follows this move; its old place stays what it is.
    old = [item | {"to": rewritten(item["to"], source, target)} for item in old]
    if old or kept:
        changed[MOVED] = [*old, *kept]
    return changed


def kept_folder(path, target):
    return {"from": str(path), "to": str(target), "id": path.stat().st_ino}


def move(config_path, source, folder, name=None, keep_old=False):
    """Move a folder of the installation and lead the launcher's configuration to it.

    On the same disk it is renamed. To another disk it is copied and compared, and the old folder goes
    only after the configuration names the new one; until then everything works from the old place.
    With `keep_old` it does not go at all: `restore` returns to it, `discard` deletes it."""
    source, folder = Path(source).resolve(strict=True), Path(folder).resolve(strict=True)
    target = folder / (name or source.name)
    with ExitStack() as stack:
        config = json.loads(config_path.read_text())
        lock_programs(stack, config)
        check_destination(source, folder, target)
        copied = source.stat().st_dev != folder.stat().st_dev
        changed = redirected(config, source, target,
                             [kept_folder(source, target)] if copied and keep_old else [])
        record = {"from": str(source), "to": str(target)}
        write_json(config_path, config | {MOVING: record})
        try:
            if not copied:
                source.rename(target)
                relink(target, source, target)
            else:
                partial = folder / f".{target.name}.partial"
                if partial.exists():
                    shutil.rmtree(partial)  # of a move that was cut off
                try:
                    copy(source, partial)
                    verify(source, partial)
                    relink(partial, source, target)
                    partial.rename(target)
                except BaseException:
                    shutil.rmtree(partial, ignore_errors=True)
                    raise
            write_json(config_path, changed)
        except BaseException:
            if source.exists():
                shutil.rmtree(target, ignore_errors=True)  # the copy: there was nothing at that place
            elif target.exists():
                target.rename(source)
                relink(source, target, source)
            write_json(config_path, config)
            raise
        if source.exists() and not keep_old:
            tell(stage="clean")
            try:
                shutil.rmtree(source, ignore_errors=True)
            except KeyboardInterrupt:
                pass  # the move is complete; what is left of the old folder is reported
    left = str(source) if source.exists() else None
    tell(finished=True, path=str(target), left=left)


def kept(config, old):
    """The record of the folder `old` that a move left behind."""
    for record in config.get(MOVED, []):
        if record["from"] == str(old):
            return record
    raise Problem("missing", str(old))


def present(path, inode=None):
    """A real folder at `path`, and the one that was recorded, not another put there since."""
    try:
        state = path.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(state.st_mode) and inode in (None, state.st_ino)


def lock_left(stack, config, folder):
    """Hold the lock of a prefix that no configuration names any more. Other folders have none: a lock
    file inside the Wine bundle would break its signature."""
    if (folder / "system.reg").is_file():
        for path in prefix_lock_paths(config, folder):
            held = idle_lock(path)
            if held:
                stack.enter_context(held)


def restore(config_path, old):
    """Go back to the folder a move has left at its old place. The copy stays and becomes the one left over."""
    with ExitStack() as stack:
        config = json.loads(config_path.read_text())
        record = kept(config, old)
        source, target = Path(record["from"]), Path(record["to"])
        if not present(source, record.get("id")):
            raise Problem("missing", str(source))
        lock_programs(stack, config)
        lock_left(stack, config, source)
        config[MOVED] = [item for item in config[MOVED] if item is not record]
        # A copy on a disk that is not connected cannot be deleted from here: it is not kept track of.
        copy_left = [kept_folder(target, source)] if present(target) else []
        changed = redirected(config, target, source, copy_left)
        if not changed.get(MOVED):
            changed.pop(MOVED, None)
        write_json(config_path, changed)
    tell(finished=True, path=str(source), left=str(target) if copy_left else None)


def uses(value, folder):
    """Whether any path of a configuration lies in `folder`."""
    if isinstance(value, dict):
        return any(uses(item, folder) for item in value.values())
    if isinstance(value, list):
        return any(uses(item, folder) for item in value)
    return isinstance(value, str) and value.startswith("/") and any(
        inside(path, folder) for path in (Path(value), Path(os.path.realpath(value))))


def discard(config_path, old):
    """Delete the folder a move has left at its old place, which the user has confirmed."""
    with ExitStack() as stack:
        config = json.loads(config_path.read_text())
        record = kept(config, old)
        source, target = Path(record["from"]), Path(record["to"])
        rest = {key: value for key, value in config.items() if key != MOVED}
        others = [item for item in config[MOVED] if item is not record]
        if present(source, record.get("id")):
            if not present(target):
                raise Problem("missing", str(target))  # the only copy at hand is the old one
            if uses(rest, source) or uses([item["to"] for item in others], source) or inside(target, source):
                raise Problem("inside", str(source))
            lock_programs(stack, config)
            lock_left(stack, config, source)
            tell(stage="clean")
            shutil.rmtree(source, ignore_errors=True)
        # Something else at that place is not ours to delete: only the record goes.
        if not present(source, record.get("id")):
            write_json(config_path, rest | ({MOVED: others} if others else {}))
    left = present(source, record.get("id"))
    tell(finished=True, path=str(target), left=str(source) if left else None)


def recover(config_path):
    """Finish a move that was interrupted between the folder and the configuration."""
    config = json.loads(config_path.read_text())
    record = config.pop(MOVING, None)
    if record:
        source, target = Path(record["from"]), Path(record["to"])
        if target.exists() and not source.exists():
            relink(target, source, target)
            config = redirected(config, source, target)
        elif target.exists():
            # The compared copy was in place and only the configuration was missing.
            config = redirected(config, source, target, [kept_folder(source, target)])
        else:
            shutil.rmtree(target.with_name(f".{target.name}.partial"), ignore_errors=True)
        write_json(config_path, config)
    tell(finished=True)


# Installing

def copy_setup(source, target):
    """An installed setup with its Windows components (.NET, Visual C++, fonts) for another version.

    On the same APFS disk the copy shares its blocks with the original and takes no space."""
    try:
        if sp.run(["/bin/cp", "-c", "-R", "-p", source, target], stderr=sp.DEVNULL).returncode:
            shutil.rmtree(target, ignore_errors=True)
            copy(source, target)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    relink(target, source, target)
    for drive in (target / "dosdevices").iterdir():
        if drive.name != "c:":
            drive.unlink()
    for name in (".swv3-fex-session.json", ".swv3-fex.lock"):
        (target / name).unlink(missing_ok=True)


# Which fixes each kind of program runs with. SOLIDWORKS has its own launcher (launch.py: the compatibility
# win32u, its registry profile, the COM, menu and key bridges), ANSYS Student its runner (ansys_student.py).
# Every other Windows program gets the generic profile (docs/PROFILES.md): the fixes that belong to Wine
# itself (the window-tree cache, execute-memory tracking, the surface flush) and CADMetalGL for OpenGL,
# without anything that is specific to SOLIDWORKS. A product-specific profile is one more dictionary here.
GENERIC_PROFILE = {"CADNATIVEUI_TRANSACTIONS": "1", "CADNATIVEUI_MAC_COMMIT": "1",
                   "CADNATIVEUI_WINDOW_TREE_CACHE": "1", "CADNATIVEUI_EXEC_TRACKING": "1",
                   "CADNATIVEUI_FLUSH_TRYLOCK": "1"}
GENERIC_OVERRIDES = "concrt140=n,b;winedbg.exe=d;opengl32=n,b;cadmetalgl=n,b"


class Wine:
    """The Wine tree of the release, checked as for a session, in a prefix."""

    def __init__(self, cfg, release, cache, prefix, *, overlay=None, locale=None):
        """`overlay` (the CADMetalGL files) selects the generic profile: the program runs with the
        Wine-level fixes and the graphics, without what is specific to SOLIDWORKS. Without it the session is
        the installer's, which has the SOLIDWORKS compatibility win32u."""
        from launch import FLAGS, release_runtime

        runtime = Path(cfg["runtime_app"]).expanduser().resolve(strict=True) / "Contents"
        self.wine, _, _ = release_runtime(release, runtime, cache)
        self.server = self.wine.with_name("wineserver")
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("WINE", "FEX", "DYLD_", "CADNATIVEUI_", "CADMETALGL_", "SWV3_WMGL_", "COR_", "CORECLR_"))}
        self.env.update(WINEPREFIX=str(prefix), WINESERVER=str(self.server), WINEDEBUG="-all,err+all")
        if locale:
            # Wine takes the language of the guest (installers, program menus) from these.
            self.env.update(LANG=f"{locale}.UTF-8", LC_ALL=f"{locale}.UTF-8")
        if overlay is None:
            self.env.update(CADNATIVEUI_SW_COMPAT="1", CADNATIVEUI_MAC_COMMIT="1")
        else:
            self.env.update(FLAGS)
            self.env.update(GENERIC_PROFILE, WINEDLLPATH=str(overlay), WINEDLLOVERRIDES=GENERIC_OVERRIDES)

    def run(self, *command, **options):
        options.setdefault("cwd", self.env["WINEPREFIX"])
        return sp.run([self.wine, *command], env=self.env, stdout=sys.stderr,
                      stderr=sys.stderr, **options)

    def wait(self, timeout=None):
        sp.run([self.server, "-w"], env=self.env, check=True, timeout=timeout)

    def stop(self):
        try:
            result = sp.run([self.server, "-k"], env=self.env, stderr=sp.PIPE, text=True, errors="replace",
                            timeout=SERVER_STOP_TIMEOUT)
        except sp.TimeoutExpired as error:
            if error.stderr:
                output = error.stderr.decode(errors="replace") if isinstance(error.stderr, bytes) else error.stderr
                sys.stderr.write(output)
            raise
        if result.stderr:
            sys.stderr.write(result.stderr)
        # Wine returns 1 with no diagnostic when the server is absent, but 1
        # can also mean failure; a diagnostic makes the latter explicit.
        if result.returncode not in (0, 1) or (result.returncode == 1 and result.stderr):
            raise Problem("failed", f"wineserver stop exited with status {result.returncode}")

    def import_registry(self, lines):
        with tempfile.NamedTemporaryFile("w", suffix=".reg", prefix=".setup-", encoding="ascii", newline="\r\n",
                                         dir=Path(self.env["WINEPREFIX"]) / "drive_c") as file:
            file.write("\n".join(("REGEDIT4", "", *lines, "")))
            file.flush()
            self.run("reg", "import", "C:\\" + Path(file.name).name, check=True)
        self.wait(300)


@contextmanager
def installer_drive(drives, folder, preserve=None):
    """Reserve an unused DOS letter without replacing Wine's mounted devices.

    A raw-device link such as d:: can make mountmgr restore d: when Wine
    starts. Both names must therefore be vacant. H is reserved for the home
    mapping made by install; Z is reserved for Wine's Unix root mapping.
    """
    for letter in "defgijklmnopqrstuvwxy":
        path, device = drives / (letter + ":"), drives / (letter + "::")
        if os.path.lexists(device):
            continue
        try:
            path.symlink_to(folder, target_is_directory=True)
        except FileExistsError:
            continue
        if os.path.lexists(device):
            if path.is_symlink() and os.readlink(path) == str(folder):
                path.unlink()
            continue
        try:
            yield letter.upper() + ":"
        finally:
            # Do not remove a mapping that Wine or another actor replaced.
            if (not preserve or not preserve()) and path.is_symlink() and os.readlink(path) == str(folder):
                path.unlink()
        return
    raise Problem("failed", "No free Windows drive letter for the installer")


@contextmanager
def temporarily_unmap(path, preserve=None):
    """Hide a symlink during a session and restore it without clobbering changes."""
    original = None
    if path.is_symlink():
        original = os.readlink(path)
        path.unlink()
    elif os.path.lexists(path):
        raise Problem("failed", f"Cannot temporarily unmap {path}: not a symlink")
    try:
        yield
    finally:
        if original is not None and (not preserve or not preserve()):
            try:
                path.symlink_to(original, target_is_directory=True)
            except FileExistsError:
                if not path.is_symlink() or os.readlink(path) != original:
                    raise Problem("failed", f"Cannot restore {path}: mapping changed")


def owner(cfg, prefix):
    """The configuration of the program in a prefix."""
    place = os.path.realpath(prefix)
    return next((entry for entry in entries(cfg) if entry.get("prefix") and os.path.realpath(entry["prefix"]) == place),
                {"prefix": str(prefix)})


def protect_profile_folders(prefix):
    """Wine creates links from Desktop/Documents/etc. to the Mac during wineboot."""
    users = prefix / "drive_c/users"
    folders = ("Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos", "Templates")
    if not users.is_dir() or users.is_symlink():
        raise Problem("failed", "Wine did not create an isolated Windows profile.")
    for profile in users.iterdir():
        if profile.is_symlink() or not profile.is_dir():
            continue
        for name in folders:
            folder = profile / name
            if folder.is_symlink() and not folder.resolve().is_relative_to(prefix):
                folder.unlink()
                folder.mkdir()


def locale_name(text):
    """A Wine locale such as ru_RU (the value goes into LANG, so nothing else is accepted)."""
    if not re.fullmatch(r"[a-z]{2,3}_[A-Z]{2}", text):
        raise argparse.ArgumentTypeError(f"not a locale: {text!r}")
    return text


def install(cfg, release, cache, prefix, installer, source=None, *, new_prefix=False, kit_year=None, locale=None):
    """Run an installer in a new prefix (or again in one that was made earlier)."""
    from launch import lock, mapped_drive

    installer = installer.resolve(strict=True)
    prefix = prefix.parent.resolve() / prefix.name
    if new_prefix:
        for directory in prefix.parents:
            if (directory / "system.reg").is_file() and (directory / "drive_c").is_dir():
                raise Problem("inside", "Choose a location outside other Wine prefixes.")
        if prefix == installer.parent or installer.is_relative_to(prefix):
            raise Problem("inside", "Choose a location outside the installer media.")
    session = Wine(cfg, release, cache, prefix, **({"locale": locale} if locale else {}))
    run, env = session.run, session.env

    fresh = not prefix.exists()
    prefix.parent.mkdir(parents=True, exist_ok=True)
    if fresh and shutil.disk_usage(prefix.parent).free < INSTALL_SPACE:
        raise Problem("space", str(INSTALL_SPACE))
    if new_prefix and source:
        raise Problem("inside", "A clean installation must use a fresh Windows environment.")
    if new_prefix and not fresh:
        raise Problem("exists", str(prefix))
    with ExitStack() as stack:
        if new_prefix:
            # mkdir is the reservation. A concurrent setup or dangling link cannot
            # turn this request into changes to an existing installation.
            try:
                prefix.mkdir()
            except FileExistsError as error:
                raise Problem("exists", str(prefix)) from error
        if fresh and source:
            source = source.resolve(strict=True)
            with ExitStack() as source_locks:
                for path in prefix_lock_paths(cfg, source):
                    held = idle_lock(path)
                    if held:
                        source_locks.enter_context(held)
                tell(stage="components")
                copy_setup(source, prefix)
        prefix.mkdir(exist_ok=True)
        prefix = prefix.resolve()
        env["WINEPREFIX"] = str(prefix)
        for path in prefix_lock_paths(cfg, prefix):
            stack.enter_context(lock(path))
        mappings = stack.enter_context(ExitStack())
        retain_mappings = False
        def preserve_mappings():
            return retain_mappings
        def stop_before_unmapping():
            nonlocal retain_mappings
            try:
                session.stop()
            except KeyboardInterrupt as error:
                retain_mappings = True
                raise Problem("failed", f"Wine shutdown was interrupted; any temporary drive mappings were retained "
                              f"in {prefix}") from error
            except BaseException:
                # The children may still be using these links. Keep them intact.
                retain_mappings = True
                raise
        stack.callback(stop_before_unmapping)
        tell(stage="prefix")
        if not (prefix / "system.reg").is_file():
            # mscoree and mshtml off: Wine offers to download its own .NET and browser while it makes a prefix.
            env["WINEDLLOVERRIDES"] = "mscoree=;mshtml="
            run("wineboot", "--init", check=True)
            session.wait(300)
            del env["WINEDLLOVERRIDES"]
        session.import_registry(NEW_PREFIX)
        drives = prefix / "dosdevices"
        mappings.enter_context(temporarily_unmap(drives / "z:", preserve_mappings))
        if new_prefix:
            protect_profile_folders(prefix)
        else:
            if os.path.lexists(drives / "h::"):
                raise Problem("failed", "The H: drive is assigned to a device")
            mappings.enter_context(mapped_drive(prefix, "h", Path.home(), preserve=preserve_mappings))
        if new_prefix and kit_year == 2025:
            from setup_webview import prepare
            tell(stage="webView")
            try:
                prepare(session, prefix, cache / "prerequisites")
            except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
                raise Problem("webViewPrerequisite", str(error)) from error
        drive = mappings.enter_context(installer_drive(drives, installer.parent, preserve_mappings))
        before = installed(prefix)
        tell(stage="installer")
        guest = drive + "\\" + installer.name
        command = (guest,) if installer.suffix.lower() == ".exe" else ("msiexec", "/i", guest)
        result = run(*command, cwd=installer.parent).returncode
        session.wait()  # the installer goes on in processes of its own
        if kit_year is not None:
            from setup_media import vendor_failure
            if (result or not any(item["year"] == kit_year for item in installed(prefix))) and (failure := vendor_failure(prefix)):
                raise Problem(*failure)
        if result:
            raise Problem("failed", f"Installer process returned status {result}; installation is unverified. "
                          "Windows exit codes may be truncated; inspect the installer log before retrying.")
    programs = installed(prefix)
    new = [item for item in programs if item not in before]
    tell(finished=True, prefix=str(prefix), programs=programs, status=result, new=new)


def run_program(cfg, release, cache, overlay, prefix, program, locale=None):
    """Start a Windows program of the user's with the generic profile and wait until it and everything it
    started has gone. A program inside the prefix's drive C is started where it is; any other is started from
    its folder, which gets a drive letter of its own for as long as it runs (never the whole Mac)."""
    from launch import lock, verify_overlay

    program = program.resolve(strict=True)
    prefix = prefix.resolve(strict=True)
    if program.suffix.lower() != ".exe" or not program.is_file():
        raise Problem("program", str(program))
    if not (prefix / "system.reg").is_file() or not (prefix / "drive_c").is_dir():
        raise Problem("prefix", str(prefix))
    verify_overlay(overlay)
    session = Wine(cfg, release, cache, prefix, overlay=overlay.resolve(strict=True),
                   **({"locale": locale} if locale else {}))
    drive_c = prefix / "drive_c"
    with ExitStack() as stack:
        for path in prefix_lock_paths(cfg, prefix):
            stack.enter_context(lock(path))
        if program.is_relative_to(drive_c):
            guest = "C:\\" + "\\".join(program.relative_to(drive_c).parts)
        else:
            letter = stack.enter_context(installer_drive(prefix / "dosdevices", program.parent))
            guest = letter + "\\" + program.name
        tell(stage="running")
        try:
            status = session.run(guest, cwd=program.parent).returncode
            session.wait()  # the program goes on in processes of its own
        except BaseException:
            session.stop()
            raise
    tell(finished=True, status=status)


# Toolbox

def toolbox_kit(source, year):
    """The Toolbox archives in an installation kit: the folder of the kit, the Toolbox folder in it, or the
    folder the kits were downloaded to."""
    found, other = [], None
    for folder in (source / "Toolbox", source, *sorted(source.glob("*/Toolbox"))):
        archives = [path for path in sorted(folder.glob("*.zip")) if zipfile.is_zipfile(path)]
        if not archives:
            continue
        release = None
        for note in folder.parent.glob("CheckFile_Toolbox_*.dat"):  # UTF-16: Release = 20250-40500-110
            match = re.search(r"Release\s*=\s*(20\d\d)", note.read_bytes().decode("utf-16", "replace"))
            release = int(match[1]) if match else None
            break
        if release in (year, None):
            found.append((folder, archives))
        else:
            other = release
    if found:
        return found[0]
    raise Problem("toolboxYear", f"SOLIDWORKS {other}") if other else Problem("toolboxKit", str(source))


def toolbox_data(prefix, product):
    """The Toolbox folder SOLIDWORKS is set to, and whether its setting names it. The installer running in Wine
    may write a relative path, which the Toolbox does not find."""
    section = re.escape(f"[Software\\\\SolidWorks\\\\SOLIDWORKS {product.year}\\\\General]")
    registry = prefix / "user.reg"
    text = registry.read_text("utf-8", "replace") if registry.exists() else ""
    body = re.search(section + r"[^\n]*\n((?:[^\[\n][^\n]*\n)*)", text, re.IGNORECASE)
    value = re.search(r'^"Toolbox Data Location"="(.*)"$', body[1], re.MULTILINE | re.IGNORECASE) if body else None
    guest = value[1].replace("\\\\", "\\") if value else ""
    named = re.fullmatch(r"[A-Za-z]:\\[^\0]+", guest) is not None
    guest = guest if named else TOOLBOX_DATA
    root = prefix / "dosdevices" / guest[:2].lower()
    return root.resolve().joinpath(*(part for part in guest[2:].split("\\") if part)), named


def toolbox_ready(prefix, program):
    """Whether an installed version has Toolbox models."""
    browser = toolbox_data(prefix, Product(program))[0] / "browser"
    return any(next(folder.rglob("*.[sS][lL][dD][pP][rR][tT]"), None) for folder in browser.glob("*/"))


def unpack(archives, target):
    """Unpack the models that are not there yet: SOLIDWORKS saves the sizes the user has made in them."""
    members = []
    for path in archives:
        archive = zipfile.ZipFile(path)
        for item in archive.infolist():
            parts = Path(item.filename.replace("\\", "/")).parts
            if item.is_dir() or not parts or parts[0] == "/" or ".." in parts:
                continue
            if not (target / Path(*parts)).exists():
                members.append((archive, item, target / Path(*parts)))
    total, done, told = sum(item.file_size for _, item, _ in members), 0, 0.0
    if shutil.disk_usage(target).free < total + (1 << 30):
        raise Problem("space", str(total + (1 << 30)))
    for archive, item, path in members:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".partial")
        try:
            with archive.open(item) as source, partial.open("wb") as file:
                shutil.copyfileobj(source, file, 1 << 20)
            partial.rename(path)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        done += item.file_size
        if time.monotonic() - told > 0.25:
            told = time.monotonic()
            tell(stage="toolbox", bytes=done, total=total)
    return len(members)


def toolbox(cfg, release, cache, prefix, source):
    """Give an installed SOLIDWORKS the Toolbox models of its installation kit and start the Toolbox with it."""
    prefix, source = prefix.resolve(strict=True), source.resolve(strict=True)
    entry = owner(cfg, prefix)
    product = Product(entry)
    with ExitStack() as stack:
        held = idle_lock(lock_path(entry))
        if held:
            stack.enter_context(held)
        _, archives = toolbox_kit(source, product.year)
        data, named = toolbox_data(prefix, product)
        if not any(data.glob("lang/*/swbrowser.sldedb")):
            raise Problem("toolboxData", str(data))  # the list of sizes, which comes with SOLIDWORKS itself
        browser = data / "browser"
        browser.mkdir(exist_ok=True)
        tell(stage="toolbox", bytes=0, total=1)
        count = unpack(archives, browser)
        index = browser / TOOLBOX_INDEX
        if count and index.exists():
            index.replace(browser / (TOOLBOX_INDEX + ".old"))  # SOLIDWORKS lists the folders again
        tell(stage="prefix")
        session = Wine(cfg, release, cache, prefix)
        stack.callback(session.stop)
        lines = list(TOOLBOX_START)
        if not named:
            lines += [f"[{product.file_key}\\General]", '"Toolbox Data Location"="' + TOOLBOX_DATA.replace("\\", "\\\\") + '"', ""]
        session.import_registry(lines)
    tell(finished=True, path=str(browser), count=count)


# Quick start

def ngen(session, tool, action, assembly, guest):
    """Run ngen for one assembly: (process group, status). A cancel takes effect after it: ngen is not stopped
    halfway, and Wine's server is never killed, which could lose what it has not written yet."""
    command = [session.wine, guest(tool), action, guest(assembly), "/nologo"]
    process = sp.Popen(command, env=session.env, cwd=assembly.parent, stdin=sp.DEVNULL,
                       stdout=sys.stderr, stderr=sys.stderr, start_new_session=True)
    try:
        return process.pid, process.wait(COMPILE_TIMEOUT)
    except KeyboardInterrupt:
        process.wait(COMPILE_TIMEOUT)
        raise


def end_workers(groups):
    """Ask the workers (mscorsvw.exe) that have outlived their ngen to quit; only those of the given process groups."""
    listing = sp.run(["/bin/ps", "-axo", "pid=,pgid=,command="], stdout=sp.PIPE, text=True, errors="replace",
                     check=True, timeout=30).stdout
    for line in listing.splitlines():
        pid, group, command = (line.split(None, 2) + ["", "", ""])[:3]
        if group.isdigit() and int(group) in groups and WORKER in command.lower():
            print(f"stopping {command} ({pid})", file=sys.stderr)
            with suppress(ProcessLookupError):
                os.kill(int(pid), signal.SIGTERM)


def finish_wine(session, groups):
    try:
        session.wait(WORKER_TIMEOUT)
    except sp.TimeoutExpired:
        end_workers(groups)
        session.wait(WORKER_TIMEOUT)


def prepared(prefix):
    """What earlier runs did: the names of the assemblies they compiled, and {name: size and date} of those
    that ngen could not compile, which are not tried again until they change."""
    try:
        data = json.loads((prefix / PREPARED).read_text())
        added = [name for name in data["added"] if isinstance(name, str) and Path(name).name == name]
        return added, {name: mark for name, mark in data["refused"].items() if isinstance(mark, list)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return [], {}


def prepare(cfg, release, cache, prefix, *, plan=False, undo=False):
    """Compile the .NET parts of SOLIDWORKS that have no native image yet (native_images.py), or with `undo`
    remove the images an earlier run has added."""
    prefix = prefix.resolve(strict=True)
    executable = Product(owner(cfg, prefix)).executable(prefix)
    tool = native_images.compiler(prefix)
    if tool is None:
        raise Problem("dotnet", str(prefix / native_images.FRAMEWORK))
    drive_c = prefix / "drive_c"

    def guest(path):
        return "C:\\" + "\\".join(path.relative_to(drive_c).parts)

    def mark(path):
        state = path.stat()
        return [state.st_size, state.st_mtime_ns]

    def todo():
        return [path for path in native_images.missing(prefix, executable) if refused.get(path.name) != mark(path)]

    added, refused = prepared(prefix)
    if plan:
        tell(finished=True, count=len(todo()), added=len(added))
        return
    with ExitStack() as stack:
        for path in prefix_lock_paths(cfg, prefix):
            held = idle_lock(path)
            if held:
                stack.enter_context(held)
        added, refused = prepared(prefix)
        work = [executable.parent / name for name in added] if undo else todo()
        if not work:
            tell(finished=True, count=0, failed=0)
            return
        if not undo and shutil.disk_usage(prefix).free < PREPARE_SPACE:
            raise Problem("space", str(PREPARE_SPACE))
        tell(stage="compile", bytes=0, total=len(work))
        session, groups, statuses = Wine(cfg, release, cache, prefix), set(), {}
        if not undo:
            # Recorded first, so that `undo` also finds an image whose compilation was cut off.
            write_json(prefix / PREPARED, {"added": added + [path.name for path in work], "refused": refused})
        try:
            for index, assembly in enumerate(work, 1):
                group, statuses[assembly] = ngen(session, tool, "uninstall" if undo else "install", assembly, guest)
                groups.add(group)
                tell(stage="compile", bytes=index, total=len(work))
        finally:
            try:
                finish_wine(session, groups)
            finally:
                # Judged at the end: an image stays as long as another one needs it.
                images = native_images.compiled(prefix)
                left = [path for path in work if (path.stem.casefold() in images) == undo]
                if undo:
                    added, refused = [path.name for path in left], {}
                else:
                    added += [path.name for path in work if path not in left]
                    refused.update((path.name, mark(path)) for path in left if statuses.get(path))
                write_json(prefix / PREPARED, {"added": added, "refused": refused})
                for path in left:
                    print(f"ngen {path.name}: status {statuses.get(path)}", file=sys.stderr)
    if not undo and not added:
        raise Problem("failed", f"ngen: {len(left)}")
    tell(finished=True, count=len(work) - len(left), failed=len(left))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("scan").add_argument("prefixes", nargs="+", type=Path)
    media = commands.add_parser("inspect-media")
    media.add_argument("selection", type=Path)
    media.add_argument("--kit-year", type=int, required=True)
    item = commands.add_parser("install")
    item.add_argument("--config", type=Path, required=True)
    item.add_argument("--release", type=Path, required=True, help="The CADNativeUI modules of the launcher")
    item.add_argument("--cache", type=Path, required=True, help="Where launch.py keeps its Wine trees")
    item.add_argument("--prefix", type=Path, required=True)
    item.add_argument("--installer", type=Path, required=True)
    item.add_argument("--kit-year", type=int, help="Require a complete SOLIDWORKS media tree for this release")
    item.add_argument("--new-prefix", action="store_true", help="Refuse an already existing target")
    item.add_argument("--from", dest="source", type=Path)
    item.add_argument("--locale", type=locale_name, help="Language of the installer, e.g. ru_RU")
    item = commands.add_parser("toolbox")
    item.add_argument("--config", type=Path, required=True)
    item.add_argument("--release", type=Path, required=True, help="The CADNativeUI modules of the launcher")
    item.add_argument("--cache", type=Path, required=True, help="Where launch.py keeps its Wine trees")
    item.add_argument("--prefix", type=Path, required=True)
    item.add_argument("source", type=Path, help="The folder of the SOLIDWORKS installation kit")
    item = commands.add_parser("move")
    item.add_argument("--config", type=Path, required=True)
    item.add_argument("source", type=Path)
    item.add_argument("folder", type=Path)
    item.add_argument("--name")
    item.add_argument("--keep-old", action="store_true", help="Leave the old folder when the files were copied")
    for command, text in (("restore", "Return to the folder a move has left at its old place"),
                          ("discard", "Delete the folder a move has left at its old place")):
        item = commands.add_parser(command, help=text)
        item.add_argument("--config", type=Path, required=True)
        item.add_argument("old", type=Path)
    item = commands.add_parser("run", help="Run a Windows program of the user's with the generic profile")
    item.add_argument("--config", type=Path, required=True)
    item.add_argument("--release", type=Path, required=True, help="The CADNativeUI modules of the launcher")
    item.add_argument("--cache", type=Path, required=True, help="Where launch.py keeps its Wine trees")
    item.add_argument("--overlay", type=Path, required=True, help="The CADMetalGL files of the launcher")
    item.add_argument("--prefix", type=Path, required=True)
    item.add_argument("program", type=Path)
    item.add_argument("--locale", type=locale_name, help="Language of the program, e.g. ru_RU")
    item = commands.add_parser("prepare", help="Compile the .NET parts of SOLIDWORKS ahead of its next starts")
    item.add_argument("--config", type=Path, required=True)
    item.add_argument("--release", type=Path, required=True, help="The CADNativeUI modules of the launcher")
    item.add_argument("--cache", type=Path, required=True, help="Where launch.py keeps its Wine trees")
    item.add_argument("--prefix", type=Path, required=True)
    way = item.add_mutually_exclusive_group()
    way.add_argument("--plan", action="store_true", help="Only count what is left to compile")
    way.add_argument("--undo", action="store_true", help="Remove the images an earlier run has added")
    commands.add_parser("recover").add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    try:
        from setup_media import MediaError, inspect
        if args.command == "inspect-media":
            try:
                media = inspect(args.selection, args.kit_year)
            except MediaError as error:
                raise Problem("media", str(error)) from error
            tell(finished=True, path=str(media.setup), service_pack=media.service_pack)
        elif args.command == "scan":
            tell(finished=True, prefixes=[{"prefix": str(path), "programs": [
                program | {"toolbox": toolbox_ready(path, program)} for program in installed(path)]} for path in args.prefixes])
        elif args.command == "move":
            move(args.config, args.source, args.folder, args.name, args.keep_old)
        elif args.command == "restore":
            restore(args.config, args.old)
        elif args.command == "discard":
            discard(args.config, args.old)
        elif args.command == "recover":
            recover(args.config)
        elif args.command == "prepare":
            prepare(json.loads(args.config.read_text()), args.release, args.cache, args.prefix, plan=args.plan, undo=args.undo)
        elif args.command == "run":
            run_program(json.loads(args.config.read_text()), args.release, args.cache, args.overlay, args.prefix, args.program, args.locale)
        elif args.command == "toolbox":
            toolbox(json.loads(args.config.read_text()), args.release, args.cache, args.prefix, args.source)
        else:
            installer = args.installer
            if args.kit_year is not None:
                try:
                    installer = inspect(installer, args.kit_year).setup
                except MediaError as error:
                    raise Problem("media", str(error)) from error
            install(json.loads(args.config.read_text()), args.release, args.cache, args.prefix.absolute(),
                    installer, args.source, new_prefix=args.new_prefix, kit_year=args.kit_year, locale=args.locale)
    except KeyboardInterrupt:
        tell(error="cancelled")
        return 1
    except Problem as problem:
        tell(error=problem.code, detail=problem.detail)
        return 1
    except FileNotFoundError as error:
        tell(error="missing", detail=str(error.filename or error))
        return 1
    except PermissionError as error:
        tell(error="write", detail=str(error.filename or error))
        return 1
    except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
        tell(error="failed", detail=str(error))
        return 1
    return 0


termination_requested = False


def terminate_once(_signum, _frame):
    """Cancel once; repeated UI termination must not interrupt cleanup."""
    global termination_requested
    if not termination_requested:
        termination_requested = True
        raise KeyboardInterrupt


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, terminate_once)
    raise SystemExit(main())
