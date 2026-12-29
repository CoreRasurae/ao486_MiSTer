#!/usr/bin/env python3
# clkmap.py <dir with clkmap/*.rpt> : clock arrival at every control-store block (launch = clock at the
# block's output register, latch = clock at its address register), grouped by M10K column
import re, glob, os, sys, collections
d = sys.argv[1]
def clkpath(t, which):
    m = re.search(which + r' edge time[\s]*;\s*\n;\s*([\d.]+)\s+;\s*([\d.]+)\s+;[^;]*;[^;]*;[^;]*;[^;]*;\s*clock path', t)
    return float(m.group(2)) if m else None
L = {}; C = {}; locL = {}; locC = {}
for f in glob.glob(os.path.join(d, 'clkmap/*.rpt')):
    n = int(re.search(r'ram_block1a(\d+)~\.rpt', f).group(1)); t = open(f, errors='replace').read()
    if os.path.basename(f)[0] == 'c':
        v = clkpath(t, 'latch'); loc = re.findall(r'(M10K_X\d+_Y\d+)_N\d+', t)
        if v is not None: C[n] = v; locC[n] = loc[-1] if loc else '?'
    else:
        v = clkpath(t, 'launch'); loc = re.findall(r'(M10K_X\d+_Y\d+)_N\d+', t)
        if v is not None: L[n] = v; locL[n] = loc[0] if loc else '?'
bycol = collections.defaultdict(list)
for n in L:
    col = locL[n].split('_')[1]; bycol[col].append((L[n], C.get(n), locL[n]))
for col in sorted(bycol, key=lambda c: int(c[1:])):
    v = bycol[col]; lds = [x[0] for x in v]; cds = [x[1] for x in v if x[1] is not None]
    print("column %s: %2d blocks  launch clock delay %.2f..%.2f (mean %.2f)  latch clock delay %s" % (col, len(v), min(lds), max(lds), sum(lds)/len(lds), ("%.2f..%.2f" % (min(cds), max(cds))) if cds else '-'))
print("distinct launch clock delays:", sorted(set(round(x, 2) for x in L)))
for n in sorted(L, key=lambda k: L[k]): print("  block %3d %s launch %.3f latch %s" % (n, locL[n], L[n], C.get(n)))
