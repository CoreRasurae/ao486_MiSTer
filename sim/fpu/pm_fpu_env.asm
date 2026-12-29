bits 16
org 0
%include "fpu_test_defs.inc"
%include "fpu_trans_defs.inc"
%include "pm_test_lib.inc"

%define ENV16   0x3000
%define SAVE16  0x3040
%define ENV32   0x3100
%define SAVE32  0x3140
%define CWTMP   0x3200
%define MEMOP   0x3210

start:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00
    PM_ENTER pm_entry

pm_entry:
    mov ax,PM_DATA_SEL          ; 0x10
    mov ds,ax
    mov es,ax
    mov ss,ax
    mov fs,ax
    mov gs,ax
    mov sp,0x1F00

    ; ---- Part A: 32-bit Protected Mode (Linux struct fregs_state: 28B / 108B) ----
    fninit
    mov dword [MEMOP],0x40000000 ; 2.0f
    mov word [CWTMP],0x027A     ; PC=53, RN, IM/ZM unmasked
    fldcw word [CWTMP]
    fld dword [MEMOP]           ; memory-operand op -> captures FCS=0x0008, FDS=0x0010, FDP=0x3210
    fldpi                       ; ST(0)=pi, ST(1)=2.0, TOP=6, TW=0x0FFF

    o32 fnstenv [ENV32]         ; 28-byte PM env save + mask CW -> 0x027F
    ; Check exact Linux struct fregs_state header dwords:
    cmp dword [ENV32+0x00],0xFFFF027A ; cwd
    jne fail_a
    cmp dword [ENV32+0x04],0xFFFF3000 ; swd (TOP=6)
    jne fail_a
    cmp dword [ENV32+0x08],0xFFFF0FFF ; twd (slots 6,7 valid)
    jne fail_a
    mov eax,[ENV32+0x10]        ; {5'd0, fop[10:0], fcs[15:0]}
    and eax,0x0000FFFF
    cmp eax,PM_CODE_SEL         ; FCS == 0x0008
    jne fail_a
    cmp dword [ENV32+0x18],0xFFFF0010 ; FDS == 0x0010
    jne fail_a
    ; Verify FNSTENV masked CW[5:0] -> 0x027F, then FLDENV restores 0x027A
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x027F
    jne fail_a
    o32 fldenv [ENV32]
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x027A
    jne fail_a
    mov dword [0x1000],0x00000008 ; FCS confirmed

    ; ---- Part B: 32-bit PM o32 FNSAVE (108 B) -> FNINIT check -> o32 FRSTOR ----
    o32 fnsave [SAVE32]         ; 108 bytes + FNINIT
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x037F
    jne fail_b
    fnstsw ax
    cmp ax,0x0000
    jne fail_b
    ; Clobber FPU and restore full 108-byte context
    fldz
    fldz
    fldz
    o32 frstor [SAVE32]
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x027A
    jne fail_b
    fnstsw ax
    cmp ax,0x3000
    jne fail_b
    fstp tword [TR0]            ; pi  = 4000 C90FDAA2 2168C235
    fstp tword [TR1]            ; 2.0 = 4000 80000000 00000000
    mov dword [0x1004],0x00000010 ; FDS & 108B save/restore confirmed

    ; ---- Part C: 16-bit PM FNSTENV/FLDENV (14 B) & FNSAVE/FRSTOR (94 B) ----
    fninit
    mov word [CWTMP],0x0B75     ; RU(10), PC=64(11), DM/OM unmasked
    fldcw word [CWTMP]
    fld1                        ; ST(0)=1.0, TOP=7
    fldl2e                      ; ST(0)=log2(e), ST(1)=1.0, TOP=6

    fnstenv [ENV16]             ; 14-byte 16-bit PM env
    cmp word [ENV16+0],0x0B75
    jne fail_c
    cmp word [ENV16+2],0x3000
    jne fail_c
    cmp word [ENV16+4],0x0FFF
    jne fail_c
    cmp word [ENV16+8],PM_CODE_SEL
    jne fail_c
    fldenv [ENV16]
    fnsave [SAVE16]             ; 94-byte 16-bit PM save + FNINIT
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x037F
    jne fail_c
    fldz
    frstor [SAVE16]
    fnstcw word [CWTMP]
    cmp word [CWTMP],0x0B75
    jne fail_c
    fstp tword [TR2]            ; log2(e) = 3FFF B8AA3B29 5C17F0BC
    fstp tword [TR3]            ; 1.0     = 3FFF 80000000 00000000

    mov dword [0x1008],0x00000001
    mov dword [MAGIC],0x600DF00D

loop: jmp loop
fail_a: mov dword [0x1000],0xBAD00001
        jmp loop
fail_b: mov dword [0x1004],0xBAD00002
        jmp loop
fail_c: mov dword [0x1008],0xBAD00003
        jmp loop

PM_DATA
