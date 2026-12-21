"""Translate the SOLIDWORKS Win32 and macOS probes into a laboratory observation."""
from hashlib import file_digest
import json
import math
from pathlib import Path
import struct
import subprocess as sp
import time


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def retina_frame(pixels, bounds, *, guest=None, dpi=None):
    """Bounds are macOS points. Permit only edge rounding, never upscale the bitmap."""
    pw, ph = pixels
    left, top, right, bottom = bounds
    w, h = right - left, bottom - top
    if not all(math.isfinite(v) and v > 0 for v in (w, h, pw, ph)) or abs(pw - 2*w) > 1 or abs(ph - 2*h) > 1:
        return False
    if dpi is not None and dpi != 192:
        return False
    if guest is not None:
        x, y, r, b = guest
        # Non-client borders differ between the HWND and Cocoa.
        if not (abs((r-x)/pw - 1) <= .035 and abs((b-y)/ph - 1) <= .035):
            return False
    return True


def png_pixels(path):
    with path.open("rb") as stream:
        header = stream.read(24)
    if len(header) != 24 or header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        raise ValueError("Invalid compositor PNG")
    return struct.unpack(">II", header[16:])


def read_probe(process, output):
    output.write_text(process.stdout + process.stderr, encoding="utf-8")
    if process.returncode:
        raise RuntimeError(f"Win32 control probe exited with {process.returncode}; see {output.name}")
    result = {"controls": {}}
    for line in process.stdout.splitlines():
        if line.startswith("pm_frame "):
            fields = dict(field.split("=", 1) for field in line.split()[1:])
            result.update(frame=int(fields["hwnd"], 16), frame_rect=rect(fields["rect"]), dpi=int(fields["dpi"]))
        if line.startswith("pm_control "):
            fields = dict(field.split("=", 1) for field in line.split()[1:])
            if fields.get("matches") == "0":
                state = {"logic": "not-found"}
            elif "matches" in fields:
                state = {"logic": "ambiguous", "matches": int(fields["matches"])}
            else:
                state = {"logic": "expected-visible" if fields["visible"] == "1" else "logically-hidden",
                         "hwnd": int(fields["hwnd"], 16), "id": int(fields["id"]),
                         "rect": rect(fields["rect"]), "clip": rect(fields["clip"]),
                         "enabled": fields["enabled"] == "1", "hit": fields["hit"] == "1",
                         **{key: int(fields[key], 16) for key in ("parent", "previous", "style", "exstyle")}}
            result["controls"][fields["key"]] = state
    if "frame_rect" not in result or set(result["controls"]) != {"accept", "cancel"}:
        raise RuntimeError(f"Win32 control evidence is incomplete; see {output.name}")
    return result


def rect(value):
    return [int(part) for part in value.split(",")]


def propertymanager(out, host_tool, host_pid, guest, guest_pid, frame, revision, build):
    """Sample pixels between two equal Win32 observations of the expected controls."""
    frames = []
    for index in range(1, 3):
        for attempt in range(1, 4):
            prefix = f"compositor-{index}-{attempt}"
            before = read_probe(guest(guest_pid, "inspect", str(frame)), out / f"{prefix}-before.log")
            if before["frame"] != frame:
                raise RuntimeError("The Win32 probe selected a different frame")
            path = out / f"{prefix}.png"
            result = sp.run([host_tool, "capture", str(host_pid), path], text=True, capture_output=True, timeout=15)
            (out / f"{prefix}-host.log").write_text(result.stdout + result.stderr, encoding="utf-8")
            if not result.returncode:
                window = json.loads(result.stdout)
                if window["pid"] != host_pid:
                    raise RuntimeError("The compositor selected a different process")
                if not retina_frame(png_pixels(path), window["bounds"], guest=before["frame_rect"], dpi=before["dpi"]):
                    raise RuntimeError("Retina 2x and a matching 192 DPI Win32 frame are required")
                after = read_probe(guest(guest_pid, "inspect", str(frame)), out / f"{prefix}-after.log")
                if before == after or attempt == 3:
                    break
            if result.returncode == 4 or attempt == 3:
                raise RuntimeError(f"Compositor capture exited with {result.returncode}: {result.stderr.strip()}")
            time.sleep(.6)
        frames.append({"file": path.name, "sha256": sha(path), "window": window, "frame_rect": before["frame_rect"],
                       "dpi": before["dpi"], "controls": before["controls"], "stable": before == after})
        if index == 1:
            time.sleep(0.7)
    return {"schema": 1, "application": "solidworks", "scenario": "boss-extrude", "revision": revision,
            "locale": "en", "origin": "wine-macos", "kind": "live", "build": build, "frames": frames}
