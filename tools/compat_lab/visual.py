"""Compare expected Win32 controls with independent compositor frames."""
from collections import Counter
import json
from pathlib import Path
from statistics import median

from .capture import retina_frame, sha

SIZE = 24
MAX_PIXELS = 24_000_000


def load(path):
    path = path.resolve(strict=True)
    metadata = json.loads(path.read_text(encoding="utf-8"))
    frames = metadata.get("frames", [])
    names = [entry["file"] for entry in frames]
    if (metadata.get("schema") != 1 or len(frames) != 2 or len(set(names)) != 2
            or metadata.get("kind") not in {"live", "negative-control"}):
        raise ValueError(f"{path.name} requires two independent compositor samples")
    return metadata, [(entry, frame_image(path.parent, entry)) for entry in frames]


def frame_image(folder, entry):
    from PIL import Image

    name = Path(entry["file"])
    if len(name.parts) != 1 or name.name != str(name) or name.suffix.casefold() != ".png":
        raise ValueError("A capture must name a local PNG")
    path = folder / name
    if path.is_symlink() or sha(path) != entry["sha256"]:
        raise ValueError(f"Capture fingerprint does not match: {name}")
    with Image.open(path) as source:
        if source.format != "PNG" or source.width * source.height > MAX_PIXELS:
            raise ValueError("Unsupported compositor image")
        return source.convert("RGB")


def size(rect):
    left, top, right, bottom = rect
    return right - left, bottom - top


def intersect(a, b):
    return [max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])]


def distance(rgb, other):
    return max(abs(a - b) for a, b in zip(rgb, other))


def variation(image):
    pixels = list(image.resize((SIZE, SIZE)).getdata())
    ground = tuple(median(channel) for channel in zip(*pixels))
    return ground, sum(distance(color, ground) >= 24 for color in pixels) / len(pixels)


def sample(entry, image, target):
    if not entry["stable"]:
        return {"state": "INCONCLUSIVE", "reason": "Win32 state changed around capture"}
    state = entry["controls"].get(target, {})
    if state.get("logic") == "not-found":
        return {"state": "LOGICALLY_ABSENT", "reason": "adapter could not locate the expected control"}
    if state.get("logic") == "logically-hidden":
        return {"state": "LOGICALLY_HIDDEN", "reason": "Win32 says the control or an ancestor is hidden"}
    if state.get("logic") != "expected-visible":
        return {"state": "INCONCLUSIVE", "reason": "logical visibility is unavailable"}
    frame = entry["frame_rect"]
    gw, gh = size(frame)
    hw, hh = size(entry["window"]["bounds"])
    pw, ph = image.size
    if min(gw, gh, hw, hh) <= 0 or abs(gw / gh / (pw / ph) - 1) > .035 or abs(hw / hh / (pw / ph) - 1) > .035:
        return {"state": "INCONCLUSIVE", "reason": "guest and compositor frame alignment is ambiguous"}
    roi = state["rect"]
    w, h = size(roi)
    if min(w, h) <= 0:
        return {"state": "LAYOUT_EMPTY", "reason": "the existing control has no positive area"}
    # The control border can stay visible when the owner-drawn glyph disappears.
    inset_x, inset_y = round(w * .15), round(h * .15)
    interior = [roi[0]+inset_x, roi[1]+inset_y, roi[2]-inset_x, roi[3]-inset_y]
    if intersect(intersect(interior, frame), state["clip"]) != interior:
        return {"state": "INCONCLUSIVE", "reason": "control interior is clipped"}
    if state["enabled"] and not state["hit"]:
        return {"state": "INCONCLUSIVE", "reason": "control center is obscured in the Win32 hit test"}
    px = [round((interior[i] - frame[i % 2]) * (pw / gw if i % 2 == 0 else ph / gh))
          for i in range(4)]
    if min(size(px)) < 8 or variation(image)[1] < .035:
        return {"state": "INCONCLUSIVE", "reason": "capture lacks sufficient frame or control detail"}
    crop = image.crop(px)
    background, foreground = variation(crop)
    return {"state": "SAMPLED", "rect": px, "background": background, "foreground": foreground,
            "enabled": state["enabled"], "pixels": crop.resize((SIZE, SIZE))}


