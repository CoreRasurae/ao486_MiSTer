bits 16
org 0
%include "fpu_test_defs.inc"
%include "fpu_trans_defs.inc"
start:
    xor ax,ax
    mov ds,ax
    mov ss,ax
    mov sp,0x1F00
    finit

    ; F2XM1(0.5) = 2^0.5 - 1
    fld qword [c_half]
    f2xm1
    fstp tword [TR0]

    ; FYL2X: ST0=3, ST1=2 -> 2*log2(3)
    fld qword [c_two]
    fld qword [c_three]
    fyl2x
    fstp tword [TR1]

    ; FYL2XP1: ST0=0.5, ST1=1 -> log2(1.5)
    fld qword [c_one]
    fld qword [c_half]
    fyl2xp1
    fstp tword [TR2]

    ; FPATAN: ST0=4, ST1=3 -> atan(3/4)
    fld qword [c_three]
    fld qword [c_four]
    fpatan
    fstp tword [TR3]

    mov dword [MAGIC],0x600DF00D
loop: jmp loop

c_half:  dq 0x3FE0000000000000
c_one:   dq 0x3FF0000000000000
c_two:   dq 0x4000000000000000
c_three: dq 0x4008000000000000
c_four:  dq 0x4010000000000000
