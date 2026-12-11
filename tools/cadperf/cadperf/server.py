"""Local Instruments MCP server for the macOS SOLIDWORKS port."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import platform
import plistlib
import re
import signal
import stat
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from .ab import compare as compare_ab
from .analysis import (
    cpu_counter_summary, cpu_hotspots, graphics_stats, guest_instruction,
    guest_module_at, map_addresses, write_fex_subset,
)
from .fex_stats import read_stats
from .metal import analyze_metal
from .spec import compare_results

RUNS = Path(os.environ.get("SWPERF_RUNS", str(Path.home() / "Library/Caches/solidworks-perf"))).expanduser().resolve()
REFERENCE = os.environ.get("CADPERF_SPEC_REFERENCE")
APP = Path(os.environ.get("SWPERF_APP", "/Applications/SOLIDWORKS 2025.app")).expanduser()
XCTRACE = ("/usr/bin/xcrun", "xctrace")
TEMPLATES = {"time": "Time Profiler", "cpu_counters": "CPU Counters",
             "processor": "Processor Trace", "metal": "Metal System Trace"}
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
PORT_PROCESS = re.compile(
    r"(?i)^\"?(?:(?:[a-z]:[\\/]|/)[^\"\r\n]*?[\\/])?"
    r"(sldworks\.exe|bench\.exe|wineserver(?:64)?)(?=[\"\s]|$)"
)
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
CAPTURE = ToolAnnotations(destructiveHint=False, openWorldHint=False)
Profiler = Literal["time", "cpu_counters", "processor", "metal", "sample"]
View = Literal["toc", "tracks", "calltree", "hotspots", "summary", "list", "disassembly", "tables"]
Seconds = Annotated[int, Field(ge=1, le=30)]
LineCount = Annotated[int, Field(ge=1, le=180)]

mcp = MCPServer(
    name="cadperf", version="0.1.0",
    instructions=(
        "Read-only profiling of SOLIDWORKS and its SPECapc test process on this Mac. "
        "Use sw_perf_targets first and pass its PID. Keep a clean benchmark run for scoring, "
        "and take separate, short traces in the same model/render phase. Use trace_view toc, "
        "then inspect the relevant call tree or Metal detail. Processor Trace requires the "
        "macOS Processor Trace setting. Disassembly from a sampled profile is sampled ARM64 "
        "code, not an instruction-by-instruction recording. Keep model list, graphics preset, "
        "window pixels and repeats fixed for A/B scores."
    ),
)


def command_output(*args: str) -> str:
    result = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=20)
    if result.returncode:
        raise ToolError((result.stderr or result.stdout).strip()[-4000:])
    return result.stdout.strip()


def processes() -> dict[int, dict]:
    output = command_output("/bin/ps", "-axww", "-o", "pid=,ppid=,uid=,lstart=,args=")
    targets = {}
    for line in output.splitlines():
        fields = line.split(None, 8)
        if len(fields) != 9 or int(fields[2]) != os.getuid():
            continue
        pid, ppid = map(int, fields[:2])
        command = fields[8]
        match = PORT_PROCESS.match(command)
        if match:
            targets[pid] = {"pid": pid, "ppid": ppid, "process": match[1].lower(),
                            "started": " ".join(fields[3:8]), "command": command[:500]}
    return targets


def safe_path(root: Path, name: str) -> Path:
    if not SAFE_NAME.fullmatch(name):
        raise ToolError("Invalid run or trace name.")
    path = root / name
    if path.is_symlink():
        raise ToolError(f"Symbolic links are unsupported in the trace store: {path}")
    return path


def trace_path(run: str, trace: str) -> Path:
    if not trace.endswith(".trace"):
        raise ToolError("Trace name must end in .trace.")
    path = safe_path(safe_path(RUNS, run), trace)
    if not path.is_dir():
        raise ToolError(f"Trace bundle unavailable: {path}")
    return path


def preview(path: Path, lines: int, from_end: bool = False) -> str:
    with path.open("rb") as file:
        if from_end:
            file.seek(max(0, path.stat().st_size - 24000))
        data = file.read(24000).decode(errors="replace").splitlines()
    return "\n".join(data[-lines:] if from_end else data[:lines])


async def collect(args: list[str], output: Path, timeout: int) -> int:
    with output.open("wb") as file:
        process = await asyncio.create_subprocess_exec(*args, stdout=file, stderr=asyncio.subprocess.STDOUT)
        try:
            return await asyncio.wait_for(process.wait(), timeout=timeout)
        finally:
            if process.returncode is None:
                try:
                    process.send_signal(signal.SIGINT)
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(process.wait(), timeout=10)
                except TimeoutError:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    await process.wait()


@mcp.tool(annotations=READ_ONLY)
def sw_perf_status() -> dict:
    """Identify the host, installed port, graphics binary, trace templates and artifact root."""
    data = {"machine": platform.machine(), "macos": platform.mac_ver()[0],
            "chip": command_output("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"),
            "app": str(APP), "runs": str(RUNS)}
    info_path = APP / "Contents/Info.plist"
    if info_path.is_file():
        with info_path.open("rb") as file:
            info = plistlib.load(file)
        data["port_version"] = info.get("CFBundleShortVersionString")
        data["build_version"] = info.get("CFBundleVersion")
    core = APP / "Contents/Resources/engine/overlay/aarch64-unix/libcadmetalgl.dylib"
    if core.is_file():
        with core.open("rb") as file:
            data["cadmetalgl_sha256"] = hashlib.file_digest(file, "sha256").hexdigest()
    templates = command_output(*XCTRACE, "list", "templates").splitlines()
    data["templates"] = {key: name for key, name in TEMPLATES.items() if name in templates}
    return data


@mcp.tool(annotations=READ_ONLY)
def sw_perf_targets() -> dict:
    """List current-user SOLIDWORKS, SPECapc and Wine Server PIDs for passive attach."""
    return {"targets": list(processes().values())}


@mcp.tool(annotations=READ_ONLY)
def sw_perf_fex_counters(pid: int) -> dict:
    """Summarize live ARM64EC JIT counters from a listed process with FEX_PROFILESTATS enabled."""
    target = processes().get(pid)
    if target is None or target["process"] not in ("sldworks.exe", "bench.exe"):
        raise ToolError("Select a running SOLIDWORKS or SPECapc PID with sw_perf_targets.")
    try:
        snapshot = read_stats(pid)
    except (OSError, ValueError) as exc:
        raise ToolError(f"FEX statistics are unavailable: {exc}") from exc
    if processes().get(pid) != target:
        raise ToolError("Target changed during selection. Refresh sw_perf_targets.")
    threads = snapshot["threads"]
    names = ("compile_ticks", "compile_count", "disk_hits", "disk_misses", "disk_lookup_ticks")
    totals = {name: sum(slot[name] for slot in threads.values()) for name in names}
    return {"pid": pid, "build": snapshot["build"], "live_threads": len(threads),
            "counters": totals, "time_unit": "host counter ticks summed across live guest threads"}


@mcp.tool(annotations=CAPTURE)
async def sw_perf_capture(pid: int, profile: Profiler = "time", seconds: Seconds = 5,
                          phase: Annotated[str, Field(max_length=180)] = "") -> dict:
    """Capture a bounded CPU, ARM64 Processor Trace, Metal or sample recording from a listed PID."""
    if profile == "processor" and seconds > 5:
        raise ToolError("Use 1–5 seconds for hardware Processor Trace.")
    target = processes().get(pid)
    if target is None:
        raise ToolError(f"PID {pid} is not a running SOLIDWORKS/SPECapc target. Call sw_perf_targets.")
    RUNS.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (RUNS / ".capture.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ToolError("Another capture is already running.") from exc
        if processes().get(pid) != target:
            raise ToolError("Target changed during selection. Refresh sw_perf_targets.")
        now = datetime.now(timezone.utc)
        directory = Path(tempfile.mkdtemp(prefix=now.strftime("%Y%m%dT%H%M%SZ-"), dir=RUNS))
        log = directory / "capture.log"
        if profile == "sample":
            artifact = directory / "sample.txt"
            args = ["/usr/bin/sample", str(pid), str(seconds), "1", "-file", str(artifact)]
        else:
            artifact = directory / "recording.trace"
            args = [*XCTRACE, "record", "--no-prompt", "--template", TEMPLATES[profile],
                    "--time-limit", f"{seconds}s", "--output", str(artifact), "--attach", str(pid)]
        metadata = {"run": directory.name, "profile": profile, "phase": phase, "target": target,
                    "seconds": seconds, "requested_at_utc": now.isoformat(),
                    "artifact": str(artifact), "log": str(log)}
        manifest = directory / "capture.json"
        manifest.write_text(json.dumps(metadata, indent=2))
        try:
            metadata["exit_code"] = await collect(args, log, timeout=seconds + 55)
            if profile == "sample" and metadata["exit_code"] == 0:
                source = Path(f"/private/tmp/perf-{pid}.map")
                try:
                    info = source.lstat()
                    started = datetime.strptime(target["started"], "%a %b %d %H:%M:%S %Y").timestamp()
                    current = processes().get(pid)
                    if (info.st_uid == os.getuid() and stat.S_ISREG(info.st_mode)
                            and info.st_mtime >= started and current in (None, target)):
                        snapshot = directory / "fex.map"
                        if await asyncio.to_thread(write_fex_subset, source, artifact, snapshot):
                            metadata["fex_map"] = str(snapshot)
                except (OSError, ValueError) as error:
                    metadata["fex_map_issue"] = str(error)
        except TimeoutError:
            metadata["error"] = "The collector timed out while recording or saving."
        finally:
            metadata["artifact_exists"] = artifact.exists()
            metadata["log_tail"] = preview(log, 20, from_end=True) if log.is_file() else ""
            metadata["recorded"] = metadata.get("exit_code") == 0 and metadata["artifact_exists"]
            manifest.write_text(json.dumps(metadata, indent=2))
        return metadata


@mcp.tool(annotations=CAPTURE)
async def sw_perf_trace_view(run: str, view: View = "toc", trace: str = "recording.trace",
                             track: str = "", detail: str = "", node: str = "",
                             sort: str = "", lines: LineCount = 60,
                             start_seconds: Annotated[float, Field(ge=0, le=2_147_483_647, allow_inf_nan=False)] | None = None,
                             duration_seconds: Annotated[float, Field(gt=0, le=2_147_483_647, allow_inf_nan=False)] | None = None) -> dict:
    """Inspect an Instruments trace. Start with toc, then use its exact track/detail names.
    For disassembly, use a call tree node ID from the same track and detail.
    For tracks, the track parameter is a dynamic track type such as Process.
    """
    path = trace_path(run, trace)
    if view in ("toc", "tables", "tracks") and (start_seconds is not None or duration_seconds is not None):
        raise ToolError("A time range applies to a trace detail.")
    if view == "toc":
        args = [*XCTRACE, "toc", str(path)]
    elif view == "tables":
        args = [*XCTRACE, "export", str(path), "--toc"]
    elif view == "tracks":
        if not track:
            raise ToolError("Supply the dynamic track type listed by toc.")
        args = [*XCTRACE, "list", "tracks", "--type", track, str(path)]
    else:
        if not track or not detail:
            raise ToolError("Supply both track and detail as shown by toc.")
        detail_option = "--calltree" if view in ("hotspots", "disassembly") else f"--{view}"
        args = [*XCTRACE, "show", str(path), "--track", track, detail_option, detail]
        if view in ("calltree", "hotspots"):
            args.extend(["--include-source-info", "--hide-heaviest-stack"])
        if view == "hotspots":
            args.extend(["--function", "invert-calltree"])
        if view == "disassembly":
            if not re.fullmatch(r"[0-9]+:[0-9]+", node):
                raise ToolError("Supply an Instruments call tree node ID, for example 120:4.")
            args.extend(["--source", node, "--source-mode", "disassembly"])
        if sort:
            args.extend(["--sort", sort])
        if start_seconds is not None:
            args.extend(["--time-start", f"{round(start_seconds * 1_000_000_000)}ns"])
        if duration_seconds is not None:
            nanoseconds = max(1, round(duration_seconds * 1_000_000_000))
            args.extend(["--duration", f"{nanoseconds}ns"])
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix="view-", suffix=".txt", delete=False) as file:
        output = Path(file.name)
    try:
        code = await collect(args, output, timeout=75)
    except TimeoutError as exc:
        raise ToolError(f"Timed out reading trace. Partial output: {output}") from exc
    return {"exit_code": code, "trace": str(path), "full_output": str(output), "text": preview(output, lines)}


@mcp.tool(annotations=CAPTURE)
async def sw_perf_cpu_counters(run: str, trace: str = "recording.trace") -> dict:
    """Summarize an Instruments CPU Counters recording. Display only available metrics
    and filter sentinel values from unavailable counter ratios.
    """
    path = trace_path(run, trace)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix="cpu-counters-",
                                     suffix=".txt", delete=False) as file:
        output = Path(file.name)
    code = await collect([*XCTRACE, "show", str(path), "--track", "CPU Counters",
                          "--summary", "Summary: Metrics"], output, timeout=75)
    if code:
        raise ToolError(preview(output, 12))
    try:
        return {"trace": str(path), "full_output": str(output), **cpu_counter_summary(output)}
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@mcp.tool(annotations=READ_ONLY)
def sw_perf_spec(results: str, previous: str | None = None, reference: str | None = None) -> dict:
    """Score SPECapc 2025 XML and compare matched GPU workloads. Supply local XML paths.
    A partial composite can include fewer models than SPEC's full suite. Check window
    pixels and run settings independently when the XML reports a placeholder resolution.
    """
    try:
        baseline = reference or REFERENCE
        if not baseline:
            raise ValueError("Supply the SPECapc apcbench/baseline.xml path, or set CADPERF_SPEC_REFERENCE.")
        return compare_results(Path(results).expanduser(), Path(baseline).expanduser(),
                               Path(previous).expanduser() if previous else None)
    except (OSError, ValueError, ET.ParseError) as exc:
        raise ToolError(str(exc)) from exc


@mcp.tool(annotations=READ_ONLY)
def sw_perf_cpu_hotspots(sample: str, jit_map: str | None = None,
                         limit: Annotated[int, Field(ge=1, le=30)] = 12) -> dict:
    """Rank leaf samples by layer. Supply an Apple sample report and optional same-process FEX map.
    Reported shares include waits and are not percentages of elapsed frame time.
    """
    try:
        return cpu_hotspots(Path(sample).expanduser(), Path(jit_map).expanduser() if jit_map else None, limit)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@mcp.tool(annotations=READ_ONLY)
def sw_perf_fex(host_pc: str, jit_map: str, guest_image: str | None = None,
                module_ranges: str | None = None, instructions: Annotated[int, Field(ge=1, le=12)] = 4) -> dict:
    """Resolve a host address from the same capture. Supply the original PE for a bounded x86-64
    disassembly at a mapped module RVA. DLL-only and ambiguous maps leave the RVA unresolved.
    """
    try:
        pc = int(host_pc, 16)
        result = map_addresses(Path(jit_map).expanduser(), [pc]).get(pc, {"mapping": "unresolved"})
        if module_ranges and result.get("guest_pc"):
            result.update(guest_module_at(Path(module_ranges).expanduser(), int(result["guest_pc"], 16)))
        if guest_image and result.get("guest_rva"):
            pe = Path(guest_image).expanduser()
            dll = result["guest_module"].replace(chr(92), "/").rsplit("/", 1)[-1]
            if pe.name.casefold() != dll.casefold():
                raise ValueError(f"FEX map names {dll}, received {pe.name}.")
            result["x86"] = guest_instruction(pe, int(result["guest_rva"], 16), instructions)
        return {"host_pc": hex(pc), **result}
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ToolError(str(error)) from error


@mcp.tool(annotations=READ_ONLY)
def sw_perf_graphics(log: str, start_frame: int | None = None, end_frame: int | None = None) -> dict:
    """Rank slow CADMetalGL frames and summarize CPU/GPU time, passes, shader link, copy and waits.
    Use a single-process stats log or supply the frame range for a benchmark phase.
    """
    if start_frame is not None and end_frame is not None and start_frame > end_frame:
        raise ToolError("The start frame must precede the end frame.")
    try:
        return graphics_stats(Path(log).expanduser(), start_frame, end_frame)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error


@mcp.tool(annotations=CAPTURE)
async def sw_perf_metal(run: str, pid: int, trace: str = "recording.trace") -> dict:
    """Rank process-attributed Metal passes and report GPU busy time, queue latency,
    command buffers and encoders. Keep large export tables in the trace directory.
    """
    path = trace_path(run, trace)
    exports = {}
    for key, track, detail in (("activity", "GPU", "GPU Activity"),
                               ("submissions", "Metal Application", "Command Buffer Submissions")):
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f"metal-{key}-",
                                         suffix=".tsv", delete=False) as file:
            output = Path(file.name)
        code = await collect([*XCTRACE, "show", str(path), "--track", track, "--list", detail],
                             output, timeout=75)
        if code:
            raise ToolError(preview(output, 12))
        exports[key] = output
    try:
        summary = analyze_metal(exports["activity"], exports["submissions"], pid)
    except (OSError, ValueError) as error:
        raise ToolError(str(error)) from error
    return {"trace": str(path), **summary, "exports": {kind: str(file) for kind, file in exports.items()}}


@mcp.tool(annotations=READ_ONLY)
def sw_perf_gate(plan: str, outputs: str) -> dict:
    """Check a recorded A/B series for repeated improvement and performance, geometry,
    image and window regressions. Requires three or more complete pairs for acceptance.
    """
    try:
        return compare_ab(Path(plan).expanduser(), Path(outputs).expanduser())
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise ToolError(str(error)) from error


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
