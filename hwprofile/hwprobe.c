// CAD Native Compiler — Hardware Intelligence Layer.
//
// Collects facts about the host (sysctl, toolchain), runs native microbenchmarks on a performance and an
// efficiency core, and writes hardware-profile.json. Nothing here reads system registers that user space cannot
// read: CPU frequency is estimated from a dependent integer-add chain (one cycle per add on every Apple core so
// far; the profile records the estimate, not a claimed nominal clock), and all other costs are measured relative
// to it with mach_absolute_time.
//
// Build: see hwprofile/Makefile. Run: build/hwprobe --out hardware-profile.json [--quick]

#include <dispatch/dispatch.h>
#include <errno.h>
#include <mach/mach_time.h>
#include <pthread.h>
#include <pthread/qos.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/sysctl.h>
#include <sys/utsname.h>
#include <unistd.h>

#define NOINLINE __attribute__((noinline))

static int g_quick = 0;

// ---------------------------------------------------------------- JSON writer
typedef struct {
  FILE* f;
  int depth;
  int first[32];
} json_t;

static void jindent(json_t* j) {
  for (int i = 0; i < j->depth; i++) fputs("  ", j->f);
}
static void jsep(json_t* j) {
  if (!j->first[j->depth]) fputs(",\n", j->f);
  else fputs("\n", j->f);
  j->first[j->depth] = 0;
  jindent(j);
}
static void jkey(json_t* j, const char* k) {
  jsep(j);
  fprintf(j->f, "\"%s\": ", k);
}
static void jstr_raw(json_t* j, const char* s) {
  fputc('"', j->f);
  for (; s && *s; s++) {
    unsigned char c = (unsigned char)*s;
    if (c == '"' || c == '\\') fprintf(j->f, "\\%c", c);
    else if (c == '\n') fputs("\\n", j->f);
    else if (c < 0x20) fprintf(j->f, "\\u%04x", c);
    else fputc(c, j->f);
  }
  fputc('"', j->f);
}
static void jopen(json_t* j, const char* k, char br) {
  if (k) jkey(j, k);
  else if (j->depth >= 0 && !(j->depth == 0 && j->first[0] == 2)) jsep(j);
  fputc(br, j->f);
  j->depth++;
  j->first[j->depth] = 1;
}
static void jclose(json_t* j, char br) {
  j->depth--;
  fputc('\n', j->f);
  jindent(j);
  fputc(br, j->f);
}
static void jkstr(json_t* j, const char* k, const char* v) { jkey(j, k); jstr_raw(j, v); }
static void jkint(json_t* j, const char* k, long long v) { jkey(j, k); fprintf(j->f, "%lld", v); }
static void jkdbl(json_t* j, const char* k, double v) {
  jkey(j, k);
  if (v != v || v > 1e300 || v < -1e300) fputs("null", j->f);
  else fprintf(j->f, "%.4g", v);
}
static void jkbool(json_t* j, const char* k, int v) { jkey(j, k); fputs(v ? "true" : "false", j->f); }
static void jastr(json_t* j, const char* v) { jsep(j); jstr_raw(j, v); }

// ---------------------------------------------------------------- sysctl helpers
static long long sysctl_ll(const char* name, int* ok) {
  long long v = 0;
  size_t sz = sizeof(v);
  int r = sysctlbyname(name, &v, &sz, NULL, 0);
  if (ok) *ok = (r == 0);
  if (r != 0) return -1;
  if (sz == 4) return (long long)(int32_t)v;
  return v;
}
static int sysctl_str(const char* name, char* buf, size_t len) {
  size_t sz = len;
  if (sysctlbyname(name, buf, &sz, NULL, 0) != 0) return 0;
  buf[len - 1] = 0;
  return 1;
}

static void run_cmd(const char* cmd, char* out, size_t len) {
  out[0] = 0;
  FILE* p = popen(cmd, "r");
  if (!p) return;
  size_t n = fread(out, 1, len - 1, p);
  out[n] = 0;
  pclose(p);
  while (n && (out[n - 1] == '\n' || out[n - 1] == ' ')) out[--n] = 0;
}

// ---------------------------------------------------------------- timing
static double g_tick_ns;
static inline uint64_t now(void) { return mach_absolute_time(); }
static double ns_since(uint64_t t0) { return (double)(now() - t0) * g_tick_ns; }

static void k_add_lat(uint64_t n, void* c);
// ns per cycle at the current clock, from a dependent add chain (1 cycle per add). Re-measured next to every
// benchmark because the core's clock ramps and moves (DVFS).
static double cycle_ns_now(void);
// Each benchmark runs a kernel `reps` times over `iters` operations and keeps the best time per operation.
typedef void (*kernel_fn)(uint64_t iters, void* ctx);
static double best_ns_per_op(kernel_fn fn, uint64_t iters, void* ctx, int reps) {
  double best = 1e30;
  fn(iters / 16 + 1, ctx);  // warm up caches, predictors and the clock
  for (int r = 0; r < reps; r++) {
    uint64_t t0 = now();
    fn(iters, ctx);
    double ns = ns_since(t0) / (double)iters;
    if (ns < best) best = ns;
  }
  return best;
}

static double cycle_ns_now(void) {
  double best = 1e30;
  for (int r = 0; r < 3; r++) {
    uint64_t t0 = now();
    k_add_lat(2000000, NULL);
    double ns = ns_since(t0) / 2000000.0;
    if (ns < best) best = ns;
  }
  return best;
}
// cycles per op of `fn`, with the clock calibrated just before and just after; the slower calibration is kept
// so that a clock change in between inflates the cycle count rather than hiding cost.
static double cycles_per_op(kernel_fn fn, uint64_t iters, void* ctx, int reps, double* ns_out) {
  double c0 = cycle_ns_now();
  double ns = best_ns_per_op(fn, iters, ctx, reps);
  double c1 = cycle_ns_now();
  if (ns_out) *ns_out = ns;
  double cyc = c0 < c1 ? c0 : c1;  // faster clock => more cycles for the same ns: conservative for costs
  return ns / cyc;
}

// ---------------------------------------------------------------- kernels (inline asm, 8 ops per loop trip)
#define REP8(x) x x x x x x x x

