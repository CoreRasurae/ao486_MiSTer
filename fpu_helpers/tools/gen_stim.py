#!/usr/bin/env python3
"""Stimulus generator for the differential/trace testbench (tb_trace.v).

Writes vector files in the fpu_test.py format (expected fields = don't care;
the trace testbench only records the architectural state):

  <out>/stim_<OP>.hex      one file per opcode (register forms i=0..7, random
                           TOP, random CW, mixed operand classes)
  <out>/stim_mem_<grp>.hex memory-form arithmetic (D8/DC/DA/DE /0../7)
  <out>/stim_allopcodes.hex  all 2048 FOPs (reserved/default dispatch paths)
  <out>/trans_<OP>.hex     large in-domain transcendental stimulus with
                           targeted exponent distributions (golden-model safe;
                           carries the post-op TOP so the golden check can
                           read ST(0)/ST(1) relative to TOP)

usage: gen_stim.py <out_dir> [vectors_per_op=3000] [trans_vectors=6000] [seed=12345] [--mem-only]
       --mem-only regenerates only the memory-form files (after a change to
       their generator; the reference traces of those files must then be
       regenerated as well); it leaves stim_allopcodes.hex alone
"""
import os
import random
import sys
from fractions import Fraction

HARNESS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "harness"))
sys.path.insert(0, HARNESS)
import fpu_test as T                      # noqa: E402
from x87_opcodes import OPS, EXTRA_16BIT  # noqa: E402

SPECIALS = [
    0x00000000000000000000, 0x80000000000000000000,      # +-0
    0x3FFF8000000000000000, 0xBFFF8000000000000000,      # +-1
    0x3FFE8000000000000000, 0xBFFE8000000000000000,      # +-0.5
    0x40008000000000000000, 0xC0008000000000000000,      # +-2
    0x7FFE8000000000000000, 0xFFFE8000000000000000,      # +-max
    0x00018000000000000000, 0x80018000000000000000,      # +-min denormal
    0x0000FFFFFFFFFFFFFFFF, 0x8000FFFFFFFFFFFFFFFF,      # pseudo-denormal max
    0x7FFF8000000000000000, 0xFFFF8000000000000000,      # +-inf
    0x7FFFC000000000000000, 0xFFFFC000000000000000,      # QNaN
    0x7FFF8000000000000001, 0xFFFF8000000000000001,      # SNaN
    0x7FFF7FFFFFFFFFFFFFFF, 0xFFFF7FFFFFFFFFFFFFFF,      # SNaN, unnormal form
    0x00018000000000000001,                              # denormal
    0x00004000000000000000, 0x8000C000000000000000,      # pseudo-denormals
    0x3FFD9A209A84FBCFF799, 0x3FFEB17217F7D1CF79AC,
    0x4000C90FDAA22168C235, 0x3FFFB8AA3B295C17F0BC,
]


def r80(rng):
    """Random 80-bit extended encoding, mixed operand classes."""
    s = rng.getrandbits(1)
    k = rng.random()
    if k < 0.50:      # normal, wide exponent spread with hot spots
        e = rng.choice([
            rng.randrange(1, 0x7FFE),
            rng.randrange(0x3F80, 0x4080),
            rng.randrange(0x3FF0, 0x4010),
            rng.randrange(1, 0x200),
            rng.randrange(0x7C00, 0x7FFE),
            rng.randrange(0x3FC0, 0x4000),
        ])
        if rng.random() < 0.25:
            n = rng.choice([4, 8, 16, 24])
            sig = (1 << 63) | (rng.getrandbits(n) << (63 - n))
        else:
            sig = (1 << 63) | rng.getrandbits(63)
        return (s << 79) | (e << 64) | sig
    if k < 0.58:      # field-0 encodings (denormal / pseudo-denormal)
        if rng.random() < 0.5:
            sig = (1 << 63) | rng.getrandbits(rng.choice([1, 8, 32, 63]))
        else:
            sig = rng.getrandbits(63)
        return (s << 79) | sig
    if k < 0.64:      # unnormal: exponent != 0 but integer bit clear
        e = rng.randrange(1, 0x7FFE)
        return (s << 79) | (e << 64) | rng.getrandbits(63)
    if k < 0.80:
        v = rng.choice(SPECIALS)
        return v ^ (s << 79)
    if k < 0.90:      # near 1 / 0.5 / 2 with sparse mantissas
        e = rng.choice([0x3FFE, 0x3FFF, 0x4000, 0x3FFD, 0x4001])
        sig = (1 << 63) | (rng.getrandbits(6) << 57)
        return (s << 79) | (e << 64) | sig
    # power-of-two-ish values and neighbours
    e = rng.randrange(1, 0x7FFE)
    sig = (1 << 63) | rng.choice([0, 1, 2, (1 << 63) - 1, (1 << 63) - 2, 1 << 62])
    return (s << 79) | (e << 64) | sig


