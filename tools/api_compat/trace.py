"""Read bounded Wine logs and typed observations without inserting guest hooks."""
from collections import Counter, defaultdict
from functools import lru_cache
import json
from pathlib import Path
import re

from . import image, store

PREFIX = re.compile(r"^(?:(?P<tick>\d+\.\d+):)?(?:(?P<pid>[\da-fA-F]{4,8}):)?(?P<tid>[\da-fA-F]{4,8}):"
                    r"(?:(?:trace|warn|fixme|err):(?P<channel>[\w-]+):(?P<function>[\w-]+)\s+)?")
RELAY = re.compile(r"^(Call|Ret)\s+([\w-]+)(?:\.dll)?\.([\w@?$#-]+)\((.*)\)"
                   r"(?:\s+retval=([\da-fA-F]+))?\s+ret=([\da-fA-F]+)")
LOAD = re.compile(r'\b(Loaded|Unloaded)(?: module)? L"([^"]+)"'
                  r'(?: at ([0-9a-fA-F]+))?\s*:?\s*(native|builtin)?')
HEX = re.compile(r"^(?:0x)?[0-9A-Fa-f]+$")
SIGNATURES = {
    ("user32.dll", "GetWindowRect"): ("HWND", "RECT*"),
    ("user32.dll", "GetDpiForWindow"): ("HWND",),
    ("user32.dll", "SetWindowPos"): ("HWND", "HWND", "int32", "int32", "int32", "int32", "UINT"),
    ("user32.dll", "GetDC"): ("HWND",),
    ("user32.dll", "GetWindowDC"): ("HWND",),
    ("user32.dll", "ReleaseDC"): ("HWND", "HDC"),
    ("user32.dll", "BeginPaint"): ("HWND", "PAINTSTRUCT*"),
    ("user32.dll", "EndPaint"): ("HWND", "PAINTSTRUCT*"),
    ("gdi32.dll", "CreateCompatibleDC"): ("HDC",),
    ("gdi32.dll", "CreateCompatibleBitmap"): ("HDC", "int32", "int32"),
    ("gdi32.dll", "CreateDIBSection"): ("HDC", "BITMAPINFO*", "UINT", "void**", "HANDLE", "DWORD"),
    ("gdi32.dll", "DeleteObject"): ("HGDIOBJ",),
    ("gdi32.dll", "BitBlt"): ("HDC", "int32", "int32", "int32", "int32", "HDC", "int32", "int32", "DWORD"),
    ("gdi32.dll", "ExcludeClipRect"): ("HDC", "int32", "int32", "int32", "int32"),
    ("dwmapi.dll", "DwmRegisterThumbnail"): ("HWND", "HWND", "HTHUMBNAIL*"),
    ("user32.dll", "SetGestureConfig"): ("HWND", "DWORD", "UINT", "GESTURECONFIG*", "UINT"),
    ("user32.dll", "GetGestureConfig"): ("HWND", "DWORD", "DWORD", "UINT*", "GESTURECONFIG*", "UINT"),
    ("kernel32.dll", "GetProcAddress"): ("HMODULE", "LPCSTR_or_ordinal"),
    ("ntdll.dll", "LdrGetProcedureAddress"): ("HMODULE", "ANSI_STRING*", "ULONG", "void**"),
    ("opengl32.dll", "wglGetProcAddress"): ("LPCSTR",),
}
WINDOW_HWND = re.compile(r"\bhwnd[ =:]+(?:0x)?([0-9a-fA-F]+)\b", re.I)
RESOLUTION = {"GetProcAddress", "LdrGetProcedureAddress", "LdrGetProcedureAddressForCaller", "wglGetProcAddress"}