def inspect_sample(expected, observed):
    if expected["state"] != "SAMPLED" or expected["foreground"] < .065:
        return "INCONCLUSIVE", "reference lacks a distinguishable visible interior"
    if observed["state"] != "SAMPLED":
        return observed["state"], observed["reason"]
    if expected["enabled"] != observed["enabled"]:
        return "STATE_CHANGED", "enabled state differs from the reference"
    if observed["foreground"] < .025 and distance(expected["background"], observed["background"]) < 30:
        return "MISSING_RENDER", "expected glyph was replaced by the surrounding background"
    left, right = expected["pixels"], observed["pixels"]
    differences = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            pairs = [(left.getpixel((x, y)), right.getpixel((x+dx, y+dy)))
                     for y in range(2, SIZE-2) for x in range(2, SIZE-2)]
            differences.append(sum(sum(abs(a-b) for a, b in zip(ref, cur)) for ref, cur in pairs)
                               / (len(pairs)*3))
    if min(differences) <= 15:
        return "VISUAL_MATCH", "control interior matches the reference"
    return "INCONCLUSIVE", "control is rendered differently and needs a visual comparison"


def inspect(reference, candidate, folder):
    from PIL import ImageDraw

    if reference.resolve() == candidate.resolve() or sha(reference) == sha(candidate):
        raise ValueError("Reference and candidate must come from separate observations")
    ref, reference_frames = load(reference)
    current, candidate_frames = load(candidate)
    identity = ("application", "scenario", "revision", "locale")
    if any(not ref.get(key) or ref[key] != current.get(key) for key in identity):
        raise ValueError("Reference and candidate need matching application, scenario, revision and locale")
    if ref["kind"] != "live" or ref.get("functional_status") != "PASSED":
        raise ValueError("The reference must be a live capture from a passing functional session")
    if ref["origin"] not in {"wine-macos", "native-windows"} or current["origin"] != "wine-macos":
        raise ValueError("Unsupported compositor evidence origins")
    for metadata, frames in ((ref, reference_frames), (current, candidate_frames)):
        if metadata["origin"] == "wine-macos":
            for entry, image in frames:
                if not retina_frame(image.size, entry["window"]["bounds"], guest=entry["frame_rect"],
                                    dpi=entry.get("dpi", 0)):
                    raise ValueError("Mac comparisons require Retina 2x, 192 DPI and aligned guest pixels")
    if ref["origin"] == "wine-macos" and ref.get("build", {}).get("graphics") != current.get("build", {}).get("graphics"):
        raise ValueError("Mac comparisons need the same graphics preset")
    keys = sorted(reference_frames[0][0]["controls"])
    if not keys or set(reference_frames[1][0]["controls"]) != set(keys):
        raise ValueError("The reference target list must agree across both samples")

    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    overlay = candidate_frames[0][1].copy()
    draw = ImageDraw.Draw(overlay)
    targets = {}
    colors = {"VISUAL_MATCH": "#17814e", "MISSING_RENDER": "#e03131"}
    for key in keys:
        observations = []
        for (old, old_image), (new, new_image) in zip(reference_frames, candidate_frames):
            left, right = sample(old, old_image, key), sample(new, new_image, key)
            state, reason = inspect_sample(left, right)
            observations.append({"state": state, "reason": reason, "rect": right.get("rect"),
                                 "foreground": right.get("foreground"), "reference_foreground": left.get("foreground")})
        states = {point["state"] for point in observations}
        state = states.pop() if len(states) == 1 else "INCONCLUSIVE"
        targets[key] = {"state": state, "samples": observations}
        if coords := observations[0]["rect"]:
            draw.rectangle(coords, outline=colors.get(state, "#b36b00"), width=3)
    overlay.save(folder / "annotated.png")
    boxes = [target["samples"][0]["rect"] for target in targets.values() if target["samples"][0]["rect"]]
    if boxes:
        zoom = (max(0, min(rect[0] for rect in boxes)-24), max(0, min(rect[1] for rect in boxes)-24),
                min(overlay.width, max(rect[2] for rect in boxes)+24),
                min(overlay.height, max(rect[3] for rect in boxes)+24))
        overlay.crop(zoom).save(folder / "controls.png")
    counts = Counter(item["state"] for item in targets.values())
    failure = any(counts[state] for state in
                  ("MISSING_RENDER", "LOGICALLY_ABSENT", "LOGICALLY_HIDDEN", "LAYOUT_EMPTY", "STATE_CHANGED"))
    status = "FAILED" if failure else "PASSED" if counts["VISUAL_MATCH"] == len(targets) else "INCONCLUSIVE"
    report = {"schema": 1, **{key: ref[key] for key in identity}, "kind": current["kind"], "status": status,
              "reference_origin": ref["origin"], "candidate_origin": current["origin"], "build": current.get("build"),
              "candidate_scale": 2, "candidate_dpi": 192,
              "inputs": {"reference": sha(reference), "candidate": sha(candidate)},
              "targets": targets, "counts": dict(counts), "evidence": "annotated.png"}
    (folder / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
