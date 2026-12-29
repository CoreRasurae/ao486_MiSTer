*** Settings ***
Library           Process
Suite Setup       Build FPU test images

*** Variables ***
${DIR}            ${CURDIR}
${SIM}            iverilog

*** Keywords ***
Build FPU test images
    ${r}=    Run Process    python3    ${DIR}/build_fpu_tests.py    --sim    ${SIM}
    Log    ${r.stdout}
    Should Be Equal As Integers    ${r.rc}    0

Run FPU test
    [Arguments]    ${name}
    ${r}=    Run Process    python3    ${DIR}/robot_fpu_runner.py    --sim    ${SIM}    --test    ${name}
    Log    ${r.stdout}
    Should Be Equal As Integers    ${r.rc}    0

Run FPU test, 80487 on clk / 2
    [Arguments]    ${name}
    ${r}=    Run Process    python3    ${DIR}/robot_fpu_runner.py    --sim    ${SIM}    --test    ${name}    --half
    Log    ${r.stdout}
    Should Be Equal As Integers    ${r.rc}    0

Run FPU test, 80487 on an irregular clock
    [Arguments]    ${name}
    ${r}=    Run Process    python3    ${DIR}/robot_fpu_runner.py    --sim    ${SIM}    --test    ${name}    --irreg
    Log    ${r.stdout}
    Should Be Equal As Integers    ${r.rc}    0

*** Test Cases ***
CPU real-mode AX store/load smoke
    Run FPU test    smoke

FPU m32 load/store and memory add
    Run FPU test    fpu_m32

FPU m64 load/store and memory add
    Run FPU test    fpu_m64

FPU m80 load/store
    Run FPU test    fpu_m80

FPU integer m32/m64 conversions
    Run FPU test    fpu_int

FPU status word memory transfers
    Run FPU test    fpu_status

FPU register arithmetic
    Run FPU test    fpu_regs

BIOS POST math coprocessor probe reports the 80487 as installed
    Run FPU test    fpu_bios_detect

BIOS POST math coprocessor probe reports no coprocessor with the FPU disabled
    Run FPU test    fpu_sx_bios_detect

FPU disabled 486SX identifies as 486SX in EDX and CPUID
    Run FPU test    fpu_sx_cpuid

FPU disabled 486SX raises NM iff CR0.EM or CR0.TS
    Run FPU test    fpu_sx_nm

FPU disabled 486SX runs ESC memory cycles with an all-ones coprocessor bus
    Run FPU test    fpu_sx_bus

FPU enabled 486DX CPUID, Linux probe, FDIV check, and FWAIT NM
    Run FPU test    fpu_cpuid

FPU transcendentals F2XM1/FYL2X/FYL2XP1/FPATAN
    Run FPU test    fpu_trans1

FPU transcendentals FSIN/FCOS/FSINCOS/FPTAN
    Run FPU test    fpu_trans2

CPU protected-mode entry and selectors
    Run FPU test    pm_cpu

FPU memory workload in protected mode
    Run FPU test    pm_fpu

FPU AX writeback and FSTSW-m16 ordering
    Run FPU test    fpu_hazard

FPU instruction stream under a rain of interrupts: no ESC executes twice
    Run FPU test    fpu_irq

FPU real-mode 16/32-bit FNSTENV FLDENV FNSAVE FRSTOR
    Run FPU test    fpu_env

FPU protected-mode 16/32-bit FNSTENV FLDENV FNSAVE FRSTOR
    Run FPU test    pm_fpu_env

# ---- the same images with the 80487 on clk / 2 (every CPU clock above 47 MHz, ao486.sv): the CPU-side
# handshakes of the half clock (command request held until busy, auxiliary writes presented
# until an FPU clock edge has taken them, FNSAVE image writes one per FPU edge)
80487 on clk / 2: FPU m32 load/store and memory add
    Run FPU test, 80487 on clk / 2    fpu_m32

80487 on clk / 2: FPU m64 load/store and memory add
    Run FPU test, 80487 on clk / 2    fpu_m64

80487 on clk / 2: FPU m80 load/store
    Run FPU test, 80487 on clk / 2    fpu_m80

