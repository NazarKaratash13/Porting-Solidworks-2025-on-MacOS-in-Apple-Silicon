// Test cases shared by the x86-64 oracle (Rosetta) and the arm64 harness: deterministic inputs, a result hash per
// kernel, raw output of the FP edge probe, and optional timing. KABI is the calling convention of the backend's
// function pointers (ms_abi when the x86 code of the DLL is called directly).
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <pthread.h>
#include <pthread/qos.h>
#endif

#ifndef KABI
#define KABI
#endif

typedef struct Backend {
  const char* name;
  void KABI (*k_mat4_mul)(const double*, const double*, double*);
  void KABI (*k_mat4_chain)(const double*, int, double*);
  void KABI (*k_transform_points)(const double*, const double*, double*, int);
  void KABI (*k_tri_normals)(const double*, const int*, int, double*);
  double KABI (*k_dot)(const double*, const double*, int);
  int KABI (*k_bbox_classify)(const double*, int, const double*, int*);
  int KABI (*k_bsearch_count)(const int*, int, const int*, int);
  void KABI (*k_isort)(int*, int);
  uint64_t KABI (*k_int_mix)(uint64_t, int);
  int64_t KABI (*k_divmod)(const int64_t*, const int64_t*, int);
  int32_t KABI (*k_atomic_add)(volatile int32_t*, int);
  void KABI (*k_spin_section)(volatile int32_t*, int32_t*, int);
  float KABI (*k_sqdist_f)(const float*, int, float, float, float);
  void KABI (*k_fp_edges)(const double*, int, double*);
} Backend;

enum { NK = 14 };
static const char* kNames[NK] = {"k_mat4_mul",      "k_mat4_chain", "k_transform_points", "k_tri_normals",
                                 "k_dot",           "k_bbox_classify", "k_bsearch_count", "k_isort",
                                 "k_int_mix",       "k_divmod",     "k_atomic_add",       "k_spin_section",
                                 "k_sqdist_f",      "k_fp_edges"};

#define FP_N 24
typedef struct Results {
  uint64_t hash[NK];
  double ns[NK];  // per call, best of several batches (0 when not timed)
  uint64_t fp_edges[FP_N * 8];
} Results;

static uint64_t fnv(uint64_t h, const void* p, size_t n) {
  const uint8_t* b = (const uint8_t*)p;
  for (size_t i = 0; i < n; i++) h = (h ^ b[i]) * 0x100000001b3ull;
  return h;
}

static uint64_t rng_state = 0x9e3779b97f4a7c15ull;
static uint64_t rnd(void) {
  rng_state ^= rng_state >> 12;
  rng_state ^= rng_state << 25;
  rng_state ^= rng_state >> 27;
  return rng_state * 0x2545F4914F6CDD1Dull;
}
static double rndd(void) { return (double)(rnd() >> 11) * (2.0 / 9007199254740992.0) - 1.0; }

#ifdef _WIN32
static double now_ns(void) {
  static LARGE_INTEGER f;
  LARGE_INTEGER t;
  if (!f.QuadPart) QueryPerformanceFrequency(&f);
  QueryPerformanceCounter(&t);
  return (double)t.QuadPart * 1e9 / (double)f.QuadPart;
}
#else
static double now_ns(void) { return (double)clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }
#endif

enum { NPTS = 4096, NTRI = 4096, NVERT = 3000, NSORT = 512, NMIX = 100000, NCHAIN = 1000, NATOM = 10000 };

static double g_a[16], g_b[16], g_out16[16], g_mats[16 * 8], g_acc[16];
static double g_m34[12], g_pts[3 * NPTS], g_pout[3 * NPTS], g_verts[3 * NVERT], g_nrm[3 * NTRI], g_box[6];
static double g_x[NPTS], g_y[NPTS];
static int g_idx[3 * NTRI], g_codes[NPTS], g_sorted[NPTS], g_keys[NPTS], g_sortin[NSORT], g_sortbuf[NSORT];
static int64_t g_num[NPTS], g_den[NPTS];
static float g_fpts[3 * NPTS];
static double g_fpin[FP_N];

