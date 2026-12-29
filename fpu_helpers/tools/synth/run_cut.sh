#!/bin/bash
# tools/synth/run_cut.sh <tag> <top> <period_ns> <src.v> [more sources ...]
# Synthesises a cut-out stand-alone (cut_synth.tcl, timing-driven) and places
# and routes it at the period (timing_fpu.tcl, same constraints as the FPU
# flow).  Results in /work/fpuwork/synth/<tag>; prints LUTs / FFs / DSP of the
# synthesis and WNS / WHS / routed LUTs.
source /opt/Xilinx/Vivado/2020.1/settings64.sh >/dev/null 2>&1
fakeudev="$(cd "$(dirname "$0")" && pwd)/fakeudev"
if [ -f "$fakeudev/fake_udev.c" ] && [ ! -f "$fakeudev/libudev.so.1" ]; then
    gcc -shared -fPIC -O2 -Wl,-soname,libudev.so.1 -o "$fakeudev/libudev.so.1" "$fakeudev/fake_udev.c"
fi
[ -d "$fakeudev" ] || fakeudev=/work/fpuwork/tools/fakeudev
[ -d "$fakeudev" ] && export LD_LIBRARY_PATH=$fakeudev${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
tag=$1; top=$2; p=${3:-7.5}; shift 3
here="$(cd "$(dirname "$0")" && pwd)"
out=/work/fpuwork/synth/$tag
rm -rf "$out"; mkdir -p "$out"
srcs=""
for s in "$@"; do srcs="$srcs $(cd "$(dirname "$s")" && pwd)/$(basename "$s")"; done
cd "$here"
vivado -mode batch -nojournal -log "$out/vivado_synth.log" -source cut_synth.tcl -tclargs "$out" "$p" "$top" $srcs > "$out/vivado_synth.out" 2>&1
if ! grep -q "SYNTH_DONE" "$out/vivado_synth.out"; then
    echo "SYNTH FAILED (see $out/vivado_synth.out)"; grep "^ERROR\|CRITICAL WARNING" "$out/vivado_synth.out" | head -10; exit 1
fi
for attempt in 1 2 3; do
    vivado -mode batch -nojournal -log "$out/vivado_timing.log" -source timing_fpu.tcl -tclargs "$out" "$p" Default 8 > "$out/vivado_timing.out" 2>&1
    rc=$?
    grep -q "TIMING_DONE" "$out/vivado_timing.out" && break
    echo "place and route attempt $attempt failed (rc=$rc), retrying"
done
if grep -q "TIMING_DONE" "$out/vivado_timing.out"; then
    grep "TIMING_DONE" "$out/vivado_timing.out" | tail -1
    grep -A 12 "Design Timing Summary" "$out/timing_summary.rpt" | grep -E "WNS|TNS|WHS" | head -3 | tr '\n' ' '; echo
    awk -v t="$tag" '/^\| CLB LUTs\*/ {luts=$5} /^\| CLB Registers / {ffs=$5} /^\| CARRY8 / {c=$4} /^\| DSPs / {dsp=$4} END {printf "%-24s synth: LUTs=%s FFs=%s CARRY8=%s DSP=%s\n", t, luts, ffs, c, dsp}' "$out/util_synth.rpt"
    awk '/^\| CLB LUTs/ && !/\*/ && !/Logic/ && !/Memory/ {luts=$5} /^\| CLB Registers / {ffs=$5} END {printf "%-24s routed: LUTs=%s FFs=%s\n", "'"${tag}"'", luts, ffs}' "$out/util_routed.rpt"
    echo "warnings: $(cat "$out"/vivado_synth.log "$out"/vivado_timing.log 2>/dev/null | grep -c '^WARNING')  critical: $(cat "$out"/vivado_synth.log "$out"/vivado_timing.log 2>/dev/null | grep -c 'CRITICAL WARNING')  errors: $(cat "$out"/vivado_synth.log "$out"/vivado_timing.log 2>/dev/null | grep -c '^ERROR')"
else
    echo "TIMING RUN FAILED rc=$rc (see $out/vivado_timing.out)"; grep "^ERROR\|CRITICAL WARNING" "$out/vivado_timing.out" | head -10; exit 1
fi
