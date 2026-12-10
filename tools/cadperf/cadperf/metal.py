"""Summarize process-attributed intervals and submissions from Instruments."""

from collections import Counter, defaultdict
from pathlib import Path
import re

from .analysis import distribution

DURATION = re.compile(r"^([0-9.,]+)\s+(ns|[µμu]s|ms|s)$")
TIMESTAMP = re.compile(r"^(\d+):(\d+)\.(\d{3})\.(\d{3})$")
BUFFER = re.compile(r"^Command Buffer \d+:")
PID = re.compile(r"\((\d+)\)\)*\s*(?:0x[0-9a-f]+)?$", re.I)


def milliseconds(text: str) -> float | None:
    match = DURATION.fullmatch(text)
    if not match:
        return None
    scale = {"ns": .000001, "µs": .001, "μs": .001, "us": .001, "ms": 1, "s": 1000}
    return float(match[1].replace(",", "")) * scale[match[2]]


def timestamp(text: str) -> float | None:
    match = TIMESTAMP.fullmatch(text)
    if not match:
        return None
    minute, second, milli, micro = map(int, match.groups())
    return 60_000 * minute + 1000 * second + milli + micro / 1000


def merged_duration(intervals: list[tuple[float, float]]) -> float:
    end = last = busy = 0.0
    for start, finish in sorted(intervals):
        if start > end:
            busy += end - last
            last = start
        end = max(end, finish)
    return busy + end - last


def read_rows(path: Path):
    with path.open(errors="replace") as stream:
        for line in stream:
            yield [field.strip() for field in line.rstrip("\n").split("\t")]


def analyze_metal(activity: Path, submissions: Path, pid: int) -> dict:
    by_channel = defaultdict(list)
    by_frame = defaultdict(list)
    latencies = []
    expensive = Counter()
    longest = {}
    unmatched = 0
    for row in read_rows(activity):
        if len(row) < 7 or row[3] != "Active":
            continue
        owner = PID.search(row[6])
        if not owner or int(owner[1]) != pid:
            unmatched += 1
            continue
        start, duration = timestamp(row[1]), milliseconds(row[2])
        if start is None or duration is None:
            continue
        interval = (start, start + duration)
        by_channel[row[0]].append(interval)
        if re.fullmatch(r"Frame \d+", row[5]):
            by_frame[row[5]].append(interval)
        latency = milliseconds(row[4])
        if latency is not None:
            latencies.append(latency)
        label = BUFFER.sub("", row[6][:owner.start()]).rsplit("(", 1)[0].strip()
        key = (row[0], label or "(unlabelled)")
        expensive[key] += duration
        longest[key] = max(longest.get(key, 0), duration)
    if not by_channel:
        raise ValueError(f"No GPU intervals attributed to PID {pid}.")
    counts = Counter()
    encoders = Counter()
    for row in read_rows(submissions):
        if len(row) < 6:
            continue
        owner = PID.search(row[5])
        if owner and int(owner[1]) == pid and row[1].isdecimal() and row[2].isdecimal():
            counts[row[1]] += 1
            encoders[row[1]] += int(row[2])
    interior = sorted(by_frame, key=lambda frame: int(frame.removeprefix("Frame ")))[1:-1]
    command_frames = sorted(counts, key=int)[1:-1]
    return {
        "pid": pid, "unattributed_or_other_process_rows": unmatched,
        "channel_active_ms": {channel: merged_duration(values) for channel, values in by_channel.items()},
        "gpu_active_ms_merged": merged_duration([interval for values in by_channel.values() for interval in values]),
        "frames_with_gpu_intervals": len(by_frame),
        "gpu_active_ms_per_interior_frame": distribution([merged_duration(by_frame[frame]) for frame in interior])
        if interior else None,
        "cpu_to_gpu_latency_ms": distribution(latencies) if latencies else None,
        "command_buffers": sum(counts.values()),
        "command_buffers_per_interior_frame": distribution([counts[frame] for frame in command_frames])
        if command_frames else None,
        "encoders_per_interior_frame": distribution([encoders[frame] for frame in command_frames])
        if command_frames else None,
        "most_expensive_encoders": [{"channel": key[0], "label": key[1],
                                    "active_sum_ms": value, "max_interval_ms": longest[key]}
                                   for key, value in expensive.most_common(12)],
    }
