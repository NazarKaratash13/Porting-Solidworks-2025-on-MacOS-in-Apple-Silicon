// Differential replay of guest functions on random machine states. The same file is built twice:
//
//   x86-64:  runs the DLL's own code on the CPU (the oracle) and records the final state of every run;
//   AArch64: runs the lifted code from the same initial states and compares.
//
// Both map the image, a data arena and a stack at the same fixed addresses, so pointers have equal values on both
// sides. The arena is a mix of pointers into itself, numbers and pointers to a stub function, which lets compiled C++
// code run surprisingly far: member accesses, virtual calls and imports all land somewhere. Imports are bound to the
// stub too. It returns fixed values in all volatile registers.
//
// The AArch64 side plays the part of FEX for calls: when the lifted code leaves at a call or a tail jump, the harness
// performs that one instruction and re-enters lifted code at the target or at the return site. Any other exit ends
// the run ("exit"), since there is no x86 emulator here.
//
// What is compared after a run: all 16 GPRs, all 16 XMM registers, the arena, the image's writable sections and the
// stack from the final RSP upwards. Usage:
//   replay-x86 <dll> <results> <seeds> [skip-list]        replay-arm <dll> <results> [-v]
#define _GNU_SOURCE
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/time.h>
#include <unistd.h>

#include "cnc_state.h"
#ifdef __aarch64__
#include "entries.h"
#else
typedef struct { uint32_t rva; } Entry;
#include "rvas.h"
#endif

#define ARENA 0x200000000ull
#define ARENA_SIZE 0x10000ull
#define STACK 0x210000000ull
#define STACK_SIZE 0x80000ull
#define STACK_TOP (STACK + STACK_SIZE - 0x1000 - 8)
#define STUB 0x220000000ull   // x86 code of the stub (a mere address on AArch64)
#define DONE 0x3A5F731000ull   // return address of the tested function
#define TEB 0x230000000ull
#define STUB_RAX (ARENA + 0x4000)

static uint8_t* g_img;
static uint32_t g_size;
static uint8_t* g_pristine;  // image as loaded
static struct { uint32_t va, size; } g_wr[16];
static int g_nwr;

static uint32_t r32(const uint8_t* p) { uint32_t v; memcpy(&v, p, 4); return v; }
static uint16_t r16(const uint8_t* p) { uint16_t v; memcpy(&v, p, 2); return v; }

static void* fixed(uint64_t at, uint64_t size, int prot) {
  void* p = mmap((void*)at, size, prot, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0);
  if (p != (void*)at) { fprintf(stderr, "cannot map %#llx\n", (unsigned long long)at); exit(1); }
  return p;
}

static void load(const char* path) {
  FILE* f = fopen(path, "rb");
  if (!f) { perror(path); exit(1); }
  fseek(f, 0, SEEK_END);
  long n = ftell(f);
  rewind(f);
  uint8_t* d = malloc(n);
  if (fread(d, 1, n, f) != (size_t)n) exit(1);
  fclose(f);
  uint8_t* nt = d + r32(d + 0x3c);
  uint8_t* oh = nt + 24;
  uint64_t base;
  memcpy(&base, oh + 24, 8);
  g_size = r32(oh + 56);
  g_img = fixed(base, (g_size + 0xffff) & ~0xffffu, PROT_READ | PROT_WRITE | PROT_EXEC);
  memcpy(g_img, d, r32(oh + 60));
  uint8_t* sh = oh + r16(nt + 20);
  for (int i = 0; i < r16(nt + 6); i++, sh += 40) {
    uint32_t vs = r32(sh + 8), va = r32(sh + 12), rs = r32(sh + 16), ro = r32(sh + 20);
    if (rs) memcpy(g_img + va, d + ro, rs < vs || !vs ? rs : vs);
    if (r32(sh + 36) & 0x80000000u && g_nwr < 16) g_wr[g_nwr].va = va, g_wr[g_nwr++].size = vs;
  }
  uint32_t imp = r32(oh + 112 + 8);  // bind every import to the stub
  for (uint8_t* e = g_img + imp; imp && r32(e + 12); e += 20)
    for (uint64_t* t = (uint64_t*)(g_img + r32(e + 16)); *t; t++) *t = STUB;
  for (uint32_t a = 0; a < g_size; a += 0x1000) {  // only the writable sections stay writable
    int w = 0;
    for (int i = 0; i < g_nwr; i++) w |= a >= g_wr[i].va && a < g_wr[i].va + g_wr[i].size;
    mprotect(g_img + a, 0x1000, PROT_READ | (w ? PROT_WRITE : PROT_EXEC));
  }
  g_pristine = malloc(g_size);
  memcpy(g_pristine, g_img, g_size);
  free(d);
}

