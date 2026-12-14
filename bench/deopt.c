// Functions that leave the AOT code in the middle (deoptimization), to test both exits under Wine + FEX:
// an x87 instruction (not lifted) with EFLAGS dead (fast exit through the dispatcher) and with EFLAGS live
// (precise exit: full x64 CONTEXT including EFLAGS). The rest of the call then runs in FEX.
#include <stdint.h>
#define EXPORT __declspec(dllexport)

EXPORT int64_t d_fast(const int64_t* a, int n) {
  int64_t s = 0;
  for (int i = 0; i < n; i++) {
    s = s * 31 + a[i];
    if ((i & 7) == 3) {
      double one;
      __asm__ volatile("fld1\n\tfstpl %0" : "=m"(one));
      s += (int64_t)one;
    }
  }
  return s;
}

EXPORT int64_t d_precise(const int64_t* a, int n) {
  int64_t s = 0;
  for (int i = 0; i < n; i++) {
    int64_t lt;
    // cmp sets the flags, fnop (x87, not lifted) leaves them untouched, setl reads SF/OF afterwards
    __asm__ volatile("xorl %k0, %k0\n\tcmpq %2, %1\n\tfnop\n\tsetl %b0"
                     : "=&r"(lt)
                     : "r"(a[i]), "r"((int64_t)i * 1000)
                     : "cc");
    s += lt ? a[i] : -a[i];
  }
  return s;
}

// No deopt: the plain AOT path, as a control in the same artifact.
EXPORT int64_t d_none(const int64_t* a, int n) {
  int64_t s = 0;
  for (int i = 0; i < n; i++) s += a[i] < (int64_t)i * 1000 ? a[i] : -a[i];
  return s;
}
