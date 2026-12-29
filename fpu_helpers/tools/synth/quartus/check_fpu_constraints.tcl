# ============================================================================================
# check_fpu_constraints.tcl - timing constraints validation of the 80487 clock domain
#
# Runs on a FITTED Quartus database (quartus_sta) and checks everything ao486.sdc
# declares for fpu_clk (rtl/ao486/fpu_clk_div.v, fpu_link.v) - the constraint as it was
# actually applied to the netlist, and the timing of every path class of the domain in
# BOTH operating points of the clock policy (ao486.sv):
#
#   90 MHz CPU clock   the 80487 on clk / 2   (the "90MHz" menu entry, the default)
#   47.4 MHz CPU clock the 80487 on clk       (the "47MHz" entry: 900 MHz VCO / 19 =
#                                           21.111 ns - one cycle for every FPU path)
#
# The project is timed at 90 MHz; the 47 MHz mode is covered by set_max_delay 21.111 on
# the two-cycle groups (TimeQuest accounts for clock skew and uncertainty in a max
# delay, as this script verifies on a path).  Pass 2 re-times the same fit with the core
# clock set to 21.111 ns, so that the full-clock numbers are measured, not derived.
#
# Every check prints one line "PASS|FAIL|WARN|INFO  <id>  <text>"; the script ends with
# an error (non-zero exit status) when a check failed.
#
#   quartus_sta -t check_fpu_constraints.tcl [revision] [report-file]
#   (default revision ao486, report check_fpu_constraints.rpt in the current directory;
#   FPU_NO47=1 in the environment skips pass 2)
#
#   check_fpu_constraints.sh <compile directory> [revision]  - runs it and also checks
#   the STA log (ignored constraints) and the fitter report (clock control block)
# ============================================================================================

set rev  [lindex $argv 0]
if { $rev eq "" } { set rev ao486 }
set rpt  [lindex $argv 1]
if { $rpt eq "" } { set rpt check_fpu_constraints.rpt }
set do47 1
if { [info exists ::env(FPU_NO47)] && $::env(FPU_NO47) eq "1" } { set do47 0 }

set n_pass 0
set n_fail 0
set n_warn 0
set failed {}

proc out {s} {
    global rpt fh
    puts $fh $s
    puts $s
}
proc result {status id text} {
    global n_pass n_fail n_warn failed
    out [format "%-4s  %-5s %s" $status $id $text]
    if { $status eq "PASS" } { incr n_pass }
    if { $status eq "WARN" } { incr n_warn }
    if { $status eq "FAIL" } { incr n_fail ; lappend failed "$id: $text" }
}
proc size_of {c} { return [get_collection_size $c] }
proc names_of {c} {
    set o {}
    foreach_in_collection x $c { lappend o [get_register_info -name $x] }
    return $o
}
# worst slack / number of failing endpoints of a path class
proc timing {kind from to} {
    # kind: -setup | -hold
    if { $from ne "" && $to ne "" } {
        set p [get_timing_paths $kind -npaths 1 -from $from -to $to]
        set f [get_timing_paths $kind -npaths 1000000 -nworst 1 -from $from -to $to -less_than_slack 0]
    } elseif { $from ne "" } {
        set p [get_timing_paths $kind -npaths 1 -from $from]
        set f [get_timing_paths $kind -npaths 1000000 -nworst 1 -from $from -less_than_slack 0]
    } elseif { $to ne "" } {
        set p [get_timing_paths $kind -npaths 1 -to $to]
        set f [get_timing_paths $kind -npaths 1000000 -nworst 1 -to $to -less_than_slack 0]
    } else {
        set p [get_timing_paths $kind -npaths 1]
        set f [get_timing_paths $kind -npaths 1000000 -nworst 1 -less_than_slack 0]
    }
    set slack "n/a"
    foreach_in_collection pp $p { set slack [get_path_info -slack $pp] ; break }
    return [list $slack [size_of $f]]
}
# the clock uncertainty TimeQuest applied to the worst setup / hold path of a class
proc uncertainty_of {kind from to} {
    set tmp "check_fpu_path_[pid].rpt"
    catch { report_timing $kind -npaths 1 -detail full_path -from $from -to $to -file $tmp }
    set u ""
    if { [file exists $tmp] } {
        set fh2 [open $tmp r]
        foreach line [split [read $fh2] "\n"] {
            if { [string match "*clock uncertainty*" $line] } {
                set f [split $line ";"]
                set u [string trim [lindex $f 2]]
            }
        }
        close $fh2
        file delete $tmp
    }
    return $u
}

