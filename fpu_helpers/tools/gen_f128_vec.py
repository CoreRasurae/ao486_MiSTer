#!/usr/bin/env python3
"""Step 11 f128 primitive test vector generator & parallel runner.

Builds the Bochs libx87gold.a C++ driver (if missing or older than source),
generates random + edge-case vectors (cancellation, huge exponent differences,
subnormals, overflows, rounding ties, near-multiples of pi/2) for every Step 11
f128 primitive, and runs tools/tb_f128.v on the real v2 fpu80487 RTL in parallel.

Usage:
  python3 tools/gen_f128_vec.py [--count N] [--jobs J] [--out DIR] [ops...]

Default: runs all 12 primitives (mul, madd, mulx, maddx, add, sub, div,
normpack, to80, redtrig, poly, polyx) totaling >= 170,000 vectors against compiled Bochs libx87gold.a.
"""
import argparse
import os
import re
import subprocess
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
VAL_ROOT = os.path.normpath(os.path.join(TOOLS, ".."))
REPO = os.path.normpath(os.path.join(VAL_ROOT, "..", ".."))
V2 = os.path.join(REPO, "rtl", "ao486", "fpu")
OSS_ENV = os.environ.get("OSS_SUITE", "/work/oss-cad-suite-linux-x64-20260213/oss-cad-suite") + "/environment"

OPS = [
    # (name, entry_label, default_count)
    ("mul",      "f128_mul",        20000),
    ("madd",     "f128_mulAdd",     20000),
    ("mulx",     "f128_mul",        20000),   # edge-heavy operands (zero / subnormal / sparse)
    ("maddx",    "f128_mulAdd",     20000),   # edge-heavy operands, addend exponent tied to the product
    ("add",      "f128_add",        20000),
    ("sub",      "f128_sub",        20000),
    ("div",      "f128_div",        20000),
    ("normpack", "f128_normpack",   10000),
    ("to80",     "f128_to_extF80",  10000),
    ("redtrig",  "red_trig",        15000),
    ("poly",     "eval_poly",        3000),
    ("polyx",    "eval_poly",        6000),   # |x| up to 16, zero / subnormal x: the fused Horner
                                              # step's fallbacks (general f128_mulAdd, old loop)
]


def parse_labels(lst_path):
    lbls = {}
    for line in open(lst_path):
        m = re.match(r"^(<[^>]+>)\s+(\d+):", line)
        if m:
            for nm in m.group(1)[1:-1].split(","):
                lbls[nm.strip()] = int(m.group(2))
    return lbls


