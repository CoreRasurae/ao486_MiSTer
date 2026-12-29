`timescale 1ns/1ps
`include "defines.v"
module tb_robot_fpu;
reg clk=0, rst_n=0; reg [7:0] iv=0; reg ido=0; wire idone;
reg fpu_en=1'b1;   // +FPUOFF forces the 486SX disabled path
reg fpu_half=1'b0;   // +FPUHALF: the FPU on clk / 2 (CPU clocks above 47 MHz, ao486.sv)
reg cache_dis=1'b1;   // +CACHEON: the core's L1 caches enabled (the board's default; the OSD L1/L2 Cache = On)
wire [29:0] avm_address; wire [31:0] avm_writedata; wire [3:0] avm_byteenable, avm_burstcount;
wire avm_write, avm_read; reg avm_waitrequest=0, avm_readdatavalid=0; reg [31:0] avm_readdata=0;
wire [23:0] dma_address; wire dma_16bit,dma_write,dma_read,dma_readdatavalid,dma_waitrequest; wire [15:0] dma_readdata;
wire io_read_do,io_read_done,io_write_do,io_write_done; wire [15:0] io_read_address,io_write_address; wire [2:0] io_read_length,io_write_length; wire [31:0] io_read_data,io_write_data;
assign dma_address=0; assign dma_16bit=0; assign dma_write=0; assign dma_read=0;
assign io_read_done=0; assign io_write_done=0; assign io_read_data=0;
// +IRQRAIN (fpu_irq): request INT 3Fh again and again, with a period sweeping
// over 3..235 cycles, so that the acceptance lands on every instruction
// boundary and on every cycle of the 80487's busy time.  The request is held
// until the CPU reports the acceptance (interrupt_done), as the 8259 holds
// INTR until the handler's EOI.
integer irq_rain=0, irq_t=0, irq_period=3;
initial if ($test$plusargs("IRQRAIN")) irq_rain=1;
// +IRRFPU: the 80487 clocks on arbitrary core edges.  The divider's enable is
// driven from here with random 1..2-cycle stretches and a random start, so the
// FPU clock is clk, clk / 2, clk / 3, with any phase - the CPU <-> FPU
// handshake (rtl/ao486/fpu_link.v) must not care which core edge the FPU takes.
reg irr_en=0; integer irr_cnt=0; integer irr_seed=1;
always @(negedge clk) if (rst_n && $test$plusargs("IRRFPU")) begin
 if (irr_cnt==0) begin irr_en<=($random(irr_seed)&1); irr_cnt<=1+($random(irr_seed)&1); end
 else irr_cnt<=irr_cnt-1;
end
always @(posedge clk) if (rst_n && $test$plusargs("IRRFPU")) force dut.fpu_clk_div_inst.en = irr_en;
always @(posedge clk) begin
 if (!rst_n) begin ido<=0; irq_t<=0; irq_period<=3; end
 else if (irq_rain) begin
  if (ido) begin if (idone) begin ido<=0; irq_t<=0; irq_period<=(irq_period>=235)?3:irq_period+1; end end
  else begin irq_t<=irq_t+1; if (irq_t>=irq_period) begin ido<=1; iv<=8'h3F; end end
 end
end
ao486 dut(.clk(clk),.rst_n(rst_n),.fpu_enable(fpu_en),.fpu_half_clock(fpu_half),.a20_enable(1'b1),.cache_disable(cache_dis),
 .interrupt_do(ido),.interrupt_vector(iv),.interrupt_done(idone),
 .avm_address(avm_address),.avm_writedata(avm_writedata),.avm_byteenable(avm_byteenable),.avm_burstcount(avm_burstcount),
 .avm_write(avm_write),.avm_read(avm_read),.avm_waitrequest(avm_waitrequest),.avm_readdatavalid(avm_readdatavalid),.avm_readdata(avm_readdata),
 .dma_address(dma_address),.dma_16bit(dma_16bit),.dma_write(dma_write),.dma_writedata(16'd0),.dma_read(dma_read),.dma_readdata(dma_readdata),.dma_readdatavalid(dma_readdatavalid),.dma_waitrequest(dma_waitrequest),
 .io_read_do(io_read_do),.io_read_address(io_read_address),.io_read_length(io_read_length),.io_read_data(io_read_data),.io_read_done(io_read_done),
 .io_write_do(io_write_do),.io_write_address(io_write_address),.io_write_length(io_write_length),.io_write_data(io_write_data),.io_write_done(io_write_done));
always #5 clk=~clk;
reg [31:0] mem[0:(1<<20)-1];
reg [31:0] baddr = 0; reg [3:0] bleft = 0; reg bactive = 0;
always @(posedge clk) begin
 avm_readdatavalid<=0;
 if (avm_write) begin
  if (avm_byteenable[0]) mem[avm_address][7:0]<=avm_writedata[7:0];
  if (avm_byteenable[1]) mem[avm_address][15:8]<=avm_writedata[15:8];
  if (avm_byteenable[2]) mem[avm_address][23:16]<=avm_writedata[23:16];
  if (avm_byteenable[3]) mem[avm_address][31:24]<=avm_writedata[31:24];
 end
 if (avm_read) begin
  avm_readdata<=mem[avm_address]; avm_readdatavalid<=1;
  bleft<=avm_burstcount-1; baddr<=avm_address+1; bactive<=avm_burstcount>1;
 end else if (bactive) begin
  avm_readdata<=mem[baddr]; avm_readdatavalid<=1; baddr<=baddr+1;
  if (bleft==1) bactive<=0; bleft<=bleft-1;
 end
end
// ... and the run ends once the image has written MAGIC or a failure (I32 at
// 0x2140): the rain would otherwise fill the whole +CYCLES budget
reg finished=0; integer grace=0;
always @(posedge clk) if (irq_rain && rst_n) begin
 if (mem[32'h00000889]==32'h600DF00D || (mem[32'h00000850]!=32'h00000090 && mem[32'h00000850]!=32'd0)) finished<=1;
 if (finished) grace<=grace+1;
end
integer i;
integer cycles=300000;
reg [1023:0] hexfile;
initial begin
 if ($test$plusargs("FPUOFF")) fpu_en=1'b0;
 if ($test$plusargs("FPUHALF")) fpu_half=1'b1;
 if ($test$plusargs("CACHEON")) cache_dis=1'b0;
 for(i=0;i<(1<<20);i=i+1) mem[i]=32'h00000090;
 if (!$value$plusargs("HEX=%s", hexfile)) hexfile="smoke.hex";
 $readmemh(hexfile,mem);
 rst_n=0; repeat(50)@(posedge clk); rst_n=1;
 if (!$value$plusargs("CYCLES=%d", cycles)) cycles=300000;   // +CYCLES: longer budget (fpu_irq)
 for(i=0; i<cycles && !(finished && grace>64); i=i+1) @(posedge clk);
  $display("DONE magic=%h eip=%h cs=%h",mem[32'h00000889],dut.eip,dut.pipeline_inst.write_inst.write_register_inst.cs);
 $display("M1000=%h M1004=%h M1008=%h",mem[32'h00000400],mem[32'h00000401],mem[32'h00000402]);
 $display("R32=%h",mem[32'h00000880]);
 $display("R64=%h %h",mem[32'h00000882],mem[32'h00000883]);
 $display("R80=%h %h %h",mem[32'h00000884],mem[32'h00000885],mem[32'h00000886]);
 $display("T0=%h %h %h T1=%h %h %h T2=%h %h %h T3=%h %h %h T4=%h %h %h",
   mem[32'h8C0],mem[32'h8C1],mem[32'h8C2]&32'hFFFF,
   mem[32'h8C4],mem[32'h8C5],mem[32'h8C6]&32'hFFFF,
   mem[32'h8C8],mem[32'h8C9],mem[32'h8CA]&32'hFFFF,
   mem[32'h8CC],mem[32'h8CD],mem[32'h8CE]&32'hFFFF,
   mem[32'h8D0],mem[32'h8D1],mem[32'h8D2]&32'hFFFF);
 $display("T5=%h %h %h T6=%h %h %h T7=%h %h %h T8=%h %h %h T9=%h %h %h",
   mem[32'h8D4],mem[32'h8D5],mem[32'h8D6]&32'hFFFF,
   mem[32'h8D8],mem[32'h8D9],mem[32'h8DA]&32'hFFFF,
   mem[32'h8DC],mem[32'h8DD],mem[32'h8DE]&32'hFFFF,
   mem[32'h8E0],mem[32'h8E1],mem[32'h8E2]&32'hFFFF,
   mem[32'h8E4],mem[32'h8E5],mem[32'h8E6]&32'hFFFF);
 $display("I32=%h I64=%h %h SW=%h",mem[32'h00000850],mem[32'h00000852],mem[32'h00000853],mem[32'h00000888]);
 $finish;
end
endmodule