static void make_inputs(void) {
  rng_state = 0x9e3779b97f4a7c15ull;
  for (int i = 0; i < 16; i++) g_a[i] = rndd(), g_b[i] = rndd();
  for (int i = 0; i < 16 * 8; i++) g_mats[i] = rndd() * 1.5;
  for (int i = 0; i < 12; i++) g_m34[i] = rndd();
  for (int i = 0; i < 3 * NPTS; i++) g_pts[i] = rndd() * 100.0;
  for (int i = 0; i < 3 * NVERT; i++) g_verts[i] = rndd() * 10.0;
  for (int t = 0; t < NTRI; t++)
    for (int k = 0; k < 3; k++) g_idx[3 * t + k] = (t % 97 == 0) ? t % NVERT : (int)(rnd() % NVERT);  // every 97th is degenerate
  for (int i = 0; i < NPTS; i++) g_x[i] = rndd(), g_y[i] = rndd();
  double box[6] = {-50, -40, -30, 40, 50, 60};
  memcpy(g_box, box, sizeof box);
  for (int i = 0; i < NPTS; i++) g_sorted[i] = i * 3 + (int)(rnd() % 3);
  for (int i = 1; i < NPTS; i++)
    if (g_sorted[i] <= g_sorted[i - 1]) g_sorted[i] = g_sorted[i - 1] + 1;
  for (int i = 0; i < NPTS; i++) g_keys[i] = (int)(rnd() % (NPTS * 3));
  for (int i = 0; i < NSORT; i++) g_sortin[i] = (int)(rnd() % 100000) - 50000;
  for (int i = 0; i < NPTS; i++) {
    g_num[i] = (int64_t)rnd();
    int64_t d = (int64_t)(rnd() >> (rnd() % 62));
    if (d == 0) d = 7;
    if (rnd() & 1) d = -d;
    g_den[i] = d;
  }
  for (int i = 0; i < 3 * NPTS; i++) g_fpts[i] = (float)(rndd() * 10.0);
  // FP edge values: signed zeros, infinities, quiet and signalling NaNs with payloads (both signs), denormals,
  // values just inside and outside the int64 range, ordinary numbers.
  const uint64_t bits[FP_N] = {
      0x0000000000000000ull, 0x8000000000000000ull, 0x7ff0000000000000ull, 0xfff0000000000000ull,
      0x7ff8000000000000ull, 0xfff8000000000001ull, 0x7ff4000000000123ull, 0xfff0000000000456ull,
      0x0000000000000001ull, 0x800fffffffffffffull, 0x3ff0000000000000ull, 0xbff8000000000000ull,
      0x43e0000000000000ull, 0xc3e0000000000000ull, 0x43dfffffffffffffull, 0xc3e0000000000001ull,
      0x7fefffffffffffffull, 0x0010000000000000ull, 0x400921fb54442d18ull, 0x7ffc00000000abcdull,
      0xc000000000000000ull, 0x3ca0000000000000ull, 0xffffffffffffffffull, 0x4330000000000001ull};
  memcpy(g_fpin, bits, sizeof bits);
}

