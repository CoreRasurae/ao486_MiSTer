#!/usr/bin/env python3
"""Classify GOLDFAIL lines of a golden.sh output directory.

  tools/goldstat.py <golden_out_dir> [max_examples=6]

Per transcendental: failure count, failures by operand-A exponent class and
by CW, plus a few examples (got vs expected, last 6 hex digits).
"""
import collections
import glob
import os
import re
import sys


def main():
    d = sys.argv[1]
    nmax = int(sys.argv[2]) if len(sys.argv) > 2 else 6
    tot_all = 0
    fail_all = 0
    for f in sorted(glob.glob(os.path.join(d, "trans_*.golden"))):
        op = os.path.basename(f).replace("trans_", "").replace(".golden", "")
        n = fails = hangs = 0
        bycls = collections.Counter()
        bycw = collections.Counter()
        examples = []
        pend = None
        for line in open(f):
            if line.startswith("TRACE"):
                n += 1
            elif line.startswith("HANG"):
                hangs += 1
            elif line.startswith("CHECK_X87: FAIL"):
                pend = line.strip()
            elif line.startswith("GOLDFAIL"):
                fails += 1
                kv = dict(x.split("=") for x in line.split() if "=" in x)
                opa = int(kv["opa"], 16) if kv["opa"] != "x" else 0
                e = (opa >> 64) & 0x7FFF
                s = (opa >> 79) & 1
                if e == 0:
                    cls = "zero" if (opa & ((1 << 64) - 1)) == 0 else "den"
                elif e == 0x7FFF:
                    cls = "inf" if (opa & ((1 << 63) - 1)) == 0 else "nan"
                elif e == 0x3FFF and (opa & ((1 << 64) - 1)) == (1 << 63):
                    cls = "one"
                else:
                    b = e - 0x3FFF
                    cls = ("2^%d..%d" % (2 * (b // 2), 2 * (b // 2) + 1)) if abs(b) < 70 else ("huge" if b > 0 else "tiny")
                bycls[("%s-" if s else "%s+") % cls] += 1
                bycw[kv["cw"]] += 1
                m = re.search(r"exp st0=(\w+)", pend or "")
                if len(examples) < nmax:
                    examples.append((kv["opa"][-5:], kv["cw"], kv["st0"][-6:], m.group(1)[-6:] if m else "?"))
        tot_all += n
        fail_all += fails + hangs
        print("%-8s vectors=%5d goldfail=%4d hang=%d" % (op, n, fails, hangs))
        if fails:
            print("   by class: " + " ".join("%s:%d" % kv for kv in sorted(bycls.items(), key=lambda kv: -kv[1])[:12]))
            print("   by cw:    " + " ".join("%s:%d" % kv for kv in sorted(bycw.items())))
            for ex in examples:
                print("   opa..%s cw=%s got..%s exp..%s" % ex)
    print("TOTAL vectors=%d failures=%d" % (tot_all, fail_all))


if __name__ == "__main__":
    main()
