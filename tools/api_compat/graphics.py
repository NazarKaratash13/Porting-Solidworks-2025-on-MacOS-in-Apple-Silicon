"""Reconstruct selected CADMetalGL bridge functions from the pinned release inputs."""
from pathlib import Path
import subprocess as sp
import tempfile

from . import image, source
from .catalog import FEX

REVISION = "72df1b5d59ec6d7e4e8eb0514c2f3779a8170321"
PATCHES = (
    "winemetalgl-4.1.0-cadmetalgl.patch", "cadmetalgl-gl4-realview-core.patch",
    "cadmetalgl-transient-memory.patch", "cadmetalgl-inline-geometry-shader.patch",
    "cadmetalgl-gpu-texture-clear.patch", "cadmetalgl-gpu-draw-count.patch",
    "cadmetalgl-window-shape-holes.patch", "cadmetalgl-swap-copy.patch", "cadmetalgl-choose-swap-copy.patch",
)
SCOPE = "src/wine/pe"
SYMBOLS = ("wglGetProcAddress", "wglGetCurrentContext", "find_proc_address", "extensions_string",
           "wglCreateContext", "wglDeleteContext", "wglMakeCurrent", "wglGetExtensionsStringARB")


def snapshot(checkout):
    with tempfile.TemporaryDirectory(prefix="api-cadmetalgl-") as work:
        tree = Path(work)
        listing = sp.check_output(["git","-C",checkout,"ls-tree","-r","--name-only",REVISION,SCOPE],
                                  text=True, timeout=30)
        for name in listing.splitlines():
            dest = tree / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(sp.check_output(["git","-C",checkout,"show",f"{REVISION}:{name}"], timeout=30))
        patches = []
        for name in PATCHES:
            path = FEX / "patches" / name
            if any(item.startswith(SCOPE+"/") for item in source.patch_paths(path)):
                sp.run(["git","apply","--include="+SCOPE+"/*",path], cwd=tree, check=True, timeout=30)
                patches.append({"path":name,"sha256":image.digest(path)})
        _source = source.Source(tree)
        functions = _source.functions(SCOPE)
        items = {}
        for name in SYMBOLS:
            items[name] = [{"path":path,"file_sha256":image.digest(tree/path),"line":line,
                            **source.analyze(params,clean,raw)}
                           for path,line,params,clean,raw in functions.get(name,[])]
        bridge = tree / SCOPE / "winemetalgl.c"
        text = bridge.read_text()
        # A specific source fact behind the independently measured WGL contract.
        resolver = next(iter(functions.get("find_proc_address", [])), None)
        order = None
        if resolver:
            _, start, _, body, raw = resolver
            loop, guard = body.find("wgl_procs"), body.find("!wglGetCurrentContext()")
            if loop >= 0 and guard >= 0:
                order = {"extension_dispatch_line": start+raw.count("\n",0,loop),
                         "context_guard_line": start+raw.count("\n",0,guard), "dispatch_precedes_guard": loop < guard}
        return {"source_revision":REVISION,"patches_in_scope":patches,"functions":items,"wgl_lookup_order":order,
                "bridge_sha256":image.digest(bridge),"bridge_lines":len(text.splitlines()),
                "scope":"release source reconstruction, binary/behavior verified separately"}
