"""Symbol resolution: which definition a name means, and what modules share."""

import os
import re

from harness import (DT_NEEDED, DT_RUNPATH, LLVM_BIN, PT_LOAD, SHN_ABS, SHN_UNDEF, SHT_DYNSYM, STB_GLOBAL, STB_LOCAL,
                     STB_WEAK, STT_FUNC, STT_GNU_IFUNC, STV_DEFAULT, STV_HIDDEN, STV_PROTECTED, case, expect, expect_in,
                     expect_not_in)

DT_TEXTREL = 22
MODES = {"pie": ("-fPIE", "-pie"), "static": ("-static",), "no-pie": ("-fno-pie", "-no-pie")}


@case
def comdat_copies_become_one(t):
    """An inline function's static variable is one variable, in every kind of program."""
    head = """
        inline int f(int x){ static int n=0; n+=x; return n; }
        template<class T> T g(T a){ return a+1; }
        int other(int);
    """
    a = head + """
        extern "C" int printf(const char*, ...);
        int main(){ int a=f(1), b=other(2), c=f(3); printf("%d %d %d %d\\n",a,b,c,g(4)); }
    """
    b = head + "int other(int y){ return f(y)*10+g(1); }"
    for name, flags in MODES.items():
        objs = [t.obj(f"a_{name}.cpp", a, *flags[:1]), t.obj(f"b_{name}.cpp", b, *flags[:1])]
        t.prints(t.link(f"p_{name}", *objs, *flags, cc="g++"), "1 32 6 5")


@case
def exceptions_unwind(t):
    """Exceptions run destructors on their way, in every kind of program."""
    src = """
        #include <cstdio>
        #include <stdexcept>
        struct D{ ~D(){ puts("dtor"); } };
        __attribute__((noinline)) void thrower(int x){ D d; if(x) throw std::runtime_error("boom"); }
        int main(){ try { thrower(1); } catch(std::exception&e){ printf("caught %s\\n", e.what()); } }
    """
    for name, flags in MODES.items():
        t.prints(t.link(f"p_{name}", t.obj(f"e_{name}.cpp", src, *flags[:1]), *flags, cc="g++"),
                 "dtor\ncaught boom")


@case(differs={"lld": "finds the record of no code, so nobody catches the exception"})
def record_of_no_code_hides_no_other(t):
    """Clang makes unwind records for blocks that are empty. What begins there has its own record."""
    t.obj("a.s", """
        .text
        empty: .cfi_startproc
        .cfi_endproc
        .globl through
        through: .cfi_startproc
        push %rbp
        .cfi_adjust_cfa_offset 8
        call thrower
        pop %rbp
        .cfi_adjust_cfa_offset -8
        ret
        .cfi_endproc""")
    t.obj("m.cpp", """
        #include <cstdio>
        extern "C" void thrower(void){ throw 1; } extern "C" void through(void);
        int main(){ try { through(); } catch (int) { puts("caught"); } }""")
    result = t.cc_link("p", "m.o", "a.o", cc="g++")
    expect((result.rc, result.err), (0, ""), "the link")
    t.prints("p", "caught")


# Functions that call each other, down to one that throws. Their unwind records hold addresses, of 8 bytes and of 4.
OWN_RECORDS = """
        .text
        .hidden wide, short
        .globl wide
        wide: sub $8, %rsp
        call thrower
        add $8, %rsp
        ret
        .globl short
        short: sub $8, %rsp
        call wide
        add $8, %rsp
        ret
        end:
        .section .eh_frame,"a",@unwind
        .macro record format, size, code, stop
        1: .long 3f - 2f
        2: .long 0
        .byte 1
        .string "zR"
        .byte 1, 0x78, 16, 1, \\format, 0x0c, 7, 8, 0x90, 1
        .balign 8
        3: .long 5f - 4f
        4: .long 4b - 1b
        .\\size \\code, \\stop - \\code
        .byte 0, 0x44, 0x0e, 16, 0x49, 0x0e, 8
        .balign 8
        5:
        .endm
        record 0, quad, wide, short
        record 3, long, short, end
"""


@case(differs={"lld": "refuses it", "bfd": "refuses short addresses"})
def unwind_records_need_no_loader(t):
    """Where an image can be loaded anywhere, addresses in its unwind records become distances. The loader has
    nothing to do with them, so -z notext isn't needed either."""
    # Of this one, nothing but the record holds addresses, since it catches without naming a type.
    guard = t.obj("guard.cc", """
        int shorter(int) __asm__("short");
        int guard(int n) { try { return shorter(n); } catch (...) { return n + 1; } }""", "-O1", "-fno-pie")
    expect({r[1] for r in t.elf(guard).relocs(".rela.eh_frame")}, {2, 10}, "types of relocations in it")
    main = t.obj("main.cc", """
        #include <cstdio>
        int guard(int); int main() { printf("%d\\n", guard(4)); }""", "-fPIC")
    parts = [guard, t.obj("own.s", OWN_RECORDS), t.obj("thrower.cc", 'extern "C" void thrower(int n) { throw n; }', "-fPIC")]
    t.link("libguard.so", *parts, "-shared", cc="g++")
    for name, args in (("moved", [main, *parts, "-pie"]), ("alone", [main, *parts, "-static-pie"]),
                       ("fixed", [main, *parts, "-no-pie"]), ("user", [main, "libguard.so"])):
        t.prints(t.link(name, *args, cc="g++"), "5")
    for name in ("moved", "alone", "libguard.so"):
        elf = t.elf(name)
        start, size = (elf.section(".eh_frame")[what] for what in ("sh_addr", "sh_size"))
        expect([r for r in elf.relocs(".rela.dyn") if start <= r[0] < start + size], [], f"what the loader changes in {name}")
        expect(elf.dynamic(DT_TEXTREL), [], f"mark of {name}")
    # With --emit-relocs they say what's there now: distances (2, 24), or some to a slot (9).
    elf = t.elf(t.link("kept", main, *parts, "-pie", "-Wl,--emit-relocs", cc="g++"))
    kept = {(r[1], r[2]) for r in elf.kept_relocs(".eh_frame")}
    for one in ((9, "__gxx_personality_v0"), (24, "wide"), (2, "short"), (2, ".gcc_except_table")):
        expect_in(one, kept, "relocations that are kept")
    expect({r[1] for r in elf.kept_relocs(".eh_frame")} - {2, 9, 24}, set(), "other types")


@case(differs={"lld": "refuses it"})
def unwind_records_without_their_routine(t):
    """If nobody defines a weak routine for exceptions, they pass by. That it's absent isn't a distance."""
    parts = [t.obj("m.cc", """
        #include <cstdio>
        extern "C" void thrower() { throw 3; }
        extern "C" void between();
        int main() { try { between(); } catch (int n) { std::printf("%d\\n", n); } }""", "-fPIC"), t.obj("between.s", """
        .weak nobody
        .globl between
        .type between, @function
        between: .cfi_startproc
        .cfi_personality 0, nobody
        sub $8, %rsp
        .cfi_adjust_cfa_offset 8
        call thrower@PLT
        add $8, %rsp
        ret
        .cfi_endproc""")]
    for kind in "-pie", "-no-pie", "-static", "-static-pie":
        t.prints(t.link("p", *parts, kind, cc="g++"), "3")


