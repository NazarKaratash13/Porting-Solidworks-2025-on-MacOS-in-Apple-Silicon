// cncrt: ARM64EC runtime of the CAD Native Compiler. Loaded into an x64 process running under Wine + FEX, it
// verifies that the guest module in memory is exactly the one the AOT code was made from, then redirects the
// entries of the lifted functions to their gateways (gateways.S). Nothing on disk is modified: the entry patch is a
// copy-on-write change of the mapped image, and the original code keeps running in FEX whenever the AOT code must
// not (kill switch, verification failure, non-default MXCSR, deoptimization).
//
// Exports (callable from x64 code):
//   int cnc_install(const char* module)   number of entries redirected, or a negative error
//   int cnc_uninstall(void)               restores the original bytes
//   void cnc_set_enabled(int on)          global kill switch (also CNC_AOT=0 in the environment)
//   int cnc_report(char* buf, int size)   per-function status and counters as text
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <windows.h>

#include "cnc_state.h"
#include "install.h"
#include "sha256.h"

typedef struct {
  uint64_t entry;     // 0: patched guest entry (VA)
  uint64_t tramp;     // 8: x64 trampoline: overwritten instructions + jump back
  uint64_t patchLen;  // 16
  uint64_t calls;     // 24
  uint32_t enabled;   // 32
  uint32_t pad;
  uint64_t deopts;    // 40
  uint8_t saved[16];  // 48: original bytes of the patch (17 bytes: 16 here + 1 in pad below)
} CncRt;
_Static_assert(sizeof(CncRt) == 64, "gateways.S indexes cnc_rt in 64-byte steps");

CncRt cnc_rt[CNC_NFN] __attribute__((aligned(64)));
static uint8_t g_saved17[CNC_NFN];
enum { TRAMP_SIZE = 192, MAX_DISP = 16 };
static uint16_t g_map[CNC_NFN][MAX_DISP][2];  // displaced instruction: offset in the prologue -> offset in the trampoline
static uint8_t g_nmap[CNC_NFN];
static const char* g_status[CNC_NFN];
static uint8_t* g_base;
static uint8_t* g_tramps;
static int g_installed;
static int g_enabled = 1;
extern const uint64_t cnc_gw_table[];
extern uint64_t CNC_IMAGE_BASE;

static void hex(const uint8_t* d, int n, char* out) {
  static const char* x = "0123456789abcdef";
  for (int i = 0; i < n; i++) out[2 * i] = x[d[i] >> 4], out[2 * i + 1] = x[d[i] & 15];
  out[2 * n] = 0;
}

static int sha_matches(const uint8_t* p, uint32_t n, const char* want) {
  uint8_t d[32];
  char h[65];
  sha256(p, n, d);
  hex(d, 32, h);
  return strcmp(h, want) == 0;
}

// Hash of the guest bytes of a function, as the lifter computed it: the code ranges concatenated.
static int code_matches(const CncFn* f) {
  Sha256 c;
  sha256_init(&c);
  for (uint32_t i = 0; i < f->nranges; i++) sha256_update(&c, g_base + f->ranges[i].rva, f->ranges[i].size);
  uint8_t d[32];
  char h[65];
  sha256_final(&c, d);
  hex(d, 32, h);
  return strcmp(h, f->code_sha256) == 0;
}

// The code may only run on a processor with the features it was generated for: elsewhere (the prefix moved to another
// Mac) it could hit an undefined instruction or give other NaN bits. The launcher detects the features on the macOS
// side and passes their key (cnc-lift --profile <cnc-chip.py output> --print-chip-key). No key or another one: nothing
// is installed and the program stays in FEX.
static int chip_matches(void) {
  const char* key = getenv("CNC_CHIP_KEY");
  if (!key || strcmp(key, CNC_CHIP_KEY)) return 0;
#if CNC_NEEDS_AH
  // Ask the processor itself: with FPCR.AH the default NaN is negative; without FEAT_AFP the bit has no effect.
  uint64_t old, r;
  __asm__ volatile("mrs %0, fpcr\n orr %1, %0, #2\n msr fpcr, %1\n isb\n movi d0, #0\n fdiv d0, d0, d0\n"
                   "fmov %1, d0\n msr fpcr, %0\n isb" : "=&r"(old), "=&r"(r) : : "v0", "memory");
  if (!(r >> 63)) return 0;
#endif
  return 1;
}

