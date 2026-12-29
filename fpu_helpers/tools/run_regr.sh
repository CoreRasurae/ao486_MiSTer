#!/bin/bash
# Opcode regression of the microcoded v2 FPU, one opcode per process.
#   validation/fpu/tools/run_regr.sh <opcode-list-file> <out_dir> [dut_dir] [jobs]
# Runs validation/fpu/harness/fpu_test.py on every opcode of the list (see
# ops_v2.txt), writes <out_dir>/r_<OP>.txt (result) and <out_dir>/w_<OP>
# (work dir), and prints the PASS / FAIL file counts and the vector total.
here="$(cd "$(dirname "$0")" && pwd)"
VAL_ROOT="$(cd "$here/.." && pwd)"
REPO="$(cd "$VAL_ROOT/../.." && pwd)"
HARNESS="$VAL_ROOT/harness"
WORK="$VAL_ROOT/work"
LIST="$(readlink -f "$1")" || exit 1      # resolved in the caller's directory (before the cd)
DUT=${3:-$REPO/rtl/ao486/fpu}; JOBS=${4:-24}
OSS_ENV="${OSS_SUITE:-/work/oss-cad-suite-linux-x64-20260213/oss-cad-suite}/environment"
[ -f "$OSS_ENV" ] && source "$OSS_ENV"
[ -x "$WORK/testfloat/bin/testfloat_gen" ] || "$HARNESS/build_testfloat.sh" "$WORK"
"$HARNESS/bochs_golden/uptodate.sh" "$WORK" || "$HARNESS/bochs_golden/build_gold.sh" "$WORK"
[ -f "$DUT/fpu_ucode.hex" ] && [ -f "$DUT/fpu_entry.v" ] || python3 "$here/fpu_ucode.py" "$WORK/fpu_ucode.lst"
OUT=$2
rm -rf "$OUT"; mkdir -p "$OUT"
cd "$DUT"
grep -v "^\s*#" "$LIST" | xargs -P "$JOBS" -I{} bash -c 'python3 '"$HARNESS"'/fpu_test.py --include-16bit {} --dut '"$DUT"' --workdir '"$OUT"'/w_{} > '"$OUT"'/r_{}.txt 2>&1'
python3 "$HARNESS"/fpu_test.py --group trans --golden vpi --dut "$DUT" --workdir "$OUT"/w_trans > "$OUT"/r_TRANS.txt 2>&1
tpass=$(grep -c "  PASS " "$OUT"/r_TRANS.txt || true)
tfail=$(grep -c "  FAIL " "$OUT"/r_TRANS.txt || true)
echo "TestFloat/exact PASS files: $(grep -l 'PASS' "$OUT"/r_[A-Z]*[0-9A-Z].txt | grep -v r_TRANS.txt | wc -l) of $(ls "$OUT"/r_*.txt | grep -v r_TRANS.txt | wc -l); FAIL files: $(grep -l 'FAIL' "$OUT"/r_*.txt | grep -v r_TRANS.txt | wc -l)"
echo "Transcendentals (Bochs VPI) PASS: $tpass of $((tpass + tfail)); FAIL: $tfail"
grep -h "PASS\|FAIL" "$OUT"/r_*.txt | grep -v " 0 failing" | head -10
grep -h "PASS" "$OUT"/r_*.txt | sed 's/.*PASS *//' | awk '{s+=$1} END {print "vectors:", s}'
