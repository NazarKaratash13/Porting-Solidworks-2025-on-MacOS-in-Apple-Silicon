#!/usr/bin/env python3
"""Build "SOLIDWORKS 2025.app": the Mac launcher with its engine and Finder integration.

    build-app.py OUTPUT.app --overlay DIR --compat DIR --cadnativeui DIR [--version X.Y.Z]
                 [--identity NAME --keychain PATH]

- Contents/MacOS/SOLIDWORKS: the SwiftUI launcher (Sources/), arm64, macOS 14+.
- Contents/PlugIns: Quick Look thumbnail and preview extensions (tools/solidworks-quicklook).
- Contents/Resources/engine: launch.py and its modules, the CADMetalGL overlay, the Wine compatibility DLLs
  and the CADNativeUI modules with the two guest bridges. No SOLIDWORKS, Wine runtime or Windows files.
- Info.plist: SOLIDWORKS document types (imported com.solidworks.* declarations) with this app as
  their owner, and exchange formats it can import as an alternate. The project page, the update feed and
  the keys updates must be signed with come from release.json, the one place that names the repository.

--test-build makes "SOLIDWORKS 2025 Test.app": its own bundle identifier, settings and logs, no update feed and
no claim on SOLIDWORKS documents in Finder, so it can be tried beside the installed launcher and removed again.

Contents/Helpers/sw-setup (sw-setup/, Rust), built here with cargo, installs, finds, moves and runs programs.

Without --identity the app is signed ad hoc (development and CI builds). Releases are signed with the
self-signed identity of release-keys.sh, so macOS keeps the permissions it gave the app across updates.

--overlay is a CADMetalGL overlay (six files and manifest.json, build-overlay.py); --compat holds
wbemprox.dll, msvcp140_atomic_wait.dll, WpfShutdownProfiler.dll, optionally glu32.dll, and checksums.json; --cadnativeui
is a CADNativeUI version directory (ui-lab/CADNativeUI/build_release.py) whose rebuilt modules are
taken, with the bridge compiled here from cadnativeui_bridge.c.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess as sp
import tempfile

from bundle_python import install_python

HERE = Path(__file__).resolve().parent
FEX = HERE.parent
REPO = FEX.parent.parent
BUNDLE_ID = "org.swv3.arm64-fex"
DOCUMENTS = {
    "sldprt": "SOLIDWORKS Part", "sldasm": "SOLIDWORKS Assembly", "slddrw": "SOLIDWORKS Drawing",
    "prtdot": "SOLIDWORKS Part Template", "asmdot": "SOLIDWORKS Assembly Template",
    "drwdot": "SOLIDWORKS Drawing Template", "sldlfp": "SOLIDWORKS Library Feature Part",
    "sldftp": "SOLIDWORKS Forming Tool", "sldblk": "SOLIDWORKS Block", "slddrt": "SOLIDWORKS Sheet Format",
}
# Formats SOLIDWORKS imports; offered in Open With, not claimed.
EXCHANGE = {"public.step": ["step", "stp"], "public.iges": ["iges", "igs"], "com.solidworks.parasolid": ["x_t", "x_b"],
            "public.standard-tesselated-geometry-format": ["stl"], "com.autodesk.dxf": ["dxf"],
            "com.autodesk.dwg": ["dwg"]}
# build.sh names an older SDK where the newest one needs the full Xcode.
SDK = os.environ.get("PORT_SDK", "macosx")
ENGINE = ("launch.py", "launcher_runtime.py", "product.py", "windows_image.py", "menu_icons.py",
          "design_tables.py", "design_table_texts.py", "embedded_table.py", "solidworks_com.py", "workbook.py",
          "runtime.lock.json", "drawing_pdf.py", "mac_apps.py", "cad-open.sh", "disk_budget.py", "install_sources.py", "warmup.py",
          "incidents.py", "install_sources.json")
LANGUAGES = ["en", "ru", "uk", "zh-Hans", "de", "fr", "es", "ja", "pt-BR"]
RELEASE = json.loads((HERE / "release.json").read_text())
PROJECT = f"https://github.com/{RELEASE['repository']}"
# The newest published release's update.json: GitHub keeps this address when a repository is renamed,
# and each signed update.json can name the next feed (Sources/Updates.swift).
FEED = f"{PROJECT}/releases/latest/download/update.json"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


TEST_SUFFIX = ".test"
LOCALES = FEX / "launcher2/locales"


def drawing_service(test=False):
    """Finder's right click on a drawing: save it as PDF without SOLIDWORKS (launcher2 DrawingPDF.swift)."""
    title = json.loads((LOCALES / "en.json").read_text())["drawing.finder"]
    return {
        "NSMenuItem": {"default": title + (" (Test)" if test else "")},
        "NSMessage": "saveDrawingPDF",
        # The provider registers under this name, which must be its own for each build.
        "NSPortName": "SOLIDWORKS-Drawing-PDF" + ("-Test" if test else ""),
        "NSSendFileTypes": ["com.solidworks.slddrw", "com.shapr3d.solidworks.slddrw"],
        "NSRequiredContext": {},
        "NSTimeout": "60000",
    }


