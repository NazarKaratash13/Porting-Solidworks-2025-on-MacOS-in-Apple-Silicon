#!/usr/bin/env python3
"""Extract the Win32 route of the one pointer gesture in a PropertyManager replay."""

import argparse
import json
from pathlib import Path
import re


HIT = re.compile(r"^point .*\bhit=([\da-fA-F]+) class=(\S+) pid=(\d+) thread=(\d+)"
                 r" client=(-?\d+),(-?\d+) dpi=(\d+) nchittest_observed=(\d+) nchittest=(-?\d+)"
                 r" foreground=[\da-fA-F]+ gui=\d+ capture=([\da-fA-F]+)", re.M)
NATIVE = re.compile(r"macdrv_mouse_button .* button 0 (pressed|released) at \((-?\d+),(-?\d+)\)")
MESSAGE = re.compile(r"spy_enter_message\s+\(0x([\da-f]+)\).*?\b(WM_\w+)\b"
                     r".*?\bwp=([\da-f]+) lp=([\da-f]+)")
PREFIX = re.compile(r"^(\d+\.\d+):([\da-f]+):([\da-f]+):")


def extract(replay, hit_log, wine_log):
    hit = HIT.search(hit_log)
    if not hit:
        raise ValueError("No matching Win32 hit test was saved.")
    hwnd, cls, pid, thread, x, y, dpi, observed, ht, capture = hit.groups()
    hwnd, pid, thread = int(hwnd, 16), int(pid), int(thread)
    host = {event["phase"]: event for event in replay["host_click"]}
    gx, gy = replay["target"]["guest_screen"]
    native = {}
    messages = []
    native_capture = []
    down_ms, up_ms = (host[key]["posted_ns"] / 1e6 for key in ("down", "up"))
    start_ms = host.get("move", host["down"])["posted_ns"] / 1e6
    for line in wine_log.splitlines():
        stamp = PREFIX.match(line)
        if not stamp or int(stamp[2], 16) != pid or int(stamp[3], 16) != thread:
            continue
        ms = round(float(stamp[1]) * 1000)
        if not start_ms - 2 <= ms <= up_ms + 1000:
            continue
        if "macdrv_SetCapture " in line or "macdrv_handle_event RELEASE_CAPTURE " in line:
            native_capture.append({"ms": ms, "trace": line.split(":trace:", 1)[-1]})
        mac = NATIVE.search(line)
        if mac and tuple(map(int, mac.groups()[1:])) == (gx, gy):
            phase = {"pressed": "down", "released": "up"}[mac[1]]
            target_ms = host[phase]["posted_ns"] / 1e6
            if -2 <= ms - target_ms <= 300:
                native.setdefault(phase, ms)
        m = MESSAGE.search(line)
        if not m:
            continue
        target, event, wp, lp = int(m[1], 16), m[2], int(m[3], 16), int(m[4], 16)
        if "DefWindowProc:" in line:
            continue
        if (event in ("WM_LBUTTONDOWN", "WM_LBUTTONUP") and
                (ms < down_ms - 2 or " dispatched " not in line)):
            continue
        if ((target == hwnd and event in
             ("WM_LBUTTONDOWN", "WM_LBUTTONUP", "WM_CAPTURECHANGED", "WM_CANCELMODE")) or
                (event == "WM_COMMAND" and lp == hwnd and wp >> 16 == 0)):
            messages.append({"event": event, "ms": ms, "target": hex(target), "wparam": wp, "lparam": lp})
    down = next((i for i, row in enumerate(messages) if row["event"] == "WM_LBUTTONDOWN"
                 and "down" in native and row["ms"] >= native["down"]), None)
    up = next((i for i, row in enumerate(messages) if row["event"] == "WM_LBUTTONUP"
               and "up" in native and row["ms"] >= native["up"]), None)
    delivered = down is not None and up is not None and down < up
    expected_client = (int(x) & 0xffff) | ((int(y) & 0xffff) << 16)
    # Between those two messages the capture callback is still part of the gesture.
    captures = [row["lparam"] for row in messages[down+1:up] if row["event"] == "WM_CAPTURECHANGED"
                ] if delivered else []
    return {"hit": {"hwnd": hex(hwnd), "class": cls, "dpi": int(dpi), "nchittest": int(ht) if int(observed) else None,
                    "client": [int(x), int(y)], "capture_before": hex(int(capture, 16))},
            "native_ms": native, "native_capture": native_capture, "messages": messages, "both_delivered": delivered,
            "coordinates_match": delivered and messages[down]["lparam"] == messages[up]["lparam"] == expected_client,
            "capture_changes_between": [hex(window) for window in captures],
            "capture_reset_after_self_notification": any(a == hwnd and b == 0
                                                         for a, b in zip(captures, captures[1:])),
            "button_command": delivered and any(row["event"] == "WM_COMMAND" for row in messages[up+1:]),
            "command_pass": replay.get("command_pass")}


def load(directory):
    return extract(json.loads((directory / "replay.json").read_text()),
                   (directory / "guest-hit-and-dc.log").read_text(),
                   (directory / "wine-input.log").read_text(errors="replace"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    args = parser.parse_args()
    print(json.dumps(load(args.result), indent=2))