def rnd_cw(rng):
    k = rng.random()
    if k < 0.4:
        return 0x037F
    rc = rng.randrange(4)
    pc = rng.choice([0, 2, 3])
    masks = rng.choice([0x3F, 0x3F, 0x3F, rng.getrandbits(6)])
    return masks | (pc << 8) | (rc << 10)


def vec_line(fop, opa, opb, cw, itop, esw="x", mask=0xFFFF):
    v = T.Vec(fop, opa, opb, cw, T.CK_ST0 | T.CK_ST1 | T.CK_SW, mask,
              e0="x", e1="x", eres="x", esw=esw, etag="x",
              itop="x" if itop is None else itop)
    return v.line()


def write(path, lines):
    with open(path, "w") as f:
        f.write("// FOP OPA OPB CW CK SW_MASK EXP0 EXP1 EXP_RES EXP_SW EXP_TAG ITOP\n")
        for l in lines:
            f.write(l + "\n")
    return len(lines)


def gen_op_stim(out, name, op, n, rng):
    kind, val = op["fop"]
    lines = []
    memk = None
    if name == "FLDM32":
        memk = "f32"
    elif name == "FLDM64":
        memk = "f64"
    elif name.startswith("FILD"):
        memk = {"FILD32": "i32", "FILD64": "i64", "FILD16": "i16"}[name]
    elif name == "FBLD":
        memk = "bcd"
    for _ in range(n):
        fop = val + rng.randrange(8) if kind == "reg" else val
        if memk == "f32":
            opa = rng.getrandbits(32)
        elif memk == "f64":
            opa = rng.getrandbits(64)
        elif memk == "i16":
            opa = rng.getrandbits(16)
        elif memk == "i32":
            opa = rng.getrandbits(32)
        elif memk == "i64":
            opa = rng.getrandbits(64)
        elif memk == "bcd":
            opa = rng.getrandbits(80)
        else:
            opa = r80(rng)
        opb = r80(rng)
        cw = rnd_cw(rng)
        itop = rng.randrange(8) if rng.random() < 0.6 else 0
        lines.append(vec_line(fop, opa, opb, cw, itop))
    return write(os.path.join(out, "stim_%s.hex" % name), lines)


def gen_mem_stim(out, rng):
    groups = {
        "d8": (0x000, "f32"), "dc": (0x400, "f64"),
        "da": (0x200, "i32"), "de": (0x600, "i16"),
    }
    for gname, (base, memk) in groups.items():
        lines = []
        for i in range(6000):
            # every reg field (/0 FADD .. /7 FDIVR) and every rm encoding
            fop = base + (rng.randrange(8) << 3) + rng.randrange(8)
            if memk == "f32":
                opa = (rng.getrandbits(32) if rng.random() < 0.8 else
                       ((rng.randrange(0, 256) << 23) | rng.getrandbits(23)))
            elif memk == "f64":
                opa = (rng.getrandbits(64) if rng.random() < 0.8 else
                       ((rng.randrange(0, 2048) << 52) | rng.getrandbits(52)))
            elif memk == "i32":
                opa = rng.getrandbits(32)
            else:
                opa = rng.getrandbits(16)
            lines.append(vec_line(fop, opa, r80(rng), rnd_cw(rng),
                                  rng.randrange(8) if rng.random() < 0.5 else 0))
        write(os.path.join(out, "stim_mem_%s.hex" % gname), lines)


def gen_allopcodes(out, rng):
    """Every opcode the decoder can see (all 2048): default / reserved paths.
    Only a full run writes it - a `--mem-only` run used to rewrite this file
    too, which silently invalidated its reference trace (50.10)."""
    lines = []
    cand = [(esc << 8) | modrm for esc in range(8) for modrm in range(256)]
    rng.shuffle(cand)
    for fop in cand:
        lines.append(vec_line(fop, r80(rng), r80(rng), rnd_cw(rng), rng.randrange(8)))
    write(os.path.join(out, "stim_allopcodes.hex"), lines)