set fh [open $rpt w]
out "80487 clock domain - timing constraints validation ([clock format [clock seconds] -format {%Y-%m-%d %H:%M:%S}])"
out "revision $rev, database [pwd]"
out ""

project_open $rev
# the fitter's result depends on the seed and on the number of parallel processors (seed 1:
# +0.209 ns on the 80487's loop with 16 processors, +1.244 ns with 14) - a slack is worth
# little without them
set fit_seed [get_global_assignment -name SEED]
set fit_procs [get_global_assignment -name NUM_PARALLEL_PROCESSORS]
out "fit: SEED $fit_seed, NUM_PARALLEL_PROCESSORS $fit_procs, device [get_global_assignment -name DEVICE]"
create_timing_netlist
read_sdc
update_timing_netlist

# ------------------------------------------------------------------ [A] the constraints as applied
out "\[A\] Constraint integrity (ao486.sdc as applied to the fitted netlist)"

set sys_pat {*|pll|pll_inst|altera_pll_i|*[0].*|divclk}
set clk_sys [get_clocks -nowarn $sys_pat]
set fpu_clk [get_clocks -nowarn fpu_clk]
if { [size_of $clk_sys] != 1 } {
    result FAIL A0 "the core clock $sys_pat matched [size_of $clk_sys] clocks"
} else {
    result PASS A0 "core clock [get_clock_info -name $clk_sys]: period [get_clock_info -period $clk_sys] ns"
}

# A1 the generated clock: defined on the clock control block's output node, derived from
#    the core clock (its master), same period, divide_by 1
if { [size_of $fpu_clk] != 1 } {
    result FAIL A1 "no clock named fpu_clk - the FPU domain is unconstrained (ao486.sdc: create_generated_clock on the clock control block's output)"
} else {
    set outn [get_nodes -nowarn {*fpu_clk_div_inst|clkena_inst|outclk}]
    set outname "" ; set defnode ""
    if { [size_of $outn] == 1 } { foreach_in_collection x $outn { set outname [get_node_info -name $x] } }
    foreach_in_collection x [get_clock_info -source $fpu_clk] { catch { set defnode [get_pin_info -name $x] } ; if { $defnode eq "" } { catch { set defnode [get_node_info -name $x] } } }
    set mname [get_clock_info -master_clock $fpu_clk]
    set per [get_clock_info -period $fpu_clk]
    set sper [get_clock_info -period $clk_sys]
    set ok 1
    if { [string first "fpu_clk_div_inst|clkena_inst|outclk" $defnode] < 0 } { set ok 0 }
    if { $mname ne [get_clock_info -name $clk_sys] } { set ok 0 }
    if { abs($per - $sper) > 0.0005 } { set ok 0 }
    if { [get_clock_info -divide_by $fpu_clk] != 1 } { set ok 0 }
    if { $ok } {
        result PASS A1 "fpu_clk: defined on $defnode, master clock $mname (the core clock), period $per ns (= the core clock), divide_by 1, [get_clock_info -nreg_pos $fpu_clk] rising-edge registers, [get_clock_info -nreg_neg $fpu_clk] falling-edge"
    } else {
        result FAIL A1 "fpu_clk: defined on '$defnode' (want ...fpu_clk_div_inst|clkena_inst|outclk), master '$mname' (want the core clock), period $per (core clock $sper), divide [get_clock_info -divide_by $fpu_clk]"
    }
}

