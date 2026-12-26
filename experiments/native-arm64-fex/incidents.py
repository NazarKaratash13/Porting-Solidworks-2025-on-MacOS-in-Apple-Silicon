"""What went wrong in a SOLIDWORKS session, written down so that it can be repaired.

A session that ends with a crash, an error or a hang, or that showed a display defect, leaves one folder in
"incidents" beside the session logs:

    20261223-010112-crash/incident.json   what happened (`Recorder.incident`)
    20261223-010112-crash/sample.txt      where SOLIDWORKS stood while it hung (macOS `sample`)

incident-recorder/sw_watch.c is the half inside Wine. This half puts it into place for the session, samples a hang
from outside, and adds what only the Mac side knows: versions, settings, the names of exported functions, the last
commands of SOLIDWORKS's journal and the end of the session log.

Nothing is sent from here. The launcher shows an incident and sends it when the user agrees; port-core's redact.rs
then goes over the texts once more. Even so an incident holds no window texts, no quoted strings of the journal
(document and feature names) and no folder of a module, only its file name.
"""
from bisect import bisect_right
import ctypes
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path, PureWindowsPath
import platform
import plistlib
import re
import shutil
import struct
import subprocess as sp
import tempfile
from threading import Event, Thread
import time

from launcher_runtime import write_json

SCHEMA = 1
KEPT = 30            # incident folders
KEPT_DISPLAY = 10    # and of display defects, which a session can have without the user noticing
AEDEBUG = r"Software\Microsoft\Windows NT\CurrentVersion\AeDebug"
WINE_DEBUGGER = "winedbg --auto %ld %ld"
WATCHER = "SwWatch.exe"
JOURNAL_LINES, LOG_LINES = 40, 150
BUSY_SECONDS = 300   # one thread at full load for this long, with no end before the session's, is a hang too
BUSY_GAP = 10        # it may pause for this long
FAR = 0x10000        # an exported function further away than this says nothing about an address
CODES = {
    0xC0000005: "ACCESS_VIOLATION", 0xC0000006: "IN_PAGE_ERROR", 0xC000001D: "ILLEGAL_INSTRUCTION",
    0xC0000025: "NONCONTINUABLE_EXCEPTION", 0xC0000094: "INT_DIVIDE_BY_ZERO", 0xC0000096: "PRIVILEGED_INSTRUCTION",
    0xC00000FD: "STACK_OVERFLOW", 0xC0000374: "HEAP_CORRUPTION", 0xC0000409: "STACK_BUFFER_OVERRUN",
    0xC0000417: "INVALID_CRUNTIME_PARAMETER", 0x80000003: "BREAKPOINT", 0x80000100: "WINE_UNIMPLEMENTED_FUNCTION",
    0xE06D7363: "CPP_EXCEPTION", 0xE0434352: "CLR_EXCEPTION",
}
ACCESS = {0: "reading", 1: "writing", 8: "executing"}
# Modules that carry an exception or start a thread: the cause is in the frames around them.
CARRIERS = {"ntdll.dll", "kernel32.dll", "kernelbase.dll", "ucrtbase.dll", "msvcrt.dll", "vcruntime140.dll",
            "vcruntime140_1.dll", "msvcp140.dll"}


# ---- Files of Windows

def exported_functions(path):
    """[(rva, name)] of a 64-bit DLL, sorted; empty for a file that is not one."""
    try:
        data = path.read_bytes()
        pe, = struct.unpack_from("<I", data, 0x3C)
        if data[:2] != b"MZ" or data[pe:pe + 4] != b"PE\0\0":
            return []
        count, optional_size = struct.unpack_from("<H12xH", data, pe + 6)
        optional = pe + 24
        if struct.unpack_from("<H", data, optional)[0] != 0x20B:
            return []
        directory, _ = struct.unpack_from("<II", data, optional + 112)
        sections = [struct.unpack_from("<IIII", data, optional + optional_size + 40 * i + 8) for i in range(count)]

        def offset(rva):
            for size, start, raw_size, raw in sections:
                if start <= rva < start + max(size, raw_size):
                    return raw + rva - start
            raise ValueError(rva)

        if not directory:
            return []
        functions, names, function_rvas, name_rvas, ordinals = struct.unpack_from("<IIIII", data, offset(directory) + 20)
        rvas = struct.unpack_from(f"<{functions}I", data, offset(function_rvas))
        texts = struct.unpack_from(f"<{names}I", data, offset(name_rvas))
        indexes = struct.unpack_from(f"<{names}H", data, offset(ordinals))
        found = []
        for text, index in zip(texts, indexes):
            start = offset(text)
            found.append((rvas[index], data[start:data.index(b"\0", start)].decode("ascii", "replace")))
        return sorted(found)
    except (OSError, ValueError, IndexError, struct.error):
        return []


