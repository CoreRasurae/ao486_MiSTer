// ============================================================================
// tb_fpu80487.v - validation testbench for the 80487 FPU (ao486 integration)
//
// Instantiates the `fpu80487` module using the port contract defined in
// references/module_ports.md and runs vector files produced by
// scripts/fpu_test.py (Berkeley TestFloat derived or exactly computed).
//
// Usage (see scripts/fpu_test.py which automates this):
//   iverilog -g2012 -o fpu_val.vvp tb/tb_fpu80487.v tb/fpu80487_skel.v
//   vvp fpu_val.vvp +VECTORS=extF80_add.hex
//
// Vector file format - one test case per line, hex fields, whitespace
// separated (fields may contain 'x' = don't care):
//   FOP OPA OPB CW CK SW_MASK EXP0 EXP1 EXP_RES EXP_SW EXP_TAG ITOP
//     FOP      3 hex : 11-bit x87 opcode {esc[2:0], modrm[7:0]}
//     OPA      20 hex: operand A as 80-bit ext format (sign|exp|significand),
//                      right-justified for narrower operand types
//     OPB      20 hex: operand B (same encoding), 'x' when unused
//     CW       4 hex : control word applied via FLDCW ('x' = keep 0x037F)
//     CK       2 hex : check mask: 1=ST(0) 2=ST(1) 4=TAG 8=SW 16=result
//     SW_MASK  4 hex : status bits compared ((SW & mask) == (exp & mask))
//     EXP0     20 hex: expected ST(0) after the op (NaN-lenient)
//     EXP1     20 hex: expected ST(1) after the op (NaN-lenient)
//     EXP_RES  20 hex: expected value on the result port (store forms),
//                      right-justified; NaN expected values are 'x' (masked)
//     EXP_SW   4 hex : expected status word (compared under SW_MASK)
//     EXP_TAG  4 hex : expected tag word
//     ITOP     1 hex : initial TOP pointer (aux SW write; 'x' = keep 0)
//
// Vector protocol executed by this testbench:
//   1. FNINIT (0x3E3) command          -> FPU state = post-reset
//   2. aux writes: phys reg 0 <- OPA, phys reg 1 <- OPB (when not 'x')
//   3. FLDCW command with CW           -> when CW != 'x'
//   4. FOP command, cmd_operand = OPA  -> wait for done (timeout => fail)
//   5. checks selected by CK; ST(0)/ST(1) are read relative to the TOP
//      found in EXP_SW (aux port addresses physical registers)
// ============================================================================

