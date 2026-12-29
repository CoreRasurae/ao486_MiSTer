#!/usr/bin/env python3
"""regstat.py <stim> [base_traces] [new_traces] [stim_dir]: mismatches of a
memory-form stimulus grouped by the modrm.reg field (/digit).  A vector counts as "own" mismatch when its result, status word,
tag word or its destination register ST(0) (physical ITOP) differ; differences in
the other registers only are cascades of earlier (unimplemented) opcodes."""
import sys, collections
name = sys.argv[1]
def load(p):
    d = {}
    for l in open(p):
        if l.startswith("TRACE "):
            q = l.split(); d[int(q[1])] = q[2:]
    return d
base = sys.argv[2] if len(sys.argv) > 2 else "/work/fpuwork/tr_base_v3"
new = sys.argv[3] if len(sys.argv) > 3 else "/work/fpuwork/v2/tr"
stim = sys.argv[4] if len(sys.argv) > 4 else "/work/fpuwork/stim"
b = load("%s/%s.trace" % (base, name)); v = load("%s/%s.trace" % (new, name))
vec = [l.split() for l in open("%s/%s.hex" % (stim, name)) if l[:2] != "//"]
tot = collections.Counter(); own = collections.Counter(); casc = collections.Counter(); first = {}
names = "to r0 r1 r2 r3 r4 r5 r6 r7 result sw cw tw fop ip dp irq".split()
for ln in sorted(b, key=int):
    s = vec[ln - 2]
    fop = int(s[0], 16); reg = (fop & 0x38) >> 3
    tot[reg] += 1
    if b[ln] == v.get(ln): continue
    itop = int(s[11]) & 7
    diff = [nm for nm, x, y in zip(names, b[ln], v[ln]) if x != y]
    if any(nm in ("result", "sw", "tw", "irq", "to") or nm == "r%d" % itop for nm in diff):
        own[reg] += 1
        first.setdefault(reg, ln)
    else:
        casc[reg] += 1
for r in range(8):
    print("%s /%d: own %4d  cascade %4d  of %4d   first own mismatch line %s" % (
        name, r, own[r], casc[r], tot[r], first.get(r, "-")))
