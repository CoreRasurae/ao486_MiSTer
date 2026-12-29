bits 16
org 0
%include "fpu_test_defs.inc"
%include "pm_test_lib.inc"

start:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00
    PM_ENTER pm_entry

pm_entry:
    mov ax, PM_DATA_SEL
    mov ds,ax
    mov es,ax
    mov ss,ax
    mov fs,ax
    mov gs,ax
    mov sp,0x1F00

    ; same FPU memory-transfer workload as the real-mode tests, now in PM
    finit
    fld1
    fst dword [M32A]
    mov dword [M32B],0x40000000
    fld dword [M32A]
    fadd dword [M32B]
    fst dword [R32]

    fld1
    fst qword [M64A]
    mov dword [M64B],0
    mov dword [M64B+4],0x40000000
    fld qword [M64A]
    fadd qword [M64B]
    fst qword [R64]

    fldpi
    fstp tword [M80A]
    fld tword [M80A]
    fstp tword [R80]

    fstsw ax
    mov [SWORD],ax

    mov dword [MAGIC],0x600DF00D
loop: jmp loop

PM_DATA
