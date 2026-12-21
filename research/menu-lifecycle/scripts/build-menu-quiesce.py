from pathlib import Path
import hashlib,json,subprocess
root=Path.cwd();s=(root/'work/preview-probe/menu-defer-exit.c').read_text()
s=s.replace('static BOOL diag_pending_exit;', 'static BOOL diag_pending_exit, diag_exit_intent;')
old='''        LONG command = event_long(params, 0);
        if (command == 2825 && (diag_depth || diag_pending_exit)'''
new='''        LONG command = event_long(params, 0);
        if (command == 2825) { diag_exit_intent = TRUE; fprintf(stderr, "DIAG tick=%llu EXIT_INTENT depth=%u\\n", (unsigned long long)GetTickCount64(), diag_depth); fflush(stderr); }
        if (command == 2825 && (diag_depth || diag_pending_exit)'''
assert s.count(old)==1;s=s.replace(old,new)
old='''    if (diag_pending_exit) { fprintf(stderr, "DIAG tick=%llu skip pending exit\\n", (unsigned long long)GetTickCount64()); fflush(stderr); return TRUE; }'''
new='''    if (diag_exit_intent) { fprintf(stderr, "DIAG tick=%llu skip exit intent\\n", (unsigned long long)GetTickCount64()); fflush(stderr); return TRUE; }'''
assert s.count(old)==1;s=s.replace(old,new)
# The intent remains set until actual exit in this diagnostic. Recovery after a cancelled exit is not implemented.
cfile=root/'work/preview-probe/menu-quiesce.c';cfile.write_text(s)
app=root/'work/preview-probe/SOLIDWORKS-menu-quiesce.app';native=app/'Contents/Resources/engine/cadnativeui';exe=native/'cadnativeui_bridge.exe'
subprocess.run(['x86_64-w64-mingw32-gcc','-municode','-std=c11','-O2','-Wall','-Wextra','-Werror',str(cfile),'-o',str(exe),'-lole32','-loleaut32','-luser32','-lshell32','-luuid'],check=True)
m=native/'runtime-manifest.json';d=json.loads(m.read_text());d['bridge_sha256']=hashlib.sha256(exe.read_bytes()).hexdigest();m.write_text(json.dumps(d,indent=2)+'\n')
launcher=app/'Contents/Resources/engine/launch.py';s=launcher.read_text();old='cwd=prefix / "drive_c", stdout=sp.DEVNULL, stderr=sp.DEVNULL)';log=root/'work/preview-probe/menu-quiesce.log';assert s.count(old)==1
launcher.write_text(s.replace(old,f'cwd=prefix / "drive_c", stdout=open({str(log)!r}, "ab", buffering=0), stderr=sp.STDOUT)'))
print('private quiescing experiment',d['bridge_sha256'])