def write_service_titles(resources, test=False):
    """The menu item in every language of the launcher; macOS picks the one of the system."""
    key = drawing_service(test)["NSMenuItem"]["default"]
    for path in sorted(LOCALES.glob("*.json")):
        title = json.loads(path.read_text())["drawing.finder"] + (" (Test)" if test else "")
        folder = resources / f"{path.stem}.lproj"
        folder.mkdir(exist_ok=True)
        (folder / "ServicesMenu.strings").write_bytes(plistlib.dumps({key: title}))


def info_plist(version, test=False):
    imported = [{
        "UTTypeIdentifier": f"com.solidworks.{ext}",
        "UTTypeDescription": name,
        "UTTypeConformsTo": ["public.data", "public.content", "public.3d-content"],
        "UTTypeTagSpecification": {"public.filename-extension": [ext, ext.upper()]},
    } for ext, name in DOCUMENTS.items()]
    imported += [{
        "UTTypeIdentifier": "com.solidworks.parasolid", "UTTypeDescription": "Parasolid",
        "UTTypeConformsTo": ["public.data", "public.3d-content"],
        "UTTypeTagSpecification": {"public.filename-extension": EXCHANGE["com.solidworks.parasolid"]},
    }]
    owned = [f"com.solidworks.{ext}" for ext in DOCUMENTS]
    owned += [f"com.shapr3d.solidworks.{ext}" for ext in ("sldprt", "sldasm", "slddrw")]
    plist = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleLocalizations": sorted(path.stem for path in LOCALES.glob("*.json")),
        "CFBundleDisplayName": "SOLIDWORKS 2025",
        "CFBundleName": "SOLIDWORKS 2025",
        "CFBundleExecutable": "SOLIDWORKS",
        "CFBundleIconFile": "SOLIDWORKS.icns",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version.replace(".", ""),
        "LSApplicationCategoryType": "public.app-category.graphics-design",
        "LSMinimumSystemVersion": "14.0",
        "LSArchitecturePriority": ["arm64"],
        "NSHighResolutionCapable": True,
        "NSAppleEventsUsageDescription": "A design table that is open in Microsoft Excel is updated when the model changes "
                                         "in SOLIDWORKS.",
        "NSRemovableVolumesUsageDescription": "SOLIDWORKS and its files can be on an external disk.",
        "NSSupportsAutomaticTermination": False,
        "NSHumanReadableCopyright": "Independent compatibility launcher, MIT licensed. SOLIDWORKS is a trademark of Dassault Systèmes.",
        "CFBundleDocumentTypes": [
            {"CFBundleTypeName": "SOLIDWORKS Document", "CFBundleTypeRole": "Editor",
             "LSHandlerRank": "Owner", "LSItemContentTypes": owned, "CFBundleTypeIconSystemGenerated": 1},
            {"CFBundleTypeName": "CAD Exchange Format", "CFBundleTypeRole": "Viewer",
             "LSHandlerRank": "Alternate", "LSItemContentTypes": list(EXCHANGE)},
        ],
        "UTImportedTypeDeclarations": imported,
        "NSServices": [drawing_service(test)],
        "PortPreview": False,
        "PortRepository": PROJECT.removeprefix("https://github.com/"),
        "SWProjectURL": PROJECT,
        "SWUpdateFeeds": [FEED],
        "SWUpdateKeys": RELEASE["update_keys"],
        "PortReportDSN": RELEASE["report_dsn"],
    }
    if test:
        # Beside the installed launcher: other name and identifier, no updates, and Finder keeps sending
        # documents to the installed one (Engine.swift reads SWTestBuild for its own folders).
        plist.update({"CFBundleDisplayName": "SOLIDWORKS 2025 Test", "CFBundleName": "SOLIDWORKS 2025 Test",
                      "CFBundleIdentifier": BUNDLE_ID + TEST_SUFFIX, "SWTestBuild": True, "SWUpdateFeeds": [], "SWUpdateKeys": [], "PortReportDSN": ""})
        for kind in plist["CFBundleDocumentTypes"]:
            kind["LSHandlerRank"] = "None"
    return plist


