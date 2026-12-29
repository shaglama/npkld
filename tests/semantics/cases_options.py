"""What the options do."""

import os
import stat

from harness import (DT_NEEDED, DT_RPATH, DT_RUNPATH, DT_SONAME, PF_R, PF_W, PF_X, PT_GNU_RELRO, PT_LOAD, PT_TLS,
                     SHN_ABS, STB_GLOBAL, STB_GNU_UNIQUE, STB_LOCAL, case, expect, expect_in, expect_not_in)

PT_DYNAMIC, PT_INTERP, PT_GNU_STACK, PT_GNU_EH_FRAME = 2, 3, 0x6474E551, 0x6474E550
DT_INIT, DT_FINI, DT_FLAGS, DT_FLAGS_1, DT_GNU_HASH = 12, 13, 30, 0x6FFFFFFB, 0x6FFFFEF5
RET = ".text\n.globl _start\n.type _start,@function\n_start: ret\n"
HELLO = '#include <stdio.h>\nint main(void){ puts("hello"); return 0; }'
FOUR_KINDS = ("-no-pie", "-static", "-pie", "-static-pie")


def section(name, body, kind='"a",@progbits'):
    return f".section {name},{kind}\n{body}\n"


# --- where sections go -------------------------------------------------------

@case
def text_start(t):
    """-Ttext puts the code at an address, and constants and data behind it."""
    a = t.obj("a.s", RET + section(".rodata", " .byte 1,2,3") + ".data\n .byte 4\n.bss\n .zero 9\n")
    for args in (["-Ttext=0x7c00"], ["-Ttext", "7c00"], ["--section-start=.text=0x7c00"], ["--section-start", ".text=7C00"]):
        elf = t.elf(t.ld("p", a, *args))
        at = {n: elf.section(n)["sh_addr"] for n in (".text", ".rodata", ".data", ".bss")}
        expect(at[".text"], 0x7c00, f"address of .text with {args}")
        expect(at[".text"] < at[".rodata"] < at[".data"] < at[".bss"] < 0x10000, True, f"order of {at}")
        for ph in elf.segments(PT_LOAD):
            expect(ph["p_flags"] & (PF_W | PF_X) == PF_W | PF_X, False, "a load is writable and executable")


@case
def starts_of_several_sections(t):
    """-Tdata, -Tbss and --section-start for a section that no script mentions."""
    a = t.obj("a.s", RET + ".data\n .byte 4\n.bss\n .zero 9\n" + section(".mine", " .byte 1"))
    elf = t.elf(t.ld("p", a, "-Ttext=0x10000", "-Tdata=0x20000", "-Tbss=0x30000", "--section-start=.mine=0x40000"))
    expect([elf.section(n)["sh_addr"] for n in (".text", ".data", ".bss", ".mine")],
           [0x10000, 0x20000, 0x30000, 0x40000], "addresses")


@case
def programs_run_with_a_text_start(t):
    """The layout for -Ttext is good for hosted programs of every kind."""
    a = t.obj("a.cpp", """
        #include <cstdio>
        #include <stdexcept>
        thread_local int count = 40; thread_local int zero;
        struct Early { int v; Early() : v(2) {} } early;
        int main(){ try { throw std::runtime_error("caught"); } catch (std::exception &e) {
            count += early.v + zero; std::printf("%s %d\\n", e.what(), count); } return 0; }""", "-O1", "-fPIE")
    for kind in FOUR_KINDS:
        t.link("p", a, kind, "-Wl,-Ttext=0x10000000", cc="g++")
        expect(t.elf("p").section(".text")["sh_addr"], 0x10000000, f"address of .text with {kind}")
        t.prints("p", "caught 42")


