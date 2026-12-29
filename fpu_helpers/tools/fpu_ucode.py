#!/usr/bin/env python3
"""fpu_ucode.py - microprogram source of the v2 FPU.

Assembles the control store and the entry table:
    rtl/ao486/fpu/fpu_ucode.hex   control store image ($readmemh)
    rtl/ao486/fpu/fpu_entry.v     opcode -> entry function (included by the top)
    rtl/ao486/fpu/fpu_opfile.hex  operand file image (base image + constants)
and a listing with labels and entry keys (default fpu_helpers/work/).

    fpu_ucode.py [listing_path]

Conventions used throughout the microprograms
  * operand a is ST(0) (stack port a), operand b is the argument: ST(i)
    (stkb = 7) or the converted memory operand (code 7 selects it for the
    memory forms; explicit code 6 = memc); FX_MODE swaps the two roles for
    the "reverse" forms (reg field 5: arg - ST(0)) and selects subtract;
  * frame: significand in bits 67:4, G = 3, R = 2, sticky pool = |bits 1:0;
  * WRF: F0 frame / result significand, A0/A1 operand a significand/exponent,
    B0/B1 operand b, T0..T4 temporaries (see fpu_def.v);
  * SF[0] result sign, SF[1] inexact, SF[2] tiny, SF[3] round increment of
    the unrounded frame, SF[4] deep underflow, SF[5] all-ones significand
    (round routine); the routine modes are set with FX_MODE at the entry.
  * unsupported operand encodings (exponent field non-zero without the
    integer bit: unnormal, pseudo-NaN, pseudo-infinity) are invalid operands
    (486 book, 49.8): the operand-class dispatch sends them to the DIDX_UNSA /
    UNSB slots of the routine's table, which answer IE + the QNaN indefinite.
  * DE (denormal operand, D23): the result paths carry fde=True,
    fcond=BC_ANYDEN on a word that holds both operands on the stack ports
    (a denormal source operand on either port, the raw m32 / m64 encoding
    for a memory operand) - never on a routine-end word, which reads memc
    on port b (the assembler rejects it); the denormal handlers raise it
    unconditionally; NaN and invalid results raise none.
  * call structure: level 0 routines are called from an entry with call and
    return with ret; leaves (rp) are called with call2 / ret2.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fpu_isa import *          # noqa: E402,F401

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))
FPU = os.path.join(REPO, "rtl", "ao486", "fpu")
V2 = FPU                                           # v2 RTL directory (rtl/ao486/fpu/)

u = Ucode()

# stack index taken from fop[2:0] (IMM[3] of the stack-write side effects)
IDX = 8

# x87 load constants in operand file entries OF_CONST_BASE.. (D9 E8..EE)
LOAD_CONSTS = [
    ("FLD1",   "3FFF8000000000000000"),
    ("FLDL2T", "4000D49A784BCD1B8AFE"),
    ("FLDL2E", "3FFFB8AA3B295C17F0BC"),
    ("FLDPI",  "4000C90FDAA22168C235"),
    ("FLDLG2", "3FFD9A209A84FBCFF799"),
    ("FLDLN2", "3FFEB17217F7D1CF79AC"),
    ("FLDZ",   "00000000000000000000"),
]
OF_CONST_BASE = 119


def entry(fop, label, indexed=False):
    u.entry(fop_key(fop), label, indexed)


def op(esc, reg, rm=0, regform=True):
    """Example opcode of a group: esc = 0..7 (D8..DF), reg = /digit or C0+i."""
    return (esc << 8) | ((3 if regform else 0) << 6) | (reg << 3) | rm


def slots(label, targets):
    """Eight consecutive one-word entries (rm = 0..7) jumping to `targets`."""
    u.align(8)
    u.lbl(label)
    for t in targets:
        u(goto=t)


# ============================================================================
# reserved encodings: IE + QNaN indefinite, no stack change, result = QNaN
# ============================================================================
u.lbl("illegal")
u(fie=True, wd=WD_QNAN, res=True, done=True,
  comment="reserved opcode: IE + QNaN indefinite")

# ============================================================================
# unsupported operand encoding of an arithmetic routine (DIDX_UNSA / UNSB):
# invalid operation, the QNaN indefinite to the destination of the command
# ============================================================================
u.lbl("unsup")
u(fx=FX_END, wd=WD_QNAN, fie=True, res=True, done=True,
  comment="unsupported operand: IE + QNaN indefinite")

# ============================================================================
# D9 C0+i  FLD ST(i):  result = ST(i), push
# ============================================================================
u.align(8)
u.lbl("e_fld")
for i in range(8):
    u(stkb=7, fx=FX_PUSH, wd=WD_STB, res=True, done=True, comment="FLD ST(%d)" % i)
entry(0x1C0, "e_fld", indexed=True)

# ============================================================================
# D9 C8+i  FXCH ST(i): values move, tags stay with the physical registers,
#           result = old ST(i)
# ============================================================================
u.lbl("fxch_i")
u(stkb=7, fx=FX_XCH1, imm=IDX, wd=WD_STA, comment="tmp <- ST(i); ST(i) <- ST(0)")
u(fx=FX_XCH2, wd=WD_XTMP, res=True, done=True, comment="ST(0) <- tmp")
slots("e_fxch", ["fxch_i"] * 8)
entry(0x1C8, "e_fxch", indexed=True)

# ============================================================================
# compare family / FXAM
# ============================================================================
def fcom(name, stkb, quiet, pop=False, pop2=False, check_b=True, bzero=False):
    """FCOM-style compare of ST(0) with the port-b operand.

    quiet: QNaN operands do not raise IE.  An empty operand register delivers
    the unordered codes with C1 = 1 and the stack fault (IE + SF + C1); the
    stack effect of the instruction still happens.  Result = the codes.
    """
    imm = (CCSRC_CMP << 4) | ((1 << 8) if quiet else 0) | ((1 << 9) if bzero else 0)
    u.lbl(name)
    u(branch=name + "_f", cond=BC_TAEMPTY, comment="ST(0) empty")
    if check_b:
        u(branch=name + "_f", cond=BC_TBEMPTY, stkb=stkb, comment="ST(i) empty")
    # denormal operand: DE when no operand is NaN (unsupported included) -
    # extF80_compare.cc; the converted memory operand counts by its raw
    # encoding (49.8)
    u(fde=True, fcond=BC_DECOND, stkb=stkb, comment="DE: denormal operand, no NaN")
    u(fx=FX_CC, imm=imm, wd=WD_CC, res=True, done=not (pop or pop2), stkb=stkb,
      comment="compare")
    if pop2:
        u(fx=FX_POP2, done=True)
    elif pop:
        u(fx=FX_POP, done=True)
    u.lbl(name + "_f")
    u(fx=FX_CC, imm=(CCSRC_IMM << 4) | 0xD, comment="unordered codes")
    u(fx=FX_STACKFAULT, imm=(CCSRC_IMM << 4) | 0xD, wd=WD_CC, res=True,
      done=not (pop or pop2))
    if pop2:
        u(fx=FX_POP2, done=True)
    elif pop:
        u(fx=FX_POP, done=True)


fcom("ftst", 0, quiet=False, check_b=False, bzero=True)
# the m32 compare memory forms (D8 /2 /3) convert in ONE word placed directly
# in front of their compare routine: a conditional call returns to the next
# word, so the fall-through of "convert, call the denormal routine if needed"
# is the routine itself - a normal operand costs no word for the test (49.10)
u.lbl("e02m")
u(fx=FX_MEMC, wd=WD_CVT32, raw=True, call="cvtden32", cond=BC_M32DEN,
  comment="operand -> memc ; a denormal: converted by the routine")
fcom("fcom_m", 7, quiet=False)                    # FCOM with the memory operand (code 7 = the argument = memc)
u.lbl("e03m")
u(fx=FX_MEMC, wd=WD_CVT32, raw=True, call="cvtden32", cond=BC_M32DEN,
  comment="operand -> memc ; a denormal: converted by the routine")
fcom("fcomp_m", 7, quiet=False, pop=True)         # FCOMP with the memory operand
entry(op(0, 2, regform=False), "e02m")            # D8 /2 FCOM m32
entry(op(0, 3, regform=False), "e03m")            # D8 /3 FCOMP m32
fcom("fcom_i", 7, quiet=False)                    # FCOM ST(i)
fcom("fcomp_i", 7, quiet=False, pop=True)         # FCOMP ST(i)
fcom("fcompp", 1, quiet=False, pop2=True)         # DE D9
fcom("fucompp", 1, quiet=True, pop2=True)         # DA E9

u.lbl("fxam")
u(branch="fxam_e", cond=BC_TAEMPTY, comment="ST(0) empty")
u(fx=FX_CC, imm=(CCSRC_FXAM << 4), wd=WD_CC, res=True, done=True)
u.lbl("fxam_e")
u(fx=FX_CC, imm=(CCSRC_IMM << 4) | 0x9, wd=WD_CC, res=True, done=True,
  comment="empty: C3 C0 = 1, C2 C1 = 0")

# D9 D0+i: FNOP, reserved (D9 D1 was an undocumented 8087/80287 alias of FCOMP ST(1);
# the 80387 manual lists it as reserved)
u.lbl("fnop")
u(wd=WD_PZERO, res=True, done=True)
slots("e_d9dx", ["fnop"] + ["illegal"] * 7)
entry(0x1D0, "e_d9dx", indexed=True)

# D9 E0+i: FCHS, FABS, -, -, FTST, FXAM, -, -
u.lbl("fchs")
u(fx=FX_STKWR, wd=WD_STA_NEG, res=True, done=True, comment="sign inverted")
u.lbl("fabs")
u(fx=FX_STKWR, wd=WD_STA, imm=3 << 5, res=True, done=True, comment="sign := 0")
slots("e_d9ex", ["fchs", "fabs", "illegal", "illegal", "ftst", "fxam", "illegal", "illegal"])
entry(0x1E0, "e_d9ex", indexed=True)

# ============================================================================
# D9 E8..EE  load constants (operand file entries OF_CONST_BASE + rm)
# ============================================================================
u.align(8)
u.lbl("e_d9e8")
for k, (nm, _) in enumerate(LOAD_CONSTS):
    u(alu=ALU_B, bsel=BSEL_IMM, imm=OF_CONST_BASE + k, d=IO_OFA, we=True, fl=False,
      goto="fldc", comment=nm)
u(goto="illegal")
entry(0x1E8, "e_d9e8", indexed=True)
u.lbl("fldc")
u(comment="operand file read latency (address written by the entry word)")
u(fx=FX_PUSH, wd=WD_OF80, res=True, done=True)

# ============================================================================
# DD C0+i FFREE
# ============================================================================
u.lbl("ffree")
u(fx=FX_FREE, imm=IDX, wd=WD_PZERO, res=True, done=True)
slots("e_ddcx", ["ffree"] * 8)
entry(0x5C0, "e_ddcx", indexed=True)

# ============================================================================
# DD D0+i FST ST(i), DD D8+i FSTP ST(i) - the project reference encoding
# (pre-v2 RTL, skill opcode database, stimulus generator).  NOTE: the table
# in references/intel_book.md lists DD C8+i = FSTP / D0+i = FST, and real
# Intel CPUs execute D0+i = FSTP / D8+i = FST (undocumented); v2 follows the
# reference it is verified against.  DD C8+i is a reserved encoding there.
# ============================================================================
u.lbl("fst_i")
u(fx=FX_STKWR, imm=IDX, wd=WD_STA, res=True, done=True)
slots("e_ddd0", ["fst_i"] * 8)
entry(0x5D0, "e_ddd0", indexed=True)

u.lbl("fstp_i")
u(fx=FX_STKWR, imm=IDX, wd=WD_STA, res=True)
u(fx=FX_POP, done=True)
slots("e_ddd8", ["fstp_i"] * 8)
entry(0x5D8, "e_ddd8", indexed=True)

fcom("fucom_i", 7, quiet=True)
fcom("fucomp_i", 7, quiet=True, pop=True)
# DD E0+i FUCOM ST(i), DD E8+i FUCOMP ST(i) (rm = register index)
slots("e_dde0", ["fucom_i"] * 8)
entry(0x5E0, "e_dde0", indexed=True)
slots("e_dde8", ["fucomp_i"] * 8)
entry(0x5E8, "e_dde8", indexed=True)

# D8 D0+i FCOM ST(i), D8 D8+i FCOMP ST(i) (rm = register index)
slots("e_d8d0", ["fcom_i"] * 8)
entry(0x0D0, "e_d8d0", indexed=True)
slots("e_d8d8", ["fcomp_i"] * 8)
entry(0x0D8, "e_d8d8", indexed=True)

# DE D1 FCOMPP, DE D9 FUCOMPP
# FCOMPP and FUCOMPP are single opcodes: "DE 1101 1001 FCOMPP" and "DA 1110 1001
# FUCOMPP" (80387 PRM Appendix A; IA-32 SDM, NASM, AMD the same); every other DA
# register encoding and DE D0..D8, DE DA..DF are reserved.  An entry is keyed on
# {ESC, reg, regform} - the rm field only selects a slot of an indexed entry -
# so a single-register opcode needs its own slot table.  (Until 2026-12-07 the
# entries followed the skill database, which had FCOMPP on DE D1 and FUCOMPP on
# DE D9: the real FUCOMPP (DA E9) ran as FSUBR and 22 reserved encodings as
# compares - found by the all-opcodes gate against the manual, 49.8.)
slots("e_ded8", ["illegal", "fcompp"] + ["illegal"] * 6)
entry(0x6D8, "e_ded8", indexed=True)
slots("e_dae8", ["illegal", "fucompp"] + ["illegal"] * 6)
entry(0x2E8, "e_dae8", indexed=True)

# ============================================================================
# state / image operations
# ============================================================================
u.lbl("fstcw")
u(fx=FX_RES_CW, done=True, comment="result = {0, cw}")
entry(op(1, 7, regform=False), "fstcw")           # D9 /7

u.lbl("fstsw")
u(fx=FX_RES_SW, done=True, comment="result = {0, sw}")
entry(op(5, 7, regform=False), "fstsw")           # DD /7
# DF E0+i: FSTSW AX is DF E0 only (80387 PRM: "DF 1110 0000 FSTSW AX", E1..E7 reserved)
slots("e_dfe0", ["fstsw"] + ["illegal"] * 7)
entry(0x7E0, "e_dfe0", indexed=True)

u.lbl("fldcw")
u(fx=FX_CWLD, wd=WD_PZERO, res=True, done=True)
entry(op(1, 5, regform=False), "fldcw")           # D9 /5

u.lbl("fnclex")
u(fx=FX_CLEX, wd=WD_PZERO, res=True, done=True)
u.lbl("fninit")
u(fx=FX_INIT, wd=WD_PZERO, res=True, done=True)
slots("e_dbex", ["fnop", "fnop", "fnclex", "fninit", "fnop", "illegal", "illegal", "illegal"])
entry(0x3E0, "e_dbex", indexed=True)

u.lbl("fdecstp")
u(fx=FX_TOPADJ, imm=2, wd=WD_PZERO, res=True, done=True)
u.lbl("fincstp")
u(fx=FX_TOPADJ, imm=1, wd=WD_PZERO, res=True, done=True)
# D9 F0..F7: F2XM1, FYL2X, FPTAN, FPATAN, FXTRACT, FPREM1, FDECSTP, FINCSTP
slots("e_d9fx", ["f2xm1", "fyl2x", "fptan", "fpatan", "fxtract", "fprem1",
                 "fdecstp", "fincstp"])
entry(0x1F0, "e_d9fx", indexed=True)
# D9 F8..FF: FPREM, FYL2XP1, FSQRT, FSINCOS, FRNDINT, FSCALE, FSIN, FCOS
slots("e_d9ff", ["fprem", "fyl2xp1", "fsqrt", "fsincos", "frndint", "fscale", "fsin", "fcos"])
entry(0x1F8, "e_d9ff", indexed=True)

# ============================================================================
# 80-bit memory forms
# ============================================================================
u.lbl("fldm80")
u(fx=FX_PUSH, wd=WD_MEM, res=True, done=True)
entry(op(3, 5, regform=False), "fldm80")          # DB /5
u.lbl("fstpm80")
u(fx=FX_POP, wd=WD_STA, res=True, done=True)
entry(op(3, 7, regform=False), "fstpm80")         # DB /7

# ============================================================================
# FLD m32 / m64: the memory operand is converted by the hardwired converter
# (normal, zero, denormal normalised, infinity, NaN with the quiet bit
# forced - IE for a signalling NaN).  The conversion is exact at every
# CW.PC: the 80387 manual limits the precision control to the results of
# ADD / SUB / MUL / DIV / SQRT ("no other operations are affected by PC",
# 2.1.3) and the compiled golden model converts the operand exactly.  The
# pre-v2 reference rounded an m64 operand to 24 bits at CW.PC = 24 (an
# artefact of its converter going through the shared rounder); that was a
# double rounding - a 1-ulp error whenever the operand sat on a 24-bit
# rounding tie (FPU_LUT_reduction.md 51.5, owner's decision 2026-12-07).
# The conversion lands in memc in the first word, the push word reads the
# registered operand: two words for every operand class.
#
# Denormal operands (49.9, owner's decision of 2026-12-12: the normaliser of
# the converter was removed for -298 LUTs): the entry word converts AND
# calls the conversion routine of its format when the RAW operand is a
# denormal (BC_M32DEN / BC_M64DEN: exponent field 0, fraction non-zero).
# The routine normalises the fraction with the LZC and the shifter and writes
# the operand to memc, then returns to the word after the call: 7 words for a
# denormal operand, 2 for every other class.
# ============================================================================
u.lbl("fldm32")
u(fx=FX_MEMC, wd=WD_CVT32, call="cvtden32d", cond=BC_M32DEN,
  comment="operand -> memc (exact) ; a denormal: DE + converted by the routine")
u(fx=FX_PUSH, wd=WD_STB, stkb=6, fcond=BC_M32SNAN, fie=True, res=True, done=True,
  comment="push memc ; IE for a signalling NaN (suppressed if IM=0; DE still pushes)")
entry(op(1, 0, regform=False), "fldm32")          # D9 /0

u.lbl("fldm64")
u(fx=FX_MEMC, wd=WD_CVT64, call="cvtden64d", cond=BC_M64DEN,
  comment="operand -> memc (exact) ; a denormal: DE + converted by the routine")
u(fx=FX_PUSH, wd=WD_STB, stkb=6, fcond=BC_M64SNAN, fie=True, res=True, done=True,
  comment="push memc ; IE for a signalling NaN (suppressed if IM=0; DE still pushes)")
entry(op(5, 0, regform=False), "fldm64")          # DD /0


# ----------------------------------------------------------------------------
# Denormal m32 / m64 memory operand -> memc, in microcode (49.9).  A
# denormal float is 0.f x 2^emin with the leading 1 of f at bit m: the value
# is 1.f' x 2^(emin - 23 + m) (f32) / x 2^(emax - 52 + m) (f64), i.e. the
# ext80 exponent field is 16234 + m / 15309 + m (the constants of the
# reference converter) and the significand is f with its leading 1 at bit
# 63.  The fraction right-justified in a WRF word has the leading-zero count
# 67 - m, so the field is CONST - LZC (16301 / 15376) and the normalisation
# is a left shift by LZC.  The sign is the memory operand's sign (SFOP_MEMS).
# The word that calls the routine has already written memc with the
# converter's output for the operand class; the routine overwrites it.
# Called from the entry words of FLD and of the arithmetic / compare memory
# forms (level 0): returns to the word after the call.
for _fmt, _frac, _const in (("32", DIN_MEM_F32F, 16301), ("64", DIN_MEM_F64F, 15376)):
    u.lbl("cvtden" + _fmt + "d")
    u(fde=True, comment="FLD m%s denormal operand: raise DE, fall into converter" % _fmt)
    u.lbl("cvtden" + _fmt)
    u(din=_frac, d=W_T0, we=True, comment="T0 <- fraction")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=_const, a=W_T0, d=W_T4, we=True, fl=False, sf=(0, SFOP_MEMS),
      comment="T4 <- %d ; SF0 <- mem sign ; lzc_r <- LZC(T0)" % _const)
    u(a=W_T0, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_F0,
      comment="F0 <- fraction << LZC (leading 1 at bit 67)")
    u(alu=ALU_SUB, a=W_T4, din=DIN_LZC, d=W_T4, we=True, fl=False,
      comment="T4 <- T4 - LZC (exponent field)")
    u(fx=FX_MEMC, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, ret=True, comment="memc <- operand ; return")

# ----------------------------------------------------------------------------
# memory operand of the arithmetic / compare forms (result in memc).
# The 486 converts the operand like FLD (49.8): a NaN keeps its payload and
# its quiet bit as encoded (raw=), so the routine's class dispatch sees a
# signalling NaN and raises IE; infinity is infinity.  The m64 operand is
# converted exactly at every CW.PC (the operation rounds its result).  The
# entry word converts and calls the denormal routine when the raw operand is
# a denormal; a normal operand costs no word for the test.

# ============================================================================
# round-pack subroutine (SoftFloat roundPackToExtF80 semantics, as the
# validated pre-v2 rounder).  CALL2 only (called from inside routines).
#   entry  F0 = frame (normalised significand in 67:4, guard bits below),
#          T4 = signed working exponent (x87 field scale, <= 0 in the
#          denormal range; tested on the WRF B port with BC_TINYB - no flags
#          of the caller are needed), SF0 = sign, SF4 = deep (e < 0)
#   exit   F0 = rounded frame, T4 = exponent field, result in memc
#          ({SF0, T4, F0} with the precision mask, zero / tiny / underflow
#          rules of WD_ASSEMBLED amode); PE / OE / UE raised.
#   SF1 inexact, SF2 tiny, SF3 round increment of the unrounded frame,
#   SF4 deep underflow, SF5 all-ones significand; SF6, SF7 scratch.
#   1. tiny && UM: denormalise the unrounded frame by 1 - e, round at the
#      denormal LSB, the integer bit becomes the exponent field
#   2. otherwise round (increment; carry -> 1.0, e + 1)
#   3. e > 0x7FFE: masked overflow -> infinity / largest finite by RC,
#      unmasked -> e - 0x6000
# ============================================================================
u.lbl("rp")
u(a=W_F0, b=W_T4, sf=(1, SFOP_RPE), branch="rp_tiny", cond=BC_TINYB,
  comment="SF1 = inexact, SF2 = not tiny ; tiny (e <= 0)")
# ---- round
u.lbl("rp_round")
u(branch="rp_chk", cond=BC_NRUP, a=W_F0, comment="no increment")
u(alu=ALU_ADD, a=W_F0, bsel=BSEL_LSB, d=W_F0, we=True, branch="rp_chk", cond=BC_NC,
  comment="F0 += LSB")
u(d=W_F0, din=DIN_ONE, we=True, fl=False, comment="carry: F0 = 1.0")
u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, comment="e += 1")
# ---- range
u.lbl("rp_chk")
u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, ims=True, imm=-0x7FFF, d=W_T0, we=True,
  fflags=True, branch="rp_enc", cond=BC_S, comment="in range ; PE, UE")
# ---- overflow: OE always; masked also raises PE, unmasked raises PE iff SF1 (inexact)
u(foe=True, branch="rp_ovfu", cond=BC_OM, comment="OE ; unmasked: wrapped exponent")
# masked: infinity for RN and for the directed mode that rounds away from
# zero, otherwise the largest finite; the sign decides which mode that is,
# so it is tested first (at most three test words instead of five)
u(fpe=True, branch="rp_ovfn", cond=BC_SF, imm=0, comment="masked overflow: PE ; negative result")
u(branch="rp_inf", cond=BC_RN)
u(branch="rp_inf", cond=BC_RU)
u(goto="rp_max")
u.lbl("rp_ovfn")                                    # negative: RU -> largest, RD -> infinity
u(branch="rp_inf", cond=BC_RN)
u(branch="rp_inf", cond=BC_RD)
# largest finite significand of the precision: bits 67..LSB
u.lbl("rp_max")
u(alu=ALU_B, bsel=BSEL_PCMASK, d=W_F0, we=True, fl=False)
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFE, d=W_T4, we=True, fl=False, goto="rp_enc")
u.lbl("rp_ovfu")
u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, ims=True, imm=-0x6000, d=W_T4, we=True, fl=False,
  comment="unmasked overflow: e -= 0x6000")
u(fpe=True, fcond=BC_SF, imm=1, comment="unmasked overflow: PE iff inexact (SF1)")
u(goto="rp_enc")
u.lbl("rp_inf")
u(d=W_F0, din=DIN_ONE, we=True, fl=False)
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFF, d=W_T4, we=True, fl=False)
u.lbl("rp_enc")
u(fx=FX_MEMC, wd=WD_ASSEMBLED, amode=True, a=W_F0, b=W_T4, ret2=True)
# ---- tiny
u.lbl("rp_tiny")
u(alu=ALU_NOR, a=W_F0, din=DIN_PCLOW, d=W_T0, we=True, sf=(3, SFOP_RUP),
  comment="SF3 = the unrounded frame rounds up ; Z: all delivered bits one")
u(sf=(5, SFOP_Z), branch="rp_tiny_u", cond=BC_UM,
  comment="SF5 = all ones ; underflow unmasked: check boundary, wrap +0x6000")
u(alu=ALU_RSUB, a=W_T4, bsel=BSEL_IMM, imm=1, d=IO_SHREG, we=True, fl=False,
  sf=(2, SFOP_1), comment="masked: SHREG = 1 - e ; SF2 = tiny")
u(a=W_ZERO, b=W_F0, shamt=SH_SHREG, shen=True, shfs=True, we=True, wsrc=True, d=W_F0,
  comment="F0 >>= 1 - e (unrounded)")
u(a=W_F0, sf=(1, SFOP_ANY), comment="inexact at CW.PC precision after denormalisation")
u(branch="rp_enc", cond=BC_NRUP, a=W_F0, fflags=True, comment="no increment")
u(alu=ALU_ADD, a=W_F0, bsel=BSEL_LSB, d=W_F0, we=True, fflags=True, goto="rp_enc",
  comment="round at the denormal LSB")
u.lbl("rp_tiny_u")
u(branch="rp_tiny_ut", cond=BC_SF, imm=4, comment="e < 0 -> definitely tiny")
u(branch="rp_tiny_ut", cond=BC_NSF, imm=5, comment="not all ones -> tiny")
u(branch="rp_round", cond=BC_SF, imm=3, comment="e == 0, all ones, rounds up -> exp=1, NOT tiny")
u.lbl("rp_tiny_ut")
u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=0x6000, d=W_T4, we=True, fl=False, fue=True,
  goto="rp_round", comment="unmasked tiny: T4 += 0x6000 ; UE always ; round normally")

# ============================================================================
# FADD / FSUB family: one routine for all forms.
#   entry     FX_MODE + goto as_dd when both operands are normal numbers;
#             otherwise the dispatch table selects the special handler.
#             The dispatch word (modes active) puts the significand of a on
#             the A operand (its leading-zero count lands in lzc_r), the
#             dispatch table word copies that count into SHREG and puts the
#             significand of b on the A operand: the denormal handlers
#             normalise both operands without an extra word (a same-word count
#             is not implemented, 49.4)
#   modes     subtract (reg field 4 / 5), swap (reg field 5: a = the
#             argument, b = ST(0): a - b), destination (ST(0) / ST(i) /
#             ST(i) + pop, written by the last word FX_END)
# The routine computes a +- b with a = ST(0) (port a) and b = the argument
# (port b); every exit is FX_END: the result goes to the destination.
#
# Flow (reference semantics):
#   specials   NaN (first NaN operand wins, quieted with IE when either
#              signals), infinity, zero (the other operand rounded when its
#              integer bit is set, else passed with the effective sign),
#              denormal -> normalised into A0/A1, B0/B1 (a << SHREG =
#              LZC(a), b << lzc_r = LZC(b)), then the WRF copy of the
#              align / add path; unsupported encodings -> IE + indefinite
#   align      X = operand with the larger exponent, y = the other one
#              shifted right with the jam folded into bit 0 (the reference
#              frame X*16 +- y'); ALU_ADDE subtracts when SF[7] (effective
#              subtraction, set with SFOP_EFFSUB one word before the add) is
#              set.  Stack-port operands never reach the ALU (49.4): the
#              entry word captures the exponents (CA / CB), the alignment
#              word the significand of X (CA), the exponents are loaded into
#              T4 (write-data pass), and the exponent order is the hardwired
#              comparator (BC_EBLT)
#   result     NEGM (effective subtraction with borrow): y - X with the
#              sign of the other operand; FIX (bit 67 clear, or carry out
#              of an addition): exact zero / cancel by LZC / shift right 1;
#              then rp
# ============================================================================
u.stkb_default = 7

MODE_SUB, MODE_SWAP = 1, 2
DST_ST0, DST_STI, DST_POP = 0, 1, 2


def end(comment, **kw):
    """routine end: the result (memc, or the write data given in kw) goes to
    the destination of the command."""
    kw.setdefault("wd", WD_STB)
    kw.setdefault("stkb", 6)
    u(fx=FX_END, res=True, done=True, comment=comment, **kw)


def as_paths(tag, d):
    """Align / add / normalise paths.  d = True ("direct"): the entry word
    captured the two exponents (CA = ea, CB = eb); word 1 subtracts them,
    the alignment word captures the significand of X into CA (the shifter
    low word is the other operand straight from its stack port) and the add
    takes CA.  d = False: everything is in A0/A1, B0/B1.  SF[7] holds the
    effective-subtraction flag.  Stack-port operands are never ALU operands
    (49.4): the exponent order test of the direct path is the hardwired
    comparator BC_EBLT, an exponent reaches the ALU only through a load
    into T4 (write-data pass)."""
    L = lambda s: "as_" + s + tag
    if d:
        A_SIG, B_SIG = dict(ca=True), dict(ca=True)          # X significand: CA
        A_ES, B_ES = dict(din=DIN_STA_ESD), dict(din=DIN_STB_ESD)
        # path "ea >= eb" (y = b >> d, X = a): low word = b from the stack
        # port, CA <- a; path "eb > ea" (y = a >> d, X = b): the other way
        A_LOW = dict(a=W_ZERO, din=DIN_STA_SIG, shb=True, din_a=DIN_STB_SIG, cap=1)
        B_LOW = dict(a=W_ZERO, din=DIN_STB_SIG, shb=True, din_a=DIN_STA_SIG, cap=1)
        E1 = dict(ca=True, bsel=BSEL_CB)                      # the exponents (entry word)
    else:
        A_SIG, B_SIG = dict(a=W_A0), dict(a=W_B0)
        A_ES, B_ES = dict(a=W_A1), dict(a=W_B1)
        A_LOW, B_LOW = dict(a=W_ZERO, b=W_A0), dict(a=W_ZERO, b=W_B0)
        E1 = dict(a=W_A1, b=W_B1)
    # exponent order test: the comparator for the direct path (the operands
    # are on the stack ports), the flag of the subtraction for the WRF path
    CMP = dict(cond=BC_EBLT, fl=False) if d else dict(cond=BC_S)
    # the two exponent words of a path: e = e, e = e + 1, e = e - LZC
    if d:
        def e_to_t4(comment, **es):
            u(d=W_T4, we=True, fl=False, sf=(4, SFOP_CLR), call2="rp", comment=comment, **es)
        def e_plus_1(comment, **es):
            u(d=W_T4, we=True, fl=False, comment="T4 = e", **es)
            u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, sf=(4, SFOP_CLR),
              call2="rp", comment=comment)
        def e_minus_lzc(comment, **es):
            # lzc_r is the count of the unshifted F0 and every word rewrites it
            # from its A operand: the exponent goes into T4 first (B side)
            u(d=W_T4, we=True, fl=False, comment="T4 = e", **es)
            u(a=W_F0, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_F0, comment="F0 <<= LZC")
            u(alu=ALU_SUB, a=W_T4, din=DIN_LZC, d=W_T4, we=True, sf=(4, SFOP_S), call2="rp",
              comment=comment)
    else:
        def e_to_t4(comment, **es):
            u(alu=ALU_A, d=W_T4, we=True, fl=False, sf=(4, SFOP_CLR), call2="rp", comment=comment, **es)
        def e_plus_1(comment, **es):
            u(alu=ALU_ADD, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False, sf=(4, SFOP_CLR),
              call2="rp", comment=comment, **es)
        def e_minus_lzc(comment, **es):
            u(a=W_F0, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_F0, comment="F0 <<= LZC")
            u(alu=ALU_SUB, din=DIN_LZC, d=W_T4, we=True, sf=(4, SFOP_S), call2="rp",
              comment=comment, **es)

    def tail(x):
        """after the add: exponent e = e_X, then round and end"""
        e_to_t4("e = e ; round", **x)
        end("result")

    # ---- ea >= eb: X = a
    u(alu=ALU_SUB, d=IO_SHREG, we=True, branch=L("bb"), sf=(7, SFOP_EFFSUB),
      comment="SHREG = ea - eb ; SF7 = effective subtraction", **dict(E1, **CMP))
    # DE (D23): the alignment word has both operands on the stack ports (a =
    # ST(0), the argument on port b) - a routine-end word reads memc on port
    # b and cannot test it; the WRF path starts from a denormal operand
    # (DIDX_DN*) and raises DE unconditionally
    DE = dict(fde=True, fcond=BC_ANYDEN) if d else dict(fde=True)
    u(shamt=SH_SHREG, shen=True, shfs=True, sf=(0, SFOP_SIGNA),
      comment="y = b >> (ea - eb) ; DE", **dict(B_LOW, **DE))
    u(alu=ALU_ADDE, bsel=BSEL_Y, d=W_F0, we=True, branch=L("zsga"), cond=BC_NEGM,
      comment="a +- y ; a < y (effective subtraction)", **A_SIG)
    u(a=W_F0, branch=L("adja"), cond=BC_FIX)
    u.lbl(L("ea"))
    tail(A_ES)
    u.lbl(L("zsga"))
    u(branch=L("nega"), cond=BC_NZ, comment="a < y : magnitudes decide")
    u(goto="as_xz", comment="exact zero")
    u.lbl(L("nega"))
    u(alu=ALU_RSUB, bsel=BSEL_Y, d=W_F0, we=True, sf=(0, SFOP_BOP),
      branch=L("adja"), cond=BC_FIX, comment="y - a", **A_SIG)
    u(goto=L("ea"))
    u.lbl(L("adja"))
    u(branch=L("carrya"), cond=BC_CARRY, comment="carry of an addition")
    u(branch="as_xz", cond=BC_Z, comment="exact zero")
    u(goto=L("cana"), comment="cancellation")
    u.lbl(L("carrya"))
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=1, shen=True, shfs=True, we=True, wsrc=True,
      d=W_F0, comment="carry: F0 >>= 1")
    u(a=W_F0, din=DIN_ONE, alu=ALU_OR, d=W_F0, we=True, fl=False, comment="integer bit")
    e_plus_1("e = ea + 1", **A_ES)
    end("result")
    u.lbl(L("cana"))
    e_minus_lzc("e = ea - LZC", **A_ES)
    end("result")

    # ---- eb > ea: X = b
    u.lbl(L("bb"))
    u(alu=ALU_RSUB, d=IO_SHREG, we=True, fl=False, comment="SHREG = eb - ea", **E1)
    u(shamt=SH_SHREG, shen=True, shfs=True, sf=(0, SFOP_BOP),
      comment="y = a >> (eb - ea) ; effective sign of b ; DE", **dict(A_LOW, **DE))
    u(alu=ALU_ADDE, bsel=BSEL_Y, d=W_F0, we=True, branch=L("zsgb"), cond=BC_NEGM,
      comment="b +- y ; b < y (effective subtraction)", **B_SIG)
    u(a=W_F0, branch=L("adjb"), cond=BC_FIX)
    u.lbl(L("eb"))
    tail(B_ES)
    u.lbl(L("zsgb"))
    u(branch=L("negb"), cond=BC_NZ, comment="b < y : magnitudes decide")
    u(goto="as_xz", comment="exact zero")
    u.lbl(L("negb"))
    u(alu=ALU_RSUB, bsel=BSEL_Y, d=W_F0, we=True, sf=(0, SFOP_SIGNA),
      branch=L("adjb"), cond=BC_FIX, comment="y - b", **B_SIG)
    u(goto=L("eb"))
    u.lbl(L("adjb"))
    u(branch=L("carryb"), cond=BC_CARRY, comment="carry of an addition")
    u(branch="as_xz", cond=BC_Z, comment="exact zero")
    u(goto=L("canb"), comment="cancellation")
    u.lbl(L("carryb"))
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=1, shen=True, shfs=True, we=True, wsrc=True,
      d=W_F0, comment="carry: F0 >>= 1")
    u(a=W_F0, din=DIN_ONE, alu=ALU_OR, d=W_F0, we=True, fl=False, comment="integer bit")
    e_plus_1("e = eb + 1", **B_ES)
    end("result")
    u.lbl(L("canb"))
    e_minus_lzc("e = eb - LZC", **B_ES)
    end("result")

# ---- operands straight from the stack ports: significands in the capture
#      registers (entry word), exponents from the stack ports
u.lbl("as_dd")
as_paths("d", True)

def pn_handlers(pfx, cont):
    """Denormal / unnormal operands: normalised into the WRF first, then the
    routine continues at `cont` with A0 / A1 = normalised significand and
    working exponent of a (B0 / B1 of b).
      significand <<= LZC, exponent = (denormal ? 1 : exp) - LZC
    entry: SHREG = LZC(a), lzc_r = LZC(b), CB = exponent of b (dispatch
    word).  lzc_r is the count of the A operand of the previous word, so a
    word that needs it must not read anything else into the A operand before
    (words on the way to these handlers keep din_a = the significand of b).
    An operand with its integer bit set is loaded as is: a pseudo-denormal
    keeps exponent 0 (the reference engines do not normalise it)."""
    u.lbl(pfx + "_pna")                             # a only
    u(din=DIN_STA_ESD, d=W_T0, we=True, comment="T0 = exponent of a (denormal ? 1 : exp)")
    u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_A0,
      comment="A0 = normalised significand of a")
    u(a=W_T0, din=DIN_SHREG, alu=ALU_SUB, d=W_A1, we=True, fl=False, comment="A1 = exponent")
    u(din=DIN_STB_SIG, d=W_B0, we=True)
    u(din=DIN_STB_ESD, d=W_B1, we=True, sf=(7, SFOP_EFFSUB), goto=cont)
    u.lbl(pfx + "_pnb")                             # b only
    u(din_a=DIN_STB_SIG, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_B0,
      comment="B0 = normalised significand of b")
    u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_B1, we=True, fl=False,
      comment="B1 = exponent (CB, dispatch word) - LZC")
    u(din=DIN_STA_SIG, d=W_A0, we=True)
    u(din=DIN_STA_ESD, d=W_A1, we=True, sf=(7, SFOP_EFFSUB), goto=cont)
    u.lbl(pfx + "_pnab")                            # both
    # b first: its count is in lzc_r (table word) and every word rewrites lzc_r
    # from its A operand; a's count is in SHREG
    u(din_a=DIN_STB_SIG, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_B0,
      comment="B0 = normalised significand of b")
    u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_B1, we=True, fl=False, comment="B1 = exponent")
    u(din=DIN_STA_ESD, d=W_T0, we=True, comment="T0 = exponent of a")
    u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_A0,
      comment="A0 = normalised significand of a")
    u(a=W_T0, din=DIN_SHREG, alu=ALU_SUB, d=W_A1, we=True, fl=False, sf=(7, SFOP_EFFSUB),
      goto=cont, comment="A1 = exponent")


pn_handlers("as", "as_w")
u.lbl("as_w")
as_paths("w", False)

# ---- exact zero of an effective subtraction: sign sa & effective sb, -0 under round-down
u.lbl("as_xz")
u(sf=(0, SFOP_RDD), fde=True, fcond=BC_ANYDEN)
end("exact zero: +0, or -0 under round-down", wd=WD_ZERO)

# ---- specials (reference order: NaN, infinity, zero)
u.lbl("as_nana")
u(branch="as_nanaq", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_EQ), comment="b signals")
u(branch="as_nanaq", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_EQ), comment="a signals")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="quiet NaN a")
u.lbl("as_nanaq")
u(fx=FX_END, wd=WD_STA_QUIET, fie=True, res=True, done=True, comment="NaN a quieted")
u.lbl("as_nanb")
u(branch="as_nanbq", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_EQ), comment="b signals")
u(fx=FX_END, wd=WD_STB, res=True, done=True, comment="quiet NaN b")
u.lbl("as_nanbq")
u(fx=FX_END, wd=WD_STB_QUIET, fie=True, res=True, done=True, comment="NaN b quieted")

# ---- specials (reference order: NaN, infinity, zero).  Since 49.8 the
#      infinity slots hold real infinities only and the other operand of a
#      zero slot always has its integer bit: the unsupported encodings
#      (DIDX_UNSA / UNSB) come first.  Infinity and finite results carry DE
#      when the other operand is denormal; NaN and the invalid inf - inf
#      raise none.
u.lbl("as_infa")
u(branch="as_infab", cond=BC_CLS, cls=(1, CLS_INF, CLT_EQ), comment="both infinite")
u.lbl("as_infa_res")
u(fx=FX_END, wd=WD_STA, imm=1 << 5, res=True, done=True, fde=True, fcond=BC_ANYDEN,
  comment="infinity, sign of a")
u.lbl("as_infab")
u(branch="as_infa_res", cond=BC_NEFFSUB, comment="same effective sign")
u(fx=FX_END, wd=WD_QNAN, fie=True, res=True, done=True, comment="inf - inf")
u.lbl("as_infb")
u(fx=FX_END, wd=WD_STB, imm=(1 << 5) | 0x10, res=True, done=True, fde=True, fcond=BC_ANYDEN,
  comment="infinity, effective sign of b")

u.lbl("as_zera")                                   # a zero: result is +- b
u(branch="as_bz", cond=BC_CLS, cls=(1, CLS_ZERO, CLT_EQ), din_a=DIN_STB_SIG, comment="both zero ; keep lzc_r=LZC(b)")
# true denormal b + 0: normalise and round through rp (Bochs extF80_addsub.cc
# honours CW.PC and unmasked UM on denormal + 0)
u(branch="as_passb", cond=BC_NBIB, din_a=DIN_STB_SIG, comment="denormal b: normalise & round ; keep lzc_r=LZC(b)")
u(goto="as_rpb")
u.lbl("as_zerb")                                   # b zero: result is a
u(branch="as_passa", cond=BC_NAIB, comment="denormal a: normalise & round")
u(goto="as_rpa")
u.lbl("as_passb")
u(din_a=DIN_STB_SIG, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_F0, sf=(0, SFOP_BOP),
  fde=True, comment="denormal b normalised ; SF0 = effective sign b ; DE")
u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_T4, we=True, sf=(4, SFOP_S), call2="rp",
  comment="T4 = 1 - LZC(b) ; SF4 = sign ; round")
end("result")
u.lbl("as_passa")
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_F0,
  cap=2, din=DIN_STA_ESD, sf=(0, SFOP_SIGNA), fde=True, comment="denormal a normalised ; CB <- 1 ; DE")
u(cb=True, din=DIN_SHREG, alu=ALU_SUB, d=W_T4, we=True, sf=(4, SFOP_S), call2="rp",
  comment="T4 = 1 - LZC(a) ; SF4 = sign ; round")
end("result")
u.lbl("as_rpb")
u(d=W_F0, din=DIN_STB_SIG, we=True, fl=False, sf=(0, SFOP_BOP), fde=True, fcond=BC_ANYDEN)
u(din=DIN_STB_ESD, d=W_T4, we=True, sf=(4, SFOP_CLR), call2="rp", comment="e = eb ; round")
end("result")
u.lbl("as_rpa")
u(d=W_F0, din=DIN_STA_SIG, we=True, fl=False, sf=(0, SFOP_SIGNA), fde=True, fcond=BC_ANYDEN)
u(din=DIN_STA_ESD, d=W_T4, we=True, sf=(4, SFOP_CLR), call2="rp", comment="e = ea ; round")
end("result")
u.lbl("as_bz")                                     # sign: sa & effective sb, or -0 under round-down
u(sf=(2, SFOP_SIGNA))
u(sf=(3, SFOP_BOP))
u(sf=(0, SFOP_AND), imm=(2 << 3) | 3)
u(sf=(4, SFOP_XOR), imm=(2 << 3) | 3)
u(branch="as_bzrd", cond=BC_RD)
end("+0", wd=WD_ZERO)
u.lbl("as_bzrd")
u(sf=(0, SFOP_OR), imm=4)
end("-0", wd=WD_ZERO)

# ---- dispatch table of the operand classes (FUC_JDISP: BADDR + DIDX)
u.align(16)
u.lbl("as_tab")
# the table word copies the count of a (lzc_r) into SHREG and puts the
# significand of b on the A operand: the denormal handlers start with
# SHREG = LZC(a), lzc_r = LZC(b)
for t in ("as_dd", "as_nana", "as_nanb", "as_infa", "as_infb", "as_zera", "as_zerb",
          "as_pna", "as_pnb", "as_pnab", "unsup", "unsup"):
    u(goto=t, din_a=DIN_STB_SIG, din=DIN_LZC, d=IO_SHREG, we=True)
for _ in range(4):
    u(goto="illegal")                              # 12..15: reserved classes


def as_entry(en, kind, mode):
    """Arithmetic entry: operand conversion (memory forms), FX_MODE, dispatch."""
    u.lbl(en)
    if kind == "m32":
        u(fx=FX_MEMC, wd=WD_CVT32, raw=True, call="cvtden32", cond=BC_M32DEN,
          comment="operand -> memc ; a denormal: converted by the routine")
    elif kind == "m64":
        u(fx=FX_MEMC, wd=WD_CVT64, raw=True, call="cvtden64", cond=BC_M64DEN,
          comment="operand -> memc ; a denormal: converted by the routine")
    # FX_MODE with the capture of both exponents (CA = ea, CB = eb, swapped
    # for the new mode: the entry word still sees the old port assignment);
    # the fast path branches on the operand classes
    u(fx=FX_MODE, imm=mode, branch="as_dd", cond=BC_NOSPEC, din_a=DIN_STA_ESD, din=DIN_STB_ESD,
      cap=3, comment=("sub " if mode & MODE_SUB else "add ") +
                     ("arg - ST(0)" if mode & MODE_SWAP else "ST(0) op arg"))
    # the modes are active from this word on (a is the argument in the swap mode)
    # (the dispatch word also copies the exponent of b into CB: the
    # denormal handlers subtract the leading-zero count from it)
    u(branch="as_tab", jdisp=True, din_a=DIN_STA_SIG, din=DIN_STB_ESD, cap=2,
      comment="special operand ; lzc_r <- LZC(a), CB <- exponent of b")


# operand conventions of the reference RTL: order by the reg field
# (4: ST(0) - arg, 5: arg - ST(0); 0: add), destination by ESC
# (D8 -> ST(0), DC -> ST(i), DE -> ST(i) + pop; memory forms -> ST(0)).
# Register forms exist for D8, DC and DE only: every DA register encoding is
# reserved on the 80387 (except DA E9 FUCOMPP) and so are DC D0+i / D8+i (the
# compares are memory forms there) - 80387 PRM Appendix A.
AS_REG_DEST = {0: DST_ST0, 4: DST_STI, 6: DST_POP}
for esc, dst in AS_REG_DEST.items():
    for reg in (0, 4, 5):
        en = "e%d%d" % (esc, reg)
        mode = (MODE_SUB if reg else 0) | (MODE_SWAP if reg == 5 else 0) | (dst << 2)
        as_entry(en, None, mode)
        entry(op(esc, reg), en)

for esc, kind in ((0, "m32"), (4, "m64")):          # real memory forms (D8, DC)
    for reg in (0, 4, 5):
        en = "e%d%dm" % (esc, reg)
        mode = (MODE_SUB if reg else 0) | (MODE_SWAP if reg == 5 else 0) | (DST_ST0 << 2)
        as_entry(en, kind, mode)
        entry(op(esc, reg, regform=False), en)
    # compare memory forms: the m32 forms (D8 /2 /3) are the words in front
    # of the compare routines (above); the m64 forms (DC /2 /3) convert and
    # call the denormal routine when needed, then jump (2 words; the call /
    # return pair of the old converter word is gone)
    if kind == "m64":
        for reg, nm in ((2, "fcom_m"), (3, "fcomp_m")):
            en = "e%d%dm" % (esc, reg)
            u.lbl(en)
            u(fx=FX_MEMC, wd=WD_CVT64, raw=True, call="cvtden64", cond=BC_M64DEN,
              comment="operand -> memc ; a denormal: converted by the routine")
            u(goto=nm)
            entry(op(esc, reg, regform=False), en)


# ============================================================================
# FMUL family: ST(0) x argument - register forms D8 / DC / DE C8+i (all read
# the reg field 1: there is no "reverse" multiply; the destination follows
# the ESC: ST(0) / ST(i) / ST(i) + pop), memory forms D8 /1 m32real and
# DC /1 m64real (-> ST(0)).  No subtract / swap mode.
# Reference semantics (pre-v2 multiply engine and its specials, which differ
# from the add's):
#   NaN     the first NaN operand wins and a signalling NaN is quieted: a
#           signals -> quiet a, else b signals -> quiet b, else NaN a, else
#           NaN b; IE when the selected operand signals
#   inf x 0 IE + QNaN indefinite; infinity x anything else -> infinity with
#           the exclusive-or sign
#   zero    signed zero (exclusive-or sign), not rounded
#   unsupported encoding (unnormal, pseudo-NaN, pseudo-infinity): invalid
#           operand, DIDX_UNSA / UNSB (486 book, 49.8) - until then these
#           forms were normalised here (dispatch mode D21)
#   denormal   normalised like the reference engine (sig <<= LZC,
#           exp = 1 - LZC); a pseudo-denormal keeps exponent 0
#   DE (D23, the operand-exception model of the Bochs x87 softfloat): a
#           source operand with exponent field 0 and a non-zero significand
#           (pseudo-denormals included; a denormal m32 / m64 operand of the
#           memory forms) raises DE on every result path whose operands are
#           not NaN - infinity and zero results included (extF80_mul.cc
#           infArg; 49.7 had dropped it from the infinity results by a
#           misreading, 49.8): fde=True, fcond=BC_ANYDEN on the words that
#           hold both operands on the stack ports (direct path, zero and
#           infinity results), unconditionally in the denormal handlers
#   product frame {prod[127:64], G = prod[63], R = prod[62], S = |prod[61:0]},
#           e = ea + eb - 16382; prod[127] clear: frame >> 1, e - 1; then rp
# ============================================================================
def mul_entry(en, kind, dst):
    """FMUL entry: operand conversion (memory forms), FX_MODE (destination),
    the capture of the significand of a (multiplier A operand of the direct
    path) and of the raw exponent of b (direct path), dispatch.
    The entry word is the LZC source of significand a; the dispatch word
    copies that count into SHREG (the normalisation amount of a), puts the
    significand of b on the A operand (lzc_r = LZC(b)) and dispatches; the
    table word normalises b into B0 (a plain copy when b has its integer
    bit) and captures the denormal-scale exponent of b - so no handler
    word is spent on setup."""
    u.lbl(en)
    if kind == "m32":
        u(fx=FX_MEMC, wd=WD_CVT32, raw=True, call="cvtden32", cond=BC_M32DEN,
          comment="operand -> memc ; a denormal: converted by the routine")
        u(fx=FX_MODE, imm=dst << 2, branch="mu_dd", cond=BC_NOSPEC, din_a=DIN_STA_SIG,
          din=DIN_STB_ESD, cap=3, comment="ST(0) x arg: CA <- sig a, CB <- eb ; lzc_r <- LZC(a)")
    elif kind == "m64":
        u(fx=FX_MEMC, wd=WD_CVT64, raw=True, call="cvtden64", cond=BC_M64DEN,
          comment="operand -> memc ; a denormal: converted by the routine")
        u(fx=FX_MODE, imm=dst << 2, branch="mu_dd", cond=BC_NOSPEC, din_a=DIN_STA_SIG,
          din=DIN_STB_ESD, cap=3, comment="ST(0) x arg: CA <- sig a, CB <- eb ; lzc_r <- LZC(a)")
    else:
        u(fx=FX_MODE, imm=dst << 2, branch="mu_dd", cond=BC_NOSPEC, din_a=DIN_STA_SIG,
          din=DIN_STB_ESD, cap=3, comment="ST(0) x arg: CA <- sig a, CB <- eb ; lzc_r <- LZC(a)")
    u(branch="mu_tab", jdisp=True, din=DIN_LZC, d=IO_SHREG, we=True, din_a=DIN_STB_SIG,
      comment="special operand ; SHREG <- LZC(a), lzc_r <- LZC(b)")


# ---- product, frame and exponent.  PROD is valid from the second word
#      after the MUL word (the operand registers are registered, 49.4 T10);
#      in every path the exponent words lie in between, so there is no wait
#      word.  MA is the ALU A operand (WRF[A] / CA), MB the shifter low word
#      (WRF[B], or the stack port b significand with SHB and din=).
#      The product reaches the shifter through the WRF: BSEL_PHI is
#      {prod[127:64], 4'b0} (the A-word position, bits 67:4) and BSEL_PLO is
#      {prod[63:0], 4'b0}, so as a pair they leave a 4-bit hole (the high half
#      sits at shifter index k + 8, the low half at k + 4).  The first word
#      closes it: the window start 4 of {W_ZERO, PHI} = {4'b0, prod[127:64]},
#      so that {A0, PLO} is the contiguous prod << 4 and prod[k] sits at index
#      k + 4; in the same word the ALU passes PHI, whose bit 67 (prod[127])
#      goes to the sign flag (the shifter has no flags, T1) and into SF4.
#      The reference frame is the window prod >> 4 (start 64) when prod[127]
#      is set and prod >> 5 (start 63) when it is clear - the latter is the
#      former shifted LEFT with the sticky pool, so no conditional right shift
#      (SH_SF) can make it: the start is 64 - SF4.  SHREG is written with
#      4 + SF4 (the immediate 4 also selects SF4 in CIN_SF) and used with
#      IMS (start = 68 - SHREG); the next word copies the still-registered
#      sign flag into SF6, where the exponent word finds it: 16382 mod 8 = 6
#      selects SF6 for its borrow-in, e = ea + eb - 16382 - (prod[127] clear).
#   direct path (both operands have their integer bit; the entry word
#      captured CA = sig a, CB = eb): the MUL word takes MB straight from
#      stack port b and captures ea into CA (read as the multiplicand, then
#      overwritten - the capture registers are non-blocking, fpu_isa.py
#      "cap="); the next word is the exponent sum, and the product is valid
#      in the word after (the first word of the tail).
u.lbl("mu_dd")
u(mul=True, ca=True, shb=True, din=DIN_STB_SIG, cap=1, din_a=DIN_STA_ESD, sf=(0, SFOP_SGNX),
  fde=True, fcond=BC_ANYDEN, comment="MA, MB <- sig a, sig b ; CA <- ea ; SF0 = sign xor ; DE (both ports here)")
u(alu=ALU_ADD, ca=True, bsel=BSEL_CB, d=W_T4, we=True, fl=False, comment="T4 = ea + eb")

u.lbl("mu_tail")                                # T4 = ea + eb ; PROD valid
u(a=W_ZERO, bsel=BSEL_PHI, shb=True, shamt=SH_IMM, imm=-64, shen=True, we=True, wsrc=True, d=W_A0,
  alu=ALU_B, sf=(4, SFOP_NS), comment="A0 = {4'b0, prod[127:64]} ; SF4 = prod[127] clear")
u(alu=ALU_ADD, a=W_ZERO, bsel=BSEL_IMM, imm=4, cin=CIN_SF, d=IO_SHREG, we=True, fl=False,
  comment="SHREG = 4 + (prod[127] clear): window start 64 / 63")
u(a=W_A0, bsel=BSEL_PLO, shb=True, shamt=SH_SHREG, ims=True, shen=True, shfs=True, we=True, wsrc=True,
  d=W_F0, sf=(6, SFOP_NS), comment="F0 = {prod >> 4 or 5}[63:0] with G, R, S ; SF6 = prod[127] clear")
u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=16382, cin=CIN_SF, d=W_T4, we=True, sf=(4, SFOP_S), call2="rp",
  comment="T4 = ea + eb - 16382 - (prod[127] clear)")
end("result")

# ---- specials (reference order: NaN, infinity, zero).  Infinity and zero
#      results carry DE when the other operand is denormal; NaN and the
#      invalid inf x 0 raise none.
u.lbl("mu_nana")                                   # a NaN, b anything
u(branch="mu_nanaq", cond=BC_CLS, cls=(0, CLS_QNAN, CLT_EQ), comment="a is quiet")
u(fx=FX_END, wd=WD_STA_QUIET, fie=True, res=True, done=True, comment="signalling NaN a quieted")
u.lbl("mu_nanaq")
u(branch="mu_nanbq", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_EQ), comment="b signals: the first NaN operand")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="quiet NaN a")
u.lbl("mu_nanb")                                   # b NaN, a not
u(branch="mu_nanbq", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_EQ), comment="b signals")
u(fx=FX_END, wd=WD_STB, res=True, done=True, comment="quiet NaN b")
u.lbl("mu_nanbq")
u(fx=FX_END, wd=WD_STB_QUIET, fie=True, res=True, done=True, comment="signalling NaN b quieted")

u.lbl("mu_infa")                                   # a infinity, b neither NaN nor infinity
u(branch="mu_infq", cond=BC_CLS, cls=(1, CLS_ZERO, CLT_EQ), comment="infinity x 0")
u(goto="mu_inf")
u.lbl("mu_infb")                                   # b infinity, a neither NaN nor infinity
u(branch="mu_infq", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ), comment="0 x infinity")
u.lbl("mu_inf")                                    # infinity with the exclusive-or sign: {SF0, 7FFF, 1.0}
u(d=W_F0, din=DIN_ONE, we=True, fl=False, sf=(0, SFOP_SGNX), fde=True, fcond=BC_ANYDEN,
  comment="F0 = 1.0 ; SF0 = sign xor ; DE when the other operand is denormal")
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFF, d=W_T4, we=True, fl=False)
end("infinity, sign xor", wd=WD_ASSEMBLED, a=W_F0, b=W_T4)
u.lbl("mu_infq")
end("infinity x zero: IE + QNaN indefinite", wd=WD_QNAN, fie=True)
u.lbl("mu_zero")                                  # a or b zero (the other may be denormal)
u(sf=(0, SFOP_SGNX), fde=True, fcond=BC_ANYDEN, comment="SF0 = sign xor ; DE when the other operand is denormal")
end("zero, sign xor", wd=WD_ZERO)

# ---- denormal operands (exponent field 0 without the integer bit; the
#      unnormals and the exponent-7FFF forms are invalid operands since
#      49.8), normalised like the reference engine: sig <<= LZC,
#      exp = 1 - LZC (DIN_*_ESD); an operand with its integer bit set keeps
#      its raw exponent (a pseudo-denormal keeps 0).  Entry state: SHREG =
#      LZC(a) (dispatch word), lzc_r = LZC(b), B0 = sig b << LZC(b) (table
#      word: the raw significand when b has its integer bit), CB = exponent
#      of b in the denormal scale (table word), CA = sig a (entry word).
#      DE is raised unconditionally on the exponent word of each handler.
u.lbl("mu_pnb")                                    # b only: a has its integer bit
u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_B1, we=True, fl=False, comment="B1 = exponent of b - LZC(b)")
u(mul=True, ca=True, b=W_B0, cap=1, din_a=DIN_STA_ESD, sf=(0, SFOP_SGNX),
  comment="MA, MB <- sig a, sig b ; CA <- ea ; SF0 = sign xor")
u(alu=ALU_ADD, ca=True, b=W_B1, d=W_T4, we=True, fl=False, goto="mu_tail", fde=True,
  comment="T4 = ea + eb ; DE: b was a denormal")

u.lbl("mu_pna")                                    # a only: b has its integer bit
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_A0, cap=2, din=DIN_STA_ESD,
  comment="A0 = normalised significand of a ; CB <- exponent of a")
u(cb=True, din=DIN_SHREG, alu=ALU_SUB, d=W_A1, we=True, fl=False, comment="A1 = exponent of a - LZC(a)")
u(mul=True, a=W_A0, b=W_B0, cap=1, din_a=DIN_STB_ESD, sf=(0, SFOP_SGNX),
  comment="MA, MB <- sig a, sig b ; CA <- eb ; SF0 = sign xor")
u(alu=ALU_ADD, ca=True, b=W_A1, d=W_T4, we=True, fl=False, goto="mu_tail", fde=True,
  comment="T4 = ea + eb ; DE: a was a denormal")

u.lbl("mu_pnab")                                   # both
u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_B1, we=True, fl=False, comment="B1 = exponent of b - LZC(b)")
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_A0, cap=2, din=DIN_STA_ESD,
  comment="A0 = normalised significand of a ; CB <- exponent of a")
u(cb=True, din=DIN_SHREG, alu=ALU_SUB, d=W_A1, we=True, fl=False, comment="A1 = exponent of a - LZC(a)")
u(mul=True, a=W_A0, b=W_B0, sf=(0, SFOP_SGNX), comment="MA, MB <- sig a, sig b ; SF0 = sign xor")
u(alu=ALU_ADD, a=W_A1, b=W_B1, d=W_T4, we=True, fl=False, goto="mu_tail", fde=True,
  comment="T4 = ea + eb ; DE: both operands were denormals")

# ---- dispatch table of the operand classes (FUC_JDISP: BADDR + DIDX).  The
#      table word normalises b into B0 (lzc_r = LZC(b) from the dispatch
#      word) and captures the denormal-scale exponent of b for the handlers.
u.align(16)
u.lbl("mu_tab")
for t in ("mu_dd", "mu_nana", "mu_nanb", "mu_infa", "mu_infb", "mu_zero", "mu_zero",
          "mu_pna", "mu_pnb", "mu_pnab", "unsup", "unsup"):
    u(goto=t, din_a=DIN_STB_SIG, b=W_ZERO, shamt=SH_NEG_LZC, shen=True, we=True, wsrc=True, d=W_B0,
      cap=2, din=DIN_STB_ESD)
for _ in range(4):
    u(goto="illegal")                              # 12..15: reserved classes

# operand conventions of the reference RTL: every register form reads
# ST(0) x ST(i); destination by ESC (D8 -> ST(0), DC -> ST(i), DE -> ST(i) +
# pop; memory forms -> ST(0))
for esc, dst in ((0, DST_ST0), (4, DST_STI), (6, DST_POP)):
    en = "e%d1" % esc
    mul_entry(en, None, dst)
    entry(op(esc, 1), en)
for esc, kind in ((0, "m32"), (4, "m64")):         # D8 /1 m32real, DC /1 m64real
    en = "e%dm1" % esc
    mul_entry(en, kind, DST_ST0)
    entry(op(esc, 1, regform=False), en)


# ============================================================================
# FDIV / FDIVR family (step 6c): register forms D8 / DC / DE /6 /7 (reg = 6:
# ST(0) / arg; reg = 7: arg / ST(0) via MODE_SWAP; destination follows ESC:
# D8 -> ST(0), DC -> ST(i), DE -> ST(i) + pop), memory forms D8 /6 /7 m32real
# and DC /6 /7 m64real (-> ST(0)).
#
# Operand rules (oracle v3 / 486-book / Bochs softfloat):
#   unsupported  DIDX_UNSA / UNSB -> shared unsup (IE + QNaN indefinite, no DE/ZE)
#   NaN          first NaN wins (shared mu_nana / mu_nanb, no DE)
#   inf / inf    IE + QNaN indefinite (shared mu_infq, no DE)
#   inf / finite infinity with sign xor (shared mu_inf, DE if b denormal; inf/0 no ZE)
#   finite / inf signed zero (shared mu_zero, DE if a denormal)
#   0 / 0        IE + QNaN indefinite (shared mu_infq, no DE)
#   0 / nonzero  signed zero (shared mu_zero, DE if b denormal)
#   nonzero / 0  infinity with sign xor + ZE only (NO DE even if a is denormal)
#   finite       normalised denormals (sig <<= LZC, exp = 1 - LZC; pseudo-denormal
#                keeps raw exp 0); non-restoring 68-step IU with dividend R pre-shifted
#                right by 1 in IO_IUR_LO ([66:3]) and divisor D in IO_IUD_LO ([67:4]);
#                Q[67:0] is already the exact 68-bit frame when Q[67] == 1 (e = ea - eb + 16383),
#                else F0 = Q + Q (e = ea - eb + 16382); then call2 rp.
# ============================================================================
def div_entry(en, kind, mode):
    """FDIV / FDIVR entry: operand conversion (memory forms), FX_MODE (swap /
    destination) capturing both exponents CA = ea, CB = eb (swapped for
    MODE_SWAP), fast-path branch on BC_NOSPEC, else dispatch."""
    u.lbl(en)
    if kind == "m32":
        u(fx=FX_MEMC, wd=WD_CVT32, raw=True, call="cvtden32", cond=BC_M32DEN,
          comment="operand -> memc ; a denormal: converted by the routine")
    elif kind == "m64":
        u(fx=FX_MEMC, wd=WD_CVT64, raw=True, call="cvtden64", cond=BC_M64DEN,
          comment="operand -> memc ; a denormal: converted by the routine")
    u(fx=FX_MODE, imm=mode, branch="dv_dd", cond=BC_NOSPEC, din_a=DIN_STA_ESD, din=DIN_STB_ESD,
      cap=3, comment=("arg / ST(0)" if mode & MODE_SWAP else "ST(0) / arg") + ": CA <- ea, CB <- eb")
    u(branch="dv_tab", jdisp=True, din_a=DIN_STA_SIG, din=DIN_STB_ESD, cap=2,
      comment="special operand ; lzc_r <- LZC(a), CB <- exponent of b")


u.lbl("dv_dd")                                     # direct path: both normal / pseudo-denormal
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_IMM, imm=1, shen=True, we=True, wsrc=True, d=W_A0,
  sf=(0, SFOP_SGNX), fde=True, fcond=BC_ANYDEN,
  comment="A0 = sig a >> 1 ; SF0 = sign xor ; DE (both ports here)")
u(alu=ALU_A, a=W_A0, d=IO_IUR_LO, we=True, fl=False, comment="IU R_lo <- sig a >> 1")
u(din=DIN_STB_SIG, d=IO_IUD_LO, we=True, comment="IU D_lo <- sig b")
u(alu=ALU_A, a=W_ZERO, d=IO_IUR_HI, we=True, fl=False, comment="IU R_hi <- 0")
u(alu=ALU_A, a=W_ZERO, d=IO_IUD_HI, we=True, fl=False, fx=FX_IUGO_DIV, imm=68,
  comment="IU D_hi <- 0 ; start 68-step div")
u(alu=ALU_SUB, ca=True, bsel=BSEL_CB, d=W_T4, we=True, fl=False,
  comment="T4 = ea - eb (overlaps IU cycle 1)")

u.lbl("dv_wait")
u(wait=WAIT_IU, comment="wait for IU")
u(alu=ALU_B, din=DIN_IUQ_LO, d=W_F0, we=True, fl=True, branch="dv_hi", cond=BC_S,
  comment="F0 = Q[67:0] ; branch if Q[67] set")
u(alu=ALU_ADD, a=W_F0, b=W_F0, d=W_F0, we=True, fl=False, comment="Q[67] clear: F0 = Q << 1")
u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=16382, d=W_T4, we=True, sf=(4, SFOP_S),
  call2="rp", next="dv_end", comment="T4 = ea - eb + 16382 ; round")
u.lbl("dv_hi")
u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=16383, d=W_T4, we=True, sf=(4, SFOP_S),
  call2="rp", comment="T4 = ea - eb + 16383 ; round")
u.lbl("dv_end")
end("result")

# ---- FDIV specials (NaN / inf / zero share mu_nana, mu_nanb, mu_inf, mu_infq, mu_zero)
u.lbl("dv_infa")                                   # a inf, b neither unsup nor NaN
u(branch="mu_infq", cond=BC_CLS, cls=(1, CLS_INF, CLT_EQ), comment="inf / inf -> IE + QNaN")
u(goto="mu_inf")                                   # inf / finite (incl. 0, den): inf, DE if b den
u.lbl("dv_zera")                                   # a zero, b finite
u(branch="mu_infq", cond=BC_CLS, cls=(1, CLS_ZERO, CLT_EQ), comment="0 / 0 -> IE + QNaN")
u(goto="mu_zero")                                  # 0 / finite_nonzero: signed zero, DE if b den
u.lbl("dv_zerb")                                   # b zero, a finite non-zero (possibly denormal)
u(d=W_F0, din=DIN_ONE, we=True, fl=False, sf=(0, SFOP_SGNX), fze=True,
  comment="x / 0: F0 = 1.0 ; SF0 = sign xor ; ZE only (no DE)")
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFF, d=W_T4, we=True, fl=False)
end("x / 0: infinity, sign xor", wd=WD_ASSEMBLED, a=W_F0, b=W_T4)

# ---- FDIV denormal handlers (entry state from dv_tab: SHREG = LZC(a),
#      lzc_r = LZC(b), CB = eb in denormal scale)
u.lbl("dv_pnb")                                    # b true denormal, a normal / pseudo-denormal
u(din_a=DIN_STB_SIG, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_B0,
  comment="B0 = normalised sig b (keeps lzc_r = LZC(b))")
u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_B1, we=True, fl=False, comment="B1 = eb - LZC(b)")
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_IMM, imm=1, shen=True, we=True, wsrc=True, d=W_A0,
  sf=(0, SFOP_SGNX), comment="A0 = sig a >> 1 ; SF0 = sign xor")
u(din=DIN_STA_ESD, d=W_A1, we=True, goto="dv_pn_go", comment="A1 = ea")

u.lbl("dv_pna")                                    # a true denormal, b normal / pseudo-denormal
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_A0,
  cap=2, din=DIN_STA_ESD, comment="A0 = normalised sig a ; CB <- ea_esd")
u(cb=True, din=DIN_SHREG, alu=ALU_SUB, d=W_A1, we=True, fl=False, comment="A1 = ea - LZC(a)")
u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=1, shen=True, we=True, wsrc=True, d=W_A0,
  sf=(0, SFOP_SGNX), comment="A0 >>= 1 ; SF0 = sign xor")
u(din=DIN_STB_SIG, d=W_B0, we=True, comment="B0 = sig b")
u(din=DIN_STB_ESD, d=W_B1, we=True, goto="dv_pn_go", comment="B1 = eb")

u.lbl("dv_pnab")                                   # both true denormals
u(din_a=DIN_STB_SIG, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_B0,
  comment="B0 = normalised sig b (keeps lzc_r = LZC(b))")
u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_B1, we=True, fl=False, comment="B1 = eb - LZC(b)")
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_A0,
  cap=2, din=DIN_STA_ESD, comment="A0 = normalised sig a ; CB <- ea_esd")
u(cb=True, din=DIN_SHREG, alu=ALU_SUB, d=W_A1, we=True, fl=False, comment="A1 = ea - LZC(a)")
u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=1, shen=True, we=True, wsrc=True, d=W_A0,
  sf=(0, SFOP_SGNX), comment="A0 >>= 1 ; SF0 = sign xor")

u.lbl("dv_pn_go")                                  # launch IU from WRF A0/B0, A1/B1; DE unconditional
u(alu=ALU_A, a=W_A0, d=IO_IUR_LO, we=True, fl=False)
u(alu=ALU_A, a=W_B0, d=IO_IUD_LO, we=True, fl=False)
u(alu=ALU_A, a=W_ZERO, d=IO_IUR_HI, we=True, fl=False)
u(alu=ALU_A, a=W_ZERO, d=IO_IUD_HI, we=True, fl=False, fx=FX_IUGO_DIV, imm=68)
u(alu=ALU_SUB, a=W_A1, b=W_B1, d=W_T4, we=True, fl=False, fde=True, goto="dv_wait",
  comment="T4 = ea - eb ; DE (denormal operand)")

u.align(16)
u.lbl("dv_tab")
for t in ("dv_dd", "mu_nana", "mu_nanb", "dv_infa", "mu_zero", "dv_zera", "dv_zerb",
          "dv_pna", "dv_pnb", "dv_pnab", "unsup", "unsup"):
    u(goto=t, din_a=DIN_STB_SIG, din=DIN_LZC, d=IO_SHREG, we=True)
for _ in range(4):
    u(goto="illegal")

# FDIV / FDIVR entries: reg = 6 -> ST(0) / arg, reg = 7 -> arg / ST(0) (MODE_SWAP);
# ESC D8 -> ST(0), DC -> ST(i), DE -> ST(i) + pop; memory forms D8 / DC -> ST(0)
for esc, dst in AS_REG_DEST.items():
    for reg in (6, 7):
        en = "e%d%d" % (esc, reg)
        mode = (MODE_SWAP if reg == 7 else 0) | (dst << 2)
        div_entry(en, None, mode)
        entry(op(esc, reg), en)
for esc, kind in ((0, "m32"), (4, "m64")):
    for reg in (6, 7):
        en = "e%d%dm" % (esc, reg)
        mode = (MODE_SWAP if reg == 7 else 0) | (DST_ST0 << 2)
        div_entry(en, kind, mode)
        entry(op(esc, reg, regform=False), en)


# ============================================================================
# D9 FA  FSQRT (step 6d): ST(0) <- sqrt(ST(0)), unary (never inspects ST(1)).
#   unsupported  IE + QNaN indefinite (no DE)
#   NaN          quiet sNaN + IE, pass QNaN (no DE)
#   -inf / -x    IE + QNaN indefinite (no DE, even for negative denormals)
#   +inf / +-0   pass through unchanged (no flags)
#   +den / +pden DE + normalised radicand
#   IU: 68-step non-restoring sqrt with radicand in IO_IUD_HI (clr_lo=1):
#       exp_an even -> sig << 72 (A0), exp_an odd -> sig << 71 (A0 >> 1);
#       T4 = (exp_an + 16383) >> 1 (shifter right-shift by 1 puts ~exp_an[0] in JAM);
#       Q[67:0] is directly the 68-bit frame (bit 67 always 1); call2 rp.
# ============================================================================
u.lbl("fsqrt")
u(branch="unsup", cond=BC_CLS, cls=(0, CLS_UNN, CLT_EQ), din_a=DIN_STA_SIG,
  comment="FSQRT: unnormal -> IE ; lzc_r <- LZC(a)")
u(branch="sq_nan", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_NAN), din_a=DIN_STA_SIG,
  comment="NaN -> quiet/pass")
u(branch="sq_inf", cond=BC_CLS, cls=(0, CLS_INF, CLT_EQ), din_a=DIN_STA_SIG,
  comment="exp 7FFF (inf or unsupported 7FFF)")
u(branch="sq_zero", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ), sf=(0, SFOP_SIGNA), din_a=DIN_STA_SIG,
  comment="+-0 -> +-0 ; SF0 = sign a")
u(branch="unsup", cond=BC_SF, imm=0, din_a=DIN_STA_SIG,
  comment="negative non-zero (incl. -den, -pden) -> IE only, no DE")
u(branch="sq_den", cond=BC_NAIB, din_a=DIN_STA_SIG, din=DIN_STA_ESD, cap=2,
  comment="true positive denormal -> normalise ; CB <- 1")
# positive normal or pseudo-denormal
u(din=DIN_STA_SIG, d=W_A0, we=True, fde=True, fcond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ),
  comment="A0 = sig a ; DE if pseudo-denormal")
u(din=DIN_STA_ESD, d=W_T4, we=True, goto="sq_go", comment="T4 = raw exp a")

u.lbl("sq_den")                                    # positive true denormal: lzc_r = LZC(a), CB = 1
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_A0,
  comment="A0 = sig a << LZC(a)")
u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_T4, we=True, fl=False, fde=True,
  comment="T4 = 1 - LZC(a) ; DE")

u.lbl("sq_go")                                     # A0 = normalised sig, T4 = exp_an, SF0 = 0
u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=16383, d=W_T0, we=True, fl=False,
  comment="T0 = exp_an + 16383")
u(a=W_ZERO, b=W_T0, shamt=SH_IMM, imm=-67, shen=True, we=True, wsrc=True, d=W_T4,
  comment="T4 = (exp_an + 16383) >> 1 ; JAM = ~exp_an[0] (1 when exp_an even)")
u(branch="sq_even", cond=BC_JAM, alu=ALU_A, a=W_ZERO, d=IO_IUR_HI, we=True, fl=False,
  comment="IU R_hi <- 0 ; branch if exp_an even")
u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=1, shen=True, we=True, wsrc=True, d=W_A0,
  comment="exp_an odd: A0 >>= 1 (sig << 71)")
u.lbl("sq_even")
u(alu=ALU_A, a=W_A0, d=IO_IUD_HI, we=True, fl=False, fx=FX_IUGO_SQRT, imm=68 | (1 << 12),
  comment="IU D_hi <- A0 ; clr_lo=1 ; start 68-step sqrt")
u(wait=WAIT_IU, comment="wait for IU")
u(din=DIN_IUQ_LO, d=W_F0, we=True, sf=(4, SFOP_CLR), call2="rp",
  comment="F0 = root frame (bit 67 always 1) ; SF4 = 0 ; round")
end("result")

u.lbl("sq_nan")
u(branch="sq_nanq", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_EQ), comment="sNaN")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="QNaN pass through")
u.lbl("sq_nanq")
u(fx=FX_END, wd=WD_STA_QUIET, fie=True, res=True, done=True, comment="sNaN quieted + IE")

u.lbl("sq_inf")
u(branch="unsup", cond=BC_NAIB, sf=(0, SFOP_SIGNA), comment="7FFF without integer bit -> IE ; SF0 = sign a")
u(branch="unsup", cond=BC_SF, imm=0, comment="-inf -> IE + QNaN")
u.lbl("sq_zero")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="+inf or +-0 pass through")


# ============================================================================
# D9 F8  FPREM  (truncate quotient toward zero)
# D9 F5  FPREM1 (IEEE round quotient to nearest even)
# (Step 7 - literal Bochs fprem.cc + fpu_trans.cc semantics; 80387 PRM Table 4-4)
#
# Operands are ST(0) and ST(1) (stkb_default = 1, NEVER ST(fop[2:0])).
#   unsupported  DIDX_UNSA / UNSB -> unsup (IE + QNaN indefinite, no DE, no CC)
#   NaN          propagate NaN (IE if either SNaN, no DE, no CC)
#   inf % x      IE + QNaN indefinite (no DE, no CC)
#   x % 0        IE + QNaN indefinite (no DE, no CC)
#   x % inf      ST(0) (pden normalised to exp=1; DE if a den/pden), CC = 0
#   +-0 % y      +-0 (DE if y den/pden), CC = 0
#   expDiff >= 64  n = (expDiff & 31) | 32 (32..63); (n+1)-step IU (dynamic LOOP);
#                  zExp = aExp - n; C2 = 1, C3=C1=C0 = 0; exact 64-bit pack (PC=80)
#   0 <= expDiff <= 63  (expDiff+1)-step IU; FPREM1 compares rem vs bSig/2
#                  (exact at [66:3]), flips sign + ++q if > or (== & q[0]);
#                  CC = {C3=Q1, C2=0, C1=Q0, C0=Q2}; exact pack (PC=80)
#   expDiff == -1  FPREM: q=0, pack a; FPREM1: if A0 > B0 then F0 = B0 - (A0>>1),
#                  flip sign, C1=1, zExp=bExp, pack; else q=0, pack a
#   expDiff <= -2  q=0, CC=0, pass a (pden normalised to exp=1; true den unmasked
#                  does NOT raise UE per fprem.cc line 135)
# ============================================================================
u.stkb_default = 1

u.lbl("fprem")
u(sf=(6, SFOP_CLR), goto="pr_ent", comment="FPREM: SF6 = 0 (truncate)")
u.lbl("fprem1")
u(sf=(6, SFOP_1), comment="FPREM1: SF6 = 1 (IEEE nearest-even)")

u.lbl("pr_ent")
u(branch="pr_dd", cond=BC_NOSPEC, din_a=DIN_STA_ESD, din=DIN_STB_ESD, cap=3,
  comment="CA <- ea, CB <- eb (pden -> 1) ; fast path if both normal / pden")
u(branch="pr_tab", jdisp=True, din_a=DIN_STA_SIG, din=DIN_STB_ESD, cap=2,
  comment="special operand ; lzc_r <- LZC(a), CB <- eb_esd")

# ---- direct path (both normal or pseudo-denormal)
u.lbl("pr_dd")
u(din=DIN_STA_SIG, d=W_A0, we=True, sf=(0, SFOP_SIGNA), fde=True, fcond=BC_ANYDEN,
  comment="A0 = sig a ; SF0 = sign a ; DE if pden")
u(din=DIN_STB_SIG, d=W_B0, we=True, comment="B0 = sig b")
u(alu=ALU_A, ca=True, d=W_A1, we=True, fl=False, comment="A1 = ea")
u(alu=ALU_A, cb=True, d=W_B1, we=True, fl=False, goto="pr_core", comment="B1 = eb")

# ---- denormal handlers (entry from pr_tab: SHREG = LZC(a), lzc_r = LZC(b), CB = eb_esd)
u.lbl("pr_pnb")                                    # b true denormal, a normal / pden
u(din_a=DIN_STB_SIG, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_B0,
  comment="B0 = normalised sig b (keeps lzc_r = LZC(b))")
u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_B1, we=True, fl=False, comment="B1 = 1 - LZC(b)")
u(din=DIN_STA_SIG, d=W_A0, we=True, sf=(0, SFOP_SIGNA))
u(din=DIN_STA_ESD, d=W_A1, we=True, fde=True, goto="pr_core", comment="A1 = ea ; DE")

u.lbl("pr_pna")                                    # a true denormal, b normal / pden
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_A0,
  cap=2, din=DIN_STA_ESD, comment="A0 = normalised sig a ; CB <- 1")
u(cb=True, din=DIN_SHREG, alu=ALU_SUB, d=W_A1, we=True, fl=False, comment="A1 = 1 - LZC(a)")
u(din=DIN_STB_SIG, d=W_B0, we=True, sf=(0, SFOP_SIGNA))
u(din=DIN_STB_ESD, d=W_B1, we=True, fde=True, goto="pr_core", comment="B1 = eb ; DE")

u.lbl("pr_pnab")                                   # both true denormals
u(din_a=DIN_STB_SIG, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_B0,
  comment="B0 = normalised sig b (keeps lzc_r = LZC(b))")
u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_B1, we=True, fl=False, comment="B1 = 1 - LZC(b)")
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_A0,
  cap=2, din=DIN_STA_ESD, comment="A0 = normalised sig a ; CB <- 1")
u(cb=True, din=DIN_SHREG, alu=ALU_SUB, d=W_A1, we=True, fl=False, sf=(0, SFOP_SIGNA),
  fde=True, comment="A1 = 1 - LZC(a) ; DE")

# ---- core FPREM / FPREM1 reduction (A0/A1, B0/B1 normalised, SF0 = aSign, SF6 = FPREM1)
u.lbl("pr_core")
u(alu=ALU_SUB, a=W_A1, b=W_B1, d=W_T0, we=True, fl=True, branch="pr_neg", cond=BC_S,
  comment="T0 = expDiff = ea - eb ; branch if expDiff < 0")
u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=64, d=W_T1, we=True, fl=True, branch="pr_short", cond=BC_S,
  comment="T1 = expDiff - 64 ; branch if 0 <= expDiff <= 63")

# expDiff >= 64: incomplete reduction by n = (expDiff & 31) | 32 (32..63)
u(alu=ALU_AND, a=W_T0, bsel=BSEL_IMM, imm=0x1F, d=W_T1, we=True, fl=False, comment="T1 = expDiff & 31")
u(alu=ALU_OR, a=W_T1, bsel=BSEL_IMM, imm=0x20, d=W_T1, we=True, fl=False, comment="T1 = n (32..63)")
u(alu=ALU_ADD, a=W_T1, bsel=BSEL_IMM, imm=1, d=IO_LOOP, we=True, fl=False, comment="LOOP = n + 1 (33..64)")
u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=1, shen=True, we=True, wsrc=True, d=W_F0, comment="F0 = aSig0 >> 1")
u(alu=ALU_A, a=W_F0, d=IO_IUR_LO, we=True, fl=False)
u(alu=ALU_A, a=W_B0, d=IO_IUD_LO, we=True, fl=False)
u(alu=ALU_A, a=W_ZERO, d=IO_IUR_HI, we=True, fl=False)
u(alu=ALU_A, a=W_ZERO, d=IO_IUD_HI, we=True, fl=False, fx=FX_IUGO_PREM, imm=0,
  comment="start dynamic (n+1)-step IU remainder")
u(alu=ALU_SUB, a=W_A1, b=W_T1, d=W_T4, we=True, fl=False, fx=FX_CC, imm=(CCSRC_IMM << 4) | 4,
  comment="T4 = zExp = ea - n ; CC <- C2=1 (incomplete)")
u(wait=WAIT_IU)
u(din=DIN_IUR_LO, d=W_F0, we=True, goto="pr_pack", comment="F0 = partial remainder ; pack")

# 0 <= expDiff <= 63: complete reduction in (expDiff + 1) IU steps
u.lbl("pr_short")
u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=1, d=IO_LOOP, we=True, fl=False, comment="LOOP = expDiff + 1 (1..64)")
u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=1, shen=True, we=True, wsrc=True, d=W_F0, comment="F0 = aSig0 >> 1")
u(alu=ALU_A, a=W_F0, d=IO_IUR_LO, we=True, fl=False)
u(alu=ALU_A, a=W_B0, d=IO_IUD_LO, we=True, fl=False)
u(alu=ALU_A, a=W_ZERO, d=IO_IUR_HI, we=True, fl=False)
u(alu=ALU_A, a=W_ZERO, d=IO_IUD_HI, we=True, fl=False, fx=FX_IUGO_PREM, imm=0,
  comment="start dynamic (expDiff+1)-step IU remainder")
u(alu=ALU_A, a=W_B1, d=W_T4, we=True, fl=False, comment="T4 = zExp = eb (overlaps IU)")
u(wait=WAIT_IU)
u(din=DIN_IUR_LO, d=W_F0, we=True, branch="pr_rem1", cond=BC_SF, imm=6,
  comment="F0 = exact remainder ; branch if FPREM1")
u(fx=FX_CC, imm=(CCSRC_IU << 4) | 0, goto="pr_pack", comment="FPREM: CC <- Q[2:0] ; pack")

# FPREM1 adjustment: compare rem (F0 at [67:4]) with bSig/2 (T1 at [66:3])
u.lbl("pr_rem1")
u(a=W_B0, b=W_ZERO, shamt=SH_IMM, imm=1, shen=True, we=True, wsrc=True, d=W_T1,
  comment="T1 = bSig >> 1 (exact b/2 at [66:3])")
u(alu=ALU_SUB, a=W_F0, b=W_T1, d=W_T2, we=True, fl=True, branch="pr_r1_no", cond=BC_NC,
  comment="T2 = rem - b/2 ; borrow -> rem < b/2")
u(branch="pr_r1_tie", cond=BC_Z, comment="T2 == 0 -> exact tie rem == b/2")
# rem > b/2: F0 = bSig - rem, flip SF0, CC <- (q + 1)[2:0]
u(alu=ALU_SUB, a=W_B0, b=W_F0, d=W_F0, we=True, fl=False, sf=(1, SFOP_1), comment="F0 = bSig - rem")
u(sf=(0, SFOP_XOR), imm=(0 << 3) | 1, comment="SF0 = ~SF0")
u(fx=FX_CC, imm=(CCSRC_IU << 4) | 1, goto="pr_pack", comment="CC <- (q + 1)[2:0] ; pack")

# rem == b/2: flip sign and ++q only if q is odd (iu_q[0] == 1); rem magnitude unchanged
u.lbl("pr_r1_tie")
u(alu=ALU_B, din=DIN_IUQ_LO, d=W_T2, we=True, fl=False, comment="T2 = iu_q[67:0]")
u(alu=ALU_AND, a=W_T2, bsel=BSEL_IMM, imm=1, d=W_T2, we=True, fl=True, comment="test q[0]")
u(branch="pr_r1_no", cond=BC_Z, sf=(1, SFOP_1), comment="q even -> keep q and sign")
u(sf=(0, SFOP_XOR), imm=(0 << 3) | 1, comment="q odd -> flip SF0")
u(fx=FX_CC, imm=(CCSRC_IU << 4) | 1, goto="pr_pack", comment="CC <- (q + 1)[2:0] ; pack")

u.lbl("pr_r1_no")
u(fx=FX_CC, imm=(CCSRC_IU << 4) | 0, goto="pr_pack", comment="CC <- q[2:0] ; pack")

# expDiff < 0: expDiff <= -2 returns a directly (no UE); expDiff == -1 goes through pack / FPREM1 adjust
u.lbl("pr_neg")
u(alu=ALU_ADD, a=W_T0, bsel=BSEL_IMM, imm=1, d=W_T1, we=True, fl=True, branch="pr_lt_m1", cond=BC_S,
  comment="T1 = expDiff + 1 ; negative -> expDiff <= -2")
u(branch="pr_eq_m1_no", cond=BC_NSF, imm=6, comment="FPREM with expDiff == -1 -> q=0, pack a")
# FPREM1 with expDiff == -1 (q=0 even): adjust iff A0 > B0 strictly (|a| > |b|/2)
u(alu=ALU_SUB, a=W_B0, b=W_A0, d=W_T1, we=True, fl=True, branch="pr_r1_m1_adj", cond=BC_NC,
  comment="B0 - A0 ; borrow -> A0 > B0 (|a| > |b|/2)")
u.lbl("pr_eq_m1_no")
u(fx=FX_CC, imm=(CCSRC_IMM << 4) | 0, alu=ALU_A, a=W_A0, d=W_F0, we=True, fl=False,
  comment="expDiff == -1, q=0: CC <- 0 ; F0 = aSig0")
u(alu=ALU_A, a=W_A1, d=W_T4, we=True, fl=False, goto="pr_pack",
  comment="T4 = aExp ; pack (incl. unmasked UE if denormal)")

u.lbl("pr_r1_m1_adj")
u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=1, shen=True, we=True, wsrc=True, d=W_T1, sf=(1, SFOP_1),
  comment="T1 = aSig0 >> 1 at [66:3] ; SF1 = 1")
u(alu=ALU_SUB, a=W_B0, b=W_T1, d=W_F0, we=True, fl=False, sf=(0, SFOP_XOR), imm=(0 << 3) | 1,
  comment="F0 = bSig - (aSig0 >> 1) ; SF0 = ~SF0")
u(alu=ALU_A, a=W_B1, d=W_T4, we=True, fl=False, fx=FX_CC, imm=(CCSRC_IMM << 4) | 2,
  comment="T4 = bExp ; CC <- C1=1 (q=1) ; fall into pr_pack")

# ---- exact 64-bit normalise & pack (PC = 80 forced, never rounds, no PE; UE only if tiny & unmasked)
u.lbl("pr_pack")
u(alu=ALU_A, a=W_F0, d=W_F0, we=True, fl=True, comment="check F0 == 0 ; lzc_r <- LZC(F0)")
u(a=W_F0, branch="pr_zero", cond=BC_Z, comment="exact zero remainder (keeps lzc_r)")
u(a=W_F0, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_F0,
  comment="F0 <<= LZC(F0) (keeps lzc_r)")
u(alu=ALU_SUB, a=W_T4, din=DIN_LZC, d=W_T4, we=True, fl=False, comment="T4 = zExp - LZC")
u(b=W_T4, branch="pr_tiny", cond=BC_TINYB, comment="T4 <= 0: tiny exact remainder")
end("FPREM/FPREM1 normal result (PC=80)", wd=WD_ASSEMBLED, a=W_F0, b=W_T4)

u.lbl("pr_zero")
end("FPREM/FPREM1 exact zero (sign of a)", wd=WD_ZERO)

u.lbl("pr_tiny")
u(branch="pr_tiny_u", cond=BC_UM, comment="underflow unmasked (CW.UM == 0)")
u(alu=ALU_RSUB, a=W_T4, bsel=BSEL_IMM, imm=1, d=IO_SHREG, we=True, fl=False,
  comment="masked: SHREG = 1 - zExp")
u(a=W_ZERO, b=W_F0, shamt=SH_SHREG, shen=True, we=True, wsrc=True, d=W_F0,
  comment="F0 >>= (1 - zExp) (exact, no PE/UE)")
u(alu=ALU_A, a=W_ZERO, d=W_T4, we=True, fl=False, comment="T4 = 0")
end("FPREM/FPREM1 masked denormal result", wd=WD_ASSEMBLED, a=W_F0, b=W_T4)

u.lbl("pr_tiny_u")
u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=0x6000, d=W_T4, we=True, fl=False, fue=True,
  comment="unmasked underflow: zExp += 0x6000 ; UE")
end("FPREM/FPREM1 unmasked underflow result", wd=WD_ASSEMBLED, a=W_F0, b=W_T4)

# expDiff <= -2: return a unchanged (pden normalised to exp=1; true den raises NO UE)
u.lbl("pr_lt_m1")
u(fx=FX_CC, imm=(CCSRC_IMM << 4) | 0, branch="pr_lt_m1_ib", cond=BC_AIB,
  comment="expDiff <= -2: CC <- 0 ; branch if a has integer bit")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="true denormal a: pass unchanged")
u.lbl("pr_lt_m1_ib")
end("normal or pden (exp=1)", wd=WD_ASSEMBLED, a=W_A0, b=W_A1)

# ---- FPREM / FPREM1 specials (stkb = 1 throughout!)
u.lbl("pr_nana")
u(branch="pr_nanaq", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_EQ), comment="a signals")
u(branch="pr_nanbq", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_EQ), comment="b signals")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="quiet NaN a")
u.lbl("pr_nanaq")
u(fx=FX_END, wd=WD_STA_QUIET, fie=True, res=True, done=True, comment="sNaN a quieted + IE")
u.lbl("pr_nanb")
u(branch="pr_nanbq", cond=BC_CLS, cls=(1, CLS_SNAN, CLT_EQ), comment="b signals")
u(fx=FX_END, wd=WD_STB, res=True, done=True, comment="quiet NaN b")
u.lbl("pr_nanbq")
u(fx=FX_END, wd=WD_STB_QUIET, fie=True, res=True, done=True, comment="sNaN b quieted + IE")

u.lbl("pr_infb")                                   # x % inf: a unchanged (pden -> exp=1), DE if a den, CC=0
u(fx=FX_CC, imm=(CCSRC_IMM << 4) | 0, branch="pr_infb_den", cond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ),
  comment="x % inf: CC <- 0 ; branch if a denormal / pden")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="normal/zero % inf -> a")
u.lbl("pr_infb_den")
u(branch="pr_infb_pden", cond=BC_AIB, comment="pden % inf -> exp=1 + DE")
u(fx=FX_END, wd=WD_STA, fde=True, res=True, done=True, comment="true den % inf -> a + DE")
u.lbl("pr_infb_pden")
u(din=DIN_STA_SIG, d=W_F0, we=True, sf=(0, SFOP_SIGNA), fde=True, comment="pden -> {sign, 1, sig} + DE")
u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False)
end("pden normalised to exp 1", wd=WD_ASSEMBLED, a=W_F0, b=W_T4)

u.lbl("pr_zera")                                   # +-0 % y
u(branch="unsup", cond=BC_CLS, cls=(1, CLS_ZERO, CLT_EQ), comment="0 % 0 -> IE + QNaN")
u(fx=FX_CC, imm=(CCSRC_IMM << 4) | 0, fde=True, fcond=BC_CLS, cls=(1, CLS_DEN, CLT_EQ),
  comment="0 % y: CC <- 0 ; DE if y denormal")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="+-0 % y -> +-0")

u.align(16)
u.lbl("pr_tab")
for t in ("pr_dd", "pr_nana", "pr_nanb", "unsup", "pr_infb", "pr_zera", "unsup",
          "pr_pna", "pr_pnb", "pr_pnab", "unsup", "unsup"):
    u(goto=t, din_a=DIN_STB_SIG, din=DIN_LZC, d=IO_SHREG, we=True)
for _ in range(4):
    u(goto="illegal")


# ============================================================================
# Shared bit-4 (PC = 80 forced) rounder helper for FRNDINT and FSCALE masked
# underflow.  Entry: F0 has LSB at bit 4 and {G, R, S1, S0} != 0 in F0[3:0],
# SF0 = result sign.  Returns via ret2 with rounded value in F0 (F0[3:0] = 0).
# ============================================================================
u.lbl("rnd_b4")
u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0xF, d=W_T0, we=True, fl=False, comment="T0 = {G,R,S1,S0} (nonzero)")
u(alu=ALU_SUB, a=W_F0, b=W_T0, d=W_F0, we=True, fl=False, branch="rb4_rn", cond=BC_RN,
  comment="F0 &= ~0xF ; branch if RN")
u(branch="rb4_rd", cond=BC_RD)
u(branch="rb4_ru", cond=BC_RU)
u(ret2=True, comment="RZ: truncate")
u.lbl("rb4_rd")
u(ret2=True, cond=BC_NSF, imm=0, comment="RD positive: no inc")
u(goto="rb4_inc")
u.lbl("rb4_ru")
u(ret2=True, cond=BC_SF, imm=0, comment="RU negative: no inc")
u(goto="rb4_inc")
u.lbl("rb4_rn")
u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=8, d=W_T1, we=True, fl=True, branch="rb4_no", cond=BC_S,
  comment="T0 - 8 ; < 8 -> no inc")
u(branch="rb4_inc", cond=BC_NZ, comment="> 8 -> inc")
u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0x10, d=W_T1, we=True, fl=True, comment="tie: test bit 4 (LSB)")
u(ret2=True, cond=BC_Z, comment="even LSB -> no inc")
u.lbl("rb4_inc")
u(alu=ALU_ADD, a=W_F0, bsel=BSEL_IMM, imm=0x10, d=W_F0, we=True, fl=False, ret2=True,
  comment="F0 += 0x10 (round up at bit 4)")
u.lbl("rb4_no")
u(ret2=True)


# ============================================================================
# D9 FC  FRNDINT (Step 8 - literal Bochs extF80_roundToInt.cc, exact=true, PC=80)
# Unary on ST(0), never reads ST(1).
#   unsupported   IE + QNaN indefinite (no DE, no PE)
#   NaN           quiet sNaN + IE, pass QNaN (shared sq_nan)
#   +-inf / +-0   pass through unchanged (no flags)
#   exp >= 0x403E already exact integer -> pass unchanged (no flags)
#   exp <= 0x3FFE DE if denormal/pden, PE always -> +-1.0 or +-0.0 per CW.RC
#   0x3FFF..0x403D shift right by (0x403E - exp), check F0[3:0]==0 (exact),
#                 else call2 rnd_b4, shift left, handle carry -> exp+1, PE
# ============================================================================
u.lbl("frndint")
u(branch="unsup", cond=BC_CLS, cls=(0, CLS_UNN, CLT_EQ), comment="FRNDINT: unnormal -> IE")
u(branch="sq_nan", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_NAN), comment="NaN -> quiet/pass")
u(branch="ri_inf", cond=BC_CLS, cls=(0, CLS_INF, CLT_EQ), comment="exp 7FFF (inf or unsupported)")
u(branch="sq_zero", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ), comment="+-0 -> pass unchanged")
u(din=DIN_STA_ESD, d=W_T4, we=True, sf=(0, SFOP_SIGNA), comment="T4 = exp (den/pden -> 1) ; SF0 = sign a")
u(din=DIN_STA_SIG, d=W_A0, we=True, comment="A0 = sig a")
u(alu=ALU_RSUB, a=W_T4, bsel=BSEL_IMM, imm=0x403E, d=W_T0, we=True, fl=True, branch="sq_zero", cond=BC_S,
  comment="T0 = 0x403E - exp ; < 0 -> exp > 0x403E (already integer)")
u(branch="sq_zero", cond=BC_Z, comment="exp == 0x403E (already integer)")
u(alu=ALU_SUB, a=W_T0, bsel=BSEL_IMM, imm=64, d=W_T1, we=True, fl=True, branch="ri_mid", cond=BC_S,
  comment="T1 = frac_bits - 64 ; < 0 -> 0x3FFF <= exp <= 0x403D")

# 0 < |a| < 1.0 (exp <= 0x3FFE): DE if denormal/pden, PE always
u(fde=True, fcond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ), comment="DE if denormal / pden (keeps registered flags of T1)")
u(branch="ri_sm_rn", cond=BC_RN)
u(branch="ri_sm_rd", cond=BC_RD)
u(branch="ri_sm_ru", cond=BC_RU)
u(goto="ri_zero", comment="RZ -> +-0.0 + PE")
u.lbl("ri_sm_rd")
u(branch="ri_one", cond=BC_SF, imm=0, comment="RD negative -> -1.0")
u(goto="ri_zero")
u.lbl("ri_sm_ru")
u(branch="ri_one", cond=BC_NSF, imm=0, comment="RU positive -> +1.0")
u(goto="ri_zero")
u.lbl("ri_sm_rn")
u(branch="ri_zero", cond=BC_NZ, comment="T1 != 0 -> exp < 0x3FFE (< 0.5) -> +-0.0")
u(alu=ALU_SUB, a=W_A0, din=DIN_ONE, d=W_T2, we=True, fl=True, comment="exp == 0x3FFE: check sig[62:0] != 0")
u(branch="ri_one", cond=BC_NZ, comment="> 0.5 -> +-1.0")
u.lbl("ri_zero")
end("FRNDINT +-0.0 + PE", wd=WD_ZERO, fpe=True)
u.lbl("ri_one")
u(din=DIN_ONE, d=W_F0, we=True)
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False)
end("FRNDINT +-1.0 + PE", wd=WD_ASSEMBLED, a=W_F0, b=W_T4, fpe=True)

# 0x3FFF <= exp <= 0x403D (frac_bits = T0 in 1..63)
u.lbl("ri_mid")
u(alu=ALU_A, a=W_T0, d=IO_SHREG, we=True, fl=False, comment="SHREG = frac_bits (1..63)")
u(a=W_ZERO, b=W_A0, shamt=SH_SHREG, shen=True, shfs=True, we=True, wsrc=True, d=W_F0,
  comment="F0 = sig >> frac_bits (LSB at bit 4, {G,R,S} in [3:0])")
u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0xF, d=W_T1, we=True, fl=True, comment="test fractional bits")
u(branch="sq_zero", cond=BC_Z, comment="already exact integer -> pass unchanged")
u(call2="rnd_b4", comment="round at bit 4 per CW.RC (PC=80)")
u(a=W_F0, b=W_ZERO, shamt=SH_SHREG, ims=True, shen=True, we=True, wsrc=True, d=W_F0,
  comment="shift rounded integer back left by frac_bits")
u(alu=ALU_A, a=W_F0, d=W_F0, we=True, fl=True, comment="check carry out (F0 == 0)")
u(branch="ri_cry", cond=BC_Z, comment="carry -> exp + 1, sig = 1.0")
end("FRNDINT rounded + PE", wd=WD_ASSEMBLED, a=W_F0, b=W_T4, fpe=True)
u.lbl("ri_cry")
u(din=DIN_ONE, d=W_F0, we=True)
u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False)
end("FRNDINT carry + PE", wd=WD_ASSEMBLED, a=W_F0, b=W_T4, fpe=True)

u.lbl("ri_inf")
u(branch="unsup", cond=BC_NAIB, comment="7FFF without integer bit -> unsupported IE")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="+-inf pass through")


# ============================================================================
# D9 FD  FSCALE (Step 8 - literal Bochs extF80_scale.cc, PC = 80 forced)
# Binary on ST(0) = a, ST(1) = b (stkb_default = 1).  Result -> ST(0).
#   unsupported    unsup (IE + QNaN indefinite)
#   NaN            pr_nana / pr_nanb (shared, stkb=1)
#   inf, -inf      IE + QNaN indefinite
#   inf, other     a (DE if b den/pden)
#   +-0, +inf      IE + QNaN indefinite
#   +-0, -inf      a (keeps +-0 sign)
#   finite, -inf   +-0 (DE if a den/pden)
#   finite, +inf   +-inf (DE if a den/pden)
#   +-0, finite    a (DE if b den/pden)
#   finite, |b|<1  normal -> a; den/pden -> DE + pr_pack (pden->exp=1, unmasked UE)
#   finite, |b|>=65536  scale by +-0x7FFF / -0x3FFF through sc_ovf / sc_uf
#   finite, 1<=|b|<65536  expZ = expA +/- (sigB >> (0x403E - expB)), PC=80 pack
# ============================================================================
u.lbl("fscale")
u(branch="sc_dd", cond=BC_NOSPEC, din_a=DIN_STA_ESD, din=DIN_STB_ESD, cap=3,
  comment="FSCALE: CA <- ea, CB <- eb ; fast path if both normal / pden")
u(branch="sc_tab", jdisp=True, din_a=DIN_STA_SIG, din=DIN_STB_ESD, cap=2,
  comment="special operand ; lzc_r <- LZC(a), CB <- eb_esd")

u.lbl("sc_dd")
u(din=DIN_STA_SIG, d=W_A0, we=True, sf=(0, SFOP_SIGNA), fde=True, fcond=BC_ANYDEN,
  comment="A0 = sig a ; SF0 = sign a ; DE if pden")
u(din=DIN_STB_SIG, d=W_B0, we=True, sf=(1, SFOP_SIGNB), comment="B0 = sig b ; SF1 = sign b")
u(alu=ALU_A, ca=True, d=W_A1, we=True, fl=False)
u(alu=ALU_A, cb=True, d=W_B1, we=True, fl=False, goto="sc_core")

u.lbl("sc_pnb")                                    # b true denormal, a normal / pden
u(din_a=DIN_STB_SIG, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_B0)
u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_B1, we=True, fl=False, sf=(1, SFOP_SIGNB))
u(din=DIN_STA_SIG, d=W_A0, we=True, sf=(0, SFOP_SIGNA))
u(din=DIN_STA_ESD, d=W_A1, we=True, fde=True, goto="sc_core")

u.lbl("sc_pna")                                    # a true denormal, b normal / pden
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_A0,
  cap=2, din=DIN_STA_ESD)
u(cb=True, din=DIN_SHREG, alu=ALU_SUB, d=W_A1, we=True, fl=False, sf=(0, SFOP_SIGNA))
u(din=DIN_STB_SIG, d=W_B0, we=True, sf=(1, SFOP_SIGNB))
u(din=DIN_STB_ESD, d=W_B1, we=True, fde=True, goto="sc_core")

u.lbl("sc_pnab")                                   # both true denormals
u(din_a=DIN_STB_SIG, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_B0)
u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_B1, we=True, fl=False, sf=(1, SFOP_SIGNB))
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_A0,
  cap=2, din=DIN_STA_ESD)
u(cb=True, din=DIN_SHREG, alu=ALU_SUB, d=W_A1, we=True, fl=False, sf=(0, SFOP_SIGNA), fde=True)

u.lbl("sc_core")                                   # A0/A1, B0/B1 normalised, SF0=signA, SF1=signB, DE done
u(alu=ALU_SUB, a=W_B1, bsel=BSEL_IMM, imm=0x3FFF, d=W_T0, we=True, fl=True, branch="sc_lt1", cond=BC_S,
  comment="expB < 0x3FFF (|b| < 1.0) -> scale 0")
u(alu=ALU_SUB, a=W_B1, bsel=BSEL_IMM, imm=0x400F, d=W_T0, we=True, fl=True, branch="sc_huge", cond=BC_NS,
  comment="expB >= 0x400F (|b| >= 65536) -> huge scale")
# 0x3FFF <= expB <= 0x400E: scale = sigB >> (0x403E - expB) = B0 >> (0x4042 - expB)
u(alu=ALU_RSUB, a=W_B1, bsel=BSEL_IMM, imm=0x4042, d=IO_SHREG, we=True, fl=False,
  comment="SHREG = 0x4042 - expB (52..67)")
u(a=W_ZERO, b=W_B0, shamt=SH_SHREG, shen=True, we=True, wsrc=True, d=W_T0,
  comment="T0 = |trunc(b)| (1..65535)")
u(alu=ALU_A, a=W_A0, d=W_F0, we=True, fl=False, branch="sc_sub", cond=BC_SF, imm=1,
  comment="F0 = sigA ; branch if b negative")
u(alu=ALU_ADD, a=W_A1, b=W_T0, d=W_T4, we=True, fl=False, goto="sc_chk", comment="T4 = expA + scale")
u.lbl("sc_sub")
u(alu=ALU_SUB, a=W_A1, b=W_T0, d=W_T4, we=True, fl=False, comment="T4 = expA - scale")

u.lbl("sc_chk")
u(b=W_T4, branch="sc_uf", cond=BC_TINYB, comment="T4 <= 0: underflow")
u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x7FFF, d=W_T1, we=True, fl=True, branch="sc_ovf", cond=BC_NS,
  comment="T4 >= 0x7FFF: overflow")
end("FSCALE normal (PC=80)", wd=WD_ASSEMBLED, a=W_F0, b=W_T4)

u.lbl("sc_lt1")                                    # |b| < 1.0: pack a at PC=80 (pden->exp=1, unmasked UE if den)
u(alu=ALU_A, a=W_A0, d=W_F0, we=True, fl=False)
u(alu=ALU_A, a=W_A1, d=W_T4, we=True, fl=False, goto="pr_pack")

u.lbl("sc_huge")                                   # |b| >= 65536: Bochs exp = signB ? -0x3FFF : 0x7FFF
u(alu=ALU_A, a=W_A0, d=W_F0, we=True, fl=False, branch="sc_huge_neg", cond=BC_SF, imm=1)
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFF, d=W_T4, we=True, fl=False, goto="sc_ovf")
u.lbl("sc_huge_neg")
u(alu=ALU_SUB, a=W_ZERO, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False, goto="sc_uf",
  comment="T4 = -0x3FFF")

# ---- FSCALE overflow (PC = 80, sigExtra == 0)
u.lbl("sc_ovf")
u(branch="sc_ovf_u", cond=BC_OM, comment="unmasked overflow (CW.OM == 0)")
u.lbl("sc_ovf_sat")
u(branch="sc_ovf_inf", cond=BC_RN)
u(branch="sc_ovf_neg", cond=BC_SF, imm=0)
u(branch="sc_ovf_inf", cond=BC_RU)
u(goto="sc_ovf_max")
u.lbl("sc_ovf_neg")
u(branch="sc_ovf_inf", cond=BC_RD)
u.lbl("sc_ovf_max")
u(din=DIN_ONES64, d=W_F0, we=True)
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFE, d=W_T4, we=True, fl=False)
end("FSCALE masked overflow max finite", wd=WD_ASSEMBLED, a=W_F0, b=W_T4, foe=True, fpe=True)
u.lbl("sc_ovf_inf")
u(din=DIN_ONE, d=W_F0, we=True)
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFF, d=W_T4, we=True, fl=False)
end("FSCALE masked overflow inf", wd=WD_ASSEMBLED, a=W_F0, b=W_T4, foe=True, fpe=True)

u.lbl("sc_ovf_u")                                  # unmasked: OE, T4 -= 0x6000; still > 0x7FFE -> saturate
u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x6000, d=W_T4, we=True, fl=False, foe=True)
u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=0x7FFF, d=W_T1, we=True, fl=True, branch="sc_ovf_sat", cond=BC_NS,
  comment="double overflow -> saturate + PE")
end("FSCALE unmasked overflow (no PE)", wd=WD_ASSEMBLED, a=W_F0, b=W_T4)

# ---- FSCALE underflow (PC = 80, sigExtra == 0)
u.lbl("sc_uf")
u(branch="sc_uf_u", cond=BC_UM, comment="unmasked underflow (CW.UM == 0)")
u(alu=ALU_RSUB, a=W_T4, bsel=BSEL_IMM, imm=1, d=IO_SHREG, we=True, fl=False, comment="SHREG = 1 - T4")
u(a=W_ZERO, b=W_F0, shamt=SH_SHREG, shen=True, shfs=True, we=True, wsrc=True, d=W_F0,
  comment="F0 >>= (1 - T4) with sticky fold")
u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0xF, d=W_T0, we=True, fl=True, comment="check exact vs inexact")
u(branch="sc_uf_ex", cond=BC_Z, comment="exact denormal (no UE/PE)")
u(call2="rnd_b4", comment="inexact tiny -> round at bit 4 (PC=80)")
u(alu=ALU_A, a=W_F0, d=W_F0, we=True, fl=True, branch="sc_uf_p1", cond=BC_S,
  comment="bit 67 set -> promoted to exp 1")
u(alu=ALU_A, a=W_ZERO, d=W_T4, we=True, fl=False)
end("FSCALE masked tiny + UE + PE", wd=WD_ASSEMBLED, a=W_F0, b=W_T4, fue=True, fpe=True)
u.lbl("sc_uf_p1")
u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False)
end("FSCALE masked tiny promoted to exp 1 + UE + PE", wd=WD_ASSEMBLED, a=W_F0, b=W_T4, fue=True, fpe=True)
u.lbl("sc_uf_ex")
u(alu=ALU_A, a=W_ZERO, d=W_T4, we=True, fl=False)
end("FSCALE exact masked denormal", wd=WD_ASSEMBLED, a=W_F0, b=W_T4)
u.lbl("sc_uf_u")                                   # unmasked underflow: UE, T4 += 0x6000; double underflow -> +-0 + PE (80387 PRM 3.2.5)
u(alu=ALU_ADD, a=W_T4, bsel=BSEL_IMM, imm=0x6000, d=W_T4, we=True, fl=False, fue=True)
u(b=W_T4, branch="sc_uf_dbl", cond=BC_TINYB, comment="still <= 0 after +0x6000 -> +-0 + PE")
end("FSCALE unmasked underflow (no PE)", wd=WD_ASSEMBLED, a=W_F0, b=W_T4)
u.lbl("sc_uf_dbl")
end("FSCALE double underflow -> +-0 + PE", wd=WD_ZERO, fpe=True)

# ---- FSCALE specials (stkb = 1)
u.lbl("sc_infa")                                   # +-inf, b not unsup/NaN
u(branch="sc_infa_b", cond=BC_CLS, cls=(1, CLS_INF, CLT_EQ), sf=(1, SFOP_SIGNB))
u(fde=True, fcond=BC_CLS, cls=(1, CLS_DEN, CLT_EQ), comment="inf, finite: DE if b den/pden")
u(fx=FX_END, wd=WD_STA, res=True, done=True)
u.lbl("sc_infa_b")
u(branch="unsup", cond=BC_SF, imm=1, comment="inf, -inf -> IE + QNaN")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="inf, +inf -> a")

u.lbl("sc_infb")                                   # a finite, b +-inf
u(branch="sc_infb_z", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ), sf=(1, SFOP_SIGNB))
u(sf=(0, SFOP_SIGNA), fde=True, fcond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ), comment="DE if a den/pden")
u(branch="sc_infb_neg", cond=BC_SF, imm=1, comment="b = -inf -> +-0")
u(fx=FX_END, wd=WD_STA, imm=1 << 5, res=True, done=True, comment="b = +inf -> +-inf (sign a)")
u.lbl("sc_infb_neg")
end("finite, -inf -> +-0", wd=WD_ZERO)
u.lbl("sc_infb_z")
u(branch="unsup", cond=BC_NSF, imm=1, comment="0, +inf -> IE + QNaN")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="0, -inf -> +-0")

u.lbl("sc_zera")                                   # +-0, b finite
u(fde=True, fcond=BC_CLS, cls=(1, CLS_DEN, CLT_EQ), comment="DE if b den/pden")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="+-0 unchanged")

u.lbl("sc_zerb")                                   # a finite non-zero, b +-0
u(branch="sc_zerb_den", cond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ), sf=(0, SFOP_SIGNA),
  comment="a denormal / pden with b=0 -> DE + pack (exp=1 for pden, unmasked UE for den)")
u(fx=FX_END, wd=WD_STA, res=True, done=True, comment="normal, 0 -> a unchanged")
u.lbl("sc_zerb_den")
u(branch="sc_zerb_pden", cond=BC_AIB, comment="pden -> {sign, 1, sig} + DE")
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_SHREG, ims=True, we=True, wsrc=True, d=W_F0,
  cap=2, din=DIN_STA_ESD, comment="F0 = normalised sig a ; CB <- 1")
u(cb=True, din=DIN_SHREG, alu=ALU_SUB, d=W_T4, we=True, fl=False, fde=True, goto="pr_pack",
  comment="T4 = 1 - LZC(a) ; DE ; pack at PC=80")
u.lbl("sc_zerb_pden")
u(din=DIN_STA_SIG, d=W_F0, we=True, fde=True)
u(alu=ALU_B, bsel=BSEL_IMM, imm=1, d=W_T4, we=True, fl=False)
end("pden, 0 -> exp=1 + DE", wd=WD_ASSEMBLED, a=W_F0, b=W_T4)

u.align(16)
u.lbl("sc_tab")
for t in ("sc_dd", "pr_nana", "pr_nanb", "sc_infa", "sc_infb", "sc_zera", "sc_zerb",
          "sc_pna", "sc_pnb", "sc_pnab", "unsup", "unsup"):
    u(goto=t, din_a=DIN_STB_SIG, din=DIN_LZC, d=IO_SHREG, we=True)
for _ in range(4):
    u(goto="illegal")


# ============================================================================
# D9 F4  FXTRACT (Step 8 - literal Bochs extF80_extract.cc + fpu_trans.cc)
# Unary on ST(0): overwrites ST(0) with exponent, then pushes significand
# (so new ST(0) = significand, new ST(1) = exponent, TOP - 1, result = new ST(0)).
#   unsupported   IE, new ST(1) = QNaN indef, new ST(0) = QNaN indef
#   NaN           sNaN -> IE + quieted NaN in both; QNaN -> QNaN in both
#   +-inf         new ST(1) = +inf, new ST(0) = +-inf (keeps sign)
#   +-0           ZE, new ST(1) = -inf, new ST(0) = +-0 (keeps sign)
#   den / pden    DE, normalise (expA = 1 - LZC; 1 for pden),
#                 new ST(1) = i32_to_extF80(expA - 16383), new ST(0) = {sign, 3FFF, sigA}
#   normal        new ST(1) = i32_to_extF80(exp - 16383), new ST(0) = {sign, 3FFF, sig}
# ============================================================================
u.lbl("fxtract")
u(branch="fx_uns", cond=BC_CLS, cls=(0, CLS_UNN, CLT_EQ), din_a=DIN_STA_SIG,
  comment="FXTRACT: unnormal -> IE ; lzc_r <- LZC(a)")
u(branch="fx_nan", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_NAN), din_a=DIN_STA_SIG)
u(branch="fx_inf", cond=BC_CLS, cls=(0, CLS_INF, CLT_EQ), din_a=DIN_STA_SIG)
u(branch="fx_zero", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ), din_a=DIN_STA_SIG)
u(branch="fx_den", cond=BC_NAIB, din_a=DIN_STA_SIG, din=DIN_STA_ESD, cap=2, sf=(2, SFOP_SIGNA),
  comment="true denormal -> normalise ; CB <- 1 ; SF2 = sign a")
# normal or pseudo-denormal
u(din=DIN_STA_SIG, d=W_A0, we=True, fde=True, fcond=BC_CLS, cls=(0, CLS_DEN, CLT_EQ),
  comment="A0 = sig a ; DE if pden")
u(din=DIN_STA_ESD, d=W_A1, we=True, goto="fx_go", comment="A1 = exp (pden -> 1)")

u.lbl("fx_den")                                    # true denormal: lzc_r = LZC(a), CB = 1, SF2 = sign a
u(din_a=DIN_STA_SIG, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_A0,
  comment="A0 = sig a << LZC(a)")
u(cb=True, din=DIN_LZC, alu=ALU_SUB, d=W_A1, we=True, fl=False, fde=True,
  comment="A1 = 1 - LZC(a) ; DE")

u.lbl("fx_go")                                     # A0 = normalised sig, A1 = expA, SF2 = sign a
u(alu=ALU_SUB, a=W_A1, bsel=BSEL_IMM, imm=16383, d=W_T0, we=True, fl=True, branch="fx_eneg", cond=BC_S,
  comment="T0 = expA - 16383 ; branch if negative")
u(branch="fx_e0", cond=BC_Z, sf=(0, SFOP_CLR), comment="exp == 16383 -> +0.0 ; SF0 = 0 (+)")
u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=False, goto="fx_ecvt", comment="lzc_r <- LZC(T0)")
u.lbl("fx_eneg")
u(alu=ALU_SUB, a=W_ZERO, b=W_T0, d=W_T0, we=True, fl=False, sf=(0, SFOP_1), comment="T0 = |expA - 16383| ; SF0 = 1 (-)")
u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=False, comment="lzc_r <- LZC(T0)")
u.lbl("fx_ecvt")
u(a=W_T0, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_F0,
  comment="F0 = T0 << LZC (keeps lzc_r)")
u(alu=ALU_B, a=W_T0, bsel=BSEL_IMM, imm=16450, d=W_T1, we=True, fl=False,
  comment="T1 = 16383 + 67 (a=W_T0 preserves lzc_r)")
u(alu=ALU_SUB, a=W_T1, din=DIN_LZC, d=W_T4, we=True, fl=False, comment="T4 = 16450 - LZC (exact ext80 exp)")
u(fx=FX_STKWR, imm=0, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, res=True, comment="ST(0) <- exponent")
u.lbl("fx_push_sig")
u(sf=(0, SFOP_OR), imm=(2 << 3) | 2, comment="SF0 <- SF2 (original sign a)")
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x3FFF, d=W_T4, we=True, fl=False)
u(fx=FX_PUSHA, wd=WD_ASSEMBLED, a=W_A0, b=W_T4, done=True, comment="push {sign a, 3FFF, sigA}")

u.lbl("fx_e0")
u(fx=FX_STKWR, imm=0, wd=WD_PZERO, res=True, goto="fx_push_sig", comment="ST(0) <- +0.0 (exponent 0)")

u.lbl("fx_uns")
u(fx=FX_STKWR, imm=0, wd=WD_QNAN, fie=True, res=True, comment="FXTRACT unsupported: ST(0) <- QNaN indef + IE")
u(fx=FX_PUSHA, wd=WD_QNAN, done=True, comment="push QNaN indef")

u.lbl("fx_nan")
u(branch="fx_nanq", cond=BC_CLS, cls=(0, CLS_SNAN, CLT_EQ))
u(fx=FX_PUSHA, wd=WD_STA, res=True, done=True, comment="QNaN: ST(0) stays, push QNaN")
u.lbl("fx_nanq")
u(fx=FX_STKWR, imm=0, wd=WD_STA_QUIET, fie=True, res=True, comment="sNaN quieted to ST(0) + IE")
u(fx=FX_PUSHA, wd=WD_STA, done=True, comment="push quieted NaN")

u.lbl("fx_inf")
u(branch="fx_uns", cond=BC_NAIB, sf=(0, SFOP_SIGNA), comment="7FFF without integer bit -> IE ; SF0 = sign a")
u(din=DIN_ONE, d=W_F0, we=True)
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFF, d=W_T4, we=True, fl=False)
u(fx=FX_STKWR, wd=WD_STA, imm=3 << 5, res=True, comment="ST(0) <- +inf (mode 3, sign=0)")
u(fx=FX_PUSHA, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, done=True, comment="push +-inf (original sign; Bochs keeps the operand's sign)")

u.lbl("fx_zero")
u(din=DIN_ONE, d=W_F0, we=True, sf=(2, SFOP_SIGNA), comment="SF2 = sign a ; F0 = 1.0")
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x7FFF, d=W_T4, we=True, fl=False, sf=(0, SFOP_1), comment="SF0 = 1 (-)")
u(fx=FX_STKWR, imm=0, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, fze=True, res=True, comment="ST(0) <- -inf + ZE")
u(sf=(0, SFOP_OR), imm=(2 << 3) | 2, comment="SF0 <- SF2 (sign of +-0)")
u(fx=FX_PUSHA, wd=WD_ZERO, done=True, comment="push +-0")

u.stkb_default = 7


# ============================================================================
# Step 9 (2026-12-12): FST(P) m32 / m64, FIST(P) m16 / m32 / m64, FILD m16 /
# m32 / m64 and the integer memory forms of the arithmetic (DA / DE).
#
# Reference (D39): Berkeley TestFloat 3e for every conversion it has
# (extF80_to_f32 / f64 / i32 / i64, i32_to_extF80, i64_to_extF80), the
# compiled Bochs model for what TestFloat does not model (extF80_to_i16, the
# unmasked responses, the integer indefinite); the routines below are literal
# ports of the softfloat functions of Bochs 3.1:
#   extF80_to_f32 / extF80_to_f64 : unsupported -> IE + the real indefinite;
#       exponent 7FFF -> NaN (quieted, IE when signalling) or infinity;
#       roundPackToF32 / F64 at the destination width - CW.PC plays no part
#       (80387 PRM 4.3.2), so the core's round logic is re-positioned with the
#       FX_MODE precision override (IMM[6:5], 24 / 53 bits)
#   extF80_to_i32 / _i64 / _i16   : unsupported, NaN, infinity or a value that
#       does not fit after rounding -> IE + the integer indefinite (8000h /
#       80000000h / 8000000000000000h); PE when the fraction was lost; an
#       unmasked IE stores nothing and does not pop (FX_STEND)
#   i32_to_extF80 / i64_to_extF80 : sign, magnitude, exponent 16450 - LZC,
#       exact, no exception
# Unmasked responses (80387 PRM 3.2.5; Bochs ferr.cc, is_store = 1): an
# unmasked overflow or underflow of a store stores nothing, does not pop, and
# reports no precision exception; the result port carries the masked response.
# ============================================================================
MODE_PC24, MODE_PC53 = 1 << 5, 2 << 5      # FX_MODE IMM[6:5]: core rounding precision


# ----------------------------------------------------------------------------
# FST / FSTP m32real (D9 /2, /3), m64real (DD /2, /3) - softfloat
# extF80_to_f32 / extF80_to_f64.  One routine per format; FSTP sets the
# destination mode "pop" so FX_STEND pops unless an exception is unmasked.
#   frame: significand in 67:4, round bits below the forced precision (24/53);
#   T4 = biased destination exponent eb = exp - 16256 (f32) / 15360 (f64),
#   1 .. INF-1 normal, <= 0 tiny / denormal, >= INF overflow.
#   SF0 sign, SF1 inexact, SF2 tiny, SF3 / SF4 / SF5 the tininess boundary
#   flags (FFLAGS: PE <- SF1, UE <- SF2 & ~boundary & (SF1 | UM unmasked)).
# ----------------------------------------------------------------------------
def rst(fmt):
    f32 = (fmt == 32)
    EB, INF = (16256, 0xFF) if f32 else (15360, 0x7FF)
    wd = WD_F32 if f32 else WD_F64
    t = "rs%d" % fmt
    u.lbl("fst%d" % fmt)
    u(fx=FX_MODE, imm=MODE_PC24 if f32 else MODE_PC53, goto=t, comment="FST m%dreal: no pop" % fmt)
    u.lbl("fstp%d" % fmt)
    u(fx=FX_MODE, imm=(MODE_PC24 if f32 else MODE_PC53) | (DST_POP << 2), comment="FSTP m%dreal" % fmt)
    u.lbl(t)
    u(branch=t + "_unsup", cond=BC_AUNSUP, sf=(0, SFOP_SIGNA), comment="unsupported encoding -> invalid ; SF0 = sign")
    u(branch=t + "_7fff", cond=BC_A7FFF, sf=(1, SFOP_CLR), comment="NaN / infinity ; SF1 = 0")
    u(din=DIN_STA_SIG, d=W_F0, we=True, cap=1, din_a=DIN_STA_ESD, sf=(2, SFOP_CLR),
      branch=t + "_zero", cond=BC_CLS, cls=(0, CLS_ZERO, CLT_EQ),
      comment="F0 = sig ; CA = exp (den/pden -> 1) ; SF2 = 0")
    u(alu=ALU_SUB, ca=True, bsel=BSEL_IMM, imm=EB, d=W_T4, we=True, fl=True, sf=(4, SFOP_S),
      comment="T4 = eb = exp - %d ; SF4 = (eb < 0)" % EB)
    u(b=W_T4, branch=t + "_tiny", cond=BC_TINYB, comment="eb <= 0: denormal / underflow range")
    # ---- normal range (eb >= 1)
    u(branch=t + "_rng", cond=BC_NRUP, a=W_F0, sf=(1, SFOP_ANY), comment="SF1 = inexact ; no increment")
    u(alu=ALU_ADD, a=W_F0, bsel=BSEL_LSB, d=W_F0, we=True, comment="F0 += LSB (carry wraps F0[66:44/15] to 0)")
    u(alu=ALU_ADD, a=W_T4, b=W_ZERO, cin=CIN_C, d=W_T4, we=True, fl=False, comment="eb += carry")
    u.lbl(t + "_rng")
    u(alu=ALU_SUB, a=W_T4, bsel=BSEL_IMM, imm=INF, d=W_T0, we=True, fl=True,
      branch=t + "_ovf", cond=BC_NS, comment="eb >= %#x: overflow" % INF)
    u.lbl(t + "_res")
    u(fx=FX_STEND, wd=wd, a=W_F0, b=W_T4, res=True, done=True, fpe=True, fcond=BC_SF, imm=1,
      comment="store f%d result ; PE iff SF1" % fmt)
    # ---- overflow (OE; masked: OE + PE, unmasked: OE only per Bochs ferr.cc is_store=1)
    u.lbl(t + "_ovf")
    u(foe=True, branch=t + "_ovu", cond=BC_OM, comment="OE ; branch if OM unmasked")
    u(fpe=True, goto=t + "_ovv", comment="masked overflow: PE")
    u.lbl(t + "_ovu")
    u(sf=(1, SFOP_CLR), comment="unmasked overflow: no PE reported (ferr.cc is_store=1)")
    u.lbl(t + "_ovv")                                 # masked response by RC and sign (Table 3-11)
    u(branch=t + "_inf", cond=BC_RN)
    u(branch=t + "_ovfn", cond=BC_SF, imm=0, comment="negative")
    u(branch=t + "_inf", cond=BC_RU)
    u(goto=t + "_max")
    u.lbl(t + "_ovfn")
    u(branch=t + "_inf", cond=BC_RD)
    u.lbl(t + "_max")
    u(alu=ALU_B, bsel=BSEL_PCMASK, d=W_F0, we=True, fl=False, comment="largest finite significand")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=INF - 1, d=W_T4, we=True, fl=False, goto=t + "_res")
    u.lbl(t + "_inf")
    u(d=W_F0, din=DIN_ONE, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=INF, d=W_T4, we=True, fl=False, goto=t + "_res")
    # ---- denormal / underflow range (eb <= 0)
    # Tininess-after-rounding boundary: eb == 0 (SF4=0) && all delivered bits 1 (SF5=1)
    # && unrounded frame rounds up (SF3=1) -> promotes to smallest normal (exp=1, PE only, no UE).
    # Note: for an ext80 true denormal (exp==0, int_bit==0), CA=1 so eb = 1 - EB <= -15359,
    # SHREG saturates to 2047 (shpw=255), so F0 >>= SHREG with shfs produces 1 (sticky) -> exact!
    u.lbl(t + "_tiny")
    u(alu=ALU_NOR, a=W_F0, din=DIN_PCLOW, d=W_T0, we=True, sf=(3, SFOP_RUP),
      comment="SF3 = unrounded frame rounds up ; Z: all delivered bits one")
    u(alu=ALU_RSUB, a=W_T4, bsel=BSEL_IMM, imm=1, d=IO_SHREG, we=True, fl=False, sf=(5, SFOP_Z),
      comment="SHREG = 1 - eb ; SF5 = all ones")
    u(a=W_ZERO, b=W_F0, shamt=SH_SHREG, shen=True, shfs=True, we=True, wsrc=True, d=W_F0,
      sf=(2, SFOP_1), comment="F0 >>= 1 - eb (unrounded) ; SF2 = tiny")
    u(a=W_F0, sf=(1, SFOP_ANY), comment="SF1 = inexact after denormalisation")
    u(branch=t + "_tfin", cond=BC_NRUP, a=W_F0, comment="no increment")
    u(alu=ALU_ADD, a=W_F0, bsel=BSEL_LSB, d=W_F0, we=True, fl=False, comment="round at denormal LSB")
    u.lbl(t + "_tfin")                                # exponent field 0, or 1 when promoted to normal
    u(alu=ALU_A, a=W_F0, d=W_F0, we=True, fl=True, sf=(6, SFOP_S), branch=t + "_tchk", cond=BC_UM,
      comment="SF6 = integer bit ; branch if UM unmasked")
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=6, d=W_T4, we=True, fl=False,
      fflags=True, comment="masked tiny: T4 = int_bit ; PE, UE (suppressed by ue_sup if promoted)")
    u(fx=FX_STEND, wd=wd, a=W_F0, b=W_T4, res=True, done=True, comment="masked denormal/zero result")
    # Unmasked UM=0: check boundary (promoted to normal -> PE only, NO UE); if truly tiny -> UE only (no PE per ferr.cc)
    u.lbl(t + "_tchk")
    u(alu=ALU_ADD, a=W_ZERO, b=W_ZERO, cin=CIN_SF, imm=6, d=W_T4, we=True, fl=False,
      comment="T4 = int_bit")
    u(branch=t + "_tue", cond=BC_SF, imm=4, comment="eb < 0 -> definitely tiny")
    u(branch=t + "_tue", cond=BC_NSF, imm=5, comment="not all ones -> tiny")
    u(branch=t + "_tprom", cond=BC_SF, imm=3, comment="eb == 0, all ones, rounds up -> promoted to normal (no UE)")
    u.lbl(t + "_tue")
    u(fx=FX_STEND, wd=wd, a=W_F0, b=W_T4, res=True, done=True, fue=True,
      comment="unmasked underflow: UE only (no PE per ferr.cc), no pop, masked result on port")
    u.lbl(t + "_tprom")
    u(fx=FX_STEND, wd=wd, a=W_F0, b=W_T4, res=True, done=True, fpe=True,
      comment="promoted to smallest normal: PE only, pop")
    # ---- zero, NaN / infinity, unsupported
    u.lbl(t + "_zero")
    u(alu=ALU_ZERO, d=W_F0, we=True, fl=False)
    u(alu=ALU_B, bsel=BSEL_IMM, imm=0, d=W_T4, we=True, fl=False, goto=t + "_res")
    u.lbl(t + "_7fff")
    u(din=DIN_STA_SIG, d=W_F0, we=True, branch=t + "_7inf", cond=BC_CLS, cls=(0, CLS_INF, CLT_EQ),
      comment="F0 = sig ; branch if infinity (keep fraction 0)")
    u(din=DIN_ONE, d=W_T1, we=True, fl=False)
    u(a=W_T1, b=W_ZERO, shamt=SH_IMM, imm=1, we=True, wsrc=True, d=W_T1, comment="T1 = quiet bit (1 << 66)")
    u(alu=ALU_OR, a=W_F0, b=W_T1, d=W_F0, we=True, fl=False, comment="quiet NaN payload")
    u.lbl(t + "_7inf")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=INF, d=W_T4, we=True, fl=False)
    u(fx=FX_STEND, wd=wd, a=W_F0, b=W_T4, res=True, done=True,
      fie=True, fcond=BC_CLS, cls=(0, CLS_SNAN, CLT_EQ), comment="NaN / infinity ; IE if sNaN")
    u.lbl(t + "_unsup")
    u(din=DIN_ONE, d=W_T1, we=True, fl=False, sf=(0, SFOP_1), comment="real indefinite: sign = 1 (-)")
    u(a=W_T1, b=W_ZERO, shamt=SH_IMM, imm=1, we=True, wsrc=True, d=W_F0, comment="F0 = 1 << 66 (qNaN bit)")
    u(alu=ALU_B, bsel=BSEL_IMM, imm=INF, d=W_T4, we=True, fl=False)
    u(fx=FX_STEND, wd=wd, a=W_F0, b=W_T4, res=True, done=True, fie=True,
      comment="unsupported: IE + real indefinite (0xFFC00000 / 0xFFF8000000000000)")


rst(32)
rst(64)
entry(op(1, 2, regform=False), "fst32")             # D9 /2
entry(op(1, 3, regform=False), "fstp32")            # D9 /3
entry(op(5, 2, regform=False), "fst64")             # DD /2
entry(op(5, 3, regform=False), "fstp64")            # DD /3


# ----------------------------------------------------------------------------
# FIST / FISTP m16 (DF /2, /3), m32 (DB /2, /3), FISTP m64 (DF /7) - softfloat
# extF80_to_i32 / _i64 and inline extF80_to_i16.  Integer sits in F0[67:4]
# (binary point below bit 4), rounded per CW.RC (rnd_b4), then checked against
# K = 2^(fmt-1) in T1[67:4]:
#   positive: |z| < K ; negative: |z| <= K ; else IE + integer indefinite (K).
# Negative values are two's-complement negated and zero-extended to fmt bits
# (16/32) so WD_ASSEMBLED (with SF0 = 0, b = W_ZERO) outputs {0, val} directly
# with 0 extra wdata LUTs!  -0 stores as 0.
# ----------------------------------------------------------------------------
def rint(fmt):
    KSH = {16: 48, 32: 32, 64: 0}[fmt]              # K = 2^(fmt-1) at bit (fmt-1+4) = (1 << 67) >> KSH
    t = "ri%d" % fmt
    u.lbl("fist%d" % fmt)
    u(fx=FX_MODE, imm=0, goto=t, comment="FIST m%dint: no pop" % fmt)
    u.lbl("fistp%d" % fmt)
    u(fx=FX_MODE, imm=DST_POP << 2, comment="FISTP m%dint" % fmt)
    u.lbl(t)
    u(din=DIN_ONE, d=W_T2, we=True, fl=False, sf=(0, SFOP_SIGNA), comment="T1 = 1 << 67 ; SF0 = sign a")
    if KSH:
        u(a=W_T2, b=W_ZERO, shamt=SH_IMM, imm=KSH, we=True, wsrc=True, d=W_T2,
          comment="T1 = K = 2^%d at bit %d" % (fmt - 1, fmt + 3))
    u(branch=t + "_inv", cond=BC_AUNSUP, sf=(1, SFOP_CLR), comment="unsupported -> invalid ; SF1 = 0")
    u(branch=t + "_inv", cond=BC_A7FFF, comment="NaN / infinity -> invalid")
    u(din=DIN_STA_SIG, d=W_F0, we=True, cap=1, din_a=DIN_STA_ESD,
      comment="F0 = sig ; CA = exp (den/pden -> 1)")
    u(alu=ALU_RSUB, ca=True, bsel=BSEL_IMM, imm=0x403E, d=IO_SHREG, we=True, fl=True,
      branch=t + "_inv", cond=BC_S, comment="SHREG = 0x403E - exp ; < 0 -> exp > 0x403E -> invalid")
    u(a=W_ZERO, b=W_F0, shamt=SH_SHREG, shen=True, shfs=True, we=True, wsrc=True, d=W_F0,
      comment="F0 = sig >> (0x403E - exp) (integer in 67:4, GRS in 3:0)")
    u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0xF, d=W_T0, we=True, fl=True, comment="test GRS bits [3:0]")
    u(branch=t + "_ex", cond=BC_Z, comment="already exact integer (SF1 stays 0)")
    u(sf=(1, SFOP_1), call2="rnd_b4", comment="inexact (SF1 = 1) ; round to integer at bit 4 per CW.RC")
    u.lbl(t + "_ex")
    # Range check: compare rounded |z| in F0[67:4] against K in T1[67:4] (note: rnd_b4 cleared F0[3:0])
    # Wait: for fmt == 64, if exp == 0x403D and sig == 0xFFFF...FFFF rounded up, F0 wrapped to 0?
    # Check: exp=0x403D -> SHREG=1 -> F0 = 0x7FFF_FFFF_FFFF_FFFF_8 -> +0x10 = 0x8000_0000_0000_0000_0 = K (no wrap!).
    # Only exp == 0x403E has F0 >= 0x8000... (exact, never calls rnd_b4), where F0 == K for -2^63 and > K for invalid!
    u(alu=ALU_SUB, a=W_F0, b=W_T2, d=W_T0, we=True, fl=True, branch=t + "_neg", cond=BC_SF, imm=0,
      comment="T0 = |z| - K (C=0 borrow iff |z| < K) ; branch if negative")
    u(branch=t + "_pos", cond=BC_NC, comment="positive: |z| < K -> fits")
    u(goto=t + "_inv")
    u.lbl(t + "_neg")
    u(branch=t + "_negok", cond=BC_NC, comment="negative: |z| < K -> fits")
    u(branch=t + "_negok", cond=BC_Z, comment="negative: |z| == K (-2^(fmt-1)) -> fits")
    u(goto=t + "_inv")
    u.lbl(t + "_negok")
    u(alu=ALU_SUB, a=W_ZERO, b=W_F0, d=W_F0, we=True, fl=False, comment="two's complement: F0 = -F0 (at [67:4])")
    if fmt == 16:
        u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-48, we=True, wsrc=True, d=W_F0, comment="mask to 16 bits: shift left 48")
        u(a=W_ZERO, b=W_F0, shamt=SH_IMM, imm=-20, we=True, wsrc=True, d=W_F0, comment="... shift right 48 (zero upper bits)")
    elif fmt == 32:
        u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-32, we=True, wsrc=True, d=W_F0, comment="mask to 32 bits: shift left 32")
        u(a=W_ZERO, b=W_F0, shamt=SH_IMM, imm=-36, we=True, wsrc=True, d=W_F0, comment="... shift right 32 (zero upper bits)")
    u.lbl(t + "_pos")
    u(sf=(0, SFOP_CLR), comment="clear SF0 so WD_ASSEMBLED emits {16'b0, F0[67:4]}")
    u(fx=FX_STEND, wd=WD_ASSEMBLED, a=W_F0, b=W_ZERO, res=True, done=True, fpe=True, fcond=BC_SF, imm=1,
      comment="integer result ; PE iff SF1")
    u.lbl(t + "_inv")
    u(sf=(0, SFOP_CLR), comment="clear SF0 so WD_ASSEMBLED emits {16'b0, K}")
    u(fx=FX_STEND, wd=WD_ASSEMBLED, a=W_T2, b=W_ZERO, res=True, done=True, fie=True,
      comment="invalid: IE + integer indefinite (0x8000 / 0x80000000 / 0x8000000000000000)")


for _fmt in (16, 32, 64):
    rint(_fmt)
entry(op(7, 2, regform=False), "fist16")            # DF /2
entry(op(7, 3, regform=False), "fistp16")           # DF /3
entry(op(3, 2, regform=False), "fist32")            # DB /2
entry(op(3, 3, regform=False), "fistp32")           # DB /3
entry(op(7, 7, regform=False), "fistp64")           # DF /7


# ----------------------------------------------------------------------------
# icvt - sign-extended integer -> extended real (softfloat i32_to_extF80 /
# i64_to_extF80).  Called (level 0) by the word that loads T0 with the integer
# (DIN_MEM_SX16 / SX32 / SX64); returns to NEXT with F0 = significand frame,
# T4 = exponent field, SF0 = sign.  68-bit two's complement keeps -2^63 exact.
# ----------------------------------------------------------------------------
u.lbl("icvt")
u(alu=ALU_A, a=W_T0, d=W_T0, we=True, fl=True, sf=(0, SFOP_S), branch="icvt_go", cond=BC_NS,
  comment="SF0 = sign ; lzc_r <- LZC")
u(alu=ALU_RSUB, a=W_T0, b=W_ZERO, d=W_T0, we=True, fl=False, comment="negative: T0 = -T0")
u.lbl("icvt_go")
u(alu=ALU_B, bsel=BSEL_IMM, imm=16450, a=W_T0, d=W_T4, we=True, fl=False, comment="T4 = 16450 ; lzc_r <- LZC(|x|)")
u(a=W_T0, b=W_ZERO, shamt=SH_NEG_LZC, we=True, wsrc=True, d=W_F0, comment="F0 = |x| << LZC")
u(a=W_T0, branch="icvt_zero", cond=BC_LZ0, comment="zero")
u(alu=ALU_SUB, a=W_T4, din=DIN_LZC, d=W_T4, we=True, fl=False, ret=True, comment="T4 = 16450 - LZC ; return")
u.lbl("icvt_zero")
u(alu=ALU_A, a=W_ZERO, d=W_T4, we=True, fl=False, ret=True, comment="exponent 0 ; return")


# ----------------------------------------------------------------------------
# FILD m16 (DF /0), m32 (DB /0), m64 (DF /5): convert, push
# ----------------------------------------------------------------------------
u.lbl("fild16")
u(din=DIN_MEM_SX16, d=W_T0, we=True, call="icvt", next="ild_push", comment="FILD m16int")
u.lbl("fild32")
u(din=DIN_MEM_SX32, d=W_T0, we=True, call="icvt", next="ild_push", comment="FILD m32int")
u.lbl("fild64")
u(din=DIN_MEM_SX64, d=W_T0, we=True, call="icvt", next="ild_push", comment="FILD m64int")
u.lbl("ild_push")
u(fx=FX_PUSH, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, res=True, done=True, comment="push the integer")
entry(op(7, 0, regform=False), "fild16")            # DF /0
entry(op(3, 0, regform=False), "fild32")            # DB /0
entry(op(7, 5, regform=False), "fild64")            # DF /5


# ----------------------------------------------------------------------------
# Integer memory forms of the arithmetic & compares (DA /0../7 m32int,
# DE /0../7 m16int): convert integer operand into memc (icvt + FX_MEMC), then
# enter the existing arithmetic / compare routines with the argument on port 7.
# ----------------------------------------------------------------------------
def ientry(en, sxdin, tail, comment):
    u.lbl(en)
    u(din=sxdin, d=W_T0, we=True, call="icvt", next=tail, comment=comment)


for _esc, _sx, _w in ((2, DIN_MEM_SX32, 32), (6, DIN_MEM_SX16, 16)):
    for _reg in (0, 4, 5):                            # FIADD / FISUB / FISUBR
        _en = "i%d%d" % (_esc, _reg)
        _mode = (MODE_SUB if _reg else 0) | (MODE_SWAP if _reg == 5 else 0) | (DST_ST0 << 2)
        ientry(_en, _sx, _en + "m", "FI m%d: integer operand -> memc" % _w)
        u.lbl(_en + "m")
        u(fx=FX_MEMC, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, comment="operand -> memc")
        as_entry(_en + "e", None, _mode)
        entry(op(_esc, _reg, regform=False), _en)
    _en = "i%d1" % _esc                                # FIMUL
    ientry(_en, _sx, _en + "m", "FIMUL m%d" % _w)
    u.lbl(_en + "m")
    u(fx=FX_MEMC, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, comment="operand -> memc")
    mul_entry(_en + "e", None, DST_ST0)
    entry(op(_esc, 1, regform=False), _en)
    for _reg in (6, 7):                                # FIDIV / FIDIVR
        _en = "i%d%d" % (_esc, _reg)
        _mode = (MODE_SWAP if _reg == 7 else 0) | (DST_ST0 << 2)
        ientry(_en, _sx, _en + "m", "FI m%d: integer operand -> memc" % _w)
        u.lbl(_en + "m")
        u(fx=FX_MEMC, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, comment="operand -> memc")
        div_entry(_en + "e", None, _mode)
        entry(op(_esc, _reg, regform=False), _en)
    for _reg, _tail in ((2, "ificom_m"), (3, "ficomp_m")):
        _en = "i%d%d" % (_esc, _reg)
        ientry(_en, _sx, _tail, "FICOM m%d" % _w if _reg == 2 else "FICOMP m%d" % _w)
        entry(op(_esc, _reg, regform=False), _en)
u.lbl("ificom_m")
u(fx=FX_MEMC, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, goto="fcom_m", comment="operand -> memc ; compare")
u.lbl("ficomp_m")
u(fx=FX_MEMC, wd=WD_ASSEMBLED, a=W_F0, b=W_T4, goto="fcomp_m", comment="operand -> memc ; compare, pop")


# ============================================================================
# Step 10 (2026-12-12): FBLD m80dec (DF /4) and FBSTP m80dec (DF /6).
#
# Reference (D39): Intel 80387 PRM 4.3.8 / 4.3.9 / Table 3-7 and Bochs
# fpu_load_store.cc (FBLD_PACKED_BCD / FBSTP_PACKED_BCD):
#   FBLD  : 18 packed BCD nibbles evaluated in Horner form sum d_k * 10^k
#           (even for 0xA..0xF nibbles <= 1.67e18 < 2^61, bit-identical to
#           Bochs); sign mem[79] preserved including -0; exact, no exceptions.
#           Reuses icvt_go (leaves SF0 intact) and ild_push.
#   FBSTP : rounds ST(0) to integer per CW.RC (ignoring CW.PC) via rnd_b4;
#           unsupported / NaN / inf / |rounded| >= 10^18 -> IE only (no PE) +
#           packed BCD indefinite 0xFFFF_C000_0000_0000_0000 (WD_QNAN);
#           otherwise 60-bit double-dabble using ALU_DBLBCD (56 bits in A0's
#           17 BCD nibbles + 4 final bits updating A0 [d15..d0] & B0 [d17..d16]),
#           emitted via WD_ASSEMBLED ({SF0, B0[14:0], F0[67:4]}), preserving
#           -0 and raising PE when inexact; FX_STEND suppresses pop on unmasked IE.
# ============================================================================
u.lbl("fbld")
u(din=DIN_MEM_HI, d=W_T1, we=True, comment="FBLD: T1 = {52'b0, mem[79:64]}")
u(a=W_T1, b=W_ZERO, shamt=SH_IMM, imm=-52, wsrc=True, d=W_T3, we=True, comment="T3[67] = mem[79] (BCD sign)")
u(alu=ALU_A, a=W_T3, d=W_T3, we=True, fl=True, sf=(0, SFOP_S), comment="SF0 = mem[79]")
u(alu=ALU_AND, a=W_T1, bsel=BSEL_IMM, imm=0xF, d=W_T2, we=True, fl=False, comment="T2 = d16 = mem[67:64]")
u(a=W_T1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_T0, we=True, comment="T0 = mem[79:68]")
u(alu=ALU_AND, a=W_T0, bsel=BSEL_IMM, imm=0xF, d=W_T0, we=True, fl=False, comment="T0 = d17 = mem[71:68]")
u(alu=ALU_ADD, a=W_T0, b=W_T0, d=W_T3, we=True, fl=False, shamt=SH_IMM, imm=-3, shen=True,
  comment="T3 = 2*d17 ; y_r = 8*d17 (T0[67:65] == 0)")
u(alu=ALU_ADD, a=W_T3, bsel=BSEL_Y, d=W_T0, we=True, fl=False, comment="T0 = 10*d17")
u(alu=ALU_ADD, a=W_T0, b=W_T2, d=W_T0, we=True, fl=False, comment="T0 = 10*d17 + d16")
u(din=DIN_MEM_LO, d=W_T1, we=True, comment="T1 = {4'b0, mem[63:0]}")
u(a=W_T1, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T1, we=True, comment="T1 = {mem[63:0], 4'b0} (d15 at [67:64])")
u(alu=ALU_B, bsel=BSEL_IMM, imm=16, d=W_T3, we=True, fl=False, comment="T3 = 16 low BCD digits")
u.lbl("fbld_lp")
u(alu=ALU_ADD, a=W_T0, b=W_T0, d=W_T2, we=True, fl=False, shamt=SH_IMM, imm=-3, shen=True,
  comment="T2 = 2*acc ; y_r = 8*acc (acc < 2^61 => acc[67:65] == 0)")
u(alu=ALU_ADD, a=W_T2, bsel=BSEL_Y, d=W_T0, we=True, fl=False, comment="T0 = 10*acc")
u(a=W_ZERO, b=W_T1, shamt=SH_IMM, imm=-4, shen=True, comment="y_r = {64'd0, T1[67:64]} (next nibble)")
u(alu=ALU_ADD, a=W_T0, bsel=BSEL_Y, d=W_T0, we=True, fl=False, comment="T0 = 10*acc + digit")
u(alu=ALU_SUB, a=W_T3, bsel=BSEL_IMM, imm=1, d=W_T3, we=True, fl=True, comment="T3 -= 1")
u(a=W_T1, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_T1, we=True, branch="fbld_lp", cond=BC_NZ,
  comment="T1 <<= 4 ; loop if T3 != 0")
u(call="icvt_go", next="ild_push", comment="convert unsigned T0 with SF0 (preserves -0), then push")
entry(op(7, 4, regform=False), "fbld")              # DF /4


u.lbl("fbstp")
u(fx=FX_MODE, imm=DST_POP << 2, sf=(0, SFOP_SIGNA), comment="FBSTP m80dec: pop ; SF0 = sign a")
u(branch="fb_inv", cond=BC_AUNSUP, sf=(1, SFOP_CLR), comment="unsupported -> invalid ; SF1 = 0")
u(branch="fb_inv", cond=BC_A7FFF, comment="NaN / infinity -> invalid")
u(din=DIN_STA_SIG, d=W_F0, we=True, cap=1, din_a=DIN_STA_ESD, comment="F0 = sig ; CA = exp (den/pden -> 1)")
u(alu=ALU_RSUB, ca=True, bsel=BSEL_IMM, imm=0x403A, d=W_T0, we=True, fl=True,
  branch="fb_inv", cond=BC_S, comment="0x403A - exp < 0 => |x| >= 2^60 > 10^18-1 => invalid")
u(alu=ALU_RSUB, ca=True, bsel=BSEL_IMM, imm=0x403E, d=IO_SHREG, we=True, fl=False,
  comment="SHREG = 0x403E - exp (>= 4)")
u(a=W_ZERO, b=W_F0, shamt=SH_SHREG, shen=True, shfs=True, we=True, wsrc=True, d=W_F0,
  comment="F0 = sig >> (0x403E - exp) (int in [63:4], GRS in [3:0])")
u(alu=ALU_AND, a=W_F0, bsel=BSEL_IMM, imm=0xF, d=W_T0, we=True, fl=True, comment="test GRS [3:0]")
u(branch="fb_ex", cond=BC_Z, comment="already exact integer (SF1 stays 0)")
u(sf=(1, SFOP_1), call2="rnd_b4", comment="inexact (SF1 = 1) ; round to integer at bit 4 per CW.RC")
u.lbl("fb_ex")
# Compare rounded |z| in F0[67:4] against 10^18 << 4 = 68'h0DE0B6B3A76400000
u(alu=ALU_B, bsel=BSEL_IMM, imm=0x0DE0, d=W_T2, we=True, fl=False)
u(a=W_T2, b=W_ZERO, shamt=SH_IMM, imm=-16, wsrc=True, d=W_T2, we=True)
u(alu=ALU_OR, a=W_T2, bsel=BSEL_IMM, imm=0xB6B3, d=W_T2, we=True, fl=False)
u(a=W_T2, b=W_ZERO, shamt=SH_IMM, imm=-16, wsrc=True, d=W_T2, we=True)
u(alu=ALU_OR, a=W_T2, bsel=BSEL_IMM, imm=0xA764, d=W_T2, we=True, fl=False)
u(a=W_T2, b=W_ZERO, shamt=SH_IMM, imm=-20, wsrc=True, d=W_T2, we=True, comment="T2 = 10^18 << 4")
u(alu=ALU_SUB, a=W_F0, b=W_T2, d=W_T0, we=True, fl=True, branch="fb_fits", cond=BC_NC,
  comment="F0 < 10^18 << 4 -> fits in 18 BCD digits")
u.lbl("fb_inv")
u(fx=FX_STEND, wd=WD_QNAN, res=True, done=True, fie=True,
  comment="invalid: IE only + packed BCD indefinite (FFFFC000000000000000)")
u.lbl("fb_fits")
# 60-bit double-dabble: bits b59..b0 sit at F0[67:8].
# Top 3 bits (0..7) seed A0 directly, then 53 bits (1 + 13x4) update A0's 17 BCD nibbles
# (after 56 bits value <= 62,499,999,999,999,999 < 10^17, so A0[67:0] never overflows),
# then the final 4 bits (b3..b0) update both A0 (d15..d0) and B0 (d17..d16).
u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F0, we=True, comment="F0[67:8] = b59..b0")
u(a=W_ZERO, b=W_F0, shamt=SH_IMM, imm=-3, wsrc=True, d=W_A0, we=True, comment="A0 = {65'd0, b59..b57}")
u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-3, wsrc=True, d=W_F0, we=True, comment="F0[67:11] = b56..b0")
u(a=W_ZERO, b=W_F0, shamt=SH_IMM, imm=-1, shen=True, comment="y_r = b56")
u(alu=ALU_DBLBCD, a=W_A0, bsel=BSEL_Y, d=W_A0, we=True, fl=False)
u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_F0, we=True)
u(alu=ALU_B, bsel=BSEL_IMM, imm=13, d=W_T3, we=True, fl=False, comment="T3 = 13 x 4 = 52 bits (b55..b4)")
u.lbl("fb_l1")
for _k in range(3):
    u(a=W_ZERO, b=W_F0, shamt=SH_IMM, imm=-1, shen=True)
    u(alu=ALU_DBLBCD, a=W_A0, bsel=BSEL_Y, d=W_A0, we=True, fl=False)
    u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_F0, we=True)
u(a=W_ZERO, b=W_F0, shamt=SH_IMM, imm=-1, shen=True)
u(alu=ALU_DBLBCD, a=W_A0, bsel=BSEL_Y, d=W_A0, we=True, fl=False)
u(alu=ALU_SUB, a=W_T3, bsel=BSEL_IMM, imm=1, d=W_T3, we=True, fl=True)
u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_F0, we=True, branch="fb_l1", cond=BC_NZ)
# Split d16 into B0[3:0], clear A0[67:64], run final 4 bits (b3..b0)
u(a=W_ZERO, b=W_A0, shamt=SH_IMM, imm=-4, wsrc=True, d=W_B0, we=True, comment="B0 = d16 (0..6)")
u(din=DIN_ONES64, d=W_T1, we=True, comment="T1 = 68'hFFFF_FFFF_FFFF_FFFF_0")
u(a=W_T1, b=W_ZERO, shamt=SH_IMM, imm=4, wsrc=True, d=W_T1, we=True, comment="T1 = 68'h0FFFF_FFFF_FFFF_FFFF")
u(alu=ALU_AND, a=W_A0, b=W_T1, d=W_A0, we=True, fl=False, comment="clear A0[67:64]")
u(alu=ALU_B, bsel=BSEL_IMM, imm=4, d=W_T3, we=True, fl=False, comment="T3 = 4 final bits (b3..b0)")
u.lbl("fb_l2")
u(a=W_ZERO, b=W_F0, shamt=SH_IMM, imm=-1, shen=True, comment="y_r = next bit")
u(alu=ALU_DBLBCD, a=W_A0, bsel=BSEL_Y, d=W_A0, we=True, fl=False, comment="A0 = dblbcd(d15..d0)+bit ; A0[64]=c15")
u(a=W_ZERO, b=W_A0, shamt=SH_IMM, imm=-4, shen=True, comment="y_r = c15")
u(alu=ALU_DBLBCD, a=W_B0, bsel=BSEL_Y, d=W_B0, we=True, fl=False, comment="B0 = dblbcd(d17..d16)+c15")
u(alu=ALU_AND, a=W_A0, b=W_T1, d=W_A0, we=True, fl=False, comment="clear A0[64]")
u(alu=ALU_SUB, a=W_T3, bsel=BSEL_IMM, imm=1, d=W_T3, we=True, fl=True)
u(a=W_F0, b=W_ZERO, shamt=SH_IMM, imm=-1, wsrc=True, d=W_F0, we=True, branch="fb_l2", cond=BC_NZ)
u(a=W_A0, b=W_ZERO, shamt=SH_IMM, imm=-4, wsrc=True, d=W_F0, we=True, comment="F0[67:4] = d15..d0")
u(fx=FX_STEND, wd=WD_ASSEMBLED, a=W_F0, b=W_B0, res=True, done=True, fpe=True, fcond=BC_SF, imm=1,
  comment="store packed BCD {SF0, 7'b0, d17..d0} ; PE iff SF1")
entry(op(7, 6, regform=False), "fbstp")             # DF /6


# ============================================================================
# Step 11: microcoded f128 primitives & trig range reduction (fpu_f128_ucode.py)
# Step 12: all 8 transcendentals (fpu_trans_ucode.py)
# ============================================================================
from fpu_f128_ucode import emit_f128
from fpu_trans_ucode import emit_trans
emit_f128(u)
emit_trans(u)


# ============================================================================
# output
# ============================================================================
def write_opfile():
    """v2 operand file image = base coefficient table + Bochs trans constants (93..95) + x87 load constants."""
    src = os.path.join(HERE, "fpu_opfile_base.hex")
    dst = os.path.join(V2, "fpu_opfile.hex")
    lines = [l.strip() for l in open(src) if l.strip()]
    assert len(lines) == 128 and all(len(l) == 48 for l in lines), "unexpected opfile image"
    # Step 12 Bochs fpu_constant.h / fyl2x.cc constants (non-BETTER_THAN_PENTIUM)
    trans_consts = {
        93: (0, 0x4000, 0x96CBE3F9990E91A7, 0x9000000000000000),  # FLOAT_3PI4
        94: (0, 0x3FFF, 0xB8AA3B295C17F0BB, 0xC000000000000000),  # FLOAT_LN2INV (67-bit)
        95: (0, 0x3FFE, 0xB504F333F9DE6484, 0x0000000000000000),  # SQRT2_HALF_SIG
    }
    for idx, (s, exp, hi, lo) in trans_consts.items():
        lines[idx] = "%048x" % ((s << 191) | (exp << 159) | (hi << 95) | (lo << 31))
    # Phase A (FPU_LUT_reduction.md 57): the minimax tables, pi and 1/ln2 of
    # harness/bochs_golden/fpu_pa_tables.h - the same constants the Bochs golden model is
    # compiled with (float128: sign, 15-bit exponent, 112-bit fraction -> operand file entry
    # {191: sign, 174:159: exponent, 158:31: significand 1.fraction << 15})
    def put_f128(idx, v64, v0):
        frac = ((v64 & ((1 << 48) - 1)) << 64) | v0
        sig = ((1 << 112) | frac) << 15
        lines[idx] = "%048x" % (((v64 >> 63) << 191) | (((v64 >> 48) & 0x7FFF) << 159) | (sig << 31))
    from fpu_trans_ucode import PA_TABS, PA_CONSTS, OF_EXP_ARR, OF_LN_ARR, OF_ATAN_ARR, OF_PI, OF_LN2INV
    for base, name in ((OF_EXP_ARR, "exp"), (OF_LN_ARR, "ln"), (OF_ATAN_ARR, "atan")):
        for k, (hi, lo) in enumerate(PA_TABS[name]):
            put_f128(base + k, hi, lo)
    put_f128(OF_PI, *PA_CONSTS["PI"])
    put_f128(OF_LN2INV, *PA_CONSTS["LN2INV"])
    for k, (nm, hx) in enumerate(LOAD_CONSTS):
        v = int(hx, 16)
        sign, exp, sig = v >> 79, (v >> 64) & 0x7FFF, v & ((1 << 64) - 1)
        lines[OF_CONST_BASE + k] = "%048x" % ((sign << 190) | (exp << 159) | (sig << 31))
    with open(dst, "w") as f:
        f.write("// v2 FPU operand file image (generated by tools/fpu_ucode.py from fpu_opfile.hex)\n")
        f.write("\n".join(lines) + "\n")


def main():
    listing = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "work", "fpu_ucode.lst")
    used = u.write_hex(os.path.join(V2, "fpu_ucode.hex"))
    with open(os.path.join(V2, "fpu_entry.v"), "w") as f:
        f.write(u.entry_function())
    os.makedirs(os.path.dirname(listing), exist_ok=True)
    u.write_listing(listing)
    write_opfile()
    print("control store: %d words of %d, %d entry keys; listing %s" %
          (used, DEPTH, len(u.entries), listing))


if __name__ == "__main__":
    main()
