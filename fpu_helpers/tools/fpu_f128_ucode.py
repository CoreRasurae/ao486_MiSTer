# ============================================================================
# fpu_f128_ucode.py - Step 11 microcoded f128 primitives & trig range reduction
#
# Reference (D39): compiled Bochs 3.1 libx87gold.a (softfloat3e f128 +
# fsincos.cc + poly.cc).  Bochs 3.1's s_roundPackToF128.cc sets sigExtra = 0
# and masks sig0 &= 0xFFFFFFFF00000000 (81-bit truncation; RNE applies only
# when a subnormal right-shift shifts non-zero bits out into sigExtra), while
# s_normRoundPackToF128.cc returns full 113 bits directly without masking
# whenever shiftDist >= 0 (lzc >= 15 or sig64 == 0) and 1 <= exp <= 0x7FFE.
#
# Unpacked f128 representation (identical to fpu_opfile.hex entries):
#   sign in SFk (0/1), biased exponent in [14:0] (0=zero/subnormal, 1..7FFE=
#   normal, 7FFF=inf), 128-bit significand {hi[63:0], lo[63:0]} shifted left
#   by 15 relative to IEEE binary128 ({frac64|imp, frac0} << 15) and placed in
#   WRF [67:4] ([3:0] == 0).  In this representation the Bochs 81-bit mask
#   (sig0 &= 0xFFFFFFFF00000000) keeps lo[63:47] = WRF F1[67:51] (top 17 bits).
#
# Calling convention (WRF 16x68, opfile 93..118 scratch):
#   Operand A : A0=hi[67:4], A1=lo[67:4], T1=exp, SF1=sign
#   Operand B : B0=hi[67:4], B1=lo[67:4], T2=exp, SF2=sign
#   Operand C : C0=hi[67:4], C1=lo[67:4], T3=exp, SF3=sign
#   Result  Z : F0=hi[67:4], F1=lo[67:4], T4=exp, SF0=sign
# Call levels:
#   Level 3 (call4/ret4) : f128_mul_prod, f128_rpack, f128_norm1, f128_shr256
#   Level 2 (call3/ret3) : f128_mul, f128_div, f128_add, f128_sub, f128_mulAdd, f128_normpack
#   Level 1 (call2/ret2) : red_trig, eval_poly
#   Level 0 (call/ret)   : f128_to_extF80 (calls rp at level 1)
# ============================================================================
from fpu_isa import *

MODE_PC64 = 3 << 5      # FX_MODE IMM[6:5]: force 64-bit rounding precision (PC = 80)
MODE_RZM = 1 << 7      # FX_MODE IMM[7]: result delivery of the LOG / EXP family (80487):
                        # round-to-nearest is not applied at the extract; the internal
                        # significand, rounded to 68 bits by the microcode (r68), is chopped
                        # to CW.PC - sticky until the command ends


