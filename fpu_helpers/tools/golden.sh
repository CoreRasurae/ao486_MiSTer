#!/bin/bash
# Bochs VPI golden-model gate (see FPU_LUT_reduction.md section 46.5).
#   tools/golden.sh <dut_dir> <stim_dir> <out_dir> [jobs] [glob]
# Builds tools/tb_trace.v with -DCHECK_X87 and runs every stimulus file with
#   vvp -m <skill>/work/bochs_golden/check_x87.vpi ... +GOLDEN=1
# (operands placed TOP-relative, any ITOP).  Reports per file the number of
# GOLDFAIL / HANG lines and prints the first three failures.
set -u
TOOLS="$(cd "$(dirname "$0")" && pwd)"
VAL_ROOT="$(cd "$TOOLS/.." && pwd)"
OSS_ENV="${OSS_SUITE:-/work/oss-cad-suite-linux-x64-20260213/oss-cad-suite}/environment"
[ -f "$OSS_ENV" ] && source "$OSS_ENV"
DUT=$1; STIM=$2; OUT=$3; JOBS=${4:-8}; GLOB=${5:-"trans_*.hex"}
VPI="$VAL_ROOT/work/bochs_golden/check_x87.vpi"
"$VAL_ROOT/harness/bochs_golden/uptodate.sh" "$VAL_ROOT/work" || "$VAL_ROOT/harness/bochs_golden/build_gold.sh" "$VAL_ROOT/work"
[ -f "$DUT/fpu_ucode.hex" ] && [ -f "$DUT/fpu_entry.v" ] || python3 "$TOOLS/fpu_ucode.py" "$VAL_ROOT/work/fpu_ucode.lst"
mkdir -p "$OUT"
iverilog -g2012 -I "$DUT" -DCHECK_X87 -o "$OUT/tb_golden.vvp" "$TOOLS/tb_trace.v" "$DUT"/*.v 2> "$OUT/compile.log" || { echo COMPILE FAIL; cat "$OUT/compile.log"; exit 1; }
cd "$DUT"
ls $STIM/$GLOB | xargs -P "$JOBS" -I{} bash -c 'f="{}"; b=$(basename "$f" .hex); vvp -m '"$VPI"' '"$OUT"'/tb_golden.vvp +VECTORS="$f" +GOLDEN=1 > "'"$OUT"'/$b.golden" 2> "'"$OUT"'/$b.gerr"'
tot=0; bad=0
for f in "$OUT"/*.golden; do
  b=$(basename "$f" .golden)
  gf=$(grep -c "^GOLDFAIL" "$f"); h=$(grep -c "^HANG" "$f"); n=$(grep -c "^TRACE" "$f")
  if [ "$gf" = "0" ] && [ "$h" = "0" ] && grep -q SUMMARY "$f"; then st=PASS; else st=FAIL; fi
  echo "$st $b vectors=$n goldfail=$gf hang=$h $(grep SUMMARY "$f" | sed 's/.*total_cycles=//')"
  tot=$((tot+n)); bad=$((bad+gf+h))
  grep -B3 "^GOLDFAIL" "$f" | grep "CHECK_X87\|GOLDFAIL" | head -6
done
echo "GOLDEN_TOTAL vectors=$tot failures=$bad"
