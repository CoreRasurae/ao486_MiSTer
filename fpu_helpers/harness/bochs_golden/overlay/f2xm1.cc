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
#include "fpu_pa_tables.h"

static const floatx80 floatx80_negone  = packFloatx80(1, 0x3fff, BX_CONST64(0x8000000000000000));
static const floatx80 floatx80_neghalf = packFloatx80(1, 0x3ffe, BX_CONST64(0x8000000000000000));
static const float128_t float128_ln2   =
    packFloat128(BX_CONST64(0x3ffe62e42fefa39e), BX_CONST64(0xf35793c7673007e6));

#ifdef BETTER_THAN_PENTIUM

#define LN2_SIG_HI BX_CONST64(0xb17217f7d1cf79ab)
#define LN2_SIG_LO BX_CONST64(0xc9e3b39800000000)  /* 96 bit precision */

#else

#define LN2_SIG_HI BX_CONST64(0xb17217f7d1cf79ab)
#define LN2_SIG_LO BX_CONST64(0xc000000000000000)  /* 67-bit precision */

#endif

#define EXP_ARR_SIZE PA_EXP_N          /* 16 minimax coefficients, fpu_pa_tables.h */

extern float128_t EvalPoly(float128_t x, const float128_t *arr, int n, softfloat_status_t &status);

/* required -1 < x < 1 */
static float128_t poly_exp(float128_t x, softfloat_status_t &status)
{
/*
    //               2     3     4     5     6     7     8     9
    //  x           x     x     x     x     x     x     x     x
    // e - 1 ~ x + --- + --- + --- + --- + --- + --- + --- + --- + ...
    //              2!    3!    4!    5!    6!    7!    8!    9!
    //
    //                     2     3     4     5     6     7     8
    //              x     x     x     x     x     x     x     x
    //   = x [ 1 + --- + --- + --- + --- + --- + --- + --- + --- + ... ]
    //              2!    3!    4!    5!    6!    7!    8!    9!
    //
    //           8                          8
    //          --       2k                --        2k+1
    //   p(x) = >  C  * x           q(x) = >  C   * x
    //          --  2k                     --  2k+1
    //          k=0                        k=0
    //
    //    x
    //   e  - 1 ~ x * [ p(x) + x * q(x) ]
    //
*/
    float128_t t = EvalPoly(x, (const float128_t*) exp_arr, EXP_ARR_SIZE, status);
    return f128_mul(t, x, &status);
}

// =================================================
//                                  x
// FX2M1                   Compute 2  - 1
// =================================================

//
// Uses the following identities:
//
// 1. ----------------------------------------------------------
//      x    x*ln(2)
//     2  = e
//
// 2. ----------------------------------------------------------
//                      2     3     4     5           n
//      x        x     x     x     x     x           x
//     e  = 1 + --- + --- + --- + --- + --- + ... + --- + ...
//               1!    2!    3!    4!    5!          n!
//
// ---------------------------------------------------------------------------// 80487 result delivery of the LOG / EXP family (F2XM1, FYL2X, FYL2XP1; MCPDIAG,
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
// v2 FPU golden model, Phase A (D48): minimax tables and the corrections A4
// (FPU_LUT_reduction.md 57).  Derived from Bochs 3.1 cpu/fpu/f2xm1.cc by
// validation/fpu/harness/bochs_golden/mk_overlay.py - keep the two in step.
// ---------------------------------------------------------------------------
floatx80 f2xm1(floatx80 a, softfloat_status_t &status)
{
    Bit64u zSig0, zSig1, zSig2;
    struct exp32_sig64 normExpSig;

    // handle unsupported extended double-precision floating encodings
    if (extF80_isUnsupported(a)) {
        softfloat_raiseFlags(&status, softfloat_flag_invalid);
        return floatx80_default_nan;
    }

    Bit64u aSig = extF80_fraction(a);
    Bit32s aExp = extF80_exp(a);
    int aSign = extF80_sign(a);

    if (aExp == 0x7FFF) {
        if (aSig << 1)
            return softfloat_propagateNaNExtF80UI(a.signExp, aSig, 0, 0, &status);

        return (aSign) ? floatx80_negone : a;
    }

    if (! aExp) {
        if (! aSig) return a;
        softfloat_raiseFlags(&status, softfloat_flag_denormal | softfloat_flag_inexact);
        normExpSig = softfloat_normSubnormalExtF80Sig(aSig);
        aExp = normExpSig.exp + 1;
        aSig = normExpSig.sig;
    }

    softfloat_raiseFlags(&status, softfloat_flag_inexact);

    if (aExp < 0x3FFF)
    {
        /* ******************************** */
        /* using float128 for approximation */
        /* ******************************** */

        /* the operand as float128 from its (normalised) parts: softfloat_normRoundPackToF128
           gives an exact float128 also for denormals (a float128 subnormal), which
           softfloat's extF80_to_f128 of this build does not */
        float128_t x = softfloat_normRoundPackToF128(aSign, aExp - 0x10, aSig, 0, &status);
        x = f128_mul(x, float128_ln2, &status);
        if (aExp >= FLOATX80_EXP_BIAS-68) {
            x = poly_exp(x, status);
        }
        /* Tiny argument (|x| < 2^-68, denormals included): 2^x - 1 = x ln2 (1 + x ln2 / 2 + ...),
           the neglected part is below 2^-69 relative.  The 113-bit ln 2 of the float128
           multiply replaces the 67-bit constant of the former integer path (A4). */
        return f128_to_extF80_logexp(x, status);
    }
    else
    {
        if (a.signExp == 0xBFFF && ! (aSig<<1))
           return floatx80_neghalf;

        return a;
    }
}
