// functional models of the encrypted Quartus primitives the netlist needs (behaviour per Cyclone V handbook)
`timescale 1ns/1ps
module cyclonev_clkena_encrypted (inclk, ena, enaout, outclk);
    parameter clock_type = "auto"; parameter ena_register_mode = "always enabled"; parameter lpm_type = "cyclonev_clkena";
    parameter ena_register_power_up = "high"; parameter disable_mode = "low"; parameter test_syn = "high";
    input inclk, ena; output enaout, outclk;
    // Behavioural model of the Cyclone V clock control block's enable (the encrypted
    // atom model does not run under iverilog), by ena_register_mode:
    //   "falling edge"  (ao486's fpu_clk_div.v since 2026-12-28) - the block registers
    //                   ena on the FALLING edge of inclk: the enable changes only while
    //                   the clock is low; outclk is inclk gated by that register
    //   "none"          the enable is not registered: outclk = inclk gated by ena
    //                   directly (the ao486 until 2026-12-28, with a falling-edge fabric
    //                   register in front of it)
    //   anything else   ("always enabled", "double register"): the enable is ignored
    // The power-up value of the block's enable register is ena_register_power_up; with
    // disable_mode "low" a disabled output is 0, otherwise 1.  Quartus compares the
    // parameter values without regard to case (fpu_clk_div.v writes "FALLING EDGE"); the
    // model lower-cases them.
    function [119:0] lc; input [119:0] s; integer i; reg [7:0] c; begin
        for (i = 0; i < 15; i = i + 1) begin c = s[i*8 +: 8]; if (c >= "A" && c <= "Z") c = c + 8'd32; s[i*8 +: 8] = c; end
        lc = s; end endfunction
    localparam [119:0] MODE = lc(ena_register_mode);
    localparam [119:0] PWR  = lc(ena_register_power_up);
    localparam [119:0] DIS  = lc(disable_mode);
    reg ena_r = (PWR == "high");
    generate if (MODE == "falling edge") begin : g_fe
        always @(negedge inclk) ena_r <= ena;
    end else if (MODE == "none") begin : g_none
        always @* ena_r = ena;
    end else begin : g_on
        always @* ena_r = 1'b1;
    end endgenerate
    assign outclk = ena_r ? inclk : (DIS == "low" ? 1'b0 : 1'b1);
    assign enaout = ena_r;
endmodule
module cyclonev_clk_phase_select_encrypted (clkin, phasectrlin, phaseinvertctrl, dqsin, clkout);
    parameter use_phasectrlin = "true"; parameter phase_setting = 0; parameter invert_phase = "dynamic";
    parameter use_dqs_input = "false"; parameter physical_clock_source = "dqs_2x_clk";
    input [3:0] clkin; input [1:0] phasectrlin; input phaseinvertctrl, dqsin; output clkout;
    // clock in = clock out (phase setting 0, not inverted)
    assign clkout = clkin[phase_setting];
endmodule