NOINLINE static void k_add_lat(uint64_t n, void* c) {
  uint64_t a = 1;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("add %0, %0, #1\n") : "+r"(a));
  __asm__ volatile("" ::"r"(a));
}
NOINLINE static void k_mul_lat(uint64_t n, void* c) {
  uint64_t a = 3, b = 1;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("mul %0, %0, %1\n") : "+r"(a) : "r"(b));
  __asm__ volatile("" ::"r"(a));
}
NOINLINE static void k_udiv_lat(uint64_t n, void* c) {
  uint64_t a = 0x7fffffffffffull, b = 1;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("udiv %0, %0, %1\n") : "+r"(a) : "r"(b));
  __asm__ volatile("" ::"r"(a));
}
NOINLINE static void k_add_tput(uint64_t n, void* c) {
  uint64_t a = 1, b = 2, d = 3, e = 4, f = 5, g = 6, h = 7, k = 8;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile("add %0,%0,#1\n add %1,%1,#1\n add %2,%2,#1\n add %3,%3,#1\n"
                     "add %4,%4,#1\n add %5,%5,#1\n add %6,%6,#1\n add %7,%7,#1\n"
                     : "+r"(a), "+r"(b), "+r"(d), "+r"(e), "+r"(f), "+r"(g), "+r"(h), "+r"(k));
  __asm__ volatile("" ::"r"(a + b + d + e + f + g + h + k));
}
NOINLINE static void k_fadd_lat(uint64_t n, void* c) {
  double a = 1.0, b = 1e-30;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("fadd %d0, %d0, %d1\n") : "+w"(a) : "w"(b));
  __asm__ volatile("" ::"w"(a));
}
NOINLINE static void k_fmul_lat(uint64_t n, void* c) {
  double a = 1.0, b = 1.0;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("fmul %d0, %d0, %d1\n") : "+w"(a) : "w"(b));
  __asm__ volatile("" ::"w"(a));
}
NOINLINE static void k_fmadd_lat(uint64_t n, void* c) {
  double a = 1.0, b = 1.0, d = 1e-30;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("fmadd %d0, %d0, %d1, %d2\n") : "+w"(a) : "w"(b), "w"(d));
  __asm__ volatile("" ::"w"(a));
}
NOINLINE static void k_fdiv_lat(uint64_t n, void* c) {
  double a = 1.0, b = 1.0;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("fdiv %d0, %d0, %d1\n") : "+w"(a) : "w"(b));
  __asm__ volatile("" ::"w"(a));
}
NOINLINE static void k_fsqrt_lat(uint64_t n, void* c) {
  double a = 1.0;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("fsqrt %d0, %d0\n") : "+w"(a));
  __asm__ volatile("" ::"w"(a));
}
// 16 independent vector FMA chains: throughput of 2-lane double FMA (enough chains to cover latency x pipes).
NOINLINE static void k_vfma_tput(uint64_t n, void* c) {
  __asm__ volatile(
      "movi v16.2d, #0\n movi v17.2d, #0\n movi v18.2d, #0\n movi v19.2d, #0\n"
      "movi v20.2d, #0\n movi v21.2d, #0\n movi v22.2d, #0\n movi v23.2d, #0\n"
      "movi v24.2d, #0\n movi v25.2d, #0\n movi v26.2d, #0\n movi v27.2d, #0\n"
      "movi v28.2d, #0\n movi v29.2d, #0\n movi v30.2d, #0\n movi v31.2d, #0\n"
      "fmov v0.2d, #1.0\n" ::: "v0", "v16", "v17", "v18", "v19", "v20", "v21", "v22", "v23", "v24", "v25", "v26",
      "v27", "v28", "v29", "v30", "v31");
  for (uint64_t i = 0; i < n; i += 16)
    __asm__ volatile(
        "fmla v16.2d, v0.2d, v0.2d\n fmla v17.2d, v0.2d, v0.2d\n fmla v18.2d, v0.2d, v0.2d\n fmla v19.2d, v0.2d, v0.2d\n"
        "fmla v20.2d, v0.2d, v0.2d\n fmla v21.2d, v0.2d, v0.2d\n fmla v22.2d, v0.2d, v0.2d\n fmla v23.2d, v0.2d, v0.2d\n"
        "fmla v24.2d, v0.2d, v0.2d\n fmla v25.2d, v0.2d, v0.2d\n fmla v26.2d, v0.2d, v0.2d\n fmla v27.2d, v0.2d, v0.2d\n"
        "fmla v28.2d, v0.2d, v0.2d\n fmla v29.2d, v0.2d, v0.2d\n fmla v30.2d, v0.2d, v0.2d\n fmla v31.2d, v0.2d, v0.2d\n" ::
            : "v16", "v17", "v18", "v19", "v20", "v21", "v22", "v23", "v24", "v25", "v26", "v27", "v28", "v29",
              "v30", "v31");
}

// FP64 throughput: 16 independent scalar FMADD chains; 8 independent divides / square roots.
NOINLINE static void k_fp64_fma_tput(uint64_t n, void* c) {
  __asm__ volatile(
      "movi d16, #0\n movi d17, #0\n movi d18, #0\n movi d19, #0\n movi d20, #0\n movi d21, #0\n movi d22, #0\n"
      "movi d23, #0\n movi d24, #0\n movi d25, #0\n movi d26, #0\n movi d27, #0\n movi d28, #0\n movi d29, #0\n"
      "movi d30, #0\n movi d31, #0\n fmov d0, #1.0\n" ::: "v0", "v16", "v17", "v18", "v19", "v20", "v21", "v22",
      "v23", "v24", "v25", "v26", "v27", "v28", "v29", "v30", "v31");
  for (uint64_t i = 0; i < n; i += 16)
    __asm__ volatile(
        "fmadd d16, d0, d0, d16\n fmadd d17, d0, d0, d17\n fmadd d18, d0, d0, d18\n fmadd d19, d0, d0, d19\n"
        "fmadd d20, d0, d0, d20\n fmadd d21, d0, d0, d21\n fmadd d22, d0, d0, d22\n fmadd d23, d0, d0, d23\n"
        "fmadd d24, d0, d0, d24\n fmadd d25, d0, d0, d25\n fmadd d26, d0, d0, d26\n fmadd d27, d0, d0, d27\n"
        "fmadd d28, d0, d0, d28\n fmadd d29, d0, d0, d29\n fmadd d30, d0, d0, d30\n fmadd d31, d0, d0, d31\n" ::
            : "v16", "v17", "v18", "v19", "v20", "v21", "v22", "v23", "v24", "v25", "v26", "v27", "v28", "v29",
              "v30", "v31");
}
NOINLINE static void k_fp64_div_tput(uint64_t n, void* c) {
  __asm__ volatile("fmov d0, #1.0\n fmov d1, #3.0\n" ::: "v0", "v1");
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile("fdiv d16, d0, d1\n fdiv d17, d0, d1\n fdiv d18, d0, d1\n fdiv d19, d0, d1\n"
                     "fdiv d20, d0, d1\n fdiv d21, d0, d1\n fdiv d22, d0, d1\n fdiv d23, d0, d1\n" ::
                         : "v16", "v17", "v18", "v19", "v20", "v21", "v22", "v23");
}
NOINLINE static void k_fp64_sqrt_tput(uint64_t n, void* c) {
  __asm__ volatile("fmov d0, #3.0\n" ::: "v0");
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile("fsqrt d16, d0\n fsqrt d17, d0\n fsqrt d18, d0\n fsqrt d19, d0\n"
                     "fsqrt d20, d0\n fsqrt d21, d0\n fsqrt d22, d0\n fsqrt d23, d0\n" ::
                         : "v16", "v17", "v18", "v19", "v20", "v21", "v22", "v23");
}
NOINLINE static void k_vfdiv_2d_tput(uint64_t n, void* c) {
  __asm__ volatile("fmov v0.2d, #1.0\n fmov v1.2d, #3.0\n" ::: "v0", "v1");
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile("fdiv v16.2d, v0.2d, v1.2d\n fdiv v17.2d, v0.2d, v1.2d\n fdiv v18.2d, v0.2d, v1.2d\n"
                     "fdiv v19.2d, v0.2d, v1.2d\n fdiv v20.2d, v0.2d, v1.2d\n fdiv v21.2d, v0.2d, v1.2d\n"
                     "fdiv v22.2d, v0.2d, v1.2d\n fdiv v23.2d, v0.2d, v1.2d\n" ::
                         : "v16", "v17", "v18", "v19", "v20", "v21", "v22", "v23");
}

