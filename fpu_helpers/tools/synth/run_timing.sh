#!/bin/bash
# tools/synth/run_timing.sh <tag> <period_ns> [synth_directive] [jobs] [impl_directive]
# Timing estimate of the standalone FPU: timing-driven synthesis
# (synth_fpu_timed.tcl -> /work/fpuwork/synth/<tag>/synth.dcp), then place and
# route from that checkpoint (timing_fpu.tcl); writes timing_*.rpt and prints
# WNS / WHS.  synth_directive is the synth_design directive (Default = the
# "Vivado Synthesis Defaults" strategy of the CoreTCL project); impl_directive
# is the place_design / phys_opt_design directive (default: the same, i.e.
# "Default" = the "Vivado Implementation Defaults" strategy; "Explore" for the
# effort of an implementation strategy with physical optimisation).
source /opt/Xilinx/Vivado/2020.1/settings64.sh >/dev/null 2>&1
# Vivado 2020.1 segfaults after route_design / launch_runs in its WebTalk host scan
# (libudev).  fakeudev/libudev.so.1 next to this script (built from fake_udev.c with
# the system gcc; a copy under /work/fpuwork/tools/fakeudev is used if the directory
# does not exist) answers the scan with an empty device list; design results are not
# affected (FPU_LUT_reduction.md 47.10)
fakeudev="$(cd "$(dirname "$0")" && pwd)/fakeudev"
if [ -f "$fakeudev/fake_udev.c" ] && [ ! -f "$fakeudev/libudev.so.1" ]; then
    gcc -shared -fPIC -O2 -Wl,-soname,libudev.so.1 -o "$fakeudev/libudev.so.1" "$fakeudev/fake_udev.c"
fi
[ -d "$fakeudev" ] || fakeudev=/work/fpuwork/tools/fakeudev
[ -d "$fakeudev" ] && export LD_LIBRARY_PATH=$fakeudev${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
tag=$1; p=${2:-7.5}; d=${3:-Default}; j=${4:-8}; di=${5:-$d}
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../../../.." && pwd)"
[ -f "$repo/rtl/ao486/fpu/fpu_ucode.hex" ] && [ -f "$repo/rtl/ao486/fpu/fpu_entry.v" ] || python3 "$here/../fpu_ucode.py" "/work/fpuwork/v2/fpu_ucode.lst"
out=/work/fpuwork/synth/$tag
mkdir -p "$out"
cd "$here"
if [ "${SKIP_SYNTH:-0}" != "1" ] || [ ! -f "$out/synth.dcp" ]; then
    vivado -mode batch -nojournal -log "$out/vivado_synth.log" -source synth_fpu_timed.tcl -tclargs "$out" "$p" "$d" "$j" > "$out/vivado_synth.out" 2>&1
    if ! grep -q "SYNTH_DONE" "$out/vivado_synth.out"; then
        echo "SYNTH FAILED (see $out/vivado_synth.out)"; grep "^ERROR\|CRITICAL WARNING" "$out/vivado_synth.out" | head -10; exit 1
    fi
fi
# place and route from the checkpoint; Vivado 2020.1 segfaults occasionally at
# the end of route_design on this design, so the step is retried
for attempt in 1 2 3; do
    vivado -mode batch -nojournal -log "$out/vivado_timing.log" -source timing_fpu.tcl -tclargs "$out" "$p" "$di" "$j" > "$out/vivado_timing.out" 2>&1
    rc=$?
    grep -q "TIMING_DONE" "$out/vivado_timing.out" && break
    echo "place and route attempt $attempt failed (rc=$rc), retrying"
done
if grep -q "TIMING_DONE" "$out/vivado_timing.out"; then
    grep "TIMING_DONE" "$out/vivado_timing.out" | tail -1
    grep -A 12 "Design Timing Summary" "$out/timing_summary.rpt" | grep -E "WNS|TNS|WHS|Timing constraints" | head -8
    awk '/^\| CLB LUTs/ && !/\*/ && !/Logic/ && !/Memory/ {luts=$5} /^\| CLB Registers / {ffs=$5} END {printf "%-24s routed LUTs=%s FFs=%s\n", "'"${tag}"'", luts, ffs}' "$out/util_routed.rpt"
    echo "warnings: $(cat "$out"/vivado_synth.log "$out"/vivado_timing.log 2>/dev/null | grep -c '^WARNING')  critical warnings: $(cat "$out"/vivado_synth.log "$out"/vivado_timing.log 2>/dev/null | grep -c 'CRITICAL WARNING')  errors: $(cat "$out"/vivado_synth.log "$out"/vivado_timing.log 2>/dev/null | grep -c '^ERROR')"
else
    echo "TIMING RUN FAILED rc=$rc (see $out/vivado_timing.out)"; grep "^ERROR\|CRITICAL WARNING" "$out/vivado_timing.out" | head -10; exit 1
fi
