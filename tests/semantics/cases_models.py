"""Code that compilers only make on demand: for data and code more than 2 GiB apart, for APX, for split stacks."""

import os

from harness import LLVM_BIN, SHF_WRITE, case, expect, expect_in

SHF_X86_64_LARGE = 0x10000000
RET = ".globl _start\n_start: ret\n"
FAR = 2200000000  # bytes, which is more than 2 GiB
# Every kind of program, with every kind of code for it.
PROGRAMS = {
    "fixed": ("-fno-pie", "-no-pie"), "pie": ("-fPIE", "-pie"), "pic": ("-fPIC", "-pie"),
    "static": ("-fno-pie", "-static"), "static_pie": ("-fPIE", "-static-pie"), "static_pic": ("-fPIC", "-static-pie"),
}


@case
def medium_model_with_far_data(t):
    """More than 2 GiB of data doesn't put the rest of a program out of reach."""
    a = f"""
        #include <stdio.h>
        char huge[{FAR}UL]; int table[100000] = {{1, 2, 3}}; const int fixed[100000] = {{4, 5, 6}};
        int near = 7, zero; __thread int own = 8;
        extern char huge_too[]; int other(void); char *end_of_all(void);
        int main(void){{
            huge[{FAR - 1}UL] = 1; huge_too[99999999] = 2; zero = 3;
            printf("%d %d %d %d %d %d %d %d %d\\n", huge[{FAR - 1}UL], huge_too[99999999], table[2], fixed[2],
                   near, zero, own, other(), end_of_all() > &huge[{FAR - 1}UL]);
            return 0; }}"""
    b = "char huge_too[100000000]; int little = 9; int other(void){ return little; }"
    # Ordinary code can only get at such an address through the GOT.
    end = t.obj("end.c", "extern char _end[]; char *end_of_all(void){ return _end; }", "-O1", "-fPIC")
    for name, (code, kind) in PROGRAMS.items():
        objs = [t.obj(f"{f}_{name}.c", src, "-O1", code, "-mcmodel=medium") for f, src in (("a", a), ("b", b))]
        t.prints(t.link(f"p_{name}", *objs, end, kind), "1 2 3 6 7 3 8 9 1")


@case(differs={"lld": "puts .lrodata in front, and _edata behind .ldata"})
def large_data_stands_behind_the_rest(t):
    """Large sections come after all others, and only `_end` comes after them."""
    a = t.obj("a.s", RET + """
        .data\n .quad _edata, __bss_start, _end
        .bss\n .zero 8
        .section .lrodata,"al",@progbits\n .quad 1
        .section .ldata,"awl",@progbits\n .quad 2
        .section .lbss,"awl",@nobits\n .zero 8
        .section .rodata,"a",@progbits\n .quad 3
        # GCC forgets the flag for some of them.
        .section .ldata.DW.ref.x,"aw",@progbits\n .globl unmarked\nunmarked: .quad 4\n""")
    elf = t.elf(t.ld("p", a))
    bss = elf.section(".bss")
    large = [elf.section(name) for name in (".lrodata", ".ldata", ".lbss")]
    for sh in large:
        expect(bool(sh["sh_flags"] & SHF_X86_64_LARGE), True, f"{sh['name']} is marked")
        expect(sh["sh_addr"] >= bss["sh_addr"] + bss["sh_size"], True, f"{sh['name']} stands behind .bss")
    expect(large[0]["sh_flags"] & SHF_WRITE, 0, ".lrodata is read-only")
    expect(elf.section_names().count(".ldata"), 1, "sections named .ldata")
    expect(elf.home("unmarked"), ".ldata", "home of the unmarked one")
    expect(elf.sym("_edata")["value"] <= elf.sym("__bss_start")["value"] <= bss["sh_addr"], True, "_edata, __bss_start")
    expect(elf.sym("_end")["value"] >= max(sh["sh_addr"] + sh["sh_size"] for sh in large), True, "_end")


