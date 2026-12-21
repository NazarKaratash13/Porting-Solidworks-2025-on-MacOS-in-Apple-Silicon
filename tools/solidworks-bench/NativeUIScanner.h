#pragma once

/* One read-only snapshot of the original Win32 controls in SOLIDWORKS. */
struct ui_snapshot {
    HWND frame;
    DWORD process;
    unsigned count;
    BOOL truncated;
};

static BOOL CALLBACK scan_window(HWND window, LPARAM data)
{
    struct ui_snapshot *scan = (void *)data;
    DWORD process = 0;
    GetWindowThreadProcessId(window, &process);
    if (process != scan->process || !IsWindowVisible(window)) return TRUE;
    if (scan->count >= 2048)
    {
        scan->truncated = TRUE;
        return FALSE;
    }

    RECT bounds = {0};
    WCHAR class_name[256] = {0}, title[512] = {0};
    GetWindowRect(window, &bounds);
    GetClassNameW(window, class_name, ARRAYSIZE(class_name));
    GetWindowTextW(window, title, ARRAYSIZE(title));
    printf("%s{\"hwnd\":\"%p\",\"parent\":\"%p\",\"class\":", scan->count++ ? "," : "",
           window, GetAncestor(window, GA_PARENT));
    live_string(class_name);
    fputs(",\"title\":", stdout);
    live_string(*title ? title : NULL);
    printf(",\"enabled\":%s,\"dpi\":%u,\"bounds\":[%ld,%ld,%ld,%ld]}",
           IsWindowEnabled(window) ? "true" : "false", GetDpiForWindow(window),
           bounds.left, bounds.top, bounds.right, bounds.bottom);
    return TRUE;
}

static BOOL CALLBACK scan_top_level(HWND window, LPARAM data)
{
    struct ui_snapshot *scan = (void *)data;
    const unsigned count = scan->count;
    if (!scan_window(window, data)) return FALSE;
    if (scan->count != count) EnumChildWindows(window, scan_window, data);
    return !scan->truncated;
}

static void scan_menu(HMENU menu, unsigned depth, unsigned *remaining)
{
    if (!menu) { fputs("null", stdout); return; }
    putchar('[');
    int count = GetMenuItemCount(menu);
    for (int index = 0; index < count && *remaining && depth < 12; ++index)
    {
        if (index) putchar(',');
        --*remaining;
        WCHAR title[512] = {0};
        GetMenuStringW(menu, index, title, ARRAYSIZE(title), MF_BYPOSITION);
        printf("{\"id\":%u,\"state\":%u,\"title\":", GetMenuItemID(menu, index),
               GetMenuState(menu, index, MF_BYPOSITION));
        live_string(*title ? title : NULL);
        fputs(",\"submenu\":", stdout);
        scan_menu(GetSubMenu(menu, index), depth + 1, remaining);
        putchar('}');
    }
    putchar(']');
}

static int scan_native_ui(IDispatch *app)
{
    struct ui_snapshot scan = {.frame = com_frame_window(app)};
    if (scan.frame) GetWindowThreadProcessId(scan.frame, &scan.process);
    if (!scan.process) return live_error("SOLIDWORKS Win32 frame was unavailable", E_FAIL);
    printf(LIVE_FRAME "{\"ok\":true,\"scanner\":\"NativeUI Scanner (live Win32)\",\"process\":%lu,"
           "\"frame\":\"%p\",\"windows\":[", scan.process, scan.frame);
    EnumWindows(scan_top_level, (LPARAM)&scan);
    printf("],\"window_count\":%u,\"truncated\":%s,\"win32_menu\":", scan.count,
           scan.truncated ? "true" : "false");
    unsigned remaining = 2048;
    scan_menu(GetMenu(scan.frame), 0, &remaining);
    printf(",\"menu_truncated\":%s}", remaining ? "false" : "true");
    return scan.count ? 0 : 4;
}