static uint64_t g_rng;
static uint64_t rnd(void) {  // xorshift64*
  g_rng ^= g_rng >> 12, g_rng ^= g_rng << 25, g_rng ^= g_rng >> 27;
  return g_rng * 0x2545F4914F6CDD1Dull;
}
static uint64_t num(void) {  // a double, sometimes a special one
  static const uint64_t sp[] = {0, 1ull << 63, 0x7ff0000000000000, 0xfff0000000000000, 0x7ff8000000000123,
                                0xfff8000000000000, 0x7ff0000000000001, 0x3ff0000000000000, 1, 0x7fefffffffffffff};
  uint64_t r = rnd();
  if ((r & 31) == 0) return sp[(r >> 8) % 10];
  double v = (double)(int64_t)(r >> 40) / 4096.0 - 2048.0;
  if (r & 32) v = 1.0 / (v + 0.3);
  memcpy(&r, &v, 8);
  return r;
}
static uint64_t arenaPtr(void) { return ARENA + (rnd() & (ARENA_SIZE / 2 - 1) & ~15ull); }

static void prepare(CNCState* st, uint32_t rva, int seed) {
  g_rng = ((uint64_t)rva << 20 | (uint32_t)seed) * 0x9E3779B97F4A7C15ull | 1;
  uint64_t* a = (uint64_t*)ARENA;
  int ints = seed & 1;  // odd seeds: more small integers, as in counts and flags
  for (unsigned i = 0; i < ARENA_SIZE / 8; i++) {
    unsigned k = rnd() >> 60;
    a[i] = k < 5 ? arenaPtr() : k < 8 ? STUB : ints && k < 13 ? rnd() & 0x700000007ull : num();
  }
  memset((void*)STACK, 0xA5, STACK_SIZE);
  for (int i = 0; i < g_nwr; i++) memcpy(g_img + g_wr[i].va, g_pristine + g_wr[i].va, g_wr[i].size);
  memset(st, 0, sizeof *st);
  for (int i = 0; i < 16; i++) st->gpr[i] = arenaPtr();
  if (ints) st->gpr[CNC_R8] = rnd() & 7, st->gpr[CNC_R9] = rnd() & 7;
  st->gpr[CNC_RSP] = STACK_TOP;
  st->teb = TEB;
  *(uint64_t*)STACK_TOP = DONE;
  for (int i = 1; i < 16; i++) ((uint64_t*)STACK_TOP)[i] = i & 1 && ints ? rnd() & 7 : arenaPtr();
  for (int i = 0; i < 16; i++) for (int j = 0; j < 2; j++) { uint64_t v = num(); memcpy(st->xmm[i] + 8 * j, &v, 8); }
}

static uint64_t mix(uint64_t h, const void* p, size_t n) {
  const uint8_t* b = p;
  for (; n >= 8; n -= 8, b += 8) { uint64_t v; memcpy(&v, b, 8); h = (h ^ v) * 0x100000001b3ull; h ^= h >> 29; }
  for (; n; n--, b++) h = (h ^ *b) * 0x100000001b3ull;
  return h;
}

typedef struct { uint32_t rva; int32_t seed; uint32_t status, pad; uint64_t regs, mem, stack; CNCState st; } Rec;

static void digest(Rec* r, CNCState* st) {
  st->rip = 0, st->rflags = st->mxcsr = 0, st->teb = 0, st->pad = 0;
  r->st = *st;
  r->regs = mix(mix(1, st->gpr, 128), st->xmm, 256);
  r->mem = mix(2, (void*)ARENA, ARENA_SIZE);
  for (int i = 0; i < g_nwr; i++) r->mem = mix(r->mem, g_img + g_wr[i].va, g_wr[i].size);
  uint64_t sp = STACK_TOP + 8;
  r->stack = mix(3, (void*)sp, STACK + STACK_SIZE - sp);
}

