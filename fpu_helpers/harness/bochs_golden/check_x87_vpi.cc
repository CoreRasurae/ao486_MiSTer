// ============================================================================
// check_x87_vpi.cc - VPI golden-model checker for the 80487 FPU testbenches
//
// Provides the system function (step 9 form, 12 arguments):
//
//     integer check_x87_op(fop, opa, opb, cw, st0, st1, sw, res,
//                          sw_pre, tw_pre, tw_post, src);
//
// Arguments (Verilog vectors, parsed as unsigned bit strings):
//     fop     [10:0]  11-bit x87 opcode {ESC[2:0], modrm[7:0]} (mod bits as encoded)
//     opa     [79:0]  operand A = the memory operand of a memory form, and the
//                      value the testbench wrote into ST(0) before the command
//     opb     [79:0]  operand B = the value written into ST(1)
//     cw      [15:0]  control word the DUT received
//     st0     [79:0]  DUT ST(0) after the op (relative to the post-op TOP)
//     st1     [79:0]  DUT ST(1) after the op
//     sw      [15:0]  DUT status word after the op
//     res     [79:0]  DUT result port after the op
//     sw_pre  [15:0]  status word before the command (TOP)
//     tw_pre  [15:0]  tag word before the command
//     tw_post [15:0]  tag word after the op
//     src     [79:0]  ST(rm) before the command (register forms)
//
// With only the first 7 arguments the check is the legacy one of steps 7-8
// (values and flags of the 13 non-transcendental / transcendental FOPs).
// The testbench calls the function only for the opcodes the model knows
// (is_model_fop in tb_trace.v = the decode table of model() below).
//
// Returns 0 on match; bit0 = value / stack mismatch, bit1 = status mismatch,
// bit2 = fop not modelled.
//
// The reference is the compiled Bochs x87 engine (libx87gold.a) with the
// instruction semantics of Bochs cpu/fpu/*.cc and the 80387 PRM:
//
//   * an instruction writes its destination, pops or pushes iff it raised no
//     unmasked invalid, zero-divide, overflow or underflow exception (80387
//     PRM 3.2.2 / 3.2.3 / 3.2.5: "the operands remain unaltered"; an unmasked
//     precision or denormal exception does not suppress anything);
//   * a store to memory with an unmasked exception stores nothing and does
//     not pop - the value on the result port is then the masked response
//     (v2 convention; the CPU must not write it);
//   * unmasked underflow is flagged whenever the result is tiny, inexact or
//     not (softfloat); an unmasked overflow of a result to the stack also
//     flags the precision exception (80387 PRM Appendix C);
//   * FSCALE double underflow follows the manual (D38), not the Bochs
//     roundPack artefact;
//   * C1 is compared only for FXAM and FPREM / FPREM1.
//
// NaN results are compared NaN-lenient.  The tag word is compared as
// empty / non-empty per register (Bochs tags every written register valid).
//
// Build: see scripts/bochs_golden/build_gold.sh
// ============================================================================
#include <stdio.h>
#include <string.h>
#include <vpi_user.h>

#include "bochs_types.h"
#include "softfloat3e/include/softfloat.h"
#include "fpu/fpu_trans.h"

static const int SW_IE = 0x0001, SW_DE = 0x0002, SW_ZE = 0x0004, SW_OE = 0x0008,
                 SW_UE = 0x0010, SW_PE = 0x0020, SW_ES = 0x0080,
                 SW_C0 = 0x0100, SW_C1 = 0x0200, SW_C2 = 0x0400, SW_C3 = 0x4000;

static const int TAG_EMPTY = 3;

struct WideBits {
    uint64_t hi, lo;
    int has_x;
};

static WideBits get_arg(vpiHandle arg)
{
    WideBits w = { 0, 0, 0 };
    s_vpi_value v;
    v.format = vpiBinStrVal;
    vpi_get_value(arg, &v);
    if (v.format == vpiBinStrVal && v.value.str) {
        for (const char *p = v.value.str; *p; p++) {
            w.hi = (w.hi << 1) | (w.lo >> 63);
            w.lo <<= 1;
            if (*p == '1') w.lo |= 1;
            else if (*p != '0') w.has_x = 1;
        }
    } else {
        w.has_x = 1;
    }
    return w;
}

static floatx80 to_f80(const WideBits &w)
{
    floatx80 r;
    r.signExp = (uint16_t) w.hi;
    r.signif = w.lo;
    return r;
}

static floatx80 from_u64(uint64_t u)
{
    floatx80 r = { 0, u };
    return r;
}

static bool is_nan80(const floatx80 &v)
{
    return ((v.signExp & 0x7FFF) == 0x7FFF) && ((v.signif >> 63) == 1) &&
           (v.signif != 0x8000000000000000ULL);
}

static bool is_snan80(const floatx80 &v)
{
    return is_nan80(v) && !((v.signif >> 62) & 1);
}

static bool is_unsupported(const floatx80 &v)
{
    return ((v.signExp & 0x7FFF) != 0) && !((v.signif >> 63) & 1);
}

static bool eq80(const floatx80 &a, const floatx80 &b)
{
    if (is_nan80(a) && is_nan80(b)) return true;
    return a.signExp == b.signExp && a.signif == b.signif;
}

static void f80_str(char *s, const WideBits &w)
{
    if (w.has_x) { sprintf(s, "xxxx%016llX", (unsigned long long) w.lo); return; }
    sprintf(s, "%04X%016llX", (unsigned)(w.hi & 0xFFFF), (unsigned long long) w.lo);
}

static void fx_str(char *s, const floatx80 &v)
{
    sprintf(s, "%04X%016llX", (unsigned)(v.signExp & 0xFFFF), (unsigned long long) v.signif);
}

