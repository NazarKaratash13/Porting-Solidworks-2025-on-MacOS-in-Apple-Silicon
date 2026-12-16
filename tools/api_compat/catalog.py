"""Inventory exact cohort inputs. Loader decisions remain predictions until observed."""
from pathlib import Path
import json
import sys

from . import image, store

ROOT = Path(__file__).resolve().parents[2]
FEX = ROOT / "experiments/native-arm64-fex"
WINDOW_DLLS = ("user32.dll", "win32u.dll", "gdi32.dll", "gdi32full.dll", "comctl32.dll",
               "uxtheme.dll", "dwmapi.dll", "opengl32.dll", "glu32.dll", "cadmetalgl.dll")
REBUILT = {"ntdll.so": ("ntdll", "lib/wine/aarch64-unix/ntdll.so"),
           "win32u.so": ("win32u", "lib/wine/aarch64-unix/win32u.so"),
           "winemac.so": ("winemac", "lib/wine/aarch64-unix/winemac.so"),
           "wineserver": ("wineserver", "MacOS/wineserver"),
           "user32.dll": ("user32", "lib/wine/aarch64-windows/user32.dll"),
           "mshtml.dll": ("mshtml", "lib/wine/aarch64-windows/mshtml.dll")}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def package_files(engine, runtime):
    manifest = load(engine / "cadnativeui/runtime-manifest.json")
    details = {}
    pe = []
    for name, (key, stock) in REBUILT.items():
        newer = engine / "cadnativeui" / name
        dig = image.digest(newer)
        if dig != manifest[f"{key}_sha256"] or image.digest(runtime / stock) != manifest[f"stock_{key}_sha256"]:
            raise ValueError(f"{name}: rebuilt or stock binary differs from the release manifest")
        details[name] = {"path": str(newer), "sha256": dig}
        if name.endswith(".dll"):
            pe.append((newer, "pe"))
    compat = load(engine / "compat/checksums.json")
    for name, digest in compat.items():
        path = engine / "compat" / name
        if path.is_file():
            if image.digest(path) != digest:
                raise ValueError(f"{name}: compatibility binary differs from the release manifest")
            details[name] = {"path": str(path), "sha256": digest}
            if name in {"glu32.dll", "wbemprox.dll", "msvcp140_atomic_wait.dll"}:
                pe.append((path, "native"))
    overlay = engine / "overlay"
    hashes = (overlay / "SHA256SUMS").read_text().splitlines() if (overlay / "SHA256SUMS").is_file() else []
    checks = dict((line.split(None, 1)[1].removeprefix("./"), line.split(None, 1)[0]) for line in hashes)
    if not checks:
        checks = load(overlay / "manifest.json")
    for name, digest in checks.items():
        candidate = overlay / name
        if not candidate.resolve().is_relative_to(overlay.resolve()) or image.digest(candidate) != digest:
            raise ValueError(f"{name}: graphics overlay differs from its manifest")
        details[name] = {"path": str(candidate), "sha256": digest}
        if name.endswith(".dll"):
            pe.append((candidate, "overlay32" if name.startswith("i386") else "overlay64"))
    return pe, {"engine": str(engine), "wine_revision": manifest["wine_revision"],
                "manifest": manifest, "components": details}


def shared_roots(prefix):
    base = prefix / "drive_c"
    candidates = ("Program Files/Common Files/SOLIDWORKS Shared",
                  "Program Files (x86)/Common Files/SOLIDWORKS Shared", "ProgramData/SOLIDWORKS")
    return [base / rel for rel in candidates if (base / rel).is_dir()]