# ---------------------------------------------------------------------------
# transcendental stimulus (in-domain, golden-model safe)
# ---------------------------------------------------------------------------
def pack80(s, e, sig):
    return (s << 79) | (e << 64) | sig


def mant(rng):
    if rng.random() < 0.3:
        n = rng.choice([1, 2, 4, 8, 16])
        return (1 << 63) | (rng.getrandbits(n) << (63 - n))
    return (1 << 63) | rng.getrandbits(63)


def normal_at(rng, e):
    return pack80(rng.getrandbits(1), e, mant(rng))


def trans_value(name, rng):
    """One operand targeted at the branch structure of the op (sign random)."""
    s = rng.getrandbits(1)
    k = rng.random()
    if name == "F2XM1":
        if k < 0.30:
            e = rng.randrange(0x3FC0, 0x4000)
        elif k < 0.55:
            e = rng.randrange(0x3F00, 0x3FC0)
        elif k < 0.65:
            e = rng.randrange(0x3FC5, 0x3FCF)       # tiny-path threshold 0x3FCB
        elif k < 0.85:
            e = rng.randrange(1, 0x3F00)
        else:
            return pack80(s, 0, (1 << 63) | rng.getrandbits(rng.choice([1, 8, 32, 63])))
        if e > 0x3FFF:
            e = 0x3FFF
        return pack80(s, e, mant(rng))
    if name == "FYL2X":
        if k < 0.25:                                # sqrt(2)/2 mantissa threshold
            base = 0xB504F333F9DE6484
            d = rng.choice([-2, -1, 0, 1, 2, rng.getrandbits(20), -rng.getrandbits(20)])
            sig = (base + d) & ((1 << 64) - 1)
            e = rng.randrange(0x3F00, 0x4100)
        elif k < 0.45:
            e = rng.randrange(0x3FF0, 0x4010)
        elif k < 0.70:
            e = rng.randrange(0x3F80, 0x4000)
        elif k < 0.90:
            e = rng.randrange(1, 0x3F00)
        else:
            return pack80(0, 0, (1 << 63) | rng.getrandbits(rng.choice([1, 8, 32])))
        return pack80(0, e, mant(rng))
    if name == "FYL2XP1":
        if k < 0.30:                                # big-argument threshold 0x3FFC
            e = rng.choice([0x3FFC, 0x3FFB, 0x3FFA, 0x3FF9])
        elif k < 0.55:                              # tiny threshold 0x3FC9
            e = rng.choice([0x3FC8, 0x3FC9, 0x3FCA, 0x3FCB, 0x3FC0, 0x3FB0])
        elif k < 0.75:
            e = rng.randrange(0x3FD0, 0x3FFC)
        elif k < 0.90:
            e = rng.randrange(1, 0x3FC8)
        else:
            return pack80(s, 0, (1 << 63) | rng.getrandbits(rng.choice([1, 8, 32])))
        return pack80(s, e, mant(rng))
    # trig family
    if k < 0.30:
        e = rng.choice([0x3FFF, 0x3FFE, 0x3FFD, 0x3FFC, 0x3FBA, 0x3FBB, 0x3FB9,
                        0x3FC0, 0x4000, 0x4001, 0x3FF0, 0x3FE0])
    elif k < 0.55:
        e = rng.randrange(0x4002, 0x403C)
    elif k < 0.70:
        e = rng.randrange(1, 0x3FBA)
    elif k < 0.90:
        e = rng.randrange(0x3FBA, 0x3FFF)
    else:
        e = rng.choice([0x403C, 0x403B, 0x403D, 0x7FFE, 0])
    if e == 0:
        return pack80(s, 0, (1 << 63) | rng.getrandbits(rng.choice([1, 8, 32, 63])))
    return pack80(s, e, mant(rng))