@case
def script_can_ask_for_section_starts(t):
    """SEGMENT_START gives the script what -Ttext and its like say, and otherwise they set addresses."""
    a = t.obj("a.s", RET + ".data\n .byte 4\n")
    t.file("s.ld", """SECTIONS { . = SEGMENT_START("text", 0x1000) + 0x10; .text : { *(.text) }
        . = SEGMENT_START("data", 0x9000); .data : { *(.data) } }""")
    where = [t.elf(t.ld("p", a, "-Ts.ld", *args)) for args in ((), ("-Ttext=0x5000",), ("-Tdata=0x20000",))]
    expect([(e.section(".text")["sh_addr"], e.section(".data")["sh_addr"]) for e in where],
           [(0x1010, 0x9000), (0x5010 if t.linker != "lld" else 0x5000, 0x9000), (0x1010, 0x20000)], "addresses")
    t.file("t.ld", "SECTIONS { . = 0x1000; .text : { *(.text) } .data : { *(.data) } }")
    elf = t.elf(t.ld("p", a, "-Tt.ld", "-Tdata=0x20000"))
    expect((elf.section(".text")["sh_addr"], elf.section(".data")["sh_addr"]), (0x1000, 0x20000), "without SEGMENT_START")


@case(differs={"bfd": "begins a page for the constants"})
def boot_code_without_a_script(t):
    """-Ttext and --oformat=binary: just the bytes, for an address."""
    a = t.obj("a.s", ".text\n.globl _start\n_start: movabs $message, %rax\n ret\n" + section(".rodata", 'message: .ascii "hi"'))
    t.ld("p.bin", a, "-Ttext", "0x7c00", "--oformat=binary")
    data = (t.dir / "p.bin").read_bytes()
    if t.linker == "lld":  # puts a page between them
        return
    expect(data, b"\x48\xb8" + (0x7c0b).to_bytes(8, "little") + b"\xc3hi", "image")


@case
def image_base(t):
    """--image-base moves the whole program."""
    a = t.obj("a.c", HELLO, "-fPIE")
    name = "-Ttext-segment" if t.linker == "bfd" else "--image-base"
    t.link("p", a, "-no-pie", f"-Wl,{name}=0x10000000")
    t.prints("p", "hello")
    expect(min(p["p_vaddr"] for p in t.elf("p").segments(PT_LOAD)), 0x10000000, "lowest address")
    if t.npkld:
        r = t.cc_link("p", a, "-no-pie", "-Wl,--image-base=0x10000800")
        t.refused(r, "NPKLD-CLI-001", "0x10000800")


@case
def pages_of_another_size(t):
    """-z max-page-size decides how far apart the loads are."""
    a = t.obj("a.c", HELLO + "\nint data = 1;", "-fPIE")
    for size in (0x1000, 0x10000, 0x200000):
        t.link("p", a, f"-Wl,-z,max-page-size={size:#x}")
        t.prints("p", "hello")
        for ph in t.elf("p").segments(PT_LOAD):
            expect((ph["p_align"] >= size, (ph["p_vaddr"] - ph["p_offset"]) % size), (True, 0), "alignment of a load")


@case
def nmagic(t):
    """-n doesn't align loads to pages, for programs that no pages are mapped for."""
    a = t.obj("a.s", RET + ".data\n .byte 1\n")
    elf = t.elf(t.ld("p", a, "-n"))
    expect(all(p["p_align"] < 0x1000 for p in elf.segments(PT_LOAD)), True, "small alignments")
    if t.linker != "bfd":
        expect(len((t.dir / "p").read_bytes()) < 0x1000, True, "small file")
    if t.npkld:
        t.refused(t.ld_try("-o", "p", a, "-N"), "NPKLD-CLI-003", "-N")


# --- kinds of output ---------------------------------------------------------

@case
def program_without_libraries_needs_no_loader(t):
    """Without a shared library among the inputs, a program at a fixed address is static."""
    a = t.obj("a.s", RET)
    elf = t.elf(t.ld("p", a))
    expect([len(elf.segments(kind)) for kind in (PT_INTERP, PT_DYNAMIC)], [0, 0], "PT_INTERP, PT_DYNAMIC")
    elf = t.elf(t.ld("p", a, "-pie", "--no-dynamic-linker"))
    expect([len(elf.segments(kind)) for kind in (PT_INTERP, PT_DYNAMIC)], [0, 1], "the same for a PIE without a loader")
    elf = t.elf(t.ld("p", a, "-pie", "-dynamic-linker", "/lib/my-loader"))
    expect(elf.content(".interp"), b"/lib/my-loader\0", "loader")


