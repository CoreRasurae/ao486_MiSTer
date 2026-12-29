#!/usr/bin/env python3
"""gen_spec.py - special-operand vector sets for the differential testbench.

  tools/gen_spec.py <out_dir>

Writes <out_dir>/spec_<OP>.hex (tb_trace.v vector format, expected fields =
don't care): every pair of a list of special values - NaNs (quiet / signing,
both signs), infinities, zeros, the exponent-7FFF forms without the integer
bit, denormals, pseudo-denormals, unnormals, extremes and a few plain numbers -
with ST(1) as the argument (fop = D8 C9 ..), plus directed vectors for the
other forms of the opcode (pop / ST(i) destination / memory forms, rounding
modes, unmasked exceptions).  The random stimulus (gen_stim.py) puts the
argument into ST(i) for a random i, and the registers other than ST(0) /
ST(1) hold zeros, so these combinations hardly ever reach the engine there.

Since the re-baselining of 49.8 the sets cover every operand class of the
implemented opcodes (FMUL, FADD, the compares, FXAM); the reference is the
oracle v3:
  tools/run_trace.sh /work/fpuwork/baseline_fixed_v3 /work/fpuwork/tr_spec /work/fpuwork/stim 8 "spec_*.hex"
  cp /work/fpuwork/tr_spec/spec_*.trace /work/fpuwork/tr_base_v3/
then tools/cmp_trace.py covers the set like every other file; to see which
operand classes differ: tools/cmpclass.py <ref.trace> <new.trace> <stim>.
"""
import os
import sys

QNAN = (0x7FFFC000000000000000, 0xFFFFC000000000000000)      # quiet NaN
SNAN = (0x7FFF8000000000000001, 0xFFFF8000000000000001)      # signalling NaN
INF = (0x7FFF8000000000000000, 0xFFFF8000000000000000)       # infinity
ZERO = (0x00000000000000000000, 0x80000000000000000000)      # +-0
U7 = (0x7FFF7FFFFFFFFFFFFFFF, 0xFFFF7FFFFFFFFFFFFFFF)        # exponent 7FFF without the integer bit
U7Z = (0x7FFF0000000000000000, 0xFFFF0000000000000000)       # ... with a zero significand
MAX = (0x7FFE8000000000000000, 0xFFFE8000000000000000)       # largest finite
MINN = (0x00018000000000000000, 0x80018000000000000000)      # smallest denormal
DEN = (0x00004000000000000000, 0x80004000000000000000)       # denormal
PDEN = (0x00008000000000000000, 0x8000C000000000000000)      # pseudo-denormal (integer bit set, field 0)
UNN = (0x3FFF4000000000000000, 0xBFFF4000000000000000)       # unnormal (field 3FFF, no integer bit)
UNN2 = (0x00017FFFFFFFFFFFFFFF, 0x7FFE0000000000000001)       # unnormal at the exponent extremes
NUM = (0x3FFF8000000000000000, 0x40008000000000000000, 0xBFFF8000000000000000, 0x3FFD9A209A84FBCFF799)

SPECIALS = [v for g in (QNAN, SNAN, INF, ZERO, U7, U7Z, MAX, MINN, DEN, PDEN, UNN, UNN2, NUM) for v in g]

# m32 / m64 encodings of the special classes (the memory operand of the real
# memory forms; the bench puts the raw bits into ST(0) as well)
F32 = {"qnan": 0x7FC00000, "snan": 0x7F800001, "inf": 0x7F800000, "ninf": 0xFF800000,
       "max": 0x7F7FFFFF, "den": 0x00000001, "zero": 0x00000000, "one": 0x3F800000,
       "min": 0x00800000, "nqnan": 0xFFC10000}
F64 = {"qnan": 0x7FF8000000000000, "snan": 0x7FF0000000000001, "inf": 0x7FF0000000000000,
       "ninf": 0xFFF0000000000000, "max": 0x7FEFFFFFFFFFFFFF, "den": 0x0000000000000001,
       "zero": 0, "one": 0x3FF0000000000000, "min": 0x0010000000000000, "nqnan": 0xFFF4000000000000}


def vec(fop, a, b, cw=0x037F, itop=0):
    return "%03X %020X %020X %04X B FFFF x x x x x %d" % (fop, a, b, cw, itop)


def gen_fmul():
    """FMUL: ST(0) x ST(1) for every pair, then the pop / ST(i) / memory
    forms, the rounding modes and unmasked exceptions."""
    qn, qnn, sn, snn, inf, infn, z, zn = QNAN + SNAN + INF + ZERO
    u7, u7n, u7z, u7zn = U7 + U7Z
    mx, mxn, minden, mindenn = MAX + MINN
    one, two, neg1, lg2 = NUM
    lines = []
    for a in SPECIALS:
        for b in SPECIALS:
            lines.append(vec(0x0C9, a, b))
    # DE C9: FMULP ST(1), ST(0) (pop) ; DC C9: FMUL ST(1), ST(0) (ST(i) destination) ; FMUL ST(0), ST(0)
    lines += [vec(0x6C9, u7, one), vec(0x4C9, sn, qn, itop=3), vec(0x4C9, qn, sn, itop=5), vec(0x0C8, u7, one),
              vec(0x6C8, u7, z, itop=6)]
    # ST(0) holding the raw bits of an m32 / m64 encoding (a denormal as ext80)
    # x ST(1): FMUL ST(0), ST(1) (D8 C1 / DC C1 are register forms)
    lines += [vec(0x0C1, 0x7FC00000, one), vec(0x0C1, 0xFF800000, z), vec(0x0C1, 0x7F800000, z),
              vec(0x0C1, 0x00000000, one), vec(0x0C1, 0x00800000, one, 0x027F),
              vec(0x4C1, 0x7FF0000000000000, z), vec(0x4C1, 0xFFF0000000000001, one),
              vec(0x4C1, 0x3FF0000000000001, one, 0x027F), vec(0x4C1, 0x0000000000000001, one, 0x0B7F),
              vec(0x4C1, 0x000FFFFFFFFFFFFF, one, 0x0F7F)]
    # the real memory forms: D8 /1 m32real (D8 08), DC /1 m64real (DC 08) - the
    # raw operand lands in ST(0), ST(1) is the other factor
    for k, m in sorted(F32.items()):
        for b in (one, two, neg1, MAX[0], DEN[0], PDEN[0], UNN[0], QNAN[0], SNAN[0], INF[1], z, 0x80000000000000000000):
            lines.append(vec(0x008, m, b, 0x027F if k in ("one", "max", "min") else 0x037F))
    for k, m in sorted(F64.items()):
        for b in (one, neg1, MAX[0], DEN[0], UNN[0], QNAN[0], SNAN[0], INF[1], z):
            lines.append(vec(0x408, m, b, 0x027F if k in ("one", "max", "min") else 0x037F))
    # unmasked invalid, overflow, underflow; directed rounding of overflow / underflow
    lines += [vec(0x0C9, sn, qn, 0x0000), vec(0x0C9, qn, sn, 0x0000), vec(0x0C9, inf, z, 0x0000)]
    rcs = (0x037F, 0x0B7F, 0x0F7F, 0x077F, 0x0377, 0x0B77)
    lines += [vec(0x0C9, mx, two, cw) for cw in rcs]
    lines += [vec(0x0C9, mxn, two, cw) for cw in rcs]
    lines += [vec(0x0C9, minden, 0x3FFE8000000000000000, cw) for cw in rcs]
    lines += [vec(0x0C9, mindenn, 0x3FFE8000000000000000, 0x0B7F), vec(0x0C9, DEN[0], DEN[1], 0x037F),
              vec(0x0C9, PDEN[0], PDEN[1]), vec(0x0C9, u7, u7), vec(0x0C9, u7z, u7), vec(0x0C9, u7z, minden),
              vec(0x0C9, u7z, mx)]
    lines += [vec(0x0C9, lg2, lg2, cw) for cw in (0x037F, 0x027F, 0x003F, 0x007F, 0x0F3F)]
    return lines


