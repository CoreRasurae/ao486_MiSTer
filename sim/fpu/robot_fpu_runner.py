#!/usr/bin/env python3
"""Run one real- or protected-mode CPU+FPU test image on iverilog or Vivado xsim."""
import argparse, re, subprocess, sys, os

HERE = os.path.abspath(os.path.dirname(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '../..'))
UDEV_SHIM_DIR = os.path.join(ROOT, 'CoreTCL/scripts/udev_shim')

EXPECT = {
 'smoke':      [('M1000','1234'),('M1004','1234'),('M1008','BEEF'),('MAGIC','600DF00D')],
 'fpu_m32':    [('MAGIC','600DF00D'),('R32','40400000')],
 'fpu_m64':    [('MAGIC','600DF00D'),('R64_LO','00000000'),('R64_HI','40080000')],
 'fpu_m80':    [('MAGIC','600DF00D'),('R80_0','2168C235'),('R80_1','C90FDAA2'),('R80_2','00004000')],
 'fpu_int':    [('MAGIC','600DF00D'),('I32','0001E240'),('I64_LO','12345678'),('I64_HI','00000001')],
 'fpu_status': [('MAGIC','600DF00D'),('SW','0000')],
 'fpu_regs':   [('MAGIC','600DF00D'),('R32','40400000'),('R64_LO','40800000'),
                ('R80_0','40000000')],
 # FPU disabled = 486SX without a coprocessor.  The core identifies itself
 # as the original 486SX; ESC traps with #NM iff CR0.EM or CR0.TS is set; with
 # both clear the CPU runs the ESC memory cycles itself with an all-ones
 # coprocessor bus (every store writes FFh, FSTSW AX loads FFFFh), exactly as
 # a real i486SX (FPU_LUT_reduction.md 53.6).
 'fpu_sx_cpuid': [('MAGIC','600DF00D'),('R64_LO','0000045B'),('M1000','0000045B'),
                  ('M1004','00000000'),('M1008','00000000')],
 'fpu_sx_nm':   [('MAGIC','600DF00D'),('M1000','00000001'),('M1004','00000003'),
                 ('M1008','00000006'),('I32','0000FFFF'),('I64_LO','00005A5A'),
                 ('R32','5A5A5A5A')],
 'fpu_sx_bus':  [('MAGIC','600DF00D'),('M1000','00000001'),('M1004','00000001'),
                 ('M1008','00000001'),('I64_LO','00000000'),('I32','0000FFFF'),
                 ('SW','FFFF'),('R32','5A5AFFFF'),
                 ('T0_0','FFFFFFFF'),('T0_1','FFFFFFFF'),('T0_2','FFFF')],
 # BIOS POST coprocessor probe (rombios.c math_coprocessor_detect): the
 # second FINIT clears the status word on a coprocessor (ZF=0), the
 # all-ones bus of the 486SX mode leaves it set (ZF=1).  M1008 is the
 # equipment word 40:10 itself: bit 1 lives in the LOW byte
 'fpu_bios_detect':    [('MAGIC','600DF00D'),('M1000','00000023'),('M1004','000002FF'),('M1008','00000023')],
 'fpu_sx_bios_detect': [('MAGIC','600DF00D'),('M1000','0000FF21'),('M1004','000000FD'),('M1008','00000021')],
 # enabled FPU (486DX mode): reset EDX & CPUID=0x0415/EDX=1, Linux FPU probe
 # (FSW=0x0000, FCW=0x037F), Linux FDIV bug check (0), FWAIT #NM with MP&TS=1.
 'fpu_cpuid':  [('MAGIC','600DF00D'),('R64_LO','00000415'),('M1000','00000415'),
                ('M1004','00000001'),('SW','0000'),('R32','0000037F'),
                ('I32','00000000'),('M1008','00000007')],
 # transcendental results are the Bochs x87 golden 80-bit values for the
 # exact input encodings used by the .asm stimuli (fpu_trans1: the v2 FPU
 # golden model with the minimax tables / corrections of D48,
 # rtl/ao486/fpu/FPU_LUT_reduction.md 57 - FYL2X and FYL2XP1 moved by a few
 # hundred ulp towards the correctly rounded value)
 # EXCEPTION (MCPDIAG-guided, 2026-12-26): the genuine 80487 delivers the results
 # of the LOG / EXP family (F2XM1, FYL2X, FYL2XP1) truncated from a 68-bit internal
 # significand that was rounded to nearest (chop after round-to-nearest at 64+4
 # bits), not rounded to nearest at 64 bits.  Evidence, reverse-engineered from
 # MCPDIAG's loaded diagnostic module: (1) its Transcendental Test applies F2XM1
 # three times to log10(2) and compares exactly against 3FFC 83A4D99B068361BC -
 # the round-to-nearest chain gives ...61BE, the chopped chain ...61BB, only
 # "round to 68 bits, then chop" gives ...61BC; (2) its detection fingerprint
 # compares FYL2XP1(log2-chain) exactly against 3FFE E0D37FC33549B37B (exact
 # fraction 0.5016 ulp: delivered downwards).  T1 = 2*log2(3) (exact fraction
 # 0.8126 ulp: Bochs rounds up to ...43D0, the 80487 delivers ...43CF) and T2 =
 # FYL2XP1(0.5) (fraction 0.6252: ...87A0 / ...879F) follow that rule; T0 =
 # F2XM1(0.5) (fraction 0.3983) is the same under both.  FPATAN (T3 here) and
 # FSIN / FCOS / FPTAN (trans2) are round-to-nearest at 64 bits as CW.RC says -
 # MCPDIAG's own FPATAN chain fingerprint (3FFE D68E..F77E after seven FPATANs)
 # proves it.  r68 in validation/fpu/tools/fpu_trans_ucode.py.
 'fpu_trans1': [('MAGIC','600DF00D'),
   ('T0_0','E7799211'),('T0_1','D413CCCF'),('T0_2','3FFD'),
   ('T1_0','FDEB43CF'),('T1_1','CAE00D1C'),('T1_2','4000'),
   ('T2_0','FBD6879F'),('T2_1','95C01A39'),('T2_2','3FFE'),
   ('T3_0','34F70924'),('T3_1','A4BC7D19'),('T3_2','3FFE')],
 'fpu_trans2': [('MAGIC','600DF00D'),
   ('T4_0','FFFFF8D5'),('T4_1','FFFFFFFF'),('T4_2','3FFD'),
   ('T5_0','0000072B'),('T5_1','80000000'),('T5_2','3FFE'),
   ('T6_0','F9DE6614'),('T6_1','B504F333'),('T6_2','3FFE'),
   ('T7_0','F9DE62F5'),('T7_1','B504F333'),('T7_2','3FFE'),
   ('T8_0','FFFFFB96'),('T8_1','FFFFFFFF'),('T8_2','3FFE'),
   ('T9_0','00000000'),('T9_1','80000000'),('T9_2','3FFF')],
 'pm_cpu':     [('MAGIC','600DF00D'),('M1000','00000008'),('M1004','00000010'),
                ('M1008','00000001')],
 'pm_fpu':     [('MAGIC','600DF00D'),('R32','40400000'),('R64_LO','00000000'),
                ('R64_HI','40080000'),('R80_0','2168C235'),('R80_1','C90FDAA2'),
                ('R80_2','00004000'),('SW','2000')],
 'fpu_hazard': [('MAGIC','600DF00D'),('M1000','00000000'),('M1004','0000BEEF'),
                ('M1008','0000CAFE'),('R32','00000000')],
 # FPU instruction stream under a rain of interrupts (+IRQRAIN, about 24 accepted
 # interrupts per iteration - several per ESC): 24 iterations each of the MCPDIAG
 # loop-B sequence (FLDPI/FLDLG2/FDIVP/FLD m80/FCOM), of FPATAN and of the store
 # forms FSTP m32 / FSTP m80, with the stack checked after every ESC; at least 1500
 # interrupts taken (M1008 = 1, R32 = count); I32 / I64 / SW = failure info
 'fpu_irq':    [('MAGIC','600DF00D'),('M1000','00000018'),('M1004','00000018'),
                ('M1008','00000001'),('R64_LO','00000018'),
                ('I32','00000000'),('SW','0000')],
 # Real-mode 16-bit & 32-bit FNSTENV/FSTENV/FLDENV/FNSAVE/FSAVE/FRSTOR (incl. all 8 stack regs)
 'fpu_env':    [('MAGIC','600DF00D'),('M1000','00000001'),('M1004','00000002'),('M1008','00000003'),
   ('T0_0','2168C235'),('T0_1','C90FDAA2'),('T0_2','4000'),
   ('T1_0','00000000'),('T1_1','80000000'),('T1_2','3FFF'),
   ('T2_0','FBCFF799'),('T2_1','9A209A84'),('T2_2','3FFD'),
   ('T3_0','D1CF79AC'),('T3_1','B17217F7'),('T3_2','3FFE'),
   ('T4_0','2168C235'),('T4_1','C90FDAA2'),('T4_2','4000'),
   ('T5_0','5C17F0BC'),('T5_1','B8AA3B29'),('T5_2','3FFF'),
   ('T6_0','CD1B8AFE'),('T6_1','D49A784B'),('T6_2','4000'),
   ('T7_0','00000000'),('T7_1','00000000'),('T7_2','0000'),
   ('T8_0','00000000'),('T8_1','80000000'),('T8_2','3FFF')],
 # Protected-mode 32-bit (Linux fregs_state) & 16-bit FNSTENV/FLDENV/FNSAVE/FRSTOR
 'pm_fpu_env': [('MAGIC','600DF00D'),('M1000','00000008'),('M1004','00000010'),('M1008','00000001'),
   ('T0_0','2168C235'),('T0_1','C90FDAA2'),('T0_2','4000'),
   ('T1_0','00000000'),('T1_1','80000000'),('T1_2','4000'),
   ('T2_0','5C17F0BC'),('T2_1','B8AA3B29'),('T2_2','3FFF'),
   ('T3_0','00000000'),('T3_1','80000000'),('T3_2','3FFF')],
 # 486SX in protected mode: all-ones images and numeric stores; an FPU store
 # beyond a segment limit raises #GP(selector) and writes nothing, CR0.EM = 1
 # turns it into #NM
 'pm_fpu_sx':  [('MAGIC','600DF00D'),('M1000','00000001'),('M1004','00000002')],
 # Linux 6.x boot-time FPU sequences of an 80486DX (no CPUID) in protected mode with paging on:
 # 1 = the kernel's fpu__probe_without_cpuid() passed, 2 = fnsave/fwait/frstor under paging
 # correct, 3 = the FDIV check gives 0
 'pm_fpu_page': [('MAGIC','600DF00D'),('M1000','00000001'),('M1004','00000002'),('M1008','00000003')],
}