# A program that stops behind each instruction while it calls CALLED, and counts those in the stubs of
# the linker, and from how many of them the unwinder doesn't find the function that calls.
STEPPER = """
    #include <ctype.h>
    #include <execinfo.h>
    #include <link.h>
    #include <signal.h>
    #include <stdio.h>
    #include <ucontext.h>
    OWN
    extern char __start_calling[], __stop_calling[];
    static unsigned long low, high;
    static int seen, lost;
    static int find(struct dl_phdr_info *info, size_t size, void *data) {
        for (int i = 0; i < info->dlpi_phnum; i++) {
            const ElfW(Phdr) *p = &info->dlpi_phdr[i];
            if (p->p_type == PT_LOAD && p->p_flags & PF_X) { low = info->dlpi_addr + p->p_vaddr; high = low + p->p_memsz; }
        }
        return 1; // the first one is the program
    }
    static int calls(void *at) { return (char *)at >= __start_calling && (char *)at < __stop_calling; }
    static void step(int number, siginfo_t *info, void *context) {
        unsigned long at = ((ucontext_t *)context)->uc_mcontext.gregs[REG_RIP];
        if (at < low || at >= high || calls((void *)at) || at == (unsigned long)DONE) return;
        void *trace[32]; int found = 0;
        for (int n = backtrace(trace, 32), i = 0; i < n; i++) found |= calls(trace[i]);
        seen++; lost += !found;
    }
    __attribute__((noinline, section("calling"))) int caller(int x) {
        __asm__ volatile("pushfq; orl $0x100, (%%rsp); popfq" ::: "cc", "memory"); // the trap flag
        int got = CALLED(x);
        __asm__ volatile("pushfq; andl $~0x100, (%%rsp); popfq" ::: "cc", "memory");
        return got;
    }
    int main(void) {
        void *trace[4]; backtrace(trace, 4); dl_iterate_phdr(find, 0);
        struct sigaction act = {.sa_sigaction = step, .sa_flags = SA_SIGINFO}; sigaction(SIGTRAP, &act, 0);
        caller(5);
        printf("%d %d\\n", seen, lost); }"""
STEPPED = "-O1", "-D_GNU_SOURCE", "-mno-red-zone", "-fno-builtin"


def with_records(t, name):
    """The ranges of addresses that have an unwind record."""
    found = re.findall(r"FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", t.must(["readelf", "-wf", name]).out)
    return {(int(start, 16), int(end, 16)) for start, end in found}


@case(differs={"lld": "has no records for stubs"})
def callers_are_found_from_stubs(t):
    """Someone who looks at the stack at any moment, as profilers do, finds the caller from each instruction of a stub."""
    source = STEPPER.replace("OWN", "").replace("DONE", "0")
    marked = t.obj("marked.c", source, *STEPPED, "-DCALLED=isalnum")
    plain = t.obj("plain.c", source, *STEPPED, "-DCALLED=isalnum", "-fPIC", "-fcf-protection=none")
    taken = t.obj("taken.c", "int isalnum(int); int (*get(void))(int) { return isalnum; }", "-O1", "-fPIC", "-fno-builtin")
    # The first call goes on to the loader, unless that had to find all functions before.
    for args, steps, home in (([marked, "-no-pie", "-Wl,-z,lazy"], 7, ".plt.sec"), ([marked, "-no-pie", "-Wl,-z,now"], 2, ".plt.sec"),
                              ([plain, "-pie", "-Wl,-z,lazy"], 5, ".plt"), ([plain, "-pie", "-Wl,-z,now"], 1, ".plt"),
                              ([plain, taken, "-pie", "-Wl,-z,now"], 1, ".plt.got")):
        t.prints(t.link("p", *args), f"{steps} 0")
        ranges = with_records(t, "p")
        for sh in t.elf("p").shdrs[1:]:
            if sh["name"] in (".plt", ".plt.got", ".plt.sec"):
                expect_in((sh["sh_addr"], sh["sh_addr"] + sh["sh_size"]), ranges, f"records with {args}")
        expect_in(home, t.elf("p").section_names(), "where the stub should be")


@case(differs={"lld": "has no records for stubs", "bfd": "has none in a static program"})
def callers_are_found_from_stubs_of_ifuncs(t):
    """The same for a function that the program chooses when it starts, in static programs too."""
    own = """static int one(int x) { return x + 1; } static void *choose(void) { return one; }
             int chosen(int) __attribute__((ifunc("choose")));"""
    source = STEPPER.replace("OWN", own).replace("DONE", "one")
    marked = t.obj("marked.c", source, *STEPPED, "-DCALLED=chosen")
    plain = t.obj("plain.c", source, *STEPPED, "-DCALLED=chosen", "-fPIC", "-fcf-protection=none")
    for args in ([marked, "-no-pie"], [plain, "-pie"], [marked, "-static"], [plain, "-static-pie"]):
        r = t.run(t.link("p", *args))
        steps, lost = map(int, r.out.split())
        expect((steps > 0, lost), (True, 0), f"places in the stub, and those from which nobody is found, with {args}")


@case(differs={"lld": "has no records for stubs"})
def records_for_stubs_are_an_extra(t):
    """They're only added to those of the inputs, and --no-ld-generated-unwind-info leaves them out."""
    t.link("libf.so", t.obj("f.c", "int f(void){ return 7; }", "-fPIC"), "-shared")
    call = ".globl _start\n_start: .cfi_startproc\n call f@PLT\n mov %eax, %edi\n mov $60, %eax\n syscall\n .cfi_endproc"
    a = t.obj("a.s", call)
    b = t.obj("b.s", call.replace(".cfi_startproc\n", "").replace(".cfi_endproc", ""))
    dynamic = ["libf.so", "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2", "-rpath", str(t.dir)]
    for args, wanted in ([a], {".text", ".plt"}), ([a, "--no-ld-generated-unwind-info"], {".text"}), (
            [a, "--no-ld-generated-unwind-info", "--ld-generated-unwind-info"], {".text", ".plt"}), ([b], set()):
        elf = t.elf(t.ld("p", *args, *dynamic, "--eh-frame-hdr"))
        starts = {start for start, _ in with_records(t, "p")}
        expect({sh["name"] for sh in elf.shdrs[1:] if sh["sh_addr"] in starts}, wanted, f"sections with a record with {args}")
        expect(t.run("p").rc, 7, f"exit code with {args}")
    # What a CIE of the inputs says otherwise doesn't hold for stubs: here the return address isn't in its place.
    odd = t.obj("odd.s", call.replace(" call", " .cfi_undefined rip\n .cfi_return_column 15\n call"))
    for one in odd, a:
        elf = t.elf(t.ld("p", one, *dynamic, "--eh-frame-hdr"))
        shown = t.must(["readelf", "-wF", "p"]).out.replace("\n\n", "\n").split("FDE ")
        record = next(text for text in shown if f"pc={elf.section('.plt')['sh_addr']:016x}" in text)
        expect_in("rsp+16   c-8", record, "the first line for .plt")


