"""Controlled visual omission performed on a private copy of captured evidence."""
import json

from . import visual
from .capture import sha


def omission(reference, candidate, target, out):
    from PIL import ImageDraw

    baseline = visual.inspect(reference, candidate, out / "baseline")
    if baseline["status"] != "PASSED" or baseline["kind"] != "live" or target not in baseline["targets"]:
        raise ValueError("The live candidate and requested control must pass before applying a mutation")
    observation, frames = visual.load(candidate)
    observation["kind"] = "negative-control"
    observation["mutation"] = {"target": target, "source_capture": sha(candidate),
                               "method": "replace both glyph interiors with the local background"}
    folder = out / "capture"
    folder.mkdir(mode=0o700, exist_ok=False)
    for entry, image in frames:
        sampled = visual.sample(entry, image, target)
        pixels = [round(channel) for channel in sampled["background"]]
        left, top, right, bottom = sampled["rect"]
        ImageDraw.Draw(image).rectangle((left, top, right - 1, bottom - 1), fill=tuple(pixels))
        file = folder / entry["file"]
        image.save(file)
        entry["sha256"] = sha(file)
    manifest = folder / "capture.json"
    manifest.write_text(json.dumps(observation, indent=2) + "\n", encoding="utf-8")
    result = visual.inspect(reference, manifest, out / "result")
    return (result["targets"][target]["state"] == "MISSING_RENDER"
            and all(result["targets"][key]["state"] == expected["state"]
                    for key, expected in baseline["targets"].items() if key != target))
