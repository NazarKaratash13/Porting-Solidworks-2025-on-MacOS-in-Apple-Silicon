"""Prepare private QA resources for Explorer. Never sign or install an app."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

import build_win32u as wine


def build(lab, app, out):
    local = lab.resolve(strict=True) / ".local"
    stock = local / wine.SIGNED
    tools = local / "tools/wmi-build"
    resources = app.resolve(strict=True) / "Contents"
    engine = resources / "Resources/engine"
    native = engine / "cadnativeui"
    manifest = json.loads((native / "runtime-manifest.json").read_text())
    patches = {p.name: p for p in (*wine.PATCHES, wine.PROTOCOL_PATCH)}
    if (manifest["wine_revision"] != wine.REV or manifest["stock_win32u_sha256"] != wine.STOCK_WIN32U
            or wine.digest(stock / wine.MODULES / "win32u.so") != wine.STOCK_WIN32U
            or sorted(manifest["win32u_patches"]) not in
            (sorted(patches), sorted(set(patches) - {"win32u-live-submenu.patch", "win32u-pm-paint.patch"}))):
        raise ValueError("The package does not match the pinned Wine sources")
    probe = Path(__file__).with_name("win32u-dib-diagnostic.patch").resolve()
    out = out.absolute()
    if out.suffix == ".app" or out.is_relative_to(resources.parent):
        raise ValueError("Use a new QA output directory outside the app")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=out) as folder:
        temp = Path(folder)
        source = temp / "source"
        wine.extract(tools / "wine-source.tar.gz", source)
        subprocess.run(["git", "init", "--quiet"], cwd=source, check=True)
        for patch in [patches[name] for name in manifest["win32u_patches"]] + [probe]:
            include = ["--include=include/*"] if patch == wine.PROTOCOL_PATCH else []
            subprocess.run(["git", "apply", *include, patch.resolve()], cwd=source, check=True)
        module = temp / "win32u.so"
        with (out / "build.log").open("x") as log:
            wine.compile_win32u(source, tools / "arm64x-relative", stock, module, log)
        root = temp / "Contents"
        dest = root / "Resources/engine"
        shutil.copytree(engine, dest)
        shutil.copyfile(resources / "Info.plist", root / "Info.plist")
        module.replace(dest / "cadnativeui/win32u.so")
        manifest["win32u_sha256"] = wine.digest(dest / "cadnativeui/win32u.so")
        manifest["win32u_patches"].append(probe.name)
        manifest["diagnostic_patch_sha256"] = wine.digest(probe)
        (dest / "cadnativeui/runtime-manifest.json").write_text(json.dumps(manifest, indent=2))
        root.rename(out / "Contents")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("lab", "app", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    build(**vars(parser.parse_args()))