@case
def stack_flags_and_size(t):
    """-z execstack and stack-size go into PT_GNU_STACK."""
    a = t.obj("a.s", RET)
    stack = t.elf(t.ld("p", a)).segments(PT_GNU_STACK)[0]
    expect((stack["p_flags"], stack["p_memsz"]), (PF_R | PF_W, 0), "by default")
    stack = t.elf(t.ld("p", a, "-z", "execstack", "-z", "stack-size=0x80000")).segments(PT_GNU_STACK)[0]
    expect((stack["p_flags"], stack["p_memsz"]), (PF_R | PF_W | PF_X, 0x80000), "as asked for")


@case(differs={"lld": "has no warning for this", "bfd": "gives it an executable stack"})
def executable_stack_needs_an_option(t):
    """An object that asks for an executable stack gets a warning instead: only -z execstack does that."""
    t.file("a.s", RET + '.section .note.GNU-stack,"x",@progbits\n')
    t.must(["gcc", "-c", "a.s"])
    r = t.ld_try("-o", "p", "a.o")
    expect((r.rc, t.elf("p").segments(PT_GNU_STACK)[0]["p_flags"]), (0, PF_R | PF_W), "exit code, flags")
    expect_in("NPKLD-LAY-020", r.err, "warning")
    r = t.ld_try("-o", "p", "a.o", "--no-warn-execstack")
    expect((r.rc, r.err), (0, ""), "without the warning")
    t.ld("p", "a.o", "-z", "execstack")
    expect(t.elf("p").segments(PT_GNU_STACK)[0]["p_flags"], PF_R | PF_W | PF_X, "-z execstack")


@case
def flags_for_the_loader(t):
    """-z now, nodelete and their like, in DT_FLAGS and DT_FLAGS_1."""
    a = t.obj("a.c", "int f(void){ return 1; }", "-fPIC")
    one = lambda *args: (t.elf(t.ld("l.so", a, "-shared", "-z", "lazy", *args)).dynamic(DT_FLAGS_1) or [0])[0]
    for word, bit in (("now", 1), ("nodelete", 8), ("nodlopen", 0x40), ("origin", 0x80), ("initfirst", 0x20),
                      ("interpose", 0x400), ("nodefaultlib", 0x800), ("global", 2)):
        if t.linker == "lld" and word in ("nodefaultlib",):
            continue
        expect(one("-z", word) & bit, bit, f"DT_FLAGS_1 with -z {word}")
    expect(one(), 0, "DT_FLAGS_1 without any")


@case
def names_and_paths_in_the_output(t):
    """-soname, -rpath with either tag, -init and -fini."""
    a = t.obj("a.c", "void up(void){} void down(void){}", "-fPIC")
    elf = t.elf(t.ld("l.so", a, "-shared", "-soname", "libother.so.3", "-rpath", "/a", "-rpath=/b", "-rpath", "/a",
                     "--enable-new-dtags", "-init", "up", "-fini=down"))
    expect(elf.dynamic_strings(DT_SONAME), ["libother.so.3"], "DT_SONAME")
    expect((elf.dynamic_strings(DT_RUNPATH), elf.dynamic_strings(DT_RPATH)),
           (["/a:/b" if t.linker != "lld" else "/a:/b:/a"], []), "DT_RUNPATH")
    expect((elf.dynamic(DT_INIT), elf.dynamic(DT_FINI)), ([elf.sym("up")["value"]], [elf.sym("down")["value"]]), "DT_INIT, DT_FINI")
    elf = t.elf(t.ld("l.so", a, "-shared", "-R", "/a", "--disable-new-dtags"))
    expect((elf.dynamic_strings(DT_RUNPATH), elf.dynamic_strings(DT_RPATH)), ([], ["/a"]), "DT_RPATH")


@case
def build_ids(t):
    """--build-id in its forms: a number of a fixed size that depends on the contents."""
    a, b = t.obj("a.s", RET), t.obj("b.s", RET + " nop\n")
    note = lambda obj, *args: t.elf(t.ld("p", obj, *args)).content(".note.gnu.build-id")[16:]
    for how, size in (("--build-id=sha1", 20), ("--build-id=0x1234abcd", 4), ("--build-id", None)):
        first = note(a, how)
        if size:
            expect(len(first), size, f"size with {how}")
        expect(first, note(a, how), f"the same input with {how}")
        expect(first == note(b, how), size == 4, f"another input has the same with {how}")
    if t.linker != "lld":
        expect(note(a, "--build-id=0x12-34:ab")[:3], b"\x12\x34\xab", "given number")
    expect(".note.gnu.build-id" in t.elf(t.ld("p", a, "--build-id=sha1", "--build-id=none")).section_names(), False, "--build-id=none")


