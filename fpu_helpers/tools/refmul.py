#!/usr/bin/env python3
"""refmul.py - Python model of the pre-v2 (reference) FMUL semantics: an
independent oracle for the operand combinations the random stimulus barely
covers with ST(1) as the real argument (NaN x NaN, inf x 0, the exponent-7FFF
forms without the integer bit, memory forms).  Transcribed from
baseline_fixed (fpu_muldiv.v, the MUL specials of fpu80487.v, fpu_round.v)
and validated against the reference traces (0 mismatches on stim_FMUL /
FMULP / FMULS, the /1 vectors of stim_mem_d8 / dc and spec_FMUL).

  tools/refmul.py <trace> <stim.hex> [/d]   check a tb_trace trace of FMUL vectors
  import: ref_mul(a, b, cw) -> (value, flags)   a = ST(0), b = the argument
          cvt_mem(op, is64, cw) -> (ext80, flags)  the arithmetic m32 / m64 operand
          rnd_round(sig, g, r, s, exp, sign, cw)   fpu_round on a frame

Semantics (baseline_fixed_de = the pre-v2 RTL with the owner's DE fix of
2026-12-07, FPU_LUT_reduction.md 49.6):
  NaN       sNaN a -> quiet a + IE ; else sNaN b -> quiet b + IE ; else NaN a ;
            else NaN b
  inf x 0   QNaN indefinite + IE ; inf x other -> inf, sign xor
  otherwise engine: operands without the integer bit are normalised
            (sig <<= lzc, exp = (exp == 0 ? 1 : exp) - lzc);
            frame {prod >> 4 or 5} -> fpu_round
  DE        a source operand with exponent field 0 and a non-zero
            significand (pseudo-denormals included; a denormal m32 / m64
            memory operand) sets DE when the operation reaches its operand
            stage: neither operand NaN or infinite (a NaN or infinity result
            raises no DE), zero x denormal does - the operand-exception model
            of the Bochs x87 softfloat (extF80_mul.cc); unnormals are not
            denormals
"""
import sys

M64 = (1 << 64) - 1
QNAN_INDEF = 0xFFFFC000000000000000


def lzc64(x):
    n = 0
    for b in (32, 16, 8, 4, 2, 1):
        if not (x >> (64 - b)) & ((1 << b) - 1):
            n += b
            x = (x << b) & M64
    return n


