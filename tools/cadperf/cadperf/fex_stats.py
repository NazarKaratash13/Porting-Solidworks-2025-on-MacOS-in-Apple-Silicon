"""Read MetalSharp FEX v2 statistics without attaching a debugger."""

import ctypes
import mmap
import os
import struct

HEADER = struct.Struct("<BBH48sIII")
THREAD = struct.Struct("<II13Q")
MAX_BYTES = 1024**2


def decode_stats(data: bytes) -> dict:
    if not HEADER.size <= len(data) <= MAX_BYTES:
        raise ValueError("Invalid FEX statistics size.")
    version, app, stride, release, offset, size, _ = HEADER.unpack_from(data)
    if (version, app, stride) != (2, 2, THREAD.size) or not HEADER.size <= size <= len(data):
        raise ValueError("Unsupported FEX ARM64EC statistics layout.")
    threads = {}
    seen = set()
    while offset:
        if (offset in seen or offset < HEADER.size or offset + stride > size
                or (offset - HEADER.size) % stride):
            raise ValueError("Invalid FEX thread list.")
        seen.add(offset)
        next_offset, tid, *values = THREAD.unpack_from(data, offset)
        if tid:
            threads[tid] = {"compile_ticks": values[0], "compile_count": values[8],
                            "disk_hits": values[9], "disk_misses": values[10],
                            "disk_lookup_ticks": values[11]}
        offset = next_offset
    return {"build": release.rstrip(b"\0").decode("ascii", "replace"), "threads": threads}


def read_stats(pid: int) -> dict:
    if pid <= 0:
        raise ValueError("Expected a positive host PID.")
    darwin = ctypes.CDLL(None, use_errno=True)
    fd = darwin.shm_open(f"fex-{pid}-stats".encode(), os.O_RDONLY, 0)
    if fd < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    try:
        size = os.fstat(fd).st_size
        if size < HEADER.size:
            raise ValueError("Invalid FEX shared-memory size.")
        # Darwin may reserve all backing storage up front. The header advertises
        # the logical extent and decode_stats validates it against this aperture.
        with mmap.mmap(fd, min(size, MAX_BYTES), access=mmap.ACCESS_READ) as shared:
            return decode_stats(shared[:])
    finally:
        os.close(fd)


def delta(before: dict, after: dict) -> dict:
    if before["build"] != after["build"]:
        raise ValueError("FEX build changed between snapshots.")
    first, last = before["threads"], after["threads"]
    counters = ("compile_ticks", "compile_count", "disk_hits", "disk_misses", "disk_lookup_ticks")
    changes = {counter: 0 for counter in counters}
    retired = set(first) - set(last)
    for tid, current in last.items():
        previous = first.get(tid, {})
        differences = {key: current[key] - previous.get(key, 0) for key in counters}
        if min(differences.values()) < 0:
            retired.add(tid)
            continue
        for key in counters:
            changes[key] += differences[key]
    return changes | {"retired_or_reset_threads": len(retired), "build": after["build"]}
