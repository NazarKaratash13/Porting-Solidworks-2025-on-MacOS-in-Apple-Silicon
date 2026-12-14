// arm64 harness: runs every kernel natively (A: clang for apple-m4 from the same source) and through the AOT-lifted
// code of the Windows DLL (D: CNCState calls, the work the ARM64EC entry thunk does in the real runtime), checks the
// Windows x64 ABI contract on every D call, compares all results with the x86 oracle, and times A and D.
#include <stdlib.h>

#include "cases.h"
#include "cnc_state.h"
#include "entries.h"
#include "pe_map.h"

// native kernels (A)
void k_mat4_mul(const double*, const double*, double*);
void k_mat4_chain(const double*, int, double*);
void k_transform_points(const double*, const double*, double*, int);
void k_tri_normals(const double*, const int*, int, double*);
double k_dot(const double*, const double*, int);
int k_bbox_classify(const double*, int, const double*, int*);
int k_bsearch_count(const int*, int, const int*, int);
void k_isort(int*, int);
uint64_t k_int_mix(uint64_t, int);
int64_t k_divmod(const int64_t*, const int64_t*, int);
int32_t k_atomic_add(volatile int32_t*, int);
void k_spin_section(volatile int32_t*, int32_t*, int);
float k_sqdist_f(const float*, int, float, float, float);
void k_fp_edges(const double*, int, double*);

#define SENTINEL 0xC0DEC0DE0000BEEFull
static uint8_t* g_gstack;
static uint64_t g_rsp0;
static int g_check = 1, g_violations, g_deopts;
static CNCState g_st;
static int (*Dfn[NK])(CNCState*);

static void set_ah(int on) {
  uint64_t f;
  __asm__ volatile("mrs %0, fpcr" : "=r"(f));
  f = on ? (f | 2) : (f & ~2ull);
  __asm__ volatile("msr fpcr, %0" ::"r"(f));
}

typedef struct {
  char t;  // i: integer/pointer, d: double, f: float
  uint64_t v;
} Arg;

static CNCState* dcall(int k, int n, const Arg* args) {
  CNCState* st = &g_st;
  static const int saved[8] = {CNC_RBX, CNC_RBP, CNC_RDI, CNC_RSI, CNC_R12, CNC_R13, CNC_R14, CNC_R15};
  if (g_check) {
    memset(st, 0xEE, sizeof *st);
    for (int i = 0; i < 8; i++) st->gpr[saved[i]] = 0x5a5a5a5a00000000ull | (uint64_t)saved[i];
    for (int x = 6; x < 16; x++) memset(st->xmm[x], 0x40 + x, 16);
  }
  uint64_t rsp = g_rsp0;
  *(uint64_t*)rsp = SENTINEL;
  static const int ar[4] = {CNC_RCX, CNC_RDX, CNC_R8, CNC_R9};
  for (int i = 0; i < n; i++) {
    if (i >= 4) *(uint64_t*)(rsp + 40 + 8 * (i - 4)) = args[i].v;
    else if (args[i].t == 'i') st->gpr[ar[i]] = args[i].v;
    else memcpy(st->xmm[i], &args[i].v, args[i].t == 'd' ? 8 : 4);
  }
  st->gpr[CNC_RSP] = rsp;
  set_ah(1);
  int rc = Dfn[k](st);
  set_ah(0);
  if (rc != CNC_RETURNED) {
    g_deopts++;
    fprintf(stderr, "%s: deopt rc=%d at rip=%#llx\n", kNames[k], rc, (unsigned long long)st->rip);
    exit(3);
  }
  if (g_check) {
    int bad = st->rip != SENTINEL || st->gpr[CNC_RSP] != rsp + 8;
    for (int i = 0; i < 8; i++) bad |= st->gpr[saved[i]] != (0x5a5a5a5a00000000ull | (uint64_t)saved[i]);
    for (int x = 6; x < 16; x++)
      for (int b = 0; b < 16; b++) bad |= st->xmm[x][b] != 0x40 + x;
    if (bad) {
      g_violations++;
      fprintf(stderr, "%s: ABI contract violated (rip=%#llx rsp=%#llx)\n", kNames[k], (unsigned long long)st->rip,
              (unsigned long long)st->gpr[CNC_RSP]);
    }
  }
  return st;
}

#define P(x) {'i', (uint64_t)(uintptr_t)(x)}
#define I(x) {'i', (uint64_t)(int64_t)(x)}
static Arg Fa(float f) { Arg a = {'f', 0}; memcpy(&a.v, &f, 4); return a; }
static double retd(CNCState* s) { double d; memcpy(&d, s->xmm[0], 8); return d; }
static float retf(CNCState* s) { float f; memcpy(&f, s->xmm[0], 4); return f; }

