#!/bin/bash
set -euo pipefail

if [[ $# -lt 1 || $# -gt 4 ]]; then
    printf 'Usage: %s output-directory [parent-bundle-id [version [content-types]]]\n' "$0" >&2
    exit 2
fi
source_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
output=$1
mkdir -p "$output"

python3 - "$output" "${2:-org.swv3.arm64-fex}" "${3:-0.7.0}" "${4:-}" <<'PY'
from pathlib import Path
import plistlib
import sys

output = Path(sys.argv[1])
bundle = sys.argv[2]
version = sys.argv[3]
# The content types the app declares (com.solidworks.*), those another installed CAD app may
# export for the same extensions (com.shapr3d.solidworks.*), and the V3 bundle's own.
documents = ("sldprt", "sldasm", "slddrw", "prtdot", "asmdot", "drwdot", "sldlfp", "sldftp", "sldblk", "slddrt")
types = [f"com.solidworks.{suffix}" for suffix in documents]
types += [f"{prefix}.{suffix}" for prefix in ("com.shapr3d.solidworks", bundle)
          for suffix in ("sldprt", "sldasm", "slddrw")]
if sys.argv[4]:  # a test build must not take over the files of the installed app
    types = sys.argv[4].split(",")

for name, point, provider in (("Preview", "preview", "SWPreviewController"),
                              ("Thumbnail", "thumbnail", "SWThumbnailProvider")):
    executable = f"SOLIDWORKS{name}"
    contents = output / f"{executable}.appex" / "Contents"
    (contents / "MacOS").mkdir(parents=True, exist_ok=True)
    attributes = {"QLSupportedContentTypes": types}
    if point == "thumbnail":
        attributes["QLThumbnailMinimumDimension"] = 16
    info = {
        "CFBundleIdentifier": f"{bundle}.quicklook.{point}",
        "CFBundleExecutable": executable,
        "CFBundleName": executable,
        "CFBundleDisplayName": f"SOLIDWORKS {name}",
        "CFBundlePackageType": "XPC!",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleSupportedPlatforms": ["MacOSX"],
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version.replace(".", ""),
        "LSMinimumSystemVersion": "14.0",
        "NSExtension": {
            "NSExtensionPointIdentifier": f"com.apple.quicklook.{point}",
            "NSExtensionPrincipalClass": provider,
            "NSExtensionAttributes": attributes,
        },
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))

(output / "QuickLook.entitlements").write_bytes(plistlib.dumps({
    "com.apple.security.app-sandbox": True,
    "com.apple.security.files.user-selected.read-only": True,
}))
PY

# The drawings' sheets come from the sw-drawing crate.
crate="$source_dir/../../experiments/native-arm64-fex/sw-drawing"
drawing=(-DSW_DRAWING=0)
if [[ -f "$crate/Cargo.toml" ]]; then
    target=${CARGO_TARGET_DIR:-"$output/.rust"}
    MACOSX_DEPLOYMENT_TARGET=14.0 cargo build --locked --release --target aarch64-apple-darwin \
        --manifest-path "$crate/Cargo.toml" --target-dir "$target"
    drawing=(-DSW_DRAWING=1 -I "$crate/include" "$target/aarch64-apple-darwin/release/libsw_drawing.a")
fi

for type in Preview Thumbnail; do
    extension="$output/SOLIDWORKS$type.appex"
    if [[ "$type" = Thumbnail ]]; then
        definition=1
        framework=QuickLookThumbnailing
        sources=()
    else
        definition=0
        framework=QuickLookUI
        sources=("$source_dir/ModelView.m" "$source_dir/DrawingView.m" -framework PDFKit)
    fi
    xcrun --sdk macosx clang -arch arm64 -mmacosx-version-min=14.0 -fobjc-arc \
        -fapplication-extension -O2 -Wall -Wextra -Werror -Wno-unused-parameter \
        -DSW_THUMBNAIL="$definition" "$source_dir/StoredPreview.m" "$source_dir/StoredModel.m" "$source_dir/ModelScene.m" \
        "$source_dir/DrawingPages.m" "${drawing[@]}" \
        ${sources[@]+"${sources[@]}"} "$source_dir/Provider.m" \
        -framework Foundation -framework CoreGraphics -framework ImageIO -framework AppKit -framework SceneKit \
        -framework Metal -framework "$framework" -lz \
        -o "$extension/Contents/MacOS/SOLIDWORKS$type"
    codesign --force --sign - --entitlements "$output/QuickLook.entitlements" "$extension"
    codesign --verify --strict "$extension"
done
if [[ -z "${CARGO_TARGET_DIR:-}" ]]; then rm -rf -- "$output/.rust"; fi
