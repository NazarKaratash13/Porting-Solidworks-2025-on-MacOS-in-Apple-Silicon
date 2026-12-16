"""Run controlled Win32 contracts under a freshly created non-CAD Wine prefix."""
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

from . import image, store, trace
from .catalog import FEX, package_files

TARGETS = (
    "kernel32!GetProcAddress", "ntdll!LdrGetProcedureAddress", "opengl32!wglGetProcAddress",
    "glu32!gluNewNurbsRenderer", "user32!SetWindowPos", "user32!GetWindowRect",
    "user32!GetDpiForWindow", "dwmapi!DwmRegisterThumbnail", "dwmapi!DwmIsCompositionEnabled",
    "dwmapi!DwmQueryThumbnailSourceSize", "uxtheme!BufferedPaintSetAlpha", "gdi32!BitBlt",
)


def limited(args, logfile, env, cwd, timeout):
    import resource
    # Inherited by the subprocess only. This caps trace output even if a Wine build
    # ignores the relay inclusion list. The launcher process never changes its own limit.
    def limit_file():
        limit = 64 * 1024**2
        _, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
        if hard != resource.RLIM_INFINITY:
            limit = min(limit, hard)
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    with logfile.open("wb") as file:
        cp = sp.run(args, stdout=file, stderr=sp.STDOUT, env=env, cwd=cwd,
                    timeout=timeout, preexec_fn=limit_file, check=False)
    if cp.returncode:
        raise RuntimeError(f"Fixture or Wine setup exited with {cp.returncode}; see {logfile}")


def copy_seed(seed, prefix):
    import fcntl
    from contextlib import ExitStack
    seed = seed.resolve(strict=True)
    if (seed.name != "prefix" or seed.parent.name not in {"dev-v070", "specapc-sw2025", "cadperf-mycnc-v063"}
            or tuple(part.name for part in seed.parents[1:4]) != ("prefixes", "managed", ".local")):
        raise ValueError("Use a dedicated managed laboratory seed, not a user installation")
    stable_config = Path.home() / "Library/Application Support/SOLIDWORKS ARM64/config.json"
    if stable_config.is_file():
        configured = json.loads(stable_config.read_text()).get("prefix")
        if configured and Path(configured).expanduser().resolve() == seed:
            raise ValueError("The configured stable prefix cannot be used as seed")
    lock_paths = [seed.parents[2] / "locks" / f"prefix.{seed.parent.name}.lock", seed / ".swv3-fex.lock"]
    with ExitStack() as stack:
        for path in lock_paths:
            fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            stack.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sp.run(["/bin/cp", "-cR", seed, prefix], check=True, timeout=120)
    drive = prefix / "drive_c"
    drives = prefix / "dosdevices"
    if drive.is_symlink() or drives.is_symlink() or (drives / "c:").resolve() != drive:
        raise ValueError("Unexpected drive mapping in QA clone")
    for path in drives.iterdir():
        if path.name != "c:":
            if not path.is_symlink():
                raise ValueError("Unexpected disk mapping in QA clone")
            path.unlink()
    for path in drive.glob("users/*/*"):
        if path.is_symlink() and not path.resolve().is_relative_to(prefix):
            path.unlink()
            path.mkdir()
    for base, directories, files in os.walk(prefix):
        for name in directories + files:
            path = Path(base) / name
            if path.is_symlink() and not path.resolve().is_relative_to(prefix):
                raise ValueError(f"External symlink in QA clone: {path.relative_to(prefix)}")



