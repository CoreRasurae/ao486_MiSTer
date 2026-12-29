// Generates bit-exact Bochs libx87gold.a expected vectors for Step 11 f128 unit tests.
// Format per line (hex):
//   OP CW A_S A_EXP A_HI A_LO B_S B_EXP B_HI B_LO C_S C_EXP C_HI C_LO E_S E_EXP E_HI E_LO E_EXTRA
// where all f128 significands are in v2 opfile alignment: {hi[63:0], lo[63:0]} = ({frac64|imp, frac0}) << 15.
// OP codes:
//   0: f128_mul(A, B)
//   1: f128_mulAdd(A, B, C)
//   2: f128_add(A, B)
//   3: f128_sub(A, B)
//   4: f128_div(A, B)
//   5: softfloat_normRoundPackToF128(A_S, A_EXP - 16, A_HI, A_LO)
//   6: f128_to_extF80(A) -> E_S=0, E_EXP=sw_flags(6b), E_HI=ext80_hi16, E_LO=ext80_lo64
//   7: reduce_trig_arg(expDiff=(int32)A_EXP, zSign=A_S, aSig0=A_HI, aSig1=0)
//      -> E_S=zSign, E_EXP=quadrant(0..3), E_HI=rSig0, E_LO=rSig1
//   8: EvalPoly(A, exp_arr, PA_EXP_N = 16)  (opfile entries 0..15)   [ops poly, polyx]
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cstring>
#include <random>
#define USE_estimateDiv128To64
#include "softfloat.h"
#include "internals.h"
#include "fpu/softfloat-helpers.h"
#include "fpu/fpu_constant.h"
#include "fpu/softfloat-specialize.h"

extern float128_t EvalPoly(float128_t x, const float128_t *arr, int n, softfloat_status_t &status);

static inline float128_t mk_f128_raw(uint64_t hi, uint64_t lo) {
    float128_t z; z.v64 = hi; z.v0 = lo; return z;
}
#define PACK_FLOAT_128(hi, lo) mk_f128_raw(BX_CONST64(hi), BX_CONST64(lo))
#include "fpu_pa_tables.h"          // exp_arr[PA_EXP_N]: the minimax table of F2XM1 (57)

struct Unp128 { int s; uint32_t e; uint64_t hi; uint64_t lo; };

static float128_t pack_f128(const Unp128 &u) {
    float128_t z;
    uint64_t f64 = (u.hi & 0x7FFFFFFFFFFFFFFFULL) >> 15;
    uint64_t f0  = ((u.hi & 0x7FFFULL) << 49) | (u.lo >> 15);
    z.v64 = ((uint64_t)(u.s & 1) << 63) | ((uint64_t)(u.e & 0x7FFF) << 48) | f64;
    z.v0  = f0;
    return z;
}

static Unp128 unpack_f128(float128_t z) {
    Unp128 u;
    u.s = (int)(z.v64 >> 63);
    u.e = (uint32_t)((z.v64 >> 48) & 0x7FFF);
    uint64_t f64 = z.v64 & 0xFFFFFFFFFFFFULL;
    uint64_t imp = (u.e != 0 && u.e != 0x7FFF) ? (1ULL << 48) : 0ULL;
    uint64_t s64 = f64 | imp;
    u.hi = (s64 << 15) | (z.v0 >> 49);
    u.lo = (z.v0 << 15);
    return u;
}

