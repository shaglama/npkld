"""What the options do that few builds need."""

import re
import struct

from cases_options import RET
from cases_output import R_X86_64_JUMP_SLOT, properties, property_note
from harness import (SHN_COMMON, STB_GLOBAL, STB_LOCAL, STT_FILE, STT_OBJECT, case, expect, expect_in,
                     expect_not_in)

STT_COMMON = 5
DT_NULL, DT_SYMBOLIC, DT_FLAGS, DT_FLAGS_1, DF_SYMBOLIC, DF_1_GROUP = 0, 16, 30, 0x6FFFFFFB, 2, 4
DT_X86_64_PLT, DT_X86_64_PLTSZ, DT_X86_64_PLTENT = 0x70000000, 0x70000001, 0x70000003
FEATURES, ISA_NEEDED, MEMORY_SEAL = 0xC0000002, 0xC0008002, 3
NONE = {"lld": "has no such option"}


# --- what the image asks of the processor and the system ----------------------

@case(differs={"lld": "knows no such keywords"})
def what_the_processor_must_have(t):
    """-z x86-64-v3 and the like say which instruction sets the output needs, besides what its objects say."""
    a = t.obj("a.s", property_note(3, 2) + RET)
    for name, bit in ("x86-64-baseline", 1), ("x86-64-v2", 2), ("x86-64-v3", 4), ("x86-64-v4", 8):
        expect(properties(t.elf(t.ld("p", a, "-z", name)))[ISA_NEEDED], bit | 2, f"needed with -z {name}")
    expect(properties(t.elf(t.ld("p", a, "-z", "x86-64-v4", "-z", "x86-64-v3")))[ISA_NEEDED], 6, "the last one counts")


@case(differs={"lld": "knows no such keywords"})
def addresses_with_bits_to_spare(t):
    """-z lam-u48 and -z lam-u57 say how many bits of an address the code leaves alone."""
    a = t.obj("a.s", property_note(3) + RET)
    marked = t.obj("b.s", property_note(3 | 4 | 8) + "nop")
    for name, bits in ("lam-u48", 4 | 8), ("lam-u57", 8):
        expect(properties(t.elf(t.ld("p", a, "-z", name)))[FEATURES], 3 | bits, f"features with -z {name}")
    for keyword, missing in (("lam-report", ("LAM_U48", "LAM_U57")), ("lam-u48-report", ("LAM_U48",)),
                             ("lam-u57-report", ("LAM_U57",))):
        for how in "none", "warning", "error":
            r = t.ld_try("-o", "p", "-z", f"{keyword}={how}", a, marked)
            expect(r.rc, int(how == "error"), f"exit code with {keyword}={how}")
            expect(("a.o" in r.err, "b.o" in r.err), (how != "none", False), f"objects named with {keyword}={how}")
            for name in missing * (how != "none"):
                expect_in(name, r.err, f"{keyword}={how}")
    r = t.ld_try("-o", "p", "-z", "lam-report=error", "-z", "lam-u48", a)
    expect((r.rc, r.err), (0, ""), "what an option claims is nobody's fault")


@case(differs={"lld": "knows no such keyword"})
def memory_that_stays_as_it_is(t):
    """-z memory-seal asks the loader to seal the image. Inputs have no say in that."""
    a = t.obj("a.s", property_note(3) + RET)
    sealed = t.obj("b.s", '.section .note.gnu.property,"a",@note\n .p2align 3\n .long 4, 8, 5\n .asciz "GNU"\n'
                          " .long 3, 0\n.text\nnop\n")

    for args, there in ((["-z", "memory-seal"], True), (["-z", "memory-seal", "-z", "nomemory-seal"], False), ([], False)):
        found = properties(t.elf(t.ld("p", a, *args)))
        expect((found.get(FEATURES), MEMORY_SEAL in found), (3, there), f"properties with {args}")
    elf = t.elf(t.ld("p", sealed))
    expect(".note.gnu.property" in elf.section_names() and MEMORY_SEAL in properties(elf), False, "sealed as its object")


