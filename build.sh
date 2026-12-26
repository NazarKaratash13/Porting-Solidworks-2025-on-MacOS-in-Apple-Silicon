#!/bin/bash
# Builds "SOLIDWORKS 2025.app" on an Apple Silicon Mac, with one command and its checks:
#
#   ./build.sh                  check the Mac, run the tests, build and verify the app
#   ./build.sh --install        the same, then put the app into Applications
#   ./build.sh --yes            install missing Homebrew tools without asking
#   ./build.sh --skip-tests     build and verify only
#   ./build.sh --report MODE    after a failure: ask (default), send or never
#
# The launcher, its Rust core and helpers, the Finder extensions and the Windows bridges are compiled here.
# The graphics driver and the rebuilt Wine modules come from the published release that
# experiments/native-arm64-fex/launcher/engine-inputs.json pins by SHA-256; their sources are the patches in this
# repository. The app holds no SOLIDWORKS files.
#
# Everything is written to build/port. Works with the bash 3.2 of macOS.
set -uo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
launcher="$root/experiments/native-arm64-fex/launcher"
work="$root/build/port"
log="$work/build.log"
app="$work/SOLIDWORKS 2025.app"
assume_yes=0 tests=1 install=0 report=ask step=start python=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --yes) assume_yes=1 ;;
        --skip-tests) tests=0 ;;
        --install) install=1 ;;
        --report)
            report="${2:-}"; shift
            case "$report" in ask|send|never) ;; *) echo "--report takes ask, send or never" >&2; exit 2 ;; esac ;;
        -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option $1 (see ./build.sh --help)" >&2; exit 2 ;;
    esac
    shift
done

say() { printf '%s\n' "$*"; }
# What the user has to put right on this Mac: no report, it is not a fault of the project.
stop() { printf '\n✗ %s\n' "$*" >&2; exit 1; }
confirm() {
    [[ "$assume_yes" -eq 1 ]] && return 0
    [[ -t 0 ]] || return 1
    local answer
    read -r -p "$1 [y/N] " answer
    [[ "$answer" == [yY]* ]]
}

failed() {
    printf '\n✗ Failed: %s\n\n' "$step" >&2
    tail -n 25 "$log" >&2
    printf '\nThe whole log: %s\n' "$log" >&2
    if [[ -n "$python" && "$report" != never ]]; then
        "$python" -I -B "$root/tools/build_report.py" --log "$log" --step "$step" --mode "$report" \
            --release "$launcher/release.json" --version "$version" --commit "$commit" >&2 || true
    fi
    exit 1
}
# run NAME COMMAND...: one line on the screen, the output in the log.
run() {
    step="$1"; shift
    local began=$SECONDS
    printf '▸ %s… ' "$step"
    printf '\n=== %s\n' "$step" >> "$log"
    if "$@" >> "$log" 2>&1 < /dev/null; then
        printf 'ok (%s s)\n' "$((SECONDS - began))"
    else
        printf 'failed\n'
        failed
    fi
}

# 1. The Mac
[[ "$(uname -s)" == Darwin ]] || stop "This builds a Mac app and needs macOS on Apple Silicon."
if [[ "$(uname -m)" != arm64 ]]; then
    [[ "$(sysctl -n hw.optional.arm64 2>/dev/null)" == 1 ]] \
        && stop "This Terminal runs under Rosetta. Turn off \"Open using Rosetta\" in its Get Info window and try again."
    stop "This needs a Mac with Apple Silicon (M1 or later)."
fi
macos=$(sw_vers -productVersion)
[[ "${macos%%.*}" -ge 14 ]] || stop "This needs macOS 14 or later; this Mac has $macos."
mkdir -p "$work" || stop "Cannot write to $work."
free_gb=$(($(df -Pk "$work" | awk 'NR == 2 {print $4}') / 1048576))
[[ "$free_gb" -ge 5 ]] || stop "The build needs 5 GB of free disk space; there are $free_gb GB."
if ! xcrun --sdk macosx --find swiftc >/dev/null 2>&1; then
    xcode-select --install >/dev/null 2>&1 || true
    stop "Apple's Command Line Tools are missing. Confirm their installation in the window that opened, then run this again."
