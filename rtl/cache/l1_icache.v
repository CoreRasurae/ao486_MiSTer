
module l1_icache
(
	input             CLK,
	input             RESET,
	input             pr_reset,
	
	input             DISABLE,

	input             CPU_REQ,
	input      [31:0] CPU_ADDR,
	output reg        CPU_VALID,
	output reg        CPU_DONE,
	output     [31:0] CPU_DATA,
	
	output reg        MEM_REQ,
	output reg [31:0] MEM_ADDR,
	input             MEM_DONE,
	input      [31:0] MEM_DATA,
	
	input      [29:0] snoop_addr,
	input      [31:0] snoop_data,
	input       [3:0] snoop_be,
	input             snoop_we
);

// cache settings
localparam LINES         = 128;
localparam LINESIZE      = 8;
localparam ASSOCIATIVITY = 4;
localparam ADDRBITS      = 29;
localparam CACHEBURST    = 4;

// cache control
localparam ASSO_BITS       = $clog2(ASSOCIATIVITY);
localparam LINESIZE_BITS   = $clog2(LINESIZE);
localparam LINE_BITS       = $clog2(LINES);
localparam CACHEBURST_BITS = $clog2(CACHEBURST);
localparam RAMSIZEBITS     = $clog2(LINESIZE * LINES);
localparam LINEMASKLSB     = $clog2(LINESIZE);
localparam LINEMASKMSB     = LINEMASKLSB + $clog2(LINES) - 1;

reg    [ASSOCIATIVITY-1:0]      tags_dirty_in;
wire   [ASSOCIATIVITY-1:0]      tags_dirty_out;
wire   [ADDRBITS-RAMSIZEBITS:0] tags_read[0:ASSOCIATIVITY-1];
reg                             update_tag_we;
reg    [LINE_BITS-1:0]          update_tag_addr;

reg    [ASSO_BITS-1:0] LRU_in [0:ASSOCIATIVITY-1];
wire   [ASSO_BITS-1:0] LRU_out[0:ASSOCIATIVITY-1];
reg                             LRU_we;
reg    [LINE_BITS-1:0]          LRU_addr;

localparam [3:0]
	START         = 0,
	IDLE          = 1,
	WRITEONE      = 2,
	READONE       = 3,
	FILLCACHE     = 4,
	READCACHE_OUT = 5,
	LOOKUP        = 6,
	WRITEDECIDE   = 7,
	POSTFILL_WAIT = 8;
	
// memory
wire             [31:0] readdata_cache[0:ASSOCIATIVITY-1];
reg     [ASSO_BITS-1:0] cache_mux;

reg        [ADDRBITS:0] read_addr;

reg   [RAMSIZEBITS-1:0] memory_addr_a;
reg              [31:0] memory_datain;
reg [0:ASSOCIATIVITY-1] memory_we;
reg               [3:0] memory_be;

reg   [LINESIZE_BITS-1:0] fillcount;
reg [CACHEBURST_BITS-1:0] burstleft;

reg   [3:0] state;
reg         CPU_REQ_hold;

// fifo for snoop
wire [65:0] Fifo_dout;
wire        Fifo_empty;
wire        Fifo_valid;
wire        fifo_pop;

l1_snoop_fifo #(
	.widthu(7),
	.width(66)
)
isimple_fifo (
	.clk(CLK),
	.sclr(RESET),

	.data({snoop_be, snoop_data, snoop_addr}),
	.wrreq(snoop_we),

	.q(Fifo_dout),
	.q_valid(Fifo_valid),
	.rdreq(fifo_pop),
	.empty(Fifo_empty)
);

assign fifo_pop = (state == IDLE) && !Fifo_empty && Fifo_valid;
	
assign CPU_DATA = readdata_cache[cache_mux];

reg force_fetch;
reg force_next;

