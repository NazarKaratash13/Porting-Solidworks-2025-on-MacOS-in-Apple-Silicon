#!/usr/bin/env python3
"""Build a separate CADMetalGL builtin and OpenGL forwarder for signed Wine."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

from hashlib import file_digest

def sha256(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def edits(path, pairs):
    text = path.read_text()
    for old, replacement in pairs:
        if old not in text:
            raise RuntimeError(f"Expected source marker is missing in {path.name}: {old}")
        text = text.replace(old, replacement)
    path.write_text(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("headers", type=Path, help="pristine MetalSharp tar runtime for matching headers")
    parser.add_argument("--llvm-bin", type=Path, required=True)
    parser.add_argument("--core", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="unused overlay output directory")
    parser.add_argument("--bridge-patch", type=Path, help="apply a recorded Wine bridge patch to the staged sources")
    args = parser.parse_args()
    return run(args, parser)


def run(args, parser):
    source = args.source.resolve(strict=True)
    output = args.output.resolve()
    if output.exists() or args.output.is_symlink() or not output.parent.is_dir() or not (args.headers / "include/wine/windows").is_dir():
        parser.error("Use matching Wine headers and an unused overlay output directory.")
    with tempfile.TemporaryDirectory(prefix="cad-fex-overlay-", dir="/private/tmp") as name:
        work = Path(name)
        for directory in ("src/wine", "tools/gen", "include"):
            shutil.copytree(source / directory, work / directory)
        if args.bridge_patch:
            sp.run(["/usr/bin/patch", "-p1", "--batch", "--forward", "-i", str(args.bridge_patch.resolve(strict=True))],
                   cwd=work, check=True)
        (work / "scripts").mkdir()
        shutil.copy2(source / "scripts/build-wine-module-arm64.sh", work / "scripts/build-wine-module-arm64.sh")
        (work / "third_party").symlink_to(source / "third_party")
        (work / "wine").symlink_to(args.headers.resolve(strict=True))
        edits(work / "tools/gen/wine_gen.py", [
            ("LIBRARY winemetalgl.dll", "LIBRARY cadmetalgl.dll"),
            (" = winemetalgl.%s", " = cadmetalgl.%s"),
        ])
        edits(work / "src/wine/unix/unix_main.c", [("libwinemetalgl.dylib", "libcadmetalgl.dylib")])
        edits(work / "scripts/build-wine-module-arm64.sh", [
            ("/winemetalgl.dll", "/cadmetalgl.dll"),
            ("/winemetalgl.so", "/cadmetalgl.so"),
        ])
        env = os.environ | {"PATH": str(args.llvm_bin.resolve()) + ":" + os.environ["PATH"]}
        generated = work / "artifacts"
        sp.run([str(work / "scripts/build-wine-module-arm64.sh"), str(work / "wine"), str(generated)],
               env=env, check=True)
        staged = work / "overlay"
        for directory in ("aarch64-windows", "i386-windows", "aarch64-unix"):
            (staged / directory).mkdir(parents=True)
        for directory in ("aarch64-windows", "i386-windows"):
            shutil.copy2(generated / directory / "cadmetalgl.dll", staged / directory / "cadmetalgl.dll")
            shutil.copy2(generated / directory / "opengl32.dll", staged / directory / "opengl32.dll")
        native = staged / "aarch64-unix"
        shutil.copy2(generated / "aarch64-unix/cadmetalgl.so", native / "cadmetalgl.so")
        shutil.copy2(args.core, native / "libcadmetalgl.dylib")
        sp.run(["/usr/bin/install_name_tool", "-id", "@rpath/libcadmetalgl.dylib",
                str(native / "libcadmetalgl.dylib")], check=True)
        for component in native.iterdir():
            sp.run(["/usr/bin/lipo", "-verify_arch", "arm64", str(component)], check=True)
            sp.run(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", str(component)], check=True)
            sp.run(["/usr/bin/codesign", "--verify", "--strict", str(component)], check=True)
        hashes = {str(path.relative_to(staged)): sha256(path) for path in staged.glob("*/*")}
        (staged / "manifest.json").write_text(json.dumps(hashes, indent=2) + "\n")
        shutil.copytree(staged, output)
    print(output)


if __name__ == "__main__":
    main()
