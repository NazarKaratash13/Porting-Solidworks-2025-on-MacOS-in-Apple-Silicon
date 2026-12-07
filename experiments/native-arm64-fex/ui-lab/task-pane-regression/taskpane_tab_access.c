/* Fixture diagnostic only: read-only discovery, no mouse, focus, messages or default actions. */
#define COBJMACROS
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <oleacc.h>
#include <stdio.h>
#include <wchar.h>

static DWORD target_pid;
static HWND root;
static unsigned tab_windows;

static DWORD pid_of(HWND w)
{
    DWORD pid=0;
    GetWindowThreadProcessId(w,&pid);
    return pid;
}

static BOOL CALLBACK frame(HWND w,LPARAM unused)
{
    WCHAR title[200];
    (void)unused;
    if (pid_of(w)==target_pid && IsWindowVisible(w) && !GetWindow(w,GW_OWNER) &&
        GetWindowTextW(w,title,200) && wcsstr(title,L"SOLIDWORKS") && wcsstr(title,L"MyCNC_V4_2025"))
    {
        if (root) {root=NULL; return FALSE;}
        root=w;
    }
    return TRUE;
}

static void report(IAccessible *acc,VARIANT child,unsigned depth)
{
    BSTR name=NULL,action=NULL;
    VARIANT role;
    VariantInit(&role);
    LONG x=0,y=0,w=0,h=0;
    if (SUCCEEDED(IAccessible_get_accName(acc,child,&name)) && name)
    {
        HRESULT loc=IAccessible_accLocation(acc,&x,&y,&w,&h,child);
        IAccessible_get_accRole(acc,child,&role);
        IAccessible_get_accDefaultAction(acc,child,&action);
        wprintf(L"item depth=%u child=%ld role=%ld rect_valid=%d rect=%ld,%ld,%ld,%ld name=%ls action=%ls\n",
            depth,V_VT(&child)==VT_I4?V_I4(&child):-1,
            V_VT(&role)==VT_I4?V_I4(&role):-1,SUCCEEDED(loc),x,y,w,h,name,action?action:L"");
    }
    VariantClear(&role);
    SysFreeString(name);
    SysFreeString(action);
}

static void list(IAccessible *acc,unsigned depth,unsigned *remaining)
{
    VARIANT own,items[24];
    LONG count=0,actual=0;
    VariantInit(&own);V_VT(&own)=VT_I4;V_I4(&own)=CHILDID_SELF;
    if (!*remaining) return;
    --*remaining;
    report(acc,own,depth);
    if (depth>=2 || FAILED(IAccessible_get_accChildCount(acc,&count)) || count<=0) return;
    if (count>24) count=24;
    for (LONG i=0;i<count;i++) VariantInit(&items[i]);
    if (SUCCEEDED(AccessibleChildren(acc,0,count,items,&actual)))
        for (LONG i=0;i<actual && *remaining;i++)
        {
            if (V_VT(&items[i])==VT_DISPATCH && V_DISPATCH(&items[i]))
            {
                IAccessible *sub=NULL;
                if (SUCCEEDED(IDispatch_QueryInterface(V_DISPATCH(&items[i]),&IID_IAccessible,(void **)&sub)))
                {
                    list(sub,depth+1,remaining);
                    IAccessible_Release(sub);
                }
            }
            else if (V_VT(&items[i])==VT_I4) {--*remaining;report(acc,items[i],depth+1);}
        }
    for (LONG i=0;i<count;i++) VariantClear(&items[i]);
}

static BOOL CALLBACK tabs(HWND w,LPARAM unused)
{
    WCHAR name[200]={0};
    WCHAR classname[200]={0};
    (void)unused;
    if (pid_of(w)!=target_pid || !IsWindowVisible(w)) return TRUE;
    GetWindowTextW(w,name,200);
    GetClassNameW(w,classname,200);
    if (wcscmp(name,L"Task Pane Tabs Wnd") && wcscmp(classname,L"Task Pane Tabs Wnd")) return TRUE;
    if (++tab_windows>2) return FALSE;
    IAccessible *acc=NULL;
    HRESULT hr=AccessibleObjectFromWindow(w,OBJID_CLIENT,&IID_IAccessible,(void **)&acc);
    wprintf(L"tab_hwnd=%p accessible=%08lx\n",w,(unsigned long)hr);
    if (SUCCEEDED(hr) && acc) {unsigned remaining=64;list(acc,0,&remaining);IAccessible_Release(acc);}
    return TRUE;
}

int wmain(int argc,WCHAR **argv)
{
    WCHAR *tail=NULL;
    if (argc!=2 || GetFileAttributesW(L"Z:\\egp-pane-toggle.allow")==INVALID_FILE_ATTRIBUTES) return 2;
    target_pid=wcstoul(argv[1],&tail,10);
    if (!target_pid || *tail) return 2;
    HANDLE p=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,FALSE,target_pid);
    if (!p) return 3;
    WCHAR image[512];
    DWORD size=512;
    BOOL match=QueryFullProcessImageNameW(p,0,image,&size)&&!lstrcmpiW(image,L"C:\\Program Files\\SOLIDWORKS\\SLDWORKS.exe");
    CloseHandle(p);
    if (!match || !EnumWindows(frame,0) || !root) return 3;
    if (FAILED(CoInitializeEx(NULL,COINIT_APARTMENTTHREADED))) return 4;
    EnumChildWindows(root,tabs,0);
    CoUninitialize();
    if (!tab_windows) {puts("No visible Task Pane tab HWND on the owned MyCNC fixture.");return 5;}
    return 0;
}
