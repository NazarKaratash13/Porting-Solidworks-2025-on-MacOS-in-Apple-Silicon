/* Loaded into SOLIDWORKS by paint_probe.exe (WH_CALLWNDPROCRET on the window's thread).
 * On WM_APP+0x7e sent to a top-level window it repaints every visible check box and
 * radio button below it (wParam 1: only those on PropertyManager pages), copies the control's pixels back from its own window DC and
 * counts "ink": pixels that differ clearly from the control's dominant colour.  A
 * control whose paint was lost (task 03: SOLIDWORKS released the check box's paint DC,
 * Wine disabled it) has no ink.  One line per control goes to C:\QA-PM\paint-probe.txt. */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>

#define PROBE_MSG (WM_APP + 0x7e)

static FILE *out;

static int ink(HWND hwnd, int *w, int *h)
{
    RECT rc; GetClientRect(hwnd, &rc); *w = rc.right; *h = rc.bottom;
    if (*w <= 0 || *h <= 0) return -1;
    HDC dc = GetDC(hwnd), mem = CreateCompatibleDC(dc);
    BITMAPINFO bi = {.bmiHeader = {.biSize = sizeof(BITMAPINFOHEADER), .biWidth = *w, .biHeight = -*h,
                                     .biPlanes = 1, .biBitCount = 32, .biCompression = BI_RGB}};
    DWORD *bits; HBITMAP bmp = CreateDIBSection(dc, &bi, DIB_RGB_COLORS, (void **)&bits, 0, 0);
    HGDIOBJ old = SelectObject(mem, bmp);
    int result = -1;
    if (BitBlt(mem, 0, 0, *w, *h, dc, 0, 0, SRCCOPY))
    {
        GdiFlush();
        int n = *w * *h, best = 0; DWORD mode = bits[0];
        for (int i = 0; i < n && i < 4096; i += 7)   /* dominant colour from a sample */
        {
            int count = 0;
            for (int j = 0; j < n; j += 13) count += (bits[j] & 0xffffff) == (bits[i] & 0xffffff);
            if (count > best) best = count, mode = bits[i];
        }
        result = 0;
        for (int i = 0; i < n; i++)
        {
            int d = abs((int)(bits[i] & 0xff) - (int)(mode & 0xff)) + abs((int)(bits[i] >> 8 & 0xff) - (int)(mode >> 8 & 0xff))
                  + abs((int)(bits[i] >> 16 & 0xff) - (int)(mode >> 16 & 0xff));
            result += d > 90;
        }
    }
    SelectObject(mem, old); DeleteObject(bmp); DeleteDC(mem); ReleaseDC(hwnd, dc);
    return result;
}

static BOOL CALLBACK probe(HWND hwnd, LPARAM pm_only)
{
    if (pm_only)   /* only PropertyManager pages: an ancestor titled "dvePage ScrollView" */
    {
        HWND up = hwnd;
        WCHAR title[32] = L"";
        while ((up = GetAncestor(up, GA_PARENT)) && (!GetWindowTextW(up, title, ARRAYSIZE(title)) ||
                                                    lstrcmpW(title, L"dvePage ScrollView")));
        if (!up) return TRUE;
    }
    WCHAR cls[16], text[80];
    LONG style = GetWindowLongW(hwnd, GWL_STYLE), type = style & BS_TYPEMASK;
    if (!GetClassNameW(hwnd, cls, ARRAYSIZE(cls)) || lstrcmpiW(cls, L"Button")) return TRUE;
    if (type != BS_CHECKBOX && type != BS_AUTOCHECKBOX && type != BS_3STATE && type != BS_AUTO3STATE &&
        type != BS_RADIOBUTTON && type != BS_AUTORADIOBUTTON) return TRUE;
    if ((style & BS_OWNERDRAW) == BS_OWNERDRAW || !IsWindowVisible(hwnd)) return TRUE;
    RedrawWindow(hwnd, NULL, NULL, RDW_INVALIDATE | RDW_ERASE | RDW_UPDATENOW | RDW_NOCHILDREN);
    int w, h, n = ink(hwnd, &w, &h);
    GetWindowTextW(hwnd, text, ARRAYSIZE(text));
    for (WCHAR *p = text; *p; p++) if (*p == '\t' || *p == '\n') *p = ' ';
    fwprintf(out, L"%p\t%ld\t%dx%d\t%d\t%d\t%ls\n", hwnd, (long)GetWindowLongPtrW(hwnd, GWLP_ID), w, h,
            IsWindowEnabled(hwnd), n, text);
    return TRUE;
}

__declspec(dllexport) LRESULT CALLBACK paint_probe_proc(int code, WPARAM wp, LPARAM lp)
{

    const CWPRETSTRUCT *msg = (const CWPRETSTRUCT *)lp;
    if (code >= 0 && msg->message == PROBE_MSG && (out = _wfopen(L"C:\\QA-PM\\paint-probe.txt", L"w, ccs=UTF-8")))
    {
        EnumChildWindows(msg->hwnd, probe, msg->wParam);
        fclose(out);
    }
    return CallNextHookEx(NULL, code, wp, lp);
}

BOOL WINAPI DllMain(HINSTANCE instance, DWORD reason, void *reserved)
{
    (void)instance; (void)reason; (void)reserved;
    return TRUE;
}
