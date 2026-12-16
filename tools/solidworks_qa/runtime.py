"""Run the product launcher in a private APFS copy of a managed laboratory prefix."""
from contextlib import contextmanager, ExitStack
import importlib
import os
from pathlib import Path, PureWindowsPath
import platform
import plistlib
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import time

from .engine import ROOT, Violation, load, require, sha, write
from .gear import Gear

FEX = ROOT / "experiments/native-arm64-fex"
TEMPLATE = r"C:\ProgramData\SOLIDWORKS\SOLIDWORKS 2025\templates\Part.PRTDOT"


def command(args, folder, name, timeout, **kwargs):
    with (folder / f"{name}.log").open("wb") as file:
        try:
            rc = sp.run(args, stdout=file, stderr=sp.STDOUT, timeout=timeout, **kwargs).returncode
        except sp.TimeoutExpired as error:
            raise Violation(f"{name}.timeout", f"{name} exceeded {timeout} seconds") from error
    require(rc == 0, f"{name}.exit", f"{name} returned {rc}; see {name}.log")


def modules():
    if str(FEX) not in sys.path:
        sys.path.insert(0, str(FEX))
    return importlib.import_module("solidworks_com")


def isolated_env():
    return {k: v for k, v in os.environ.items() if not k.startswith(
        ("WINE", "FEX", "DYLD_", "METALSHARP", "CX_", "COR_", "CORECLR_", "CADMETALGL_", "SWV3_", "CADNATIVEUI_"))}


def cdhash(app):
    sp.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], check=True, timeout=90)
    info = sp.check_output(["/usr/bin/codesign", "-dv", "--verbose=4", app], stderr=sp.STDOUT,
                           text=True, timeout=15)
    return next(line for line in info.splitlines() if line.startswith("CDHash="))


