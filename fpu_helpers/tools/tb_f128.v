// ============================================================================
// tb_f128.v - Step 11 unit testbench for v2 microcoded f128 primitives
//
// Instantiates the real fpu80487 DUT (zero RTL test hooks, zero test opcodes)
// and invokes each f128 microcode subroutine at its listing address with all
// link registers seeded to the single-word `fnop` DONE address.
//
// Checks bit-exact sign, exponent, significand (and flags/quadrant) against
// expected vectors generated from compiled Bochs 3.1 libx87gold.a.
//
// Usage (run from rtl/ao486/fpu so $readmemh finds fpu_ucode.hex / fpu_opfile.hex):
//   vvp tb_f128.vvp +VECTORS=vec.hex +A_DONE=<dec> +A_ENTRY=<dec>
// ============================================================================
`timescale 1ns/1ps
`include "fpu_def.v"

module tb_f128;

    reg clk;
    reg rst_n;
        reg [143:0] img;                                            // a control-store word
initial begin
        clk = 1'b0;
        forever #5 clk = ~clk;
    end

    reg         fpu_enable;
    reg         cmd_start;
    reg  [10:0] cmd_fop;
    reg  [79:0] cmd_operand;
    reg  [31:0] cmd_ip;
    reg  [31:0] cmd_dp;
    wire        fpu_busy;
    wire        fpu_done;
    wire [79:0] result;
    wire [15:0] status_word;
    wire [15:0] control_word;
    wire [15:0] tag_word;
    wire [10:0] fop_code;
    wire [31:0] last_ip;
    wire [31:0] last_dp;
    wire        fpu_irq;
    reg  [3:0]  aux_addr;
    reg         aux_wr;
    reg  [79:0] aux_wdata;
    wire [79:0] aux_rdata;

    fpu80487 dut (
        .clk (clk), .rst_n (rst_n), .fpu_enable (fpu_enable),
        .cmd_start (cmd_start), .cmd_fop (cmd_fop), .cmd_operand (cmd_operand),
        .cmd_ip (cmd_ip), .cmd_dp (cmd_dp),
        .busy (fpu_busy), .done (fpu_done), .result (result),
        .status_word (status_word), .control_word (control_word),
        .tag_word (tag_word), .fop_code (fop_code),
        .last_ip (last_ip), .last_dp (last_dp), .irq (fpu_irq),
        .aux_addr (aux_addr), .aux_wr (aux_wr), .aux_wdata (aux_wdata),
        .aux_rdata (aux_rdata)
    );

    reg [1023:0] vec_file;
    integer a_done, a_entry;
    integer fd, code, nvec, nfail, cyc, min_c, max_c, tot_c;
    integer max_print;

    integer op;
    reg [15:0] cw_in;
    reg        a_s, b_s, c_s, e_s;
    reg [31:0] a_e, b_e, c_e, e_e;
    reg [63:0] a_hi, a_lo, b_hi, b_lo, c_hi, c_lo, e_hi, e_lo;

    reg        g_s;
    reg [31:0] g_e;
    reg [63:0] g_hi, g_lo;
    reg        mismatch;
    integer    k;

    task set_wrf(input [3:0] idx, input [67:0] val);
        begin
            dut.u_core.wrf0[idx] = val;
            dut.u_core.wrf1[idx] = val;
        end
    endtask

    initial begin
        if (!$value$plusargs("VECTORS=%s", vec_file)) begin
            $display("ERROR: missing +VECTORS=");
            $finish;
        end
        if (!$value$plusargs("A_DONE=%d", a_done)) begin
            $display("ERROR: missing +A_DONE=");
            $finish;
        end
        if (!$value$plusargs("A_ENTRY=%d", a_entry)) begin
            $display("ERROR: missing +A_ENTRY=");
            $finish;
        end
        if (!$value$plusargs("MAXPRINT=%d", max_print))
            max_print = 10;

        fpu_enable  = 1'b1;
        cmd_start   = 1'b0;
        cmd_fop     = 11'd0;
        cmd_operand = 80'd0;
        cmd_ip      = 32'd0;
        cmd_dp      = 32'd0;
        aux_addr    = 4'd0;
        aux_wr      = 1'b0;
        aux_wdata   = 80'd0;
        rst_n       = 1'b0;
        repeat (4) @(posedge clk);
        rst_n = 1'b1;
        repeat (2) @(posedge clk);

        fd = $fopen(vec_file, "r");
        if (fd == 0) begin
            $display("ERROR: cannot open %0s", vec_file);
            $finish;
        end

        nvec  = 0;
        nfail = 0;
        min_c = 1000000;
        max_c = 0;
        tot_c = 0;

        while (!$feof(fd)) begin
            code = $fscanf(fd, "%x %x %x %x %x %x %x %x %x %x %x %x %x %x %x %x %x %x\n",
                           op, cw_in,
                           a_s, a_e, a_hi, a_lo,
                           b_s, b_e, b_hi, b_lo,
                           c_s, c_e, c_hi, c_lo,
                           e_s, e_e, e_hi, e_lo);
            if (code == 18) begin
                nvec = nvec + 1;
                @(negedge clk);
                // Clear core & sequencer state cleanly before each vector
                for (k = 0; k < 16; k = k + 1) set_wrf(k[3:0], 68'd0);
                dut.u_core.sfr   = 8'd0;
                dut.u_core.zf    = 1'b0;
                dut.u_core.sf_r  = 1'b0;
                dut.u_core.cf    = 1'b0;
                dut.u_core.jamf  = 1'b0;
                dut.u_core.stk   = 1'b0;
                dut.cw           = cw_in;
                dut.sw           = 16'd0;
                dut.fl_ie        = 1'b0;
                dut.fl_de        = 1'b0;
                dut.fl_ze        = 1'b0;
                dut.fl_oe        = 1'b0;
                dut.fl_ue        = 1'b0;
                dut.fl_pe        = 1'b0;
                dut.fl_sf        = 1'b0;
                dut.swapm        = 1'b0;
                dut.subm         = 1'b0;
                dut.dstm         = 2'd0;
                dut.pcfm         = 2'd0;
                dut.memc         = 80'd0;

                // Load operands per op ABI
                if (op == 5 || op == 6 || op == 7) begin
                    set_wrf(`W_F0, {a_hi, 4'b0});
                    set_wrf(`W_F1, {a_lo, 4'b0});
                    set_wrf(`W_T4, {{36{a_e[31]}}, a_e});
                    dut.u_core.sfr[0] = a_s;
                end else if (op == 8) begin
                    // EvalPoly(x, exp_arr[0..15], 16)  (minimax table, 57)
                    set_wrf(`W_A0, {a_hi, 4'b0});
                    set_wrf(`W_A1, {a_lo, 4'b0});
                    set_wrf(`W_T1, {36'd0, a_e});
                    dut.u_core.sfr[1] = a_s;
                    set_wrf(`W_T2, 68'd0);      // table base = 0
                    set_wrf(`W_T3, 68'd16);     // n = PA_EXP_N = 16
                end else begin
                    set_wrf(`W_A0, {a_hi, 4'b0});
                    set_wrf(`W_A1, {a_lo, 4'b0});
                    set_wrf(`W_T1, {36'd0, a_e});
                    dut.u_core.sfr[1] = a_s;
                    set_wrf(`W_B0, {b_hi, 4'b0});
                    set_wrf(`W_B1, {b_lo, 4'b0});
                    set_wrf(`W_T2, {36'd0, b_e});
                    dut.u_core.sfr[2] = b_s;
                    if (op == 1) begin
                        set_wrf(`W_C0, {c_hi, 4'b0});
                        set_wrf(`W_C1, {c_lo, 4'b0});
                        set_wrf(`W_T3, {36'd0, c_e});
                        dut.u_core.sfr[3] = c_s;
                    end
                end

                // Seed all 4 link registers to `fnop` DONE word and launch entry word
                dut.u_seq.link  = a_done[11:0];
                dut.u_seq.link2 = a_done[11:0];
                dut.u_seq.link3 = a_done[11:0];
                dut.u_seq.link4 = a_done[11:0];
                // launch entry word: uw is reassembled from the two halves of the control store
                // (store_a / store_b, fpu_seq.v), so the two registered halves are seeded
                img = dut.u_seq.store_img[a_entry[11:0]];
                dut.u_seq.uw_a = {img[143:`FUC_SA_CLS_LO], img[`FUC_SA_FX_HI:`FUC_SA_STKA_LO],
                                  img[`FUC_IMS:`FUC_SA_IMM_LO], img[`FUC_FL:0]};
                dut.u_seq.uw_b = {img[`FUC_SB_WDSEL_HI:`FUC_SB_WDSEL_LO], img[`FUC_SB_SFOP_HI:`FUC_SB_SHAMT_LO],
                                  img[`FUC_SB_SHB_HI:`FUC_SB_AADR_LO]};
                dut.busy_r      = 1'b1;
                dut.done_r      = 1'b0;

                cyc = 0;
                while (!fpu_done && cyc < 5000) begin
                    @(posedge clk);
                    cyc = cyc + 1;
                end
                if (!fpu_done) begin
                    $display("HANG vec=%0d op=%0d a=%x:%08x:%016x:%016x", nvec, op, a_s, a_e, a_hi, a_lo);
                    $finish;
                end
                // Wait one cycle for done_r to clear back to idle
                @(posedge clk);

                if (cyc < min_c) min_c = cyc;
                if (cyc > max_c) max_c = cyc;
                tot_c = tot_c + cyc;

                mismatch = 1'b0;
                if (op == 6) begin
                    g_s  = 1'b0;
                    g_e  = {26'd0, dut.sw[5:0]};
                    g_hi = {48'd0, dut.memc[79:64]};
                    g_lo = dut.memc[63:0];
                    if ((g_e !== e_e) || (g_hi !== e_hi) || (g_lo !== e_lo))
                        mismatch = 1'b1;
                end else if (op == 7) begin
                    g_s  = dut.u_core.sfr[0];
                    g_e  = {30'd0, dut.u_core.wrf0[`W_T3][1:0]};
                    g_hi = dut.u_core.wrf0[`W_F0][67:4];
                    g_lo = dut.u_core.wrf0[`W_F1][67:4];
                    if ((g_s !== e_s) || (g_e !== e_e) || (g_hi !== e_hi) || (g_lo !== e_lo))
                        mismatch = 1'b1;
                end else begin
                    g_s  = dut.u_core.sfr[0];
                    g_e  = {17'd0, dut.u_core.wrf0[`W_T4][14:0]};
                    g_hi = dut.u_core.wrf0[`W_F0][67:4];
                    g_lo = dut.u_core.wrf0[`W_F1][67:4];
                    if ((g_s !== e_s) || (g_e !== e_e) || (g_hi !== e_hi) || (g_lo !== e_lo))
                        mismatch = 1'b1;
                end

                if (mismatch) begin
                    nfail = nfail + 1;
                    if (nfail <= max_print) begin
                        $display("FAIL vec=%0d op=%0d cw=%04x got=%x:%08x:%016x:%016x exp=%x:%08x:%016x:%016x",
                                 nvec, op, cw_in, g_s, g_e, g_hi, g_lo, e_s, e_e, e_hi, e_lo);
                        $display("     A=%x:%08x:%016x:%016x B=%x:%08x:%016x:%016x C=%x:%08x:%016x:%016x",
                                 a_s, a_e, a_hi, a_lo, b_s, b_e, b_hi, b_lo, c_s, c_e, c_hi, c_lo);
                    end
                end
            end
        end
        $fclose(fd);
        $display("F128_TEST vectors=%0d fail=%0d cyc_min=%0d cyc_max=%0d cyc_avg=%0d",
                 nvec, nfail, min_c, max_c, (nvec > 0) ? (tot_c / nvec) : 0);
        $finish;
    end

endmodule
