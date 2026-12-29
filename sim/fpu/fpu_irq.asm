; =============================================================================
; fpu_irq.asm - FPU instruction stream under a rain of interrupts
;
; Regression for the double execution of an ESC after IRET, found by the
; burn-in of MCPDIAG's Environment Test in the whole-system simulation: an
; interrupt accepted while the ESC behind the retiring instruction of the
; write stage had not yet launched (or in the one-cycle gap after the
; acceptance, with the write stage already empty) let the 80487 execute a
; command for an instruction that the exception unit then flushed - after
; IRET it executed a second time (a second pi on the stack, TOP shifted).
;
; With +IRQRAIN the testbench requests INT 3Fh with a period sweeping over
; 3..235 cycles, so the acceptance lands on every instruction boundary and
; on every cycle of the 80487's busy time.  The handler only counts; it does
; not touch the FPU.  Every iteration compares the FPU stack (TOP and the
; condition codes) against what a single execution of each ESC leaves, so a
; command that runs twice - or never - is detected in the iteration it
; happens.
;
;   loop A (MCPDIAG Environment Test loop B): FINIT, FLDPI, FLDLG2, FDIVP,
;          FLD m80, FCOM, FSTP, FSTP
;   loop B (long busy time): FINIT, FLD1, FLDPI, FPATAN, FLD m80, FCOM, ...
;   loop C (store forms): FINIT, FLDPI, FSTP m32 / FLD1, FLDPI, FSTP m80
;
; markers: 0x1000 loop A iterations, 0x1004 loop B iterations, 0x1008 = 1 when
;          at least REFCNT interrupts were taken, R64 = loop C iterations,
;          R32 = interrupts taken, I32 = failures, I64 = A/B/C + iteration and
;          SW = status word of the first failure (all 0 when the test passes)
; =============================================================================
bits 16
org 0
%include "fpu_test_defs.inc"

%define NITER   24                      ; iterations per loop
%define REFCNT  1500                    ; at least this many interrupts must be taken
%define IRQCNT  0x2400                  ; interrupt counter (handler only)
%define M80B    0x2320                  ; second 80-bit reference (this test only)

start:
    jmp near entry
    times 0x100-($-$$) db 0x90          ; keep the IVT free (INT 3Fh = slot 0xFCh)
entry:
    cli
    xor ax,ax
    mov ds,ax
    mov es,ax
    mov ss,ax
    mov sp,0x1F00
    cld
    mov word [0x00FC],irq_handler       ; INT 3Fh
    mov word [0x00FE],cs
    mov dword [IRQCNT],0
    mov dword [0x1000],0
    mov dword [0x1004],0
    mov dword [R64],0
    mov dword [I32RES],0
    mov dword [I64RES],0
    mov word [SWORD],0

    ; ---- references (interrupts still disabled): pi / lg2 and atan(1 / pi)
    finit
    fldpi
    fldlg2
    fdivp st1,st0                      ; TOP = 7, ST(0) = pi / lg2
    fstp tword [M80A]                   ; 4002 A6FA7312C06B3AEC
    fld1
    fldpi
    fpatan
    fstp tword [M80B]                   ; 3FFD 9DC8562429E8B470
    fstsw ax
    and ax,0x3800                       ; TOP = 0, stack empty
    jne fail_i

    sti                                 ; the interrupt rain may start

    ; ---- loop A: short ESCs back to back (MCPDIAG loop B sequence) ----
loop_a:
    finit                               ; TOP = 0
    fldpi                               ; TOP = 7
    fldlg2                              ; TOP = 6
    fdivp st1,st0                        ; TOP = 7, ST(0) = pi / lg2
    fld tword [M80A]                    ; TOP = 6: ST(0) = reference, ST(1) = result
    fcom
    fstsw ax
    and ax,0x7500                       ; TOP, C3, C2, C0
    cmp ax,0x7000                       ; TOP = 6, C3 = 1: equal
    jne fail_a
    fstp st0                            ; TOP = 7
    fstp st0                            ; TOP = 0
    fstsw ax
    and ax,0x3800                       ; TOP = 0: nothing pushed or popped twice
    jne fail_a
    inc dword [0x1000]
    cmp dword [0x1000],NITER
    jb loop_a

    ; ---- loop B: FPATAN, about 1200 cycles busy ----
loop_b:
    finit                               ; TOP = 0
    fld1                                ; TOP = 7
    fldpi                               ; TOP = 6
    fpatan                              ; TOP = 7, ST(0) = atan(1 / pi)
    fld tword [M80B]                    ; TOP = 6
    fcom
    fstsw ax
    and ax,0x7500
    cmp ax,0x7000                       ; TOP = 6, C3 = 1: equal
    jne fail_b
    fstp st0
    fstp st0
    fstsw ax
    and ax,0x3800                       ; TOP = 0
    jne fail_b
    inc dword [0x1004]
    cmp dword [0x1004],NITER
    jb loop_b

    ; ---- loop C: store forms ----
loop_c:
    finit
    fldpi
    mov dword [R32],0
    fstp dword [R32]                    ; single beat: 40490FDB
    cmp dword [R32],0x40490FDB
    jne fail_c
    fstsw ax
    and ax,0x3800                       ; TOP = 0
    jne fail_c
    fld1
    fldpi
    fstp tword [R80]                    ; 10 bytes: pi
    mov eax,[R80]
    cmp eax,0x2168C235
    jne fail_c
    mov eax,[R80+4]
    cmp eax,0xC90FDAA2
    jne fail_c
    mov ax,[R80+8]
    cmp ax,0x4000
    jne fail_c
    fstsw ax
    and ax,0x3800
    cmp ax,0x3800                       ; TOP = 7: the FLD1 is still there
    jne fail_c
    fstp st0                            ; TOP = 0
    inc dword [R64]
    cmp dword [R64],NITER
    jb loop_c

    ; ---- the interrupts really arrived ----
    mov eax,[IRQCNT]
    mov [R32],eax
    cmp eax,REFCNT
    jb fail_i
    mov dword [0x1008],1

    finit
    fstsw ax
    mov [SWORD],ax                      ; 0000: TOP = 0, no exception bits
    mov dword [MAGIC],0x600DF00D

loop: jmp loop

fail_a: mov eax,[0x1000]
        or  eax,0xA0000000
        jmp fail
fail_b: mov eax,[0x1004]
        or  eax,0xB0000000
        jmp fail
fail_c: mov eax,[R64]
        or  eax,0xC0000000
        jmp fail
fail_i: mov eax,0xD0000000
fail:   mov [I64RES],eax
        fstsw ax
        mov [SWORD],ax
        inc dword [I32RES]
        jmp loop

; INT 3Fh: count only
irq_handler:
    push ax
    inc dword [cs:IRQCNT]
    pop ax
    iret
