// x86-64 instruction decoding through LLVM's own X86 MC disassembler (the decoder llvm-objdump uses).
#pragma once
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "llvm/MC/MCInst.h"

namespace llvm {
class MCDisassembler;
class MCInstrInfo;
class MCRegisterInfo;
class MCSubtargetInfo;
class MCInstPrinter;
class MCContext;
class MCAsmInfo;
class Target;
class MCTargetOptions;
}  // namespace llvm

namespace cnc {

struct Insn {
  uint64_t addr = 0;  // guest RVA
  uint32_t len = 0;
  llvm::MCInst mi;
  std::string name;   // LLVM opcode name, e.g. ADD64rr
  bool lock = false, rep = false, repne = false;
};

class X86Decoder {
 public:
  X86Decoder();
  ~X86Decoder();
  bool ok() const { return dis_ != nullptr; }
  // Decodes one instruction at `rva` from `bytes` (at least 15 bytes or up to the end of the code).
  bool decode(const uint8_t* bytes, size_t avail, uint64_t rva, Insn& out);
  std::string regName(unsigned reg) const;
  std::string text(const Insn& in) const;  // AT&T text for reports
  const llvm::MCInstrInfo& mii() const { return *mii_; }

 private:
  const llvm::Target* target_ = nullptr;
  std::unique_ptr<llvm::MCRegisterInfo> mri_;
  std::unique_ptr<llvm::MCAsmInfo> mai_;
  std::unique_ptr<llvm::MCSubtargetInfo> sti_;
  std::unique_ptr<llvm::MCInstrInfo> mii_;
  std::unique_ptr<llvm::MCContext> ctx_;
  std::unique_ptr<llvm::MCDisassembler> dis_;
  std::unique_ptr<llvm::MCInstPrinter> printer_;
  std::unique_ptr<llvm::MCTargetOptions> mto_;
};

}  // namespace cnc