def run(exe, runtime, engine, output, seed=None, modes=("glu", "windows")):
    if sys.platform != "darwin" or os.uname().machine != "arm64":
        raise ValueError("This runner expects macOS on Apple Silicon; the x64 fixture also runs on Windows")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    runtime = runtime.resolve()
    engine = engine.resolve()
    capsule = runtime / "Contents" if (runtime / "Contents").is_dir() else runtime
    _, profile = package_files(engine, capsule)
    sys.path.insert(0, str(FEX))
    try:
        launch = importlib.import_module("launch")
    finally:
        sys.path.remove(str(FEX))
    with tempfile.TemporaryDirectory(prefix="api-contract-") as work:
        work = Path(work).resolve()
        prefix = work / "fresh-wineprefix"
        if seed:
            copy_seed(seed, prefix)
        wine, _, _ = launch.release_runtime(engine / "cadnativeui", capsule, work / "runtime-cache")
        server = wine.with_name("wineserver")
        env = {k: v for k, v in os.environ.items() if not k.startswith(
            ("WINE", "FEX", "DYLD_", "METALSHARP", "CX_", "COR_", "CORECLR_", "CADMETALGL_", "SWV3_", "CADNATIVEUI_"))}
        env.update(WINEPREFIX=str(prefix), WINESERVER=str(server), XDG_CACHE_HOME=str(work / "cache"),
                   WINEDEBUG="-all,err+all", WINEDLLOVERRIDES="mscoree,mshtml,winedbg.exe=d")
        guest = r"C:\APICompatibilityProbe\api-contract.exe"
        execution = prefix / "drive_c/APICompatibilityProbe"
        try:
            if not seed:
                limited([wine, "wineboot", "--init"], output / "boot.log", env, work, 95)
            execution.mkdir()
            shutil.copyfile(exe, execution / "api-contract.exe")
            # The shipped renderer is a native override. Wine's own module is left
            # untouched for the v0.7.1 control.
            native_glu = engine / "compat/glu32.dll"
            if native_glu.is_file() and "glu32.dll" in profile["components"]:
                shutil.copyfile(native_glu, execution / native_glu.name)
                env["WINEDLLOVERRIDES"] += ";glu32=n,b"
            options = trace.plan(TARGETS)
            limited([wine, "reg", "add", options["registry_key"], "/v", "RelayInclude", "/t", "REG_SZ",
                     "/d", options["RelayInclude"], "/f"], output / "relay-setup.log", env, work, 25)
            env["WINEDEBUG"] = options["wine_debug"] + ",err+all"
            for mode in modes:
                case_env = env | {"WINEDEBUG": env["WINEDEBUG"] + (",+macdrv,+win" if mode == "windows" else "")}
                if mode == "gdi":
                    case_env["WINEDEBUG"] += ",+bitblt"
                if mode == "wgl":
                    overlay = engine / "overlay"
                    for name in ("opengl32.dll", "cadmetalgl.dll"):
                        shutil.copyfile(overlay / "aarch64-windows" / name, execution / name)
                    case_env["WINEDLLPATH"] = str(overlay)
                    case_env["WINEDLLOVERRIDES"] += ";opengl32=n,b;cadmetalgl=n,b"
                limited([wine, guest, "wgl" if mode == "wgl-stock" else mode], output / (mode + ".log"),
                        case_env, execution, 55)
        finally:
            try:
                sp.run([server, "-w"], env=env, check=True, timeout=12, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
            except (sp.TimeoutExpired, sp.CalledProcessError):
                sp.run([server, "-k"], env=env, check=True, timeout=15, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
                sp.run([server, "-w"], env=env, check=True, timeout=15, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    result = {"fixture_sha256": image.digest(exe), "profile": profile, "filter": options,
              "prefix": "isolated-clone" if seed else "fresh-empty",
              "log_sha256": {name: image.digest(output / name) for name in (mode + ".log" for mode in modes)}}
    (output / "run.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def compare(db, left, right, limit=500):
    def contract_rows(run):
        items = trace.events(db, run, ("contract", "resolution"), limit=limit)
        return {(row["dll"], row["symbol"], row["detail"].get("test")
                 or f"{row['detail'].get('target_dll')}:{row['detail'].get('ordinal')}:"
                        f"{row['detail'].get('target_name')}:{row['detail'].get('activation')}"):
                row["detail"] for row in items}
    a, b = contract_rows(left), contract_rows(right)
    def behavior(row):
        return {key: row.get(key) for key in ("retval", "output_changed", "passed", "found", "ntstatus")} if row else None
    return [{"api": f"{key[0]}!{key[1]}", "scenario": key[2], "left": behavior(a.get(key)),
             "right": behavior(b.get(key)), "equal": behavior(a.get(key)) == behavior(b.get(key)),
             "observed_in_both": key in a and key in b} for key in sorted(a.keys() | b.keys())]


def record(db, cohort, api_ref, status, run, note, reference_run=None):
    dll, name = trace.api(api_ref)
    if status not in {"VERIFIED", "CONFIRMED_MISMATCH", "PARTIAL", "SUSPECTED_MISMATCH"}:
        raise ValueError("Use a supported reviewed contract status")
    evidence = trace.events(db, run, ("contract",), limit=500)
    matched = [item for item in evidence if item["dll"] == dll and item["symbol"] == name]
    if not matched:
        raise ValueError("The chosen run has no typed contract evidence for this API")
    row = db.execute("SELECT label,input_sha256,options FROM trace_run WHERE id=?", (run,)).fetchone()
    if row["label"] != cohort:
        raise ValueError("The trace provider label must match the reviewed cohort")
    if status == "VERIFIED":
        ref = db.execute("SELECT options FROM trace_run WHERE id=?", (reference_run,)).fetchone()
        if ref is None or json.loads(ref["options"]).get("origin") != "windows":
            raise ValueError("VERIFIED needs an explicitly recorded native Windows reference run")
        comparison = [item for item in compare(db, run, reference_run) if item["api"] == f"{dll}!{name}"]
        if (not comparison or not all(item["observed_in_both"] and item["equal"] and item["left"]["passed"] is True
                                      for item in comparison)):
            raise ValueError("VERIFIED needs matching passing typed contract observations")
    if status == "CONFIRMED_MISMATCH" and not any(item["detail"].get("passed") is False for item in matched):
        raise ValueError("No failing typed contract for this API")
    db.execute("INSERT OR REPLACE INTO contract VALUES (?,?,?,?,?)",
               (cohort, dll, name, status, store.dumps({"trace_run": run, "trace_sha256": row["input_sha256"],
                                                        "review": note, "reference_run": reference_run, "observations": matched})))