@case
def stubs_far_from_unwind_records(t):
    """A script can put stubs where no distance in a record reaches. They go without one, and nothing else is wrong."""
    t.link("libf.so", t.obj("f.c", "int f(void){ return 7; }", "-fPIC"), "-shared")
    a = t.obj("a.s", """
        .globl _start
        _start: call f@PLT
        mov %eax, %edi
        mov $60, %eax
        syscall
        .section .between,"aw"
        .byte 1
        .section .near,"ax"
        .cfi_startproc
        ret
        .cfi_endproc""")
    # What's in between keeps ld.lld from making one segment of 4 GiB.
    t.file("s.ld", """SECTIONS {
        . = 0x400000 + SIZEOF_HEADERS;
        .interp : { *(.interp) } .gnu.hash : { *(.gnu.hash) } .hash : { *(.hash) } .dynsym : { *(.dynsym) }
        .dynstr : { *(.dynstr) } .gnu.version : { *(.gnu.version) } .rela.plt : { *(.rela.plt) }
        .eh_frame_hdr : { *(.eh_frame_hdr) } .eh_frame : { *(.eh_frame) }
        . = ALIGN(0x1000); .near : { *(.near) }
        . = ALIGN(0x1000); .between : { *(.between) }
        . = 0x100000000; .text : { *(.text) } .plt : { *(.plt) }
        . = ALIGN(0x1000); .dynamic : { *(.dynamic) } .got : { *(.got) } .got.plt : { *(.got.plt) } }""")
    for more in [], ["--eh-frame-hdr"]:
        elf = t.elf(t.ld("p", a, "libf.so", "-T", "s.ld", "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2", *more))
        near = elf.section(".near")
        expect_in((near["sh_addr"], near["sh_addr"] + 1), with_records(t, "p"), "records")
        expect(t.run("p").rc, 7, f"exit code with {more}")


@case
def program_replaces_library_function(t):
    """A library's call of its own function reaches the program's definition of it."""
    t.obj("lib.c", "int hook(void){ return 1; } int call_hook(void){ return hook(); }", "-fPIC")
    main = t.obj("main.c", """
        int printf(const char*, ...); int call_hook(void);
        int hook(void){ return 2; }
        int main(void){ printf("%d %d\\n", hook(), call_hook()); return 0; }""")
    t.link("libhook.so", "lib.o", "-shared")
    t.prints(t.link("after", main, "libhook.so"), "2 2")
    t.prints(t.link("before", "-Wl,--no-as-needed", "libhook.so", main), "2 2")
    expect(t.elf("before").dynsym("hook")["shndx"] != SHN_UNDEF, True, "hook is exported")


@case
def program_replaces_versioned_function(t):
    """The same if the library's definition has a version."""
    t.obj("lib.c", "int shared_fn(void){ return 1; } int call_it(void){ return shared_fn(); }", "-fPIC")
    t.file("v.map", "V1 { global: shared_fn; call_it; local: *; };")
    t.link("libv.so", "lib.o", "-shared", "-Wl,--version-script=v.map")
    main = t.obj("m.c", """
        int printf(const char*, ...); int call_it(void);
        int shared_fn(void){ return 2; }
        int main(void){ printf("%d\\n", call_it()); return 0; }""")
    t.prints(t.link("p", "-Wl,--no-as-needed", "libv.so", main), "2")


@case
def library_calls_back_into_program(t):
    """A name that only a library leaves undefined is exported by the program."""
    t.obj("lib.c", "extern int app_hook(int); int lib_call(int x){ return app_hook(x)+1; }", "-fPIC")
    t.link("libc1.so", "lib.o", "-shared")
    main = t.obj("m.c", """
        int printf(const char*, ...); int lib_call(int);
        int app_hook(int x){ return x*10; } int unused_hook(int x){ return x; }
        int main(void){ printf("%d\\n", lib_call(4)); return 0; }""")
    t.prints(t.link("p", main, "libc1.so"), "41")
    names = t.elf("p").dynsym_names()
    expect_in("app_hook", names, ".dynsym")
    expect_not_in("unused_hook", names, ".dynsym")


@case
def object_has_more_sections_than_16_bits_count(t):
    """Then real sections have the numbers by which files mark absolute and common symbols."""
    first, last = 65270, 65545 # 0xFF00 to 0xFFFF, wherever the assembler begins to count
    code = [f'.section .text.f{i},"ax",@progbits\n' + (
                f".globl f{i}\nf{i}: mov ${i}, %eax\n" if first <= i < last else "") + "ret\n" for i in range(last)]
    names = [f"f{i}" for i in range(first, last)]
    objs = [t.obj("many.s", "".join(code)), t.obj("main.c", f"""
        #include <stdio.h>
        int {", ".join(f"{name}(void)" for name in names)};
        int (*all[])(void) = {{ {", ".join(names)} }};
        int main(void){{
            int wrong = 0;
            for (int i = 0; i < {len(names)}; i++) wrong += all[i]() != {first} + i;
            printf("%d wrong\\n", wrong);
        }}""", "-fPIE")]
    for name, flags in {"fixed": ["-static"], "moved": ["-static-pie"]}.items():
        t.prints(t.link(name, *objs, *flags), "0 wrong")


@case
def weak_reference_does_not_need_library(t):
    """An --as-needed library that only weak references want isn't loaded, and they are 0."""
    t.obj("lib.c", "int wfn(void){ return 7; }", "-fPIC")
    t.link("libw.so", "lib.o", "-shared")
    main = t.obj("m.c", """
        int printf(const char*, ...); extern int wfn(void) __attribute__((weak));
        int main(void){ printf("%d\\n", wfn ? wfn() : -1); return 0; }""")
    t.prints(t.link("p", main, "-Wl,--as-needed", "libw.so"), "-1")
    t.prints(t.link("q", main, "-Wl,--no-as-needed", "libw.so"), "7")


@case
def local_ifunc_has_one_address(t):
    """A static IFUNC works through a direct call and through a pointer."""
    src = """
        int printf(const char*, ...);
        static int impl(int x){ return x*2; }
        static void *res(void){ return impl; }
        static int sf(int) __attribute__((ifunc("res")));
        int (*volatile p)(int); int (*const q)(int) = sf;
        int main(void){ p = sf; printf("%d %d %d\\n", sf(21), p(4), p == q); return 0; }
    """
    for name, flags in MODES.items():
        t.prints(t.link(f"p_{name}", t.obj(f"m_{name}.c", src, *flags[:1]), *flags), "42 8 1")


# f() returns 2, whatever the object that has it is made into.
CHOSEN = """
    static int two(void){ return 2; }
    static int (*pick(void))(void){ return two; }
    int f(void) __attribute__((ifunc("pick")));
"""


@case(differs={"bfd": "gives f two addresses in a static program, of the function and of the stub"})
def ifunc_stays_one_unless_its_address_is_taken(t):
    """Calls go through a stub, and a load from the GOT gets the function itself. Only a direct
    reference makes the stub the function's address, and the symbol an ordinary function."""
    called = t.obj("called.c", CHOSEN + "int main(void){ return f() - 2; }", "-fPIE")
    loaded = t.obj("loaded.s", ".globl loaded\nloaded: mov f@GOTPCREL(%rip), %rax\nret\n")
    direct = t.obj("direct.s", ".globl loaded\nloaded: lea f(%rip), %rax\nret\n")
    both = t.obj("both.c", CHOSEN + """
        #include <stdio.h>
        void *loaded(void); int (*volatile p)(void);
        int main(void){ p = f; printf("%d %d %d\\n", f(), p(), p == loaded()); return 0; }""", "-fPIC", "-O1")
    for flag in ("-static", "-static-pie", "-pie"):
        t.prints(t.link("called" + flag, called, flag), "")
        t.prints(t.link("loaded" + flag, both, loaded, flag), "2 2 1")
        for name in ("called", "loaded"):
            sym = t.elf(name + flag).sym("f")
            expect((sym["type"], sym["value"]), (STT_GNU_IFUNC, t.elf(name + flag).sym("pick")["value"]), f"f in {name}{flag}")
        t.prints(t.link("direct" + flag, both, direct, flag), "2 2 1")
        elf = t.elf("direct" + flag)
        expect(elf.sym("f")["type"], STT_FUNC, f"type of f in direct{flag}")
        expect(elf.sym("f")["value"] != elf.sym("pick")["value"], True, "f isn't its resolver")