// Bochs i387cw_to_softfloat_status_word
static void cw_to_status(Bit16u cw, softfloat_status_t &st)
{
    switch (cw & 0x0300) {
        case 0x0000: st.extF80_roundingPrecision = 32; break;
        case 0x0200: st.extF80_roundingPrecision = 64; break;
        default:     st.extF80_roundingPrecision = 80; break;
    }
    st.softfloat_roundingMode = (cw >> 10) & 3;
    st.softfloat_flush_underflow_to_zero = 0;
    st.softfloat_suppressException = 0;
    st.softfloat_exceptionMasks = cw & 0x3F;
    st.softfloat_denormals_are_zeros = 0;
    st.softfloat_exceptionFlags = 0;
}

static const floatx80 DEFAULT_NAN = { 0xFFFF, 0xC000000000000000ULL };

static int cc_cmp(int rc)                 // Bochs status_word_flags_fpu_compare
{
    switch (rc) {
        case softfloat_relation_unordered: return SW_C0 | SW_C2 | SW_C3;
        case softfloat_relation_greater:   return 0;
        case softfloat_relation_less:      return SW_C0;
        default:                           return SW_C3;
    }
}

static void fx_scale(floatx80 a, floatx80 b, floatx80 &r, softfloat_status_t &st)
{
    r = extF80_scale(a, b, &st);
    // Intel 80387 PRM 3.2.5: FSCALE double underflow (D38); Bochs 3.1
    // s_roundPackToExtF80.cc lacks the second check
    if ((st.softfloat_exceptionFlags & softfloat_flag_underflow) &&
        !(st.softfloat_exceptionMasks & softfloat_flag_underflow)) {
        int ea = a.signExp & 0x7FFF, eb = b.signExp & 0x7FFF;
        bool cand = (ea != 0x7FFF) && (eb >= 0x3FFF) && (eb <= 0x400E) && (b.signExp & 0x8000);
        if (cand && (ea == 0)) {
            if (!a.signif) cand = false;
            else ea = 1 - __builtin_clzll(a.signif);
        }
        if (cand) {
            long long scale = (long long) (b.signif >> (0x403E - eb));
            if (ea - scale + 0x6000 <= 0) {
                r.signExp = a.signExp & 0x8000;
                r.signif = 0;
                st.softfloat_exceptionFlags |= softfloat_flag_inexact;
            }
        }
    }
}

// ---------------------------------------------------------------------------
// the model of one instruction
// ---------------------------------------------------------------------------
struct Model {
    int flags;              // exception flags (IE..PE) | SW_SF for a stack fault
    bool has_cc;            // the instruction sets the condition codes
    bool cc_if_written;     // ... only when the result is written (FPREM)
    int cc;
    int push, pop;          // stack effects
    floatx80 pushed;
    int wr;                 // ST index written (pre-op frame), -1 = none
    floatx80 wrv;
    bool has_res;
    floatx80 res;
    bool is_store;          // memory store (FST(P) m32/m64, FIST(P)): unmasked OE/UE suppress pop & PE
    bool is_fldm;           // FLD m32/m64: unmasked DE does NOT suppress push (Intel SDM FLD / Bochs)
};

enum { M_OK, M_TRANS, M_NONE };

typedef floatx80 (*binop_t)(extFloat80_t, extFloat80_t, softfloat_status_t *);

// Bochs FPU_handle_NaN(floatx80 a, int aIsNaN, float32 / float64 b, ...): the
// NaN rules of the real memory forms (both operands are extF80 here: the
// memory operand was converted like FLD, which raises IE for an sNaN)
static void handle_nan(floatx80 a, floatx80 b, floatx80 &r, softfloat_status_t &st)
{
    bool aN = is_nan80(a), bN = is_nan80(b), aSig = is_snan80(a), bSig = is_snan80(b);
    if (aSig | bSig) st.softfloat_exceptionFlags |= softfloat_flag_invalid;
    a = softfloat_propagateNaNExtF80UI(a.signExp, a.signif, 0, 0, &st);
    if (aN & !bN) { r = a; return; }
    b = softfloat_propagateNaNExtF80UI(b.signExp, b.signif, 0, 0, &st);
    if (aSig) {
        if (bSig) goto larger;
        r = bN ? b : a;
    } else if (aN) {
        if (bSig) { r = a; }
        else {
        larger:
            if (a.signif < b.signif) r = b;
            else if (b.signif < a.signif) r = a;
            else r = (a.signExp < b.signExp) ? a : b;
        }
    } else {
        r = b;
    }
}

// x87 adjustments of the softfloat flags:
//   to_mem : a store - an unmasked overflow / underflow is not reported as
//            inexact (Bochs FPU_exception(is_store = 1))
//   stack  : a result to the stack - an unmasked overflow also flags precision
//            (80387 PRM Appendix C)
static void x87_flags(int &flags, int masks, bool to_mem, bool is_fldm)
{
    flags &= 0x3F;
    if (flags & SW_IE) { flags &= SW_IE; return; }
    if (flags & SW_ZE) { flags &= SW_ZE; return; }
    int unm = flags & ~masks;
    if (!is_fldm && (unm & SW_DE)) { flags &= SW_DE; return; }
    if (to_mem && (unm & (SW_OE | SW_UE))) flags &= ~SW_PE;
}

static int g_tw_pre, g_top_pre;
static bool empty_st(int i) { return ((g_tw_pre >> (2 * ((g_top_pre + i) & 7))) & 3) == TAG_EMPTY; }

// compares with an empty operand register: stack underflow - IE + SF + C1 = 0,
// the codes "unordered", the pop only with IE masked (Bochs FCOM_STi ...).
// v2 implements the stack fault for the compare instructions only; the model
// follows v2 here (the arithmetic instructions do not check the tags yet).
static bool cmp_stack_fault(int i, int pop, Model &m)
{
    if (!empty_st(0) && !empty_st(i)) return false;
    m.flags = SW_IE | 0x40;
    m.has_cc = true; m.cc = SW_C0 | SW_C2 | SW_C3;
    m.pop = pop;
    return true;
}