@case(differs={"lld": "leaves the calls for thread-local variables half as they were"})
def large_model_in_programs(t):
    """Code of the large model finds functions, data and thread-local variables."""
    a = """
        #include <stdio.h>
        extern int other(int); extern int theirs; extern __thread int far_own; __thread int own = 9;
        static __thread int hidden = 1, hidden_too = 2;
        static int number = 3; int shared = 4;
        static int fn(int x){ return x + number; }
        int main(void){ int (*p)(int) = other; hidden_too += hidden;
                        printf("%d %d %d %d %d %d\\n", other(1), fn(2), shared + theirs, p(5), own + far_own, hidden_too);
                        return 0; }"""
    b = "int theirs = 20; extern int shared; __thread int far_own = 30; int other(int x){ return x * 10 + shared; }"
    for name, (code, kind) in PROGRAMS.items():
        objs = [t.obj(f"{f}_{name}.c", src, "-O1", code, "-mcmodel=large") for f, src in (("a", a), ("b", b))]
        t.prints(t.link(f"p_{name}", *objs, kind), "14 5 24 54 39 3")


@case
def large_model_in_a_library(t):
    """A library of the large model works, with thread-local variables too."""
    t.obj("lib.c", """
        static __thread int count = 100; __thread int seen = 5; int table[70000] = {1, 2, 3}; int back(int);
        int next(int by){ count += by; seen++; return back(count) + table[2]; }""",
          "-O1", "-fPIC", "-mcmodel=large")
    t.link("libfar.so", "lib.o", "-shared", "-Wl,-z,defs", "-Wl,--unresolved-symbols=ignore-all")
    main = t.obj("main.c", """
        #include <stdio.h>
        int next(int); extern __thread int seen; int back(int x){ return x * 2; }
        int main(void){ int a = next(1), b = next(10); printf("%d %d %d\\n", a, b, seen); return 0; }""", "-fPIE")
    t.prints(t.link("p", main, "libfar.so", "-pie"), "205 225 7")


@case(differs={"lld": "doesn't know GOTPCREL64 and GOTPLT64"})
def large_model_relocations(t):
    """Every relocation that the large model has for the GOT and for stubs."""
    def function(name, body):
        return f"""
            .globl {name}
            .type {name}, @function
            {name}: push %rbx
            lea _GLOBAL_OFFSET_TABLE_(%rip), %rbx
            {body}
            pop %rbx
            ret
            """
    # GNU ld doesn't have them for IFUNCs.
    functions = ("own", "theirs", "chosen") if t.npkld else ("own", "theirs")
    asm = "\n".join([
        ".text",
        function("got64", "movabs $value@GOT, %rax\n mov (%rbx,%rax), %rax\n mov (%rax), %eax"),
        function("got32", "mov value@GOT(%rbx), %rax\n mov (%rax), %eax"),
        function("gotpcrel64", "lea distance(%rip), %rcx\n mov (%rcx), %rax\n mov (%rcx,%rax), %rax\n mov (%rax), %eax"),
        *(function(f"{kind}_{fn}", f"movabs ${fn}@{kind.upper()}, %rax\n {call}")
          for fn in functions
          for kind, call in (("gotplt", "call *(%rbx,%rax)"), ("pltoff", "add %rbx, %rax\n call *%rax"))),
        function("absent", "movabs $nowhere@GOT, %rax\n mov (%rbx,%rax), %rax"),
        '.weak nowhere\n .section .rodata,"a",@progbits\n distance: .quad value@GOTPCREL',
    ])
    t.obj("lib.c", "int theirs(void){ return 20; }", "-fPIC")
    t.link("libtheirs.so", "lib.o", "-shared")
    far = t.obj("far.s", asm)
    names = ["got64", "got32", "gotpcrel64", "absent", *(f"{kind}_{fn}" for fn in functions for kind in ("gotplt", "pltoff"))]
    main = t.obj("main.c", f"""
        #include <stdio.h>
        int value = 7; int own(void){{ return 10; }}
        static int thirty(void){{ return 30; }} static int (*pick(void))(void){{ return thirty; }}
        int chosen(void) __attribute__((ifunc("pick")));
        {" ".join(f"int {n}(void);" for n in names)}
        int main(void){{ printf("{"%d " * len(names)}\\n", {", ".join(f"{n}()" for n in names)}); return 0; }}""", "-fPIC")
    for kind in ("-pie", "-no-pie"):
        t.prints(t.link(f"p{kind}", main, far, "libtheirs.so", kind), "7 7 7 0 10 10 20 20" + " 30 30" * t.npkld)


