// ============================================================================
// fpu_core.v - v2 microcoded numeric core (datapath only)
//
// One WRF (16 x 68 working registers, LUTRAM, two read ports), two capture
// registers (CA / CB), one 68-bit ALU, one 136 -> 68 funnel shifter with
// JAM, a 68-bit leading-zero counter, one 64x64 multiplier, one iterative
// unit (restoring division / square root, one step per cycle), the f32/f64
// memory-operand converters and the operand-file port.  Every resource is
// driven only by the microinstruction word; the core holds no architectural
// state (stack, tags, status and control words live in the top level).
//
// Word convention
//   * significand frame: 64-bit significand in bits 67:4 (integer bit at
//     67), guard / round / sticky pool in bits 3:0 (the shifter folds the
//     bits it shifts out - the JAM - into bit 0 with FUC_SHFS, so an
//     effective subtraction X - y' borrows like the reference frame);
//   * multi-precision limb: 64 bits in 67:4;
//   * plain integer / small signed scalar: low bits, two's complement.
//
// Operands: the A operand of the ALU, the shifter, the leading-zero counter
// and the round logic is WRF[A], data-in A or a capture register (FUC_ASEL,
// FUC_ASEL2); the B input of the ALU is selected by BSEL and is also the low
// word of the shifter (FUC_SHB) and the second multiplier operand, so
// operands can flow straight from the stack ports / memory operand into
// every resource without a load cycle.  The capture registers copy the two
// data-in multiplexers of a word (FUC_CAP), in parallel to its other work.
//
// Shifter: Y = V[68 + amount +: 68] over V = {A, B} (136 bits; B = WRF[B] or
// the ALU B input, FUC_SHB) with the 12-bit signed amount (IMM[11:0], SHREG,
// -LZC of the previous word, SF[k]); a window start <= 0 gives the low word
// itself, >= 136 gives zero, and JAM is the OR of the bits of V below the
// window.  A negative amount shifts the A operand left (the low word's bits
// enter at the bottom; W_ZERO as low word gives zeros).  The shifter output
// is written to the WRF only; I/O registers take the ALU result.
//
// Iterative unit: restoring recurrence, R / D / Q are 136 bits.
//   DIV : A = first ? R : R<<1 ; T = A - D ; R <- T>=0 ? T : A ; q = T>=0
//   SQRT: A = {R<<2 | pair} ; T = A - {Q,01} ; same restore rule, q into Q
// The first quotient bit lands at Q[steps-1]; with 68 steps Q[67:0] is the
// 68-bit significand frame (integer bit at 67), so the unit needs no
// post-shift for the extended-precision operations.  In the DIV / SQRT modes
// a non-zero final remainder is folded into the last quotient bit (sticky).
//
// Flags: Z (ALU result == 0), S (bit 67), C (adder carry / no borrow), JAM,
// STK, LZ0 (A operand all zero), SF[7:0] (SF7 = effective subtraction), loop
// counter.
// With FL = 1 the word's own ALU result feeds its flags.  The ALU operands
// are registers only (WRF, CA / CB, y_r, PROD, immediate, register-backed
// data-in sources): a stack-port operand never reaches the ALU - the loop
// control store -> stack -> ALU -> flags -> condition -> control store
// address does not fit the clock period, and this way it does not exist
// (the assembler rejects such a word; capture the operand with FUC_CAP,
// shift it, or load it with the write-data pass instead).
// The shifter has no flags at all: its output is registered (WRF, y_r, JAM,
// sticky) in the same word and is tested from the register in the next word.
// ============================================================================
`timescale 1ns/1ps
`include "fpu_def.v"

