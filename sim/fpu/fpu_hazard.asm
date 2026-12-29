bits 16
org 0
%include "fpu_test_defs.inc"
start:
    xor ax,ax
    mov ds,ax
    mov es,ax
    mov ss,ax
    mov sp,0x1F00
    finit

    ; FSTSW AX must write AX.  Seed AX with a recognisable stale value.
    mov ax,0x1234
    mov bx,0xBEEF
    mov cx,0xCAFE
    fstsw ax
    mov [0x1000],ax          ; 0 (not 0x1234)
    mov [0x1004],bx          ; BEEF, independent register
    mov [0x1008],cx          ; CAFE, independent register

    ; FSTSW m16 writes memory; an immediate integer read of that word must
    ; see the FPU store (mutex ordering), not the stale SRAM fill.
    fstsw word [SWORD]
    mov ax,[SWORD]
    movzx eax,ax
    mov [R32],eax           ; 0 (not 0x90)

    mov dword [MAGIC],0x600DF00D
loop: jmp loop