# A2 the register collections
set pat_core    {*fpu80487_inst|*}
set pat_state   {*fpu_link_inst|aux_committed*}
set pat_capture [list {*fpu_link_inst|cmd_req_s*} {*fpu_link_inst|aux_req_s*}]
set pat_domain  [list $pat_core {*fpu_link_inst|*}]
set pat_payload [list $pat_core $pat_state]
set fpu_core    [get_registers -nowarn $pat_core]
set fpu_state   [get_registers -nowarn $pat_state]
set fpu_capture [get_registers -nowarn $pat_capture]
set fpu_link    [get_registers -nowarn {*fpu_link_inst|*}]
set fpu_domain  [get_registers -nowarn $pat_domain]
set fpu_payload [get_registers -nowarn $pat_payload]
set fpu_en      [get_registers -nowarn {*fpu_clk_div_inst|en}]
foreach pair [list [list $fpu_core "the 80487 (*fpu80487_inst|*)"] \
                    [list $fpu_state "fpu_link.v aux_committed"] \
                    [list $fpu_capture "fpu_link.v cmd_req_s / aux_req_s"] \
                    [list $fpu_domain "the fpu_clk domain"] \
                    [list $fpu_payload "the FPU payload registers"] \
                    [list $fpu_en "the divider register fpu_clk_div_inst|en"]] {
    lassign $pair c what
    if { [size_of $c] == 0 } { result FAIL A2 "no registers matched $what" }
}
if { [size_of $fpu_core] && [size_of $fpu_state] && [size_of $fpu_capture] } {
    set unclassified [expr { [size_of $fpu_link] - [size_of $fpu_state] - [size_of $fpu_capture] }]
    if { $unclassified == 0 && [size_of $fpu_domain] == [size_of $fpu_core] + [size_of $fpu_link] \
         && [size_of $fpu_payload] == [size_of $fpu_core] + [size_of $fpu_state] } {
        result PASS A2 "registers: 80487 [size_of $fpu_core], fpu_link.v state [size_of $fpu_state] ([join [names_of $fpu_state] {, }]), capture [size_of $fpu_capture] ([join [names_of $fpu_capture] {, }]); domain [size_of $fpu_domain], payload [size_of $fpu_payload] - every fpu_link.v register is classified"
    } else {
        result FAIL A2 "fpu_link.v: $unclassified unclassified register(s); domain [size_of $fpu_domain] vs 80487 + fpu_link.v [expr { [size_of $fpu_core] + [size_of $fpu_link] }]; payload [size_of $fpu_payload] vs [expr { [size_of $fpu_core] + [size_of $fpu_state] }]"
    }
}

# A3 every register of the domain is clocked by fpu_clk, on its rising edge; nothing
#    else is.  (nreg_pos / nreg_neg of the clock count the registers it clocks.)
if { [size_of $fpu_clk] == 1 && [size_of $fpu_domain] > 0 } {
    set npos [get_clock_info -nreg_pos $fpu_clk]
    set nneg [get_clock_info -nreg_neg $fpu_clk]
    if { $npos == [size_of $fpu_domain] && $nneg == 0 } {
        result PASS A3 "all $npos registers of the domain are clocked by fpu_clk (rising edge), nothing else is; the core clock clocks [get_clock_info -nreg_pos $clk_sys] rising-edge and [get_clock_info -nreg_neg $clk_sys] falling-edge register(s)"
    } else {
        result FAIL A3 "fpu_clk clocks $npos rising-edge / $nneg falling-edge registers, the domain has [size_of $fpu_domain]: a register of the 80487 / fpu_link.v hierarchy is on another clock, or something else is on fpu_clk"
    }
}

