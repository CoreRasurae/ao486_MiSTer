#!/usr/bin/env python3
"""exact_check.py - EXACT reference and error statistics for F2XM1 / FYL2X / FYL2XP1 / FPATAN
(the four transcendentals corrected in D48, rtl/ao486/fpu/FPU_LUT_reduction.md 57).

The values under test come from the compiled golden model (exact_driver.cc); the exact
value of every input is computed here with P-bit fixed point integer arithmetic (series in
exact integers, no floating point library involved: 384 bits, errors of the reference
itself below 2^-370) and compared with the 80-bit result:

  err_ulp   |result - exact| / ulp64(exact)          ulp64(v) = 2^(floor(log2|v|) - 63)
  not CR    result != the correctly rounded value of exact under the test's rounding mode
  not 487   (F2XM1 / FYL2X / FYL2XP1 only) result != the 80487's delivery of the exact
            value: the 68-bit internal significand (64 bits + 4) rounded to nearest, then
            truncated to 64 bits, whatever CW.RC says - the rule MCPDIAG proves (its F2XM1
            chain from log10(2) -> 3FFC 83A4D99B068361BC, its FYL2XP1 fingerprint
            3FFE E0D37FC33549B37B).  The golden model applies it in
            harness/bochs_golden/overlay (f128_to_extF80_logexp); "not CR" is therefore
            expected to be large for these three - the 80487 does not round them to nearest.

Usage: exact_check.py <op> <rc> <file> [--top N] [--cat] [--quiet] [--procs N]
  op: f2xm1 | fyl2x | fyl2xp1 | fpatan      rc: 0 nearest-even, 1 down, 2 up, 3 toward zero
  file: lines "b a r" (exact_driver.cc output: b = y resp. x, a = x resp. y, r = result)
  --cat: a breakdown by the path of the reference (tiny / polynomial / reduced / quadrant)
Denormal and zero results are counted separately (their quantum is not ulp64).

Reference formulas (t rational, all series in fixed point):
  F2XM1    2^x - 1 = t (1 + q), t = x ln2, q = e^t - 1 - t over t (Taylor; 2^-141 relative
           resolution at the tiny-path threshold |x| = 2^-140, exactly x ln2 below)
  FYL2X    y (log2(m) + k), log2(m) = 2 atanh((m-1)/(m+1)) / ln2
  FYL2XP1  y log2(1 + x): atanh(x/(2+x)) / ln2 in the relative form log(1+x)/x when |x| < 1/8,
           1 + x exactly and the FYL2X formula when |x| >= 1/8
  FPATAN   atan2(y, x) with reductions (z - 1)/(z + 1), (z - tan(pi/16))/(1 + z tan(pi/16))
           and pi/2 - atan, pi - atan of the octants; tan(pi/16) and pi from integer square
           roots and the Machin-like series
"""
import sys
from fractions import Fraction
from math import isqrt
from multiprocessing import Pool

P = 384
ONE = 1 << P
EXCESS = 16383


