#!/usr/bin/env python3
"""fpu_minimax.py - minimax (Remez) polynomials with RELATIVE error for the x87 transcendentals
(FPU_LUT_reduction.md 57, Phase A of D48).  Pure Python (no numeric packages needed):
everything runs in P-bit fixed point (Python ints); only the rounding of the coefficients
goes through exact rationals.

Problems - the functions the microcode evaluates through eval_poly / OddPoly:
  exp  : p(t)  ~ (e^t - 1) / t              on t in [-ln2, ln2]                  F2XM1 (t = x*ln2)
  log  : q(u)  ~ atanh(sqrt u) / sqrt u     on u in [0, b^2], b = (s-1)/(s+1), s = sqrt 2
                                                                              FYL2X, FYL2XP1
  atan : q(u)  ~ atan(sqrt u) / sqrt u      on u in [0, A^2], A = (4-sqrt3)/(1+4 sqrt3) = 0.286
                                                                              FPATAN
Result forms: t * q(t^2) for the odd ones, t * p(t) for exp.

Usage:
  fpu_minimax.py <exp|log|atan> <terms> [--taylor] [--quiet] [--table FILE]
      <terms>    number of coefficients (Horner steps = terms - 1)
      --taylor   truncated Taylor series of the same length instead of minimax
      --table    also write the coefficients as "hi lo" float128 words, low order first
    Prints the relative error of the minimax polynomial, of the polynomial with the
    coefficients rounded to float128, and of the bit-exact 81-bit Horner evaluation of the
    reference engine, then the coefficients as PACK_FLOAT_128 and operand-file entries.
  fpu_minimax.py --header FILE
    Writes the C header with the tables of the FPU (exp 16, log 10, atan 12 terms and pi)
    from which both the Bochs golden sources (harness/bochs_golden/overlay/*.cc) and the
    operand file image (fpu_ucode.py write_opfile) are built.
"""
import sys
from fractions import Fraction
from math import isqrt, log2, factorial

P = 320                      # fixed-point bits (the errors are ~2^-70: 250 bits of margin)
ONE = 1 << P


# ============================================================== fixed-point reference functions
def rdiv(a, b):              # round-to-nearest (a * 2^P) / b
    return (2 * a * ONE + b) // (2 * b)


