#!/usr/bin/env python3
"""LUT attribution for a synth run directory (see FPU_LUT_reduction.md 46.5).

  tools/synth/census.py <run_dir> [hierarchy_level] [-t] [-r [n]]

Prints LUT/FF/CARRY8/DSP/RAM per hierarchy level (default 1) and, with -t,
the primitive types per hierarchy.  With -r: the logic LUTs by *net root* -
Vivado names a LUT after the net it drives, with the synthesiser's suffixes
stripped (<name>_i_N, _n_N, _reg, [k], __N) - which attributes the logic to
the signal cones (the n biggest roots, default 40).
"""
import collections
import os
import sys


def cat(ref):
    for k in ("LUT", "FD", "CARRY", "DSP48", "RAMB", "RAM32", "RAM64", "RAMD", "RAMS", "MUXF"):
        if ref.startswith(k):
            return {"LUT": "LUT", "FD": "FF", "CARRY": "CARRY", "DSP48": "DSP"}.get(k, "RAM" if not k.startswith("MUXF") else "other")
    return "other"


def main():
    d = sys.argv[1]
    level = 1
    if len(sys.argv) > 2 and sys.argv[2].isdigit():
        level = int(sys.argv[2])
    types = "-t" in sys.argv
    roots = "-r" in sys.argv
    nroots = 40
    if roots and len(sys.argv) > sys.argv.index("-r") + 1 and sys.argv[sys.argv.index("-r") + 1].isdigit():
        nroots = int(sys.argv[sys.argv.index("-r") + 1])
    tot = collections.Counter()
    per = collections.defaultdict(collections.Counter)
    for line in open(os.path.join(d, "cells.txt")):
        p = line.split()
        if len(p) != 2:
            continue
        name, ref = p
        c = cat(ref)
        tot[c] += 1
        parts = name.split("/")
        key = "/".join(parts[:level]) if len(parts) > level else "(top)"
        per[key][c] += 1
        per[key]["_" + ref] += 1
    print("TOTALS (primitives):", dict(tot))
    w = max([len(k) for k in per] + [10])
    print("%-*s   LUT     FF  CARRY  DSP  RAM" % (w, "hierarchy"))
    for k in sorted(per, key=lambda k: -(per[k]["LUT"])):
        c = per[k]
        print("%-*s %6d %6d %6d %4d %4d" % (w, k, c["LUT"], c["FF"], c["CARRY"], c["DSP"], c["RAM"]))
    if types:
        for k in sorted(per, key=lambda k: -(per[k]["LUT"])):
            t = sorted([(v, n) for n, v in per[k].items() if n.startswith("_")], reverse=True)
            print(k, t[:16])
    if roots:
        import re
        rc = collections.Counter()
        for line in open(os.path.join(d, "cells.txt")):
            p = line.split()
            if len(p) != 2:
                continue
            name, ref = p
            if not ref.startswith("LUT") or "RAM" in ref:
                continue
            n = name
            n = re.sub(r"_i_\d+(_comp\d*|_replica|_rewire|_psdsp_\d+)*$", "", n)
            n = re.sub(r"_n_\d+$", "", n)
            n = re.sub(r"\[\d+\](__\d+)?$", "", n)
            n = re.sub(r"_reg$", "", n)
            n = re.sub(r"__\d+$", "", n)
            n = re.sub(r"_INST_\d+$", "", n)
            rc[n.replace("u_core/", "").replace("u_seq/", "seq:").replace("u_opfile/", "opfile:")] += 1
        tot = sum(rc.values())
        print("\nLOGIC LUTS BY NET ROOT (total %d):" % tot)
        cum = 0
        for k, v in rc.most_common(nroots):
            cum += v
            print("%6d %5.1f%%  %s" % (v, 100.0 * v / tot, k))
        print("... %d roots; the %d biggest hold %.1f%%" % (len(rc), min(nroots, len(rc)), 100.0 * cum / tot))


if __name__ == "__main__":
    main()
