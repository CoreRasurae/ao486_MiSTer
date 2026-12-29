#!/usr/bin/env python3
"""ucensus.py - which datapath features does the assembled microcode USE?

  tools/ucensus.py [<listing>]      (default /work/fpuwork/v2/fpu_ucode.lst)

Decodes every live word of the assembler listing and counts a multiplexer's
input only in words whose result / flags / capture / shifter actually consume
that multiplexer's output (a raw field count overstates: the default code of a
field appears in every word that does not use it).  Reports, per datapath
feature, the inputs that are used and those that are not - the first half of a
trim decision; the second half is whether an opcode still to be implemented
needs the input (FPU_LUT_reduction.md 49.9: "unused today" is not "unneeded").

A datapath feature that no microword selects still exists for static timing
and for the synthesiser only as far as its inputs are constants: unused inputs
of a wide multiplexer cost little (the A-side data-in multiplexer shrank from
32 to 4 sources for 20 LUTs, 49.9) - measure, do not estimate.
"""

import os, re, sys, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fpu_isa as I
FIELDS, CONSTS = I.FIELDS, I.CONSTS
def names(prefix):
    d = collections.defaultdict(list)
    for k, v in CONSTS.items():
        if k.startswith(prefix + "_"):
            d[v].append(k[len(prefix) + 1:])
    return d
words = {}
for l in open(sys.argv[1] if len(sys.argv) > 1 else "/work/fpuwork/v2/fpu_ucode.lst"):
    m = re.match(r"^(?:<[^>]*> )?\s*(\d+): ([0-9a-f]{36})\s", l)
    if m and "padding" not in l:
        words[int(m.group(1))] = int(m.group(2), 16)
def f(w, name):
    hi, lo = FIELDS[name]; return (w >> lo) & ((1 << (hi - lo + 1)) - 1)
def show(title, cnt, prefix):
    nm = names(prefix); tot = sum(cnt.values())
    used = sorted(k for k in cnt if cnt[k])
    allv = sorted(names(prefix))
    print("%-52s used: %s" % (title, ", ".join("%s(%d)" % ("/".join(names(prefix)[v]), cnt[v]) for v in used)))
    print("%-52s NOT used: %s" % ("", ", ".join("/".join(names(prefix)[v]) for v in allv if v not in used) or "-"))
C = collections.defaultdict(collections.Counter)
for a, w in words.items():
    alu, bsel, din, dina = f(w, "ALUOP"), f(w, "BSEL"), f(w, "DINSEL"), f(w, "DINA")
    aop = (f(w, "ASEL2") << 1) | f(w, "ASEL")
    we, wsrc, fl, wdpass, shb, cap, shen, mul = f(w, "WE"), f(w, "WSRC"), f(w, "FL"), f(w, "WDPASS"), f(w, "SHB"), f(w, "CAP"), f(w, "SHEN") if "SHEN" in FIELDS else f(w, "SHEN"), f(w, "MUL")
    result_used = (we and not wsrc) or fl
    uses_b = result_used and alu not in (CONSTS["ALU_A"],)        # every op but "pass A" reads B
    uses_a = result_used and alu != CONSTS["ALU_B"]               # every op but "pass B" reads A
    if uses_b:                       C["ALU B source (BSEL)"][bsel] += 1
    if uses_b and bsel == CONSTS["BSEL_DIN"]:
        C["data-in B, as ALU operand (DINSEL with BSEL=DIN)"][din] += 1
    if wdpass == 1:                  C["data-in B, write-data pass (WDPASS=1)"][din] += 1
    if shb:                          C["data-in B, shifter low word (SHB)"][din] += 1
    if cap in (2, 3):                C["data-in B, capture CB (CAP=2/3)"][din] += 1
    if aop == 1:                     C["data-in A, shifter high word / LZC (ASEL=1)"][dina] += 1
    if wdpass == 2:                  C["data-in A, write-data pass (WDPASS=2)"][dina] += 1
    if cap in (1, 3):                C["data-in A, capture CA (CAP=1/3)"][dina] += 1
    if result_used:                  C["ALU operation with a used result / flags"][alu] += 1
    if uses_a:                       C["A operand select (0 WRF[A], 1 data-in A, 2 CA, 3 CB)"][aop] += 1
    if shen or wsrc:                 C["shift amount source (SHAMT, when the shifter runs)"][f(w, "SHAMT")] += 1
    if we:                           C["destination class (0..15 WRF, 16..31 I/O)"]["WRF" if f(w, "DADR") < 16 else "IO"] += 1
for t in ("ALU operation with a used result / flags", "ALU B source (BSEL)", "data-in B, as ALU operand (DINSEL with BSEL=DIN)",
          "data-in B, write-data pass (WDPASS=1)", "data-in B, shifter low word (SHB)", "data-in B, capture CB (CAP=2/3)",
          "data-in A, shifter high word / LZC (ASEL=1)", "data-in A, write-data pass (WDPASS=2)", "data-in A, capture CA (CAP=1/3)",
          "A operand select (0 WRF[A], 1 data-in A, 2 CA, 3 CB)", "shift amount source (SHAMT, when the shifter runs)"):
    pre = {"ALU operation with a used result / flags": "ALU", "ALU B source (BSEL)": "BSEL"}.get(
        t, "DIN" if t.startswith("data-in B") else ("DIN" if t.startswith("data-in A") else None))
    show(t, C[t], pre) if pre else print("%-52s %s" % (t, ", ".join("%s=%d" % kv for kv in sorted(C[t].items()))))
print("%-52s %s" % ("destination class", ", ".join("%s=%d" % kv for kv in sorted(C["destination class (0..15 WRF, 16..31 I/O)"].items()))))
