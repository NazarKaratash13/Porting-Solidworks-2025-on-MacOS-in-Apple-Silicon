/* Selects the observed first, blue Home/Resources tab in the exact disposable MyCNC fixture.
 * Requires run-local opt-in, exact active document and a matching CAD PID. */
#define COBJMACROS
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <windowsx.h>
#include <oleauto.h>
#include <stdio.h>
#include <wchar.h>

static HRESULT call(IDispatch *obj,WCHAR *name,WORD how,VARIANT *args,UINT n,VARIANT *out){
    if(!obj)return E_POINTER;
    DISPPARAMS p={args,NULL,n,0};DISPID id;
    HRESULT hr=IDispatch_GetIDsOfNames(obj,&IID_NULL,&name,1,LOCALE_USER_DEFAULT,&id);
    if(SUCCEEDED(hr))hr=IDispatch_Invoke(obj,id,&IID_NULL,LOCALE_USER_DEFAULT,how,&p,out,NULL,NULL);
    return hr;
}
static IDispatch *object(IDispatch *obj,WCHAR *name){
    VARIANT value;VariantInit(&value);
    HRESULT hr=call(obj,name,DISPATCH_PROPERTYGET,NULL,0,&value);
    IDispatch *out=NULL;
    if(SUCCEEDED(hr)&&V_VT(&value)==VT_DISPATCH&&(out=V_DISPATCH(&value)))IDispatch_AddRef(out);
    VariantClear(&value);return out;
}
static BOOL CALLBACK check_pid_window(HWND hwnd,LPARAM ctx){
    DWORD *v=(DWORD*)ctx, pid=0;WCHAR title[200];
    GetWindowThreadProcessId(hwnd,&pid);
    if(pid==v[0]&&IsWindowVisible(hwnd)&&GetWindowTextW(hwnd,title,200)&&wcsstr(title,L"SOLIDWORKS")){
        v[1]=1;return FALSE;
    }
    return TRUE;
}
struct scope { DWORD pid; HWND candidate; unsigned count; };
static BOOL CALLBACK find_tabs(HWND w,LPARAM data){
    struct scope *s=(struct scope *)data;
    WCHAR name[160]={0},cls[160]={0};
    DWORD pid;
    GetWindowThreadProcessId(w,&pid);
    if(pid!=s->pid||!IsWindowVisible(w)||!IsWindowEnabled(w))return TRUE;
    GetWindowTextW(w,name,160);
    GetClassNameW(w,cls,160);
    if(wcscmp(name,L"Task Pane Tabs Wnd")&&wcscmp(cls,L"Task Pane Tabs Wnd"))return TRUE;
    s->candidate=w;
    return ++s->count==1;
}
static BOOL click_resources(HWND frame,DWORD pid){
    struct scope s={pid,NULL,0};
    EnumChildWindows(frame,find_tabs,(LPARAM)&s);
    if(s.count!=1)return FALSE;
    RECT tab,frame_rect;
    if(!GetWindowRect(s.candidate,&tab)||!GetWindowRect(frame,&frame_rect))return FALSE;
    const UINT dpi=GetDpiForWindow(s.candidate);
    const LONG height=tab.bottom-tab.top,width=tab.right-tab.left;
    /* Geometry calibrated from the captured default 3606×2158 fixture, at DPI 192.
     * Refuse if Reflow/A11y changes the size or if an unrelated window covers the tab. */
    if(dpi!=192||frame_rect.right-frame_rect.left!=3606||frame_rect.bottom-frame_rect.top!=2158||
        width<45||width>72||height<300||height>380||tab.right>frame_rect.right||
        frame_rect.right-tab.right>32||tab.top<frame_rect.top+270||tab.top>frame_rect.top+345)return FALSE;
    POINT pt={tab.left+width/2,tab.top+20};
    if(WindowFromPoint(pt)!=s.candidate || !ScreenToClient(s.candidate,&pt))return FALSE;
    printf("guest Resources target frame=%p tab=%p tab_guest_screen=%ld,%ld,%ld,%ld point_client=%ld,%ld\n",
           frame,s.candidate,tab.left,tab.top,tab.right,tab.bottom,pt.x,pt.y);
    const LPARAM pos=MAKELPARAM(pt.x,pt.y);
    DWORD_PTR out;
    /* Direct bounded fixture messages do not move the host cursor. Result requires visual readback. */
    if(!SendMessageTimeoutW(s.candidate,WM_MOUSEMOVE,0,pos,SMTO_ABORTIFHUNG|SMTO_BLOCK,800,&out))return FALSE;
    if(!SendMessageTimeoutW(s.candidate,WM_LBUTTONDOWN,MK_LBUTTON,pos,SMTO_ABORTIFHUNG|SMTO_BLOCK,800,&out))return FALSE;
    return !!SendMessageTimeoutW(s.candidate,WM_LBUTTONUP,0,pos,SMTO_ABORTIFHUNG|SMTO_BLOCK,800,&out);
}
int wmain(int argc,WCHAR **argv){
    const WCHAR fixture[]=L"C:\\FexFixtures\\MyCNC_V4_2025.SLDASM";
    if(argc!=2||GetFileAttributesW(L"Z:\\egp-pane-toggle.allow")==INVALID_FILE_ATTRIBUTES)return 2;
    WCHAR *tail=NULL;
    DWORD p[2]={wcstoul(argv[1],&tail,10),0};
    if(!p[0]||!tail||*tail)return 2;
    EnumWindows(check_pid_window,(LPARAM)p);
    if(!p[1])return 3;
    HRESULT hr=CoInitializeEx(NULL,COINIT_APARTMENTTHREADED);
    if(FAILED(hr))return 4;
    CLSID cls;IUnknown *active=NULL;
    IDispatch *app=NULL,*doc=NULL;VARIANT path,frame;
    VariantInit(&path);VariantInit(&frame);
    int status=5;
    hr=CLSIDFromProgID(L"SldWorks.Application",&cls);
    if(SUCCEEDED(hr))hr=GetActiveObject(&cls,NULL,&active);
    if(SUCCEEDED(hr))hr=IUnknown_QueryInterface(active,&IID_IDispatch,(void**)&app);
    if(FAILED(hr))goto done;
    // The test runner already proved PID ownership with the same exact-path ROT probe.
    // Independently verify here that the document attached to this ROT is the fixture.
    doc=object(app,L"ActiveDoc");
    hr=call(doc,L"GetPathName",DISPATCH_METHOD,NULL,0,&path);
    if(FAILED(hr)||V_VT(&path)!=VT_BSTR||!V_BSTR(&path)||_wcsicmp(V_BSTR(&path),fixture))goto done;
    hr=call(app,L"Frame",DISPATCH_METHOD,NULL,0,&frame);
    if(FAILED(hr)||V_VT(&frame)!=VT_DISPATCH||!V_DISPATCH(&frame))goto done;
    VARIANT hv;VariantInit(&hv);
    hr=call(V_DISPATCH(&frame),L"GetHWnd",DISPATCH_METHOD,NULL,0,&hv);
    DWORD actual=0;
    HWND hwnd=NULL;
    if(SUCCEEDED(hr)&&(V_VT(&hv)==VT_I4||V_VT(&hv)==VT_I8)){
        hwnd=(HWND)(UINT_PTR)(V_VT(&hv)==VT_I4?(ULONGLONG)(ULONG)V_I4(&hv):(ULONGLONG)V_I8(&hv));
        if(hwnd)GetWindowThreadProcessId(hwnd,&actual);
    }
    VariantClear(&hv);
    if(actual!=p[0])goto done;
    if(!SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE))goto done;
    status=click_resources(hwnd,p[0])?0:6;
done:
    VariantClear(&path);VariantClear(&frame);
    if(doc)IDispatch_Release(doc);
    if(app)IDispatch_Release(app);
    if(active)IUnknown_Release(active);
    CoUninitialize();return status;
}
