#!/usr/bin/env bash
# ============================================================================
# build_gold.sh - download Bochs 3.1, extract only cpu/fpu + cpu/softfloat3e,
# and build the standalone x87 golden library (libx87gold.a) + Icarus VPI
# checker (check_x87.vpi) into validation/fpu/work/bochs_golden.
#
# Usage:
#   validation/fpu/harness/bochs_golden/build_gold.sh [WORKDIR]
#
# Environment (all optional):
#   BOCHS_TARBALL  - pre-downloaded Bochs 3.1 source tarball
#   OSS_SUITE      - path to oss-cad-suite (for iverilog-vpi if not on PATH)
#
# License: Bochs x87 engine is LGPL (see BOCHS-LICENSE) - keep it a separate
#          validation artifact; never link it into synthesized RTL.
# ============================================================================
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
VAL_ROOT="$(cd "$HERE/../.." && pwd)"
WORK="${1:-$VAL_ROOT/work}"
ASSETS="$VAL_ROOT/assets"
TARBALL="${BOCHS_TARBALL:-$ASSETS/bochs-3.1.tar.gz}"
GOLD="$WORK/bochs_golden"
SRC="$GOLD/bochs/cpu"        # normalized tree: $GOLD/bochs/cpu/{fpu,softfloat3e}

if ! command -v iverilog-vpi >/dev/null 2>&1; then
    OSS_ENV="${OSS_SUITE:-/work/oss-cad-suite-linux-x64-20260213/oss-cad-suite}/environment"
    [ -f "$OSS_ENV" ] && source "$OSS_ENV"
fi

mkdir -p "$ASSETS" "$GOLD/src"

download() {
    local dst="$1"; shift
    for url in "$@"; do
        echo "==> downloading $(basename "$dst") from $url"
        if command -v curl >/dev/null 2>&1; then
            if curl -fsSL --retry 2 -o "$dst.tmp" "$url"; then
                mv "$dst.tmp" "$dst"
                return 0
            fi
        elif command -v wget >/dev/null 2>&1; then
            if wget -q -O "$dst.tmp" "$url"; then
                mv "$dst.tmp" "$dst"
                return 0
            fi
        else
            echo "ERROR: neither curl nor wget is available" >&2
            return 1
        fi
        rm -f "$dst.tmp"
    done
    echo "ERROR: failed to download $(basename "$dst")" >&2
    return 1
}

if [ ! -d "$SRC/fpu" ] || [ ! -d "$SRC/softfloat3e" ]; then
    if [ ! -f "$TARBALL" ]; then
        download "$TARBALL" \
            "https://github.com/bochs-emu/Bochs/archive/refs/tags/REL_3_1_FINAL.tar.gz" \
            "https://downloads.sourceforge.net/project/bochs/bochs/3.1/bochs-3.1.tar.gz"
    fi
    echo "==> extracting bochs cpu/fpu + cpu/softfloat3e"
    rm -rf "$GOLD/bochs" "$GOLD/unpack"
    mkdir -p "$GOLD/unpack" "$GOLD/bochs/cpu"
    # Extract only the x87 FPU, softfloat3e, and LICENSE paths regardless of
    # archive prefix (bochs/..., bochs-3.1/..., or Bochs-REL_3_1_FINAL/bochs/...)
    tar -xzf "$TARBALL" --wildcards -C "$GOLD/unpack" \
        '*/cpu/fpu' '*/cpu/softfloat3e' '*/LICENSE' 2>/dev/null || \
    tar -xzf "$TARBALL" --wildcards -C "$GOLD/unpack" \
        '*/cpu/fpu/*' '*/cpu/softfloat3e/*' '*/LICENSE'
    fpu_src="$(find "$GOLD/unpack" -type d -path '*/cpu/fpu' | head -n 1)"
    sf_src="$(find "$GOLD/unpack" -type d -path '*/cpu/softfloat3e' | head -n 1)"
    lic_src="$(find "$GOLD/unpack" -type f -name 'LICENSE' | head -n 1)"
    [ -n "$fpu_src" ] && [ -n "$sf_src" ] || { echo "ERROR: cpu/fpu or cpu/softfloat3e not found in $TARBALL"; exit 1; }
    mv "$fpu_src" "$SRC/fpu"
    mv "$sf_src" "$SRC/softfloat3e"
    [ -n "$lic_src" ] && cp "$lic_src" "$GOLD/bochs/LICENSE"
    rm -rf "$GOLD/unpack"
fi

# v2 FPU golden-model overlay (validation/fpu/harness/bochs_golden/overlay: the minimax
# tables of fpu_pa_tables.h and the corrections A2-A4 of FPU_LUT_reduction.md 57, derived
# from the pristine files by mk_overlay.py).  Always applied: the overlay is the model.
echo "==> applying the v2 FPU overlay (overlay/*.cc over $SRC/fpu)"
for f in "$HERE"/overlay/*.cc; do
    cp "$f" "$SRC/fpu/"
done

# standalone-build config for softfloat3e
cat > "$GOLD/config.h" <<EOC
#define FLOAT16    1
#define FLOAT64    1
#define EXTFLOAT80 1
EOC

CXXFLAGS="-std=c++11 -fPIC -w -O2 -include $HERE/bochs_types.h \
          -I $GOLD -I $HERE -I $SRC -I $SRC/softfloat3e/include \
          -DSOFTFLOAT_FAST_DIV64TO32 -DSOFTFLOAT_FAST_INT64"

echo "==> compiling softfloat3e + fpu algorithms"
rm -f "$GOLD"/*.o "$GOLD"/libx87gold.a
for f in "$SRC"/softfloat3e/*.cc "$SRC"/softfloat3e/8086-SSE/*.cc; do
    g++ $CXXFLAGS -c "$f" -o "$GOLD/sf_$(basename "${f%.cc}").o"
done
for f in f2xm1 fyl2x fpatan fsincos fprem poly; do
    g++ $CXXFLAGS -c "$SRC/fpu/$f.cc" -o "$GOLD/$f.o"
done
ar rcs "$GOLD/libx87gold.a" "$GOLD"/sf_*.o "$GOLD"/f2xm1.o "$GOLD"/fyl2x.o \
       "$GOLD"/fpatan.o "$GOLD"/fsincos.o "$GOLD"/fprem.o "$GOLD"/poly.o

# sanity check
echo "==> sanity check"
g++ $CXXFLAGS "$HERE/test_gold.cc" "$GOLD/libx87gold.a" -o "$GOLD/test_gold"
"$GOLD/test_gold"

# ---------------------------------------------------------------------------
# VPI wrapper (optional; needs iverilog-vpi from Icarus / oss-cad-suite)
# ---------------------------------------------------------------------------
if command -v iverilog-vpi >/dev/null 2>&1; then
    echo "==> building check_x87.vpi"
    g++ -std=c++11 -shared -fPIC -w $(iverilog-vpi --cflags) \
        -include "$HERE/bochs_types.h" \
        -I "$HERE" -I "$GOLD" -I "$SRC" -I "$SRC/softfloat3e/include" \
        "$HERE/check_x87_vpi.cc" -L"$GOLD" -lx87gold \
        -o "$GOLD/check_x87.vpi"
    echo "==> done: $GOLD/libx87gold.a + $GOLD/check_x87.vpi"
else
    echo "==> iverilog-vpi not found: skipped check_x87.vpi (golden library only)"
    echo "==> done: $GOLD/libx87gold.a"
fi
