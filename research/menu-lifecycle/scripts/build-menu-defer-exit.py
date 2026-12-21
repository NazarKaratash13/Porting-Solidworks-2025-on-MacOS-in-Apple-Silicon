from pathlib import Path
import hashlib,json,subprocess
root=Path.cwd();s=(root/'work/preview-probe/menu-command-observe.c').read_text()
s=s.replace('static unsigned int diag_depth, diag_sequence;', 'static unsigned int diag_depth, diag_sequence;\nstatic BOOL diag_pending_exit;')
old='''    else if (id == event_command)
        answer = command_opens(event_long(params, 0));'''
new='''    else if (id == event_command)
    {
        LONG command = event_long(params, 0);
        if (command == 2825 && (diag_depth || diag_pending_exit) && bridge_window &&
            SetTimer(bridge_window, 3, 100, NULL))
        {
            diag_pending_exit = TRUE;
            answer = S_FALSE;
            fprintf(stderr, "DIAG tick=%llu EXIT_DEFER depth=%u\\n", (unsigned long long)GetTickCount64(), diag_depth); fflush(stderr);
        }
        else answer = command_opens(command);
    }'''
assert s.count(old)==1;s=s.replace(old,new)
old='''    if (!IsWindow(frame_hwnd)) return FALSE;
    if (closing) { fprintf(stderr, "DIAG tick=%llu skip while closing\\n", (unsigned long long)GetTickCount64()); fflush(stderr); return TRUE; }'''
new='''    if (!IsWindow(frame_hwnd)) return FALSE;
    if (diag_pending_exit) { fprintf(stderr, "DIAG tick=%llu skip pending exit\\n", (unsigned long long)GetTickCount64()); fflush(stderr); return TRUE; }
    if (closing) { fprintf(stderr, "DIAG tick=%llu skip while closing\\n", (unsigned long long)GetTickCount64()); fflush(stderr); return TRUE; }'''
assert s.count(old)==1;s=s.replace(old,new)
needle='''        if (msg.message == WM_TIMER && msg.hwnd == window && msg.wParam == CHOICE_TIMER)
'''
insert='''        if (msg.message == WM_TIMER && msg.hwnd == window && msg.wParam == 3)
        {
            if (diag_pending_exit && !diag_depth && !closing && frame_hwnd && IsWindow(frame_hwnd))
            {
                if (PostMessageW(frame_hwnd, WM_CLOSE, 0, 0))
                {
                    fprintf(stderr, "DIAG tick=%llu EXIT_REPOST depth=%u\\n", (unsigned long long)GetTickCount64(), diag_depth); fflush(stderr);
                    diag_pending_exit = FALSE;
                    KillTimer(window, 3);
                }
            }
            continue;
        }
'''+needle
assert s.count(needle)==1;s=s.replace(needle,insert)
cfile=root/'work/preview-probe/menu-defer-exit.c';cfile.write_text(s)
app=root/'work/preview-probe/SOLIDWORKS-menu-defer-exit.app';native=app/'Contents/Resources/engine/cadnativeui';exe=native/'cadnativeui_bridge.exe'
subprocess.run(['x86_64-w64-mingw32-gcc','-municode','-std=c11','-O2','-Wall','-Wextra','-Werror',str(cfile),'-o',str(exe),'-lole32','-loleaut32','-luser32','-lshell32','-luuid'],check=True)
m=native/'runtime-manifest.json';d=json.loads(m.read_text());d['bridge_sha256']=hashlib.sha256(exe.read_bytes()).hexdigest();m.write_text(json.dumps(d,indent=2)+'\n')
launcher=app/'Contents/Resources/engine/launch.py';s=launcher.read_text();old='cwd=prefix / "drive_c", stdout=sp.DEVNULL, stderr=sp.DEVNULL)';log=root/'work/preview-probe/menu-defer-exit.log';assert s.count(old)==1
launcher.write_text(s.replace(old,f'cwd=prefix / "drive_c", stdout=open({str(log)!r}, "ab", buffering=0), stderr=sp.STDOUT)'))
print('private deferred-exit experiment',d['bridge_sha256'])
