/* Read-only PID-scoped observer adapted from tools/solidworks_pane_trace.c.
 * No injection, COM, WM sends, input, window or registry modifications.
 */
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <wchar.h>

enum {FRAME, MDI, PANE, TABS, HEADER, TREE, COUNT};
static const WCHAR *const names[COUNT]={L"",L"swMdiClient",L"Auto Hider",L"Task Pane Tabs Wnd",L"EM Frame",L"Tree Container Wnd"};
static HWND slots[COUNT];
static DWORD watched_pid;
static uint64_t hz;
static uint64_t ticks(void){
    LARGE_INTEGER q; QueryPerformanceCounter(&q);
    return ((uint64_t)q.QuadPart/hz)*UINT64_C(1000000000)+((uint64_t)q.QuadPart%hz)*UINT64_C(1000000000)/hz;
}
static BOOL CALLBACK find_frame(HWND hwnd, LPARAM p) {
    (void)p;
    DWORD pid=0;
    WCHAR title[512];
    GetWindowThreadProcessId(hwnd,&pid);
    if(pid!=watched_pid||!IsWindowVisible(hwnd)||GetWindow(hwnd,GW_OWNER)||
       !GetWindowTextW(hwnd,title,512)||!wcsstr(title,L"SOLIDWORKS"))return TRUE;
    RECT rect,old;
    if(!GetWindowRect(hwnd,&rect))return TRUE;
    if(!slots[FRAME]||!GetWindowRect(slots[FRAME],&old)||
        (long long)(rect.right-rect.left)*(rect.bottom-rect.top)>(long long)(old.right-old.left)*(old.bottom-old.top))slots[FRAME]=hwnd;
    return TRUE;
}
static BOOL CALLBACK find_children(HWND hwnd, LPARAM p) {
    (void)p;
    WCHAR c[128]={0},t[128]={0}; DWORD pid=0;
    GetWindowThreadProcessId(hwnd,&pid);
    if(pid!=watched_pid)return TRUE;
    GetClassNameW(hwnd,c,128); GetWindowTextW(hwnd,t,128);
    for(unsigned i=MDI;i<COUNT;i++)
        if((!wcscmp(t,names[i])||!wcscmp(c,names[i]))&&
           (!slots[i]||(!IsWindowVisible(slots[i])&&IsWindowVisible(hwnd))))slots[i]=hwnd;
    return TRUE;
}
static void rediscover(void) {
    for(unsigned i=MDI;i<COUNT;i++)slots[i]=NULL;
    EnumChildWindows(slots[FRAME],find_children,0);
}
static void snapshot(void) {
    uint64_t before=ticks();
    RECT r[COUNT];
    BOOL valid[COUNT],vis[COUNT];
    UINT dpi[COUNT];
    LONG_PTR exstyle[COUNT]={0};
    COLORREF keys[COUNT]={0};
    BYTE alphas[COUNT]={0};
    DWORD layer_flags[COUNT]={0};
    BOOL layered_readback[COUNT]={0};
    for(unsigned i=0;i<COUNT;i++){
        HWND w=slots[i];
        valid[i]=w&&GetWindowRect(w,&r[i]);
        vis[i]=valid[i]&&IsWindowVisible(w);
        dpi[i]=valid[i]?GetDpiForWindow(w):0;
        if(valid[i]){
            exstyle[i]=GetWindowLongPtrW(w,GWL_EXSTYLE);
            if(exstyle[i]&WS_EX_LAYERED)
                layered_readback[i]=GetLayeredWindowAttributes(w,&keys[i],&alphas[i],&layer_flags[i]);
        }
    }
    uint64_t after=ticks();
    printf("{\"kind\":\"guest\",\"qpc_ns\":%llu,\"observe_span_ns\":%llu",
           (unsigned long long)(before+(after-before)/2),(unsigned long long)(after-before));
    for(unsigned i=0;i<COUNT;i++){
        printf(",\"%c\":","fmpthe"[i]);
        if(valid[i])printf("[%ld,%ld,%ld,%ld,%u,%d,\"%p\"]",
                       r[i].left,r[i].top,r[i].right,r[i].bottom,dpi[i],vis[i],(void*)slots[i]);
        else fputs("null",stdout);
    }
    fputs(",\"layers\":{",stdout);
    for(unsigned i=0;i<COUNT;i++){
        printf("%s\"%c\":",i?",":"","fmpthe"[i]);
        if(!valid[i])fputs("null",stdout);
        else if(layered_readback[i])
            printf("{\"exstyle\":%lu,\"flags\":%lu,\"alpha\":%u,\"rgb\":[%u,%u,%u]}",
                   (unsigned long)exstyle[i],(unsigned long)layer_flags[i],(unsigned)alphas[i],
                   (unsigned)GetRValue(keys[i]),(unsigned)GetGValue(keys[i]),(unsigned)GetBValue(keys[i]));
        else printf("{\"exstyle\":%lu,\"flags\":null}",(unsigned long)exstyle[i]);
    }
    puts("}}");fflush(stdout);
}
static void CALLBACK observe_event(HWINEVENTHOOK h,DWORD event,HWND wnd,LONG object,LONG child,DWORD thread,DWORD tick){
    (void)h;(void)thread;
    if(object!=OBJID_WINDOW||child!=CHILDID_SELF||!wnd)return;
    for(unsigned i=0;i<COUNT;i++)if(slots[i]==wnd){
        printf("{\"kind\":\"winevent\",\"qpc_ns\":%llu,\"event\":%lu,\"window\":\"%c\",\"callback_age_ms\":%lu}\n",
               (unsigned long long)ticks(),(unsigned long)event,"fmpthe"[i],(unsigned long)(GetTickCount()-tick));
        fflush(stdout);break;
    }
}
int wmain(int argc,WCHAR **argv){
    LARGE_INTEGER f;
    if(!QueryPerformanceFrequency(&f)||f.QuadPart<=0)return 5;
    hz=(uint64_t)f.QuadPart;
    if(argc==2&&!wcscmp(argv[1],L"--sync")){
        char line[32];
        while(fgets(line,sizeof(line),stdin)){
            int id=atoi(line);
            printf("SYNC %d %llu\n",id,(unsigned long long)ticks());fflush(stdout);
        }
        return 0;
    }
    wchar_t *tail=NULL;
    if(argc!=3){fputs("Usage: FexUiPane.exe GUEST_PID SECONDS | --sync\n",stderr);return 2;}
    watched_pid=wcstoul(argv[1],&tail,10);
    if(!watched_pid||*tail)return 2;
    unsigned long seconds=wcstoul(argv[2],&tail,10);
    if(*tail||seconds<3||seconds>120)return 2;
    WCHAR image[512];DWORD chars=512;
    HANDLE h=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,FALSE,watched_pid);
    if(!h)return 3;
    BOOL is_solidworks=QueryFullProcessImageNameW(h,0,image,&chars)&&
                       !lstrcmpiW(image,L"C:\\Program Files\\SOLIDWORKS\\SLDWORKS.exe");
    CloseHandle(h);
    if(!is_solidworks){fputs("Guest PID is not the expected SOLIDWORKS executable.\n",stderr);return 3;}
    DPI_AWARENESS_CONTEXT original=SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE);
    if(!original){fputs("Cannot set per-monitor context for the observer.\n",stderr);return 4;}
    EnumWindows(find_frame,0);
    if(!slots[FRAME]){fputs("No visible CAD frame belonging to the selected PID.\n",stderr);return 3;}
    rediscover();
    HWINEVENTHOOK resize=SetWinEventHook(EVENT_SYSTEM_MOVESIZESTART,EVENT_SYSTEM_MOVESIZEEND,NULL,observe_event,watched_pid,0,WINEVENT_OUTOFCONTEXT);
    HWINEVENTHOOK layout=SetWinEventHook(EVENT_OBJECT_SHOW,EVENT_OBJECT_LOCATIONCHANGE,NULL,observe_event,watched_pid,0,WINEVENT_OUTOFCONTEXT);
    printf("{\"kind\":\"guest_meta\",\"qpc_ns\":%llu,\"guest_pid\":%lu,\"resize_hook\":%d,\"layout_hook\":%d}\n",
           (unsigned long long)ticks(),(unsigned long)watched_pid,resize!=NULL,layout!=NULL);fflush(stdout);
    uint64_t until=ticks()+(uint64_t)seconds*UINT64_C(1000000000),next_discovery=0,next_sample=0;
    do{
        MSG msg;
        for(unsigned n=0;n<128&&PeekMessageW(&msg,NULL,0,0,PM_REMOVE);n++)DispatchMessageW(&msg);
        uint64_t now=ticks();
        if(now>=next_discovery){rediscover();next_discovery=now+UINT64_C(100000000);}
        if(now>=next_sample){snapshot();next_sample=now+UINT64_C(10000000);}
        MsgWaitForMultipleObjectsEx(0,NULL,5,QS_ALLINPUT,MWMO_INPUTAVAILABLE);
    }while(ticks()<until&&IsWindow(slots[FRAME]));
    puts("{\"kind\":\"guest_end\"}");fflush(stdout);
    if(layout)UnhookWinEvent(layout);
    if(resize)UnhookWinEvent(resize);
    SetThreadDpiAwarenessContext(original);
    return 0;
}
