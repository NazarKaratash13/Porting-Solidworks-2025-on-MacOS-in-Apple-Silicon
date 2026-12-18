#!/bin/bash
# winebrowser's program during a session with linked Mac applications (mac_apps.py).
# $1 is a file (a Unix path or a file:// URL) or a web address. A file whose extension is in the table
# named by CADNATIVEUI_LINKED_APPS opens in that application; everything else as macOS `open` would.
set -u
open_tool=${CADNATIVEUI_OPEN_TOOL:-/usr/bin/open}
target=${1:-}
[[ -n "$target" ]] || exit 1

path=
case "$target" in
    file://*)
        path=${target#file://}
        path=${path#localhost}
        printf -v path '%b' "${path//%/\\x}"
        ;;
    /*) path=$target ;;
esac

if [[ -n "$path" && -f "$path" ]]; then
    name=${path##*/}
    table=${CADNATIVEUI_LINKED_APPS:-}
    if [[ "$name" == *.* && -n "$table" && -f "$table" ]]; then
        extension=$(printf '%s' "${name##*.}" | tr '[:upper:]' '[:lower:]')
        while IFS=$'\t' read -r known bundle; do
            if [[ "$known" == "$extension" && "$bundle" =~ ^[A-Za-z0-9][A-Za-z0-9.-]*$ ]]; then
                "$open_tool" -b "$bundle" -- "$path" && exit 0
                break  # the application is gone: let LaunchServices choose
            fi
        done < "$table"
    fi
    exec "$open_tool" -- "$path"
fi
exec "$open_tool" "$target"
