// ============================================================================
// fpu_glue.v - ao486 execute-stage glue for the fpu80487
//
// Sits between the ao486 execute stage and the FPU (the "bus and control
// unit" half of the 80486DX FPU organisation).  Responsibilities:
//
//   * assemble cmd_fop from the decoder bytes {esc[2:0], modrm}
//   * pulse cmd_start when the ESC reaches the front of the execute stage
//   * hold the pipeline (exe_waiting) while the FPU is busy
//   * capture the FPU result port (for FSTSW AX and memory stores)
//   * forward the unmasked-exception interrupt to the CPU (INT 16)
//
// Memory operands are fetched by the read stage into rd_fpu_operand
// (64-bit qword read) and forwarded here; m80 operands take two read
// passes (8 + 2 bytes) sequenced over CMDEX_ESC_STEP_0/_1.
// ============================================================================

`timescale 1ns/1ps
`include "defines.v"

module fpu_glue (
    input               clk,
    input               rst_n,

    input               exe_reset,
    input               exe_ready,
    input               fpu_enable,
    input               launch_ok,         // write stage at an instruction boundary, no interrupt / trap accepted now

    // execute-stage context
    input               exe_cmd_is_fpu,     // exe_cmd == CMD_fpu
    input               exe_cmdex_esc,      // exe_cmdex == CMDEX_ESC_STEP_0
    input               exe_cmdex_wait,     // exe_cmdex == CMDEX_WAIT_STEP_0
    input               exe_modregrm_is_reg,// exe_decoder[15:14] == 2'b11
    input               fpu_is_m80,         // fop needs the 80-bit operand
    input               fpu_is_m64,         // fop needs the 64-bit operand
    input               fpu_is_store,       // store form (result to memory)
    input               fpu_is_fstswax,     // DF E0: result goes to EAX

    input       [39:0]  exe_decoder,        // {.., modrm[7:0], esc[2:0]}
    input       [63:0]  rd_fpu_operand,     // 64-bit memory operand (read st.)
    input       [31:0]  src,                // standard 32-bit source (m16/m32)
    input       [31:0]  exe_eip,
    input       [31:0]  exe_linear,

    // FPU command interface: the request goes through fpu_link.v, which registers it
    // on the FPU clock and presents it to the 80487 - the CPU side knows nothing
    // about the FPU clock ratio
    output              fpu_cmd_req,
    output      [10:0]  fpu_cmd_fop,
    output      [79:0]  fpu_cmd_operand,
    output      [31:0]  fpu_cmd_ip,
    output      [31:0]  fpu_cmd_dp,
    input               fpu_busy,
    input               fpu_done,
    input       [79:0]  fpu_result,         // FPU result port

    // results to the pipeline
    input               fpu_irq,            // unmasked exception -> INT 16
    output              exe_waiting,        // hold the execute stage
    output      [31:0]  fpu_result32,       // result[31:0] (FSTSW AX / stores)
    // an ESC in the execute stage owns a command: from the cycle its launch is
    // allowed until that instruction leaves the stage or is flushed
    output              fpu_cmd_inflight
);

    // ---------------------------------------------------------------- fop
    wire [10:0] fop = { exe_decoder[2:0], exe_decoder[15:8] };

    // ---------------------------------------------------------------- start
    // The command is launched as soon as the ESC instruction reaches the
    // front of execute.  exe_ready is deliberately *not* part of the launch
    // condition: waiting on it races with w_load, which would let the
    // instruction enter the write stage in the same cycle the command is
    // launched and store the previous command's (unconverted) result.
    reg fpu_started;
    reg cmd_req;      // the launch request, a level held until the FPU reports busy
    wire is_fpu_esc = exe_cmd_is_fpu && exe_cmdex_esc;
    wire start_cond = is_fpu_esc && fpu_enable && ~fpu_busy && ~fpu_started && ~cmd_req && launch_ok;

    // fpu_started: this instruction's command has been taken by the 80487 - the
    // FPU was idle when the request was made, so busy rising means it was.  It
    // stays until the instruction leaves the stage, so the completed command is
    // not launched a second time while the ESC waits for exe_ready.
    always @(posedge clk) begin
        if (rst_n == 1'b0)                  fpu_started <= 1'b0;
        else if (exe_reset)                 fpu_started <= 1'b0;
        else if (cmd_req && fpu_busy)       fpu_started <= 1'b1;
        else if (exe_ready && is_fpu_esc)   fpu_started <= 1'b0;
        else if (~is_fpu_esc)               fpu_started <= 1'b0;
    end

    // Launch request, a register and a level: the FPU side (fpu_link.v) takes a
    // command from `cmd_req`, never from the combinational `start_cond`.  So
    // the write-stage state behind launch_ok and the FPU's accept logic
    // (control store address) are not in one combinational path.
    // The request is set when the launch is allowed and held until the FPU has 
    // raised busy, i.e. has taken the command; while it is pending the ESC stays 
    // in execute (exe_waiting) and the write stage takes no interrupt over it 
    // (fpu_cmd_inflight).  
    // Killed in a cycle that flushes the execute stage: the FPU never gets a 
    // new request from an instruction the pipeline drops (a request already 
    // registered on the FPU clock cannot be flushed: no interrupt is accepted over
    // it).
    always @(posedge clk) begin
        if (rst_n == 1'b0)                  cmd_req <= 1'b0;
        else if (exe_reset)                 cmd_req <= 1'b0;
        else if (fpu_busy)                  cmd_req <= 1'b0;    // taken by the FPU
        else if (start_cond)                cmd_req <= 1'b1;
    end

    assign fpu_cmd_req     = cmd_req & ~exe_reset;

    // The 80487 has executed, or is about to execute, a command for an
    // instruction that has not retired: the write stage takes no interrupt and
    // no debug trap meanwhile (write.v) - flushed, the instruction would be
    // re-executed after IRET with its side effects twice.
    assign fpu_cmd_inflight = fpu_started | start_cond | cmd_req;

    // ---------------------------------------------------------------- waiting
    // Hold execute until this instruction's own command has been launched
    // and has completed.  The extra cycle before launch removes the
    // previous-command result race.  While a request is pending the
    // instruction stays in execute whatever busy says.
    assign exe_waiting = is_fpu_esc && fpu_enable && (fpu_busy | ~fpu_started | cmd_req);

    // ---------------------------------------------------------------- operand
    // m80: {top 16-bit sign/exponent from the second read pass, 64-bit body}
    // m64: 64-bit body; m16/m32: right-justified src
    wire [79:0] operand =
        fpu_is_m80 ? { src[15:0], rd_fpu_operand[63:0] } :
        fpu_is_m64 ? { 16'd0, rd_fpu_operand } :
                     { 48'd0, src };

    assign fpu_cmd_fop     = fop;
    assign fpu_cmd_operand = operand;
    assign fpu_cmd_ip      = exe_eip;
    assign fpu_cmd_dp      = exe_linear;

    // ---------------------------------------------------------------- result
    reg [31:0] result32_r;
    always @(posedge clk) begin
        if (rst_n == 1'b0)      result32_r <= 32'd0;
        else if (fpu_done)      result32_r <= fpu_result[31:0];
    end
    assign fpu_result32 = result32_r;

endmodule