# --- for the loader ----------------------------------------------------------

@case(differs=NONE)
def groups_of_libraries(t):
    """-Bgroup: the library finds what it needs among its own ones, and so nothing may be missing."""
    a = t.obj("a.c", "extern int there(void); int here(void){ return there(); }", "-fPIC")
    t.refused(t.ld_try("-shared", "-o", "a.so", a, "-Bgroup"), "NPKLD-SYM-002", "there")
    t.link("libb.so", t.obj("b.c", "int there(void){ return 3; }", "-fPIC"), "-shared")
    elf = t.elf(t.ld("a.so", "-shared", a, "-Bgroup", "libb.so"))
    expect(elf.dynamic(DT_FLAGS_1)[0] & DF_1_GROUP, DF_1_GROUP, "DF_1_GROUP")


@case(differs=NONE)
def room_in_the_dynamic_section(t):
    """--spare-dynamic-tags leaves entries behind the last one, for whoever wants to add some later."""
    a = t.obj("a.s", RET)
    size = {n: t.elf(t.ld("a.so", "-shared", a, *args)).section(".dynamic")["sh_size"]
            for n, args in ((0, ["--spare-dynamic-tags=0"]), (7, ["--spare-dynamic-tags", "7"]))}
    expect(size[7] - size[0], 7 * 16, "room for 7 entries")
    expect(t.elf("a.so").content(".dynamic")[-8 * 16:], bytes(8 * 16), "empty entries at the end")


@case(differs={"lld": "makes the loader find the library's own symbols first even then"})
def a_dynamic_list_is_stronger_than_Bsymbolic(t):
    """What a dynamic list names can be replaced, with -Bsymbolic too: the loader mustn't look into the library first."""
    a = t.obj("a.c", "int open_one = 1, closed_one = 1; int sum(void){ return open_one * 10 + closed_one; }", "-fPIC")
    main = t.obj("m.c", '#include <stdio.h>\nint open_one = 5, closed_one = 5; int sum(void);\n'
                        'int main(void){ printf("%d", sum()); return 0; }', "-fPIE")
    t.file("list", "{ open_one; };")
    for args in (["-Wl,-Bsymbolic", "-Wl,--dynamic-list=list"], ["-Wl,-Bsymbolic", "-Wl,--export-dynamic-symbol=open_one"]):
        if t.linker == "bfd" and len(args[1]) > 30:
            continue  # which doesn't take this option for a list
        t.link("liba.so", a, "-shared", *args)
        elf = t.elf("liba.so")
        flags = elf.dynamic(DT_FLAGS) + [0]
        expect((flags[0] & DF_SYMBOLIC, elf.dynamic(DT_SYMBOLIC)), (0, []), f"claims with {args}")
        t.prints(t.link("p", main, "liba.so", "-Wl,-E"), "51")
    t.link("liba.so", a, "-shared", "-Wl,-Bsymbolic")
    t.prints(t.link("p", main, "liba.so", "-Wl,-E"), "11")


CPP_LIBRARY = """
    #include <new>
    #include <cstdlib>
    #include <typeinfo>
    struct Base { virtual ~Base(); int x; }; Base::~Base() {}
    int data = 1; int zeros; const int constant = 5; thread_local int own = 3;
    int function() { return data + zeros + own; }
    int user() { return function() + data; }
    void *operator new(std::size_t n) { return std::malloc(n); }
    void operator delete(void *p) noexcept { std::free(p); }
    void operator delete(void *p, std::size_t) noexcept { std::free(p); }
    void *make() { return new Base; }
    const std::type_info &kind() { return typeid(Base); }"""