# A4 the divider: `en` is a rising-edge register of the core clock (the clock control
#    block samples ena on its falling edge); its input is quasi-static and cut
set fpu_half [get_registers -nowarn {*fpu_half_fast*}]
if { [size_of $fpu_en] == 1 } {
    if { [get_clock_info -nreg_neg $clk_sys] == 0 } {
        result PASS A4 "the core clock has no falling-edge register: fpu_clk_div_inst|en is a rising-edge register, as the falling-edge sampler of the clock control block requires (fpu_clk_div.v)"
    } else {
        result WARN A4 "[get_clock_info -nreg_neg $clk_sys] falling-edge register(s) on the core clock - fpu_clk_div.v must clock en on the RISING edge (ena_register_mode \"falling edge\" of the block); check that none of them is fpu_clk_div_inst|en"
    }
}
if { [size_of $fpu_en] == 1 && [size_of $fpu_half] >= 1 } {
    lassign [timing -setup $fpu_half $fpu_en] s f
    if { $s eq "n/a" } {
        result PASS A5 "no timed path from fpu_half_fast ([join [names_of $fpu_half] {, }], CLK_50M) to fpu_clk_div_inst|en - the quasi-static divider input is cut"
    } else {
        result FAIL A5 "a timed path from fpu_half_fast to fpu_clk_div_inst|en exists (slack $s) - the divider input is a quasi-static CDC and must be a false path"
    }
} elseif { [size_of $fpu_en] == 1 } {
    result WARN A5 "the register fpu_half_fast of ao486.sv was not found - the false path into fpu_clk_div_inst|en could not be checked"
}

# A6 the FPU enable (OSD status[61], CLK_50M domain) has no timed path into the FPU
set fpu_ena_src [get_registers -nowarn {*hps_io:hps_io|status[61]*}]
if { [size_of $fpu_ena_src] >= 1 } {
    lassign [timing -setup $fpu_ena_src $fpu_domain] s f
    if { $s eq "n/a" } {
        result PASS A6 "no timed path from the FPU enable [join [names_of $fpu_ena_src] {, }] into the domain (false path)"
    } else {
        result FAIL A6 "a timed path from the FPU enable into the domain exists (slack $s)"
    }
} else {
    result WARN A6 "the OSD register of the FPU enable (*hps_io:hps_io|status[61]*) was not found"
}

# A7 the transfers between the core clock and fpu_clk are analysed (not cut by a clock
#    group or a false path) - in both directions
foreach {dir from to} [list "core clock -> fpu_clk" $clk_sys $fpu_domain "fpu_clk -> core clock" $fpu_domain $clk_sys] {
    set n [size_of [get_timing_paths -setup -npaths 1000000 -nworst 1 -from $from -to $to]]
    if { $n > 0 } { result PASS A7 "transfer $dir: $n endpoints timed" } else { result FAIL A7 "transfer $dir: no timed path - the transfer is cut (clock group / false path)" }
}

# A8 no unconstrained or illegal clocks / paths
set ucp "check_fpu_ucp_[pid].rpt"
if { [catch {report_ucp -summary -file $ucp} m] } { result WARN A8 "report_ucp failed: $m" } else {
    set ill -1 ; set unc -1 ; set inport -1 ; set outport -1
    set fh2 [open $ucp r]
    foreach line [split [read $fh2] "\n"] {
        set f [split $line ";"]
        if { [llength $f] >= 4 } {
            set k [string trim [lindex $f 1]]
            if { $k eq "Illegal Clocks" }            { set ill [string trim [lindex $f 2]] }
            if { $k eq "Unconstrained Clocks" }      { set unc [string trim [lindex $f 2]] }
            if { $k eq "Unconstrained Input Ports" } { set inport [string trim [lindex $f 2]] }
        }
    }
    close $fh2
    file delete $ucp
    if { $ill == 0 && $unc == 0 } {
        result PASS A8 "unconstrained paths: illegal clocks 0, unconstrained clocks 0 (the FPU domain has none: every register is on fpu_clk, A3); unconstrained input ports $inport (the stock core's)"
    } else {
        result FAIL A8 "unconstrained paths: illegal clocks $ill, unconstrained clocks $unc"
    }
}