def readable(name):
    """`Class::Method` of a Visual C++ name; any other name as it is."""
    match = re.match(r"\?(\w+)@((?:\w+@)*)@", name)
    return "::".join([*reversed(match[2].split("@")[:-1]), match[1]]) if match else name


class Symbols:
    """The nearest exported function before an address, read from the files of the modules."""

    def __init__(self, prefix, modules):
        self.prefix, self.tables = prefix, {}
        self.paths = {PureWindowsPath(m["path"]).name.lower(): m["path"] for m in modules}

    def file(self, guest):
        path = PureWindowsPath(guest)
        return self.prefix / "drive_c" / Path(*path.parts[1:]) if path.drive.lower() == "c:" else None

    def name(self, module, rva):
        key = module.lower()
        if key not in self.tables:
            path = self.file(self.paths.get(key, ""))
            self.tables[key] = exported_functions(path) if path else []
        table = self.tables[key]
        at = bisect_right(table, (rva, "\x7f")) - 1
        if at < 0 or rva - table[at][0] > FAR:
            return None
        return f"{readable(table[at][1])}+{rva - table[at][0]:#x}"


def read_minidump(path):
    """The exception and modules of a dump SOLIDWORKS's own crash handler wrote, like a crash-PID.json."""
    data = path.read_bytes()
    signature, _, count, directory = struct.unpack_from("<4I", data)
    if signature != 0x504D444D:
        raise ValueError("not a minidump")
    streams = {}
    for i in range(count):
        kind, size, at = struct.unpack_from("<3I", data, directory + 12 * i)
        streams[kind] = at
    if 6 not in streams:
        raise ValueError("a minidump without an exception")
    thread, _, code, _, _, address, parameters, _ = struct.unpack_from("<IIIIQQII", data, streams[6])
    values = struct.unpack_from(f"<{min(parameters, 15)}Q", data, streams[6] + 40)
    modules = []
    if 4 in streams:
        for i in range(struct.unpack_from("<I", data, streams[4])[0]):
            base, size, _, stamp, name = struct.unpack_from("<QIIII", data, streams[4] + 4 + 108 * i)
            length, = struct.unpack_from("<I", data, name)
            modules.append({"path": data[name + 4:name + 4 + length].decode("utf-16-le", "replace"),
                            "base": hex(base), "size": size, "stamp": stamp})
    frame = {"address": hex(address)}
    for module in modules:
        if 0 <= address - int(module["base"], 16) < module["size"]:
            frame |= {"module": PureWindowsPath(module["path"]).name, "rva": hex(address - int(module["base"], 16))}
    return {"thread": thread, "code": f"0x{code:08x}", "address": hex(address), "parameters": [hex(v) for v in values],
            "threads": [{"id": thread, "crashed": True, "frames": [frame]}], "modules": modules}


# ---- What the Mac side adds

def mac_facts():
    def value(name):
        result = sp.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True)
        return result.stdout.strip()

    try:
        return {"macos": platform.mac_ver()[0], "mac": value("hw.model"), "chip": value("machdep.cpu.brand_string"),
                "memory_gb": int(value("hw.memsize") or 0) >> 30}
    except (OSError, ValueError):
        return {}


def port_version(engine):
    """Of the launcher this engine is in; "dev" in a checkout."""
    try:
        return plistlib.loads((engine.parent.parent / "Info.plist").read_bytes())["CFBundleShortVersionString"]
    except (OSError, KeyError, ValueError, plistlib.InvalidFileException):
        return "dev"


def own_log():
    """The file the launcher gave this process as its output."""
    try:
        path = Path(os.fsdecode(fcntl.fcntl(1, fcntl.F_GETPATH, bytes(1024)).rstrip(b"\0")))
        return path if path.is_file() else None
    except (AttributeError, OSError):
        return None


def tail(path, lines, limit=256 * 1024):
    if path is None:
        return []
    with path.open("rb") as file:
        file.seek(max(0, path.stat().st_size - limit))
        return file.read().decode("utf-8", "replace").splitlines()[-lines:]