@case(differs={"lld": "changes the offset in data as if it was in code"})
def offsets_for_tls_get_addr_stay_in_data(t):
    """Code that asked for the module's block gets the thread pointer, but data isn't code."""
    code = t.obj("code.s", """
        .text
        .globl look
        look: sub $8, %rsp
        lea near@tlsld(%rip), %rdi
        call __tls_get_addr@PLT
        mov near@dtpoff(%rax), %eax
        add $8, %rsp
        ret
        .globl offset
        .data
        offset: .quad near@dtpoff
        .section .tdata,"awT",@progbits
        .long 1, 2, 3
        near: .long 44
        .section .note.GNU-stack,"",@progbits""")
    main = t.obj("main.c", """
        #include <stdio.h>
        extern long offset; int look(void);
        int main(void) { printf("%d %ld\\n", look(), offset); return 0; }""")
    for kind in ("-pie", "-no-pie", "-static"):
        t.prints(t.link(f"p{kind}", main, code, kind), "44 12")


@case(differs={"lld": "changes only the shorter forms"})
def large_model_tls_in_programs(t):
    """A program doesn't call for thread-local variables, whichever register holds the GOT."""
    def function(name, model, register):
        return f"""
            .globl {name}
            .type {name}, @function
            {name}: push %rbx
            push %r15
            sub $8, %rsp
            lea _GLOBAL_OFFSET_TABLE_(%rip), {register}
            lea {name[4:]}@{model}(%rip), %rdi
            movabs $__tls_get_addr@PLTOFF, %rax
            add {register}, %rax
            call *%rax
            {"mov" if model == "tlsgd" else f"mov {name[4:]}@dtpoff"}(%rax), %eax
            add $8, %rsp
            pop %r15
            pop %rbx
            ret
            """
    asm = "\n".join([
        ".text",
        function("rbx_own", "tlsgd", "%rbx"), function("r15_own", "tlsgd", "%r15"),
        function("rbx_theirs", "tlsgd", "%rbx"), function("r15_theirs", "tlsgd", "%r15"),
        function("rbx_near", "tlsld", "%rbx"), function("r15_near", "tlsld", "%r15"),
        '.section .tdata,"awT",@progbits\n .globl own\nown: .long 11\nnear: .long 22\n.type own, @object',
    ]).replace("mov(%rax)", "mov (%rax)")
    t.obj("lib.c", "__thread int before = 1, theirs = 33;", "-fPIC")
    t.link("libtls.so", "lib.o", "-shared")
    code = t.obj("code.s", asm)
    names = "rbx_own r15_own rbx_theirs r15_theirs rbx_near r15_near".split()
    main = t.obj("main.c", f"""
        #include <stdio.h>
        {" ".join(f"int {n}(void);" for n in names)}
        int main(void){{ printf("{"%d " * len(names)}\\n", {", ".join(f"{n}()" for n in names)}); return 0; }}""", "-fPIC")
    for kind in ("-pie", "-no-pie"):
        exe = t.link(f"p{kind}", main, code, "libtls.so", kind)
        t.prints(exe, "11 11 33 33 22 22")
        if t.npkld:  # GNU ld makes a stub for it, which nothing uses
            elf = t.elf(exe)
            called = {name for table in (".rela.dyn", ".rela.plt") for _, _, name, _ in elf.relocs(table)}
            expect("__tls_get_addr" in called, False, "the program calls __tls_get_addr")


@case
def thread_local_offset_in_data(t):
    """A word of data can hold a variable's distance from the thread pointer."""
    a = t.obj("a.s", """
        .globl second\nsecond: mov where(%rip), %rax\n mov %fs:(%rax), %eax\n ret
        .data\nwhere: .quad pair@tpoff + 4\n""")
    main = t.obj("main.c", """
        int printf(const char *, ...); int second(void); __thread int pair[2] = {1, 2};
        int main(void){ printf("%d\\n", second()); return 0; }""", "-fPIE")
    for kind in ("-pie", "-no-pie", "-static"):
        t.prints(t.link(f"p{kind}", main, a, kind), "2")
    t.refused(t.ld_try("-shared", "-o", "libx.so", a), "NPKLD-TLS-003")


