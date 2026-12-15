"""Exercise the source Quick Look controller with private CAD and invalid documents."""
from pathlib import Path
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
