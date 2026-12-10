"""Bounded summaries of FEX, Apple sample and CADMetalGL diagnostics."""

from bisect import bisect_left
from collections import Counter, defaultdict
from pathlib import Path
import math
import re
import statistics
import struct
import subprocess

SAMPLE_ROW = re.compile(r"^([ +:!|]+)(\d+) (.+?)\s+\[0x([0-9a-f]+)\]", re.I)
FEX_ROW = re.compile(r"^(?:0x)?([0-9a-f]+)\s+([0-9a-f]+)\s+(.+)$", re.I)
FEX_DLL = re.compile(r"^(.+)\+0x([0-9a-f]+)\s+\(0x[0-9a-f]+\)$", re.I)
FEX_RIP = re.compile(r"^JIT_0x([0-9a-f]+)_0x[0-9a-f]+$", re.I)
MODULE = re.compile(r"\(in ([^)]+)\)")
CPU_METRIC = re.compile(
    r"^\s*\d+:\d+\s+[├└]─\s+(.*?)\s{2,}([0-9,]+|n/a)\s+([-0-9.,]+%|n/a)\s*$"
)
FRAME = re.compile(r"winemetalgl:stats: frame (\d+) ([\d.]+) ms(.*)")
TRANSIENT = re.compile(r"winemetalgl:transient: frame (\d+) ([\d.]+) KiB(.*)")
INDEX_COPY = re.compile(r"copied (\d+) of \d+ indices \((\d+) KiB in all\)")
FIELDS = {
    "gl_ms": r"\| gl ([\d.]+) ms",
    "present_ms": r"\| present ([\d.]+) ms",
    "drawable_ms": r"\(drawable ([\d.]+) ms\)",
    "draws": r"\| draws (\d+)",
    "passes": r"\| draws \d+ passes (\d+)",
    "pipeline_compile_ms": r"\| pipelines \d+ \(([\d.]+) ms\)",
    "shader_link_ms": r"\| links \d+ \(([\d.]+) ms\)",
    "transient_kib": r"\| transient (\d+) KiB",
    "wait_ms": r"\| waits \d+ \(([\d.]+) ms\)",
    "commits": r"\| commits (\d+)",
    "gpu_span_ms": r"\| gpu ([\d.]+) ms",
    "gpu_busy_ms": r"\| gpu [\d.]+ ms busy ([\d.]+) ms",
    "metal_mib": r"\| metal ([\d.]+) MiB",
    "lock_ms": r"\| lock ([\d.]+) ms",
}
FIELDS = {name: re.compile(pattern) for name, pattern in FIELDS.items()}
WAIT = re.compile(r"mach_msg|__psynch_|__ulock_wait|semaphore_wait|kevent|__workq_kernreturn|__wait4|__select|^read(?: \(|$)", re.I)


def cpu_counter_summary(path: Path) -> dict:
    metrics = {}
    unavailable = []
    with path.open(errors="replace") as stream:
        for line in stream:
            match = CPU_METRIC.match(line)
            if not match:
                continue
            name, total_text, rate_text = match.groups()
            total = int(total_text.replace(",", "")) if total_text != "n/a" else None
            rate = float(rate_text[:-1].replace(",", "")) if rate_text != "n/a" else None
            if rate is not None and not 0 <= rate <= 100:
                rate = None
            if total is None and rate is None:
                unavailable.append(name)
            else:
                metrics[name] = {"total": total, "average_percent": rate}
    if not metrics and not unavailable:
        raise ValueError(f"No CPU Counters metrics in {path}")
    return {"metrics": metrics, "unavailable": unavailable}


def leaf_samples(sample: Path) -> Counter:
    leaves = Counter()
    previous = None
    with sample.open(errors="replace") as stream:
        for line in stream:
            if "Total number in stack" in line or "Sort by top of stack" in line:
                break
            match = SAMPLE_ROW.match(line)
            if match:
                indent, weight, description, pc = match.groups()
                row = len(indent), int(weight), description, int(pc, 16)
                if previous and row[0] <= previous[0]:
                    leaves[(previous[2], previous[3])] += previous[1]
                previous = row
            elif previous:
                leaves[(previous[2], previous[3])] += previous[1]
                previous = None
    if previous:
        leaves[(previous[2], previous[3])] += previous[1]
    if not leaves:
        raise ValueError(f"No macOS sample call graph in {sample}")
    return leaves


def covering_rows(path: Path, addresses: list[int]):
    """Scan once and keep only rows covering sampled addresses."""
    with path.open(errors="replace") as stream:
        for line in stream:
            match = FEX_ROW.match(line)
            if not match:
                continue
            start_hex, size_hex, label = match.groups()
            start = int(start_hex, 16)
            end = start + int(size_hex, 16)
            index = bisect_left(addresses, start)
            if index == len(addresses) or addresses[index] >= end:
                continue
            stop = bisect_left(addresses, end, lo=index)
            yield line, label, addresses[index:stop]


