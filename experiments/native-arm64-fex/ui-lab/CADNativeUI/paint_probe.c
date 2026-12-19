/* paint_probe.exe HWND DLL [close|pm]: run paint_probe_hook.c's probe in the thread that owns HWND,
 * then optionally post WM_CLOSE to HWND; pm limits the probe to PropertyManager pages. */
#include <windows.h>
#include <stdio.h>

int wmain(int argc, wchar_t **argv)
{
    if (argc != 3 && argc != 4) { fputs("usage: paint_probe HWND DLL [close|pm]\n", stderr); return 2; }
    HWND hwnd = (HWND)(ULONG_PTR)_wcstoui64(argv[1], NULL, 0);
    HMODULE dll = LoadLibraryW(argv[2]);
    HOOKPROC proc = dll ? (HOOKPROC)GetProcAddress(dll, "paint_probe_proc") : NULL;
    DWORD thread = IsWindow(hwnd) ? GetWindowThreadProcessId(hwnd, NULL) : 0;
    if (!proc || !thread) { fprintf(stderr, "no hook (%lu)\n", GetLastError()); return 2; }
    HHOOK hook = SetWindowsHookExW(WH_CALLWNDPROCRET, proc, dll, thread);
    if (!hook) { fprintf(stderr, "SetWindowsHookEx failed (%lu)\n", GetLastError()); return 2; }
    DWORD_PTR result;
    BOOL sent = SendMessageTimeoutW(hwnd, WM_APP + 0x7e, argc == 4 && !wcscmp(argv[3], L"pm"), 0, SMTO_BLOCK, 30000, &result) != 0;
    UnhookWindowsHookEx(hook);
    if (argc == 4 && !wcscmp(argv[3], L"close")) PostMessageW(hwnd, WM_CLOSE, 0, 0);
    return sent ? 0 : 1;
}