static void makeStub(void) {
  uint8_t* p = fixed(STUB, 0x1000, PROT_READ | PROT_WRITE | PROT_EXEC);
  uint64_t v = STUB_RAX;
  // mov rax, STUB_RAX; mov rcx, rax; rdx, r8, r9, r10, r11 = rax; xorps xmm0..5; ret
  static const uint8_t c[] = {0x48, 0xB8, 0, 0, 0, 0, 0, 0, 0, 0, 0x48, 0x89, 0xC1, 0x48, 0x89, 0xC2, 0x49, 0x89, 0xC0,
                              0x49, 0x89, 0xC1, 0x49, 0x89, 0xC2, 0x49, 0x89, 0xC3, 0x0F, 0x57, 0xC0, 0x0F, 0x57, 0xC9,
                              0x0F, 0x57, 0xD2, 0x0F, 0x57, 0xDB, 0x0F, 0x57, 0xE4, 0x0F, 0x57, 0xED, 0xC3};
  memcpy(p, c, sizeof c);
  memcpy(p + 2, &v, 8);
  // random pointers lead here too: writes must fault instead of changing the stub for later runs
  mprotect(p, 0x1000, PROT_READ | PROT_EXEC);
}

static sigjmp_buf g_jb;
static void* g_fault;
static void onsig(int s, siginfo_t* si, void* ctx) { (void)ctx; g_fault = si->si_addr; siglongjmp(g_jb, s); }
static void handlers(void) {
  stack_t ss = {.ss_sp = malloc(1 << 16), .ss_size = 1 << 16};
  sigaltstack(&ss, 0);
  struct sigaction sa = {.sa_sigaction = onsig, .sa_flags = SA_ONSTACK | SA_NODEFER | SA_SIGINFO};
  for (int s = 0; s < 6; s++) sigaction(((int[]){SIGSEGV, SIGBUS, SIGFPE, SIGILL, SIGTRAP, SIGALRM})[s], &sa, 0);
}

#ifndef __aarch64__
// ------------------------------------------------------------------------------------------------ x86 oracle
CNCState g_out;
uint64_t g_hostsp;
void enter(CNCState* st, uint64_t target);
void leave(void);
__asm__(
    ".text\nenter:\n push %rbx\n push %rbp\n push %r12\n push %r13\n push %r14\n push %r15\n"
    " mov %rsp, g_hostsp(%rip)\n mov %rsi, g_target(%rip)\n mov %rdi, %rax\n"
    " .irp n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15\n movups 160+16*\\n(%rax), %xmm\\n\n .endr\n"
    " mov 8(%rax),%rcx\n mov 16(%rax),%rdx\n mov 24(%rax),%rbx\n mov 32(%rax),%rsp\n mov 40(%rax),%rbp\n"
    " mov 48(%rax),%rsi\n mov 56(%rax),%rdi\n mov 64(%rax),%r8\n mov 72(%rax),%r9\n mov 80(%rax),%r10\n"
    " mov 88(%rax),%r11\n mov 96(%rax),%r12\n mov 104(%rax),%r13\n mov 112(%rax),%r14\n mov 120(%rax),%r15\n"
    " mov (%rax),%rax\n jmp *g_target(%rip)\n"
    "leave:\n mov %rax, g_out(%rip)\n lea g_out(%rip), %rax\n"
    " mov %rcx,8(%rax)\n mov %rdx,16(%rax)\n mov %rbx,24(%rax)\n mov %rsp,32(%rax)\n mov %rbp,40(%rax)\n"
    " mov %rsi,48(%rax)\n mov %rdi,56(%rax)\n mov %r8,64(%rax)\n mov %r9,72(%rax)\n mov %r10,80(%rax)\n"
    " mov %r11,88(%rax)\n mov %r12,96(%rax)\n mov %r13,104(%rax)\n mov %r14,112(%rax)\n mov %r15,120(%rax)\n"
    " .irp n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15\n movups %xmm\\n, 160+16*\\n(%rax)\n .endr\n"
    " mov g_hostsp(%rip), %rsp\n pop %r15\n pop %r14\n pop %r13\n pop %r12\n pop %rbp\n pop %rbx\n ret\n");
uint64_t g_target;

