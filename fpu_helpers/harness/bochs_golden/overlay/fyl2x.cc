/*============================================================================
This source file is an extension to the SoftFloat IEC/IEEE Floating-point
Arithmetic Package, Release 2b, written for Bochs (x86 achitecture simulator)
floating point emulation.

THIS SOFTWARE IS DISTRIBUTED AS IS, FOR FREE.  Although reasonable effort has
been made to avoid it, THIS SOFTWARE MAY CONTAIN FAULTS THAT WILL AT TIMES
RESULT IN INCORRECT BEHAVIOR.  USE OF THIS SOFTWARE IS RESTRICTED TO PERSONS
AND ORGANIZATIONS WHO CAN AND WILL TAKE FULL RESPONSIBILITY FOR ALL LOSSES,
COSTS, OR OTHER PROBLEMS THEY INCUR DUE TO THE SOFTWARE, AND WHO FURTHERMORE
EFFECTIVELY INDEMNIFY JOHN HAUSER AND THE INTERNATIONAL COMPUTER SCIENCE
INSTITUTE (possibly via similar legal warning) AGAINST ALL LOSSES, COSTS, OR
OTHER PROBLEMS INCURRED BY THEIR CUSTOMERS AND CLIENTS DUE TO THE SOFTWARE.

Derivative works are acceptable, even for commercial purposes, so long as
(1) the source code for the derivative work includes prominent notice that
the work is derivative, and (2) the source code includes prominent notice with
these four paragraphs for those parts of this code that are retained.
=============================================================================*/

/*============================================================================
 * Written for Bochs (x86 achitecture simulator) by
 *            Stanislav Shwartsman [sshwarts at sourceforge net]
 * ==========================================================================*/

#define FLOAT128

#include "fpu_trans.h"
#include "softfloat-helpers.h"
#include "fpu_constant.h"
#include "fpu_pa_tables.h"

static const floatx80 floatx80_one = packFloatx80(0, 0x3fff, BX_CONST64(0x8000000000000000));

static const float128_t float128_one =
    packFloat128(BX_CONST64(0x3fff000000000000), BX_CONST64(0x0000000000000000));
static const float128_t float128_two =
    packFloat128(BX_CONST64(0x4000000000000000), BX_CONST64(0x0000000000000000));

static const float128_t float128_ln2inv2 =
    packFloat128(BX_CONST64(0x400071547652b82f), BX_CONST64(0xe1777d0ffda0d23a));
static const float128_t float128_ln2inv = PA_LN2INV;  /* 1/ln 2, 113 bits (tiny argument) */

#define SQRT2_HALF_SIG 	BX_CONST64(0xb504f333f9de6484)

extern float128_t OddPoly(float128_t x, const float128_t *arr, int n, softfloat_status_t &status);

#define L2_ARR_SIZE PA_LN_N           /* 10 minimax coefficients, fpu_pa_tables.h */

static float128_t poly_ln(float128_t x1, softfloat_status_t &status)
{
/*
    //
    //                     3     5     7     9     11     13     15
    //        1+u         u     u     u     u     u      u      u
    // 1/2 ln ---  ~ u + --- + --- + --- + --- + ---- + ---- + ---- =
    //        1-u         3     5     7     9     11     13     15
    //
    //                     2     4     6     8     10     12     14
    //                    u     u     u     u     u      u      u
    //       = u * [ 1 + --- + --- + --- + --- + ---- + ---- + ---- ] =
    //                    3     5     7     9     11     13     15
    //
    //           3                          3
    //          --       4k                --        4k+2
    //   p(u) = >  C  * u           q(u) = >  C   * u
    //          --  2k                     --  2k+1
    //          k=0                        k=0
    //
    //          1+u                 2
    //   1/2 ln --- ~ u * [ p(u) + u * q(u) ]
    //          1-u
    //
*/
    return OddPoly(x1, (const float128_t*) ln_arr, L2_ARR_SIZE, status);
}

