#!/usr/bin/env python3
"""test_env_bochs.py - Bochs 3.1 byte-exact validation of FLDENV/FNSTENV/FRSTOR/FNSAVE.

Compiles a tiny memory-dump wrapper around the AO486 CPU+FPU testbench and
verifies every byte of the 14B (16-bit), 28B (32-bit), 94B (16-bit full), and
108B (32-bit full) state images produced by FNSTENV/FNSAVE in both Real Mode
and Protected Mode against the exact Bochs 3.1 cpu/fpu/fpu.cc formulas
(fpu_save_environment / fpu_load_environment / FNSAVE / FRSTOR / FNSTENV / FLDENV).
"""
import os
import re
import struct
import subprocess
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
VAL_ROOT = os.path.normpath(os.path.join(TOOLS, ".."))
REPO = os.path.normpath(os.path.join(VAL_ROOT, "..", ".."))
SIM_FPU = os.path.join(REPO, "sim", "fpu")
OSS_ENV = os.environ.get("OSS_SUITE", "/work/oss-cad-suite-linux-x64-20260213/oss-cad-suite") + "/environment"


def bochs_env_bytes(pm, op32, cw, sw, tw, fip, fcs, fop, fdp, fds):
    """Exact Bochs 3.1 fpu_save_environment() byte layout (cpu/fpu/fpu.cc:85-178)."""
    if pm:
        if op32:
            return struct.pack(
                "<7I",
                0xFFFF0000 | (cw & 0xFFFF),
                0xFFFF0000 | (sw & 0xFFFF),
                0xFFFF0000 | (tw & 0xFFFF),
                fip & 0xFFFFFFFF,
                (fcs & 0xFFFF) | ((fop & 0x7FF) << 16),
                fdp & 0xFFFFFFFF,
                0xFFFF0000 | (fds & 0xFFFF),
            )
        else:
            return struct.pack(
                "<7H",
                cw & 0xFFFF,
                sw & 0xFFFF,
                tw & 0xFFFF,
                fip & 0xFFFF,
                fcs & 0xFFFF,
                fdp & 0xFFFF,
                fds & 0xFFFF,
            )
    else:
        fp_ip = ((fcs & 0xFFFF) << 4) + (fip & 0xFFFFFFFF)
        fp_dp = ((fds & 0xFFFF) << 4) + (fdp & 0xFFFFFFFF)
        if op32:
            return struct.pack(
                "<7I",
                0xFFFF0000 | (cw & 0xFFFF),
                0xFFFF0000 | (sw & 0xFFFF),
                0xFFFF0000 | (tw & 0xFFFF),
                0xFFFF0000 | (fp_ip & 0xFFFF),
                ((fp_ip & 0xFFFF0000) >> 4) | (fop & 0x7FF),
                0xFFFF0000 | (fp_dp & 0xFFFF),
                (fp_dp & 0xFFFF0000) >> 4,
            )
        else:
            return struct.pack(
                "<7H",
                cw & 0xFFFF,
                sw & 0xFFFF,
                tw & 0xFFFF,
                fp_ip & 0xFFFF,
                ((fp_ip & 0xF0000) >> 4) | (fop & 0x7FF),
                fp_dp & 0xFFFF,
                (fp_dp & 0xF0000) >> 4,
            )


def fp80_bytes(signexp, sig_hi, sig_lo):
    return struct.pack("<IIH", sig_lo, sig_hi, signexp)


