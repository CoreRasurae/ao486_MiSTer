#!/bin/bash
# core_fit.sh <fpu rtl dir> <tag> [seed] [jobs]
# (the fitter's result depends on the number of parallel processors as well as on the seed:
# seed 1 gave +0.209 ns on the 80487's loop with 16 processors and +1.244 ns with 14 - quote
# both with a number)
# Whole-core Quartus compile (ao486 + 80487 = sys_top) from a copy of the project in
# /tmp/opencode/core_<tag>, with the five FPU files of <fpu rtl dir> in place (or the
# repository's own: core_fit.sh ../../../../../rtl/ao486/fpu <tag>).  The copy carries the
# repository's ao486.sdc - the half-clock exceptions and the 47.4 MHz full-clock requirement
# of the 80487 - and ao486.qsf with the seed given (default 1 = the project's).
# Reports: ALMs of the core, the FPU path classes (fpu_paths.tcl), the whole-core slacks,
# and the timing constraints validation of the 80487 clock domain at 90 MHz (clk / 2) and
# at 47.4 MHz (full clock): check_fpu_constraints.rpt (check_fpu_constraints.sh - one
# PASS / FAIL / WARN line per constraint and path class; its RESULT line is the verdict).
#   HEADDIR=1   the directive set of git HEAD (speed build) if the project's ao486.qsf
#               carries another one
#   NOLCELL=1   AUTO_LCELL_INSERTION OFF (a no-op on the whole core, measured; kept for the
#               standalone comparison, run_quartus.sh nolcell)
set -e
SRC="$1"; TAG="$2"; SEED="${3:-1}"; JOBS="${4:-12}"
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
ROOT="$(cd "$HERE/../../../../.." && pwd)"    # validation/fpu/tools/synth/quartus -> the repository root
W=/tmp/opencode/core_$TAG
[ -d /tmp/opencode/qbin ] && export PATH=/tmp/opencode/qbin:$PATH   # this sandbox runs Quartus through a loader wrapper
for f in rtl/ao486/ao486.v rtl/ao486/fpu/fpu80487.v ao486.sdc ao486.sv; do
    [ -f "$ROOT/$f" ] || { echo "core_fit.sh: $ROOT/$f not found - the repository root was not resolved" >&2; exit 1; }
done
rm -rf "$W"; mkdir -p "$W"
cp -r $ROOT/rtl $ROOT/sys "$W/"
cp $ROOT/build_id.v $ROOT/ao486.sv $ROOT/ao486.sdc $ROOT/ao486.qsf $ROOT/ao486.qpf $ROOT/files.qip "$W/"
for f in fpu_def.v fpu_seq.v fpu_core.v fpu_opfile.v fpu80487.v; do cp "$SRC/$f" "$W/rtl/ao486/fpu/"; done
[ -f "$SRC/fpu_ucode.hex" ] && cp "$SRC/fpu_ucode.hex" "$SRC/fpu_opfile.hex" "$W/rtl/ao486/fpu/"
sed -i "s/^set_global_assignment -name SEED .*/set_global_assignment -name SEED $SEED/" "$W/ao486.qsf"
if grep -q "NUM_PARALLEL_PROCESSORS" "$W/ao486.qsf"; then
    sed -i "s/^set_global_assignment -name NUM_PARALLEL_PROCESSORS .*/set_global_assignment -name NUM_PARALLEL_PROCESSORS $JOBS/" "$W/ao486.qsf"
else
    printf '\nset_global_assignment -name NUM_PARALLEL_PROCESSORS %s\n' "$JOBS" >> "$W/ao486.qsf"
fi
grep -q "PARALLEL_SYNTHESIS" "$W/ao486.qsf" || printf '\nset_global_assignment -name PARALLEL_SYNTHESIS OFF\n' >> "$W/ao486.qsf"
if [ "${HEADDIR:-0}" = "1" ]; then
    sed -i 's/^set_global_assignment -name ROUTER_LCELL_INSERTION_AND_LOGIC_DUPLICATION OFF/set_global_assignment -name ROUTER_LCELL_INSERTION_AND_LOGIC_DUPLICATION ON/; s/^set_global_assignment -name PHYSICAL_SYNTHESIS_REGISTER_DUPLICATION OFF/set_global_assignment -name PHYSICAL_SYNTHESIS_REGISTER_DUPLICATION ON/; s/^set_global_assignment -name PHYSICAL_SYNTHESIS_REGISTER_RETIMING OFF/set_global_assignment -name PHYSICAL_SYNTHESIS_REGISTER_RETIMING ON/; s/^set_global_assignment -name OPTIMIZATION_TECHNIQUE AREA/set_global_assignment -name OPTIMIZATION_TECHNIQUE SPEED/; s/^set_global_assignment -name ROUTER_REGISTER_DUPLICATION OFF/set_global_assignment -name ROUTER_REGISTER_DUPLICATION ON/' "$W/ao486.qsf"
fi
# (measured 2026-12-28: AUTO_LCELL_INSERTION OFF is a no-op on the whole core - the
# post-synthesis netlist is identical with and without it; the +0.3 .. 0.9 ns it bought the
# standalone 80487 come from route-through cells the core's netlist does not have)
if [ "${NOLCELL:-0}" = "1" ] && ! grep -q "AUTO_LCELL_INSERTION" "$W/ao486.qsf"; then
    printf '\nset_global_assignment -name AUTO_LCELL_INSERTION OFF\n' >> "$W/ao486.qsf"
fi
cd "$W"
START=$(date +%s)
quartus_sh --flow compile ao486 > compile.log 2>&1 || { grep -A3 "^Error" compile.log | head -20; exit 1; }
echo "quartus compile: $(( $(date +%s) - START )) s"
grep -h "Total registers\|Total block memory bits\|Total DSP" output_files/ao486.fit.summary | head -3
grep -h "Logic utilization (in ALMs)" output_files/ao486.fit.rpt | tr -s ' '
cp "$HERE/fpu_paths.tcl" . && quartus_sta -t fpu_paths.tcl > sta.log 2>&1 || true
for r in fpu_internal to_fpu from_fpu from_queue hold_to_fpu hold_from_fpu; do
    printf "%-14s %s\n" "$r" "$(grep '^; -\{0,1\}[0-9]' $r.rpt 2>/dev/null | head -1 | awk -F';' '{print $2}' | tr -d ' ')"
done
# the fpu_clk constraints as applied, and the timing of every path class of the domain at
# 90 MHz (clk / 2) and at 47.4 MHz (full clock): check_fpu_constraints.rpt
"$HERE/check_fpu_constraints.sh" . ao486 > check_fpu_constraints.out 2>&1 || true
cat check_fpu_constraints.out
echo "core setup:  $(grep -A1 'Slow 1200mV 100C Model Setup' output_files/ao486.sta.summary | grep 'counter\[0\]' -A0 | head -0; grep -A2 'Slow 1200mV 100C Model Setup' output_files/ao486.sta.summary | grep -m1 Slack | tr -s ' ')"
grep -A8 "Fmax Summary" output_files/ao486.sta.rpt | grep "counter\[0\]" | tr -s ' '