@case(differs=NONE)
def lists_of_dynamic_symbols_by_kind(t):
    """--dynamic-list-data, -cpp-new and -cpp-typeinfo say which symbols of a library can be replaced."""
    a = t.obj("a.cc", CPP_LIBRARY, "-fPIC", "-O0")
    kinds = {"data": {"data", "zeros", "_ZTV4Base", "_ZTI4Base"}, "cpp-new": {"_Znwm", "_ZdlPvm"},
             "cpp-typeinfo": {"_ZTI4Base"}}
    own = {"data", "zeros", "_ZTV4Base", "_ZTI4Base", "_Znwm", "_ZdlPvm", "_Z8functionv", "_ZN4BaseC1Ev"}
    for args in (["data"], ["cpp-new"], ["cpp-typeinfo"], ["data", "cpp-new"]):
        elf = t.elf(t.link("a.so", a, "-shared", *[f"-Wl,--dynamic-list-{kind}" for kind in args]))
        looked_up = {name for table in (".rela.dyn", ".rela.plt") for _, _, name, _ in elf.relocs(table)} & own
        expect(looked_up, set().union(*[kinds[kind] for kind in args]), f"what can be replaced with {args}")


@case(differs={"lld": "knows no such keyword"})
def weak_symbols_that_nobody_looks_for(t):
    """-z nodynamic-undefined-weak: what isn't there when the output is made isn't looked for later either."""
    t.link("libc1.so", t.obj("c.c", "int there(void){ return 2; }", "-fPIC"), "-shared")
    a = t.obj("a.c", """
        extern int absent(void) __attribute__((weak)); extern int gone __attribute__((weak));
        int there(void) __attribute__((weak));
        int f(void){ return (absent ? absent() : 5) + (&gone != 0) + there(); }
        int main(void){ return f(); }""", "-fPIC", "-O2")
    for kind in ["-pie"], ["-no-pie"], ["-shared"]:
        for keyword, names in (("dynamic-undefined-weak", {"absent", "gone", "there"}),
                               ("nodynamic-undefined-weak", {"there"})):
            elf = t.elf(t.link("p", a, *kind, "-Wl,--no-as-needed", "libc1.so", "-Wl,-z," + keyword))
            expect(set(elf.dynsym_names()) & {"absent", "gone", "there"}, names, f"{kind} with {keyword}")
            if kind != ["-shared"]:
                expect(t.run("p").rc, 7, f"exit code {kind} with {keyword}")


@case(differs={"lld": "knows no such keyword"})
def stubs_are_marked_for_the_loader(t):
    """-z mark-plt: .dynamic tells where the stubs are, and every slot's relocation where its stub jumps."""
    main = '#include <stdio.h>\nint main(void){ puts("one"); return putchar(10) != 10; }'
    for protection, home, skip in ("full", ".plt.sec", 4), ("none", ".plt", 0):
        a = t.obj("a.c", main, "-fPIE", f"-fcf-protection={protection}")
        ibt = "ibtplt" if protection == "full" else "lazy"
        elf = t.elf(t.link("p", a, "-pie", "-Wl,-z,lazy,-z,mark-plt,-z," + ibt))
        stubs = elf.section(home)
        expect([elf.dynamic(tag) for tag in (DT_X86_64_PLT, DT_X86_64_PLTSZ, DT_X86_64_PLTENT)],
               [[stubs["sh_addr"]], [stubs["sh_size"]], [16]], f"the entries with -fcf-protection={protection}")
        for slot, kind, name, addend in elf.relocs(".rela.plt"):
            expect(kind, R_X86_64_JUMP_SLOT, name)
            code = elf.data[elf.vaddr_to_foff(addend):][:6]
            expect((addend - stubs["sh_addr"]) % 16, skip, f"{name}'s stub")
            expect((code[:2], addend + 6 + struct.unpack("<i", code[2:])[0]), (b"\xff\x25", slot), f"{name}'s jump")
        t.prints("p", "one")
    elf = t.elf(t.link("p", a, "-pie", "-Wl,-z,mark-plt,-z,nomark-plt"))
    expect((elf.dynamic(DT_X86_64_PLT), {add for _, _, _, add in elf.relocs(".rela.plt")} - {0}), ([], set()), "unmarked")


