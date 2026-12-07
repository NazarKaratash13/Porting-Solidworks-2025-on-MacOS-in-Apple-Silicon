#!/bin/sh
set -eu
here=$(CDPATH= cd -- "$(dirname "$0")" && pwd -P)
tmp=$(mktemp -d "$here/native-open.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT HUP INT TERM
mkdir "$tmp/fixture"
/usr/bin/clang -arch arm64 -fno-objc-arc -fblocks -Wextra -Wall -Werror -fsyntax-only "$here/menu-syntax.m"
/usr/bin/clang -arch arm64 -fno-objc-arc -fblocks -Wextra -Wall -Werror \
    "$here/map-fixtures.m" -framework Foundation -o "$tmp/map-fixtures"
"$tmp/map-fixtures" "$tmp/fixture"