def gen_fadd():
    """FADD ST(0), ST(1) for every pair of special values, the FSUB / FSUBR /
    pop / ST(i) forms on the class boundaries, and the m32 / m64 memory forms
    with NaN / infinity / denormal operands (49.8)."""
    one, two, neg1, lg2 = NUM
    inf, infn = INF
    den, denn = DEN
    unn, unn2 = UNN
    u7, u7z = U7[0], U7Z[0]
    lines = []
    for a in SPECIALS:
        for b in SPECIALS:
            lines.append(vec(0x0C1, a, b))
    # FSUB ST(0),ST(1) / FSUBR / FADDP / FSUBP / FSUBRP / DC C1 (ST(i) destination) / DE C9
    for fop in (0x0E1, 0x0E9, 0x6C1, 0x6E1, 0x6E9, 0x4C1, 0x6C9):
        for a, b in ((inf, den), (den, infn), (inf, infn), (infn, inf), (unn, one), (one, unn), (u7, one),
                     (u7z, den), (den, den), (QNAN[0], den), (SNAN[0], inf), (0, denn), (MAX[0], MINN[0])):
            lines.append(vec(fop, a, b, itop=(a >> 4) & 7))
    # memory forms: D8 /0 FADD, /4 FSUB, /5 FSUBR m32real; DC /0, /4, /5 m64real
    st0 = (one, neg1, MAX[0], MINN[0], den, denn, unn, u7, u7z, QNAN[0], SNAN[0], inf, infn, 0, 0x80000000000000000000)
    for fop, enc in ((0x000, F32), (0x020, F32), (0x028, F32), (0x400, F64), (0x420, F64), (0x428, F64)):
        for k, m in sorted(enc.items()):
            for a in st0:
                lines.append(vec(fop, m, a, 0x027F if k in ("one", "max", "min") else 0x037F))
    return lines


def gen_fcom():
    """The compare family on every pair of special values, and the m32 / m64
    memory forms with NaN / infinity / denormal operands (49.8)."""
    one, two, neg1, lg2 = NUM
    lines = []
    for a in SPECIALS:
        for b in SPECIALS:
            lines.append(vec(0x0D1, a, b))
    # encodings per the 80387 manual (Appendix A): FCOMPP = DE D9, FUCOMPP = DA E9;
    # D9 D1 (FCOMP ST(1)) is reserved there and is not a compare any more
    for fop in (0x0D9, 0x6D9, 0x5E1, 0x5E9, 0x2E9):          # FCOMP, FCOMPP, FUCOM, FUCOMP, FUCOMPP
        for a in SPECIALS:
            lines.append(vec(fop, a, DEN[0] if a != DEN[0] else one, itop=(a >> 4) & 7))
    for a in SPECIALS:                                          # FTST
        lines.append(vec(0x1E4, a, 0))
    # memory forms: D8 /2 FCOM, /3 FCOMP m32real; DC /2, /3 m64real (the raw bits land in ST(0))
    st0 = (one, neg1, MAX[0], MINN[0], DEN[0], UNN[0], U7[0], QNAN[0], SNAN[0], INF[0], 0, 0x80000000000000000000)
    for fop, enc in ((0x010, F32), (0x018, F32), (0x410, F64), (0x418, F64)):
        for k, m in sorted(enc.items()):
            for a in st0:
                lines.append(vec(fop, m, a))
    return lines


def gen_fxam():
    """FXAM of every class (the 486-book table, C1 = sign)."""
    lines = []
    vals = list(SPECIALS) + [0x0000FFFFFFFFFFFFFFFF, 0x8000FFFFFFFFFFFFFFFF, 0x00018000000000000000,
                             0x80000000000000000000, 0x7FFE7FFFFFFFFFFFFFFF, 0xFFFE4000000000000000,
                             0x00017FFFFFFFFFFFFFFF, 0x7FFF0000000000000000, 0xFFFF0000000000000000]
    for v in vals:
        lines.append(vec(0x1E5, v, 0, itop=(v >> 4) & 7))
    return lines


