#!/usr/bin/env bash
# ============================================================================
# build_testfloat.sh - download and build Berkeley TestFloat 3e + SoftFloat 3e
# into validation/fpu/work/testfloat/bin (no external skill dependency).
#
# Usage:
#   validation/fpu/harness/build_testfloat.sh [WORKDIR]
#
# Environment (all optional):
#   TESTFLOAT_ZIP  - pre-downloaded TestFloat-3e.zip
#   SOFTFLOAT_ZIP  - pre-downloaded SoftFloat-3e.zip
#   SOFTFLOAT_DIR  - pre-extracted SoftFloat-3e source tree
# ============================================================================
set -euo pipefail

HARNESS="$(cd "$(dirname "$0")" && pwd)"
VAL_ROOT="$(cd "$HARNESS/.." && pwd)"
WORK="${1:-$VAL_ROOT/work}"
ASSETS="$VAL_ROOT/assets"
OUT="$WORK/testfloat"

mkdir -p "$ASSETS" "$OUT/src" "$OUT/bin"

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

# ---------------------------------------------------------------------------
# 1. TestFloat 3e sources (download & extract if needed)
# ---------------------------------------------------------------------------
TF_ZIP="${TESTFLOAT_ZIP:-$ASSETS/TestFloat-3e.zip}"
if [ ! -d "$OUT/src/TestFloat-3e" ]; then
    if [ ! -f "$TF_ZIP" ]; then
        download "$TF_ZIP" \
            "http://www.jhauser.us/arithmetic/TestFloat-3e.zip" \
            "https://github.com/ucb-bar/berkeley-testfloat-3/archive/refs/heads/master.zip"
    fi
    echo "==> unpacking TestFloat-3e"
    rm -rf "$OUT/src/tf_unpack" && mkdir -p "$OUT/src/tf_unpack"
    unzip -q -o "$TF_ZIP" -d "$OUT/src/tf_unpack"
    # Handle both jhauser.us (TestFloat-3e/) and GitHub (berkeley-testfloat-3-master/)
    tf_root="$(find "$OUT/src/tf_unpack" -maxdepth 4 -type d -name "Linux-x86_64-GCC" | head -n 1)"
    [ -n "$tf_root" ] || { echo "ERROR: unexpected TestFloat archive layout"; exit 1; }
    tf_top="$(cd "$tf_root/../.." && pwd)"
    mv "$tf_top" "$OUT/src/TestFloat-3e"
    rm -rf "$OUT/src/tf_unpack"
fi

# ---------------------------------------------------------------------------
# 2. SoftFloat 3e sources (download & extract if needed)
# ---------------------------------------------------------------------------
if [ -z "${SOFTFLOAT_DIR:-}" ]; then
    SOFTFLOAT_DIR="$OUT/src/SoftFloat-3e"
    if [ ! -d "$SOFTFLOAT_DIR" ]; then
        SF_ZIP="${SOFTFLOAT_ZIP:-$ASSETS/SoftFloat-3e.zip}"
        if [ ! -f "$SF_ZIP" ]; then
            download "$SF_ZIP" \
                "http://www.jhauser.us/arithmetic/SoftFloat-3e.zip" \
                "https://github.com/ucb-bar/berkeley-softfloat-3/archive/refs/heads/master.zip"
        fi
        echo "==> unpacking SoftFloat-3e"
        rm -rf "$OUT/src/sf_unpack" && mkdir -p "$OUT/src/sf_unpack"
        unzip -q -o "$SF_ZIP" -d "$OUT/src/sf_unpack"
        sf_root="$(find "$OUT/src/sf_unpack" -maxdepth 4 -type d -name "Linux-x86_64-GCC" | head -n 1)"
        [ -n "$sf_root" ] || { echo "ERROR: unexpected SoftFloat archive layout"; exit 1; }
        sf_top="$(cd "$sf_root/../.." && pwd)"
        mv "$sf_top" "$SOFTFLOAT_DIR"
        rm -rf "$OUT/src/sf_unpack"
    fi
fi

# ---------------------------------------------------------------------------
# 3. Build SoftFloat (64-bit int path is enough for vector generation)
# ---------------------------------------------------------------------------
if [ ! -f "$SOFTFLOAT_DIR/build/Linux-x86_64-GCC/softfloat.a" ]; then
    echo "==> building SoftFloat"
    make -C "$SOFTFLOAT_DIR/build/Linux-x86_64-GCC" -j"$(nproc)" >/dev/null
fi

# ---------------------------------------------------------------------------
# 4. Build testfloat_gen / testfloat_ver
# ---------------------------------------------------------------------------
echo "==> building TestFloat"
make -C "$OUT/src/TestFloat-3e/build/Linux-x86_64-GCC" -j"$(nproc)" \
     SOFTFLOAT_DIR="$SOFTFLOAT_DIR" >/dev/null

cp "$OUT/src/TestFloat-3e/build/Linux-x86_64-GCC/testfloat_gen" "$OUT/bin/"
cp "$OUT/src/TestFloat-3e/build/Linux-x86_64-GCC/testfloat_ver" "$OUT/bin/"

"$OUT/bin/testfloat_gen" -level 1 extF80_add 2>/dev/null | {
    read -r line1
    echo "==> sanity check: generated vector '$line1'"
} || true
echo "==> done: $OUT/bin/testfloat_gen"