/* required sqrt(2)/2 < x < sqrt(2) */
static floatx80 fyl2x_core(float128_t x, int ExpDiff, int bSign, Bit32s bExp, Bit64u bSig,
                           softfloat_status_t &status);
static float128_t poly_l2(float128_t x, softfloat_status_t &status)
{
    /* using float128 for approximation */
    float128_t x_p1 = f128_add(x, float128_one, &status);
    float128_t x_m1 = f128_sub(x, float128_one, &status);
    x = f128_div(x_m1, x_p1, &status);
    x = poly_ln(x, status);
    x = f128_mul(x, float128_ln2inv2, &status);
    return x;
}

static float128_t poly_l2p1(float128_t x, softfloat_status_t &status)
{
    /* using float128 for approximation */
    float128_t x_plus2 = f128_add(x, float128_two, &status);
    x = f128_div(x, x_plus2, &status);
    x = poly_ln(x, status);
    x = f128_mul(x, float128_ln2inv2, &status);
    return x;
}

// =================================================
// FYL2X                   Compute y * log (x)
//                                        2
// =================================================

//
// Uses the following identities:
//
// 1. ----------------------------------------------------------
//              ln(x)
//   log (x) = -------,  ln (x*y) = ln(x) + ln(y)
//      2       ln(2)
//
// 2. ----------------------------------------------------------
//                1+u             x-1
//   ln (x) = ln -----, when u = -----
//                1-u             x+1
//
// 3. ----------------------------------------------------------
//                        3     5     7           2n+1
//       1+u             u     u     u           u
//   ln ----- = 2 [ u + --- + --- + --- + ... + ------ + ... ]
//       1-u             3     5     7           2n+1
//

// 80487 result delivery of the LOG / EXP family (F2XM1, FYL2X, FYL2XP1; MCPDIAG,
// 2026-12-26): the internal 68-bit significand (the 64 delivered bits + 4 more)
// is rounded to nearest, then the 4 low bits are truncated - whatever CW.RC says.
// FPATAN and the trigonometric instructions stay rounded to nearest like Bochs.
// Proofs, reverse-engineered from MCPDIAG's loaded diagnostic module: F2XM1
// applied three times to log10(2) must give 3FFC 83A4D99B068361BC (round-to-
// nearest at 64 bits gives ...61BE, truncation alone ...61BB), and the detection
// fingerprint FYL2XP1(3FFE D68EB86F9131F77E) = 3FFE E0D37FC33549B37B (exact
// fraction 0.5016 ulp: delivered downwards).  The RTL does the same with r68
// (validation/fpu/tools/fpu_trans_ucode.py) and FX_MODE IMM[7].
static float128_t f128_round68(float128_t a)
{
    Bit16u exp = expF128UI64(a.v64);
    if (0 == exp || 0x7FFF == exp) return a;     // zero / subnormal / inf / NaN: as is
    // IEEE binary128: implicit integer bit, fraction bits 0..47 in v64, 48..111 in
    // v0 (v0[k] = fraction bit 48 + 63 - k).  The 64 delivered bits end at v0[49],
    // the four internal bits are v0[48:45], the five bits under the 64-bit
    // significand are v0[48:44]: round-to-nearest carries out of them iff they are
    // 11111 (the LSB of the 68-bit significand is one then, so round bit and
    // sticky cannot matter).  One ulp of the 68-bit significand is v0 bit 45; a
    // carry out of v0 overflows the fraction field into the exponent.
    if (0x1F == ((a.v0 >> 44) & 0x1F)) {
        Bit64u lo = a.v0 + (BX_CONST64(1) << 45);    // + 1 ulp of the 68-bit significand
        a.v64 += (lo < a.v0);                        // carry overflows into the exponent field
        a.v0 = lo;
    }
    a.v0 &= ~((BX_CONST64(1) << 45) - 1);            // rounded at 68 bits
    return a;
}