def rnd_round(sig, g, r, s, exp, sign, cw):
    """fpu_round: sig 64-bit frame significand, G / R / S below, signed
    working exponent (x87 field scale).  Returns (value80, flags)."""
    pc = (cw >> 8) & 3
    rc = (cw >> 10) & 3
    um = (cw >> 4) & 1
    om = (cw >> 3) & 1
    # acc [69:6] = sig, [5] = G, [4] = R, [3:1] = 0, [0] = S
    acc = (sig << 6) | (g << 5) | (r << 4) | (1 if s else 0)
    lsb = 46 if pc == 0 else (17 if pc == 2 else 6)
    inex = (acc & ((1 << lsb) - 1)) != 0
    tiny = (exp <= 0) and (sig != 0)
    flags = set()

    def rnd_up_w(a):
        g_b = (a >> (lsb - 1)) & 1
        r_b = (a >> (lsb - 2)) & 1
        s_b = (a & ((1 << (lsb - 2)) - 1)) != 0
        any_st = g_b | r_b | bool(s_b)
        half = g_b & (r_b | bool(s_b) | ((a >> lsb) & 1))
        if rc == 0:
            return half
        if rc == 1:
            return sign & any_st
        if rc == 2:
            return (1 - sign) & any_st
        return 0

    sig_mask = (~((1 << (lsb - 6)) - 1)) & M64
    if tiny and um:
        ush = min(1 - exp, 71)
        ush_val = acc >> ush
        ush_jam = (ush != 0) and ((acc & ((1 << ush) - 1)) != 0)
        deep = exp < 0
        allones = (((acc >> 6) & M64) & sig_mask) == sig_mask
        inc = rnd_up_w(acc)                  # decision of the unshifted frame
        a = ush_val | (1 if ush_jam else 0)
        inex = inex or ((ush_val & 0x3F) != 0) or ush_jam
        uf_cry = 0
        if rnd_up_w(a):
            a_inc = a + (1 << lsb)
            uf_cry = (a_inc >> 69) & 1
            a = a_inc
        val = (sign << 79) | (uf_cry << 64) | (((a >> 6) & M64) & sig_mask)
        if inex:
            flags.add("PE")
        if tiny and inex:
            if not ((not deep) and allones and inc):
                flags.add("UE")
            flags.add("PE")
        return val, flags

    a = acc
    e = exp
    if rnd_up_w(a):
        a_inc = a + (1 << lsb)
        cry = (a_inc >> 70) != 0
        a = a_inc & ((1 << 72) - 1)
        if cry:
            e += 1
            a = (a & ~(M64 << 6)) | (0x8000000000000000 << 6)
    if e > 32766:
        flags.update(("OE", "PE"))
        if om:
            if rc == 0 or (rc == 1 and sign) or (rc == 2 and not sign):
                return (sign << 79) | (0x7FFF << 64) | 0x8000000000000000, flags
            return (sign << 79) | (0x7FFE << 64) | (M64 & sig_mask), flags
        e -= 0x6000
    sig_final = ((a >> 6) & M64) & sig_mask
    if ((a >> 6) & M64) == 0 and (a & 0x3F) == 0:
        val = sign << 79
    elif tiny:
        val = (sign << 79) | (((e + 0x6001) & 0x7FFF) << 64) | sig_final
    else:
        val = (sign << 79) | ((e & 0x7FFF) << 64) | sig_final
    if inex:
        flags.add("PE")
    if tiny and inex:
        flags.add("UE")
        flags.add("PE")
    return val, flags


def cvt_mem(op, is64, cw):
    """Reference m32 / m64 -> ext80 operand of an arithmetic memory form: a
    plain number (exponent all ones = 1.f * 2^emax); the m64 operand is
    rounded to 24 bits when CW.PC = 24 (PE when inexact)."""
    flags = set()
    if not is64:
        s = (op >> 31) & 1
        e = (op >> 23) & 0xFF
        f = op & 0x7FFFFF
        if e == 0:
            if f == 0:
                return s << 79, flags
            m = f.bit_length() - 1
            sig = ((f << (23 - m)) & 0x7FFFFF) | 0x800000
            return ((s << 79) | ((16234 + m) << 64) | ((sig << 40) & M64), flags | {"DE"})
        return (s << 79) | (((e + 16256) & 0x7FFF) << 64) | (0x8000000000000000 | (f << 40)), flags
    s = (op >> 63) & 1
    e = (op >> 52) & 0x7FF
    f = op & ((1 << 52) - 1)
    if e == 0:
        if f == 0:
            return s << 79, flags
        m = f.bit_length() - 1
        sig = ((f << (51 - m)) & ((1 << 52) - 1)) | 0x8000000000000
        return ((s << 79) | ((15309 + m) << 64) | ((sig << 11) & M64)), flags | {"DE"}
    v = (s << 79) | (((e + 15360) & 0x7FFF) << 64) | (0x8000000000000000 | (f << 11))
    if ((cw >> 8) & 3) == 0:
        # round the 53-bit significand to 24 bits by CW.RC
        sig = v & M64
        exp = (v >> 64) & 0x7FFF
        g, r = (sig >> 39) & 1, (sig >> 38) & 1
        st = (sig & ((1 << 38) - 1)) != 0
        rc = (cw >> 10) & 3
        any_st = g | r | st
        if rc == 0:
            up = g & (r | st | ((sig >> 40) & 1))
        elif rc == 1:
            up = s & any_st
        elif rc == 2:
            up = (1 - s) & any_st
        else:
            up = 0
        if g | r | st:
            flags.add("PE")
        keep = (sig >> 40) + up
        exp = exp + (1 if keep >> 24 else 0)
        sig = 0x8000000000000000 if (keep >> 24) else ((keep & 0xFFFFFF) << 40)
        v = (s << 79) | (exp << 64) | sig
    return v, flags


