#!/usr/bin/env python3
"""first differing trace lines of one stimulus file: base vs new trace.

  tools/fdiff.py <stim> [n] [base_traces] [new_traces] [stim_dir]

Prints, for the first n (3) vectors whose TRACE line differs, the vector's
fields (fop, operands, cw, itop) and the differing trace fields; then the
total.  Defaults: /work/fpuwork/tr_base_v3, /work/fpuwork/v2/tr, /work/fpuwork/stim.
  tools/fdiff.py <stim> 0 ...        only the total
"""
import sys
name = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 3
base = sys.argv[3] if len(sys.argv) > 3 else "/work/fpuwork/tr_base_v3"
new = sys.argv[4] if len(sys.argv) > 4 else "/work/fpuwork/v2/tr"
stim = sys.argv[5] if len(sys.argv) > 5 else "/work/fpuwork/stim"
def load(p):
    d = {}
    for l in open(p):
        if l.startswith("TRACE "):
            p = l.split(); d[p[1]] = p[2:]
    return d
b = load("%s/%s.trace" % (base, name)); v = load("%s/%s.trace" % (new, name))
vec = [l.split() for l in open("%s/%s.hex" % (stim, name))]
names = "to r0 r1 r2 r3 r4 r5 r6 r7 result sw cw tw fop ip dp irq".split()
k = 0
for ln in sorted(b, key=int):
    if b[ln] != v.get(ln):
        k += 1
        if n and k <= n:
            sv = vec[int(ln) - 1]
            print("line %s fop=%s opa=%s opb=%s cw=%s itop=%s" % (ln, sv[0], sv[1], sv[2], sv[3], sv[11]))
            for i, (x, y) in enumerate(zip(b[ln], v[ln])):
                if x != y:
                    print("   %-6s base=%s new=%s" % (names[i], x, y))
print("total mismatches: %d of %d" % (sum(1 for ln in b if b[ln] != v.get(ln)), len(b)))
