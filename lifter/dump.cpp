// Developer tool: print LLVM opcode names and raw MCInst operands for exported functions of a PE.
#include <cstdio>
#include "decode.h"
#include "pe.h"
#include "llvm/Support/TargetSelect.h"
#include "llvm/MC/MCInst.h"
using namespace cnc;
int main(int argc, char** argv) {
  LLVMInitializeX86TargetInfo(); LLVMInitializeX86TargetMC(); LLVMInitializeX86Disassembler();
  PEImage pe; std::string err;
  if (!pe.load(argv[1], err)) { fprintf(stderr, "%s\n", err.c_str()); return 1; }
  X86Decoder d;
  for (auto& [name, rva] : pe.exportsByName) {
    if (argc > 2 && name != argv[2]) continue;
    auto* rf = pe.functionFor(rva);
    uint32_t end = rf ? rf->end : rva + 256;
    printf("== %s rva=%#x end=%#x pdata=%d alloc=%u flags=%u\n", name.c_str(), rva, end, rf != nullptr, rf ? rf->frameAlloc : 0, rf ? rf->unwindFlags : 0);
    for (uint32_t a = rva; a < end;) {
      uint8_t buf[16]; pe.read(a, buf, 16);
      Insn in; if (!d.decode(buf, 16, a, in)) { printf("  %#x: <bad>\n", a); break; }
      printf("  %#x: %-28s %-18s", a, d.text(in).c_str(), in.name.c_str());
      for (unsigned i = 0; i < in.mi.getNumOperands(); i++) {
        auto& op = in.mi.getOperand(i);
        if (op.isReg()) printf(" r:%s", d.regName(op.getReg()).c_str());
        else if (op.isImm()) printf(" i:%lld", (long long)op.getImm());
        else printf(" ?");
      }
      printf("%s\n", in.lock ? " LOCK" : "");
      a += in.len;
    }
  }
}
