#!/usr/bin/env python3
"""trdiff.py - classify the mismatches between two traces of one stimulus.

  tools/trdiff.py <ref.trace> <new.trace> <stim.hex> [n_show]

Groups the vectors whose TRACE lines differ by opcode, operand classes and
the kind of difference (flags, condition codes, result register, stack
registers, tags, TOP) and prints the n_show first of each kind with both
sides.  Operand classes: norm, den (exponent 0), pden, UNN (unnormal: exponent
non-zero without the integer bit), UNS7 (the exponent-7FFF forms without the
integer bit), SNaN, QNaN, inf, zero; memory-form operands by their raw class.
"""
import collections
import sys


def load(p):
    d = {}
    for l in open(p):
        if l.startswith("TRACE "):
            q = l.split()
            d[int(q[1])] = q[2:]      # timeout, r0..r7, result, sw, cw, tw, fop, ip, dp, irq
    return d


def cls(v):
    s, e, sig = v >> 79, (v >> 64) & 0x7FFF, v & ((1 << 64) - 1)
    if e == 0x7FFF:
        return "inf" if sig == 1 << 63 else ("QNaN" if v >> 62 & 1 else "SNaN") if v >> 63 else "UNS7"
    if e == 0:
        return "zero" if sig == 0 else ("pden" if v >> 63 else "den")
    return "norm" if (v >> 63) & 1 else "UNN"      # the integer bit is bit 63 of the 80-bit value (v >> 63 alone is the sign + exponent)


def flags(sw):
    return "".join(n if sw >> bit & 1 else "." for bit, n in
                   ((0, "I"), (1, "D"), (2, "Z"), (3, "O"), (4, "U"), (5, "P"), (6, "S"), (7, "E")))


def main():
    a, b = load(sys.argv[1]), load(sys.argv[2])
    vecs, k = {}, 0
    for l in open(sys.argv[3]):
        if l.strip() and not l.startswith("//"):
            k += 1
            vecs[k] = l.split()
    nshow = int(sys.argv[4]) if len(sys.argv) > 4 else 3
    kinds = collections.OrderedDict()
    # the bench numbers vectors by FILE line (comment lines included)
    byline, k = {}, 0
    for i, l in enumerate(open(sys.argv[3]), 1):
        if l.strip() and not l.startswith("//"):
            byline[i] = l.split()
    for n in sorted(a):
        if n not in b or a[n] == b[n]:
            continue
        A, B = a[n], b[n]
        v = byline.get(n, ["?", "0", "0", "037F"])
        fop = int(v[0], 16)
        opa, opb = int(v[1], 16), int(v[2], 16)
        mem = (fop >> 6) & 3 != 3
        ca = "m:%s" % cls(opa) if mem else cls(opa)
        cb = cls(opb)
        swa, swb = int(A[10], 16), int(B[10], 16)
        d = []
        if (swa & 0x3F) != (swb & 0x3F):
            d.append("flags %s->%s" % (flags(swa), flags(swb)))
        if ((swa >> 8) & 0x70F) != ((swb >> 8) & 0x70F):
            d.append("cc %x->%x" % ((swa >> 8) & 0xF, (swb >> 8) & 0xF))
        if (swa >> 11) & 7 != (swb >> 11) & 7:
            d.append("top %d->%d" % ((swa >> 11) & 7, (swb >> 11) & 7))
        if A[9] != B[9]:
            d.append("res")
        regs = [i for i in range(8) if A[i] != B[i]]
        if regs:
            d.append("r%s" % "".join(str(i) for i in regs))
        if A[12] != B[12]:
            d.append("tag")
        key = ("%03X" % fop, ca, cb, " ".join(d))
        kinds.setdefault(key, []).append((n, v, A, B))
    for key, items in sorted(kinds.items(), key=lambda kv: -len(kv[1])):
        print("%5d  fop=%s  a=%-8s b=%-8s  %s" % (len(items), key[0], key[1], key[2], key[3]))
        for n, v, A, B in items[:nshow]:
            print("         line %d cw=%s itop=%s a=%020x b=%020x" % (n, v[3], v[12] if len(v) > 12 else "?", int(v[1], 16), int(v[2], 16)))
            print("             ref: %s %s sw=%04x tw=%s" % (" ".join(x[-16:].lower() for x in A[1:3]), A[9][-20:].lower(), int(A[10], 16), A[12][-4:]))
            print("             new: %s %s sw=%04x tw=%s" % (" ".join(x[-16:].lower() for x in B[1:3]), B[9][-20:].lower(), int(B[10], 16), B[12][-4:]))


if __name__ == "__main__":
    main()
