"""How much room a step needs, and whether the volume keeps a reserve after it (installer, cache warm-up).

Sizes count allocated blocks, so sparse files and APFS clones are not counted at their apparent size."""

import os
from pathlib import Path
import shutil

GIB = 1 << 30
RESERVE = 25 * GIB  # free space left for macOS and SOLIDWORKS' own files after any step


def folder_size(path, limit=None):
    """Allocated bytes under `path`, without following links; stops early once past `limit`."""
    total = 0
    for root, folders, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                info = os.lstat(os.path.join(root, name))
            except OSError:
                continue
            total += getattr(info, "st_blocks", 0) * 512 or info.st_size
            if limit is not None and total > limit:
                return total
    return total


def plan(path, needed, reserve=RESERVE, free=None):
    """{"free", "needed", "reserve", "ok", "short_by"} for writing `needed` bytes on the volume of `path`."""
    path = Path(path)
    while not path.exists() and path != path.parent:
        path = path.parent
    free = shutil.disk_usage(path).free if free is None else free
    short = max(0, needed + reserve - free)
    return {"free": free, "needed": needed, "reserve": reserve, "ok": short == 0, "short_by": short}


def describe(result):
    gib = lambda value: f"{value / GIB:.1f} GiB"
    if result["ok"]:
        return f"{gib(result['needed'])} needed, {gib(result['free'] - result['needed'])} stays free"
    return (f"Not enough space: {gib(result['needed'])} needed and {gib(result['reserve'])} kept free, "
            f"{gib(result['free'])} free; free {gib(result['short_by'])} more")
