#!/usr/bin/env python3
"""print the detailed cells of the first n path blocks whose destination contains a string.

  tools/tpath.py <report.rpt> <destination-substring> [n]

Cell type, arrival time, increment and the (suffix-stripped) cell name of every
stage - the view that shows the logic levels of a path (FPU_LUT_reduction.md 47.10)."""
import re, sys
txt = open(sys.argv[1]).read()
want = sys.argv[2]
n = int(sys.argv[3]) if len(sys.argv) > 3 else 1
k = 0
for b in txt.split("\nSlack (")[1:]:
    m = re.match(r"\s*(VIOLATED|MET)\) :\s+(-?[\d.]+)ns", b)
    if not m: continue
    lines = b.split("\n")
    dst = next((l.split("Destination:")[1].strip() for l in lines if "  Destination:" in l), "")
    if want not in dst: continue
    slack = float(m.group(2))
    dp = next((l.strip() for l in lines if l.strip().startswith("Data Path Delay")), "")
    ll = next((l.strip() for l in lines if l.strip().startswith("Logic Levels")), "")
    print("slack %.3f -> %s | %s | %s" % (slack, dst, dp[16:60], ll[:80]))
    ptype = None; t0 = None
    for l in lines:
        m2 = re.match(r"\s+(?:RAMB36_\w+|SLICE_\w+|DSP48E2|\S+)\s+(RAMB36E2|RAMD32|RAM32M|RAM64M|CARRY8|LUT[1-8]|MUXF[78]|FD\w*|DSP\w+)\b", l)
        if m2: ptype = m2.group(1); continue
        m3 = re.match(r"\s+(?:net \(fo=\d+, \w+\)\s+)?([\d.]+)\s+([\d.]+)\s+[fr]\s+(\S+)$", l)
        if m3 and ptype:
            nm = m3.group(3)
            nm = re.sub(r"_i_\d+(_comp\d*|_replica|_rewire)*", "", nm)
            print("   %6s %-9s %s" % (m3.group(2), ptype[:9], nm[:70]))
            ptype = None
    k += 1
    if k >= n: break
