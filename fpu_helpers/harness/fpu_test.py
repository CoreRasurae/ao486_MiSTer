#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fpu_test.py - 80487 FPU validation driver (Berkeley TestFloat 3e + iverilog).

Selects x87 opcodes, generates validation vectors, runs them against the
`fpu80487` module through tb/tb_fpu80487.v and reports pass/fail per opcode.

Vector sources:
  * Berkeley TestFloat 3e (exact IEEE reference) for arithmetic, sqrt,
    remainder, round-to-integer, comparisons and float/int conversions.
  * Exact python computation on the 80-bit encoding for data movement, sign
    changes, constants, classification (FXAM/FTST), FSCALE/FXTRACT/FPREM and
    BCD conversion.

Usage:
  fpu_test.py FADD                     one mnemonic
  fpu_test.py FADD FSUB FMUL           several mnemonics
  fpu_test.py --opcode 1FA             single 11-bit FOP (hex)
  fpu_test.py --group arith            whole group
  fpu_test.py --groups arith,compare   several groups
  fpu_test.py --all                    everything testable
  fpu_test.py --list                   list opcodes
"""

import argparse
import zlib
import glob
import os
import random
import subprocess
import sys
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from x87_opcodes import OPS, EXTRA_16BIT, resolve_fop

HARNESS = os.path.dirname(os.path.abspath(__file__))
VAL_ROOT = os.path.dirname(HARNESS)
REPO_ROOT = os.path.normpath(os.path.join(VAL_ROOT, "..", ".."))
TB = os.path.join(HARNESS, "tb_fpu80487.v")

MASK80 = (1 << 64) - 1
BIAS = 16383

IE, DE, ZE, OE, UE, PE, SF, ES = 0, 1, 2, 3, 4, 5, 6, 7
C0, C1, C2, C3 = 8, 9, 10, 14
TOPB = 11

SW_MASK = 0xFFFF & ~((1 << 15) | (1 << C1) | (1 << SF))   # skip B, C1, SF

RMAP = {"rnear_even": 0, "rmin": 1, "rmax": 2, "rminMag": 3}
PCMAP = {32: 0, 64: 2, 80: 3}
TF2X87 = {0x01: PE, 0x02: UE, 0x04: OE, 0x08: ZE, 0x10: IE}

CK_ST0, CK_ST1, CK_TAG, CK_SW, CK_RES = 1, 2, 4, 8, 16

# Denormal-operand exception (x87 only; TestFloat never raises it).  The v2 FPU
# sets DE for a denormal source operand (exponent field 0 with a non-zero
# significand, pseudo-denormals included) of these opcodes when the operation
# reaches its operand stage and no operand is a NaN: an infinity or zero result
# does NOT suppress it (inf x denormal, zero + denormal raise DE), an invalid
# operation does (IE expected), and so does any NaN operand - the operand-
# exception model of the compiled Bochs x87 softfloat (FPU_LUT_reduction.md
# D23, 51.4).  Compares raise it for a denormal operand, FTST included.
# Extend the set with every opcode that implements it.
DE_OPS = {"FMUL", "FMULS", "FMULP",
          "FADD", "FADDP", "FADDS", "FSUB", "FSUBP", "FSUBS",
          "FSUBR", "FSUBRP", "FSUBRS",
          "FDIV", "FDIVS", "FDIVP", "FDIVR", "FDIVRS", "FDIVRP", "FSQRT",
          "FPREM", "FPREM1", "FRNDINT", "FSCALE", "FXTRACT",
          "FCOM", "FCOMP", "FCOMPP", "FUCOM", "FUCOMP", "FUCOMPP", "FTST"}


def de_flag(name, operands, fl):
    """SW bits of the denormal-operand exception expected for `operands`."""
    if name not in DE_OPS or (fl >> IE) & 1 or (fl >> ZE) & 1:
        return 0
    if any(isinstance(v, int) and is_nan80(v) for v in operands):
        return 0
    for v in operands:
        if isinstance(v, int):
            _, e, sig = unpack(v)
            if e == 0 and sig:
                return 1 << DE
    return 0


def tf_flags(tf):
    out = 0
    for bit, swbit in TF2X87.items():
        if tf & bit:
            out |= 1 << swbit
    return out


# ---------------------------------------------------------------------------
# 80-bit extended helpers
# ---------------------------------------------------------------------------

def unpack(v):
    return (v >> 79) & 1, (v >> 64) & 0x7FFF, v & MASK80


def pack(s, e, sig):
    return ((s & 1) << 79) | ((e & 0x7FFF) << 64) | (sig & MASK80)


def is_nan80(v):
    s, e, sig = unpack(v)
    return e == 0x7FFF and (sig >> 63) == 1 and sig != (1 << 63)


def is_inf80(v):
    s, e, sig = unpack(v)
    return e == 0x7FFF and sig == (1 << 63)


def is_zero80(v):
    s, e, sig = unpack(v)
    return e == 0 and sig == 0


def is_snan80(v):
    return is_nan80(v) and ((v >> 62) & 1) == 0


def value80(v):
    # FIX (80487 bring-up): the significand holds an explicit integer bit at
    # bit 63, so the scale factor is 2**63, not 2**64.  The old 2**64 made
    # every decoded value half of the true one; the FPREM exact generator
    # (value80 -> make80 round trip) then demanded remainders one octave
    # high.  Comparisons (cmp_cc) were unaffected (uniform scaling).
    # FIX 2: field-0 denormals follow the bias-1 rule (value = M * 2**-16445,
    # no implicit integer bit), NOT the uniform-bias formula.
    s, e, sig = unpack(v)
    if e == 0:
        x = Fraction(sig, 1) * Fraction(2) ** -16445
    else:
        x = Fraction(sig, 1 << 63) * Fraction(2) ** (e - BIAS)
    return -x if s else x


def make80(x, s=0):
    """Exact encoding of a Fraction as (positive) extended format, nearest-even."""
    x = abs(Fraction(x))
    if x == 0:
        return pack(s, 0, 0)
    e = x.numerator.bit_length() - x.denominator.bit_length()
    if x >= Fraction(2) ** (e + 1):
        e += 1
    while x < Fraction(2) ** e:
        e -= 1
    eb = e + BIAS
    if eb <= 0:                                   # denormal
        # value = M * 2**-16445 (bias-1, no integer bit): M = x * 2**16445
        sig = round_half_even(x * Fraction(2) ** 16445)
        if sig >> 63:                             # rounded up to 2**63
            return pack(s, 1, 1 << 63)            # -> smallest normal
        return pack(s, 0, sig)
    frac = x / Fraction(2) ** e - 1
    sig = (1 << 63) | round_half_even(frac * (1 << 63))
    if sig >> 64:
        sig, eb = 1 << 63, eb + 1
    return pack(s, eb, sig)


def round_half_even(fr):
    n = fr.numerator // fr.denominator
    rem = fr - n
    if rem > Fraction(1, 2) or (rem == Fraction(1, 2) and (n & 1)):
        n += 1
    return n


def trunc0(fr):
    n = abs(fr).numerator // abs(fr).denominator
    return -n if fr < 0 else n


def f32_pack(fr, rc=0):
    return _fixed_pack(fr, 24, 127, 0x7F800000, 255)


def f64_pack(fr, rc=0):
    return _fixed_pack(fr, 53, 1023, 0x7FF0000000000000, 2047)


def _fixed_pack(fr, prec, bias, inf_pat, emax):
    """Round-to-nearest-even encode; returns (encoding, tf_flag_byte)."""
    if fr == 0:
        return 0, 0
    s = 0
    if fr < 0:
        s, fr = 1, -fr
    e = fr.numerator.bit_length() - fr.denominator.bit_length()
    if fr >= Fraction(2) ** (e + 1):
        e += 1
    while fr < Fraction(2) ** e:
        e -= 1
    flags = 0
    if e > emax - 1:                              # overflow -> inf (RNE)
        return inf_pat | (s << (prec + 3)), 0x04 | 0x01
    eb = e + bias
    raw = fr / Fraction(2) ** (e - (prec - 1))
    r = round_half_even(raw)
    if r != raw:
        flags |= 0x01                             # inexact
    if r >> prec:
        r >>= 1
        eb += 1
        if eb > emax:
            return inf_pat | (s << (prec + 3)), 0x04 | 0x01
    if eb <= 0:
        r = raw                                   # subnormal: no leading 1
        r = round_half_even(r >> (1 - eb)) if (1 - eb) < 64 else 0
        if r:
            flags |= 0x02                         # underflow (tininess)
    enc = r if eb <= 0 else ((eb << (prec - 1)) | (r & ((1 << (prec - 1)) - 1)))
    return (s << (prec + 11)) | enc, flags


# ---------------------------------------------------------------------------
# tiny exact x87 model
# ---------------------------------------------------------------------------

class X87:
    def __init__(self):
        self.regs = [0] * 8
        self.tags = [3] * 8
        self.top = 0
        self.cw = 0x037F
        self.sw = 0

    def st(self, i):
        return self.regs[(self.top + i) & 7]

    def set_st(self, i, v):
        self.regs[(self.top + i) & 7] = v

    @staticmethod
    def cls(v):
        """x87 tag of a value: 00 valid, 01 zero, 10 special, 11 empty (80387 PRM
        2.1.4, Fig. 2-4): zero, NaN / infinity / unsupported and - "A denormal
        in a register is tagged special" (sec. 3.2) - are not "valid".  Until
        2026-12-08 every non-zero, non-NaN/infinity value was classed valid
        here; the operand pool held no denormal, so the FFREE tag vectors
        never saw it."""
        s, e, sig = unpack(v)
        if e == 0:
            return 1 if sig == 0 else 2          # zero / denormal (pseudo-denormal included)
        if e == 0x7FFF or not (sig >> 63) & 1:
            return 2                              # NaN, infinity, unnormal
        return 0

    def push(self, v):
        self.top = (self.top - 1) & 7
        self.set_st(0, v)
        self.tags[self.top] = self.cls(v)

    def pop(self):
        self.tags[self.top] = 3
        self.top = (self.top + 1) & 7

    def flags(self, bits):
        self.sw |= bits
        if bits & 0x3F & ~self.cw & 0x3F:
            self.sw |= 1 << ES

    def sw_full(self, cond=0):
        sw = (self.sw & ~0x6000) | (self.top << TOPB) | cond
        if sw & 0x3F & ~self.cw & 0x3F:
            sw |= 1 << ES
        return sw & 0xFFFF

    def tag_word(self):
        return sum(self.tags[i] << (2 * i) for i in range(8))

    def load_ab(self, a, b):
        self.regs[0], self.regs[1] = a, b
        self.tags[0], self.tags[1] = self.cls(a), self.cls(b)


# ---------------------------------------------------------------------------
# vector records
# ---------------------------------------------------------------------------

class Vec:
    __slots__ = ("fop", "opa", "opb", "cw", "ck", "mask",
                 "e0", "e1", "eres", "esw", "etag", "itop")

    def __init__(self, fop, opa="x", opb="x", cw=0x037F, ck=CK_ST0 | CK_SW,
                 mask=SW_MASK, e0="x", e1="x", eres="x", esw=0, etag="x",
                 itop="x"):
        self.fop, self.opa, self.opb, self.cw = fop, opa, opb, cw
        self.ck, self.mask = ck, mask
        self.e0, self.e1, self.eres, self.esw, self.etag = e0, e1, eres, esw, etag
        self.itop = itop

    def line(self):
        # NOTE: don't-care fields are emitted as a single "x": iverilog's
        # $sscanf fails to convert long 'x' runs. Checks are gated by CK, so
        # the field width does not matter for unparsed don't-cares.
        def f(v, w):
            if v == "x":
                return "x"
            return "%0*X" % (w, v)
        return " ".join([f(self.fop, 3), f(self.opa, 20), f(self.opb, 20),
                         f(self.cw, 4), "%X" % self.ck, f(self.mask, 4),
                         f(self.e0, 20), f(self.e1, 20), f(self.eres, 20),
                         f(self.esw, 4), f(self.etag, 4),
                         "0" if self.itop == "x" else "%X" % self.itop])


def write_vectors(path, vecs):
    with open(path, "w") as f:
        f.write("// FOP OPA OPB CW CK SW_MASK EXP0 EXP1 EXP_RES EXP_SW EXP_TAG ITOP\n")
        for v in vecs:
            f.write(v.line() + "\n")
    return len(vecs)


# ---------------------------------------------------------------------------
# value pools for exact generators
# ---------------------------------------------------------------------------

SPECIALS = [
    0x00000000000000000000,   # +0
    0x80000000000000000000,   # -0
    0x3FFF8000000000000000,   # +1.0
    0xBFFF8000000000000000,   # -1.0
    0x3FFE8000000000000000,   # +0.5
    0x40008000000000000000,   # +2.0
    0x7FFE8000000000000000,   # +max normal
    0xFFFE8000000000000000,   # -max normal
    0x00018000000000000000,   # +smallest normal (exponent field 1; until 2026-12-08
                               # this entry was labelled "smallest denormal" and the pool
                               # held no denormal at all)
    0x00000000000000000001,   # +smallest denormal
    0x00004000000000000000,   # +denormal
    0x80004000000000000000,   # -denormal
    0x7FFF8000000000000000,   # +inf
    0xFFFF8000000000000000,   # -inf
    0xFFFF8000000000000000 ^ 0x4000000000000000,   # QNaN (-)
    0x7FFFC000000000000000,   # QNaN (+)
    0x7FFF8000000000000001,   # sNaN
    0x3FFD9A209A84FBCFF799,   # log10(2)
]


def random_normals(rng, n):
    out = []
    for _ in range(n):
        e = rng.randrange(1, 0x7FFE)
        sig = (1 << 63) | rng.getrandbits(63)
        out.append(pack(rng.getrandbits(1), e, sig))
    return out


def pool(rng, n_extra=40):
    return SPECIALS + random_normals(rng, n_extra)


# ---------------------------------------------------------------------------
# TestFloat generation
# ---------------------------------------------------------------------------

def tf_run(tf_bin, fn, level, rounding, precision, exact=False, seed=1):
    cmd = [tf_bin, "-seed", str(seed), "-level", str(level)]
    if exact:
        cmd.append("-exact")
    cmd.append("-" + rounding)
    if precision:
        cmd.append("-precision%d" % precision)
    cmd.append(fn)
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise RuntimeError("testfloat_gen failed:\n%s\n%s" %
                           (" ".join(cmd), r.stderr.decode()[-2000:]))
    return [l.split() for l in r.stdout.decode().splitlines()
            if l and not l.startswith("==")]


def parse_line(p):
    """Return (a, b, z, zbool, flags) parsing by field widths."""
    a = int(p[0], 16)
    rest = p[1:]
    b = z = None
    zbool = None
    if len(rest) == 3:
        b = int(rest[0], 16)
        if rest[1] in ("0", "1"):
            zbool = rest[1] == "1"
        else:
            z = int(rest[1], 16)
        fl = int(rest[2], 16)
    elif len(rest) == 2:
        z = int(rest[0], 16)
        fl = int(rest[1], 16)
    else:
        raise ValueError("bad gen line: %r" % (p,))
    return a, b, z, zbool, fl


def op_fop(spec, i, kind):
    """FOP of an op at register index i.  A memory form runs once per addressing
    mode (mod = 00 / 01 / 10 for i = 0 / 1 / 2): the FPU sees the modrm byte as
    encoded (ao486: cmd_fop = {ESC, modrm}) and must decode every memory
    addressing mode like the mod = 00 form - the pre-v2 FPU answered mod = 01 /
    10 (a displacement) as a reserved opcode (FPU_LUT_reduction.md 49.8)."""
    if kind == "mem":
        return resolve_fop(spec) | (i << 6)
    return resolve_fop(spec, i)


def cw_for(rounding, precision):
    # 0x037F has PC=11 (64-bit); clear PC before selecting 24/53/64
    return ((0x037F & ~0x0300) | (RMAP[rounding] << 10)
            | (PCMAP[precision] << 8))


def cmp_cc(a, b, quiet):
    if is_nan80(a) or is_nan80(b):
        sNaN = is_snan80(a) or is_snan80(b)
        return ((1 << C3) | (1 << C2) | (1 << C0),
                0 if (quiet and not sNaN) else (1 << IE))
    va, vb = value80(a), value80(b)
    if va == vb:
        return (1 << C3), 0
    if va < vb:
        return (1 << C0), 0
    return 0, 0


def gen_testfloat(name, op, args, workdir, rng_unused=None):
    """Produce vector files for one TestFloat-backed op.

    Returns list of (label, path, count)."""
    tf_bin = args.testfloat_gen
    roundings = args.roundings
    kind, _ = op["fop"]
    idxs = op["_idxs"]
    mem = kind == "mem"
    out = []

    for rounding in roundings:
        cw = cw_for(rounding, args.precision)

        if op["tf"] == "cmp":
            runs = [tf_run(tf_bin, "extF80_eq", args.level, rounding, args.precision, seed=args.seed),
                    tf_run(tf_bin, "extF80_lt", args.level, rounding, args.precision, seed=args.seed),
                    tf_run(tf_bin, "extF80_le", args.level, rounding, args.precision, seed=args.seed)]
            pairs = []
            seen = set()
            for r in runs:
                for p in r:
                    a, b, _, _, _ = parse_line(p)
                    if (a, b) not in seen:
                        seen.add((a, b))
                        pairs.append((a, b))
            vecs = {i: [] for i in idxs}
            for a, b in pairs:
                cc, fl = cmp_cc(a, b, op.get("quiet", False))
                for i in idxs:
                    fop = op_fop(op["fop"], i, kind)
                    m = X87()
                    m.regs[0], m.regs[i] = a, b
                    m.tags[0], m.tags[i] = m.cls(a), m.cls(b)
                    if name in ("FCOMPP", "FUCOMPP"):
                        m.pop()
                        m.pop()
                    elif name in ("FCOMP", "FUCOMP"):
                        m.pop()
                    vecs[i].append(Vec(fop, a, b, cw, CK_SW, SW_MASK,
                                       esw=m.sw_full() | fl | cc | de_flag(name, (a, b), fl),
                                       etag=m.tag_word()))
            for i in idxs:
                path = os.path.join(workdir, "%s_i%d_%s.hex" % (name, i, rounding))
                out.append((op_label(name, kind, i), path,
                            write_vectors(path, vecs[i])))
            continue

        lines = tf_run(tf_bin, op["tf"], args.level, rounding, args.precision,
                       # the x87 raises inexact on the inexact integer
                       # stores (FIST) and round-to-integer, so the golden
                       # must run with -exact like FRNDINT
                       exact=(name in ("FRNDINT", "FIST16", "FISTP16",
                                       "FIST32", "FISTP32", "FISTP64")), seed=args.seed)
        vecs = {i: [] for i in idxs}
        for p in lines:
            a, b, z, zbool, fl = parse_line(p)
            if op.get("tf_swap"):
                # reverse-operand forms (FSUBR/FDIVR/...): swap the stack
                # operands so z = TestFloat's op(a,b) stays valid as
                # ST(i) op ST(0); flags are unchanged (same operation)
                a, b = b, a
            fl87 = tf_flags(fl)
            for i in idxs:
                fop = op_fop(op["fop"], i, kind)
                v = build_tf_vec(name, op, fop, a, b, z, fl87, cw, mem)
                if v is not None:
                    vecs[i].append(v)
        for i in idxs:
            path = os.path.join(workdir, "%s_i%d_%s.hex" % (name, i, rounding))
            out.append((op_label(name, kind, i),
                        path, write_vectors(path, vecs[i])))

    # FLD m32 / m64 at CW.PC = 24 and 53: the operand conversion is exact at
    # every precision control.  The 80387 manual limits PC to the results of
    # ADD / SUB(R) / MUL / DIV(R) / SQRT ("No other operations are affected by
    # PC", 2.1.3) and the compiled golden model converts the operand exactly;
    # the pre-v2 FPU rounded an m64 operand to 24 bits at PC = 24 and raised
    # PE - a double rounding, wrong by one ulp on a 24-bit rounding tie
    # (FPU_LUT_reduction.md 51.5, owner's decision of 2026-12-07).
    if name in ("FLDM32", "FLDM64", "FSTM32", "FSTPM32", "FSTM64", "FSTPM64"):
        for pc in (24, 53):
            cw_pc = (cw_for(roundings[0], args.precision) & ~0x0300) | (PCMAP[32 if pc == 24 else 64] << 8)
            vecs = []
            for p in tf_run(tf_bin, op["tf"], args.level, roundings[0], args.precision, seed=args.seed):
                a, b, z, zbool, fl = parse_line(p)
                v = build_tf_vec(name, op, op_fop(op["fop"], 0, kind), a, b, z, tf_flags(fl), cw_pc, mem)
                if v is not None:
                    vecs.append(v)
            path = os.path.join(workdir, "%s_pc%d_%s.hex" % (name, pc, roundings[0]))
            out.append(("%s CW.PC=%d" % (name, pc), path, write_vectors(path, vecs)))
    return out


def op_label(name, kind, i):
    if kind == "reg":
        return "%s ST(%d)" % (name, i)
    if kind == "mem":
        return "%s mod=%s" % (name, ("00", "01", "10")[i])
    return name


def build_tf_vec(name, op, fop, a, b, z, fl, cw, mem):
    m = X87()
    m.cw = cw
    e0 = e1 = eres = "x"
    ck = CK_SW

    if name in ("FLDM32", "FLDM64", "FILD16", "FILD32", "FILD64"):
        if name == "FILD16":
            a_s = a - (1 << 32) if a >= (1 << 31) else a
            if not (-32768 <= a_s <= 32767):
                return None
            a = a & 0xFFFF
        elif name == "FLDM32" and (a & 0x7F800000) == 0 and (a & 0x007FFFFF) != 0:
            fl |= 1 << DE
        elif name == "FLDM64" and (a & 0x7FF0000000000000) == 0 and (a & 0x000FFFFFFFFFFFFF) != 0:
            fl |= 1 << DE
        m.push(z)                                  # memory load -> push
        e0 = "x" if is_nan80(z) else z
        ck |= CK_ST0
        return Vec(fop, a, "x", cw, ck, SW_MASK, e0=e0,
                   esw=m.sw_full() | fl, etag=m.tag_word())

    if name in ("FSTM32", "FSTPM32", "FSTM64", "FSTPM64"):
        m.load_ab(a, a)
        eres = z
        if name.startswith("FSTP") or name.startswith("FISTP"):
            m.pop()
        ck |= CK_RES
        return Vec(fop, a, "x", cw, ck, SW_MASK, eres=eres,
                   esw=m.sw_full() | fl, etag=m.tag_word())

    if name in ("FIST16", "FISTP16"):
        m.load_ab(a, a)
        zs = z - (1 << 32) if z >= (1 << 31) else z
        if ((fl >> IE) & 1) or zs < -32768 or zs > 32767:
            eres = 0x8000
            fl = 1 << IE
        else:
            eres = z & 0xFFFF
        if name == "FISTP16":
            m.pop()
        ck |= CK_RES
        return Vec(fop, a, "x", cw, ck, SW_MASK, eres=eres,
                   esw=m.sw_full() | fl, etag=m.tag_word())

    if name in ("FIST32", "FISTP32", "FISTP64"):
        m.load_ab(a, a)
        eres = z
        if name.startswith("FSTP") or name.startswith("FISTP"):
            m.pop()
        ck |= CK_RES
        return Vec(fop, a, "x", cw, ck, SW_MASK, eres=eres,
                   esw=m.sw_full() | fl, etag=m.tag_word())

    if name in ("FADD", "FSUB", "FSUBR", "FMUL", "FDIV", "FDIVR",
                "FADDS", "FSUBS", "FSUBRS", "FMULS", "FDIVS", "FDIVRS",
                "FADDP", "FSUBP", "FSUBRP", "FMULP", "FDIVP", "FDIVRP"):
        m.load_ab(a, b)
        if name in ("FADDS", "FSUBS", "FSUBRS", "FMULS", "FDIVS", "FDIVRS"):
            m.set_st(1, z)
            e1 = "x" if is_nan80(z) else z
            ck |= CK_ST1
        else:
            m.set_st(0, z)
            e0 = "x" if is_nan80(z) else z
            ck |= CK_ST0
        if name in ("FADDP", "FSUBP", "FSUBRP", "FMULP", "FDIVP", "FDIVRP"):
            m.pop()
        return Vec(fop, a, b, cw, ck, SW_MASK, e0=e0, e1=e1,
                   esw=m.sw_full() | fl | de_flag(name, (a, b), fl), etag=m.tag_word())

    if name in ("FSQRT", "FRNDINT"):
        m.load_ab(a, a)
        m.set_st(0, z)
        e0 = "x" if is_nan80(z) else z
        ck |= CK_ST0
        return Vec(fop, a, "x", cw, ck, SW_MASK, e0=e0,
                   esw=m.sw_full() | fl | de_flag(name, (a,), fl), etag=m.tag_word())

    if name == "FPREM1":
        # keep only cases the 80487 completes in one instruction:
        # finite normal operands with exponent span < 64 (80387 PRM 4.4.10 /
        # Bochs fprem.cc: expDiff >= 64 is incomplete with C2 = 1), plus specials
        _, ea, siga = unpack(a)
        _, eb, sigb = unpack(b)
        a_spec = is_nan80(a) or is_inf80(a) or is_zero80(a)
        b_spec = is_nan80(b) or is_inf80(b) or is_zero80(b)
        denorm = (ea == 0 and siga) or (eb == 0 and sigb)
        if not (a_spec or b_spec):
            if denorm or (ea - eb) >= 64:
                return None
        m.load_ab(a, b)
        m.set_st(0, z)
        e0 = "x" if is_nan80(z) else z
        ck |= CK_ST0
        cc = 0
        if not (a_spec or b_spec):
            # Exact IEEE quotient mod 8 -> C0=Q2, C3=Q1, C1=Q0 (80387 PRM Table 4-4)
            q_exact = round_half_even(abs(value80(a) / value80(b)))
            q3 = q_exact & 7
            cc = ((1 << C0) if (q3 & 4) else 0) | ((1 << C3) if (q3 & 2) else 0) | ((1 << C1) if (q3 & 1) else 0)
        return Vec(fop, a, b, cw, ck, SW_MASK | (1 << C1), e0=e0,
                   esw=m.sw_full(cond=cc) | fl | de_flag(name, (a, b), fl), etag=m.tag_word())

    raise RuntimeError("unhandled TestFloat op %s" % name)


# ---------------------------------------------------------------------------
# exact generation (python model)
# ---------------------------------------------------------------------------

def gen_exact(name, op, args, workdir):
    idxs = op["_idxs"]
    kind, _ = op["fop"]
    mem = kind == "mem"
    rng = random.Random(args.seed + (zlib.crc32(name.encode()) % 1000))
    vals = pool(rng, args.count // 4)
    out = []

    for i in idxs:
        vecs = []
        fop = op_fop(op["fop"], i, kind)

        def emit(setup, run, ck=CK_ST0 | CK_SW):
            """setup(m, a, b) preloads; run(m, a, b) executes model op."""
            for a, b in cases():
                m = X87()
                setup(m, a, b)
                exp_tag_before = m.tag_word()
                sw0 = m.sw
                run(m, a, b)
                cw = m.cw
                e0 = m.st(0) if ck & CK_ST0 else "x"
                e1 = m.st(1) if ck & CK_ST1 else "x"
                esw = m.sw_full()
                etag = m.tag_word() if ck & CK_TAG else "x"
                vecs.append(Vec(fop, a if a is not None else "x",
                                b if b is not None else "x", cw, ck, SW_MASK,
                                e0=e0, e1=e1, esw=esw, etag=etag))

        def cases():
            """Yield (a, b) operand pairs; None = leave register untouched."""
            st0 = [v for v in vals if v is not None]
            for v in st0:
                yield v, None
            if i >= 1:
                for v in st0[: max(4, len(st0) // 4)]:
                    yield v, v

        vecs += build_exact_case(name, op, fop, i, mem, rng, args)
        path = os.path.join(workdir, "%s_i%d.hex" % (name, i))
        out.append((op_label(name, kind, i), path, write_vectors(path, vecs)))
    return out


def build_exact_case(name, op, fop, i, mem, rng, args):
    """Vector list for one exact op at register index i."""
    vecs = []
    vals = pool(rng, max(8, args.count // 4))
    bcddigits = "0123456789"

    def finish(vec_list):
        return vec_list

    if name in ("FLD",):
        for v in vals:
            m = X87()
            m.load_ab(v, v)
            m.push(m.st(i))                       # FLD ST(i) pushes copy
            vecs.append(Vec(fop, v, v, m.cw, CK_ST0 | CK_SW, SW_MASK,
                            e0=m.st(0), esw=m.sw_full(), etag=m.tag_word()))
    elif name in ("FST", "FSTP"):
        for v in vals:
            m = X87()
            m.load_ab(v, v)
            m.set_st(i, m.st(0))                  # copy ST(0) -> ST(i)
            if name == "FSTP":
                m.pop()
            vecs.append(Vec(fop, v, v, m.cw,
                            (CK_ST1 if name == "FST" else CK_ST0) | CK_SW,
                            SW_MASK,
                            e1=m.st(1) if name == "FST" else "x",
                            e0=m.st(0) if name == "FSTP" else "x",
                            esw=m.sw_full(), etag=m.tag_word()))
    elif name == "FXCH":
        for v in vals:
            m = X87()
            m.load_ab(v, v)
            m.regs[m.top], m.regs[(m.top + i) & 7] = m.st(i), m.st(0)
            vecs.append(Vec(fop, v, v, m.cw, CK_ST0 | CK_ST1 | CK_SW, SW_MASK,
                            e0=m.st(0), e1=m.st(1), esw=m.sw_full(),
                            etag=m.tag_word()))
    elif name == "FFREE":
        for v in vals:
            m = X87()
            m.load_ab(v, v)
            m.tags[(m.top + i) & 7] = 3
            vecs.append(Vec(fop, v, "x", m.cw, CK_TAG | CK_SW, SW_MASK,
                            esw=m.sw_full(), etag=m.tag_word()))
    elif name == "FLDM80":
        for v in vals:
            m = X87()
            m.push(v)
            vecs.append(Vec(fop, v, "x", m.cw, CK_ST0 | CK_SW, SW_MASK,
                            e0=v, esw=m.sw_full(), etag=m.tag_word()))
    elif name == "FSTPM80":
        for v in vals:
            m = X87()
            m.load_ab(v, v)
            stored = m.st(0)
            m.pop()
            vecs.append(Vec(fop, v, "x", m.cw, CK_RES | CK_SW, SW_MASK,
                            eres=stored, esw=m.sw_full(), etag=m.tag_word()))
    elif name in ("FCHS", "FABS"):
        for v in vals:
            if is_nan80(v):
                continue
            m = X87()
            m.load_ab(v, v)
            s0, e0b, sig0 = unpack(v)
            if name == "FCHS":
                enc = pack(s0 ^ 1, e0b, sig0)     # pure sign flip (incl. -0)
            else:
                enc = pack(0, e0b, sig0)
            m.set_st(0, enc)
            vecs.append(Vec(fop, v, "x", m.cw, CK_ST0 | CK_SW, SW_MASK,
                            e0=enc, esw=m.sw_full(), etag=m.tag_word()))
    elif name in ("FLD1", "FLDZ", "FLDPI", "FLDL2T", "FLDL2E", "FLDLG2", "FLDLN2"):
        const = {
            "FLD1": 0x3FFF8000000000000000, "FLDZ": 0x00000000000000000000,
            "FLDPI": 0x4000C90FDAA22168C235, "FLDL2T": 0x4000D49A784BCD1B8AFE,
            "FLDL2E": 0x3FFFB8AA3B295C17F0BC, "FLDLG2": 0x3FFD9A209A84FBCFF799,
            "FLDLN2": 0x3FFEB17217F7D1CF79AC}[name]
        m = X87()
        m.push(const)
        vecs.append(Vec(fop, "x", "x", m.cw, CK_ST0 | CK_SW, SW_MASK,
                        e0=const, esw=m.sw_full(), etag=m.tag_word()))
    elif name in ("FINCSTP", "FDECSTP"):
        for k in range(8):
            m = X87()
            m.top = k
            m.top = (m.top + (1 if name == "FINCSTP" else -1)) & 7
            vecs.append(Vec(fop, "x", "x", m.cw, CK_SW, SW_MASK,
                            esw=m.sw_full(), etag="x", itop=k))
    elif name == "FNOP":
        for k in range(8):
            m = X87()
            m.top = k
            vecs.append(Vec(fop, "x", "x", m.cw, CK_SW, SW_MASK,
                            esw=m.sw_full(), etag="x", itop=k))
    elif name == "FINIT":
        vecs.append(Vec(fop, "x", "x", 0x037F, CK_SW | CK_TAG, SW_MASK,
                        esw=0x0000, etag=0xFFFF))
    elif name == "FSETPM":
        m = X87()
        vecs.append(Vec(fop, "x", "x", m.cw, CK_SW, SW_MASK,
                        esw=m.sw_full(), etag="x"))
    elif name == "FNCLEX":
        m = X87()
        m.sw = 0
        vecs.append(Vec(fop, "x", "x", m.cw, CK_SW, SW_MASK,
                        esw=m.sw_full(), etag="x"))
    elif name in ("FSTCW", "FSTSW", "FSTSWAX"):
        for k in range(8):
            m = X87()
            m.top = k
            if name == "FSTCW":
                ck, res = CK_RES, m.cw
            else:
                ck, res = CK_RES, m.sw_full()
            vecs.append(Vec(fop, "x", "x", m.cw, ck, SW_MASK,
                            eres=res, esw=m.sw_full(), etag="x", itop=k))
    elif name == "FLDCW":
        for cw in (0x037F, 0x0C00, 0x0F00, 0x007F, 0x03FF, 0x0000):
            m = X87()
            m.cw = cw
            vecs.append(Vec(fop, cw, "x", cw, CK_SW, SW_MASK,
                            esw=m.sw_full(), etag="x"))
    elif name == "FTST":
        for v in vals + [None]:
            m = X87()
            if v is None:
                m.tags[m.top] = 3                 # empty
                cc, fl = (1 << C3) | (1 << C2) | (1 << C0), 1 << IE
            else:
                m.load_ab(v, v)
                cc, fl = cmp_cc(v, 0x3FFF8000000000000000, True)[0:2]
                cc, fl = cmp_cc_zero(v)
                fl |= de_flag("FTST", (v, 0), fl)
            m.flags(fl)
            vecs.append(Vec(fop, v if v is not None else "x", "x", m.cw,
                            CK_SW, SW_MASK, esw=m.sw_full(cond=cc),
                            etag="x"))
    elif name == "FXAM":
        # 80387 PRM Table 4-8 (= the 486 book), C3 C2 C0: unsupported 000, NaN 001,
        # normal 010, infinity 011, zero 100, empty 101, denormal 110 (a pseudo-
        # denormal is classed as a denormal: softfloat extF80_class); C1 = sign,
        # 0 for an empty register.  Every operand class is examined explicitly.
        for v in FXAM_CLASSES + [None]:
            m = X87()
            if v is None:
                m.tags[m.top] = 3
                cc = (1 << C3) | (1 << C0)
            else:
                s, e, sig = unpack(v)
                sgn = (1 << C1) if s else 0
                if e != 0 and not (sig >> 63) & 1:
                    cc = sgn                          # unsupported: unnormal, pseudo-NaN, pseudo-infinity, pseudo-zero
                elif e == 0x7FFF:
                    cc = sgn | ((1 << C2) | (1 << C0) if sig == 1 << 63 else (1 << C0))   # infinity / NaN
                elif sig == 0:
                    cc = sgn | (1 << C3)              # zero
                elif e == 0:
                    cc = sgn | (1 << C3) | (1 << C2)  # denormal, pseudo-denormal
                else:
                    cc = sgn | (1 << C2)              # normal
            vecs.append(Vec(fop, v if v is not None else "x", "x", m.cw,
                            CK_SW, SW_MASK, esw=m.sw_full(cond=cc), etag="x"))
    elif name == "FSCALE":
        for v in vals:
            if is_nan80(v) or is_inf80(v) or is_zero80(v):
                continue
            for k in (-8, -1, 0, 1, 8, 100, -100):
                st1 = make80(k, 1 if k < 0 else 0)
                _, e0, _ = unpack(v)
                ne = e0 + k
                if not (1 <= ne <= 0x7FFE):
                    continue
                m = X87()
                m.load_ab(v, st1)
                # FIX: encode the scaled value exactly (a denormal operand
                # must re-encode properly, not keep its unnormalised mant)
                prod = value80(v) * Fraction(2) ** k
                res = make80(prod, 1 if prod < 0 else 0)
                m.set_st(0, res)
                vecs.append(Vec(fop, v, st1, m.cw, CK_ST0 | CK_SW, SW_MASK,
                                e0=res, esw=m.sw_full() | de_flag("FSCALE", (v, st1), 0), etag="x"))
    elif name == "FXTRACT":
        for v in vals:
            if is_nan80(v) or is_inf80(v) or is_zero80(v) or unpack(v)[1] == 0:
                continue
            m = X87()
            m.load_ab(v, v)
            s, e, sig = unpack(v)
            expval = make80(e - BIAS, 1 if e < BIAS else 0)
            signd = pack(s, 0x3FFF, sig)          # 486: significand in [1,2)
            m.top = (m.top - 1) & 7
            m.set_st(1, expval)
            m.set_st(0, signd)
            m.tags[m.top] = m.cls(expval)
            m.tags[(m.top + 1) & 7] = m.cls(signd)
            vecs.append(Vec(fop, v, "x", m.cw, CK_ST0 | CK_ST1 | CK_SW, SW_MASK,
                            e0=signd, e1=expval, esw=m.sw_full(),
                            etag=m.tag_word()))
    elif name == "FPREM":
        # Exercise q = 0..15 as well as the standard pool; C0=Q2, C3=Q1, C1=Q0
        # (80387 PRM Table 4-4; until 2026-12-12 C0/C3 were swapped here and
        # exact zero dropped a's sign).
        fprem_a = list(vals) + [make80(k, k & 1) for k in (3, 5, 6, 7, 9, 10, 11, 13, 14, 15, 17)]
        for a in fprem_a:
            if is_nan80(a) or is_inf80(a) or is_zero80(a) or unpack(a)[1] == 0:
                continue
            b = 0x40008000000000000000            # 2.0
            va, vb = value80(a), value80(b)
            q = trunc0(va / vb)
            r = va - q * vb
            if abs(q) >= (1 << 64):
                continue
            m = X87()
            m.load_ab(a, b)
            res = make80(r, 1 if (r < 0 or (r == 0 and (a >> 79))) else 0)
            m.set_st(0, res)
            q3 = abs(q) & 7
            cc = ((1 << C0) if (q3 & 4) else 0) | ((1 << C3) if (q3 & 2) else 0) | ((1 << C1) if (q3 & 1) else 0)
            vecs.append(Vec(fop, a, b, m.cw, CK_ST0 | CK_SW, SW_MASK | (1 << C1),
                            e0=res, esw=m.sw_full(cond=cc), etag="x"))
    elif name == "FBLD":
        for _ in range(max(8, args.count // 4)):
            digits = "".join(rng.choice("0123456789") for _ in range(18))
            sign = rng.getrandbits(1)
            val = int(digits)
            bcd = (sign << 79) | (int(digits[16:], 16) if False else 0)
            # pack: byte0..8 = digit pairs, byte9 = sign
            n = int(digits)
            enc = sign << 79
            for k in range(9):
                pair = (n // (10 ** (2 * k))) % 100
                enc |= (((pair // 10) << 4) | (pair % 10)) << (8 * k)
            enc |= 0x80 << 72 if sign else 0
            enc &= (1 << 80) - 1
            res = make80(val, sign)
            m = X87()
            m.push(res)
            vecs.append(Vec(fop, enc, "x", m.cw, CK_ST0 | CK_SW, SW_MASK,
                            e0=res, esw=m.sw_full(), etag=m.tag_word()))
    elif name == "FBSTP":
        for _ in range(max(8, args.count // 4)):
            n = rng.randrange(0, 10 ** 18)
            sign = rng.getrandbits(1)
            v = make80(n, sign)
            enc = 0
            for k in range(9):
                pair = (n // (10 ** (2 * k))) % 100
                enc |= (((pair // 10) << 4) | (pair % 10)) << (8 * k)
            enc |= (0x80 << 72) if sign else 0
            m = X87()
            m.load_ab(v, v)
            m.pop()
            vecs.append(Vec(fop, v, "x", m.cw, CK_RES | CK_SW, SW_MASK,
                            eres=enc, esw=m.sw_full(), etag=m.tag_word()))
    else:
        raise RuntimeError("unhandled exact op %s" % name)
    return vecs


# one operand of every class FXAM tells apart (80387 PRM Table 4-8)
FXAM_CLASSES = [
    pack(0, 0x3FFF, 0x4000000000000000), pack(1, 0x3FFF, 0x4000000000000000),   # + / - unnormal
    pack(0, 0x0001, 0x0000000000000001), pack(1, 0x7FFE, 0x7FFFFFFFFFFFFFFF),   # pseudo-zero, unnormal at the top
    pack(0, 0x7FFF, 0x7FFFFFFFFFFFFFFF), pack(1, 0x7FFF, 0x0000000000000001),   # "unnormal NaN" forms (unsupported)
    pack(0, 0x7FFF, 0xC000000000000000), pack(1, 0x7FFF, 0x8000000000000001),   # + / - NaN
    pack(0, 0x3FFF, 0x8000000000000000), pack(1, 0x4000, 0x8000000000000001),   # + / - normal
    pack(0, 0x7FFF, 0x8000000000000000), pack(1, 0x7FFF, 0x8000000000000000),   # + / - infinity
    pack(0, 0, 0), pack(1, 0, 0),                                               # + / - 0
    pack(0, 0, 1), pack(1, 0, 0x8000000000000001),                              # + / - denormal
    pack(0, 0, 0x8000000000000000), pack(1, 0, 0xC000000000000000),            # + / - pseudo-denormal
]


def cmp_cc_zero(v):
    if is_nan80(v):
        return (1 << C3) | (1 << C2) | (1 << C0), 1 << IE
    va = value80(v)
    if va == 0:
        return (1 << C3), 0
    if va < 0:
        return (1 << C0), 0
    return 0, 0


# ---------------------------------------------------------------------------
# transcendental stimuli (values checked by the VPI golden model)
# ---------------------------------------------------------------------------

TRANS_DOMAIN = {
    "F2XM1":   lambda a: (abs(value80(a)) <= 1) or is_nan80(a) or is_inf80(a) or is_zero80(a),
    "FYL2X":   lambda a: not (value80(a) <= 0) or is_nan80(a) or is_zero80(a),
    "FYL2XP1": lambda a: (abs(value80(a)) < Fraction(2921, 10000)) or is_nan80(a) or is_zero80(a),
    "FPTAN":   lambda a: (abs(value80(a)) < Fraction(1 << 62)) or is_nan80(a) or is_zero80(a),
    "FPATAN":  lambda a: True,
    "FSIN":    lambda a: (abs(value80(a)) < Fraction(1 << 62)) or is_nan80(a) or is_zero80(a),
    "FCOS":    lambda a: (abs(value80(a)) < Fraction(1 << 62)) or is_nan80(a) or is_zero80(a),
    "FSINCOS": lambda a: (abs(value80(a)) < Fraction(1 << 62)) or is_nan80(a) or is_zero80(a),
}

# stack effect per trans op: (pops, pushes_two_results)
TRANS_EFFECT = {
    "F2XM1":   (0, 0), "FYL2X": (1, 0), "FYL2XP1": (1, 0), "FPATAN": (1, 0),
    "FSIN": (0, 0), "FCOS": (0, 0),
    "FPTAN": (0, 1), "FSINCOS": (0, 1),
}


def gen_trans(name, op, args, workdir):
    """Stimuli for a transcendental op; values are validated by the VPI
    golden model ($check_x87_op), not by the vector file. The file carries
    the stack-effect TOP bits so the testbench reads the right registers."""
    kind, _ = op["fop"]
    rng = random.Random(args.seed + (zlib.crc32(name.encode()) % 1000))
    vecs = []
    fop = resolve_fop(op["fop"], 1)
    pops, two = TRANS_EFFECT[name]
    dom = TRANS_DOMAIN[name]

    def emit(v, b):
        m = X87()
        m.load_ab(v, b if b is not None else v)
        if pops:
            m.pop()
        if two:                       # FPTAN/FSINCOS push one extra value
            m.top = (m.top - 1) & 7
            m.tags[m.top] = 0
        esw = m.sw_full() & 0x3800    # TOP bits only; golden checks the rest
        vecs.append(Vec(fop, v, b if b is not None else "x",
                        m.cw, CK_ST0 | CK_ST1 | CK_SW, 0x3800,
                        e0="x", e1="x", esw=esw, etag="x"))

    cands = [v for v in pool(rng, args.count // 2) if dom(v)]
    extra = rng.sample(cands, min(args.count, len(cands))) if cands else []
    for v in extra:
        b = None
        if name in ("FYL2X", "FYL2XP1", "FPATAN"):
            b = rng.choice(cands)
        emit(v, b)

    # Explicit denormal edge cases: the explicit-bit field-0 encoding and a
    # pseudo-denormal (no explicit integer bit) exercise the load-normalise
    # and DE/UE/PE rules.  Keep these out of the random pool so they always
    # appear in every run.
    denorm_edges = (0x0000C000000000000000, 0x00004000000000000000,
                    0x8000C000000000000000, 0x80004000000000000000)
    for v in denorm_edges:
        if dom(v):
            emit(v, 0x3FFF8000000000000000
                 if name in ("FYL2X", "FYL2XP1", "FPATAN") else None)

    # Also exercise denormal ST(1) operands for the two-operand ops, with a
    # normal ST(0), so the load-normalise/DE path is covered on both sides.
    if name in ("FYL2X", "FYL2XP1", "FPATAN"):
        for b in denorm_edges:
            emit(0x40008000000000000000, b)

    path = os.path.join(workdir, "%s_i1.golden.hex" % name)
    return [(name, path, write_vectors(path, vecs))]


# ---------------------------------------------------------------------------
# selection
# ---------------------------------------------------------------------------

def all_ops(include16=False):
    ops = dict(OPS)
    if include16:
        ops.update(EXTRA_16BIT)
    return ops


def select_ops(args):
    ops = all_ops(args.include_16bit)
    sel = {}

    def add(name):
        if name not in sel:
            sel[name] = ops[name]

    for m in args.mnemonics:
        key = m.upper()
        if key not in ops:
            die("unknown mnemonic '%s' (see --list)" % m)
        add(key)

    if args.opcode:
        want = set()
        for tok in args.opcode.split(","):
            want.add(int(tok, 16) & 0x7FF)
        matched = set()
        for name, op in ops.items():
            kind, spec = op["fop"]
            if kind == "mem":
                if spec in want:
                    add(name)
                    matched.add(spec)
            else:
                for i in range(8):
                    if (spec + i) in want:
                        add(name)
                        op.setdefault("_force_idx", set()).add(i)
                        matched.add(spec + i)
        miss = want - matched
        if miss:
            die("no instruction matches FOP(s): %s" %
                ", ".join("%03X" % x for x in sorted(miss)))

    for g in args.groups:
        if g not in OPS[next(iter(OPS))]["group"] and g not in (
                "data", "arith", "compare", "math", "trans", "const",
                "control", "bcd", "state"):
            die("unknown group '%s'" % g)
        for name, op in ops.items():
            if op["group"] == g:
                add(name)

    if args.all:
        for name in ops:
            add(name)

    if not sel:
        die("nothing selected (pass mnemonics, --opcode, --group or --all)")

    # register indices
    for name, op in sel.items():
        kind, spec = op["fop"]
        if kind == "reg":
            forced = op.get("_force_idx")
            if forced:
                op["_idxs"] = sorted(forced)
            elif args.index == "all":
                op["_idxs"] = list(range(8))
            else:
                op["_idxs"] = args.index
        elif kind == "mem":
            op["_idxs"] = [0, 1, 2]    # memory forms: once per addressing mode (mod = 00 / 01 / 10)
        else:
            op["_idxs"] = [1]          # unused for fixed forms
    return sel


def die(msg):
    sys.stderr.write("fpu_test: error: %s\n" % msg)
    sys.exit(2)


# ---------------------------------------------------------------------------
# simulation
# ---------------------------------------------------------------------------

def find_dut_sources(path):
    if os.path.isfile(path):
        return [path]
    if os.path.isdir(path):
        # Auto-generate FPU microcode images/entry table if running against rtl/ao486/fpu
        if (os.path.isfile(os.path.join(path, "fpu80487.v")) and
                not (os.path.isfile(os.path.join(path, "fpu_entry.v")) and
                     os.path.isfile(os.path.join(path, "fpu_ucode.hex")) and
                     os.path.isfile(os.path.join(path, "fpu_opfile.hex")))):
            gen = os.path.join(VAL_ROOT, "tools", "fpu_ucode.py")
            if os.path.isfile(gen):
                os.makedirs(os.path.join(VAL_ROOT, "work"), exist_ok=True)
                subprocess.check_call([sys.executable, gen,
                                       os.path.join(VAL_ROOT, "work", "fpu_ucode.lst")])
        srcs = sorted(glob.glob(os.path.join(path, "*.v")) +
                      glob.glob(os.path.join(path, "*.sv")))
        # fpu_entry.v is `include'd inside fpu80487.v, not a standalone unit
        srcs = [s for s in srcs if os.path.basename(s) != "fpu_entry.v"]
        # put fpu_def.v first so macro definitions are visible to all modules
        srcs.sort(key=lambda s: (0 if os.path.basename(s) == "fpu_def.v" else 1, s))
        if not srcs:
            die("no Verilog sources (*.v, *.sv) in %s" % path)
        return srcs
    die("dut path not found: %s" % path)


def compile_sim(args, workdir, srcs):
    vvp = os.path.abspath(os.path.join(workdir, "fpu_val.vvp"))
    cmd = ["iverilog", "-g2012", "-o", vvp]
    dut_dir = os.path.abspath(args.dut if os.path.isdir(args.dut)
                              else os.path.dirname(os.path.abspath(args.dut)))
    cmd += ["-I", dut_dir]
    if args.golden == "vpi":
        cmd.append("-DCHECK_X87")
    cmd += [TB] + [os.path.abspath(s) for s in srcs]
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        sys.stderr.write(r.stderr.decode())
        die("iverilog compilation failed")
    return vvp


def run_sim(vvp, path, args):
    cmd = ["vvp"]
    if args.golden == "vpi":
        vpi = os.path.abspath(os.path.join(args.workdir, "bochs_golden", "check_x87.vpi"))
        if not os.path.exists(vpi):
            vpi = os.path.abspath(os.path.join(VAL_ROOT, "work", "bochs_golden", "check_x87.vpi"))
        if not os.path.exists(vpi):
            die("check_x87.vpi not found - run validation/fpu/harness/bochs_golden/build_gold.sh")
        cmd += ["-m", vpi]
    cmd += [os.path.abspath(vvp), "+VECTORS=%s" % os.path.abspath(path),
            "+TIMEOUT=%d" % args.timeout,
            "+GOLDEN=%d" % (1 if args.golden else 0)]
    dut_dir = os.path.abspath(args.dut if os.path.isdir(args.dut)
                              else os.path.dirname(os.path.abspath(args.dut)))
    r = subprocess.run(cmd, cwd=dut_dir, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = r.stdout.decode()
    err = r.stderr.decode()
    if r.returncode not in (0, 1) or err.strip() or \
            "SUMMARY:" not in out:
        # simulation crashed or failed to run - report as hard error
        print("    simulation error (exit %d):" % r.returncode)
        for line in (err.strip().splitlines() + out.strip().splitlines())[-10:]:
            print("    " + line)
        return None
    fails = 0
    for line in out.splitlines():
        if line.startswith("FAIL "):
            fails += 1
            if args.show_fails:
                print("    " + line)
        elif line.startswith("SUMMARY:"):
            parts = line.split()
            n = f = -1
            for p in parts:
                if p.startswith("vectors="):
                    n = int(p[len("vectors="):])
                elif p.startswith("fail="):
                    f = int(p[len("fail="):])
            fails = f
            if args.verbose:
                print("    %s" % line.split("file=")[1])
    if r.returncode not in (0, 1):
        print("    simulation error (exit %d):" % r.returncode)
        print("\n".join("    " + l for l in out.splitlines()[-20:]))
        return None
    return fails


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="80487 FPU opcode validation (TestFloat + iverilog)")
    ap.add_argument("mnemonics", nargs="*", help="x87 mnemonics (FADD, FSUB...)")
    ap.add_argument("--opcode", help="11-bit FOP(s) in hex, comma separated")
    ap.add_argument("--group", dest="groups", action="append", default=[],
                    help="instruction group (repeatable)")
    ap.add_argument("--groups", action="append",
                    help="comma separated groups (repeatable)")
    ap.add_argument("--all", action="store_true", help="every testable opcode")
    ap.add_argument("--include-16bit", action="store_true",
                    help="add m16 integer variants (FILD16/FIST16/FISTP16)")
    ap.add_argument("--list", action="store_true", help="list opcodes and exit")
    ap.add_argument("--index", default="1",
                    help="register form ST(i): N, N,M,... or 'all' (default 1)")
    ap.add_argument("--roundings", default="rnear_even",
                    help="comma list: rnear_even,rmin,rmax,rminMag,all")
    ap.add_argument("--precision", type=int, default=80, choices=(32, 64, 80))
    ap.add_argument("--level", type=int, default=1, choices=(1, 2))
    ap.add_argument("--count", type=int, default=128,
                    help="vectors per exact op")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--dut", default=os.path.join(REPO_ROOT, "rtl", "ao486", "fpu"))
    ap.add_argument("--sim", default="iverilog", choices=("iverilog", "verilator"))
    ap.add_argument("--workdir", default=os.path.join(VAL_ROOT, "work"))
    ap.add_argument("--testfloat-gen",
                    default=os.environ.get(
                        "TESTFLOAT_GEN",
                        os.path.join(VAL_ROOT, "work", "testfloat", "bin",
                                     "testfloat_gen")))
    ap.add_argument("--timeout", type=int, default=5000,
                    help="cycles to wait for done per command")
    ap.add_argument("--gen-only", action="store_true")
    ap.add_argument("--golden", choices=("vpi",), default=None,
                    help="check values against the Bochs x87 golden model "
                         "(VPI); enables the trans group")
    ap.add_argument("--keep", action="store_true", help="keep vector files")
    ap.add_argument("--show-fails", action="store_true", default=True)
    ap.add_argument("--no-show-fails", dest="show_fails", action="store_false")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)

    if args.groups:
        # --groups a,b,c == repeated --group
        extra = []
        expanded = []
        for g in args.groups:
            expanded += g.split(",")
        args.groups = expanded

    if args.list:
        list_ops()
        return 0

    if args.roundings == "all":
        args.roundings = list(RMAP.keys())
    else:
        rs = args.roundings.split(",")
        for r in rs:
            if r not in RMAP:
                die("unknown rounding '%s'" % r)
        args.roundings = rs

    if isinstance(args.index, str) and args.index != "all":
        try:
            args.index = sorted(set(int(x) for x in args.index.split(",")))
        except ValueError:
            die("--index must be N[,M..] or 'all'")
        for x in args.index:
            if not 0 <= x <= 7:
                die("--index values must be 0..7")

    sel = select_ops(args)

    if not os.path.exists(args.testfloat_gen):
        sys.stderr.write(
            "fpu_test: TestFloat generator not found at %s\n"
            "build it first:  scripts/build_testfloat.sh\n" % args.testfloat_gen)
        return 2

    os.makedirs(args.workdir, exist_ok=True)
    srcs = find_dut_sources(args.dut)
    vvp = compile_sim(args, args.workdir, srcs)

    results = []
    failed = 0
    try:
        for name in sorted(sel):
            op = sel[name]
            label = "%-9s %s" % (name, op["desc"][:58])
            try:
                if op["source"] == "testfloat":
                    files = gen_testfloat(name, op, args, args.workdir)
                elif op["source"] == "exact":
                    files = gen_exact(name, op, args, args.workdir)
                elif op["source"] == "trans":
                    if args.golden == "vpi":
                        files = gen_trans(name, op, args, args.workdir)
                    else:
                        results.append((label, "PENDING",
                                        "needs --golden vpi"))
                        continue
                elif op["source"] == "image":
                    results.append((label, "SKIP", "state-image scenario"))
                    continue
                else:
                    results.append((label, "SKIP", op["source"]))
                    continue
            except RuntimeError as e:
                results.append((label, "GENFAIL", str(e)[:100]))
                failed += 1
                continue

            worst = 0
            nvec = 0
            for sub, path, n in files:
                if n == 0:
                    continue
                nvec += n
                if args.gen_only:
                    continue
                f = run_sim(vvp, path, args)
                if f is None:
                    worst = max(worst, 999999)
                else:
                    worst = max(worst, f)
            if args.gen_only:
                results.append((label, "GEN", "%d vectors in %d file(s)" %
                                (nvec, len(files))))
            else:
                status = "FAIL" if worst else "PASS"
                if worst:
                    failed += 1
                results.append((label, status, "%d vectors, %d failing" %
                                (nvec, worst)))
    finally:
        print("")
        w = max(len(r[0]) for r in results) if results else 1
        for label, status, info in results:
            print("%-*s  %-8s %s" % (w, label, status, info))
        print("")
        if not args.gen_only:
            print("RESULT: %d passed, %d failed, %d other" %
                  (sum(1 for r in results if r[1] == "PASS"),
                   sum(1 for r in results if r[1] == "FAIL"),
                   sum(1 for r in results if r[1] in ("SKIP", "PENDING",
                                                      "GEN", "GENFAIL"))))

    return 1 if failed else 0


def list_ops():
    print("%-9s %-9s %-10s %s" % ("MNEMONIC", "GROUP", "SOURCE", "DESCRIPTION"))
    for name, op in sorted(OPS.items()):
        print("%-9s %-9s %-10s %s" % (name, op["group"], op["source"],
                                      op["desc"]))
    print("\ngroups: data arith compare math trans const control bcd state")
    print("usage examples: fpu_test.py FADD | --opcode 1FA | --group arith | --all")


if __name__ == "__main__":
    sys.exit(main())