# --- what is left out --------------------------------------------------------

@case
def local_symbols(t):
    """-x, -X and --discard-none: which local symbols are in .symtab."""
    a = t.obj("a.s", RET + "named: nop\n.Ltemp: nop\n", "-Wa,-L")
    names = lambda *args: {n for n in t.elf(t.ld("p", a, *args)).sym_names() if n in ("named", ".Ltemp", "_start")}
    expect(names("-X"), {"named", "_start"}, "-X")
    expect(names("-x"), {"_start"}, "-x")
    expect(names("--discard-none"), {"named", ".Ltemp", "_start"}, "--discard-none")


@case
def stripping(t):
    """-S drops the debug sections, -s the symbol table as well."""
    a = t.obj("a.c", HELLO, "-g", "-fPIE")
    t.link("p", a)
    expect(".debug_info" in t.elf("p").section_names(), True, "debug sections")
    t.link("p", a, "-Wl,-S")
    names = t.elf("p").section_names()
    expect(([n for n in names if n.startswith(".debug")], ".symtab" in names), ([], True), "with -S")
    t.link("p", a, "-s")
    names = t.elf("p").section_names()
    expect([n for n in names if n.startswith(".debug") or n in (".symtab", ".strtab")], [], "with -s")
    t.prints("p", "hello")


@case
def removed_sections_are_listed(t):
    """--print-gc-sections names what --gc-sections drops."""
    a = t.obj("a.c", "int unused(void){ return 1; } void _start(void){}", "-ffunction-sections")
    r = t.ld_try("-o", "p", a, "--gc-sections", "--print-gc-sections")
    text = r.err if t.linker == "bfd" else r.out
    expect(r.rc, 0, "exit code")
    expect_in(".text.unused", text, "list")
    expect_not_in(".text._start", text, "list")
    if t.linker != "bfd":
        expect_in("removing unused section a.o:(.text.unused)\n", text, "list")


@case
def without_a_search_table(t):
    """--eh-frame-hdr makes the table that unwinders search, --no-eh-frame-hdr doesn't."""
    a = t.obj("a.c", "void _start(void){}", "-fasynchronous-unwind-tables")
    expect(len(t.elf(t.ld("p", a, "--eh-frame-hdr")).segments(PT_GNU_EH_FRAME)), 1, "with it")
    elf = t.elf(t.ld("p", a, *(["--no-eh-frame-hdr"] if t.linker != "bfd" else [])))
    expect((len(elf.segments(PT_GNU_EH_FRAME)), ".eh_frame" in elf.section_names()), (0, True), "without it")


@case
def unique_symbols_can_be_avoided(t):
    """--no-gnu-unique makes ordinary global symbols of unique ones, so a library can be unloaded."""
    a = t.obj("a.cpp", "template <class T> struct S { static T v; }; template <class T> T S<T>::v; int *f(){ return &S<int>::v; }", "-fPIC")
    name = "_ZN1SIiE1vE"
    expect(t.elf(t.ld("l.so", a, "-shared")).dynsym(name)["bind"], STB_GNU_UNIQUE, "binding")
    if t.linker != "bfd":
        expect(t.elf(t.ld("l.so", a, "-shared", "--no-gnu-unique")).dynsym(name)["bind"], STB_GLOBAL, "binding without")


# --- symbols -----------------------------------------------------------------

@case
def undefined_symbols_on_demand(t):
    """--unresolved-symbols, --warn-unresolved-symbols, -z defs and --no-undefined."""
    a = t.obj("a.c", "int missing(void); int f(void){ return missing(); } int _start(void){ return f(); }", "-fPIC")
    t.refused(t.ld_try("-o", "p", a), "NPKLD-SYM-002", "missing")
    t.ld("p", a, "--unresolved-symbols=ignore-all")
    t.ld("p", a, "--unresolved-symbols=ignore-in-object-files")
    r = t.ld_try("-o", "p", a, "--warn-unresolved-symbols")
    expect(r.rc, 0, "exit code with a warning")
    expect_in("missing", r.err, "warning")
    t.refused(t.ld_try("-o", "p", a, "--warn-unresolved-symbols", "--error-unresolved-symbols"), "NPKLD-SYM-002")
    t.ld("l.so", a, "-shared")
    for args in (["-z", "defs"], ["--no-undefined"]):
        t.refused(t.ld_try("-o", "l.so", a, "-shared", *args), "NPKLD-SYM-002", "missing")


