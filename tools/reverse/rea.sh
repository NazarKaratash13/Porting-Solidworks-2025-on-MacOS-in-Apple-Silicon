#!/usr/bin/env bash
# Static analysis of Windows modules for the port: REA (MCP server) on top of Ghidra.
# Guide: docs/REVERSE_ENGINEERING_RU.md. Works with macOS bash 3.2.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
# Outside the repository: decompiled SOLIDWORKS code must never reach a commit.
state=${SWRE_HOME:-$HOME/.local/share/solidworks-port-reverse}
rea_js=$state/node_modules/rea-agents/scripts/rea.mjs
tools=$state/tools

# Private copies for Apple Silicon: Homebrew, PATH and the shell profile stay as they are.
# Sums: nodejs.org SHASUMS256.txt, the Adoptium .sha256.txt, the Homebrew bottle digest.
node_url=https://nodejs.org/dist/v24.24.0/node-v24.24.0-darwin-arm64.tar.gz
node_sha=a729e07b7a04780eaf657544ab0a6d6c25a64a06f835cbc4caf50d9fe4126e14
jdk_url=https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.5.1%2B2/OpenJDK25U-jdk_aarch64_mac_hotspot_25.0.5.1_2.tar.gz
jdk_sha=248353ea41be39d5d2c1c67c7ce0ae4d1668966aacd0c5308464bc1be42f677b
# Ghidra 12.2. The Homebrew build has the Apple Silicon decompiler; the official archive does not.
ghidra_sha=42603290241b67c44e61bd05c3c4f17f269c4ef589466d12c0fc6ed32fbcf57c
ghidra_url=https://ghcr.io/v2/homebrew/core/ghidra/blobs/sha256:$ghidra_sha
ghidra_token_url='https://ghcr.io/token?scope=repository:homebrew/core/ghidra:pull'

die() { printf 'rea.sh: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'USAGE'
rea.sh setup                      install REA, Node.js, Java and Ghidra in a private folder
rea.sh connect claude [FOLDER]    register the MCP server for one Claude Code folder
rea.sh connect codex              register the MCP server in Codex
rea.sh doctor                     check Ghidra, the JDK and the decompiler
rea.sh analyze FILE               run the long first analysis and save it
rea.sh mcp                        MCP server on stdio (started by the agent)
rea.sh COMMAND ...                any other REA command
USAGE
}

find_engine() {
  export GHIDRA_INSTALL_DIR=${GHIDRA_INSTALL_DIR:-$tools/ghidra/libexec}
  export JAVA_HOME=${JAVA_HOME:-$tools/jdk/Contents/Home}
  [ -d "$GHIDRA_INSTALL_DIR/Ghidra" ] || die "no Ghidra in $GHIDRA_INSTALL_DIR; run: $here/rea.sh setup"
  [ -d "$JAVA_HOME" ] || die "no JDK in $JAVA_HOME; run: $here/rea.sh setup"
}

run_rea() {
  [ -f "$rea_js" ] && [ -x "$tools/node/bin/node" ] ||
    die "REA is not installed; run: $here/rea.sh setup"
  find_engine
  (umask 077 && mkdir -p "$state/checkpoints")
  export REA_ANALYSIS_PROVIDER=ghidra
  export REA_GHIDRA_CHECKPOINT_DIR="$state/checkpoints"
  export GHIDRA_HEADLESS_MAXMEM=${GHIDRA_HEADLESS_MAXMEM:-6G}
  # SOLIDWORKS modules reach 100 MB; the default limit is 5.5 minutes.
  export REA_GHIDRA_STARTUP_TIMEOUT_MS=${REA_GHIDRA_STARTUP_TIMEOUT_MS:-7200000}
  # No Frida, browser, Android or device tools.
  export REA_MCP_TOOL_FAMILIES=${REA_MCP_TOOL_FAMILIES:-session,application,direct,enhanced,native,managed}
  # Low priority, so an analysis does not distort a SOLIDWORKS test run.
  export PATH="$tools/node/bin:$PATH"
  exec nice -n 10 "$tools/node/bin/node" "$rea_js" "$@"
}