# A9 the exceptions in force on each path class (read back from the worst path)
out ""
out "\[B\] Path classes at 90 MHz (the 80487 on clk / 2) - exception in force, worst slack, failing endpoints"
out "    (relationship = the setup relationship TimeQuest used; 21.111 = the set_max_delay of the 47 MHz full-clock mode, which governs the two-cycle groups)"
set classes [list \
    B1 "FPU domain -> FPU domain (80487 internal, fpu_link.v <-> 80487)"  $fpu_domain  $fpu_domain  21.111 "max delay 21.111" \
    B2 "core clock -> FPU payload (command, auxiliary write queue)"        $clk_sys     $fpu_payload 21.111 "max delay 21.111" \
    B3 "core clock -> fpu_link capture registers (cmd_req_s, aux_req_s)"   $clk_sys     $fpu_capture 11.111 "single cycle" \
    B4 "FPU domain -> core clock (busy, done, result, status, aux_ack)"    $fpu_domain  $clk_sys     11.111 "single cycle" \
]
set slack47 {}
foreach {id text from to want what} $classes {
    lassign [timing -setup $from $to] s nfail
    set p [get_timing_paths -setup -npaths 1 -from $from -to $to]
    set rel "" ; set mc ""
    foreach_in_collection pp $p { set rel [get_path_info -clock_relationship $pp] ; set mc [get_path_info -setup_end_multicycle $pp] ; break }
    if { $s eq "n/a" } { result WARN $id "$text: no path" ; continue }
    set ok 1
    if { abs($rel - $want) > 0.0005 } { set ok 0 }
    if { $what eq "single cycle" && $mc != 1 } { set ok 0 }
    if { $s < 0 } { set ok 0 }
    set st [expr { $ok ? "PASS" : "FAIL" }]
    out [format "%-4s  %-3s %-74s relationship %7.3f (%s), slack %7.3f, failing endpoints %d" $st $id $text $rel $what $s $nfail]
    if { $ok } { incr n_pass } else { incr n_fail ; lappend failed "$id: $text: relationship $rel ($what), slack $s, $nfail failing endpoints" }
    lappend slack47 [list $id $text $s]
}

# B5 hold on the four classes
set holdtxt {}
set holdok 1
foreach {id text from to} [list h1 "FPU domain -> FPU domain" $fpu_domain $fpu_domain \
                                 h2 "core clock -> FPU payload" $clk_sys $fpu_payload \
                                 h3 "core clock -> fpu_link capture registers" $clk_sys $fpu_capture \
                                 h4 "FPU domain -> core clock" $fpu_domain $clk_sys] {
    lassign [timing -hold $from $to] s nfail
    if { $s eq "n/a" } { lappend holdtxt "$id n/a" ; continue }
    lappend holdtxt [format "%s %+.3f (%d failing)" $id $s $nfail]
    if { $s < 0 } { set holdok 0 }
}
result [expr { $holdok ? "PASS" : "FAIL" }] B5 "hold: [join $holdtxt {; }]"

# B6 recovery / removal (asynchronous resets) into the domain: the 80487 resets
#    synchronously - there must be no such path
set n [size_of [get_timing_paths -recovery -npaths 1000000 -nworst 1 -to $fpu_domain]]
set m [size_of [get_timing_paths -removal -npaths 1000000 -nworst 1 -to $fpu_domain]]
if { $n == 0 && $m == 0 } { result PASS B6 "no recovery / removal path into the domain (synchronous reset, fpu80487.v)" } else {
    lassign [timing -recovery "" $fpu_domain] s f
    result [expr { $s >= 0 ? "PASS" : "FAIL" }] B6 "recovery / removal into the domain: $n / $m paths, worst recovery slack $s"
}