def last_commands(prefix, since):
    """The end of SOLIDWORKS's journal of this session: the calls behind the last commands, without their texts."""
    found = [p for p in (prefix / "drive_c/users").glob("*/AppData/Roaming/SOLIDWORKS/*/swxJRNL.swj")
             if p.stat().st_mtime >= since]
    if not found:
        return []
    data = max(found, key=lambda p: p.stat().st_mtime).read_bytes()[-128 * 1024:]
    text = data.replace(b"\0", b"").decode("latin-1")
    lines = []
    for line in text.splitlines():
        # Unquoted text could be the rest of a string that runs over lines, or a comment.
        if line.count('"') % 2 or line.lstrip().startswith("'"):
            continue
        line = re.sub(r'"[^"]*"', '""', line).strip()
        if line.isascii() and re.match(r"[\w.]+ *(=|\()|(Set|Call) ", line):
            lines.append(line[:200])
    return lines[-JOURNAL_LINES:]


def debugger_of(prefix):
    """The AeDebug debugger the prefix has, from its registry file (Wine is not running)."""
    key = "[" + AEDEBUG.replace("\\", "\\\\") + "]"
    try:
        with (prefix / "system.reg").open(encoding="utf-8", errors="replace") as file:
            inside = False
            for line in file:
                if line.startswith("["):
                    inside = line.lower().startswith(key.lower())
                elif inside and line.startswith('"Debugger"="'):
                    value = re.sub(r"\\(.)", r"\1", line.rstrip()[len('"Debugger"="'):-1])
                    # One of an interrupted session names a folder that is gone.
                    return WINE_DEBUGGER if WATCHER in value else value
    except OSError:
        pass
    return WINE_DEBUGGER


def debugger_lines(command):
    escaped = command.replace("\\", "\\\\").replace('"', '\\"')
    return [f"[HKEY_LOCAL_MACHINE\\{AEDEBUG}]", f'"Debugger"="{escaped}"', '"Auto"="1"', ""]


# ---- Threads of the running program

class ThreadInfo(ctypes.Structure):
    """proc_threadinfo of <sys/proc_info.h>"""
    _fields_ = [("user_time", ctypes.c_uint64), ("system_time", ctypes.c_uint64), ("cpu_usage", ctypes.c_int32),
                ("policy", ctypes.c_int32), ("run_state", ctypes.c_int32), ("flags", ctypes.c_int32),
                ("sleep_time", ctypes.c_int32), ("current_priority", ctypes.c_int32), ("priority", ctypes.c_int32),
                ("maximum_priority", ctypes.c_int32), ("name", ctypes.c_char * 64)]


