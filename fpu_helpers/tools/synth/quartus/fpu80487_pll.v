// ---------------------------------------------------------------------------------------------
// fpu80487_pll.v - standalone measurement top: the 80487 on its own PLL clock
// (tools/synth/quartus/settings/pll.qsf).  Same ports as fpu80487; inside, the clock of
// the ao486 core as the MiSTer top delivers it (ao486.sv: `pll`, output clk_sys through
// a global clock buffer) - here an ALTPLL x9/5 from the 50 MHz pin (90 MHz) in the
// "normal" (zero delay buffer) mode, feeding the FPU through ALTCLKCTRL.
//
// Measurement only (the "DLL at the FPU clock input" experiment of 2026-12-27): Cyclone V
// has no clock-output DLL (its 4 DLLs are DQS delay controllers without a clock output),
// the PLL output is the clock-conditioning resource the device offers.
// ---------------------------------------------------------------------------------------------
`timescale 1ns/1ps

module fpu80487_pll (
    input  wire        clk,
    input  wire        rst_n,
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
    wire pll_clk;                      // 90 MHz, compensated (normal mode)
    wire clk_fpu;                      // after the global clock buffer
    wire pll_locked;

    altpll u_pll (
        .inclk({1'b0, clk}),
        .clk({5'b00000, pll_clk}),
        .locked(pll_locked),
        .activeclock(), .clkbad(), .pllena(1'b1), .fbin(1'b1), .fbout(), .pfdena(1'b1),
        .phasecounterselect({4'b0000}), .phasedone(), .scanclk(1'b0), .scandata(1'b0),
        .scandataout(), .scandone(), .vcooverrange(), .vcounderrange()
    );
    defparam u_pll.bandwidth_type = "auto",
             u_pll.clk0_divide_by = 5,
             u_pll.clk0_duty_cycle = 50,
             u_pll.clk0_multiply_by = 9,
             u_pll.clk0_phase_shift = "0",
             u_pll.compensate_clock = "clk0",
             u_pll.inclk0_input_frequency = 20000,
             u_pll.intended_device_family = "Cyclone V",
             u_pll.operation_mode = "normal",
             u_pll.pll_type = "auto";

    altclkctrl u_clkctrl (.inclk(pll_clk), .outclk(clk_fpu));

    fpu80487 u (
        .clk(clk_fpu), .rst_n(rst_n), .fpu_enable(fpu_enable),
        .cmd_start(cmd_start), .cmd_fop(cmd_fop), .cmd_operand(cmd_operand),
        .cmd_ip(cmd_ip), .cmd_dp(cmd_dp), .busy(busy), .done(done), .result(result),
        .status_word(status_word), .control_word(control_word), .tag_word(tag_word),
        .fop_code(fop_code), .last_ip(last_ip), .last_dp(last_dp), .irq(irq),
        .aux_addr(aux_addr), .aux_wr(aux_wr), .aux_wdata(aux_wdata), .aux_rdata(aux_rdata));

endmodule
