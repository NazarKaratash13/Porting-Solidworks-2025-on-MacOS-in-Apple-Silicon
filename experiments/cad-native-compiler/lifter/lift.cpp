// x86-64 -> LLVM IR, one guest function at a time.
//
// Guest registers live in allocas that mem2reg turns into SSA values; CNCState is read on entry and written on exit
// and on deoptimization. Each flag is its own i1, computed from the operands of the instruction that defines it, so
// flags nobody reads disappear in DCE and compares fuse with branches. A guest frame that provably does not escape
// becomes an alloca (and then SSA).
//
// Guest memory (everything except a promoted frame and folded read-only constants) is accessed with volatile
// operations: LLVM keeps their number and order exactly as in the guest, so the only optimizations are on registers,
// flags and address arithmetic. Ordering follows the FEX configuration this runtime ships with: GPR accesses to
// shared memory are acquire/release (LDAPR/STLR) when the address is aligned, and a plain access plus a fence (FEX's
// half-barrier) when it is not; stack (RSP-based) and vector accesses are plain; LOCK operations are sequentially
// consistent atomics, and a misaligned (split) lock deoptimizes to FEX.
//
// FP: with fpStrict, arithmetic that can produce a NaN is emitted as inline asm with the guest's operand order, so
// LLVM's NaN-payload freedom (and commutation) cannot change bits; it runs under FPCR.AH=1 (set by the entry thunk),
// which gives x86 NaN propagation and default-NaN rules. Rounding is round-to-nearest without FZ/DAZ: the thunk
// checks FPCR (where FEX keeps MXCSR.RC/FZ/DAZ) and falls back to FEX otherwise. MXCSR exception flags are not
// modelled, exactly as in FEX (it masks them out of STMXCSR).
#include "lift.h"

#include <functional>

#include "llvm/IR/Constants.h"
#include "llvm/IR/DerivedTypes.h"
#include "llvm/IR/Function.h"
#include "llvm/IR/IRBuilder.h"
#include "llvm/IR/InlineAsm.h"
#include "llvm/IR/Verifier.h"
#include "llvm/Support/raw_ostream.h"
#include "llvm/IR/Intrinsics.h"
#include "llvm/IR/Module.h"
#include "llvm/MC/MCInstrDesc.h"
#include "llvm/MC/MCInstrInfo.h"

using namespace llvm;

namespace cnc {

enum { RAX, RCX, RDX, RBX, RSP, RBP, RSI, RDI, R8, R9, R10, R11, R12, R13, R14, R15 };
enum { FCF, FPF, FAF, FZF, FSF, FOF, NFLAGS };

// ------------------------------------------------------------------------------------------------ registers
struct RegRef {
  enum K { None, Gpr, Xmm, Rip, Seg, Other } k = None;
  int idx = 0, bits = 0;
  bool hi8 = false;
};

static RegRef regRef(const std::string& n) {
  static std::map<std::string, RegRef> tab;
  if (tab.empty()) {
    const char* q[] = {"RAX", "RCX", "RDX", "RBX", "RSP", "RBP", "RSI", "RDI"};
    const char* d[] = {"EAX", "ECX", "EDX", "EBX", "ESP", "EBP", "ESI", "EDI"};
    const char* w[] = {"AX", "CX", "DX", "BX", "SP", "BP", "SI", "DI"};
    const char* b[] = {"AL", "CL", "DL", "BL", "SPL", "BPL", "SIL", "DIL"};
    for (int i = 0; i < 8; i++) {
      tab[q[i]] = {RegRef::Gpr, i, 64, false};
      tab[d[i]] = {RegRef::Gpr, i, 32, false};
      tab[w[i]] = {RegRef::Gpr, i, 16, false};
      tab[b[i]] = {RegRef::Gpr, i, 8, false};
    }
    const char* h[] = {"AH", "CH", "DH", "BH"};
    for (int i = 0; i < 4; i++) tab[h[i]] = {RegRef::Gpr, i, 8, true};
    for (int i = 8; i < 16; i++) {
      std::string r = "R" + std::to_string(i);
      tab[r] = {RegRef::Gpr, i, 64, false};
      tab[r + "D"] = {RegRef::Gpr, i, 32, false};
      tab[r + "W"] = {RegRef::Gpr, i, 16, false};
      tab[r + "B"] = {RegRef::Gpr, i, 8, false};
    }
    for (int i = 0; i < 16; i++) tab["XMM" + std::to_string(i)] = {RegRef::Xmm, i, 128, false};
    tab["RIP"] = {RegRef::Rip, 0, 64, false};
    for (const char* s : {"FS", "GS", "CS", "DS", "ES", "SS"}) tab[s] = {RegRef::Seg, 0, 16, false};
  }
  auto it = tab.find(n);
  if (it != tab.end()) return it->second;
  RegRef o;
  if (!n.empty()) o.k = RegRef::Other;
  return o;
}

// ------------------------------------------------------------------------------------------------ operands
struct Opnd {
  enum K { Reg, Imm, Mem } k = Imm;
  RegRef r;
  int64_t imm = 0;
  unsigned mi = 0;  // first MCOperand of a memory reference
};

struct MemRef {
  RegRef base, index, seg;
  int64_t scale = 1, disp = 0;
};

static std::pair<std::string, std::string> splitName(const std::string& name) {
  std::string n = name;
  for (const char* suf : {"_Int", "_REV", "_NOREX", "_EVEX", "_ND", "_NF"}) {
    size_t p = n.rfind(suf);
    if (p != std::string::npos && p + strlen(suf) == n.size()) n = n.substr(0, p);
  }
  size_t i = 0;
  while (i < n.size() && !(n[i] >= 'a' && n[i] <= 'z')) i++;
  return {n.substr(0, i), n.substr(i)};
}

static bool gprMnemonic(const std::string& mn, std::string& op, int& bits) {
  for (int b : {64, 32, 16, 8}) {
    std::string s = std::to_string(b);
    if (mn.size() > s.size() && mn.compare(mn.size() - s.size(), s.size(), s) == 0) {
      op = mn.substr(0, mn.size() - s.size());
      bits = b;
      return true;
    }
  }
  return false;
}

// ------------------------------------------------------------------------------------------------ function analysis
namespace {

constexpr int64_t kUnknown = INT64_MIN;

struct Analysis {
  std::map<uint64_t, Insn> insns;
  std::map<uint64_t, Block> blocks;
  std::map<uint64_t, int64_t> rspOff, rbpOff;  // before each instruction; kUnknown if not static
  std::set<uint64_t> deopt;                     // instructions that leave to FEX
  std::map<uint64_t, std::string> deoptWhy;
  std::set<uint64_t> flagsLiveBefore;  // instructions before which EFLAGS are live (deopt there: precise exit)
  int64_t minRsp = 0;
  bool frameEscapes = false, hasCalls = false, dynamicFrameAccess = false, straddle = false;
  std::string fail;
  void resetStack() {
    rspOff.clear();
    rbpOff.clear();
    flagsLiveBefore.clear();
    minRsp = 0;
    frameEscapes = dynamicFrameAccess = straddle = false;
  }
};

}  // namespace

// Instructions the emitter implements (checked during discovery so unsupported ones become deopt points).
static bool supported(const std::string& name);

class FnLifter {
 public:
  FnLifter(const PEImage& pe, X86Decoder& dec, Module& m, const LiftOptions& opt, const std::set<uint32_t>& known,
           FunctionResult& res)
      : pe_(pe), dec_(dec), m_(m), ctx_(m.getContext()), opt_(opt), known_(known), res_(res), B_(ctx_) {}

  bool run(uint32_t entry);

 private:
  // ---- analysis
  bool discover(uint32_t entry);
  bool stackAnalysis();
  bool flagsLiveness();  // the entry must not have live status flags; classifies deopt exits
  bool gprLiveness();    // registers read before written at the entry (R10 is clobbered by the EC entry path)
  std::vector<Opnd> operands(const Insn& in) const;
  MemRef memRef(const Insn& in, unsigned mi) const;
  uint64_t target(const Insn& in) const { return in.addr + in.len + in.mi.getOperand(0).getImm(); }
  bool isFunctionStart(uint64_t rva) const {
    return pe_.exportsByRVA.count((uint32_t)rva) || (pe_.functionFor((uint32_t)rva) &&
                                                     pe_.functionFor((uint32_t)rva)->begin == rva);
  }

  // ---- emission
  bool emit();
  Value* gpr(int i) { return B_.CreateLoad(i64(), gpr_[i]); }
  void setGpr(int i, Value* v) {
    written_ |= 1u << i;
    B_.CreateStore(v, gpr_[i]);
  }
  // Registers the function may change (bit i: GPR i, bit 16+i: XMM i), and the stores that write the registers back
  // into the caller's CNCState at exits. A register the function never writes still holds its entry value there, so
  // its store-back is dropped (LLVM cannot do it itself: acquire/release guest accesses order all memory).
  uint32_t written_ = 0;
  std::vector<std::pair<StoreInst*, int>> exitStores_;
  Value* readReg(const RegRef& r);
  void writeReg(const RegRef& r, Value* v);  // v has r.bits width
  Value* xmm(int i) { return B_.CreateLoad(i128(), xmm_[i]); }
  void setXmm(int i, Value* v) {
    written_ |= 1u << (16 + i);
    B_.CreateStore(B_.CreateBitCast(v, i128()), xmm_[i]);
  }
  Value* xv(int i, Type* t) { return B_.CreateBitCast(xmm(i), t); }
  Value* flag(int f) { return B_.CreateLoad(i1(), flag_[f]); }
  void setFlag(int f, Value* v) {
    lazy_.kind = LazyNone;
    B_.CreateStore(v, flag_[f]);
  }
  // The flag-producing operation the flags currently come from, when known, so that a following Jcc/SETcc/CMOVcc
  // in the same IR block becomes one icmp (cmp a,b; jl -> icmp slt a,b) instead of a formula over the six flags.
  // Exact: for a SUB without borrow-in, SF^OF == (a <s b), CF == (a <u b), ZF == (a == b); for a logic op CF = OF = 0.
  // Any later flag write clears it; it is only used in the IR block it was made in (which dominates the use).
  enum LazyKind { LazyNone, LazySub, LazyLogic, LazyZS };
  struct Lazy {
    LazyKind kind = LazyNone;
    Value *a = nullptr, *b = nullptr, *r = nullptr;
    BasicBlock* bb = nullptr;
  } lazy_;
  void setLazy(LazyKind k, Value* a, Value* b, Value* r) { lazy_ = {k, a, b, r, B_.GetInsertBlock()}; }
  // Record carried along a guest edge into a block with that edge as its only predecessor (then the IR block that
  // made the record is the new block's only IR predecessor too, so its values dominate it).
  std::map<uint64_t, Lazy> lazyIn_;
  void lazyEdge(uint64_t to) {
    if (lazy_.kind != LazyNone && lazy_.bb == B_.GetInsertBlock()) lazyIn_[to] = lazy_;
  }
  Value* lazyCond(int cc);
  Value* cond(int cc);

  struct Addr {
    Value* v = nullptr;     // i64 guest address (real memory) or ptr into the frame alloca
    bool frame = false;     // promoted frame slot: v is a ptr
    bool plain = false;     // thread-private (stack) or vector access: no TSO ordering (as in FEX)
    bool constRO = false;   // relocation-free read-only data at a known RVA
    uint32_t rva = 0;
    unsigned align = 1;     // proven alignment of the guest address (image base is 64 KiB aligned)
  };
  bool address(const Insn& in, unsigned mi, unsigned size, Addr& a, bool vector);
  bool stackAddr(const Insn& in, int64_t delta, Addr& a);  // [RSP_before + delta]
  Value* load(const Addr& a, unsigned bytes, bool vector);
  void store(const Addr& a, Value* v, unsigned bytes, bool vector);
  Value* imageBase() { return B_.CreateLoad(i64(), imgBase_); }
  Value* stField(uint64_t off) { return B_.CreateConstGEP1_64(i8(), st_, off); }  // CNCState field

  bool liftInsn(const Insn& in, uint64_t next, bool& terminated);
  Value* fpAsm(const char* tmpl, Type* rt, std::initializer_list<Value*> args);
  Value* fpBin(const std::string& op, Value* a, Value* b);  // ADD/SUB/MUL/DIV in guest operand order
  bool checkAligned(const Insn& in, const Addr& a, unsigned bytes);  // misaligned -> deopt here
  Value* atomicRMW(const Insn& in, const Addr& a, AtomicRMWInst::BinOp op, Value* v, unsigned bits);
  bool liftSSE(const Insn& in, const std::string& mn, const std::string& form, const std::vector<Opnd>& ops);
  Value* readOpnd(const Insn& in, const Opnd& o, unsigned bits, bool vector = false);
  bool writeOpnd(const Insn& in, const Opnd& o, Value* v, unsigned bits);

  void flagsLogic(Value* r);
  void flagsAdd(Value* a, Value* b, Value* r, Value* cin);
  void flagsSub(Value* a, Value* b, Value* r, Value* bin);
  void flagsSZP(Value* r);
  Value* parity(Value* r);

  void emitDeopt(uint64_t rva);
  void flushState(Value* base = nullptr);
  void reloadState(Value* base);
  static constexpr unsigned kStateSize = 416;  // sizeof(CNCState)
  void flushFrame();

  Type* i1() { return Type::getInt1Ty(ctx_); }
  Type* i8() { return Type::getInt8Ty(ctx_); }
  Type* i32() { return Type::getInt32Ty(ctx_); }
  Type* i64() { return Type::getInt64Ty(ctx_); }
  Type* i128() { return Type::getInt128Ty(ctx_); }
  Type* iN(unsigned b) { return Type::getIntNTy(ctx_, b); }
  Type* f32() { return Type::getFloatTy(ctx_); }
  Type* f64() { return Type::getDoubleTy(ctx_); }
  Type* v2f64() { return FixedVectorType::get(f64(), 2); }
  Type* v4f32() { return FixedVectorType::get(f32(), 4); }
  Type* v2i64() { return FixedVectorType::get(i64(), 2); }
  Type* v4i32() { return FixedVectorType::get(i32(), 4); }
  Type* v8i16() { return FixedVectorType::get(Type::getInt16Ty(ctx_), 8); }
  Type* v16i8() { return FixedVectorType::get(i8(), 16); }
  Constant* c64(uint64_t v) { return ConstantInt::get(i64(), v); }
  Constant* cN(unsigned b, uint64_t v) { return ConstantInt::get(iN(b), v); }

  const PEImage& pe_;
  X86Decoder& dec_;
  Module& m_;
  LLVMContext& ctx_;
  const LiftOptions& opt_;
  const std::set<uint32_t>& known_;
  FunctionResult& res_;
  IRBuilder<> B_;
  Analysis A_;

