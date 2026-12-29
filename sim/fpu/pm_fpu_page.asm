; pm_fpu_page.asm - the boot-time FPU sequences of Linux 6.x on an 80486DX (no CPUID) in
; protected mode WITH PAGING ON - the one combination the FPU images did not run before
; (pm_fpu_env: paging off; fpu_cpuid: real mode).  On a CPU without CPUID Linux 6.18
; never looks at CPUID for the FPU (arch/x86/kernel/fpu/init.c):
;
;   fpu__probe_without_cpuid():  CR0 &= ~(TS|EM); fsw = fcw = 0xFFFF;
;                               fninit; fnstsw m16; fnstcw m16;
;                               FPU found iff fsw == 0 && (fcw & 0x103F) == 0x003F
;   fpu__init_cpu():             fninit;  then the legacy fregs_state path:
;                                fpstate_init_fstate(): cwd=FFFF037F swd=FFFF0000
;                                twd=FFFFFFFF fos=FFFF0000, rest 0 -> frstor (init_fpstate)
;                                save_fpregs_to_fpstate(): fnsave; fwait; frstor
;   fpu__init_check_bugs():      kernel_fpu_begin() (fninit); fldl x; fdivl y; fmull y;
;                                fldl x; fsubp; fistpl; fwait; fninit   -> 0
;
; Everything here goes through the page translation: the write stage's FNSAVE image and
; store beats, the read stage's FRSTOR loader and the aux port (FLDCW/FNSTCW).
;
; 0x1000 = 1: probe passed; 0x1004 = 2: save/restore under paging correct;
; 0x1008 = 3: FDIV check 0.  BAD0000n at the marker of the failed part.
bits 16
org 0
%include "fpu_test_defs.inc"
%include "pm_test_lib.inc"

%define PDE     0x8000                   ; page directory (4 KB aligned)
%define PTE     0x9000                   ; page table 0: 0..4 MB identity
%define FSAVE   0x3000                   ; 108-byte fregs_state image
%define FSFSW   0x3100                   ; u16 fsw of the probe
%define FSFCW   0x3102                   ; u16 fcw of the probe
%define TVAL    0x3110                   ; tword store
%define FDIVR   0x3130                   ; s32 result of the FDIV check

start:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00

    ; ---- page directory / page table: 0..4 MB identity, present, RW, user
    mov eax, PTE | 7
    mov [PDE], eax
    mov ax, PTE >> 4
    mov es, ax
    xor di, di
    xor eax, eax
    mov cx, 1024
.pt:    lea ebx, [eax+7]
    mov [es:di], ebx
    add eax, 0x1000
    add di, 4
    loop .pt
    mov ax, ds
    mov es, ax

    PM_ENTER pm_entry

pm_entry:
    mov ax,PM_DATA_SEL          ; 0x10
    mov ds,ax
    mov es,ax
    mov ss,ax
    mov sp,0x1F00
    mov eax, PDE
    mov cr3, eax
    mov eax, cr0
    or  eax, 0x80000000         ; PG
    mov cr0, eax
    jmp pm_paged

pm_paged:
    ; ---- fpu__probe_without_cpuid()
    mov eax, cr0
    and eax, ~0x0C              ; clear TS | EM
    mov cr0, eax
    mov word [FSFSW], 0xFFFF
    mov word [FSFCW], 0xFFFF
    fninit
    fnstsw word [FSFSW]         ; GCC emits the memory form ("+m" operand)
    fnstcw word [FSFCW]
    cmp word [FSFSW], 0
    jne fail_a
    mov ax, [FSFCW]
    and ax, 0x103F
    cmp ax, 0x003F
    jne fail_a
    mov dword [0x1000], 1

    ; ---- fpu__init_cpu(): fninit, then the init fpstate -> frstor
    fninit
    mov di, FSAVE
    mov cx, 108/4
    xor eax, eax