def write_fex_subset(path: Path, sample: Path, output: Path) -> int:
    addresses = sorted({pc for _, pc in leaf_samples(sample)})
    count = 0
    with output.open("w") as file:
        for line, _, _ in covering_rows(path, addresses):
            file.write(line)
            count += 1
    return count


def map_addresses(path: Path, addresses: list[int]) -> dict:
    candidates = defaultdict(set)
    for _, label, covered in covering_rows(path, addresses):
        dll, rip = FEX_DLL.fullmatch(label), FEX_RIP.fullmatch(label)
        if dll:
            name, rva = dll.groups()
            row = (2, name, int(rva, 16), None)
        elif rip:
            row = (2, None, None, int(rip[1], 16))
        else:
            row = (1, label, None, None)
        for pc in covered:
            candidates[pc].add(row)
    mapped = {}
    for address, choices in candidates.items():
        precision = max(row[0] for row in choices)
        best = [row for row in choices if row[0] == precision]
        if len(best) != 1:
            mapped[address] = {"mapping": "ambiguous", "choices": len(best)}
            continue
        _, dll, rva, rip = best[0]
        if dll and rva is None and not dll.replace("\\", "/").lower().endswith((".dll", ".exe")):
            mapped[address] = {"mapping": "fex_named_region", "name": dll}
            continue
        mapped[address] = {"mapping": "guest_location" if precision == 2 else "module_only",
                           "guest_module": dll, "guest_rva": hex(rva) if rva is not None else None,
                           "guest_pc": hex(rip) if rip is not None else None}
    return mapped


def cpu_hotspots(sample: Path, jit_map: Path | None, limit: int) -> dict:
    leaves = leaf_samples(sample)
    samples = sum(leaves.values())
    offsets = map_addresses(jit_map, sorted({pc for _, pc in leaves})) if jit_map else {}
    summary = Counter()
    groups = Counter()
    examples = {}
    for (symbol, pc), count in leaves.items():
        mapping = offsets.get(pc)
        module_match = MODULE.search(symbol)
        module = module_match[1] if module_match else None
        lname = (module or "").lower()
        if mapping and mapping["mapping"] in ("guest_location", "module_only"):
            level = "x86-64 translated by FEX"
            location = (mapping["guest_module"] or "").replace("\\", "/").rsplit("/", 1)[-1]
            name = location + (f"+{mapping['guest_rva']}" if mapping["guest_rva"] else "")
            name = name or mapping["guest_pc"]
        else:
            name = symbol.split("  (in ", 1)[0].strip()
            if "cadmetalgl" in lname:
                level = "CADMetalGL"
            elif "arm64ec" in lname or "fex" in lname or (mapping and mapping["mapping"] == "fex_named_region"):
                level = "FEX / ARM64EC"
            elif any(s in lname for s in ("wine", "ntdll", "win32u", "winemac")):
                level = "Wine"
            elif "metal" in lname or "agx" in lname:
                level = "Metal host"
            else:
                level = "host / unresolved" if module else "unresolved"
        waiting = bool(WAIT.search(name))
        group = (level, waiting)
        key = (level, name, module, waiting)
        groups[group] += count
        summary[key] += count
        if key not in examples or count > examples[key][0]:
            examples[key] = count, pc, mapping
    top = []
    for key, weight in summary.most_common(limit):
        level, name, module, waiting = key
        _, pc, mapping = examples[key]
        top.append({"symbol": name, "layer": level, "host_module": module, "host_pc": hex(pc),
                    "samples": weight, "percent": round(100 * weight / samples, 2),
                    "wait_or_io": waiting, "fex": mapping})
    return {"sample": str(sample), "jit_map": str(jit_map) if jit_map else None,
            "leaf_samples_including_waits": samples, "hotspots": top,
            "layers": [{"layer": level, "wait_or_io": waiting, "samples": value}
                       for (level, waiting), value in groups.most_common()]}


def guest_module_at(module_ranges: Path, address: int) -> dict:
    matches = set()
    with module_ranges.open(errors="replace") as stream:
        for line in stream:
            fields = line.strip().split(maxsplit=3)
            if len(fields) != 4 or fields[0] != "module":
                continue
            start, size, name = int(fields[1], 16), int(fields[2]), fields[3]
            if start <= address < start + size:
                matches.add((name, address - start))
    if len(matches) == 1:
        name, rva = matches.pop()
        return {"guest_module": name, "guest_rva": hex(rva)}
    return {"guest_ranges": "ambiguous" if matches else "unresolved"}