// Memory ordering: a store to one line followed by a load of another, the pattern TSO emulation pays for.
typedef struct {
  uint64_t* a;
  uint64_t* b;
} two_ptr;
NOINLINE static void k_st_ld_plain(uint64_t n, void* c) {
  two_ptr* p = c;
  uint64_t v = 0;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("str %0, [%1]\n ldr %0, [%2]\n") : "+r"(v) : "r"(p->a), "r"(p->b) : "memory");
}
NOINLINE static void k_st_ld_rcpc(uint64_t n, void* c) {  // FEX TSO mapping: stlr + ldapr
  two_ptr* p = c;
  uint64_t v = 0;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("stlr %0, [%1]\n ldapr %0, [%2]\n") : "+r"(v) : "r"(p->a), "r"(p->b) : "memory");
}
NOINLINE static void k_st_ld_rcsc(uint64_t n, void* c) {  // stlr + ldar (sequentially consistent acquire)
  two_ptr* p = c;
  uint64_t v = 0;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("stlr %0, [%1]\n ldar %0, [%2]\n") : "+r"(v) : "r"(p->a), "r"(p->b) : "memory");
}
NOINLINE static void k_st_ld_dmb(uint64_t n, void* c) {  // half-barrier mapping: dmb ish; str / ldr; dmb ishld
  two_ptr* p = c;
  uint64_t v = 0;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("dmb ish\n str %0, [%1]\n ldr %0, [%2]\n dmb ishld\n")
                     : "+r"(v)
                     : "r"(p->a), "r"(p->b)
                     : "memory");
}
// Independent loads from L1: plain vs acquire (throughput, the common case inside hot loops).
NOINLINE static void k_ld_plain_tput(uint64_t n, void* c) {
  two_ptr* p = c;
  uint64_t v0, v1, v2, v3;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile("ldr %0,[%4]\n ldr %1,[%4,#8]\n ldr %2,[%4,#16]\n ldr %3,[%4,#24]\n"
                     "ldr %0,[%4,#32]\n ldr %1,[%4,#40]\n ldr %2,[%4,#48]\n ldr %3,[%4,#56]\n"
                     : "=&r"(v0), "=&r"(v1), "=&r"(v2), "=&r"(v3)
                     : "r"(p->a)
                     : "memory");
}
NOINLINE static void k_ld_ldapr_tput(uint64_t n, void* c) {
  two_ptr* p = c;
  uint64_t v0, v1, v2, v3;
  uint64_t* a = p->a;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile("ldapr %0,[%4]\n ldapr %1,[%5]\n ldapr %2,[%6]\n ldapr %3,[%7]\n"
                     "ldapr %0,[%8]\n ldapr %1,[%9]\n ldapr %2,[%10]\n ldapr %3,[%11]\n"
                     : "=&r"(v0), "=&r"(v1), "=&r"(v2), "=&r"(v3)
                     : "r"(a), "r"(a + 1), "r"(a + 2), "r"(a + 3), "r"(a + 4), "r"(a + 5), "r"(a + 6), "r"(a + 7)
                     : "memory");
}
NOINLINE static void k_st_plain_tput(uint64_t n, void* c) {
  two_ptr* p = c;
  uint64_t v = 1;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile("str %0,[%1]\n str %0,[%1,#8]\n str %0,[%1,#16]\n str %0,[%1,#24]\n"
                     "str %0,[%1,#32]\n str %0,[%1,#40]\n str %0,[%1,#48]\n str %0,[%1,#56]\n" ::"r"(v),
                     "r"(p->a)
                     : "memory");
}
NOINLINE static void k_st_stlr_tput(uint64_t n, void* c) {
  two_ptr* p = c;
  uint64_t v = 1;
  uint64_t* a = p->a;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile("stlr %0,[%1]\n stlr %0,[%2]\n stlr %0,[%3]\n stlr %0,[%4]\n"
                     "stlr %0,[%5]\n stlr %0,[%6]\n stlr %0,[%7]\n stlr %0,[%8]\n" ::"r"(v),
                     "r"(a), "r"(a + 1), "r"(a + 2), "r"(a + 3), "r"(a + 4), "r"(a + 5), "r"(a + 6), "r"(a + 7)
                     : "memory");
}
NOINLINE static void k_dmb_ish(uint64_t n, void* c) {
  for (uint64_t i = 0; i < n; i += 8) __asm__ volatile(REP8("dmb ish\n") ::: "memory");
}
NOINLINE static void k_ldadd_lat(uint64_t n, void* c) {  // LSE atomic add, uncontended, dependent through memory
  two_ptr* p = c;
  uint64_t v = 1, o;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("ldaddal %1, %0, [%2]\n") : "=&r"(o) : "r"(v), "r"(p->a) : "memory");
}
NOINLINE static void k_cas_lat(uint64_t n, void* c) {
  two_ptr* p = c;
  uint64_t expect = 0, desired = 0;
  *p->a = 0;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("casal %0, %1, [%2]\n") : "+r"(expect) : "r"(desired), "r"(p->a) : "memory");
}

// Pointer chase over a random cyclic permutation: load-to-use latency at a given working-set size.
typedef struct {
  void** start;
  void* base;
} chase_ctx;
NOINLINE static void k_chase(uint64_t n, void* c) {
  void** p = ((chase_ctx*)c)->start;
  for (uint64_t i = 0; i < n; i += 8) {
    p = (void**)*p; p = (void**)*p; p = (void**)*p; p = (void**)*p;
    p = (void**)*p; p = (void**)*p; p = (void**)*p; p = (void**)*p;
  }
  __asm__ volatile("" ::"r"(p));
}
static void** build_chase(size_t bytes, size_t stride, void** base_out) {
  size_t n = bytes / stride;
  char* buf = NULL;
  if (posix_memalign((void**)&buf, 16384, bytes)) return NULL;
  size_t* order = malloc(n * sizeof(size_t));
  for (size_t i = 0; i < n; i++) order[i] = i;
  uint64_t s = 0x9e3779b97f4a7c15ull;
  for (size_t i = n - 1; i > 0; i--) {
    s ^= s << 13; s ^= s >> 7; s ^= s << 17;
    size_t j = s % (i + 1);
    size_t t = order[i]; order[i] = order[j]; order[j] = t;
  }
  for (size_t i = 0; i < n; i++) *(void**)(buf + order[i] * stride) = buf + order[(i + 1) % n] * stride;
  void** start = (void**)(buf + order[0] * stride);
  free(order);
  *base_out = buf;
  return start;
}

// Branches: data-dependent branch on a random bit pattern vs an all-taken pattern.
typedef struct {
  const uint8_t* bits;
  size_t n;
} br_ctx;
NOINLINE static void k_branch(uint64_t n, void* c) {
  br_ctx* b = c;
  uint64_t acc = 0, mask = b->n - 1;
  for (uint64_t i = 0; i < n; i++) {
    // a real conditional branch on the loaded byte (the compiler would turn C into csel)
    __asm__ volatile("ldrb w9, [%1, %2]\n"
                     "cbz w9, 1f\n"
                     "add %0, %0, %3\n"
                     "b 2f\n"
                     "1: eor %0, %0, %3\n"
                     "2:\n"
                     : "+r"(acc)
                     : "r"(b->bits), "r"(i & mask), "r"(i)
                     : "x9", "memory");
  }
}

// Unaligned 8-byte loads: inside a cache line vs crossing a 64-byte line.
typedef struct {
  char* p;
  size_t off;
} ua_ctx;
NOINLINE static void k_unaligned(uint64_t n, void* c) {
  ua_ctx* u = c;
  char* p = u->p + u->off;
  uint64_t v = 0;
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(REP8("ldr %0, [%1]\n add %0, %0, #0\n") : "+r"(v) : "r"(p) : "memory");
}

