/* PID-scoped observer: framework menu mode, hitless popup bounds and focus.
 * No document/menu command, injected input, window paint or registry write. */
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <wchar.h>

static DWORD target_pid;
static uint64_t qpc_frequency;
static uint64_t ns(void)
{
    LARGE_INTEGER q;
    QueryPerformanceCounter(&q);
    return ((uint64_t)q.QuadPart/qpc_frequency)*UINT64_C(1000000000) +
           ((uint64_t)q.QuadPart%qpc_frequency)*UINT64_C(1000000000)/qpc_frequency;
}
static BOOL belongs(HWND w)
{
    DWORD pid=0;
    return w && GetWindowThreadProcessId(w,&pid) && pid==target_pid;
}
static const char *classification(HWND w, LONG_PTR style)
{
    WCHAR name[128]={0};
    if (!GetClassNameW(w,name,128)) return "unknown";
    if (!wcscmp(name,L"#32768")) return "win32_menu";
    if (!lstrcmpiW(name,L"tooltips_class32")) return "win32_tooltip";
    if (!wcscmp(name,L"#32770")) return "win32_dialog";
    if (!wcsncmp(name,L"Afx",3)) return "mfc_or_afx";
    if (wcsstr(name,L"HwndWrapper")) return "wpf_hwnd_wrapper";
    if (style & WS_POPUP) return "other_popup";
    return "nonpopup";
}
static BOOL CALLBACK window_row(HWND w, LPARAM flags)
{
    (void)flags;
    if (!belongs(w)) return TRUE;
    LONG_PTR style=GetWindowLongPtrW(w,GWL_STYLE);
    const char *kind=classification(w,style);
    HWND owner=GetWindow(w,GW_OWNER);
    if ((!(style & WS_POPUP) && !owner && kind[0]=='n') || !IsWindowVisible(w)) return TRUE;
    RECT r;
    if (GetWindowRect(w,&r))
        printf("{\"kind\":\"popup_window\",\"ns\":%llu,\"type\":\"%s\",\"hwnd\":\"%p\",\"owner\":\"%p\",\"rect\":[%ld,%ld,%ld,%ld],\"dpi\":%u,\"exstyle\":%lu}\n",
          (unsigned long long)ns(),kind,(void*)w,(void*)owner,r.left,r.top,r.right,r.bottom,GetDpiForWindow(w),
          (unsigned long)GetWindowLongPtrW(w,GWL_EXSTYLE));
    return TRUE;
}
static void CALLBACK event_cb(HWINEVENTHOOK h,DWORD ev,HWND w,LONG obj,LONG child,DWORD thread,DWORD at)
{
    (void)h;
    if (w && !belongs(w)) return;
    if (ev>=EVENT_OBJECT_SHOW && (obj!=OBJID_WINDOW || child!=CHILDID_SELF)) return;
    if (ev>=EVENT_OBJECT_SHOW && w)
    {
        const char *kind=classification(w,GetWindowLongPtrW(w,GWL_STYLE));
        if (kind[0]=='n') return;
    }
    printf("{\"kind\":\"event\",\"ns\":%llu,\"code\":%lu,\"hwnd\":\"%p\",\"thread\":%lu,\"callback_age_ms\":%lu}\n",
           (unsigned long long)ns(),(unsigned long)ev,(void*)w,(unsigned long)thread,(unsigned long)(GetTickCount()-at));
    fflush(stdout);
}
static BOOL CALLBACK pick_frame(HWND w,LPARAM p)
{
    if (!belongs(w) || !IsWindowVisible(w) || GetWindow(w,GW_OWNER)) return TRUE;
    RECT r;
    if (!GetWindowRect(w,&r) || r.right-r.left<850 || r.bottom-r.top<480) return TRUE;
    *(HWND*)p=w;
    return FALSE;
}
int wmain(int argc,WCHAR **argv)
{
    if (argc!=3) return 2;
    WCHAR *tail=NULL;
    target_pid=wcstoul(argv[1],&tail,10);
    if (!target_pid || *tail) return 2;
    unsigned long seconds=wcstoul(argv[2],&tail,10);
    if (*tail || seconds<3 || seconds>45) return 2;
    HANDLE h=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,FALSE,target_pid);
    WCHAR image[512];
    DWORD length=512;
    if (!h) return 3;
    BOOL ok=QueryFullProcessImageNameW(h,0,image,&length)&&
            !lstrcmpiW(image,L"C:\\Program Files\\SOLIDWORKS\\SLDWORKS.exe");
    CloseHandle(h);
    if (!ok) return 3;
    LARGE_INTEGER freq;
    if (!QueryPerformanceFrequency(&freq) || freq.QuadPart<=0) return 3;
    qpc_frequency=(uint64_t)freq.QuadPart;
    HWND frame=NULL;
    DPI_AWARENESS_CONTEXT dpi=SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    if (!dpi) return 4;
    EnumWindows(pick_frame,(LPARAM)&frame);
    if (!frame) {SetThreadDpiAwarenessContext(dpi);return 3;}
    DWORD tid=GetWindowThreadProcessId(frame,NULL);
    HWINEVENTHOOK menus=SetWinEventHook(EVENT_SYSTEM_MENUSTART,EVENT_SYSTEM_MENUPOPUPEND,NULL,event_cb,target_pid,0,WINEVENT_OUTOFCONTEXT);
    HWINEVENTHOOK popups=SetWinEventHook(EVENT_OBJECT_SHOW,EVENT_OBJECT_HIDE,NULL,event_cb,target_pid,0,WINEVENT_OUTOFCONTEXT);
    printf("{\"kind\":\"ready\",\"frame\":\"%p\",\"menu_hook\":%d,\"show_hide_hook\":%d,\"ns\":%llu}\n",
           (void*)frame,menus!=NULL,popups!=NULL,(unsigned long long)ns());
    fflush(stdout);
    uint64_t end=ns()+(uint64_t)seconds*UINT64_C(1000000000);
    DWORD previous_flags=0xffffffff;
    HWND focus=NULL, capture=NULL, active=NULL;
    do
    {
        MSG msg;
        for (unsigned i=0;i<64 && PeekMessageW(&msg,NULL,0,0,PM_REMOVE);i++) DispatchMessageW(&msg);
        GUITHREADINFO g={0};g.cbSize=sizeof(g);
        if (GetGUIThreadInfo(tid,&g) && (g.flags!=previous_flags || g.hwndFocus!=focus ||
            g.hwndCapture!=capture || g.hwndActive!=active))
        {
            printf("{\"kind\":\"gui\",\"ns\":%llu,\"flags\":%lu,\"menu_owner\":\"%p\",\"focus\":\"%p\",\"capture\":\"%p\",\"active\":\"%p\"}\n",
                (unsigned long long)ns(),(unsigned long)g.flags,(void*)g.hwndMenuOwner,(void*)g.hwndFocus,(void*)g.hwndCapture,(void*)g.hwndActive);
            previous_flags=g.flags;focus=g.hwndFocus;capture=g.hwndCapture;active=g.hwndActive;
        }
        EnumWindows(window_row,0);
        fflush(stdout);
        MsgWaitForMultipleObjectsEx(0,NULL,12,QS_ALLINPUT,MWMO_INPUTAVAILABLE);
    } while (ns()<end && IsWindow(frame));
    if (menus) UnhookWinEvent(menus);
    if (popups) UnhookWinEvent(popups);
    SetThreadDpiAwarenessContext(dpi);
    return 0;
}
