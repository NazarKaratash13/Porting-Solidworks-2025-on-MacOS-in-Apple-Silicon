"""Read bounded Wine transcripts. Never copy log messages, paths or window titles to a report."""
from collections import Counter, OrderedDict
import hashlib
import re

MAX_BYTES = 64 << 20
MAX_LINE = 64 << 10
HEADER = re.compile(r"^(?:\d+\.\d+:)?(?:(?P<pid>[0-9a-f]{4,8}):)?(?P<tid>[0-9a-f]{4,8}):(?P<body>.*)", re.I)
RELAY = re.compile(r"(Call|Ret)\s+(gdi32|user32)\.(BitBlt|GetWindowDC|GetDC|ReleaseDC|CreateDIBSection|SelectObject)"
                   r"\(([a-fA-F0-9x, ]*)\)(?: retval=([a-fA-F0-9x]+))? ret=([a-fA-F0-9]+)")
DIB = re.compile(r"cad-dib-invalid width=(-?\d{1,11}) height=(-?\d{1,11}) planes=(\d+) bpp=(\d+) compression=(\d+)")
BLEND = re.compile(r"NtGdiAlphaBlend src 0x([a-f0-9]+) log=-?\d+,-?\d+ (\d+)x(\d+) ")
CHANNEL = re.compile(r"err:([a-z0-9_]{1,28}):", re.I)
DLL = re.compile(r"import_dll Library ([\w.+-]{1,80}\.dll) .*not found", re.I)
RULES = {
    "expired_popup": r"warn:menu:sw_expired_menu CADNativeUI skipped expired popup",
    "unhandled": r"unhandled (?:exception|page fault)|wine: assertion failed|segmentation fault",
    "execute_fault": r"Unhandled page fault on execute access",
    "listview_groups": r"err:listview:.*unknown msg (?:109d|10af)\b",
    "nurbs": r"err:glu:.*Nurbs renderer is not supported",
    "dns": r"err:winediag:getaddrinfo Failed to resolve your host name",
    "recent_docs": r"err:shell:SHAddToRecentDocs",
    "loader_wait": r"wait.*loader_section|loader_section.*wait",
    "timeout": r"timeout.*(?:blocked|waiting)|wait timed out|closed its window but did not quit",
    "com_apartment": r"wrong apartment|apartment not initialised|mismatched CoUninitialize",
    "com_marshal": r"err:(?:ole|rpc):(?:marshal_object|CoReleaseMarshalData)",
    "html": r"could not find wine gecko|failed to load gecko|err:mshtml:",
    "font": r"err:(?:font|freetype):|failed to (?:load|create) font",
    "odbc": r"load_odbc failed",
    "metal_fallback": r"failed to set Metal cache path",
    "flush_mismatch": r"flush_verify=1 .*flush_mismatch_pixels=[1-9]",
    "xml": r"xsltParseStylesheetProcess .*not a stylesheet",
    "graphics": r"err:(?:wgl|opengl|d3d|vulkan|macdrv):",
    "activation": r"err:combase:RoGetActivationFactory",
    "profiler": r"loading profiler failed",
}
PATTERNS = [(name, re.compile(pattern, re.I)) for name, pattern in RULES.items()]


