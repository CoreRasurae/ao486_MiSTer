#!/usr/bin/env python3
"""summarize.py - one-screen summary of a standalone-FPU Quartus run (run_quartus.sh).

    summarize.py <workdir> [variant] [seed] [io_delay]

Prints the Analysis & Synthesis census (ALUTs, registers, MLAB / block memory
bits, DSP blocks), the inferred RAMs with their block type, the fitter's ALM
line and the TimeQuest result on the 90 MHz clock.
"""
import os
import re
import sys


def read(path):
    try:
        return open(path, errors='replace').read()
    except IOError:
        return ''


def kv(text, key):
    """'; <key> ; value ;' row of a Quartus report table -> value (stripped)."""
    m = re.search(r'^;\s*%s\s*;\s*([^;]*?)\s*;' % re.escape(key), text, re.M)
    return m.group(1) if m else None


def num(s):
    if s is None:
        return None
    m = re.search(r'-?[\d,]+', s)
    return int(m.group(0).replace(',', '')) if m else None


def main():
    work = sys.argv[1]
    tag = ' '.join(sys.argv[2:]) or '-'
    out = os.path.join(work, 'output_files')
    fit_rpt = read(os.path.join(out, 'fpu.fit.rpt'))
    map_rpt = read(os.path.join(out, 'fpu.map.rpt'))
    sta_sum = read(os.path.join(out, 'fpu.sta.summary'))
    sta_rpt = read(os.path.join(out, 'fpu.sta.rpt'))

    # ---- Analysis & Synthesis --------------------------------------------------
    syn = {}
    sec = map_rpt[map_rpt.find('; Analysis & Synthesis Resource Usage Summary'):]
    sec = sec[:sec.find('; Analysis & Synthesis Resource Utilization by Entity')]
    for key, name in (('Combinational ALUT usage for logic', 'alut_logic'),
                      ('Memory ALUT usage', 'alut_mem'),
                      ('Dedicated logic registers', 'regs'),
                      ('Total MLAB memory bits', 'mlab_bits'),
                      ('Total block memory bits', 'block_bits'),
                      ('Total DSP Blocks', 'dsp')):
        syn[name] = num(kv(sec, key))

    # inferred RAMs: "; Name ; Type ; Mode ; Port A Depth ; Port A Width ; Port B Depth ; Port B Width ; Size ; MIF"
    rams = []
    sec = map_rpt[map_rpt.find('; Analysis & Synthesis RAM Summary'):]
    sec = sec[:sec.find('; Analysis & Synthesis DSP Block Usage Summary')]
    for line in sec.splitlines():
        f = [c.strip() for c in line.strip(';').split(';')]
        if len(f) >= 9 and f[0].startswith('|') :
            rams.append((f[0].split('|')[-1], f[1], f[2], f[3], f[4], f[8]))

    # ---- Fitter ----------------------------------------------------------------
    top = None
    for line in fit_rpt.splitlines():
        if line.startswith(';') and 'Compilation Hierarchy Node' not in line:
            f = [c.strip() for c in line.strip(';').split(';')]
            if len(f) > 13 and f[0].startswith('|') and '(' in f[1]:   # first row = the top-level entity
                top = f
                break
    fit = {}
    if top:
        first = lambda s: num(s.split('(')[0])
        fit = {'alms_needed': first(top[1]), 'alms_used': first(top[2]), 'recoverable': first(top[3]),
               'unavailable': first(top[4]), 'alms_mem': first(top[5]), 'aluts': first(top[6]),
               'regs': first(top[7]), 'block_bits': first(top[9]), 'm10k': first(top[10]),
               'dsp': first(top[11])}

    # ---- TimeQuest -------------------------------------------------------------
    # clk_sys (the CPU-side ports) and, with the half clock, fpu_clk (generated); the
    # design is met when every setup and hold slack of every clock is >= 0
    slacks = {}
    for kind, name, slack in re.findall(r"Type\s*:\s*(Setup|Hold|Minimum Pulse Width)\s+'([\w\|\.\[\]]+)'\s*\nSlack\s*:\s*(-?[\d\.]+)",
                                        sta_sum):
        slacks.setdefault(name, {})[kind] = float(slack)
    fmax = {}
    for f, name in re.findall(r'^;\s*([\d\.]+) MHz\s*;\s*[\d\.]+ MHz\s*;\s*(\S+)\s*;', sta_rpt, re.M):
        fmax[name] = float(f)
    worst_setup = min([v.get('Setup', 99) for v in slacks.values()] or [None])
    worst_hold = min([v.get('Hold', 99) for v in slacks.values()] or [None])
    met = bool(slacks) and all(v.get('Setup', 0) >= 0 and v.get('Hold', 0) >= 0 for v in slacks.values())
    clock_txt = ', '.join('%s %s' % (name.split('|')[-1][-22:], '/'.join('%s %+.3f' % (k[:5], v[k]) for k in ('Setup', 'Hold') if k in v))
                          for name, v in slacks.items())

    print('=== %s  (%s)' % (tag, work))
    print('  Synthesis : ALUTs %s (logic) + %s (memory ALUTs), registers %s, MLAB bits %s, '
          'block memory bits %s, DSP blocks %s' % (syn.get('alut_logic'), syn.get('alut_mem'), syn.get('regs'),
                                                   syn.get('mlab_bits'), syn.get('block_bits'), syn.get('dsp')))
    for r in rams:
        print('  RAM       : %-58s %-5s %-24s %s deep x %s wide' % (r[0][-58:], r[1], r[2], r[3], r[4]))
    if fit:
        print('  Fitter    : ALMs needed %s (placed %s, recoverable by dense packing %s, memory %s), '
              'ALUTs %s, registers %s, M10K %s, DSP %s' % (fit['alms_needed'], fit['alms_used'],
                                                           fit['recoverable'], fit['alms_mem'], fit['aluts'],
                                                           fit['regs'], fit['m10k'], fit['dsp']))
    if slacks:
        print('  Timing    : %s -> %s%s' % (clock_txt, 'MET' if met else 'VIOLATED',
              ('; constrained Fmax %s MHz' % min(fmax.values())) if fmax else ''))
    print('  RESULT    : alms=%s fmax=%s setup=%s hold=%s aluts=%s regs=%s mlab_bits=%s m10k=%s dsp=%s'
          % (fit.get('alms_needed'), min(fmax.values()) if fmax else None, worst_setup, worst_hold, fit.get('aluts'), fit.get('regs'),
             syn.get('mlab_bits'), fit.get('m10k'), fit.get('dsp')))


if __name__ == '__main__':
    main()