// Memory bandwidth: copy of a buffer much larger than the caches.
typedef struct {
  char* dst;
  char* src;
  size_t bytes;
} bw_ctx;
NOINLINE static void k_memcpy(uint64_t n, void* c) {
  bw_ctx* b = c;
  for (uint64_t i = 0; i < n; i++) {
    memcpy(b->dst, b->src, b->bytes);
    __asm__ volatile("" ::"r"(b->dst) : "memory");
  }
}

// SME: cost of entering and leaving streaming mode, and fp32 outer-product throughput.
#define SMSTOP_CLOBBERS "v0","v1","v2","v3","v4","v5","v6","v7","v8","v9","v10","v11","v12","v13","v14","v15","v16","v17","v18","v19","v20","v21","v22","v23","v24","v25","v26","v27","v28","v29","v30","v31"
#if defined(__ARM_FEATURE_SME) || 1
NOINLINE static void k_sme_switch(uint64_t n, void* c) {
  // smstop zeroes every Z/V register: declare them all clobbered so the compiler saves d8-d15 around this.
  for (uint64_t i = 0; i < n; i++) __asm__ volatile(".arch_extension sme\n smstart\n smstop\n" ::: "memory", SMSTOP_CLOBBERS);
}
// 4 independent FMOPA (fp32, ZA0..ZA3) per trip. Each FMOPA does SVL_s * SVL_s multiply-adds.
NOINLINE static void k_sme_fmopa(uint64_t n, void* c) {
  __asm__ volatile(".arch_extension sme\n smstart\n ptrue p0.s\n fmov z0.s, #1.0\n fmov z1.s, #1.0\n zero {za}\n" :::
                       "memory");
  for (uint64_t i = 0; i < n; i += 4)
    __asm__ volatile(".arch_extension sme\n"
                     "fmopa za0.s, p0/m, p0/m, z0.s, z1.s\n fmopa za1.s, p0/m, p0/m, z0.s, z1.s\n"
                     "fmopa za2.s, p0/m, p0/m, z0.s, z1.s\n fmopa za3.s, p0/m, p0/m, z0.s, z1.s\n" ::
                         : "memory");
  __asm__ volatile(".arch_extension sme\n smstop\n" ::: "memory", SMSTOP_CLOBBERS);
}
#endif

// fp64 outer products: 8 independent tiles ZA0.D..ZA7.D, each FMOPA = (SVL/8)^2 fp64 MACs.
NOINLINE static void k_sme_fmopa64(uint64_t n, void* c) {
  __asm__ volatile(".arch_extension sme\n .arch_extension sme-f64f64\n smstart\n ptrue p0.d\n fmov z0.d, #1.0\n"
                   " fmov z1.d, #1.0\n zero {za}\n" ::: "memory");
  for (uint64_t i = 0; i < n; i += 8)
    __asm__ volatile(".arch_extension sme\n .arch_extension sme-f64f64\n"
                     "fmopa za0.d, p0/m, p0/m, z0.d, z1.d\n fmopa za1.d, p0/m, p0/m, z0.d, z1.d\n"
                     "fmopa za2.d, p0/m, p0/m, z0.d, z1.d\n fmopa za3.d, p0/m, p0/m, z0.d, z1.d\n"
                     "fmopa za4.d, p0/m, p0/m, z0.d, z1.d\n fmopa za5.d, p0/m, p0/m, z0.d, z1.d\n"
                     "fmopa za6.d, p0/m, p0/m, z0.d, z1.d\n fmopa za7.d, p0/m, p0/m, z0.d, z1.d\n" ::
                         : "memory");
  __asm__ volatile(".arch_extension sme\n smstop\n" ::: "memory", SMSTOP_CLOBBERS);
}

// ---------------------------------------------------------------- multi-thread scaling
// Runs `kernel` on n threads at once (default QoS: the scheduler fills P cores first, then E cores) and returns the
// aggregate rate in operations per ns, timed from a common start to the last finish.
typedef struct {
  kernel_fn fn;
  uint64_t iters;
  atomic_int* go;
  atomic_int* ready;
  uint64_t t_end;
} scale_arg;
static void* scale_thread(void* a) {
  scale_arg* s = a;
  pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
  s->fn(s->iters / 8, NULL);  // ramp
  atomic_fetch_add(s->ready, 1);
  while (!atomic_load(s->go)) {
  }
  s->fn(s->iters, NULL);
  s->t_end = now();
  return NULL;
}
static double scaled_rate(kernel_fn fn, uint64_t iters, int nthreads) {
  pthread_t th[16];
  scale_arg args[16];
  atomic_int go = 0, ready = 0;
  for (int i = 0; i < nthreads; i++) {
    args[i] = (scale_arg){fn, iters, &go, &ready, 0};
    pthread_create(&th[i], NULL, scale_thread, &args[i]);
  }
  while (atomic_load(&ready) < nthreads) {
  }
  uint64_t t0 = now();
  atomic_store(&go, 1);
  uint64_t last = 0;
  for (int i = 0; i < nthreads; i++) {
    pthread_join(th[i], NULL);
    if (args[i].t_end > last) last = args[i].t_end;
  }
  return (double)iters * nthreads / ((double)(last - t0) * g_tick_ns);
}

// ---------------------------------------------------------------- per-core run
typedef struct {
  const char* name;
  qos_class_t qos;
  // results
  double add_ns, freq_ghz;
  int clamped;
  double r[64];
} core_run;

enum {
  R_ADD_LAT, R_ADD_TPUT, R_MUL_LAT, R_UDIV_LAT, R_FADD_LAT, R_FMUL_LAT, R_FMADD_LAT, R_FDIV_LAT, R_FSQRT_LAT,
  R_VFMA_TPUT, R_STLD_PLAIN, R_STLD_RCPC, R_STLD_RCSC, R_STLD_DMB, R_LD_PLAIN, R_LD_LDAPR, R_ST_PLAIN, R_ST_STLR,
  R_DMB, R_LDADD, R_CAS, R_BR_PRED, R_BR_RAND, R_UA_IN, R_UA_CROSS, R_UA_PAGE, R_MEMCPY_GBS, R_SME_SWITCH, R_SME_FMOPA,
  R_VFMA_NS, R_FP64_FMA_TPUT, R_FP64_DIV_TPUT, R_FP64_SQRT_TPUT, R_VFDIV2D_TPUT, R_SME_FMOPA64, R_CHASE0
};
static const size_t chase_sizes[] = {16 << 10, 96 << 10, 1 << 20, 6 << 20, 24 << 20, 128 << 20};
#define NCHASE (sizeof(chase_sizes) / sizeof(chase_sizes[0]))

static int g_has_sme;

