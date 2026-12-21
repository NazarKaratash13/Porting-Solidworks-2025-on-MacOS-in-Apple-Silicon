"""Synthetic diagnostics and compiler planning. No Wine, licensed input or network."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.compat_lab import explorer, wine_doctor as doctor, wine_signals
from tools.compat_lab.capture import retina_frame
from tools.profile_aot import select


def window(hwnd, parent=0, ident=1):
    return {"kind": "window", "pid": 42, "class": "Button" if parent else "#32770",
            "label": "private label", "hwnd": hwnd, "parent": parent, "id": ident,
            "visible": 1, "enabled": 1, "style": 0, "rect": [0, 0, 100, 30], "clip": [0, 0, 100, 30]}


class Doctor(unittest.TestCase):
    def test_expired_popup_is_evidence_not_a_crash(self):
        log = self.save(["663117.925:02dc:02e0:warn:menu:sw_expired_menu CADNativeUI skipped expired popup 0x130c5e during paired menu walk",
                         "0024:warn:menu:grab_menu_ptr invalid menu handle=0x10022"])
        self.assertEqual(wine_signals.scan(log)["signals"], {"expired_popup": 1})

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def save(self, lines, name="log"):
        p = self.root / name
        p.write_text("\n".join(l if isinstance(l, str) else json.dumps(l) for l in lines) + "\n")
        return p

    def snapshot(self, name, rows, **fields):
        return self.save(rows + [dict({"kind": "complete", "windows": len(rows), "menus": 0, "truncated": 0},
                                      **fields)], name)

    def test_session_no_raw_paths_or_message(self):
        p = self.save([r'0280:err:module:import_dll Library example.dll (needed by L"C:\secret\abc") not found',
                       "wine: Unhandled page fault on execute access to 0000000000000000",
                       "0130:err:listview:LISTVIEW_WindowProc unknown msg 109d, wp 0, lp 0"])
        r = wine_signals.scan(p)
        self.assertEqual(r["signals"], {"missing_dll": 1, "unhandled": 1, "execute_fault": 1, "listview_groups": 1})
        self.assertNotIn("secret", json.dumps(r))

    def test_retina_dimensions_and_non_client_borders(self):
        frame = [-10, 0, 463, 687]
        self.assertTrue(retina_frame((946, 1374), frame, guest=[0, 0, 955, 1378], dpi=192))
        self.assertFalse(retina_frame((473, 687), frame))
        self.assertFalse(retina_frame((946, 687), frame))
        self.assertFalse(retina_frame((946, 1374), frame, guest=[0, 0, 473, 687]))
        self.assertFalse(retina_frame((946, 1374), frame, dpi=96))
        self.assertFalse(retina_frame((946, 1374), [0, 0, 473, float("nan")]))

    def test_retina_registry_ignores_unrelated_settings(self):
        rows = [r"[Software\\Wine\\Mac Driver] 1", '"RetinaMode"="y"',
                r"[Software\\Wine\\Fonts]", '"LogPixels"=dword:000000c0',
                r"[Control Panel\\Desktop]", '"LogPixels"=dword:000000c0',
                r"[Different\\Application]", '"LogPixels"=dword:00000060']
        self.assertEqual(doctor.retina_settings(self.save(rows)),
                         {"desktop_dpi": 192, "font_dpi": 192, "retina": True})
        with self.assertRaises(ValueError):
            doctor.retina_settings(self.save(rows + rows))

    def test_dib_is_correlated_to_matching_thread_and_return(self):
        prefix = "123.567:0008:0010:"
        p = self.save([prefix+"Call gdi32.CreateDIBSection(0123,400,0,500,0,0) ret=1337",
                       prefix+"warn:bitmap:is_valid_dib_format cad-dib-invalid width=0 height=46 planes=1 bpp=32 compression=0",
                       "123.567:0008:0012:Ret  gdi32.CreateDIBSection() retval=00000000 ret=1337",
                       prefix+"Ret  gdi32.CreateDIBSection() retval=00000000 ret=1337",
                       prefix+"Call gdi32.SelectObject(000a,0000) ret=2345",
                       prefix+"Ret  gdi32.SelectObject() retval=0000 ret=2345",
                       prefix+"trace:bitblt:NtGdiAlphaBlend src 0xa log=0,0 0x46 phys=0,0"])
        r = wine_signals.scan(p, pid=8)
        self.assertEqual(r["signals"], {"invalid_bitmap": 1, "dib_failed": 1, "empty_blend_after_dib": 1})
        self.assertEqual(r["examples"]["dib_failed"][0]["width"], 0)
        self.assertFalse(wine_signals.scan(p, pid=9)["signals"])

    def test_desktop_dc_must_be_observed_and_not_released(self):
        blt = ["Call gdi32.BitBlt(1,0,0,10,10,a,0,0,cc0020) ret=88",
               "Ret  gdi32.BitBlt() retval=0 ret=88"]
        lines = ["Call user32.GetWindowDC(0) ret=11", "Ret  user32.GetWindowDC() retval=a ret=11",
                 *blt, "Call user32.ReleaseDC(0,a) ret=12", "Ret  user32.ReleaseDC() retval=1 ret=12", *blt]
        r = wine_signals.scan(self.save(["0020:0030:" + l for l in lines]))
        self.assertEqual(r["signals"], {"desktop_blt_failed": 1, "blt_failed": 1})
        self.assertEqual(r["examples"]["desktop_blt_failed"][0]["width"], 16)

    def test_line_and_file_limits(self):
        p = self.save(["X"*70000, "wine: Unhandled exception"])
        self.assertEqual(wine_signals.scan(p)["oversize"], 1)
        self.assertTrue(wine_signals.scan(p, budget=1024)["truncated"])

    def test_truncation_or_mismatched_counts_never_prove_absence(self):
        for changes in ({"truncated": 1}, {"windows": 2}, {"menus": 4}):
            p = self.snapshot("bad", [window(4)], **changes)
            with self.assertRaises(ValueError):
                doctor.windows(p)
            with patch.object(explorer.sp, "run") as process:
                process.return_value.stdout = p.read_bytes()
                with self.assertRaises(RuntimeError):
                    explorer.snapshot("wine", {}, 42, self.root / "copy")

    def test_relocated_handles_and_volatile_ids(self):
        p = self.snapshot("a", [window(1), window(2, 1, 200000)])
        q = self.snapshot("b", [window(3), window(4, 3, 300000)])
        self.assertEqual(doctor.compare_windows(p, q)["changes"], [])

    def test_compare_unique_controls(self):
        p = self.snapshot("a", [window(1), window(2, 1)])
        for updates, expected in [({"visible": 0}, "hidden"), ({"label": ""}, "label_lost"),
                                  ({"enabled": 0}, "disabled"), ({"rect": [0]*4}, "empty_rect"),
                                  ({"clip": [0]*4}, "clipped")]:
            q = self.snapshot("b", [window(3), dict(window(9, 3), **updates)])
            result = doctor.compare_windows(p, q)
            self.assertEqual(result["changes"][0]["state"], expected)
            self.assertNotIn("private label", json.dumps(result))
        q = self.snapshot("b", [window(3)])
        self.assertEqual(doctor.compare_windows(p, q)["changes"][0]["state"], "absent")
        q = self.snapshot("b", [window(3), window(8, 3), window(9, 3)])
        self.assertFalse(doctor.compare_windows(p, q)["changes"])

    def test_panel_identity_and_ambiguous_match(self):
        main = dict(window(1), rect=[0, 0, 1000, 800])
        panel = dict(window(3), rect=[20, 20, 420, 320])
        cocoa = {"windows": [{"id": 8, "bounds": [0, 0, 500, 400], "layer": 0},
                             {"id": 7, "bounds": [10, 10, 210, 160], "layer": 0}]}
        self.assertEqual(explorer.panel_target([main], [main, panel], cocoa), 7)
        cocoa["windows"].append(dict(cocoa["windows"][1], id=6))
        self.assertIsNone(explorer.panel_target([main], [main, panel], cocoa))

    def test_missing_caption_is_only_a_signal(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow unavailable")
        image = Image.new("L", (100, 30), 245)
        rows = [window(1), window(2, 1)]
        self.assertEqual(doctor.caption_probe(rows, image, 1)["flat_ids"], [1])
        image.putpixel((50, 15), 10)
        self.assertFalse(doctor.caption_probe(rows, image, 1)["flat_ids"])
        rows[1]["style"] = 11  # BS_OWNERDRAW
        self.assertEqual(doctor.caption_probe(rows, image, 1)["status"], "INCONCLUSIVE")

    def test_explorer_rejects_non_retina_guest_even_on_a_2x_host(self):
        tool = self.save(["dummy"])
        frame = {"pid": 17, "id": 8, "bounds": [0, 0, 500, 400], "layer": 0}
        cocoa = {"pid": 17, "windows": [frame]}
        root = dict(window(3), rect=[0, 0, 1000, 800])
        with patch.object(explorer.sp, "run") as process, patch.object(explorer, "png_pixels", return_value=(1000, 800)):
            process.return_value.returncode = 0
            process.return_value.stdout = json.dumps(frame)
            for dpi in (None, 96, 192):
                result = explorer.record_frame(tool, 17, tool, 8, rows=[dict(root, dpi=dpi)], native=cocoa)
                self.assertEqual(result["status"], "OBSERVED" if dpi == 192 else "UNAVAILABLE")

    def test_ticks_no_frequency_guess_and_no_zero_division(self):
        entry = {"event": "end", "phase": "open", "wall_ms": 800,
                 "fex": {"disk_hits": 0, "disk_misses": 0, "compile_ticks": 24000}}
        p = self.save([entry])
        row, = doctor.timings(p, None)
        self.assertNotIn("hit_pct", row)
        self.assertNotIn("compile_sum_ms", row)
        entry["fex"].update(disk_hits=3, disk_misses=9)
        row, = doctor.timings(self.save([entry]), 24000000)
        self.assertEqual((row["hit_pct"], row["compile_sum_ms"]), (25, 1))

    def test_exit_signal_does_not_imply_a_crash(self):
        self.assertIn("неизвестно", doctor.shutdown({"exit": -9})[1])
        marks = [{"phase": name, "monotonic_ns": ns} for name, ns in
                 [("exit-requested", 100), ("exit-returned", 11000100), ("launcher-timeout", 53000000100)]]
        times, note = doctor.shutdown({"exit": -9, "marks": marks})
        self.assertEqual(times, {"exit-returned": 11, "launcher-timeout": 53000})
        self.assertIn("ExitApp вернул", note)
        self.assertIn("SIGKILL", note)

    def test_bridge_report_preserves_interruption_without_exposing_handles(self):
        self.save([{"status": "FAILED", "exit": -9, "source_intact": True,
                    "discarded_matches": 0, "identity": {"package_version": "test"}}], "session.json")
        self.save(["DIAG tick=1 COM_BEGIN seq=3 depth=1 thread=7 closing=0 method=GetMenu object=0xdead flags=1",
                   "DIAG tick=2 EVENT_BEGIN id=3 depth=1 thread=7 closing=0",
                   "DIAG tick=2 DestroyNotify", "DIAG tick=2 EVENT_END id=3 depth=1 thread=7 closing=1",
                   "DIAG tick=3 COM_END seq=3 depth=1 thread=7 closing=1 hr=00000000",
                   "DIAG tick=4 UNADVISE_BEGIN depth=0 thread=7 closing=1"], "bridge.log")
        parser = argparse.ArgumentParser()
        doctor.configure(parser)
        data = doctor.report(parser.parse_args(["--out", str(self.root / "out"), "--bridge", str(self.root)]))
        trace, = data["bridge"]["runs"]
        self.assertEqual((data["status"], trace["at_destroy"], trace["pending"], trace["unadvise_pending"]),
                         ("ALERT", ["GetMenu"], [], 1))
        self.assertNotIn("0xdead", doctor.html(data))

    def test_reports_escape_and_do_not_overwrite(self):
        parser = argparse.ArgumentParser()
        doctor.configure(parser)
        path = self.save([{"event": "end", "phase": "<script>", "wall_ms": 100}])
        args = parser.parse_args(["--out", str(self.root / "report"), "--timings", str(path)])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(doctor.run(args), 0)
        self.assertNotIn("<script>", (args.out / "index.html").read_text())
        with self.assertRaises(ValueError):
            doctor.run(args)

    def test_profile_only_exact_paths_and_unambiguous_guest_rvas(self):
        samples = {("unknown", i): i for i in range(1, 6)}
        def mapped(name, rva):
            return {"mapping": "guest_location", "guest_module": name, "guest_rva": rva}
        target = r"C:\test\model.dll"
        locations = {1: mapped(target, "0x45"), 2: mapped(target, "0x32"),
                     3: mapped("\\??\\" + target.upper(), "0x32"), 4: {"mapping": "ambiguous"},
                     5: mapped(r"C:\else\model.dll", "0x32")}
        result = select(samples, locations, target, 2, 10)
        self.assertEqual(result["blocks"], {"32": 5})
        self.assertEqual(result["ambiguous_all_modules"], 4)
        self.assertEqual(select(samples, locations, target, 6, 10)["blocks"], {})
