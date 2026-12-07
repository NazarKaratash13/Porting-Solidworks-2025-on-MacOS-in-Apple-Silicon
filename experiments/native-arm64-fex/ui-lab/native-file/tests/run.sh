#!/bin/sh
set -eu
here=$(CDPATH= cd -- "$(dirname "$0")" && pwd -P)
tmp=$(mktemp -d "$here/native-file-menu.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT HUP INT TERM
mkdir "$tmp/fixture"
/usr/bin/clang -arch arm64 -fno-objc-arc -fblocks -Wextra -Wall -Werror -fsyntax-only "$here/menu-syntax.m"
for source in map-fixtures protocol-fixtures
do
    /usr/bin/clang -arch arm64 -fno-objc-arc -fblocks -Wextra -Wall -Werror \
      "$here/$source.m" -framework Foundation -o "$tmp/$source"
done
"$tmp/map-fixtures" "$tmp/fixture"
"$tmp/protocol-fixtures"