static Unp128 rand_f128(std::mt19937_64 &rng, int mode) {
    Unp128 u = {};
    u.s = rng() & 1;
    uint64_t r = rng();
    if (mode == 0) { // ordinary normal around 0x3FFF
        u.e = 0x3FE0 + (r & 0x3F);
        u.hi = (1ULL << 63) | rng();
        u.lo = rng() & ~0x7FFFULL;
    } else if (mode == 1) { // full normal range (tests overflow/underflow/huge expDiff)
        int k = r % 10;
        if (k == 0) u.e = 1 + (rng() % 200);
        else if (k == 1) u.e = 0x7FFE - (rng() % 200);
        else if (k == 2) { u.e = 0; u.hi = (rng() >> (rng() % 64)) & ~(1ULL<<63); u.lo = rng() & ~0x7FFFULL; return u; }
        else if (k == 3) { u.e = 0; u.hi = 0; u.lo = 0; return u; }
        else u.e = 1 + (rng() % 0x7FFE);
        u.hi = (1ULL << 63) | rng();
        u.lo = rng() & ~0x7FFFULL;
    } else if (mode == 2) { // 81-bit truncated normal (typical Bochs intermediate)
        u.e = 0x3FC0 + (r & 0x7F);
        u.hi = (1ULL << 63) | rng();
        u.lo = rng() & 0xFFFF800000000000ULL;
    } else { // sparse/edge mantissas
        static const uint64_t edge_hi[] = {
            0x8000000000000000ULL, 0x8000000000000001ULL,
            0xFFFFFFFFFFFFFFFFULL, 0xFFFFFFFFFFFFFFFEULL,
            0xC000000000000000ULL, 0xAAAAAAAAAAAAAAAAULL
        };
        static const uint64_t edge_lo[] = {
            0x0000000000000000ULL, 0x0000000000008000ULL,
            0xFFFF800000000000ULL, 0xFFFFFFFFFFFF8000ULL,
            0x8000000000000000ULL
        };
        u.e = (r & 3) == 0 ? (1 + (rng() % 8)) : (0x3FF8 + (rng() & 0xF));
        u.hi = edge_hi[rng() % 6];
        u.lo = edge_lo[rng() % 5];
    }
    return u;
}

// ---- edge-heavy operands for the mul / mulAdd special paths (2026-12-18) ------------------
static int top_bit128(uint64_t hi, uint64_t lo) {
    if (hi) return 127 - __builtin_clzll(hi);
    if (lo) return 63 - __builtin_clzll(lo);
    return -1;
}
// biased working exponent of an operand (subnormal: 1 - leading zeros of the significand)
static int eff_exp(const Unp128 &u) {
    if (u.e) return (int)u.e;
    int t = top_bit128(u.hi, u.lo);
    return t < 0 ? -1000 : 1 - (127 - t);
}
// zero, a subnormal of any magnitude, a tiny / huge / full-range normal; the significand is full
// or sparse (top bit + a few bits, i.e. trailing zeros).  These are the shapes that make
// (P >> d)[127:0] == 0, exact carries / borrows and all zero / subnormal operand combinations.
// lo keeps its low 15 bits zero (binary128 golden).
static Unp128 rand_f128_edge(std::mt19937_64 &rng, int kcls = -1) {
    Unp128 u = {};
    u.s = rng() & 1;
    int k = kcls >= 0 ? kcls : (int)(rng() % 20);         // kcls 0..7: zero or subnormal
    if (k < 2) return u;                                            // +-0
    int t = (k < 8) ? 15 + (int)(rng() % 112) : 127;               // top set bit (subnormal: 15..126; bits < 15 are not binary128)
    unsigned __int128 sig = ((unsigned __int128)1) << t;
    int shape = (int)(rng() % 100);
    if (shape < 40) {
        ;                                                           // a pure power of two
    } else if (shape < 62) {
        uint64_t rhi = rng(), rlo = rng() & ~0x7FFFULL;             // full significand below the top bit
        sig |= (((unsigned __int128)rhi << 64) | rlo) & ((((unsigned __int128)1) << t) - 1);
    } else {
        int nb = (int)(rng() % 7);                                  // 0..6 extra bits at positions >= 15
        for (int j = 0; j < nb; j++) {
            int p = 15 + (int)(rng() % (unsigned)(t > 15 ? t - 15 : 1));
            if (p < t) sig |= ((unsigned __int128)1) << p;
        }
        if (t >= 64 && (rng() % 2)) sig |= ((unsigned __int128)1) << 63;   // .5, .75 style fractions
    }
    u.hi = (uint64_t)(sig >> 64);
    u.lo = (uint64_t)sig;
    if (k >= 8) {
        if (k < 10) u.e = 1 + (uint32_t)(rng() % 8);                // tiny normal
        else if (k < 12) u.e = 0x7FFE - (uint32_t)(rng() % 8);      // huge normal
        else if (k < 14) u.e = 1 + (uint32_t)(rng() % 0x7FFE);      // full range
        else u.e = 0x3FF0 + (uint32_t)(rng() % 32);                 // around 1
    }
    return u;
}

