/* Out-of-context observation of one disposable guest process. */
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <wchar.h>

static DWORD pid;
static unsigned windows, menus, events, dropped;
/* A SOLIDWORKS part alone can have 645 HWNDs. Dialogs must fit as well.
 * Report overflow only after seeing another item, including in child walks. */
enum { MAX_WINDOWS = 4096, MAX_MENUS = 800 };
static BOOL truncated;

static void json_text(const WCHAR *text)
{
    char bytes[4096];
    int length = WideCharToMultiByte(CP_UTF8, 0, text, -1, bytes, sizeof(bytes), NULL, NULL);
    putchar('"');
    for (int i = 0; i + 1 < length; ++i)
    {
        unsigned char c = (unsigned char)bytes[i];
        if (c == '"' || c == '\\') putchar('\\');
        if (c < 32) printf("\\u%04x", c);
        else putchar(c);
    }
    putchar('"');
}

static void rectangle(const RECT *r)
{
    printf("[%ld,%ld,%ld,%ld]", r->left, r->top, r->right, r->bottom);
}

static unsigned long long number(const void *p)
{
    return (unsigned long long)(uintptr_t)p;
}

static void menu_tree(HWND hwnd, HMENU menu, int depth)
{
    if (!menu) return;
    if (depth == 8) { truncated = TRUE; return; }
    int count = GetMenuItemCount(menu);
    for (int i = 0; i < count; i++)
    {
        if (menus >= MAX_MENUS) { truncated = TRUE; return; }
        WCHAR label[256] = {0};
        MENUITEMINFOW info = {.cbSize = sizeof(info), .fMask = MIIM_ID|MIIM_FTYPE|MIIM_STATE|MIIM_SUBMENU|MIIM_STRING,
                              .dwTypeData = label, .cch = ARRAYSIZE(label)};
        if (!GetMenuItemInfoW(menu, i, TRUE, &info) || (info.fType & MFT_SEPARATOR)) continue;
        RECT rect;
        printf("{\"kind\":\"menu\",\"hwnd\":%llu,\"menu\":%llu,\"position\":%d,\"id\":%u,"
               "\"enabled\":%d,\"owner_drawn\":%d,\"submenu\":%llu,\"label\":",
               number(hwnd), number(menu), i, info.wID, !(info.fState & MFS_DISABLED),
               !!(info.fType & MFT_OWNERDRAW), number(info.hSubMenu));
        json_text(label);
        if (GetMenuItemRect(hwnd, menu, i, &rect))
        {
            printf(",\"rect\":");
            rectangle(&rect);
        }
        puts("}");
        menus++;
        menu_tree(hwnd, info.hSubMenu, depth + 1);
    }
}

static BOOL CALLBACK window_row(HWND hwnd, LPARAM parent)
{
    DWORD owner = 0;
    DWORD thread = GetWindowThreadProcessId(hwnd, &owner);
    if (owner != pid) return TRUE;
    if (windows >= MAX_WINDOWS) { truncated = TRUE; return FALSE; }
    RECT rect, clip;
    WCHAR kind[128] = {0}, label[256] = {0};
    if (!GetWindowRect(hwnd, &rect)) return TRUE;
    GetClassNameW(hwnd, kind, ARRAYSIZE(kind));
    GetWindowTextW(hwnd, label, ARRAYSIZE(label));
    clip = rect;
    for (HWND ancestor = parent ? GetParent(hwnd) : NULL; ancestor; ancestor = GetParent(ancestor))
    {
        RECT client;
        if (!GetClientRect(ancestor, &client)) break;
        POINT points[2] = {{client.left, client.top}, {client.right, client.bottom}};
        if (!ClientToScreen(ancestor, &points[0]) || !ClientToScreen(ancestor, &points[1])) break;
        client = (RECT){points[0].x, points[0].y, points[1].x, points[1].y};
        IntersectRect(&clip, &clip, &client);
        if (ancestor == (HWND)parent) break;
    }
    POINT center = {(rect.left + rect.right)/2, (rect.top + rect.bottom)/2};
    printf("{\"kind\":\"window\",\"hwnd\":%llu,\"parent\":%llu,\"owner\":%llu,\"previous\":%llu,"
           "\"pid\":%lu,\"thread\":%lu,\"id\":%d,\"style\":%lu,\"exstyle\":%lu,"
           "\"visible\":%d,\"enabled\":%d,\"hit\":%llu,\"class\":",
           number(hwnd), number(parent ? GetParent(hwnd) : NULL), number(GetWindow(hwnd,GW_OWNER)),
           number(GetWindow(hwnd,GW_HWNDPREV)), owner, thread, GetDlgCtrlID(hwnd),
           (unsigned long)GetWindowLongW(hwnd,GWL_STYLE),(unsigned long)GetWindowLongW(hwnd,GWL_EXSTYLE),
           IsWindowVisible(hwnd), IsWindowEnabled(hwnd), number(WindowFromPoint(center)));
    json_text(kind);
    if (!parent)
    {
        MONITORINFO info = {.cbSize = sizeof(info)};
        printf(",\"dpi\":%u,\"maximized\":%d", GetDpiForWindow(hwnd), IsZoomed(hwnd));
        if (GetMonitorInfoW(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONULL), &info))
        {
            printf(",\"work\":");
            rectangle(&info.rcWork);
        }
    }
    if (IsWindowVisible(hwnd) && !wcscmp(kind, L"Button"))
    {
        DWORD_PTR check = 0;
        DWORD type = GetWindowLongW(hwnd, GWL_STYLE) & BS_TYPEMASK;
        if ((type == BS_CHECKBOX || type == BS_AUTOCHECKBOX || type == BS_RADIOBUTTON ||
             type == BS_AUTORADIOBUTTON) && SendMessageTimeoutW(hwnd, BM_GETCHECK, 0, 0,
                 SMTO_ABORTIFHUNG | SMTO_BLOCK, 100, &check))
            printf(",\"checked\":%llu", (unsigned long long)check);
    }
    printf(",\"label\":");
    json_text(label);
    printf(",\"rect\":");
    rectangle(&rect);
    printf(",\"clip\":");
    rectangle(&clip);
    if (IsWindowVisible(hwnd) && !wcscmp(kind, L"RichEdit20W"))
    {
        WCHAR content[1024] = {0};
        DWORD_PTR length = 0;
        if (SendMessageTimeoutW(hwnd, WM_GETTEXT, ARRAYSIZE(content), (LPARAM)content,
                               SMTO_ABORTIFHUNG | SMTO_BLOCK, 100, &length) && length)
        {
            printf(",\"content\":");
            json_text(content);
        }
    }
    puts("}");
    windows++;
    if (!parent)
    {
        menu_tree(hwnd, GetMenu(hwnd), 0);
        EnumChildWindows(hwnd, window_row, (LPARAM)hwnd);
    }
    return TRUE;
}

