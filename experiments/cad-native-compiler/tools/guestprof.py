#!/usr/bin/env python3
"""guestprof.py SAMPLE.txt PERF.map --drive-c DIR [--top N] [--json OUT]

Guest (x86-64) profile of a process running under Wine + FEX, from two files that need no change to the process:
  * a macOS `/usr/bin/sample` of the Wine process (host PCs, self time from the "Sort by top of stack" section);
  * the perf map FEX writes with FEX_BLOCKJITNAMING=1 (/tmp/perf-<host pid>.map): host JIT range -> guest module+RVA.
Host PCs in JIT code are mapped to the guest instruction, then to the guest function through the module's .pdata
(RUNTIME_FUNCTION) and export names. Samples in native code (ARM64EC Wine DLLs, macOS libraries) are kept by
symbol. Output: functions by self samples, with module, RVA range and the share of all non-idle samples.
"""
import argparse, bisect, json, os, re, struct, sys
from collections import Counter

IDLE = re.compile(r"__workq_kernreturn|mach_msg2_trap|__psynch_cvwait|__ulock_wait|__semwait|kevent|__select|"
                  r"__wait4|poll|nanosleep|__sigsuspend|__recvmsg|__recvfrom")


def top_of_stack(path):
    rows = []
    with open(path, errors="replace") as f:
        on = False
        for line in f:
            if line.startswith("Sort by top of stack"):
                on = True
                continue
            if on:
                if not line.strip() or line.startswith("Binary Images"):
                    break
                m = re.match(r"\s+(.*?)\s+(\d+)\s*$", line)
                if m:
                    rows.append((m.group(1), int(m.group(2))))
    return rows


def load_map(path):
    starts, ends, names = [], [], []
    with open(path, errors="replace") as f:
        for line in f:
            p = line.split(" ", 2)
            if len(p) < 3:
                continue
            try:
                a, n = int(p[0], 16), int(p[1], 16)
            except ValueError:
                continue
            starts.append(a), ends.append(a + n), names.append(p[2].strip())
    order = sorted(range(len(starts)), key=starts.__getitem__)
    return [starts[i] for i in order], [ends[i] for i in order], [names[i] for i in order]


class PE:
    def __init__(self, path):
        d = open(path, "rb").read()
        pe = struct.unpack_from("<I", d, 0x3C)[0]
        nsec, = struct.unpack_from("<H", d, pe + 6)
        optsz, = struct.unpack_from("<H", d, pe + 20)
        opt = pe + 24
        self.secs = []
        for i in range(nsec):
            s = opt + optsz + 40 * i
            vsz, va, rsz, raw = struct.unpack_from("<IIII", d, s + 8)
            self.secs.append((va, max(vsz, rsz), raw))
        self.d = d
        ddir = opt + 112
        exp_rva, _ = struct.unpack_from("<II", d, ddir)
        pdata_rva, pdata_sz = struct.unpack_from("<II", d, ddir + 3 * 8)
        self.funcs = []
        if pdata_rva:
            o = self.off(pdata_rva)
            for i in range(pdata_sz // 12):
                b, e, u = struct.unpack_from("<III", d, o + 12 * i)
                self.funcs.append((b, e))
        self.funcs.sort()
        self.begins = [b for b, _ in self.funcs]
        self.names = {}
        if exp_rva:
            o = self.off(exp_rva)
            nfun, nnames, afun, aname, aord = struct.unpack_from("<IIIII", d, o + 20)
            for i in range(nnames):
                nrva, = struct.unpack_from("<I", d, self.off(aname) + 4 * i)
                ordi, = struct.unpack_from("<H", d, self.off(aord) + 2 * i)
                frva, = struct.unpack_from("<I", d, self.off(afun) + 4 * ordi)
                no = self.off(nrva)
                self.names[frva] = d[no:d.index(b"\0", no)].decode(errors="replace")

    def off(self, rva):
        for va, sz, raw in self.secs:
            if va <= rva < va + sz:
                return raw + rva - va
        raise ValueError(hex(rva))

    def function(self, rva):
        # chained unwind entries split one function into several ranges; the export name (if any) is on the first
        i = bisect.bisect_right(self.begins, rva) - 1
        if i >= 0 and self.funcs[i][0] <= rva < self.funcs[i][1]:
            b = self.funcs[i][0]
            return b, self.funcs[i][1], self.names.get(b)
        # leaf functions need no unwind data: fall back to the nearest export at or below, bounded by the next
        # .pdata entry or export
        starts = sorted(set(self.names) | set(self.begins))
        j = bisect.bisect_right(starts, rva) - 1
        if j >= 0 and starts[j] in self.names:
            end = starts[j + 1] if j + 1 < len(starts) else rva + 1
            return starts[j], end, self.names[starts[j]]
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sample"), ap.add_argument("map")
    ap.add_argument("--drive-c", required=True)
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--json")
    a = ap.parse_args()
    starts, ends, names = load_map(a.map)
    pes = {}
    by_fn, by_mod = Counter(), Counter()
    total = busy = 0
    for label, n in top_of_stack(a.sample):
        total += n
        if IDLE.search(label):
            continue
        busy += n
        m = re.search(r"\[0x([0-9a-f]+)\]", label)
        key = None
        if label.startswith("???") and m:
            pc = int(m.group(1), 16)
            i = bisect.bisect_right(starts, pc) - 1
            if i >= 0 and pc < ends[i]:
                name = names[i]
                g = re.match(r"\\\?\?\\([a-zA-Z]):\\(.*)\+0x([0-9a-f]+)", name)
                if g:
                    mod = g.group(1).lower() + ":\\" + g.group(2)
                    rva = int(g.group(3), 16)
                    if mod not in pes:
                        p = os.path.join(a.drive_c, *g.group(2).split("\\")) if g.group(1).lower() == "c" else None
                        try:
                            pes[mod] = PE(p) if p and os.path.isfile(p) else None
                        except Exception:
                            pes[mod] = None
                    fn = pes[mod].function(rva) if pes[mod] else None
                    base = os.path.basename(g.group(2))
                    key = (base, fn[0], fn[1], fn[2]) if fn else (base, rva, rva, None)
                    by_mod[base] += n
                else:
                    key = ("<fex>", 0, 0, name.split()[0])
                    by_mod["<fex dispatcher/JIT>"] += n
            else:
                key = ("<unmapped JIT>", 0, 0, None)
                by_mod["<unmapped JIT>"] += n
        else:
            mm = re.match(r"(.*?)\s+\(in (.*?)\)", label)
            sym, binary = (mm.group(1), mm.group(2)) if mm else (label, "?")
            key = (binary, 0, 0, sym)
            by_mod[binary] += n
        by_fn[key] += n
    print(f"samples: {total}, non-idle: {busy}")
    print("\nby module (non-idle):")
    for mod, n in by_mod.most_common(12):
        print(f"  {100.0 * n / max(busy, 1):5.1f}%  {n:6d}  {mod}")
    print(f"\ntop functions (self, non-idle):")
    out = []
    for (mod, b, e, name), n in by_fn.most_common(a.top):
        rng = f"rva {b:#x}-{e:#x}" if e else ""
        print(f"  {100.0 * n / max(busy, 1):5.1f}%  {n:6d}  {mod:24s} {rng:22s} {name or ''}")
        out.append({"module": mod, "begin": b, "end": e, "name": name, "samples": n})
    if a.json:
        json.dump({"total": total, "busy": busy, "functions": out}, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
