# Timing-driven synthesis of the standalone FPU (see FPU_LUT_reduction.md
# 49.4): the clock constraint must be known to synth_design.  Non-project mode
# rejects constraints before a design is open, so the design is elaborated
# first (synth_design -rtl), constrained, and then synthesised.  The result is
# saved as a checkpoint; place and route run from that checkpoint in a second
# Vivado process (timing_fpu.tcl), because a design that still has the
# elaborated RTL netlist in memory crashes Vivado 2020.1 at the end of
# route_design.
# usage: vivado -mode batch -source synth_fpu_timed.tcl -tclargs <outdir> <period_ns> [directive] [jobs]
set outdir  [lindex $argv 0]
set period  [lindex $argv 1]
set direc   [expr {[llength $argv] > 2 ? [lindex $argv 2] : "Default"}]
set jobs    [expr {[llength $argv] > 3 ? [lindex $argv 3] : 8}]
set part xczu3eg-sfvc784-1-e
file mkdir $outdir
set flist fpu_files.tcl
if {[info exists env(FPU_FILES)]} { set flist $env(FPU_FILES) }
source [file dirname [info script]]/$flist
read_verilog $fpu_src
synth_design -top fpu80487 -part $part -mode out_of_context -rtl -name rtl_1
create_clock -name clk -period $period [get_ports clk]
synth_design -top fpu80487 -part $part -mode out_of_context -flatten_hierarchy rebuilt -directive $direc
write_checkpoint -force $outdir/synth.dcp
report_utilization -file $outdir/util_synth.rpt
puts "SYNTH_DONE"
