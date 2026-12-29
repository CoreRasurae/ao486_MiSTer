bits 16
org 0
%include "fpu_test_defs.inc"
start:
    jmp short entry
    times 0x20-($-$$) db 0x90
entry:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00

    ; 1. Save reset EDX (boot0.rom jumps directly to 0000:0000 preserving EDX)
    mov [R64],edx               ; 0x00000415 (Intel 486DX stepping 05)

    ; 2. CPUID leaf 0 ("GenuineIntel", max leaf = 1)
    xor eax,eax
    cpuid
    cmp eax,1
    jne fail_halt
    cmp ebx,'Genu'
    jne fail_halt
    cmp edx,'ineI'
    jne fail_halt
    cmp ecx,'ntel'
    jne fail_halt

    ; 3. CPUID leaf 1 (EAX = 0x0415 486DX, EDX = 0x00000001 FPU present)
    mov eax,1
    cpuid
    mov [0x1000],eax            ; 0x00000415
    mov [0x1004],edx            ; 0x00000001

    ; 4. Linux fpu__probe_without_cpuid():
    ;    clear CR0.EM|TS, seed fsw=fcw=0xFFFF, fninit; fnstsw; fnstcw
    mov eax,cr0
    and eax,~0x0C
    mov cr0,eax
    mov dword [SWORD],0x0000FFFF
    mov dword [R32],0x0000FFFF
    fninit
    fnstsw word [SWORD]         ; -> 0x0000
    fnstcw word [R32]           ; -> 0x037F

    ; 5. Linux fpu__init_check_bugs() FDIV bug check:
    ;    x = 4195835.0, y = 3145727.0; (x - (x/y)*y) -> 0
    fninit
    fld qword [c_x]
    fdiv qword [c_y]
    fmul qword [c_y]
    fld qword [c_x]
    fsubrp st1,st0
    fistp dword [I32RES]        ; -> 0x00000000
    fwait
    fninit

    ; 6. 486DX FWAIT #NM check: CR0.MP=1, CR0.TS=1 -> FWAIT (9B) raises INT 7
    mov word [0x001C],nm_handler
    mov word [0x001E],0x0000
    mov dword [0x1008],0
    mov eax,cr0
    or  eax,0x0A                ; MP (bit 1) | TS (bit 3)
    mov cr0,eax
    fwait                       ; must trap INT 7 -> nm_handler clears TS & sets M1008=7
    mov dword [MAGIC],0x600DF00D

loop: jmp loop

nm_handler:
    mov dword [0x1008],0x00000007
    mov eax,cr0
    and eax,~0x08               ; clear CR0.TS so FWAIT succeeds on iret
    mov cr0,eax
    iret

fail_halt:
    jmp fail_halt

align 8
c_x: dq 4195835.0
c_y: dq 3145727.0