fi
swift=$(xcrun swift --version 2>/dev/null | sed -n 's/.*Swift version \([0-9]*\).*/\1/p' | head -1)
[[ "${swift:-0}" -ge 6 ]] || stop "This needs Swift 6 (Xcode or Command Line Tools 16 or later). Install the update in System Settings > General > Software Update."
# In the SDK of macOS 27 @State is a macro, and its plugin comes only with the full Xcode. The Command Line Tools
# usually hold the SDK of macOS 26 as well, which does without.
swiftui_works() {
    printf 'import SwiftUI\nstruct Probe: View { @State private var on = false; var body: some View { Toggle("", isOn: $on) } }\n' \
        | xcrun --sdk "$1" swiftc -swift-version 5 -target arm64-apple-macos14.0 -parse-as-library -typecheck - >/dev/null 2>&1
}
export PORT_SDK=macosx
if ! swiftui_works "$PORT_SDK"; then
    PORT_SDK=""
    for sdk in "$(xcode-select -p)"/SDKs/MacOSX2[56].*.sdk; do
        [[ -d "$sdk" ]] && swiftui_works "$sdk" && PORT_SDK="$sdk"
    done
    [[ -n "$PORT_SDK" ]] || stop "These Command Line Tools cannot compile SwiftUI. Install Xcode, open it once, then run: sudo xcode-select -s /Applications/Xcode.app"
    export SDKROOT="$PORT_SDK"  # for swift build and cargo
fi

