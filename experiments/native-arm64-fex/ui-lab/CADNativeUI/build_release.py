#!/usr/bin/env python3
"""Assemble the CADNativeUI release runtime.

One symlink tree of the signed MetalSharp Wine (build.wine_tree) in which six
modules (up to nine with the optional ones) are rebuilt from verified laboratory builds, plus the guest bridge:

- winemac.so from build.py: native UI transactions, foreground rule, partial
  surface flush and the native menu bar with Finder panels (all opt-in); since 0.7.3
  a surface flush that does not wait for ever for a window's data (CADNATIVEUI_FLUSH_TRYLOCK=1);
- win32u.so from build_win32u.py: SOLIDWORKS PropertyManager compatibility
  (CADNATIVEUI_SW_COMPAT=1; since task 03 also the PropertyManager check boxes,
  win32u-solidworks-releasedc.patch, built from cadnativeui-swcompat-v0.12 on),
  rotated glyph metrics (drawing dimensions), the window tree cache
  (CADNATIVEUI_WINDOW_TREE_CACHE=1) and sizing the main window by all its edges
  (CADNATIVEUI_FRAME_EDGES=1);
- wineserver from build_wineserver.py: the window tree count that cache checks;
- ntdll.so from build_ntdll.py: memory figures that follow macOS memory
  management (CADNATIVEUI_MAC_COMMIT=1);
- aarch64-windows/mshtml.dll from build_pe.py: SOLIDWORKS Simulation studies;
- aarch64-windows/user32.dll from build_pe.py: Window > Tile and Cascade leave the Task Pane alone;
- aarch64-windows/ntdll.dll from build_pe.py (--ntdll-pe, since 0.7.3): FEX's list of executable memory
  kept with Wine's (CADNATIVEUI_EXEC_TRACKING=1);
- aarch64-windows/windowscodecs.dll and kernelbase.dll from build_pe.py (--windowscodecs, --kernelbase):
  documents open faster;
- cadnativeui_bridge.exe and SwBridge.exe (../../com-bridge, for design tables), compiled here with MinGW.

  build_release.py LAB VERSION --winemac-from DIR --win32u-from DIR --wineserver-from DIR --ntdll-from DIR \
    --mshtml FILE --user32 FILE [--ntdll-pe FILE] [--windowscodecs FILE] [--kernelbase FILE]

DIR are version directories whose runtime-manifest.json names the module hash.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess as sp
import tempfile

from build import MODULES, REV, SERVER, SIGNED, WINE_LIB, wine_tree

HERE = Path(__file__).resolve().parent
# Optional modules that make opening documents faster, with their patches.
SPEED_PATCHES = {"windowscodecs": "windowscodecs-component-cache.patch", "kernelbase": "kernelbase-last-locale.patch"}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_module(version, name):
    manifest = json.loads((version / "runtime-manifest.json").read_text())
    module = version / "MetalSharp-Wine.app/Contents" / (SERVER if name == "wineserver" else MODULES / name)
    expected = manifest[f"{name.removesuffix('.so')}_sha256"]
    if digest(module) != expected:
        raise RuntimeError(f"{module} differs from its manifest")
    return module, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lab", type=Path)
    parser.add_argument("version", type=Path, help="new directory under .local/versions")
    parser.add_argument("--winemac-from", type=Path, required=True)
    parser.add_argument("--win32u-from", type=Path, required=True)
    parser.add_argument("--wineserver-from", type=Path, required=True)
    parser.add_argument("--ntdll-from", type=Path, required=True)
    parser.add_argument("--mshtml", type=Path, required=True, help="mshtml.dll from build_pe.py")
    parser.add_argument("--user32", type=Path, required=True, help="user32.dll from build_pe.py")
    parser.add_argument("--ntdll-pe", type=Path, help="ntdll.dll from build_pe.py")
    for name in SPEED_PATCHES:
        parser.add_argument(f"--{name}", type=Path, help=f"{name}.dll from build_pe.py")
    parser.add_argument("--pe-compiler", default="/opt/homebrew/bin/x86_64-w64-mingw32-gcc")
    args = parser.parse_args()
    local = args.lab.resolve(strict=True) / ".local"
    stock = local / SIGNED
    version = args.version.absolute()
    if version.parent != local / "versions" or version.exists():
        raise RuntimeError("Give a new directory under .local/versions")
    winemac, winemac_manifest = verified_module(args.winemac_from.resolve(strict=True), "winemac.so")
    win32u, win32u_manifest = verified_module(args.win32u_from.resolve(strict=True), "win32u.so")
    server, server_manifest = verified_module(args.wineserver_from.resolve(strict=True), "wineserver")
    ntdll, ntdll_manifest = verified_module(args.ntdll_from.resolve(strict=True), "ntdll.so")
    for name, manifest in (("ntdll.so", ntdll_manifest), ("wineserver", server_manifest)):
        if not manifest.get("patches"):
            raise RuntimeError(f"{name} is the unpatched rebuild control")
    for name, manifest in (("winemac.so", winemac_manifest), ("win32u.so", win32u_manifest),
                           ("ntdll.so", ntdll_manifest), ("wineserver", server_manifest)):
        key = f"stock_{name.removesuffix('.so')}_sha256"
        original = stock / (SERVER if name == "wineserver" else MODULES / name)
        if manifest.get("wine_revision") != REV or digest(original) != manifest[key]:
            raise RuntimeError(f"{name} was not built against the pinned signed Wine")

    # A winemac.so built with winemac-flush-lock-order.patch reads CADNATIVEUI_FLUSH_TRYLOCK.
    flush_trylock = b"CADNATIVEUI_FLUSH_TRYLOCK" in winemac.read_bytes()
    mshtml, user32 = args.mshtml.resolve(strict=True), args.user32.resolve(strict=True)
    ntdll_pe = args.ntdll_pe.resolve(strict=True) if args.ntdll_pe else None
    speed = {name: getattr(args, name).resolve(strict=True) for name in SPEED_PATCHES if getattr(args, name)}
    for path in (mshtml, user32, *([ntdll_pe] if ntdll_pe else []), *speed.values()):
        header = sp.run(["/usr/bin/file", path], capture_output=True, text=True, check=True).stdout
        if "Aarch64" not in header or b"Wine builtin DLL" not in path.read_bytes()[:0x200]:
            raise RuntimeError(f"{path.name} is not a Wine ARM64X module")
    version.mkdir()
    with tempfile.TemporaryDirectory(prefix=".build-", dir=version) as temp:
        staging = Path(temp)
        modules = {"winemac.so": winemac, "win32u.so": win32u, "ntdll.so": ntdll, "wineserver": server,
                   "aarch64-windows/mshtml.dll": mshtml, "aarch64-windows/user32.dll": user32}
        if ntdll_pe:
            modules["aarch64-windows/ntdll.dll"] = ntdll_pe
        modules.update({f"aarch64-windows/{name}.dll": path for name, path in speed.items()})
        wine_tree(stock, staging / "MetalSharp-Wine.app/Contents", modules)
        bridge = staging / "cadnativeui_bridge.exe"
        sp.run([args.pe_compiler, "-municode", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                HERE / "cadnativeui_bridge.c", "-o", bridge,
                "-lole32", "-loleaut32", "-luser32", "-lshell32", "-luuid"], check=True)
        com_bridge = staging / "SwBridge.exe"
        sp.run([args.pe_compiler, "-municode", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter",
                HERE.parent.parent / "com-bridge/sw_bridge.c", "-o", com_bridge,
                "-lole32", "-loleaut32", "-luuid", "-luser32"], check=True)
        (staging / "MetalSharp-Wine.app").rename(version / "MetalSharp-Wine.app")
        bridge.rename(version / "cadnativeui_bridge.exe")
        com_bridge.rename(version / "SwBridge.exe")
    app = version / "MetalSharp-Wine.app/Contents"
    manifest = {
        "wine_revision": REV,
        "layout": "symlink tree of signed MetalSharp-Wine.app, loaders copied, winemac.so, win32u.so, ntdll.so, "
                  "wineserver, " + ", ".join(["mshtml.dll", "user32.dll", *(["ntdll.dll"] if ntdll_pe else []),
                                             *(f"{name}.dll" for name in speed)]) + " rebuilt",
        "entry": "MetalSharp-Wine.app/Contents/MacOS/wine",
        "stock_winemac_sha256": winemac_manifest["stock_winemac_sha256"],
        "winemac_sha256": digest(app / MODULES / "winemac.so"),
        "stock_win32u_sha256": win32u_manifest["stock_win32u_sha256"],
        "win32u_sha256": digest(app / MODULES / "win32u.so"),
        "stock_wineserver_sha256": server_manifest["stock_wineserver_sha256"],
        "wineserver_sha256": digest(app / SERVER),
        "stock_ntdll_sha256": ntdll_manifest["stock_ntdll_sha256"],
        "ntdll_sha256": digest(app / MODULES / "ntdll.so"),
        "stock_mshtml_sha256": digest(stock / WINE_LIB / "aarch64-windows/mshtml.dll"),
        "mshtml_sha256": digest(app / WINE_LIB / "aarch64-windows/mshtml.dll"),
        "stock_user32_sha256": digest(stock / WINE_LIB / "aarch64-windows/user32.dll"),
        "user32_sha256": digest(app / WINE_LIB / "aarch64-windows/user32.dll"),
        "bridge_sha256": digest(version / "cadnativeui_bridge.exe"),
        "com_bridge_sha256": digest(version / "SwBridge.exe"),
        "winemac_patches": ["winemac-native-ui.patch", "winemac-foreground.patch", "winemac-partial-flush.patch",
                            "winemac-native-menu.patch", "winemac-native-menu-close.patch",
                            "winemac-documents.patch", "winemac-native-menu-target.patch"] + (
                               ["winemac-flush-lock-order.patch"] if flush_trylock else []),
        "win32u_patches": sorted(win32u_manifest.get("patches") or [win32u_manifest["patch"]]),
        "wineserver_patches": sorted(server_manifest["patches"]),
        "ntdll_patches": sorted(ntdll_manifest["patches"]),
        "mshtml_patch": "mshtml-document-open-null.patch",
        "user32_patch": "user32-mdi-children.patch + user32-hook-module-cache.patch",
        "opt_in": ["CADNATIVEUI_PARTIAL_FLUSH", "CADNATIVEUI_SW_COMPAT=1", "CADNATIVEUI_NATIVE_MENU=1",
                   "CADNATIVEUI_MAC_KEYS=1", "CADNATIVEUI_MAC_COMMIT=1", "CADNATIVEUI_WINDOW_TREE_CACHE=1"],
    }
    if flush_trylock:
        manifest["opt_in"].append("CADNATIVEUI_FLUSH_TRYLOCK=1")
    if b"CADNATIVEUI_FRAME_EDGES" in win32u.read_bytes():
        manifest["opt_in"].append("CADNATIVEUI_FRAME_EDGES=1")
    if ntdll_pe:
        manifest.update(stock_ntdll_pe_sha256=digest(stock / WINE_LIB / "aarch64-windows/ntdll.dll"),
                        ntdll_pe_sha256=digest(app / WINE_LIB / "aarch64-windows/ntdll.dll"),
                        ntdll_pe_patch="ntdll-arm64ec-exec-tracking.patch")
        manifest["opt_in"].append("CADNATIVEUI_EXEC_TRACKING=1")
    for name in speed:
        manifest.update({f"stock_{name}_sha256": digest(stock / WINE_LIB / f"aarch64-windows/{name}.dll"),
                         f"{name}_sha256": digest(app / WINE_LIB / f"aarch64-windows/{name}.dll"),
                         f"{name}_patch": SPEED_PATCHES[name]})
    (version / "runtime-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(version)


if __name__ == "__main__":
    main()
