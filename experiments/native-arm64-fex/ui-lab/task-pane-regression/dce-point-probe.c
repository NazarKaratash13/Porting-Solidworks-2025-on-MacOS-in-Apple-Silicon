/* Scoped diagnostic of a newly acquired cached DCE, not the app's actual paint DC. */
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <wingdi.h>
#include <limits.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

static POINT point;
static DWORD cad_pid;
static HWND frame;

static DWORD pid_of(HWND hwnd)
{
    DWORD pid = 0;
    if (hwnd) GetWindowThreadProcessId(hwnd, &pid);
    return pid;
}

static BOOL CALLBACK pick_frame(HWND hwnd, LPARAM unused)
{
    RECT rect, previous;
    WCHAR title[512];
    (void)unused;
    if (pid_of(hwnd) != cad_pid || GetWindow(hwnd, GW_OWNER) || !IsWindowVisible(hwnd) ||
        !GetWindowTextW(hwnd, title, 512) || !wcsstr(title, L"SOLIDWORKS") || !GetWindowRect(hwnd, &rect))
        return TRUE;
    if (!frame || !GetWindowRect(frame, &previous) ||
        (int64_t)(rect.right - rect.left) * (rect.bottom - rect.top) >
        (int64_t)(previous.right - previous.left) * (previous.bottom - previous.top))
        frame = hwnd;
    return TRUE;
}

static void clip_probe(HWND w,UINT flags)
{
    /* Separate cached DC: never modify an app-owned DC, draw, erase or validate its update. */
    HDC dc=GetDCEx(w,NULL,DCX_CACHE|flags);
    if(!dc){wprintf(L"cached_dc flags=%08x failed\n",flags);return;}
    RECT box={0},sysbounds={0},update={0};
    POINT origin={0};
    HRGN sys=CreateRectRgn(0,0,0,0);
    int own=GetClipBox(dc,&box);
    BOOL have_origin=GetDCOrgEx(dc,&origin);
    int raw=sys?GetRandomRgn(dc,sys,SYSRGN):-1;
    int type=raw==1?GetRgnBox(sys,&sysbounds):0;
    BOOL covers=raw==1?PtInRegion(sys,point.x,point.y):FALSE;
    BOOL dirty=GetUpdateRect(w,&update,FALSE);
    wprintf(L"cached_dc flags=%08x client_clip_type=%d client_clip=%ld,%ld,%ld,%ld "
            L"origin_valid=%d origin=%ld,%ld sysrgn_status=%d sysrgn_type=%d "
            L"sysrgn_bbox=%ld,%ld,%ld,%ld covers_probe_point=%d has_update=%d "
            L"update_client=%ld,%ld,%ld,%ld\n",flags,own,box.left,box.top,box.right,box.bottom,
            have_origin,origin.x,origin.y,raw,type,sysbounds.left,sysbounds.top,
            sysbounds.right,sysbounds.bottom,covers,dirty,update.left,update.top,update.right,update.bottom);
    if(sys)DeleteObject(sys);
    ReleaseDC(w,dc);
}

static void record(HWND hwnd, const WCHAR *what, BOOL require_intersection)
{
    RECT rect;
    WCHAR classname[256] = {0};
    DWORD flags = 0;
    COLORREF key = 0;
    BYTE alpha = 0;
    if (!GetWindowRect(hwnd, &rect) || (require_intersection && !PtInRect(&rect, point))) return;

    HWND parent = GetAncestor(hwnd, GA_PARENT);
    HWND owner = GetWindow(hwnd, GW_OWNER);
    LONG_PTR style = GetWindowLongPtrW(hwnd, GWL_STYLE);
    LONG_PTR exstyle = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
    GetClassNameW(hwnd, classname, 256);
    BOOL got = FALSE;
    DWORD last_error = ERROR_SUCCESS;
    if (exstyle & WS_EX_LAYERED)
    {
        SetLastError(ERROR_SUCCESS);
        got = GetLayeredWindowAttributes(hwnd, &key, &alpha, &flags);
        if (!got) last_error = GetLastError();
    }
    wprintf(L"%ls hwnd=%p class=%ls pid=%lu parent=%p parent_pid=%lu owner=%p owner_pid=%lu "
            L"rect=%ld,%ld,%ld,%ld visible=%d enabled=%d style=%08lx ex=%08lx dpi=%u ",
            what, hwnd, classname, pid_of(hwnd), parent, pid_of(parent), owner, pid_of(owner),
            rect.left, rect.top, rect.right, rect.bottom, IsWindowVisible(hwnd), IsWindowEnabled(hwnd),
            (unsigned long)style, (unsigned long)exstyle, GetDpiForWindow(hwnd));
    if (got)
        wprintf(L"get_lwa=1 flags=%04lx alpha=%u rgb=%u,%u,%u active_key=%d\n",
                flags, alpha, GetRValue(key), GetGValue(key), GetBValue(key), !!(flags & LWA_COLORKEY));
    else
        wprintf(L"get_lwa=0 query_attempted=%d last_error=%lu\n", !!(exstyle & WS_EX_LAYERED), last_error);
}