def ensure_gold_bin(src_cc, bin_path):
    if os.path.exists(bin_path) and os.path.getmtime(bin_path) >= os.path.getmtime(src_cc):
        return
    G = os.path.join(VAL_ROOT, "work", "bochs_golden")
    H = os.path.join(VAL_ROOT, "harness", "bochs_golden")
    uptodate = subprocess.call([os.path.join(H, "uptodate.sh"), os.path.join(VAL_ROOT, "work")]) == 0
    if not uptodate:                                   # the model changes with the overlay (57)
        subprocess.check_call([os.path.join(H, "build_gold.sh"), os.path.join(VAL_ROOT, "work")])
    cmd = [
        "g++", "-std=c++11", "-w", "-O2",
        "-include", os.path.join(H, "bochs_types.h"),
        "-I", G, "-I", H,
        "-I", os.path.join(G, "bochs", "cpu"),
        "-I", os.path.join(G, "bochs", "cpu", "softfloat3e", "include"),
        src_cc, os.path.join(G, "libx87gold.a"), "-o", bin_path,
    ]
    subprocess.check_call(cmd)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=0, help="override vector count per op")
    ap.add_argument("--jobs", type=int, default=24, help="parallel vvp workers")
    ap.add_argument("--seed", type=int, default=0x487F128, help="base RNG seed")
    ap.add_argument("--out", default="/work/fpuwork/v2/step11/unit_f128", help="output/scratch dir")
    ap.add_argument("--lst", default="/work/fpuwork/v2/fpu_ucode.lst", help="microcode listing")
    ap.add_argument("ops", nargs="*", help="subset of ops to run (default: all)")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    src_cc = os.path.join(TOOLS, "gen_f128_gold.cc")
    gold_bin = os.path.join(args.out, "gen_f128_gold")
    ensure_gold_bin(src_cc, gold_bin)

    lbls = parse_labels(args.lst)
    a_done = lbls["fnop"]

    vvp_path = os.path.join(args.out, "tb_f128.vvp")
    env_src = f"source {OSS_ENV} && " if os.path.exists(OSS_ENV) else ""
    subprocess.check_call(
        f"{env_src}cd {V2} && iverilog -g2012 -I . -o {vvp_path} {TOOLS}/tb_f128.v *.v",
        shell=True, executable="/bin/bash",
    )

    sel = [o for o in OPS if not args.ops or o[0] in args.ops]
    if not sel:
        sys.exit("No matching ops")

    # Build shard commands so each vvp process handles ~1,000-2,000 vectors cleanly
    shards = []
    for idx, (op, lb, def_n) in enumerate(sel):
        total_n = args.count if args.count > 0 else def_n
        chunk = 500 if op in ("poly", "polyx") else (1500 if op in ("div", "madd", "maddx", "redtrig") else 2500)
        n_sh = max(1, (total_n + chunk - 1) // chunk)
        rem = total_n
        for s in range(n_sh):
            cnt = min(chunk, rem)
            rem -= cnt
            vf = os.path.join(args.out, f"{op}_{s}.hex")
            subprocess.check_call([gold_bin, op, str(cnt), vf, str(args.seed + idx * 1009 + s * 37)])
            shards.append((op, lb, s, vf))

    # Execute shards with bounded parallelism
    running = []
    results = {op: {"v": 0, "f": 0, "mn": 1 << 30, "mx": 0, "ctot": 0, "errs": []} for op, _, _ in sel}
    queue = list(shards)
    env_cmd = f"{env_src}cd {V2} && vvp {vvp_path}"

    while queue or running:
        while queue and len(running) < args.jobs:
            op, lb, s, vf = queue.pop(0)
            cmd = f"{env_cmd} +VECTORS={vf} +A_DONE={a_done} +A_ENTRY={lbls[lb]} +MAXPRINT=5"
            p = subprocess.Popen(cmd, shell=True, executable="/bin/bash",
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            running.append((op, s, p))
        still = []
        for op, s, p in running:
            if p.poll() is None:
                still.append((op, s, p))
                continue
            so, se = p.communicate()
            r = results[op]
            m = re.search(r"F128_TEST vectors=(\d+) fail=(\d+) cyc_min=(\d+) cyc_max=(\d+) cyc_avg=(\d+)", so)
            if m:
                v, f, mn, mx, avg = map(int, m.groups())
                r["v"] += v
                r["f"] += f
                r["mn"] = min(r["mn"], mn)
                r["mx"] = max(r["mx"], mx)
                r["ctot"] += avg * v
                if f > 0 and len(r["errs"]) < 2:
                    r["errs"].append(so.strip())
            else:
                r["f"] += 1
                r["errs"].append(f"NO_SUMMARY shard {s}: {so.strip()} {se.strip()}")
        running = still
        if running and len(running) >= args.jobs:
            running[0][2].wait()

    tot_v = 0
    tot_f = 0
    print(f"{'primitive':12s} {'vectors':>8s} {'fail':>6s} {'min':>5s} {'max':>5s} {'avg':>5s}")
    for op, _, _ in sel:
        r = results[op]
        tot_v += r["v"]
        tot_f += r["f"]
        avg = r["ctot"] // max(r["v"], 1)
        mn = r["mn"] if r["v"] else 0
        print(f"{op:12s} {r['v']:8d} {r['f']:6d} {mn:5d} {r['mx']:5d} {avg:5d}")
        for e in r["errs"]:
            print(e)
    print(f"F128_TOTAL vectors={tot_v} failures={tot_f}")
    sys.exit(1 if tot_f else 0)


if __name__ == "__main__":
    main()