static int model(Bit16u fop, const floatx80 &opa, const floatx80 &opb, const floatx80 &src,
                 Bit16u cw, Model &m, int tw_pre, int top_pre)
{
    memset(&m, 0, sizeof(m));
    m.wr = -1;
    g_tw_pre = tw_pre; g_top_pre = top_pre;
    int esc = (fop >> 8) & 7, mod = (fop >> 6) & 3, reg = (fop >> 3) & 7, rm = fop & 7;
    bool mem = (mod != 3);
    softfloat_status_t st;
    cw_to_status(cw, st);
    floatx80 a = opa, b = opb, r = DEFAULT_NAN;     // ST(0), ST(1)
    int dst = 0, pop = 0;                           // destination (pre-op frame), pops
    binop_t op = 0;

    // ---- register forms of the add / multiply / divide families ----
    if (!mem && (esc == 0 || esc == 4 || (esc == 6 && reg != 2 && reg != 3)) &&
        !(esc == 4 && (reg == 2 || reg == 3))) {
        if (esc == 0 && reg == 2) {                                  // FCOM ST(i)
            if (cmp_stack_fault(rm, 0, m)) return M_OK;
            m.has_cc = true; m.cc = cc_cmp(extF80_compare(a, src, 0, &st));
            m.flags = st.softfloat_exceptionFlags;
            return M_OK;
        }
        if (esc == 0 && reg == 3) {                                  // FCOMP ST(i)
            if (cmp_stack_fault(rm, 1, m)) return M_OK;
            m.has_cc = true; m.cc = cc_cmp(extF80_compare(a, src, 0, &st));
            m.pop = 1;
            m.flags = st.softfloat_exceptionFlags;
            return M_OK;
        }
        b = src;                                                     // a = ST(0), b = ST(i) for D8 / DC / DE
        if (esc == 6) { dst = rm; pop = 1; }                         // DE: ST(i) <- ..., pop
        else if (esc == 4) { dst = rm; }                             // DC: ST(i) <- ...
        switch (reg) {
            case 0: op = extF80_add; break;
            case 1: op = extF80_mul; break;
            case 4: op = extF80_sub; break;
            case 6: op = extF80_div; break;
            case 5: op = extF80_sub; { floatx80 t = a; a = b; b = t; } break;
            case 7: op = extF80_div; { floatx80 t = a; a = b; b = t; } break;
            default: return M_NONE;
        }
        r = op(a, b, &st);
        m.wr = dst; m.wrv = r; m.pop = pop;
        m.flags = st.softfloat_exceptionFlags;
        x87_flags(m.flags, cw, false, false);
        return M_OK;
    }

    // ---- compares with ST(i), two-result pops ----
    if (!mem && esc == 6 && fop == 0x6D9) {                          // DE D9 FCOMPP
        if (cmp_stack_fault(1, 2, m)) return M_OK;
        m.has_cc = true; m.cc = cc_cmp(extF80_compare(a, b, 0, &st));
        m.pop = 2;
        m.flags = st.softfloat_exceptionFlags;
        return M_OK;
    }
    if (!mem && esc == 2 && fop == 0x2E9) {                          // DA E9 FUCOMPP
        if (cmp_stack_fault(1, 2, m)) return M_OK;
        m.has_cc = true; m.cc = cc_cmp(extF80_compare(a, b, 1, &st));
        m.pop = 2;
        m.flags = st.softfloat_exceptionFlags;
        return M_OK;
    }
    if (!mem && esc == 5 && (reg == 4 || reg == 5)) {                // FUCOM / FUCOMP ST(i)
        if (cmp_stack_fault(rm, (reg == 5) ? 1 : 0, m)) return M_OK;
        m.has_cc = true; m.cc = cc_cmp(extF80_compare(a, src, 1, &st));
        m.pop = (reg == 5) ? 1 : 0;
        m.flags = st.softfloat_exceptionFlags;
        return M_OK;
    }
    if (!mem && esc == 5 && (reg == 2 || reg == 3)) {                // FST / FSTP ST(i)
        m.wr = rm; m.wrv = a; m.pop = (reg == 3) ? 1 : 0;
        m.has_res = true; m.res = a;
        return M_OK;
    }

    // ---- D9 register forms ----
    if (!mem && esc == 1 && reg == 0) {                              // FLD ST(i)
        m.push = 1; m.pushed = src;
        m.has_res = true; m.res = src;
        return M_OK;
    }
    if (!mem && esc == 1 && reg == 1) {                              // FXCH ST(i)
        m.wr = 0; m.wrv = src;
        return M_OK;
    }
    if (!mem && esc == 1 && reg == 5 && rm <= 6) {                   // FLD1 .. FLDZ (D9 E8..EE)
        static const floatx80 k[7] = {
            { 0x3FFF, 0x8000000000000000ULL }, { 0x4000, 0xD49A784BCD1B8AFEULL },
            { 0x3FFF, 0xB8AA3B295C17F0BCULL }, { 0x4000, 0xC90FDAA22168C235ULL },
            { 0x3FFD, 0x9A209A84FBCFF799ULL }, { 0x3FFE, 0xB17217F7D1CF79ACULL },
            { 0x0000, 0x0000000000000000ULL } };
        m.push = 1; m.pushed = k[rm];
        m.has_res = true; m.res = k[rm];
        return M_OK;
    }

    // ---- unary D9 Exxx / Fxxx ----
    if (!mem && esc == 1) {
        switch (fop) {
            case 0x1E0: r = a; r.signExp ^= 0x8000; m.wr = 0; m.wrv = r; return M_OK;     // FCHS
            case 0x1E1: r = a; r.signExp &= 0x7FFF; m.wr = 0; m.wrv = r; return M_OK;     // FABS
            case 0x1E4: {                                                               // FTST
                floatx80 z = { 0x0000, 0 };
                m.has_cc = true; m.cc = cc_cmp(extF80_compare(a, z, 0, &st));
                m.flags = st.softfloat_exceptionFlags;
                return M_OK;
            }
            case 0x1E5: {                                                               // FXAM (80387 PRM Table 4-8)
                int sgn = (a.signExp & 0x8000) ? SW_C1 : 0;
                if ((a.signExp & 0x7FFF) != 0 && !((a.signif >> 63) & 1)) m.cc = 0;
                else if ((a.signExp & 0x7FFF) == 0x7FFF)
                    m.cc = (a.signif == 0x8000000000000000ULL) ? (SW_C2 | SW_C0) : SW_C0;
                else if (a.signif == 0) m.cc = SW_C3;
                else if ((a.signExp & 0x7FFF) == 0) m.cc = SW_C3 | SW_C2;
                else m.cc = SW_C2;
                m.has_cc = true; m.cc |= sgn;
                return M_OK;
            }
            case 0x1FA: r = extF80_sqrt(a, &st); break;                                 // FSQRT
            case 0x1FC: r = extF80_roundToInt(a, st.softfloat_roundingMode, true, &st); break;
            case 0x1FD: fx_scale(a, b, r, st); break;                                   // FSCALE
            case 0x1F4: {                                                               // FXTRACT
                floatx80 x = a;
                floatx80 e = extF80_extract(&x, &st);
                m.wr = 0; m.wrv = e; m.push = 1; m.pushed = x;
                m.has_res = true; m.res = e;
                m.flags = st.softfloat_exceptionFlags;
                x87_flags(m.flags, cw, false, false);
                return M_OK;
            }
            case 0x1F8: case 0x1F5: {                                                   // FPREM / FPREM1
                Bit64u q = 0;
                int rc = (fop == 0x1F8) ? floatx80_remainder(a, b, r, q, &st)
                                       : floatx80_ieee754_remainder(a, b, r, q, &st);
                m.flags = st.softfloat_exceptionFlags;
                m.wr = 0; m.wrv = r;
                if (rc > 0) { m.has_cc = true; m.cc_if_written = true; m.cc = SW_C2; }
                else if (rc == 0) {
                    m.has_cc = true; m.cc_if_written = true;
                    m.cc = ((q & 4) ? SW_C0 : 0) | ((q & 2) ? SW_C3 : 0) | ((q & 1) ? SW_C1 : 0);
                }
                x87_flags(m.flags, cw, false, false);
                return M_OK;
            }
            // ---- the 8 transcendentals (Step 12, Bochs fpu_trans.cc: PC forced to 80) ----
            case 0x1F0: {                                                               // F2XM1
                st.extF80_roundingPrecision = 80;
                r = f2xm1(a, st);
                break;
            }
            case 0x1F1: {                                                               // FYL2X
                st.extF80_roundingPrecision = 80;
                r = fyl2x(a, b, st);
                m.wr = 1; m.wrv = r; m.pop = 1;
                m.flags = st.softfloat_exceptionFlags;
                x87_flags(m.flags, cw, false, false);
                return M_OK;
            }
            case 0x1F9: {                                                               // FYL2XP1
                st.extF80_roundingPrecision = 80;
                r = fyl2xp1(a, b, st);
                m.wr = 1; m.wrv = r; m.pop = 1;
                m.flags = st.softfloat_exceptionFlags;
                x87_flags(m.flags, cw, false, false);
                return M_OK;
            }
            case 0x1F3: {                                                               // FPATAN
                st.extF80_roundingPrecision = 80;
                r = fpatan(a, b, st);
                m.wr = 1; m.wrv = r; m.pop = 1;
                m.flags = st.softfloat_exceptionFlags;
                x87_flags(m.flags, cw, false, false);
                return M_OK;
            }
            case 0x1FE: case 0x1FF: {                                                   // FSIN / FCOS
                st.extF80_roundingPrecision = 80;
                floatx80 y = a;
                int rc = (fop == 0x1FE) ? fsin(y, st) : fcos(y, st);
                m.has_cc = true; m.cc = (rc == -1) ? SW_C2 : 0;
                if (rc != -1) { m.wr = 0; m.wrv = y; }
                m.flags = st.softfloat_exceptionFlags;
                x87_flags(m.flags, cw, false, false);
                return M_OK;
            }
            case 0x1FB: {                                                               // FSINCOS (ST1=sin, ST0=cos)
                st.extF80_roundingPrecision = 80;
                floatx80 s, c;
                int rc = fsincos(a, &s, &c, st);
                m.has_cc = true; m.cc = (rc == -1) ? SW_C2 : 0;
                if (rc != -1) { m.wr = 0; m.wrv = s; m.push = 1; m.pushed = c; }
                m.flags = st.softfloat_exceptionFlags;
                x87_flags(m.flags, cw, false, false);
                return M_OK;
            }
            case 0x1F2: {                                                               // FPTAN (ST1=tan, ST0=1.0 or NaN)
                st.extF80_roundingPrecision = 80;
                floatx80 y = a;
                int rc = ftan(y, st);
                m.has_cc = true; m.cc = (rc == -1) ? SW_C2 : 0;
                if (rc != -1) {
                    floatx80 one = { 0x3FFF, 0x8000000000000000ULL };
                    m.wr = 0; m.wrv = y; m.push = 1;
                    m.pushed = is_nan80(y) ? y : one;
                }
                m.flags = st.softfloat_exceptionFlags;
                x87_flags(m.flags, cw, false, false);
                return M_OK;
            }
            default: return M_NONE;
        }
        m.wr = 0; m.wrv = r;
        m.flags = st.softfloat_exceptionFlags;
        x87_flags(m.flags, cw, false, false);
        return M_OK;
    }

    // ---- memory forms ----
    if (mem && (esc == 0 || esc == 4)) {                              // D8 / DC m32 / m64 real
        floatx80 c = (esc == 0) ? f32_to_extF80((Bit32u) (opa.signif & 0xFFFFFFFFULL), &st)
                                : f64_to_extF80((Bit64u) opa.signif, &st);
        if (reg == 2 || reg == 3) {                                   // FCOM / FCOMP
            if (cmp_stack_fault(0, (reg == 3) ? 1 : 0, m)) return M_OK;
            int rc;
            if (is_nan80(a) || is_unsupported(a) || is_nan80(c)) {
                rc = softfloat_relation_unordered;
                st.softfloat_exceptionFlags |= softfloat_flag_invalid;
            } else {
                rc = extF80_compare(a, c, 0, &st);
            }
            m.has_cc = true; m.cc = cc_cmp(rc);
            m.pop = (reg == 3) ? 1 : 0;
            m.flags = st.softfloat_exceptionFlags;
            x87_flags(m.flags, cw, false, false);
            return M_OK;
        }
        if (is_unsupported(a)) {
            st.softfloat_exceptionFlags |= softfloat_flag_invalid;
            r = DEFAULT_NAN;
        } else if (is_nan80(a) || is_nan80(c)) {
            handle_nan(a, c, r, st);
        } else {
            switch (reg) {
                case 0: r = extF80_add(a, c, &st); break;
                case 1: r = extF80_mul(a, c, &st); break;
                case 4: r = extF80_sub(a, c, &st); break;
                case 5: r = extF80_sub(c, a, &st); break;
                case 6: r = extF80_div(a, c, &st); break;
                default: r = extF80_div(c, a, &st); break;
            }
        }
        m.wr = 0; m.wrv = r;
        m.flags = st.softfloat_exceptionFlags;
        x87_flags(m.flags, cw, false, false);
        return M_OK;
    }
    if (mem && (esc == 2 || esc == 6)) {                              // DA / DE integer memory forms
        floatx80 c = (esc == 2) ? i32_to_extF80((Bit32s) (Bit32u) (opa.signif & 0xFFFFFFFFULL))
                                : i32_to_extF80((Bit32s) (Bit16s) (Bit16u) (opa.signif & 0xFFFF));
        if (reg == 2 || reg == 3) {                                   // FICOM / FICOMP
            if (cmp_stack_fault(0, (reg == 3) ? 1 : 0, m)) return M_OK;
            m.has_cc = true; m.cc = cc_cmp(extF80_compare(a, c, 0, &st));
            m.pop = (reg == 3) ? 1 : 0;
            m.flags = st.softfloat_exceptionFlags;
            x87_flags(m.flags, cw, false, false);
            return M_OK;
        }
        switch (reg) {
            case 0: r = extF80_add(a, c, &st); break;
            case 1: r = extF80_mul(a, c, &st); break;
            case 4: r = extF80_sub(a, c, &st); break;
            case 5: r = extF80_sub(c, a, &st); break;
            case 6: r = extF80_div(a, c, &st); break;
            default: r = extF80_div(c, a, &st); break;
        }
        m.wr = 0; m.wrv = r;
        m.flags = st.softfloat_exceptionFlags;
        x87_flags(m.flags, cw, false, false);
        return M_OK;
    }
    if (mem && esc == 1 && reg == 0) {                                // FLD m32
        r = f32_to_extF80((Bit32u) (opa.signif & 0xFFFFFFFFULL), &st);
        m.push = 1; m.pushed = r; m.is_fldm = true;
        m.has_res = true; m.res = r;
        m.flags = st.softfloat_exceptionFlags;
        x87_flags(m.flags, cw, false, true);
        return M_OK;
    }
    if (mem && esc == 5 && reg == 0) {                                // FLD m64
        r = f64_to_extF80((Bit64u) opa.signif, &st);
        m.push = 1; m.pushed = r; m.is_fldm = true;
        m.has_res = true; m.res = r;
        m.flags = st.softfloat_exceptionFlags;
        x87_flags(m.flags, cw, false, true);
        return M_OK;
    }
    if (mem && esc == 3 && reg == 5) {                                // FLD m80
        m.push = 1; m.pushed = opa;
        m.has_res = true; m.res = opa;
        return M_OK;
    }
    if (mem && esc == 3 && reg == 7) {                                // FSTP m80
        m.pop = 1;
        m.has_res = true; m.res = a;
        return M_OK;
    }
    if (mem && ((esc == 3 && reg == 0) || (esc == 7 && (reg == 0 || reg == 5)))) {   // FILD
        r = (esc == 3) ? i32_to_extF80((Bit32s) (Bit32u) (opa.signif & 0xFFFFFFFFULL))
            : (reg == 0) ? i32_to_extF80((Bit32s) (Bit16s) (Bit16u) (opa.signif & 0xFFFF))
                         : i64_to_extF80((Bit64s) opa.signif);
        m.push = 1; m.pushed = r;
        m.has_res = true; m.res = r;
        return M_OK;
    }
    if (mem && (esc == 1 || esc == 5) && (reg == 2 || reg == 3)) {    // FST / FSTP m32 / m64
        // Compute with masked masks for the result value when UM=0 (Bochs s_roundPackToF32/64
        // adds +192/+1536 and wraps the sign bit on deep unmasked underflow, which fpu_load_store.cc
        // discards; v2 places the clean masked IEEE result on the result port).
        softfloat_status_t st_m = st;
        st_m.softfloat_exceptionMasks = 0x3F;
        uint64_t u_raw = (esc == 1) ? (uint64_t) extF80_to_f32(a, &st) : extF80_to_f64(a, &st);
        uint64_t u_msk = (esc == 1) ? (uint64_t) extF80_to_f32(a, &st_m) : extF80_to_f64(a, &st_m);
        int fl = st.softfloat_exceptionFlags & 0x3F;
        bool unm_ue = (fl & ~cw & SW_UE) != 0;
        m.pop = (reg == 3) ? 1 : 0; m.is_store = true;
        m.has_res = true; m.res = from_u64(unm_ue ? u_msk : u_raw);
        m.flags = fl;
        x87_flags(m.flags, cw, true, false);
        return M_OK;
    }
    if (mem && ((esc == 3 && (reg == 2 || reg == 3)) ||
                (esc == 7 && (reg == 2 || reg == 3 || reg == 7)))) {  // FIST / FISTP
        uint64_t u;
        if (esc == 7 && reg == 7) u = (uint64_t) extF80_to_i64(a, st.softfloat_roundingMode, true, &st);
        else if (esc == 7)      u = (uint16_t) extF80_to_i16(a, &st);
        else                    u = (uint32_t) extF80_to_i32(a, st.softfloat_roundingMode, true, &st);
        m.pop = (reg == 3 || reg == 7) ? 1 : 0; m.is_store = true;
        m.has_res = true; m.res = from_u64(u);
        m.flags = st.softfloat_exceptionFlags;
        x87_flags(m.flags, cw, true, false);
        return M_OK;
    }
    if (mem && esc == 7 && reg == 4) {                                // FBLD m80dec (DF /4)
        uint64_t lo = opa.signif;
        uint16_t hi = opa.signExp;
        int64_t val = 0, scale = 1;
        for (int k = 0; k < 16; k++) { val += (int64_t)(lo & 0xF) * scale; lo >>= 4; scale *= 10; }
        val += (int64_t)(hi & 0xF) * scale;
        val += (int64_t)((hi >> 4) & 0xF) * scale * 10;
        r = i64_to_extF80(val);
        if (hi & 0x8000) r.signExp ^= 0x8000;                         // preserve -0 (Bochs fpu_load_store.cc:265)
        m.push = 1; m.pushed = r;
        m.has_res = true; m.res = r;
        return M_OK;
    }
    if (mem && esc == 7 && reg == 6) {                                // FBSTP m80dec (DF /6)
        int64_t sv = extF80_to_i64(a, st.softfloat_roundingMode, true, &st);
        bool sgn = (a.signExp >> 15) != 0;
        // Use unsigned magnitude so -2^63 (INT64_MIN) triggers invalid (> 10^18-1) instead of
        // Bochs fpu_load_store.cc:600 signed-negation overflow UB (80387 PRM Table 3-7).
        uint64_t mag = sgn ? (uint64_t)(-(uint64_t)sv) : (uint64_t)sv;
        if ((st.softfloat_exceptionFlags & softfloat_flag_invalid) || mag > 999999999999999999ULL) {
            st.softfloat_exceptionFlags = softfloat_flag_invalid;     // throw away PE (Bochs:603)
            m.res.signExp = 0xFFFF;
            m.res.signif  = 0xC000000000000000ULL;
        } else {
            uint64_t lo = 0;
            for (int k = 0; k < 16; k++) { lo |= (mag % 10ULL) << (4 * k); mag /= 10ULL; }
            uint16_t hi = (uint16_t)((sgn ? 0x8000 : 0) | (mag % 10ULL) | ((mag / 10ULL) << 4));
            m.res.signExp = hi;
            m.res.signif  = lo;
        }
        m.pop = 1; m.is_store = true; m.has_res = true;
        m.flags = st.softfloat_exceptionFlags;
        x87_flags(m.flags, cw, true, false);
        return M_OK;
    }
    return M_NONE;
}

