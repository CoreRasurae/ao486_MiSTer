# FPU standalone source list - must mirror CoreTCL/scripts/add_ao486_sources.tcl
# FPU_ROOT in the environment selects another tree (scratch copies for
# synthesis experiments)
set default_root [file normalize [file join [file dirname [info script]] .. .. .. ..]]
set root [expr {[info exists env(FPU_ROOT)] ? $env(FPU_ROOT) : $default_root}]
set fpu_src [list \
    $root/rtl/ao486/fpu/fpu_def.v \
    $root/rtl/ao486/fpu/fpu_seq.v \
    $root/rtl/ao486/fpu/fpu_core.v \
    $root/rtl/ao486/fpu/fpu_opfile.v \
    $root/rtl/ao486/fpu/fpu80487.v ]
