#!/bin/bash
# Double-click to inspect the installed port without launching Windows programs.
set -eu
umask 077
cd "$(dirname "$0")"
for interpreter in python3 /usr/local/bin/python3 /opt/homebrew/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3; do
    if "$interpreter" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
        mkdir -p work/wine-doctor
        report="work/wine-doctor/$(date -u +%Y%m%dT%H%M%SZ)-$$"
        status=0
        "$interpreter" -B -m tools.compat_lab doctor --local --out "$report" || status=$?
        if [ -f "$report/index.html" ]; then
            /usr/bin/open "$report/index.html"
        fi
        exit "$status"
    fi
done
echo "Для Wine Doctor нужен Python 3.11 или новее." >&2
exit 2