def busy_threads(pid):
    """{thread: name} of the threads of a process that use (nearly) a whole core; None once it has gone."""
    if platform.system() != "Darwin":
        return {}
    PROC_PIDTHREADINFO, PROC_PIDLISTTHREADS, FULL_LOAD = 5, 6, 1000
    info = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_pidinfo
    info.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
    threads = (ctypes.c_uint64 * 2048)()
    size = info(pid, PROC_PIDLISTTHREADS, 0, threads, ctypes.sizeof(threads))
    if size <= 0:
        return None
    found = {}
    for thread in threads[:size // 8]:
        one = ThreadInfo()
        if info(pid, PROC_PIDTHREADINFO, thread, ctypes.byref(one), ctypes.sizeof(one)) == ctypes.sizeof(one) \
                and one.cpu_usage >= FULL_LOAD * 8 // 10:
            found[thread] = one.name.decode("utf-8", "replace")
    return found


class Load:
    """For how long each thread has been busy without a pause."""

    def __init__(self):
        self.threads = {}  # thread: [name, first seen busy, last seen busy]

    def look(self, busy, now):
        """`busy` is what busy_threads found. After the end of the program the last state stays."""
        if busy is None:
            return
        for thread, name in busy.items():
            self.threads.setdefault(thread, [name, now, now])[2] = now
        self.threads = {t: s for t, s in self.threads.items() if t in busy or now - s[2] <= BUSY_GAP}

    def stuck(self):
        """(thread, name, seconds) of the one that has been busy for longest, when that is too long."""
        thread, (name, first, last) = max(self.threads.items(), key=lambda i: i[1][2] - i[1][1], default=(None, ("", 0, 0)))
        return (thread, name, round(last - first)) if thread is not None and last - first >= BUSY_SECONDS else None


# ---- An incident

def exception_text(crash):
    code = int(crash["code"], 16)
    text = CODES.get(code, crash["code"])
    values = [int(v, 16) for v in crash.get("parameters", [])]
    if code in (0xC0000005, 0xC0000006) and len(values) >= 2:
        text += f" {ACCESS.get(values[0], 'using')} {values[1]:#x}"
    return text


def telling(frames, count=3):
    """The frames that tell one defect from another: in modules, without the ones that only carry it."""
    known = [f for f in frames if "module" in f]
    return ([f for f in known if f["module"].lower() not in CARRIERS] or known)[:count]


class Recorder:
    """Watches one session. As a context manager it is entered before SOLIDWORKS starts and left when Wine has
    ended; `watch` starts the guest half and `result` is what the session ended with."""

    def __init__(self, prefix, watcher, folder, reg, program, settings=(), engine=None, say=print):
        self.prefix, self.watcher, self.folder, self.reg = prefix, watcher, Path(folder), reg
        self.program, self.settings, self.say = program, list(settings), say
        self.engine = engine or Path(__file__).resolve().parent
        self.result = None
        self.sample = None
        self.load = Load()
        self.stopped = Event()
        self.follower = None

    def __enter__(self):
        self.started = time.time()
        self.temporary = tempfile.TemporaryDirectory(prefix="SWV3Watch-", dir=self.prefix / "drive_c",
                                                     ignore_cleanup_errors=True)
        self.guest = Path(self.temporary.name)
        shutil.copyfile(self.watcher, self.guest / WATCHER)
        self.guest_watcher = fr"C:\{self.guest.name}\{WATCHER}"
        self.original = debugger_of(self.prefix)
        self.reg.import_lines(debugger_lines(f'"{self.guest_watcher}" --crash %ld %ld'), self.prefix / "drive_c")
        return self

    def __exit__(self, kind, error, trace):
        self.stopped.set()
        if self.follower:
            self.follower.join(timeout=30)
        try:
            self.write()
        except (OSError, ValueError, KeyError, struct.error) as problem:
            self.say(f"The incident could not be written down: {type(problem).__name__}: {problem}")
        try:
            self.reg.import_lines(debugger_lines(self.original), self.prefix / "drive_c")
        finally:
            self.temporary.cleanup()

    def watch(self, wine, env, pid):
        """The guest half beside SOLIDWORKS, whose macOS process is `pid`."""
        env = {k: v for k, v in env.items() if not k.startswith("COR_")}
        helper = sp.Popen([wine, self.guest_watcher, "--watch", self.program], env=env, cwd=self.guest,
                          stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        self.follower = Thread(target=self.follow, args=(pid,), daemon=True)
        self.follower.start()
        return helper

    def events(self):
        found = []
        try:
            lines = (self.guest / "events.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return found
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue  # the line being written
            if isinstance(event, dict):
                found.append(event)
        return found

    def follow(self, pid):
        """Sample SOLIDWORKS from outside each time it stops answering, or one of its threads works on and on while
        the window still answers (a document that never finishes loading); the last hang is kept."""
        hangs, sampled = 0, None
        while not self.stopped.wait(2):
            seen = sum(event.get("event") == "hang" for event in self.events())
            self.load.look(busy_threads(pid), time.monotonic())
            stuck = self.load.stuck()
            if seen > hangs or (stuck and stuck[0] != sampled):
                hangs, sampled = seen, stuck[0] if stuck else sampled
                output = self.guest / "sample.txt"
                try:
                    sp.run(["/usr/bin/sample", str(pid), "2", "-mayDie", "-file", str(output)],
                           stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=60)
                except (OSError, sp.SubprocessError):
                    continue
                if output.is_file():
                    self.sample = output

    def crashes(self):
        """What the guest half recorded, SOLIDWORKS first; else the dump SOLIDWORKS's own handler wrote."""
        found = []
        for path in sorted(self.guest.glob("crash-*.json")):
            try:
                found.append(json.loads(path.read_text(encoding="utf-8")))
            except ValueError as error:
                self.say(f"{path.name} is damaged: {error}")
        own = [c for c in found if PureWindowsPath(c["program"]).name.lower() == self.program.lower()]
        if not own:
            for path in (self.prefix / "drive_c/users").glob("*/AppData/**/*.dmp"):
                if path.stat().st_mtime < self.started or path.stat().st_size > 256 << 20:
                    continue
                try:
                    own.append(read_minidump(path) | {"program": self.program, "source": "dump of SOLIDWORKS"})
                    break
                except (ValueError, struct.error):
                    continue
        return own[:1], [c for c in found if c not in own]

    def write(self):
        events = self.events()
        own, others = self.crashes()
        phases = [e["event"] for e in events if e.get("event") in ("seen", "closed")]
        common = {"phase": {"seen": "running", "closed": "closing"}.get(phases[-1] if phases else "", "starting"),
                  # SOLIDWORKS cuts off controls on purpose too (24 with a second document, 2026-12-26): until
                  # the two can be told apart, "clipped" stays in the events and makes no incident.
                  "display": [e for e in events if e.get("event") == "display" and e.get("kind") != "clipped"][:50],
                  "hangs": [e["seconds"] for e in events if e.get("event") == "responding"]}
        hanging = [e["event"] for e in events if e.get("event") in ("hang", "responding")][-1:] == ["hang"]
        if own:
            self.save("crash", common, own[0])
        elif hanging:
            self.save("hang", common)
        elif stuck := self.load.stuck():
            self.save("hang", common | {"busy": {"thread": stuck[1], "seconds": stuck[2]}})
        elif self.result:
            self.save("exit", common)
        elif common["display"]:
            self.save("display", common)
        for crash in others[:3]:
            self.save("helper-crash", {"phase": common["phase"]}, crash)

    def save(self, kind, common, crash=None):
        now = datetime.now(timezone.utc)
        incident = {"schema": SCHEMA, "kind": kind, "time": now.isoformat(timespec="seconds"),
                    "program": PureWindowsPath(crash["program"]).name if crash else self.program,
                    "port": port_version(self.engine), **mac_facts(), "settings": self.settings,
                    "seconds": round(time.time() - self.started), "exit_status": self.result, **common}
        if crash:
            symbols = Symbols(self.prefix, crash["modules"])
            for thread in crash["threads"]:
                for frame in thread.get("frames", []) if thread.get("crashed") else []:
                    if "module" in frame:
                        frame["function"] = symbols.name(frame["module"], int(frame["rva"], 16))
            thread = next((t for t in crash["threads"] if t.get("crashed")), {})
            incident |= {"frames": thread.get("frames", []), "registers": thread.get("registers", {}),
                         "threads": [t for t in crash["threads"] if not t.get("crashed")], "source": crash.get("source", "recorder"),
                         "modules": [{"name": PureWindowsPath(m["path"]).name, "base": m["base"], "size": m["size"],
                                      "stamp": m["stamp"]} for m in crash["modules"]]}
            if "code" in crash:
                incident["exception"] = {"code": crash["code"], "text": exception_text(crash),
                                         "address": crash["address"], "parameters": crash["parameters"]}
        if kind != "helper-crash":
            incident["journal"] = last_commands(self.prefix, self.started)
        incident["log"] = tail(own_log(), LOG_LINES)
        incident["title"], incident["fingerprint"] = self.headline(incident)
        name = f"{now.astimezone():%Y%m%d-%H%M%S}-{kind}"
        self.folder.mkdir(parents=True, exist_ok=True)
        # The launcher takes a folder for an incident when it has its name.
        draft = Path(tempfile.mkdtemp(prefix=".new-", dir=self.folder))
        write_json(draft / "incident.json", incident)
        if kind == "hang" and self.sample:
            shutil.copyfile(self.sample, draft / "sample.txt")
        target = self.folder / name
        number = 2
        while target.exists():
            target, number = self.folder / f"{name}-{number}", number + 1
        draft.rename(target)
        self.say(f"Incident: {incident['title']} ({target.name})")
        kept = [p for p in self.folder.iterdir() if p.is_dir() and re.match(r"\d{8}-\d{6}-", p.name)]
        for group, number in ((lambda p: "-display" in p.name, KEPT_DISPLAY), (lambda p: "-display" not in p.name, KEPT)):
            for old in sorted(filter(group, kept), key=lambda p: p.name)[:-number]:
                shutil.rmtree(old, ignore_errors=True)

    @staticmethod
    def headline(incident):
        """A title for people, and what makes two incidents the same defect."""
        kind, program = incident["kind"], incident["program"]
        if "frames" in incident:
            frames = telling(incident["frames"])
            what = incident.get("exception", {}).get("text", "crash")
            where = f" in {frames[0]['function'] or frames[0]['module'] + '+' + frames[0]['rva']}" if frames else ""
            code = incident.get("exception", {}).get("code", "")
            return (f"{program}: {what}{where}, {incident['phase']}",
                    [kind, program, code, *(f"{f['module'].lower()}+{f['rva']}" for f in frames)])
        if kind == "display":
            kinds = sorted({f"{d['kind']} {d['class']}" for d in incident["display"]})
            return f"{program}: display, {', '.join(kinds[:3])}", [kind, *kinds]
        if kind == "hang":
            commands = [re.split(r"[=(]", line.split("= ")[-1])[0].strip() for line in incident["journal"][-1:]]
            if busy := incident.get("busy"):
                name = busy["thread"] or "unnamed thread"
                return (f"{program}: worked for {busy['seconds'] // 60} min without an end ({name}), {incident['phase']}",
                        [kind, "busy", name, *commands])
            return f"{program}: stopped answering, {incident['phase']}", [kind, incident["phase"], *commands]
        return (f"{program}: ended with status {incident['exit_status']}, {incident['phase']}",
                [kind, incident["phase"], str(incident["exit_status"])])
