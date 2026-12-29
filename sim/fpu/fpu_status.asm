bits 16
org 0
%include "fpu_test_defs.inc"
start:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00
    finit
    fstsw ax
    mov [SWORD],ax
    fstsw word [SWORD+2]
    mov dword [MAGIC],0x600DF00D
loop: jmp loop
