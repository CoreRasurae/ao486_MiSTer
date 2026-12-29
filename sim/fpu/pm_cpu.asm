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

    ; selectors must now come from the GDT
    xor eax,eax
    mov ax, cs
    mov [0x1000], eax               ; CS = 0x08
    xor eax,eax
    mov ax, ds
    mov [0x1004], eax               ; DS = 0x10

    ; CR0.PE must be set
    mov eax, cr0
    and eax, 1
    mov [0x1008], eax               ; PE = 1

    ; 32-bit arithmetic / memory / stack still work in PM
    mov eax, 0x12345678
    add eax, 0x11111111
    mov [0x1010], eax
    push 0xBEEF
    pop eax
    mov [0x1014], eax

    mov dword [MAGIC],0x600DF00D
loop: jmp loop

PM_DATA
