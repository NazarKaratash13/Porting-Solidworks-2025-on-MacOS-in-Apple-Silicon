#include <windows.h>
#include <GL/gl.h>
#include <stdio.h>

struct binding {
    HDC dc;
    HGLRC context;
    HANDLE ready;
    HANDLE done;
};

static DWORD WINAPI render(LPVOID argument)
{
    const struct binding *binding = argument;
    if (!wglMakeCurrent(binding->dc, binding->context)) return 2;
    glClear(GL_COLOR_BUFFER_BIT);
    if (glGetError() != GL_NO_ERROR || !SetEvent(binding->ready)) return 3;
    return WaitForSingleObject(binding->done, 10000) == WAIT_OBJECT_0 ? 0 : 3;
}

int main(void)
{
    HWND window = CreateWindowExW(0, L"STATIC", L"WGL thread exit", WS_OVERLAPPEDWINDOW,
                                  0, 0, 200, 200, NULL, NULL, NULL, NULL);
    if (!window) return 2;
    HDC dc = GetDC(window);
    PIXELFORMATDESCRIPTOR descriptor = {
        .nSize = sizeof(descriptor), .nVersion = 1,
        .dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL,
        .iPixelType = PFD_TYPE_RGBA, .cColorBits = 24, .cDepthBits = 24,
    };
    int format = dc ? ChoosePixelFormat(dc, &descriptor) : 0;
    if (!format || !SetPixelFormat(dc, format, &descriptor)) return 2;
    struct binding binding = {
        .dc = dc, .context = wglCreateContext(dc),
        .ready = CreateEventW(NULL, TRUE, FALSE, NULL), .done = CreateEventW(NULL, TRUE, FALSE, NULL),
    };
    if (!binding.context || !binding.ready || !binding.done) return 2;
    HANDLE worker = CreateThread(NULL, 0, render, &binding, 0, NULL);
    DWORD status = 0;
    if (!worker || WaitForSingleObject(binding.ready, 10000) != WAIT_OBJECT_0) return 3;
    BOOL busy = !wglDeleteContext(binding.context) && GetLastError() == ERROR_BUSY;
    if (!SetEvent(binding.done) || WaitForSingleObject(worker, 10000) != WAIT_OBJECT_0 ||
        !GetExitCodeThread(worker, &status) || status) return 3;
    CloseHandle(worker);
    CloseHandle(binding.ready);
    CloseHandle(binding.done);
    if (!busy) {
        puts("Deletion must fail while another live thread owns the context.");
        return 6;
    }
    if (!wglDeleteContext(binding.context)) {
        DWORD error = GetLastError();
        printf("Deletion after normal worker exit failed with %lu.\n", (unsigned long)error);
        return error == ERROR_BUSY ? 4 : 5;
    }
    puts("Deleted the rendering context after normal worker exit.");
    ReleaseDC(window, dc);
    DestroyWindow(window);
    return 0;
}
