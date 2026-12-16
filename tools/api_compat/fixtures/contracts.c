/* A stand-alone Win32 contract probe. No SOLIDWORKS binaries or user data are loaded. */
#define COBJMACROS
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <commctrl.h>
#include <dwmapi.h>
#include <uxtheme.h>
#include <GL/glu.h>
#include <stdio.h>
#include <string.h>

static void window_event(const char *state, HWND hwnd, UINT message)
{
    DWORD old_error = GetLastError();
    RECT r = {0};
    GetWindowRect(hwnd, &r);
    printf("QA_JSON {\"kind\":\"window\",\"state\":\"%s\",\"layer\":\"win32\","
           "\"pid\":%lu,\"tid\":%lu,\"tick_ms\":%llu,\"message\":%u,"
           "\"hwnd\":%llu,\"parent\":%llu,\"owner\":%llu,\"previous\":%llu,"
           "\"style\":%lu,\"exstyle\":%lu,\"dpi\":%u,\"visible\":%d,\"rect\":[%ld,%ld,%ld,%ld]}\n",
           state, GetCurrentProcessId(), GetCurrentThreadId(), GetTickCount64(), message,
           (unsigned long long)(UINT_PTR)hwnd,
           (unsigned long long)(UINT_PTR)(GetWindowLongPtrW(hwnd, GWL_STYLE) & WS_CHILD ? GetParent(hwnd) : NULL),
           (unsigned long long)(UINT_PTR)GetWindow(hwnd, GW_OWNER),
           (unsigned long long)(UINT_PTR)GetWindow(hwnd, GW_HWNDPREV),
           (DWORD)GetWindowLongPtrW(hwnd, GWL_STYLE), (DWORD)GetWindowLongPtrW(hwnd, GWL_EXSTYLE),
           GetDpiForWindow(hwnd), IsWindowVisible(hwnd), r.left, r.top, r.right, r.bottom);
    fflush(stdout);
    SetLastError(old_error);
}

static LRESULT CALLBACK wndproc(HWND hwnd, UINT msg, WPARAM wparam, LPARAM lparam)
{
    switch (msg) {
        case WM_NCCREATE: case WM_CREATE: case WM_SHOWWINDOW:
        case WM_PAINT: case WM_WINDOWPOSCHANGING: case WM_WINDOWPOSCHANGED:
        case WM_SETFOCUS: case WM_KILLFOCUS: case WM_DPICHANGED:
        case WM_DESTROY: case WM_NCDESTROY:
            window_event("message", hwnd, msg);
            break;
    }
    return DefWindowProcW(hwnd, msg, wparam, lparam);
}

static void result(const char *api, const char *test, long hr, DWORD error, int out_changed, int passed)
{
    printf("QA_JSON {\"kind\":\"contract\",\"api\":\"%s\",\"test\":\"%s\",\"tid\":%lu,"
           "\"retval\":%ld,\"last_error_after\":%lu,\"output_changed\":%s,\"passed\":%s}\n",
           api, test, GetCurrentThreadId(), hr, error, out_changed ? "true" : "false", passed ? "true" : "false");
    fflush(stdout);
}

static FARPROC dynamic_proc(HMODULE module, const char *dll, const char *name, WORD ordinal)
{
    DWORD before = GetLastError();
    FARPROC pointer = GetProcAddress(module, name ? name : MAKEINTRESOURCEA(ordinal));
    DWORD error = GetLastError();
    printf("QA_JSON {\"kind\":\"resolution\",\"api\":\"kernel32.dll!GetProcAddress\","
           "\"tid\":%lu,\"target_dll\":\"%s\",\"target_name\":\"%s\",\"ordinal\":%u,"
           "\"found\":%s,\"last_error_after\":%lu}\n", GetCurrentThreadId(), dll,
           name ? name : "", ordinal, pointer ? "true" : "false", error);
    fflush(stdout);
    SetLastError(pointer ? before : error);
    return pointer;
}

