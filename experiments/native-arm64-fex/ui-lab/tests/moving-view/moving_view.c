/* The holes of CADMetalGL's mask that stay until the next frame, while a document window moves.
 * run.py takes the functions under test from unix_window.m (holes.inc). */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "wmgl_window.h"

struct left_hole
{
    struct wmgl_hole hole;
    uint64_t placement;
};

typedef struct
{
    struct wmgl_placement latest;
    struct wmgl_hole holes[WMGL_WINDOW_MAX_HOLES];
    uint32_t hole_count;
    int32_t hole_x, hole_y, hole_width, hole_height;
    struct left_hole left[WMGL_WINDOW_MAX_HOLES];
    uint32_t left_count;
    uint64_t latest_number;
} WineMetalGLHost;

/* The test has no main queue: it lets the holes go itself. */
#define dispatch_after( ... ) ((void)number)
static void place_on_main_thread( WineMetalGLHost *host, struct wmgl_placement placement, uint64_t number )
{
    host->latest = placement;
    host->latest_number = number;
}

#include "holes.inc"

static WineMetalGLHost host;
static int failed;

static void check( int ok, const char *what )
{
    printf( "%s: %s\n", ok ? "PASS" : "FAIL", what );
    if (!ok) failed = 1;
}

/* What place_on_main_thread and make_holes do with the holes. */
static void place( int x, int y, int width, int height, const struct wmgl_hole *holes, uint32_t count )
{
    host.latest = (struct wmgl_placement) { .x = x, .y = y, .width = width, .height = height, .visible = 1,
                                            .hole_count = count };
    memcpy( host.latest.holes, holes, count * sizeof(*holes) );
    host.latest_number++;
#ifdef MOVE_HOLES
    move_holes( &host, &host.latest );
#endif
    keep_left_holes( &host, &host.latest );
    memcpy( host.holes, holes, count * sizeof(*holes) );
    host.hole_count = count;
}

static int kept_at( int x, int y, int width, int height )
{
    const struct wmgl_hole hole = { x, y, width, height };
    uint32_t i;
    for (i = 0; i < host.left_count; i++)
        if (!memcmp( &host.left[i].hole, &hole, sizeof(hole) )) return 1;
    return 0;
}

int main(void)
{
    struct wmgl_hole holes[2] = { { 100, 100, 200, 500 }, { 700, 300, 50, 50 } };
    uint32_t most = 0;
    int i;

    /* A document window is dragged: the tree panel over its view moves along. */
    place( 100, 100, 800, 600, holes, 1 );
    srand( 1 );
    for (i = 0; i < 1000; i++)
    {
        int dx = rand() % 41 - 20, dy = rand() % 41 - 20;
        holes[0].x += dx;
        holes[0].y += dy;
        place( host.latest.x + dx, host.latest.y + dy, 800, 600, holes, 1 );
        if (host.left_count > most) most = host.left_count;
    }
    check( !most, "a panel that moves with its view leaves nothing" );

    /* A window that stays while the view under it moves: the picture has its old place. */
    memset( &host, 0, sizeof(host) );
    holes[0] = (struct wmgl_hole) { 300, 300, 100, 100 };
    place( 100, 100, 800, 600, holes, 1 );
    place( 130, 110, 800, 600, holes, 1 );
    check( host.left_count == 1 && kept_at( 330, 310, 100, 100 ), "what a still window hid moves with the picture" );

    /* A panel closes, then the view moves before its next frame. */
    memset( &host, 0, sizeof(host) );
    place( 100, 100, 800, 600, holes, 1 );
    place( 100, 100, 800, 600, NULL, 0 );
    check( host.left_count == 1 && kept_at( 300, 300, 100, 100 ), "a closed panel's hole stays until the next frame" );
    place( 50, 80, 800, 600, NULL, 0 );
    check( host.left_count == 1 && kept_at( 250, 280, 100, 100 ), "it moves with the view" );
    leave_holes( &host, host.latest_number );
    check( !host.left_count, "the next frame lets go of it" );

    /* The size changes too: as before the patch. */
    memset( &host, 0, sizeof(host) );
    place( 100, 100, 800, 600, holes, 1 );
    place( 80, 100, 820, 600, holes, 1 );
    check( !host.left_count, "a still window over a view that is resized leaves nothing" );
    return failed;
}
