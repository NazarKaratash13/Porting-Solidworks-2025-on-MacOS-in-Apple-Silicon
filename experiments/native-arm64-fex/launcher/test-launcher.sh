#!/bin/bash
set -euo pipefail

launcher=$(cd "$(dirname "$0")" && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
(
    cd "$launcher/.."
    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p 'test_*.py'
)
# The install wizard's helper: its own tests (a fake kit through all five steps), then a build the
# Swift tests below drive through SetupTool.
crate="$launcher/../sw-setup"
cargo test --locked --manifest-path "$crate/Cargo.toml"
cargo build --locked --manifest-path "$crate/Cargo.toml" --target-dir "$tmp/sw-setup"
export SOLIDWORKS_SW_SETUP="$tmp/sw-setup/debug/sw-setup"
sources="$launcher/Sources"
xcrun --sdk macosx swiftc -swift-version 5 -target arm64-apple-macos14.0 \
    "$launcher/Tests/LauncherTests.swift" \
    "$sources/"{Ansys,CADSession,Engine,PanelStrings,Programs,RecentFiles,Reports,SetupRuntime,SetupTool,Strings,SupportStrings,Updates,WorkspaceStrings}.swift -o "$tmp/launcher-tests"
"$tmp/launcher-tests"
