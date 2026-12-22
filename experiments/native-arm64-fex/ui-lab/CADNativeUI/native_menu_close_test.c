/* The macOS menu bar must close every popup it asks the application to prepare
 * (winemac-native-menu-close.patch).  A window with a normal menu waits until something opens its
 * menus in the macOS menu bar (native_menu_walk.swift does it through accessibility) and checks that
 * each WM_INITMENUPOPUP is followed by WM_UNINITMENUPOPUP and by WM_MENUSELECT "menu closed".
 * Run with CADNATIVEUI_NATIVE_MENU=1.  Exit code: 0 all closed, 1 a popup was left open,
 * 2 nobody opened a menu within 20 s.  Without the patch: 1. */
#include <windows.h>
#include <stdio.h>
static int opened, uninit, closed, open_now, last;
static LRESULT CALLBACK proc( HWND hwnd, UINT msg, WPARAM wp, LPARAM lp )
{
    switch (msg)
    {
    case WM_INITMENUPOPUP: opened++; open_now = 1; last = GetTickCount(); break;
    case WM_UNINITMENUPOPUP: uninit++; break;
    case WM_MENUSELECT: if (HIWORD(wp) == 0xffff && !lp) { closed++; open_now = 0; } break;
    }
    return DefWindowProcA( hwnd, msg, wp, lp );
}
int main( void )
{
    WNDCLASSA wc = { 0, proc, 0, 0, GetModuleHandleA( 0 ), 0, LoadCursorA( 0, (LPCSTR)IDC_ARROW ), (HBRUSH)(COLOR_WINDOW + 1), 0, "native_menu_close" };
    HMENU bar = CreateMenu(), file = CreatePopupMenu(), sub = CreatePopupMenu();
    DWORD start = GetTickCount();
    HWND hwnd;
    MSG msg;
    AppendMenuA( sub, MF_STRING, 101, "Inner item" );
    AppendMenuA( file, MF_STRING, 100, "Item" );
    AppendMenuA( file, MF_POPUP, (UINT_PTR)sub, "Inner" );
    AppendMenuA( bar, MF_POPUP, (UINT_PTR)file, "TestMenu" );
    RegisterClassA( &wc );
    hwnd = CreateWindowA( "native_menu_close", "native menu close test", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 60, 60, 400, 300, 0, bar, 0, 0 );
    SetForegroundWindow( hwnd );
    while (GetTickCount() - start < 20000 && !(opened && GetTickCount() - last > 1500))
    {
        while (PeekMessageA( &msg, 0, 0, 0, PM_REMOVE )) DispatchMessageA( &msg );
        Sleep( 10 );
    }
    printf( "opened %d, WM_UNINITMENUPOPUP %d, closed %d\n", opened, uninit, closed );
    if (!opened) { printf( "SKIP no menu was opened\n" ); return 2; }
    if (uninit != opened || open_now || !closed) { printf( "FAIL a popup was left open\n" ); return 1; }
    printf( "PASS\n" );
    return 0;
}
