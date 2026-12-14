// cnc-lift: x86-64 PE functions -> LLVM IR -> optimized AArch64 object + manifest.
//
//   cnc-lift <image.dll> -o <outdir> [--target macos|arm64ec] [--profile hardware-profile.json]
//            [--functions name,name,...] [--no-tso] [--no-promote] [--no-fold] [--no-fp-strict] [--vector-tso]
//            [--no-state-noalias] [--no-lazy-flags] [--no-deopt] [-O0|-O1|-O2|-O3]
//
// Writes <outdir>/lifted.ll (as lifted), opt.ll (after the pipeline), code.s, code.o and manifest.json. The manifest
// holds everything the loader checks before it may use the code: the module hash, the guest bytes each function was
// made from, the read-only data folded into constants, deopt points and the stack reserve each entry needs.
#include <cstdio>
#include <fstream>
#include <functional>
#include <sstream>

#include "lift.h"
#include "llvm/Analysis/CGSCCPassManager.h"
#include "llvm/Analysis/LoopAnalysisManager.h"
#include "llvm/Config/llvm-config.h"
#include "llvm/IR/IRPrintingPasses.h"
#include "llvm/IR/LLVMContext.h"
#include "llvm/IR/LegacyPassManager.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/Verifier.h"
#include "llvm/MC/TargetRegistry.h"
#include "llvm/Passes/PassBuilder.h"
#include "llvm/Support/FileSystem.h"
#include "llvm/Support/FormatVariadic.h"
#include "llvm/Transforms/Utils/Cloning.h"
#include "llvm/Support/JSON.h"
#include "llvm/Support/MemoryBuffer.h"
#include "llvm/Support/TargetSelect.h"
#include "llvm/Support/raw_ostream.h"
#include "llvm/Target/TargetMachine.h"
#include "llvm/Target/TargetOptions.h"
#include "llvm/TargetParser/Triple.h"
#include <mach-o/dyld.h>

using namespace llvm;
using namespace cnc;

static const char* kLifterVersion = "cnc-lift 0.1";

static std::string selfHash() {
  char path[4096];
  uint32_t n = sizeof path;
  if (_NSGetExecutablePath(path, &n) != 0) return "unknown";
  FILE* f = fopen(path, "rb");
  if (!f) return "unknown";
  std::vector<uint8_t> d;
  uint8_t buf[1 << 16];
  size_t k;
  while ((k = fread(buf, 1, sizeof buf, f)) > 0) d.insert(d.end(), buf, buf + k);
  fclose(f);
  return sha256Hex(d.data(), d.size());
}

static std::string hex32(uint32_t v) {
  char b[16];
  snprintf(b, sizeof b, "0x%x", v);
  return b;
}