// float128 -> 80-bit result delivery of the LOG / EXP family.  Also for the tiny
// paths: no denormal flag from a subnormal float128 - x87 sets DE for denormal
// OPERANDS, a tiny (denormal) result sets UE / PE only (the former integer paths
// behaved so).  The DE bit f128_to_extF80 added is cleared again, a DE raised
// before (denormal operand) stays.
static floatx80 f128_to_extF80_logexp(float128_t a, softfloat_status_t &status)
{
    uint8_t saved = status.softfloat_exceptionFlags;
    float128_t r68 = f128_round68(a);
    uint8_t savedMode = status.softfloat_roundingMode;
    status.softfloat_roundingMode = softfloat_round_minMag;   // truncate the 68-bit value
    floatx80 r = f128_to_extF80(r68, &status);
    status.softfloat_roundingMode = savedMode;
    if (0 == expF128UI64(a.v64)) {
        status.softfloat_exceptionFlags =
            (status.softfloat_exceptionFlags & ~softfloat_flag_denormal) |
            (saved & softfloat_flag_denormal);
    }
    return r;
}

// ---------------------------------------------------------------------------
// v2 FPU golden model, Phase A (D48): minimax tables and the corrections A3
// (FPU_LUT_reduction.md 57).  Derived from Bochs 3.1 cpu/fpu/fyl2x.cc by
// validation/fpu/harness/bochs_golden/mk_overlay.py - keep the two in step.
// ---------------------------------------------------------------------------
floatx80 fyl2x(floatx80 a, floatx80 b, softfloat_status_t &status)
{
    // handle unsupported extended double-precision floating encodings
    if (extF80_isUnsupported(a) || extF80_isUnsupported(b)) {
invalid:
        softfloat_raiseFlags(&status, softfloat_flag_invalid);
        return floatx80_default_nan;
    }

    Bit64u aSig = extF80_fraction(a);
    Bit32s aExp = extF80_exp(a);
    int aSign = extF80_sign(a);
    Bit64u bSig = extF80_fraction(b);
    Bit32s bExp = extF80_exp(b);
    int bSign = extF80_sign(b);

    int zSign = bSign ^ 1;

    if (aExp == 0x7FFF) {
        if ((aSig<<1) || ((bExp == 0x7FFF) && (bSig<<1))) {
            return softfloat_propagateNaNExtF80UI(a.signExp, aSig, b.signExp, bSig, &status);
        }
        if (aSign) goto invalid;
        else {
            if (! bExp) {
                if (! bSig) goto invalid;
                softfloat_raiseFlags(&status, softfloat_flag_denormal);
            }
            return packFloatx80(bSign, 0x7FFF, BX_CONST64(0x8000000000000000));
        }
    }
    if (bExp == 0x7FFF) {
        if (bSig << 1)
            return softfloat_propagateNaNExtF80UI(a.signExp, aSig, b.signExp, bSig, &status);
        if (aSign && (Bit64u)(aExp | aSig)) goto invalid;
        if (aSig && ! aExp)
            softfloat_raiseFlags(&status, softfloat_flag_denormal);
        if (aExp < 0x3FFF) {
            return packFloatx80(zSign, 0x7FFF, BX_CONST64(0x8000000000000000));
        }
        if (aExp == 0x3FFF && ! (aSig<<1)) goto invalid;
        return packFloatx80(bSign, 0x7FFF, BX_CONST64(0x8000000000000000));
    }
    if (! aExp) {
        if (! aSig) {
            if ((bExp | bSig) == 0) goto invalid;
            softfloat_raiseFlags(&status, softfloat_flag_divbyzero);
            return packFloatx80(zSign, 0x7FFF, BX_CONST64(0x8000000000000000));
        }
        if (aSign) goto invalid;
        softfloat_raiseFlags(&status, softfloat_flag_denormal);
        struct exp32_sig64 normExpSig = softfloat_normSubnormalExtF80Sig(aSig);
        aExp = normExpSig.exp + 1;
        aSig = normExpSig.sig;
    }
    if (aSign) goto invalid;
    if (! bExp) {
        if (! bSig) {
            if (aExp < 0x3FFF) return packFloatx80(zSign, 0, 0);
            return packFloatx80(bSign, 0, 0);
        }
        softfloat_raiseFlags(&status, softfloat_flag_denormal);
        struct exp32_sig64 normExpSig = softfloat_normSubnormalExtF80Sig(bSig);
        bExp = normExpSig.exp + 1;
        bSig = normExpSig.sig;
    }
    if (aExp == 0x3FFF && ! (aSig<<1))
        return packFloatx80(bSign, 0, 0);

    softfloat_raiseFlags(&status, softfloat_flag_inexact);

    /* ******************************** */
    /* using float128 for approximation */
    /* ******************************** */

    Bit64u zSig0, zSig1;
    shortShift128Right(aSig<<1, 0, 16, &zSig0, &zSig1);
    float128_t x = packFloat128(0, 0x3FFF, zSig0, zSig1);       /* the significand, in [1, 2) */

    return fyl2x_core(x, aExp - 0x3FFF, bSign, bExp, bSig, status);
}

