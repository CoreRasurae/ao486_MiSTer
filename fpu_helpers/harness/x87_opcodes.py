#!/usr/bin/env python3
"""
x87_opcodes.py - machine-readable 80487 (80387-class) x87 opcode database.

Single source of truth for scripts/fpu_test.py. Every entry:

    "MNEMONIC": dict(
        group=...,        # data | arith | compare | math | trans | const |
                          # control | bcd | state
        fop=...,          # 11-bit x87 opcode {esc[2:0], modrm[7:0]} (int or (base,i))
        source=...,       # 'testfloat' | 'exact' | 'trans' | 'image'
        tf=...,           # Berkeley TestFloat function name (source='testfloat')
        tf_swap=bool,     # TestFloat vectors A,B must be swapped for this form
        desc=...,         # what the instruction does
    )

FOP = {first_byte[2:0], modrm[7:0]}. Register forms use mod=11 and the
ST(i) index in the rm field (i=1 for the default two-operand forms).
Memory forms use mod=00, rm=000; the reg field is the extension.

Sources:
  testfloat - vectors come from Berkeley TestFloat 3e (exact IEEE reference)
  exact     - vectors computed in python on the 80-bit encoding (exact ops:
              moves, sign, constants, classification, integer/BCD conversion,
              FSCALE/FXTRACT/FPREM)
  trans     - transcendental; needs a golden reference (BOCHS x87 engine or
              a VPI golden model). No automatic vectors yet.
  image     - FSTENV/FLDENV/FSAVE/FRSTOR state images (testbench scenarios,
              not opcode vectors)
"""

GROUPS = ("data", "arith", "compare", "math", "trans", "const", "control", "bcd", "state")


def _r(base):
    """register form whose rm field is ST(i); base already includes mod=11"""
    return ("reg", base)


def _f(fop):
    """fixed form: no operand encoding choice (single opcode)"""
    return ("fix", fop)


def _m(fop):
    """memory form (mod=00, rm=000)"""
    return ("mem", fop)


