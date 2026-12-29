#!/usr/bin/env python3
"""Build the differential oracle of FPU_LUT_reduction.md 49.6 (D23) from the
pre-v2 reference: the multiply raises DE for a denormal source operand.

  tools/make_baseline_fixed.py < pristine_rtl_dir > /work/fpuwork/baseline_fixed
  tools/make_oracle_de.py /work/fpuwork/baseline_fixed /work/fpuwork/baseline_fixed_de

Applies exactly one change to the reference of `make_baseline_fixed.py`
(the pre-v2 RTL + its three fixes): the FMUL family (reg field 1 of the D8 /
DC / DE arithmetic decode, memory forms included) raises the
denormal-operand exception when a source operand has exponent field 0 and a
non-zero significand (pseudo-denormals included; a denormal m32 / m64
encoding for the memory forms) when the operation reaches its operand
stage - neither operand NaN or infinite, so a NaN or infinity result raises
no DE while zero x denormal does.  This is the operand-exception model of
the Bochs x87 softfloat (extF80_mul.cc), the golden model of the
transcendentals.  The pre-v2 top level carried the exception bit nowhere
(its denormal flags were never set).  Nothing else is modified; the
reference traces are then regenerated with tools/run_trace.sh into
/work/fpuwork/tr_base_de.
"""
import os
import shutil
import sys


def rep(path, old, new, count=1):
    s = open(path).read()
    if s.count(old) != count:
        sys.exit("%s: expected %d occurrence(s) of %r, found %d" % (path, count, old[:50], s.count(old)))
    open(path, "w").write(s.replace(old, new))


def main():
    src, dst = sys.argv[1], sys.argv[2]
    if os.path.abspath(src) == os.path.abspath(dst):
        sys.exit("source and destination must differ")
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    for root, dirs, files in os.walk(dst):
        for d in list(dirs):
            if d.startswith("."):
                shutil.rmtree(os.path.join(root, d))
    p = os.path.join(dst, "fpu80487.v")
    rep(p, "    reg        d_ie;\n",
        "    reg        d_ie;\n    reg        d_de;              // DE of the FMUL family: denormal source operand (oracle patch, D23)\n")
    rep(p, "    // Special Operand A Zero: alu_a has zero exponent and zero significand\n"
           "    wire sp_a_zer  = (alu_a[78:64] == 0) && (alu_a[63:0] == 0);\n",
        "    // Special Operand A Zero: alu_a has zero exponent and zero significand\n"
        "    wire sp_a_zer  = (alu_a[78:64] == 0) && (alu_a[63:0] == 0);\n"
        "    // Oracle patch (80487 behaviour, FPU_LUT_reduction.md D23): a denormal source\n"
        "    // operand = exponent field 0 with a non-zero significand (pseudo-denormals\n"
        "    // included); for the m32 / m64 memory forms ST(0) or a denormal encoding of\n"
        "    // the memory operand.  Invalid (sNaN, inf x 0, 0 x inf) takes precedence.\n"
        "    wire den_a = (alu_a[78:64] == 0) && (alu_a[63:0] != 0);\n"
        "    wire den_b = (alu_b[78:64] == 0) && (alu_b[63:0] != 0);\n"
        "    wire den_st0 = (st0_v[78:64] == 0) && (st0_v[63:0] != 0);\n"
        "    wire m32_den_o = (mem_r[30:23] == 8'd0) && (mem_r[22:0] != 23'd0);      // denormal m32real encoding\n"
        "    wire m64_den_o = (mem_r[62:52] == 11'd0) && (mem_r[51:0] != 52'd0);    // denormal m64real encoding\n")
    rep(p, "    wire [79:0] sp_inf_res = { alu_a[79] ^ alu_b[79], 15'h7FFF,\n"
           "                               64'h8000000000000000 };\n",
        "    wire [79:0] sp_inf_res = { alu_a[79] ^ alu_b[79], 15'h7FFF,\n"
        "                               64'h8000000000000000 };\n"
        "    wire mul_den = (q_fop[7:6] == 2'b11) ? (den_a || den_b) :\n"
        "                   (den_st0 || ((q_fop[10:8] == 3'd0) && m32_den_o) || ((q_fop[10:8] == 3'd4) && m64_den_o));\n"
        "    wire mul_finite = !sp_nan && !sp_a_inf && !sp_b_inf;      // the operand stage is reached\n")
    rep(p, "        d_nsteps = 3'd1; d_state = 1'b0; d_res = 80'd0; d_ie = 1'b0;\n",
        "        d_nsteps = 3'd1; d_state = 1'b0; d_res = 80'd0; d_ie = 1'b0; d_de = 1'b0;\n")
    rep(p, "                    if (d_eng == 3'd2) begin\n"
           "                        // the engine runs at the step before the round2:\n",
        "                    if (d_eng == 3'd2) begin\n"
        "                        // oracle patch (D23): DE for a denormal source operand of the\n"
        "                        // multiply when no operand is NaN or infinite (Bochs model)\n"
        "                        if (d_md_op == 2'd0)\n"
        "                            d_de = mul_den && mul_finite;\n"
        "                        // the engine runs at the step before the round2:\n")
    rep(p, "                    fl_ie    <= fl_ie | d_ie;\n",
        "                    fl_ie    <= fl_ie | d_ie;\n"
        "                    fl_de    <= fl_de | d_de;     // oracle patch (FMUL family only)\n")
    print("oracle written to", dst)


if __name__ == "__main__":
    main()