__declspec(dllexport) int cnc_install(const char* module) {
  if (g_installed) return -1;
  const char* env = getenv("CNC_AOT");
  if (env && env[0] == '0') return 0;
  if (!chip_matches()) return -6;
  HMODULE h = GetModuleHandleA(module);
  if (!h) return -2;
  g_base = (uint8_t*)h;
  IMAGE_NT_HEADERS64* nt = (IMAGE_NT_HEADERS64*)(g_base + ((IMAGE_DOS_HEADER*)g_base)->e_lfanew);
  if (nt->OptionalHeader.SizeOfImage != CNC_SIZE_OF_IMAGE) return -3;
  CNC_IMAGE_BASE = (uint64_t)(uintptr_t)g_base;
  DWORD old;
  if (!g_tramps) {
    g_tramps = (uint8_t*)VirtualAlloc(NULL, TRAMP_SIZE * CNC_NFN + 4096, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE);
    if (!g_tramps) return -4;
  } else if (!VirtualProtect(g_tramps, TRAMP_SIZE * CNC_NFN + 4096, PAGE_READWRITE, &old))
    return -4;
  // 1. verify and prepare everything (trampolines are written while the page is RW, then made RX)
  for (int i = 0; i < CNC_NFN; i++) {
    const CncFn* f = &cnc_fns[i];
    g_status[i] = f->skip;
    if (f->skip) continue;
    if (!code_matches(f)) {
      g_status[i] = "guest code differs from the code the AOT artifact was made from";
      continue;
    }
    int ok = 1;
    for (uint32_t c = 0; c < f->nconsts; c++)
      if (!sha_matches(g_base + f->consts[c].rva, f->consts[c].size, f->consts[c].sha256)) ok = 0;
    if (!ok) {
      g_status[i] = "folded read-only data differs";
      continue;
    }
    // trampoline: the displaced instructions (relative branches rewritten with absolute targets), then a jump back
    uint8_t* t = g_tramps + TRAMP_SIZE * i;
    uint8_t* j = t;
    if (f->ndisp > MAX_DISP) {
      g_status[i] = "prologue too long";
      continue;
    }
    for (uint32_t k = 0; k < f->ndisp; k++) {
      const CncDisp* d = &f->disp[k];
      g_map[i][k][0] = d->off;
      g_map[i][k][1] = (uint16_t)(j - t);
      uint64_t tgt = (uint64_t)(uintptr_t)(g_base + d->target_rva);
      if (d->kind == 0) {
        memcpy(j, g_base + f->rva + d->off, d->len);
        j += d->len;
      } else {
        if (d->kind == 1) {  // J!cc over the absolute jump
          j[0] = (uint8_t)(0x70 | (d->cc ^ 1));
          j[1] = 14;
          j += 2;
        }
        j[0] = 0xFF, j[1] = 0x25, j[2] = j[3] = j[4] = j[5] = 0;  // jmp [rip+0]
        memcpy(j + 6, &tgt, 8);
        j += 14;
      }
    }
    g_nmap[i] = (uint8_t)f->ndisp;
    j[0] = 0xFF, j[1] = 0x25, j[2] = j[3] = j[4] = j[5] = 0;
    uint64_t back = (uint64_t)(uintptr_t)(g_base + f->rva + f->patch_len);
    memcpy(j + 6, &back, 8);
    cnc_rt[i].entry = (uint64_t)(uintptr_t)(g_base + f->rva);
    cnc_rt[i].tramp = (uint64_t)(uintptr_t)t;
    cnc_rt[i].patchLen = f->patch_len;
    cnc_rt[i].enabled = g_enabled;
    g_status[i] = "ready";
  }
  if (!VirtualProtect(g_tramps, TRAMP_SIZE * CNC_NFN + 4096, PAGE_EXECUTE_READ, &old)) return -5;  // W^X
  FlushInstructionCache(GetCurrentProcess(), g_tramps, TRAMP_SIZE * CNC_NFN);
  // 2. redirect the entries
  int n = 0;
  for (int i = 0; i < CNC_NFN; i++) {
    if (!g_status[i] || strcmp(g_status[i], "ready")) continue;
    uint8_t* e = g_base + cnc_fns[i].rva;
    uint8_t patch[17] = {0x49, 0x89, 0xE3, 0xFF, 0x25, 0, 0, 0, 0};  // mov r11, rsp; jmp [rip+0]
    memcpy(patch + 9, &cnc_gw_table[i], 8);
    memcpy(cnc_rt[i].saved, e, 16);
    g_saved17[i] = e[16];
    if (!VirtualProtect(e, 17, PAGE_EXECUTE_READWRITE, &old)) {
      g_status[i] = "VirtualProtect failed";
      continue;
    }
    memcpy(e, patch, 17);
    VirtualProtect(e, 17, old, &old);
    FlushInstructionCache(GetCurrentProcess(), e, 17);
    g_status[i] = "installed";
    n++;
  }
  g_installed = 1;
  return n;
}

