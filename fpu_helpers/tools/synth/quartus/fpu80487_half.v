// ---------------------------------------------------------------------------------------------
// fpu80487_half.v - standalone measurement top: the 80487 on the half clock
// (tools/synth/quartus/settings/half.qsf).  Same ports as fpu80487 plus `half` (the
// every CPU clock above 47 MHz - a fixed policy of ao486.sv); inside, exactly what ao486.v
// instantiates:
// fpu_clk_div + fpu80487.  Measurement only - the CPU-side handshakes of the half
// clock live in the ao486 pipeline (fpu_glue.v, execute.v, write.v).
// ---------------------------------------------------------------------------------------------
`timescale 1ns/1ps

module fpu80487_half (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        half,         // 1: FPU on clk / 2
    input  wire        fpu_enable,
    input  wire        cmd_start,
    input  wire [10:0] cmd_fop,
    input  wire [79:0] cmd_operand,
    input  wire [31:0] cmd_ip,
    input  wire [31:0] cmd_dp,
    output wire        busy,
    output wire        done,
    output wire [79:0] result,
    output wire [15:0] status_word,
    output wire [15:0] control_word,
    output wire [15:0] tag_word,
    output wire [10:0] fop_code,
    output wire [31:0] last_ip,
    output wire [31:0] last_dp,
    output wire        irq,
    input  wire [3:0]  aux_addr,
    input  wire        aux_wr,
    input  wire [79:0] aux_wdata,
    output wire [79:0] aux_rdata
);
    wire fpu_clk;

    fpu_clk_div fpu_clk_div_inst(
        .clk(clk), .rst_n(rst_n), .half(half), .fpu_clk(fpu_clk)
    );

    fpu80487 fpu80487_inst(
        .clk            (fpu_clk),
        .rst_n          (rst_n),
        .fpu_enable     (fpu_enable),
        .cmd_start      (cmd_start),
        .cmd_fop        (cmd_fop),
        .cmd_operand    (cmd_operand),
        .cmd_ip         (cmd_ip),
        .cmd_dp         (cmd_dp),
        .busy           (busy),
        .done           (done),
        .result         (result),
        .status_word    (status_word),
        .control_word   (control_word),
        .tag_word       (tag_word),
        .fop_code       (fop_code),
        .last_ip        (last_ip),
        .last_dp        (last_dp),
        .irq            (irq),
        .aux_addr       (aux_addr),
        .aux_wr         (aux_wr),
        .aux_wdata      (aux_wdata),
        .aux_rdata      (aux_rdata)
    );
endmodule