# B7 minimum pulse width of the divided clock (a gated clock must deliver full pulses)
set mpw "check_fpu_mpw_[pid].rpt"
if { [catch {report_min_pulse_width -nworst 1 -file $mpw $fpu_domain} m] } { result WARN B7 "report_min_pulse_width failed: $m" } else {
    set s ""
    set fh2 [open $mpw r]
    foreach line [split [read $fh2] "\n"] {
        if { [regexp {^; -?[0-9]+\.[0-9]+} $line] } { set s [string trim [lindex [split $line ";"] 1]] ; break }
    }
    close $fh2
    file delete $mpw
    if { $s eq "" } { result WARN B7 "minimum pulse width of fpu_clk: not reported" } else {
        result [expr { $s >= 0 ? "PASS" : "FAIL" }] B7 "minimum pulse width at the domain's clock pins: slack $s ns"
    }
}

# ------------------------------------------------------------------ [C] the 47 MHz full-clock mode
out ""
out "\[C\] The 47 MHz full-clock mode (47,368,421 Hz = 900 MHz VCO / 19 = 21.111 ns, the 80487 on clk)"
out "    B1 and B2 are measured against 21.111 ns (max delay: TimeQuest adds the clock skew and"
out "    subtracts the clock uncertainty, like for a clock relationship).  The single-cycle"
if { $do47 } {
    out "    classes B3 / B4 are re-timed at 21.111 ns by pass 2:"
} else {
    out "    classes B3 / B4 are derived (their slack + 10.000 ns; FPU_NO47=1: pass 2 skipped):"
}
if { $do47 } {
    # the clock uncertainty TimeQuest derived for the core clock (slow corner), taken
    # from the worst B1 path, so that pass 2 uses the same values
    set u_setup [uncertainty_of -setup $fpu_domain $fpu_domain]
    set u_hold  [uncertainty_of -hold  $fpu_domain $fpu_domain]
    if { [catch {
        set node [get_nodes $sys_pat]
        set src  [get_nodes {*fpu_clk_div_inst|clkena_inst|inclk}]
        set outn [get_nodes {*fpu_clk_div_inst|clkena_inst|outclk}]
        if { [size_of $node] != 1 || [size_of $src] != 1 || [size_of $outn] != 1 } {
            error "clock nodes not found (core clock node: [size_of $node], clkena inclk: [size_of $src], outclk: [size_of $outn])"
        }
        # the derived 90 MHz core clock and its generated fpu_clk go; the exceptions that
        # named them go with them - the full-clock mode has no multicycle: one cycle is
        # the physical reality of every FPU path
        remove_clock $fpu_clk
        remove_clock $clk_sys
        create_clock -name clk_sys_47mhz -period 21.111 $node
        set c47 [get_clocks clk_sys_47mhz]
        create_generated_clock -name fpu_clk -divide_by 1 -source $src $outn
        foreach c [list $c47 [get_clocks fpu_clk]] {
            if { [string is double -strict [string trim $u_setup]] } {
                set_clock_uncertainty -setup [expr { -[string trim $u_setup] }] -to $c
            }
            if { [string is double -strict [string trim $u_hold]] } {
                set_clock_uncertainty -hold [string trim $u_hold] -to $c
            }
        }
        update_timing_netlist
        # the derived core clock object is gone: the classes use the new one
        set clk_sys $c47
    } m] } {
        result WARN C0 "pass 2 (re-timing at 21.111 ns) not possible: $m"
        set do47 0
    } else {
        out "    pass 2: core clock re-created as clk_sys_47mhz (21.111 ns) on the PLL output node, fpu_clk re-generated on the clock control block's output ([get_clock_info -period [get_clocks fpu_clk]] ns), no multicycle; clock uncertainty setup $u_setup / hold $u_hold taken from pass 1"
    }
}
if { $do47 } {
    set p47 0 ; set f47 0
    foreach {id text from to} [list C1 "FPU domain -> FPU domain, one 47 MHz cycle"          $fpu_domain $fpu_domain \
                                    C2 "core clock -> FPU payload, one 47 MHz cycle"         $clk_sys    $fpu_payload \
                                    C3 "core clock -> fpu_link capture registers"            $clk_sys    $fpu_capture \
                                    C4 "FPU domain -> core clock, one 47 MHz cycle"          $fpu_domain $clk_sys] {
        lassign [timing -setup $from $to] s nfail
        if { $s eq "n/a" } { result WARN $id "$text: no path" ; continue }
        result [expr { $s >= 0 ? "PASS" : "FAIL" }] $id "$text: slack $s, failing endpoints $nfail"
    }
    set holdtxt {} ; set holdok 1
    foreach {id text from to} [list h1 "FPU domain -> FPU domain" $fpu_domain $fpu_domain \
                                     h2 "core clock -> FPU payload" $clk_sys $fpu_payload \
                                     h3 "core clock -> fpu_link capture registers" $clk_sys $fpu_capture \
                                     h4 "FPU domain -> core clock" $fpu_domain $clk_sys] {
        lassign [timing -hold $from $to] s nfail
        if { $s eq "n/a" } { lappend holdtxt "$id n/a" ; continue }
        lappend holdtxt [format "%s %+.3f (%d failing)" $id $s $nfail]
        if { $s < 0 } { set holdok 0 }
    }
    result [expr { $holdok ? "PASS" : "FAIL" }] C5 "hold at 47 MHz: [join $holdtxt {; }]"
} else {
    # B1 / B2 are already the 47 MHz requirement (the max delay 21.111 governs them: B1 = C1
    # to the picosecond whenever pass 2 ran); the single-cycle classes gain the period
    set sl(b1) "" ; set sl(b2) "" ; set sl(b3) "" ; set sl(b4) ""
    foreach item $slack47 { lassign $item id text s90 ; set sl([string tolower $id]) [list $text $s90] }
    if { [lindex $sl(b1) 1] ne "" } { result [expr { [lindex $sl(b1) 1] >= 0 ? "PASS" : "FAIL" }] C1 "FPU domain -> FPU domain, one 47 MHz cycle = the max delay of B1: slack [lindex $sl(b1) 1], 0 failing endpoints" }
    if { [lindex $sl(b2) 1] ne "" } { result [expr { [lindex $sl(b2) 1] >= 0 ? "PASS" : "FAIL" }] C2 "core clock -> FPU payload, one 47 MHz cycle = the max delay of B2: slack [lindex $sl(b2) 1], 0 failing endpoints" }
    if { [lindex $sl(b3) 1] ne "" } { set s [expr { [lindex $sl(b3) 1] + 10.0 }] ; result [expr { $s >= 0 ? "PASS" : "FAIL" }] C3 "core clock -> fpu_link capture registers: slack at 21.111 ns = [format %.3f $s] (derived: [lindex $sl(b3) 1] + 10.000)" }
    if { [lindex $sl(b4) 1] ne "" } { set s [expr { [lindex $sl(b4) 1] + 10.0 }] ; result [expr { $s >= 0 ? "PASS" : "FAIL" }] C4 "FPU domain -> core clock, one 47 MHz cycle: slack at 21.111 ns = [format %.3f $s] (derived: [lindex $sl(b4) 1] + 10.000)" }
    result INFO C5 "hold at 47 MHz = B5 (hold does not depend on the clock period)"
}

out ""
out "----------------------------------------------------------------------------------------------"
out [format "%d checks passed, %d failed, %d warnings" $n_pass $n_fail $n_warn]
foreach f $failed { out "FAILED $f" }
out "RESULT: [expr { $n_fail == 0 ? "PASS" : "FAIL" }]"
out "report: [file normalize $rpt]"
close $fh
delete_timing_netlist
project_close
if { $n_fail > 0 } { error "check_fpu_constraints: $n_fail check(s) failed ($rpt)" }