@case(differs={"lld": "takes them for numbers"})
def large_common_symbols(t):
    """Common symbols may be large too. One that any file takes for a small one stays near."""
    a = f"""
        #include <stdio.h>
        char big[{FAR}UL]; int little[4]; int both[70000]; int get(void);
        int main(void){{ big[{FAR - 1}UL] = 5; little[2] = 6; both[69999] = 7;
                         printf("%d %d %d\\n", big[{FAR - 1}UL], little[2], get()); return 0; }}"""
    b = "int both[70000]; int get(void){ return both[69999]; }"
    for name, (code, kind) in PROGRAMS.items():
        objs = [t.obj(f"a_{name}.c", a, "-O1", code, "-fcommon", "-mcmodel=medium"),
                t.obj(f"b_{name}.c", b, "-O1", code, "-fcommon")]
        for order in (objs, objs[::-1]):
            exe = t.link(f"p_{name}", *order, kind)
            t.prints(exe, "5 6 7")
            elf = t.elf(exe)
            expect([elf.home(n) for n in ("big", "little", "both")], [".lbss", ".bss", ".bss"], "homes")


@case(differs={"lld": "puts the copy into .bss, and other data out of reach", "bfd": "does the same"})
def copies_of_large_objects(t):
    """A copy of a library's large object stands among the program's large data."""
    def library(size):
        t.obj("lib.c", f"char huge[{size}UL]; int small = 5; char *at(unsigned long i){{ return &huge[i]; }}",
              "-O1", "-fPIC", "-mcmodel=medium")
        t.link("libhuge.so", "lib.o", "-shared")

    library(FAR)
    main = t.obj("main.c", f"""
        #include <stdio.h>
        extern char huge[{FAR}UL]; extern int small; int zeros[10]; char *at(unsigned long);
        int main(void){{ huge[{FAR - 1}UL] = 9; zeros[9] = 1;
                         printf("%d %d %d\\n", *at({FAR - 1}UL), small, zeros[9]); return 0; }}""",
                 "-O1", "-fno-pie", "-mcmodel=medium")
    exe = t.link("p", main, "libhuge.so", "-no-pie")
    expect([t.elf(exe).home(n) for n in ("huge", "small")], [".lbss", ".bss"], "homes of the copies")
    library(100)  # the loader copies as much as there is, and doesn't have to fill 2 GiB of memory
    t.prints(exe, "9 5 1")


@case
def exceptions_in_far_code(t):
    """Exceptions find their way through code of the medium and the large model."""
    a = """
        #include <cstdio>
        #include <stdexcept>
        int thrower(int); struct Loud { ~Loud(){ std::puts("gone"); } }; extern const char *const words[];
        int main(){
            int sum = 0;
            for (int i = 0; i < 2; i++) {
                try { Loud l; sum += thrower(i) + 1; }
                catch (const std::runtime_error &e) { std::printf("caught %s\\n", e.what()); sum += 100; }
            }
            std::printf("%d %s\\n", sum, words[1]); }"""
    b = """
        #include <stdexcept>
        int thrower(int x){ if (x == 1) throw std::runtime_error("one"); return x; }
        extern const char *const words[] = {"zero", "one"};"""
    for model in ("-mcmodel=medium", "-mcmodel=large"):
        for name, (code, kind) in PROGRAMS.items():
            flags = ("-O1", code, model) + (("-mlarge-data-threshold=1",) if model == "-mcmodel=medium" else ())
            name += model[9:]
            objs = [t.obj(f"{f}_{name}.cc", src, *flags) for f, src in (("a", a), ("b", b))]
            t.prints(t.link(f"p_{name}", *objs, kind, cc="g++"), "gone\ngone\ncaught one\n101 one")