def build_launcher(output, staging, quicklook, objects, jobs):
    """Compile the existing runtime and setup views as a library for the SwiftUI launcher."""
    backend = staging / "backend"
    backend.mkdir()
    sources = sorted(source for source in (HERE / "Sources").glob("*.swift") if source.name != "main.swift")
    sp.run(["xcrun", "--sdk", SDK, "swiftc", "-O", "-j", str(jobs), "-swift-version", "5",
            "-target", "arm64-apple-macos14.0", "-module-name", "SWPortBackend",
            "-emit-module-path", backend / "SWPortBackend.swiftmodule", "-emit-library", "-static",
            *sources, *objects, "-Xcc", f"-I{quicklook}",
            "-o", backend / "libSWPortBackend.a"], check=True)

    launcher = FEX / "launcher2"
    rust = Path(os.environ.get("CARGO_TARGET_DIR", staging / "rust")).resolve()
    sp.run(["cargo", "build", "--locked", "--release", "--manifest-path", launcher / "core/Cargo.toml",
            "--target-dir", rust], env=os.environ | {"MACOSX_DEPLOYMENT_TARGET": "14.0"}, check=True)
    env = os.environ | {"PORT_RUST_LIBRARY_DIR": str(rust / "release"), "PORT_BACKEND_DIR": str(backend),
                        "PORT_QUICKLOOK_HEADERS": str(quicklook)}
    build = ["swift", "build", "--package-path", launcher / "app", "--scratch-path", staging / "swift",
             "--arch", "arm64", "--jobs", str(jobs), "-c", "release"]
    sp.run(build, env=env, check=True)
    bin_path = Path(sp.check_output([*build, "--show-bin-path"], env=env, text=True).strip())
    shutil.copy2(bin_path / "PortLauncher", output)


