// Simulation-only empty stub: the original CPU trace exporter is VHDL and is
// not needed by the FPU/cache BIOS harness.
module cpu_export(input wire clk, input wire rst_n, input wire new_export,
                  input wire [31:0] eax, ebx, ecx, edx, esp, ebp, esi, edi, eip);
endmodule
