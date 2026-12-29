#!/usr/bin/env python3
"""annotate a microcode trace (tools/dbg_uc.sh) with the assembler's listing.

  tools/dbg_annotate.py <listing>   (trace on stdin)

Every "cyc N [addr] ..." line gets the listing line of the microword address:
label, source text and comment of the word being executed.
"""
import re
import sys
lst = {}
try:
    for l in open(sys.argv[1]):
        m = re.match(r"(?:<([^>]*)>\s+)?\s*(\d+):\s+([0-9a-f]+)\s+(.*?)\s*$", l)
        if m:
            lst[int(m.group(2))] = ((("<%s> " % m.group(1)) if m.group(1) else "") + m.group(4))
except OSError:
    pass
for l in sys.stdin:
    m = re.match(r"cyc (\d+) \[(\d+)\] (.*)", l)
    if m:
        print("%s   %s" % (l.rstrip(), lst.get(int(m.group(2)), "")))
    else:
        print(l.rstrip())
