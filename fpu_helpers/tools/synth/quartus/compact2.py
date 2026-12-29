#!/usr/bin/env python3
# compact2.py <fpu.vo> <out.qsf> [kx] [ky]
# "poor man's LogicLock" for the standalone FPU: location assignments that squeeze the fitted
# placement into a smaller LAB box, preserving the arrangement (rank-preserving relabelling of
# the X columns and Y rows); merged LABs must stay within the LAB's cell capacity.
import re, sys, collections
vo = open(sys.argv[1], errors='replace').read()
kx = float(sys.argv[3]) if len(sys.argv) > 3 else 0.75     # target width / current width
ky = float(sys.argv[4]) if len(sys.argv) > 4 else 0.75     # target height / current height
CAP = 46                                                  # the densest LAB of the fit (a LAB holds 20 LUT + 20 FF, more with packing); an MLAB LAB counts as full
items = []
for loc, x, y, kind, name in re.findall(r'// Location: ((?:LABCELL|MLABCELL|FF)_X(\d+)_Y(\d+)_\w+)\n(cyclonev_lcell_comb|dffeas|cyclonev_mlab_cell) (\\\S+)', vo):
    items.append((int(x), int(y), 'MLAB' if loc.startswith('MLABCELL') else 'LAB', kind, name.strip().lstrip('\\')))
cols = sorted(set(x for x, y, t, k, n in items)); rows = sorted(set(y for x, y, t, k, n in items))
print("cells", len(items), "cols", len(cols), "rows", len(rows), file=sys.stderr)
def relabel(vals, k):
    n = max(1, int(round(len(vals) * k)))
    return {v: (i * (n - 1)) // max(1, len(vals) - 1) for i, v in enumerate(vals)}
def compose(old, n):
    # old: sorted distinct values -> compressed index; map index -> new coordinate (contiguous)
    return old
logic = collections.Counter((x, y, t) for x, y, t, k, n in items if k != 'cyclonev_mlab_cell')
mlab_labs = set((x, y, t) for x, y, t, k, n in items if k == 'cyclonev_mlab_cell')
loads = collections.Counter(logic)
for pos in mlab_labs: loads[pos] = CAP                          # an MLAB occupies its LAB
def attempt(kx, ky):
    cx = relabel(cols, kx); cy = relabel(rows, ky)
    new = collections.Counter()
    for (x, y, t), n in loads.items(): new[(cx[x], cy[y], t)] += n
    return cx, cy, max(new.values())
# shrink both axes until every merged LAB fits
while True:
    cx, cy, mx = attempt(kx, ky)
    if mx <= CAP: break
    kx = min(1.0, kx + 0.05); ky = min(1.0, ky + 0.05)
    if kx >= 1.0 and ky >= 1.0: break
print("compression kx=%.2f ky=%.2f -> max merged LAB load %d (cols %d rows %d)" % (kx, ky, mx, len(set(cx.values())), len(set(cy.values()))), file=sys.stderr)
X0, Y0 = cols[0], rows[0]
lines = ['# ---- FPU placement squeezed into a compact LAB box (validation/fpu/tools/synth/quartus/compact2.py)']
for x, y, t, kind, name in items:
    lines.append('set_location_assignment LAB_X%d_Y%d -to "%s"' % (X0 + cx[x], Y0 + cy[y], name))
open(sys.argv[2], 'w').write('\n'.join(lines) + '\n')
print("assignments:", len(lines) - 1, file=sys.stderr)