def atan_s(t):               # atan(t), |t| <= 0.5
    t2 = (t * t) >> P
    term, s, k, sign = t, 0, 0, 1
    while term:
        s += sign * (term // (2 * k + 1))
        term = (term * t2) >> P
        sign = -sign
        k += 1
    return s


def atanh_s(t):              # atanh(t), |t| < 0.8
    t2 = (t * t) >> P
    term, s, k = t, 0, 0
    while term:
        s += term // (2 * k + 1)
        term = (term * t2) >> P
        k += 1
    return s


def expm1_s(t):              # e^t - 1, |t| <= 0.7
    term, s, k = t, t, 1
    while term:
        term = ((term * t) >> P) // (k + 1)
        s += term
        k += 1
    return s


def sqrt_s(u):               # sqrt of a fixed point number
    return isqrt(u << P)


LN2 = 2 * atanh_s(ONE // 3)
SQRT2 = sqrt_s(2 * ONE)
B_LOG = rdiv(SQRT2 - ONE, SQRT2 + ONE)          # (sqrt2 - 1) / (sqrt2 + 1) = 0.17157...
SQRT3 = sqrt_s(3 * ONE)
# FPATAN: the reduced argument is x in [0, 1/4] directly, or (x*sqrt3 - 1)/(x + sqrt3) for
# x in [1/4, 3/4), which runs from -(4 - sqrt3)/(1 + 4 sqrt3) = -tan(pi/6 - atan(1/4)) = -0.286
# (at x = 1/4) up to +0.12; so |t| <= A_ATAN = 0.28598.
C_ATAN = (4 * ONE - SQRT3) * ONE // (ONE + 4 * SQRT3)


def f_exp(t):                # (e^t - 1) / t
    return ONE if t == 0 else rdiv(expm1_s(t), t)


def g_log(u):                # atanh(sqrt u) / sqrt u
    t = sqrt_s(u)
    return ONE if t == 0 else rdiv(atanh_s(t), t)


def g_atan(u):               # atan(sqrt u) / sqrt u
    t = sqrt_s(u)
    return ONE if t == 0 else rdiv(atan_s(t), t)


PROBLEMS = {
    "exp":  (f_exp,  -LN2, LN2, False),
    "log":  (g_log,  0, (B_LOG * B_LOG) >> P, True),
    "atan": (g_atan, 0, (C_ATAN * C_ATAN) >> P, True),
}


# ============================================================== Remez (fixed point)
def horner(coef, x):         # coef fixed point lo->hi, x fixed point
    r = 0
    for c in reversed(coef):
        r = ((r * x) >> P) + c
    return r


def err(coef, g, x):         # P(x)/g(x) - 1, fixed point
    fv = g(x)
    return rdiv(horner(coef, x) - fv, fv)


def extrema(coef, g, a, b, ngrid=1200, bisect=110):
    """Extrema of the error on [a, b] (endpoints included): brackets of sign changes of the
    central difference quotient on a grid, refined by bisection."""
    h = max(1, (b - a) >> 40)

    def d(x):
        return err(coef, g, min(b, x + h)) - err(coef, g, max(a, x - h))

    pts = []
    prev_x, prev_d = a, d(a)
    for i in range(1, ngrid + 1):
        x = a + (b - a) * i // ngrid
        dx = d(x)
        if dx != 0 and prev_d != 0 and (dx > 0) != (prev_d > 0):
            lo, hi, slo = prev_x, x, (prev_d > 0)
            for _ in range(bisect):
                mid = (lo + hi) // 2
                if (d(mid) > 0) == slo:
                    lo = mid
                else:
                    hi = mid
            pts.append((lo + hi) // 2)
        elif dx == 0:
            pts.append(x)
        prev_x, prev_d = x, dx
    return [a] + pts + [b]


def gauss(A, rhs):           # fixed-point Gaussian elimination with column scaling
    n = len(A)
    colmax = [max(abs(A[r][c]) for r in range(n)) or 1 for c in range(n)]
    A = [[A[r][c] * ONE // colmax[c] for c in range(n)] for r in range(n)]
    M = [row[:] + [rhs[i]] for i, row in enumerate(A)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        M[col], M[piv] = M[piv], M[col]
        pv = M[col][col]
        M[col] = [v * ONE // pv for v in M[col]]
        for r in range(n):
            if r != col and M[r][col]:
                f = M[r][col]
                M[r] = [vr - (f * vc >> P) for vr, vc in zip(M[r], M[col])]
    return [M[i][n] * ONE // colmax[i] for i in range(n)]


def alternation(xs, es, m):
    """m points with alternating error signs out of the extrema list (largest magnitudes)."""
    runs = []
    for x, e in zip(xs, es):
        if e == 0:
            continue
        if runs and (e > 0) == (runs[-1][1] > 0):
            if abs(e) > abs(runs[-1][1]):
                runs[-1] = (x, e)
        else:
            runs.append((x, e))
    while len(runs) > m:
        j = min(range(1, len(runs) - 1), key=lambda i: abs(runs[i][1]))
        del runs[j]
    return runs


def remez(name, terms, iters=30, quiet=True):
    g, a, b, _ = PROBLEMS[name]
    n = terms
    # n coefficients + E = n+1 unknowns: the n+1 Chebyshev extrema cos(i pi / n) of [a, b]
    # (i = 0..n) are the first reference; the error of the optimum alternates n+1 times there
    pts = []
    for i in range(n + 1):
        c = cos_s(Fraction(i, 2 * n))                   # cos(2 pi * i/(2n)) = cos(i pi / n)
        pts.append(max(a, min(b, (a + b) // 2 + ((b - a) // 2) * c // ONE)))
    coef = None
    spread = None
    for it in range(iters):
        A, rhs = [], []
        for i, x in enumerate(pts):
            fv = g(x)
            row, xk = [], ONE
            for k in range(n):
                row.append(xk)
                xk = (xk * x) >> P
            row.append(-fv if (i & 1) else fv)          # (-1)^i E g_i
            A.append(row)
            rhs.append(fv)
        sol = gauss(A, rhs)
        coef, E = sol[:n], abs(sol[n])
        ex = extrema(coef, g, a, b)
        es = [err(coef, g, x) for x in ex]
        runs = alternation(ex, es, n + 1)
        mags = [abs(e) for e in es]
        spread = max(mags) / max(1, min(mags))
        if not quiet:
            print("  remez %s n=%d it=%2d E=2^%.2f spread 2^%.2f (%d extrema, %d runs)" %
                  (name, n, it, log2(E / ONE) if E else -999, log2(spread) if spread else 0, len(ex), len(runs)),
                  file=sys.stderr)
        if len(runs) < n + 1:
            break
        pts = [x for x, v in runs]
        if spread < 1 + 2.0 ** -110:
            break
    return coef


PI_ = 16 * atan_s(ONE // 5) - 4 * atan_s(ONE // 239)     # pi, fixed point


def cos_s(fr):               # cos(2 pi fr) for a Fraction fr in [0, 1], fixed point
    pi = PI_
    x = (2 * pi * fr.numerator) // fr.denominator
    x2 = (x * x) >> P
    term, s, k, sign = ONE, ONE, 0, 1
    while term:
        term = ((term * x2) >> P) // ((2 * k + 1) * (2 * k + 2))
        sign = -sign
        s += sign * term
        k += 1
    return s


def taylor(name, terms):
    """Coefficients of the truncated Taylor series, as plain Fractions."""
    if name == "exp":
        return [Fraction(1, factorial(k + 1)) for k in range(terms)]
    if name == "log":
        return [Fraction(1, 2 * k + 1) for k in range(terms)]
    if name == "atan":
        return [Fraction((-1) ** k, 2 * k + 1) for k in range(terms)]


# ============================================================== rounding and formats
def to_fraction(c):          # fixed point -> Fraction
    return Fraction(c, ONE)


def round_sig(c, bits):      # Fraction -> (sign, exponent, `bits`-bit significand with bit bits-1 set), RN-even
    s = 1 if c < 0 else 0
    a = -c if c < 0 else c
    if a == 0:
        return (s, 0, 0)
    e = a.numerator.bit_length() - a.denominator.bit_length()
    while a >= Fraction(2) ** (e + 1):
        e += 1
    while a < Fraction(2) ** e:
        e -= 1
    q = a * Fraction(2) ** (bits - 1 - e)         # a = q * 2^(e - bits + 1), q in [2^(bits-1), 2^bits)
    sig, rem = divmod(q.numerator, q.denominator)
    if 2 * rem > q.denominator or (2 * rem == q.denominator and sig & 1):
        sig += 1
    if sig == 1 << bits:
        sig >>= 1
        e += 1
    return (s, e, sig)


def round81(c):              # Fraction -> (sign, biased exponent, 81-bit significand)
    s, e, sig = round_sig(c, 81)
    return (s, e + 0x3FFF, sig)


def f128_words(c):           # Fraction -> (v64, v0) of the float128 constant (PACK_FLOAT_128(hi, lo))
    s, e, sig = round_sig(c, 113)
    if sig == 0:
        return (0, 0)
    frac = sig & ((1 << 112) - 1)
    return ((s << 63) | ((e + 0x3FFF) << 48) | (frac >> 64), frac & ((1 << 64) - 1))


def f128_hex(c):
    hi, lo = f128_words(c)
    return "PACK_FLOAT_128(0x%016X, 0x%016X)" % (hi, lo)


def opfile_hex(c):           # opfile entry: {191: sign, 174:159: exp, 158:31: significand[127:0], 30:0: 0}
    hi, lo = f128_words(c)
    s = hi >> 63
    e = (hi >> 48) & 0x7FFF
    frac = ((hi & ((1 << 48) - 1)) << 64) | lo
    sig128 = ((1 << 112) | frac) << 15
    return "%048x" % ((s << 191) | (e << 159) | (sig128 << 31))


def unit_hex(c):             # register form {SF, T, A0, A1}: 81-bit significand cut into 64 + 17 bits
    s, be, sig = round81(c)
    return "%d:%04X:%016X:%016X" % (s, be, sig >> 17, (sig & ((1 << 17) - 1)) << 47)


# ============================================================== bit-exact 81-bit engine evaluation
# Values are (sign, exponent, significand): value = (-1)^sign * sig * 2^exponent, any width.
# fma81 = trunc(a * b + c) towards zero to an 81-bit significand, normal operands only - the
# arithmetic of the reference f128_mulAdd of this Bochs build (sigExtra dropped,
# sig0 &= 0xFFFFFFFF00000000).
def norm81(s, e, sig):
    bl = sig.bit_length()
    return (s, e + bl - 81, sig >> (bl - 81))       # truncation of the low bits


def fma81(a, b, c):
    ps = a[0] ^ b[0]
    pe = a[1] + b[1]
    k = min(pe, c[1])                              # both shifts >= 0: the sum is exact
    A = (a[2] * b[2]) << (pe - k)
    B = c[2] << (c[1] - k)
    t = (-A if ps else A) + (-B if c[0] else B)
    bl = t.bit_length()
    return (1 if t < 0 else 0, k + bl - 81, abs(t) >> (bl - 81))


def engine_error(name, coef_fr, npts, bits=113):
    """Max |engine(t) / exact(t) - 1| of the reference engine (81-bit truncated fma per
    Horner step, coefficients rounded to `bits` significant bits (113 = float128);
    the argument t is taken as exact) over npts+1 points of the range, as a Fraction."""
    g, a, b, sq = PROBLEMS[name]
    arr = []
    for c in coef_fr:
        s, e, sig = round_sig(c, bits)
        arr.append((s, e - bits + 1, sig))          # value = sig * 2^(e - bits + 1)
    worst = Fraction(0)
    for i in range(npts + 1):
        t = a + (b - a) * i // npts
        tf = Fraction(sqrt_s(t) if sq else t, ONE)
        at = abs(tf)
        if at == 0:
            continue
        s, e, sig = round_sig(tf, 400)
        tv = (s, e - 399, sig)                     # t, exact to 400 bits
        u = norm81(*fma81(tv, tv, (0, 0, 0))) if sq else tv     # the Horner variable: t^2 or t
        r = arr[-1]
        for c in reversed(arr[:-1]):
            r = fma81(r, u, c)
        res = fma81(tv, r, (0, 0, 0))              # t * q(t^2)  resp.  t * p(t)
        got = Fraction(res[2]) * Fraction(2) ** res[1] * (-1 if res[0] else 1)
        exact = Fraction(g(t), ONE) * tf
        worst = max(worst, abs(got / exact - 1))
    return worst


# ============================================================== tables of the FPU
TABLES = (("exp", "exp", 16), ("log", "ln", 10), ("atan", "atan", 12))   # problem, C name, terms
C_COMMENT = {
    "exp": "F2XM1: 2^x - 1 = t * (exp_arr[0] + exp_arr[1] t + ...), t = x ln2, |t| <= ln2",
    "log": "FYL2X, FYL2XP1: ln x = 2 atanh u = 2u (ln_arr[0] + ln_arr[1] u^2 + ...), u = (x-1)/(x+1), |u| <= 0.1716",
    "atan": "FPATAN: atan x = x (atan_arr[0] + atan_arr[1] x^2 + ...), |x| <= 0.286",
}


def solve(name, terms):
    """(coefficients as Fractions, error of the 81-bit engine evaluation) - minimax."""
    coef = remez(name, terms, quiet=True)
    cfr = [to_fraction(c) for c in coef]
    return cfr, engine_error(name, cfr, 600)


def write_header(fn):
    pi = Fraction(PI_, ONE)
    with open(fn, "w") as f:
        f.write("""// fpu_pa_tables.h - polynomial tables of the v2 FPU (generated by
// validation/fpu/tools/fpu_minimax.py --header; do not edit).
// Minimax (Remez) polynomials in the RELATIVE error norm for the 81-bit float128 engine of
// the transcendentals (FPU_LUT_reduction.md 57).  The Bochs golden sources
// (harness/bochs_golden/overlay/{f2xm1,fyl2x,fpatan}.cc) include this file, and
// tools/fpu_ucode.py builds the operand file image from it:
//   exp_arr   slots 0..%d   ln_arr   slots 16..%d   atan_arr   slots 32..%d   pi   slot 30
// The low-order coefficient comes first (eval_poly reads the table downwards).
#ifndef FPU_PA_TABLES_H
#define FPU_PA_TABLES_H
#define PA_PI PACK_FLOAT_128(0x%016X, 0x%016X)
#define PA_LN2INV PACK_FLOAT_128(0x%016X, 0x%016X)   /* 1/ln 2, FYL2XP1 tiny argument */
""" % ((16 - 1, 16 + 10 - 1, 32 + 12 - 1) + f128_words(pi) + f128_words(Fraction(ONE, ONE) / Fraction(LN2, ONE))))
        for name, cname, n in TABLES:
            cfr, err = solve(name, n)
            f.write("\n// %s\n// %d coefficients (degree %d): relative error %.2e = 2^%.1f (%.4f ulp of 64 bits)\n"
                    % (C_COMMENT[name], n, 2 * (n - 1) if name != "exp" else n - 1,
                       float(err), log2(float(err)), float(err) * 2 ** 64))
            f.write("#define PA_%s_N %d\nstatic float128_t %s_arr[PA_%s_N] =\n{\n" % (cname.upper(), n, cname, cname.upper()))
            for k, c in enumerate(cfr):
                f.write("    %s%s  /* %s^%d */\n" % (f128_hex(c), "," if k < n - 1 else "",
                                                       "t" if name == "exp" else "u", k if name == "exp" else 2 * k))
            f.write("};\n")
        f.write("\n#endif\n")
    print("wrote", fn)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--header"]:
        write_header(sys.argv[2])
        sys.exit(0)
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    name, terms = args[0], int(args[1])
    quiet = "--quiet" in sys.argv
    g, a, b, sq = PROBLEMS[name]
    if "--taylor" in sys.argv:
        cfr = taylor(name, terms)
    else:
        cfr = [to_fraction(c) for c in remez(name, terms, quiet=quiet)]
    kind = "Taylor" if "--taylor" in sys.argv else "minimax"

    def maxerr(cf):
        ex = extrema(cf, g, a, b)
        return max(abs(err(cf, g, x)) for x in ex)

    e_exact = maxerr([(c.numerator * ONE) // c.denominator for c in cfr])
    cf113 = []
    for c in cfr:
        s, e, sig = round_sig(c, 113)
        cf113.append(Fraction(sig) * Fraction(2) ** (e - 112) * (-1 if s else 1))
    e_113 = maxerr([(c.numerator * ONE) // c.denominator for c in cf113])
    e_eng = engine_error(name, cfr, 2000)
    print("%-7s %-4s terms=%d (degree %d in t): error %.3e (2^%.2f, %.4g ulp64); float128 coeff %.3e "
          "(2^%.2f); 81-bit engine %.3e (2^%.2f, %.4g ulp64)" %
          (kind, name, terms, 2 * (terms - 1) if sq else terms - 1,
           float(e_exact / ONE), log2(float(e_exact / ONE)), float(e_exact / ONE * 2 ** 64),
           float(e_113 / ONE), log2(float(e_113 / ONE)),
           float(e_eng), log2(float(e_eng)), float(e_eng * 2 ** 64)))
    if "--table" in sys.argv:
        fn = sys.argv[sys.argv.index("--table") + 1]
        with open(fn, "w") as f:
            for c in cfr:
                hi, lo = f128_words(c)
                f.write("%016X %016X\n" % (hi, lo))
    if not quiet:
        print("coefficients (index k = power of %s):" % ("u = t^2" if sq else "t"))
        for k, c in enumerate(cfr):
            print("  [%2d] %s /* %2d */  opfile %s" % (k, f128_hex(c), 2 * k + 1 if sq else k, opfile_hex(c)))
