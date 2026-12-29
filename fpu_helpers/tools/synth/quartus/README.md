# Standalone 80487 on Cyclone V with Quartus Prime (measurement flow)

The Altera counterpart of the Vivado protocol of `FPU_LUT_reduction.md` 48.5: the
standalone `fpu80487`, out of context, on the MiSTer device, with the core's synthesis and
fitter settings and the 90 MHz core clock; plus the whole-core fit and the functional
simulation of the fitted netlist.  Numbers and conclusions: `FPU_notes.md`, sections
"2026-12-27 - Cyclone V (Quartus Prime Lite 20.1)" and "2026-12-27 (later) - ...".

```bash
export PATH=<quartus>/bin:$PATH
cd validation/fpu/tools/synth/quartus
./run_quartus.sh base 1             # variant, seed (default 2; ao486.qsf uses 1), port delay (default 0 ns)
FPU_QUARTUS_STEPS=map ./run_quartus.sh base     # inference check only (about 40 s)
./run_quartus.sh base_half 1        # the FPU on clk / 2 through fpu_clk_div.v
./run_quartus.sh area_nodsp 1       # multiplier in logic (for the netlist simulation, below)
python3 path_classes.py /tmp/opencode/qfpu/base_half-s1-io0.0     # worst paths by register class
./core_fit.sh ../../../../../rtl/ao486/fpu core 1 16   # the whole core (~30 min): the FPU path
                                                     # classes (fpu_paths.tcl) AND the timing
                                                     # constraints validation of the 80487 clock
                                                     # domain (check_fpu_constraints.sh)
./netsim.sh /tmp/opencode/qfpu/area_nodsp-s1-io0.0 fpu80487   # functional simulation of the fitted netlist
```

The timing constraints validation (2026-12-28) runs on every whole-core fit and on any
fitted database on its own:

```bash
./check_fpu_constraints.sh /tmp/opencode/core_<tag> [ao486]   # about 15 s
FPU_EDA=1 ./check_fpu_constraints.sh /tmp/opencode/core_<tag>  # + the atom of the clock control
                                                             #   block in the fitted netlist (quartus_eda, ~3 min)
```

It checks what the fitter was really given and built: the generated clock on the clock
control block's output node; the registers of the domain (every one on `fpu_clk`, nothing
else, every `fpu_link.v` register classified); the exceptions in force on each path class
(two cycles / 21.111 ns for the domain and the CPU -> FPU payload, single cycle for the
capture registers and for FPU -> CPU); the false paths into the divider and from the OSD
register; the transfers not cut; no unconstrained path; hold; pulse width - and the slack
of every class at 90 MHz (clk / 2) and, by a second pass that re-times the same fit at
21.111 ns, at 47.4 MHz on the full clock.  `check_fpu_constraints.rpt` lists one
PASS / FAIL / WARN line per check; the script exits non-zero on a FAIL.  A constraint of
`ao486.sdc` that TimeQuest ignored is a failure of the check (that is how the FPU domain
was unconstrained in the 2026-12-28 build).  Results and the defects it found:
`FPU_notes.md`, "2026-12-28 (later)".

| file | role |
| --- | --- |
| `fpu.qsf.in`, `fpu.sdc.in`, `fpu.qpf` | project templates: the five FPU sources referenced in place, the core's settings, 90 MHz on a real clock pin (PIN_V11), virtual pins for the other ports, `ALTERA_RESERVED_QUARTUS` defined; `PARALLEL_SYNTHESIS OFF` (parallel synthesis loses the registered output of the control store: 11,000 ALUTs instead of 5,300, measured); minimum input delay 5 ns = the clock-network latency the FPU's registers see (the CPU-side registers launch on the same network) |
| `run_quartus.sh` | renders the templates into `${FPU_QUARTUS_WORK:-/tmp/opencode/qfpu}/<variant>[@<scratch>]-s<seed>-io<delay>`, runs map / fit / sta / `report_paths.tcl`, prints `summarize.py`; `FPU_RTL_DIR` points it at a scratch copy of the RTL (own work directory), `FPU_QUARTUS_STEPS` limits the steps |
| `settings/<variant>.qsf` | appended directives: `base` (none = the core's git HEAD settings), `area` (synthesis for area, no duplication / retiming - measured, not kept), `half` / `base_half` / `area_half` (measurement top `fpu80487_half.v`: `fpu_clk_div` + `fpu80487`, the FPU-internal paths at two core cycles as in ao486.sdc), `nodup`, `nolcell` (`AUTO_LCELL_INSERTION OFF`), `pll` (measurement top `fpu80487_pll.v`: ALTPLL + ALTCLKCTRL in front of the FPU), `area_nodsp` (`AUTO_DSP_RECOGNITION OFF`: the multiplier in logic, for the netlist simulation) |
| `summarize.py` | ALUTs / registers / memory / DSP / ALMs and the slacks of every clock |
| `path_classes.py` | the 300 worst setup paths grouped by start and end register class |
| `report_paths.tcl` | `quartus_sta -t report_paths.tcl <project> [revision]`: worst setup / hold paths in detail |
| `clkmap.py` | clock arrival at every control-store block (launch vs latch): the M10K clock-to-out is 2.5 ns, not 1 ns |
| `fpu80487_half.v`, `fpu80487_pll.v` | the measurement tops of the half clock and of the PLL-driven FPU clock |
| `core_fit.sh` | the whole core (ao486 + 80487) from a copy of the project in `/tmp/opencode/core_<tag>` with a scratch copy of the FPU RTL: `HEADDIR=1` the git HEAD directive set, `NOLCELL=1` adds AUTO_LCELL_INSERTION OFF (a no-op on the whole core: identical post-synthesis netlist, measured 2026-12-28), `SEED`, `JOBS` (the fitter result depends on the processor count too); prints the FPU path classes (`fpu_paths.tcl`) and runs the timing constraints validation (`check_fpu_constraints.sh`) |
| `check_fpu_constraints.tcl`, `check_fpu_constraints.sh` | timing constraints validation of the 80487 clock domain on a fitted database (quartus_sta): every `fpu_clk` constraint as applied, and every path class at 90 MHz (clk / 2) and at 47.4 MHz (full clock, second pass at 21.111 ns); the shell wrapper adds the STA log (ignored constraints), the fitter report (clock control block) and optionally the atom in the fitted netlist (`FPU_EDA=1`) |
| `netsim.sh`, `stubgen.py`, `lnsim/` | functional simulation of a fitted netlist with iverilog: `quartus_eda` netlist + the Quartus atom library (`lnsim_trim.sv`: the memory / MLAB models extracted from `altera_lnsim.sv`, which iverilog cannot parse as a whole; `models.v`: behavioural `cyclonev_clkena` / `clk_phase_select`; `stubgen.py`: stubs of the encrypted atom models).  **The MAC model is encrypted** - a netlist with DSP blocks simulates `prod` as X (the first use of a stale product hangs the microcode): use the `area_nodsp` build for the netlist gate.  Run from `<workdir>/netsim`: `vvp net.vvp +VECTORS=<stimulus>` |
| `fpu_half_clock.xdc` | the Vivado counterpart of the half-clock block of `ao486.sdc` |
| `compact2.py`, `pin_fpu.py` | placement experiments ("poor man's LogicLock": LAB location assignments): negative, kept as the record |

Everything here is Altera-only or plain Tcl/Python; the RTL attributes of both
platforms live in `rtl/ao486/fpu/fpu_def.v` and `rtl/ao486/fpu_clk_div.v`.
