# ============================================================================
# fpu_trans_ucode.py - Step 12 microcoded x87 transcendentals (all 8 opcodes)
#
# Reference (D14, D39): literal ports of Bochs 3.1 (libx87gold.a):
#   D9 F0  F2XM1   (f2xm1.cc)   : 2^x - 1
#   D9 F1  FYL2X   (fyl2x.cc)   : y * log2(x), pop
#   D9 F9  FYL2XP1 (fyl2x.cc)   : y * log2(x + 1), pop
#   D9 F3  FPATAN  (fpatan.cc)  : atan2(y, x), pop
#   D9 FE  FSIN    (fsincos.cc) : sin(x)
#   D9 FF  FCOS    (fsincos.cc) : cos(x)
#   D9 FB  FSINCOS (fsincos.cc) : ST(1) = sin(x), ST(0) = cos(x) (push)
#   D9 F2  FPTAN   (fsincos.cc) : ST(1) = tan(x), ST(0) = +1.0 (or NaN) (push)
#
# Every op forces rounding precision PC = 80 (MODE_PC64, matching Bochs
# fpu_trans.cc `cw | FPU_PR_80_BITS`), reproduces Bochs's special-case order
# and post-rounding sign negation (directed rounding bit-exactness), and uses
# fpu_f128_ucode.py primitives + fpu_opfile.hex coefficient tables.
# ============================================================================
import os
import re
from fpu_isa import *
from fpu_f128_ucode import MODE_PC64, MODE_RZM


