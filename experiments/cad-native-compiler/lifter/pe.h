// Minimal PE32+ reader for the recompiler: headers, sections, exports, imports, base relocations and the
// exception directory (.pdata). The file is never modified; everything is read from an in-memory copy.
#pragma once
#include <cstdint>
#include <cstring>
#include <map>
#include <set>
#include <string>
#include <vector>

namespace cnc {

struct Section {
  std::string name;
  uint32_t va = 0, vsize = 0, rawoff = 0, rawsize = 0, chars = 0;
  bool exec() const { return chars & 0x20000000; }
  bool writable() const { return chars & 0x80000000; }
};

struct RuntimeFunction {
  uint32_t begin = 0, end = 0, unwind = 0;
  uint8_t unwindFlags = 0;     // UNW_FLAG_EHANDLER=1, UHANDLER=2, CHAININFO=4
  uint8_t prologSize = 0;
  uint32_t frameAlloc = 0;     // fixed stack allocation described by the unwind codes (bytes, incl. pushes)
};

struct ImportEntry {
  std::string dll, name;
};

class PEImage {
 public:
  bool load(const std::string& path, std::string& err);

  std::string path;
  std::vector<uint8_t> file;
  uint64_t imageBase = 0;
  uint32_t sizeOfImage = 0, entryRVA = 0;
  uint16_t machine = 0;
  std::vector<Section> sections;
  std::map<std::string, uint32_t> exportsByName;
  std::map<uint32_t, std::string> exportsByRVA;
  std::vector<RuntimeFunction> pdata;     // sorted by begin
  std::set<uint32_t> relocDir64;          // RVAs patched by IMAGE_REL_BASED_DIR64
  std::map<uint32_t, ImportEntry> iat;    // IAT slot RVA -> import

  const Section* sectionFor(uint32_t rva) const;
  // Bytes of the image as mapped (from the file; .bss reads as zero). Returns false if outside the image.
  bool read(uint32_t rva, void* out, size_t n) const;
  bool isExec(uint32_t rva) const {
    auto* s = sectionFor(rva);
    return s && s->exec();
  }
  bool isReadOnlyData(uint32_t rva, size_t n) const;  // in a non-writable section and no relocation inside
  const RuntimeFunction* functionFor(uint32_t rva) const;
  std::string sha256() const;  // of the whole file
};

std::string sha256Hex(const uint8_t* data, size_t n);

}  // namespace cnc
