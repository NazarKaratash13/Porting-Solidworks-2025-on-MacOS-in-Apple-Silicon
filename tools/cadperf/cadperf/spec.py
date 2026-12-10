"""Compare saved SPECapc graphics results against SPEC's reference machine."""

import math
import xml.etree.ElementTree as ET
from pathlib import Path

GPU_WEIGHTS = {
    "Shaded": 0.22,
    "ShadedWithEdges": 0.22,
    "Shaded_RealView_Shadow_AO": 0.22,
    "ShadedWithEdges_RealView_Shadow_AO": 0.22,
    "HiddenLinesRemoved": 0.06,
    "Drawing": 0.06,
}


def read_results(path: Path) -> tuple[dict, dict]:
    with path.open("rb") as file:
        contents = file.read(2_000_001)
    if len(contents) > 2_000_000 or b"<!DOCTYPE" in contents.replace(b"\0", b"").upper():
        raise ValueError(f"Unsupported SPECapc XML in {path}")
    root = ET.fromstring(contents)
    if root.tag != "Results":
        raise ValueError(f"Expected a SPECapc Results document in {path}")
    cases = {}
    for case in root.findall(".//TestCase"):
        kind, name = case.get("TestType"), case.findtext("Name")
        if not kind or not name:
            raise ValueError(f"SPECapc case has no type or model name in {path}")
        weighting = float(case.findtext("Weighting", "nan"))
        seconds = float(case.findtext("Time", "nan"))
        key = (kind, name, weighting)
        if not math.isfinite(weighting) or not math.isfinite(seconds) or seconds < 0:
            raise ValueError(f"Invalid weighting or time for {kind} / {name} in {path}")
        if key in cases:
            raise ValueError(f"Duplicate SPECapc case {kind} / {name} in {path}")
        cases[key] = seconds
    if not cases:
        raise ValueError(f"No SPECapc cases found in {path}")
    return cases, root.attrib


def score_results(path: Path, reference: dict) -> tuple[dict, set]:
    cases, settings = read_results(path)
    by_kind = {}
    matched = set()
    details = []
    for key in cases.keys() & reference.keys():
        kind, model, _ = key
        seconds, reference_seconds = cases[key], reference[key]
        if min(seconds, reference_seconds) <= 0:
            continue
        score = reference_seconds / seconds
        by_kind.setdefault(kind, []).append(score)
        matched.add(key)
        if kind in GPU_WEIGHTS:
            details.append({"test": kind, "model": model, "seconds": seconds,
                            "reference_seconds": reference_seconds, "score": score})
    means = {kind: math.exp(math.fsum(map(math.log, values)) / len(values))
             for kind, values in by_kind.items()}
    gpu_cases = {key for key in matched if key[0] in GPU_WEIGHTS}
    expected_gpu = {key for key in reference if key[0] in GPU_WEIGHTS and reference[key] > 0}
    missing = [{"test": kind, "model": model} for kind, model, _ in sorted(expected_gpu - gpu_cases)]
    composite = None
    if GPU_WEIGHTS.keys() <= means.keys():
        composite = math.exp(math.fsum(weight * math.log(means[kind])
                                       for kind, weight in GPU_WEIGHTS.items()))
    return {
        "file": str(path),
        "benchmark_xml_settings": settings,
        "gpu_composite": composite,
        "coverage": "full" if not missing else "partial",
        "matched_gpu_cases": len(gpu_cases),
        "reference_gpu_cases": len(expected_gpu),
        "missing_gpu_cases": missing,
        "by_test": {kind: {"score": means[kind], "cases": len(by_kind[kind])}
                    for kind in sorted(means)},
        "slowest_gpu_cases_by_score": sorted(details, key=lambda row: (row["score"], row["model"]))[:15],
    }, gpu_cases


def compare_results(path: Path, reference_path: Path, previous: Path | None) -> dict:
    reference, _ = read_results(reference_path)
    current, coverage = score_results(path, reference)
    report = {"reference": str(reference_path), "current": current}
    if previous:
        old, old_coverage = score_results(previous, reference)
        settings_keys = ("Graphics", "Resolution", "AASetting")
        current_settings, previous_settings = (r["benchmark_xml_settings"] for r in (current, old))
        same_settings = all(current_settings.get(key) == previous_settings.get(key) for key in settings_keys)
        report.update(previous=old, equal_gpu_cases=coverage == old_coverage,
                      equal_xml_graphics_settings=same_settings, gpu_composite_change_percent=None)
        if coverage == old_coverage and same_settings and current["gpu_composite"] and old["gpu_composite"]:
            report["gpu_composite_change_percent"] = 100 * (current["gpu_composite"] / old["gpu_composite"] - 1)
    return report
