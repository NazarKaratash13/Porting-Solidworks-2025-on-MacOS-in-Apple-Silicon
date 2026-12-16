"""Source analysis of Wine specifications and balanced C/Objective-C function bodies."""
from contextlib import contextmanager
from functools import lru_cache
import hashlib
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile

from . import image
from .catalog import FEX

UI_PATCHES = FEX / "ui-lab/CADNativeUI"
SPEC = re.compile(r"^(\d+|@)\s+(\w+)\s+((?:-\S+\s+)*)"
                  r"([^\s(]+)(?:\(([^)]*)\))?(?:\s+(\S+))?")
TOKEN = re.compile(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', re.S)
BRACES = re.compile(r"[{}]")
DEFINITION = re.compile(r"(?m)^[ \t]*(?!if\b|else\b|while\b|switch\b|for\b|return\b|#)"
                        r"(?P<decl>[A-Za-z_][\w* \t]+?)\b(?P<name>[A-Za-z_]\w*)"
                        r"\s*\((?P<params>[^;{}]{0,1600})\)\s*(?:DECLSPEC_HIDDEN\s*)?\{")


def parse_spec(text):
    result = {}
    for lineno, line in enumerate(text.splitlines(), 1):
        m = SPEC.match(line.split("#", 1)[0].strip())
        # A NONAME entry can use an explicit symbol name in the spec while the PE
        # only exposes its ordinal.
        if not m:
            continue
        ordinal, kind, opts, name, args, handler = m.groups()
        entry = {"line": lineno, "kind": kind, "options": opts.split(), "symbol": name,
                 "ordinal": int(ordinal) if ordinal.isdecimal() else None,
                 "args": args.split() if args else [], "handler": handler or name}
        result.setdefault(name, []).append(entry)
        if entry["ordinal"] is not None:
            result.setdefault(f"#{entry['ordinal']}", []).append(entry)
    return result


def blank(match):
    return "".join("\n" if c == "\n" else " " for c in match[0])


def bodies(text):
    code = TOKEN.sub(blank, text)
    found = {}
    end = 0
    for m in DEFINITION.finditer(code):
        if m.start() < end:
            continue
        start, depth = m.end(), 1
        for match in BRACES.finditer(code, start):
            depth += 1 if match[0] == "{" else -1
            if depth == 0:
                end = match.start() + 1
                break
        if depth:
            continue
        name = m["name"]
        found.setdefault(name, []).append((text.count("\n", 0, m.start()) + 1, m["params"],
                                          code[start:end-1], text[start:end-1]))
    return found


def analyze(params, clean, raw):
    # Parse complete bodies first. A branch returning failure is only a lead.
    simplified = re.sub(r"\b(?:FIXME|TRACE|WARN|ERR)\s*\((?:[^;{}]|\{[^{}]*\})*\)\s*;", "", clean)
    simple = " ".join(simplified.split())
    markers = []
    for pattern, marker in ((r"\bassert\s*\(\s*(?:0|FALSE|false)\s*\)", "assert_false"),
                            (r"\bE_NOTIMPL\b", "E_NOTIMPL"), (r"\bSTATUS_NOT_IMPLEMENTED\b", "STATUS_NOT_IMPLEMENTED"),
                            (r"\bERROR_CALL_NOT_IMPLEMENTED\b", "ERROR_CALL_NOT_IMPLEMENTED")):
        if re.search(pattern, clean):
            markers.append(marker)
    if re.search(r"\bFIXME\s*\(", clean):
        markers.append("FIXME")
    if re.search(r"\bERR\s*\(", clean):
        markers.append("error_diagnostic")
    ret = re.fullmatch(r"return\s*(?:\(\s*HRESULT\s*\)\s*)?([A-Za-z_0-9-]+)\s*;", simple)
    unused = []
    if "(" not in params:
        for declaration in params.split(","):
            match = re.search(r"\b([A-Za-z_]\w*)\s*(?:\[[^]]*\])?\s*$", declaration)
            if match and len(declaration.split()) > 1 and not re.search(rf"\b{re.escape(match[1])}\b", simplified):
                unused.append(match[1])
    pure_stub = (not simple or bool(re.fullmatch(r"assert\s*\(\s*(?:0|FALSE|false)\s*\)\s*;\s*(?:return\s+\w+\s*;)?", simple))
                 or bool(ret and ret[1] in {"E_NOTIMPL", "STATUS_NOT_IMPLEMENTED"}))
    return {"markers": markers, "constant": ret[1] if ret else None, "unused_candidates": unused,
            "parameters": [part.strip() for part in params.split(",") if part.strip() not in {"", "void"}],
            "resource_calls": sorted(set(re.findall(
                r"\b(malloc|calloc|realloc|free|HeapAlloc|HeapFree|CloseHandle|DeleteObject|AddRef|Release)\s*\(", clean))),
            "body_stub": pure_stub, "body_sha256": hashlib.sha256(raw.encode()).hexdigest()}


def abi_leads(entries, implement):
    params = implement["parameters"]
    if not params or "(" in params or "..." in params:
        return []
    variants = []
    for entry in entries:
        args = entry["args"]
        if entry["kind"] not in {"stdcall", "cdecl"} or len(args) != len(params):
            continue
        for index, (decl, arg) in enumerate(zip(params, args), 1):
            scalar_fp = "*" not in decl and "[" not in decl and re.search(r"\b(float|double|GLfloat|GLdouble)\b", decl)
            if scalar_fp and arg not in {"float", "double"}:
                variants.append({"parameter": index, "declaration": decl, "spec_type": arg,
                                 "finding": "floating-point parameter is described as non-floating-point"})
    return variants


class Source:
    def __init__(self, base, overlay=None, blocked=()):
        self.base, self.overlay, self.blocked = base, overlay, set(blocked)

    def path(self, rel):
        if rel in self.blocked:
            return None
        if self.overlay and (self.overlay / rel).is_file():
            return self.overlay / rel
        path = self.base / rel
        return path if path.is_file() else None

    @lru_cache(maxsize=64)
    def spec(self, library):
        name = library.removesuffix(".dll")
        path = f"dlls/{name}/{name}.spec"
        file = self.path(path)
        return path, parse_spec(file.read_text(errors="replace")) if file else {}

    @lru_cache(maxsize=32)
    def functions(self, directory):
        base = self.base / directory
        paths = {path.relative_to(self.base).as_posix() for path in base.glob("*")
                 if path.suffix in {".c", ".m", ".mm", ".cpp"}}
        if self.overlay:
            exact = self.overlay / directory
            candidates = exact.rglob("*") if directory == "dlls/glu32" else exact.glob("*")
            paths |= {path.relative_to(self.overlay).as_posix() for path in candidates
                      if path.suffix in {".c", ".m", ".mm", ".cpp"}}
        result = {}
        for rel in sorted(paths):
            path = self.path(rel)
            if path:
                for symbol, group in bodies(path.read_text(errors="replace")).items():
                    result.setdefault(symbol, []).extend((rel, line, params, clean, raw)
                                                        for line, params, clean, raw in group)
        return result

    def symbol(self, library, symbol, machine="x64"):
        path, spec = self.spec(library)
        entries = spec.get(symbol, [])
        # Keep unrestricted entries and the correct guest architecture. Wine ARM64X
        # shares entries across architecture pairs and some source choices are conditional.
        arch = {"x64": "x86_64", "x86": "i386", "arm64": "arm64", "arm64ec": "arm64ec"}.get(machine, machine)
        def eligible(entry):
            tags = [option[6:].split(",") for option in entry["options"] if option.startswith("-arch=")]
            return not tags or arch in tags[0] or (arch == "x86_64" and "arm64ec" in tags[0])
        entries = [item for item in entries if eligible(item)]
        targets = {entry["handler"] for entry in entries} or {symbol}
        name = library.removesuffix(".dll")
        out = []
        for target in sorted(targets):
            if "." in target:
                continue
            for rel, line, params, clean, raw in self.functions(f"dlls/{name}").get(target, []):
                item = {"path": rel, "line": line, "symbol": target, **analyze(params, clean, raw)}
                item["abi_candidates"] = abi_leads([entry for entry in entries if entry["handler"] == target], item)
                out.append(item)
        return {"spec": path, "entries": entries, "bodies": out}


def patch_paths(patch):
    paths = set()
    for line in patch.read_text().splitlines():
        if line.startswith(("--- a/", "+++ b/")):
            path = Path(line[6:].split("\t", 1)[0])
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"Unexpected patch pathname in {patch.name}")
            paths.add(path.as_posix())
    return paths