@case(differs={"lld": "exports the resolver, and glibc refuses to start the program",
               "bfd": "exports the resolver, and glibc refuses to start the program"})
def library_uses_an_ifunc_of_the_program(t):
    """Libraries are relocated before the program, so none of its resolvers can be called then.
    They get the stub."""
    t.obj("lib.c", "int f(void); int from_lib(void){ return f(); } void *address(void){ return f; }", "-fPIC")
    t.link("libuser.so", "lib.o", "-shared")
    unused = t.obj("unused.c", CHOSEN + "int from_lib(void); int main(void){ return from_lib() - 2; }", "-fPIE")
    used = t.obj("used.c", CHOSEN + """
        #include <stdio.h>
        int from_lib(void); void *address(void);
        int main(void){ printf("%d %d %d\\n", f(), from_lib(), address() == (void *)f); return 0; }""", "-fPIC")
    for flag in ("-pie", "-no-pie"):
        t.prints(t.link("unused" + flag, unused, "libuser.so", flag), "")
        t.prints(t.link("used" + flag, used, "libuser.so", flag), "2 2 1")


@case
def library_ifunc_address(t):
    """A program at a fixed address can take the address of a library's IFUNC."""
    main = t.obj("m.c", """
        int printf(const char*, ...); unsigned long strlen(const char*);
        typedef unsigned long (*fn)(const char*);
        extern char **environ;
        const fn tbl[2] = { strlen, strlen };
        char **const *const ep = &environ;
        int main(void){ printf("%lu %d %d\\n", tbl[1]("hello"), tbl[0]==strlen, *ep==environ); return 0; }""",
                 "-fno-pie", "-fno-builtin")
    t.prints(t.link("p", main, "-no-pie"), "5 1 1")


@case
def function_has_one_address(t):
    """Program and library agree on the address of a library function."""
    t.obj("lib.c", "int lf(void){return 3;} void *lget(void){return (void*)lf;}", "-fPIC")
    t.link("libf.so", "lib.o", "-shared")
    src = """
        int printf(const char*, ...); int lf(void); void *lget(void);
        void *volatile here; int main(void){ here = lf; printf("%d\\n", here==lget()); return 0; }"""
    t.prints(t.link("exec", t.obj("m1.c", src, "-fno-pie"), "libf.so", "-no-pie"), "1")
    t.prints(t.link("pie", t.obj("m2.c", src, "-fPIE"), "libf.so", "-pie"), "1")


@case(differs={"bfd": "refuses R_X86_64_PC32 to a library function in a PIE"})
def function_address_by_distance_in_pie(t):
    """The same with an instruction that needs the address at link time."""
    t.obj("lib.c", "int lf(void){return 3;} void *lget(void){return (void*)lf;}", "-fPIC")
    t.link("libf.so", "lib.o", "-shared")
    g = t.obj("g.s", ".text\n.globl getp\ngetp: lea lf(%rip),%rax\n ret")
    main = t.obj("m.c", """
        int printf(const char*, ...); void *getp(void); void *lget(void);
        int main(void){ printf("%d\\n", getp()==lget()); return 0; }""")
    t.prints(t.link("p", main, g, "libf.so"), "1")


@case
def hidden_reference_is_not_the_library_symbol(t):
    """A name declared hidden must be defined in the output itself."""
    t.obj("lib.c", "int hid(void){return 9;} int hidw(void){return 9;}", "-fPIC")
    t.link("libh.so", "lib.o", "-shared")
    strong = t.obj("m.c", """extern __attribute__((visibility("hidden"))) int hid(void);
        int main(void){ return hid(); }""")
    t.refused(t.cc_link("p", strong, "libh.so"), "NPKLD-SYM-002", "hid")
    weak = t.obj("w.c", """int printf(const char*, ...);
        extern __attribute__((visibility("hidden"),weak)) int hidw(void);
        int main(void){ printf("%d\\n", hidw ? 1 : 0); return 0; }""")
    t.prints(t.link("q", weak, "libh.so"), "0")


@case
def linker_names_beat_library_names(t):
    """`end` means the end of the program, even if a library defines an `end`."""
    t.obj("lib.c", "int end=1, edata=2, _end=3;", "-fPIC")
    t.link("libe.so", "lib.o", "-shared")
    main = t.obj("m.c", """int printf(const char*, ...); extern char end[], _end[], edata[]; char big[100000];
        int main(void){ printf("%d %d %d\\n", end>big, end==_end, edata<=big); return 0; }""")
    t.prints(t.link("p", "-Wl,--no-as-needed", "libe.so", main), "1 1 1")


@case
def dead_code_may_name_nothing(t):
    """An undefined name in a section that --gc-sections drops is no error."""
    dead = t.obj("d.c", """extern int nowhere(void); int main(void){return 0;}
        __attribute__((section(".text.dead"),used)) static int z(void){return nowhere();}""")
    t.link("p", dead, "-Wl,--gc-sections")
    t.refused(t.cc_link("q", dead), "NPKLD-SYM-002", "nowhere")


@case(differs={"bfd": "puts it at address 0"})
def local_symbol_without_definition(t):
    """No other file can define a local name, so it's an error whatever else may stay undefined."""
    t.file("a.c", 'int main(void){ __asm__(".local gone\\n call gone"); return 0; }')
    t.must([os.path.join(LLVM_BIN, "clang"), "-c", "a.c"])  # GNU as makes a global name of it
    expect([(y["bind"], y["shndx"]) for y in t.elf("a.o").symbols() if y["name"] == "gone"],
           [(STB_LOCAL, SHN_UNDEF)], "the name in the object")
    for args in ((), ("-shared",), ("--unresolved-symbols=ignore-all",)):
        t.refused(t.ld_try("-o", "p", "-e", "main", "a.o", *args), "NPKLD-SYM-002", "gone (local")
    if t.linker != "lld":  # which forgets about it
        t.refused(t.ld_try("-o", "p", "-e", "main", t.ld("j.o", "-r", "a.o")), "NPKLD-SYM-002", "gone (local")


@case
def undefined_places_are_named(t):
    """An undefined symbol is reported once, with the places that use it."""
    a = t.obj("a.c", "int gone(void); int main(void){ return gone()+gone(); }")
    b = t.obj("b.c", "int gone(void); int other(void){ return gone(); }")
    r = t.refused(t.cc_link("p", a, b), "NPKLD-SYM-002", "gone")
    if t.npkld:
        expect(r.err.count("NPKLD-SYM-002"), 1, "messages")
        expect(r.err.count("also referenced here"), 2, "further places")


# --- archives -----------------------------------------------------------------

@case
def library_reference_takes_archive_member(t):
    """A shared library's undefined name is looked up in archives as well."""
    t.obj("h.c", "int helper(void){ return 41; }")
    t.ar("libh.a", "h.o")
    t.obj("l.c", "extern int helper(void); int libf(void){ return helper()+1; }", "-fPIC")
    t.link("libq.so", "l.o", "-shared")
    main = t.obj("m.c", "int printf(const char*, ...); int libf(void); int main(void){ printf(\"%d\\n\", libf()); return 0; }")
    t.prints(t.link("p", main, "libq.so", "libh.a"), "42")


@case
def entry_symbol_from_archive(t):
    """The entry symbol is looked up in archives."""
    t.obj("s.c", 'void _start(void){ __asm__ volatile("mov $60,%eax; mov $7,%edi; syscall"); }', "-ffreestanding")
    t.ar("libs.a", "s.o")
    t.ld("p", t.obj("o.c", "int other;"), "libs.a")
    expect(t.run("p").rc, 7, "exit code")