OPS = {
    # ------------------------------------------------------------------ data
    "FLD":    dict(group="data", fop=_r(0x1C0), source="exact",
                   desc="FLD ST(i): push ST(i)"),
    "FLDM32": dict(group="data", fop=_m(0x100), source="testfloat", tf="f32_to_extF80",
                   desc="FLD m32: push single-precision memory operand"),
    "FLDM64": dict(group="data", fop=_m(0x500), source="testfloat", tf="f64_to_extF80",
                   desc="FLD m64: push double-precision memory operand"),
    "FLDM80": dict(group="data", fop=_m(0x328), source="exact",
                   desc="FLD m80: push extended memory operand"),
    "FILD32": dict(group="data", fop=_m(0x300), source="testfloat", tf="i32_to_extF80",
                   desc="FILD m32: push 32-bit integer memory operand"),
    "FILD64": dict(group="data", fop=_m(0x728), source="testfloat", tf="i64_to_extF80",
                   desc="FILD m64: push 64-bit integer memory operand"),
    "FST":    dict(group="data", fop=_r(0x5D0), source="exact",
                   desc="FST ST(i): copy ST(0) to ST(i)"),
    "FSTP":   dict(group="data", fop=_r(0x5D8), source="exact",
                   desc="FSTP ST(i): copy ST(0) to ST(i) and pop"),
    "FSTM32": dict(group="data", fop=_m(0x110), source="testfloat", tf="extF80_to_f32",
                   desc="FST m32: store ST(0) as single-precision"),
    "FSTPM32":dict(group="data", fop=_m(0x118), source="testfloat", tf="extF80_to_f32",
                   desc="FSTP m32: store ST(0) as single-precision and pop"),
    "FSTM64": dict(group="data", fop=_m(0x510), source="testfloat", tf="extF80_to_f64",
                   desc="FST m64: store ST(0) as double-precision"),
    "FSTPM64":dict(group="data", fop=_m(0x518), source="testfloat", tf="extF80_to_f64",
                   desc="FSTP m64: store ST(0) as double-precision and pop"),
    "FSTPM80":dict(group="data", fop=_m(0x338), source="exact",
                   desc="FSTP m80: store ST(0) extended and pop"),
    "FIST32": dict(group="data", fop=_m(0x310), source="testfloat", tf="extF80_to_i32",
                   desc="FIST m32: store ST(0) as 32-bit integer"),
    "FISTP32":dict(group="data", fop=_m(0x318), source="testfloat", tf="extF80_to_i32",
                   desc="FISTP m32: store ST(0) as 32-bit integer and pop"),
    "FISTP64":dict(group="data", fop=_m(0x738), source="testfloat", tf="extF80_to_i64",
                   desc="FISTP m64: store ST(0) as 64-bit integer and pop"),
    "FXCH":   dict(group="data", fop=_r(0x1C8), source="exact",
                   desc="FXCH ST(i): exchange ST(0) and ST(i)"),
    "FFREE":  dict(group="data", fop=_r(0x5C0), source="exact",
                   desc="FFREE ST(i): set tag of ST(i) to empty"),

    # ------------------------------------------------------------------ arithmetic
    "FADD":   dict(group="arith", fop=_r(0x0C0), source="testfloat", tf="extF80_add",
                   desc="FADD ST(0),ST(i): ST(0) += ST(i)"),
    "FADDS":  dict(group="arith", fop=_r(0x4C0), source="testfloat", tf="extF80_add",
                   tf_swap=True, desc="FADD ST(i),ST: ST(i) += ST(0)"),
    "FADDP":  dict(group="arith", fop=_r(0x6C0), source="testfloat", tf="extF80_add",
                   desc="FADDP ST(i),ST: ST(i) += ST(0), pop"),
    "FSUB":   dict(group="arith", fop=_r(0x0E0), source="testfloat", tf="extF80_sub",
                   desc="FSUB ST(0),ST(i): ST(0) -= ST(i)"),
    "FSUBS":  dict(group="arith", fop=_r(0x4E8), source="testfloat", tf="extF80_sub",
                   tf_swap=True, desc="FSUB ST(i),ST: ST(i) -= ST(0)"),
    "FSUBP":  dict(group="arith", fop=_r(0x6E8), source="testfloat", tf="extF80_sub",
                   tf_swap=True, desc="FSUBP ST(i),ST: ST(i) -= ST(0), pop"),
    "FSUBR":  dict(group="arith", fop=_r(0x0E8), source="testfloat", tf="extF80_sub",
                   tf_swap=True, desc="FSUBR ST(0),ST(i): ST(0) = ST(i) - ST(0)"),
    "FSUBRS": dict(group="arith", fop=_r(0x4E0), source="testfloat", tf="extF80_sub",
                   desc="FSUBR ST(i),ST: ST(i) = ST(0) - ST(i)"),
    "FSUBRP": dict(group="arith", fop=_r(0x6E0), source="testfloat", tf="extF80_sub",
                   desc="FSUBRP ST(i),ST: reverse subtract, pop"),
    "FMUL":   dict(group="arith", fop=_r(0x0C8), source="testfloat", tf="extF80_mul",
                   desc="FMUL ST(0),ST(i): ST(0) *= ST(i)"),
    "FMULS":  dict(group="arith", fop=_r(0x4C8), source="testfloat", tf="extF80_mul",
                   tf_swap=True, desc="FMUL ST(i),ST: ST(i) *= ST(0)"),
    "FMULP":  dict(group="arith", fop=_r(0x6C8), source="testfloat", tf="extF80_mul",
                   desc="FMULP ST(i),ST: ST(i) *= ST(0), pop"),
    "FDIV":   dict(group="arith", fop=_r(0x0F0), source="testfloat", tf="extF80_div",
                   desc="FDIV ST(0),ST(i): ST(0) /= ST(i)"),
    "FDIVS":  dict(group="arith", fop=_r(0x4F8), source="testfloat", tf="extF80_div",
                   tf_swap=True, desc="FDIV ST(i),ST: ST(i) /= ST(0)"),
    "FDIVP":  dict(group="arith", fop=_r(0x6F8), source="testfloat", tf="extF80_div",
                   tf_swap=True, desc="FDIVP ST(i),ST: ST(i) /= ST(0), pop"),
    "FDIVR":  dict(group="arith", fop=_r(0x0F8), source="testfloat", tf="extF80_div",
                   tf_swap=True, desc="FDIVR ST(0),ST(i): ST(0) = ST(i) / ST(0)"),
    "FDIVRS": dict(group="arith", fop=_r(0x4F0), source="testfloat", tf="extF80_div",
                   desc="FDIVR ST(i),ST: ST(i) = ST(0) / ST(i)"),
    "FDIVRP": dict(group="arith", fop=_r(0x6F0), source="testfloat", tf="extF80_div",
                   desc="FDIVRP ST(i),ST: reverse divide, pop"),

    # ------------------------------------------------------------------ compare
    "FCOM":   dict(group="compare", fop=_r(0x0D0), source="testfloat", tf="cmp",
                   desc="FCOM ST(i): compare ST(0) with ST(i)"),
    "FCOMP":  dict(group="compare", fop=_r(0x0D8), source="testfloat", tf="cmp",
                   desc="FCOMP ST(i): compare and pop"),
    # FCOMPP = DE D9 and FUCOMPP = DA E9: single opcodes (Intel 80387 PRM 1987,
    # Appendix A "DE 1101 1001 FCOMPP" / "DA 1110 1001 FUCOMPP"; IA-32 SDM, NASM
    # insns.dat and the AMD manuals agree).  Until 2026-12-07 this database had
    # FCOMPP on DE D1 (a reserved encoding) and FUCOMPP on DE D9 (= FCOMPP),
    # after a mistaken textbook correction (references/REFERENCES.md); every
    # other DA register encoding, DE D0..D8 and DE DA..DF are reserved.
    "FCOMPP": dict(group="compare", fop=_f(0x6D9), source="testfloat", tf="cmp",
                   desc="FCOMPP: compare ST(0) with ST(1), pop twice"),
    "FUCOM":  dict(group="compare", fop=_r(0x5E0), source="testfloat", tf="cmp",
                   quiet=True, desc="FUCOM ST(i): unordered-safe compare"),
    "FUCOMP": dict(group="compare", fop=_r(0x5E8), source="testfloat", tf="cmp",
                   quiet=True, desc="FUCOMP ST(i): unordered-safe compare, pop"),
    "FUCOMPP":dict(group="compare", fop=_f(0x2E9), source="testfloat", tf="cmp",
                   quiet=True, desc="FUCOMPP: unordered-safe compare, pop twice"),
    "FTST":   dict(group="compare", fop=_f(0x1E4), source="exact",
                   desc="FTST: compare ST(0) with +0.0"),
    "FXAM":   dict(group="compare", fop=_f(0x1E5), source="exact",
                   desc="FXAM: classify ST(0) into condition codes"),

    # ------------------------------------------------------------------ math
    "FSQRT":  dict(group="math", fop=_f(0x1FA), source="testfloat", tf="extF80_sqrt",
                   desc="FSQRT: ST(0) = sqrt(ST(0))"),
    "FPREM1": dict(group="math", fop=_f(0x1F5), source="testfloat", tf="extF80_rem",
                   desc="FPREM1: IEEE partial remainder (complete cases only)"),
    "FPREM":  dict(group="math", fop=_f(0x1F8), source="exact",
                   desc="FPREM: 8087-style partial remainder (chop quotient)"),
    "FRNDINT":dict(group="math", fop=_f(0x1FC), source="testfloat", tf="extF80_roundToInt",
                   desc="FRNDINT: round ST(0) to integer"),
    "FSCALE": dict(group="math", fop=_f(0x1FD), source="exact",
                   desc="FSCALE: ST(0) *= 2^trunc(ST(1))"),
    "FXTRACT":dict(group="math", fop=_f(0x1F4), source="exact",
                   desc="FXTRACT: split ST(0) into exponent/significand"),
    "FCHS":   dict(group="math", fop=_f(0x1E0), source="exact",
                   desc="FCHS: change sign of ST(0)"),
    "FABS":   dict(group="math", fop=_f(0x1E1), source="exact",
                   desc="FABS: absolute value of ST(0)"),

    # ------------------------------------------------------------------ transcendental (golden-model pending)
    "F2XM1":  dict(group="trans", fop=_f(0x1F0), source="trans",
                   desc="F2XM1: ST(0) = 2^ST(0) - 1 (|x| < 1)"),
    "FYL2X":  dict(group="trans", fop=_f(0x1F1), source="trans",
                   desc="FYL2X: ST(1) * log2(ST(0)), pop"),
    "FYL2XP1":dict(group="trans", fop=_f(0x1F9), source="trans",
                   desc="FYL2XP1: ST(1) * log2(ST(0)+1), pop"),
    "FPTAN":  dict(group="trans", fop=_f(0x1F2), source="trans",
                   desc="FPTAN: partial tangent, pushes 1.0"),
    "FPATAN": dict(group="trans", fop=_f(0x1F3), source="trans",
                   desc="FPATAN: arctan(ST(1)/ST(0)), pop"),
    "FSIN":   dict(group="trans", fop=_f(0x1FE), source="trans",
                   desc="FSIN: sine of ST(0)"),
    "FCOS":   dict(group="trans", fop=_f(0x1FF), source="trans",
                   desc="FCOS: cosine of ST(0)"),
    "FSINCOS":dict(group="trans", fop=_f(0x1FB), source="trans",
                   desc="FSINCOS: pushes sine, cosine to ST(1)"),

    # ------------------------------------------------------------------ constants
    "FLD1":   dict(group="const", fop=_f(0x1E8), source="exact",
                   desc="FLD1: push +1.0"),
    "FLDL2T": dict(group="const", fop=_f(0x1E9), source="exact",
                   desc="FLDL2T: push log2(10)"),
    "FLDL2E": dict(group="const", fop=_f(0x1EA), source="exact",
                   desc="FLDL2E: push log2(e)"),
    "FLDPI":  dict(group="const", fop=_f(0x1EB), source="exact",
                   desc="FLDPI: push pi"),
    "FLDLG2": dict(group="const", fop=_f(0x1EC), source="exact",
                   desc="FLDLG2: push log10(2)"),
    "FLDLN2": dict(group="const", fop=_f(0x1ED), source="exact",
                   desc="FLDLN2: push ln(2)"),
    "FLDZ":   dict(group="const", fop=_f(0x1EE), source="exact",
                   desc="FLDZ: push +0.0"),

    # ------------------------------------------------------------------ BCD
    "FBLD":   dict(group="bcd", fop=_m(0x720), source="exact",
                   desc="FBLD m80: push packed BCD memory operand"),
    "FBSTP":  dict(group="bcd", fop=_m(0x730), source="exact",
                   desc="FBSTP m80: store ST(0) as packed BCD and pop"),

    # ------------------------------------------------------------------ control
    "FINIT":  dict(group="control", fop=_f(0x3E3), source="exact",
                   desc="FNINIT/FINIT: initialize FPU"),
    "FNCLEX": dict(group="control", fop=_f(0x3E2), source="exact",
                   desc="FNCLEX/FCLEX: clear exception flags"),
    "FLDCW":  dict(group="control", fop=_m(0x128), source="exact",
                   desc="FLDCW m16: load control word"),
    "FSTCW":  dict(group="control", fop=_m(0x138), source="exact",
                   desc="FSTCW m16: store control word"),
    "FSTSW":  dict(group="control", fop=_m(0x538), source="exact",
                   desc="FSTSW m16: store status word"),
    "FSTSWAX":dict(group="control", fop=_f(0x7E0), source="exact",
                   desc="FSTSW AX: store status word to AX"),
    "FNOP":   dict(group="control", fop=_f(0x1D0), source="exact",
                   desc="FNOP: no operation"),
    "FINCSTP":dict(group="control", fop=_f(0x1F7), source="exact",
                   desc="FINCSTP: increment TOP (does not empty)"),
    "FDECSTP":dict(group="control", fop=_f(0x1F6), source="exact",
                   desc="FDECSTP: decrement TOP (does not empty)"),
    "FSETPM": dict(group="control", fop=_f(0x3E4), source="exact",
                   desc="FSETPM: set protected mode (no-op on 80487)"),

    # ------------------------------------------------------------------ state images
    "FSTENV": dict(group="state", fop=_m(0x130), source="image",
                   desc="FSTENV m: save environment (26/28-byte image)"),
    "FLDENV": dict(group="state", fop=_m(0x120), source="image",
                   desc="FLDENV m: load environment"),
    "FSAVE":  dict(group="state", fop=_m(0x530), source="image",
                   desc="FSAVE m: save full state (94/108-byte image)"),
    "FRSTOR": dict(group="state", fop=_m(0x520), source="image",
                   desc="FRSTOR m: restore full state"),
}

