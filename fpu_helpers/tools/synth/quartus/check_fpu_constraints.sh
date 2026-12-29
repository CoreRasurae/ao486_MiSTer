#!/bin/bash
# check_fpu_constraints.sh [compile directory] [revision]
# Timing constraints validation of the 80487 clock domain on a fitted Quartus database:
# runs check_fpu_constraints.tcl (quartus_sta) and adds what the Tcl script cannot see:
#  * the STA log - a constraint of ao486.sdc that TimeQuest ignored ("Ignored ...") is
#    a failure: that is how the FPU domain was unconstrained in the 2026-12-28 build
#  * the fitter report - the clock control block of fpu_clk_div.v on a global clock spine
#  * with FPU_EDA=1: the atom of the clock control block in the fitted netlist (quartus_eda
#    writes the post-fit Verilog netlist, ~2 min): ena_register_mode must be "falling edge"
#    (fpu_clk_div.v: the block registers the enable on the falling edge of inclk) and the
#    divider register en must be a rising-edge register
# Exit status 0 when everything passed.  The report is <compile directory>/check_fpu_constraints.rpt.
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
D="${1:-.}"; REV="${2:-ao486}"
[ -d /tmp/opencode/qbin ] && export PATH=/tmp/opencode/qbin:$PATH   # this sandbox runs Quartus through a loader wrapper
cd "$D" || exit 2
LOG=check_fpu_constraints.log; RPT=check_fpu_constraints.rpt
quartus_sta -t "$HERE/check_fpu_constraints.tcl" "$REV" "$RPT" > "$LOG" 2>&1
rc=$?
echo "=================== $RPT ==================="
grep -E "^(PASS|FAIL|WARN|INFO) " "$RPT" 2>/dev/null
grep -E "^RESULT" "$RPT" 2>/dev/null
echo "=================== STA log / fitter report ==================="
status=0
# constraints of ao486.sdc that TimeQuest ignored
n=$(grep -c "Ignored .*ao486.sdc" "$LOG")
if [ "$n" != "0" ]; then
    echo "FAIL  L1    $n constraint(s) of ao486.sdc ignored by TimeQuest:"; grep "Ignored .*ao486.sdc" "$LOG" | sed 's/^/          /'; status=1
else
    echo "PASS  L1    no constraint of ao486.sdc ignored by TimeQuest"
fi
# the messages of ao486.sdc itself (post_message -type error / warning)
if grep -q "^Error: ao486.sdc" "$LOG"; then
    echo "FAIL  L2    ao486.sdc reported:"; grep "^Error: ao486.sdc" "$LOG" | sed 's/^/          /'; status=1
else
    echo "PASS  L2    ao486.sdc reported no error"
fi
grep "^Warning: ao486.sdc" "$LOG" | sed 's/^/WARN  L3    /'
# the clock control block
line=$(grep -h "fpu_clk_div_inst|clkena_inst with .* fanout uses" "output_files/$REV.fit.rpt" 2>/dev/null | head -1 | sed -E 's/.*clkena_inst with ([0-9]+) fanout uses (.*CLKCTRL_[A-Z0-9]+).*/\1 loads on \2/')
if [ -n "$line" ]; then
    echo "PASS  L4    fitter: the FPU clock control block drives a clock network: $line"
else
    echo "WARN  L5    fitter report: no clock control block fpu_clk_div_inst|clkena_inst found in output_files/$REV.fit.rpt"
fi
if [ "${FPU_EDA:-0}" = "1" ]; then
    rm -rf sim_fpu_check
    if quartus_eda --simulation --tool=modelsim --format=verilog --write_settings_files=off --output_directory=sim_fpu_check "$REV" > eda_fpu_check.log 2>&1; then
        vo=$(grep -l "clkena_inst" sim_fpu_check/*.vo 2>/dev/null | head -1)
        mode=$(grep -h "clkena_inst \.ena_register_mode" "$vo" 2>/dev/null | sed -E 's/.*= "(.*)";/\1/')
        if [ "$mode" = "falling edge" ]; then
            echo "PASS  L6    fitted netlist: clock control block ena_register_mode = \"$mode\" (the block registers the enable on the falling edge)"
        else
            echo "FAIL  L6    fitted netlist: clock control block ena_register_mode = \"$mode\" (want \"falling edge\", fpu_clk_div.v)"; status=1
        fi
        # the divider register: a falling-edge register appears as .clk(!...) in the post-fit netlist
        en=$(awk '/^(dffeas|arriav_ff|cyclonev_ff|cyclonev_dffeas) .*fpu_clk_div_inst\|en *\($/,/\);$/' "$vo" 2>/dev/null | grep -E "^\s*\.clk\(" | head -1 | tr -d ' \t')
        case "$en" in
            "")
                echo "WARN  L7    fitted netlist: the register fpu_clk_div_inst|en was not found" ;;
            .clk\(!*)
                echo "FAIL  L7    fitted netlist: fpu_clk_div_inst|en is a FALLING-edge register ($en) - fpu_clk_div.v must clock it on the rising edge (the block samples ena on the falling edge)"; status=1 ;;
            *)
                echo "PASS  L7    fitted netlist: fpu_clk_div_inst|en is a rising-edge register ($en)" ;;
        esac
    else
        echo "WARN  L6    quartus_eda failed - the atom parameters of the clock control block were not read (eda_fpu_check.log)"
    fi
fi
if [ "$rc" != "0" ]; then echo "FAIL  L8    check_fpu_constraints.tcl reported a failure (see $RPT)"; fi
[ "$rc" = "0" ] && [ "$status" = "0" ] && echo "check_fpu_constraints: PASS" || { echo "check_fpu_constraints: FAIL"; exit 1; }
