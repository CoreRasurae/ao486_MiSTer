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

    ; FSIN(pi/6)
    fld qword [c_pi6]
    fsin
    fstp tword [TR4]

    ; FCOS(pi/3)
    fld qword [c_pi3]
    fcos
    fstp tword [TR5]

    ; FSINCOS(pi/4): ST0=cos, ST1=sin (Intel 80387/80487 PRM: replaces ST0 with sin, pushes cos)
    fld qword [c_pi4]
    fsincos
    fstp tword [TR6]
    fstp tword [TR7]

    ; FPTAN(pi/4): ST0=1.0, ST1=tan
    fld qword [c_pi4]
    fptan
    fstp tword [TR9]        ; pushed 1.0
    fstp tword [TR8]        ; tan

    mov dword [MAGIC],0x600DF00D
loop: jmp loop

c_pi6:  dq 0x3FE0C152382D7365
c_pi3:  dq 0x3FF0C152382D7365
c_pi4:  dq 0x3FE921FB54442D18