__declspec(dllexport) int cnc_uninstall(void) {
  if (!g_installed) return 0;
  int n = 0;
  for (int i = 0; i < CNC_NFN; i++) {
    if (!g_status[i] || strcmp(g_status[i], "installed")) continue;
    uint8_t* e = g_base + cnc_fns[i].rva;
    DWORD old;
    VirtualProtect(e, 17, PAGE_EXECUTE_READWRITE, &old);
    memcpy(e, cnc_rt[i].saved, 16);
    e[16] = g_saved17[i];
    VirtualProtect(e, 17, old, &old);
    FlushInstructionCache(GetCurrentProcess(), e, 17);
    g_status[i] = "uninstalled";
    n++;
  }
  g_installed = 0;
  return n;
}

__declspec(dllexport) void cnc_set_enabled(int on) {
  g_enabled = on;
  for (int i = 0; i < CNC_NFN; i++) __atomic_store_n(&cnc_rt[i].enabled, (uint32_t)on, __ATOMIC_RELEASE);
}

__declspec(dllexport) int cnc_report(char* buf, int size) {
  int o = 0;
  for (int i = 0; i < CNC_NFN && o < size; i++)
    o += snprintf(buf + o, size - o, "%-22s %-12s calls=%llu deopts=%llu\n", cnc_fns[i].name,
                  g_status[i] ? g_status[i] : "-", (unsigned long long)cnc_rt[i].calls,
                  (unsigned long long)cnc_rt[i].deopts);
  return o;
}

// Deopt target: a RIP inside the overwritten prologue continues at its copy in the trampoline.
uint64_t cnc_map_rip(int i, uint64_t rip) {
  uint64_t off = rip - cnc_rt[i].entry;
  if (cnc_rt[i].entry && off < cnc_rt[i].patchLen)
    for (int k = 0; k < g_nmap[i]; k++)
      if (g_map[i][k][0] == off) return cnc_rt[i].tramp + g_map[i][k][1];
  return rip;
}

// Deopt with live EFLAGS: hand the complete x64 state to the emulator through the documented route, a CONTEXT
// restore (Wine dispatches an x64 RIP to the emulator, which loads every register, EFLAGS and MXCSR from it).
__declspec(noreturn) void cnc_precise_exit(CNCState* st) {
  CONTEXT ctx;
  memset(&ctx, 0, sizeof ctx);
  RtlCaptureContext(&ctx);  // segment selectors and the rest of the thread's x64 view
  ctx.ContextFlags = CONTEXT_CONTROL | CONTEXT_INTEGER | CONTEXT_FLOATING_POINT;
  uint64_t* g = st->gpr;
  ctx.Rax = g[CNC_RAX], ctx.Rcx = g[CNC_RCX], ctx.Rdx = g[CNC_RDX], ctx.Rbx = g[CNC_RBX];
  ctx.Rsp = g[CNC_RSP], ctx.Rbp = g[CNC_RBP], ctx.Rsi = g[CNC_RSI], ctx.Rdi = g[CNC_RDI];
  ctx.R8 = g[CNC_R8], ctx.R9 = g[CNC_R9], ctx.R10 = g[CNC_R10], ctx.R11 = g[CNC_R11];
  ctx.R12 = g[CNC_R12], ctx.R13 = g[CNC_R13], ctx.R14 = g[CNC_R14], ctx.R15 = g[CNC_R15];
  ctx.Rip = st->rip;
  for (int i = 0; i < CNC_NFN; i++) ctx.Rip = cnc_map_rip(i, ctx.Rip);
  ctx.EFlags = st->rflags;
  ctx.MxCsr = 0x1f80;  // the thunk entered only with round-to-nearest and no FZ/DAZ, exceptions masked
  ctx.FltSave.MxCsr = 0x1f80;
  ctx.FltSave.ControlWord = 0x27f;
  memcpy(&ctx.Xmm0, st->xmm, 16 * 16);
  RtlRestoreContext(&ctx, NULL);
  for (;;) __builtin_trap();
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved) {
  (void)inst, (void)reason, (void)reserved;
  return TRUE;
}
