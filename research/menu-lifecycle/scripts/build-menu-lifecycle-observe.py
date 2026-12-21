from pathlib import Path
import hashlib,json,subprocess
root=Path.cwd();s=(root/'work/preview-probe/menu-bridge-guard2.c').read_text()
a=s.index('static HRESULT invoke(');b=s.index('\nstatic VARIANT integer(',a)
s=s[:a]+'''static unsigned int diag_depth, diag_sequence;
static HRESULT invoke(IDispatch *object, WCHAR *name, WORD flags, VARIANT *args, UINT count, VARIANT *result)
{
    DISPID id, named = DISPID_PROPERTYPUT;
    DISPPARAMS params = {args, NULL, count, 0};
    unsigned int sequence = ++diag_sequence;
    HRESULT hr;
    ++diag_depth;
    fprintf(stderr, "DIAG tick=%llu COM_BEGIN seq=%u depth=%u thread=%lu closing=%d method=%ls object=%p flags=%u\\n",
            (unsigned long long)GetTickCount64(),sequence,diag_depth,(unsigned long)GetCurrentThreadId(),closing,name,(void *)object,flags); fflush(stderr);
    hr = object ? IDispatch_GetIDsOfNames(object, &IID_NULL, &name, 1, LOCALE_USER_DEFAULT, &id) : E_POINTER;
    VariantInit(result);
    if (SUCCEEDED(hr))
    {
        if (flags == DISPATCH_PROPERTYPUT) { params.rgdispidNamedArgs = &named; params.cNamedArgs = 1; }
        hr = IDispatch_Invoke(object, id, &IID_NULL, LOCALE_USER_DEFAULT, flags, &params, result, NULL, NULL);
    }
    fprintf(stderr, "DIAG tick=%llu COM_END seq=%u depth=%u thread=%lu closing=%d hr=%08lx\\n",
            (unsigned long long)GetTickCount64(),sequence,diag_depth,(unsigned long)GetCurrentThreadId(),closing,(unsigned long)hr); fflush(stderr);
    --diag_depth;
    return hr;
}
''' + s[b:]
needle='''    LONG answer = S_OK;

    (void)sink; (void)iid;'''
assert s.count(needle)==1
s=s.replace(needle,'''    LONG answer = S_OK;
    fprintf(stderr, "DIAG tick=%llu EVENT_BEGIN id=%ld depth=%u thread=%lu closing=%d\\n", (unsigned long long)GetTickCount64(), (long)id, diag_depth, (unsigned long)GetCurrentThreadId(), closing); fflush(stderr);

    (void)sink; (void)iid;''')
needle='''    return answer;
}

static IDispatchVtbl sink_vtable'''
assert s.count(needle)==1
s=s.replace(needle,'''    fprintf(stderr, "DIAG tick=%llu EVENT_END id=%ld depth=%u thread=%lu closing=%d\\n", (unsigned long long)GetTickCount64(), (long)id, diag_depth, (unsigned long)GetCurrentThreadId(), closing); fflush(stderr);
    return answer;
}

static IDispatchVtbl sink_vtable''')
needle='''    if (!point) return;
    event_point = NULL;
    IConnectionPoint_Unadvise(point, event_cookie);
    IConnectionPoint_Release(point);'''
assert s.count(needle)==1
s=s.replace(needle,'''    if (!point) return;
    fprintf(stderr, "DIAG tick=%llu UNADVISE_BEGIN depth=%u thread=%lu closing=%d\\n", (unsigned long long)GetTickCount64(),diag_depth,(unsigned long)GetCurrentThreadId(),closing); fflush(stderr);
    event_point = NULL;
    IConnectionPoint_Unadvise(point, event_cookie);
    IConnectionPoint_Release(point);
    fprintf(stderr, "DIAG tick=%llu UNADVISE_END depth=%u thread=%lu closing=%d\\n", (unsigned long long)GetTickCount64(),diag_depth,(unsigned long)GetCurrentThreadId(),closing); fflush(stderr);''')
needle='''    leave_events();
    if (frame) IDispatch_Release(frame);
    if (app) IDispatch_Release(app);
    frame = app = NULL;'''
assert s.count(needle)==1
s=s.replace(needle,'''    fprintf(stderr, "DIAG tick=%llu RELEASE_BEGIN depth=%u thread=%lu closing=%d\\n", (unsigned long long)GetTickCount64(),diag_depth,(unsigned long)GetCurrentThreadId(),closing); fflush(stderr);
    leave_events();
    if (frame) IDispatch_Release(frame);
    if (app) IDispatch_Release(app);
    frame = app = NULL;
    fprintf(stderr, "DIAG tick=%llu RELEASE_END depth=%u thread=%lu closing=%d\\n", (unsigned long long)GetTickCount64(),diag_depth,(unsigned long)GetCurrentThreadId(),closing); fflush(stderr);''')
cfile=root/'work/preview-probe/menu-lifecycle-observe.c';cfile.write_text(s)
app=root/'work/preview-probe/SOLIDWORKS-menu-lifecycle-observe.app';native=app/'Contents/Resources/engine/cadnativeui';exe=native/'cadnativeui_bridge.exe'
subprocess.run(['x86_64-w64-mingw32-gcc','-municode','-std=c11','-O2','-Wall','-Wextra','-Werror',str(cfile),'-o',str(exe),'-lole32','-loleaut32','-luser32','-lshell32','-luuid'],check=True)
manifest=native/'runtime-manifest.json';d=json.loads(manifest.read_text());d['bridge_sha256']=hashlib.sha256(exe.read_bytes()).hexdigest();manifest.write_text(json.dumps(d,indent=2)+'\n')
launcher=app/'Contents/Resources/engine/launch.py';s=launcher.read_text();old='cwd=prefix / "drive_c", stdout=sp.DEVNULL, stderr=sp.DEVNULL)';log=root/'work/preview-probe/menu-lifecycle-observe.log';assert s.count(old)==1
launcher.write_text(s.replace(old,f'cwd=prefix / "drive_c", stdout=open({str(log)!r}, "ab", buffering=0), stderr=sp.STDOUT)'))
print('private observation bridge sha256',d['bridge_sha256'])
