#!/usr/bin/env python3
"""Launch a separately installed, licensed SOLIDWORKS in the ARM64/FEX profile."""
import argparse
from contextlib import contextmanager, ExitStack
from ctypes import CDLL, c_char_p
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess as sp
import tempfile
import threading
import time

import incidents
from launcher_runtime import temporary_registry_value
from product import Product


ROOT_KEY = r"HKCU\Software\SolidWorks\AllowList"
CURRENT = ROOT_KEY + r"\Current"
VENDOR = ROOT_KEY + r"\WineMetalGL"
VENDOR_NAME = "WineMetalGL"
OVERLAY = {
    "aarch64-unix/libcadmetalgl.dylib", "aarch64-unix/cadmetalgl.so",
    *(f"{arch}-windows/{dll}.dll" for arch in ("aarch64", "i386")
      for dll in ("opengl32", "cadmetalgl")),
}
FLAGS = dict.fromkeys((
    "SWV3_WMGL_BATCH_VERTEX3FV", "SWV3_WMGL_COMPACT_IMMEDIATE",
    "SWV3_WMGL_CONTEXT_LOCAL_VERTICES", "SWV3_WMGL_VERTEX_SPANS",
    "SWV3_WMGL_MERGE_IMMEDIATE", "SWV3_WMGL_ZORDER_CLIP",
    "CADMETALGL_COMPACT_NORMALS", "CADMETALGL_IMMEDIATE_FAST_PATH",
    "CADMETALGL_INDEXED_IMMEDIATE", "CADMETALGL_FUSED_IMMEDIATE",
), "1") | {"CADMETALGL_PARALLEL_IMMEDIATE": "0", "WINEMETALGL_X87": "0",
           # SOLIDWORKS asks for an OpenGL 1.x context, which CADMetalGL gives a GL_EXTENSIONS cut to
           # 3900 bytes (for Quake III-era fixed buffers). The cut drops GL_ARB_shader_objects and
           # GL_ARB_vertex_shader, so RealView stayed "on" without its shaders. SOLIDWORKS reads
           # the whole string, as it does from Windows drivers.
           "WINEMETALGL_EXTENSIONS_LENGTH": "0",
           # Edges of the 3D view are smoothed as a frame is shown (SMAA, patches/
           # cadmetalgl-smooth-present.patch; an older core ignores it). Views with --smooth-view
           # have smooth edges already and are left alone. --gl-env WINEMETALGL_SMAA=0 turns it off.
           "WINEMETALGL_SMAA": "1",
           # A view nobody turns is drawn 16 more times, each shifted by a part of a pixel, and shows
           # their average (patches/cadmetalgl-still-samples.patch and -still-frames.patch):
           # more samples than any Apple GPU has, and none of their cost while it moves.
           "WINEMETALGL_STILL_SAMPLES": "16",
           # The shadow of the whole model is one 1024x1024 map, and its edges are staircases. This draws
           # it twice as fine (patches/cadmetalgl-finer-shadows.patch; an older core ignores it).
           # Up to 4; --gl-env WINEMETALGL_SHADOW_MAP_SCALE=1 leaves it as SOLIDWORKS asked.
           "WINEMETALGL_SHADOW_MAP_SCALE": "2"}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_hashes(path):
    if (path / "SHA256SUMS").is_file():
        return {name.removeprefix("./"): h for h, name in (line.split(None, 1)
                for line in (path / "SHA256SUMS").read_text().splitlines())}
    return json.loads((path / "manifest.json").read_text())


def verify_overlay(path):
    hashes = read_hashes(path)
    if set(hashes) != OVERLAY:
        raise RuntimeError("The overlay manifest does not describe the six expected files")
    for name in sorted(OVERLAY):
        item = path / name
        if not item.is_file() or item.resolve() != item or digest(item) != hashes[name]:
            raise RuntimeError(f"Overlay failed integrity check: {name}")
    for name in ("libcadmetalgl.dylib", "cadmetalgl.so"):
        item = path / "aarch64-unix" / name
        sp.run(["/usr/bin/lipo", "-verify_arch", "arm64", item], check=True)
        sp.run(["/usr/bin/codesign", "--verify", "--strict", item], check=True)
    return hashes


@contextmanager
def lock(path, patience=45, pause=0.5):
    """One session at a time for a prefix. The last one needs some seconds after SOLIDWORKS has gone."""
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as file:
        until = time.monotonic() + patience
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= until:
                    raise RuntimeError("Another SOLIDWORKS session is using this installation. Quit it and try again.") from None
                time.sleep(pause)
        yield


def set_aside(path):
    """Keep a file nobody can vouch for under a new name instead of overwriting it."""
    kept = path.with_name(f".swv3-fex-unknown-{path.name}-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}")
    path.rename(kept)
    return kept


def recover_staged_dll(source, target):
    """Undo a substitution that a killed or crashed session left, before staging it again.

    staged_dll keeps the replaced module as .swv3-fex-original-NAME (a hard link made before the
    swap) or, for a module that was not there, a .swv3-fex-added-NAME marker. The original always
    goes back. A target that is not the candidate is set aside under a new name rather than lost."""
    original = target.with_name(f".swv3-fex-original-{target.name}")
    added = target.with_name(f".swv3-fex-added-{target.name}")
    for stage in target.parent.glob(".swv3-stage-*"):
        if stage.is_file() and not stage.is_symlink():
            stage.unlink()  # a (part of a) candidate copy that was never swapped in; the swap moves it away
    notes = []
    if original.is_symlink() or (original.exists() and not original.is_file()) or (added.exists() and original.exists()):
        raise RuntimeError(f"Interrupted module substitution with unexpected files: restore {target.name} by hand")
    if original.is_file():
        if target.is_file() and not target.is_symlink() and os.path.samefile(original, target):
            original.unlink()  # killed between the link and the swap: the target is still the original
        else:
            if target.is_symlink() or target.exists():
                if not target.is_file() or target.is_symlink() or digest(target) != digest(source):
                    notes.append(f"kept {set_aside(target).name}")
            original.replace(target)
        notes.insert(0, f"restored the original {target.name}")
    elif added.exists():
        if target.is_file() and not target.is_symlink():
            if digest(target) == digest(source):
                target.unlink()
            else:
                notes.append(f"kept {set_aside(target).name}")
        added.unlink()
        notes.insert(0, f"removed the added {target.name}")
    if notes:
        print(f"Recovered an interrupted module substitution ({'; '.join(notes)})", flush=True)
    return notes


@contextmanager
def staged_dll(source, target, original_known=None):
    if target.resolve() != target or not source.is_file() or source.resolve() != source:
        raise RuntimeError(f"Invalid candidate or target for {target.name}")
    recover_staged_dll(source, target)
    original = target.with_name(f".swv3-fex-original-{target.name}")
    added = target.with_name(f".swv3-fex-added-{target.name}")
    if original.exists() or original.is_symlink() or target.with_name(f".memory-p0-original-{target.name}").exists():
        raise RuntimeError("Interrupted module substitution: restore the original first")
    existed = target.is_file()
    if existed and original_known is not None and digest(target) not in (
            original_known, digest(source)):
        raise RuntimeError(f"Unexpected pre-existing {target.name}")
    if existed and digest(target) == digest(source):
        yield
        return
    if existed and original_known is None and target.name == "opengl32.dll":
        raise RuntimeError("Will not replace an unknown local OpenGL DLL")
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".swv3-stage-", delete=False) as staged:
        temp = Path(staged.name)
    try:
        shutil.copyfile(source, temp)
        if existed:
            original.hardlink_to(target)
        else:
            added.touch()  # so a crash before the clean exit can still remove the module
        temp.replace(target)
        try:
            yield
        finally:
            if original.exists():
                original.replace(target)
            else:
                target.unlink()
                added.unlink(missing_ok=True)
    finally:
        temp.unlink(missing_ok=True)


PROFILE_JOURNAL = "transaction.json"
CURRENT_HEADER = "[" + CURRENT.replace("HKCU", "HKEY_CURRENT_USER", 1) + "]"


def write_profile_journal(txn, **state):
    """The phase of a graphics-profile transaction, written atomically so a crash leaves the old or the new one."""
    temp = txn / (PROFILE_JOURNAL + ".tmp")
    temp.write_text(json.dumps(state, sort_keys=True))
    os.replace(temp, txn / PROFILE_JOURNAL)


def read_profile_journal(txn):
    try:
        state = json.loads((txn / PROFILE_JOURNAL).read_text())
    except FileNotFoundError:
        return None  # a transaction of an older launcher
    except (OSError, ValueError) as error:
        raise RuntimeError(f"Unreadable graphics-profile journal, backup retained: {txn}") from error
    if not isinstance(state, dict) or state.get("phase") not in ("started", "exported"):
        raise RuntimeError(f"Unknown graphics-profile journal, backup retained: {txn}")
    return state