def scan(path, *, pid=None, budget=MAX_BYTES):
    counts, channels, missing = Counter(), Counter(), Counter()
    samples, pending, sequences, desktop = {}, OrderedDict(), {}, {}
    digest = hashlib.sha256()
    used = lines = dropped = 0

    def add(key, **detail):
        counts[key] += 1
        if len(samples.setdefault(key, [])) < 3:
            samples[key].append({"line": lines, **detail})

    def relay(body, thread):
        # No cross-thread pairing, no inference across unmatched returns or long gaps.
        if thread not in pending:
            if len(pending) >= 512:
                old, _ = pending.popitem(last=False)
                sequences.pop(old, None)
                desktop.pop(old, None)
                add("tracking_limit")
            pending[thread] = []
        stack = pending[thread]
        seq = sequences.get(thread)
        if seq and lines - seq["line"] > 20:
            sequences.pop(thread)
            seq = None
        if "cad-dib-invalid" in body and (match := DIB.search(body)):
            values = dict(zip(("width", "height", "planes", "bpp", "compression"), map(int, match.groups())))
            add("invalid_bitmap", **values)
            if stack and stack[-1]["api"] == "CreateDIBSection":
                stack[-1]["dimensions"] = values
        if seq and (blend := BLEND.search(body)):
            dc, w, h = (int(blend[1], 16), int(blend[2]), int(blend[3]))
            if dc == seq.get("selected") and (not w or not h):
                add("empty_blend_after_dib", dib_line=seq["line"], width=w, height=h)
                sequences.pop(thread)
        match = RELAY.fullmatch(body.strip())
        if not match:
            return
        verb, _, api, args, value, caller = match.groups()
        if verb == "Call":
            try:
                parts = args.split(",")
                if len(parts) > 10 or not all(0 < len(x) <= 18 for x in parts):
                    return
                args = [int(x, 16) for x in parts]
            except ValueError:
                return
            if len(stack) >= 32:
                stack.clear()
                add("tracking_limit")
            stack.append({"api": api, "args": args, "caller": caller, "line": lines})
            return
        if not stack or value is None:
            return
        call = stack.pop()
        if (call["api"], call["caller"]) != (api, caller) or len(value) > 18:
            stack.clear()
            return
        try:
            result = int(value, 16)
        except ValueError:
            return
        a = call["args"]
        if api in ("GetWindowDC", "GetDC") and a and result:
            if not a[0]:
                desktop[thread] = (result, lines)
            elif desktop.get(thread, (None,))[0] == result:
                desktop.pop(thread)
        elif api == "ReleaseDC" and len(a) == 2 and desktop.get(thread, (None,))[0] == a[1]:
            desktop.pop(thread)
        elif api == "BitBlt" and not result and len(a) == 9:
            source, first = desktop.get(thread, (None, 0))
            known = source == a[5] and lines - first <= 32
            add("desktop_blt_failed" if known else "blt_failed", call=call["line"],
                width=a[3] & 0xffffffff, height=a[4] & 0xffffffff)
        elif api == "CreateDIBSection":
            sequences.pop(thread, None)
            if not result:
                add("dib_failed", call=call["line"], **call.get("dimensions", {}))
                sequences[thread] = {"line": lines}
        elif api == "SelectObject" and seq and len(a) == 2 and not a[1] and not result:
            seq["selected"] = a[0]

    if not path.is_file():
        raise ValueError("Expected a regular log file")
    with path.open("rb") as stream:
        while used < budget:
            raw = stream.readline(min(MAX_LINE + 1, budget - used))
            if not raw:
                break
            lines += 1
            used += len(raw)
            digest.update(raw)
            if len(raw) > MAX_LINE or (used == budget and not raw.endswith(b"\n")):
                dropped += 1
                pending.clear()
                sequences.clear()
                desktop.clear()
                while not raw.endswith(b"\n") and used < budget:
                    raw = stream.readline(min(MAX_LINE, budget - used))
                    if not raw:
                        break
                    digest.update(raw)
                    used += len(raw)
                continue
            line = raw.decode("utf-8", "replace").rstrip()
            header = HEADER.match(line)
            if header and header["pid"] and pid is not None and int(header["pid"], 16) != pid:
                continue
            body = header["body"] if header else line
            if header and header["pid"] and ("cad-dib-invalid" in body or "NtGdiAlphaBlend" in body
                                             or body.startswith(("Call ", "Ret "))):
                relay(body, (header["pid"], header["tid"]))
            if body.startswith(("Call ", "Ret ", "trace:")):
                continue
            if channel := CHANNEL.match(body):
                name = channel[1].lower()
                channels[name if len(channels) < 64 or name in channels else "other"] += 1
            if dll := DLL.search(body):
                name = dll[1].lower()
                missing[name if len(missing) < 40 or name in missing else "other"] += 1
                add("missing_dll")
            for key, pattern in PATTERNS:
                if pattern.search(body):
                    add(key)
        truncated = bool(stream.read(1))
    return {"lines": lines, "bytes": used, "read_sha256": digest.hexdigest(), "truncated": truncated,
            "oversize": dropped, "channels": channels, "missing": missing, "signals": counts, "examples": samples}
