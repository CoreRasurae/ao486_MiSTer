; ---------------------------------------------------------------------------
; Small protected-mode test helper (16-bit flat PM, paging off).
;
;   PM_ENTER target   load a flat GDT, set CR0.PE, far-jump to target
;   PM_DATA           emit the GDT/GDTR (call once, after the test code)
;
; Segments: code D=0, data D=0, both base 0 / limit 4GB.  The test keeps
; 16-bit code so it can reuse the real-mode FPU test style; 32-bit operands
; are available with the normal 0x66 prefix.
; ---------------------------------------------------------------------------
%define PM_CODE_SEL 0x08
%define PM_DATA_SEL 0x10

%macro PM_ENTER 1
    cli
    lgdt [pm_gdtr]
    mov eax, cr0
    or  eax, 1
    mov cr0, eax
    jmp PM_CODE_SEL:%1
%endmacro

%macro PM_DATA 0
align 8
pm_gdt:
    dq 0
    dw 0xFFFF, 0x0000
    db 0x00, 0x9A, 0x8F, 0x00       ; code: base 0, limit 4G, D=0
    dw 0xFFFF, 0x0000
    db 0x00, 0x92, 0x8F, 0x00       ; data: base 0, limit 4G, D=0
pm_gdt_end:
pm_gdtr:
    dw pm_gdt_end - pm_gdt - 1
    dd pm_gdt
%endmacro