def registry_export_text(path):
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def complete_current_backup(path):
    """True for a whole reg export of the Current key; a kill during `reg export` can leave a part of one."""
    try:
        if not (0 < path.stat().st_size < 100_000):
            return False
        lines = registry_export_text(path).replace("\r\n", "\n").split("\n")
    except (OSError, UnicodeDecodeError):
        return False
    return (lines[0] in ("Windows Registry Editor Version 5.00", "REGEDIT4")
            and any(line.strip().lower() == CURRENT_HEADER.lower() for line in lines)
            and lines[-1] == "")


PROFILE_FILES = (PROFILE_JOURNAL, PROFILE_JOURNAL + ".tmp", "current.reg", "before-recovery.reg",
                 "recovery-check.reg")  # the journal goes first: without it a leftover is never undone twice


def remove_profile_transaction(txn):
    for name in PROFILE_FILES:
        (txn / name).unlink(missing_ok=True)
    txn.rmdir()  # anything else in it is not ours: stop rather than delete it


def recover_interrupted_profile(reg, drive):
    """Finish the rollback that a killed or crashed session left in SWV3Profile-* folders.

    graphics_profile changes the registry only once current.reg is a whole export and the journal
    says "exported". A transaction before that point changed nothing and is only removed. After it,
    the vendor Workarounds value the launcher added is removed and the Current key is restored from
    current.reg, as a clean exit does; the state the crash left is exported first and kept until the
    restore is verified. Anything unexpected keeps every file and stops the launch."""
    recovered = []
    for txn in sorted(drive.glob("SWV3Profile-*")):
        if not txn.is_dir():
            raise RuntimeError(f"Unexpected graphics-profile entry, nothing changed: {txn}")
        foreign = sorted(entry.name for entry in txn.iterdir() if entry.name not in PROFILE_FILES)
        if foreign:
            raise RuntimeError(f"Unexpected files in {txn}, nothing changed: {', '.join(foreign)}")
        state = read_profile_journal(txn)
        snapshot = txn / "current.reg"
        if (state or {}).get("phase") == "started" or (state is None and not complete_current_backup(snapshot)):
            remove_profile_transaction(txn)  # stopped before any registry change
            recovered.append(f"{txn.name}: nothing had changed")
            continue
        if not complete_current_backup(snapshot):
            raise RuntimeError("Interrupted graphics-profile transaction with an incomplete backup. "
                               f"No changes were made; recover by hand: {snapshot}")
        guest = fr"C:\{txn.name}"
        notes = []
        if state is None:
            notes.append("vendor Workarounds left as found (older launcher kept no journal)")
        elif state.get("created_value"):
            # Only the value this launcher wrote; a different value is somebody else's.
            current = reg.value(VENDOR, "Workarounds", missing=True)
            if current is not None and int(current, 0) == 0:
                if state.get("vendor_exists"):
                    reg.run("delete", VENDOR, "/v", "Workarounds", "/f", missing=True)
                else:
                    reg.run("delete", VENDOR, "/f", missing=True)
        if not (txn / "before-recovery.reg").exists():  # a retry keeps the state the crash left
            reg.run("export", CURRENT, guest + r"\before-recovery.reg", "/y", missing=True)
        reg.run("delete", CURRENT, "/f", missing=True)
        reg.run("import", guest + r"\current.reg")
        reg.run("export", CURRENT, guest + r"\recovery-check.reg", "/y")
        check = txn / "recovery-check.reg"
        if state is not None and "baseline" in state:
            restored = reg.run("query", CURRENT, "/s") == state["baseline"]
        else:
            restored = registry_export_text(check) == registry_export_text(snapshot)
        if not restored:
            raise RuntimeError("Could not verify the graphics-profile recovery; backups retained in "
                               f"{txn} (current.reg is the original, before-recovery.reg the state after the crash)")
        remove_profile_transaction(txn)
        recovered.append(f"{txn.name}: restored" + (f", {'; '.join(notes)}" if notes else ""))
    for line in recovered:
        print(f"Recovered an interrupted graphics-profile transaction ({line})", flush=True)
    return recovered


def require_no_interrupted_profile(drive):
    pending = sorted(drive.glob("SWV3Profile-*"))
    if pending:
        details = "; ".join(str(entry / "current.reg")
                            if (entry / "current.reg").is_file() else str(entry)
                            for entry in pending)
        raise RuntimeError(
            "Interrupted graphics-profile transaction. No changes were made. "
            f"Keep the backup and recover before launching: {details}")


class Registry:
    def __init__(self, wine, env):
        self.wine, self.env = wine, env

    def run(self, *args, missing=False):
        # The first command starts Wine's services, which inherit its output. A pipe would stay open until
        # they end, 4.5 s after every single command; a file can be read as soon as the command is done.
        with tempfile.TemporaryFile() as output:
            status = sp.run([self.wine, "reg", *args], env=self.env, stdout=output,
                            stderr=sp.DEVNULL, timeout=30).returncode
            output.seek(0)
            text = output.read().decode(errors="replace").replace("\r\n", "\n")
        if status == 1 and missing:
            return None
        if status:
            raise RuntimeError(f"Wine registry command failed: {args[0]} ({status})")
        return text

    def import_lines(self, lines, drive):
        """reg import of REGEDIT4 lines, through a temporary file on C:."""
        with tempfile.NamedTemporaryFile("w", suffix=".reg", prefix=".CADNativeUI-", dir=drive,
                                         encoding="ascii", newline="\r\n") as file:
            file.write("\n".join(["REGEDIT4", "", *lines, ""]))
            file.flush()
            self.run("import", "C:\\" + Path(file.name).name)

    def entry(self, key, name, missing=False):
        data = self.run("query", key, "/v", name, missing=missing)
        if data is None:
            return None
        match = re.search(rf"^[ \t]*{re.escape(name)}[ \t]+(REG_(?:SZ|DWORD|MULTI_SZ))[ \t]*(.*?)\r?$",
                          data, re.I | re.M)
        if not match:
            raise RuntimeError(f"Registry value too complex: {name}")
        kind, value = match.groups()
        return kind.upper(), value

    def value(self, key, name, missing=False):
        entry = self.entry(key, name, missing=missing)
        return entry[1] if entry else None


@contextmanager
def graphics_profile(reg, drive, optional=False):
    """Workarounds=0 for the WineMetalGL adapter SOLIDWORKS recorded in this prefix.

    SOLIDWORKS records the adapter when it first draws. When the prefix has no WineMetalGL
    adapter recorded yet, an optional profile is left out and the session still starts."""
    vendor, renderer = (reg.value(CURRENT, name, missing=True) for name in ("Vendor", "Renderer"))
    if vendor != VENDOR_NAME or not (renderer or "").endswith(f" ({VENDOR_NAME})"):
        if not optional:
            raise RuntimeError("The prefix has not observed a WineMetalGL adapter; no profile changed")
        print(f"No graphics profile: SOLIDWORKS recorded the adapter {renderer or 'nowhere yet'}", flush=True)
        yield
        return
    vendor_exists = reg.run("query", VENDOR, missing=True) is not None
    original = reg.value(VENDOR, "Workarounds", missing=True) if vendor_exists else None
    if original is not None and int(original, 0) != 0:
        raise RuntimeError("Existing WineMetalGL vendor profile would be overwritten; no profile changed")
    txn = Path(tempfile.mkdtemp(prefix="SWV3Profile-", dir=drive))
    write_profile_journal(txn, phase="started")
    backup = fr"C:\{txn.name}\current.reg"
    baseline = reg.run("query", CURRENT, "/s")
    reg.run("export", CURRENT, backup, "/y")
    snapshot = txn / "current.reg"
    if not snapshot.is_file() or not complete_current_backup(snapshot):
        raise RuntimeError("No valid backup of the application-owned Current key")
    created_value = original is None
    # From here a crash leaves registry changes; recover_interrupted_profile undoes them at the next start.
    write_profile_journal(txn, phase="exported", created_value=created_value, vendor_exists=vendor_exists,
                          baseline=baseline)
    try:
        if created_value:
            reg.run("add", VENDOR, "/v", "Workarounds", "/t", "REG_DWORD", "/d", "0", "/f")
        if int(reg.value(VENDOR, "Workarounds"), 0) != 0:
            raise RuntimeError("Compatibility profile readback failed")
        yield
    finally:
        if created_value:
            if vendor_exists:
                reg.run("delete", VENDOR, "/v", "Workarounds", "/f")
            else:
                reg.run("delete", VENDOR, "/f")
        if reg.run("query", CURRENT, "/s", missing=True) != baseline:
            reg.run("delete", CURRENT, "/f", missing=True)
            reg.run("import", backup)
            if reg.run("query", CURRENT, "/s") != baseline:
                raise RuntimeError("Could not verify registry rollback; current.reg backup retained")
        remove_profile_transaction(txn)


