// Guest CPU state exchanged between AOT-compiled code and its runtime (native harness or ARM64EC stubs).
// The lifted functions keep guest registers in SSA values; this structure is touched only on entry, on exit, around
// calls that leave AOT code, and when execution deoptimizes back to FEX.
#pragma once
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum { CNC_RAX, CNC_RCX, CNC_RDX, CNC_RBX, CNC_RSP, CNC_RBP, CNC_RSI, CNC_RDI,
       CNC_R8, CNC_R9, CNC_R10, CNC_R11, CNC_R12, CNC_R13, CNC_R14, CNC_R15 };

typedef struct __attribute__((aligned(16))) CNCState {
  uint64_t gpr[16];   // offset 0
  uint64_t rip;       // 128: on return = guest return address; on deopt = guest RIP to resume at
  uint32_t rflags;    // 136: x86 RFLAGS image (valid on deopt; status flags are dead on normal return)
  uint32_t mxcsr;     // 140
  uint64_t teb;       // 144: the thread's TEB (guest GS base)
  uint64_t pad;       // 152
  uint8_t xmm[16][16];  // 160
} CNCState;

// Return codes of lifted functions.
//  CNC_RETURNED: the guest function returned: rip = return address, RSP popped, callee-saved registers restored.
//  CNC_DEOPT: continue in FEX at rip; EFLAGS are dead there, so the dispatcher entry (which does not carry
//             PF/AF) is exact.
//  CNC_DEOPT_PRECISE: continue in FEX at rip with the complete context including rflags (full x64 CONTEXT).
enum { CNC_RETURNED = 0, CNC_DEOPT = 1, CNC_DEOPT_PRECISE = 2 };

#define CNC_STATE_XMM_OFFSET 160
#define CNC_STATE_SIZE (160 + 256)

#ifdef __cplusplus
}
#endif
