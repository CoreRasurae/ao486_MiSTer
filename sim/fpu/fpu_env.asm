bits 16
org 0
%include "fpu_test_defs.inc"
%include "fpu_trans_defs.inc"

%define ENV16   0x3000
%define SAVE16  0x3040
%define ENV32   0x3100
%define SAVE32  0x3140
%define CWTMP   0x3200
%define SWTMP   0x3204

start:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00

    ; ---- Part A: 16-bit Real Mode FNSTENV (14 B) / FLDENV (14 B) ----
    fninit
    mov word [CWTMP],0x027A     ; PC=53 (10), RC=RN, unmasked IM(0) & ZM(2), bit6=1
    fldcw word [CWTMP]
    fld1                        ; ST(0)=1.0, TOP=7
    fldpi                       ; ST(0)=pi, ST(1)=1.0, TOP=6, TW=0x0FFF

    fnstenv [ENV16]             ; saves 14 B and masks all 6 exceptions in CW -> 0x027F
    ; Verify saved CW / SW / TW from ENV16
    mov ax,[ENV16+0]
    cmp ax,0x027A
    jne fail_a
    mov ax,[ENV16+2]
    cmp ax,0x3000               ; TOP=6
    jne fail_a
    mov ax,[ENV16+4]
    cmp ax,0x0FFF               ; slots 6 & 7 valid (00), slots 0..5 empty (11)
    jne fail_a
    ; Verify FNSTENV masked CW[5:0] -> 0x027F
    fnstcw word [CWTMP]
    mov ax,[CWTMP]
    cmp ax,0x027F
    jne fail_a
    ; Restore CW via FLDENV and confirm CW == 0x027A again
    fldenv [ENV16]
    fnstcw word [CWTMP]
    mov ax,[CWTMP]
    cmp ax,0x027A
    jne fail_a
    mov dword [0x1000],0x00000001

    ; ---- Part B: 16-bit Real Mode FSAVE/FNSAVE (94 B) / FRSTOR (94 B) ----
    ; Exercise mod=01 ([bx+0x40]) addressing & waiting FSAVE (9B DD /6)
    mov bx,0x3000
    fsave [bx+0x40]             ; saves 94 B to 0x3040 then re-initializes FPU!
    ; Confirm FSAVE re-initialized CW=0x037F and SW=0x0000
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x037F
    jne fail_b
    fnstsw ax
    cmp ax,0x0000
    jne fail_b
    ; Clobber stack registers & CW before FRSTOR (mod=10 [bx+0x0040])
    mov word [CWTMP],0x0F7F
    fldcw word [CWTMP]
    fldz
    fldz
    fldz
    ; Restore full 94-byte state via FRSTOR
    frstor [bx+0x0040]
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x027A
    jne fail_b
    fnstsw ax
    cmp ax,0x3000               ; TOP=6 restored
    jne fail_b
    ; Pop restored ST(0)=pi -> TR0, ST(1)=1.0 -> TR1
    fstp tword [TR0]
    fstp tword [TR1]
    mov dword [0x1004],0x00000002

    ; ---- Part C: 32-bit Real Mode (o32) FSTENV/FLDENV (28 B) & FNSAVE/FRSTOR (108 B) ----
    ; Also test full 8-register wrap-around (push 8 values with TOP cycling)
    fninit
    mov word [CWTMP],0x0E73     ; RZ (11), PC=64 (11), unmasked ZM(2) & OM(3)
    fldcw word [CWTMP]
    fld1                        ; ST7
    fldz                        ; ST6
    fldl2t                      ; ST5
    fldl2e                      ; ST4
    fldpi                       ; ST3
    fld1                        ; ST2
    fldln2                      ; ST1
    fldlg2                      ; ST0 (all 8 regs full, TOP=0, TW=0x1000: ST6=0 -> tag 01, rest 00)

    o32 fstenv [ENV32]          ; waiting 28-byte env save + mask CW -> 0x0E7F
    cmp dword [ENV32+0],0xFFFF0E73
    jne fail_c
    cmp dword [ENV32+4],0xFFFF0000 ; TOP=0 after 8 pushes
    jne fail_c
    cmp dword [ENV32+8],0xFFFF1000 ; slot 6 = ZERO (01), all other 7 slots VALID (00)
    jne fail_c
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x0E7F
    jne fail_c
    o32 fldenv [ENV32]
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x0E73
    jne fail_c

    o32 fnsave [SAVE32]         ; 108-byte full save + FNINIT
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x037F
    jne fail_c
    fnstsw ax
    cmp ax,0x0000
    jne fail_c
    ; Clobber all 8 registers and restore with o32 frstor
    fldz
    fldz
    fldz
    o32 frstor [SAVE32]
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x0E73
    jne fail_c
    fnstsw ax
    cmp ax,0x0000
    jne fail_c
    fstp tword [TR2]            ; ST0 = lg2 = 3FFD 9A209A84 FBCFF799
    fstp tword [TR3]            ; ST1 = ln2 = 3FFE B17217F7 D1CF79AC
    fstp st0                    ; pop ST2 (1.0)
    fstp tword [TR4]            ; ST3 = pi  = 4000 C90FDAA2 2168C235
    fstp tword [TR5]            ; ST4 = l2e = 3FFF B8AA3B29 5C17F0BC
    fstp tword [TR6]            ; ST5 = l2t = 4000 D49A784B CD1B8AFE
    fstp tword [TR7]            ; ST6 = 0.0 = 0000 00000000 00000000
    fstp tword [TR8]            ; ST7 = 1.0 = 3FFF 80000000 00000000

    mov dword [0x1008],0x00000003
    mov dword [MAGIC],0x600DF00D

loop: jmp loop
fail_a: mov dword [0x1000],0xBAD00001
        jmp loop
fail_b: mov dword [0x1004],0xBAD00002
        jmp loop
fail_c: mov dword [0x1008],0xBAD00003
        jmp loop
