; =============================================================================
; pm_fpu_sx.asm - 486SX without coprocessor in protected mode (+FPUOFF)
;
;   A. FNSTENV / FNSAVE store all ones in the protected-mode image formats
;      (14 / 94 bytes, 28 / 108 bytes with 32-bit operand size) and the
;      numeric stores write FFh, as in real mode (fpu_sx_bus.asm).
;   B. The CPU validates the operands of the ESC stores exactly as with an
;      FPU (the 486SX "reports protection faults on the FST instruction"):
;      a store whose operand lies beyond the limit of its data segment
;      raises #GP and writes nothing.  With CR0.EM set the same instruction
;      raises #NM instead - the device-not-available fault comes before the
;      operand fault.
;
; The #GP handler completes the test.  Markers: 0x1000 part A, 0x1004 part B.
; =============================================================================
bits 16
org 0
%include "fpu_test_defs.inc"
%include "pm_test_lib.inc"

%define ENV16  0x4000
%define SAV16  0x4100
%define ENV32  0x4200
%define SAV32  0x4300
%define NUM    0x4400
%define BAD    0x0400                ; beyond the limit of SMALL_SEL (base 0)
%define SMALL_SEL 0x18               ; data, base 0, limit 0x100 bytes

; 286 (16-bit) interrupt gate, present, DPL 0, for a 16-bit handler: the
; frame on the stack is IP, CS, FLAGS (and the error code) as words - the
; frame width follows the gate type.  (org 0, the image is below 64K.)
%macro IDT_GATE 1
    dw %1
    dw PM_CODE_SEL
    db 0
    db 10000110b
    dw 0
%endmacro

start:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00
    mov eax,cr0
    and eax,~0x0C
    mov cr0,eax
    PM_ENTER pm_entry

pm_entry:
    mov ax,PM_DATA_SEL
    mov ds,ax
    mov es,ax
    mov ss,ax
    mov sp,0x1F00
    lidt [pm_idtr]
    cld

    ; ---- Part A: all-ones stores in the protected-mode image formats ----
    xor dx,dx
    mov di,ENV16
    mov cx,16
    mov al,0x5A
    call fill_al
    fnstenv [ENV16]                   ; 14 bytes (PM 16-bit format)
    mov di,ENV16
    mov cx,14
    mov al,0xFF
    call count_mm
    add dx,ax
    mov di,ENV16+14
    mov cx,2
    mov al,0x5A
    call count_mm
    add dx,ax

    mov di,SAV16
    mov cx,96
    mov al,0x5A
    call fill_al
    fnsave [SAV16]                    ; 94 bytes
    mov di,SAV16
    mov cx,94
    mov al,0xFF
    call count_mm
    add dx,ax
    mov di,SAV16+94
    mov cx,2
    mov al,0x5A
    call count_mm
    add dx,ax

    mov di,ENV32
    mov cx,32
    mov al,0x5A
    call fill_al
    o32 fnstenv [ENV32]               ; 28 bytes (PM 32-bit format)
    mov di,ENV32
    mov cx,28
    mov al,0xFF
    call count_mm
    add dx,ax
    mov di,ENV32+28
    mov cx,4
    mov al,0x5A
    call count_mm
    add dx,ax

    mov di,SAV32
    mov cx,112
    mov al,0x5A
    call fill_al
    o32 fnsave [SAV32]                ; 108 bytes
    mov di,SAV32
    mov cx,108
    mov al,0xFF
    call count_mm
    add dx,ax
    mov di,SAV32+108
    mov cx,4
    mov al,0x5A
    call count_mm
    add dx,ax

    ; numeric stores through a flat segment
    mov di,NUM
    mov cx,128
    mov al,0x5A
    call fill_al
    fst  dword [NUM+0x00]
    fstp qword [NUM+0x04]
    fstp tword [NUM+0x0C]
    fistp qword [NUM+0x16]
    fbstp tword [NUM+0x1E]
    fnstsw word [NUM+0x28]            ; -> 0x00..0x29 = 42 bytes
    mov di,NUM
    mov cx,42
    mov al,0xFF
    call count_mm
    add dx,ax
    mov di,NUM+42
    mov cx,86
    mov al,0x5A
    call count_mm
    add dx,ax

    test dx,dx
    jnz fail_a
    mov dword [0x1000],0x00000001

    ; ---- Part B: the store operands are validated ----
    mov di,BAD
    mov cx,16
    mov al,0x5A
    call fill_al

    ; B1: CR0.EM = 1 -> #NM before the operand is touched (handler skips
    ;     the instruction; DS deliberately stays the small segment)
    mov eax,cr0
    or  eax,0x04
    mov cr0,eax
    mov ax,SMALL_SEL
    mov ds,ax
    fnstenv [BAD]
    mov eax,cr0
    and eax,~0x04
    mov cr0,eax

    ; B2: CR0.EM = 0 -> the store reaches the limit check: #GP(SMALL_SEL)
    fnstenv [BAD]                     ; the #GP handler completes the test
    jmp fail_b                        ; not reached