@case(differs={"lld": "knows no such keyword"})
def calls_are_filled_up(t):
    """-z call-nop says what stands beside a call that no longer goes through the GOT."""
    a = t.obj("a.s", ".globl _start, f\n_start: call *f@GOTPCREL(%rip)\n mov %eax, %edi\n mov $60, %eax\n syscall\n"
                     "f: mov $7, %eax\n ret\n")
    for how, front, back in (("prefix-addr", b"\x67", b""), ("suffix-nop", b"", b"\x90"), ("prefix-0x90", b"\x90", b""),
                             ("prefix-0x2e", b"\x2e", b""), ("suffix-144", b"", b"\x90")):
        elf = t.elf(t.ld("p", a, "-z", "call-nop=" + how, "-q"))
        distance = 15 - 5 - len(front)
        expect(elf.content(".text")[:6], front + b"\xe8" + struct.pack("<i", distance) + back, how)
        expect(elf.kept_relocs(".text"), [(1 + len(front), 2, "f", -4)], f"the relocation with {how}")
        expect(t.run("p").rc, 7, f"exit code with {how}")
    if t.npkld:  # GNU ld makes programs that crash
        for how in "prefix-0xcc", "suffix-0x67", "prefix-300", "prefix-":
            t.refused(t.ld_try("-o", "p", a, "-z", "call-nop=" + how), "NPKLD-CLI-001", "call-nop")
    t.refused(t.ld_try("-o", "p", a, "-z", "call-nop=nothing"), "NPKLD-CLI-002", "call-nop=nothing")


# --- inputs ------------------------------------------------------------------

@case(differs={"lld": "has no --ignore-unresolved-symbol"})
def missing_symbols_that_are_excused(t):
    """--ignore-unresolved-symbol: this one may be missing, others not."""
    a = t.obj("a.s", ".globl _start\n_start: call gone\n call *gone@GOTPCREL(%rip)\n .quad gone\n")
    b = t.obj("b.s", ".globl f\nf: call lost\n")
    t.refused(t.ld_try("-o", "p", a), "NPKLD-SYM-002", "gone")
    r = t.ld_try("-o", "p", a, "--ignore-unresolved-symbol=gone")
    expect((r.rc, r.err), (0, ""), "with the excuse")
    r = t.refused(t.ld_try("-o", "p", a, b, "--ignore-unresolved-symbol", "gone"), "NPKLD-SYM-002", "lost")
    expect_not_in("gone", r.err)
    t.ld("p", a, b, "--ignore-unresolved-symbol=gone", "--ignore-unresolved-symbol=lost")
    t.ld("a.so", "-shared", "-z", "defs", t.obj("c.s", "call gone@PLT"), "--ignore-unresolved-symbol=gone")


@case(differs=NONE)
def directories_behind_the_others(t):
    """-Y adds directories that are searched after all of -L."""
    main = t.obj("m.c", "int f(void); int main(void){ return f(); }")
    for where, value in ("one", 1), ("two", 2), ("three", 3):
        t.ar(f"{where}/libf.a", t.obj(f"{where}/f.c", f"int f(void){{ return {value}; }}"))
    for args, value in ((["-Y", "one:two"], 1), (["-Y", "one:two", "-L", "three"], 3), (["-Y", "empty:two"], 2),
                        (["-Yone"], 1)):
        t.link("p", main, *[word for a in args for word in ("-Xlinker", a)], "-lf")
        expect(t.run("p").rc, value, f"the library with {args}")