def gen_fdiv():
    """FDIV / FDIVR: every pair of special values, pop / ST(i) / reverse /
    m32 / m64 forms (incl. independent normal ST(0) with denormal m32/m64),
    rounding modes and unmasked exceptions (step 6c)."""
    qn, qnn, sn, snn, inf, infn, z, zn = QNAN + SNAN + INF + ZERO
    u7, u7n, u7z, u7zn = U7 + U7Z
    mx, mxn, minden, mindenn = MAX + MINN
    one, two, neg1, lg2 = NUM
    lines = []
    for a in SPECIALS:
        for b in SPECIALS:
            lines.append(vec(0x0F1, a, b))                     # D8 F1: FDIV ST(0), ST(1)
    # FDIVR / FDIVS / FDIVRS / FDIVP / FDIVRP / ST(0),ST(0)
    for fop in (0x0F9, 0x4F1, 0x4F9, 0x6F1, 0x6F9, 0x0F0, 0x0F8):
        for a, b in ((inf, den_v) for den_v in (DEN[0], PDEN[0], z, infn, one)) :
            lines.append(vec(fop, a, b, itop=(b >> 4) & 7))
        for a, b in ((DEN[0], z), (DEN[0], inf), (z, DEN[0]), (z, z), (UNN[0], z), (z, UNN[0]),
                     (u7, z), (QNAN[0], DEN[0]), (SNAN[0], z), (mx, MINN[0]), (MINN[0], mx)):
            lines.append(vec(fop, a, b, itop=(a >> 4) & 7))
    # memory forms: D8 /6 FDIV, /7 FDIVR m32real; DC /6 FDIV, /7 FDIVR m64real
    st0 = (one, two, neg1, mx, minden, DEN[0], PDEN[0], UNN[0], u7, qn, sn, inf, infn, z, zn)
    for fop, enc in ((0x030, F32), (0x038, F32), (0x430, F64), (0x438, F64)):
        for k, m in sorted(enc.items()):
            for b in st0:
                lines.append(vec(fop, m, b, 0x027F if k in ("one", "max", "min") else 0x037F))
    # independent normal ST(0) with denormal / normal m32 / m64 operand (mod 00/01/10)
    for e in (0x3FFF, 0x4000, 0x7FFE):
        for m in (0x8000000000000001, 0x800FFFFFFFFFFFFF, 0x8000000000000000, 0xBFF0000000000000):
            for fop in (0x430, 0x438, 0x470, 0x4B8):
                lines.append(vec(fop, ((0x8000 | e) << 64) | m, 0, 0x037F, itop=e & 7))
        for m in (0x00000001, 0x007FFFFF, 0x00000000, 0xBF800000):
            for fop in (0x030, 0x038, 0x070, 0x0B8):
                lines.append(vec(fop, (e << 64) | (1 << 63) | m, 0, 0x037F, itop=e & 7))
    # overflow / underflow / directed rounding / unmasked ZE, OE, UE, IE
    rcs = (0x037F, 0x0B7F, 0x0F7F, 0x077F, 0x0377, 0x0B77, 0x036F, 0x0000)
    lines += [vec(0x0F1, mx, 0x3FFE8000000000000000, cw) for cw in rcs]
    lines += [vec(0x0F1, mxn, 0x3FFE8000000000000000, cw) for cw in rcs]
    lines += [vec(0x0F1, minden, two, cw) for cw in rcs]
    lines += [vec(0x0F1, mindenn, two, cw) for cw in rcs]
    lines += [vec(0x0F1, one, z, cw) for cw in (0x037F, 0x037B, 0x0000)]
    lines += [vec(0x0F1, DEN[0], z, cw) for cw in (0x037F, 0x037D, 0x037B)]
    lines += [vec(0x0F1, lg2, 0x3FFF9A209A84FBCFF799, cw) for cw in (0x037F, 0x027F, 0x007F, 0x0F3F)]
    return lines


def gen_fsqrt():
    """FSQRT: every special class, even / odd exponents, exact squares,
    denormals, pseudo-denormals, rounding / precision modes, unmasked exceptions (step 6d)."""
    lines = []
    vals = list(SPECIALS) + [
        0x3FFF8000000000000000, 0x40008000000000000000, 0x40018000000000000000,
        0x3FFE8000000000000000, 0x3FFD8000000000000000, 0x3FFF8000000000000001,
        0x40008000000000000001, 0x3FFFFFFFFFFFFFFFFFFF, 0x4000FFFFFFFFFFFFFFFF,
        0x00000000000000000001, 0x00000000000000000002, 0x00000000000000000004,
        0x00000000000000000009, 0x00007FFFFFFFFFFFFFFF, 0x80000000000000000001,
        0x00018000000000000000, 0x00028000000000000000, 0x7FFEFFFFFFFFFFFFFFFF,
        0x7FFDFFFFFFFFFFFFFFFF,
    ]
    for cw in (0x037F, 0x027F, 0x007F, 0x077F, 0x0B7F, 0x0F7F, 0x035F, 0x0000):
        for v in vals:
            lines.append(vec(0x1FA, v, 0, cw, itop=(v + cw) & 7))
    return lines


