// x86-64 oracle: maps the Windows DLL into an x86_64 macOS process (run under Rosetta 2) and calls its exports with
// the Windows x64 calling convention, so reference results come from the very x86 code the recompiler translates.
#define KABI __attribute__((ms_abi))
#include "cases.h"
#include "pe_map.h"

int main(int argc, char** argv) {
  if (argc < 3) {
    fprintf(stderr, "usage: oracle_x64 <kernels.dll> <out.txt> [--time]\n");
    return 2;
  }
  PEMapped m;
  if (pe_map(argv[1], 1, &m)) {
    fprintf(stderr, "cannot map %s\n", argv[1]);
    return 1;
  }
  Backend be = {"x86 (Rosetta)"};
  void** slots = (void**)&be.k_mat4_mul;
  for (int k = 0; k < NK; k++) {
    slots[k] = pe_export(&m, kNames[k]);
    if (!slots[k]) {
      fprintf(stderr, "missing export %s\n", kNames[k]);
      return 1;
    }
  }
  Results r;
  run_all(&be, &r, argc > 3);
  write_results(argv[2], &r);
  return 0;
}
