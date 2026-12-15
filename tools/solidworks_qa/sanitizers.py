"""Instrument a portable native runtime fixture and verify both detectors."""
import os
from pathlib import Path
import plistlib
import subprocess as sp

from .engine import ROOT, require
from .runtime import command


def run(folder):
    source = ROOT / "recompiler/test_mmap.c"
    exe = folder / "test-mmap"
    command(["clang", "--analyze", source, "-o", folder / "static.plist"], folder, "static", 120)
    with (folder / "static.plist").open("rb") as file:
        static = plistlib.load(file)
    known = {
        ("x86_interpret.h", "deadcode.DeadStores", "Value stored to 'modrm' is never read"),
        ("test_mmap.c", "deadcode.DeadStores", "Value stored to 'path_guest' during its initialization is never read"),
    }
    findings = {(Path(static["files"][item["location"]["file"]]).name, item["check_name"], item["description"])
                for item in static["diagnostics"]}
    require(not findings - known, "static.new-finding", f"New Clang diagnostics: {sorted(findings - known)}")
    flags = ["clang", "-O1", "-g", "-fno-omit-frame-pointer", "-fsanitize=address,undefined",
             "-fno-sanitize-recover=all"]
    command([*flags, source, "-o", exe], folder, "instrumented-build", 90)
    env = os.environ | {"ASAN_OPTIONS": "halt_on_error=1", "UBSAN_OPTIONS": "halt_on_error=1"}
    command([exe], folder, "instrumented-runtime", 30, env=env, cwd=folder)
    for name, body, marker in (
        ("overflow", "#include <limits.h>\nint main(void) { volatile int v = INT_MAX; return v + 1; }",
         "signed integer overflow"),
        ("poison", "#include <sanitizer/asan_interface.h>\n#include <stdlib.h>\n"
         "int main(void) { volatile char *p = calloc(1, 8); if (!p) return 2; "
         "__asan_poison_memory_region((const void *)p, 8); int v = *p; free((void *)p); return v; }",
         "use-after-poison"),
    ):
        src, target = folder / f"{name}.c", folder / name
        src.write_text(body + "\n", encoding="utf-8")
        command([*flags, src, "-o", target], folder, f"build-{name}", 30)
        log = folder / f"{name}.log"
        with log.open("wb") as file:
            result = sp.run([target], stdout=file, stderr=sp.STDOUT, env=env, timeout=15)
        require(result.returncode != 0 and marker in log.read_text(errors="replace"),
                f"sanitizer.canary.{name}", f"The expected sanitizer diagnostic is missing: {marker}")
    return {"fixture": "test_mmap", "tools": ["Clang static analyzer", "ASan", "UBSan"], "canaries": 2,
            "known_static_findings": sorted(findings)}
