bits 16
org 0
%include "fpu_test_defs.inc"
start:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00
    finit
    mov dword [0x2000],123456
    fild dword [0x2000]
    fistp dword [I32RES]
    mov dword [0x2008],0x12345678
    mov dword [0x200C],0x00000001
    fild qword [0x2008]
    fistp qword [I64RES]
    mov dword [MAGIC],0x600DF00D
loop: jmp loop