static int glu_probe(void)
{
    HMODULE glu = LoadLibraryW(L"glu32.dll");
    typedef GLUnurbs *(WINAPI *new_renderer)(void);
    typedef void (WINAPI *delete_renderer)(GLUnurbs *);
    if (!glu) return 2;
    new_renderer make = (new_renderer)(void *)dynamic_proc(glu, "glu32.dll", "gluNewNurbsRenderer", 0);
    delete_renderer release = (delete_renderer)(void *)dynamic_proc(glu, "glu32.dll", "gluDeleteNurbsRenderer", 0);
    if (!make || !release) return 3;
    GLUnurbs *obj = make();
    result("glu32.dll!gluNewNurbsRenderer", "renderer-constructor", obj != NULL, GetLastError(), obj != NULL, obj != NULL);
    if (obj) release(obj);
    FreeLibrary(glu);
    return 0; /* A failed assertion in the oracle is represented in the evidence. */
}

static void dwm_probe(HWND root, HWND popup)
{
    HTHUMBNAIL thumbnail = NULL;
    BOOL composition = FALSE;
    HRESULT hr = DwmIsCompositionEnabled(&composition);
    result("dwmapi.dll!DwmIsCompositionEnabled", "composition-status", hr, GetLastError(), composition, SUCCEEDED(hr));
    hr = DwmRegisterThumbnail(root, popup, &thumbnail);
    result("dwmapi.dll!DwmRegisterThumbnail", "two-top-level-windows", hr, GetLastError(),
           thumbnail != NULL, SUCCEEDED(hr) && thumbnail != NULL);
    if (SUCCEEDED(hr) && thumbnail) {
        SIZE size = {0, 0};
        hr = DwmQueryThumbnailSourceSize(thumbnail, &size);
        result("dwmapi.dll!DwmQueryThumbnailSourceSize", "source-dimensions", hr, GetLastError(),
               size.cx > 0 && size.cy > 0, SUCCEEDED(hr) && size.cx > 0 && size.cy > 0);
        DwmUnregisterThumbnail(thumbnail);
    }
}

static void buffered_paint_probe(HWND root)
{
    RECT rect = {0, 0, 32, 32};
    HDC target = GetDC(root), paint_dc = NULL;
    if (!target || FAILED(BufferedPaintInit())) {
        if (target) ReleaseDC(root, target);
        return;
    }
    HPAINTBUFFER paint = BeginBufferedPaint(target, &rect, BPBF_TOPDOWNDIB, NULL, &paint_dc);
    if (paint && paint_dc) {
        RGBQUAD *pixels = NULL;
        int stride = 0;
        HRESULT hr = GetBufferedPaintBits(paint, &pixels, &stride);
        if (SUCCEEDED(hr) && pixels && stride >= 32) {
            for (int y = 0; y < 32; y++)
                for (int x = 0; x < 32; x++)
                    pixels[y*stride+x].rgbReserved = 255;
            const RECT selected = {2, 2, 6, 6};
            hr = BufferedPaintSetAlpha(paint, &selected, 67);
            int changed = pixels[3*stride+3].rgbReserved == 67;
            int outer = pixels[0].rgbReserved == 255;
            result("uxtheme.dll!BufferedPaintSetAlpha", "selected-alpha-and-outside-sentinel",
                   hr, GetLastError(), changed, SUCCEEDED(hr) && changed && outer);
        }
        EndBufferedPaint(paint, FALSE);
    }
    BufferedPaintUnInit();
    ReleaseDC(root, target);
}

static void common_controls_probe(const char *scenario)
{
    HMODULE controls = LoadLibraryW(L"comctl32.dll");
    if (!controls) return;
    for (WORD i = 345; i <= 380; i += 35) {
        FARPROC pointer = GetProcAddress(controls, MAKEINTRESOURCEA(i));
        DWORD err = GetLastError();
        printf("QA_JSON {\"kind\":\"resolution\",\"api\":\"kernel32.dll!GetProcAddress\","
               "\"tid\":%lu,\"target_dll\":\"comctl32.dll\",\"ordinal\":%u,\"activation\":\"%s\","
               "\"found\":%s,\"last_error_after\":%lu}\n",
               GetCurrentThreadId(), i, scenario, pointer ? "true" : "false", err);
        fflush(stdout);
    }
    FreeLibrary(controls);
}

