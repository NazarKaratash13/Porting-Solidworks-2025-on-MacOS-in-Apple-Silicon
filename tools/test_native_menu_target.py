"""Exercise the actual post-patch WineMac dispatchers without Wine or the proprietary app.

Replay the release header patches into an empty temp repo, then compile their exact C
functions against counting Win32/CoreFoundation doubles. This tests routing and menu
message ordering, not macOS drawing, Win32 timing or the ABI of the complete driver.
"""
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import unittest

PATCHES = Path(__file__).resolve().parents[1] / "experiments/native-arm64-fex/ui-lab/CADNativeUI"
HEADER = "dlls/winemac.drv/native_menu.h"

PREAMBLE = r"""
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
typedef uintptr_t HWND, HMENU, UINT_PTR, WPARAM, LPARAM, DWORD_PTR;
typedef uint64_t UINT64;
typedef unsigned short WCHAR, UniChar;
typedef int BOOL, CFIndex;
typedef struct {uintptr_t dwData; size_t cbData; void *lpData;} COPYDATASTRUCT;
struct native_menu_command_event {unsigned command; const char *request; UINT64 document, bar;};
typedef struct {struct native_menu_command_event native_menu_command;} macdrv_event;
typedef struct {struct {UINT64 menu, bar; int position, begin; void *items;} native_menu;} macdrv_query;
enum {FALSE, WM_INITMENU, WM_INITMENUPOPUP, WM_UNINITMENUPOPUP, WM_MENUSELECT, WM_COMMAND, WM_COPYDATA,
      WS_DISABLED, GWL_STYLE, NATIVE_MENU_MAX_ITEMS, SMTO_ABORTIFHUNG};
#define MAKELPARAM(a,b) ((a) | ((unsigned)(b)<<16))
#define MAKEWPARAM(a,b) MAKELPARAM(a,b)
#define TRACE(...) ((void)0)
#define WARN(...) ((void)0)
#define CFRangeMake(a,b) (b)
static HWND native_menu_hwnd = 1;
static HMENU native_menu_handle = 11, attached = 11;
static unsigned disabled, enabled = 1, activated, submitted, copied, n, logmsg[12], last_id;
static int native_menu_enabled(void) {return enabled;}
static int NtUserGetWindowLongW(HWND h, int k) {(void)h; (void)k; return disabled ? WS_DISABLED : 0;}
static HMENU native_menu_of(HWND h) {return h == 1 ? attached : 0;}
static int native_menu_count(HMENU m) {return m == 22 ? 2 : -1;}
static int NtUserIsWindow(HWND h) {return h == 1;}
static void send_message(HWND h, unsigned m, WPARAM w, LPARAM l) {(void)h;(void)w;(void)l; logmsg[n++] = m;}
static void *native_menu_items(HMENU m, int d, int *b) {(void)m;(void)d;(void)b;return &n;}
static void native_documents_activate(HWND h, HWND d) {(void)h;(void)d;activated++;}
static void NtUserPostMessage(HWND h, unsigned m, WPARAM w, LPARAM l) {(void)h;(void)m;(void)l;submitted++;last_id=w;}
static HWND native_menu_bridge(void) {return 3;}
static CFIndex CFStringGetLength(const char *s) {return (CFIndex)strlen(s);}
static void CFStringGetCharacters(const char *s, int len, UniChar *out) {for(int i=0;i<len;i++) out[i]=s[i];}
static BOOL send_message_timeout(HWND h,int m,WPARAM w,LPARAM l,int f,int ms,DWORD_PTR *r) {
 (void)h;(void)m;(void)w;(void)l;(void)f;(void)ms;copied++;*r=1;return 1;
}
"""
CASES = r"""
#define CHECK(x) do {if (!(x)) {fprintf(stderr,"failed at %d: %s\n",__LINE__,#x);return 1;}} while(0)
int main(void) {
 macdrv_event e = {.native_menu_command={.command=71,.bar=11}};
 macdrv_query q = {.native_menu={.bar=11,.menu=22,.begin=1}};
 if (getenv("CADNATIVEUI_MENU_GUARD")) { /* switched off: as before the patch */
  disabled=1; attached=44; q.native_menu.bar=10; e.native_menu_command.bar=10;
  CHECK(query_native_menu(1,&q) && n==4);
  macdrv_native_menu_command(1,&e); CHECK(submitted==1 && last_id==71);
  macdrv_native_menu_command(9,&e); CHECK(submitted==1);
  return 0;
 }
 CHECK(query_native_menu(1,&q) && q.native_menu.items && n==4);
 CHECK(logmsg[0]==WM_INITMENU && logmsg[1]==WM_INITMENUPOPUP &&
       logmsg[2]==WM_UNINITMENUPOPUP && logmsg[3]==WM_MENUSELECT);
 macdrv_native_menu_command(1,&e); CHECK(submitted==1 && last_id==71);
 disabled=1; n=0;
 CHECK(!query_native_menu(1,&q) && n==0);
 macdrv_native_menu_command(1,&e); CHECK(submitted==1);
 e.native_menu_command.request="17\n1\n0"; /* real panel reply must not be discarded */
 macdrv_native_menu_command(1,&e); CHECK(copied==1 && submitted==1);
 e.native_menu_command.request=NULL; e.native_menu_command.document=99;
 macdrv_native_menu_command(1,&e); CHECK(activated==1 && submitted==1);
 e.native_menu_command.document=0; disabled=0;
 attached=44; /* menu changed in Win32 before the next WineMac poll */
 CHECK(!query_native_menu(1,&q) && n==0); macdrv_native_menu_command(1,&e); CHECK(submitted==1);
 attached=11; q.native_menu.bar=10; e.native_menu_command.bar=10;
 CHECK(!query_native_menu(1,&q) && n==0); macdrv_native_menu_command(1,&e); CHECK(submitted==1);
 q.native_menu.bar=11; e.native_menu_command.bar=11;
 CHECK(!query_native_menu(9,&q) && n==0); macdrv_native_menu_command(9,&e); CHECK(submitted==1);
 enabled=0; CHECK(!query_native_menu(1,&q) && n==0); macdrv_native_menu_command(1,&e); CHECK(submitted==1);
 enabled=1; macdrv_native_menu_command(1,&e); CHECK(submitted==2);
 return 0;
}
"""


