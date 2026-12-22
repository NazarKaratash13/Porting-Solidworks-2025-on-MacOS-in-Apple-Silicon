/* A window that draws a scene only when it is told to paint, as SOLIDWORKS does: with the CADMetalGL of
 * cadmetalgl-still-samples.patch and -still-frames.patch its picture is drawn again once it stands still.
 * Counts the paints, with and without a swap interval. run-window.sh builds and runs it; no SOLIDWORKS. */
#include <windows.h>
#include <GL/gl.h>
#include <stdio.h>

static HDC dc;
static UINT paints;

static void paint( HWND hwnd )
{
    RECT rect;

    paints++;
    GetClientRect( hwnd, &rect );
    glViewport( 0, 0, rect.right, rect.bottom );
    glClearColor( 0.9f, 0.95f, 1, 1 );
    glClear( GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT );
    glEnable( GL_DEPTH_TEST );
    glBegin( GL_TRIANGLES );
    glColor3f( 0.2f, 0.3f, 0.4f );
    glVertex3f( -0.8f, -0.7f, 0 );
    glVertex3f( 0.9f, -0.5f, 0 );
    glVertex3f( 0.1f, 0.8f, 0 );
    glEnd();
    SwapBuffers( dc );
}

static LRESULT CALLBACK window_proc( HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam )
{
    PAINTSTRUCT ps;
    if (message != WM_PAINT || !dc) return DefWindowProcW( hwnd, message, wparam, lparam );
    BeginPaint( hwnd, &ps );
    paint( hwnd );
    EndPaint( hwnd, &ps );
    return 0;
}

static void run( DWORD ms )
{
    const DWORD end = GetTickCount() + ms;
    MSG message;
    while ((LONG)(end - GetTickCount()) > 0)
    {
        while (PeekMessageW( &message, 0, 0, 0, PM_REMOVE )) DispatchMessageW( &message );
        MsgWaitForMultipleObjects( 0, NULL, FALSE, 5, QS_ALLINPUT );
    }
}

static int try_interval( int interval )
{
    static PIXELFORMATDESCRIPTOR format = { .nSize = sizeof(format), .nVersion = 1, .iPixelType = PFD_TYPE_RGBA,
        .dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER, .cColorBits = 24, .cDepthBits = 24 };
    BOOL (WINAPI *swap_interval)( int );
    /* In a corner, and never in front of the user's work. */
    HWND hwnd = CreateWindowExW( WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, L"still", L"still", WS_POPUP, 0, 0, 240, 180,
                                 0, 0, 0, NULL );
    HGLRC context;

    dc = GetDC( hwnd );
    if (!SetPixelFormat( dc, ChoosePixelFormat( dc, &format ), &format ) || !(context = wglCreateContext( dc )) ||
        !wglMakeCurrent( dc, context ) || !(swap_interval = (void *)wglGetProcAddress( "wglSwapIntervalEXT" )))
    {
        printf( "FAILED: no OpenGL (error %lu)\n", GetLastError() );
        return 1;
    }
    swap_interval( interval );
    paints = 0;
    SetWindowPos( hwnd, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW );
    run( 3000 );
    printf( "%s: %s, swap interval %d: %u paints, 17 or more expected\n", paints >= 17 ? "ok" : "FAILED",
            (const char *)glGetString( GL_RENDERER ), interval, paints );
    fflush( stdout );
    wglMakeCurrent( NULL, NULL );
    wglDeleteContext( context );
    dc = NULL;
    DestroyWindow( hwnd );
    return paints < 17;
}

int main(void)
{
    WNDCLASSW class = { .style = CS_OWNDC, .lpfnWndProc = window_proc, .lpszClassName = L"still" };

    RegisterClassW( &class );
    return try_interval( 1 ) + try_interval( 0 );  /* SOLIDWORKS draws without one */
}
