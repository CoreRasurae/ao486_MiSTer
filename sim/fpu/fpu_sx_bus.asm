; =============================================================================
; fpu_sx_bus.asm - 486SX without coprocessor: the all-ones coprocessor bus
; (+FPUOFF, CR0.EM = 0, CR0.TS = 0)
;
; Measured behaviour of a real i486SX (Intel S-spec SX683) and of the 386 /
; 486SX family in general: with no coprocessor the ESC opcodes are neither
; no-ops nor #NM.  The CPU executes the memory cycles itself; its data bus
; to the absent coprocessor reads as all ones, so
;   * every store form writes FFh over exactly its operand:
;     FST / FSTP m32 m64 m80, FIST / FISTP m16 m32 m64, FBSTP, FNSTSW,
;     FNSTCW, FNSTENV, FNSAVE;
;   * FSTSW AX loads FFFFh into AX;
;   * the load forms perform their reads (and would fault on a bad address)
;     but load nothing; register forms retire.
;
; Every byte is checked.  Markers: 0x1000 part A, 0x1004 part B, 0x1008 part
; C; I64 = mismatch count of part D (0x1008 = BAD00004 on a part-D failure).
; =============================================================================
bits 16
org 0
%include "fpu_test_defs.inc"
%include "fpu_trans_defs.inc"

%define ENV16  0x4000
%define SAV16  0x4100
%define ENV32  0x4200
%define SAV32  0x4300
%define NUM    0x4400
%define IMG    0x5000

start:
    xor ax,ax
    mov ds,ax
    mov es,ax
    mov ss,ax
    mov sp,0x1F00
    mov eax,cr0
    and eax,~0x0C
    mov cr0,eax
    cld

    ; ---- Part A: status / control stores and FSTSW AX ----
    mov word [SWORD],0x5A5A
    mov dword [R32],0x5A5A5A5A
    mov ax,0x5A5A
    fninit
    fnstsw word [SWORD]               ; DD /7 m16: 2 bytes
    fnstcw word [R32]                 ; D9 /7: 2 bytes; the upper word untouched
    fstsw ax                          ; DF E0
    movzx eax,ax
    mov [I32RES],eax                  ; 0000FFFF
    cmp word [SWORD],0xFFFF
    jne fail_a
    cmp word [R32],0xFFFF
    jne fail_a
    cmp word [R32+2],0x5A5A
    jne fail_a
    cmp ax,0xFFFF
    jne fail_a
    mov dword [0x1000],0x00000001

    ; ---- Part B: every numeric store writes FFh over exactly its operand ----
    mov di,NUM
    mov cx,128
    mov al,0x5A
    call fill_al
    fst  dword [NUM+0x00]             ; 4
    fstp dword [NUM+0x04]             ; 4
    fst  qword [NUM+0x08]             ; 8
    fstp qword [NUM+0x10]             ; 8
    fstp tword [NUM+0x18]             ; 10
    fist  word [NUM+0x22]             ; 2
    fistp word [NUM+0x24]             ; 2
    fist  dword [NUM+0x26]            ; 4
    fistp dword [NUM+0x2A]            ; 4
    fistp qword [NUM+0x2E]            ; 8
    fbstp tword [NUM+0x36]            ; 10
    fnstsw word [NUM+0x40]            ; 2
    fnstcw word [NUM+0x42]            ; 2  -> 0x00..0x43 = 68 bytes
    mov di,NUM
    mov cx,68
    mov al,0xFF
    call count_mm
    mov dx,ax
    mov di,NUM+68
    mov cx,60
    mov al,0x5A
    call count_mm
    add ax,dx
    test ax,ax
    jnz fail_b
    mov dword [0x1004],0x00000001

    ; ---- Part C: the state images are all ones, 16-bit and 32-bit forms ----
    xor dx,dx
    mov di,ENV16
    mov cx,16
    mov al,0x5A
    call fill_al
    fnstenv [ENV16]                   ; 14 bytes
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
    o32 fnstenv [ENV32]               ; 28 bytes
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

    test dx,dx
    jnz fail_c
    mov dword [0x1008],0x00000001

    ; ---- Part D: the load forms run their reads and leave no trace ----
    mov di,IMG
    mov cx,0x140
    mov al,0x3C
    call fill_al
    fld  dword [IMG+0x00]
    fld  qword [IMG+0x08]
    fld  tword [IMG+0x10]
    fild word [IMG+0x1C]
    fild dword [IMG+0x20]
    fild qword [IMG+0x28]
    fbld tword [IMG+0x30]
    fldenv [IMG+0x40]
    frstor [IMG+0x50]
    o32 fldenv [IMG+0xB0]
    o32 frstor [IMG+0xD0]
    fldcw word [IMG+0x00]
    ; register forms, constants and transcendentals retire as well
    fld1
    fldz
    fldpi
    fldl2e
    fldl2t
    fldlg2
    fldln2
    fchs
    fabs
    ftst
    fxam
    fcom
    fcomp
    fcompp
    fadd st0,st1
    fmul st0,st1
    fsub st0,st1
    fsubr st0,st1
    fdiv st0,st1
    fdivr st0,st1
    fsqrt
    frndint
    fscale
    fxtract
    fprem
    fprem1
    f2xm1
    fyl2x
    fyl2xp1
    fptan
    fpatan
    fsin
    fcos
    fsincos
    fxch
    fincstp
    fdecstp
    ffree st0
    fnop
    fnclex
    fninit
    ; the bus is still all ones
    mov di,TR0
    mov cx,10
    mov al,0x5A
    call fill_al
    mov word [SWORD],0x5A5A
    mov dword [R32],0x5A5A5A5A
    fstp tword [TR0]
    fnstsw word [SWORD]
    fnstcw word [R32]
    xor dx,dx
    mov di,TR0
    mov cx,10
    mov al,0xFF
    call count_mm
    add dx,ax
    mov di,SWORD
    mov cx,2
    mov al,0xFF
    call count_mm
    add dx,ax
    mov di,R32
    mov cx,2
    mov al,0xFF
    call count_mm
    add dx,ax
    mov [I64RES],edx
    test dx,dx
    jnz fail_d
    mov dword [MAGIC],0x600DF00D

loop: jmp loop

fail_a: mov dword [0x1000],0xBAD00001
        jmp loop
fail_b: mov [0x1004],eax              ; the mismatch count
        or  dword [0x1004],0xBAD00000
        jmp loop
fail_c: mov [0x1008],edx
        or  dword [0x1008],0xBAD00000
        jmp loop
fail_d: mov dword [0x1008],0xBAD00004
        jmp loop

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
