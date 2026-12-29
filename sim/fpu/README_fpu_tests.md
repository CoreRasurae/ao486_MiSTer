# CPU+FPU Integration Simulation (`sim/fpu/`)

Simulation-only CPU+FPU integration suite (never listed in `files.qip` or `CoreTCL`).
Exercises the `AO486_Senhor` CPU (`rtl/ao486`, `rtl/cache`, `rtl/common`) with the
microcoded 80487 FPU (`rtl/ao486/fpu`) in both **real mode** and **protected mode**,
under either **Icarus Verilog (`iverilog`)** or **Vivado `xsim`**,
and - as a third gate - on the **post-synthesis netlist** (`make netsim`, see [netsim/README.md](netsim/README.md)).

## Running

```bash
# Icarus Verilog (44 tests via Robot Framework; ROBOT_OUT must be writable)
source /work/oss-cad-suite-linux-x64-20260213/oss-cad-suite/environment
cd sim/fpu
make robot_fpu

# Vivado xsim (same 44 tests via Robot Framework)
source /opt/Xilinx/Vivado/2020.1/settings64.sh
cd sim/fpu
make robot_fpu_xsim

# Single test directly
python3 build_fpu_tests.py --sim xsim      # or --sim iverilog
python3 robot_fpu_runner.py --sim xsim --test pm_fpu

# Third gate: the same images on the post-synthesis netlist (Vivado, ~9 min)
source /opt/Xilinx/Vivado/2020.1/settings64.sh
make netsim                 # details: netsim/README.md
```

## Test cases

- `smoke.asm`      - CPU-only AX store/load/read-back smoke test
- `fpu_m32.asm`    - FST/FLD/FADD m32
- `fpu_m64.asm`    - FST/FLD/FADD m64
- `fpu_m80.asm`    - FLD/FSTP tword
- `fpu_int.asm`    - FILD/FISTP m32/m64
- `fpu_status.asm` - FSTSW AX and FSTSW m16
- `fpu_regs.asm`   - register-only FADDP/FADD/FMULP/FDIV ST1,ST0
- `fpu_bios_detect.asm` / `fpu_sx_bios_detect.asm` - the BIOS POST coprocessor probe (`sw/sysbios/rombios.c`,
  the coprocessor instructions come from the generated `bios_probe_bytes.inc`, i.e. they are the bytes of the ROM;
  `math_coprocessor_detect`, the FPU detection sequence `finit/fldz/fldz/fcompp/finit/fstsw ax/sahf`): bit 1 of the
  equipment word 40:10 (its low byte) is kept when the FPU is enabled and answers, cleared when it is not
- `fpu_sx_cpuid.asm` - FPU disabled (`+FPUOFF`, 486SX without coprocessor): reset EDX and CPUID `0x045B` / `EDX=0`, CR0 without EM / TS
- `fpu_sx_nm.asm` - FPU disabled: ESC raises `#NM` (INT 7) iff `CR0.EM` or `CR0.TS` is set (a pending `#NM` comes before any operand access: nothing stored, nothing read); with both clear the register forms retire
- `fpu_sx_bus.asm` - FPU disabled, `EM=TS=0`: the CPU runs the ESC memory cycles itself with an all-ones coprocessor bus - every store form writes `FFh` over exactly its operand (`FST(FP)` m32/m64/m80, `FIST(P)`, `FBSTP`, `FNSTSW`, `FNSTCW`, 14/94/28/108-byte `FNSTENV`/`FNSAVE`), `FSTSW AX` loads `FFFFh`, the load forms leave no trace (byte-exact)
- `pm_fpu_sx.asm` - FPU disabled in protected mode: all-ones images and stores; an FPU store past a segment limit raises `#GP(selector)` and writes nothing, `CR0.EM=1` turns it into `#NM` first
- `fpu_cpuid.asm`  - FPU enabled (486DX mode): reset EDX & CPUID `0x0415`/`EDX=1`, Linux `fpu__probe_without_cpuid()`, Linux FDIV bug check, `FWAIT` `#NM` with `CR0.MP=1, CR0.TS=1`
- `fpu_trans1.asm` - F2XM1, FYL2X, FYL2XP1, FPATAN as 80-bit results (Bochs golden)
- `fpu_trans2.asm` - FSIN, FCOS, FSINCOS (`ST(0)=cos, ST(1)=sin`), FPTAN as 80-bit results (Bochs golden)
- `pm_test_lib.inc` - flat GDT + `PM_ENTER` / `PM_DATA` helper
- `pm_cpu.asm`     - protected-mode entry, selectors, PE, 32-bit ops/stack
- `pm_fpu.asm`     - m32/m64/m80/status FPU workload after PM entry
- `fpu_hazard.asm` - FSTSW AX writeback, independent BX/CX reads, FSTSW-m16 → load ordering
- `fpu_irq.asm` - the FPU instruction stream under a rain of interrupts: the testbench (`+IRQRAIN`) requests
  `INT 3Fh` with a period sweeping 3..235 cycles (the handler only counts, about 3200 interrupts are accepted);
  24 iterations each of the MCPDIAG sequence (`FLDPI/FLDLG2/FDIVP/FLD m80/FCOM`), of `FPATAN` and of the
  store forms `FSTP m32` / `FSTP m80`, with the stack (TOP and the condition codes) checked after every ESC - an
  interrupt must neither make an ESC run twice (it used to be launched behind an accepted interrupt, flushed by
  the exception unit and re-executed after IRET - MCPDIAG's Environment Test burn-in) nor lose one; about 80 s
- `fpu_env.asm`    - real-mode 16-bit & 32-bit `FNSTENV`/`FSTENV`/`FLDENV`/`FNSAVE`/`FSAVE`/`FRSTOR` (14B/28B/94B/108B, all 8 stack registers)
- `pm_fpu_env.asm` - protected-mode 32-bit (Linux `struct fregs_state`) & 16-bit `FNSTENV`/`FLDENV`/`FNSAVE`/`FRSTOR`
- `pm_fpu_page.asm` - Linux 6.x boot-time FPU sequences of an 80486DX (no CPUID) in protected mode **with paging on**: the kernel's
  `fpu__probe_without_cpuid()` (`fninit; fnstsw m16; fnstcw m16`), the legacy `fregs_state` path (`frstor` of the init image, `fnsave; fwait; frstor`)
  and the FDIV check - the page translation of the FPU memory cycles (2026-12-28)

The last 15 cases repeat the FPU images with the **80487 on clk / 2** (`--half`, testbench
`+FPUHALF`);
The results are those of the full-clock images; `robot_fpu_runner.py --half` runs any image
in that mode.

`--cacheon` (testbench `+CACHEON`, 2026-12-28) runs any image with the core's L1 caches enabled -
the bench had tied `cache_disable = 1`; the board's default is L1/L2 Cache = On.

Three more cases run `pm_fpu_page` on the full, the half and the irregular clock.

Four more cases run the auxiliary-port images and `fpu_regs` / `fpu_m80` with the **80487 on
an irregular clock** (`--irreg`, testbench `+IRRFPU`): the testbench drives the divider's
enable with random 1..2-cycle stretches and a random start, so the FPU clocks on arbitrary
core edges - clk, clk / 2, clk / 3, any phase.  The CPU <-> FPU interface is the request /
acknowledge handshake of `rtl/ao486/fpu_link.v`
