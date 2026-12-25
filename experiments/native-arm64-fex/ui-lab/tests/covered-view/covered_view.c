/* When a document window over the whole view makes room at once in CADMetalGL's mask, and when it waits.
 * run.py takes the functions under test from unix_window.m (covers.inc). */
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "wmgl_window.h"

static int inside( const struct wmgl_hole *hole, const struct wmgl_hole *around )
{
    return hole->x >= around->x && hole->x + hole->width <= around->x + around->width &&
           hole->y >= around->y && hole->y + hole->height <= around->y + around->height;
}

#include "covers.inc"

static int failed;

static void check( int ok, const char *what )
{
    printf( "%s: %s\n", ok ? "PASS" : "FAIL", what );
    if (!ok) failed = 1;
}

static struct wmgl_placement view( int x, int y, int width, int height, int picture )
{
    return (struct wmgl_placement) { .top_level = 1, .x = x, .y = y, .width = width, .height = height, .clip_x = x,
                                     .clip_y = y, .clip_width = width, .clip_height = height, .visible = 1,
                                     .picture = picture };
}

int main(void)
{
    /* The window of document B is raised over A, both maximized. */
    const struct wmgl_hole raised = { 0, 80, 1600, 900 };
    const struct wmgl_placement a = view( 300, 100, 1300, 880, WMGL_PICTURE_FITS );
    struct wmgl_placement b = view( 300, 100, 1300, 880, WMGL_PICTURE_FITS );

    check( covers_view( &a, &raised ), "the raised window hides all of the other view" );
    check( shows_picture( &b, &a, &raised ), "its view has a picture: it is seen at once" );
    b.picture = WMGL_PICTURE_OTHER;
    check( !shows_picture( &b, &a, &raised ), "a picture of another size waits for the next frame" );
    b.picture = WMGL_PICTURE_NONE;
    check( !shows_picture( &b, &a, &raised ), "so does a new document" );
    b.picture = 0;
    check( !shows_picture( &b, &a, &raised ), "and a view whose pictures are not whole" );
    b.picture = WMGL_PICTURE_FITS;
    b.holes[b.hole_count++] = raised;
    check( !shows_picture( &b, &a, &raised ), "a view that the same window hides is no reason to hurry" );
    b.holes[0] = (struct wmgl_hole) { 700, 100, 400, 60 };
    check( shows_picture( &b, &a, &raised ), "a toolbar over the raised view changes nothing" );
    b.visible = 0;
    check( !shows_picture( &b, &a, &raised ), "a hidden view does not count" );
    b.visible = 1;
    b.top_level = 2;
    check( !shows_picture( &b, &a, &raised ), "nor one in another main window" );
    b = view( 1700, 100, 200, 200, WMGL_PICTURE_FITS );
    check( !shows_picture( &b, &a, &raised ), "nor one beside the raised window" );
    b = view( 300, 100, 1300, 880, WMGL_PICTURE_FITS );
    b.clip_width = 0;
    check( !shows_picture( &b, &a, &raised ), "nor one that its parents cut off" );
    return failed;
}
