// ============================================================================
// fpu_clk_div.v - the 80487 clock divider (Cyclone V port of the ao486 core)
//
//   fpu_clk = clk        (half = 0)     the 15 / 30 / 47 MHz CPU clocks
//   fpu_clk = clk / 2    (half = 1)     the 56 / 90 / 100 MHz CPU clocks
//
// fpu_clk is the only clock of the 80487.  Both clocks are in phase - every
// FPU clock edge is a core clock edge - so the CPU <-> FPU interface needs no
// synchroniser. The interface is a request / acknowledge handshake
// (fpu_link.v) that works for both ratios with the same logic, and nothing
// outside this module uses `en`.
//
// `half` is quasi-static: ao486.sv derives it from the same speed register
// that reconfigures the PLL, and the core is reset across a
// reconfiguration - a false path into `en` (ao486.sdc).  During reset en is 1:
// the FPU resets synchronously and must keep clocking.
// ============================================================================
`timescale 1ns/1ps

module fpu_clk_div (
    input  wire clk,          // core clock
    input  wire rst_n,        // core reset
    input  wire half,         // 1: FPU on clk / 2, 0: FPU on clk
    output wire fpu_clk       // the FPU clock
);

`ifdef ALTERA_RESERVED_QUARTUS
    // 1 on the full clock; toggles every core cycle on the half clock.  A plain
    // rising-edge register: the clock control block samples it on the falling
    // edge (see the header).
    reg en;

    always @(posedge clk) begin
        if (rst_n == 1'b0)      en <= 1'b1;
        else if (half == 1'b0)  en <= 1'b1;
        else                    en <= ~en;
    end

    // Cyclone V clock control block with its own enable register (falling-edge
    // sampling): the FPU clock is the core clock through one more control block.
    cyclonev_clkena #(
        .clock_type          ("GLOBAL CLOCK"),   // a global clock network
        .ena_register_mode   ("FALLING EDGE"),   // the block registers ena on the falling edge of inclk
        .ena_register_power_up("HIGH"),          // enabled from power-up
        .lpm_type            ("cyclonev_clkena")
    ) clkena_inst(
        .inclk  (clk),
        .ena    (en),
        .outclk (fpu_clk)
    );
`else
    // Generic RTL (simulation, Vivado): en changes while clk is low.
    reg en;

    always @(negedge clk) begin
        if (rst_n == 1'b0)      en <= 1'b1;
        else if (half == 1'b0)  en <= 1'b1;
        else                    en <= ~en;
    end

    assign fpu_clk = clk & en;
`endif

endmodule
