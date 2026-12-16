"""Install the Microsoft WebView2 version that was verified with the 2025 SP5 wizard."""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile

VERSION = "159.0.4402.55"
ASSET = "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
URL = ("https://msedge.sf.dl.delivery.mp.microsoft.com/filestreamingservice/files/"
       "43207df9-e138-4c66-b6d4-73b5f82d6702/" + ASSET)
SHA256 = "00e9d4b9a1fc262393234092f4aa5ec565479caed2801d2df01634a7429674eb"
SIZE = 295_406_344


def verified(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != SIZE:
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == SHA256


def download(cache):
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f"WebView2-{VERSION}-x64.exe"
    if verified(target):
        return target
    with tempfile.TemporaryDirectory(dir=cache, prefix=".webview2-") as stage:
        part = Path(stage) / ASSET
        sp.run(["/usr/bin/curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
                "--proto-redir", "=https", "--retry", "2", "--max-time", "180", "--max-filesize", str(SIZE),
                "--output", part, URL], check=True)
        if not verified(part):
            raise ValueError("The Microsoft WebView2 download does not match the pinned installer.")
        part.replace(target)
    return target


def present(prefix):
    minimum = tuple(map(int, VERSION.split(".")))
    for folder in ("Program Files (x86)", "Program Files"):
        base = prefix / "drive_c" / folder / "Microsoft/EdgeWebView/Application"
        for binary in base.glob("*/msedgewebview2.exe"):
            if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", binary.parent.name) and binary.is_file():
                if tuple(map(int, binary.parent.name.split("."))) >= minimum:
                    return True
    return False


def prepare(session, prefix, cache):
    if present(prefix):
        return
    archive = download(cache)
    with tempfile.NamedTemporaryFile(dir=prefix / "drive_c", prefix="sw-webview2-", suffix=".exe") as stage:
        with archive.open("rb") as source:
            shutil.copyfileobj(source, stage, length=1024 * 1024)
        stage.flush()
        result = session.run("C:\\" + Path(stage.name).name, "/silent", "/install", timeout=240)
        if result.returncode or not present(prefix):
            raise RuntimeError(f"Microsoft WebView2 setup did not install a supported runtime (status {result.returncode}).")
        # Evergreen may leave the updater running after installation. Stop only
        # this disposable setup prefix before continuing with Installation Manager.
        session.stop()
        session.wait(30)
