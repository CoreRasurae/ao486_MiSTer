#!/usr/bin/env python3
"""cmpclass.py - mismatches of two tb_trace traces grouped by operand class.

  tools/cmpclass.py <ref.trace> <new.trace> <stim.hex> [show]

Every vector whose TRACE line differs is counted by (fop, class of ST(0),
class of the argument) and the first `show` (10) are printed with the fields
that differ.  The argument is ST(0) itself for fop rm = 0, the stimulus OPB
for rm = 1 and the post-command register ST(i) otherwise (valid for the
forms that do not write it).  Classes: NORM, SNAN, QNAN, INF, U7 (exponent
7FFF without the integer bit), U7z (..., zero significand), ZERO, PDEN,
DEN, UNN.  Use on the special-operand sets (gen_spec.py) or a stim file:
  tools/cmpclass.py /work/fpuwork/tr_base/spec_FMUL.trace \\
      /work/fpuwork/v2/tr_spec/spec_FMUL.trace /work/fpuwork/stim/spec_FMUL.hex
"""
import sys
import collections

rf, nf, sf = sys.argv[1], sys.argv[2], sys.argv[3]
show = int(sys.argv[4]) if len(sys.argv) > 4 else 10


def load(p):
    d = {}
    for l in open(p):
        if l.startswith("TRACE "):
            q = l.split()
            d[int(q[1])] = q[2:]
    return d


def cls(v):
    e = (v >> 64) & 0x7FFF
    sg = v & ((1 << 64) - 1)
    if e == 0x7FFF:
        if (sg >> 63) and (sg & ((1 << 63) - 1)):
            return "SNAN" if not (sg >> 62) & 1 else "QNAN"
        if sg >> 63:
            return "INF"
        return "U7" if sg else "U7z"
    if e == 0:
        return "ZERO" if sg == 0 else ("PDEN" if sg >> 63 else "DEN")
    return "NORM" if sg >> 63 else "UNN"


b, n = load(rf), load(nf)
vec = [l.split() for l in open(sf) if l[:2] != "//"]
names = "to r0 r1 r2 r3 r4 r5 r6 r7 result sw cw tw fop ip dp irq".split()
bad = collections.Counter()
shown = nb = 0
for ln in sorted(b, key=int):
    if b[ln] != n.get(ln):
        nb += 1
        s = vec[int(ln) - 2]
        a = int(s[1], 16)
        fop = int(s[0], 16)
        i = fop & 7
        itop = int(s[11]) & 7
        if i == 0:
            bb = a
        elif i == 1:
            bb = int(s[2], 16)
        else:
            bb = int(b[ln][1 + ((itop + i) & 7)], 16)
        bad[(s[0], cls(a), cls(bb))] += 1
        if shown < show:
            shown += 1
            print("ln", ln, "fop", s[0], "cw", s[3], "itop", s[11], "a=%020x(%s) b=%020x(%s)" % (a, cls(a), bb, cls(bb)),
                  " ".join("%s:%s/%s" % (nm, x, y) for nm, x, y in zip(names, b[ln], n[ln]) if x != y))
print("mismatch classes:", dict(bad))
print("total", nb, "of", len(b))
sys.exit(1 if nb else 0)