// ---------------------------------------------------------------- FYL2X core
// x > 0 with exponent field 0x3FFF: the significand of the argument in [1, 2) - 64 bits
// from FYL2X, 81 bits from FYL2XP1's 1 + x (A3).  A significand >= sqrt 2 is evaluated as
// x/2 (exponent - 1, ExpDiff + 1); the test looks at the top 64 bits only (the hi limb of
// the FPU's operand file entry).  b is finite and non-zero (denormals normalised).
static floatx80 fyl2x_core(float128_t x, int ExpDiff, int bSign, Bit32s bExp, Bit64u bSig,
                           softfloat_status_t &status)
{
    Bit64u hi = BX_CONST64(0x8000000000000000) | ((x.v64 & 0xFFFFFFFFFFFFULL) << 15) | (x.v0 >> 49);
    Bit32s xExp = 0x3FFF;
    if (hi >= SQRT2_HALF_SIG) {
        ExpDiff++;
        xExp--;
    }
    x.v64 = ((Bit64u) xExp << 48) | (x.v64 & BX_CONST64(0x0000FFFFFFFFFFFF));
    float128_t b128 = softfloat_normRoundPackToF128(bSign, bExp-0x10, bSig, 0, &status);
    x = poly_l2(x, status);
    x = f128_add(x, i32_to_f128(ExpDiff), &status);
    x = f128_mul(x, b128, &status);
    return f128_to_extF80_logexp(x, status);
}

// =================================================
// FYL2XP1                 Compute y * log (x + 1)
//                                        2
// =================================================

//
// Uses the following identities:
//
// 1. ----------------------------------------------------------
//              ln(x)
//   log (x) = -------
//      2       ln(2)
//
// 2. ----------------------------------------------------------
//                  1+u              x
//   ln (x+1) = ln -----, when u = -----
//                  1-u             x+2
//
// 3. ----------------------------------------------------------
//                        3     5     7           2n+1
//       1+u             u     u     u           u
//   ln ----- = 2 [ u + --- + --- + --- + ... + ------ + ... ]
//       1-u             3     5     7           2n+1
//

