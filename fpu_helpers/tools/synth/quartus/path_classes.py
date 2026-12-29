#!/usr/bin/env python3
"""path_classes.py - classify the worst setup paths of a standalone-FPU Quartus run.

    path_classes.py <workdir> [limit]

Reads <workdir>/sta_paths_summary.rpt (report_paths.tcl) and groups the paths by
their start and end register class (microcode ROM output, stack file, WRF, the
register banks of u_core, ...) with the worst slack, the mean logic level count and
the share of interconnect delay - what decides between "restructure" and "re-place".
"""
import re
import sys
from collections import defaultdict


def root(node):
    """register class of a node name"""
    n = node.split('|')[-1]
    if 'store_rtl_0' in node:
        return 'urom(uw)'
    if re.match(r'wrf[01](~|\[)', n):
        return 'wrf'
    if re.match(r'stk[0-9]', n):
        return 'stk'
    if re.match(r'(ca|cb|iu_\w+|y_r|x_r|lzc_r|sfr|loop\w*|of\w+|ra|rb)(~|\[|$)', n):
        return 'u_core:' + re.match(r'[a-z_0-9]+', n).group(0)
    m = re.match(r'[A-Za-z_][A-Za-z_0-9]*', n)
    return 'top:' + (m.group(0) if m else n)


def main():
    work = sys.argv[1]
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    rows = []
    for line in open(work + '/sta_paths_summary.rpt', errors='replace'):
        if not line.startswith(';') or 'From Node' in line:
            continue
        f = [c.strip() for c in line.strip(';').split(';')]
        if len(f) < 9 or not re.match(r'^-?[\d.]+$', f[0]):
            continue
        rows.append(dict(slack=float(f[0]), frm=f[1], to=f[2], skew=float(f[6]) if re.match(r'^-?[\d.]+$', f[6]) else 0.0,
                         data=float(f[7]) if re.match(r'^-?[\d.]+$', f[7]) else 0.0,
                         levels=int(f[8]) if f[8].isdigit() else 0))
        if len(rows) >= limit:
            break
    if not rows:
        print('no paths')
        return
    cls = defaultdict(list)
    for r in rows:
        cls[(root(r['frm']), root(r['to']))].append(r)
    print('worst slack %.3f ns; %d paths listed, %d of them violated' %
          (min(r['slack'] for r in rows), len(rows), sum(1 for r in rows if r['slack'] < 0)))
    print('%-44s %-34s %5s %8s %7s %7s' % ('from', 'to', 'n', 'worst', 'levels', 'data ns'))
    for key, rs in sorted(cls.items(), key=lambda kv: min(r['slack'] for r in kv[1])):
        rs.sort(key=lambda r: r['slack'])
        print('%-44s %-34s %5d %8.3f %7.1f %7.2f' %
              (key[0][:44], key[1][:34], len(rs), rs[0]['slack'],
               sum(r['levels'] for r in rs) / len(rs), rs[0]['data']))
    # slack histogram of the listed endpoints
    bins = defaultdict(int)
    for r in rows:
        bins[int(-r['slack'])] += 1
    print('violated endpoints by ns of violation (floor):',
          ' '.join('%d:%d' % (k, bins[k]) for k in sorted(bins) if k >= 0))


if __name__ == '__main__':
    main()