class Mac:
    def __init__(self, lab, slot, runtime, app, archives):
        if platform.system() != "Darwin" or platform.machine() != "arm64":
            raise RuntimeError("The Mac adapter requires Apple Silicon")
        self.managed = lab.resolve(strict=True) / ".local/managed"
        if slot not in {"dev-v070", "specapc-sw2025"}:
            raise RuntimeError("Select a dedicated managed QA seed (dev-v070 or specapc-sw2025)")
        self.slot = slot
        seed = self.managed / "prefixes" / slot / "prefix"
        self.seed = seed.resolve(strict=True)
        if seed != self.seed:
            raise RuntimeError("The seed may not be a symlink")
        state = Path.home() / "Library/Application Support/SOLIDWORKS ARM64/config.json"
        if state.is_file() and Path(load(state).get("prefix", ".")).expanduser().resolve() == self.seed:
            raise RuntimeError("The configured stable installation cannot be used as seed")
        self.runtime = runtime.resolve(strict=True)
        self.app, self.archives = app, archives

    @contextmanager
    def package(self):
        import fcntl
        with ExitStack() as stack:
            lock = self.managed / "locks/qa-pipeline.lock"
            fd = os.open(lock, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            stack.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            work = stack.enter_context(tempfile.TemporaryDirectory(prefix="sw-qa-engine-"))
            archives = {}
            if self.archives:
                zip_file = next(file for file in self.archives if file.suffix == ".zip")
                dmg = next(file for file in self.archives if file.suffix == ".dmg")
                archives = {file.name: sha(file) for file in self.archives}
                sp.run(["/usr/bin/ditto", "-x", "-k", zip_file, work], check=True, timeout=90)
                app, = Path(work).glob("*.app")
                mount = Path(work) / "dmg"
                mount.mkdir()
                sp.run(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, dmg],
                       check=True, timeout=60, stdout=sp.DEVNULL)
                try:
                    other, = mount.glob("*.app")
                    if cdhash(app) != cdhash(other):
                        raise RuntimeError("The release DMG and ZIP hold different signed apps")
                finally:
                    sp.run(["/usr/bin/hdiutil", "detach", mount], check=True, timeout=60, stdout=sp.DEVNULL)
            else:
                app = self.app.resolve(strict=True)
            self.engine = app / "Contents/Resources/engine"
            self.cache = Path(work) / "cache"
            modules()
            launch = importlib.import_module("launch")
            native = self.engine / "cadnativeui"
            self.wine, _, self.bridge = launch.release_runtime(native, self.runtime / "Contents", self.cache)
            self.server = self.wine.with_name("wineserver")
            template = self.seed / "drive_c" / Path(*PureWindowsPath(TEMPLATE).parts[1:])
            self.compat = load(self.engine / "compat/checksums.json")
            for name in ("WpfShutdownProfiler.dll", "wbemprox.dll", "msvcp140_atomic_wait.dll", "glu32.dll"):
                if sha(self.engine / "compat" / name) != self.compat.get(name):
                    raise RuntimeError(f"Compatibility module does not match the candidate manifest: {name}")
            with (app / "Contents/Info.plist").open("rb") as stream:
                package_version = plistlib.load(stream).get("CFBundleShortVersionString")
            yield {"archives": archives, "launcher": sha(self.engine / "launch.py"), "package_version": package_version,
                   "overlay_manifest": launch.read_hashes(self.engine / "overlay"),
                   "native_manifest": load(native / "runtime-manifest.json"),
                   "compat_manifest": self.compat,
                   "settings": {"os": platform.mac_ver()[0], "machine": platform.machine(),
                                "chip": sp.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip(),
                                "ram_bytes": int(sp.check_output(["sysctl", "-n", "hw.memsize"], text=True)),
                                "graphics": "maximum", "language": "english",
                                "sldworks_sha256": sha(self.seed / "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe"),
                                "template_sha256": sha(template)}}

    @contextmanager
    def clone(self):
        import fcntl
        locks = [self.managed / f"locks/prefix.{self.slot}.lock", self.seed / ".swv3-fex.lock"]
        with tempfile.TemporaryDirectory(prefix="qa-prefix-", dir=self.managed) as work:
            prefix = Path(work) / "prefix"
            with ExitStack() as stack:
                for path in locks:
                    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                    stack.callback(os.close, fd)
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                sp.run(["/bin/cp", "-cR", self.seed, prefix], check=True, timeout=120)
            marker = prefix / importlib.import_module("launcher_runtime").SESSION_FILE
            marker.unlink(missing_ok=True)
            drives = prefix / "dosdevices"
            if drives.is_symlink() or (drives / "c:").resolve() != prefix / "drive_c" or (prefix / "drive_c").is_symlink():
                raise RuntimeError("The QA clone has an unexpected C: mapping")
            for drive in drives.iterdir():
                if drive.name != "c:":
                    if not drive.is_symlink():
                        raise RuntimeError("Unexpected drive mapping in QA clone")
                    drive.unlink()
            for path in (prefix / "drive_c/users").glob("*/*"):
                if path.is_symlink() and not path.resolve().is_relative_to(prefix):
                    path.unlink()
                    path.mkdir()
            for base, directories, files in os.walk(prefix / "drive_c"):
                for name in directories + files:
                    path = Path(base) / name
                    if path.is_symlink() and not path.resolve().is_relative_to(prefix):
                        raise RuntimeError(f"External Windows filesystem link: {path.relative_to(prefix)}")
            env = isolated_env() | {"WINEPREFIX": str(prefix), "WINESERVER": str(self.server),
                                     "WINEDEBUG": "-all,err+all", "XDG_CACHE_HOME": str(Path(work) / "cache")}
            try:
                yield prefix, env
            finally:
                try:
                    sp.run([self.server, "-w"], env=env, timeout=10, check=True)
                except (sp.TimeoutExpired, sp.CalledProcessError):
                    sp.run([self.server, "-k"], env=env, timeout=15, check=True)
                    sp.run([self.server, "-w"], env=env, timeout=15, check=True)

    def gear(self, folder, extended=False):
        with self.clone() as (prefix, env):
            config = prefix.parent / "config.json"
            compat = {Path(relative).name: str(self.engine / relative)
                      for relative in ("compat/glu32.dll", "compat/wbemprox.dll", "compat/msvcp140_atomic_wait.dll")
                      if (self.engine / relative).is_file()}
            write(config, {"prefix": str(prefix), "home_drive": False, "runtime_app": str(self.runtime),
                           "runtime_cache": str(self.cache), "overlay": str(self.engine / "overlay"),
                           "cadnativeui_release": str(self.engine / "cadnativeui"),
                           "shutdown_helper": str(self.engine / "compat/WpfShutdownProfiler.dll"),
                           "shutdown_helper_sha256": self.compat["WpfShutdownProfiler.dll"],
                           "menu_icons": False, "design_tables": {"enabled": False}, **compat})
            guest = PureWindowsPath("C:/QA-Gear")
            work = prefix / "drive_c/QA-Gear"
            work.mkdir()
            shutil.copyfile(self.bridge, work / "SwBridge.exe")
            with (folder / "launcher.log").open("wb") as log:
                with sp.Popen([sys.executable, "-B", self.engine / "launch.py", "--config", config,
                               "--graphics", "maximum", "--sw-language", "english"], stdout=log,
                              stderr=sp.STDOUT, env=env, cwd=prefix.parent) as launcher:
                    try:
                        # The launcher drains Wine before starting CAD. Starting the COM child
                        # during that drain can keep this same wineserver artificially alive.
                        marker = prefix / importlib.import_module("launcher_runtime").SESSION_FILE
                        until = time.monotonic() + 90
                        while not marker.is_file() and launcher.poll() is None and time.monotonic() < until:
                            time.sleep(0.25)
                        require(marker.is_file() and load(marker).get("owner") == launcher.pid,
                                "gear.launcher.marker", "The QA launcher did not publish its owned session")
                        result = run_gear([self.wine, str(guest / "SwBridge.exe")], env, work, guest,
                                          folder, TEMPLATE, launcher, extended)
                        try:
                            code = launcher.wait(timeout=45)
                        except sp.TimeoutExpired as error:
                            raise Violation("gear.shutdown.timeout", "The QA launcher did not exit in 45 seconds") from error
                        require(code == 0, "gear.shutdown.exit", f"The QA launcher exited with {code}")
                        output = (folder / "launcher.log").read_text(errors="replace")
                        require("closed its window but did not quit" not in output,
                                "gear.shutdown.forced", "SOLIDWORKS required the launcher's forced-exit fallback")
                        return result
                    finally:
                        try:
                            launcher.wait(timeout=12)
                        except sp.TimeoutExpired:
                            launcher.send_signal(signal.SIGTERM)
                            try:
                                launcher.wait(timeout=25)
                            except sp.TimeoutExpired:
                                launcher.kill()

    def glu(self, folder):
        with self.clone() as (prefix, env):
            host = prefix / "drive_c/QA-GLU"
            host.mkdir()
            target = host / "glu_nurbs_test.exe"
            command(["x86_64-w64-mingw32-gcc", "-O2", FEX / "tests/glu_nurbs_test.c",
                     "-o", target, "-lglu32", "-lopengl32", "-lgdi32", "-luser32"], folder, "compile-glu", 45)
            for name, source in {"opengl32.dll": "overlay/aarch64-windows/opengl32.dll",
                                 "cadmetalgl.dll": "overlay/aarch64-windows/cadmetalgl.dll",
                                 "glu32.dll": "compat/glu32.dll"}.items():
                shutil.copyfile(self.engine / source, host / name)
            env.update(WINEDLLPATH=str(self.engine / "overlay"),
                       WINEDLLOVERRIDES="opengl32=n,b;cadmetalgl=n,b;glu32=n,b;winedbg.exe=d")
            command([self.wine, r"C:\QA-GLU\glu_nurbs_test.exe", r"C:\QA-GLU"], folder, "nurbs", 100, env=env, cwd=host)
            rows = [line.split()[1:3] for line in (folder / "nurbs.log").read_text(errors="replace").splitlines()
                    if line.startswith("CHECK ")]
            require(len(rows) == 23 and len({row[0] for row in rows}) == 23
                    and all(row[1] == "PASS" for row in rows), "graphics.nurbs", f"Invalid GLU results: {rows}")
            for path in host.glob("*.ppm"):
                shutil.copyfile(path, folder / path.name)
            return {"checks": dict(rows)}