@case(differs={"bfd": "takes the archive member that defines the common symbol"})
def common_symbol_leaves_archive_alone(t):
    """A common symbol is a definition: it takes no member of an archive (as ld.lld)."""
    t.obj("d.c", "int tab[4]={5,6,7,8};")
    t.ar("libd.a", "d.o")
    main = t.obj("m.c", "int tab[4]; int main(void){ return tab[0]; }", "-fcommon")
    expect(t.run(t.link("p", main, "libd.a")).rc, 0, "exit code")


@case
def archive_members_need_each_other(t):
    """Members are found in either order, across archives that need each other."""
    t.obj("a.c", "int b(void); int a(void){ return b()+1; }")
    t.obj("b.c", "int c(void); int b(void){ return c()+1; }")
    t.obj("c.c", "int c(void){ return 40; }")
    t.ar("liba.a", "a.o", "c.o")
    t.ar("libb.a", "b.o")
    main = t.obj("m.c", "int a(void); int main(void){ return a(); }")
    expect(t.run(t.link("p", main, "-Wl,--start-group", "liba.a", "libb.a", "-Wl,--end-group")).rc, 42, "exit code")


@case
def whole_archive_takes_all(t):
    """--whole-archive takes members nobody asked for, and --no-whole-archive ends it."""
    t.obj("a.c", "int a_var = 1;")
    t.obj("b.c", "int b_var = 2;")
    t.ar("liba.a", "a.o")
    t.ar("libb.a", "b.o")
    main = t.obj("m.c", "int main(void){ return 0; }")
    t.link("p", main, "-Wl,--whole-archive", "liba.a", "-Wl,--no-whole-archive", "libb.a")
    names = t.elf("p").sym_names()
    expect_in("a_var", names, ".symtab")
    expect_not_in("b_var", names, ".symtab")


@case
def thin_archives_name_their_members(t):
    """A thin archive only names files, which are looked up from where it stands, however it is named."""
    (t.dir / "lib/deep").mkdir(parents=True)
    t.obj("main.c", "int f(void), g(void); int main(void){ return f() + g(); }")
    t.obj("f.c", "int f(void){ return 40; }")
    t.obj("g.c", "int g(void){ return 2; }")
    os.replace(t.dir / "g.o", t.dir / "lib/deep/a_name_that_needs_the_long_table.o")
    t.must(["ar", "rcsT", "libf.a", "f.o"])
    t.must(["ar", "rcsT", "lib/libg.a", "lib/deep/a_name_that_needs_the_long_table.o"])
    for args in (["libf.a", "lib/libg.a"], ["./libf.a", str(t.dir / "lib/libg.a")], ["-L.", "-Llib", "-lf", "-lg"],
                 ["-Wl,--whole-archive", "libf.a", "lib/../lib/libg.a", "-Wl,--no-whole-archive"]):
        expect(t.run(t.link("p", "main.o", *args)).rc, 42, f"exit code with {args}")


@case(differs={"lld": "knows no members of other archives"})
def thin_archives_with_members_elsewhere(t):
    """The members may stand in any directory, and may be those of another archive, thin or not."""
    for name in ("obj", "lib", "other"):
        (t.dir / name).mkdir()
    main = t.obj("main.c", "int a(void); int main(void){ return a(); }")
    for name, then in (("a", "b"), ("b", "c"), ("c", "d"), ("d", "e")):
        t.obj(f"{name}.c", f"int {then}(void); int {name}(void){{ return {then}(); }}")
    t.obj("e.c", "int e(void){ return 42; }")
    os.replace(t.dir / "a.o", t.dir / "obj/a.o")
    os.replace(t.dir / "c.o", t.dir / "a_name_that_needs_the_long_table.o")
    t.ar("other/libplain.a", "b.o", "a_name_that_needs_the_long_table.o")
    t.must(["ar", "rcsT", "other/libthin.a", "d.o"])
    t.must(["ar", "rcsT", "lib/liball.a", "obj/a.o", "other/libplain.a", "other/libthin.a", str(t.dir / "e.o")])
    for args in (["lib/liball.a"], [str(t.dir / "lib/liball.a")], ["-Wl,--whole-archive", "lib/liball.a", "-Wl,--no-whole-archive"],
                 ["lib/liball.a", "other/libplain.a", "lib/liball.a"]):
        expect(t.run(t.link("p", main, *args)).rc, 42, f"exit code with {args}")
    said = t.must([t.ld_path, "-r", "--whole-archive", "lib/liball.a", "-o", "r.o", "--trace"]).out
    if t.npkld:
        expect(said.split(), ["lib/liball.a(../obj/a.o)", "lib/../other/libplain.a(b.o)",
                              "lib/../other/libplain.a(a_name_that_needs_the_long_table.o)", "lib/liball.a(../d.o)",
                              f"lib/liball.a({t.dir}/e.o)"], "the names of the members")


@case
def whole_archive_at_the_end(t):
    """--whole-archive may be the last thing on the command line."""
    t.obj("a.c", "int a(void){return 40;}")
    t.obj("b.c", "extern int a(void); int b(void){return a()+2;}")
    t.ar("libab.a", "a.o", "b.o")
    s = t.obj("s.s", ".globl _start\n_start: call b\n mov %eax,%edi\n mov $60,%eax\n syscall")
    expect(t.run(t.ld("p", s, "--whole-archive", "libab.a")).rc, 42, "exit code")


@case(differs={"bfd": "has no such option"})
def objects_as_a_library(t):
    """--start-lib: up to --end-lib, objects are only taken if something needs them, as from an archive."""
    main = t.obj("m.c", "int f(void); __attribute__((weak)) int w(void); int main(void){ return w ? 1 : f(); }")
    t.obj("f.c", "int g(void); int f(void){ return g() + 2; }")
    t.obj("g.c", "int g(void){ return 40; }")
    t.obj("w.c", "int w(void){ return 0; } int g(void){ return 3; }")
    lib = "-Wl,--start-lib,g.o,w.o,f.o,--end-lib"
    for args in ([main, lib], [lib, main], [main, "-Wl,--whole-archive", lib, "-Wl,--no-whole-archive"]):
        expect(t.run(t.link("p", *args)).rc, 42, f"exit code with {args}")
        names = t.elf("p").sym_names()
        expect(("f" in names, "g" in names, "w.c" in names), (True, True, False), f"what is taken with {args}")
    expect(t.run(t.link("p", main, lib, "-Wl,-u,w")).rc, 1, "exit code with -u")
    t.ar("libg.a", "g.o")
    t.link("libf.so", t.obj("f.c", "int f(void){ return 41; }", "-fPIC"), "-shared")
    expect(t.run(t.link("p", main, "-Wl,--start-lib,-L.,-lf,-lg,w.o,--end-lib")).rc, 41, "exit code with libraries in it")
    expect(t.elf("p").dynamic_strings(DT_NEEDED)[0], "libf.so", "a shared library in it")


# --- definitions --------------------------------------------------------------

@case
def duplicate_definitions_are_refused(t):
    """Two strong definitions are an error, unless -z muldefs allows them."""
    a = t.obj("a.c", "int x = 1; int main(void){ return x; }")
    b = t.obj("b.c", "int x = 2;")
    t.refused(t.cc_link("p", a, b), "NPKLD-SYM-001", "x")
    expect(t.run(t.link("q", a, b, "-Wl,-z,muldefs")).rc, 1, "the first definition counts")
    expect(t.run(t.link("r", a, b, "-Wl,--allow-multiple-definition")).rc, 1, "the first definition counts")