def FPU_OFF(test):
    """Tests that run with the FPU disabled (486SX without a coprocessor)."""
    return 'fpu_sx' in test


IRQ_CYCLES = 800000

# images the Robot suite also runs with the 80487 on clk / 2 (--half); the netsim gate
# takes them as "<name>:half"
HALF_TESTS = ['fpu_m32', 'fpu_m64', 'fpu_m80', 'fpu_int', 'fpu_status', 'fpu_regs',
              'fpu_bios_detect', 'fpu_cpuid', 'fpu_trans1', 'fpu_trans2', 'pm_fpu',
              'fpu_hazard', 'fpu_env', 'pm_fpu_env', 'pm_fpu_page', 'fpu_irq']


def IRQ_RAIN(test):
    """Tests that run with the testbench's interrupt rain (+IRQRAIN)."""
    return test == 'fpu_irq'


def plusargs_iverilog(test, half=False, irreg=False, cacheon=False):
    args = []
    if cacheon:
        args.append('+CACHEON')
    if FPU_OFF(test):
        args.append('+FPUOFF')
    if half:
        args.append('+FPUHALF')
    if irreg:
        # the 80487 on arbitrary core edges: the CPU <-> FPU handshake (fpu_link.v) must not care
        args.append('+IRRFPU')
    if IRQ_RAIN(test):
        # the interrupt handler costs about 130 cycles per interrupt: the rain
        # needs a longer budget than the other tests
        args += ['+IRQRAIN', '+CYCLES=%d' % IRQ_CYCLES]
    return args


