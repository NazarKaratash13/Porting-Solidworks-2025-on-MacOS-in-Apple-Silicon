/* Invokes only the documented Task Pane toggle in the named disposable fixture.
 * Requires run-local opt-in, exact active document and a matching CAD PID. */
#define COBJMACROS
#include <windows.h>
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
    IDispatch *app=NULL,*doc=NULL;VARIANT path,res,args[2],frame;
    VariantInit(&path);VariantInit(&res);VariantInit(&args[0]);VariantInit(&args[1]);VariantInit(&frame);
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
    if(SUCCEEDED(hr)&&(V_VT(&hv)==VT_I4||V_VT(&hv)==VT_I8)){
        HWND hwnd=(HWND)(UINT_PTR)(V_VT(&hv)==VT_I4?(ULONGLONG)(ULONG)V_I4(&hv):(ULONGLONG)V_I8(&hv));
        if(hwnd)GetWindowThreadProcessId(hwnd,&actual);
    }
    VariantClear(&hv);
    if(actual!=p[0])goto done;
    V_VT(&args[0])=VT_BSTR;V_BSTR(&args[0])=SysAllocString(L"Task Pane lab");
    if(!V_BSTR(&args[0]))goto done;
    V_VT(&args[1])=VT_I4;V_I4(&args[1])=2127; /* swCommands_Sw_Taskpane */
    hr=call(app,L"RunCommand",DISPATCH_METHOD,args,2,&res);
    int accepted=SUCCEEDED(hr)&&V_VT(&res)==VT_BOOL&&V_BOOL(&res)!=VARIANT_FALSE;
    printf("Task Pane command hr=%08lx vt=%u accepted=%d\n",(unsigned long)hr,(unsigned)V_VT(&res),accepted);
    status=accepted?0:6;
done:
    VariantClear(&args[0]);VariantClear(&path);VariantClear(&res);VariantClear(&frame);
    if(doc)IDispatch_Release(doc);
    if(app)IDispatch_Release(app);
    if(active)IUnknown_Release(active);
    CoUninitialize();return status;
}
