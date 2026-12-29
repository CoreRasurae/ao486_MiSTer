# FPU_LUT_reduction.md — detailed 80487 FPU area-reduction plan

Target: AMD/Xilinx `xczu3eg-sfvc784-1-e` — **70,560 CLB LUTs**, 141,120 FFs,
360 DSPs, 216 block-RAM tiles.

This document records, in detail:

1. what has already been done and the measured effect;
2. the exact current work in progress (the transcendental operand file);
3. what still has to be done, with concrete implementation steps;
4. the remaining area-reduction candidates and how to evaluate them;
5. the validation and cycle-budget rules that every change must pass.

The document deliberately separates **measured facts**, **current
unvalidated work**, and **open hypotheses**.  A failed experiment is
recorded as a lesson about that particular implementation; it is not
treated as proof that a broader idea is impossible.

---

## 46. Plan reset (2026-12-05): microcoded single-clock FPU ("v2")

This section supersedes sections 43-45.  Directives from the project owner:

* the **only** priority is LUT reduction (implementation effort is secondary);
* **microcode** is the preferred means (a compact shared datapath sequenced by
  a control store, z486-style, instead of per-operation hardware);
* ceiling: **<= 15,000 CLB LUTs with the Default synthesis directive** for the
  complete FPU (tightened from 19,000 on 2026-12-07).  It is the maximum
  allowed, not a goal - less is better.  No `AreaOptimized_high` for the
  metric (the final core may not be able to use it for timing); the
  AreaOptimized number is reported for comparison only;
* cycles: transcendental ops may take up to **4x** the 80487 reference
  (hard cap **8x**); non-transcendental ops up to **1.5x** the 80487 maximum.
  Clock *frequency* is not sacrificed (single-cycle paths stay short);
* numeric results: transcendentals bit-exact against the Bochs golden model,
  everything else TestFloat/exact-vector exact (unchanged).

Owner's amendments of 2026-12-07 (after step 5 was first measured):

* the **cycle gate is relaxed**: a command may take up to **35 cycles**
  (the 1.5x table of section 46.2 stays as the target, 35 is the accepted
  maximum); cycles are spent on only when the LUT cost is small - LUT
  saving remains the first priority, and a cycle reduction that costs no
  LUTs is taken;
* **the owner is asked before a phase is started**: at the end of a
  bring-up phase (a completed opcode group with all gates run and the
  log written) the work stops and the next phase is agreed first;
* decisions taken at the step-5 boundary (49.6): the dispatch mode
  `FX_MODE` IMM[4] stays (the alternative is kept, 50.8); **DE is raised
  like the hardware** (D23) - for FMUL now, FDIV / FSQRT with step 6;
* wanted next, at a time of the owner's choosing: the **LUT trims** of
  50.6 and the **unsupported-encoding fix** (unnormals -> IE like the
  golden model, 50.9).

### 46.1 Measured baseline (both synthesis modes, standalone `fpu80487`)

| mode | CLB LUTs | FFs | DSP | BRAM |
|---|---:|---:|---:|---:|
| Default, `-flatten_hierarchy none` | 32,368 | 11,228 | 16 | 16.5 |
| `AreaOptimized_high`, `-flatten_hierarchy full` | 30,201 | 10,770 | 16 | 16.5 |

Per-block attribution (non-flattened run, `report_utilization -hierarchical`):

| block | LUTs | note |
|---|---:|---|
| `fpu80487` top local | 8,616 | 3,044 = 8 replicated stack write muxes, ~1,480 = CDC frame plumbing (`img_st`, `resp_ram`, `req_wdata`, `result_r`), 314 tag-word write logic, ~1,900 operand mux cones, ~550 FSCALE/FRNDINT/FXTRACT barrels |
| `u_malu` (`fpu_micro_alu`) | 12,963 | 3,335 = 257-bit barrel shifter; rest = f128 frame cones, extadd/extnorm FSM, five serial div/red/sqrt/prem loops, micro-ALU |
| `u_trans` (`fpu_trans`) | 5,975 | twelve 128-bit named registers + 13 x 32-bit exponents + opfile write muxes |
| `u_cvt` | 2,391 | three 64-bit variable shifters + masks |
| `u_alu` | 1,239 | classify/specials/FPREM glue |
| `u_round` | 773 | shared rounder |
| `u_cmp`, `u_shared_mul64`, FIFO | 436 | |

Why earlier iterations stalled: the area is dominated by (a) wide
combinational muxing around wide registers (stack, frame, named trans
registers), (b) four *separate* barrel shifters and five serial arithmetic
loops, (c) control plane glue.  Sharing units one at a time does not remove
those cones; only changing the *organisation* does.

### 46.2 Cycle references and budgets

Transcendentals (reference = the values used in section 10.7):

| op | 80487 ref | 4x target | 8x cap |
|---|---:|---:|---:|
| F2XM1 | 195 | 780 | 1,560 |
| FSIN / FCOS | 342 | 1,368 | 2,736 |
| FSINCOS | 347 | 1,388 | 2,776 |
| FPTAN | 477 | 1,908 | 3,816 |
| FPATAN | 485 | 1,940 | 3,880 |
| FYL2X | 349 | 1,396 | 2,792 |
| FYL2XP1 | 359 | 1,436 | 2,872 |

Non-transcendental, 1.5x of the 80486/80487 maximum
(`references/intel_book.md` Table 14-9, "80486/7" column); a few 387-era
values are quoted where the book has no 486 number.  Cycle counts are
measured by the testbench from `cmd_start` to `done`.

| op | 80487 max | 1.5x budget | op | 80487 max | 1.5x budget |
|---|---:|---:|---|---:|---:|
| FADD/FSUB (all forms) | 20 | 30 | FDIV (all forms) | 73 | 110 |
| FMUL (all forms) | 16 | 24 | FSQRT | 87 | 131 |
| FPREM / FPREM1 | 138 / 167 | 207 / 251 | FRNDINT | 30 | 45 |
| FSCALE | 32 | 48 | FXTRACT | 32 | 48 |
| FLD reg / m32 / m64 / m80 | 4 / 3 / 3 / 6 | 6 / 4 / 4 / 9 | FST(P) reg / m32 / m64 / m80 | 3 / 8 / 8 / 6 | 4 / 12 / 12 / 9 |
| FILD m16/m32/m64 | 16 / 12 / 18 | 24 / 18 / 27 | FIST(P) | 34 | 51 |
| FBLD / FBSTP | 103 / 176 | 155 / 264 | FCOM/FCOMP/FCOMPP | 5 | 8 |
| FCHS / FABS | 6 / 3 | 9 / 4 | FXCH / FFREE / FNOP / FINCSTP | 3 | 4 |
| FLD const | 8 | 12 | FLDCW / FSTCW / FSTSW | 4 / 3 / 3 | 6 / 4 / 4 |
| FNCLEX / FNINIT | 7 / 17 | 10 / 26 | FIADD etc. (mem int) | 35 | 53 |

The old two-clock frame protocol cost ~22 cycles per command before any
arithmetic, which alone broke most of the right-hand column.

### 46.3 Clocking

The frozen port contract (`references/module_ports.md`) is **single clock**
(`clk`, "ao486 core clock (single clock domain)") with a free-running
combinational aux port.  The `fpu_clk` port and the ten-beat request/response
frame handshake (request FIFO, response RAM, clk-domain image, toggle
synchronisers) were an addition beyond the contract; the ao486 glue ties
`fpu_clk = clk` and will keep doing so.  v2 therefore runs on **one clock**,
keeps one copy of the architectural state, and has no CDC at all.  This
removes ~1,480 LUTs and ~22 cycles per command.  The `fpu_clk` port is dropped
from `fpu80487` and its tie-off removed from `rtl/ao486/pipeline/execute.v`.

### 46.4 Defects in the pre-v2 RTL exposed by the new tools

All of these are invisible to the stock vector sets (TOP = 0, physical
registers 0/1 only, CW = 0x037F, ~45 random vectors per transcendental).

1. **Physical stack registers 6/7 never reach the execution unit.**
   `img_st[beat[2:0] - 4'd2]` is evaluated in 4 bits, so request beats 8/9
   index `img_st[14]/[15]` (undefined).  Any TOP != 0 flow reads X/garbage and
   can hang the FPU (FPREM/FPREM1/FPATAN with ITOP = 7 never complete).
   Related Verilog trap: `case (rbeat[2:0] - 3'd2)` is sized to the case-item
   width by iverilog and does not wrap to 6; always compute such an index in
   an explicitly sized wire.
2. **Transcendental results honour CW.PC.**  Bochs (and real x87) round the
   f128 result to a full 64-bit significand using only RC
   (`f128_to_extF80` passes precision 80).  With PC = 53/24 bits the RTL
   truncated the low bits.
3. **Single-operand transcendentals look at ST(1).**  F2XM1/FSIN/FCOS/FSINCOS/
   FPTAN returned the ST(1) NaN whenever ST(1) held a NaN.
4. **The transcendentals are not Bochs-exact on broad stimulus.**  With 6,000
   in-domain vectors per op (TOP-relative operands, all RC/PC modes): F2XM1
   0 failures after fix 2, but FCOS 2,108 / FPATAN 2,544 / FPTAN 2,752 /
   FSIN 2,566 / FSINCOS 2,677 / FYL2X 280 / FYL2XP1 3,561 failures: the pi/2
   reduction is wrong for |x| >= 2^2, the no-reduction path has 1-ulp
   rounding-boundary errors (ties/double rounding), and several special
   encodings (unnormal NaN forms, denormal ST(1)) do not follow Bochs.
   v2 is validated on this larger stimulus, not on the 49-vector set.

A minimally patched copy of the pre-v2 RTL (fixes 1-3 only) lives at
`/work/fpuwork/baseline_fixed/` and is the **differential reference** for the
non-transcendental opcodes (where it is TestFloat/exact-vector clean).

### 46.5 Tools built for this work (kept in the repo: `rtl/fpu/tools/`)

| tool | purpose | how it works |
|---|---|---|
| `tools/tb_trace.v` | differential/trace testbench | drives the frozen port contract; places OPA/OPB at ST(0)/ST(1) of the vector's ITOP (so random TOP is a real test); after each vector prints `TRACE <line> <timeout> r0..r7 result sw cw tw fop ip dp irq` and `CYCLES <line> <n>`; aborts the file on a hang (`HANG`).  With `-DCHECK_X87` and `+GOLDEN=1` it also calls the Bochs VPI model on the 8 transcendentals + FPREM/FPREM1 and prints `GOLDFAIL` lines. |
| `tools/gen_stim.py` | stimulus generator | imports the skill's `fpu_test.py`; writes `stim_<OP>.hex` (every opcode, register forms i = 0..7, random TOP/CW, operand classes: normals across the exponent range, denormals, pseudo-denormals, unnormals, +-0/inf, q/sNaN, sparse mantissas), `stim_mem_d8/dc/da/de.hex` (memory-form arithmetic), `stim_allopcodes.hex` (all 2048 FOPs incl. reserved), and `trans_<OP>.hex` (6,000 golden-safe vectors per transcendental with exponent distributions aimed at every branch threshold: tiny/big paths, sqrt(2)/2, 3/4 and 1/4 atan ratios, pi/2-reduction boundaries, C2 range). |
| `tools/run_trace.sh` | parallel trace runner | `tools/run_trace.sh <dut_dir> <out_dir> <stim_dir> [jobs]`; compiles `tb_trace.v` with `<dut_dir>/*.v`, runs every stimulus file with `xargs -P` **from the DUT directory** (so `$readmemh` finds the hex images), writes `<out>/<stim>.trace`, lists hangs.  Full 296K-vector set: ~75 s on 24 jobs. |
| `tools/cmp_trace.py` | trace comparator | `tools/cmp_trace.py <base_out> <new_out> [--cycles] [--quiet] [--show N]`; TRACE lines must be identical per vector (whole architectural state); CYCLES compared only with `--cycles` (prints per-file totals and max ratio). |
| `tools/golden.sh` | golden-model gate | `tools/golden.sh <dut_dir> <stim_dir> <out_dir> [jobs] [glob]`; builds `tb_trace.v` with `-DCHECK_X87` and runs `vvp -m check_x87.vpi ... +GOLDEN=1`; reports `goldfail`/`hang` per file. |
| `tools/find_hangs.py` | hang isolator | repeatedly runs a file, records the first `HANG` vector, removes it, repeats; writes `<file>.hangs`. |
| `tools/lint.sh`, `tools/run_unit.sh` | lint and unit test | `lint.sh [dut_dir]`: Verilator `--lint-only -Wall` (unused-signal / file-name / var-hidden groups excluded) and iverilog elaboration on a scratch copy of the sources; `run_unit.sh`: `fpu_msb` encoder test (`tb_fpu_msb.v`) |
| `tools/regstat.py`, `tools/fdiff.py`, `tools/vdump.py` | trace analysis | own mismatches of a memory-form file per /digit (differences in other stack registers are cascades of earlier unimplemented opcodes); first differing vectors with their fields; the fields of a stimulus line |
| `tools/tb_dbg_uc.v`, `tools/dbg_uc.sh`, `tools/dbg_annotate.py` | microcode debugger | cycle-by-cycle trace of one vector with replay of the preceding vectors: microword address (annotated with the listing), branch fields, WRF registers, SF flags, ALU / shifter values, flags, capture registers, stack ports, converters, multiplier, iterative unit, stack / tag state (50.1) |
| `tools/run_regr.sh`, `tools/ops_v2.txt` | skill regression of the implemented opcodes | one `fpu_test.py` process per opcode of the list; prints PASS / FAIL counts and the vector total |
| `tools/tgroups.py`, `tools/tpath.py` | timing path classes and path detail | worst slack per source-group -> destination-group class with the endpoint count; the cells of a path (`timing_uniq.rpt` of the timing flow) |
| `tools/goldstat.py` | failure classifier | groups `GOLDFAIL` lines per op by operand exponent class and CW. |
| `tools/synth/fpu_files.tcl`, `tools/synth/synth_fpu.tcl`, `tools/synth/run.sh` | synthesis flow | `tools/synth/run.sh <tag> [directive] [flatten]` = standalone `synth_design -top fpu80487 -mode out_of_context` on xczu3eg, writes `util.rpt`, `hier.rpt` and a primitive census `cells.txt`; mirrors the CoreTCL source list. |
| `make_oracle_de.py` | differential oracle with DE (step 5) | `tools/make_oracle_de.py /work/fpuwork/baseline_fixed /work/fpuwork/baseline_fixed_de`: the reference of `make_baseline_fixed.py` + the DE patch of D23 for the multiply (nothing else); reference traces `tools/run_trace.sh /work/fpuwork/baseline_fixed_de /work/fpuwork/tr_base_de /work/fpuwork/stim 40` |
| `gen_spec.py`, `cmpclass.py`, `refmul.py` | special-operand sets (step 5) | `tools/gen_spec.py <stim_dir>` writes `spec_<OP>.hex` (every pair of NaN / infinity / zero / exponent-7FFF / denormal / unnormal / extreme values with ST(1) as the argument, plus the other forms); `tools/cmpclass.py <ref.trace> <new.trace> <stim>` groups the mismatches of two traces by opcode and operand class; `tools/refmul.py` is a Python model of the reference FMUL (an independent oracle; also checks FMUL traces) |
| `synth/census.py` | LUT attribution | `census.py <run> [level] [-t] [-r [n]]`: LUT / FF / CARRY8 / DSP / RAM per hierarchy level, primitive types per hierarchy (`-t`), and the logic LUTs by signal cone (`-r`: Vivado names a LUT after the net it drives; the synthesiser's suffixes are stripped) - the view that finds the big multiplexers (49.4) |
| `synth/synth_fpu_timed.tcl`, `synth/timing_fpu.tcl`, `synth/run_timing.sh` | timing gate | `run_timing.sh <tag> <period> [synth_directive] [jobs] [impl_directive]`: timing-driven synthesis (`synth_design -rtl`, clock, `synth_design` -> `synth.dcp`), then opt / place / phys_opt / route from that checkpoint; reports `timing_summary.rpt`, `timing_uniq.rpt` (worst path per endpoint pin, classified by `timing_classes.py`); prints WNS / WHS, routed LUTs and the warning counts (47.10) |
| `make_oracle_v3.py` | differential oracle v3 (49.8, 51.3) | `tools/make_oracle_v3.py /work/fpuwork/baseline_fixed /work/fpuwork/baseline_fixed_v3` = `make_oracle_de.py` + the 486-book operand rules A-I (unsupported encodings invalid, NaN / infinity m32 / m64 operands converted like FLD, DE per the compiled golden model, FXAM per the manual's Table 4-8, every memory addressing mode decoded, the denormal fact of a memory operand latched, the operand conversion exact at every PC, the opcode table of the 80387 manual). Reference traces `/work/fpuwork/tr_base_v3` (92 files) - **the differential reference** |
| `trdiff.py` | mismatch classifier | `tools/trdiff.py <ref.trace> <new.trace> <stim.hex> [n]`: groups the differing vectors of one file by opcode, operand class (norm / den / pden / UNN / UNS7 / SNaN / QNaN / inf / zero) and kind (flags, cc, result register, stack registers, tag, TOP) |
| `i387_table.py` | the opcode table of the Intel 80387 manual | `tools/i387_table.py [--skill-db] [--v2 <fpu_entry.v>] [--json out]`: parses Appendix A of `/work/fpuwork/intel_80387_PRM_1987.txt` into all 2048 FOPs (1620 instruction encodings, 428 reserved; the text dump has two typos in the binary fields - the byte *name* is the key) and compares it with the skill database and with v2's entry table (mis-decodes = reserved encodings that v2 runs) |
| `allgate.py` | all-opcodes gate | `tools/allgate.py <ref.trace> <new.trace> <stim.hex> [-v]` on the `+CLEAR=1` traces of `stim_allopcodes` (all 2048 FOPs): every differing vector is an implemented opcode (FAIL), a mis-decoded reserved encoding (FAIL), an unimplemented instruction (expected) or an oracle deviation on a reserved encoding; stops when the entry table was not understood (an empty table would pass vacuously - it did, once) |
| `run_cut.sh` | cut-out synthesis (step 6a) | `tools/synth/run_cut.sh <tag> <top> <period> <src.v>...`: synthesis + place and route of a cut-out of the core (the iterative-unit measurement, 51.4) |
| `ucensus.py` | datapath features the microcode uses | `tools/ucensus.py [<listing>]`: decodes every live word of the listing and counts a multiplexer input only in words that consume that multiplexer's output; per feature the inputs used and not used.  The first half of a trim decision - the second is whether an opcode still to be implemented needs the input (49.9) |
| `synth/sigattrib.tcl` | the LUT map by reachability | `tools/synth/sigattrib.tcl <flattened.dcp>`: every combinational cell belongs to each sink group (register group, memory, DSP, output port) it can reach; prints the biggest exact sink-set classes (the functional blocks) and per group the cells it reaches / reaches exclusively.  The checkpoint must be flattened (`-flatten_hierarchy full`); this is the exact map, the net-root census of `census.py -r` only names nets (49.9) |
| `cycmem.py` | memory-form cycles by operand class | `tools/cycmem.py <traces before> <traces after>`: per memory-form opcode and raw operand class (denormal / other) the maximum cycles before / after and the vectors slower / faster.  The budget check (`cyc_table.py`) skips the memory-form files: this table caught a stray `goto` word (49.10) |
| `check_x87.vpi.cc` (skill) | Bochs VPI golden checker | since 49.13 covers 13 FOPs: the 8 transcendentals, `FPREM`, `FPREM1`, `FRNDINT`, `FSCALE`, `FXTRACT` (`tools/golden.sh <dut> <stim> <out> [jobs] [glob]`; the glob selects the files, every vector of a covered FOP in any file is checked in simulation against `libx87gold.a` on the DUT's real stack: `ST(0)`, `ST(1)` for the two-result ops, TOP-relative, plus the exception bits and C2).  FPREM / FPREM1: `C0 = Q2, C3 = Q1, C1 = Q0` when complete, `C2` when incomplete.  `FSCALE` double underflow expects the 80387 manual (D38).  The transcendentals fail until Step 12 |
| `GOLDEN_OPS` / `GOLDEN_FILES` | reference per opcode | `tools/allgate.py` and `tools/cmp_trace.py` report the opcodes whose reference is the compiled Bochs model (`1F8 1F5 1FC 1FD 1F4`, D39) as GOLDEN-GATED instead of as failures; `tools/golden.sh` over `stim_*.hex` and `spec_*.hex` must report 0 failures for them |
| `step8_gold.cc` | compiled-model check incl. the result port | `/work/fpuwork/v2/step8/step8_gold.cc` (build line in its header comment): `step8_gold <trace> <stim>` checks `FRNDINT` / `FSCALE` / `FXTRACT` vectors of any trace against `libx87gold.a` - stack, TOP, flags and the `result` port (D16: the value written to the old ST(0)) |

Locations (persistent - never use `/tmp`, the sandbox `/tmp` was wiped
once during this work): tools and synthesis scripts in `rtl/fpu/tools/`
(`tools/synth/` for the Vivado flow); scratch in `/work/fpuwork/`:
`baseline/` (untouched pre-v2 RTL), `baseline_fixed/` (differential
reference), `stim/` (87 files / 296,048 vectors), `tr_base/` (reference
traces), `gold_base/` (golden logs), `synth/` (synthesis runs).

Gates used for every v2 step:
1. `run_trace.sh` on the new RTL + `cmp_trace.py` against `tr_base` (all
   non-transcendental files must be identical);
2. `golden.sh` on the 8 transcendental files: zero `goldfail`;
3. the skill's `fpu_test.py` groups `arith,math,data,compare,const,control,bcd`
   (run one opcode per process to stay within tool timeouts);
4. `synth/run.sh <tag> Default none` for attribution and `Default full` +
   `AreaOptimized_high full` for the official numbers.

### 46.6 v2 organisation

(Planning sketch.  The as-built microinstruction format, sequencer and
helper set differ in several points - sections 47.3 and 47.9 are
authoritative.)

```
            clk (single clock)
  +--------------------------------------------------------------+
  | fpu80487                                                     |
  |  command FSM: IDLE -> ENTRY -> RUN(microcode) -> DONE         |
  |  entry ROM   : 11-bit FOP -> microcode entry address (BRAM)   |
  |  aux port    : combinational read mux, write while !busy      |
  |                                                               |
  |  architectural state                                          |
  |   stack   : 8 x 80 LUTRAM, 3 read ports (ST0, STi, aux), 1 wr  |
  |   SW/CW/TW/FOP/IP/DP, result register                         |
  |                                                               |
  |  control store: microcode ROM 1024 x ~72 bit (BRAM, sync)     |
  |  sequencer   : uPC, condition flags, loop counter             |
  |                                                               |
  |  numeric core (one of each, all microcoded)                   |
  |   WRF     : 16 x 68 distributed RAM, 2 async read ports, 1 wr  |
  |   ALU     : 68-bit add/sub, carry-in/out, zero/sign/parity    |
  |   shifter : 128->68 bidirectional funnel barrel + jam          |
  |   LZC     : 68-bit priority encoder                           |
  |   mul     : 64x64 -> 128 (16 DSP48E2)                         |
  |   opfile  : 128 x 192 BRAM, 3 read ports (coeffs, constants,   |
  |             trans intermediates)                              |
  |   rounder : increment/mask logic only (flags in microcode)    |
  +--------------------------------------------------------------+
```

**Microinstruction (horizontal, one word per cycle).**  Every field drives
its resource independently; a word is also the next-address control:

| field | meaning |
|---|---|
| `next[9:0]`, `bcond[4:0]`, `baddr[9:0]` | uPC next = cond ? baddr : next; conditions: always, ALU zero, sign, carry/borrow, shifter jam, LZC zero, loop-count != 0, WRF status bits (set/cleared by microcode), external (round done) |
| `loop` | none / load counter from ALU result / decrement |
| `a_addr`, `b_addr` (4b, optional `+index`) | WRF read ports A and B; `+index` adds the 4-bit index register so multi-limb operands (f128 product/frame, BCD) are addressed by computed limb numbers |
| `alu_op` | pass A, A+B, A-B, B-A, +/-A+carry, AND/OR/XOR, shift-left-1 (for serial loops), increment/decrement |
| `cin` | 0 / 1 / carry flag / borrow flag |
| `b_sel` | ALU B = WRF[B] / multiplier product low or high / opfile read data / stack read data / immediate / shifter output |
| `imm[15:0]` | zero- or sign-extended immediate (exponent biases, constants) |
| `sh_src` | shifter input pair = {WRF[A], WRF[B]} (HI, LO) |
| `sh_amt` | shift amount source: imm / LZC result / ALU result / dedicated shift-amount register |
| `sh_dir` | right / left |
| `wr_en`, `d_addr` (4b, optional `+index`) | write ALU/shifter result into WRF[d] |
| `st_load` | latch WRF words from stack read port / mem operand / cvt input into WRF[d] |
| `mul_en`, `mul_sel` | start a 64x64 product of WRF word halves; product available next cycles |
| `fx` | flag/status ops: set/carry clear, sticky OR, sign registers, IE/DE/ZE/OE/UE/PE, C0-C3, stack fault, TOP +/-, tag update (classify written register / empty), stack write, result register load, aux-visible SW update |
| `stk_a`, `stk_b` (3b) | stack read ports: physical = TOP + stk_a, TOP + stk_b |
| `rnd` | start the shared rounder (uses the GRS bits of the work word and CW.RC/PC) |

**Arithmetic in microcode.**  80-bit significand work uses one 68-bit word
(64 significand + G, R, S, spare).  f128 (Bochs-exact transcendental)
arithmetic uses the same core multi-precision: 128-bit significands in two
limbs, the exact 256-bit product in four limbs, the 257-bit exact
product+addend frame in five.  IEEE binary128 round-to-nearest-even is
reproduced exactly: exact product (4 x 64x64 partial products), exact
alignment of the addend with a sticky bit for bits below the frame,
borrow-correct |difference|, leading-one normalisation, one rounding.  The
division and pi/2 reduction are restoring iterations (one limb per cycle).

**Transcendentals = microcoded Bochs.**  The control store contains the
Bochs algorithms (f2xm1/fyl2x/fyl2xp1/fpatan/fsincos/ftan) literally:
special-case handling exactly as the C++ (including unnormal/pseudo-denormal
encodings), the same coefficient tables (opfile entries 0..79), the same
range-reduction steps.  The old `fpu_trans` named registers disappear; all
intermediates live in the opfile at fixed indices (96..127).

**Microcode toolchain.**  `tools/fpu_ucode.py` assembles the control store
from Python (labels, macros for Horner steps, the ext80 op library); emits
`fpu_ucode.hex` (Vivado/iverilog `$readmemh`) and a listing.  This keeps the
control store readable and reviewable; the RTL contains no instruction
decode logic.

### 46.7 LUT budget for v2 (estimate, Default directive)

| block | LUTs |
|---|---:|
| WRF 16x68 LUTRAM, 2 read ports | ~200 |
| ALU 68-bit + operand muxes + carry/flags | ~200 |
| funnel shifter 128->68 + jam + input muxes | ~600 |
| LZC 68 | ~100 |
| multiplier I/O muxes (DSPs excluded) | ~200 |
| sequencer + microcode field decode + entry ROM glue | ~400 |
| stack LUTRAM + write mux + aux read mux | ~450 |
| rounder increment/mask + compare/classify residual logic | ~500 |
| **total numeric + control** | **~2,650** |
| contingency (2x) | ~5,300 |

Against the 15,000 ceiling (19,000 until 2026-12-07) this leaves a wide
margin; every stage is measured and only kept when the gates in 46.5 pass.
(The estimate was low: the as-built core after bring-up step 4 is 6,585 LUTs
and 7.1k after the timing closure, 49.3 / 49.4 - the top-level glue,
converter and write-data multiplexers were not in it.)

### 46.8 Execution order (each stage gated, measured, recorded)

| stage | content | expected LUTs |
|---|---|---:|
| 1 | single-clock top, LUTRAM stack, unified tag word, aux port, lean command FSM; existing engines reused | ~25k |
| 2 | microcode infrastructure + numeric core; microcoded f128 engine and transcendentals (Bochs-exact); remove `fpu_trans`/`fpu_micro_alu` frame logic | ~12k |
| 3 | microcoded ext80 add/sub/mul/div/sqrt/FPREM/FRNDINT/FSCALE/FXTRACT, conversions, BCD, compare/FXAM on the same core; delete `fpu_alu`, `fpu_cvt`, `fpu_round` datapath cones | ~5k |
| 4 | residual trim (entry ROM decode, stack writeback in microcode) | ~3-4k |

Stage results are appended in section 47 as they complete.


---

## 47. v2 design decisions

This section is the decision register for the microcoded FPU.  Each entry
states the decision, why it was taken, and which alternatives were rejected.
"Estimated" numbers are planning values; measured values are recorded in
section 49.

### 47.1 Order of precedence

1. LUT count with the Default directive (the only hard area metric).
2. Numeric exactness: Bochs golden for the 8 transcendentals on the large
   stimulus; TestFloat / exact vectors for all other opcodes.
3. Cycle budgets of section 46.2 (trans <= 4x, never > 8x; non-trans <= 1.5x).
4. No reduction of the achievable clock frequency (no long combinational
   paths; the control store is registered, the shifter output is registered).
5. The frozen `fpu80487` port list is unchanged (minus the non-contract
   `fpu_clk`).
6. Implementation effort is explicitly last.

### 47.2 Decision register

| id | decision | rationale | rejected alternatives |
|---|---|---|---|
| D01 | **Single clock**, one copy of the architectural state, no CDC logic. | The frozen contract is single clock with a free-running aux port; the glue ties `fpu_clk = clk`. Removes ~1,480 LUTs and ~22 cycles per command. | Keeping the ten-beat request/response handshake "for a future separate clock" (costly, and it broke every non-trans cycle budget). |
| D02 | **One horizontal microcode control store sequences every operation** (data movement, arithmetic, conversions, transcendental algorithms, round-pack, stack write-back). | Control becomes ROM (BRAM) plus a ~350 LUT sequencer. Pre-v2 spent several K LUTs in per-engine FSMs, decode cones and step muxes. | Per-engine FSMs (pre-v2); vertical microcode (ROM width is free in BRAM, horizontal costs nothing). |
| D03 | **Datapath word = 68 bits**: significand in bits 67:4 (integer bit at 67), G, R, S, spare in bits 3:0. f128 limbs also sit at 67:4. | Carries the guard/round/sticky bits with the significand so shifts and adds need no separate sticky datapath; 68 = 64 + 4 is the z486-proven split. | 64 bits (sticky handling needs extra microcode and a second path); 72 bits (pre-v2 frame: 6 % more LUTs in every resource); 128 bits (halves f128 cycles but doubles ALU/shifter/IU/DIN LUTs; the 4x cycle target is met with 68). |
| D04 | **Working register file = 16 x 68 distributed RAM**, 2 asynchronous read ports, 1 write port, zero-initialised. | ~136 LUTs for any number of working registers; asynchronous read keeps microcode simple. | Flip-flop file (read multiplexers ~500 LUTs); BRAM (no LUTs but a one-cycle read latency in every instruction). |
| D05 | **One funnel shifter**, 136 -> 68: `Y[i] = (i+s >= 0) ? V[i+s] : 0` for `s` in -68..+127 (9-bit signed, saturated), `JAM = |V[s-1:0]` for `s >= 1`; input pair `{A,B}`, `{PROD_hi,PROD_lo}` or BCD-adjusted `{ADJ(A),ADJ(B)}`; amount = selected source + 64 * signed limb offset; **output registered**. | One shifter serves every shift in the design (pre-v2 had four barrels plus a 257-bit one). The signed definition covers right shifts (alignment, extraction), left shifts (normalisation) and the low window of a left shift (BCD, serial steps) with one formula. Registered output keeps the worst path at ~4.5 ns after the WRF. | Serial 1/4-bit shifting (z486): free in LUTs but 4-16 cycles per shift, which breaks FADD/FLD/FST budgets. Combinational fused shift+add: one cycle less per alignment but a ~10 ns path (violates rule 4). |
| D06 | **Dedicated iterative unit (IU)**: 136-bit R and D registers, `(R<<1 | q) - D` subtractor, restore multiplexer, 130-bit quotient shift register, 7-bit step counter; one restoring step per cycle. | FDIV needs <= 110 cycles total, so the 67-step division must run at one bit per cycle; the same unit runs FSQRT (trial divisor `{Q,01}`), FPREM/FPREM1, the f128 division (129 steps) and the trig-reduction quotient (64 steps). ~220 LUTs replace five serial loops (~1,250 LUTs pre-v2). | Building the loops from ALU + shifter (2-3 cycles per bit: FDIV ~150 cycles, f128 division ~390). |
| D07 | **One 64x64 multiplier** (16 DSP48E2) with a registered 128-bit product; operands are always `WRF[A][67:4]` and `WRF[B][67:4]` (no operand multiplexers); `PROD_lo/hi` are ALU B sources and a shifter input pair. | Removes all operand muxes; the registered product meets timing. | Feeding the operand file directly into the multiplier (saves 4 microcycles per f128 multiply, costs ~200 LUTs of multiplexers). |
| D08 | **Operand file = 128 x 192 BRAM with one read port** (registered address, data two cycles later) and one write port (address register, data assembled in three I/O registers). Entry format unchanged `{sign, exp[31:0], sig[127:0], 31'd0}`. | v2 consumes one operand at a time, so one port suffices (pre-v2 replicated the file three times). The existing hex tables stay valid. | Three read ports (3 x BRAM and 3 x write multiplexers). |
| D09 | **Sequencer** (amended, 47.9): control store 1024 x 128 (4 RAMB36E2), registered output; `next = cond ? BADDR : NEXT` with `NEXT` explicit in every word; flags are registered, so a branch never has a delay slot and the BRAM never sits in a combinational path; LINK register for micro-subroutines (`CALL` / return-to-LINK); 8-bit loop counter; 4-bit index register IDX that offsets WRF addresses. | Standard prefetch pipeline: timing-safe and simple to program. | Flow-through BRAM (2 ns clock-to-out in every control path). Address-implied sequencing (no branches/jumps). |
| D10 | **Entry ROM** (2048 x 10, BRAM) maps the 11-bit FOP to a microcode entry; it is read during the accept cycle. | Replaces the 600+ LUT `casez` decoder with one RAMB18. | Hardwired decode (kept only for stage 1). |
| D11 | **A few cheap hardwired helpers stay outside microcode** (section 47.4.11; extended in 47.9): operand class decodes on the stack ports, an 80-bit magnitude comparator, a combinational f32/f64 -> ext80 converter for normal memory operands, the tag classifier and the error-summary generator. | Each one buys back cycles that the 1.5x budget needs (FCOM <= 7, FLD m32 <= 4) for < 300 LUTs in total. | Microcoding them (FCOM ~10 cycles, FLD m32 ~8 cycles). |
| D12 | **Stack = 8 x 80 LUTRAM, three read ports** (TOP+a, TOP+b, aux), one write port; **RES** 80-bit register is the normal source of stack writes, with direct write paths from the two stack ports and from the fast converter; **tag word** is a 16-bit register updated per field (classify on write, EMPTY on pop/free). | Replaces the eight replicated write multiplexers (3,044 LUTs) and the scattered tag-write cone (314 LUTs) by 240 LUTs of LUTRAM + ~60 LUTs. | Flip-flop stack with per-register multiplexers (pre-v2). BRAM stack (synchronous reads break the combinational aux port and single-cycle operand access). |
| D13 | **Rounding in microcode**: the pre-v2 `fpu_round` algorithm (SoftFloat `roundPackToExtF80` semantics, validated by TestFloat) is ported instruction by instruction; f128 results are rounded RNE to 114 bits in microcode; the transcendental final rounding uses CW.RC and **forces PC = 64-bit**. | Removes the 773-LUT rounder; keeps the validated numerics. | Keeping `fpu_round` (kept in stage 1 only). |
| D14 | **Transcendentals = literal microcoded Bochs** (f2xm1/fyl2x/fyl2xp1/fpatan/fsincos/ftan): the same special-case order, the same coefficient tables, the same integer range reduction, including the fixups of section 46.4 (single-operand ops never look at ST(1); unnormal/pseudo-denormal encodings follow Bochs `extF80_isUnsupported`). | The golden model is Bochs; the cheapest way to be bit-exact is to execute the same algorithm on an exact f128 engine. | Keeping the pre-v2 sequencer (not exact on 35-60 % of random in-domain inputs). |
| D15 | **All pre-v2 architectural semantics that the stock suites validate are preserved** (NaN propagation order, quieting + IE, infinity/zero rules and result signs, DE for denormal operands, unmasked overflow with wrapped exponent, masked underflow denormals and the tininess boundary rule, FPREM quotient codes, stack-fault behaviour of compare/FXAM, indefinite values of FIST/FBSTP, reserved opcodes = IE without stack change, FLD m80/FSTP m80 raw copies, aux-port tag computation). | These are the regression gates; v2 changes organisation, not behaviour. | Re-deriving semantics from the Intel text (slower and riskier than porting validated behaviour). |
| D16 | **`result` port = RES at `done`**, and every microprogram leaves in RES the same value the pre-v2 `res` register held for that opcode. | Lets the differential comparator check the whole visible state for every opcode. | Treating the store port as don't-care for non-store opcodes. |
| D17 | **Reset**: synchronous active-low; SW = 0, CW = 0x037F, TW = 0xFFFF after reset; LUTRAMs zero-initialised with `initial` (valid for Xilinx/Intel distributed RAM); operand file, entry ROM and control store from `$readmemh` images next to the RTL. | Same visible state as pre-v2 after FNINIT/reset. | Asynchronous resets, uninitialised RAM (X in simulation). |
| D18 | **BRAM plan**: control store 4 tiles, entry ROM 1, operand file 1 (vs 16.5 pre-v2). BRAM is not the constrained resource (core uses 131 of 216) but v2 uses less of it anyway. | - | - |
| D19 | **Microcode source of truth** = `tools/fpu_ucode.py` (labels, macros, the operation library); it emits `fpu_ucode.hex`, `fpu_entry.hex` and a listing. Hex files are never hand-edited. | Reviewable control store; the RTL has no decode logic. | Hand-written hex. |
| D20 | **All scratch and generated data live under `/work/fpuwork/` (deletable); tools live in `rtl/fpu/tools/`. | The sandbox `/tmp` was wiped once during this work; everything needed must persist. | `/tmp`. |
| D21 | **RETIRED with the re-baselining (2026-12-07, 49.8)**: unsupported encodings are invalid operands (D24), so the exponent-7FFF forms never reach the normalisation handlers; the mode and its register are gone from the RTL and 50.8 (the microcode-only alternative) is retired with it. *Routine mode `FX_MODE` IMM[4] (`u7num`)* (step 5): with the bit set the operand-class dispatch sends an exponent-7FFF operand *without* the integer bit to the normalisation handlers (DIDX_DNA / DNB / DNAB) instead of to the infinity slots. The reference multiply, divide, square-root and remainder specials need the integer bit (the form is a plain unnormal there); only the add treats it as an infinity (D15). | FMUL without extra dispatch words on those operands (2-3 cycles); the same mode serves FDIV / FSQRT / FPREM. LUT-neutral (+3 LUTs); measured cost 0.1-0.35 ns on the dispatch branch loop (49.5) - the microcode-only alternative (the routine's infinity handlers test the integer bit, 2-4 cycles more) is validated in `/work/fpuwork/v2/exp/gamma`. | Treating the form as infinity for every routine (wrong for the multiply); always classing it as an unnormal (the add would pay a test word on its denormal paths). |
| D23 | **DE (denormal operand) follows the operand-exception model of the Bochs x87 softfloat** (the golden model of the transcendentals; owner's decision of 2026-12-07, 49.6/49.7): a source operand with exponent field 0 and a non-zero significand (pseudo-denormals included; a denormal m32 / m64 operand) sets DE when the operation reaches its operand stage - neither operand NaN or infinite, so a NaN or infinity result raises no DE while zero x denormal does; compares raise it for a denormal operand after the NaN stage; an invalid operation (sNaN, inf x 0, unsupported encodings) takes precedence.  Implemented for the multiply; the differential oracle (`baseline_fixed_de`, built by `tools/make_oracle_de.py`, traces `tr_base_de`), the Python model and the skill tool (`DE_OPS`) carry the same rule; every opcode that implements DE joins all three. Refined 2026-12-08 (49.8, read from the compiled golden model - `de_probe.cc`, `probe2.cc`): a NaN operand suppresses DE, an infinity operand or result does not (inf x denormal, inf +- denormal and denormal / inf raise it; x / 0 raises ZE only; inf / inf and 0 / 0 raise IE only; a negative denormal FSQRT radicand raises IE only); compares and FTST raise it for a denormal operand; an m32 / m64 operand counts by its raw encoding on *either* stack port (the FSUBR family converts it on port a). | The pre-v2 engines never raised DE (its `d_de` was dead) - a deviation from the processor being built; TestFloat cannot see it.  A first cut of the rule (49.6) let a quiet NaN operand keep DE; the golden model showed that NaN and infinity operands suppress it, and the rule was aligned before anything was built on it (49.7). | Keeping the pre-v2 behaviour (a known-wrong flag); masking DE out of the status-word comparison (hides it). |
| D22 | **The shifter immediate carries the window start** (`IMM[6:0]` = signed amount -68..59 plus 68, stored by the assembler): no adder between the control store and the shifter stages. | The sign-extending adder that the documented "signed offset" form needed for the first negative amount measured +98 LUTs and -0.07 ns on the shifter class (49.5); the pre-biased form is smaller than the step-4 logic. | Sign-extending adder (rejected on the measurement); leaving negative amounts impossible (FMUL cannot close the 4-bit hole of the product pair otherwise). |
| D24 | **486-book operand rules** (re-baselining of 2026-12-07/08, owner's scope 51.1; oracle v3 rules A-G and I): (1) unsupported encodings - exponent field non-zero without the integer bit: unnormal, pseudo-NaN, pseudo-infinity, pseudo-zero - are invalid operands of every operation that consumes them: IE + the QNaN indefinite (compares: IE + unordered, FUCOM and FTST included; the stack effect of a compare still happens), pass-through operations (80-bit loads and stores, FXCH, FCHS, FABS, the constants) do not inspect operands, FXAM reports the class; dispatch priority unsupported > NaN > infinity > zero > denormal (`DIDX_UNSA` / `DIDX_UNSB`); (2) an m32 / m64 NaN or infinity operand of the arithmetic and compare memory forms is converted like FLD (IE for a signalling NaN; the raw NaN bit `IMM[6]` of `WD_CVT32` / `WD_CVT64`), not to the "plain number 1.f x 2^emax" of the pre-v2 converter; (3) DE per D23 for the add family and the compares; (4) FXAM per the manual (D27); (5) every memory addressing mode (modrm mod = 00 / 01 / 10) decodes like its mod = 00 form - the ao486 passes the modrm byte as encoded; (6) the denormal fact of an m32 / m64 operand survives its conversion (in v2 the raw-encoding term of `BC_ANYDEN` / `BC_DECOND` on both stack ports). | The 80387 manual (the numeric engine of the 80487), the compiled golden model and the owner's rule "the documentation wins over the pre-v2 reference" (51.1); the differential stimulus holds about 6 % unnormal operands and every special pair, so the deviations were reachable by software. | Keeping the pre-v2 behaviour (unnormals normalised, the 7FFF forms as infinity / plain numbers, m32 / m64 NaNs as numbers, no DE in compares, only mod = 00 memory forms). |
| D25 | **The operand conversion is exact at every CW.PC** (owner's decision of 2026-12-07 on the open question 51.5): FLD m32 / m64 and the arithmetic / compare memory forms never round the operand - PC rounds *results* only (ADD, SUB(R), MUL, DIV(R), SQRT). `WD_CVT64R`, `BC_R24`, `BC_NR24`, `BC_M64INEX`, the `r24_*` rounder of the converter, the `inex24` / `r24_need` / `memc` ports of the core and `m64_pe` are removed; `fldm64` is two words (memc, push), `cvtm64` one word; oracle rule H; the skill tool runs FLD m32 / m64 at PC = 24 and 53 as well. | 80387 PRM 2.1.3: "The precision-control bits affect the results of only the following five arithmetic instructions: ADD, SUB(R), MUL, DIV(R), and SQRT. No other operations are affected by PC"; IA-32 SDM 8.1.5.2 the same; Appendix C of the manual (the complete 80387-vs-80287/8087 difference list) has no entry on rounding double operands by PC; the compiled golden model converts exactly (probe3 / probe4). Rounding the operand first is a double rounding: FADD m64 of -(4 + 2^-22) with -(1.33e-15) at PC = 24 gave -4.0 instead of -(4 + 2^-21). The pre-v2 rounding was an artefact of its converter going through the shared rounder. | Keeping the operand rounding (a wrong result on every 24-bit rounding tie, a spurious PE on FLD m64 at PC = 24). The removal costs nothing: fewer LUTs, FLD m64 3 -> 2 cycles, the m64 memory forms of the add family up to 9 cycles faster. |
| D26 | **The decode follows the opcode table of the 80387 manual** (Appendix A, parsed by `tools/i387_table.py`; owner's rule 1 of 51.1): FCOMPP is `DE D9` and FUCOMPP is `DA E9` - single opcodes; every other DA register encoding, DC D0+i / D8+i, DE D0..D8 and DE DA..DF, DF E1..E7, D9 D1 and D9 EF are reserved (IE + QNaN indefinite, no stack change). A single-register opcode needs an indexed slot table: an entry is keyed on {ESC, reg, regform}, the rm field only selects a slot of an indexed entry. | The skill database had FCOMPP on DE D1 (reserved) and FUCOMPP on DE D9 (= FCOMPP) after a mistaken textbook correction (the textbook had FCOMPP right) - settled by the manual's table, the IA-32 SDM, NASM `insns.dat` and the AMD manuals. Found by the all-opcodes gate: v2 ran the real FUCOMPP (DA E9) as FSUBR and 78 reserved encodings as instructions; the pre-v2 FPU shares the defect. | Keeping the database's encodings (testbench and DUT agree on a wrong opcode: the skill suites passed on DE D1 / DE D9). |
| D27 | **FXAM per the 80387 manual, Table 4-8**: C1 = sign; C3 C2 C0 = unsupported 000, NaN 001, normal 010, infinity 011, zero 100, empty 101 (C1 = 0), denormal 110 - a pseudo-denormal is a denormal (softfloat `extF80_class`); every unsupported form (exponent field non-zero without the integer bit, the 7FFF forms included) is "unnormal". | The manual's table and the 486 book agree (the manual's own FXAM jump table lists POS_NAN at index 1 and POS_INF at index 5). v2, the first oracle rule D and the pre-v2 FPU reported infinity as NaN (001) - three copies of one mistake that a shared-source comparison cannot see; the FXAM vectors of the skill tool now cover every row of the table. | Clearing C1 (pre-v2); classing the 7FFF forms as NaN (pre-v2); infinity = NaN. |
| D28 | **Stack-port write modes on one modified port bus** (trim (b), 2026-12-08): `WD_STA` / `WD_STB` with the write mode `IMM[6:5]`, the quiet-NaN variants and the sign-inverting variants of both ports are one 80-bit bus (port select, mode, quiet bit, sign flip) and one entry of the write-data multiplexer; one tag formed on the port fields and the mode bits (`tag_st`). | -244 LUTs (Default / none; the `wdata` cone 784 -> 471), no microword or encoding change, no cycle: 302,014 traces and cycles identical; timing margin unchanged (WNS +0.210 ns). | Six separate multiplexer entries with the mode logic built on both ports (pre-49.9). |
| D29 | **The LUT map is made by reachability and every trim is measured on a scratch tree before it touches the repository** (`tools/synth/sigattrib.tcl`, `tools/ucensus.py`, `FPU_ROOT=<tree> tools/synth/run.sh`).  "Unused today" is not "unneeded": an input stays while a planned opcode needs it (49.9). | Two of the three trims of 50.6 rested on the net-root census, which names the pieces of a shared cone after whichever register they reach: the "operand-file write path" and the "A-side data-in multiplexer" were the shared ALU cone.  Trim (a) was built on that and cost +33 LUTs; the A-side multiplexer measures -20, not -350.  Synthesis results move by +-100 LUTs from structure and packing alone. | Estimating from `census.py -r`; trimming datapath inputs that no *current* microword selects. |
| D30 | **Denormal m32 / m64 memory operands are converted in microcode** (owner's decision of 2026-12-12, the second LUT trim; 49.10): the converter covers normal, zero, infinity and NaN operands; a denormal operand (exponent field 0, fraction non-zero) makes the entry word of the memory form call `cvtden32` / `cvtden64` (5 words: fraction -> WRF, `LZC`, `SH_NEG_LZC`, exponent = 16301 / 15376 - LZC, `{mem sign, exponent, significand}` -> memc).  A conditional call returns to the next word, so a normal operand spends no word on the test; the m32 compare entries are the word in front of their compare routine. | -407 LUTs (Default / none: 6,637 -> 6,230; the two `fpu_norm` instances of the converter and, with the loads pushing the registered operand, 427 LUTs of the write-data multiplexer cone); normal and special operands keep their path (the m64 forms are one word faster); a denormal operand costs 5 words more.  Uses only features the remaining opcodes keep. | Keeping the normaliser (298 LUTs for a operand class that the stimulus meets in ~1 of 300 vectors). |
| D31 | **"Stack writes through the result register, tag from the register" is dropped** (the other half of the owner's "both trims" of 2026-12-12; 49.10): measured on a scratch tree in its cycle-free form (tags of the stack write data from the tag word / class bits / constants instead of per-mode classifiers) it costs **+13 LUTs** - the synthesiser had already reduced those classifiers; the 289 LUTs behind the tag word are its next-state / addressing logic.  Owner's rule: a trim that does not visibly save LUTs and that no following trim leverages is reverted / not applied. | The measurement (D29); it was never in the repository. | Implementing it for +1 cycle on every stack write. |
| D32 | **Shared tag-word decode + `FX_XCH1/2` routed through `sta` / `stb` / `wdata`** (pre-FDIV trim, 2026-12-12; 49.11): netlist inspection of `s2_flat.dcp` showed `st_wa` was already shared between `stk0/1/2` and `tw_n`, 183 of the 290 `out+tw` LUTs were `tagof()` classifiers and 103 were `tw_n`, while 160 of the 162 `stk0+stk1+stk2` LUTs were `st_wd`'s 4:1 mux (`aux_wdata`, `stk0[top]`, `xtmp`, `wdata`) and `FX_XCH1`'s separate reads (`stk0[top]`, `stk1[adr_tab[wr_idx]]`) had duplicated two extra 80-bit LUTRAM banks (`stk0_r2`, `stk1_r2`: +96 LUTRAM LUTs). Factoring `tw_n` with one-hot `st_wa` / rotated `top_oh` + `adr_tab[7]` for push (`-32` LUTs alone) and routing `FX_XCH1` through `stkb=7, wd=WD_STA` and `FX_XCH2` through `wdata` (`st_wd = aux_we_st ? aux_wdata : wdata`, `xtmp <= stb`) saves **-215 LUTs** Default/none (`6,230 -> 6,015`; Default/full `-360`: `6,364 -> 6,004`, AreaOptimized `-174`: `5,446 -> 5,272`), 0 extra cycles, 0 extra microwords, and improves WNS `+0.110 -> +0.186 ns`. | Measured on scratch trees (`abl_tw_shdec` 6,198; `abl_tw_stk_clean` 6,015) before applying (D29). | Shared `tw_n` decode alone (-32 LUTs, below noise threshold); leaving the accidental 5-bank stack LUTRAM (240 vs 144 LUTRAMs) and 4:1 `st_wd` mux in place. |
| D33 | **Non-restoring 3x `DSP48E2` `PREG=0` cascade + `PATTERNDETECT` iterative unit (step 6a, 2026-12-12; 49.11)**: replaces the restoring carry-chain IU (556 LUTs, 24 CARRY8, 0 DSP, +2.151 ns) with a 137-bit signed non-restoring recurrence (no `iu_first`: DIV dividend loaded pre-shifted right by 1; 33-pair `rad2` on `iu_d[135:70]` covering both even `sig<<72` and odd `sig<<71` FSQRT; 72-bit SQRT optimization since `R` stays in `[-2^69, +2^69)` so bits `[136:72]` are sign bits and need no `iu_sqrt` mux; 1-cycle fixup only when final `R < 0`). In Xilinx synthesis (`SYNTHESIS` && `!ALTERA_RESERVED_QUARTUS`), 3 explicit `DSP48E2` (`PREG=0` combinational `CARRYCASCOUT -> CARRYCASCIN`, `ALUMODE=0000/0011`, `PATTERNDETECT` for 136-bit `rz_now`) measure **328 LUTs** (325 routed, **-228 LUTs**), 0 CARRY8, 3 DSP48E2, WNS **+2.373 ns** on the cut-out (all 50 ports connected: 0 warnings); simulation and Altera/Quartus use the bit-identical behavioral expression (verified 814/814 vectors against Xilinx `DSP48E2.v`). | Largest LUT reduction that closes 7.5 ns with wide margin (+2.373 ns) and solves both the `t_full` sign defect and the odd-exponent FSQRT limitation of 51.4. `PREG=1` cannot cascade `CARRYCASCOUT` in one cycle (`DSP48E2.v` line 1711 registers it); `(* use_dsp = "yes" *)` failed to infer DSPs (fell back to 436 LUTs / 24 CARRY8). | As-built restoring carry-chain (556 LUTs); restructured restoring carry-chain `b2` (432 LUTs); non-restoring carry-chain `c` (436 LUTs). |
| D34 | **Pseudo-denormals use effective exponent 1 like Bochs / Intel 80387 PRM 3.1.7** (owner's decision of 2026-12-12, 49.12): every consuming instruction (FADD/FSUB, FMUL, FDIV, FSQRT, FPREM/FPREM1, compares) treats a pseudo-denormal (`exp == 0`, integer bit set) as `exp = 1` (`DIN_STA_ESD` / `DIN_STB_ESD` in microcode, `sta_ee` / `stb_ee` / `cmpb_ee` in the magnitude/exponent comparators, oracle v3 rule J). `DIN_STA_ESD` / `DIN_STB_ESD` are assigned to codes `5'd1` / `5'd3` (moving unused raw `DIN_STA_ES` / `DIN_STB_ES` to `5'd27` / `5'd28`) so `DINA[4:2]` stays constant zero in the control-store ROM, keeping `din_a` reduced to 4 arms (-208 LUTs flattened vs using codes 27/28). | Intel 80387 PRM 3.1.7 ("The exponent is treated as if it were 00..01") and Bochs softfloat3e (`de_probe` / `fprem.cc`); zero net LUT cost once assigned to codes 1/3. | Keeping raw `exp = 0` (half the true value, incompatible with Bochs golden model on FPREM); leaving `DIN_STA_ESD` at code 27 (activated ROM bits 73:71 and woke all 32 `din_a` arms: +332 LUTs). |
| D35 | **Bochs-exact `FPREM` (`D9 F8`) & `FPREM1` (`D9 F5`) on the dynamic-count IU** (Step 7, 2026-12-12; 49.12): literally follows Bochs `fprem.cc` + `fpu_trans.cc` and 80387 PRM Table 4-4: `expDiff >= 64` reduces by `n = (expDiff & 31) | 32` (32..63) with `C2 = 1`, `0 <= expDiff <= 63` runs `expDiff + 1` steps via `IO_LOOP` (`FX_IUGO_PREM` with `IMM[7:0] == 0` loads `iu_cnt <= loop`), `FPREM1` compares exact remainder `[67:4]` against exact `bSig >> 1` at `[66:3]` (zero 128-bit math needed), `expDiff == -1` computes `bSig - (aSig0 >> 1)` in 68 bits, exact 64-bit pack forces PC = 80 (never rounds, never raises PE; UE + `+0x6000` wrap only when tiny and unmasked), `CCSRC_IU` outputs `{Q1, 0, Q0, Q2}` with `IMM[0] = 1` adding `+1` for `FPREM1` adjust. Validated 7,778/7,778 bit-exact against compiled Bochs VPI (`tools/golden.sh`) and 57/57 skill opcodes. | Pre-v2 FPREM failed 20,970/54,000 against Bochs (reduced by 64, rounded to CW.PC, never wired `C0..C3`). Only ~11 LUTs of RTL (`loop` mux on `iu_cnt`, 3-bit `iu_qcc + 1`). | Reproducing pre-v2's broken FPREM; 128-bit remainder kernel via multiplier (unnecessary with the 1-cycle-per-bit IU: max 92/93 vs 207/250 budget). |
| D36 | **`FRNDINT` (`D9 FC`), `FSCALE` (`D9 FD`), `FXTRACT` (`D9 F4`) in microcode only** (Step 8, 2026-12-12; 49.13): literal Bochs `extF80_roundToInt.cc` (exact), `extF80_scale.cc`, `extF80_extract.cc` + `fpu_trans.cc`.  The three never round the significand: 80387 PRM 2.1.3 limits CW.PC to ADD / SUB / MUL / DIV / SQRT, and Bochs packs them at precision 80 (the pre-v2 engines pushed them through the shared rounder at CW.PC).  DE for a denormal / pseudo-denormal operand per Bochs; `FXTRACT` is strictly unary (`ST(1)` = true exponent as a real, `ST(0)` = `{sign, 3FFF, sig}`, `ZE` with `-inf` / `+-0` for a zero operand, both parts the NaN for a NaN, `+inf` / `+-inf` for an infinity); `FSCALE` scale = `sigB >> (0x403E - expB)` for `0x3FFF <= expB <= 0x400E` (1..65535), exponent `0x7FFF` / `-0x3FFF` beyond, pack at precision 80 with the masked / unmasked overflow and underflow responses.  A shared 15-word helper `rnd_b4` rounds at bit 4 per CW.RC (`FRNDINT`, masked `FSCALE` underflow).  **0 RTL LUTs** (control store 832 -> 1,030 words); 11,297 / 11,297 vectors bit-identical to the compiled model (stack, TOP, flags, result port), 19,075 / 19,075 on the in-simulation Bochs gate. | Owner's reference rule (D37); TestFloat covers `FRNDINT` (`extF80_roundToInt`, PASS) but has no `FSCALE` / `FXTRACT`.  Cycles: `FRNDINT` max 28 / 45, `FSCALE` 31 / 48, `FXTRACT` 18 / 48. | Reproducing the pre-v2 engines (pre-v2 defects 17-19: CW.PC rounding with spurious PE, `+-32768` scale saturation, hard-coded `-16382` exponent for denormals, no DE / ZE, wrong `FXTRACT` specials). |
| D38 | **`FSCALE` double underflow follows the 80387 manual, not Bochs** (Step 8, 2026-12-12): when an unmasked-underflow result is still `<= 0` after the `+0x6000` bias (`scale <= -65535 - expA`), v2 delivers `+-0` with `UE \| PE` - 80387 PRM 3.2.5: "the unmasked response is exactly the same as the masked round-to-nearest response, namely q0".  Bochs 3.1 `s_roundPackToExtF80.cc` omits the second `exp <= 0` check and packs the negative biased exponent into the 15-bit field (bit 15 flips the sign: e.g. `A0008000...`), which is a truncation artefact, not emulated hardware.  The compiled-model checker (`check_x87_vpi.cc`, `step8_gold.cc`) recognises that one case from the operands and expects the manual. | The manual wins over a model that is visibly wrong (51.1 rules 1 and 3); Bochs-exact everywhere else. | Following the Bochs artefact (an unrepresentable encoding as a result). |
| D39 | **Reference hierarchy** (owner, 2026-12-12: "where you can use TestFloat-3e as the reference, unless you find something clearly wrong"; TestFloat 3e has no transcendental function - `testfloat_gen` rejects `extF80_sin` - confirmed with the owner): (1) Berkeley TestFloat 3e wherever it has a function - the arithmetic, compare, load / store and conversion families, `FRNDINT`, `FPREM1` (IEEE remainder); (2) the compiled Bochs x87 model for the 8 transcendentals (bit-exact, D14) and for what TestFloat does not model: `FSCALE`, `FXTRACT`, the 8087-style `FPREM`, DE, unmasked responses, unsupported encodings, pseudo-denormals; (3) the pre-v2 oracle (rules A-J) is never a semantic reference - it only carries trace state, and where it disagrees with (1) / (2) it is wrong.  Where TestFloat is found clearly wrong, the evidence is recorded and the 80387 manual / compiled model decide.  **Golden-gated opcodes** (`GOLDEN_OPS` in `tools/allgate.py`, `GOLDEN_FILES` in `tools/cmp_trace.py`): their reference is `tools/golden.sh`, differences from the oracle are reported as GOLDEN (never hidden, never counted as a failure of the trace comparison); a hang or an aborted trace still fails. | Ends the `|| true` with which the Step 7 differential was accepted: the FPREM files differed from the oracle with no explicit status.  Since Step 9 the Bochs VPI checker (`check_x87_vpi.cc`, 12-argument form) covers every implemented arithmetic, compare, load, store, and math opcode plus the 8 transcendentals and runs over the whole stimulus in simulation. | Patching the pre-v2 RTL further to match (rules K...): the owner's rule "do not base yourself on pre-v2 sources", and a derived reference can never be stronger than the compiled model itself. |
| D40 | **Step 9 real / integer loads, stores, and `DA` / `DE` integer arithmetic in microcode with zero new `wdata` arms** (2026-12-12; 49.14): `FST(P) m32/m64` (`D9/DD /2 /3`, literal Bochs `extF80_to_f32`/`f64`) reuse the core's rounding hardware (`BSEL_LSB/PCMASK`, `DIN_PCLOW`, `BC_RUP/ANY`, `SFOP_RUP/ANY`) via a 2-bit rounding-precision override `FX_MODE` `IMM[6:5]` (`pcfm` -> `pc_core`, ignoring `CW.PC` per 80387 PRM 4.3.2); `FIST(P) m16/m32/m64` (`DF /2 /3 /7`, `DB /2 /3`, literal Bochs `extF80_to_i16/i32/i64`) reuse `rnd_b4`, range-check against `2^(fmt-1)` in `W_T2`, zero-extend negative 16/32-bit results, and emit integers directly via existing `WD_ASSEMBLED` (`SF0=0`, `b=W_ZERO`) — **0 new `wdata` mux arms**; `FILD m16/m32/m64` (`DF /0 /5`, `DB /0`) and all 16 `DA`/`DE` integer memory forms (`FIADD/FIMUL/FICOM/FICOMP/FISUB/FISUBR/FIDIV/FIDIVR`) share the 7-word `icvt` subroutine (`DIN_MEM_SX16/32/64` -> 68-bit two's complement -> `SH_NEG_LZC` -> `16450 - LZC`). Added `BC_AUNSUP` / `BC_A7FFF` unary early conditions. Control store 1,030 -> **1,285 words of 2048**, 87 entry keys (`DINA[4:2]` still constant 0). | Keeps Default/full LUTs *below* Step 8 (`5,754` vs `5,804`) and Default/none at `6,058` (+60 LUTs for 28 entries + all compatibility fixes); 72 / 72 TestFloat/exact opcodes PASS (1,190,105 vectors) and 14 / 14 4-rounding load/store/int suites PASS (140,148 vectors). | Adding `WD_I16`/`WD_I32`/`WD_I64` arms to the 80-bit `wdata` multiplexer; duplicating rounding logic in `fpu_core.v`. |
| D41 | **Full 80387 / Bochs unmasked-exception suppression, `FLD m32/m64` DE, and exact `rp` unmasked underflow / overflow across all implied opcodes** (owner's decision, 2026-12-12; 49.14): (1) unmasked `IE / ZE / DE` suppresses stack writes, pushes, and pops for arithmetic / math / compares (`FX_END`, `FX_STKWR`, `FX_POP`, `FX_POP2`, new `FX_PUSHA` for `FXTRACT`), and unmasked `DE` suppresses later `OE / UE / PE`; (2) `FLD m32/m64` raises `DE` for denormal source operands (`FX_PUSH` suppresses only on unmasked `IE` per Intel SDM `FLD`); (3) `FST(P) m32/m64` and `FIST(P) m16/m32/m64` finish with `FX_STEND` (pops iff `dstm == 2` and no unmasked `IE / DE / OE / UE`; unmasked store `OE / UE` raises no `PE` and leaves the clean masked response on `result`, matching Bochs `ferr.cc` `is_store = 1`); (4) removed `as_shift` (`rwb + 15'h6001`) 15-bit adder from `fpu_core.v` — unmasked underflow adds `+0x6000` in microcode (`rp_tiny_ut`), fixing the pre-v2 `+1` exponent wrap bug, exact tiny `UE` when `UM=0`, and `PC=24/53` masked-tiny rounding. Expanded `check_x87_vpi.cc` to 12 arguments covering every implemented consuming opcode across all 279,352 stimulus + special-operand vectors (**0 failures** on all implemented opcodes). | Owner approved fixing all implied opcodes for best Intel FPU compatibility and following Bochs on `FST(P) m32/m64`. Removing `as_shift` recovered more LUTs than the suppression and `pcfm` logic added (`Default/full` -50 LUTs, `CARRY8` 47 -> 45). | Leaving pre-v2 unmasked bugs and `as_shift` `+1` wrap in place; maintaining a 50-op patch stack on the pre-v2 oracle. |
| D42 | **`FBLD` (`DF /4`) and `FBSTP` (`DF /6`) in microcode only (+0 LUTs, +71 control-store words)** (Step 10, 2026-12-12; 49.15): `FBLD` loads `DIN_MEM_HI/LO`, captures `mem[79]` into `SF0` by shifting `T1 << 52` (`SFOP_S`, since `mem_sign` is f32/f64-only), evaluates all 18 BCD nibbles via Horner's method (`ALU_ADD` `2*acc` in parallel with `SH_IMM -3` `8*acc` — exact even for non-BCD nibbles `0xA..0xF` since $\le 1.67\times 10^{18} < 2^{61}$), and calls `icvt_go` + `ild_push` (preserving `-0`, exact, no exceptions, 114 cycles vs 155 budget). `FBSTP` rounds `ST(0)` per `CW.RC` (ignoring `CW.PC`) via `rnd_b4`, checks `exp <= 0x403A` and `|rounded| < 10^18` (returning packed BCD indefinite `0xFFFF_C000_0000_0000_0000` via `WD_QNAN` with `IE` only — no `PE` — on unsupported/NaN/inf/out-of-range, including `-2^63` where Bochs `fpu_load_store.cc:600` has a signed-negation overflow bug), runs 60-bit double-dabble on `ALU_DBLBCD` (top 3 bits seeded + 53 bits in `A0`'s 17 BCD nibbles without overflow + 4 final bits updating `A0 [d15..d0]` and `B0 [d17..d16]`), and stores via `WD_ASSEMBLED` + `FX_STEND` (preserving `-0`, raising `PE` iff inexact, suppressing pop on unmasked `IE`; max 235 cycles vs 264 budget). | Uses existing `ALU_DBLBCD`, `DIN_MEM_LO/HI`, `DIN_ONES64`, `WD_QNAN`, `WD_ASSEMBLED`, and `FX_STEND` with zero RTL changes, zero extra LUTs/FFs/BRAM, and identical 7.5 ns timing (`WNS +0.049 ns`); `DINA[4:2]` remains constant 0. | Adding dedicated BCD hardware or an RTL `mem[79]` sign mux; following Bochs's `-2^63` signed-overflow UB or pre-v2's broken `FBSTP` (missing `PE`, `FFFF0000...` indefinite). |
| D43 | **Step 11 Bochs-exact `f128` primitives, Horner `eval_poly`, and literal `red_trig` in microcode on 16×68 WRF and 2,048-word control store (+2 Default/none LUTs, -7 routed LUTs, 0 extra BRAM)** (2026-12-13; 49.16): implemented in `tools/fpu_f128_ucode.py` (`f128_mul_prod`, `f128_norm1`, `f128_rpack`, `f128_shr256`, `f128_mul`, `f128_div`, `f128_add`, `f128_sub`, `f128_mulAdd`, `f128_normpack`, `f128_to_extF80`, `eval_poly`, `red_trig`; 621 words → **1,977 of 2,048**, `DINA[4:2]` constant 0). Two critical Bochs 3.1 `libx87gold.a` semantics reproduced literally: (1) `s_roundPackToF128.cc` sets `sigExtra = 0` and masks `sig0 &= 0xFFFFFFFF00000000` (81-bit truncation; RNE applies only on subnormal shift-out; `f128_div` needs only 82 IU floor steps `FX_IUGO_PREM`), while `s_normRoundPackToF128.cc` returns full 113 bits unmasked whenever `shiftDist >= 0` (`lzc >= 15` or `sig64 == 0`, or `>= 4`-bit cancellation in `s_subMagsF128`) and normal exponent; (2) `argument_reduction_kernel` (`fsincos.cc`) reproduces `estimateDiv128To64` literally via two 32-step IU divides (exact division differs on 2.2% of trig inputs due to `term2` carry in `add192`). Two 0-LUT RTL lines: `of_wd` aligned to `ofd_hi[67:4], ofd_lo[67:4]` (symmetric with `DIN_OF_HI/LO`) and `pcfm == 2'd3` → 64-bit precision (`MODE_PC64`) so `f128_to_extF80` reuses `rp` directly. Validated **138,000 / 138,000 vectors, 0 failures** against compiled `libx87gold.a` (`tools/gen_f128_vec.py` + `tb_f128.v`). | Keeps WRF at 16×68 and control store at 2,048 words for Step 11 per owner's "expand only when needed" rule; improves 7.5 ns WNS to `+0.093 ns` and cuts `EvalPoly(15)` to 1,156–1,203 cycles (avg 1,190, 357 cycles under `F2XM1`'s 1,560 8x cap) via the `expC > expP` 2-limb fast path in `f128_mulAdd`. | Implementing standard IEEE binary128 RNE (fails 100% of `libx87gold.a` `f128` comparisons); using exact 64-bit division in `red_trig` (fails 2.2% of trig vectors); pre-emptively widening WRF to 32×68 or BRAM to 4,096 before needed. |
| D44 | **Control store expanded 2,048 × 144 → 4,096 × 144 at constant 144-bit width by narrowing `FUC_DINA` to 2 bits** (Step 12, 2026-12-13; 49.17): reclaimed 2 bits from unused constant-zero `DINA[4:2]` (D34) to widen `FUC_NEXT` (`11:0`) and `FUC_BADDR` (`23:12`) plus `link/link2/link3/link4/entry` to 12 bits, leaving bits `74..143` unchanged and 1 spare bit (`73`) free; `din_a` in `fpu_core.v` is explicitly the 4 stack-port arms (`DIN_STA_SIG`, `DIN_STA_ESD`, `DIN_STB_SIG`, `DIN_STB_ESD`), enforced by `fpu_isa.py`. Costs **+8 RAMB36** (10.5 → 18.5 of 216 tiles, 8.56%), **+4 FFs**, and **~0 LUTs** (`Default/full` -2 LUTs, routed -16 LUTs, WNS improved `+0.093 → +0.165 ns`). WRF remains 16 × 68. | Step 12's 8 transcendentals bring the control store to 3,119 words; reclaiming 2 bits from `DINA[4:2]` keeps the word at 144 bits (8×18 / 16×9) with zero width penalty and zero LUT cost. | Widening the microword beyond 144 bits (+2 more BRAM tiles); expanding WRF to 32×68 (unneeded — opfile slots 96..102 hold all transcendental intermediates). |
| D45 | **All 8 transcendentals (`F2XM1`, `FYL2X`, `FYL2XP1`, `FPATAN`, `FSIN`, `FCOS`, `FSINCOS`, `FPTAN`) bit-exact to compiled Bochs 3.1 `libx87gold.a` in microcode** (Step 12, 2026-12-13; 49.17): implemented in `tools/fpu_trans_ucode.py` (1,142 words → **3,119 of 4,096 words**, 89 entry keys) directly on top of Step 11's `f128` library and `fpu_opfile.hex` (+slots 93..95 for `FLOAT_3PI4`, `FLOAT_LN2INV_67`, `SQRT2_HALF_SIG`). Forces `PC = 80` (`MODE_PC64`), negates signs *after* `f128_to_extF80` (matching Bochs `fsincos.cc`/`fpatan.cc` directed rounding), defers `PE` to writeback so unmasked `DE` from subnormal intermediates suppresses `PE`, sets `OE`/`UE`/`PE` in `f128_rpack` overflow/subnormal-inexact paths, and follows Intel 80387 PRM 4.6.3 / Bochs `fpu_trans.cc` stack order (`FSINCOS`: `ST(1)=sin, ST(0)=cos`; `FPTAN`: `ST(1)=tan, ST(0)=+1.0` or `NaN` when `tan` is NaN; `C2=1` with no stack change when `|x| >= 2^63`). Validated **96,000 / 96,000** trans vectors (2 seeds), **3,424 / 3,424** `spec_TRANS`, **284,546 / 284,546** across all 96 `stim_*`/`spec_*` files (**0 failures across all 2,048 FOPs**), and **82 / 82** skill opcodes PASS. | Pre-v2 had 16,488 failures on the 48k trans suite AND reversed `FSINCOS` (`ST(0)=sin, ST(1)=cos`, pre-v2 defect 26). v2 is 100% bit-exact at **5,756 Default/full / 6,081 Default/none / 5,804 routed LUTs** (**18.8%** of pre-v2) and **+0.165 ns** WNS at 133 MHz. | Preserving pre-v2's reversed `FSINCOS` stack order or legacy 7-arg `check_x87_vpi.cc` (fixed to match Intel PRM 4.6.3 & Bochs `fpu_trans.cc`, and moved all 8 trans ops into the full 12-arg `model()`). |

### 47.3 Microinstruction format (as built: 144-bit word, 143 used)

Every field acts independently in the same cycle; the word is also the
next-address control.  Bit positions are defined once in
`rtl/fpu/v2/fpu_def.v` (`FUC_*` macros) and parsed by the assembler, so the
RTL and `tools/fpu_isa.py` can never disagree.  (The planning version of
this table - 128 bits, 10-bit addresses, `LP`/`IDX`/`K`/`SHSRC`/`LIMB`
fields - was superseded during bring-up step 4; the differences are listed
in section 47.9.)

| field | bits | meaning |
|---|---|---|
| `NEXT` | 10:0 | fall-through address; also the value stored in the link register on `CALL` |
| `BADDR` | 21:11 | branch target (with `JDISP`: table base, target = `BADDR + DIDX`) |
| `BLINK` | 22 | the branch target is the link register selected by `LVL` |
| `BCOND` | 29:23 | condition select: of the branch (`BREN`), or of the flag bits (no `FALL`) |
| `CALL` | 30 | `LINK[LVL] <- NEXT`, next address <- BADDR (when cond) |
| `JDISP` | 31 | taken branch goes to `BADDR + DIDX` (operand-class dispatch table, 16-aligned) |
| `FL` | 32 | this word's ALU result feeds the flags (Z, S, C); the ALU operands are registers only (47.10) |
| `AADR`, `BADR` | 36:33, 40:37 | WRF read port A / B |
| `DADR` | 45:41 | destination: 0..15 WRF, 16..31 I/O registers |
| `WDPASS` | 49:48 | write data = data-in B (1) / A (2) instead of the ALU / shifter result: a load (47.10) |
| `CAP` | 47:46 | capture registers at the end of the word: 1 CA <- data-in A, 2 CB <- data-in B, 3 both (47.10); the register may also be the operand of the word (non-blocking, D09e) |
| `ASEL2` | 51 | A operand select, second bit: with `ASEL` = 0 WRF[A], 1 data-in A, 2 CA, 3 CB (ALU: registers only; the shifter high word / LZC may take data-in A) |
| `WE`, `WSRC` | 50, 52 | write enable; source 0 = ALU result, 1 = shifter output |
| `ALUOP` | 56:53 | ALU operation (47.4.1) |
| `CIN` | 59:57 | carry / borrow-in: 0, 1, C, ~C, SF[IMM[2:0]], ~SF[IMM[2:0]], JAM, STK |
| `BSEL` | 63:60 | ALU B input: WRF[B], `Y_r`, `PROD_lo`, `PROD_hi`, IMM, DIN (register-backed sources only), LSB, PCMASK, CA, CB (8 reserved; 47.4.1); with `SHB` the shifter low word is the same, or the full data-in mux for DIN |
| `DINSEL` | 68:64 | data-in source, B side (47.4.6) |
| `DINA`, `ASEL` | 73:69, 74 | data-in source, A side; `ASEL` = first bit of the A operand select (ALU, shifter, LZC, round logic), see `ASEL2` |
| `SHB` | 75 | shifter low word = the ALU B input instead of WRF[B] |
| `IMM`, `IMS` | 91:76, 92 | 16-bit immediate, sign-extend flag (also: stack index, CC source, WD modes, FX_MODE bits, IU step counts; IMM[6:0] = the shifter window start in a SH_IMM word) |
| `SHAMT` | 95:93 | shift amount source: `IMM[6:0]` = the window start itself (signed amount -68..59 stored + 68; the only use of `IMM` in the word, D22), SHREG (IMS: left shift of the A operand), -LZC (registered), SF[IMM[2:0]] ? 1 : 0 (ALU result and same-word LZC reserved, not built - 47.10) |
| `SHEN`, `SHFS`, `SHSTK` | 96, 97, 98 | update `Y_r`/JAM; fold JAM into `Y[0]`; STK <- STC OR JAM |
| `MUL` | 99 | multiplier operand registers MA / MB <- A[67:4] / B[67:4]; `PROD <- MA * MB` from the second word after (47.10) |
| `SFD`, `SFOP` | 102:100, 107:103 | `SF[SFD] <- source` (0, 1, Z, S, C, JAM, STK, sign a/b, sign xor, SF[i] AND/OR/XOR, round increment, inexact, ...) |
| `STKA`, `STKB` | 110:108, 113:111 | stack read port indices (TOP-relative; 6 = converted memory operand, 7 = ST(i) / memory operand) |
| `FX` | 118:114 | side-effect operation (47.4.10) |
| `WDSEL` | 123:119 | stack write data select (47.4.10) |
| `CLS` | 129:124 | `{port, class[2:0], test[1:0]}` operand-class test for `BC_CLS` |
| `LVL` | 131:130 | call level: link register used by `CALL` and `BLINK` (0..3) |
| `WAIT` | 132 | hold this word until the iterative unit is idle |
| `DONE`, `RES` | 133, 134 | last word of the command; result port <- WDATA |
| `FIE`..`FDE` | 135..140 | raise IE / PE / UE / OE / ZE / DE |
| `FFLAGS` | 141 | round flags: PE <- SF1, UE <- SF1 & SF2 & boundary rule |
| `BREN` | 142 | branch enable (the word branches when its condition is true) |
| `FALL` | 143 | the flag bits are unconditional; `BCOND` belongs to the branch |
// spare: none (D2/WE2 are the reserve)
// retired: WDSEL 11 (WD_CVT64R) and BCOND 65 / 68 / 69 (BC_M64INEX, BC_R24,
// BC_NR24) - the 24-bit operand rounding of m64 operands at CW.PC = 24 (D25);
// FX_MODE IMM[4] (D21)

Control store: 2048 x 144 (8 x RAMB36 in the 2K x 18 configuration) - same
BRAM count class as the planned 1024 x 128, twice the words.

### 47.4 Datapath resources

#### 47.4.1 ALU (68-bit)

| `ALUOP` | result R |
|---|---|
| 0 | A |
| 1 | A + B + cin |
| 2 | A - B - borrow |
| 3 | B - A - borrow |
| 4, 5, 6 | A AND / OR / XOR B |
| 7 | 2A + B + cin |
| 8 | 2A - B - borrow |
| 9 | A + (cin << K) (round increment at a chosen bit) |
| 10 | NOT A |
| 11 | B (pass the B multiplexer: DIN, IMM, PROD, Y_r) |
| 12, 13 | A - 1, A + 1 |
| 14, 15 | reserved |

Flags captured with every ALU word: `Z` (R == 0), `S` (R[67]), `C` (carry
out of bit 67; for subtraction the borrow).

#### 47.4.2 Shifter

`V` = 136-bit selected input pair; `s` = amount (9-bit signed, saturated to
-68..+127); `Y_r` <- window, `JAM` <- `|V[s-1:0]` (s >= 1).  Consequences
used by the microcode:

* right shift by d of a significand held in the low word (A = zero entry):
  the significand lands in 67:4 and the first four discarded bits in 3:0
  (G, R, S, spare); everything else is in JAM;
* window extraction for f128: bits `[64*k + s +: 68]` of a multi-limb value
  with `LIMB` = k - 1 (the pair is limbs k-1, k);
* `s = -1` gives the low 68 bits of a left shift by one, `s = +67` the high
  68 bits (both needed per BCD double-dabble step);
* BCD adjust (`ADJ`, add 3 to every nibble >= 5) as an input pre-stage.

#### 47.4.3 Leading-zero counter

68-bit priority encoder on WRF port A, result registered (`LZC_r`), with
flag `LZ0` (input all zero).  128-bit and 257-bit counts are composed in
microcode (test limbs from the top, add 68 per all-zero limb).

#### 47.4.4 Iterative unit

Registers `R[136:0]` (137-bit signed), `D[135:0]`, `Q[135:0]`, 8-bit `iu_cnt`,
6-bit `iu_k`, `iu_fix` (as built since step 6a, D33).  Non-restoring recurrence:

* divide/remainder mode: caller loads dividend pre-shifted right by 1 (`R[66:3]`
  for ext80, `D[67:4]`); `R_next = {R[135:0], 1'b0} +/- D` (add if `R < 0`,
  subtract if `R >= 0`), `Q <- {Q[134:0], ~R_next[136]}`;
* square-root mode: radicand in `D[135:70]` (33 pairs: even `sig << 72` in
  `[135:72]`, odd `sig << 71` in `[134:71]`); `R_next = {R<<2, rad2} +/-
  {Q, do_add, 1'b1}` (72-bit SQRT optimization: bits `[136:72]` are sign bits in
  SQRT mode and need no `iu_sqrt` mux on `sub_a`);
* if `R < 0` after the final step, one fixup cycle restores `R += D` (or `{Q,1}`);
  non-zero final remainder folds into `Q[0]` when `iu_fold` is set (`FX_IUGO_DIV`
  / `SQRT`, not `PREM`);
* in Xilinx synthesis, the 137-bit add/sub and 136-bit zero-remainder test map
  onto 3x `DSP48E2` (`PREG=0`, combinational `CARRYCASCOUT -> CARRYCASCIN` +
  `PATTERNDETECT`); simulation and Altera/Quartus use the bit-identical
  behavioral fallback.

#### 47.4.5 Multiplier

Registered 128-bit product of `WRF[A][67:4] * WRF[B][67:4]`.  A 128 x 128
product (f128) is accumulated through the ALU in seven words (4 issues, 6
adds); a 64 x 64 product (FMUL, Bochs `mul128By64To192`) is one issue.

#### 47.4.6 Data-in sources (`DINSEL`)

| code | source | 68-bit form |
|---:|---|---|
| 0, 2 | stack port a / b significand | `{4'b0, sig[63:0]}` |
| 1, 3 | stack port a / b sign + exponent | `{51'b0, sign, exp[14:0]}` |
| 4, 5 | operand file low / high limb | `{sig[63:0], 4'b0}` |
| 6 | operand file sign + exponent | `{sext(exp[31]), exp[31:0]}` with the sign OR-ed at bit 32 |
| 7 | operand file sign | bit 0 |
| 8, 9 | memory operand low / high | `{4'b0, mem[63:0]}` / `{48'b0, mem[79:64]}` |
| 10, 11 | memory operand as sign-extended i32 / i64 (FILD) | sext |
| 12, 13 | stack port a / b exponent, sign-extended 17-bit (denormal arithmetic) | sext |
| 14, 15 | reserved | |

#### 47.4.7 Flags and conditions

Flags: `Z S C | JAM STK LZ0 | SF[7:0] | LOOP`.

Planning version (superseded - the as-built codes are defined in
`rtl/fpu/v2/fpu_def.v`, which the assembler parses): 0 always, 1 Z, 2 NZ,
3 S, 4 NS, 5 C, 6 NC, 7 JAM, 8 NJAM, 9 STK, 10 NSTK, 11 LZ0, 12 NZLZ,
13 LOOP != 0, 14 LOOP == 0, 15..18 CW.RC = RN/RD/RU/RZ, 19..21 CW.PC =
24/53/64, 22..27 UM/OM/PM/IM/DM/ZM unmasked, 28 comparator "greater",
29 comparator "equal", 30 operand-class test true (port and class from
`IMM`, see 47.4.11), 31 IU flags (`IU_R0` / `IU_Q0` by `IMM[0]`).

#### 47.4.8 Working register file map

| entry | use |
|---|---|
| 0..3 | frame / product limbs F0 (low) .. F3 (high); F4 (bit 256) lives in the C flag/SF |
| 4, 5 | operand A limbs (high, low) / ext80 A significand word, A exponent word |
| 6, 7 | operand B limbs / B significand word, B exponent word |
| 8, 9 | operand C limbs / general temporaries |
| 10..13 | temporaries: shift amounts, exponent differences, low results |
| 14 | constant zero (never written) |
| 15 | scratch / index |

I/O registers (destination addresses 16..31): 16 operand-file read address,
17 operand-file write address, 18 SHREG (shift-amount register), 19..21
operand-file write data (high limb, low limb, sign + exponent), 22 RES
significand (`RES[63:0] <- R[67:4]`), 23 RES sign + exponent
(`RES[79:64] <- R[15:0]`), 24 loop counter, 25..30 reserved, 31 IU operands
(`R` or `D` limbs by `IMM`).

#### 47.4.9 Operand file map

| index | content |
|---|---|
| 0..79 | Bochs coefficient tables (exp, ln, atan, sin, cos) - unchanged image |
| 80..92 | f128 constants (ONE, TWO, ln2, ln2 tiny, 2/ln2, 1/ln2, pi/2, pi/4, pi/6, pi, sqrt 3, 0.75, pi 128-bit) |
| 93..99 | x87 load constants (1, log2 10, log2 e, pi, log10 2, ln 2, 0) for FLDxx |
| 96..127 | transcendental intermediates with the pre-v2 index names (A, B, X, XM, XP, U, U2, PP, LL, A2, RTR, X2, SP, CP, ST, ED, PPS, REDA, AABS, BABS, T, R, A2X) |

#### 47.4.10 Side-effect operations (`FX`)

| code | effect |
|---:|---|
| 1 | DONE: last word of the command (done pulse, sequencer returns to IDLE) |
| 2 | stack write: `stack[TOP + IMM[2:0]] <- WDATA`, tag := classify(WDATA) |
| 3 | push: `stack[TOP - 1] <- WDATA`, tag := classify, TOP - 1 |
| 4 | pop: tag[TOP] := EMPTY, TOP + 1 |
| 5 | pop2: tags TOP, TOP+1 := EMPTY, TOP + 2 |
| 6 | free: tag[TOP + IMM[2:0]] := EMPTY |
| 7..12 | set SW exception bit IE / DE / ZE / OE / UE / PE |
| 13 | stack fault: IE, SF, C1 together |
| 14 | condition codes: `{C3,C2,C1,C0} <-` IMM / comparator / flags / IU bits (source by `IMM[7:4]`) |
| 15 | RES <- fast f32/f64 conversion of the memory operand (format by `IMM[1:0]`) |
| 16 | TOP <- TOP + signed IMM[1:0] (FINCSTP / FDECSTP: no tag change) |
| 17 | CW <- R[15:0] (FLDCW) |
| 18 | FNINIT: CW <- 0x037F, SW <- 0, TW <- 0xFFFF |
| 19 | FNCLEX: SW <- SW & ~16'h802F |
| 20 | operand file write of the assembled entry |
| 21 | start the iterative unit (mode and step count from `IMM`) |
| 22 | ES recompute enable (SW.ES <- OR of unmasked flags, see 47.4.10 notes) |
| 23 | memc <- WDATA: the converted memory operand (read on stack port code 6 / the argument of a memory form) |
| 24 | routine modes for the rest of the command: IMM[0] = subtract, IMM[1] = swap (stack port a = the argument, port b = ST(0)), IMM[3:2] = destination of the result (0: ST(0), 1: ST(i), 2: ST(i) + pop); cleared when a command is accepted (IMM[4] was the dispatch mode of D21 - retired) |
| 25 | routine end: stack write of WDATA to the destination of the mode (with the pop), result port <- WDATA, done |
| 23..31 | reserved |

`WDATA` (stack write data) is selected by `IMM[5:4]`: RES / stack port a
data / stack port b data / fast-converter output.  SW.ES is recomputed in
the DONE word and whenever an exception bit is set.

#### 47.4.11 Hardwired helpers

* **Operand class decode** on both stack ports: `SPEC7` (exp == 0x7FFF),
  `NAN` (SPEC7 and fraction != 0, any integer bit), `INF`, `ZERO`, `DEN`
  (exp == 0, sig != 0), `PSDEN` (pseudo-denormal), `UNN` (unnormal),
  `EMPTY` (tag == EMPTY).
* **80-bit magnitude comparator** (exponent then significand) with `GT`,
  `EQ`, used by FCOM/FUCOM/FTST/FXAM and by FPATAN/FYL2X argument ordering.
* **Fast f32/f64 -> ext80 converter** for normal, zero, infinity and NaN
  memory operands (exponent adders and wiring; no normaliser since D30):
  the entry word of a memory form converts and calls `cvtden32` / `cvtden64`
  when the raw operand is a denormal (5 words in microcode: WRF, LZC,
  shifter, exponent, memc).
* **FXAM class** (`fxam_cc`): the manual's Table 4-8 (D27) - unsupported 000,
  NaN 001, normal 010, infinity 011, zero 100, denormal 110, C1 = sign.
* **Tag classifier**, **error summary**, aux read multiplexer.

### 47.5 Numeric conventions and exactness

#### 47.5.1 ext80 (80-bit extended) arithmetic

Same conventions as the validated pre-v2 units: working significand 64-bit
with the integer bit at bit 63 (word bits 67:4), working exponent signed
17-bit "field" scale (`value = sig / 2^63 * 2^(exp - 16383)`, `exp <= 0` in
the denormal range), frame `{sig, G, R, S}`.  Round-pack follows
`fpu_round` (SoftFloat `roundPackToExtF80`):

1. round increment per CW.RC at the precision LSB (PC 24/53/64), carry of
   the increment -> significand 1.0, exponent + 1;
2. masked overflow -> infinity or largest finite (by RC), OE + PE;
   unmasked overflow -> exponent - 0x6000, OE + PE;
3. tiny (exp <= 0) with UM -> denormalise the *unrounded* frame by
   1 - exp bits with JAM into sticky, exponent 0, round again at the
   denormal LSB, carry into the integer bit promotes to field 1;
4. UE only for tiny and inexact, with the boundary exception (exp == 0,
   all-ones significand that rounds up -> no UE); PE whenever inexact;
5. zero result keeps the operation's sign rule.

#### 47.5.2 f128 exact frame

Operands: 128-bit significands (integer bit at 127), 32-bit exponents, sign
bits.  All intermediate values of the Bochs algorithms are f128 normals,
so denormal/overflow handling is not required (asserted by a microcode
branch that flags a golden failure if ever taken).

* **Product**: `P = A * B` exact, 256 bits, from four 64x64 partial
  products (`Al*Bl`, `Al*Bh << 64`, `Ah*Bl << 64`, `Ah*Bh << 128`).
* **Alignment** (MULADD): with `d = ea + eb - 16383 - ec` the larger of
  P and C keeps its natural position (MSB at 254/255 for P, 127 for C when
  C is the larger one) and the other is shifted by the exponent difference;
  bits shifted below bit 0 of the frame set the sticky bit (JAM).  Only
  two cases exist, each with fixed funnel input pairs: C smaller -> C is
  shifted by `127 - d` (pair = C limbs); C larger -> P is shifted right by
  `127 - d >= 128` (pair = P top limbs), C unshifted at the bottom.
* **Addition**: five limb adds with carry (top bit in a flag); effective
  subtraction computes `P - C` and, if the borrow is set, negates the
  result (`0 - F`) and takes the other sign.  This is the same integer
  arithmetic as the pre-v2 frame, which is exact because the frame holds
  the complete product and every addend bit that can become significant;
  the OR-ed sticky bit is exact because f128 operands carry 15 zero low
  bits (the jam can only ever alter bits that are at least 16 places below
  the rounding position).
* **Normalisation**: top search from the carry bit down (all-zero limb
  tests, then LZC of the first non-zero limb), result windows extracted
  with the funnel and `LIMB`.
* **Rounding**: RNE to 114 bits (`G = bit 13`, `R = bit 12`,
  `S = |bits 11:0 | JAM`), increment at bit 14, carry -> 1.0 and exponent
  + 1.
* **Division**: restoring, 129 steps on the IU (quotient 130 bits + exact
  zero-remainder flag), then the same normalise/round; quotient exponent
  `ea - eb + 16383 (+1)`.

#### 47.5.3 Trigonometric argument reduction (literal Bochs)

For `expDiff = aExp - 16383` in 0..62: `A = aSig << expDiff` (128 bits);
`q = estimateDiv128To64(A, PI_HI)` (64-bit restoring quotient on the IU);
`term = PI * q` (192 bits); `r128 = A - term[191:64]`; while the high word
of `r128` is negative: `q--`, `r128 += PI` (with the low-word carry bits
exactly as `add192` does); then compare `r128` with `PI/2` (short-shifted
right by one): equal-and-odd or greater flips the sign and increments q;
greater -> `r128 = PI - r128`; quadrant = `q & 3`.  `expDiff < 0` paths
(`-1`: one-bit right shift; `<= -68`: tiny argument; otherwise `zExp =
aExp`) are ported verbatim, as are the `expDiff == 0` (`aSig0 >= PI_HI`)
case and the C2 range (`expDiff >= 63`).

### 47.6 Microprogram library

Micro-subroutines (assembler macros/labels), all with the contracts:

| name | contract | cycles (est.) |
|---|---|---:|
| `load80 p` | WRF gets significand + exponent of stack port p, `SF` gets its sign | 2 |
| `class80 p` | branch tree over the class decodes | 2-5 |
| `norm80 p` | denormal/unnormal -> normalised significand and working exponent | 3-4 |
| `align_add` | align smaller operand with JAM -> sticky, add/subtract, magnitude fix | 4-7 |
| `normalize` | carry -> shift right 1; cancellation -> LZC shift; exact zero | 2-4 |
| `roundpack` | SoftFloat roundPackToExtF80 (47.5.1) | 8-12 |
| `store80 dst, res` | RES assembly, stack write / push, tag, `result` | 2-3 |
| `f128_load idx` | operand file -> WRF (2 limbs + es) | 5 |
| `f128_store idx` | WRF -> operand file | 3-4 |
| `f128_mul`, `f128_madd`, `f128_addsub` | exact product/frame arithmetic, normalise, RNE | 20 / 32 / 20 |
| `f128_div` | IU division + normalise/round | 150 |
| `f128_to_x80` | final conversion with CW.RC, PC forced to 64 | 8 |
| `red_kernel` | Bochs argument reduction | 80-90 |
| `iu_div`, `iu_sqrt`, `iu_prem` | iterative-unit drivers | 67-70 |

Per-op flows (normal operands; specials branch out after the first class
test):

| op | flow | est. microcode cycles | budget |
|---|---|---:|---:|
| FLD ST(i), FST, FSTP, FLD m80, FSTP m80 | copy via direct write path (+ pop) | 1-2 | 4-9 |
| FLD m32/m64 | fast converter, push (as built: 2 words - memc, push; 7 words for a denormal operand since D30) | 1 | 4 |
| FLD const | operand file -> RES, push | 4-5 | 12 |
| FCHS / FABS | copy with sign edit | 1 | 4-9 |
| FXCH | write ST(i) from port a, then ST(0) from RES | 2 | 4 |
| FNOP / FFREE / FINCSTP / FDECSTP / FLDCW / FSTCW / FSTSW | one or two words | 1-2 | 4-6 |
| FNINIT / FNCLEX | one word | 1 | 10-26 |
| FCOM family / FTST | comparator + class branches + CC | 1-3 | 8 |
| FXAM | class decode -> CC | 2-3 | 4 |
| FADD / FSUB (all forms) | load, class, align_add, normalize, roundpack, store | 21-24 | 30 |
| FMUL | load, class, multiply, normalise product, roundpack, store | 18-20 | 24 |
| FDIV | load, class, normalise operands, IU 67 steps, sticky, roundpack | 88-93 | 110 |
| FSQRT | load, class, scale radicand, IU 67 steps, roundpack | 85-90 | 131 |
| FPREM / FPREM1 | exponent difference, IU <= 64 steps, FPREM1 adjust, NORMRD | 80-90 | 207 / 251 |
| FRNDINT / FSCALE / FXTRACT | shift by exponent, round / pack twice | 12-20 | 45-48 |
| FILD / FIST | sign extend, LZC normalise / truncate with RC, range check | 6-10 | 24-51 |
| FLD m32/m64 denormal path | LZC + shift (as built: the `cvtden` routine, 5 words, D30) | 5-6 | 4 (normal) |
| FST m32/m64 | fixed shift, round, denormal/overflow branches | 9-11 | 12 |
| FBLD | 18 x (x10 + digit) on two limbs | 110-125 | 155 |
| FBSTP | integer part, 64 double-dabble steps at 2 cycles, pack | 140-150 | 264 |
| F2XM1 | 1 f128_mul + 14 f128_madd + 1 f128_mul + pack | 450-560 | 780 |
| FYL2X / FYL2XP1 | 2 add/sub + 1 f128_div + 9 f128 ops | 550-750 | 1396 / 1436 |
| FPATAN | 2 f128_div + 14 f128 ops + ext80 +/- pi | 900-1100 | 1940 |
| FSIN / FCOS | red_kernel + 11 f128 ops | 450-550 | 1368 |
| FSINCOS | red_kernel + 21 f128 ops | 800-950 | 1388 |
| FPTAN | red_kernel + 21 f128 ops + 2 f128_div | 1100-1300 | 1908 |

Every command adds the 2-cycle fetch overhead (accept + first word).

### 47.7 LUT budget (Default directive, estimated)

See section 46.7: about 2,600 LUTs for datapath, control and helpers, plus
the top-level glue; a 2x contingency still leaves the design below 6,000
LUTs, well under the ceiling (15,000 since 2026-12-07).

### 47.8 Verilog coding rules (binding for v2)

1. Declare every signal before its first use (Xilinx silently ties
   use-before-declaration to 0; iverilog flags it - keep both clean).
2. Compute index arithmetic in explicitly sized wires; never write
   `case (a[2:0] - 3'd2)` or `mem[beat[2:0] - 4'd2]`.
3. No latches; one clocked always block per register group; synchronous
   reset only.
4. `(* ram_style = "distributed" *)` / `"block"` attributes on every
   inferred memory (Quartus: `ramstyle`), with `initial` zero for LUTRAM.
5. The port list of `fpu80487` is the frozen contract minus `fpu_clk`.
6. All microcode constants and field positions come from `fpu_def.v`; the
   assembler imports the same definitions.
7. A change is kept only when the three gates of section 46.5 pass and the
   measured LUT count did not go up (unless the increase is a documented,
   temporary migration cost).
8. No zero-width replication in parameterised code: a pad width that can be
   0 (`{PAD{1'b0}}` with PAD = 0 for some parameter) is guarded by a
   conditional generate construct with named blocks (`fpu_msb`, `fpu_norm`);
   a generate construct nested inside another one carries no `generate`
   keyword (iverilog / Verilator reject nested generate regions).  Vivado
   reports the unguarded form as `Synth 8-693` - a plain warning, which the
   metric summary used not to count (it now does: "warnings" is printed next
   to the critical ones).
9. The synthesis summary of every flow (`run.sh`, `run_timing.sh`) reports
   plain warnings as well; a run is only clean when all three counts are 0.

### 47.9 As-built amendments (bring-up steps 1-5)

Changes to the plan of 47.2-47.6 made while bringing the microcode up.  The
RTL lives in `rtl/fpu/v2/` (not directly in `rtl/fpu/`) so that the stage-1
RTL stays available as the differential reference until stage 4 deletes it.
Measured numbers are in section 49.3.

**Why the first microcode was reorganised.**  The first cut (128-bit word,
WRF load / operate / store style, one routine per encoding) was trace-exact
on the FADD/FSUB register forms but needed about 29 cycles on average (up
to 57) against a budget of 30, and FLD m32/m64 9-28 cycles against 4: at one
microword per cycle every explicit operand load, class test and flag test is
a full cycle.  The amendments below remove those cycles with control-store
bits and small hardwired helpers rather than with parallel hardware; the
control store shrank from 1348 to 500 words for the same functionality.

| id | amendment | effect |
|---|---|---|
| D09a | **Control store 2048 x 144** (8 x RAMB36, 2K x 18 configuration): 11-bit addresses, 7-bit condition code, per-word exception-flag bits, dispatch bit, call level. | Twice the words of the plan at the same BRAM tile count (BRAM is not the constrained resource, D18). |
| D09b | **Four link registers** selected by `LVL` (CALL/BLINK): routines called from entries use level 0, leaves (round-pack, converters) `CALL2`/`RET2`. | Subroutine nesting without a stack; no link save/restore microcode. |
| D09c | **Branch enable and flags are decoupled**: `BREN` + `BCOND` control the branch, `FIE`..`FDE` / `FFLAGS` raise exceptions; with `FALL` the flags are unconditional, otherwise they follow `BCOND` (assembler `fcond=`). | Flags combine with any branch and any FX (overflow: OE + PE on the test word; round-pack: PE/UE on the range-test word). |
| D09d | **Operand-class dispatch**: the top level forms the 4-bit `DIDX` from the two operand classes in the reference priority (NaN a, NaN b, inf a, inf b, zero a, zero b, denormal/unnormal a, b, both); `JDISP` branches to `BADDR + DIDX` (16-aligned table). | One word instead of 7-9 sequential class tests in every special-operand case. |
| D11a | **Routine modes** (`FX_MODE`: subtract, swap, destination ST(0) / ST(i) / ST(i) + pop; cleared when a command is accepted) and the routine end word `FX_END` (stack write to that destination, pop, result port, done). | One add/sub routine serves all 18 encodings of FADD / FSUB / FSUBR (register forms of D8/DA/DC/DE, memory forms of D8/DC) and ends without a return: the entry is two words (`FX_MODE` + branch when no operand is special, dispatch word). |
| D11b | **Operands flow straight from the stack ports into the datapath**: `ASEL`/`DINA` (A operand of ALU, shifter, LZC, round logic and multiplier = data-in A), `SHB` (shifter low word = ALU B input). | Alignment, add and normalise of two normal operands without any load cycle: FADD/FSUB 12.5 cycles average, 27 maximum. |
| D11c | **f32/f64 -> ext80 converters cover every operand class** (normal, zero, denormal normalised in one step with a 23/52-bit leading-zero count, infinity, NaN with the quiet bit forced) in two semantics: FLD, and the arithmetic operand (`num`: an exponent-all-ones operand is the plain number 1.f * 2^emax, no IE - the reference converter + NORMRD steps); `WD_CVT64R` rounds the 53-bit significand to 24 bits by CW.RC (PC = 24 operand rounding) with the exponent carry. | FLD m32 2-3 cycles, FLD m64 3-4 cycles (budget 4); the memory-form arithmetic entries convert the operand in one word instead of 3-14. |
| D11d | **Round-pack support**: `FFLAGS` (PE <- SF1, UE <- SF1 & SF2 unless the masked denormalised significand was all ones and rounds up to the smallest normal), `WD_ASSEMBLED` with `amode` (precision mask, zero significand -> exponent 0, underflow mode -> exponent = integer bit, tiny with UM clear -> e + 0x6001), `BSEL_LSB` / `BSEL_PCMASK` / `DIN_PCLOW` at the `CW.PC` position, `BC_RUP` / `BC_ANY`. | The round-pack subroutine is one copy for the three precisions (plan: three) and takes 6 cycles (9 with denormalisation). |
| - | **ALU**: `ADDE` / `SE` subtract iff the operation is an effective subtraction (sign a ^ sign b ^ subtract mode), `NOR` (all-ones test of the significand); `ADD2`, `SUB2`, `NEGC`, `DEC` dropped (2A = A + A through `BSEL_RB` on the same register, +-1 through `BSEL_IMM`). `BSEL_SHK` = 1 << (WRF[B][5:0] + 4) replaces the planned `K` field. | Same resources, one routine for add and subtract. |
| - | **Shifter amount 12 bits signed** (immediate, SHREG saturating at -2048 / +2047, -LZC registered, SF[k] ? 1 : 0; since step 5 the immediate is stored as the window start, D22); `LIMB` dropped. (ALU result and same-word LZC were built first and removed again - 47.10.) | Normalise with the count of the previous word (`SH_NEG_LZC`); the 136-bit pair is addressed with one number. |
| - | **Not built, bits reserved** (`D2`, `WE2`): second WRF write port; `LP` loop-counter control (the `IO_LOOP` register exists, loops count in a WRF register with `BC_NZ`); `IDX` register / +index addressing (static addresses suffice for the fixed f128 limb layout); `SHSRC` (products reach the shifter through WRF and `BSEL_PLO`/`PHI`). | To be revisited when FMUL and the f128 microcode are written. |
| D09e | **Capture in the same word as the register operand** (assembler, step 5): `ca=` / `cb=` may name the ALU / multiplier A operand of a word that captures a new value with `cap=` (`din_a=` is then the capture source only, the register operand stays as named; no `alu=` in such a word). The capture registers are non-blocking in the core and the capture path is the one the entry words already use (control store -> stack -> data-in multiplexer -> capture register). | FMUL: the MUL word reads CA as the multiplicand and captures an exponent into it in the same word - no load word. |
| - | **`SH_IMM` stores the window start** (RTL + assembler, step 5, D22): the first cut zero-extended the documented "signed offset" immediate, so a negative amount (a left shift of the A operand) arrived as +124 - no routine of steps 1-4 had used one; the sign-extending adder that fixed it measured +98 LUTs / -0.07 ns, so the assembler now stores amount + 68 in `IMM[6:0]` and the RTL has no adder (A/B measurement in 49.5). | FMUL takes the high half of the product out of the shifter's A-word position with the window start 4 (`imm = -64`); the microcode source of the existing words is unchanged. |
| - | **Round-pack: the sign decides the directed overflow mode** (microcode, step 5): the masked-overflow path tests the sign first (negative: RN / RD -> infinity; positive: RN / RU), at most three test words instead of five. | Overflow with RC != RN: 12 -> 8 words in `rp` (shared by the add and the multiply). |
| D09f | **Single-register opcodes through indexed slot tables; the decode = the manual's opcode table** (2026-12-07/08, D26): `slots("e_ded8", ["illegal", "fcompp"] + ...)`, `e_dae8` (DA E9 FUCOMPP), `e_dfe0` (DF E0 FSTSW AX), `D9 D1` reserved; the DA register-form arithmetic / compare entries and the DC register-form compares removed. | 0 mis-decodes over all 2048 FOPs (`tools/i387_table.py --v2`); no LUT, no cycle. |
| - | **`fldm64` in two words, `cvtm64` in one** (D25): the operand is converted exactly at every PC and registered in memc. | FLD m64 3 -> 2 cycles, the m64 memory forms of the add family up to 9 cycles faster; the converter loses its 24-bit rounder. |
| - | **Denormal memory operand on either stack port** (49.8): `a_den` carries the raw-encoding term too (`arg_mem && amc`). | FSUBR / FSUBRP / FSUBRS m32 / m64 with a denormal operand and a normal ST(0) raise DE (they did not). |

**Conditions as built** (`BCOND`; 70 codes after step 4, renumbered in
47.10): flags Z/NZ/S/NS/C/NC/JAM/NJAM/ STK/NSTK/LZ0/NLZ0, CW.RC, CW.PC,
unmasked UM/OM/PM/IM/DM/ZM, class test, comparator GT/EQ, iterative unit
R0/NR0, SF[i]/NSF[i], round increment RUP/NRUP, inexact ANY/NANY,
iterative unit busy, f32/f64 operand classes, operand signs and integer
bits, tags empty, effective subtraction, `NOSPEC` (both operands normal),
`ZS` (Z or S: tiny exponent), `ADJ` (C or NS: the frame needs a fix),
`NEGM` (effective subtraction with borrow: the frame is negative), `CARRY`
(carry out of an effective addition), `M64INEX` (f64 operand inexact at 24
bits), `UFLM`, always.

**Lessons from the bring-up (tooling and structure)**

* iverilog evaluates a function that reads module signals inside a
  continuous assignment only when its *arguments* change: the first
  data-in multiplexer silently delivered stale values.  Data-in muxes are
  `always @*` case blocks.
* A bit position must have its own define: ``` `FUC_IMM + 8 ``` applied to
  the range `78:63` is the 6-bit slice `78:71`, not bit 71 (the call level
  selected the wrong link register for a while).
* The exception flags of a word see the sign flags *before* the word's own
  SF update.
* A `CALL` whose condition is false falls through to NEXT, which is also
  its return address: an entry cannot skip a call and continue in the next
  word.  Entries use a conditional branch; routines end with `FX_END`.
* Verilator (`--lint-only -Wall`) reports width errors that iverilog
  accepts silently (the f32/f64 result concatenations were 32 and 67 bits
  wide); it does not report a use-before-declaration of equal width, which
  iverilog refuses to elaborate and Xilinx would tie to 0 - both compilers
  are kept as gates.
* Stack port code 6 (memc) collides with ST(6) when the index comes from
  `fop[2:0]`: the memc selection is a separate flag (explicit code 6, or
  the argument of a memory form).
* Shift-amount and sign-flag conventions are easy to get wrong in the
  microcode and are cheap to catch with single-vector traces
  (`/work/fpuwork/v2/dbg.sh`); several "datapath" mismatches were
  microcode errors (port index not set on a test word, A operand of the
  shifter left at a stale register, zero result written from memc).

### 47.10 Timing-driven amendments (after the first timing estimate)

The first place-and-route estimate of the v2 core (49.3) missed the
133 MHz period by 5.1 ns.  All failing paths started at the control store
output and ended at its address inputs - the microprogram branch loop:

```
control store -> stack address decoder -> stack LUTRAM -> data-in mux ->
ALU / shifter -> flags -> condition select -> next address -> control store
```

The synthesiser shapes this loop freely; it built 24-36 logic levels with
7-9 ns of routing, and an untimed synthesis (the LUT metric flow) is not
even driven by it.  The loop therefore has to be short *by construction*,
not by luck: the amendments below remove whole path classes from the
netlist (they no longer exist for static timing) instead of shortening
them.  Every one of them is a rule the microcode has to follow, and the
assembler enforces it.

| id | amendment | removed path class |
|---|---|---|
| T1 | **The shifter has no flags.**  FL describes the ALU result only (Z, S, C); the shifter output is registered in the same word (WRF, `Y_r`, JAM, STK) and tested from the register in the next word.  `fjam` is the JAM register. | control store -> stack -> shifter -> JAM / zero -> condition -> control store |
| T2 | **The ALU operands are registers only** (WRF, CA / CB, `Y_r`, PROD, immediates, register-backed data-in sources).  The A side has no data-in path into the ALU at all; the B side keeps the stack-port sources out of the ALU's data-in multiplexer (`din_fb`), they only feed the capture register CB, the shifter low word and the write-data pass.  The assembler rejects `alu=` with a stack-port operand.  (A first cut gated FL instead; that leaves the path in the netlist for static timing - it cannot know the gate is closed - and it stayed the worst class at 8.0 ns.)  What a routine does instead: capture the operands (T3), compare / classify them with the hardwired engines (`BC_CLS`, `BC_GT`, `BC_EBLT`, operand bits), shift them, or load them into the WRF (T8a). | control store -> stack -> data-in -> ALU -> flags -> condition -> control store (measured 12.3 ns untimed, 8.0-10.4 ns timed) - the path no longer exists |
| T3 | **Capture registers CA / CB** (`CAP`: 1 CA <- data-in A, 2 CB <- data-in B, 3 both; a swap-mode FX_MODE word captures with the new mode, so CA is always the "a" operand) selectable as A operand (`ASEL2`/`ASEL`: 2 CA, 3 CB) and as BSEL operand (`BSEL_CA`, `BSEL_CB`).  They are the "second write port" of the WRF in the only form that was ever needed: a side-band copy of the data-in multiplexers while the word does its ALU / shifter work.  The reserved `D2` / `WE2` bits are used for them. | (enables T2 without a cycle: the add routine captures both significands in its entry word) |
| T4 | **Late and early conditions.**  Codes 1..15 (`Z NZ S NS C NC RUP NRUP ANY NANY ZS ADJ NEGM FIX CARRY`) depend on the ALU result of the word or on the round bits of its A operand and have their own small multiplexer (`cond_late`: one 16 : 1 multiplexer of precomputed leaves, selected by FL and the code); everything else is selected early (`cond_early`) from registers, control-word bits and operand bits.  With FL = 0 the late codes see the registered flags.  The target of a taken branch (`blink` / dispatch / branch address) is formed while the condition is still evaluated, so that the condition meets the next address in one multiplexer level. | (keeps the late multiplexer at three levels instead of a 70-way case) |
| T5 | **The effective-subtraction flag is SF[7]**, set with `SFOP_EFFSUB` (live sign bits) one word before the add; `ALU_ADDE` / `ALU_SE`, `BC_NEGM`, `BC_FIX` and `BC_CARRY` read it.  `BC_EFFSUB` / `BC_NEFFSUB` stay live.  The adder's operand control (swap, invert A-side, invert B-side, invert carry) is a function of the word and SF[7] only and folds into the adder's LUTs. | stack sign bits -> adder control (the adder waited for the stack read) |
| T6 | **Hardwired exponent comparator** `BC_EBLT` / `BC_EBGE` (15-bit unsigned compare of the two stack exponents) and **working-exponent test** `BC_TINYB` / `BC_NTINYB` (WRF[B] <= 0 as a signed exponent: the round-pack entry test, the exponent is read on the WRF B port while the A port carries the frame). | (the exponent order test and the round-pack tiny test no longer need same-word flags of stack operands; the round pack needs no caller flags at all) |
| T7 | **Shift amount sources are registers and immediates only**, stored pre-biased: `SHREG` is written with both of its window starts (right shift of the low word / left shift of the A operand, saturated to 0..255), the LZC with its window start, the immediate *is* the window start (`IMM[6:0]` = amount + 68, D22; at step 4 it was a signed offset through a constant adder), `SF[k]` is 1 or 0 - no adder or comparator sits between the control store and the shifter stages.  `SH_ALU` (ALU result of the same word) and `SH_NEG_LZCN` (count of the same word) are not implemented (assembler error).  The leading-zero count is taken *every* word into `lzc_r` from the A operand of the shifter, so a word gets the count of whatever the previous word had there - the microcode has to mind intervening words (the entry, dispatch and table words of the add routine each carry the operand whose count the next handler needs; a load rewrites it). | control store -> stack -> ALU -> shift amount adder / saturator -> shifter -> WRF / I/O register (11.0 ns measured; the constant adder of the immediate went with D22) |
| T8 | **I/O registers take the ALU result only**; the shifter output (`WSRC`) can be written to the WRF only (assembler error otherwise). | stack -> shifter -> `IO_SHREG` saturator etc. (8.5 ns measured) |
| T8a | **Write-data pass** (`FUC_WDPASS`): a word with `din=` / `din_a=` and a destination but no `alu=` writes the data-in value straight into the WRF entry or I/O register (no ALU operation, no flags).  The assembler emits it for every plain load. | (loads from the stack ports stay one word although the ALU no longer sees them) |
| T9 | **The stack write data never comes from a data-in operand**: `WD_ASSEMBLED`, `WD_F32`, `WD_F64` take the frame from WRF[A] (assembler: no `din_a=` / `ca=` / `cb=` with these). | control store -> stack -> assembled result (exponent zero test, adder) -> stack file / tag word (9.7 ns measured) |
| T10 | **Multiplier operands are registered**: `MUL` latches A and B into MA / MB (mapped onto the DSP A / B registers); `PROD` follows in the second word after.  The DSP array was behind the operand multiplexers (10.8 ns measured; 5.4 ns of it DSP delay). | control store -> stack -> multiplexer -> DSP array -> product register |
| T11 | **Structured priority encoders and normalisers** (`fpu_msb`, `fpu_norm` in `fpu_core.v`, unit-tested by `tools/run_unit.sh`): chunks of 6 bits decoded by one LUT6 per output bit, selected by a priority tree (2-4 levels); the normalisation shifter is a three-stage 4:1 network like the main shifter.  The behavioural `for (i ...) if (x[i]) r = i` loops of the f32 / f64 converters synthesised to 16 levels (6.4 ns).  The m64 round-to-24 (`WD_CVT64R`) works on the *registered* operand in memc (`WD_CVT64` + `FX_MEMC` one word before; `BC_R24` / `BC_NR24` select it; `WD_CVT64R` raises PE itself when inexact). | mem_r -> encoder -> shifter -> rounding adder -> stack file / tag word (12.2 ns measured) |
| T12 | **The tag of the stack write data is selected per write mode** (one `case` over the write modes in the core): the stack-port modes from the port fields (the sign / quiet variants keep the exponent field; "infinity form" is special), the register-backed modes (`mem`, the f32 / f64 converter outputs, `memc`, `xtmp`, the operand file, the constants) from tags formed on their own sources, the assembled result from the WRF fields without its exponent adder (in the 15-bit field `rwb + 0x6001` is 0 / 0x7FFF exactly when `rwb` is 0x1FFF / 0x1FFE).  The 80-bit write-data multiplexer is not in the tag path, and the aux-port stack write takes `tagof(aux_wdata)` (a register), not the tag of the stack write-data multiplexer.  (Since D28 the six stack-port modes share one modified port bus and one tag, `tag_st`.) | stack -> write-data multiplexer (modes) -> tag compare -> tag word (8.2 ns measured); WRF -> assembled exponent adder -> tag compare -> tag word (0.149 ns slack after T1d) |
| T13 | **Registered stack address table**: `adr_tab[i] = TOP + i`, rewritten when TOP changes; a port address is one multiplexer of its entries (literal index / argument index, port code and swap mode), and every `TOP + i` of the top level (stack write address, tag-word field tests, FXCH source) reads the table as well - no index decoder or adder sits between the control store and the stack file or the tag word. | control store -> index decoder / adder -> stack file (shortens the front of every stack-sourced path by about 0.5 ns); control store -> adder (carry chain) -> tag word (0.126 ns slack at T1f) |
| T14 | **No same-word zero test.**  `BC_Z` / `BC_NZ` / `BC_ZS` always read the registered flags (with FL the assembler rejects them).  The zero flag of the ALU result sits behind a second carry chain after the adder's own, and no routine of steps 1-4 used it: every live-flag branch tests S, NC, NEGM or FIX, whose sign and carry come off the top of the adder's carry chain.  The path existed only because the condition multiplexer had a Z input - the worst class of the T1f place-and-route (+0.057 ns) was a path no microword ever takes.  Should an iteration loop later need a same-word zero test (FPREM, FDIV), the upgrade path is an equality comparator on the operands (for a subtraction `x - y = 0` iff `x == y`) running in parallel to the adder's carry chain - not the serial zero chain. | ALU -> result multiplexer -> zero carry chain -> condition -> control store (T1f: +0.057 ns, the worst class) |
| T15 | **The sticky bit (JAM) is formed alongside the shifter stages**: 4-bit chunk ORs of the first stage output (`c4`), from them the 16-bit chunks `c16` of the second stage output selected by `s2`, from those the groups that stages 3 and 4 shift out and the window groups - instead of reducing the 64 / 128 bits behind the last two stage multiplexers.  The sticky bit arrives with the shifted window. | stage 3 / 4 multiplexer -> 64 / 128-bit OR tree -> JAM register / WRF (+0.065 ns at T1e -> +0.144 ns at T1f) |
| T16 | **Shannon expansion of `cond`/`do_br` on `(sn, cn)` + `BSEL_RB` final 2:1 mux** (Step 7, 49.12): the 4 early cofactors `br00..br11` (kept) and `br_target` (kept) are computed in parallel with the 68-bit adder, so `(sn, cn)` pass through 1 `LUT6` (`do_br`) + 1 `LUT5` (`raddr`) into `RAMB36E2.ADDR` instead of 6 LUT levels; `BSEL_RB` (`rwb`) enters at the final 2:1 mux level of `b_in` instead of behind the 10-way / `din_fb` tree. | `uw -> wrf1 -> b_in -> ALU CARRY8 -> cond_late -> do_br -> uw` (-0.022 ns -> +0.098 ns, AND -176 Default/none / -96 Default/full / -279 routed LUTs) |
| T17 | **Early-only `fcond` for exception flags and unmasked suppression** (Step 9, 49.14): `fcond` in `fpu80487.v` reads `cond_early` (never `cond_late` / live ALU `(sn, cn)`), enforced by `tools/fpu_isa.py` (late `fcond=` with `fl=True` is an assembly error). | `ALU CARRY8 -> cond_late -> fcond -> fl_*_n -> supp_* -> stack WE / tag word / TOP` (never enters the netlist; 7.5 ns gate closes at WNS +0.049 ns, WHS +0.044 ns) |

**Microcode conventions that follow from T1-T15** (all checked by
`tools/fpu_isa.py`):

* An ALU operand is a register (WRF, CA / CB, `Y_r`, PROD, immediate,
  `DIN_LZC`, `DIN_SHREG`, `DIN_PCLOW`, `DIN_MEM_*` ...).  A stack-port
  operand is captured with `cap=`, shifted (`shb` with `din=`), loaded with a
  write-data pass, or compared / classified by the hardwired engines
  (`BC_CLS`, `BC_GT`, `BC_EBLT`, operand bits) - never an ALU operand.
* The add routine: entry word = `FX_MODE` + capture of both exponents (CA =
  ea, CB = eb; the FX_MODE word captures with the new swap mode) + fast-path
  branch; word 1 = `SHREG = CA - CB` on the capture registers, order by
  `BC_EBLT`, `SF7 <- SFOP_EFFSUB`; word 2 = alignment shift with the other
  operand straight from its stack port as the shifter low word and the
  capture of X's significand into CA; word 3 = add with `ca=True` and the
  same-word `BC_NEGM`; then flags from registers.  Exponents reach the ALU
  only through loads into T4 (`e = e + 1` is two words in the direct path,
  `e = e - LZC` three).  The WRF copy of the path (denormal handlers) takes
  the order test from the subtraction itself (`BC_S`) and sets `SF7` in the
  handler's last word.
* The round pack (`rp`) needs no flags from its caller: `BC_TINYB` on
  `b=W_T4`.  Exponent words set `SF4` with `SFOP_CLR` when the exponent
  cannot be negative and with `SFOP_S` on the subtraction `e - LZC`.
* `lzc_r` is rewritten every word from the shifter's A operand: the
  denormal handlers shift the operand whose count is in `lzc_r` before any
  load, and the direct path's `e = e - LZC` is T4 <- e (B side), shift,
  T4 <- T4 - LZC.
* Immediate shift amounts are 7 bits signed; larger amounts go through
  `SHREG`.  `WSRC` writes only to the WRF.
* Live flags (FL) are for sign and carry tests (`S NS C NC NEGM FIX CARRY`):
  they come off the top of the adder's carry chain.  A zero test (`Z NZ ZS`)
  reads the registered flag, i.e. the word after the operation (T14).

**Timing flow** (`tools/synth/`): `synth_fpu_timed.tcl` elaborates the
design (`synth_design -rtl`), defines the clock and synthesises - so the
synthesiser is timing-driven, which the non-project flow otherwise cannot
be told before a design is open - and writes `synth.dcp`; `timing_fpu.tcl`
opens that checkpoint, constrains (clock period, zero maximum input /
output delays, 1 ns minimum input delay: with zero on the min path every
input -> register path reports a hold violation - the T1e "WHS -0.077 ns"
was that artefact, not the design) and runs opt / place / phys_opt / route
with the Explore directives, then reports the summary, the 30 worst paths and the worst
path per endpoint pin (`timing_uniq.rpt`, classified by
`timing_classes.py`).  `run_timing.sh` does both steps and retries place
and route.  The LUT metric flow (`synth_fpu.tcl`) is unchanged: untimed,
`Default`, no flattening.

Two tool problems on this machine, both worked around in the scripts and
worth knowing:

* Vivado 2020.1 segfaults *after* `route_design` and `launch_runs` in its
  WebTalk host-information scan (`XilReg::Utils::GetHostInfo` ->
  `udev_enumerate_scan_devices`, see the `hs_err_pid*.log` stack: the
  router itself has completed; heap mismatch between Vivado's allocator and
  the libudev code).  `libXil_lmgr11.so` dlopen()s `libudev.so.1` and
  dlsym()s the functions, so an `LD_PRELOAD` stub does not intercept it;
  `tools/synth/fakeudev/libudev.so.1` (`fake_udev.c`, built with the system
  gcc: `gcc -shared -fPIC -Wl,-soname,libudev.so.1 -o libudev.so.1
  fake_udev.c`) is put first with `LD_LIBRARY_PATH` by `run.sh` /
  `run_timing.sh` and answers the scan with an empty device list - design
  results are not affected.  `run_timing.sh` keeps a retry loop for place
  and route.
* iverilog searches the current directory before `-I` for `` `include ``:
  started from `rtl/fpu` the trace runner picked the pre-v2 `fpu_def.v`
  and every `FUC_` macro expanded to nothing.  `run_trace.sh` now compiles
  from the DUT directory; always delete the old trace directory before a
  comparison (`cmp_trace.py` cannot tell a stale trace from a fresh one -
  a "passing" comparison of stale traces cost an hour).

---

## 48. Implementation plan

### 48.1 Stages and gates

| stage | content | gate to pass before the next stage | expected LUTs |
|---|---|---|---:|
| 1 | Single-clock top level (command FSM, LUTRAM stack, tag word, aux port, RES) around the existing engines; `fpu_clk` removed from the module and from `execute.v`; trans fixes 2 and 3 of section 46.4 applied. | Differential vs `baseline_fixed` on all non-trans files; golden on the 8 trans files (0 failures after the fixes); stock `fpu_test.py` groups pass; synthesised and measured. | ~25k |
| 2 | Microcode infrastructure: `tools/fpu_ucode.py` (assembler, entry ROM), `fpu_seq.v`, `fpu_core.v` (WRF, ALU, shifter, LZC, IU, multiplier interface, DIN, flags), I/O registers. | Core unit test (`tools/tb_core.v`): every ALU op, shifter mode, IU mode and flag compared against a Python model on random operands; synthesis of the core alone. | (no change); timing gate (48.5): after the first microcoded opcode the standalone core places and routes at the 7.5 ns period with WNS >= 0 |
| 3 | Microcoded f128 engine and the eight transcendentals; `fpu_trans.v` deleted; `fpu_micro_alu.v` reduced to what the remaining engines need. | Golden: 0 failures on 48,000 trans vectors + a second seed; FPREM/FPREM1 golden; cycle counts <= 4x reference; all other gates unchanged. | ~12k |
| 4 | Microcoded ext80 arithmetic, conversions, BCD, compare/classify, round-pack and data movement; entry ROM replaces the decoder; delete `fpu_alu.v`, `fpu_cvt.v`, `fpu_round.v`, `fpu_cmp.v`, `fpu_micro_alu.v` and the unused helpers. | Differential vs `baseline_fixed` (all non-trans files, full state incl. `result`); stock groups `arith,math,data,compare,const,control,bcd` all pass; cycle counts <= 1.5x of section 46.2. | ~4k; timing gate after every bring-up step (48.5) |
| 5 | Residual trim; final regression; full-core synthesis; documentation. | All gates + full AO486 core synthesises with no errors and no critical warnings. | ~3k |

### 48.2 File plan

```
rtl/fpu/v2/        (the v2 files live in a sub-directory until stage 4
                     removes the pre-v2 RTL; the stage-1 file list stays in
                     rtl/fpu/ meanwhile)
  fpu80487.v        top: command FSM, entry ROM, stack, TW, SW/CW, aux, RES, helpers
  fpu_seq.v         control store, sequencer (uPC, LINK, LOOP, IDX, flags, conditions)
  fpu_core.v        WRF, ALU, shifter, LZC, IU, multiplier interface, DIN, I/O regs
  fpu_mul64.v       64x64 DSP multiplier (kept)
  fpu_opfile.v      128 x 192 operand file (single read port)
  fpu_def.v         shared macros: contract constants, microcode field positions
  fpu_ucode.hex     control store image     (generated)
  fpu_entry.hex     entry ROM image         (generated)
  fpu_opfile.hex    coefficients/constants (generated)
rtl/fpu/tools/
  fpu_ucode.py      microcode assembler + operation library (source of truth)
  gen_opfile.py     operand-file image generator
  tb_trace.v, gen_stim.py, run_trace.sh, cmp_trace.py, golden.sh,
  find_hangs.py, goldstat.py, tb_core.v, core_model.py, gen_f128_vec.py
  synth/            standalone Vivado flow (fpu_files.tcl, synth_fpu.tcl, run.sh, census.py)
```

As built after step 4 (the list above is the planning version):

```
rtl/fpu/v2/
  fpu_def.v         contract constants + the 144-bit microword layout (parsed by the assembler)
  fpu_seq.v         control store (2048 x 144 BRAM), sequencer, four link registers, JDISP
  fpu_core.v        fpu_msb / fpu_norm helpers, WRF, capture registers CA / CB, ALU, shifter,
                    LZC, multiplier, IU, converters, I/O registers
  fpu_opfile.v      128 x 192 operand file
  fpu80487.v        single-clock top: command FSM, LUTRAM stack, tag word, SW/CW, aux, RES,
                    entry function, operand classes / DIDX, comparator, FXAM, conditions
  fpu_entry.v       opcode -> entry address function        (generated)
  fpu_ucode.hex     control store image                     (generated)
  fpu_opfile.hex    coefficients/constants                  (generated)
rtl/fpu/tools/
  fpu_isa.py        assembler library (fields, encodings, listing, timing rules)
  fpu_ucode.py      microprogram (operation library; regenerates the three files above)
  tb_trace.v, gen_stim.py, run_trace.sh, cmp_trace.py, cyc_table.py, golden.sh,
  find_hangs.py, goldstat.py
  tb_fpu_msb.v, run_unit.sh     RTL unit test (priority encoders / normaliser)
  synth/            fpu_files.tcl (pre-v2), fpu_files_v2.tcl (FPU_FILES=), synth_fpu.tcl +
                    run.sh (LUT metric, untimed), synth_fpu_timed.tcl + timing_fpu.tcl +
                    run_timing.sh (timing-driven synthesis, place and route, reports),
                    timing_classes.py (path classes), census.py
```

Deleted at the end of stage 4: `fpu_trans.v`, `fpu_micro_alu.v`,
`fpu_alu.v`, `fpu_cvt.v`, `fpu_round.v`, `fpu_cmp.v`, `fpu_cdc.v`,
`fpu_scratch.v`, `fpu_microcode.v/.hex`, `fpu_csh128.v`, `fpu_lzc257.v`,
`fpu_add258.v`, `fpu_stackfile.v`, `fpu_coeff.hex`, and the already dead
`fpu_f128.v`, `fpu_muldiv.v`, `fpu_alu_dp.v`.  `CoreTCL/scripts/add_ao486_sources.tcl`
and `CoreTCL/Makefile` are updated in step.

### 48.3 Bring-up order of the microcode

Each step is a complete pass through the gates before the next starts:

1. data movement and constants (stack paths, RES, tags, TOP, aux);
2. control words (FNINIT, FNCLEX, FLDCW, FSTCW, FSTSW, FNOP, FINCSTP,
   FDECSTP, FFREE, FSETPM, reserved opcodes);
3. compare / FTST / FXAM;
4. FADD/FSUB/FSUBR and pop/register/memory forms (the round-pack
   subroutine is developed here and reused everywhere);
5. FMUL; 6. FDIV and FSQRT (IU); 7. FPREM/FPREM1;
8. FRNDINT, FSCALE, FXTRACT; 9. FLD/FST real and integer forms;
10. FBLD/FBSTP;
11. f128 primitives, unit-tested against expected values generated with the
    Bochs softfloat library (`tools/gen_f128_vec.py` + a small C++ driver);
12. F2XM1, then FYL2X/FYL2XP1, then FPATAN, then the trig group, each on
    the golden gate with 6,000 + 6,000 vectors (two seeds).

### 48.4 Test plan

| level | tool | pass criterion |
|---|---|---|
| core primitives | `tools/tb_core.v` + `tools/core_model.py` | random ALU/shifter/IU/LZC operations bit-identical to the Python model |
| f128 primitives | `tools/gen_f128_vec.py` + `tb_f128.v` | bit-identical (sign, exponent, significand) to softfloat `f128_mulAdd/mul/add/sub/div` on >= 100k random operands incl. cancellation and huge exponent differences |
| transcendentals | `tools/golden.sh` on `trans_*.hex` (two seeds) | 0 `GOLDFAIL`, 0 `HANG` |
| all other opcodes | `tools/run_trace.sh` + `tools/cmp_trace.py` vs `baseline_fixed` | identical TRACE lines for every vector (state incl. `result`) |
| IEEE arithmetic | skill `fpu_test.py` groups `arith,math,data,compare,const,control,bcd` | all PASS (46,464-vector TestFloat sets included) |
| cycles | `cmp_trace.py --cycles` + a per-op maximum report | within section 46.2 |
| area | `tools/synth/run.sh` (Default none / Default full / AreaOptimized_high full) | <= 15,000 Default (ceiling, less is better); recorded in section 49 |
| integration | full AO486 core synthesis + `report_utilization` | no errors, no critical warnings, core <= 70,560 LUTs |

### 48.5 Measurement protocol

* Standalone `fpu80487` synthesis on `xczu3eg-sfvc784-1-e`, out of context,
  same source list as the CoreTCL project (`tools/synth/fpu_files.tcl`).
* Three runs per measurement: `Default none` (attribution),
  `Default full` and `AreaOptimized_high full` (official numbers).
* LUT attribution by `report_utilization -hierarchical` plus the primitive
  census grouped by signal root (`tools/synth/census.py`).
* Cycles: `CYCLES` lines of the trace testbench (per opcode maximum).
* Timing (added after 49.3): `tools/synth/run_timing.sh <tag> 7.5 Default`
  = timing-driven synthesis (`synth_fpu_timed.tcl` -> `synth.dcp`) and
  place / route from that checkpoint (`timing_fpu.tcl`: clock period 7.5 ns
  = `clk_sys` 133.332 MHz, zero maximum input and output delays, 1 ns
  minimum input delay for the hold analysis, Explore directives); gate:
  WNS >= 0 and WHS >= 0 on the internal paths with 0 critical warnings.  `timing_uniq.rpt` (worst path per endpoint pin)
  is classified with `timing_classes.py`; a path class is removed by
  construction (47.10), not tuned.

### 48.6 Risk register

| risk | impact | mitigation |
|---|---|---|
| Microcode bugs in rarely used encodings (pseudo-denormals, unnormals, unmasked exceptions) | wrong result or flag | differential comparison on 296k random vectors incl. all classes; stock exact/TestFloat suites; every mismatch is minimised with `find_hangs.py`-style bisection |
| A non-trans opcode misses its 1.5x cycle budget | budget violation | per-op maximum report; optimise the microprogram first; a small hardwired helper (like D11) is the fallback for that op only |
| Timing: shifter/ALU path too long at 133 MHz | frequency | **materialised after step 4** (WNS -5.1 ns, 49.3): the branch loop is closed by construction with microcode rules that are enforced by the assembler (T1-T15, 47.10) - T14 removes the same-word zero test, a path no microword used; timing-driven synthesis flow with a path-class report after every step; the timing gate (WNS and WHS >= 0 for the standalone FPU at 7.5 ns) runs with every bring-up step; results 49.4.  A rule that a later routine cannot keep (e.g. a same-word zero test in an iteration loop) is met with hardware for that one case (parallel operand comparator), not by reopening the loop |
| LUTRAM inference differs between Vivado and Quartus | area/portability | explicit three-bank stack / two-copy WRF written in the inferred idiom; `ram_style`/`ramstyle` attributes; verify in both tools when the Quartus flow is available |
| BRAM inference of the wide control store | synthesis error or LUT fallback | 128-bit x 1024 in four 32-bit slices, `rom_style = "block"` |
| `$readmemh` path resolution | simulation mismatch | images next to the RTL; run `vvp` from the DUT directory; Vivado resolves relative to the source file (already the case for the operand file) |
| Loss of scratch data (sandbox reset) | lost time | everything under `/work/fpuwork`, tools in the repo |

### 48.7 Rules for keeping or reverting a change

1. A change is kept only if all gates pass.
2. A temporary LUT increase is tolerated only inside a stage whose end
   state is lower, and is recorded in section 49 with its reason.
3. Failed experiments stay recorded (what was tried, why it was reverted)
   so they are not repeated.

### 48.8 AO486 integration

* `rtl/ao486/pipeline/execute.v`: remove the `fpu_clk` connection.
* `CoreTCL/scripts/add_ao486_sources.tcl`: new file list (48.2).
* `CoreTCL/Makefile`: dependency list includes `fpu_ucode.hex`,
  `fpu_entry.hex`, `fpu_opfile.hex`.
* The glue (`rtl/ao486/fpu_glue.v`) is unchanged: the command handshake,
  busy/done timing (done in the last microcode cycle, busy until the next
  cycle) and the aux port behave as before.
* A separate FPU clock would require re-introducing a CDC handshake; this
  is out of scope by D01 and documented as a deliberate trade-off.

---

## 49. Progress log

### 49.1 2026-12-05 - plan reset, measurement and tooling

* Baselines measured (46.1).  Harness built (46.5) and run on the pre-v2
  RTL: 296,048 vectors; four defects found (46.4).
* Sandbox `/tmp` was wiped once; tools moved to `rtl/fpu/tools/`, scratch
  to `/work/fpuwork/`.
* Design decisions and the implementation plan recorded (sections 47-48).
* Next: stage 1 (single-clock top level).

### 49.2 2026-12-06 - stage 1 complete (single-clock top around the old engines)

* `rtl/fpu/fpu80487.v` rewritten as a single-clock top: LUTRAM stack,
  per-field tag word, aux port, sequencer IDLE -> DISP -> WAIT -> WB -> DONE;
  `fpu_clk` removed from `execute.v`; dead dual-clock files moved to
  `/work/fpuwork/removed_pre_v2/`.
* Two synthesis defects found and fixed on the way (both invisible in
  simulation):
  * `fpu_micro_alu.v` drove one register from two always blocks
    (200 critical warnings, Synth 8-6859/6858);
  * the tag word `tw` was driven by the sequencer reset *and* the tag block.
    Vivado resolved that by **preserving the constant driver**, i.e. the
    netlist held `tw = 0xFFFF` for ever.  Fixed in the file and in the
    generator (`build_stage1_top.py`).
  Lesson recorded: the earlier 27,736-LUT figure was measured with those
  multi-driver nets (constants propagated through them).  Only warning-free
  runs count.
* Final stage-1 synthesis (`/work/fpuwork/synth_stage1_final.log`):

  | run | LUTs | FFs | CARRY8 | DSP | critical warnings |
  |---|---:|---:|---:|---:|---:|
  | Default / none (metric) | **29,135** | 9,731 | 1,119 | 16 | 0 |
  | Default / full | 29,819 | 9,386 | 1,119 | 16 | 0 |
  | AreaOptimized_high / full | 28,185 | 9,324 | 1,123 | 16 | 0 |

  Baseline Default/none was 32,368 -> stage 1 saves 3,233 LUTs (10 %).
* Gates: all 87 trace files identical to the reference (296,048 vectors,
  re-run after the `tw` fix), 71/71 non-transcendental opcodes PASS
  (`reg_s1c`).  Golden status unchanged (trans 16,488/48,000,
  FPREM 20,970/54,000 failures) - stage 1 changes no arithmetic.
* Cycles after stage 1 (max per opcode, cycles): FABS 3, FADD/FADDP/FADDS 30,
  FSUB family 30, FMUL family 15, FDIV family 84, FSQRT 82, FPREM/FPREM1 89,
  FRNDINT 15, FSCALE 17, FXTRACT 30, FCOM family/FTST 4, FXAM 4, FLD/FST/FSTP
  3, FXCH 4, FLD const 3, FLD m80/FSTP m80 3, FLD m32/m64 19, FST(P) m32/m64
  7, FILD 19, FIST(P) 7, FBLD 37, FBSTP 70, state ops 3.  Every command is
  40 cycles faster than pre-v2 (one clock, no CDC frames); only FILD32
  (19 vs 18) and FLD m32/m64 (19 vs 4) are over the 80487 budget, both
  fixed by the microcode (fast converter, 19 -> 3-5 cycles).

### 49.3 2026-12-06 - v2 microcoded core; bring-up steps 1-4 (data movement, control words, compare, FADD/FSUB)

* **Built** (`rtl/fpu/v2/`): `fpu_def.v` (microword layout - the single
  source of truth, parsed by the assembler), `fpu_seq.v` (2048 x 144
  control store + sequencer, four link registers, class dispatch),
  `fpu_core.v` (WRF 16 x 68 LUTRAM, 68-bit ALU, 136 -> 68 funnel shifter
  with JAM, LZC, 64 x 64 DSP multiplier, iterative unit, f32/f64 operand
  converters, round support), `fpu_opfile.v`, `fpu80487.v` (single-clock
  top: LUTRAM stack, tag word, SW/CW, aux port, operand classes + dispatch
  index, comparator, FXAM, routine modes); generated `fpu_entry.v`,
  `fpu_ucode.hex`, `fpu_opfile.hex`.  Tools: `tools/fpu_isa.py`
  (assembler: labels, CALL2-4/RET2-4, implied stack-port index, listing),
  `tools/fpu_ucode.py` (microprogram, 500 words / 51 entry keys after
  step 4), `tools/synth/fpu_files_v2.tcl` + `FPU_FILES=` source-list
  switch in `synth_fpu.tcl` / `run.sh`, `tools/synth/timing_fpu.tcl` /
  `run_timing.sh` (place-and-route timing estimate of the standalone FPU).
* **Reorganisation during step 4.**  The first microcode (128-bit word,
  WRF load/operate/store style, one routine per encoding) was trace-exact
  on the FADD/FSUB register forms but averaged ~29 cycles (max 57) against
  the 30-cycle budget, FLD m32/m64 9-28 cycles against 4.  At one
  microword per cycle every operand load, class test and flag test is a
  cycle.  The core was reorganised with control bits and small hardwired
  helpers (section 47.9): operands straight from the stack ports into
  ALU/shifter/LZC, operand-class dispatch table, routine modes (one add/sub
  routine for all 18 encodings), hardwired f32/f64 conversion incl.
  denormals/specials and the PC = 24 operand rounding, round flags in
  hardware, one round-pack copy for all precisions.  Control store 1348 ->
  500 words; the pre-rework state is kept in `/work/fpuwork/backup_v2_a/`.
* **Reference semantics found while bringing up the memory forms** (now
  encoded in `fpu_ucode.py`): FLD m32/m64 treats exponent-all-ones
  operands as NaN/infinity (IE for sNaN) and rounds an m64 operand to 24
  bits at CW.PC = 24; the arithmetic/compare memory forms instead convert
  the operand like a plain number (an f32 "NaN" is 1.f * 2^128, no IE,
  bit-identical to the reference converter + NORMRD steps); DC memory
  forms write ST(0) (only the DC register forms target ST(i)).
* **Gates after step 4**
  * differential vs `baseline_fixed` (296,048 vectors): 37 files
    identical - every implemented opcode (data movement, control words,
    compare/FTST/FXAM, FLD/FST incl. m32/m64/m80, FADD/FSUB/FSUBR register
    and pop forms: 9 x 3000 vectors).  The memory-form stimulus was
    extended to all reg fields (`gen_stim.py --mem-only`, reference traces
    of the four `stim_mem_*` files regenerated): FADD/FSUB/FSUBR/FCOM/FCOMP
    m32 and m64 show 0 mismatches of their own
    (`/work/fpuwork/v2/regstat.py`); the files still differ as a whole
    because FMUL/FDIV/FDIVR memory forms are not implemented yet (40 files
    BAD, all unimplemented opcodes or their carry-over).
  * cycles (max / 1.5x budget): FADD/FSUB 27 / 30 (average 12.5), FLD m32
    3 / 4, FLD m64 4 / 4, FLD reg 1 / 6, FLD const 3 / 12, FLD m80 1 / 9,
    FST(P) 3 / 4, FSTP m80 1 / 9, FCOM 5 / 8, FCOMP 6 / 8, FCOMPP 4 / 8,
    FTST and FXAM 3 / 8, FXCH 3 / 4, FCHS 2 / 9, FABS 2 / 4, FLDCW /
    FSTCW / FSTSW 1 / 6, FNCLEX 2 / 10, FNINIT 2 / 26.
  * Verilator lint (`--lint-only -Wall`, unused-signal warnings excluded)
    clean; iverilog elaboration clean (use-before-declaration check).
  * skill `fpu_test.py --dut rtl/fpu/v2` on the 45 implemented opcodes
    (`/work/fpuwork/reg_v2_step4`, one process per opcode): 45 / 45 PASS -
    the nine FADD/FSUB forms with the 46,464-vector TestFloat sets each,
    the six compares with 46,451 vectors each, FLDM32 600, FLDM64 768.
  * Synthesis, standalone `fpu80487` on xczu3eg-sfvc784-1-e
    (`/work/fpuwork/synth/v2_step4_*`), all with **0 warnings, 0 critical
    warnings, 0 errors**:

    | run | LUTs | FFs | CARRY8 | DSP | RAMB36 |
    |---|---:|---:|---:|---:|---:|
    | Default / none (metric) | **6,585** | 1,322 | 78 | 16 | 10 |
    | Default / full | 6,471 | 1,322 | 78 | 16 | 10 |
    | AreaOptimized_high / full | 5,582 | 1,322 | 78 | 16 | 10 |

    Attribution (Default / none): `fpu_core` 5,157 LUTs (4885 logic, 272
    LUTRAM = the two WRF banks), top local 1,386 (stack LUTRAM 240, write
    and tag logic, operand classes, dispatch, comparator, FXAM, SW/CW),
    `fpu_seq` 42 (7 RAMB36 control store), operand file 3 RAMB36.
    Pre-v2 32,368 -> stage 1 29,135 -> v2 after step 4 6,585.

* **Timing estimate after step 4 - not met** (first measurement of the
  single-clock FPU at the ao486 clock; `tools/synth/run_timing.sh`, which
  places and routes the standalone `fpu80487` with `create_clock -period
  7.5` on `clk` and zero input / output delays, i.e. it measures the
  register-to-register paths inside the FPU; `clk_sys` of the Maestro build
  is 133.332 MHz).  `/work/fpuwork/synth/v2_step4_timing`:
  **WNS -5.140 ns, TNS -447 ns, 88 failing endpoints, WHS -0.077 ns** (the
  hold value was an artefact of the zero minimum input delay of the
  estimate, see 49.4; this one point was placed with the Explore
  implementation directives), routed 6,915 LUTs, 1,466 FFs.
  * All 30 worst paths are one and the same loop, the microprogram
    branch loop through the datapath: control store output (1.08 ns) ->
    stack read address (3 LUT levels) -> stack LUTRAM (2.52 ns) -> data-in
    multiplexer -> **leading-zero counter of the operand -> shift amount
    (`SH_NEG_LZCN`, 4.2 ns) -> barrel shifter -> JAM / zero flag (3.5 ns)**
    -> condition select -> next address -> control store address
    (12.34 ns, 36 logic levels, 7.8 ns of it routing).
  * The word `SH_NEG_LZCN` (normalise in one word: leading-zero count of
    the same word as the shift) exists in three denormal handlers of the
    add routine; whether or not the microcode uses it in a given word, the
    path exists structurally, and even without the branch it would miss
    the period (about 10.6 ns to the flag register).  `SH_ALU` (shift by
    the ALU result of the same word, unused by the microcode) is the same
    kind of path.  Without the leading-zero counter the loop is still an
    estimated 7.5-8 ns (stack -> shifter -> zero flag -> branch), i.e. at
    the period.
  * Assessment: the risk "shifter/ALU path too long at 133 MHz" (48.6) has
    materialised in the sequencer loop, one phase later than it should have
    been measured.  The step-4 results above stay valid (function, cycles,
    area); the timing closure of the branch loop is a prerequisite of the
    v2 organisation and is addressed before FMUL - see 49.4.
* **Next**: step 5 FMUL (DSP multiplier, product via `BSEL_PHI/PLO`,

### 49.4 2026-12-07 - timing closure of the microprogram branch loop

* **Problem** (49.3): the standalone FPU missed the 7.5 ns period by 5.1 ns
  after bring-up step 4; every failing path was the microprogram branch loop
  control store -> stack -> datapath -> flags -> condition -> control store.
* **Method.**  The loop is shortened by construction, not tuned: a path class
  is removed from the netlist by a microcode rule that the assembler
  enforces (T1-T15, 47.10), and the design is placed and routed after every
  round (`tools/synth/run_timing.sh`).  Gating a path (T2 first cut: FL
  ineffective for stack operands) does not help - static timing cannot know
  that the gate is closed; the operand path has to cease to exist.
* **Rounds** (standalone `fpu80487`, xczu3eg-sfvc784-1-e, `create_clock`
  7.5 ns = `clk_sys` 133.332 MHz; synthesis directive `Default` throughout
  = the "Vivado Synthesis Defaults" strategy of the CoreTCL project;
  implementation directives `Default` = "Vivado Implementation Defaults",
  except the step-4 point, which was placed with Explore):

  | round | what changed | WNS (ns) | WHS (ns) | failing endpoints | LUTs (Default / none) |
  |---|---|---:|---:|---:|---:|
  | step 4 | 49.3 | -5.140 | -0.077 (a) | 1,540 | 6,585 |
  | T1 | T1, T4, T10, T11: ALU-only flags, late / early conditions, structured encoders, registered multiplier operands, `SH_ALU` / `SH_NEG_LZCN` / `BSEL_SHK` removed | -3.534 | (a) | 1,387 | - |
  | T1c | T3, T5, T6, T7: capture registers CA / CB, SF[7] effective subtraction, hardwired `EBLT` / `TINYB`, pre-biased shift amounts | -1.479 | (a) | 337 | 7,160 |
  | T1d | T8, T9, T11: I/O registers take the ALU result only, stack write data never from a data-in operand, converters restructured | -0.947 | (a) | 384 | 6,762 |
  | T1e | T2 final (ALU operands are registers only), T8a write-data pass, T12, T13 | +0.013 | (a) | 0 | 7,436 |
  | T1f | T15 (sticky bit alongside the shifter stages), late conditions as one 16 : 1 multiplexer, branch target formed before the condition, port address as one multiplexer of the address table | +0.057 | +0.046 | 0 | 6,863 |
  | T1g | T14 (no same-word zero test), T12 (tag per write mode), aux-write tag, `TOP + i` from the address table | +0.136 | +0.048 | 0 | 7,126 |
  | T1h | converter-output tags from the converters' class bits (LUT and tag path only) | +0.171 | +0.043 | 0 | 7,049 |
  | T1h2 | zero-width pad replicators in `fpu_msb` / `fpu_norm` guarded (same logic, four synthesis warnings gone) | +0.171 | +0.043 | 0 | 7,049 |

  (a) hold value of an out-of-context estimate with zero minimum input
  delay: every direct input -> register path reported -0.077 ns; with a 1 ns
  minimum input delay (`timing_fpu.tcl`) the hold slack is positive - it
  was an artefact of the constraint, not of the design.
* **What the last rounds found.**
  * After T1f the worst class (+0.057 ns) went through the zero flag's
    carry chain into the condition multiplexer - although *no microword
    branches on a same-word zero flag* (every live-flag branch tests S, NC,
    NEGM or FIX, which come off the top of the adder's chain).  The path
    existed because the multiplexer had a Z input.  BC_Z / NZ / ZS now
    always read the registered flags (T14, assembler error with FL) - no
    cycle lost.
  * The tag-word path (T12): `tagof` of the write-data multiplexer output
    kept the whole 80-bit, 18-way multiplexer - and for the assembled
    result the exponent adder - in the tag cone; the aux-port stack write
    took `tagof` of a multiplexer that contained the entire core write-data
    path although its data is a register; the per-field address tests of the
    tag word used `TOP + i` adders (carry chains) although the registered
    address table holds `TOP + i`.
  * On T1g: the implementation strategy is not a lever.  The same
    checkpoint placed and routed with the Explore directives gives the
    identical result (+0.136 / +0.048 ns, same routed 7,261 LUTs); the
    gate therefore measures what the default strategy of the final build
    achieves.
  * Remaining classes after T1h (worst slack / endpoints, all within the
    period, none tuned further): the branch loop through the sign flag
    (+0.171 ns, 77 endpoints: control store -> data-in multiplexer / WRF ->
    ALU carry chain -> SF -> condition -> control store); control store ->
    stack -> data-in multiplexers -> shifter stages -> WRF / `Y_r`
    (+0.250 ns, 272 - 15 LUT levels after the control store, no adder in
    it); ALU result -> shift-amount capture (+0.293 ns, 716); sequencer
    enables (+0.376 ns).  About two thirds of each path is routing; the
    control store's clock-to-out alone is 1.1 ns.  The next structural step,
    if a later step needs margin, is the data-in multiplexer depth (six LUT
    levels between the control store and the adder's carry chain) or a
    LUTRAM control store (+1,150 LUTs per 512 words, not worth its LUTs).
* **DSP48E2 as adder - measured, rejected.**  `(* use_dsp = "yes" *)` on
  the 68-bit ALU adder does map it (2 DSP48E2), but on a cut-out of the loop
  (product register -> operand multiplexer -> adder -> Z / S / C registers,
  placed and routed at 7.5 ns) it saves **no LUT at all** (369 -> 369) and
  costs 1.2-1.6 ns (slack to the carry flag +3.27 -> +1.93 ns, to the sum
  +3.27 -> +1.71 ns): the carry-chain adder itself never costs LUTs (only
  CARRY8 cells, outside the LUT metric) and the LUTs sit in the operand
  multiplexers, which the DSP cannot absorb.  The one large DSP saving, the
  64 x 64 multiplier (16 DSP48E2 instead of ~4,600 fabric LUTs), is already
  taken.  Where DSPs could still pay is the *iterative unit* for FDIV /
  FSQRT (PCIN / PCOUT cascade with the internal P feedback: subtract,
  restore and the partial-remainder register inside the DSPs would remove
  the 137-bit restore multiplexer and register logic) - to be decided when
  that microcode is written, with a measurement.
* **Synthesis directive.**  The timing problem was neither caused by nor
  measured with an area directive: the gate flow synthesises with `Default`
  (timing-driven, clock defined before synthesis), `AreaOptimized_high`
  only produces the comparison column of the LUT table.  Measured once for
  the record (T1g design, synthesis `AreaOptimized_high`, implementation
  `Default`): WNS +0.067 ns, WHS +0.044 ns, 6,225 routed LUTs - the area
  directive closes timing too, with 70 ps less margin and about 1,000 LUTs
  fewer than `Default` (7,261 routed).  The metric stays on `Default`: the
  margin under the area directive is thin at step 4 and every added opcode
  takes from it; if the complete FPU still passes the gate with
  `AreaOptimized_high`, that is a free ~1,000 LUTs for the final build.
* **Where the LUTs are** (T1g, `tools/synth/census.py <run> 1 -r`, logic
  *(superseded by the exact map of 49.9: these are net names, not blocks -
  the "operand-file write path" and the "A-side data-in multiplexer" were
  the shared ALU cone; the figures below are kept as the record of what
  the census printed)*; logic
  LUTs by signal cone: 7,505 incl. route-through LUTs): shifter with its
  input multiplexers (`y_r`) 870; A-side data-in multiplexer + CA capture
  (`ca`) 717; ALU with the B operand multiplexer (`prod_c`) 615; **operand
  file write path** (`ofd_hi` / `ofd_es` / `ofw`) 819 - no routine of
  steps 1-4 writes it yet, a full data-in multiplexer sits in front of
  each of its three I/O registers; iterative unit 550; sequencer 423; JAM
  211; per-mode tags 195; LZC 153; tag word 118; stack address / write
  logic ~190.  Candidates for the "less is better" ceiling, in order of
  size: the operand-file write path (sources restricted to the ALU / WRF /
  shifter, est. -450), the A-side data-in multiplexer (26 register-backed
  sources for a path that only has to capture and shift, est. -350), the
  write-data multiplexer (the five stack-port variants as one modified
  port bus, est. -250).
* **Gates at the end of the phase** (T1h2 = state of `rtl/fpu/v2` and
  `rtl/fpu/tools`; backup `/work/fpuwork/backup_v2_h2`):
  * differential vs `baseline_fixed` (296,048 vectors): 45 of 87 trace
    files identical - every implemented opcode; the other 42 differ only in
    the not yet implemented opcodes (FPREM 2997 / 3000, FSQRT 2744 / 3000,
    the FMUL / FDIV / FST m32 / m64 / integer / BCD / transcendental files
    3000 or 6000 of 3000 / 6000, as before).  Cycles unchanged (FADD 28 /
    30, FLD m64 3 / 4).
  * skill `fpu_test.py --dut rtl/fpu/v2` on the 45 implemented opcodes
    (`/work/fpuwork/reg_v2_t1h2`): 45 / 45 PASS, 698,827 vectors.
  * Verilator lint and iverilog elaboration clean (`fpu_msb` unit test
    PASS).
  * Synthesis, standalone `fpu80487` (`/work/fpuwork/synth/v2_t1h2_*`): the
    metric run (Default / none) **0 warnings, 0 critical warnings, 0
    errors**; the two flattened runs carry the informational `Netlist 29-101`
    (a flattened netlist is not meant for floorplanning) - inherent to
    `-flatten_hierarchy full`, which the official number uses on purpose - and
    nothing else:

    | run | LUTs | FFs | CARRY8 | DSP | Block RAM |
    |---|---:|---:|---:|---:|---:|
    | Default / none (metric) | **7,049** | 1,494 | 75 | 16 | 9.5 tiles (9 RAMB36 + 1 RAMB18) |
    | Default / full | 7,145 | 1,494 | 75 | 16 | 9.5 |
    | AreaOptimized_high / full | 5,955 | 1,494 | 75 | 16 | 9.5 |

  * Timing gate (`run_timing.sh`, 7.5 ns, Default / Default):
    **WNS +0.171 ns, WHS +0.043 ns, TNS 0, 0 critical warnings**, 7,204
    routed LUTs, 1,664 FFs; synthesis log 0 warnings.  The implementation
    log carries 102 informational warnings of the out-of-context estimate
    (100 x `Route 35-198` port without package pin, `Route 35-197` /
    `Timing 38-242` clock port without `HD.CLK_SRC`): they describe the
    missing I/O placement of an OOC run and cannot occur in the in-context
    build.  (Until T1h2 the synthesis logs of T1c ... T1h carried four
    `Synth 8-693` warnings - zero-width pad replicators in `fpu_msb` /
    `fpu_norm` - that the summary line did not show because it counted
    critical warnings only; both flows now print the plain count too, 47.8.)
  * Net cost of the whole closure against the step-4 state: +464 LUTs
    (6,585 -> 7,049; about 160 of them the per-mode tags, the rest the
    operand selections of the capture registers, the split data-in
    multiplexers of T2 and the condition logic), +172 FFs (capture
    registers, shift-amount registers, address table), against 22,086 LUTs
    saved by the v2 organisation itself (29,135 -> 7,049).
* **Ceiling.**  Since 2026-12-07 the complete FPU may use at most 15,000
  LUTs (Default directive) - a maximum, less is better.  With 7.1k after
  step 4 and most of the remaining opcodes being microcode (control store
  in BRAM), the estimate for the complete FPU is 9-10k before the trims
  above.
* **Next**: bring-up step 5, FMUL (registered DSP multiplier, product via
  `BSEL_PLO` / `PHI`, normalisation with `SH_NEG_LZC` / `SH_SF`, the same
  round-pack and special-value handling as the add routine) under the same
  gates incl. the timing gate and the 15,000 ceiling; the iterative-unit
  decision (carry chain or DSP cascade) falls with the FDIV / FSQRT step.

### 49.5 2026-12-07 - bring-up step 5: FMUL (all forms)

* **Built** (`tools/fpu_ucode.py`, labels `mu_*`, 50.4): FMUL ST(0),ST(i) /
  FMUL ST(i),ST(0) / FMULP and the m32 / m64 memory forms - 56 entry keys,
  control store 572 words of 2048 (step 4: 500).  The opcode uses the
  multiplier of the core as designed (D07); no datapath hardware was added
  for it.  Two RTL changes came with the step: the shifter immediate
  carries the window start (D22; fixes a latent defect) and the routine
  mode `FX_MODE` IMM[4] for the exponent-7FFF forms (D21).  The round-pack
  overflow path tests the sign first (fewer words under directed rounding);
  the assembler accepts a capture into a register that is the operand of
  the same word (D09e).
* **Tools**: `gen_spec.py` (special-operand sets; `spec_FMUL`, 724
  vectors, reference trace in `tr_base`), `cmpclass.py`, `refmul.py` (Python
  model of the reference multiply: agrees with the reference and with v2 on
  every FMUL trace); `run_regr.sh` resolves its list file before it changes
  directory.
* **Latent RTL defect found**: `SH_IMM` was zero-extended in `fpu_core.v`
  (a negative amount arrived as +124) - no routine of steps 1-4 used a
  negative immediate shift.  The sign-extending adder fixed it but measured
  +98 LUTs (A/B below); the immediate now carries the window start (D22).
* **Gates at the end of the step** (state of `rtl/fpu/v2` and
  `rtl/fpu/tools`; backup `/work/fpuwork/backup_v2_step5`):
  * differential vs `baseline_fixed` (88 files, 296,772 vectors): 49 files
    identical - every implemented opcode, FMUL / FMULP / FMULS (9,000
    vectors) and `spec_FMUL` (724) included; the other 39 differ only in
    the not yet implemented opcodes (FDIV, FSQRT, FPREM, FRNDINT / FSCALE /
    FXTRACT, the integer / BCD / real stores, the /6 /7 memory forms, the
    transcendentals).  The /1 vectors of `stim_mem_d8` / `_dc`: 0 own
    mismatches (755 / 806).
  * cycles (max, cmd_start to done): FMUL 25, FMULP 26, FMULS 24 (average
    12.7-12.8; 12, or 13 with the rounding increment, is the typical
    product); 5-8 for NaN / infinity / zero results; 16-22 with a
    normalised operand.  The 1.5x budget (24) is exceeded by up to 2 cycles
    (overflow under a directed rounding mode after a normalisation); the
    owner's accepted maximum is 35 (46).  The first cut of the routine took
    34-35.
  * Verilator lint and iverilog elaboration clean; `fpu_msb` unit test
    PASS.
  * skill `fpu_test.py --dut rtl/fpu/v2` on the 48 opcodes of `ops_v2.txt`
    (`/work/fpuwork/reg_v2_step5f`): **48 / 48 PASS, 838,219 vectors**
    (FMUL / FMULP / FMULS: the 46,464-vector TestFloat sets each).
  * Synthesis, standalone `fpu80487`
    (`/work/fpuwork/synth/v2_step5f_*`); the metric run has 0 warnings, the
    two flattened runs only the informational `Netlist 29-101`:

    | run | LUTs | FFs | CARRY8 | DSP | Block RAM |
    |---|---:|---:|---:|---:|---|
    | Default / none (metric) | **7,036** | 1,501 | 75 | 16 | 10 tiles (10 RAMB36) |
    | Default / full | 7,163 | 1,501 | 75 | 16 | 10 |
    | AreaOptimized_high / full | 5,918 | 1,499 | 75 | 16 | 10 |

  * Timing gate (`run_timing.sh`, 7.5 ns, Default / Default):
    **WNS +0.139 ns, WHS +0.047 ns, 0 critical warnings**, 7,317 routed
    LUTs.  A first run of the same RTL class gave +0.046: three of the five
    worst path classes now run through the dispatch cone (0.14-0.17 ns) -
    without the mode bit that cone has >= 0.49 ns and never limits (A/B
    below).
* **A/B of the step's RTL changes** (Default / none LUTs; WNS of the
  7.5 ns flow; scratch trees `/work/fpuwork/v2/exp/<name>` selected with
  `FPU_ROOT`):

  | variant | LUTs | WNS (ns) | dispatch cone (ns) | note |
  |---|---:|---:|---:|---|
  | step 4 (T1h2) | 7,049 | +0.171 | +0.222 | |
  | A: sign-extending adder + mode | 7,076 | +0.046 | +0.046 | first fix of the immediate |
  | B: A without the mode | 7,073 | +0.102 | +0.589 | |
  | C: B with the old zero-extending immediate | 6,975 | +0.169 | +0.225 | wrong for negative amounts |
  | final (repo): window-start immediate + mode | **7,036** | +0.139 | +0.139 | |
  | final without the mode: handlers in the infinity slots (`exp/gamma`) | 7,043 | +0.152 | >= 0.49 | FMUL max 30 / 29 / 28; traces identical, not regressed with the skill suites |

  The dispatch mode costs 3 LUTs and 0.1-0.35 ns on the branch loop and
  saves 2-4 cycles on operands that need normalisation; the window-start
  immediate saves about 40 LUTs against the adder (single runs - the
  synthesiser's spread is of the same order, but the direction is the same
  in both pairs).  Path classes move by 0.04-0.08 ns between runs of
  equivalent RTL: compare classes, not single slack numbers.
* **Net cost of the step against step 4**: **-13 LUTs** (7,049 -> 7,036
  Default / none; 7,145 -> 7,163 full; 5,955 -> 5,918 AreaOptimized_high):
  the opcodes themselves cost control-store words only; +7 FFs (the mode
  register and replication); BRAM 10 tiles (the entry table moved from a
  RAMB18 to a RAMB36).
* **Owner decisions at the phase boundary** (46; the answers in 49.6):
  keep the dispatch mode (the microcode-only variant is kept for a return,
  50.8); raise DE for the multiply now (49.6); step 6 as planned.

### 49.6 2026-12-07 - FMUL raises DE; owner's decisions at the step-5 boundary

* **Owner's decisions** (phase boundary after 49.5): keep the dispatch mode
  `FX_MODE` IMM[4] (the microcode-only variant is kept for a return,
  50.8); **raise DE (denormal operand) now** for the multiply - the pre-v2
  engine raised none; step 6 as planned (FDIV / FSQRT, iterative-unit
  measurement first).  "Ask before the next phase" stays in force.
* **The rule** (D23; final form after 49.7): a source operand with exponent
  field 0 and a non-zero significand (true and pseudo-denormals alike; a
  denormal m32 / m64 encoding of the memory forms) sets DE when the
  operation reaches its operand stage - neither operand NaN or infinite -
  so a NaN or infinity result raises none while zero x denormal does.  (The
  first cut of this fix raised DE also for a quiet-NaN or infinity result;
  the Bochs model showed otherwise and the three parts were aligned, 49.7.)
  Unnormals and the exponent-7FFF forms without the integer bit are not
  denormals (their handling is the next re-baselining item, 50.9).
* **Three parts had to agree**:
  1. *Oracle*: `/work/fpuwork/baseline_fixed_de` = `baseline_fixed` +
     `d_de` for the multiply (the dispatch block of the FMUL family and one
     OR into `fl_de`; nothing else).  Reference traces regenerated into
     `/work/fpuwork/tr_base_de` (88 files).  Against the old `tr_base`
     exactly 4,602 vectors differ, all of them "DE set" (ES and irq follow
     when DE is unmasked): the FMUL / FMULP / FMULS files, `spec_FMUL`
     and the /1 vectors of the four memory-form files.
     **`tr_base_de` replaces `tr_base`** (the `regstat.py` / `fdiff.py`
     defaults point to it).
  2. *Microcode* (zero LUT, 573 words): every result path raises DE with
     `fde=True, fcond=` on a word without a branch - class test `CLS_DEN`
     for the register forms (the direct path tests both ports for a
     pseudo-denormal, the normalisation handlers test the normalised
     operand in their first ALU / shift word and the raw one in their
     multiplier word; the NaN / infinity / zero results have their own
     flag words), `BC_M32DEN` / `BC_M64DEN` for the memory forms: the
     entry keeps the fact in scratch sign flag SF7 (`sf=(7, SFOP_COND),
     fcond=` - a new assembler form; the register forms clear SF7, which
     holds the add's effective-subtraction flag) and the result words use
     `fcond=BC_SF, imm=7`.  The invalid paths (sNaN results, inf x 0) carry
     no flag.  Cycles unchanged for the typical product (12-13); the m64
     memory form and the zero results take one word more.
  3. *Skill tool* (`scripts/fpu_test.py`, backup
     `/work/fpuwork/fpu_test.py.bak_before_de`): the TestFloat vectors
     compare the whole status word and TestFloat never raises DE, so the
     expected SW now includes DE for a denormal source operand of the
     opcodes in the new `DE_OPS` set (FMUL / FMULS / FMULP) unless IE is
     expected, and no operand of the opcode is a NaN or an infinity.  Each
     FMUL suite has 2,701 vectors expecting DE.
* **Gates after the fix** (RTL unchanged since the runs of 49.5 - the
  synthesis and timing figures there stand; only the control-store image
  changed):
  * differential vs `baseline_fixed_de`: 49 of 88 files identical
    (FMUL / FMULP / FMULS / spec_FMUL included); the /1 memory forms 0 own
    mismatches (755 / 806);
  * the Python model `tools/refmul.py` (same rule) agrees with the oracle
    and with v2 on every FMUL trace (spec 714, 3 x 3000, 755, 806);
  * skill `fpu_test.py`: FMUL / FMULP / FMULS PASS, 46,464 vectors each
    (139,392; `/work/fpuwork/reg_v2_step5_de`); the other 45 opcodes are
    untouched by this change (48 / 48 in 49.5);
  * Verilator lint and iverilog elaboration clean;
  * cycles FMUL 25 / FMULP 26 / FMULS 24 (maximum), 12.7-12.9 average.
* **Reference defects found on the way** (pre-v2 RTL, not reproduced by
  v2): (1) the reference trace of `stim_allopcodes` in `tr_base` was stale
    - the stimulus had been regenerated on 2026-12-06 15:00 with
    `gen_stim.py --mem-only` (which rewrites that file too) while its trace
    dated from 00:04, so the file's permanent "2048 of 2048 mismatches"
    was meaningless; (2) with a fresh trace the pre-v2 top level shows a
    stale C2: `fl_c2 <= fl_c2 | tr_c2` is not qualified by the
    transcendental engine having run, so after any transcendental command
    every later arithmetic command of the same file reports C2 = 1.
    `stim_allopcodes` therefore cannot be a flag gate for the vectors
    after a transcendental opcode (1,293 mismatches of 2,048: the
    unimplemented opcodes, their cascades, and that defect) until the
    oracle is patched again; it is not counted as a gate.
* **Next**: step 6, FDIV / FDIVR and FSQRT (50.5) - the owner has agreed
  to the plan; the owner is asked before it is started.

### 49.7 2026-12-07 - DE aligned with the golden model; operand-exception model recorded; handoff state

* **Golden model read** (Bochs 3.1 `cpu/softfloat3e`, extracted to
  `/work/fpuwork/bochs_src`): the x87 softfloat of the transcendental
  golden model has an explicit operand-exception model, which is now the
  project's reference for operand classes (D23, 50.9):
  *   `extF80_isUnsupported(a)`: exponent field non-zero (0x7FFF included)
      with the integer bit clear - unnormals and the "unnormal NaN" forms.
      Checked *before* the NaN handling in add / sub, mul, div, rem, sqrt,
      scale, roundToInt and the conversions: invalid + the default NaN
      (the QNaN indefinite); a compare classes it as a signalling NaN
      (invalid + unordered).  Pseudo-denormals are not unsupported.
  *   `softfloat_flag_denormal` (DE): raised in the operand stage, i.e.
      after the NaN and infinity cases in the arithmetic operations (mul:
      `goto propagateNaN` / `goto infArg` come first; zero x denormal
      still raises it), after the NaN stage in the compares, before the
      zero / negative cases in sqrt (`extF80_sqrt.cc`: a negative
      denormal radicand raises DE and IE).
* **DE rule aligned** (the first cut of 49.6 kept DE for a quiet-NaN or
  infinity result): microcode - the DE flag words of the NaN-result and
  infinity paths removed (573 words; NaN / infinity results back to 5-8
  cycles), oracle (`tools/make_oracle_de.py`: `d_de = mul_den &&
  mul_finite`), Python model, skill tool (`de_flag`: no DE with a NaN or
  infinity operand).  Re-run: reference traces regenerated (`tr_base_de`,
  88 files; 4,602 FMUL vectors with DE against the pre-v2 oracle);
  differential 49 of 88 files identical (the 39 others: unimplemented
  opcodes); the /1 memory forms 0 own mismatches; model = oracle = v2 on
  every FMUL trace; skill FMUL / FMULP / FMULS PASS (139,392 vectors,
  2,701 per suite expecting DE); cycles FMUL 25 / FMULP 26 / FMULS 24,
  average 12.7-12.8; lint clean.  RTL unchanged since the synthesis and
  timing runs of 49.5.
* **TestFloat and the unsupported encodings**: the 46,464-vector TestFloat
  suites of FMUL / FADD / FSUB / FCOM contain only normal, zero, denormal,
  QNaN, SNaN and infinity operands - no unnormal, pseudo-denormal or
  exponent-7FFF-without-integer-bit form.  The unsupported-encoding fix
  (50.9) therefore cannot break the TestFloat gates; those operand classes
  are covered by the differential stimulus only.
* **LUT attribution of the final step-5 synthesis**
  (`census.py /work/fpuwork/synth/v2_step5f_default 1 -r`; 7,382 logic
  LUTs incl. route-throughs): shifter cone `y_r` 859, A-side data-in
  multiplexer + CA capture 724, ALU + B multiplexer + multiplier I/O 656,
  iterative unit 549, operand-file write path 724, sequencer 417 + 46,
  JAM 162, LZC 154, tag / write-data path ~350, converters ~120.  The
  trims are listed in 50.6.
* **State for the next phase** (section 50, "Resume here"): repo
  `rtl/fpu/v2` + `rtl/fpu/tools` = step 5 complete with the DE fix; backup
  `/work/fpuwork/backup_v2_step5` (RTL, tools, both documents, the oracle
  `oracle_baseline_fixed_de` and its reference traces
  `reference_traces_de`); the skill's `scripts/fpu_test.py` carries
  `DE_OPS` (the previous version in `/work/fpuwork/fpu_test.py.bak_before_de`).

---

## 50. Handoff: continuing the v2 bring-up (steps 6-12 of 48.3)

*Start here.*  Sections 46-49 hold the plan, the as-built decisions, the
microcode rules and the log; this section is the working knowledge for the
next steps: where things are, the procedure of a bring-up step, what is not
obvious from the files, FMUL as built, notes for FDIV / FSQRT, the open
decisions and LUT trims, the mistakes of the phases so far, the kept
alternative, and the next semantic fix.

> **SUPERSEDED - resume at section 51** (state of 2026-12-07, second
> session: the re-baselining of 50.9 runs first, at the owner's call, and
> is in progress; the numbers below are the end-of-step-5 state).
>
> *Resume here - state of 2026-12-07, end of step 5.*
>
> * **Done in v2** (trace-identical to the oracle, TestFloat-clean): data
>   movement, control words, compare / FXAM, FADD / FSUB / FSUBR (all
>   forms), FMUL (all forms; raises DE like the hardware).  48 of 71
>   opcodes; **7,036 LUTs** (Default / none; pre-v2 32,368), 1,501 FFs,
>   16 DSP, 10 BRAM tiles; timing gate WNS +0.139 ns / WHS +0.047 ns at
>   7.5 ns with the dispatch mode of D21.
> * **Gates and numbers**: 49.5 (step 5), 49.6 / 49.7 (DE fix).  The
>   differential reference is `/work/fpuwork/baseline_fixed_de` (traces
>   `tr_base_de`), **not** `baseline_fixed` / `tr_base` any more.
> * **Next phase = step 6**: FDIV / FDIVR (all forms) and FSQRT on the
>   iterative unit, notes in 50.5 - the owner agreed to the plan
>   (iterative-unit measurement first).  **Ask the owner before starting
>   it** (46, amendments; 50.2 step 8).
> * **Two items wait for the owner's go**: the LUT trims of 50.6 (the
>   operand-file write path alone is worth about 450 LUTs and can be done
>   any time) and the unsupported-encoding re-baselining of 50.9 (unnormals
>   -> invalid like the golden model; it also makes the dispatch mode D21
>   unnecessary).
> * **Working rules**: LUTs first, cycles <= 35 accepted, cycles only for
>   small LUT cost; no source edits while a flow runs (50.7); never change
>   the assembler's timing rules (50.1, 50.3).
> * **The ordered task list is 50.10** (step 6 in four gated tasks, LUT
>   trims, steps 7-12, the re-baselining, cleanup) - follow it top to
>   bottom, one owner question per task.

### 50.1 Where things are

| what | where |
|---|---|
| RTL | `rtl/fpu/v2/`: `fpu_def.v` (microword layout and every constant - the single source of truth, parsed by the assembler), `fpu_core.v` (WRF, data-in multiplexers, ALU, funnel shifter with JAM, LZC, `fpu_msb` / `fpu_norm`, multiplier interface, iterative unit, converters, flags, write data and tag), `fpu_seq.v` (control store, sequencer, link registers), `fpu_opfile.v`, `fpu80487.v` (top: stack, tag word, SW / CW, aux port, operand classes, dispatch, conditions, side effects); generated `fpu_entry.v`, `fpu_ucode.hex`, `fpu_opfile.hex` |
| microcode | `tools/fpu_ucode.py` (the microprogram), `tools/fpu_isa.py` (assembler; its module docstring is the syntax reference).  Every `AsmError` is a timing rule of 47.10 or a datapath restriction: read it and change the microcode, never the rule |
| build | `cd rtl/fpu/tools && python3 fpu_ucode.py` -> `../v2/fpu_ucode.hex`, `../v2/fpu_entry.v`, listing `/work/fpuwork/v2/fpu_ucode.lst` (prints the word count and the entry keys); `tools/gen_spec.py` -> `stim/spec_<OP>.hex` (special-operand sets, reference traces in `tr_base/`) |
| check | `tools/lint.sh` (Verilator + iverilog), `tools/run_unit.sh` (`fpu_msb`), `tools/run_trace.sh <dut> /work/fpuwork/v2/tr /work/fpuwork/stim 40` + `tools/cmp_trace.py /work/fpuwork/tr_base_de /work/fpuwork/v2/tr` + `tools/cyc_table.py /work/fpuwork/v2/tr` (differential and cycles), `tools/regstat.py <stim>` (own mismatches per /digit of a memory-form file), `tools/run_regr.sh tools/ops_v2.txt <out_dir>` (skill `fpu_test.py`, one process per opcode; **extend `ops_v2.txt` with every new opcode**) |
| debug | `tools/fdiff.py <stim> [n]` (first differing vectors with their fields), `tools/vdump.py <stim_dir> <stim> <line>`, `tools/dbg_uc.sh /work/fpuwork/stim <stim> <line> [from]` (cycle-by-cycle microcode trace, each cycle annotated with the listing line: address, branch fields, WRF registers A0 A1 B0 B1 F0 T4, SF flags, ALU / shifter values, flags, CA / CB, stack ports, converters, multiplier, iterative unit, stack and tag state); `tools/cmpclass.py <ref.trace> <new.trace> <stim>` (mismatches grouped by opcode and operand class); `tools/refmul.py` (Python model of the reference FMUL: an independent oracle, also a checker of FMUL traces) |
| measure | `FPU_FILES=fpu_files_v2.tcl tools/synth/run.sh <tag> Default none 8` (also `Default full 8`, `AreaOptimized_high full 8`; ~5 min each) -> `/work/fpuwork/synth/<tag>`; `tools/synth/census.py <run> 1 -r 50` (logic LUTs by signal cone); `FPU_FILES=fpu_files_v2.tcl tools/synth/run_timing.sh <tag> 7.5 Default 8 Default` (~15 min; the 5th argument is the *implementation* directive, never the area directive) -> `timing_uniq.rpt`, `timing_summary.rpt`; `tools/tgroups.py <rpt> 0.6` (path classes with endpoint counts), `tools/tpath.py <rpt> <destination-substring> 1` (the cells of a path) |
| scratch | `/work/fpuwork/` (deletable when the project is done; the tools default to it): `stim/` (88 files, 296,772 vectors incl. `spec_FMUL`), `tr_base/` (reference traces of `baseline_fixed`; stale for FMUL and `stim_allopcodes`), `tr_base_de/` (reference traces of `baseline_fixed_de` - **use these**), `baseline_fixed/` (pre-v2 RTL + 3 fixes; superseded), `baseline_fixed_de/` (differential reference since 49.6: + DE for the multiply; rebuilt with `tools/make_oracle_de.py`), `synth/<tag>`, `reg_v2_*`, `backup_v2_a ... backup_v2_step5` (last: end of step 5; `step5a` = FMUL exact before the cycle restructure; `backup_v2_step5_alt_microcode` = the same step without the dispatch mode, = `v2/exp/gamma`), `v2/exp/<name>` (experiment trees: a copy of `rtl/fpu/v2` and `rtl/fpu/tools` under `<name>/rtl/fpu/`, selected with `FPU_ROOT=<name>`); `nou7`, `nou7_zeroext`, `nou7f` = the step-5 A/B measurements of 49.5 (dispatch mode tied off / old immediate encoding); `gamma` = the validated microcode-only variant without the dispatch mode (50.8); `bochs_src/` (the Bochs 3.1 x87 softfloat sources of the golden model: the operand-exception model of D23 / 50.9), `tf_src/` (TestFloat sources) |
| reference | the pre-v2 engines are still in `rtl/fpu/*.v` (deleted when the last group is microcoded, 48.1); the traces are compared against `baseline_fixed_de` (49.6) |

The Vivado crash workaround lives in the repo
(`tools/synth/fakeudev/`, set by both synthesis scripts).

### 50.2 Procedure of a bring-up step (in this order)

1. **Microcode first.**  Write the routine in `tools/fpu_ucode.py`, assemble,
   read the listing.  Change RTL only for a resource the microcode cannot
   express; a new condition input, operand source or write mode is a new
   timing path class - check 47.10 first.
2. `tools/lint.sh`, `tools/run_unit.sh`.
3. `rm -rf /work/fpuwork/v2/tr && tools/run_trace.sh ...` then
   `cmp_trace.py` against `/work/fpuwork/tr_base_de` (never compare against
   stale traces) and `tools/regstat.py stim_mem_d8 / stim_mem_dc` for the
   memory forms.  `stim_allopcodes` is not a gate (49.6: the oracle's stale
   C2 after a transcendental opcode).
   Debug with `fdiff.py` -> `vdump.py` -> `dbg_uc.sh`.
4. `tools/cyc_table.py`: every implemented opcode within its 1.5x budget
   (46.2); the owner accepts up to 35 cycles where the budget cannot be met
   without LUT cost (46, amendments of 2026-12-07).  FADD is at 28 of 30 -
   the add path has two cycles of headroom; FMUL 26 of 24 / 35.
5. Timing gate (15 min, run it in the background while continuing):
   `run_timing.sh <tag> 7.5 Default 8 Default`; WNS and WHS >= 0, 0
   critical warnings.  If negative: `tgroups.py`, `tpath.py`, then remove
   the class by construction (a rule in `fpu_isa.py`, or RTL structure);
   do not tune with directives - on this design Explore equals Default.
6. LUT metric (three runs) + `census.py -r`; compare with the previous
   step; 7,049 after step 4, ceiling 15,000, less is better (47.8 rule 7).
7. Skill regression `tools/run_regr.sh` on `ops_v2.txt` incl. the new
   opcodes (45 / 45, 698,827 vectors after step 4).
8. Backup (`/work/fpuwork/backup_v2_<step>`), then the log entry in
   section 49 with the gates, and 47.3 / 47.9 / 47.10 whenever the
   microword, a resource or a rule changed.  **Stop at the end of the
   phase and ask the owner before the next phase is started** (46,
   amendments of 2026-12-07): present the gate results, the LUT and
   timing change, and the open decisions (50.6).

### 50.3 Microcode working knowledge (not obvious from the files)

* **Timing of a command**: word 0 is the accept cycle, then one microword
  per cycle; `done` follows the DONE word one cycle later; every command
  costs those two cycles.
* **Entries**: `entry(op(esc, reg[, rm]), label)` with the example opcode
  of a group (`indexed=True` when the stack index comes from fop[2:0]),
  `slots(label, targets)` for eight one-word entries.  An arithmetic
  family is one routine entered through `as_entry`-style words: operand
  conversion of the memory forms (`FX_MEMC` + `WD_CVT32`, or `cvtm64`),
  the `FX_MODE` word (`MODE_SUB | MODE_SWAP | destination << 2` in `imm`;
  it captures both exponents `cap=3` and branches to the main path on
  `BC_NOSPEC`), then the dispatch word (`jdisp=True`, `DIDX`) into a
  16-aligned table (`DIDX` 0 = both normal, 1..9 = NaN / infinity / zero
  of a or b, denormal a / b / both; 10..15 `illegal`) whose words also
  prepare the denormal handlers (`lzc_r <- LZC(a)`, `CB <- exponent of b`).
  A routine ends with `end(...)`: `FX_END` + `RES` + `DONE` with the write
  data given (the add: `wd=WD_ASSEMBLED, a=W_F0, b=W_T4`; default:
  `WD_STB` from port 6 = the converted memory operand).
* **Operand order** of the reference: by the reg field (add: 4 = ST(0) -
  arg, 5 = arg - ST(0)); destination by ESC (D8 / DA -> ST(0), DC ->
  ST(i), DE -> ST(i) + pop; memory forms -> ST(0)).  In a swap-mode
  routine the ports are swapped from the word *after* `FX_MODE`.
* **Round pack** `rp`: entered with `call2` and `a=W_F0, b=W_T4,
  cond=BC_TINYB`; needs no flags from the caller; handles tiny / underflow
  (`rp_tiny`), overflow (`rp_ovfd`, `rp_ovfu`, `rp_max`, `rp_inf`), PC and
  RC; the exponent is a 15-bit x87-biased value in T4 minus the
  normalisation shift (set `SF4` with `SFOP_CLR` when the exponent cannot
  go negative, with `SFOP_S` on a subtraction that can).
* **Frame**: WRF word = 64-bit significand in 67:4 (integer bit 67) with
  the round bits G = 3, R = 2, sticky = 1:0; the shifter window start is
  68 + signed amount on the 136-bit pair {A operand, low word}; JAM = OR
  of everything below the window, `shfs=True` folds it into bit 0.
  `SH_IMM` takes a signed amount [-68, 59] (stored as the window start,
  D22) and is then the only use of `imm=` in the word; `SHREG` / its
  window starts and `-LZC` are registered; `SH_SF` shifts by 0 / 1 on SF[k].
* **`lzc_r` is rewritten every word** from the shifter's A operand: a word
  sees the count of the previous word's A operand, and a load destroys
  it.  Order the words of a handler accordingly (the add routine's
  denormal handlers shift the operand whose count is live before any
  load).
* **Flags and conditions** (assembler-enforced, 47.10): ALU operands are
  registers; a stack-port operand is captured (`cap=`), shifted (`shb`
  with `din=`) or loaded (write-data pass); live flags are for sign and
  carry tests (`S NS C NC NEGM FIX CARRY`), a zero test reads the
  registered flag (T14); the shifter has no flags (test `fjam` / the
  register next word); `WSRC` writes the WRF only; `WD_ASSEMBLED` /
  `WD_F32` / `WD_F64` take the frame from WRF[A].  Exception flags
  (`fie=` ... `fde=`) are unconditional on a word with a branch (`FALL`;
  `fcond=` is rejected there) and otherwise follow one condition per
  word: two tests are two words, or a sign flag captured first
  (`sf=(d, SFOP_COND), fcond=<BC_*>`, then `fcond=BC_SF, imm=d`).
* **Reference semantics** that the traces enforce (49.3): arithmetic and
  compare memory forms convert the operand as a plain number (an f32
  "NaN" is 1.f x 2^128, no IE), FLD m32 / m64 treats exponent-all-ones as
  NaN / infinity with IE for sNaN; m64 operands are rounded to 24 bits at
  CW.PC = 24 with PE; DC memory forms write ST(0); first NaN wins.
  Anything new: derive it from the oracle (`baseline_fixed_de`), not from the
  manual.
* **Microcode edits** are Python source edits: replace exact text with an
  assertion that it occurs exactly once; typed `)))` and range
  replacements that swallowed the next block cost hours.

### 50.4 FMUL as built (step 5) - what is not obvious from the listing

Labels `mu_*` in `fpu_ucode.py`; the independent Python oracle is
`tools/refmul.py`, the special-operand set `tools/gen_spec.py` ->
`stim/spec_FMUL.hex` (724 vectors, reference trace in `tr_base_de/`).

* **Encodings**: D8 C8+i, DC C8+i (-> ST(i)), DE C8+i (-> ST(i), pop) all
  read the reg field 1 (there is no "reverse" multiply); memory forms D8 /1
  m32real and DC /1 m64real -> ST(0).  Entry word = `FX_MODE` (dst, and
  `MODE_U7NUM` = IMM[4]) + `cap=3` (CA <- significand of a, CB <- the raw
  exponent of b) + the `BC_NOSPEC` branch; its A operand is the significand
  of a, so `lzc_r` = LZC(a) for the dispatch word, which copies it into
  SHREG, puts the significand of b on the A operand (`lzc_r` = LZC(b)) and
  dispatches.  The table word normalises b into B0 (`SH_NEG_LZC`, `wsrc`;
  a plain copy when b has its integer bit) and captures the denormal-scale
  exponent of b (CB <- `DIN_STB_ESD`): no handler spends a word on setup.
* **Direct path (2 words)**: the MUL word takes MB straight from stack port
  b (`shb=True, din=DIN_STB_SIG`), reads CA as MA and captures the raw
  exponent of a into CA in the same word (`cap=1, din_a=DIN_STA_ES`, D09e);
  the next word is `T4 = CA + CB` (raw eb: a pseudo-denormal b keeps the
  exponent 0 like the reference).  PROD is valid in the word after.
* **Tail (4 words, `mu_tail`)**: (A) `{W_ZERO, PHI} >> -64` = A0 =
  {4'b0, prod[127:64]} while the ALU passes PHI, whose bit 67 is prod[127]
  -> SF4 = "prod[127] clear" (the shifter has no flags); (S) SHREG = 4 + SF4
  (`ALU_ADD, a=W_ZERO, bsel=BSEL_IMM, imm=4, cin=CIN_SF`: the immediate 4
  is also the SF index); (B) the frame with `SH_SHREG, ims=True` (window
  start 68 - SHREG = 64 / 63: prod >> 4 when prod[127] is set, prod >> 5
  otherwise, G = R = exact, S folded), and SF6 <- the still-registered sign
  flag; (E) `T4 = T4 - 16382 - SF6` (`ALU_SUB, imm=16382, cin=CIN_SF`: 16382
  mod 8 = 6 selects SF6), SF4 <- sign, `call2 rp`.
  The product halves are `BSEL_PHI` = {prod[127:64], 4'b0} and `BSEL_PLO` =
  {prod[63:0], 4'b0}: as a shifter pair they leave a 4-bit hole (the high
  half sits at index k + 8), which word A closes; PHI is never an A operand,
  so the high half cannot bypass the WRF.
* **Handlers**: `mu_nana` / `mu_nanb` (the first NaN operand wins: sNaN a
  -> quiet a + IE, else sNaN b -> quiet b + IE, else NaN a, else NaN b -
  NOT the add's "NaN a quieted"), `mu_infa` / `mu_infb` (b / a zero ->
  `mu_infq` = IE + QNaN indefinite, else `mu_inf` = {SF0, 7FFF, 1.0} with
  the exclusive-or sign, three words: no write mode carries a sign flag
  into an infinity), `mu_zero` (signed zero, exclusive-or sign, no flags,
  not rounded), `mu_pnb` (3 words), `mu_pna` (4), `mu_pnab` (5) - the
  exponent words of each path are the product latency, there is no wait
  word.
* **Reference semantics encoded** (verified against the oracle
  `baseline_fixed_de`, the Python oracle agrees): denormal / unnormal
  operands normalised with `exp' = (exp == 0 ? 1 : exp) - LZC`; operands
  with the integer bit set keep their raw exponent (pseudo-denormal: 0);
  an exponent-7FFF operand without the integer bit is a plain unnormal
  (the reference specials need the integer bit), including the odd
  "7FFF 0000...0 x large -> zero significand, overflow flags" case, which
  the normalisation path reproduces by construction; memory forms convert
  the operand as a plain number (`cvtm32` / `cvtm64`), the m64 operand
  rounded to 24 bits at PC = 24.  DE since 49.6 / 49.7 (D23, the golden
  model's rule): a denormal source operand raises DE when the operation
  reaches its operand stage - neither operand NaN or infinite, so the NaN
  and infinity results carry no DE and zero x denormal does - the one
  deliberate difference from the pre-v2 engines.  The register operands
  are tested by class on the result words (the direct path both ports for
  a pseudo-denormal; the normalisation handlers the normalised operand and
  the raw one), the fact "denormal memory operand" lives in SF7 during the
  routine (the entry captures it with `sf=(7, SFOP_COND), fcond=`, the
  register forms clear SF7: it holds the add's effective-subtraction flag;
  `fcond=BC_SF, imm=7` on the end word, the shift-free handler words and
  the zero slots).  Flags cannot be conditional on a branch word (50.3).
* **Cycles**: 12 typical (13 with the rounding increment), 5-8 for the
  special results, 16-22 with normalisation, maximum 26 = overflow under a
  directed rounding mode on operands that needed normalisation (`rp`
  masked-overflow path 8 words).

### 50.5 Notes for step 6 - FDIV / FSQRT (not yet designed; verify in simulation)

* Encodings: D8 /6 (FDIV ST(0) / ST(i) -> ST(0)), /7 (FDIVR = ST(i) / ST(0)
  -> ST(0)), DC C8+i / D8+i...: reg field 6 / 7 of D8, DC, DE (DC -> ST(i),
  DE -> ST(i) + pop), memory forms D8 /6, /7 m32real and DC /6, /7 m64real
  -> ST(0).  Operand order by the reg field (7 = the "reverse" forms: a =
  the argument, b = ST(0) - `MODE_SWAP`), destination by ESC as for the
  add.  FSQRT = D9 /7 (0x1FA), ST(0) only, no stack change.  Stimulus:
  `stim_FDIV*` (6 files), `stim_FSQRT`, /6 and /7 of `stim_mem_d8` / `_dc`
  (`regstat.py` must show 0 own mismatches for /6 and /7).  Budgets: FDIV
  110 cycles, FSQRT 131 (1.5x), 35 accepted maximum.
* Reference specials for FDIV (top-level decode, `d_md_op = 1`), in order:
  NaN as for the multiply; inf / inf -> IE + QNaN indefinite; inf / x ->
  inf (sign xor); x / 0 with x != 0 -> inf (sign xor) + ZE (the masked
  response; ZE is raised unconditionally, the reference has no "unmasked"
  variant to preserve); 0 / 0 -> IE + QNaN indefinite; x / inf -> signed
  zero (sign xor); no DE.  An exponent-7FFF form without the integer bit is
  a plain number here as well (the specials need the integer bit) -
  `MODE_U7NUM` applies.  FSQRT: NaN -> the NaN (quieted + IE when it
  signals); -inf -> IE + QNaN indefinite; +inf -> +inf; negative and not
  zero -> IE + QNaN indefinite (this includes negative denormals,
  unnormals and the exponent-7FFF forms); -0 -> -0 and the engine for
  everything else (sign kept), no DE.
* Engines (`fpu_muldiv.v`): DIV quotient = sigA / sigB * 2^66, frame =
  quo >> 3 (>> 2 when the integer bit of quo[66] is clear), E = ea - eb +
  16383 (+16382); operands normalised as for the multiply.  The iterative
  unit gives the quotient with its integer bit at Q[67] in 68 steps
  (`FX_IUGO_DIV` folds a non-zero remainder into the last bit) - one step
  per cycle, so the 110-cycle budget leaves ~40 words for setup, rounding
  and the specials.  T14 applies: a "remainder zero" test reads
  `BC_IURZ` (registered) one word after the step, or gets a parallel
  comparator.
* Decide the iterative unit first (50.6): carry chain as built (550 LUTs)
  or a DSP48E2 cascade - measure on a cut-out before the microcode exists.
* DE (D23) applies, with the golden model's order (`extF80_div.cc`,
  `extF80_sqrt.cc`): unsupported -> invalid first; NaN, then infinity
  results raise no DE; a denormal dividend or divisor raises DE on the
  finite paths, zero x denormal included; the square root raises DE for a
  denormal radicand *before* the negative test, so a negative denormal
  radicand raises DE and IE.  Before the microcode: extend the oracle
  (`tools/make_oracle_de.py`: the DIV dispatch and FSQRT's own special
  block), regenerate `tr_base_de`, add the opcodes to `DE_OPS` in the
  skill tool (`FSQRT` has one operand), and raise the flags in the routine
  like FMUL (`fde=True, fcond=BC_CLS, cls=(port, CLS_DEN, CLT_EQ)` on
  branch-free words; `BC_M32DEN` / `BC_M64DEN` kept in SF7 for the memory
  forms).
* The exponent-7FFF forms without the integer bit: with the dispatch mode
  (D21) they arrive in the normalisation handlers; the divide / square
  root / remainder reference specials need the integer bit, as the
  multiply's do.

### 50.6 Open decisions and LUT-trim opportunities

* **Iterative unit at step 6** (FDIV / FSQRT): carry chain as built
  (549 LUTs with its operand and restore multiplexers; no opcode uses it
  yet) or a DSP48E2 PCIN / PCOUT cascade with the internal P feedback
  (subtract, restore and the partial-remainder register inside the DSPs;
  estimate -300 ... -400 LUTs).  Decide with a measurement on a cut-out
  like the adder experiment of 49.4 *before* the microcode is written -
  the DSP variant changes the microcode interface of a division step.  T14
  applies: a "remainder zero" test reads the registered flag one word
  later, or gets a parallel operand comparator if an iteration loop needs
  it.
* **LUT-trim opportunities** (the first priority; by size - logic LUTs by
  signal cone of the final step-5 synthesis,
  `tools/synth/census.py /work/fpuwork/synth/v2_step5f_default 1 -r`):

  | # | cone (LUTs) | what it is | trim | est. | when / risk |
  |---|---|---|---|---|---|
  | 1 | **VOID (49.9: this is the shared ALU cone, not a private multiplexer; the trim was built and cost +33 LUTs)** - operand-file write path: `ofd_es` 303, `ofd_hi` 300, `ofw` 121 = **724** | the three 68-bit I/O registers of the operand-file write port, each behind a full data-in multiplexer (`WDPASS`) | the three registers take the ALU result only (assembler rule: no `din=` with `d=IO_OFD_*`; the microcode passes values through the ALU, the shifter output via the WRF) | **-450** | any time; no routine writes the operand file before step 11 and the f128 microcode can live with ALU-only sources.  The largest trim available now (about 6 % of the FPU); it shortens register input paths, not the branch loop |
  | 2 | **VOID (49.9: measured -20 LUTs for 32 -> 4 sources)** - A-side data-in multiplexer + CA capture (`ca`) **724** | the 32-way `din_a` multiplexer feeding the capture register CA, the shifter high word and the LZC | keep only the sources the microcode uses (`grep -o "din_a=DIN_[A-Z0-9_]*" fpu_ucode.py | sort -u`), once steps 6-9 have fixed the set | -350 | after step 9 (FDIV, FSCALE, the conversions may need sources); every removed source shortens the capture path, which is in the branch loop (T2) |
  | 3 | **DONE as D28, -244 LUTs (49.9)** - write-data path: `wtag[1]` 148, `tw` 109, `wdata[*]` ~90 = **~350** | the 18-way WDATA multiplexer and the per-mode tag compare | the five stack-port variants (WD_STA / WD_STB, quiet, neg) as one modified port bus | -250 | any time; must keep the T12 rule (tags formed on the sources, never on the multiplexer output) |
  | 4 | iterative unit `iu_r` 458 + `iu_rz_r` 91 = **549** | the restoring-division unit, unused until step 6 | not a trim but the DSP cascade decision above | -300 .. -400 | measured at step 6, before the microcode exists |
  | 5 | sequencer `u_seq` 417 + `seq:uw_reg_6` 46 = **463** | next-address logic, link registers, dispatch adder, replicated for the 7.5 ns loop | none known that does not cost timing margin; look again if the loop margin allows | ? | low priority |
  | 6 | shifter cone `y_r` 859, JAM 162 | the four barrel stages with their input multiplexers; the sticky logic alongside the stages (T15) | none: the structure *is* the timing closure (a two-stage shifter plus a wait cycle would trade cycles for LUTs - not wanted) | - | |
  | 7 | ALU + B multiplexer + multiplier I/O (`prod_c`) 656 | the carry-chain adder is free (49.4), the LUTs are the operand multiplexers | none (the DSP adder experiment saved nothing) | - | |

  Procedure for every trim: change, `tools/lint.sh`, the differential
  against `tr_base_de` (88 files), the skill regression of the affected
  opcodes, `census.py -r` before and after, the LUT metric (three runs)
  and the timing gate; keep it only when the LUT count drops and every
  gate passes (47.8 rule 7); record it in section 49.
* **`AreaOptimized_high`** also closed timing at step 4 (+0.067 ns,
  ~1,000 LUTs fewer).  Re-measure at the end: if the complete FPU still
  passes with it, the final build can take it; the metric stays on
  `Default`.
* **If the timing gate breaks in a later step**: first look whether the
  path is one no microword takes (T14 lesson: an unused multiplexer input
  is still a path), then the data-in multiplexer depth (six LUT levels
  between the control store and the adder's carry chain), then the
  microcode rule.  A LUTRAM control store (+1,150 LUTs per 512 words) was
  rejected for its LUTs.
* **Dispatch mode `FX_MODE` IMM[4] (D21)**: the owner keeps it (49.6);
  the microcode-only variant is documented and kept for a return (50.8).
  FDIV / FSQRT / FPREM use the mode (`MODE_U7NUM` in their `FX_MODE`
  words): no extra words for the exponent-7FFF forms.  The
  unsupported-encoding re-baselining (50.9) makes the mode unnecessary.
* **Reference deviations still open** (v2 reproduces the pre-v2
  behaviour; the golden model / the 486 book differ): unsupported
  encodings (unnormals, exponent-7FFF forms without the integer bit) are
  normalised or counted as plain numbers instead of raising IE - the next
  semantic fix, 50.9; the FXAM condition codes clear C1; the compare
  memory forms convert an f32 / f64 "NaN" to a plain number; compares do
  not raise DE yet (the golden model does for a denormal operand).  (DE
  of the multiply is settled: D23.)

### 50.7 Mistakes of this phase (so they are not repeated)

* Traces: iverilog searches the current directory before `-I` for
  `` `include `` - compile from the DUT directory (`run_trace.sh`,
  `dbg_uc.sh`, `lint.sh` do); always delete `/work/fpuwork/v2/tr` before a
  comparison (a "passing" comparison of stale traces cost an hour).
* Warnings: the synthesis summary used to count critical warnings only;
  four plain `Synth 8-693` (zero-width pads) went unnoticed for four
  rounds.  Both flows print the plain count now; `Netlist 29-101` belongs
  to the flattened runs, the `Route 35-xxx` / `Timing 38-242` notes to the
  out-of-context estimate - both are expected and documented, anything
  else is not.
* Verilog: a pad width of 0 is a warning in Vivado - guard it with a
  conditional generate construct with named blocks; a generate construct
  nested inside another carries no `generate` keyword (iverilog and
  Verilator reject nested regions); implicit widening trips Verilator's
  `-Wall`.
* Vivado: `AreaOptimized_high` is a synthesis-only directive (the placer
  rejects it); the scripts take the implementation directive as a separate
  (5th) argument.  In the utilisation table the number is the 5th
  whitespace-separated field.  Experiment trees copy the tools too - after
  a tool fix, use the repository's `run_timing.sh` with `FPU_ROOT`.
  Never edit a bash script while it runs (bash re-reads it).
* Timing: a path that exists structurally counts even if no word selects
  it; a gate that is closed by microcode convention is invisible to
  static timing - the operand source has to cease to exist (T2).
* FMUL (step 5): the planning note "prod[k] sits at shifter index k + 4"
  was wrong for the high half (k + 8: the A word holds it in bits 67:4) -
  the pair {PHI, PLO} has a 4-bit hole; the first trace showed the result
  shifted by 4.  A conditional *right* shift cannot make a left-shifted
  frame (`prod[127]` would be lost) - the amount register carries the
  decision (`SHREG = 4 + SF`).  `SH_IMM` was silently unsigned in the RTL
  until a routine used a negative amount.  `fop = D8 C8` is FMUL ST(0),
  ST(0) (rm = 0), not ST(1): reading stimulus lines, take the operand
  from ST(rm), and remember that a register the bench did not write holds
  the previous vector's result.  `run_regr.sh` takes the opcode list, the
  output directory, the DUT directory and the job count in that order.
* Exception flags on a word with a branch are unconditional (`FALL`): a
  flag word that also jumps (the zero slot of the FMUL DE fix) raised DE
  for every zero result until the jump and the flag were separated.  One
  condition per word; `end()` takes the comment as its first argument.
* The skill's TestFloat vectors compare the whole status word against
  TestFloat's flags; an x87-only exception (DE) needs its own expected
  value in `fpu_test.py` (`DE_OPS`), or every denormal vector fails.
* Never touch a source while a background flow may still read it - not even
  for a comment: a header edit made during the synthesis / regression runs
  deleted a `` `define `` line, two synthesis runs failed on it and the
  regression processes that compiled in those minutes had to be repeated.
  Write the documentation of a step only after its flows are done, or edit
  documents only.
* A cost attributed to "the last change" is not measured until it is
  isolated: the step-5 synthesis delta (+27 LUTs) looked like the price of
  the dispatch mode; the A/B runs on scratch trees (`FPU_ROOT`, 50.1)
  showed +3 for the mode and +98 for the sign-extending adder - and run to
  run the same path class moves by 0.04 ns, so compare path classes, not
  single slack numbers.

### 50.8 Kept for a return: the variant without the dispatch mode (D21)

The owner keeps the dispatch mode (49.6).  The alternative was built and
validated before that decision; it is step 5 without the routine mode
`FX_MODE` IMM[4] - the exponent-7FFF forms are handled by the routine's
infinity handlers instead of by the dispatch.

* **Where**: `/work/fpuwork/backup_v2_step5_alt_microcode/` (=`v2/` and
  `tools/` of the scratch tree `/work/fpuwork/v2/exp/gamma`).  It is the
  state before the DE fix of 49.6 (588 control-store words): the DE flags
  are independent of the mode and would be carried over from the repo.
* **What differs from the repo** (everything else is identical):
  1. `rtl/fpu/v2/fpu80487.v`: no `u7num` register; `didx` tests
     `(cls_a == CLS_INF)` / `(cls_b == CLS_INF)` directly, and `a_dnn` /
     `b_dnn` have no mode term (the dispatch is op-independent again).
  2. `rtl/fpu/v2/fpu_def.v`: the `FX_MODE` comment without IMM[4].
  3. `rtl/fpu/tools/fpu_ucode.py`: no `MODE_U7NUM` (the FMUL entries set
     `imm = dst << 2`); the infinity slots receive the real infinities
     *and* the exponent-7FFF forms, so `mu_infa` / `mu_infb` first test
     the integer bit (`BC_NAIB` / `BC_NBIB`) and branch to `mu_infau`,
     `mu_infau_i`, `mu_infbu` (nine words): b a real infinity -> `mu_inf`;
     b zero -> `mu_zero`; b without the integer bit -> `mu_pnab`; else
     `mu_pna`; mirrored for `mu_infbu`.  Every word on the way to the
     normalisation handlers carries `din_a=DIN_STB_SIG`, so `lzc_r` stays
     LZC(b) for them (SHREG, B0 and CB are registers and keep their
     entry values).
* **Measured** (Default / none LUTs; WNS at 7.5 ns): 7,043 / +0.152 - the
  dispatch cone >= 0.49 ns, never the limiter; FMUL max 30 / 29 / 28
  (repo with the mode: 7,036 / +0.139, max 26).  Trace-identical to the
  oracle of 49.5 on all 88 files; the skill suites were not run on it.
* **How to return to it**: copy `v2/*` and `tools/*` of the backup over
  the repo's `rtl/fpu/v2` and `rtl/fpu/tools`, re-apply the DE flags of
  49.6 from the repo's `fpu_ucode.py` (the `fde=` words of the result
  paths and the SF7 capture), assemble, and run the gates of 50.2
  (differential against `tr_base_de`, skill regression, timing, LUT
  metric).  Divide / square-root / remainder microcode written with the
  mode needs the same integer-bit tests in its infinity slots.

### 50.9 Next semantic fix: unsupported encodings (unnormals) raise IE like the golden model

The owner wants this fixed (2026-12-07, after step 5).  It changes
*results*, not only flags, so it is a re-baselining phase of its own -
after step 6 or whenever the owner calls for it.

* **What the golden model does** (Bochs 3.1 `cpu/softfloat3e`,
  `/work/fpuwork/bochs_src`; the golden model the transcendentals are
  bit-exact against): `extF80_isUnsupported(a)` = exponent field non-zero
  (0x7FFF included) with the integer bit clear - unnormals and the
  "unnormal NaN" forms.  It is checked *before* the NaN handling of every
  operation that consumes operands (add / sub, mul, div, rem, sqrt, scale,
  roundToInt, the conversions to integer and float): invalid operation +
  the default NaN (the QNaN indefinite).  A compare classes it as a
  signalling NaN: IE + unordered.  Pseudo-denormals (exponent 0, integer
  bit set) are *not* unsupported - they are denormals (D23).  Operations
  that do not inspect operands pass such values unchanged (loads, stores,
  FXCH, FCHS, FABS, the constants); FXAM reports the class without raising
  anything.
* **What v2 and the pre-v2 oracle do today**: an unnormal is normalised
  like a denormal (`sig <<= LZC`, exponent adjusted) by every arithmetic
  routine; the exponent-7FFF forms without the integer bit are a plain
  number for the multiply (dispatch mode D21) and an infinity for the
  add.  The TestFloat suites never contain these encodings (49.7), so
  they do not constrain the fix; the differential stimulus does (about
  6 % unnormal operands from `r80()` in `gen_stim.py`, the exponent-7FFF
  form in its `SPECIALS`, every pair in `spec_FMUL`).
* **What the fix changes in v2**:
  1. the dispatch index (`didx` in `fpu80487.v`) gets an "unsupported"
     class per operand (`cls_a == CLS_UNN`, or `CLS_INF` without the
     integer bit) with the priority NaN > unsupported > infinity > zero >
     denormal, and a slot of its own (two reserved DIDX codes are free);
  2. every arithmetic routine answers it in one word:
     `fx=FX_END, wd=WD_QNAN, fie=True` (compares: unordered codes + IE,
     like an sNaN);
  3. the normalisation handlers keep the denormal cases only (exponent
     field 0, `DIN_*_ESD`), the FMUL paths for the exponent-7FFF forms
     (`mu_infau`, `mu_infau_i`, `mu_infbu`, the dispatch mode D21 and its
     register) and the add's "unnormal NaN = infinity" disappear - fewer
     microcode words, and the dispatch loop gets its timing margin back
     (50.8 becomes moot);
  4. the transcendental microcode (step 12) has to follow the same rule
     (D14: "unnormal / pseudo-denormal encodings follow Bochs" - note
     that Bochs counts pseudo-denormals as denormals, not unsupported);
  5. `D23` precedence: unsupported -> IE, no DE.
* **Procedure**: (a) oracle - either extend `tools/make_oracle_de.py`
  with the unsupported check for every consuming opcode of the pre-v2 top
  level, or (cleaner, since the pre-v2 RTL has no such concept) make the
  Bochs softfloat the oracle for these operand classes through per-opcode
  Python models in the style of `tools/refmul.py`; (b) regenerate the
  reference traces (`tr_base_v3`); (c) the microcode changes above;
  (d) skill tool: nothing to change (no such vectors), but add the classes
  to `tools/gen_spec.py` (every pair of unsupported x everything);
  (e) the full gates of 50.2.  The stock exact-vector suites of the data
  movement opcodes pass unsupported encodings through and stay green.
* **Not part of it** (separate small deviations, to decide one by one):
  FXAM's C1, DE in the compares, the compare memory forms' "NaN is a
  number" conversion (the multiply / divide memory forms of the reference
  convert the same way - a property of the shared converter, D11c).

### 50.10 Task list for the handoff - what to do next, in this order

Every task: read the sections named, do it under the procedure of 50.2
(microcode first, then lint, differential against `tr_base_de`, cycles,
timing gate, LUT metric + `census.py -r`, skill regression, backup, log
entry in 49, ask the owner before the next task).  Done = all gates pass
and the log says so.

| # | task | what to do | read first | done when |
|---|---|---|---|---|
| 0 | **Ask the owner before starting any task below** | state the task, the expected LUT / cycle effect and the risks | 46 (amendments), 50 "Resume here" | owner's go |
| 1 | **DONE 2026-12-12 (49.11, D33)** - **Step 6a - iterative unit decision** | cut-out synthesis + PnR at 7.5 ns of 6 variants (`a`, `b`, `b2`, `c`, `c2`, `dsp2`); 3x `DSP48E2` `PREG=0` cascade + `PATTERNDETECT` won (328 LUTs / 325 routed vs 556 as-built, WNS +2.373 ns) | 47.4.4, 49.11 | done |
| 2 | **DONE 2026-12-12 (49.11)** - **Step 6b - oracle and tools for FDIV / FSQRT** | `DE_OPS` + `ZE` suppression + `FSQRT` `de_flag` in `fpu_test.py`; `ref_div`/`ref_sqrt`/`cvt_mem_v3` in `tools/refmul.py`; `spec_FDIV`/`spec_FSQRT` in `tools/gen_spec.py`; 3 oracle v3 / pre-v2 defects fixed (`uns_op` `d_ze=0`, FSQRT `d_wsel=1` defect 14, FSQRT unary NaN defect 15) | 49.11 | done |
| 3 | **DONE 2026-12-12 (49.11)** - **Step 6c - FDIV / FDIVR, all forms** | D8/DC/DE /6 /7 reg + pop, D8/DC /6 /7 m32/m64; 0 mismatches vs oracle v3 and `ref_div`; `stim_mem_d8`/`_dc` 100% clean across `/0../7`; skill FDIV* 6/6 PASS; max 96/97 of 110 cycles | 49.11 | done |
| 4 | **DONE 2026-12-12 (49.11)** - **Step 6d - FSQRT** | D9 FA (`0x1FA`, slot 2 of `e_d9ff`); 0 mismatches vs oracle v3 and `ref_sqrt`; skill FSQRT PASS; max 91 of 131 cycles; 55/55 skill ops (1,123,632 vectors), 5,935 LUTs, WNS +0.041 ns; backup `backup_v2_step6` | 49.11 | done |
| 5 | **LUT trims** (the first priority; any time after step 6, each its own gated change) | in this order: (a) operand-file write path, est. -450: the three I/O registers `IO_OFD_*` take the ALU result only (assembler: reject `din=` / `din_a=` with `d=IO_OFD_*`; RTL: drop `wd_io`'s WDPASS inputs for them; microcode: no user yet); (b) write-data path, est. -250: the five stack-port WDATA variants as one modified port bus, tags formed on the port fields (T12); (c) the A-side data-in multiplexer, est. -350: remove the `DIN_*` sources no routine uses - **after step 9**; each: change, lint, differential (88 files), skill regression of all opcodes, `census.py -r` before / after, three metric runs, timing gate | 50.6 (table), 49.4 ("Where the LUTs are"), 47.10 (T2, T12) | every trim: LUTs down, all gates pass, a 49.x entry with before / after numbers |
| 6 | **DONE 2026-12-12 (49.12, D34, D35, T16)** - **Step 7 - FPREM / FPREM1 + Bochs pseudo-denormal `exp=1`** | literal Bochs `fprem.cc` + `fpu_trans.cc` on dynamic-count IU (`IO_LOOP`), 80387 PRM Table 4-4 `CCSRC_IU` (`{Q1,0,Q0,Q2}` + `q+1`), Bochs pden `exp=1` across all ops (`DINA` codes 1/3), T16 timing closure; 7,778/7,778 Bochs VPI PASS, 57/57 skill PASS (1,153,153 vecs), 6,006 Default/none / 5,840 Default/full / 5,846 routed LUTs, WNS +0.098 ns; backup `backup_v2_step7` | 49.12 | done |
| 7 | **DONE 2026-12-12 (49.13, D36, D38)** - **Step 8 - FRNDINT, FSCALE, FXTRACT** | microcode only (literal Bochs `extF80_roundToInt` / `extF80_scale` / `extF80_extract`, PC = 64-bit significand, DE per Bochs; `FSCALE` double underflow per the manual); reference = TestFloat (`FRNDINT`) and the compiled Bochs model (golden-gated); 11,297 / 11,297 compiled-model, 60 / 60 skill (1,154,384 vectors), 5,998 Default/none / 5,804 Default/full / 5,793 routed LUTs, WNS +0.059 ns; backup `backup_v2_step8` | 49.13 | done |
| 8 | **DONE 2026-12-12 (49.14, D40, D41, T17)** - **Step 9 - FLD / FST real and integer forms + x87 unmasked/DE/rp fixes** | `FST(P) m32/m64` (`pcfm` precision override), `FILD m16/m32/m64` (`icvt`), `FIST(P) m16/m32/m64` (`WD_ASSEMBLED` zero-LUT output), `DA`/`DE` integer memory forms (`FIADD..FIDIVR`), plus `FLD m32/m64` DE, unmasked-exception suppression (`FX_STEND`/`FX_PUSHA`), and exact `rp` unmasked underflow/overflow (`as_shift` removed); 12-arg Bochs VPI checker over all 279,352 stimulus + spec vectors (**0 failures** on all implemented opcodes), 72/72 skill ops PASS (1,190,105 vectors) + 14/14 4-rounding PASS (140,148 vectors), 1,468/2,048 FOPs decoded (0 mis-decodes), **5,754** Default/full / **6,058** Default/none / **5,096** AreaOpt / **5,827** routed LUTs, WNS **+0.049 ns**; backup `backup_v2_step9` | 49.14, D40, D41, T17 | done |
| 9 | **DONE 2026-12-12 (49.15, D42)** - **Step 10 - FBLD / FBSTP** | microcode-only (+0 LUTs, +71 control-store words -> 1,356/2,048, 89 entry keys): `FBLD` (`DF /4`, Horner `10*acc+d` + `icvt_go`/`ild_push`, 114/155 cycles, 3,000/3,000 identical to `tr_base_v3` & Bochs); `FBSTP` (`DF /6`, `rnd_b4` + `10^18` range check + 60-bit `ALU_DBLBCD` double-dabble + `WD_ASSEMBLED`/`WD_QNAN` + `FX_STEND`, max 235/264 cycles); 95-file Bochs VPI gate 281,122 vectors (**0 failures** on every implemented opcode, incl. `spec_BCD` 1,770), 74/74 skill ops PASS (1,190,297 vectors), 1,516/2,048 FOPs decoded (0 mis-decodes), **5,754** Default/full / **6,058** Default/none / **5,096** AreaOpt / **5,827** routed LUTs, WNS **+0.049 ns**; backup `backup_v2_step10` | 49.15, D42 | done |
| 10 | **DONE 2026-12-07/08 (49.8, section 52)** - **Unsupported-encoding re-baselining** | the whole of 50.9: unsupported class in `didx`, one-word IE + indefinite handlers, denormal-only normalisation, removal of the dispatch mode D21 and the exponent-7FFF paths; oracle = per-opcode Python models of the Bochs softfloat (`refmul.py` style) or an extended `make_oracle_de.py`; `gen_spec.py` extended | 50.9, 49.7 | new reference traces, all implemented opcodes identical, skill suites green, timing margin of the loop back; log entry; 50.8 retired |
| 11 | **DONE 2026-12-13 (49.16, 49.17, D43-D45)** - **Steps 11-12 - `f128` primitives & all 8 transcendentals** | Step 11 (`fpu_f128_ucode.py`, 138k/138k PASS) + Step 12 (`fpu_trans_ucode.py`, 4,096×144 control store → 3,119 words, 18.5 BRAM tiles, 16×68 WRF): all 8 transcendentals (`F2XM1`, `FYL2X`, `FYL2XP1`, `FPATAN`, `FSIN`, `FCOS`, `FSINCOS`, `FPTAN`) **96,000 / 96,000 PASS (2 seeds)**, **3,424 / 3,424** `spec_TRANS`, **284,546 / 284,546** all 96 `stim_*`/`spec_*` files (**0 failures across all 2,048 FOPs**), **82 / 82** skill opcodes PASS (1,190,739 vectors), all cycles <= 8× cap (`FCOS`/`FSIN`/`FPATAN` <= 4× target), **6,081** Default/none / **5,756** Default/full / **5,117** AreaOpt / **5,804** routed LUTs, **WNS +0.165 ns / WHS +0.047 ns**; backup `backup_v2_step12` | 49.16, 49.17, D43-D45 | done |
| 12 | **Cleanup and integration** | delete the pre-v2 engines (list in 48.2), switch `CoreTCL/scripts/add_ao486_sources.tcl` and `CoreTCL/Makefile` to the v2 files (today the core build still uses the pre-v2 FPU), full-core synthesis: no errors, no critical warnings, core <= 70,560 LUTs, FPU <= 15,000 (Default); re-measure `AreaOptimized_high`; rewrite `FPU_notes.md` sections 1-7 (pre-v2) | 48.2, 48.8, 50.6 | the complete core builds and fits; final numbers in 49 |

Small items to fold into the task that touches them (not phases of their
own):

* `stim_allopcodes` becomes a real gate once the oracle's stale C2 is
  patched (`fl_c2 | tr_c2` qualified by the transcendental engine having
  run): then "own mismatches" = unimplemented opcodes only (the
  state-before-equality method of 49.6; move that script into
  `tools/ownall.py`).  Do it with task 2 (the oracle is rebuilt then).
  *(Done 2026-12-08 as `tools/allgate.py` on the `+CLEAR=1` traces, with
  the manual's opcode table as the reference - 49.8, 52.3.)*
* `gen_stim.py --mem-only` also rewrites `stim_allopcodes.hex`: regenerate
  the reference traces right after any stimulus regeneration (compare
  mtimes) - or make `--mem-only` leave that file alone.  *(Done 2026-12-08:
  `gen_allopcodes` is its own function, written by a full run only.)*
* `tools/tb_dbg_uc.v`: print the SW exception accumulators (`fl_*`) per
  cycle - the DE work needed them twice.  *(Done 2026-12-08.)*
* Open flag deviations to decide one by one (50.6): DE in the compares
  (the golden model raises it), FXAM's C1, the compare memory forms'
  "NaN is a number" conversion.
* `AreaOptimized_high`: re-measure when the complete FPU exists; if it
  still meets timing, the final build takes it (~1,000 LUTs).

---

## 51. Handover 2026-12-07 (second session): 486-book re-baselining in progress - completed 2026-12-08, resume at section 52

*Start here.*  Sections 46-50 remain the plan, the as-built decisions and
the log up to the end of step 5.  This section is the working knowledge of
the second session: what the owner decided, what is in the repository right
now (validated to which degree), what was found, what is still open, and
the exact next steps.  Nothing of this section is final until the pending
gates (51.7) have run.

### 51.1 Owner decisions and working rules of this session

* **Re-baselining scope** (asked and answered, 2026-12-07): the FPU is made
  486-book / golden-model compliant for
  A. unsupported encodings (unnormal, pseudo-NaN, pseudo-infinity) -> invalid
     operand (IE + QNaN indefinite; compares: IE + unordered, FUCOM included);
  B. m32 / m64 NaN and infinity operands of the arithmetic and compare
     memory forms are converted like FLD (not to the "plain number 1.f x 2^128");
  C. DE (denormal operand) in the compares (FCOM ... FUCOMPP, FTST);
  D. FXAM: C1 = sign of ST(0), unsupported forms reported as "unnormal".
* **Order**: the re-baselining runs **now, before FDIV / FSQRT** (step 6);
  the FDIV / FSQRT microcode is written once against the final dispatch.
* **Ask the owner before starting the FDIV support** (step 6c).
* **Working rules added by the owner** (binding):
  1. the semantics of an opcode come from the **actual Intel documentation**
     (80387 Programmer's Reference Manual 1987 = the numeric engine of the
     80486DX; a text copy is at `/work/fpuwork/intel_80387_PRM_1987.txt`,
     source `kib.kiev.ua/x86docs/Intel/486/387INTEL.TXT`) and from the
     **80487-fpu-skill** (database, references, tools, golden model);
  2. the **ao486 decoder / glue is not a reference** ("AO486 may not
     accurately handle all opcodes"): never derive FPU behaviour from what
     the CPU happens to pass - only the frozen contract and the
     documentation define the inputs;
  3. where documentation and the pre-v2 reference disagree, the
     documentation wins and the reference is re-baselined;
  4. **"Do not base yourself on pre-v2 sources"**: the pre-v2 RTL is not a
     reference for any semantics.  It is only the carrier of the oracle
     (its engines compute the ordinary cases); every operand rule in the
     oracle must be justified by the Intel documentation or the compiled
     golden model, and a pre-v2 behaviour without such a backing (e.g.
     the 24-bit operand rounding, 51.5) is a **suspect deviation**, never
     a reference.  The oracle is a means to produce reference traces for
     the ordinary cases with minimal effort; a rule that exists only in
     the pre-v2 RTL must not be reproduced in v2 "because the oracle does
     it".
* The DE rule D23 is read from the **compiled** golden model
  (`libx87gold.a`, probes in `/work/fpuwork/v2/step6/gold/`), not from the
  handoff prose (51.4).
* **Open questions are written into this document, not decided by the
  agent** (owner, 2026-12-07): 51.5 is the one open now.

### 51.2 State of the repository (not committed, no backup yet)

Last backup = `/work/fpuwork/backup_v2_step5` (end of step 5).  Everything
below is newer and must be backed up as `backup_v2_rebase` once the gates
pass (51.7).  The session was stopped by the owner at this point for the
handover: **the re-baselining changes are in the tree, the differential
gates are green (51.6), the remaining gates (cycles, timing, LUT metric,
skill regression) have NOT been run**.

| file | change |
|---|---|
| `v2/fpu_def.v` | D21 retired (`FX_MODE` IMM[4] unused); `WD_CVT32/64` + `IMM[6]` = raw NaN; `DIDX_UNSA` = 10, `DIDX_UNSB` = 11; `BC_ANYDEN` = 74, `BC_DECOND` = 75; comments (`CLS_INF`, `BC_R24`) |
| `v2/fpu80487.v` | `u7num` register and its terms removed; `didx` priority **unsupported > NaN > infinity > zero > denormal**; compare engine reports an unsupported operand like an SNaN (unordered + IE, FUCOM included); FXAM per the 486-book table (C1 = sign, unsupported = C3 C2 C0 000); `cc_c1clr` only for the compare engine; `mem_den` / `a_den` / `b_den` wires; conditions `BC_ANYDEN`, `BC_DECOND` |
| `v2/fpu_core.v` | converter: `cvt_num` ("plain number") removed, `cvt_raw` (IMM[6]: quiet bit as encoded); `c64_fin`, converter tags simplified.  **The 24-bit operand rounding (`WD_CVT64R`, `r24_*`) is still in** - open decision 51.5 |
| `tools/fpu_isa.py` | `num=` replaced by `raw=` (IMM[6], WD_CVT32/64 only); `uses_port_b` also looks at `fcond=`; `BC_ANYDEN` / `BC_DECOND` read port b; new rule: `fcond=BC_ANYDEN/DECOND` with `stkb=6` is an error (port b = memc on a routine-end word) |
| `tools/fpu_ucode.py` | 588 words / 56 entry keys: shared `unsup` handler (FX_END + QNaN + IE); `as_tab` / `mu_tab` slots 10, 11 -> `unsup`; memory forms convert with `raw=True` (`cvtm32/64`, entries); compares: one DE flag word (`fcond=BC_DECOND`) before the compare word (FCOM 6, FCOMP 7, FCOMPP 5 cycles); `fcom_m` / `fcomp_m` use `stkb=7`; FMUL / FADD: DE on the words that hold both operands on the stack ports (alignment words, MUL word, zero / infinity words) or unconditionally in the denormal handlers - **never on the end word**; `as_passa` / `as_passb` (denormal + zero passes the denormal unrounded, DE unconditional); `MODE_U7NUM` removed |
| `tools/gen_spec.py` | sets `spec_FMUL` (1042 vectors, true m32 / m64 forms D8 08 / DC 08), `spec_FADD` (1775), `spec_FCOM` (1460), `spec_FXAM` (37); `UNN2` (unnormals at the exponent extremes) |
| `tools/make_oracle_v3.py` | **new**: builds the oracle v3 from `baseline_fixed` (51.3); rule H is implemented but only applied with `ORACLE_H=1` (open question 51.5) |
| `tools/trdiff.py` | **new**: classifies the mismatches between two traces of one stimulus by opcode, operand classes and kind of difference (the first tool to run on a BAD file) |
| `tools/tb_trace.v`, `tools/run_trace.sh` | `+CLEAR=1` (TBPLUS): all eight stack registers zeroed after the FNINIT of every vector -> identical state before every vector -> `stim_allopcodes` is a gate for all 2048 opcodes at once |
| `tools/regstat.py`, `fdiff.py`, `cmpclass.py` | default reference directory = `/work/fpuwork/tr_base_v3` |
| `tools/synth/cut_synth.tcl`, `tools/synth/run_cut.sh` | **new**: synthesis + place / route of a cut-out (`run_cut.sh <tag> <top> <period> <src.v>...`) |
| generated | `v2/fpu_ucode.hex`, `v2/fpu_entry.v`, `v2/fpu_opfile.hex` (by `fpu_ucode.py`) |
| skill | **not yet updated**: `scripts/fpu_test.py` (DE for the add family and the compares, FXAM C1 / unnormal codes, memory forms in all three mod encodings), `scripts/x87_opcodes.py` (note on mod 01 / 10) |

### 51.3 The oracle v3 (`tools/make_oracle_v3.py` -> `/work/fpuwork/baseline_fixed_v3`)

= `make_oracle_de.py` (pre-v2 + 3 fixes + multiply DE) plus rules applied
to the pre-v2 top level, each one derived from the documentation / the
compiled golden model and each one found necessary by the differential:

| rule | what | why it was needed |
|---|---|---|
| A | unsupported operand -> invalid in the dispatch override (state path: `d_res` = QNaN indefinite, f32 / f64 / integer / BCD indefinite for the stores; stack effect kept; FXTRACT pushes two indefinites); `fpu_cmp.v`: unordered + IE, FXAM codes per the book | 50.9 |
| B | f32 / f64 NaN / infinity memory operand: converted like FLD, parked in `mem_r` at step 0 (`mem_spec_r` keeps the fact), two-step sequence; the add engine never sees a parked operand (its specials are resolved in the dispatch: NaN / infinity rules of the add) | the pre-v2 engine mangles the pair (corrupted NaN, stale result register) |
| C | DE: add / sub / multiply = denormal operand and no NaN operand (infinity and zero results included); divide = no NaN, divisor not zero, not inf / inf; FSQRT = non-negative denormal radicand; compares / FTST = no NaN operand (unsupported included), denormal operand incl. the raw m32 / m64 encoding | compiled golden model (51.4) |
| D | FXAM: C1 = sign of `res[1]`; `fpu_cmp.v`: unnormal = 000 | 486-book table |
| E | stale C2 of the pre-v2 top level qualified by the trans engine having run (`eng == 5`) | 49.6 (2) |
| F | every memory form decodes like its mod = 00 form (`casez (q_fopn)`): the ao486 passes the modrm byte as encoded, a displaced operand has mod = 01 / 10, the pre-v2 dispatch listed only mod = 00 | **pre-v2 defect 5** (51.4) |
| G | the denormal fact of a memory operand is latched at the conversion step (`mem_den_r`): the NORMRD step overwrites `mem_r` with the normalised operand before the engine step | the DE of a denormal m32 / m64 operand was lost whenever ST(0) was normal (masked in `stim_mem_*` by their denormal raw ST(0)) |
| - | register-form-only checks: the unsupported test of a memory form looks at ST(0) only (ST(rm) is not an operand) | bisection of `stim_mem_d8` line 51 |
| H | (NOT applied; `ORACLE_H=1`) m64 operand not rounded at PC = 24: the rounder sees PC = 64 for the NORMRD step of the converter | open question 51.5 |

Reference traces: `/work/fpuwork/tr_base_v3` = 91 files (the 88 stimulus
files + `spec_FADD/FCOM/FMUL/FXAM`), generated with the default oracle
(rules A-G); `/work/fpuwork/tr_clear_base` = `stim_allopcodes` with
`+CLEAR=1`.  **`tr_base_v3` replaces `tr_base_de`** (the DE oracle of
49.6).  The 37 pass-through files (loads, stores of 80 bits, FXCH, FCHS,
FABS, constants, control words) are identical in `tr_base_de` and
`tr_base_v3`; the 51 consuming-opcode files changed.

**What the oracle is, and is not** (owner's rule 51.1 (4)): a means to
produce reference traces for the ordinary cases with minimal effort.  Its
engine paths are the pre-v2 RTL; the operand rules A-G were each justified
by the documentation or the compiled golden model.  Where the pre-v2 RTL
has a behaviour that no documentation backs, the oracle reproduces it
until the owner decides (51.5) - a clean differential against the oracle
then means "v2 = oracle", nothing more.

### 51.4 Findings of this session

**Corrections to the handoff prose (read from the compiled golden model,
`/work/fpuwork/v2/step6/gold/{de_probe,probe2,probe3}.cc`):**

* FMUL inf x denormal **raises DE** (extF80_mul.cc `infArg`); 49.7 had
  dropped DE from the infinity results by misreading the source.  Aligned
  in v2, the oracle and (pending) the skill tool.
* A negative denormal FSQRT radicand raises **IE only** (the sign test
  precedes the denormal test in extF80_sqrt.cc); 50.5 / 49.7 say "DE and IE".
* FDIV: inf / denormal and denormal / inf raise DE; x / 0 raises ZE only
  (even with a denormal dividend); 0 / denormal raises DE; inf / inf and
  0 / 0 raise IE only.  (Encoded in the oracle; the v2 microcode comes with
  step 6.)
* Add: inf +- denormal raises DE; NaN operand -> no DE.
* Compares: DE for a denormal operand (pseudo-denormals included, a
  denormal m32 / m64 encoding included) when no operand is NaN; unsupported
  -> IE + unordered even for FUCOM.
* In every operation `extF80_isUnsupported` is checked **before** the NaN
  handling: an unsupported operand beats a NaN operand (the `didx` priority).
* Unsupported operand -> f32 / f64 QNaN indefinite, integer indefinite,
  BCD indefinite, QNaN indefinite (roundToInt, scale, rem): conversions
  raise IE.

**Pre-v2 defects found (the pre-v2 FPU is still what the core build uses,
48.2 / task 12):**

5. **Memory forms with an addressing displacement are decoded as reserved
   opcodes.**  The ao486 passes `cmd_fop = {ESC, modrm}` with the mod bits as
   encoded (`rtl/ao486/fpu_glue.v`), and the Intel encoding of every memory
   form is `ESC oo`*reg*`mmm disp` (any memory addressing mode, displacement
   optional): `FADD [EBP+8]` arrives with mod = 01 and the pre-v2 top level
   (which lists only mod = 00) answers IE + QNaN indefinite.  Found with the
   all-opcodes gate; v2 is correct (its entry key uses "mod == 11 or not").
6. The denormal m32 / m64 operand DE of the oracle (rule G) - oracle only.
7. Reserved DE register encodings (DE C8+i, D0+i ...) are decoded by the
   pre-v2 top level like DD (FFREE / FST / FSTP / FUCOM ...): shown by the
   all-opcodes gate as mismatches in groups D6 /2 /3 reg.  v2 answers
   "reserved -> IE".  **To verify against the Intel manual at cleanup**
   (task 12) before the oracle is changed.
8. **Suspect**: the 24-bit rounding of m64 operands at CW.PC = 24 (FLD m64
   and the arithmetic memory forms) has no backing in the Intel manual and
   contradicts the compiled golden model - open question 51.5 (v2 and the
   pre-v2 RTL both do it; not changed).

**Iterative unit (step 6a, cut-out in `/work/fpuwork/v2/step6/iu/`):**

* As built (sign defect fixed), stand-alone on xczu3eg, 7.5 ns:
  **556 LUTs** (551 routed), 429 FFs, 24 CARRY8, 0 DSP, **WNS +2.151 ns**,
  WHS +0.046 ns (`/work/fpuwork/synth/cut_iu_a`).  Plenty of timing margin
  for a restructure; the DSP-cascade variant was not built.
* **Latent defect**: `t_full = {1'b0, sub_a} - {1'b1, sub_bv}` subtracts an
  extra 2^136, i.e. the "T >= 0" flag is inverted (`iu_cut.v` has the fix:
  `- {1'b0, sub_bv}`).  Must go into `fpu_core.v` with step 6.
* **Latent limitation**: the square-root mode takes its radicand pairs from
  `D[135:72]` only (32 pairs, `iu_k[7:5] == 0`); the odd-exponent radicand
  (sig << 71 in the reference scaling) cannot be placed.  Proposed (not
  built): an `iu_odd` mode that starts with the constant pair {0, 1} and
  reads pair k-1 of the even radicand (sig << 72), 69 steps; the root is
  then `Q[68:1]` (= even placement shifted, exactly the reference's
  `sqrt_scale`), taken through the shifter.
* The LUT question for the IU is open: a restructured step (operands
  stored pre-shifted so that `iu_first` and the sqrt shift disappear) is
  estimated at 400-470 LUTs; measure on the cut-out before deciding.

### 51.5 OPEN QUESTION for the next agent / the owner: the 24-bit rounding of m64 operands at CW.PC = 24

> **RESOLVED 2026-12-07 (owner): remove the operand rounding** - decision D25,
> the evidence and the measurement in 49.8.  The text below is the record of
> the question as it was left; where it says "do not change" that no longer
> applies.

**Status: open - deliberately NOT decided in this session** (owner: "leave
that question open for the next agent").  Nothing in v2 or in the default
oracle was changed for it.

What exists today: v2 (inherited from the pre-v2 RTL, 49.3 / D11c) rounds
an m64 operand to 24 bits when CW.PC = 24 - on FLD m64 (`fldm64` ->
`WD_CVT64R`) and on the arithmetic memory forms (`cvtm64`) - and raises PE
when inexact.  The default oracle (pre-v2 NORMRD through the shared
rounder) does the same, so the two agree (differential clean) - **that
agreement is not evidence** (51.1 rule 4: both come from the same source).

What the documentation and the golden model say:

* Intel 80387 Programmer's Reference Manual 1987 (the numeric engine of
  the 80486DX; `/work/fpuwork/intel_80387_PRM_1987.txt`): "The
  precision-control bits affect the results of only the following five
  arithmetic instructions: ADD, SUB(R), MUL, DIV(R), and SQRT. No other
  operations are affected by PC" (sec. 2.1.3); "The 80387 allows results
  to be calculated with either 64, 53, or 24 bits of precision" (sec.
  2.2.4); FLD: "Single and double real source operands are converted to
  extended real automatically" (sec. 4.3.1).  The manual nowhere describes
  a rounding of double-precision operands before an operation.
* Compiled golden model (`/work/fpuwork/v2/step6/gold/probe3.cc`): at
  PC = 24 `f64_to_extF80(1 + 2^-52)` is exact and raises no flag;
  FADD / FMUL / FDIV / FSQRT of it with 1.0 give the result rounded to 24
  bits with PE - the result, not the operand.
* The 486 book of the skill (Brey): "PC - the precision control sets the
  precision of the result".

**Doubts (recorded, not resolved)**: (a) the agent has a vague
recollection of an Intel SDM sentence about double-precision operands being
rounded to single precision at PC = 24 for 8087 / 80287 compatibility and
could not locate it - the next agent should search the IA-32 SDM Vol. 1
(sec. 8.1.5.x "Precision Control Field") and the 486 programmer's reference
before deciding; (b) real-hardware evidence is not available to this
project; Bochs is hardware-validated by its authors and is the declared
golden model (D23); (c) no stock suite covers the case (the skill's
TestFloat memory forms run at PC = 64 only, `stim_mem_*` ties v2 to the
oracle).  The agent's reading of the evidence favours removing the operand
rounding; the owner decides.

If the decision is "remove": v2 - `fpu_core.v` (`WD_CVT64R` path, `c64_fin`,
`r24_*`, `inex24`, `r24_need`), `fpu80487.v` (`m64_pe`, `BC_R24/NR24`,
ports), `fpu_def.v`, `fpu_isa.py` (reject `WD_CVT64R`), `fpu_ucode.py`
(`cvtm64` one word, `fldm64` two words); oracle - `ORACLE_H=1
tools/make_oracle_v3.py ...` (rule H is implemented but not applied by
default; it lets the rounder see PC = 64 for the NORMRD step of the
converter), regenerate `tr_base_v3`; add the case to the skill tool
(FLD m64 / FADD m64 at PC = 24 against `f64_to_extF80` / `extF80_add` with
rounding precision 32); then the gates 51.7.  Measured effect of H on the
oracle (`/work/fpuwork/v2/step6/rebase/pcprobe.hex`, `+CLEAR`): FLD m64 of
1 + 2^-52 and of the largest double at PC = 24 - no PE (PE today); the
arithmetic memory forms unchanged on these vectors.

### 51.6 Gate results at the handover

* Differential vs oracle v3 (`tools/cmp_trace.py /work/fpuwork/tr_base_v3
  /work/fpuwork/v2/tr`): every file of an implemented opcode **identical** -
  data movement, control words, compare family / FTST / FXAM, FADD / FSUB /
  FSUBR (9 files), FMUL (3 files), `spec_FADD`, `spec_FCOM`, `spec_FMUL`,
  `spec_FXAM`.  Differing = unimplemented opcodes only (FDIV / FSQRT /
  FPREM / FRNDINT / FSCALE / FXTRACT, integer and BCD forms, real stores,
  transcendentals) plus `stim_mem_d8` / `_dc`, whose implemented /digits
  (0, 1, 2, 3, 4, 5) show **0 own mismatches** (`tools/regstat.py`; /6 /7 =
  FDIV = step 6) - the regstat numbers were taken before the oracle's last
  change (G); re-run it.
* All-opcodes gate (`+CLEAR=1`, `tr_clear_base` vs `tr_clear_v2`): 942 of
  2048 vectors differ, all in unimplemented / reserved groups **except
  D4 /5 mem: 3 vectors** (FSUBR m64 at PC = 24): v2 rounds the m64 operand
  (PE) where the oracle raises IE only (its unsupported-operand path never
  converts) - open question 51.5; the remaining unimplemented groups are
  D0 /6 /7 (FDIV), D1 /2 /3 (FST m32), D1 /5 /6 /7 reg (FPREM1, F2XM1,
  FYL2X, FPTAN, FPATAN, FXTRACT), D2 and D6 mem (integer forms), D3 /0
  /2 /3 (FILD / FIST m32), D3 /5 (FLD m80), D4 /6 /7 (FDIV m64), D5 /2
  /3 (FST m64), D6 /0 ... /7 reg (DE register forms incl. the reserved
  encodings of pre-v2 defect 7), D7 mem (FBLD, FILD / FIST m16 / m64,
  FBSTP) and D7 /4 reg.
* Lint: Verilator + iverilog clean; `fpu_msb` unit test PASS.
* Not yet run on the re-baselined RTL: cycles table, timing gate, LUT
  metric, skill regression, synthesis of any kind.

### 51.7 Pending work to finish the re-baselining phase, in this order

1. **Open question 51.5 stays open**: do not change v2 or the default
   oracle for it; present the evidence of 51.5 to the owner (and, if the
   owner asks, the SDM search) before any change.  Steps 2-9 below are
   valid with the question open.
2. `tools/lint.sh`, `tools/run_unit.sh`.
3. `rm -rf /work/fpuwork/v2/tr && tools/run_trace.sh ../v2
   /work/fpuwork/v2/tr /work/fpuwork/stim 40`, then `cmp_trace.py` vs
   `/work/fpuwork/tr_base_v3` (expect: implemented opcodes identical) and
   `tools/regstat.py stim_mem_d8 stim_mem_dc` (0 own mismatches for
   /0 /1 /2 /3 /4 /5); then the all-opcodes gate:
   `TBPLUS="+CLEAR=1" tools/run_trace.sh ../v2 /work/fpuwork/tr_clear_v2
   /work/fpuwork/stim_clear 4` and classify with `trdiff.py` (expect:
   unimplemented / reserved groups only).
4. `tools/cyc_table.py /work/fpuwork/v2/tr`: every implemented opcode
   within 46.2 (compares +1 cycle: FCOM 6 / 8, FCOMP 7 / 8, FCOMPP 5 / 8;
   FMUL / FADD unchanged).
5. Skill tool: update `/work/.opencode/skills/80487-fpu-skill/scripts/
   fpu_test.py` (`DE_OPS` = FMUL family + FADD / FSUB / FSUBR families with
   the rule "denormal operand and no NaN operand" (infinity operands no
   longer suppress DE); the compare vector builder adds `de_flag`; FXAM
   model: C1 = sign, denormal = C3|C2, unsupported = 000; memory forms
   tested with mod = 00 / 01 / 10 (`resolve_fop` + `_idxs` for "mem"));
   note the mod encodings in `x87_opcodes.py`.  Back up the skill script
   first (`/work/fpuwork/fpu_test.py.bak_before_rebase`).
   Then `tools/run_regr.sh tools/ops_v2.txt /work/fpuwork/reg_v2_rebase 40`.
6. Timing gate: `FPU_FILES=fpu_files_v2.tcl tools/synth/run_timing.sh
   v2_rebase_timing 7.5 Default 8 Default` (~15 min, background).
7. LUT metric: `FPU_FILES=fpu_files_v2.tcl tools/synth/run.sh v2_rebase_<m>
   Default none|full 8`, `AreaOptimized_high full`; `tools/synth/census.py
   /work/fpuwork/synth/v2_rebase_default 1 -r 50`.  Expected: about the
   step-5 number (7,036) minus the `u7num` register and the "plain number"
   converter paths, plus the FXAM / compare / DE-condition logic.
8. Back up: `cp -r rtl/fpu/v2 rtl/fpu/tools /work/fpuwork/backup_v2_rebase`
   (+ copy of the skill script and both documents).
9. Documentation: log entry **49.8** in this file (gates, numbers,
   findings 51.4), decision register (D21 retired, D23 refined by 51.4,
   new D24 "486-book operand rules"; 51.5 recorded as open), 47.3 / 47.4 /
   47.10 (raw NaN bit, new conditions and the "never on the end word"
   rule), 47.9 table; `FPU_notes.md` short pointer.
10. **Stop and ask the owner before step 6c (FDIV).**  Step 6 then starts
    from: IU fixes in `fpu_core.v` (sign, odd mode), the oracle already
    carries the FDIV / FSQRT DE rules, and the microcode needs no
    exponent-7FFF paths.

### 51.8 Where things are (additions to 50.1)

| what | where |
|---|---|
| oracle v3 | `/work/fpuwork/baseline_fixed_v3` (build: `tools/make_oracle_v3.py /work/fpuwork/baseline_fixed /work/fpuwork/baseline_fixed_v3`) |
| reference traces | `/work/fpuwork/tr_base_v3` (91), `/work/fpuwork/tr_clear_base` (all-opcodes, +CLEAR) |
| v2 traces | `/work/fpuwork/v2/tr` (91), `/work/fpuwork/tr_clear_v2` |
| all-opcodes stimulus | `/work/fpuwork/stim_clear/stim_allopcodes.hex` (copy of `stim/stim_allopcodes.hex`; run with `TBPLUS="+CLEAR=1"`) |
| golden-model probes | `/work/fpuwork/v2/step6/gold/` (`de_probe.cc` DE rules mul / div / sqrt, `probe2.cc` add / compare / conversions, `probe3.cc` PC = 24 operand rounding); build line in each header comment pattern: `g++ -std=c++11 -w -O2 -include $H/bochs_types.h -I $G -I $H -I $G/bochs/cpu -I $G/bochs/cpu/softfloat3e/include <probe>.cc $G/libx87gold.a` with `$G = /work/.opencode/skills/80487-fpu-skill/work/bochs_golden`, `$H = .../scripts/bochs_golden` |
| Bochs sources | `/work/fpuwork/bochs_src/bochs/cpu/{softfloat3e,fpu}` (the fpu/ directory was extracted from the skill's tarball this session) |
| Intel 80387 manual | `/work/fpuwork/intel_80387_PRM_1987.txt` (9100 lines; sec. 2.1.3 / 2.2.4 precision control, 3.1.7 unsupported formats, Appendix C = 80387 vs 80287 / 8087) |
| IU cut-out | `/work/fpuwork/v2/step6/iu/` (`iu_cut.v`, `tb_iu_cut.v`, `check_iu.py`, `run_a.log`); synthesis in `/work/fpuwork/synth/cut_iu_a` |
| session scratch | `/work/fpuwork/v2/step6/rebase/` (probe vectors, oracle patch drafts, dbgv = v2 copy with a PE/IE-rise monitor) |

### 51.9 Mistakes of this session (so they are not repeated)

* `rep()` anchors copied from a terminal instead of the file fail on
  indentation; read the exact lines (`cat -A`, `sed -n`) first - and never
  put a replacement that contains `"""` inside a `"""` literal
  (`make_oracle_v3.py`): write the texts to files or use the edit tool.
* The oracle's `mul_den` wire is produced by `make_oracle_de.py`; a v3
  change of it must be a `rep()` on the generated file, not an edit of a
  literal in `make_oracle_v3.py`.
* `uses_port_b` ignored `fcond=`: an end word carrying `fde=True,
  fcond=BC_ANYDEN` silently read ST(0) on port b (the DE of inf + denormal
  was lost).  Every new condition that reads a stack port must be added to
  `_PORT_B_CONDS` **and** `uses_port_b` must honour `fcond`.
* Flags on a word with a branch are unconditional (`FALL`): `fde=True` on
  the `as_passa/b` branch words raised DE for every zero operand.  Put the
  flag on the following (non-branching) word.
* The dispatch order matters: the zero slots come **before** the denormal
  slots, so a true denormal with a zero operand reaches `as_zera/zerb`;
  deleting the "no integer bit -> pass through" words (thought to be
  unsupported-form only) broke `den + 0`.  `spec_FADD` caught it.
* `trdiff.py` indexes: `q[2:]` = timeout, r0..r7, result, sw, cw, tw, ...
  (result = index 9, sw = 10, tw = 12); printing `A[8]` as "res" chased a
  phantom "stale result register" for an hour - the oracle's result port
  is fine.
* `tools/dbg_uc.sh <dir> <stem> <line>` takes the file name **without**
  `.hex` and replays from line 2; it has no `+CLEAR`.
* `run_cut.sh` resolves its source paths before `cd`; the first run failed
  with "File ... does not exist".
* The m32 / m64 "memory form" lines of the old `gen_fmul` were register
  forms (D8 C1 = FMUL ST(0), ST(1)); a true memory form is D8 /1 with
  mod = 00 (0x008), 01 (0x048) or 10 (0x088).

### 49.8 2026-12-07/08 - re-baselining complete: 486-book operand rules, decode per the manual's opcode table, exact operand conversion

* **Owner's decisions of this phase.** Scope A-D of 51.1 (unsupported
  encodings invalid; m32 / m64 NaN / infinity memory operands converted like
  FLD; DE in the compares; FXAM per the book) and, on the open question 51.5,
  **remove the 24-bit operand rounding** (D25).  The FPU follows the Intel
  80387 manual (the numeric engine of the 80487); where the pre-v2 RTL, the
  oracle or the skill disagreed with it, the manual won (D24-D27).
* **What changed in v2** (`rtl/fpu/v2`, `rtl/fpu/tools`; backup
  `/work/fpuwork/backup_v2_rebase`):
  * *Operand rounding removed* (D25): `WD_CVT64R`, `BC_R24`, `BC_NR24`,
    `BC_M64INEX`, the `r24_*` rounder of the converter, the core's `memc` /
    `inex24` / `r24_need` ports and `m64_pe` are gone; `fldm64` is two words
    (memc, push), `cvtm64` one word.  Oracle rule H is the default.
  * *Decode per the manual's opcode table* (D26): FCOMPP = `DE D9` and
    FUCOMPP = `DA E9` through indexed slot tables; DA register forms, DC
    D0+i / D8+i, DE D0..D8 / DA..DF, DF E1..E7, D9 D1 reserved.  Entry keys
    56 -> 49, control store 588 words.
  * *FXAM infinity = 011* (D27), one line in `fxam_cc` and in the oracle's
    rule D.
  * *Denormal memory operand on both stack ports*: `a_den` carries the
    raw-encoding term (`arg_mem && amc`) like `b_den` - FSUBR / FSUBRP /
    FSUBRS m32 / m64 with a denormal operand and a normal ST(0) raised no DE.
  * (The re-baselining of the previous session is part of this state:
    `unsup` handler and `DIDX_UNSA/B`, raw NaN bit, `BC_ANYDEN` /
    `BC_DECOND`, FXAM C1, D21 retired.)
* **The oracle v3** (`tools/make_oracle_v3.py`, `/work/fpuwork/baseline_fixed_v3`)
  now applies rules A-I: A unsupported encodings, B NaN / infinity memory
  operands like FLD, C DE per the compiled golden model, D FXAM (infinity
  row corrected), E stale C2, F every memory addressing mode, G the
  denormal fact of a memory operand latched, **H operand conversion exact at
  every PC (now the default)**, **I the opcode table of the manual** (DE D9
  FCOMPP, DA E9 FUCOMPP, DE D1 / DC D0+i / D8+i / D9 D1 / D9 EF reserved,
  `cmp_is_op` and `cons_bin` follow).  Reference traces `tr_base_v3`:
  92 files, 302,014 vectors.
* **The skill** (`/work/.opencode/skills/80487-fpu-skill`): the database had
  FCOMPP on `DE D1` and FUCOMPP on `DE D9` - the result of an earlier
  "textbook correction" (`REFERENCES.md`) that cited the SDM wrongly; the
  textbook had FCOMPP right.  Corrected in `x87_opcodes.py`, the textbook
  lines and the correction log; settled by the manual's Appendix A, the SDM,
  NASM `insns.dat` and the AMD manuals.  `fpu_test.py`: `DE_OPS` = the add,
  subtract, multiply and compare families + FTST with the rule "denormal
  operand and no NaN operand" (an infinity operand or result no longer
  suppresses DE), DE on the compare vectors and FTST, the FXAM model per
  Table 4-8 with one operand of every class (`FXAM_CLASSES`), memory forms
  run once per addressing mode (mod = 00 / 01 / 10), FLD m32 / m64 run at
  CW.PC = 24 and 53 as well, and true denormals in the operand pool (the
  entry labelled "smallest denormal" was the smallest *normal*, so the pool
  held no denormal at all).  The pool then exposed a third tool defect: the
  tag model `X87.cls` classed every non-zero, non-NaN / infinity value
  "valid" - "A denormal in a register is tagged special" (manual, sec.
  3.2), as the FPU does (FFREE: 3 of 50 vectors failed on the tag word in
  the first regression run, until the model was corrected).
  `references/fpu_validation.md` documents these.
* **Tools** (46.5): `i387_table.py` (the manual's table as a 2048-entry
  reference), `allgate.py` (the all-opcodes gate), `trdiff.py` (its operand
  classifier tested the whole upper half instead of bit 63 and called
  unnormals "norm"), `tb_dbg_uc.v` prints the exception accumulators and the
  SF flags per cycle, `gen_spec.py` adds `spec_MEMDEN` (1,680 vectors: a
  denormal / normal m32 / m64 operand with an *independent* normal ST(0)).
* **Stimulus**: `stim_FCOMPP` = `6D9`, `stim_FUCOMPP` = `2E9`, `spec_FCOM`
  (1,432, without `D9 D1`), `spec_MEMDEN`; 92 files.
* **Findings** (the all-opcodes gate against the manual's table, and the
  differential on the new vectors):
  * v2 executed **78 reserved encodings** as instructions - and two real
    instructions on the wrong routine: DA C0+i as FADD,
    DA D0+i / D8+i and DC D0+i / D8+i as FCOM / FCOMP, DA E0+i as FSUB, DA
    E8+i as FSUBR - the real **FUCOMPP (`DA E9`) ran as FSUBR** - DE D0..D7
    as FCOMPP, DE D8 / DA..DF as FUCOMPP (**`DE D9` = FCOMPP ran as
    FUCOMPP**: no IE on a QNaN), DF E1..E7 as FSTSW AX, D9 D1 as FCOMP
    ST(1).  Cause: a non-indexed entry is keyed on {ESC, reg, regform}
    - the rm field is ignored - and the skill database carried the wrong
    FCOMPP / FUCOMPP codes.  The pre-v2 FPU shares most of it (defects 7,
    9-12 in 52.4); its regression could not see it because testbench and DUT
    used the same wrong codes.
  * **FXAM reported infinity as NaN** (001) - in v2, in the first oracle rule
    D, in the pre-v2 FPU and in the skill's model: four copies of one
    mistake that no shared-source comparison can find (D27).
  * **51.5 measured** (`/work/fpuwork/v2/step6/gold/probe4.cc`, generated by
    `mk_pcq2.py`; stimulus `rebase/pcq2.hex`): x = -(4 + 2^-22) is exactly a
    24-bit rounding tie; with y = -(1.33e-15) the exact sum is above the
    tie.  Golden model at PC = 24: FADD = `C0018000010000000000` =
    -(4 + 2^-21), `f64_to_extF80(x)` exact with no flags; v2 before the
    fix: -4.0 and PE on FLD m64 - a double rounding, wrong by one ulp.
  * The memory-form files could not find the DE bug of the FSUBR family:
    the bench writes the raw operand into ST(0) as well, so ST(0) is a
    denormal whenever the operand is and DE was raised for ST(0) anyway.
    `spec_MEMDEN` makes the operand double as a valid ST(0) (a negative m64
    carries bit 63 = the integer bit; for m32 bit 63 of OPA is set; the high
    16 bits of OPA are ST(0)'s sign / exponent).
* **Gates at the end of the phase** (state of `rtl/fpu/v2`, `rtl/fpu/tools`
  and the skill):
  * Differential vs oracle v3 (92 files, 302,014 vectors): **53 files
    identical - every implemented opcode** (data movement, control words,
    compare family / FTST / FXAM, FADD / FSUB / FSUBR, FMUL, `spec_FADD`,
    `spec_FCOM`, `spec_FMUL`, `spec_FXAM`, `spec_MEMDEN`); the other 39
    differ only in unimplemented opcodes (FDIV family, FSQRT, FPREM,
    FRNDINT / FSCALE / FXTRACT, integer / real loads and stores, BCD, the
    /6 /7 and integer memory forms, the transcendentals).  `regstat.py`:
    0 own mismatches for /0 ... /5 of `stim_mem_d8` / `_dc`.
  * All-opcodes gate (`tools/allgate.py`, `+CLEAR=1`, 2,048 FOPs): v2
    decodes **646 encodings (38 mnemonics), all instructions of the manual**;
    877 vectors differ = unimplemented instructions only (the manual lists
    1,620 instruction encodings, 428 reserved); **0 differing vectors of an
    implemented opcode, 0 mis-decoded reserved encodings, 0 oracle
    deviations on a reserved encoding** (at the start of the phase: 942 /
    940 differing, 78 reserved encodings executed as instructions).
  * Cycles (max / 1.5x budget): FADD family 28 / 30, FMUL family 22 / 24
    (step 5: 25 / 24), FLD m64 2 / 4 (3), FLD m32 3 / 4, FCOM 5 / 8, FCOMP,
    FCOMPP, FUCOMPP 6 / 8, FUCOMP 6 / 8, FTST 4 / 8, FXAM 3 / 8, FXCH 3 /
    4, FLD const 3 / 12, the control words 1-2; nothing over budget.
  * Verilator lint and iverilog elaboration clean; `fpu_msb` unit test PASS.
  * Synthesis, standalone `fpu80487` on xczu3eg-sfvc784-1-e
    (`/work/fpuwork/synth/v2_rebase_*`); the metric run has 0 warnings, the
    two flattened runs only the informational `Netlist 29-101`:

    | run | LUTs | FFs | CARRY8 | DSP | Block RAM | step 5 LUTs |
    |---|---:|---:|---:|---:|---:|---:|
    | Default / none (metric) | **6,881** | 1,498 | 71 | 16 | 10 RAMB36 | 7,036 |
    | Default / full | 6,988 | 1,498 | 71 | 16 | 10 | 7,163 |
    | AreaOptimized_high / full | 5,815 | 1,498 | 71 | 16 | 10 | 5,918 |

    Net against step 5: **-155 LUTs** (Default / none; -175 and -103
    flattened / area directive), -3 FFs, -4 CARRY8.  Attribution
    (`census.py v2_rebase_default 1 -r`; 7,192 logic LUTs incl. route-through,
    step 5: 7,382): `u_core` 5,745 (5,954: the rounder of the converter and
    the "plain number" path are gone), top 1,396 (1,377: the unsupported
    class in `didx`, the compare engine, FXAM, `a_den`), sequencer 51.  By
    signal cone: shifter `y_r` 791, A-side data-in + CA 722, ALU / B
    multiplexer `prod_c` 660, **operand-file write path 738** (`ofd_hi` 341,
    `ofd_es` 291, `ofw` 106 - still the largest trim, 50.6), iterative unit
    554, sequencer 424, LZC 167, write-data tags 152, JAM 114, tag word 111.
  * Timing gate (`run_timing.sh v2_rebase_timing 7.5 Default 8 Default`):
    **WNS +0.209 ns, WHS +0.046 ns, 0 critical warnings**, 7,021 routed
    LUTs, 1,668 FFs; synthesis log 0 warnings, the implementation log the
    102 informational notes of the out-of-context estimate.  Limiting
    classes as at step 5 (T1h): control store -> stack -> data-in ->
    shifter -> WRF / `Y_r` (+0.209 ns, 272 endpoints; was +0.250) and the
    branch loop through the sign flag (+0.215 ns, 77; was +0.171) - no new
    class, the `a_den` term of `BC_ANYDEN` / `BC_DECOND` does not limit.
  * Skill regression `tools/run_regr.sh tools/ops_v2.txt
    /work/fpuwork/reg_v2_rebase`): **48 / 48 PASS, 843,936 vectors** (step 5:
    838,219; the nine FADD / FSUB and the six compare suites carry DE now,
    FCOMPP / FUCOMPP run on `DE D9` / `DA E9`, FLDM32 / FLDM64 on three
    addressing modes and at PC 24 / 53 / 64: 3,000 / 3,840 vectors).  The
    first run of this phase came out 47 / 48 - FFREE failed 3 of 50 vectors
    on the tag word: the FPU was right (denormal = tag special), the
    skill's tag model was not.  The differential, the all-opcodes gate and
    the cycle table were taken before a comment-only edit of
    `fpu80487.v`; the regression compiled the final tree, and the LUT and
    timing runs saw RTL that differs from the final one by that comment
    only.
  * The new tests have teeth - run against the v2 of the start of this
    session (`backup_v2_rebase_pre`): FXAM FAIL (infinity 001), FLDM64 FAIL
    (operand rounded at PC = 24, PE), FCOMPP FAIL (ran as FUCOMPP on `DE
    D9`), FUCOMPP FAIL (ran as FSUBR on `DA E9`); the current v2 passes all
    four.
* **Next**: step 6 (FDIV / FSQRT on the iterative unit) - the owner is asked
  before it starts (section 52).

---

## 52. Handover 2026-12-13 (FINAL): Task #12 complete — v2 promoted, AO486 core integrated & timing-closed on xczu3eg (WNS +0.040 ns, 0 CW/Errors, bitstream generated, 13/13 Robot tests PASS, OSD fixed)

> **For the work after Task #12 go to section 53** (2026-12-17: LUT reduction
> phase 2 - the fit of the whole core, the LUT map of the current tree, the
> candidate trims, and the FPU-disabled behaviour of the "486SX" mode).
> Section 52 stays the record of the integration.

*Start here.*  Sections 46-49 hold the plan, the as-built decisions (D01-D45, T1-T17),
the microcode rules and the log; 50 and 51 are the earlier handovers.
**All 12 bring-up steps AND Task #12 (Cleanup & AO486 Core Integration) are complete and 100% green**
(49.11 Step 6, 49.12 Step 7, 49.13 Step 8, 49.14 Step 9, 49.15 Step 10, 49.16 Step 11,
49.17 Step 12, **49.18 Task #12 Integration**).

**Read first - the reference rule (D39, owner 2026-12-12):** Berkeley TestFloat 3e
wherever it has a function; the compiled Bochs x87 model (`tools/golden.sh`,
12-argument `check_x87.vpi`) for all 8 transcendentals (bit-exact) and for what
TestFloat does not model (`FSCALE`, `FXTRACT`, `FPREM`, `FIST(P) m16`, `FBLD`,
`FBSTP`, DE, unmasked responses, unsupported encodings, pseudo-denormals,
integer/BCD indefinites).  Every single implemented opcode (all 1,524 FOPs,
including all 8 transcendentals) is validated with **0 failures**.

### 52.1 State of the v2 FPU and AO486 Core Integration

* **Task #12 complete — v2 promoted & full AO486DX core integrated (`AO486_Senhor`, 49.18)**:
  * **Promotion & cleanup**: promoted the 8 v2 files (`fpu80487.v`, `fpu_seq.v`, `fpu_core.v`, `fpu_opfile.v`, `fpu_def.v`, `fpu_entry.v`, `fpu_ucode.hex`, `fpu_opfile.hex`) directly into `AO486_Senhor/rtl/fpu/`, deleted obsolete pre-v2 engines and `rtl/fpu/v2/`, preserved `tools/fpu_opfile_base.hex`, updated `CoreTCL/scripts/add_ao486_sources.tcl` + `CoreTCL/Makefile`, rewrote `FPU_notes.md` sections 1–7 for v2 (pre-v2 copy archived at `/work/fpuwork/FPU_notes_pre_v2_history.md`), and upgraded `.opencode/skills/80487-fpu-skill/` (`fpu_test.py`, `tb/Makefile`, `SKILL.md`) + `tools/run_all_tests.sh`.
  * **Full AO486DX core Vivado build (`CoreTCL`, `make JOBS=8 all`, `xczu3eg-sfvc784-1-e`)**:
    * **Synthesis**: **54,217 CLB LUTs (76.84% of 70,560; down from 80,977 / 114.8% pre-v2!)**, 46,476 FFs, 1,809 CARRY8, 138 BRAM tiles (63.89%), 48 DSPs (13.33%).
    * **Placed/routed**: **52,494 CLB LUTs (74.40%)**, 42,016 FFs (29.77%), 1,805 CARRY8 (20.46%), 138 BRAM tiles (63.89%), 48 DSPs (13.33%).
    * **Timing (133.3 MHz `clk_sys`)**: **WNS = +0.040 ns, TNS = 0.000 ns (0 / 99,421 failing endpoints); WHS = +0.005 ns, THS = 0.000 ns (0 / 99,421); WPWS = +1.750 ns (0 / 44,732)** via `Performance_ExplorePostRoutePhysOpt` (`ExtraTimingOpt` place + `AggressiveExplore` pre/post-route `phys_opt_design` and route) in `CoreTCL/scripts/create_project.tcl`.
    * **Clean logs & bitstream**: **0 Errors, 0 Critical Warnings** across every stage (`create_project`, `synth`, `cdc`, `impl`, `write_bitstream`, `timing`), including elimination of pre-existing `Project 1-532 (DSAVendor)` critical warning; bitstream generated at `CoreTCL/BootCore_HDMI_LCD/BootCore_HDMI_LCD.runs/impl_1/design_1_wrapper.bit` (5.4 MB).
  * **CPU+FPU Robot Framework integration suite (`sim/iverilog/ao486/`, `make robot_fpu`)**: **13 / 13 PASS** (real mode + protected mode, L1 cache disabled and re-verified with L1 cache enabled); fixed 3 real integration bugs found during verification:
    1. `rtl/ao486/autogen/read_commands.v`: added `write_virtual_check` + `rd_waiting` on `~write_virtual_check_ready` for `rd_fpu_store_mem` (prevented stale `rd_linear` latching when `execute` was idle, and enabled PM segment write/limit checks).
    2. `rtl/cache/l1_icache.v` & `rtl/cache/l2_cache.v`: fixed BRAM-port LRU write clobber (`READONE` overwriting `LRU_addr` before `LRU_we` finished) and mid-fill `cache_mux` switching in `FILLCACHE` (separate read/write LRU addressing with write-forwarding bypass + latching victim `cache_mux` once in `LOOKUP`).
    3. `rtl/ao486/ao486.v` & `rtl/ao486/pipeline/pipeline.v`: removed duplicate `dbg_cs` declaration and moved `assign dbg_cs = cs` after `cs` declaration (fixed use-before-declaration).
    4. `sim/iverilog/ao486/`: fixed `build_fpu_tests.py` `-DAO486_FPU`, corrected `fpu_trans2` `FSINCOS` stack order to Intel 80387/Bochs (`ST(0)=cos, ST(1)=sin`), and installed an INT 7 (`#NM`) handler in `fpu_off.asm` (`M1004=7`).
  * **OSD 80487 FPU enable/disable (`ao486.sv`)**: verified `"P2oT,80487 FPU,On,Off;"` (`status[61]`, `fpu_enable = ~status[61]`) against exact `Main_Senhor_Maestro_20261107/user_io.cpp` & `menu.cpp` logic (old `ao486_MiSTer_FPU` `"P2O61"` failed `user_io_status_bits` with `end <= start` → `mask = 0`), and placed the entry in `Hardware` directly below `L1 Cache` and `L2 Cache` (without `H5D2` so it stays always accessible).
  * **Standalone FPU numbers (`xczu3eg-sfvc784-1-e`, identical pre/post-promotion, 0 warnings/CW/errors)**: **6,081 LUTs** Default/none (**18.8%** of pre-v2's 32,368), **5,756** Default/full, **5,117** AreaOptimized_high/full, **5,804** routed LUTs, **WNS +0.165 ns / WHS +0.047 ns** at 133.3 MHz, 1,505 synth FFs, 45 CARRY8, 19 DSP48E2, 18.5 BRAM tiles (3,119 / 4,096 control-store words, 16×68 WRF).
  * **Backups**: `/work/fpuwork/backup_v2_integration` (49.18 final integrated tree); `/work/fpuwork/backup_v2_step12` (49.17); `/work/fpuwork/backup_v2_step11` (49.16); `/work/fpuwork/backup_v2_step10` (49.15); `/work/fpuwork/backup_v2_step9` (49.14).

### 52.2 Where things are (changes and additions to 50.1 / 51.8)

| what | where |
|---|---|
| differential reference | oracle v3 = `/work/fpuwork/baseline_fixed_v3` (rules A-I, `tools/make_oracle_v3.py`; `ORACLE_H=0` builds the old operand rounding back in), traces `/work/fpuwork/tr_base_v3` (92 files). `tr_base_v3_stale1644`, `_preH`, `_preI` are older states - delete them |
| all-opcodes gate | `tools/allgate.py` on `/work/fpuwork/tr_clear_base` vs `tr_clear_v2` (`stim_clear/stim_allopcodes.hex`, `+CLEAR=1`); the opcode table of the manual: `tools/i387_table.py` (JSON copy `/work/fpuwork/v2/step6/rebase/i387_table.json`) |
| stimulus | `/work/fpuwork/stim` (92 files): `stim_FCOMPP` = `6D9`, `stim_FUCOMPP` = `2E9`, `spec_FCOM` 1,432, **`spec_MEMDEN` 1,680** (denormal / normal m32 / m64 operand with an independent normal ST(0)). `/work/fpuwork/stim_new` is a scratch full regeneration (its mem / allopcodes / trans files differ from the installed ones only by the random sequence) - deletable |
| golden-model probes | `/work/fpuwork/v2/step6/gold/`: `de_probe.cc`, `probe2.cc`, `probe3.cc` (PC = 24), **`probe4.cc` + `mk_pcq2.py`** (the double-rounding case of 51.5; the generator derives every constant) |
| PC = 24 vectors | `/work/fpuwork/v2/step6/rebase/pcq2.hex`, single vectors `dbg42c/one42c.hex` (FSUBR m64 DE), `dbg430/one430.hex` |
| LUT / timing runs | **current tree: `/work/fpuwork/synth/v2_s12_{default,default_full,areaopt,timing}`**; Step 11: `v2_s11_*`; Step 10: `v2_s10_*`; Step 9: `v2_s9_*`; Step 8: `v2_s8f_*` |
| the LUT map | `tools/synth/sigattrib.tcl` on a flattened checkpoint: `/work/fpuwork/v2/exp/cone/` (`base.dcp` = 49.8 unflattened, `trimb_flat.dcp` = current tree flattened, the synthesis scripts `synth_base.tcl` / `synth_flat.tcl`, `cone.tcl` / `probe2.tcl` / `cones.tcl` = single-register probes); reachability is the only attribution that counts (D29) |
| ablation trees | `/work/fpuwork/v2/exp/abl/<name>/rtl/fpu/{v2,tools}`: copies of the tree with one feature removed or reshaped, synthesised untimed with `FPU_ROOT=<tree>` (`a4`, `a6`, `a6fb`: the A-side data-in multiplexer; `norm`: the converter normalisers).  Measure a trim here before it touches the repository |
| skill | database `x87_opcodes.py` (FCOMPP `6D9`, FUCOMPP `2E9`), `fpu_test.py` (DE_OPS, FXAM_CLASSES, mod = 00 / 01 / 10, FLDM32 / 64 at PC 24 / 53, denormals in the pool), `references/REFERENCES.md` (the correction log was itself wrong), `references/fpu_validation.md` section 5 |

### 52.3 Procedure additions (to 50.2)

* **The all-opcodes gate is a gate of every step** (it found four defect
  classes in one run): after the differential,
  `rm -rf /work/fpuwork/tr_clear_v2 && TBPLUS="+CLEAR=1" tools/run_trace.sh
  /work/AO486_Senhor/rtl/fpu/v2 /work/fpuwork/tr_clear_v2
  /work/fpuwork/stim_clear 4` then `tools/allgate.py
  /work/fpuwork/tr_clear_base/stim_allopcodes.trace
  /work/fpuwork/tr_clear_v2/stim_allopcodes.trace
  /work/fpuwork/stim_clear/stim_allopcodes.hex -v` - "IMPLEMENTED" and
  "MIS-DECODED" must be 0; the unimplemented count drops with every step.
* **After any change of the entry table**: `python3 tools/i387_table.py --v2
  ../v2/fpu_entry.v` (0 mis-decodes).  **After any change of the skill
  database**: `python3 tools/i387_table.py --skill-db`.
* **A single-register opcode needs an indexed slot table**
  (`slots(label, [...])` + `entry(fop, label, indexed=True)`); a plain
  `entry()` covers all eight rm values.
* **New memory-form operand classes** go into `gen_spec.py` in the
  `spec_MEMDEN` form when ST(0) must differ from the operand class: the bench
  writes the raw operand into ST(0) too.
* The skill's exact model is code too: `X87.cls` (the tag of a value) and
  the FXAM table were both wrong where the operand pool had no representative
  - after adding an operand class, run the opcodes whose vectors check it.
* **A conditional call returns to the next word**: an entry word that
  converts / tests and calls a routine `if <cond>` needs no `goto` word
  when it stands directly in front of the routine it falls into (the m32
  compare entries, 49.10).  After any microcode change run
  `tools/cycmem.py <traces before> <traces after>` - the budget check alone
  does not see one cycle more on every operand of one form.
* An ablation is read only after its tree was shown to differ from its
  origin (`diff`) and to elaborate (`iverilog`): twice a scratch synthesis
  ran on the unmodified tree, once with new inputs unconnected - three
  wrong numbers from one careless anchor (49.10).
* `run_trace.sh` takes an **absolute** DUT path (it `cd`s into it);
  `run_regr.sh <list> <out_dir> <dut_dir> <jobs>`; the skill's `fpu_test.py`
  resolves `` `include `` from the current directory - run it from the DUT
  directory.  Every gate tool prints how much it classified: a gate that
  classified nothing passes vacuously (`allgate.py` did, once).
* The oracle is regenerated from its generator (`make_oracle_v3.py`), never
  edited; a rule is a `rep()` with an exact-text anchor, and the script
  writes nothing if one anchor fails - check which edits landed.

### 52.4 Defects of the pre-v2 FPU (the one the core build uses today)

Found by the tools of this work; v2 has none of them.  Relevant for task 12
(the switch of the core build to v2) and for anyone using the pre-v2 FPU
meanwhile.  1-4: 46.4; 5-8: 51.4.

| # | defect | source |
|---|---|---|
| 9 | FCOMPP / FUCOMPP encodings: `DE D1` (reserved) runs FCOMPP, `DE D9` (FCOMPP) runs FUCOMPP, the real FUCOMPP `DA E9` is answered "reserved" (IE + QNaN indefinite) | manual Appendix A, SDM, NASM |
| 10 | `DC D0+i` / `DC D8+i` (reserved) run FCOM / FCOMP | manual Appendix A |
| 11 | `D9 D1` (reserved) runs FCOMP ST(1) (an undocumented 8087/80287 alias) | manual Appendix A |
| 12 | `D9 EF` (reserved) runs FLDZ | manual Appendix A |
| 13 | FXAM reports infinity as NaN (C3 C2 C0 = 001, the manual: 011) | manual Table 4-8 |
| 14 | `FSQRT` special branches (`NaN`, `-inf`, `+inf`, negative) forgot `d_wsel = 3'd1`, leaving `ST(0)` untouched (hidden from `fpu_test.py` because NaN `ST(0)` is unchecked) | manual, `ref_sqrt` (49.11) |
| 15 | `FSQRT(QNaN)` used binary `sp_nan_res`, leaking `ST(1)`'s SNaN payload into a unary operation | manual, `ref_sqrt` (49.11) |
| 16 | `FPREM` / `FPREM1` never wired `alu_pcc`/`alu_pc2` into SW (`C0..C3` always 0), reduced by 64 instead of `(d&31)\|32`, rounded to `CW.PC` (spurious PE), and mangled pseudo-denormals (20,970/54,000 Bochs failures) | manual Table 4-4, Bochs `fprem.cc` (49.12) |
| 17 | `FRNDINT` rounds the result to CW.PC and raises PE (a 64-bit integer comes back rounded to 24 / 53 bits at PC = 24 / 53); no DE for a denormal / pseudo-denormal operand | 80387 PRM 2.1.3, Bochs `extF80_roundToInt.cc` (49.13) |
| 18 | `FSCALE` rounds to CW.PC, saturates the scale at `+-32768` for `exp(ST(1)) > 0x403E` (Bochs: the true scale up to 65535, then exponent `0x7FFF` / `-0x3FFF`), computes garbage for an infinity or zero operand (no specials), never raises DE | Bochs `extF80_scale.cc` (49.13) |
| 19 | `FXTRACT` reports `-16382` as the exponent of every true denormal (must be `1 - lzc - 16383`), raises no ZE for `+-0`, and leaves `16384.0` / `{sign, 3FFF, 8000..}` for an infinity and `16384.0` / `{sign, 3FFF, NaN payload}` for a NaN instead of `+inf` / `+-inf` and the NaN in both registers; no DE, no IE for an sNaN | Bochs `extF80_extract.cc`, PRM 4.4.12 (49.13) |
| 20 | `FST(P) m32/m64` mis-rounds under directed rounding (`RD`/`RU`), reports `OE\|PE` / `UE\|PE` and pops on unmasked overflow / underflow (Bochs `ferr.cc` `is_store = 1`: `OE` / `UE` only, no `PE`, no pop) | Bochs `s_roundPackToF32/F64.cc`, `ferr.cc`, PRM 3.2.5 (49.14) |
| 21 | `FISTP16` (`DF /3`) emits `0x8000_0000_0000_0000` instead of `0x8000` for an unsupported operand; `DE /2 /3` (`FICOM`/`FICOMP m16`) miss `DE` on a denormal `ST(0)` | Bochs `fpu_load_store.cc`, `fpu_compare.cc` (49.14) |
| 22 | Unmasked `IE` / `ZE` / `DE` still overwrote destination registers, popped/pushed the stack, and failed to suppress later `OE`/`UE`/`PE`; `FLD m32/m64` missed `DE` on denormal source operands | 80387 PRM 3.2.2-3.2.6, Bochs `ferr.cc` (49.14) |
| 23 | Unmasked underflow exponent wrap added `+0x6001` instead of `+0x6000` (off by +1 in exponent), missed `UE` on exact unmasked tiny results, and mis-rounded `PC = 24/53` masked-tiny results | 80387 PRM 3.2.5, Bochs `s_roundPackToExtF80.cc` (49.14) |
| 24 | `FBSTP` never raised `PE` on inexact fractional rounding (`2.09 -> 2`, `-4.31 -> -4`, etc. returned `SW.PE = 0`), and popped on unmasked `IE` | 80387 PRM Appendix A (`FBSTP`: `IS, IA, P`), Bochs `fpu_load_store.cc` (49.15) |
| 25 | `FBSTP` returned `0xFFFF_0000_0000_0000_0000` instead of the packed BCD indefinite `0xFFFF_C000_0000_0000_0000` on out-of-range / invalid operands | IA-32 SDM, Bochs `fpu_load_store.cc:578` (49.15) |
| 26 | `FSINCOS` wrote results in reverse stack order (`ST(0) = sin`, `ST(1) = cos` instead of `ST(0) = cos`, `ST(1) = sin`), and `FPTAN` pushed `+1.0` instead of `NaN` on NaN operands | Intel 80387 PRM 4.6.3, Bochs `fpu_trans.cc:126,367` (49.17) |
| A-D | unsupported encodings normalised / treated as infinity or plain numbers; m32 / m64 NaN / infinity memory operands converted to "1.f x 2^emax"; no DE in the compares; FXAM clears C1 | 51.1 |

### 52.5 Status at completion

* **All tasks (Steps 1–12 and Task #12 Cleanup & AO486 Core Integration) are complete.**
* **Resolved**: v2 promoted to `rtl/fpu/`; obsolete pre-v2 engines deleted; `SW.C1` round-up bit left unmanaged as approved; full AO486DX core synthesized, placed, routed, timing-closed (**WNS +0.040 ns, WHS +0.005 ns, 0 errors, 0 critical warnings**), and bitstream generated; 13/13 Robot Framework CPU+FPU integration tests (real + protected mode, cached and uncached) PASS; OSD `"P2oT,80487 FPU,On,Off;"` verified against `Main_Senhor_Maestro_20261107` and placed next to L1/L2 Cache; docs and skill updated.
* **Optional follow-on work (requires owner direction)**: hardware board verification on Senhor Maestro (including `.core` packaging in `CoreTCL/Generated_LM/`), and CPU-glue state-image orchestration for `FLDENV`/`FSTENV`/`FRSTOR`/`FSAVE` if needed by target DOS/Windows software.

### 52.6 Mistakes of this session (so they are not repeated)

* Constants by hand: a double typed one hex digit off (4 + 2^-26 instead of
  4 + 2^-22) made the golden model "disagree" with a prediction that was
  wrong; an 80-bit field composed as sign nibble + exponent (`1 3FCD ...`)
  instead of `{sign, exp[14:0]}` (`BFCD ...`) made a stack operand an
  unnormal.  Generators derive constants and decode them back
  (`mk_pcq2.py`).
* `0x430` is `DC /6` (FDIV), not `DC /3`: the modrm byte is `00 rrr 000`;
  decode with a table, not by eye.
* The bench numbers vectors by **file line**; my one-off scripts assumed
  sequential numbers twice.
* `run_regr.sh` with a doubled job count ran nothing and reported "0 of 0";
  a log line "PASS files: 0 of 0" is a failed invocation, not a pass.
* The skill tool compiled from the wrong directory ("Preprocessor failed"):
  `` `include `` resolves from the current directory.
* A gate tool with an unreadable input passed vacuously (entry table not
  found -> "v2 implements 0 of 2048" -> exit 0): the tool now stops when it
  understood nothing, and prints what it classified.
* `trdiff.py` called unnormals "norm" (`v >> 63` instead of bit 63), which
  hid for a moment that the oracle was right and v2 wrong on a FUCOMPP
  vector; a classifier is code too - test it on a known value.
* Agreement between v2, the oracle and the skill model is not evidence
  when all three come from one source (FXAM infinity, FCOMPP / FUCOMPP,
  the operand rounding): the arbiter is the manual / the compiled golden
  model.
* Oracle generator: a chain of `rep()`s aborts at the first bad anchor and
  writes nothing - look at which edits landed before rebuilding.
* The trim phase (49.9): an attribution copied from the handoff was
  implemented before it was verified (three synthesis flows and a regression
  for +33 LUTs), and a Tcl probe printed its table before a `puts` with
  several arguments stopped the script - look at the end of every log, not
  at the first line that matches.  Tcl in Vivado 2020.1 is 8.5 (no `lmap`),
  a newline before `elseif` ends the command, `"$b(...)"` is an array
  reference, and `puts` takes one string (`format`).

### 49.9 2026-12-08 ... 12 - LUT trims: one kept, one reverted, the LUT map corrected

* **Owner's decision** (52.5): the LUT trims of 50.6 first - (a) the
  operand-file write path, then (b) the write-data path, each its own gated
  change - then step 6; the owner is asked when the trims are finished, before
  any other activity.
* **(a) "I/O registers take the ALU result only" - implemented, gated,
  REVERTED.**  The data-in pass was taken out of every I/O register except the
  shift-amount register (the dispatch words of the add and the multiply copy
  the registered leading-zero count into `SHREG` while they switch the LZC
  input to the other operand - no ALU word can do that, T2); the assembler
  rejects a pass into an I/O register (four forbidden forms rejected, four
  allowed ones assembled, on a scratch tree).  Gates: 302,014 TRACE and
  302,014 CYCLES lines identical to 49.8, differential 53 of 92, all-opcodes
  gate clean, skill regression 48 / 48 (843,936 vectors), timing WNS +0.101 /
  WHS +0.046 ns.  **LUTs: 6,914 / 7,167 / 5,922 against 6,881 / 6,988 /
  5,815 - +33 / +179 / +107.**  Reverted under 47.8 rule 7 (the tree is the
  49.8 state again).  The premise of the trim was wrong (below).
* **(b) "Stack-port write modes on one modified port bus" - kept (D28).**
  RTL only, no microword or encoding changes: `WD_STA` / `WD_STB` (with the
  write mode `IMM[6:5]`), the quiet-NaN and the sign-inverting variants of
  both ports were six 80-bit entries of the 21-way write-data multiplexer with
  the mode logic built on both ports; they are one bus now (port select, mode,
  quiet bit, sign flip) and one multiplexer entry, with one tag formed on the
  port fields and the mode bits (`tag_st`, T12 kept).  Gates on the final tree:
  302,014 TRACE and 302,014 CYCLES lines identical to 49.8 (no opcode changes
  by a cycle); differential 53 of 92 files identical (302,014 vectors, the 39
  others unimplemented opcodes); `regstat.py` 0 own mismatches for /0 ... /5;
  all-opcodes gate: 0 implemented-opcode differences, 0 mis-decodes, 0 oracle
  deviations; Verilator lint and iverilog clean, `fpu_msb` PASS; skill
  regression **48 / 48 PASS, 843,936 vectors**; synthesis
  (`/work/fpuwork/synth/v2_trim2_*`; the metric run 0 warnings, the flattened
  runs only `Netlist 29-101`):

  | run | LUTs | FFs | CARRY8 | DSP | BRAM | 49.8 | delta |
  |---|---:|---:|---:|---:|---:|---:|---:|
  | Default / none (metric) | **6,637** | 1,498 | 71 | 16 | 10 | 6,881 | **-244** |
  | Default / full | 6,774 | 1,498 | 71 | 16 | 10 | 6,988 | -214 |
  | AreaOptimized_high / full | 5,704 | 1,498 | 71 | 16 | 10 | 5,815 | -111 |

  Timing gate (`v2_trim2_timing`): **WNS +0.210 ns, WHS +0.051 ns, 0 critical
  warnings**, 6,894 routed LUTs; limiting classes as before (ALU -> flags ->
  next address +0.210 ns, 716 endpoints; shifter -> working registers +0.365
  ns; stack write from the stack ports +0.457 ns).  Net against pre-v2 step 4:
  6,637 LUTs.
* **The LUT map was wrong, and so were two of the three trims of 50.6.**  The
  net-root census (`census.py -r`) names a LUT after the net it drives, and
  the synthesiser names the pieces of a *shared* cone after whichever
  register they reach.  "Operand-file write path 738" (`ofd_hi` / `ofd_es` /
  `ofw`) and "A-side data-in multiplexer + CA 724" were not private
  multiplexers in front of those registers: in the netlist the D-input cones
  of `ofd_hi`, `ofd_lo` and `iu_d` share 1,224 of 1,227 cells - the ALU with
  its operand multiplexers, reached by every consumer.  Measured on scratch
  trees (untimed Default / none, on top of (b) = 6,637; `FPU_ROOT=<tree>
  tools/synth/run.sh`):

  | experiment | LUTs | delta |
  |---|---:|---:|
  | A-side data-in multiplexer 32 -> 4 sources (the four stack sources used) | 6,617 | **-20** |
  | ... -> 6 sources (with the two denormal-scale exponents) | 6,730 | +93 |
  | ... 6 stack sources + the register-backed multiplexer as a shared input | 7,039 | +402 |
  | the two converter normalisers (f32 / f64 denormal fast path) removed | 6,339 | **-298** |
  | trim (a) | 6,914 | +33 |

  Unused inputs of a wide multiplexer whose data are register wires or
  constants cost almost nothing; what costs is *logic* (normalisers, barrel
  stages, per-mode compares).
* **The exact map** (`tools/synth/sigattrib.tcl` on the flattened netlist of
  the final tree, Default / full: 7,010 logic LUTs; a cell belongs to every
  sink group it can reach):

  | cells that feed (exact sink set) | LUTs |
  |---|---:|
  | the stack write data: the three stack banks, the result register, memc | 811 |
  | the shifter's last stages + the sticky bit + the working-file write data (`Y_r`, JAM, STK, WRF) | 550 |
  | the shifter's middle stages (`Y_r`, WRF) | 458 |
  | the iterative unit (step logic, quotient, remainder flags) | 533 |
  | the tag word and its output | 292 |
  | the branch loop: flags -> conditions -> sequencer, exception flags, SW | 225 |
  | the control-store field decode (reaches the write path, tags, flags, sequencer) | 200 |
  | the stack write enable / address logic | 164 |
  | output-only logic (the aux read multiplexer, the status outputs) | 120 |
  | the shifter's first stage, shared with the LZC input | 108 |
  | the LZC encoder | 85 |
  | the ALU result / operand cones (a long tail of classes shared by the I/O registers, the flags and - through the multiplier - the capture registers) | ~1,500 |

  The capture register's exclusive logic is 69 LUTs (one per bit); the shifter
  is about 1,100 LUTs in total and is the timing closure itself (50.6).
* **What the remaining opcodes need** (owner's caution of 2026-12-12: "be
  careful about remaining opcode usage").  `tools/ucensus.py` lists, per
  datapath feature, what the 521 live microwords use and what they do not;
  the second half of a trim decision is the plan (47.4, 47.5, 47.6, 50.5):

  | step | opcodes | datapath features no microword uses today, needed later |
  |---|---|---|
  | 6 | FDIV / FDIVR, FSQRT | the iterative unit and its `IO_IUR_*` / `IO_IUD_*` loads, `FX_IUGO_*`, `WAIT_IU`, `DIN_IUQ_LO/HI` (quotient -> frame) |
  | 7 | FPREM / FPREM1 | the IU remainder mode, `WD_IUCC`, `FX_C2`, `DIN_IUR_LO/HI` |
  | 8 | FRNDINT, FSCALE, FXTRACT | SHREG from exponents through CA / CB, a second push |
  | 9 | FLD / FST real and integer | `WD_F32`, `WD_F64`, `DIN_MEM_SX16/32/64` (B side -> WRF) |
  | 10 | FBLD / FBSTP | `ALU_BCDADJ`, `ALU_DBLBCD`, `DIN_MEM_LO/HI`, `IO_LOOP` / `DIN_LOOP`, SH_IMM at -1 / +67 |
  | 11 | f128 primitives | `IO_OFA` / `IO_OFW` / `IO_OFD_*`, `FX_OFW`, `DIN_OF_LO/HI/ES/EXP`, `BSEL_PLO/PHI`, the LZC on WRF limbs |
  | 12 | transcendentals | the same and the operand file at 96..127 |

  All of these stay.  What no microword uses and no planned opcode needs -
  ALU AND / XOR / NOT / SE / ZERO, `BSEL_CA`, `WD_STB_NEG`, `DIN_MEM_E32/E64`,
  `DIN_MEM_F32F/F64F`, `DIN_FOP`, `DIN_ONES64`, the A-side sources beyond the
  four stack ports - is worth at most a few tens of LUTs (measured: 20 for
  the largest of them) and is left alone.
* **Scratchpad for the remaining opcodes** (owner: "if the remaining opcodes
  need extra scratchpad").  The working register file has 15 writable
  entries; the microcode of steps 1-5 writes 7 of them (`F0`, `A0`, `A1`,
  `B0`, `B1`, `T0`, `T4`); the plan (47.4.8) allocates all 15 for the f128
  work (four frame / product limbs, three two-limb operands, four
  temporaries, one scratch) - nothing to spare for a second f128 value that
  the Bochs algorithms keep alive (the pre-v2 engine had 23 named f128
  intermediates; in v2 they go to the operand file at a 2-cycle read
  latency).  Measured fact: the file is built from 32-deep LUTRAM primitives
  (136 x RAM32X1D = 272 LUTRAM LUTs) of which only 16 rows are used - **32
  entries cost the same 272 LUTs**.  The price is three microword bits
  (`AADR`, `BADR`, `DADR` 4 / 4 / 5 bits -> 5 / 5 / 6); the control store is
  144 bits wide = 8 x 18, i.e. it has no spare width, so the bits cost one
  more RAMB36 (10 -> 11 of 216 tiles) unless three bits are taken from
  fields with unused codes (`DINA` 32 -> 16, `DINSEL` 32 -> 16, `SHAMT` 4 ->
  2).  Not done - a decision for the owner before step 11 (52.5).
* **Trim candidates with measured blocks** (decisions, 52.5):
  1. *Converter normalisers -> microcode* (denormal m32 / m64 operands): the
     two `fpu_norm` instances, their exponent adders and multiplexer arms
     measure **-298 LUTs**; a denormal memory operand would take a microcode
     path of about 8 words (raw fraction -> WRF, LZC, shift, exponent), i.e.
     FLD m32 / m64 3 -> ~10 cycles for denormal operands only (normal and
     special operands keep the 2-3 cycle converter path).  Exceeds the 4-cycle
     budget on that path, inside the 35 the owner accepts.
  2. *Stack writes through the result register, tag from the register*: the
     per-mode tag logic (292 LUTs) became necessary in T12 because the tag
     must not sit behind the 80-bit write-data multiplexer; if every stack
     write took the registered `RES` in the cycle after the end word, the tag
     would be one 80-bit classifier on register outputs (~30 LUTs) and the
     stack banks' data inputs would be wires.  Upper bound of the saving
     292 + part of 164 LUTs; the cost is **+1 cycle on every command that
     writes the stack** (FLD 1 -> 2, FST(P) / FXCH 3 -> 4 = exactly their 1.5x
     budgets, FADD 28 -> 29 of 30, FMUL 22 -> 23 of 24; compares do not write
     the stack).  Not built.
  3. *Iterative unit* (step 6a): 533 LUTs as built; restructured step or a
     DSP cascade, -60 ... -130 estimated, to be measured on the cut-out.
  4. Everything else in the old list is void or worth less than 50 LUTs.
* **Mistakes**: two attributions of the handover were implemented / estimated
  before being verified - (a) cost three synthesis flows and a regression;
  the net-root census is a naming report, not a map.  From here: attribute by
  reachability, and measure every trim on a scratch tree
  (`/work/fpuwork/v2/exp/abl/<name>`, `FPU_ROOT`) before it touches the
  repository.  Synthesis results move by +-100 LUTs from structure and
  packing alone (the six-source A-side variant costs 113 more than the
  four-source one; (a) costs 33): a trim is real when it saves several
  hundred LUTs, not when a single run shows -20.

### 49.10 2026-12-12 - second LUT trim: denormal m32 / m64 operands in microcode (-407 LUTs); the "stack writes through RES" trim dropped

* **Owner's decisions** (52.5, 2026-12-12): both remaining trims, then step
  6; stop and ask before FDIV; scratchpad widening with step 11; "revert a
  trim that does not visibly save LUTs and that no following trim
  leverages".
* **Kept: the converter loses its normaliser (D30).**  The two `fpu_norm`
  instances (52 / 23 bits), their exponent adders and the denormal arms of
  `c32` / `c64` are gone from `fpu_core.v` (`fpu_norm` stays as the
  unit-tested helper).  A denormal memory operand is converted by the
  microcode routine `cvtden32` / `cvtden64` (5 words):
  `T0 <- fraction` (`DIN_MEM_F32F` / `DIN_MEM_F64F`, a WRF load),
  `T4 <- 16301 / 15376` with `SF0 <- mem sign` (`SFOP_MEMS`) and the LZC of
  `T0` taken in the same word, `F0 <- T0 << LZC` (`SH_NEG_LZC`),
  `T4 <- T4 - LZC`, `memc <- {SF0, T4, F0}` (`FX_MEMC`, `WD_ASSEMBLED`) and
  return.  The constants are the reference converter's: a denormal float
  with the leading 1 of its fraction at bit m is `16234 + m` (f32) /
  `15309 + m` (f64) in the ext80 exponent field, and the fraction
  right-justified in a WRF word has the leading-zero count `67 - m`.
  * *The entry word of every memory form converts AND calls the routine
    when the RAW operand is a denormal* (`call=`, `cond=BC_M32DEN /
    BC_M64DEN`): a conditional call returns to the next word, so a normal
    operand spends no word on the test - and the m64 forms, which had an
    unconditional call / return pair in front of the converter word, are
    one word faster.  The m32 compare entries (D8 /2 /3) are the word
    directly in front of their compare routines (the fall-through of
    "convert, call if denormal" is the routine itself; a first cut left a
    `goto` word there and cost every m32 compare one cycle - caught by the
    per-class cycle table, not by the budget check).
  * FLD m32 takes the m64 form (2 words for every class but denormal; it
    was 3 for infinity / NaN).
  * Validated in two steps: first the microcode with the normaliser still
    in the RTL (the routine must reproduce the converter's result: 302,014
    TRACE lines identical), then without it (302,014 identical again).
* **Gates on the final tree** (`rtl/fpu/v2`, `rtl/fpu/tools`):
  * Differential vs oracle v3 (92 files, 302,014 vectors): **53 files
    identical - every implemented opcode**; `regstat.py`: 0 own mismatches
    for /0 ... /5 of `stim_mem_d8` / `_dc`.  Against the 49.8 traces:
    302,014 TRACE lines identical.
  * All-opcodes gate: 0 implemented-opcode differences, 0 mis-decodes, 0
    oracle deviations (877 differing vectors = unimplemented instructions).
  * Cycles: every register-form opcode unchanged (FADD family max 28 of 30,
    FMUL 22 of 24, FCOM 5 / FCOMP 6 / FCOMPP 6 of 8, FXCH 3 of 4, FTST 4,
    FXAM 3).  Memory forms, by raw operand class (`stim_mem_d8`: 16 of
    6,000 vectors slower - all with a denormal operand; `stim_mem_dc`: 2
    slower, **4,504 faster** by one word):

    | opcode (memory form) | operand | 49.8 max | now | 1.5x target |
    |---|---|---:|---:|---:|
    | FADD / FSUB / FSUBR m32, FMUL m32 | not denormal | 19-22 | 19-22 | 30 / 24 |
    | FADD / FSUB / FSUBR m32, FMUL m32 | denormal | 19-21 | 24-26 | 30 / 24 |
    | FADD / FSUB / FSUBR / FMUL m64 | not denormal | 19-23 | 18-22 | 30 / 24 |
    | FCOM / FCOMP m32, m64 | not denormal | 5-6 | 5-6 | 8 |
    | FCOM / FCOMP m32, m64 | denormal | 5-6 | 10-12 | 8 |
    | FLD m32 | not denormal | 3 | 2 | 4 |
    | FLD m32 / m64 | denormal | 3 / 2 | 7 | 4 |
    | FADD family, longest path (`spec_FADD`) | denormal + overflow + normalisation | 28 | 32 | 30 |

    So the cost of the trim is exactly **+5 words on denormal memory
    operands**, which puts those paths over their 1.5x targets (FLD 7 of 4,
    FCOM 12 of 8, FMUL 26 of 24, FADD 32 of 30) and inside the 35 the owner
    accepts; normal and special operands are unchanged or faster.  The
    routine cannot be shorter than 5 words in this datapath (the exponent
    needs two ALU words after the LZC is registered, the write needs the
    final register values).
  * Verilator lint and iverilog elaboration clean; `fpu_msb` unit test PASS
    (incl. `fpu_norm`).
  * Synthesis, standalone `fpu80487` (`/work/fpuwork/synth/v2_s2f_*`); the
    metric run 0 warnings, the flattened runs only `Netlist 29-101`:

    | run | LUTs | FFs | CARRY8 | DSP | BRAM | 49.9 | 49.8 | pre-v2 |
    |---|---:|---:|---:|---:|---:|---:|---:|---:|
    | Default / none (metric) | **6,230** | 1,498 | 71 | 16 | 10 | 6,637 | 6,881 | 32,368 |
    | Default / full | 6,364 | 1,498 | 71 | 16 | 10 | 6,774 | 6,988 | 29,819 |
    | AreaOptimized_high / full | 5,446 | 1,498 | 71 | 16 | 10 | 5,704 | 5,815 | 28,185 |

    **-407 LUTs against 49.9, -651 against the re-baselining, 19 % of the
    pre-v2 FPU.**  The saving is larger than the 298 of the ablation because
    the loads push the registered operand now: the stack write-data class
    of the exact map fell from 811 to 384 LUTs (the converter output no
    longer enters the 21-way write-data multiplexer as a stack source).
  * Timing gate (`v2_s2f_timing`): **WNS +0.110 ns, WHS +0.045 ns, 0
    critical warnings**, 6,464 routed LUTs.  The limiting class is the
    shifter -> working-file path (272 endpoints; +0.110 / +0.365 / +0.209 ns
    in the last three runs of equivalent logic - this class moves by 0.25 ns
    with placement), then the ALU -> flags -> next-address loop (+0.112).
    The timing synthesis log now carries the informational `Netlist 29-101`
    (a flattened cellview with many primitives) that the flattened metric
    runs always had.
  * Skill regression `tools/run_regr.sh tools/ops_v2.txt
    /work/fpuwork/reg_v2_s2f`): **48 / 48 PASS, 843,936 vectors** (the
    TestFloat suites of the skill cover the register forms; the memory forms
    are covered by the differential).
* **Dropped: "stack writes through the result register, tag from the
  register" (D31).**  Its cycle-free form was built on a scratch tree (the
  tag of a stack write taken from the tag word for stack-to-stack moves,
  from the converter class bits, or as a constant for the modes that never
  reach the stack - exchange writes never change a tag, the compare codes
  and the store / FPREM modes only go to the result register; one
  classifier kept for the m80 load register and one for the converted
  operand): **6,243 LUTs against 6,230 - +13.**  The per-mode classifiers
  were already reduced by the synthesiser; the 289 LUTs behind the tag word
  are its next-state and addressing logic.  Nothing of it was ever in the
  repository; the scratch tree is deleted.  (Two earlier runs of this
  ablation were void: an edit anchor did not match and the synthesis ran on
  the unmodified tree, then on a tree with unconnected new inputs - a
  synthesis result is only read after the tree has been shown to differ and
  to elaborate.)
* **The exact map of the final tree** (`sigattrib.tcl`, flattened, 6,648
  logic LUTs): shifter last stages + sticky + working-file write data 586,
  shifter middle stages 456, stack write data 384, ALU result cone 331,
  iterative unit 302, tag word 290, branch loop 233, control-store decode
  201, stack write enable / address 162.  Remaining ideas, each to be
  measured first: the tag word's next-state logic (290) and the stack write
  enable logic (162) decode the same write address separately; the
  iterative unit (step 6a).
* **Next**: step 6 (FDIV / FSQRT) - **the owner is asked before it starts.**

### 49.11 2026-12-12 - pre-FDIV stack/tag trim (D32, -215 LUTs) and Step 6 complete: 3x DSP48E2 IU (D33), FDIV / FDIVR (all forms) & FSQRT (5,935 LUTs)

* **Pre-FDIV hypothesis measurement & trim (D32).**  Probed `s2_flat.dcp` before touching RTL:
  * `st_wa` (`p_0_in__0[2:0]`) was already shared between `stk0/1/2` and `tw_n`;
  * of the 290 `out+tw` LUTs, 183 were `tagof()` classifiers (`aux_wdata` 46, `ofd` 26, `xtmp` 24, `mem_r` 12, `sta/stb` 48, `as_tag` 27) and 103 were `tw_n`'s 8-slot next-state logic;
  * of the 162 `stk0+stk1+stk2` LUTs, 160 were `st_wd`'s 80-bit 4:1 mux (`aux_wdata`, `stk0[top]`, `xtmp`, `wdata`), and `FX_XCH1`'s direct `stk0[top]` / `stk1[adr_tab[wr_idx]]` reads had forced Vivado to duplicate two extra 80-bit LUTRAM banks (`stk0_r2`, `stk1_r2`: 240 vs 144 LUTRAMs).
  * Scratch tree measurements (`Default / none`, vs 6,230 baseline):
    * `abl_tw_shdec` (shared `st_wa` decode + factored `tw_n` with rotated `top_oh` and `adr_tab[7]` only): **6,198 LUTs** (**-32 LUTs**).
    * `abl_tw_stk_clean` (`tw_shdec` + `FX_XCH1` via `stkb=7, wd=WD_STA`, `FX_XCH2` via `wdata`, `st_wd = aux_we_st ? aux_wdata : wdata`, `xtmp <= stb`): **6,015 LUTs** (**-215 LUTs**: -119 logic + -96 LUTRAMs).
  * Applied `tw_stk_clean` and fully gated (`v2_twstk_*`, backup `/work/fpuwork/backup_v2_twstk`): Default/none **6,015** (-215), Default/full **6,004** (-360), AreaOptimized_high **5,272** (-174), timing **WNS +0.186 ns / WHS +0.049 ns** (6,350 routed LUTs, 0 critical warnings); 53/92 differential identical, 0 allgate errors, 48/48 skill PASS (843,936 vectors), 0 cycle changes.

* **Step 6a - iterative unit cut-out measurements (`run_cut.sh` at 7.5 ns, `/work/fpuwork/v2/step6/iu/`):**

  | variant | description | synth LUTs | routed LUTs | FFs | CARRY8 | DSP48E2 | WNS (ns) | WHS (ns) |
  |---|---|---:|---:|---:|---:|---:|---:|---:|
  | `cut_iu_a` | as built (restoring + `iu_first` + `iu_tot`) | 556 | 551 | 429 | 24 | 0 | +2.151 | +0.046 |
  | `cut_iu_b` | restoring, no `iu_first`, 33-pair `rad2` | 475 | 471 | 426 | 24 | 0 | +1.890 | +0.050 |
  | `cut_iu_b2` | `b` + 72-bit SQRT optimization | 432 | 429 | 426 | 24 | 0 | +2.152 | +0.048 |
  | `cut_iu_c` | non-restoring carry-chain | 436 | 433 | 431 | 24 | 0 | +3.056 | +0.048 |
  | `cut_iu_dsp` | `(* use_dsp = "yes" *)` (no DSP inferred -> CARRY8) | 436 | 433 | 431 | 24 | 0 | +3.056 | +0.048 |
  | `cut_iu_c2` | `c` + 72-bit SQRT (split carry chains) | 647 | 580 | 435 | 42 | 0 | +2.687 | +0.046 |
  | **`cut_iu_dsp2`** | **3x explicit `DSP48E2` `PREG=0` cascade + `PATTERNDETECT` (non-restoring, 72-bit SQRT)** | **328** | **325** | **431** | **0** | **3** | **+2.373** | **+0.044** |

  `cut_iu_dsp2` won by **-228 LUTs** against as-built (and -104 against the best carry-chain variant) while meeting 7.5 ns by +2.373 ns. Integrated into `fpu_core.v` under `` `ifdef SYNTHESIS `` / `` `ifndef ALTERA_RESERVED_QUARTUS `` (all 50 ports explicitly connected -> 0 warnings) with bit-identical behavioral fallback for simulation and Altera/Quartus (verified 814/814 vectors against Xilinx `DSP48E2.v`).

* **Step 6b - oracle v3 & tools (`tools/make_oracle_v3.py`, `tools/refmul.py`, `tools/gen_spec.py`, `scripts/fpu_test.py`):**
  * Added `FDIV`, `FDIVS`, `FDIVP`, `FDIVR`, `FDIVRS`, `FDIVRP`, `FSQRT` to `DE_OPS` in `fpu_test.py`; suppressed DE when `ZE` is set (`den / 0` raises ZE only per `de_probe`); wired `de_flag` into `FSQRT` vectors.
  * Added `ref_div`, `ref_sqrt`, `cvt_mem_v3` to `tools/refmul.py` and `spec_FDIV` (1,634 vectors) / `spec_FSQRT` (376 vectors) to `tools/gen_spec.py`.
  * Independent `ref_div`/`ref_sqrt` caught **3 bugs in oracle v3 / pre-v2**: (1) `make_oracle_v3.py` `uns_op` forgot `d_ze = 1'b0` (`unsupported / 0` raised IE + ZE); (2) pre-v2 defect 14: `FSQRT` special arms (`NaN`, `+-inf`, negative) forgot `d_wsel = 3'd1`, leaving `ST(0)` untouched (hidden from `fpu_test.py` because NaN `ST(0)` is unchecked); (3) pre-v2 defect 15: `FSQRT(QNaN)` used binary `sp_nan_res`, leaking `ST(1)`'s SNaN payload into a unary op. Patched `make_oracle_v3.py`, regenerated affected oracle traces; `ref_div` / `ref_sqrt` matched oracle v3 with 0 mismatches on all 11 files.

* **Steps 6c & 6d - FDIV / FDIVR (all forms) and FSQRT microcode (`tools/fpu_ucode.py`):**
  * Control store 588 -> **704 words of 2048**, entry keys 49 -> **59** (FDIV/FDIVR register forms D8/DC/DE /6 /7, memory forms D8/DC /6 /7 m32/m64; FSQRT at `0x1FA` slot 2 of `e_d9ff`).
  * FDIV shares `mu_nana`, `mu_nanb`, `mu_inf`, `mu_infq`, `mu_zero`, `unsup`, and `rp`; 68-step IU quotient `Q[67:0]` is directly the 68-bit frame when `Q[67]==1` (`ea-eb+16383`) or `Q + Q` when `Q[67]==0` (`ea-eb+16382`).
  * FSQRT is strictly unary (never touches `ST(1)` or `didx`); shifts `T4 + 16383` right by 1 (`SH_IMM, imm=-67`) to compute both `(exp_an + 16383) >> 1` and its parity in `fjam` in one word; 68-step IU root `Q[67:0]` is directly the 68-bit frame (`Q[67]` always 1).

* **Gates at the end of Step 6** (`rtl/fpu/v2`, `rtl/fpu/tools`; backup `/work/fpuwork/backup_v2_step6`):
  * Verilator lint and iverilog elaboration clean; `fpu_msb` unit test `MSB_TEST_PASS`; `i387_table.py --v2` **0 mis-decodes**.
  * Differential vs oracle v3 (94 files, 304,024 vectors): **64 files identical** (every implemented opcode, all 6 `stim_FDIV*`, `stim_FSQRT`, `spec_FDIV`, `spec_FSQRT`, and **both `stim_mem_d8` & `stim_mem_dc` 100% clean across all 8 `/0../7` digits** with 0 own and 0 cascade mismatches).
  * Independent Python models `ref_div` / `ref_sqrt` vs v2 traces: **0 mismatches** across all 11 files.
  * All-opcodes gate (`tools/allgate.py`, `+CLEAR=1`, 2,048 FOPs): v2 decodes **791 / 2048** FOPs (+145); **0** implemented diffs, **0** mis-decodes, **0** oracle deviations on reserved encodings; unimplemented dropped 877 -> 733.
  * Cycles: FDIV/FDIVR register max **96** (budget 110, avg 62.1-63.4), memory max **97** (budget 110), FSQRT max **91** (budget 131, avg 42.2); 0 existing opcodes slowed (`cycmem.py`).
  * Skill regression (`run_regr.sh`, `ops_v2.txt` = 55 opcodes, `/work/fpuwork/reg_v2_step6`): **55 / 55 PASS, 0 FAIL, 1,123,632 vectors**.
  * Synthesis, standalone `fpu80487` on xczu3eg-sfvc784-1-e (`/work/fpuwork/synth/v2_step6_*`); 0 warnings on metric & timing synth, only `Netlist 29-101` on flattened runs, 0 critical warnings, 0 errors:

    | run | LUTs | FFs | CARRY8 | DSP | BRAM | 49.10 | `v2_twstk` | pre-v2 |
    |---|---:|---:|---:|---:|---:|---:|---:|---:|
    | Default / none (metric) | **5,935** | 1,499 | 47 | 19 | 10 | 6,230 | 6,015 | 32,368 |
    | Default / full | **5,908** | 1,499 | 47 | 19 | 10 | 6,364 | 6,004 | 29,819 |
    | AreaOptimized_high / full | **5,018** | 1,499 | 47 | 19 | 10 | 5,446 | 5,272 | 28,185 |

  * Timing gate (`v2_step6_timing`, 7.5 ns, Default / Default): **WNS +0.041 ns, WHS +0.046 ns, 0 critical warnings**, **5,963 routed LUTs** (-501 vs 49.10), 1,670 FFs. Limiting classes (`tgroups.py`): `uw -> uw` branch loop (+0.041 ns, 77 endpoints) and `uw -> u_core/I` shifter -> WRF (+0.042 ns, 260); the 3x `DSP48E2` IU cascade is > +0.6 ns slack and does not limit.
  * Exact reachability map (`sigattrib.tcl` on `s6_flat.dcp`): `out+tw` fell 290 -> **240 LUTs**, `stk0+stk1+stk2` fell 162 -> **83 LUTs** (plus -96 LUTRAMs: 240 -> 144), and the old IU classes `iu_q+iu_r+iu_rz_r` (302) and `iu_q+iu_rz_r` (90) collapsed into the 3x `DSP48E2` cascade.
* **Next**: Step 7 (**FPREM / FPREM1**) - **stop and ask the owner before starting** (plus open question in 52.5 on pseudo-denormal effective exponent = 1 per Intel 80387 PRM 3.1.7).

### 49.12 2026-12-12 - Step 7 complete: Bochs pseudo-denormals (`exp = 1`, D34), Bochs-exact FPREM / FPREM1 (D35), and T16 timing closure (5,840 Default/full, 6,006 Default/none, 5,846 routed)

* **Owner's decision** (52.5): proceed with Step 7 (`FPREM` / `FPREM1`) and align pseudo-denormals (`exp = 1`) like Bochs.
* **Bochs pseudo-denormal alignment (D34)**:
  * Switched all 16 `DIN_STA_ES`/`DIN_STB_ES` loads in `fpu_ucode.py` (FADD/FSUB, FMUL, FDIV, FSQRT) to `DIN_STA_ESD`/`DIN_STB_ESD`; added effective exponent `sta_ee`/`stb_ee`/`cmpb_ee` (bit 0 ORed with `exp==0 & int_bit`) to `fpu80487.v` (`c_gt`, `c_eqm`, `e_lt`); added oracle v3 rule J in `make_oracle_v3.py` (`fpu_cmp.v`, `fpu_alu.v`, `fpu_muldiv.v`, and `u_malu`'s `.md_expa`/`.md_expb` on `fpu80487.v`) and updated `refmul.py`.
  * *ROM constant-propagation lesson*: initially leaving `DIN_STA_ESD`/`DIN_STB_ESD` at codes `27`/`28` activated ROM bits `73:71` (`DINA[4:2]`, previously constant 0 across all words), waking all 32 arms of `din_a` (+332 LUTs in `u_core` + 1 RAMB18). Swapping `DIN_STA_ESD`/`DIN_STB_ESD` to codes `5'd1`/`5'd3` in `fpu_def.v` restored `DINA[4:2] == 0b0` and recovered the LUTs (-208 Default/full, -185 AreaOptimized).
* **FPREM (`D9 F8`) & FPREM1 (`D9 F5`) (D35)**:
  * Implemented literally from Bochs `fprem.cc` + `fpu_trans.cc` + `s_normRoundPackToExtF80.cc` + `s_roundPackToExtF80.cc` (`u.stkb_default = 1` so port b reads `ST(1)`, never `ST(fop[2:0])`). Control store 704 -> **832 of 2048 words**, 59 entry keys (activating the 8th planned RAMB36 for `FUE` bit 137 -> 11 BRAM tiles total).
  * RTL additions: dynamic IU step count from `IO_LOOP` when `FX_IUGO_*` has `IMM[7:0] == 0` (~8 LUTs in `fpu_core.v`), and Intel 80387 PRM Table 4-4 `CCSRC_IU` mapping `{Q1, 0, Q0, Q2}` with `IMM[0] = 1` selecting `iu_qcc + 1` (~3 LUTs in `fpu80487.v`).
  * Tool fixes: fixed `check_x87_vpi.cc` (`incomplete = (rc > 0)` instead of `rc`, which buggily demanded `C2 = 1` on `rc = -1` NaN/invalid) and rebuilt `check_x87.vpi`; fixed `fpu_test.py` (`FPREM` had `C0`/`C3` swapped and dropped exact-zero sign; `FPREM1` had `ea - eb > 64` instead of `>= 64`, lacked `DE_OPS`, and didn't check `C0/C3/C1` quotient bits); added `spec_FPREM` (1,778 vectors) to `gen_spec.py`.
* **T16 timing closure (`v2_step7f` -> `v2_step7t`)**:
  * First `v2_step7f` timing run missed 7.5 ns by `-0.022 ns` on the existing `uw -> wrf1 -> b_in -> ALU CARRY8 -> cond_late -> do_br -> uw` branch loop (6 LUT levels between `CARRY8` and `RAMB36E2.ADDR`).
  * Shannon-expanding `cond` and `do_br` on `(sn, cn)` with kept early cofactors (`br00..br11`) and `br_target` cut `CARRY8 -> RAMB36E2.ADDR` to 2 LUT levels (`do_br` LUT6 + `raddr` LUT5), and moving `BSEL_RB` (`rwb`) to the final 2:1 mux level of `b_in` shortened the front half: WNS **-0.022 -> +0.098 ns** AND LUTs dropped across the board (`6,182 -> 6,006` Default/none, `5,936 -> 5,840` Default/full, `6,125 -> 5,846` routed)!
* **Gates at the end of Step 7** (`rtl/fpu/v2`, `rtl/fpu/tools`; backup `/work/fpuwork/backup_v2_step7`):
  * Verilator lint and iverilog elaboration clean; `fpu_msb` unit test `MSB_TEST_PASS`; `i387_table.py --v2` **0 mis-decodes**.
  * **Bochs VPI golden gate (`tools/golden.sh`)**: `spec_FPREM` (1,778), `stim_FPREM` (3,000), `stim_FPREM1` (3,000) -> **7,778 / 7,778 PASS, 0 `GOLDFAIL`, 0 `HANG`** (pre-v2 had 20,970 failures).
  * Differential vs oracle v3 (95 files, 305,802 vectors, with rule J Bochs pden `exp=1`): **64 / 64** non-FPREM implemented files 100% bit-identical (`stim_mem_d8` & `stim_mem_dc` 0 own / 0 cascade mismatches across `/0../7`); `tr_s7f` vs `tr_s7t` **95 / 95 files identical** (305,802 vectors).
  * Independent Python models `ref_div` / `ref_sqrt` vs v2 traces: **0 mismatches** across all 11 files.
  * All-opcodes gate (`allgate.py`, `+CLEAR=1`): v2 decodes **793 / 2048** FOPs; **0** mis-decodes, **0** oracle deviations on reserved encodings; only `1F5` (`FPREM1`) and `1F8` (`FPREM`) differ from pre-v2 oracle (validated against Bochs VPI).
  * Cycles: `FPREM` max **92** vs 207 budget (avg 33.1), `FPREM1` max **93** vs 250 budget (avg 32.5); all prior opcodes unchanged.
  * Skill regression (`run_regr.sh`, `ops_v2.txt` = 57 opcodes, `/work/fpuwork/reg_v2_step7t`): **57 / 57 PASS, 0 FAIL, 1,153,153 vectors** (incl. `FPREM` and `FPREM1` with exact `C0/C1/C2/C3` checks).
  * Synthesis & timing (`v2_step7t_*`, xczu3eg-sfvc784-1-e; 0 critical warnings, 0 errors, 0 plain warnings on Default/none):

    | run | LUTs | FFs | CARRY8 | DSP | BRAM | Step 6 | 49.10 | pre-v2 |
    |---|---:|---:|---:|---:|---:|---:|---:|---:|
    | Default / none (metric) | **6,006** | 1,499 | 47 | 19 | 11 | 5,935 | 6,230 | 32,368 |
    | Default / full | **5,840** | 1,499 | 47 | 19 | 11 | 5,908 | 6,364 | 29,819 |
    | AreaOptimized_high / full | **5,043** | 1,499 | 47 | 19 | 11 | 5,018 | 5,446 | 28,185 |
    | Timing (7.5 ns, Default / Default) | **5,846 routed** (**WNS +0.098 ns, WHS +0.042 ns**) | 1,670 | — | 19 | 11 | 5,963 (+0.041) | 6,464 (+0.110) | — |

* **Next**: Step 8 (**FRNDINT, FSCALE, FXTRACT**) - **stop and ask the owner before starting.**

### 49.13 2026-12-12 - Step 8 complete: FRNDINT / FSCALE / FXTRACT in microcode (0 LUTs); reference rule fixed (TestFloat, else compiled Bochs); golden-gated opcodes made explicit

* **Owner's decisions**: go for Step 8; **reference rule (D39)** - "where you can use TestFloat-3e as the reference, unless you find something clearly wrong"; TestFloat 3e has no transcendental function (`testfloat_gen` rejects `extF80_sin`), confirmed with the owner - the 8 transcendentals stay bit-exact against the compiled Bochs model.
* **Built** (`tools/fpu_ucode.py` only; RTL unchanged since 49.12): `FRNDINT` (`D9 FC`), `FSCALE` (`D9 FD`), `FXTRACT` (`D9 F4`) as literal Bochs `extF80_roundToInt.cc` / `extF80_scale.cc` / `extF80_extract.cc` + `fpu_trans.cc` (D36); shared 15-word helper `rnd_b4` (round at bit 4 per CW.RC); control store 832 -> **1,030 of 2048 words**, 59 entry keys; `DINA[4:2]` still constant.  `FXTRACT` leaves in RES the value written to the old ST(0) (D16).
* **What the references showed**:
  * the pre-v2 oracle is wrong on all three (52.4 defects 17-19): `FRNDINT` / `FSCALE` round to CW.PC with a spurious PE (80387 PRM 2.1.3: PC affects only ADD / SUB / MUL / DIV / SQRT), `FSCALE` saturates the scale at `+-32768` and computes garbage for infinity / zero operands, `FXTRACT` reports `-16382` for every true denormal, raises no ZE and returns `16384.0` / `{sign, 3FFF, ...}` for NaN and infinity.
  * **Bochs 3.1 `FSCALE` double underflow is an artefact** (D38): `s_roundPackToExtF80.cc` lacks the second `exp <= 0` check after the `+0x6000` bias and packs a negative exponent into the 15-bit field (the sign flips).  v2 follows the 80387 PRM 3.2.5 (`+-0` with `UE | PE`); the checkers expect the manual for that one case.  This is the only deliberate v2 / Bochs difference.
  * TestFloat covers `FRNDINT` (`extF80_roundToInt`) but has nothing for `FSCALE` / `FXTRACT`.
* **Tooling**:
  * `check_x87.vpi.cc` (skill) covers 13 FOPs: the 8 transcendentals, `FPREM`, `FPREM1`, `FRNDINT`, `FSCALE`, `FXTRACT`; the two-result ops (`FSINCOS`, `FPTAN`, `FXTRACT`) compare `ST(1)` as well; `tb_trace.v` `is_gold_fop` extended.
  * **Golden-gated opcodes** (`GOLDEN_OPS = {1F8, 1F5, 1FC, 1FD, 1F4}` in `tools/allgate.py`, `GOLDEN_FILES` in `tools/cmp_trace.py`): their reference is `tools/golden.sh`; a difference from the pre-v2 oracle is printed as GOLDEN-GATED and never counted as a failure of the trace comparison (a hang or an aborted trace still is).  This replaces the `|| true` with which the FPREM difference had been accepted since Step 7.
  * `/work/fpuwork/v2/step8/step8_gold.cc`: compiled-model check of `FRNDINT` / `FSCALE` / `FXTRACT` incl. the `result` port.
* **Gates at the end of Step 8** (`rtl/fpu/v2`, `rtl/fpu/tools`; backup `/work/fpuwork/backup_v2_step8`):
  * Verilator lint and iverilog elaboration clean; `fpu_msb` `MSB_TEST_PASS`; `i387_table.py --v2` 0 mis-decodes.
  * **Compiled Bochs model**: `step8_gold` (stack, TOP, flags, result port) **11,297 / 11,297** (`stim_FRNDINT` 3,000, `spec_FRNDINT` 343, `stim_FSCALE` 3,000, `spec_FSCALE` 1,764, `stim_FXTRACT` 3,000, `spec_FXTRACT` 190).
  * **Bochs VPI gate over the whole stimulus** (`tools/golden.sh`, globs `stim_*.hex` + `spec_*.hex`, 260,099 vectors, in simulation on the DUT's real stack): **8 failures = the 8 transcendental vectors of `stim_allopcodes`** (`1F0 1F1 1F2 1F3 1F9 1FB 1FE 1FF`, unimplemented until Step 12); **0 on any implemented opcode** (`FPREM` 4,778, `FPREM1` 3,000, `FRNDINT` 3,343, `FSCALE` 4,764, `FXTRACT` 3,190 vectors checked, plus every occurrence in the other files); 0 hangs, 89 files PASS.
  * **TestFloat / exact regression** (`run_regr.sh`, 60 opcodes): **60 / 60 PASS, 1,154,384 vectors**.
  * Differential vs oracle v3 (95 files, 305,802 vectors): `FILES=95 BAD=25` - every BAD file is a not yet implemented group (BCD, integer loads / stores, m32 / m64 stores, the DA / DE integer memory forms, the 8 transcendentals, `stim_allopcodes`); **GOLDEN-GATED 6 files** (11,994 vectors differ from the oracle: `FPREM` 2,866, `spec_FPREM` 1,044, `FPREM1` 2,836, `FRNDINT` 1,197, `FSCALE` 2,181, `FXTRACT` 1,870).  `regstat.py`: 0 own mismatches for /0 ... /7 of `stim_mem_d8` / `_dc`.
  * All-opcodes gate (`+CLEAR=1`, 2,048 FOPs; v2 decodes 796): **IMPLEMENTED differing 0, MIS-DECODED 0, oracle deviations 0, golden-gated 2** (`FPREM`, `FPREM1`), exit 0.
  * Cycles: `FRNDINT` max **28** / 45 (avg 13.8), `FSCALE` **31** / 48 (14.3), `FXTRACT` **18** / 48 (16.3); no existing opcode slower or faster (`cycmem.py`); the only over-target paths remain the denormal m32 / m64 loads of D30 (7 of 4, inside the accepted 35).
  * Synthesis, standalone `fpu80487` (`/work/fpuwork/synth/v2_s8f_*`; 0 errors, 0 critical warnings, 0 plain warnings on the metric and timing-synthesis runs):

    | run | LUTs | FFs | CARRY8 | DSP | BRAM tiles | Step 7 | pre-v2 |
    |---|---:|---:|---:|---:|---:|---:|---:|
    | Default / none (metric) | **5,998** | 1,499 | 47 | 19 | 10.5 | 6,006 | 32,368 |
    | Default / full | **5,804** | 1,499 | 47 | 19 | 10.5 | 5,840 | 29,819 |
    | AreaOptimized_high / full | **5,046** | 1,499 | 47 | 19 | 10.5 | 5,043 | 28,185 |
    | Timing (7.5 ns, Default / Default) | **5,793 routed** (WNS +0.059 ns, WHS +0.047 ns) | 1,670 | - | 19 | 10.5 | 5,846 (+0.098) | - |

    Three opcodes for 198 control-store words and no logic: **-8 / -36 / -53 LUTs** against Step 7 (packer variance), 18.5 % of the pre-v2 FPU.
* **Next**: Step 9 (**FLD / FST real and integer forms**) - **stop and ask the owner before starting.**

### 49.14 2026-12-12 - Step 9 complete: FST(P) m32/m64, FILD/FIST(P) m16/m32/m64, DA/DE integer memory forms, and full 80387/Bochs unmasked-exception, FLD DE & rp compatibility (5,754 Default/full, 6,058 Default/none, 5,827 routed, WNS +0.049 ns)

* **Owner's decisions** (52.5): proceed with Step 9; include the `FLD m32/m64` DE fix for denormals and fix unmasked-exception suppression / flag precedence and exact unmasked underflow / overflow across all implied opcodes for best Intel FPU compatibility; follow Bochs on `FST(P) m32/m64` (no DE, clean masked response on `result`, unmasked OE/UE suppress pop and PE); report actual control-store word count after Step 9; stop and ask before Step 10 (`FBLD`/`FBSTP`).
* **Oracle / Bochs audit** (`/work/fpuwork/v2/step9/probe_oracle.cc`, `probe_flags.cc`): confirmed pre-v2 defects 20-23 (`FST(P) m32/64` directed rounding & unmasked flags, `FISTP16` unsupported indefinite `0x8000_0000_0000_0000` instead of `0x8000`, `DE /2 /3` missing DE on denormal `ST(0)`, `rp` unmasked `+0x6001` exponent wrap bug, and missing unmasked-exception suppression).
* **RTL changes (`v2/fpu_def.v`, `v2/fpu80487.v`, `v2/fpu_core.v`, `tools/fpu_isa.py`; D40, D41, T17)**:
  * `FX_MODE` `IMM[6:5]` (`pcfm` -> `pc_core`): 24-bit (`01`) / 53-bit (`10`) rounding-precision override for `FST(P) m32/m64` so the core's existing rounding logic (`BSEL_LSB/PCMASK`, `DIN_PCLOW`, `BC_RUP/ANY`, `SFOP_RUP/ANY`) operates at the destination width regardless of `CW.PC` (80387 PRM 4.3.2).
  * Unmasked-exception suppression: `FX_END`, `FX_STKWR`, `FX_POP`, `FX_POP2`, and new `FX_PUSHA` (`FXTRACT`) suppress stack mutations on unmasked `IE / ZE / DE`; `FX_PUSH` (loads) suppresses on unmasked `IE` only (Intel SDM `FLD`); new `FX_STEND` pops iff `dstm == 2` and no unmasked `IE / DE / OE / UE`; unmasked `DE` suppresses later `OE / UE / PE`; unmasked `UM` raises `UE` for every tiny result even when exact.
  * **T17**: `fcond` reads `cond_early` only (enforced by `tools/fpu_isa.py` so late ALU flags with `FL` cannot drive `fcond=`), keeping stack WE, tag word, and TOP completely off the 68-bit ALU carry chain.
  * Removed `as_shift` (`rwb + 15'h6001`) 15-bit adder from `fpu_core.v` (`CARRY8` 47 -> 45); unmasked underflow adds `+0x6000` in microcode (`rp_tiny_ut`), fixing the pre-v2 `+1` exponent wrap bug.
  * Added unary early conditions `BC_AUNSUP` (`76`) and `BC_A7FFF` (`77`); zero new `wdata` multiplexer arms (integers output via existing `WD_ASSEMBLED` with `SF0 = 0`, `b = W_ZERO`).
* **Microcode (`tools/fpu_ucode.py`)**: control store 1,030 -> **1,285 words of 2,048**, entry keys 59 -> **87** (`DINA[4:2]` remains constant 0).
  * *Stage 9A (verified standalone with 0 `GOLDFAIL` across all 60 prior opcodes in `/work/fpuwork/v2/step9/gold_9a/`)*: `FLD m32/m64` DE check, `FXTRACT` `FX_PUSHA`, `as_passa/b` denormal + 0 `PC`-independent rounding / DE, and exact `rp` unmasked underflow (`+0x6000`), unmasked overflow (`-0x6000`), and `PC = 24/53` masked-tiny rounding.
  * *Stage 9B (all 28 Step 9 entries)*: `rst(32/64)` for `FST(P) m32/m64` (`D9/DD /2 /3`), `rint(16/32/64)` for `FIST(P) m16/m32/m64` (`DF /2 /3 /7`, `DB /2 /3`; stores `K = 2^(fmt-1)` in `W_T2` since `rnd_b4` clobbers `W_T0/W_T1`), shared 7-word `icvt` (`DIN_MEM_SX16/32/64` -> 68-bit abs -> `SH_NEG_LZC` -> `16450 - LZC`) for `FILD m16/m32/m64` (`DF /0 /5`, `DB /0`) and all 16 `DA` / `DE` integer memory arithmetic & compare forms (`FIADD`, `FIMUL`, `FICOM`, `FICOMP`, `FISUB`, `FISUBR`, `FIDIV`, `FIDIVR`).
* **Tooling & skill updates**:
  * Expanded `check_x87_vpi.cc` (installed in skill and rebuilt into `work/bochs_golden/check_x87.vpi`) and `tools/tb_trace.v` to a 12-argument checker covering every implemented consuming opcode (values, `result` port, TOP, empty/non-empty tag word, flags, and unmasked suppression).
  * Updated skill `scripts/fpu_test.py`: added `FILD16` / `FIST16` / `FISTP16` in `build_tf_vec` (`-exact` on `FIST*16`), added `FLDM32`/`FLDM64` DE, removed erroneous `is_nan80(z)` skip on f32/f64 store `result`, added `CW.PC = 24/53` invariance checks for `FST(P) m32/m64`; updated `tools/ops_v2.txt` (60 -> **72 opcodes**) and `tools/run_regr.sh` (`--include-16bit`).
  * Added four brutal edge-case special-operand suites to `tools/gen_spec.py` (19,253 new vectors): `spec_FST` (6,132), `spec_FIST` (4,400), `spec_FILD` (81), `spec_FIARITH` (8,640); updated `GOLDEN_OPS` (`tools/allgate.py`) and `GOLDEN_FILES` (`tools/cmp_trace.py`).
* **Gates at the end of Step 9** (`rtl/fpu/v2`, `rtl/fpu/tools`; backup `/work/fpuwork/backup_v2_step9`):
  * Verilator lint and iverilog elaboration clean; `fpu_msb` unit test `MSB_TEST_PASS`; `i387_table.py --v2` **0 mis-decodes** (1,468 of 2,048 FOPs decoded; 152 encodings / 14 mnemonics remaining: `FBLD`, `FBSTP`, 8 transcendentals, 4 env ops); `i387_table.py --skill-db` **0** reserved encodings defined.
  * **Bochs VPI golden gate (`tools/golden.sh` with installed skill `check_x87.vpi`)**:
    * all 15 `spec_*.hex` files: **15 / 15 PASS, 31,304 vectors, 0 `GOLDFAIL`, 0 `HANG`**;
    * all 79 `stim_*.hex` files: **78 / 79 PASS, 248,048 vectors, 0 `HANG`** — the only 8 `GOLDFAIL`s are the 8 unimplemented transcendental vectors of `stim_allopcodes` (`1F0 1F1 1F2 1F3 1F9 1FB 1FE 1FF`); **0 failures on any implemented opcode across all 279,352 vectors**;
    * `+CLEAR=1` `stim_allopcodes.hex` (2,048 vectors): **0 failures on any implemented opcode** (only the same 8 unimplemented transcendentals).
  * **TestFloat / exact regression (`tools/run_regr.sh`, `ops_v2.txt` = 72 opcodes, `/work/fpuwork/reg_v2_step9`)**: **72 / 72 PASS, 0 FAIL, 1,190,105 vectors**.
  * **All-4-roundings TestFloat regression** on all 14 load / store / integer opcodes (`FLDM32/64`, `FSTM32/64`, `FSTPM32/64`, `FILD16/32/64`, `FIST16/32`, `FISTP16/32/64`, `/work/fpuwork/reg_v2_step9_allrc`): **14 / 14 PASS, 0 FAIL, 140,148 vectors**.
  * All-opcodes gate (`tools/allgate.py`, `+CLEAR=1`, 2,048 FOPs): **IMPLEMENTED differing 0, MIS-DECODED 0, oracle deviations on reserved 0**, golden-gated 39, unimplemented 56, exit 0.
  * Differential vs oracle v3 (`tools/cmp_trace.py`, 95 files): all 39 non-golden-gated pass-through / control / stack / `FXAM` files 100% bit-identical; 45 golden-gated files (0 hangs, verified by `golden.sh`); 11 remaining BAD = `stim_FBLD`, `stim_FBSTP`, `stim_allopcodes`, and 8 unimplemented `trans_*`.
  * Cycles (`cmd_start` to `done`; `cycmem.py` confirms normal `FLDM32/64` still 2 cycles, denormal `FLDM32/64` 7 -> 8 cycles for DE check; `D8`/`DC` normal paths unchanged):

    | opcode | min | max | avg | 1.5x budget | note |
    |---|---:|---:|---:|---:|---|
    | `FSTM32` / `FSTPM32` / `FSTM64` / `FSTPM64` | 6 | **18** | 11.6-11.8 | 12 | normal path 9-11 <= 12; overflow/denormal/underflow 14-18 (<= 35 accepted) |
    | `FILD16` / `FILD32` / `FILD64` | 7 | **8** | 7.5 | 24 / 18 / 27 | well under budget |
    | `FIST16` / `FISTP16` / `FIST32` / `FISTP32` | 6 | **25** | 16.7-17.0 | 51 | < half budget |
    | `FISTP64` | 5 | **21** | 15.3 | 51 | < half budget |
    | `FIADD` / `FISUB` / `FISUBR` (`DA` / `DE`) | 24-26 | **26-34** | 24.9-27.0 | 53 | under budget |
    | `FIMUL` (`DA` / `DE`) | 27 | **29** | 27.6-27.7 | 53 | under budget |
    | `FICOM` / `FICOMP` (`DA` / `DE`) | 11-12 | **12-13** | 11.5-12.5 | — | `icvt` + compare |
    | `FIDIV` / `FIDIVR` (`DA` / `DE`) | 99-100 | **103-104** | 100.7-101.2 | 110 | under 1.5x divide budget |

  * Synthesis & timing, standalone `fpu80487` on xczu3eg-sfvc784-1-e (`/work/fpuwork/synth/v2_s9_*`; **0 errors, 0 critical warnings**, **0 plain warnings** on Default/none & timing synthesis, only informational `Netlist 29-101` on flattened runs):

    | run | LUTs | FFs | CARRY8 | DSP | BRAM tiles | Step 8 | pre-v2 |
    |---|---:|---:|---:|---:|---:|---:|---:|
    | Default / none (metric) | **6,058** | 1,501 | 45 | 19 | 10.5 | 5,998 | 32,368 |
    | Default / full | **5,754** | 1,501 | 45 | 19 | 10.5 | 5,804 | 29,819 |
    | AreaOptimized_high / full | **5,096** | 1,501 | 45 | 19 | 10.5 | 5,046 | 28,185 |
    | Timing (7.5 ns, Default / Default) | **5,827 routed** (**WNS +0.049 ns, WHS +0.044 ns**) | 1,672 | 45 | 19 | 10.5 | 5,793 (+0.059) | — |

    Limiting timing classes (`tgroups.py`): `uw -> u_core/I` (+0.049 ns, 272 endpoints) and `uw -> uw` (+0.070 ns, 88); `u_core/D` (+0.198 ns); `tw`/`stk*` (+0.269..+0.387 ns — T17 kept unmasked suppression off the critical path). Net cost of all 28 Step 9 entries + full x87 unmasked/DE/rp compatibility: **+60 LUTs** Default/none, **-50 LUTs** Default/full, **-2 CARRY8**, **+2 FFs**, **0 extra BRAM** (18.7% Default/none / 17.8% Default/full of pre-v2).
* **Next**: Step 10 (**`FBLD` / `FBSTP`**) - **stop and ask the owner before starting.**

### 49.15 2026-12-12 - Step 10 complete: FBLD / FBSTP in microcode only (+0 LUTs, +71 control-store words; all non-transcendental 80487 opcodes done)

* **Owner's decision**: proceed to Step 10 (`FBLD` / `FBSTP`), then stop and ask before Step 11.
* **Built (`tools/fpu_ucode.py` only; 0 RTL changes, D42)**:
  * `FBLD m80dec` (`DF /4`, 19 words): loads `DIN_MEM_HI` into `W_T1`, extracts BCD sign `mem[79]` into `SF0` via `T1 << 52` + `ALU_A` `SFOP_S` (`mem_sign` in `fpu80487.v` is f32/f64-only), evaluates all 18 BCD nibbles via Horner's method (`2*acc` in ALU in parallel with `8*acc` via `SH_IMM -3`, exact even on non-BCD nibbles `0xA..0xF` since $\sum_{k=0}^{17} 15\cdot 10^k \approx 1.67\times 10^{18} < 2^{61}$), and calls `icvt_go` + `ild_push` (preserving `-0`, exact, no exceptions).
  * `FBSTP m80dec` (`DF /6`, 52 words): checks `BC_AUNSUP` / `BC_A7FFF` and `exp <= 0x403A` (since $|x| \ge 2^{60} > 10^{18}-1$ is always invalid, catching `-2^63` where Bochs `fpu_load_store.cc:600` has a signed-negation overflow UB), shifts `sig >> (0x403E - exp)`, rounds per `CW.RC` (ignoring `CW.PC`) via `rnd_b4`, checks `F0 < (10^18 << 4)` (`68'h0DE0B6B3A76400000`), emits packed BCD indefinite `0xFFFF_C000_0000_0000_0000` via `WD_QNAN` with `IE` only (no `PE`) on invalid, or runs 60-bit double-dabble on `ALU_DBLBCD` (top 3 bits seeded into `A0`, 53 bits via 4x-unrolled loop in `A0`'s 17 BCD nibbles without overflowing bit 67, then 4 final bits updating `A0 [d15..d0]` and `B0 [d17..d16]`), emitting `{SF0, B0[14:0], F0[67:4]}` via `WD_ASSEMBLED` + `FX_STEND` (preserving `-0`, raising `PE` iff inexact, suppressing pop on unmasked `IE`).
  * Control store 1,285 -> **1,356 of 2,048 words** (+71 words; 692 remaining), entry keys 87 -> **89**; `DINA[4:2]` remains constant 0 (`OR = 00011`).
* **Tooling**: added `FBLD` / `FBSTP` to `check_x87_vpi.cc` (rebuilt skill `check_x87.vpi`), `tb_trace.v` (`is_model_fop`), `allgate.py` (`GOLDEN_OPS`), `cmp_trace.py` (`GOLDEN_FILES`: `stim_FBSTP`, `spec_BCD` — `stim_FBLD` stays outside `GOLDEN_FILES` and matches `tr_base_v3` bit-for-bit!), `ops_v2.txt` (72 -> **74 opcodes**), and added `spec_BCD` (**1,770 vectors**) to `gen_spec.py`.
* **Gates at the end of Step 10** (`rtl/fpu/v2`, `rtl/fpu/tools`; backup `/work/fpuwork/backup_v2_step10`):
  * Verilator lint and iverilog elaboration clean; `fpu_msb` unit test `MSB_TEST_PASS`; `i387_table.py --v2` **0 mis-decodes** (**1,516 of 2,048** FOPs decoded; only **104 encodings / 12 mnemonics** remain: the 8 transcendentals + 4 CPU-glue env ops `FLDENV`/`FSTENV`/`FRSTOR`/`FSAVE`).
  * **Bochs VPI golden gate (`tools/golden.sh`, all 95 `stim_*.hex` + `spec_*.hex` files)**: **281,122 vectors, 0 `HANG`**, **0 failures on every implemented opcode** (`stim_FBLD` 3,000/3,000, `stim_FBSTP` 3,000/3,000, `spec_BCD` 1,770/1,770; the only 8 `GOLDFAIL`s are the 8 unimplemented transcendental vectors of `stim_allopcodes`).
  * **TestFloat / exact regression (`tools/run_regr.sh`, `ops_v2.txt` = 74 opcodes, `/work/fpuwork/reg_v2_step10`)**: **74 / 74 PASS, 0 FAIL, 1,190,297 vectors** (`FBLD` 96/96, `FBSTP` 96/96 across `mod = 00/01/10`).
  * All-opcodes gate (`tools/allgate.py`, `+CLEAR=1`, 2,048 FOPs): **IMPLEMENTED differing 0, MIS-DECODED 0, oracle deviations on reserved 0**, golden-gated 61, unimplemented dropped 56 -> **8** (only the 8 transcendentals), exit 0.
  * Differential vs oracle v3 (`tools/cmp_trace.py`, 95 files): **`stim_FBLD` 3,000 / 3,000 bit-identical (0 diffs)**; all 40 non-golden-gated files identical; 46 golden-gated files (0 hangs); only 9 BAD remain (`stim_allopcodes` + 8 unimplemented `trans_*`).
  * Cycles: `FBLD` **114** (min = max = avg = 114.0 vs **155** budget); `FBSTP` min 3 / max **235** / avg 159.1 (vs **264** budget); `cycmem.py` confirms 0 prior opcodes changed.
  * Synthesis & timing, standalone `fpu80487` on xczu3eg-sfvc784-1-e (`/work/fpuwork/synth/v2_s10_*`; **0 errors, 0 critical warnings**, **0 plain warnings** on Default/none & timing synth, only informational `Netlist 29-101` on flattened runs):

    | run | LUTs | FFs | CARRY8 | DSP | BRAM tiles | Step 9 | pre-v2 |
    |---|---:|---:|---:|---:|---:|---:|---:|
    | Default / none (metric) | **6,058** | 1,501 | 45 | 19 | 10.5 | 6,058 (+0) | 32,368 |
    | Default / full | **5,754** | 1,501 | 45 | 19 | 10.5 | 5,754 (+0) | 29,819 |
    | AreaOptimized_high / full | **5,096** | 1,501 | 45 | 19 | 10.5 | 5,096 (+0) | 28,185 |
    | Timing (7.5 ns, Default / Default) | **5,827 routed** (**WNS +0.049 ns, WHS +0.044 ns**) | 1,672 | 45 | 19 | 10.5 | 5,827 (+0.049) | — |

    Exact **+0 LUT, +0 FF, +0 CARRY8, +0 DSP, +0 BRAM** delta against Step 9.
* **Next**: Step 11 (**`f128` primitives + unit test against Bochs SoftFloat `f128`**) - **stop and ask the owner before starting.**

### 49.16 2026-12-13 - Step 11 complete: Bochs-exact `f128` primitives, Horner `eval_poly`, and literal `red_trig` (138,000 / 138,000 PASS; 5,758 Default/full, 6,060 Default/none, 5,820 routed, WNS +0.093 ns)

* **Owner's decisions**: proceed with Step 11; expand control store BRAM and WRF width only when needed; stop and ask before Step 12.
* **Key Bochs 3.1 `libx87gold.a` findings verified by C++ probes (`/work/fpuwork/v2/step11/probe_f128.cc`, `probe_red.cc`)**:
  * Bochs 3.1's compiled `s_roundPackToF128.cc` sets `sigExtra = 0` and masks `sig0 &= 0xFFFFFFFF00000000` (81-bit truncation; RNE applies only when a subnormal right-shift shifts non-zero bits into `sigExtra`), whereas `s_normRoundPackToF128.cc` returns full 113 bits directly whenever `shiftDist >= 0` (`lzc >= 15` or `sig64 == 0`, or `>= 4`-bit cancellation in `s_subMagsF128`) and `1 <= exp <= 0x7FFE`. Consequently `f128_div` needs only **82** IU exact-floor steps (`FX_IUGO_PREM`, ~114 cyc avg vs 150 planned).
  * `fsincos.cc` `argument_reduction_kernel` depends on Bochs's exact `estimateDiv128To64` overestimate: substituting exact 64-bit floor division differs on `2,211 / 100,000` (2.2%) of trig inputs due to `term2` carry in `add192`. `red_trig` therefore implements `estimateDiv128To64` literally using two 32-step IU divides.
* **RTL changes (2 lines, 0 LUTs; D43)**:
  * `v2/fpu_core.v`: `of_wd` takes `ofd_hi[67:4], ofd_lo[67:4]` (symmetric with `DIN_OF_HI/LO`).
  * `v2/fpu80487.v` & `v2/fpu_def.v`: unused `FX_MODE` `IMM[6:5]` (`pcfm`) code `2'd3` (`MODE_PC64`) forces `pc_core = 2'b11` (64-bit precision), letting `f128_to_extF80` reuse `rp` directly.
  * WRF stays **16 × 68** and control store stays **2,048 × 144** (0 extra BRAM!).
* **Built (`tools/fpu_f128_ucode.py`, imported by `tools/fpu_ucode.py`)**:
  * Level 3 (`ret4`): `f128_mul_prod` (exact 128×128 → 256-bit in `[63:0]` limbs), `f128_norm1`, `f128_rpack` (literal `s_roundPackToF128.cc` incl. subnormal RNE at bit 19), `f128_shr256`.
  * Level 2 (`ret3`): `f128_mul`, `f128_div` (82-step IU), `f128_add`/`f128_sub` (unified `exp==0` handling, 117-bit sticky jam at `lo[11]`, `>= 4`-bit cancellation bypass), `f128_mulAdd` (unshifted product at bit-255 weight + fast 2-limb `expC > expP` path for `d >= 2` / same-sign + `d >= 64` fast path), `f128_normpack`.
  * Level 1 (`ret2`): `eval_poly` (`IO_LOOP` holds `cur_addr` for 16-aligned opfile tables `0/16/32/48/64`, slot 96 holds `x`), `red_trig` (literal `reduce_trig_arg` + `argument_reduction_kernel` + `estimateDiv128To64`).
  * Level 0 (`ret`): `f128_to_extF80` (reuses `rp` via `MODE_PC64`).
  * Control store 1,356 -> **1,977 of 2,048 words** (+621 words; 71 remaining), 89 entry keys; `DINA[4:2]` constant 0 (`OR = 00011`).
* **Unit-test tooling (`tools/gen_f128_gold.cc`, `tools/gen_f128_vec.py`, `tools/tb_f128.v`)**: invokes each microcode routine directly on the real `fpu80487` DUT (zero RTL test hooks, zero fake opcodes) and checks bit-exact sign, exponent, significand, flags, and quadrant against compiled `libx87gold.a`.
* **Gates at the end of Step 11** (`rtl/fpu/v2`, `rtl/fpu/tools`; backup `/work/fpuwork/backup_v2_step11`):
  * **`f128` unit test (`tools/gen_f128_vec.py`, 138,000 vectors across all 9 primitives)**: **138,000 / 138,000 PASS, 0 FAIL**:

    | primitive | vectors | fail | min | max | avg |
    |---|---:|---:|---:|---:|---:|
    | `mul` (`f128_mul`) | 20,000 | **0** | 10 | 88 | 45 |
    | `madd` (`f128_mulAdd`) | 20,000 | **0** | 12 | 148 | 75 |
    | `add` (`f128_add`) | 20,000 | **0** | 19 | 99 | 61 |
    | `sub` (`f128_sub`) | 20,000 | **0** | 21 | 101 | 63 |
    | `div` (`f128_div`) | 20,000 | **0** | 10 | 158 | 114 |
    | `normpack` (`f128_normpack`) | 10,000 | **0** | 7 | 49 | 23 |
    | `to80` (`f128_to_extF80`) | 10,000 | **0** | 8 | 36 | 14 |
    | `redtrig` (`red_trig`) | 15,000 | **0** | 22 | 180 | 151 |
    | `poly` (`eval_poly`, 15 terms) | 3,000 | **0** | 1,156 | **1,203** | 1,190 |
    | **Total** | **138,000** | **0** | | | |

  * Verilator lint and iverilog elaboration clean; `fpu_msb` `MSB_TEST_PASS`; `i387_table.py --v2` **1,516 / 2,048** decoded, **0 mis-decodes**.
  * **Bochs VPI golden gate (`tools/golden.sh`, all 95 `stim_*.hex` + `spec_*.hex` files)**: **281,122 vectors, 0 hangs, 0 failures on every implemented opcode** (only the 8 unimplemented transcendentals in `stim_allopcodes`); `+CLEAR=1` `allgate.py` **IMPLEMENTED 0, MIS-DECODED 0, exit 0**.
  * **TestFloat / exact regression (`tools/run_regr.sh`, 74 opcodes)**: **74 / 74 PASS, 0 FAIL, 1,190,297 vectors**.
  * Synthesis & timing, standalone `fpu80487` on xczu3eg-sfvc784-1-e (`/work/fpuwork/synth/v2_s11_*`; **0 errors, 0 critical warnings**, **0 plain warnings** on Default/none & timing synth, only `Netlist 29-101` on flattened runs):

    | run | LUTs | FFs | CARRY8 | DSP | BRAM tiles | Step 10 | pre-v2 |
    |---|---:|---:|---:|---:|---:|---:|---:|
    | Default / none (metric) | **6,060** | 1,501 | 45 | 19 | 10.5 | 6,058 (+2) | 32,368 |
    | Default / full | **5,758** | 1,501 | 45 | 19 | 10.5 | 5,754 (+4) | 29,819 |
    | AreaOptimized_high / full | **5,077** | 1,501 | 45 | 19 | 10.5 | 5,096 (-19) | 28,185 |
    | Timing (7.5 ns, Default / Default) | **5,820 routed** (**WNS +0.093 ns, WHS +0.047 ns**) | 1,646 | 45 | 19 | 10.5 | 5,827 (+0.049) | — |

    Limiting timing classes (`tgroups.py`): `uw -> u_core/I` (+0.093 ns, 272 endpoints), `uw -> tw` (+0.118 ns, 32), `uw -> uw` (+0.121 ns, 88), `uw -> u_core/D` (+0.139 ns, 725).
* **Next**: Step 12 (**the 8 transcendentals: `F2XM1`, `FYL2X`, `FYL2XP1`, `FPATAN`, `FSIN`, `FCOS`, `FSINCOS`, `FPTAN`**, with control store expanded 2,048 → 4,096 × 144) - **stop and ask the owner before starting.**

### 49.17 2026-12-13 - Step 12 complete: all 8 transcendentals bit-exact to Bochs 3.1 (96,000 / 96,000 PASS; 0 failures across all 2,048 FOPs; 5,756 Default/full, 6,081 Default/none, 5,804 routed LUTs, WNS +0.165 ns)

* **Owner's decision**: proceed to Step 12 (with 2,048 → 4,096 × 144 control-store expansion), then stop and ask before starting Cleanup & AO486 Core Integration.
* **Control store expansion (`v2/fpu_def.v`, `v2/fpu_seq.v`, `v2/fpu80487.v`, `v2/fpu_core.v`, `tools/fpu_isa.py`, `tools/i387_table.py`, `tools/tb_f128.v`, `tools/tb_dbg_uc.v`; D44)**:
  * Reclaimed 2 bits from unused constant-zero `DINA[4:2]` (D34) to widen `FUC_NEXT` (`11:0`), `FUC_BADDR` (`23:12`), `entry`, and `link/link2/link3/link4` to 12 bits (`DEPTH = 4096`), keeping the microword at 144 bits (bit 73 spare) and `din_a` explicitly 4 arms (2-bit `FUC_DINA`).  WRF stays **16 × 68**.
* **Built (`tools/fpu_trans_ucode.py`, imported by `tools/fpu_ucode.py`; D45)**:
  * Wired all 8 slots into `e_d9fx` (`F2XM1`, `FYL2X`, `FPTAN`, `FPATAN`) and `e_d9ff` (`FYL2XP1`, `FSINCOS`, `FSIN`, `FCOS`), added Bochs `fpu_constant.h` / `fyl2x.cc` constants (`FLOAT_3PI4` at slot 93, `FLOAT_LN2INV_67` at slot 94, `SQRT2_HALF_SIG` at slot 95) in `write_opfile()`, and verified all 65 opfile table entries against Bochs 3.1 (`0 mismatches`).
  * Shared `mul128_by64_norm`, `tr_poly_ln2`, `tr_pop_inv` / `tr_pop_nan` / `tr_pop_memc(_pe)` (using explicit `FX_STKWR imm=1` + `FX_POP` so `FPATAN` `0x1F3` writes `ST(1)`, not `ST(3)`), and unified trig front-end (`FSIN`/`FCOS`/`FSINCOS`/`FPTAN`) sharing `r2 = r * r` and `sin_r`/`cos_r`.
  * Key Bochs-exactness details verified: `MODE_PC64` forced throughout (`PC = 80`), sign negation applied *after* `f128_to_extF80` (directed rounding), `f128_rpack` raises `OE|PE` on overflow and `UE|PE` on subnormal inexact, `PE` deferred to writeback so unmasked `DE` from subnormal intermediates cleanly suppresses `PE`, `FYL2XP1` big-arg runs exact ext80 `a + 1.0` with signed `bExp` saved in 64-bit `OF_T3.lo` (`(bExp + 0x100) << 4`), and Intel 80387 PRM 4.6.3 / Bochs `fpu_trans.cc` two-result order (`FSINCOS`: `ST(1)=sin, ST(0)=cos`; `FPTAN`: `ST(1)=tan, ST(0)=+1.0` or `NaN` when `tan` is NaN; `C2=1` with no stack change when `|x| >= 2^63`).
  * Control store 1,977 -> **3,119 of 4,096 words** (+1,142 words; 977 remaining), 89 entry keys.
* **Tooling fixes caught during Step 12**:
  * Upgraded `check_x87_vpi.cc` and `tb_trace.v` so all 8 transcendentals run through the full 12-argument `model()` (checking `ST(0)`, `ST(1)`, `TOP`, tags, flags, `C2`, and unmasked suppression), fixed legacy 7-arg `FSINCOS` (`e0 = c; e1 = s;`, pre-v2 defect 26), `FPTAN` NaN/incomplete, forced `extF80_roundingPrecision = 80`, and dropped `|| wopb.has_x` so unary `trans_*.hex` files (`opb = x`) are never silently skipped.
  * Added `spec_TRANS` (**3,424 vectors**: unmasked `IE/DE/ZE/OE/UE/PE`, unsupported, SNaN/QNaN, denormals/pseudo-denormals, domain boundaries, `C2 = 1`, all RC/PC) to `tools/gen_spec.py`; updated `allgate.py` (`GOLDEN_OPS`) and `cmp_trace.py` (`GOLDEN_FILES`).
* **Gates at the end of Step 12** (`rtl/fpu/v2`, `rtl/fpu/tools`; backup `/work/fpuwork/backup_v2_step12`; **1,709,285 total vectors, 0 failures, 0 hangs**):
  * **Transcendental golden gate — Seed 1 + Seed 2 (`48,000 + 48,000 = 96,000 vectors`, pre-v2 had 16,488 failures on Seed 1)**: **96,000 / 96,000 PASS, 0 `GOLDFAIL`, 0 `HANG`**:

    | op | seed 1 (6k) | seed 2 (6k) | fail | min | max | avg | 4× target | 8× cap | status |
    |---|---:|---:|---:|---:|---:|---:|---:|---:|---|
    | `F2XM1` | 6,000 | 6,000 | **0** | 5 | **1,343** | 567 | 780 | 1,560 | PASS (≤ 8×) |
    | `FCOS` | 6,000 | 6,000 | **0** | 14 | **1,237** | 815 | 1,368 | 2,736 | PASS (≤ 4×) |
    | `FPATAN` | 6,000 | 6,000 | **0** | 4 | **1,828** | 920 | 1,940 | 3,880 | PASS (≤ 4×) |
    | `FPTAN` | 6,000 | 6,000 | **0** | 15 | **2,247** | 1,573 | 1,908 | 3,816 | PASS (≤ 8×) |
    | `FSIN` | 6,000 | 6,000 | **0** | 13 | **1,240** | 821 | 1,368 | 2,736 | PASS (≤ 4×) |
    | `FSINCOS` | 6,000 | 6,000 | **0** | 15 | **2,159** | 1,511 | 1,388 | 2,776 | PASS (≤ 8×) |
    | `FYL2X` | 6,000 | 6,000 | **0** | 4 | **1,439** | 1,032 | 1,396 | 2,792 | PASS (≤ 8×) |
    | `FYL2XP1` | 6,000 | 6,000 | **0** | 7 | **1,461** | 752 | 1,436 | 2,872 | PASS (≤ 8×) |

  * **Full 96-file Bochs VPI golden gate (`tools/golden.sh` on all `stim_*.hex` + `spec_*.hex`, incl. `spec_TRANS` 3,424 & `stim_allopcodes` 2,048)**: **96 / 96 files PASS, 284,546 vectors, 0 failures, 0 hangs**!
  * **`+CLEAR=1` `stim_allopcodes` + `allgate.py`**: **2,048 / 2,048 PASS, 0 goldfail, 0 implemented diffs, 0 mis-decodes, 0 unimplemented vectors**; `i387_table.py --v2` **1,524 / 2,048** decoded (**0 mis-decodes**; only the 4 CPU-glue env ops `FLDENV`/`FSTENV`/`FRSTOR`/`FSAVE` remain).
  * **Skill regression (`tools/run_regr.sh` 74/74 + `--group trans --golden vpi` 8/8)**: **82 / 82 opcodes PASS, 0 FAIL, 1,190,739 vectors**.
  * **`f128` unit test (`tools/gen_f128_vec.py`)**: **138,000 / 138,000 PASS, 0 FAIL**.
  * Verilator lint and iverilog elaboration clean; `fpu_msb` `MSB_TEST_PASS`.
  * Synthesis & timing, standalone `fpu80487` on xczu3eg-sfvc784-1-e (`/work/fpuwork/synth/v2_s12_*`; **0 errors, 0 critical warnings**, **0 plain warnings** on Default/none & timing synth, only `Netlist 29-101` on flattened runs):

    | run | LUTs | FFs | CARRY8 | DSP | BRAM tiles | Step 11 | pre-v2 | % of pre-v2 |
    |---|---:|---:|---:|---:|---:|---:|---:|---:|
    | Default / none (metric) | **6,081** | 1,505 | 45 | 19 | 18.5 | 6,060 (+21) | 32,368 | **18.8%** |
    | Default / full | **5,756** | 1,505 | 45 | 19 | 18.5 | 5,758 (-2) | 29,819 | **19.3%** |
    | AreaOptimized_high / full | **5,117** | 1,505 | 45 | 19 | 18.5 | 5,077 (+40) | 28,185 | **18.2%** |
    | Timing (7.5 ns, Default / Default) | **5,804 routed** (**WNS +0.165 ns, WHS +0.047 ns**) | 1,676 | 45 | 19 | 18.5 | 5,820 (+0.093) | — | — |

    Limiting timing classes (`tgroups.py`): `uw -> u_core/I` (+0.165 ns, 272 endpoints), `uw -> u_core/D` (+0.217 ns, 723), `uw -> tw` (+0.230 ns, 32), `uw -> uw` (+0.326 ns, 208).
* **Next**: **Task #12 — Cleanup & AO486 Core Integration** (remove pre-v2 engines, wire v2 into `CoreTCL` / `ao486`, full-core Vivado synthesis + timing + bitstream, rewrite `FPU_notes.md`) - **stop and ask the owner before starting.**

### 49.18 2026-12-13 - Task #12 complete: v2 promoted, AO486DX core integrated & timing-closed (52,494 routed LUTs / 74.40%, WNS +0.040 ns, 0 CW/Errors, bitstream), 13/13 Robot CPU+FPU tests PASS, OSD fixed

* **Owner's decisions**: promote v2 directly into `AO486_Senhor/rtl/fpu/`, upgrade the test suites to v2, keep `SW.C1` round-up bit unmanaged, verify CPU+FPU Robot Framework tests in real and protected mode, and fix/relocate the OSD 80487 FPU enable/disable option next to CPU L1/L2 Cache.
* **Promotion, test suite upgrade & docs**:
  * Promoted the 8 v2 files into `AO486_Senhor/rtl/fpu/` (byte-identical to `/work/fpuwork/backup_v2_step12`), removed obsolete pre-v2 engines and `rtl/fpu/v2/`, preserved pristine base opfile as `tools/fpu_opfile_base.hex`, and updated `CoreTCL/scripts/add_ao486_sources.tcl` (`fpu_entry.v` Verilog Header, `fpu_ucode.hex` / `fpu_opfile.hex` Memory Initialization Files) and `CoreTCL/Makefile` (`fpu-tests` target).
  * Created unified FPU runner `tools/run_all_tests.sh` and extended `tools/run_regr.sh` to cover all 82 opcodes (74 TestFloat/exact + 8 trans VPI); updated `.opencode/skills/80487-fpu-skill/` (`scripts/fpu_test.py` auto `-I<dut>`, excludes `fpu_entry.v`, orders `fpu_def.v`, runs `vvp` in `<dut>` cwd; `tb/Makefile`; `SKILL.md`); rewrote `AO486_Senhor/rtl/fpu/FPU_notes.md` sections 1–7 for v2 (pre-v2 copy archived at `/work/fpuwork/FPU_notes_pre_v2_history.md`).
  * Standalone synthesis on promoted tree identical to Step 12: **6,081 LUTs** Default/none, **5,804** routed LUTs, **WNS +0.165 ns / WHS +0.047 ns**, 0 warnings/CW/errors.
* **CPU+FPU Robot Framework integration suite (`AO486_Senhor/sim/iverilog/ao486/`) — 13 / 13 PASS** (both `cache_disable=1` via `make robot_fpu` and verified with `cache_disable=0`):
  * Fixed 3 real RTL bugs exposed during integration testing:
    1. **`rtl/ao486/autogen/read_commands.v`** (plus `commands/CMD_fpu.txt` comment): `rd_fpu_store_mem` did not assert `write_virtual_check` or stall `rd_waiting` on `~write_virtual_check_ready`; whenever `execute` was idle when an FPU store entered `read` (exposed immediately by v2's fast 4-cycle `FLD1`/`FLDPI`), `exe_linear` latched the previous instruction's stale `rd_linear` and skipped protected-mode segment write/limit checks.
    2. **`rtl/cache/l1_icache.v` & `rtl/cache/l2_cache.v`**: in the Xilinx BRAM cache rewrite, `READONE` overwrote `LRU_addr` with the next cache line before `LRU_we` finished writing the previous line's LRU, and `FILLCACHE` re-evaluated `cache_mux` on every beat, switching victim ways mid-burst on 32-byte line crossings and leaving word 0 uninitialized/corrupted. Fixed by separating `LRUram` read (`read_addr[LINEMASKMSB:LINEMASKLSB]`) and write (`LRU_addr`, set only on HIT and `START`) with collision-free read enable + write-forwarding bypass, and latching victim `cache_mux` once on `LOOKUP` miss (also guarding `l2_cache` `LRU_we` against `vga_ram`).
    3. **`rtl/ao486/ao486.v` & `rtl/ao486/pipeline/pipeline.v`**: removed duplicate `wire [15:0] dbg_cs` declaration, moved `localparam PIPE_DBG_CPU_N` inside `pipeline`, and moved `assign dbg_cs = cs` after `cs`'s declaration (fixed Xilinx silent tie-to-0 use-before-declaration).
  * Fixed testbench/suite issues: `-DOA486_FPU` → `-DAO486_FPU` in `build_fpu_tests.py`; initialized `baddr`/`bleft`/`bactive` in `tb_robot_fpu.v`; updated `fpu_trans2.asm` / `robot_fpu_runner.py` to true Intel 80387/80487 & Bochs `FSINCOS` stack order (`ST(0)=cos, ST(1)=sin`; pre-v2 defect 26); installed a real-mode INT 7 (`#NM`) handler in `fpu_off.asm` (`M1004=7`) instead of vectoring through uninitialized IVT bytes.
* **OSD 80487 FPU enable/disable (`AO486_Senhor/ao486.sv`)**:
  * Root-caused why pressing Enter did nothing on the earlier DE10-Nano build (`ao486_MiSTer_FPU/ao486.sv`): `"P2O61,..."` is parsed by `Main_Senhor_Maestro_20261107/user_io.cpp`'s `user_io_status_bits()` as `start=6, end=1` (`end <= start` → returns `0`, `mask = 0`), so it displayed `Enabled` and ignored Enter.
  * Verified `"P2oT,80487 FPU,On,Off;"` (`ex=1`, bit `32+29=61`, `cur_status[7]` bit 5 = `0x20`, `fpu_enable = ~status[61]`) against exact `user_io.cpp`/`menu.cpp` logic (both signed and unsigned `char`) and moved the entry directly below `L1 Cache` and `L2 Cache` in the `Hardware` submenu (without `H5D2` so it stays always visible and selectable).
* **Full AO486DX core Vivado build (`CoreTCL`, `make JOBS=8 all`, `xczu3eg-sfvc784-1-e`)**:
  * Updated `CoreTCL/scripts/create_project.tcl` to (a) keep `platform.vendor`/`board_id`/`name` non-empty while clearing `platform.default_output_type` & `platform.design_intent.embedded`, eliminating `CRITICAL WARNING [Project 1-532] (DSAVendor)`, and (b) use `Performance_ExplorePostRoutePhysOpt` (`ExtraTimingOpt` place, `AggressiveExplore` pre/post-route `phys_opt_design` and route) to close 133.3 MHz timing across CPU + FPU without touching FPU RTL.
  * **Final build metrics**:

    | metric | pre-v2 AO486+FPU | final v2 AO486+FPU (synth) | final v2 AO486+FPU (placed/routed) | budget (xczu3eg) |
    |---|---:|---:|---:|---:|
    | CLB LUTs | 80,977 (114.8%, **did not fit**) | **54,217** (76.84%) | **52,494** (74.40%) | 70,560 |
    | CLB Registers (FFs) | — | 46,476 (32.93%) | 42,016 (29.77%) | 141,120 |
    | CARRY8 | — | 1,809 (20.51%) | 1,805 (20.46%) | 8,820 |
    | Block RAM Tiles | — | 138 (63.89%) | 138 (63.89%) | 216 |
    | DSP48E2 | — | 48 (13.33%) | 48 (13.33%) | 360 |
    | `clk_sys` 133.3 MHz WNS / TNS | — | — | **+0.040 ns / 0.000 ns** (0 / 99,421 fail) | ≥ 0 ns |
    | `clk_sys` WHS / THS | — | — | **+0.005 ns / 0.000 ns** (0 / 99,421 fail) | ≥ 0 ns |
    | Errors / Critical Warnings | — | **0 / 0** | **0 / 0** (all stages incl. `create_project`, `cdc`, `timing`) | 0 / 0 |

  * Bitstream generated: `AO486_Senhor/CoreTCL/BootCore_HDMI_LCD/BootCore_HDMI_LCD.runs/impl_1/design_1_wrapper.bit` (5.4 MB).
  * CoreTCL HDL xsim unit tests (`make tests`): **7 / 7 PASS**.
  * Promoted-tree full FPU suite (`tools/run_all_tests.sh`): **0 failures** across assembler, 80387 PRM decode, lint, `fpu_msb` + 138k `f128` unit vectors, 82/82 skill opcodes (1,190,739 vectors), and full Bochs VPI golden sweeps.
  * Backup saved at `/work/fpuwork/backup_v2_integration`.

---

## 53. Handover 2026-12-17: LUT reduction phase 2 - the fit, the current LUT map, the candidate trims, the FPU-disabled "486SX" mode

*Start here for everything after Task #12.*  Sections 46-49 remain the plan,
the as-built decisions and the log; 50-52 are the earlier handovers.  This
section is the working knowledge of the third session: why it was opened,
what was measured before anything was changed, what the control store
actually uses, which trims are candidates, and the one semantic question
that the owner has to answer (53.6).  Nothing of the RTL, the microcode or
the tools was changed while this section was first written; every change
made afterwards is logged in 53.8 with its gates.

### 53.1 Why this phase was opened (owner, 2026-12-17), and its order of work

1. With the FPU disabled the core does not behave like a 486SX and this
   "must be fixed" (`CHECKIT/fpubench/fpu_diag.asm`: BIOS reports no FPU,
   `CR0` = `EM=0 TS=0`, FNINIT raises no `#NM`, the pre-set status and
   control words survive, FPREM1 "succeeds") - with **separate tests for
   the SX / no-FPU mode** (owner, 2026-12-18).  Evidence, decision and
   implementation: 53.6, 53.8.
2. Then: check whether the FPU can be made **faster without increasing the
   LUT usage** (cycle counts at equal area).
3. The LUT trims come **after** that ("later on you may try to trim it").
   The original request of the phase - the FPU plus the 80486SX system have
   trouble fitting; shrink the FPU's LUT usage, the LUTs of the CPU-side
   support of the 4 environment instructions included - stays the
   background of item 3.
4. At the **end**: the "Intel 387DX Match CoProcessor" diagnostics in the
   `MCPDIAG` folder report that the AO486 with the FPU enabled is "not a
   GenuineIntel FPU"; the owner wants to know whether a small change
   without significant LUT impact can make those checks pass.  Queued,
   not started.

Priorities in the order above; nothing of 2-4 was done before 1 was
complete.

### 53.2 Measured state at the start of the phase (RTL = commit `bdc047d`)

* **Whole core**, last build of 2026-12-14 (`design_1_wrapper_routed.dcp`,
  `report_utilization` re-run on 2026-12-17): **53,322 LUTs (75.51 %)** =
  51,457 logic + 1,238 LUTRAM + 627 SRL; 42,603 FFs; 138 block-RAM tiles
  (63.89 %); 48 DSP48E2 (13.33 %); timing of that build WNS +0.036 ns /
  WHS +0.007 ns (52.1).  Synthesis report of the same build: 55,035 LUTs
  (78.00 %).  So the device is not over-utilised; the fit problem is a
  timing / congestion problem at this density, and every LUT taken out of
  the `clk_sys` domain helps the placement.
* **Where the LUTs are** (synthesis checkpoint `design_1_core_0_0.dcp`,
  hierarchical report; the IP is rebuilt from a flattened netlist, so the
  numbers of sub-blocks are only as good as Vivado's cell naming - compare
  totals, not leaves):

  | block | LUTs |
  |---|---:|
  | `design_1_core_0_0` (`sys_top`) | 49,564 |
  | `emu` | 37,437 |
  | `system` | 34,645 |
  | `ao486` | 26,628 |
  | `ao486.pipeline_inst.execute_inst` | 10,314 |
  | ... of which `fpu80487_inst` | **5,652** (5,236 logic + 416 LUTRAM; 1,506 FFs; 19 DSP; 18.5 BRAM tiles) |
  | ... of which `fpu_glue_inst` | **355** |
  | ... rest of `execute_inst` (ALU, multiply, divide, offset, commands) | 4,307 |
  | `pipeline_inst.write_inst` | 6,921 (`write_register` 6,203) |
  | `pipeline_inst.read_inst` | 3,556 (`read_effective_address` 1,131) |
  | `pipeline_inst.decode_inst` | 1,167 |
  | `pipeline_inst.microcode_inst` | 849 |
  | `memory_inst` (TLB 1,775, caches, prefetch) | 2,992 |
  | `ascal`, `debug_uart`, `floppy`, `dma`, `iobus`, ... | 5,707, 1,786, 1,049, 812, 971, ... |
  | AXI interconnect + converters + IIC + resets | ~3,750 |

  The FPU with its glue is **6,007 LUTs = 12.1 % of the core**; the CPU
  without the FPU is about 20.6k.  Even removing the FPU completely would
  leave the core at 69 %, so the fit of the whole core cannot be solved by
  the FPU alone - but the FPU is the block whose reduction costs no
  functionality elsewhere.
* **Standalone FPU**, Default / none, out of context
  (`/work/fpuwork/synth/v2_ctrlip_check`, 2026-12-14): **6,093 LUTs**
  (5,677 logic + 416 LUTRAM), 1,505 FFs, 45 CARRY8, 19 DSP, 18.5 BRAM
  tiles - step 12's 6,081 plus 12 for the FIP / FDP / FOP control-op
  semantics of the integration.  Flattened with the Default directive
  (`/work/fpuwork/analysis/cur_flat.dcp`, 2026-12-17): 5,734 LUTs (5,318
  logic + 416 LUTRAM), the same FFs / CARRY8 / DSP / BRAM.
* **Attribution caveat**: in the core checkpoint `u_opfile` shows 265 LUTs
  and 0 FFs, standalone 0 LUTs and 3 RAMB36.  The 265 cells are named
  `ca[*]_i_*` - the input cone of the capture register CA, fed by the
  operand-file outputs - which the rebuilt hierarchy filed under the
  opfile.  Not opfile logic; do not chase it.
* **Baseline gates run on the untouched tree** (2026-12-17):
  `validation/fpu/tools/run_all_tests.sh`: microcode assembles to 3,119
  words / 89 entry keys, 80387 PRM decode audit 0 mis-decodes, Verilator
  and iverilog lint clean, `fpu_msb` PASS (the opcode regression, the
  golden gate and the env-image test follow in the same run); Robot suite
  `sim/fpu` (`iverilog`): **16 / 16 PASS**.

### 53.3 Exact LUT map of the current tree

`tools/synth/sigattrib.tcl` on the flattened netlist (5,318 logic LUTs;
`/work/fpuwork/analysis/sigattrib.out`).  A cell belongs to every sink
group it can reach (D29).  The 28 largest exact sink sets hold 4,352 LUTs
(82 %); the rest is a long tail of small classes.

| cells that feed (exact sink set) | LUTs | functional reading |
|---|---:|---|
| `wrf0` + `wrf1` + `y_r` | 484 | shifter stages 3-4, sticky bit, WRF write data |
| `jamf` + `stk` + `wrf0` + `wrf1` + `y_r` | 471 | shifter stages 1-2 with their input selection |
| `memc` + output ports + `result_r` + the three stack banks | 362 | the write-data multiplexer (14 modes) and the aux write mux |
| output ports + `tw` | 237 | tag word: per-mode classifiers, write decode |
| `iu_r` alone | 141 | iterative unit step logic (3 DSP48E2 + this) |
| `adr_tab` + `fl_*` + stack + `sw` + `tw` + `uw` | 228 | the microprogram branch loop: flags -> conditions -> next address, exception flags |
| `ca` / `cb` (exclusive) | 69 + 69 | capture registers |
| `lzc_r` + `lzc` window starts | 85 | leading-zero counter (`fpu_msb`, 68 bits) |
| `uw` | 76 | sequencer |
| output ports alone | 120 | aux read multiplexer, status outputs |
| the ALU operand / result cones to the I/O registers and flags (`b_in`, `din_fb`, `ra`, `wd_io`, `alu_r`) | ~1,500 | the long tail of classes 229, 220, 192, 179, 147, 144, 139, 137, 100, 92, 67, 44 |

What the map says about the ceiling of this organisation:

* the barrel itself is 136 + 136 + 132 + 68 = **472 LUT6** (one 4 : 1
  stage per LUT); for a single-cycle 136 -> 68 funnel that is the floor
  (the stages are shared between the 68 output bits; without sharing each
  output bit would need a 34 + 9 + 3 + 1 LUT tree).  The other ~550 LUTs
  of the shifter classes are operand selection and the sticky logic;
* LUTRAM is 416 of the 6,093: WRF 272 (two banks of 68 x 16) and stack
  144 (three banks of 80 x 8).  A block-RAM WRF would be free in LUTs but
  reads synchronously - incompatible with the one-word-per-cycle
  microcode (D04);
* the remaining logic is spread over many functions of a few tens of LUTs
  each.  There is no second 1,000-LUT block to halve; the reductions
  available are a directive (R1) and a series of small structural trims
  (R2-R7), each to be measured (D29).

### 53.4 What the assembled control store actually uses

`tools/ucensus.py` and `/work/fpuwork/analysis/wdcensus.py` (write-data
mode x side effects; the script is not in the repo yet - move it to
`tools/` with the first trim that needs it) on the listing of 3,119 words:

* **Write-data modes and where they go.**  `CVT32` (9 words) and `CVT64`
  (9) are only ever combined with `FX_MEMC` - never with a stack write,
  never with `RES`.  `CC` (20), `F32` (6) and `F64` (6) are only combined
  with `RES`; `IUCC` is not used at all.  Stack-capable modes:
  `ASSEMBLED` 57, `STB` 44, `STA` 35, `ZERO` 11, `QNAN` 10, `PZERO` 8,
  `STA_QUIET` 8, `STB_NEG` 6, `STB_QUIET` 5, `STA_NEG` 1, `MEM` 1,
  `OF80` 1, `XTMP` 1.  `FX_RES_CW` / `FX_RES_SW` are one word each
  (FNSTCW, FNSTSW) with `WD_ASSEMBLED` and `RES`.
* **ALU operations** with a used result or flags: `B` 617, `A` 323, `SUB`
  181, `ADD` 135, `ZERO` 130, `AND` 93, `OR` 67, `RSUB` 25, `DBLBCD` 7,
  `ADDE` 4, `NOR` 3, `XOR` 1.  **Never used: `NOT`, `SE`, `BCDADJ`.**
* **ALU B source**: `RB` 372, `IMM` 391, `DIN` 446, `Y` 40, `LSB` 6,
  `PCMASK` 3, `CB` 4, `PHI` 1.  Never used: `PLO`, `SHK`, `CA`.
* **Data-in sources**: 23 of the 32 are used as an ALU operand, 22 as a
  write pass, 2 as the shifter low word (`STA_SIG`, `STB_SIG`), 2 for the
  capture of CB (`STA_ESD`, `STB_ESD`), 4 for the shifter high word / LZC
  and 4 for the capture of CA.  Never used anywhere: `OF_ES`, `MEM_F32`,
  `MEM_F64`, `MEM_E32`, `MEM_E64`, `STA_ES`, `STB_ES`, `FOP`.  The A-side
  write pass (`WDPASS = 2`) is never used.  A operand: `WRF[A]` 917, `CA`
  27, `CB` 25.  Shift amounts: immediate 224, `SHREG` 48, `-LZC` 41.
  Destinations: WRF 1,523, I/O 339.
* **Iterative unit loads**: 30 words load `iu_r` / `iu_d` one limb per
  word, 9 of them load zero; the start word (`FX_IUGO_*`) never loads a
  limb (`IMM[12]` only clears the low words).
* The lesson of 49.9 holds: an unused input of a wide multiplexer costs
  almost nothing; what costs is logic.  The numbers above are the basis
  for the trims R2-R6, not a list of free LUTs.

### 53.5 LUT-reduction candidates (estimates - every one measured on a scratch tree before it touches the repository, D29)

| id | what | basis | est. | risk / cost | status |
|---|---|---|---:|---|---|
| R1 | **FPU netlist synthesised with `AreaOptimized_high` and linked into the core build** (out-of-context checkpoint as a source; no RTL change) | standalone Default / full 5,756 vs `AreaOptimized_high` / full 5,117 (49.17): -964 | **-400 .. -960 in the core** | the complete FPU was never timing-measured under the area directive (49.4 measured step 4 only: margin 70 ps thinner) | **measured 2026-12-17, rejected**: `run_timing.sh v2_areaopt_timing 7.5 AreaOptimized_high 8 Default` = 5,389 routed LUTs (-415 against the Default build's 5,804), **WNS -0.195 ns**, WHS +0.044 ns, 0 critical warnings - the complete FPU does not close 7.5 ns under the directive.  Re-open only with a specific fix for the limiting path class |
| R2 | result-only write modes (`CC`, `F32`, `F64`, `IUCC`) carry a constant x87 tag; their `tagof` classifiers disappear (they never write the stack, 53.4) | wtag arms | -40 .. -60 | none for the tag word (a stack write with these modes does not exist) | **measured 2026-12-18, not taken**: -68 alone (6,199) but WNS +0.030 alone, and together with R6 6,177 / WNS -0.001 - worse than R6 alone on both counts (verified on the assembled control store: 32 words use a result-only mode, none with a stack write) |
| R3 | the result port takes `wdata` only: `FX_RES_CW` / `FX_RES_SW` become overrides of the write-data multiplexer (core gets `cw` / `sw`), `result_r` becomes a clock-enable register | 80-bit 3 : 1 mux in front of `result_r` | -60 .. -90 | the two words must not be combined with a stack write (they are not) | **measured 2026-12-18, not taken**: -75 alone (6,192), WNS +0.070; with R2 + R6 it costs LUTs (6,185) |
| R4 | `aux_wdata` enters the core's write-data multiplexer as one more input instead of the 80-bit `st_wd` mux in the top | stack write data 362 | -60 .. -80 | mux bracket of the exponent bits (10 -> 11 candidates stays 3 LUTs) | **measured 2026-12-18, rejected**: +20 LUTs (6,287), +6 FFs |
| R5 | aux reads of the stack registers go through port a (the aux address is a third source of the `a_adr` mux - no extra logic level: the final 2 : 1 becomes a 4 : 1 LUT6); bank `stk2` is removed | stack LUTRAM 144 -> 96 | **-48 LUTRAM** | aux reads only happen while the FPU is idle (`execute.v`: the read address comes from the write stage of FNSTENV / FNSAVE, which never start a command); `amc` must be masked while idle | to measure (timing gate: `a_adr` is the front of the branch loop) |
| R6 | drop the never-used ALU operations `NOT`, `SE`, `BCDADJ` (the result multiplexer loses one data input) | 53.4 | small | none (assembler rejects the codes) | **measured 2026-12-18, taken (53.8)**: -204 (6,267 -> 6,063 with the product-half arms; 30 below the SX tree's 6,093), WNS +0.121 / WHS +0.046.  Variant "multiplexer arms only, adder control untouched": -56, WNS -0.066 - rejected |
| R7 | iterative unit: the start word loads / clears the high limbs | 53.4: 9 zero loads | 0 LUT, -1 .. -2 cycles on FDIV / FSQRT / FPREM | microcode only | optional |
| R8 | shifter operands from the WRF only (as the multiplier, D07): the A-side data-in mux and the shifter low-word path disappear | shifter classes | -200 .. -300 (estimate) | every routine that shifts a stack-port operand directly pays a load word: FADD 28 -> 29-30 of 30 | **owner decision** (cycle cost on the add path) |
| - | not pursued: barrel structure (at its floor, 53.3), DSP48E2 for the magnitude comparator (the branch loop has no room for a DSP delay), block-RAM WRF (D04), stack writes through `result_r` (D31) | | | | |

Measurement note (2026-12-18): the individual gains do not add up (R2 + R6
= -90, R2 + R6 + R3 = -82) and the slack of the branch loop (control store
-> stack LUT-RAM read -> class bit -> condition -> branch -> control-store
address; 14 logic levels, 61 % routing) moves by about +-0.1 ns between
netlists (SX tree +0.152, arms +0.174, R6 +0.121, R2 +0.030, R3 +0.070,
R6-lite -0.066) - every combination was measured on its own
(`/work/fpuwork/synth/v2_trim_*`), none of it is attributable to a single
edit.  A real fix for that loop would cache per-register class bits instead
of decoding the raw register every cycle; not an "easy trim".

Procedure per trim (50.2 / 52.3): scratch tree
`/work/fpuwork/v2/exp/abl/<name>/rtl/fpu/{v2,tools}` selected with
`FPU_ROOT`; `tools/lint.sh`; trace comparison against the traces of the
untouched tree (`tools/run_trace.sh` over `validation/fpu/work/stim`,
`tools/cmp_trace.py` with `--cycles`: TRACE and CYCLES lines must be
identical - the trims R2-R6 change no opcode); `tools/golden.sh`; the
skill regression; three metric runs; the timing gate; then the core
synthesis for the in-context number.

### 53.6 FPU disabled = "486SX": the evidence, and the decision the owner has to make

**What the tree does today** (commit `bdc047d`): `CMD_fpu.txt` raises `#NM`
iff `CR0.EM | CR0.TS`; with `fpu_enable = 0` and both bits clear the ESC
retires as a silent no-op - `fpu_glue.v` never starts a command
(`start_cond`, `exe_waiting` carry `fpu_enable`), the read stage loads no
operand (`fpu_usable`), the write stage performs no store (`fpu_enable`),
EAX is not overwritten.  `sim/fpu/fpu_off.asm` asserts exactly this
("must leave [SWORD] = 0x5A5A"), and the commit message states the intent:
"match original ao486_MiSTer exactly".  So the behaviour the owner
observed is deliberate code, not an accident.

**What real hardware does with `EM = 0` and no FPU.**  Sources: Intel SDM
("Ordinarily, the EM flag is cleared when an x87 FPU or math coprocessor
is present and set if they are not present"; Table 9-3 recommends `EM = 1,
MP = 0` for "Intel486 SX ... without the presence of a math coprocessor")
and - the decisive one, because it is measured - OS/2 Museum, "Learn
Something Old Every Day, Part XVIII: How Does FPU Detection Work?" (Michal
Necasek, 2026-03-28; `https://www.os2museum.com/wp/learn-something-old-every-day-part-xviii-how-does-fpu-detection-work/`),
tested on an AMD Am486SX-66, a genuine Intel i486SX (S-spec SX683), an
Intel 80386DX-33 without 387, an IBM 486BL2 and a Cyrix Cx486S:

* `EM = 1`: ESC traps with `#NM` - the only *documented* mechanism, and
  what every OS relies on once it has found no FPU (Linux, DOS utilities
  and BIOSes detect the FPU with `FNINIT` + `FNSTSW` / `FNSTCW` and then
  set `EM` themselves; the hardware offers no help).
* `EM = 0` without an FPU: the 286 and later CPUs are **neither no-ops
  nor `#NM`**.  The CPU executes the ESC memory cycles itself, with an
  all-ones coprocessor data bus: `FNSTSW`, `FNSTCW`, `FSTENV`, `FSAVE`
  write (usually) `FFFFh` to memory; the 486SX also writes on `FST` and
  `FIST`; load forms validate their address and fault in protected mode;
  `FNSTSW AX` yields `FFFFh`; "the 486SX tracks FP instruction / data
  pointers and validates memory operands"; "FP instructions on the 286 and
  later are far from no-ops and may behave in surprising ways".
* **So on a real 486SX in exactly the state `fpu_diag` reports
  (`EM = 0`, `TS = 0`) FNINIT does *not* raise `#NM` either** - a
  register-only instruction simply retires.  The line "FNINIT did not
  raise #NM" is hardware-accurate.  What differs from hardware in today's
  core is the *data* side: the store forms must produce all ones (the
  status word and the control word of the diagnostic would read `FFFFh`,
  not the pre-set values) and `FSTSW AX` must load `FFFFh`.  The strings
  of `fpu_diag.asm` ("pre-set kept -> FP opcode ignored", "FPREM1
  supported -> 80387+ class") are the program's interpretation of the
  values it reads; a real 486SX prints "status word: FFFF" followed by the
  same "(pre-set kept ...)" text, and - without `EM` - the same "FPREM1
  supported" line.
* **The BIOS is not the arbiter.**  `sw/sysbios/rombios.c` (the Bochs
  legacy BIOS of the core) contains no ESC instruction at all: POST copies
  CMOS byte 0x14 into BDA 0x0410 and `INT 11h` returns it; the only
  floating-point code is the `INT 75` -> `INT 2` stub.  Whether ESC traps
  or writes ones with `EM = 0` is therefore decided by the operating
  system / program in front of the core, not by the BIOS.

**Options** (written down, not decided - owner's rule 51.1):

| id | behaviour with `fpu_enable = 0` | faithful to the i486SX | LUT cost | consequence for software |
|---|---|---|---|---|
| S1 | `#NM` iff `EM | TS` as today; the CPU performs the memory cycles of the ESC instruction with an all-ones data bus: every store form (`FST(P)` m32/m64/m80, `FIST(P)`, `FBSTP`, `FNSTCW`, `FNSTSW` m16 / AX, `FNSTENV`, `FNSAVE`) writes `FFh` bytes, every load form reads and faults like with an FPU, register forms retire | yes (measured behaviour) | the `fpu_enable` gates of the read / write stages become a write-data override (ones when disabled) - small, to be measured | every FPU probe that exists (`FNINIT` + `FNSTSW` / `FNSTCW`, "is the status word `FFFFh`?") works as on hardware; `fpu_diag` shows `FFFF` status / control words |
| S2 | `#NM` on every ESC instruction, regardless of `EM` / `TS` | **no** - the i486SX does not trap with `EM = 0` | 0 (the `#NM` condition becomes `EM | TS | ~fpu_enable`) | every FPU probe that runs without an `INT 7` handler faults (DOS utilities, `fpu_diag` itself, Linux `fpu__probe_without_cpuid` on a 486SX-type CPUID); probes only work if something installed an `INT 7` handler first |
| S3 | silent no-op as today | no (differs in the store forms) | 0 (built) | probes work by their sentinel; nothing is written |

The agent's reading favoured **S1** (it is what the silicon does and it keeps
every probe path alive); S2 is what "device not available" suggests but
contradicts the measured behaviour.  **Owner's decision (2026-12-18): S1.**
Recorded as decision **D46**:

| id | decision | rationale | rejected alternatives |
|---|---|---|---|
| D46 | **FPU disabled = 486SX without coprocessor, S1**: `#NM` iff `CR0.EM \| CR0.TS`; with both clear the CPU executes the memory cycles of the ESC instruction itself with an all-ones coprocessor data bus (every store form writes `FFh`, `FSTSW AX` loads `FFFFh`, loads read and fault as with an FPU, register forms retire).  The data is the `fpu80487` result port, reset to all ones while the FPU is disabled; `FNSTENV` / `FNSAVE` select an all-ones header / register data and skip their FPU side effects. | Measured on genuine Intel i486SX (S-spec SX683) and AMD Am486SX parts (53.6 above); the only behaviour that keeps every existing FPU probe path (`FNINIT` + `FNSTSW` / `FNSTCW`, "status word `FFFFh`") working as on hardware. | S2 (`#NM` on every ESC: not what the SX does with `EM = 0`; breaks probes without an `INT 7` handler); S3 (the silent no-op of commit `bdc047d`: no memory cycles at all, the pre-set values survive - differs from the SX in every store form). |

Two properties of the core that the protected-mode test brought to light
(pre-existing, unchanged): the **width of an interrupt stack frame follows
the gate type** (a 286 gate pushes IP / CS / FLAGS / error code as words, a
386 gate as dwords - `wr_push_length_word = ~gate386`), and the **error code
of a segment-limit `#GP` raised by the write stage is 0** (the core builds
selector error codes only for descriptor-table faults, `wr_error_code` /
`exe_error_code` / `rd_error_code`).  The test therefore uses 16-bit gates
and asserts the vector and "nothing written", not the error code.

### 53.7 Tools and environment notes of this session

* `robot` is not an executable on this machine.  Robot Framework 7.5.1
  lives in the system Python (`/usr/bin/python3 -m robot`), while the
  oss-cad-suite environment puts its own `python3` (3.11, no `robot`
  module) first on `PATH`: `make robot_fpu` fails with "No module named
  robot".  Run the suite with
  `/usr/bin/python3 build_fpu_tests.py --sim iverilog && /usr/bin/python3 -m robot --variable SIM:iverilog ... robot_fpu_suite.robot`
  (the Makefile's `robot` call needs that path on a machine where the
  binary is missing).
* `/tmp/opencode` is owned by root and not writable by the build user;
  `ROBOT_OUT` and scratch go under `/work/fpuwork/analysis/` (D20 says the
  same for everything else).
* The first web searches on the 486SX question were inconclusive
  (datasheet marketing text); the OS/2 Museum article above is the one
  with measurements on real parts.

### 53.8 Log of the changes of this phase

(appended as changes are measured and kept; a change is recorded here only
with its gates - lint, traces + cycles identical where no opcode changes,
golden gate, skill regression, three metric runs, timing gate, in-context
number.)

#### 2026-12-18 - D46: the FPU-disabled "486SX" mode executes the ESC memory cycles with an all-ones coprocessor bus

* **Owner's decision**: S1 (53.6).  **Tests first**: the mixed
  `sim/fpu/fpu_off.asm` (CPUID + "silent probe" + `EM = 1` trap, which
  asserted the old no-op) is replaced by four dedicated tests, each one
  concern - and they were run against the **old** RTL (a worktree of commit
  `bdc047d`) before the change was made:

  | test | checks | old RTL | new RTL |
  |---|---|---|---|
  | `fpu_sx_cpuid` | reset EDX `0x045B`, CPUID leaf 1 EAX `0x045B` / EDX bit 0 = 0, CR0.EM = CR0.TS = 0 after reset | PASS (already implemented) | PASS |
  | `fpu_sx_nm` | `#NM` iff `EM \| TS`: with both clear register forms retire, no trap, `FSTSW AX` = `FFFFh`; with `TS` set FNINIT / FSTSW AX / FST m32 trap (3), AX and memory untouched; with `EM` set FNINIT / FLD1 / FLDCW trap (6) | FAIL at part A (AX stays `5A5Ah`) | PASS |
  | `fpu_sx_bus` | real mode, byte-exact: FNSTSW / FNSTCW / FSTSW AX; 13 numeric stores (`FST(P)` m32 / m64 / m80, `FIST(P)` m16 / m32 / m64, `FBSTP`, `FNSTSW` / `FNSTCW` m16) write `FFh` over exactly their operand and nothing beyond; `FNSTENV` 14 / 28 B and `FNSAVE` 94 / 108 B all `FFh`; after every load form (`FLD` m32 / m64 / m80, `FILD`, `FBLD`, `FLDENV`, `FRSTOR`, `FLDCW`) and 40 register forms / constants / transcendentals the bus is still all ones | FAIL at part A | PASS |
  | `pm_fpu_sx` | protected mode: the all-ones images and numeric stores; an FPU store whose operand lies beyond the limit of its data segment raises `#GP` (handler entered) and writes nothing; the same store with `CR0.EM = 1` raises `#NM` instead, exactly once | FAIL at part A | PASS |

  Robot suite `sim/fpu` under iverilog: **19 / 19 PASS** (the 15 existing
  tests unchanged plus the 4 above).  The runner passes `+FPUOFF` to every
  test whose name contains `fpu_sx` (`FPU_OFF()` in `robot_fpu_runner.py`).
* **RTL changes** (CPU side only, plus one reset value):
  * `pipeline/pipeline.v`: new `fpu_esc_run = ~cr0_em & ~cr0_ts` feeds the
    read stage (port renamed `fpu_usable` -> `fpu_esc_run` in `read.v`,
    `read_commands.v`, `autogen/read_commands.v`): the memory cycles of an
    ESC instruction run whenever no `#NM` is pending, with the FPU present
    or not.  The former `fpu_usable` wire is gone (the execute stage forms
    its own command-path condition).
  * `pipeline/execute.v`: the state-image interlock of `exe_waiting_fpu`
    (`wr_fpu_env_busy`, an env load while the FPU is busy) is no longer
    gated by `fpu_enable` - `FNSTENV` / `FNSAVE` run in the SX mode too.
    The command path stays `exe_fpu_usable` (FPU present, no `#NM`).
  * `pipeline/write.v`: `wr_fpu_store`, `wr_fpu_env_store` and their
    execute-stage twins lose the `fpu_enable` gate - the stores run with
    the FPU disabled; `wr_env_beat_sel` / `wr_env_sub_sel` select an
    all-ones header / register beat through the unused index codes (7 and
    3) when the FPU is disabled (no multiplexer level added); the
    `WR_ENV_POST` side effects (FNSTENV's CW masking, FNSAVE's
    re-initialisation through the aux port) are skipped when disabled.
  * `autogen/write_commands.v` and `commands/CMD_fpu.txt` (kept in sync):
    `FSTSW AX` takes the result port with the FPU disabled as well.
  * `rtl/ao486/fpu/fpu80487.v`: the result register resets to
    `{80{~fpu_enable}}` - all ones while the FPU is disabled.  With the
    FPU enabled nothing changes (reset value 0, as before); no command is
    ever accepted while disabled, so the port is a constant all-ones
    "coprocessor bus".  Assumption, stated in the port comment: the OSD
    toggle (`P2oT`, an uppercase = reset-on-change item) resets the core,
    so `fpu_enable` is stable from reset on; the MiSTer framework resets a
    core when such a status bit changes.  A toggle without reset would
    leave the last result of the enabled period on the port (the system
    state is inconsistent in that case anyway: the BIOS has already
    reported the other configuration).
  * LUT cost: the data of the ordinary stores is free (a reset value);
    the state-image override uses spare index codes; the un-gating removes
    AND terms.  Measured with the full-core synthesis of 2026-12-18
    00:38-01:23 (`CoreTCL`, `make JOBS=8 all`, clean build): **55,071 synth
    LUTs (+36 against the previous build), routed 53,383 LUTs / 42,576 FFs,
    WNS +0.003 ns, TNS 0, WHS +0.010 ns, 0 errors, 0 critical warnings,
    bitstream generated** (`/work/fpuwork/analysis/core_reports_sx/`); the
    critical path is the FPU microprogram branch loop, unchanged.
* **Why `#NM` keeps its condition**: with `EM` or `TS` set the read stage
  still performs no memory cycle (`fpu_esc_run` is false) and execute
  raises the fault - the device-not-available fault precedes the operand
  faults, as before (`fpu_sx_nm`: nothing stored, nothing read).
* **Mistakes of the test work, so they are not repeated**: (1) a byte
  compare loop that kept its reference in `AL` across `add dx,ax` compared
  against 0 for the second and third range - a phantom "read-after-store
  hazard" that a bus trace disproved in one run (write the reference into
  the loop, or reload it).  (2) `mov ax,imm` leaves the upper EAX bits
  (`CR0` = `6000xxxx` on this core) - `movzx` before a 32-bit marker.
  (3) A protected-mode handler that writes its counter through a `CS:`
  override raises `#GP` itself: a code segment is not writable.  (4) A
  16-bit handler entered through a 386 gate sees dword frame entries:
  use 16-bit (286) interrupt gates for 16-bit handlers.

#### 2026-12-18 - D47: faster `f128` primitives (microcode only) + the product-half arms (RTL), + R6

* **Owner's decision (D47)**: the +174 LUTs of the two RTL product-half
  arms are accepted because the transcendental instructions gain 19-24 %;
  the performance work stops here ("unless there are simple optimisations"),
  the easy trims follow, then the MCPDIAG question (54).

  | id | decision | rationale | rejected alternatives |
  |---|---|---|---|
  | D47 | **`f128_mulAdd` / `f128_mul_prod` / `f128_mul` / `f128_add` / `f128_sub` / `f128_rpack` rewritten for speed at bit-identical results, plus two RTL arms `BSEL_PL0` / `BSEL_PH0` (product halves as plain `[63:0]` integers, +174 LUTs)** | whole instructions: FSINCOS 2140 -> 1625 cycles (-24 %), FPTAN 2237 -> 1720 (-23 %), FPATAN 1357 -> 1070 (-21 %), FYL2X 1348 -> 1096 (-19 %), results identical; the standard 80-bit arithmetic is untouched (17 / 17 / 17 / 88 cycles before and after: it never used these primitives) | microcode only (0 LUTs): the same gain minus 6-7 % (FSINCOS 1735, FPTAN 1830, FPATAN 1130, FYL2X 1156) - kept as the fallback stage; `AreaOptimized_high` (R1) |

* **Microcode** (`validation/fpu/tools/fpu_f128_ucode.py`; control store
  3,119 -> 3,202 words of 4,096; the listing of the repository tree is
  byte-identical to the validated scratch tree):
  * `f128_mul_prod`: 25 words + return -> 20 with the shifter passes
    overlapped with the multiplies (first MUL on the caller's call word,
    MUL at +3 / +6 / +9, carry digits of F1 / F2 taken on the masking
    words with the window start 132) -> **15 words** with the arms (MUL at
    +2 / +4 / +6; each half is consumed by the word that stores or
    accumulates it).  `F0 = R0` is kept now (the general paths of
    `f128_mulAdd` add it instead of recomputing it), `SF6 = (R0 != 0)`.
  * `f128_mulAdd`: exponent tests one word each (`BC_TINYB` on the raw
    exponent field, `T4 = expP` and `T0 = expP - ec` formed on the test
    words, `SF4` = effsub and `SF5` = case riding on them); case 2 (`ec >
    expP`, the hot path of `eval_poly`) keeps `d` negated in `T0` and puts
    the shifted product limbs into `T2` / `T3` / `T0`; case 1 (`expP > ec`)
    aligns C with three funnel shifts instead of `f128_shr256` (22 words)
    and adds limb by limb with the carry digits taken on the masking words.
    The fast paths are a 128-bit add / sub with the carry out of the sum and
    a 1-bit left normalisation only: case 2 sub needs `d >= 2`, case 1 sub
    `d >= 3`, `d == 0` is addition only (a subtraction with a smaller `d`
    cancels more than one bit) - everything else takes the general path.
    `T2` is scratch on all paths: `eval_poly` reloads x = {B0, B1, T2}
    every iteration.
  * `f128_mul`: merged exponent tests, clean 1-bit normalisation.
  * `f128_add` / `f128_sub`: near / mid / far alignment with three funnel
    shifts (were `f128_shr256`, 27 words on that path).
  * `f128_rpack`: normal case 5 -> 4 words.
* **RTL**: `fpu_def.v` / `fpu_core.v`: `BSEL_PL0` (code 8, the reserved
  `BSEL_SHK`) = `{4'b0, prod[63:0]}`, `BSEL_PH0` (code 11) =
  `{4'b0, prod[127:64]}` - two arms of `b_nonrb`.
* **Tools**: `fpu_isa.py`: `imm=0..7` on an `SH_SHREG` word names the SF
  for `BC_SF` / `BC_NSF` / `CIN_SF` / `CIN_NSF` (the `SH_IMM` words already
  carried the window start there); the listing accepts flags-only ALU
  words; the `BSEL_SHK` check is gone.  `gen_f128_vec.py` /
  `gen_f128_gold.cc`: two new primitives **`mulx` / `maddx`** (20,000
  vectors each by default) with edge-heavy operands - zero, subnormals of
  every magnitude, tiny / huge normals, sparse power-of-two significands,
  the addend's exponent tied to the product's - because the random
  128-bit operands never reach the special-operand paths (below).
* **Measured** (standalone `fpu80487`, `/work/fpuwork/synth/v2_*`):

  | | SX tree | microcode only | + arms | + arms + R6 (this tree) |
  |---|---:|---:|---:|---:|
  | LUTs (Default / none) | 6,093 | - | 6,267 | 6,063 |
  | WNS / WHS (7.5 ns, Default / Default) | +0.152 / +0.046 | - | +0.174 / +0.048 | +0.121 / +0.046 |
  | `mul` / `madd` / `add` / `sub` unit avg cycles | 45 / 75 / 62 / 64 | 36 / 65 / 54 / 56 | 31 / 60 / 54 / 56 | 31 / 60 / 54 / 56 |
  | `poly` unit avg cycles | 1,190 | 953 | 883 | 882 |
  | FSINCOS / FPTAN / FPATAN / FYL2X cycles | 2140 / 2237 / 1357 / 1348 | 1735 / 1830 / 1130 / 1156 | 1625 / 1720 / 1070 / 1096 | same |

  (whole-instruction cycles: `analysis/speed/profab.sh`, one instruction
  per run on the baseline tree and on the new tree, results compared.)
* **Bugs the new tests found - all in the scratch tree, fixed before the
  port, none reached the repository.**  With random 128-bit operands every
  path is "generic"; the 20,000-vector run and the `maddx` class exposed
  six real errors of the first rewrite:
  1. the borrow decision of the fast 2-limb subtraction (`borrow128` =
     bits of `P >> d` below the 128-bit frame) was taken from **the
     already overwritten `F1`** instead of `R1` - right whenever the low
     128 + d bits of the product are non-zero (always, for random
     operands), wrong by one unit for sparse / power-of-two significands
     (`1.0 * 3.0 - 64.0`, 65 ulp off).  The limb now goes to `T2`, `F1`
     stays `R1` up to the test.
  2. a normalised subnormal C has `ec = 1 - shift <= 0` and re-entered
     the `BC_TINYB` test - an infinite normalisation and a wrong exponent;
     `fma_cn` now re-forms `T0` and enters at the multiply word.
  3. `f128_norm1` clobbers `T0`: the product exponent parked there did not
     survive the normalisation of C; `expP` is re-formed from `T1` / `T2`.
  4. `fma_an` did not store the normalised exponent of a subnormal A in
     `T1` (subnormal A **and** subnormal C: exponent off by the shift).
  5. the carry-out path of the 128-bit sum built the low limb from `F2`
     in the `[63:0]` layout while the shift window expects the `[67:4]`
     copy - four bits of the second limb lost.
  6. the `d >= 128` test wrote into `T2`, the live shift amount.
  Directed reproducers: `analysis/speed/gen_borrow_vec.py` (independent
  Python golden), `analysis/speed/reg_s4/fail8b.hex`.
* **R6 taken** (53.5): `ALU_NOT` / `ALU_SE` / `ALU_BCDADJ` are not
  implemented any more (no microcode word uses them; the assembler rejects
  the codes; the adjusted A stays for `ALU_DBLBCD`).
* **Repository gates**: lint clean; `run_all_tests.sh` on the scratch tree: unit tests
  **178,000 vectors, 0 failures** (mul / mulx / madd / maddx / add / sub /
  div / normpack / to80 / redtrig / poly), opcode regression **82 / 82**
  (74 TestFloat / exact + 8 Bochs VPI), golden gate **248,048 + 284,546 +
  332,546 vectors, 0 failures** (step 7 of the script needs `sim/fpu`, which
  a scratch tree does not have - it ran in the repository); traces over the
  104 stimulus files against the SX tree's traces: **results identical on
  all 332,546 vectors**, cycle total 54,551,315 -> 43,966,817 (-19.4 %), no
  file slower; `cyc_table.py`: 8 opcodes over budget, were 11 (`FPTAN`,
  `FYL2X`, `FYL2XP1` now inside the 4x target, the rest unchanged:
  `F2XM1` 1343 -> 1052, `FSINCOS` 2152 -> 1636, six memory-form stores);
  R6 tree: unit tests 33,000 vectors 0 failures; metric runs Default /
  none **6,063 LUTs**, 1,505 FFs, 45 CARRY8, 19 DSP, 0 warnings; timing gate
  7.5 ns **WNS +0.121 ns, WHS +0.046 ns**, 0 critical warnings.
  **Ported to the repository 2026-12-18 12:40** (7 files, each verified
  identical to the scratch tree): Robot suite under iverilog **19 / 19
  PASS**; **full-core build (`CoreTCL`, `make JOBS=8 all`, clean,
  12:44-13:13): 55,124 synth LUTs (SX build 55,071), routed 53,349 LUTs /
  42,577 FFs (SX: 53,383), WNS +0.003 ns, TNS 0, WHS +0.012 ns, 0 errors,
  0 critical warnings, bitstream generated** - the critical path is the
  same FPU branch loop at the same slack.  The repository's own
  `run_all_tests.sh`, trace comparison, metric runs and timing gate:
  `run_all_tests.sh` exit 0 - "ALL v2 FPU TESTS PASSED"
  (unit 178,000 vectors, opcode regression 82 / 82, golden gate 248,048 +
  284,546 + 332,546 vectors 0 failures, `ENV_BOCHS_VALIDATION_PASS`);
  traces: 104 files, 332,546 vectors, **results identical to the SX tree
  (BAD=0)**, cycles 54,551,315 -> 43,966,817 (80.6 %), no hang; metric runs
  Default / none **6,063 LUTs** (1,505 FFs, 45 CARRY8, 19 DSP, 0 warnings),
  Default / full 5,726 (the informational `Netlist 29-101` only), Default /
  rebuilt 5,735; timing gate 7.5 ns **WNS +0.121 ns, WHS +0.046 ns**, 0
  critical warnings.  Logs: `/work/fpuwork/analysis/repo_gates/`.
  All of it is uncommitted working-tree state (like D46).

## 54. MCPDIAG "GenuineIntel" coprocessor detection - why it cannot be passed with a small change (2026-12-18)

Owner's question (53.1 item 4): the Intel Math CoProcessor Advanced
Diagnostics (`/work/MCPDIAG`, Advanced Computer Graphics 1991) reports the
AO486 with the FPU enabled as "not a GenuineIntel FPU" - can a small change
without significant LUT impact make those checks pass?  **Answer: no, not
honestly.**  The verdict is a bit-exact fingerprint of Intel's transcendental
hardware.  Working notes, tools and raw data:
`/work/fpuwork/analysis/mcpdiag/` (`MCPDIAG_analysis.md` is the full report).

### 54.1 What the program tests

`MCPDIAG.EXE` is the detection front end.  For a 386 / 486-class CPU the
probe (load image `0x3950..0x3ABD`, segment `0x1C5`) prints by code:
`<= 0` "detected **no** Intel Math CoProcessor", `1..7` "detected an
INTEL 8087 / Intel287 / **Intel387** / Intel287 XL / **i486 Family** /
... Math CoProcessor", `8..13` "**not detected a genuine** Intel Math
CoProcessor" (the IIT / ULSI / Cyrix branch).

* **T1 - the Intel fingerprint**: `FINIT; 7x FLD1; FLDPI; 7x FPATAN; FLD1;
  FXCH; FYL2XP1` gives `v = log2(1 + r)`, `r = atan(1/atan(1/...atan(1/pi)))`
  (7 nested atan).  `v == c2 = 3FFE E0D37FC33549B37B` -> code 5 ("i486
  Family"), `v == c1 = 3FFD B7E6CE7E51FC0467` -> code 3 ("Intel387").
* **T2 - clone identification** (reached only when T1 fails): with
  `CW = 137F`, `FLD x = 7FFE:8000..; FLD sc = C00D:FFFF..; FSCALE`
  (`sc * 2^trunc(x)`, an overflow); result `0010:8000..` -> 9, `+0` -> 10,
  else -1; 9 / 10 are "not genuine".
* The constants are not in the file: the program copies its data segment
  from the code segment at start-up.  `mcp_run.py` runs the real
  `MCPDIAG.EXE` under the owner's Unicorn DOS machine (`/work/CHECKIT/emu`)
  and dumps them; `tb_mcp.v` replays both sequences on the RTL.

### 54.2 Where this FPU stands

| step | this FPU (= Bochs golden, bit-exact) | correctly rounded (320-bit reference) |
|---|---|---|
| atan(1/pi) | `3FFD 9DC8562429E8B074` | `3FFD 9DC8562429E8B470` (-1020 ulp) |
| x1..x5 | `A2CC5F1BCB9012D9`, `AA929DB3C2293D10`, `FBA905D072263F52`, `CB4013E104D6E9CE`, `E656814031A6DD49` | -921, -704, -440, -248, -360 ulp |
| x6 | `3FFE D68EB86F9131F72A` | `3FFE D68EB86F9131F77E` (-84 ulp) |
| **v** | `3FFE E0D37FC33549B33A` | `3FFE E0D37FC33549B37C` |

* Intel's genuine value `c2` is **1 ulp** below the correctly rounded chain:
  the hardware is accurate but not correctly rounded here.
* This FPU is **65 ulp** away.  T1 fails; T2 gives `-inf` with OE / PE -
  the correct result of `sc * 2^(2^16381)` under round-down / masked
  (microcode path `sc_core -> sc_huge -> sc_ovf -> sc_ovf_inf`) - so the
  program prints "detected **no** Intel Math CoProcessor" (code -1).  An
  older build whose FSCALE gave `+-0` matched `e2` and printed "not
  genuine" (code 10).
* **A perfectly correctly rounded implementation also fails** (`...B37C`
  != `...B37B`).  Passing needs Intel's exact transcendental bits; the
  program holds one data point per chip class and Intel never published
  the hardware algorithms.  Hard-coding the answer would be faking, not
  emulation.  Not pursued.

### 54.3 Side finding: four reference transcendentals miss the 80387 accuracy guarantee

80387 PRM chapter 4: "The absolute value of the relative error of the
transcendental instructions is guaranteed to be less than 2^(-62)."  The
FPU is bit-exact with the Bochs golden model, so the model was measured
against a 320-bit fixed-point reference with correct rounding at every step
(`trans_survey.py`, `fingerprint.py`; 1500 random 64-bit arguments per
function on ranges the reference handles without range reduction, 4000 for
FPATAN; cross-checked through `tan` / `exp` identities):

| instruction | argument range sampled | max rel. error | / 2^-62 | max ulp | samples over the bound |
|---|---|---|---|---|---|
| FSIN | \|x\| in [2^-6, 1) | 7.5e-20 | 0.35 | 1 | 0 / 1500 |
| FCOS | \|x\| in [2^-6, 1) | 9.3e-20 | 0.43 | 1 | 0 / 1500 |
| FPTAN | x in [2^-6, 1) | 1.0e-19 | 0.47 | 1 | 0 / 750 |
| F2XM1 | x in [-1, -1/2) u [1/4, 1/2) | 2.6e-16 | 1,177 | 4,703 | 555 / 1500 |
| FYL2X | log2(x), x = 1.f * 2^e, \|e\| <= 40 | 4.9e-16 | 2,267 | 8,771 | 327 / 1500 |
| FYL2XP1 | \|x\| in [1/4, 1/2) | 8.9e-16 | 4,087 | 16,346 | 1121 / 1500 |
| FPATAN | x = 1.f * 2^e, \|e\| <= 48 | 1.8e-14 | 84,000 | 173,519 | many |

The trigonometric instructions meet the specification.  `F2XM1`, `FYL2X`,
`FYL2XP1` and `FPATAN` in `bochs/fpu/*.cc` use short truncated Taylor
polynomials (11 coefficients; FPATAN's reduced argument reaches 0.268, where
`t^23/23 ~ 2^-46`).  A fix costs no LUTs - more terms or a minimax fit per
reduced range in the microcode polynomial tables, changed in the harness's
Bochs sources in lock-step so that the VPI golden gate keeps validating DUT
against model, with the exact reference as the arbiter.  Rough cost: +8 fma
per FPATAN (~+500 cycles, +35 %), less for the others.  It changes every
affected transcendental result and it does **not** make MCPDIAG pass.
**Owner's decision; not done.**

### 54.4 Procedure notes

* `MCPDIAG.EXE` answers two prompts through DOS `INT 21h` AH = `0B` /
  `08` (not `INT 16h`), and `dosmach.py` is mid-edit (`_fill_text`,
  `_scroll_text`, `cx`, `u`, `dx`, `_attr_at` unbound): `mcp_run.py` binds
  them for its own run without touching the owner's file.
* The aux port of `fpu80487` addresses the **physical** stack registers:
  `ST(0)` is register `TOP` = `SW[13:11]`.
* `tb_trace.v` numbers vectors from 1 (`vec=N` is line N of the stimulus),
  `gen_f128_vec.py` shards print only the first failures - re-run the saved
  shard files with `+MAXPRINT=50` to see them all.
* The f128 result format is the exact value **truncated** to 81 significant
  bits (64 + 17 of the low limb): no rounding at all.

## 55. Next task (owner, 2026-12-18): LOG / EXP / ATAN to the accuracy of the Intel hardware, speed recovered

**Owner's request**: "lets make LOG, EXP, ATAN Intel compatible and even if it is
much slower and if you can optimize with little extra LUT usage ... plan a
solution for it, so that it can be slower if needed, but try also to improve
its performance if possible with a little extra LUT usage, lets say up to
200-300 LUTs".  **Owner's decisions on the plan (D48)**: target = the
accuracy class of the hardware (<= 1 ulp of exact; bit-equality with Intel
silicon on every input is not attainable by design, 55.1); order = Phase B
(fused Horner loop, bit-exact) -> Phase A (converged polynomials) -> Phase C
(radix-4 division, <= +300 LUTs); the landing of D47 / R6 is completed
first.  Working copy of the plan with the raw data:
`/work/fpuwork/analysis/plan_log_exp_atan.md`, measurements in
`/work/fpuwork/analysis/mcpdiag/` (`trans_survey.py`, `bochs_*_grid.cc`).


### 55.0 Facts the plan rests on (all measured this session)

| | error of the current reference (= this FPU, bit-exact) | cause |
|---|---|---|
| F2XM1 | 2.6e-16 rel. (1,177x the 2^-62 bound) | `t = x*ln2` on the whole domain (\|t\| <= 0.693), degree-15 Taylor series |
| FYL2X | 4.9e-16 (2,267x) | `t = (m-1)/(m+1)`, \|t\| <= 0.172, 9-term odd Taylor series |
| FYL2XP1 | 8.9e-16 in the random survey; 1.6e-15 at x = -0.29 (up to 15,000 ulp low) | same series, \|t\| <= 0.172 for negative x |
| FPATAN | 1.8e-14 (84,000x; up to 173,519 ulp) | 11-term odd Taylor series on a reduced argument that reaches 0.268 |
| FSIN / FCOS / FPTAN | <= 1 ulp | meets the bound |

* 80387 PRM ch. 4: relative error of the transcendental results < 2^-62.
* Real Intel hardware is accurate but not correctly rounded: MCPDIAG's genuine i486/387
  fingerprint is 1 ulp below the correctly rounded atan chain; this FPU is 65 ulp away.
* The reference code is shaped after old Intel parts on purpose ("Pentium uses only 68-bit
  precision M_PI", `BETTER_THAN_PENTIUM` off) - but its polynomials are far too short.
* Where the cycles go today (new microcode, typical operand): F2XM1 ~1,000, FYL2X ~1,100,
  FYL2XP1 ~1,140, FPATAN ~1,400, FPTAN ~1,580, FSINCOS ~1,490, FDIV 84 (80487: 73).
  `eval_poly` is 50-63 % of each transcendental; one Horner step = 17 loop words + a
  general-purpose `f128_mulAdd` (~60 cycles) = ~78 cycles per coefficient.
* The iterative unit is radix 2 (one quotient bit per cycle): 82 steps per f128 division.
* The constant table (block RAM, 128 x 192 bit) has 41 free slots; the longer polynomials
  need about +19.

### 55.1 What "Intel compatible" can mean

* **Achievable: the accuracy of the hardware.** Every result of F2XM1, FYL2X, FYL2XP1 and
  FPATAN within 1 ulp of the exact value over the full domain (the manual only promises
  2^-62 ~ 2-4 ulp). Where Intel's own result is correctly rounded we match it exactly;
  where Intel is 1 ulp off (as on MCPDIAG's chain) we are 1 ulp away from the silicon.
* **Not achievable by design: bit-exact equality with Intel silicon for every input.** The
  hardware algorithm is proprietary and the parts are not correctly rounded; nobody
  reproduces all their results without the silicon. Optional later step: a corpus measured
  on a real Intel part (the owner's boards) to quantify the agreement and to keep as a
  regression target. MCPDIAG's "GenuineIntel" fingerprint will not pass either way.

### 55.2 Phase A - accuracy (microcode + reference model, 0 LUTs)

* **A1 exact reference**: extend the 320-bit fixed-point reference (exists for the reduced
  ranges) to the full domains: exp2 with integer-part split, log2 with mantissa / exponent
  split, atan with octant reduction; vector generator with exact expected values and
  max-error statistics per function.
* **A2 converged polynomials** (approximation error <= 2^-72, so the evaluation in the
  81-bit f128 engine and the final rounding dominate -> <= 1 ulp):

  | function | range of the series argument | terms needed (Taylor) | today | alternative |
  |---|---|---|---|---|
  | F2XM1 | \|t\| <= 0.693 | 22 | 15 | halve the range with 2 squarings: 17 terms + 2 multiplies |
  | FYL2X / FYL2XP1 | \|t\| <= 0.172 | 13 | 9 | finer mantissa reduction (table): 8 terms + 2 ops |
  | FPATAN | \|t\| <= 0.268 | 19 | 11 | 4-entry tan table: 8-10 terms, same reduction ops |

  Coefficients: minimax fits at 200+ bits (Python, no new tools) - saves 1-2 terms.
  The argument reductions themselves stay as they are (they define the x87 ranges).
* **A3 golden model in lock-step**: the harness's Bochs sources get the same tables,
  `libx87gold.a` is rebuilt, the VPI golden gate keeps checking DUT == model; the exact
  reference is the arbiter for both.
* **A4 acceptance**: max error <= 1 ulp vs exact on >= 100k random + directed inputs per
  function (full domain, subnormals, all rounding modes and precisions); the 2^-62 bound
  met with margin; all existing gates unchanged.

### 55.3 Phase B - speed (microcode, 0 LUTs): the fused Horner step

* A loop form of the fma for `eval_poly` / `OddPoly` / `EvenPoly`: x stays resident in
  {B0, B1, T2} (the fast `f128_mulAdd` paths keep T2, their scratch limb moves to F0),
  no special-operand tests inside the loop, result written straight into the accumulator
  operand, 4-5 words of loop control instead of 17.
* Target ~40-50 cycles per coefficient (now ~78); to be confirmed by the first prototype.
  All eight transcendentals use the loop.
* First milestone is bit-exact: with today's polynomials the results must stay
  trace-identical (only cycles change) -> validated with the existing trace / golden gates
  before Phase A changes any result.

Expected cycles after A + B (estimates):

| instruction | today | after A + B | note |
|---|---:|---:|---|
| FPATAN | ~1,400 | ~1,300-1,500 | 19 accurate terms instead of 11 |
| FYL2X | ~1,100 | ~950-1,050 | 13 accurate terms instead of 9 |
| FYL2XP1 | ~1,140 | ~1,000-1,100 | same |
| F2XM1 | ~1,000 | ~1,000-1,200 | 22 accurate terms instead of 15 |
| FPTAN / FSINCOS | 1,580 / 1,490 | ~1,250 / ~1,150 | unchanged polynomials, cheaper loop |

i.e. accurate results at about today's speed; finer reductions (A2 alternatives) can
take another 10-20 % off later.

### 55.4 Phase C - the LUT budget (<= +300, RTL)

* **C1 radix-4 division step in the iterative unit** (division mode; FPREM / FSQRT stay
  radix 2): f128_div 113 -> ~72 cycles, FDIV 84 -> ~47 (80487: 73), FSQRT 94 -> ~53
  (80487: 83-87); FYL2X and FPATAN -3..-4 % each (one division in the reduction), the
  trigonometric reduction -16 cycles. Estimated +150-250 LUTs (3:1 subtrahend multiplexer
  on the 137-bit step + digit selection; the three DSP48E2s stay). The unit is outside the
  critical branch loop, so the timing risk is low. Measured on a scratch tree like R1-R6;
  dropped if it costs more than the budget or the timing gate.
* **Not proposed**: a second multiplier (the fma is latency-bound, not throughput-bound),
  radix 8, extra registers (the loop needs none).

### 55.5 Order, gates, risks

1. Phase B first (pure win, bit-exact, lowest risk), then A (results change, needs the
   reference), then C (RTL). Each on a scratch tree with the usual gates: lint, traces
   (B: identical results), golden gate, unit tests, Robot suite, three metric runs,
   timing gate, full-core build; recorded in FPU_LUT_reduction.md.
2. Risks: (a) the fused Horner step is an estimate until prototyped - measured first;
   (b) FYL2X's relative error near x = 1 needs care (log2(x) -> 0): the series in
   t = (m-1)/(m+1) is well conditioned, verified by the exact reference; (c) control
   store: the loop routine + longer tables fit (3,202 of 4,096 words, 41 free slots);
   (d) results of the four instructions change -> traces against older builds differ in
   the low bits by design (documented).

## 56. Phase B landed (2026-12-19): the fused Horner step `fms` - microcode only, results unchanged

Scope of D48 / 55.3.  `eval_poly` keeps the reference's arithmetic literally
(`r = f128_mulAdd(r, x, arr[k])`, 81-bit significands) but runs the common
case in a dedicated loop: 30 words per Horner step instead of 17 loop words +
the general `f128_mulAdd` (~60).  No RTL change, no LUT change; control store
3,202 -> 3,287 words of 4,096.

### 56.1 What changed (`validation/fpu/tools/fpu_f128_ucode.py` only)

* **Loop format.** x stays in B for the whole loop; T1 = expA + expB - 0x3FFE,
  T2 = expB - 0x3FFE (the result exponent of a step is then one add), T4 = k+1
  for the coefficient being processed, C0 is loaded pre-shifted to [63:0]
  (opfile hi limb >> 4), C1 stays in the frame.  7 control words per step:
  address, decrement, two addend loads (the second forms sign(r)*sign(x), the
  call word XORs in the addend's sign = effective subtraction), the call
  (which also issues the first multiply), the return word (tests SF7), the
  step counter.
* **`fms` (Level 3).** Compares the exponents and forms the 128-bit product
  with the pipelined multiplier at the same time (MUL#1 on the call word, three
  more every other word, product halves read in the windows where they are
  valid), shifts it by d with the funnel shifter (one SHREG write per limb; the
  register saturates, so every d >= 1 gives correct limbs - no d >= 64 case),
  adds the addend limb by limb, cuts the result to the 81-bit significand of
  the reference after the normalisation and writes it straight into A.
  Frames: low limbs at [67:4] (the carry digit of their sum is the carry flag),
  high limbs at [63:0] (that digit enters as the carry-in, the carry out of
  the 128-bit sum is bit 64 of the sum = the sign flag of `{F3}<<3`, and the
  1-bit left normalisation is the sign flag of the high-limb word).
  Sticky: R0 + R1 in one register, `|jam|` as carry-in, the masked low nibble
  of the shifted limb through SFOP_ANY4 on the mask word.
* **Fallbacks, all to proven code.** Case 1 (expP >= ec) and a subtraction
  with d == 1 (may cancel more than one bit) leave through `fms_slow` to the
  general `f128_mulAdd`, which returns through the loop's return word; SF7 = 1
  routes to `ep_slow`, which converts Z back into the loop format (a zero or
  subnormal intermediate switches to the old loop).  A zero or subnormal x
  (entry test) runs the old loop unchanged.
* **Tests.** New unit primitive `polyx` (6,000 vectors: |x| up to 16, exactly
  1, zero, subnormal, tiny, 64-bit-only significands) because the `poly`
  generator draws |x| < 0.5, which never leaves the fast path: it hid every
  fallback bug during bring-up.  `polyx` covers, per 300 vectors: sub path
  2,100, 1-bit left shift 333, carry out of the 128-bit sum 39, general
  fallback 104 (case 1: 54, d == 1 sub: 50), old loop for zero / subnormal x.

### 56.2 Results (identical to the landed tree everywhere)

| | before | after | |
|---|---:|---:|---|
| unit `poly` (n = 15), cycles avg / max | 882 / 2,226 | 550 / 559 | 3,000 vectors, 0 fail |
| F2XM1, x in [2^-68, 1) (polynomial path) | 1,335 | 664 | -50 % |
| FSINCOS | 2,140 | 1,202 | -44 % |
| FPTAN | 2,237 | 1,297 | -42 % |
| FPATAN | 1,357 | 858 | -37 % |
| FYL2X | 1,316 / 1,348 | 912 / 897 | -31 / -33 % |
| standard math (FMUL, FADD, FSUB, FDIV, FSQRT, FPREM1, FSCALE, FRNDINT) | | unchanged | |

Gates (repository tree, 2026-12-19):

* `tools/run_all_tests.sh`: decode audit, lint, unit 184,000 vectors / 0 failures
  (`poly` 3,000, `polyx` 6,000), opcode regression 82 / 82 (74 TestFloat/exact + 8 Bochs
  VPI, 1,190,739 vectors), Bochs VPI golden gate 332,546 / 0, env-image pass - "ALL v2
  FPU TESTS PASSED".
* Traces against the previous tree (104 files, 332,546 vectors): results identical
  (BAD = 0).  Cycles per class of 6,000 vectors: F2XM1 3,478,267 -> 1,809,819 (-48.0 %),
  FSIN 5,018,703 -> 2,915,150 (-41.9 %), FCOS 4,904,848 -> 2,839,302 (-42.1 %), FSINCOS
  9,129,828 -> 5,021,671 (-45.0 %), FPTAN 9,360,901 -> 5,316,799 (-43.2 %), FPATAN
  5,485,339 -> 3,858,965 (-29.7 %), FYL2X 6,231,267 -> 4,277,229 (-31.4 %), FYL2XP1
  4,484,669 -> 2,989,334 (-33.4 %); the other 96 classes have identical totals.
* Standalone metrics unchanged (microcode only): 6,063 / 5,726 / 5,735 LUTs; timing gate
  7.5 ns WNS +0.121 ns, WHS +0.046 ns, 5,774 routed LUTs, 0 critical warnings.
* Robot suite: 19 / 19 PASS.
* Full core (CoreTCL, `make JOBS=8 all`): synthesis 55,139 LUTs (52,835 logic + 2,304
  memory; D47 55,124), 46,878 FFs; **WNS -0.080 ns at clk_sys 7.5 ns** (219 failing
  endpoints, TNS -6.119 ns), WHS +0.013 ns - before +0.003 ns.  See 56.4.

### 56.3 Procedure notes (rules of the core re-learned the hard way)

Twelve defects were found and fixed during bring-up, each by the same method:
an exact Python model of the reference step (trunc81(r*x + c) with integers)
compared against the hardware's A / T1 after every step of a traced vector.
The first eleven were invisible to the stock unit test (|x| < 0.5).

1. The ALU is 68 bits: the carry flag is the carry out of bit 67.  A 64-bit
   limb's carry digit is the C flag only when the limb sits at [67:4]; a
   carry-in adds 1 at bit 0, so the limb that receives the digit must sit at
   [63:0].  A limb at [66:3] puts the digit on bit 67 where no flag sees it.
2. Shifter windows: `SH_IMM` stores imm + 68 as the window start (imm in
   [-68, 59]); a cross-limb funnel whose window starts below 68 needs a negative
   imm (= start - 68).  SHREG is the window start itself, saturated to 255 from
   136 on.  A positive imm never brings bits of the B operand into bits [63:0].
3. `call3` / `call4` return to call + 1.  A taken call4 skips the next word on
   entry and returns to it: that word must be valid in both flows (here: the
   common return word); anything needed only on the fast path goes before the
   call.
4. Flags: with FL the `sf=` ops and the S / C conditions see the word's own
   result; BC_SF and the Z condition read the registered flags (no same-word Z
   test).  A word with FL = 0 leaves the registered flags of the previous word -
   a test on the next word must come from the right word.
5. One immediate per word, shared by the ALU, the shifter and the `sf=`
   source selectors; one register write per word (a `shen` capture is not a
   register write); `a=` feeds the shifter as well as the ALU (ALU_B ignores
   it for the ALU, so it can name the shifter operand).
6. The carry digit of a limb can be taken with the immediate shifter
   ({ZERO, limb} >> 64) instead of SHREG = 132 when the ALU is ALU_B and the
   limb is in the B register field.
7. The debug testbench prints the registers two cycles behind `next` (the
   address being fetched): read row k as "state before word next(k-2)
   executes".
8. The old loop's step counter convention (k + 1, zero after arr[0]) has to be
   restored after a general step, together with SF7 = 0.

### 56.4 Full-core timing: WNS -0.080 ns (was +0.003 ns) - needs the owner's decision

The 219 failing endpoints are the FPU's own single-cycle loop: register file (block RAM
`uw_reg`) -> opfile output -> ALU carry chain -> flags -> opfile-write multiplexer ->
shift-amount / flag registers (`shpw`, `shpwn`, `sfr`), 16-20 logic levels, 6.86-7.28 ns
data path with 64-69 % routing; plus register file -> next read address.  These are the
same path classes that were the worst of the D47 build (+0.003 ... +0.046 ns); this
placement is 50-80 ps slower on them.  The standalone FPU timing is unchanged (+0.121
ns) and the synthesis delta is +15 LUTs (entry decode of the new labels), so the
microcode did not change the datapath: the core's 133 MHz closure has been marginal
since D47 (+0.040 -> +0.003 ns) and turns negative with this netlist.  The flow already
runs ExtraTimingOpt / AggressiveExplore / post-route phys_opt.  Options: (a) accept that
the 133 MHz menu setting is not closed by 0.08 ns (132 MHz closes); (b) pipeline the
register-file -> shift-amount path in the RTL (a real RTL change; some microcode moves
with it); (c) relax the constraint.  Not touched here - D48 is microcode and model
only.  The Phase A microcode (57) measures the same (-0.080 ns: the control store is block
RAM, the microcode does not change the netlist).  Resolved by the RTL restructures of 58:
WNS +0.001 ns in the repository flow, the FPU's worst path at +0.065 ns, the design limited
by CPU paths.

## 57. Phase A landed (2026-12-19): LOG / EXP / ATAN within 1 ulp of the exact value - minimax tables and three corrections of the reference (microcode + golden model, 0 LUTs)

Scope of D48 / 55.2.  The results of F2XM1, FYL2X, FYL2XP1 and FPATAN
change by design; the golden model and the microcode move in lock-step;
an exact 384-bit fixed-point reference (`analysis/phaseA/pa_check.py`,
integer series only) is the arbiter for both.  The other four
transcendentals and all standard math are bit-identical.

### 57.1 What the reference really did (exact reference, 200,000 inputs x 4 rounding modes per function)

| | before (= this FPU, bit-exact) | worst case | not correctly rounded (RN) |
|---|---:|---|---:|
| F2XM1 | 2.6e-16 = 4,810 ulp | \|x\| -> 1 (degree-15 Taylor on the whole range) | 3.5 % |
| FYL2X | 8.9e-16 = 16,393 ulp | mantissa next to 1 or to sqrt 2 (\|u\| -> 0.1716) | 27.6 % |
| FYL2XP1 | 8.8e-16 = 15,403 ulp | x just below sqrt 2 - 1 (delegates to FYL2X) | 14.6 % |
| FPATAN | 5.0e-14 = 901,034 ulp | reduced argument at its end (0.286; the random survey of 55 had seen 1.8e-14) | 13.7 % |

With good polynomials three properties of the reference ALGORITHM itself
became the limit (measured with the +1-term tables, before the fixes):

| path | error (RN) | cause |
|---|---:|---|
| FYL2XP1, \|x\| >= 1/8 ("big argument") | **7.59 ulp** (12.5 in the directed modes) | `extF80_add(a, 1.0)` rounds 1 + x to 64 bits before FYL2X runs |
| FPATAN, x < 0 | **0.98 ulp**, 13-46 % of those inputs not correctly rounded, **1.46 ulp** in the directed modes | theta is rounded to 80 bits, then pi - theta is formed and rounded again with the 64-bit pi (0.46 ulp constant error); the sign of y is applied after the rounding |
| F2XM1 / FYL2XP1, tiny argument (\|x\| < 2^-68 / 2^-70) | 0.564 / 0.507 ulp | integer paths with 67-bit ln 2 / 1/ln 2 constants (2^-67.7 / 2^-68.8) |

### 57.2 What changed

**A1 - minimax tables** (`tools/fpu_minimax.py`, pure Python Remez in the
RELATIVE error norm, 320-bit fixed point; `harness/bochs_golden/fpu_pa_tables.h`
is the single source: the Bochs overlay includes it and `fpu_ucode.py`
builds the operand file image from it):

| table | terms (before) | slots | relative error (81-bit engine) | in ulp of 64 bits |
|---|---:|---|---:|---:|
| exp (F2XM1) | 16 (15) | 0..15 | 2.4e-22 = 2^-71.8 | 0.0045 |
| ln (FYL2X, FYL2XP1) | 10 (9) | 16..25 | 5.3e-23 = 2^-74.0 | 0.0010 |
| atan (FPATAN) | 12 (11) | 32..43 | 2.7e-22 = 2^-71.6 | 0.0050 |

One Horner step more per instruction (+30..41 cycles).  With the OLD term
counts the minimax tables alone give 0.22 / 0.14 / 0.28 ulp - 20,000x
better than Taylor at zero cost; 17 / 11 / 13 terms reach the floor of the
81-bit evaluation (2^-77) but gain nothing visible (the engine rounds at
2^-80 and the result at 2^-64), so they were not taken.  Ranges: exp on
|t| <= ln 2, log on |u| <= (sqrt 2 - 1)/(sqrt 2 + 1) = 0.1716, atan on
|x| <= (4 - sqrt 3)/(1 + 4 sqrt 3) = 0.286 (the (x sqrt 3 - 1)/(x + sqrt 3)
reduction at x = 1/4; 55 assumed 0.268).  pi (float128) went to slot 30
and the float128 1/ln 2 replaced the 128-bit constant of slot 85.

**A2 - FPATAN rounds once.**  Model: `if (aSign) x = pi - x` in float128
and the sign of y on the float128 value, then one `f128_to_extF80`.
Microcode: the old tail (round to 80-bit, negate, +-pi in 80-bit: 22
words) became 14: flags from OF_T4, `SF0 = bSign`, aSign -> `f128_sub(OF_PI,
OF_T0)`, `f128_to_extF80`, pop.  Side effect: in the directed modes the
sign of y now precedes the rounding (the magnitude used to be rounded, so
negative results of quadrant IV rounded the wrong way), and theta = 0
with x < 0, y > 0 gives +pi (the old code gave -0 there).

**A3 - FYL2XP1's big argument exact.**  Model: `fyl2x_core(f128_add(a,
1.0), ...)`; the FYL2X core takes a float128 operand (the 64-bit form of
FYL2X gives bit-identical results, the exponent lowering for a
significand >= sqrt 2 is the same operation).  Microcode: 35 words of
80-bit add / round / overflow handling became 11 (two `f128_normpack`,
`f128_add`, entry `fyl2x_core_x`); the core no longer zeroes A1.

**A4 - tiny arguments through the f128 engine.**  F2XM1: one
`f128_mul(x, ln2)` (2^x - 1 = x ln2 (1 + < 2^-69)); FYL2XP1:
`(x / ln2) * y` - x / ln 2 first, because a subnormal float128
INTERMEDIATE must not be an operand of the second multiply (softfloat
raises DE for a subnormal operand, the FPU's f128_mul does not).
Operands enter as `softfloat_normRoundPackToF128(sign, exp - 0x10, sig, 0)`
= the FPU's `f128_normpack` (exact for denormals; softfloat's
`extF80_to_f128` of this build turns an extF80 denormal into a float128
denormal 2^112 times too small).  New entry `f128_to_extF80_tiny`: the
conversion without the DE that `f128_to_extF80` raises for a subnormal
float128 (x87 sets DE for denormal OPERANDS; the old integer paths set no
DE for a tiny result) - so the flags of the two paths are exactly what they
were.  The helper `mul128_by64_norm` and the slots 83 / 89 / 94 are unused
now.  Control store 3,287 -> 3,247 words.

Harness: `harness/bochs_golden/overlay/{f2xm1,fyl2x,fpatan}.cc` (derived
from the pristine Bochs files by `mk_overlay.py`, applied by
`build_gold.sh`); unit primitive `poly` / `polyx` evaluate the 16-entry
table (n = 16); `tb_dbg_uc.v` referenced converter signals that left the
RTL with R6 / D47 (fixed); Robot `fpu_trans1` expects the new golden values
of FYL2X(3, 2) and FYL2XP1(0.5, 1).

### 57.3 Results

Accuracy of the final model (= the FPU, DUT == model on every gate vector)
against the exact reference, 200,000 random + directed inputs per function
and rounding mode (full domain, denormals, near every reduction boundary,
near +-1 / sqrt 2 / the tiny thresholds):

| function | max error RN | not correctly rounded | max error, directed modes | before |
|---|---:|---:|---:|---:|
| F2XM1 | **0.513 ulp** | 0.22 % | 1.010 | 4,810 ulp |
| FYL2X | **0.500 ulp** | 0.007 % | 1.0007 | 16,393 ulp |
| FYL2XP1 | **0.500 ulp** | 0.08 % | 1.0009 | 15,403 ulp |
| FPATAN | **0.504 ulp** | 0.03 % | 1.0046 | 901,034 ulp |

Per path (RN): every path of every function is <= 0.504 ulp except
F2XM1's tiny path (0.513, the neglected t^2/2 term).  (The directed modes
cannot be below 1 ulp by definition.)  The 80387 manual's bound
(2^-62 relative = 4.6 ulp) is met with a factor 250.

Cycles (Phase B -> Phase A, same operand): F2XM1 polynomial path 664 ->
705 (+41; some operands +75..+126 where the new coefficients push Horner
steps onto the general multiply-add fallback); FPATAN 858 -> 889, x < 0
+86; FYL2X +30; FYL2XP1 big argument +83..+95, tiny 104 -> 177; FSINCOS +4
and FPTAN +2 (the conversion entry is two words longer).  Still far below
the pre-Phase-B counts (F2XM1 1,335).

Repository, after the port: `tools/run_all_tests.sh` - ALL v2 FPU TESTS PASSED
(unit 184,000 vectors / 0 failures, 74 of 74 TestFloat-exact opcode files + 8
of 8 transcendental Bochs-VPI files, golden gate 248,048 / 284,546 / 332,546
vectors with 0 failures, environment image); Robot 19 / 19; metric runs
6,063 / 5,726 / 5,735 LUTs (identical to Phase B - the control store is block
RAM, microcode does not change the netlist); timing gate WNS +0.121 / WHS
+0.046 ns; full core 55,139 LUTs, WNS -0.080 ns (unchanged from Phase B, see
56.4 and 58).

Traces against the Phase B tree (`cmp_trace.py`, 104 files): 100 files
identical including cycle counts; FSIN / FCOS / FSINCOS / FPTAN have identical
results and +0.2 .. +0.4 % cycles (the conversion entry is two words longer);
the four corrected opcodes differ in the low bits by design
(`analysis/phaseA/cmp_ulptrace.py`, 6,000 vectors per class): F2XM1 143
results (Phase B's error up to 352 ulp), FYL2X 472 (16,394 ulp), FYL2XP1 173
(9.2e12 ulp), FPATAN 450 (940,349 ulp); cycles +15.5 / +4.6 / +10.7 / +4.9 %.
`stim_allopcodes` differs in 10 lines, all one FPATAN vector under RC =
toward -infinity (y a denormal, x = -(2 - 2^-63) 2^6484): the exact value is
pi - 2^-22869, whose correctly rounded 80-bit result is `C90FDAA22168C234`;
Phase A returns it, Phase B returned `...C235` because it subtracted from the
pre-rounded 64-bit pi.

### 57.4 Bring-up notes (found by the single-vector microcode trace, `tools/dbg_uc.sh`)

1. `f128_to_extF80` takes its operand in Z ({F0, F1, T4}) and the sign in
   SF0 - not A / SF1 (z_to_a is not needed and SF1 is ignored).
2. `of_load_b(<constant>)` destroys B: an operand that a later step needs
   from B must go to the operand file first (both new paths store b128 in
   OF_T0 / OF_T1 before loading a constant).
3. `f128_sub` is A - B: pi must be in A (of_load_a), theta in B.
4. The flags of FPATAN live in OF_T4.exp and the f128 routines overwrite
   the SF flags: bSign is read again after the subtraction.
5. softfloat's `extF80_to_f128` does not normalise extF80 denormals; the
   exact construction is `softfloat_normRoundPackToF128(sign, exp - 0x10,
   sig, 0)` (checked bit-identical on 2,658 normal operands, exact round
   trip for denormals of every magnitude).
6. Pre-existing property of the reference, left as is: FYL2X, FYL2XP1
   (not tiny), FPATAN and the trigonometrics raise DE when the 80-bit
   RESULT is denormal (`f128_to_extF80` of a subnormal float128); x87
   raises DE for denormal operands only.  The new tiny paths avoid it;
   a cleanup for the others would be the same 4-word entry.

## 58. Full-core timing (2026-12-19): where the 133 MHz really goes, and the depth cuts after the control store (T-fx)

Owner (D48): the full core has to close at 133 MHz; "consider the microinstruction register and
fetch pipeline, or find a way to reduce the fan-out on that section, even if it takes some LUTs, as
a last resort".  After Phase B / Phase A the full core is at WNS -0.080 ns (56.4).  Everything
below was measured on the Phase A netlist; the section ends with what the cuts reach
(58.5) and what they cannot reach (58.6).

### 58.1 What fails in the full core, exactly

`report_timing -max_paths 600` on the routed full core (7.5 ns domain): 531 of the 600 worst
endpoints are FPU-internal, and **every one of them starts at the control-store BRAM output**
(`uw_reg_*`, 16 RAMB36E2).  By endpoint:

| endpoints | count | levels | worst | what the path does after the control store |
|---|---:|---:|---:|---|
| `uw_reg_*` address (store address) | 134 | 14-17 | -0.080 | operand select (6 LUT) -> carry chain -> zero flag behind a second carry chain -> condition -> address; or: stack port -> class bits -> 5-level condition tree -> address |
| `shpw_reg` / `shpwn_reg` D | 14 | 19-20 | -0.079 | ALU -> write data -> 57-bit saturation compares -> compare / subtract -> register |
| `sfr_reg` D (sign flags) | 8 | 19 | -0.078 | ALU -> zero flag chain -> SFOP multiplexer -> register |
| stack file `WE` (16 banks) | 252 | 14 | -0.053 | stack port / WRF -> class test -> 5-level condition tree -> flag -> accumulator -> "unmasked" -> "suppressed" -> enable |
| tag word / `adr_tab` CE | 19 | 14 | -0.045 | the same cone |
| WRF data `DP/I`, `SP/I` | 61 | 12-14 | -0.062 | stack port -> data-in -> shifter (4 stages, sticky chain 6 more) -> write mux -> file; or operand select -> adder -> write mux |

The other 69 are ao486 paths at -0.063 .. +0.097 (58.6).

Three numbers explain the size of it:

* **the control store output costs 2.1 ns before any logic**: BRAM clock-to-out 1.02 ns (the clock
  reaches the BRAM column 0.25 ns later than the slices - every FPU path carries a -0.25 ns clock
  skew) and the fan-out net of a select bit (fo = 440) 0.84 .. 0.98 ns;
* **a logic level costs 0.38 ns in the core** (logic 2.1-2.9 ns, routing 4.4-4.8 ns of a 7.3 ns
  path): the FPU's 1,146 slices are interleaved with CPU logic over 39 columns x 107 rows
  because the device is **98.2 % full of CLBs (8,661 of 8,820; 76 % LUT utilisation)**.  Compactly
  placed (standalone) the same netlist needs 940 slices and has +0.121 ns;
* the budget after skew (0.25) and uncertainty (0.074) is about 14-15 logic levels.

### 58.2 What does not help (measured)

| experiment | LUTs | result |
|---|---:|---|
| A1: ALU B operand as one flat 32-way `casez`, kept | +344 | standalone WNS +0.056 (baseline +0.121): the operand cone got 0.37 ns shorter, the write-file paths through the kept tree got longer |
| A2: explicit LUT6 / MUXF7 / F8 tree | +538 | standalone -0.065 |
| Pblock for the FPU (29 x 50 resp. 29 x 70 slices, full-core builds, otherwise unchanged) | 0 | +0.013 / +0.002, 0 failing endpoints: the FPU is honoured (8,486 of 8,798 slice cells inside) - and the **CPU** paths are then the ones at +0.013 .. +0.017.  Compact placement is not the lever |
| fabric microinstruction register / fetch pipeline | - | dropped earlier: the branch conditions would have to be known a cycle ahead (delay slot or misprediction flush); the microcode timing would change |
| duplicated control store (BRAMs are free: 78 unused) | 0 | does not reduce the fan-out of a select bit: every one of its 440 loads is a first-level LUT input of the 68-bit wide multiplexers; only duplicated consumers would |

Standalone WNS as a function of the restructures below scatters by +-0.12 ns between builds of
structurally similar netlists (6,010 .. 6,194 LUTs gave -0.075 .. +0.225); the standalone flow
cannot rank them, only the full core can.

### 58.3 What helps: the T-fx restructures (all bit-exact)

Every one is a pure re-association of combinational logic - results AND cycle counts identical
(trace comparison against the Phase A traces, 58.4).  They were developed as exact-anchor text
replacements applied in this order (scripts kept with the analysis, not in the repository:
`/work/fpuwork/analysis/tfix2/{core,core2,core3,core4,top}.py`):

| # | file | change | path class |
|---|---|---|---|
| T2 | `fpu_core.v` | zero flag of the adder from its operands: the sum is all zeros iff `{x[66:0]\|y[66:0], p[0]} == {p[67:1], cin}` with p = x ^ y - a 68-bit compare next to the carry chain (kept) instead of a zero test behind the adder result | store address, sign flags |
| T3 | `fpu_core.v` | `shpw` / `shpwn` are formed from the registered shift amount at use (comparators and subtractor after the register, ready before the microword selects the source); `shreg_set` keeps the reset state "no shift" | shift-amount registers |
| T4 | `fpu80487.v` | condition multiplexer split by the timing class of its sources: the 26 operand-derived codes (stack ports, WRF, live tags) are the explicit entries, the register-derived tree is the default | stack WE / tag CE / TOP |
| T4b | `fpu80487.v` | the operand-derived codes as an AND-OR over a kept one-hot decode of the condition code: a late signal passes the term LUT and two OR levels (the case statement is five levels deep as synthesised) | the same |
| T6 | `fpu80487.v` | stack control as a one-level function of the late inputs: every exception flag is `fcond & k` with k early, so `X & ~supp = ~c_ie & ((X & ~r & ~k) \| ((X & ~r) & ~fcond))`; the C bits of a compare are never suppressed | stack WE / tag CE / TOP |
| T7 | `fpu_core.v` | the data-in pass selected first: the shifter output crosses one LUT into the WRF | WRF data |
| T8a | `fpu_core.v` | `ra_sh` taken directly from `din_a` (kept; it was merged into the shared A-data-in LUT with the capture / xtmp paths) | WRF data via the shifter |
| T8b | `fpu_core.v` | the barrel stages kept as written (one 4:1 LUT level each): the low-word source select is no longer folded into stage 2 - **fewer** LUTs than the folded netlist | WRF data via the shifter |
| T9 | `fpu_core.v` | shift-amount saturation as one compare: the value fits when its upper 57 bits all equal the sign bit (kept), the select of the saturated value folded into the tree | shift-amount register |
| T10 | `fpu_core.v` | sticky bit as a tree parallel to the barrel: block n < w[8:2] contributes all bits, block w[8:2] its low w[1:0] - 3 levels from the input instead of 7 (4 stages + the chain after stage 1) | WRF bit 0 |
| T11 | `fpu_core.v` | `is_adder` is a select of the write multiplexers (no `alu_r` level; the wire stays for the debug bench) | ALU result -> WRF / I-O |
| T12 | `fpu_core.v` | the data-in source split off the B-operand multiplexer (kept): data-in tree and BSEL tree in parallel, one LUT where they meet | ALU with a data-in operand |

### 58.4 Verification and cost

Regressions (scratch trees, the repository scripts with the DUT argument): 82 opcodes (74
TestFloat / exact + 8 transcendental Bochs VPI, 1,190,739 vectors) and the Bochs golden gate
(stim / spec / trans, 332,546 vectors) pass with 0 failures for the final set and for both
subsets of it; two bugs were caught by them before any build:
T6 had the exception masks folded into the flag terms (masked exceptions never set their status
bit) and gated the C bits of an invalid compare; T2's compare was misaligned by one bit
(`p[66:0]` instead of `p[67:1]`).

| set | LUTs | FFs | CARRY8 |
|---|---:|---:|---:|
| Phase A (baseline) | 6,063 | 1,505 | 45 |
| T2 T3 T4 T6 T7 T8 T9 | 6,010 | 1,493 | 51 |
| + T4b T11 | 6,047 | 1,493 | 51 |
| + T10 T12 (final) | 6,194 | 1,493 | 51 |

Repository gates after the port (`validation/fpu/tools`, logs in
`/work/fpuwork/analysis/repo_gates_T`):

* `run_all_tests.sh`: ALL v2 FPU TESTS PASSED - unit 184,000 vectors / 0 failures, 74 of
  74 TestFloat-exact + 8 of 8 transcendental opcode files, golden gate 248,048 / 284,546 /
  332,546 vectors with 0 failures, environment image;
* traces against the Phase A tree, `cmp_trace.py --cycles`: **FILES = 104, BAD = 0,
  332,546 vectors** - results and cycle counts identical;
* metric runs 6,194 / 6,252 / 6,257 LUTs, 1,493 / 1,495 / 1,495 FFs (Phase A: 6,063 /
  5,726 / 5,735; the kept nets also cost what the cross-boundary optimisation of the
  flattened flows used to save);
* standalone timing gate WNS +0.225 / WHS +0.042 ns (Phase A +0.121 / +0.046);
* Robot CPU+FPU suite 19 / 19;
* full core, repository Makefile flow: 55,298 LUTs after synthesis (+159), WNS +0.001 ns,
  0 failing endpoints (58.5).

### 58.5 Results in the full core

Seven full-core builds of this session (7.5 ns domain, routed; "worst FPU" / "worst CPU" =
slack of the worst path ending in the FPU / in the rest of the core):

| RTL | flow | WNS | failing endpoints | worst FPU class | worst CPU path |
|---|---|---:|---:|---|---|
| Phase A (56.4) | Makefile | -0.080 | 219 | store address **-0.080**, shift-window regs -0.079, sign flags -0.078, WRF data -0.062, stack WE -0.053 | -0.063 |
| Phase A | copy, FPU Pblock 29 x 50 | +0.013 | 0 | +0.029 | +0.013 |
| Phase A | copy, FPU Pblock 29 x 70 | +0.002 | 0 | +0.009 | +0.002 (five CPU paths within +0.017) |
| T2 T3 T4 T6 T7 T8 T9 (6,010 LUTs) | copy, FPU Pblock 29 x 50 | +0.032 | 0 | store address +0.034, WRF data +0.064 | +0.032 |
| + T4b T11 (6,047 LUTs) | copy, plain | +0.015 | 0 | WRF bit 0 through the sticky chain +0.015, store address +0.043 | +0.027 |
| + T10 T12 = **all twelve** (6,194 LUTs) | copy, plain | +0.001 | 0 | WRF data **+0.065**, store address **+0.122**, stack write enable >= +0.3 | **+0.001** (TLB -> cache paths: every one of the worst 8 paths of the design is in the CPU) |
| all twelve | **repository Makefile flow** | **+0.001** | **0** | WRF data +0.065, store address +0.122, register data >= +0.298, stack write enable >= +0.396 | **+0.001** (`tlb_inst/linear_reg[15]` -> `cache/ram_addr_reg[14]`, 16 levels) |

The repository build (55,298 LUTs after synthesis, +159) reproduces the last candidate build
exactly - the copied-project flow with the defaults of the repository project is the
repository flow.  Hold: WHS +0.009 ns.

What the cuts reach: the FPU's worst class moves from -0.080 to +0.065 ns (store address
-0.080 -> +0.122; stack write enable -0.053 -> >= +0.3) and no FPU path is among the
worst paths of the design any more - in three builds with different placements the FPU
stayed at or above +0.034.  What they do not reach: the WNS of the design, which is now
wherever the CPU's 19-25-level paths land in a given placement (+0.001 .. +0.032 here,
-0.063 .. +0.017 in the builds without the cuts).

### 58.6 What the FPU cannot fix

In every full-core build of this session the ao486 core had paths within +-0.07 ns of zero in the
7.5 ns domain - 19 to 23 logic levels, e.g. `global_regs_inst/glob_descriptor_reg[10]` ->
`refetch_fifo_inst/prefetch_fifo_inst/usedw_reg[*]/CE` (-0.063), `write_inst/wr_cmd_reg[1]` ->
`icache_inst/isimple_fifo/mem_reg/DINBDIN` (+0.013), `write_register_inst/cs_cache_reg[55]` ->
`decode_regs_inst/decoder_reg[56]/D` (+0.015), -> `prefetch_fifo_inst/mem_reg/RAMA/WE` (+0.017),
`glob_param_1_reg[3]` -> `tlb_inst/state_reg[0]/D` (+0.016).  The full-core WNS will stay within
about +-0.1 ns of zero whatever the FPU does; the remaining lever is in the CPU core or the
constraint (7.5 -> 7.6 ns = 131.6 MHz would give +0.1 ns).


## 59. BIOS coprocessor detection on the board (2026-12-20): the byte that was wrong, and two new gates

### 59.1 The owner's report

`boot0.rom` md5 12cb662262f8fb83e105dce3dff4489f, built by the owner from `sw/sysbios/rombios.c`
with the POST probe of the previous session, FPU enabled in the OSD: "BIOS still reports that no
math coprocessor is installed".  The deployed ROM is right: the probe sits at FE222, POST calls it
at FE143 with DS = 0, the call site is the equipment-word store.

### 59.2 Root cause: bit 1 of the wrong byte

The equipment word is 40:0010; its bit 1 (math coprocessor) is bit 1 of the **low** byte
40:0010.  The routine updated the byte 40:**0011** - bit 1 of that byte is bit 9 of the word,
the serial-port count field.  So the probe most probably found the coprocessor, and the word
said "none installed, one more serial port" (POST later ORs the detected serial ports into
bits 9..11 as well).  The Robot test `fpu_bios_detect` mirrored the mistake (preset `mov byte
[0x0411],0x04`, expected 06) and passed while checking the wrong thing: a test written from the
same misreading as the code proves nothing.

### 59.3 What changed in the BIOS (`sw/sysbios/rombios.c`)

Only the POST routine `math_coprocessor_detect`: bit 1 of byte 0x0410 is kept / cleared (CMOS 0x14
bit 1 as before).  56 bytes in as86, identical to the nasm encoding; it sits in the gap
FE21F..FE2C2 after the POST's `int #0x19` and the NMI handler at FE2C3 is untouched.  The
coprocessor is asked once, at POST; `int11_handler` at F84D stays the original eleven bytes that
return the word 40:10.  INT 11h is called often and must stay a plain memory read.

An INT 11h handler that asked the coprocessor on every call (`smsw` / EM|TS gate, `fnstsw ax`)
was implemented and tested during this session and removed again on the owner's instruction
("no point of asking the coprocessor on every call, that is a waste of performance, just do the
POST and use that value").  Consequence accepted with it: a coprocessor switched on in the OSD
after the last reset is reported as absent until the next reset.

The owner's build of the final source: `sw/sysbios/boot0.rom` md5 e9f285ac186be486410eb1f4a1e6e5a8
(routine addresses 0x0410, original INT 11h handler, gap after the routine zero).  `releases/boot0.rom`
is still the 12-01 build.

### 59.4 Tests (`sim/fpu`, Robot 21 / 21 under iverilog)

`fpu_bios_detect` / `fpu_sx_bios_detect` replay the POST routine and read the equipment **word**
40:10: preset to 0023h (as if CMOS 0x14 claimed a coprocessor) it stays 0023h with the FPU and
becomes 0021h without it (the stale bit is cleared); AX = 0023h / FF21h, BX = 02FFh / 00FDh.  The
CMOS write of the routine needs port I/O the testbench does not have and is the same `out 70h` /
`in 71h` the POST already uses.

Two traps met while a live INT 11h test existed - both cost an hour and stay valid for any image
that touches the IVT:

1. *Test code must not sit in the IVT.*  Images start at CS:0 and keep 0..1Fh free (INT 7 at
   1Ch).  A test that also writes IVT[11h] at 44h..47h overwrites its own code at 44h+, and the
   core executes the modified bytes exactly: `a3 00 23` became `a3 68 00` (`mov [0068h],ax`),
   `8f 06` became `00 00` (`add [bx+si],al`), then the real `02 23` (`add ah,[bp+di]`).  A retire
   trace and a bus trace showed stores to 0068h and 0BEEFh and AX = EB00h - the picture of a
   fetch / prefetch bug; the untouched MiSTer core (b63a33e) behaves identically.
2. `smsw ax` is `0f 01 /4` (E0), `lmsw ax` is `0f 01 /6` (F0).  With `0f 01 e8` (/5) the core
   loaded CS with garbage.

### 59.5 Two gates that did not exist before

* **Second simulator (xsim, RTL):** 21 / 21 PASS (`robot_fpu_runner.py --sim xsim`; `make
  robot_fpu_xsim` needs `ROBOT_OUT` somewhere writable).  No event-ordering race between always
  blocks that iverilog would hide.
* **Post-synthesis netlist, functional simulation:** `ao486` synthesised out of context with the
  file list of `CoreTCL/scripts/add_ao486_sources.tcl` (xczu3eg-sfvc784-1-e, 2 min),
  `write_verilog -mode funcsim`, then the test images in xsim on a testbench derived from
  `tb_robot_fpu.v` without hierarchical references (`-L unisims_ver -L unimacro_ver`, `glbl` as
  second top): 21 / 21 with the expected values.  `make netsim` in `sim/fpu` (`netsim/README.md`).
  xsim keeps its invocation state in the working directory - parallel runs need one directory
  per test (a first parallel run silently executed one image 18 times).

  The full-core project netlist was checked for the same thing the other way round: the 15
  RAMB36E2 + 1 RAMB18E2 of `fpu80487` and the 3 RAMB36E2 of `fpu_opfile` carry the control store
  and the tables (same INIT_xx content as the standalone build) - an empty `$readmemh` was a
  candidate for a dead FPU on the board.

### 59.6 Board hypotheses closed in this session

* Write-stage FP store race (single-beat stores take the live result port): with the Avalon
  side holding the store (`+STALL`), the next ESC sits in execute with `cmd_start = 0` until the
  write stage retires - the port cannot be overwritten.
* Interrupt during an FPU instruction: vector FFh raised at 22 different cycle offsets around
  `faddp` (four instruction sequences before it) - every FP instruction executes exactly once,
  results and cycle counts unchanged.
* Timing as the cause of "all CPU clocks": the design's worst path is the TLB -> cache path of
  the CPU in the 7.5 ns domain (+0.001 ns), the FPU's worst class is +0.065 ns; at 15 MHz no
  margin of this design can be consumed.

### 59.7 What is still open, and what the owner can do on the board

| Symptom | State after this session | Next experiment on the board |
| --- | --- | --- |
| INT 11h reports no coprocessor | fixed (59.3); owner's build e9f285ac... has it | deploy it, run `CHECKIT/fpubench/fpu_diag.com`: "INT11h equipment" must show bit 1; the OSD FPU state at the last reset decides |
| CheckIt MATH SPEED 0.05x (emulator fallback) | the log predates the compliant FPU (19 Dec); CheckIt's own probe is the POST sequence | rerun CheckIt; the rating must be in the 486DX range |
| 3DBench FPU test "sometimes fails", benchmark speed varies | not reproduced in RTL, xsim or the netlist | `fpu_diag.com` and CheckIt ten times at 133 / 90 / 15 MHz; note the OSD FPU state at the last reset |
| Quake `Draw_Pic: bad coordinates` at the first game frame | `Sbar_DrawPic` / `M_DrawPic` / the deathmatch overlay use constant coordinates, so `vid.width`/`height` or a `gfx.wad` lump header is corrupt by then; only `Draw_Pic` / `Draw_SubPic` raise it | (1) OSD "80487 FPU: Off" (Quake then needs its emulator), (2) "L1/L2 Cache: Off", (3) a non-VESA mode, (4) the instrumented `draw.c` in `/work/fpuwork/analysis/quake_dbg/draw_diag.patch`, which prints x, y, pic size, vid size and the picture pointer |

## 60. Whole-system simulation of the Senhor core and the real cause of the board report (2026-12-20)

### 60.1 Where the owner stood

POST-only BIOS (59), his build e9f285ac186be486410eb1f4a1e6e5a8 on the board, FPU on in the OSD:
`fpu_diag.com` still said "INT11h equipment: NOT PRESENT" under DOS, while "status word: (cleared by
FNINIT -> FPU executed)" said the coprocessor answered.  Robot, xsim and the netlist gate all said
"installed".  Something ran differently in the real machine than in the hand-written image.

### 60.2 The vehicle: `nand2mario/ao486-sim` with the Senhor core

<https://github.com/nand2mario/ao486-sim> is a Verilator whole-system simulation of the ao486 core
and the PC around it (PIC, PIT, DMA, RTC, PS/2, VGA, IDE with an image file, memory model) that
boots the Bochs BIOS into MS-DOS 6.22 and shows the VGA output in an SDL2 window - written to bring
up the ao486 port to the Tang Console.  (The z486 project of the same author has a similar
simulator plus an 86Box lockstep co-simulation; z486 is a different CPU, only its method and its
86Box reference library are reusable for ao486.)

Working copy: `/work/fpuwork/analysis/ao486sim/` (`verilator/Makefile.ours`):

* the **core RTL is compiled unchanged** from the repository (`rtl/ao486` incl. `fpu/`, `rtl/cache/
  l1_icache.v`, `sys/dbg_capture.v`, the two sim stubs of `sim/fpu`); `system_ours.sv` - the
  simulator's own top, not the core - carries the `fpu_enable` input and read-only observation taps
  (`tap_retire`, `tap_wr_eip`, `tap_eax`..`tap_gs`, `tap_eflags`, `tap_cr0`, `tap_intr_done/vec`,
  `tap_fpu_sw/cw/top/busy`, `/* verilator public */`) for the lockstep host to come;
* headless: a 160-line SDL2 stub (`sdl_stub/`), keyboard scripting (`--type <frame>:<text>`),
  `--no-fpu`, `--dump-text`; Verilator 5.045 from oss-cad-suite, build 2.5 min with `-j 0`;
* `fpu_ucode.hex` and `fpu_opfile.hex` must be in the run directory (`$readmemh` is resolved
  against the cwd at run time; a missing file is a `%Warning` and an empty control store);
* `tb.system->...` is Verilator's read-only shadow of the hierarchy (good for the taps); inputs
  are set on the top object (`tb.fpu_enable`);
* disks: `dos6.vhd` is a raw image (MBR, one FAT16 partition at LBA 63); `cosim/fat16put.py`
  adds a file to its root directory (no root, no mtools here).

Run: `./obj_dir_ours/Vsystem --headless --mem 0x410 boot0.rom boot1.rom dos6.vhd` - POST writes to
40:10 appear in the log; the DOS prompt is reached at sim time 149M (about 7 min, 0.4M sim units
per second single-threaded).

### 60.3 What the real BIOS showed

With the owner's ROM the POST probe wrote `01h` ("absent") in the whole-system simulation too -
the board's behaviour reproduced.  A trace of the coprocessor during the probe (`fst2vcd`,
`cosim/vcdcy.py`, `cosim/vcdgen.py`):

| instruction | sw after | note |
| --- | --- | --- |
| `fninit` (as assembled) | 0001 | IE raised, nothing reset |
| `fldz` | 3801 | TOP = 7 |
| `fldz` | 3001 | |
| `fcompp` | 4001 | C3 = 1 |
| `fninit` (as assembled) | 4001 | **unchanged** |
| `fstsw ax` | AX = 4001 | ZF = 1 -> absent |

The sequencer fetched store word 243 for the "fninit": the dispatch word of the DF E0-E7 group
for rm = 3, and it branches to **address 0 - the invalid-operation routine** (DONE + FIE, then
FX_END).  Which is correct hardware behaviour: **FNINIT is `DB E3`** (FINIT is `9B DB E3`); **`DF E3`
is a reserved escape opcode** and an 80487 answers it by raising IE and doing nothing.  The POST
routine of session 22 / 59 had `db 0xdf, 0xe3 ;; fninit` - my encoding error.  The Robot test used
nasm's `fninit`, which assembles to `DB E3`, so it tested the right instruction and passed while
the ROM carried the wrong bytes.  Everything the owner reported follows: the probe never reset the
coprocessor, C3 survived, INT 11h said absent - while `fpu_diag`'s nasm-assembled `fninit` under
DOS worked.

The RTL stays as it is (reserved DF E1-E7 -> IE).  Two things changed:

* `sw/sysbios/rombios.c`: `db 0xdb, 0xe3` for both FNINIT of the POST routine.  The owner's build
  binary-patched with the two bytes: `bios_fpu/boot0_fninit_fix.rom`, md5
  b600690506dc4f5dbbddad0600e3d832.  Whole-system simulation of that ROM: POST writes **03h**
  with the 80487 on, 01h with it off (`--no-fpu`).  **Owner, on the board: "fpu_diag now reports
  `INT11h equipment: PRESENT`".**
* the test runs the ROM's bytes: `build_fpu_tests.py` extracts the coprocessor instructions of
  `math_coprocessor_detect` from `rombios.c` into `bios_probe_bytes.inc` (generated, ignored by
  git) and stops if they are not `fninit fldz fldz fcompp fninit fstsw ax sahf`.  Negative
  control - the old bytes in the same test: AX = 4021h, BX = 00FDh, word 0021h ("absent").
  Robot 21 / 21; the suite also passes with the core's L1 caches enabled (`+CACHEON`, a testbench
  variant; the FPU images had only ever run cache-disabled before).

The run mode is in the repository as `sim/fullsystem/` (nothing of ao486-sim is stored:
`setup.sh` fetches it at the pinned commit 65549e7 and applies `patches/main.cpp.patch`,
`patches/ide.cpp.patch`; `make_system_ours.py` derives the wrapper with the taps;
`Makefile.ours` builds; `post2txt.py`, `mkbootimg.sh`, `fat16put.py` help).  Manual for
all of this: `AO486_FPU_debug_manual.md` (repository root).

The fastest check is the bootable `CHECKIT/fpubench/fpu_diag.img` (`make diag`; same
source as the DOS .com): as a hard-disk image in the simulator it needs POST plus the
program, about 5 minutes wall time, and reports through port 80h.  On the RTL with the
fixed BIOS: BIOS ROM probe present (DB E3, byte 40:10); INT 11h 0023h bit 1 SET; CMOS
0x14 = 03h; CR0 EM = TS = 0; FNSTSW AX 0000h; POST probe absent in 0 of 256 runs;
status word cleared; control word 002Ah matches; FPREM1 executed.

### 60.4 The remaining board line was a bug in the old diagnostic

Old `fpu_diag.com`, control-word test: `mov ax,[cw_read]; call puthex4; cmp ax,0x002A; jnz
.cw_no` - and `puthex4` returned with AX masked to its low nibble (`and ax,0xF` before the last
digit, never restored): AX = 000Ah, the compare always failed, and the line printed the correct
number followed by "(control word unchanged -> FP opcode ignored)".  The other tests compared
against memory, so only this one misfired.  `fpu_diag.asm` v3 (2026-12-20): AX-preserving
printers, memory compares, raw values (FNSTSW AX, the POST sequence 256 times under DOS, control
word), ROM variant check, CR0 gate, every character also written to port 80h so a simulator or a
POST-code log captures the report.

### 60.5 The lockstep idea (owner)

Run the core in lockstep with a reference instruction-set model, checking after every instruction,
without changing the core.  Feasible with what exists now: z486_MiSTer's `verilator/cosim/`
builds 86Box's CPU core (branch `z486-cosim` of `nand2mario/86Box`, with its softfloat x87) into
`libcosim86.a` behind a small API (`cosim86.h`: step one instruction, memory and I/O through
callbacks, 1200 lines of glue); the RTL supplies I/O and VGA read data, interrupt vectors, DMA
writes and page-walk A/D updates, so peripheral differences show as hangs, not divergences.  For
ao486 the host side has to be written against the taps of `system_ours.sv` (retire strobe, CS and
EIP after the instruction, GPRs, EFLAGS, segment registers, memory and I/O writes, taken
interrupts).  Not started; the two board reports of this session were explained without it.

## 61. 2026-12-27 - Cyclone V port of the same RTL: three structural changes, bit-exact (Quartus Prime Lite 20.1)

Recorded here because they touch the RTL of this design; the measurements, the
fitter / constraint work and the clock policy of the MiSTer port are in `FPU_notes.md`
("2026-12-27" and "2026-12-27 (later)").  Owner's frame: minimal to moderate
modifications, no loss of x87 binary compatibility, no significant ALM increase,
directives valid for Altera and Xilinx alike.

| change | where | why | Xilinx |
| --- | --- | --- | --- |
| stack file and WRF: `ramstyle = "mlab, no_rw_check"` in the Altera branch of `FPU_RAM_DIST` | `fpu_def.v` | Quartus built 4,096 registers and 8:1 / 16:1 multiplexers (its message: "uninferred due to unsupported read-during-write behaviour"); with `no_rw_check` it infers asynchronous-read MLABs.  The same-address read-during-write returns the old value in the MLAB too (the cell changes at the clock edge, the read port is asynchronous) - checked on the fitted netlist over the stimulus with 10,000 stack and 470,000 WRF such events | unchanged (`ram_style = "distributed"`) |
| `(* keep *) wire [3:0] f_aadr_q = f_aadr;` / `f_badr_q` in front of the WRF read ports | `fpu_core.v` | the WRF read address is the microinstruction register; Quartus absorbed it into the RAM, the control store lost its registered output and became logic (12,680 ALUTs).  The kept wire stops that.  `(* keep = "true" *)` (the spelling of the T-fx keeps) is ignored by Quartus 20.1; `(* keep *)` is honoured by Quartus and Vivado | a kept net alias in front of a LUTRAM address: no logic change; re-run the 7.5 ns gate when the port next builds |
| control store in two block RAMs by consumer - `store_a`: NEXT..FL, IMM / IMS, STKA..FX, CLS..FALL (83 bits); `store_b`: AADR..SHB, SHAMT..SFOP, WDSEL (61 bits); `uw` reassembled from the registered outputs; the image `fpu_ucode.hex` is read into `store_img` and split at initialisation by bit slices | `fpu_seq.v`, `FUC_SA_*` / `FUC_SB_*` bounds in `fpu_def.v` | the fitter spreads one memory over several M10K columns; the bits the sequencer and the stack control read now come from blocks that sit together (+1.9 MHz standalone).  Layout, hex, microcode, cycles unchanged | two RAMB36 groups (16 x 4096 x 9 total, +0..1 tile); `tools/tb_f128.v` reads `store_img` |

Not taken (measured, no gain beyond the +-0.3 ns seed noise of the whole core): a class
file (operand classes stored with the stack data), the stack address table without its
adder, `AUTO_LCELL_INSERTION OFF` (0.4 MHz standalone, nothing in the core), the T-fx
keeps made Quartus-effective, LAB location assignments from a standalone fit (the
synthesiser names nodes differently in context; the Lite edition has no LogicLock, no
partitions).

Result on the MiSTer device: standalone 50.4 MHz (seed 2) / 49.6 (seed 1) on the full
clock; inside the whole core the 80487 closes **47.4 MHz** on the full clock (the repository
project, final tree, seed 1: +0.42 ns; seeds 1..3 of scratch copies +0.13 / +0.32 / +0.85
ns) and
runs on clk / 2 for the CPU clocks above 47 MHz; 50 MHz
on the full clock is 0.25..0.75 ns short in the core.  Whole core 38,083 ALMs (91 %) with
the git HEAD speed build (the register / multiplexer build was 39,639 = 95 %).