static void CALLBACK event_row(HWINEVENTHOOK hook, DWORD event, HWND hwnd, LONG object, LONG child,
                               DWORD thread, DWORD tick)
{
    (void)hook;
    if (!hwnd) return;
    if (events == 1600)
    {
        dropped++;
        return;
    }
    events++;
    printf("{\"kind\":\"event\",\"event\":%lu,\"hwnd\":%llu,\"object\":%ld,\"child\":%ld,"
           "\"thread\":%lu,\"guest_tick_ms\":%lu}\n", event, number(hwnd), object, child, thread, tick);
}

int wmain(int argc, WCHAR **argv)
{
    if (argc != 3 && argc != 4) return 2;
    WCHAR *end;
    pid = wcstoul(argv[1], &end, 10);
    if (!pid || *end) return 2;
    if (!SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)) return 3;
    if (argc == 3 && !wcscmp(argv[2], L"snapshot"))
    {
        if (!EnumWindows(window_row, 0)) truncated = TRUE;
        printf("{\"kind\":\"complete\",\"windows\":%u,\"menus\":%u,\"truncated\":%d}\n",
               windows, menus, truncated);
        return 0;
    }
    if (argc == 4 && !wcscmp(argv[2], L"ping"))
    {
        HWND frame = (HWND)(uintptr_t)wcstoull(argv[3], &end, 10);
        DWORD owner = 0;
        DWORD_PTR reply;
        if (*end || !frame || !GetWindowThreadProcessId(frame, &owner) || owner != pid) return 4;
        SetLastError(ERROR_SUCCESS);
        BOOL responded = SendMessageTimeoutW(frame, WM_NULL, 0, 0, SMTO_ABORTIFHUNG|SMTO_BLOCK, 800, &reply) != 0;
        DWORD error = GetLastError();
        printf("{\"responded\":%d,\"error\":%lu,\"window_hung\":%d}\n",
               responded, error, IsHungAppWindow(frame));
        return 0;
    }
    if (argc != 4 || wcscmp(argv[2],L"watch")) return 2;
    DWORD duration = wcstoul(argv[3], &end, 10);
    if (*end || duration < 100 || duration > 10000) return 2;
    HWINEVENTHOOK geometry = SetWinEventHook(EVENT_OBJECT_CREATE, EVENT_OBJECT_NAMECHANGE,
                                            NULL, event_row, pid, 0, WINEVENT_OUTOFCONTEXT);
    HWINEVENTHOOK menu = SetWinEventHook(EVENT_SYSTEM_MENUSTART, EVENT_SYSTEM_MENUPOPUPEND,
                                        NULL, event_row, pid, 0, WINEVENT_OUTOFCONTEXT);
    printf("{\"kind\":\"ready\",\"geometry\":%d,\"menu\":%d}\n", !!geometry, !!menu);
    fflush(stdout);
    ULONGLONG until = GetTickCount64() + duration;
    while ((geometry || menu) && GetTickCount64() < until)
    {
        MSG msg;
        for (unsigned i = 0; i < 128 && PeekMessageW(&msg,NULL,0,0,PM_REMOVE); i++)
        {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        MsgWaitForMultipleObjects(0,NULL,FALSE,40,QS_ALLINPUT);
    }
    if (menu) UnhookWinEvent(menu);
    if (geometry) UnhookWinEvent(geometry);
    printf("{\"kind\":\"complete\",\"events\":%u,\"dropped\":%u}\n", events, dropped);
    return 0;
}
