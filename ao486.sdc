derive_pll_clocks
derive_clock_uncertainty

set clk_sys   {*|pll|pll_inst|altera_pll_i|*[0].*|divclk}
set clk_uart1 {*|pll|pll_inst|altera_pll_i|*[1].*|divclk}
set clk_mpu   {*|pll|pll_inst|altera_pll_i|*[2].*|divclk}
set clk_audio {pll_audio|pll_audio_inst|altera_pll_i|*[0].*|divclk}
set clk_vga   {*|pll|pll_inst|altera_pll_i|*[4].*|divclk}
set clk_uart2 {*|pll|pll_inst|altera_pll_i|*[5].*|divclk}

set_false_path -from [get_clocks $clk_sys]   -to [get_clocks $clk_vga]
set_false_path -from [get_clocks $clk_vga]   -to [get_clocks $clk_sys]

set_false_path -from [get_clocks $clk_audio] -to [get_clocks $clk_sys]
set_false_path -from [get_clocks $clk_sys]   -to [get_clocks $clk_audio]

set_false_path -from [get_clocks $clk_sys]   -to [get_clocks $clk_uart1]
set_false_path -from [get_clocks $clk_uart1] -to [get_clocks $clk_sys]
set_false_path -from [get_clocks $clk_sys]   -to [get_clocks $clk_uart2]
set_false_path -from [get_clocks $clk_uart2] -to [get_clocks $clk_sys]

set_false_path -from [get_clocks $clk_sys]   -to [get_clocks $clk_mpu]
set_false_path -from [get_clocks $clk_mpu]   -to [get_clocks $clk_sys]

set_multicycle_path -from {emu:emu|reset*} -setup 2
set_multicycle_path -from {emu:emu|reset*} -hold 1

# 80487 clock (rtl/ao486/fpu_clk_div.v - a fixed policy of ao486.sv: every CPU clock
# above 47 MHz runs the FPU on clk / 2).
#
set fpu_clk_net [get_nets -nowarn {*fpu_clk_div_inst|fpu_clk}]
set fpu_src_pin [get_nodes -nowarn {*fpu_clk_div_inst|clkena_inst|inclk}]
set fpu_out_pin [get_nodes -nowarn {*fpu_clk_div_inst|clkena_inst|outclk}]
if { [get_collection_size $fpu_clk_net] == 0 || [get_collection_size $fpu_src_pin] == 0 || [get_collection_size $fpu_out_pin] == 0 } {
    post_message -type error "ao486.sdc: 80487 clock not found (net *fpu_clk_div_inst|fpu_clk: [get_collection_size $fpu_clk_net], node *fpu_clk_div_inst|clkena_inst|inclk: [get_collection_size $fpu_src_pin], node *fpu_clk_div_inst|clkena_inst|outclk: [get_collection_size $fpu_out_pin]) - the FPU domain would be unconstrained (rtl/ao486/fpu_clk_div.v)"
} else {
    create_generated_clock -name fpu_clk -divide_by 1 -source $fpu_src_pin $fpu_out_pin
}

set fpu_pat_core    {*fpu80487_inst|*}
set fpu_pat_state   {*fpu_link_inst|aux_committed*}
set fpu_pat_capture [list {*fpu_link_inst|cmd_req_s*} {*fpu_link_inst|aux_req_s*}]
set fpu_pat_domain  [list $fpu_pat_core {*fpu_link_inst|*}]
set fpu_pat_payload [list $fpu_pat_core $fpu_pat_state]
set fpu_core_regs    [get_registers -nowarn $fpu_pat_core]
set fpu_link_state   [get_registers -nowarn $fpu_pat_state]
set fpu_link_capture [get_registers -nowarn $fpu_pat_capture]
set fpu_link_all     [get_registers -nowarn {*fpu_link_inst|*}]
set fpu_domain       [get_registers -nowarn $fpu_pat_domain]
set fpu_payload      [get_registers -nowarn $fpu_pat_payload]
foreach {fpu_coll fpu_what} [list $fpu_core_regs    "the 80487 ($fpu_pat_core)" \
                                  $fpu_link_state   "fpu_link.v aux_committed ($fpu_pat_state)" \
                                  $fpu_link_capture "the fpu_link.v capture registers ([join $fpu_pat_capture { }])" \
                                  $fpu_domain       "the fpu_clk domain ([join $fpu_pat_domain { }])" \
                                  $fpu_payload      "the FPU payload registers ([join $fpu_pat_payload { }])"] {
    if { [get_collection_size $fpu_coll] == 0 } {
        post_message -type error "ao486.sdc: no registers matched $fpu_what - the FPU domain would be unconstrained or over-constrained"
    }
}
# a register added to fpu_link.v must be classified above (launched by fpu_clk: state;
# launched by clk: capture) - an unclassified one would be timed single-cycle at 90 MHz
set fpu_link_unclassified [expr { [get_collection_size $fpu_link_all] - [get_collection_size $fpu_link_state] - [get_collection_size $fpu_link_capture] }]
if { $fpu_link_unclassified != 0 } {
    post_message -type error "ao486.sdc: $fpu_link_unclassified fpu_link.v register(s) are neither aux_committed (fpu_clk-launched) nor cmd_req_s / aux_req_s (clk-launched) - classify them in ao486.sdc"
}
if { [get_collection_size $fpu_domain] != [expr { [get_collection_size $fpu_core_regs] + [get_collection_size $fpu_link_all] }] } {
    post_message -type error "ao486.sdc: the fpu_clk domain collection does not consist of the 80487 and fpu_link.v registers exactly - a pattern matches something else"
}
if { [get_collection_size $fpu_domain] > 0 } {
    # FPU domain -> FPU domain: two core cycles on the half clock, one 47.4 MHz cycle on
    # the full clock (FPU-internal, fpu_link state -> 80487, 80487 -> fpu_link state,
    # cmd_req_s -> the 80487's accept logic)
    set_multicycle_path -setup 2 -from $fpu_domain -to $fpu_domain
    set_multicycle_path -hold  1 -from $fpu_domain -to $fpu_domain
    set_max_delay 21.111 -from $fpu_domain -to $fpu_domain
    # CPU -> FPU payload (command, auxiliary write queue): the same two relationships
    set_multicycle_path -setup 2 -from [get_clocks $clk_sys] -to $fpu_payload
    set_multicycle_path -hold  1 -from [get_clocks $clk_sys] -to $fpu_payload
    set_max_delay 21.111 -from [get_clocks $clk_sys] -to $fpu_payload
}
if { [get_collection_size $fpu_link_capture] > 0 } {
    set_multicycle_path -setup 1 -from [get_clocks $clk_sys] -to $fpu_link_capture
    set_multicycle_path -hold  0 -from [get_clocks $clk_sys] -to $fpu_link_capture
}

set fpu_en_reg [get_registers -nowarn {*fpu_clk_div_inst|en}]
if { [get_collection_size $fpu_en_reg] == 0 } {
    post_message -type error "ao486.sdc: the 80487 clock divider register *fpu_clk_div_inst|en was not found"
} else {
    set_false_path -to $fpu_en_reg
}

set fpu_enable_src [get_registers -nowarn {*hps_io:hps_io|status[61]*}]
if { [get_collection_size $fpu_enable_src] == 0 } {
    post_message -type warning "ao486.sdc: the OSD register of the FPU enable (*hps_io:hps_io|status[61]*) was not found - its false path relies on the clock groups of sys_top.sdc"
} else {
    set_false_path -from $fpu_enable_src
}
