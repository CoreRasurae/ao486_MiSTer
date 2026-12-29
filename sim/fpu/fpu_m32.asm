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
    fst dword [M32A]
    mov dword [M32B],0x40000000
    fld dword [M32A]
    fadd dword [M32B]
    fst dword [R32]
    mov dword [MAGIC],0x600DF00D
loop: jmp loop
