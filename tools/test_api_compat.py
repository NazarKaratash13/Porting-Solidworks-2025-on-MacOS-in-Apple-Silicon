"""Contract tests for the compatibility analyzer, independent of the licensed installation."""
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest

from api_compat import audit, image, source, store, trace
from api_compat.resolve import Resolver


class SourceAuditorTests(unittest.TestCase):
    def test_explicit_stubs_and_conditional_retains_uncertainty(self):
        c = """
HRESULT WINAPI empty(void) { TRACE("no behaviour"); }
HRESULT WINAPI lack(int flags) { if (flags) return E_NOTIMPL; return S_OK; }
HRESULT WINAPI warning(int flags) { FIXME("inspect"); return other(flags); }
void WINAPI render(void) { assert( 0 ); }
int WINAPI zero_without_context(void) { return 0; }
"""
        found = source.bodies(c)
        results = {}
        for name, candidates in found.items():
            results[name] = audit.classify("x.dll", "export-present", {"bodies": [
                source.analyze(params, clean, raw) for _, params, clean, raw in candidates]}, name)[0]
        self.assertEqual(results, {"empty": "STUB", "lack": "PARTIAL", "warning": "IMPLEMENTED_UNVERIFIED",
                                   "render": "STUB", "zero_without_context": "IMPLEMENTED_UNVERIFIED"})

    def test_abi_candidate_and_ordinal_alias(self):
        spec = source.parse_spec("345 stdcall -noname handle(ptr long) entry\n")
        self.assertEqual(spec["#345"][0]["handler"], "entry")
        self.assertEqual(spec["#345"][0]["ordinal"], 345)
        report = source.analyze("void *handle, float n", "consume(handle, n);", "consume(handle, n);")
        self.assertEqual(source.abi_leads(spec["#345"], report)[0]["parameter"], 2)

    def test_api_set_namespace_preserves_alias_and_rejects_bad_range(self):
        blob = bytearray(256)
        struct.pack_into("<7I", blob, 0, 6, 256, 0, 1, 28, 0, 0)
        strings = [s.encode("utf-16-le") for s in ("api-ms-test", "special.dll", "host.dll")]
        for offset, text in zip((96, 128, 160), strings):
            blob[offset:offset+len(text)] = text
        struct.pack_into("<6I", blob, 28, 0, 96, len(strings[0]), 0, 52, 1)
        struct.pack_into("<5I", blob, 52, 0, 128, len(strings[1]), 160, len(strings[2]))
        obj = SimpleNamespace(sections=[SimpleNamespace(Name=b".apiset\0", get_data=lambda: bytes(blob))])
        self.assertEqual(image.api_sets(obj), [("api-ms-test.dll", "special.dll", "host.dll")])
        struct.pack_into("<I", blob, 68, 0x9000)
        with self.assertRaises(ValueError):
            image.api_sets(obj)


class IndexTests(unittest.TestCase):
    def test_forwarders_and_missing_provider_are_distinct(self):
        with tempfile.TemporaryDirectory() as work, store.create(Path(work) / "index") as db:
            def dll(name):
                return db.execute("INSERT INTO image(role,path,name,machine,builtin,warnings) VALUES (?,?,?,?,?,?)",
                                  ("wine:aarch64", name, name, "arm64", 1, "[]")).lastrowid
            an, bn, apiset = [dll(name) for name in ("a.dll","b.dll","apisetschema.dll")]
            db.execute("INSERT INTO apiset VALUES (?,?,?,?)", (apiset,"api-ms-test.dll","","a.dll"))
            db.execute("INSERT INTO exp VALUES (?,?,?,?,?)", (an,"Forward",23,200,"b.#7"))
            db.execute("INSERT INTO exp VALUES (?,?,?,?,?)", (bn,None,7,300,None))
            resolve = Resolver(db,"stock")
            hit = resolve.resolve("api-ms-test.dll","Forward","tool.exe","x64")
            self.assertEqual(hit["state"], "export-present")
            self.assertEqual(hit["chain"][-1]["export"]["ordinal"], 7)
            self.assertEqual(resolve.resolve("a.dll","Other","tool.exe","x64")["state"], "missing-export")
            self.assertEqual(resolve.resolve("absent.dll","Other","tool.exe","x64")["state"], "no-catalog-provider")

    def test_common_controls_ordinal_is_context_dependent(self):
        with tempfile.TemporaryDirectory() as work, store.create(Path(work) / "index") as db:
            db.execute("INSERT INTO image(role,path,name,machine,builtin,warnings) VALUES (?,?,?,?,?,?)",
                       ("wine:aarch64","sys/comctl32.dll","comctl32.dll","arm64",1,"[]"))
            alternative = db.execute(
                "INSERT INTO image(role,path,name,machine,builtin,warnings) VALUES (?,?,?,?,?,?)",
                ("prefix:winsxs","winsxs/amd64_microsoft.windows.common-controls/comctl32.dll",
                 "comctl32.dll","x64",0,"[]")).lastrowid
            db.execute("INSERT INTO exp VALUES (?,?,?,?,?)", (alternative,None,380,500,None))
            hit = Resolver(db,"stock").resolve("comctl32.dll","#380","tool.exe","x64")
            self.assertEqual(hit["state"], "activation-context-dependent")
            self.assertEqual(audit.classify("comctl32.dll",hit["state"],{},"#380")[0], "PARTIAL")

    def test_trace_scopes_redaction_and_pairing_by_process_and_thread(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            log = root / "trace.log"
            log.write_text('100.001:0020:0030:Call kernel32.GetProcAddress(00001000,"secret") ret=10002000\n'
                           '100.003:0020:0030:Ret  kernel32.GetProcAddress() retval=0000 ret=10002000\n'
                           '100.004:0020:0031:Call kernel32.GetProcAddress(00001000,0159) ret=10002001\n'
                           '100.005:0020:0030:Call kernel32.Sleep(0) ret=0000\n'
                           '100.006:0020:0030:trace:macdrv:WindowPosChanged hwnd 0000000000010092\n')
            with store.create(root / "index") as db:
                report = trace.ingest(db, log, "fixture", ["kernel32!GetProcAddress"], "0030", origin="fixture")
                self.assertEqual(report["events"], {"call":1,"return":1,"window-layer":1})
                data = trace.events(db, report["run"])
                self.assertIsNone(data[0]["detail"]["arguments"][1]["value"])
                self.assertAlmostEqual(data[1]["detail"]["elapsed_seconds"], 0.002)
                self.assertEqual(data[2]["detail"]["hwnd"], 0x10092)
            self.assertEqual((root / "index").stat().st_mode & 0o777, 0o600)

    def test_catalogue_protects_existing_index_and_preserves_partial_failure(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            index = root / "index"
            with self.assertRaises(RuntimeError):
                with store.create(index):
                    raise RuntimeError("interrupt")
            self.assertFalse(index.exists())
            with store.create(index):
                pass
            with self.assertRaises(ValueError):
                with store.create(index):
                    pass
