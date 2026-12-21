#!/usr/bin/env python3
"""Publish a release on GitHub with the files package-app.sh and make-update.py made.

    publish-release.py vX.Y.Z DIR --title TITLE --notes docs/RELEASE-vX.Y.Z.md [--publish]

The repository is the one `git remote get-url origin` names, so a renamed repository needs no change
here (release.json still names the feed: change it there too). The release goes on the commit HEAD
points to, which must already be on origin. DIR must hold the .dmg, the .zip, SHA256SUMS.txt and
update.json of version X.Y.Z; they are uploaded to a draft. --publish then makes it the latest release
and reads releases/latest/download/update.json back to check launchers now get this version.

The token is GITHUB_TOKEN, else the one git keeps for github.com (git credential fill).
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import time
import urllib.request


def repository():
    url = sp.run(["git", "remote", "get-url", "origin"], capture_output=True, text=True, check=True).stdout.strip()
    match = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+/[^/]+?)(?:\.git)?/?", url)
    if not match:
        raise SystemExit(f"origin is not a GitHub repository: {url}")
    return match.group(1)


def token():
    if os.environ.get("GITHUB_TOKEN"):
        return os.environ["GITHUB_TOKEN"]
    out = sp.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                 capture_output=True, text=True, check=True).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)["password"]


class GitHub:
    def __init__(self, repo):
        self.repo, self.token = repo, token()

    def call(self, method, url, body=None, data=None, kind="application/json"):
        if not url.startswith("https://"):
            url = f"https://api.github.com/repos/{self.repo}{url}"
        if body is not None:
            data = json.dumps(body).encode()
        request = urllib.request.Request(url, method=method, data=data, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
            "Content-Type": kind, "User-Agent": "solidworks-release"})
        with urllib.request.urlopen(request, timeout=900) as response:
            raw = response.read()
        return json.loads(raw) if raw else None


def feed_version(path):
    payload = json.loads(base64.b64decode(json.loads(Path(path).read_text())["payload"]))
    return payload["version"], payload["archive"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tag")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--title", required=True)
    parser.add_argument("--notes", type=Path, required=True)
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--qa-report", type=Path, help="Release QA report and its local evidence directory")
    parser.add_argument("--qa-baseline", type=Path, help="Accepted stable QA report and its local evidence directory")
    args = parser.parse_args()
    version = args.tag.removeprefix("v")
    if not re.fullmatch(r"v\d+\.\d+\.\d+", args.tag):
        raise SystemExit("The tag is vX.Y.Z")

    files = sorted([*args.folder.glob(f"*{args.tag}.dmg"), *args.folder.glob(f"*{args.tag}.zip"),
                    args.folder / "SHA256SUMS.txt", args.folder / "update.json"])
    if len(files) != 4 or not all(f.is_file() for f in files):
        raise SystemExit(f"{args.folder} must hold the .dmg, .zip, SHA256SUMS.txt and update.json of {args.tag}")
    offered, archive = feed_version(args.folder / "update.json")
    zip_file = next(f for f in files if f.suffix == ".zip")
    if offered != version or not archive["url"].endswith("/" + zip_file.name) or archive["size"] != zip_file.stat().st_size:
        raise SystemExit("update.json does not describe this release's zip")

    head = sp.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    if args.publish:
        if not (args.qa_report and args.qa_baseline):
            parser.error("--publish requires --qa-report and --qa-baseline")
        root = Path(__file__).resolve().parents[3]
        archives = [str(file.resolve()) for file in files if file.suffix in {".dmg", ".zip"}]
        gate = sp.run([sys.executable, "-m", "tools.solidworks_qa", "gate",
                       "--report", str(args.qa_report.resolve()), "--baseline", str(args.qa_baseline.resolve()),
                       "--commit", head, *archives], cwd=root)
        if gate.returncode:
            raise SystemExit("Release rejected by QA")
    repo = repository()
    sp.run(["git", "fetch", "--quiet", "origin"], check=True)
    if sp.run(["git", "branch", "-r", "--contains", head], capture_output=True, text=True).stdout.strip() == "":
        raise SystemExit(f"Push {head[:7]} to origin first")
    github = GitHub(repo)
    release = next((r for r in github.call("GET", "/releases?per_page=50") if r["tag_name"] == args.tag), None)
    if release and not release["draft"]:
        raise SystemExit(f"{args.tag} is already published")

    # Relative links of docs/ point to the tag.
    base = f"https://github.com/{repo}/blob/{args.tag}"
    notes = args.notes.read_text().replace("](../", f"]({base}/").replace("](RELEASE-", f"]({base}/docs/RELEASE-")
    notes = notes.replace("](assets/", f"](https://github.com/{repo}/raw/{args.tag}/docs/assets/")
    body = {"tag_name": args.tag, "target_commitish": head, "name": args.title, "body": notes,
            "draft": True, "prerelease": False}
    release = github.call("PATCH", f"/releases/{release['id']}", body) if release else github.call("POST", "/releases", body)
    have = {a["name"]: a for a in release["assets"]}
    for f in files:
        digest = "sha256:" + hashlib.sha256(f.read_bytes()).hexdigest()
        if have.get(f.name, {}).get("digest") == digest:
            continue
        if f.name in have:
            github.call("DELETE", f"/releases/assets/{have[f.name]['id']}")
        asset = github.call("POST", f"https://uploads.github.com/repos/{repo}/releases/{release['id']}/assets?name={f.name}",
                            data=f.read_bytes(), kind="application/octet-stream")
        if asset.get("digest") != digest:
            raise SystemExit(f"{f.name} arrived changed")
        print("uploaded", f.name)
    print("draft", release["html_url"])
    if not args.publish:
        return

    github.call("PATCH", f"/releases/{release['id']}", {"draft": False, "prerelease": False, "make_latest": "true"})
    feed = f"https://github.com/{repo}/releases/latest/download/update.json"
    expected = (args.folder / "update.json").read_bytes()
    for _ in range(30):
        try:
            with urllib.request.urlopen(urllib.request.Request(feed, headers={"Cache-Control": "no-cache"}), timeout=60) as r:
                if r.read() == expected:
                    print("published", f"https://github.com/{repo}/releases/tag/{args.tag}", "; launchers get", version)
                    return
        except OSError:
            pass
        time.sleep(10)
    raise SystemExit(f"{feed} does not serve this release's update.json yet")


if __name__ == "__main__":
    main()
