#!/usr/bin/env python3
"""Post-synthesis functional simulation of the CPU+FPU test images.

The Robot suite (robot_fpu_runner.py) runs the RTL under iverilog or xsim.
This gate synthesises the `ao486` core out of context (the file list of
CoreTCL/scripts/add_ao486_sources.tcl), writes the post-synthesis netlist
(`write_verilog -mode funcsim`) and runs the same images on it with xsim -
against what synthesis actually produces, not against the RTL text.

Usage (from sim/fpu/, Vivado on PATH, or via `make netsim`):
    python3 netsim/netsim.py synth            # 1.5 min -> netsim/out/ao486_funcsim.v
    python3 netsim/netsim.py build            # tb_net.v, xvlog + xelab -> xsim.dir
    python3 netsim/netsim.py run [tests...]   # xsim, one directory per test
    python3 netsim/netsim.py all [tests...]   # synth + build + run (default: every test)

Results are compared with the EXPECT table of robot_fpu_runner.py; the exit
code is 0 only when every test passes.  xsim keeps its invocation state in
the working directory, so parallel runs get one directory per test
(netsim/out/run_<test>/).
"""
import argparse, glob, os, re, shutil, subprocess, sys, time

HERE = os.path.abspath(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import robot_fpu_runner as rfr                                      # noqa: E402
import build_fpu_tests as bft                                       # noqa: E402

ROOT = bft.ROOT
OUT = os.path.join(HERE, 'out')


def log(msg):
    print('[netsim] ' + msg, flush=True)


def run(cmd, cwd=None, env=None, out=None):
    with open(out, 'w') if out else open(os.devnull, 'w') as fo:
        p = subprocess.run(cmd, cwd=cwd, env=env, stdout=fo, stderr=subprocess.STDOUT)
    if p.returncode != 0:
        log('command failed (%d): %s' % (p.returncode, ' '.join(cmd)))
        if out:
            os.system('tail -5 %s' % out)
        sys.exit(1)


def synth():
    """Out-of-context synthesis of ao486 + functional netlist."""
    os.makedirs(OUT, exist_ok=True)
    sources = [os.path.join(ROOT, 'rtl/ao486', f) for f in (
        'defines.v', 'startup_default.v', 'exception.v', 'global_regs.v', 'ao486.v', 'fpu_glue.v', 'fpu_link.v', 'fpu_clk_div.v')]
    for d in ('pipeline', 'memory'):
        sources += sorted(glob.glob(os.path.join(ROOT, 'rtl/ao486', d, '*.v')))
    # rtl/ao486/autogen/*.v are `include fragments, not modules (see add_ao486_sources.tcl)
    sources += [os.path.join(ROOT, 'rtl/ao486/fpu', f) for f in bft.FPU_SRC]
    sources += [os.path.join(ROOT, 'rtl/cache/l1_icache.v'), os.path.join(ROOT, 'rtl/cache/l2_cache.v')]
    sources += [os.path.join(ROOT, p) for p in bft.CPU_EXTRA_SRC]
    tcl = os.path.join(OUT, 'synth.tcl')
    with open(tcl, 'w') as f:
        f.write('set root %s\nset out %s\n' % (ROOT, OUT))
        f.write('foreach id {{Synth 8-6901} {Synth 8-992} {Synth 8-2611} {Synth 8-3332} {Synth 8-7129} '
                '{Synth 8-6157} {Synth 8-6155} {Synth 8-3848} {Synth 8-6859} {Synth 8-3333}} '
                '{ catch { set_msg_config -id $id -limit 1000000 } }\n')
        f.write('read_verilog -sv [list \\\n    ' + ' \\\n    '.join(sources) + ' ]\n')
        f.write('set_property include_dirs [list %s/rtl/ao486 %s/rtl/ao486/fpu %s/sys %s/rtl/ao486/memory '
                '%s/rtl/ao486/pipeline] [current_fileset]\n' % ((ROOT,) * 5))
        f.write('synth_design -top ao486 -part xczu3eg-sfvc784-1-e -mode out_of_context\n')
        f.write('report_utilization -file $out/util.rpt\n')
        f.write('write_checkpoint -force $out/ao486_post_synth.dcp\n')
        f.write('write_verilog -force -mode funcsim -file $out/ao486_funcsim.v\n')
        f.write('puts NETSYNTH_DONE\nexit\n')
    t0 = time.time()
    run(['vivado', '-nojournal', '-log', 'synth.log', '-mode', 'batch', '-source', tcl],
        cwd=OUT, out=os.path.join(OUT, 'synth.out'))
    if not os.path.isfile(os.path.join(OUT, 'ao486_funcsim.v')):
        log('synthesis produced no netlist')
        sys.exit(1)
    log('synthesis done in %.0f s' % (time.time() - t0))


def make_tb():
    """tb_net.v = tb_robot_fpu.v without hierarchical references; finishes 50 cycles after MAGIC."""
    s = open(os.path.join(HERE, '..', 'tb_robot_fpu.v')).read()
    old = " for(i=0; i<cycles && !(finished && grace>64); i=i+1) @(posedge clk);\n"
    if s.count(old) != 1:
        log('tb_robot_fpu.v changed: cannot derive tb_net.v')
        sys.exit(1)
    s = s.replace(old, ' fork\n  begin : timeout repeat(cycles)@(posedge clk); end\n'
                       '  begin : done wait (mem[32\'h00000889] == 32\'h600DF00D); repeat(50)@(posedge clk); end\n'
                       ' join_any\n disable fork;\n')
    refs = r'\bdut\.\w+(?:\.\w+)*'          # every hierarchical reference into the netlist
    n = len(re.findall(refs, s))
    s = re.sub(refs, '32\'h0', s)
    s = s.replace('module tb_robot_fpu;', 'module tb_net;')
    open(os.path.join(OUT, 'tb_net.v'), 'w').write(s)
    return n


def build():
    os.makedirs(OUT, exist_ok=True)
    n = make_tb()
    inc = ['-i', os.path.join(ROOT, 'rtl/ao486')]
    run(['xvlog', '-sv'] + inc + ['ao486_funcsim.v', 'tb_net.v'], cwd=OUT, out=os.path.join(OUT, 'xvlog.log'))
    tops = ['tb_net'] + (['glbl'] if 'module glbl' in open(os.path.join(OUT, 'ao486_funcsim.v')).read() else [])
    run(['xelab', '--debug', 'typical', '-L', 'unisims_ver', '-L', 'unimacro_ver'] + tops +
        ['-s', 'tb_net_sim'], cwd=OUT, out=os.path.join(OUT, 'xelab.log'))
    log('snapshot built (%d hierarchical references removed from the testbench)' % n)


def run_tests(tests):
    for t in tests:
        d = os.path.join(OUT, 'run_' + t)
        if os.path.isdir(d):
            shutil.rmtree(d)
        os.makedirs(d)
        for h in glob.glob(os.path.join(HERE, '..', '*.hex')):
            shutil.copy(h, d)
        shutil.copytree(os.path.join(OUT, 'xsim.dir'), os.path.join(d, 'xsim.dir'))
    procs = {}
    for t in tests:
        # FPUOFF / IRQRAIN / CYCLES / FPUHALF exactly as the Robot runner passes them
        name, half = (t[:-5], True) if t.endswith(':half') else (t, False)
        args = ['xsim', 'tb_net_sim', '-runall', '--testplusarg', 'HEX=%s.hex' % name] + rfr.plusargs_xsim(name, half)
        fo = open(os.path.join(OUT, 'run_' + t, 'xsim.log'), 'w')
        procs[t] = (subprocess.Popen(args, cwd=os.path.join(OUT, 'run_' + t), stdout=fo, stderr=subprocess.STDOUT), fo)
    bad = []
    for t in tests:
        p, fo = procs[t]
        p.wait()
        fo.close()
        text = open(os.path.join(OUT, 'run_' + t, 'xsim.log'), errors='replace').read()
        v = rfr.parse(text)
        ok = v.get('MAGIC') == '600DF00D'
        for k, exp in rfr.EXPECT[name]:
            got = v.get(k)
            if got is None or int(got, 16) != int(exp, 16):
                ok = False
                log('%s: %s got=%s exp=%s' % (t, k, got, exp))
        log('%-20s %s' % (t, 'PASS' if ok else 'FAIL'))
        if not ok:
            bad.append(t)
    log('%d / %d PASS on the post-synthesis netlist' % (len(tests) - len(bad), len(tests)))
    return 0 if not bad else 1


def main():
    ap = argparse.ArgumentParser(description='post-synthesis functional simulation of the FPU test images')
    ap.add_argument('step', choices=('synth', 'build', 'run', 'all'))
    ap.add_argument('tests', nargs='*',
                    help='test names, optionally ":half" (default: all images of build_fpu_tests.TESTS, '
                         'the FPU images also on clk / 2)')
    a = ap.parse_args()
    tests = a.tests or bft.TESTS + [t + ':half' for t in rfr.HALF_TESTS]
    for t in tests:
        name = t[:-5] if t.endswith(':half') else t
        if name not in rfr.EXPECT:
            sys.exit('unknown test ' + t)
    rc = 0
    if a.step in ('synth', 'all'):
        synth()
    if a.step in ('build', 'all'):
        build()
    if a.step in ('run', 'all'):
        rc = run_tests(tests)
    sys.exit(rc)


if __name__ == '__main__':
    main()