def plusargs_xsim(test, half=False, irreg=False, cacheon=False):
    args = []
    if cacheon:
        args += ['--testplusarg', 'CACHEON']
    if FPU_OFF(test):
        args += ['--testplusarg', 'FPUOFF']
    if half:
        args += ['--testplusarg', 'FPUHALF']
    if irreg:
        args += ['--testplusarg', 'IRRFPU']
    if IRQ_RAIN(test):
        args += ['--testplusarg', 'IRQRAIN', '--testplusarg', 'CYCLES=%d' % IRQ_CYCLES]
    return args


def vivado_env():
    env = os.environ.copy()
    shim_so = os.path.join(UDEV_SHIM_DIR, 'libudev.so.1')
    if os.path.isfile(shim_so):
        prev = env.get('LD_LIBRARY_PATH', '')
        env['LD_LIBRARY_PATH'] = UDEV_SHIM_DIR + (':' + prev if prev else '')
    return env


def parse(out):
    v = {}
    for line in out.splitlines():
        m = re.match(r'DONE magic=([0-9A-Fa-f]+)', line)
        if m: v['MAGIC'] = m.group(1).upper()
        m = re.match(r'M1000=([0-9A-Fa-f]+) M1004=([0-9A-Fa-f]+) M1008=([0-9A-Fa-f]+)', line)
        if m: v['M1000'], v['M1004'], v['M1008'] = [x.upper() for x in m.groups()]
        m = re.match(r'R32=([0-9A-Fa-f]+)', line)
        if m: v['R32'] = m.group(1).upper()
        m = re.match(r'R64=([0-9A-Fa-f]+) ([0-9A-Fa-f]+)', line)
        if m: v['R64_LO'], v['R64_HI'] = m.group(1).upper(), m.group(2).upper()
        m = re.match(r'R80=([0-9A-Fa-f]+) ([0-9A-Fa-f]+) ([0-9A-Fa-f]+)', line)
        if m: v['R80_0'], v['R80_1'], v['R80_2'] = [x.upper() for x in m.groups()]
        m = re.match(r'I32=([0-9A-Fa-f]+) I64=([0-9A-Fa-f]+) ([0-9A-Fa-f]+) SW=([0-9A-Fa-f]+)', line)
        if m: v['I32'], v['I64_LO'], v['I64_HI'], v['SW'] = [x.upper() for x in m.groups()]
        for m in re.finditer(r'T(\d)=([0-9A-Fa-f]+) ([0-9A-Fa-f]+) ([0-9A-Fa-f]+)', line):
            i = m.group(1)
            v['T%s_0' % i], v['T%s_1' % i], v['T%s_2' % i] = [x.upper() for x in m.groups()[1:]]
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--test', choices=EXPECT, required=True)
    ap.add_argument('--half', action='store_true',
                    help='80487 on clk / 2 (the mode of every CPU clock above 47 MHz, ao486.sv; rtl/ao486/fpu_clk_div.v)')
    ap.add_argument('--irreg', action='store_true',
                    help='80487 on arbitrary core edges: the divider enable driven with random 1..2-cycle stretches '
                         '(clk, clk / 2, clk / 3, any phase) - the CPU <-> FPU handshake of rtl/ao486/fpu_link.v '
                         'must be ratio- and phase-agnostic')
    ap.add_argument('--cacheon', action='store_true',
                    help='the core\'s L1 caches enabled (+CACHEON) - the board\'s default')
    ap.add_argument('--sim', choices=('iverilog', 'xsim'),
                    default=os.environ.get('FPU_SIM', 'iverilog'))
    a = ap.parse_args()
    env = None
    if a.sim == 'xsim':
        env = vivado_env()
        args = ['xsim', 'tb_robot_fpu_xsim', '-runall',
                '--testplusarg', 'HEX=' + a.test + '.hex'] + plusargs_xsim(a.test, a.half, a.irreg, a.cacheon)
    else:
        args = ['vvp', 'tb_robot_fpu.vvp', '+HEX=' + a.test + '.hex'] + plusargs_iverilog(a.test, a.half, a.irreg, a.cacheon)
    p = subprocess.run(args, cwd=HERE, env=env, text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(p.stdout)
    if a.half:
        print('FPU clock: clk / 2 (half)')
    if a.irreg:
        print('FPU clock: irregular (random stretches, arbitrary core edges)')
    if a.cacheon:
        print('L1 caches: on')
    v = parse(p.stdout)
    bad = []
    for k, exp in EXPECT[a.test]:
        got = v.get(k)
        print('CHECK %s got=%s exp=%s' % (k, got, exp))
        ok = (got is not None and int(got, 16) == int(exp, 16))
        if not ok:
            bad.append(k)
    print('RUNNER_RESULT ' + ('PASS' if not bad and p.returncode == 0 else 'FAIL'))
    return 0 if not bad and p.returncode == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
