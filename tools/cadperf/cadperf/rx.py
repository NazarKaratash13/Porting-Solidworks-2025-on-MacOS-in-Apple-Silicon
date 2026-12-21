"""Read the printed measurements in an English SOLIDWORKS Rx report."""

import math
import re
from pathlib import Path

REPORT_LIMIT = 256 * 1024
CORE_METRICS = {"graphics": "Graphics", "processor": "Processor", "io": "I/O", "overall": "Overall"}
OPTIONAL_METRICS = {"realview": "RealView Performance", "simulation": "Simulation",
                    "rendering": "Rendering"}
SECTION = re.compile(r"^\*{4} (.+?) \*{4}$")
VALUE = re.compile(r"\d+(?:[.,]\d+)?")


def read_rx_report(path: Path) -> dict:
    with path.open("rb") as stream:
        raw = stream.read(REPORT_LIMIT + 1)
    if len(raw) > REPORT_LIMIT:
        raise ValueError("The Rx report exceeds 256 KiB.")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif raw[1:2] == b"\0":
        encoding = "utf-16-le"
    else:
        encoding = "utf-8-sig"
    lines = [line.strip() for line in raw.decode(encoding).splitlines() if line.strip()]
    if not any(line.casefold() == "solidworks performance test" for line in lines):
        raise ValueError("Expected the English SOLIDWORKS Performance Test report.")

    labels = {f"solidworks performance test results - {label.casefold()}": key
              for key, label in CORE_METRICS.items()}
    labels.update({label.casefold(): key for key, label in OPTIONAL_METRICS.items()})
    reported = {}
    for index, line in enumerate(lines[:-1]):
        header = SECTION.fullmatch(line)
        if not header:
            continue
        metric = labels.get(header[1].casefold())
        if metric is None:
            continue
        if metric in reported:
            raise ValueError(f"Duplicate Rx metric {metric}.")
        value = lines[index + 1]
        if value == "-":
            reported[metric] = None
        elif VALUE.fullmatch(value):
            seconds = float(value.replace(",", "."))
            if not math.isfinite(seconds):
                raise ValueError(f"Invalid value in Rx metric {metric}.")
            reported[metric] = seconds
        else:
            raise ValueError(f"Invalid value in Rx metric {metric}.")

    missing = [metric for metric in CORE_METRICS if reported.get(metric) is None]
    zero = [metric for metric in CORE_METRICS if reported.get(metric) == 0]
    has_scores = not (missing or zero)
    return {
        "status": "reported" if has_scores else "invalid",
        "reported_seconds": reported,
        "scores_seconds": reported if has_scores else None,
        "missing_core_metrics": missing,
        "zero_core_metrics": zero,
    }