@case
def libraries_must_have_what_they_need(t):
    """A program is refused if one of its libraries needs a symbol that nobody defines."""
    lib = t.obj("l.c", "int missing(void); int f(void){ return missing(); }", "-fPIC")
    t.link("libl.so", lib, "-shared", "-nostdlib")
    a = t.obj("a.c", "int f(void); int main(void){ return f(); }", "-fPIE")
    t.refused(t.cc_link("p", a, "./libl.so"), "NPKLD-SYM-010", "missing")
    t.link("p", a, "./libl.so", "-Wl,--allow-shlib-undefined")
    t.link("p", a, "./libl.so", "-Wl,--unresolved-symbols=ignore-in-shared-libs")
    b = t.obj("b.c", "int f(void); int g(void){ return f(); }", "-fPIC")
    t.link("libb.so", b, "./libl.so", "-shared")  # whoever uses this one may have it
    c = t.obj("c.c", '__attribute__((visibility("hidden"))) int missing(void){ return 1; }', "-fPIE")
    t.refused(t.cc_link("p", a, c, "./libl.so"), "NPKLD-SYM-010", "doesn't export it")
    d = t.obj("d.c", "int missing(void){ return 0; }", "-fPIE")
    t.prints(t.link("p", a, d, "./libl.so"), "")
    # Nobody can say what a library defines that isn't in the link.
    t.link("libdeep.so", t.obj("e.c", "int missing(void){ return 0; }", "-fPIC"), "-shared", "-nostdlib")
    t.link("libl.so", lib, "./libdeep.so", "-shared", "-nostdlib", "-Wl,-rpath,.")
    if t.linker != "bfd":  # which looks for it
        (t.dir / "libdeep.so").rename(t.dir / "libother.so")
    t.link("p", a, "./libl.so")


@case
def defsym_takes_expressions(t):
    """--defsym with numbers, symbols and expressions."""
    a = t.obj("a.s", RET + "second: ret\n")
    elf = t.elf(t.ld("p", a, "--defsym=number=0x1234", "--defsym", "same=_start", "--defsym=next=_start+1",
                     "--defsym=late=(_start + 0x10) * 1 - 4", "--defsym=mask=0xff & ~0xf"))
    start = elf.sym("_start")["value"]
    expect([elf.sym(n)["value"] for n in ("number", "same", "next", "late", "mask")],
           [0x1234, start, start + 1, start + 12, 0xf0], "values")
    t.refused(t.ld_try("-o", "p", a, "--defsym=x=1+"), "NPKLD-SCR-002", "--defsym")
    t.refused(t.ld_try("-o", "p", a, "--defsym=x"), "NPKLD-CLI-001")


@case
def wrapped_functions(t):
    """--wrap sends calls of f to __wrap_f, and those of __real_f to f."""
    a = t.obj("a.c", """
        #include <stdio.h>
        int number(int); int __real_number(int); int __wrap_number(int n){ return __real_number(n) + 1; }
        int main(void){ printf("%d\\n", number(1)); return 0; }""", "-fPIE")
    b = t.obj("b.c", "int number(int n){ return n * 10; }", "-fPIE")
    t.prints(t.link("p", a, b, "-Wl,--wrap=number"), "11")


@case
def wanted_symbols(t):
    """-u takes a member of an archive, and --require-defined insists on it."""
    t.obj("m.c", "int extra = 1;")
    t.ar("lib.a", "m.o")
    a = t.obj("a.s", RET)
    expect("extra" in t.elf(t.ld("p", a, "lib.a")).sym_names(), False, "without -u")
    ways = [["-u", "extra"], ["-uextra"], ["--undefined=extra"]]
    if t.linker != "lld":
        ways.append(["--require-defined=extra"])
    for args in ways:
        expect("extra" in t.elf(t.ld("p", a, "lib.a", *args)).sym_names(), True, f"with {args}")
    t.ld("p", a, "-u", "nowhere")
    if t.linker != "lld":
        t.refused(t.ld_try("-o", "p", a, "--require-defined=nowhere"), "NPKLD-SYM-008", "nowhere")