def ui_experiment_lock(config_path, prefix, runtime, overlay, hashes, candidate):
    version = config_path.resolve(strict=True).parent
    local = version.parent.parent
    managed = local / "managed"
    expected_prefix = managed / "prefixes/mycnc-full-detail/prefix"
    # Verified (overlay, bridge) pairs. cadmetalgl-10fps-mt-v0.2-shaped-holes is the 10fps-mt core
    # with the v0.4.0 bridge plus patches/cadmetalgl-window-shape-holes.patch (Heads-Up View and
    # Task Pane over the model view); v0.1 is the measured 22.7 FPS checkpoint.
    if candidate:
        verified = {version / "overlay": "7e2ad5a2df7a7b3518bcd184e996b8c348c2553f2a64a5a088c8dab17bf167b7"}
    else:
        verified = {
            version.parent / "cadmetalgl-10fps-mt-v0.1/overlay":
                "e4156b23072524a79aba252425845afd3b3d31e5e086a6c30a56893730ad57e9",
            version.parent / "cadmetalgl-10fps-mt-v0.2-shaped-holes/overlay":
                "d76c39933a881cd30f55dbebd53ff25fe863406e414d56d267052716d5bf0d51",
            # The released v0.4.0 core with its own bridge, and with the shaped-holes bridge.
            version.parent / "arm64-fex-v0.4.0/overlay":
                "5f79285e2a5564344fc5e97c1499f39ea05dabe785ef974a61d5989d77cf864b",
            version.parent / "arm64-fex-v0.4.1-shaped-holes/overlay":
                "c0a36c187bfda604709540824bc74ca717a8f83b4a93df6801e3f704a4eca0fd",
        }
    if (version != local / "versions/arm64-fex-v0.4.1-ui-stability"
            or local.name != ".local" or prefix != expected_prefix
            or not (expected_prefix.parent / "recipe.json").is_file()
            or overlay not in verified
            or runtime != local / "signed/MetalSharp-Wine.app/Contents"
            or hashes["aarch64-windows/cadmetalgl.dll"] != verified[overlay]):
        raise RuntimeError("The UI experiment requires its verified overlay and managed MyCNC slot")
    return managed / "locks/prefix.mycnc-full-detail.lock"


WINE_MODULES = Path("lib/wine/aarch64-unix")
WINE_SERVER = Path("MacOS/wineserver")


def module_path(name):
    """Where a rebuilt module goes in Contents: wineserver next to the loader, a name with a
    slash (aarch64-windows/mshtml.dll) in lib/wine, any other in lib/wine/aarch64-unix."""
    if name == WINE_SERVER.name:
        return WINE_SERVER
    return WINE_MODULES.parent / name if "/" in name else WINE_MODULES / name


def design_tables_enabled(cfg):
    """Excel design tables (design_tables.py); "design_tables": {"enabled": false} turns them off."""
    options = cfg.get("design_tables")
    return not isinstance(options, dict) or options.get("enabled", True) is not False


def tree_wine(app, stock, replaced):
    """Entry of a symlink tree of the signed Wine in which only `replaced` was rebuilt.

    `replaced` names one module, or a tuple of them (module_path).

    ui-lab/CADNativeUI/build.py copies the loaders and links everything else.
    The tree is entered through Contents/MacOS/wine, like the signed app:
    entering through lib/wine/aarch64-unix/wine.app stops SOLIDWORKS at its
    splash screen (ui-lab/CADNativeUI/WINDOWS_RU.md, 4.1).
    """
    modules = {module_path(name) for name in ((replaced,) if isinstance(replaced, str) else replaced)}

    def check(relative):
        names = {item.name for item in (app / relative).iterdir()}
        if names != {item.name for item in (stock / relative).iterdir()}:
            raise RuntimeError(f"The Wine tree lists other files than the signed app in {relative}")
        for name in sorted(names):
            path, item = relative / name, app / relative / name
            if path in modules:
                continue
            original = stock / path
            if item.is_symlink():
                # Relative links (bin -> MacOS) stay relative and resolve inside the tree.
                relative_link = original.is_symlink() and not Path(original.readlink()).is_absolute()
                if (item.readlink() != original.readlink() if relative_link
                        else item.resolve() != original.resolve()):
                    raise RuntimeError(f"The Wine tree links {path} elsewhere")
            elif item.is_dir():
                check(path)
            elif digest(item) != digest(original):
                raise RuntimeError(f"Wine component differs from the signed control: {path}")

    check(Path("."))
    if not (app / "MacOS/wine").is_file() or (app / "MacOS/wine").is_symlink():
        raise RuntimeError("The Wine tree must hold its own Contents/MacOS/wine")
    # The outer bundle seal lists the signed module, so only the nested bundle
    # and the rebuilt native modules are checked with codesign.
    for item in (WINE_MODULES / "wine.app",
                 *sorted(path for path in modules if path.suffix == ".so" or path == WINE_SERVER)):
        sp.run(["/usr/bin/codesign", "--verify", "--strict", app / item], check=True)
    return app / "MacOS/wine"


RELEASE_MODULES = {"winemac.so": "winemac", "win32u.so": "win32u", "ntdll.so": "ntdll",
                   "wineserver": "wineserver", "aarch64-windows/mshtml.dll": "mshtml",
                   "aarch64-windows/user32.dll": "user32"}
# Rebuilt only by newer releases; a package whose manifest lacks the module keeps the signed one.
# ntdll.dll (ui-lab/CADNativeUI/build_pe.py ntdll) keeps FEX's list of executable memory with Wine's.
# windowscodecs.dll and kernelbase.dll make opening documents faster (windowscodecs-component-cache.patch,
# kernelbase-last-locale.patch).
OPTIONAL_RELEASE_MODULES = {"aarch64-windows/ntdll.dll": "ntdll_pe",
                            "aarch64-windows/windowscodecs.dll": "windowscodecs",
                            "aarch64-windows/kernelbase.dll": "kernelbase"}


def release_modules(manifest):
    """RELEASE_MODULES and the optional modules the release `manifest` lists."""
    return RELEASE_MODULES | {name: key for name, key in OPTIONAL_RELEASE_MODULES.items()
                              if f"{key}_sha256" in manifest}

# Copied, not linked, in a tree (ui-lab/CADNativeUI/build.py): Wine finds its modules next to
# the real path of ntdll.so, and the loader and the bundle seal belong together.
TREE_COPIES = (Path("MacOS/wine"), Path("Info.plist"), Path("embedded.provisionprofile"),
               Path("CodeResources"), Path("_CodeSignature"), WINE_MODULES)


def release_tree(version, manifest, stock, cache):
    """The tree of the user's signed runtime with the release's rebuilt modules, made once in `cache`.

    The release package holds only the rebuilt modules (version/winemac.so, win32u.so, ntdll.so, wineserver,
    mshtml.dll, user32.dll and, since 0.7.3, ntdll.dll), built against the pinned runtime: every module they
    replace must match the manifest."""
    replaced = {}
    modules = release_modules(manifest)
    for name, key in modules.items():
        path = module_path(name)
        if digest(stock / path) != manifest[f"stock_{key}_sha256"]:
            raise RuntimeError(f"The Wine runtime is not the pinned MetalSharp Wine build ({name} differs)")
        rebuilt = version / Path(name).name
        if digest(rebuilt) != manifest[f"{key}_sha256"]:
            raise RuntimeError(f"{rebuilt.name} differs from the release checksum")
        replaced[path] = rebuilt
    key = hashlib.sha256("".join(manifest[f"{k}_sha256"] for k in modules.values()).encode()
                         + str(stock).encode()).hexdigest()[:16]
    tree = cache / f"wine-{key}/MetalSharp-Wine.app"
    if tree.is_dir():
        return tree
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".tree-", dir=cache) as temp:
        output = Path(temp) / "MetalSharp-Wine.app/Contents"

        def populate(relative):
            (output / relative).mkdir(parents=True)
            for item in (stock / relative).iterdir():
                path = relative / item.name
                dest = output / path
                if path in TREE_COPIES:
                    if sp.run(["/bin/cp", "-c", "-R", "-p", item, dest], stderr=sp.DEVNULL).returncode:
                        shutil.rmtree(dest, ignore_errors=True)
                        sp.run(["/bin/cp", "-R", "-p", item, dest], check=True)
                elif any(leaf != path and leaf.is_relative_to(path) for leaf in (*TREE_COPIES, *replaced)):
                    populate(path)
                elif item.is_symlink() and not Path(item.readlink()).is_absolute():
                    dest.symlink_to(item.readlink())
                else:
                    dest.symlink_to(item, target_is_directory=item.is_dir())

        populate(Path("."))
        for path, rebuilt in replaced.items():
            (output / path).unlink()
            shutil.copy2(rebuilt, output / path)
        tree.parent.mkdir(parents=True, exist_ok=True)
        (Path(temp) / "MetalSharp-Wine.app").rename(tree)
    for other in cache.glob("wine-*/MetalSharp-Wine.app/Contents"):
        # A tree of a runtime that was moved or deleted only has broken links.
        if any(item.is_symlink() and not item.exists() for item in other.iterdir()):
            shutil.rmtree(other.parent.parent, ignore_errors=True)
    return tree


def release_watcher(version):
    """SwWatch.exe of the release (incident-recorder/), None in a release from before 0.9.1."""
    version = version.resolve(strict=True)
    expected = json.loads((version / "runtime-manifest.json").read_text()).get("watcher_sha256")
    if expected is None:
        return None
    if digest(version / incidents.WATCHER) != expected:
        raise RuntimeError(f"{incidents.WATCHER} differs from its release checksum")
    return version / incidents.WATCHER


