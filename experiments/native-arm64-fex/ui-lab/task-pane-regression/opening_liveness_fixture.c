/* Bounded non-mutating WM_NULL poll on the exact fixture main frame during document open. */
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

static DWORD target;
static HWND main_frame;

static BOOL CALLBACK choose_frame(HWND window,LPARAM unused)
{
    DWORD pid;
    WCHAR kind[64];
    (void)unused;
    if (!GetWindowThreadProcessId(window,&pid)||pid!=target||
        !IsWindowVisible(window)||GetWindow(window,GW_OWNER)||
        !GetClassNameW(window,kind,64)||wcsncmp(kind,L"Afx:",4)) return TRUE;
    if (main_frame) {main_frame=NULL;return FALSE;}
    main_frame=window;
    return TRUE;
}
int wmain(int argc,WCHAR **argv)
{
    WCHAR *end;
    if(argc!=2||GetFileAttributesW(L"Z:\\egp-opening-probe.allow")==INVALID_FILE_ATTRIBUTES)return 2;
    target=wcstoul(argv[1],&end,10);
    if(!target||*end)return 2;
    HANDLE p=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,target);
    if(!p)return 3;
    WCHAR name[512];
    DWORD length=512;
    if(!QueryFullProcessImageNameW(p,0,name,&length)||lstrcmpiW(name,L"C:\\Program Files\\SOLIDWORKS\\SLDWORKS.exe")||
       !EnumWindows(choose_frame,0)||!main_frame){CloseHandle(p);return 3;}
    DWORD frame_tid=GetWindowThreadProcessId(main_frame,NULL);
    if(!frame_tid){CloseHandle(p);return 3;}
    printf("ready pid=%lu tid=%lu hwnd=%p\n",(unsigned long)target,(unsigned long)frame_tid,(void *)main_frame);
    fflush(stdout);
    const ULONGLONG deadline=GetTickCount64()+75000;
    while(GetTickCount64()<deadline&&WaitForSingleObject(p,0)==WAIT_TIMEOUT)
    {
        DWORD pid=0;
        if(GetFileAttributesW(L"Z:\\egp-opening-probe.allow")==INVALID_FILE_ATTRIBUTES||
           GetWindowThreadProcessId(main_frame,&pid)!=frame_tid||pid!=target)break;
        ULONGLONG t=GetTickCount64();
        SetLastError(ERROR_SUCCESS);
        BOOL responded=!!SendMessageTimeoutW(main_frame,WM_NULL,0,0,SMTO_BLOCK|SMTO_ABORTIFHUNG,100,NULL);
        DWORD error=GetLastError();
        ULONGLONG duration=GetTickCount64()-t;
        printf("tick=%llu reply=%d duration_ms=%llu error=%lu\n",
               (unsigned long long)t,responded,(unsigned long long)duration,(unsigned long)error);
        fflush(stdout);
        Sleep(180);
    }
    CloseHandle(p);
    return 0;
}
