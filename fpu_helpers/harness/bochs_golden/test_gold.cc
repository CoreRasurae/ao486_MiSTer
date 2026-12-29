#include <stdio.h>
#include "bochs_types.h"
#include "softfloat3e/include/softfloat.h"

floatx80 f2xm1(floatx80 a, softfloat_status_t &status);
floatx80 fyl2x(floatx80 a, floatx80 b, softfloat_status_t &status);
floatx80 fpatan(floatx80 a, floatx80 b, softfloat_status_t &status);
int fsincos(floatx80 a, floatx80 *sin_a, floatx80 *cos_a, softfloat_status_t &status);

static floatx80 mk80(int s, int e, Bit64u sig) { floatx80 r; r.signExp = (s<<15)|e; r.signif = sig; return r; }
static void pr(const char *n, floatx80 v) { printf("%-10s = %04X%016llX\n", n, v.signExp & 0xFFFF, (unsigned long long)v.signif); }

int main() {
    softfloat_status_t st = {};
    st.softfloat_roundingMode = softfloat_round_near_even;
    st.softfloat_exceptionMasks = 0x3F;
    st.extF80_roundingPrecision = 80;

    floatx80 one = mk80(0, 0x3fff, 0x8000000000000000ULL);
    floatx80 two = mk80(0, 0x4000, 0x8000000000000000ULL);
    floatx80 pi4 = mk80(0, 0x3ffe, 0xC90FDAA22168C235ULL);
    floatx80 s, c;

    pr("f2xm1(1)", f2xm1(one, st));       printf("  flags=%02X (expect 1.0 = 3FFF_8000000000000000, since 2^1-1 = 1)\n", st.softfloat_exceptionFlags);
    st.softfloat_exceptionFlags = 0;
    pr("fyl2x(2,1)", fyl2x(two, one, st)); printf("  flags=%02X (expect 1.0 = 3FFF_8000000000000000)\n", st.softfloat_exceptionFlags);
    st.softfloat_exceptionFlags = 0;
    pr("fpatan(1,1)", fpatan(one, one, st)); printf("  flags=%02X (expect pi/4 = 3FFE_C90FDAA22168C234..)\n", st.softfloat_exceptionFlags);
    st.softfloat_exceptionFlags = 0;
    int inc = fsincos(pi4, &s, &c, st);
    printf("fsincos(pi/4): incomplete=%d flags=%02X\n", inc, st.softfloat_exceptionFlags);
    pr("  sin", s); pr("  cos", c);
    return 0;
}