doctor() {
  # REA also reports agents and engines this project does not use; keep the Ghidra checks.
  local report
  report=$(run_rea doctor --provider ghidra --json) || true
  printf '%s' "$report" | "$tools/node/bin/node" -e '
let text = ""; process.stdin.on("data", c => text += c).on("end", () => {
  const checks = JSON.parse(text).scope_checks;
  for (const c of checks)
    console.log(`${c.ok ? "ok  " : "FAIL"} ${c.name}: ${c.detail || ""}${c.ok ? "" : " " + (c.remediation || "")}`);
  process.exit(checks.length && checks.every(c => c.ok) ? 0 : 1);
})'
}

ready() { [ "$(cat "$tools/$1/.sha256" 2>/dev/null)" = "$2" ]; }

# Download, verify and unpack one tool into $staging; $tools is not touched here.
stage() {
  local name=$1 url=$2 sha=$3 strip=$4 archive=$staging/$1.tar.gz actual
  shift 4
  ready "$name" "$sha" && return 0
  printf 'Downloading %s\n' "$url"
  curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 "$@" -o "$archive" "$url" ||
    die "download failed: $url"
  actual=$(shasum -a 256 "$archive" | cut -d ' ' -f 1)
  [ "$actual" = "$sha" ] || die "$name: SHA-256 is $actual, expected $sha; nothing was installed"
  mkdir "$staging/$name"
  tar -xzf "$archive" -C "$staging/$name" --strip-components "$strip" || die "cannot unpack $name"
  rm "$archive"
  printf '%s\n' "$sha" > "$staging/$name/.sha256"
}

setup() {
  local name token
  [ "$(uname -s) $(uname -m)" = 'Darwin arm64' ] || die 'setup supports only macOS on Apple Silicon'
  (umask 077 && mkdir -p "$state")
  staging=$(mktemp -d "$state/.setup.XXXXXX")
  trap 'rm -rf "$staging"' EXIT

  stage node "$node_url" "$node_sha" 1
  stage jdk "$jdk_url" "$jdk_sha" 1
  if ! ready ghidra "$ghidra_sha"; then
    # The registry gives anyone an anonymous read token.
    token=$(curl -fsSL --proto '=https' --retry 3 "$ghidra_token_url" |
      sed -n 's/.*"token" *: *"\([^"]*\)".*/\1/p') || die 'no download token from ghcr.io'
    [ -n "$token" ] || die 'no download token from ghcr.io'
    stage ghidra "$ghidra_url" "$ghidra_sha" 2 -H "Authorization: Bearer $token"
  fi

  mkdir -p "$tools" "$staging/old"
  for name in node jdk ghidra; do
    [ -d "$staging/$name" ] || continue
    [ ! -e "$tools/$name" ] || mv "$tools/$name" "$staging/old/$name"
    mv "$staging/$name" "$tools/$name"
  done

  # Versions and hashes come from the lock file; package install scripts do not run.
  # npm ci starts by deleting node_modules, so the copy there marks a complete install.
  if ! cmp -s "$here/package-lock.json" "$state/node_modules/.rea-lock.json"; then
    cp "$here/package.json" "$here/package-lock.json" "$state/"
    (cd "$state" && PATH="$tools/node/bin:$PATH" npm ci --ignore-scripts --no-fund --no-audit)
    cp "$here/package-lock.json" "$state/node_modules/.rea-lock.json"
  fi
  doctor
}

connect() {
  local self=$here/rea.sh folder
  [ -f "$rea_js" ] || die "run first: $self setup"
  case ${1:-} in
    claude)
      folder=${2:-$PWD}
      cd "$folder"
      claude mcp add --scope local rea -- "$self" mcp ;;
    codex) codex mcp add rea -- "$self" mcp ;;
    *) die 'usage: rea.sh connect claude [FOLDER] | codex' ;;
  esac
}

case ${1:-} in
  ''|-h|--help) usage ;;
  setup) setup ;;
  connect) shift; connect "$@" ;;
  doctor) doctor ;;
  analyze)
    [ "$#" -eq 2 ] && [ -f "$2" ] || die 'usage: rea.sh analyze FILE'
    file=$(cd "$(dirname "$2")" && pwd -P)/$(basename "$2")
    run_rea inspect "$file" --provider ghidra --json ;;
  *) run_rea "$@" ;;
esac