@case
def exports_of_a_program(t):
    """-E, --export-dynamic-symbol and --dynamic-list."""
    t.link("libe.so", t.obj("e.c", "int e(void){ return 1; }", "-fPIC"), "-shared", "-nostdlib")
    a = t.obj("a.c", "int e(void); int one, two; void _start(void){ e(); }", "-fPIE")
    t.file("list", "{ two; };")
    names = lambda *args: {n for n in t.elf(t.ld("p", a, "libe.so", "-pie", *args)).dynsym_names() if n in ("one", "two", "_start")}
    expect(names(), set(), "by default")
    expect(names("-E"), {"one", "two", "_start"}, "-E")
    expect(names("--export-dynamic-symbol=o*"), {"one"}, "--export-dynamic-symbol")
    expect(names("--dynamic-list=list"), {"two"}, "--dynamic-list")


@case
def libraries_can_bind_to_themselves(t):
    """-Bsymbolic and -Bsymbolic-functions: which references of a library can't be replaced."""
    a = t.obj("a.c", "int data = 1; int f(void){ return 1; } int g(void){ return f() + data; }", "-fPIC", "-O0")
    names = lambda *args: {r[2] for s in (".rela.dyn", ".rela.plt") for r in t.elf(t.ld("l.so", a, "-shared", *args)).relocs(s)} - {""}
    expect(names(), {"data", "f"}, "by default")
    expect(names("-Bsymbolic"), set(), "-Bsymbolic")
    expect(names("-Bsymbolic-functions"), {"data"}, "-Bsymbolic-functions")


@case
def archives_can_stay_private(t):
    """--exclude-libs hides what comes from archives."""
    t.obj("m.c", "int inner(void){ return 1; }", "-fPIC")
    t.ar("libm1.a", "m.o")
    a = t.obj("a.c", "int inner(void); int outer(void){ return inner(); }", "-fPIC")
    for libs, seen in (("ALL", False), ("libm1.a", False), ("libx.a:libm1.a", False), ("libx.a", True)):
        names = t.elf(t.ld("l.so", a, "libm1.a", "-shared", f"--exclude-libs={libs}")).dynsym_names()
        expect(("outer" in names, "inner" in names), (True, seen), f"exports with {libs}")


# --- inputs ------------------------------------------------------------------

@case
def where_libraries_are_found(t):
    """-L, -l, -l:FILE, --sysroot and -nostdlib."""
    for d in ("one", "two", "root/usr/lib", "root/extra"):
        (t.dir / d).mkdir(parents=True)
    t.obj("x.s", ".globl x\n.set x, 1\n")
    t.obj("y.s", ".globl x\n.set x, 2\n")
    t.ar("two/libx.a", "y.o")
    a = t.obj("a.s", RET + " .quad x\n")
    value = lambda *args: t.elf(t.ld("p", a, *args)).sym("x")["value"]
    t.refused(t.ld_try("-o", "p", a, "-lx"), "NPKLD-CLI-005", "x")
    expect(value("-Lone", "-Ltwo", "-lx"), 2, "the second directory")
    t.ar("one/libx.a", "x.o")
    expect(value("-Lone", "-Ltwo", "-lx"), 1, "the first directory")
    expect(value("-L", "two", "-L", "one", "-l", "x"), 2, "the other order")
    expect(value("-Ltwo", "-l:libx.a"), 2, "-l:FILE")
    t.ar("root/extra/libx.a", "x.o")
    expect(value("--sysroot=root", "-L=/extra", "-lx"), 1, "= in -L")
    if t.linker != "lld":  # which only has what -L says
        t.ar("root/usr/lib/libx.a", "y.o")
        expect(value(f"--sysroot={t.dir}/root", "-lx"), 2, "in the usual directories")
        t.refused(t.ld_try("-o", "p", a, f"--sysroot={t.dir}/root", "-nostdlib", "-lx"), "NPKLD-CLI-005", "x")