loop: jmp loop
fail_a: mov dword [0x1000],edx
        or  dword [0x1000],0xBAD00000
        jmp loop
fail_b: mov dword [0x1004],0xBAD00003 ; the store did not fault
        jmp loop

; INT 7 (#NM), 16-bit interrupt gate: IP, CS, FLAGS (words) on the stack, no
; error code.  Counts the trap and resumes after the FNSTENV [disp16]
; (4 bytes).  The counter is reached through ES: the flat data segment (a
; code segment is not writable in protected mode; DS is the small segment
; here).
sx_nm_handler:
    push bp
    mov bp,sp                         ; [bp+0] bp, [bp+2] IP, [bp+4] CS, [bp+6] flags
    add word [bp+2],4
    inc word [es:nm_cnt]
    pop bp
    iret

; INT 13 (#GP), 16-bit interrupt gate: IP, CS, FLAGS, error code (words) on
; the stack.  Completes the test: the faulting store cannot be resumed.
sx_gp_handler:
    push bp
    mov bp,sp
    mov ax,PM_DATA_SEL
    mov ds,ax
    mov es,ax
    cmp word [es:nm_cnt],1            ; part B1 trapped once, with #NM
    jne gp_bad
    mov di,BAD                        ; nothing was stored through the small segment
    mov cx,16
    mov al,0x5A
    call count_mm
    test ax,ax
    jnz gp_bad
    mov dword [0x1004],0x00000002
    mov dword [MAGIC],0x600DF00D
gp_halt:
    jmp gp_halt
gp_bad:
    mov dword [0x1004],0xBAD00002
    jmp gp_halt

nm_cnt: dw 0

; fill_al: AL -> bytes [di .. di+cx)  (ES:DI, direction flag clear)
fill_al:
    push cx
    rep stosb
    pop cx
    ret

; count_mm: AX := number of bytes in [di .. di+cx) that differ from AL
;           (DS:DI; DI advanced; AL kept)
count_mm:
    push bx
    push cx
    xor bx,bx
    jcxz .done
.mm:
    cmp [di],al
    je .ok
    inc bx
.ok:
    inc di
    loop .mm
.done:
    mov ax,bx
    pop cx
    pop bx
    ret

; ---- descriptors (the helper's flat GDT plus a 256-byte data segment) ----
align 8
pm_gdt:
    dq 0
    dw 0xFFFF, 0x0000
    db 0x00, 0x9A, 0x8F, 0x00          ; 0x08 code: base 0, limit 4G, D=0
    dw 0xFFFF, 0x0000
    db 0x00, 0x92, 0x8F, 0x00          ; 0x10 data: base 0, limit 4G, D=0
    dw 0x00FF, 0x0000
    db 0x00, 0x92, 0x40, 0x00          ; 0x18 data: base 0, limit 0x100 (bytes)
pm_gdt_end:
pm_gdtr:
    dw pm_gdt_end - pm_gdt - 1
    dd pm_gdt

align 8
pm_idt:
    times 7 dq 0
    IDT_GATE sx_nm_handler             ; 7  #NM
    times 5 dq 0
    IDT_GATE sx_gp_handler             ; 13 #GP
pm_idt_end:
pm_idtr:
    dw pm_idt_end - pm_idt - 1
    dd pm_idt