def ref_mul(a, b, cw):
    """FMUL a x b (a = ST(0), b = the argument) -> (value, flags)."""
    flags = set()
    sa, ea, siga = a >> 79, (a >> 64) & 0x7FFF, a & M64
    sb, eb, sigb = b >> 79, (b >> 64) & 0x7FFF, b & M64
    a_nan = ea == 0x7FFF and (siga >> 63) and (siga & ((1 << 63) - 1)) != 0
    b_nan = eb == 0x7FFF and (sigb >> 63) and (sigb & ((1 << 63) - 1)) != 0
    a_snan = a_nan and not (siga >> 62) & 1
    b_snan = b_nan and not (sigb >> 62) & 1
    a_inf = ea == 0x7FFF and (siga >> 63) and (siga & ((1 << 63) - 1)) == 0
    b_inf = eb == 0x7FFF and (sigb >> 63) and (sigb & ((1 << 63) - 1)) == 0
    a_zer = ea == 0 and siga == 0
    b_zer = eb == 0 and sigb == 0
    den_a = (ea == 0) and (siga != 0)          # denormal source operands (pseudo-denormals included)
    den_b = (eb == 0) and (sigb != 0)
    if a_nan or b_nan:
        if a_snan:
            return (a | (1 << 62)), {"IE"}
        if b_snan:
            return (b | (1 << 62)), {"IE"}
        return (a if a_nan else b), set()          # a NaN operand: no DE
    if (a_inf and b_zer) or (a_zer and b_inf):
        return QNAN_INDEF, {"IE"}
    if a_inf or b_inf:
        return ((sa ^ sb) << 79) | (0x7FFF << 64) | 0x8000000000000000, set()   # an infinite operand: no DE
    if den_a or den_b:
        flags.add("DE")
    # engine
    la = 0 if (siga >> 63) else lzc64(siga)
    lb = 0 if (sigb >> 63) else lzc64(sigb)
    sig_an = (siga << la) & M64
    sig_bn = (sigb << lb) & M64
    exp_an = (1 if ea == 0 else ea) - la
    exp_bn = (1 if eb == 0 else eb) - lb
    prod = sig_an * sig_bn
    if prod >> 127:
        sig, g, r, s = prod >> 64, (prod >> 63) & 1, (prod >> 62) & 1, (prod & ((1 << 62) - 1)) != 0
        exp = exp_an + exp_bn - 16382
    else:
        sig, g, r, s = prod >> 63, (prod >> 62) & 1, (prod >> 61) & 1, (prod & ((1 << 61) - 1)) != 0
        exp = exp_an + exp_bn - 16383
    val, fl = rnd_round(sig, g, r, s, exp, sa ^ sb, cw)
    return val, flags | fl


def cvt_mem_v3(op, is64):
    """Oracle v3 / 486-book m32 / m64 -> ext80 operand conversion (D24/D25):
    exact at every CW.PC; NaN / infinity converted like FLD (raw NaN bit
    preserved so signalling NaN raises IE in the operation); returns (ext80,
    flags) where flags has DE for a raw denormal encoding."""
    if not is64:
        s = (op >> 31) & 1
        e = (op >> 23) & 0xFF
        f = op & 0x7FFFFF
        if e == 0:
            if f == 0:
                return s << 79, set()
            m = f.bit_length() - 1
            sig = ((f << (23 - m)) & 0x7FFFFF) | 0x800000
            return (s << 79) | ((16234 + m) << 64) | ((sig << 40) & M64), {"DE"}
        if e == 0xFF:
            if f == 0:
                return (s << 79) | (0x7FFF << 64) | 0x8000000000000000, set()
            return (s << 79) | (0x7FFF << 64) | 0x8000000000000000 | (f << 40), set()
        return (s << 79) | (((e + 16256) & 0x7FFF) << 64) | (0x8000000000000000 | (f << 40)), set()
    s = (op >> 63) & 1
    e = (op >> 52) & 0x7FF
    f = op & ((1 << 52) - 1)
    if e == 0:
        if f == 0:
            return s << 79, set()
        m = f.bit_length() - 1
        sig = (f << (52 - m)) & ((1 << 53) - 1)
        return (s << 79) | ((15309 + m) << 64) | ((sig << 11) & M64), {"DE"}
    if e == 0x7FF:
        if f == 0:
            return (s << 79) | (0x7FFF << 64) | 0x8000000000000000, set()
        return (s << 79) | (0x7FFF << 64) | 0x8000000000000000 | (f << 11), set()
    return (s << 79) | (((e + 15360) & 0x7FFF) << 64) | (0x8000000000000000 | (f << 11)), set()


