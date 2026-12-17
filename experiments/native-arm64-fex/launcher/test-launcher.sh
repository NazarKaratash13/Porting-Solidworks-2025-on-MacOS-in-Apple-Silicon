#!/bin/bash
set -euo pipefail

launcher=$(cd "$(dirname "$0")" && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
(
    cd "$launcher/.."
    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_*.py'
)
sources="$launcher/Sources"
xcrun --sdk macosx swiftc -swift-version 5 -target arm64-apple-macos14.0 \
    "$launcher/Tests/LauncherTests.swift" \
    "$sources/"{Ansys,CADSession,Engine,PanelStrings,Programs,RecentFiles,Reports,SetupRuntime,Strings,SupportStrings,Updates,WorkspaceStrings}.swift -o "$tmp/launcher-tests"
"$tmp/launcher-tests"