int main(int argc, char** argv) {
  std::string input, outdir = "out", target = "macos", profile, only;
  LiftOptions opt;
  OptimizationLevel olevel = OptimizationLevel::O3;
  std::string olevelName = "O3";
  int inlineThreshold = 1000;
  for (int i = 1; i < argc; i++) {
    std::string a = argv[i];
    auto next = [&]() -> std::string { return i + 1 < argc ? argv[++i] : ""; };
    if (a == "-o") outdir = next();
    else if (a == "--target") target = next();
    else if (a == "--profile") profile = next();
    else if (a == "--functions") only = next();
    else if (a == "--no-tso") opt.tso = false;
    else if (a == "--no-promote") opt.promoteFrame = false;
    else if (a == "--no-fold") opt.foldReadOnly = false;
    else if (a == "--no-fp-strict") opt.fpStrict = false;
    else if (a == "--vector-tso") opt.vectorTSO = true;
    else if (a == "--no-state-noalias") opt.stateNoAlias = false;
    else if (a == "--no-lazy-flags") opt.lazyFlags = false;
    else if (a == "--inline-threshold") inlineThreshold = atoi(next().c_str());
    else if (a == "--no-deopt") opt.allowDeopt = false;
    else if (a == "--prefix") opt.prefix = next();
    else if (a == "-O0") olevel = OptimizationLevel::O0, olevelName = a.substr(1);
    else if (a == "-O1") olevel = OptimizationLevel::O1, olevelName = a.substr(1);
    else if (a == "-O2") olevel = OptimizationLevel::O2, olevelName = a.substr(1);
    else if (a == "-O3") olevel = OptimizationLevel::O3, olevelName = a.substr(1);
    else if (a[0] != '-') input = a;
    else {
      fprintf(stderr, "unknown option %s\n", a.c_str());
      return 2;
    }
  }
  if (input.empty()) {
    fprintf(stderr, "usage: cnc-lift <image.dll> -o <outdir> [options]\n");
    return 2;
  }
  LLVMInitializeX86TargetInfo();
  LLVMInitializeX86TargetMC();
  LLVMInitializeX86Disassembler();
  LLVMInitializeAArch64TargetInfo();
  LLVMInitializeAArch64Target();
  LLVMInitializeAArch64TargetMC();
  LLVMInitializeAArch64AsmPrinter();
  LLVMInitializeAArch64AsmParser();

  // ---- code generation target from the hardware profile
  std::string cpu = "apple-m4", features;
  std::string profileId = "none";
  if (!profile.empty()) {
    auto buf = MemoryBuffer::getFile(profile);
    if (!buf) {
      fprintf(stderr, "cannot read %s\n", profile.c_str());
      return 1;
    }
    auto j = json::parse((*buf)->getBuffer());
    if (!j) {
      fprintf(stderr, "bad profile json\n");
      return 1;
    }
    profileId = sha256Hex((const uint8_t*)(*buf)->getBufferStart(), (*buf)->getBufferSize()).substr(0, 16);
    if (auto* l = j->getAsObject()->getObject("llvm")) {
      if (auto c = l->getString("cpu")) cpu = c->str();
      if (auto m = l->getString("mattr")) {
        // SME is never used by lifted code (no streaming-mode transitions in the ABI); keep it out of the feature
        // string so no SME-only lowering can appear.
        std::stringstream ss(m->str());
        std::string f;
        while (std::getline(ss, f, ','))
          if (f.rfind("+sme", 0) != 0) features += (features.empty() ? "" : ",") + f;
      }
    }
  }
  std::string tripleStr = target == "arm64ec" ? "arm64ec-pc-windows-msvc" : "arm64-apple-macosx14.0.0";
  Triple triple(tripleStr);
  std::string err;
  const Target* T = TargetRegistry::lookupTarget(triple, err);
  if (!T) {
    fprintf(stderr, "%s\n", err.c_str());
    return 1;
  }
  TargetOptions to;  // no fast-math, default FP environment, no FP contraction
  to.AllowFPOpFusion = FPOpFusion::Strict;
  std::unique_ptr<TargetMachine> tm(T->createTargetMachine(triple, cpu, features, to, Reloc::PIC_, std::nullopt,
                                                           olevel == OptimizationLevel::O0 ? CodeGenOptLevel::None
                                                                                           : CodeGenOptLevel::Aggressive));

  // ---- guest image
  PEImage pe;
  if (!pe.load(input, err)) {
    fprintf(stderr, "%s\n", err.c_str());
    return 1;
  }
  std::string moduleHash = pe.sha256();
  std::map<uint32_t, std::string> funcs;  // rva -> name
  std::set<std::string> want;
  if (!only.empty()) {
    std::stringstream ss(only);
    std::string f;
    while (std::getline(ss, f, ',')) want.insert(f);
  }
  for (auto& [name, rva] : pe.exportsByName)
    if (pe.isExec(rva) && (want.empty() || want.count(name))) funcs[rva] = name;

  // ---- lift to a fixed point: a function that calls a rejected one is lifted again with that call as a deopt
  X86Decoder dec;
  LLVMContext ctx;
  std::unique_ptr<Module> mod;
  std::vector<FunctionResult> results;
  std::set<uint32_t> known;
  for (auto& [rva, n] : funcs) known.insert(rva);
  std::map<uint32_t, FunctionResult> rejected;
  for (;;) {
    mod = std::make_unique<Module>("cnc", ctx);
    mod->setTargetTriple(triple);
    mod->setDataLayout(tm->createDataLayout());
    Lifter lifter(pe, dec, *mod, opt);
    results.clear();
    bool changed = false;
    for (auto& [rva, name] : funcs) {
      if (rejected.count(rva)) {
        results.push_back(rejected[rva]);
        continue;
      }
      FunctionResult r = lifter.lift(rva, name, known);
      if (!r.ok) {
        rejected[rva] = r;
        known.erase(rva);
        changed = true;
      }
      results.push_back(r);
    }
    if (!changed) break;
  }
  if (verifyModule(*mod, &errs())) {
    fprintf(stderr, "module verification failed after lifting\n");
    return 1;
  }
  sys::fs::create_directories(outdir);
  {
    std::error_code ec;
    raw_fd_ostream o(outdir + "/lifted.ll", ec);
    mod->print(o, nullptr);
  }

  // ---- optimization
  LoopAnalysisManager lam;
  FunctionAnalysisManager fam;
  CGSCCAnalysisManager cgam;
  ModuleAnalysisManager mam;
  PipelineTuningOptions pto;
  // Lifted callees are in this module and their out-of-line calls marshal the whole guest state (416 bytes each
  // way); inlining them removes that. Default 1000 (LLVM's O3 default is 250); --inline-threshold changes it.
  pto.InlinerThreshold = inlineThreshold;
  PassBuilder pb(tm.get(), pto);
  pb.registerModuleAnalyses(mam);
  pb.registerCGSCCAnalyses(cgam);
  pb.registerFunctionAnalyses(fam);
  pb.registerLoopAnalyses(lam);
  pb.crossRegisterProxies(lam, fam, cgam, mam);
  ModulePassManager mpm = olevel == OptimizationLevel::O0 ? pb.buildO0DefaultPipeline(olevel)
                                                          : pb.buildPerModuleDefaultPipeline(olevel);
  mpm.run(*mod, mam);
  if (verifyModule(*mod, &errs())) {
    fprintf(stderr, "module verification failed after optimization\n");
    return 1;
  }
  {
    std::error_code ec;
    raw_fd_ostream o(outdir + "/opt.ll", ec);
    mod->print(o, nullptr);
  }
  for (auto kind : {CodeGenFileType::AssemblyFile, CodeGenFileType::ObjectFile}) {
    std::error_code ec;
    std::string path = outdir + (kind == CodeGenFileType::ObjectFile ? "/code.o" : "/code.s");
    raw_fd_ostream o(path, ec, sys::fs::OF_None);
    legacy::PassManager pm;
    if (tm->addPassesToEmitFile(pm, o, nullptr, kind)) {
      fprintf(stderr, "cannot emit %s\n", path.c_str());
      return 1;
    }
    std::unique_ptr<Module> clone = CloneModule(*mod);
    pm.run(*clone);
  }

  // ---- stack reserve: the deepest guest frame chain below an entry (direct calls between lifted functions)
  std::map<uint32_t, const FunctionResult*> byRva;
  for (auto& r : results)
    if (r.ok) byRva[r.rva] = &r;
  std::map<uint32_t, int64_t> need;
  std::function<int64_t(uint32_t, int)> stackNeed = [&](uint32_t rva, int depth) -> int64_t {
    if (depth > 64) return -1;  // recursion: unbounded
    auto it = need.find(rva);
    if (it != need.end()) return it->second;
    const FunctionResult* r = byRva[rva];
    int64_t n = r->frameSize, deepest = 0;
    for (uint32_t c : r->callees)
      if (byRva.count(c)) {
        int64_t cn = stackNeed(c, depth + 1);
        if (cn < 0) return need[rva] = -1;
        deepest = std::max<int64_t>(deepest, 8 + cn);
      }
    return need[rva] = n + deepest;
  };

  // ---- manifest
  std::string optString = std::string("tso=") + (opt.tso ? "1" : "0") + ",promote=" + (opt.promoteFrame ? "1" : "0") +
                          ",fold=" + (opt.foldReadOnly ? "1" : "0") + ",fpstrict=" + (opt.fpStrict ? "1" : "0") +
                          ",vtso=" + (opt.vectorTSO ? "1" : "0") + ",noalias=" + (opt.stateNoAlias ? "1" : "0") + ",lazyflags=" + (opt.lazyFlags ? "1" : "0") +
                          ",deopt=" + (opt.allowDeopt ? "1" : "0") + ",opt=" + olevelName +
                          ",inline=" + std::to_string(inlineThreshold);
  // The lifter's own binary is part of the key: a rebuilt lifter never reuses artifacts of an older one.
  std::string lifterHash = selfHash();
  std::string keySrc = std::string(kLifterVersion) + "|" + lifterHash + "|" + moduleHash + "|" + tripleStr + "|" +
                       cpu + "|" + features + "|" + optString + "|" + LLVM_VERSION_STRING;
  std::string cacheKey = sha256Hex((const uint8_t*)keySrc.data(), keySrc.size());
  json::Array fns;
  unsigned ok = 0;
  for (auto& r : results) {
    json::Object f;
    f["name"] = r.name;
    f["rva"] = hex32(r.rva);
    f["ok"] = r.ok;
    if (!r.ok) {
      f["reason"] = r.reason;
      fns.push_back(std::move(f));
      continue;
    }
    ok++;
    f["symbol"] = r.symbol;
    json::Array ranges;
    for (auto& [s, n] : r.codeRanges) ranges.push_back(json::Array{hex32(s), (int64_t)n});
    f["code_ranges"] = std::move(ranges);
    f["code_sha256"] = r.codeHash;
    json::Array consts;
    std::set<std::pair<uint32_t, uint32_t>> seen;
    for (auto& c : r.foldedConsts) {
      if (!seen.insert({c.rva, c.size}).second) continue;
      std::vector<uint8_t> b(c.size);
      pe.read(c.rva, b.data(), c.size);
      consts.push_back(json::Object{{"rva", hex32(c.rva)}, {"size", (int64_t)c.size},
                                    {"sha256", sha256Hex(b.data(), b.size())}});
    }
    f["folded_consts"] = std::move(consts);
    json::Array dps;
    for (size_t i = 0; i < r.deoptPoints.size(); i++)
      dps.push_back(json::Object{{"rva", hex32(r.deoptPoints[i])}, {"why", r.unsupported[i]}});
    f["deopt_points"] = std::move(dps);
    f["precise_deopts"] = (int64_t)r.preciseDeopts;
    f["frame_size"] = (int64_t)r.frameSize;
    f["stack_need"] = stackNeed(r.rva, 0);
    f["frame_promoted"] = r.framePromoted;
    f["leaf"] = r.leaf;
    f["guest_insns"] = (int64_t)r.guestInsns;
    f["entry_live_gprs"] = hex32(r.entryLiveGprs);
    f["passes"] = (int64_t)r.passes;
    json::Array cs;
    for (uint32_t c : r.callees) cs.push_back(hex32(c));
    f["callees"] = std::move(cs);
    fns.push_back(std::move(f));
  }
  json::Object man{
      {"format", 1},
      {"lifter", kLifterVersion},
      {"lifter_sha256", lifterHash},
      {"llvm", LLVM_VERSION_STRING},
      {"module", json::Object{{"path", input},
                              {"sha256", moduleHash},
                              {"preferred_base", (int64_t)pe.imageBase},
                              {"size_of_image", (int64_t)pe.sizeOfImage}}},
      {"target", json::Object{{"triple", tripleStr}, {"cpu", cpu}, {"features", features}, {"profile_id", profileId}}},
      {"options", optString},
      {"cache_key", cacheKey},
      {"functions", std::move(fns)},
  };
  {
    std::error_code ec;
    raw_fd_ostream o(outdir + "/manifest.json", ec);
    o << formatv("{0:2}", json::Value(std::move(man))) << "\n";
  }
  {  // C table of the entries, for loaders and test harnesses
    std::error_code ec;
    raw_fd_ostream o(outdir + "/entries.h", ec);
    o << "// generated by " << kLifterVersion << "\n#pragma once\n#include \"cnc_state.h\"\n";
    o << "extern uint64_t " << opt.prefix << "image_base;\n";
    for (auto& r : results)
      if (r.ok) o << "int " << r.symbol << "(CNCState*);\n";
    o << "static const struct { const char* name; uint32_t rva; uint32_t stack_need; int (*fn)(CNCState*); } "
      << opt.prefix << "entries[] = {\n";
    for (auto& r : results)
      if (r.ok)
        o << "  {\"" << r.name << "\", " << hex32(r.rva) << ", " << stackNeed(r.rva, 0) << ", " << r.symbol << "},\n";
    o << "  {0, 0, 0, 0}};\n";
  }
  printf("%u/%zu functions lifted; cache key %s\n", ok, results.size(), cacheKey.substr(0, 16).c_str());
  for (auto& r : results) {
    if (r.ok)
      printf("  ok   %-22s rva=%-8s insns=%-4u deopts=%zu(precise %u) frame=%u%s%s passes=%u\n", r.name.c_str(),
             hex32(r.rva).c_str(), r.guestInsns, r.deoptPoints.size(), r.preciseDeopts, r.frameSize,
             r.framePromoted ? " promoted" : "", r.leaf ? " leaf" : "", r.passes);
    else printf("  FAIL %-22s %s\n", r.name.c_str(), r.reason.c_str());
  }
  return 0;
}
