#!/usr/bin/env python3
# pin_fpu.py <standalone fpu.vo> <out.qsf fragment>
# "poor man's LogicLock": pin every LUT / FF / MLAB cell and M10K block of the FPU to the LAB
# position it has in a good standalone fit (transplant), so that the whole-core fit keeps the
# FPU compact instead of interleaving it with the CPU logic over the whole device.
import re, sys
vo = open(sys.argv[1], errors='replace').read()
PREFIX = 'emu:emu|system:system|ao486:ao486|pipeline:pipeline_inst|execute:execute_inst|fpu80487:fpu80487_inst|'
def norm(n): return n.strip().lstrip('\\').strip()
def core(name):
    # standalone top = fpu80487 (names u_seq|.., u_core|.., ..) or fpu80487_inst|.. (the
    # pll / half tops): both become <core path>|<rest>
    if name.startswith('fpu80487_inst|'): name = name[len('fpu80487_inst|'):]
    return PREFIX + name
cells = re.findall(r'// Location: ((?:LABCELL|MLABCELL|FF)_X(\d+)_Y(\d+)_\w+)\n(cyclonev_lcell_comb|dffeas|cyclonev_mlab_cell) (\\\S+)', vo)
rams = re.findall(r'// Location: M10K_X(\d+)_Y(\d+)_\w+\ncyclonev_ram_block (\\\S+)', vo)
dsps = re.findall(r'// Location: DSPBLOCK_X(\d+)_Y(\d+)_\w+\ncyclonev_mac (\\\S+)', vo)
lines = ['# ---- FPU placement pinned to the standalone fit (validation/fpu/tools/synth/quartus/pin_fpu.py)']
seen = set()
for _, x, y, kind, name in cells:
    n = core(norm(name))
    if n in seen: continue
    seen.add(n)
    lines.append('set_location_assignment LAB_X%s_Y%s -to "%s"' % (x, y, n))
for x, y, name in rams:
    lines.append('set_location_assignment M10K_X%s_Y%s -to "%s"' % (x, y, core(norm(name))))
open(sys.argv[2], 'w').write('\n'.join(lines) + '\n')
cols = sorted(set(int(x) for _, x, y, k, n in cells)); rows = sorted(set(int(y) for _, x, y, k, n in cells))
print("pinned %d LAB cells (columns %d..%d, rows %d..%d), %d M10K blocks, %d DSPs left free" % (len(seen), cols[0], cols[-1], rows[0], rows[-1], len(rams), len(dsps)))