// ============================================================================
// fpu_msb - leading-bit position of x: the index of the highest set bit (0
// when x is zero), the leading-zero count N-1-msb, and "all zero".
// Structured priority encoder: every chunk of 6 bits is decoded by one LUT6
// per output bit into its table entries (absolute index, leading-zero count),
// and the chunk is selected by a priority tree - two levels for up to four
// chunks, three for up to six, four for up to twelve.  A behavioural
// "for (i ...) if (x[i]) r = i" loop does not synthesise into a balanced
// tree (16 logic levels for 52 bits were measured).
// ============================================================================
module fpu_msb #(parameter N = 52, parameter W = (N > 63) ? 7 : (N > 32) ? 6 : 5) (
    input  wire [N-1:0]  x,
    output wire [W-1:0]  msb,                       // index of the highest set bit, 0 when x is zero
    output wire [W-1:0]  lzc,                       // N - 1 - msb
    output wire          none                       // x is zero
);
    localparam [W-1:0] TOP = N - 1;                 // position of the top bit
    localparam C  = (N + 5) / 6;                    // number of chunks
    localparam LO = (C > 6) ? 6 : C;                // chunks of the low group
    localparam HI = C - LO;                         // chunks of the high group (0 .. 6)
    localparam PADC = 6 - C;                        // zero padding of a one-group chunk vector
    localparam PADH = 6 - HI;                       // ... of a high-group chunk vector
    localparam PADT = (12 - C) * W;                 // ... of the table vectors (12 entries)

    function [2:0] pri6;                            // index (from the LSB) of the highest set bit of six, 0 when zero
        input [5:0] t;
        begin
            pri6 = t[5] ? 3'd5 : t[4] ? 3'd4 : t[3] ? 3'd3 :
                    t[2] ? 3'd2 : t[1] ? 3'd1 : 3'd0;
        end
    endfunction
    function [2:0] prii;                            // highest non-empty chunk of a group of up to six, 0 when none
        input [5:0] a;
        begin
            prii = a[5] ? 3'd5 : a[4] ? 3'd4 : a[3] ? 3'd3 :
                    a[2] ? 3'd2 : a[1] ? 3'd1 : 3'd0;
        end
    endfunction
    // table entries of the chunk that starts at bit `base`
    function [W-1:0] tidx;
        input [5:0] t;
        input integer base;
        begin
            tidx = base[W-1:0] + {{(W-3){1'b0}}, pri6(t)};
        end
    endfunction
    function [W-1:0] tlzc;
        input [5:0] t;
        input integer base;
        begin
            tlzc = (TOP - base[W-1:0]) - {{(W-3){1'b0}}, pri6(t)};
        end
    endfunction
    // one bit of a 6 : 1 multiplexer over table entries e0 .. e5
    function sel6;
        input e0, e1, e2, e3, e4, e5;
        input [2:0] idx;
        begin
            sel6 = (idx == 3'd0) ? e0 : (idx == 3'd1) ? e1 : (idx == 3'd2) ? e2 :
                   (idx == 3'd3) ? e3 : (idx == 3'd4) ? e4 : e5;
        end
    endfunction

    // x, zero-padded to C chunks (the pad can be zero bits wide: a zero-width
    // replication is guarded by generate-if, Vivado warns about it)
    wire [6*C-1:0] xp;
    generate
        if (6*C > N) begin : g_xpad
            assign xp = {{(6*C-N){1'b0}}, x};
        end else begin : g_xpad0
            assign xp = x;
        end
    endgenerate
    wire [C*W-1:0] cidx_t, clzc_t;                    // index / leading-zero-count tables
    wire [C-1:0]   cfull;                             // chunk is not zero
    genvar c;
    generate
        for (c = 0; c < C; c = c + 1) begin : g_c
            wire [5:0] t = xp[6*c +: 6];
            assign cidx_t[c*W +: W] = tidx(t, 6*c);
            assign clzc_t[c*W +: W] = tlzc(t, 6*c);
            assign cfull[c] = |t;
        end
    endgenerate
    assign none = ~|cfull;
    // the tables as 12 entries (the unused ones are zero), so that the
    // selectors below are the same for every C
    wire [12*W-1:0] cidx, clzc;
    generate
        if (PADT > 0) begin : g_padt
            assign cidx = {{PADT{1'b0}}, cidx_t};
            assign clzc = {{PADT{1'b0}}, clzc_t};
        end else begin : g_padt0
            assign cidx = cidx_t;
            assign clzc = clzc_t;
        end
    endgenerate

    genvar k;
    generate
        if (HI == 0) begin : g_one                     // one group: two levels
            // (a nested generate construct carries no keyword; named blocks)
            wire [5:0] clo;
            if (PADC > 0) begin : g_clo
                assign clo = {{PADC{1'b0}}, cfull};
            end else begin : g_clo0
                assign clo = cfull;
            end
            wire [2:0] idx = prii(clo);
            for (k = 0; k < W; k = k + 1) begin : g_b
                assign msb[k] = sel6(cidx[0*W + k], cidx[1*W + k], cidx[2*W + k],
                                    cidx[3*W + k], cidx[4*W + k], cidx[5*W + k], idx);
                assign lzc[k] = sel6(clzc[0*W + k], clzc[1*W + k], clzc[2*W + k],
                                    clzc[3*W + k], clzc[4*W + k], clzc[5*W + k], idx);
            end
        end else begin : g_two                         // two groups: three levels
            wire [2:0] idx_lo = prii(cfull[LO-1:0]);
            wire [5:0] chi;
            if (PADH > 0) begin : g_chi
                assign chi = {{PADH{1'b0}}, cfull[C-1:LO]};
            end else begin : g_chi0
                assign chi = cfull[C-1:LO];
            end
            wire [2:0] idx_hi = prii(chi);
            wire       use_hi = |cfull[C-1:LO];        // a higher chunk wins
            for (k = 0; k < W; k = k + 1) begin : g_b
                wire sidx_lo = sel6(cidx[0*W + k], cidx[1*W + k], cidx[2*W + k],
                                    cidx[3*W + k], cidx[4*W + k], cidx[5*W + k], idx_lo);
                wire sidx_hi = sel6(cidx[6*W + k], cidx[7*W + k], cidx[8*W + k],
                                    cidx[9*W + k], cidx[10*W + k], cidx[11*W + k], idx_hi);
                wire slzc_lo = sel6(clzc[0*W + k], clzc[1*W + k], clzc[2*W + k],
                                    clzc[3*W + k], clzc[4*W + k], clzc[5*W + k], idx_lo);
                wire slzc_hi = sel6(clzc[6*W + k], clzc[7*W + k], clzc[8*W + k],
                                    clzc[9*W + k], clzc[10*W + k], clzc[11*W + k], idx_hi);
                assign msb[k] = use_hi ? sidx_hi : sidx_lo;
                assign lzc[k] = use_hi ? slzc_hi : slzc_lo;
            end
        end
    endgenerate
endmodule

// ============================================================================
// fpu_norm - leading-bit normalisation of a fraction (unit-tested helper; the
// converter no longer instantiates it since 49.9): the index of its
// highest set bit (fpu_msb; 0 when x is zero) and x shifted left so that this
// bit is the top bit.  The left barrel shifter is a written-out three-stage
// network of 4 : 1 multiplexers (shift 0 / 1 / 2 / 3, 0 / 4 / 8 / 12,
// 0 / 16 / 32 / 48 positions;
// ============================================================================
module fpu_norm #(parameter N = 52, parameter W = (N > 32) ? 6 : 5) (
    input  wire [N-1:0]  x,
    output wire [W-1:0]  msb,
    output wire [N-1:0]  xn                         // leading bit at N-1
);
    localparam [5:0] TOP6 = N - 1;                 // position of the top bit
    localparam ZW = 6 - W;                         // zero extension of the index

    wire [W-1:0] msb_lzc_unused;
    wire       msb_none_unused;
    fpu_msb #(.N(N), .W(W)) u_msb (.x(x), .msb(msb), .lzc(msb_lzc_unused), .none(msb_none_unused));
    wire [5:0] msbz;                              // the index, zero-extended to six bits
    generate
        if (ZW > 0) begin : g_msbz
            assign msbz = {{ZW{1'b0}}, msb};
        end else begin : g_msbz0
            assign msbz = msb;
        end
    endgenerate
    wire [5:0] amt = TOP6 - msbz;                 // left shift amount

    // Left barrel shifter, three stages of 4 : 1 multiplexers with two amount
    // bits each (shift 0 / 1 / 2 / 3 times 1, 4, 16 positions), like the main
    // (right) shifter.  A stage word carries its fraction from bit position
    // Z (3 / 12 / 48) upwards; below are the zeros a later stage can shift
    // in.
    localparam Z0 = 3, Z1 = 12, Z2 = 48;
    function sel4;
        input a, b, c, d;
        input [1:0] k;
        begin
            sel4 = (k == 2'd0) ? a : (k == 2'd1) ? b : (k == 2'd2) ? c : d;
        end
    endfunction
    wire [N+Z0-1:0] t0 = {x, {Z0{1'b0}}};
    wire [N+Z1-1:0] t1;
    wire [N+Z2-1:0] t2;
    assign t1[Z1-1:0] = {Z1{1'b0}};
    assign t2[Z2-1:0] = {Z2{1'b0}};
    genvar bi;
    generate
        for (bi = 0; bi < N; bi = bi + 1) begin : g_bit
            assign t1[Z1 + bi] = sel4(t0[Z0 + bi],     t0[Z0 + bi - 1],  t0[Z0 + bi - 2],  t0[Z0 + bi - 3],  amt[1:0]);
            assign t2[Z2 + bi] = sel4(t1[Z1 + bi],     t1[Z1 + bi - 4],  t1[Z1 + bi - 8],  t1[Z1 + bi - 12], amt[3:2]);
            assign xn[bi]      = sel4(t2[Z2 + bi],     t2[Z2 + bi - 16], t2[Z2 + bi - 32], t2[Z2 + bi - 48], amt[5:4]);
        end
    endgenerate
endmodule

module fpu_core (
    input  wire        clk,
    input  wire        rst_n,
    // advance: the word in `uw` completes in this cycle (held while stalled)
    input  wire        adv,
    input  wire [143:0] uw,
    // stack read ports and memory operand (top level)
    input  wire [79:0]  sta,
    input  wire [79:0]  stb,
    input  wire [79:0]  xtmp,
    input  wire [79:0]  mem,
    // operand file read data {sign, exp[31:0], sig[127:0], 31'd0}
    input  wire [191:0] ofd,
    // CW.RC / CW.PC / CW.UM for the rounding decisions
    input  wire [1:0]   rc,
    input  wire [1:0]   pc,
    input  wire         um,
    input  wire         subm,           // routine mode: subtract
    input  wire         swcap,          // FX_MODE word with the swap mode set: capture a <- data-in B
    // opcode of the command and memory-operand format
    input  wire [10:0]  q_fop,
    input  wire         memsign,
    // condition codes of the selected CC source (WD_CC)
    input  wire [3:0]   cc,
    // sequencer condition value (SFOP_COND)
    input  wire        cond,
    // flags for the condition multiplexer: zn / sn / cn = the ALU result of
    // this word (the only late conditions), zr / sr / cr = the registered flags
    output wire        zn, sn, cn, zr, sr, cr,
    output wire        ftinyb,         // WRF[B] <= 0 as a signed working exponent (round-pack entry)
    output wire        fjam, fstk, flz0, frup, fany, floop,
    // iterative unit
    output wire        iu_busy,
    output wire        iu_rz,
    output wire [2:0]  iu_qcc,
    // stack write data
    output wire [79:0] wdata,
    output wire        wda, wdb,        // wdata is stack port a / b (its tag is the port's)
    output wire [1:0]  wtag,            // x87 tag of wdata otherwise
    // sign flags (condition-code source)
    output wire [7:0]  sf,
    // operand file ports
    output wire        of_we,
    output wire [6:0]  of_wa,
    output wire [191:0] of_wd,
    output wire [6:0]  of_ra
);

    // ---------------------------------------------------------------- fields
    wire        f_fl     = uw[`FUC_FL];
    wire [3:0]  f_aadr   = uw[`FUC_AADR];
    wire [3:0]  f_badr   = uw[`FUC_BADR];
    wire [4:0]  f_dadr   = uw[`FUC_DADR];
    wire        f_we     = uw[`FUC_WE];
    wire        f_wsrc   = uw[`FUC_WSRC];
    wire [3:0]  f_aluop  = uw[`FUC_ALUOP];
    wire [2:0]  f_cin    = uw[`FUC_CIN];
    wire [3:0]  f_bsel   = uw[`FUC_BSEL];
    wire [4:0]  f_dinsel = uw[`FUC_DINSEL];
    wire [1:0]  f_dina   = uw[`FUC_DINA];
    wire        f_asel   = uw[`FUC_ASEL];
    wire        f_asel2  = uw[`FUC_ASEL2];
    wire [1:0]  f_cap    = uw[`FUC_CAP];
    wire        f_shb    = uw[`FUC_SHB];
    wire [15:0] f_imm    = uw[`FUC_IMM];
    wire        f_ims    = uw[`FUC_IMS];
    wire [2:0]  f_shamt  = uw[`FUC_SHAMT];
    wire        f_shen   = uw[`FUC_SHEN];
    wire        f_shfs   = uw[`FUC_SHFS];
    wire        f_shstk  = uw[`FUC_SHSTK];
    wire        f_mul    = uw[`FUC_MUL];
    wire [2:0]  f_sfd    = uw[`FUC_SFD];
    wire [4:0]  f_sfop   = uw[`FUC_SFOP];
    wire [4:0]  f_fx     = uw[`FUC_FX];
    wire [4:0]  f_wdsel  = uw[`FUC_WDSEL];
    wire [1:0]  f_wdpass = uw[`FUC_WDPASS];         // write data = data-in B (1) / A (2)

    // ---------------------------------------------------------------- state
    // distributed RAM, two identical banks, one per read port
    `FPU_RAM_DIST reg [67:0] wrf0 [0:15];
    `FPU_RAM_DIST reg [67:0] wrf1 [0:15];
    (* keep *) wire [3:0] f_aadr_q = f_aadr;
    (* keep *) wire [3:0] f_badr_q = f_badr;
    wire [67:0] rwa = wrf0[f_aadr_q];
    wire [67:0] rwb = wrf1[f_badr_q];

    // capture registers: copies of the two data-in multiplexers of a word
    // (FUC_CAP).  They put stack-port operands into registers without a
    // write slot, so that a following word can compute flags from them: the
    // flags of a word are only live when the ALU operands come from registers
    // (see "flags").
    reg  [67:0] ca, cb;

    // I/O registers
    reg  [6:0]  ofa;            // operand file read address
    reg  [6:0]  ofw;            // operand file write address
    reg  [67:0] ofd_hi, ofd_lo, ofd_es;
    reg  [11:0] shreg;          // shift-amount register (signed)
    reg         shreg_set;      // shreg written since reset (its window starts are valid)
    wire [8:0]  shpw, shpwn;    // its window starts, formed at use (see sh_n): low word right shift / A operand left shift
    reg  [8:0]  lzpw;           // window start of -LZC (68 - lzc_r)
    reg  [7:0]  loop;           // loop counter

    // iterative unit registers (non-restoring 137-bit signed remainder, 72-bit
    // SQRT optimization, 3x DSP48E2 cascade in Xilinx synthesis - step 6a)
    reg  [136:0] iu_r;
    reg  [135:0] iu_q, iu_d;
    reg  [7:0]   iu_cnt;
    reg  [5:0]   iu_k;
    reg          iu_run, iu_fix, iu_sqrt, iu_fold, iu_rz_r;

    // multiplier: 64 x 64.  The MUL word latches its operands into the
    // multiplier operand registers (the synthesiser maps them onto the DSP
    // A / B registers); the combinational array must not sit behind the
    // operand multiplexers (control store -> stack -> multiplexer -> DSP
    // array -> product register measured 10.8 ns).  PROD holds the product
    // from the second word after the MUL word on.
    reg  [63:0]  ma, mb;
    reg  [127:0] prod;

    // flags and working registers
    reg  [67:0] y_r;            // shifter output register
    reg         jamf;           // JAM flag (bits shifted out)
    reg         stk;            // sticky accumulator
    reg  [6:0]  lzc_r;          // leading-zero count of the A operand of the previous word
    reg         lz0_f;          // ... was all zero
    reg         zf, sf_r, cf;   // ALU / shifter flags: zero, sign, carry / no borrow
    reg  [7:0]  sfr;            // sign flags SF[7:0]

    // ---------------------------------------------------------------- precision
    // LSB position of the significand for the CW.PC precision (frame bit):
    // PC = 64: 4, PC = 53: 15, PC = 24: 44
    wire [67:0] lsb_one = (pc == 2'b00) ? (68'd1 << 44) : (pc == 2'b10) ? (68'd1 << 15) : (68'd1 << 4);
    wire [67:0] pcmask  = ~(lsb_one - 68'd1);
    wire [67:0] pclow   = lsb_one - 68'd1;           // bits (LSB-1)..0

    // ---------------------------------------------------------------- data-in mux
    // f32 / f64 memory operand fields
    wire        s32 = mem[31],  e32_nz = |mem[30:23];
    wire [7:0]  e32 = mem[30:23];
    wire [22:0] f32 = mem[22:0];
    wire        s64 = mem[63],  e64_nz = |mem[62:52];
    wire [10:0] e64 = mem[62:52];
    wire [51:0] f64 = mem[51:0];
    wire        f32_zero = (mem[30:0] == 31'd0);
    wire        f32_spec = (e32 == 8'hFF);
    wire        f64_zero = (mem[62:0] == 63'd0);
    wire        f64_spec = (e64 == 11'h7FF);
    wire [14:0] e32x = {7'b0, e32} + 15'd16256;          // + (16383 - 127)
    wire [14:0] e64x = {4'b0, e64} + 15'd15360;          // + (16383 - 1023)


    // Data-in multiplexers.  The stack-port sources (the LUTRAM stack file
    // behind its address decoder) and the register-backed sources are kept
    // apart on the B side: the ALU only ever sees the register-backed
    // multiplexer (din_fb), so that the microprogram branch loop (control
    // store -> ALU -> flags -> condition -> control store address) cannot
    // start in the stack file.  The full B-side multiplexer (din_b) feeds the
    // capture register CB, the shifter low word (SHB with BSEL = DIN) and the
    // write-data pass.  The A-side multiplexer (din_a) feeds the capture
    // register CA and - with FUC_ASEL - the shifter high word and the LZC;
    // the ALU A operand is always a register (WRF[A], CA, CB).
    localparam [31:0] SLOW_DIN = (32'd1 << `DIN_STA_SIG) | (32'd1 << `DIN_STA_ES) |
                                 (32'd1 << `DIN_STB_SIG) | (32'd1 << `DIN_STB_ES) |
                                 (32'd1 << `DIN_STA_ESD) | (32'd1 << `DIN_STB_ESD);
    reg  [67:0] din_sb;
    always @* begin
        case (f_dinsel)
            `DIN_STA_SIG:  din_sb = {sta[63:0], 4'b0};
            `DIN_STA_ES:   din_sb = {53'b0, sta[78:64]};
            `DIN_STB_SIG:  din_sb = {stb[63:0], 4'b0};
            `DIN_STB_ES:   din_sb = {53'b0, stb[78:64]};
            `DIN_STA_ESD:  din_sb = {53'b0, ((sta[78:64] == 15'd0) ? 15'd1 : sta[78:64])};
            `DIN_STB_ESD:  din_sb = {53'b0, ((stb[78:64] == 15'd0) ? 15'd1 : stb[78:64])};
            default:        din_sb = 68'd0;
        endcase
    end

    reg  [67:0] din_fb;
    always @* begin
        case (f_dinsel)
            `DIN_OF_LO:    din_fb = {ofd[94:31], 4'b0};
            `DIN_OF_HI:    din_fb = {ofd[158:95], 4'b0};
            `DIN_OF_ES:    din_fb = {35'b0, ofd[191], ofd[190:159]};
            `DIN_OF_EXP:   din_fb = {53'b0, ofd[173:159]};
            `DIN_MEM_LO:   din_fb = {4'b0, mem[63:0]};
            `DIN_MEM_HI:   din_fb = {52'b0, mem[79:64]};
            `DIN_MEM_SX32: din_fb = {{36{mem[31]}}, mem[31:0]};
            `DIN_MEM_SX64: din_fb = {{4{mem[63]}}, mem[63:0]};
            `DIN_MEM_SX16: din_fb = {{52{mem[15]}}, mem[15:0]};
            `DIN_LOOP:     din_fb = {60'b0, loop};
            `DIN_LZC:      din_fb = {61'b0, lzc_r};
            `DIN_IUQ_LO:   din_fb = iu_q[67:0];
            `DIN_IUQ_HI:   din_fb = iu_q[135:68];
            `DIN_IUR_LO:   din_fb = iu_r[67:0];
            `DIN_IUR_HI:   din_fb = iu_r[135:68];
            `DIN_PCLOW:    din_fb = pclow;
            `DIN_MEM_F32:  din_fb = {1'b1, mem[22:0], 40'd0, 4'b0};
            `DIN_MEM_F64:  din_fb = {1'b1, mem[51:0], 11'd0, 4'b0};
            `DIN_MEM_E32:  din_fb = {53'b0, e32x};
            `DIN_MEM_E64:  din_fb = {53'b0, e64x};
            `DIN_SHREG:    din_fb = {{56{shreg[11]}}, shreg};
            `DIN_MEM_F32F: din_fb = {45'b0, mem[22:0]};
            `DIN_MEM_F64F: din_fb = {16'b0, mem[51:0]};
            `DIN_FOP:      din_fb = {57'b0, q_fop};
            `DIN_ONE:      din_fb = 68'h80000000000000000;
            `DIN_ONES64:   din_fb = 68'hffffffffffffffff0;
            default:        din_fb = 68'd0;
        endcase
    end

    wire [67:0] din_b = SLOW_DIN[f_dinsel] ? din_sb : din_fb;

    // A-side data-in mux: 4 stack-port arms only (D34, FUC_DINA is 2 bits)
    (* keep = "true" *) reg [67:0] din_a;      // kept: the shifter takes it directly (ra_sh)
    always @* begin
        case (f_dina)
            2'd0:    din_a = {sta[63:0], 4'b0};                                              // DIN_STA_SIG
            2'd1:    din_a = {53'b0, ((sta[78:64] == 15'd0) ? 15'd1 : sta[78:64])};          // DIN_STA_ESD
            2'd2:    din_a = {stb[63:0], 4'b0};                                              // DIN_STB_SIG
            default: din_a = {53'b0, ((stb[78:64] == 15'd0) ? 15'd1 : stb[78:64])};          // DIN_STB_ESD
        endcase
    end

    // ---------------------------------------------------------------- operands
    // A operand of the ALU, the round logic and the BCD adjust: registers only
    wire [67:0] ra = f_asel2 ? (f_asel ? cb : ca) : rwa;
    // A operand of the shifter (high word) and of the LZC: the same, or data-in A
    // taken directly from din_a: with the register source  f_asel2 ? ca : rwa
    // (ra's own multiplexer is not repeated - it selects cb for f_asel = 0 only)
    wire [67:0] ra_sh = f_asel ? din_a : (f_asel2 ? ca : rwa);
    // ALU B input; also the shifter low word (FUC_SHB) and the multiplier B operand.
    // BSEL_RB (rwb, the critical WRF read port) enters at the final 2:1 mux level
    // instead of behind the 10-way / din_fb tree (T16).
    wire [67:0] imm_ext = f_ims ? {{52{f_imm[15]}}, f_imm} : {52'b0, f_imm};
    // the B operand without the data-in source: selected in parallel with the
    // data-in multiplexer, the two meet (with rwb) in one LUT - nested,
    // the data-in tree sat behind the BSEL tree
    (* keep = "true" *) reg [67:0] b_nonrb;
    always @* begin
        case (f_bsel)
            `BSEL_Y:      b_nonrb = y_r;
            `BSEL_PLO:    b_nonrb = {prod[63:0], 4'b0};
            `BSEL_PHI:    b_nonrb = {prod[127:64], 4'b0};
            `BSEL_IMM:    b_nonrb = imm_ext;
            `BSEL_CA:     b_nonrb = ca;
            `BSEL_CB:     b_nonrb = cb;
            `BSEL_LSB:    b_nonrb = lsb_one;
            `BSEL_PCMASK: b_nonrb = pcmask;
            `BSEL_PL0:    b_nonrb = {4'b0, prod[63:0]};     // product halves in the [63:0] limb layout
            `BSEL_PH0:    b_nonrb = {4'b0, prod[127:64]};
            default:      b_nonrb = 68'd0;
        endcase
    end
    wire [67:0] b_in = (f_bsel == `BSEL_RB)  ? rwb :
                       (f_bsel == `BSEL_DIN) ? din_fb : b_nonrb;
    // shifter low word and multiplier B operand; with SHB and BSEL = DIN the
    // shifter takes the full data-in multiplexer (stack ports included - the
    // shifter output goes to registers, not to the conditions)
    wire [67:0] vlow = f_shb ? ((f_bsel == `BSEL_DIN) ? din_b : b_in) : rwb;

    // ---------------------------------------------------------------- ALU
    // add 3 to every BCD nibble >= 5 (double dabble)
    function [67:0] bcd_adj;
        input [67:0] v;
        integer k;
        reg [3:0] n;
        begin
        for (k = 0; k < 17; k = k + 1) begin
            n = v[4*k +: 4];
            bcd_adj[4*k +: 4] = (n >= 4'd5) ? (n + 4'd3) : n;
            end
        end
    endfunction
    wire [67:0] adj_a = bcd_adj(ra);

    // carry / borrow-in selection from the registered flags
    reg  cin;
    always @* begin
        case (f_cin)
            `CIN_1:    cin = 1'b1;
            `CIN_C:    cin = cf;
            `CIN_B:    cin = ~cf;
            `CIN_SF:   cin = sfr[f_imm[2:0]];
            `CIN_NSF:  cin = ~sfr[f_imm[2:0]];
            `CIN_JAM:  cin = jamf;
            `CIN_STK:  cin = stk;
            default:  cin = 1'b0;
        endcase
    end

    // effective subtraction: the routine subtracts and the stack operands
    // have different signs.  The flag is SF[7], taken one word before with
    // SFOP_EFFSUB (the live stack sign bits would reach the adder late).
    wire        effsub = sfr[7];

    // adder: result = x + (y ^ op_ny) + (op_ny ? ~cin : cin) with
    //   x = A operand (zero for ALU_B), y = BSEL operand; ALU_RSUB exchanges
    //   the two (the A operand is the inverted one, as in ALU_SUB);
    //   ALU_DBLBCD: x = adjusted A doubled, y = cy = 0.  The inversion is a
    //   function of the word and of SF[7] only, so it folds into the adder's
    //   LUTs.
    wire        op_swap = (f_aluop == `ALU_RSUB);
    wire        op_xe   = (f_aluop != `ALU_B);             // A operand is zero for ALU_B
    wire        op_dbl  = (f_aluop == `ALU_DBLBCD);        // x = adjusted A doubled
    wire        op_ny   = (f_aluop == `ALU_SUB) || (f_aluop == `ALU_RSUB) ||
                         ((f_aluop == `ALU_ADDE) && effsub);
    wire [67:0] ax      = {68{op_xe}} & ra;
    wire [67:0] add_x   = op_dbl ? {adj_a[66:0], 1'b0} : (op_swap ? b_in : ax);
    wire [67:0] add_y0  = op_swap ? ax : b_in;
    wire [67:0] add_ys  = add_y0 ^ {68{op_ny & ~op_dbl}};
    wire        add_cy  = (op_dbl || (f_aluop == `ALU_B)) ? 1'b0 : (op_ny ? ~cin : cin);
    // operations whose result and carry are the adder's
    wire        is_adder = op_dbl || (f_aluop == `ALU_B) || (f_aluop == `ALU_ADD) ||
                         (f_aluop == `ALU_SUB) || (f_aluop == `ALU_RSUB) ||
                         (f_aluop == `ALU_ADDE);
    wire [68:0] add_full = {1'b0, add_x} + {1'b0, add_ys} + {68'd0, add_cy};
    wire [67:0] add_r = add_full[67:0];
    wire        add_c = add_full[68];

    // ALU_NOT / ALU_SE / ALU_BCDADJ are not implemented (no microcode word has used them
    // since the integer BCD paths went; the assembler rejects the codes).
    // The adjusted A (adj_a) lives on for ALU_DBLBCD.
    // result of the logic operations (the adder's result is add_r)
    wire [67:0] logic_r = (f_aluop == `ALU_AND)    ? (ra & b_in) :
                          (f_aluop == `ALU_OR)     ? (ra | b_in) :
                          (f_aluop == `ALU_XOR)    ? (ra ^ b_in) :
                          (f_aluop == `ALU_NOR)    ? ~(ra | b_in) :
                          (f_aluop == `ALU_ZERO)   ? 68'd0 : ra;
    // the ALU result itself is used by the debug bench only (tools/tb_dbg_uc.v):
    // wd / wd_io select add_r or logic_r directly, synthesis drops this
    wire [67:0] alu_r = is_adder ? add_r : logic_r;
    // Zero flag of the adder from its operands, in parallel with the carry
    // chain: the sum is all zeros exactly when every bit position
    // propagates its carry-in, p[i] = c[i], and with c[i+1] = g[i] | p[i]
    // c[i] that collapses to  x[i] | y[i].  So
    //     z  <=>  {x[66:0] | y[66:0], p[0]} == {p[67:1], cin}   (p = x ^ y):
    // a 68-bit compare of operand-only vectors - a second carry chain next
    // to the adder's - instead of a zero test behind the adder result, which
    // put a LUT, a second carry chain and the flag multiplexer after the sum
    // on the way to the conditions and the sign flags.
    (* keep = "true" *) wire [67:0] add_p  = add_x ^ add_ys;
    (* keep = "true" *) wire        z_add  = ({add_x[66:0] | add_ys[66:0], add_p[0]} ==
                                             {add_p[67:1], add_cy});
    wire        z_now = is_adder ? z_add : (logic_r == 68'd0);
    wire        alu_c = is_adder ? add_c : 1'b0;

    // ---------------------------------------------------------------- leading-zero counter
    // count of leading zeros of the A operand (68 when zero), taken every word
    // into lzc_r for the next word (structured priority encoder, fpu_msb)
    wire [6:0] lzc_v;
    wire       lzc_none;
    wire [6:0] lzc_msb_unused;
    fpu_msb #(.N(68)) u_lzc (.x(ra_sh), .msb(lzc_msb_unused), .lzc(lzc_v), .none(lzc_none));
    wire [6:0] lzc_now = lzc_none ? 7'd68 : lzc_v;

    // ---------------------------------------------------------------- shifter
    // Window start of the shifter (0..255; 0 = low word unshifted, 255 =
    // everything shifted out) = 68 + signed amount.  The register sources are
    // stored pre-biased (SHREG as both of its window starts when it is
    // written, the LZC every word), and the immediate source carries the
    // window start itself (IMM[6:0] = 0..127: amounts -68..+59, which covers
    // every left shift of the A operand and right shifts up to 59; the
    // assembler stores the amount + 68), so no adder or comparator sits
    // between the control store and the shifter stages.
    wire [8:0] wpos_imm = {2'b0, f_imm[6:0]};
    reg  [8:0] rshift;
    always @* begin
        case (f_shamt)
            `SH_IMM:     rshift = wpos_imm;
            // SHREG: right shift of the low word (window start = SHREG); with
            // IMS: left shift of the A operand (window start = 68 - SHREG)
            `SH_SHREG:   rshift = f_ims ? shpwn : shpw;
            `SH_NEG_LZC: rshift = lzpw;
            `SH_SF:      rshift = sfr[f_imm[2:0]] ? 9'd69 : 9'd68;
            // SH_ALU / SH_NEG_LZCN are not implemented: no shift
            default:     rshift = 9'd68;
        endcase
    end

    (* keep = "true" *) wire [135:0] v0 = {ra_sh, vlow};
    wire [1:0] s1 = rshift[1:0], s2 = rshift[3:2], s3 = rshift[5:4], s4 = rshift[7:6];
    // the stages are kept as they are written - one 4:1 LUT level each - so
    // that the source selects of the low word are not folded into stage 2
    (* keep = "true" *) wire [135:0] t1, t2, t3;
    wire [135:0] t4;


    genvar gi;
    generate
        for (gi = 0; gi < 136; gi = gi + 1) begin : g_sh1
            assign t1[gi] = (s1 == 2'd0) ? v0[gi] :
                            (s1 == 2'd1) ? ((gi + 1 < 136) ? v0[gi + 1] : 1'b0) :
                            (s1 == 2'd2) ? ((gi + 2 < 136) ? v0[gi + 2] : 1'b0) :
                                           ((gi + 3 < 136) ? v0[gi + 3] : 1'b0);
        end
        for (gi = 0; gi < 136; gi = gi + 1) begin : g_sh2
            assign t2[gi] = (s2 == 2'd0) ? t1[gi] :
                            (s2 == 2'd1) ? ((gi + 4 < 136) ? t1[gi + 4] : 1'b0) :
                            (s2 == 2'd2) ? ((gi + 8 < 136) ? t1[gi + 8] : 1'b0) :
                                           ((gi + 12 < 136) ? t1[gi + 12] : 1'b0);
        end
        for (gi = 0; gi < 136; gi = gi + 1) begin : g_sh3
            assign t3[gi] = (s3 == 2'd0) ? t2[gi] :
                            (s3 == 2'd1) ? ((gi + 16 < 136) ? t2[gi + 16] : 1'b0) :
                            (s3 == 2'd2) ? ((gi + 32 < 136) ? t2[gi + 32] : 1'b0) :
                                           ((gi + 48 < 136) ? t2[gi + 48] : 1'b0);
        end
        for (gi = 0; gi < 136; gi = gi + 1) begin : g_sh4
            assign t4[gi] = (s4 == 2'd0) ? t3[gi] :
                            (s4 == 2'd1) ? ((gi + 64 < 136) ? t3[gi + 64] : 1'b0) :
                            (s4 == 2'd2) ? ((gi + 128 < 136) ? t3[gi + 128] : 1'b0) : 1'b0;
        end
    endgenerate

    // JAM = OR of the bits shifted out: of v0 below the window start w = rshift.
    // A 4-bit block n (n = 0..33) lies entirely below the window when
    // n < w[8:2] and contributes all four bits; the block that holds the
    // window start (n == w[8:2]) contributes its low w[1:0] bits.
    wire [33:0] jam_term, jam_top;
    genvar jn;
    generate
        for (jn = 0; jn < 34; jn = jn + 1) begin : g_jam
            wire jfull = (jn < rshift[8:2]);            // block n entirely below the window
            wire jpart = (jn == rshift[8:2]);           // block n holds the window start
            wire [2:0] jb = v0[4*jn +: 3];
            wire [1:0] js = jfull ? 2'd3 : rshift[1:0]; // how many of the low bits count
            wire jlow = (js == 2'd0) ? 1'b0 :
                        (js == 2'd1) ? jb[0] :
                        (js == 2'd2) ? (jb[0] | jb[1]) : (jb[0] | jb[1] | jb[2]);
            assign jam_term[jn] = (jfull | jpart) & jlow;
            assign jam_top[jn]  = jfull & v0[4*jn + 3];
        end
    endgenerate
    wire jam_c = |{jam_term, jam_top};
    wire [67:0] y_raw = t4[67:0];
    // sticky fold (standard "jam"): everything shifted out is OR-ed into the
    // lowest bit, like the reference engine, so a two's-complement subtraction
    // X - y' of a tiny y' borrows exactly as the reference frame does
    wire [67:0] y_c   = f_shfs ? {y_raw[67:1], y_raw[0] | jam_c} : y_raw;

    // ---------------------------------------------------------------- flags
    // The flags describe the ALU result of the word (with FL).  The ALU
    // operands are registers only (WRF, capture registers, y_r, PROD,
    // immediates, register-backed data-in sources): stack-port operands reach
    // the core through the capture registers (CAP), the shifter or a
    // write-data pass, never the ALU - so the microprogram branch loop
    // control store -> ALU -> flags -> condition -> control store address
    // never starts in the stack file.  The shifter has no flags: its output
    // is registered (WRF, y_r, JAM, sticky) and tested from the register.
    wire s_now = is_adder ? add_r[67] : logic_r[67];
    wire c_now = alu_c;
    // to the condition multiplexer of the top level
    assign zn = z_now;
    assign sn = s_now;
    assign cn = c_now;
    assign zr = zf;
    assign sr = sf_r;
    assign cr = cf;
    // values captured by this word's SF update: the ALU result with FL,
    // otherwise the registered flags
    wire fz    = f_fl ? z_now : zf;
    wire fs    = f_fl ? s_now : sf_r;
    wire fc    = f_fl ? c_now : cf;
    assign fjam = jamf;
    assign fstk  = stk;
    assign flz0  = lz0_f;
    assign floop = (loop != 8'd0);
    // working-exponent test on the WRF B port for the round-pack entry
    // (the A operand carries the frame whose round bits are taken as well)
    assign ftinyb = rwb[67] | ~|rwb;

    // round-increment decision and inexact test on the A operand (frame,
    // significand in 67:4).  The rounding position depends on CW.PC; the
    // sticky bit is the OR of everything below the round bit.
    //   PC = 64: LSB 4, G 3, R 2       PC = 53: LSB 15, G 14, R 13
    //   PC = 24: LSB 44, G 43, R 42
    wire r_lsb = (pc == 2'b00) ? ra[44] : (pc == 2'b10) ? ra[15] : ra[4];
    wire r_g   = (pc == 2'b00) ? ra[43] : (pc == 2'b10) ? ra[14] : ra[3];
    wire r_r   = (pc == 2'b00) ? ra[42] : (pc == 2'b10) ? ra[13] : ra[2];
    wire r_s   = (pc == 2'b00) ? (|ra[41:0]) : (pc == 2'b10) ? (|ra[12:0]) : (ra[1] | ra[0]);
    wire r_any = r_g | r_r | r_s;
    assign frup = (rc == `RC_RN) ? (r_g & (r_r | r_s | r_lsb)) :
                  (rc == `RC_RD) ? (sfr[0] & r_any) :
                  (rc == `RC_RU) ? (~sfr[0] & r_any) : 1'b0;
    assign fany = r_any;

    // ---------------------------------------------------------------- sign flags
    reg       sf_dv;
    reg       sf_dv2;           // second flag of the paired source
    always @* begin
        sf_dv2 = sfr[f_sfd + 3'd1];      // hold
        case (f_sfop)
            `SFOP_1:      sf_dv = 1'b1;
            `SFOP_Z:      sf_dv = fz;
            `SFOP_NZ:     sf_dv = ~fz;
            `SFOP_S:      sf_dv = fs;
            `SFOP_NS:     sf_dv = ~fs;
            `SFOP_C:      sf_dv = fc;
            `SFOP_NC:     sf_dv = ~fc;
            `SFOP_JAM:    sf_dv = fjam;
            `SFOP_NJAM:   sf_dv = ~fjam;
            `SFOP_STK:    sf_dv = fstk;
            `SFOP_ANY4:   sf_dv = sfr[f_sfd] | (|ra[3:0]);
            `SFOP_SIGNA:  sf_dv = sta[79];
            `SFOP_SIGNB:  sf_dv = stb[79];
            `SFOP_SIGNOF: sf_dv = ofd[191];
            `SFOP_XOR:    sf_dv = sfr[f_imm[5:3]] ^ sfr[f_imm[2:0]];
            `SFOP_AND:    sf_dv = sfr[f_imm[5:3]] & sfr[f_imm[2:0]];
            `SFOP_BOP:    sf_dv = stb[79] ^ subm;
            `SFOP_OR:     sf_dv = sfr[f_imm[5:3]] | sfr[f_imm[2:0]];
            `SFOP_NBOP:   sf_dv = ~(stb[79] ^ subm);
            `SFOP_COND:   sf_dv = cond;
            `SFOP_SGNX:   sf_dv = sta[79] ^ stb[79];
            `SFOP_NSGNX:  sf_dv = ~(sta[79] ^ stb[79]);
            `SFOP_CLR:    sf_dv = 1'b0;
            `SFOP_RUP:    sf_dv = frup;
            `SFOP_ANY:    sf_dv = fany;
            `SFOP_RPE:    begin sf_dv = fany; sf_dv2 = 1'b0; end      // SF1 = inexact, SF2 = 0, SF6 = 0
            `SFOP_MEMS:   sf_dv = memsign;
            `SFOP_NSGNB:  sf_dv = ~stb[79];
            `SFOP_EFFSUB: sf_dv = sta[79] ^ stb[79] ^ subm;
            `SFOP_NEFFSUB:sf_dv = ~(sta[79] ^ stb[79] ^ subm);
            `SFOP_RDD:    sf_dv = (rc == `RC_RD);
            default:      sf_dv = 1'b0;
        endcase
    end
    assign sf = sfr;

    // ---------------------------------------------------------------- iterative unit
    // Non-restoring 137-bit recurrence (step 6a, D33):
    //   DIV : dividend loaded pre-shifted right by 1 so step 0 computes R0 - D;
    //         R_next = {R<<1} +/- D (add if R < 0, sub if R >= 0); q = ~R_next[136].
    //   SQRT: radicand in iu_d[135:70] (33 pairs: even sig<<72 in [135:72], odd
    //         sig<<71 in [134:71]); R_next = {R<<2, rad2} +/- {Q, do_add, 1'b1}.
    //         Because FSQRT is 64-bit only (R in [-2^69, +2^69)), bits [136:70]
    //         are sign bits in SQRT mode, so bits [136:72] need no iu_sqrt mux
    //         on sub_a and sub_bv[135:72] is simply ~iu_sqrt & iu_d[135:72].
    //   If R < 0 after the final main step, one fixup cycle restores R += D (or {Q,1}).
    //   In Xilinx synthesis, the 137-bit add/sub and 136-bit zero-remainder test
    //   map onto a 3x DSP48E2 combinational CARRYCASCOUT cascade + PATTERNDETECT
    //   (-228 LUTs vs the as-built restoring carry-chain unit); simulation and
    //   Altera/Quartus use the bit-identical behavioral expression.
    assign iu_busy = iu_run;
    assign iu_rz   = iu_rz_r;
    assign iu_qcc  = iu_q[2:0];

    wire [1:0]   rad2    = (!iu_k[5] || (iu_k == 6'd32)) ?
                           iu_d[135 - {1'b0, iu_k, 1'b0} -: 2] : 2'b00;
    wire         do_add  = iu_r[136];
    wire [136:0] sub_a   = {iu_fix ? iu_r[136:72] : iu_r[135:71],
                            iu_fix ? iu_r[71:0] :
                            iu_sqrt ? {iu_r[69:0], rad2} : {iu_r[70:0], 1'b0}};
    wire [136:0] sub_bv  = {1'b0,
                            iu_d[135:72] & {64{~iu_sqrt}},
                            iu_sqrt ? (iu_fix ? {iu_q[70:0], 1'b1} : {iu_q[69:0], do_add, 1'b1})
                                    : iu_d[71:0]};
`ifdef SYNTHESIS
`ifndef ALTERA_RESERVED_QUARTUS
    wire [143:0] iu_zbus = {{7{sub_a[136]}}, sub_a};
    wire [143:0] iu_xbus = {7'd0, sub_bv};
    wire [3:0]   iu_alu  = do_add ? 4'b0000 : 4'b0011;     // Z + X + cin  or  Z - X - cin
    wire [8:0]   iu_opm  = 9'b00_011_00_11;                // W=0, Z=C, Y=0, X=A:B
    wire [47:0]  iu_p0, iu_p1, iu_p2;
    wire         iu_cc0, iu_cc1;
    wire         iu_pd0, iu_pd1, iu_pd2;

    DSP48E2 #(
        .USE_MULT("NONE"), .USE_SIMD("ONE48"),
        .AREG(0), .BREG(0), .CREG(0), .DREG(0), .ADREG(0), .MREG(0), .PREG(0),
        .ACASCREG(0), .BCASCREG(0), .ALUMODEREG(0), .CARRYINREG(0), .CARRYINSELREG(0),
        .INMODEREG(0), .OPMODEREG(0),
        .USE_PATTERN_DETECT("PATDET"), .PATTERN(48'd0), .MASK(48'd0)
    ) u_iu_dsp0 (
        .CLK(1'b0), .ALUMODE(iu_alu), .OPMODE(iu_opm), .INMODE(5'd0),
        .CARRYINSEL(3'b000), .CARRYIN(1'b0), .CARRYCASCIN(1'b0),
        .A(iu_xbus[47:18]), .B(iu_xbus[17:0]), .C(iu_zbus[47:0]), .D(27'd0),
        .ACIN(30'd0), .BCIN(18'd0), .PCIN(48'd0), .MULTSIGNIN(1'b0),
        .CEA1(1'b0), .CEA2(1'b0), .CEAD(1'b0), .CEALUMODE(1'b0), .CEB1(1'b0), .CEB2(1'b0),
        .CEC(1'b0), .CECARRYIN(1'b0), .CECTRL(1'b0), .CED(1'b0), .CEINMODE(1'b0), .CEM(1'b0), .CEP(1'b0),
        .RSTA(1'b0), .RSTALLCARRYIN(1'b0), .RSTALUMODE(1'b0), .RSTB(1'b0), .RSTC(1'b0),
        .RSTCTRL(1'b0), .RSTD(1'b0), .RSTINMODE(1'b0), .RSTM(1'b0), .RSTP(1'b0),
        .ACOUT(), .BCOUT(), .CARRYOUT(), .MULTSIGNOUT(), .OVERFLOW(),
        .PATTERNBDETECT(), .PCOUT(), .UNDERFLOW(), .XOROUT(),
        .P(iu_p0), .CARRYCASCOUT(iu_cc0), .PATTERNDETECT(iu_pd0)
    );
    DSP48E2 #(
        .USE_MULT("NONE"), .USE_SIMD("ONE48"),
        .AREG(0), .BREG(0), .CREG(0), .DREG(0), .ADREG(0), .MREG(0), .PREG(0),
        .ACASCREG(0), .BCASCREG(0), .ALUMODEREG(0), .CARRYINREG(0), .CARRYINSELREG(0),
        .INMODEREG(0), .OPMODEREG(0),
        .USE_PATTERN_DETECT("PATDET"), .PATTERN(48'd0), .MASK(48'd0)
    ) u_iu_dsp1 (
        .CLK(1'b0), .ALUMODE(iu_alu), .OPMODE(iu_opm), .INMODE(5'd0),
        .CARRYINSEL(3'b010), .CARRYIN(1'b0), .CARRYCASCIN(iu_cc0),
        .A(iu_xbus[95:66]), .B(iu_xbus[65:48]), .C(iu_zbus[95:48]), .D(27'd0),
        .ACIN(30'd0), .BCIN(18'd0), .PCIN(48'd0), .MULTSIGNIN(1'b0),
        .CEA1(1'b0), .CEA2(1'b0), .CEAD(1'b0), .CEALUMODE(1'b0), .CEB1(1'b0), .CEB2(1'b0),
        .CEC(1'b0), .CECARRYIN(1'b0), .CECTRL(1'b0), .CED(1'b0), .CEINMODE(1'b0), .CEM(1'b0), .CEP(1'b0),
        .RSTA(1'b0), .RSTALLCARRYIN(1'b0), .RSTALUMODE(1'b0), .RSTB(1'b0), .RSTC(1'b0),
        .RSTCTRL(1'b0), .RSTD(1'b0), .RSTINMODE(1'b0), .RSTM(1'b0), .RSTP(1'b0),
        .ACOUT(), .BCOUT(), .CARRYOUT(), .MULTSIGNOUT(), .OVERFLOW(),
        .PATTERNBDETECT(), .PCOUT(), .UNDERFLOW(), .XOROUT(),
        .P(iu_p1), .CARRYCASCOUT(iu_cc1), .PATTERNDETECT(iu_pd1)
    );
    DSP48E2 #(
        .USE_MULT("NONE"), .USE_SIMD("ONE48"),
        .AREG(0), .BREG(0), .CREG(0), .DREG(0), .ADREG(0), .MREG(0), .PREG(0),
        .ACASCREG(0), .BCASCREG(0), .ALUMODEREG(0), .CARRYINREG(0), .CARRYINSELREG(0),
        .INMODEREG(0), .OPMODEREG(0),
        .USE_PATTERN_DETECT("PATDET"), .PATTERN(48'd0), .MASK(48'hFF00_0000_0000)
    ) u_iu_dsp2 (
        .CLK(1'b0), .ALUMODE(iu_alu), .OPMODE(iu_opm), .INMODE(5'd0),
        .CARRYINSEL(3'b010), .CARRYIN(1'b0), .CARRYCASCIN(iu_cc1),
        .A(iu_xbus[143:114]), .B(iu_xbus[113:96]), .C(iu_zbus[143:96]), .D(27'd0),
        .ACIN(30'd0), .BCIN(18'd0), .PCIN(48'd0), .MULTSIGNIN(1'b0),
        .CEA1(1'b0), .CEA2(1'b0), .CEAD(1'b0), .CEALUMODE(1'b0), .CEB1(1'b0), .CEB2(1'b0),
        .CEC(1'b0), .CECARRYIN(1'b0), .CECTRL(1'b0), .CED(1'b0), .CEINMODE(1'b0), .CEM(1'b0), .CEP(1'b0),
        .RSTA(1'b0), .RSTALLCARRYIN(1'b0), .RSTALUMODE(1'b0), .RSTB(1'b0), .RSTC(1'b0),
        .RSTCTRL(1'b0), .RSTD(1'b0), .RSTINMODE(1'b0), .RSTM(1'b0), .RSTP(1'b0),
        .ACOUT(), .BCOUT(), .CARRYCASCOUT(), .CARRYOUT(), .MULTSIGNOUT(), .OVERFLOW(),
        .PATTERNBDETECT(), .PCOUT(), .UNDERFLOW(), .XOROUT(),
        .P(iu_p2), .PATTERNDETECT(iu_pd2)
    );
    wire [136:0] r_nxt   = {iu_p2[40:0], iu_p1, iu_p0};
    wire         rz_now  = iu_pd0 & iu_pd1 & iu_pd2;
`else
    wire [136:0] r_nxt   = do_add ? (sub_a + sub_bv) : (sub_a - sub_bv);
    wire         rz_now  = (r_nxt[135:0] == 136'd0);
`endif
`else
    wire [136:0] r_nxt   = do_add ? (sub_a + sub_bv) : (sub_a - sub_bv);
    wire         rz_now  = (r_nxt[135:0] == 136'd0);
`endif
    wire         nb      = ~r_nxt[136];
    wire         iu_last = (iu_cnt == 8'd1);

    // ---------------------------------------------------------------- write data
    // WRF entries take the shifter output (WSRC) or the ALU result; I/O
    // registers always take the ALU result (the shifter output is not
    // forwarded to them: no register-to-register path through the shifter
    // into the I/O registers)
    // The data-in pass (WDPASS = 1: B, 2: A) is selected first: the sources
    // of the write multiplexer are then the pass, the shifter output and the
    // ALU result.
    wire        wd_pass_b  = (f_wdpass == 2'd1);
    wire        wd_pass_a  = (f_wdpass == 2'd2);
    wire [67:0] wd_pass    = ({68{wd_pass_b}} & din_b) | ({68{wd_pass_a}} & din_a);
    wire        wd_is_pass = wd_pass_b | wd_pass_a;
    // is_adder is a select of the same multiplexer (the ALU result is add_r or
    // logic_r): the sum leaves the carry chain through one LUT into the
    // register file; the separate alu_r multiplexer, 68 LUTs in series
    // with it, is gone
    wire [67:0] wd     = wd_is_pass ? wd_pass :
                         f_wsrc     ? y_c    :
                         is_adder   ? add_r  : logic_r;
    // I/O registers: the ALU result or a data-in pass
    wire [67:0] wd_io  = wd_is_pass ? wd_pass :
                         is_adder   ? add_r  : logic_r;
    wire        wrf_we = adv & f_we & (f_dadr < 5'd16) && (f_dadr != {1'b0, `W_ZERO});
    wire        io_we  = adv & f_we & (f_dadr >= 5'd16);

    // ---------------------------------------------------------------- converters
    // f32 / f64 memory operand -> ext80: normal, zero, infinity, NaN with the
    // payload kept (a denormal operand: the microcode routine cvtden*).  
    // IMM[6] = raw NaN: the quiet bit stays as encoded, so the routine's 
    // operand-class dispatch sees a signalling NaN and raises IE (arithmetic / 
    // compare memory forms - the 486 converts such operands like FLD); 
    // FLD forces the quiet bit.
    wire        cvt_raw = f_imm[6];
    wire [79:0] c32 = f32_zero ? {s32, 79'd0} :
                     f32_spec ? ((f32 == 23'd0) ? {s32, 15'h7FFF, 64'h8000000000000000}
                                                : {s32, 15'h7FFF, 1'b1, f32 | {~cvt_raw, 22'd0}, 40'd0}) :
                                {s32, e32x, 1'b1, f32, 40'd0};
    wire [79:0] c64 = f64_zero ? {s64, 79'd0} :
                     f64_spec ? ((f64 == 52'd0) ? {s64, 15'h7FFF, 64'h8000000000000000}
                                                : {s64, 15'h7FFF, 1'b1, f64 | {~cvt_raw, 51'd0}, 11'd0}) :
                                {s64, e64x, 1'b1, f64, 11'd0};
    // The 80387 manual limits the precision control to the results of 
    // ADD / SUB / MUL / DIV / SQRT and the
    // golden model converts the operand exactly, so the operand conversion is
    // exact at every PC; rounding it first was a double rounding, i.e. a 1-ulp
    // error on a 24-bit rounding tie.
    // Stack-port write modes on ONE modified port bus (49.9): WD_STA / WD_STB
    // pass the selected port with the write mode IMM[6:5] (0 as is; 1 infinity
    // form {sign, 7FFF, 1.0}, the sign inverted when IMM[4] and the subtract
    // mode are set; 2 as is with the sign inverted in the subtract mode; 3 as
    // is with the sign := IMM[4]); the quiet-NaN variants force bit 62, the
    // sign-inverting variants (FCHS) invert the sign.  One entry of the
    // write-data multiplexer serves all six;
    wire        st_plain = (f_wdsel == `WD_STA) || (f_wdsel == `WD_STB);
    wire        st_quiet = (f_wdsel == `WD_STA_QUIET) || (f_wdsel == `WD_STB_QUIET);
    wire        st_neg   = (f_wdsel == `WD_STA_NEG) || (f_wdsel == `WD_STB_NEG);
    wire        st_selb  = (f_wdsel == `WD_STB) || (f_wdsel == `WD_STB_QUIET) || (f_wdsel == `WD_STB_NEG);
    wire [79:0] stp      = st_selb ? stb : sta;
    wire        st_inf   = st_plain & (f_imm[6:5] == 2'd1);
    wire [79:0] stp_m    = st_inf                           ? {stp[79] ^ (f_imm[4] & subm), 15'h7FFF, 64'h8000000000000000} :
                           (st_plain & (f_imm[6:5] == 2'd2)) ? {stp[79] ^ subm, stp[78:0]} :
                           (st_plain & (f_imm[6:5] == 2'd3)) ? {f_imm[4], stp[78:0]} :
                           {stp[79] ^ st_neg, stp[78:63], (stp[62] | st_quiet), stp[61:0]};
    wire        st_any   = st_plain || st_quiet || st_neg;

    // assembled result {SF[SFD], WRF[B][14:0], WRF[A][67:4]}; IMM[5:4] = 01:
    // precision mask, zero exponent, underflow-mode and tiny-unwrapped fields
    wire        amode  = (f_imm[5:4] == 2'b01);
    // (the frame comes from WRF[A], never from a data-in operand: this path
    // ends in the stack file and the tag word)
    wire [63:0] as_sig = amode ? (rwa[67:4] & pcmask[67:4]) : rwa[67:4];
    wire        as_ufl = sfr[2] & um;
    wire        as_sig0 = (as_sig == 64'd0);
    reg  [14:0] as_exp;
    always @* begin
        as_exp = rwb[14:0];
        if (amode) begin
            if (as_ufl)                    as_exp = {14'd0, rwa[67]};
            else if (as_sig0)              as_exp = 15'd0;
        end
    end

    assign wdata =
        st_any                     ? stp_m :
        (f_wdsel == `WD_MEM)       ? mem :
        (f_wdsel == `WD_CVT32)     ? c32 :
        (f_wdsel == `WD_CVT64)     ? c64 :
        (f_wdsel == `WD_PZERO)     ? 80'd0 :
        (f_wdsel == `WD_XTMP)      ? xtmp :
        (f_wdsel == `WD_OF80)      ? {ofd[191], ofd[173:159], ofd[94:31]} :
        (f_wdsel == `WD_QNAN)      ? `QNAN_INDEF :
        (f_wdsel == `WD_ZERO)      ? {sfr[f_sfd], 79'd0} :
        (f_wdsel == `WD_CC)        ? {76'd0, cc} :
        (f_wdsel == `WD_F32)       ? {48'b0, sfr[f_sfd], rwb[7:0], rwa[66:44]} :
        (f_wdsel == `WD_F64)       ? {16'b0, sfr[f_sfd], rwb[10:0], rwa[66:15]} :
        (f_wdsel == `WD_IUCC)      ? {77'd0, iu_q[2:0]} :
                                     {sfr[f_sfd], as_exp, as_sig};

    assign wda = st_any & ~st_selb;
    assign wdb = st_any &  st_selb;

    // x87 tag of an 80-bit value
    function [1:0] tagof;
        input [79:0] v;
        begin
            tagof = (v[78:64] == 15'h7FFF)   ? `TAG_SPECIAL :
                    (v[78:64] != 15'd0)      ? `TAG_VALID   :
                    (v[63:0] == 64'd0)       ? `TAG_ZERO    : `TAG_SPECIAL;
        end
    endfunction

    // x87 tag of the stack write data.  It is selected per write mode from
    // tags that are formed on the sources themselves - registers (mem,
    // xtmp, the operand file), register-backed converter outputs, constants -
    // and never taken from the 80-bit write-data multiplexer: the
    // multiplexer (and for the assembled result the exponent adder) must not
    // sit in series with the tag compare between the control store and the
    // tag word.  The stack-port modes take the tag of the port fields (the
    // sign / quiet variants keep the exponent field; "infinity form" is
    // always special) - one tag for the six modes of the modified port bus
    wire [1:0] tag_sta = (sta[78:64] == 15'h7FFF) ? `TAG_SPECIAL :
                         (sta[78:64] != 15'd0)    ? `TAG_VALID   :
                         (sta[63:0] == 64'd0)     ? `TAG_ZERO    : `TAG_SPECIAL;
    wire [1:0] tag_stb = (stb[78:64] == 15'h7FFF) ? `TAG_SPECIAL :
                         (stb[78:64] != 15'd0)    ? `TAG_VALID   :
                         (stb[63:0] == 64'd0)     ? `TAG_ZERO    : `TAG_SPECIAL;
    wire [1:0] tag_st  = st_inf ? `TAG_SPECIAL : (st_selb ? tag_stb : tag_sta);
    // tag of the assembled result {SF[SFD], as_exp, as_sig}
    wire        as_e_all1 = (rwb[14:0] == 15'h7FFF);
    wire        as_e_zero = (rwb[14:0] == 15'd0);
    wire [1:0]  as_tag = (amode & as_ufl)  ? (rwa[67] ? `TAG_VALID : (as_sig0 ? `TAG_ZERO : `TAG_SPECIAL)) :
                         (amode & as_sig0) ? `TAG_ZERO :
                         as_e_all1         ? `TAG_SPECIAL :
                         as_e_zero         ? (as_sig0 ? `TAG_ZERO : `TAG_SPECIAL) :
                                             `TAG_VALID;
    // tags of the converter outputs from the converters' own class bits: a
    // denormal is normalised (non-zero exponent), an exponent-all-ones
    // operand is NaN / infinity (the conversion is exact at every PC)
    wire [1:0]  tag_c32 = f32_zero ? `TAG_ZERO : f32_spec ? `TAG_SPECIAL : `TAG_VALID;
    wire [1:0]  tag_c64 = f64_zero ? `TAG_ZERO : f64_spec ? `TAG_SPECIAL : `TAG_VALID;
    reg  [1:0] wtag_c;
    always @* begin
        case (f_wdsel)
            `WD_STA, `WD_STB, `WD_STA_QUIET, `WD_STB_QUIET, `WD_STA_NEG, `WD_STB_NEG:
                                              wtag_c = tag_st;
            `WD_MEM:                              wtag_c = tagof(mem);
            `WD_CVT32:                            wtag_c = tag_c32;
            `WD_CVT64:                            wtag_c = tag_c64;
            `WD_PZERO:                            wtag_c = `TAG_ZERO;
            `WD_QNAN:                             wtag_c = `TAG_SPECIAL;
            `WD_ZERO:                             wtag_c = `TAG_ZERO;
            `WD_XTMP:                             wtag_c = tagof(xtmp);
            `WD_OF80:                             wtag_c = tagof({ofd[191], ofd[173:159], ofd[94:31]});
            `WD_CC:                               wtag_c = tagof({76'd0, cc});
            `WD_F32:                              wtag_c = tagof({48'b0, sfr[f_sfd], rwb[7:0], rwa[66:44]});
            `WD_F64:                              wtag_c = tagof({16'b0, sfr[f_sfd], rwb[10:0], rwa[66:15]});
            `WD_IUCC:                             wtag_c = tagof({77'd0, iu_q[2:0]});
            default:                              wtag_c = as_tag;      // WD_ASSEMBLED
        endcase
    end
    assign wtag = wtag_c;

    // operand file write port
    assign of_we = adv & (f_fx == `FX_OFWR);
    assign of_wa = ofw;
    assign of_wd = {ofd_es[32], ofd_es[31:0], ofd_hi[67:4], ofd_lo[67:4], 31'd0};
    assign of_ra = ofa;

    // ---------------------------------------------------------------- sequential
    integer wi;
    initial begin
        for (wi = 0; wi < 16; wi = wi + 1) begin
            wrf0[wi] = 68'd0;
            wrf1[wi] = 68'd0;
        end
    end

    `FPU_DSP wire [127:0] prod_c = ma * mb;

    // next value of the shift-amount register (12-bit signed, saturated).
    // The value fits when its upper 57 bits are all zero or all one - i.e.
    // all equal to the sign bit: one compare of wd_io with its own sign
    // extension (57 XNOR, one LUT level of five bits each and the tree), the
    // select of the saturated value folded into the last tree level;
    // the two parallel compares and the separate select were one level more
    // between the ALU result and this register.
    (* keep = "true" *) wire sh_fits = (wd_io[67:11] == {57{wd_io[67]}});
    wire [11:0] sh_n = sh_fits ? wd_io[11:0] : (wd_io[67] ? 12'h800 : 12'h7FF);   // -2048 / +2047
    // Window starts of the shifter from the registered shift amount, formed
    // at use: right shift of the low word: window start = SHREG (255
    // from 136 on); left shift of the A operand: window start = 68 - SHREG (0
    // from 68 on).  They used to be registered next to SHREG, which put the
    // saturation comparators and the subtractor between the write data and
    // two registers - six logic levels after the 68-bit adder on a path that
    // starts in the control store.  From the register they are ready long
    // before the microword selects the source.  Until the first IO_SHREG
    // write both are 68 (no shift), the reset state of the former shpw /
    // shpwn registers; a written shift amount of 0 gives 0 / 68 as before.
    assign shpw  = ~shreg_set ? 9'd68 :
                   (shreg[11:8] != 4'd0 || shreg[7:0] >= 8'd136) ? 9'd255 : {1'b0, shreg[7:0]};
    assign shpwn = ~shreg_set ? 9'd68 :
                   (shreg[11:8] != 4'd0 || shreg[7:0] >= 8'd68)  ? 9'd0   : 9'd68 - {1'b0, shreg[7:0]};

    always @(posedge clk) begin
        if (!rst_n) begin
            ofa <= 7'd0; ofw <= 7'd0;
            ofd_hi <= 68'd0; ofd_lo <= 68'd0; ofd_es <= 68'd0;
            shreg <= 12'd0; shreg_set <= 1'b0; lzpw <= 9'd0; loop <= 8'd0;
            ca <= 68'd0; cb <= 68'd0;
            ma <= 64'd0; mb <= 64'd0; prod <= 128'd0;
            y_r <= 68'd0; jamf <= 1'b0; stk <= 1'b0;
            zf <= 1'b0; sf_r <= 1'b0; cf <= 1'b0;
            lzc_r <= 7'd68; lz0_f <= 1'b1;
            sfr <= 8'd0;
            iu_r <= 137'd0; iu_d <= 136'd0; iu_q <= 136'd0;
            iu_cnt <= 8'd0; iu_k <= 6'd0;
            iu_run <= 1'b0; iu_fix <= 1'b0; iu_sqrt <= 1'b0; iu_fold <= 1'b0;
            iu_rz_r <= 1'b0;
        end else begin
            // the iterative unit keeps its own time once started
            if (adv) begin
                // WRF write (the constant-zero entry is never written)
                if (wrf_we) begin
                    wrf0[f_dadr[3:0]] <= wd;
                    wrf1[f_dadr[3:0]] <= wd;
                end
                // I/O register write
                if (io_we) begin
                    case (f_dadr)
                        `IO_OFA:     ofa      <= wd_io[6:0];
                        `IO_OFW:     ofw      <= wd_io[6:0];
                        `IO_OFD_HI:  ofd_hi   <= wd_io;
                        `IO_OFD_LO:  ofd_lo   <= wd_io;
                        `IO_OFD_ES:  ofd_es   <= wd_io;
                        `IO_IUR_LO:  iu_r[67:0]   <= wd_io;
                        `IO_IUR_HI:  iu_r[135:68] <= wd_io;
                        `IO_IUD_LO:  iu_d[67:0]   <= wd_io;
                        `IO_IUD_HI:  iu_d[135:68] <= wd_io;
                        // the shift amount is a 12-bit signed value: saturate
                        // the shift amount is a 12-bit value (negative values
                        // saturate to -2048); its window starts are stored with
                        // it: right shift of the low word by SHREG = SHREG
                        // (unsigned, 255 from 136 on), left shift of the A
                        // operand by SHREG = 68 - SHREG (0 from 68 on)
                        `IO_SHREG:   begin
                            shreg    <= sh_n;
                            shreg_set <= 1'b1;
                        end
                        `IO_LOOP:    loop     <= wd_io[7:0];
                        default: ;
                    endcase
                end
                // flags
                if (f_fl) begin
                    zf   <= z_now;
                    sf_r <= s_now;
                    cf   <= c_now;
                end
                // capture registers: CA / CB <- data-in A / B (swapped in the
                // swap mode, so that CA is always the "a" operand)
                if (f_cap[0]) ca <= swcap ? din_b : din_a;
                if (f_cap[1]) cb <= swcap ? din_a : din_b;
                // shifter
                if (f_shen) begin
                    y_r  <= y_c;
                    jamf <= jam_c;
                end
                if (f_shstk)
                    stk <= stk | jam_c;
                lzc_r <= lzc_now;
                lzpw  <= 9'd68 - {2'b0, lzc_now};
                lz0_f <= (lzc_now == 7'd68);
                // sign flags (SFOP_0 = hold); the paired source writes SF2
                // and SF6 as well (round-pack entry)
                if (f_sfop != `SFOP_0) begin
                    sfr[f_sfd] <= sf_dv;
                    if (f_sfop == `SFOP_RPE) begin
                        sfr[2] <= sf_dv2;
                        sfr[6] <= 1'b0;
                    end
                end
                // multiplier operand registers (the product follows by itself)
                if (f_mul) begin
                    ma <= ra[67:4];
                    mb <= vlow[67:4];
                end
                // iterative unit start (IMM[7:0] == 0: dynamic step count from IO_LOOP)
                if (f_fx == `FX_IUGO_DIV || f_fx == `FX_IUGO_SQRT || f_fx == `FX_IUGO_PREM) begin
                    iu_cnt    <= (f_imm[7:0] == 8'd0) ? loop : f_imm[7:0];
                    iu_k      <= 6'd0;
                    iu_q      <= 136'd0;
                    iu_r[136] <= 1'b0;
                    iu_run    <= (f_imm[7:0] == 8'd0) ? (loop != 8'd0) : 1'b1;
                    iu_fix   <= 1'b0;
                    iu_sqrt  <= (f_fx == `FX_IUGO_SQRT);
                    iu_fold  <= (f_fx != `FX_IUGO_PREM);
                    if (f_imm[12]) begin              // low words start clear
                        iu_r[67:0] <= 68'd0;
                        iu_d[67:0] <= 68'd0;
                    end
                end
            end
            if (iu_run) begin
                if (iu_fix) begin
                    iu_r    <= r_nxt;
                    iu_rz_r <= rz_now;
                    if (iu_fold & ~rz_now)
                        iu_q[0] <= 1'b1;
                    iu_fix  <= 1'b0;
                    iu_run  <= 1'b0;
                end else begin
                    iu_r    <= r_nxt;
                    iu_cnt  <= iu_cnt - 8'd1;
                    if (iu_k != 6'd33)
                        iu_k <= iu_k + 6'd1;
                    if (iu_last) begin
                        if (r_nxt[136]) begin
                            iu_q   <= {iu_q[134:0], 1'b0};
                            iu_fix <= 1'b1;
                        end else begin
                            iu_q    <= {iu_q[134:0], 1'b1 | (iu_fold & ~rz_now)};
                            iu_rz_r <= rz_now;
                            iu_run  <= 1'b0;
                        end
                    end else begin
                        iu_q <= {iu_q[134:0], nb};
                    end
                end
            end
            prod <= prod_c;
        end
    end

endmodule
