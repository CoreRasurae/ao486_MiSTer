#!/bin/bash
# single-vector microcode trace of the v2 FPU (bench tools/tb_dbg_uc.v):
#   tools/dbg_uc.sh <stim_dir> <stim> <line> [from]
# Replays the vectors from line <from> (default 2) so that the stack, TOP, tags
# and control word are realistic, then traces every cycle of line <line>: the
# microword address, annotated with the assembler's listing line (label, source
# text, comment), followed by the state of that cycle.  Every "cyc N [addr]"
# line shows the word being executed; the lines under it show its
# combinational values (ALU result, flags now, ...).
#   LST (default /work/fpuwork/v2/fpu_ucode.lst, written by tools/fpu_ucode.py)
#   names the listing; DBG_DIR (default /work/fpuwork/v2/scratch) the build dir.
# Typical use: find a failing vector with tools/fdiff.py, then
#   tools/dbg_uc.sh /work/fpuwork/stim stim_FSUB 51
here="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$here/../../.." && pwd)"
DUT=${DUT:-$REPO/rtl/ao486/fpu}
LST=${LST:-/work/fpuwork/v2/fpu_ucode.lst}
DBG_DIR=${DBG_DIR:-/work/fpuwork/v2/scratch}
OSS_ENV="${OSS_SUITE:-/work/oss-cad-suite-linux-x64-20260213/oss-cad-suite}/environment"
[ -f "$OSS_ENV" ] && source "$OSS_ENV"
[ -f "$DUT/fpu_ucode.hex" ] && [ -f "$DUT/fpu_entry.v" ] || python3 "$here/fpu_ucode.py" "$LST"
mkdir -p "$DBG_DIR"; rm -f "$DBG_DIR/dbg.vvp"
# compiled from the DUT directory: iverilog searches the current directory first
# for `include (tools/run_trace.sh does the same)
(cd "$DUT" && iverilog -g2012 -I "$DUT" -o "$DBG_DIR/dbg.vvp" "$here/tb_dbg_uc.v" "$DUT"/*.v 2>&1 | grep -v "void'" | head -5)
[ -f "$DBG_DIR/dbg.vvp" ] || { echo "DEBUG BENCH COMPILE FAILED"; exit 1; }
(cd "$DUT" && timeout 120 vvp "$DBG_DIR/dbg.vvp" +VECTORS="$1/$2.hex" +LINE=$3 +FROM=${4:-2} 2>&1 | grep -v "void'" | python3 "$here/dbg_annotate.py" "$LST")
