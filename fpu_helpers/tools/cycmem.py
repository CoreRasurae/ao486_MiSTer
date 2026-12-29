#!/usr/bin/env python3
"""cycmem.py - cycles of the memory forms by raw operand class, before and after a change.

  tools/cycmem.py <before_trace_dir> <after_trace_dir> [<stim_dir>]

For every memory-form arithmetic / compare file (stim_mem_d8, stim_mem_dc,
... stim_mem_df) and the memory loads (stim_FLDM32, stim_FLDM64): the maximum
cycles per /digit (opcode) and raw operand class (denormal / other), and how
many vectors got slower or faster.  The opcode budget check (cyc_table.py)
skips the memory-form files and only looks at maxima, so a change that costs
one word on every operand of one form is invisible to it - this table caught
a stray goto word on the m32 compare forms (FPU_LUT_reduction.md 49.10).
The bench numbers vectors by file line, comment lines included.
"""
import collections
import os
import sys

NAMES = {0: "FADD", 1: "FMUL", 2: "FCOM", 3: "FCOMP", 4: "FSUB", 5: "FSUBR", 6: "FDIV", 7: "FDIVR"}


def cycles(path):
    d = {}
    for l in open(path):
        if l.startswith("CYCLES"):
            p = l.split()
            d[int(p[1])] = int(p[2])
    return d


def cls(opa, is64):
    if is64:
        return "denormal" if ((opa >> 52) & 0x7FF) == 0 and (opa & ((1 << 52) - 1)) else "other"
    return "denormal" if ((opa >> 23) & 0xFF) == 0 and (opa & 0x7FFFFF) else "other"


def main():
    before, after = sys.argv[1], sys.argv[2]
    stim = sys.argv[3] if len(sys.argv) > 3 else "/work/fpuwork/stim"
    files = sorted(f[:-6] for f in os.listdir(before) if f.endswith(".trace")
                   and (f.startswith("stim_mem_") or f in ("stim_FLDM32.trace", "stim_FLDM64.trace")))
    print("%-13s %-7s %-9s %6s %8s %8s %7s %7s" % ("file", "op", "operand", "vecs", "max old", "max new", "slower", "faster"))
    for name in files:
        is64 = name.endswith("c") or name.endswith("e") or "M64" in name
        ob, nb = cycles(os.path.join(before, name + ".trace")), cycles(os.path.join(after, name + ".trace"))
        rows = collections.defaultdict(lambda: [0, 0, 0, 0, 0])
        for i, l in enumerate(open(os.path.join(stim, name + ".hex")), 1):
            p = l.split()
            if not p or p[0].startswith("//"):
                continue
            if i not in ob or i not in nb:
                continue
            fop, opa = int(p[0], 16), int(p[1], 16)
            op = "FLD" if name.startswith("stim_FLDM") else NAMES.get((fop >> 3) & 7, "?")
            k = (op, cls(opa, is64))
            r = rows[k]
            r[0] += 1
            r[1] = max(r[1], ob[i])
            r[2] = max(r[2], nb[i])
            if nb[i] > ob[i]:
                r[3] += 1
            if nb[i] < ob[i]:
                r[4] += 1
        for k in sorted(rows):
            r = rows[k]
            print("%-13s %-7s %-9s %6d %8d %8d %7d %7d" % (name[5:], k[0], k[1], r[0], r[1], r[2], r[3], r[4]))


if __name__ == "__main__":
    main()
