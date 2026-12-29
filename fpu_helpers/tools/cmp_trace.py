#!/usr/bin/env python3
"""Compare two trace directories produced by run_trace.sh.

  tools/cmp_trace.py <base_out> <new_out> [--cycles] [--quiet] [--show N]

TRACE lines (architectural state after each vector) must be identical.
CYCLES lines are compared only with --cycles (per-file totals and the max
per-vector ratio new/base).  Prints one line per file (or only the files
with mismatches when --quiet).  Exit 1 if anything differs.
"""
import glob
import os
import sys

# Stimulus files whose opcodes are gated by the compiled Bochs model
# (tools/golden.sh, in-simulation VPI check) and TestFloat 3e (run_regr.sh),
# not by the pre-v2 oracle: since step 9 v2 implements the full 80387 / Bochs
# unmasked-exception response (no stack write / push / pop on unmasked IE /
# ZE / DE, no pop on unmasked store OE / UE, exact unmasked underflow /
# overflow, DE on FLD m32 / m64, directed rounding on FST m32 / m64), which
# the pre-v2 oracle does not model.  Pass-through / control / stack-move files
# still compare bit-for-bit against the oracle; differences on GOLDEN_FILES
# are reported explicitly while tools/golden.sh must report 0 failures.
GOLDEN_FILES = (
    "stim_FADD", "stim_FADDP", "stim_FADDS", "spec_FADD",
    "stim_FSUB", "stim_FSUBP", "stim_FSUBS", "stim_FSUBR", "stim_FSUBRP", "stim_FSUBRS",
    "stim_FMUL", "stim_FMULP", "stim_FMULS", "spec_FMUL",
    "stim_FDIV", "stim_FDIVP", "stim_FDIVS", "stim_FDIVR", "stim_FDIVRP", "stim_FDIVRS", "spec_FDIV",
    "stim_FSQRT", "spec_FSQRT",
    "stim_FCOM", "stim_FCOMP", "stim_FCOMPP", "stim_FUCOM", "stim_FUCOMP", "stim_FUCOMPP", "stim_FTST", "spec_FCOM",
    "stim_FLDM32", "stim_FLDM64", "spec_MEMDEN",
    "stim_FSTM32", "stim_FSTPM32", "stim_FSTM64", "stim_FSTPM64", "spec_FST",
    "stim_FILD16", "stim_FILD32", "stim_FILD64", "spec_FILD",
    "stim_FIST16", "stim_FISTP16", "stim_FIST32", "stim_FISTP32", "stim_FISTP64", "spec_FIST",
    "stim_FBSTP", "spec_BCD",
    "stim_mem_d8", "stim_mem_da", "stim_mem_dc", "stim_mem_de", "spec_FIARITH",
    "stim_FPREM", "spec_FPREM", "stim_FPREM1",
    "stim_FRNDINT", "spec_FRNDINT",
    "stim_FSCALE", "spec_FSCALE",
    "stim_FXTRACT", "spec_FXTRACT",
    "spec_TRANS",
    "trans_F2XM1", "trans_FYL2X", "trans_FYL2XP1", "trans_FPATAN",
    "trans_FSIN", "trans_FCOS", "trans_FSINCOS", "trans_FPTAN",
)


def load(path):
    tr, cyc = {}, {}
    summ = ""
    to = 0
    with open(path) as f:
        for line in f:
            if line.startswith("TRACE "):
                p = line.split()
                tr[p[1]] = " ".join(p[2:])
                if p[2] == "1":
                    to += 1
            elif line.startswith("CYCLES "):
                p = line.split()
                cyc[p[1]] = int(p[2])
            elif line.startswith("SUMMARY"):
                summ = line.strip()
            elif line.startswith("HANG"):
                to += 1
    return tr, cyc, summ, to


def main():
    base, new = sys.argv[1], sys.argv[2]
    show_cycles = "--cycles" in sys.argv
    quiet = "--quiet" in sys.argv
    nshow = 3
    if "--show" in sys.argv:
        nshow = int(sys.argv[sys.argv.index("--show") + 1])
    files = sorted(glob.glob(os.path.join(base, "*.trace")))
    bad = 0
    n_gold = 0
    gold_vec = 0
    total_vec = 0
    rows = []
    for fb in files:
        name = os.path.basename(fb)
        fn = os.path.join(new, name)
        if not os.path.exists(fn):
            print("MISSING", name)
            bad += 1
            continue
        tb, cb, sb, tob = load(fb)
        tn, cn, sn, ton = load(fn)
        mism = [k for k in tb if k in tn and tb[k] != tn[k]]
        missing = [k for k in tb if k not in tn]
        extra = [k for k in tn if k not in tb]
        total_vec += len(tb)
        ratio = 0.0
        tot_b = tot_n = 0
        if cb and cn:
            common = [k for k in cb if k in cn]
            if common:
                ratio = max(cn[k] / max(cb[k], 1) for k in common)
                tot_b = sum(cb[k] for k in common)
                tot_n = sum(cn[k] for k in common)
        # Golden-gated file: its reference is the compiled Bochs model
        # (tools/golden.sh), not the pre-v2 oracle, which is wrong on these
        # opcodes.  Differences are reported but not counted; a hang or an
        # aborted trace still is.
        stem = name.replace(".trace", "")
        whole = not mism and not missing and not extra and ton == 0
        if whole:
            status = "OK"
        elif stem in GOLDEN_FILES and ton == 0 and not missing:
            status = "GOLDEN"
        else:
            status = "MISMATCH"
        if status == "MISMATCH":
            bad += 1
        if status == "GOLDEN":
            n_gold += 1
            gold_vec += len(mism)
        if status not in ("OK", "GOLDEN") or not quiet or show_cycles or (status == "GOLDEN" and not quiet):
            rows.append("%-28s %-8s vecs=%6d mism=%5d miss=%d extra=%d timeouts=%d/%d"
                        % (name, status, len(tb), len(mism), len(missing), len(extra), ton, tob)
                        + ("  cyc: base_tot=%d new_tot=%d maxratio=%.2f" % (tot_b, tot_n, ratio)
                           if show_cycles else ""))
        for k in mism[:nshow]:
            print("    line %s\n      base: %s\n      new : %s" % (k, tb[k], tn[k]))
    print("\n".join(rows))
    if n_gold:
        print("GOLDEN-GATED files: %d (%d vectors differ from the pre-v2 oracle, expected; "
              "their reference is the compiled Bochs model - tools/golden.sh must report 0 failures)"
              % (n_gold, gold_vec))
    print("FILES=%d BAD=%d VECTORS=%d" % (len(files), bad, total_vec))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
