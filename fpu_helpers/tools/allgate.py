#!/usr/bin/env python3
"""allgate.py - the all-opcodes gate of the microcoded FPU (FPU_LUT_reduction.md 51.7).

  tools/allgate.py <ref.trace> <new.trace> <stim.hex> [-v] [--listing <fpu_ucode.lst>] [--entry <fpu_entry.v>]

The stimulus holds every one of the 2048 FOPs and was traced with +CLEAR=1
(every vector starts from the same state), so a mismatch is its own opcode's,
never a cascade of an earlier one.  Every differing vector is classified with
two references:

  * the opcode table of the Intel 80387 manual (i387_table.py): instruction
    or reserved;
  * v2's decode (entry table + slot tables): the routine it runs, `illegal`
    when it answers "reserved".

Verdicts:
  IMPLEMENTED      an instruction that v2 decodes - a differing vector FAILS
  MIS-DECODED      a reserved encoding that v2 runs as an instruction - FAILS
  unimplemented    an instruction v2 answers as reserved - expected until its
                   bring-up step (listed, not a failure)
  ORACLE DEViates  a reserved encoding on which the reference is not v2's
                   "reserved" answer (IE + QNaN indefinite, no stack change):
                   v2 is right by the manual; the oracle needs a rule.
Exit 1 on IMPLEMENTED or MIS-DECODED differences.
"""
import argparse
import collections
import os
import re
import sys

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
VAL_ROOT = os.path.normpath(os.path.join(TOOLS_DIR, ".."))
HARNESS = os.path.join(VAL_ROOT, "harness")
REPO_ROOT = os.path.normpath(os.path.join(VAL_ROOT, "..", ".."))

# Opcodes whose reference is the compiled Bochs model (check_x87_vpi.cc /
# tools/golden.sh), not the pre-v2 oracle (same decode table as is_model_fop
# in tb_trace.v).  Since step 9 every consuming arithmetic / compare / load /
# store / math opcode implements the full Intel 80387 / Bochs unmasked
# exception and denormal rules, which the pre-v2 oracle does not model; a
# differing vector of one of these is reported as golden-gated here while
# tools/golden.sh checks every vector of it in simulation against libx87gold.a.
def _golden_ops():
    s = set()
    for f in range(2048):
        e, mod, r, rm = (f >> 8) & 7, (f >> 6) & 3, (f >> 3) & 7, f & 7
        if mod != 3:
            if e in (0, 2, 4, 6):
                s.add(f)
            elif e in (1, 5) and r in (0, 2, 3):
                s.add(f)
            elif e == 3 and r in (0, 2, 3, 5, 7):
                s.add(f)
            elif e == 7 and r != 1:
                s.add(f)
        else:
            if e == 0:
                s.add(f)
            elif e == 4 and r not in (2, 3):
                s.add(f)
            elif e == 6 and (f == 0x6D9 or r not in (2, 3)):
                s.add(f)
            elif e == 2 and f == 0x2E9:
                s.add(f)
            elif e == 1 and (f in (0x1E0, 0x1E1, 0x1E4, 0x1E5)
                             or (r == 5 and rm <= 6)
                             or (0x1F0 <= f <= 0x1FF and f not in (0x1F6, 0x1F7))):
                s.add(f)
            elif e == 5 and 2 <= r <= 5:
                s.add(f)
    return s


GOLDEN_OPS = _golden_ops()


def load_trace(path):
    d = {}
    for l in open(path):
        if l.startswith("TRACE"):
            p = l.split()
            d[int(p[1])] = p[2:]
    return d


