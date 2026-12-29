#!/bin/bash
# validation/fpu/tools/run_unit.sh - RTL unit tests of the v2 core (iverilog).
#   tb_fpu_msb.v : fpu_msb priority encoders (52 / 23 bits)
OSS_ENV="${OSS_SUITE:-/work/oss-cad-suite-linux-x64-20260213/oss-cad-suite}/environment"
[ -f "$OSS_ENV" ] && source "$OSS_ENV"
TOOLS="$(cd "$(dirname "$0")" && pwd)"
V2="${1:-$(cd "$TOOLS/../../.." && pwd)/rtl/ao486/fpu}"
SCRATCH=${SCRATCH:-/work/fpuwork/v2}; mkdir -p "$SCRATCH"
rc=0
out=$(cd "$V2" && iverilog -g2012 -I "$V2" -o $SCRATCH/scratch_msb.vvp "$TOOLS/tb_fpu_msb.v" "$V2/fpu_core.v" 2>&1 && vvp $SCRATCH/scratch_msb.vvp | grep "MSB_TEST" | tail -1)
echo "fpu_msb: $out"
[ "$out" = "MSB_TEST_PASS" ] || rc=1
rm -f $SCRATCH/scratch_msb.vvp
exit $rc
