#include "decode.h"

#include "llvm/Config/llvm-config.h"
#include "llvm/MC/MCAsmInfo.h"
#include "llvm/MC/MCContext.h"
#include "llvm/MC/MCDisassembler/MCDisassembler.h"
#include "llvm/MC/MCInstPrinter.h"
#include "llvm/MC/MCInstrInfo.h"
#include "llvm/MC/MCRegisterInfo.h"
#include "llvm/MC/MCSubtargetInfo.h"
#include "llvm/MC/MCTargetOptions.h"
#include "llvm/MC/TargetRegistry.h"
#include "llvm/Support/raw_ostream.h"
#include "llvm/TargetParser/Triple.h"

namespace cnc {

X86Decoder::X86Decoder() {
  std::string err;
  llvm::Triple tt("x86_64-pc-windows-msvc");
  target_ = llvm::TargetRegistry::lookupTarget(tt, err);
  if (!target_) return;
  mri_.reset(target_->createMCRegInfo(tt));
  mto_ = std::make_unique<llvm::MCTargetOptions>();
  mai_.reset(target_->createMCAsmInfo(*mri_, tt, *mto_));
  // Decode the whole ISA the disassembler knows; the lifter decides what it supports.
  sti_.reset(target_->createMCSubtargetInfo(tt, "x86-64", "+avx2,+fma,+bmi,+bmi2,+lzcnt,+popcnt,+sse4.2,+avx512f"));
  mii_.reset(target_->createMCInstrInfo());
#if LLVM_VERSION_MAJOR >= 23
  ctx_ = std::make_unique<llvm::MCContext>(tt, *mai_, *mri_, *sti_);
#else
  ctx_ = std::make_unique<llvm::MCContext>(tt, mai_.get(), mri_.get(), sti_.get());
#endif
  dis_.reset(target_->createMCDisassembler(*sti_, *ctx_));
  printer_.reset(target_->createMCInstPrinter(tt, 0 /*AT&T*/, *mai_, *mii_, *mri_));
}

X86Decoder::~X86Decoder() = default;

bool X86Decoder::decode(const uint8_t* bytes, size_t avail, uint64_t rva, Insn& out) {
  uint64_t size = 0;
  out = Insn();
  out.addr = rva;
  // Prefixes the MC layer folds into flags: record LOCK/REP for the lifter.
  for (size_t i = 0; i < avail && i < 15; i++) {
    uint8_t b = bytes[i];
    if (b == 0xF0) out.lock = true;
    else if (b == 0xF3) out.rep = true;
    else if (b == 0xF2) out.repne = true;
    else if (b == 0x66 || b == 0x67 || b == 0x2E || b == 0x3E || b == 0x26 || b == 0x36 || b == 0x64 || b == 0x65)
      ;
    else break;
  }
  auto st = dis_->getInstruction(out.mi, size, llvm::ArrayRef<uint8_t>(bytes, avail), rva, llvm::nulls());
  if (st != llvm::MCDisassembler::Success || size == 0) return false;
  out.len = (uint32_t)size;
  out.name = mii_->getName(out.mi.getOpcode()).str();
  // The MC disassembler returns LOCK/REP/REPNE as one-byte pseudo-instructions when it does not fold them into the
  // following opcode; x86 executes prefix + instruction as one instruction, so merge them here.
  if ((out.name == "LOCK_PREFIX" || out.name == "REP_PREFIX" || out.name == "REPNE_PREFIX") && size == 1 && avail > 1) {
    bool lock = out.lock, rep = out.rep, repne = out.repne;
    Insn rest;
    if (!decode(bytes + 1, avail - 1, rva + 1, rest) || rest.len + 1 > 15) return false;
    out = rest;
    out.addr = rva;
    out.len = rest.len + 1;
    out.lock = lock || rest.lock;
    out.rep = rep || rest.rep;
    out.repne = repne || rest.repne;
  }
  return true;
}

std::string X86Decoder::regName(unsigned reg) const { return reg ? mri_->getName(reg) : ""; }

std::string X86Decoder::text(const Insn& in) const {
  std::string s;
  llvm::raw_string_ostream os(s);
  printer_->printInst(&in.mi, in.addr, "", *sti_, os);
  os.flush();
  size_t b = s.find_first_not_of(" \t");
  return b == std::string::npos ? s : s.substr(b);
}

}  // namespace cnc