.zr:    mov [di], eax
    add di, 4
    loop .zr
    mov dword [FSAVE+0],  0xFFFF037F
    mov dword [FSAVE+4],  0xFFFF0000
    mov dword [FSAVE+8],  0xFFFFFFFF
    mov dword [FSAVE+24], 0xFFFF0000
    o32 frstor [FSAVE]

    ; ---- a task uses the FPU; the kernel saves and reloads: fnsave; fwait; frstor
    fld1
    fldpi
    o32 fnsave [FSAVE]
    fwait
    o32 frstor [FSAVE]
    ; dump the image for the testbench's T lines: slot i (12 bytes at 0x2300 + 12*i) gets
    ; register i (FSAVE+28+10*i), slot 8 the header CW/SW/TW, slot 9 FIP/FCS/FOP/FDP/FDS
    mov si, FSAVE+28
    mov di, 0x2300
    mov cx, 8
.dp:    movsb
    movsb
    movsb
    movsb
    movsb
    movsb
    movsb
    movsb
    movsb
    movsb
    add di, 6                   ; the bench prints 16-byte slots: dword, dword, word
    loop .dp
    mov si, FSAVE               ; slot 8: CW, SW, TW
    mov cx, 12
    rep movsb

    ; the saved image: CW 037F, SW TOP=6, TW slots 6 and 7 valid; the register space is
    ; ST-relative (slot n = ST(n), Bochs fpu.cc "save all registers in stack order", the
    ; write stage reads TOP + n): slot 0 = pi, slot 1 = 1.0, slots 2..7 empty (zero).
    ; The number of the failing compare goes to I32RES.
    mov ax, [FSAVE+0]
    cmp ax, 0x037F
    mov dword [I32RES], 1
    jne fail_b
    mov ax, [FSAVE+4]
    and ax, 0x7FFF                 ; the busy bit is not part of the stored image
    cmp ax, 0x3000
    mov dword [I32RES], 2
    jne fail_b
    mov ax, [FSAVE+8]
    cmp ax, 0x0FFF
    mov dword [I32RES], 3
    jne fail_b
    mov eax, [FSAVE+28]
    cmp eax, 0x2168C235
    mov dword [I32RES], 4
    jne fail_b
    mov eax, [FSAVE+32]
    cmp eax, 0xC90FDAA2
    mov dword [I32RES], 5
    jne fail_b
    mov ax, [FSAVE+36]
    cmp ax, 0x4000
    mov dword [I32RES], 6
    jne fail_b
    mov eax, [FSAVE+38]
    cmp eax, 0
    mov dword [I32RES], 7
    jne fail_b
    mov eax, [FSAVE+42]
    cmp eax, 0x80000000
    mov dword [I32RES], 8
    jne fail_b
    mov ax, [FSAVE+46]
    cmp ax, 0x3FFF
    mov dword [I32RES], 9
    jne fail_b
    ; after the frstor the stack is back: pop both through paged tword stores
    fstp tword [TVAL]
    mov eax, [TVAL]
    cmp eax, 0x2168C235
    mov dword [I32RES], 10
    jne fail_b
    mov eax, [TVAL+4]
    cmp eax, 0xC90FDAA2
    mov dword [I32RES], 11
    jne fail_b
    mov ax, [TVAL+8]
    cmp ax, 0x4000
    mov dword [I32RES], 12
    jne fail_b
    fstp tword [TVAL]
    mov eax, [TVAL]
    cmp eax, 0
    mov dword [I32RES], 13
    jne fail_b
    mov eax, [TVAL+4]
    cmp eax, 0x80000000
    mov dword [I32RES], 14
    jne fail_b
    mov ax, [TVAL+8]
    cmp ax, 0x3FFF
    mov dword [I32RES], 15
    jne fail_b
    mov dword [I32RES], 0
    mov dword [0x1004], 2

    ; ---- fpu__init_check_bugs(): the FDIV check (kernel_fpu_begin -> fninit)
    fninit
    fld qword [c_x]
    fdiv qword [c_y]
    fmul qword [c_y]
    fld qword [c_x]
    fsubp st1, st0
    o32 fistp dword [FDIVR]
    fwait
    fninit
    cmp dword [FDIVR], 0
    jne fail_c
    mov dword [0x1008], 3

    mov dword [MAGIC], 0x600DF00D
loop:   jmp loop
fail_a: mov dword [0x1000], 0xBAD00001
        jmp loop
fail_b: mov dword [0x1004], 0xBAD00002
        jmp loop
fail_c: mov dword [0x1008], 0xBAD00003
        jmp loop

c_x: dq 4195835.0
c_y: dq 3145727.0

PM_DATA
