#!/bin/bash
# Lint of the v2 FPU RTL: Verilator (--lint-only -Wall; the unused-signal,
# file-name and var-hidden groups are excluded) and iverilog elaboration
# (use-before-declaration, nested generate regions, ...).
#   tools/lint.sh [dut_dir]
# The sources are copied to a scratch directory first: iverilog searches the
# current directory before -I for `include (a pre-v2 fpu_def.v in the wrong
# directory once made every FUC_ macro expand to nothing).
here="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$here/../../.." && pwd)"
DUT=${1:-$REPO/rtl/ao486/fpu}
SCRATCH=${SCRATCH:-/work/fpuwork/v2}
OSS_ENV="${OSS_SUITE:-/work/oss-cad-suite-linux-x64-20260213/oss-cad-suite}/environment"
[ -f "$OSS_ENV" ] && source "$OSS_ENV"
[ -f "$DUT/fpu_entry.v" ] || python3 "$here/fpu_ucode.py" "$SCRATCH/fpu_ucode.lst"
L=$SCRATCH/lint; rm -rf "$L"; mkdir -p "$L"; cp "$DUT"/*.v "$L"/ || exit 1
cd "$L" || exit 1
verilator --lint-only -Wall -Wno-DECLFILENAME -Wno-UNUSEDSIGNAL -Wno-UNUSEDPARAM -Wno-VARHIDDEN -I. \
    --top-module fpu80487 fpu80487.v fpu_seq.v fpu_core.v fpu_opfile.v > verilator.log 2>&1; rc=$?
[ $rc -eq 0 ] || { echo "--- verilator:"; head -40 verilator.log; }
iverilog -g2012 -I. -o /dev/null fpu80487.v fpu_seq.v fpu_core.v fpu_opfile.v > iverilog.log 2>&1; rc2=$?
[ $rc2 -eq 0 ] || { echo "--- iverilog:"; head -40 iverilog.log; }
cd / && rm -rf "$L"
echo "lint: verilator $([ $rc -eq 0 ] && echo clean || echo FAILED), iverilog $([ $rc2 -eq 0 ] && echo clean || echo FAILED)"
[ $rc -eq 0 ] && [ $rc2 -eq 0 ]
