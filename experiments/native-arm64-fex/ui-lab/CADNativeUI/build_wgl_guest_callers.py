"""Build a lab-only x64 forwarder for guest caller RVAs through ARM64X."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path
import shutil
import subprocess as sp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pe-compiler", type=Path, required=True)
    parser.add_argument("--stock-overlay", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    import pefile

    stock = args.stock_overlay.resolve(strict=True)
    out = args.out.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    overlay = out / "overlay"
    shutil.copytree(stock, overlay)
    forwarder = Path("aarch64-windows/opengl32.dll")
    pe = pefile.PE(str(stock / forwarder), fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXPORT"]])
    exports = ["LIBRARY opengl32.dll", "EXPORTS"]
    changed = False
    for symbol in pe.DIRECTORY_ENTRY_EXPORT.symbols:
        if symbol.name is None or symbol.forwarder is None:
            raise RuntimeError("The release OpenGL DLL is no longer a named-export forwarder")
        name, target = symbol.name.decode("ascii"), symbol.forwarder.decode("ascii")
        if name == "wglGetProcAddress":
            if target != "cadmetalgl.wglGetProcAddress":
                raise RuntimeError(f"Unexpected wglGetProcAddress provider: {target}")
            target = "traced_wglGetProcAddress"
            changed = True
        exports.append(f"{name} = {target} @{symbol.ordinal}")
    if not changed:
        raise RuntimeError("The release forwarder is missing wglGetProcAddress")

    definition = out / "exports.def"
    definition.write_text("\n".join(exports) + "\n")
    source = Path(__file__).with_name("wgl-guest-callers.c")
    sp.run([args.pe_compiler, "-shared", "-O2", "-Wall", "-Wextra", "-Werror",
            source, definition, "-o", overlay / forwarder], check=True, timeout=60)
    fingerprints = {}
    for path in sorted(overlay.glob("*/*")):
        with path.open("rb") as file:
            fingerprints[str(path.relative_to(overlay))] = file_digest(file, "sha256").hexdigest()
    (overlay / "SHA256SUMS").unlink(missing_ok=True)
    (overlay / "manifest.json").write_text(json.dumps(fingerprints, indent=2) + "\n")
    print(overlay)


if __name__ == "__main__":
    main()
