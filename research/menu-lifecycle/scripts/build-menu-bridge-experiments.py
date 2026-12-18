from pathlib import Path
import hashlib,json,shutil,subprocess
root=Path.cwd()
source=(root/'experiments/native-arm64-fex/ui-lab/CADNativeUI/cadnativeui_bridge.c').read_text()
old='''    else if (id == event_destroy)
        closing = TRUE; /* follow_window() does the rest: see leave_events() */'''
new='''    else if (id == event_destroy)
    {
        fprintf(stderr, "DIAG tick=%llu DestroyNotify\\n", (unsigned long long)GetTickCount64()); fflush(stderr);
        closing = TRUE; /* follow_window() does the rest: see leave_events() */
    }'''
assert source.count(old)==1
source=source.replace(old,new)
old='''    if (get_long(frame, L"GetMenu", DISPATCH_METHOD, &menu) && menu != published_menu &&
        SetPropW(frame_hwnd, property_name, (HANDLE)(ULONG_PTR)(DWORD)menu))'''
new='''    fprintf(stderr, "DIAG tick=%llu GetMenu begin closing=%d\\n", (unsigned long long)GetTickCount64(), closing); fflush(stderr);
    BOOL got_menu = get_long(frame, L"GetMenu", DISPATCH_METHOD, &menu);
    fprintf(stderr, "DIAG tick=%llu GetMenu end success=%d closing=%d\\n", (unsigned long long)GetTickCount64(), got_menu, closing); fflush(stderr);
    if (got_menu && menu != published_menu &&
        SetPropW(frame_hwnd, property_name, (HANDLE)(ULONG_PTR)(DWORD)menu))'''
assert source.count(old)==1
source=source.replace(old,new)
needle='''    if (!IsWindow(frame_hwnd)) return FALSE;
    if (!IsWindowVisible(frame_hwnd) || !IsWindowEnabled(frame_hwnd)) return TRUE;'''
assert source.count(needle)==1
for mode in ('control','guard'):
 app=root/f'work/preview-probe/SOLIDWORKS-menu-bridge-{mode}.app'
 subprocess.run(['/bin/cp','-cR','/Applications/SOLIDWORKS 2025.app',str(app)],check=True)
 text=source
 if mode=='guard':
  text=text.replace(needle,'''    if (!IsWindow(frame_hwnd)) return FALSE;
    if (closing) { fprintf(stderr, "DIAG tick=%llu skip while closing\\n", (unsigned long long)GetTickCount64()); fflush(stderr); return TRUE; }
    if (!IsWindowVisible(frame_hwnd) || !IsWindowEnabled(frame_hwnd)) return TRUE;''')
 cfile=root/f'work/preview-probe/menu-bridge-{mode}.c';cfile.write_text(text)
 native=app/'Contents/Resources/engine/cadnativeui';exe=native/'cadnativeui_bridge.exe'
 subprocess.run(['x86_64-w64-mingw32-gcc','-municode','-std=c11','-O2','-Wall','-Wextra','-Werror',str(cfile),'-o',str(exe),'-lole32','-loleaut32','-luser32','-lshell32','-luuid'],check=True)
 manifest=native/'runtime-manifest.json'; data=json.loads(manifest.read_text());data['bridge_sha256']=hashlib.sha256(exe.read_bytes()).hexdigest();manifest.write_text(json.dumps(data,indent=2)+'\n')
 launcher=app/'Contents/Resources/engine/launch.py'; script=launcher.read_text();old='cwd=prefix / "drive_c", stdout=sp.DEVNULL, stderr=sp.DEVNULL)';log=root/f'work/preview-probe/menu-bridge-{mode}.log'
 assert script.count(old)==1
 script=script.replace(old, f'cwd=prefix / "drive_c", stdout=open({str(log)!r}, "ab", buffering=0), stderr=sp.STDOUT)')
 launcher.write_text(script)
 print(mode,'bridge_sha256',data['bridge_sha256'])
