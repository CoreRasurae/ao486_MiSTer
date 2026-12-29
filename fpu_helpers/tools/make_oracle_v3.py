#!/usr/bin/env python3
"""Build the differential oracle v3 (FPU_LUT_reduction.md 49.8: 486-book
operand rules) from the pre-v2 reference.

  tools/make_baseline_fixed.py <pristine_rtl_dir> /work/fpuwork/baseline_fixed
  tools/make_oracle_v3.py /work/fpuwork/baseline_fixed /work/fpuwork/baseline_fixed_v3

= make_oracle_de.py (the pre-v2 RTL + 3 fixes + DE for the multiply) plus:

  A. unsupported encodings (exponent field non-zero without the integer bit:
     unnormal, pseudo-NaN, pseudo-infinity) are invalid operands of every
     operation that consumes them: IE + the QNaN indefinite (arithmetic,
     FPREM, FRNDINT, FSCALE, FXTRACT, transcendentals), the f32 / f64 /
     integer / BCD indefinite for the stores (FPU_LUT_reduction.md 50.9).
     Compares: IE + unordered, even FUCOM (extF80_class reports them as SNaN).
     Pass-through operations (loads, stores of 80 bits, FXCH, FCHS, FABS,
     constants) do not inspect operands; FXAM reports the class.
  B. an f32 / f64 NaN or infinity operand of an arithmetic / compare memory
     form is converted like FLD (the 486 does not turn it into a plain
     number): NaN with the quiet bit set (IE when signalling), infinity.
  C. DE (denormal operand, D23) per the compiled golden model (libx87gold.a):
       add / sub / multiply: no NaN operand and a denormal operand - infinity
         and zero results included (49.7 dropped it from the infinity
         results by a misreading; extF80_mul.cc infArg raises it);
       divide: no NaN operand, divisor not zero, not inf / inf, and a
         denormal dividend or divisor (x / 0 raises ZE only);
       FSQRT: a non-negative denormal radicand (a negative one is invalid,
         IE only: the sign test comes first in extF80_sqrt.cc - 50.5 and
         49.7 state the opposite);
       compares / FTST: no NaN operand (unsupported included) and a
         denormal operand, a denormal m32 / m64 encoding included.
  D. FXAM per the 80387 manual Table 4-8 (= the 486 book): C1 = sign of ST(0);
     unsupported forms are "unnormal" (C3 C2 C0 = 000), NaN 001, infinity
     011, normal 010, zero 100, denormal 110; an empty register keeps
     1001.  (The first rule D of 2026-12-07 reported infinity as NaN, 001.)
  E. the stale C2 of the pre-v2 top level is qualified by the transcendental
     engine having run (49.6 (2)), so stim_allopcodes can become a gate.
  F. memory forms with an addressing displacement (modrm mod = 01 / 10,
     e.g. FADD [EBP+8]): the ao486 decoder passes the modrm byte as encoded
     and the pre-v2 dispatch listed only mod = 00, answering the others as
     reserved opcodes (IE + QNaN indefinite - pre-v2 defect 5, 49.8); every
     memory form decodes like its mod = 00 form.
  G. DE for a denormal m32 / m64 memory operand of the add / multiply /
     divide: the fact is latched at the conversion step (the NORMRD step
     overwrites mem_r with the normalised operand before the engine step).
  H. the m64 operand is NOT rounded to 24 bits at CW.PC = 24: the 80387
     manual limits PC to the results of ADD / SUB(R) / MUL / DIV(R) / SQRT
     ("No other operations are affected by PC", 2.1.3; IA-32 SDM 8.1.5.2
     the same), and the compiled golden model converts the operand exactly
     (probe3.cc / probe4.cc).  The pre-v2 RTL rounded it (its converter went
     through the shared rounder, which applies CW.PC) - a double rounding:
     FADD m64 of -(4 + 2^-22) with -(1.33e-15) at PC = 24 gave -4.0 instead
     of -(4 + 2^-21) (probe4).  Owner's decision of 2026-12-07 (51.5):
     removed in v2 and in this oracle.  ORACLE_H=0 builds the oracle
     without the rule (the old behaviour) for an experiment.
  I. the opcode table of the 80387 manual (Appendix A; tools/i387_table.py):
     FCOMPP is DE D9 and FUCOMPP is DA E9 - single opcodes.  The pre-v2 top
     level (and, until 2026-12-07, the skill database) had FCOMPP on DE D1
     (reserved) and FUCOMPP on DE D9 (= FCOMPP), and decoded DC D0+i / D8+i
     as FCOM / FCOMP (reserved: the compares are memory forms there),
     D9 D1 as FCOMP ST(1) and D9 EF as FLDZ (both reserved).

Nothing else is modified.  The reference traces are regenerated with
tools/run_trace.sh into /work/fpuwork/tr_base_v3.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def rep(path, old, new, count=1):
    s = open(path).read()
    if s.count(old) != count:
        sys.exit("%s: expected %d occurrence(s) of %r, found %d" % (path, count, old[:60], s.count(old)))
    open(path, "w").write(s.replace(old, new))


# ---------------------------------------------------------------- new wires
WIRES = r"""
    // ---------------------------------------------------------------- oracle v3
    // (FPU_LUT_reduction.md 49.8): 486-book operand rules.  "Unsupported" =
    // exponent field non-zero without the integer bit (unnormal, pseudo-NaN,
    // pseudo-infinity) - Bochs extF80_isUnsupported / extF80_class.
    wire uns_st0 = (st0_v[78:64] != 15'd0) && !st0_v[63];
    wire uns_sti = (sti_v[78:64]  != 15'd0) && !sti_v[63];
    wire nan_st0 = (st0_v[78:64] == 15'h7FFF) && st0_v[63] && (st0_v[62:0] != 0);
    wire nan_sti = (sti_v[78:64] == 15'h7FFF) && sti_v[63] && (sti_v[62:0] != 0);
    wire den_sti = (sti_v[78:64] == 15'd0) && (sti_v[63:0] != 0);
    wire [2:0] f_esc = q_fop[10:8];
    wire [2:0] f_reg = q_fop[5:3];
    wire f_regform = (q_fop[7:6] == 2'b11);
    // f32 / f64 REAL memory forms (D8 / DC, mod != 11): arithmetic and compares
    wire mem_is_f32 = (f_esc == 3'd0) && !f_regform;
    wire mem_is_f64 = (f_esc == 3'd4) && !f_regform;
    wire mem_spec = (mem_is_f32 && m32_special) || (mem_is_f64 && m64_special);
    wire mem_spec_nan = (mem_is_f32 && m32_nan) || (mem_is_f64 && m64_nan);
    wire mem_spec_snan = (mem_is_f32 && m32_snan) || (mem_is_f64 && m64_snan);
    wire mem_spec_inf = (mem_is_f32 && m32_inf) || (mem_is_f64 && m64_inf);
    wire mem_den_o = (mem_is_f32 && m32_den_o) || (mem_is_f64 && m64_den_o);
    wire [79:0] mem_spec_val = mem_spec_inf ?
                     ((mem_is_f32) ? { mem_r[31], 15'h7FFF, 64'h8000000000000000 } :
                                     { mem_r[63], 15'h7FFF, 64'h8000000000000000 }) :
                     ((mem_is_f32) ? { mem_r[31], 15'h7FFF, m32_nsig | 64'h4000000000000000 } :
                                     { mem_r[63], 15'h7FFF, m64_nsig | 64'h4000000000000000 });
    // operations that consume operands (two / one), by opcode
    wire arith_field = (f_reg == 3'd0) || (f_reg == 3'd1) || (f_reg == 3'd4) ||
                       (f_reg == 3'd5) || (f_reg == 3'd6) || (f_reg == 3'd7);
    wire arith_esc = (f_esc == 3'd0) || (f_esc == 3'd2) || (f_esc == 3'd4) || (f_esc == 3'd6);
    wire store_f32 = (f_esc == 3'd1) && !f_regform && (f_reg == 3'd2 || f_reg == 3'd3);
    wire store_f64 = (f_esc == 3'd5) && !f_regform && (f_reg == 3'd2 || f_reg == 3'd3);
    wire store_i32 = (f_esc == 3'd3) && !f_regform && (f_reg == 3'd2 || f_reg == 3'd3);
    wire store_df  = (f_esc == 3'd7) && !f_regform && (f_reg == 3'd2 || f_reg == 3'd3 || f_reg == 3'd6 || f_reg == 3'd7);   // FIST(P) m16 / m64, FBSTP (not FBLD / FILD m16)
    wire op_fprem    = (q_fop == 11'b001_11111_000);                      // D9 F8
    wire op_fprem1   = (q_fop == 11'b001_11110_101);                      // D9 F5
    wire op_fscale   = (q_fop == 11'b001_11111_101);                      // D9 FD
    wire op_fyl2x    = (q_fop == 11'b001_11110_001);                      // D9 F1
    wire op_fpatan   = (q_fop == 11'b001_11110_011);                      // D9 F3
    wire op_fyl2xp1  = (q_fop == 11'b001_11111_001);                      // D9 F9
    wire op_fsqrt    = (q_fop == 11'b001_11111_010);                      // D9 FA
    wire op_frndint  = (q_fop == 11'b001_11111_100);                      // D9 FC
    wire op_fxtract  = (q_fop == 11'b001_11110_100);                      // D9 F4
    wire op_f2xm1    = (q_fop == 11'b001_11110_000);                      // D9 F0
    wire op_fptan    = (q_fop == 11'b001_11110_010);                      // D9 F2
    wire op_fsincos  = (q_fop == 11'b001_11111_011);                      // D9 FB
    wire op_fsin     = (q_fop == 11'b001_11111_110);                      // D9 FE
    wire op_fcos     = (q_fop == 11'b001_11111_111);                      // D9 FF
    wire cons_bin = (arith_esc && arith_field && f_regform) ||            // FADD..FDIVR, register forms (the memory forms consume ST(0) only)
                    op_fprem || op_fprem1 || op_fscale ||
                    op_fyl2x || op_fpatan || op_fyl2xp1;
    wire cons_one = (arith_esc && arith_field && !f_regform) ||          // the memory forms consume ST(0) only
                    op_fsqrt || op_frndint || op_fxtract ||
                    op_f2xm1 || op_fptan || op_fsincos || op_fsin || op_fcos ||
                    store_f32 || store_f64 || store_i32 || store_df;
    wire uns_op = (cons_bin && (uns_st0 || uns_sti)) || (cons_one && uns_st0);
    wire [79:0] uns_res = store_f32 ? { 48'd0, 32'hFFC00000 } :
                          store_f64 ? { 16'd0, 64'hFFF8000000000000 } :
                          store_i32 ? 80'h00000000000080000000 :
                          ((f_esc == 3'd7) && !f_regform && f_reg == 3'd2) ? 80'h00000000000000008000 :
                          ((f_esc == 3'd7) && !f_regform && (f_reg == 3'd3 || f_reg == 3'd7)) ? 80'h00008000000000000000 :
                          ((f_esc == 3'd7) && !f_regform && f_reg == 3'd6) ? 80'hFFFF0000000000000000 : C_QNAN;
    // compare opcodes (FCOM / FCOMP / FCOMPP / FUCOM / FUCOMP / FUCOMPP / FTST)
    wire cmp_is_op = (arith_esc && (f_reg == 3'd2 || f_reg == 3'd3) && !((f_esc == 3'd6) && !f_regform)) ||
                     (q_fop == 11'b001_11010_001) || (q_fop == 11'b110_11010_001) ||
                     (q_fop == 11'b110_11011_001) ||
                     ((f_esc == 3'd5) && f_regform && (f_reg == 3'd4 || f_reg == 3'd5)) ||   // DD E0+i / E8+i
                     (q_fop == 11'b001_11100_100);
    wire cmp_b_nan = f_regform ? nan_sti : mem_spec_nan;
    wire cmp_b_uns = f_regform && uns_sti;
    wire cmp_b_den = f_regform ? den_sti : mem_den_o;
    wire mul_finite = !sp_nan;      // oracle v3 (C): an infinity result carries DE when the other operand is denormal
    reg mem_spec_r;                // oracle v3 (B): the memory operand of this command was a NaN / infinity
"""

DISPATCH = r"""
            // ------------------------------------------------------------ oracle v3
            if (d_eng == 3'd1 && d_alu_op == 2'd0 && !sp_nan)
                d_de = mul_den;     // (C) add / sub: denormal operand, no NaN operand (extF80_addsub.cc)
            if (cmp_is_op && !d_fxam && !d_cmp_empty && (f_regform || step == 2'd0) && !nan_st0 && !uns_st0 &&
                (d_bsel_w == 2'd3 || (!cmp_b_nan && !cmp_b_uns)) &&            // FTST: b = +0
                (den_st0 || (d_bsel_w != 2'd3 && cmp_b_den)))
                d_de = 1'b1;        // (C) compares / FTST: denormal operand, no NaN operand (extF80_compare.cc)
            if (uns_op) begin
                // (A) unsupported encoding: invalid operand; the stack effect of the opcode stays
                d_alu_start = 1'b0; d_md_start = 1'b0; d_cvt_start = 1'b0; d_cmp_start = 1'b0;
                d_tr_start = 1'b0; d_round2 = 1'b0;
                d_eng = 3'd0; d_state = 1'b1; d_ie = 1'b1; d_de = 1'b0; d_ze = 1'b0; d_res = uns_res;
                if (op_fsqrt) d_wsel = 3'd1;
            end
"""

MEMSPEC_OLD = """                if (q_fop[7:6] != 2'b11 && step == 2'd0) begin
                    // memory form: convert the operand first
"""
MEMSPEC_NEW = """                if (q_fop[7:6] != 2'b11 && step == 2'd0 && mem_spec) begin
                    // oracle v3 (B): an f32 / f64 NaN or infinity operand of an
                    // arithmetic / compare memory form is converted like FLD:
                    // the value is parked in mem_r at this step (mem_spec_r
                    // keeps the fact), the sequence is two steps, and the
                    // engine's specials take the parked value at the next step.
                    // IE when signalling.
                    d_state = 1'b1; d_ie = mem_spec_snan;
                    d_nsteps = 3'd2;
                end else if (q_fop[7:6] != 2'b11 && step == 2'd0) begin
                    // memory form: convert the operand first
"""

SQRT_OLD = """            11'b001_11111_010: begin
                if (sp_a_nan) begin
                    d_state = 1'b1; d_res = sp_nan_res;
                    d_ie = sp_a_snan;
                end else if (sp_a_inf && st0_v[79]) begin
                    // sqrt(-inf): invalid
                    d_state = 1'b1; d_res = C_QNAN; d_ie = 1'b1;
                end else if (sp_a_inf) begin
                    d_state = 1'b1;
                    d_res = { 1'b0, 15'h7FFF, 64'h8000000000000000 };
                end else if (st0_v[79] && !sp_a_zer) begin
                    // sqrt(negative): the QNaN indefinite + IE
                    d_state = 1'b1; d_res = C_QNAN; d_ie = 1'b1;
                end else begin
                    d_eng = 3'd2;
                    d_md_op = 2'd2;
                    if (step == 2'd0) d_md_start = 1'b1;
                    else begin d_round2 = 1'b1; d_wsel = 3'd1; end
                    d_nsteps = 3'd2;
                end
"""
SQRT_NEW = """            11'b001_11111_010: begin
                // oracle v3: pre-v2 forgot d_wsel = 3'd1 on all four FSQRT special arms
                // (leaving the old ST(0) untouched on NaN / +-inf / negative; defect 14)
                if (sp_a_nan) begin
                    // oracle v3: unary FSQRT must not read ST(1) via binary sp_nan_res (defect 15)
                    d_state = 1'b1; d_wsel = 3'd1;
                    d_res = sp_a_snan ? (st0_v | 80'h0000_4000_0000_0000_0000) : st0_v;
                    d_ie = sp_a_snan;
                end else if (sp_a_inf && st0_v[79]) begin
                    // sqrt(-inf): invalid
                    d_state = 1'b1; d_wsel = 3'd1; d_res = C_QNAN; d_ie = 1'b1;
                end else if (sp_a_inf) begin
                    d_state = 1'b1; d_wsel = 3'd1;
                    d_res = { 1'b0, 15'h7FFF, 64'h8000000000000000 };
                end else if (st0_v[79] && !sp_a_zer) begin
                    // sqrt(negative): the QNaN indefinite + IE
                    d_state = 1'b1; d_wsel = 3'd1; d_res = C_QNAN; d_ie = 1'b1;
                end else begin
                    d_eng = 3'd2;
                    d_md_op = 2'd2;
                    if (step == 2'd0) d_md_start = 1'b1;
                    else begin d_round2 = 1'b1; d_wsel = 3'd1; end
                    d_nsteps = 3'd2;
                    d_de = den_st0;      // oracle v3 (C): a non-negative denormal radicand raises DE
                end
"""

ADD_PARK_OLD = """                    if (d_eng == 3'd2) begin
                        // oracle patch (D23): DE for a denormal source operand of the
"""
ADD_PARK_NEW = """                    // oracle v3 (B): the parked NaN / infinity of a memory form is
                    // resolved here like the multiply / divide specials - the
                    // pre-v2 add engine mangles an unnormalised operand pair
                    if (mem_spec_r && d_eng == 3'd1 && d_alu_op == 2'd0) begin
                        d_alu_start = 1'b0; d_state = 1'b1;
                        if (sp_nan) begin
                            d_res = sp_nan_res; d_ie = sp_a_snan | sp_b_snan;
                        end else if (sp_a_inf) begin
                            if (sp_b_inf && ((alu_a[79] ^ alu_b[79] ^ d_alu_sub) == 1'b0)) begin
                                d_res = { alu_a[79], 15'h7FFF, 64'h8000000000000000 };
                            end else if (sp_b_inf) begin
                                d_res = C_QNAN; d_ie = 1'b1;
                            end else begin
                                d_res = { alu_a[79], 15'h7FFF, 64'h8000000000000000 };
                            end
                        end else if (sp_b_inf) begin
                            d_res = { alu_b[79] ^ d_alu_sub, 15'h7FFF, 64'h8000000000000000 };
                        end
                    end
                    if (d_eng == 3'd2) begin
                        // oracle patch (D23): DE for a denormal source operand of the
"""
DEN_OLD = """    wire mul_den = (q_fop[7:6] == 2'b11) ? (den_a || den_b) :
                   (den_st0 || ((q_fop[10:8] == 3'd0) && m32_den_o) || ((q_fop[10:8] == 3'd4) && m64_den_o));
"""
DEN_NEW = """    // oracle v3 (G): the denormal fact of a memory operand is latched at the
    // conversion step (mem_den_r): the NORMRD step parks the normalised
    // operand in mem_r before the engine step, where the DE rule runs
    reg mem_den_r;
    wire mem_den_now = ((q_fop[10:8] == 3'd0) && m32_den_o) || ((q_fop[10:8] == 3'd4) && m64_den_o);
    wire mul_den = (q_fop[7:6] == 2'b11) ? (den_a || den_b) : (den_st0 || mem_den_r);
"""
RND_OLD = """    wire rnd_tr_now = rnd_any ? tr_rnd_start : rnd_is_tr;
    wire round_shared_done;
"""
RND_NEW = """    // oracle v3 (H): the converted m32 / m64 operand of FLD and of the
    // arithmetic memory forms is normalised through the shared rounder
    // (NORMRD, nr_sel 0) - it must not be rounded to CW.PC: "the
    // precision-control bits affect the results of only ... ADD, SUB(R),
    // MUL, DIV(R), and SQRT" (80387 PRM 2.1.3; the compiled golden model
    // agrees, FPU_LUT_reduction.md 51.5).  The rounder sees PC = 64 for it.
    wire rnd_opnow  = alu_round_start & (alu_op == 2'd2) & (nr_sel == 3'd0);
    reg  rnd_is_op;
    always @(posedge fpu_clk_c) begin
        if (rst_n == 1'b0) begin
            rnd_is_op <= 1'b0;
        end else if (rnd_any) begin
            rnd_is_op <= rnd_opnow;
        end
    end
    wire rnd_tr_now = rnd_any ? (tr_rnd_start | rnd_opnow) : (rnd_is_tr | rnd_is_op);
    wire round_shared_done;
"""
CMP2_OLD = """            // ---- DE D1/D9: FCOMPP / FUCOMPP
            11'b110_11010_001, 11'b110_11011_001: begin
                d_eng = 3'd4; d_cmp_start = 1'b1;
                d_quiet = q_fop[3];               // D1=FCOMPP: loud; D9=FUCOMPP: quiet
                d_stkop = 3'd2;
            end
"""
CMP2_NEW = """            // ---- DE D9 FCOMPP, DA E9 FUCOMPP (oracle v3, rule I: the opcode
            // table of the 80387 manual, Appendix A - "DE 1101 1001 FCOMPP",
            // "DA 1110 1001 FUCOMPP"; DE D1 and every other DA register
            // encoding is reserved.  The pre-v2 RTL had FCOMPP on DE D1 and
            // FUCOMPP on DE D9.)
            11'b110_11011_001, 11'b010_11101_001: begin
                d_eng = 3'd4; d_cmp_start = 1'b1;
                d_quiet = (q_fop[10:8] == 3'd2);   // DA E9 FUCOMPP: quiet
                d_stkop = 3'd2;
            end
"""
CONSBIN_OLD = """    wire cons_bin = (arith_esc && arith_field && f_regform) ||            // FADD..FDIVR, register forms (the memory forms consume ST(0) only)
                    op_fprem || op_fprem1 || op_fscale ||
                    op_fyl2x || op_fpatan || op_fyl2xp1;
"""
CONSBIN_NEW = """    wire cons_bin = ((arith_esc && arith_field && f_regform) ||           // FADD..FDIVR, register forms (the memory forms consume ST(0) only)
                    op_fprem || op_fprem1 || op_fscale ||
                    op_fyl2x || op_fpatan || op_fyl2xp1) &&
                   (q_fop != 11'b010_11101_001);       // oracle v3 (I): DA E9 is FUCOMPP, a compare (its reg field is 5)
"""
CMPISOP_OLD = """                     (q_fop == 11'b001_11010_001) || (q_fop == 11'b110_11010_001) ||
                     (q_fop == 11'b110_11011_001) ||
"""
CMPISOP_NEW = """                     (q_fop == 11'b110_11011_001) || (q_fop == 11'b010_11101_001) ||   // oracle v3 (I): DE D9 FCOMPP, DA E9 FUCOMPP
"""
D9D1_OLD = """            // ---- D9 D1: FCOMP ST(i): compare and pop
            11'b001_11010_001: begin
                d_eng = 3'd4;
                d_cmp_start = 1'b1;
                d_stkop = 3'd1;
            end
"""
D9D1_NEW = """            // oracle v3 (I): D9 D1 is reserved on the 80387 (an undocumented 8087/80287
            // alias of FCOMP ST(1)): it falls through to the default (reserved) arm
"""
CMPISOP2_OLD = """    wire cmp_is_op = (arith_esc && (f_reg == 3'd2 || f_reg == 3'd3) && !((f_esc == 3'd6) && !f_regform)) ||
"""
CMPISOP2_NEW = """    // oracle v3 (I): compares are the memory forms of D8 / DA / DC, the register forms
    // of D8, DE D9, DA E9, DD E0+i / E8+i and FTST; the DA / DC / DE register forms of
    // the old decode are reserved (80387 PRM Appendix A)
    wire cmp_is_op = ((f_reg == 3'd2 || f_reg == 3'd3) &&
                      ((!f_regform && (f_esc == 3'd0 || f_esc == 3'd2 || f_esc == 3'd4)) ||
                       (f_regform && f_esc == 3'd0))) ||
"""
D9E_OLD = """            // ---- D9 E8-EE: constants
            11'b001_11101_???: begin
"""
D9E_NEW = """            // ---- D9 E8-EE: constants (oracle v3 (I): D9 EF is reserved - 80387 PRM
            // Appendix A; the pre-v2 RTL pushed +0.0 for it)
            11'b001_11101_00?, 11'b001_11101_01?, 11'b001_11101_10?, 11'b001_11101_110: begin
"""
DCCR_OLD = """            11'b100_11000_???, 11'b100_11001_???, 11'b100_11010_???,
            11'b100_11011_???, 11'b100_11100_???, 11'b100_11101_???,
"""
DCCR_NEW = """            // oracle v3 (I): DC D0+i / D8+i are reserved (FCOM / FCOMP are
            // memory forms there - 80387 PRM Appendix A)
            11'b100_11000_???, 11'b100_11001_???,
            11'b100_11100_???, 11'b100_11101_???,
"""
MOD_OLD = """    // dispatch always block
    always @* begin
"""
MOD_NEW = """    // oracle v3 (F): the ao486 decoder passes the modrm byte as encoded
    // (rtl/ao486/fpu_glue.v: cmd_fop = {ESC, modrm}); a memory operand with a
    // displacement has mod = 01 / 10.  The pre-v2 dispatch only listed the
    // mod = 00 forms and answered the others as reserved opcodes (defect 5 of
    // 49.8): every memory form is decoded like its mod = 00 form here.
    wire [10:0] q_fopn = (q_fop[7:6] == 2'b11) ? q_fop : { q_fop[10:8], 2'b00, q_fop[5:0] };
    // dispatch always block
    always @* begin
"""
MODC_OLD = """        casez (q_fop)
"""
MODC_NEW = """        casez (q_fopn)
"""
NORMRD_OLD = """                end else if (q_fop[7:6] != 2'b11 && step == 2'd1) begin
                    d_eng = 3'd1;
                    d_alu_start = 1'b1; d_alu_op = 2'd2; d_nr_sel = 3'd0;
"""
NORMRD_NEW = """                end else if (q_fop[7:6] != 2'b11 && step == 2'd1 && !mem_spec_r) begin
                    d_eng = 3'd1;
                    d_alu_start = 1'b1; d_alu_op = 2'd2; d_nr_sel = 3'd0;
"""
DIV_OLD = """                        if (d_md_op == 2'd0)
                            d_de = mul_den && mul_finite;
"""
DIV_NEW = DIV_OLD + """                        if (d_md_op == 2'd1)      // oracle v3 (C): x / 0 is ZE only, inf / inf is invalid only
                            d_de = mul_den && !sp_nan && !sp_b_zer && !(sp_a_inf && sp_b_inf);
"""
CASE_END_OLD = """            // ---- default: reserved -> IE + QNaN indefinite
            default: begin
                d_state = 1'b1; d_res = C_QNAN; d_ie = 1'b1;
            end
        endcase
    end
"""
CASE_END_NEW = """            // ---- default: reserved -> IE + QNaN indefinite
            default: begin
                d_state = 1'b1; d_res = C_QNAN; d_ie = 1'b1;
            end
        endcase
""" + DISPATCH + """    end
"""

PARK_OLD = """                    if (eng == 3'd1 && alu_op == 2'd2 && nr_sel == 3'd0)
                        mem_r <= eng_res;
"""
PARK_NEW = PARK_OLD + """                    // oracle v3 (B): the FLD-style NaN / infinity of a memory form
                    if (eng == 3'd0 && step == 2'd0 && mem_spec)
                        mem_r <= mem_spec_val;
                    // oracle v3 (E): C2 only from a transcendental engine that ran
                    if (eng == 3'd5)
                        fl_c2 <= fl_c2 | tr_c2;
"""

FLAGS_OLD = """                    if (eng != 3'd0) begin
                        // accumulate flags only from engines that ran; idle
                        // engine outputs are stale from earlier ops
                        fl_ie <= fl_ie | step_ie;
                        fl_de <= fl_de | step_de;
                        fl_ze <= fl_ze | step_ze;
                        fl_oe <= fl_oe | step_oe;
                        fl_ue <= fl_ue | step_ue;
                        fl_pe <= fl_pe | step_pe;
                        fl_c2 <= fl_c2 | tr_c2;
                    end
"""
FLAGS_NEW = """                    if (eng != 3'd0) begin
                        // accumulate flags only from engines that ran; idle
                        // engine outputs are stale from earlier ops
                        fl_ie <= fl_ie | step_ie;
                        fl_de <= fl_de | step_de;
                        fl_ze <= fl_ze | step_ze;
                        fl_oe <= fl_oe | step_oe;
                        fl_ue <= fl_ue | step_ue;
                        fl_pe <= fl_pe | step_pe;
                    end
"""

RES2_OLD = """                    if (step == 2'd0) use_res2 <= d_push2;
"""
RES2_NEW = """                    if (step == 2'd0) use_res2 <= d_push2;
                    if (step == 2'd0) mem_spec_r <= mem_spec;     // latched for the whole command
                    if (step == 2'd0) mem_den_r  <= mem_den_now;  // oracle v3 (G)
                    if (uns_op && (q_fop == 11'b001_11110_100)) res2 <= C_QNAN;   // oracle v3: FXTRACT pushes two indefinites
"""

C1_OLD = """                        sw[`SW_C1] <= fl_c1;   // the stack fault: C1 = 1
"""
C1_NEW = """                        sw[`SW_C1] <= fl_c1 | (cmp_fxam & res[1]);   // stack fault: C1 = 1; oracle v3 (D): FXAM C1 = sign of ST(0)
"""

# ---------------------------------------------------------------- fpu_cmp.v
CMP_NAN_OLD = """    // Operand A Signaling Not-a-Number: operand a is a signaling NaN
    wire a_snan = a_nan && !a[62];
    // Operand B Signaling Not-a-Number: operand b is a signaling NaN
    wire b_snan = b_nan && !b[62];
"""
CMP_NAN_NEW = CMP_NAN_OLD + """    // oracle v3 (A): an unsupported encoding (exponent field non-zero without
    // the integer bit) is reported as a signalling NaN (extF80_class)
    wire a_unsup = (a[78:64] != 15'd0) && !a[63];
    wire b_unsup = (b[78:64] != 15'd0) && !b[63];
"""

CMP_BODY_OLD = """                if (a[78:64] == 15'h7FFF)
                    cc <= { 1'b0, 1'b0, a[79], 1'b1 };       // NaN / inf
                else if ((a[78:64] == 0) && (a[63:0] == 0))
                    cc <= { 1'b1, 1'b0, a[79], 1'b0 };       // zero (C3C2C0=100)
                else if (a[78:64] == 0)
                    cc <= { 1'b1, 1'b1, a[79], 1'b0 };       // denormal
                else if (!a[63])
                    cc <= { 1'b0, 1'b0, a[79], 1'b1 };       // unnormal
                else
                    cc <= { 1'b0, 1'b1, a[79], 1'b0 };       // normal
                f_ie <= 1'b0;
            end else if (a_nan || b_nan) begin
                cc   <= 4'b1101;                             // unordered 111
                f_ie <= quiet ? (a_snan || b_snan) : 1'b1;
"""
CMP_BODY_NEW = """                // oracle v3 (D): 486-book table - every unsupported form is an
                // "unnormal" (C3 C2 C0 = 000), C1 = sign
                if ((a[78:64] != 15'd0) && !a[63])
                    cc <= { 1'b0, 1'b0, a[79], 1'b0 };       // unnormal / pseudo-NaN / pseudo-infinity
                else if ((a[78:64] == 15'h7FFF) && (a[62:0] == 0))
                    cc <= { 1'b0, 1'b1, a[79], 1'b1 };       // infinity 011 (80387 PRM Table 4-8; 49.8)
                else if (a[78:64] == 15'h7FFF)
                    cc <= { 1'b0, 1'b0, a[79], 1'b1 };       // NaN 001
                else if ((a[78:64] == 0) && (a[63:0] == 0))
                    cc <= { 1'b1, 1'b0, a[79], 1'b0 };       // zero (C3C2C0=100)
                else if (a[78:64] == 0)
                    cc <= { 1'b1, 1'b1, a[79], 1'b0 };       // denormal
                else
                    cc <= { 1'b0, 1'b1, a[79], 1'b0 };       // normal
                f_ie <= 1'b0;
            end else if (a_nan || b_nan || a_unsup || b_unsup) begin
                cc   <= 4'b1101;                             // unordered 111
                f_ie <= (a_unsup || b_unsup) || (quiet ? (a_snan || b_snan) : 1'b1);   // oracle v3 (A)
"""


def main():
    src, dst = sys.argv[1], sys.argv[2]
    if os.path.abspath(src) == os.path.abspath(dst):
        sys.exit("source and destination must differ")
    # 1. the DE oracle of 49.6 (pre-v2 + fixes + multiply DE)
    r = subprocess.run([sys.executable, os.path.join(HERE, "make_oracle_de.py"), src, dst])
    if r.returncode:
        sys.exit("make_oracle_de.py failed")
    p = os.path.join(dst, "fpu80487.v")
    # 2. the v3 rules
    rep(p, """    wire mul_finite = !sp_nan && !sp_a_inf && !sp_b_inf;      // the operand stage is reached
""", WIRES)
    rep(p, MEMSPEC_OLD, MEMSPEC_NEW)
    rep(p, NORMRD_OLD, NORMRD_NEW)
    rep(p, DIV_OLD, DIV_NEW)
    rep(p, ADD_PARK_OLD, ADD_PARK_NEW)
    rep(p, MOD_OLD, MOD_NEW)
    rep(p, CMP2_OLD, CMP2_NEW)
    rep(p, DCCR_OLD, DCCR_NEW)
    rep(p, CONSBIN_OLD, CONSBIN_NEW)
    rep(p, CMPISOP_OLD, CMPISOP_NEW)
    rep(p, CMPISOP2_OLD, CMPISOP2_NEW)
    rep(p, D9D1_OLD, D9D1_NEW)
    rep(p, D9E_OLD, D9E_NEW)
    rep(p, MODC_OLD, MODC_NEW)
    rep(p, SQRT_OLD, SQRT_NEW)
    rep(p, CASE_END_OLD, CASE_END_NEW)
    rep(p, PARK_OLD, PARK_NEW)
    rep(p, FLAGS_OLD, FLAGS_NEW)
    rep(p, RES2_OLD, RES2_NEW)
    rep(p, C1_OLD, C1_NEW)
    rep(p, """            use_res2 <= 1'b0;
""", """            use_res2 <= 1'b0;
            mem_spec_r <= 1'b0;
            mem_den_r  <= 1'b0;
""")
    rep(p, DEN_OLD, DEN_NEW)
    # rule H (the owner's decision on FPU_LUT_reduction.md 51.5): the operand
    # conversion is exact at every CW.PC; ORACLE_H=0 builds the old rounding
    # back in for an experiment
    if os.environ.get("ORACLE_H", "1") != "0":
        rep(p, RND_OLD, RND_NEW)
    c = os.path.join(dst, "fpu_cmp.v")
    rep(c, CMP_NAN_OLD, CMP_NAN_NEW)
    rep(c, CMP_BODY_OLD, CMP_BODY_NEW)
    # oracle v3 (J): pseudo-denormal (exp == 0, integer bit set) has effective
    # exponent 1 per Intel 80387 PRM 3.1.7 and Bochs softfloat3e
    rep(c, """    wire mag_gt = (a[78:64] > b[78:64]) ||
                  ((a[78:64] == b[78:64]) && (a[63:0] > b[63:0]));
    // Magnitude Equal: unsigned extended magnitudes of a and b are identical
    wire mag_eq = (a[78:64] == b[78:64]) && (a[63:0] == b[63:0]);
""", """    wire [14:0] a_ee = {a[78:65], a[64] | ((a[78:64] == 15'd0) & a[63])};
    wire [14:0] b_ee = {b[78:65], b[64] | ((b[78:64] == 15'd0) & b[63])};
    wire mag_gt = (a_ee > b_ee) ||
                  ((a_ee == b_ee) && (a[63:0] > b[63:0]));
    // Magnitude Equal: unsigned extended magnitudes of a and b are identical
    wire mag_eq = (a_ee == b_ee) && (a[63:0] == b[63:0]);
""")
    m = os.path.join(dst, "fpu_muldiv.v")
    rep(m, """    wire [16:0] exp_an = a_nn ?
                         ((expa[14:0] == 15'd0) ?
                           (17'd1 - { 10'd0, lzc_a }) :
                           (expa - { 1'b0, lzc_a })) : expa;
    // Normalised Exponent B: operand B working exponent adjusted for the significand normalisation
    wire [16:0] exp_bn = b_nn ?
                         ((expb[14:0] == 15'd0) ?
                           (17'd1 - { 10'd0, lzc_b }) :
                           (expb - { 1'b0, lzc_b })) : expb;
""", """    wire [16:0] exp_an = a_nn ?
                         ((expa[14:0] == 15'd0) ?
                           (17'd1 - { 10'd0, lzc_a }) :
                           (expa - { 1'b0, lzc_a })) :
                         ((expa[14:0] == 15'd0 && siga[63]) ? 17'd1 : expa);
    // Normalised Exponent B: operand B working exponent adjusted for the significand normalisation
    wire [16:0] exp_bn = b_nn ?
                         ((expb[14:0] == 15'd0) ?
                           (17'd1 - { 10'd0, lzc_b }) :
                           (expb - { 1'b0, lzc_b })) :
                         ((expb[14:0] == 15'd0 && sigb[63]) ? 17'd1 : expb);
""")
    a = os.path.join(dst, "fpu_alu.v")
    rep(a, """                                fa    <= { 2'b00, a[78:64] };
                                fb    <= { 2'b00, b[78:64] };
""", """                                fa    <= (a[78:64] == 15'd0 && a[63]) ? 17'd1 : { 2'b00, a[78:64] };
                                fb    <= (b[78:64] == 15'd0 && b[63]) ? 17'd1 : { 2'b00, b[78:64] };
""")
    # oracle v3 (J): u_malu (MUL/DIV/SQRT) takes md_expa/md_expb directly from fpu80487.v
    rep(p, """        .md_expa ({ 2'b00, alu_a[78:64] }), .md_expb ({ 2'b00, alu_b[78:64] }),
""", """        .md_expa ((alu_a[78:64] == 15'd0 && alu_a[63]) ? 17'd1 : { 2'b00, alu_a[78:64] }),
        .md_expb ((alu_b[78:64] == 15'd0 && alu_b[63]) ? 17'd1 : { 2'b00, alu_b[78:64] }),
""")
    print("oracle v3 written to", dst)


if __name__ == "__main__":
    main()
