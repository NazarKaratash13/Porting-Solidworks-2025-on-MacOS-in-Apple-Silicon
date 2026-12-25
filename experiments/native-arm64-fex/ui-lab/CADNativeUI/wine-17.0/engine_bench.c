/* What x86 memory ordering costs under FEX: integer loads and stores, sorting, a list walk and
 * doubles. The order itself is checked by memory_order_test.c. Prints the best of several runs in ms. x64 console program. */
/* x86_64-w64-mingw32-gcc -O2 -fno-tree-vectorize -o engine_bench.exe engine_bench.c */
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static double now( void ) { LARGE_INTEGER c, f; QueryPerformanceCounter( &c ); QueryPerformanceFrequency( &f ); return c.QuadPart * 1000.0 / f.QuadPart; }
#define N (1 << 20)
static unsigned a[N], b[N]; static double d[N], e[N];
struct node { struct node *next; unsigned v; char pad[48]; }; static struct node *list;
static volatile unsigned sink;
static unsigned rnd( unsigned *s ) { *s ^= *s << 13; *s ^= *s >> 17; *s ^= *s << 5; return *s; }
static void __attribute__((noinline)) copy_sum( void ) { unsigned s = 0; for (int r = 0; r < 20; r++) for (int i = 0; i < N; i++) { unsigned x = a[i]; __asm__ volatile("" : "+r"(x)); b[i] = x + s; s ^= x; } sink = s; }
static void __attribute__((noinline)) sort( void ) { memcpy( b, a, sizeof b ); for (int gap = N / 2; gap; gap /= 2) for (int i = gap; i < N; i++) { unsigned t = b[i]; int j = i; for (; j >= gap && b[j - gap] > t; j -= gap) b[j] = b[j - gap]; b[j] = t; } sink = b[7]; }
static void __attribute__((noinline)) walk( void ) { unsigned s = 0; for (int r = 0; r < 40; r++) for (struct node *n = list; n; n = n->next) { s += n->v; n->v = s; } sink = s; }
static void __attribute__((noinline)) fp( void ) { for (int r = 0; r < 10; r++) for (int i = 1; i < N - 1; i++) e[i] = 0.25 * (d[i - 1] + 2 * d[i] + d[i + 1]) + e[i] * 0.5; sink = (unsigned)e[5]; }
static double best( void (*f)( void ) ) { double m = 1e9; for (int i = 0; i < 7; i++) { double t = now(); f(); t = now() - t; if (t < m) m = t; } return m; }
int main( void )
{
    unsigned s = 12345;
    struct node *n = malloc( sizeof *n * 32768 ); int *o = malloc( 32768 * sizeof *o );
    for (int i = 0; i < N; i++) { a[i] = rnd( &s ); d[i] = a[i] / 1e6; }
    for (int i = 0; i < 32768; i++) o[i] = i;
    for (int i = 32767; i > 0; i--) { int j = rnd( &s ) % (i + 1), x = o[i]; o[i] = o[j]; o[j] = x; }
    for (int i = 0; i < 32768; i++) { n[o[i]].next = i < 32767 ? &n[o[i + 1]] : NULL; n[o[i]].v = i; } list = &n[o[0]];
    printf( "copy %.1f sort %.1f list %.1f double %.1f", best( copy_sum ), best( sort ), best( walk ), best( fp ) );
    printf( "\n" ); return 0;
}
