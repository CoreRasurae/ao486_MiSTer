#!/bin/bash
# netsim.sh <quartus work dir> <top module> : functional simulation of the fitted Quartus netlist
#   (device atom models) with the standalone validation testbench.  Builds <workdir>/netsim/net.vvp.
#   Run vectors:   cd <workdir>/netsim && vvp net.vvp +VECTORS=<abs path> [other plusargs]
#   (from the netsim dir: the .vo references db/*.mif through ../db).
W="$1"; TOP="$2"
S=${QUARTUS_ROOTDIR:-/tmp/opencode/qshadow/quartus}/eda/sim_lib; L=$(dirname "$(readlink -f "$0")")/lnsim
[ -d /tmp/opencode/qbin ] && export PATH=/tmp/opencode/qbin:$PATH   # this sandbox runs Quartus through a loader wrapper
cd "$W" || exit 1
if [ ! -f sim_iv/fpu.vo ] || [ sim_iv/fpu.vo -ot output_files/fpu.fit.rpt ] || [ ! -s sim_iv/fpu.vo ]; then
    rm -rf sim_iv; quartus_eda --simulation --tool=modelsim --format=verilog --write_settings_files=off --output_directory=sim_iv fpu > eda.log 2>&1 || { grep "^Error" eda.log; exit 1; }
fi
mkdir -p netsim && cd netsim
H=/project/ao486_MiSTer/validation/fpu/harness
cat > wrap.v << 'EOF'
// wrapper: the fitted netlist <TOP> behind the port contract of fpu80487 (as in fpu80487_half.v)
module fpu80487(input clk, rst_n, fpu_enable, cmd_start, input [10:0] cmd_fop, input [79:0] cmd_operand,
                input [31:0] cmd_ip, cmd_dp, output busy, done, output [79:0] result, output [15:0] status_word,
                control_word, tag_word, output [10:0] fop_code, output [31:0] last_ip, last_dp, output irq,
                input [3:0] aux_addr, input aux_wr, input [79:0] aux_wdata, output [79:0] aux_rdata);
`ifdef TOP_HAS_HALF
    @TOP@ u(.clk(clk), .rst_n(rst_n), .half(1'b0), .fpu_enable(fpu_enable), .cmd_start(cmd_start), .cmd_fop(cmd_fop),
`else
    @TOP@ u(.clk(clk), .rst_n(rst_n), .fpu_enable(fpu_enable), .cmd_start(cmd_start), .cmd_fop(cmd_fop),
`endif
        .cmd_operand(cmd_operand), .cmd_ip(cmd_ip), .cmd_dp(cmd_dp), .busy(busy), .done(done), .result(result),
        .status_word(status_word), .control_word(control_word), .tag_word(tag_word), .fop_code(fop_code), .last_ip(last_ip),
        .last_dp(last_dp), .irq(irq), .aux_addr(aux_addr), .aux_wr(aux_wr), .aux_wdata(aux_wdata), .aux_rdata(aux_rdata));
endmodule
EOF
sed -i "s/@TOP@/$TOP/g" wrap.v
cp $H/tb_fpu80487.v .
DEFS=""; [[ "$TOP" == *half* ]] && DEFS="-DTOP_HAS_HALF"
WRAP=wrap.v; [ "$TOP" = fpu80487 ] && WRAP=""   # the plain top needs no wrapper
# stubs of the encrypted primitives (referenced by cyclonev_atoms.v, not needed functionally)
iverilog -g2012 -o /dev/null -I$S $S/cyclonev_atoms.v $S/altera_primitives.v $S/220model.v $L/lnsim_trim.sv ../sim_iv/fpu.vo $WRAP tb_fpu80487.v $DEFS > probe.log 2>&1; grep "referenced" probe.log | sed 's/^\s*//; s/ referenced.*//' > missing.txt
python3 $(dirname "$(readlink -f "$0")")/stubgen.py missing.txt stubs.v cyclonev_clkena_encrypted cyclonev_clk_phase_select_encrypted
iverilog -g2012 -o net.vvp -I$S $S/cyclonev_atoms.v $S/altera_primitives.v $S/220model.v $L/lnsim_trim.sv $L/models.v stubs.v ../sim_iv/fpu.vo $WRAP tb_fpu80487.v $DEFS > compile.log 2>&1   # (no pipe: head would SIGPIPE the compiler)
grep -i " error" compile.log | head -5
ls -la net.vvp | awk '{print "net.vvp", $5, "bytes"}'