def gen_fprem():
    """FPREM (D9 F8) & FPREM1 (D9 F5): all special pairs, expDiff boundaries
    (-2, -1, 0, 1, 2, 63, 64, 65, 95, 96, 128), exact ties, odd/even q,
    denormals, pseudo-denormals, unnormals, unmasked/masked underflow, PC=24/53/64."""
    lines = []
    # Every special pair for both FPREM and FPREM1
    for fop in (0x1F8, 0x1F5):
        for a in SPECIALS:
            for b in SPECIALS:
                lines.append(vec(fop, a, b, itop=((a ^ b) >> 4) & 7))
    # Directed expDiff & tie & underflow & PC cases
    def mk(s, e, sig):
        return (s << 79) | (e << 64) | sig
    cases = [
        # expDiff = -2, -1 (<= half, == half, > half), 0, 1, 2, 3, 62, 63, 64, 65, 95, 96, 128
        (mk(0, 0x3FFD, 0xC000000000000000), mk(0, 0x3FFF, 0x8000000000000000)),   # -2
        (mk(0, 0x3FFE, 0x8000000000000000), mk(0, 0x3FFF, 0x8000000000000000)),   # -1 exact tie (0.5 % 1.0)
        (mk(0, 0x3FFE, 0x8000000000000001), mk(0, 0x3FFF, 0x8000000000000000)),   # -1 just above half (odd LSB!)
        (mk(1, 0x3FFE, 0xC000000000000001), mk(0, 0x3FFF, 0x8000000000000001)),   # -1 negative > half
        (mk(0, 0x3FFF, 0xC000000000000000), mk(0, 0x3FFF, 0x8000000000000000)),   # 0 exact tie q=1 odd (1.5 % 1.0)
        (mk(0, 0x4000, 0xA000000000000000), mk(0, 0x3FFF, 0x8000000000000000)),   # 1 exact tie q=2 even (2.5 % 1.0)
        (mk(0, 0x4000, 0xE000000000000000), mk(0, 0x3FFF, 0x8000000000000000)),   # 1 exact tie q=3 odd (3.5 % 1.0)
        (mk(0, 0x4001, 0xE000000000000001), mk(0, 0x3FFF, 0x8000000000000000)),   # 2 q=7 (> half) -> q+1=8 (wrap 3-bit CC!)
        (mk(1, 0x4001, 0x8000000000000000), mk(0, 0x3FFF, 0x8000000000000000)),   # -4.0 % 1.0 -> -0.0, q=4
        (mk(0, 0x3FFF + 63, 0xFFFFFFFFFFFFFFFF), mk(0, 0x3FFF, 0x8000000000000001)),  # expDiff=63 complete
        (mk(0, 0x3FFF + 64, 0xFFFFFFFFFFFFFFFF), mk(0, 0x3FFF, 0x8000000000000001)),  # expDiff=64 incomplete (n=32)
        (mk(0, 0x3FFF + 65, 0xC90FDAA22168C235), mk(0, 0x3FFF, 0x9A209A84FBCFF799)),  # expDiff=65 incomplete (n=33)
        (mk(0, 0x3FFF + 95, 0xC90FDAA22168C235), mk(0, 0x3FFF, 0x9A209A84FBCFF799)),  # expDiff=95 incomplete (n=63)
        (mk(0, 0x3FFF + 96, 0xC90FDAA22168C235), mk(0, 0x3FFF, 0x9A209A84FBCFF799)),  # expDiff=96 incomplete (n=32)
        (mk(0, 0x7FFE, 0xFFFFFFFFFFFFFFFF), mk(0, 0x0000, 0x0000000000000001)),       # huge expDiff with tiny denormal b
        # denormal / pseudo-denormal underflow (masked & unmasked!)
        (mk(0, 0x0000, 0x0000000000000003), mk(0, 0x0000, 0x0000000000000004)),       # den expDiff=-1 > half
        (mk(0, 0x0000, 0x0000000000000005), mk(0, 0x0000, 0x0000000000000003)),       # den expDiff=0
        (mk(0, 0x0000, 0x0000000000000001), mk(0, 0x0000, 0x0000000000000004)),       # den expDiff=-2
        (mk(0, 0x0000, 0x8000000000000001), mk(0, 0x0001, 0x8000000000000000)),       # pden % min_normal -> rem = 2^-16445 (tiny!)
        (mk(0, 0x0001, 0x8000000000000001), mk(0, 0x0000, 0x8000000000000000)),       # min_normal+ulp % pden -> rem = 2^-16445 (tiny!)
        (mk(0, 0x0000, 0x8000000000000000), mk(0, 0x3FFF, 0x8000000000000000)),       # pden % 1.0 (expDiff < -2 -> normalise pden!)
    ]
    for fop in (0x1F8, 0x1F5):
        for cw in (0x037F, 0x007F, 0x027F, 0x036F, 0x0000):     # PC 64/24/53, unmasked UE (UM=0), all unmasked
            for a, b in cases:
                lines.append(vec(fop, a, b, cw, itop=(cw ^ a) & 7))
    return lines


def gen_frndint():
    """FRNDINT (D9 FC): all special classes, 0.5 ties, integers, 2^62/2^63,
    carry-out values, denormals, pseudo-denormals, unnormals, all RC & PC modes."""
    def mk(s, e, sig):
        return (s << 79) | (e << 64) | sig
    vals = list(SPECIALS) + [
        mk(0, 0x3FFE, 0x8000000000000000), mk(1, 0x3FFE, 0x8000000000000000),   # +-0.5 exact
        mk(0, 0x3FFE, 0x8000000000000001), mk(1, 0x3FFE, 0x8000000000000001),   # +-(0.5+ulp)
        mk(0, 0x3FFE, 0xFFFFFFFFFFFFFFFF), mk(1, 0x3FFE, 0xFFFFFFFFFFFFFFFF),   # +-(1-ulp)
        mk(0, 0x3FFD, 0xFFFFFFFFFFFFFFFF), mk(1, 0x3FFD, 0x8000000000000000),   # < 0.5
        mk(0, 0x3FFF, 0xC000000000000000), mk(1, 0x3FFF, 0xC000000000000000),   # +-1.5 exact tie (odd -> +-2)
        mk(0, 0x4000, 0xA000000000000000), mk(1, 0x4000, 0xA000000000000000),   # +-2.5 exact tie (even -> +-2)
        mk(0, 0x3FFF, 0xFFFFFFFFFFFFFFFF), mk(1, 0x3FFF, 0xFFFFFFFFFFFFFFFF),   # carry to 2.0
        mk(0, 0x403D, 0xFFFFFFFFFFFFFFFF), mk(1, 0x403D, 0xFFFFFFFFFFFFFFFF),   # exp=0x403D carry to 2^63
        mk(0, 0x403D, 0xFFFFFFFFFFFFFFFE), mk(0, 0x403D, 0x8000000000000001),   # exp=0x403D tie even/odd
        mk(0, 0x403E, 0x8000000000000001), mk(1, 0x403E, 0xFFFFFFFFFFFFFFFF),   # exp=0x403E exact int
        mk(0, 0x403F, 0x8000000000000001),
    ]
    lines = []
    for cw in (0x037F, 0x077F, 0x0B7F, 0x0F7F, 0x007F, 0x027F, 0x0000):
        for v in vals:
            lines.append(vec(0x1FC, v, 0, cw, itop=(v + cw) & 7))
    return lines