  Function* F_ = nullptr;
  Value* st_ = nullptr;
  AllocaInst* gpr_[16] = {};
  AllocaInst* xmm_[16] = {};
  AllocaInst* flag_[NFLAGS] = {};
  AllocaInst* frame_ = nullptr;
  AllocaInst* callSt_ = nullptr;  // state block for direct calls to other lifted functions
  int64_t frameSize_ = 0;
  bool promote_ = false;
  bool frameViolation_ = false;  // an access straddles the promoted frame's upper end: re-emit without promotion
  Value* rspEntry_ = nullptr;
  GlobalVariable* imgBase_ = nullptr;
  std::map<uint64_t, BasicBlock*> bb_;
  std::set<uint64_t> emitFailed_;  // instructions whose operands the emitter could not handle (next pass: deopt)
};

// ------------------------------------------------------------------------------------------------ operand decoding
std::vector<Opnd> FnLifter::operands(const Insn& in) const {
  std::vector<Opnd> out;
  const MCInstrDesc& d = dec_.mii().get(in.mi.getOpcode());
  unsigned n = in.mi.getNumOperands();
  for (unsigned i = 0; i < n;) {
    // LEA's lea64mem/lea32mem operands are not typed OPERAND_MEMORY in the X86 tables
    bool isMem = i + 5 <= n && ((i < d.getNumOperands() && d.operands()[i].OperandType == MCOI::OPERAND_MEMORY) ||
                                (in.name.rfind("LEA", 0) == 0 && i == 1));
    if (isMem && !(in.mi.getOperand(i).isReg() && in.mi.getOperand(i + 1).isImm() && in.mi.getOperand(i + 2).isReg() &&
                   in.mi.getOperand(i + 4).isReg())) {
      if (getenv("CNC_DEBUG")) fprintf(stderr, "odd memory operand shape: %s at %#llx op %u\n", in.name.c_str(),
                                       (unsigned long long)in.addr, i);
      isMem = false;
    }
    if (isMem) {
      Opnd o;
      o.k = Opnd::Mem;
      o.mi = i;
      out.push_back(o);
      i += 5;
      continue;
    }
    const MCOperand& op = in.mi.getOperand(i);
    Opnd o;
    if (op.isReg()) {
      o.k = Opnd::Reg;
      o.r = regRef(dec_.regName(op.getReg()));
    } else if (op.isImm()) {
      o.k = Opnd::Imm;
      o.imm = op.getImm();
    }
    out.push_back(o);
    i++;
  }
  return out;
}

MemRef FnLifter::memRef(const Insn& in, unsigned mi) const {
  MemRef m;
  m.base = regRef(dec_.regName(in.mi.getOperand(mi).getReg()));
  m.scale = in.mi.getOperand(mi + 1).getImm();
  m.index = regRef(dec_.regName(in.mi.getOperand(mi + 2).getReg()));
  m.disp = in.mi.getOperand(mi + 3).isImm() ? in.mi.getOperand(mi + 3).getImm() : 0;
  m.seg = regRef(dec_.regName(in.mi.getOperand(mi + 4).getReg()));
  return m;
}

// ------------------------------------------------------------------------------------------------ discovery
static bool isCondJump(const std::string& n) { return n == "JCC_1" || n == "JCC_2" || n == "JCC_4"; }
static bool isJump(const std::string& n) { return n == "JMP_1" || n == "JMP_2" || n == "JMP_4"; }
static bool isRet(const std::string& n) { return n == "RET64" || n == "RET64i" || n == "RETI64"; }
static bool isCall(const std::string& n) { return n == "CALL64pcrel32"; }
static bool mnemonicReadsCarry(const std::string& n) {
  return n.rfind("ADC", 0) == 0 || n.rfind("SBB", 0) == 0 || n.rfind("RCL", 0) == 0 || n.rfind("RCR", 0) == 0;
}
static bool isIndirectBranch(const std::string& n) {
  return n == "JMP64r" || n == "JMP64m" || n == "CALL64r" || n == "CALL64m" || n == "JMP64m_REX" ||
         n == "JMP64r_REX" || n == "TAILJMPr64" || n == "TAILJMPm64";
}

bool FnLifter::discover(uint32_t entry) {
  const RuntimeFunction* rf = pe_.functionFor(entry);
  uint64_t lo = entry, hi = rf ? rf->end : UINT64_MAX;
  if (rf && rf->begin != entry) {
    A_.fail = "entry is inside another function's .pdata range";
    return false;
  }
  if (rf && (rf->unwindFlags & 3)) {
    A_.fail = "function has an exception/termination handler (SEH)";
    return false;
  }
  if (rf && (rf->unwindFlags & 4)) {
    A_.fail = "chained unwind info";
    return false;
  }
  std::vector<uint64_t> work{entry};
  std::set<uint64_t> leaders{entry};
  while (!work.empty()) {
    uint64_t a = work.back();
    work.pop_back();
    while (true) {
      if (A_.insns.count(a)) break;
      if (a < lo || a >= hi || !pe_.isExec((uint32_t)a)) {
        A_.fail = "control flow leaves the function's code range";
        return false;
      }
      uint8_t buf[16];
      pe_.read((uint32_t)a, buf, 16);
      Insn in;
      if (!dec_.decode(buf, 16, a, in)) {
        A_.fail = "undecodable bytes";
        return false;
      }
      A_.insns[a] = in;
      res_.guestInsns++;
      const std::string& n = in.name;
      uint64_t next = a + in.len;
      bool popRsp = n == "POP64r" && dec_.regName(in.mi.getOperand(0).getReg()) == "RSP";
      if (!supported(n) || popRsp) {  // pop rsp loads RSP from memory: stack analysis cannot follow it
        A_.deopt.insert(a);
        A_.deoptWhy[a] = n;
        leaders.insert(next);
      }
      if (isRet(n) || n == "INT3" || n == "TRAP" || n == "UD2" || n == "HLT") break;
      if (isIndirectBranch(n)) {
        A_.deopt.insert(a);
        A_.deoptWhy[a] = n;
        if (n.rfind("JMP", 0) == 0 || n.rfind("TAILJMP", 0) == 0) break;
        a = next;
        leaders.insert(a);
        continue;
      }
      if (isJump(n) || isCondJump(n)) {
        uint64_t t = target(in);
        bool tail = isJump(n) && (t < lo || t >= hi || (t != entry && isFunctionStart(t)));
        if (tail) {  // tail call: leave to FEX (or to a lifted function) at this jump
          A_.deopt.insert(a);
          A_.deoptWhy[a] = "tail-jmp";
          break;
        }
        leaders.insert(t);
        res_.blockStarts.push_back((uint32_t)t);  // a jump target (fall-through leaders are not listed)
        work.push_back(t);
        if (isJump(n)) break;
        leaders.insert(next);
        a = next;
        continue;
      }
      if (isCall(n)) {
        A_.hasCalls = true;
        uint64_t t = target(in);
        res_.callees.insert((uint32_t)t);
        if (!known_.count((uint32_t)t)) {
          A_.deopt.insert(a);
          A_.deoptWhy[a] = "call outside the artifact";
        }
        leaders.insert(next);
      }
      a = next;
    }
  }
  // Build blocks.
  for (auto it = A_.insns.begin(); it != A_.insns.end(); ++it) {
    uint64_t a = it->first;
    if (!leaders.count(a)) continue;
    Block b;
    b.start = a;
    uint64_t cur = a;
    while (true) {
      auto f = A_.insns.find(cur);
      if (f == A_.insns.end()) break;
      const Insn& in = f->second;
      b.insns.push_back(cur);
      uint64_t next = cur + in.len;
      const std::string& n = in.name;
      bool term = isRet(n) || n == "INT3" || n == "TRAP" || n == "UD2" || n == "HLT" || isJump(n) ||
                  isCondJump(n) || A_.deopt.count(cur);
      if (isCondJump(n)) b.succs = {target(in), next};
      else if (isJump(n) && !A_.deopt.count(cur)) b.succs = {target(in)};
      else if (A_.deopt.count(cur) && !isJump(n) && !isIndirectBranch(n) && !isRet(n) && A_.insns.count(next))
        b.succs = {next};  // guest control continues here, in FEX
      if (term) {
        b.end = next;
        break;
      }
      if (leaders.count(next)) {
        b.succs = {next};
        b.end = next;
        break;
      }
      cur = next;
    }
    A_.blocks[a] = b;
  }
  // Ranges of guest bytes the translation depends on.
  uint64_t rs = 0, re = 0;
  for (auto& [a, in] : A_.insns) {
    if (a == re) re = a + in.len;
    else {
      if (re > rs) res_.codeRanges.push_back({(uint32_t)rs, (uint32_t)(re - rs)});
      rs = a;
      re = a + in.len;
    }
  }
  if (re > rs) res_.codeRanges.push_back({(uint32_t)rs, (uint32_t)(re - rs)});
  return true;
}

// RSP/RBP offsets relative to RSP at entry, per instruction (forward dataflow over the CFG).
bool FnLifter::stackAnalysis() {
  A_.resetStack();
  std::map<uint64_t, std::pair<int64_t, int64_t>> in;  // block -> (rsp, rbp)
  uint64_t entry = res_.rva;
  in[entry] = {0, kUnknown};
  std::vector<uint64_t> work{entry};
  while (!work.empty()) {
    uint64_t b = work.back();
    work.pop_back();
    auto [rsp, rbp] = in[b];
    bool leftToFex = false;
    for (uint64_t a : A_.blocks[b].insns) {
      const Insn& ins = A_.insns[a];
      A_.rspOff[a] = rsp;
      A_.rbpOff[a] = rbp;
      if (A_.deopt.count(a)) {  // control leaves to FEX here
        leftToFex = true;
        break;
      }
      auto [mn, form] = splitName(ins.name);
      auto ops = operands(ins);
      auto isReg = [&](const Opnd& o, int idx, int bits = 64) {
        return o.k == Opnd::Reg && o.r.k == RegRef::Gpr && o.r.idx == idx && o.r.bits == bits;
      };
      // Uses of RSP/RBP as values (anything but a memory base) let the frame address escape.
      for (size_t k = 0; k < ops.size(); k++) {
        if (ops[k].k == Opnd::Mem) {
          MemRef m = memRef(ins, ops[k].mi);
          bool rspBase = m.base.k == RegRef::Gpr && m.base.idx == RSP;
          bool rbpBase = m.base.k == RegRef::Gpr && m.base.idx == RBP && rbp != kUnknown;
          if ((rspBase || rbpBase) && m.index.k != RegRef::None) A_.dynamicFrameAccess = true;
          if (m.index.k == RegRef::Gpr && (m.index.idx == RSP || (m.index.idx == RBP && rbp != kUnknown)))
            A_.dynamicFrameAccess = true;
          if ((rspBase || rbpBase) && mn.rfind("LEA", 0) == 0) A_.frameEscapes = true;
        }
      }
      // Effects on RSP/RBP.
      int64_t nrsp = rsp, nrbp = rbp;
      bool writesRsp = false, writesRbp = false;
      if (ins.name == "PUSH64r" || ins.name == "PUSH64i32" || ins.name == "PUSH64i8" || ins.name == "PUSH64rmm" ||
          ins.name == "PUSH64rmr") {
        nrsp = rsp == kUnknown ? kUnknown : rsp - 8;
        writesRsp = true;
        if (ops.size() && isReg(ops[0], RSP)) A_.frameEscapes = true;
        if (ops.size() && isReg(ops[0], RBP) && rbp != kUnknown) A_.frameEscapes = true;
      } else if (ins.name == "POP64r") {
        nrsp = rsp == kUnknown ? kUnknown : rsp + 8;
        writesRsp = true;
        if (ops.size() && ops[0].k == Opnd::Reg && ops[0].r.k == RegRef::Gpr && ops[0].r.idx == RBP) {
          nrbp = kUnknown;
          writesRbp = true;
        }
      } else if (isCall(ins.name) || isRet(ins.name)) {
        // a call leaves RSP balanced; ret ends the path
      } else {
        // generic: explicit register defs and uses of RSP/RBP
        const MCInstrDesc& d = dec_.mii().get(ins.mi.getOpcode());
        unsigned ndefs = d.getNumDefs();
        for (size_t k = 0; k < ops.size(); k++) {
          if (ops[k].k != Opnd::Reg || ops[k].r.k != RegRef::Gpr) continue;
          bool isDef = false;
          // map Opnd index back to MCOperand index: memory refs take 5
          unsigned mcidx = 0;
          for (size_t q = 0; q < k; q++) mcidx += ops[q].k == Opnd::Mem ? 5 : 1;
          isDef = mcidx < ndefs;
          int idx = ops[k].r.idx;
          if (idx != RSP && !(idx == RBP)) continue;
          if (isDef) {
            if (idx == RSP) writesRsp = true;
            else writesRbp = true;
          } else if (!(mcidx < ndefs + 1 && d.getOperandConstraint(mcidx, MCOI::TIED_TO) >= 0)) {
            // a read of RSP (or of a frame-pointer RBP) as data
            if (idx == RSP || rbp != kUnknown) {
              bool selfUpdate = (ins.name.rfind("SUB64ri", 0) == 0 || ins.name.rfind("ADD64ri", 0) == 0);
              bool movToRbp = ins.name == "MOV64rr" && k == 1 && ops[0].k == Opnd::Reg && ops[0].r.idx == RBP;
              bool movFromRbp = ins.name == "MOV64rr" && k == 1 && idx == RBP && ops[0].k == Opnd::Reg &&
                                ops[0].r.idx == RSP;
              if (!selfUpdate && !movToRbp && !movFromRbp) A_.frameEscapes = true;
            }
          }
        }
        if (writesRsp) {
          if ((ins.name == "SUB64ri8" || ins.name == "SUB64ri32" || ins.name == "SUB64ri") && isReg(ops[0], RSP))
            nrsp = rsp == kUnknown ? kUnknown : rsp - ops[2].imm;
          else if ((ins.name == "ADD64ri8" || ins.name == "ADD64ri32" || ins.name == "ADD64ri") && isReg(ops[0], RSP))
            nrsp = rsp == kUnknown ? kUnknown : rsp + ops[2].imm;
          else if (ins.name == "LEA64r" && isReg(ops[0], RSP)) {
            MemRef m = memRef(ins, ops[1].mi);
            if (m.base.k == RegRef::Gpr && m.index.k == RegRef::None && m.base.idx == RSP && rsp != kUnknown)
              nrsp = rsp + m.disp;
            else if (m.base.k == RegRef::Gpr && m.index.k == RegRef::None && m.base.idx == RBP && rbp != kUnknown)
              nrsp = rbp + m.disp;
            else nrsp = kUnknown;
          } else if (ins.name == "MOV64rr" && isReg(ops[0], RSP) && isReg(ops[1], RBP))
            nrsp = rbp;
          else nrsp = kUnknown;
        }
        if (writesRbp) {
          if (ins.name == "MOV64rr" && isReg(ops[0], RBP) && isReg(ops[1], RSP)) nrbp = rsp;
          else if (ins.name == "LEA64r" && isReg(ops[0], RBP)) {
            MemRef m = memRef(ins, ops[1].mi);
            nrbp = (m.base.k == RegRef::Gpr && m.base.idx == RSP && m.index.k == RegRef::None && rsp != kUnknown)
                       ? rsp + m.disp
                       : kUnknown;
          } else nrbp = kUnknown;
        }
      }
      if (nrsp == kUnknown) {
        A_.fail = "RSP is not statically known at " + std::to_string(a);
        return false;
      }
      if (nrsp < A_.minRsp) A_.minRsp = nrsp;
      // frame extents of static accesses
      for (auto& o : ops)
        if (o.k == Opnd::Mem) {
          MemRef m = memRef(ins, o.mi);
          int64_t base = kUnknown;
          if (m.base.k == RegRef::Gpr && m.base.idx == RSP) base = rsp;
          if (m.base.k == RegRef::Gpr && m.base.idx == RBP && rbp != kUnknown) base = rbp;
          if (base != kUnknown && m.index.k == RegRef::None && mn.rfind("LEA", 0) != 0) {
            int64_t lo = base + m.disp, hi = lo + 16;  // conservative width
            if (lo < A_.minRsp) A_.minRsp = lo;
            if (lo < 0 && hi > 0 && lo + 8 > 0) A_.straddle = true;
          }
        }
      if (isRet(ins.name) && rsp != 0) {
        A_.fail = "unbalanced stack at ret";
        return false;
      }
      rsp = nrsp;
      rbp = nrbp;
    }
    const Block& blk = A_.blocks[b];
    for (uint64_t s : blk.succs) {
      if (leftToFex) break;  // what follows runs in FEX
      if (!A_.blocks.count(s)) continue;
      auto it = in.find(s);
      if (it == in.end()) {
        in[s] = {rsp, rbp};
        work.push_back(s);
      } else if (it->second.first != rsp) {
        A_.fail = "RSP differs between paths";
        return false;
      } else if (it->second.second != rbp && it->second.second != kUnknown) {
        it->second.second = kUnknown;
        work.push_back(s);
      }
    }
  }
  return true;
}

// Boolean liveness of the status flags over the guest CFG (including code after deopt points, which FEX runs).
// An instruction kills the flags if it writes all six without reading them; instructions that read EFLAGS (per
// LLVM's implicit-use lists) use them; partial writers (INC/DEC, shifts by CL, BT, BSF/BSR, ...) and instructions we
// know nothing about pass liveness through. Calls, returns, tail jumps and indirect jumps end the flags' lifetime:
// the Windows x64 ABI does not preserve them across calls and compilers never keep them live there.
//
// Results: (1) the flags must be dead at the entry (the entry thunk does not carry them in); (2) each deopt point is
// classified: flags dead -> the fast exit (dispatcher entry, which does not carry PF/AF), flags live -> the precise
// exit (full x64 CONTEXT including EFLAGS).
bool FnLifter::flagsLiveness() {
  auto kills = [&](const Insn& in) {
    auto [mn, form] = splitName(in.name);
    std::string op;
    int bits;
    if (isCall(in.name) || isRet(in.name) || isIndirectBranch(in.name)) return true;
    if (A_.deoptWhy.count(in.addr) && A_.deoptWhy[in.addr] == "tail-jmp") return true;
    if (gprMnemonic(mn, op, bits))
      for (const char* k : {"ADD", "SUB", "AND", "OR", "XOR", "CMP", "TEST", "NEG", "IMUL", "MUL", "DIV", "IDIV",
                            "POPCNT", "TZCNT", "LZCNT", "XADD", "CMPXCHG", "LCMPXCHG"})
        if (op == k) return true;
    if ((mn.rfind("SHL", 0) == 0 || mn.rfind("SHR", 0) == 0 || mn.rfind("SAR", 0) == 0) &&
        (form == "ri" || form == "r1" || form == "mi" || form == "m1")) {
      auto ops = operands(in);
      std::string o2;
      int b2 = 64;
      gprMnemonic(mn, o2, b2);
      return form[1] == '1' || (ops.back().imm & (b2 == 64 ? 63 : 31)) != 0;
    }
    for (const char* k : {"UCOMISD", "COMISD", "UCOMISS", "COMISS"})
      if (mn == k) return true;
    return false;
  };
  auto uses = [&](const Insn& in) {
    if (isCall(in.name) || isRet(in.name)) return false;
    const MCInstrDesc& d = dec_.mii().get(in.mi.getOpcode());
    for (MCPhysReg r : d.implicit_uses())
      if (dec_.regName(r) == "EFLAGS") return !kills(in) || mnemonicReadsCarry(in.name);
    return false;
  };
  std::map<uint64_t, bool> liveIn;
  bool changed = true;
  while (changed) {
    changed = false;
    for (auto it = A_.blocks.rbegin(); it != A_.blocks.rend(); ++it) {
      const Block& b = it->second;
      bool live = false;
      for (uint64_t s : b.succs) live = live || liveIn[s];
      for (auto r = b.insns.rbegin(); r != b.insns.rend(); ++r) {
        const Insn& in = A_.insns[*r];
        if (kills(in)) live = false;
        if (uses(in)) live = true;
      }
      if (liveIn[b.start] != live) {
        liveIn[b.start] = live;
        changed = true;
      }
    }
  }
  if (liveIn[res_.rva]) {
    A_.fail = "status flags are read before being written";
    return false;
  }
  for (auto& [start, b] : A_.blocks) {
    bool live = false;
    for (uint64_t s : b.succs) live = live || liveIn[s];
    for (auto r = b.insns.rbegin(); r != b.insns.rend(); ++r) {
      const Insn& in = A_.insns[*r];
      if (kills(in)) live = false;
      if (uses(in)) live = true;
      if (live) A_.flagsLiveBefore.insert(*r);
    }
  }
  return true;
}

// Guest GPR liveness at the entry. Register effects come from the MC operand lists and implicit operands; partial
// (8/16-bit) writes are read-modify-write; calls, returns and tail jumps follow the Windows x64 ABI; anything that
// leaves to unknown code (indirect branches, traps) uses every register.
bool FnLifter::gprLiveness() {
  constexpr uint32_t kAll = 0xffff;
  constexpr uint32_t kArgs = (1u << RCX) | (1u << RDX) | (1u << R8) | (1u << R9) | (1u << RSP);
  constexpr uint32_t kSaved = (1u << RBX) | (1u << RBP) | (1u << RDI) | (1u << RSI) | (1u << R12) | (1u << R13) |
                              (1u << R14) | (1u << R15) | (1u << RSP);
  constexpr uint32_t kVolatile = (1u << RAX) | (1u << RCX) | (1u << RDX) | (1u << R8) | (1u << R9) | (1u << R10) |
                                 (1u << R11);
  auto effects = [&](const Insn& in, uint32_t& use, uint32_t& def) {
    use = def = 0;
    const std::string& n = in.name;
    if (isCall(n)) {
      use = kArgs;
      def = kVolatile;
      return;
    }
    if (isRet(n)) {
      use = kSaved | (1u << RAX);
      return;
    }
    if (A_.deoptWhy.count(in.addr) && A_.deoptWhy[in.addr] == "tail-jmp") {
      use = kArgs | kSaved;
      return;
    }
    if (isIndirectBranch(n) || n == "INT3" || n == "TRAP" || n == "UD2" || n == "HLT") {
      use = kAll;
      return;
    }
    auto addReg = [&](unsigned reg, bool isDef) {
      RegRef r = regRef(dec_.regName(reg));
      if (r.k != RegRef::Gpr) return;
      uint32_t m = 1u << r.idx;
      if (!isDef) use |= m;
      else {
        def |= m;
        if (r.bits < 32) use |= m;  // partial write keeps the rest
      }
    };
    const MCInstrDesc& d = dec_.mii().get(in.mi.getOpcode());
    unsigned ndefs = d.getNumDefs();
    for (unsigned i = 0; i < in.mi.getNumOperands(); i++) {
      const MCOperand& op = in.mi.getOperand(i);
      if (!op.isReg() || !op.getReg()) continue;
      bool isDef = i < ndefs;
      bool tied = i < d.getNumOperands() && d.getOperandConstraint(i, MCOI::TIED_TO) >= 0;
      addReg(op.getReg(), isDef && !tied);
      if (tied) addReg(op.getReg(), false);
    }
    for (MCPhysReg r : d.implicit_uses()) addReg(r, false);
    for (MCPhysReg r : d.implicit_defs()) addReg(r, true);
    // xor r,r / sub r,r: the result does not depend on r
    if ((n == "XOR32rr" || n == "XOR64rr" || n == "SUB32rr" || n == "SUB64rr") &&
        in.mi.getOperand(1).getReg() == in.mi.getOperand(2).getReg())
      use &= ~def;
  };
  std::map<uint64_t, uint32_t> liveIn;
  bool changed = true;
  while (changed) {
    changed = false;
    for (auto it = A_.blocks.rbegin(); it != A_.blocks.rend(); ++it) {
      const Block& b = it->second;
      uint32_t live = 0;
      for (uint64_t s : b.succs) live |= liveIn[s];
      for (auto r = b.insns.rbegin(); r != b.insns.rend(); ++r) {
        uint32_t use, def;
        effects(A_.insns[*r], use, def);
        live = (live & ~def) | use;
      }
      if (liveIn[b.start] != live) {
        liveIn[b.start] = live;
        changed = true;
      }
    }
  }
  res_.entryLiveGprs = liveIn[res_.rva] & ~(1u << RSP);
  if (res_.entryLiveGprs & (1u << R10)) {
    A_.fail = "R10 is read before written (the ARM64EC entry path clobbers it)";
    return false;
  }
  return true;
}

// ------------------------------------------------------------------------------------------------ supported set
static const std::set<std::string>& supportedSet() {
  static std::set<std::string> s;
  if (!s.empty()) return s;
  // GPR ALU in every form
  for (const char* op : {"ADD", "SUB", "AND", "OR", "XOR", "CMP", "ADC", "SBB", "TEST", "MOV"})
    for (const char* b : {"8", "16", "32", "64"})
      for (const char* f : {"rr", "rm", "mr", "ri", "mi", "ri8", "mi8", "ri32", "mi32", "i8", "i16", "i32", "rr_REV",
                            "ri_alt", "mi_alt"})
        s.insert(std::string(op) + b + f);
  for (const char* op : {"INC", "DEC", "NEG", "NOT"})
    for (const char* b : {"8", "16", "32", "64"})
      for (const char* f : {"r", "m"}) s.insert(std::string(op) + b + f);
  for (const char* op : {"SHL", "SHR", "SAR", "ROL", "ROR"})
    for (const char* b : {"8", "16", "32", "64"})
      for (const char* f : {"ri", "rCL", "r1", "mi", "mCL", "m1"}) s.insert(std::string(op) + b + f);
  for (const char* b : {"16", "32", "64"}) {
    std::string B = b;
    for (const char* f : {"rr", "rm", "rri", "rri8", "rmi", "rmi8", "rri32", "rmi32"}) s.insert("IMUL" + B + f);
    for (const char* f : {"rr", "rm"}) {
      s.insert("MOVSX" + B + f + "8");
      s.insert("MOVZX" + B + f + "8");
      s.insert("BSF" + B + f);
      s.insert("BSR" + B + f);
      s.insert("TZCNT" + B + f);
      s.insert("LZCNT" + B + f);
      s.insert("POPCNT" + B + f);
    }
    for (int cc = 0; cc < 1; cc++) {
      s.insert("CMOV" + B + "rr");
      s.insert("CMOV" + B + "rm");
    }
    s.insert("BT" + B + "ri8");
    s.insert("BT" + B + "rr");
  }
  for (const char* x : {"MOVSX32rr16", "MOVSX32rm16", "MOVSX64rr16", "MOVSX64rm16", "MOVSX64rr32", "MOVSX64rm32",
                        "MOVZX32rr16", "MOVZX32rm16", "MOVSX16rr8", "MOVZX16rr8", "LEA64r", "LEA32r", "LEA64_32r",
                        "MOV64ri32", "MOV64ri", "MOV32ri64", "CQO", "CDQ", "CWD", "CDQE", "CWDE", "CBW", "MUL32r",
                        "MUL64r", "IMUL32r", "IMUL64r", "DIV32r", "DIV64r", "IDIV32r", "IDIV64r", "MUL32m", "MUL64m",
                        "DIV32m", "DIV64m", "IDIV32m", "IDIV64m", "PUSH64r", "POP64r", "PUSH64i8", "PUSH64i32",
                        "SETCCr", "SETCCm", "JCC_1", "JCC_2", "JCC_4", "JMP_1", "JMP_2", "JMP_4", "RET64",
                        "CALL64pcrel32", "NOOP", "NOOPW", "NOOPL", "NOOPQ", "XCHG32rm", "XCHG64rm", "XCHG8rm",
                        "XCHG16rm", "XCHG32rr", "XCHG64rr", "XCHG64ar", "XCHG32ar", "XADD32rm", "XADD64rm",
                        "LCMPXCHG32", "LCMPXCHG64", "CMPXCHG32rm", "CMPXCHG64rm", "MFENCE", "LFENCE", "SFENCE",
                        "PAUSE", "BSWAP32r", "BSWAP64r", "CLD", "LOCK_PREFIX", "REP_PREFIX"})
    s.insert(x);
  // SSE / SSE2 subset
  for (const char* p : {"ADD", "SUB", "MUL", "DIV", "MIN", "MAX", "SQRT"})
    for (const char* t : {"SD", "SS", "PD", "PS"})
      for (const char* f : {"rr", "rm"}) s.insert(std::string(p) + t + f);
  for (const char* p : {"AND", "ANDN", "OR", "XOR"})
    for (const char* t : {"PD", "PS"})
      for (const char* f : {"rr", "rm"}) s.insert(std::string(p) + t + f);
  for (const char* x :
       {"MOVSDrm", "MOVSDmr", "MOVSDrr", "MOVSSrm", "MOVSSmr", "MOVSSrr", "MOVAPDrr", "MOVAPDrm", "MOVAPDmr",
        "MOVAPSrr", "MOVAPSrm", "MOVAPSmr", "MOVUPDrr", "MOVUPDrm", "MOVUPDmr", "MOVUPSrr", "MOVUPSrm", "MOVUPSmr",
        "MOVDQArr", "MOVDQArm", "MOVDQAmr", "MOVDQUrr", "MOVDQUrm", "MOVDQUmr", "MOV64toPQIrr", "MOVPQIto64rr",
        "MOV64toSDrr", "MOVSDto64rr", "MOVDI2PDIrr", "MOVDI2PDIrm", "MOVPDI2DIrr", "MOVPDI2DImr", "MOVQI2PQIrm",
        "MOVPQI2QImr", "MOVZPQILo2PQIrr", "MOVHPDrm", "MOVHPDmr", "MOVLPDrm", "MOVLPDmr", "MOVHPSrm", "MOVHPSmr",
        "MOVLPSrm", "MOVLPSmr", "MOVLHPSrr", "MOVHLPSrr", "UNPCKLPDrr", "UNPCKLPDrm", "UNPCKHPDrr", "UNPCKHPDrm",
        "UNPCKLPSrr", "UNPCKLPSrm", "UNPCKHPSrr", "UNPCKHPSrm", "SHUFPDrri", "SHUFPDrmi", "SHUFPSrri", "SHUFPSrmi",
        "UCOMISDrr", "UCOMISDrm", "COMISDrr", "COMISDrm", "UCOMISSrr", "UCOMISSrm", "COMISSrr", "COMISSrm",
        "CVTSI2SDrr", "CVTSI2SDrm", "CVTSI642SDrr", "CVTSI642SDrm", "CVTSI2SSrr", "CVTSI2SSrm", "CVTSI642SSrr",
        "CVTSI642SSrm", "CVTTSD2SIrr", "CVTTSD2SI64rr", "CVTTSS2SIrr", "CVTTSS2SI64rr", "CVTSD2SSrr", "CVTSD2SSrm",
        "CVTSS2SDrr", "CVTSS2SDrm", "CVTDQ2PDrr", "CVTPS2PDrr", "CVTPD2PSrr", "CVTDQ2PSrr", "CVTTPS2DQrr",
        "CVTTPD2DQrr", "PXORrr", "PXORrm", "PANDrr", "PANDrm", "PANDNrr", "PANDNrm", "PORrr", "PORrm", "PADDDrr",
        "PADDDrm", "PADDQrr", "PADDQrm", "PSUBDrr", "PSUBDrm", "PSUBQrr", "PSUBQrm", "PSHUFDri", "PSHUFDmi",
        "PSLLDri", "PSRLDri", "PSRADri", "PSLLQri", "PSRLQri", "PSLLDQri", "PSRLDQri", "PUNPCKLDQrr",
        "PUNPCKLQDQrr", "PUNPCKHQDQrr", "PUNPCKHDQrr", "PCMPEQDrr", "PCMPEQBrr", "PMOVMSKBrr", "MOVMSKPDrr",
        "MOVMSKPSrr", "CMPSDrri", "CMPSDrmi", "CMPPDrri", "CMPPDrmi", "CMPSSrri", "CMPPSrri", "MOVDDUPrr",
        "MOVDDUPrm", "PMULUDQrr", "SQRTSDr", "SQRTSDm"})
    s.insert(x);
  return s;
}

static bool supported(const std::string& name) {
  if (supportedSet().count(name)) return true;
  // forms the MC layer names with suffixes we strip
  auto [mn, form] = splitName(name);
  return supportedSet().count(mn + form) > 0;
}

// ------------------------------------------------------------------------------------------------ emission helpers
Value* FnLifter::readReg(const RegRef& r) {
  if (r.k != RegRef::Gpr) return nullptr;
  Value* v = gpr(r.idx);
  if (r.hi8) return B_.CreateTrunc(B_.CreateLShr(v, 8), i8());
  if (r.bits == 64) return v;
  return B_.CreateTrunc(v, iN(r.bits));
}

void FnLifter::writeReg(const RegRef& r, Value* v) {
  if (r.bits == 64) {
    setGpr(r.idx, v);
  } else if (r.bits == 32) {
    setGpr(r.idx, B_.CreateZExt(v, i64()));  // 32-bit writes zero the upper half
  } else {
    Value* old = gpr(r.idx);
    unsigned sh = r.hi8 ? 8 : 0;
    uint64_t mask = (r.bits == 16 ? 0xffffull : 0xffull) << sh;
    Value* nv = B_.CreateShl(B_.CreateZExt(v, i64()), sh);
    setGpr(r.idx, B_.CreateOr(B_.CreateAnd(old, c64(~mask)), nv));
  }
}

Value* FnLifter::parity(Value* r) {
  Value* lo = B_.CreateTrunc(r, i8());
  Function* pop = Intrinsic::getOrInsertDeclaration(&m_, Intrinsic::ctpop, {i8()});
  Value* c = B_.CreateCall(pop, {lo});
  return B_.CreateICmpEQ(B_.CreateAnd(c, ConstantInt::get(i8(), 1)), ConstantInt::get(i8(), 0));
}

void FnLifter::flagsSZP(Value* r) {
  setFlag(FZF, B_.CreateICmpEQ(r, ConstantInt::get(r->getType(), 0)));
  setFlag(FSF, B_.CreateICmpSLT(r, ConstantInt::get(r->getType(), 0)));
  setFlag(FPF, parity(r));
}

void FnLifter::flagsLogic(Value* r) {
  setFlag(FCF, B_.getFalse());
  setFlag(FOF, B_.getFalse());
  setFlag(FAF, B_.getFalse());  // undefined after logic ops; 0 is one valid choice
  flagsSZP(r);
  if (opt_.lazyFlags) setLazy(LazyLogic, r, r, r);
}

void FnLifter::flagsAdd(Value* a, Value* b, Value* r, Value* cin) {
  Value* cf = B_.CreateICmpULT(r, a);
  if (cin) cf = B_.CreateOr(cf, B_.CreateAnd(cin, B_.CreateICmpEQ(r, a)));
  setFlag(FCF, cf);
  Value* of = B_.CreateICmpSLT(B_.CreateAnd(B_.CreateXor(a, r), B_.CreateXor(b, r)), ConstantInt::get(r->getType(), 0));
  setFlag(FOF, of);
  Value* af = B_.CreateAnd(B_.CreateLShr(B_.CreateXor(B_.CreateXor(a, b), r), 4), ConstantInt::get(r->getType(), 1));
  setFlag(FAF, B_.CreateTrunc(af, i1()));
  flagsSZP(r);
  if (opt_.lazyFlags) setLazy(LazyZS, a, b, r);
}

void FnLifter::flagsSub(Value* a, Value* b, Value* r, Value* bin) {
  Value* cf = B_.CreateICmpULT(a, b);
  if (bin) cf = B_.CreateOr(cf, B_.CreateAnd(bin, B_.CreateICmpEQ(a, b)));
  setFlag(FCF, cf);
  Value* of = B_.CreateICmpSLT(B_.CreateAnd(B_.CreateXor(a, b), B_.CreateXor(a, r)), ConstantInt::get(r->getType(), 0));
  setFlag(FOF, of);
  Value* af = B_.CreateAnd(B_.CreateLShr(B_.CreateXor(B_.CreateXor(a, b), r), 4), ConstantInt::get(r->getType(), 1));
  setFlag(FAF, B_.CreateTrunc(af, i1()));
  flagsSZP(r);
  if (opt_.lazyFlags) setLazy(bin ? LazyZS : LazySub, a, b, r);
}

Value* FnLifter::lazyCond(int cc) {
  if (lazy_.kind == LazyNone || lazy_.bb != B_.GetInsertBlock()) return nullptr;
  Value *a = lazy_.a, *b = lazy_.b, *r = lazy_.r;
  Value* z = ConstantInt::get(r->getType(), 0);
  switch (cc) {
    case 4: return B_.CreateICmpEQ(r, z);
    case 5: return B_.CreateICmpNE(r, z);
    case 8: return B_.CreateICmpSLT(r, z);
    case 9: return B_.CreateICmpSGE(r, z);
  }
  if (lazy_.kind == LazySub) switch (cc) {
      case 2: return B_.CreateICmpULT(a, b);
      case 3: return B_.CreateICmpUGE(a, b);
      case 6: return B_.CreateICmpULE(a, b);
      case 7: return B_.CreateICmpUGT(a, b);
      case 12: return B_.CreateICmpSLT(a, b);
      case 13: return B_.CreateICmpSGE(a, b);
      case 14: return B_.CreateICmpSLE(a, b);
      case 15: return B_.CreateICmpSGT(a, b);
    }
  if (lazy_.kind == LazyLogic) switch (cc) {
      case 0: case 2: return B_.getFalse();
      case 1: case 3: return B_.getTrue();
      case 6: return B_.CreateICmpEQ(r, z);
      case 7: return B_.CreateICmpNE(r, z);
      case 12: return B_.CreateICmpSLT(r, z);
      case 13: return B_.CreateICmpSGE(r, z);
      case 14: return B_.CreateICmpSLE(r, z);
      case 15: return B_.CreateICmpSGT(r, z);
    }
  return nullptr;
}

Value* FnLifter::cond(int cc) {
  if (Value* v = lazyCond(cc)) return v;
  switch (cc) {
    case 0: return flag(FOF);
    case 1: return B_.CreateNot(flag(FOF));
    case 2: return flag(FCF);
    case 3: return B_.CreateNot(flag(FCF));
    case 4: return flag(FZF);
    case 5: return B_.CreateNot(flag(FZF));
    case 6: return B_.CreateOr(flag(FCF), flag(FZF));
    case 7: return B_.CreateNot(B_.CreateOr(flag(FCF), flag(FZF)));
    case 8: return flag(FSF);
    case 9: return B_.CreateNot(flag(FSF));
    case 10: return flag(FPF);
    case 11: return B_.CreateNot(flag(FPF));
    case 12: return B_.CreateXor(flag(FSF), flag(FOF));
    case 13: return B_.CreateNot(B_.CreateXor(flag(FSF), flag(FOF)));
    case 14: return B_.CreateOr(flag(FZF), B_.CreateXor(flag(FSF), flag(FOF)));
    default: return B_.CreateAnd(B_.CreateNot(flag(FZF)), B_.CreateNot(B_.CreateXor(flag(FSF), flag(FOF))));
  }
}

bool FnLifter::stackAddr(const Insn& in, int64_t delta, Addr& a) {
  int64_t off = A_.rspOff[in.addr] + delta;
  if (promote_ && off < 0 && off + 8 > 0) frameViolation_ = true;
  if (promote_ && off < 0) {
    a.frame = true;
    a.v = B_.CreateConstInBoundsGEP1_64(i8(), frame_, (uint64_t)(off + frameSize_));
    return true;
  }
  a.plain = true;
  a.v = B_.CreateAdd(rspEntry_, c64((uint64_t)off));
  return true;
}

bool FnLifter::address(const Insn& in, unsigned mi, unsigned size, Addr& a, bool vector) {
  MemRef m = memRef(in, mi);
  if (m.seg.k == RegRef::Seg) return false;  // FS/GS (TEB) accesses: not handled here
  if (m.base.k == RegRef::Rip) {
    uint64_t rva = in.addr + in.len + m.disp;
    a.rva = (uint32_t)rva;
    a.align = rva ? std::min<unsigned>(4096, 1u << __builtin_ctzll(rva)) : 4096;  // image base: 64 KiB aligned
    if (opt_.foldReadOnly && pe_.isReadOnlyData((uint32_t)rva, size ? size : 1)) a.constRO = true;
    a.v = B_.CreateAdd(imageBase(), c64(rva));
    a.plain = vector;
    return true;
  }
  if (m.base.k == RegRef::Other || m.index.k == RegRef::Other) return false;
  bool rspBase = m.base.k == RegRef::Gpr && m.base.idx == RSP;
  bool rbpFrame = m.base.k == RegRef::Gpr && m.base.idx == RBP && A_.rbpOff[in.addr] != kUnknown;
  if ((rspBase || rbpFrame) && m.index.k == RegRef::None) {
    int64_t off = (rspBase ? A_.rspOff[in.addr] : A_.rbpOff[in.addr]) + m.disp;
    if (promote_ && off < 0 && off + (int64_t)(size ? size : 1) > 0) frameViolation_ = true;
    if (promote_ && off < -frameSize_) frameViolation_ = true;
    if (promote_ && off < 0) {
      a.frame = true;
      a.v = B_.CreateConstInBoundsGEP1_64(i8(), frame_, (uint64_t)(off + frameSize_));
      return true;
    }
    a.plain = true;
    a.v = B_.CreateAdd(rspEntry_, c64((uint64_t)off));
    return true;
  }
  Value* v = nullptr;
  if (m.base.k == RegRef::Gpr) v = readReg(m.base);
  if (m.base.k == RegRef::Gpr && m.base.bits == 32) v = B_.CreateZExt(v, i64());
  if (m.index.k == RegRef::Gpr) {
    Value* ix = readReg(m.index);
    if (m.index.bits == 32) ix = B_.CreateZExt(ix, i64());
    ix = B_.CreateMul(ix, c64((uint64_t)m.scale));
    v = v ? B_.CreateAdd(v, ix) : ix;
  }
  if (!v) v = c64(0);
  if (m.disp) v = B_.CreateAdd(v, c64((uint64_t)m.disp));
  // FEX treats any RSP-based access as thread-private (non-TSO); match it.
  a.plain = vector || rspBase || (m.index.k == RegRef::Gpr && m.index.idx == RSP);
  a.v = v;
  return true;
}

// Loads and stores of guest memory. A promoted frame slot is ordinary IR memory (SROA turns it into SSA); folded
// read-only data becomes a constant; everything else is volatile, so LLVM neither removes, merges, nor reorders guest
// accesses relative to each other. Shared GPR accesses get TSO ordering exactly as FEX gives it: LDAPR/STLR when
// aligned, otherwise a plain access with FEX's half-barrier (load; dmb ishld / dmb ish; store). Alignment is used only
// when proven (RIP-relative addresses: the image base is 64 KiB aligned); otherwise it is tested at run time.
Value* FnLifter::load(const Addr& a, unsigned bytes, bool vector) {
  Type* t = iN(bytes * 8);
  if (a.constRO) {
    std::vector<uint8_t> buf(bytes);
    pe_.read(a.rva, buf.data(), bytes);
    APInt v(bytes * 8, 0);
    for (unsigned i = 0; i < bytes; i++) v |= APInt(bytes * 8, buf[i]) << (8 * i);
    res_.foldedConsts.push_back({a.rva, bytes});
    return ConstantInt::get(t, v);
  }
  if (a.frame) {
    LoadInst* l = B_.CreateLoad(t, a.v);
    l->setAlignment(Align(1));
    return l;
  }
  Value* p = B_.CreateIntToPtr(a.v, PointerType::getUnqual(ctx_));
  bool tso = opt_.tso && !a.plain && !vector && bytes <= 8;
  if (!tso) {
    LoadInst* l = B_.CreateLoad(t, p, /*isVolatile=*/true);
    l->setAlignment(Align(1));
    if (vector && opt_.vectorTSO) B_.CreateFence(AtomicOrdering::Acquire);
    return l;
  }
  auto acquire = [&]() {
    LoadInst* l = B_.CreateLoad(t, p, /*isVolatile=*/true);
    l->setAlignment(Align(bytes));
    l->setAtomic(AtomicOrdering::Acquire);
    return l;
  };
  if (a.align >= bytes) return acquire();
  Value* mis = B_.CreateICmpNE(B_.CreateAnd(a.v, c64(bytes - 1)), c64(0));
  BasicBlock* bA = BasicBlock::Create(ctx_, "ld_aligned", F_);
  BasicBlock* bM = BasicBlock::Create(ctx_, "ld_misaligned", F_);
  BasicBlock* bJ = BasicBlock::Create(ctx_, "ld_join", F_);
  B_.CreateCondBr(mis, bM, bA);
  B_.SetInsertPoint(bA);
  Value* va = acquire();
  B_.CreateBr(bJ);
  B_.SetInsertPoint(bM);
  LoadInst* vm = B_.CreateLoad(t, p, /*isVolatile=*/true);
  vm->setAlignment(Align(1));
  B_.CreateFence(AtomicOrdering::Acquire);  // dmb ishld
  B_.CreateBr(bJ);
  B_.SetInsertPoint(bJ);
  PHINode* phi = B_.CreatePHI(t, 2);
  phi->addIncoming(va, bA);
  phi->addIncoming(vm, bM);
  return phi;
}

void FnLifter::store(const Addr& a, Value* v, unsigned bytes, bool vector) {
  v = B_.CreateBitCast(v, iN(bytes * 8));
  if (a.frame) {
    B_.CreateStore(v, a.v)->setAlignment(Align(1));
    return;
  }
  Value* p = B_.CreateIntToPtr(a.v, PointerType::getUnqual(ctx_));
  bool tso = opt_.tso && !a.plain && !vector && bytes <= 8;
  if (!tso) {
    if (vector && opt_.vectorTSO) B_.CreateFence(AtomicOrdering::Release);
    B_.CreateStore(v, p, /*isVolatile=*/true)->setAlignment(Align(1));
    return;
  }
  auto release = [&]() {
    StoreInst* s = B_.CreateStore(v, p, /*isVolatile=*/true);
    s->setAlignment(Align(bytes));
    s->setAtomic(AtomicOrdering::Release);
  };
  if (a.align >= bytes) {
    release();
    return;
  }
  Value* mis = B_.CreateICmpNE(B_.CreateAnd(a.v, c64(bytes - 1)), c64(0));
  BasicBlock* bA = BasicBlock::Create(ctx_, "st_aligned", F_);
  BasicBlock* bM = BasicBlock::Create(ctx_, "st_misaligned", F_);
  BasicBlock* bJ = BasicBlock::Create(ctx_, "st_join", F_);
  B_.CreateCondBr(mis, bM, bA);
  B_.SetInsertPoint(bA);
  release();
  B_.CreateBr(bJ);
  B_.SetInsertPoint(bM);
  B_.CreateFence(AtomicOrdering::Release);  // dmb ish
  B_.CreateStore(v, p, /*isVolatile=*/true)->setAlignment(Align(1));
  B_.CreateBr(bJ);
  B_.SetInsertPoint(bJ);
}

// Leaves to FEX at `in` unless the address is aligned to `bytes` (split locks; SSE operands that must be aligned).
// Must be called before the instruction has any effect.
bool FnLifter::checkAligned(const Insn& in, const Addr& a, unsigned bytes) {
  if (a.frame || a.constRO || a.align >= bytes) return true;
  Value* mis = B_.CreateICmpNE(B_.CreateAnd(a.v, c64(bytes - 1)), c64(0));
  BasicBlock* ok = BasicBlock::Create(ctx_, "aligned", F_);
  BasicBlock* bad = BasicBlock::Create(ctx_, "misaligned_deopt", F_);
  B_.CreateCondBr(mis, bad, ok);
  B_.SetInsertPoint(bad);
  emitDeopt(in.addr);
  B_.SetInsertPoint(ok);
  return true;
}

Value* FnLifter::atomicRMW(const Insn& in, const Addr& a, AtomicRMWInst::BinOp op, Value* v, unsigned bits) {
  if (a.frame) {  // a promoted frame is private to this activation
    Value* old = B_.CreateLoad(iN(bits), a.v);
    Value* nv = op == AtomicRMWInst::Xchg  ? v
                : op == AtomicRMWInst::Add ? B_.CreateAdd(old, v)
                : op == AtomicRMWInst::Sub ? B_.CreateSub(old, v)
                : op == AtomicRMWInst::And ? B_.CreateAnd(old, v)
                : op == AtomicRMWInst::Or  ? B_.CreateOr(old, v)
                                           : B_.CreateXor(old, v);
    B_.CreateStore(nv, a.v);
    return old;
  }
  checkAligned(in, a, bits / 8);
  Value* p = B_.CreateIntToPtr(a.v, PointerType::getUnqual(ctx_));
  AtomicRMWInst* r = B_.CreateAtomicRMW(op, p, v, MaybeAlign(bits / 8), AtomicOrdering::SequentiallyConsistent);
  r->setVolatile(true);
  return r;
}

// FP arithmetic that may produce a NaN, as inline asm with the guest's operand order. Under FPCR.AH=1 the AArch64
// instruction then returns the same bits as the x86 one (and as FEX, which emits the same instruction).
Value* FnLifter::fpAsm(const char* tmpl, Type* rt, std::initializer_list<Value*> args) {
  std::vector<Type*> ts;
  std::string cons = "=w";
  for (Value* v : args) {
    ts.push_back(v->getType());
    cons += ",w";
  }
  InlineAsm* ia = InlineAsm::get(FunctionType::get(rt, ts, false), tmpl, cons, /*hasSideEffects=*/false);
  return B_.CreateCall(ia, std::vector<Value*>(args));
}

Value* FnLifter::fpBin(const std::string& op, Value* a, Value* b) {
  Type* t = a->getType();
  if (!opt_.fpStrict) {
    if (op == "ADD") return B_.CreateFAdd(a, b);
    if (op == "SUB") return B_.CreateFSub(a, b);
    if (op == "MUL") return B_.CreateFMul(a, b);
    return B_.CreateFDiv(a, b);
  }
  std::string mn = op == "ADD" ? "fadd" : op == "SUB" ? "fsub" : op == "MUL" ? "fmul" : "fdiv";
  std::string tmpl;
  if (t->isDoubleTy()) tmpl = mn + " ${0:d}, ${1:d}, ${2:d}";
  else if (t->isFloatTy()) tmpl = mn + " ${0:s}, ${1:s}, ${2:s}";
  else if (t == v2f64()) tmpl = mn + " ${0}.2d, ${1}.2d, ${2}.2d";
  else tmpl = mn + " ${0}.4s, ${1}.4s, ${2}.4s";
  return fpAsm(tmpl.c_str(), t, {a, b});
}

Value* FnLifter::readOpnd(const Insn& in, const Opnd& o, unsigned bits, bool vector) {
  if (o.k == Opnd::Imm) return cN(bits, (uint64_t)o.imm);
  if (o.k == Opnd::Reg) {
    if (o.r.k == RegRef::Gpr) {
      Value* v = readReg(o.r);
      if (o.r.bits != bits) v = B_.CreateZExtOrTrunc(v, iN(bits));
      return v;
    }
    if (o.r.k == RegRef::Xmm) return B_.CreateTrunc(xmm(o.r.idx), iN(bits));
    return nullptr;
  }
  Addr a;
  if (!address(in, o.mi, bits / 8, a, vector)) return nullptr;
  return load(a, bits / 8, vector);
}

bool FnLifter::writeOpnd(const Insn& in, const Opnd& o, Value* v, unsigned bits) {
  if (o.k == Opnd::Reg && o.r.k == RegRef::Gpr) {
    writeReg(o.r, v);
    return true;
  }
  if (o.k == Opnd::Mem) {
    Addr a;
    if (!address(in, o.mi, bits / 8, a, false)) return false;
    store(a, v, bits / 8, false);
    return true;
  }
  return false;
}

void FnLifter::flushState(Value* base) {
  bool exit = !base;
  if (!base) base = st_;
  for (int i = 0; i < 16; i++) {
    StoreInst* g = B_.CreateStore(gpr(i), B_.CreateConstGEP1_64(i8(), base, 8 * i));
    StoreInst* s = B_.CreateStore(xmm(i), B_.CreateConstGEP1_64(i8(), base, 160 + 16 * i));
    s->setAlignment(Align(16));
    if (exit) exitStores_.push_back({g, i}), exitStores_.push_back({s, 16 + i});
  }
}

void FnLifter::reloadState(Value* base) {
  for (int i = 0; i < 16; i++) {
    setGpr(i, B_.CreateLoad(i64(), B_.CreateConstGEP1_64(i8(), base, 8 * i)));
    LoadInst* l = B_.CreateLoad(i128(), B_.CreateConstGEP1_64(i8(), base, 160 + 16 * i));
    l->setAlignment(Align(16));
    setXmm(i, l);
  }
}

void FnLifter::flushFrame() {
  if (!promote_ || !frameSize_) return;
  Value* dst = B_.CreateIntToPtr(B_.CreateSub(rspEntry_, c64((uint64_t)frameSize_)), PointerType::getUnqual(ctx_));
  B_.CreateMemCpy(dst, MaybeAlign(1), frame_, MaybeAlign(16), (uint64_t)frameSize_);
}

void FnLifter::emitDeopt(uint64_t rva) {
  flushFrame();
  flushState();
  B_.CreateStore(B_.CreateAdd(imageBase(), c64(rva)), stField(128));
  // EFLAGS: IF and the reserved bit 1 set, DF clear (the ABI guarantees DF=0 at every point compilers emit code for)
  Value* fl = ConstantInt::get(i32(), 0x202);
  static const int bit[NFLAGS] = {0, 2, 4, 6, 7, 11};
  for (int f = 0; f < NFLAGS; f++) fl = B_.CreateOr(fl, B_.CreateShl(B_.CreateZExt(flag(f), i32()), bit[f]));
  B_.CreateStore(fl, stField(136));
  bool precise = A_.flagsLiveBefore.count(rva) > 0;
  if (precise) res_.preciseDeopts++;
  B_.CreateRet(ConstantInt::get(i32(), precise ? 2 : 1));
}

// ------------------------------------------------------------------------------------------------ instruction semantics
bool FnLifter::liftInsn(const Insn& in, uint64_t next, bool& terminated) {
  terminated = false;
  const std::string& name = in.name;
  auto [mn, form] = splitName(name);
  std::vector<Opnd> ops = operands(in);
  const MCInstrDesc& d = dec_.mii().get(in.mi.getOpcode());
  std::string op;
  int bits = 0;

  if (name.rfind("NOOP", 0) == 0 || name == "PAUSE" || name == "CLD") return true;
  if (name == "MFENCE") {
    B_.CreateFence(AtomicOrdering::SequentiallyConsistent);
    return true;
  }
  if (name == "LFENCE") {
    B_.CreateFence(AtomicOrdering::Acquire);
    return true;
  }
  if (name == "SFENCE") {
    B_.CreateFence(AtomicOrdering::Release);
    return true;
  }

  // ---- control flow
  if (isCondJump(name)) {
    int cc = (int)in.mi.getOperand(1).getImm();
    lazyEdge(target(in));
    lazyEdge(next);
    B_.CreateCondBr(cond(cc), bb_.at(target(in)), bb_.at(next));
    terminated = true;
    return true;
  }
  if (isJump(name)) {
    B_.CreateBr(bb_.at(target(in)));
    terminated = true;
    return true;
  }
  if (isRet(name)) {
    int64_t extra = name == "RET64" ? 0 : ops.size() ? ops[0].imm : 0;
    flushState();
    Addr ra;
    stackAddr(in, 0, ra);
    Value* retaddr = load(ra, 8, false);
    B_.CreateStore(retaddr, stField(128));
    B_.CreateStore(B_.CreateAdd(rspEntry_, c64(8 + extra)), stField(8 * RSP));
    B_.CreateRet(ConstantInt::get(i32(), 0));
    terminated = true;
    return true;
  }
  if (isCall(name)) {  // only direct calls to functions of this artifact reach here
    uint64_t t = target(in);
    Addr ra;
    stackAddr(in, -8, ra);
    store(ra, B_.CreateAdd(imageBase(), c64(next)), 8, false);
    setGpr(RSP, B_.CreateSub(gpr(RSP), c64(8)));
    // The callee gets a private state block (an alloca of this function): once LLVM inlines the callee, SROA turns
    // the whole exchange into SSA values; otherwise it is one store and one load per register.
    flushState(callSt_);
    char sym[64];
    snprintf(sym, sizeof sym, "%s%x", opt_.prefix.c_str(), (unsigned)t);
    Function* callee = m_.getFunction(sym);
    if (!callee)
      callee = Function::Create(FunctionType::get(i32(), {PointerType::getUnqual(ctx_)}, false),
                                GlobalValue::ExternalLinkage, sym, &m_);
    Value* rc = B_.CreateCall(callee, {callSt_});
    BasicBlock* cont = BasicBlock::Create(ctx_, "after_call", F_);
    BasicBlock* bail = BasicBlock::Create(ctx_, "callee_deopt", F_);
    B_.CreateCondBr(B_.CreateICmpEQ(rc, ConstantInt::get(i32(), 0)), cont, bail);
    B_.SetInsertPoint(bail);
    // the callee left a complete state for FEX (its RIP; our return address is on the guest stack)
    B_.CreateMemCpy(st_, MaybeAlign(16), callSt_, MaybeAlign(16), (uint64_t)kStateSize);
    B_.CreateRet(rc);
    B_.SetInsertPoint(cont);
    reloadState(callSt_);
    for (int f = 0; f < NFLAGS; f++) setFlag(f, B_.getFalse());
    return true;
  }

  // ---- stack
  if (name == "PUSH64r" || name == "PUSH64i8" || name == "PUSH64i32") {
    Value* v = name == "PUSH64r" ? readReg(ops[0].r) : c64((uint64_t)ops[0].imm);
    Addr a;
    stackAddr(in, -8, a);
    store(a, v, 8, false);
    setGpr(RSP, B_.CreateSub(gpr(RSP), c64(8)));
    return true;
  }
  if (name == "POP64r") {
    Addr a;
    stackAddr(in, 0, a);
    Value* v = load(a, 8, false);
    setGpr(RSP, B_.CreateAdd(gpr(RSP), c64(8)));
    writeReg(ops[0].r, v);  // pop rsp would overwrite; not supported by stack analysis anyway
    return true;
  }

  // ---- moves and address arithmetic
  if (name == "LEA64r" || name == "LEA32r" || name == "LEA64_32r") {
    MemRef m = memRef(in, ops[1].mi);
    Value* v;
    if (m.base.k == RegRef::Rip) v = B_.CreateAdd(imageBase(), c64(in.addr + in.len + m.disp));
    else {
      v = m.base.k == RegRef::Gpr ? gpr(m.base.idx) : c64(0);
      if (m.index.k == RegRef::Gpr) v = B_.CreateAdd(v, B_.CreateMul(gpr(m.index.idx), c64((uint64_t)m.scale)));
      v = B_.CreateAdd(v, c64((uint64_t)m.disp));
    }
    writeReg(ops[0].r, B_.CreateTrunc(v, iN(ops[0].r.bits)));
    return true;
  }
  if (name == "MOV64ri" || name == "MOV64ri32" || name == "MOV32ri64") {
    writeReg(ops[0].r, cN(ops[0].r.bits, (uint64_t)ops[1].imm));
    return true;
  }
  if (mn.rfind("MOVZX", 0) == 0 || mn.rfind("MOVSX", 0) == 0) {
    // names like MOVZX32rr8 / MOVSX64rm32: destination width in the mnemonic, source width after the form
    bool sx = mn[3] == 'S';
    int dbits = ops[0].r.bits;
    int sbits = atoi(form.c_str() + 2);
    Value* s = readOpnd(in, ops[1], sbits);
    if (!s) return false;
    writeReg(ops[0].r, sx ? B_.CreateSExt(s, iN(dbits)) : B_.CreateZExt(s, iN(dbits)));
    return true;
  }
  if (name == "CQO" || name == "CDQ" || name == "CWD") {
    int b = name == "CQO" ? 64 : name == "CDQ" ? 32 : 16;
    RegRef a{RegRef::Gpr, RAX, b}, dx{RegRef::Gpr, RDX, b};
    writeReg(dx, B_.CreateAShr(readReg(a), b - 1));
    return true;
  }
  if (name == "CDQE" || name == "CWDE" || name == "CBW") {
    int b = name == "CDQE" ? 64 : name == "CWDE" ? 32 : 16;
    RegRef src{RegRef::Gpr, RAX, b / 2}, dst{RegRef::Gpr, RAX, b};
    writeReg(dst, B_.CreateSExt(readReg(src), iN(b)));
    return true;
  }
  if (name == "SETCCr" || name == "SETCCm") {
    int cc = (int)in.mi.getOperand(in.mi.getNumOperands() - 1).getImm();
    Value* v = B_.CreateZExt(cond(cc), i8());
    return writeOpnd(in, ops[0], v, 8);
  }
  if (mn.rfind("CMOV", 0) == 0) {
    int b = atoi(mn.c_str() + 4);
    int cc = (int)in.mi.getOperand(in.mi.getNumOperands() - 1).getImm();
    Value* oldv = readReg(ops[0].r);
    Value* src = readOpnd(in, ops[2], b);
    if (!src) return false;
    // a 32-bit CMOV zero-extends the destination even when the condition is false
    writeReg(ops[0].r, B_.CreateSelect(cond(cc), src, oldv));
    return true;
  }
  if (name == "BSWAP32r" || name == "BSWAP64r") {
    Function* f = Intrinsic::getOrInsertDeclaration(&m_, Intrinsic::bswap, {iN(ops[0].r.bits)});
    writeReg(ops[0].r, B_.CreateCall(f, {readReg(ops[0].r)}));
    return true;
  }

  // ---- atomics
  if (mn.rfind("XCHG", 0) == 0) {
    int b = atoi(mn.c_str() + 4);
    if (form == "rm") {  // xchg reg, [mem]: always locked
      Addr a;
      if (!address(in, ops[2].mi, b / 8, a, false)) return false;
      Value* old = atomicRMW(in, a, AtomicRMWInst::Xchg, readReg(ops[1].r), b);
      writeReg(ops[0].r, old);
      return true;
    }
    if (form == "rr" || form == "ar") {
      RegRef x = ops[0].r, y = form == "ar" ? RegRef{RegRef::Gpr, RAX, b} : ops[2].r;
      if (form == "ar") x = ops[0].r;
      Value* vx = readReg(x);
      Value* vy = readReg(y);
      writeReg(x, vy);
      writeReg(y, vx);
      return true;
    }
    return false;
  }
  if (mn.rfind("XADD", 0) == 0 && form == "rm") {
    int b = atoi(mn.c_str() + 4);
    Addr a;
    if (!address(in, ops[2].mi, b / 8, a, false)) return false;
    Value* src = readReg(ops[1].r);
    // an unlocked XADD is not atomic on x86, but a seq_cst RMW is a valid (stronger) implementation of it
    Value* old = atomicRMW(in, a, AtomicRMWInst::Add, src, b);
    flagsAdd(old, src, B_.CreateAdd(old, src), nullptr);
    writeReg(ops[0].r, old);
    return true;
  }
  if (mn == "LCMPXCHG32" || mn == "LCMPXCHG64" || mn == "CMPXCHG32" || mn == "CMPXCHG64") {
    int b = mn.back() == '2' ? 32 : 64;
    Addr a;
    if (!address(in, ops[0].mi, b / 8, a, false)) return false;
    if (a.frame) return false;  // CMPXCHG on a promoted frame slot: not worth a special case
    checkAligned(in, a, b / 8);  // split-lock CMPXCHG: FEX handles it
    Value* p = B_.CreateIntToPtr(a.v, PointerType::getUnqual(ctx_));
    RegRef acc{RegRef::Gpr, RAX, b};
    Value* expected = readReg(acc);
    Value* desired = readReg(ops[1].r);
    AtomicCmpXchgInst* pair = B_.CreateAtomicCmpXchg(p, expected, desired, MaybeAlign(b / 8),
                                                     AtomicOrdering::SequentiallyConsistent,
                                                     AtomicOrdering::SequentiallyConsistent);
    pair->setVolatile(true);
    Value* old = B_.CreateExtractValue(pair, 0);
    flagsSub(expected, old, B_.CreateSub(expected, old), nullptr);
    // on failure the accumulator receives the memory value; on success it already equals it (but a 32-bit write
    // still zero-extends RAX on x86 only on failure: keep the old 64-bit register on success)
    Value* ok = B_.CreateExtractValue(pair, 1);
    Value* full = gpr(RAX);
    Value* failv = b == 32 ? B_.CreateZExt(old, i64()) : old;
    setGpr(RAX, B_.CreateSelect(ok, full, failv));
    return true;
  }

  // ---- multiply / divide (one-operand forms)
  if (name == "MUL32r" || name == "MUL64r" || name == "IMUL32r" || name == "IMUL64r" || name == "MUL32m" ||
      name == "MUL64m") {
    int b = name.find("64") != std::string::npos ? 64 : 32;
    bool sgn = name[0] == 'I';
    Value* src = readOpnd(in, ops[0], b);
    if (!src) return false;
    RegRef ra{RegRef::Gpr, RAX, b}, rd{RegRef::Gpr, RDX, b};
    Type* w = iN(2 * b);
    Value* prod = sgn ? B_.CreateMul(B_.CreateSExt(readReg(ra), w), B_.CreateSExt(src, w))
                      : B_.CreateMul(B_.CreateZExt(readReg(ra), w), B_.CreateZExt(src, w));
    Value* lo = B_.CreateTrunc(prod, iN(b));
    Value* hi = B_.CreateTrunc(B_.CreateLShr(prod, b), iN(b));
    writeReg(ra, lo);
    writeReg(rd, hi);
    Value* ovf = sgn ? B_.CreateICmpNE(hi, B_.CreateAShr(lo, b - 1)) : B_.CreateICmpNE(hi, cN(b, 0));
    setFlag(FCF, ovf);
    setFlag(FOF, ovf);
    flagsSZP(lo);  // SF/ZF/PF undefined after MUL; computed from the low half
    setFlag(FAF, B_.getFalse());
    return true;
  }
  if (name == "DIV32r" || name == "DIV64r" || name == "IDIV32r" || name == "IDIV64r" || name == "DIV32m" ||
      name == "DIV64m" || name == "IDIV32m" || name == "IDIV64m") {
    // Fast path: the high half of the dividend is the sign (IDIV) or zero (DIV) extension of the low half, which is
    // what compilers emit (CQO/CDQ or xor edx,edx), and the divisor is not 0 (and not -1 with a MIN dividend). Then
    // the quotient always fits and a b-bit division is exact. Every other case, including all #DE cases, leaves to
    // FEX at this instruction, which divides (or raises #DE) with a precise x86 context.
    int b = name.find("64") != std::string::npos ? 64 : 32;
    bool sgn = name[0] == 'I';
    Value* dv = readOpnd(in, ops[0], b);
    if (!dv) return false;
    RegRef ra{RegRef::Gpr, RAX, b}, rd{RegRef::Gpr, RDX, b};
    Value* lo = readReg(ra);
    Value* hi = readReg(rd);
    Value* zero = cN(b, 0);
    Value* ext = sgn ? B_.CreateAShr(lo, b - 1) : zero;
    Value* bad = B_.CreateOr(B_.CreateICmpNE(hi, ext), B_.CreateICmpEQ(dv, zero));
    if (sgn)
      bad = B_.CreateOr(bad, B_.CreateAnd(B_.CreateICmpEQ(lo, ConstantInt::get(iN(b), APInt::getSignedMinValue(b))),
                                          B_.CreateICmpEQ(dv, ConstantInt::get(iN(b), -1, true))));
    BasicBlock* ok = BasicBlock::Create(ctx_, "div_ok", F_);
    BasicBlock* de = BasicBlock::Create(ctx_, "div_slow", F_);
    B_.CreateCondBr(bad, de, ok);
    B_.SetInsertPoint(de);
    emitDeopt(in.addr);
    B_.SetInsertPoint(ok);
    Value* q = sgn ? B_.CreateSDiv(lo, dv) : B_.CreateUDiv(lo, dv);
    Value* r = sgn ? B_.CreateSRem(lo, dv) : B_.CreateURem(lo, dv);
    writeReg(ra, q);
    writeReg(rd, r);
    for (int f = 0; f < NFLAGS; f++) setFlag(f, B_.getFalse());  // undefined after DIV; 0 is one valid choice
    return true;
  }

  // ---- two/three operand IMUL
  if (mn.rfind("IMUL", 0) == 0 && gprMnemonic(mn, op, bits) && op == "IMUL") {
    Value *a, *b2;
    if (form == "rr" || form == "rm") {
      a = readReg(ops[1].r);
      b2 = readOpnd(in, ops[2], bits);
    } else {  // rri / rmi
      a = readOpnd(in, ops[1], bits);
      b2 = cN(bits, (uint64_t)ops[2].imm);
    }
    if (!a || !b2) return false;
    Type* w = iN(2 * bits);
    Value* wide = B_.CreateMul(B_.CreateSExt(a, w), B_.CreateSExt(b2, w));
    Value* lo = B_.CreateTrunc(wide, iN(bits));
    Value* ovf = B_.CreateICmpNE(B_.CreateSExt(lo, w), wide);
    writeReg(ops[0].r, lo);
    setFlag(FCF, ovf);
    setFlag(FOF, ovf);
    flagsSZP(lo);
    setFlag(FAF, B_.getFalse());
    return true;
  }

  // ---- generic GPR ALU
  if (gprMnemonic(mn, op, bits) && (op == "ADD" || op == "SUB" || op == "AND" || op == "OR" || op == "XOR" ||
                                    op == "CMP" || op == "TEST" || op == "ADC" || op == "SBB" || op == "MOV")) {
    // Locate destination and sources.
    Opnd dst, s1, s2;
    bool hasDst = op != "CMP" && op != "TEST";
    if (form.rfind("i", 0) == 0 && ops.size() == 1) {  // accumulator, immediate
      dst.k = Opnd::Reg;
      dst.r = {RegRef::Gpr, RAX, bits};
      s1 = dst;
      s2 = ops[0];
    } else if (ops[0].k == Opnd::Mem) {  // memory destination (or CMP/TEST mem, x)
      dst = ops[0];
      s1 = ops[0];
      s2 = ops[1];
    } else if (op == "MOV") {
      dst = ops[0];
      s2 = ops[1];
    } else if (hasDst) {
      dst = ops[0];
      s1 = ops[1];
      s2 = ops[2];
    } else {
      s1 = ops[0];
      s2 = ops[1];
    }
    if (op == "MOV") {
      Value* v = readOpnd(in, s2, bits);
      if (!v) return false;
      return writeOpnd(in, dst, v, bits);
    }
    bool lockedRMW = in.lock && dst.k == Opnd::Mem;
    if (lockedRMW && (op == "ADD" || op == "SUB" || op == "AND" || op == "OR" || op == "XOR")) {
      Addr a;
      if (!address(in, dst.mi, bits / 8, a, false)) return false;
      Value* v = readOpnd(in, s2, bits);
      if (!v) return false;
      AtomicRMWInst::BinOp bo = op == "ADD" ? AtomicRMWInst::Add
                                : op == "SUB" ? AtomicRMWInst::Sub
                                : op == "AND" ? AtomicRMWInst::And
                                : op == "OR"  ? AtomicRMWInst::Or
                                              : AtomicRMWInst::Xor;
      Value* old = atomicRMW(in, a, bo, v, bits);
      Value* r = op == "ADD"   ? B_.CreateAdd(old, v)
                 : op == "SUB" ? B_.CreateSub(old, v)
                 : op == "AND" ? B_.CreateAnd(old, v)
                 : op == "OR"  ? B_.CreateOr(old, v)
                               : B_.CreateXor(old, v);
      if (op == "ADD") flagsAdd(old, v, r, nullptr);
      else if (op == "SUB") flagsSub(old, v, r, nullptr);
      else flagsLogic(r);
      return true;
    }
    if (in.lock) return false;
    // xor r, r / sub r, r: dependency-breaking zero idiom
    Value* a = readOpnd(in, s1, bits);
    Value* b2 = readOpnd(in, s2, bits);
    if (!a || !b2) return false;
    Value* r = nullptr;
    if (op == "ADD") {
      r = B_.CreateAdd(a, b2);
      flagsAdd(a, b2, r, nullptr);
    } else if (op == "ADC") {
      Value* c = flag(FCF);
      r = B_.CreateAdd(B_.CreateAdd(a, b2), B_.CreateZExt(c, iN(bits)));
      flagsAdd(a, b2, r, c);
    } else if (op == "SUB" || op == "CMP") {
      r = B_.CreateSub(a, b2);
      flagsSub(a, b2, r, nullptr);
    } else if (op == "SBB") {
      Value* c = flag(FCF);
      r = B_.CreateSub(B_.CreateSub(a, b2), B_.CreateZExt(c, iN(bits)));
      flagsSub(a, b2, r, c);
    } else if (op == "AND" || op == "TEST") {
      r = B_.CreateAnd(a, b2);
      flagsLogic(r);
    } else if (op == "OR") {
      r = B_.CreateOr(a, b2);
      flagsLogic(r);
    } else if (op == "XOR") {
      r = B_.CreateXor(a, b2);
      flagsLogic(r);
    }
    if (hasDst) return writeOpnd(in, dst, r, bits);
    return true;
  }
  if (gprMnemonic(mn, op, bits) && (op == "INC" || op == "DEC" || op == "NEG" || op == "NOT")) {
    Opnd dst = ops[0];
    if (in.lock && dst.k == Opnd::Mem && (op == "INC" || op == "DEC")) {  // lock inc/dec [mem]
      Addr a;
      if (!address(in, dst.mi, bits / 8, a, false)) return false;
      Value* one = cN(bits, 1);
      Value* cf = flag(FCF);
      Value* old = atomicRMW(in, a, op == "INC" ? AtomicRMWInst::Add : AtomicRMWInst::Sub, one, bits);
      Value* r = op == "INC" ? B_.CreateAdd(old, one) : B_.CreateSub(old, one);
      if (op == "INC") flagsAdd(old, one, r, nullptr);
      else flagsSub(old, one, r, nullptr);
      setFlag(FCF, cf);
      return true;
    }
    if (in.lock) return false;
    Value* a = readOpnd(in, dst, bits);
    if (!a) return false;
    Value* r;
    if (op == "INC" || op == "DEC") {
      Value* cf = flag(FCF);
      Value* one = cN(bits, 1);
      r = op == "INC" ? B_.CreateAdd(a, one) : B_.CreateSub(a, one);
      if (op == "INC") flagsAdd(a, one, r, nullptr);
      else flagsSub(a, one, r, nullptr);
      setFlag(FCF, cf);  // INC/DEC leave CF alone
      if (opt_.lazyFlags) setLazy(LazyZS, a, one, r);
    } else if (op == "NEG") {
      Value* zero = cN(bits, 0);
      r = B_.CreateSub(zero, a);
      flagsSub(zero, a, r, nullptr);
      setFlag(FCF, B_.CreateICmpNE(a, zero));
    } else {
      r = B_.CreateNot(a);
    }
    return writeOpnd(in, dst, r, bits);
  }
  if (gprMnemonic(mn, op, bits) && (op == "SHL" || op == "SHR" || op == "SAR" || op == "ROL" || op == "ROR")) {
    Opnd dst = ops[0];
    Value* a = readOpnd(in, dst, bits);
    if (!a) return false;
    Value* cnt;
    bool constCount = form == "r1" || form == "m1" || form == "ri" || form == "mi";
    uint64_t k = 0;
    if (form == "r1" || form == "m1") k = 1;
    else if (form == "ri" || form == "mi") k = (uint64_t)ops.back().imm;
    unsigned mask = bits == 64 ? 63 : 31;
    if (constCount) {
      k &= mask;
      if (k == 0) return true;  // no change, flags untouched
      cnt = cN(bits, k);
    } else {
      cnt = B_.CreateAnd(B_.CreateZExt(B_.CreateTrunc(gpr(RCX), i8()), iN(bits)), cN(bits, mask));
    }
    Value* r;
    Value *cf = nullptr, *of = nullptr;
    Value* one = cN(bits, 1);
    if (op == "SHL") {
      // for 8/16-bit operands the masked count may exceed the width: LLVM shl would be poison
      Value* big = B_.CreateICmpUGE(cnt, cN(bits, bits));
      Value* sc = B_.CreateSelect(big, cN(bits, 0), cnt);
      r = B_.CreateSelect(big, cN(bits, 0), B_.CreateShl(a, sc));
      Value* lastOut = B_.CreateSelect(B_.CreateICmpUGT(cnt, cN(bits, bits)), cN(bits, 0),
                                       B_.CreateLShr(a, B_.CreateSub(cN(bits, bits), cnt)));
      cf = B_.CreateTrunc(B_.CreateAnd(lastOut, one), i1());
      of = B_.CreateXor(B_.CreateICmpSLT(r, cN(bits, 0)), cf);
    } else if (op == "SHR" || op == "SAR") {
      Value* big = B_.CreateICmpUGE(cnt, cN(bits, bits));
      Value* sc = B_.CreateSelect(big, cN(bits, bits - 1), cnt);
      Value* sh = op == "SHR" ? B_.CreateLShr(a, sc) : B_.CreateAShr(a, sc);
      r = op == "SHR" ? B_.CreateSelect(big, cN(bits, 0), sh) : sh;
      Value* prev = op == "SHR" ? B_.CreateLShr(a, B_.CreateSub(sc, B_.CreateSelect(big, cN(bits, 0), one)))
                                : B_.CreateAShr(a, B_.CreateSub(sc, B_.CreateSelect(big, cN(bits, 0), one)));
      cf = B_.CreateTrunc(B_.CreateAnd(prev, one), i1());
      if (op == "SHR" ) cf = B_.CreateSelect(B_.CreateICmpUGT(cnt, cN(bits, bits)), B_.getFalse(), cf);
      of = op == "SHR" ? B_.CreateICmpSLT(a, cN(bits, 0)) : B_.getFalse();
    } else {
      Function* fsh = Intrinsic::getOrInsertDeclaration(&m_, op == "ROL" ? Intrinsic::fshl : Intrinsic::fshr,
                                                        {iN(bits)});
      r = B_.CreateCall(fsh, {a, a, cnt});
      if (op == "ROL") {
        cf = B_.CreateTrunc(B_.CreateAnd(r, one), i1());
        of = B_.CreateXor(B_.CreateICmpSLT(r, cN(bits, 0)), cf);
      } else {
        cf = B_.CreateICmpSLT(r, cN(bits, 0));
        of = B_.CreateXor(cf, B_.CreateTrunc(B_.CreateAnd(B_.CreateLShr(r, bits - 2), one), i1()));
      }
    }
    if (constCount) {
      setFlag(FCF, cf);
      setFlag(FOF, of);
      if (op == "SHL" || op == "SHR" || op == "SAR") {
        flagsSZP(r);
        setFlag(FAF, B_.getFalse());
      }
    } else {
      Value* nz = B_.CreateICmpNE(cnt, cN(bits, 0));
      setFlag(FCF, B_.CreateSelect(nz, cf, flag(FCF)));
      setFlag(FOF, B_.CreateSelect(nz, of, flag(FOF)));
      if (op == "SHL" || op == "SHR" || op == "SAR") {
        Value* zf = B_.CreateICmpEQ(r, cN(bits, 0));
        Value* sf = B_.CreateICmpSLT(r, cN(bits, 0));
        Value* pf = parity(r);
        setFlag(FZF, B_.CreateSelect(nz, zf, flag(FZF)));
        setFlag(FSF, B_.CreateSelect(nz, sf, flag(FSF)));
        setFlag(FPF, B_.CreateSelect(nz, pf, flag(FPF)));
        setFlag(FAF, B_.CreateSelect(nz, B_.getFalse(), flag(FAF)));
      }
    }
    return writeOpnd(in, dst, r, bits);
  }
  if (mn.rfind("BT", 0) == 0 && (form == "ri8" || form == "rr") && mn.size() <= 4) {
    int b = atoi(mn.c_str() + 2);
    Value* a = readReg(ops[0].r);
    Value* idx = form == "ri8" ? cN(b, (uint64_t)ops[1].imm & (b - 1))
                               : B_.CreateAnd(readReg(ops[1].r), cN(b, b - 1));
    setFlag(FCF, B_.CreateTrunc(B_.CreateLShr(a, idx), i1()));
    return true;
  }
  if (mn.rfind("BSF", 0) == 0 || mn.rfind("BSR", 0) == 0 || mn.rfind("TZCNT", 0) == 0 ||
      mn.rfind("LZCNT", 0) == 0 || mn.rfind("POPCNT", 0) == 0) {
    int b = ops[0].r.bits;
    Value* s = readOpnd(in, ops[1], b);
    if (!s) return false;
    Value* zero = cN(b, 0);
    Value* isz = B_.CreateICmpEQ(s, zero);
    if (mn.rfind("POPCNT", 0) == 0) {
      Function* f = Intrinsic::getOrInsertDeclaration(&m_, Intrinsic::ctpop, {iN(b)});
      writeReg(ops[0].r, B_.CreateCall(f, {s}));
      for (int fl = 0; fl < NFLAGS; fl++) setFlag(fl, B_.getFalse());
      setFlag(FZF, isz);
      return true;
    }
    bool tz = mn[0] == 'T' || mn.rfind("BSF", 0) == 0;
    Function* f = Intrinsic::getOrInsertDeclaration(&m_, tz ? Intrinsic::cttz : Intrinsic::ctlz, {iN(b)});
    Value* c = B_.CreateCall(f, {s, B_.getFalse()});
    if (mn.rfind("BSR", 0) == 0) c = B_.CreateSub(cN(b, b - 1), c);
    if (mn[0] == 'B') {  // BSF/BSR: destination unchanged when the source is zero (as implemented by hardware)
      writeReg(ops[0].r, B_.CreateSelect(isz, readReg(ops[0].r), c));
      setFlag(FZF, isz);
    } else {
      writeReg(ops[0].r, c);
      setFlag(FCF, isz);
      setFlag(FZF, B_.CreateICmpEQ(c, zero));
    }
    return true;
  }

  return liftSSE(in, mn, form, ops);
}

// ------------------------------------------------------------------------------------------------ SSE / SSE2
bool FnLifter::liftSSE(const Insn& in, const std::string& mn, const std::string& form, const std::vector<Opnd>& ops) {
  // Full 128-bit source. Legacy-SSE m128 operands must be 16-byte aligned (#GP otherwise) except for the explicitly
  // unaligned moves: a misaligned one leaves to FEX at this instruction.
  auto vecSrc = [&](const Opnd& o, Type* t, bool mustAlign = true) -> Value* {
    if (o.k == Opnd::Reg && o.r.k == RegRef::Xmm) return xv(o.r.idx, t);
    if (o.k == Opnd::Mem) {
      Addr a;
      if (!address(in, o.mi, 16, a, true)) return nullptr;
      if (mustAlign) checkAligned(in, a, 16);
      return B_.CreateBitCast(load(a, 16, true), t);
    }
    return nullptr;
  };
  auto scalarSrc = [&](const Opnd& o, Type* ft) -> Value* {  // low element (sd/ss)
    unsigned b = ft->getPrimitiveSizeInBits();
    if (o.k == Opnd::Reg && o.r.k == RegRef::Xmm) return B_.CreateBitCast(B_.CreateTrunc(xmm(o.r.idx), iN(b)), ft);
    if (o.k == Opnd::Mem) {
      Addr a;
      if (!address(in, o.mi, b / 8, a, true)) return nullptr;
      return B_.CreateBitCast(load(a, b / 8, true), ft);
    }
    return nullptr;
  };
  auto setLow = [&](int x, Value* v) {  // replace the low 32/64 bits, keep the rest
    unsigned b = v->getType()->getPrimitiveSizeInBits();
    Value* old = xmm(x);
    Value* lo = B_.CreateZExt(B_.CreateBitCast(v, iN(b)), i128());
    APInt mask = APInt::getHighBitsSet(128, 128 - b);
    setXmm(x, B_.CreateOr(B_.CreateAnd(old, ConstantInt::get(i128(), mask)), lo));
  };
  auto setZeroExt = [&](int x, Value* v) {
    unsigned b = v->getType()->getPrimitiveSizeInBits();
    setXmm(x, B_.CreateZExt(B_.CreateBitCast(v, iN(b)), i128()));
  };
  auto storeVec = [&](const Opnd& o, Value* v, unsigned bytes, bool mustAlign = false) -> bool {
    Addr a;
    if (!address(in, o.mi, bytes, a, true)) return false;
    if (mustAlign) checkAligned(in, a, 16);
    store(a, B_.CreateBitCast(v, iN(bytes * 8)), bytes, true);
    return true;
  };
  auto fpop = [&](const std::string& p, Value* a, Value* b) -> Value* {
    if (p == "ADD" || p == "SUB" || p == "MUL" || p == "DIV") return fpBin(p, a, b);
    // x86 MIN/MAX: dst = (a < b) ? a : b  /  (a > b) ? a : b ; NaN or equal operands give the second source
    if (p == "MIN") return B_.CreateSelect(B_.CreateFCmpOLT(a, b), a, b);
    if (p == "MAX") return B_.CreateSelect(B_.CreateFCmpOGT(a, b), a, b);
    return nullptr;
  };

  // scalar arithmetic: ADDSD xmm1, xmm2/m64 etc.
  for (const char* p : {"ADD", "SUB", "MUL", "DIV", "MIN", "MAX"}) {
    for (const char* t : {"SD", "SS"}) {
      if (mn == std::string(p) + t) {
        Type* ft = t[1] == 'D' ? f64() : f32();
        int x = ops[0].r.idx;
        Value* a = B_.CreateBitCast(B_.CreateTrunc(xmm(ops[1].r.idx), iN(ft->getPrimitiveSizeInBits())), ft);
        Value* b = scalarSrc(ops[2], ft);
        if (!b) return false;
        setLow(x, fpop(p, a, b));
        return true;
      }
      if (mn == std::string(p) + (t[1] == 'D' ? "PD" : "PS")) {
        Type* vt = t[1] == 'D' ? v2f64() : v4f32();
        int x = ops[0].r.idx;
        Value* a = xv(ops[1].r.idx, vt);
        Value* b = vecSrc(ops[2], vt);
        if (!b) return false;
        setXmm(x, fpop(p, a, b));
        return true;
      }
    }
  }
  auto sqrtOf = [&](Value* v) -> Value* {
    Type* t = v->getType();
    if (!opt_.fpStrict) return B_.CreateCall(Intrinsic::getOrInsertDeclaration(&m_, Intrinsic::sqrt, {t}), {v});
    const char* tm = t->isDoubleTy()  ? "fsqrt ${0:d}, ${1:d}"
                     : t->isFloatTy() ? "fsqrt ${0:s}, ${1:s}"
                     : t == v2f64()   ? "fsqrt ${0}.2d, ${1}.2d"
                                      : "fsqrt ${0}.4s, ${1}.4s";
    return fpAsm(tm, t, {v});
  };
  if (mn == "SQRTSD" || mn == "SQRTSS") {
    Type* ft = mn == "SQRTSD" ? f64() : f32();
    // reg form: (dst, src1, src2); MC may also use (dst, src)
    const Opnd& src = ops.back();
    Value* b = scalarSrc(src, ft);
    if (!b) return false;
    setLow(ops[0].r.idx, sqrtOf(b));
    return true;
  }
  if (mn == "SQRTPD" || mn == "SQRTPS") {
    Type* vt = mn == "SQRTPD" ? v2f64() : v4f32();
    Value* b = vecSrc(ops[1], vt);
    if (!b) return false;
    setXmm(ops[0].r.idx, sqrtOf(b));
    return true;
  }
  // bitwise
  for (const char* p : {"AND", "ANDN", "OR", "XOR"})
    for (const char* t : {"PD", "PS", ""}) {
      std::string full = std::string(p) + t;
      std::string pfull = std::string("P") + p;
      if (mn == full || (t[0] == 0 && mn == pfull)) {
        if (t[0] == 0 && mn != pfull) continue;
        Value* a = xmm(ops[1].r.idx);
        Value* bsrc = vecSrc(ops[2], i128());
        if (!bsrc) return false;
        Value* r = std::string(p) == "AND"    ? B_.CreateAnd(a, bsrc)
                   : std::string(p) == "ANDN" ? B_.CreateAnd(B_.CreateNot(a), bsrc)
                   : std::string(p) == "OR"   ? B_.CreateOr(a, bsrc)
                                              : B_.CreateXor(a, bsrc);
        setXmm(ops[0].r.idx, r);
        return true;
      }
    }
  // moves
  if (mn == "MOVSD" || mn == "MOVSS") {
    Type* ft = mn == "MOVSD" ? f64() : f32();
    unsigned b = ft->getPrimitiveSizeInBits();
    if (form == "rm") {
      Value* v = scalarSrc(ops[1], ft);
      if (!v) return false;
      setZeroExt(ops[0].r.idx, v);
      return true;
    }
    if (form == "mr") return storeVec(ops[0], B_.CreateTrunc(xmm(ops[1].r.idx), iN(b)), b / 8);
    if (form == "rr") {  // merge low element of src2 into src1
      Value* v = B_.CreateTrunc(xmm(ops[2].r.idx), iN(b));
      Value* old = xmm(ops[1].r.idx);
      APInt mask = APInt::getHighBitsSet(128, 128 - b);
      setXmm(ops[0].r.idx, B_.CreateOr(B_.CreateAnd(old, ConstantInt::get(i128(), mask)), B_.CreateZExt(v, i128())));
      return true;
    }
    return false;
  }
  if (mn == "MOVAPD" || mn == "MOVAPS" || mn == "MOVUPD" || mn == "MOVUPS" || mn == "MOVDQA" || mn == "MOVDQU") {
    if (form == "rr") {
      setXmm(ops[0].r.idx, xmm(ops[1].r.idx));
      return true;
    }
    bool aligned = mn[3] == 'A';  // MOVAPD/MOVAPS/MOVDQA
    if (form == "rm") {
      Value* v = vecSrc(ops[1], i128(), aligned);
      if (!v) return false;
      setXmm(ops[0].r.idx, v);
      return true;
    }
    if (form == "mr") return storeVec(ops[0], xmm(ops[1].r.idx), 16, aligned);
    return false;
  }
  if (mn == "MOV64toPQI" || mn == "MOV64toSD") {  // movq xmm, r64
    setXmm(ops[0].r.idx, B_.CreateZExt(readReg(ops[1].r), i128()));
    return true;
  }
  if (mn == "MOVPQIto64" || mn == "MOVSDto64") {  // movq r64, xmm
    writeReg(ops[0].r, B_.CreateTrunc(xmm(ops[1].r.idx), i64()));
    return true;
  }
  if (mn == "MOVDI2PDI") {  // movd xmm, r32/m32
    Value* v = ops[1].k == Opnd::Reg ? readReg(ops[1].r) : scalarSrc(ops[1], i32());
    if (!v) return false;
    setXmm(ops[0].r.idx, B_.CreateZExt(B_.CreateBitCast(v, i32()), i128()));
    return true;
  }
  if (mn == "MOVPDI2DI") {  // movd r32/m32, xmm
    Value* v = B_.CreateTrunc(xmm(ops.back().r.idx), i32());
    if (ops[0].k == Opnd::Reg) {
      writeReg(ops[0].r, v);
      return true;
    }
    return storeVec(ops[0], v, 4);
  }
  if (mn == "MOVQI2PQI") {  // movq xmm, m64
    Value* v = scalarSrc(ops[1], i64());
    if (!v) return false;
    setXmm(ops[0].r.idx, B_.CreateZExt(v, i128()));
    return true;
  }
  if (mn == "MOVPQI2QI") return storeVec(ops[0], B_.CreateTrunc(xmm(ops[1].r.idx), i64()), 8);
  if (mn == "MOVZPQILo2PQI") {
    setXmm(ops[0].r.idx, B_.CreateZExt(B_.CreateTrunc(xmm(ops[1].r.idx), i64()), i128()));
    return true;
  }
  if (mn == "MOVHPD" || mn == "MOVHPS" || mn == "MOVLPD" || mn == "MOVLPS") {
    bool high = mn[3] == 'H';
    if (form == "rm") {
      Value* v = scalarSrc(ops[2], i64());
      if (!v) return false;
      Value* old = xmm(ops[1].r.idx);
      Value* w = B_.CreateZExt(v, i128());
      Value* r = high ? B_.CreateOr(B_.CreateAnd(old, ConstantInt::get(i128(), APInt::getLowBitsSet(128, 64))),
                                    B_.CreateShl(w, 64))
                      : B_.CreateOr(B_.CreateAnd(old, ConstantInt::get(i128(), APInt::getHighBitsSet(128, 64))), w);
      setXmm(ops[0].r.idx, r);
      return true;
    }
    if (form == "mr") {
      Value* x = xmm(ops[1].r.idx);
      return storeVec(ops[0], B_.CreateTrunc(high ? B_.CreateLShr(x, 64) : x, i64()), 8);
    }
    return false;
  }
  if (mn == "MOVLHPS" || mn == "MOVHLPS") {
    Value* a = xmm(ops[1].r.idx);
    Value* b = xmm(ops[2].r.idx);
    Value* r = mn == "MOVLHPS"
                   ? B_.CreateOr(B_.CreateAnd(a, ConstantInt::get(i128(), APInt::getLowBitsSet(128, 64))), B_.CreateShl(b, 64))
                   : B_.CreateOr(B_.CreateAnd(a, ConstantInt::get(i128(), APInt::getHighBitsSet(128, 64))), B_.CreateLShr(b, 64));
    setXmm(ops[0].r.idx, r);
    return true;
  }
  if (mn == "MOVDDUP") {
    Value* v = ops[1].k == Opnd::Reg ? B_.CreateTrunc(xmm(ops[1].r.idx), i64()) : scalarSrc(ops[1], i64());
    if (!v) return false;
    Value* w = B_.CreateZExt(v, i128());
    setXmm(ops[0].r.idx, B_.CreateOr(w, B_.CreateShl(w, 64)));
    return true;
  }
  // shuffles
  if (mn == "UNPCKLPD" || mn == "UNPCKHPD" || mn == "PUNPCKLQDQ" || mn == "PUNPCKHQDQ") {
    Value* a = xv(ops[1].r.idx, v2i64());
    Value* b = vecSrc(ops[2], v2i64());
    if (!b) return false;
    bool lo = mn.find("L") != std::string::npos && (mn == "UNPCKLPD" || mn == "PUNPCKLQDQ");
    setXmm(ops[0].r.idx, B_.CreateShuffleVector(a, b, lo ? ArrayRef<int>{0, 2} : ArrayRef<int>{1, 3}));
    return true;
  }
  if (mn == "UNPCKLPS" || mn == "UNPCKHPS" || mn == "PUNPCKLDQ" || mn == "PUNPCKHDQ") {
    Value* a = xv(ops[1].r.idx, v4i32());
    Value* b = vecSrc(ops[2], v4i32());
    if (!b) return false;
    bool lo = mn == "UNPCKLPS" || mn == "PUNPCKLDQ";
    setXmm(ops[0].r.idx, B_.CreateShuffleVector(a, b, lo ? ArrayRef<int>{0, 4, 1, 5} : ArrayRef<int>{2, 6, 3, 7}));
    return true;
  }
  if (mn == "SHUFPD") {
    Value* a = xv(ops[1].r.idx, v2i64());
    Value* b = vecSrc(ops[2], v2i64());
    if (!b) return false;
    int imm = (int)ops.back().imm;
    setXmm(ops[0].r.idx, B_.CreateShuffleVector(a, b, ArrayRef<int>{imm & 1, 2 + ((imm >> 1) & 1)}));
    return true;
  }
  if (mn == "SHUFPS") {
    Value* a = xv(ops[1].r.idx, v4i32());
    Value* b = vecSrc(ops[2], v4i32());
    if (!b) return false;
    int imm = (int)ops.back().imm;
    setXmm(ops[0].r.idx, B_.CreateShuffleVector(
                             a, b, ArrayRef<int>{imm & 3, (imm >> 2) & 3, 4 + ((imm >> 4) & 3), 4 + ((imm >> 6) & 3)}));
    return true;
  }
  if (mn == "PSHUFD") {
    Value* a = vecSrc(ops[1], v4i32());
    if (!a) return false;
    int imm = (int)ops.back().imm;
    setXmm(ops[0].r.idx, B_.CreateShuffleVector(a, a, ArrayRef<int>{imm & 3, (imm >> 2) & 3, (imm >> 4) & 3,
                                                                     (imm >> 6) & 3}));
    return true;
  }
  // integer vector
  if (mn == "PADDD" || mn == "PSUBD" || mn == "PADDQ" || mn == "PSUBQ" || mn == "PCMPEQD" || mn == "PCMPEQB") {
    Type* t = mn.back() == 'D' ? v4i32() : mn.back() == 'Q' ? v2i64() : v16i8();
    Value* a = xv(ops[1].r.idx, t);
    Value* b = vecSrc(ops[2], t);
    if (!b) return false;
    Value* r = mn.rfind("PADD", 0) == 0   ? B_.CreateAdd(a, b)
               : mn.rfind("PSUB", 0) == 0 ? B_.CreateSub(a, b)
                                          : B_.CreateSExt(B_.CreateICmpEQ(a, b), t);
    setXmm(ops[0].r.idx, r);
    return true;
  }
  if (mn == "PMULUDQ") {
    Value* a = xv(ops[1].r.idx, v2i64());
    Value* b = vecSrc(ops[2], v2i64());
    if (!b) return false;
    Value* m = ConstantInt::get(v2i64(), 0xffffffffull);
    setXmm(ops[0].r.idx, B_.CreateMul(B_.CreateAnd(a, m), B_.CreateAnd(b, m)));
    return true;
  }
  if (mn == "PSLLD" || mn == "PSRLD" || mn == "PSRAD" || mn == "PSLLQ" || mn == "PSRLQ") {
    bool q = mn.back() == 'Q';
    Type* t = q ? v2i64() : v4i32();
    unsigned eb = q ? 64 : 32;
    Value* a = xv(ops[1].r.idx, t);
    uint64_t k = (uint64_t)ops.back().imm;
    Value* r;
    if (mn == "PSRAD") r = B_.CreateAShr(a, ConstantInt::get(t, std::min<uint64_t>(k, eb - 1)));
    else if (k >= eb) r = Constant::getNullValue(t);
    else r = mn.rfind("PSLL", 0) == 0 ? B_.CreateShl(a, ConstantInt::get(t, k)) : B_.CreateLShr(a, ConstantInt::get(t, k));
    setXmm(ops[0].r.idx, r);
    return true;
  }
  if (mn == "PSLLDQ" || mn == "PSRLDQ") {
    uint64_t k = (uint64_t)ops.back().imm;
    Value* a = xmm(ops[1].r.idx);
    Value* r = k >= 16 ? (Value*)ConstantInt::get(i128(), 0)
                       : (mn == "PSLLDQ" ? B_.CreateShl(a, 8 * k) : B_.CreateLShr(a, 8 * k));
    setXmm(ops[0].r.idx, r);
    return true;
  }
  if (mn == "MOVMSKPD" || mn == "MOVMSKPS" || mn == "PMOVMSKB") {
    Type* t = mn == "MOVMSKPD" ? v2i64() : mn == "MOVMSKPS" ? v4i32() : v16i8();
    unsigned n = cast<FixedVectorType>(t)->getNumElements();
    Value* neg = B_.CreateICmpSLT(xv(ops[1].r.idx, t), Constant::getNullValue(t));
    Value* bitsv = B_.CreateBitCast(neg, iN(n));
    writeReg(ops[0].r, B_.CreateZExt(bitsv, iN(ops[0].r.bits)));
    return true;
  }
  // compares
  if (mn == "UCOMISD" || mn == "COMISD" || mn == "UCOMISS" || mn == "COMISS") {
    Type* ft = mn.back() == 'D' ? f64() : f32();
    Value* a = B_.CreateBitCast(B_.CreateTrunc(xmm(ops[0].r.idx), iN(ft->getPrimitiveSizeInBits())), ft);
    Value* b = scalarSrc(ops[1], ft);
    if (!b) return false;
    Value* uno = B_.CreateFCmpUNO(a, b);
    setFlag(FZF, B_.CreateFCmpUEQ(a, b));
    setFlag(FPF, uno);
    setFlag(FCF, B_.CreateFCmpULT(a, b));
    setFlag(FOF, B_.getFalse());
    setFlag(FSF, B_.getFalse());
    setFlag(FAF, B_.getFalse());
    return true;
  }
  if (mn == "CMPSD" || mn == "CMPSS" || mn == "CMPPD" || mn == "CMPPS") {
    bool dbl = mn.back() == 'D';
    bool packed = mn[3] == 'P';
    Type* ft = dbl ? f64() : f32();
    Type* vt = dbl ? v2f64() : v4f32();
    int imm = (int)ops.back().imm & 7;
    static const CmpInst::Predicate preds[8] = {CmpInst::FCMP_OEQ, CmpInst::FCMP_OLT, CmpInst::FCMP_OLE,
                                                CmpInst::FCMP_UNO, CmpInst::FCMP_UNE, CmpInst::FCMP_UGE,
                                                CmpInst::FCMP_UGT, CmpInst::FCMP_ORD};
    if (packed) {
      Value* a = xv(ops[1].r.idx, vt);
      Value* b = vecSrc(ops[2], vt);
      if (!b) return false;
      Type* it = dbl ? v2i64() : v4i32();
      setXmm(ops[0].r.idx, B_.CreateSExt(B_.CreateFCmp(preds[imm], a, b), it));
    } else {
      Value* a = B_.CreateBitCast(B_.CreateTrunc(xmm(ops[1].r.idx), iN(dbl ? 64 : 32)), ft);
      Value* b = scalarSrc(ops[2], ft);
      if (!b) return false;
      setLow(ops[0].r.idx, B_.CreateSExt(B_.CreateFCmp(preds[imm], a, b), iN(dbl ? 64 : 32)));
    }
    return true;
  }
  // conversions
  if (mn == "CVTSI2SD" || mn == "CVTSI642SD" || mn == "CVTSI2SS" || mn == "CVTSI642SS") {
    int sb = mn.find("64") != std::string::npos ? 64 : 32;
    Type* ft = mn.back() == 'D' ? f64() : f32();
    Value* s = readOpnd(in, ops.back(), sb);
    if (!s) return false;
    // int -> double is exact for 32-bit; 64-bit and ->float round by MXCSR (round-to-nearest is checked on entry)
    setLow(ops[0].r.idx, B_.CreateSIToFP(s, ft));
    return true;
  }
  if (mn == "CVTTSD2SI" || mn == "CVTTSD2SI64" || mn == "CVTTSS2SI" || mn == "CVTTSS2SI64") {
    int db = mn.find("64") != std::string::npos ? 64 : 32;
    Type* ft = mn[5] == 'D' ? f64() : f32();
    Value* s = scalarSrc(ops[1], ft);
    if (!s) return false;
    // out of range or NaN gives the "integer indefinite" value 0x80..0
    double lim = db == 64 ? 9223372036854775808.0 : 2147483648.0;
    Value* inRange = B_.CreateAnd(B_.CreateFCmpOLT(s, ConstantFP::get(ft, lim)),
                                  B_.CreateFCmpOGE(s, ConstantFP::get(ft, -lim)));
    Value* conv = B_.CreateFPToSI(B_.CreateSelect(inRange, s, ConstantFP::get(ft, 0.0)), iN(db));
    Value* r = B_.CreateSelect(inRange, conv, ConstantInt::get(iN(db), APInt::getSignedMinValue(db)));
    writeReg(ops[0].r, r);
    return true;
  }
  if (mn == "CVTSD2SS" || mn == "CVTSS2SD") {
    Type* from = mn == "CVTSD2SS" ? f64() : f32();
    Type* to = mn == "CVTSD2SS" ? f32() : f64();
    Value* s = scalarSrc(ops.back(), from);
    if (!s) return false;
    Value* r;
    if (opt_.fpStrict)  // NaN conversion (quieting, payload) as the hardware does it
      r = fpAsm(mn == "CVTSD2SS" ? "fcvt ${0:s}, ${1:d}" : "fcvt ${0:d}, ${1:s}", to, {s});
    else r = mn == "CVTSD2SS" ? B_.CreateFPTrunc(s, to) : B_.CreateFPExt(s, to);
    setLow(ops[0].r.idx, r);
    return true;
  }
  if (mn == "CVTDQ2PD") {
    Value* a = vecSrc(ops[1], v4i32());
    if (!a) return false;
    Value* lo = B_.CreateShuffleVector(a, a, ArrayRef<int>{0, 1});
    setXmm(ops[0].r.idx, B_.CreateSIToFP(lo, v2f64()));
    return true;
  }
  if (mn == "CVTPS2PD") {
    Value* a = vecSrc(ops[1], v4f32());
    if (!a) return false;
    Value* lo = B_.CreateShuffleVector(a, a, ArrayRef<int>{0, 1});
    setXmm(ops[0].r.idx, opt_.fpStrict ? fpAsm("fcvtl ${0}.2d, ${1}.2s", v2f64(), {lo}) : B_.CreateFPExt(lo, v2f64()));
    return true;
  }
  if (mn == "CVTPD2PS") {
    Value* a = vecSrc(ops[1], v2f64());
    if (!a) return false;
    Type* v2f32 = FixedVectorType::get(f32(), 2);
    Value* t = opt_.fpStrict ? fpAsm("fcvtn ${0}.2s, ${1}.2d", v2f32, {a}) : B_.CreateFPTrunc(a, v2f32);
    Value* z = Constant::getNullValue(FixedVectorType::get(f32(), 2));
    setXmm(ops[0].r.idx, B_.CreateShuffleVector(t, z, ArrayRef<int>{0, 1, 2, 3}));
    return true;
  }
  if (mn == "CVTDQ2PS") {
    Value* a = vecSrc(ops[1], v4i32());
    if (!a) return false;
    setXmm(ops[0].r.idx, B_.CreateSIToFP(a, v4f32()));
    return true;
  }
  return false;
}

// ------------------------------------------------------------------------------------------------ driver
bool FnLifter::emit() {
  char sym[64];
  snprintf(sym, sizeof sym, "%s%x", opt_.prefix.c_str(), res_.rva);
  res_.symbol = sym;
  FunctionType* ft = FunctionType::get(i32(), {PointerType::getUnqual(ctx_)}, false);
  F_ = m_.getFunction(sym);
  if (!F_) F_ = Function::Create(ft, GlobalValue::ExternalLinkage, sym, &m_);
  F_->addFnAttr(Attribute::NoUnwind);  // lifted code raises no exceptions: #DE/#GP cases deoptimize first
  // noalias on the state block. Proof obligation: no guest memory access made while this function runs touches the
  // block. The block is the entry thunk's (or a lifted caller's) private stack memory, placed below the guest RSP by
  // more than the deepest guest frame of the lifted call tree (manifest: stackNeed). Under the Windows x64 ABI, stack
  // memory below RSP belongs to no one (the OS may overwrite it at any time), so a guest access can reach it only by
  // first moving RSP below it; lifted code moves RSP only by statically known amounts within that reserve. Lifted
  // callees receive pointers based on this argument, which noalias allows. Disable with stateNoAlias=false.
  if (opt_.stateNoAlias) F_->addParamAttr(0, Attribute::NoAlias);
  st_ = F_->getArg(0);
  // Load address of the guest module, set by the loader before any entry runs.
  imgBase_ = m_.getGlobalVariable(opt_.prefix + "image_base");
  if (!imgBase_)
    imgBase_ = new GlobalVariable(m_, i64(), false, GlobalValue::ExternalLinkage, ConstantInt::get(i64(), 0),
                                  opt_.prefix + "image_base");

  BasicBlock* entry = BasicBlock::Create(ctx_, "entry", F_);
  B_.SetInsertPoint(entry);
  const char* rn[16] = {"rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi",
                        "r8", "r9", "r10", "r11", "r12", "r13", "r14", "r15"};
  for (int i = 0; i < 16; i++) {
    gpr_[i] = B_.CreateAlloca(i64(), nullptr, rn[i]);
    xmm_[i] = B_.CreateAlloca(i128(), nullptr, "xmm" + std::to_string(i));
  }
  const char* fn[NFLAGS] = {"cf", "pf", "af", "zf", "sf", "of"};
  for (int f = 0; f < NFLAGS; f++) flag_[f] = B_.CreateAlloca(i1(), nullptr, fn[f]);
  if (promote_ && frameSize_) {
    frame_ = B_.CreateAlloca(ArrayType::get(i8(), (uint64_t)frameSize_), nullptr, "guest_frame");
    frame_->setAlignment(Align(16));
  }
  callSt_ = nullptr;
  if (A_.hasCalls) {
    callSt_ = B_.CreateAlloca(ArrayType::get(i8(), kStateSize), nullptr, "callee_state");
    callSt_->setAlignment(Align(16));
  }
  for (int i = 0; i < 16; i++) {
    setGpr(i, B_.CreateLoad(i64(), stField(8 * i)));
    LoadInst* l = B_.CreateLoad(i128(), stField(160 + 16 * i));
    l->setAlignment(Align(16));
    B_.CreateStore(l, xmm_[i]);
  }
  for (int f = 0; f < NFLAGS; f++) setFlag(f, B_.getFalse());
  rspEntry_ = gpr(RSP);
  written_ = 0;  // the entry loads above are not changes
  exitStores_.clear();

  frameViolation_ = false;
  emitFailed_.clear();
  lazyIn_.clear();
  std::map<uint64_t, int> npred;  // guest edges, plus the function entry; deopt continuations count (conservative)
  npred[res_.rva]++;
  for (auto& [a, b] : A_.blocks)
    for (uint64_t s2 : b.succs) npred[s2]++;
  for (auto& [a, b] : A_.blocks) {
    char nm[32];
    snprintf(nm, sizeof nm, "g_%llx", (unsigned long long)a);
    bb_[a] = BasicBlock::Create(ctx_, nm, F_);
  }
  B_.CreateBr(bb_.at(res_.rva));

  for (auto& [a, b] : A_.blocks) {
    B_.SetInsertPoint(bb_[a]);
    lazy_.kind = LazyNone;
    if (npred[a] == 1 && lazyIn_.count(a)) {
      lazy_ = lazyIn_[a];
      lazy_.bb = bb_[a];
    }
    if (!A_.rspOff.count(a)) {  // not reachable from the entry
      B_.CreateUnreachable();
      continue;
    }
    bool term = false;
    for (uint64_t ia : b.insns) {
      const Insn& in = A_.insns[ia];
      if (A_.deopt.count(ia)) {
        res_.deoptPoints.push_back((uint32_t)ia);
        res_.unsupported.push_back(A_.deoptWhy[ia]);
        emitDeopt(ia);
        term = true;
        break;
      }
      if (!liftInsn(in, ia + in.len, term)) {
        // Operand shape the emitter does not handle. IR emitted for this instruction so far may have side effects
        // on registers or flags, so this pass is discarded and the next one deoptimizes here from the start.
        emitFailed_.insert(ia);
        B_.CreateUnreachable();
        term = true;
        break;
      }
      if (term) break;
    }
    if (!term) {
      if (b.succs.size() == 1) {
        lazyEdge(b.succs[0]);
        B_.CreateBr(bb_.at(b.succs[0]));
      } else {
        emitDeopt(b.end);
      }
    }
  }
  if (opt_.sparseExit && opt_.stateNoAlias)
    for (auto& [st, reg] : exitStores_)
      if (!(written_ >> reg & 1)) st->eraseFromParent();
  return true;
}

bool FnLifter::run(uint32_t entry) {
  res_.rva = entry;
  if (!discover(entry)) {
    res_.reason = A_.fail;
    return false;
  }
  res_.leaf = !A_.hasCalls;
  // hash of the guest bytes the translation was made from
  std::vector<uint8_t> bytes;
  for (auto& [s, n] : res_.codeRanges) {
    size_t o = bytes.size();
    bytes.resize(o + n);
    pe_.read(s, bytes.data() + o, n);
    for (uint32_t r = s >= 7 ? s - 7 : 0; r < s + n; r++)
      if (pe_.relocDir64.count(r)) {
        res_.reason = "base relocation inside the function's code";
        return false;
      }
  }
  res_.codeHash = sha256Hex(bytes.data(), bytes.size());
  // Analyses and emission until the set of deopt points and the frame decision are stable: an instruction whose
  // operands the emitter rejects becomes a deopt point, which changes what the analyses see.
  bool allowPromote = opt_.promoteFrame;
  for (int pass = 1;; pass++) {
    res_.passes = pass;
    if (pass > 64) {
      res_.reason = "emission did not converge";
      return false;
    }
    if (!opt_.allowDeopt && !A_.deopt.empty()) {
      res_.reason = "unsupported instruction " + A_.deoptWhy.begin()->second;
      return false;
    }
    if (A_.deopt.count(entry)) {  // a function made only of a deopt at its entry is useless
      res_.reason = "first instruction unsupported: " + A_.deoptWhy[entry];
      return false;
    }
    if (!stackAnalysis() || !flagsLiveness() || !gprLiveness()) {
      res_.reason = A_.fail;
      return false;
    }
    frameSize_ = (-A_.minRsp + 15) & ~15;
    if (frameSize_ < 0) frameSize_ = 0;
    promote_ = allowPromote && !A_.frameEscapes && !A_.hasCalls && !A_.dynamicFrameAccess && !A_.straddle;
    res_.frameSize = (uint32_t)frameSize_;
    res_.framePromoted = promote_;
    res_.deoptPoints.clear();
    res_.unsupported.clear();
    res_.foldedConsts.clear();
    res_.preciseDeopts = 0;
    frame_ = nullptr;
    if (F_) F_->deleteBody();
    bb_.clear();
    emit();
    if (!emitFailed_.empty()) {
      for (uint64_t a : emitFailed_) {
        A_.deopt.insert(a);
        A_.deoptWhy[a] = A_.insns[a].name + " (operands)";
      }
      continue;
    }
    if (promote_ && frameViolation_) {
      allowPromote = false;
      continue;
    }
    break;
  }
  std::string err;
  raw_string_ostream os(err);
  if (verifyFunction(*F_, &os)) {
    res_.reason = "IR verification failed: " + err.substr(0, 300);
    return false;
  }
  res_.ok = true;
  return true;
}

Lifter::Lifter(const PEImage& pe, X86Decoder& dec, Module& m, LiftOptions opt) : pe_(pe), dec_(dec), m_(m), opt_(opt) {}

FunctionResult Lifter::lift(uint32_t rva, const std::string& name, const std::set<uint32_t>& known) {
  FunctionResult r;
  r.name = name;
  FnLifter fl(pe_, dec_, m_, opt_, known, r);
  if (!fl.run(rva)) {
    r.ok = false;
    if (Function* f = m_.getFunction(r.symbol)) f->eraseFromParent();
  }
  return r;
}

}  // namespace cnc
