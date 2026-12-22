#include "pe.h"

#include <algorithm>
#include <fstream>
#include <iterator>

#include "../runtime/sha256.h"

namespace cnc {

template <class T>
static bool rd(const std::vector<uint8_t>& f, size_t off, T& out) {
  if (off + sizeof(T) > f.size()) return false;
  memcpy(&out, f.data() + off, sizeof(T));
  return true;
}

std::string sha256Hex(const uint8_t* data, size_t n) {
  uint8_t d[32];
  sha256(data, n, d);
  static const char* hx = "0123456789abcdef";
  std::string s;
  for (uint8_t b : d) {
    s += hx[b >> 4];
    s += hx[b & 15];
  }
  return s;
}

std::string PEImage::sha256() const { return sha256Hex(file.data(), file.size()); }

const Section* PEImage::sectionFor(uint32_t rva) const {
  for (auto& s : sections) {
    uint32_t size = std::max(s.vsize, s.rawsize);
    if (rva >= s.va && rva < s.va + size) return &s;
  }
  return nullptr;
}

bool PEImage::read(uint32_t rva, void* out, size_t n) const {
  uint8_t* o = static_cast<uint8_t*>(out);
  for (size_t i = 0; i < n; i++) {
    uint32_t r = rva + (uint32_t)i;
    const Section* s = sectionFor(r);
    if (!s) return false;
    uint32_t off = r - s->va;
    o[i] = off < s->rawsize && s->rawoff + off < file.size() ? file[s->rawoff + off] : 0;
  }
  return true;
}

bool PEImage::isReadOnlyData(uint32_t rva, size_t n) const {
  const Section* s = sectionFor(rva);
  if (!s || s->writable()) return false;
  if (sectionFor(rva + (uint32_t)n - 1) != s) return false;
  // A relocated slot changes with the load address; never treat it as a compile-time constant.
  auto it = relocDir64.lower_bound(rva >= 7 ? rva - 7 : 0);
  if (it != relocDir64.end() && *it < rva + n) return false;
  return true;
}

const RuntimeFunction* PEImage::functionFor(uint32_t rva) const {
  auto it = std::upper_bound(pdata.begin(), pdata.end(), rva,
                             [](uint32_t v, const RuntimeFunction& f) { return v < f.begin; });
  if (it == pdata.begin()) return nullptr;
  --it;
  return rva < it->end ? &*it : nullptr;
}

uint32_t PEImage::throughJumpThunks(uint32_t rva) const {
  for (int hop = 0; hop < 8; hop++) {
    uint8_t b[5];
    if (functionFor(rva) || !isExec(rva) || !read(rva, b, 5) || b[0] != 0xE9) break;  // a real function starts here
    int32_t d;
    memcpy(&d, b + 1, 4);
    rva += 5 + (uint32_t)d;
  }
  return rva;
}

const ImportEntry* PEImage::importThunk(uint32_t rva) const {
  uint8_t b[7];
  if (!isExec(rva) || !read(rva, b, 7)) return nullptr;
  int p = b[0] == 0x48 ? 1 : 0;  // optional REX.W
  if (b[p] != 0xFF || b[p + 1] != 0x25) return nullptr;
  int32_t d;
  memcpy(&d, b + p + 2, 4);
  auto it = iat.find(rva + p + 6 + (uint32_t)d);
  return it == iat.end() ? nullptr : &it->second;
}

std::vector<std::pair<uint32_t, uint32_t>> PEImage::functionRanges(uint32_t begin) const {
  std::vector<std::pair<uint32_t, uint32_t>> r;
  const RuntimeFunction* f = functionFor(begin);
  if (!f) return r;
  r.push_back({f->begin, f->end});
  auto it = fragments.find(f->begin);
  if (it != fragments.end()) r.insert(r.end(), it->second.begin(), it->second.end());
  return r;
}

bool PEImage::load(const std::string& p, std::string& err) {
  path = p;
  std::ifstream in(p, std::ios::binary);
  if (!in) {
    err = "cannot open " + p;
    return false;
  }
  file.assign(std::istreambuf_iterator<char>(in), {});
  uint32_t peoff = 0;
  if (file.size() < 0x40 || file[0] != 'M' || file[1] != 'Z' || !rd(file, 0x3c, peoff)) {
    err = "not an MZ file";
    return false;
  }
  uint32_t sig = 0;
  if (!rd(file, peoff, sig) || sig != 0x4550) {
    err = "no PE signature";
    return false;
  }
  size_t coff = peoff + 4;
  uint16_t nsec = 0, optsize = 0;
  rd(file, coff, machine);
  rd(file, coff + 2, nsec);
  rd(file, coff + 16, optsize);
  size_t opt = coff + 20;
  uint16_t magic = 0;
  rd(file, opt, magic);
  if (magic != 0x20b) {
    err = "not PE32+";
    return false;
  }
  rd(file, opt + 16, entryRVA);
  rd(file, opt + 24, imageBase);
  rd(file, opt + 56, sizeOfImage);
  uint32_t ndirs = 0;
  rd(file, opt + 108, ndirs);
  auto dir = [&](int i, uint32_t& rva, uint32_t& size) {
    rva = size = 0;
    if ((uint32_t)i < ndirs) {
      rd(file, opt + 112 + 8 * i, rva);
      rd(file, opt + 116 + 8 * i, size);
    }
  };
  size_t sh = opt + optsize;
  for (int i = 0; i < nsec; i++) {
    Section s;
    char nm[9] = {0};
    memcpy(nm, file.data() + sh + 40 * i, 8);
    s.name = nm;
    rd(file, sh + 40 * i + 8, s.vsize);
    rd(file, sh + 40 * i + 12, s.va);
    rd(file, sh + 40 * i + 16, s.rawsize);
    rd(file, sh + 40 * i + 20, s.rawoff);
    rd(file, sh + 40 * i + 36, s.chars);
    sections.push_back(s);
  }
  auto rd32 = [&](uint32_t rva) {
    uint32_t v = 0;
    read(rva, &v, 4);
    return v;
  };
  auto rdstr = [&](uint32_t rva) {
    std::string s;
    char c;
    while (read(rva++, &c, 1) && c) s += c;
    return s;
  };
  // exports
  uint32_t erva, esize;
  dir(0, erva, esize);
  if (erva) {
    uint32_t nfun = rd32(erva + 20), nnames = rd32(erva + 24);
    uint32_t afun = rd32(erva + 28), anames = rd32(erva + 32), aord = rd32(erva + 36);
    for (uint32_t i = 0; i < nnames; i++) {
      uint16_t ord = 0;
      read(aord + 2 * i, &ord, 2);
      if (ord >= nfun) continue;
      uint32_t frva = rd32(afun + 4 * ord);
      if (frva >= erva && frva < erva + esize) continue;  // forwarder
      std::string name = rdstr(rd32(anames + 4 * i));
      exportsByName[name] = frva;
      exportsByRVA[frva] = name;
    }
  }
  // imports
  uint32_t irva, isize;
  dir(1, irva, isize);
  for (uint32_t d = irva; irva && d + 20 <= irva + isize; d += 20) {
    uint32_t ilt = rd32(d), name = rd32(d + 12), iatrva = rd32(d + 16);
    if (!name && !iatrva) break;
    std::string dll = rdstr(name);
    uint32_t lookup = ilt ? ilt : iatrva;
    for (uint32_t k = 0;; k++) {
      uint64_t e = 0;
      read(lookup + 8 * k, &e, 8);
      if (!e) break;
      ImportEntry ie;
      ie.dll = dll;
      ie.name = (e >> 63) ? "#" + std::to_string(e & 0xffff) : rdstr((uint32_t)e + 2);
      iat[iatrva + 8 * k] = ie;
    }
  }
  // base relocations
  uint32_t rrva, rsize;
  dir(5, rrva, rsize);
  for (uint32_t b = rrva; rrva && b + 8 <= rrva + rsize;) {
    uint32_t page = rd32(b), bsize = rd32(b + 4);
    if (bsize < 8) break;
    for (uint32_t k = 8; k + 2 <= bsize; k += 2) {
      uint16_t e = 0;
      read(b + k, &e, 2);
      if ((e >> 12) == 10) relocDir64.insert(page + (e & 0xfff));
    }
    b += bsize;
  }
  // exception directory
  uint32_t prva, psize;
  dir(3, prva, psize);
  for (uint32_t k = 0; prva && k + 12 <= psize; k += 12) {
    RuntimeFunction f;
    f.begin = rd32(prva + k);
    f.end = rd32(prva + k + 4);
    f.unwind = rd32(prva + k + 8);
    if (!f.begin) continue;
    uint8_t hdr[4] = {0};
    read(f.unwind & ~1u, hdr, 4);
    f.unwindFlags = hdr[0] >> 3;
    f.prologSize = hdr[1];
    uint8_t ncodes = hdr[2];
    std::vector<uint16_t> codes(ncodes);
    if (ncodes) read((f.unwind & ~1u) + 4, codes.data(), 2 * ncodes);
    uint32_t alloc = 0;
    for (size_t c = 0; c < codes.size(); c++) {
      uint8_t op = (codes[c] >> 8) & 15, info = codes[c] >> 12;
      switch (op) {
        case 0: alloc += 8; break;                                   // PUSH_NONVOL
        case 1:                                                       // ALLOC_LARGE
          if (info == 0 && c + 1 < codes.size()) alloc += 8u * codes[++c];
          else if (c + 2 < codes.size()) {
            alloc += codes[c + 1] | ((uint32_t)codes[c + 2] << 16);
            c += 2;
          }
          break;
        case 2: alloc += 8u * info + 8; break;                        // ALLOC_SMALL
        case 4: case 8: c += 1; break;                                // SAVE_NONVOL, SAVE_XMM128
        case 5: case 9: c += 2; break;                                // _FAR variants
        case 10: alloc += info ? 48 : 40; break;                      // PUSH_MACHFRAME
        default: break;
      }
    }
    f.frameAlloc = alloc;
    uint32_t tail = (f.unwind & ~1u) + 4 + 2u * ((ncodes + 1u) & ~1u);  // after the unwind codes (even count)
    if (f.unwindFlags & 4) f.primary = rd32(tail);
    else if (f.unwindFlags & 3) f.handler = rd32(tail);
    pdata.push_back(f);
  }
  std::sort(pdata.begin(), pdata.end(), [](auto& a, auto& b) { return a.begin < b.begin; });
  // A chain may have several links: resolve every fragment to the function at its root.
  for (auto& f : pdata) {
    for (int hop = 0; f.primary && hop < 32; hop++) {
      const RuntimeFunction* up = functionFor(f.primary);
      if (!up || up->begin != f.primary || !up->primary || up->primary == f.primary) break;
      f.primary = up->primary;
    }
    if (f.primary) fragments[f.primary].push_back({f.begin, f.end});
  }
  return true;
}

}  // namespace cnc
