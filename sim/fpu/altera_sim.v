// Behavioral simulation models of the Altera memory primitives used by the
// cache/FPU.  Testbench-only; not listed in files.qip.
module altdpram #(
    parameter width=1, parameter widthad=1,
    parameter indata_aclr="OFF", parameter indata_reg="INCLOCK",
    parameter intended_device_family="Cyclone V", parameter lpm_type="altdpram",
    parameter outdata_aclr="OFF", parameter outdata_reg="UNREGISTERED",
    parameter ram_block_type="MLAB", parameter rdaddress_aclr="OFF",
    parameter rdaddress_reg="UNREGISTERED", parameter rdcontrol_aclr="OFF",
    parameter rdcontrol_reg="UNREGISTERED",
    parameter read_during_write_mode_mixed_ports="CONSTRAINED_DONT_CARE",
    parameter width_byteena=1, parameter wraddress_aclr="OFF",
    parameter wraddress_reg="INCLOCK", parameter wrcontrol_aclr="OFF",
    parameter wrcontrol_reg="INCLOCK"
)(
    input wire inclock, input wire outclock,
    input wire aclr, input wire sclr, input wire inclocken, input wire outclocken,
    input wire rden, input wire [width_byteena-1:0] byteena,
    input wire rdaddressstall, input wire wraddressstall,
    input wire [width-1:0] data,
    input wire [widthad-1:0] rdaddress,
    input wire [widthad-1:0] wraddress,
    input wire wren,
    output wire [width-1:0] q
);
    reg [width-1:0] mem [0:(1<<widthad)-1];
    integer i;
    initial for (i=0; i<(1<<widthad); i=i+1) mem[i] = {width{1'b0}};
    assign q = mem[rdaddress];
    always @(posedge inclock) if (wren) mem[wraddress] <= data;
endmodule

module altsyncram #(
    parameter address_aclr_b="NONE", parameter address_reg_b="CLOCK0",
    parameter byte_size=8, parameter clock_enable_input_a="BYPASS",
    parameter clock_enable_input_b="BYPASS", parameter clock_enable_output_b="BYPASS",
    parameter intended_device_family="Cyclone V", parameter lpm_type="altsyncram",
    parameter numwords_a=1, parameter numwords_b=1, parameter operation_mode="DUAL_PORT",
    parameter outdata_aclr_b="NONE", parameter outdata_reg_b="UNREGISTERED",
    parameter power_up_uninitialized="FALSE",
    parameter read_during_write_mode_mixed_ports="DONT_CARE",
    parameter widthad_a=1, parameter widthad_b=1,
    parameter width_a=32, parameter width_b=32, parameter width_byteena_a=4
)(
    input wire clock0,
    input wire [widthad_a-1:0] address_a,
    input wire [3:0] byteena_a,
    input wire [width_a-1:0] data_a,
    input wire wren_a,
    input wire [widthad_b-1:0] address_b,
    output wire [width_b-1:0] q_b,
    input wire aclr0, aclr1, addressstall_a, addressstall_b,
    input wire clock1, clocken0, clocken1, clocken2, clocken3,
    input wire [width_b-1:0] data_b,
    input wire rden_a, input wire rden_b, input wire wren_b, input wire [3:0] byteena_b,
    output wire [width_a-1:0] q_a, output wire [7:0] eccstatus
);
    reg [31:0] mem [0:(1<<widthad_a)-1];
    reg [widthad_b-1:0] address_b_reg;
    assign q_b = mem[address_b_reg];
    integer k;
    always @(posedge clock0) begin
        address_b_reg <= address_b;
        if (wren_a) for (k=0;k<4;k=k+1)
            if (byteena_a[k]) mem[address_a][k*8 +: 8] <= data_a[k*8 +: 8];
    end
endmodule
