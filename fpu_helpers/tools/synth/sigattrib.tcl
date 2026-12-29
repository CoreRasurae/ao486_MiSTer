# Exact LUT attribution of a FLATTENED netlist by reachability
# (FPU_LUT_reduction.md 49.9).  A combinational cell belongs to every sink group
# (register group, memory, DSP, output port) that it can reach through
# combinational logic.  Prints the biggest sink-set classes (the real functional
# blocks) and, per group, the cells it reaches and the cells that reach nothing else.
#
#   tools/synth/sigattrib.tcl <flattened.dcp>
#
# The checkpoint must be FLATTENED (cones do not cross hierarchy boundaries):
#   vivado -mode batch -source <tcl>   with
#     source tools/synth/fpu_files_v2.tcl ; read_verilog $fpu_src ;
#     synth_design -top fpu80487 -part xczu3eg-sfvc784-1-e -mode out_of_context \
#         -flatten_hierarchy full ; write_checkpoint <flat.dcp>
# (FPU_ROOT in the environment selects another tree, as for run.sh).  Run from
# a directory where Vivado may write (fakeudev first in LD_LIBRARY_PATH as in
# run.sh).  The net-root census (census.py -r) names the pieces of a shared
# cone after whichever register they reach; this is the exact partition.
set dcp [lindex $argv 0]
open_checkpoint $dcp
array set FI {} ; array set KIND {}
set ffs {}; set sinks {}
set nlut 0
foreach c [get_cells -hier -filter {IS_PRIMITIVE == 1}] {
    set nm [get_property NAME $c]; set rt [get_property REF_NAME $c]
    if {[string match "LUT*" $rt]} { set KIND($nm) LUT; incr nlut } elseif {[string match "CARRY*" $rt] || [string match "MUXF*" $rt]} { set KIND($nm) CARRY } else { set KIND($nm) SINK }
    if {![string match "FD*" $rt] && [string match "*REG*" $rt]} { }
}
# connectivity (combinational fan-in of every cell)
foreach c [get_cells -hier -filter {IS_PRIMITIVE == 1}] {
    set nm [get_property NAME $c]
    set ins {}
    foreach p [get_pins -quiet -of $c -filter {DIRECTION == IN}] {
        set n [get_nets -quiet -of $p]
        if {[llength $n] == 0} { continue }
        set drv [get_pins -quiet -of $n -filter {DIRECTION == OUT}]
        if {[llength $drv] == 0} { continue }
        set dc [get_cells -quiet -of $drv]
        if {[llength $dc] == 0} { continue }
        lappend ins [get_property NAME $dc]
    }
    set FI($nm) $ins
}
puts "connectivity: [array size FI] primitives, $nlut LUTs"
# sink groups
proc groupof {nm} {
    set rules {
        {^ca_reg\[ ca} {^cb_reg\[ cb} {^y_r_reg\[ y_r} {jamf_reg jamf} {^stk_reg stk}
        {lzc_r_reg lzc} {lz0_f_reg lzc} {^(zf|sf_r|cf)_reg flags} {^sfr_reg\[ flags}
        {^(ofd_hi|ofd_lo|ofd_es|ofa|ofw|loop|shreg|shpw|shpwn)_reg io}
        {^iu_[a-z_]*_reg iu} {wrf[01]_reg wrf} {^stk[012]_reg stack} {opfile opfile}
        {uw_reg seq} {link[0-9]_reg seq} {^(res|sw|tw|top|memc|xtmp|mem_r|irq)_reg top}
        {^(cc|mode|subm|swapm|dstm|c1clr|rd|cmd|aux)[a-z0-9_]*_reg top}
        {^(ma|mb)_reg dsp} {prod_reg\[ dsp} {^(cstate|qstate|qstep|step|beat|rbeat)_reg top}
    }
    foreach {re g} $rules { if {[regexp $re $nm]} { return $g } }
    if {[regexp {_reg} $nm]} { return [regsub -all {\[\d+\]} [regsub {_reg.*} $nm ""] ""] }
    return ""
}
array set GROUPCELLS {}
set other {}
foreach c [get_cells -hier -filter {IS_PRIMITIVE == 1}] {
    set nm [get_property NAME $c]; set rt [get_property REF_NAME $c]
    if {[string match "FD*" $rt]} {
        set g [groupof $nm]
        if {$g ne ""} { lappend GROUPCELLS($g) $nm } else { lappend other $nm }
    } elseif {[string match "RAM*" $rt] || [string match "RAMB*" $rt]} {
        set g [groupof $nm]
        if {$g eq ""} { set g "ram:[regsub -all {\[\d+\]} $nm ""]" }
        lappend GROUPCELLS($g) $nm
    }
}
# output ports: the cells driving them get an extra pseudo-group
foreach p [get_ports -filter {DIRECTION == OUT}] {
    set n [get_nets -quiet -of $p]; if {[llength $n] == 0} { continue }
    foreach drv [get_pins -quiet -of $n -filter {DIRECTION == OUT}] {
        set dc [get_cells -quiet -of $drv]
        if {[llength $dc] == 0} { continue }
        lappend GROUPCELLS(out) [get_property NAME $dc]
    }
}
if {[llength $other] > 0} { puts "ungrouped registers: [llength $other] ([lrange $other 0 5] ...)" }
array set MEMBER {}
foreach g [array names GROUPCELLS] {
    set seen [dict create]; set stack $GROUPCELLS($g)
    foreach x $stack { dict set seen $x 1 }
    while {[llength $stack] > 0} {
        set c [lindex $stack end]; set stack [lrange $stack 0 end-1]
        if {![info exists FI($c)]} { continue }
        if {[info exists KIND($c)] && [string equal $KIND($c) SINK] && [lsearch -exact $GROUPCELLS($g) $c] < 0} { continue }
        foreach d $FI($c) {
            if {[dict exists $seen $d]} { continue }
            dict set seen $d 1
            if {[info exists KIND($d)] && [string equal $KIND($d) SINK]} { continue }
            lappend stack $d
        }
    }
    foreach c [dict keys $seen] { lappend MEMBER($c) $g }
}
array set SIGCOUNT {}; array set GCON {}; array set GEXC {}
foreach c [array names MEMBER] {
    if {![info exists KIND($c)] || ![string equal $KIND($c) LUT]} { continue }
    set gs [lsort -unique $MEMBER($c)]
    set sig [join $gs "+"]
    if {[info exists SIGCOUNT($sig)]} { incr SIGCOUNT($sig) } else { set SIGCOUNT($sig) 1 }
    foreach g $gs { if {[info exists GCON($g)]} { incr GCON($g) } else { set GCON($g) 1 } }
    if {[llength $gs] == 1} { if {[info exists GEXC($gs)]} { incr GEXC($gs) } else { set GEXC($gs) 1 } }
}
puts ""
puts "LUT CELLS BY EXACT SINK SET (top 30):"
set siglist {}; foreach s [array names SIGCOUNT] { lappend siglist [list [set SIGCOUNT($s)] $s] }
foreach sig [lsort -integer -decreasing -index 0 $siglist] {
    if {[incr k] > 30} { break }
    puts [format "  %5d  %s" [lindex $sig 0] [lindex $sig 1]]
}
puts ""
puts "LUTs reachable from each sink group (cone) and reachable from nothing else (exclusive):"
set glist {}; foreach g [array names GCON] { lappend glist [list [set GCON($g)] $g] }
foreach g [lsort -integer -decreasing -index 0 $glist] {
    puts [format "  %-10s cone %5d   exclusive %5d" [lindex $g 1] [lindex $g 0] [expr {[info exists GEXC([lindex $g 1])] ? $GEXC([lindex $g 1]) : 0}]]
}
exit