80487 on clk / 2: FPU integer m32/m64 conversions
    Run FPU test, 80487 on clk / 2    fpu_int

80487 on clk / 2: FPU status word memory transfers
    Run FPU test, 80487 on clk / 2    fpu_status

80487 on clk / 2: FPU register arithmetic
    Run FPU test, 80487 on clk / 2    fpu_regs

80487 on clk / 2: BIOS POST math coprocessor probe reports the 80487 as installed
    Run FPU test, 80487 on clk / 2    fpu_bios_detect

80487 on clk / 2: CPUID, Linux FPU probe, FDIV bug check, FWAIT NM (CPUID part excluded)
    Run FPU test, 80487 on clk / 2    fpu_cpuid

80487 on clk / 2: F2XM1 / FYL2X / FYL2XP1 / FPATAN (80-bit results)
    Run FPU test, 80487 on clk / 2    fpu_trans1

80487 on clk / 2: FSIN / FCOS / FSINCOS / FPTAN (80-bit results)
    Run FPU test, 80487 on clk / 2    fpu_trans2

80487 on clk / 2: FPU memory workload in protected mode
    Run FPU test, 80487 on clk / 2    pm_fpu

80487 on clk / 2: FPU AX writeback and FSTSW-m16 ordering
    Run FPU test, 80487 on clk / 2    fpu_hazard

80487 on clk / 2: real-mode 16/32-bit FNSTENV FLDENV FNSAVE FRSTOR
    Run FPU test, 80487 on clk / 2    fpu_env

80487 on clk / 2: protected-mode 16/32-bit FNSTENV FLDENV FNSAVE FRSTOR
    Run FPU test, 80487 on clk / 2    pm_fpu_env

80487 on clk / 2: FPU instruction stream under a rain of interrupts
    Run FPU test, 80487 on clk / 2    fpu_irq

# ---- the 80487 on an irregular clock: the testbench drives the divider's enable with random 1..2-cycle
# stretches and a random start (+IRRFPU), so the FPU clocks on arbitrary core edges (clk, clk / 2, clk / 3,
# any phase).  The CPU <-> FPU interface is the request / acknowledge handshake of rtl/ao486/fpu_link.v
# (2026-12-28) and must not depend on the ratio or on the phase - the 2026-12-27 phase-coupled logic
# (fpu_clk_en in fpu_glue.v / execute.v / write.v) lost state-image writes when the clock-enable cell of
# the board sampled the enable on the other edge.  The auxiliary-port images are the sensitive ones.
80487 on an irregular clock: real-mode 16/32-bit FNSTENV FLDENV FNSAVE FRSTOR
    Run FPU test, 80487 on an irregular clock    fpu_env

80487 on an irregular clock: protected-mode 16/32-bit FNSTENV FLDENV FNSAVE FRSTOR
    Run FPU test, 80487 on an irregular clock    pm_fpu_env

80487 on an irregular clock: FPU register arithmetic and FLD/FSTP tbyte
    Run FPU test, 80487 on an irregular clock    fpu_regs

80487 on an irregular clock: FPU m80 load/store
    Run FPU test, 80487 on an irregular clock    fpu_m80

# ---- Linux 6.x boot-time FPU sequences of an 80486DX (no CPUID) under paging (2026-12-28): the kernel's
# fpu__probe_without_cpuid() (fninit; fnstsw m16; fnstcw m16), the legacy fregs_state context path
# (frstor of the init image; fnsave; fwait; frstor) and the FDIV check, all through the page
# translation.  The bare-metal probe passes in real mode (fpu_cpuid) - this is the kernel's environment.
Linux 6.x FPU probe and fregs_state context path, protected mode with paging
    Run FPU test    pm_fpu_page

80487 on clk / 2: Linux 6.x FPU probe and fregs_state context path under paging
    Run FPU test, 80487 on clk / 2    pm_fpu_page

80487 on an irregular clock: Linux 6.x FPU probe and fregs_state context path under paging
    Run FPU test, 80487 on an irregular clock    pm_fpu_page

FPU disabled 486SX protected mode: all-ones stores and GP on an FPU store past a segment limit
    Run FPU test    pm_fpu_sx
