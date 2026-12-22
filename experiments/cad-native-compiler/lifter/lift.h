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

// How SSE's NaN results are reproduced. x86 returns the first operand that is a NaN (quieted) and a negative default
// NaN; AArch64 does so only with FPCR.AH = 1, which needs FEAT_AFP.
enum class NaNMode {
  AH,      // the gateway sets FPCR.AH: single instructions give x86's bits (chips with FEAT_AFP)
  Fixup,   // test each result and repair NaNs on a cold path (chips without FEAT_AFP); same bits, a little slower
  Native,  // leave AArch64's NaN bits, as FEX does on chips without FEAT_AFP; everything but NaN bits is exact
};

struct LiftOptions {
  NaNMode nan = NaNMode::Fixup;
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

// A return site: where control re-enters a function after a call that had to leave to FEX. Lifting from there brings
// the rest of the function back to native code. `off` are the registers known to hold stack addresses (offsets from
// RSP at the function's entry, INT64_MIN if unknown).
struct Continuation {
  uint32_t function = 0;
  int64_t off[16];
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
  std::set<uint32_t> callees;        // direct calls in the guest code
  std::set<uint32_t> nativeCallees;  // those made as native calls between lifted functions
  std::map<uint32_t, Continuation> returnSites;
  uint32_t continuationOf = 0;       // 0: entered at the function's start
  std::set<uint32_t> nativeRvas;     // guest instructions emitted
  bool loop = false;                 // some emitted code can repeat
  unsigned nativeInsns = 0;          // guest instructions emitted (reached before any exit to FEX)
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
  FunctionResult lift(uint32_t rva, const std::string& name, const std::set<uint32_t>& known,
                      const std::set<uint32_t>& noCall = {}, const Continuation* cont = nullptr);

 private:
  const PEImage& pe_;
  X86Decoder& dec_;
  llvm::Module& m_;
  LiftOptions opt_;
};

}  // namespace cnc
