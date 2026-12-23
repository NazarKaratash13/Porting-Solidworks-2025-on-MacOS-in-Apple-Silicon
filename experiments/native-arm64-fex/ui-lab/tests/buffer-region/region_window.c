/* A window that draws a scene once, saves it with WGL_ARB_buffer_region, and puts it back over what was drawn
 * since: the whole way from the program to CADMetalGL's core, without SOLIDWORKS. run-window.sh builds and runs it. */
#include <windows.h>
#include <GL/gl.h>
#include <stdio.h>
#include <string.h>

static int failures;

static void check( BOOL ok, const char *what )
{
    printf( "%s: %s\n", ok ? "ok" : "FAILED", what );
    fflush( stdout );
    if (!ok) failures++;
}

static BOOL pixel_is( int x, int y, BYTE red, BYTE green, BYTE blue )
{
    BYTE pixel[4] = {0};
    glReadBuffer( GL_BACK );
    glReadPixels( x, y, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel );
    return pixel[0] == red && pixel[1] == green && pixel[2] == blue;
}

static BOOL back_is( BYTE red, BYTE green, BYTE blue )
{
    return pixel_is( 100, 50, red, green, blue );
}

static void clear( float red, float green, float blue, double depth )
{
    glClearColor( red, green, blue, 1 );
    glClearDepth( depth );
    glClear( GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT );
}

static void quad( float z )
{
    glColor3f( 1, 1, 1 );
    glBegin( GL_TRIANGLE_STRIP );
    glVertex3f( -1, -1, z );
    glVertex3f( 1, -1, z );
    glVertex3f( -1, 1, z );
    glVertex3f( 1, 1, z );
    glEnd();
}

int main(void)
{
    static PIXELFORMATDESCRIPTOR format = { .nSize = sizeof(format), .nVersion = 1, .iPixelType = PFD_TYPE_RGBA,
        .dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER, .cColorBits = 24, .cDepthBits = 24 };
    WNDCLASSW class = { .style = CS_OWNDC, .lpfnWndProc = DefWindowProcW, .lpszClassName = L"region" };
    HANDLE (WINAPI *create)( HDC, int, UINT );
    VOID (WINAPI *delete)( HANDLE );
    BOOL (WINAPI *save)( HANDLE, int, int, int, int );
    BOOL (WINAPI *restore)( HANDLE, int, int, int, int, int, int );
    const char *(WINAPI *extensions)( HDC );
    HANDLE region;
    HGLRC context;
    HWND hwnd;
    HDC dc;

    RegisterClassW( &class );
    /* In a corner, and never in front of the user's work. */
    hwnd = CreateWindowExW( WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, L"region", L"region", WS_POPUP, 0, 0, 240, 180, 0, 0, 0, NULL );
    dc = GetDC( hwnd );
    if (!SetPixelFormat( dc, ChoosePixelFormat( dc, &format ), &format ) || !(context = wglCreateContext( dc )) ||
        !wglMakeCurrent( dc, context ))
    {
        printf( "FAILED: no OpenGL (error %lu)\n", GetLastError() );
        return 1;
    }
    SetWindowPos( hwnd, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW );
    extensions = (void *)wglGetProcAddress( "wglGetExtensionsStringARB" );
    create = (void *)wglGetProcAddress( "wglCreateBufferRegionARB" );
    delete = (void *)wglGetProcAddress( "wglDeleteBufferRegionARB" );
    save = (void *)wglGetProcAddress( "wglSaveBufferRegionARB" );
    restore = (void *)wglGetProcAddress( "wglRestoreBufferRegionARB" );
    if (GetEnvironmentVariableA( "REGION_NOT_OFFERED", NULL, 0 ))
    {
        check( extensions && !strstr( extensions( dc ), "WGL_ARB_buffer_region" ), "not in the extension string" );
        check( !create && !delete && !save && !restore, "no entry points" );
        return failures;
    }
    check( extensions && strstr( extensions( dc ), "WGL_ARB_buffer_region" ), "in the extension string" );
    check( create && delete && save && restore, "the entry points" );
    if (failures) return failures;

    glViewport( 0, 0, 240, 180 );
    region = create( dc, 0, 2 | 4 );  /* back colour and depth */
    check( region != NULL, "a region" );
    clear( 1, 0, 0, 0.25 );  /* the scene */
    check( save( region, 0, 0, 240, 180 ), "the scene saved" );
    SwapBuffers( dc );
    clear( 0, 0, 1, 1 );
    check( restore( region, 0, 0, 240, 180, 0, 0 ), "the scene put back" );
    check( back_is( 255, 0, 0 ), "its colour is back" );
    glEnable( GL_DEPTH_TEST );
    quad( 0 );  /* depth 0.5, behind the scene */
    check( back_is( 255, 0, 0 ), "its depth is back" );
    quad( -0.9f );  /* the highlight, in front */
    check( back_is( 255, 255, 255 ), "drawn over" );
    SwapBuffers( dc );
    check( restore( region, 0, 0, 240, 180, 0, 0 ) && back_is( 255, 0, 0 ), "and put back again" );
    delete( region );
    check( !restore( region, 0, 0, 240, 180, 0, 0 ), "a deleted region is refused" );

    /* A part of the window, put back elsewhere: y counts from the bottom. */
    region = create( dc, 0, 2 );
    clear( 0, 1, 0, 1 );
    check( region && save( region, 20, 10, 40, 30 ), "a part saved" );
    clear( 0, 0, 1, 1 );
    check( restore( region, 60, 100, 40, 30, 0, 0 ), "a part put back" );
    check( pixel_is( 61, 101, 0, 255, 0 ) && pixel_is( 98, 128, 0, 255, 0 ) && pixel_is( 61, 98, 0, 0, 255 ) &&
           pixel_is( 61, 131, 0, 0, 255 ) && pixel_is( 58, 101, 0, 0, 255 ) && pixel_is( 101, 101, 0, 0, 255 ),
           "only there" );
    delete( region );
    check( glGetError() == GL_NO_ERROR, "no GL error" );
    return failures;
}
