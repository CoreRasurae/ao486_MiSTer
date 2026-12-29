// exact_driver.cc - D48 acceptance driver: the compiled v2 FPU golden model (the
// overlay sources validation/fpu/harness/bochs_golden/overlay/*.cc with the tables of
// fpu_pa_tables.h) over generated 80-bit inputs; prints "b a result" per line as 16 hex
// digits each (signexp significand); b = y resp. x, a = x resp. y (Bochs argument order).
//
//   exact_driver <f2xm1|fyl2x|fyl2xp1|fpatan> <count> <seed> <rc>   rc: 0 RN, 1 down, 2 up, 3 zero
//
// The inputs are a deterministic mix over the whole domain with extra weight on the
// polynomial paths (see gen_*()).  The output is evaluated against an exact 384-bit
// reference by exact_check.py (run_exact.sh does both).
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "bochs_types.h"
#include "softfloat3e/include/softfloat.h"

floatx80 f2xm1(floatx80 a, softfloat_status_t &status);
floatx80 fyl2x(floatx80 a, floatx80 b, softfloat_status_t &status);
floatx80 fyl2xp1(floatx80 a, floatx80 b, softfloat_status_t &status);
floatx80 fpatan(floatx80 a, floatx80 b, softfloat_status_t &status);

static uint64_t rng_state;
static uint64_t rnd() { rng_state ^= rng_state << 13; rng_state ^= rng_state >> 7; rng_state ^= rng_state << 17; return rng_state; }
static unsigned rnd_below(unsigned n) { return (unsigned)(rnd() % n); }
static int rnd_in(int lo, int hi) { return lo + (int)rnd_below((unsigned)(hi - lo + 1)); }   // inclusive

static floatx80 mk(int sign, int exp, uint64_t sig) { floatx80 r; r.signExp = (Bit16u)((sign << 15) | exp); r.signif = sig; return r; }

static uint64_t sig_random() { return 0x8000000000000000ULL | rnd(); }                       // normal
static uint64_t sig_near_top() { unsigned j = rnd_below(64); return 0xFFFFFFFFFFFFFFFFULL - (rnd() & ((1ULL << j) - 1)); }   // [1, 2), close to 2
static uint64_t sig_near_one() { unsigned j = rnd_below(64); return 0x8000000000000000ULL + (rnd() & ((1ULL << j) - 1)); }   // [1, 2), close to 1
static uint64_t sig_denormal() { return rnd() >> (1 + rnd_below(8)); }

static floatx80 gen_x_f2xm1()
{
    unsigned kind = rnd_below(100);
    if (kind < 45) return mk(rnd_below(2), rnd_in(0x3FFF - 68, 0x3FFE), sig_random());
    if (kind < 65) return mk(rnd_below(2), rnd_in(0x3FFF - 68, 0x3FFE), sig_near_top());
    if (kind < 72) return mk(rnd_below(2), rnd_in(0x3FFF - 68, 0x3FFE), sig_near_one());
    if (kind < 80) return mk(rnd_below(2), rnd_in(0x3F00, 0x3FFF - 69), sig_random());
    if (kind < 85) return mk(rnd_below(2), rnd_in(0x3FFF - 72, 0x3FFF - 64), sig_random());
    if (kind < 90) { unsigned e = rnd_below(3); return mk(rnd_below(2), e ? rnd_in(1, 0x3F00) : 0, e ? sig_random() : sig_denormal()); }
    return mk(rnd_below(2), rnd_in(1, 0x3FFE), sig_random());
}

static floatx80 gen_x_fyl2x()     // positive, finite, non-zero
{
    unsigned kind = rnd_below(100);
    if (kind < 25) return mk(0, rnd_in(1, 0x7FFE), sig_random());
    if (kind < 55) return mk(0, rnd_in(0x3FF0, 0x400F), sig_random());
    if (kind < 65) return mk(0, rnd_in(0x3FF0, 0x400F), sig_near_one());
    if (kind < 75) { unsigned j = 1 + rnd_below(47); return mk(0, rnd_in(0x3FF0, 0x400F), 0xB504F333F9DE6484ULL + (int)(rnd() & ((1ULL << j) - 1)) - (int)(1ULL << (j - 1))); }
    if (kind < 80) return mk(0, 0, sig_denormal());
    if (kind < 90) return mk(0, rnd_in(0x3FFF, 0x3FFF), sig_random());
    return mk(0, rnd_in(0x3FF0, 0x400F), sig_near_top());
}

static floatx80 gen_y()
{
    unsigned kind = rnd_below(100);
    if (kind < 30) return mk(rnd_below(2), rnd_in(1, 0x7FFE), sig_random());
    if (kind < 70) return mk(rnd_below(2), rnd_in(0x3FF0, 0x400F), sig_random());
    if (kind < 78) return mk(rnd_below(2), rnd_in(0x3FF0, 0x400F), sig_near_one());
    if (kind < 83) return mk(rnd_below(2), 0, sig_denormal());
    if (kind < 90) return mk(rnd_below(2), rnd_in(0x3FFF, 0x3FFF), sig_random());
    return mk(rnd_below(2), rnd_in(0x3FF0, 0x400F), sig_near_top());
}

