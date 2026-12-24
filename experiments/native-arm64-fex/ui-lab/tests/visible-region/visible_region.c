/* CADMetalGL's mask of the model view against the part of it that Wine itself calls visible (SYSRGN),
 * on random window trees. run.py writes types.inc and holes.inc from the patched winemetalgl.c.
 *
 *     visible_region <first seed> <seeds> <views> <round regions 0|1> <events 0|1|2>
 *
 * Two things are checked for every view after every change of a window:
 *   mask   what CADMetalGL works out now is what SYSRGN says;
 *   stale  what CADMetalGL was last told by window events is what it would work out now, so a view
 *          that draws no frame (a model at rest) shows the right thing.
 * Wine 9 sends no EVENT_OBJECT_LOCATIONCHANGE, the port's engine (11.22) does after a move, a new size
 * and SetWindowRgn, but not after a change of order alone. <events>:
 *   0  the test sends what the engine does;
 *   1  and also what win32u-solidworks-reorder-event.patch adds;
 *   2  the test sends nothing: Wine is the patched engine itself. */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>

#define WIDTH 400
#define HEIGHT 300
#define MAX_VIEWS 40
#ifndef DCX_USESTYLE
#define DCX_USESTYLE 0x00010000
#endif

#include "types.inc"
#define WMGL_WARN(...) printf( __VA_ARGS__ )
enum { unix_wmgl_place_window };
static HINSTANCE module;
static HWND views[MAX_VIEWS];
static int view_count;
static struct wmgl_window_placement told[MAX_VIEWS];

static void upscalegl_render_size( HWND hwnd, int width, int height, int *render_width, int *render_height )
{
    *render_width = width;
    *render_height = height;
}
static void wmgl_unix_call( unsigned int code, void *args )
{
    struct wmgl_window_placement *window = args;
    for (int i = 0; i < view_count; i++) if ((UINT64)(ULONG_PTR)views[i] == window->hwnd) told[i] = *window;
}
#include "holes.inc"

static HRGN mask_region( const struct wmgl_window_placement *p )
{
    HRGN region = CreateRectRgn( 0, 0, 0, 0 ), hole = CreateRectRgn( 0, 0, 0, 0 );
    if (p->visible) SetRectRgn( region, p->clip_x, p->clip_y, p->clip_x + p->clip_width, p->clip_y + p->clip_height );
    for (unsigned int i = 0; p->visible && i < p->hole_count; i++)
    {
        const struct wmgl_rect *r = &p->holes[i];
        SetRectRgn( hole, r->x, r->y, r->x + r->width, r->y + r->height );
        CombineRgn( region, region, hole, RGN_DIFF );
    }
    DeleteObject( hole );
    return region;
}
static HRGN system_region( HWND view, HWND top )
{
    HRGN region = CreateRectRgn( 0, 0, 0, 0 );
    HDC dc = GetDCEx( view, 0, DCX_CACHE | DCX_USESTYLE );
    POINT origin = { 0, 0 };
    GetRandomRgn( dc, region, SYSRGN );
    ReleaseDC( view, dc );
    ClientToScreen( top, &origin );
    OffsetRgn( region, -origin.x, -origin.y );
    return region;
}
static BOOL same( HRGN a, HRGN b )
{
    HRGN diff = CreateRectRgn( 0, 0, 0, 0 );
    BOOL ret = CombineRgn( diff, a, b, RGN_XOR ) == NULLREGION;
    DeleteObject( diff );
    return ret;
}

static HWND others[MAX_VIEWS + 16];
static int other_count;
static int pick( int count ) { return rand() % count; }
static HWND window( HWND parent, int x, int y, int width, int height )
{
    return CreateWindowA( "visible_region", "", WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS | WS_CLIPCHILDREN,
                          x, y, width, height, parent, 0, module, 0 );
}
static void shape( HWND hwnd, BOOL round )
{
    HRGN region, cut;
    RECT rect;
    int width, height;

    GetWindowRect( hwnd, &rect );
    width = rect.right - rect.left;
    height = rect.bottom - rect.top;
    if (round) region = CreateRoundRectRgn( 0, 0, width, height, 10 + pick( 60 ), 10 + pick( 60 ) );
    else
    {
        region = CreateRectRgn( 0, 0, width, height );
        cut = CreateRectRgn( pick( width ), pick( height ), width, height );
        CombineRgn( region, region, cut, RGN_DIFF );
        DeleteObject( cut );
    }
    SetWindowRgn( hwnd, region, pick( 2 ) );
}
/* EVENT_OBJECT_LOCATIONCHANGE as the engine sends it. */
static int events;
static void moved( HWND hwnd ) { if (events < 2) NotifyWinEvent( EVENT_OBJECT_LOCATIONCHANGE, hwnd, OBJID_WINDOW, CHILDID_SELF ); }

static const char *const names[] = { "show/hide", "move", "raise", "lower", "region", "no region", "destroy", "redraw on" };