@case
def equal_absolute_definitions_agree(t):
    """Two files may give the same absolute symbol the same value."""
    a = t.obj("a.s", ".globl A\nA=5")
    b = t.obj("b.s", ".globl A\nA=5\n.globl main\nmain: mov $A,%eax\nret")
    expect(t.run(t.link("p", a, b)).rc, 5, "exit code")
    c = t.obj("c.s", ".globl A\nA=6")
    t.refused(t.cc_link("q", c, b), "NPKLD-SYM-001", "A")


@case
def warn_common(t):
    """--warn-common reports mergers and overrides without changing which definition wins."""
    a = t.obj("a.s", ".comm counter,4,16\n")
    b = t.obj("b.s", ".comm counter,16,4\n")
    c = t.obj("c.s", ".data\n.balign 16\n.globl counter\ncounter: .long 7\n")
    for first, second in ((a, b), (b, a), (a, a), (a, c), (c, a)):
        args = ["-r", first, second, "-o", "part.o"]
        quiet = t.must([t.ld_path, *args])
        expect(quiet.err, "", "default")
        before = t.elf("part.o").sym("counter")
        r = t.must([t.ld_path, "--warn-common", *args])
        expect_in("common", r.err)
        expect_in("counter", r.err)
        expect(t.elf("part.o").sym("counter"), before)
        if t.npkld:
            for word in ("NPKLD-SYM-013", "previous definition", first, second):
                expect_in(word, r.err)
            for mute in ("--no-warn-common", "-w"):
                expect(t.must([t.ld_path, "--warn-common", mute, *args]).err, "", mute)
    t.refused(t.ld_try("-r", a, b, "--warn-common", "--fatal-warnings"), "NPKLD-SYM-013", "counter")


@case
def common_symbols_merge(t):
    """Common symbols of one name become one, with the largest size and alignment."""
    a = t.obj("a.c", "int c[2]; int main(void){ return (int)((unsigned long)c % 64) + c[9]; }", "-fcommon")
    b = t.obj("b.c", "int c[10] __attribute__((aligned(64))); int *last(void){ return c+9; }", "-fcommon")
    expect(t.run(t.link("p", a, b)).rc, 0, "exit code")
    expect(t.elf("p").sym("c")["size"], 40, "size of c")


@case
def weak_gives_way_to_strong(t):
    """A strong definition beats a weak one in either order."""
    w = t.obj("w.c", "__attribute__((weak)) int f(void){ return 1; }")
    s = t.obj("s.c", "int f(void){ return 2; }")
    main = t.obj("m.c", "int f(void); int main(void){ return f(); }")
    expect(t.run(t.link("p", main, w, s)).rc, 2, "exit code")
    expect(t.run(t.link("q", main, s, w)).rc, 2, "exit code")
    expect(t.run(t.link("r", main, w)).rc, 1, "exit code")


# --- absent and absolute symbols ------------------------------------------------

@case
def absent_weak_symbol_in_constant(t):
    """A pointer to an absent weak function is null, even in read-only data."""
    src = "extern void w(void) __attribute__((weak)); void (*const p)(void)=w; int main(void){ return p!=0; }"
    expect(t.run(t.link("p", t.obj("m.c", src, "-fno-pie"), "-no-pie")).rc, 0, "exit code")
    expect(t.run(t.link("q", t.obj("n.c", src, "-fPIE"), "-pie")).rc, 0, "exit code")


@case
def absent_weak_symbol_by_distance(t):
    """lea of an absent weak symbol gives 0 where the program's address is fixed."""
    src = ".globl main\n.weak wk\n.text\nmain: lea wk(%rip),%rax\ntest %rax,%rax\nsetne %al\nmovzbl %al,%eax\nret"
    o = t.obj("m.s", src)
    expect(t.run(t.link("p", o, "-no-pie")).rc, 0, "exit code")
    expect(t.run(t.link("q", o, "-static")).rc, 0, "exit code")
    t.refused(t.cc_link("r", o, "-pie"), "NPKLD-REL-005", "wk")


@case(differs={"bfd": "gives the variable an offset without a meaning"})
def absent_weak_thread_local(t):
    """An absent weak thread-local variable is at offset 0 where the program's address is fixed."""
    o = t.obj("a.c", """
        extern __thread int nowhere __attribute__((weak, tls_model("local-exec")));
        __thread int here = 7;
        int main(void){ return (char*)&nowhere != (char*)__builtin_thread_pointer() || here != 7; }""", "-fno-pie")
    expect(t.run(t.link("p", o, "-no-pie")).rc, 0, "exit code")
    expect(t.run(t.link("q", o, "-static")).rc, 0, "exit code")
    t.refused(t.cc_link("r", o, "-pie"), "NPKLD-REL-005", "nowhere")


@case
def absolute_symbol_by_distance(t):
    """An absolute symbol can't be reached by its distance from code that moves."""
    a = t.obj("a.s", ".globl ab\nab=0x1234")
    o = t.obj("m.s", ".globl main\n.text\nmain: lea ab(%rip),%rax\ncmp $0x1234,%rax\nsetne %al\nmovzbl %al,%eax\nret")
    expect(t.run(t.link("p", o, a, "-no-pie")).rc, 0, "exit code")
    t.refused(t.cc_link("q", o, a, "-pie"), "NPKLD-REL-005", "ab")


# --- library objects ------------------------------------------------------------

@case
def copied_object_keeps_its_aliases(t):
    """environ, __environ and _environ are one object after it moved into the program."""
    main = t.obj("m.c", """
        #include <stdio.h>
        extern char **environ, **__environ;
        int main(void){ __environ = 0; fprintf(stdout, "%d %d\\n", environ == 0, &environ == &__environ); return 0; }""",
                 "-fno-pie")
    t.prints(t.link("p", main, "-no-pie"), "1 1")
    elf = t.elf("p")
    for name in ("environ", "__environ", "stdout"):
        sym = elf.dynsym(name)
        expect(sym["shndx"] != SHN_UNDEF, True, f"{name} is defined")
    if t.linker != "lld":  # lld takes the binding of the reference
        expect(elf.dynsym("environ")["bind"], STB_WEAK, "binding of environ")
    expect(elf.dynsym("__environ")["bind"], STB_GLOBAL, "binding of __environ")
    expect(elf.dynsym("environ")["value"], elf.dynsym("__environ")["value"], "addresses")


@case
def protected_object_is_not_copied(t):
    """A program can't take over a library's protected object."""
    t.obj("lib.c", '__attribute__((visibility("protected"))) int prot = 4; int *lp(void){ return &prot; }', "-fPIC")
    t.link("libp.so", "lib.o", "-shared")
    direct = t.obj("m.c", "extern int prot; int main(void){ return prot; }", "-fno-pie")
    if t.npkld:
        t.refused(t.cc_link("p", direct, "libp.so", "-no-pie"), "NPKLD-SYM-003", "prot")
    through_got = t.obj("g.c", "extern int prot; int *lp(void); int main(void){ return prot != 4 || &prot != lp(); }",
                        "-fPIC")
    expect(t.run(t.link("q", through_got, "libp.so")).rc, 0, "exit code")


