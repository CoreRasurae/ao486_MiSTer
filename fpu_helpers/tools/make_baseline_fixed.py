#!/usr/bin/env python3
"""Build the differential reference from the pristine pre-v2 RTL.

  tools/make_baseline_fixed.py < pristine_rtl_dir > <out_dir>

Applies exactly the three defects of FPU_LUT_reduction.md section 46.4 that
make the pre-v2 RTL usable as a reference for TOP != 0 flows and for the
transcendental rounding rules:

  1. request-frame stack slot indices computed in 3 bits (img_st[slot_idx],
     case (rslot_idx)) instead of the non-wrapping 4-bit expressions;
  2. the shared rounder ignores CW.PC for transcendental results;
  3. single-operand transcendentals do not propagate a NaN from ST(1).

Nothing else is modified.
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
    if os.path.exists(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    for junk in (".Xil", ".hbs", "tools"):
        p = os.path.join(dst, junk)
        if os.path.exists(p):
            shutil.rmtree(p)
    top = os.path.join(dst, "fpu80487.v")
    # 1. stack slot indices
    rep(top, "default: req_wdata <= { 48'd0, img_st[beat[2:0] - 4'd2] };",
             "default: req_wdata <= { 48'd0, img_st[slot_idx] };")
    rep(top, "case (rbeat[2:0] - 4'd2)", "case (rslot_idx)")
    rep(top, "    wire [2:0] wslot_idx = wbeat[2:0] - 3'd2;",
             "    wire [2:0] wslot_idx = wbeat[2:0] - 3'd2;\n"
             "    // request-frame stack slot: 3-bit wrap, never computed inside a case\n"
             "    wire [2:0] rslot_idx = rbeat[2:0] - 3'd2;")
    # 2. transcendental rounding ignores CW.PC (rounder reads cw in every state)
    rep(top, "    reg rnd_is_alu;\n"
             "    wire rnd_any = alu_round_start | round2_start | tr_rnd_start;\n"
             "    always @(posedge fpu_clk_c) begin\n"
             "        if (rst_n == 1'b0) rnd_is_alu <= 1'b1;\n"
             "        else if (rnd_any) rnd_is_alu <= alu_round_start;\n"
             "    end",
             "    reg rnd_is_alu;\n"
             "    wire rnd_any = alu_round_start | round2_start | tr_rnd_start;\n"
             "    always @(posedge fpu_clk_c) begin\n"
             "        if (rst_n == 1'b0) rnd_is_alu <= 1'b1;\n"
             "        else if (rnd_any) rnd_is_alu <= alu_round_start;\n"
             "    end\n"
             "    reg rnd_is_tr;\n"
             "    always @(posedge fpu_clk_c) begin\n"
             "        if (rst_n == 1'b0) rnd_is_tr <= 1'b0;\n"
             "        else if (rnd_any) rnd_is_tr <= tr_rnd_start;\n"
             "    end\n"
             "    wire rnd_tr_now = rnd_any ? tr_rnd_start : rnd_is_tr;")
    rep(top, "        .start (rnd_any), .cw (cw),",
             "        .start (rnd_any),\n"
             "        // Bochs f128_to_extF80 rounds to 64 bits: PC does not apply\n"
             "        .cw (rnd_tr_now ? {cw[15:10], 2'b11, cw[7:0]} : cw),")
    # 3. single-operand transcendentals ignore ST(1)
    tr = os.path.join(dst, "fpu_trans.v")
    rep(tr, "    reg [3:0]  op_r;\n",
            "    reg [3:0]  op_r;\n"
            "    // FYL2X/FYL2XP1/FPATAN use ST(1); the others are single-operand\n"
            "    wire two_operand = (op_r == T_FYL2X) || (op_r == T_FYL2XP1) || (op_r == T_FPATAN);\n")
    rep(tr, "                    if (a_nan || b_nan) begin\n"
            "                        r1 <= a_snan ? a_quiet : b_snan ? b_quiet :\n"
            "                              a_nan ? a : b;",
            "                    if (a_nan || (b_nan && two_operand)) begin\n"
            "                        r1 <= a_snan ? a_quiet : b_snan ? b_quiet :\n"
            "                              a_nan ? a : b;")
    rep(tr, "                        f_ie <= a_snan | b_snan; state <= S_DONE;",
            "                        f_ie <= a_snan | (b_snan & two_operand); state <= S_DONE;")
    print("baseline_fixed written to", dst)


if __name__ == "__main__":
    main()
