bits 16
org 0
start:
    xor ax,ax
    mov ds,ax
    mov es,ax
    mov ss,ax
    mov sp,0x1F00
    mov ax,0x1234
    mov [0x1000],ax
    mov bx,[0x1000]
    mov [0x1004],bx
    mov word [0x1008],0xBEEF
    mov dword [0x2224],0x600DF00D
loop:
    jmp loop