@case(differs={"lld": "takes a library for another processor, and then complains about it"})
def libraries_for_other_processors(t):
    """A search passes over a library for another kind of processor, with a warning."""
    here = t.obj("here/f.c", "int f(void){ return 4; }", "-fPIC")
    old = t.obj("old/f.c", "int f(void){ return 5; }", "-m32", "-fno-pic", "-fno-asynchronous-unwind-tables")
    main = t.obj("m.c", "int f(void); int main(void){ return f(); }")
    t.ar("here/libf.a", here)
    t.ar("old/libf.a", old)
    t.must(["ld.bfd", "-m", "elf_i386", "-shared", "-o", "old/libshared.so", old])
    t.file("old/libscript.so", "OUTPUT_FORMAT(elf32-i386)\nGROUP ( libf.a )\n")
    for name in "shared", "script":
        t.ar(f"here/lib{name}.a", here)
    for name in "f", "shared", "script":
        args = ("-Wl,-L,old,-L,here", main, f"-l{name}")
        r = t.cc_link("p", *args)
        expect((r.rc, t.run("p").rc), (0, 4), f"-l{name}")
        file = "old/libf.a" if name == "f" else f"old/lib{name}.so"
        expect_in(file, r.err, "warnings")
        if t.npkld:
            expect(r.err.count("NPKLD-CLI-008"), 1, "one message for a library")
        r = t.cc_link("p", *args, "-Wl,--no-warn-search-mismatch")
        expect((r.rc, r.err), (0, ""), f"-l{name} without warnings")
        t.refused(t.cc_link("p", *args, "-Wl,--fatal-warnings"), "NPKLD-CLI-008", file)
    # Without one that fits, the library is missing.
    t.refused(t.cc_link("p", main, "-Wl,-L,old", "-lf"), "NPKLD-CLI-005", "f")
    # A path is no search.
    t.refused(t.cc_link("p", main, "old/libf.a"))


@case(differs={"bfd": "changes only the names behind the option, and not those of -l"})
def inputs_are_replaced(t):
    """--remap-inputs=PATTERN=FILE and --remap-inputs-file: another file takes the place of an input."""
    main = t.obj("m.c", "int f(void); int main(void){ return f(); }")
    for name, value in ("one", 1), ("two", 2), ("three", 3):
        t.obj(f"{name}.c", f"int f(void){{ return {value}; }}")
    t.file("lib/libf.a", (t.dir / t.ar("libf.a", "one.o")).read_bytes())

    def value(*args):
        t.link("p", main, *args)
        return t.run("p").rc

    expect(value("one.o", "-Wl,--remap-inputs=one.o=two.o"), 2, "by its name")
    expect(value("one.o", "-Wl,--remap-inputs=on?.o=two.o"), 2, "by a pattern")
    expect(value("one.o", "-Wl,--remap-inputs=one.o=two.o", "-Wl,--remap-inputs=two.o=three.o"), 2, "only once")
    expect(value("one.o", "two.o", "-Wl,--remap-inputs=two.o=/dev/null"), 1, "left out")
    expect(value("-Wl,--remap-inputs=*/libf.a=three.o", "-Llib", "-lf"), 3, "a library that was found")
    t.file("all.ld", "INPUT(one.o)\n")
    expect(value("all.ld", "-Wl,--remap-inputs=one.o=three.o"), 3, "a file that a script names")
    t.file("list", "# what to take\n\ntwo.o=three.o\non*.o=two.o\n")
    expect(value("one.o", "-Wl,--remap-inputs-file=list"), 2, "by a list")


@case(differs={"lld": "wants a = between the words", "bfd": "changes only the names behind the option"})
def lists_of_inputs_to_replace(t):
    """The words of a line in the file of --remap-inputs-file can stand apart too."""
    main = t.obj("m.c", "int f(void); int main(void){ return f(); }")
    for name, value in ("one", 1), ("two", 2):
        t.obj(f"{name}.c", f"int f(void){{ return {value}; }}")
    t.file("list", "# what to take\n\none.o   two.o # and why\n")
    t.link("p", main, "one.o", "-Wl,--remap-inputs-file=list")
    expect(t.run("p").rc, 2, "with a blank")
    t.refused(t.cc_link("p", main, "one.o", "-Wl,--remap-inputs-file=nowhere"), "NPKLD-CLI-004", "nowhere")


