// x64 driver for the deoptimization tests: results through FEX (C) must equal the results through the AOT runtime
// (D), where every call leaves the lifted code at the x87 instruction and finishes in FEX.
#include <stdint.h>
#include <stdio.h>
#include <windows.h>

typedef int64_t (*Fn)(const int64_t*, int);

int main(int argc, char** argv) {
  if (argc < 3) return 2;
  HMODULE m = LoadLibraryA(argv[1]);
  if (!m) return printf("cannot load %s\n", argv[1]), 1;
  const char* names[3] = {"d_fast", "d_precise", "d_none"};
  Fn f[3];
  for (int i = 0; i < 3; i++) f[i] = (Fn)GetProcAddress(m, names[i]);
  static int64_t a[4096];
  uint64_t x = 88172645463325252ull;
  for (int i = 0; i < 4096; i++) {
    x ^= x << 13, x ^= x >> 7, x ^= x << 17;
    a[i] = (int64_t)(x % 4000000) - 1000000;
  }
  const int ns[5] = {0, 1, 4, 100, 4096};
  int64_t c[3][5], d[3][5];
  for (int i = 0; i < 3; i++)
    for (int j = 0; j < 5; j++) c[i][j] = f[i](a, ns[j]);
  HMODULE rt = LoadLibraryA(argv[2]);
  if (!rt) return printf("cannot load %s\n", argv[2]), 1;
  int (*install)(const char*) = (int (*)(const char*))GetProcAddress(rt, "cnc_install");
  int (*report)(char*, int) = (int (*)(char*, int))GetProcAddress(rt, "cnc_report");
  printf("installed %d\n", install(argv[1]));
  int bad = 0;
  for (int i = 0; i < 3; i++)
    for (int j = 0; j < 5; j++) {
      d[i][j] = f[i](a, ns[j]);
      if (d[i][j] != c[i][j]) {
        printf("%s(n=%d): D %lld, C %lld\n", names[i], ns[j], (long long)d[i][j], (long long)c[i][j]);
        bad++;
      }
    }
  char buf[2048];
  report(buf, sizeof buf);
  printf("%s%s\n", buf, bad ? "MISMATCH" : "deopt tests: D == C for every function and length");
  return bad != 0;
}