def release_runtime(version, stock, cache=None):
    """CADNativeUI release (ui-lab/CADNativeUI/build_release.py): one tree with winemac.so,
    win32u.so, ntdll.so, wineserver, mshtml.dll, user32.dll (and ntdll.dll since 0.7.3) rebuilt,
    and the guest bridge for the macOS menu bar and Finder panels.

    A laboratory version directory holds the tree; a release package holds the modules, and the
    tree is made from the user's runtime in `cache`."""
    version = version.resolve(strict=True)
    manifest = json.loads((version / "runtime-manifest.json").read_text())
    if (version / "MetalSharp-Wine.app").is_dir():
        app = version / "MetalSharp-Wine.app/Contents"
    elif cache is not None:
        app = release_tree(version, manifest, stock, cache) / "Contents"
    else:
        raise RuntimeError("The release package needs runtime_cache in the config")
    modules = release_modules(manifest)
    for name, key in modules.items():
        path = module_path(name)
        if (digest(stock / path) != manifest[f"stock_{key}_sha256"]
                or digest(app / path) != manifest[f"{key}_sha256"]):
            raise RuntimeError(f"{name} differs from the CADNativeUI release build")
    bridge, com_bridge = version / "cadnativeui_bridge.exe", version / "SwBridge.exe"
    if digest(bridge) != manifest["bridge_sha256"]:
        raise RuntimeError("The CADNativeUI bridge differs from its release checksum")
    if "com_bridge_sha256" not in manifest:
        com_bridge = None  # a release without design tables
    elif digest(com_bridge) != manifest["com_bridge_sha256"]:
        raise RuntimeError("SwBridge.exe differs from its release checksum")
    return tree_wine(app, stock, tuple(modules)), bridge, com_bridge


# Documents SOLIDWORKS hands to the shell (BOM and table exports, PDFs, reports) open in
# the Mac application LaunchServices chooses: Excel or Numbers, Preview, Word or Pages.
MAC_DOCUMENTS = (".xlsx", ".xls", ".xlsm", ".csv", ".docx", ".doc", ".rtf", ".pptx", ".pdf", ".txt",
                 ".htm", ".html", ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".zip")
MAC_DOCUMENT_CLASS = "CADNativeUI.MacDocument"
# macOS font folders outside the home folder, read-only: system fonts, downloaded system font
# assets, fonts installed for all users.
MAC_FONT_DRIVES = (("S", "/System/Library/Fonts"), ("T", "/System/Library/AssetsV2"), ("L", "/Library/Fonts"))


def registry_defaults(path):
    """{lower-case key: default value or None} of a Wine registry file such as user.reg."""
    keys, key = {}, None
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if line.startswith("["):
                key = line[1:line.rindex("]")].replace("\\\\", "\\").lower()
                keys[key] = None
            elif key and line.startswith("@="):
                keys[key] = line[2:].strip().strip('"')
    return keys


def registry_values(path, key):
    """{lower-case name: data as the file has it} of one key of a Wine registry file; {} without the file or the key."""
    head, values, inside = f"[{key}]".replace("\\", "\\\\").lower(), {}, False
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return {}
    for line in lines:
        if line.startswith("["):
            inside = line.lower().startswith(head)
        elif inside and (match := re.match(r'"([^"]*)"=(.*)', line)):
            values[match[1].lower()] = match[2]
    return values


# Windows resizes child windows while they are dragged; Wine's prefixes come with that off. SOLIDWORKS's Task Pane
# then kept its width until the mouse button went up, and the frame drawn meanwhile was under the model view.
LIVE_RESIZING = [r"[HKEY_CURRENT_USER\Control Panel\Desktop]", '"DragFullWindows"="1"', ""]

# Fonts of Windows that macOS does not have. The Resources task pane (web content) asks for Segoe UI and the
# like; Wine found none and drew everything in a serif face. Arial is in every prefix.
FONT_REPLACEMENTS = [r"[HKEY_CURRENT_USER\Software\Wine\Fonts\Replacements]"] + [
    f'"{name}"="Arial"' for name in ("Segoe UI", "Segoe UI Semibold", "Segoe UI Light", "Tahoma", "Verdana",
                                      "Microsoft Sans Serif", "Calibri")] + [""]
# Faces, edges and vertices light up under the pointer: Options > Display > "Dynamic highlight from graphics view",
# on in a fresh SOLIDWORKS. Large Assembly Mode can turn it off, and a prefix in which it stayed off gave no answer to
# the pointer in any document. "hover_highlight": false in the config leaves the option as SOLIDWORKS has it.
def highlight_lines(product, cfg):
    if not cfg.get("hover_highlight", True):
        return []
    return [f"[{product.file_key}\\Edges]", '"Dynamic Highlight"=dword:00000001', ""]


# Files of the auto-recover (Options > Backup/Recover). SOLIDWORKS 2025 tries to write one at every interval, but refuses
# without a message while "Backup directory" is empty, though the setting is about backup copies. After four refusals it
# stops trying: AutoRecover Mode 0, AutoRecoverModeChanged 1. Its options page writes the folder when it is closed with OK;
# in a prefix where nobody did that the folder stays empty. Here it gets the folder SOLIDWORKS made in its own TEMP: with
# backups on, SOLIDWORKS removes old documents from it, so it must never be a folder of the user. A folder that is set is
# left alone, and so is auto-recover that the user switched off (AutoRecoverModeChanged 0).
# "recovery_folder": false in the config changes nothing.
def recovery_lines(product, cfg, prefix):
    if not cfg.get("recovery_folder", True):
        return []
    key = product.file_key + r"\General"
    now = registry_values(prefix / "user.reg", key.removeprefix("HKEY_CURRENT_USER\\"))
    if now.get("backup directory", '""') != '""':
        return []
    made = [made for made in (prefix / "drive_c/users").glob("*/AppData/Local/Temp/SWBackupDirectory/swxauto*")
            if made.is_dir() and not made.parents[4].is_symlink() and not made.parent.is_symlink()]
    if not made:
        return []  # before SOLIDWORKS's first start; the next one finds it
    folder = max(made, key=lambda made: made.stat().st_mtime).parent
    guest = "C:\\" + "\\".join(folder.relative_to(prefix / "drive_c").parts)
    if not guest.isascii():
        return []  # import_lines writes ASCII
    lines = [f"[{key}]", '"Backup directory"="' + guest.replace("\\", "\\\\") + '"']
    if (now.get("autorecover mode"), now.get("autorecovermodechanged")) == ("dword:00000000", "dword:00000001"):
        lines += ['"AutoRecover Mode"=dword:00000001', '"AutoRecoverModeChanged"=dword:00000000']
    return lines + [""]


# SOLIDWORKS draws the whole model again for each step of that highlight. A model that came out the same twice in a row is
# kept instead (patches/cadmetalgl-scene-reuse.patch; an older core ignores it). Only for SOLIDWORKS, where it was tried:
# FLAGS also serve the other programs. "scene_reuse": false in the config or --gl-env WINEMETALGL_SCENE_REUSE=0 turns it off.
def graphics_flags(cfg):
    return FLAGS | {"WINEMETALGL_SCENE_REUSE": "1" if cfg.get("scene_reuse", True) else "0"}


FORCE_RENDER_SYSTEM = "Force RenderSystem"
# Graphics presets of the Mac launcher: SOLIDWORKS's own options (Tools > Options > Display),
# written before the session; the user can still change them in SOLIDWORKS.
#   maximum: GL4 render system, RealView for every opened document (the bridge turns it on, a view
#            setting that does not modify the document), shadows, ambient occlusion.
#            Measured on MyCNC (733 parts, M4, 1800x943 view): 26.4 FPS mouse rotation.
#   balanced: GL4 render system, shadows; RealView as each document has it.
#   compatible: SOLIDWORKS's legacy OpenGL path, options unchanged.
# Full-scene anti-aliasing (--smooth-view) is a switch of its own: SOLIDWORKS asks for 8 samples, Apple GPUs have 4,
# which the CADMetalGL bridge gives it instead (patches/cadmetalgl-four-samples.patch). Of SOLIDWORKS' own options it
# is what smooths the edges: "anti-aliased edges" alone is GL_LINE_SMOOTH, which CADMetalGL does not draw.
# On a Retina display a picture of an engine assembly takes 35 ms with it and 20 without.
GRAPHICS_PRESETS = {
    "maximum": {"General": {"Display Shadows In Shaded Mode": 1, "Display Ambient Occlusion Shadows": 1},
                "Edges": {"Show Fullscene Anti Alias": 0, "Show Anti Alias Shaded Edges": 1}},
    "balanced": {"General": {"Display Shadows In Shaded Mode": 1, "Display Ambient Occlusion Shadows": 0},
                 "Edges": {"Show Fullscene Anti Alias": 0, "Show Anti Alias Shaded Edges": 1}},
    "compatible": {"Edges": {"Show Fullscene Anti Alias": 0}},
}
# Units of new documents (--new-units), as swUnitSystem_e. The bridge sets them in every document made from a
# template; templates and documents that are opened keep their own.
NEW_UNITS = {"mmgs": 5, "mks": 2, "cgs": 1, "ips": 3}
# SOLIDWORKS picks its interface language from the Windows display language among the installed
# lang folders, and Wine takes that from the locale.
SW_LOCALES = {
    "english": "en_US", "russian": "ru_RU", "chinese-simplified": "zh_CN", "chinese": "zh_TW",
    "german": "de_DE", "french": "fr_FR", "italian": "it_IT", "japanese": "ja_JP", "korean": "ko_KR",
    "spanish": "es_ES", "portuguese-brazilian": "pt_BR", "polish": "pl_PL", "czech": "cs_CZ",
    "turkish": "tr_TR",
}