def _is_unsup(v):
    e = (v >> 64) & 0x7FFF
    sig = v & M64
    return (e != 0) and not (sig >> 63)


def ref_div(a, b, cw):
    """FDIV a / b (oracle v3 / 486-book operand rules) -> (value, flags)."""
    if _is_unsup(a) or _is_unsup(b):
        return QNAN_INDEF, {"IE"}
    sa, ea, siga = a >> 79, (a >> 64) & 0x7FFF, a & M64
    sb, eb, sigb = b >> 79, (b >> 64) & 0x7FFF, b & M64
    a_nan = ea == 0x7FFF and (siga >> 63) and (siga & ((1 << 63) - 1)) != 0
    b_nan = eb == 0x7FFF and (sigb >> 63) and (sigb & ((1 << 63) - 1)) != 0
    a_snan = a_nan and not (siga >> 62) & 1
    b_snan = b_nan and not (sigb >> 62) & 1
    a_inf = ea == 0x7FFF and (siga >> 63) and (siga & ((1 << 63) - 1)) == 0
    b_inf = eb == 0x7FFF and (sigb >> 63) and (sigb & ((1 << 63) - 1)) == 0
    a_zer = ea == 0 and siga == 0
    b_zer = eb == 0 and sigb == 0
    den_a = (ea == 0) and (siga != 0)
    den_b = (eb == 0) and (sigb != 0)
    if a_nan or b_nan:
        if a_snan:
            return (a | (1 << 62)), {"IE"}
        if b_snan:
            return (b | (1 << 62)), {"IE"}
        return (a if a_nan else b), set()
    if a_inf and b_inf:
        return QNAN_INDEF, {"IE"}
    if a_inf:
        return ((sa ^ sb) << 79) | (0x7FFF << 64) | 0x8000000000000000, ({"DE"} if den_b else set())
    if b_zer:
        if a_zer:
            return QNAN_INDEF, {"IE"}
        return ((sa ^ sb) << 79) | (0x7FFF << 64) | 0x8000000000000000, {"ZE"}
    if b_inf or a_zer:
        return ((sa ^ sb) << 79), ({"DE"} if (den_a or den_b) else set())
    flags = {"DE"} if (den_a or den_b) else set()
    la = 0 if (siga >> 63) else lzc64(siga)
    lb = 0 if (sigb >> 63) else lzc64(sigb)
    sig_an = (siga << la) & M64
    sig_bn = (sigb << lb) & M64
    exp_an = (1 if ea == 0 else ea) - la
    exp_bn = (1 if eb == 0 else eb) - lb
    q, rem = divmod(sig_an << 66, sig_bn)
    if q >> 66:
        sig, g, r, s = (q >> 3) & M64, (q >> 2) & 1, (q >> 1) & 1, (q & 1) | (1 if rem else 0)
        exp = exp_an - exp_bn + 16383
    else:
        sig, g, r, s = (q >> 2) & M64, (q >> 1) & 1, q & 1, 1 if rem else 0
        exp = exp_an - exp_bn + 16382
    val, fl = rnd_round(sig, g, r, s, exp, sa ^ sb, cw)
    return val, flags | fl