def inventory(db, role, files, hints=False):
    """Count readable PE, unsupported legacy inputs, and failures separately."""
    stats = {"files": 0, "pe_parsed": 0, "legacy_ne": 0, "errors": 0}
    for path in files:
        if not path.is_file():
            continue
        stats["files"] += 1
        try:
            legacy = image.is_legacy_ne(path)
        except OSError:
            legacy = False
        if legacy:
            db.execute("INSERT INTO image(role,path,name,machine,error) VALUES (?,?,?,?,?)",
                       (role, str(path), path.name.casefold(), "ne", "Unsupported legacy NE executable"))
            stats["legacy_ne"] += 1
        elif store.scan_image(db, path, role, hints):
            stats["pe_parsed"] += 1
        else:
            stats["errors"] += 1
        if role == "cad" and stats["files"] % 250 == 0:
            print(f"Inventoried {stats['files']} CAD files ({stats['errors']} unreadable)", file=sys.stderr, flush=True)
    return stats


def extend(db, roots, hints=False):
    from .resolve import metadata
    data = metadata(db, "scan")
    known = {row[0] for row in db.execute("SELECT path FROM image WHERE role='cad'")}
    paths = sorted({path.resolve() for root in roots for path in image.paths(root)} - set(map(Path, known)))
    added = inventory(db, "cad", paths, hints)
    data["roots"] = sorted(set(data["roots"]) | {str(root.resolve()) for root in roots})
    stats = data["statistics"]["cad"]
    stats.setdefault("pe_parsed", stats["files"] - stats["errors"])
    for key, value in added.items():
        stats[key] = stats.get(key, 0) + value
    store.set_meta(db, "scan", data)
    if paths:
        db.execute("DELETE FROM audit")
        db.execute("DELETE FROM meta WHERE key LIKE 'audit:%'")
    return {"added": len(paths), "parsed": added["pe_parsed"], "audit_invalidated": bool(paths), "inventory": stats}


def sxs_controls(db, prefix):
    """Index Common Controls assembly candidates, separate from a real activation context."""
    root = prefix / "drive_c/windows/winsxs"
    known = {row[0] for row in db.execute("SELECT path FROM image WHERE role='prefix:winsxs'")}
    files = sorted(path for path in root.glob("*microsoft.windows.common-controls*/comctl32.dll")
                   if path.is_file() and not path.is_symlink() and str(path) not in known)
    return sum(store.scan_image(db, path, "prefix:winsxs") for path in files)


def scan(db, roots, prefix, runtime, engines, hints):
    stats = {}
    runtime = runtime / "Contents" if (runtime / "Contents").is_dir() else runtime
    if not (runtime / "lib/wine/aarch64-windows").is_dir():
        raise ValueError("Expected the pinned MetalSharp-Wine runtime bundle")

    def add(role, files, add_hints=False):
        stats[role] = inventory(db, role, files, add_hints)

    configs = {name: package_files(engine, runtime) for name, engine in engines.items()}
    roots = list(dict.fromkeys([*roots, *(shared_roots(prefix) if prefix else [])]))
    files = sorted({path.resolve() for root in roots for path in image.paths(root)})
    if not files:
        raise ValueError("No SOLIDWORKS PE candidates in the supplied roots")
    add("cad", files, hints)
    for arch in ("aarch64", "i386"):
        folder = runtime / "lib/wine" / f"{arch}-windows"
        add("wine:" + arch, image.paths(folder, recursive=False))
    if prefix:
        for directory in ("system32", "syswow64"):
            folder = prefix / "drive_c/windows" / directory
            if folder.is_dir():
                add("prefix:" + directory, image.paths(folder, recursive=False))
        stats["prefix:winsxs"] = {"parsed": sxs_controls(db, prefix)}
    store.set_meta(db, "scan", {"roots": list(map(str, roots)), "prefix": str(prefix) if prefix else None,
                                 "runtime": str(runtime), "statistics": stats})
    for name, (pe, provenance) in configs.items():
        for path, tier in pe:
            add(f"{name}:{tier}:{path.name.casefold()}", [path])
        store.set_meta(db, f"cohort:{name}", provenance)
    store.set_meta(db, "cohorts", ["stock", *engines])
    return stats