static floatx80 gen_x_fyl2xp1()   // -1 < x < +inf  (x <= -1: the model returns x)
{
    unsigned kind = rnd_below(100), s;
    if (kind < 45) return mk(rnd_below(2), rnd_in(0x3FFF - 70, 0x3FFB), sig_random());
    if (kind < 55) return mk(rnd_below(2), rnd_in(0x3FFF - 70, 0x3FFB), sig_near_top());
    if (kind < 62) return mk(1, rnd_in(0x3FFF - 6, 0x3FFF - 1), sig_near_top());      // close below -1 -> fyl2x(a + 1)
    if (kind < 68) { int e = rnd_in(0x3FFC, 0x401F); return mk(e < 0x3FFF ? rnd_below(2) : 0, e, sig_random()); }   // x > -1
    if (kind < 72) return mk(0, rnd_in(0x4020, 0x7FFE), sig_random());
    if (kind < 77) { s = rnd_below(3); return mk(rnd_below(2), s ? rnd_in(1, 0x3FFF - 71) : 0, s ? sig_random() : sig_denormal()); }
    if (kind < 84) return mk(rnd_below(2), rnd_in(0x3FF8, 0x3FFC), sig_random());
    s = rnd_below(3);
    return mk(0, s ? rnd_in(1, 0x7FFE) : 0, s ? sig_random() : sig_denormal());
}

static void gen_fpatan(floatx80 &y, floatx80 &x)   // Bochs fpatan(a = x, b = y) = atan2(y, x)
{
    unsigned kind = rnd_below(100);
    if (kind < 20) { y = mk(rnd_below(2), rnd_in(1, 0x7FFE), sig_random()); x = mk(rnd_below(2), rnd_in(1, 0x7FFE), sig_random()); return; }
    if (kind < 60) {
        int ey = rnd_in(0x3FE0, 0x4020), ex = ey + (int)rnd_below(97) - 48;
        if (ex < 1) ex = 1; if (ex > 0x7FFE) ex = 0x7FFE;
        y = mk(rnd_below(2), ey, sig_random()); x = mk(rnd_below(2), ex, sig_random()); return;
    }
    if (kind < 72) {   // ratio near the reduction boundaries 1/4, 3/4, 1
        double r = (rnd() & 3) == 0 ? 1.0 : ((rnd() & 1) ? 0.25 : 0.75);
        uint64_t sy = sig_random(), sx;
        unsigned j = 1 + rnd_below(49);
        double rr = (double)sy * r / 9223372036854775808.0;
        sx = (uint64_t)(rr * 9223372036854775808.0) + (int64_t)(rnd() & ((1ULL << j) - 1)) - (int64_t)(1ULL << (j - 1));
        if (sx < 0x8000000000000000ULL) sx = 0x8000000000000000ULL;
        if (sx > 0xFFFFFFFFFFFFFFFFULL) sx = 0xFFFFFFFFFFFFFFFFULL;
        unsigned e = rnd_in(0x3FF0, 0x400F);
        y = mk(rnd_below(2), e, sy); x = mk(rnd_below(2), e, sx); return;
    }
    if (kind < 78) {   // magnitudes equal / almost equal
        unsigned e = rnd_in(1, 0x7FFE); uint64_t s = sig_random();
        y = mk(rnd_below(2), e, s); x = mk(rnd_below(2), e, (rnd() & 7) ? s : sig_random()); return;
    }
    if (kind < 86) {   // denormals on either side
        y = mk(rnd_below(2), 0, sig_denormal()); x = (rnd() & 1) ? mk(rnd_below(2), 0, sig_denormal()) : mk(rnd_below(2), rnd_in(1, 0x7FFE), sig_random()); return;
    }
    y = mk(rnd_below(2), rnd_in(0x3FF0, 0x400F), sig_near_one()); x = mk(rnd_below(2), rnd_in(0x3FF0, 0x400F), sig_random());
}

int main(int argc, char **argv)
{
    if (argc < 5) { fprintf(stderr, "usage: exact_driver <op> <count> <seed> <rc>\n"); return 1; }
    const char *op = argv[1];
    long count = atol(argv[2]);
    rng_state = strtoull(argv[3], 0, 10) * 2862933555777941757ULL + 3037000493ULL;
    for (int i = 0; i < 8; i++) rnd();
    int rc = atoi(argv[4]);

    softfloat_status_t st = {};
    st.softfloat_roundingMode = (uint8_t)rc;
    st.softfloat_exceptionMasks = 0x3F;
    st.extF80_roundingPrecision = 80;

    for (long i = 0; i < count; i++) {
        floatx80 a, b, r;
        if (!strcmp(op, "f2xm1")) { a = gen_x_f2xm1(); r = f2xm1(a, st); }
        else if (!strcmp(op, "fyl2x")) { a = gen_x_fyl2x(); b = gen_y(); r = fyl2x(a, b, st); }
        else if (!strcmp(op, "fyl2xp1")) { a = gen_x_fyl2xp1(); b = gen_y(); r = fyl2xp1(a, b, st); }
        else if (!strcmp(op, "fpatan")) { gen_fpatan(a, b); r = fpatan(a, b, st); }
        else { fprintf(stderr, "bad op\n"); return 1; }
        printf("%04X%016llX %04X%016llX %04X%016llX\n",
               b.signExp & 0xFFFF, (unsigned long long)b.signif,
               a.signExp & 0xFFFF, (unsigned long long)a.signif,
               r.signExp & 0xFFFF, (unsigned long long)r.signif);
    }
    return 0;
}
