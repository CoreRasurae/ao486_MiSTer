#!/usr/bin/env python3
"""Hang isolator: repeatedly runs one stimulus file, records the first HANG
vector, removes it and repeats (up to max).  Writes <stim>.hangs.

  tools/find_hangs.py <dut_dir> <stim_file> <vvp_image> [max=25]

Run with the oss-cad-suite environment active; vvp runs in <dut_dir>.
"""
import os
import subprocess
import sys


def main():
    dut, stim, vvp = sys.argv[1], sys.argv[2], sys.argv[3]
    mx = int(sys.argv[4]) if len(sys.argv) > 4 else 25
    tmp = os.path.join(dut, "_find_hangs_tmp.hex")
    lines = [l for l in open(stim) if l.strip()]
    hdr, vecs = lines[0], lines[1:]
    hangs = []
    while len(hangs) < mx:
        open(tmp, "w").write(hdr + "".join(vecs))
        r = subprocess.run(["vvp", vvp, "+VECTORS=" + tmp], cwd=dut,
                           capture_output=True, text=True)
        hang = [l for l in r.stdout.splitlines() if l.startswith("HANG")]
        if not hang:
            break
        ln = int(hang[0].split()[2])          # file line number (header = 1)
        hangs.append(vecs[ln - 2].strip())
        print(hang[0])
        vecs.pop(ln - 2)
    if os.path.exists(tmp):
        os.remove(tmp)
    out = stim.replace(".hex", ".hangs")
    with open(out, "w") as f:
        f.write(hdr)
        for h in hangs:
            f.write(h + "\n")
    print("found", len(hangs), "hang vectors ->", out)


if __name__ == "__main__":
    main()
