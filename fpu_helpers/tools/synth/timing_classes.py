#!/usr/bin/env python3
"""Path-class statistics of a Vivado report_timing listing with one path per
endpoint pin (report_timing -unique_pins; timing_uniq.rpt of timing_fpu.tcl).
Paths are grouped by source, destination group (instance + register, without
bit index) and the sequence of cell-name roots they pass through.
   timing_classes.py <report> [min_slack] [max_classes] [--all]"""
import re, sys
from collections import defaultdict

TYPE_RE = re.compile(r"\s+(?:RAMB36_\w+|SLICE_\w+|DSP48E2|\S+)\s+(RAMB36E2|RAMD32|RAM32M|RAM64M|RAMB18E2|CARRY8|LUT[1-8]|MUXF[78]|SRL\d+E?|FD\w*|DSP48E2)\b")
PIN_RE = re.compile(r"\s+([\d.]+)\s+([\d.]+)\s+([fr])\s+(\S+)$")

def root(pin):
    """instance / name root of a cell pin like u_core/jamf_i_29_rewire/O"""
    p = pin.split("/")
    p = [x for x in p if x not in ("O", "I", "D", "CE", "CLK", "ADDRC", "ADDRARDADDR", "ADDRBWRADDR", "CLKARDCLK")]
    name = re.sub(r"\[\d+\]$", "", p[-1])
    base = re.sub(r"_reg$", "", name)
    base = base.split("_i_")[0]
    base = re.sub(r"_(comp|replica|rewire|rewire_rewire)$", "", base)
    inst = p[0] if len(p) > 1 else ""
    return inst + ":" + base

def parse(fn):
    txt = open(fn).read()
    for b in txt.split("\nSlack (")[1:]:
        m = re.match(r"\s*(VIOLATED|MET)\) :\s+(-?[\d.]+)ns", b)
        if not m:
            continue
        slack = float(m.group(2))
        lines = b.split("\n")
        src = next((l.split("Source:")[1].strip() for l in lines if "  Source:" in l), "")
        dst = next((l.split("Destination:")[1].strip() for l in lines if "  Destination:" in l), "")
        ll = next((l.strip() for l in lines if l.strip().startswith("Logic Levels")), "")
        chain, ptype = [], None
        for l in lines:
            m2 = TYPE_RE.match(l)
            if m2:
                ptype = m2.group(1); continue
            m3 = PIN_RE.match(l)
            if m3 and ptype:
                chain.append((ptype, root(m3.group(4)), m3.group(4)))
                ptype = None
        yield slack, src, dst, ll, chain

def main():
    fn = sys.argv[1]
    min_slack = float(sys.argv[2]) if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else 0.0
    maxc = int(sys.argv[3]) if len(sys.argv) > 3 and not sys.argv[3].startswith("--") else 40
    show_all = "--all" in sys.argv
    cls = defaultdict(list)
    for slack, src, dst, ll, chain in parse(fn):
        if slack > min_slack:
            continue
        sroot = re.sub(r"/.*", "", src) + ":" + re.sub(r"\[\d+\]", "", src.split("/")[-1])
        droot = re.sub(r"/.*", "", dst) + ":" + re.sub(r"\[\d+\]", "", dst.split("/")[-1])
        mid = []
        for t, r, full in chain[1:-1]:
            if not mid or mid[-1] != r:
                mid.append(r)
        key = (sroot, droot, tuple(mid))
        cls[key].append((slack, src, dst, ll, chain))
    rows = sorted(cls.items(), key=lambda kv: min(x[0] for x in kv[1]))
    print("classes: %d  (paths with slack <= %.3f: %d)" % (len(rows), min_slack, sum(len(v) for _, v in rows)))
    for key, lst in rows[:maxc]:
        lst.sort(key=lambda x: x[0])
        slack, src, dst, ll, chain = lst[0]
        print("%8.3f  n=%4d  %-34s -> %-30s %s" % (slack, len(lst), src.split("/")[0], dst, ll[16:70]))
        print("           " + " > ".join((t.replace("LUT", "L") + ":") + full.rsplit("/", 1)[0].split("/")[-1] + "/" + full.rsplit("/", 1)[1] for t, r, full in (chain if show_all else chain[1:-1])))

main()
