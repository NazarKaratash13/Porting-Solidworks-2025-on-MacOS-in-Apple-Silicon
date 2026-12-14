"""Rebuild only the guest CADMetalGL bridge from the v0.7.2 recipe for an A/B test."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

FEX = Path(__file__).resolve().parents[2]
BASE = "72df1b5d59ec6d7e4e8eb0514c2f3779a8170321"
STACK = (
    "winemetalgl-4.1.0-cadmetalgl.patch", "cadmetalgl-gl4-realview-core.patch",
    "cadmetalgl-transient-memory.patch", "cadmetalgl-inline-geometry-shader.patch",
    "cadmetalgl-gpu-texture-clear.patch", "cadmetalgl-gpu-draw-count.patch",
    "cadmetalgl-window-shape-holes.patch", "cadmetalgl-swap-copy.patch", "cadmetalgl-choose-swap-copy.patch",
    "cadmetalgl-moving-holes.patch", "cadmetalgl-four-samples.patch",
    "cadmetalgl-sharp-reflections.patch", "cadmetalgl-window-size.patch",
)
PE_SCOPE = (
    "src/wine/pe/*", "src/wine/include/*", "src/wine/rc/*", "tools/gen/*",
    "scripts/build-wine-module-arm64.sh",
)
ANCHOR = "PROC WINAPI wglGetProcAddress( LPCSTR name )"
BODY = """PROC WINAPI wglGetProcAddress( LPCSTR name )
{
    const BOOL diagnostics = wmgl_wgl_diagnostics;
    HGLRC context = NULL;
    if (diagnostics)
    {
        const DWORD saved = GetLastError();
        context = wglGetCurrentContext();
        SetLastError( saved );
    }
    PROC result = find_proc_address( name );
    if (diagnostics)
    {
        const DWORD error = GetLastError();
        fprintf( stderr, "cadmetalgl-wgl context-check tid=%04lx context=%d caller=%p name=%s available=%d\\n",
                 (unsigned long)GetCurrentThreadId(), context != NULL, __builtin_return_address( 0 ),
                 name ? name : "(null)", result != NULL );
        SetLastError( error );
    }
    return result;
}
"""


def digest(path):
    with open(path, "rb") as file:
        return file_digest(file, "sha256").hexdigest()


def build(args):
    stock = args.stock_overlay.resolve(strict=True)
    target = args.out.resolve()
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="pm-bridge-", dir="/private/tmp") as tmp:
        tmp = Path(tmp)
        repository = tmp / "source"
        repository.mkdir()
        archive = tmp / "source.tar"
        with archive.open("wb") as file:
            sp.run(["git", "-C", args.winemetalgl, "archive", BASE], stdout=file, check=True, timeout=60)
        sp.run(["tar", "-xf", archive, "-C", repository], check=True, timeout=60)
        used = []
        for name in STACK:
            path = FEX / "patches" / name
            sp.run(["git", "apply", *(f"--include={item}" for item in PE_SCOPE), path],
                   cwd=repository, check=True, timeout=25)
            used.append({"name": name, "sha256": digest(path)})
        bridge = repository / "src/wine/pe/winemetalgl.c"
        if "static PROC find_proc_address" not in bridge.read_text():
            raise RuntimeError("The exact release bridge patch stack was not applied")
        if args.fix:
            sp.run(["git", "apply", args.fix.resolve(strict=True)], cwd=repository, check=True, timeout=25)
            used.append({"name": args.fix.name, "sha256": digest(args.fix)})
        if args.diagnostic:
            original = bridge.read_text()
            start = original.index(ANCHOR)
            end = original.index("PROC WINAPI wglGetDefaultProcAddress", start)
            bridge.write_text(original[:start] + BODY + "\n" + original[end:])
        verified_source = digest(bridge)
        generator = repository / "tools/gen/wine_gen.py"
        generator.write_text(generator.read_text().replace("LIBRARY winemetalgl.dll", "LIBRARY cadmetalgl.dll")
                             .replace(" = winemetalgl.%s", " = cadmetalgl.%s"))
        script = repository / "scripts/build-wine-module-arm64.sh"
        pe_script, marker, _ = script.read_text().partition("# -------------------------------------------------------------- unix side")
        if not marker:
            raise RuntimeError("The pinned WineMetalGL build script changed unexpectedly")
        script.write_text(pe_script.replace("/winemetalgl.dll", "/cadmetalgl.dll"))
        built = tmp / "built"
        environment = os.environ | {"PATH": str(args.llvm_bin.resolve(strict=True)) + ":" + os.environ["PATH"]}
        with (target / "build.log").open("wb") as log:
            sp.run(["/bin/sh", script, args.headers.resolve(strict=True), built], env=environment,
                   stdout=log, stderr=sp.STDOUT, check=True, timeout=180)
        overlay = target / "overlay"
        shutil.copytree(stock, overlay)
        for directory in ("aarch64-windows", "i386-windows"):
            shutil.copyfile(built / directory / "cadmetalgl.dll", overlay / directory / "cadmetalgl.dll")
        hashes = {str(path.relative_to(overlay)): digest(path) for path in sorted(overlay.glob("*/*"))}
        (overlay / "SHA256SUMS").unlink(missing_ok=True)
        (overlay / "manifest.json").write_text(json.dumps(hashes, indent=2) + "\n")
        (target / "build-manifest.json").write_text(json.dumps({
            "base": BASE, "patches": used, "diagnostic": args.diagnostic, "changed_source_sha256": verified_source,
            "stock_overlay": str(stock), "overlay": hashes, "preserved": [
                name for name, fingerprint in hashes.items() if fingerprint == digest(stock / name)]}, indent=2) + "\n")
    print(overlay)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("winemetalgl", "headers", "llvm-bin", "stock-overlay", "out"):
        parser.add_argument("--"+key, type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--diagnostic", action="store_true")
    mode.add_argument("--fix", type=Path)
    build(parser.parse_args())


if __name__ == "__main__":
    main()
