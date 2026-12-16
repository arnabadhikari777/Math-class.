; HQM Assembly module - build-pipeline probe (x86-64, System V ABI, NASM).
;
; This is NOT a feature. It is the smallest routine that proves the module can be assembled, archived and called through
; the C ABI. It returns the module's ABI version. Replace/extend it only when a measured, profiled need for a low-level
; routine exists (see ../README.md).
;
;   uint32_t hqm_asm_abi_version(void);

default rel
bits 64

section .text
global hqm_asm_abi_version:function
hqm_asm_abi_version:
    mov     eax, 1
    ret

section .note.GNU-stack noalloc noexec nowrite progbits
