#!/bin/bash
# tools/synth/run.sh <tag> [directive] [flatten] [jobs]
#   directive: Default | AreaOptimized_high | ...   flatten: none | full | rebuilt
# Writes /work/fpuwork/synth/<tag>/{util,hier}.rpt, cells.txt, summary.txt and
# prints the headline numbers.  FPU_FILES=<list>.tcl in the environment selects
# the source list (default fpu_files.tcl; fpu_files_v2.tcl = microcoded core).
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
tag=$1; d=${2:-Default}; f=${3:-none}; j=${4:-8}
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../../../.." && pwd)"
[ -f "$repo/rtl/ao486/fpu/fpu_ucode.hex" ] && [ -f "$repo/rtl/ao486/fpu/fpu_entry.v" ] || python3 "$here/../fpu_ucode.py" "/work/fpuwork/v2/fpu_ucode.lst"
out=/work/fpuwork/synth/$tag
mkdir -p "$out"
cd "$here"
vivado -mode batch -nojournal -log "$out/vivado.log" -source synth_fpu.tcl -tclargs "$out" "$d" "$f" "$j" > "$out/vivado.out" 2>&1
rc=$?
if grep -q "SYNTH_DONE" "$out/vivado.out"; then
  awk -v t="$tag" '/^\| CLB LUTs\*/ {luts=$5} /^\| CLB Registers / {ffs=$5} /^\| CARRY8 / {c=$4} /^\| DSPs / {dsp=$4} /^\| Block RAM Tile / {b=$6} END {printf "%-24s LUTs=%s FFs=%s CARRY8=%s DSP=%s BRAM=%s\n", t, luts, ffs, c, dsp, b}' "$out/util.rpt"
  echo "warnings: $(grep -c '^WARNING' "$out/vivado.log")  critical warnings: $(grep -c 'CRITICAL WARNING' "$out/vivado.log")  errors: $(grep -c '^ERROR' "$out/vivado.log")"
else
  echo "SYNTH FAILED rc=$rc (see $out/vivado.out)"; grep "^ERROR\|CRITICAL WARNING" "$out/vivado.out" | head -10; exit 1
fi
