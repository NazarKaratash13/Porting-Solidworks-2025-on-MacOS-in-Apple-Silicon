"""Predict a bounded DLL resolution chain from the captured artifacts."""
from functools import lru_cache
from pathlib import Path

from . import image, store


def metadata(db, key, default=None):
    import json
    row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


class Resolver:
    def __init__(self, db, cohort):
        self.db = db
        self.cohort = cohort

    @lru_cache(maxsize=16384)
    def providers(self, library, caller_path, machine):
        arch, system = ("i386", "syswow64") if machine == "x86" else ("aarch64", "system32")
        models = store.rows(self.db, "SELECT id,role,path,name,machine,sha256,builtin,error,warnings "
                                     "FROM image WHERE name=? ORDER BY path", (library,))
        local = [row for row in models if row["role"] == "cad"
                 and Path(row["path"]).parent == Path(caller_path).parent
                 and row["machine"] == machine]
        packaged_roles = [f"{self.cohort}:overlay{32 if machine == 'x86' else 64}:{library}"]
        if machine != "x86":
            packaged_roles.extend(f"{self.cohort}:{kind}:{library}" for kind in ("native", "pe"))
        package = [row for role in packaged_roles for row in models if row["role"] == role]
        installed = [row for row in models if row["role"] == "prefix:" + system and not row["builtin"]
                     and (row["machine"] == machine or row["machine"] in {"arm64ec", "arm64x"})]
        runtime = [row for row in models if row["role"] == "wine:" + arch]
        # Distinguish application-local candidates and inferred loader ordering. KnownDlls,
        # SxS, assembly redirects, registry overrides and the active prefix are runtime facts.
        if package and (local or installed):
            return package + local + installed
        return local + package + installed + runtime

    @lru_cache(maxsize=8192)
    def api_host(self, library, importer, machine):
        arch = "i386" if machine == "x86" else "aarch64"
        return self.db.execute(
            "SELECT host FROM apiset a JOIN image p ON p.id=a.image_id WHERE p.role=? "
            "AND contract=? AND alias IN (?, '') ORDER BY CASE WHEN alias=? THEN 0 ELSE 1 END LIMIT 1",
            ("wine:" + arch, library, importer, importer)).fetchone()

    @lru_cache(maxsize=1024)
    def side_by_side(self, library, symbol, machine):
        if library != "comctl32.dll":
            return []
        stems = {"x64": ("amd64_", "arm64_"), "arm64ec": ("amd64_", "arm64_"),
                 "arm64": ("arm64_",), "x86": ("x86_",)}.get(machine, ())
        ordinal = symbol.startswith("#") and symbol[1:].isdigit()
        field, value = ("ordinal",int(symbol[1:])) if ordinal else ("symbol",symbol)
        rows = store.rows(self.db, f"SELECT p.path,p.sha256,e.symbol,e.ordinal,e.rva FROM image p "
                          f"JOIN exp e ON e.image_id=p.id WHERE p.role='prefix:winsxs' AND p.name=? AND e.{field}=?",
                          (library,value))
        return [row for row in rows if Path(row["path"]).parent.name.startswith(stems)]

    @lru_cache(maxsize=65536)
    def resolve(self, library, symbol, caller_path, machine):
        chain, seen = [], set()
        for _ in range(24):
            if (library, symbol) in seen:
                return {"state": "forward-cycle", "chain": chain}
            seen.add((library, symbol))
            if library.startswith(("api-ms-", "ext-ms-")):
                host = self.api_host(library, Path(caller_path).name.casefold(), machine)
                if host is None or not host[0]:
                    return {"state": "unknown-api-set", "chain": [*chain, {"dll": library, "symbol": symbol}]}
                target = host[0]
                chain.append({"dll": library, "symbol": symbol, "apiset": target})
                library = target
            options = self.providers(library, caller_path, machine)
            if not options:
                return {"state": "no-catalog-provider", "chain": [*chain, {"dll": library, "symbol": symbol}]}
            row = options[0]
            alternatives = [item["path"] for item in options[1:] if not item["role"].startswith("wine:")]
            node = {"dll": library, "symbol": symbol, "provider": row.copy(), "alternatives": alternatives}
            chain.append(node)
            if row["error"]:
                return {"state": "provider-unreadable", "chain": chain}
            if alternatives:
                node["ambiguous"] = True
            if symbol.startswith("#") and symbol[1:].isdigit():
                expr, value = "ordinal", int(symbol[1:])
            else:
                expr, value = "symbol", symbol
            exported = self.db.execute(f"SELECT symbol,ordinal,rva,forward FROM exp WHERE image_id=? AND {expr}=?",
                                       (row["id"], value)).fetchone()
            if exported is None:
                context_options = self.side_by_side(library,symbol,machine)
                if context_options:
                    node["activation_context_candidates"] = context_options
                    return {"state": "activation-context-dependent", "chain": chain}
                uncertain = bool(row["warnings"] not in (None, "[]") or any(p.get("ambiguous") for p in chain))
                return {"state": "unknown-export" if uncertain else "missing-export", "chain": chain}
            node["export"] = dict(exported)
            if not exported["forward"]:
                return {"state": "export-present", "chain": chain}
            target = exported["forward"].rsplit(".", 1)
            if len(target) != 2 or not all(target):
                return {"state": "invalid-forward", "chain": chain}
            library, symbol = image.dll(target[0]), target[1]
        return {"state": "forward-limit", "chain": chain}