`timescale 1ns/1ps

module tb_fpu80487;

    //------------------------------------------------------------------------------ clock / reset

    reg clk;
    reg rst_n;

    initial begin
        clk = 1'b0;
        forever #5 clk = ~clk;      // 100 MHz, matches ao486 sim style
    end

    //------------------------------------------------------------------------------ DUT ports (the contract under test)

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
        .clk            (clk),
        .rst_n          (rst_n),
        .fpu_enable     (fpu_enable),

        .cmd_start      (cmd_start),
        .cmd_fop        (cmd_fop),
        .cmd_operand    (cmd_operand),
        .cmd_ip         (cmd_ip),
        .cmd_dp         (cmd_dp),

        .busy           (fpu_busy),
        .done           (fpu_done),

        .result         (result),
        .status_word    (status_word),
        .control_word   (control_word),
        .tag_word       (tag_word),
        .fop_code       (fop_code),
        .last_ip        (last_ip),
        .last_dp        (last_dp),

        .irq            (fpu_irq),

        .aux_addr       (aux_addr),
        .aux_wr         (aux_wr),
        .aux_wdata      (aux_wdata),
        .aux_rdata      (aux_rdata)
    );

    //------------------------------------------------------------------------------ parameters

    integer timeout_cycles = 5000;
    integer check_nans     = 0;     // 1: compare NaN payloads exactly
    integer verbose        = 0;
    integer golden_mode    = 0;     // 1: also check via VPI golden model

    //------------------------------------------------------------------------------ vector storage

    // parsed fields of the current vector
    reg [10:0] v_fop;
    reg [79:0] v_opa, v_opb, v_exp0, v_exp1, v_exp_res;
    reg [15:0] v_cw, v_ck, v_sw_mask, v_exp_sw, v_exp_tag;
    reg [3:0]  v_itop;

    integer errors;         // total failed checks
    integer errors_before;  // error count before current vector's checks
    integer vec_line;       // current file line number
    integer vec_count;
    integer vec_fail;
    integer fd;
    integer code;
    reg [1023:0] line_buf;
    reg [1023:0] vectors_file;

    //------------------------------------------------------------------------------ x87 opcodes used by the harness

    localparam [10:0] FOP_FNINIT = 11'h3E3;     // DB E3
    localparam [10:0] FOP_FLDCW  = 11'h128;     // D9 /5 (m16)
    localparam [10:0] FOP_FNOP   = 11'h1D0;     // D9 D0

    //------------------------------------------------------------------------------ command execution

    integer cmd_cycles;
    reg     cmd_timed_out;

    // Issue one command and wait for done. Sets cmd_timed_out on timeout.
    task do_cmd(input [10:0] fop, input [79:0] operand);
        begin : cmd_body
            cmd_timed_out = 1'b0;
            @(negedge clk);
            cmd_start   = 1'b1;
            cmd_fop     = fop;
            cmd_operand = operand;
            cmd_ip      = 32'h0000_1000;    // fixed fake EIP
            cmd_dp      = 32'h0000_2000;    // fixed fake operand address
            @(negedge clk);
            cmd_start   = 1'b0;

            cmd_cycles = 0;
            while (fpu_done !== 1'b1) begin
                @(negedge clk);
                cmd_cycles = cmd_cycles + 1;
                if (cmd_cycles > timeout_cycles) begin
                    cmd_timed_out = 1'b1;
                    errors = errors + 1;
                    $display("FAIL line %0d: timeout waiting for done (FOP %03h)",
                             vec_line, fop);
                    disable cmd_body;
                end
            end
        end
    endtask

    //------------------------------------------------------------------------------ helpers

    // exponent all ones, explicit integer bit set, fraction non zero
    function is_nan80(input [79:0] v);
        begin
            if (v[78:64] === 15'h7FFF && v[63] === 1'b1)
                is_nan80 = (v[62:0] !== 63'd0);
            else
                is_nan80 = 1'b0;
        end
    endfunction

    function has_x80(input [79:0] v);
        begin
            has_x80 = (^v === 1'bx);
        end
    endfunction

    function has_x16(input [15:0] v);
        begin
            has_x16 = (^v === 1'bx);
        end
    endfunction

    // NaN-lenient comparison: exact equal, or both NaN (any payload unless +CHECKNANS=1)
    function values_match(input [79:0] exp, input [79:0] got);
        begin
            if (is_nan80(exp) && check_nans == 0)
                values_match = is_nan80(got);
            else
                values_match = (got === exp);
        end
    endfunction

    //------------------------------------------------------------------------------ main sequence

    initial begin
        errors      = 0;
        errors_before = 0;
        vec_count   = 0;
        vec_fail    = 0;
        cmd_start   = 0;
        cmd_fop     = 0;
        cmd_operand = 0;
        fpu_enable  = 0;
        aux_wr      = 0;
        aux_addr    = 0;
        aux_wdata   = 0;

        if (!$value$plusargs("VECTORS=%s", vectors_file)) begin
            $display("ERROR: +VECTORS=<file> required");
            $finish_and_return(2);
        end
        if ($value$plusargs("TIMEOUT=%d", timeout_cycles)) ;
        if ($value$plusargs("CHECKNANS=%d", check_nans)) ;
        if ($value$plusargs("VERBOSE=%d", verbose)) ;
        if ($value$plusargs("GOLDEN=%d", golden_mode)) ;

        rst_n = 1'b0;
        repeat (4) @(negedge clk);
        rst_n = 1'b1;
        fpu_enable = 1'b1;
        repeat (2) @(negedge clk);

        fd = $fopen(vectors_file, "r");
        if (fd == 0) begin
            $display("ERROR: cannot open vector file %0s", vectors_file);
            $finish_and_return(2);
        end

        vec_line = 0;
        code = $fgets(line_buf, fd);
        while (code > 0) begin
            vec_line = vec_line + 1;
            // empty and comment lines fail sscanf and are skipped
            if ($sscanf(line_buf, "%h %h %h %h %h %h %h %h %h %h %h %h",
                        v_fop, v_opa, v_opb, v_cw, v_ck, v_sw_mask,
                        v_exp0, v_exp1, v_exp_res, v_exp_sw, v_exp_tag,
                        v_itop) == 12) begin
                run_vector;
            end
            code = $fgets(line_buf, fd);
        end
        $fclose(fd);

        $display("SUMMARY: file=%0s vectors=%0d fail=%0d", vectors_file, vec_count, vec_fail);
        $finish_and_return((vec_fail == 0) ? 0 : 1);
    end

    //------------------------------------------------------------------------------ one vector

    reg [79:0] got0, got1;
    reg [15:0] got_sw, got_tag;
    reg [2:0]  exp_top;
    reg        vec_ok;

    task run_vector;
        begin
            vec_count = vec_count + 1;
            errors_before = errors;
            cmd_timed_out = 1'b0;

            // 1. initialize FPU state
            do_cmd(FOP_FNINIT, 80'd0);

            // 2. preload stack registers (physical 0 and 1, TOP = 0 after FINIT)
            if (!has_x80(v_opa)) aux_write(4'd0, v_opa);
            if (!has_x80(v_opb)) aux_write(4'd1, v_opb);

            // 2b. initial TOP pointer (SW bits 13:11 via aux port)
            if (!(^v_itop === 1'bx) && v_itop != 0)
                aux_write(4'd9, {66'd0, v_itop[2:0], 11'd0});

            // 3. control word
            if (!has_x16(v_cw)) do_cmd(FOP_FLDCW, {64'd0, v_cw});

            // 4. the operation under test
            if (!cmd_timed_out) begin
                do_cmd(v_fop, v_opa);

                // 5. checks
                exp_top = v_exp_sw[13:11];      // TOP the state should have now

                aux_addr = 4'd9;  #1; got_sw  = aux_rdata[15:0];
                aux_addr = 4'd10; #1; got_tag = aux_rdata[15:0];
                aux_addr = {1'b0, exp_top};          #1; got0 = aux_rdata;
                aux_addr = {1'b0, (exp_top + 3'd1)}; #1; got1 = aux_rdata;

                if (v_ck[0] && !has_x80(v_exp0)) begin
                    if (!values_match(v_exp0, got0)) begin
                        $display("FAIL line %0d: ST(0) got=%h exp=%h",
                                 vec_line, got0, v_exp0);
                        errors = errors + 1;
                    end
                end
                if (v_ck[1] && !has_x80(v_exp1)) begin
                    if (!values_match(v_exp1, got1)) begin
                        $display("FAIL line %0d: ST(1) got=%h exp=%h",
                                 vec_line, got1, v_exp1);
                        errors = errors + 1;
                    end
                end
                if (v_ck[4] && !has_x80(v_exp_res)) begin
                    if (!values_match(v_exp_res, result)) begin
                        $display("FAIL line %0d: RESULT got=%h exp=%h",
                                 vec_line, result, v_exp_res);
                        errors = errors + 1;
                    end
                end
                if (v_ck[2] && !has_x16(v_exp_tag)) begin
                    if (got_tag !== v_exp_tag) begin
                        $display("FAIL line %0d: TAG got=%h exp=%h",
                                 vec_line, got_tag, v_exp_tag);
                        errors = errors + 1;
                    end
                end
                if (v_ck[3] && !has_x16(v_exp_sw)) begin
                    if ((got_sw & v_sw_mask) !== (v_exp_sw & v_sw_mask)) begin
                        $display("FAIL line %0d: SW got=%h (& mask %h) exp=%h",
                                 vec_line, got_sw, v_sw_mask, v_exp_sw);
                        errors = errors + 1;
                    end
                end
            end

            // golden-model check (VPI, transcendentals and any other op);
            // requires compiling the TB with -DCHECK_X87 (fpu_test.py does
            // this for --golden vpi)
`ifdef CHECK_X87
            if (golden_mode && !cmd_timed_out) begin
                if ($check_x87_op(v_fop, v_opa, v_opb, v_cw,
                                  got0, got1, got_sw) != 0) begin
                    errors = errors + 1;
                end
            end
`endif

            if (verbose && errors == errors_before)
                $display("PASS line %0d: FOP %03h", vec_line, v_fop);

            if (errors != errors_before) vec_fail = vec_fail + 1;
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

endmodule
