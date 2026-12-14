/* Compile as an ordinary x64 Windows guest. Run with a real WGL implementation. */
#include <windows.h>
#include <GL/gl.h>
#include <stdio.h>

static int failures;
static const char extension[] = "wglGetExtensionsStringARB";

static void report(const char *test, BOOL passed, DWORD error)
{
    printf("%s %s error=%lu\n", passed ? "PASS" : "FAIL", test, (unsigned long)error);
    if (!passed) ++failures;
}

static BOOL lookup_without_context(void)
{
    if (wglGetCurrentContext()) return FALSE;
    SetLastError(ERROR_SUCCESS);
    return wglGetProcAddress(extension) == NULL;
}

static DWORD WINAPI other_thread(void *unused)
{
    (void)unused;
    return lookup_without_context() ? 0 : 1;
}

int main(void)
{
    HINSTANCE instance = GetModuleHandleW(NULL);
    WNDCLASSW cls = {0};
    PIXELFORMATDESCRIPTOR descriptor = {0};
    HWND window = NULL;
    HDC dc = NULL;
    HGLRC context = NULL;
    HANDLE thread = NULL;
    DWORD thread_result = 1;
    int format;
    BOOL passed;

    passed = lookup_without_context();
    report("before-first-context", passed, GetLastError());

    cls.style = CS_OWNDC;
    cls.lpfnWndProc = DefWindowProcW;
    cls.hInstance = instance;
    cls.lpszClassName = L"CADMetalGL-WGL-Contract";
    if (!RegisterClassW(&cls)) goto setup_failed;
    window = CreateWindowExW(0, cls.lpszClassName, cls.lpszClassName, WS_OVERLAPPEDWINDOW,
                             0, 0, 144, 120, NULL, NULL, instance, NULL);
    if (!window) goto setup_failed;
    dc = GetDC(window);
    if (!dc) goto setup_failed;

    descriptor.nSize = sizeof(descriptor);
    descriptor.nVersion = 1;
    descriptor.dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER;
    descriptor.iPixelType = PFD_TYPE_RGBA;
    descriptor.cColorBits = 32;
    descriptor.cDepthBits = 24;
    format = ChoosePixelFormat(dc, &descriptor);
    if (!format || !SetPixelFormat(dc, format, &descriptor)) goto setup_failed;
    context = wglCreateContext(dc);
    if (!context || !wglMakeCurrent(dc, context)) goto setup_failed;

    passed = wglGetCurrentContext() == context && wglGetProcAddress(extension) != NULL;
    report("with-current-context", passed, GetLastError());
    passed = wglGetProcAddress("wglCADMetalGLContractNonexistent") == NULL;
    report("unknown-with-current-context", passed, GetLastError());

    thread = CreateThread(NULL, 0, other_thread, NULL, 0, NULL);
    if (!thread || WaitForSingleObject(thread, 5000) != WAIT_OBJECT_0
        || !GetExitCodeThread(thread, &thread_result)) goto setup_failed;
    report("other-thread-while-main-context-is-current", thread_result == 0, 0);

    if (!wglMakeCurrent(NULL, NULL)) goto setup_failed;
    passed = lookup_without_context();
    report("after-detach", passed, GetLastError());
    goto cleanup;

setup_failed:
    report("setup", FALSE, GetLastError());
cleanup:
    if (thread) CloseHandle(thread);
    if (wglGetCurrentContext()) wglMakeCurrent(NULL, NULL);
    if (context) wglDeleteContext(context);
    if (dc) ReleaseDC(window, dc);
    if (window) DestroyWindow(window);
    return failures ? 1 : 0;
}
