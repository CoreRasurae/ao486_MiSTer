# Standalone FPU synthesis (see FPU_LUT_reduction.md section 46.5 / 48.5).
# usage: vivado -mode batch -source synth_fpu.tcl -tclargs <outdir> [directive] [flatten] [jobs]
set outdir  [lindex $argv 0]
set direc   [expr {[llength $argv] > 1 ? [lindex $argv 1] : "Default"}]
set flatten [expr {[llength $argv] > 2 ? [lindex $argv 2] : "none"}]
set jobs    [expr {[llength $argv] > 3 ? [lindex $argv 3] : 8}]
set part xczu3eg-sfvc784-1-e
file mkdir $outdir
# source list: fpu_files.tcl (pre-v2 / stage 1) or FPU_FILES=fpu_files_v2.tcl in
# the environment for the microcoded core
set flist fpu_files.tcl
if {[info exists env(FPU_FILES)]} { set flist $env(FPU_FILES) }
source [file dirname [info script]]/$flist
read_verilog $fpu_src
synth_design -top fpu80487 -part $part -mode out_of_context -flatten_hierarchy $flatten -directive $direc
report_utilization -file $outdir/util.rpt
report_utilization -hierarchical -hierarchical_depth 6 -file $outdir/hier.rpt
# primitive census for LUT attribution by signal root
set fh [open $outdir/cells.txt w]
foreach c [get_cells -hier -filter {IS_PRIMITIVE == 1}] {
    puts $fh "[get_property NAME $c] [get_property REF_NAME $c]"
}
close $fh
set fh [open $outdir/summary.txt w]
foreach p [get_cells -hier -filter {IS_PRIMITIVE == 1}] { puts $fh [get_property REF_NAME $p] }
close $fh
puts "SYNTH_DONE"
