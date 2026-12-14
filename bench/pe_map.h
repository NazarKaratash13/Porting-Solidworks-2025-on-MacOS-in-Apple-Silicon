// Maps a PE32+ image into anonymous memory with base relocations applied, for test harnesses on macOS:
//  - the x86-64 oracle (runs under Rosetta) executes the image's code directly (ms_abi calls);
//  - the arm64 harness only needs the image's data (lifted code reads it through <prefix>image_base).
// Imports are not resolved: the kernels used here have none on the measured paths.
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

typedef struct PEMapped {
  uint8_t* base;
  uint32_t size;
  uint64_t preferred;
} PEMapped;

static uint32_t pe_rd32(const uint8_t* p) { uint32_t v; memcpy(&v, p, 4); return v; }
static uint16_t pe_rd16(const uint8_t* p) { uint16_t v; memcpy(&v, p, 2); return v; }

static int pe_map(const char* path, int exec, PEMapped* out) {
  FILE* f = fopen(path, "rb");
  if (!f) return -1;
  fseek(f, 0, SEEK_END);
  long n = ftell(f);
  fseek(f, 0, SEEK_SET);
  uint8_t* file = (uint8_t*)malloc(n);
  if (fread(file, 1, n, f) != (size_t)n) return -1;
  fclose(f);
  uint32_t nt = pe_rd32(file + 0x3c);
  const uint8_t* fh = file + nt + 4;
  uint16_t nsec = pe_rd16(fh + 2), ohsize = pe_rd16(fh + 16);
  const uint8_t* oh = fh + 20;
  if (pe_rd16(oh) != 0x20b) return -2;
  uint64_t pref;
  memcpy(&pref, oh + 24, 8);
  uint32_t sizeOfImage = pe_rd32(oh + 56), sizeOfHeaders = pe_rd32(oh + 60);
  uint32_t relocRva = pe_rd32(oh + 112 + 5 * 8), relocSize = pe_rd32(oh + 112 + 5 * 8 + 4);
  // 64 KiB alignment, as the Windows loader guarantees (the lifter relies on it for RIP-relative alignment)
  size_t span = sizeOfImage + 0x10000;
  uint8_t* raw = (uint8_t*)mmap(0, span, PROT_READ | PROT_WRITE | (exec ? PROT_EXEC : 0), MAP_PRIVATE | MAP_ANON, -1, 0);
  if (raw == MAP_FAILED) return -3;
  uint8_t* base = (uint8_t*)(((uintptr_t)raw + 0xffff) & ~(uintptr_t)0xffff);
  memcpy(base, file, sizeOfHeaders);
  const uint8_t* sh = oh + ohsize;
  for (int i = 0; i < nsec; i++, sh += 40) {
    uint32_t va = pe_rd32(sh + 12), rawsz = pe_rd32(sh + 16), rawoff = pe_rd32(sh + 20);
    if (rawsz) memcpy(base + va, file + rawoff, rawsz);
  }
  int64_t delta = (int64_t)((uint64_t)(uintptr_t)base - pref);
  for (uint32_t off = 0; off < relocSize;) {
    uint32_t page = pe_rd32(base + relocRva + off), blk = pe_rd32(base + relocRva + off + 4);
    if (!blk) break;
    for (uint32_t e = 8; e < blk; e += 2) {
      uint16_t ent = pe_rd16(base + relocRva + off + e);
      if ((ent >> 12) == 10) {
        uint64_t v;
        memcpy(&v, base + page + (ent & 0xfff), 8);
        v += delta;
        memcpy(base + page + (ent & 0xfff), &v, 8);
      }
    }
    off += blk;
  }
  free(file);
  out->base = base;
  out->size = sizeOfImage;
  out->preferred = pref;
  return 0;
}

// Export lookup by name.
static void* pe_export(const PEMapped* m, const char* name) {
  const uint8_t* b = m->base;
  uint32_t nt = pe_rd32(b + 0x3c);
  const uint8_t* oh = b + nt + 24;
  uint32_t ed = pe_rd32(oh + 112);
  if (!ed) return 0;
  uint32_t nnames = pe_rd32(b + ed + 24), funcs = pe_rd32(b + ed + 28), names = pe_rd32(b + ed + 32),
           ords = pe_rd32(b + ed + 36);
  for (uint32_t i = 0; i < nnames; i++) {
    const char* nm = (const char*)b + pe_rd32(b + names + 4 * i);
    if (!strcmp(nm, name)) return (void*)(b + pe_rd32(b + funcs + 4 * pe_rd16(b + ords + 2 * i)));
  }
  return 0;
}
