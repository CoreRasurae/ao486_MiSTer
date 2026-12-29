project_open ao486
create_timing_netlist
read_sdc
update_timing_netlist
# the FPU path classes (the timing constraints validation of the whole fpu_clk domain -
# every constraint as applied, and every path class at 90 MHz and at 47.4 MHz - is
# check_fpu_constraints.sh, which core_fit.sh runs after this script)
set fpu [get_registers -nowarn [list {*fpu80487_inst|*} {*fpu_link_inst|*}]]
set q   [get_registers -nowarn {*fpu_aux_q*}]
puts "FPU domain registers: [get_collection_size $fpu], adapter queue registers: [get_collection_size $q]"
report_timing -setup -npaths 30  -detail summary -from $fpu -to $fpu -file fpu_internal.rpt
report_timing -setup -npaths 30  -detail summary -to $fpu -file to_fpu.rpt
report_timing -setup -npaths 30  -detail summary -from $fpu -file from_fpu.rpt
# the queue's paths INTO the FPU (the auxiliary write payload); the queue's paths into the
# CPU's own ready chain (fpu_aux_q_empty -> exe_ready -> rd_ready ...) are the core's class
report_timing -setup -npaths 10  -detail summary -from $q -to $fpu -file from_queue.rpt
report_timing -hold  -npaths 10  -detail summary -to $fpu -file hold_to_fpu.rpt
report_timing -hold  -npaths 10  -detail summary -from $fpu -file hold_from_fpu.rpt
delete_timing_netlist
project_close
