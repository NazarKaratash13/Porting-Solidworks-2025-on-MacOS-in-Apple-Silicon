"""Exercise the source Quick Look controller with private CAD and invalid documents."""
from pathlib import Path
import plistlib
import subprocess as sp

from . import engine
from .runtime import command


def run(folder, fixture):
    fixture = Path(fixture).resolve(strict=True)
    source = engine.ROOT / "tools/solidworks-quicklook"
    probe = engine.ROOT / "tools/solidworks_qa/fixtures/quicklook_controller.m"
    executable = folder / "quicklook-controller"
    build = ["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-mmacosx-version-min=14.0",
             "-fobjc-arc", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter",
             "-DSW_THUMBNAIL=0", "-I", str(source), str(probe)]
    build += [str(source / f"{name}.m") for name in ("StoredPreview", "StoredModel", "ModelScene", "ModelView")]
    for framework in ("Foundation", "CoreGraphics", "ImageIO", "AppKit", "SceneKit", "Metal", "QuickLookUI"):
        build += ["-framework", framework]
    command(build + ["-lz", "-o", str(executable)], folder, "build", 90)
    command([str(executable), str(fixture)], folder, "cad-model", 30)
    result = (folder / "cad-model.log").read_text(encoding="utf-8", errors="replace")
    engine.require("model parts=" in result and "complete=1" in result, "quicklook.model",
                   "The CAD fixture did not produce a complete model")

    invalid = folder / "invalid.SLDPRT"
    invalid.write_bytes(b"not a SOLIDWORKS document\n")
    with (folder / "invalid.log").open("wb") as log:
        try:
            rc = sp.run([str(executable), str(invalid)], stdout=log, stderr=sp.STDOUT, timeout=30).returncode
        except sp.TimeoutExpired as error:
            raise engine.Violation("quicklook.invalid.timeout", "Invalid input did not complete") from error
    engine.require(rc == 4 and "error 1" in (folder / "invalid.log").read_text(errors="replace"),
                   "quicklook.invalid", "Invalid input was not rejected by the controller")
    return {"fixture_sha256": engine.sha(fixture), "controller": result.strip(),
            "scope": "controller compiled from checkout; Finder registration and packaged extension not exercised"}


def system(folder, fixture, application):
    fixture = Path(fixture).resolve(strict=True)
    fixture_hash = engine.sha(fixture)
    app = Path(application).resolve(strict=True)
    extension = app / "Contents/PlugIns/SOLIDWORKSPreview.appex"
    with (extension / "Contents/Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    identifier = info["CFBundleIdentifier"]
    listing = sp.run(["/usr/bin/pluginkit", "-m", "-p", "com.apple.quicklook.preview", "-v", "-i", identifier],
                     check=True, capture_output=True, text=True, timeout=15).stdout.splitlines()
    enabled = [row for row in listing if row.startswith("+")]
    if len(enabled) != 1 or not enabled[0].rstrip().endswith(str(extension)):
        raise RuntimeError("The requested application's preview extension is not the registered enabled provider")
    sp.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], check=True,
           capture_output=True, timeout=90)
    plugin = extension / "Contents/MacOS" / info["CFBundleExecutable"]
    provider_hash = engine.sha(plugin)
    executable = folder / "quicklook-system"
    source = engine.ROOT / "tools/solidworks_qa/fixtures/quicklook_system.swift"
    command(["xcrun", "--sdk", "macosx", "swiftc", "-O", "-framework", "Quartz", "-framework", "AppKit",
             "-framework", "ApplicationServices", str(source), "-o", str(executable)], folder, "build-system", 90)
    with (folder / "system.log").open("wb") as log:
        try:
            rc = sp.run([str(executable), str(fixture)], stdout=log, stderr=sp.STDOUT, timeout=30).returncode
        except sp.TimeoutExpired as error:
            raise RuntimeError("System Quick Look test timed out") from error
    output = (folder / "system.log").read_text(encoding="utf-8", errors="replace").strip()
    if rc == 2:
        raise RuntimeError(output)
    engine.require(rc == 0, "quicklook.system", f"System Quick Look test failed: {output}")
    if engine.sha(plugin) != provider_hash or engine.sha(fixture) != fixture_hash:
        raise RuntimeError("The provider or input fixture changed during the test")
    return {"fixture_sha256": fixture_hash, "provider_sha256": provider_hash,
            "provider": identifier, "result": output,
            "scope": "registered system preview and composited frame on the active Mac desktop"}
