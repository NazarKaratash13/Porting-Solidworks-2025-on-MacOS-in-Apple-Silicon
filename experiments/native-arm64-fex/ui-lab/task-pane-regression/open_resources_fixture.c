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
static BOOL fixture_frame(HWND frame,RECT *bounds){
    if(!GetWindowRect(frame,bounds) || GetDpiForWindow(frame)!=192)return FALSE;
    /* WineMac reports either the 3606×2158 outer frame or the 3600×2156
     * undecorated Retina window. Both remain the same test display scale. */
    LONG width=bounds->right-bounds->left,height=bounds->bottom-bounds->top;
    return width>=3600&&width<=3606&&height>=2156&&height<=2158;
}
static BOOL click_point(HWND frame,HWND target,POINT pt){
    if(GetForegroundWindow()!=frame || WindowFromPoint(pt)!=target ||
       !SetCursorPos(pt.x,pt.y) || GetForegroundWindow()!=frame ||
       WindowFromPoint(pt)!=target)return FALSE;
    INPUT input[2]={0};
    input[0].type=input[1].type=INPUT_MOUSE;
    input[0].mi.dwFlags=MOUSEEVENTF_LEFTDOWN;
    input[1].mi.dwFlags=MOUSEEVENTF_LEFTUP;
    return SendInput(2,input,sizeof(INPUT))==2;
}
static BOOL click_resources(HWND frame,DWORD pid){
    struct scope s={pid,NULL,0};
    EnumChildWindows(frame,find_tabs,(LPARAM)&s);
    if(s.count!=1)return FALSE;
    RECT tab,frame_rect;
    if(!GetWindowRect(s.candidate,&tab)||!fixture_frame(frame,&frame_rect))return FALSE;
    const UINT dpi=GetDpiForWindow(s.candidate);
    const LONG height=tab.bottom-tab.top,width=tab.right-tab.left;
    /* Geometry calibrated from the captured default 3606×2158 fixture, at DPI 192.
     * Refuse if Reflow/A11y changes the size or if an unrelated window covers the tab. */
    if(dpi!=192||
        width<45||width>72||height<300||height>380||tab.right>frame_rect.right+3||
        frame_rect.right-tab.right>350||tab.top<frame_rect.top+270||tab.top>frame_rect.top+345)return FALSE;
    POINT pt={tab.left+width/2,tab.top+20};
    if(WindowFromPoint(pt)!=s.candidate || GetForegroundWindow()!=frame)return FALSE;
    printf("guest Resources target frame=%p tab=%p tab_guest_screen=%ld,%ld,%ld,%ld point_screen=%ld,%ld\n",
           frame,s.candidate,tab.left,tab.top,tab.right,tab.bottom,pt.x,pt.y);
    return click_point(frame,s.candidate,pt);
}
static BOOL move_outside_tab(HWND frame,DWORD pid){
    RECT bounds;
    if(GetForegroundWindow()!=frame || !fixture_frame(frame,&bounds))return FALSE;
    POINT pt={bounds.left+925,bounds.top+875};
    DWORD actual=0;
    HWND target=WindowFromPoint(pt);
    GetWindowThreadProcessId(target,&actual);
    if(actual!=pid || !IsChild(frame,target))return FALSE;
    printf("guest pointer left Resources at %ld,%ld\n",pt.x,pt.y);
    return click_point(frame,target,pt);
}

int wmain(int argc,WCHAR **argv){
    const WCHAR fixture[]=L"C:\\FexFixtures\\MyCNC_V4_2025.SLDASM";
    BOOL outside=argc==3&&!wcscmp(argv[2],L"outside");
    if((argc!=2&&!outside)||GetFileAttributesW(L"Z:\\egp-pane-toggle.allow")==INVALID_FILE_ATTRIBUTES)return 2;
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
    status=(outside?move_outside_tab(hwnd,p[0]):click_resources(hwnd,p[0]))?0:6;
done:
    VariantClear(&path);VariantClear(&frame);
    if(doc)IDispatch_Release(doc);
    if(app)IDispatch_Release(app);
    if(active)IUnknown_Release(active);
    CoUninitialize();return status;
}
