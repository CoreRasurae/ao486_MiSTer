bits 16
org 0
%include "fpu_test_defs.inc"
start:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00
    finit

    ; 1 + 1 = 2, then 2 + 1 = 3  (FADDP, FADD ST0,ST1)
    fld1
    fld1
    faddp
    fld1
    fadd st0, st1
    fstp dword [R32]        ; 3.0 -> 40400000

    ; 2 * 2 = 4                  (FMULP)
    fld1
    fadd st0, st0
    fld1
    fadd st0, st0
    fmulp
    fst dword [R64]         ; 4.0 -> 40800000

    ; 2/2 of the 1.0 stack top    (FDIV ST1,ST0)
    fld1
    fadd st0, st0
    fld1
    fadd st0, st0
    fld1
    fadd st0, st0
    fdiv st1, st0
    fstp dword [R80]        ; 2.0 -> 40000000

    mov dword [MAGIC],0x600DF00D
loop: jmp loop