def gen_fscale():
    """FSCALE (D9 FD): all special pairs, |b|<1, +-1..+-65536, overflow/underflow
    masked & unmasked, double overflow, denormals, pseudo-denormals, all RC & PC."""
    def mk(s, e, sig):
        return (s << 79) | (e << 64) | sig
    lines = []
    for a in SPECIALS:
        for b in SPECIALS:
            lines.append(vec(0x1FD, a, b, itop=((a ^ b) >> 4) & 7))
    as_ = (mk(0, 0x3FFF, 0x8000000000000000), mk(1, 0x3FFF, 0xC90FDAA22168C235),
           mk(0, 0x7FFE, 0xFFFFFFFFFFFFFFFF), mk(1, 0x7FFE, 0x8000000000000000),
           mk(0, 0x0001, 0x8000000000000000), mk(1, 0x0001, 0xFFFFFFFFFFFFFFFF),
           mk(0, 0x0000, 0x0000000000000001), mk(0, 0x0000, 0x4000000000000000),
           mk(0, 0x0000, 0x8000000000000000), mk(1, 0x0000, 0xC000000000000000))
    bs_ = (mk(0, 0x3FFE, 0xFFFFFFFFFFFFFFFF), mk(1, 0x3FFE, 0x8000000000000000),  # +-0.x
           mk(0, 0x3FFF, 0x8000000000000000), mk(1, 0x3FFF, 0xC000000000000000),  # +1.0, -1.5
           mk(0, 0x4004, 0x8000000000000000), mk(1, 0x4004, 0xF800000000000000),  # +32, -62
           mk(0, 0x400D, 0x8000000000000000), mk(1, 0x400D, 0x8000000000000000),  # +-16384
           mk(0, 0x400E, 0xFFFF000000000000), mk(1, 0x400E, 0xFFFF000000000000),  # +-65535 (double ovf/uf!)
           mk(0, 0x400F, 0x8000000000000000), mk(1, 0x400F, 0x8000000000000000),  # +-65536 (huge!)
           mk(0, 0x7FFE, 0x8000000000000000), mk(1, 0x7FFE, 0x8000000000000000))  # +-max
    for cw in (0x037F, 0x077F, 0x0B7F, 0x0F7F, 0x007F, 0x0367, 0x0000):
        for a in as_:
            for b in bs_:
                lines.append(vec(0x1FD, a, b, cw, itop=(a ^ b ^ cw) & 7))
    return lines


def gen_fxtract():
    """FXTRACT (D9 F4): every special class, exponent extremes, denormals,
    pseudo-denormals, unnormals, +-0, +-inf, PC = 24/53/64."""
    def mk(s, e, sig):
        return (s << 79) | (e << 64) | sig
    vals = list(SPECIALS) + [
        mk(0, 0x3FFF, 0x8000000000000000), mk(1, 0x3FFF, 0xFFFFFFFFFFFFFFFF),
        mk(0, 0x4000, 0x8000000000000000), mk(1, 0x3FFE, 0x8000000000000000),
        mk(0, 0x0000, 0x0000000000000001), mk(1, 0x0000, 0x0000000000000001),
        mk(0, 0x0000, 0x7FFFFFFFFFFFFFFF), mk(1, 0x0000, 0x8000000000000001),
        mk(0, 0x7FFE, 0xFFFFFFFFFFFFFFFF), mk(1, 0x0001, 0x8000000000000001),
    ]
    lines = []
    for cw in (0x037F, 0x007F, 0x027F, 0x0F7F, 0x0000):
        for v in vals:
            lines.append(vec(0x1F4, v, 0, cw, itop=(v + cw) & 7))
    return lines


SETS = {"FMUL": gen_fmul, "FADD": gen_fadd, "FCOM": gen_fcom, "FXAM": gen_fxam,
        "FDIV": gen_fdiv, "FSQRT": gen_fsqrt, "FPREM": gen_fprem,
        "FRNDINT": gen_frndint, "FSCALE": gen_fscale, "FXTRACT": gen_fxtract}


def gen_memden():
    """Denormal (and normal) m32 / m64 operand with an INDEPENDENT, normal ST(0).

    The bench writes the raw operand into ST(0) as well, so in every other
    memory-form vector ST(0) is the operand (a denormal whenever the operand
    is) and a lost "denormal operand" fact is masked by DE for ST(0).  Here the
    operand doubles as a valid ST(0): for m64 a NEGATIVE operand carries bit 63
    = the integer bit, for m32 bit 63 of OPA is set, and the high 16 bits of
    OPA (unused by the m32 / m64 conversion) are the sign / exponent of ST(0).
    Found by: FSUBR m64 with the smallest subnormal double raised no DE in v2
    (49.8) - the swap-mode routines have the memory operand on port a."""
    E = (0x3FFF, 0x4000, 0x3BC9, 0x138F, 0x7FFE)        # ~1, 2, 2^-1074 (the operand's scale), tiny 2^-11264, largest
    CW = (0x037F, 0x007F, 0x0B7F, 0x277F)               # PC 64 RN, PC 24, PC 53, PC 24 chop
    m64 = (0x8000000000000001, 0x800000000000FFFF, 0x800FFFFFFFFFFFFF,      # -smallest .. -largest subnormal
           0x8000000000000000, 0xBFF0000000000000, 0xC000000000000000,      # -0, -1.0, -2.0 (normals: no DE)
           0x800FFFFFFFFFFFFF & ~0xFFF, 0xBF0FFFFFFFFFFFFF)
    m32 = (0x00000001, 0x0000FFFF, 0x007FFFFF, 0x00000000, 0xBF800000, 0xC0000000)
    lines = []
    # modrm = 00 rrr 000: /3 is 0x18 (0x30 would be /6 = FDIV, step 6)
    for fop in (0x400, 0x420, 0x428, 0x410, 0x418, 0x408):          # DC /0 /4 /5 /2 /3 /1 m64
        for e in E:
            for cw in CW:
                for m in m64:
                    lines.append(vec(fop, ((0x8000 | e) << 64) | m, 0, cw, itop=(e + cw) & 7))
    for fop in (0x000, 0x020, 0x028, 0x010, 0x018, 0x008):          # D8 /0 /4 /5 /2 /3 /1 m32
        for e in E:
            for cw in CW:
                for m in m32:
                    lines.append(vec(fop, (e << 64) | (1 << 63) | m, 0, cw, itop=(e + cw) & 7))
    return lines