def pa_tables():
    """The polynomial tables of harness/bochs_golden/fpu_pa_tables.h (Phase A, 57): the ONE
    source of the exp / ln / atan coefficients - the Bochs golden model includes the header,
    fpu_ucode.write_opfile builds the operand file image from it, and the term counts of the
    microcode come from here.  Returns ({PA_EXP_N, PA_LN_N, PA_ATAN_N}, {exp, ln, atan: [(hi,
    lo) float128 words]}, {PI, LN2INV: (hi, lo)})."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "harness", "bochs_golden",
                        "fpu_pa_tables.h")
    txt = open(path).read()
    n = {k: int(v) for k, v in re.findall(r"#define (PA_\w+_N) (\d+)", txt)}
    words = lambda block: [(int(a, 16), int(b, 16)) for a, b in
                           re.findall(r"PACK_FLOAT_128\(0x([0-9A-Fa-f]+),\s*0x([0-9A-Fa-f]+)\)", block)]
    tabs = {}
    for name in ("exp", "ln", "atan"):
        m = re.search(name + r"_arr\[PA_\w+\] =\s*\{(.*?)\};", txt, re.S)
        assert m, name
        tabs[name] = words(m.group(1))
        assert len(tabs[name]) == n["PA_%s_N" % name.upper()], name
    consts = {}
    for name in ("PI", "LN2INV"):
        m = re.search(r"#define PA_%s PACK_FLOAT_128\(0x([0-9A-Fa-f]+),\s*0x([0-9A-Fa-f]+)\)" % name, txt)
        assert m, name
        consts[name] = (int(m.group(1), 16), int(m.group(2), 16))
    return n, tabs, consts


PA_N, PA_TABS, PA_CONSTS = pa_tables()
PA_EXP_N, PA_LN_N, PA_ATAN_N = PA_N["PA_EXP_N"], PA_N["PA_LN_N"], PA_N["PA_ATAN_N"]

# Opfile constant slots (0..95) and scratch slots (96..103; 96 = eval_poly x)
OF_EXP_ARR    = 0       # PA_EXP_N (16) entries, minimax (57)
OF_LN_ARR     = 16      # PA_LN_N (10) entries, minimax (57)
OF_ATAN_ARR   = 32      # PA_ATAN_N (12) entries, minimax (57)
OF_SIN_ARR    = 48      # 11 entries
OF_COS_ARR    = 64      # 11 entries
OF_ONE        = 80
OF_TWO        = 81
OF_LN2        = 82
OF_LN2_67     = 83      # unused since 57 (A4)
OF_LN2INV2    = 84
OF_LN2INV     = 85      # 1/ln2, float128 (PA_LN2INV) - FYL2XP1 tiny argument (57)
OF_PI         = 30      # pi, float128 (PA_PI) - FPATAN left half-plane (57)
OF_PI2        = 86
OF_PI4        = 87
OF_PI6        = 88
OF_PI_X80     = 89      # unused since 57 (A2)
OF_SQRT3      = 90
OF_PI_RED     = 92
OF_3PI4       = 93      # {0, 4000, 96CBE3F9990E91A7, 9000000000000000}
OF_LN2INV_67  = 94      # unused since 57 (A4)
OF_SQRT2H     = 95      # {0, 3FFE, B504F333F9DE6484, 0000000000000000}

OF_T0         = 97      # scratch f128 slots (never touched by eval_poly, which uses 96)
OF_T1         = 98
OF_T2         = 99
OF_T3         = 100
OF_T4         = 101
OF_T5         = 102


def emit_trans(u):
    prev_stkb = u.stkb_default
    u.stkb_default = 1          # binary transcendentals read ST(1) on port b (like FPREM/FSCALE)

    def of_store_z(slot):
        """Store Z = {SF0, T4, F0, F1} into opfile[slot]. Clobbers T0."""
        u(alu=ALU_B, bsel=BSEL_IMM, imm=slot, d=IO_OFW, we=True, fl=False)
        u(alu=ALU_A, a=W_F0, d=IO_OFD_HI, we=True, fl=False)
        u(alu=ALU_A, a=W_F1, d=IO_OFD_LO, we=True, fl=False)
        u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=0, d=W_T0, we=True, fl=False)
        u(a=W_T0, b=W_ZERO, shamt=SH_IMM, imm=-32, wsrc=True, d=W_T0, we=True)
        u(alu=ALU_OR, a=W_T0, b=W_T4, d=IO_OFD_ES, we=True, fl=False)
        u(fx=FX_OFWR, comment="opfile[%d] <- Z" % slot)

    def of_store_a(slot):
        """Store A = {SF1, T1, A0, A1} into opfile[slot]. Clobbers T0."""
        u(alu=ALU_B, bsel=BSEL_IMM, imm=slot, d=IO_OFW, we=True, fl=False)
        u(alu=ALU_A, a=W_A0, d=IO_OFD_HI, we=True, fl=False)
        u(alu=ALU_A, a=W_A1, d=IO_OFD_LO, we=True, fl=False)
        u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=1, d=W_T0, we=True, fl=False)
        u(a=W_T0, b=W_ZERO, shamt=SH_IMM, imm=-32, wsrc=True, d=W_T0, we=True)
        u(alu=ALU_OR, a=W_T0, b=W_T1, d=IO_OFD_ES, we=True, fl=False)
        u(fx=FX_OFWR, comment="opfile[%d] <- A" % slot)

    def of_load_a(slot):
        u(alu=ALU_B, bsel=BSEL_IMM, imm=slot, d=IO_OFA, we=True, fl=False)
        u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
        u(din=DIN_OF_HI, d=W_A0, we=True, sf=(1, SFOP_SIGNOF))
        u(din=DIN_OF_LO, d=W_A1, we=True)
        u(din=DIN_OF_EXP, d=W_T1, we=True, comment="A <- opfile[%d]" % slot)

    def of_load_b(slot):
        u(alu=ALU_B, bsel=BSEL_IMM, imm=slot, d=IO_OFA, we=True, fl=False)
        u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
        u(din=DIN_OF_HI, d=W_B0, we=True, sf=(2, SFOP_SIGNOF))
        u(din=DIN_OF_LO, d=W_B1, we=True)
        u(din=DIN_OF_EXP, d=W_T2, we=True, comment="B <- opfile[%d]" % slot)

    def z_to_a():
        u(alu=ALU_A, a=W_F0, d=W_A0, we=True, fl=False, sf=(1, SFOP_OR), imm=(0 << 3) | 0)
        u(alu=ALU_A, a=W_F1, d=W_A1, we=True, fl=False)
        u(alu=ALU_A, a=W_T4, d=W_T1, we=True, fl=False)

    def z_to_b():
        u(alu=ALU_A, a=W_F0, d=W_B0, we=True, fl=False, sf=(2, SFOP_OR), imm=(0 << 3) | 0)
        u(alu=ALU_A, a=W_F1, d=W_B1, we=True, fl=False)
        u(alu=ALU_A, a=W_T4, d=W_T2, we=True, fl=False)

    def a_to_b():
        u(alu=ALU_A, a=W_A0, d=W_B0, we=True, fl=False, sf=(2, SFOP_OR), imm=(1 << 3) | 1)
        u(alu=ALU_A, a=W_A1, d=W_B1, we=True, fl=False)
        u(alu=ALU_A, a=W_T1, d=W_T2, we=True, fl=False)

    r68_n = [0]

    def r68():
        """80487 LOG / EXP result delivery, step 1 (step 2 is the chop of the extract:
        MODE_RZM).  The 80487 keeps transcendental results on a 68-bit internal
        significand (64 bits + 4) that is rounded to nearest and then truncated on
        delivery.  Rounding Z = {F0, F1} (the float128 significand: F0 = the 64
        delivered bits, F1[67:64] = the 4 internal bits) to 68 bits and chopping
        the 4 internal bits changes the delivered value only when that rounding
        carries out of the 4 internal bits: they are all one and the guard bit
        F1[63] is set (the round bit and the sticky cannot matter, the LSB is
        one) - i.e. F1[67:63] == 11111.  Then the 64-bit significand gains one
        ulp (a significand of all ones becomes 1.0 with the exponent + 1).
        Evidence (MCPDIAG, reverse-engineered from its loaded module): F2XM1
        applied three times to log10(2) must give 3FFC 83A4D99B068361BC, which
        is reached only when 2^lg2 - 1 (exact fraction 0.776 ulp) is delivered
        one ulp below the round-to-nearest value and the third result (fraction
        0.990) one ulp above the chopped value; the FYL2XP1 fingerprint c2 =
        3FFE E0D37FC33549B37B (fraction 0.5016) is the same rule.  FPATAN /
        FSIN / FCOS results are round-to-nearest at 64 bits like CW.RC says.
        A zero or subnormal float128 result (exponent field 0) is left alone:
        the extract handles it."""
        r68_n[0] += 1
        skip = "r68s%d" % r68_n[0]
        u(alu=ALU_A, a=W_T4, d=W_T4, we=True, fl=True, comment="Z: float128 exponent field 0")
        u(branch=skip, cond=BC_Z, comment="float128 zero / subnormal: delivered as it is")
        u(a=W_ZERO, din=DIN_ONE, shb=True, shamt=SH_IMM, imm=-64, wsrc=True, d=W_T0, we=True,
          comment="T0 = 1.0 >> 4 = 2^63")
        u(alu=ALU_ADD, a=W_F1, b=W_T0, d=W_T0, we=True, fl=True, branch=skip, cond=BC_NC,
          comment="F1 + 2^63 carries iff F1[67:63] == 11111 ; no carry: done")
        u(alu=ALU_ADD, a=W_F0, bsel=BSEL_IMM, imm=0x10, d=W_F0, we=True, fl=True, branch=skip, cond=BC_NC,
          comment="significand += 1 ulp (WRF bit 4) ; no carry: done")
        u(din=DIN_ONE, d=W_F0, we=True, comment="significand overflowed: 1.0")
        u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, comment="e += 1")
        u.lbl(skip)

    def check_unsup_ab(inv_lbl, tmp_lbl):
        """Jump to inv_lbl if ST(0) or ST(1) is unsupported (unnormal/pseudo-NaN/pseudo-inf)."""
        u(branch=inv_lbl, cond=BC_AUNSUP, comment="a unsupported -> IE")
        u(branch=inv_lbl, cond=BC_CLS, cls=(1, CLS_UNN, CLT_EQ), comment="b unnormal -> IE")
        u(branch=tmp_lbl, cond=BC_NCLS, cls=(1, CLS_INF, CLT_EQ), comment="b not exp 7FFF")
        u(branch=inv_lbl, cond=BC_NBIB, comment="b pseudo-inf / pseudo-NaN -> IE")
        u.lbl(tmp_lbl)

    def of_or_flag(slot, bit_val):
        """Set bit_val in opfile[slot].exp (clobbers T0)."""
        u(alu=ALU_B, bsel=BSEL_IMM, imm=slot, d=IO_OFA, we=True, fl=False)
        u(alu=ALU_B, bsel=BSEL_IMM, imm=slot, d=IO_OFW, we=True, fl=False)
        u(din=DIN_OF_EXP, d=W_T0, we=True)
        u(alu=ALU_OR, a=W_T0, bsel=BSEL_IMM, imm=bit_val, d=IO_OFD_ES, we=True, fl=False)
        u(fx=FX_OFWR)

    # ========================================================================
    # Shared Level-0 helper: tr_poly_ln2 (ret)
    # Input:  Z = u; returns Z = OddPoly(u, ln_arr, PA_LN_N = 10) * (2/ln2). Clobbers OF_T0.
    # ========================================================================
    u.lbl("tr_poly_ln2")
    of_store_z(OF_T0)
    z_to_a()
    a_to_b()
    u(call3="f128_mul", comment="u2 = u * u")
    z_to_a()
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_LN_ARR, d=W_T2, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=PA_LN_N, d=W_T3, we=True, fl=False, call2="eval_poly")
    z_to_a()
    of_load_b(OF_T0)
    u(call3="f128_mul", comment="u * EvenPoly(u, ln_arr, PA_LN_N)")
    z_to_a()
    of_load_b(OF_LN2INV2)
    u(call3="f128_mul", comment="* (2 / ln2)")
    u(ret=True)

    # ========================================================================
    # Shared exits for pop-and-write-ST(1) binary transcendentals (FYL2X/FYL2XP1/FPATAN)
    # ========================================================================
    u.lbl("tr_pop_inv")
    u(fx=FX_STKWR, imm=1, wd=WD_QNAN, fie=True, res=True, comment="IE + QNaN indef -> ST(1)")
    u(fx=FX_POP, done=True)
    u.lbl("tr_pop_nan")
    u(branch="tr_pn_an", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_NAN))
    u(branch="tr_pn_bs", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_EQ))
    u(fx=FX_STKWR, imm=1, wd=WD_STB, res=True)
    u(fx=FX_POP, done=True)
    u.lbl("tr_pn_bs")
    u(fx=FX_STKWR, imm=1, wd=WD_STB_QUIET, fie=True, res=True)
    u(fx=FX_POP, done=True)
    u.lbl("tr_pn_an")
    u(branch="tr_pn_aq", cond=BC_CLS, cls=(0, CLS_QNAN, CLT_EQ))
    u(branch="tr_pn_both", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_NAN))
    u(fx=FX_STKWR, imm=1, wd=WD_STA_QUIET, fie=True, res=True)
    u(fx=FX_POP, done=True)
    u.lbl("tr_pn_aq")
    u(branch="tr_pn_both", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_NAN))
    u(fx=FX_STKWR, imm=1, wd=WD_STA, res=True)
    u(fx=FX_POP, done=True)
    u.lbl("tr_pn_both")
    u(fie=True, fcond=BC_CLS, cls=(0, CLS_SNAN, CLT_EQ))
    u(fie=True, fcond=BC_CLS, cls=(1, CLS_SNAN, CLT_EQ))
    u(branch="tr_pn_ba", cond=BC_GT, comment="|sigA| > |sigB| -> quiet a")
    u(fx=FX_STKWR, imm=1, wd=WD_STB_QUIET, res=True)
    u(fx=FX_POP, done=True)
    u.lbl("tr_pn_ba")
    u(fx=FX_STKWR, imm=1, wd=WD_STA_QUIET, res=True)
    u(fx=FX_POP, done=True)

    u.lbl("tr_pop_memc")
    u(fx=FX_STKWR, imm=1, wd=WD_STB, stkb=6, res=True, comment="ST(1) <- memc")
    u(fx=FX_POP, done=True)
    u.lbl("tr_pop_memc_pe")
    u(fx=FX_STKWR, imm=1, wd=WD_STB, stkb=6, fpe=True, res=True, comment="ST(1) <- memc + PE")
    u(fx=FX_POP, done=True)
    u.lbl("tr_pop_inf")
    u(din=DIN_ONE, d=W_F0, we=True)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFF, d=W_T4, we=True, fl=False)
    u(fx=FX_STKWR, imm=1, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, res=True)
    u(fx=FX_POP, done=True)
    u.lbl("tr_pop_zero")
    u(fx=FX_STKWR, imm=1, wd=WD_ZERO, res=True)
    u(fx=FX_POP, done=True)

    # ========================================================================
    # 1. D9 F0  F2XM1 (literal Bochs f2xm1.cc)
    # ========================================================================
    u.lbl("f2xm1")
    u(fx=FX_MODE, imm=MODE_RZM, comment="LOG / EXP delivery: chop from the 68-bit significand (80487)")
    u(branch="unsup", cond=BC_AUNSUP, sf=(0, SFOP_SIGNA), comment="F2XM1: unsup -> IE ; SF0 = sign a")
    u(branch="sq_nan", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_NAN), comment="NaN -> quiet/pass")
    u(branch="f2m_inf", cond=BC_CLS, cls=(0, CLS_INF, CLT_EQ), comment="+-inf")
    u(branch="sq_zero", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ), comment="+-0 -> +-0")
    u(din=DIN_STA_SIG, d=W_F0, we=True, cap=1, din_a=DIN_STA_ESD)
    u(alu=ALU_A, ca=True, d=W_T4, we=True, fl=False)
    u(branch="f2m_den", cond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ))
    # Defer PE to writeback (so unmasked DE from subnormal f128_to_extF80 suppresses PE)
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x3FFF, d=W_T0, we=True, fl=True,
      branch="f2m_ge1", cond=BC_NS, comment="aExp >= 0x3FFF")
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x3FBB, d=W_T0, we=True, fl=True,
      branch="f2m_tiny", cond=BC_S, comment="aExp < 0x3FFF - 68 -> tiny_argument")
    u(alu=ALU_A, a=W_F0, d=W_A0, we=True, fl=False, sf=(1, SFOP_OR), imm=(0 << 3) | 0)
    u(alu=ALU_ZERO, d=W_A1, we=True, fl=False)
    u(alu=ALU_A, a=W_T4, d=W_T1, we=True, fl=False)
    of_load_b(OF_LN2)
    u(call3="f128_mul", comment="Z = x * ln2")
    of_store_z(OF_T0)
    z_to_a()
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_EXP_ARR, d=W_T2, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=PA_EXP_N, d=W_T3, we=True, fl=False, call2="eval_poly")
    z_to_a()
    of_load_b(OF_T0)
    u(call3="f128_mul", comment="Z = t * x")
    r68()
    # the _tiny variant also here: no DE for a subnormal float128 RESULT (x87 raises DE
    # for denormal operands only - those are flagged by the operand checks above; a tiny
    # result raises UE / PE), whatever the path (the golden model: f128_to_extF80_logexp)
    u(call="f128_to_extF80_tiny")
    u(fx=FX_END, wd=WD_STB, stkb=6, fpe=True, res=True, done=True)
    u.lbl("f2m_den")
    u(fde=True, fpe=True, alu=ALU_A, a=W_F0, d=W_F0, we=True, fl=False, comment="DE + PE ; lzc_r <- LZC(F0)")
    u(a=W_F0, b=W_ZERO, shamt=SH_NEG_LZC, wsrc=True, d=W_F0, we=True)
    u(alu=ALU_SUB, a=W_T4, din=DIN_LZC, d=W_T4, we=True, fl=False)
    u.lbl("f2m_tiny")
    # 57 (A4): tiny argument = x * ln2 through the f128 engine with the 113-bit ln 2 (one
    # f128_mul; 2^x - 1 = x ln2 (1 + x ln2 / 2 + ...), the rest is below 2^-69 relative).
    # Was: one 128x64 multiply with the 67-bit constant (relative error 2^-67.7).
    # (the operand as float128 through f128_normpack: exact for denormals, a float128
    # subnormal, as in FYL2X's b128)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    u(alu=ALU_A, a=W_T4, d=W_T4, we=True, fl=False, call3="f128_normpack", comment="Z = x as f128")
    z_to_a()
    of_load_b(OF_LN2)
    u(call3="f128_mul", comment="Z = x * ln2")
    r68()
    z_to_a()
    u(call="f128_to_extF80_tiny")
    u(fx=FX_END, wd=WD_STB, stkb=6, fpe=True, res=True, done=True)
    u.lbl("f2m_ge1")
    u(branch="f2m_pass", cond=BC_NSF, imm=0)
    u(branch="f2m_pass", cond=BC_NZ)
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True)
    u(branch="f2m_pass", cond=BC_NZ)
    u(din=DIN_ONE, d=W_F0, we=True)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFE, d=W_T4, we=True, fl=False)
    u(fx=FX_END, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, fpe=True, res=True, done=True, comment="f2xm1(-1.0) = -0.5 + PE")
    u.lbl("f2m_pass")
    u(fx=FX_END, wd=WD_STA, fpe=True, res=True, done=True)
    u.lbl("f2m_inf")
    u(branch="f2m_ninf", cond=BC_SF, imm=0)
    u(fx=FX_END, wd=WD_STA, res=True, done=True)
    u.lbl("f2m_ninf")
    u(din=DIN_ONE, d=W_F0, we=True)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False)
    u(fx=FX_END, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, res=True, done=True, comment="-inf -> -1.0")

    # ========================================================================
    # 2. D9 F1  FYL2X (literal Bochs fyl2x.cc:136-227)
    # ========================================================================
    u.lbl("fyl2x")
    u(fx=FX_MODE, imm=MODE_RZM, comment="LOG / EXP delivery: chop from the 68-bit significand (80487)")
    check_unsup_ab("tr_pop_inv", "flx_uok")
    u(branch="tr_pop_nan", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_NAN), sf=(1, SFOP_SIGNA))
    u(branch="tr_pop_nan", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_NAN), sf=(2, SFOP_SIGNB))
    u(branch="flx_ainf", cond=BC_CLS, cls=(0, CLS_INF, CLT_EQ))
    u(branch="flx_binf", cond=BC_CLS, cls=(1, CLS_INF, CLT_EQ))
    u(branch="flx_azero", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ))
    u(branch="tr_pop_inv", cond=BC_SF, imm=1, comment="x < 0 -> IE")
    u(din=DIN_STA_SIG, d=W_A0, we=True, cap=1, din_a=DIN_STA_ESD)
    u(alu=ALU_A, ca=True, d=W_T1, we=True, fl=False)
    u(branch="flx_an", cond=BC_NCLS, cls=(0, CLS_DEN, CLT_EQ))
    u(fde=True, alu=ALU_A, a=W_A0, d=W_A0, we=True, fl=False)
    u(a=W_A0, b=W_ZERO, shamt=SH_NEG_LZC, wsrc=True, d=W_A0, we=True)
    u(alu=ALU_SUB, a=W_T1, din=DIN_LZC, d=W_T1, we=True, fl=False)
    u.lbl("flx_an")
    u(branch="flx_bzero", cond=BC_CLS, cls=(1, CLS_ZERO, CLT_EQ))
    u(din=DIN_STB_SIG, d=W_B0, we=True, cap=1, din_a=DIN_STB_ESD)
    u(alu=ALU_A, ca=True, d=W_T2, we=True, fl=False)
    u(branch="flx_bn", cond=BC_NCLS, cls=(1, CLS_DEN, CLT_EQ))
    u(fde=True, alu=ALU_A, a=W_B0, d=W_B0, we=True, fl=False)
    u(a=W_B0, b=W_ZERO, shamt=SH_NEG_LZC, wsrc=True, d=W_B0, we=True)
    u(alu=ALU_SUB, a=W_T2, din=DIN_LZC, d=W_T2, we=True, fl=False)
    u.lbl("flx_bn")
    u(alu=ALU_ZERO, d=W_A1, we=True, fl=False, comment="A1 = 0: the operand has a 64-bit significand")
    # Shared core entry: A = {SF1 = 0, T1 = exponent, A0 = hi, A1 = lo} of a positive
    # float128 with the significand in [1, 2) - from FYL2X (64 bits) or from FYL2XP1's
    # big argument 1 + x (81 bits, 57 A3)
    u.lbl("fyl2x_core")
    u(alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=0x3FFF, d=W_T0, we=True, fl=True)
    u(branch="flx_go", cond=BC_NZ)
    u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True)
    u(branch="flx_go", cond=BC_NZ)
    u(sf=(0, SFOP_OR), imm=(2 << 3) | 2, goto="tr_pop_zero", comment="x == 1.0 -> +-0 (sign b)")
    u.lbl("flx_go")
    u(alu=ALU_A, a=W_B0, d=W_F0, we=True, fl=False, sf=(0, SFOP_OR), imm=(2 << 3) | 2)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    u(alu=ALU_A, a=W_T2, d=W_T4, we=True, fl=False, call3="f128_normpack", comment="b128")
    of_store_z(OF_T1)
    u.lbl("fyl2x_core_x")          # entry with x = {A0, A1, T1, SF1} (float128) and b128 in OF_T1
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_SQRT2H, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=0x3FFF, d=W_T3, we=True, fl=False, comment="T3 = ExpDiff")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFF, d=W_T1, we=True, fl=False, comment="T1 = xExp = 0x3FFF")
    u(alu=ALU_SUB, a=W_A0, din=DIN_OF_HI, d=W_T0, we=True, fl=True, branch="flx_lt", cond=BC_NC)
    u(alu=ALU_ADD, a=W_T3, bsel=BSEL_IMM, imm=1, d=W_T3, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFE, d=W_T1, we=True, fl=False)
    u.lbl("flx_lt")
    u(sf=(1, SFOP_CLR), comment="x = {0, T1, A0, A1} (A1 = low limb of the operand)")
    of_store_a(OF_T0)
    u(alu=ALU_A, a=W_T3, d=W_T0, we=True, fl=False, call="icvt", comment="ExpDiff -> f128")
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    of_store_z(OF_T2)
    of_load_a(OF_T0)
    of_load_b(OF_ONE)
    u(call3="f128_add")
    of_store_z(OF_T3)
    of_load_a(OF_T0)
    of_load_b(OF_ONE)
    u(call3="f128_sub")
    z_to_a()
    of_load_b(OF_T3)
    u(call3="f128_div", comment="u = (x - 1) / (x + 1)")
    u(call="tr_poly_ln2")
    z_to_a()
    of_load_b(OF_T2)
    u(call3="f128_add")
    u.lbl("flx_fin_mul")
    z_to_a()
    of_load_b(OF_T1)
    u(call3="f128_mul")
    r68()
    u(call="f128_to_extF80_tiny", comment="no DE for a subnormal float128 result (x87: DE is for denormal operands)")
    u(goto="tr_pop_memc_pe")
    # FYL2X special branches
    u.lbl("flx_ainf")
    u(branch="tr_pop_inv", cond=BC_SF, imm=1, comment="-inf -> IE")
    u(branch="tr_pop_inv", cond=BC_CLS, cls=(1, CLS_ZERO, CLT_EQ))
    u(fde=True, fcond=BC_CLS, cls=(1, CLS_DEN, CLT_EQ), sf=(0, SFOP_SIGNB))
    u(goto="tr_pop_inf")
    u.lbl("flx_binf")
    u(branch="flx_bi_nz", cond=BC_NCLS, cls=(0, CLS_ZERO, CLT_EQ))
    u(sf=(0, SFOP_NSGNB), goto="tr_pop_inf")
    u.lbl("flx_bi_nz")
    u(branch="tr_pop_inv", cond=BC_SF, imm=1, comment="a < 0 -> IE")
    u(fde=True, fcond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ))
    u(din=DIN_STA_ESD, d=W_T0, we=True)
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=0x3FFF, d=W_T0, we=True, fl=True, branch="flx_bi_lt1", cond=BC_S)
    u(branch="flx_bi_gt1", cond=BC_NZ)
    u(din=DIN_STA_SIG, d=W_T0, we=True)
    u(a=W_T0, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True)
    u(branch="tr_pop_inv", cond=BC_Z, comment="a == 1.0, b == +-inf -> IE")
    u.lbl("flx_bi_gt1")
    u(sf=(0, SFOP_SIGNB), goto="tr_pop_inf")
    u.lbl("flx_bi_lt1")
    u(sf=(0, SFOP_NSGNB), goto="tr_pop_inf")
    u.lbl("flx_azero")
    u(branch="tr_pop_inv", cond=BC_CLS, cls=(1, CLS_ZERO, CLT_EQ))
    u(fze=True, sf=(0, SFOP_NSGNB), goto="tr_pop_inf")
    u.lbl("flx_bzero")
    u(alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=0x3FFF, d=W_T0, we=True, fl=True, branch="flx_bz_lt1", cond=BC_S)
    u(sf=(0, SFOP_SIGNB), goto="tr_pop_zero")
    u.lbl("flx_bz_lt1")
    u(sf=(0, SFOP_NSGNB), goto="tr_pop_zero")

    # ========================================================================
    # 3. D9 F9  FYL2XP1 (literal Bochs fyl2x.cc:254-362)
    # ========================================================================
    u.lbl("fyl2xp1")
    u(fx=FX_MODE, imm=MODE_RZM, comment="LOG / EXP delivery: chop from the 68-bit significand (80487)")
    check_unsup_ab("tr_pop_inv", "flp_uok")
    u(branch="tr_pop_nan", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_NAN), sf=(1, SFOP_SIGNA))
    u(branch="tr_pop_nan", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_NAN), sf=(2, SFOP_SIGNB))
    u(branch="flx_ainf", cond=BC_CLS, cls=(0, CLS_INF, CLT_EQ))
    u(branch="flp_binf", cond=BC_CLS, cls=(1, CLS_INF, CLT_EQ))
    u(branch="flp_azero", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ))
    u(din=DIN_STA_SIG, d=W_A0, we=True, cap=1, din_a=DIN_STA_ESD)
    u(alu=ALU_A, ca=True, d=W_T1, we=True, fl=False)
    u(branch="flp_an", cond=BC_NCLS, cls=(0, CLS_DEN, CLT_EQ))
    u(fde=True, alu=ALU_A, a=W_A0, d=W_A0, we=True, fl=False)
    u(a=W_A0, b=W_ZERO, shamt=SH_NEG_LZC, wsrc=True, d=W_A0, we=True)
    u(alu=ALU_SUB, a=W_T1, din=DIN_LZC, d=W_T1, we=True, fl=False)
    u.lbl("flp_an")
    u(branch="flp_bzero", cond=BC_CLS, cls=(1, CLS_ZERO, CLT_EQ))
    u(din=DIN_STB_SIG, d=W_B0, we=True, cap=1, din_a=DIN_STB_ESD)
    u(alu=ALU_A, ca=True, d=W_T2, we=True, fl=False)
    u(branch="flp_bn", cond=BC_NCLS, cls=(1, CLS_DEN, CLT_EQ))
    u(fde=True, alu=ALU_A, a=W_B0, d=W_B0, we=True, fl=False)
    u(a=W_B0, b=W_ZERO, shamt=SH_NEG_LZC, wsrc=True, d=W_B0, we=True)
    u(alu=ALU_SUB, a=W_T2, din=DIN_LZC, d=W_T2, we=True, fl=False)
    u.lbl("flp_bn")
    u(branch="flp_chkbig", cond=BC_NSF, imm=1)
    u(alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=0x3FFF, d=W_T0, we=True, fl=True, branch="flp_chkbig", cond=BC_S)
    u(fx=FX_STKWR, imm=1, wd=WD_STA, fpe=True, res=True, comment="x <= -1.0 -> return x + PE")
    u(fx=FX_POP, done=True)
    u.lbl("flp_chkbig")
    u(alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=0x3FFC, d=W_T0, we=True, fl=True, branch="flp_big", cond=BC_NS)
    u(alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=0x3FB9, d=W_T0, we=True, fl=True, branch="flp_tiny", cond=BC_S)
    u(alu=ALU_ZERO, d=W_A1, we=True, fl=False)
    of_store_a(OF_T0)
    u(alu=ALU_A, a=W_B0, d=W_F0, we=True, fl=False, sf=(0, SFOP_OR), imm=(2 << 3) | 2)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    u(alu=ALU_A, a=W_T2, d=W_T4, we=True, fl=False, call3="f128_normpack")
    of_store_z(OF_T1)
    of_load_a(OF_T0)
    of_load_b(OF_TWO)
    u(call3="f128_add")
    z_to_b()
    of_load_a(OF_T0)
    u(call3="f128_div", comment="u = x / (x + 2)")
    u(call="tr_poly_ln2")
    u(goto="flx_fin_mul")
    u.lbl("flp_tiny")
    # 57 (A4): tiny argument = x * y / ln2 through the f128 engine with the 113-bit 1/ln2
    # (two f128_mul; y log2(1 + x) = x y / ln2 (1 - x / 2 + ...), |x / 2| < 2^-71).
    # Was: two 128x64 multiplies with the 67-bit constant (relative error 2^-68.8).
    # x / ln 2 comes first: a subnormal float128 intermediate must not be an operand of
    # the second multiply.  Operands as float128 through f128_normpack (exact for
    # denormals): b128 -> OF_T0, a128 -> A.
    u(alu=ALU_A, a=W_B0, d=W_F0, we=True, fl=False, sf=(0, SFOP_OR), imm=(2 << 3) | 2)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    u(alu=ALU_A, a=W_T2, d=W_T4, we=True, fl=False, call3="f128_normpack", comment="Z = b as f128")
    of_store_z(OF_T0)
    u(alu=ALU_A, a=W_A0, d=W_F0, we=True, fl=False, sf=(0, SFOP_OR), imm=(1 << 3) | 1)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    u(alu=ALU_A, a=W_T1, d=W_T4, we=True, fl=False, call3="f128_normpack", comment="Z = a as f128")
    z_to_a()
    of_load_b(OF_LN2INV)
    u(call3="f128_mul", comment="Z = a / ln2")
    z_to_a()
    of_load_b(OF_T0)
    u(call3="f128_mul", comment="Z = a * b / ln2")
    r68()
    u(call="f128_to_extF80_tiny")
    u(goto="tr_pop_memc_pe")
    # Big arg (|a| >= 0.125, a > -1): w = 1 + a at the f128 precision (57 A3; was
    # extF80_add(a, 1.0) = rounded to 64 bits, an 8 ulp error of y log2(1 + x)), then the
    # FYL2X core with the float128 operand {T1 = exp, A0 = hi, A1 = lo}
    u.lbl("flp_big")
    # b128 first (B is needed for the constant): -> OF_T1, as the core would build it
    u(alu=ALU_A, a=W_B0, d=W_F0, we=True, fl=False, sf=(0, SFOP_OR), imm=(2 << 3) | 2)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    u(alu=ALU_A, a=W_T2, d=W_T4, we=True, fl=False, call3="f128_normpack", comment="Z = b as f128")
    of_store_z(OF_T1)
    # w = 1 + a at the float128 precision (81 bits; exact to 2^-80) -> A = {hi, lo, exp}
    u(alu=ALU_A, a=W_A0, d=W_F0, we=True, fl=False, sf=(0, SFOP_OR), imm=(1 << 3) | 1)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    u(alu=ALU_A, a=W_T1, d=W_T4, we=True, fl=False, call3="f128_normpack", comment="Z = a as f128")
    z_to_a()
    of_load_b(OF_ONE)
    u(call3="f128_add", comment="w = 1 + a (f128)")
    z_to_a()
    u(goto="fyl2x_core_x")
    u.lbl("flp_binf")
    u(branch="tr_pop_inv", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ))
    u(fde=True, fcond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ), sf=(0, SFOP_SGNX))
    u(goto="tr_pop_inf")
    u.lbl("flp_azero")
    u(fde=True, fcond=BC_CLS, cls=(1, CLS_DEN, CLT_EQ), sf=(0, SFOP_SGNX))
    u(goto="tr_pop_zero")
    u.lbl("flp_bzero")
    u(sf=(0, SFOP_SGNX), goto="tr_pop_zero")

    # ========================================================================
    # 4. D9 F3  FPATAN (literal Bochs fpatan.cc:137-286)
    # ========================================================================
    u.lbl("fpatan")
    check_unsup_ab("tr_pop_inv", "fpa_uok")
    u(branch="tr_pop_nan", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_NAN), sf=(1, SFOP_SIGNA))
    u(branch="tr_pop_nan", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_NAN), sf=(2, SFOP_SIGNB))
    u(branch="fpa_binf", cond=BC_CLS, cls=(1, CLS_INF, CLT_EQ))
    u(branch="fpa_ainf", cond=BC_CLS, cls=(0, CLS_INF, CLT_EQ))
    u(branch="fpa_bzero", cond=BC_CLS, cls=(1, CLS_ZERO, CLT_EQ))
    u(din=DIN_STB_SIG, d=W_B0, we=True, cap=1, din_a=DIN_STB_ESD)
    u(alu=ALU_A, ca=True, d=W_T2, we=True, fl=False)
    u(branch="fpa_bn", cond=BC_NCLS, cls=(1, CLS_DEN, CLT_EQ))
    u(fde=True, alu=ALU_A, a=W_B0, d=W_B0, we=True, fl=False)
    u(a=W_B0, b=W_ZERO, shamt=SH_NEG_LZC, wsrc=True, d=W_B0, we=True)
    u(alu=ALU_SUB, a=W_T2, din=DIN_LZC, d=W_T2, we=True, fl=False)
    u.lbl("fpa_bn")
    u(branch="fpa_pi2_sp", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ))
    u(din=DIN_STA_SIG, d=W_A0, we=True, cap=1, din_a=DIN_STA_ESD)
    u(alu=ALU_A, ca=True, d=W_T1, we=True, fl=False)
    u(branch="fpa_an", cond=BC_NCLS, cls=(0, CLS_DEN, CLT_EQ))
    u(fde=True, alu=ALU_A, a=W_A0, d=W_A0, we=True, fl=False)
    u(a=W_A0, b=W_ZERO, shamt=SH_NEG_LZC, wsrc=True, d=W_A0, we=True)
    u(alu=ALU_SUB, a=W_T1, din=DIN_LZC, d=W_T1, we=True, fl=False)
    u.lbl("fpa_an")
    # Compare |a| vs |b| (defer PE to writeback so unmasked DE from subnormal f128_to_extF80 suppresses PE!)
    u(alu=ALU_SUB, a=W_T1, b=W_T2, d=W_T0, we=True, fl=True, branch="fpa_blrg", cond=BC_S)
    u(branch="fpa_alrg", cond=BC_NZ)
    u(alu=ALU_SUB, a=W_A0, b=W_B0, d=W_T0, we=True, fl=True, branch="fpa_blrg", cond=BC_NC)
    u(branch="fpa_alrg", cond=BC_NZ)
    # |a| == |b|: raise PE (fpatan.cc:213), then 3pi/4 or pi/4
    u(fpe=True, branch="fpa_3pi4_sp", cond=BC_SF, imm=1)
    u(goto="fpa_pi4_sp")
    u.lbl("fpa_alrg")
    u(alu=ALU_ZERO, d=W_T3, we=True, fl=False, goto="fpa_div_go")
    u.lbl("fpa_blrg")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T3, we=True, fl=False)
    u.lbl("fpa_div_go")
    # Store flags {bSign(b4), aSign(b3), add_pi4(b2), add_pi6(b1), swap(b0)} in OF_T4.exp
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=1, d=W_T0, we=True, fl=False)
    u(a=W_T0, b=W_ZERO, shamt=SH_IMM, imm=-3, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_OR, a=W_T3, b=W_T0, d=W_T3, we=True, fl=False)
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=2, d=W_T0, we=True, fl=False)
    u(a=W_T0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_OR, a=W_T3, b=W_T0, d=W_T3, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFW, we=True, fl=False)
    u(alu=ALU_A, a=W_T3, d=IO_OFD_ES, we=True, fl=False)
    u(fx=FX_OFWR)
    # a128 -> OF_T1, b128 -> OF_T2 (positive)
    u(alu=ALU_A, a=W_A0, d=W_F0, we=True, fl=False, sf=(0, SFOP_CLR))
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    u(alu=ALU_A, a=W_T1, d=W_T4, we=True, fl=False, call3="f128_normpack")
    of_store_z(OF_T1)
    u(alu=ALU_A, a=W_B0, d=W_F0, we=True, fl=False, sf=(0, SFOP_CLR))
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    u(alu=ALU_A, a=W_T2, d=W_T4, we=True, fl=False, call3="f128_normpack")
    of_store_z(OF_T2)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_AND, a=W_T0, bsel=BSEL_IMM, imm=1, d=W_T0, we=True, fl=True)
    u(branch="fpa_dsw", cond=BC_NZ)
    of_load_a(OF_T2)
    of_load_b(OF_T1)
    u(call3="f128_div", next="fpa_xok")
    u.lbl("fpa_dsw")
    of_load_a(OF_T1)
    of_load_b(OF_T2)
    u(call3="f128_div")
    u.lbl("fpa_xok")
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x3FD8, d=W_T0, we=True, fl=True,
      branch="fpa_done_poly", cond=BC_S, comment="xExp <= 0x3FD7 -> skip poly")
    of_store_z(OF_T0)
    # Check x >= 0.75 (exp >= 0x3FFF, or exp == 0x3FFE && F0[66] == 1)
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x3FFE, d=W_T0, we=True, fl=True, branch="fpa_lt34", cond=BC_S)
    u(branch="fpa_ge34", cond=BC_NZ)
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True, branch="fpa_ge34", cond=BC_S)
    u.lbl("fpa_lt34")
    # Check xExp >= 0x3FFD (1/4 <= x < 3/4)
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x3FFD, d=W_T0, we=True, fl=True, branch="fpa_poly", cond=BC_S)
    # (x*sqrt3 - 1) / (x + sqrt3), add_pi6 = 1 (bit 1)
    of_or_flag(OF_T4, 2)
    of_load_a(OF_T0)
    of_load_b(OF_SQRT3)
    u(call3="f128_add")
    of_store_z(OF_T2)
    of_load_a(OF_T0)
    of_load_b(OF_SQRT3)
    u(call3="f128_mul")
    z_to_a()
    of_load_b(OF_ONE)
    u(call3="f128_sub")
    z_to_a()
    of_load_b(OF_T2)
    u(call3="f128_div", next="fpa_poly_s")
    u.lbl("fpa_ge34")
    # (x - 1) / (x + 1), add_pi4 = 1 (bit 2)
    of_or_flag(OF_T4, 4)
    of_load_a(OF_T0)
    of_load_b(OF_ONE)
    u(call3="f128_add")
    of_store_z(OF_T2)
    of_load_a(OF_T0)
    of_load_b(OF_ONE)
    u(call3="f128_sub")
    z_to_a()
    of_load_b(OF_T2)
    u(call3="f128_div")
    u.lbl("fpa_poly_s")
    of_store_z(OF_T0)
    u.lbl("fpa_poly")
    # OddPoly(x, atan_arr=32, PA_ATAN_N = 12): x2 = x*x; p = EvalPoly(x2, 32, 12); Z = x * p
    of_load_a(OF_T0)
    a_to_b()
    u(call3="f128_mul")
    z_to_a()
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_ATAN_ARR, d=W_T2, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=PA_ATAN_N, d=W_T3, we=True, fl=False, call2="eval_poly")
    z_to_a()
    of_load_b(OF_T0)
    u(call3="f128_mul")
    # if add_pi6 (bit 1): Z += pi/6; if add_pi4 (bit 2): Z += pi/4
    of_store_z(OF_T0)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_AND, a=W_T0, bsel=BSEL_IMM, imm=2, d=W_T0, we=True, fl=True)
    u(branch="fpa_npi6", cond=BC_Z)
    of_load_a(OF_T0)
    of_load_b(OF_PI6)
    u(call3="f128_add")
    of_store_z(OF_T0)
    u.lbl("fpa_npi6")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_AND, a=W_T0, bsel=BSEL_IMM, imm=4, d=W_T0, we=True, fl=True)
    u(branch="fpa_npi4", cond=BC_Z)
    of_load_a(OF_T0)
    of_load_b(OF_PI4)
    u(call3="f128_add")
    of_store_z(OF_T0)
    u.lbl("fpa_npi4")
    # Reload Z from OF_T0 (fall into fpa_done_poly)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T0, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_HI, d=W_F0, we=True, sf=(0, SFOP_SIGNOF))
    u(din=DIN_OF_LO, d=W_F1, we=True)
    u(din=DIN_OF_EXP, d=W_T4, we=True)
    u.lbl("fpa_done_poly")
    # if swap (bit 0): Z = pi/2 - Z
    of_store_z(OF_T0)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_AND, a=W_T0, bsel=BSEL_IMM, imm=1, d=W_T0, we=True, fl=True)
    u(branch="fpa_nsw", cond=BC_Z)
    of_load_a(OF_PI2)
    of_load_b(OF_T0)
    u(call3="f128_sub")
    of_store_z(OF_T0)
    u.lbl("fpa_nsw")
    # 57 (A2): the result is rounded ONCE.  aSign (x < 0): theta <- pi - theta in f128; the
    # sign of y (bSign, bit 4) goes into SF0 (f128_to_extF80 takes Z = {F0, F1, T4} and the
    # sign in SF0); then f128_to_extF80.  Was: f128_to_extF80 first, then pi - |r| formed
    # again in 80-bit (extF80_add / extF80_sub with the 64-bit pi): two roundings, 0.98 ulp
    # from the exact value, and the sign of y applied after the rounding (wrong direction in
    # the directed modes).  Z = theta >= 0 here; the flags are in OF_T4.exp.
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T2, we=True, comment="T2 = flags {bSign(b4), aSign(b3), ...}")
    u(alu=ALU_AND, a=W_T2, bsel=BSEL_IMM, imm=0x10, d=W_T0, we=True, fl=True, sf=(0, SFOP_NZ),
      comment="SF0 = bSign (sign of y)")
    u(alu=ALU_AND, a=W_T2, bsel=BSEL_IMM, imm=0x08, d=W_T0, we=True, fl=True)
    u(branch="fpa_fin", cond=BC_Z, comment="aSign == 0 -> theta stands")
    of_load_a(OF_PI)
    of_load_b(OF_T0)
    u(call3="f128_sub", comment="aSign: theta <- pi - theta (f128)")
    # the f128 routines use the SF flags: bSign once more for the result
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T2, we=True)
    u(alu=ALU_AND, a=W_T2, bsel=BSEL_IMM, imm=0x10, d=W_T0, we=True, fl=True, sf=(0, SFOP_NZ),
      comment="SF0 = bSign")
    u.lbl("fpa_fin")
    u(call="f128_to_extF80")
    u(goto="tr_pop_memc_pe")
    # FPATAN special cases (pi, pi/2, pi/4, 3pi/4, 0)
    u.lbl("fpa_binf")
    u(branch="fpa_bi_ai", cond=BC_CLS, cls=(0, CLS_INF, CLT_EQ))
    u(fde=True, fcond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ))
    u(goto="fpa_pi2_sp")
    u.lbl("fpa_bi_ai")
    u(branch="fpa_3pi4_sp", cond=BC_SF, imm=1)
    u(goto="fpa_pi4_sp")
    u.lbl("fpa_ainf")
    u(fde=True, fcond=BC_CLS, cls=(1, CLS_DEN, CLT_EQ))
    u(goto="fpa_pi_or_0")
    u.lbl("fpa_bzero")
    u(fde=True, fcond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ))
    u.lbl("fpa_pi_or_0")
    u(branch="fpa_pi_sp", cond=BC_SF, imm=1, comment="aSign == 1 -> bSign * pi")
    u(sf=(0, SFOP_SIGNB), goto="tr_pop_zero", comment="aSign == 0 -> bSign * 0")
    # Exact rounded PI constants at PC=80 (softfloat_roundPackToExtF80(bSign, exp, HI, LO, 80)):
    u.lbl("fpa_pi_sp")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x4000, d=W_T4, we=True, fl=False, goto="fpa_pi_ld")
    u.lbl("fpa_pi2_sp")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False, goto="fpa_pi_ld")
    u.lbl("fpa_pi4_sp")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFE, d=W_T4, we=True, fl=False)
    u.lbl("fpa_pi_ld")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_PI_RED, d=IO_OFA, we=True, fl=False, sf=(0, SFOP_SIGNB))
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False, goto="fpa_c_rp")
    u.lbl("fpa_3pi4_sp")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_3PI4, d=IO_OFA, we=True, fl=False, sf=(0, SFOP_SIGNB))
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x4000, d=W_T4, we=True, fl=False)
    u.lbl("fpa_c_rp")
    u(din=DIN_OF_HI, d=W_F0, we=True)
    u(din=DIN_OF_LO, d=W_F1, we=True)
    u(fx=FX_MODE, imm=MODE_PC64)
    u(a=W_ZERO, b=W_F1, shamt=SH_IMM, imm=-4, shen=True, shfs=True)
    u(alu=ALU_OR, a=W_F0, bsel=BSEL_Y, d=W_F0, we=True, fl=False)
    u(sf=(4, SFOP_CLR), call2="rp")
    u(goto="tr_pop_memc")

    # ========================================================================
    # 5. D9 FE FSIN, D9 FF FCOS, D9 FB FSINCOS, D9 F2 FPTAN (literal Bochs fsincos.cc)
    # Unified trig front-end uses OF_T4.exp to store trig_mode:
    #   0 = FSIN, 1 = FCOS, 2 = FSINCOS, 3 = FPTAN
    # ========================================================================
    u.lbl("fsin")
    u(fx=FX_CC, imm=(CCSRC_IMM << 4) | 0, alu=ALU_ZERO, d=W_T3, we=True, fl=False, goto="trig_go", comment="FSIN: C2<-0, mode=0")
    u.lbl("fcos")
    u(fx=FX_CC, imm=(CCSRC_IMM << 4) | 0, comment="FCOS: C2<-0")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T3, we=True, fl=False, goto="trig_go", comment="mode=1")
    u.lbl("fsincos")
    u(fx=FX_CC, imm=(CCSRC_IMM << 4) | 0, comment="FSINCOS: C2<-0")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=2, d=W_T3, we=True, fl=False, goto="trig_go", comment="mode=2")
    u.lbl("fptan")
    u(fx=FX_CC, imm=(CCSRC_IMM << 4) | 0, comment="FPTAN: C2<-0")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=3, d=W_T3, we=True, fl=False, comment="mode=3")

    u.lbl("trig_go")
    # Save mode (0..3) in OF_T4.exp; SF0 = aSign
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFW, we=True, fl=False, sf=(0, SFOP_SIGNA))
    u(alu=ALU_A, a=W_T3, d=IO_OFD_ES, we=True, fl=False)
    u(fx=FX_OFWR, comment="OF_T4.exp <- trig mode (0=sin,1=cos,2=sincos,3=tan)")
    # Specials: unsupported -> IE + QNaN; NaN -> quiet/pass; +-inf -> IE + QNaN
    u(branch="tr_inv", cond=BC_AUNSUP)
    u(branch="tr_nan", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_NAN))
    u(branch="tr_inv", cond=BC_CLS, cls=(0, CLS_INF, CLT_EQ))
    u(branch="tr_zero", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ))
    # Load sig -> F0, exp -> T4 (den/pden -> 1)
    u(din=DIN_STA_SIG, d=W_F0, we=True, cap=1, din_a=DIN_STA_ESD)
    u(alu=ALU_A, ca=True, d=W_T4, we=True, fl=False)
    u(branch="tr_den", cond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ))
    u.lbl("tr_norm")
    # expDiff = aExp - 0x3FFF: if >= 63 -> out-of-range (C2 = 1, no stack change, no flags!)
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x3FFF, d=W_T0, we=True, fl=False, comment="T0 = expDiff")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=63, d=W_T1, we=True, fl=True, branch="tr_oor", cond=BC_NS,
      comment="expDiff >= 63 -> C2 = 1")
    # Defer PE to writeback (so unmasked DE from subnormal f128_to_extF80 suppresses PE)
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=1, d=W_T1, we=True, fl=True,
      branch="tr_nored", cond=BC_S, comment="expDiff < -1 -> no reduction")
    # Reduction needed (-1 <= expDiff <= 62): call red_trig(F0=aSig0, T4=expDiff, SF0=aSign)
    u(alu=ALU_A, a=W_T0, d=W_T4, we=True, fl=False, call2="red_trig",
      comment="F0:F1 = rSig0:rSig1, SF0 = zSign, T3 = q & 3")
    # r = f128_normpack(sign=0, exp_true=0x3FFF, F0, F1); save zSign (SF0) & q (T3) in OF_T5.exp!
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=0, d=W_T0, we=True, fl=False, comment="T0 = zSign")
    u(a=W_T0, b=W_ZERO, shamt=SH_IMM, imm=-2, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_OR, a=W_T3, b=W_T0, d=W_T3, we=True, fl=False, comment="T3 = {zSign(b2), q[1:0]}")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFW, we=True, fl=False)
    u(alu=ALU_A, a=W_T3, d=IO_OFD_ES, we=True, fl=False)
    u(fx=FX_OFWR, comment="OF_T5.exp <- {zSign(b2), q[1:0]}")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False, sf=(0, SFOP_CLR), call3="f128_normpack")
    u(goto="tr_approx")
    # expDiff < -1: if expDiff <= -68 -> tiny_argument; else r = f128_normpack(0, aExp, aSig0, 0), q = 0
    u.lbl("tr_nored")
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=67, d=W_T1, we=True, fl=True, branch="tr_tiny_norm", cond=BC_S,
      comment="expDiff <= -68 -> tiny")
    # Save {zSign=aSign(b2), q=0} in OF_T5.exp
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=0, d=W_T0, we=True, fl=False)
    u(a=W_T0, b=W_ZERO, shamt=SH_IMM, imm=-2, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFW, we=True, fl=False)
    u(alu=ALU_A, a=W_T0, d=IO_OFD_ES, we=True, fl=False)
    u(fx=FX_OFWR)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False, sf=(0, SFOP_CLR), call3="f128_normpack",
      comment="r = f128_normpack(0, aExp, aSig0, 0)")

    # ---- Polynomial approximation (Z = r >= 0; OF_T4.exp = mode, OF_T5.exp = {zSign(b2), q[1:0]}) ----
    u.lbl("tr_approx")
    of_store_z(OF_T0)                                  # OF_T0 = r
    z_to_a()
    a_to_b()
    u(call3="f128_mul", comment="r2 = r * r")
    of_store_z(OF_T1)                                  # OF_T1 = r2 (shared by sin & cos!)
    # Check mode: 0=FSIN, 1=FCOS, 2=FSINCOS, 3=FPTAN
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=2, d=W_T1, we=True, fl=True, branch="tr_two", cond=BC_NS,
      comment="mode >= 2 -> FSINCOS or FPTAN (need BOTH sin_r and cos_r)")
    # Single result (FSIN mode=0 or FCOS mode=1):
    # q_eff = (aSign ? -q : q) + mode (fsincos.cc:304-306!)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_A, a=W_T0, d=W_T2, we=True, fl=False, comment="T2 = mode (0 or 1)")
    u(din=DIN_OF_EXP, d=W_T3, we=True, sf=(1, SFOP_SIGNA), comment="T3 = {zSign(b2), q[1:0]} ; SF1 = aSign")
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=3, d=W_T1, we=True, fl=False, comment="T1 = q")
    u(branch="tr_s_pa", cond=BC_NSF, imm=1)
    u(alu=ALU_RSUB, a=W_T1, b=W_ZERO, d=W_T1, we=True, fl=False, comment="aSign -> q = -q")
    u.lbl("tr_s_pa")
    u(alu=ALU_ADD, a=W_T1, b=W_T2, d=W_T1, we=True, fl=False, comment="q_eff = q + mode")
    u(alu=ALU_AND, a=W_T1, bsel=BSEL_IMM, imm=3, d=W_T1, we=True, fl=False)
    # neg = (q_eff & 1) ? 0 : zSign; if (q_eff & 2) neg = !neg
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=4, d=W_T0, we=True, fl=True, sf=(5, SFOP_NZ), comment="SF5 = zSign")
    u(alu=ALU_AND, a=W_T1, bsel=BSEL_IMM, imm=1, d=W_T2, we=True, fl=True, comment="test q_eff & 1")
    u(branch="tr_s_cos", cond=BC_NZ, comment="q_eff & 1 -> poly_cos (neg starts 0)")
    # poly_sin: r * EvalPoly(r2, sin_arr, 11)
    u(alu=ALU_AND, a=W_T1, bsel=BSEL_IMM, imm=2, d=W_T0, we=True, fl=True)
    u(branch="tr_s_sin_go", cond=BC_Z)
    u(sf=(7, SFOP_1))
    u(sf=(5, SFOP_XOR), imm=(5 << 3) | 7, comment="q_eff & 2 -> flip neg")
    u.lbl("tr_s_sin_go")
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=5, d=W_T0, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFW, we=True, fl=False)
    u(alu=ALU_A, a=W_T0, d=IO_OFD_ES, we=True, fl=False)
    u(fx=FX_OFWR, comment="OF_T5.exp <- final neg")
    of_load_a(OF_T1)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_SIN_ARR, d=W_T2, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=11, d=W_T3, we=True, fl=False, call2="eval_poly")
    z_to_a()
    of_load_b(OF_T0)
    u(call3="f128_mul", next="tr_s_fin")
    u.lbl("tr_s_cos")
    # poly_cos: EvalPoly(r2, cos_arr, 11); neg = (q_eff & 2) != 0
    u(alu=ALU_AND, a=W_T1, bsel=BSEL_IMM, imm=2, d=W_T0, we=True, fl=True)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFW, we=True, fl=False, sf=(5, SFOP_NZ))
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=5, d=IO_OFD_ES, we=True, fl=False)
    u(fx=FX_OFWR, comment="OF_T5.exp <- final neg")
    of_load_a(OF_T1)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_COS_ARR, d=W_T2, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=11, d=W_T3, we=True, fl=False, call2="eval_poly")
    u.lbl("tr_s_fin")
    # Round positive Z to ext80 FIRST, THEN negate if OF_T5.exp != 0!
    u(call="f128_to_extF80")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True)
    u(branch="tr_s_neg", cond=BC_NZ)
    u(fx=FX_END, wd=WD_STB, stkb=6, fpe=True, res=True, done=True)
    u.lbl("tr_s_neg")
    u(fx=FX_END, wd=WD_STB_NEG, stkb=6, fpe=True, res=True, done=True)

    # ---- Two-poly path (mode 2 = FSINCOS, mode 3 = FPTAN): compute sin_r -> OF_T2, cos_r -> OF_T3 ----
    u.lbl("tr_two")
    of_load_a(OF_T1)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_SIN_ARR, d=W_T2, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=11, d=W_T3, we=True, fl=False, call2="eval_poly")
    z_to_a()
    of_load_b(OF_T0)
    u(call3="f128_mul")
    of_store_z(OF_T2)                                  # OF_T2 = sin_r
    of_load_a(OF_T1)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_COS_ARR, d=W_T2, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=11, d=W_T3, we=True, fl=False, call2="eval_poly")
    of_store_z(OF_T3)                                  # OF_T3 = cos_r
    # Distinguish FSINCOS (2) vs FPTAN (3)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=3, d=W_T0, we=True, fl=True)
    u(branch="tr_tan_fin", cond=BC_Z, comment="mode == 3 -> FPTAN")
    # FSINCOS: q_eff = aSign ? -q : q; sin_res uses q_eff, cos_res uses q_eff + 1!
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFA, we=True, fl=False, sf=(1, SFOP_SIGNA))
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T3, we=True, comment="T3 = {zSign(b2), q[1:0]}")
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=3, d=W_T1, we=True, fl=False)
    u(branch="tr_sc_pa", cond=BC_NSF, imm=1)
    u(alu=ALU_RSUB, a=W_T1, b=W_ZERO, d=W_T1, we=True, fl=False)
    u.lbl("tr_sc_pa")
    u(alu=ALU_AND, a=W_T1, bsel=BSEL_IMM, imm=3, d=W_T1, we=True, fl=False, comment="T1 = q_eff & 3")
    # Save {zSign(b2), q_eff[1:0]} back into OF_T5.exp
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=4, d=W_T0, we=True, fl=False)
    u(alu=ALU_OR, a=W_T0, b=W_T1, d=W_T3, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFW, we=True, fl=False)
    u(alu=ALU_A, a=W_T3, d=IO_OFD_ES, we=True, fl=False)
    u(fx=FX_OFWR, goto="tr_sc_wr")

    # FPTAN: q & 1 -> cos_r / sin_r and flip zSign; else sin_r / cos_r!
    u.lbl("tr_tan_fin")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T3, we=True, comment="T3 = {zSign(b2), q[1:0]}")
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=1, d=W_T0, we=True, fl=True)
    u(branch="tr_tan_odd", cond=BC_NZ)
    # q even: sin_r / cos_r, sign = zSign (bit 2 of T3)
    of_load_a(OF_T2)
    of_load_b(OF_T3)
    u(call3="f128_div", next="tr_tan_pack")
    u.lbl("tr_tan_odd")
    # q odd: cos_r / sin_r, flip zSign (bit 2 of OF_T5.exp)
    u(alu=ALU_XOR, a=W_T3, bsel=BSEL_IMM, imm=4, d=W_T3, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFW, we=True, fl=False)
    u(alu=ALU_A, a=W_T3, d=IO_OFD_ES, we=True, fl=False)
    u(fx=FX_OFWR)
    of_load_a(OF_T3)
    of_load_b(OF_T2)
    u(call3="f128_div")
    u.lbl("tr_tan_pack")
    u(call="f128_to_extF80")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_AND, a=W_T0, bsel=BSEL_IMM, imm=4, d=W_T0, we=True, fl=True)
    u(branch="tr_tan_neg", cond=BC_NZ)
    u(fx=FX_STKWR, imm=0, wd=WD_STB, stkb=6, fpe=True, res=True, comment="ST(0) <- +tan(x) + PE")
    u(goto="tr_push_one")
    u.lbl("tr_tan_neg")
    u(fx=FX_STKWR, imm=0, wd=WD_STB_NEG, stkb=6, fpe=True, res=True, comment="ST(0) <- -tan(x) + PE")
    u.lbl("tr_push_one")
    u(din=DIN_ONE, d=W_F0, we=True, sf=(0, SFOP_CLR))
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False)
    u(fx=FX_PUSHA, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, done=True, comment="push +1.0")

    # ---- FSINCOS writeback (tr_sc_wr): uses OF_T2=sin_r, OF_T3=cos_r, OF_T5.exp={zSign(b2), q_eff[1:0]} ----
    u.lbl("tr_sc_wr")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T3, we=True, comment="T3 = {zSign(b2), q_eff[1:0]}")
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=1, d=W_T0, we=True, fl=True)
    u(branch="tr_sc_odd", cond=BC_NZ, comment="q_eff odd: sin_y uses cos_r, cos_y uses sin_r")
    # q_eff even (0 or 2): sin_y = +-sin_r (neg = zSign ^ (q_eff>>1)), cos_y = +-cos_r (neg = q_eff>>1)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T2, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_HI, d=W_F0, we=True, sf=(0, SFOP_CLR))
    u(din=DIN_OF_LO, d=W_F1, we=True)
    u(din=DIN_OF_EXP, d=W_T4, we=True, call="f128_to_extF80")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T3, we=True)
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=4, d=W_T0, we=True, fl=True, sf=(5, SFOP_NZ), comment="SF5 = zSign")
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=2, d=W_T1, we=True, fl=True, sf=(6, SFOP_NZ), comment="SF6 = (q_eff>>1)")
    u(sf=(5, SFOP_XOR), imm=(5 << 3) | 6, comment="SF5 = zSign ^ (q_eff>>1)")
    u(branch="tr_sc_e_sn", cond=BC_SF, imm=5)
    u(fx=FX_STKWR, imm=0, wd=WD_STB, stkb=6, fpe=True, res=True, goto="tr_sc_e_c")
    u.lbl("tr_sc_e_sn")
    u(fx=FX_STKWR, imm=0, wd=WD_STB_NEG, stkb=6, fpe=True, res=True)
    u.lbl("tr_sc_e_c")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T3, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_HI, d=W_F0, we=True, sf=(0, SFOP_CLR))
    u(din=DIN_OF_LO, d=W_F1, we=True)
    u(din=DIN_OF_EXP, d=W_T4, we=True, call="f128_to_extF80")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T3, we=True)
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=2, d=W_T0, we=True, fl=True)
    u(branch="tr_sc_pneg", cond=BC_NZ)
    u(fx=FX_PUSHA, wd=WD_STB, stkb=6, done=True)
    # q_eff odd (1 or 3):
    #   sin_y uses cos_r with neg = (q_eff == 3) = ((q_eff & 2) != 0)
    #   cos_y uses sin_r with q+1 = 2 or 0 -> neg = zSign ^ (((q_eff + 1) & 2) != 0) = zSign ^ ((q_eff & 2) == 0)!
    u.lbl("tr_sc_odd")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T3, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_HI, d=W_F0, we=True, sf=(0, SFOP_CLR))
    u(din=DIN_OF_LO, d=W_F1, we=True)
    u(din=DIN_OF_EXP, d=W_T4, we=True, call="f128_to_extF80")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T3, we=True)
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=2, d=W_T0, we=True, fl=True)
    u(branch="tr_sc_o_sn", cond=BC_NZ)
    u(fx=FX_STKWR, imm=0, wd=WD_STB, stkb=6, fpe=True, res=True, goto="tr_sc_o_c")
    u.lbl("tr_sc_o_sn")
    u(fx=FX_STKWR, imm=0, wd=WD_STB_NEG, stkb=6, fpe=True, res=True)
    u.lbl("tr_sc_o_c")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T2, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_HI, d=W_F0, we=True, sf=(0, SFOP_CLR))
    u(din=DIN_OF_LO, d=W_F1, we=True)
    u(din=DIN_OF_EXP, d=W_T4, we=True, call="f128_to_extF80")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T5, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T3, we=True)
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=4, d=W_T0, we=True, fl=True, sf=(5, SFOP_NZ), comment="SF5 = zSign")
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=2, d=W_T1, we=True, fl=True, sf=(6, SFOP_Z), comment="SF6 = ((q_eff+1)&2)!=0")
    u(sf=(5, SFOP_XOR), imm=(5 << 3) | 6)
    u(branch="tr_sc_pneg", cond=BC_SF, imm=5)
    u(fx=FX_PUSHA, wd=WD_STB, stkb=6, done=True)
    u.lbl("tr_sc_pneg")
    u(fx=FX_PUSHA, wd=WD_STB_NEG, stkb=6, done=True)

    # ---- Trig special cases (OOR, denormal/pden, tiny normal, zero, NaN, invalid) ----
    u.lbl("tr_oor")
    u(fx=FX_C2, done=True, comment="|x| >= 2^63 -> C2 = 1, stack untouched, no flags")
    u.lbl("tr_den")
    # Denormal or pseudo-denormal (fsincos.cc:258-272, 380-390):
    # Raise DE always; if bit 63 == 1 (pden), normalise to exp=1 and continue into tr_norm (hits tiny_norm: DE|PE, no UE)!
    # If bit 63 == 0 (true denormal): DE | PE (and UE for FSIN/FSINCOS/FPTAN, NOT FCOS!), return a / +1.0!
    u(fde=True, branch="tr_norm", cond=BC_AIB, comment="DE ; pden -> exp=1 -> tr_norm")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=1, d=W_T1, we=True, fl=True)
    u(branch="tr_den_cos", cond=BC_Z, comment="FCOS true denormal: DE | PE (no UE!), +1.0")
    u(fue=True, fpe=True, branch="tr_den_sin", cond=BC_S, comment="FSIN true denormal: DE | PE | UE, pass a")
    # FSINCOS (2) or FPTAN (3): ST(0) <- a (unchanged true denormal), push +1.0!
    u(fx=FX_STKWR, imm=0, wd=WD_STA, res=True, goto="tr_push_one")
    u.lbl("tr_den_sin")
    u(fx=FX_END, wd=WD_STA, res=True, done=True)
    u.lbl("tr_den_cos")
    u(din=DIN_ONE, d=W_F0, we=True, sf=(0, SFOP_CLR))
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False)
    u(fx=FX_END, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, fpe=True, res=True, done=True)

    u.lbl("tr_tiny_norm")
    # expDiff <= -68 (normal or normalized pden with {SF0, T4, F0}): PE already set!
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=1, d=W_T1, we=True, fl=True)
    u(branch="tr_den_cos", cond=BC_Z, comment="FCOS tiny -> +1.0 + PE")
    u(branch="tr_tn_sin", cond=BC_S, comment="FSIN tiny -> {SF0, T4, F0} + PE")
    u(fx=FX_STKWR, imm=0, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, fpe=True, res=True, goto="tr_push_one")
    u.lbl("tr_tn_sin")
    u(fx=FX_END, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, fpe=True, res=True, done=True)

    u.lbl("tr_zero")
    # +-0 (no PE!): FSIN -> +-0, FCOS -> +1.0, FSINCOS -> ST1=+-0 / ST0=+1.0, FPTAN -> ST1=+-0 / ST0=+1.0
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=1, d=W_T1, we=True, fl=True)
    u(branch="tr_z_cos", cond=BC_Z)
    u(branch="sq_zero", cond=BC_S, comment="FSIN(+-0) -> +-0")
    u(fx=FX_STKWR, imm=0, wd=WD_STA, res=True, goto="tr_push_one")
    u.lbl("tr_z_cos")
    u(din=DIN_ONE, d=W_F0, we=True, sf=(0, SFOP_CLR))
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False)
    u(fx=FX_END, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, res=True, done=True)

    u.lbl("tr_inv")
    # Invalid (+-inf / unsupported): FSIN/FCOS -> unsup (ST0<-QNAN+IE); FSINCOS/FPTAN -> ST0<-QNAN, push QNAN!
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=2, d=W_T0, we=True, fl=True, branch="unsup", cond=BC_S)
    u(fx=FX_STKWR, imm=0, wd=WD_QNAN, fie=True, res=True, comment="FSINCOS/FPTAN invalid: IE + QNaN, push QNaN")
    u(fx=FX_PUSHA, wd=WD_QNAN, done=True)

    u.lbl("tr_nan")
    # NaN: FSIN/FCOS -> sq_nan; FSINCOS/FPTAN -> quiet sNaN + IE, write ST(0), push SAME quieted NaN!
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_T4, d=IO_OFA, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False)
    u(din=DIN_OF_EXP, d=W_T0, we=True)
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=2, d=W_T0, we=True, fl=True, branch="sq_nan", cond=BC_S)
    u(branch="tr_nan_q", cond=BC_CLS, cls=(0, CLS_QNAN, CLT_EQ))
    u(fx=FX_STKWR, imm=0, wd=WD_STA_QUIET, fie=True, res=True, comment="sNaN: quiet + IE -> ST(0)")
    u(fx=FX_PUSHA, wd=WD_STA, done=True, comment="push quieted NaN (already written to ST(0)!)")
    u.lbl("tr_nan_q")
    u(fx=FX_STKWR, imm=0, wd=WD_STA, res=True)
    u(fx=FX_PUSHA, wd=WD_STA, done=True)

    u.stkb_default = prev_stkb
