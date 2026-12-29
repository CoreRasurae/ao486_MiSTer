// ============================================================================
// fpu80487.v - 80487 FPU top level (ao486 integration) - v2, microcoded
//
// Single clock, single copy of the architectural state, frozen port contract.
// This module owns everything architectural (stack, tags, status / control
// words, image registers, result port); the numeric work is done by the
// microcoded core (fpu_core) under control of the microprogram sequencer
// (fpu_seq).
//
// Command flow (cycles):
//   0   accept: !busy & cmd_start & fpu_enable -> latch fop / operand /
//       image registers, busy = 1, fetch the entry word
//   1..n one microinstruction word per cycle (branches without penalty)
//   n+1 done = 1, result / status valid
//   n+2 busy = 0 (the cycle after done)
// A word that names a busy resource in WAIT is held (not executed) until the
// resource is ready, so no word is ever executed twice.
//
// Request/response protocol (unchanged):
//   cmd_start is accepted when !busy; busy stays high until the cycle after
//   the done pulse; result/status/control/tag/fop/ip/dp are valid with done
//   and keep their values until the next command.  Aux port: free-running,
//   combinational read, writes commit while !busy.
//
// Stack: 8 x 80 in three identical distributed-RAM banks (read ports a, b
// and the aux port), one write port shared by the aux port (only while
// idle) and the microcode stack operations.  Tag word: 16-bit register with
// one per-field update per cycle (classify on write, EMPTY on pop/free;
// exchange writes never touch the tags).
//
// Exception bits are raised by the microcode (per-word flag bits
// FIE..FDE, FFLAGS); SW.ES is recomputed in the DONE word from the
// exception accumulators of the current command OR-ed with the unmasked
// bits exactly like the pre-v2 write-back.
// ============================================================================
`timescale 1ns/1ps
`include "fpu_def.v"