def select_language(preferred, installed):
    by_code = {locale.split("_")[0]: name for name, locale in SW_LOCALES.items()}
    for tag in preferred:
        parts = tag.lower().replace("_", "-").split("-")
        name = by_code.get(parts[0])
        if parts[0] == "zh":
            name = "chinese" if set(parts[1:]) & {"hant", "tw", "hk", "mo"} else "chinese-simplified"
        if name in installed:
            return name
    return "english" if "english" in installed else None


def graphics_lines(preset, product, smooth=False):
    lines = []
    for key, values in GRAPHICS_PRESETS[preset].items():
        if key == "Edges" and preset != "compatible":
            values = values | {"Show Fullscene Anti Alias": int(smooth)}
        lines += [f"[{product.file_key}\\{key}]", *(f'"{name}"=dword:{value:08x}' for name, value in values.items()), ""]
    return lines


@contextmanager
def render_system(reg, product):
    r"""SOLIDWORKS's own "Force RenderSystem" option for the session.

    With Enhanced Graphics Performance on, SOLIDWORKS 2025 draws with its OpenGL 4.5 render system
    (sldrgl4u.dll: RealView, shadows, ambient occlusion, VBO geometry) only for GL vendors it
    recognises (Intel, AMD/ATI, NVIDIA). For "WineMetalGL" it fell back to the old immediate-mode
    module, where RealView never drew. sldappu.dll reads graphics\options "Force RenderSystem" and,
    when it is "true", takes the render system whatever the vendor. A value the user set is kept.
    """
    options = product.key + r"\graphics\options"
    original = reg.value(options, FORCE_RENDER_SYSTEM, missing=True)
    if original is not None:
        yield
        return
    reg.run("add", options, "/v", FORCE_RENDER_SYSTEM, "/t", "REG_SZ", "/d", "true", "/f")
    try:
        yield
    finally:
        reg.run("delete", options, "/v", FORCE_RENDER_SYSTEM, "/f", missing=True)


def metal_renderer(overlay, env):
    # Query the same renderer string as GL_RENDERER, including on the first launch of a prefix.
    if env.get("WINEMETALGL_RENDERER"):
        return env["WINEMETALGL_RENDERER"]
    try:
        renderer_string = CDLL(str(overlay / "aarch64-unix/libcadmetalgl.dylib")).wmgl_renderer_string
        renderer_string.restype = c_char_p
        return (renderer_string() or b"").decode("utf-8")
    except (OSError, AttributeError, UnicodeDecodeError):
        return ""


@contextmanager
def realview_profile(reg, overlay, env):
    """Supply SOLIDWORKS's per-renderer shader profile for the OpenGL 4 session."""
    if env.get("WINEMETALGL_DEV_MAX_VERSION") or env.get("WINEMETALGL_VENDOR", VENDOR_NAME) not in ("", VENDOR_NAME):
        yield
        return
    renderer = metal_renderer(overlay, env)
    # Use the driver name verbatim. It must fit in one registry key component.
    if not renderer.strip() or not renderer.isprintable() or "\\" in renderer:
        yield
        return
    key = ROOT_KEY + rf"\Gl2Shaders\Other\{renderer}"
    with ExitStack() as profile:
        # A fresh prefix needs the vendor profile as well. Normally graphics_profile has
        # already supplied it, after SOLIDWORKS recorded this adapter on an earlier run.
        if reg.run("query", VENDOR, "/v", "Workarounds", missing=True) is None:
            profile.enter_context(temporary_registry_value(reg, VENDOR, "Workarounds", "REG_DWORD", "0x0"))
        if reg.run("query", key, "/v", "Workarounds", missing=True) is None:
            # Match the working shader profile for CADMetalGL (issue #4).
            profile.enter_context(temporary_registry_value(reg, key, "Workarounds", "REG_DWORD", "0x32408"))
            print(f"RealView profile for {renderer}", flush=True)
        yield


@contextmanager
def mac_document_associations(reg, prefix):
    """Session-only shell associations for MAC_DOCUMENTS: winebrowser hands them to macOS open.

    They are machine keys: HKEY_CLASSES_ROOT in this Wine is HKLM\\Software\\Classes alone, and
    ShellExecute never saw associations under HKCU.  Extensions the prefix already associates
    keep their handler; what is added is taken away when the session ends."""
    user, machine = (registry_defaults(prefix / name) for name in ("user.reg", "system.reg"))
    root = "HKEY_LOCAL_MACHINE\\Software\\Classes\\"
    added = [f"[{root}{MAC_DOCUMENT_CLASS}\\shell\\open\\command]",
             '@="C:\\\\windows\\\\system32\\\\winebrowser.exe \\"%1\\""', ""]
    removed = [f"[-{root}{MAC_DOCUMENT_CLASS}]", ""]
    for extension in MAC_DOCUMENTS:
        key = f"software\\classes\\{extension}"
        if key not in machine or machine[key] == MAC_DOCUMENT_CLASS:
            removed += [f"[-{root}{extension}]", ""]
        elif machine[key] is None:
            # The key holds other values (a content type): only its default value is added.
            removed += [f"[{root}{extension}]", "@=-", ""]
        else:
            continue
        added += [f"[{root}{extension}]", f'@="{MAC_DOCUMENT_CLASS}"', ""]
    # Earlier launchers wrote them under HKCU, where a session that did not end cleanly left them.
    classes = "software\\classes\\"
    stale = [key.removeprefix(classes) for key, value in user.items()
             if key.startswith(classes + ".") and value == MAC_DOCUMENT_CLASS]
    if f"{classes}{MAC_DOCUMENT_CLASS.lower()}\\shell\\open\\command" in user:
        stale.append(MAC_DOCUMENT_CLASS)
    removed += [f"[-HKEY_CURRENT_USER\\Software\\Classes\\{name}]" for name in stale]
    reg.import_lines(added, prefix / "drive_c")
    try:
        yield
    finally:
        reg.import_lines(removed, prefix / "drive_c")


@contextmanager
def mapped_drive(prefix, letter, target, preserve=None):
    """Map a drive for this session; preserve() can retain our link after a failed teardown."""
    target = target.resolve(strict=True)
    drive = prefix / f"dosdevices/{letter.lower()}:"
    if drive.is_symlink() and drive.resolve() == target:
        yield
        return
    if drive.exists() or drive.is_symlink():
        raise RuntimeError(f"The {letter.upper()}: drive already maps another folder")
    drive.symlink_to(target, target_is_directory=True)
    try:
        yield
    finally:
        if (not preserve or not preserve()) and drive.is_symlink() and drive.resolve() == target:
            drive.unlink()


def cad_native_ui_runtime(config, prefix, stock, overlay, hashes, use_stock):
    version = config.resolve(strict=True).parent
    if version.name != "cadnativeui-v0.1":
        raise RuntimeError("The WineMac candidate requires its private experimental version directory")
    control_config = version.parent / "arm64-fex-v0.4.1-ui-stability/config.json"
    shared_lock = ui_experiment_lock(control_config, prefix, stock, overlay, hashes, False)
    if use_stock:
        return stock / "MacOS/wine", shared_lock

    # Tree from ui-lab/CADNativeUI/build.py, only winemac.so rebuilt.
    app = version / "MetalSharp-Wine.app/Contents"
    manifest = json.loads((version / "runtime-manifest.json").read_text())
    if (digest(stock / WINE_MODULES / "winemac.so") != manifest["stock_winemac_sha256"]
            or digest(app / WINE_MODULES / "winemac.so") != manifest["winemac_sha256"]):
        raise RuntimeError("WineMac checksum differs from the laboratory build")
    return tree_wine(app, stock, "winemac.so"), shared_lock


def sw_compat_runtime(config, stock):
    """Signed Wine tree with only win32u.so rebuilt (ui-lab/CADNativeUI/build_win32u.py)."""
    version = config.resolve(strict=True).parent.parent / "cadnativeui-swcompat-v0.3"
    app = version / "MetalSharp-Wine.app/Contents"
    manifest = json.loads((version / "runtime-manifest.json").read_text())
    if (digest(stock / WINE_MODULES / "win32u.so") != manifest["stock_win32u_sha256"]
            or digest(app / WINE_MODULES / "win32u.so") != manifest["win32u_sha256"]):
        raise RuntimeError("win32u.so differs from the SOLIDWORKS compatibility build")
    return tree_wine(app, stock, "win32u.so")