@case(differs={"lld": "refuses unwind records that hold addresses"})
def far_code_for_one_place_is_moved(t):
    """-z notext takes code that wasn't made for being moved, and exceptions find their way through that too."""
    main = """
        #include <cstdio>
        #include <stdexcept>
        int through(int); int caught(int); extern int gone;
        int main(){
            int first = caught(3);
            try { through(5); } catch (const std::exception &e) { std::printf("%d %d %s\\n", first, gone, e.what()); } }"""
    there = """
        #include <stdexcept>
        int gone; struct Guard { ~Guard(){ gone++; } };
        int through(int n){ Guard g; if (n > 1) throw std::runtime_error("from there"); return n; }
        int caught(int n){ try { return through(n); } catch (const std::exception &) { return 40 + gone; } }"""
    objs = [t.obj(f"{name}.cc", src, "-O1", "-fno-pie", "-mcmodel=large") for name, src in (("main", main), ("there", there))]
    t.prints(t.link("p", *objs, "-pie", "-Wl,-z,notext", cc="g++"), "41 2 from there")
    t.link("libthere.so", objs[1], "-shared", "-Wl,-z,notext", cc="g++")
    t.prints(t.link("q", objs[0], "libthere.so", "-pie", "-Wl,-z,notext", cc="g++"), "41 2 from there")


@case(differs={"lld": "keeps the slot for operations without a prefix"})
def operations_hold_addresses(t):
    """In a program at a fixed address, an operation with a slot of the GOT takes the address instead."""
    operations = ("add", "or", "adc", "sbb", "and", "sub", "xor", "cmp", "test")
    registers = ("rax", "rbx", "rdi", "rbp", "r8", "r12", "r13", "r15", "ecx", "r9d")
    # Each function does the operation on its argument with the carry flag set, and returns the
    # register and the flags. Its twin has the address in a variable.
    def function(name, operation, register, operand):
        wide = register if register[0] != "e" and register[-1] != "d" else {"ecx": "rcx", "r9d": "r9"}[register]
        operands = f"%{register}, {operand}" if operation == "test" else f"{operand}, %{register}"
        return f"""
            .globl {name}
            {name}: push %rbx\n push %rbp\n push %r12\n push %r13\n push %r15
            mov %rdi, %{wide}\n stc
            {operation} {operands}
            pushfq\n mov %{wide}, %rax\n pop %rdx\n and $0x8c5, %edx
            pop %r15\n pop %r13\n pop %r12\n pop %rbp\n pop %rbx\n ret\n"""
    names = [(f"{o}_{r}", o, r) for o in operations for r in registers]
    a = t.obj("a.s", ".text\n" + "".join(function(f"slot_{n}", o, r, "there@GOTPCREL(%rip)") +
                                         function(f"plain_{n}", o, r, "address(%rip)") for n, o, r in names)
                     + ".data\n address: .quad there\n .globl there\n there: .quad 1\n")
    declare = "".join(f"struct pair slot_{n}(long), plain_{n}(long);\n" for n, _, _ in names)
    main = """
        #include <stdio.h>
        struct pair { long value, flags; }; extern long there;
        #define TRY(n) for (int i = 0; i < 7; i++) { struct pair x = slot_##n(in[i]), y = plain_##n(in[i]);\\
            if (x.value != y.value || x.flags != y.flags) printf("%s of %lx: %lx %lx, not %lx %lx\\n", #n, in[i], \\
                                                                 x.value, x.flags, y.value, y.flags); }
        """ + declare + """
        int main(void){ long at = (long)&there, in[] = {0, 1, -1, at, at - 1, at + 1, 1L << 63};
        """ + "".join(f"TRY({n})" for n, _, _ in names) + " return 0; }"
    for flag, code in (("-static", "-fno-pie"), ("-no-pie", "-fno-pie"), ("-pie", "-fPIE")):
        t.prints(t.link("p" + flag, t.obj(f"m{flag}.c", main, code), a, flag), "")
    # What stands above 2 GiB doesn't fit into an instruction.
    far = "-Ttext-segment=0x200000000" if t.linker == "bfd" else "--image-base=0x200000000"
    for args, slots in (([], False), (["--no-relax"], True), ([far], True), (["-pie"], True)):
        expect(".got" in t.elf(t.ld("q", a, "-e", "there", *args)).section_names(), slots, f"a slot is left with {args}")