def guest_instruction(image: Path, rva: int, count: int) -> dict:
    """Read an executable PE x86-64 section at a FEX-reported guest RVA."""
    if not 0 <= rva <= 0xFFFF_FFFF:
        raise ValueError("Guest RVA outside PE32+ range.")
    with image.open("rb") as file:
        dos_header = file.read(64)
        if len(dos_header) < 64 or dos_header[:2] != b"MZ":
            raise ValueError("Expected a PE image.")
        file.seek(struct.unpack_from("<I", dos_header, 60)[0])
        coff = file.read(24)
        if len(coff) != 24 or coff[:4] != b"PE\0\0":
            raise ValueError("Invalid PE signature.")
        machine, sections = struct.unpack_from("<HH", coff, 4)
        optional = file.read(struct.unpack_from("<H", coff, 20)[0])
        if machine != 0x8664 or len(optional) < 32 or struct.unpack_from("<H", optional)[0] != 0x20B:
            raise ValueError("Expected a PE32+ x86-64 image. Native ARM64EC code requires ARM64 disassembly.")
        image_base = struct.unpack_from("<Q", optional, 24)[0]
        for _ in range(sections):
            entry = file.read(40)
            if len(entry) != 40:
                raise ValueError("Incomplete PE section table.")
            virtual_size, start, raw_size = struct.unpack_from("<III", entry, 8)
            flags = struct.unpack_from("<I", entry, 36)[0]
            end = start + min(virtual_size or raw_size, raw_size)
            if flags & 0x20000000 and start <= rva < end:
                break
        else:
            raise ValueError("RVA does not point to a file-backed executable PE section.")
    result = subprocess.run(
        ["/usr/bin/xcrun", "llvm-objdump", "-d", "--arch-name=x86-64",
         f"--start-address={image_base + rva:#x}", f"--stop-address={image_base + min(rva + count * 15, end):#x}",
         str(image.resolve())], check=True, capture_output=True, text=True, timeout=30
    )
    lines = [line.strip() for line in result.stdout.splitlines() if re.match(r"\s*[0-9a-f]+:", line, re.I)]
    if not lines or int(lines[0].split(":")[0], 16) != image_base + rva:
        raise ValueError("Objdump did not return an instruction starting at the requested RVA.")
    return {"image": str(image), "guest_rva": hex(rva), "instructions": lines[:count]}


def distribution(values: list[float]) -> dict:
    ordered = sorted(values)
    rank = max(0, math.ceil(len(ordered) * .95) - 1)
    return {"median": statistics.median(ordered), "p95": ordered[rank], "max": ordered[-1]}


def graphics_stats(path: Path, start: int | None, stop: int | None, max_frames: int = 20_000) -> dict:
    samples = defaultdict(list)
    modes = Counter()
    copy_messages = peak_copy_kib = 0
    slowest = []
    count = 0
    with path.open(errors="replace") as stream:
        for line in stream:
            if copy := INDEX_COPY.search(line):
                copy_messages += 1
                peak_copy_kib = max(peak_copy_kib, int(copy[2]))
            frame = FRAME.search(line)
            transient = TRANSIENT.search(line)
            if not (frame or transient):
                continue
            frame_id = int((frame or transient)[1])
            if (start is not None and frame_id < start) or (stop is not None and frame_id > stop):
                continue
            if count >= max_frames:
                break
            if transient:
                samples["transient_detail_kib"].append(float(transient[2]))
                if gs := re.search(r"gs inline draws (\d+)", transient[3]):
                    samples["gs_inline_draws"].append(float(gs[1]))
                continue
            _, total, tail = frame.groups()
            if float(total) <= 0:
                continue
            values = {"frame_ms": float(total)}
            for name, pattern in FIELDS.items():
                if match := pattern.search(tail):
                    values[name] = float(match[1])
            for name, value in values.items():
                samples[name].append(value)
            modes[int(values.get("draws", 0))] += 1
            count += 1
            slowest.append({"frame": frame_id, **values})
    if not count:
        raise ValueError(f"No CADMetalGL frame stats in {path} within the requested range.")
    metrics = {name: distribution(values) for name, values in samples.items() if values}
    return {"log": str(path), "frame_range": [start, stop], "frames": count,
            "limited_to_first_frames": count == max_frames, "metrics": metrics,
            "most_common_draw_counts": modes.most_common(5),
            "slowest_frames": sorted(slowest, key=lambda row: row["frame_ms"], reverse=True)[:8],
            "index_copy_messages_scanned": copy_messages, "max_reported_index_cache_kib": peak_copy_kib}
