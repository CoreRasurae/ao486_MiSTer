// ============================================================================
// tb_trace.v - differential / trace / golden testbench for the 80487 FPU
//
// Drives the frozen fpu80487 port contract (tb_fpu80487.v protocol) but
// instead of checking expected values it records the complete architectural
// state after every vector, so two RTL versions (reference vs. modified) can
// be compared bit for bit on identical stimulus:
//
//   TRACE <line> <timed_out> <r0> .. <r7> <result> <sw> <cw> <tw> <fop>
//         <ip> <dp> <irq>
//   CYCLES <line> <cycles from cmd_start to done>
//   HANG   <line> ...        (first vector whose command never completes;
//                             the file is aborted, exit status 3)
//
// Operands are written at ST(0)/ST(1) of the vector's ITOP (physical
// itop / itop+1), so a random TOP is a real test of the stack addressing.
//
// Golden option: compile with -DCHECK_X87 and run with +GOLDEN=1 and
//   vvp -m <skill>/work/bochs_golden/check_x87.vpi
// to check the DUT against the compiled Bochs x87 model in simulation
// (prints GOLDFAIL lines).  Since step 9 the model covers every
// implemented opcode that consumes operands or converts (is_model_fop
// below = the decode table of model() in check_x87_vpi.cc; keep the two
// in sync): result register(s), TOP, tag word (empty / non-empty),
// result port, exception flags - with the x87 response to unmasked
// exceptions (no destination write, no push / pop when IE / ZE / OE / UE
// is unmasked).  The testbench passes the state before the command
// (ST(rm), status and tag words) and the result port as arguments 8-12.
// The 8 transcendentals (unimplemented until step 12) take the 7-argument
// legacy form.
//
// Usage: vvp tb_trace.vvp +VECTORS=file.hex [+TIMEOUT=n] [+GOLDEN=1] [+CLEAR=1]
// Run from the DUT directory so $readmemh finds the hex images.
// +CLEAR=1: after the FNINIT of every vector all eight stack registers are
// zeroed, so every vector starts from the same state (otherwise the
// registers the bench does not write hold the previous vectors' results):
// with it a file of many different opcodes (stim_allopcodes) is a gate for
// every opcode at once - a mismatch is that opcode's own, never a cascade.
// ============================================================================
`timescale 1ns/1ps

module tb_trace;

    reg clk;
    reg rst_n;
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

    // ---------------------------------------------------------------- params
    integer timeout_cycles = 20000;
    integer golden_mode;
    integer clear_all = 0;
    integer ck;
    reg [15:0] g_sw, g_swp, g_twp, g_twn;
    reg [79:0] g_st0, g_st1, g_src;

    function is_trans_fop(input [10:0] f);
        // the 8 transcendentals (step 12)
        is_trans_fop = (f == 11'h1F0) || (f == 11'h1F1) || (f == 11'h1F9) || (f == 11'h1F3) ||
                       (f == 11'h1FE) || (f == 11'h1FF) || (f == 11'h1F2) || (f == 11'h1FB);
    endfunction

    function is_model_fop(input [10:0] f);
        // opcodes modelled by check_x87_vpi.cc (model()), = the decode table there
        integer e, r;
        begin
            e = f[10:8];
            r = f[5:3];
            if (f[7:6] != 2'b11) begin
                case (e)                                        // memory forms
                    3'd0, 3'd2, 3'd4, 3'd6: is_model_fop = 1'b1;               // D8 DC DA DE /0../7
                    3'd1: is_model_fop = (r == 0 || r == 2 || r == 3);        // FLD m32, FST(P) m32
                    3'd5: is_model_fop = (r == 0 || r == 2 || r == 3);        // FLD m64, FST(P) m64
                    3'd3: is_model_fop = (r == 0 || r == 2 || r == 3 || r == 5 || r == 7);
                    3'd7: is_model_fop = (r != 1);                             // DF /0 /2 /3 /4(FBLD) /5 /6(FBSTP) /7
                    default: is_model_fop = 1'b0;
                endcase
            end else begin
                case (e)                                        // register forms
                    3'd0: is_model_fop = 1'b1;                                 // D8 Cx .. Fx
                    3'd4: is_model_fop = (r != 3'd2 && r != 3'd3);             // DC Cx
                    3'd6: is_model_fop = (f == 11'h6D9) || (r != 3'd2 && r != 3'd3);
                    3'd2: is_model_fop = (f == 11'h2E9);                      // DA E9 FUCOMPP
                    3'd1: is_model_fop = (f == 11'h1E0) || (f == 11'h1E1) || (f == 11'h1E4) ||
                                      (f == 11'h1E5) || (r == 3'd5 && f[2:0] <= 3'd6) ||
                                      (f == 11'h1F4) || (f == 11'h1F5) || (f == 11'h1F8) ||
                                      (f == 11'h1FA) || (f == 11'h1FC) || (f == 11'h1FD);
                    3'd5: is_model_fop = (r >= 3'd2 && r <= 3'd5);            // DD D0/D8/E0/E8 +i
                    default: is_model_fop = 1'b0;
                endcase
            end
            if (is_trans_fop(f))
                is_model_fop = 1'b1;
        end
    endfunction

    localparam [10:0] FOP_FNINIT = 11'h3E3;     // DB E3
    localparam [10:0] FOP_FLDCW  = 11'h128;     // D9 /5 (m16)

    integer fd, code, vec_line, vec_count, cycles_total;
    integer cmd_cycles;
    reg cmd_timed_out;
    reg [1023:0] line_buf;
    reg [1023:0] vectors_file;

    reg [10:0] v_fop;
    reg [79:0] v_opa, v_opb, v_exp0, v_exp1, v_exp_res;
    reg [15:0] v_cw, v_ck, v_sw_mask, v_exp_sw, v_exp_tag;
    reg [3:0]  v_itop;

    // Issue one command and wait for done; cmd_timed_out set on timeout.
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
            while (fpu_done !== 1'b1) begin
                @(negedge clk);
                cmd_cycles = cmd_cycles + 1;
                if (cmd_cycles > timeout_cycles) begin
                    $display("TIMEOUT line %0d FOP %03h", vec_line, fop);
                    cmd_timed_out = 1'b1;
                    disable cmd_body;
                end
            end
        end
    endtask

    function has_x80(input [79:0] v);
        has_x80 = (^v === 1'bx);
    endfunction
    function has_x16(input [15:0] v);
        has_x16 = (^v === 1'bx);
    endfunction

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

    reg [79:0] r0, r1, r2, r3, r4, r5, r6, r7;
    reg timed_out;

    initial begin
        cmd_start   = 0;
        cmd_fop     = 0;
        cmd_operand = 0;
        fpu_enable  = 0;
        aux_wr      = 0;
        aux_addr    = 0;
        aux_wdata   = 0;
        cycles_total = 0;
        golden_mode = 0;
        if (!$value$plusargs("VECTORS=%s", vectors_file)) begin
            $display("ERROR: +VECTORS=<file> required");
            $finish_and_return(2);
        end
        if ($value$plusargs("TIMEOUT=%d", timeout_cycles)) ;
        if ($value$plusargs("GOLDEN=%d", golden_mode)) ;
        if ($value$plusargs("CLEAR=%d", clear_all)) ;

        rst_n = 1'b0;
        repeat (4) @(negedge clk);
        rst_n = 1'b1;
        fpu_enable = 1'b1;
        repeat (2) @(negedge clk);

        fd = $fopen(vectors_file, "r");
        if (fd == 0) begin
            $display("ERROR: cannot open %0s", vectors_file);
            $finish_and_return(2);
        end
        vec_line = 0; vec_count = 0;
        code = $fgets(line_buf, fd);
        while (code > 0) begin
            vec_line = vec_line + 1;
            if ($sscanf(line_buf, "%h %h %h %h %h %h %h %h %h %h %h %h",
                        v_fop, v_opa, v_opb, v_cw, v_ck, v_sw_mask,
                        v_exp0, v_exp1, v_exp_res, v_exp_sw, v_exp_tag,
                        v_itop) == 12) begin
                if (^v_itop === 1'bx) v_itop = 0;
                run_vector;
            end
            code = $fgets(line_buf, fd);
        end
        $fclose(fd);
        $display("SUMMARY: file=%0s vectors=%0d total_cycles=%0d",
                 vectors_file, vec_count, cycles_total);
        $finish_and_return(0);
    end

    task run_vector;
        begin
            vec_count = vec_count + 1;
            timed_out = 0;
            do_cmd(FOP_FNINIT, 80'd0);
            if (cmd_timed_out) timed_out = 1;
            if (clear_all && !timed_out)
                for (ck = 0; ck < 8; ck = ck + 1)
                    aux_write(ck[3:0], 80'd0);
            // operands go to ST(0)/ST(1) of the initial TOP
            if (!has_x80(v_opa)) aux_write({1'b0, v_itop[2:0]}, v_opa);
            if (!has_x80(v_opb)) aux_write({1'b0, v_itop[2:0] + 3'd1}, v_opb);
            if (v_itop != 0)
                aux_write(4'd9, {66'd0, v_itop[2:0], 11'd0});
            if (!has_x16(v_cw)) begin
                do_cmd(FOP_FLDCW, {64'd0, v_cw});
                if (cmd_timed_out) timed_out = 1;
            end
            cmd_cycles = 0;
            if (!timed_out) begin
`ifdef CHECK_X87
                // state before the command for the golden model: TOP, tags, ST(rm)
                if (golden_mode && is_model_fop(v_fop)) begin
                    aux_addr = 4'd9; #1; g_swp = aux_rdata[15:0];
                    aux_addr = 4'd10; #1; g_twp = aux_rdata[15:0];
                    aux_addr = {1'b0, g_swp[13:11] + ((v_fop[7:6] == 2'b11) ? v_fop[2:0] : 3'd0)};
                    #1; g_src = aux_rdata;
                end
