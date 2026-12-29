; =============================================================================
; fpu_sx_cpuid.asm - 486SX identification with the FPU disabled (+FPUOFF)
;
; With no coprocessor the core must identify itself as what it is: the
; original 80486SX (family 4, model 5, stepping B) after reset and in CPUID
; leaf 1, with the FPU feature bit clear.  CR0 comes out of reset with
; EM = 0 and TS = 0: nothing emulates or postpones an FPU that is not there.
;
; markers: 0x1000 CPUID EAX, 0x1004 CPUID EDX, 0x1008 CR0.EM|CR0.TS after reset
; =============================================================================
bits 16
org 0
%include "fpu_test_defs.inc"

start:
    jmp short entry
    times 0x20-($-$$) db 0x90          ; keep IVT vectors 0..7 free
entry:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00
    mov [R64],edx                      ; reset EDX (boot0.rom preserves it)

    ; CPUID leaf 1
    mov eax,1
    cpuid
    mov [0x1000],eax                   ; 0x045B
    mov [0x1004],edx                   ; EDX bit 0 (FPU) = 0

    ; CR0 after reset: no emulation, no task switch pending
    mov eax,cr0
    and eax,0x0C
    mov [0x1008],eax                   ; 0

    mov dword [MAGIC],0x600DF00D

loop: jmp loop