def emit_f128(u):
    # ------------------------------------------------------------------------
    # f128_mul_prod (Level 3, ret4)
    # Exact 128 x 128 -> 256-bit product of A0:A1 * B0:B1 (inputs in [67:4]).
    # Software pipeline (2026-12-18).  PROD is a single register: a product is
    # readable from the 2nd word after its MUL word and is replaced two words
    # after the next MUL word.  The caller issues the first MUL (A1 * B1) and
    # loads SHREG = 132 on its call word; the MUL words here are +2, +4, +6
    # (two words per product), so each product offers its two halves in two
    # consecutive words.  BSEL_PL0 / BSEL_PH0 (RTL) bring a product half to the
    # ALU as a plain [63:0] integer, so the word that stores or accumulates a
    # half consumes it directly (no shifter pass); a MUL word carries the ALU_B
    # store of one half of the previous product.  The carry digits of F1 / F2
    # are taken on the words that mask the limbs: with the window start 132,
    # {F, 0} >> 132 has the limb's nibble [67:64] at [3:0] (an integer digit for
    # the limb above).
    # 15 words incl. the return (were 25 + return; 20 with shifter passes only):
    #   F0 = R0 = lo(aLo*bLo) (kept: the general paths of f128_mulAdd add it),
    #   F1 = hi(aLo*bLo) + lo(aLo*bHi) + lo(aHi*bLo),
    #   F2 = hi(aLo*bHi) + hi(aHi*bLo) + lo(aHi*bHi) + carry(F1),
    #   F3 = hi(aHi*bHi) + carry(F2);  F1 / F2 masked, T1 = MASK64.
    # R3 may need 65 bits: F3's nibble [67:64] holds its bit 64.  SF6 = (R0 != 0)
    # (the sticky of f128_mulAdd's fast sub).
    # The 8th word converts the addend limb C0 >> 4 for f128_mulAdd (a
    # don't-care for f128_mul).
    # Clobbers: F0..F3, T1 (= MASK64), T3, C0, SF6.  Preserves: A0, A1, B0, B1, C1, T0, T2, T4, SF0..5, SF7.
    u.lbl("f128_mul_prod")
    u(a=W_ZERO, din=DIN_ONES64, shb=True, shamt=SH_IMM, imm=-64, wsrc=True, d=W_T1, we=True,
      comment="T1 = MASK64 (ONES64 >> 4, window start 4)")
    u(a=W_A1, b=W_B0, mul=True, alu=ALU_B, bsel=BSEL_PL0, d=W_F0, we=True, fl=True, sf=(6, SFOP_NZ),
      comment="prod <- A1 * B0 (aLo * bHi) ; F0 = R0 = lo(aLo*bLo) ; SF6 = (R0 != 0)")
    u(alu=ALU_B, bsel=BSEL_PH0, d=W_F1, we=True, fl=False, comment="F1 = hi(aLo*bLo)")
    u(a=W_A0, b=W_B1, mul=True, alu=ALU_B, bsel=BSEL_PH0, d=W_F2, we=True, fl=False,
      comment="prod <- A0 * B1 (aHi * bLo) ; F2 = hi(aLo*bHi)")
    u(alu=ALU_ADD, a=W_F1, bsel=BSEL_PL0, d=W_F1, we=True, fl=False, comment="F1 += lo(aLo*bHi)")
    u(a=W_A0, b=W_B0, mul=True, alu=ALU_B, bsel=BSEL_PH0, d=W_T3, we=True, fl=False,
      comment="prod <- A0 * B0 (aHi * bHi) ; T3 = hi(aHi*bLo)")
    u(alu=ALU_ADD, a=W_F1, bsel=BSEL_PL0, d=W_F1, we=True, fl=False, comment="F1 += lo(aHi*bLo)")
    u(a=W_C0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_C0, we=True,
      comment="C0 >> 4 ([63:0], the addend limb of f128_mulAdd; a don't-care for f128_mul)")
    u(alu=ALU_AND, a=W_F1, b=W_T1, d=W_F1, we=True, fl=False, shamt=SH_SHREG, shen=True,
      comment="F1 &= MASK64 ; y_r = carry digit of F1 (window start 132)")
    u(alu=ALU_B, bsel=BSEL_PH0, d=W_F3, we=True, fl=False, comment="F3 = hi(aHi*bHi)")
    u(alu=ALU_ADD, a=W_F2, b=W_T3, d=W_F2, we=True, fl=False, comment="F2 += hi(aHi*bLo)")
    u(alu=ALU_ADD, a=W_F2, bsel=BSEL_Y, d=W_F2, we=True, fl=False, comment="F2 += carry out of F1")
    u(alu=ALU_ADD, a=W_F2, bsel=BSEL_PL0, d=W_F2, we=True, fl=False, comment="F2 += lo(aHi*bHi)")
    u(alu=ALU_AND, a=W_F2, b=W_T1, d=W_F2, we=True, fl=False, shamt=SH_SHREG, shen=True,
      comment="F2 &= MASK64 ; y_r = carry digit of F2")
    u(alu=ALU_ADD, a=W_F3, bsel=BSEL_Y, d=W_F3, we=True, fl=False, ret4=True,
      comment="F3 += carry out of F2 ; return")

    # ------------------------------------------------------------------------
    # f128_norm1 (Level 3, ret4)
    # Normalises non-zero {F0[67:4], F1[67:4]}, subtracting shift count from T4.
    # Returns with F0[67] == 1, F0[3:0] == 0, F1[3:0] == 0, T0 = lzc of F0 (0..63;
    # 64+ if original F0 was 0, signalled by SF6 = 1 iff original F0 == 0).
    # Clobbers only F2 and T0; preserves A, B, C, T1, T2, T3, SF0..5.
    u.lbl("f128_norm1")
    u(alu=ALU_A, a=W_F0, d=W_F0, we=True, fl=True, sf=(6, SFOP_CLR), comment="test F0 == 0 ; SF6 = 0")
    u(branch="fn1_hi0", cond=BC_Z)
    u.lbl("fn1_go")
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_F2, we=True,
      comment="F2 = F0 >> 4 ([63:0]) ; lzc_r <- LZC(F0)")
    u(din=DIN_LZC, d=W_T0, we=True, comment="T0 = lzc (0..63)")
    u(alu=ALU_SUB, a=W_T4, b=W_T0, d=W_T4, we=True, fl=False, comment="T4 -= lzc")
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=4, d=IO_SHREG, we=True, fl=False, comment="SHREG = lzc + 4")
    u(a=W_F2, b=W_F1, shamt=SH_SHREG, ims=True, wsrc=True, d=W_F0, we=True,
      comment="F0[67:4] = ({hi, lo} << lzc)[127:64]")
    u(alu=ALU_B, b=W_T0, d=IO_SHREG, we=True, fl=False, comment="SHREG = lzc")
    u(a=W_F1, b=W_ZERO, shamt=SH_SHREG, ims=True, wsrc=True, d=W_F1, we=True,
      comment="F1[67:4] = (lo << lzc)[63:0]")
    u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0xF, d=W_F2, we=True, fl=False)
    u(alu=ALU_SUB, a=W_F0, b=W_F2, d=W_F0, we=True, fl=False, ret4=True, comment="clear F0[3:0] ; return")
    u.lbl("fn1_hi0")
    u(alu=ALU_A, a=W_F1, d=W_F0, we=True, fl=False, sf=(6, SFOP_1), comment="F0 = F1 ; SF6 = 1 (was hi==0)")
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=64, d=W_T4, we=True, fl=False, goto="fn1_go")

    # ------------------------------------------------------------------------
    # f128_rpack (Level 3, ret4) - literal Bochs s_roundPackToF128.cc
    # Input:  SF0 = sign, T4 = signed exp_true (1..7FFE normal, <=0 tiny, >=7FFF ovf),
    #         F0[67:4] = hi (bit 67 == 1), F1[67:4] = lo.
    # Output: {SF0, T4[14:0], F0[67:4], F1[67:4]} matching libx87gold.a bit-for-bit.
    # Clobbers: T0, F2, F3, SF6.
    # ------------------------------------------------------------------------
    u.lbl("f128_rpack")
    # Bochs s_roundPackToF128.cc:52: sig0 &= 0xFFFFFFFF00000000 -> keep F1[67:51] (17 bits)
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=51, wsrc=True, d=W_F1, we=True)
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=-51, wsrc=True, d=W_F1, we=True,
      comment="Bochs 81-bit mask: F1[50:0] = 0")
    # overflow test first (an ALU word), then the exponent <= 0 test as the
    # conditional return: 4 words for the normal case (were 5)
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x7FFF, d=W_T0, we=True, fl=True,
      branch="f128_rp_ovf", cond=BC_NS, comment="exp >= 0x7FFF: overflow -> inf")
    u(b=W_T4, ret4=True, cond=BC_NTINYB, comment="normal 1..0x7FFE (sigExtra = 0 -> no increment) ; else fall into the subnormal path")
    # Subnormal (T4 <= 0): shift = 1 - T4 >= 1; RNE at bit 19 (lo[15]) from shifted-out sigExtra!
    # Subnormal (T4 <= 0): shift = 1 - T4 >= 1; RNE at bit 19 (lo[15]) from shifted-out sigExtra!
    u.lbl("f128_rp_sub")
    u(alu=ALU_RSUB, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T0, we=True, fl=False, comment="T0 = shift = 1 - exp (>= 1)")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=114, d=W_F2, we=True, fl=True,
      branch="f128_rp_zero", cond=BC_NS, comment="shift >= 114 -> exact 0")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=64, d=W_F2, we=True, fl=True,
      branch="f128_rp_ge64", cond=BC_NS, comment="64 <= shift <= 113")
    # 1 <= shift <= 63
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_F2, we=True, comment="F2 = F0 >> 4 ([63:0])")
    u(alu=ALU_B, b=W_T0, d=IO_SHREG, we=True, fl=False, comment="SHREG = shift (1..63)")
    u(a=W_F2, b=W_F1, shamt=SH_SHREG, shen=True, shfs=True, wsrc=True, d=W_F1, we=True,
      comment="F1[67:19] = new lo, F1[18]=G, |F1[17:0]=R|S")
    u(a=W_ZERO, b=W_F0, shamt=SH_SHREG, wsrc=True, d=W_F0, we=True, comment="F0 = hi >> shift")
    u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0xF, d=W_F2, we=True, fl=False)
    u(alu=ALU_SUB, a=W_F0, b=W_F2, d=W_F0, we=True, fl=False, goto="f128_rp_rne", comment="clear F0[3:0]")
    # 64 <= shift <= 113 (F2 = shift - 64 in 0..49)
    u.lbl("f128_rp_ge64")
    u(alu=ALU_A, a=W_F1, d=W_F1, we=True, fl=True, sf=(6, SFOP_NZ), comment="SF6 = (old F1 != 0)")
    u(alu=ALU_B, b=W_F2, d=IO_SHREG, we=True, fl=False, comment="SHREG = shift - 64 (0..49)")
    u(a=W_ZERO, b=W_F0, shamt=SH_SHREG, shen=True, shfs=True, wsrc=True, d=W_F1, we=True,
      comment="F1 = F0 >> (shift - 64) with jam")
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=6, d=W_F2, we=True, fl=False)
    u(alu=ALU_OR, a=W_F1, b=W_F2, d=W_F1, we=True, fl=False, comment="fold old F1!=0 into sticky bit 0")
    u(alu=ALU_ZERO, d=W_F0, we=True, fl=False)
    # RNE rounding at bit 19 (1 << 19 = 0x80000): G=F1[18], R|S=|F1[17:0], LSB=F1[19]
    u.lbl("f128_rp_rne")
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=-49, wsrc=True, d=W_T0, we=True, comment="T0[67]=F1[18]=G, T0[66:49]=F1[17:0]")
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True, comment="test sigExtra (F1[18:0]) != 0")
    u(fue=True, fpe=True, fcond=BC_NZ, comment="s_roundPackToF128.cc:71: subnormal inexact -> UE | PE")
    u(branch="f128_rp_clrl", cond=BC_NS, comment="G == 0 -> no inc")
    u(a=W_T0, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_T0, we=True, comment="T0[67:50] = F1[17:0]")
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True, comment="test R|S != 0")
    u(branch="f128_rp_inc", cond=BC_NZ, comment="R|S != 0 -> inc")
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=-48, wsrc=True, d=W_T0, we=True, comment="exact tie: T0[67] = F1[19] (LSB)")
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True, branch="f128_rp_clrl", cond=BC_NS, comment="even LSB -> no inc")
    u.lbl("f128_rp_inc")
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=19, wsrc=True, d=W_F1, we=True)
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=-19, wsrc=True, d=W_F1, we=True, comment="clear F1[18:0] before +0x80000")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x8000, d=W_F2, we=True, fl=False)
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F2, we=True, comment="F2 = 1 << 19 (0x80000)")
    u(alu=ALU_ADD, a=W_F1, b=W_F2, d=W_F1, we=True, fl=True, branch="f128_rp_exp", cond=BC_NC,
      comment="F1 += 1 << 19 ; branch if no carry into F0")
    u(alu=ALU_ADD, a=W_F0, bsel=BSEL_IMM, imm=0x10, d=W_F0, we=True, fl=False, goto="f128_rp_exp",
      comment="carry into F0[4]")
    u.lbl("f128_rp_clrl")
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=19, wsrc=True, d=W_F1, we=True)
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=-19, wsrc=True, d=W_F1, we=True, comment="clear F1[18:0]")
    u.lbl("f128_rp_exp")
    u(alu=ALU_A, a=W_F0, d=W_F0, we=True, fl=True, sf=(6, SFOP_S), comment="SF6 = F0[67] (1 iff promoted to exp=1)")
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=6, d=W_T4, we=True, fl=False, ret4=True,
      comment="T4 = 0 (subnormal/0) or 1 (min normal) ; return")
    u.lbl("f128_rp_zero")
    u(alu=ALU_ZERO, d=W_T4, we=True, fl=False, fue=True, fpe=True, comment="shift >= 114 -> +-0 + UE | PE")
    u(alu=ALU_ZERO, d=W_F0, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False, ret4=True)
    # (the overflow block sits after the subnormal path: the fall-through of the
    # conditional return above is the subnormal path)
    u.lbl("f128_rp_ovf")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFF, d=W_T4, we=True, fl=False, foe=True, fpe=True)
    u(alu=ALU_ZERO, d=W_F0, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False, ret4=True, comment="overflow -> +-inf + OE | PE")

    # ------------------------------------------------------------------------
    # f128_mul (Level 2, ret3) - literal Bochs f128_mul.cc
    # Input:  A = {A0, A1, T1, SF1}, B = {B0, B1, T2, SF2}
    # Output: Z = {F0, F1, T4, SF0}
    # ------------------------------------------------------------------------
    u.lbl("f128_mul")
    u(sf=(0, SFOP_XOR), imm=(1 << 3) | 2, comment="SF0 = SF1 ^ SF2")
    # BC_TINYB tests WRF[B] directly: one word per exponent test (were two);
    # the exponent sum is formed on the test words: T4 = (T1 - 0x3FFF) + T2
    u(b=W_T1, branch="fm_anorm", cond=BC_TINYB, alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False,
      comment="T4 = T1 - 0x3FFF ; A exponent == 0: zero or subnormal")
    u.lbl("fm_tb")
    u(b=W_T2, branch="fm_bnorm", cond=BC_TINYB, alu=ALU_ADD, a=W_T4, d=W_T4, we=True, fl=False,
      comment="T4 += T2 ; B exponent == 0: zero or subnormal")
    u.lbl("fm_go")
    u(a=W_A1, b=W_B1, mul=True, alu=ALU_B, bsel=BSEL_IMM, imm=132, d=IO_SHREG, we=True, fl=False,
      call4="f128_mul_prod", comment="Z = A * B (exact 256-bit product; first MUL and SHREG = 132 on this word)")
    # R3 = F3 in [63:0]: its bit 63 is register bit 63, the S flag reads bit 67
    # -> pass R3 << 4 (needed for the result anyway) and test that
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-4, shen=True, comment="y_r = R3 << 4 (in [67:4])")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_F0, we=True, fl=True, branch="fm_ge2", cond=BC_S,
      comment="F0 = R3 ; R3[63] == 1: product >= 2^255")
    # R3[63] == 0: significand <<= 1: F1 = R2 << 4 first (the 1-bit funnel needs
    # the low word in [67:4]), then {R3[62:0], R2[63]} / {R2[62:0], 0} (the low
    # bit R1[63] is masked by rpack anyway)
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True, comment="F1 = R2 << 4")
    u(a=W_F3, b=W_F1, shamt=SH_IMM, imm=-5, wsrc=True, d=W_F0, we=True, comment="F0[67:4] = {R3[62:0], R2[63]}")
    u(alu=ALU_AND, a=W_F0, din=DIN_ONES64, d=W_F0, we=True, fl=False, comment="clear F0[3:0] (R2[58:55])")
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_F1, we=True, call4="f128_rpack",
      comment="F1[67:4] = {R2[62:0], 0}")
    u(ret3=True)
    u.lbl("fm_ge2")
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True, comment="F1 = R2 << 4")
    u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, call4="f128_rpack", comment="T4 += 1")
    u(ret3=True)
    u.lbl("fm_zero")
    u(alu=ALU_ZERO, d=W_T4, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_F0, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False, ret3=True, comment="A == 0 or B == 0 -> +-0")
    # Subnormal A: normalise via f128_norm1 (T4 = 1 -> new T1), then the B exponent test
    u.lbl("fm_anorm")
    u(alu=ALU_OR, a=W_A0, b=W_A1, d=W_T0, we=True, fl=True)
    u(branch="fm_zero", cond=BC_Z, comment="A == 0 -> +-0")
    u(alu=ALU_A, a=W_A0, d=W_F0, we=True, fl=False)
    u(alu=ALU_A, a=W_A1, d=W_F1, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, call4="f128_norm1")
    u(alu=ALU_A, a=W_F0, d=W_A0, we=True, fl=False)
    u(alu=ALU_A, a=W_F1, d=W_A1, we=True, fl=False)
    u(alu=ALU_A, a=W_T4, d=W_T1, we=True, fl=False)
    u(alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False, goto="fm_tb", comment="A normalised ; T4 = T1 - 0x3FFF")
    # Subnormal B: normalise via f128_norm1 (T4 = 1 -> new T2); T4 was formed with the old T2
    u.lbl("fm_bnorm")
    u(alu=ALU_OR, a=W_B0, b=W_B1, d=W_T0, we=True, fl=True)
    u(branch="fm_zero", cond=BC_Z, comment="B == 0 -> +-0")
    u(alu=ALU_A, a=W_B0, d=W_F0, we=True, fl=False)
    u(alu=ALU_A, a=W_B1, d=W_F1, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, call4="f128_norm1")
    u(alu=ALU_A, a=W_F0, d=W_B0, we=True, fl=False)
    u(alu=ALU_A, a=W_F1, d=W_B1, we=True, fl=False)
    u(alu=ALU_A, a=W_T4, d=W_T2, we=True, fl=False)
    u(alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False)
    u(alu=ALU_ADD, a=W_T4, b=W_T2, d=W_T4, we=True, fl=False, goto="fm_go", comment="B normalised ; T4 = T1 + T2 - 0x3FFF")

    # ------------------------------------------------------------------------
    # f128_div (Level 2, ret3) - literal Bochs f128_div.cc via 82-step IU
    # Input:  A = {A0, A1, T1, SF1}, B = {B0, B1, T2, SF2} (B != 0)
    # Output: Z = {F0, F1, T4, SF0} (exact 81-bit floor quotient -> f128_rpack)
    u.lbl("f128_div")
    u(sf=(0, SFOP_XOR), imm=(1 << 3) | 2, comment="SF0 = SF1 ^ SF2")
    # Check A == 0 or subnormal A
    u(alu=ALU_A, a=W_T1, d=W_T1, we=True, fl=True)
    u(branch="fd_anorm", cond=BC_NZ)
    u(alu=ALU_OR, a=W_A0, b=W_A1, d=W_T0, we=True, fl=True)
    u(branch="fm_zero", cond=BC_Z, comment="0 / B -> +-0")
    u(alu=ALU_A, a=W_A0, d=W_F0, we=True, fl=False)
    u(alu=ALU_A, a=W_A1, d=W_F1, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, call4="f128_norm1")
    u(alu=ALU_A, a=W_F0, d=W_A0, we=True, fl=False)
    u(alu=ALU_A, a=W_F1, d=W_A1, we=True, fl=False)
    u(alu=ALU_A, a=W_T4, d=W_T1, we=True, fl=False)
    u.lbl("fd_anorm")
    # Check subnormal B
    u(alu=ALU_A, a=W_T2, d=W_T2, we=True, fl=True)
    u(branch="fd_bnorm", cond=BC_NZ)
    u(alu=ALU_A, a=W_B0, d=W_F0, we=True, fl=False)
    u(alu=ALU_A, a=W_B1, d=W_F1, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, call4="f128_norm1")
    u(alu=ALU_A, a=W_F0, d=W_B0, we=True, fl=False)
    u(alu=ALU_A, a=W_F1, d=W_B1, we=True, fl=False)
    u(alu=ALU_A, a=W_T4, d=W_T2, we=True, fl=False)
    u.lbl("fd_bnorm")
    # T4 = T1 - T2 + 0x3FFE
    u(alu=ALU_SUB, a=W_T1, b=W_T2, d=W_T4, we=True, fl=False)
    u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=0x3FFE, d=W_T4, we=True, fl=False)
    # Load divisor B into iu_d[131:4]: IUD_HI = {4'b0, B0[67:4]}, IUD_LO = {B1[67:4], 4'b0}
    u(a=W_B0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_A, a=W_T0, d=IO_IUD_HI, we=True, fl=False, comment="iu_d[131:68] = B0[67:4]")
    u(alu=ALU_A, a=W_B1, d=IO_IUD_LO, we=True, fl=False, comment="iu_d[67:4] = B1[67:4]")
    # Load dividend A >> 1 into iu_r[130:3]: IUR_HI = {5'b0, A0[67:5]}, IUR_LO = {A0[4], A1[67:4], 3'b0}
    u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_F2, we=True, comment="F2 = A0 >> 4 ([63:0])")
    u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=5, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_A, a=W_T0, d=IO_IUR_HI, we=True, fl=False, comment="iu_r[130:68] = A0[67:5]")
    u(a=W_F2, b=W_A1, shamt=SH_IMM, imm=-67, wsrc=True, d=W_T0, we=True, comment="T0 = {A0[4], A1[67:4], 3'b0}")
    u(alu=ALU_A, a=W_T0, d=IO_IUR_LO, we=True, fl=False)
    # 82-step exact floor quotient (FX_IUGO_PREM -> iu_fold = 0!)
    u(fx=FX_IUGO_PREM, imm=82, comment="82-step IU division (exact floor quotient, no sticky fold)")
    u(wait=True, comment="wait for IU")
    u(din=DIN_IUQ_HI, d=W_F2, we=True, comment="F2[13:0] = iu_q[81:68]")
    u(din=DIN_IUQ_LO, d=W_F3, we=True, comment="F3[67:0] = iu_q[67:0]")
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-54, wsrc=True, d=W_T0, we=True, comment="T0[67] = iu_q[81]")
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True, branch="fd_q81", cond=BC_S, comment="A >= B (iu_q[81] == 1)")
    # iu_q[81] == 0: F0[67:4] = iu_q[80:17] (rshift=13 -> imm=-55), F1[67:51] = iu_q[16:0] (imm=-51)
    u(a=W_F2, b=W_F3, shamt=SH_IMM, imm=-55, wsrc=True, d=W_F0, we=True)
    u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0xF, d=W_T0, we=True, fl=False)
    u(alu=ALU_SUB, a=W_F0, b=W_T0, d=W_F0, we=True, fl=False)
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-51, wsrc=True, d=W_F1, we=True, call4="f128_rpack")
    u(ret3=True)
    u.lbl("fd_q81")
    u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False)
    u(a=W_F2, b=W_F3, shamt=SH_IMM, imm=-54, wsrc=True, d=W_F0, we=True)
    u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0xF, d=W_T0, we=True, fl=False)
    u(alu=ALU_SUB, a=W_F0, b=W_T0, d=W_F0, we=True, fl=False)
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-50, wsrc=True, d=W_F1, we=True, call4="f128_rpack")
    u(ret3=True)

    # ------------------------------------------------------------------------
    # f128_normpack (Level 2, ret3) - literal Bochs s_normRoundPackToF128.cc
    # Input:  SF0 = sign, T4 = exp_b + 16 (signed), F0[67:4] = sig64, F1[67:4] = sig0
    # Output: {SF0, T4[14:0], F0[67:4], F1[67:4]}
    #   If (orig sig64 == 0 || lzc(sig64) >= 15) && 1 <= exp <= 0x7FFE:
    #     returns full 113 bits WITHOUT calling f128_rpack (matches Bochs!).
    #   Else calls f128_rpack (81-bit mask + subnormal / overflow).
    # ------------------------------------------------------------------------
    u.lbl("f128_normpack")
    u(alu=ALU_OR, a=W_F0, b=W_F1, d=W_T0, we=True, fl=True)
    u(branch="fm_zero", cond=BC_Z, comment="0 -> +-0")
    u(call4="f128_norm1", comment="normalise {F0, F1}, T4 -= shift, T0 = lzc, SF6 = (orig F0 == 0)")
    # Check if shiftDist >= 0 (SF6 == 1 OR T0 >= 15) AND 1 <= T4 <= 0x7FFE
    u(branch="fnp_nomask", cond=BC_SF, imm=6, comment="orig sig64 == 0 -> shiftDist >= 0")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=15, d=W_F2, we=True, fl=True,
      branch="fnp_rpack", cond=BC_S, comment="lzc < 15 -> shiftDist < 0 -> rpack (81-bit mask)")
    u.lbl("fnp_nomask")
    u(b=W_T4, branch="fnp_rpack", cond=BC_TINYB, comment="exp <= 0 -> rpack")
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x7FFF, d=W_F2, we=True, fl=True,
      branch="fnp_rpack", cond=BC_NS, comment="exp >= 0x7FFF -> rpack")
    u(ret3=True, comment="direct return with full 113 bits (s_normRoundPackToF128.cc:63)")
    u.lbl("fnp_rpack")
    u(call4="f128_rpack")
    u(ret3=True)

    # ------------------------------------------------------------------------
    # f128_to_extF80 (Level 0, ret) - literal Bochs f128_to_extF80.cc
    # Input:  SF0 = sign, T4 = exp (0..7FFF), F0[67:4] = hi, F1[67:4] = lo
    # Output: ext80 result in memc (via rp with MODE_PC64 forced!), flags in SW.
    # ------------------------------------------------------------------------
    u.lbl("f128_to_extF80")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T3, we=True, fl=False, comment="T3 = 1: DE for a subnormal f128")
    u(goto="f2x_cvt")
    # 57 (A4): the same conversion for a tiny RESULT: no DE (x87 sets DE for denormal
    # operands; a denormal 80-bit result raises UE / PE only) - the tiny-argument paths of
    # F2XM1 and FYL2XP1 end here (before: integer paths with softfloat_roundPackToExtF80)
    u.lbl("f128_to_extF80_tiny")
    u(alu=ALU_ZERO, d=W_T3, we=True, fl=False, comment="T3 = 0: no DE")
    u.lbl("f2x_cvt")
    # Result extract of the transcendental routines: a full 64-bit significand
    # whatever CW.PC says (the reference behaviour, like the golden model's
    # f128_to_extF80 at precision 80), rounded as CW.RC says - except for the
    # LOG / EXP family (F2XM1, FYL2X, FYL2XP1), whose entry sets FX_MODE IMM[7]
    # (MODE_RZM, sticky): the 80487 delivers those results chopped from its
    # 68-bit internal significand (MCPDIAG: the F2XM1 chain log10(2) ->
    # ...61BC and the FYL2XP1 fingerprint c2 = ...B37B are exactly
    # chop(rne68(exact)), while the FPATAN chain of the same fingerprint is
    # round-to-nearest at 64 bits).  The 68-bit rounding is done by the caller
    # (r68 in fpu_trans_ucode.py); this word keeps IMM[7] as it is (the mode
    # register only ever sets that bit).
    u(fx=FX_MODE, imm=MODE_PC64, comment="full 64-bit result, whatever CW.PC says (rounding: CW.RC, or chop for the LOG / EXP family)")
    u(alu=ALU_A, a=W_T4, d=W_T4, we=True, fl=True)
    u(branch="f2x_nz", cond=BC_NZ)
    # T4 == 0: zero or subnormal f128
    u(alu=ALU_OR, a=W_F0, b=W_F1, d=W_T0, we=True, fl=True)
    u(branch="f2x_zero", cond=BC_Z)
    u(alu=ALU_A, a=W_T3, d=W_T3, we=True, fl=True)
    u(branch="f2x_node", cond=BC_Z)
    u(fde=True, alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, call4="f128_norm1",
      comment="subnormal f128: DE + normalise")
    u(goto="f2x_pack")
    u.lbl("f2x_node")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, call4="f128_norm1",
      comment="subnormal f128: normalise (tiny result, no DE)")
    u.lbl("f2x_nz")
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x7FFF, d=W_T0, we=True, fl=True,
      branch="f2x_inf", cond=BC_NS, comment="exp == 0x7FFF -> +-inf")
    u.lbl("f2x_pack")
    # Fold F1[67:4] (lo[63:0]) into F0[3:0] = {lo[63], lo[62], lo[61], |lo[60:0]}
    u(a=W_ZERO, b=W_F1, shamt=SH_IMM, imm=-4, shen=True, shfs=True,
      comment="y_r[3:0] = {lo[63], lo[62], lo[61], |lo[60:0]}")
    u(alu=ALU_OR, a=W_F0, bsel=BSEL_Y, d=W_F0, we=True, fl=False)
    u(alu=ALU_A, a=W_T4, d=W_T4, we=True, fl=True, sf=(4, SFOP_S), call2="rp",
      comment="SF4 = (exp < 0) ; call rp at PC=64 -> result in memc")
    u(ret=True)
    u.lbl("f2x_zero")
    u(fx=FX_MEMC, wd=WD_ZERO, ret=True)
    u.lbl("f2x_inf")
    u(din=DIN_ONE, d=W_F0, we=True)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFF, d=W_T4, we=True, fl=False)
    u(fx=FX_MEMC, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, ret=True)

    # ------------------------------------------------------------------------
    # f128_shr256 (Level 3, ret4)
    # Right-shifts 256-bit {B0, B1, A0, A1} (limbs in [63:0]) by T0 >= 0,
    # folding any shifted-out non-zero bit into A1[0].  Requires T1 = MASK64.
    # Preserves: F0..F3, C0, C1, T1, T3, T4, SF0..5.  Clobbers: T0, T2, SF6.
    # ------------------------------------------------------------------------
    u.lbl("f128_shr256")
    u(sf=(6, SFOP_CLR), comment="SF6 = sticky = 0")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=256, d=W_T2, we=True, fl=True,
      branch="fsh_ge256", cond=BC_NS, comment="T0 >= 256 -> all bits to sticky")
    u.lbl("fsh_c64")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=64, d=W_T2, we=True, fl=True,
      branch="fsh_fine", cond=BC_S, comment="T0 < 64 -> fine shift")
    u(alu=ALU_A, a=W_A1, d=W_A1, we=True, fl=True)
    u(branch="fsh_c64_n", cond=BC_Z)
    u(sf=(6, SFOP_1))
    u.lbl("fsh_c64_n")
    u(alu=ALU_A, a=W_A0, d=W_A1, we=True, fl=False)
    u(alu=ALU_A, a=W_B1, d=W_A0, we=True, fl=False)
    u(alu=ALU_A, a=W_B0, d=W_B1, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_B0, we=True, fl=False)
    u(alu=ALU_A, a=W_T2, d=W_T0, we=True, fl=False, goto="fsh_c64")
    u.lbl("fsh_ge256")
    u(alu=ALU_OR, a=W_B0, b=W_B1, d=W_T2, we=True, fl=False)
    u(alu=ALU_OR, a=W_T2, b=W_A0, d=W_T2, we=True, fl=False)
    u(alu=ALU_OR, a=W_T2, b=W_A1, d=W_T2, we=True, fl=True)
    u(alu=ALU_ZERO, d=W_B0, we=True, fl=False, sf=(6, SFOP_NZ))
    u(alu=ALU_ZERO, d=W_B1, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_A0, we=True, fl=False)
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=6, d=W_A1, we=True, fl=False, ret4=True)
    u.lbl("fsh_fine")
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True)
    u(branch="fsh_done", cond=BC_Z, comment="T0 == 0 -> fold SF6 only")
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=4, d=IO_SHREG, we=True, fl=False, comment="SHREG = T0 + 4")
    u(a=W_A1, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T2, we=True)
    u(a=W_A0, b=W_T2, shamt=SH_SHREG, shen=True, wsrc=True, d=W_A1, we=True, comment="A1 = ({A0,A1}>>T0) ; jamf=|A1[T0-1:0]")
    u(branch="fsh_nj", cond=BC_NJAM)
    u(sf=(6, SFOP_1))
    u.lbl("fsh_nj")
    u(alu=ALU_AND, a=W_A1, b=W_T1, d=W_A1, we=True, fl=False)
    u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T2, we=True)
    u(a=W_B1, b=W_T2, shamt=SH_SHREG, wsrc=True, d=W_A0, we=True)
    u(alu=ALU_AND, a=W_A0, b=W_T1, d=W_A0, we=True, fl=False)
    u(a=W_B1, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T2, we=True)
    u(a=W_B0, b=W_T2, shamt=SH_SHREG, wsrc=True, d=W_B1, we=True)
    u(alu=ALU_AND, a=W_B1, b=W_T1, d=W_B1, we=True, fl=False)
    u(alu=ALU_B, b=W_T0, d=IO_SHREG, we=True, fl=False)
    u(a=W_ZERO, b=W_B0, shamt=SH_SHREG, wsrc=True, d=W_B0, we=True)
    u.lbl("fsh_done")
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=6, d=W_T2, we=True, fl=False)
    u(alu=ALU_OR, a=W_A1, b=W_T2, d=W_A1, we=True, fl=False, ret4=True)

    # ------------------------------------------------------------------------
    # f128_sub / f128_add (Level 2, ret3) - literal Bochs s_addMagsF128 / s_subMagsF128
    # Input:  A = {A0, A1, T1, SF1}, B = {B0, B1, T2, SF2}
    # Output: Z = {F0, F1, T4, SF0}
    # ------------------------------------------------------------------------
    u.lbl("f128_sub")
    u(sf=(7, SFOP_1), comment="f128_sub: flip SF2")
    u(sf=(2, SFOP_XOR), imm=(2 << 3) | 7)
    u.lbl("f128_add")
    u(sf=(4, SFOP_XOR), imm=(1 << 3) | 2, comment="SF4 = effsub (SF1 ^ SF2)")
    u(sf=(5, SFOP_CLR), comment="SF5 = both_e0 (ea==0 && eb==0)")
    # Treat exp == 0 (zero or subnormal) uniformly as eff_exp = 1 with existing sig (bit 67 == 0):
    # handles 0+-0, 0+-B, A+-0, sub+-sub, norm+-norm identically to Bochs s_addMags/s_subMags!
    u(alu=ALU_A, a=W_T1, d=W_T1, we=True, fl=True)
    u(branch="fa_anz", cond=BC_NZ)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T1, we=True, fl=False, sf=(5, SFOP_1), comment="ea==0 -> eff_ea=1 ; SF5=1")
    u.lbl("fa_anz")
    u(alu=ALU_A, a=W_T2, d=W_T2, we=True, fl=True)
    u(branch="fa_bnz", cond=BC_NZ)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T2, we=True, fl=False, goto="fa_cmp", comment="eb==0 -> eff_eb=1 (SF5 stays 1 iff ea==0)")
    u.lbl("fa_bnz")
    u(sf=(5, SFOP_CLR), comment="eb != 0 -> not both_e0")
    # Compare A vs B to put larger magnitude in X={F3,F2}, smaller in Y={B0,B1} ([63:0]), T4=eff_ex, T0=d>=0, SF0=sign(X)
    u.lbl("fa_cmp")
    u(alu=ALU_SUB, a=W_T1, b=W_T2, d=W_T0, we=True, fl=True, branch="fa_blt", cond=BC_S,
      comment="T0 = ea - eb ; < 0 -> B larger")
    u(branch="fa_alrg", cond=BC_NZ, comment="ea > eb -> A larger")
    # ea == eb: compare A0 vs B0, then A1 vs B1
    u(alu=ALU_SUB, a=W_A0, b=W_B0, d=W_F2, we=True, fl=True, branch="fa_blt", cond=BC_NC, comment="A0 < B0 -> B larger")
    u(branch="fa_alrg", cond=BC_NZ, comment="A0 > B0 -> A larger")
    u(alu=ALU_SUB, a=W_A1, b=W_B1, d=W_F2, we=True, fl=True, branch="fa_blt", cond=BC_NC, comment="A1 < B1 -> B larger")
    u(branch="fa_alrg", cond=BC_NZ, comment="A1 > B1 -> A larger")
    # Exact magnitude equality: if effsub -> exact 0 with SFOP_RDD!
    u(branch="fa_eq0", cond=BC_SF, imm=4, comment="A == B && effsub -> +-0 (RDD)")
    u.lbl("fa_alrg")
    u(alu=ALU_A, a=W_T1, d=W_T4, we=True, fl=False, sf=(0, SFOP_OR), imm=(1 << 3) | 1, comment="T4 = ea ; SF0 = SF1")
    u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_F3, we=True, comment="X0 = A0 >> 4")
    u(a=W_A1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_F2, we=True, comment="X1 = A1 >> 4")
    u(a=W_B0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_B0, we=True, comment="Y0 = B0 >> 4")
    u(din=DIN_ONES64, d=W_T1, we=True, goto="fa_algn", comment="T1 = 68'hFFFF_FFFF_FFFF_FFFF_0")
    u.lbl("fa_blt")
    u(alu=ALU_SUB, a=W_T2, b=W_T1, d=W_T0, we=True, fl=False, sf=(0, SFOP_OR), imm=(2 << 3) | 2, comment="T0 = eb - ea ; SF0 = SF2")
    u(alu=ALU_A, a=W_T2, d=W_T4, we=True, fl=False, comment="T4 = eb")
    u(a=W_B0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_F3, we=True, comment="X0 = B0 >> 4")
    u(a=W_B1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_F2, we=True, comment="X1 = B1 >> 4")
    u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_B0, we=True, comment="Y0 = A0 >> 4")
    u(alu=ALU_A, a=W_A1, d=W_B1, we=True, fl=False, comment="Y1 = A1 (kept in its [67:4] layout)")
    u(din=DIN_ONES64, d=W_T1, we=True, comment="T1 = 68'hFFFF_FFFF_FFFF_FFFF_0")
    u.lbl("fa_algn")
    # Align the smaller operand Y = {B0 ([63:0]), B1 (raw [67:4])} right by T0 = d
    # into the 256-bit frame {B0, B1, A0, A1}.  A0 and A1 only feed the
    # "any bit below the significand" test of the subtraction path, so they
    # have to be right as zero / non-zero, not bit for bit:
    #   A0 = the bits of c1 that fall below the 128-bit result,
    #   A1 = the bits of c1 that fall below the 256-bit frame (mid) / all of c1 (far).
    # Three funnel shifts with SHREG = d + 4 / d + 8 / d + 68 replace the
    # generic 4-limb f128_shr256 (27 words on this path, a loop beyond d = 64):
    #   B1 = ((c0 * 2^64 + c1) >> d)[63:0], A0 = c1 << (64 - d), B0 = c0 >> d
    #   (Y[67:64] picks up c? [d+3:d], masked with T1).
    u(a=W_T1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_T1, we=True, comment="T1 = MASK64")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=128, d=W_T2, we=True, fl=True, branch="fa_far", cond=BC_NS,
      comment="d >= 128: nothing of Y reaches the frame")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=64, d=W_T2, we=True, fl=True, branch="fa_mid", cond=BC_NS,
      comment="64 <= d <= 127 (T2 = d - 64)")
    # ---- near path: 0 <= d <= 63
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=8, d=IO_SHREG, we=True, fl=False, comment="SHREG = d + 8")
    u(a=W_B1, b=W_ZERO, shamt=SH_SHREG, wsrc=True, d=W_A0, we=True, comment="A0 = c1 << (64 - d)")
    u(alu=ALU_AND, a=W_A0, b=W_T1, d=W_A0, we=True, fl=False)
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=4, d=IO_SHREG, we=True, fl=False, comment="SHREG = d + 4")
    u(a=W_B0, b=W_B1, shamt=SH_SHREG, wsrc=True, d=W_B1, we=True, comment="B1 = ({B0, B1} >> d)[63:0]")
    u(alu=ALU_AND, a=W_B1, b=W_T1, d=W_B1, we=True, fl=False)
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=68, d=IO_SHREG, we=True, fl=False, comment="SHREG = d + 68")
    u(a=W_B0, b=W_ZERO, shamt=SH_SHREG, wsrc=True, d=W_B0, we=True, comment="B0 = B0 >> d")
    u(alu=ALU_AND, a=W_B0, b=W_T1, d=W_B0, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_A1, we=True, fl=False, comment="A1 = 0 (nothing leaves the 256-bit frame)")
    u.lbl("fa_join")
    u(branch="fa_sub", cond=BC_SF, imm=4, comment="opposite sign -> subMags")
    # Same sign (s_addMagsF128): {F3, F2} += {B0, B1}
    u(alu=ALU_ADD, a=W_F2, b=W_B1, d=W_F2, we=True, fl=False)
    u(a=W_ZERO, b=W_F2, shamt=SH_IMM, imm=-4, shen=True, comment="y_r = carry out of F2")
    u(alu=ALU_ADD, a=W_F3, bsel=BSEL_Y, d=W_F3, we=True, fl=False)
    u(alu=ALU_ADD, a=W_F3, b=W_B0, d=W_F3, we=True, fl=False)
    u(alu=ALU_AND, a=W_F2, b=W_T1, d=W_F2, we=True, fl=False)
    # Check both_sub (s_addMagsF128.cc:69-72 returns directly without 81-bit mask!)
    u(branch="fa_bsub", cond=BC_SF, imm=5)
    # Check carry out of bit 63 (F3[64])
    u(a=W_ZERO, b=W_F3, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T0, we=True, comment="T0 = F3[67:64]")
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True)
    u(branch="fa_add_nc", cond=BC_Z)
    # Carry out (bit 64 == 1): T4 += 1, shift {F3, F2} right by 1 into {F0[67:4], F1[67:4]}
    u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False)
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T0, we=True, comment="T0 = F2 << 4")
    u(a=W_F3, b=W_T0, shamt=SH_IMM, imm=-63, wsrc=True, d=W_F1, we=True, comment="F1[67:4] = {F3[0], F2[63:1]}")
    u(alu=ALU_AND, a=W_F1, b=W_T1, d=W_F1, we=True, fl=False)
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True)
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=1, wsrc=True, d=W_F0, we=True)
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F0, we=True, call4="f128_rpack")
    u(ret3=True)
    u.lbl("fa_add_nc")
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F0, we=True)
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True, call4="f128_rpack")
    u(ret3=True)
    u.lbl("fa_bsub")
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F0, we=True)
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True)
    u(alu=ALU_A, a=W_F0, d=W_F0, we=True, fl=True, sf=(6, SFOP_S), comment="promoted to exp=1 iff F0[67]==1")
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=6, d=W_T4, we=True, fl=False, ret3=True)
    # Opposite sign (s_subMagsF128): jam shifted bits below lo[11] into B1[11] (117-bit Bochs frame!)
    u.lbl("fa_sub")
    u(alu=ALU_OR, a=W_A0, b=W_A1, d=W_T0, we=True, fl=False)
    u(alu=ALU_AND, a=W_B1, bsel=BSEL_IMM, imm=0x7FF, d=W_T2, we=True, fl=False)
    u(alu=ALU_OR, a=W_T0, b=W_T2, d=W_T0, we=True, fl=True, comment="test any bit below lo[11]")
    u(alu=ALU_SUB, a=W_B1, b=W_T2, d=W_B1, we=True, fl=False, comment="clear B1[10:0]")
    u(branch="fa_snj", cond=BC_Z)
    u(alu=ALU_OR, a=W_B1, bsel=BSEL_IMM, imm=0x800, d=W_B1, we=True, fl=False, comment="sticky jam at B1[11]")
    u.lbl("fa_snj")
    # 128-bit subtract {F3, F2} -= {B0, B1}
    u(alu=ALU_SUB, a=W_F2, b=W_B1, d=W_F2, we=True, fl=True)
    u(alu=ALU_SUB, a=W_F3, b=W_B0, cin=CIN_B, d=W_F3, we=True, fl=False)
    u(alu=ALU_AND, a=W_F2, b=W_T1, d=W_F2, we=True, fl=False)
    u(alu=ALU_AND, a=W_F3, b=W_T1, d=W_F3, we=True, fl=False)
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F0, we=True)
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True, call4="f128_norm1")
    # s_normRoundPackToF128 bypass: if (orig F0==0 || lzc >= 4) && 1 <= T4 <= 0x7FFE -> keep full 113 bits!
    u(branch="fa_snm", cond=BC_SF, imm=6, comment="orig hi == 0 -> cancellation >= 64 >= 4")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=4, d=W_F2, we=True, fl=True,
      branch="fa_srp", cond=BC_S, comment="lzc < 4 -> shiftDist < 0 -> rpack (81-bit mask)")
    u.lbl("fa_snm")
    u(b=W_T4, branch="fa_srp", cond=BC_TINYB)
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x7FFF, d=W_F2, we=True, fl=True,
      branch="fa_srp", cond=BC_NS)
    u(ret3=True, comment="cancellation >= 4: direct return with full 113 bits")
    u.lbl("fa_srp")
    u(call4="f128_rpack")
    u(ret3=True)
    u.lbl("fa_eq0")
    u(alu=ALU_ZERO, d=W_T4, we=True, fl=False, sf=(0, SFOP_RDD))
    u(alu=ALU_ZERO, d=W_F0, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False, ret3=True)
    # ---- far path: d >= 128.  Y sits entirely below the 256-bit frame:
    #      A1 non-zero iff Y != 0, everything else 0.
    u.lbl("fa_far")
    u(alu=ALU_OR, a=W_B0, b=W_B1, d=W_A1, we=True, fl=False, comment="A1 = c0 | c1")
    u(alu=ALU_ZERO, d=W_B0, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_B1, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_A0, we=True, fl=False, goto="fa_join")
    # ---- mid path: 64 <= d <= 127, e = T2 = d - 64.  B0 = c0 >> e,
    #      A0 = ((c0 * 2^64 + c1) >> e)[63:0] (holds c1 >> e and c0's low
    #      64 - e bits), A1 = c1 (non-zero iff c1 has bits below the frame).
    u.lbl("fa_mid")
    u(alu=ALU_ADD, a=W_T2, bsel=BSEL_IMM, imm=4, d=IO_SHREG, we=True, fl=False, comment="SHREG = e + 4")
    u(a=W_B0, b=W_B1, shamt=SH_SHREG, wsrc=True, d=W_A0, we=True, comment="A0 = ({B0, B1} >> e)[63:0]")
    u(alu=ALU_AND, a=W_A0, b=W_T1, d=W_A0, we=True, fl=False)
    u(alu=ALU_A, a=W_B1, d=W_A1, we=True, fl=False, comment="A1 = c1 (before B1 is rewritten)")
    u(alu=ALU_ADD, a=W_T2, bsel=BSEL_IMM, imm=68, d=IO_SHREG, we=True, fl=False, comment="SHREG = e + 68")
    u(a=W_B0, b=W_ZERO, shamt=SH_SHREG, wsrc=True, d=W_B1, we=True, comment="B1 = B0 >> e")
    u(alu=ALU_AND, a=W_B1, b=W_T1, d=W_B1, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_B0, we=True, fl=False, goto="fa_join")

    # ------------------------------------------------------------------------
    # f128_mulAdd (Level 2, ret3) - literal Bochs f128_mulAdd.cc
    # Input:  A={A0,A1,T1,SF1}, B={B0,B1,T2,SF2}, C={C0,C1,T3,SF3}
    # Output: Z={F0,F1,T4,SF0} = A * B + C (exact 256-bit frame -> f128_rpack)
    # 2026-12-18 (microcode only, same results):
    #  * the exponent tests are one word each (BC_TINYB on WRF[B] = raw exponent
    #    field <= 0) and form T4 = expP and T0 = expP - ec on the way; SF4 (effsub)
    #    rides on the B test, SF5 (case) on the C test;
    #  * the product is pipelined (f128_mul_prod, first MUL on the call word);
    #  * case 2 (ec > expP, the hot path of eval_poly): d is kept negated in
    #    T0 (= -d) until the shifts, the shifted P limbs go to T2 / T3 / T0
    #    (T2 is scratch: eval_poly reloads x = {B0, B1, T2} every iteration),
    #    and the carry / borrow decisions come from flags and shifter windows
    #    instead of test words;  F1 = R1 stays in place up to the borrow test;
    #  * case 1 (expP > ec; d < 64 for an addition, 3 <= d < 64 for a subtraction,
    #    d == 0 only for an addition): C is aligned with three funnel shifts
    #    (f128_shr256 cost ~22 words on this path) and added limb by limb with
    #    the carry digits taken on the masking words (window start 132).
    # The fast paths leave SF7 alone; the general paths (d >= 64, sub & d == 1 in
    # case 2, sub & d < 3 in case 1) clobber B0 / B1 / T2 and leave SF7 = 1.
    # Limits of the fast paths: a 128-bit add / sub with the carry out of the sum
    # and a 1-bit left normalisation only.  A subtraction cancels at most one bit
    # when C >> d <= P / 4, i.e. d >= 2 (case 2: C >= P, P >> d <= C / 4) and
    # d >= 3 (case 1: P > C, C >> d < P / 4); otherwise it takes the general path.
    # Subnormal C: f128_norm1 clobbers T0 / T4 and a normalised subnormal has
    # ec = 1 - shift <= 0, so fma_cn re-forms expP = T1 + T2 - 0x3FFE and T0, and
    # enters at fma_go (fma_tc would take ec <= 0 for a subnormal again).
    # Carry out of the 128-bit sum (fma_fa_chk): the second limb is read from
    # F1 = F2 << 4 ([67:4]); the shift window expects that layout, not F2 itself.
    # ------------------------------------------------------------------------
    u.lbl("f128_mulAdd")
    u(sf=(0, SFOP_XOR), imm=(1 << 3) | 2, comment="SF0 = signP = SF1 ^ SF2")
    u(b=W_T1, branch="fma_an", cond=BC_TINYB, alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=0x3FFE, d=W_T4, we=True, fl=False,
      comment="T4 = T1 - 0x3FFE ; A exponent == 0: zero or subnormal")
    u.lbl("fma_tb")
    u(b=W_T2, branch="fma_bn", cond=BC_TINYB, alu=ALU_ADD, a=W_T4, d=W_T4, we=True, fl=False,
      sf=(4, SFOP_XOR), imm=(0 << 3) | 3, comment="T4 = expP = T1 + T2 - 0x3FFE ; SF4 = effsub ; B exponent == 0")
    u.lbl("fma_tc")
    u(branch="fma_cn", cond=BC_TINYB, alu=ALU_SUB, a=W_T4, b=W_T3, d=W_T0, we=True, fl=True, sf=(5, SFOP_NS),
      comment="T0 = expP - expC (B = T3) ; SF5 = (expP >= ec) ; C exponent == 0: zero or subnormal")
    u.lbl("fma_go")
    u(a=W_A1, b=W_B1, mul=True, alu=ALU_B, bsel=BSEL_IMM, imm=132, d=IO_SHREG, we=True, fl=False, call4="f128_mul_prod",
      comment="P = A * B (exact 256-bit product {F3, F2, F1}; SF6 = (R0 != 0))")

    # ===== case 2: ec > expP, T0 = -d (d = ec - expP >= 1): (P >> d) is added to C
    u(alu=ALU_SUB, a=W_T4, b=W_T0, d=W_T3, we=True, fl=False, branch="fma_c1", cond=BC_SF, imm=5,
      comment="T3 = ec (expP - (expP - ec)) ; expP >= expC -> case 1")
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=63, d=W_T2, we=True, fl=True, branch="fma_cl_ge64", cond=BC_S,
      comment="d >= 64 -> 1-limb / zero path")
    u(alu=ALU_A, a=W_T3, d=W_T4, we=True, fl=True, sf=(0, SFOP_OR), imm=(3 << 3) | 3, comment="T4 = ec ; SF0 = SF3")
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=1, d=W_T2, we=True, fl=True, comment="Z iff d == 1")
    u.lbl("fma_cl_fs")
    u(alu=ALU_RSUB, a=W_T0, bsel=BSEL_IMM, imm=4, d=IO_SHREG, we=True, fl=False, branch="fma_cl_gen", cond=BC_Z,
      comment="SHREG = d + 4 ; d == 1 -> general (a subtraction may cancel deeply)")
    # Fast 2-limb shift of P={R3,R2} right by d (1..63): T2 = ({R3, R2 << 4} >> d)[191:128], T0 = R3 >> d.
    # The limb goes to T2 (eval_poly reloads x = {B0, B1, T2} every iteration): F1 = R1 must still be
    # in place for the borrow test below.  (2026-12-18: the test read the already overwritten F1, so
    # borrow128 was 1 whenever (P>>d)[191:128] != 0 - right for random operands, wrong whenever
    # (P>>d)[127:0] == 0, e.g. sparse power-of-two significands.)
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T3, we=True, comment="T3 = R2 << 4")
    u(a=W_F3, b=W_T3, shamt=SH_SHREG, shen=True, wsrc=True, d=W_T2, we=True,
      comment="T2 = (P>>d)[191:128] in [63:0] ; jamf = |R2[d-1:0]")
    u(alu=ALU_ADD, a=W_F1, b=W_ZERO, cin=CIN_JAM, d=W_T3, we=True, fl=True, sf=(5, SFOP_NZ),
      comment="SF5 = (R1 != 0) | jamf")
    u(alu=ALU_AND, a=W_T2, b=W_T1, d=W_T2, we=True, fl=False, sf=(5, SFOP_OR), imm=(5 << 3) | 6,
      comment="T2 &= MASK64 ; SF5 = borrow128 = SF5 | (R0 != 0)")
    u(alu=ALU_RSUB, a=W_T0, bsel=BSEL_IMM, imm=0, d=IO_SHREG, we=True, fl=False, comment="SHREG = d")
    u(a=W_C1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_C1, we=True, comment="C1 >> 4 ([63:0])")
    u(a=W_ZERO, b=W_F3, shamt=SH_SHREG, wsrc=True, d=W_T0, we=True, branch="fma_cl_fsub", cond=BC_SF, imm=4,
      comment="T0 = (P>>d)[255:192] in [63:0] ; effsub (SF4) -> fast 2-limb sub")
    # Fast 2-limb add: F2 = C1 + T2 ; F3 = C0 + T0 + carry(F2)  (limbs in [63:0], carry digit in [67:64])
    u.lbl("fma_fa_add")
    u(alu=ALU_ADD, a=W_C1, b=W_T2, d=W_F2, we=True, fl=False, comment="F2 = C1 + (P>>d)[191:128]")
    u(a=W_ZERO, b=W_F2, shamt=SH_IMM, imm=-4, shen=True, comment="y_r = carry digit of F2")
    u(alu=ALU_ADD, a=W_C0, b=W_T0, d=W_F3, we=True, fl=False, comment="F3 = C0 + (P>>d)[255:192]")
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True, comment="F1 = F2 << 4")
    u(alu=ALU_ADD, a=W_F3, bsel=BSEL_Y, d=W_F3, we=True, fl=False, comment="F3 += carry out of F2")
    # carry out of the 128-bit sum = digit(F3) = F3[64]: after the window start 65 ({F3, 0} >> 65) it is bit 67
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-3, shen=True, comment="y_r = {digit(F3), F3[63:1]} in [67:4]")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_T3, we=True, fl=True, branch="fma_fa_chk", cond=BC_S,
      comment="T3 = y_r ; carry out of the 128-bit sum ?")
    # no carry: F0 = F3 << 4 (= T3 << 1), then the 1-bit normalisation test on F3[63]
    u(a=W_T3, b=W_ZERO, shamt=SH_IMM, imm=-1, shen=True, comment="y_r = F3 << 4")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_F0, we=True, fl=True, call4="fma_add_ls", cond=BC_NS,
      comment="F0 = F3 << 4 ; F3[63] == 0 -> 1-bit left shift (fma_add_ls rounds and returns)")
    u(call4="f128_rpack")
    u(ret3=True)
    # Fast 2-limb sub (d >= 2): F2 = C1 - T2 - borrow128 ; F3 = C0 - T0 - borrow(F2) (never negative for d >= 1)
    u.lbl("fma_cl_fsub")
    u(alu=ALU_SUB, a=W_C1, b=W_T2, cin=CIN_SF, imm=5, d=W_F2, we=True, fl=True,
      comment="F2 = C1 - (P>>d)[191:128] - borrow128")
    u(alu=ALU_SUB, a=W_C0, b=W_T0, cin=CIN_B, d=W_F3, we=True, fl=False,
      comment="F3 = C0 - (P>>d)[255:192] - borrow")
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True, comment="F1 = F2 << 4")
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-4, shen=True, comment="y_r = F3 << 4")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_F0, we=True, fl=True, call4="fma_add_ls", cond=BC_NS,
      comment="F0 = F3 << 4 ; F3[63] == 0 -> 1-bit left shift (fma_add_ls rounds and returns)")
    u(call4="f128_rpack")
    u(ret3=True)
    # F3[63] == 0 (F3[62] == 1): significand <<= 1, T4 -= 1 (F1 = F2 << 4 is in place).
    # Level-4 subroutine (call4): rounds and returns to the caller of f128_mulAdd.
    u.lbl("fma_add_ls")
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, comment="T4 -= 1")
    u(a=W_F3, b=W_F1, shamt=SH_IMM, imm=-5, wsrc=True, d=W_F0, we=True, comment="F0[67:4] = {F3[62:0], F2[63]}")
    u(alu=ALU_AND, a=W_F0, din=DIN_ONES64, d=W_F0, we=True, fl=False, comment="clear F0[3:0]")
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_F1, we=True, call4="f128_rpack",
      comment="F1[67:4] = {F2[62:0], 0}")
    u(ret3=True, comment="back to the caller of f128_mulAdd (entered with call4)")
    # carry out of the 128-bit sum: exponent + 1, {F3, F2} >>= 1 (the digit is F3's bit 64; T3 = {1, F3[63:1]})
    u.lbl("fma_fa_chk")
    u(alu=ALU_AND, a=W_T3, din=DIN_ONES64, d=W_F0, we=True, fl=False,
      comment="F0 = {digit, F3[63:1]} in [67:4] (clear F3[0] at bit 3; the digit is bit 67)")
    u(a=W_F3, b=W_F1, shamt=SH_IMM, imm=-67, wsrc=True, d=W_F1, we=True,
      comment="F1[67:4] = {F3[0], F2[63:1]} (F1 = F2 << 4 in [67:4] on both entries)")
    u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, call4="f128_rpack", comment="T4 += 1")
    u(ret3=True)

    # ===== case 1: expP > ec, T0 = d: C >> d is added to P (fast for 2 <= d < 64)
    u.lbl("fma_c1")
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=4, d=IO_SHREG, we=True, fl=False, b=W_T0, branch="fma_c1_d0", cond=BC_TINYB,
      comment="SHREG = d + 4 ; d == 0 ?")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=64, d=W_T3, we=True, fl=True, comment="S iff d >= 64")
    u(branch="fma_c1_gen", cond=BC_NS, alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=3, d=W_T3, we=True, fl=True,
      comment="d >= 64 -> general path ; S iff d < 3")
    u(branch="fma_c1_s", cond=BC_SF, imm=4, comment="effective subtraction -> the d < 3 test")
    # C = {C0', C1} (C0' = C0 >> 4 in [63:0]) >> d into {B0', B1', A0', 0}:
    #   B1' = ({C0', C1} >> d)[63:0] (SHREG = d + 4), A0' = (C1 << (64 - d))[63:0] (SHREG = d + 8),
    #   B0' = C0' >> d (SHREG = d + 68); the two funnels leave garbage in [67:64] (masked)
    u.lbl("fma_c1_near")
    u(a=W_C0, b=W_C1, shamt=SH_SHREG, shen=True, comment="y_r = ({C0', C1} >> d)[63:0]")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_T3, we=True, fl=False, comment="T3 = B1'")
    u(alu=ALU_AND, a=W_T3, b=W_T1, d=W_T3, we=True, fl=False, comment="T3 &= MASK64")
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=8, d=IO_SHREG, we=True, fl=False, comment="SHREG = d + 8")
    u(a=W_C1, b=W_ZERO, shamt=SH_SHREG, shen=True, comment="y_r = (C1 << (64 - d))[63:0]")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_C1, we=True, fl=False, comment="C1 = A0'")
    u(alu=ALU_AND, a=W_C1, b=W_T1, d=W_C1, we=True, fl=False, comment="C1 &= MASK64")
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=68, d=IO_SHREG, we=True, fl=False, comment="SHREG = d + 68")
    u(a=W_C0, b=W_ZERO, shamt=SH_SHREG, shen=True, comment="y_r = C0' >> d")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_C0, we=True, fl=False, comment="C0 = B0'")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=132, d=IO_SHREG, we=True, fl=False, branch="fma_c1_sub", cond=BC_SF,
      comment="SHREG = 132 (carry digit window) ; effsub -> sub (132 & 7 = 4 = SF4)")
    # add: limb by limb with the carry digits taken on the masking words
    u.lbl("fma_c1_add")
    u(alu=ALU_ADD, a=W_F1, b=W_C1, d=W_F1, we=True, fl=False, comment="F1 += A0'")
    u(alu=ALU_AND, a=W_F1, b=W_T1, d=W_F1, we=True, fl=False, shamt=SH_SHREG, shen=True,
      comment="F1 &= MASK64 ; y_r = carry digit of F1")
    u(alu=ALU_ADD, a=W_F2, bsel=BSEL_Y, d=W_F2, we=True, fl=False, comment="F2 += carry out of F1")
    u(alu=ALU_ADD, a=W_F2, b=W_T3, d=W_F2, we=True, fl=False, comment="F2 += B1'")
    u(alu=ALU_AND, a=W_F2, b=W_T1, d=W_F2, we=True, fl=False, shamt=SH_SHREG, shen=True,
      comment="F2 &= MASK64 ; y_r = carry digit of F2")
    u(alu=ALU_ADD, a=W_F3, bsel=BSEL_Y, d=W_F3, we=True, fl=False, comment="F3 += carry out of F2")
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True,
      comment="F1 = F2 << 4 ([67:4]; both exits need it, the low limb F1 is dead)")
    u(alu=ALU_ADD, a=W_F3, b=W_C0, d=W_F3, we=True, fl=False, comment="F3 += B0'")
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-3, shen=True, comment="y_r = {digit(F3), F3[63:1]} in [67:4]")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_T3, we=True, fl=True, branch="fma_fa_chk", cond=BC_S,
      comment="T3 = y_r ; carry out of the 128-bit sum ?")
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-4, shen=True, comment="y_r = F3 << 4")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_F0, we=True, fl=True, call4="fma_add_ls", cond=BC_NS,
      comment="F0 = F3 << 4 ; F3[63] == 0 -> 1-bit left shift (fma_add_ls rounds and returns)")
    u(call4="f128_rpack")
    u(ret3=True)
    # sub: the carry digits of the product are taken before the addend is subtracted
    # (a borrow would turn a digit 0 into 15), then the borrows go through the flags
    u.lbl("fma_c1_sub")
    u(alu=ALU_AND, a=W_F1, b=W_T1, d=W_F1, we=True, fl=False, shamt=SH_SHREG, shen=True,
      comment="F1 &= MASK64 ; y_r = carry digit of F1")
    u(alu=ALU_ADD, a=W_F2, bsel=BSEL_Y, d=W_F2, we=True, fl=False, comment="F2 += carry out of F1")
    u(alu=ALU_AND, a=W_F2, b=W_T1, d=W_F2, we=True, fl=False, shamt=SH_SHREG, shen=True,
      comment="F2 &= MASK64 ; y_r = carry digit of F2")
    u(alu=ALU_ADD, a=W_F3, bsel=BSEL_Y, d=W_F3, we=True, fl=False, comment="F3 += carry out of F2")
    u(alu=ALU_SUB, a=W_F1, b=W_C1, d=W_F1, we=True, fl=True, comment="F1 -= A0'")
    u(alu=ALU_SUB, a=W_F2, b=W_T3, cin=CIN_B, d=W_F2, we=True, fl=True, comment="F2 -= B1' - borrow(F1)")
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True, comment="F1 = F2 << 4")
    u(alu=ALU_SUB, a=W_F3, b=W_C0, cin=CIN_B, d=W_F3, we=True, fl=False, comment="F3 -= B0' - borrow(F2)")
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-4, shen=True, comment="y_r = F3 << 4")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_F0, we=True, fl=True, call4="fma_add_ls", cond=BC_NS,
      comment="F0 = F3 << 4 ; F3[63] == 0 -> 1-bit left shift (fma_add_ls rounds and returns)")
    u(call4="f128_rpack")
    u(ret3=True)
    # d == 0: an effective subtraction may come out negative (expDiff == 0 && P < C) -> general path
    u.lbl("fma_c1_d0")
    u(branch="fma_c1_gen", cond=BC_SF, imm=4, comment="d == 0 & effsub -> general (negate)")
    u(goto="fma_c1_near")
    # A subtraction cancels deeply unless d >= 3: with d <= 2, C >> d can come arbitrarily close to
    # P (P >= 2^254, C >> 2 < 2^254), so the 1-bit normalisation of the fast path is not enough.
    u.lbl("fma_c1_s")
    u(branch="fma_c1_gen", cond=BC_S, comment="sub & d < 3 -> general path")
    u(goto="fma_c1_near")
    # general case 1: C >> d through f128_shr256 into {B0, B1, A0, A1}, then the 256-bit add / subtract
    u.lbl("fma_c1_gen")
    u(a=W_C1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_C1, we=True, comment="C1 >> 4 ([63:0])")
    u(sf=(7, SFOP_1), comment="general path: B is clobbered (SF7) ; F0 = R0 is still in place (f128_mul_prod keeps it)")
    u(alu=ALU_A, a=W_C0, d=W_B0, we=True, fl=False)
    u(alu=ALU_A, a=W_C1, d=W_B1, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_A0, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_A1, we=True, fl=False, call4="f128_shr256", comment="{B0, B1, A0, A1} = C >> d")
    u(goto="fma_addsub")
    # d == 0 with an addition: the alignment runs with SHREG = 4 / 8 / 68 (d = 0)
    # Subnormal A: normalise via f128_norm1 (T4 = 1 -> new T1), then the B test (T4 = T1 - 0x3FFE + T2 there)
    u.lbl("fma_an")
    u(alu=ALU_OR, a=W_A0, b=W_A1, d=W_T0, we=True, fl=True)
    u(branch="fma_zp", cond=BC_Z, comment="A == 0 -> zero product")
    u(alu=ALU_A, a=W_A0, d=W_F0, we=True, fl=False)
    u(alu=ALU_A, a=W_A1, d=W_F1, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, call4="f128_norm1")
    u(alu=ALU_A, a=W_F0, d=W_A0, we=True, fl=False)
    u(alu=ALU_A, a=W_F1, d=W_A1, we=True, fl=False)
    u(alu=ALU_A, a=W_T4, d=W_T1, we=True, fl=False,
      comment="T1 = normalised exponent of A (fma_cn re-forms expP from T1 and T2)")
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x3FFE, d=W_T4, we=True, fl=False, goto="fma_tb", comment="A normalised ; T4 = T1 - 0x3FFE")
    # Subnormal B: normalise via f128_norm1 (T4 = 1 -> new T2); T4 was formed with the old T2
    u.lbl("fma_bn")
    u(alu=ALU_OR, a=W_B0, b=W_B1, d=W_T0, we=True, fl=True)
    u(branch="fma_zp", cond=BC_Z, comment="B == 0 -> zero product")
    u(alu=ALU_A, a=W_B0, d=W_F0, we=True, fl=False)
    u(alu=ALU_A, a=W_B1, d=W_F1, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, call4="f128_norm1")
    u(alu=ALU_A, a=W_F0, d=W_B0, we=True, fl=False)
    u(alu=ALU_A, a=W_F1, d=W_B1, we=True, fl=False)
    u(alu=ALU_A, a=W_T4, d=W_T2, we=True, fl=False)
    u(alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=0x3FFE, d=W_T4, we=True, fl=False)
    u(alu=ALU_ADD, a=W_T4, b=W_T2, d=W_T4, we=True, fl=False, sf=(4, SFOP_XOR), imm=(0 << 3) | 3, goto="fma_tc",
      comment="B normalised ; T4 = T1 + T2 - 0x3FFE ; SF4 = effsub ; -> C test (T0 = expP - ec)")
    # C == 0 -> the product (f128_mul); subnormal C: normalise, then back through the C test
    u.lbl("fma_cn")
    u(alu=ALU_OR, a=W_C0, b=W_C1, d=W_T0, we=True, fl=True)
    u(branch="fma_c0", cond=BC_Z, comment="C == 0 -> the product alone")
    u(alu=ALU_A, a=W_C0, d=W_F0, we=True, fl=False)
    u(alu=ALU_A, a=W_C1, d=W_F1, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, call4="f128_norm1")
    u(alu=ALU_A, a=W_F0, d=W_C0, we=True, fl=False)
    u(alu=ALU_A, a=W_F1, d=W_C1, we=True, fl=False)
    # f128_norm1 clobbers T0 and T4: expP = T1 + T2 - 0x3FFE (T1 / T2 are normalised here) and
    # T0 = expP - ec are re-formed.  The entry is fma_go, not fma_tc: a normalised subnormal has
    # ec = 1 - shift <= 0 and would re-trigger the BC_TINYB test.
    u(alu=ALU_A, a=W_T4, d=W_T3, we=True, fl=False, comment="T3 = ec")
    u(alu=ALU_ADD, a=W_T1, b=W_T2, d=W_T4, we=True, fl=False)
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x3FFE, d=W_T4, we=True, fl=False, comment="T4 = expP")
    u(alu=ALU_SUB, a=W_T4, b=W_T3, d=W_T0, we=True, fl=True, sf=(5, SFOP_NS), goto="fma_go",
      comment="T0 = expP - ec ; SF5 = (expP >= ec)")
    u.lbl("fma_c0")
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, goto="fm_go",
      comment="C == 0: the product alone through f128_mul's multiply word (exponent base T1 + T2 - 0x3FFF)")
    # d >= 64 (case 2): T0 = 0 ((P>>d)[255:192]); 64 <= d < 128: F1 = R3 >> (d - 64) = (P>>d)[191:128]
    # (its nibble is R3's bit 64 when d == 64: the 68-bit add / sub takes it as 2^64), R1 is folded
    # into R2 for the sticky bit; d >= 128: T2 = 0.  Then the sticky word (R2|R1|jamf -> SF5,
    # SF5 |= SF6 = (R0 != 0)), the C1 conversion and the effsub dispatch.
    u.lbl("fma_cl_ge64")
    u(alu=ALU_A, a=W_T3, d=W_T4, we=True, fl=False, sf=(0, SFOP_OR), imm=(3 << 3) | 3, comment="T4 = ec ; SF0 = SF3")
    u(alu=ALU_RSUB, a=W_T0, bsel=BSEL_IMM, imm=-64, ims=True, d=W_T2, we=True, fl=False, comment="T2 = d - 64")
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False, comment="T0 = 0 ((P>>d)[255:192])")
    u(alu=ALU_SUB, a=W_T2, bsel=BSEL_IMM, imm=64, d=W_T3, we=True, fl=True, branch="fma_cl_ge128", cond=BC_NS,
      comment="d >= 128 ? (T3 = ec is dead: T4 holds it ; T2 = d - 64 must survive for the shift, T0 stays 0)")
    u(alu=ALU_OR, a=W_F2, b=W_F1, d=W_F2, we=True, fl=False, comment="fold R1 into R2 for the sticky bit")
    u(alu=ALU_B, b=W_T2, d=IO_SHREG, we=True, fl=False, comment="SHREG = d - 64 (0..63)")
    u(a=W_ZERO, b=W_F3, shamt=SH_SHREG, shen=True, wsrc=True, d=W_T2, we=True,
      comment="T2 = (P>>d)[191:128] = R3 >> (d-64) ; jamf = |R3[d-65:0]")
    u(alu=ALU_ADD, a=W_F2, b=W_ZERO, cin=CIN_JAM, d=W_T3, we=True, fl=True, sf=(5, SFOP_NZ),
      comment="SF5 = (R2 | R1 != 0) | jamf")
    u(sf=(5, SFOP_OR), imm=(5 << 3) | 6, goto="fma_cl_gc1", comment="SF5 = borrow128 = SF5 | (R0 != 0)")
    u.lbl("fma_cl_ge128")
    u(alu=ALU_ZERO, d=W_T2, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T0, we=True, fl=False, sf=(5, SFOP_1), goto="fma_cl_gc1", comment="d >= 128: limb = 0 ; borrow128 = 1 (P != 0)")
    # the C1 conversion and the effsub dispatch of the d >= 64 entries (T0 = 0 is already set)
    u.lbl("fma_cl_gc1")
    u(a=W_C1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_C1, we=True, comment="C1 >> 4 ([63:0])")
    u(branch="fma_cl_fsub", cond=BC_SF, imm=4, comment="effsub -> fast 2-limb sub ; else add")
    u(goto="fma_fa_add")
    # d == 1 with an effective subtraction (one-bit cancellation): the general 256-bit path
    u.lbl("fma_cl_gen")
    u(sf=(7, SFOP_1), comment="general path: B is clobbered (SF7) ; F0 = R0 is still in place (f128_mul_prod keeps it)")
    u(alu=ALU_A, a=W_F3, d=W_B0, we=True, fl=False)
    u(alu=ALU_A, a=W_F2, d=W_B1, we=True, fl=False)
    u(alu=ALU_A, a=W_F1, d=W_A0, we=True, fl=False)
    u(alu=ALU_A, a=W_F0, d=W_A1, we=True, fl=False)
    u(a=W_C1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_C1, we=True, comment="C1 >> 4 ([63:0])")
    u(alu=ALU_A, a=W_C0, d=W_F3, we=True, fl=False)
    u(alu=ALU_A, a=W_C1, d=W_F2, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_F1, we=True, fl=False)
    u(alu=ALU_RSUB, a=W_T0, bsel=BSEL_IMM, imm=0, d=W_T0, we=True, fl=False, comment="T0 = d (f128_shr256 shifts by T0 >= 0)")
    u(alu=ALU_ZERO, d=W_F0, we=True, fl=False, call4="f128_shr256")

    # Unified 256-bit add / sub: {F3,F2,F1,F0} +- {B0,B1,A0,A1}
    u.lbl("fma_addsub")
    u(branch="fma_sub", cond=BC_SF, imm=4, comment="effsub -> 256-bit subtract")
    # 256-bit add
    u(alu=ALU_ADD, a=W_F0, b=W_A1, d=W_F0, we=True, fl=False)
    u(a=W_ZERO, b=W_F0, shamt=SH_IMM, imm=-4, shen=True)
    u(alu=ALU_ADD, a=W_F1, bsel=BSEL_Y, d=W_F1, we=True, fl=False)
    u(alu=ALU_ADD, a=W_F1, b=W_A0, d=W_F1, we=True, fl=False)
    u(a=W_ZERO, b=W_F1, shamt=SH_IMM, imm=-4, shen=True)
    u(alu=ALU_ADD, a=W_F2, bsel=BSEL_Y, d=W_F2, we=True, fl=False)
    u(alu=ALU_ADD, a=W_F2, b=W_B1, d=W_F2, we=True, fl=False)
    u(a=W_ZERO, b=W_F2, shamt=SH_IMM, imm=-4, shen=True)
    u(alu=ALU_ADD, a=W_F3, bsel=BSEL_Y, d=W_F3, we=True, fl=False)
    u(alu=ALU_ADD, a=W_F3, b=W_B0, d=W_F3, we=True, fl=False)
    u(alu=ALU_AND, a=W_F2, b=W_T1, d=W_F2, we=True, fl=False)
    # Check bit 256 carry (F3[64]); if 0, check if F3[63] == 0 (when unshifted P had bit 255 == 0)
    u.lbl("fma_add_chk")
    u(a=W_ZERO, b=W_F3, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True)
    u(branch="fma_add_nc", cond=BC_Z)
    u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False)
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T0, we=True)
    u(a=W_F3, b=W_T0, shamt=SH_IMM, imm=-63, wsrc=True, d=W_F1, we=True)
    u(alu=ALU_AND, a=W_F1, b=W_T1, d=W_F1, we=True, fl=False)
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True)
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=1, wsrc=True, d=W_F0, we=True)
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F0, we=True, call4="f128_rpack")
    u(ret3=True)
    u.lbl("fma_add_nc")
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F0, we=True)
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True)
    u(alu=ALU_A, a=W_F0, d=W_F0, we=True, fl=True, branch="fma_add_pk", cond=BC_S)
    # F3[63] == 0 (F3[62] == 1): shift {F3, F2} left by 1, T4 -= 1
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False)
    u(a=W_F3, b=W_F1, shamt=SH_IMM, imm=-5, wsrc=True, d=W_F0, we=True)
    u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0xF, d=W_T0, we=True, fl=False)
    u(alu=ALU_SUB, a=W_F0, b=W_T0, d=W_F0, we=True, fl=False)
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_F1, we=True)
    u.lbl("fma_add_pk")
    u(call4="f128_rpack")
    u(ret3=True)
    # 256-bit subtract: {F3,F2,F1,F0} -= {B0,B1,A0,A1}
    u.lbl("fma_sub")
    u(alu=ALU_SUB, a=W_F0, b=W_A1, d=W_F0, we=True, fl=True)
    u(alu=ALU_SUB, a=W_F1, b=W_A0, cin=CIN_B, d=W_F1, we=True, fl=True)
    u(alu=ALU_SUB, a=W_F2, b=W_B1, cin=CIN_B, d=W_F2, we=True, fl=True)
    u(alu=ALU_SUB, a=W_F3, b=W_B0, cin=CIN_B, d=W_F3, we=True, fl=True, branch="fma_spos", cond=BC_C,
      comment="no borrow -> positive difference")
    # Negative difference (expDiff == 0 && P < C): flip sign & negate 256-bit {F3,F2,F1,F0}
    u(alu=ALU_AND, a=W_F0, b=W_T1, d=W_F0, we=True, fl=False, sf=(7, SFOP_1))
    u(alu=ALU_AND, a=W_F1, b=W_T1, d=W_F1, we=True, fl=False, sf=(0, SFOP_XOR), imm=(0 << 3) | 7)
    u(alu=ALU_AND, a=W_F2, b=W_T1, d=W_F2, we=True, fl=False)
    u(alu=ALU_AND, a=W_F3, b=W_T1, d=W_F3, we=True, fl=False)
    u(alu=ALU_SUB, a=W_ZERO, b=W_F0, d=W_F0, we=True, fl=True)
    u(alu=ALU_SUB, a=W_ZERO, b=W_F1, cin=CIN_B, d=W_F1, we=True, fl=True)
    u(alu=ALU_SUB, a=W_ZERO, b=W_F2, cin=CIN_B, d=W_F2, we=True, fl=True)
    u(alu=ALU_SUB, a=W_ZERO, b=W_F3, cin=CIN_B, d=W_F3, we=True, fl=False)
    u.lbl("fma_spos")
    u(alu=ALU_AND, a=W_F0, b=W_T1, d=W_F0, we=True, fl=False)
    u(alu=ALU_AND, a=W_F1, b=W_T1, d=W_F1, we=True, fl=False)
    u(alu=ALU_AND, a=W_F2, b=W_T1, d=W_F2, we=True, fl=False)
    u(alu=ALU_AND, a=W_F3, b=W_T1, d=W_F3, we=True, fl=False)
    # Normalise 256-bit {F3,F2,F1,F0}: coarse shift by 64 while F3 == 0
    u(alu=ALU_B, bsel=BSEL_IMM, imm=4, d=W_T2, we=True, fl=False, comment="max 4 limbs")
    u.lbl("fma_n64")
    u(alu=ALU_A, a=W_F3, d=W_F3, we=True, fl=True)
    u(branch="fma_nfin", cond=BC_NZ, comment="F3 != 0 -> fine LZC shift")
    u(alu=ALU_SUB, a=W_T2, bsel=BSEL_IMM, imm=1, d=W_T2, we=True, fl=True)
    u(branch="fa_eq0", cond=BC_Z, comment="all 4 limbs 0 -> exact cancellation (SFOP_RDD)")
    u(alu=ALU_A, a=W_F2, d=W_F3, we=True, fl=False)
    u(alu=ALU_A, a=W_F1, d=W_F2, we=True, fl=False)
    u(alu=ALU_A, a=W_F0, d=W_F1, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_F0, we=True, fl=False)
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=64, d=W_T4, we=True, fl=False, goto="fma_n64")
    # Fine LZC normalise of {F3, F2, F1} (in [63:0]) into {F0[67:4], F1[67:4]}
    u.lbl("fma_nfin")
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T0, we=True, comment="T0 = F3 << 4 ([67:4])")
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=False, comment="lzc_r <- LZC(F3<<4) in 0..63")
    u(din=DIN_LZC, d=W_T0, we=True, comment="T0 = lzc (0..63)")
    u(alu=ALU_SUB, a=W_T4, b=W_T0, d=W_T4, we=True, fl=False, comment="T4 -= lzc")
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=4, d=IO_SHREG, we=True, fl=False, comment="SHREG = lzc + 4")
    # new_hi[67:4] from {F3[63:0], F2<<4} at shpwn = 64 - lzc
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T2, we=True, comment="T2 = F2 << 4")
    u(a=W_F3, b=W_T2, shamt=SH_SHREG, ims=True, wsrc=True, d=W_F0, we=True, comment="F0[67:4] = ({F3,F2}<<lzc)[127:64]")
    # new_lo[67:4] from {F2[63:0], F1<<4} at shpwn = 64 - lzc
    u(a=W_F1, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T2, we=True, comment="T2 = F1 << 4")
    u(a=W_F2, b=W_T2, shamt=SH_SHREG, ims=True, wsrc=True, d=W_F1, we=True, comment="F1[67:4] = ({F2,F1}<<lzc)[127:64]")
    u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0xF, d=W_T0, we=True, fl=False)
    u(alu=ALU_SUB, a=W_F0, b=W_T0, d=W_F0, we=True, fl=False, call4="f128_rpack")
    u(ret3=True)
    # Zero product (0 * B + C = C; if C == 0 use IEEE zero sign rule)
    u.lbl("fma_zp")
    u(alu=ALU_A, a=W_T3, d=W_T3, we=True, fl=True)
    u(branch="fma_retC", cond=BC_NZ)
    u(alu=ALU_OR, a=W_C0, b=W_C1, d=W_T0, we=True, fl=True)
    u(branch="fma_retC", cond=BC_NZ)
    u(sf=(4, SFOP_XOR), imm=(0 << 3) | 3)
    u(branch="fa_eq0", cond=BC_SF, imm=4, comment="0 + -0 -> SFOP_RDD")
    u.lbl("fma_retC")
    u(alu=ALU_A, a=W_C0, d=W_F0, we=True, fl=False, sf=(0, SFOP_OR), imm=(3 << 3) | 3)
    u(alu=ALU_A, a=W_C1, d=W_F1, we=True, fl=False)
    u(alu=ALU_A, a=W_T3, d=W_T4, we=True, fl=False, ret3=True)

    # ------------------------------------------------------------------------
    # eval_poly (Level 1, ret2) - literal Bochs poly.cc EvalPoly(x, arr, n)
    #   r = f128_mulAdd(r, x, arr[k]) for k = n-2 .. 0  (fused steps)
    # Input:  A={A0,A1,T1,SF1} = x, T2 = opfile base of arr[0] (16-aligned:
    #         0/16/32/48/64), T3 = n (2..15)
    # Output: Z={F0,F1,T4,SF0} = sum_{k=0}^{n-1} arr[k] * x^k
    # Uses opfile scratch slot 96 (x) + IO_LOOP (cur_addr = base+n-1 .. base).
    # 2026-12-18 (FPU_LUT_reduction.md 55, Phase B; same results): a normal x
    # runs the fused Horner loop below.  x stays in B and the step is `fms`
    # (the 128-bit product is formed while the exponents are compared, no
    # operand tests, the result goes straight into A and is cut to the 81-bit
    # significand of the reference): 7 loop words + 30 per step instead of
    # 17 + the general f128_mulAdd (~60).  Inside the loop
    #   T1 = expA + expB - 0x3FFE, T2 = expB - 0x3FFE, T4 = k + 1 for the
    #   coefficient arr[k] being processed (the loop ends when that was 1),
    #   SF1 = sign of r, SF2 = sign of x, SF3 = sign of the addend, SF7 = 1
    #   after a step that went through f128_mulAdd (ep_slow converts its Z
    #   result back into the loop's format).  A zero or subnormal x keeps the
    #   old loop (ep_old: a general f128_mulAdd per coefficient), as does a
    #   zero or subnormal intermediate r.
    # ------------------------------------------------------------------------
    u.lbl("eval_poly")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=96, d=IO_OFW, we=True, fl=False, comment="OFW = 96 (x)")
    u(alu=ALU_A, a=W_A0, d=IO_OFD_HI, we=True, fl=False)
    u(alu=ALU_A, a=W_A1, d=IO_OFD_LO, we=True, fl=False)
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=1, d=W_T0, we=True, fl=False)
    u(a=W_T0, b=W_ZERO, shamt=SH_IMM, imm=-32, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_OR, a=W_T0, b=W_T1, d=IO_OFD_ES, we=True, fl=False)
    u(fx=FX_OFWR, alu=ALU_ADD, a=W_T2, b=W_T3, d=W_T3, we=True, fl=False, comment="opfile[96] <- x ; T3 = base + n")
    u(alu=ALU_SUB, a=W_T3, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, comment="T4 = base + n - 1")
    u(alu=ALU_A, a=W_T4, d=IO_OFA, we=True, fl=False, comment="OFA = arr[n-1]")
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=1, d=IO_LOOP, we=True, fl=False, comment="IO_LOOP = base + n - 2 (fills latency)")
    u(alu=ALU_SUB, a=W_T4, b=W_T2, d=W_T4, we=True, fl=False, comment="T4 = n - 1 (= k + 1 of arr[n-2])")
    u(din=DIN_OF_HI, d=W_A0, we=True, sf=(1, SFOP_SIGNOF), comment="r = arr[n-1] -> A")
    u(din=DIN_OF_LO, d=W_A1, we=True)
    u(alu=ALU_A, a=W_T1, d=W_T0, we=True, fl=True, comment="x exponent == 0 (zero / subnormal) ?  (T1 is still x's exponent)")
    u(branch="ep_old_entry", cond=BC_Z, comment="-> old loop: a general f128_mulAdd per coefficient")
    u(din=DIN_OF_EXP, d=W_T1, we=True, comment="T1 = exponent of r")
    # ---- normal x: fused Horner loop
    u(alu=ALU_B, bsel=BSEL_IMM, imm=96, d=IO_OFA, we=True, fl=True,
      comment="OFA = 96 (x) ; Z = 0 (the loop top ends on Z)")
    u(din=DIN_LOOP, d=W_T0, we=True, comment="T0 = cur = base + n - 2 (fills opfile latency)")
    u(din=DIN_OF_HI, d=W_B0, we=True, sf=(2, SFOP_SIGNOF), comment="B <- x (stays for the whole loop)")
    u(din=DIN_OF_LO, d=W_B1, we=True)
    u(din=DIN_OF_EXP, d=W_T2, we=True)
    u(alu=ALU_SUB, a=W_T2, bsel=BSEL_IMM, imm=0x3FFE, d=W_T2, we=True, fl=False, comment="T2 = expB - 0x3FFE")
    u(alu=ALU_ADD, a=W_T1, b=W_T2, d=W_T1, we=True, fl=False, sf=(7, SFOP_CLR), goto="ep_lp",
      comment="T1 = expA + expB - 0x3FFE ; SF7 = 0")
    u.lbl("ep_lp")
    u(alu=ALU_A, a=W_T0, d=IO_OFA, we=True, fl=False, branch="ep_done", cond=BC_Z, comment="OFA = cur (arr[k])")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=1, d=IO_LOOP, we=True, fl=False, comment="IO_LOOP = cur - 1")
    u(a=W_ZERO, din=DIN_OF_HI, shb=True, shamt=SH_IMM, imm=-64, wsrc=True, d=W_C0, we=True, sf=(3, SFOP_SIGNOF),
      comment="C0 = arr[k] hi >> 4 ([63:0]) ; SF3 = sign")
    u(din=DIN_OF_LO, d=W_C1, we=True, sf=(4, SFOP_XOR), imm=(1 << 3) | 2, comment="SF4 = sign of r * x (SF1 ^ SF2)")
    u(din=DIN_OF_EXP, d=W_T3, we=True, a=W_A1, b=W_B1, mul=True, call3="fms", sf=(4, SFOP_XOR), imm=(4 << 3) | 3,
      comment="T3 = ec ; P <- r * x ; r <- r * x + arr[k] (fused step) ; SF4 = effective subtraction")
    u(din=DIN_LOOP, d=W_T0, we=True, branch="ep_slow", cond=BC_SF, imm=7,
      comment="T0 = cur - 1 ; the step went through f128_mulAdd (SF7 = 1)")
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=True, goto="ep_lp",
      comment="T4 -= 1 ; Z: arr[0] was processed (T4 was 1)")
    # ---- done: A = {A0, A1, T1 = expA + expB - 0x3FFE, SF1} -> Z
    u.lbl("ep_done")
    u(alu=ALU_SUB, a=W_T1, b=W_T2, d=W_T4, we=True, fl=False, sf=(0, SFOP_OR), imm=(1 << 3) | 1,
      comment="T4 = expA ; SF0 = SF1")
    u(alu=ALU_A, a=W_A0, d=W_F0, we=True, fl=False, comment="Z <- A")
    u(alu=ALU_A, a=W_A1, d=W_F1, we=True, fl=False, ret2=True)
    # ---- after a general step: Z = {F0, F1, T4, SF0} is the new r; B, T2 and
    # the step counter were clobbered
    u.lbl("ep_slow")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=96, d=IO_OFA, we=True, fl=False, comment="OFA = 96 (x)")
    u(alu=ALU_A, a=W_F0, d=W_A0, we=True, fl=False, comment="A <- Z (fills the opfile latency)")
    u(alu=ALU_A, a=W_F1, d=W_A1, we=True, fl=False, sf=(1, SFOP_OR), imm=(0 << 3) | 0, comment="SF1 = SF0")
    u(din=DIN_OF_HI, d=W_B0, we=True, sf=(2, SFOP_SIGNOF), comment="B <- x")
    u(din=DIN_OF_LO, d=W_B1, we=True, b=W_T4, branch="ep_old_sub", cond=BC_TINYB,
      comment="r is zero / subnormal: the old loop finishes (general steps)")
    u(din=DIN_OF_EXP, d=W_T2, we=True)
    u(alu=ALU_SUB, a=W_T2, bsel=BSEL_IMM, imm=0x3FFE, d=W_T2, we=True, fl=False, comment="T2 = expB - 0x3FFE")
    u(alu=ALU_ADD, a=W_T4, b=W_T2, d=W_T1, we=True, fl=False, comment="T1 = expA + expB - 0x3FFE")
    u(din=DIN_LOOP, d=W_T0, we=True, comment="T0 = cur - 1")
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, sf=(7, SFOP_CLR),
      comment="T4 = cur (= k + 1 of the next coefficient) ; SF7 = 0 (the step is converted)")
    u(alu=ALU_AND, a=W_T4, bsel=BSEL_IMM, imm=0xF, d=W_T4, we=True, fl=True,
      comment="T4 = (k + 1) mod 16 (base is 16-aligned) ; Z: arr[0] was processed")
    u(branch="ep_done", cond=BC_Z, comment="arr[0] was processed -> done")
    u(goto="ep_lp", comment="next coefficient (back to the fused loop)")
    u.lbl("ep_old_sub")
    u(alu=ALU_A, a=W_T4, d=W_T1, we=True, fl=False, goto="ep_old", comment="T1 = exponent of r (zero / subnormal)")
    u.lbl("ep_old_entry")
    u(din=DIN_OF_EXP, d=W_T1, we=True, goto="ep_old", comment="T1 = exponent of r = arr[n-1]")

    # ---- old loop: a general f128_mulAdd per coefficient (zero / subnormal x,
    # zero / subnormal intermediate).  cur_addr runs base+n-2 .. base in IO_LOOP.
    u.lbl("ep_old")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=96, d=IO_OFA, we=True, fl=False, comment="OFA = 96 (x)")
    u(din=DIN_LOOP, d=W_T0, we=True, comment="T0 = cur_addr (fills opfile latency)")
    u(din=DIN_OF_HI, d=W_B0, we=True, sf=(2, SFOP_SIGNOF), comment="B <- x")
    u(din=DIN_OF_LO, d=W_B1, we=True)
    u(din=DIN_OF_EXP, d=W_T2, we=True)
    u(alu=ALU_A, a=W_T0, d=IO_OFA, we=True, fl=False, comment="OFA = cur_addr (arr[k])")
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=1, d=IO_LOOP, we=True, fl=False, comment="IO_LOOP = cur_addr - 1 (fills latency)")
    u(din=DIN_OF_HI, d=W_C0, we=True, sf=(3, SFOP_SIGNOF), comment="C <- arr[k]")
    u(din=DIN_OF_LO, d=W_C1, we=True)
    u(din=DIN_OF_EXP, d=W_T3, we=True, call3="f128_mulAdd", comment="Z = r * x + arr[k]")
    # Done when cur_addr just processed had low nibble == 0 -> IO_LOOP now has low nibble == 0xF!
    u(din=DIN_LOOP, d=W_T0, we=True)
    u(alu=ALU_AND, a=W_T0, bsel=BSEL_IMM, imm=0xF, d=W_T0, we=True, fl=False)
    u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=0xF, d=W_T0, we=True, fl=True)
    u(ret2=True, cond=BC_Z, comment="arr[0] processed -> done, result in Z")
    u(alu=ALU_A, a=W_F0, d=W_A0, we=True, fl=False, sf=(1, SFOP_OR), imm=(0 << 3) | 0, comment="A <- Z")
    u(alu=ALU_A, a=W_F1, d=W_A1, we=True, fl=False)
    u(alu=ALU_A, a=W_T4, d=W_T1, we=True, fl=False, goto="ep_old")

    # ------------------------------------------------------------------------
    # fms (Level 3, call3): one Horner step of eval_poly - r <- r * x + c.
    # On entry (the call word of eval_poly loaded T3 = ec and issued
    # MUL#1 = A1 * B1):  A = r {A0, A1, T1 = expA + expB - 0x3FFE, SF1},
    # B = x {B0, B1, T2 = expB - 0x3FFE, SF2} (left untouched), C = c {C0
    # at [63:0] (hi limb >> 4), C1 at [67:4], T3 = ec, SF3}; all three
    # normal.  SF4 = effective subtraction = SF1 ^ SF2 ^ SF3.  T4 (the step
    # counter) is not touched.  PROD holds a product from the second word
    # after its MUL word until one word after the next MUL word.
    # The fast path is f128_mulAdd's case 2 (ec > expP) for every
    #   d = ec - expP >= 1 with an addition, d >= 2 with a subtraction
    # (with d == 1 a subtraction may cancel more than one bit): the exact
    # 256-bit product P = {R3, R2, R1, R0} is shifted right by d (funnel
    # shifter; the shift register saturates, so a large d gives zero limbs)
    # and added to the addend limb by limb - the arithmetic of fma_cl_fs ..
    # fma_cl_fsub.  The low limbs are in the frame [67:4], so the carry digit
    # of their sum is the carry flag; the high limbs are at [63:0], so that
    # digit enters their sum as the carry-in and the carry out of the 128-bit
    # sum is bit 64 of that sum.  Like f128_rpack, the result keeps 81
    # significand bits: A1 carries only the top 17 bits of the low limb
    # (A1[50:0] = 0), cut after the normalisation.  Case 1 and sub & d == 1
    # leave through fms_slow to the general f128_mulAdd, which forms the
    # product itself, handles every case and leaves SF7 = 1.
    # Result: A = r' with T1 = ec + expB - 0x3FFE, SF1 = sign of the addend.
    # Clobbers F0..F3, T0, T1, SF4..SF7.  Flags with FL: the sf ops and the
    # S / C branch conditions of a word see that word's ALU result; without
    # FL (and for BC_SF, Z) they read the registered flags.
    # ------------------------------------------------------------------------
    u.lbl("fms")
    u(alu=ALU_SUB, a=W_T1, b=W_T3, d=W_T0, we=True, fl=True, branch="fms_slow", cond=BC_NS,
      comment="T0 = expP - ec ; expP >= ec (case 1) -> general step")
    u(alu=ALU_RSUB, a=W_T0, bsel=BSEL_IMM, imm=68, d=IO_SHREG, we=True, fl=False,
      comment="SHREG = d + 68 (>= 136, i.e. d >= 68: the high limb is 0)")
    u(alu=ALU_B, bsel=BSEL_PL0, d=W_F0, we=True, fl=False, comment="F0 = R0 = lo(A1*B1)")
    u(a=W_A1, b=W_B0, mul=True, alu=ALU_B, bsel=BSEL_PH0, d=W_F1, we=True, fl=False,
      comment="prod <- A1 * B0 ; F1 = R1 = hi(A1*B1)")
    u(alu=ALU_ADD, a=W_F0, b=W_F1, d=W_F1, we=True, fl=False, comment="F1 = R0 + R1 (nonzero iff the low limb of the product is)")
    u(a=W_A0, b=W_B1, mul=True, fl=False, comment="prod <- A0 * B1")
    u(alu=ALU_B, bsel=BSEL_PH0, d=W_F2, we=True, fl=False, comment="F2 = hi(A1*B0)")
    u(alu=ALU_B, bsel=BSEL_PL0, d=W_F0, we=True, fl=False, comment="F0 = lo(A1*B0)")
    u(a=W_A0, b=W_B0, mul=True, alu=ALU_B, bsel=BSEL_PH0, d=W_F3, we=True, fl=False,
      comment="prod <- A0 * B0 ; F3 = hi(A0*B1)")
    u(alu=ALU_ADD, a=W_F0, bsel=BSEL_PL0, d=W_F0, we=True, fl=False, comment="F0 += lo(A0*B1)")
    u(alu=ALU_ADD, a=W_F2, b=W_F3, d=W_F2, we=True, fl=False, comment="F2 += hi(A0*B1)")
    u(alu=ALU_ADD, a=W_F2, bsel=BSEL_PL0, d=W_F2, we=True, fl=False, comment="F2 += lo(A0*B0)")
    u(a=W_ZERO, b=W_F0, shamt=SH_IMM, imm=-4, shen=True, alu=ALU_B, bsel=BSEL_PH0, d=W_F3, we=True, fl=False,
      comment="F3 = R3 = hi(A0*B0) ; y_r = carry digit of F0 (the two low cross terms)")
    u(alu=ALU_ADD, a=W_F2, bsel=BSEL_Y, d=W_F2, we=True, fl=False, comment="F2 += that digit")
    u(a=W_ZERO, b=W_F2, shamt=SH_IMM, imm=-4, shen=True, comment="y_r = carry digit of F2")
    u(alu=ALU_ADD, a=W_F3, bsel=BSEL_Y, d=W_F3, we=True, fl=False, comment="F3 = R3 += that digit")
    # alignment of P >> d (fast 2-limb shift)
    u(a=W_F3, b=W_ZERO, shamt=SH_SHREG, wsrc=True, d=W_F1, we=True, comment="F1 = (P>>d)[255:192] at [63:0]")
    u(alu=ALU_RSUB, a=W_T0, bsel=BSEL_IMM, imm=0, d=IO_SHREG, we=True, fl=False, comment="SHREG = d")
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F0, we=True, comment="F0 = R2 << 4 (R2 unmasked: the digit falls off)")
    u(a=W_F3, b=W_F0, shamt=SH_SHREG, shen=True, wsrc=True, d=W_F2, we=True,
      comment="F2 = (P>>d)[191:128] at [67:4] (bits [3:0] hold R2[d-1:d-4]) ; jamf = |R2[d-5:0]|")
    u(alu=ALU_ADD, a=W_F1, b=W_ZERO, cin=CIN_JAM, d=W_F0, we=True, fl=True, sf=(5, SFOP_NZ),
      comment="SF5 = (R0 | R1) != 0 | jamf (F0 is dead here; F1 keeps the high limb)")
    u(alu=ALU_AND, a=W_F2, din=DIN_ONES64, d=W_F2, we=True, fl=False, sf=(5, SFOP_ANY4), branch="fms_sub", cond=BC_SF,
      imm=4, comment="F2 &= ONES64 ; SF5 = borrow128 = SF5 | (the masked bits [3:0] != 0) ; subtraction -> fms_sub")
    # add: F2 = C1 + low limb (the carry digit is the C flag) ;
    #      F3 = C0 + high limb + that digit (a carry out is bit 64 of F3)
    u(alu=ALU_ADD, a=W_C1, b=W_F2, d=W_F2, we=True, fl=True, comment="F2 = C1 + (P>>d)[191:128] ; C = the carry digit")
    u(alu=ALU_ADD, a=W_C0, b=W_F1, cin=CIN_C, d=W_F3, we=True, fl=False, comment="F3 = C0 + (P>>d)[255:192] + digit")
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=51, shen=True, comment="y_r = the 17 low-limb bits the 81-bit significand keeps")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_A1, we=True, fl=False, a=W_F3, shamt=SH_IMM, imm=-3, shen=True,
      comment="A1[16:0] = those bits ; y_r = {digit(F3), F3[63:1]} at [67:4]")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_F0, we=True, fl=True, branch="fms_carry", cond=BC_S, a=W_F3, shamt=SH_IMM, imm=-4,
      shen=True, comment="F0 = y_r ; S: carry out of the 128-bit sum ; y_r = F3 << 4 (the high limb)")
    u(alu=ALU_ADD, a=W_T3, b=W_T2, d=W_T1, we=True, fl=False, sf=(1, SFOP_OR), imm=(3 << 3) | 3,
      comment="T1 = ec + expB - 0x3FFE ; SF1 = SF3")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_A0, we=True, fl=True, call4="fms_ls", cond=BC_NS,
      comment="A0 = the high limb at [67:4] ; MSB == 0 -> 1-bit left shift (fms_ls)")
    u(a=W_A1, b=W_ZERO, shamt=SH_IMM, imm=-51, wsrc=True, d=W_A1, we=True, ret3=True,
      comment="A1[67:4] = the kept 17 bits, A1[50:0] = 0 (skipped on the call, the return word of fms_ls)")
    # MSB of the high limb == 0 (next bit 1): significand <<= 1, exponent - 1,
    # then the 81-bit cut.  Entered with call4 (T1 = ec + expB - 0x3FFE is
    # already formed): the next word of fms is skipped and ret4 lands on it,
    # so fms_ls only has to leave the 17 kept bits of the doubled low limb in
    # A1[16:0].  F3 = S_hi at [63:0], F2 = S_lo at [67:4].  The top bit of
    # the doubled low limb is S_lo[62]: the kept bits are F2[66:50].
    u.lbl("fms_ls")
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=50, wsrc=True, d=W_A1, we=True,
      comment="A1[16:0] = S_lo[62:46] (the doubled low limb keeps its bits [63:47]; S_lo[63] moves into A0)")
    u(a=W_F3, b=W_F2, shamt=SH_IMM, imm=-5, wsrc=True, d=W_A0, we=True, comment="A0[67:4] = {S_hi[62:0], S_lo[63]}")
    u(alu=ALU_AND, a=W_A0, din=DIN_ONES64, d=W_A0, we=True, fl=False, comment="clear A0[3:0]")
    u(alu=ALU_SUB, a=W_T1, bsel=BSEL_IMM, imm=1, d=W_T1, we=True, fl=False, ret4=True, comment="T1 -= 1")
    # carry out of the 128-bit sum: exponent + 1, {S_hi, S_lo} >>= 1, 81-bit
    # cut.  F0 = F3 << 3 = {1, S_hi} with S_hi[0] at bit 3.
    u.lbl("fms_carry")
    u(alu=ALU_AND, a=W_F0, din=DIN_ONES64, d=W_A0, we=True, fl=False, comment="A0 = {1, S_hi[63:1]} at [67:4]")
    u(a=W_F3, b=W_F2, shamt=SH_IMM, imm=-16, wsrc=True, d=W_A1, we=True,
      comment="A1[16:0] = {S_hi[0], S_lo[63:48]} (window start 52 = imm + 68)")
    u(alu=ALU_ADD, a=W_T3, b=W_T2, d=W_T1, we=True, fl=False, sf=(1, SFOP_OR), imm=(3 << 3) | 3,
      comment="T1 = ec + expB - 0x3FFE ; SF1 = SF3")
    u(a=W_A1, b=W_ZERO, shamt=SH_IMM, imm=-51, wsrc=True, d=W_A1, we=True, comment="A1[67:4] = the kept 17 bits at [67:51]")
    u(alu=ALU_ADD, a=W_T1, bsel=BSEL_IMM, imm=1, d=W_T1, we=True, fl=False, ret3=True, comment="T1 += 1")
    # fast 2-limb sub (d >= 2): F2 = C1 - F2 - borrow128 ; F3 = C0 - F1 - borrow
    # (never negative for d >= 2).  d == 1 may cancel more than one bit.
    u.lbl("fms_sub")
    u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=1, d=W_F0, we=True, fl=True, branch="fms_slow", cond=BC_C,
      comment="C: -d + 1 carries, i.e. d == 1 -> general step")
    u(alu=ALU_SUB, a=W_C1, b=W_F2, cin=CIN_SF, imm=5, d=W_F2, we=True, fl=True,
      comment="F2 = C1 - (P>>d)[191:128] - borrow128")
    u(alu=ALU_SUB, a=W_C0, b=W_F1, cin=CIN_B, d=W_F3, we=True, fl=False, comment="F3 = C0 - (P>>d)[255:192] - borrow")
    u(a=W_F2, b=W_ZERO, shamt=SH_IMM, imm=51, shen=True, comment="y_r = the 17 low-limb bits the 81-bit significand keeps")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_A1, we=True, fl=False, a=W_F3, shamt=SH_IMM, imm=-4, shen=True,
      comment="A1[16:0] = those bits ; y_r = F3 << 4 (the high limb)")
    u(alu=ALU_ADD, a=W_T3, b=W_T2, d=W_T1, we=True, fl=False, sf=(1, SFOP_OR), imm=(3 << 3) | 3,
      comment="T1 = ec + expB - 0x3FFE ; SF1 = SF3")
    u(alu=ALU_B, bsel=BSEL_Y, d=W_A0, we=True, fl=True, call4="fms_ls", cond=BC_NS,
      comment="A0 = the high limb at [67:4] ; MSB == 0 -> 1-bit left shift (fms_ls)")
    u(a=W_A1, b=W_ZERO, shamt=SH_IMM, imm=-51, wsrc=True, d=W_A1, we=True, ret3=True,
      comment="A1[67:4] = the kept 17 bits, A1[50:0] = 0 (skipped on the call, the return word of fms_ls)")
    # general step: C0 back to the frame, T1 = expA, T2 = expB (A, B, T3 and
    # SF1..SF3 are untouched); f128_mulAdd ends with ret3, i.e. back to the
    # word after the call word of eval_poly, which tests SF7
    u.lbl("fms_slow")
    u(a=W_C0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_C0, we=True, sf=(7, SFOP_1),
      comment="C0 << 4 (back to the frame) ; SF7 = 1 (general step)")
    u(alu=ALU_SUB, a=W_T1, b=W_T2, d=W_T1, we=True, fl=False,
      comment="T1 = expA ((expA + expB - 0x3FFE) - (expB - 0x3FFE))")
    u(alu=ALU_ADD, a=W_T2, bsel=BSEL_IMM, imm=0x3FFE, d=W_T2, we=True, fl=False, goto="f128_mulAdd",
      comment="T2 = expB ; on to the general f128_mulAdd")

    # ------------------------------------------------------------------------
    # red_trig (Level 1, ret2) - literal Bochs fsincos.cc reduce_trig_arg +
    # argument_reduction_kernel + softfloat-helpers.h estimateDiv128To64.
    # Input:  F0[67:4] = aSig0 (MSB=1), T4 = signed expDiff (-1..62), SF0 = zSign
    # Output: F0[67:4] = rSig0, F1[67:4] = rSig1, SF0 = zSign, T3 = quadrant (0..3)
    # ------------------------------------------------------------------------
    u.lbl("red_trig")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=92, d=IO_OFA, we=True, fl=False, comment="OFA = 92 (FLOAT_PI_HI/LO)")
    u(din=DIN_ONES64, d=W_T1, we=True)
    u(a=W_T1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_T1, we=True, comment="T1 = MASK64")
    u(din=DIN_OF_HI, d=W_C0, we=True)
    u(din=DIN_OF_LO, d=W_C1, we=True)
    u(a=W_C0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_C0, we=True, comment="C0 = FLOAT_PI_HI in [63:0]")
    u(a=W_C1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_C1, we=True, comment="C1 = FLOAT_PI_LO in [63:0]")
    u(alu=ALU_A, a=W_T4, d=W_T4, we=True, fl=True, branch="rt_neg", cond=BC_S, comment="expDiff == -1")
    u(branch="rt_eq0", cond=BC_Z, comment="expDiff == 0")
    # ---- expDiff in 1..62: {B0, B1} = {0, aSig0} << expDiff (in [63:0])
    u(alu=ALU_B, b=W_T4, d=IO_SHREG, we=True, fl=False, comment="SHREG = expDiff (1..62)")
    u(a=W_F0, b=W_ZERO, shamt=SH_SHREG, ims=True, wsrc=True, d=W_B1, we=True)
    u(a=W_B1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_B1, we=True, comment="B1 = a0 = (aSig0 << expDiff) & MASK64")
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_F0, we=True, comment="F0 = aSig0 in [63:0]")
    u(alu=ALU_RSUB, a=W_T4, bsel=BSEL_IMM, imm=64, d=IO_SHREG, we=True, fl=False, comment="SHREG = 64 - expDiff")
    u(a=W_ZERO, b=W_F0, shamt=SH_SHREG, wsrc=True, d=W_B0, we=True, comment="B0 = a1 = aSig0 >> (64 - expDiff)")
    # ---- estimateDiv128To64(B0=a1, B1=a0, C0=FLOAT_PI_HI): b0 = C0 >> 32 in F3[31:0]
    u(a=W_C0, b=W_ZERO, shamt=SH_IMM, imm=32, wsrc=True, d=W_F3, we=True, comment="F3 = b0 = FLOAT_PI_HI >> 32")
    u(a=W_F3, b=W_ZERO, shamt=SH_IMM, imm=-32, wsrc=True, d=W_T2, we=True, comment="T2 = b0 << 32 (in [63:0])")
    u(alu=ALU_ZERO, d=IO_IUD_HI, we=True, fl=False)
    u(alu=ALU_A, a=W_T2, d=IO_IUD_LO, we=True, fl=False, comment="iu_d = b0 << 32")
    u(alu=ALU_ZERO, d=IO_IUR_HI, we=True, fl=False)
    u(alu=ALU_A, a=W_B0, d=IO_IUR_LO, we=True, fl=False, comment="iu_r = a1 (< b0<<32 always for expDiff<=62)")
    u(fx=FX_IUGO_PREM, imm=32, comment="32-step exact floor q_hi = a1 / b0")
    u(wait=True)
    u(din=DIN_IUQ_LO, d=W_T3, we=True)
    u(a=W_T3, b=W_ZERO, shamt=SH_IMM, imm=-32, wsrc=True, d=W_T3, we=True)
    u(alu=ALU_AND, a=W_T3, b=W_T1, d=W_T3, we=True, fl=False, comment="T3 = z = q_hi << 32")
    # term = FLOAT_PI_HI * z -> {F1, F0} in [63:0]
    u(a=W_C0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_A0, we=True)
    u(a=W_T3, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_A1, we=True)
    u(a=W_A0, b=W_A1, mul=True, comment="prod <- FLOAT_PI_HI * z")
    u(a=W_C0, b=W_ZERO, shamt=SH_IMM, imm=-32, wsrc=True, d=W_F2, we=True)
    u(a=W_ZERO, bsel=BSEL_PLO, shb=True, shamt=SH_IMM, imm=-64, wsrc=True, d=W_F0, we=True)
    u(a=W_ZERO, bsel=BSEL_PHI, shb=True, shamt=SH_IMM, imm=-64, wsrc=True, d=W_F1, we=True)
    u(alu=ALU_AND, a=W_F2, b=W_T1, d=W_F2, we=True, fl=False, comment="F2 = b1 = (FLOAT_PI_HI << 32) & MASK64")
    # rem = {B0, B1} - {F1, F0} into {A0, A1}
    u(alu=ALU_SUB, a=W_B1, b=W_F0, d=W_A1, we=True, fl=True)
    u(alu=ALU_SUB, a=W_B0, b=W_F1, cin=CIN_B, d=W_A0, we=True, fl=False)
    u(alu=ALU_AND, a=W_A1, b=W_T1, d=W_A1, we=True, fl=False)
    u(alu=ALU_AND, a=W_A0, b=W_T1, d=W_A0, we=True, fl=False)
    # while ((int64)A0 < 0): z -= 1<<32 ; rem += {b0, b1}
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_F0, we=True, fl=False)
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-32, wsrc=True, d=W_F0, we=True, comment="F0 = 1 << 32")
    u.lbl("rt_ew")
    u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True, branch="rt_ew_done", cond=BC_NS, comment="rem.v64 >= 0 -> exit")
    u(alu=ALU_SUB, a=W_T3, b=W_F0, d=W_T3, we=True, fl=False, comment="z -= 1 << 32")
    u(alu=ALU_ADD, a=W_A1, b=W_F2, d=W_A1, we=True, fl=False)
    u(a=W_ZERO, b=W_A1, shamt=SH_IMM, imm=-4, shen=True)
    u(alu=ALU_ADD, a=W_A0, bsel=BSEL_Y, d=W_A0, we=True, fl=False)
    u(alu=ALU_ADD, a=W_A0, b=W_F3, d=W_A0, we=True, fl=False)
    u(alu=ALU_AND, a=W_A1, b=W_T1, d=W_A1, we=True, fl=False)
    u(alu=ALU_AND, a=W_A0, b=W_T1, d=W_A0, we=True, fl=False, goto="rt_ew")
    u.lbl("rt_ew_done")
    # rem_top = ((A0 << 32) | (A1 >> 32)) & MASK64 -> T0
    u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=-32, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_AND, a=W_T0, b=W_T1, d=W_T0, we=True, fl=False)
    u(a=W_A1, b=W_ZERO, shamt=SH_IMM, imm=32, wsrc=True, d=W_F1, we=True)
    u(alu=ALU_OR, a=W_T0, b=W_F1, d=W_T0, we=True, fl=False, comment="T0 = rem_top")
    # if (T2 <= T0) q_lo = 0xFFFFFFFF ; else 32-step IU div T0 / b0
    u(alu=ALU_SUB, a=W_T0, b=W_T2, d=W_F1, we=True, fl=True, branch="rt_qsat", cond=BC_C, comment="b0<<32 <= rem_top -> 0xFFFFFFFF")
    u(alu=ALU_ZERO, d=IO_IUR_HI, we=True, fl=False)
    u(alu=ALU_A, a=W_T0, d=IO_IUR_LO, we=True, fl=False, comment="iu_r = rem_top (iu_d still b0<<32)")
    u(fx=FX_IUGO_PREM, imm=32, comment="32-step exact floor q_lo = rem_top / b0")
    u(wait=True)
    u(din=DIN_IUQ_LO, d=W_T0, we=True)
    u(a=W_T0, b=W_ZERO, shamt=SH_IMM, imm=-36, wsrc=True, d=W_T0, we=True)
    u(a=W_T0, b=W_ZERO, shamt=SH_IMM, imm=36, wsrc=True, d=W_T0, we=True, goto="rt_qok", comment="T0 = q_lo[31:0]")
    u.lbl("rt_qsat")
    u(alu=ALU_SUB, a=W_F0, bsel=BSEL_IMM, imm=1, d=W_T0, we=True, fl=False, comment="T0 = 0xFFFFFFFF")
    u.lbl("rt_qok")
    u(alu=ALU_OR, a=W_T3, b=W_T0, d=W_T3, we=True, fl=False, comment="T3 = q = estimateDiv128To64")
    # ---- mul128By64To192(C0=FLOAT_PI_HI, C1=FLOAT_PI_LO, T3=q) -> {F2=term0, F1=term1, F0=term2}
    u(a=W_C1, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_A0, we=True)
    u(a=W_T3, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_A1, we=True)
    u(a=W_A0, b=W_A1, mul=True, comment="prod <- FLOAT_PI_LO * q")
    u(a=W_C0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_A0, we=True)
    u(a=W_ZERO, bsel=BSEL_PLO, shb=True, shamt=SH_IMM, imm=-64, wsrc=True, d=W_F0, we=True, comment="F0 = term2")
    u(a=W_ZERO, bsel=BSEL_PHI, shb=True, shamt=SH_IMM, imm=-64, wsrc=True, d=W_F1, we=True, comment="F1 = hi(PI_LO*q)")
    u(a=W_A0, b=W_A1, mul=True, comment="prod <- FLOAT_PI_HI * q")
    u(alu=ALU_ZERO, d=W_F2, we=True, fl=False, comment="wait 1 cyc")
    u(a=W_ZERO, bsel=BSEL_PLO, shb=True, shamt=SH_IMM, imm=-64, shen=True)
    u(alu=ALU_ADD, a=W_F1, bsel=BSEL_Y, d=W_F1, we=True, fl=False, comment="F1 = term1 + carry")
    u(a=W_ZERO, bsel=BSEL_PHI, shb=True, shamt=SH_IMM, imm=-64, wsrc=True, d=W_F2, we=True, comment="F2 = hi(PI_HI*q)")
    u(a=W_ZERO, b=W_F1, shamt=SH_IMM, imm=-4, shen=True)
    u(alu=ALU_ADD, a=W_F2, bsel=BSEL_Y, d=W_F2, we=True, fl=False, comment="F2 = term0")
    u(alu=ALU_AND, a=W_F1, b=W_T1, d=W_F1, we=True, fl=False, comment="F1 = term1")
    # ---- sub128(B0, B1, F2, F1) -> {A0=z1, A1=z0}
    u(alu=ALU_SUB, a=W_B1, b=W_F1, d=W_A1, we=True, fl=True)
    u(alu=ALU_SUB, a=W_B0, b=W_F2, cin=CIN_B, d=W_A0, we=True, fl=False)
    u(alu=ALU_AND, a=W_A1, b=W_T1, d=W_A1, we=True, fl=False)
    u(alu=ALU_AND, a=W_A0, b=W_T1, d=W_A0, we=True, fl=False)
    # ---- while ((int64)A0 < 0): --q ; add192(A0, A1, F0, 0, C0, C1)
    u.lbl("rt_kw")
    u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T0, we=True)
    u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True, branch="rt_kw_done", cond=BC_NS)
    u(alu=ALU_SUB, a=W_T3, bsel=BSEL_IMM, imm=1, d=W_T3, we=True, fl=False, comment="--q")
    u(alu=ALU_ADD, a=W_F0, b=W_C1, d=W_F0, we=True, fl=False)
    u(a=W_ZERO, b=W_F0, shamt=SH_IMM, imm=-4, shen=True)
    u(alu=ALU_ADD, a=W_A1, bsel=BSEL_Y, d=W_A1, we=True, fl=False)
    u(alu=ALU_ADD, a=W_A1, b=W_C0, d=W_A1, we=True, fl=False)
    u(a=W_ZERO, b=W_A1, shamt=SH_IMM, imm=-4, shen=True)
    u(alu=ALU_ADD, a=W_A0, bsel=BSEL_Y, d=W_A0, we=True, fl=False)
    u(alu=ALU_AND, a=W_F0, b=W_T1, d=W_F0, we=True, fl=False)
    u(alu=ALU_AND, a=W_A1, b=W_T1, d=W_A1, we=True, fl=False)
    u(alu=ALU_AND, a=W_A0, b=W_T1, d=W_A0, we=True, fl=False, goto="rt_kw")
    u.lbl("rt_kw_done")
    # Result of kernel: rSig0 = z0 = A1, rSig1 = term2 = F0 -> move to {A0, A1}
    u(alu=ALU_A, a=W_A1, d=W_A0, we=True, fl=False)
    u(alu=ALU_A, a=W_F0, d=W_A1, we=True, fl=False, goto="rt_halfpi")
    # ---- expDiff == -1
    u.lbl("rt_neg")
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=5, wsrc=True, d=W_A0, we=True, comment="A0 = aSig0 >> 1 (in [63:0])")
    u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0x10, d=W_A1, we=True, fl=False)
    u(a=W_A1, b=W_ZERO, shamt=SH_IMM, imm=-59, wsrc=True, d=W_A1, we=True, comment="A1 = {aSig0[0], 63'b0} (in [63:0])")
    u(alu=ALU_ZERO, d=W_T3, we=True, fl=False, goto="rt_halfpi")
    # ---- expDiff == 0
    u.lbl("rt_eq0")
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_A0, we=True, comment="A0 = aSig0 in [63:0]")
    u(alu=ALU_ZERO, d=W_A1, we=True, fl=False)
    u(alu=ALU_ZERO, d=W_T3, we=True, fl=False)
    u(alu=ALU_SUB, a=W_A0, b=W_C0, d=W_T0, we=True, fl=True, branch="rt_halfpi", cond=BC_NC, comment="aSig0 < PI_HI")
    u(alu=ALU_A, a=W_T0, d=W_A0, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T3, we=True, fl=False, comment="q = 1")
    # ---- Compare {A0, A1} vs PI/2 = {F2, F3} = {C0, C1} >> 1
    u.lbl("rt_halfpi")
    u(a=W_C0, b=W_ZERO, shamt=SH_IMM, imm=1, wsrc=True, d=W_F2, we=True, comment="F2 = (PI_HI >> 1)")
    u(a=W_C1, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T0, we=True)
    u(a=W_C0, b=W_T0, shamt=SH_IMM, imm=-63, wsrc=True, d=W_F3, we=True)
    u(alu=ALU_AND, a=W_F3, b=W_T1, d=W_F3, we=True, fl=False, comment="F3 = {PI_HI[0], PI_LO[63:1]}")
    # Test {A0, A1} vs {F2, F3}: lt_half -> done; eq_half -> flip if q&1; gt_half -> flip, ++q, PI - A
    u(alu=ALU_SUB, a=W_A0, b=W_F2, d=W_T0, we=True, fl=True, branch="rt_out", cond=BC_NC, comment="A0 < F2 -> < PI/2")
    u(branch="rt_gt", cond=BC_NZ, comment="A0 > F2 -> > PI/2")
    u(alu=ALU_SUB, a=W_A1, b=W_F3, d=W_T0, we=True, fl=True, branch="rt_out", cond=BC_NC, comment="A1 < F3 -> < PI/2")
    u(branch="rt_gt", cond=BC_NZ, comment="A1 > F3 -> > PI/2")
    # Exact tie {A0, A1} == PI/2: flip zSign & ++q iff (q & 1)
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=1, d=W_T0, we=True, fl=True)
    u(branch="rt_out", cond=BC_Z)
    u(alu=ALU_ADD, a=W_T3, bsel=BSEL_IMM, imm=1, d=W_T3, we=True, fl=False, sf=(7, SFOP_1))
    u(sf=(0, SFOP_XOR), imm=(0 << 3) | 7, goto="rt_out")
    u.lbl("rt_gt")
    u(alu=ALU_ADD, a=W_T3, bsel=BSEL_IMM, imm=1, d=W_T3, we=True, fl=False, sf=(7, SFOP_1))
    u(sf=(0, SFOP_XOR), imm=(0 << 3) | 7)
    u(alu=ALU_SUB, a=W_C1, b=W_A1, d=W_A1, we=True, fl=True)
    u(alu=ALU_SUB, a=W_C0, b=W_A0, cin=CIN_B, d=W_A0, we=True, fl=False)
    u(alu=ALU_AND, a=W_A1, b=W_T1, d=W_A1, we=True, fl=False)
    u(alu=ALU_AND, a=W_A0, b=W_T1, d=W_A0, we=True, fl=False)
    u.lbl("rt_out")
    u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F0, we=True, comment="F0[67:4] = rSig0")
    u(a=W_A1, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F1, we=True, comment="F1[67:4] = rSig1")
    u(alu=ALU_AND, a=W_T3, bsel=BSEL_IMM, imm=3, d=W_T3, we=True, fl=False, ret2=True, comment="T3 = quadrant (q & 3)")
