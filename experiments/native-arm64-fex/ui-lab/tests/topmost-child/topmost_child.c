/* win32u-solidworks-topmost-child.patch: SetWindowPos( child, HWND_TOPMOST or HWND_NOTOPMOST, ..., 0 ) leaves
 * the child where it is, as on Windows; every other call moves it. Needs the patched engine with
 * CADNATIVEUI_SW_COMPAT=1 and CADNATIVEUI_TOPMOST_CHILD=1. Exit code: failed checks. */
#include <windows.h>
#include <stdio.h>

static HWND parent, child, sibling;
static int failed;

static RECT place( HWND hwnd )
{
    RECT rect;
    GetWindowRect( hwnd, &rect );
    MapWindowPoints( HWND_DESKTOP, parent, (POINT *)&rect, 2 );
    return rect;
}
static void check( const char *name, int x, int y, int width, int height )
{
    RECT rect = place( child ), expected = { x, y, x + width, y + height };
    BOOL ok = EqualRect( &rect, &expected );
    printf( "%s %s: %ld,%ld %ldx%ld\n", ok ? "PASS" : "FAIL", name, rect.left, rect.top,
            rect.right - rect.left, rect.bottom - rect.top );
    failed += !ok;
}
static DWORD WINAPI shrink( void *after )
{
    /* As the MFC layout does: 5 pixels less each time. */
    for (int i = 1; i <= 20; i++) SetWindowPos( child, after, 10 + 5 * i, 10, 200 - 10 * i, 30, 0 );
    return 0;
}

int main(void)
{
    HANDLE thread;
    HDWP defer;
    MSG msg;

    parent = CreateWindowA( "static", "", WS_POPUP | WS_VISIBLE | WS_CLIPCHILDREN, 0, 0, 400, 300, 0, 0, 0, 0 );
    child = CreateWindowA( "button", "Direction 1", WS_CHILD | WS_VISIBLE, 10, 10, 200, 30, parent, 0, 0, 0 );
    sibling = CreateWindowA( "button", "over it", WS_CHILD | WS_VISIBLE, 50, 20, 200, 30, parent, 0, 0, 0 );
    SetWindowPos( sibling, HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE );

    shrink( HWND_TOPMOST );
    check( "HWND_TOPMOST", 10, 10, 200, 30 );
    shrink( HWND_NOTOPMOST );
    check( "HWND_NOTOPMOST", 10, 10, 200, 30 );
    defer = BeginDeferWindowPos( 1 );
    defer = DeferWindowPos( defer, child, HWND_TOPMOST, 20, 20, 50, 20, 0 );
    EndDeferWindowPos( defer );
    printf( "INFO DeferWindowPos, not known for Windows: %ld,%ld\n", place( child ).left, place( child ).top );
    SetWindowPos( child, 0, 10, 10, 200, 30, SWP_NOZORDER );

    thread = CreateThread( NULL, 0, shrink, HWND_TOPMOST, 0, NULL );
    while (MsgWaitForMultipleObjects( 1, &thread, FALSE, INFINITE, QS_ALLINPUT ) == WAIT_OBJECT_0 + 1)
        while (PeekMessageA( &msg, 0, 0, 0, PM_REMOVE )) DispatchMessageA( &msg );
    check( "HWND_TOPMOST from another thread", 10, 10, 200, 30 );

    SetWindowPos( child, HWND_TOP, 15, 16, 100, 20, 0 );
    check( "HWND_TOP moves", 15, 16, 100, 20 );
    SetWindowPos( child, HWND_TOPMOST, 20, 21, 90, 25, SWP_NOACTIVATE );
    check( "with flags moves", 20, 21, 90, 25 );
    SetWindowPos( parent, HWND_TOPMOST, 30, 40, 400, 300, 0 );
    {
        RECT rect;
        GetWindowRect( parent, &rect );
        printf( "%s top-level window moves\n", rect.left == 30 && rect.top == 40 ? "PASS" : "FAIL" );
        failed += rect.left != 30 || rect.top != 40;
    }
    return failed;
}