@contextmanager
def temporary_bundled_gecko(reg, runtime, drive):
    source = runtime / "share/wine/gecko/wine-gecko-2.47.4-x86_64"
    if (source.resolve(strict=True) != source or not (source / "xul.dll").is_file()
            or (source / "VERSION").read_text() != "Wine Gecko 2.47.4"):
        raise RuntimeError("Unexpected bundled Wine Gecko")
    parent = r"HKLM\Software\Wine\MSHTML"
    key = parent + r"\2.47.4"
    if reg.run("query", key, missing=True) is not None:
        raise RuntimeError("A Gecko registration already exists in the experimental slot")
    restore_key = key if reg.run("query", parent, missing=True) is not None else parent
    with tempfile.TemporaryDirectory(prefix="SWV3Gecko-", dir=drive) as temp:
        folder = Path(temp)
        (folder / "Gecko").symlink_to(source, target_is_directory=True)
        guest = fr"C:\{folder.name}\Gecko"
        try:
            reg.run("add", key, "/v", "GeckoPath", "/t", "REG_SZ", "/d", guest, "/f")
            if reg.value(key, "GeckoPath") != guest:
                raise RuntimeError("Temporary Gecko registration failed readback")
            yield
        finally:
            reg.run("delete", restore_key, "/f", missing=True)
            if reg.run("query", restore_key, missing=True) is not None:
                raise RuntimeError("Could not verify temporary Gecko registration rollback")


SESSION_OVER = 10  # cadnativeui_bridge.c: the user has quit and the main window is gone
LAST_STEPS = 30.0  # seconds SOLIDWORKS may stand still after that