@case(differs={"bfd": "guesses that it's data and warns"})
def library_symbol_without_a_type(t):
    """A program can't fix the address of a library symbol that is neither object nor function."""
    t.obj("lib.s", ".globl nt\n.text\nnt: mov $9,%eax\nret")
    t.link("libnt.so", "lib.o", "-shared", "-nostdlib")
    main = t.obj("m.s", ".globl main\n.text\nmain: push %rbx\nlea nt(%rip),%rax\ncall *%rax\npop %rbx\nret")
    t.refused(t.cc_link("p", main, "libnt.so"), "NPKLD-REL-005", "nt")


# --- names of another program ---------------------------------------------------

OTHER = """
    int d = 5; __thread int tls = 3;
    int f(int x) { return x + d; }
    __attribute__((weak)) int w(int x) { return 2 * x; }
    __attribute__((visibility("hidden"))) int h(int x) { return 3 * x; }
    static __attribute__((used)) int l(int x) { return 5 * x; }
    extern char _end[], __bss_start[]; char room[100];
    void begin(void) { f(1); w(2); h(3); d = _end - __bss_start; }"""
USER = """
    extern int d; int f(int), w(int);
    int start(void) { return f(1) + w(2) + d; }"""
FAR_CODE = ("-O1", "-fno-pie", "-fno-asynchronous-unwind-tables")


def other_program(t):
    """A program at an address where no other one is, and an object that refers to what is in it."""
    t.obj("other.c", OTHER, *FAR_CODE)
    t.obj("user.c", USER, *FAR_CODE)
    return t.ld("other", "other.o", "-Ttext=0x10000000", "-e", "begin")


@case
def add_on_calls_the_program_that_loads_it(t):
    """--just-symbols: a flat image that a program maps into itself has the addresses of the program's names."""
    t.obj("host.c", """
        #include <fcntl.h>
        #include <stdio.h>
        #include <sys/mman.h>
        int level = 5;
        int twice(int x) { return 2 * x; }
        int main(void) {
            int fd = open("add_on", O_RDONLY);
            int (*start)(int) = mmap((void *)0x20000000, 4096, PROT_READ | PROT_EXEC,
                                     MAP_PRIVATE | MAP_FIXED_NOREPLACE, fd, 0);
            printf("%d\\n", start(20)); return 0; }""", "-O1", "-fno-pie")
    t.link("host", "host.o", "-no-pie")
    t.obj("add_on.c", "extern int level; int twice(int); int start(int x) { return twice(x) + level; }", *FAR_CODE,
          "-fcf-protection=none")
    t.ld("add_on", "add_on.o", "--just-symbols=host", "--oformat=binary", "-Ttext=0x20000000", "-e", "start")
    t.prints("host", "45")


@case
def borrowed_names_are_absolute(t):
    """The names have their addresses in the other program, and nothing else of it is in the output."""
    other = t.elf(other_program(t))
    for args in (["user.o", "--just-symbols=other"], ["--just-symbols", "other", "user.o"]):
        elf = t.elf(t.ld("p", *args, "-e", "start"))
        for name in "dfw":
            got = elf.sym(name)
            expect((got["value"], got["shndx"]), (other.sym(name)["value"], SHN_ABS), f"{name} with {args}")
        expect([ph for ph in elf.segments(PT_LOAD) if ph["p_vaddr"] >= 0x8000000], [], "loads of the other program")
        expect_not_in(".dynamic", elf.section_names(), "sections")
        if t.linker != "lld":  # which lists these as well
            expect_not_in("l", elf.sym_names(), "names")
            expect_not_in("tls", elf.sym_names(), "names")


@case(differs={"lld": "doesn't find them in a program that it has linked itself"})
def hidden_names_can_be_borrowed(t):
    """A name that is hidden is one for all of the other program, though some linkers make a local symbol of it."""
    other = t.elf(other_program(t))
    t.obj("user.c", "int h(int); int start(void) { return h(1); }", *FAR_CODE)
    expect(t.elf(t.ld("p", "user.o", "--just-symbols=other", "-e", "start")).sym("h")["value"],
           other.sym("h")["value"], "the address of h")


@case(differs={"lld": "takes every -R for a run path"})
def two_meanings_of_one_option(t):
    """-R names a program whose names count if it is a file, and otherwise a directory for the loader."""
    other = t.elf(other_program(t))
    elf = t.elf(t.ld("p", "user.o", "-R", "other", "-e", "start"))
    expect(elf.sym("f")["value"], other.sym("f")["value"], "the address of f")
    t.obj("lib.c", "int g;")
    (t.dir / "libs").mkdir()
    for path in ("libs", "/nowhere"):
        elf = t.elf(t.ld("lib.so", "-shared", "lib.o", "-R", path))
        expect(elf.dynamic_strings(DT_RUNPATH), [path], "the run path")


@case(differs={"lld": "calls these duplicate definitions", "bfd": "prefers the other program's if it stands in front"})
def own_definition_beats_a_borrowed_name(t):
    """What the link defines itself counts, wherever it stands. Of two other programs the first one counts."""
    other = t.elf(other_program(t))
    t.obj("mine.c", "int f(int x) { return x; }", *FAR_CODE)
    borrow = "--just-symbols=other"
    for args in (["user.o", "mine.o", borrow], [borrow, "user.o", "mine.o"], ["user.o", borrow, "mine.o"]):
        elf = t.elf(t.ld("p", *args, "-e", "start"))
        expect((elf.home("f"), elf.sym("w")["value"]), (".text", other.sym("w")["value"]), f"f and w with {args}")
    t.ld("third", "other.o", "-Ttext=0x30000000", "-e", "begin")
    elf = t.elf(t.ld("p", "user.o", borrow, "--just-symbols=third", "-e", "start"))
    expect(elf.sym("f")["value"], other.sym("f")["value"], "the address of f")


@case(differs={"lld": "takes the other program's"})
def linkers_names_are_never_borrowed(t):
    """_end and its like are those of the output, though the other program has them too."""
    other = t.elf(other_program(t))
    t.obj("user.c", "extern char _end[], __bss_start[]; char own[64]; long start(void) { return _end - __bss_start; }",
          *FAR_CODE)
    elf = t.elf(t.ld("p", "user.o", "--just-symbols=other", "-e", "start"))
    expect(elf.sym("_end")["value"] - elf.sym("__bss_start")["value"], 64, "the size of .bss")
    expect(elf.sym("_end")["value"] < other.sym("_end")["value"], True, "_end is the output's")


@case
def scripts_and_borrowed_names(t):
    """PROVIDE gives way to a borrowed name. An assignment and --defsym don't."""
    other = t.elf(other_program(t))
    layout = "SECTIONS { . = 0x500000; .text : { *(.text*) } .data : { *(.data*) } %s }"
    t.file("provide.ld", layout % "PROVIDE(f = 0x1234); PROVIDE(nobody = 5);")
    t.file("assign.ld", layout % "f = 0x5678;")
    value = lambda *args: t.elf(t.ld("p", "user.o", "--just-symbols=other", "-e", "start", *args)).sym("f")["value"]
    expect(value("-T", "provide.ld"), other.sym("f")["value"], "f with PROVIDE")
    expect(value("-T", "assign.ld"), 0x5678, "f with an assignment")
    expect(value("--defsym=f=0x9abc"), 0x9abc, "f with --defsym")


@case(differs={"lld": "lists all names of the other program", "bfd": "crashes"})
def object_lists_what_it_borrows(t):
    """With -r, only those names of the other program are in the object that it refers to."""
    other = t.elf(other_program(t))
    t.obj("user.c", "int f(int); int start(void) { return f(1); }", *FAR_CODE)
    elf = t.elf(t.ld("o.o", "-r", "user.o", "--just-symbols=other"))
    expect(elf.sym("f")["value"], other.sym("f")["value"], "the address of f")
    expect([n for n in elf.sym_names() if n in ("w", "h", "d", "begin", "_end")], [], "other names")
    t.ld("p", "o.o", "-e", "start")
    expect(t.elf("p").sym("f")["value"], other.sym("f")["value"], "the address of f in a program")