static void* core_worker(void* arg) {
  core_run* cr = arg;
  pthread_set_qos_class_self_np(cr->qos, 0);
  // Let the clock ramp before anything is measured (it takes ~100-200 ms from idle).
  for (int i = 0; i < 4; i++) k_add_lat(100000000, NULL);
  int reps = g_quick ? 3 : 7;
  uint64_t N = g_quick ? 4000000 : 20000000;

  uint64_t* lines = NULL;
  posix_memalign((void**)&lines, 128, 4096);
  memset(lines, 0, 4096);
  two_ptr tp = {lines, lines + 64};

  cr->r[R_ADD_LAT] = cycles_per_op(k_add_lat, N * 4, NULL, reps, NULL);  // ~1 by construction
  cr->r[R_ADD_TPUT] = cycles_per_op(k_add_tput, N * 4, NULL, reps, NULL);
  cr->r[R_MUL_LAT] = cycles_per_op(k_mul_lat, N, NULL, reps, NULL);
  cr->r[R_UDIV_LAT] = cycles_per_op(k_udiv_lat, N / 4, NULL, reps, NULL);
  cr->r[R_FADD_LAT] = cycles_per_op(k_fadd_lat, N, NULL, reps, NULL);
  cr->r[R_FMUL_LAT] = cycles_per_op(k_fmul_lat, N, NULL, reps, NULL);
  cr->r[R_FMADD_LAT] = cycles_per_op(k_fmadd_lat, N, NULL, reps, NULL);
  cr->r[R_FDIV_LAT] = cycles_per_op(k_fdiv_lat, N / 4, NULL, reps, NULL);
  cr->r[R_FSQRT_LAT] = cycles_per_op(k_fsqrt_lat, N / 4, NULL, reps, NULL);
  cr->r[R_VFMA_TPUT] = cycles_per_op(k_vfma_tput, N * 2, NULL, reps, NULL);
  cr->r[R_STLD_PLAIN] = cycles_per_op(k_st_ld_plain, N, &tp, reps, NULL);
  cr->r[R_STLD_RCPC] = cycles_per_op(k_st_ld_rcpc, N, &tp, reps, NULL);
  cr->r[R_STLD_RCSC] = cycles_per_op(k_st_ld_rcsc, N / 2, &tp, reps, NULL);
  cr->r[R_STLD_DMB] = cycles_per_op(k_st_ld_dmb, N / 2, &tp, reps, NULL);
  cr->r[R_LD_PLAIN] = cycles_per_op(k_ld_plain_tput, N * 2, &tp, reps, NULL);
  cr->r[R_LD_LDAPR] = cycles_per_op(k_ld_ldapr_tput, N * 2, &tp, reps, NULL);
  cr->r[R_ST_PLAIN] = cycles_per_op(k_st_plain_tput, N * 2, &tp, reps, NULL);
  cr->r[R_ST_STLR] = cycles_per_op(k_st_stlr_tput, N, &tp, reps, NULL);
  cr->r[R_DMB] = cycles_per_op(k_dmb_ish, N / 2, NULL, reps, NULL);
  cr->r[R_LDADD] = cycles_per_op(k_ldadd_lat, N / 2, &tp, reps, NULL);
  cr->r[R_CAS] = cycles_per_op(k_cas_lat, N / 2, &tp, reps, NULL);

  enum { NB = 1 << 16 };
  uint8_t* bits = malloc(NB);
  uint64_t s = 12345;
  for (int i = 0; i < NB; i++) {
    s ^= s << 13; s ^= s >> 7; s ^= s << 17;
    bits[i] = 1;
  }
  br_ctx bc = {bits, NB};
  cr->r[R_BR_PRED] = cycles_per_op(k_branch, N / 2, &bc, reps, NULL);
  for (int i = 0; i < NB; i++) {
    s ^= s << 13; s ^= s >> 7; s ^= s << 17;
    bits[i] = s & 1;
  }
  cr->r[R_BR_RAND] = cycles_per_op(k_branch, N / 2, &bc, reps, NULL);
  free(bits);

  char* ua = NULL;
  posix_memalign((void**)&ua, 16384, 32768);
  memset(ua, 1, 32768);
  ua_ctx u1 = {ua, 4}, u2 = {ua, 124}, u3 = {ua, 16380};
  cr->r[R_UA_IN] = cycles_per_op(k_unaligned, N, &u1, reps, NULL);
  cr->r[R_UA_CROSS] = cycles_per_op(k_unaligned, N, &u2, reps, NULL);
  cr->r[R_UA_PAGE] = cycles_per_op(k_unaligned, N, &u3, reps, NULL);
  free(ua);

  size_t bw = g_quick ? (64u << 20) : (256u << 20);
  bw_ctx b = {malloc(bw), malloc(bw), bw};
  memset(b.src, 1, bw);
  memset(b.dst, 0, bw);
  double ns = best_ns_per_op(k_memcpy, 2, &b, 3);
  cr->r[R_MEMCPY_GBS] = (double)bw / ns;  // bytes per ns == GB/s
  free(b.dst);
  free(b.src);

  for (size_t i = 0; i < NCHASE; i++) {
    if (g_quick && chase_sizes[i] > (24u << 20)) {
      cr->r[R_CHASE0 + i] = -1;
      continue;
    }
    chase_ctx cc;
    cc.start = build_chase(chase_sizes[i], 64, &cc.base);
    uint64_t iters = chase_sizes[i] > (6u << 20) ? N / 20 : N / 4;
    cr->r[R_CHASE0 + i] = best_ns_per_op(k_chase, iters, &cc, reps > 3 ? 3 : reps);
    free(cc.base);
  }

  if (g_has_sme) {
    cr->r[R_SME_SWITCH] = best_ns_per_op(k_sme_switch, N / 40, NULL, reps);
    cr->r[R_SME_FMOPA] = best_ns_per_op(k_sme_fmopa, N / 4, NULL, reps);
  }
  cr->r[R_VFMA_NS] = best_ns_per_op(k_vfma_tput, N * 2, NULL, reps);
  cr->r[R_FP64_FMA_TPUT] = cycles_per_op(k_fp64_fma_tput, N * 2, NULL, reps, NULL);
  cr->r[R_FP64_DIV_TPUT] = cycles_per_op(k_fp64_div_tput, N / 4, NULL, reps, NULL);
  cr->r[R_FP64_SQRT_TPUT] = cycles_per_op(k_fp64_sqrt_tput, N / 4, NULL, reps, NULL);
  cr->r[R_VFDIV2D_TPUT] = cycles_per_op(k_vfdiv_2d_tput, N / 4, NULL, reps, NULL);
  if (g_has_sme) cr->r[R_SME_FMOPA64] = best_ns_per_op(k_sme_fmopa64, N / 4, NULL, reps);
  cr->freq_ghz = 1.0 / cycle_ns_now();
  free(lines);
  return NULL;
}

// ---------------------------------------------------------------- feature → LLVM attribute map
typedef struct {
  const char* sysctl;
  const char* llvm;
} featmap;
static const featmap FEATS[] = {
    {"hw.optional.arm.FEAT_CRC32", "crc"},       {"hw.optional.arm.FEAT_LSE", "lse"},
    {"hw.optional.arm.FEAT_LSE2", "lse2"},       {"hw.optional.arm.FEAT_LRCPC", "rcpc"},
    {"hw.optional.arm.FEAT_LRCPC2", "rcpc-immo"}, {"hw.optional.arm.FEAT_RDM", "rdm"},
    {"hw.optional.arm.FEAT_DotProd", "dotprod"}, {"hw.optional.arm.FEAT_FP16", "fullfp16"},
    {"hw.optional.arm.FEAT_FHM", "fp16fml"},     {"hw.optional.arm.FEAT_BF16", "bf16"},
    {"hw.optional.arm.FEAT_I8MM", "i8mm"},       {"hw.optional.arm.FEAT_AES", "aes"},
    {"hw.optional.arm.FEAT_SHA256", "sha2"},     {"hw.optional.arm.FEAT_SHA3", "sha3"},
    {"hw.optional.arm.FEAT_FCMA", "complxnum"},  {"hw.optional.arm.FEAT_JSCVT", "jsconv"},
    {"hw.optional.arm.FEAT_FRINTTS", "fptoint"}, {"hw.optional.arm.FEAT_FlagM", "flagm"},
    {"hw.optional.arm.FEAT_FlagM2", "altnzcv"},  {"hw.optional.arm.FEAT_SB", "sb"},
    {"hw.optional.arm.FEAT_DPB", "ccpp"},        {"hw.optional.arm.FEAT_DPB2", "ccdp"},
    {"hw.optional.arm.FEAT_PAuth", "pauth"},     {"hw.optional.arm.FEAT_BTI", "bti"},
    {"hw.optional.arm.FEAT_WFxT", "wfxt"},       {"hw.optional.arm.FEAT_ECV", "ecv"},
    {"hw.optional.arm.FEAT_AFP", "altfp"},       {"hw.optional.arm.FEAT_SSBS", "ssbs"},
    {"hw.optional.arm.FEAT_SPECRES", "predres"}, {"hw.optional.arm.FEAT_CSSC", "cssc"},
    {"hw.optional.arm.FEAT_HBC", "hbc"},         {"hw.optional.arm.FEAT_SME", "sme"},
    {"hw.optional.arm.FEAT_SME2", "sme2"},       {"hw.optional.arm.FEAT_SME2p1", "sme2p1"},
    {"hw.optional.arm.FEAT_SME_F64F64", "sme-f64f64"}, {"hw.optional.arm.FEAT_SME_I16I64", "sme-i16i64"},
    {"hw.optional.arm.FEAT_EBF16", "ebf16"},     {"hw.optional.arm.FEAT_RPRES", "rpres"},
    {"hw.optional.arm.FEAT_MTE", "mte"},         {"hw.optional.arm.FEAT_FAMINMAX", "faminmax"},
    {"hw.optional.arm.FEAT_LUT", "lut"},         {"hw.optional.arm.FEAT_FP8", "fp8"},
};