module fpu80487 (
    // CPU Clock: ao486 core clock (single clock domain per the frozen contract)
    input  wire        clk,
    // Active-Low Reset: synchronous, clears the command sequencer and the state
    input  wire        rst_n,
    // Floating-Point Unit Enable: MiSTer OSD FPU on/off (0 = FPU absent)
    //   0 = the core is a 486SX without a coprocessor: no command is ever
    //   accepted and the result port (the "coprocessor data bus" the CPU reads
    //   on FSTSW AX / FST / FSTP / FISTP / FNSTCW / FNSTSW) comes out of reset
    //   as all ones - measured behaviour of a real i486SX, whose CPU performs
    //   the ESC memory cycles itself with an all-ones coprocessor bus
    //   (FPU_LUT_reduction.md 53.6, S1)
    input  wire        fpu_enable,
    // Command Start Pulse: one-cycle launch from the CPU, accepted when !busy
    input  wire        cmd_start,
    // Command Floating-Point Opcode: 11-bit {ESC,modrm} operation code
    input  wire [10:0] cmd_fop,
    // Command Operand: raw 80-bit memory operand supplied with the command
    input  wire [79:0] cmd_operand,
    // Command Instruction Pointer: x87 instruction-pointer value for the command
    input  wire [31:0] cmd_ip,
    // Command Data Pointer: x87 data-pointer value for the command
    input  wire [31:0] cmd_dp,
    // Floating-Point Unit Busy: high from command acceptance until the cycle after done
    output wire        busy,
    // Floating-Point Unit Done Pulse: one-cycle pulse when result/state are valid
    output wire        done,
    // Floating-Point Unit Result Port: 80-bit result of the last command
    output wire [79:0] result,
    // Floating-Point Unit Status Word Output: live status word
    output wire [15:0] status_word,
    // Floating-Point Unit Control Word Output: live control word
    output wire [15:0] control_word,
    // Floating-Point Unit Tag Word Output: live tag word
    output wire [15:0] tag_word,
    // Last Opcode Output: image copy of the last command fop
    output wire [10:0] fop_code,
    // Last Instruction Pointer: image copy of the last command instruction pointer
    output wire [31:0] last_ip,
    // Last Data Pointer: image copy of the last command data pointer
    output wire [31:0] last_dp,
    // Unmasked Exception Interrupt: OR of status exception bits not masked by the control word
    output wire        irq,
    // Auxiliary Address: selects an image entry for the auxiliary state port
    input  wire [3:0]  aux_addr,
    // Auxiliary Write Enable: write request for the auxiliary state image
    input  wire        aux_wr,
    // Auxiliary Write Data: 80-bit image value written through the auxiliary port
    input  wire [79:0] aux_wdata,
    // Auxiliary Read Data: combinational 80-bit image value read through the auxiliary port
    output wire [79:0] aux_rdata
);

    `include "fpu_entry.v"      // function [11:0] fpu_entry(fop) - generated

    // =========================================================================
    // architectural state
    // =========================================================================
    (* ramstyle = "mlab, no_rw_check" *) reg [79:0] stk0 [0:7];
    (* ramstyle = "mlab, no_rw_check" *) reg [79:0] stk1 [0:7];
    (* ramstyle = "mlab, no_rw_check" *) reg [79:0] stk2 [0:7];

    // Floating-Point Unit Control Word: rounding/precision control and exception masks
    reg [15:0] cw;
    // Floating-Point Unit Status Word: TOP, condition codes, exception flags, error summary
    reg [15:0] sw;
    // Floating-Point Unit Tag Word: two-bit tag per physical stack register
    reg [15:0] tw;
    // Last Opcode Image: last command fop (FSAVE/FSTENV image)
    reg [10:0] fop_img;
    // Last Instruction Pointer Image: last command instruction pointer
    reg [31:0] ip_r;
    // Last Data Pointer Image: last command data pointer
    reg [31:0] dp_r;
    // Result Port Register: value of the last command on the result port
    reg [79:0] result_r;
    // Floating-Point Unit Busy Register: set at command acceptance, cleared after done
    reg        busy_r;
    // Floating-Point Unit Done Register: one-cycle pulse
    reg        done_r;

    assign busy         = busy_r;
    assign done         = done_r;
    assign result       = result_r;
    assign status_word  = sw;
    assign control_word = cw;
    assign tag_word     = tw;
    assign fop_code     = fop_img;
    assign last_ip      = ip_r;
    assign last_dp      = dp_r;

    // =========================================================================
    // command registers and sequencer
    // =========================================================================
    // Opcode of the Running Command
    reg [10:0] q_fop;
    // Memory Operand Register: raw memory operand of the current command
    reg [79:0] mem_r;
    // Converted Memory Operand: ext80 form of an m32/m64 operand (stack port code 6)
    reg [79:0] memc;
    // Exchange Temporary: second value of an FXCH
    reg [79:0] xtmp;

    // Iterative Unit Busy Flag: the iterative unit is running (declared here:
    // used by the WAIT logic below, driven by the core)
    wire        iu_busy;
    // Sequencer Condition & Branch Decision (driven by the condition logic below)
    wire cond;
    wire do_br;

    // Command Accept: the request is taken in this cycle
    wire accept = ~busy_r & cmd_start & fpu_enable;

    wire [11:0] entry = fpu_entry(cmd_fop);
    wire [143:0] uw;
    wire [11:0] link;
    wire [11:0] link2, link3, link4;           // nested subroutine links
    // Dispatch Index of the Operand Classes (FUC_JDISP)
    wire [3:0]  didx;

    wire        f_wait = uw[`FUC_WAIT];
    wire        f_done = uw[`FUC_DONE];
    wire        f_res  = uw[`FUC_RES];

    // Hold Word: a WAIT resource of the executing word is busy
    wire        hold   = f_wait & iu_busy;
    // Advance: the executing word completes in this cycle
    wire        adv    = busy_r & ~done_r & ~hold;

    fpu_seq u_seq (
        .clk (clk), .rst_n (rst_n), .adv (adv), .start (accept),
        .entry (entry), .do_br (do_br), .didx (didx), .uw (uw), .link (link),
        .link2 (link2), .link3 (link3), .link4 (link4)
    );

    // ---------------------------------------------------------------- fields
    wire [15:0] f_imm   = uw[`FUC_IMM];
    wire [2:0]  f_stka  = uw[`FUC_STKA];
    wire [2:0]  f_stkb  = uw[`FUC_STKB];
    wire [4:0]  f_fx    = uw[`FUC_FX];
    wire [6:0]  f_bcond = uw[`FUC_BCOND];
    wire [4:0]  f_wdsel = uw[`FUC_WDSEL];
    wire [5:0]  f_cls   = uw[`FUC_CLS];
    wire        f_fl    = uw[`FUC_FL];

    // ---------------------------------------------------------------- core status
    // core flags: zn / sn / cn = zero, sign, carry / no borrow of the ALU
    // result of the executing word (the late conditions); zr / sr / cr = the
    // registered flags; JAM, sticky accumulator, all-zero (LZC == 68),
    // round-increment decision, inexact frame, loop counter non-zero
    wire        zn, sn, cn, zr, sr, cr;
    wire        fjam, fstk, flz0, frup, fany, floop;
    wire        ftinyb;                // WRF[B] <= 0 as a working exponent (BC_TINYB)
    wire        iu_rz;                 // iterative unit remainder == 0
    wire [2:0]  iu_qcc;                // iterative unit quotient bits [2:0]
    wire [7:0]  sfr;                   // sign flags
    wire [79:0] wdata;                 // stack write data
    wire       wda, wdb;               // ... comes from stack port a / b
    wire [1:0] wtag;                   // ... its x87 tag when it does not (core)
    wire [191:0] ofd;                  // operand file read data
    wire        of_we;                 // operand file write strobe
    wire [6:0]  of_wa;                 // operand file write address
    wire [191:0] of_wd;                // operand file write data
    wire [6:0]  of_ra;                 // operand file read address

    // =========================================================================
    // stack read ports (TOP-relative)
    // =========================================================================
    wire [2:0] top = sw[`SW_TOP];

    // Memory-Form Command: modrm.mod != 11 (the second operand is the
    // converted memory operand rather than ST(i))
    wire mem_form = (q_fop[7:6] != 2'b11);

    // Argument of the register forms: ST(i); of the memory forms: the
    // converted memory operand (memc)
    wire       arg_mem = mem_form;
    wire [2:0] arg_idx = q_fop[2:0];

    // Routine Modes (FX_MODE, cleared when a command is accepted):
    // subtract, swap (the ports exchange ST(0) and the argument) and the
    // result destination (0: ST(0), 1: ST(i), 2: ST(i) + pop)
    reg        swapm;
    reg        subm;
    reg        rzfm;    // LOG / EXP family (F2XM1, FYL2X, FYL2XP1): chop delivery (the 80487
                        // truncates these results from its 68-bit internal significand)
    reg [1:0]  dstm;
    // Rounding-Precision Override (FX_MODE IMM[6:5], steps 9/11): 0 = CW.PC,
    // 1 = 24 bits (FST(P) m32), 2 = 53 bits (FST(P) m64), 3 = 64 bits (f128_to_extF80).
    reg [1:0]  pcfm;
    wire [1:0] pc_core = (pcfm == 2'd1) ? 2'b00 : (pcfm == 2'd2) ? 2'b10 : (pcfm == 2'd3) ? 2'b11 : cw[`CW_PC];
    // Result extract of the LOG / EXP transcendental routines (set by FX_MODE
    // IMM[7] at their entry, sticky to the end of the command): the 80487
    // delivers them chopped from a 68-bit internal significand instead of
    // rounding to nearest.  Force RC = RZ in the core's
    // round logic; the microcode rounds to 68 bits beforehand (r68).
    wire [1:0] rc_core = rzfm ? 2'd3 : cw[`CW_RC];
    // Capture Register Swap Mode: only the FX_MODE word captures with the NEW
    // swap mode (it still sees the old port assignment: in a swap routine the
    // argument is on port b); every later word sees swapped ports and
    // captures a <- data-in A, b <- data-in B directly
    wire        swcap = (adv & (f_fx == `FX_MODE)) ? f_imm[1] : 1'b0;

    // Stack port addresses: entries of the address table (TOP + i) for the
    // literal index of the word and for the argument index, selected by the
    // port code and the swap mode in one 16 : 1 multiplexer each  - no index 
    // decoder and adder between the control store and the stack file.
    //
    //   port a: the argument for code 7 and in the swap mode (the routine's
    //           "a" is the argument), else the literal index; the converted
    //           memory operand (code 6, or the argument of a memory form)
    //           replaces the data
    //   port b: the argument for code 7 (ST(0) in the swap mode), else the
    //           literal index; the converted memory operand likewise
    reg [2:0] adr_tab [0:7];              // rewritten when TOP changes (state section)
    wire       amc = (f_stka == 3'd6) || (swapm && arg_mem && (f_stka == 3'd0 || f_stka == 3'd7));
    wire       bmc = (f_stkb == 3'd6) || (f_stkb == 3'd7 && arg_mem && !swapm);
    wire       a_arg_sel = (f_stka == 3'd7) || swapm;
    wire [2:0] a_adr = a_arg_sel ? adr_tab[arg_idx] : adr_tab[f_stka[2:0]];
    wire [2:0] b_adr = (f_stkb == 3'd7) ? (swapm ? adr_tab[3'd0] : adr_tab[arg_idx])
                                        : adr_tab[f_stkb[2:0]];
    wire [79:0] sta = amc ? memc : stk0[a_adr];
    wire [79:0] stb = bmc ? memc : stk1[b_adr];

    // =========================================================================
    // operand classes, comparator, compare / FXAM engines
    // =========================================================================
    function [2:0] classify80;
        // Value Classification: 80-bit operand -> operand class (value only)
        input [79:0] v;
        begin
            if (v[78:64] == 15'h7FFF)
                classify80 = (v[63] && (v[62:0] != 0)) ?
                             (v[62] ? `CLS_QNAN : `CLS_SNAN) : `CLS_INF;
            else if (v[78:64] == 15'd0)
                classify80 = (v[63:0] == 64'd0) ? `CLS_ZERO : `CLS_DEN;
            else
                classify80 = v[63] ? `CLS_NORM : `CLS_UNN;
        end
    endfunction

    // Tag of Port a / b Register (the converted memory operand is VALID)
    wire [1:0] tag_a = amc ? `TAG_VALID : tw[{a_adr, 1'b0} +: 2];
    wire [1:0] tag_b = bmc ? `TAG_VALID : tw[{b_adr, 1'b0} +: 2];
    wire [2:0] cls_a = classify80(sta);
    wire [2:0] cls_b = classify80(stb);

    // Operand-Class Test Selected Class: class of the selected port
    // Operand-Class Test Code: class code of the test
    wire [2:0] cls_code = f_cls[4:2];
    // Operand-Class Test Selected Class: class of the selected port
    wire [2:0] cls_sel = f_cls[5] ? cls_b : cls_a;
    wire cls_eq = (cls_sel == cls_code);
    wire cls_true = (f_cls[1:0] == `CLT_EQ) ? cls_eq :
                     (f_cls[1:0] == `CLT_GE) ? (cls_sel >= cls_code) :
                     (f_cls[1:0] == `CLT_LT) ? (cls_sel <  cls_code) :
                                               (cls_sel == `CLS_SNAN) || (cls_sel == `CLS_QNAN);

    // Dispatch Index of the Operand Classes: priority order of the Bochs x87
    // softfloat (the golden model) - unsupported (a, b) first, then NaN
    // (a, b), infinity (a, b), zero (a, b), then the denormals that need
    // normalisation (exponent field 0 without the integer bit; a
    // pseudo-denormal is a plain operand of the direct paths).  An
    // unsupported encoding - exponent field non-zero without the integer
    // bit: unnormal, pseudo-NaN, pseudo-infinity - is an invalid operand of
    // every operation that consumes operands (486 book; extF80_isUnsupported
    // is checked before the NaN handling of every operation): the routines
    // answer the DIDX_UNSA / UNSB slots with IE + the QNaN indefinite.
    wire a_nan = (cls_a == `CLS_SNAN) || (cls_a == `CLS_QNAN);
    wire b_nan = (cls_b == `CLS_SNAN) || (cls_b == `CLS_QNAN);
    wire a_uns = (cls_a == `CLS_UNN) || ((cls_a == `CLS_INF) && !sta[63]);
    wire b_uns = (cls_b == `CLS_UNN) || ((cls_b == `CLS_INF) && !stb[63]);
    wire a_dnn = (cls_a == `CLS_DEN) && !sta[63];
    wire b_dnn = (cls_b == `CLS_DEN) && !stb[63];
    assign didx = a_uns               ? `DIDX_UNSA :
                  b_uns               ? `DIDX_UNSB :
                  a_nan               ? `DIDX_NANA :
                  b_nan               ? `DIDX_NANB :
                  (cls_a == `CLS_INF) ? `DIDX_INFA :
                  (cls_b == `CLS_INF) ? `DIDX_INFB :
                  (cls_a == `CLS_ZERO) ? `DIDX_ZERA :
                  (cls_b == `CLS_ZERO) ? `DIDX_ZERB :
                  (a_dnn & b_dnn)     ? `DIDX_DNAB :
                  a_dnn               ? `DIDX_DNA :
                  b_dnn               ? `DIDX_DNB : `DIDX_NONE;

    // 80-bit magnitude comparator (exponent field, then significand); the
    // compare engine can select +0.0 as its second operand (FTST).
    // Effective exponent treats pseudo-denormals (exp == 0, integer bit set) as
    // exponent 1 per Intel 80387 PRM 3.1.7 / Bochs extF80_compare.cc.
    wire [79:0] cmpb    = f_imm[9] ? 80'd0 : stb;
    wire [14:0] sta_ee  = {sta[78:65],  sta[64]  | ((sta[78:64]  == 15'd0) & sta[63])};
    wire [14:0] stb_ee  = {stb[78:65],  stb[64]  | ((stb[78:64]  == 15'd0) & stb[63])};
    wire [14:0] cmpb_ee = {cmpb[78:65], cmpb[64] | ((cmpb[78:64] == 15'd0) & cmpb[63])};
    wire        c_gt    = (sta_ee > cmpb_ee) ||
                          ((sta_ee == cmpb_ee) && (sta[63:0] > cmpb[63:0]));
    wire        c_eqm   = (sta_ee == cmpb_ee) && (sta[63:0] == cmpb[63:0]);
    wire c_a_nan  = (sta[78:64] == 15'h7FFF) && sta[63] && (sta[62:0] != 0);
    wire c_b_nan  = (cmpb[78:64] == 15'h7FFF) && cmpb[63] && (cmpb[62:0] != 0);
    wire c_a_snan = c_a_nan && !sta[62];
    wire c_b_snan = c_b_nan && !cmpb[62];
    wire c_a_zer  = (sta[78:64] == 0) && (sta[63:0] == 0);
    wire c_b_zer  = (cmpb[78:64] == 0) && (cmpb[63:0] == 0);
    // unsupported encodings (exponent field non-zero without the integer
    // bit) are reported like signalling NaNs: unordered + IE, FUCOM included
    // (extF80_class; 49.8)
    wire c_a_uns  = (sta[78:64] != 15'd0) && !sta[63];
    wire c_b_uns  = (cmpb[78:64] != 15'd0) && !cmpb[63];

    // Compare Engine Codes: {C3,C2,C1,C0} of the compare engine
    reg [3:0] cmp_cc;
    // Compare Engine Invalid: invalid-operation flag of the compare engine
    reg       cmp_ie;
    always @* begin
        cmp_ie = 1'b0;
        cmp_cc = 4'b0000;
        if (c_a_nan || c_b_nan || c_a_uns || c_b_uns) begin
            cmp_cc = 4'b1101;                                   // unordered
            cmp_ie = f_imm[8] ? (c_a_snan || c_b_snan || c_a_uns || c_b_uns) : 1'b1;  // quiet / loud
        end else if (c_eqm && ((sta[79] == cmpb[79]) || (c_a_zer && c_b_zer)))
            cmp_cc = 4'b1000;                                   // equal
        else if (sta[79] != cmpb[79])
            cmp_cc = sta[79] ? 4'b0001 : 4'b0000;               // negative < positive
        else if (sta[79])
            cmp_cc = c_gt ? 4'b0001 : 4'b0000;                  // both negative
        else
            cmp_cc = c_gt ? 4'b0000 : 4'b0001;                  // both positive
    end

    // FXAM Codes: {C3,C2,C1,C0} classification of stack port a - the 80387
    // manual Table 4-8 (= the 486 book table): C1 = sign of ST(0); every
    // unsupported form (exponent field non-zero without the integer bit) is
    // an "unnormal" (000), NaN 001, normal 010, infinity 011, zero 100,
    // denormal 110 
    reg [3:0] fxam_cc;
    always @* begin
        if ((sta[78:64] != 15'd0) && !sta[63])
            fxam_cc = {1'b0, 1'b0, sta[79], 1'b0};              // unnormal, pseudo-NaN, pseudo-infinity
        else if ((sta[78:64] == 15'h7FFF) && (sta[62:0] == 0))
            fxam_cc = {1'b0, 1'b1, sta[79], 1'b1};              // infinity (the integer bit is set here)
        else if (sta[78:64] == 15'h7FFF)
            fxam_cc = {1'b0, 1'b0, sta[79], 1'b1};              // NaN
        else if ((sta[78:64] == 0) && (sta[63:0] == 0))
            fxam_cc = {1'b1, 1'b0, sta[79], 1'b0};              // zero
        else if (sta[78:64] == 0)
            fxam_cc = {1'b1, 1'b1, sta[79], 1'b0};              // denormal
        else
            fxam_cc = {1'b0, 1'b1, sta[79], 1'b0};              // normal
    end

    // Condition-Code Source Select: IMM[7:4] of the word (FX_CC, WD_CC)
    wire [3:0]  cc_src = f_imm[7:4];
    // the compare engine reports the invalid operation with the codes word
    wire        cmp_inv  = adv & (f_fx == `FX_CC) & (cc_src == `CCSRC_CMP) & cmp_ie;
    // The compare-engine codes clear C1 (only the stack-fault path sets it);
    // FXAM delivers C1 = sign of ST(0) (486 book, 49.8)
    wire        cc_c1clr = adv & (f_fx == `FX_CC) & (cc_src == `CCSRC_CMP);
    // Iterative unit quotient bits [2:0] (IMM[0] = 1: q + 1 for FPREM1 adjust);
    // 80387 PRM Table 4-4: C3 = Q1, C2 = 0, C1 = Q0, C0 = Q2.
    wire [2:0]  iu_q3 = f_imm[0] ? (iu_qcc + 3'd1) : iu_qcc;
    // Codes of the Selected CC Source
    wire [3:0]  cc_val = (cc_src == `CCSRC_CMP)  ? cmp_cc :
                          (cc_src == `CCSRC_FXAM) ? fxam_cc :
                          (cc_src == `CCSRC_IU)   ? {iu_q3[1], 1'b0, iu_q3[0], iu_q3[2]} :
                          (cc_src == `CCSRC_SF)   ? sfr[3:0] :
                                                    f_imm[3:0];

    // =========================================================================
    // memory operand classes
    // =========================================================================
    wire m32_spec = (mem_r[30:23] == 8'hFF);
    wire m32_den  = (mem_r[30:23] == 8'd0) && (mem_r[22:0] != 23'd0);
    wire m64_spec = (mem_r[62:52] == 11'h7FF);
    wire m64_den  = (mem_r[62:52] == 11'd0) && (mem_r[51:0] != 52'd0);
    wire m32_inf  = m32_spec && (mem_r[22:0] == 23'd0);
    wire m64_inf  = m64_spec && (mem_r[51:0] == 52'd0);

    // Denormal source operand of a stack port (exponent field 0 with a
    // non-zero significand, pseudo-denormals included - the DE rule D23).
    // A memory operand counts by its raw m32 / m64 encoding: the converted
    // operand (memc) is normalised and carries the class NORM - on whichever
    // port it appears (port b in the add / multiply routines, port a in the
    // swap-mode routines: the FSUBR family).
    wire        mem_den = (q_fop[10:8] == 3'd0) ? m32_den : (q_fop[10:8] == 3'd4) ? m64_den : 1'b0;
    wire        a_den   = (arg_mem && amc) ? mem_den : (cls_a == `CLS_DEN);
    wire        b_den   = (arg_mem && bmc) ? mem_den : (cls_b == `CLS_DEN);

    // Memory Operand Sign Bit: bit 31, or bit 63 of an m64 real operand (DC / DD)
    wire mem_is64 = (q_fop[10:8] == 3'd4) || (q_fop[10:8] == 3'd5);
    wire mem_sign = mem_is64 ? mem_r[63] : mem_r[31];

    // =========================================================================
    // core
    // =========================================================================
    fpu_core u_core (
        .clk (clk), .rst_n (rst_n), .adv (adv), .uw (uw),
        .sta (sta), .stb (stb), .xtmp (xtmp), .mem (mem_r),
        .ofd (ofd), .rc (rc_core), .pc (pc_core), .um (cw[`CW_UM]), .subm (subm), .swcap (swcap), .q_fop (q_fop),
        .memsign (mem_sign), .cc (cc_val),
        .cond (cond),
        .zn (zn), .sn (sn), .cn (cn), .zr (zr), .sr (sr), .cr (cr), .ftinyb (ftinyb),
        .fjam (fjam), .fstk (fstk), .flz0 (flz0),
        .frup (frup), .fany (fany), .floop (floop),
        .iu_busy (iu_busy), .iu_rz (iu_rz), .iu_qcc (iu_qcc),
        .wdata (wdata), .wda (wda), .wdb (wdb), .wtag (wtag), .sf (sfr),
        .of_we (of_we), .of_wa (of_wa), .of_wd (of_wd), .of_ra (of_ra)
    );

    fpu_opfile u_opfile (
        .clk (clk),
        .raddr (of_ra), .we (of_we), .waddr (of_wa), .wdata (of_wd),
        .rdata (ofd)
    );

    // ---------------------------------------------------------------- conditions
    // Condition codes 1..15 are the late conditions: the ALU result of the
    // executing word (zn / sn / cn, i.e. with FL) or the round bits of its A
    // operand.  They get their own small multiplexer, so that the path from
    // the flags to the next address is a few logic levels (the microprogram
    // branch loop: control store -> register file / capture register -> ALU ->
    // flags -> condition -> control store address has to fit the clock
    // period; the ALU operands are registers only in the core, so this loop
    // never starts in the stack file).  Every other
    // condition is a function of registers, control-word bits or operand bits
    // and is selected early.  With FL = 0 the late codes see the registered
    // flags, like every other condition.  BC_Z / BC_NZ / BC_ZS always do: the
    // zero flag of the ALU result sits behind a second carry chain, and the
    // loop would not close through it - no routine needs a same-word zero
    // test (the assembler rejects it; test in the next word).  BC_NEGM /
    // BC_FIX / BC_CARRY use
    // the effective-subtraction flag SF[7] (taken one word before with
    // SFOP_EFFSUB), BC_EFFSUB / BC_NEFFSUB the live operand sign bits.
    wire [1:0] rc = cw[`CW_RC];
    wire [1:0] pc = cw[`CW_PC];
    wire       effsub   = sta[79] ^ stb[79] ^ subm;    // live (operand bits)
    wire       effsub_f = sfr[7];                     // the flag taken one word before
    // hardwired exponent comparator of the stack ports (early; pseudo-denormals -> exp 1)
    wire       e_lt   = (sta_ee < stb_ee);

    // Shannon expansion of cond and do_br on the two carry-chain outputs (sn, cn)
    // (T16): all four cofactors depend on early signals only (computed in parallel
    // with the 68-bit adder), so (sn, cn) pass through a single LUT6 to do_br and
    // a single LUT5 to the control-store address instead of 6 LUT levels in series.
    function cond_sc;
        input [3:0] code;
        input       s, c, ef, base;
        begin
            case (code)
                4'd3:    cond_sc = s;                 // BC_S
                4'd4:    cond_sc = ~s;                // BC_NS
                4'd5:    cond_sc = c;                 // BC_C
                4'd6:    cond_sc = ~c;                // BC_NC
                4'd12:   cond_sc = c | ~s;            // BC_ADJ
                4'd13:   cond_sc = ef & ~c;           // BC_NEGM
                4'd14:   cond_sc = ~s | (~ef & c);    // BC_FIX
                4'd15:   cond_sc = ~ef & c;           // BC_CARRY
                default: cond_sc = base;              // Z/NZ/ZS (registered), RUP/ANY (early)
            endcase
        end
    endfunction

    // The condition multiplexer split by the timing class of its sources.
    // The codes fed by the operands of the executing word - the
    // stack ports (class, integer bit, exponent, effective subtraction, the
    // compare dispatch index), the WRF read ports (round bits, working
    // exponent), the live tag compare - are late: the stack file is read
    // with the microword's port select and the operand class is derived from
    // that read every cycle.  They form the AND-OR below over a one-hot
    // decode of the condition code, so a late signal passes three LUT levels
    // on the way to fcond and do_br; everything else is a function of
    // registers, the control word, the command decode or the memory operand
    // register and comes from the early tree.
    reg cond_e;
    always @* begin
        case (f_bcond)
            `BC_ALWAYS:     cond_e = 1'b1;
            `BC_Z:          cond_e = zr;
            `BC_NZ:         cond_e = ~zr;
            `BC_S:          cond_e = sr;
            `BC_NS:         cond_e = ~sr;
            `BC_C:          cond_e = cr;
            `BC_NC:         cond_e = ~cr;
            `BC_ZS:         cond_e = zr | sr;
            `BC_ADJ:        cond_e = cr | ~sr;
            `BC_NEGM:       cond_e = effsub_f & ~cr;
            `BC_FIX:        cond_e = ~sr | (~effsub_f & cr);
            `BC_CARRY:      cond_e = ~effsub_f & cr;
            `BC_JAM:        cond_e = fjam;
            `BC_NJAM:       cond_e = ~fjam;
            `BC_STK:        cond_e = fstk;
            `BC_NSTK:       cond_e = ~fstk;
            `BC_LZ0:        cond_e = flz0;
            `BC_NLZ0:       cond_e = ~flz0;
            `BC_RN:         cond_e = (rc == `RC_RN);
            `BC_RD:         cond_e = (rc == `RC_RD);
            `BC_RU:         cond_e = (rc == `RC_RU);
            `BC_RZ:         cond_e = (rc == `RC_RZ);
            `BC_PC24:       cond_e = (pc == 2'b00);
            `BC_PC53:       cond_e = (pc == 2'b10);
            `BC_PC64:       cond_e = (pc == 2'b11);
            `BC_UM:         cond_e = ~cw[`CW_UM];
            `BC_OM:         cond_e = ~cw[`CW_OM];
            `BC_PM:         cond_e = ~cw[`CW_PM];
            `BC_IM:         cond_e = ~cw[`CW_IM];
            `BC_DM:         cond_e = ~cw[`CW_DM];
            `BC_ZM:         cond_e = ~cw[`CW_ZM];
            `BC_IURZ:       cond_e = iu_rz;
            `BC_NIURZ:      cond_e = ~iu_rz;
            `BC_SF:         cond_e = sfr[f_imm[2:0]];
            `BC_NSF:        cond_e = ~sfr[f_imm[2:0]];
            `BC_IUBUSY:     cond_e = iu_busy;
            `BC_M32FAST:    cond_e = ~m32_spec & ~m32_den;
            `BC_M32SPEC:    cond_e = m32_spec;
            `BC_M32DEN:     cond_e = m32_den;
            `BC_M64FAST:    cond_e = ~m64_spec & ~m64_den;
            `BC_M64SPEC:    cond_e = m64_spec;
            `BC_M64DEN:     cond_e = m64_den;
            `BC_MEMSIGN:    cond_e = mem_sign;
            `BC_NMEMSIGN:   cond_e = ~mem_sign;
            `BC_M32SNAN:    cond_e = m32_spec && !mem_r[22] && (mem_r[22:0] != 0);
            `BC_M64SNAN:    cond_e = m64_spec && !mem_r[51] && (mem_r[51:0] != 0);
            `BC_M32INF:     cond_e = m32_inf;
            `BC_M64INF:     cond_e = m64_inf;
            `BC_UFLM:       cond_e = sfr[2] & cw[`CW_UM];
            default: cond_e = 1'b0;
        endcase
    end
    // The operand-derived conditions as an AND-OR over a one-hot decode
    // of the condition code (two 1-of-n decoders, one LUT level from the
    // microword): a late signal passes the term LUT and two OR levels - the
    // case statement above the default is five levels deep as synthesized.
    // For every other code the terms are zero and the early tree comes through.
    (* keep = "true" *) wire [15:0] bc_lo = 16'h0001 << f_bcond[3:0];
    (* keep = "true" *) wire [7:0]  bc_hi = 8'h01 << f_bcond[6:4];
    wire cond_early_or = cond_e
        | (bc_lo[7] & bc_hi[0] & (frup))
        | (bc_lo[8] & bc_hi[0] & (~frup))
        | (bc_lo[9] & bc_hi[0] & (fany))
        | (bc_lo[10] & bc_hi[0] & (~fany))
        | (bc_lo[3] & bc_hi[2] & (cls_true))
        | (bc_lo[4] & bc_hi[2] & (~cls_true))
        | (bc_lo[5] & bc_hi[2] & (c_gt))
        | (bc_lo[6] & bc_hi[2] & (c_eqm))
        | (bc_lo[8] & bc_hi[3] & (sta[63]))
        | (bc_lo[9] & bc_hi[3] & (stb[63]))
        | (bc_lo[10] & bc_hi[3] & (~sta[63]))
        | (bc_lo[11] & bc_hi[3] & (~stb[63]))
        | (bc_lo[12] & bc_hi[3] & ((tag_a == `TAG_EMPTY)))
        | (bc_lo[13] & bc_hi[3] & ((tag_b == `TAG_EMPTY)))
        | (bc_lo[14] & bc_hi[3] & (effsub))
        | (bc_lo[15] & bc_hi[3] & (~effsub))
        | (bc_lo[0] & bc_hi[4] & ((didx == `DIDX_NONE)))
        | (bc_lo[3] & bc_hi[4] & ((didx != `DIDX_NONE)))
        | (bc_lo[6] & bc_hi[4] & (e_lt))
        | (bc_lo[7] & bc_hi[4] & (~e_lt))
        | (bc_lo[8] & bc_hi[4] & (ftinyb))
        | (bc_lo[9] & bc_hi[4] & (~ftinyb))
        | (bc_lo[10] & bc_hi[4] & (a_den | b_den))
        | (bc_lo[11] & bc_hi[4] & (~a_nan & ~b_nan & ~a_uns & ~b_uns & (a_den | b_den)))
        | (bc_lo[12] & bc_hi[4] & (a_uns))
        | (bc_lo[13] & bc_hi[4] & ((sta[78:64] == 15'h7FFF)))
        ;
    wire cond_early = cond_early_or;
    // the late conditions are selected by a word with FL
    wire cond_late_sel = f_fl & (f_bcond[6:4] == 3'd0) & (f_bcond[3:0] != 4'd0);
    wire c00 = cond_late_sel ? cond_sc(f_bcond[3:0], 1'b0, 1'b0, effsub_f, cond_early) : cond_early;
    wire c01 = cond_late_sel ? cond_sc(f_bcond[3:0], 1'b0, 1'b1, effsub_f, cond_early) : cond_early;
    wire c10 = cond_late_sel ? cond_sc(f_bcond[3:0], 1'b1, 1'b0, effsub_f, cond_early) : cond_early;
    wire c11 = cond_late_sel ? cond_sc(f_bcond[3:0], 1'b1, 1'b1, effsub_f, cond_early) : cond_early;
    (* keep = "true" *) wire br00 = uw[`FUC_BREN] & c00;
    (* keep = "true" *) wire br01 = uw[`FUC_BREN] & c01;
    (* keep = "true" *) wire br10 = uw[`FUC_BREN] & c10;
    (* keep = "true" *) wire br11 = uw[`FUC_BREN] & c11;
    assign cond  = sn ? (cn ? c11 : c10) : (cn ? c01 : c00);
    assign do_br = sn ? (cn ? br11 : br10) : (cn ? br01 : br00);

    // =========================================================================
    // microcode side effects
    // =========================================================================
    // Stack Write Index: TOP-relative register written by the stack operations
    wire [2:0] wr_idx = f_imm[3] ? q_fop[2:0] : f_imm[2:0];

    wire fx_stkwr = adv & (f_fx == `FX_STKWR);
    wire fx_push  = adv & (f_fx == `FX_PUSH);
    wire fx_xch1  = adv & (f_fx == `FX_XCH1);
    wire fx_xch2  = adv & (f_fx == `FX_XCH2);
    wire fx_pop   = adv & (f_fx == `FX_POP);
    wire fx_pop2  = adv & (f_fx == `FX_POP2);
    wire fx_free  = adv & (f_fx == `FX_FREE);
    wire fx_init  = adv & (f_fx == `FX_INIT);
    wire fx_clex  = adv & (f_fx == `FX_CLEX);
    wire fx_cc    = adv & (f_fx == `FX_CC);
    wire fx_sf    = adv & (f_fx == `FX_STACKFAULT);
    wire fx_memc  = adv & (f_fx == `FX_MEMC);
    wire fx_mode  = adv & (f_fx == `FX_MODE);
    wire fx_end   = adv & (f_fx == `FX_END);          // routine end: write the result, done

    // exception accumulators of the current command (declared before use)
    reg  fl_ie, fl_de, fl_ze, fl_oe, fl_ue, fl_pe, fl_sf;

    // Exception Flags of the Word: FIE .. FDE set a status bit when the word's
    // condition is true (BCOND = 0: always).  Uses cond_early (never the live
    // ALU carry-chain outputs sn / cn; assembler enforces no late fcond with FL)
    // so exception suppression never adds a path from the 68-bit adder into
    // stack WE, tag word, or TOP.
    wire        fcond   = uw[`FUC_FALL] | (f_bcond == 7'd0) | cond_early;
    wire        fflags  = adv & fcond & uw[`FUC_FFLAGS];
    // no UE when the denormalised result was all ones and rounded up to the
    // smallest normal (tininess-after-rounding boundary)
    wire        ue_sup  = ~sfr[4] & sfr[5] & sfr[3];
    wire        fl_sf_x = adv & (f_fx == `FX_STACKFAULT);
    // Every exception flag of the word is  fcond & k  with k a function of
    // early signals only - the microword, the control word, the flag and SF
    // registers.  r is the unmasked part the accumulated flags contribute, 
    // c the unmasked invalid-operation condition of a compare of
    // the word: fcond and c_ie are the only late inputs of the stack control.
    wire        r_ie = (fl_ie | fl_sf_x) & ~cw[`CW_IM];
    wire        r_de = fl_de & ~cw[`CW_DM];
    wire        r_ze = fl_ze & ~cw[`CW_ZM];
    wire        r_oe = fl_oe & ~cw[`CW_OM];
    wire        r_ue = fl_ue & ~cw[`CW_UM];
    wire        c_ie = cmp_inv & ~cw[`CW_IM];
    wire        kf_ie = adv & uw[`FUC_FIE];
    wire        kf_de = adv & uw[`FUC_FDE];
    wire        kf_ze = adv & uw[`FUC_FZE];
    // the same with the exception unmasked (the stack-mutation suppression)
    wire        k_ie = kf_ie & ~cw[`CW_IM];
    wire        k_de = kf_de & ~cw[`CW_DM];
    wire        k_ze = kf_ze & ~cw[`CW_ZM];
    // Unmasked DE suppresses later OE / UE / PE (80387 PRM 3.2.4 / Bochs ferr.cc);
    // unmasked UM raises UE for every tiny result even when exact.
    wire        nd_de   = ~r_de & ~k_de;
    wire        kf_oe = adv & uw[`FUC_FOE] & nd_de;
    wire        kf_ue = adv & nd_de & (uw[`FUC_FUE] |
                     (uw[`FUC_FFLAGS] & sfr[2] & ~ue_sup & (sfr[1] | ~cw[`CW_UM])));
    wire        kf_pe = adv & nd_de & (uw[`FUC_FPE] | (uw[`FUC_FFLAGS] & sfr[1]));
    wire        k_oe = kf_oe & ~cw[`CW_OM];
    wire        k_ue = kf_ue & ~cw[`CW_UM];
    wire        flag_ie = fcond & kf_ie;
    wire        flag_de = fcond & kf_de;
    wire        flag_ze = fcond & kf_ze;
    wire        flag_oe = fcond & kf_oe;
    wire        flag_ue = fcond & kf_ue;
    wire        flag_pe = fcond & kf_pe;

    // Next values of command accumulators (executing word counts)
    wire fl_ie_n = fl_ie | fl_sf_x | cmp_inv | flag_ie;
    wire fl_de_n = fl_de | flag_de;
    wire fl_ze_n = fl_ze | flag_ze;
    wire fl_oe_n = fl_oe | flag_oe;
    wire fl_ue_n = fl_ue | flag_ue;
    wire fl_pe_n = fl_pe | flag_pe;
    wire fl_sf_n = fl_sf | fl_sf_x;

    // Unmasked-exception suppression of architectural stack mutations
    // (80387 PRM 3.2.2-3.2.6 / Bochs ferr.cc):
    //   arithmetic / math / compare pop / FXTRACT : unmasked IE / ZE / DE
    //   loads (FLD m32/m64)                       : unmasked IE only (SDM FLD)
    //   memory stores (FSTP / FISTP)              : unmasked IE / DE / OE / UE
    // An unmasked exception of the word is  r | c_ie | (fcond & k)  for the
    // flag set of the operation, so a qualified operation is
    //     X & ~supp  =  ~c_ie & ((X & ~r & ~k) | ((X & ~r) & ~fcond)) :
    // the e (unconditional) and p (pending on the word's condition) parts
    // are early, and the late inputs reach the write enable, the write
    // address and TOP through one LUT.
    wire        unm_ie     = r_ie | c_ie | (fcond & k_ie);
    wire        unm_ze     = r_ze | (fcond & k_ze);
    wire        unm_de     = r_de | (fcond & k_de);
    wire        unm_oe     = r_oe | (fcond & k_oe);
    wire        unm_ue     = r_ue | (fcond & k_ue);
    wire        supp_arith = unm_ie | unm_ze | unm_de;
    wire        supp_load  = unm_ie;
    wire        supp_store = unm_ie | unm_de | unm_oe | unm_ue;
    wire        r_ar = r_ie | r_ze | r_de;
    wire        k_ar = k_ie | k_ze | k_de;
    wire        r_st = r_ie | r_de | r_oe | r_ue;
    wire        k_st = k_ie | k_de | k_oe | k_ue;
    wire        fx_stend   = adv & (f_fx == `FX_STEND);
    wire        fx_push_ar0 = adv & (f_fx == `FX_PUSHA);
    wire        st_d2 = (dstm == 2'd2);
    wire        pusha_e = fx_push_ar0 & ~r_ar & ~k_ar,  pusha_p = fx_push_ar0 & ~r_ar;
    wire        pushl_e = fx_push & ~r_ie & ~k_ie,      pushl_p = fx_push & ~r_ie;
    wire        stkwr_e = fx_stkwr & ~r_ar & ~k_ar,     stkwr_p = fx_stkwr & ~r_ar;
    wire        end_e   = fx_end & ~r_ar & ~k_ar,       end_p   = fx_end & ~r_ar;
    wire        pop_e   = fx_pop & ~r_ar & ~k_ar,       pop_p   = fx_pop & ~r_ar;
    wire        pop2_e  = fx_pop2 & ~r_ar & ~k_ar,      pop2_p  = fx_pop2 & ~r_ar;
    wire        stpop_e = fx_stend & st_d2 & ~r_st & ~k_st;
    wire        stpop_p = fx_stend & st_d2 & ~r_st;
    wire        nc_ie   = ~c_ie;
    // the qualified stack operations (FX_PUSH: a load push, FX_PUSHA: a push of
    // an arithmetic routine; FX_STKWR / FX_END write a stack register)
    wire        fx_push_q  = nc_ie & ((pushl_e | pusha_e) | ((pushl_p | pusha_p) & ~fcond));
    wire        fx_end_q   = nc_ie & (end_e | (end_p & ~fcond));
    // the pops seen by TOP and by the tag word (a routine end with pop
    // included: the destination mode "ST(i) + pop")
    wire        top_pop    = nc_ie & ((pop_e | (end_e & st_d2) | stpop_e) |
                                      ((pop_p | (end_p & st_d2) | stpop_p) & ~fcond));
    wire        top_pop2   = nc_ie & (pop2_e | (pop2_p & ~fcond));
    // The C bits of a suppressed operation are not written - except by a
    // compare, whose C bits are the result even when it raises IE
    wire        cc_nc  = (cc_src != `CCSRC_CMP);
    wire        cc_upd = ~(c_ie & cc_nc) & (((fx_cc & ~(r_ar & cc_nc)) & ~(k_ar & cc_nc)) |
                                            ((fx_cc & ~(r_ar & cc_nc)) & ~fcond));

    // Auxiliary Write Enable Qualified: aux_wr qualified by ~busy and fpu_enable
    wire aux_we = aux_wr & ~busy_r & fpu_enable;
    // Auxiliary Stack Write: aux write of a stack register (addresses 0..7)
    wire aux_we_st = aux_we & ~aux_addr[3];
    // Auxiliary Tag Word Write: aux write of the tag word (address 10)
    wire aux_tw_we = aux_we & (aux_addr == 4'd10);

    // Stack Write Enable: aux register write or a microcode stack operation
    wire        st_wr_tag = aux_we_st | (nc_ie & ((stkwr_e | pushl_e | pusha_e | end_e) |
                                                  ((stkwr_p | pushl_p | pusha_p | end_p) & ~fcond)));
    wire        st_we     = st_wr_tag | fx_xch1 | fx_xch2;
    // Stack Write Address: 3-bit physical index
    // (TOP + i comes from the registered address table adr_tab[i] = TOP + i,
    // no adder in front of the stack file or the tag word)
    wire [2:0]  st_wa = aux_we_st ? aux_addr[2:0] :
                        fx_push_q ? adr_tab[3'd7] :
                        fx_xch2   ? top :
                        fx_end_q  ? (dstm != 2'd0 ? adr_tab[q_fop[2:0]] : top) : adr_tab[wr_idx];
    // Stack Write Data: FX_XCH1 selects WD_STA (ST(0)) and FX_XCH2 selects
    // WD_XTMP through wdata, avoiding extra stack read ports and a 4:1 mux
    wire [79:0] st_wd = aux_we_st ? aux_wdata : wdata;

    // routine modes
    always @(posedge clk) begin
        if (!rst_n) begin
            swapm <= 1'b0;
            subm  <= 1'b0;
            dstm  <= 2'd0;
            pcfm  <= 2'd0;
            rzfm  <= 1'b0;
        end else if (accept) begin
            swapm <= 1'b0;
            subm  <= 1'b0;
            dstm  <= 2'd0;
            pcfm  <= 2'd0;
            rzfm  <= 1'b0;
        end else if (fx_mode) begin
            swapm <= f_imm[1];
            subm  <= f_imm[0];
            dstm  <= f_imm[3:2];
            pcfm  <= f_imm[6:5];
            if (f_imm[7])
                rzfm <= 1'b1;       // sticky: round-toward-zero until the command ends
        end
    end

    // tag classification of an 80-bit value (x87 tag word rules)
    function [1:0] tagof;
        // Tag Classification Input: 80-bit extended value whose tag class is returned
        input [79:0] v;
        begin
            if (v[78:64] == 15'h7FFF)
                tagof = `TAG_SPECIAL;                    // NaN / infinity
            else if ((v[78:64] == 0) && (v[63:0] == 0))
                tagof = `TAG_ZERO;
            else if (v[78:64] == 0)
                tagof = `TAG_SPECIAL;                    // denormal
            else
                tagof = `TAG_VALID;
        end
    endfunction

    // Tag of the Stack Write Data of a microcode stack write: selected per
    // write mode in the core from tags formed on the sources (the stack-port
    // modes from the port fields), so that neither the stack file and the
    // write-data multiplexer nor the assembled-result exponent adder sit in
    // series with the tag compare between the control store and the tag word
    wire [1:0] tag_wd = wtag;

    // Shared stack write address decode for tag word updates:
    // fx_free has st_wa == adr_tab[wr_idx] (aux_we_st/fx_push/fx_xch2/fx_end are 0);
    // aux_we_st, fx_free and (fx_stkwr | fx_push | fx_end) are mutually exclusive.
    wire        tw_wr_en  = st_wr_tag | fx_free;
    wire [1:0]  tw_wr_val = aux_we_st ? tagof(aux_wdata) :
                            fx_free   ? `TAG_EMPTY : tag_wd;
    wire [7:0]  st_wa_oh  = 8'd1 << st_wa;
    wire [7:0]  top_oh    = 8'd1 << top;
    wire [7:0]  top1_oh   = {top_oh[6:0], top_oh[7]};
    wire [7:0]  tw_emp_oh = {8{fx_init}} |
                            ({8{top_pop | top_pop2}} & top_oh) |
                            ({8{top_pop2}} & top1_oh);
    wire [7:0]  tw_wr_oh  = {8{tw_wr_en}} & st_wa_oh;

    // Tag Word Next Value: per-field update (EMPTY wins over a data write in
    // the same cycle; exchange writes never change a tag)
    reg [15:0] tw_n;
    integer ti;
    always @* begin
        tw_n = tw;
        for (ti = 0; ti < 8; ti = ti + 1) begin
            if (tw_emp_oh[ti])
                tw_n[2*ti +: 2] = `TAG_EMPTY;
            else if (tw_wr_oh[ti])
                tw_n[2*ti +: 2] = tw_wr_val;
        end
    end

    // Error Summary Next Value: unmasked exceptions of the current command
    wire es_n = (fl_ie_n & ~cw[`CW_IM]) | (fl_de_n & ~cw[`CW_DM]) |
                (fl_ze_n & ~cw[`CW_ZM]) | (fl_oe_n & ~cw[`CW_OM]) |
                (fl_ue_n & ~cw[`CW_UM]) | (fl_pe_n & ~cw[`CW_PM]) |
                (fl_sf_n & ~cw[`CW_IM]);

    // Status Word Next Value
    reg [15:0] sw_n;
    always @* begin
        sw_n = sw;
        if (aux_we && (aux_addr == 4'd9))
            sw_n = aux_wdata[15:0];
        if ((adv & (f_fx == `FX_STACKFAULT)) | cmp_inv | flag_ie) sw_n[`SW_IE] = 1'b1;
        if (flag_de)                          sw_n[`SW_DE] = 1'b1;
        if (flag_ze)                          sw_n[`SW_ZE] = 1'b1;
        if (flag_oe)                          sw_n[`SW_OE] = 1'b1;
        if (flag_ue)                          sw_n[`SW_UE] = 1'b1;
        if (flag_pe)                          sw_n[`SW_PE] = 1'b1;
        if (fx_sf) begin
            sw_n[`SW_SF] = 1'b1;
            sw_n[`SW_IE] = 1'b1;
            sw_n[`SW_C1] = 1'b1;
        end
        if (adv & (f_fx == `FX_C2))           sw_n[`SW_C2] = 1'b1;
        if (adv & (f_fx == `FX_C1))           sw_n[`SW_C1] = 1'b1;
        if (adv & (f_fx == `FX_C1CLR))        sw_n[`SW_C1] = 1'b0;
        if (cc_upd) begin
            sw_n[`SW_C3] = cc_val[3];
            sw_n[`SW_C2] = cc_val[2];
            sw_n[`SW_C1] = cc_val[1];
            sw_n[`SW_C0] = cc_val[0];
        end
        if (cc_c1clr)                         sw_n[`SW_C1] = 1'b0;
        if (adv & (f_fx == `FX_TOPADJ))
            sw_n[`SW_TOP] = (f_imm[1:0] == 2'd1) ? (top + 3'd1) : (top - 3'd1);
        if (fx_push_q)                        sw_n[`SW_TOP] = top - 3'd1;
        else if (top_pop)                     sw_n[`SW_TOP] = top + 3'd1;
        else if (top_pop2)                    sw_n[`SW_TOP] = top + 3'd2;
        if (adv & f_done)                     sw_n[`SW_ES] = es_n;
        if (fx_clex) begin
            sw_n[`SW_ES]  = 1'b0;
            sw_n[5:0]     = 6'd0;
            sw_n[15]      = 1'b0;
        end
        if (fx_init)
            sw_n = 16'd0;
    end

    // Stack Address Table: rewritten whenever TOP changes (sw_n)
    integer ai;
    always @(posedge clk) begin
        if (!rst_n) begin
            for (ai = 0; ai < 8; ai = ai + 1) adr_tab[ai] <= ai[2:0];
        end else if (sw_n[`SW_TOP] != top) begin
            for (ai = 0; ai < 8; ai = ai + 1) adr_tab[ai] <= sw_n[`SW_TOP] + ai[2:0];
        end
    end

    // Control Word Next Value.  Every load goes through `CW_LOAD (reserved bits as on
    // a 387/486, see fpu_def.v); FNINIT gives 037Fh, which already has that shape.
    reg [15:0] cw_n;
    always @* begin
        cw_n = cw;
        if (aux_we && (aux_addr == 4'd8))
            cw_n = `CW_LOAD(aux_wdata[15:0]);
        if (adv & (f_fx == `FX_CWLD))
            cw_n = `CW_LOAD(mem_r[15:0]);
        if (fx_init)
            cw_n = `CW_RESET;
    end

    // Result Port Next Value
    reg [79:0] result_n;
    always @* begin
        result_n = result_r;
        if (adv & f_res)
            result_n = wdata;
        if (adv & (f_fx == `FX_RES_CW))
            result_n = {64'd0, cw};
        if (adv & (f_fx == `FX_RES_SW))
            result_n = {64'd0, sw};
    end

    // unmasked exception -> INT 16
    assign irq = ((sw[`SW_IE] && !cw[`CW_IM]) ||
                  (sw[`SW_DE] && !cw[`CW_DM]) ||
                  (sw[`SW_ZE] && !cw[`CW_ZM]) ||
                  (sw[`SW_OE] && !cw[`CW_OM]) ||
                  (sw[`SW_UE] && !cw[`CW_UM]) ||
                  (sw[`SW_PE] && !cw[`CW_PM]));

    // Auxiliary Read Data Register: combinational read of the selected entry
    reg [79:0] aux_rdata_r;
    always @* begin
        case (aux_addr)
            4'd0,4'd1,4'd2,4'd3,4'd4,4'd5,4'd6,4'd7:
                aux_rdata_r = stk2[aux_addr[2:0]];
            4'd8:  aux_rdata_r = {64'd0, cw};
            4'd9:  aux_rdata_r = {64'd0, sw};
            4'd10: aux_rdata_r = {64'd0, tw};
            4'd11: aux_rdata_r = {48'd0, ip_r};
            4'd12: aux_rdata_r = {48'd0, dp_r};
            4'd13: aux_rdata_r = {69'd0, fop_img};
            default: aux_rdata_r = 80'd0;
        endcase
    end
    assign aux_rdata = aux_rdata_r;

    // =========================================================================
    // stack file
    // =========================================================================
    integer si;
    initial begin
        for (si = 0; si < 8; si = si + 1) begin
            stk0[si] = 80'd0;
            stk1[si] = 80'd0;
            stk2[si] = 80'd0;
        end
    end

    // one write port, mirrored into the three banks
    always @(posedge clk) begin
        if (st_we) begin
            stk0[st_wa] <= st_wd;
            stk1[st_wa] <= st_wd;
            stk2[st_wa] <= st_wd;
        end
    end

    // =========================================================================
    // state
    // =========================================================================
    // Control instructions that must not overwrite FIP/FDP/FOP per Intel 80387/80487 PRM
    wire cmd_is_ctrl =
        (cmd_fop == 11'h3E2) || (cmd_fop == 11'h3E3) || (cmd_fop == 11'h7E0) ||
        (cmd_fop[7:6] != 2'b11 && (
            (cmd_fop[10:8] == 3'b001 && (cmd_fop[5:3] == 3'd5 || cmd_fop[5:3] == 3'd7)) ||
            (cmd_fop[10:8] == 3'b101 && cmd_fop[5:3] == 3'd7)));

    always @(posedge clk) begin
        if (!rst_n) begin
            busy_r <= 1'b0; done_r <= 1'b0;
            cw <= `CW_RESET; sw <= 16'd0; tw <= 16'hFFFF;
            fop_img <= 11'd0; ip_r <= 32'd0; dp_r <= 32'd0; result_r <= {80{~fpu_enable}};
            q_fop <= 11'd0; mem_r <= 80'd0; memc <= 80'd0; xtmp <= 80'd0;
            fl_ie <= 1'b0; fl_de <= 1'b0; fl_ze <= 1'b0;
            fl_oe <= 1'b0; fl_ue <= 1'b0; fl_pe <= 1'b0; fl_sf <= 1'b0;
        end else begin
            done_r <= 1'b0;

            // Auxiliary port: commits while the FPU is idle (cw / sw through
            // the next-value functions above)
            if (aux_we) begin
                case (aux_addr)
                    4'd11: ip_r    <= aux_wdata[31:0];
                    4'd12: dp_r    <= aux_wdata[31:0];
                    4'd13: fop_img <= aux_wdata[10:0];
                    default: ;
                endcase
            end
            if (aux_tw_we)
                tw <= aux_wdata[15:0];
            else
                tw <= tw_n;

            // command acceptance
            if (accept) begin
                q_fop    <= cmd_fop;
                mem_r    <= cmd_operand;
                if (!cmd_is_ctrl) begin
                    fop_img <= cmd_fop;
                    ip_r    <= cmd_ip;
                    if (cmd_fop[7:6] != 2'b11)
                        dp_r <= cmd_dp;
                end
                busy_r   <= 1'b1;
                fl_ie    <= 1'b0; fl_de <= 1'b0; fl_ze <= 1'b0;
                fl_oe    <= 1'b0; fl_ue <= 1'b0; fl_pe <= 1'b0; fl_sf <= 1'b0;
            end else begin
                fl_ie <= fl_ie_n; fl_de <= fl_de_n; fl_ze <= fl_ze_n;
                fl_oe <= fl_oe_n; fl_ue <= fl_ue_n; fl_pe <= fl_pe_n; fl_sf <= fl_sf_n;
            end

            // FNINIT clears last instruction/data pointers and opcode
            if (fx_init) begin
                fop_img <= 11'd0;
                ip_r    <= 32'd0;
                dp_r    <= 32'd0;
            end

            // microprogram effects
            cw       <= cw_n;
            sw       <= sw_n;
            result_r <= result_n;
            if (fx_xch1)
                xtmp <= stb;
            if (fx_memc)
                memc <= wdata;
            if (adv & f_done)
                done_r <= 1'b1;
            if (busy_r & done_r)
                busy_r <= 1'b0;
        end
    end

endmodule