static uint64_t bochs_arg_red(uint64_t aSig0, int Exp, uint64_t *zSig0, uint64_t *zSig1) {
    uint64_t term0, term1, term2, aSig1 = 0;
    shortShift128Left(aSig1, aSig0, Exp, &aSig1, &aSig0);
    uint64_t q = estimateDiv128To64(aSig1, aSig0, FLOAT_PI_HI);
    mul128By64To192(FLOAT_PI_HI, FLOAT_PI_LO, q, &term0, &term1, &term2);
    sub128(aSig1, aSig0, term0, term1, zSig1, zSig0);
    while ((int64_t)(*zSig1) < 0) {
        --q;
        add192(*zSig1, *zSig0, term2, 0, FLOAT_PI_HI, FLOAT_PI_LO, zSig1, zSig0, &term2);
    }
    *zSig1 = term2;
    return q;
}

static int bochs_reduce_trig(int expDiff, int &zSign, uint64_t &aSig0, uint64_t &aSig1) {
    uint64_t term0, term1, q = 0;
    if (expDiff < 0) {
        shortShift128Right(aSig0, 0, 1, &aSig0, &aSig1);
        expDiff = 0;
    }
    if (expDiff > 0) {
        q = bochs_arg_red(aSig0, expDiff, &aSig0, &aSig1);
    } else {
        if (FLOAT_PI_HI <= aSig0) {
            aSig0 -= FLOAT_PI_HI;
            q = 1;
        }
    }
    shortShift128Right(FLOAT_PI_HI, FLOAT_PI_LO, 1, &term0, &term1);
    if (!softfloat_lt128(aSig0, aSig1, term0, term1)) {
        int lt = softfloat_lt128(term0, term1, aSig0, aSig1);
        int eq = softfloat_eq128(aSig0, aSig1, term0, term1);
        if ((eq && (q & 1)) || lt) {
            zSign = !zSign;
            ++q;
        }
        if (lt) sub128(FLOAT_PI_HI, FLOAT_PI_LO, aSig0, aSig1, &aSig0, &aSig1);
    }
    return (int)(q & 3);
}

static void emit(FILE *fp, int op, uint16_t cw, const Unp128 &a, const Unp128 &b, const Unp128 &c, const Unp128 &e) {
    fprintf(fp, "%X %04X %X %08X %016llX %016llX %X %08X %016llX %016llX %X %08X %016llX %016llX %X %08X %016llX %016llX\n",
            op, cw,
            a.s & 1, a.e, (unsigned long long)a.hi, (unsigned long long)a.lo,
            b.s & 1, b.e, (unsigned long long)b.hi, (unsigned long long)b.lo,
            c.s & 1, c.e, (unsigned long long)c.hi, (unsigned long long)c.lo,
            e.s & 1, e.e, (unsigned long long)e.hi, (unsigned long long)e.lo);
}

