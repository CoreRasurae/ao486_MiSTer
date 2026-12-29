#!/bin/bash
# uptodate.sh <work dir> - exit 0 when the golden library and the VPI module in
# <work dir>/bochs_golden are newer than every source of the v2 FPU overlay.  The
# model changes with the overlay (fpu_pa_tables.h, overlay/*.cc): a library built
# before an overlay change would validate the DUT against the wrong model.
W=$1/bochs_golden
H="$(cd "$(dirname "$0")" && pwd)"
[ -f "$W/libx87gold.a" ] && [ -f "$W/check_x87.vpi" ] || exit 1
for f in "$H"/overlay/*.cc "$H/fpu_pa_tables.h" "$H/build_gold.sh" "$H/check_x87_vpi.cc" \
         "$H/bochs_types.h" "$H/test_gold.cc"; do
    [ "$W/libx87gold.a" -nt "$f" ] && [ "$W/check_x87.vpi" -nt "$f" ] || exit 1
done
exit 0
