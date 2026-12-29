#!/usr/bin/env python3
"""Per-opcode cycle statistics from trace files and the 80487 budgets.

  tools/cyc_table.py <trace_dir> [more dirs...]

Prints for every trace file the min/max cycles of the command under test and
flags maximums above the 1.5x budget (non-transcendental) or above the 4x
target (transcendental).  Budgets: FPU_LUT_reduction.md section 46.2.
"""
import glob
import os
import sys

BUDGET = {  # 80487 max cycles (non-transcendental)
    "FADD": 20, "FADDP": 20, "FADDS": 20, "FSUB": 20, "FSUBP": 20, "FSUBS": 20,
    "FSUBR": 20, "FSUBRP": 20, "FSUBRS": 20, "FMUL": 16, "FMULP": 16, "FMULS": 16,
    "FDIV": 73, "FDIVP": 73, "FDIVR": 73, "FDIVRP": 73, "FDIVRS": 73, "FDIVS": 73,
    "FSQRT": 87, "FPREM": 138, "FPREM1": 167, "FRNDINT": 30, "FSCALE": 32,
    "FXTRACT": 32, "FCHS": 6, "FABS": 3, "FCOM": 5, "FCOMP": 5, "FCOMPP": 5,
    "FUCOM": 5, "FUCOMP": 5, "FUCOMPP": 5, "FTST": 5, "FXAM": 5,
    "FLD": 4, "FLDM32": 3, "FLDM64": 3, "FLDM80": 6, "FST": 3, "FSTP": 3,
    "FSTM32": 8, "FSTM64": 8, "FSTPM32": 8, "FSTPM64": 8, "FSTPM80": 6,
    "FILD16": 16, "FILD32": 12, "FILD64": 18, "FIST16": 34, "FIST32": 34,
    "FISTP16": 34, "FISTP32": 34, "FISTP64": 34, "FBLD": 103, "FBSTP": 176,
    "FLD1": 4, "FLDZ": 4, "FLDL2E": 8, "FLDL2T": 8, "FLDLG2": 8, "FLDLN2": 8,
    "FLDPI": 8, "FLDCW": 4, "FSTCW": 3, "FSTSW": 3, "FSTSWAX": 3, "FNOP": 3,
    "FINCSTP": 3, "FDECSTP": 3, "FSETPM": 3, "FFREE": 3, "FXCH": 3,
    "FNCLEX": 7, "FINIT": 17,
}
TRANS = {"F2XM1": 195, "FSIN": 342, "FCOS": 342, "FSINCOS": 347, "FPTAN": 477,
         "FPATAN": 485, "FYL2X": 349, "FYL2XP1": 359}


def stats(path):
    mn, mx, tot, n = 1 << 30, 0, 0, 0
    for line in open(path):
        if line.startswith("CYCLES"):
            c = int(line.split()[2])
            mn = min(mn, c); mx = max(mx, c); tot += c; n += 1
    return mn, mx, tot / max(n, 1), n


def main():
    rows = []
    for d in sys.argv[1:]:
        for f in sorted(glob.glob(os.path.join(d, "*.trace"))):
            op = os.path.basename(f).replace(".trace", "")
            if op.startswith("stim_mem_") or op == "stim_allopcodes":
                continue
            mn, mx, avg, n = stats(f)
            base = op.replace("stim_", "").replace("trans_", "")
            if op.startswith("trans_"):
                budget, tag = TRANS[base] * 4, "4x"
                cap = TRANS[base] * 8
            else:
                budget, tag = BUDGET.get(base, 0) * 1.5, "1.5x"
                cap = budget
            flag = ""
            if budget and mx > budget:
                flag = "OVER(%s cap %.0f)%s" % (tag, cap, " !>cap" if mx > cap else "")
            rows.append((op, mn, mx, avg, n, budget, flag))
    print("%-18s %5s %5s %7s %6s %6s  %s" % ("file", "min", "max", "avg", "vecs", "budget", ""))
    for r in rows:
        print("%-18s %5d %5d %7.1f %6d %6.0f  %s" % r)


if __name__ == "__main__":
    main()