floatx80 fyl2xp1(floatx80 a, floatx80 b, softfloat_status_t &status)
{
    Bit32s aExp, bExp;
    Bit64u aSig, bSig, zSig0, zSig1, zSig2;
    int aSign, bSign;

    // handle unsupported extended double-precision floating encodings
    if (extF80_isUnsupported(a) || extF80_isUnsupported(b)) {
invalid:
        softfloat_raiseFlags(&status, softfloat_flag_invalid);
        return floatx80_default_nan;
    }


    aSig = extF80_fraction(a);
    aExp = extF80_exp(a);
    aSign = extF80_sign(a);
    bSig = extF80_fraction(b);
    bExp = extF80_exp(b);
    bSign = extF80_sign(b);
    int zSign = aSign ^ bSign;

    if (aExp == 0x7FFF) {
        if ((aSig<<1) != 0 || ((bExp == 0x7FFF) && (bSig<<1) != 0)) {
            return softfloat_propagateNaNExtF80UI(a.signExp, aSig, b.signExp, bSig, &status);
        }
        if (aSign) goto invalid;
        else {
            if (! bExp) {
                if (! bSig) goto invalid;
                softfloat_raiseFlags(&status, softfloat_flag_denormal);
            }
            return packFloatx80(bSign, 0x7FFF, BX_CONST64(0x8000000000000000));
        }
    }
    if (bExp == 0x7FFF)
    {
        if (bSig << 1)
            return softfloat_propagateNaNExtF80UI(a.signExp, aSig, b.signExp, bSig, &status);

        if (! aExp) {
            if (! aSig) goto invalid;
            softfloat_raiseFlags(&status, softfloat_flag_denormal);
        }

        return packFloatx80(zSign, 0x7FFF, BX_CONST64(0x8000000000000000));
    }
    if (! aExp) {
        if (! aSig) {
            if (bSig && ! bExp) softfloat_raiseFlags(&status, softfloat_flag_denormal);
            return packFloatx80(zSign, 0, 0);
        }
        softfloat_raiseFlags(&status, softfloat_flag_denormal);
        struct exp32_sig64 normExpSig = softfloat_normSubnormalExtF80Sig(aSig);
        aExp = normExpSig.exp + 1;
        aSig = normExpSig.sig;
    }
    if (! bExp) {
        if (! bSig) return packFloatx80(zSign, 0, 0);
        softfloat_raiseFlags(&status, softfloat_flag_denormal);
        struct exp32_sig64 normExpSig = softfloat_normSubnormalExtF80Sig(bSig);
        bExp = normExpSig.exp + 1;
        bSig = normExpSig.sig;
    }

    softfloat_raiseFlags(&status, softfloat_flag_inexact);

    if (aSign && aExp >= 0x3FFF)
        return a;

    if (aExp >= 0x3FFC) // big argument: 1 + x at the float128 precision, then the FYL2X core (A3)
    {
        float128_t w = f128_add(softfloat_normRoundPackToF128(aSign, aExp - 0x10, aSig, 0, &status),
                                float128_one, &status);
        return fyl2x_core(w, expF128UI64(w.v64) - 0x3FFF, bSign, bExp, bSig, status);
    }

    // Tiny argument (A4): y log2(1 + x) = x y / ln2 (1 - x/2 + ...), |x/2| < 2^-71 - two
    // float128 multiplies with the 113-bit 1/ln 2 (the former integer path used a 67-bit
    // constant: relative error 2^-68.8).
    if (aExp < FLOATX80_EXP_BIAS-70)
    {
        float128_t xa = softfloat_normRoundPackToF128(aSign, aExp - 0x10, aSig, 0, &status);
        float128_t xb = softfloat_normRoundPackToF128(bSign, bExp - 0x10, bSig, 0, &status);
        /* x / ln 2 first: a subnormal float128 INTERMEDIATE must not be an operand of the
           second multiply (softfloat raises DE for a subnormal operand; the FPU's f128_mul
           does not).  A subnormal final product is fine - see f128_to_extF80_logexp. */
        float128_t x = f128_mul(xa, float128_ln2inv, &status);
        x = f128_mul(x, xb, &status);
        return f128_to_extF80_logexp(x, status);
    }

    /* ******************************** */
    /* using float128 for approximation */
    /* ******************************** */

    float128_t b128 = softfloat_normRoundPackToF128(bSign, bExp-0x10, bSig, 0, &status);

    shortShift128Right(aSig<<1, 0, 16, &zSig0, &zSig1);
    float128_t x = packFloat128(aSign, aExp, zSig0, zSig1);
    x = poly_l2p1(x, status);
    x = f128_mul(x, b128, &status);
    return f128_to_extF80_logexp(x, status);
}