def ref_sqrt(a, cw):
    """FSQRT sqrt(a) (oracle v3 / 486-book operand rules) -> (value, flags)."""
    import math
    if _is_unsup(a):
        return QNAN_INDEF, {"IE"}
    sa, ea, siga = a >> 79, (a >> 64) & 0x7FFF, a & M64
    a_nan = ea == 0x7FFF and (siga >> 63) and (siga & ((1 << 63) - 1)) != 0
    a_snan = a_nan and not (siga >> 62) & 1
    a_inf = ea == 0x7FFF and (siga >> 63) and (siga & ((1 << 63) - 1)) == 0
    a_zer = ea == 0 and siga == 0
    den_a = (ea == 0) and (siga != 0)
    if a_nan:
        return (a | (1 << 62), {"IE"}) if a_snan else (a, set())
    if a_inf:
        return (QNAN_INDEF, {"IE"}) if sa else (a, set())
    if a_zer:
        return a, set()
    if sa:
        return QNAN_INDEF, {"IE"}
    flags = {"DE"} if den_a else set()
    la = 0 if (siga >> 63) else lzc64(siga)
    sig_an = (siga << la) & M64
    exp_an = (1 if ea == 0 else ea) - la
    D = sig_an << (69 if (exp_an & 1) else 70)
    root = math.isqrt(D)
    rem = D - root * root
    sig, g, r, s = (root >> 3) & M64, (root >> 2) & 1, (root >> 1) & 1, (root & 1) | (1 if rem else 0)
    exp = (exp_an + 16383) >> 1
    val, fl = rnd_round(sig, g, r, s, exp, 0, cw)
    return val, flags | fl


def check_div_sqrt(tf, sf, mode):
    """Check FDIV / FDIVR (mode='div') or FSQRT (mode='sqrt') trace against model."""
    vec = [l.split() for l in open(sf) if l[:2] != "//"]
    tr = {}
    for l in open(tf):
        if l.startswith("TRACE "):
            q = l.split()
            tr[int(q[1])] = q[2:]
    bad = n = 0
    for k, s in enumerate(vec):
        fop = int(s[0], 16)
        t = tr.get(k + 2)
        if t is None:
            continue
        a, b = int(s[1], 16), int(s[2], 16)
        cw = int(s[3], 16)
        itop = int(s[11]) & 7
        regs = [int(x, 16) for x in t[1:9]]
        sw = int(t[10], 16)
        top = (sw >> 11) & 7
        flags = {nm for bit, nm in ((0, "IE"), (1, "DE"), (2, "ZE"), (3, "OE"), (4, "UE"), (5, "PE")) if sw >> bit & 1}
        if mode == "sqrt":
            if fop != 0x1FA:
                continue
            n += 1
            val, fl = ref_sqrt(a, cw)
            got = regs[itop]
            exp_top = itop
        else:
            esc, reg = fop >> 8, (fop >> 3) & 7
            regform = (fop & 0xC0) == 0xC0
            if reg not in (6, 7):
                continue
            if regform and esc not in (0, 4, 6):
                continue
            if not regform and esc not in (0, 4):
                continue
            i = fop & 7
            if regform:
                if i in (0, 1):
                    arg = b if i == 1 else a
                elif esc == 0:
                    arg = regs[(itop + i) & 7]
                else:
                    continue
                pop = esc == 6
                dst = "sti" if esc in (4, 6) else "st0"
                flc = set()
            else:
                arg, flc = cvt_mem_v3(a, esc == 4)
                pop = False
                dst = "st0"
            n += 1
            opa, opb = (arg, a) if reg == 7 else (a, arg)
            val, fl = ref_div(opa, opb, cw)
            if flc:
                # raw memory denormal: raises DE unless IE, ZE, or a NaN operand
                if "IE" not in fl and "ZE" not in fl and not _is_unsup(a):
                    _, ea_, sa_ = a >> 79, (a >> 64) & 0x7FFF, a & M64
                    if not (ea_ == 0x7FFF and (sa_ >> 63) and (sa_ & ((1 << 63) - 1)) != 0):
                        fl = fl | flc
            got = regs[(itop + i) & 7] if dst == "sti" else regs[itop]
            exp_top = (itop + 1) & 7 if pop else itop
        res = int(t[9], 16)
        errs = []
        if got != val:
            errs.append("dst %020x exp %020x" % (got, val))
        if res != val:
            errs.append("res %020x exp %020x" % (res, val))
        if flags != fl:
            errs.append("flags %s exp %s" % (sorted(flags), sorted(fl)))
        if top != exp_top:
            errs.append("top %d exp %d" % (top, exp_top))
        if errs:
            bad += 1
            if bad <= 8:
                print("ln %d fop=%03x cw=%04x itop=%d a=%020x b=%020x : %s" % (k + 2, fop, cw, itop, a, b, "; ".join(errs)))
    print("model (%s) vs trace: %d vectors, %d mismatches" % (mode, n, bad))
    sys.exit(1 if bad else 0)


