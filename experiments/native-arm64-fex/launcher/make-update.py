#!/usr/bin/env python3
"""Make a release's signed update.json, the file launchers check for updates.

    make-update.py ARCHIVE.zip --notes NOTES.json --out update.json [--key KEY] [--url URL] [--page URL]

ARCHIVE is the release's zip of the application (package-app.sh). NOTES is a JSON object of short release
notes by language ("en" is required; a launcher in another language falls back to it). The feed gives:

- the version, bundle identifier and minimum macOS of the application inside the archive;
- where to download the archive (--url, else the release asset of the repository in release.json), its size
  and SHA-256;
- the release page and the feed addresses later checks should use (release.json), so a launcher follows
  the project when the repository is renamed;

and is signed with the Ed25519 key of release-keys.sh (--key, else the key in the release keys folder).
The application must be signed with the certificate release.json names: the permissions macOS gave the
installed application then carry over to the update.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess as sp
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
RELEASE = json.loads((HERE / "release.json").read_text())
PROJECT = f"https://github.com/{RELEASE['repository']}"
FEED = f"{PROJECT}/releases/latest/download/update.json"
KEYS = Path(os.environ.get("SOLIDWORKS_RELEASE_KEYS", Path.home() / "Library/Application Support/SOLIDWORKS ARM64 Release"))
PRODUCT = "org.swv3.arm64-fex"


def application(archive):
    """The Info.plist of the one application at the top of the zip."""
    with zipfile.ZipFile(archive) as z:
        names = [n for n in z.namelist() if re.fullmatch(r"[^/]+\.app/Contents/Info\.plist", n)]
        tops = {n.split("/", 1)[0] for n in z.namelist() if not n.startswith("__MACOSX/")}
        if len(names) != 1 or len(tops) != 1:
            raise SystemExit(f"{archive} must hold exactly one application")
        return plistlib.loads(z.read(names[0]))


def check_signature(archive):
    with tempfile.TemporaryDirectory() as temp:
        sp.run(["ditto", "-x", "-k", archive, temp], check=True)
        app = next(Path(temp).glob("*.app"))
        sp.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
        requirement = sp.run(["codesign", "-d", "-r-", app], capture_output=True, text=True, check=True).stdout
        leaf = RELEASE["signing_certificate_sha1"].lower()
        if f'certificate leaf = H"{leaf}"' not in requirement and f'certificate root = H"{leaf}"' not in requirement:
            raise SystemExit("The application is not signed with the release certificate of release.json "
                             "(build-app.py --identity, release-keys.sh)")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--notes", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--key", type=Path, default=KEYS / "update-signing.key")
    parser.add_argument("--url")
    parser.add_argument("--page")
    args = parser.parse_args()

    info = application(args.archive)
    version = info.get("CFBundleShortVersionString", "")
    if info.get("CFBundleIdentifier") != PRODUCT or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit(f"{args.archive} is not a release of {PRODUCT}")
    check_signature(args.archive)
    notes = json.loads(args.notes.read_text())
    if not isinstance(notes, dict) or not isinstance(notes.get("en"), str) or not all(
            isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in notes.items()):
        raise SystemExit(f"{args.notes} must map languages to notes, English included")
    data = args.archive.read_bytes()
    payload = {
        "product": PRODUCT,
        "version": version,
        "minimum_system": info.get("LSMinimumSystemVersion", "14.0"),
        "archive": {
            "url": args.url or f"{PROJECT}/releases/download/v{version}/{args.archive.name}",
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        },
        "page": args.page or f"{PROJECT}/releases/tag/v{version}",
        "notes": notes,
        "feeds": [FEED],
    }
    with tempfile.TemporaryDirectory() as temp:
        tool = Path(temp) / "update-tool"
        sp.run(["xcrun", "--sdk", "macosx", "swiftc", "-O", "-swift-version", "5", HERE / "update-tool.swift",
                "-o", tool], check=True)
        source = Path(temp) / "payload.json"
        source.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        sp.run([tool, "sign", args.key, source, args.out], check=True)
        # Every launcher built from this checkout must accept it.
        for key in RELEASE["update_keys"][:1]:
            sp.run([tool, "verify", args.out, key], check=True, stdout=sp.DEVNULL)
    print(f"{args.out}: {version}, {len(data)} bytes, signed")


if __name__ == "__main__":
    main()