# FIST m16 (DF /2 = 0x710) and FISTP m16 (DF /3 = 0x718) reuse extF80_to_i32
# vectors filtered to the 16-bit range; FILD m16 (DF /0 = 0x700) filters
# i32 vectors. Kept out of the default set (redundant with m32) - enable via
# --include-16bit.
EXTRA_16BIT = {
    "FILD16":  dict(group="data", fop=_m(0x700), source="testfloat", tf="i32_to_extF80",
                    i16=True, desc="FILD m16: push 16-bit integer memory operand"),
    "FIST16":  dict(group="data", fop=_m(0x710), source="testfloat", tf="extF80_to_i32",
                    i16=True, desc="FIST m16: store ST(0) as 16-bit integer"),
    "FISTP16": dict(group="data", fop=_m(0x718), source="testfloat", tf="extF80_to_i32",
                    i16=True, desc="FISTP m16: store ST(0) as 16-bit integer and pop"),
}


def resolve_fop(spec, i=1):
    """Return the 11-bit FOP for an op spec at register index i (default ST(1))."""
    kind, val = spec
    if kind in ("mem", "fix"):
        return val
    return val + (i & 7)


def opcodes():
    """Mnemonic -> FOP list (register forms expanded over i = 0..7)."""
    out = {}
    for name, op in OPS.items():
        kind, val = op["fop"]
        if kind == "mem":
            out[name] = [val]
        else:
            out[name] = [val + i for i in range(8)]
    return out
