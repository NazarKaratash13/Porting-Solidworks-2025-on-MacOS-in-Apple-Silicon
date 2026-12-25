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
"$ROOT/build/Port Launcher Preview.app/Contents/MacOS/PortLauncher" --snapshot "$OUT"
