"""Sizing the SOLIDWORKS main window by its edges: the rules of win32u-solidworks-frame-edges.patch.

The pure functions are taken out of the patch itself and compiled here, so a rebase onto a new Wine
that changes them is noticed without a Mac.  ui-lab/CADNativeUI/frame_edges_test.c checks the whole
path (pointer, SC_SIZE loop, window size) in a real Wine.
"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

PORT = Path(__file__).resolve().parents[1] / "experiments/native-arm64-fex"
UI = PORT / "ui-lab/CADNativeUI"
PATCH = UI / "win32u-solidworks-frame-edges.patch"

STUBS = r"""
#include <assert.h>
typedef int INT, BOOL; typedef unsigned int UINT, DWORD;
typedef struct { int left, top, right, bottom; } RECT;
typedef struct { int x, y; } POINT;
enum { HTNOWHERE = 0, HTLEFT = 10, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT, HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT };
#define WS_CHILD       0x40000000u
#define WS_MINIMIZE    0x20000000u
#define WS_VISIBLE     0x10000000u
#define WS_DISABLED    0x08000000u
#define WS_MAXIMIZE    0x01000000u
#define WS_CAPTION     0x00c00000u
#define WS_DLGFRAME    0x00400000u
#define WS_SYSMENU     0x00080000u
#define WS_THICKFRAME  0x00040000u
#define WS_MAXIMIZEBOX 0x00010000u
#define WS_EX_TOOLWINDOW 0x00000080u
#define WS_EX_MDICHILD   0x00000040u
#define WS_EX_LAYERED    0x00080000u
#define WS_EX_NOACTIVATE 0x08000000u
static int muldiv(int a, int b, int c) { return (a * b + c / 2) / c; }
"""

TEST = r"""
static int hit(int x, int y, UINT dpi)
{
    RECT r = { -200, 50, 1000, 850 };
    POINT p = { x, y };
    return frame_edge_hittest(&r, p, FRAME_EDGE_BAND, dpi);
}
int main(void)
{
    const DWORD main_window = 0x148f8000;  /* the restored SOLIDWORKS 2025 frame, measured */
    RECT tiny = { 0, 0, 40, 400 };
    POINT p = { 1, 200 };
    UINT dpi;

    for (dpi = 96; dpi <= 288; dpi += 48)
    {
        int band = 7 * dpi / 96, corner = 28 * dpi / 96, x, y;
        for (x = -210; x < 1010; x++) for (y = 40; y < 860; y++)
        {
            int inside = x >= -200 && x < 1000 && y >= 50 && y < 850;
            int l = x < -200 + corner, r = x >= 1000 - corner, t = y < 50 + corner, b = y >= 850 - corner;
            int edge = x < -200 + band || x >= 1000 - band || y < 50 + band || y >= 850 - band;
            int expect = !inside || !edge ? HTNOWHERE
                       : t && l ? HTTOPLEFT : t && r ? HTTOPRIGHT : b && l ? HTBOTTOMLEFT : b && r ? HTBOTTOMRIGHT
                       : t ? HTTOP : b ? HTBOTTOM : l ? HTLEFT : HTRIGHT;
            /* muldiv rounds half a pixel up at 144 and 240 DPI: skip the row where the two differ */
            if (dpi % 96 && (x == -200 + band || x == 999 - band || y == 50 + band || y == 849 - band)) continue;
            assert(hit(x, y, dpi) == expect);
        }
    }
    assert(hit(-200, 50, 192) == HTTOPLEFT && hit(999, 849, 192) == HTBOTTOMRIGHT);
    assert(hit(-187, 400, 192) == HTLEFT && hit(-186, 400, 192) == HTNOWHERE);
    assert(frame_edge_hittest(&tiny, p, FRAME_EDGE_BAND, 96) == HTNOWHERE);

    assert(is_sizable_custom_frame(main_window, 0));
    assert(!is_sizable_custom_frame(main_window | WS_MAXIMIZE, 0));
    assert(!is_sizable_custom_frame(main_window | WS_MINIMIZE, 0));
    assert(!is_sizable_custom_frame(main_window | WS_DISABLED, 0));   /* a modal dialog is open */
    assert(!is_sizable_custom_frame(main_window | WS_CHILD, 0));      /* document windows */
    assert(!is_sizable_custom_frame(main_window | WS_CAPTION, 0));    /* has the frame of macOS */
    assert(!is_sizable_custom_frame(main_window & ~WS_THICKFRAME, 0));  /* fixed size */
    assert(!is_sizable_custom_frame(main_window & ~WS_MAXIMIZEBOX, 0));
    assert(!is_sizable_custom_frame(main_window & ~WS_VISIBLE, 0));
    assert(!is_sizable_custom_frame(main_window, WS_EX_TOOLWINDOW));
    assert(!is_sizable_custom_frame(main_window, WS_EX_NOACTIVATE));
    assert(!is_sizable_custom_frame(main_window, WS_EX_LAYERED));

    assert(is_sizable_document(0x56cf8000, WS_EX_MDICHILD));
    assert(!is_sizable_document(0x56cf8000, 0));                      /* any other child window */
    assert(!is_sizable_document(0x56cf8000 | WS_MAXIMIZE, WS_EX_MDICHILD));
    assert(!is_sizable_document(0x56cf8000 | WS_MINIMIZE, WS_EX_MDICHILD));
    assert(!is_sizable_document(0x56cf8000 & ~WS_THICKFRAME, WS_EX_MDICHILD));
    return 0;
}
"""


def added_lines():
    return "\n".join(line[1:] for line in PATCH.read_text().splitlines()
                     if line.startswith("+") and not line.startswith("+++"))


def function(source, name):
    found = re.search(rf"^(?:static )?\w+ {name}\(.*?^}}$", source, re.M | re.S)
    if not found:
        raise AssertionError(f"{name} is not in {PATCH.name}")
    return found[0]


class FrameEdgeTests(unittest.TestCase):
    def test_edges_corners_and_windows_left_alone(self):
        compiler = shutil.which("cc")
        if not compiler:
            self.skipTest("no C compiler")
        source = added_lines()
        defines = "\n".join(line for line in source.splitlines() if line.startswith("#define FRAME_EDGE_"))
        code = "\n".join([STUBS, defines, function(source, "frame_edge_hittest"),
                          function(source, "is_sizable_custom_frame"),
                          function(source, "is_sizable_document"), TEST])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "edges.c"
            path.write_text(code)
            subprocess.run([compiler, "-std=c11", "-O1", "-Wall", "-Werror", "-UNDEBUG", path, "-o", path.with_suffix("")],
                           check=True)
            subprocess.run([path.with_suffix("")], check=True)

    def test_opt_in_and_order_of_the_checks(self):
        source = added_lines()
        body = function(source, "frame_edge_from_point")
        self.assertLess(body.index("if (!enabled"), body.index("NtUserGetAncestor"))
        self.assertIn("MK_LBUTTON | MK_RBUTTON | MK_MBUTTON", body)
        # The hook stands in the branch without mouse capture, after the window was found.
        patch = PATCH.read_text()
        self.assertRegex(patch, r"(?s)window_from_point\( next.*\+ +if \(\(frame = frame_edge_from_point")

    def test_sized_window_keeps_the_capture(self):
        source = added_lines()
        body = function(source, "keep_size_capture")
        self.assertLess(body.index("VK_LBUTTON"), body.index("set_capture_window"))
        self.assertLess(body.index("is_window_enabled"), body.index("set_capture_window"))
        # Set only for SC_SIZE with the variable, and cleared before the loop's own release.
        patch = PATCH.read_text()
        self.assertRegex(patch, r"\+ +if \(syscommand == SC_SIZE && frame_edges_enabled\(\)\) sized_window = hwnd;")
        self.assertRegex(patch, r"\+ +if \(sized_window && !get_capture\(\)\) keep_size_capture\(\);\n +if \(!NtUserGetMessage")
        self.assertRegex(patch, r"\+ +sized_window = 0;\n +set_capture_window\( 0, GUI_INMOVESIZE")
        self.assertRegex(patch, r"\+ +if \(keep_size_capture\(\)\) return TRUE;[^\n]*\n +return set_capture_window\( 0, 0, &previous \)")

    def test_patch_is_built_and_switched_on(self):
        self.assertIn(f'"{PATCH.name}"', (UI / "build_win32u.py").read_text())
        launcher = (PORT / "launch.py").read_text()
        self.assertRegex(launcher, r'cfg\.get\("frame_edges", True\):\s+process_env\["CADNATIVEUI_FRAME_EDGES"\] = "1"')


if __name__ == "__main__":
    unittest.main()
