#!/usr/bin/env python3
"""worst slack per (source group -> destination group) with the cells in between.

  tools/tgroups.py <timing_uniq.rpt> [limit_ns]

Groups the worst-path-per-endpoint report of the timing flow (synth/timing_fpu.tcl)
like synth/timing_classes.py, but coarser: source group and destination group
only, so that the path *classes* of a design show up with their endpoint counts
(FPU_LUT_reduction.md 47.10, 49.4).  Only classes with slack <= limit (0.5) print.
"""
import os
import re
import sys
from collections import defaultdict

here = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(here, "synth", "timing_classes.py")).read().replace("\nmain()\n", "\n")
ns = {}
exec(compile(src, "timing_classes", "exec"), ns)      # reuse the parser without its main()
parse = ns["parse"]

g = {}
for slack, s, d, ll, chain in parse(sys.argv[1]):
    sg = re.sub(r"\[\d+\]", "", s.split("/")[0] + "/" + s.split("/")[-1]) if "/" in s else s.split("/")[0]
    dg = re.sub(r"\[\d+\]", "", d.split("/")[0] + "/" + d.split("/")[-1]) if "/" in d else d.split("/")[0]
    sg = re.sub(r"_reg.*", "", sg); dg = re.sub(r"_reg.*", "", dg)
    sg = re.sub(r"_[0-9_]+$", "", sg); dg = re.sub(r"_[0-9_]+$", "", dg)
    mid = []
    for t, r, full in chain[1:-1]:
        if not mid or mid[-1] != r:
            mid.append(r)
    key = (sg, dg)
    if key not in g or slack < g[key][0]:
        g[key] = (slack, 0, mid)
    g[key] = (g[key][0], g[key][1] + 1, g[key][2])
lim = float(sys.argv[2]) if len(sys.argv) > 2 else 0.5
for (sg, dg), (slack, n, mid) in sorted(g.items(), key=lambda kv: kv[1][0]):
    if slack > lim:
        break
    print("%8.3f n=%4d  %-22s -> %-26s  %s" % (slack, n, sg, dg, " ".join(x.split(":")[1][:14] for x in mid[3:16])))