def fpatan_pair(rng):
    k = rng.random()
    if k < 0.55:
        # exact-ish ratios around the atan thresholds 3/4, 1/4, 2^-40
        e = rng.choice([rng.randrange(0x3F80, 0x4080), rng.randrange(1, 0x7FFE),
                        rng.randrange(0x3FF0, 0x4010)])
        a = pack80(0, e, mant(rng)) >> 4 << 4
        r = rng.choice([Fraction(3, 4), Fraction(1, 4), Fraction(1, 2),
                        Fraction(1, 2 ** 40), Fraction(3, 4) - Fraction(1, 2 ** 20),
                        Fraction(3, 4) + Fraction(1, 2 ** 20),
                        Fraction(1, 4) - Fraction(1, 2 ** 20),
                        Fraction(1, 4) + Fraction(1, 2 ** 20),
                        Fraction(999, 1000), Fraction(6, 10), Fraction(3, 10),
                        Fraction(9, 10), Fraction(2, 5), Fraction(1, 2 ** 39),
                        Fraction(1, 2 ** 41), Fraction(5, 8), Fraction(7, 8)])
        b = T.make80(T.value80(a) * r)
        if b and rng.random() < 0.3:
            d = rng.choice([1, 2, 4, 8, 1 << 40, -(1 << 40), -(1 << 20)])
            b = (b + d) & ((1 << 79) - 1)
        if rng.random() < 0.5:
            a, b = b, a
        return a, b
    if k < 0.65:                                    # equal magnitudes
        a = normal_at(rng, rng.randrange(1, 0x7FFE)) & ((1 << 79) - 1)
        return a, a ^ (rng.getrandbits(1) << 79)
    if k < 0.75:
        # neighbours one ulp apart
        a = normal_at(rng, rng.randrange(0x3FF0, 0x4010)) & ((1 << 79) - 1)
        return a, (a + rng.choice([1, 2, -1])) & ((1 << 79) - 1)
    a = normal_at(rng, rng.randrange(1, 0x7FFE))
    b = normal_at(rng, rng.randrange(1, 0x7FFE))
    return a, b


def gen_trans(out, name, op, n, rng):
    fop = op["fop"][1]
    pops, two = T.TRANS_EFFECT[name]
    dom = T.TRANS_DOMAIN[name]
    two_op = name in ("FYL2X", "FYL2XP1", "FPATAN")
    cws = [0x037F, 0x077F, 0x0B7F, 0x0F7F, 0x027F, 0x067F, 0x0A7F, 0x0E7F,
           0x007F, 0x047F, 0x087F, 0x0C7F]
    lines = []

    def emit(v, b):
        itop = rng.randrange(8) if rng.random() < 0.8 else 0
        top = itop
        if pops:
            top = (top + 1) & 7
        if two:
            top = (top - 1) & 7
        cw = cws[rng.randrange(12)]
        lines.append(vec_line(fop, v, b if b is not None else "x", cw, itop,
                              top << 11, 0x3800))

    # specials and edge values (all combinations for the two-operand ops)
    spec = list(SPECIALS)
    base = 0xB504F333F9DE6484                      # sqrt(2)/2 mantissa
    for d in (-2, -1, 0, 1, 2):
        for e in (0x3FFE, 0x3FFF, 0x4000, 0x3FFC):
            for sg in (0, 1):
                spec.append(pack80(sg, e, base + d))
    if two_op:
        for v in spec:
            for b in spec:
                if dom(v):
                    emit(v, b)
    else:
        for v in spec:
            if dom(v):
                emit(v, None)
    tries = 0
    while len(lines) < n and tries < n * 40:
        tries += 1
        if name == "FPATAN":
            a, b = fpatan_pair(rng)
        else:
            a = trans_value(name, rng)
            b = None
            if two_op:
                b = (rng.choice(SPECIALS) ^ (rng.getrandbits(1) << 79)
                     if rng.random() < 0.2 else trans_value(name, rng))
        if not dom(a):
            continue
        emit(a, b)
    return write(os.path.join(out, "trans_%s.hex" % name), lines)


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "/work/fpuwork/stim"
    nops = int(sys.argv[2]) if len(sys.argv) > 2 else 3000
    ntrans = int(sys.argv[3]) if len(sys.argv) > 3 else 6000
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else 12345
    os.makedirs(out, exist_ok=True)
    rng = random.Random(seed)
    if "--mem-only" in sys.argv:
        gen_mem_stim(out, rng)
        print("done ->", out)
        return
    allops = dict(OPS)
    allops.update(EXTRA_16BIT)
    for name, op in sorted(allops.items()):
        if op["source"] in ("exact", "testfloat"):
            gen_op_stim(out, name, op, nops, rng)
    gen_mem_stim(out, rng)
    gen_allopcodes(out, rng)
    for name, op in sorted(allops.items()):
        if op["source"] == "trans":
            n = gen_trans(out, name, op, ntrans, rng)
            print("%-9s %d" % (name, n))
    print("done ->", out)


if __name__ == "__main__":
    main()