def fop_status(listing, entry_v):
    """FOP -> routine label of v2 ('illegal' = reserved), from fpu_entry.v + the listing."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import i387_table as T
    return T.v2_status(entry_v, listing)


def manual_table(path):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import i387_table as T
    man, _ = T.parse_table(path)
    if len(man) != 2048:
        sys.exit("allgate: the manual table %s was not understood (%d entries)" % (path, len(man)))
    return man


def opcode_names():
    """(kind, esc, reg[, rm]) -> mnemonic, from the harness opcode database."""
    sys.path.insert(0, HARNESS)
    import x87_opcodes as X
    names = {}
    for mn, op in X.OPS.items():
        kind, val = op["fop"]
        if kind in ("mem", "fix"):
            fs = [val]
        else:
            fs = [val + i for i in range(8)]
        for f in fs:
            esc, reg, mod, rm = (f >> 8) & 7, (f >> 3) & 7, (f >> 6) & 3, f & 7
            k = ("m", esc, reg) if mod != 3 else ("r", esc, reg, rm)
            names.setdefault(k, mn)
    return names, X


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ref"); ap.add_argument("new"); ap.add_argument("stim")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--listing", default="/work/fpuwork/v2/fpu_ucode.lst")
    ap.add_argument("--manual", default="/work/fpuwork/intel_80387_PRM_1987.txt")
    ap.add_argument("--entry", default=os.path.join(REPO_ROOT, "rtl", "ao486", "fpu", "fpu_entry.v"))
    a = ap.parse_args()
    ref, new = load_trace(a.ref), load_trace(a.new)
    vecs = {}
    for i, l in enumerate(open(a.stim), 1):
        if l.strip() and not l.startswith("//"):
            vecs[i] = l.split()
    st = fop_status(a.listing, a.entry)
    man = manual_table(a.manual)
    names, X = opcode_names()
    grp = collections.OrderedDict()      # fop -> [vectors, mismatches]
    for ln, v in sorted(vecs.items()):
        fop = int(v[0], 16)
        g = grp.setdefault(fop, [0, 0])
        g[0] += 1
        if ln not in new or ref.get(ln) != new[ln]:
            g[1] += 1
    n_impl_bad, n_mis, n_unimpl, n_orc, n_gold = 0, 0, 0, 0, 0
    rows, un, orc, gold = [], collections.Counter(), collections.Counter(), []
    for fop, (n, bad) in grp.items():
        esc, reg, mod, rm = (fop >> 8) & 7, (fop >> 3) & 7, (fop >> 6) & 3, fop & 7
        instr = man[fop][0] is not None
        mn = man[fop][0] or "(reserved)"
        enc = ("D%X /%d mod=%d" % (8 + esc, reg, mod)) if mod != 3 else ("D%X %X" % (8 + esc, 0xC0 | (reg << 3) | rm))
        if not bad:
            continue
        if instr and st[fop] != "illegal" and fop in GOLDEN_OPS:
            n_gold += bad
            gold.append("    GOLDEN-GATED %03X  %-10s %-14s : %d of %d vectors differ from the pre-v2 oracle "
                        "(expected; gated by the compiled Bochs model)" % (fop, mn, enc, bad, n))
        elif instr and st[fop] != "illegal":
            n_impl_bad += bad
            rows.append("IMPLEMENTED  %03X  %-10s %-14s v2 routine %-10s : %d of %d vectors differ" % (fop, mn, enc, st[fop], bad, n))
        elif not instr and st[fop] != "illegal":
            n_mis += bad
            rows.append("MIS-DECODED  %03X  %-10s %-14s v2 runs %-10s : %d vectors" % (fop, mn, enc, st[fop], bad))
        elif instr:
            n_unimpl += bad
            un[(mn, "D%X" % (8 + esc))] += bad
        else:
            n_orc += bad
            orc[(mn, "D%X %s" % (8 + esc, "reg" if mod == 3 else "mem"))] += bad
    n_impl_ops = sum(1 for f in grp if st[f] != "illegal")
    n_diff = n_impl_bad + n_mis + n_unimpl + n_orc
    print("all-opcodes gate: %d vectors, %d differ" % (len(vecs), n_diff))
    print("  v2 decodes %d of 2048 FOPs; the manual lists %d instruction encodings" % (
        n_impl_ops, sum(1 for f in range(2048) if man[f][0] is not None)))
    print("  IMPLEMENTED opcodes with differing vectors: %d   <- must be 0" % n_impl_bad)
    print("  MIS-DECODED reserved encodings (differing)  : %d   <- must be 0" % n_mis)
    print("  unimplemented instructions (expected)       : %d vectors" % n_unimpl)
    print("  reserved encodings where the oracle differs: %d vectors" % n_orc)
    for r in rows:
        print("    " + r)
    print("  golden-gated opcodes differing (reference = compiled Bochs model, tools/golden.sh): %d" % n_gold)
    for r in gold:
        print(r)
    if a.verbose:
        print("  unimplemented, by mnemonic:", ", ".join("%s(%s) %d" % (m, e, c) for (m, e), c in sorted(un.items())))
        print("  oracle deviations on reserved encodings:")
        for (m, e), c in sorted(orc.items()):
            print("    %-10s %s : %3d" % (m, e, c))
    return 1 if (n_impl_bad or n_mis) else 0


if __name__ == "__main__":
    sys.exit(main())
