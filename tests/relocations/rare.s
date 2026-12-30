# Relocations that compilers ask for only now and then, or never. Nothing here runs.
# With PROGRAM defined there are also those that a shared library can't have, and with LLD or
# APART some are missing that ld.lld can't link, or joined objects.
        .hidden tiny, small             # two numbers that are given to the linker
        .weak   absent
        .text
        .globl  rare
        .hidden rare
        .type   rare, @function
rare:
        # Every operation that can read an address from the GOT, with old and with new registers
        movq    numbers@GOTPCREL(%rip), %rsp
        movq    numbers@GOTPCREL(%rip), %r15
        movl    hidden_number@GOTPCREL(%rip), %ecx
        movl    hidden_number@GOTPCREL(%rip), %r9d
        movl    absent@GOTPCREL(%rip), %edi
        testq   %rdx, hidden_number@GOTPCREL(%rip)
        testq   %r10, hidden_number@GOTPCREL(%rip)
        testl   %esi, hidden_number@GOTPCREL(%rip)
        addq    hidden_number@GOTPCREL(%rip), %rbx
        orq     hidden_number@GOTPCREL(%rip), %r8
        adcq    hidden_number@GOTPCREL(%rip), %rbp
        sbbq    hidden_number@GOTPCREL(%rip), %r11
        andq    hidden_number@GOTPCREL(%rip), %rdi
        subq    hidden_number@GOTPCREL(%rip), %r12
        xorq    hidden_number@GOTPCREL(%rip), %rax
        cmpq    hidden_number@GOTPCREL(%rip), %r14
        cmpl    hidden_number@GOTPCREL(%rip), %edx
        pushq   hidden_number@GOTPCREL(%rip)
        call    *hidden_function@GOTPCREL(%rip)
        jmp     *hidden_function@GOTPCREL(%rip)
        jne     hidden_function
        movq    numbers@GOTPCREL(%rip), %r16
        movq    hidden_number@GOTPCREL(%rip), %r31
        xorq    hidden_number@GOTPCREL(%rip), %r23
        .ifndef LLD                     # which doesn't know the type of this one
        subq    hidden_number@GOTPCREL(%rip), %r17, %rdx
        .endif

        # Thread-local variables: the offset from the thread pointer
        movq    nobody_elses@gottpoff(%rip), %rax
        movq    nobody_elses@gottpoff(%rip), %r13
        addq    nobody_elses@gottpoff(%rip), %rcx
        addq    nobody_elses@gottpoff(%rip), %rsp
        addq    nobody_elses@gottpoff(%rip), %r9
        addq    nobody_elses@gottpoff(%rip), %r12
        addq    theirs@gottpoff(%rip), %rdi
        addq    nobody_elses@gottpoff(%rip), %r20
        movq    nobody_elses@gottpoff(%rip), %r29
        addq    nobody_elses@gottpoff(%rip), %r17, %rdx
        {nf}    addq nobody_elses@gottpoff(%rip), %r9
        .ifndef LLD                     # which adds %r16 instead
        addq    %r24, nobody_elses@gottpoff(%rip), %r11
        .endif

        # by __tls_get_addr, for one variable and for all of this module
        .byte   0x66
        leaq    theirs@tlsgd(%rip), %rdi
        .word   0x6666
        rex64
        call    __tls_get_addr@PLT
        .byte   0x66
        leaq    nobody_elses@tlsgd(%rip), %rdi
        .byte   0x66
        rex64
        call    *__tls_get_addr@GOTPCREL(%rip)
        leaq    nobody_elses@tlsld(%rip), %rdi
        call    __tls_get_addr@PLT
        leaq    nobody_elses@dtpoff(%rax), %rdx
        leaq    nobody_elses@tlsld(%rip), %rdi
        call    *__tls_get_addr@GOTPCREL(%rip)
        movabsq $nobody_elses@dtpoff, %rcx

        # and by descriptors
        leaq    theirs@tlsdesc(%rip), %rax
        call    *theirs@tlscall(%rax)
        leaq    nobody_elses@tlsdesc(%rip), %rax
        call    *nobody_elses@tlscall(%rax)
        leaq    nobody_elses@tlsdesc(%rip), %r11
        leaq    nobody_elses@tlsdesc(%rip), %r27

        # Numbers of all sizes
        movb    $tiny, %al
        movw    $small, %ax
        ret
        .size   rare, . - rare

        # A small section beside a small one, so that a byte can hold the distance
        .section .rodata.beside, "a"
        .balign 8
beside: .quad   0
        .section .rodata
        .ifndef APART                   # ld.lld and joined objects can have strings between them
        .byte   beside - .
        .endif
        .short  beside - .
        .long   beside - .
        .quad   beside - .
        .byte   tiny, tiny + 1
        .short  small, small - 1
        .long   rare@SIZE, hidden_number@SIZE + 4
        .quad   rare@SIZE
        .long   numbers@GOT, _GLOBAL_OFFSET_TABLE_ - .
        .quad   numbers@GOT, _GLOBAL_OFFSET_TABLE_ - .
        .ifndef LLD                     # which doesn't know this one
        .quad   numbers@GOTPCREL
        .endif
        .quad   hidden_number@GOTOFF, hidden_function@PLTOFF, another_name@PLTOFF

        # Strings by their section and a number, which can lead into the middle of one
        .section .rodata.str1.1, "aMS", @progbits, 1
        .string "three", "a text that only this file has", "Harbour"
        .section .rodata.more, "a"
        .quad   .rodata.str1.1 - .
        .quad   .rodata.str1.1 + 2 - .
        .quad   .rodata.str1.1 + 15 - .
        .quad   .rodata.str1.1 + 39 - .
        .ifndef LLD                     # which takes neither of these
        .quad   constants_end - .
        .section .rodata.cst8, "aM", @progbits, 8
        .quad   5, 6, 7
constants_end:
        .section .debug_rare, "", @progbits
        .quad   0
        .long   .debug_rare_too + 4 - .
        .section .debug_rare_too, "", @progbits
        .long   1, 2
        .endif

        .section .data.rel, "aw"
        .balign 8
        .quad   numbers + 12, hidden_number, rare + 1
        .ifndef LLD                     # which takes this for the offset from the thread pointer
        .quad   nobody_elses@dtpoff
        .endif
        .ifdef  PROGRAM
        .quad   nobody_elses@tpoff
        .endif

        .section .note.GNU-stack, "", @progbits