ARCHIVES = (("one", "int two(void); int one(void){ return two(); }"), ("two", "int two(void){ return 0; }"),
            ("spare", "int spare(void){ return 0; }"))


@case(differs={"bfd": "has neither option"})
def why_members_are_taken(t):
    """--why-extract names the symbol that brought in each member, --print-archive-stats counts them."""
    t.ar("libx.a", *[t.obj(f"{name}.c", source) for name, source in ARCHIVES])
    t.ar("liby.a", t.obj("three.cc", "int three(int a) { return a; }"))
    main = t.obj("m.c", "int one(void); int _start(void){ return one(); }")
    t.ld("p", main, "libx.a", "-u", "_Z5threei", "liby.a", "--why-extract=why", "--print-archive-stats=stats")
    expect((t.dir / "why").read_text(), "reference\textracted\tsymbol\nm.o\tlibx.a(one.o)\tone\n"
           "libx.a(one.o)\tlibx.a(two.o)\ttwo\n<internal>\tliby.a(three.o)\tthree(int)\n", "the reasons")
    expect((t.dir / "stats").read_text(), "members\textracted\tarchive\n3\t2\tlibx.a\n1\t1\tliby.a\n", "the counts")
    r = t.ld_try("-o", "p", main, "libx.a", "--why-extract=-")
    expect((r.rc, r.out.count("\n"), r.err), (0, 3, ""), "on standard output")
    # Most of all, one wants to know when the link fails.
    r = t.refused(t.ld_try("-o", "p", main, "libx.a", "-u", "x", t.obj("u.c", "int no(void); int g(void){ return no(); }"),
                           "--why-extract=-"), "NPKLD-SYM-002", "no")
    expect_in("m.o\tlibx.a(one.o)\tone\n", r.out, "the reasons of a link that fails")


@case(differs={"bfd": "has no such option"})
def members_by_a_pattern(t):
    """--undefined-glob takes every member of an archive that defines a name of this form."""
    t.ar("libx.a", *[t.obj(f"{name}.c", source) for name, source in ARCHIVES])
    a = t.obj("a.s", RET)
    for pattern, names in ("spar?", {"spare"}), ("*", {"one", "two", "spare"}), ("[xo]n*", {"one", "two"}), ("no*", set()):
        for more in [], ["--gc-sections"][:t.npkld]:  # ld.lld takes such a member, and then forgets why
            elf = t.elf(t.ld("p", a, "libx.a", f"--undefined-glob={pattern}", *more))
            expect(set(elf.sym_names()) & {"one", "two", "spare"}, names, f"{pattern} {more}")


# --- symbols and sections ----------------------------------------------------

@case(differs=NONE)
def exported_symbols_are_roots(t):
    """--gc-keep-exported: --gc-sections keeps what others could use, if it were exported."""
    a = t.obj("a.c", """
        int used(void){ return 1; } int could_be(void){ return 2; } int never = 5;
        static __attribute__((noinline)) int quiet(void){ return 3; }
        __attribute__((visibility("hidden"))) int hidden(void){ return quiet(); }
        __attribute__((visibility("protected"))) int shielded(void){ return 4; }
        int _start(void){ return used(); }""", "-ffunction-sections", "-fdata-sections", "-O0")
    names = {"used", "could_be", "never", "quiet", "hidden", "shielded"}
    for args, kept in (["--gc-sections"], {"used"}), (["--gc-sections", "--gc-keep-exported"],
                                                      {"used", "could_be", "never", "shielded"}):
        expect(set(t.elf(t.ld("p", a, *args)).sym_names()) & names, kept, f"what stays with {args}")


