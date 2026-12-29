#!/bin/bash
# ---------------------------------------------------------------------------------------------
# run_quartus.sh - synthesize, fit and time the standalone 80487 FPU with Quartus Prime
# (Cyclone V, 5CSEBA6U23I7) and print the ALM / memory / DSP / Fmax summary.
#
#   tools/synth/quartus/run_quartus.sh [variant] [seed] [io_delay_ns]
#
#   variant    name of the run; with settings/<variant>.qsf the directives of that file
#              are appended to fpu.qsf (default: none -> the settings of the core project)
#   seed       fitter seed (default 2, the seed of ao486.qsf)
#   io_delay_ns port budget of fpu.sdc (default 0.0; try 2.0 for the in-core situation)
#
# The project is rendered into ${FPU_QUARTUS_WORK:-/tmp/opencode/qfpu}/<variant>-s<seed>/
# (the repository keeps no Quartus database), the RTL is referenced in place, so there is
# a single source of truth.  Quartus is taken from $QUARTUS_BIN (default: quartus_* on
# PATH).  summarize.py parses the three reports.
# ---------------------------------------------------------------------------------------------
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
VAL_ROOT="$(cd "$HERE/../../.." && pwd)"
ROOT="$(cd "$VAL_ROOT/../.." && pwd)"
RTL="${FPU_RTL_DIR:-$ROOT/rtl/ao486/fpu}"     # FPU_RTL_DIR: a scratch copy of the FPU for experiments
VARIANT=${1:-base}
SEED=${2:-2}
IO_DELAY=${3:-0.0}
# a scratch copy of the RTL gets its own directory: <variant>@<scratch name>-s<seed>-io<delay>
SCRATCH=""; if [ -n "${FPU_RTL_DIR:-}" ] && [ "$(cd "$FPU_RTL_DIR" && pwd)" != "$(cd "$ROOT/rtl/ao486/fpu" && pwd)" ]; then
    SCRATCH="@$(basename "$FPU_RTL_DIR")"; RTL="$FPU_RTL_DIR"
fi
WORK="${FPU_QUARTUS_WORK:-/tmp/opencode/qfpu}/${VARIANT}${SCRATCH}-s${SEED}-io${IO_DELAY}"
Q="${QUARTUS_BIN:-}"
NPROC="${FPU_QUARTUS_NPROC:-8}"
mkdir -p "$WORK" || exit 1
rm -f "$WORK"/output_files/fpu.fit.rpt "$WORK"/output_files/fpu.fit.summary "$WORK"/output_files/fpu.sta.rpt "$WORK"/output_files/fpu.sta.summary

sed -e "s#@RTL@#$RTL#g" -e "s#@SEED@#$SEED#g" -e "s#@NPROC@#$NPROC#g" \
    -e "s#@IO_DELAY@#unused#g" "$HERE/fpu.qsf.in" > "$WORK/fpu.qsf"
PERIOD=11.111; PLLDERIVE=""
if [[ "$VARIANT" == *pll* ]]; then
    # the PLL top: the pin carries the 50 MHz reference (20 ns), the FPU clock is derived (x9/5)
    PERIOD=20.000; PLLDERIVE="derive_pll_clocks\\n"
fi
sed -e "s#@IO_DELAY@#$IO_DELAY#g" -e "s#@PERIOD@#$PERIOD#g" -e "s#@PLL@#$PLLDERIVE#g" "$HERE/fpu.sdc.in" > "$WORK/fpu.sdc"
if [ -f "$HERE/settings/$VARIANT.qsf" ]; then
    { echo; echo "# ---- variant $VARIANT"; sed -e "s#@RTL@#$RTL#g" -e "s#@TOP@#$HERE#g" "$HERE/settings/$VARIANT.qsf"; } >> "$WORK/fpu.qsf"
fi
if [[ "$VARIANT" == *half* ]]; then
    # the FPU on clk / 2: its internal paths have two core cycles
    python3 - "$WORK/fpu.sdc" "$ROOT/ao486.sdc" << 'PY'
import sys
sdc = open(sys.argv[1]).read()
core = open(sys.argv[2]).read()
i = core.index('set fpu_clk_pin [get_pins')
block = core[i:]
# the CPU-side launch request is the register cmd_req in ao486 (two core cycles
# before the FPU takes it); the measurement top has it as a port
block += '''
set_multicycle_path -setup 2 -from [get_ports cmd_start] -to $fpu_registers
set_multicycle_path -hold  1 -from [get_ports cmd_start] -to $fpu_registers
'''
open(sys.argv[1], 'w').write(sdc.replace('@HALF@', block))
PY
else
    sed -i 's/@HALF@//; /80487 half clock (only with the/d' "$WORK/fpu.sdc"
fi
cp "$HERE/fpu.qpf" "$WORK/"

cd "$WORK" || exit 1
echo "work dir: $WORK  (rtl: $RTL)"
START=$(date +%s)
for step in ${FPU_QUARTUS_STEPS:-map fit sta}; do   # FPU_QUARTUS_STEPS=map: inference check only
    ${Q}${step/#/quartus_} fpu > "$step.log" 2>&1
    rc=$?
    if [ $rc -ne 0 ] || grep -q "^Error" "$step.log"; then
        echo "QUARTUS $step FAILED (rc=$rc):"
        grep -A3 "^Error" "$step.log" | head -30
        exit 1
    fi
done
if [[ " ${FPU_QUARTUS_STEPS:-map fit sta} " == *" sta "* ]]; then
    # worst paths with full detail (start / end / levels / slack) for path_classes.py
    cp "$HERE/report_paths.tcl" "$WORK/" && ${Q}quartus_sta -t report_paths.tcl fpu > sta_paths.log 2>&1
fi
echo "quartus map+fit+sta: $(( $(date +%s) - START )) s"
python3 "$HERE/summarize.py" "$WORK" "$VARIANT" "$SEED" "$IO_DELAY"