# ---------------------------------------------------------------- fixed point helpers / constants
def rdiv(a, b):                  # round to nearest (a * 2^P) / b; signed a, b > 0
    if a < 0:
        return -((-2 * a * ONE + b) // (2 * b))
    return (2 * a * ONE + b) // (2 * b)


def tdiv(a, b):                  # a // b truncated towards zero
    return -((-a) // b) if a < 0 else a // b


def series_atan(z):              # atan(z), |z| <= 0.42, fixed point
    z2 = (z * z) >> P
    a = abs(z)
    term, s, n = a, a, 1
    while term:
        term = (term * z2) >> P
        s -= tdiv(term, 2 * n + 1) if n & 1 else -(tdiv(term, 2 * n + 1))
        n += 1
    return -s if z < 0 else s


def series_atanh(z):             # atanh(z), |z| < 0.34, fixed point
    z2 = (z * z) >> P
    a = abs(z)
    term, s, n = a, a, 1
    while term:
        term = (term * z2) >> P
        s += tdiv(term, 2 * n + 1)
        n += 1
    return -s if z < 0 else s


PI = 16 * series_atan(ONE // 5) - 4 * series_atan(ONE // 239)
LN2 = 2 * series_atanh(ONE // 3)
LN2INV = ONE << P  # placeholder, replaced below
LN2INV = (ONE * ONE) // LN2
_SQRT2 = isqrt(2 * ONE * ONE)
_SIN8 = isqrt((2 * ONE - _SQRT2) * ONE) >> 1                  # sin(pi/8) = sqrt(2 - sqrt 2) / 2
_COS8 = isqrt((2 * ONE + _SQRT2) * ONE) >> 1                  # cos(pi/8)
TAN_PI_16 = rdiv(_SIN8, ONE + _COS8)           # 0.198912...
TAN_PI_8 = rdiv(ONE, ONE + _SQRT2)             # tan(pi/8) = sqrt 2 - 1
PI2, PI4, PI16 = PI >> 1, PI >> 2, PI >> 4


def atan_unit(z):               # atan(z), z fixed point in [0, 1] with z >= 2^-250
    add = 0
    if z > TAN_PI_8:
        z = rdiv(z - ONE, z + ONE)
        add = PI4
    if z > TAN_PI_16:
        z = rdiv(z - TAN_PI_16, ONE + ((z * TAN_PI_16) >> P))
        add += PI16
    return add + series_atan(z)


def expm1_rel(t):               # q with e^t - 1 = t (1 + q); t fixed point, |t| <= 0.7, t != 0
    term, s, n = t, t, 2
    while term:
        term = tdiv((term * t) >> P, n)
        s += term
        n += 1
    return tdiv((s - t) << P, t)                # e^t - 1 - t > 0 always


def log2_mant(mfx, k):          # log2(mfx * 2^-P * 2^k), mfx in [2^P, 2^(P+1)) -> fixed point
    u = rdiv(mfx - ONE, mfx + ONE)
    return rdiv(series_atanh(u) << 1, LN2) + (k << P)


# ---------------------------------------------------------------- 80-bit decode / round
def dec80(h):
    v = int(h, 16)
    return v >> 79, (v >> 64) & 0x7FFF, v & ((1 << 64) - 1)


def norm80(t):                  # (sign, sig, k) with value = (-1)^sign sig 2^k, sig in [2^63, 2^64)
    s, e, sig = t
    if e == 0:
        if sig == 0:
            return s, 0, -16445
        while sig < (1 << 63):
            sig <<= 1
            e -= 1
        return s, sig, -16445 + e
    return s, sig, e - EXCESS - 63


def round80(s, M, k, rc):       # correctly rounded 80-bit tuple of (-1)^s M 2^k (M > 0), rc 0..3
    bl = M.bit_length()
    e = bl - 1 + k
    nb = 64 if e >= -16382 else 64 + (e + 16382)             # significand bits of the binade
    if nb <= 0:                                             # |v| < 2^-16445: below the smallest denormal / 2
        if (rc == 2 and not s) or (rc == 1 and s):
            return (s, 0, 1)
        return (s, 0, 0)
    shift = bl - nb
    if shift <= 0:
        mant = M << (-shift)
    else:
        mant = M >> shift
        rem = M - (mant << shift)
        if rem:
            if rc == 0:
                if 2 * rem > (1 << shift) or (2 * rem == (1 << shift) and (mant & 1)):
                    mant += 1
            elif rc == 1:
                if s:
                    mant += 1
            elif rc == 2:
                if not s:
                    mant += 1
    if mant >> nb:                                          # carry out of the binade
        if nb == 64:
            mant >>= 1
            e += 1
        else:
            nb += 1
            if nb == 64:
                e = -16382                                  # denormal -> smallest normal
    return (s, e + EXCESS, mant << (64 - nb)) if e >= -16382 else (s, 0, mant)

LOGEXP = ("f2xm1", "fyl2x", "fyl2xp1")


def deliver487(s, M, k):
    """The 80487's delivery of a normal result (-1)^s M 2^k: round-to-nearest at 68
    significant bits, then truncate to 64.  The 64 delivered bits gain one ulp only
    when that rounding carries out of the four internal bits: the five bits under the
    64-bit significand are all one (the LSB of the 68-bit value is one then, so the
    round bit and the sticky cannot change the decision).  None for a denormal."""
    bl = M.bit_length()
    e = bl - 1 + k
    if e < -16382:
        return None
    shift = bl - 64
    if shift <= 0:
        return (s, e + EXCESS, M << (-shift))
    mant = M >> shift
    rem = M - (mant << shift)
    g5 = rem >> (shift - 5) if shift >= 5 else rem << (5 - shift)
    if g5 == 0x1F:
        mant += 1
        if mant >> 64:
            mant >>= 1
            e += 1
    return (s, e + EXCESS, mant)


# ---------------------------------------------------------------- exact values: (sign, M, k)
def ref_f2xm1(x):               # 2^x - 1
    s, sig, k = norm80(x)
    if sig == 0:
        return (s, 0, 0)
    mk = k + 63                                   # x = (sig 2^-63) 2^mk, m in [1, 2)
    ln2m = (LN2 * sig) >> 63                      # ln2 * m * 2^P
    q = expm1_rel(-(ln2m >> (-mk)) if s else (ln2m >> (-mk))) if mk >= -140 else 0
    return (s ^ (ONE + q < 0), ln2m * abs(ONE + q), mk - 2 * P)   # (x ln2) (1 + q) = e^(x ln2) - 1


def mul_L(L, y):                # y * L * 2^-P
    s, sig, k = norm80(y)
    if L == 0 or sig == 0:
        return (s, 0, 0)
    return (s ^ (L < 0), sig * abs(L), k - P)


def ref_fyl2x(x, y):            # y * log2 x
    s, sig, k = norm80(x)
    return mul_L(log2_mant(sig << (P - 63), k + 63), y)     # x = (sig 2^-63) 2^(k+63)


def ref_fyl2xp1(x, y):          # y * log2 (1 + x)
    xs, xsig, xk = norm80(x)
    ys, ysig, yk = norm80(y)
    if xs and xk >= -63:
        return None                             # x <= -1: undefined (the model returns x)
    if xsig == 0 or ysig == 0:
        return (ys, 0, 0)
    if xk <= -67:                                # |x| < 1/8: log(1+x) = 2 atanh(x / (2 + x)), |y| <= 1/15
        if xk < -220:                            # |x| < 2^-157: x/ln2 * (1 - x/2 + ...), correction < 2^-158
            C = LN2INV
        else:
            den = (1 << (-xk + 1)) + (-xsig if xs else xsig)    # (2 + x) / 2^xk
            yfx = (xsig << P) // den                             # y * 2^P, relative error < 2^-P * (2 + x)/x
            if xs:
                yfx = -yfx
            xfx = (xsig << (xk + P)) * (-1 if xs else 1)        # x * 2^P, exact
            C = (tdiv((series_atanh(yfx) << 1) << P, xfx) * LN2INV) >> P   # log2(1+x) / x, fixed point
        return (ys ^ xs, ysig * xsig * C, yk + xk - P)          # y * x * (C 2^-P)
    w = ONE + (xsig << (xk + P)) * (-1 if xs else 1)            # 1 + x exactly, fixed point
    bl = w.bit_length()
    sh = bl - 1 - P
    return mul_L(log2_mant(w >> sh if sh >= 0 else w << (-sh), sh), y)


def ref_fpatan(y, x):           # atan2(y, x) in (-pi, pi]
    ys, ysig, yk = norm80(y)
    xs, xsig, xk = norm80(x)
    if ysig == 0:
        if xsig == 0:
            return None
        return (ys, PI, -P) if xs else (ys, 0, 0)
    if xsig == 0:
        return (ys, PI2, -P)
    swap = yk > xk or (yk == xk and ysig > xsig)
    num, den, kn = (xsig, ysig, xk - yk) if swap else (ysig, xsig, yk - xk)
    if kn >= -314:                               # z = (num/den) 2^kn in fixed point (>= 70 significant bits)
        z = (num << P) // den
        z = z >> (-kn) if kn < 0 else z << kn
    else:
        z = 0                                    # below 2^-313: negligible against pi/2 or pi
    if kn >= -250:
        a = atan_unit(z)                         # series argument with >= 134 significant bits
    else:
        a = z                                    # atan(z) = z (1 - z^2/3): relative error < 2^-497
    if swap:
        ang, ak = PI2 - a, -P                    # pi/2 - atan(z)
    elif kn >= -250:
        ang, ak = a, -P
    else:
        ang, ak = (num << 256) // den, kn - 256  # the angle is z itself (relative form)
    if xs:                                       # third / fourth quadrant: sign(y) (pi - |angle|)
        if ak == -P:
            ang = PI - ang
        else:                                    # relative form (|angle| < 2^-249, z = its fixed point form)
            ang, ak = PI - z, -P
    return (ys, ang, ak)


REFS = {"f2xm1": lambda b, a: ref_f2xm1(a),
        "fyl2x": lambda b, a: ref_fyl2x(a, b),
        "fyl2xp1": lambda b, a: ref_fyl2xp1(a, b),
        "fpatan": lambda b, a: ref_fpatan(b, a)}     # Bochs fpatan(a = x, b = y): atan2(y, x)


# ---------------------------------------------------------------- comparison
def tof(fr):                     # Fraction -> float without OverflowError
    n, d = fr.numerator, fr.denominator
    if n == 0:
        return 0.0
    e = n.bit_length() - d.bit_length()
    if e > 900:
        return 1e308 if n > 0 else -1e308
    return float(fr)


def category(op, b, a):         # the path of the reference the input takes (for the breakdown)
    if op == "f2xm1":
        return "tiny" if a[1] < 0x3FFF - 68 else "poly"
    if op == "fyl2xp1":
        e = a[1] - 0x3FFF if a[1] else -16382
        return "tiny" if e < -70 else "poly" if e < -3 else "deleg"
    if op == "fyl2x":
        m = a[2] / 2.0 ** 63
        if m >= 1.4142135623730951:
            m /= 2
        u = abs((m - 1) / (m + 1))
        return "u%d" % min(7, int(u * 8 / 0.171573))
    # fpatan: b = y, a = x
    d = b[1] - a[1]
    if b[2] == 0 or a[2] == 0:
        return "special"
    if d > 70:
        r = 1.0
    elif d < -70:
        r = 0.0
    else:
        ay, ax = b[2] * 2.0 ** d, float(a[2])
        r = min(ay, ax) / max(ay, ax)
    if r == 0:
        return "special"
    p = "direct" if r < 2 ** -39 else "poly" if r < 0.25 else "pi6" if r < 0.75 else "pi4"
    big = (d > 0) or (d == 0 and b[2] > a[2])
    return ("x+" if not a[0] else "x-") + p + ("/s" if big else "")


def check(op, rc, line):
    hb, ha, hr = line.split()
    b, a, r = dec80(hb), dec80(ha), dec80(hr)
    if r[1] == 0x7FFF:
        return None, line
    v = REFS[op](b, a)
    if v is None:
        return None, line
    s, M, k = v
    if M == 0:
        return (Fraction(0), r[2] != 0, r[1] == 0, Fraction(0), False, line), line
    if r[2] == 0:                               # zero result: correct iff the exact value rounds to this signed zero
        err0 = Fraction(M) * Fraction(2) ** k                    # |exact| as a Fraction
        ulp0 = Fraction(2) ** (M.bit_length() - 1 + k - 63)
        return (err0 / ulp0, round80(s, M, k, rc) != r, r[1] == 0, Fraction(1), False, line), line
    rk = r[1] - EXCESS - 63 if r[1] else -16445
    m = min(k, rk)
    D = (r[2] << (rk - m)) * (-1 if r[0] else 1) - (M << (k - m)) * (-1 if s else 1)
    ulp_exp = M.bit_length() - 1 + k - 63
    err = Fraction(D << m, 1) if m >= 0 else Fraction(D, 1 << -m)
    if ulp_exp >= 0:
        err /= 1 << ulp_exp
    else:
        err *= 1 << -ulp_exp
    rel = Fraction(abs(D), M << (k - m))
    d487 = deliver487(s, M, k) if op in LOGEXP else None
    return (abs(err), round80(s, M, k, rc) != r, r[1] == 0, rel, d487 is not None and d487 != r), line


def cat_stat(op, rc, line):
    """(category, |err| ulp or None, not CR, denormal) for one line."""
    c, l = check(op, rc, line)
    cat = category(op, dec80(l.split()[0]), dec80(l.split()[1]))
    if c is None:
        return (cat, None, False, False)
    return (cat, c[0], c[1], c[2])


def cat_worker(args):
    op, rc, lines = args
    return [cat_stat(op, rc, ln) for ln in lines]


def worker(args):
    op, rc, lines = args
    out = []
    for ln in lines:
        c, l = check(op, rc, ln)
        out.append(None if c is None else (c[0], c[1], c[2], c[3], c[4], l))
    return out


if __name__ == "__main__":
    op, rc, fn = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    top, quiet, nproc = 12, "--quiet" in sys.argv, 32
    for i, a in enumerate(sys.argv):
        if a == "--top":
            top = int(sys.argv[i + 1])
        if a == "--procs":
            nproc = int(sys.argv[i + 1])
    lines = [l for l in open(fn).read().split("\n") if l]
    with Pool(nproc) as pool:
        parts = pool.map(worker, [(op, rc, lines[i::nproc]) for i in range(nproc)])
    worst, wnorm, ncr, total, skipped, nden, n487 = [], [], 0, 0, 0, 0, 0
    mrel = Fraction(0)
    for part in parts:
        for e in part:
            if e is None:
                skipped += 1
                continue
            ae, notcr, den, rel, not487, ln = e
            n487 += not487
            total += 1
            ncr += notcr
            nden += den
            if not den:
                wnorm.append((ae, ln))
                worst.append((rel, ln))
                if rel > mrel:
                    mrel = rel
    wnorm.sort(key=lambda t: t[0], reverse=True)
    worst.sort(key=lambda t: t[0], reverse=True)
    mx = tof(wnorm[0][0]) if wnorm else 0.0
    n1 = sum(1 for ae, ln in wnorm if ae > 1)
    nh = sum(1 for ae, ln in wnorm if ae > Fraction(1, 2))
    print("%-7s rc=%d vectors=%-7d max|err| normal results = %.6f ulp   > 0.5 ulp: %d   > 1 ulp: %d   "
          "max rel err = %.3e   not correctly rounded: %d (%.4f%%)   denormal results: %d   skipped: %d" %
          (op, rc, total, mx, nh, n1, tof(mrel), ncr, 100.0 * ncr / max(1, total), nden, skipped))
    if op in LOGEXP:
        # The model applies the rule to its own value, which differs from the exact one by
        # its approximation error (about 2^-70 relative: the 81-bit float128 operations it
        # shares with Bochs).  Only where the exact value lies within that error of the
        # rule's threshold (31/32 ulp) the two decisions differ - a few vectors per 1000,
        # inherent to the model's accuracy, not a delivery fault.  The DUT is checked
        # bit-exactly against the model by tools/golden.sh.
        print("         rule applied to the exact value differs (model error at the 31/32 ulp threshold): %d (%.4f%%)" %
              (n487, 100.0 * n487 / max(1, total)))
    if "--cat" in sys.argv:
        with Pool(nproc) as pool:
            parts2 = pool.map(cat_worker, [(op, rc, lines[i::nproc]) for i in range(nproc)])
        cats = {}
        for part in parts2:
            for cat, ae, notcr, den in part:
                c = cats.setdefault(cat, [0, Fraction(0), 0, 0, 0, 0])
                c[0] += 1
                if ae is None:
                    continue
                if not den:
                    if ae > c[1]:
                        c[1] = ae
                    c[2] += notcr
                    c[3] += ae > Fraction(1, 2)
                    c[4] += ae > 1
                else:
                    c[5] += 1
        for cat in sorted(cats):
            c = cats[cat]
            print("     %-9s vectors=%-7d max|err| normal = %9.4f ulp  not CR %6d (%6.2f%%)  > 0.5 ulp: %5d  > 1 ulp: %d  denormal results: %d" %
                  (cat, c[0], tof(c[1]), c[2], 100.0 * c[2] / max(1, c[0] - c[5]), c[3], c[4], c[5]))
    if not quiet:
        print("   largest ulp error (normal results):")
        for ae, ln in wnorm[:top]:
            print("   %12.6f ulp  %s" % (tof(ae), ln))
        print("   largest relative error:")
        for re_, ln in worst[:top]:
            print("   %12.3e      %s" % (tof(re_), ln))