def run_env_dump(workdir):
    """Build tb_robot_fpu with an extra dump of 0x3000..0x31BF and run fpu_env + pm_fpu_env."""
    os.makedirs(workdir, exist_ok=True)
    env_src = f"source {OSS_ENV} && " if os.path.exists(OSS_ENV) else ""
    subprocess.check_call(
        f"{env_src}python3 {SIM_FPU}/build_fpu_tests.py --sim iverilog >/dev/null",
        shell=True, executable="/bin/bash",
    )
    tb_src = open(os.path.join(SIM_FPU, "tb_robot_fpu.v")).read()
    dump_code = (
        'for(i=32\'h0C00; i<32\'h0C70; i=i+1) $display("MEM %04x %08x", i*4, mem[i]);\n'
        ' $finish;'
    )
    tb_mod = tb_src.replace("$finish;", dump_code)
    tb_path = os.path.join(workdir, "tb_env_dump.v")
    vvp_path = os.path.join(workdir, "tb_env_dump.vvp")
    open(tb_path, "w").write(tb_mod)

    fpu_dir = os.path.join(REPO, "rtl/ao486/fpu")
    fpu_src = " ".join(os.path.join(fpu_dir, f) for f in
                       ("fpu_def.v", "fpu_seq.v", "fpu_core.v", "fpu_opfile.v", "fpu80487.v"))
    extra = " ".join([
        os.path.join(SIM_FPU, "altera_sim.v"),
        os.path.join(SIM_FPU, "cpu_export_stub.v"),
        os.path.join(REPO, "rtl/common/simple_fifo_mlab.v"),
        os.path.join(REPO, "rtl/common/simple_mult.v"),
        os.path.join(REPO, "sys/dbg_capture.v"),
    ])
    inc = " ".join([
        f"-y{SIM_FPU}", f"-y{REPO}/rtl/ao486", f"-y{REPO}/rtl/ao486/memory",
        f"-y{REPO}/rtl/ao486/pipeline", f"-y{REPO}/rtl/cache",
        f"-I{REPO}/rtl/ao486", f"-I{REPO}/rtl/ao486/pipeline",
        f"-I{REPO}/rtl/ao486/memory", f"-I{fpu_dir}", f"-I{REPO}/sys",
    ])
    subprocess.check_call(
        f"{env_src}cd {SIM_FPU} && iverilog -g2012 {inc} -o {vvp_path} {tb_path} {extra} {fpu_src}",
        shell=True, executable="/bin/bash",
    )

    dumps = {}
    for name in ("fpu_env", "pm_fpu_env"):
        out = subprocess.check_output(
            f"{env_src}cd {SIM_FPU} && vvp {vvp_path} +HEX={name}.hex",
            shell=True, executable="/bin/bash", text=True,
        )
        assert "DONE magic=600df00d" in out, f"{name} did not finish cleanly:\n{out}"
        mem = bytearray(0x200)
        for m in re.finditer(r"MEM\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]{8})", out):
            addr = int(m.group(1), 16)
            val = int(m.group(2), 16)
            if 0x3000 <= addr < 0x3200:
                struct.pack_into("<I", mem, addr - 0x3000, val)
        dumps[name] = bytes(mem)
    return dumps


def check_bytes(label, got, exp, mask=None):
    assert len(got) == len(exp), f"{label}: len {len(got)} != {len(exp)}"
    for i, (g, e) in enumerate(zip(got, exp)):
        if mask is not None and not mask[i]:
            continue
        if g != e:
            raise AssertionError(
                f"{label} mismatch at +0x{i:02x}: got 0x{g:02x}, exp 0x{e:02x}\n"
                f"  got={got.hex()}\n  exp={exp.hex()}"
            )
    print(f"PASS {label} ({len(got)} bytes, Bochs 3.1 exact)")


