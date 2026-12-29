# ---------------------------------------------------------------------------------------------
# fpu_half_clock.xdc - 80487 half clock on AMD/Xilinx (the counterpart of the block
# "80487 clock" in ao486.sdc): for CPU clocks above 47 MHz the FPU runs on clk / 2.
#
# rtl/ao486/fpu_clk_div.v drives the FPU with clk & en, en toggled on the falling edge of
# the core clock: every FPU clock edge coincides with a core clock edge and the FPU
# registers update on every second one.  A path between two registers of the FPU domain
# therefore has two core cycles.  The CPU <-> FPU interface is the handshake of
# rtl/ao486/fpu_link.v: the command request and the auxiliary write request are
# registered on the FPU clock first (cmd_req_s, aux_req_s) and the CPU holds request and
# payload until the FPU answers (busy / aux_ack), so every CPU -> FPU payload path
# (command, auxiliary write queue) has two core cycles as well - except the two handshake
# capture registers themselves, which are single-cycle.  FPU -> CPU paths stay
# single-cycle: the CPU may sample an FPU output at the next core edge.
#
# The FPU domain is the 80487 AND the registers of fpu_link.v (clocked by fpu_clk):
# aux_committed (launched by fpu_clk: the auxiliary write strobe into the stack file) and
# cmd_req_s / aux_req_s (launched by the core clock: single-cycle from the CPU).  The
# same structure as ao486.sdc (2026-12-28, timing constraints validation); a register
# added to fpu_link.v must be classified here.
#
# Not needed while the Senhor port runs the FPU on the full clock (rtl/system.v ties
# fpu_half_clock = 0; the FPU is timing-closed at 133 MHz on xczu3eg-sfvc784-1-e,
# FPU_LUT_reduction.md 52.1).  With -gated_clock_conversion off Vivado keeps the gate as a
# gated global clock; with it on the gate becomes a clock enable - the constraints are the
# same in both cases.  Source this file after the main constraints of the CoreTCL project.
# (Written without a Vivado installation - unchecked, like the rest of this file.)
# ---------------------------------------------------------------------------------------------
set fpu_inst     [get_cells -quiet -hierarchical -filter {NAME =~ *fpu80487_inst/*}]
set fpu_link     [get_cells -quiet -hierarchical -filter {NAME =~ *fpu_link_inst/*}]
set fpu_link_cap [get_cells -quiet -hierarchical -filter {NAME =~ *fpu_link_inst/cmd_req_s* || NAME =~ *fpu_link_inst/aux_req_s*}]
set core_clk     [get_clocks -quiet -of_objects [get_pins -quiet -hierarchical -filter {NAME =~ *fpu_clk_div_inst/clk}]]
if { [llength $fpu_inst] > 0 } {
    # the whole domain: two core cycles between any two of its registers (80487 internal,
    # fpu_link.v <-> 80487, cmd_req_s -> the 80487's accept logic)
    set fpu_domain [concat $fpu_inst $fpu_link]
    set_multicycle_path -setup 2 -from $fpu_domain -to $fpu_domain
    set_multicycle_path -hold  1 -from $fpu_domain -to $fpu_domain
    # every CPU -> FPU payload path: two core cycles (the same exceptions as in ao486.sdc)
    if { [llength $core_clk] > 0 } {
        set fpu_payload [concat $fpu_inst [get_cells -quiet -hierarchical -filter {NAME =~ *fpu_link_inst/aux_committed*}]]
        set_multicycle_path -setup 2 -from $core_clk -to $fpu_payload
        set_multicycle_path -hold  1 -from $core_clk -to $fpu_payload
        # ... except the handshake capture registers of fpu_link.v: single-cycle
        if { [llength $fpu_link_cap] > 0 } {
            set_multicycle_path -setup 1 -from $core_clk -to $fpu_link_cap
            set_multicycle_path -hold  0 -from $core_clk -to $fpu_link_cap
        }
    }
}
