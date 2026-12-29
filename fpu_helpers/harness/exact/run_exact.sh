#!/bin/bash
# run_exact.sh - accuracy of F2XM1 / FYL2X / FYL2XP1 / FPATAN against the EXACT reference
# (FPU_LUT_reduction.md 57): the compiled v2 FPU golden model over generated inputs in the
# four rounding modes, evaluated by exact_check.py (384-bit fixed point).
#
#   validation/fpu/harness/exact/run_exact.sh [vectors per function and mode] [seed] [procs]
#
# The model must be the current one: work/bochs_golden is rebuilt by build_gold.sh when the
# overlay is newer (uptodate.sh).  Default 200,000 vectors: about 3 minutes with 24 procs.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
VAL_ROOT="$(cd "$HERE/../.." && pwd)"
N=${1:-200000}; SEED=${2:-11}; PROCS=${3:-24}
G="$VAL_ROOT/work/bochs_golden"; H="$VAL_ROOT/harness/bochs_golden"
"$H/uptodate.sh" "$VAL_ROOT/work" || "$H/build_gold.sh" "$VAL_ROOT/work"
mkdir -p "$HERE/run"
[ -x "$HERE/run/exact_driver" ] && [ "$HERE/run/exact_driver" -nt "$HERE/exact_driver.cc" ] && \
    [ "$HERE/run/exact_driver" -nt "$G/libx87gold.a" ] || \
    g++ -std=c++11 -w -O2 -include "$H/bochs_types.h" -I "$H" -I "$G" -I "$G/bochs/cpu" \
        -I "$G/bochs/cpu/softfloat3e/include" "$HERE/exact_driver.cc" "$G/libx87gold.a" \
        -o "$HERE/run/exact_driver"
for op in f2xm1 fyl2x fyl2xp1 fpatan; do
    for rc in 0 1 2 3; do
        f="$HERE/run/exact_${op}_rc${rc}.txt"
        "$HERE/run/exact_driver" $op $N $SEED $rc > $f
        python3 "$HERE/exact_check.py" $op $rc $f --quiet --procs $PROCS
    done
done
