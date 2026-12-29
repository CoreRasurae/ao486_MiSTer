; =============================================================================
; fpu_sx_nm.asm - 486SX without coprocessor: #NM iff CR0.EM or CR0.TS (+FPUOFF)
;
; The device-not-available exception is the one *documented* mechanism, and
; it belongs to the CPU: an ESC opcode traps to INT 7 whenever CR0.EM
; (emulation) or CR0.TS (task switched) is set - with or without a
; coprocessor.  With both clear the instruction executes; on a 486SX the
; register forms simply retire and the store forms write the all-ones
; coprocessor bus (fpu_sx_bus.asm).  A pending #NM comes before any operand
; access: a store form traps without writing, a load form without reading.
;
; The INT 7 handler counts the traps and skips the faulting instruction
; (its length is left in [skipamt] before each test, as fpu_diag.asm does).
;
; markers: 0x1000 part A, 0x1004 #NM count after part B, 0x1008 after part C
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
    mov word [0x001C],nm_handler       ; INT 7 = #NM
    mov word [0x001E],cs
    mov byte [nm_cnt],0

    ; ---- Part A: EM = 0, TS = 0 -> the ESC opcodes retire, nothing traps ----
    mov eax,cr0
    and eax,~0x0C
    mov cr0,eax
    mov dword [R32],0x5A5A5A5A
    mov ax,0x5A5A
    fninit                             ; DB E3
    fld1                               ; D9 E8
    fnop                               ; D9 D0
    fstsw ax                           ; DF E0: EAX[15:0] <- coprocessor bus
    cmp byte [nm_cnt],0
    jne fail_a
    cmp ax,0xFFFF                      ; all-ones bus
    jne fail_a
    cmp dword [R32],0x5A5A5A5A         ; register forms store nothing
    jne fail_a
    movzx eax,ax
    mov [I32RES],eax                   ; 0000FFFF
    mov dword [0x1000],0x00000001

    ; ---- Part B: TS = 1, EM = 0 -> every ESC form raises #NM ----
    mov eax,cr0
    or  eax,0x08                       ; CR0.TS
    mov cr0,eax
    mov byte [skipamt],2
    fninit                             ; #NM (2 bytes)
    mov ax,0x5A5A
    mov byte [skipamt],2
    fstsw ax                           ; #NM (2 bytes): AX untouched
    movzx eax,ax
    mov [I64RES],eax                   ; 00005A5A
    mov byte [skipamt],4
    fst dword [R32]                    ; #NM (4 bytes): no memory write
    cmp byte [nm_cnt],3
    jne fail_b
    cmp dword [R32],0x5A5A5A5A
    jne fail_b
    movzx eax,byte [nm_cnt]
    mov [0x1004],eax                   ; 3

    ; ---- Part C: TS = 0, EM = 1 -> software emulation: every ESC form raises #NM ----
    mov eax,cr0
    and eax,~0x08
    or  eax,0x04                       ; CR0.EM
    mov cr0,eax
    mov byte [skipamt],2
    fninit                             ; #NM
    mov byte [skipamt],2
    fld1                               ; #NM
    mov byte [skipamt],3
    fldcw word [R32]                   ; #NM (3 bytes): the operand is not read
    cmp byte [nm_cnt],6
    jne fail_c
    movzx eax,byte [nm_cnt]
    mov [0x1008],eax                   ; 6

    ; ---- back to EM = 0, TS = 0: the instruction stream continues normally ----
    mov eax,cr0
    and eax,~0x0C
    mov cr0,eax
    mov dword [MAGIC],0x600DF00D

loop: jmp loop

fail_a: mov dword [0x1000],0xBAD00001
        jmp loop
fail_b: mov dword [0x1004],0xBAD00002
        jmp loop
fail_c: mov dword [0x1008],0xBAD00003
        jmp loop

; INT 7 (#NM): count the trap and resume after the faulting instruction
nm_handler:
    push ax
    push bp
    mov bp,sp                          ; [bp+0] bp, [bp+2] ax, [bp+4] IP, [bp+6] CS, [bp+8] flags
    mov al,[cs:nm_cnt]
    inc al
    mov [cs:nm_cnt],al
    mov al,[cs:skipamt]
    xor ah,ah
    add [bp+4],ax
    pop bp
    pop ax
    iret

nm_cnt:   db 0
skipamt:  db 2