@case(differs={"lld": "doesn't know GOTPCRELX with a prefix of six bytes"})
def instructions_of_apx(t):
    """Instructions with the longer prefixes of APX find variables, shared and thread-local ones."""
    a = t.obj("a.s", """
        .globl _start, own, value
        _start: mov value@GOTPCREL(%rip), %r16
        add value@GOTPCREL(%rip), %r17
        add %r8, value@GOTPCREL(%rip), %r16
        mov own@gottpoff(%rip), %r16
        mov own@gottpoff(%rip), %r31
        add own@gottpoff(%rip), %r25
        add %r8, own@gottpoff(%rip), %r16
        add own@gottpoff(%rip), %r17, %rdx
        {nf} add own@gottpoff(%rip), %r17
        lea own@tlsdesc(%rip), %r31
        call *own@tlscall(%rax)
        .data\nvalue: .quad 1
        .section .tdata,"awT",@progbits\n .quad 0\nown: .quad 2\n""")
    elf = t.elf(t.ld("p", a))
    text, start = elf.content(".text"), elf.section(".text")["sh_addr"]
    expect(text[26:].hex(), "".join("""
        d5 18 c7 c0 f8 ff ff ff
        d5 19 c7 c7 f8 ff ff ff
        d5 19 81 c1 f8 ff ff ff
        62 d4 fc 10 81 c0 f8 ff ff ff
        62 fc ec 18 81 c1 f8 ff ff ff
        62 fc fc 0c 81 c1 f8 ff ff ff
        d5 19 c7 c7 f8 ff ff ff
        66 90""".split()), "thread-local variables of the program")
    value = elf.sym("value")["value"]
    expect(text[8:16], bytes.fromhex("d51881c1") + value.to_bytes(4, "little"), "the addition that holds the address")
    if t.npkld:  # GNU ld makes constants of these
        load, slot = (start + stop + int.from_bytes(text[stop - 4:stop], "little", signed=True) for stop in (8, 26))
        expect((text[:3].hex(), load), ("d5488d", value), "the load that became an address")
        expect((slot, elf.content(".got")), (elf.section(".got")["sh_addr"], value.to_bytes(8, "little")), "the slot")

    t.obj("lib.c", "__thread int before, theirs;", "-fPIC")
    t.link("libtls.so", "lib.o", "-shared")
    b = t.obj("b.s", """
        .globl _start\n_start: mov theirs@gottpoff(%rip), %r16
        lea theirs@tlsdesc(%rip), %r31
        call *theirs@tlscall(%rax)\n""")
    elf = t.elf(t.ld("q", b, "libtls.so"))
    text, start = elf.content(".text"), elf.section(".text")["sh_addr"]
    slots = {start + stop + int.from_bytes(text[stop - 4:stop], "little", signed=True) for stop in (8, 16)}
    expect(slots, {off for off, kind, name, _ in elf.relocs(".rela.dyn") if (kind, name) == (18, "theirs")}, "slot")
    expect((text[:4].hex(), text[8:12].hex(), text[16:].hex()), ("d5488b05", "d54c8b3d", "6690"), "loads from it")


@case
def scripts_and_large_data(t):
    """Sections that a script doesn't name stay near, even if it ends with large ones."""
    a = t.obj("a.s", RET + """
        .data\n .quad 1
        .section .extra,"aw",@progbits\n .quad 2
        .section .zeros,"aw",@nobits\n .zero 8
        .bss\n .zero 8
        .section .ldata,"awl",@progbits\n .quad 3
        .section .lbss,"awl",@nobits\n .zero 8\n""")
    t.file("s.ld", """
        SECTIONS {
          .text 0x400000 : { *(.text) }
          .data 0x500000 : { *(.data) }
          .bss : { *(.bss) }
          .lbss : { *(.lbss) *(LARGE_COMMON) }
          .ldata ALIGN(4096) : { *(.ldata) }
        }""")
    elf = t.elf(t.ld("p", "-T", "s.ld", a))
    names = sorted((n for n in elf.section_names() if elf.section(n)["sh_addr"] >= 0x500000),
                   key=lambda n: elf.section(n)["sh_addr"])
    expect(names, [".data", ".extra", ".bss", ".zeros", ".lbss", ".ldata"], "order")


@case(differs={"lld": "puts .lrodata in front"})
def large_data_with_ttext(t):
    """-Ttext leaves large data behind the rest."""
    a = t.obj("a.s", RET + """
        .data\n .quad _edata, _end
        .bss\n .zero 8
        .section .lrodata,"al",@progbits\n .quad 1
        .section .ldata,"awl",@progbits\n .quad 2
        .section .lbss,"awl",@nobits\n .zero 8\n""")
    elf = t.elf(t.ld("p", "-Ttext=0x600000", a))
    order = sorted((".data", ".bss", ".lbss", ".lrodata", ".ldata"), key=lambda n: elf.section(n)["sh_addr"])
    expect(order, [".data", ".bss", ".lbss", ".lrodata", ".ldata"], "order")
    expect(elf.sym("_edata")["value"] <= elf.section(".bss")["sh_addr"], True, "_edata")
    expect(elf.sym("_end")["value"] >= elf.section(".ldata")["sh_addr"] + 8, True, "_end")


