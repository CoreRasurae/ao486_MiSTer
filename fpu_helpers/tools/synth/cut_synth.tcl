# Timing-driven synthesis of a cut-out (FPU_LUT_reduction.md 49.4 "cut-out
# method", 50.10 task 1): a small stand-alone module is synthesised out of
# context with the clock constraint known to synth_design (see
# synth_fpu_timed.tcl for why the design is elaborated first); the checkpoint
# is placed and routed by timing_fpu.tcl (run_cut.sh does both steps).
# usage: vivado -mode batch -source cut_synth.tcl -tclargs <outdir> <period_ns> <top> <src1> [src2 ...]
set outdir  [lindex $argv 0]
set period  [lindex $argv 1]
set top     [lindex $argv 2]
set direc   "Default"
set srcs    [lrange $argv 3 end]
set part xczu3eg-sfvc784-1-e
file mkdir $outdir
read_verilog $srcs
synth_design -top $top -part $part -mode out_of_context -rtl -name rtl_1
create_clock -name clk -period $period [get_ports clk]
synth_design -top $top -part $part -mode out_of_context -flatten_hierarchy rebuilt -directive $direc
write_checkpoint -force $outdir/synth.dcp
report_utilization -file $outdir/util_synth.rpt
set fh [open $outdir/cells.txt w]
foreach c [get_cells -hier -filter {IS_PRIMITIVE == 1}] {
    puts $fh "[get_property NAME $c] [get_property REF_NAME $c]"
}
close $fh
puts "SYNTH_DONE"
