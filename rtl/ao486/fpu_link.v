// ============================================================================
// fpu_link.v - the CPU <-> 80487 interface for the FPU clock divider
//
// The 80487 runs on fpu_clk = clk, or on clk / 2 above the CPU clocks the FPU
// closes on the target (fpu_clk_div.v).  Both clocks are in phase (every FPU
// clock edge is a core clock edge), so nothing here is a synchroniser and no
// mode input exists.  The one rule: the CPU side must not depend on which core
// edge the FPU clocks on.  Both request channels are plain request /
// acknowledge handshakes; the CPU holds request and payload until the
// acknowledge, the FPU side registers the request on its own clock first.
//
//   command    cmd_req (level, from fpu_glue.v)
//                 --fpu_clk--> cmd_req_s --> cmd_start of the 80487
//              The 80487 takes the command at the first FPU edge at which
//              cmd_req_s is high and it is not busy; busy rises and the CPU
//              drops cmd_req.  cmd_req_s stays high until then, and busy stays
//              high for at least two FPU edges after the acceptance, so a
//              request is never taken twice.  The payload (fop, operand, ip,
//              dp) is presented from execute-stage registers one core cycle
//              before cmd_req rises and is held until the instruction leaves
//              the stage: two core cycles before its capture on the half
//              clock, one on the full clock.  The only single-cycle CPU -> FPU
//              path is the cmd_req_s register itself (ao486.sdc).
//              No flush can hit a pending request: the write stage holds its
//              interrupt while fpu_cmd_inflight (write.v), so cmd_req_s can
//              never accept a command the pipeline drops.
//
//   aux write  aux_req (level, from the auxiliary write queue in execute.v)
//                 --fpu_clk--> aux_req_s --> one FPU cycle of aux_wr
//                 --> aux_ack (level, back to the queue)
//              The write is presented to the 80487 at the second FPU edge after
//              the request, for exactly one FPU cycle, and acknowledged then; the
//              acknowledge stays until the request is gone.  The CPU holds addr /
//              data until the acknowledge (two core cycles on the half clock for
//              that path - the stack file's write-enable fan-out needs them) and
//              drops the request for at least one FPU edge before the next write,
//              so the committed flag cannot carry over to a second write (it used
//              to be a pulse: it cleared while the request was still up, and the
//              80487 committed every last state-image write a second time, with
//              the read port's address).  While the 80487 is busy the write waits
//              (the 80487 only commits auxiliary writes while idle).
//
// Everything the FPU says - busy, done, result, status / control / tag words,
// the auxiliary read port - is a register or a combinational read of FPU
// registers, sampled by the CPU directly: single-cycle FPU -> CPU paths,
// no exception in ao486.sdc.
// ============================================================================
`timescale 1ns/1ps

module fpu_link (
    input  wire rst_n,

    // core clock side (the CPU): request levels, held until the acknowledge
    input  wire cmd_req,
    input  wire aux_req,

    // FPU clock side
    input  wire fpu_clk,
    input  wire fpu_busy,      // 80487 busy: an auxiliary write is not taken while busy
    output wire cmd_start,     // to the 80487
    output wire aux_wr,        // to the 80487: exactly one FPU cycle per request
    output wire aux_ack        // to the CPU: the auxiliary write is committed
);

    // ------------------------------------------------------------------ command
    reg cmd_req_s;
    always @(posedge fpu_clk) begin
        if (rst_n == 1'b0) cmd_req_s <= 1'b0;
        else               cmd_req_s <= cmd_req;
    end
    assign cmd_start = cmd_req_s;

    // ------------------------------------------------------------------ aux write
    reg aux_req_s;
    reg aux_committed;   // level: this request has been presented - until the request is gone

    always @(posedge fpu_clk) begin
        if (rst_n == 1'b0) begin
            aux_req_s     <= 1'b0;
            aux_committed <= 1'b0;
        end else begin
            aux_req_s     <= aux_req;
            if (aux_wr)            aux_committed <= 1'b1;
            else if (~aux_req_s)   aux_committed <= 1'b0;
        end
    end

    // the first FPU cycle with the request registered and not yet committed.
    // The flag stays up while the request is up - the CPU drops the request for at
    // least one FPU edge between two writes (execute.v), which clears it.
    assign aux_wr  = aux_req_s & ~aux_committed & ~fpu_busy;
    assign aux_ack = aux_committed;

endmodule
