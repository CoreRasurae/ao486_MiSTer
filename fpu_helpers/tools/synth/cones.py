#!/usr/bin/env python3
"""Attribute the LUTs of one hierarchical module by signal-root name.

  tools/synth/cones.py <run_dir> [module_instance_prefix]

For every LUT primitive whose name starts with <prefix> (default: none, i.e.
the top-level module itself) the cell name is reduced to its signal root
(st0[5]_i_3 -> st0) and counted, so cones inside a flat module can be
compared between runs.
"""
import collections
import os
import re
import sys


def main():
    d = sys.argv[1]
    pref = sys.argv[2] if len(sys.argv) > 2 else ""
    cnt = collections.Counter()
    for line in open(os.path.join(d, "cells.txt")):
        p = line.split()
        if len(p) != 2 or not p[1].startswith("LUT"):
            continue
        name = p[0]
        if pref:
            if not name.startswith(pref + "/"):
                continue
            name = name[len(pref) + 1:]
        elif "/" in name:
            continue
        root = re.sub(r"\[[0-9]+\]", "[]", name)
        root = re.sub(r"_i_[0-9]+.*$", "", root)
        root = re.sub(r"_(inst|rep[0-9]*)$", "", root)
        cnt[root] += 1
    tot = sum(cnt.values())
    for k, v in cnt.most_common(60):
        print("%6d %5.1f%%  %s" % (v, 100.0 * v / max(tot, 1), k))
    print("total LUT primitives:", tot)


if __name__ == "__main__":
    main()
