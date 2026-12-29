// ============================================================================
// fpu_opfile.v - operand file of the v2 FPU (128 entries x 192 bits, BRAM)
//
// Entry layout (unchanged image fpu_opfile.hex):
//   {191: sign, 190:159: exponent[31:0], 158:31: significand[127:0], 30:0: 0}
// Entries 0..99 hold the Bochs coefficient tables, the f128 constants and
// the x87 load constants; 96..127 are the transcendental intermediates
// written by the microcode through the operand-file write port.
//
// One read port with registered address (IO_OFA in the core) and registered
// data, one write port.  A read address written in word n delivers the
// entry at the end of word n+1 (usable from word n+2).
// ============================================================================
`timescale 1ns/1ps
`include "fpu_def.v"

module fpu_opfile (
    input  wire         clk,
    input  wire [6:0]   raddr,
    input  wire         we,
    input  wire [6:0]   waddr,
    input  wire [191:0] wdata,
    output reg  [191:0] rdata
);

    `FPU_RAM_BLOCK reg [191:0] bank [0:127];

    initial $readmemh("fpu_opfile.hex", bank);

    always @(posedge clk) begin
        if (we)
            bank[waddr] <= wdata;
        rdata <= bank[raddr];
    end

endmodule
