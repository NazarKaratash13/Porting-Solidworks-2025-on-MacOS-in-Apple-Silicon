/* SetWindowRgn in two calls, the first without redraw (SOLIDWORKS' document area).
 * A child painted while the region hides it must get WM_PAINT again after the second call.
 * Exit code: number of failed checks.  Expected: CADNATIVEUI_SW_COMPAT=1 with the patched
 * win32u.so 0, any other run 1 (only the two-call check fails). */
#include <windows.h>
#include <stdio.h>
static int painted;
static LRESULT CALLBACK proc( HWND hwnd, UINT msg, WPARAM wp, LPARAM lp )
{
    if (msg == WM_PAINT)
    {
        PAINTSTRUCT ps;
        BeginPaint( hwnd, &ps );
        if (GetParent( hwnd ) && GetParent( GetParent( hwnd )) && !IsRectEmpty( &ps.rcPaint )) painted++;
        EndPaint( hwnd, &ps );
        return 0;
    }
    return DefWindowProcA( hwnd, msg, wp, lp );
}
static void pump( void ) { MSG m; DWORD t = GetTickCount(); while (GetTickCount() - t < 200) { while (PeekMessageA( &m, 0, 0, 0, PM_REMOVE )) DispatchMessageA( &m ); Sleep( 5 ); } }
static int failed;
static void check( const char *name, int ok ) { printf( "%s %s (painted %d)\n", ok ? "PASS" : "FAIL", name, painted ); if (!ok) failed++; }
int main( void )
{
    WNDCLASSA wc = { 0, proc, 0, 0, GetModuleHandleA( 0 ), 0, LoadCursorA( 0, (LPCSTR)IDC_ARROW ), (HBRUSH)(COLOR_WINDOW + 1), 0, "region_redraw" };
    HWND top, area, panel;
    RegisterClassA( &wc );
    top = CreateWindowA( "region_redraw", "region redraw test", WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN | WS_VISIBLE, 50, 50, 400, 300, 0, 0, 0, 0 );
    area = CreateWindowA( "region_redraw", "", WS_CHILD | WS_VISIBLE | WS_CLIPCHILDREN | WS_CLIPSIBLINGS, 0, 0, 350, 250, top, 0, 0, 0 );
    panel = CreateWindowA( "region_redraw", "", WS_CHILD | WS_VISIBLE, 10, 10, 200, 200, area, 0, 0, 0 );
    (void)panel;
    pump(); check( "panel painted at start", painted > 0 );
    SetWindowRgn( area, CreateRectRgn( 0, 0, 5, 5 ), TRUE ); pump(); painted = 0;
    SetWindowRgn( area, CreateRectRgn( 0, 0, 350, 250 ), TRUE ); pump(); check( "one call with redraw", painted > 0 );
    SetWindowRgn( area, CreateRectRgn( 0, 0, 5, 5 ), TRUE ); pump(); painted = 0;
    SetWindowRgn( area, CreateRectRgn( 0, 0, 350, 250 ), FALSE ); pump(); check( "no redraw asked, none done", painted == 0 );
    SetWindowRgn( area, CreateRectRgn( 0, 0, 350, 250 ), TRUE ); pump(); check( "second call with redraw", painted > 0 );
    painted = 0;
    SetWindowRgn( area, CreateRectRgn( 0, 0, 350, 250 ), FALSE ); SetWindowRgn( area, CreateRectRgn( 0, 0, 350, 250 ), TRUE ); pump();
    check( "same region again paints nothing", painted == 0 );
    return failed;
}