static void dynamic_probes(void)
{
    struct ansi_string { USHORT length, capacity; char *buffer; };
    typedef LONG (WINAPI *ldr_proc)(HMODULE, const struct ansi_string *, ULONG, FARPROC *);
    HMODULE ntdll = GetModuleHandleW(L"ntdll.dll");
    ldr_proc resolve = (ldr_proc)(void *)GetProcAddress(ntdll, "LdrGetProcedureAddress");
    if (resolve) {
        char function[] = "GetWindowRect";
        const struct ansi_string target = {sizeof(function)-1, sizeof(function), function};
        FARPROC output = NULL;
        LONG status = resolve(GetModuleHandleW(L"user32.dll"), &target, 0, &output);
        printf("QA_JSON {\"kind\":\"resolution\",\"api\":\"ntdll.dll!LdrGetProcedureAddress\","
               "\"tid\":%lu,\"target_dll\":\"user32.dll\",\"target_name\":\"GetWindowRect\","
               "\"found\":%s,\"ntstatus\":%ld}\n", GetCurrentThreadId(), output ? "true" : "false", status);
    }
    fflush(stdout);
}

static int wgl_probe(void)
{
    HMODULE opengl = LoadLibraryW(L"opengl32.dll");
    if (opengl) {
        typedef PROC (WINAPI *wgl_lookup)(LPCSTR);
        typedef HGLRC (WINAPI *wgl_current)(void);
        wgl_lookup wgl_resolve = (wgl_lookup)(void *)GetProcAddress(opengl, "wglGetProcAddress");
        wgl_current current = (wgl_current)(void *)GetProcAddress(opengl, "wglGetCurrentContext");
        if (wgl_resolve && current) {
            HGLRC before = current();
            SetLastError(0x5a5a);
            PROC pointer = wgl_resolve("wglGetExtensionsStringARB");
            DWORD error = GetLastError();
            HGLRC after = current();
            printf("QA_JSON {\"kind\":\"resolution\",\"api\":\"opengl32.dll!wglGetProcAddress\","
                   "\"tid\":%lu,\"target_dll\":\"opengl32.dll\",\"target_name\":\"wglGetExtensionsStringARB\","
                   "\"activation\":\"no-current-context\",\"context_before\":%llu,\"context_after\":%llu,"
                   "\"found\":%s,\"last_error_after\":%lu}\n",
                   GetCurrentThreadId(), (unsigned long long)(UINT_PTR)before, (unsigned long long)(UINT_PTR)after,
                   pointer ? "true" : "false", error);
            if (!before && !after)
                result("opengl32.dll!wglGetProcAddress", "null-current-context", pointer != NULL, error, 0, pointer == NULL);
        }
        fflush(stdout);
        FreeLibrary(opengl);
    }
    return opengl ? 0 : 6;
}

static const COLORREF blit_color = RGB(213, 71, 29);

static LRESULT CALLBACK gdi_wndproc(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    if (message == WM_PAINT)
    {
        PAINTSTRUCT paint;
        HDC dc = BeginPaint(window, &paint);
        RECT frame, marker = {8, 8, 24, 24};
        GetClientRect(window, &frame);
        FillRect(dc, &frame, GetStockObject(BLACK_BRUSH));
        HBRUSH brush = CreateSolidBrush(blit_color);
        if (brush)
        {
            FillRect(dc, &marker, brush);
            DeleteObject(brush);
        }
        EndPaint(window, &paint);
        return 0;
    }
    return wndproc(window, message, wparam, lparam);
}

