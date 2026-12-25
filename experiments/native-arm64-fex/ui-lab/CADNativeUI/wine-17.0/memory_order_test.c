/* x86 memory order between two threads, with the loads and stores written in assembly so that no compiler moves them.
 * Message passing: data, then flag, with plain MOV. On x86 a reader that sees the flag sees the data. The count
 * of changes shows that the two threads do run against each other. Vectors: the same through MOVUPS.
 * Exit code 1 if the integer case breaks the order.
 *   x86_64-w64-mingw32-gcc -O2 -o memory_order_test.exe memory_order_test.c [seconds] */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>

struct slot { LONG64 v[2]; char pad[240]; };
static struct slot data[64], flag[64];
static volatile LONG go;
static LONG64 bad, seen;
static int vectors;

static inline void store( LONG64 *p, LONG64 v ) { __asm__ volatile( "movq %1,%0" : "=m"(*p) : "r"(v) : "memory" ); }
static inline LONG64 load( LONG64 *p ) { LONG64 v; __asm__ volatile( "movq %1,%0" : "=r"(v) : "m"(*p) : "memory" ); return v; }
static inline void store_v( LONG64 *p, LONG64 v )
{ __asm__ volatile( "movq %1,%%xmm0; punpcklqdq %%xmm0,%%xmm0; movups %%xmm0,%0" : "=m"(*(LONG64 (*)[2])p) : "r"(v) : "xmm0", "memory" ); }
static inline LONG64 load_v( LONG64 *p )
{ LONG64 v; __asm__ volatile( "movups %1,%%xmm0; movq %%xmm0,%0" : "=r"(v) : "m"(*(LONG64 (*)[2])p) : "xmm0", "memory" ); return v; }

static DWORD WINAPI writer( void *arg )
{
    for (LONG64 i = 1; go; i++)
        for (int k = 0; k < 64; k++)
        {
            if (vectors) { store_v( data[(k * 17) & 63].v, i ); store_v( flag[k].v, i ); }
            else { store( data[(k * 17) & 63].v, i ); store( flag[k].v, i ); }
        }
    return 0;
}

static DWORD WINAPI reader( void *arg )
{
    LONG64 last = 0;
    while (go)
        for (int k = 0; k < 64; k++)
        {
            LONG64 f = vectors ? load_v( flag[k].v ) : load( flag[k].v );
            LONG64 d = vectors ? load_v( data[(k * 17) & 63].v ) : load( data[(k * 17) & 63].v );
            if (d < f) bad++;
            if (f != last) { seen++; last = f; }
        }
    return 0;
}

int main( int argc, char **argv )
{
    int seconds = argc > 1 ? atoi( argv[1] ) : 3, failed = 0;
    for (vectors = 0; vectors < 2; vectors++)
    {
        HANDLE t[2];
        ZeroMemory( data, sizeof data ); ZeroMemory( flag, sizeof flag );
        bad = seen = 0; go = 1;
        t[0] = CreateThread( 0, 0, writer, 0, 0, 0 );
        t[1] = CreateThread( 0, 0, reader, 0, 0, 0 );
        Sleep( seconds * 1000 );
        go = 0;
        WaitForMultipleObjects( 2, t, TRUE, 10000 );
        printf( "%s: %lld broken, %lld changes seen\n", vectors ? "vectors" : "integers", bad, seen );
        if (!vectors && bad) failed = 1;
    }
    return failed;
}