@case
def state_of_the_command_line(t):
    """-Bstatic, --as-needed and --whole-archive count for what follows, and can be saved."""
    t.link("libs.so", t.obj("s.c", "int s(void){ return 1; }", "-fPIC"), "-shared", "-nostdlib")
    t.obj("m.c", "int s(void){ return 2; }")
    t.ar("libs.a", "m.o")
    a = t.obj("a.c", "int s(void); int _start(void){ return s(); }")
    needed = lambda *args: t.elf(t.ld("p", a, "-L.", *args)).dynamic_strings(DT_NEEDED) if "-Bstatic" not in args[-2:] else \
        t.elf(t.ld("p", a, "-L.", *args)).segments(PT_DYNAMIC)
    expect(needed("-ls"), ["libs.so"], "a shared library")
    expect(needed("-Bstatic", "-ls"), [], "-Bstatic")
    expect(needed("--push-state", "-Bstatic", "--pop-state", "-ls"), ["libs.so"], "--pop-state")
    expect(needed("-Bstatic", "-Bdynamic", "-ls"), ["libs.so"], "-Bdynamic")
    b = t.obj("b.c", "int _start(void){ return 0; }")
    libs = lambda *args: (lambda e: e.dynamic_strings(DT_NEEDED) if e.section_by_name(".dynstr") else [])(t.elf(t.ld("q", b, "-L.", *args)))
    expect(libs("-ls"), ["libs.so"], "a library that isn't used")
    expect(libs("--as-needed", "-ls"), [], "--as-needed")
    expect(libs("--as-needed", "--no-as-needed", "-ls"), ["libs.so"], "--no-as-needed")
    if t.npkld:
        t.refused(t.ld_try("-o", "p", a, "--pop-state"), "NPKLD-CLI-001", "--pop-state")


@case
def response_files(t):
    """@FILE stands for the arguments in it, quoted like in a shell, and may name another one."""
    t.obj("with space.s", RET)
    t.file("inner", "'--defsym=x=0x5'\n--defsym=y=6")
    t.file("args", '"with space.o" -o  p\\ q\n\n@inner\n')
    t.must([t.ld_path, "@args"])
    elf = t.elf("p q")
    expect((elf.sym("x")["value"], elf.sym("y")["value"]), (5, 6), "symbols")


@case
def inputs_are_listed(t):
    """--trace prints every file that takes part."""
    t.obj("m.s", ".globl m\nm: ret\n")
    t.obj("n.s", ".globl n\nn: ret\n")
    t.ar("lib.a", "m.o", "n.o")
    a = t.obj("a.s", RET + " call m\n")
    r = t.ld_try("-o", "p", a, "lib.a", "--trace")
    expect(r.rc, 0, "exit code")
    expect(("a.o" in r.out, "m.o" in r.out or t.linker == "bfd", "n.o" in r.out), (True, True, False), "files")


@case(differs={"bfd": "writes the paths as they are, blanks and all"})
def files_read_become_a_rule_for_make(t):
    """--dependency-file names every file that was read, each once, as make and ninja read names."""
    t.obj("m.s", ".globl m\nm: ret\n")
    t.ar("lib.a", "m.o")
    t.file("libs.ld", "INPUT(lib.a lib.a)")
    t.file("v.map", "{ local: hidden*; };")
    odd = t.obj("a $1#b.s", RET + " call m\n")
    args = ["-shared", odd, "libs.ld", "--version-script=v.map"]
    t.ld("p", *args, "--dependency-file=p.d")
    names = ["a\\ $$1\\#b.o", "lib.a", "libs.ld", "v.map"]
    text = (t.dir / "p.d").read_text()
    rule, *rest = text.split("\n\n")
    expect(rule.startswith("p:"), True, "the output comes first")
    listed = [line.strip().removesuffix(" \\") for line in rule.splitlines()[1:]]
    expect(sorted(listed), names, "inputs")
    expect(sorted(r.strip() for r in rest), [f"{n}:" for n in names], "a rule for each input")
    # What make makes of it: the output is out of date if an input is newer.
    t.file("Makefile", "p: ; @echo again\ninclude p.d\n")
    os.utime(t.dir / odd, (1, 1))
    for f in ("lib.a", "libs.ld", "v.map"):
        os.utime(t.dir / f, (1, 1))
    expect_in("up to date", t.must(["make", "-r", "p"]).out, "nothing has changed")
    os.utime(t.dir / odd, (2**33, 2**33))
    expect_in("again", t.must(["make", "-r", "p"]).out, "an input has changed")
    t.refused(t.ld_try("-o", "p", *args, "--dependency-file=/no/such/place"), "NPKLD-OUT-001")