always @(posedge CLK) begin : mainfsm
	reg [ASSO_BITS:0]   i;
	reg [ASSO_BITS-1:0] match;
	reg                 found;
	
	memory_we <= {ASSOCIATIVITY{1'b0}};
	CPU_DONE  <= 1'b0;
	CPU_VALID <= 1'b0;
	
	if (RESET) begin
		state           <= START;
		update_tag_addr <= {LINE_BITS{1'b0}};
		update_tag_we   <= 1'b1;
		tags_dirty_in   <= {ASSOCIATIVITY{1'b1}};

		MEM_REQ         <= 1'b0;
		CPU_REQ_hold    <= 1'b0;
	end
	else begin
		if (CPU_REQ) CPU_REQ_hold <= 1'b1;

		// LRU update after read
		LRU_we <= CPU_VALID && ~LRU_we;
		for (i = 0; i < ASSOCIATIVITY; i = i + 1'd1) begin
			LRU_in[i] <= LRU_out[i];
			if (cache_mux == i[ASSO_BITS-1:0]) begin
				match     = LRU_out[i];
				LRU_in[i] <= {ASSO_BITS{1'b0}};
			end
		end
		for (i = 0; i < ASSOCIATIVITY; i = i + 1'd1) begin
			if (LRU_out[i] < match) begin
				LRU_in[i] <= LRU_out[i] + 1'd1;
			end
		end

		case (state)
			START:
			begin
				update_tag_addr <= update_tag_addr + 1'd1;
				
				for (i = 0; i < ASSOCIATIVITY; i = i + 1'd1) begin
					LRU_in[i]    <= i[ASSO_BITS-1:0]; 
				end
				LRU_addr        <= update_tag_addr;
				LRU_we          <= 1'b1; 
				
				if (update_tag_addr == {LINE_BITS{1'b1}}) begin
					state         <= IDLE;
					update_tag_we <= 1'b0;
				end
			end
		
			IDLE:
				begin
					if (!Fifo_empty && Fifo_valid) begin
						state         <= WRITEONE;
						read_addr     <= Fifo_dout[29:0];
						memory_addr_a <= Fifo_dout[RAMSIZEBITS - 1:0];
						memory_datain <= Fifo_dout[61:30];
						memory_be     <= Fifo_dout[65:62];
					end
					else if (CPU_REQ || CPU_REQ_hold) begin
						force_fetch   <= DISABLE;
						force_next    <= DISABLE;
						state         <= READONE;
						read_addr     <= CPU_ADDR[31:2];
						CPU_REQ_hold  <= 1'b0;
						burstleft     <= CACHEBURST[CACHEBURST_BITS-1:0] - 1'd1;
					end
				end
			
			WRITEONE:
				begin
					// tag RAM read address has now been stable for a cycle:
					// the registered tag/dirty outputs become valid on the
					// following (WRITEDECIDE) cycle.
					state <= WRITEDECIDE;
				end

			WRITEDECIDE:
				begin
					state <= IDLE;
					for (i = 0; i < ASSOCIATIVITY; i = i + 1'd1) begin
						if (~tags_dirty_out[i]) begin
							if (tags_read[i] == read_addr[ADDRBITS:RAMSIZEBITS]) memory_we[i] <= 1'b1;
						end
					end
				end

			READONE:
				begin
					if (pr_reset) begin
						state     <= IDLE;
						CPU_DONE  <= 1'b1;
					end else begin
						// address setup / burst-consumption cycle.  The
						// block-RAM read ports sample this line index now,
						// so tags and data are valid in LOOKUP.
						state    <= LOOKUP;
					end
				end

			LOOKUP:
				begin
					if (pr_reset) begin
						state    <= IDLE;
						CPU_DONE <= 1'b1;
					end else begin
						if (force_fetch) force_next <= ~force_next;

						found = 1'b0;
						if (~force_next) begin
							for (i = 0; i < ASSOCIATIVITY; i = i + 1'd1) begin
								if (~tags_dirty_out[i]) begin
									if (tags_read[i] == read_addr[ADDRBITS:RAMSIZEBITS]) begin
										found     = 1'b1;
										MEM_REQ   <= 1'b0;
										cache_mux <= i[ASSO_BITS-1:0];
										LRU_addr  <= read_addr[LINEMASKMSB:LINEMASKLSB];
										CPU_VALID <= 1'b1;
										if (!burstleft) begin
											state    <= IDLE;
											CPU_DONE <= 1'b1;
										end else begin
											state     <= READONE;
											burstleft <= burstleft - 1'd1;
											read_addr <= read_addr + 1'd1;
										end
									end
								end
							end
						end

						if (!found) begin
							state           <= FILLCACHE;
							MEM_REQ         <= 1'b1;
							MEM_ADDR        <= {read_addr[ADDRBITS:LINESIZE_BITS], {LINESIZE_BITS{1'b0}}, 2'b00};
							fillcount       <= 0;
							memory_addr_a   <= {read_addr[RAMSIZEBITS - 1:LINESIZE_BITS], {LINESIZE_BITS{1'b0}}};
							tags_dirty_in   <= tags_dirty_out;
							update_tag_addr <= read_addr[LINEMASKMSB:LINEMASKLSB];
							update_tag_we   <= 1'b0;
							for (i = 0; i < ASSOCIATIVITY; i = i + 1'd1) begin
								if (((LRU_we && (LRU_addr == read_addr[LINEMASKMSB:LINEMASKLSB])) ? LRU_in[i] : LRU_out[i]) == {ASSO_BITS{1'b1}})
									cache_mux <= i[ASSO_BITS-1:0];
							end

							if (force_next) begin
								tags_dirty_in <= {ASSOCIATIVITY{1'b1}};
								update_tag_we <= 1'b1;
							end
						end
					end
				end
			
			FILLCACHE:
				begin
					if (MEM_DONE) begin
						MEM_REQ              <= 1'b0;
						memory_datain        <= MEM_DATA;
						memory_we[cache_mux] <= 1'b1;
						memory_be            <= 4'hF;
						
						tags_dirty_in[cache_mux] <= 1'b0;

						if (fillcount > 0) memory_addr_a <= memory_addr_a + 1'd1;
						if (fillcount < LINESIZE - 1) fillcount <= fillcount + 1'd1;
						else begin 
						   state         <= READCACHE_OUT;
						   update_tag_we <= 1'b1;
						end
					end
				end
			
			READCACHE_OUT :
				begin
					// tag/dirty write occurs on the edge out of this state;
					// POSTFILL_WAIT lets the registered read port observe it.
					state         <= POSTFILL_WAIT;
					update_tag_we <= 1'b0;
				end

			POSTFILL_WAIT:
				begin
					state <= LOOKUP;
				end
		endcase
	end
end

// All L1 cache storage is Block RAM (ram_style="block") with a registered
// read port, so tags, dirty/valid bits, LRU and line data all have identical
// address-to-data timing.  The FSM inserts the required one cycle between
// presenting an address and consuming the registered outputs (READONE and
// WRITEONE as wait/consumer states, POSTFILL_WAIT after a line fill).
(* ram_style = "block" *)
reg [ASSOCIATIVITY-1:0] dirtyram_mem [0:(2**LINE_BITS)-1];
reg [ASSOCIATIVITY-1:0] dirtyram_q;
always @(posedge CLK) if (update_tag_we) dirtyram_mem[update_tag_addr] <= tags_dirty_in;
always @(posedge CLK) dirtyram_q <= dirtyram_mem[read_addr[LINEMASKMSB:LINEMASKLSB]];
assign tags_dirty_out = dirtyram_q;

generate
	genvar i;
	for (i = 0; i < ASSOCIATIVITY; i = i + 1) begin : gcache
		(* ram_style = "block" *)
		reg [ADDRBITS-RAMSIZEBITS:0] tagram_mem [0:(2**LINE_BITS)-1];
		reg [ADDRBITS-RAMSIZEBITS:0] tagram_q;
		always @(posedge CLK)
			if ((state == READCACHE_OUT) && (cache_mux == i))
				tagram_mem[read_addr[LINEMASKMSB:LINEMASKLSB]] <= read_addr[ADDRBITS:RAMSIZEBITS];
		always @(posedge CLK) tagram_q <= tagram_mem[read_addr[LINEMASKMSB:LINEMASKLSB]];
		assign tags_read[i] = tagram_q;

		(* ram_style = "block" *)
		reg [ASSO_BITS-1:0] LRUram_mem [0:(2**LINE_BITS)-1];
		reg [ASSO_BITS-1:0] LRUram_q;
		reg [ASSO_BITS-1:0] LRUram_fwd;
		reg                 LRUram_fwd_en;
		always @(posedge CLK) if (LRU_we) LRUram_mem[LRU_addr] <= LRU_in[i];
		always @(posedge CLK) begin
			LRUram_fwd_en <= LRU_we && (LRU_addr == read_addr[LINEMASKMSB:LINEMASKLSB]);
			LRUram_fwd    <= LRU_in[i];
			if (!(LRU_we && (LRU_addr == read_addr[LINEMASKMSB:LINEMASKLSB])))
				LRUram_q <= LRUram_mem[read_addr[LINEMASKMSB:LINEMASKLSB]];
		end
		assign LRU_out[i] = LRUram_fwd_en ? LRUram_fwd : LRUram_q;

`ifdef ALTERA_RESERVED_QUARTUS
		// Quartus does not infer byte-enable RAM from part-select writes;
		// use the original Cyclone V altsyncram instantiation (same
		// one-cycle address-to-data latency as the inferred form).
		altsyncram #(
			.address_aclr_b("NONE"),
			.address_reg_b("CLOCK0"),
			.byte_size(8),
			.clock_enable_input_a("BYPASS"),
			.clock_enable_input_b("BYPASS"),
			.clock_enable_output_b("BYPASS"),
			.intended_device_family("Cyclone V"),
			.lpm_type("altsyncram"),
			.numwords_a(2**RAMSIZEBITS),
			.numwords_b(2**RAMSIZEBITS),
			.operation_mode("DUAL_PORT"),
			.outdata_aclr_b("NONE"),
			.outdata_reg_b("UNREGISTERED"),
			.power_up_uninitialized("FALSE"),
			.read_during_write_mode_mixed_ports("DONT_CARE"),
			.widthad_a(RAMSIZEBITS),
			.widthad_b(RAMSIZEBITS),
			.width_a(32),
			.width_b(32),
			.width_byteena_a(4)
		)
		ram (
			.clock0 (CLK),

			.address_a(memory_addr_a),
			.byteena_a(memory_be),
			.data_a(memory_datain),
			.wren_a(memory_we[i]),

			.address_b(read_addr[RAMSIZEBITS - 1:0]),
			.q_b(readdata_cache[i]),

			.aclr0(1'b0),
			.aclr1(1'b0),
			.addressstall_a(1'b0),
			.addressstall_b(1'b0),
			.byteena_b(1'b1),
			.clock1(1'b1),
			.clocken0(1'b1),
			.clocken1(1'b1),
			.clocken2(1'b1),
			.clocken3(1'b1),
			.data_b(32'b0),
			.eccstatus(),
			.q_a(),
			.rden_a(1'b1),
			.rden_b(1'b1),
			.wren_b(1'b0)
		);
`else
		(* ram_style = "block" *)
		reg [31:0] ram_mem [0:(2**RAMSIZEBITS)-1];
		always @(posedge CLK) begin
			if (memory_we[i]) begin
				if (memory_be[0]) ram_mem[memory_addr_a][7:0]   <= memory_datain[7:0];
				if (memory_be[1]) ram_mem[memory_addr_a][15:8]  <= memory_datain[15:8];
				if (memory_be[2]) ram_mem[memory_addr_a][23:16] <= memory_datain[23:16];
				if (memory_be[3]) ram_mem[memory_addr_a][31:24] <= memory_datain[31:24];
			end
		end

		reg [31:0] ram_q_b;
		always @(posedge CLK) ram_q_b <= ram_mem[read_addr[RAMSIZEBITS-1:0]];
		assign readdata_cache[i] = ram_q_b;
`endif
	end
endgenerate

endmodule

module l1_snoop_fifo
#(
	parameter width  = 62,
	parameter widthu = 7
)
(
	input                   clk,
	input                   sclr,
	input                   wrreq,
	input  [width-1:0]      data,
	input                   rdreq,
	output                  empty,
	output [width-1:0]      q,
	output                  q_valid
);

localparam depth = (1 << widthu);

(* ram_style = "block" *)
reg [width-1:0] mem [0:depth-1];

reg [widthu-1:0] rd_index;
reg [widthu-1:0] wr_index;
reg [widthu:0]   usedw;
reg              q_valid_r;
reg [width-1:0]  q_r;

wire empty_w = (usedw == 0);
wire full_w  = (usedw == depth);
wire do_read = !empty_w && !q_valid_r;
wire do_pop  = rdreq && q_valid_r;

always @(posedge clk) begin
	if (sclr) begin
		rd_index  <= 0;
		wr_index  <= 0;
		usedw     <= 0;
		q_valid_r <= 1'b0;
	end else begin
		if (do_read) begin
			q_r       <= mem[rd_index];
			q_valid_r <= 1'b1;
		end else if (do_pop) begin
			q_valid_r <= 1'b0;
		end

		if (wrreq && !full_w) begin
			mem[wr_index] <= data;
			wr_index      <= wr_index + 1'b1;
		end

		if (do_pop) rd_index <= rd_index + 1'b1;

		case ({wrreq && !full_w, do_pop})
			2'b10:   usedw <= usedw + 1'b1;
			2'b01:   usedw <= usedw - 1'b1;
			default: usedw <= usedw;
		endcase
	end
end

assign empty   = empty_w;
assign q       = q_r;
assign q_valid = q_valid_r;

endmodule

