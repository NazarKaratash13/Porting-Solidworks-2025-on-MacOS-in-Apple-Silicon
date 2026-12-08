/* Test WineMac client view placement when a live WGL child is moved or retired. */
#include <windows.h>
#include <GL/gl.h>
#include <stdio.h>

static void pump(void)
{
    MSG message;
    while (PeekMessageW(&message, NULL, 0, 0, PM_REMOVE)) {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
}

static int draw(HWND child, HDC dc, COLORREF color)
{
    RECT rect;
    unsigned char pixel[4];
    if (!GetClientRect(child, &rect) || rect.right <= 0 || rect.bottom <= 0) return 0;
    glViewport(0, 0, rect.right, rect.bottom);
    glDrawBuffer(GL_BACK);
    glReadBuffer(GL_BACK);
    glClearColor(GetRValue(color) / 255.0f, GetGValue(color) / 255.0f, GetBValue(color) / 255.0f, 1);
    glClear(GL_COLOR_BUFFER_BIT);
    glReadPixels(rect.right / 2, rect.bottom / 2, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
    return glGetError() == GL_NO_ERROR && pixel[0] == GetRValue(color) &&
           pixel[1] == GetGValue(color) && pixel[2] == GetBValue(color) && SwapBuffers(dc);
}

int main(void)
{
    const wchar_t name[] = L"CADNativeUIFixture";
    HINSTANCE instance = GetModuleHandleW(NULL);
    WNDCLASSW cls = {0};
    PIXELFORMATDESCRIPTOR descriptor = {.nSize = sizeof(descriptor), .nVersion = 1,
        .dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER,
        .iPixelType = PFD_TYPE_RGBA, .cColorBits = 24, .cDepthBits = 16, .iLayerType = PFD_MAIN_PLANE};
    cls.style = CS_OWNDC;
    cls.lpfnWndProc = DefWindowProcW;
    cls.hInstance = instance;
    cls.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
    cls.lpszClassName = name;
    if (!RegisterClassW(&cls)) return 1;
    HWND root = CreateWindowExW(0, name, L"CADNativeUI WGL test", WS_OVERLAPPEDWINDOW | WS_VISIBLE,
                                150, 150, 600, 380, NULL, NULL, instance, NULL);
    if (!root) return 2;
    HWND first = CreateWindowExW(0, name, NULL, WS_CHILD | WS_VISIBLE | WS_CLIPCHILDREN,
                                 0, 0, 280, 300, root, NULL, instance, NULL);
    HWND second = CreateWindowExW(0, name, NULL, WS_CHILD | WS_VISIBLE | WS_CLIPCHILDREN,
                                  300, 10, 260, 300, root, NULL, instance, NULL);
    if (!first || !second) return 3;
    for (unsigned round = 0; round < 40; ++round) {
        HWND child = CreateWindowExW(0, name, NULL, WS_CHILD | WS_VISIBLE,
                                     0, 0, 160, 100, first, NULL, instance, NULL);
        if (!child) return 4;
        HDC dc = GetDC(child);
        int format = dc ? ChoosePixelFormat(dc, &descriptor) : 0;
        if (!format || !SetPixelFormat(dc, format, &descriptor)) return 5;
        HGLRC context = wglCreateContext(dc);
        if (!context || !wglMakeCurrent(dc, context)) return 6;
        pump();
        if (!draw(child, dc, RGB(255, 0, 0))) return 7;
        ShowWindow(child, SW_HIDE);
        if (IsWindowVisible(child) || SetParent(child, second) != first) return 8;
        if (!SetWindowPos(child, HWND_TOP, 20, 20, 190, 130, SWP_NOACTIVATE | SWP_SHOWWINDOW)) return 9;
        pump();
        if (!IsWindowVisible(child) || GetParent(child) != second ||
            !draw(child, dc, RGB(0, 0, 255))) return 10;
        RedrawWindow(root, NULL, NULL, RDW_INVALIDATE | RDW_ERASE | RDW_UPDATENOW | RDW_NOCHILDREN);
        if (!wglMakeCurrent(NULL, NULL) || !wglDeleteContext(context)) return 11;
        ReleaseDC(child, dc);
        if (!DestroyWindow(child) || IsWindow(child)) return 12;
        pump();
        Sleep(270);
    }
    if (!DestroyWindow(root)) return 13;
    pump();
    puts("PASS 40 child lifetimes, 40 reparent/resize/show, 80 framebuffer color checks");
    return 0;
}