# --- split stacks ------------------------------------------------------------

# A function that checks its stack, and takes more of it at each level than a new piece has to
# spare. What it calls was compiled without that and just takes 200 kB.
DEEP = """
    #include <stdio.h>
    int deep(int);
    __attribute__((noinline)) int level(int n){
        volatile char b[700]; b[n & 511] = (char)n;
        int r = deep(n) + b[n & 511]; return n ? r + level(n - 1) : r; }
    int main(void){ printf("%d\\n", level(300)); return 0; }"""
TAKES_MUCH = """int deep(int n){ volatile char big[200000]; big[n] = 1;
                 for (int i = 0; i < 200000; i += 1000) big[i] = (char)i; return 1; }"""


def split_stack_programs(t, protection):
    deep = t.obj("deep.c", TAKES_MUCH, "-O1")
    for cc in ("gcc", os.path.join(LLVM_BIN, "clang")):
        for opt in ("-O0", "-O2"):
            t.file("level.c", DEEP)
            t.must([cc, "-c", "level.c", "-o", "level.o", opt, "-fPIE", "-fsplit-stack", protection])
            for kind in ("-pie", "-static"):
                t.prints(t.link("p", "level.o", deep, kind, "-fsplit-stack"), "1163")


@case(differs={"bfd": "leaves the check as it is, and the program crashes"})
def split_stack_programs_call_ordinary_code(t):
    """Functions that check their stack see to it that ordinary code finds enough of it."""
    split_stack_programs(t, "-fcf-protection=none")


@case(differs={"lld": "doesn't look for the check behind endbr64", "bfd": "leaves the check as it is"})
def split_stack_programs_with_endbr64(t):
    """They do that too when they begin with a mark for indirect calls, as GCC often writes them."""
    split_stack_programs(t, "-fcf-protection=full")


@case(differs={"lld": "joins them, and the program may crash", "bfd": "joins them, and the program may crash"})
def split_stacks_and_others_in_one_object(t):
    """Nobody could tell them apart later, so -r only joins such code with its like, or with data."""
    t.file("level.c", DEEP)
    t.must(["gcc", "-c", "level.c", "-o", "level.o", "-fPIE", "-fsplit-stack"])
    t.refused(t.ld_try("-r", "-o", "j.o", "level.o", t.obj("deep.c", TAKES_MUCH)), "NPKLD-REL-011", "deep.o has not")
    joined = t.ld("j.o", "level.o", t.obj("data.c", "int number = 1;"), "-r")
    t.prints(t.link("p", joined, "deep.o", "-fsplit-stack"), "1163")


NOTE_SPLIT = '.section .note.GNU-split-stack,"",@progbits\n'
NOTE_NO_SPLIT = '.section .note.GNU-no-split-stack,"",@progbits\n'


def checking(name, check, *calls):
    return f"""
        .globl {name}\n .type {name}, @function
        {name}: {check}\n jb 1f
        2: """ + "".join(f"call {c}\n" for c in calls) + f""" ret
        1: call __morestack\n ret\n jmp 2b
        .size {name}, . - {name}\n"""