# --- the output file ---------------------------------------------------------

@case
def output_that_is_no_file(t):
    """/dev/null and a pipe can be the output, and stay what they are."""  # a pipe only here
    a = t.obj("a.s", RET)
    t.ld("/dev/null", a)
    expect(stat.S_ISCHR(os.stat("/dev/null").st_mode), True, "/dev/null is a device")
    if t.npkld:
        t.must(["sh", "-c", f"{t.ld_path} -o /dev/stdout a.o | cat > copy"])
        expect((t.dir / "copy").read_bytes()[:4], b"\x7fELF", "what came through the pipe")


@case
def output_replaces_the_old_one(t):
    """A running program can be linked anew, and other names of the old file keep it."""
    a = t.obj("a.s", RET)
    t.ld("p", a)
    os.link(t.dir / "p", t.dir / "other")
    before = (t.dir / "other").read_bytes()
    t.ld("p", a, "--defsym=x=1")
    expect((t.dir / "other").read_bytes() == before, True, "the other name has the old contents")
    expect("x" in t.elf("p").sym_names(), True, "the new file is there")
    expect(os.stat(t.dir / "p").st_mode & 0o111 != 0, True, "it's executable")


@case
def failed_link_leaves_no_output(t):
    """After an error there is no output file that a build could take for a good one."""
    a = t.obj("a.s", RET + " call missing\n")
    t.refused(t.ld_try("-o", "p", a), "NPKLD-SYM-002")
    expect((t.dir / "p").exists(), False, "output exists")
    r = t.ld_try("-o", "no/such/directory/p", t.obj("b.s", RET))
    t.refused(r, "NPKLD-", "no/such/directory/p")


# --- messages ----------------------------------------------------------------

@case
def warnings_can_be_errors_or_silent(t):
    """--fatal-warnings and -w."""
    a = t.obj("a.s", ".text\n.globl f\nf: ret\n")  # no _start: a warning
    r = t.ld_try("-o", "p", a)
    expect((r.rc, "_start" in r.err), (0, True), "a warning")
    r = t.ld_try("-o", "p", a, "--fatal-warnings")
    expect(r.rc != 0, True, "--fatal-warnings fails")
    if t.linker != "bfd":
        r = t.ld_try("-o", "p", a, "-w" if t.npkld else "--no-warnings")
        expect((r.rc, r.err), (0, ""), "-w")


@case
def linker_tells_what_it_is(t):
    """--version, -v and --help, which build tools ask for."""
    r = t.command([t.ld_path, "--version"])
    expect((r.rc, "GNU" in r.out), (0, True), "--version")
    r = t.command([t.ld_path, "-v"])
    expect((r.rc, "GNU" in r.out), (0, True), "-v")
    r = t.command([t.ld_path, "--help"])
    expect(r.rc, 0, "--help")
    expect_in("elf", r.out, "--help")
    if t.npkld:
        r = t.command([t.ld_path])
        expect((r.rc, "NPKLD-CLI-006" in r.err), (2, True), "without arguments")
        r = t.command([t.ld_path, "--frobnicate", "a.o"])
        expect((r.rc, "NPKLD-CLI-002" in r.err), (2, True), "an unknown option")


# --- limits ------------------------------------------------------------------

@case
def impossible_layouts_are_refused(t):
    """Sections that can't be protected, and images that no machine could load."""
    if not t.npkld:
        return
    a = t.obj("a.s", RET + section(".both", " ret", '"awx",@progbits'))
    t.refused(t.ld_try("-o", "p", a), "NPKLD-LAY-004", ".both")
    b = t.obj("b.s", RET + ".bss\n .zero 0x600000000000\n" + section(".lbss", " .zero 0x600000000000", '"aw",@nobits'))
    t.refused(t.ld_try("-o", "p", b), "NPKLD-LAY-005")
