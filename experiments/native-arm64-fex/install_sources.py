"""Read install_sources.json: where each part of an installation comes from, and what the release may carry."""

import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
SOURCES = {"user_media", "user_install", "user_mac", "vendor_wizard", "free_download", "microsoft_download", "release"}
CONSENT = {"free_download", "microsoft_download"}  # downloaded on the user's Mac, after they agree


def load(path=HERE / "install_sources.json"):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    problems = check(data)
    if problems:
        raise ValueError("install_sources.json: " + "; ".join(problems))
    return data["components"]


def check(data):
    problems, seen = [], set()
    for item in data.get("components", []):
        name = item.get("id")
        if not name or name in seen:
            problems.append(f"missing or repeated id {name!r}")
        seen.add(name)
        if item.get("source") not in SOURCES:
            problems.append(f"{name}: unknown source {item.get('source')!r}")
        if item.get("source") == "free_download":
            if not item.get("licence") or not str(item.get("project", "")).startswith("https://"):
                problems.append(f"{name}: a free download needs its licence and project")
            url, digest = item.get("url"), item.get("sha256")
            if (url is None) != (digest is None):
                problems.append(f"{name}: url and sha256 are pinned together")
            if url and not url.startswith("https://") or digest and not re.fullmatch(r"[0-9a-f]{64}", digest):
                problems.append(f"{name}: url must be https and sha256 64 hex digits")
    return problems


def shipped(components):
    """The only parts the release may carry."""
    return [item["id"] for item in components if item["source"] == "release"]


def pending(components):
    """Free downloads not pinned yet: the installer must not download them until a url and sha256 are set."""
    return [item["id"] for item in components if item["source"] == "free_download" and not item.get("sha256")]
