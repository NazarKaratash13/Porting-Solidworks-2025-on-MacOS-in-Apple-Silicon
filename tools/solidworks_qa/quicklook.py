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
             "-DSW_THUMBNAIL=0", "-DSW_DRAWING=0", "-I", str(source), str(probe)]
    build += [str(source / f"{name}.m") for name in ("StoredPreview", "StoredModel", "ModelScene", "ModelView", "DrawingPages", "DrawingView")]
    for framework in ("Foundation", "CoreGraphics", "ImageIO", "AppKit", "SceneKit", "Metal", "PDFKit", "QuickLookUI"):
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
    def invoke(label, *args):
        path = folder / f"{label}.log"
        with path.open("wb") as log:
            try:
                rc = sp.run([str(executable), str(fixture), *args], stdout=log, stderr=sp.STDOUT,
                            timeout=30).returncode
            except sp.TimeoutExpired as error:
                raise RuntimeError(f"System Quick Look {label} timed out") from error
        return rc, path.read_text(encoding="utf-8", errors="replace").strip()

    rc, output = invoke("system")
    if rc == 2:
        raise RuntimeError(output)
    engine.require(rc == 0, "quicklook.system", f"System Quick Look test failed: {output}")
    controls = {}
    for mode, expected in (("opaque", "occluded"), ("small", "occluded"),
                           ("translucent", "occluded"), ("protected", "uninspectable overlap")):
        control_rc, control_output = invoke("control-" + mode, mode)
        engine.require(control_rc != 0, "quicklook.occlusion", f"Occlusion detector missed the {mode} control")
        if control_rc != 2 or "CONTROL verified" not in control_output or f"UNAVAILABLE {expected}" not in control_output:
            raise RuntimeError(f"Occlusion control {mode} was inconclusive: {control_output}")
        controls[mode] = "DETECTED"
    control_rc, control_output = invoke("control-transparent", "transparent")
    if control_rc != 0 or "CONTROL verified" not in control_output:
        raise RuntimeError(f"Transparent control was inconclusive: {control_output}")
    controls["transparent"] = "OBSERVED"
    if engine.sha(plugin) != provider_hash or engine.sha(fixture) != fixture_hash:
        raise RuntimeError("The provider or input fixture changed during the test")
    return {"fixture_sha256": fixture_hash, "provider_sha256": provider_hash,
            "provider": identifier, "result": output, "occlusion_controls": controls,
            "scope": "registered system preview and composited frame on the active Mac desktop"}
