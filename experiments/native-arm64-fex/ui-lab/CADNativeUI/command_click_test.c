/* Command+click must reach the application as Ctrl+click where Command is Ctrl
 * (winemac-command-click.patch).  The window waits for an ordinary click and a Command+click in it
 * (command_click.swift makes both) and checks that each arrives with its button up, the second
 * with MK_CONTROL.  Run with CADNATIVEUI_MAC_KEYS=1.  Exit code: 0 both arrived, 1 the
 * Command+click was lost, 2 not even the ordinary click came within 20 s.  Without the patch: 1. */
#include <windows.h>
#include <stdio.h>
static int plain, ctrl, up;
static LRESULT CALLBACK proc( HWND hwnd, UINT msg, WPARAM wp, LPARAM lp )
{
    switch (msg)
    {
    case WM_LBUTTONDOWN: if (wp & MK_CONTROL) ctrl++; else plain++; break;
    case WM_LBUTTONUP: up++; break;
    }
    return DefWindowProcA( hwnd, msg, wp, lp );
}
int main( void )
{
    WNDCLASSA wc = { 0, proc, 0, 0, GetModuleHandleA( 0 ), 0, LoadCursorA( 0, (LPCSTR)IDC_ARROW ), (HBRUSH)(COLOR_WINDOW + 1), 0, "command_click" };
    DWORD start = GetTickCount(), clicked = 0;
    MSG msg;
    RegisterClassA( &wc );
    SetForegroundWindow( CreateWindowA( "command_click", "command click test", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 60, 60, 400, 300, 0, 0, 0, 0 ) );
    while (GetTickCount() - start < 20000 && !(clicked && GetTickCount() - clicked > 3000))
    {
        while (PeekMessageA( &msg, 0, 0, 0, PM_REMOVE )) DispatchMessageA( &msg );
        if (plain && !clicked) clicked = GetTickCount();
        Sleep( 10 );
    }
    printf( "click %d, Ctrl+click %d, button up %d\n", plain, ctrl, up );
    if (!plain) { printf( "SKIP no click came\n" ); return 2; }
    if (ctrl != 1 || up != plain + ctrl) { printf( "FAIL the Command+click was lost\n" ); return 1; }
    printf( "PASS\n" );
    return 0;
}
