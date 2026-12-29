//============================================================================
// dbg_capture - generic, address-ordered debug snapshot store.
//
// A local debug owner (CPU pipeline, ASCAL/video path, ...) presents its
// current register values as one wide vector.  On trigger the module copies
// them, one 32-bit word per capture-clock cycle, into a small block RAM.
// The debug UART then reads the words back sequentially with a single
// 32-bit data bus: reset -> trigger -> wait ready -> read 0..N-1.
//
// No wide CDC bundle is needed between the owner and the UART: only the
// 32-bit read bus, ready, reset and trigger cross the module boundary.
// The ordered word list is the address table; see dbg_regs.vh.
//============================================================================
`timescale 1ns / 1ps

module dbg_capture #(
	parameter integer N  = 16,   // number of 32-bit registers
	parameter integer AW = 4     // address width (2**AW >= N)
)(
	// capture-side (owner) clock domain
	input  wire                 cap_clk,
	input  wire [N*32-1:0]      regs_in,

	// debug-side clock domain
	input  wire                 dbg_clk,
	input  wire                 dbg_reset,
	input  wire                 trigger,   // one or more dbg_clk cycles
	output reg                  ready,
	input  wire                 rd,        // one dbg_clk cycle per word
	input  wire [AW-1:0]        rd_addr,   // address-table offset
	output reg  [31:0]          rd_data,   // valid one dbg_clk after rd
	output reg                  rd_valid
);

	//------------------------------------------------------------------
	// Slow single-bit control crossings (quasi-static, 2-FF).
	//------------------------------------------------------------------
	(* ASYNC_REG = "TRUE" *) reg trig_s0 = 1'b0, trig_s1 = 1'b0, trig_s2 = 1'b0;
	(* ASYNC_REG = "TRUE" *) reg rst_s0  = 1'b0, rst_s1  = 1'b0;
	(* ASYNC_REG = "TRUE" *) reg done_s0 = 1'b0, done_s1 = 1'b0, done_s2 = 1'b0;

	always @(posedge cap_clk) begin
		trig_s0 <= trigger;
		trig_s1 <= trig_s0;
		trig_s2 <= trig_s1;
	end

	always @(posedge cap_clk) begin
		rst_s0 <= dbg_reset;
		rst_s1 <= rst_s0;
	end

	wire cap_reset = rst_s1;

	//------------------------------------------------------------------
	// Snapshot RAM: one write port on cap_clk, one read port on dbg_clk.
	// The 32-bit word order is the debug address table order.
	//------------------------------------------------------------------
	(* ram_style = "block" *) reg [31:0] snap [0:N-1];

	reg        cap_busy = 1'b0;
	reg        cap_clear = 1'b0;
	reg        trig_pending = 1'b0;
	reg [AW-1:0] wr_idx = {AW{1'b0}};
	reg        done_toggle = 1'b0;

	always @(posedge cap_clk) begin
		if (cap_reset) begin
			cap_busy     <= 1'b0;
			cap_clear    <= 1'b1;
			trig_pending <= 1'b0;
			wr_idx       <= {AW{1'b0}};
		end
		else begin
			// Level-sensitive: the UART holds trigger for several cycles,
			// and a pending request survives the BRAM clear cycle.
			if (trig_s1) trig_pending <= 1'b1;

			if (cap_clear) begin
				// Reset clears the visible snapshot contents too.
				snap[wr_idx] <= 32'd0;
				if (wr_idx == N-1) begin
					cap_clear <= 1'b0;
					wr_idx    <= {AW{1'b0}};
				end
				else wr_idx <= wr_idx + 1'b1;
			end
			else if (trig_pending && !cap_busy) begin
				trig_pending <= 1'b0;
				cap_busy     <= 1'b1;
				wr_idx       <= {AW{1'b0}};
			end
			else if (cap_busy) begin
				snap[wr_idx] <= regs_in[wr_idx*32 +: 32];
				if (wr_idx == N-1) begin
					cap_busy    <= 1'b0;
					done_toggle <= ~done_toggle;
					wr_idx      <= {AW{1'b0}};
				end
				else wr_idx <= wr_idx + 1'b1;
			end
		end
	end

	// Capture-complete toggle -> debug clock domain (edge detected).
	always @(posedge dbg_clk) begin
		done_s0 <= done_toggle;
		done_s1 <= done_s0;
		done_s2 <= done_s1;
	end
	wire done_edge = done_s1 ^ done_s2;

	//------------------------------------------------------------------
	// Debug-side read: each rd pulse advances the address-table order.
	// rd_data is the RAM output of the previous rd pulse (1-cycle read).
	//------------------------------------------------------------------
	always @(posedge dbg_clk) begin
		rd_valid <= 1'b0;
		if (dbg_reset) begin
			ready    <= 1'b0;
			rd_data  <= 32'd0;
			rd_valid <= 1'b0;
		end
		else if (trigger) begin
			ready <= 1'b0;
		end
		else if (done_edge) begin
			ready <= 1'b1;
		end
		else if (rd) begin
			rd_data  <= snap[rd_addr];
			rd_valid <= 1'b1;
		end
	end

endmodule
