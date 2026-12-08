/* Locally generated GDI damage and overlapping child layers. No CAD required. */
#include <windows.h>
#include <stdio.h>

static unsigned generation;

static LRESULT CALLBACK handle(HWND hwnd, UINT msg, WPARAM wparam, LPARAM lparam)
{
    switch (msg) {
    case WM_PAINT: {
        PAINTSTRUCT paint;
        RECT area;
        HDC dc = BeginPaint(hwnd, &paint);
        GetClientRect(hwnd, &area);
        HBRUSH base = CreateSolidBrush(RGB(245,245,245));
        FillRect(dc, &area, base);
        DeleteObject(base);
        HBRUSH marker = CreateSolidBrush(generation & 1 ? RGB(40,150,219) : RGB(201,67,53));
        RECT band = {24,24,216,110};
        FillRect(dc,&band,marker);
        DeleteObject(marker);
        SetBkMode(dc,TRANSPARENT);
        TextOutW(dc,40,130,L"Surface text",12);
        EndPaint(hwnd,&paint);
        return 0;
    }
    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;
    default:
        return DefWindowProcW(hwnd,msg,wparam,lparam);
    }
}

static void pump(void)
{
    MSG msg;
    while (PeekMessageW(&msg,NULL,0,0,PM_REMOVE)) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
}

int wmain(void)
{
    if (!SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2) &&
        !SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)) return 1;
    WNDCLASSW cls = {.lpfnWndProc = handle, .hInstance = GetModuleHandleW(NULL),
                     .lpszClassName = L"CADNativeUI separate surface fixture"};
    if (!RegisterClassW(&cls)) return 2;
    HWND frame = CreateWindowExW(0, cls.lpszClassName, cls.lpszClassName,
                                  WS_OVERLAPPEDWINDOW|WS_VISIBLE|WS_CLIPCHILDREN,
                                  200,180,630,360,NULL,NULL,cls.hInstance,NULL);
    if (!frame) return 3;
    HWND dock = CreateWindowExW(0,L"STATIC",L"Right pane",WS_CHILD|WS_VISIBLE|WS_BORDER,
                                 365,25,210,210,frame,NULL,cls.hInstance,NULL);
    if (!dock) return 4;
    const RECT dirty = {22,22,220,112};
    pump();
    for (unsigned step=0; step<30; ++step) {
        generation++;
        if (!InvalidateRect(frame,&dirty,FALSE) || !UpdateWindow(frame)) return 5;
        if (step==6 &&
            !SetWindowPos(dock,HWND_TOP,400,25,170,210,SWP_NOACTIVATE | SWP_SHOWWINDOW)) return 6;
        if (step==12) {
            ShowWindow(dock,SW_HIDE);
            if (IsWindowVisible(dock)) return 7;
        }
        pump();
        if (step % 5 == 0) Sleep(80);
    }
    Sleep(180);
    pump();
    RECT frame_rect;
    POINT origin = {0,0};
    if (!GetWindowRect(frame,&frame_rect) || !ClientToScreen(frame,&origin)) return 8;
    printf("MARKER %ld,%ld,%ld,%ld client=%ld,%ld rgb=201,67,53\n",
           frame_rect.left,frame_rect.top,frame_rect.right,frame_rect.bottom,origin.x,origin.y);
    fflush(stdout);
    ULONGLONG until = GetTickCount64() + 4500;
    while (GetTickCount64() < until) {
        pump();
        Sleep(10);
    }
    DestroyWindow(frame);
    puts("PASS GDI partial damage and pane move/hide fixture");
    return 0;
}