// ---------------------------------------------------------------------------
// the system function
// ---------------------------------------------------------------------------
static int check_x87_op_compiletf(char *)
{
    return 0;
}

static int check_x87_op_call(char *)
{
    vpiHandle systf = vpi_handle(vpiSysTfCall, NULL);
    vpiHandle args = vpi_iterate(vpiArgument, systf);
    vpiHandle argv[12];
    int n = 0, exhausted = 0;
    if (args) {
        while (n < 12) {
            vpiHandle h = vpi_scan(args);
            if (!h) { exhausted = 1; break; }
            argv[n++] = h;
        }
        if (!exhausted) vpi_scan(args);        // finish iterating (releases the handle)
    }
    s_vpi_value rv;
    rv.format = vpiIntVal;
    rv.value.integer = 0;
    if (n != 7 && n != 12) {
        vpi_printf("CHECK_X87: ERROR: expected 7 or 12 arguments, got %d\n", n);
        rv.value.integer = 4;
        vpi_put_value(systf, &rv, NULL, vpiNoDelay);
        return 0;
    }

    WideBits wfop = get_arg(argv[0]);
    WideBits wopa = get_arg(argv[1]);
    WideBits wopb = get_arg(argv[2]);
    WideBits wcw  = get_arg(argv[3]);
    WideBits wst0 = get_arg(argv[4]);
    WideBits wst1 = get_arg(argv[5]);
    WideBits wsw  = get_arg(argv[6]);

    if (wfop.has_x || wopa.has_x || wcw.has_x) {
        vpi_put_value(systf, &rv, NULL, vpiNoDelay);          // don't-care stimulus
        return 0;
    }
    Bit16u fop = (Bit16u) (wfop.lo & 0x7FF);
    Bit16u cw  = (Bit16u) (wcw.lo & 0xFFFF);
    int fail = 0;

    // X on a DUT output is always a failure (the check would be vacuous)
    if (wst0.has_x || wsw.has_x || (n == 12 && wst1.has_x)) {
        vpi_printf("CHECK_X87: FAIL fop=%03X X on DUT result/status\n", fop);
        rv.value.integer = 1;
        vpi_put_value(systf, &rv, NULL, vpiNoDelay);
        return 0;
    }

    floatx80 ga = to_f80(wopa), gb = to_f80(wopb);
    floatx80 g0 = to_f80(wst0), g1 = to_f80(wst1);

    if (n == 7) {
        // ---- legacy form (steps 7-8): values and flags ----
        softfloat_status_t st;
        cw_to_status(cw, st);
        floatx80 e0 = { 0, 0 }, e1 = { 0, 0 };
        int exp_sw = 0, sw_mask = SW_IE | SW_DE | SW_ZE | SW_OE | SW_UE | SW_PE | SW_C2;
        bool two_res = false;
        int incomplete = 0;
        Bit64u q = 0;
        switch (fop) {
            case 0x1F0: st.extF80_roundingPrecision = 80; e0 = f2xm1(ga, st); break;
            case 0x1F1: st.extF80_roundingPrecision = 80; e0 = fyl2x(ga, gb, st); break;
            case 0x1F9: st.extF80_roundingPrecision = 80; e0 = fyl2xp1(ga, gb, st); break;
            case 0x1F3: st.extF80_roundingPrecision = 80; e0 = fpatan(ga, gb, st); break;
            case 0x1FE: st.extF80_roundingPrecision = 80; e0 = ga; incomplete = (fsin(e0, st) == -1); break;
            case 0x1FF: st.extF80_roundingPrecision = 80; e0 = ga; incomplete = (fcos(e0, st) == -1); break;
            case 0x1F2: {
                st.extF80_roundingPrecision = 80;
                floatx80 t = ga;
                incomplete = (ftan(t, st) == -1);
                if (incomplete) { e0 = ga; }
                else {
                    floatx80 one = { 0x3FFF, 0x8000000000000000ULL };
                    e0 = is_nan80(t) ? t : one;
                    e1 = t; two_res = true;
                }
                break;
            }
            case 0x1FB: {
                st.extF80_roundingPrecision = 80;
                floatx80 s, c;
                incomplete = (fsincos(ga, &s, &c, st) == -1);
                if (incomplete) { e0 = ga; }
                else { e0 = c; e1 = s; two_res = true; }
                break;
            }
            case 0x1F8: case 0x1F5: {
                floatx80 r;
                int rc = (fop == 0x1F8) ? floatx80_remainder(ga, gb, r, q, &st)
                                       : floatx80_ieee754_remainder(ga, gb, r, q, &st);
                e0 = r;
                incomplete = (rc > 0);
                if (rc == 0) {
                    exp_sw |= ((q & 4) ? SW_C0 : 0) | ((q & 2) ? SW_C3 : 0) | ((q & 1) ? SW_C1 : 0);
                    sw_mask |= SW_C0 | SW_C3 | SW_C1;
                } else if (rc > 0) {
                    sw_mask |= SW_C0 | SW_C3 | SW_C1;
                } else {
                    sw_mask |= SW_C1;
                }
                break;
            }
            case 0x1FC: e0 = extF80_roundToInt(ga, st.softfloat_roundingMode, true, &st); break;
            case 0x1FD: fx_scale(ga, gb, e0, st); break;
            case 0x1F4: {
                floatx80 x = ga;
                e1 = extF80_extract(&x, &st);
                e0 = x; two_res = true;
                break;
            }
            default:
                vpi_printf("CHECK_X87: ERROR: fop %03X not supported by golden model\n", fop);
                rv.value.integer = 4;
                vpi_put_value(systf, &rv, NULL, vpiNoDelay);
                return 0;
        }
        int exp_fl = exp_sw | (st.softfloat_exceptionFlags & 0x3F);
        if (incomplete) exp_fl |= SW_C2;
        if (((int)(wsw.lo & 0xFFFF) ^ exp_fl) & sw_mask) {
            vpi_printf("CHECK_X87: FAIL fop=%03X sw got=%04X exp=%04X (mask %04X)\n",
                       fop, (unsigned)(wsw.lo & 0xFFFF), exp_fl, sw_mask);
            fail |= 2;
        }
        if (!eq80(e0, g0) || (two_res && (wst1.has_x || !eq80(e1, g1)))) {
            char s0[32], s1[32], t0[32], t1[32];
            f80_str(s0, wst0); f80_str(s1, wst1); fx_str(t0, e0); fx_str(t1, e1);
            vpi_printf("CHECK_X87: FAIL fop=%03X value got st0=%s st1=%s exp st0=%s st1=%s\n",
                       fop, s0, s1, t0, t1);
            fail |= 1;
        }
        rv.value.integer = fail;
        vpi_put_value(systf, &rv, NULL, vpiNoDelay);
        return 0;
    }

    // ---- full form ----
    WideBits wres    = get_arg(argv[7]);
    WideBits wswpre  = get_arg(argv[8]);
    WideBits wtwpre  = get_arg(argv[9]);
    WideBits wtwpost = get_arg(argv[10]);
    WideBits wsrc    = get_arg(argv[11]);
    if (wres.has_x || wswpre.has_x || wtwpre.has_x || wtwpost.has_x) {
        vpi_printf("CHECK_X87: FAIL fop=%03X X on DUT result port / status / tag word\n", fop);
        rv.value.integer = 1;
        vpi_put_value(systf, &rv, NULL, vpiNoDelay);
        return 0;
    }
    int rm = fop & 7, mem = ((fop >> 6) & 3) != 3;
    floatx80 src = (mem || rm == 0) ? ga : (rm == 1 ? gb : to_f80(wsrc));

    Model m;
    int top_pre0 = (wswpre.lo >> 11) & 7;
    int mr = model(fop, ga, gb, src, cw, m, wtwpre.lo & 0xFFFF, top_pre0);
    if (mr != M_OK) {
        vpi_printf("CHECK_X87: ERROR: fop %03X not supported by golden model\n", fop);
        rv.value.integer = 4;
        vpi_put_value(systf, &rv, NULL, vpiNoDelay);
        return 0;
    }

    int top_pre = (wswpre.lo >> 11) & 7;
    int masks = cw & 0x3F;
    int stack_fault = m.flags & 0x40;
    int flags = m.flags & 0x3F;      // (softfloat_exceptionFlags also carries the C1 round-up bit)
    // Bochs ferr.cc / Intel 80387 PRM 3.2.2-3.2.6 suppression of stack mutation:
    //   FLD m32/m64 : unmasked IE only (unmasked DE still pushes per SDM FLD)
    //   memory store: unmasked IE / DE / OE / UE (unmasked PE still pops)
    //   stack / cmp : unmasked IE / ZE / DE (unmasked OE / UE write wrapped result; PE writes)
    int supp_mask = m.is_fldm ? SW_IE :
                    m.is_store ? (SW_IE | SW_DE | SW_OE | SW_UE) :
                                 (SW_IE | SW_ZE | SW_DE);
    bool supp = (flags & ~masks & supp_mask) != 0;
    int push = supp ? 0 : m.push, pop = supp ? 0 : m.pop;
    int wr   = supp ? -1 : m.wr;
    int top_post = (top_pre - push + pop) & 7;

    // expected tag word: empty / non-empty per register
    int tw_exp = wtwpre.lo & 0xFFFF, tw_got = wtwpost.lo & 0xFFFF, tw_bad = 0;
    for (int i = 0; i < 8; i++) {
        int e = (tw_exp >> (2 * i)) & 3;
        if (wr >= 0 && i == ((top_pre + wr) & 7)) e = 0;             // written: non-empty
        for (int k = 0; k < pop; k++)
            if (i == ((top_pre + k) & 7)) e = TAG_EMPTY;             // popped: empty
        if (push && i == top_post) e = 0;
        int g = (tw_got >> (2 * i)) & 3;
        if ((e == TAG_EMPTY) != (g == TAG_EMPTY)) tw_bad |= 1 << i;
    }

    int sw_exp = (flags & 0x3F) | ((flags & ~masks) ? SW_ES : 0) | (top_post << 11);
    int sw_mask = 0x3F | SW_ES | 0x3800;
    if (stack_fault) { sw_exp |= 0x40; sw_mask |= 0x40; }
    bool cc_now = m.has_cc && (!supp || !m.cc_if_written);
    if (cc_now) {
        sw_exp |= m.cc;
        if (fop == 0x1FE || fop == 0x1FF || fop == 0x1FB || fop == 0x1F2)
            sw_mask |= SW_C2;
        else {
            sw_mask |= SW_C0 | SW_C2 | SW_C3;
            if (fop == 0x1E5 || fop == 0x1F8 || fop == 0x1F5) sw_mask |= SW_C1;
        }
    }
    int sw_got = wsw.lo & 0xFFFF;
    if (((sw_got ^ sw_exp) & sw_mask) || tw_bad) {
        vpi_printf("CHECK_X87: FAIL fop=%03X status got=%04X exp=%04X (mask %04X) top %d->%d%s"
                   " tags got=%04X exp=%04X bad=%02X flags=%02X cw=%04X\n",
                   fop, (unsigned)sw_got, (unsigned)sw_exp, (unsigned)sw_mask, top_pre, top_post,
                   supp ? " SUPPRESSED" : "", (unsigned)tw_got, (unsigned)(tw_exp & 0xFFFF),
                   tw_bad, flags, (unsigned)cw);
        fail |= 2;
    }

    // expected post-op ST(0) / ST(1)
    floatx80 e0 = ga, e1 = { 0, 0 };
    bool st0_known = true, st1_known = false;
    if (push) {
        e0 = m.pushed;
        if (wr == 0) { e1 = m.wrv; st1_known = true; }
    } else if (pop == 1) {
        e0 = (wr == 1) ? m.wrv : gb;                 // the old ST(1), with its write
        if (wr == 2) { e1 = m.wrv; st1_known = true; }
    } else if (pop == 2) {
        st0_known = false;                           // the old ST(2): not known
    } else {
        if (wr == 0) e0 = m.wrv;
        if (wr == 1) { e1 = m.wrv; st1_known = true; }
        if (!mem && fop >= 0x1C8 && fop <= 0x1CF && rm == 1) { e1 = ga; st1_known = true; }   // FXCH ST(1)
    }
    bool vbad = false;
    if (st0_known && !eq80(e0, g0)) vbad = true;
    if (st1_known && (wst1.has_x || !eq80(e1, g1))) vbad = true;
    uint64_t res_hi = 0, res_lo = 0;
    if (m.has_res) {
        res_hi = m.res.signExp & 0xFFFF; res_lo = m.res.signif;
        if ((wres.hi & 0xFFFF) != res_hi || wres.lo != res_lo) vbad = true;
    }
    if (vbad) {
        char s0[32], s1[32], s2[32], t0[32], t1[32], t2[32];
        f80_str(s0, wst0); f80_str(s1, wst1); f80_str(s2, wres);
        fx_str(t0, e0); fx_str(t1, e1); fx_str(t2, m.res);
        vpi_printf("CHECK_X87: FAIL fop=%03X value got st0=%s st1=%s res=%s"
                   " exp st0=%s st1=%s res=%s%s cw=%04X opa=%04X%016llX opb=%04X%016llX\n", fop,
                   s0, s1, s2, t0, st1_known ? t1 : "-", m.has_res ? t2 : "-",
                   supp ? " (suppressed)" : "", (unsigned)cw,
                   (unsigned)(ga.signExp & 0xFFFF), (unsigned long long) ga.signif,
                   (unsigned)(gb.signExp & 0xFFFF), (unsigned long long) gb.signif);
        fail |= 1;
    }
    rv.value.integer = fail;
    vpi_put_value(systf, &rv, NULL, vpiNoDelay);
    return 0;
}

extern "C" void check_x87_register(void)
{
    s_vpi_systf_data tf;
    tf.type = vpiSysFunc;
    tf.sysfunctype = vpiIntFunc;
    tf.tfname = "$check_x87_op";
    tf.calltf = check_x87_op_call;
    tf.compiletf = check_x87_op_compiletf;
    tf.sizetf = NULL;
    tf.user_data = NULL;
    vpi_register_systf(&tf);
}

extern "C" {
// IEEE 1364 startup array - Icarus scans this for automatic registration
void (*vlog_startup_routines[])(void) = {
    check_x87_register,
    0
};
}
