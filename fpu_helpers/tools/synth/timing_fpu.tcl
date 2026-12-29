# Timing estimate of the standalone FPU: place and route the out-of-context
# netlist with a clock on `clk` (all inputs/outputs timed as if they came from
# / went to registers with zero delay, i.e. the register-to-register paths
# inside the FPU are what is measured).  The netlist is the timing-driven
# synthesis of synth_fpu_timed.tcl (run_timing.sh does both steps).
# usage: vivado -mode batch -source timing_fpu.tcl -tclargs <outdir> <period_ns> [directive] [jobs]
set outdir  [lindex $argv 0]
set period  [lindex $argv 1]
set direc   [expr {[llength $argv] > 2 ? [lindex $argv 2] : "Default"}]
set jobs    [expr {[llength $argv] > 3 ? [lindex $argv 3] : 8}]
open_checkpoint $outdir/synth.dcp
create_clock -name clk -period $period [get_ports clk]
# inputs / outputs are timed as if they came from / went to registers of the
# same clock with zero extra delay (max); the CPU-side registers have a real
# clock-to-out, 1 ns is assumed for the hold (min) analysis - with 0 every
# direct input -> register path would report a hold violation
set in_ports [get_ports -filter {DIRECTION == IN && NAME != clk}]
if {[llength $in_ports] > 0} { set_input_delay 0 $in_ports -clock clk }
if {[llength $in_ports] > 0} { set_input_delay -min 1.0 $in_ports -clock clk }
set out_ports [get_ports -filter {DIRECTION == OUT}]
if {[llength $out_ports] > 0} { set_output_delay 0 $out_ports -clock clk }
opt_design
place_design -directive $direc
phys_opt_design -directive $direc
# route without the directive: "Phase 11 Physical Synthesis in Router" of the
# Explore directive crashed Vivado 2020.1 (segfault after "Route finalize")
# in 4 of 7 runs on this design
route_design
report_utilization -file $outdir/util_routed.rpt
report_timing_summary -file $outdir/timing_summary.rpt
report_timing -max_paths 30 -nworst 1 -file $outdir/timing_paths.rpt
# worst path per endpoint pin for the path-class statistics (timing_classes.py)
report_timing -max_paths 6000 -nworst 1 -unique_pins -file $outdir/timing_uniq.rpt
write_checkpoint -force $outdir/post_route.dcp
set wns [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -setup]]
set whs [get_property SLACK [get_timing_paths -max_paths 1 -nworst 1 -hold]]
puts "TIMING_DONE wns=$wns whs=$whs"
