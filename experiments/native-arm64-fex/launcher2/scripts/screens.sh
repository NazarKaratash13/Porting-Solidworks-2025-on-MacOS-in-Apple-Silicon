#!/bin/bash
# Pictures of the launcher's screens with made-up programs, documents and hours, for a machine without
# SOLIDWORKS (CI). Writes into ~/Library/Application Support/SOLIDWORKS ARM64, so it refuses a Mac that has one.
#
#   scripts/screens.sh DIR [SCREENS] [LANGUAGES]     names from SnapshotRunner.shots, separated by commas
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$1"
engine="$HOME/Library/Application Support/SOLIDWORKS ARM64"
[[ ! -e "$engine" ]] || { echo "This Mac has a SOLIDWORKS of its own: $engine" >&2; exit 1; }
work="$(mktemp -d)"
trap 'rm -rf "$work" "$engine"' EXIT
python3 - "$engine" "$work" <<'PY'
import json, sys, time
from datetime import date, timedelta
from pathlib import Path
engine, work = map(Path, sys.argv[1:])
prefix, documents = work / "prefix", work / "Valve"
for folder in (engine, prefix, documents):
    folder.mkdir(parents=True)
names = ["Valve drive.SLDASM", "Housing.SLDPRT", "Shaft.SLDPRT", "Bracket.SLDDRW"]
for name in names:
    (documents / name).write_bytes(b"")
now = time.time() - 978307200
(engine / "config.json").write_text(json.dumps({"prefix": str(prefix), "runtime_app": "", "year": 2025, "version": "33.5"}))
(engine / "recents.json").write_text(json.dumps(
    {"opened": {str(documents / name): now - i * 4000 for i, name in enumerate(names)}, "hidden": {}}))
hours = [1, 2, 3, 1.5, 0, 2.2, 2.9]
(engine / "usage.json").write_text(json.dumps(
    {str(date.today() - timedelta(days=6 - i)): h * 3600 for i, h in enumerate(hours) if h}))
PY
export PORT_LAUNCHER_HOME="$work/launcher"
[[ -z "${2:-}" ]] || export PORT_SNAPSHOT_ONLY="$2"
[[ -z "${3:-}" ]] || export PORT_SNAPSHOT_LANGS="$3"
touch "$work/started"
code=0
CFLOG_FORCE_STDERR=1 "$ROOT/build/Port Launcher Preview.app/Contents/MacOS/PortLauncher" --snapshot "$OUT" || code=$?
[[ $code -ne 0 ]] || exit 0
echo "The launcher died. Pictures made before that:" $(ls "$OUT" 2>/dev/null) >&2
# macOS writes its crash report a little later; without it the log would only say that the app died.
reports="$HOME/Library/Logs/DiagnosticReports"
for _ in $(seq 30); do
    report="$(find "$reports" -name 'PortLauncher*.ips' -newer "$work/started" 2>/dev/null | head -1 || true)"
    [[ -z "$report" ]] || break
    sleep 1
done
[[ -n "$report" ]] || { echo "The launcher ended with code $code, and macOS wrote no crash report" >&2; exit "$code"; }
python3 - "$report" >&2 <<'PY'
import json, sys
from pathlib import Path
report = json.loads(Path(sys.argv[1]).read_text().split("\n", 1)[1])
print("Crash:", json.dumps({key: report.get(key) for key in ("exception", "termination", "asi")}))
images = report["usedImages"]
def show(title, frames):
    print(title)
    for frame in frames[:40]:
        print("  ", images[frame["imageIndex"]].get("name"), frame.get("symbol", hex(frame["imageOffset"])),
              frame.get("sourceFile", ""), frame.get("sourceLine", ""))
if report.get("lastExceptionBacktrace"):
    show("Exception raised at", report["lastExceptionBacktrace"])
thread = report["threads"][report["faultingThread"]]
show(f"Crashed thread {thread.get('queue') or thread.get('name') or ''}", thread["frames"])
PY
exit "$code"
