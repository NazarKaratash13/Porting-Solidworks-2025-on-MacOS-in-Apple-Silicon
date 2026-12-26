/* A program that goes wrong in one chosen way, for tests/test_incidents.py. */
#include <windows.h>
#include <commctrl.h>
#include <wchar.h>

typedef void (*callback)(int);

__declspec(dllexport) __attribute__((noinline)) void faulty_read(volatile int *at) { *at += 1; Sleep(0); }
__declspec(dllexport) __attribute__((noinline)) void faulty_caller(volatile int *at) { faulty_read(at); Sleep(0); }
__declspec(dllexport) __attribute__((noinline)) void faulty_jump(callback to) { to(1); Sleep(0); }

static BOOL paints = TRUE;

/* A window that never paints gets WM_PAINT for ever and no timer message. */
static DWORD WINAPI leave(void *unused) { (void)unused; Sleep(9000); ExitProcess(0); }

static LRESULT CALLBACK proc(HWND window, UINT message, WPARAM w, LPARAM l)
{
    if (message == WM_TIMER && w == 1) Sleep(4000);           /* hangs, then answers again */
    if (message == WM_TIMER) return KillTimer(window, w);
    if (message == WM_PAINT && !paints) return 0;             /* leaves the update region */
    return DefWindowProcW(window, message, w, l);
}

int wmain(int argc, WCHAR **argv)
{
    WNDCLASSW cls = {.lpfnWndProc = proc, .hInstance = GetModuleHandleW(NULL), .lpszClassName = L"Faulty", .hbrBackground = (HBRUSH)6};
    WNDCLASSW tabs = cls;
    const WCHAR *mode = argc > 1 ? argv[1] : L"";
    HWND window, panel;
    MSG msg;

    if (!wcscmp(mode, L"read")) faulty_caller((int *)0x10);
    if (!wcscmp(mode, L"jump")) faulty_jump((callback)(ULONG_PTR)0x61600007460ull);
    if (!wcscmp(mode, L"exit")) return 7;
    RegisterClassW(&cls);
    tabs.lpszClassName = L"Task Pane Tabs Wnd";
    RegisterClassW(&tabs);
    window = CreateWindowW(L"Faulty", L"SECRET.SLDPRT", WS_OVERLAPPEDWINDOW | WS_VISIBLE | WS_CLIPCHILDREN, 50, 50, 600, 400, NULL, NULL, NULL, NULL);
    /* Like the main window of SOLIDWORKS: its own title bar. CreateWindow adds WS_CAPTION by itself. */
    SetWindowLongW(window, GWL_STYLE, (GetWindowLongW(window, GWL_STYLE) & ~WS_CAPTION) | WS_BORDER);
    panel = CreateWindowW(L"Static", L"", WS_CHILD | WS_VISIBLE, 0, 0, 200, 200, window, NULL, NULL, NULL);
    CreateWindowW(L"Button", L"fits", WS_CHILD | WS_VISIBLE, 10, 10, 80, 24, panel, (HMENU)11, NULL, NULL);
    if (!wcscmp(mode, L"defects"))
    {
        CreateWindowW(L"Button", L"out", WS_CHILD | WS_VISIBLE, 190, 40, 80, 24, panel, (HMENU)12, NULL, NULL);
        CreateWindowW(L"Static", L"view", WS_CHILD | WS_VISIBLE, 250, 0, 300, 300, window, NULL, NULL, NULL);
        CreateWindowW(L"Task Pane Tabs Wnd", L"", WS_CHILD | WS_VISIBLE, 500, 10, 40, 200, window, (HMENU)13, NULL, NULL);
        SetWindowPos(GetDlgItem(window, 13), HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE);
        /* A document in the background: its cut-off button is under the panel of the other one. */
        panel = CreateWindowW(L"Static", L"", WS_CHILD | WS_VISIBLE, 0, 220, 200, 100, window, (HMENU)14, NULL, NULL);
        CreateWindowW(L"Button", L"behind", WS_CHILD | WS_VISIBLE, 190, 10, 80, 24, panel, (HMENU)15, NULL, NULL);
        CreateWindowW(L"Static", L"", WS_CHILD | WS_VISIBLE, 0, 220, 200, 100, window, (HMENU)16, NULL, NULL);
        SetWindowPos(panel, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE);
        paints = FALSE;
        InvalidateRect(window, NULL, FALSE);
    }
    if (!wcscmp(mode, L"hang")) SetTimer(window, 1, 1500, NULL);
    CreateThread(NULL, 0, leave, NULL, 0, NULL);
    while (GetMessageW(&msg, NULL, 0, 0) > 0) DispatchMessageW(&msg);
    return 0;
}
