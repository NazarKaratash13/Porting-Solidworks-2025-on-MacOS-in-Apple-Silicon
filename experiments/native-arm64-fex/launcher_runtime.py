"""Private state shared by the ARM64/FEX engine and the Mac launcher."""
from contextlib import contextmanager
from datetime import datetime, time as midnight, timedelta
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess as sp
import tempfile
from threading import Event, Thread
import time

SESSION_FILE = ".swv3-fex-session.json"
ENGLISH_MENUS = "Use English language"
DESKTOP_KEY = r"HKCU\Control Panel\Desktop"
UI_LANGUAGES = "PreferredUILanguages"


def write_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(value, file)
            file.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


class LaunchSteps:
    """The steps of a start as JSON lines, for the Mac launcher (launcher2/core/port-core/src/launchlog.rs).

    Only what has really happened is written. Without a file, or when it cannot be written, nothing is: a
    start never fails because of it."""

    def __init__(self, path):
        self.path = Path(path) if path else None
        self.write("session", "started", mode="w")

    def write(self, step, state, mode="a"):
        if self.path is None:
            return
        try:
            with self.path.open(mode) as file:
                file.write(json.dumps({"ts": time.time(), "step": step, "state": state}) + "\n")
        except OSError as error:
            print(f"Could not record the steps of the start: {type(error).__name__}", flush=True)
            self.path = None

    def follow(self, lines):
        """What the CADNativeUI bridge says of SOLIDWORKS (report() in cadnativeui_bridge.c), until it ends."""
        ready = False
        for line in lines:
            if line.strip() == "attached":
                self.write("start", "ok")
                self.write("finish_start", "running")
            elif line.strip() == "ready" and not ready:
                ready = True
                self.write("finish_start", "ok")
                self.write("ready", "ok")
        if not ready:
            self.write("ready", "skipped")  # nobody watches any more: the launcher goes by the window


@contextmanager
def publish_session(prefix, lock_path, cad, bridge_dir):
    path = prefix / SESSION_FILE
    write_json(path, {
        "owner": os.getpid(),
        "pid": cad.pid,
        "started": time.time(),
        "bridge": bridge_dir.name,
        "lock": str(lock_path),
    })
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def session_bridge(prefix, lock_path, bridge_name, program):
    """Only address the bridge created by the current holder of this prefix's launch lock."""
    try:
        session = json.loads((prefix / SESSION_FILE).read_text())
        owner, pid = session["owner"], session["pid"]
        directory = session["bridge"]
        if (session["lock"] != str(lock_path) or type(owner) is not int or type(pid) is not int
                or min(owner, pid) <= 1 or not re.fullmatch(r"CADNativeUI-[a-zA-Z0-9_]+", directory)):
            return None
        with os.fdopen(os.open(lock_path, os.O_RDONLY | os.O_NOFOLLOW)) as lock_file:
            try:
                fcntl.flock(lock_file, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                pass
            else:
                return None
        identity = sp.run(["/bin/ps", "-p", str(pid), "-o", "ppid=", "-o", "comm="],
                          capture_output=True, text=True, timeout=2).stdout.strip().split(maxsplit=1)
        # Darwin ps escapes literal backslashes in a guest's process name.
        if len(identity) != 2 or identity[0] != str(owner) or identity[1].replace(
                "\\\\", "\\").casefold() != program.casefold():
            return None
        return prefix / "drive_c" / directory / bridge_name
    except (OSError, ValueError, KeyError, TypeError, sp.SubprocessError):
        return None


@contextmanager
def temporary_registry_value(reg, key, name, kind, value):
    original = reg.entry(key, name, missing=True)
    desired = (kind, value)
    if original == desired:
        yield
        return
    reg.run("add", key, "/v", name, "/t", kind, "/d", value, "/f")
    try:
        if reg.entry(key, name) != desired:
            raise RuntimeError(f"Could not apply temporary SOLIDWORKS registry value: {key} / {name}")
        yield
    finally:
        # Keep a change the user made in SOLIDWORKS during the session.
        if reg.entry(key, name, missing=True) == desired:
            if original is None:
                reg.run("delete", key, "/v", name, "/f", missing=True)
            else:
                reg.run("add", key, "/v", name, "/t", original[0], "/d", original[1], "/f")


def apply_locale(env, locale):
    # Wine derives its default UI language from LC_MESSAGES. Match the default locale for
    # guest components that consult the system locale or launch localized child processes.
    env.update(LANG=f"{locale}.UTF-8", LC_ALL=f"{locale}.UTF-8")


def daily_usage(end, seconds):
    """Split elapsed awake time across local calendar days, including DST changes."""
    cursor = end - seconds
    while cursor < end:
        day = datetime.fromtimestamp(cursor).date()
        boundary = datetime.combine(day + timedelta(days=1), midnight()).timestamp()
        finish = min(end, boundary)
        yield day.isoformat(), finish - cursor
        cursor = finish


def save_usage(path, end, seconds):
    if seconds <= 0:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            days = json.loads(path.read_text())
        except FileNotFoundError:
            days = {}
        for day, duration in daily_usage(end, seconds):
            days[day] = days.get(day, 0) + duration
        write_json(path, days)


@contextmanager
def record_usage(file):
    if file is None:
        yield
        return
    path = Path(file)
    stopped = Event()

    def uptime():
        if hasattr(time, "CLOCK_UPTIME_RAW"):
            return time.clock_gettime(time.CLOCK_UPTIME_RAW)
        return time.monotonic()

    previous = uptime()

    def checkpoint():
        nonlocal previous
        now = uptime()
        try:
            save_usage(path, time.time(), now - previous)
        except (OSError, ValueError, TypeError) as error:
            print(f"Could not save local SOLIDWORKS time: {type(error).__name__}", flush=True)
        else:
            previous = now

    def periodically():
        while not stopped.wait(30):
            checkpoint()

    worker = Thread(target=periodically, daemon=True)
    worker.start()
    try:
        yield
    finally:
        stopped.set()
        worker.join()
        checkpoint()