static void D_mat4_mul(const double* a, const double* b, double* o) { Arg x[] = {P(a), P(b), P(o)}; dcall(0, 3, x); }
static void D_mat4_chain(const double* m, int n, double* acc) { Arg x[] = {P(m), I(n), P(acc)}; dcall(1, 3, x); }
static void D_transform_points(const double* m, const double* in, double* out, int n) {
  Arg x[] = {P(m), P(in), P(out), I(n)};
  dcall(2, 4, x);
}
static void D_tri_normals(const double* v, const int* idx, int n, double* nrm) {
  Arg x[] = {P(v), P(idx), I(n), P(nrm)};
  dcall(3, 4, x);
}
static double D_dot(const double* a, const double* b, int n) { Arg x[] = {P(a), P(b), I(n)}; return retd(dcall(4, 3, x)); }
static int D_bbox_classify(const double* p, int n, const double* box, int* code) {
  Arg x[] = {P(p), I(n), P(box), P(code)};
  return (int)dcall(5, 4, x)->gpr[CNC_RAX];
}
static int D_bsearch_count(const int* a, int n, const int* k, int nk) {
  Arg x[] = {P(a), I(n), P(k), I(nk)};
  return (int)dcall(6, 4, x)->gpr[CNC_RAX];
}
static void D_isort(int* a, int n) { Arg x[] = {P(a), I(n)}; dcall(7, 2, x); }
static uint64_t D_int_mix(uint64_t s, int n) { Arg x[] = {I(s), I(n)}; return dcall(8, 2, x)->gpr[CNC_RAX]; }
static int64_t D_divmod(const int64_t* a, const int64_t* b, int n) {
  Arg x[] = {P(a), P(b), I(n)};
  return (int64_t)dcall(9, 3, x)->gpr[CNC_RAX];
}
static int32_t D_atomic_add(volatile int32_t* p, int n) { Arg x[] = {P(p), I(n)}; return (int32_t)dcall(10, 2, x)->gpr[CNC_RAX]; }
static void D_spin_section(volatile int32_t* l, int32_t* c, int n) { Arg x[] = {P(l), P(c), I(n)}; dcall(11, 3, x); }
static float D_sqdist_f(const float* p, int n, float a, float b, float c) {
  Arg x[] = {P(p), I(n), Fa(a), Fa(b), Fa(c)};
  return retf(dcall(12, 5, x));
}
static void D_fp_edges(const double* in, int n, double* out) { Arg x[] = {P(in), I(n), P(out)}; dcall(13, 3, x); }

int main(int argc, char** argv) {
  if (argc < 3) {
    fprintf(stderr, "usage: harness_arm64 <kernels.dll> <oracle.txt> [--time]\n");
    return 2;
  }
  PEMapped m;
  if (pe_map(argv[1], 0, &m)) return 1;
  cnc_image_base = (uint64_t)(uintptr_t)m.base;
  g_gstack = (uint8_t*)malloc(1 << 20);
  g_rsp0 = (((uint64_t)(uintptr_t)(g_gstack + (1 << 20) - 4096)) & ~15ull) - 8;  // RSP = 8 mod 16 at entry
  for (int k = 0; k < NK; k++)
    for (int e = 0; cnc_entries[e].name; e++)
      if (!strcmp(cnc_entries[e].name, kNames[k])) Dfn[k] = cnc_entries[e].fn;
  for (int k = 0; k < NK; k++)
    if (!Dfn[k]) {
      fprintf(stderr, "%s was not lifted\n", kNames[k]);
      return 1;
    }
  Backend A = {"A native", k_mat4_mul, k_mat4_chain, k_transform_points, k_tri_normals, k_dot, k_bbox_classify,
               k_bsearch_count, k_isort, k_int_mix, k_divmod, k_atomic_add, k_spin_section, k_sqdist_f, k_fp_edges};
  Backend D = {"D lifted", D_mat4_mul, D_mat4_chain, D_transform_points, D_tri_normals, D_dot, D_bbox_classify,
               D_bsearch_count, D_isort, D_int_mix, D_divmod, D_atomic_add, D_spin_section, D_sqdist_f, D_fp_edges};
  Results ref, ra, rd;
  if (read_results(argv[2], &ref)) {
    fprintf(stderr, "cannot read oracle %s\n", argv[2]);
    return 1;
  }
  int timing = argc > 3;
  run_all(&A, &ra, 0);
  run_all(&D, &rd, 0);  // checked run
  int fails = 0;
  printf("%-20s %-8s %-8s\n", "kernel", "D==x86", "A==x86");
  for (int k = 0; k < NK; k++) {
    int okd = rd.hash[k] == ref.hash[k], oka = ra.hash[k] == ref.hash[k];
    fails += !okd;
    printf("%-20s %-8s %-8s\n", kNames[k], okd ? "yes" : "NO", oka ? "yes" : "no");
  }
  int fpd = 0, fpa = 0;
  for (int i = 0; i < FP_N * 8; i++) {
    fpd += rd.fp_edges[i] != ref.fp_edges[i];
    fpa += ra.fp_edges[i] != ref.fp_edges[i];
    if (rd.fp_edges[i] != ref.fp_edges[i])
      printf("  fp_edges[%d] (in %d, op %d): D=%016llx x86=%016llx\n", i, i / 8, i % 8,
             (unsigned long long)rd.fp_edges[i], (unsigned long long)ref.fp_edges[i]);
  }
  printf("fp_edges values differing from x86: D %d, A %d (of %d)\n", fpd, fpa, FP_N * 8);
  printf("ABI contract violations: %d, deopts: %d\n", g_violations, g_deopts);
  if (timing) {
    g_check = 0;
    Results ta, td;
    run_all(&A, &ta, 1);
    run_all(&D, &td, 1);
    printf("\n%-20s %12s %12s %12s %8s %8s\n", "kernel (ns/call)", "A native", "D lifted", "x86/Rosetta", "D/A",
           "Ros/D");
    for (int k = 0; k < NK - 1; k++)
      printf("%-20s %12.1f %12.1f %12.1f %8.2f %8.2f\n", kNames[k], ta.ns[k], td.ns[k], ref.ns[k],
             td.ns[k] / ta.ns[k], ref.ns[k] / td.ns[k]);
  }
  return fails || g_violations ? 1 : 0;
}
