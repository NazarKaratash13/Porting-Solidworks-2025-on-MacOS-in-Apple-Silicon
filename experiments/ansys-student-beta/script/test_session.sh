#!/bin/bash
set -euo pipefail
source_dir=$(cd "$(dirname "$0")/.." && pwd)
output=$(/usr/bin/mktemp -d "${TMPDIR:-/tmp}/ansys-session.XXXXXXXX")
trap 'rm -rf -- "$output"' EXIT
/usr/bin/clang++ -std=c++20 -Wall -Wextra -Werror -fobjc-arc -framework Foundation \
    "$source_dir/Session.mm" "$source_dir/SessionChecks.mm" -o "$output/test-session"
ANSYS_INHERITED_TEST=outside "$output/test-session"
