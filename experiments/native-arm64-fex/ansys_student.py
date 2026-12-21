#!/usr/bin/env python3
"""Prepare official ANSYS ZIP media (Student and other editions) for the Mac launcher's native runner."""

import argparse
import fcntl
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess as sp
import tempfile
import unicodedata
import zipfile

GB = 1_000_000_000
INSTALL_RESERVE = 60 * GB
PROBE_RESERVE = 4 * GB  # Wine prefix plus temporary files created by setup.exe.
BOOTSTRAP = {"instcore", "manifest", "util"}
# Any ANSYS kit (Student, Academic Research, Discovery …) has these: the setup, the bootstrap archives, a manifest
# naming its products, and at least one product archive. The rest depends on the edition.
REQUIRED = {"setup.exe", "instcore/relinfo.xml", "instcore/winx64.7z"}


def entries(archive):
    seen = set()
    members = []
    for item in archive.infolist():
        name = item.orig_filename
        raw = name.removesuffix("/").split("/")
        path = PurePosixPath(name)
        mode = stat.S_IFMT(item.external_attr >> 16)
        expected = stat.S_IFDIR if item.is_dir() else stat.S_IFREG
        if (not all(part and part not in {".", ".."} for part in raw)
                or path.is_absolute() or any(ch in name for ch in "\\:\0")
                or mode not in {0, expected} or item.flag_bits & 1):
            raise ValueError(f"Unsupported ZIP entry: {name!r}")
        key = unicodedata.normalize("NFC", path.as_posix()).casefold()
        if key in seen:
            raise ValueError(f"Duplicate ZIP entry: {name!r}")
        parent = path.parent
        if item.is_dir():
            seen.add(key)
            continue
        seen.add(key)
        members.append((path, parent, item))
    files = {path.as_posix().casefold() for path, _, _ in members}
    for path, parent, _ in members:
        if any(ancestor.as_posix().casefold() in files for ancestor in parent.parents) or parent.as_posix().casefold() in files:
            raise ValueError(f"A file shadows a directory in the archive: {path}")
    if absent := REQUIRED - files:
        raise ValueError("Incomplete ANSYS archive. Missing: " + ", ".join(sorted(absent)))
    if not any(f.startswith("manifest/winx64/") and f.endswith(".xml") for f in files):
        raise ValueError("Incomplete ANSYS archive. Missing: manifest/winx64/*.xml")
    if not any(f.endswith("/winx64.7z") and f.split("/")[0] not in BOOTSTRAP for f in files):
        raise ValueError("Incomplete ANSYS archive. It has no product archives (winx64.7z).")
    return members


def chosen(members, probe):
    return [entry for entry in members if not probe or len(entry[0].parts) == 1 or entry[0].parts[0] in BOOTSTRAP]


def copy_media(archive, members, target):
    for path, parent, item in members:
        (target / parent).mkdir(parents=True, exist_ok=True)
        with archive.open(item) as source, (target / path).open("xb") as output:
            shutil.copyfileobj(source, output, length=1024 * 1024)


def available(root, limit, roots):
    free = shutil.disk_usage(root).free
    if not limit:
        return free
    folders = {path.resolve(strict=True) for path in roots} | {root.resolve(strict=True)}
    outer = sorted(f for f in folders if not any(f.is_relative_to(other) for other in folders - {f}))
    output = sp.check_output(["/usr/bin/du", "-sk", *outer], timeout=55, text=True)
    used = sum(int(line.split("\t", 1)[0]) * 1024 for line in output.splitlines())
    return max(0, min(free, limit - used))


def locale_environment(locale):
    """LANG and LC_ALL for the guest: Wine takes its UI language from them (as launch.py's apply_locale)."""
    if not locale:
        return None
    if not re.fullmatch(r"[a-z]{2,3}_[A-Z]{2}", locale):
        raise ValueError(f"Unsupported locale: {locale!r}")
    return {**os.environ, "LANG": f"{locale}.UTF-8", "LC_ALL": f"{locale}.UTF-8"}


def launch(args):
    environment = locale_environment(args.locale)
    args.root.mkdir(parents=True, exist_ok=True)
    if args.root.is_symlink():
        raise ValueError("ANSYS requires a dedicated local directory.")
    native = args.runner.resolve(strict=True)
    workbench_root = args.root / "student"
    if args.command == "status":
        result = sp.run([native, "status", workbench_root], check=True, capture_output=True, text=True)
        return {"installed": result.stdout.strip() == "1"}
    log = args.root / "session.log"
    fd = os.open(args.root / ".operation.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with open(fd, "r+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("An ANSYS operation is already running.") from error
        if args.command == "run":
            sp.run([native, "run", workbench_root, args.runtime, "", "0", log], check=True, env=environment)
            return {}
        with zipfile.ZipFile(args.archive) as archive:
            members = entries(archive)
            full = sum(item.file_size for _, _, item in members) + INSTALL_RESERVE
            probe_members = chosen(members, True)
            probe_bytes = sum(item.file_size for _, _, item in probe_members) + PROBE_RESERVE
            room = available(args.root, args.limit, args.budget_root)
            if args.command == "inspect":
                return {"available": room, "required": full, "probeRequired": probe_bytes}
            probe = args.command == "probe"
            if room < (probe_bytes if probe else full):
                raise ValueError("Not enough space within the current storage budget.")
            media = Path(tempfile.mkdtemp(prefix="setup-media-", dir=args.root))
            try:
                copy_media(archive, probe_members if probe else members, media)
                # Another operation may have used disk space while the ZIP was being extracted.
                if not probe:
                    room = available(args.root, args.limit, args.budget_root)
                    if room < INSTALL_RESERVE:
                        raise ValueError("Not enough space for ANSYS after extracting the ZIP.")
            except BaseException:
                shutil.rmtree(media)
                raise
        lab = args.root / "wizard" if probe else workbench_root
        # Keep the source if native shutdown reports a failure. A child process may still need it.
        sp.run([native, args.command, lab, args.runtime, media, str(room), log], check=True, env=environment)
        shutil.rmtree(media)
        return {}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=("status", "inspect", "probe", "install", "run"))
    cli.add_argument("--root", type=Path, required=True)
    cli.add_argument("--runner", type=Path, required=True)
    cli.add_argument("--runtime", type=Path)
    cli.add_argument("--archive", type=Path)
    cli.add_argument("--locale", help="guest locale such as ru_RU (run and install); default: the system's")
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument("--budget-root", action="append", type=Path, default=[])
    args = cli.parse_args()
    if args.command in ("inspect", "probe", "install") and not args.archive:
        cli.error("--archive is required")
    if args.command in ("probe", "install", "run") and not args.runtime:
        cli.error("--runtime is required")
    try:
        print(json.dumps(launch(args)))
        return 0
    except (OSError, ValueError, zipfile.BadZipFile, sp.SubprocessError) as error:
        message = "ANSYS or Wine ended with an error. See the session log." if isinstance(error, sp.CalledProcessError) else str(error)
        print(json.dumps({"error": message}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