def gen_fst():
    """FST / FSTP m32 / m64: tininess-after-rounding, overflow, subnormals,
    NaN payloads, unsupported encodings, CW.PC ignored, all RC, unmasked OE/UE/IE."""
    vals = [
        0x00000000000000000000, 0x80000000000000000000,
        0x00000000000000000001, 0x80000000000000000001,
        0x00004000000000000000, 0x80004000000000000000,
        0x00008000000000000000, 0x8000C000000000000000,
        0x00018000000000000000, 0x80018000000000000000,
        0x3F6A8000000000000000, 0xBF6A8000000000000000,
        0x3F698000000000000000, 0xBF698000000000000000,
        0x3F698000000000000001, 0xBF698000000000000001,
        0x3F80FFFFFF0000000000, 0xBF80FFFFFF0000000000,
        0x3F80FFFFFF0000000001, 0xBF80FFFFFF0000000001,
        0x3F80FFFFFF7FFFFFFFFF, 0xBF80FFFFFF7FFFFFFFFF,
        0x3F80FFFFFF8000000000, 0xBF80FFFFFF8000000000,
        0x3F80FFFFFE8000000000, 0xBF80FFFFFE8000000000,
        0x3F818000000000000000, 0xBF818000000000000000,
        0x407EFFFFFF0000000000, 0xC07EFFFFFF0000000000,
        0x407EFFFFFF7FFFFFFFFF, 0xC07EFFFFFF7FFFFFFFFF,
        0x407EFFFFFF8000000000, 0xC07EFFFFFF8000000000,
        0x407F8000000000000000, 0xC07F8000000000000000,
        0x3BCD8000000000000000, 0xBBCD8000000000000000,
        0x3BCC8000000000000000, 0xBBCC8000000000000000,
        0x3BCC8000000000000001, 0xBBCC8000000000000001,
        0x3C00FFFFFFFFFFFFF800, 0xBC00FFFFFFFFFFFFF800,
        0x3C00FFFFFFFFFFFFF801, 0xBC00FFFFFFFFFFFFF801,
        0x3C00FFFFFFFFFFFFFBFF, 0xBC00FFFFFFFFFFFFFBFF,
        0x3C00FFFFFFFFFFFFFC00, 0xBC00FFFFFFFFFFFFFC00,
        0x3C018000000000000000, 0xBC018000000000000000,
        0x43FEFFFFFFFFFFFFF800, 0xC3FEFFFFFFFFFFFFF800,
        0x43FEFFFFFFFFFFFFFBFF, 0xC3FEFFFFFFFFFFFFFBFF,
        0x43FEFFFFFFFFFFFFFC00, 0xC3FEFFFFFFFFFFFFFC00,
        0x43FF8000000000000000, 0xC3FF8000000000000000,
        0x3FFF8000000000000001, 0x3FFFC000000000000000,
        0x7FFEFFFFFFFFFFFFFFFF, 0xFFFEFFFFFFFFFFFFFFFF,
        0x7FFF8000000000000000, 0xFFFF8000000000000000,
        0x7FFFC000000000000000, 0xFFFFD4C5E02D9BC49DF1,
        0x7FFF8000000000000001, 0xFFFF81000000000000FF,
        0x3FFF4000000000000000, 0x7FFF7FFFFFFFFFFFFFFF, 0xFFFF0000000000000000,
    ]
    cws = [0x037F, 0x077F, 0x0B7F, 0x0F7F, 0x007F, 0x027F,
           0x037E, 0x0377, 0x036F, 0x035F, 0x0767, 0x0B67, 0x0F67, 0x0000]
    lines = []
    for fop in (0x110, 0x118, 0x158, 0x510, 0x518, 0x598):
        for cw in cws:
            for i, v in enumerate(vals):
                lines.append(vec(fop, v, 0x3FFF8000000000000000, cw, (i + cw) & 7))
    return lines


def gen_fist():
    """FIST / FISTP m16 / m32 / m64: exact range boundaries, rounding ties,
    integer indefinites, unmasked IE / PE."""
    vals = [
        0x00000000000000000000, 0x80000000000000000000,
        0x00000000000000000001, 0x80000000000000000001,
        0x00008000000000000000, 0x8000C000000000000000,
        0x3FFE7FFFFFFFFFFFFFFF, 0xBFFE7FFFFFFFFFFFFFFF,
        0x3FFDFFFFFFFFFFFFFFFF, 0xBFFDFFFFFFFFFFFFFFFF,
        0x3FFE8000000000000000, 0xBFFE8000000000000000,
        0x3FFE8000000000000001, 0xBFFE8000000000000001,
        0x3FFF8000000000000000, 0xBFFF8000000000000000,
        0x3FFFC000000000000000, 0xBFFFC000000000000000,
        0x4000A000000000000000, 0xC000A000000000000000,
        0x400DFFFE000000000000, 0xC00DFFFE000000000000,
        0x400DFFFF000000000000, 0xC00DFFFF000000000000,
        0x400E8000000000000000, 0xC00E8000000000000000,
        0x400E8000400000000000, 0xC00E8000400000000000,
        0xC00E80003FFFFFFFFFFF, 0xC00E8000400000000001,
        0xC00E8000800000000000,
        0x401DFFFFFFFE00000000, 0xC01DFFFFFFFE00000000,
        0x401DFFFFFFFF00000000, 0xC01DFFFFFFFF00000000,
        0x401E8000000000000000, 0xC01E8000000000000000,
        0xC01E8000000040000000, 0xC01E800000003FFFFFFF, 0xC01E8000000040000001,
        0x403DFFFFFFFFFFFFFFFE, 0xC03DFFFFFFFFFFFFFFFE,
        0x403DFFFFFFFFFFFFFFFF, 0xC03DFFFFFFFFFFFFFFFF,
        0x403E8000000000000000, 0xC03E8000000000000000,
        0x403E8000000000000001, 0xC03E8000000000000001,
        0x403F8000000000000000, 0xC03F8000000000000000,
        0x7FFF8000000000000000, 0xFFFF8000000000000000,
        0x7FFFC000000000000000, 0xFFFF8000000000000001,
        0x7FFF7FFFFFFFFFFFFFFF,
    ]
    cws = [0x037F, 0x077F, 0x0B7F, 0x0F7F, 0x007F, 0x037E, 0x035F, 0x075E, 0x0B5E, 0x0000]
    lines = []
    for fop in (0x710, 0x718, 0x310, 0x318, 0x738, 0x758, 0x398, 0x7B8):
        for cw in cws:
            for i, v in enumerate(vals):
                lines.append(vec(fop, v, 0x40008000000000000000, cw, (i + cw) & 7))
    return lines


