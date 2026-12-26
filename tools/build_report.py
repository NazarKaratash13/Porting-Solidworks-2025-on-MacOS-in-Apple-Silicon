#!/usr/bin/env python3
"""Offer to send the log of a failed build.sh to the project's author.

    build_report.py --log build.log --step NAME --mode ask|send --release release.json --version X.Y.Z --commit HASH

The report is a Sentry envelope for the address in release.json (`report_dsn`), the one the launcher uses for its
own reports: anyone can hand reports in there, and nobody can read them with it. It holds the step that failed, the
versions of macOS and the tools, and the end of the log. Names, home folders, addresses and serial numbers are
replaced first. With --mode ask nothing leaves the Mac before the person has seen the text and typed y; without a
terminal nothing is sent.
"""
import argparse
import datetime
import getpass
import hashlib
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

LINES = 150
LIMIT = 60_000


def redact(text, names=()):
    text = re.sub(r"(https?://)[^/\s@]+@", r"\1", text)
    text = re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "<address>", text)
    text = re.sub(r"/(Users|home)/[^/\s\"':]+", r"/\1/…", text)
    text = re.sub(r"/Volumes/[^/\n\"':]+", "/Volumes/…", text)
    for name in sorted({n for n in names if n and len(n) > 2}, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "…", text, flags=re.IGNORECASE)
    text = re.sub(r"(?i)\b(gh[pousr]_|github_pat_|glpat-|sk-)[\w-]+", "<token>", text)
    text = re.sub(r"(?i)((?:token|password|secret|api[_-]?key|authorization)\s*[=:]\s*)\S+", r"\1<removed>", text)
    text = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "<ip>", text)
    # Serial numbers: SOLIDWORKS's groups of four, and hardware serials that name themselves.
    text = re.sub(r"\b[0-9A-Z]{4}(?: [0-9A-Z]{4}){3,}\b", "<serial>", text)
    return re.sub(r"(?i)(serial(?: number)?\s*[=:]\s*)\S+", r"\1<serial>", text)


def address(dsn):
    """(envelope URL, public key) of a Sentry DSN; None if it is not one."""
    parts = urlsplit(dsn)
    project = parts.path.rpartition("/")[2]
    if parts.scheme != "https" or not parts.hostname or not re.fullmatch(r"\w+", parts.username or "") or not project.isdigit():
        return None
    return f"https://{parts.hostname}/api/{project}/envelope/", parts.username


def last_error(log):
    found = [line.strip() for line in log.splitlines()
             if re.search(r"(?i)\berror\b|^FAIL|panicked|Traceback|not found|No such file", line)]
    return found[-1][:160] if found else ""


def envelope(step, log, version, commit, now):
    event_id = hashlib.sha256(f"{now}\0{step}\0{log}".encode()).hexdigest()[:32]
    event = {
        "event_id": event_id, "timestamp": now, "platform": "other", "level": "error", "logger": "build",
        "release": f"solidworks-port@{version}", "environment": "source-build",
        "message": {"formatted": f"build.sh: {step}: {last_error(log)}".rstrip(": ")},
        # One issue per failing step, so that the same fault on many Macs stays one.
        "fingerprint": ["build", re.sub(r"\(.*\)", "", step).strip()],
        "tags": {"kind": "build", "step": step, "commit": commit},
        "contexts": {"os": {"type": "os", "name": "macOS", "version": platform.mac_ver()[0]},
                     "device": {"type": "device", "arch": platform.machine()}},
        "sdk": {"name": "port-build", "version": version, "settings": {"infer_ip": "never"}},
    }
    data, attached = json.dumps(event).encode(), log.encode()
    header = {"type": "attachment", "length": len(attached), "filename": "build.log", "content_type": "text/plain"}
    return b"\n".join([json.dumps({"event_id": event_id}).encode(),
                       json.dumps({"type": "event", "content_type": "application/json", "length": len(data)}).encode(), data,
                       json.dumps(header).encode(), attached, b""])


def send(url, key, body):
    with tempfile.NamedTemporaryFile(suffix=".envelope") as file:
        file.write(body)
        file.flush()
        # curl, because a python.org Python has no root certificates until its owner installs them.
        return subprocess.run(
            ["curl", "--silent", "--show-error", "--fail", "--max-time", "30", "--proto", "=https",
             "--header", "Content-Type: application/x-sentry-envelope",
             "--header", f"X-Sentry-Auth: Sentry sentry_version=7, sentry_client=port-build/1, sentry_key={key}",
             "--data-binary", f"@{file.name}", "--output", "/dev/null", url]).returncode == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--step", required=True)
    parser.add_argument("--mode", choices=("ask", "send"), default="ask")
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--commit", default="unknown")
    args = parser.parse_args()
    target = address(json.loads(args.release.read_text()).get("report_dsn", ""))
    if not target:
        return 0
    if args.mode == "ask" and not sys.stdin.isatty():
        print("To send this log to the project's author, run ./build.sh --report send")
        return 0
    try:
        import os
        import pwd
        full_name = pwd.getpwuid(os.getuid()).pw_gecos
    except (ImportError, KeyError):
        full_name = ""
    names = [getpass.getuser(), full_name, *full_name.split(), platform.node(), platform.node().partition(".")[0]]
    # The versions stand at the top of the log, the failure at its end.
    lines = redact(args.log.read_text(errors="replace"), names).splitlines()
    log = "\n".join(lines if len(lines) <= LINES + 12 else [*lines[:12], "…", *lines[-LINES:]])[-LIMIT:]
    if args.mode == "ask":
        print(f"\nSend this to the project's author, so that the fault can be fixed? It is the end of the log "
              f"({len(log.splitlines())} lines),\nwith names, addresses and serial numbers removed, and the versions of macOS and the tools.")
        while True:
            answer = input("Send the report? y = yes, s = show it first, Enter = no: ").strip().lower()
            if answer != "s":
                break
            print(f"\n{log}\n")
        if answer not in ("y", "yes"):
            print("Nothing was sent.")
            return 0
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    if send(*target, envelope(args.step, log, args.version, args.commit, now)):
        print("The report was sent. Thank you.")
        return 0
    print("The report could not be sent.")
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        print("\nNothing was sent.")
