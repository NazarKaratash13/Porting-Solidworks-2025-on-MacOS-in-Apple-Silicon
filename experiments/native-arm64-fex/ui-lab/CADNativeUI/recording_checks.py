#!/usr/bin/env python3
"""Reproduce the six screen-level signatures in the supplied 100-second clip."""

import argparse
from functools import lru_cache
import io
import json
from pathlib import Path
import subprocess as sp

from PIL import Image, ImageChops


@lru_cache(maxsize=6)
def frame(video, seconds):
    data = sp.check_output(["ffmpeg","-v","error","-ss",str(seconds),"-i",video,
                           "-map","0:v:0","-frames:v","1","-f","image2pipe","-c:v","png","-"])
    decoded = Image.open(io.BytesIO(data)).convert("RGB")
    if decoded.size != (3600,2338):
        raise ValueError(f"Expected this recording's 3600x2338 raster, got {decoded.size}.")
    return decoded


def ink(image, box):
    return sum(image.crop(box).convert("L").histogram()[:140])


def delta(first, second, box, threshold=12):
    d = ImageChops.difference(first.crop(box),second.crop(box)).convert("L")
    return sum(d.histogram()[threshold:])


def run(video):
    def at(sec):
        return frame(video,sec)

    section = (37,634,150,664)
    title = (45,435,214,472)
    circle_section = (20,665,220,697)
    viewport = (2010,305,2780,880)
    pane_inside = (3330,352,3547,535)
    pane_edge = (3548,354,3600,418)
    dock_tabs = (3548,420,3600,540)
    leftover = (3549,355,3598,380)
    result = {
        "heads_up_scene_changes": {
            "menu_and_scene_roi_delta":delta(at(46.60), at(50.70),viewport),
            "visibility_evidence":"scene menus appear from the nearly obscured toolbar",
        },
        "property_first": {
            "direction_1_ink_21_32":ink(at(21.32),section),
            "direction_1_ink_21_50":ink(at(21.50),section),
            "direction_1_ink_21_72":ink(at(21.72),section),
            "main_title_ink":[ink(at(t),title) for t in (21.32,21.50,21.72)],
        },
        "pane_open": {
            "inner_delta_56_75_to_57_40":delta(at(56.75),at(57.4),pane_inside),
            "edge_delta_56_75_to_57_40":delta(at(56.75),at(57.4),pane_edge),
            "inner_delta_57_40_to_63_40":delta(at(57.4),at(63.4),pane_inside),
        },
        "pane_collapse": {
            "tabs_delta_63_40_to_64_10":delta(at(63.4),at(64.1),dock_tabs),
            "small_upper_patch_delta_64_10_to_69_80":delta(at(64.1),at(69.8),leftover),
            "viewport_delta_64_10_to_69_80":delta(at(64.1),at(69.8),viewport),
        },
        "property_repeat": {
            "circle_section_ink":[ink(at(t),circle_section) for t in (84.30,85,91.3)],
            "circle_main_title_ink":[ink(at(t),title) for t in (84.30,85,91.3)],
            "second_boss_section_ink":[ink(at(t),section) for t in (96.2,98.0)],
            "second_boss_main_title_ink":[ink(at(t),title) for t in (96.2,98.0)],
        },
        "confirmation_transition": {
            "page_still_painted_at_s":31.0,
            "feature_tree_painted_by_s":31.6,
            "left_panel_delta":delta(at(31.0),at(31.6),(0,432,358,750)),
            "event_or_command_latency_measured":False,
        },
    }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording",type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.recording.resolve(strict=True)),indent=2))