def function(src, name):
    hits = [i for i in range(len(src)) if src.startswith(name + "(", i) and
            "static " in src[src.rfind("\n", 0, i)+1:i]]
    if len(hits) != 1:
        raise ValueError(f"{name}: expected one static function, found {len(hits)}")
    a = src.rfind("\n", 0, hits[0]) + 1
    # In the Wine source a function's closing brace is at column zero.
    return src[a:src.index("\n}", hits[0])+2]


def compile_fixture(root, candidate=True, guard=None):
    sp.run(["git","init","-q",str(root)],check=True)
    names = ["winemac-native-menu", "winemac-native-menu-close", "winemac-documents"]
    if candidate:
        names.append("winemac-native-menu-target")
    for name in names:
        sp.run(["git","apply","--include="+HEADER, PATCHES/(name+".patch")],cwd=root,check=True)
    src = (root/HEADER).read_text()
    functions = ["query_native_menu","macdrv_native_menu_command"]
    if candidate:
        functions[:0] = ["native_menu_guard", "native_menu_accepts_input"]
    (root/"driver.c").write_text(PREAMBLE + "\n".join(function(src,f) for f in functions) + CASES)
    sp.run(["cc","-Wall","-Wextra","-std=c11","-o","fixture","driver.c"],cwd=root,check=True)
    env = {k: v for k, v in os.environ.items() if k != "CADNATIVEUI_MENU_GUARD"}
    if guard is not None:
        env["CADNATIVEUI_MENU_GUARD"] = guard
    return sp.run([root/"fixture"],cwd=root,env=env,text=True,capture_output=True)


@unittest.skipUnless(shutil.which("cc") and shutil.which("git"), "requires a C compiler and git")
class NativeMenuTarget(unittest.TestCase):
    def test_driver_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = compile_fixture(Path(tmp))
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_guard_switched_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = compile_fixture(Path(tmp), guard="0")
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_old_code_fails_modal_oracle(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = compile_fixture(Path(tmp), candidate=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("!query_native_menu(1,&q) && n==0", result.stderr)


if __name__ == "__main__":
    unittest.main()