@case(differs={"lld": "knows no such keyword"})
def local_symbols_get_numbers(t):
    """-z unique-symbol: no two local symbols of the output have the same name."""
    a = t.obj("a.c", "static int once(void){ return 1; } static int again(void){ return 2; }\n"
                     "int f(void){ return once() + again(); }", "-O0")
    b = t.obj("b.c", "static int again(void){ return 5; } int g(void){ return again(); }", "-O0")
    for args in ["-e", "f"], ["-r"], ["-e", "f", "--emit-relocs"]:
        elf = t.elf(t.ld("p", *args, a, b, "-z", "unique-symbol"))
        names = sorted(s["name"] for s in elf.symbols() if s["bind"] == STB_LOCAL and s["name"] and s["type"] not in (3,))
        expect(names, ["a.c", "again.0", "again.1", "b.c", "once.0"], f"local symbols with {args}")
        expect({s["name"] for s in elf.symbols() if s["type"] == STT_FILE}, {"a.c", "b.c"}, "names of the sources")
    expect("again" in t.elf(t.ld("p", a, b, "-e", "f", "-z", "unique-symbol", "-z", "nounique-symbol")).sym_names(), True,
           "without numbers")


@case(differs={"lld": "always keeps the type and knows no such keywords"})
def the_type_of_common_symbols(t):
    """With -r a common symbol keeps its type, unless -z common or -z nocommon gives it one."""
    plain = t.obj("a.c", "int shared;", "-fcommon")
    typed = t.obj("b.c", "int shared;", "-fcommon", "-Wa,--elf-stt-common=yes")
    for args, wanted in ([], (STT_OBJECT, STT_COMMON)), (["-z", "common"], (STT_COMMON,) * 2), (
            ["-z", "nocommon"], (STT_OBJECT,) * 2):
        for source, kind in zip((plain, typed), wanted):
            sym = t.elf(t.ld("p", "-r", source, *args)).sym("shared")
            expect((sym["type"], sym["shndx"], sym["bind"]), (kind, SHN_COMMON, STB_GLOBAL), f"{source} with {args}")
    t.ld("p", "-z", "common", typed, t.obj("m.s", RET))
    expect(t.elf("p").sym("shared")["type"], STT_OBJECT, "in a program it's an object")


@case
def images_without_section_headers(t):
    """-z nosectionheader leaves only what is loaded. The image runs all the same."""
    a = t.obj("its_source.c", '#include <stdio.h>\nint main(void){ puts("alive"); return 0; }', "-g")
    for kind in "-pie", "-static", "-no-pie":
        full = t.elf(t.link("q", a, kind))
        t.link("p", a, kind, "-Wl,-z,nosectionheader,--build-id=sha1")
        t.prints("p", "alive")
        elf = t.elf("p")
        expect((elf.e_shoff, elf.e_shnum, elf.e_shstrndx), (0, 0, 0), f"section headers with {kind}")
        expect(len(elf.data) < len(full.data), True, f"smaller with {kind}")
        last = max(ph["p_offset"] + ph["p_filesz"] for ph in elf.phdrs)
        expect(last <= len(elf.data) < last + 4096, True, f"nothing behind the last load with {kind}")
        expect(b"alive" in elf.data and b"its_source" not in elf.data, True, f"no names with {kind}")
    t.refused(t.ld_try("-r", "-z", "nosectionheader", "-o", "p", a), "NPKLD-CLI-007", "nosectionheader")
    if t.linker != "bfd":  # which keeps relocations that nobody can find
        t.refused(t.cc_link("p", a, "-Wl,-q,-z,nosectionheader"), "NPKLD-CLI-007", "nosectionheader")


