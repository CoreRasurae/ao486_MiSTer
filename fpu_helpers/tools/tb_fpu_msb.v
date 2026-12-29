// ============================================================================
// tb_fpu_msb.v - unit test of the fpu_msb priority encoder (index, leading-
// zero count, zero flag; 68 / 52 / 23 bits) and of the fpu_norm leading-bit
// normaliser (52 / 23 bits): every single-bit pattern and random vectors,
// against the behavioural reference loop and the << operator.
// tools/run_unit.sh runs it.
// ============================================================================
`timescale 1ns/1ps
module tb_fpu_msb;
    reg  [51:0] x52;
    wire [5:0]  m52;
    wire [51:0] n52;
    reg  [22:0] x23;
    wire [4:0]  m23;
    wire [22:0] n23;
    fpu_norm #(.N(52)) u52 (.x(x52), .msb(m52), .xn(n52));
    fpu_norm #(.N(23)) u23 (.x(x23), .msb(m23), .xn(n23));
    reg  [67:0] x68;
    wire [6:0] m68, l68;
    wire       z68;
    wire [5:0] l52;
    wire       z52;
    wire [4:0] l23;
    wire       z23;
    fpu_msb  #(.N(68)) u68 (.x(x68), .msb(m68), .lzc(l68), .none(z68));
    fpu_msb  #(.N(52)) c52 (.x(x52), .msb(), .lzc(l52), .none(z52));
    fpu_msb  #(.N(23)) c23 (.x(x23), .msb(), .lzc(l23), .none(z23));
    integer i, k, errors;

    function [6:0] msb68;
        input [67:0] x;
        integer i;
        begin
            msb68 = 7'd0;
            for (i = 0; i < 68; i = i + 1) if (x[i]) msb68 = i[6:0];
        end
    endfunction
    function [5:0] msb52;
        input [51:0] x;
        integer i;
        begin
            msb52 = 6'd0;
            for (i = 0; i < 52; i = i + 1) if (x[i]) msb52 = i[5:0];
        end
    endfunction
    function [4:0] msb23;
        input [22:0] x;
        integer i;
        begin
            msb23 = 5'd0;
            for (i = 0; i < 23; i = i + 1) if (x[i]) msb23 = i[4:0];
        end
    endfunction

    initial begin
        errors = 0;
        x23 = 23'd0; x52 = 52'd0; #1;
        if (m23 !== 5'd0 || m52 !== 6'd0 || n23 !== 23'd0 || n52 !== 52'd0) begin errors = errors + 1; $display("zero: %0d %0d %h %h", m23, m52, n23, n52); end
        for (i = 0; i < 23; i = i + 1) begin
            x23 = 23'b1 << i; #1;
            if (m23 !== msb23(x23) || n23 !== (x23 << (22 - i))) begin errors = errors + 1; if (errors < 10) $display("23 bit %0d: got %0d %h expected %0d %h", i, m23, n23, msb23(x23), x23 << (22 - i)); end
        end
        for (i = 0; i < 52; i = i + 1) begin
            x52 = 52'b1 << i; #1;
            if (m52 !== msb52(x52) || n52 !== (x52 << (51 - i))) begin errors = errors + 1; if (errors < 20) $display("52 bit %0d: got %0d %h expected %0d %h", i, m52, n52, msb52(x52), x52 << (51 - i)); end
        end
        for (i = 0; i < 68; i = i + 1) begin
            x68 = 68'b1 << i; #1;
            if (m68 !== msb68(x68) || l68 !== 7'd67 - i) begin errors = errors + 1; if (errors < 30) $display("68 bit %0d: got %0d %0d", i, m68, l68); end
        end
        x23 = 23'd0; x52 = 52'd0; x68 = 68'd0; #1;
        if (!z23 || !z52 || !z68) begin errors = errors + 1; $display("zero flags: %b %b %b", z23, z52, z68); end
        for (k = 0; k < 200000; k = k + 1) begin
            x23 = {$random, $random}; #1;
            if (m23 !== msb23(x23) || n23 !== (x23 << (22 - msb23(x23)))) begin errors = errors + 1; if (errors < 30) $display("23 random %h: got %0d %h expected %0d %h", x23, m23, n23, msb23(x23), x23 << (22 - msb23(x23))); end
            x52 = {$random, $random}; #1;
            if (m52 !== msb52(x52) || n52 !== (x52 << (51 - msb52(x52)))) begin errors = errors + 1; if (errors < 40) $display("52 random %h: got %0d %h expected %0d %h", x52, m52, n52, msb52(x52), x52 << (51 - msb52(x52))); end
            if (l23 !== 5'd22 - msb23(x23) || z23 !== (x23 == 0) || l52 !== 6'd51 - msb52(x52) || z52 !== (x52 == 0)) begin errors = errors + 1; if (errors < 50) $display("lzc random: %h %h", x23, x52); end
            x68 = {$random, $random, $random}; #1;
            if (m68 !== msb68(x68) || l68 !== 7'd67 - msb68(x68) || z68 !== (x68 == 0)) begin errors = errors + 1; if (errors < 60) $display("68 random %h: got %0d %0d %b expected %0d %0d %b", x68, m68, l68, z68, msb68(x68), 7'd67 - msb68(x68), x68 == 0); end
        end
        if (errors == 0) $display("MSB_TEST_PASS"); else $display("MSB_TEST_FAIL errors=%0d", errors);
        $finish;
    end
endmodule
