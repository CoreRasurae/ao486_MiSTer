# Post-synthesis functional simulation (`make netsim`)

The Robot suite proves the RTL *text*.  This gate proves the netlist: `ao486` is
synthesised out of context (same file list as `CoreTCL/scripts/add_ao486_sources.tcl`,
part `xczu3eg-sfvc784-1-e`), Vivado writes the functional netlist
(`write_verilog -mode funcsim`), and the same test images run on it with xsim.

What it catches that iverilog / xsim RTL cannot: a construct that synthesises to
something else than it simulates (latches, `casex` with don't-cares, ranges,
out-of-range selects), and an empty `$readmemh` ROM (a `.hex` file that synthesis
did not find leaves the control store at zero while RTL simulation is perfect).
It does not model timing - that is what the Vivado timing reports are for.

```
make netsim                  # synth (1.5 min) + build + run every image
make netsim t=fpu_bios_detect # one image on an existing snapshot
```

or directly, from `sim/fpu/` with Vivado on PATH:

```
python3 netsim/netsim.py synth
python3 netsim/netsim.py build
python3 netsim/netsim.py run fpu_bios_detect fpu_sx_bios_detect
```

Results are compared with the `EXPECT` table of `robot_fpu_runner.py`; the exit code
is 0 only when every image passes.  Each image runs in its own directory under
`netsim/out/run_<test>/` (xsim keeps its invocation state in the working directory,
so parallel runs in one directory would all execute the same image).  About 7 minutes
for the images in parallel on a 64-thread machine (`fpu_irq` gets `--testplusarg IRQRAIN` and
the longer `CYCLES` budget, the "80487 on clk / 2" cases `--testplusarg FPUHALF`, exactly as the
Robot runner passes them).

The Quartus counterpart of this gate is `validation/fpu/tools/synth/quartus/netsim.sh`
(iverilog on the `quartus_eda` netlist and the Quartus atom library; the multiplier in
logic, because the MAC model is encrypted - see the README there).

The testbench for the netlist, `netsim/out/tb_net.v`, is derived from
`tb_robot_fpu.v` at build time (hierarchical references removed, finishes 50 cycles
after the test writes its MAGIC word), so it cannot drift from the real one.
`make clean` removes `netsim/out/`.