@case(differs={"lld": "always does so"})
def the_linker_signs_its_work(t):
    """--enable-linker-version puts the linker's name into .comment, among those of the compilers."""
    a = t.obj("a.s", RET + '.section .comment,"MS",@progbits,1\n .asciz "a compiler"\n')
    who = b"npkld" if t.npkld else b"GNU ld"
    for args in [], ["-r"], ["-s"], ["-shared"]:
        for more, there in ([], False), (["--enable-linker-version"], True), (
                ["--enable-linker-version", "--disable-linker-version"], False):
            comment = t.elf(t.ld("p", a, *args, *more)).content(".comment")
            expect(b"a compiler\0" in comment, True, f"the compiler with {args + more}")
            expect((who in comment, comment.endswith(b"\0")), (there, True), f"the linker with {args + more}")


# --- what the linker tells -----------------------------------------------------

@case(differs={"lld": "has neither option"})
def questions_without_a_link(t):
    """--print-output-format, --print-sysroot and --target-help answer without inputs."""
    for args, answer in ((["--print-output-format"], "elf64-x86-64"), (["--oformat=binary", "--print-output-format"], "binary"),
                         (["--sysroot=/some/where", "--print-sysroot"], "/some/where")):
        r = t.ld_try(*args)
        expect((r.rc, r.out.strip(), r.err), (0, answer, ""), str(args))
    expect(t.ld_try("--target-help").rc, 0, "--target-help")
    r = t.ld_try("--print-output-format", "-o", "p", t.obj("a.s", RET))
    expect((r.rc, r.out.strip(), (t.dir / "p").exists()), (0, "elf64-x86-64", True), "together with a link")


@case(differs={"lld": "has neither option", "bfd": "lists what is left out in any case"})
def maps_with_more_and_less(t):
    """--no-print-map-locals leaves out local symbols, --print-map-discarded adds the sections that are left out."""
    a = t.obj("a.c", "static int quiet(void){ return 1; } int unused(void){ return 2; } int _start(void){ return quiet(); }",
              "-ffunction-sections", "-O0")
    whole = t.ld_try("-o", "p", a, "-Map=-").out
    expect((len(re.findall(r"\bquiet$", whole, re.M)), "unused" in whole), (1, True), "an ordinary map")
    short = t.ld_try("-o", "p", a, "-Map=-", "--no-print-map-locals").out
    expect((re.findall(r"\bquiet$", short, re.M), "unused" in short), ([], True), "without local symbols")
    plain = t.ld_try("-o", "p", a, "-Map=-", "--gc-sections").out
    expect_not_in(".text.unused", plain, "a map after --gc-sections")
    more = t.ld_try("-o", "p", a, "-Map=-", "--gc-sections", "--print-map-discarded").out
    expect_in("a.o:(.text.unused)", more, "a map with --print-map-discarded")
    expect_not_in("a.o:(.symtab)", more, "a map with --print-map-discarded")


@case
def nothing_is_said_twice(t):
    """A link that has to begin anew, because a script puts something far away, doesn't repeat what it has said."""
    t.ar("libx.a", t.obj("f.s", ".globl f\nf: ret\n"))
    a = t.obj("a.s", ".globl _start\n_start: mov far@GOTPCREL(%rip), %rax\n call f\n"
                     ".section .far,\"aw\"\n.globl far\nfar: .quad 1\n")
    t.file("s.ld", "SECTIONS { . = 0x10000; .text : { *(.text) } .got : { *(.got) } . = 0x200000000; .far : { *(.far) } }")
    more = [] if t.linker == "bfd" else ["--why-extract=-", "--print-archive-stats=-"]
    r = t.ld_try("-v", "-t", "-y", "far", "-T", "s.ld", "-o", "p", a, "libx.a", *more)
    expect(r.rc, 0, f"exit code of the link ({r.err})")
    lines = r.out.splitlines()
    expect(sorted(line for line in set(lines) if lines.count(line) > 1), [], "lines that come twice")
    expect(t.elf("p").sym("far")["value"], 0x200000000, "address of far")
