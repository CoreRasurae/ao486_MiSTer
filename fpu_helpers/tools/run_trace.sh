#!/bin/bash
# Differential/trace runner (see FPU_LUT_reduction.md section 46.5).
#   tools/run_trace.sh <dut_dir> <out_dir> <stim_dir> [jobs] [files-glob]
# TBPLUS="<plusargs>" in the environment adds testbench plusargs (e.g.
# TBPLUS="+CLEAR=1": identical state before every vector, 49.8).
# Compiles tools/tb_trace.v against <dut_dir>/*.v and runs every stimulus
# file in parallel, writing <out_dir>/<stim>.trace (TRACE/CYCLES/SUMMARY) and
# <stim>.err.  Lists hangs.  Exit 1 on compile/simulation errors.
set -u
TOOLS="$(cd "$(dirname "$0")" && pwd)"
OSS_ENV="${OSS_SUITE:-/work/oss-cad-suite-linux-x64-20260213/oss-cad-suite}/environment"
[ -f "$OSS_ENV" ] && source "$OSS_ENV"
DUT=$1; OUT=$2; STIM=$3; JOBS=${4:-16}; GLOB=${5:-"*.hex"}
TB=$TOOLS/tb_trace.v
mkdir -p "$OUT"
VVP="$OUT/tb_trace.vvp"
# compile and run from the DUT directory: $readmemh finds the images there, and
# `include "fpu_def.v" resolves to the DUT's copy (iverilog searches the
# current directory first - from rtl/fpu the pre-v2 fpu_def.v shadowed the v2
# one and every FUC_ macro expanded to nothing)
cd "$DUT"
iverilog -g2012 -I "$DUT" -o "$VVP" "$TB" "$DUT"/*.v 2> "$OUT/compile.log" || { echo "COMPILE FAILED for $DUT"; cat "$OUT/compile.log" | head -20; exit 1; }
if [ -s "$OUT/compile.log" ]; then echo "compile warnings: $(wc -l < "$OUT/compile.log") lines in $OUT/compile.log"; fi
ls $STIM/$GLOB | xargs -P "$JOBS" -I{} bash -c \
  'f="{}"; b=$(basename "$f" .hex); vvp '"$VVP"' +VECTORS="$f" '"${TBPLUS:-}"' > "'"$OUT"'/$b.trace" 2> "'"$OUT"'/$b.err"; rc=$?; [ $rc -ne 0 ] && [ $rc -ne 3 ] && echo "SIM ERROR rc=$rc $b: $(tail -2 "'"$OUT"'/$b.err" | tr "\n" " ")"'
if grep -l "ERROR" "$OUT"/*.err >/dev/null 2>&1; then
  echo "SIM ERRORS:"; grep -h ERROR "$OUT"/*.err | sort | uniq -c | head; exit 1
fi
echo "hangs: $(grep -l HANG "$OUT"/*.trace 2>/dev/null | xargs -n1 basename 2>/dev/null | tr '\n' ' ')"
echo "TRACE_DONE $OUT"