[[ -x /opt/homebrew/bin/brew ]] && PATH="$PATH:/opt/homebrew/bin"
[[ -d "$HOME/.cargo/bin" ]] && PATH="$PATH:$HOME/.cargo/bin"
export PATH
find_python() {
    local candidate path
    for candidate in python3 python3.14 python3.13 python3.12 python3.11 /opt/homebrew/bin/python3; do
        path=$(command -v "$candidate") || continue
        if "$path" -I -B -c 'import platform, sys; sys.exit(not (sys.version_info >= (3, 11) and platform.machine() == "arm64"))' 2>/dev/null; then
            python="$path"
            return 0
        fi
    done
    return 1
}
missing=()
find_python || missing+=(python@3.13)
command -v cargo >/dev/null || missing+=(rust)
command -v x86_64-w64-mingw32-gcc >/dev/null || missing+=(mingw-w64)
if [[ ${#missing[@]} -gt 0 ]]; then
    say "Missing tools: ${missing[*]}"
    command -v brew >/dev/null || stop "Install Homebrew (https://brew.sh), then run this again. It brings: ${missing[*]}"
    confirm "Install them with Homebrew?" || stop "Install them with: brew install ${missing[*]}"
    brew install "${missing[@]}" || stop "Homebrew could not install: ${missing[*]}"
    hash -r
    find_python || stop "Python 3.11 or later for arm64 was not found after the installation."
fi

# 2. This copy of the project
version=$(sed -n 's/^version = "\(.*\)"/\1/p' "$launcher/../launcher2/core/Cargo.toml" | head -1)
commit=$(git -C "$root" rev-parse --short HEAD 2>/dev/null || echo unknown)
: > "$log"
{ printf 'version %s, commit %s\n' "$version" "$commit"; sw_vers; xcrun swift --version; cargo --version
  "$python" --version; x86_64-w64-mingw32-gcc --version | head -1; } >> "$log" 2>&1
say "SOLIDWORKS 2025 for Apple Silicon $version ($commit), macOS $macos"
# The tests call python3: the one found above, also when macOS's own is older.
mkdir -p "$work/bin"
ln -sf "$python" "$work/bin/python3"
export PATH="$work/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 MACOSX_DEPLOYMENT_TARGET=14.0 CARGO_TARGET_DIR="$work/cargo"

# 3. The graphics driver and Wine modules of the pinned release
pin() { "$python" -I -B -c 'import json, sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$1" "$2"; }
input=$(pin "$launcher/engine-inputs.json" release)
sha=$(pin "$launcher/engine-inputs.json" zip_sha256)
repository=$(pin "$launcher/release.json" repository)
archive="$work/inputs-$input.zip"
fetch_inputs() {
    if ! printf '%s  %s\n' "$sha" "$archive" | shasum -a 256 -c - 2>/dev/null; then
        curl --fail --location --retry 3 --proto '=https' --proto-redir '=https' --output "$archive.part" \
            "https://github.com/$repository/releases/download/$input/SOLIDWORKS-2025-AppleSilicon-$input.zip" || return 1
        printf '%s  %s\n' "$sha" "$archive.part" | shasum -a 256 -c - || return 1
        mv -f "$archive.part" "$archive" || return 1
    fi
    rm -rf "$work/inputs"
    ditto -x -k "$archive" "$work/inputs"
}
run "Download and verify the graphics driver and Wine modules ($input)" fetch_inputs
engine="$work/inputs/SOLIDWORKS 2025.app/Contents/Resources/engine"

# 4. Tests
core="$root/experiments/native-arm64-fex/launcher2"
swift_tests() {
    PORT_RUST_LIBRARY_DIR="$CARGO_TARGET_DIR/release" xcrun swift test --package-path "$core/app" \
        --scratch-path "$work/swift-tests" --arch arm64
}
if [[ "$tests" -eq 1 ]]; then
    run "Test the launcher's core" cargo test --locked --manifest-path "$core/core/Cargo.toml"
    run "Build the launcher's core" cargo build --locked --release --manifest-path "$core/core/Cargo.toml"
    run "Check the translations" "$CARGO_TARGET_DIR/release/port-cli" l10n-check --swift "$core/app/Sources"
    run "Test the engine, the installer and the launcher" bash "$launcher/test-launcher.sh"
    if xcrun --find xctest >/dev/null 2>&1; then
        run "Test the app" swift_tests
    else
        say "– Test the app: skipped, it needs the full Xcode"
    fi
else
    say "– Tests: skipped"
fi

# 5. The app
build_app() {
    rm -rf "$app"
    "$python" -B "$launcher/build-app.py" "$app" --version "$version" --overlay "$engine/overlay" --compat "$engine/compat" \
        --cadnativeui "$engine/cadnativeui" --pe-compiler "$(command -v x86_64-w64-mingw32-gcc)" --jobs "$(sysctl -n hw.ncpu)"
}
verify_app() {
    codesign --verify --deep --strict "$app" || return 1
    [[ "$(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist")" == "$version" ]] || return 1
    [[ "$(lipo -archs "$app/Contents/MacOS/SOLIDWORKS")" == arm64 ]] || return 1
    "$app/Contents/Helpers/sw-setup" --version || return 1
    "$python" -I -B "$root/tools/release_audit.py" "$app"
}
run "Build the app" build_app
run "Verify the app" verify_app

# 6. Applications
if [[ "$install" -eq 1 ]]; then
    target="/Applications/SOLIDWORKS 2025.app"
    [[ -w /Applications ]] || stop "/Applications is not writable for this user. The app is ready: $app"
    if pgrep -f "$target/Contents/MacOS/SOLIDWORKS" >/dev/null || pgrep -fi 'sldworks\.exe' >/dev/null; then
        stop "Close SOLIDWORKS and its launcher, then run this again. The app is ready: $app"
    fi
    install_app() {
        # The app it replaces stays beside the build.
        local fresh="/Applications/.SOLIDWORKS 2025.new.app" kept
        rm -rf "$fresh"
        ditto "$app" "$fresh" && codesign --verify --deep --strict "$fresh" || return 1
        if [[ -e "$target" ]]; then
            kept="$work/replaced/$(date +%Y%m%d-%H%M%S)"
            mkdir -p "$kept" && mv "$target" "$kept/" || return 1
            echo "The app it replaced: $kept"
        fi
        mv "$fresh" "$target"
    }
    run "Install into Applications" install_app
    [[ -d "$work/replaced" ]] && say "The app that was there before is in $work/replaced"
    app="$target"
fi

say ""
say "✓ $app"
say "Open it with: open \"$app\""
