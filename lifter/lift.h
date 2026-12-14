// Function-level x86-64 -> LLVM IR lifter.
#pragma once
#include <cstdint>
#include <map>
#include <set>
#include <string>
#include <vector>

#include "decode.h"
#include "pe.h"

namespace llvm {
class Module;
class LLVMContext;
class Function;
}  // namespace llvm

namespace cnc {

struct LiftOptions {
  bool tso = true;              // FEX-equivalent TSO for shared (non-stack) GPR accesses
  bool promoteFrame = true;     // keep a non-escaping guest frame in SSA instead of memory
  bool foldReadOnly = true;     // fold loads of relocation-free read-only data into constants
  bool allowDeopt = true;       // compile around unsupported instructions by deoptimizing to FEX there
  bool fpStrict = true;         // NaN-producing FP arithmetic as inline asm in guest operand order (bit-exact NaNs)
  bool vectorTSO = false;       // fences around vector accesses (FEX VectorTSOEnabled; off in the shipped config)
  bool stateNoAlias = true;
  bool lazyFlags = true;
  bool sparseExit = true;  // write back only registers the function changes (needs stateNoAlias; --no-sparse-exit)  // Jcc/SETcc/CMOVcc after CMP/SUB/TEST/logic as one icmp (exact; --no-lazy-flags)     // CNCState is private to the activation (proof in lift.cpp, FnLifter::emit)
  std::string prefix = "cnc_";  // symbol prefix: <prefix><rva hex>, <prefix>image_base
};

struct Block {
  uint64_t start = 0, end = 0;  // [start, end) guest RVAs
  std::vector<uint64_t> insns;  // instruction RVAs
  std::vector<uint64_t> succs;
};

struct ConstRange {
  uint32_t rva, size;
};

struct FunctionResult {
  uint32_t rva = 0;
  std::string name, symbol;
  bool ok = false;
  std::string reason;              // why it was rejected
  std::vector<std::pair<uint32_t, uint32_t>> codeRanges;  // guest bytes the translation depends on
  std::string codeHash;            // sha256 over codeRanges bytes
  std::vector<ConstRange> foldedConsts;
  std::vector<uint32_t> deoptPoints;
  std::set<uint32_t> callees;
  uint32_t frameSize = 0;          // bytes the runtime must keep free below the guest RSP on entry
  bool framePromoted = false;
  bool leaf = true;
  unsigned guestInsns = 0;
  std::vector<std::string> unsupported;  // opcode names seen in deopt points
  unsigned preciseDeopts = 0;      // deopt exits with live EFLAGS (need the full-context exit)
  uint32_t entryLiveGprs = 0;      // bit i: guest GPR i is read before written
  unsigned passes = 0;             // emission passes until the deopt set and frame promotion were stable
  std::vector<uint32_t> blockStarts;  // jump targets inside the function (entry patching must avoid them)
};

class Lifter {
 public:
  Lifter(const PEImage& pe, X86Decoder& dec, llvm::Module& m, LiftOptions opt);
  // Lifts the function at `rva`. `known` is the set of RVAs being lifted in this module (direct calls between them
  // become native calls).
  FunctionResult lift(uint32_t rva, const std::string& name, const std::set<uint32_t>& known);

 private:
  const PEImage& pe_;
  X86Decoder& dec_;
  llvm::Module& m_;
  LiftOptions opt_;
};

}  // namespace cnc
