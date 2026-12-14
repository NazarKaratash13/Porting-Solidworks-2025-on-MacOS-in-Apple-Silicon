// Reference compute kernels: the same source is built
//   A. natively for arm64 (clang -O3, apple-m4),
//   B. as a Windows x86-64 DLL (llvm-mingw clang -O2, baseline x86-64 = SSE2),
// and B is then run under FEX (C) and through the AOT recompiler (D).
// Kernels are pure functions of their arguments; each returns or writes results that the driver checksums.
#include <stdint.h>

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

// 4x4 row-major matrix product, out = a * b.
EXPORT void k_mat4_mul(const double* a, const double* b, double* out) {
  for (int i = 0; i < 4; i++)
    for (int j = 0; j < 4; j++) {
      double s = 0.0;
      for (int k = 0; k < 4; k++) s += a[i * 4 + k] * b[k * 4 + j];
      out[i * 4 + j] = s;
    }
}

// Chain of n matrix products into acc (keeps the work in one call so call overhead does not dominate).
EXPORT void k_mat4_chain(const double* mats, int n, double* acc) {
  double t[16];
  for (int m = 0; m < n; m++) {
    const double* b = mats + 16 * (m & 7);
    k_mat4_mul(acc, b, t);
    for (int i = 0; i < 16; i++) acc[i] = t[i] * 0.5;
  }
}

// Affine transform of n points by a 3x4 row-major matrix.
EXPORT void k_transform_points(const double* m, const double* in, double* out, int n) {
  for (int i = 0; i < n; i++) {
    double x = in[3 * i], y = in[3 * i + 1], z = in[3 * i + 2];
    out[3 * i + 0] = m[0] * x + m[1] * y + m[2] * z + m[3];
    out[3 * i + 1] = m[4] * x + m[5] * y + m[6] * z + m[7];
    out[3 * i + 2] = m[8] * x + m[9] * y + m[10] * z + m[11];
  }
}

// Unit normals of indexed triangles (cross product, sqrt, divide); degenerate triangles get (0,0,0).
EXPORT void k_tri_normals(const double* v, const int* idx, int ntri, double* nrm) {
  for (int t = 0; t < ntri; t++) {
    const double* p0 = v + 3 * idx[3 * t];
    const double* p1 = v + 3 * idx[3 * t + 1];
    const double* p2 = v + 3 * idx[3 * t + 2];
    double ax = p1[0] - p0[0], ay = p1[1] - p0[1], az = p1[2] - p0[2];
    double bx = p2[0] - p0[0], by = p2[1] - p0[1], bz = p2[2] - p0[2];
    double nx = ay * bz - az * by, ny = az * bx - ax * bz, nz = ax * by - ay * bx;
    double len = __builtin_sqrt(nx * nx + ny * ny + nz * nz);
    if (len > 0.0) {
      nx /= len;
      ny /= len;
      nz /= len;
    } else {
      nx = ny = nz = 0.0;
    }
    nrm[3 * t] = nx;
    nrm[3 * t + 1] = ny;
    nrm[3 * t + 2] = nz;
  }
}

// Dot product (a reduction the original compiler may not reassociate: strict order is preserved everywhere).
EXPORT double k_dot(const double* a, const double* b, int n) {
  double s = 0.0;
  for (int i = 0; i < n; i++) s += a[i] * b[i];
  return s;
}

// Classify points against an axis-aligned box: 0 inside, else a 6-bit outcode. Branchy.
EXPORT int k_bbox_classify(const double* pts, int n, const double* box, int* code) {
  int inside = 0;
  for (int i = 0; i < n; i++) {
    const double* p = pts + 3 * i;
    int c = 0;
    if (p[0] < box[0]) c |= 1;
    else if (p[0] > box[3]) c |= 2;
    if (p[1] < box[1]) c |= 4;
    else if (p[1] > box[4]) c |= 8;
    if (p[2] < box[2]) c |= 16;
    else if (p[2] > box[5]) c |= 32;
    code[i] = c;
    if (!c) inside++;
  }
  return inside;
}