int main(int argc, char** argv) {
  if (argc < 4) return 2;
  load(argv[1]);
  fixed(ARENA, ARENA_SIZE, PROT_READ | PROT_WRITE);
  fixed(STACK, STACK_SIZE, PROT_READ | PROT_WRITE);
  uint64_t* teb = fixed(TEB, 0x2000, PROT_READ | PROT_WRITE);
  for (int i = 0; i < 0x400; i++) teb[i] = ARENA + 0x1000;
  // the guest's GS base: arch_prctl(ARCH_SET_GS)
  if (syscall(158, 0x1001, TEB)) { perror("GS"); return 1; }
  makeStub();
  uint8_t* j = fixed(DONE, 0x1000, PROT_READ | PROT_WRITE | PROT_EXEC);
  uint64_t v = (uint64_t)&leave;
  memcpy(j, "\xFF\x25\0\0\0\0", 6);
  memcpy(j + 6, &v, 8);
  handlers();
  FILE* o = fopen(argv[2], "wb");
  int seeds = atoi(argv[3]);
  long ok = 0, bad = 0;
  for (unsigned i = 0; i < sizeof kEntries / sizeof *kEntries; i++)
    for (int s = 0; s < seeds; s++) {
      CNCState st;
      static Rec r;
      memset(&r, 0, sizeof r);
      r.rva = kEntries[i].rva, r.seed = s;
      prepare(&st, r.rva, s);
      int sig = sigsetjmp(g_jb, 1);
      if (!sig) {
        struct itimerval it = {{0, 0}, {0, 20000}};
        setitimer(ITIMER_REAL, &it, 0);
        enter(&st, (uint64_t)g_img + r.rva);
      }
      setitimer(ITIMER_REAL, &(struct itimerval){{0, 0}, {0, 0}}, 0);
      if (sig) { bad++; continue; }
      ok++;
      st = g_out;
      digest(&r, &st);
      fwrite(&r, sizeof r, 1, o);
    }
  fclose(o);
  printf("x86: %ld runs returned, %ld faulted or timed out\n", ok, bad);
  return 0;
}
#else
// ------------------------------------------------------------------------------------------------ lifted code
#define NIMG (g_size)
static int (**g_fn)(CNCState*);  // by RVA

static void set_ah(int on) {
  uint64_t f;
  __asm__ volatile("mrs %0, fpcr" : "=r"(f));
  __asm__ volatile("msr fpcr, %0" ::"r"(on ? f | 2 : f & ~2ull));
}

// Performs the call or tail jump at st->rip as x86 would. Returns 0 if it is something else.
static int step(CNCState* st) {
  uint64_t ip = st->rip, tgt;
  const uint8_t* p = (const uint8_t*)ip;
  int rex = 0, tail = 0;
  if ((*p & 0xf0) == 0x40) rex = *p++;
  if (*p == 0xE8 || *p == 0xE9) {
    tail = *p == 0xE9;
    tgt = (uint64_t)(p + 5) + (int32_t)r32(p + 1);
    p += 5;
  } else if (*p == 0xEB) {
    tail = 1;
    tgt = (uint64_t)(p + 2) + (int8_t)p[1];
  } else if (*p == 0xFF && ((p[1] >> 3 & 7) == 2 || (p[1] >> 3 & 7) == 4)) {
    int mod = p[1] >> 6, rm = p[1] & 7;
    tail = (p[1] >> 3 & 7) == 4;
    p += 2;
    if (mod == 3) tgt = st->gpr[rm | (rex & 1) << 3];
    else {
      uint64_t ea = 0;
      int riprel = 0;
      if (rm == 4) {
        int sib = *p++, ix = (sib >> 3 & 7) | (rex & 2) << 2, b = sib & 7;
        if (ix != 4) ea += st->gpr[ix] << (sib >> 6);
        if (b == 5 && !mod) ea += (int32_t)r32(p), p += 4;
        else ea += st->gpr[b | (rex & 1) << 3];
      } else if (rm == 5 && !mod) riprel = 1;
      else ea += st->gpr[rm | (rex & 1) << 3];
      if (mod == 1) ea += (int8_t)*p++;
      else if (mod == 2 || riprel) ea += (int32_t)r32(p), p += 4;
      if (riprel) ea += (uint64_t)p;
      memcpy(&tgt, (void*)ea, 8);
    }
  } else return 0;
  if (!tail) {
    st->gpr[CNC_RSP] -= 8;
    *(uint64_t*)st->gpr[CNC_RSP] = (uint64_t)p;
  }
  st->rip = tgt;
  return 1;
}

