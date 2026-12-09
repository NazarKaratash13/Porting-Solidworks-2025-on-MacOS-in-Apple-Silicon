/* Two-process foreground fixture for run_focus_fixture.py.
 *
 * Focus.exe <dir> A  shows a window, then, when <dir>\popup1 appears, a new
 *                    top-level window without Win32 activation, and when
 *                    <dir>\popup2 appears, one shown with SW_SHOW.
 * Focus.exe <dir> B  shows a window.
 * Both exit when <dir>\quit appears.  Each step is printed with a flush, so
 * the host can check which macOS application is in front after it.
 */
#include <windows.h>
#include <stdio.h>

static LRESULT CALLBACK proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp)
{
    return DefWindowProcW(hwnd, msg, wp, lp);
}

static HWND window(const wchar_t *title, int x, int show)
{
    HWND hwnd = CreateWindowExW(0, L"CADNativeUIFocus", title, WS_OVERLAPPEDWINDOW,
                                x, 120, 360, 220, NULL, NULL, GetModuleHandleW(NULL), NULL);
    if (hwnd)
    {
        ShowWindow(hwnd, show);
        UpdateWindow(hwnd);
    }
    return hwnd;
}

static BOOL exists(const wchar_t *dir, const wchar_t *name)
{
    wchar_t path[MAX_PATH];
    swprintf(path, MAX_PATH, L"%ls\\%ls", dir, name);
    return GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
}

/* Pump messages until the host creates <dir>\name; FALSE on quit or timeout. */
static BOOL wait_for(const wchar_t *dir, const wchar_t *name)
{
    DWORD start = GetTickCount();
    while (GetTickCount() - start < 60000)
    {
        MSG msg;
        while (PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE))
        {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        if (exists(dir, name)) return TRUE;
        if (exists(dir, L"quit")) return FALSE;
        MsgWaitForMultipleObjects(0, NULL, FALSE, 50, QS_ALLINPUT);
    }
    return FALSE;
}

int wmain(int argc, wchar_t **argv)
{
    WNDCLASSW cls = {0};
    BOOL a;

    if (argc != 3) return 2;
    a = argv[2][0] == L'A';
    cls.lpfnWndProc = proc;
    cls.hInstance = GetModuleHandleW(NULL);
    cls.hCursor = LoadCursorW(NULL, (LPCWSTR)IDC_ARROW);
    cls.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
    cls.lpszClassName = L"CADNativeUIFocus";
    if (!RegisterClassW(&cls)) return 3;

    if (!window(a ? L"Focus A" : L"Focus B", a ? 80 : 480, SW_SHOW)) return 4;
    printf("%s shown\n", a ? "A" : "B");
    fflush(stdout);
    if (a)
    {
        if (!wait_for(argv[1], L"popup1")) return 5;
        if (!window(L"Focus A popup (no activation)", 160, SW_SHOWNOACTIVATE)) return 6;
        printf("A popup1 shown foreground=%p\n", (void *)GetForegroundWindow());
        fflush(stdout);
        if (!wait_for(argv[1], L"popup2")) return 7;
        if (!window(L"Focus A popup (SW_SHOW)", 240, SW_SHOW)) return 8;
        printf("A popup2 shown foreground=%p\n", (void *)GetForegroundWindow());
        fflush(stdout);
    }
    wait_for(argv[1], L"quit");
    printf("%s done\n", a ? "A" : "B");
    return 0;
}