`endif
                do_cmd(v_fop, v_opa);
                if (cmd_timed_out) timed_out = 1;
            end
            cycles_total = cycles_total + cmd_cycles;
            // full state dump (FPU idle)
            aux_addr = 4'd0; #1; r0 = aux_rdata;
            aux_addr = 4'd1; #1; r1 = aux_rdata;
            aux_addr = 4'd2; #1; r2 = aux_rdata;
            aux_addr = 4'd3; #1; r3 = aux_rdata;
            aux_addr = 4'd4; #1; r4 = aux_rdata;
            aux_addr = 4'd5; #1; r5 = aux_rdata;
            aux_addr = 4'd6; #1; r6 = aux_rdata;
            aux_addr = 4'd7; #1; r7 = aux_rdata;
            // 16 values: r0..r7, result, sw, cw, tw, fop, ip, dp, irq
            $display("TRACE %0d %0d %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h",
                     vec_line, timed_out, r0, r1, r2, r3, r4, r5, r6, r7,
                     result, status_word, control_word, tag_word, fop_code,
                     last_ip, last_dp, fpu_irq);
            $display("CYCLES %0d %0d", vec_line, cmd_cycles);
`ifdef CHECK_X87
            if (golden_mode && !timed_out && is_model_fop(v_fop)) begin
                aux_addr = 4'd9; #1; g_sw = aux_rdata[15:0];
                aux_addr = 4'd10; #1; g_twn = aux_rdata[15:0];
                aux_addr = {1'b0, g_sw[13:11]}; #1; g_st0 = aux_rdata;
                aux_addr = {1'b0, g_sw[13:11] + 3'd1}; #1; g_st1 = aux_rdata;
                if ($check_x87_op(v_fop, v_opa, v_opb, v_cw, g_st0, g_st1, g_sw, result,
                                  g_swp, g_twp, g_twn, g_src) != 0)
                    $display("GOLDFAIL line %0d fop=%03h opa=%h opb=%h cw=%h itop=%0d st0=%h st1=%h sw=%h res=%h",
                             vec_line, v_fop, v_opa, v_opb, v_cw, v_itop, g_st0, g_st1, g_sw, result);
            end
`endif
            if (timed_out) begin
                $display("HANG line %0d FOP %03h OPA %h OPB %h CW %h ITOP %0d - aborting file",
                         vec_line, v_fop, v_opa, v_opb, v_cw, v_itop);
                $finish_and_return(3);
            end
        end
    endtask

    // keep the compiler quiet about the unused check fields
    wire _unused = &{ 1'b0, v_exp0, v_exp1, v_exp_res, v_exp_sw, v_exp_tag,
                      v_ck, v_sw_mask, 1'b0 };

endmodule