int main( int argc, char **argv )
{
    WNDCLASSA wc = { .lpfnWndProc = DefWindowProcA, .lpszClassName = "visible_region" };
    int first, seeds, wanted, checks = 0, masks = 0, stale = 0, large = 0, by[8] = { 0 };
    BOOL round;

    if (argc != 6) return 2;
    first = atoi( argv[1] ); seeds = atoi( argv[2] ); wanted = atoi( argv[3] );
    round = atoi( argv[4] ); events = atoi( argv[5] );
    if (wanted < 1 || wanted > MAX_VIEWS) return 2;
    SetEnvironmentVariableA( "SWV3_WMGL_ZORDER_CLIP", "1" );
    module = wc.hInstance = GetModuleHandleA( 0 );
    RegisterClassA( &wc );
    watch_child_windows( NULL, NULL, NULL );
    for (int seed = first; seed < first + seeds; seed++)
    {
        HWND top, area;

        srand( seed );
        other_count = view_count = window_count = window_checks = 0;
        top = CreateWindowA( "visible_region", "", WS_POPUP | WS_VISIBLE, 0, 0, WIDTH, HEIGHT, 0, 0, module, 0 );
        area = window( top, 0, 20, WIDTH, HEIGHT - 20 );
        while (view_count < wanted)  /* documents, each with its view */
        {
            HWND frame = window( area, pick( 20 ), pick( 20 ), WIDTH - pick( 60 ), HEIGHT - pick( 60 ) );
            others[other_count++] = frame;
            views[view_count] = windows[window_count++] = window( frame, 0, 0, WIDTH - 60, HEIGHT - 60 );
            view_count++;
        }
        for (int i = 0; i < 8; i++)  /* panels, at any level */
        {
            HWND view = views[pick( view_count )];
            HWND parents[] = { top, area, view, GetParent( view ) };
            int width = 20 + pick( WIDTH / 2 ), height = 20 + pick( HEIGHT / 2 );
            others[other_count++] = window( parents[pick( 4 )], pick( WIDTH - width + 40 ) - 20,
                                            pick( HEIGHT - height + 40 ) - 20, width, height );
        }
        for (int i = 0; i < view_count; i++) hwnd_placement( views[i], NULL, &told[i] );

        for (int step = 0; step < 25; step++)
        {
            HWND hwnd = others[pick( other_count )], before;
            int change = pick( 8 );

            if (!IsWindow( hwnd )) continue;
            switch (change)
            {
            case 0: ShowWindow( hwnd, IsWindowVisible( hwnd ) ? SW_HIDE : SW_SHOWNA ); break;
            case 1:
                SetWindowPos( hwnd, 0, pick( WIDTH ), pick( HEIGHT ), 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE );
                moved( hwnd );
                break;
            case 2: case 3:
                before = GetWindow( hwnd, GW_HWNDPREV );
                SetWindowPos( hwnd, change == 2 ? HWND_TOP : HWND_BOTTOM, 0, 0, 0, 0,
                              SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE );
                if (events == 1 && GetWindow( hwnd, GW_HWNDPREV ) != before)
                    NotifyWinEvent( EVENT_OBJECT_REORDER, GetParent( hwnd ), OBJID_WINDOW, CHILDID_SELF );
                break;
            case 4: shape( hwnd, round ); moved( hwnd ); break;
            case 5: SetWindowRgn( hwnd, NULL, TRUE ); moved( hwnd ); break;
            case 6: if (GetWindow( hwnd, GW_CHILD )) continue; DestroyWindow( hwnd ); break;
            case 7:  /* a frame drawn while a panel fills its controls */
                if (!(GetWindowLongA( hwnd, GWL_STYLE ) & WS_VISIBLE)) continue;
                SendMessageA( hwnd, WM_SETREDRAW, FALSE, 0 );
                for (int i = 0; i < view_count; i++) hwnd_placement( views[i], NULL, &told[i] );
                SendMessageA( hwnd, WM_SETREDRAW, TRUE, 0 );
                if (events == 1) NotifyWinEvent( EVENT_OBJECT_REORDER, GetParent( hwnd ), OBJID_WINDOW, CHILDID_SELF );
                break;
            }
            for (int i = 0; i < view_count; i++)
            {
                struct wmgl_window_placement now;
                HRGN mask, system, old;

                hwnd_placement( views[i], NULL, &now );
                mask = mask_region( &now );
                system = system_region( views[i], top );
                old = mask_region( &told[i] );
                checks++;
                large += now.hole_count > 32;
                if (!same( mask, system ) && masks++ < 3) printf( "  mask: seed %d step %d view %d after %s, %u holes\n",
                                                                  seed, step, i, names[change], now.hole_count );
                if (!same( old, mask )) stale++, by[change]++;
                told[i] = now;
                DeleteObject( mask ); DeleteObject( system ); DeleteObject( old );
            }
        }
        DestroyWindow( top );
    }
    printf( "%d views, %s regions: %d checks, %d with over 32 holes; mask is not SYSRGN: %d; stale: %d", wanted,
            round ? "round" : "plain", checks, large, masks, stale );
    for (int i = 0; i < 8; i++) if (by[i]) printf( ", %s %d", names[i], by[i] );
    printf( "\n" );
    return !checks || masks || stale;
}
