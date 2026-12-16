"""Install the pinned redistributable Apple Silicon CPython used by the launcher."""
import hashlib
from pathlib import Path
import subprocess as sp
import tempfile

ASSET = "cpython-3.11.18+20261215-aarch64-apple-darwin-install_only.tar.gz"
RELEASE = "https://github.com/astral-sh/python-build-standalone/releases/download/20261215"
SHA256 = "d9fcb9ccd4e3bc66bc775bdf595789bc5bd1a12716d2742a0f071e7f8502446f"
MACHO64 = {b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf"}


def install_python(resources, archive, signing):
    """Use only the exact pinned archive before unpacking or inspecting code."""
    with tempfile.TemporaryDirectory(prefix="python-source-") as temp:
        if archive is None:
            archive = Path(temp) / ASSET
            sp.run(["/usr/bin/curl", "--fail", "--location", "--proto", "=https", "--proto-redir", "=https",
                    "--retry", "2", "--max-time", "180", "--output", archive, f"{RELEASE}/{ASSET}"], check=True)
        with archive.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != SHA256:
            raise RuntimeError("Bundled CPython archive has the wrong SHA-256.")
        sp.run(["/usr/bin/tar", "-xf", archive, "-C", resources], check=True)

    root = resources / "python"
    program = root / "bin/python3.11"
    if not program.is_file() or program.is_symlink():
        raise RuntimeError("Pinned CPython archive did not contain its executable.")
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as stream:
            if stream.read(4) not in MACHO64:
                continue
        sp.run(["/usr/bin/codesign", "--force", *signing, path], check=True)
    sp.run([program, "-I", "-B", "-c",
            "import bz2, ctypes, lzma, platform, sqlite3, ssl, sys, zlib; "
            "assert platform.machine() == 'arm64' and sys.version_info[:2] == (3, 11)"], check=True)
