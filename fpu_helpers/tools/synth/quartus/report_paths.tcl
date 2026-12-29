# ---------------------------------------------------------------------------------------------
# report_paths.tcl - detailed timing report of the standalone FPU (run after quartus_sta):
#
#   quartus_sta -t report_paths.tcl            (cwd = the project directory)
#
#   sta_paths_summary.rpt : the worst 300 setup paths, one line each (start, end, slack,
#                           levels, total delay) - the input of path_classes.py
#   sta_paths_full.rpt    : the worst 40 setup paths with the complete node list
#   sta_worst_full.rpt    : the worst path alone
# ---------------------------------------------------------------------------------------------
# quartus_sta -t report_paths.tcl <project> [revision]
if { [llength $argv] > 1 } {
    project_open [lindex $argv 0] -revision [lindex $argv 1]
} else {
    project_open [lindex $argv 0]
}
create_timing_netlist
read_sdc
update_timing_netlist

report_timing -setup -npaths 300 -detail summary -file sta_paths_summary.rpt
report_timing -setup -npaths 40  -detail full_path -file sta_paths_full.rpt
report_timing -setup -npaths 1   -detail full_path -file sta_worst_full.rpt
report_timing -hold  -npaths 10  -detail summary -file sta_hold_summary.rpt

delete_timing_netlist
project_close