static int llvm_knows(const char* attrs, const char* name) {
  // `llc -mattr=help` prints "  name  - description"; look for the exact token.
  size_t len = strlen(name);
  for (const char* p = attrs; (p = strstr(p, name)); p += len) {
    int left = (p == attrs) || p[-1] == ' ' || p[-1] == '\n';
    int right = p[len] == ' ' || p[len] == '\n' || p[len] == '\t';
    if (left && right) return 1;
  }
  return 0;
}

int main(int argc, char** argv) {
  const char* out = "hardware-profile.json";
  const char* llc = getenv("CNC_LLC") ? getenv("CNC_LLC") : "/opt/homebrew/opt/llvm/bin/llc";
  int raw_worker = 0;
  char self[2048];
  uint32_t selflen = sizeof self;
  extern int _NSGetExecutablePath(char*, uint32_t*);
  if (_NSGetExecutablePath(self, &selflen) != 0) snprintf(self, sizeof self, "%s", argv[0]);
  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--raw-worker")) raw_worker = 1;
    else if (!strcmp(argv[i], "--out") && i + 1 < argc) out = argv[++i];
    else if (!strcmp(argv[i], "--quick")) g_quick = 1;
    else if (!strcmp(argv[i], "--llc") && i + 1 < argc) llc = argv[++i];
  }
  mach_timebase_info_data_t tb;
  mach_timebase_info(&tb);
  g_tick_ns = (double)tb.numer / tb.denom;

  int ok;
  g_has_sme = sysctl_ll("hw.optional.arm.FEAT_SME", &ok) == 1;

  // Benchmarks first (before popen noise): one P-core run and one E-core run, sequentially.
  // QoS alone does not move a thread to the efficiency cluster here (measured: a BACKGROUND thread ran at the
  // P-core clock), so the efficiency pass runs in a child clamped with `taskpolicy -c background`. That clamp also
  // lowers the E-core clock; cycle counts stay valid because every result is calibrated at the current clock.
  core_run runs[2] = {{"performance", QOS_CLASS_USER_INTERACTIVE}, {"efficiency", QOS_CLASS_BACKGROUND}};
  if (raw_worker) {
    pthread_t t;
    pthread_create(&t, NULL, core_worker, &runs[0]);
    pthread_join(t, NULL);
    printf("%.17g", runs[0].freq_ghz);
    for (int i = 0; i < 64; i++) printf(" %.17g", runs[0].r[i]);
    printf("\n");
    return 0;
  }
  {
    pthread_t t;
    pthread_create(&t, NULL, core_worker, &runs[0]);
    pthread_join(t, NULL);
    char cmd[4096], line[8192];
    snprintf(cmd, sizeof cmd, "/usr/sbin/taskpolicy -c background '%s' --raw-worker%s", self, g_quick ? " --quick" : "");
    run_cmd(cmd, line, sizeof line);
    char* q = line;
    runs[1].freq_ghz = strtod(q, &q);
    for (int i = 0; i < 64; i++) runs[1].r[i] = strtod(q, &q);
    runs[1].clamped = 1;
  }

  FILE* f = fopen(out, "w");
  if (!f) {
    perror(out);
    return 1;
  }
  json_t J = {f, 0, {2}};
  json_t* j = &J;
  fputc('{', f);
  j->depth = 1;
  j->first[1] = 1;

  char buf[4096], buf2[65536];
  jkint(j, "schema", 1);
  run_cmd("date -u +%Y-%m-%dT%H:%M:%SZ", buf, sizeof buf);
  jkstr(j, "generated_utc", buf);

  jopen(j, "cpu", '{');
  if (sysctl_str("machdep.cpu.brand_string", buf, sizeof buf)) jkstr(j, "brand", buf);
  jkint(j, "cpufamily", sysctl_ll("hw.cpufamily", NULL));
  jkint(j, "cpusubfamily", sysctl_ll("hw.cpusubfamily", NULL));
  jkint(j, "cputype", sysctl_ll("hw.cputype", NULL));
  jkint(j, "cpusubtype", sysctl_ll("hw.cpusubtype", NULL));
  jkint(j, "logical_cpus", sysctl_ll("hw.logicalcpu", NULL));
  jkint(j, "physical_cpus", sysctl_ll("hw.physicalcpu", NULL));
  jkint(j, "memsize_bytes", sysctl_ll("hw.memsize", NULL));
  jkint(j, "page_size", sysctl_ll("hw.pagesize", NULL));
  jkint(j, "vm_page_size_runtime", (long long)getpagesize());
  jkint(j, "cacheline_bytes", sysctl_ll("hw.cachelinesize", NULL));
  jopen(j, "clusters", '[');
  int nlevels = (int)sysctl_ll("hw.nperflevels", NULL);
  for (int lvl = 0; lvl < nlevels; lvl++) {
    char k[128];
    jopen(j, NULL, '{');
    snprintf(k, sizeof k, "hw.perflevel%d.name", lvl);
    if (sysctl_str(k, buf, sizeof buf)) jkstr(j, "name", buf);
    jkint(j, "perflevel", lvl);
    static const char* keys[] = {"physicalcpu", "logicalcpu", "l1icachesize", "l1dcachesize", "l2cachesize",
                                 "cpusperl2", "l3cachesize", "cpusperl3"};
    for (size_t q = 0; q < sizeof keys / sizeof *keys; q++) {
      snprintf(k, sizeof k, "hw.perflevel%d.%s", lvl, keys[q]);
      long long v = sysctl_ll(k, &ok);
      if (ok) jkint(j, keys[q], v);
    }
    jclose(j, '}');
  }
  jclose(j, ']');
  jclose(j, '}');

  // Architectural features, straight from the kernel's hw.optional table.
  jopen(j, "arm_features", '{');
  {
    size_t len = sizeof buf2;
    // enumerate hw.optional.arm.* by trying every entry of the map plus the generic ones
    for (size_t i = 0; i < sizeof FEATS / sizeof *FEATS; i++) {
      long long v = sysctl_ll(FEATS[i].sysctl, &ok);
      if (ok) jkbool(j, FEATS[i].sysctl + strlen("hw.optional.arm."), v == 1);
    }
    long long svl = sysctl_ll("hw.optional.arm.sme_max_svl_b", &ok);
    if (ok) jkint(j, "sme_max_svl_bytes", svl);
    jkbool(j, "AdvSIMD", sysctl_ll("hw.optional.arm.AdvSIMD", NULL) == 1);
    jkbool(j, "FP_SyncExceptions", sysctl_ll("hw.optional.arm.FP_SyncExceptions", NULL) == 1);
    jkbool(j, "SVE_non_streaming", sysctl_ll("hw.optional.arm.FEAT_SVE", NULL) == 1);
    (void)len;
  }
  jclose(j, '}');

  // Memory model facts the code generator relies on. TSO is not available to ordinary processes (Rosetta's
  // per-thread TSO bit is set by the kernel only for Rosetta), so it is reported as unavailable, not probed.
  jopen(j, "memory_model", '{');
  jkstr(j, "architecture", "ARMv8 weakly ordered (other-multi-copy atomic)");
  jkbool(j, "hardware_tso_for_this_process", 0);
  jkbool(j, "ldapr_available", sysctl_ll("hw.optional.arm.FEAT_LRCPC", NULL) == 1);
  jkbool(j, "unaligned_ldapr_within_16B", sysctl_ll("hw.optional.arm.FEAT_LSE2", NULL) == 1);
  jkbool(j, "lse_atomics", sysctl_ll("hw.optional.arm.FEAT_LSE", NULL) == 1);
  jkbool(j, "fpcr_ah_x86_nan_and_denormal", sysctl_ll("hw.optional.arm.FEAT_AFP", NULL) == 1);
  jclose(j, '}');

  // Toolchain and OS.
  jopen(j, "software", '{');
  if (sysctl_str("kern.osproductversion", buf, sizeof buf)) jkstr(j, "macos", buf);
  if (sysctl_str("kern.osversion", buf, sizeof buf)) jkstr(j, "macos_build", buf);
  struct utsname un;
  uname(&un);
  jkstr(j, "darwin", un.release);
  jkstr(j, "abi", "darwin-arm64 (AAPCS64 + Apple variations); guest: Windows x64; bridge: ARM64EC");
  char cmd[1024];
  snprintf(cmd, sizeof cmd, "'%s' --version 2>/dev/null | sed -n 's/^ *LLVM version //p'", llc);
  run_cmd(cmd, buf, sizeof buf);
  jkstr(j, "llvm_version", buf);
  snprintf(cmd, sizeof cmd, "'%s' --version 2>/dev/null | sed -n 's/^ *Host CPU: //p'", llc);
  run_cmd(cmd, buf, sizeof buf);
  char host_cpu[128];
  snprintf(host_cpu, sizeof host_cpu, "%s", buf);
  jkstr(j, "llvm_host_cpu", host_cpu);
  run_cmd("xcrun clang --version 2>/dev/null | head -1", buf, sizeof buf);
  jkstr(j, "apple_clang", buf);
  jclose(j, '}');

  // LLVM view: which of the kernel-confirmed features LLVM can target. The code generator uses exactly this list
  // (generic armv8.x base + confirmed attributes), never only "-mcpu=<name>".
  snprintf(cmd, sizeof cmd, "'%s' -mtriple=arm64-apple-macosx -mattr=help 2>&1", llc);
  run_cmd(cmd, buf2, sizeof buf2);
  jopen(j, "llvm", '{');
  jkstr(j, "triple", "arm64-apple-macosx");
  jkstr(j, "cpu", host_cpu[0] ? host_cpu : "generic");
  char attrs[2048] = "";
  jopen(j, "confirmed_attrs", '[');
  for (size_t i = 0; i < sizeof FEATS / sizeof *FEATS; i++) {
    long long v = sysctl_ll(FEATS[i].sysctl, &ok);
    if (ok && v == 1 && llvm_knows(buf2, FEATS[i].llvm)) {
      jastr(j, FEATS[i].llvm);
      strlcat(attrs, attrs[0] ? ",+" : "+", sizeof attrs);
      strlcat(attrs, FEATS[i].llvm, sizeof attrs);
    }
  }
  jclose(j, ']');
  jopen(j, "unknown_to_llvm", '[');
  for (size_t i = 0; i < sizeof FEATS / sizeof *FEATS; i++) {
    long long v = sysctl_ll(FEATS[i].sysctl, &ok);
    if (ok && v == 1 && !llvm_knows(buf2, FEATS[i].llvm)) jastr(j, FEATS[i].llvm);
  }
  jclose(j, ']');
  jkstr(j, "mattr", attrs);
  jclose(j, '}');

  // Measurements.
  jopen(j, "microbenchmarks", '{');
  jkstr(j, "method", "best of N runs, mach_absolute_time; cycles = ns * (1 / add-chain latency)");
  for (int i = 0; i < 2; i++) {
    core_run* c = &runs[i];
    jopen(j, c->name, '{');
    jkdbl(j, "est_freq_ghz", c->freq_ghz);
    if (c->clamped) jkstr(j, "note", "run under taskpolicy -c background (E-cores, power-clamped clock)");
#define LAT(key, idx) jkdbl(j, key, c->r[idx])
    jopen(j, "latency_cycles", '{');
    LAT("int_add", R_ADD_LAT);
    LAT("int_mul", R_MUL_LAT);
    LAT("int_udiv64", R_UDIV_LAT);
    LAT("fp64_add", R_FADD_LAT);
    LAT("fp64_mul", R_FMUL_LAT);
    LAT("fp64_fmadd", R_FMADD_LAT);
    LAT("fp64_div", R_FDIV_LAT);
    LAT("fp64_sqrt", R_FSQRT_LAT);
    LAT("lse_ldaddal_dep", R_LDADD);
    LAT("lse_casal_dep", R_CAS);
    jclose(j, '}');
    jopen(j, "throughput_cycles_per_op", '{');
    LAT("int_add", R_ADD_TPUT);
    LAT("neon_fma_2d", R_VFMA_TPUT);
    LAT("load_plain", R_LD_PLAIN);
    LAT("load_ldapr", R_LD_LDAPR);
    LAT("store_plain", R_ST_PLAIN);
    LAT("store_stlr", R_ST_STLR);
    LAT("dmb_ish", R_DMB);
    jclose(j, '}');
    jopen(j, "fp64", '{');
    jkdbl(j, "scalar_fmadd_latency_cycles", c->r[R_FMADD_LAT]);
    jkdbl(j, "scalar_fmadd_cycles_per_op", c->r[R_FP64_FMA_TPUT]);
    jkdbl(j, "neon_fmla_2d_cycles_per_op", c->r[R_VFMA_TPUT]);
    jkdbl(j, "scalar_div_cycles_per_op", c->r[R_FP64_DIV_TPUT]);
    jkdbl(j, "neon_div_2d_cycles_per_op", c->r[R_VFDIV2D_TPUT]);
    jkdbl(j, "scalar_sqrt_cycles_per_op", c->r[R_FP64_SQRT_TPUT]);
    jkdbl(j, "scalar_fma_gflops", 2.0 * c->freq_ghz / c->r[R_FP64_FMA_TPUT]);
    jkdbl(j, "neon_fma_gflops", 4.0 * c->freq_ghz / c->r[R_VFMA_TPUT]);
    jclose(j, '}');
    jopen(j, "store_then_load_pair_cycles", '{');
    LAT("plain_str_ldr", R_STLD_PLAIN);
    LAT("tso_stlr_ldapr", R_STLD_RCPC);
    LAT("seqcst_stlr_ldar", R_STLD_RCSC);
    LAT("halfbarrier_dmb_str_ldr_dmbld", R_STLD_DMB);
    jclose(j, '}');
    jopen(j, "branch_cycles", '{');
    LAT("predictable_iter", R_BR_PRED);
    LAT("random_iter", R_BR_RAND);
    // half of the random iterations mispredict
    jkdbl(j, "mispredict_penalty_est", (c->r[R_BR_RAND] - c->r[R_BR_PRED]) * 2.0);
    jclose(j, '}');
    jopen(j, "unaligned_load_cycles", '{');
    LAT("inside_line", R_UA_IN);
    LAT("crossing_128B_line", R_UA_CROSS);
    LAT("crossing_16KiB_page", R_UA_PAGE);
    jclose(j, '}');
    jopen(j, "load_to_use_ns", '{');
    for (size_t q = 0; q < NCHASE; q++) {
      char k[32];
      snprintf(k, sizeof k, "ws_%zuKiB", chase_sizes[q] >> 10);
      if (c->r[R_CHASE0 + q] >= 0) jkdbl(j, k, c->r[R_CHASE0 + q]);
    }
    jclose(j, '}');
    jkdbl(j, "memcpy_GBps", c->r[R_MEMCPY_GBS]);
    if (g_has_sme) {
      jopen(j, "sme", '{');
      jkdbl(j, "smstart_smstop_ns", c->r[R_SME_SWITCH]);
      uint64_t svl = 0;
      // read SVL once (the value is per-system)
      __asm__ volatile(".arch_extension sme\n rdsvl %0, #1\n" : "=r"(svl));
      jkint(j, "svl_bytes", (long long)svl);
      double macs = (double)(svl / 4) * (double)(svl / 4);  // fp32 MACs per FMOPA
      jkdbl(j, "fmopa_fp32_ns", c->r[R_SME_FMOPA]);
      jkdbl(j, "fmopa_fp32_gflops", 2.0 * macs / c->r[R_SME_FMOPA]);
      jkdbl(j, "neon_fp32_fma_gflops", 2.0 * 4.0 / c->r[R_VFMA_NS]);
      double macs64 = (double)(svl / 8) * (double)(svl / 8);
      jkdbl(j, "fmopa_fp64_ns", c->r[R_SME_FMOPA64]);
      jkdbl(j, "fmopa_fp64_gflops", 2.0 * macs64 / c->r[R_SME_FMOPA64]);
      jclose(j, '}');
    }
    jclose(j, '}');
  }
  jclose(j, '}');

  // Thread scaling (whole machine): SME units are shared per cluster, so per-core SME rates must not be multiplied
  // by the core count. Measured with n concurrent threads, default QoS.
  if (!raw_worker) {
    jopen(j, "scaling_gflops", '{');
    jkstr(j, "method", "n threads start together; aggregate = total flops / (last finish - start)");
    uint64_t svl = 0;
    if (g_has_sme) __asm__ volatile(".arch_extension sme\n rdsvl %0, #1\n" : "=r"(svl));
    double f32mac = (double)(svl / 4) * (svl / 4), f64mac = (double)(svl / 8) * (svl / 8);
    uint64_t it = g_quick ? 2000000 : 8000000;
    jopen(j, "threads", '[');
    int ncpu = (int)sysctl_ll("hw.logicalcpu", NULL);
    for (int n = 1; n <= ncpu && n <= 16; n++) {
      jopen(j, NULL, '{');
      jkint(j, "n", n);
      jkdbl(j, "neon_fp64_fma", 4.0 * scaled_rate(k_vfma_tput, it * 4, n));
      jkdbl(j, "scalar_fp64_fma", 2.0 * scaled_rate(k_fp64_fma_tput, it * 4, n));
      if (g_has_sme) {
        jkdbl(j, "sme_fp32_fmopa", 2.0 * f32mac * scaled_rate(k_sme_fmopa, it / 2, n));
        jkdbl(j, "sme_fp64_fmopa", 2.0 * f64mac * scaled_rate(k_sme_fmopa64, it / 2, n));
      }
      jclose(j, '}');
    }
    jclose(j, ']');
    jclose(j, '}');
  }

  // Strategies derived from the measurements above (performance cores are the optimisation target).
  core_run* P = &runs[0];
  jopen(j, "codegen_strategy", '{');
  // TSO lowering for guest loads/stores that may be shared: choose the cheaper correct mapping.
  double rcpc = P->r[R_STLD_RCPC], dmb = P->r[R_STLD_DMB];
  jkstr(j, "tso_scalar_lowering", rcpc <= dmb ? "ldapr_stlr" : "halfbarrier_dmb");
  jkdbl(j, "tso_overhead_vs_plain_pair", rcpc <= dmb ? rcpc / P->r[R_STLD_PLAIN] : dmb / P->r[R_STLD_PLAIN]);
  jkstr(j, "tso_unaligned_fallback", "halfbarrier_dmb (ldapr/stlr require natural alignment outside LSE2 16B window)");
  // Independent accumulators the vectorizer should interleave to hide FP latency: latency * ops per cycle.
  double fma_lat = P->r[R_FMADD_LAT];
  double fma_tput = P->r[R_VFMA_TPUT];  // cycles per vector FMA
  int interleave = (int)(fma_lat / fma_tput + 0.5);
  if (interleave < 1) interleave = 1;
  jkint(j, "fp_accumulators_to_hide_latency", interleave);
  jkint(j, "vector_register_bits", 128);
  jkstr(j, "vector_isa", "NEON (no non-streaming SVE on this core)");
  if (g_has_sme) {
    // Streaming mode pays smstart+smstop plus ZA traffic. A tile kernel of k steps gains
    // (neon_ns - sme_ns) * k; break-even k ignoring ZA loads/stores:
    uint64_t svl = 0;
    __asm__ volatile(".arch_extension sme\n rdsvl %0, #1\n" : "=r"(svl));
    double macs_sme = (double)(svl / 4) * (double)(svl / 4);
    double ns_sme_per_mac = P->r[R_SME_FMOPA] / macs_sme;
    double ns_neon_per_mac32 = P->r[R_VFMA_NS] / 4.0;  // a 4s fma does 4 fp32 MACs; same pipe as 2d
    double gain_per_mac = ns_neon_per_mac32 - ns_sme_per_mac;
    double breakeven_macs = gain_per_mac > 0 ? P->r[R_SME_SWITCH] / gain_per_mac : -1;
    jkdbl(j, "sme_breakeven_fp32_macs", breakeven_macs);
    jkstr(j, "sme_policy", "only for proven dense outer-product kernels above breakeven whose guest semantics are "
                           "fused (FMA3) or exact (integer); never for SSE2 mul+add (FMOPA rounds once, SSE2 twice)");
    jkstr(j, "sme_scaling", "one SME unit per cluster: aggregate does not grow with P-core threads (see "
                            "scaling_gflops); schedule at most one streaming-mode kernel per cluster");
  }
  jkstr(j, "prefetch", "hardware (no software prefetch unless a measured kernel shows gain)");
  jkstr(j, "llvm_opt_level", "O3");
  jkstr(j, "fp_semantics", "strict IEEE (no fast-math, no contraction of separate x86 mul+add into FMA)");
  jclose(j, '}');

  j->depth = 0;
  fputs("\n}\n", f);
  fclose(f);
  fprintf(stderr, "wrote %s (P-core est %.2f GHz, E-core est %.2f GHz)\n", out, runs[0].freq_ghz, runs[1].freq_ghz);
  return 0;
}
