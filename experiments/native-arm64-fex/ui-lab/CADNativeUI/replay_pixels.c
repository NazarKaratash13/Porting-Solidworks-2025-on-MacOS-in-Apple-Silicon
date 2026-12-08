/* Read an existing Wine GDI DC and the Win32 routing state without repainting. */
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <errno.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <wchar.h>

static HWND frame;
static DWORD pid;

static BOOL CALLBACK find_frame(HWND hwnd, LPARAM unused)
{
    DWORD owner_pid = 0;
    RECT rect, previous;
    WCHAR name[256];
    (void)unused;
    GetWindowThreadProcessId(hwnd, &owner_pid);
    if (owner_pid != pid || !IsWindowVisible(hwnd) || GetWindow(hwnd, GW_OWNER) ||
        !GetWindowTextW(hwnd, name, ARRAYSIZE(name)) || !wcsstr(name, L"SOLIDWORKS") ||
        !GetWindowRect(hwnd, &rect)) return TRUE;
    if (!frame || !GetWindowRect(frame, &previous) ||
        (int64_t)(rect.right - rect.left) * (rect.bottom - rect.top) >
        (int64_t)(previous.right - previous.left) * (previous.bottom - previous.top)) frame = hwnd;
    return TRUE;
}

static BOOL number(const WCHAR *text, LONG *out)
{
    WCHAR *end;
    errno = 0;
    *out = wcstol(text, &end, 10);
    return end != text && !*end && !errno;
}

static BOOL snapshot(HWND hwnd, const RECT *roi, const WCHAR *output)
{
    LONG width = roi->right - roi->left, height = roi->bottom - roi->top;
    if (width <= 0 || height <= 0 || width > 512 || height > 512) return FALSE;
    BITMAPINFO dib = {0};
    dib.bmiHeader.biSize = sizeof(dib.bmiHeader);
    dib.bmiHeader.biWidth = width;
    dib.bmiHeader.biHeight = -height;
    dib.bmiHeader.biPlanes = 1;
    dib.bmiHeader.biBitCount = 32;
    dib.bmiHeader.biSizeImage = 4 * width * height;
    BITMAPFILEHEADER file_header = {0};
    file_header.bfType = 0x4d42;
    file_header.bfOffBits = sizeof(file_header) + sizeof(dib.bmiHeader);
    file_header.bfSize = file_header.bfOffBits + dib.bmiHeader.biSizeImage;

    HDC src = GetDCEx(hwnd, NULL, DCX_CACHE | DCX_WINDOW);
    if (!src) {
        fprintf(stderr,"GetDCEx failed: %lu\n",(unsigned long)GetLastError());
        return FALSE;
    }
    HDC dst = CreateCompatibleDC(src);
    void *bits = NULL;
    HBITMAP image = dst ? CreateDIBSection(dst, &dib, DIB_RGB_COLORS, &bits, NULL, 0) : NULL;
    HGDIOBJ saved = image ? SelectObject(dst, image) : NULL;
    BOOL ok = saved && saved != HGDI_ERROR &&
              BitBlt(dst, 0, 0, width, height, src, roi->left, roi->top, SRCCOPY);
    if (!ok) fprintf(stderr,"source DC or BitBlt failed: %lu\n",(unsigned long)GetLastError());
    if (ok) {
        GdiFlush();
        FILE *file = GetFileAttributesW(output) == INVALID_FILE_ATTRIBUTES ? _wfopen(output, L"wb") : NULL;
        ok = file && fwrite(&file_header, sizeof(file_header), 1, file) == 1 &&
             fwrite(&dib.bmiHeader, sizeof(dib.bmiHeader), 1, file) == 1 &&
             fwrite(bits, dib.bmiHeader.biSizeImage, 1, file) == 1;
        if (file && fclose(file)) ok = FALSE;
        if (!ok) fprintf(stderr,"writing the local BMP failed: errno=%d\n",errno);
    }
    if (saved && saved != HGDI_ERROR) SelectObject(dst, saved);
    if (image) DeleteObject(image);
    if (dst) DeleteDC(dst);
    ReleaseDC(hwnd, src);
    return ok;
}

int wmain(int argc, WCHAR **argv)
{
    LONG pid_arg;
    if ((argc != 2 && argc != 3 && argc != 9) || !number(argv[1], &pid_arg) || pid_arg <= 0) return 2;
    pid = pid_arg;
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    if (!process) return 3;
    WCHAR image[512];
    DWORD length = ARRAYSIZE(image);
    BOOL own = QueryFullProcessImageNameW(process, 0, image, &length) &&
               !_wcsicmp(image, L"C:\\Program Files\\SOLIDWORKS\\SLDWORKS.exe");
    CloseHandle(process);
    if (!own || !SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)) return 4;
    EnumWindows(find_frame, 0);
    RECT frame_rect;
    if (!frame || !GetWindowRect(frame, &frame_rect)) return 5;
    printf("frame hwnd=%p rect=%ld,%ld,%ld,%ld dpi=%u thread=%lu\n",
           (void *)frame, frame_rect.left, frame_rect.top, frame_rect.right, frame_rect.bottom,
           GetDpiForWindow(frame), (unsigned long)GetWindowThreadProcessId(frame, NULL));
    if (argc == 2) return 0;
    if (argc == 3)
        return !wcscmp(argv[2], L"--close") && PostMessageW(frame,WM_CLOSE,0,0) ? 0 : 7;

    POINT p;
    RECT roi;
    if (!number(argv[2], &p.x) || !number(argv[3], &p.y) ||
        !number(argv[4], &roi.left) || !number(argv[5], &roi.top) ||
        !number(argv[6], &roi.right) || !number(argv[7], &roi.bottom)) return 2;
    const WCHAR path_prefix[] = L"C:\\CADNativeUIReplay-";
    if (_wcsnicmp(argv[8], path_prefix, ARRAYSIZE(path_prefix) - 1) ||
        wcsstr(argv[8], L"..") || !PtInRect(&frame_rect, p)) return 2;

    HWND hit = WindowFromPoint(p);
    DWORD target_pid = 0, thread = GetWindowThreadProcessId(hit, &target_pid);
    GUITHREADINFO state = {.cbSize = sizeof(state)};
    BOOL has_state = thread && GetGUIThreadInfo(thread, &state);
    HWND foreground = GetForegroundWindow();
    WCHAR cls[128] = {0};
    DWORD_PTR ht = 0;
    BOOL have_hit_result = FALSE;
    POINT client = p;
    if (hit && target_pid == pid) {
        GetClassNameW(hit, cls, ARRAYSIZE(cls));
        ScreenToClient(hit, &client);
        have_hit_result = SendMessageTimeoutW(hit, WM_NCHITTEST, 0, MAKELPARAM(p.x, p.y),
                                             SMTO_ABORTIFHUNG | SMTO_BLOCK, 200, &ht);
    }
    printf("point x=%ld y=%ld hit=%p class=%ls pid=%lu thread=%lu client=%ld,%ld dpi=%u "
            "nchittest_observed=%d nchittest=%lld foreground=%p gui=%d capture=%p focus=%p active=%p\n",
            p.x,p.y,(void *)hit,cls,(unsigned long)target_pid,(unsigned long)thread,client.x,client.y,
            GetDpiForWindow(hit),have_hit_result,(long long)(LONG_PTR)ht,(void *)foreground,
            has_state,(void *)state.hwndCapture,(void *)state.hwndFocus,(void *)state.hwndActive);
    return snapshot(frame, &roi, argv[8]) ? 0 : 6;
}