@case(differs={"bfd": "leaves such functions as they are"})
def checks_of_split_stacks(t):
    """The check at the start of a function asks for 16 KiB more, or always says no, if ordinary code is called."""
    small = "cmp %fs:0x70, %rsp"
    large = "lea -0x1234(%rsp), %{0}\n cmp %fs:0x70, %{0}"
    a = t.obj("a.s", RET + checking("small", small, "ordinary") + checking("large", large.format("r11"), "ordinary")
              + checking("other", large.format("r10"), "small", "of_library") + checking("same", small, "small", "label")
              + NOTE_SPLIT)
    b = t.obj("b.s", ".globl ordinary, label\n .type ordinary, @function\n ordinary: ret\n label: ret\n")
    more = t.obj("more.s", """.globl __morestack, __morestack_non_split
        .type __morestack, @function\n __morestack: ret
        .type __morestack_non_split, @function\n __morestack_non_split: ret\n""" + NOTE_SPLIT + NOTE_NO_SPLIT)
    lib = t.link("lib.so", t.obj("lib.c", "void of_library(void){}", "-fPIC"), "-shared")
    elf = t.elf(t.ld("p", a, b, more, lib, "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2"))
    text, base = elf.content(".text"), elf.section(".text")["sh_addr"]

    def body(name):
        s = elf.sym(name)
        return text[s["value"] - base:s["value"] - base + s["size"]], s["value"]

    # What the function calls when its stack doesn't do.
    def asks(name):
        code, at = body(name)
        call = len(code) - 2 - 1 - 5  # before the ret and a short jmp
        expect(code[call], 0xE8, f"opcode of the call in {name}")
        to = at + call + 5 + int.from_bytes(code[call + 1:call + 5], "little", signed=True)
        return next(n for n in ("__morestack", "__morestack_non_split") if elf.sym(n)["value"] == to)

    for name, start, to in (("small", "f90f1f840000000000", "__morestack_non_split"),
                            ("large", "4c8d9c24ccadffff644c3b1c2570000000", "__morestack_non_split"),
                            ("other", "4c8d9424ccadffff644c3b142570000000", "__morestack_non_split"),
                            ("same", "64483b242570000000", "__morestack")):
        expect(body(name)[0][:len(start) // 2].hex(), start, f"start of {name}")
        expect(asks(name), to, f"what {name} calls for more")

    if t.npkld:  # ld.lld names the other function
        kept = t.elf(t.ld("q", "-q", a, b, more, lib, "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2")).kept_relocs(".text")
        expect([about for _, _, about, _ in kept if about.startswith("__morestack")],
               ["__morestack_non_split"] * 3 + ["__morestack"], "relocations of these calls")
    if t.npkld:  # as gold; ld.lld takes the option too, but looks at it only for PowerPC
        elf = t.elf(t.ld("p2", a, b, more, lib, "--split-stack-adjust-size=256", "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2"))
        text, base = elf.content(".text"), elf.section(".text")["sh_addr"]
        expect(body("large")[0][:8].hex(), "4c8d9c24ccecffff", "start of large with 256 bytes more")


@case(differs={"bfd": "links them as they are"})
def split_stacks_that_cannot_grow(t):
    """If a function that checks its stack calls ordinary code and can't ask for more, that's an error."""
    b = t.obj("b.s", ".globl ordinary\n .type ordinary, @function\n ordinary: ret\n")
    more = t.obj("more.s", ".globl __morestack, __morestack_non_split\n __morestack: ret\n __morestack_non_split: ret\n"
                 + NOTE_SPLIT + NOTE_NO_SPLIT)
    # An unknown check, unless a note says that some functions of the file have none.
    unknown = RET + checking("odd", "sub $8, %rsp\n cmp %fs:0x70, %rsp", "ordinary")
    a = t.obj("a.s", unknown + NOTE_SPLIT)
    t.refused(t.ld_try("-o", "p", a, b, more), "NPKLD-REL-010", "'ordinary' in odd: a function that checks its stack")
    t.ld("p", t.obj("a2.s", unknown + NOTE_SPLIT + NOTE_NO_SPLIT), b, more)
    # Nothing to call for more.
    c = t.obj("c.s", RET + checking("small", "cmp %fs:0x70, %rsp", "ordinary") + NOTE_SPLIT)
    only = t.obj("only.s", ".globl __morestack\n __morestack: ret\n" + NOTE_SPLIT)
    t.refused(t.ld_try("-o", "p", c, b, only), "NPKLD-REL-010", "to ask for more: __morestack_non_split isn't defined")
    if t.npkld:  # ld.lld doesn't notice
        d = t.obj("d.s", RET + checking("far", "cmp %fs:0x70, %rsp", "ordinary").replace("1: call __morestack", "1: call *there(%rip)")
                  + ".data\n there: .quad __morestack\n" + NOTE_SPLIT)
        t.refused(t.ld_try("-o", "p", d, b, more), "NPKLD-REL-010", "'far': a function that checks its stack")