def main():
    tf, sf = sys.argv[1], sys.argv[2]
    if len(sys.argv) > 3 and sys.argv[3] in ("div", "sqrt"):
        check_div_sqrt(tf, sf, sys.argv[3])
        return
    dig = int(sys.argv[3][1:]) if len(sys.argv) > 3 else None
    vec = [l.split() for l in open(sf) if l[:2] != "//"]
    tr = {}
    for l in open(tf):
        if l.startswith("TRACE "):
            q = l.split()
            tr[int(q[1])] = q[2:]
    bad = n = 0
    for k, s in enumerate(vec):
        fop = int(s[0], 16)
        if (fop >> 8) not in (0, 4, 6) or (fop >> 3) & 7 != 1:
            continue
        regform = (fop & 0xC0) == 0xC0
        if not regform and dig is not None and (fop >> 3) & 7 != dig:
            continue
        t = tr.get(k + 2)
        if t is None:
            continue
        n += 1
        a, b = int(s[1], 16), int(s[2], 16)
        cw = int(s[3], 16)
        itop = int(s[11]) & 7
        regs = [int(x, 16) for x in t[1:9]]
        sw = int(t[10], 16)
        top = (sw >> 11) & 7
        flags = {nm for bit, nm in ((0, "IE"), (1, "DE"), (2, "ZE"), (3, "OE"), (4, "UE"), (5, "PE")) if sw >> bit & 1}
        i = fop & 7
        if regform:
            if i in (0, 1):
                opb = b if i == 1 else a      # ST(0) x ST(0)
            elif (fop >> 8) == 0:
                opb = regs[(itop + i) & 7]    # D8 forms write ST(0) only
            else:
                continue                      # ST(i) was overwritten: operand unknown
            pop = (fop >> 8) == 6
            dst = "sti" if (fop >> 8) in (4, 6) else "st0"
            opa, flc = a, set()
        else:
            opb, flc = cvt_mem(a, (fop >> 8) == 4, cw)
            pop = False
            dst = "st0"
            opa = a                              # the bench puts the raw bits into ST(0)
        val, fl = ref_mul(opa, opb, cw)
        fl = fl | flc
        if "IE" in fl:
            fl.discard("DE")                     # an invalid operation takes precedence
        exp_top = (itop + 1) & 7 if pop else itop
        got = regs[(itop + i) & 7] if dst == "sti" else regs[itop]
        res = int(t[9], 16)
        errs = []
        if got != val:
            errs.append("dst %020x exp %020x" % (got, val))
        if res != val:
            errs.append("res %020x exp %020x" % (res, val))
        if flags != fl:
            errs.append("flags %s exp %s" % (sorted(flags), sorted(fl)))
        if top != exp_top:
            errs.append("top %d exp %d" % (top, exp_top))
        if errs:
            bad += 1
            if bad <= 8:
                print("ln %d fop=%03x cw=%04x itop=%d a=%020x b=%020x : %s" % (k + 2, fop, cw, itop, a, b, "; ".join(errs)))
    print("model vs trace: %d vectors, %d mismatches" % (n, bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