def build_sw_setup(output, signing, target):
    """The helper of the install wizard, the program manager and ANSYS: a release build of sw-setup/ for arm64 macOS."""
    crate = FEX / "sw-setup"
    sp.run(["cargo", "build", "--locked", "--release", "--target", "aarch64-apple-darwin",
            "--manifest-path", crate / "Cargo.toml", "--target-dir", target], check=True)
    shutil.copy2(target / "aarch64-apple-darwin/release/sw-setup", output)
    sp.run(["codesign", "--force", *signing, output], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", type=Path)
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--compat", type=Path, required=True)
    parser.add_argument("--cadnativeui", type=Path, required=True)
    parser.add_argument("--version", default="0.11.0")
    parser.add_argument("--pe-compiler", default="/opt/homebrew/bin/x86_64-w64-mingw32-gcc")
    parser.add_argument("--identity", help="code-signing identity; ad hoc without it")
    parser.add_argument("--keychain", type=Path, help="the keychain that holds --identity")
    parser.add_argument("--python-archive", type=Path, help="Cached copy of the exact pinned CPython archive")
    parser.add_argument("--without-bundled-python", action="store_true", help="For local developer builds using system Python")
    parser.add_argument("--developer-id", action="store_true", help="Use hardened runtime and a secure timestamp")
    parser.add_argument("--jobs", type=int, default=4, help="Swift compiler jobs (Cargo: CARGO_BUILD_JOBS)")
    parser.add_argument("--test-build", action="store_true",
                        help='"SOLIDWORKS 2025 Test": installs beside the launcher, with its own settings and no updates')
    args = parser.parse_args()
    if args.developer_id and not args.identity:
        parser.error("--developer-id requires a Developer ID Application identity")
    output = args.output.absolute()
    if output.suffix != ".app" or output.exists():
        parser.error("Give a new .app path")

    with tempfile.TemporaryDirectory(prefix=".swlauncher-", dir=output.parent) as temp:
        app = Path(temp) / output.name
        contents = app / "Contents"
        (contents / "MacOS").mkdir(parents=True)
        resources = contents / "Resources"
        engine = resources / "engine"
        engine.mkdir(parents=True)
        (contents / "Info.plist").write_bytes(plistlib.dumps(info_plist(args.version, args.test_build)))
        (contents / "PkgInfo").write_text("APPL????")
        write_service_titles(resources, args.test_build)

        # The 3D view is the one of the Quick Look preview.
        quicklook = REPO / "tools/solidworks-quicklook"
        objects = []
        drawing = ["-DSW_DRAWING=0"]
        # port-core contains the sw-drawing crate: a second Rust library in the app would repeat its symbols.
        crate = FEX / "sw-drawing"
        if (crate / "Cargo.toml").exists():
            drawing = ["-DSW_DRAWING=1", "-I", crate / "include"]
        for name in ("StoredPreview", "StoredModel", "ModelScene", "ModelView", "DrawingPages", "DrawingView"):
            objects.append(Path(temp) / f"{name}.o")
            sp.run(["xcrun", "--sdk", SDK, "clang", "-arch", "arm64", "-mmacosx-version-min=14.0", "-fobjc-arc", "-O2",
                    "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter", *drawing, "-c", quicklook / f"{name}.m",
                    "-o", objects[-1]], check=True)
        build_launcher(contents / "MacOS/SOLIDWORKS", Path(temp), quicklook, objects, args.jobs)
        sp.run(["bash", REPO / "tools/solidworks-macos/build-icon.sh", resources / "SOLIDWORKS.icns"], check=True)

        plugins = Path(temp) / "plugins"
        bundle_id = BUNDLE_ID + (TEST_SUFFIX if args.test_build else "")
        # A test build's Quick Look extensions answer for a type no file has, so Finder keeps the installed ones.
        claimed = [f"{bundle_id}.none"] if args.test_build else []
        sp.run(["bash", REPO / "tools/solidworks-quicklook/build.sh", plugins, bundle_id, args.version, *claimed],
               check=True)
        (contents / "PlugIns").mkdir()
        for name in ("SOLIDWORKSThumbnail.appex", "SOLIDWORKSPreview.appex"):
            shutil.copytree(plugins / name, contents / "PlugIns" / name, symlinks=True)

        for name in ENGINE:
            shutil.copy2(FEX / name, engine / name)
        overlay = json.loads((args.overlay / "manifest.json").read_text())
        for name, expected in overlay.items():
            if digest(args.overlay / name) != expected:
                raise RuntimeError(f"Overlay file {name} differs from its manifest")
            (engine / "overlay" / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(args.overlay / name, engine / "overlay" / name)
        shutil.copy2(args.overlay / "manifest.json", engine / "overlay/manifest.json")

        sums = json.loads((args.compat / "checksums.json").read_text())
        (engine / "compat").mkdir()
        for name in ("wbemprox.dll", "msvcp140_atomic_wait.dll", "WpfShutdownProfiler.dll"):
            if digest(args.compat / name) != sums[name]:
                raise RuntimeError(f"{name} differs from checksums.json")
            shutil.copy2(args.compat / name, engine / "compat" / name)
        if "glu32.dll" in sums:
            # Wine's glu32 with Mesa GLU's NURBS renderer (ui-lab/CADNativeUI/build_glu32.py --strip).
            if digest(args.compat / "glu32.dll") != sums["glu32.dll"]:
                raise RuntimeError("glu32.dll differs from checksums.json")
            shutil.copy2(args.compat / "glu32.dll", engine / "compat/glu32.dll")
        shutil.copy2(args.compat / "checksums.json", engine / "compat/checksums.json")

        source = args.cadnativeui.resolve(strict=True)
        manifest = json.loads((source / "runtime-manifest.json").read_text())
        tree = source / "MetalSharp-Wine.app/Contents/lib/wine"
        native = engine / "cadnativeui"
        native.mkdir()
        modules = [("aarch64-unix/winemac.so", "winemac"), ("aarch64-unix/win32u.so", "win32u"),
                   ("aarch64-unix/ntdll.so", "ntdll"), ("../../MacOS/wineserver", "wineserver"),
                   ("aarch64-windows/mshtml.dll", "mshtml"), ("aarch64-windows/user32.dll", "user32")]
        if "ntdll_pe_sha256" in manifest:
            # Since 0.7.3: ntdll.dll that keeps FEX's executable memory with Wine's (launch.py OPTIONAL_RELEASE_MODULES).
            modules.append(("aarch64-windows/ntdll.dll", "ntdll_pe"))
        for key in ("windowscodecs", "kernelbase"):  # faster opening of documents
            if f"{key}_sha256" in manifest:
                modules.append((f"aarch64-windows/{key}.dll", key))
        for relative, key in modules:
            # A published compatibility payload has the same verified modules, laid out flat.
            module = tree / relative if tree.is_dir() else source / Path(relative).name
            if digest(module) != manifest[f"{key}_sha256"]:
                raise RuntimeError(f"{relative} differs from the CADNativeUI manifest")
            shutil.copy2(module, native / module.name)
        bridge = native / "cadnativeui_bridge.exe"
        sp.run([args.pe_compiler, "-municode", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-s", "-Wl,--no-insert-timestamp",
                FEX / "ui-lab/CADNativeUI/cadnativeui_bridge.c", "-o", bridge,
                "-lole32", "-loleaut32", "-luser32", "-lshell32", "-luuid"], check=True)
        manifest["bridge_sha256"] = digest(bridge)
        com_bridge = native / "SwBridge.exe"
        sp.run([args.pe_compiler, "-municode", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter", "-s",
                "-Wl,--no-insert-timestamp", FEX / "com-bridge/sw_bridge.c", "-o", com_bridge,
                "-lole32", "-loleaut32", "-luuid", "-luser32"], check=True)
        manifest["com_bridge_sha256"] = digest(com_bridge)
        watcher = native / "SwWatch.exe"
        sp.run([args.pe_compiler, "-municode", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-s", "-Wl,--no-insert-timestamp",
                FEX / "incident-recorder/sw_watch.c", "-o", watcher, "-luser32"], check=True)
        manifest["watcher_sha256"] = digest(watcher)
        rebuilt = ", ".join(Path(relative).name for relative, _ in modules)
        manifest["layout"] = (f"rebuilt {rebuilt} of the pinned MetalSharp Wine; "
                              "launch.py makes the runtime tree from the user's signed runtime")
        manifest.pop("entry", None)
        (native / "runtime-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

        licenses = resources / "licenses"
        shutil.copytree(FEX / "licenses", licenses)
        shutil.copy2(REPO / "LICENSE", licenses / "MIT-LICENSE.txt")
        (resources / "NOTICE.txt").write_text(
            "SOLIDWORKS 2025 for Apple Silicon - launcher and compatibility engine.\n\n"
            "Contains no SOLIDWORKS, Dassault Systemes, Microsoft or Wine runtime files.\n"
            "engine/cadnativeui: Wine modules (LGPL-2.1) rebuilt from MetalSharp Wine "
            f"{manifest['wine_revision']} with the patches in experiments/native-arm64-fex/ui-lab/CADNativeUI.\n"
            "engine/overlay: CADMetalGL, built from WineMetalGL (LGPL-3.0/GPL-3.0) with "
            "experiments/native-arm64-fex/patches.\n"
            "engine/compat: Wine builds of wbemprox and msvcp140_atomic_wait (LGPL-2.1) and the WPF shutdown "
            "helper (GCC Runtime Library Exception); glu32 (when present): Wine's glu32 (LGPL-2.1) with the NURBS "
            "renderer of Mesa GLU 9.0.3 (SGI Free Software License B 2.0, licenses/SGI-B-2.0.txt).\n"
            "The launcher contains libgit2 (GPL-2.0 with a linking exception, licenses/libgit2-COPYING.txt) and "
            "the zlib compressor (licenses/zlib.txt).\n"
            f"Source: {PROJECT}\n")

        identity = ["--sign", args.identity] if args.identity else ["--sign", "-"]
        if args.keychain:
            identity += ["--keychain", args.keychain.resolve(strict=True)]
        signing = identity + (["--options", "runtime", "--timestamp"] if args.developer_id else ["--timestamp=none"])
        if not args.without_bundled_python:
            install_python(contents / "Resources", args.python_archive, signing)

        helpers = contents / "Helpers"
        helpers.mkdir()
        ansys = helpers / "AnsysRunner"
        sp.run(["xcrun", "--sdk", SDK, "clang++", "-arch", "arm64", "-mmacosx-version-min=14.0",
                "-std=c++20", "-fobjc-arc", "-O2", "-Wall", "-Wextra", "-Werror", "-framework", "Foundation",
                *sorted((HERE / "AnsysNative").glob("*.mm")), "-o", ansys], check=True)
        sp.run(["codesign", "--force", *signing, ansys], check=True)
        build_sw_setup(helpers / "sw-setup", signing, Path(temp) / "sw-setup-build")
        if args.identity:
            # The extensions keep their sandbox entitlements and take the app's certificate.
            for name in ("SOLIDWORKSThumbnail.appex", "SOLIDWORKSPreview.appex"):
                sp.run(["codesign", "--force", *signing, "--preserve-metadata=entitlements",
                        contents / "PlugIns" / name], check=True)
        sp.run(["codesign", "--force", *signing, app], check=True)
        sp.run(["codesign", "--verify", "--strict", "--deep", app], check=True)
        app.rename(output)
    print(output)


if __name__ == "__main__":
    main()