def cpu_seconds(pid):
    clock = sp.run(["/bin/ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return sum(float(part) * 60 ** place for place, part in enumerate(reversed(clock.split(":")))) if clock else None


def wait_for_exit(program, bridge, patience=LAST_STEPS, pause=2.0):
    """Wait for SOLIDWORKS. A process that does nothing any more after its window has gone is ended:
    quitting while a file is being opened makes SOLIDWORKS lose its own order to quit, and it would
    stay behind unseen and take every later file. The bridge posts the order again (finish_quit in
    cadnativeui_bridge.c); this is for when that does not help either."""
    ended = threading.Event()

    def watch():
        code = bridge.wait()
        if code != SESSION_OVER:
            if program.returncode is None:
                print(f"The CADNativeUI bridge ended with {code}; SOLIDWORKS is not watched any more.", flush=True)
            return
        worked, since = cpu_seconds(program.pid), time.monotonic()
        while program.returncode is None:
            time.sleep(pause)
            seconds = cpu_seconds(program.pid)
            if seconds is None or worked is None:
                return
            if seconds - worked > 0.5:
                worked, since = seconds, time.monotonic()
            elif time.monotonic() - since >= patience and program.returncode is None:
                print("SOLIDWORKS closed its window but did not quit; its process is ended now.", flush=True)
                ended.set()
                program.terminate()
                return

    if bridge:
        threading.Thread(target=watch, daemon=True).start()
    result = program.wait()
    return 0 if ended.is_set() else result


def main():
    from launcher_runtime import (apply_locale, DESKTOP_KEY, ENGLISH_MENUS, LaunchSteps, publish_session,
                                  record_usage, session_bridge, UI_LANGUAGES)
    from menu_icons import menu_icons
    import design_tables
    import mac_apps
    import drawing_pdf

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="Local JSON; do not commit it")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Validate paths and binaries; no Wine launch")
    mode.add_argument("--check-profile", action="store_true", help="Check reversible profile without opening CAD")
    mode.add_argument("--initialize-adapter", action="store_true",
                      help="Launch the matching overlay without the M4 profile to record the real adapter")
    parser.add_argument("--taskpane-candidate", action="store_true",
                        help="Opt into the isolated Task Pane bridge and temporary Gecko")
    backend = parser.add_mutually_exclusive_group()
    backend.add_argument("--stock-winemac", action="store_true",
                         help="Use the original signed WineMac (the CADNativeUI launcher's default)")
    backend.add_argument("--native-winemac", action="store_true",
                         help="Opt into the experimental CADNativeUI WineMac driver")
    parser.add_argument("--taskpane-gecko", action="store_true",
                        help="Use the bundled Gecko in this CADNativeUI session")
    parser.add_argument("--sw-compat", action="store_true",
                        help="Original WineMac with the rebuilt win32u and CADNATIVEUI_SW_COMPAT=1 "
                             "(PropertyManager capture and header rules)")
    parser.add_argument("--render-system", action="store_true",
                        help="Set SOLIDWORKS's Force RenderSystem option for the session (GL4 engine, RealView)")
    parser.add_argument("--gl-stats", action="store_true",
                        help="Log every presented frame's time to ~/Library/Logs/WineMetalGL (FPS measurement)")
    parser.add_argument("--jit-names", action="store_true",
                        help="FEX names its translated code in /tmp/perf-PID.map, so that tools/cadperf can tell "
                             "which SOLIDWORKS function a sample is in (diagnostics; slower)")
    parser.add_argument("--gl-log", metavar="LEVELS",
                        help="WINEMETALGL_LOG levels for the session, such as wine:3,driver:2 (diagnostics)")
    parser.add_argument("--gl-env", metavar="NAME=VALUE", action="append", default=[],
                        help="Extra WINEMETALGL_* or CADMETALGL_* variable for the session (diagnostics)")
    parser.add_argument("--graphics", choices=sorted(GRAPHICS_PRESETS),
                        help="Graphics preset of the Mac launcher (implies --render-system unless compatible)")
    language = parser.add_mutually_exclusive_group()
    language.add_argument("--sw-language", metavar="NAME",
                          help="SOLIDWORKS interface language: an installed lang folder such as english or russian")
    language.add_argument("--preferred-languages", metavar="TAGS",
                          help="Ordered macOS language tags, separated by commas")
    parser.add_argument("--smooth-view", action="store_true",
                        help="Full-scene anti-aliasing with the 4 samples Apple GPUs have (not with --graphics compatible)")
    parser.add_argument("--new-units", choices=sorted(NEW_UNITS),
                        help="Unit system of new documents: millimetres, metres (SI), centimetres or inches")
    parser.add_argument("--open-in-running", action="store_true",
                        help="Hand the models to the SOLIDWORKS session already running in this prefix")
    parser.add_argument("models", nargs="*")
    args = parser.parse_args()
    if args.graphics and args.graphics != "compatible":
        args.render_system = True
    cfg = json.loads(args.config.read_text())
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise RuntimeError("Run using native Apple Silicon Python 3.11+")
    runtime = Path(cfg["runtime_app"]).expanduser().resolve(strict=True) / "Contents"
    prefix_path = Path(cfg["prefix"]).expanduser().absolute()
    prefix = prefix_path.resolve(strict=True)
    ui_experiment = cfg.get("ui_experiment") is True
    native_ui = cfg.get("cad_native_ui") is True
    release = cfg.get("cadnativeui_release")
    if release and (ui_experiment or native_ui or args.taskpane_candidate or args.initialize_adapter):
        parser.error("The CADNativeUI release configuration does not combine with laboratory modes")
    if (args.stock_winemac or args.native_winemac or args.taskpane_gecko or args.sw_compat) and not native_ui:
        parser.error("WineMac and Gecko controls require the private CADNativeUI configuration")
    if args.sw_compat and args.native_winemac:
        parser.error("--sw-compat uses the original WineMac")
    if native_ui and (ui_experiment or args.initialize_adapter or args.check_profile):
        parser.error("CADNativeUI shares the current lab settings and v0.4.1 overlay")
    if args.taskpane_candidate and not ui_experiment:
        parser.error("--taskpane-candidate requires the private UI experiment")
    if ui_experiment and not args.taskpane_candidate:
        overlay = args.config.resolve(strict=True).parent.parent / "cadmetalgl-10fps-mt-v0.1/overlay"
        overlay = overlay.resolve(strict=True)
    else:
        overlay = Path(cfg["overlay"]).expanduser().resolve(strict=True)
    wine, server = (runtime / "MacOS" / name for name in ("wine", "wineserver"))
    product = Product(cfg)
    exe = product.executable(prefix)
    if (prefix.is_relative_to(Path("/Applications")) or prefix != prefix_path
            or not exe.is_file() or exe.resolve() != exe or not (prefix / "system.reg").is_file()):
        raise RuntimeError("Use a separate, real ARM64/FEX prefix holding a licensed installation")
    if not (runtime / "lib/wine/aarch64-unix/libarm64ecfex.so").is_file():
        raise RuntimeError("This runner does not have the ARM64EC FEX module")
    if exe.stat().st_nlink != 1 and cfg.get("expected_sldworks_sha256") is None:
        raise RuntimeError("Set expected_sldworks_sha256 for this shared installation")
    if cfg.get("expected_sldworks_sha256") and digest(exe) != cfg["expected_sldworks_sha256"]:
        raise RuntimeError("Unexpected SOLIDWORKS executable")
    overlay_hashes = verify_overlay(overlay)
    lock_path = Path(cfg.get("lock", prefix / ".swv3-fex.lock")).expanduser()
    if ui_experiment:
        lock_path = ui_experiment_lock(args.config, prefix, runtime, overlay, overlay_hashes,
                                       args.taskpane_candidate)
        case = "Task Pane candidate" if args.taskpane_candidate else "22.7 FPS checkpoint"
        print(f"UI experiment profile: {case}", flush=True)
        sp.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", runtime.parent], check=True)
    if native_ui:
        wine, lock_path = cad_native_ui_runtime(args.config, prefix, runtime, overlay, overlay_hashes,
                                                not args.native_winemac)
        mode = "native surface transactions" if args.native_winemac else "original WineMac"
        if args.sw_compat:
            wine = sw_compat_runtime(args.config, runtime)
            mode += ", SOLIDWORKS compatibility win32u"
        print(f"CADNativeUI launcher: {mode}", flush=True)
    bridge = com_bridge = None
    if args.preferred_languages:
        installed = {name for name in SW_LOCALES if (exe.parent / "lang" / name).is_dir()}
        args.sw_language = select_language(args.preferred_languages.split(","), installed)
    if args.sw_language and (args.sw_language not in SW_LOCALES or not (
            exe.parent / "lang" / args.sw_language).is_dir()):
        parser.error(f"SOLIDWORKS has no installed {args.sw_language!r} interface language")
    if args.open_in_running and not (release and args.models):
        parser.error("--open-in-running takes the models of a CADNativeUI release session")
    if release:
        cache = Path(cfg["runtime_cache"]).expanduser() if cfg.get("runtime_cache") else None
        wine, bridge, com_bridge = release_runtime(Path(release).expanduser(), runtime, cache)
        server = wine.with_name(WINE_SERVER.name)
        print("CADNativeUI release: macOS menu bar, Finder panels, partial flush, PropertyManager fixes",
              flush=True)
    for path in (wine, server):
        sp.run(["/usr/bin/lipo", "-verify_arch", "arm64", path], check=True)
    if args.check:
        print("ARM64 launcher, overlay and installed executable checks passed; no prefix changes.")
        return 0
    sidecars = (("opengl32.dll", exe.parent / "opengl32.dll"), ("cadmetalgl.dll", exe.parent / "cadmetalgl.dll"))
    compat = {"wbemprox.dll": "wbem/wbemprox.dll", "msvcp140_atomic_wait.dll": "msvcp140_atomic_wait.dll",
              # Wine's glu32 has no NURBS renderer: gluNewNurbsRenderer returns NULL and the rest is
              # assert(0), and SOLIDWORKS draws Equation Driven Curves with gluNurbsCurve. A config
              # "glu32.dll" names a glu32 with Mesa GLU's NURBS (ui-lab/CADNativeUI/build_glu32.py);
              # without the key the runtime's own glu32 is used.
              "glu32.dll": "glu32.dll"}
    env = {k:v for k,v in os.environ.items() if not k.startswith(
           ("WINE", "FEX", "DYLD_", "METALSHARP", "CX_", "COR_", "CORECLR_", "CADMETALGL_", "SWV3_WMGL_", "CADNATIVEUI_"))}
    env.update(graphics_flags(cfg))
    if args.gl_stats:
        env.update(WINEMETALGL_STATS="1", WINEMETALGL_LOG="perf:2")
    if args.gl_log:
        env["WINEMETALGL_LOG"] = args.gl_log
    for item in args.gl_env:
        name, sep, value = item.partition("=")
        if not sep or not name.startswith(("WINEMETALGL_", "CADMETALGL_")):
            parser.error(f"--gl-env takes WINEMETALGL_NAME=VALUE or CADMETALGL_NAME=VALUE, not {item!r}")
        env[name] = value
    if args.jit_names:
        env["FEX_BLOCKJITNAMING"] = "1"
    if ui_experiment or native_ui:
        env["XDG_CACHE_HOME"] = str(lock_path.parent.parent / "cache")
    if args.taskpane_candidate:
        env["SWV3_WMGL_TASKPANE_EVENTS"] = "1"
    overrides = "concrt140=n,b;winedbg.exe=d;opengl32=n,b;cadmetalgl=n,b"
    for name in compat:
        if name in cfg:
            overrides += ";" + name.removesuffix(".dll") + "=n,b"
    if "msvcp140_atomic_wait.dll" in cfg:
        env["CADMETALGL_STL_WORKERS"] = "1"
    env.update(WINEPREFIX=str(prefix), WINESERVER=str(server), WINEDLLPATH=str(overlay),
               WINEDLLOVERRIDES=overrides, WINEDEBUG="-all,err+all")
    if release:
        # What macOS calls the processes (menu bar, Dock, Activity Monitor) instead of the Wine bundle's name.
        env.update(CADNATIVEUI_APP_NAME=product.name, CADNATIVEUI_APP_EXE=exe.name)
    def drain(timeout):
        sp.run([server, "-w"], env=env, check=True, timeout=timeout)
    if args.models:
        # Only pass already accessible Windows paths; do not expose the whole Mac as Z:.
        if any(not re.match(r"^[A-Za-z]:\\", item) for item in args.models):
            raise RuntimeError("Supply Windows drive paths already mapped in your FEX prefix")
    if args.open_in_running:
        running = session_bridge(prefix, lock_path, bridge.name, product.guest)
        if running is None or not running.is_file() or digest(running) != digest(bridge):
            return 5
        guest = fr"C:\{running.parent.name}\{bridge.name}"
        return sp.run([wine, guest, "--open", *args.models], env=env, cwd=prefix / "drive_c",
                      stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=120).returncode
    with ExitStack() as stack:
        stack.enter_context(lock(lock_path))
        steps = LaunchSteps(None if args.check_profile else cfg.get("steps_file"))
        steps.write("environment", "running")
        drain(30)  # services of a program that just ended here leave after a few seconds
        # A session that was killed or crashed left its registry rollback undone. Under the lock no other
        # session owns it, so finish it now; anything unexpected still stops the launch, backups kept.
        recover_interrupted_profile(Registry(wine, env), prefix / "drive_c")
        require_no_interrupted_profile(prefix / "drive_c")
        for name, target in sidecars:
            stack.enter_context(staged_dll(overlay / "aarch64-windows" / name, target,
                                         cfg.get("original_sidecars", {}).get(name)))
        for name, target in compat.items():
            if name in cfg:
                stack.enter_context(staged_dll(Path(cfg[name]).expanduser().resolve(strict=True),
                                  prefix / "drive_c/windows/system32" / target))
        if not args.check_profile and cfg.get("local_workspace"):
            stack.enter_context(mapped_drive(prefix, "W", Path(cfg["local_workspace"]).expanduser()))
        if release and not args.check_profile and cfg.get("home_drive", "H"):
            # Finder panels save and open anywhere in the home folder.
            stack.enter_context(mapped_drive(prefix, cfg.get("home_drive", "H"), Path.home()))
        if release and not args.check_profile and cfg.get("root_drive", "Z"):
            # Every other place of the Mac (external disks in /Volumes, network shares, Shared, /tmp): documents
            # there open and save like the ones in the home folder. Wine takes the drive with the longest
            # matching folder, so H: and W: still win inside them.
            stack.enter_context(mapped_drive(prefix, cfg.get("root_drive", "Z"), Path("/")))
        if release and not args.check_profile:
            # WPF makes a URI of every font file path. A macOS font outside all drives only has
            # a \\??\\unix path, and the Dimension PropertyManager died on it (UriFormatException
            # while measuring ⌀ with a fallback font). Read-only system font folders get letters.
            for letter, folder in MAC_FONT_DRIVES:
                if Path(folder).is_dir():
                    stack.enter_context(mapped_drive(prefix, letter, Path(folder)))
        reg = Registry(wine, env)
        if args.sw_language and not args.check_profile:
            locale = SW_LOCALES[args.sw_language].replace("_", "-")
            stack.enter_context(temporary_registry_value(reg, DESKTOP_KEY, UI_LANGUAGES,
                                                         "REG_MULTI_SZ", locale))
            english = "0x1" if args.sw_language == "english" else "0x0"
            stack.enter_context(temporary_registry_value(reg, product.key + r"\General", ENGLISH_MENUS,
                                                         "REG_DWORD", english))
        if release and not args.check_profile:
            stack.enter_context(mac_document_associations(reg, prefix))
            # "linked_apps" in the config: documents open in the Mac application the user chose.
            stack.enter_context(mac_apps.linked_applications(
                reg, cfg, Path(__file__).resolve().parent / "cad-open.sh",
                args.config.parent / "linked-apps.tsv", env))
        if args.render_system and not args.check_profile:
            stack.enter_context(render_system(reg, product))
        preferences = graphics_lines(args.graphics, product, args.smooth_view) if args.graphics else []
        if release:
            preferences += LIVE_RESIZING + FONT_REPLACEMENTS + highlight_lines(product, cfg)
            preferences += recovery_lines(product, cfg, prefix)
        if preferences and not args.check_profile:
            reg.import_lines(preferences, prefix / "drive_c")
        if args.taskpane_candidate or args.taskpane_gecko:
            stack.enter_context(temporary_bundled_gecko(reg, runtime, prefix / "drive_c"))
        if not (args.initialize_adapter or native_ui):
            stack.enter_context(graphics_profile(reg, prefix / "drive_c", optional=bool(release)))
        if release and args.render_system and not args.check_profile:
            stack.enter_context(realview_profile(reg, overlay, env))
        try:
            if args.check_profile:
                result = 0
            else:
                process_env = env.copy()
                if native_ui and args.native_winemac:
                    process_env.update(CADNATIVEUI_TRANSACTIONS="1", CADNATIVEUI_TRACE="1")
                if args.sw_compat:
                    process_env["CADNATIVEUI_SW_COMPAT"] = "1"
                if release:
                    # CADNATIVEUI_MAC_COMMIT: memory figures that follow macOS memory management
                    # (ui-lab/CADNativeUI/build_ntdll.py), so SOLIDWORKS no longer warns of
                    # critically low memory while macOS still has room.
                    process_env.update(CADNATIVEUI_TRANSACTIONS="1", CADNATIVEUI_SW_COMPAT="1",
                                       CADNATIVEUI_NATIVE_MENU="1", CADNATIVEUI_MAC_KEYS="1",
                                       CADNATIVEUI_MAC_COMMIT="1")
                    # CADNATIVEUI_WINDOW_TREE_CACHE: GetWindow answers from win32u.so while the
                    # rebuilt wineserver counts no window tree change (build_wineserver.py).
                    # "window_tree_cache": false in the config asks the server every time again.
                    if cfg.get("window_tree_cache", True):
                        process_env["CADNATIVEUI_WINDOW_TREE_CACHE"] = "1"
                    # CADNATIVEUI_EXEC_TRACKING: the rebuilt ntdll.dll keeps FEX's list of executable
                    # memory with Wine's, so x64 code no longer dies "execute access" in executable pages
                    # (ui-lab/CADNativeUI/build_pe.py). "exec_tracking": false in the config does as the
                    # signed ntdll.dll does.
                    if cfg.get("exec_tracking", True):
                        process_env["CADNATIVEUI_EXEC_TRACKING"] = "1"
                    # CADNATIVEUI_FLUSH_TRYLOCK: a window surface flush of winemac.so waits only briefly for
                    # a window's data, as win32u may hold the user lock (ui-lab/CADNativeUI/build.py);
                    # SOLIDWORKS hung opening an assembly. "flush_trylock": false waits as before.
                    if cfg.get("flush_trylock", True):
                        process_env["CADNATIVEUI_FLUSH_TRYLOCK"] = "1"
                    # CADNATIVEUI_FRAME_EDGES: the main window is resized by a band inside each edge and
                    # corner (ui-lab/CADNativeUI/win32u-solidworks-frame-edges.patch); before, only by a
                    # line of one pixel. "frame_edges": false in the config does as before.
                    if cfg.get("frame_edges", True):
                        process_env["CADNATIVEUI_FRAME_EDGES"] = "1"
                    # winemac.so drops a command of the macOS menu bar while a dialog of SOLIDWORKS has
                    # disabled its window, or when its menu has changed (winemac-native-menu-target.patch).
                    # "menu_guard": false delivers every command as before.
                    if not cfg.get("menu_guard", True):
                        process_env["CADNATIVEUI_MENU_GUARD"] = "0"
                    if com_bridge and cache and design_tables_enabled(cfg):
                        process_env["CADNATIVEUI_DESIGN_TABLES"] = "1"
                    if cfg.get("menu_icons", True) and cache:
                        icons = menu_icons(exe.parent, cache.parent / "menu-icons")
                        if icons:
                            process_env["CADNATIVEUI_MENU_ICONS"] = str(icons)
                if args.graphics == "maximum":
                    process_env["CADNATIVEUI_REALVIEW"] = "1"
                if args.new_units:
                    process_env["CADNATIVEUI_NEW_UNITS"] = str(NEW_UNITS[args.new_units])
                if args.sw_language:
                    apply_locale(process_env, SW_LOCALES[args.sw_language])
                    process_env["CADNATIVEUI_LANGUAGE"] = SW_LOCALES[args.sw_language]
                if cfg.get("shutdown_helper"):
                    helper = Path(cfg["shutdown_helper"]).expanduser().resolve(strict=True)
                    if digest(helper) != cfg["shutdown_helper_sha256"]:
                        raise RuntimeError("The shutdown helper did not match its release checksum")
                    temp_path = Path(stack.enter_context(tempfile.TemporaryDirectory(
                                      prefix="SWV3Shutdown-", dir=prefix / "drive_c")))
                    shutil.copyfile(helper, temp_path / "WpfShutdownProfiler.dll")
                    guest_profiler = fr"C:\{temp_path.name}\WpfShutdownProfiler.dll"
                    process_env.update(COR_ENABLE_PROFILING="1",
                                       COR_PROFILER="{86A1CA73-3E58-4AB7-B760-E6B0799152C1}",
                                       COR_PROFILER_PATH=guest_profiler, COR_PROFILER_PATH_64=guest_profiler)
                recorder = watcher = helper = None
                if release and cfg.get("incidents"):
                    guest_watcher = release_watcher(Path(release).expanduser())
                    if guest_watcher:
                        settings = [f"graphics={args.graphics}", f"smooth_view={args.smooth_view}",
                                    f"language={args.sw_language}", f"year={product.year}"]
                        # Left after `drain`, when the recorder of a crash has finished too.
                        recorder = stack.enter_context(incidents.Recorder(
                            prefix, guest_watcher, Path(cfg["incidents"]).expanduser(), reg, exe.name, settings,
                            say=lambda text: print(text, flush=True)))
                cad = sp.Popen([wine, product.guest, *args.models],
                               env=process_env, cwd=exe.parent)
                steps.write("environment", "ok")
                steps.write("start", "running")
                with ExitStack() as session:
                    try:
                        if bridge:
                            bridge_dir = Path(stack.enter_context(tempfile.TemporaryDirectory(
                                              prefix="CADNativeUI-", dir=prefix / "drive_c")))
                            shutil.copyfile(bridge, bridge_dir / bridge.name)
                            (bridge_dir / "requests").mkdir()
                            session.enter_context(publish_session(prefix, lock_path, cad, bridge_dir))
                            bridge_env = {k: v for k, v in process_env.items()
                                          if not k.startswith(("COR_", "CADNATIVEUI_NATIVE_MENU"))}
                            helper = sp.Popen([wine, fr"C:\{bridge_dir.name}\{bridge.name}"], env=bridge_env,
                                              cwd=prefix / "drive_c", stdout=sp.PIPE, stderr=sp.DEVNULL, text=True)
                            threading.Thread(target=steps.follow, args=(helper.stdout,), daemon=True).start()
                            print_jobs = cfg.get("print_jobs")
                            if com_bridge and cache and (print_jobs or "CADNATIVEUI_DESIGN_TABLES" in process_env):
                                shutil.copyfile(com_bridge, bridge_dir / com_bridge.name)
                                state = cache.parent / "design-tables"
                                handlers = {}
                                if print_jobs:
                                    printer = drawing_pdf.Printing(prefix, bridge_dir / "print", print_jobs,
                                                                   lambda text: print(text, flush=True))
                                    handlers = dict.fromkeys(drawing_pdf.KINDS, printer)
                                session.callback(design_tables.serve(
                                    wine, fr"C:\{bridge_dir.name}\{com_bridge.name}", bridge_env, prefix,
                                    design_tables.Words(exe.parent, args.sw_language), state,
                                    (bridge_dir / "requests", state / "requests"), design_tables.settings(args.config),
                                    lambda: helper.poll() is None, handlers=handlers))
                        if recorder:
                            watcher = recorder.watch(wine, process_env, cad.pid)
                        with record_usage(cfg.get("usage_file")):
                            result = wait_for_exit(cad, helper)
                        if recorder:
                            recorder.result = result
                    finally:
                        if watcher:
                            # It leaves by itself once SOLIDWORKS has gone.
                            try:
                                watcher.wait(timeout=5)
                            except sp.TimeoutExpired:
                                watcher.terminate()
                        if helper:
                            # The bridge leaves within a poll interval once the frame is gone.
                            try:
                                helper.wait(timeout=20)
                            except sp.TimeoutExpired:
                                helper.terminate()
                                helper.wait(timeout=10)
        finally:
            try:
                drain(45)
            except sp.TimeoutExpired:
                # The exclusive lock was held and this prefix was idle when acquired.
                # Stop only the local server we started before restoring its DLLs.
                sp.run([server, "-k"], env=env, check=True, timeout=15)
                drain(30)
    drain(30)
    if args.check_profile:
        print("Temporary Workarounds=0 readback and original profile restoration passed.")
    return result


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
        raise SystemExit(f"SOLIDWORKS ARM64: {error}") from None