static int gdi_probe(void)
{
    HINSTANCE inst = GetModuleHandleW(NULL);
    WNDCLASSEXW wc = {.cbSize = sizeof(wc), .lpfnWndProc = gdi_wndproc,
                     .hInstance = inst, .lpszClassName = L"ApiQABlit"};
    if (!RegisterClassExW(&wc)) return 4;
    HWND window = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW, wc.lpszClassName,
                                 L"GDI contract", WS_POPUP | WS_VISIBLE,
                                 100, 100, 160, 96, NULL, NULL, inst, NULL);
    if (!window) return 5;
    UpdateWindow(window);
    HDC target = GetWindowDC(window);
    HDC screen = GetWindowDC(NULL);
    RECT rect;
    if (!target || !screen || !GetWindowRect(window, &rect)) return 6;

    COLORREF own_source = GetPixel(target, 12, 12);
    SetLastError(0);
    BOOL local = BitBlt(target, 40, 8, 16, 16, target, 8, 8, SRCCOPY);
    DWORD local_error = GetLastError();
    COLORREF local_pixel = GetPixel(target, 44, 12);
    result("gdi32.dll!BitBlt", "window-dc-to-same-window", local, local_error, local_pixel == blit_color,
           local && own_source == blit_color && local_pixel == blit_color);

    /* Give the compositor a chance to present the pixels just flushed into the window DIB. */
    ULONGLONG deadline = GetTickCount64() + 350;
    MSG message;
    while (GetTickCount64() < deadline)
    {
        MsgWaitForMultipleObjectsEx(0, NULL, 16, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
        while (PeekMessageW(&message, NULL, 0, 0, PM_REMOVE)) DispatchMessageW(&message);
    }
    COLORREF screen_pixel = GetPixel(screen, rect.left + 12, rect.top + 12);
    SetLastError(0);
    BOOL desktop = BitBlt(target, 56, 8, 16, 16, screen, rect.left + 8, rect.top + 8, SRCCOPY);
    DWORD desktop_error = GetLastError();
    COLORREF target_pixel = GetPixel(target, 60, 12);
    result("gdi32.dll!BitBlt", "desktop-dc-to-window", desktop, desktop_error, target_pixel == blit_color,
           desktop && target_pixel == blit_color);
    printf("GDI pixels expected=%08lx window=%08lx local=%08lx desktop=%08lx copied=%08lx\n",
           blit_color, own_source, local_pixel, screen_pixel, target_pixel);

    ReleaseDC(NULL, screen);
    ReleaseDC(window, target);
    DestroyWindow(window);
    return 0;
}

static int windows_probe(void)
{
    HINSTANCE inst = GetModuleHandleW(NULL);
    WNDCLASSEXW wc = {.cbSize = sizeof(wc), .lpfnWndProc = wndproc,
                     .hInstance = inst, .lpszClassName = L"ApiQAContract"};
    if (!RegisterClassExW(&wc)) return 4;
    HWND root = CreateWindowExW(0, wc.lpszClassName, L"API QA fixture", WS_OVERLAPPEDWINDOW,
                               30, 50, 180, 130, NULL, NULL, inst, NULL);
    HWND child = CreateWindowExW(0, wc.lpszClassName, L"", WS_CHILD | WS_VISIBLE,
                                4, 6, 60, 42, root, NULL, inst, NULL);
    HWND popup = CreateWindowExW(WS_EX_TOOLWINDOW, wc.lpszClassName, L"API QA popup",
                                 WS_POPUP | WS_CAPTION, 48, 75, 110, 75, root, NULL, inst, NULL);
    if (!root || !child || !popup) return 5;
    ShowWindow(root, SW_SHOWNOACTIVATE);
    ShowWindow(popup, SW_SHOWNOACTIVATE);
    BOOL ok = SetWindowPos(child, HWND_TOP, 10, 12, 72, 36, SWP_NOACTIVATE | SWP_SHOWWINDOW);
    RECT client = {0};
    GetClientRect(child, &client);
    result("user32.dll!SetWindowPos", "child-geometry", ok, GetLastError(), client.right == 72,
           ok && client.right == 72 && client.bottom == 36 && GetParent(child) == root &&
           GetWindow(popup, GW_OWNER) == root);
    InvalidateRect(child, NULL, TRUE);
    UpdateWindow(child);
    window_event("observed-root", root, 0);
    window_event("observed-child", child, 0);
    window_event("observed-popup", popup, 0);
    buffered_paint_probe(root);
    dwm_probe(root, popup);
    common_controls_probe("default");
    ACTCTXW context = {.cbSize = sizeof(context), .dwFlags = ACTCTX_FLAG_RESOURCE_NAME_VALID |
                        ACTCTX_FLAG_HMODULE_VALID, .lpResourceName = MAKEINTRESOURCEW(2), .hModule = inst};
    HANDLE activation = CreateActCtxW(&context);
    if (activation != INVALID_HANDLE_VALUE) {
        ULONG_PTR cookie;
        if (ActivateActCtx(activation, &cookie)) {
            common_controls_probe("v6");
            DeactivateActCtx(0, cookie);
        }
        ReleaseActCtx(activation);
    }
    dynamic_probes();
    DestroyWindow(popup);
    DestroyWindow(root);
    return 0;
}

int main(int argc, char **argv)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    if (argc == 2 && !strcmp(argv[1], "glu")) return glu_probe();
    if (argc == 2 && !strcmp(argv[1], "wgl")) return wgl_probe();
    if (argc == 2 && !strcmp(argv[1], "gdi")) return gdi_probe();
    return windows_probe();
}
