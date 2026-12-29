// ============================================================================
// fpu_seq.v - v2 microprogram sequencer
//
// The control store is a 2048 x 144 block RAM (8 x RAMB36 in the 2K x 18
// configuration) whose registered output IS the
// microinstruction register: every word executes in the cycle after it is
// addressed, and branches carry no penalty (the next address is computed
// combinationally from the executing word and the condition value).
//
//   start : the top level accepted a command in this cycle; the word at
//           `entry` is fetched and executes in the next cycle
//   adv   : the executing word completes in this cycle (0 while a WAIT
//           resource is busy and in the idle / done cycles, so a stalled word
//           is never executed twice)
//
// NEXT is the fall-through address (and the LINK value on CALL).  BCOND = 0
// means "never branch"; otherwise the branch to BADDR (plus the dispatch
// index of the operand classes with JDISP), or to the link register selected
// by the call level when BLINK, is taken when `cond` is true.  CALL stores
// NEXT into the link register of its level when taken.
//
// `uw` has no reset on purpose: a reset on the RAM output would keep the
// store from being mapped to block RAM.  The top level ignores `uw` unless a
// microprogram is running.
// ============================================================================
`timescale 1ns/1ps
`include "fpu_def.v"

module fpu_seq (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        adv,
    input  wire        start,
    input  wire [11:0] entry,
    input  wire        do_br,
    input  wire [3:0]  didx,          // dispatch index (FUC_JDISP)
    output wire [143:0] uw,
    output reg  [11:0] link,
    output reg  [11:0] link2,
    output reg  [11:0] link3,
    output reg  [11:0] link4
);

    // ---- the control store in two block RAMs, split by the consumer of the bits ----------
    // On Altera the fitter spreads the blocks of one memory over several M10K columns;
    // the two loops of the sequencer (store -> stack port -> condition -> store address,
    // store -> FX -> TOP -> stack address) are short only when their microword bits come
    // from blocks that sit together.  store_a holds those bits (NEXT..FL, IMM/IMS,
    // STKA..FX, CLS..FALL), store_b the datapath fields (AADR..SHB, SHAMT..SFOP, WDSEL);
    // both are read at the same address and `uw` is reassembled from their registered
    // outputs - the microword layout (fpu_def.v) and fpu_ucode.hex are unchanged.
    localparam NA1 = 144 - `FUC_SA_CLS_LO;                    // CLS..FALL      20
    localparam NA2 = `FUC_SA_FX_HI - `FUC_SA_STKA_LO + 1;    // STKA..FX       11
    localparam NA3 = `FUC_IMS - `FUC_SA_IMM_LO + 1;          // IMM, IMS       17
    localparam NA4 = `FUC_FL + 1;                            // NEXT..FL       35
    localparam NB1 = `FUC_SB_WDSEL_HI - `FUC_SB_WDSEL_LO + 1;// WDSEL           5
    localparam NB2 = `FUC_SB_SFOP_HI - `FUC_SB_SHAMT_LO + 1; // SHAMT..SFOP    15
    localparam NB3 = `FUC_SB_SHB_HI - `FUC_SB_AADR_LO + 1;   // AADR..SHB      41
    localparam WA  = NA1 + NA2 + NA3 + NA4;                   // 83
    localparam WB  = NB1 + NB2 + NB3;                         // 61

    reg [143:0] store_img [0:4095];            // the image: split at initialisation only
    `FPU_RAM_BLOCK reg [WA-1:0] store_a [0:4095];
    `FPU_RAM_BLOCK reg [WB-1:0] store_b [0:4095];
    reg [WA-1:0] uw_a;
    reg [WB-1:0] uw_b;
    integer i;
    initial begin
        $readmemh("fpu_ucode.hex", store_img);
        for (i = 0; i < 4096; i = i + 1) begin
            store_a[i] = {store_img[i][143:`FUC_SA_CLS_LO], store_img[i][`FUC_SA_FX_HI:`FUC_SA_STKA_LO],
                          store_img[i][`FUC_IMS:`FUC_SA_IMM_LO], store_img[i][`FUC_FL:0]};
            store_b[i] = {store_img[i][`FUC_SB_WDSEL_HI:`FUC_SB_WDSEL_LO],
                          store_img[i][`FUC_SB_SFOP_HI:`FUC_SB_SHAMT_LO],
                          store_img[i][`FUC_SB_SHB_HI:`FUC_SB_AADR_LO]};
        end
    end
    assign uw = {uw_a[WA-1:WA-NA1],                 // CLS..FALL
                 uw_b[WB-1:WB-NB1],                 // WDSEL
                 uw_a[WA-NA1-1:WA-NA1-NA2],         // STKA..FX
                 uw_b[WB-NB1-1:WB-NB1-NB2],         // SHAMT..SFOP
                 uw_a[WA-NA1-NA2-1:WA-NA1-NA2-NA3], // IMM, IMS
                 uw_b[WB-NB1-NB2-1:0],              // AADR..SHB
                 uw_a[NA4-1:0]};                    // NEXT..FL

    wire [11:0] f_next  = uw[`FUC_NEXT];
    wire [11:0] f_baddr = uw[`FUC_BADDR];
    wire        f_blink = uw[`FUC_BLINK];
    wire [6:0]  f_bcond = uw[`FUC_BCOND];
    wire        f_call  = uw[`FUC_CALL];

    // Call Level: 0 = LINK (top-level routines), 1 = LINK2, 2 = LINK3, 3 = LINK4
    wire [1:0]  f_lvl   = uw[`FUC_LVL];
    wire [11:0] ret_adr = (f_lvl == 2'd0) ? link  : (f_lvl == 2'd1) ? link2 :
                          (f_lvl == 2'd2) ? link3 : link4;
    wire [11:0] jtarget   = f_baddr + {8'd0, didx};
    // The target of a taken branch depends on the microword, the link
    // registers and the dispatch index only: kept outside the late do_br mux
    // so that do_br meets the control-store address in a single LUT5 level (T16)
    (* keep = "true" *) wire [11:0] br_target = f_blink ? ret_adr : (uw[`FUC_JDISP] ? jtarget : f_baddr);
    wire [11:0] raddr     = start ? entry : (do_br ? br_target : f_next);
    wire        ren       = start | adv;

    always @(posedge clk) begin
        if (ren) begin
            uw_a <= store_a[raddr];
            uw_b <= store_b[raddr];
            if (adv & f_call & do_br) begin
                case (f_lvl)
                    2'd0:    link  <= f_next;
                    2'd1:    link2 <= f_next;
                    2'd2:    link3 <= f_next;
                    default: link4 <= f_next;
                endcase
            end
        end
        if (!rst_n) begin
            link  <= 12'd0;
            link2 <= 12'd0;
            link3 <= 12'd0;
            link4 <= 12'd0;
        end
    end

endmodule
