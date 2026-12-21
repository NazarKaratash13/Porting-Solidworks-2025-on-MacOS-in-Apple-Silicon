/* SOLIDWORKS 2025 SP5. The initial Options sheet can be restored at 1072x882
 * physical pixels even on a 192 DPI desktop. Let MFC lay out its own controls
 * once at show time. Don't change font metrics, the registry or other dialogs. */
#ifndef CAD_RETINA_DIALOGS_H
#define CAD_RETINA_DIALOGS_H
#define DIALOG_TIMER 4
static HWINEVENTHOOK dialog_hook;
static HWND shown_dialog;

static BOOL retina_fit(RECT *rect, const RECT *work, LONG width, LONG height)
{
    LONG w = rect->right - rect->left, h = rect->bottom - rect->top;
    LONG x, y;
    if (w <= 0 || h <= 0 || work->right <= work->left || work->bottom <= work->top) return FALSE;
    width = max(w, min(width, work->right - work->left));
    height = max(h, min(height, work->bottom - work->top));
    if ((width == w && height == h) || width > work->right - work->left ||
        height > work->bottom - work->top) return FALSE;
    x = max(work->left, min(rect->left - (width - w) / 2, work->right - width));
    y = max(work->top, min(rect->top - (height - h) / 2, work->bottom - height));
    *rect = (RECT){x, y, x + width, y + height};
    return TRUE;
}

static BOOL class_matches(HWND hwnd, const WCHAR *name)
{
    WCHAR actual[48];
    return hwnd && GetClassNameW(hwnd, actual, ARRAYSIZE(actual)) && !wcscmp(actual, name);
}

static void fit_retina_dialog(HWND hwnd)
{
    RECT rect;
    MONITORINFO monitor = {.cbSize = sizeof(monitor)};
    LONG width, height;

    if (!class_matches(hwnd, L"#32770") || GetWindow(hwnd, GW_OWNER) != frame_hwnd ||
        !(GetWindowLongW(hwnd, GWL_STYLE) & WS_THICKFRAME) || !IsWindowVisible(hwnd) ||
        IsIconic(hwnd) || IsZoomed(hwnd) || GetDpiForWindow(hwnd) != 192) return;
    if (class_matches(GetDlgItem(hwnd, 80), WC_TREEVIEWW) &&
        class_matches(GetDlgItem(hwnd, 1849), WC_TABCONTROLW) &&
        class_matches(GetDlgItem(hwnd, 1904), L"Button"))
    {
        /* 402 px of tree and margins + up to 1041 px of controls on Drawings.
         * Leave room for the scrollbar and translated captions. */
        width = 1568;
        height = 1600;
    }
    else if (class_matches(GetDlgItem(hwnd, 45641), L"RichEdit20W") &&
             class_matches(GetDlgItem(hwnd, 3000), L"Button") &&
             class_matches(GetDlgItem(hwnd, 3424), L"Button"))
    {
        /* The inertia tensor heading needs more than the stock 818 px. */
        width = 1320;
        height = 0;
    }
    else return;
    if (!GetWindowRect(hwnd, &rect) || !GetMonitorInfoW(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONULL), &monitor) ||
        !retina_fit(&rect, &monitor.rcWork, width, height)) return;
    SetWindowPos(hwnd, NULL, rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top,
                 SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER | SWP_ASYNCWINDOWPOS);
}

static void on_dialog_timer(void)
{
    HWND hwnd = shown_dialog;
    DWORD pid = 0;
    DPI_AWARENESS_CONTEXT previous;
    KillTimer(bridge_window, DIALOG_TIMER);
    shown_dialog = NULL;
    if (closing || !hwnd || !frame_hwnd || GetWindowThreadProcessId(hwnd, &pid) != frame_thread ||
        pid != frame_process) return;
    previous = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    if (!previous) return;
    fit_retina_dialog(hwnd);
    SetThreadDpiAwarenessContext(previous);
}

static void CALLBACK dialog_shown(HWINEVENTHOOK hook, DWORD event, HWND hwnd, LONG object, LONG child,
                                  DWORD thread, DWORD tick)
{
    (void)hook; (void)tick;
    if (event != EVENT_OBJECT_SHOW || !hwnd || object != OBJID_WINDOW || child != CHILDID_SELF ||
        closing || !frame_hwnd || hwnd == frame_hwnd || thread != frame_thread ||
        (GetWindowLongW(hwnd, GWL_STYLE) & WS_CHILD) || !class_matches(hwnd, L"#32770") ||
        GetWindow(hwnd, GW_OWNER) != frame_hwnd) return;
    /* A sheet can restore its remembered rectangle just after the show event.
     * Wait for the first layout and revalidate the owner and controls. */
    shown_dialog = hwnd;
    SetTimer(bridge_window, DIALOG_TIMER, 60, NULL);
}

static HWINEVENTHOOK watch_dialogs(void)
{
    const WCHAR *name = _wgetenv(L"CADNATIVEUI_APP_NAME");
    const WCHAR *disable = _wgetenv(L"CADNATIVEUI_STOCK_DIALOGS");
    if (!frame_process || !frame_thread || !name || wcscmp(name, L"SOLIDWORKS 2025") ||
        (disable && disable[0] == L'1')) return NULL;
    /* Wine requires a DLL for thread-specific hooks in another process.
     * Subscribe only to this process and filter its UI thread in the callback. */
    return SetWinEventHook(EVENT_OBJECT_SHOW, EVENT_OBJECT_SHOW, NULL, dialog_shown,
                           frame_process, 0, WINEVENT_OUTOFCONTEXT);
}
#endif
