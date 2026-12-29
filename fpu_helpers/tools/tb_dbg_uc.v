`timescale 1ns/1ps
`include "fpu_def.v"
// single-vector microcode debug bench with replay of the preceding vectors of a
// stimulus file (FPU_LUT_reduction.md 50).  Compiled and run by tools/dbg_uc.sh:
//   tools/dbg_uc.sh <stim_dir> <stim> <line> [from]
// replays lines <from>..<line> without tracing (so that stack, TOP, tags and
// control word are realistic) and traces every cycle of line <line>: the
// microword address (annotated with the listing by dbg_uc.sh), its branch
// fields, the WRF registers A0 A1 B0 B1 F0 T4, the SF flags, the ALU and
// shifter values, the flags, the capture registers, the stack ports, the
// converters, the multiplier and the iterative unit.
module dbg_tb;
    reg clk = 0, rst_n = 0, fpu_enable = 0, cmd_start = 0;
    reg [10:0] cmd_fop = 0; reg [79:0] cmd_operand = 0; reg [31:0] cmd_ip = 0, cmd_dp = 0;
    wire busy, done, irq; wire [79:0] result; wire [15:0] sw, cw, tw; wire [10:0] fop_code; wire [31:0] ip, dp;
    reg [3:0] aux_addr = 0; reg aux_wr = 0; reg [79:0] aux_wdata = 0; wire [79:0] aux_rdata;
    fpu80487 dut (.clk(clk), .rst_n(rst_n), .fpu_enable(fpu_enable), .cmd_start(cmd_start), .cmd_fop(cmd_fop),
        .cmd_operand(cmd_operand), .cmd_ip(cmd_ip), .cmd_dp(cmd_dp), .busy(busy), .done(done), .result(result),
        .status_word(sw), .control_word(cw), .tag_word(tw), .fop_code(fop_code), .last_ip(ip), .last_dp(dp), .irq(irq),
        .aux_addr(aux_addr), .aux_wr(aux_wr), .aux_wdata(aux_wdata), .aux_rdata(aux_rdata));
    always #5 clk = ~clk;

    integer cyc = 0;
    reg trace = 1;
    reg [11:0] addr_r = 0;
    always @(posedge clk) addr_r <= dut.u_seq.raddr;
    // the listing note of the executing word (labels), for reference
    always @(posedge clk) if (busy && trace) begin
        cyc = cyc + 1;
        $display("cyc %0d [%0d] next=%0d baddr=%0d bc=%0d didx=%0d cond=%b call=%b blink=%b | A0=%h A1=%h B0=%h B1=%h F0=%h T4=%h sf=%02h shreg=%0d | ZSC(reg)=%b%b%b | sta=%h stb=%h",
            cyc, addr_r, dut.uw[`FUC_NEXT], dut.uw[`FUC_BADDR], dut.uw[`FUC_BCOND], dut.didx, dut.cond,
            dut.uw[`FUC_CALL], dut.uw[`FUC_BLINK],
            dut.u_core.wrf0[4'd4], dut.u_core.wrf0[4'd5], dut.u_core.wrf0[4'd6], dut.u_core.wrf0[4'd7],
            dut.u_core.wrf0[4'd0], dut.u_core.wrf0[4'd15], dut.u_core.sfr, dut.u_core.shreg,
            dut.zr, dut.sr, dut.cr, dut.sta, dut.stb);
        $display("      alu: op=%0d ra=%h bin=%h r=%h | sh: rshift=%0d y=%h jam=%b y_r=%h | fx=%0d wd=%h res=%b done=%b fl=%b",
            dut.u_core.f_aluop, dut.u_core.ra, dut.u_core.b_in, dut.u_core.alu_r,
            dut.u_core.rshift, dut.u_core.y_c, dut.u_core.jam_c, dut.u_core.y_r,
            dut.f_fx, dut.wdata, dut.uw[`FUC_RES], dut.f_done, dut.u_core.f_fl);
        $display("      flags now: ZSC=%b%b%b | lzc_now=%0d lzc_r=%0d | CA=%h CB=%h shreg=%0d shpw=%0d shpwn=%0d", dut.zn, dut.sn, dut.cn, dut.u_core.lzc_now, dut.u_core.lzc_r,
            dut.u_core.ca, dut.u_core.cb, dut.u_core.shreg, dut.u_core.shpw, dut.u_core.shpwn);
        $display("      din_a=%h wdsel=%0d wdata=%h c32=%h c64=%h | idx_a=%0d idx_b=%0d swap=%b sub=%b memc=%h",
            dut.u_core.din_a, dut.u_core.f_wdsel, dut.wdata, dut.u_core.c32, dut.u_core.c64,
            dut.a_adr, dut.b_adr, dut.swapm, dut.subm, dut.memc);
        $display("      exc: adv=%b fcond=%b | word FIE=%b FDE=%b FZE=%b FOE=%b FUE=%b FPE=%b FFLAGS=%b | acc IE=%b DE=%b ZE=%b OE=%b UE=%b PE=%b | sf=%b",
            dut.adv, dut.fcond, dut.uw[`FUC_FIE], dut.uw[`FUC_FDE], dut.uw[`FUC_FZE], dut.uw[`FUC_FOE],
            dut.uw[`FUC_FUE], dut.uw[`FUC_FPE], dut.uw[`FUC_FFLAGS],
            dut.fl_ie, dut.fl_de, dut.fl_ze, dut.fl_oe, dut.fl_ue, dut.fl_pe, dut.sfr);
        $display("      cvt: f64=%h c64=%h | f32=%h c32=%h", dut.u_core.f64, dut.u_core.c64, dut.u_core.f32, dut.u_core.c32);
        $display("      mul: mul=%b ma=%h mb=%h prod=%h | iu: run=%b cnt=%0d iu_r=%h iu_d=%h iu_q=%h",
            dut.u_core.f_mul, dut.u_core.ma, dut.u_core.mb, dut.u_core.prod,
            dut.u_core.iu_run, dut.u_core.iu_cnt, dut.u_core.iu_r, dut.u_core.iu_d, dut.u_core.iu_q);
        $display("      stk: top=%0d adr_tab[0..7]=%0d%0d%0d%0d%0d%0d%0d%0d tag_a=%h tag_b=%h tw=%h | modes: dstm=%0d arg_mem=%b",
            dut.top, dut.adr_tab[0], dut.adr_tab[1], dut.adr_tab[2], dut.adr_tab[3], dut.adr_tab[4], dut.adr_tab[5],
            dut.adr_tab[6], dut.adr_tab[7], dut.tag_a, dut.tag_b, dut.tw, dut.dstm, dut.arg_mem);
    end
    reg [1023:0] vf, lb; reg [15:0] v_ck; reg [10:0] v_fop; reg [79:0] v_opa, v_opb; reg [15:0] v_cw; reg [3:0] v_itop;
    // ---- tasks copied verbatim from tools/tb_trace.v
    integer cmd_cycles; reg cmd_timed_out; integer timeout_cycles = 20000;
    task do_cmd(input [10:0] fop, input [79:0] operand);
        begin : cmd_body
            cmd_timed_out = 1'b0;
            @(negedge clk);
            cmd_start   = 1'b1;
            cmd_fop     = fop;
            cmd_operand = operand;
            cmd_ip      = 32'h0000_1000;
            cmd_dp      = 32'h0000_2000;
            @(negedge clk);
            cmd_start   = 1'b0;
            cmd_cycles  = 0;
            while (done !== 1'b1) begin
                @(negedge clk);
                cmd_cycles = cmd_cycles + 1;
                if (cmd_cycles > timeout_cycles) begin
                    cmd_timed_out = 1'b1;
                    disable cmd_body;
                end
            end
            if (trace) $display("  done after %0d: result=%h sw=%h tw=%h", cmd_cycles, result, sw, tw);
        end
    endtask
    task aux_write(input [3:0] addr, input [79:0] data);
        begin
            @(negedge clk);
            aux_addr  = addr;
            aux_wdata = data;
            aux_wr    = 1'b1;
            @(negedge clk);
            aux_wr    = 1'b0;
        end
    endtask
    reg [79:0] r0;
    task run_vector;
        begin
            do_cmd(11'h3E3, 80'd0);
            aux_write({1'b0, v_itop[2:0]}, v_opa);
            aux_write({1'b0, v_itop[2:0] + 3'd1}, v_opb);
            if (v_itop != 0)
                aux_write(4'd9, {66'd0, v_itop[2:0], 11'd0});
            do_cmd(11'h128, {64'd0, v_cw});
            cyc = 0;
            do_cmd(v_fop, v_opa);
            aux_addr = 4'd0; #1; r0 = aux_rdata;
            if (trace) $display("  r0=%h", r0);
        end
    endtask

    integer fd, c, k, n, first;
    initial begin
        vf = "stim_FADD.hex"; void'($value$plusargs("VECTORS=%s", vf));
        n = 2; void'($value$plusargs("LINE=%d", n)); first = n; void'($value$plusargs("FROM=%d", first));
        rst_n = 0; repeat (4) @(negedge clk); rst_n = 1; fpu_enable = 1; repeat (2) @(negedge clk);
        fd = $fopen(vf, "r"); k = 0; c = $fgets(lb, fd);
        while (c > 0) begin
            k = k + 1;
            if (k >= first && k <= n && $sscanf(lb, "%h %h %h %h %h %h %h %h %h %h %h %h", v_fop, v_opa, v_opb, v_cw, v_ck, v_ck, v_ck, v_ck, v_ck, v_ck, v_ck, v_itop) == 12) begin
                if (^v_itop === 1'bx) v_itop = 0;
                cyc = 0; trace = (k == n);
                if (trace) $display("VECTOR line %0d fop=%h opa=%h opb=%h cw=%h itop=%0d", k, v_fop, v_opa, v_opb, v_cw, v_itop);
                run_vector;
            end
            c = $fgets(lb, fd);
        end
        $fclose(fd);
        $finish;
    end
endmodule