def gen_fild():
    """FILD m16 / m32 / m64 edge values across mod 00 / 01 / 10."""
    lines = []
    for mod in (0, 1, 2):
        for v in (0, 1, 2, 0x7FFF, 0x8000, 0x8001, 0xFFFF, 0x1234, 0xFEDB):
            lines.append(vec(0x700 | (mod << 6), v, 0, 0x037F, (v + mod) & 7))
        for v in (0, 1, 2, 0x7FFFFFFF, 0x80000000, 0x80000001, 0xFFFFFFFF, 0x12345678, 0x87654321):
            lines.append(vec(0x300 | (mod << 6), v, 0, 0x037F, (v + mod) & 7))
        for v in (0, 1, 2, 0x7FFFFFFFFFFFFFFF, 0x8000000000000000, 0x8000000000000001,
                  0xFFFFFFFFFFFFFFFF, 0x0123456789ABCDEF, 0xFEDCBA9876543210):
            lines.append(vec(0x728 | (mod << 6), v, 0, 0x037F, (v + mod) & 7))
    return lines


def gen_fiarith():
    """DA / DE integer memory arithmetic & compares with independent ST(0) classes."""
    lines = []
    st0_tops = [
        (0x3FFF, 1 << 63), (0xBFFF, 1 << 63), (0x0000, 0), (0x8000, 1 << 63),
        (0x3FFF, 0), (0x7FFF, 1 << 63), (0xFFFF, (1 << 63) | (1 << 62)),
        (0x7FFE, 1 << 63), (0x0001, 1 << 63),
    ]
    i32s = [0, 1, 2, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF]
    i16s = [0, 1, 2, 0x7FFF, 0x8000, 0xFFFF]
    cws = [0x037F, 0x007F, 0x027F, 0x077F, 0x037E, 0x037D, 0x037B, 0x0377, 0x036F, 0x0000]
    for reg in range(8):
        for cw in cws:
            for se, hi in st0_tops:
                for iv in i32s:
                    lines.append(vec(0x200 | (reg << 3), (se << 64) | hi | iv, 0x3FFF8000000000000000, cw, (reg + cw) & 7))
                for iv in i16s:
                    lines.append(vec(0x600 | (reg << 3), (se << 64) | hi | iv, 0x3FFF8000000000000000, cw, (reg + cw) & 7))
    return lines