def run_gear(command_line, env, work, guest, folder, template, launcher=None, extended=False):
    com = modules()
    class TimedBridge(com.Bridge):
        def request(self, operation, timeout, **fields):
            return super().request(operation, min(timeout, 40), **fields)

    until = time.monotonic() + 150
    while time.monotonic() < until:
        if launcher is not None:
            require(launcher.poll() is None, "gear.launcher.exit", "The QA launcher stopped before connecting")
        bridge = TimedBridge(command_line, env, work)
        keep = False
        try:
            keep = bridge.ready()
            if keep:
                break
        except com.ComError as error:
            if error.code not in {"not_running", "bridge_exited"}:
                raise Violation(f"gear.connect.{error.code}", str(error)) from error
        finally:
            if not keep:
                bridge.close()
        time.sleep(2)
    else:
        raise Violation("gear.startup.timeout", "SOLIDWORKS did not become ready in 150 seconds")
    try:
        completed = False
        try:
            result = Gear(bridge, work, guest, folder, com.Typed, com.ComError).run(template, extended)
            completed = True
            return result
        finally:
            for path in work.iterdir():
                if path.suffix.casefold() in {".bmp", ".sldprt"}:
                    shutil.copyfile(path, folder / path.name)
            if launcher is not None:
                try:
                    if completed:
                        frame = bridge.request("windows", 10)["frame"]
                        bridge.request("window_command", 10, hwnd=frame, action="close")
                    else:
                        bridge.application.call("ExitApp", timeout=10)
                except com.ComError as error:
                    if completed:
                        raise Violation(f"gear.shutdown.{error.code}", str(error)) from error
    finally:
        bridge.close()
