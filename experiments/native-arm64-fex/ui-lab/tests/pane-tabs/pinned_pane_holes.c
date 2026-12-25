/* The holes CADMetalGL leaves in the layer of the model view (cadmetalgl-ancestor-regions.patch).
 * run.py writes holes.inc: the hole functions of the patched winemetalgl.c, unchanged.
 * The windows are those of SOLIDWORKS 2025 with a document open and the Task Pane pinned,
 * then unpinned. Exit code: failed checks. */
#include <windows.h>
#include <stdio.h>

#define WMGL_MAX_HOLES 32
struct wmgl_rect { int x, y, width, height; };
struct wmgl_window_placement { BOOL visible; unsigned int hole_count; struct wmgl_rect holes[WMGL_MAX_HOLES]; };
static BOOL is_tracked( HWND hwnd ) { (void)hwnd; return FALSE; }
static BOOL zorder_clip_enabled(void) { return TRUE; }
#include "holes.inc"

static int failed;
static HWND child( HWND parent, int x, int y, int w, int h )
{
    return CreateWindowA( "pane_holes", "", WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS, x, y, w, h, parent, 0, 0, 0 );
}
static BOOL hole_at( const struct wmgl_window_placement *p, int x, int y )
{
    for (unsigned int i = 0; i < p->hole_count; i++)
        if (x >= p->holes[i].x && x < p->holes[i].x + p->holes[i].width &&
            y >= p->holes[i].y && y < p->holes[i].y + p->holes[i].height) return TRUE;
    return FALSE;
}
static void check( const char *name, BOOL got, BOOL expected )
{
    printf( "%s %s\n", got == expected ? "PASS" : "FAIL", name );
    failed += got != expected;
}
static void cut( HWND area, int w, int h, int x0, int y0, int x1, int y1 )
{
    HRGN all = CreateRectRgn( 0, 0, w, h ), tabs = CreateRectRgn( x0, y0, x1, y1 );
    CombineRgn( all, all, tabs, RGN_DIFF );
    DeleteObject( tabs );
    SetWindowRgn( area, all, TRUE );
}
static struct wmgl_window_placement holes( HWND view, HWND top )
{
    struct wmgl_window_placement p = { TRUE };
    RECT clip;
    GetClientRect( view, &clip );
    MapWindowPoints( view, top, (POINT *)&clip, 2 );
    zorder_clip_holes( view, top, NULL, &clip, &p );
    return p;
}

int main(void)
{
    WNDCLASSA wc = { .lpfnWndProc = DefWindowProcA, .hInstance = GetModuleHandleA( 0 ), .lpszClassName = "pane_holes" };
    struct wmgl_window_placement p;
    HWND top, area, dock, frame, view, slider;

    RegisterClassA( &wc );
    top = CreateWindowA( "pane_holes", "", WS_POPUP | WS_VISIBLE, 0, 0, 900, 600, 0, 0, 0, 0 );
    area = child( top, 0, 50, 814, 500 );                   /* swMdiClient */
    dock = child( top, 800, 50, 100, 500 );                 /* pinned pane; its tabs are 800..814, 100..268 */
    SetWindowPos( dock, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE );
    frame = child( area, 0, 0, 814, 500 );                  /* the document */
    view = child( frame, 0, 0, 814, 500 );                  /* its GL view */

    p = holes( view, top );
    check( "no region, nothing above: no hole", p.hole_count != 0, FALSE );

    cut( area, 814, 500, 800, 50, 814, 218 );
    p = holes( view, top );
    check( "pinned: tabs are a hole", hole_at( &p, 807, 180 ), TRUE );
    check( "pinned: view above the tabs stays", hole_at( &p, 807, 70 ), FALSE );
    check( "pinned: view below the tabs stays", hole_at( &p, 807, 400 ), FALSE );
    check( "pinned: model stays", hole_at( &p, 400, 180 ), FALSE );
    check( "pinned: one rectangle", p.hole_count == 1, TRUE );

    SetWindowRgn( area, NULL, TRUE );
    p = holes( view, top );
    check( "region removed: hole gone", hole_at( &p, 807, 180 ), FALSE );

    cut( frame, 814, 500, 0, 0, 20, 20 );
    p = holes( view, top );
    check( "region of a nearer ancestor", hole_at( &p, 10, 60 ) && !hole_at( &p, 30, 60 ), TRUE );
    SetWindowRgn( frame, NULL, TRUE );

    slider = child( area, 700, 0, 114, 500 );               /* unpinned pane, above the document */
    SetWindowPos( slider, HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE );
    p = holes( view, top );
    check( "unpinned: pane above the view is a hole", hole_at( &p, 750, 180 ) && !hole_at( &p, 650, 180 ), TRUE );
    DestroyWindow( top );
    return failed;
}