@case(differs={"lld": "takes the names of any file", "bfd": "finds no names in a stripped program, and says nothing"})
def only_programs_lend_names(t):
    """--just-symbols needs a program that is linked, at a fixed address, and that still has its names."""
    other_program(t)
    t.ld("lib.so", "-shared", t.obj("lib.c", "int f(int x) { return x; }", "-fPIC"))
    t.must(["strip", "other", "-o", "bare"])
    for name, code in (("user.o", "ELF-002"), ("lib.so", "ELF-002"), ("bare", "ELF-008"), ("nowhere", "CLI-004")):
        t.refused(t.ld_try("user.o", "--just-symbols=" + name, "-e", "start", "-o", "p"), "NPKLD-" + code, name)
    t.refused(t.ld_try("--just-symbols=other", "-o", "p"), "NPKLD-CLI-006")
    t.refused(t.ld_try("user.o", "other", "-e", "start", "-o", "p"), "NPKLD-ELF-002", "-R FILE")


# --- visibility -----------------------------------------------------------------

@case
def strictest_visibility_counts(t):
    """A name is hidden if any object says so, whoever defines it."""
    a = t.obj("a.c", "int v(void){ return 1; }", "-fPIC")
    b = t.obj("b.c", '__attribute__((visibility("hidden"))) int v(void); int w(void){ return v(); }', "-fPIC")
    t.link("lib.so", a, b, "-shared")
    names = t.elf("lib.so").dynsym_names()
    expect_in("w", names, ".dynsym")
    expect_not_in("v", names, ".dynsym")
    v = t.elf("lib.so").sym("v")
    expect(v["vis"] == STV_HIDDEN or v["bind"] == STB_LOCAL, True, "v is hidden")


@case
def protected_symbol_is_exported_but_not_replaced(t):
    """A library reaches its protected function directly, and still exports it."""
    t.obj("lib.c", '__attribute__((visibility("protected"))) int pf(void){ return 1; } int call(void){ return pf(); }',
          "-fPIC")
    t.link("libp.so", "lib.o", "-shared")
    expect(t.elf("libp.so").dynsym("pf")["vis"], STV_PROTECTED, "visibility of pf")
    main = t.obj("m.c", "int printf(const char*, ...); int pf(void){ return 2; } int call(void);"
                 " int main(void){ printf(\"%d %d\\n\", pf(), call()); return 0; }")
    t.prints(t.link("p", main, "libp.so"), "2 1")


@case
def names_of_any_bytes(t):
    """A name doesn't have to be a text in UTF-8: the loader finds one of other bytes too."""
    lib = t.obj("lib.c", "int cafX(void) { return 7; } int na_ve(void) { return cafX() + 1; }", "-fPIC")
    (t.dir / lib).write_bytes((t.dir / lib).read_bytes().replace(b"cafX", b"caf\xe9").replace(b"na_ve", b"na\xc3\xafe"))
    use = t.obj("use.c", """
        #include <dlfcn.h>
        int main(int argc, char **argv) {
            int (*f)(void) = dlsym(dlopen(argv[1], RTLD_NOW), "caf\\351"), (*g)(void) = dlsym(dlopen(argv[1], RTLD_NOW), "na\\303\\257e");
            return f && g ? f() * 10 + g() : 1;
        }""")
    for style in "gnu", "sysv", "both":
        t.link("lib.so", "-shared", lib, f"-Wl,--hash-style={style}")
        expect(t.run(t.link("p", use), t.dir / "lib.so").rc, 78, f"calls with --hash-style={style}")


@case
def start_stop_names_mark_a_section(t):
    """__start_NAME and __stop_NAME enclose all input sections NAME, and keep them."""
    a = t.obj("a.c", """
        __attribute__((section("nums"), used)) static int one = 1;
        extern int __start_nums[], __stop_nums[];
        int main(void){ int n=0; for (int *p=__start_nums; p<__stop_nums; p++) n+=*p; return n; }""")
    b = t.obj("b.c", '__attribute__((section("nums"), used)) static int more[2] = {2, 4};')
    expect(t.run(t.link("p", a, b)).rc, 7, "exit code")
    keep = ["-Wl,-z,nostart-stop-gc"] if t.linker == "lld" else []  # the default of the others
    expect(t.run(t.link("q", a, b, "-Wl,--gc-sections", *keep)).rc, 7, "exit code")


@case(differs={"bfd": "exports hidden ones too, and never lets another definition replace them"})
def visibility_of_start_and_stop_names(t):
    """-z start-stop-visibility says whether a library exports __start_NAME, and whether others may replace it."""
    t.obj("a.c", """
        __attribute__((section("nums"), used)) static int one = 1;
        extern int __start_nums[]; int *first(void) { return __start_nums; }""", "-fPIC")
    for how, vis in (("default", STV_DEFAULT), ("protected", STV_PROTECTED), ("hidden", None), ("internal", None)):
        elf = t.elf(t.ld("p.so", "-shared", "a.o", "-z", "start-stop-visibility=" + how))
        got = [s["vis"] for s in elf.symbols(SHT_DYNSYM) if s["name"] == "__start_nums"]
        expect(got, [] if vis is None else [vis], f"the exported name with {how}")
        expect(len(elf.relocs(".rela.dyn")), 1 if how == "default" else 0, f"relocations with {how}")
    t.refused(t.ld_try("-shared", "a.o", "-z", "start-stop-visibility=no", "-o", "p.so"), "NPKLD-CLI-002",
              "start-stop-visibility=no")


@case(differs={"bfd": "keeps the sections for weak references all the same"})
def start_stop_names_of_collected_sections(t):
    """With -z start-stop-gc __start_NAME keeps nothing, and it's undefined if the sections are gone."""
    text = """
        __attribute__((section("nums"), used)) static int one = 1;
        extern int __start_nums[] WEAK, __stop_nums[] WEAK;
        int NAME(void){ return (__start_nums != 0) + (__stop_nums != 0) + (__stop_nums - __start_nums); }"""
    gc = "-Wl,--gc-sections,-z,start-stop-gc"
    a = t.obj("a.c", text, "-DWEAK=__attribute__((weak))", "-DNAME=main", "-fno-builtin")
    b = t.obj("b.c", text, "-DWEAK=", "-DNAME=main")
    t.refused(t.cc_link("p", b, gc), "NPKLD-SYM-002", "__start_nums")
    c = t.obj("c.c", text + " int main(void){ return 0; }", "-DWEAK=", "-DNAME=unused", "-ffunction-sections")
    expect([y["name"] for y in t.elf(t.link("p", c, gc)).symbols() if "nums" in y["name"]], [], "names nobody uses")
    for kind in ("-no-pie", "-pie", "-static"):
        expect(t.run(t.link("p", a, gc, kind)).rc, 0, f"exit code with {kind}")


@case
def interposed_data_is_shared(t):
    """A library's variable that the program defines too is the program's."""
    t.obj("lib.c", "int counter = 1; int bump(void){ return ++counter; }", "-fPIC")
    t.link("libd.so", "lib.o", "-shared")
    main = t.obj("m.c", "int counter = 10; int bump(void); int main(void){ bump(); return counter; }")
    expect(t.run(t.link("p", main, "libd.so")).rc, 11, "exit code")