def gen_bcd():
    """FBLD (DF /4) and FBSTP (DF /6): +-0, all decimal boundaries up to 10^18,
    -2^63 Bochs UB edge, non-BCD nibbles, all RC / PC / unmasked IE / PE, mod 00/01/10."""
    def pack_bcd(n, sgn=0, hi_extra=0):
        enc = (sgn << 79) | ((hi_extra & 0x7F) << 72)
        for k in range(9):
            pair = (n // (10 ** (2 * k))) % 100
            enc |= (((pair // 10) << 4) | (pair % 10)) << (8 * k)
        return enc

    lines = []
    # FBLD edges (including -0, nonzero [78:72], non-BCD nibbles, all 0xF)
    fbld_encs = [
        pack_bcd(0, 0), pack_bcd(0, 1), pack_bcd(0, 0, 0x7F), pack_bcd(0, 1, 0x7F),
        pack_bcd(1, 0), pack_bcd(1, 1), pack_bcd(9, 0), pack_bcd(10, 1),
        pack_bcd(99, 0), pack_bcd(100, 1), pack_bcd(123456789012345678, 0),
        pack_bcd(10**16 - 1, 0), pack_bcd(10**16, 1),
        pack_bcd(10**17 - 1, 0), pack_bcd(10**17, 1),
        pack_bcd(10**18 - 1, 0), pack_bcd(10**18 - 1, 1),
        0x00AA_BBBB_CCCC_DDDD_EEEE, 0x80FF_FFFF_FFFF_FFFF_FFFF,
        0xFFFF_C000_0000_0000_0000,
    ]
    for mod in (0, 1, 2):
        for i, enc in enumerate(fbld_encs):
            lines.append(vec(0x720 | (mod << 6) | (i & 7), enc, 0, 0x037F, (i + mod) & 7))
            lines.append(vec(0x720 | (mod << 6) | (i & 7), enc, 0, 0x0000, (i + mod + 1) & 7))

    # FBSTP edges: exact, fractional, boundaries at 10^18-1 / 10^18-0.5 / 10^18 / 2^60 / -2^63, specials
    fbstp_vals = [
        0x00000000000000000000, 0x80000000000000000000,  # +-0
        0x00000000000000000001, 0x80000000000000000001,  # +-min denormal
        0x00008000000000000000, 0x8000C000000000000000,  # +-pden
        0x3FFD8000000000000000, 0xBFFD8000000000000000,  # +-0.25
        0x3FFE8000000000000000, 0xBFFE8000000000000000,  # +-0.5
        0x3FFE8000000000000001, 0xBFFE8000000000000001,  # +-0.5 + ulp
        0x3FFF8000000000000000, 0xBFFF8000000000000000,  # +-1.0
        0x3FFFC000000000000000, 0xBFFFC000000000000000,  # +-1.5
        0x4000A000000000000000, 0xC000A000000000000000,  # +-2.5
        0x40029000000000000000, 0xC002A000000000000000,  # +9, -10
        # 10^16 - 1, 10^16, 10^17 - 1, 10^17
        0x40348E1BC9BF03FFF800, 0xC0348E1BC9BF04000000,
        0x4037B1A2BC2EC4FFFF00, 0xC037B1A2BC2EC5000000,
        # 10^18 - 1 (exact: 0x0DE0B6B3A763FFFF << 4 = 0xDE0B6B3A763FFFF0, exp = 0x403A)
        0x403ADE0B6B3A763FFFF0, 0xC03ADE0B6B3A763FFFF0,  # +-(10^18 - 1) exact
        0x403ADE0B6B3A763FFFF7, 0xC03ADE0B6B3A763FFFF7,  # +-(10^18 - 1 + 7/16) -> fits RN
        0x403ADE0B6B3A763FFFF8, 0xC03ADE0B6B3A763FFFF8,  # +-(10^18 - 0.5) -> RN/RU/RD -> 10^18 (IE!), RZ/RD/RU -> fits!
        0x403ADE0B6B3A763FFFF9, 0xC03ADE0B6B3A763FFFF9,  # +-(10^18 - 7/16)
        0x403ADE0B6B3A76400000, 0xC03ADE0B6B3A76400000,  # +-10^18 exact -> IE!
        0x403AFFFFFFFFFFFFFFF0, 0xC03AFFFFFFFFFFFFFFF0,  # +-(2^60 - 1) -> IE!
        0x403B8000000000000000, 0xC03B8000000000000000,  # +-2^60 -> IE!
        0x403DFFFFFFFFFFFFFFFE, 0xC03DFFFFFFFFFFFFFFFE,  # +-(2^63 - 1) -> IE!
        0x403E8000000000000000, 0xC03E8000000000000000,  # +-2^63 -> IE! (Bochs UB edge)
        0x403F8000000000000000, 0xC03F8000000000000000,  # +-2^64 -> IE!
        0x7FFF8000000000000000, 0xFFFF8000000000000000,  # +-inf -> IE!
        0x7FFFC000000000000000, 0xFFFF8000000000000001,  # QNaN / SNaN -> IE!
        0x3FFF4000000000000000, 0x7FFF7FFFFFFFFFFFFFFF,  # unsupported -> IE!
    ]
    cws = [0x037F, 0x077F, 0x0B7F, 0x0F7F, 0x007F, 0x027F, 0x037E, 0x035F, 0x075E, 0x0B5E, 0x0000]
    for fop in (0x730, 0x773, 0x7B7):
        for cw in cws:
            for i, v in enumerate(fbstp_vals):
                lines.append(vec(fop, v, 0x40008000000000000000, cw, (i + cw) & 7))
    return lines


def gen_trans_spec():
    """Brutal edge-case suite for all 8 transcendentals (1F0..1FF): unsupported,
    SNaN, QNaN, +-inf, +-0, true denormals, pseudo-denormals, domain boundaries
    (-1.0, +1.0, +-2^63, |a|==|b|), all 4 RC, PC=24/53/64, and unmasked IE/DE/ZE/OE/UE/PE."""
    vals = [
        0x00000000000000000000, 0x80000000000000000000,  # +-0
        0x00000000000000000001, 0x80000000000000000001,  # +-min true denormal
        0x00004000000000000000, 0x80004000000000000000,  # +-true denormal
        0x00008000000000000000, 0x8000C000000000000000,  # +-pseudo-denormal
        0x00018000000000000000, 0x80018000000000000000,  # +-min normal
        0x3FBA8000000000000000, 0xBFBA8000000000000000,  # +-2^-69 (tiny arg)
        0x3FFC8000000000000000, 0xBFFC8000000000000000,  # +-0.125 (FYL2XP1 big thresh)
        0x3FFE8000000000000000, 0xBFFE8000000000000000,  # +-0.5
        0x3FFF8000000000000000, 0xBFFF8000000000000000,  # +-1.0
        0x40008000000000000000, 0xC0008000000000000000,  # +-2.0
        0x403DFFFFFFFFFFFFFFFF, 0xC03DFFFFFFFFFFFFFFFF,  # +-(2^63 - ulp) in-range trig
        0x403E8000000000000000, 0xC03E8000000000000000,  # +-2^63 OOR C2=1 trig
        0x7FFE8000000000000000, 0xFFFE8000000000000000,  # +-2^16383 (overflow)
        0x7FFF8000000000000000, 0xFFFF8000000000000000,  # +-inf
        0x7FFFC000000000000000, 0xFFFF8000000000000001,  # QNaN / SNaN
        0x3FFF4000000000000000, 0x7FFF7FFFFFFFFFFFFFFF,  # unnormal / pseudo-NaN
    ]
    cws = [0x037F, 0x077F, 0x0B7F, 0x0F7F, 0x007F, 0x027F,
           0x037E, 0x037D, 0x037B, 0x0377, 0x036F, 0x035F, 0x0000]
    lines = []
    # Unary transcendentals: F2XM1, FSIN, FCOS, FSINCOS, FPTAN
    for fop in (0x1F0, 0x1FE, 0x1FF, 0x1FB, 0x1F2):
        for cw in cws:
            for i, v in enumerate(vals):
                lines.append(vec(fop, v, 0x3FFF8000000000000000, cw, (i + cw) & 7))
    # Binary transcendentals: FYL2X, FYL2XP1, FPATAN
    bvals = [
        0x00000000000000000000, 0x80000000000000000000,
        0x00004000000000000000, 0x8000C000000000000000,
        0x3FFF8000000000000000, 0xBFFF8000000000000000,
        0x7FFE8000000000000000, 0xFFFE8000000000000000,
        0x7FFF8000000000000000, 0xFFFF8000000000000000,
        0x7FFFC000000000000000, 0xFFFF8000000000000001,
        0x3FFF4000000000000000, 0x7FFF0000000000000000,
    ]
    bcws = [0x037F, 0x077F, 0x0B7F, 0x007F, 0x037E, 0x037D, 0x037B, 0x0000]
    for fop in (0x1F1, 0x1F9, 0x1F3):
        for k, a in enumerate(vals):
            for j, b in enumerate(bvals):
                cw = bcws[(k + j) % len(bcws)]
                lines.append(vec(fop, a, b, cw, (k + j + cw) & 7))
    return lines


SETS["MEMDEN"] = gen_memden
SETS["FST"] = gen_fst
SETS["FIST"] = gen_fist
SETS["FILD"] = gen_fild
SETS["FIARITH"] = gen_fiarith
SETS["BCD"] = gen_bcd
SETS["TRANS"] = gen_trans_spec


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "/work/fpuwork/stim"
    os.makedirs(out, exist_ok=True)
    for name, gen in sorted(SETS.items()):
        lines = gen()
        with open(os.path.join(out, "spec_%s.hex" % name), "w") as f:
            f.write("// FOP OPA OPB CW CK SW_MASK EXP0 EXP1 EXP_RES EXP_SW EXP_TAG ITOP\n")
            f.write("\n".join(lines) + "\n")
        print("spec_%s.hex: %d vectors" % (name, len(lines)))


if __name__ == "__main__":
    main()