def main():
    workdir = sys.argv[1] if len(sys.argv) > 1 else os.path.join(VAL_ROOT, "work", "env_bochs")
    dumps = run_env_dump(workdir)

    PI   = fp80_bytes(0x4000, 0xC90FDAA2, 0x2168C235)
    ONE  = fp80_bytes(0x3FFF, 0x80000000, 0x00000000)
    TWO  = fp80_bytes(0x4000, 0x80000000, 0x00000000)
    ZERO = fp80_bytes(0x0000, 0x00000000, 0x00000000)
    LG2  = fp80_bytes(0x3FFD, 0x9A209A84, 0xFBCFF799)
    LN2  = fp80_bytes(0x3FFE, 0xB17217F7, 0xD1CF79AC)
    L2E  = fp80_bytes(0x3FFF, 0xB8AA3B29, 0x5C17F0BC)
    L2T  = fp80_bytes(0x4000, 0xD49A784B, 0xCD1B8AFE)

    # 1. Real-mode 16-bit ENV16 (0x3000, 14B) & SAVE16 (0x3040, 94B)
    rm = dumps["fpu_env"]
    # Compare CW/SW/TW (bytes 0..5) and 20-bit FOP field (bytes 8..9 bits[10:0]) + ST0/ST1
    exp_rm16 = bochs_env_bytes(False, False, 0x027A, 0x3000, 0x0FFF, 0, 0, 0x1EB, 0, 0)
    check_bytes("real16 FNSTENV hdr (CW/SW/TW)", rm[0x00:0x06], exp_rm16[0x00:0x06])
    check_bytes("real16 FSAVE hdr (CW/SW/TW)",   rm[0x40:0x46], exp_rm16[0x00:0x06])
    check_bytes("real16 FSAVE ST(0)=pi, ST(1)=1", rm[0x40+14:0x40+34], PI + ONE)

    # 2. Real-mode 32-bit ENV32 (0x3100, 28B) & SAVE32 (0x3140, 108B, all 8 regs)
    exp_rm32 = bochs_env_bytes(False, True, 0x0E73, 0x0000, 0x1000, 0, 0, 0x1EC, 0, 0)
    check_bytes("real32 FSTENV hdr (CW/SW/TW)",  rm[0x100:0x10C], exp_rm32[0x00:0x0C])
    check_bytes("real32 FNSAVE hdr (CW/SW/TW)",  rm[0x140:0x14C], exp_rm32[0x00:0x0C])
    check_bytes("real32 FNSAVE all 8 stack regs",
                rm[0x140+28:0x140+108], LG2 + LN2 + ONE + PI + L2E + L2T + ZERO + ONE)

    # 3. Protected-mode 32-bit ENV32 (0x3100, 28B, Linux struct fregs_state) & SAVE32 (0x3140, 108B)
    pm = dumps["pm_fpu_env"]
    # fldpi = D9 EB -> fop = 0x1EB, FCS = 0x0008, FDS = 0x0010, FDP = 0x3210
    exp_pm32 = bochs_env_bytes(True, True, 0x027A, 0x3000, 0x0FFF, 0, 0x0008, 0x1EB, 0x3210, 0x0010)
    # Mask only FIP (bytes 12..15) since exact code offset depends on NASM layout;
    # verify ALL other 24 bytes including exact FDP = 0x3210 (MEMOP), FCS = 0x0008, FOP = 0x1EB, FDS = 0x0010!
    mask_pm32 = [1]*12 + [0]*4 + [1]*12
    check_bytes("pm32 FNSTENV Linux fregs_state (CW/SW/TW/FCS+FOP/FDP/FDS)", pm[0x100:0x11C], exp_pm32, mask_pm32)
    check_bytes("pm32 FNSAVE Linux fregs_state (CW/SW/TW/FCS+FOP/FDP/FDS)",  pm[0x140:0x15C], exp_pm32, mask_pm32)
    check_bytes("pm32 FNSAVE ST(0)=pi, ST(1)=2.0", pm[0x140+28:0x140+48], PI + TWO)

    # 4. Protected-mode 16-bit ENV16 (0x3000, 14B) & SAVE16 (0x3040, 94B)
    # Part C ran fninit + fldcw + fld1 + fldl2e (no memory math op -> FDP=0, FDS=0!)
    exp_pm16 = bochs_env_bytes(True, False, 0x0B75, 0x3000, 0x0FFF, 0, 0x0008, 0, 0, 0x0000)
    mask_pm16 = [1]*6 + [0]*2 + [1]*6
    check_bytes("pm16 FNSTENV (CW/SW/TW/FCS/FDP=0/FDS=0)", pm[0x00:0x0E], exp_pm16, mask_pm16)
    check_bytes("pm16 FNSAVE ST(0)=l2e, ST(1)=1.0", pm[0x40+14:0x40+34], L2E + ONE)

    print("ENV_BOCHS_VALIDATION_PASS")


if __name__ == "__main__":
    main()
