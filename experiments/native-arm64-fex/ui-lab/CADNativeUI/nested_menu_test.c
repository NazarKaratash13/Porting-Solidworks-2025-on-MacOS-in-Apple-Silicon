/* Nested TrackPopupMenu (win32u-solidworks-nested-menu.patch; build with x86_64-w64-mingw32-gcc -o nested.exe nested_menu_test.c -luser32,
   run with CADNATIVEUI_SW_COMPAT=1): while one context menu is tracking, a timer of the owner asks for another one
   (as SOLIDWORKS's CommandManager does on right clicks that reach it during the menu loop). Windows refuses
   the second with ERROR_POPUP_ALREADY_ACTIVE; prints how many menu windows exist at once. */
#include <windows.h>
#include <stdio.h>
static int calls, most;
static BOOL CALLBACK count(HWND h, LPARAM p) { char c[16]; GetClassNameA(h, c, sizeof c); if (!strcmp(c, "#32768") && IsWindowVisible(h)) ++*(int*)p; return TRUE; }
static int menus(void) { int n = 0; EnumWindows(count, (LPARAM)&n); return n; }
static LRESULT CALLBACK proc(HWND w, UINT m, WPARAM wp, LPARAM lp) {
    if (m == WM_TIMER) {
        int n = menus(); if (n > most) most = n;
        if (++calls > 6) { KillTimer(w, 1); EndMenu(); return 0; }
        HMENU menu = CreatePopupMenu(); AppendMenuA(menu, MF_STRING, 1, "Inner");
        BOOL ok = TrackPopupMenu(menu, TPM_RETURNCMD, 100 + calls * 10, 100 + calls * 10, 0, w, NULL);
        printf("nested call %d: ret=%d err=%lu menus_before=%d\n", calls, ok, ok ? 0 : GetLastError(), n); fflush(stdout);
        DestroyMenu(menu); return 0;
    }
    return DefWindowProcA(w, m, wp, lp);
}
int main(void) {
    WNDCLASSA c = {0}; c.lpfnWndProc = proc; c.lpszClassName = "nested"; c.hInstance = GetModuleHandleA(NULL); RegisterClassA(&c);
    HWND w = CreateWindowA("nested", "nested", WS_OVERLAPPEDWINDOW, 50, 50, 300, 200, 0, 0, c.hInstance, 0);
    ShowWindow(w, SW_SHOW); SetForegroundWindow(w);
    SetTimer(w, 1, 300, NULL);
    HMENU menu = CreatePopupMenu(); AppendMenuA(menu, MF_STRING, 1, "Outer");
    BOOL ok = TrackPopupMenu(menu, TPM_RETURNCMD, 80, 80, 0, w, NULL);
    printf("outer ret=%d most_menus_at_once=%d\n", ok, most);
    return 0;
}
