#!/usr/bin/env bash
# Static analysis of Windows modules for the port: REA (MCP server) on top of Ghidra.
# Guide: docs/REVERSE_ENGINEERING_RU.md. Works with macOS bash 3.2.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
# Outside the repository: decompiled SOLIDWORKS code must never reach a commit.
state=${SWRE_HOME:-$HOME/.local/share/solidworks-port-reverse}
rea_js=$state/node_modules/rea-agents/scripts/rea.mjs

die() { printf 'rea.sh: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'USAGE'
rea.sh setup                      install REA and, through Homebrew, Ghidra
rea.sh connect claude [FOLDER]    register the MCP server for one Claude Code folder
rea.sh connect codex              register the MCP server in Codex
rea.sh doctor                     check Ghidra, the JDK and the decompiler
rea.sh analyze FILE               run the long first analysis and save it
rea.sh mcp                        MCP server on stdio (started by the agent)
rea.sh COMMAND ...                any other REA command
USAGE
}

node_ok() {
  node -e 'const [a,b,c]=process.versions.node.split(".").map(Number);
const min={22:[23,4],24:[22,1],26:[12,1]}[a];
process.exit(a>26||(min&&(b>min[0]||(b===min[0]&&c>=min[1])))?0:1)' 2>/dev/null
}

find_engine() {
  local prefix
  if [ -z "${GHIDRA_INSTALL_DIR:-}" ] && command -v brew >/dev/null; then
    prefix=$(brew --prefix ghidra 2>/dev/null) || prefix=
    [ -d "$prefix/libexec/Ghidra" ] && export GHIDRA_INSTALL_DIR="$prefix/libexec"
  fi
  if [ -z "${JAVA_HOME:-}" ] && command -v brew >/dev/null; then
    prefix=$(brew --prefix openjdk@25 2>/dev/null) || prefix=
    [ -d "$prefix/libexec/openjdk.jdk/Contents/Home" ] &&
      export JAVA_HOME="$prefix/libexec/openjdk.jdk/Contents/Home"
  fi
  return 0
}

run_rea() {
  [ -f "$rea_js" ] || die "REA is not installed; run: $here/rea.sh setup"
  node_ok || die 'Node.js 22.23.4+, 24.22.1+ or 26.12.1+ is required'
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
  exec nice -n 10 node "$rea_js" "$@"
}

doctor() {
  # REA also reports agents and engines this project does not use; keep the Ghidra checks.
  local report
  report=$(run_rea doctor --provider ghidra --json) || true
  printf '%s' "$report" | node -e '
let text = ""; process.stdin.on("data", c => text += c).on("end", () => {
  const checks = JSON.parse(text).scope_checks;
  for (const c of checks)
    console.log(`${c.ok ? "ok  " : "FAIL"} ${c.name}: ${c.detail || ""}${c.ok ? "" : " " + (c.remediation || "")}`);
  process.exit(checks.length && checks.every(c => c.ok) ? 0 : 1);
})'
}

setup() {
  if ! node_ok; then
    command -v brew >/dev/null || die 'Homebrew or a supported Node.js is required'
    brew install node
    node_ok || die 'the node on PATH is too old for REA'
  fi
  find_engine
  if [ -z "${GHIDRA_INSTALL_DIR:-}" ]; then
    command -v brew >/dev/null || die 'install Homebrew or set GHIDRA_INSTALL_DIR and JAVA_HOME'
    # The Homebrew build has the Apple Silicon decompiler; the official archive does not.
    brew install ghidra
  fi
  (umask 077 && mkdir -p "$state")
  cp "$here/package.json" "$here/package-lock.json" "$state/"
  # Versions and hashes come from the lock file; package install scripts do not run.
  (cd "$state" && npm ci --ignore-scripts --no-fund --no-audit)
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