static long g_reentries;
// Runs until the tested function returns. 0 = done, 1 = an exit the harness cannot continue from.
static int run(CNCState* st) {
  for (int n = 0; n < 2000000; n++) {
    if (st->rip == DONE) return 0;
    if (st->rip == STUB) {
      for (int g = 0; g < 12; g++)
        if (g != CNC_RBX && g != CNC_RSP && g != CNC_RBP && g != CNC_RSI && g != CNC_RDI) st->gpr[g] = STUB_RAX;
      memset(st->xmm, 0, 6 * 16);
      memcpy(&st->rip, (void*)st->gpr[CNC_RSP], 8);
      st->gpr[CNC_RSP] += 8;
      continue;
    }
    uint64_t rva = st->rip - (uint64_t)g_img;
    if (rva < g_size && g_fn[rva]) {
      g_reentries++;
      if (g_fn[rva](st) == CNC_RETURNED) continue;
      if (st->rip - (uint64_t)g_img < g_size && step(st)) continue;
      return 1;
    }
    if (rva < g_size && step(st)) continue;  // import thunks and jump stubs
    return 1;
  }
  return 1;
}

int main(int argc, char** argv) {
  if (argc < 3) return 2;
  int verbose = argc > 3;
  load(argv[1]);
  fixed(ARENA, ARENA_SIZE, PROT_READ | PROT_WRITE);
  fixed(STACK, STACK_SIZE, PROT_READ | PROT_WRITE);
  uint64_t* teb = fixed(TEB, 0x2000, PROT_READ | PROT_WRITE);
  for (int i = 0; i < 0x400; i++) teb[i] = ARENA + 0x1000;
  makeStub();  // only read as data here
  handlers();
  cnc_image_base = (uint64_t)g_img;
  g_fn = calloc(g_size, sizeof *g_fn);
  for (int e = 0; cnc_entries[e].name; e++) g_fn[cnc_entries[e].rva] = cnc_entries[e].fn;
  FILE* f = fopen(argv[2], "rb");
  static Rec x, d;
  long same = 0, exits = 0, diff = 0, missing = 0;
  int shown = 0;
  while (fread(&x, sizeof x, 1, f) == 1) {
    if (!g_fn[x.rva]) { missing++; continue; }
    CNCState st __attribute__((aligned(16)));
    prepare(&st, x.rva, x.seed);
    st.rip = (uint64_t)g_img + x.rva;
    int rc;
    int sig = sigsetjmp(g_jb, 1);
    if (!sig) {
#ifdef CNC_NEEDS_AH
      set_ah(1);
#endif
      struct itimerval it = {{0, 0}, {5, 0}};
      setitimer(ITIMER_REAL, &it, 0);
      rc = run(&st);
    } else rc = 2;
    set_ah(0);
    if (rc == 1) {
      exits++;
      if (verbose) printf("EXIT %x seed %d at %llx\n", x.rva, x.seed, (unsigned long long)(st.rip - (uint64_t)g_img));
      continue;
    }
    digest(&d, &st);
    if (!rc && d.regs == x.regs && d.mem == x.mem && d.stack == x.stack) { same++; continue; }
    diff++;
    if (shown++ < 40 || verbose) {
      printf("DIFF %x seed %d%s%s%s", x.rva, x.seed, rc ? " signal" : "", d.mem != x.mem ? " mem" : "",
             d.stack != x.stack ? " stack" : "");
      if (rc) printf(" %d at %p", sig, g_fault);
      static const char* rn[] = {"rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi", "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"};
      for (int i = 0; i < 16 && !rc; i++)
        if (d.st.gpr[i] != x.st.gpr[i])
          printf(" %s=%llx(x86 %llx)", rn[i], (unsigned long long)d.st.gpr[i], (unsigned long long)x.st.gpr[i]);
      for (int i = 0; i < 16 && !rc; i++)
        if (memcmp(d.st.xmm[i], x.st.xmm[i], 16)) {
          uint64_t a[2], b[2];
          memcpy(a, d.st.xmm[i], 16), memcpy(b, x.st.xmm[i], 16);
          printf(" xmm%d=%016llx:%016llx(x86 %016llx:%016llx)", i, (unsigned long long)a[1], (unsigned long long)a[0],
                 (unsigned long long)b[1], (unsigned long long)b[0]);
        }
      printf("\n");
    }
  }
  printf("lifted: %ld identical, %ld DIFFERENT, %ld left at an instruction the harness cannot emulate, %ld not lifted; "
         "%ld native entries\n", same, diff, exits, missing, g_reentries);
  return diff != 0;
}
#endif