// Binary searches of nkeys keys in a sorted array; returns the number found. Branchy with dependent loads.
EXPORT int k_bsearch_count(const int* arr, int n, const int* keys, int nkeys) {
  int found = 0;
  for (int k = 0; k < nkeys; k++) {
    int key = keys[k], lo = 0, hi = n - 1;
    while (lo <= hi) {
      int mid = lo + ((hi - lo) >> 1);
      int v = arr[mid];
      if (v == key) {
        found++;
        break;
      }
      if (v < key) lo = mid + 1;
      else hi = mid - 1;
    }
  }
  return found;
}

// Insertion sort of n ints (branchy, store-to-load forwarding heavy).
EXPORT void k_isort(int* a, int n) {
  for (int i = 1; i < n; i++) {
    int x = a[i], j = i - 1;
    while (j >= 0 && a[j] > x) {
      a[j + 1] = a[j];
      j--;
    }
    a[j + 1] = x;
  }
}

// 64-bit integer mixing: xorshift* stream folded with FNV-1a; mul/shift/xor heavy.
EXPORT uint64_t k_int_mix(uint64_t seed, int n) {
  uint64_t x = seed | 1, h = 0xcbf29ce484222325ull;
  for (int i = 0; i < n; i++) {
    x ^= x >> 12;
    x ^= x << 25;
    x ^= x >> 27;
    uint64_t r = x * 0x2545F4914F6CDD1Dull;
    h = (h ^ (r & 0xff)) * 0x100000001b3ull;
    h ^= r >> 32;
  }
  return h;
}

// Integer division and remainder (x86 DIV/IDIV semantics, including the fault cases the caller avoids).
EXPORT int64_t k_divmod(const int64_t* a, const int64_t* b, int n) {
  int64_t s = 0;
  for (int i = 0; i < n; i++) {
    int64_t d = b[i];
    s += a[i] / d + a[i] % d;
  }
  return s;
}

// Atomic increments (lock xadd) and a test-and-set spinlock guarding a plain counter.
EXPORT int32_t k_atomic_add(volatile int32_t* p, int n) {
  int32_t last = 0;
  for (int i = 0; i < n; i++) last = __atomic_fetch_add(p, 1, __ATOMIC_SEQ_CST);
  return last;
}

EXPORT void k_spin_section(volatile int32_t* lock, int32_t* counter, int n) {
  for (int i = 0; i < n; i++) {
    while (__atomic_exchange_n(lock, 1, __ATOMIC_ACQUIRE)) {
      while (*lock) {
      }
    }
    *counter += 1;
    __atomic_store_n(lock, 0, __ATOMIC_RELEASE);
  }
}

// Single precision: sum of squared distances to a point (float SSE path).
EXPORT float k_sqdist_f(const float* p, int n, float x, float y, float z) {
  float s = 0.0f;
  for (int i = 0; i < n; i++) {
    float dx = p[3 * i] - x, dy = p[3 * i + 1] - y, dz = p[3 * i + 2] - z;
    s += dx * dx + dy * dy + dz * dz;
  }
  return s;
}

// Floating-point edge semantics probe: writes x86-observable results of operations on special values.
EXPORT void k_fp_edges(const double* in, int n, double* out) {
  for (int i = 0; i < n; i++) {
    double a = in[i], b = in[(i + 1) % n];
    out[8 * i + 0] = a + b;
    out[8 * i + 1] = a - b;
    out[8 * i + 2] = a * b;
    out[8 * i + 3] = a / b;
    out[8 * i + 4] = a < b ? a : b;  // MINSD semantics
    out[8 * i + 5] = a > b ? a : b;  // MAXSD semantics
    out[8 * i + 6] = __builtin_sqrt(a);
    out[8 * i + 7] = (double)(long long)a;  // cvttsd2si: out of range gives INT64_MIN
  }
}
