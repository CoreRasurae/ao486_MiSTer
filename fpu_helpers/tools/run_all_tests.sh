#!/bin/bash
# Master validation suite for the v2 microcoded 80487 FPU (rtl/ao486/fpu/).
#   validation/fpu/tools/run_all_tests.sh [out_dir] [jobs]
# Runs standalone (no external 80487-fpu-skill dependency):
#   1. Build local TestFloat 3e + Bochs x87 golden model in validation/fpu/work (if needed)
#   2. Microcode assembly (validation/fpu/tools/fpu_ucode.py)
#   3. Decode audit against Intel 80387 PRM Appendix A (if manual text is present)
#   4. Verilator + iverilog lint (validation/fpu/tools/lint.sh)
#   5. RTL unit tests: fpu_msb (run_unit.sh) + f128 primitives (gen_f128_vec.py)
#   6. Opcode regression: all 74 TestFloat/exact + 8 Bochs VPI trans opcodes (82/82)
#   7. Bochs VPI golden gate across all stim_*.hex, spec_*.hex, and trans_*.hex
set -euo pipefail
TOOLS="$(cd "$(dirname "$0")" && pwd)"
VAL_ROOT="$(cd "$TOOLS/.." && pwd)"
REPO="$(cd "$VAL_ROOT/../.." && pwd)"
FPU="$REPO/rtl/ao486/fpu"
HARNESS="$VAL_ROOT/harness"
WORK="$VAL_ROOT/work"
OUT="${1:-$WORK/reg_all}"
JOBS="${2:-24}"
STIM="${STIM:-$WORK/stim}"
MANUAL="${MANUAL:-/work/fpuwork/intel_80387_PRM_1987.txt}"

OSS_ENV="${OSS_SUITE:-/work/oss-cad-suite-linux-x64-20260213/oss-cad-suite}/environment"
[ -f "$OSS_ENV" ] && source "$OSS_ENV"

mkdir -p "$OUT" "$WORK"
if [ ! -x "$WORK/testfloat/bin/testfloat_gen" ]; then
    echo "==== 0a. Building Berkeley TestFloat 3e ===="
    "$HARNESS/build_testfloat.sh" "$WORK"
fi
if ! "$HARNESS/bochs_golden/uptodate.sh" "$WORK"; then
    echo "==== 0b. Building Bochs x87 golden model + VPI ===="
    "$HARNESS/bochs_golden/build_gold.sh" "$WORK"
fi

echo "==== 1. Microcode assembly ===="
python3 "$TOOLS/fpu_ucode.py" "$OUT/fpu_ucode.lst"

echo "==== 2. Intel 80387 PRM decode audit ===="
if [ -f "$MANUAL" ]; then
    python3 "$TOOLS/i387_table.py" --manual "$MANUAL" --v2 "$FPU/fpu_entry.v" --listing "$OUT/fpu_ucode.lst"
else
    echo "skipped ($MANUAL not present)"
fi

echo "==== 3. RTL lint (Verilator + iverilog) ===="
"$TOOLS/lint.sh" "$FPU"

echo "==== 4. RTL unit tests (fpu_msb + f128 primitives) ===="
"$TOOLS/run_unit.sh"
python3 "$TOOLS/gen_f128_vec.py" --jobs "$JOBS" --out "$OUT/unit_f128" --lst "$OUT/fpu_ucode.lst"

echo "==== 5. Opcode regression (all 82 opcodes: 74 TestFloat/exact + 8 trans VPI) ===="
"$TOOLS/run_regr.sh" "$TOOLS/ops_v2.txt" "$OUT/regr" "$FPU" "$JOBS"

echo "==== 6. Bochs VPI golden gate (stim_* + spec_* + trans_*) ===="
if [ ! -d "$STIM" ] || ! ls "$STIM"/stim_*.hex >/dev/null 2>&1; then
    echo "generating stimulus set in $STIM"
    mkdir -p "$STIM"
    python3 "$TOOLS/gen_stim.py" "$STIM"
    python3 "$TOOLS/gen_spec.py" "$STIM"
fi
"$TOOLS/golden.sh" "$FPU" "$STIM" "$OUT/golden" "$JOBS" "stim_*.hex" | grep -E "^FAIL|GOLDEN_TOTAL"
"$TOOLS/golden.sh" "$FPU" "$STIM" "$OUT/golden" "$JOBS" "spec_*.hex" | grep -E "^FAIL|GOLDEN_TOTAL"
"$TOOLS/golden.sh" "$FPU" "$STIM" "$OUT/golden" "$JOBS" "trans_*.hex" | grep -E "^FAIL|GOLDEN_TOTAL"

echo "==== 7. CPU-orchestrated state-image ops (FLDENV/FNSTENV/FRSTOR/FNSAVE, Bochs 3.1 layout) ===="
python3 "$TOOLS/test_env_bochs.py" "$OUT/env_bochs"

echo "==== ALL v2 FPU TESTS PASSED ===="