@contextmanager
def source_view(base, cohort, mesa_glu=None):
    """Apply the exact source patch set from the artifact's manifest to a tiny copy."""
    with tempfile.TemporaryDirectory(prefix="api-source-") as work:
        overlay = Path(work)
        manifest = cohort.get("manifest", {})
        import_order = [*manifest.get("winemac_patches", []), *manifest.get("wineserver_patches", []),
                        *manifest.get("win32u_patches", []), *manifest.get("ntdll_patches", []),
                        manifest.get("mshtml_patch"), manifest.get("user32_patch")]
        if "glu32.dll" in cohort.get("components", {}):
            import_order.append("glu32-nurbs.patch")
            if mesa_glu:
                builder = runpy.run_path(str(UI_PATCHES / "build_glu32.py"))
                if image.digest(mesa_glu) != builder["MESA_GLU"].get(mesa_glu.name):
                    raise ValueError("Mesa GLU archive differs from the release build input")
                builder["import_libnurbs"](mesa_glu, overlay / "dlls/glu32")
        order = list(dict.fromkeys(name for name in import_order if name))
        blocked, copied, provenance = set(), set(), []
        for name in order:
            patch = UI_PATCHES / name
            if Path(name).name != name or not patch.is_file():
                raise ValueError(f"Unknown source patch: {name}")
            changed = patch_paths(patch)
            for rel in changed - copied:
                path = base / rel
                if path.is_file():
                    dest = overlay / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, dest)
            copied |= changed
            applied = subprocess.run(["git", "apply", "--verbose", patch], cwd=overlay,
                                     capture_output=True, text=True, timeout=30)
            if applied.returncode:
                blocked |= changed
            provenance.append({"name": name, "sha256": image.digest(patch),
                               "result": "applied" if not applied.returncode else "source-incomplete",
                               "files": sorted(changed), "error": applied.stderr[-1200:] if applied.returncode else None})
        yield Source(base, overlay, blocked), provenance