def api(reference):
    a, b = reference.split("!", 1)
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", a) or not re.fullmatch(r"[\w@?$#-]+", b):
        raise ValueError(f"Expected DLL!Function: {reference}")
    return image.dll(a), b


def raw_arguments(library, symbol, raw):
    types = SIGNATURES.get((library, symbol), ())
    items = re.sub(r' "(?:\\.|[^"\\])*"', " <redacted>", raw).split(",") if raw else []
    result = []
    for index, value in enumerate(items[:32]):
        kind = types[index] if index < len(types) else "unknown"
        value = value.strip()
        number = int(value, 16) if len(value) <= 18 and HEX.fullmatch(value) else None
        if number is not None and kind == "int32":
            number = (number & 0x7fffffff) - (number & 0x80000000)
        elif number is not None and kind in {"DWORD", "UINT"}:
            number &= 0xffffffff
        if kind == "LPCSTR_or_ordinal" and number is not None and 0 < number <= 0xffff:
            kind = "ordinal"
        result.append({"index": index, "type": kind, "value": number, "redacted": number is None})
    return result


@lru_cache(maxsize=256)
def size_of_image(path):
    try:
        with image.open_pe(Path(path)) as obj:
            return obj.OPTIONAL_HEADER.SizeOfImage
    except Exception:
        return None


def ingest(db, path, label, references=(), thread=None, max_bytes=96*1024**2, max_events=50000, origin="unknown"):
    wanted = {api(ref) for ref in references}
    if not wanted:
        raise ValueError("Provide at least one API filter")
    if path.stat().st_size > max_bytes:
        raise ValueError("Trace exceeds the input budget; narrow Wine RelayInclude and retry")
    options = {"apis": sorted(wanted), "thread": thread, "max_events": max_events, "origin": origin}
    fingerprint = image.digest(path)
    old = db.execute("SELECT id FROM trace_run WHERE label=? AND input_sha256=? AND options=?",
                     (label, fingerprint, store.dumps(options))).fetchone()
    if old:
        raise ValueError("This exact trace and provider label already exist")
    run = db.execute("INSERT INTO trace_run(label,input_sha256,options) VALUES (?,?,?)",
                     (label, fingerprint, store.dumps(options))).lastrowid
    stack, modules = defaultdict(list), defaultdict(dict)
    counts, records = Counter(), []
    candidate_paths = defaultdict(set)
    wanted_dlls = {ref[0] for ref in wanted} | {"comctl32.dll","user32.dll","win32u.dll","gdi32.dll",
                                                "uxtheme.dll","dwmapi.dll","opengl32.dll","glu32.dll"}
    for row in db.execute("SELECT path,name FROM image WHERE error IS NULL"):
        candidate_paths[row["name"]].add(row["path"])

    def location(pid, address):
        candidates = [{"module": name, "guest_path": guest, "rva": address-base}
                      for base, (name, guest, length) in modules[pid].items()
                      if length and base <= address < base + length]
        return candidates[0] if len(candidates) == 1 else None

    def append(line, tick, tid, kind, dll, symbol, detail):
        if len(records) >= max_events:
            raise ValueError("Trace event budget exhausted; narrow the filters")
        records.append((run, line, tick, tid, kind, dll, symbol, store.dumps(detail)))
        counts[kind] += 1

    with path.open(encoding="utf-8", errors="replace") as stream:
        for i, line in enumerate(stream, 1):
            if len(line) > 65536:
                counts["overlong"] += 1
                continue
            if line.startswith("QA_JSON "):
                data = json.loads(line[8:])
                kind = data.get("kind")
                if kind not in {"window", "resolution", "contract"}:
                    raise ValueError(f"Unknown typed event on line {i}")
                dll, symbol = (api(data["api"]) if "api" in data else (None, None))
                tid = f"{data['tid']:04x}" if "tid" in data else None
                if (kind == "window" or (dll, symbol) in wanted) and (thread is None or tid == thread):
                    append(i, None, tid, kind, dll, symbol, data)
                continue
            m = PREFIX.match(line)
            if not m:
                continue
            pid, tid, tick = (m[k] for k in ("pid", "tid", "tick"))
            msg = line[m.end():].strip()
            load = LOAD.search(msg)
            if load:
                action, guest, base, mode = load.groups()
                base = int(base, 16) if base else None
                lib = image.dll(guest)
                candidates = [p for p in candidate_paths[lib] if Path(p).is_file()]
                normalized = guest.replace("\\", "/").casefold()
                winsxs_matches = [p for p in candidates if "/winsxs/" in p.casefold()
                                   and "/"+Path(p).parent.name.casefold()+"/" in normalized]
                sizes = {size_of_image(p) for p in (winsxs_matches or candidates)} - {None}
                size = next(iter(sizes)) if len(sizes) == 1 else None
                if action == "Loaded":
                    if pid is not None and base is not None:
                        modules[pid][base] = (lib, guest, size)
                elif base is not None:
                    modules[pid].pop(base, None)
                elif pid is not None:
                    for address, (_, candidate, _) in list(modules[pid].items()):
                        if candidate == guest:
                            modules[pid].pop(address)
                if lib in wanted_dlls or lib.endswith(".exe"):
                    append(i, tick, tid, action.casefold(), lib, None,
                           {"path": guest, "base": base, "mode": mode, "pid": pid, "image_size": size})
                continue
            call = RELAY.match(msg)
            if not call or (thread and tid != thread):
                channel = m["channel"]
                hwnd = WINDOW_HWND.search(msg)
                if hwnd and channel in {"macdrv", "win", "msg"} and (not thread or tid == thread):
                    append(i, tick, tid, "window-layer", None, m["function"],
                           {"hwnd": int(hwnd[1], 16), "pid": pid, "layer": channel, "function": m["function"]})
                continue
            side, module, symbol, args, result, address = call.groups()
            library = image.dll(module)
            if (library, symbol) not in wanted:
                continue
            addr = int(address, 16)
            frames = stack[(pid, tid)]
            if side == "Call":
                payload = {"arguments": raw_arguments(library, symbol, args), "return_ip": addr,
                           "caller": location(pid, addr) if pid is not None else None,
                           "pid": pid, "parent_relay_line": frames[-1][3] if frames else None,
                           "dynamic_resolution_api": symbol in RESOLUTION}
                frames.append((library, symbol, addr, i, tick))
                append(i, tick, tid, "call", library, symbol, payload)
            else:
                matched = frames.pop() if frames and frames[-1][:3] == (library, symbol, addr) else None
                duration = (round(float(tick) - float(matched[4]), 6)
                            if tick and matched and matched[4] and float(tick) >= float(matched[4]) else None)
                append(i, tick, tid, "return", library, symbol, {"pid": pid, "return_ip": addr,
                       "call_line": matched[3] if matched else None, "retval": int(result, 16) if result else None,
                       "elapsed_seconds": duration})
    db.executemany("INSERT INTO event(run_id,line,tick,thread,kind,dll,symbol,detail) VALUES (?,?,?,?,?,?,?,?)", records)
    return {"run": run, "label": label, "events": dict(counts),
            "unpaired_entries": sum(map(len, stack.values())),
            "limitations": ["Unobserved calls are unknown. Relay cannot supply general output pointers or LastError.",
                            "Caller RVA needs PID, a loaded module interval and an unambiguous PE image size."]}


def plan(references):
    wanted = sorted({api(item) for item in references})
    return {"apis": [f"{dll}!{func}" for dll, func in wanted],
            "wine_debug": "-all,+timestamp,+pid,+tid,+relay,+loaddll",
            "registry_key": r"HKCU\Software\Wine\Debug",
            "RelayInclude": ";".join(f"{dll.removesuffix('.dll')}.{fn}" for dll, fn in wanted),
            "notes": "Apply only to a disposable prefix before Wine starts. Some ARM64X exports do not enter relay."}


def events(db, run, kinds=None, hwnd=None, limit=200):
    where = ["run_id=?"]
    args = [run]
    if kinds:
        where.append("kind IN (" + ",".join("?" * len(kinds)) + ")")
        args.extend(kinds)
    if hwnd is not None:
        where.append("json_extract(detail,'$.hwnd')=?")
        args.append(hwnd)
    data = store.rows(db, "SELECT line,tick,thread,kind,dll,symbol,detail FROM event WHERE "
                      + " AND ".join(where) + " ORDER BY line LIMIT ?", [*args, limit])
    return [{**row, "detail": json.loads(row["detail"])} for row in data]
