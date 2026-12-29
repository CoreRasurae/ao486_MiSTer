#!/usr/bin/env python3
"""fields of a stimulus line:   tools/vdump.py <stim_dir> <stim> <line>"""
import sys
name, ln = sys.argv[2], int(sys.argv[3])
v = [l.split() for l in open("%s/%s.hex" % (sys.argv[1], name))][ln - 1]
names = "fop opa opb opc".split() + ["x%d" % i for i in range(len(v) - 4)]
print(" ".join("%s=%s" % (n, x) for n, x in zip(names, v)))
