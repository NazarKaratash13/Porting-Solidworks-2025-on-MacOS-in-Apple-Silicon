"""Opt-in environment for the MetalSharp FEX file-backed block cache."""

import hashlib
import json
import re
from pathlib import Path

MAX_DATABASE_BYTES = 128 * 1024**2
MAX_TEST_DATABASE_BYTES = 512 * 1024**2
MAX_CACHE_BYTES = 1536 * 1024**2
SHA256 = re.compile(r"[0-9a-f]{64}")


def cache_key(provenance: dict[str, str]) -> str:
    required = {"fex_pe_sha256", "fex_unix_sha256", "wine_sha256", "cad_sha256",
                "graphics_sha256", "os_build"}
    if set(provenance) != required or not provenance["os_build"].strip():
        raise ValueError("Incomplete cache provenance.")
    if any(not SHA256.fullmatch(provenance[key]) for key in required - {"os_build"}):
        raise ValueError("Cache provenance requires SHA-256 digests.")
    manifest = json.dumps(provenance, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(manifest).hexdigest()


def prepare_cache(drive_c: Path, provenance: dict[str, str], *,
                  validation: bool = False, database_bytes: int = MAX_DATABASE_BYTES) -> dict[str, str]:
    """Return settings for a cache under the caller's isolated prefix and lock."""
    namespace = cache_key(provenance)
    if not MAX_DATABASE_BYTES <= database_bytes <= MAX_TEST_DATABASE_BYTES:
        raise ValueError("Database limit must be between 128 and 512 MiB.")
    if database_bytes != MAX_DATABASE_BYTES:
        namespace += f"-{database_bytes}"
    root = drive_c / "CADPerfFEXCache"
    if root.is_symlink() or any(item.is_symlink() for item in root.rglob("*")):
        raise ValueError("FEX cache directories cannot contain symbolic links.")
    used = sum(item.stat().st_size for item in root.rglob("*") if item.is_file())
    # Reserve room for the append that crosses the data limit, the index and any auxiliary files.
    if used + database_bytes + 128 * 1024**2 > MAX_CACHE_BYTES:
        raise ValueError("Insufficient space for another FEX database in this prefix.")
    (root / namespace).mkdir(parents=True, mode=0o700, exist_ok=True)
    return {
        "FEX_ENABLECODECACHINGWIP": "0",
        "FEX_DISKCACHE": "1",
        "FEX_DISKCACHEPATH": f"C:\\CADPerfFEXCache\\{namespace}\\",
        "FEX_DISKCACHEANONCACHING": "0",
        "FEX_DISKCACHERELOCATIONFILTER": "1",
        "FEX_DISKCACHEVALIDATION": str(int(validation)),
        "FEX_DISKCACHEMAXFILESIZE": str(database_bytes),
        "FEX_DISKCACHEPRUNESTALEENTRIES": "0",
    }
