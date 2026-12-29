bits 16
org 0
%include "fpu_test_defs.inc"
start:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00
    finit
    fld1
    fst qword [M64A]
    mov dword [M64B],0
    mov dword [M64B+4],0x40000000
    fld qword [M64A]
    fadd qword [M64B]
    fst qword [R64]
    mov dword [MAGIC],0x600DF00D
loop: jmp loop
