#!/usr/bin/env bash
# ============================================================================
# fpu_helpers/setup.sh - one-command first-time FPU validation & sim setup
#
# Prepares everything from a fresh checkout (no external skill dependency):
#   1. Downloads & builds Berkeley TestFloat 3e + SoftFloat 3e
#   2. Downloads & extracts Bochs 3.1 x87 subset and builds libx87gold.a + check_x87.vpi
#   3. Generates FPU microcode ROM images and entry header (rtl/ao486/fpu/)
#   4. Generates the full stimulus + special-case vector suite (fpu_helpers/work/stim/)
#   5. Generates FPU trace files for all stimuli (fpu_helpers/work/traces/)
#   6. Builds CPU+FPU integration test images & simulators in sim/fpu/ (iverilog, + xsim if available)
#
# Usage:
#   fpu_helpers/setup.sh [options]
#
# Options:
#   --jobs N          Parallel worker count (default: nproc, capped at 24)
#   --skip-traces     Skip step 5 (full trace generation)
#   --skip-sim        Skip step 6 (sim/fpu build)
#   --work DIR        Work directory (default: fpu_helpers/work)
#
# After setup completes, run:
#   fpu_helpers/tools/run_all_tests.sh             # full FPU validation suite
#   python3 fpu_helpers/harness/fpu_test.py FADD   # single-opcode TestFloat test
#   make -C sim/fpu robot_fpu                         # 13 CPU+FPU Robot tests (iverilog)
#   make -C sim/fpu robot_fpu_xsim                    # 13 CPU+FPU Robot tests (Vivado xsim)
# ============================================================================
set -euo pipefail

VAL_ROOT="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$VAL_ROOT/.." && pwd)"
TOOLS="$VAL_ROOT/tools"
HARNESS="$VAL_ROOT/harness"
FPU="$REPO/rtl/ao486/fpu"
SIM_FPU="$REPO/sim/fpu"

WORK="$VAL_ROOT/work"
JOBS="$(nproc)"
[ "$JOBS" -gt 24 ] && JOBS=24
SKIP_TRACES=0
SKIP_SIM=0

while [ $# -gt 0 ]; do
    case "$1" in
        --jobs)        JOBS="$2"; shift 2 ;;
        --work)        WORK="$2"; shift 2 ;;
        --skip-traces) SKIP_TRACES=1; shift ;;
        --skip-sim)    SKIP_SIM=1; shift ;;
        -h|--help)     sed -n '2,28p' "$0"; exit 0 ;;
        *)             echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

OSS_ENV="${OSS_SUITE:-/work/oss-cad-suite-linux-x64-20260213/oss-cad-suite}/environment"
[ -f "$OSS_ENV" ] && source "$OSS_ENV"

mkdir -p "$WORK"

echo "==== [1/6] Berkeley TestFloat 3e + SoftFloat 3e ===="
if [ ! -x "$WORK/testfloat/bin/testfloat_gen" ]; then
    "$HARNESS/build_testfloat.sh" "$WORK"
else
    echo "already built: $WORK/testfloat/bin/testfloat_gen"
fi

echo "==== [2/6] Bochs 3.1 x87 golden model + check_x87.vpi ===="
if ! "$HARNESS/bochs_golden/uptodate.sh" "$WORK"; then
    "$HARNESS/bochs_golden/build_gold.sh" "$WORK"
else
    echo "already built: $WORK/bochs_golden/check_x87.vpi"
fi

echo "==== [3/6] Generate FPU microcode images & entry header ===="
python3 "$TOOLS/fpu_ucode.py" "$WORK/fpu_ucode.lst"

echo "==== [4/6] Generate stimulus & special-case test vectors ===="
STIM="$WORK/stim"
mkdir -p "$STIM"
if ! ls "$STIM"/stim_*.hex >/dev/null 2>&1; then
    python3 "$TOOLS/gen_stim.py" "$STIM"
else
    echo "already generated: $STIM/stim_*.hex"
fi
if ! ls "$STIM"/spec_*.hex >/dev/null 2>&1; then
    python3 "$TOOLS/gen_spec.py" "$STIM"
else
    echo "already generated: $STIM/spec_*.hex"
fi

echo "==== [5/6] Generate FPU reference traces ===="
TRACES="$WORK/traces"
if [ "$SKIP_TRACES" -eq 0 ]; then
    "$TOOLS/run_trace.sh" "$FPU" "$TRACES" "$STIM" "$JOBS" "stim_*.hex"
    "$TOOLS/run_trace.sh" "$FPU" "$TRACES" "$STIM" "$JOBS" "spec_*.hex"
else
    echo "skipped (--skip-traces)"
fi

echo "==== [6/6] Build CPU+FPU integration simulation (sim/fpu) ===="
if [ "$SKIP_SIM" -eq 0 ]; then
    if command -v iverilog >/dev/null 2>&1 && command -v nasm >/dev/null 2>&1; then
        python3 "$SIM_FPU/build_fpu_tests.py" --sim iverilog
    else
        echo "skipped iverilog sim build (iverilog or nasm not on PATH)"
    fi
    if command -v xvlog >/dev/null 2>&1 && command -v nasm >/dev/null 2>&1; then
        python3 "$SIM_FPU/build_fpu_tests.py" --sim xsim
    else
        echo "skipped xsim sim build (Vivado xvlog not on PATH; source settings64.sh to enable)"
    fi
else
    echo "skipped (--skip-sim)"
fi

echo ""
echo "==== FPU setup complete ===="
echo "  RTL generated : $FPU/{fpu_entry.v,fpu_ucode.hex,fpu_opfile.hex}"
echo "  Work dir      : $WORK"
echo "  Stimuli       : $STIM ($(ls "$STIM"/*.hex 2>/dev/null | wc -l) files)"
[ "$SKIP_TRACES" -eq 0 ] && echo "  Traces        : $TRACES ($(ls "$TRACES"/*.trace 2>/dev/null | wc -l) files)"
echo "Ready to run:"
echo "  $TOOLS/run_all_tests.sh"
echo "  make -C $SIM_FPU robot_fpu"
echo "  make -C $SIM_FPU robot_fpu_xsim"
