// Windows x64 test driver, run under Wine + FEX. Runs every kernel of kernels.dll through FEX (C), then loads the
// AOT runtime (cncrt.dll, ARM64EC), lets it redirect the lifted functions, and runs them again (D). Checks both
// against the x86 oracle and times both in the same process. With the kill switch off it checks the fallback path
// (trampolines) too.
#include <stdio.h>
#include <stdlib.h>
#include <windows.h>

#include "cases.h"

typedef int (*InstallFn)(const char*);
typedef void (*EnableFn)(int);
typedef int (*ReportFn)(char*, int);
typedef int (*UninstallFn)(void);

static int compare(const char* tag, const Results* r, const Results* ref) {
  int bad = 0;
  for (int k = 0; k < NK; k++)
    if (r->hash[k] != ref->hash[k]) {
      printf("  %s: %s differs from x86\n", tag, kNames[k]);
      bad++;
    }
  for (int i = 0; i < FP_N * 8; i++)
    if (r->fp_edges[i] != ref->fp_edges[i]) {
      printf("  %s: fp_edges[%d] %016llx x86 %016llx\n", tag, i, (unsigned long long)r->fp_edges[i],
             (unsigned long long)ref->fp_edges[i]);
      bad++;
    }
  printf("%s: %s\n", tag, bad ? "MISMATCH" : "all results bit-identical to x86");
  return bad;
}

int main(int argc, char** argv) {
  if (argc < 3) {
    printf("usage: driver <kernels.dll> <oracle.txt> [cncrt.dll] [--time]\n");
    return 2;
  }
  int timing = 0;
  double spin = 0;  // --spin S: only run the kernels through FEX for S seconds (a workload for profilers)
  const char* rt = NULL;
  for (int i = 3; i < argc; i++)
    if (!strcmp(argv[i], "--time")) timing = 6;
    else if (!strcmp(argv[i], "--spin") && i + 1 < argc) spin = atof(argv[++i]);
    else rt = argv[i];
  HMODULE km = LoadLibraryA(argv[1]);
  if (!km) {
    printf("cannot load %s (%lu)\n", argv[1], GetLastError());
    return 1;
  }
  Backend be = {"kernels"};
  void** slots = (void**)&be.k_mat4_mul;
  for (int k = 0; k < NK; k++) slots[k] = (void*)GetProcAddress(km, kNames[k]);
  Results ref, c, d, off;
  if (read_results(argv[2], &ref)) {
    printf("cannot read oracle %s\n", argv[2]);
    return 1;
  }
  if (spin > 0) {
    make_inputs();
    double end = now_ns() + spin * 1e9;
    long rounds = 0;
    while (now_ns() < end) {
      for (int k = 0; k < NK; k++) run_one(&be, k, 0);
      rounds++;
    }
    printf("spin: %ld rounds\n", rounds);
    return 0;
  }
  run_all(&be, &c, timing);
  int bad = compare("C (FEX)", &c, &ref);
  if (!rt) return bad != 0;
  double t0 = now_ns();
  HMODULE rm = LoadLibraryA(rt);
  if (!rm) {
    printf("cannot load %s (%lu)\n", rt, GetLastError());
    return 1;
  }
  InstallFn install = (InstallFn)GetProcAddress(rm, "cnc_install");
  EnableFn enable = (EnableFn)GetProcAddress(rm, "cnc_set_enabled");
  ReportFn report = (ReportFn)GetProcAddress(rm, "cnc_report");
  UninstallFn uninstall = (UninstallFn)GetProcAddress(rm, "cnc_uninstall");
  double t1 = now_ns();
  int n = install(argv[1]);
  double t2 = now_ns();
  printf("AOT runtime: load %.2f ms, verify+install %.2f ms, %d entries redirected\n", (t1 - t0) / 1e6,
         (t2 - t1) / 1e6, n);
  run_all(&be, &d, timing);
  bad += compare("D (AOT)", &d, &ref);
  enable(0);
  run_all(&be, &off, 0);
  bad += compare("D with kill switch (trampolines)", &off, &ref);
  enable(1);
  static char buf[8192];
  report(buf, sizeof buf);
  printf("%s", buf);
  if (timing) {
    // Alternate C and D rounds in this process (the patch is removed and re-applied between them) and keep the
    // best time of each: Wine threads get no QoS class, so single rounds can land on efficiency cores.
    Results rc, rd;
    for (int round = 0; round < timing; round++) {
      uninstall();
      run_all(&be, &rc, 1);
      install(argv[1]);
      run_all(&be, &rd, 1);
      for (int k = 0; k < NK; k++) {
        if (rc.ns[k] < c.ns[k]) c.ns[k] = rc.ns[k];
        if (rd.ns[k] < d.ns[k]) d.ns[k] = rd.ns[k];
      }
    }
    printf("\n%-20s %12s %12s %8s   (best of %d alternating rounds)\n", "kernel (ns/call)", "C FEX", "D AOT",
           "C/D", timing + 1);
    for (int k = 0; k < NK - 1; k++)
      printf("%-20s %12.1f %12.1f %8.2f\n", kNames[k], c.ns[k], d.ns[k], c.ns[k] / d.ns[k]);
  }
  printf("uninstalled %d\n", uninstall());
  Results after;
  run_all(&be, &after, 0);
  bad += compare("C again after uninstall", &after, &ref);
  return bad != 0;
}