static BOOL CALLBACK child(HWND hwnd, LPARAM unused)
{
    (void)unused;
    if (IsWindowVisible(hwnd)) record(hwnd, L"descendant", TRUE);
    return TRUE;
}

static BOOL CALLBACK owned(HWND hwnd, LPARAM unused)
{
    (void)unused;
    if (hwnd != frame && GetAncestor(hwnd, GA_ROOTOWNER) == frame && IsWindowVisible(hwnd))
    {
        record(hwnd, L"owned-top", TRUE);
        EnumChildWindows(hwnd, child, 0);
    }
    return TRUE;
}

static BOOL coordinate(const WCHAR *argument, LONG *out)
{
    WCHAR *end;
    errno = 0;
    long value = wcstol(argument, &end, 10);
    if (end == argument || *end || errno == ERANGE) return FALSE;
    *out = value;
    return TRUE;
}

int wmain(int argc, WCHAR **argv)
{
    WCHAR *end;
    if (argc != 4 || GetFileAttributesW(L"Z:\\egp-pane-toggle.allow")==INVALID_FILE_ATTRIBUTES || !coordinate(argv[2], &point.x) || !coordinate(argv[3], &point.y))
    {
        fwprintf(stderr, L"Usage: point-owner.exe SOLIDWORKS_GUEST_PID WIN32_SCREEN_X WIN32_SCREEN_Y\n");
        return 2;
    }
    errno = 0;
    cad_pid = wcstoul(argv[1], &end, 10);
    if (!cad_pid || end == argv[1] || *end || errno == ERANGE) return 2;
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, cad_pid);
    if (!process) return 3;
    WCHAR path[512];
    DWORD length = 512;
    BOOL is_cad = QueryFullProcessImageNameW(process, 0, path, &length) &&
                  !lstrcmpiW(path, L"C:\\Program Files\\SOLIDWORKS\\SLDWORKS.exe");
    CloseHandle(process);
    if (!is_cad) return 3;

    if (!SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE)) return 4;
    EnumWindows(pick_frame, 0);
    if (!frame) return 5;
    wprintf(L"point=%ld,%ld cad_pid=%lu frame=%p\n", point.x, point.y, cad_pid, frame);
    record(frame, L"frame", FALSE);
    HWND hit = WindowFromPoint(point);
    if (hit && GetAncestor(hit, GA_ROOTOWNER) == frame)
    {
        WCHAR classname[256];
        GetClassNameW(hit,classname,256);
        record(hit,L"hit",FALSE);
        HWND parent=GetAncestor(hit,GA_PARENT);
        if (pid_of(hit)!=cad_pid || pid_of(parent)!=cad_pid ||
            wcscmp(classname,L"Shell DocObject View")) return 6;
        clip_probe(hit,0);
        clip_probe(hit,DCX_CLIPSIBLINGS|DCX_CLIPCHILDREN);
    }
    else {wprintf(L"hit=outside-cad-tree\n");return 6;}
    EnumChildWindows(frame, child, 0);
    EnumWindows(owned, 0);
    return 0;
}