// One call of kernel k with the standard inputs; returns a hash of its observable results.
// hash=0 (timing): only the kernel call and the input preparation it needs; results are not hashed.
static uint64_t run_one(const Backend* be, int k, int hash) {
  uint64_t h = 0xcbf29ce484222325ull;
  switch (k) {
    case 0:
      be->k_mat4_mul(g_a, g_b, g_out16);
      return hash ? fnv(h, g_out16, sizeof g_out16) : 0;
    case 1:
      for (int i = 0; i < 16; i++) g_acc[i] = (i % 5 == 0) ? 1.0 : 0.0;
      be->k_mat4_chain(g_mats, NCHAIN, g_acc);
      return hash ? fnv(h, g_acc, sizeof g_acc) : 0;
    case 2:
      be->k_transform_points(g_m34, g_pts, g_pout, NPTS);
      return hash ? fnv(h, g_pout, sizeof g_pout) : 0;
    case 3:
      be->k_tri_normals(g_verts, g_idx, NTRI, g_nrm);
      return hash ? fnv(h, g_nrm, sizeof g_nrm) : 0;
    case 4: {
      double d = be->k_dot(g_x, g_y, NPTS);
      return hash ? fnv(h, &d, 8) : 0;
    }
    case 5: {
      int in = be->k_bbox_classify(g_pts, NPTS, g_box, g_codes);
      if (hash) h = fnv(h, &in, 4);
      return hash ? fnv(h, g_codes, sizeof g_codes) : 0;
    }
    case 6: {
      int f = be->k_bsearch_count(g_sorted, NPTS, g_keys, NPTS);
      return hash ? fnv(h, &f, 4) : 0;
    }
    case 7:
      memcpy(g_sortbuf, g_sortin, sizeof g_sortin);
      be->k_isort(g_sortbuf, NSORT);
      return hash ? fnv(h, g_sortbuf, sizeof g_sortbuf) : 0;
    case 8: {
      uint64_t r = be->k_int_mix(0x1234567887654321ull, NMIX);
      return hash ? fnv(h, &r, 8) : 0;
    }
    case 9: {
      int64_t r = be->k_divmod(g_num, g_den, NPTS);
      return hash ? fnv(h, &r, 8) : 0;
    }
    case 10: {
      static volatile int32_t ctr;
      ctr = 5;
      int32_t last = be->k_atomic_add(&ctr, NATOM);
      int32_t fin = ctr;
      if (hash) h = fnv(h, &last, 4);
      return hash ? fnv(h, &fin, 4) : 0;
    }
    case 11: {
      static volatile int32_t lock;
      static int32_t counter;
      lock = 0;
      counter = 3;
      be->k_spin_section(&lock, &counter, NATOM);
      return hash ? fnv(h, &counter, 4) : 0;
    }
    case 12: {
      float s = be->k_sqdist_f(g_fpts, NPTS, 0.25f, -1.5f, 3.0f);
      return hash ? fnv(h, &s, 4) : 0;
    }
    default: {
      static double out[FP_N * 8];
      be->k_fp_edges(g_fpin, FP_N, out);
      return hash ? fnv(h, out, sizeof out) : 0;
    }
  }
}

static void run_all(const Backend* be, Results* r, int timing) {
  // Tools launched from an agent shell may inherit a background QoS and land on E-cores: ask for P-cores.
#ifndef _WIN32
  pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);
#endif
  make_inputs();
  for (int k = 0; k < NK; k++) {
    r->hash[k] = run_one(be, k, 1);
    r->ns[k] = 0;
  }
  {
    double out[FP_N * 8];
    be->k_fp_edges(g_fpin, FP_N, out);
    memcpy(r->fp_edges, out, sizeof out);
  }
  if (!timing) return;
  for (int k = 0; k < NK; k++) {
    if (k == 13) continue;
    // calibrate a batch of ~5 ms, best of 7 batches
    int reps = 1;
    for (;;) {
      double t0 = now_ns();
      for (int i = 0; i < reps; i++) run_one(be, k, 0);
      double dt = now_ns() - t0;
      if (dt > 5e6 || reps > (1 << 24)) break;
      reps *= 2;
    }
    double best = 1e30;
    for (int b = 0; b < 7; b++) {
      double t0 = now_ns();
      for (int i = 0; i < reps; i++) run_one(be, k, 0);
      double dt = (now_ns() - t0) / reps;
      if (dt < best) best = dt;
    }
    r->ns[k] = best;
  }
}

static void write_results(const char* path, const Results* r) {
  FILE* f = fopen(path, "w");
  for (int k = 0; k < NK; k++) fprintf(f, "%s %016llx %.2f\n", kNames[k], (unsigned long long)r->hash[k], r->ns[k]);
  for (int i = 0; i < FP_N * 8; i++) fprintf(f, "fp %d %016llx\n", i, (unsigned long long)r->fp_edges[i]);
  fclose(f);
}

static int read_results(const char* path, Results* r) {
  FILE* f = fopen(path, "r");
  if (!f) return -1;
  char name[64];
  for (int k = 0; k < NK; k++) {
    unsigned long long h;
    if (fscanf(f, "%63s %llx %lf", name, &h, &r->ns[k]) != 3) return -1;
    r->hash[k] = h;
  }
  for (int i = 0; i < FP_N * 8; i++) {
    int j;
    unsigned long long v;
    if (fscanf(f, " fp %d %llx", &j, &v) != 2) return -1;
    r->fp_edges[i] = v;
  }
  fclose(f);
  return 0;
}