int main(int argc, char **argv) {
    if (argc < 4) {
        fprintf(stderr, "usage: %s <op_name> <count> <out.hex> [seed]\n", argv[0]);
        return 1;
    }
    const char *opn = argv[1];
    int count = atoi(argv[2]);
    FILE *fp = fopen(argv[3], "w");
    uint64_t seed = (argc > 4) ? strtoull(argv[4], nullptr, 0) : 0x487F128ULL;
    std::mt19937_64 rng(seed);
    Unp128 zero = {0, 0, 0, 0};

    softfloat_status_t st = {};
    st.softfloat_roundingMode = softfloat_round_near_even;
    st.softfloat_exceptionMasks = 0x3F;
    st.extF80_roundingPrecision = 80;

    if (!strcmp(opn, "mul")) {
        for (int i = 0; i < count; i++) {
            Unp128 a = rand_f128(rng, i % 4);
            Unp128 b = rand_f128(rng, (i / 4) % 4);
            st.softfloat_exceptionFlags = 0;
            Unp128 e = unpack_f128(f128_mul(pack_f128(a), pack_f128(b), &st));
            emit(fp, 0, 0x037F, a, b, zero, e);
        }
    } else if (!strcmp(opn, "madd")) {
        for (int i = 0; i < count; i++) {
            int sub = i % 5;
            Unp128 a = rand_f128(rng, i % 4);
            Unp128 b = rand_f128(rng, (i / 4) % 4);
            Unp128 c = rand_f128(rng, (i / 16) % 4);
            if (sub == 0 && a.e > 0 && b.e > 0) {
                // Force near-cancellation with product!
                int ep = (int)a.e + (int)b.e - 0x3FFF;
                if (ep >= 20 && ep <= 0x7FE0) {
                    st.softfloat_exceptionFlags = 0;
                    Unp128 p = unpack_f128(f128_mul(pack_f128(a), pack_f128(b), &st));
                    c = p; c.s ^= 1;
                    int k = rng() % 5;
                    if (k == 0) { /* exact/near-exact cancellation */ c.hi ^= (rng() & 0xFFFFULL); }
                    else if (k == 1) { c.lo ^= (rng() & ~0x7FFFULL); }
                    else if (k == 2) { c.e = p.e + ((rng() % 5) - 2); if (c.e > 0x7FFE) c.e = 0x7FFE; if (c.e > 0) c.hi |= (1ULL << 63); }
                    else if (k == 3) { c.e = p.e + ((rng() & 1) ? 120 : -120); if (c.e > 0x7FFE) c.e = 0x7FFE; if (c.e > 0) c.hi |= (1ULL << 63); }
                    else { /* exact match with truncated p */ }
                }
            } else if (sub == 1 && a.e > 0 && b.e > 0) {
                // Huge exponent difference (+-300)
                int ep = (int)a.e + (int)b.e - 0x3FFF;
                if (ep >= 400 && ep <= 0x7A00) {
                    c.e = ep + ((rng() & 1) ? 300 : -300);
                    c.hi |= (1ULL << 63);
                }
            }
            uint16_t cw = (i % 7 == 0) ? 0x077F : 0x037F; // include RD for +-0 cancellation sign
            st.softfloat_roundingMode = ((cw >> 10) & 3);
            st.softfloat_exceptionFlags = 0;
            Unp128 e = unpack_f128(f128_mulAdd(pack_f128(a), pack_f128(b), pack_f128(c), 0, &st));
            emit(fp, 1, cw, a, b, c, e);
        }
    } else if (!strcmp(opn, "mulx") || !strcmp(opn, "maddx")) {
        int opc = !strcmp(opn, "mulx") ? 0 : 1;
        for (int i = 0; i < count; i++) {
            Unp128 a = rand_f128_edge(rng);
            Unp128 b = rand_f128_edge(rng);
            Unp128 c = rand_f128_edge(rng);
            if (opc == 1) {
                int ep = eff_exp(a) + eff_exp(b) - 0x3FFF;          // biased product exponent
                int mode = (int)(rng() % 10);
                if (mode < 5) {
                    // addend exponent tied to the product: d < 64, 64 <= d < 128, d >= 128, case 1
                    int ec = ep + (int)(rng() % 601) - 300;
                    if ((rng() & 3) == 0) ec = ep + (int)(rng() % 70) - 5;   // cluster around d = 0..64
                    if (ec > 0x7FFE) ec = 0x7FFE;
                    if (ec < 1) c = rand_f128_edge(rng, (int)(rng() % 8));   // below the normal range: zero / subnormal
                    else { c.e = (uint32_t)ec; c.hi |= (1ULL << 63); }      // normal significand
                } else if (mode < 7 && ep >= 20 && ep <= 0x7FE0) {
                    // addend = the rounded product, same or opposite sign (exact / near-exact cancellation)
                    st.softfloat_exceptionFlags = 0;
                    Unp128 p = unpack_f128(f128_mul(pack_f128(a), pack_f128(b), &st));
                    c = p;
                    if (rng() & 1) c.s ^= 1;
                }
            }
            uint16_t cw = (i % 7 == 0) ? 0x077F : 0x037F;
            st.softfloat_roundingMode = ((cw >> 10) & 3);
            st.softfloat_exceptionFlags = 0;
            Unp128 e = unpack_f128(opc ? f128_mulAdd(pack_f128(a), pack_f128(b), pack_f128(c), 0, &st)
                                       : f128_mul(pack_f128(a), pack_f128(b), &st));
            emit(fp, opc, cw, a, b, c, e);
        }
    } else if (!strcmp(opn, "add") || !strcmp(opn, "sub")) {
        int opc = !strcmp(opn, "add") ? 2 : 3;
        for (int i = 0; i < count; i++) {
            Unp128 a = rand_f128(rng, i % 4);
            Unp128 b = rand_f128(rng, (i / 4) % 4);
            if (i % 3 == 0 && a.e > 0) {
                // Force close exponents & cancellation (0..112 bits!)
                b = a;
                b.s = (opc == 3) ? a.s : (a.s ^ 1);
                int cbits = rng() % 115;
                if (cbits == 114) { /* exact equal */ }
                else if (cbits < 64) {
                    uint64_t mask = (cbits == 0) ? 0x7FFFFFFFFFFFFFFFULL : (~0ULL >> cbits);
                    b.hi ^= (rng() & mask);
                    b.lo ^= (rng() & ~0x7FFFULL);
                } else {
                    int lb = cbits - 64;
                    uint64_t mask = (~0ULL >> lb) & ~0x7FFFULL;
                    b.lo ^= (rng() & mask);
                }
            } else if (i % 3 == 1 && a.e > 200 && a.e < 0x7E00) {
                int diff = (int)(rng() % 240) - 120;
                b.e = (uint32_t)((int)a.e + diff);
                b.hi |= (1ULL << 63);
            }
            uint16_t cw = (i % 7 == 0) ? 0x077F : 0x037F;
            st.softfloat_roundingMode = ((cw >> 10) & 3);
            st.softfloat_exceptionFlags = 0;
            float128_t r = (opc == 2) ? f128_add(pack_f128(a), pack_f128(b), &st)
                                      : f128_sub(pack_f128(a), pack_f128(b), &st);
            emit(fp, opc, cw, a, b, zero, unpack_f128(r));
        }
    } else if (!strcmp(opn, "div")) {
        for (int i = 0; i < count; i++) {
            Unp128 a = rand_f128(rng, i % 4);
            Unp128 b = rand_f128(rng, (i / 4) % 4);
            if (b.e == 0 && b.hi == 0 && b.lo == 0) { b.e = 0x3FFF; b.hi = 1ULL << 63; }
            st.softfloat_exceptionFlags = 0;
            Unp128 e = unpack_f128(f128_div(pack_f128(a), pack_f128(b), &st));
            emit(fp, 4, 0x037F, a, b, zero, e);
        }
    } else if (!strcmp(opn, "normpack")) {
        for (int i = 0; i < count; i++) {
            Unp128 a = {};
            a.s = rng() & 1;
            int sh = rng() % 130;
            if (sh >= 128) { a.hi = 0; a.lo = 0; }
            else if (sh >= 64) { a.hi = 0; a.lo = (rng() | (1ULL << 63)) >> (sh - 64); }
            else { a.hi = (rng() | (1ULL << 63)) >> sh; a.lo = rng(); }
            int32_t exp_b = (i % 10 == 0) ? ((int32_t)(rng() % 140) - 70)
                          : (i % 10 == 1) ? (0x7FF0 - (int32_t)(rng() % 40))
                          : (0x3FD0 + (int32_t)(rng() % 64));
            a.e = (uint32_t)(exp_b + 16); // exp_true convention passed to v2 f128_normpack
            st.softfloat_exceptionFlags = 0;
            Unp128 e = unpack_f128(softfloat_normRoundPackToF128(a.s, exp_b, a.hi, a.lo, &st));
            emit(fp, 5, 0x037F, a, zero, zero, e);
        }
    } else if (!strcmp(opn, "to80")) {
        static const uint16_t cws[] = {0x037F, 0x077F, 0x0B7F, 0x0F7F, 0x007F, 0x027F, 0x036F, 0x0377};
        for (int i = 0; i < count; i++) {
            Unp128 a = rand_f128(rng, i % 4);
            // also inject rounding ties at bit 64 of hi/lo!
            if (i % 5 == 0 && a.e > 0) {
                a.lo = (i % 10 == 0) ? 0x8000000000000000ULL : 0x8000000000008000ULL;
            }
            uint16_t cw = cws[i % 8];
            st.softfloat_roundingMode = (cw >> 10) & 3;
            st.softfloat_exceptionMasks = cw & 0x3F;
            st.extF80_roundingPrecision = 80;
            st.softfloat_exceptionFlags = 0;
            extFloat80_t r = f128_to_extF80(pack_f128(a), &st);
            Unp128 e = {0, (uint32_t)(st.softfloat_exceptionFlags & 0x3F), (uint64_t)r.signExp, r.signif};
            emit(fp, 6, cw, a, zero, zero, e);
        }
    } else if (!strcmp(opn, "redtrig")) {
        for (int i = 0; i < count; i++) {
            int expDiff = (i < 64) ? (i - 1) : ((int)(rng() % 64) - 1); // -1 .. 62
            int zSign = rng() & 1;
            uint64_t aSig0 = (1ULL << 63) | rng();
            if (i % 10 == 0 && expDiff == 0) aSig0 = FLOAT_PI_HI + ((int)(rng() % 5) - 2);
            Unp128 a = {zSign, (uint32_t)expDiff, aSig0, 0};
            int zs = zSign;
            uint64_t r0 = aSig0, r1 = 0;
            int quad = bochs_reduce_trig(expDiff, zs, r0, r1);
            Unp128 e = {zs, (uint32_t)quad, r0, r1};
            emit(fp, 7, 0x037F, a, zero, zero, e);
        }
    } else if (!strcmp(opn, "poly")) {
        for (int i = 0; i < count; i++) {
            Unp128 a = {};
            a.s = rng() & 1;
            a.e = 0x3FBE + (rng() % 0x40); // |x| < 1 (exp < 0x3FFF, down to 2^-65)
            a.hi = (1ULL << 63) | rng();
            a.lo = rng() & 0xFFFF800000000000ULL;
            st.softfloat_exceptionFlags = 0;
            float128_t r = EvalPoly(pack_f128(a), exp_arr, PA_EXP_N, st);
            emit(fp, 8, 0x037F, a, zero, zero, unpack_f128(r));
        }
    } else if (!strcmp(opn, "polyx")) {
        // eval_poly path coverage (the fused Horner step and its fallbacks).  The "poly" range
        // |x| < 0.5 never leaves the fused fast path; here |x| reaches 1 and beyond (case 1 of
        // f128_mulAdd, d == 1 with a subtraction, carry out of the 128-bit sum), plus zero and
        // subnormal x (the old loop), 64-bit-only significands and tiny arguments.
        for (int i = 0; i < count; i++) {
            Unp128 a = {};
            int mode = i & 7;
            a.s = rng() & 1;
            if (mode == 0)      a.e = 0x3FF0 + (rng() % 0x10);        // 1 <= |x| < 16
            else if (mode == 1) a.e = 0x3FFC + (rng() % 4);           // 0.25 <= |x| < 1
            else if (mode == 2) a.e = 0x3FFF;                         // 1 <= |x| < 2
            else if (mode == 3) {                                      // zero / subnormal
                a.e = 0;
                if (i % 16 == 3) { a.hi = 0; a.lo = 0; }
                else if (i % 16 == 11) { a.hi = 0; a.lo = rng() & 0xFFFF800000000000ULL; }
                else { a.hi = (rng() >> (1 + rng() % 63)) & ~(1ULL << 63); a.lo = rng() & 0xFFFF800000000000ULL; }
            } else if (mode == 4) a.e = 0x3FBE + (rng() % 0x40);      // the "poly" range, lo = 0
            else if (mode == 5) a.e = 0x3FFF - 1 - (rng() % 70);      // tiny
            else if (mode == 6) {                                      // 0.5 .. 2, significand near 1
                a.e = 0x3FFD + (rng() % 2); a.hi = ~0ULL - (rng() & 0xFFULL); a.lo = ~0ULL;
            } else            a.e = 0x3FFB + (rng() % 5);             // 0.125 .. 4
            if (mode != 3 && mode != 6) {
                a.hi = (1ULL << 63) | rng();
                a.lo = (mode == 4) ? 0 : (rng() & 0xFFFF800000000000ULL);
            }
            st.softfloat_exceptionFlags = 0;
            float128_t r = EvalPoly(pack_f128(a), exp_arr, PA_EXP_N, st);
            emit(fp, 8, 0x037F, a, zero, zero, unpack_f128(r));
        }
    } else {
        fprintf(stderr, "unknown op %s\n", opn);
        return 1;
    }
    fclose(fp);
    return 0;
}
