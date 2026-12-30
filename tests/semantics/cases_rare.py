"""What the options do that few builds need."""

import re
import shutil
import struct
import subprocess
import tarfile
import zlib

from cases_options import RET
from cases_output import R_X86_64_JUMP_SLOT, properties, property_note
from harness import (DT_NEEDED, SHF_COMPRESSED, SHN_COMMON, SHN_UNDEF, STB_GLOBAL, STB_LOCAL, STT_FILE, STT_OBJECT, case,
                     expect, expect_in, expect_not_in)

STT_COMMON = 5
DT_NULL, DT_SYMBOLIC, DT_FLAGS, DT_FLAGS_1, DF_SYMBOLIC, DF_1_GROUP = 0, 16, 30, 0x6FFFFFFB, 2, 4
DT_X86_64_PLT, DT_X86_64_PLTSZ, DT_X86_64_PLTENT = 0x70000000, 0x70000001, 0x70000003
FEATURES, ISA_NEEDED, MEMORY_SEAL, NEEDED = 0xC0000002, 0xC0008002, 3, 0xB0008000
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


LIBRARY_AND_USER = """
    int value = 5; int f(void) { return 2; }""", """
    extern int value, f(void); int (*pointer)(void) = f;
    int main(void) { return value + pointer(); }"""


@case(differs={"lld": "never writes this property"})
def objects_that_ask_for_no_copies(t):
    """What -mno-direct-extern-access says about an object holds for the output, unless that has copies after all."""
    library, user = LIBRARY_AND_USER
    asks = t.obj("a.c", library, "-fPIC", "-mno-direct-extern-access")
    plain = t.obj("b.c", "int other;", "-fPIC")
    for args, objects, wanted in (([], (asks, plain), 1), ([], (plain,), None),
                                  (["-Wl,-z,indirect-extern-access"], (plain,), 1),
                                  (["-Wl,-z,noindirect-extern-access"], (asks,), None)):
        elf = t.elf(t.link("lib.so", *objects, "-shared", *args))
        found = properties(elf) if ".note.gnu.property" in elf.section_names() else {}
        expect(found.get(NEEDED), wanted, f"the property of a library of {objects} with {args}")
    t.link("lib.so", plain, t.obj("l.c", library, "-fPIC"), "-shared")
    # This object has the address of the function and reads the variable without the GOT.
    direct = t.obj("m.c", user, "-fno-pie")
    asks = t.obj("c.c", "int nothing;", "-fPIE", "-mno-direct-extern-access")
    elf = t.elf(t.link("p", direct, asks, "-no-pie", "lib.so"))
    expect(properties(elf).get(NEEDED, 0), 0, "the property of a program with a copy")
    expect(t.run("p").rc, 7, "exit code of the program with a copy")
    elf = t.elf(t.link("p", t.obj("n.c", user, "-fPIE", "-mno-direct-extern-access"), "-pie", "lib.so"))
    expect((properties(elf).get(NEEDED), t.run("p").rc), (1, 7), "property and exit code of a program without")
    t.refused(t.cc_link("p", direct, "-no-pie", "lib.so", "-Wl,-z,indirect-extern-access"), "NPKLD-SYM-004", "value")


@case(differs={"lld": "knows no such keyword"})
def what_the_objects_ask_of_the_processor(t):
    """-z isa-level-report names the objects that need or use an instruction set."""
    a = t.obj("a.s", property_note(3, 4) + RET)
    b = t.obj("b.s", property_note(3, used=1) + "nop")
    c = t.obj("c.s", property_note(3) + "nop")
    for how, named in ("none", []), ("needed", ["a.o"]), ("used", ["b.o"]), ("all", ["a.o", "b.o"]):
        r = t.ld_try("-o", "p", a, b, c, "-z", "isa-level-report=" + how)
        expect((r.rc, [o for o in ("a.o", "b.o", "c.o") if o in r.out + r.err]), (0, named), f"objects with {how}")
        for name, there in ("x86-64-v3", "a.o" in named), ("x86-64-baseline", "b.o" in named):
            expect(name in r.out + r.err, there, f"{name} with {how}")
    t.refused(t.ld_try("-o", "p", a, "-z", "isa-level-report=some"), "NPKLD-CLI-002", "isa-level-report=some")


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


@case(differs=NONE)
def versions_by_the_name_of_the_library(t):
    """--default-symver: what a library exports without a version gets one, which is called like the library."""
    source = "int named(void){ return 3; } int other(void){ return 4; }"
    plain = t.obj("a.c", source, "-fPIC")
    older = t.obj("b.c", source + '__asm__(".symver old, other@V0"); int old(void){ return 5; }', "-fPIC")
    main = t.obj("m.c", "int named(void), other(void); int main(void){ return named() * 10 + other(); }")
    t.file("v.map", "V0 { }; V1 { global: named; };")

    def versions(file):
        return {name for name in t.versioned_names(file) if name.startswith(("named@", "other@"))}

    for args, exports, needs in (
            ((plain,), {"named@@libv.so.1", "other@@libv.so.1"}, {"named@libv.so.1", "other@libv.so.1"}),
            ((older, "-Wl,--version-script=v.map"), {"named@@V1", "other@@libv.so.1", "other@V0"},
             {"named@V1", "other@libv.so.1"})):
        t.link("libv.so.1", *args, "-shared", "-Wl,--default-symver,-soname,libv.so.1")
        expect(versions("libv.so.1"), exports, f"exports of {args}")
        t.link("p", main, "libv.so.1")
        expect((versions("p"), t.run("p").rc), (needs, 34), f"what a program needs, and its exit code with {args}")
    t.link("libw.so", plain, "-shared", "-Wl,--default-symver")
    expect(versions("libw.so"), {"named@@libw.so", "other@@libw.so"}, "the name of the file if there is no soname")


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


def asks_for(*names):
    """What Clang makes of #pragma comment(lib, "NAME")."""
    return "".join(f'__asm__(".pushsection .deplibs,\\"MS\\",@0x6fff4c04,1\\n.asciz \\"{name}\\"\\n.popsection");\n'
                   for name in names)


@case(differs={"bfd": "takes no notice"})
def libraries_that_objects_ask_for(t):
    """An object can name libraries itself. They are searched for like those of -l, and come behind all other inputs."""
    for name, source in (("two", "int two(void){ return 2; }"), ("three", "int three(void){ return 3; }"),
                         ("chain", asks_for("three") + "int three(void); int chain(void){ return three() + 1; }")):
        t.ar(f"lib/lib{name}.a", t.obj(f"{name}.c", source))
    t.obj("lib/plain.c", "int two(void){ return 5; }")
    calls = "int chain(void), two(void); int main(void){ return chain() * 10 + two(); }"
    by_name = t.obj("a.c", asks_for("chain", "two") + calls)
    # What was asked for twice is there once. For ld.lld that holds only for archives.
    for asked, value in (("chain", "two"), 42), (("chain", "plain.o"), 45), (("chain", "lib/libtwo.a"), 42), (
            ("two", "chain", "two"), 42), *[(("chain", "plain.o", "plain.o"), 45)][:t.linker != "lld"]:
        main = t.obj("m.c", asks_for(*asked) + calls)
        for more in [], ["-static"]:
            expect(t.run(t.link("p", main, "-Llib", *more)).rc, value, f"an object that asks for {asked} {more}")
    t.ar("libown.a", t.obj("own.c", "int two(void){ return 7; }"))
    expect(t.run(t.link("p", by_name, "-Llib", "libown.a")).rc, 47, "other inputs count first")
    t.refused(t.cc_link("p", by_name), "NPKLD-CLI-005", "chain")
    t.refused(t.cc_link("p", by_name, "-Llib", "-Wl,--no-dependent-libraries"), "NPKLD-SYM-002", "chain")
    # Like other libraries, one that isn't used is only needed if it isn't --as-needed.
    t.link("lib/libshared.so", t.obj("s.c", "int s(void){ return 0; }", "-fPIC"), "-shared", "-Wl,-soname,libshared.so")
    main = t.obj("m.c", asks_for("shared") + "int main(void){ return 0; }")
    for args, there in (["--no-as-needed"], True), (["--as-needed"], False):
        needed = t.elf(t.link("p", main, "-Llib", "-Wl," + args[0])).dynamic_strings(DT_NEEDED)
        expect("libshared.so" in needed, there, f"DT_NEEDED with {args}")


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


@case
def thin_archives_that_were_rearranged(t):
    """When GNU ar moves a member of a thin archive, it writes its name in an odd way if it has 15 letters."""
    names = [t.obj(f"kernel/{name}.c", f"int {name}(void) {{ return 1; }}") for name in ("other_one", "sysctl", "signal")]
    main = t.obj("m.c", "int other_one(void), sysctl(void), signal(void); int _start(void) { return other_one() + sysctl() + signal(); }", "-w")
    for flags in ("rcDPT", "rcDPST"):
        t.must(["rm", "-f", "k.a"])
        t.ar("k.a", *names, flags=flags)
        t.must(["ar", "mPiT", names[0], "k.a", names[2]])
        expect_in("/0             /", (t.dir / "k.a").read_text("latin-1"), "archive")
        for args in ([main, "k.a"], [main, "--whole-archive", "k.a"]):
            expect({"other_one", "sysctl", "signal"} - set(t.elf(t.ld("p", *args)).sym_names()), set(), f"functions that are missing with {args}")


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


@case(differs={"bfd": "always does so"})
def members_with_a_value_for_a_common_symbol(t):
    """--fortran-common: a common symbol takes the member of an archive that has a value for it."""
    t.ar("libvalue.a", t.obj("v.c", "int shared = 7;"))
    t.ar("libnone.a", t.obj("n.c", "int shared; int unused(void){ return 1; }", "-fcommon"))
    main = t.obj("m.c", "int shared; int main(void){ return shared; }", "-fcommon")
    for args, value in ([], 0), (["-Wl,--fortran-common"], 7), (["-Wl,--fortran-common,--no-fortran-common"], 0):
        elf = t.elf(t.link("p", main, "libnone.a", "libvalue.a", *args))
        expect((t.run("p").rc, "unused" in elf.sym_names()), (value, False), f"exit code, and a member without a value {args}")


@case(differs=NONE)
def common_symbols_that_the_program_has(t):
    """--no-define-common, and INHIBIT_COMMON_ALLOCATION in a script: the common symbols of a library aren't its own."""
    a = t.obj("a.c", "int shared; int get(void){ return shared; }", "-fPIC", "-fcommon")
    main = t.obj("m.c", "int get(void); int shared = 6; int main(void){ return get(); }", "-fPIE")
    t.file("s.ld", "INHIBIT_COMMON_ALLOCATION\nSECTIONS { . = SIZEOF_HEADERS; .text : { *(.text) } . = ALIGN(4096);\n"
                   ".data : { *(.data) } .dynamic : { *(.dynamic) } .got : { *(.got*) } .bss : { *(.bss) *(COMMON) } }")
    for args, there in (["--no-define-common"], False), (["-T", "s.ld"], False), ([], True):
        sym = t.elf(t.ld("lib.so", "-shared", a, *args)).dynsym("shared")
        expect(sym["shndx"] != SHN_UNDEF, there, f"a place in the library with {args}")
        expect((sym["type"], sym["bind"]), (STT_OBJECT, STB_GLOBAL), f"the symbol with {args}")
        expect(t.run(t.link("p", main, "lib.so", "-pie")).rc, 6, f"exit code with {args}")
    t.refused(t.ld_try("-o", "p", a, "-e", "get", "--no-define-common"), "NPKLD-CLI-007", "--no-define-common")


@case(differs={"lld": "takes every section for itself, even .text, and knows no patterns"})
def sections_of_one_name_stay_apart(t):
    """--unique doesn't join the sections of unusual names, --unique=PATTERN those that fit the pattern."""
    parts = ('.section own,"a"\n .byte 1\n .section other,"aw"\n .byte 1\n .data\n .byte 1\n'
             ' .section .rodata.a,"a"\n .byte 1\n')
    a = t.obj("a.s", RET + parts + ".text\n .quad __start_own, __stop_own\n")
    b = t.obj("b.s", "nop\n" + parts)
    names = "own", "other", ".data", ".text"
    for args, counts in (([], (1, 1, 1, 1)), (["--unique"], (2, 2, 1, 1)), (["--unique=o?n"], (2, 1, 1, 1)),
                         (["--unique=.data"], (1, 1, 2, 1)), (["--unique=own", "--unique=.text"], (2, 1, 1, 2))):
        for more in [], ["-r"]:
            found = t.elf(t.ld("p", a, b, *args, *more)).section_names()
            expect(tuple(found.count(name) for name in names), counts, f"sections {names} with {args + more}")
    # The symbols for a section can only be about one of them: the first.
    elf = t.elf(t.ld("p", a, b, "--unique"))
    expect(elf.sym("__stop_own")["value"] - elf.sym("__start_own")["value"], 1, "length of `own`")


@case(differs={"bfd": "has no such option"})
def any_section_can_be_compressed(t):
    """--compress-sections=PATTERN=HOW: whatever isn't loaded. The last pattern that fits counts."""
    a = t.obj("a.s", RET + '.section notes,""\n .fill 4000,1,65\n .section .debug_x,""\n .fill 4000,1,66\n'
                           '.section loaded,"a"\n .fill 4000,1,67\n')
    names = "notes", ".debug_x"
    for args, kinds in (([], (0, 0)), (["notes=zlib"], (1, 0)), (["notes=zlib:9", ".debug*=zstd:3"], (1, 2)),
                        (["n*=zstd", "notes=none"], (0, 0)), (["n*=zstd", "*es=zlib"], (1, 0)), (["loaded=none"], (0, 0))):
        elf = t.elf(t.ld("p", a, *[f"--compress-sections={arg}" for arg in args]))
        expect(tuple(struct.unpack_from("<I", elf.content(name))[0] if elf.section(name)["sh_flags"] & SHF_COMPRESSED else 0
                     for name in names), kinds, f"how {names} are compressed with {args}")
        if kinds[0] == 1:
            size, = struct.unpack_from("<Q", elf.content("notes"), 8)
            expect((size, zlib.decompress(elf.content("notes")[24:])), (4000, b"A" * 4000), f"the contents with {args}")
    elf = t.elf(t.ld("p", a, "--compress-debug-sections=zlib", "--compress-sections=.debug*=none"))
    expect(elf.section(".debug_x")["sh_flags"] & SHF_COMPRESSED, 0, "a debug section that a pattern names")
    for arg, code in ("loaded=zlib", "NPKLD-CLI-007"), ("notes", "NPKLD-CLI-001"), ("notes=lzma", "NPKLD-CLI-002"):
        t.refused(t.ld_try("-o", "p", a, "--compress-sections=" + arg), code, arg.split("=")[0])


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


@case(differs={"lld": "knows no such keyword"})
def addresses_that_the_loader_adds_to(t):
    """-z report-relative-reloc lists the words that depend on where the image is loaded."""
    a = t.obj("a.s", ".globl _start\n_start: ret\n.data\nhere: .quad here + 8\n .quad _start\n"
                     ".globl seen\nseen: .quad seen\n .quad 5\n")
    for args, count in (["-pie"], 3), (["-shared", "-Bsymbolic"], 3), ([], 0):
        r = t.ld_try("-o", "p", a, "-z", "report-relative-reloc", *args)
        expect(r.rc, 0, f"exit code with {args}")
        found = re.findall(r"R_X86_64_RELATIVE \(offset: (\w+), info: 0x0*8, addend: (\w+)\) against '(\S+)' "
                           r"for section '(\S+)' in (\S+)", r.out + r.err)
        expect([(name, section, file) for _, _, name, section, file in found],
               [(name, ".data", "a.o") for name in (".data", "_start", "seen")][:count], f"what is listed with {args}")
        expect([(int(offset, 16), int(addend, 16)) for offset, addend, *_ in found],
               [(offset, addend) for offset, _, _, addend in t.elf("p").relocs(".rela.dyn")], f"where with {args}")


@case(differs={"lld": "has no such option"})
def sections_that_move_to_be_aligned(t):
    """--warn-section-align: a warning for each section that can't begin where the script says."""
    a = t.obj("a.s", RET + ".data\n .p2align 3\n .quad 1\n")
    for address, moves in ("ALIGN(4096)", False), ("ALIGN(4096) + 4", True):
        t.file("s.ld", f"SECTIONS {{ . = 0x401000; .text : {{ *(.text) }} . = {address}; .data : {{ *(.data) }} }}")
        r = t.ld_try("-o", "p", a, "-T", "s.ld", "--warn-section-align")
        expect((r.rc, ".data" in r.err, ".text" in r.err), (0, moves, False), f"exit code and warnings with {address}")
        if t.npkld:
            expect(r.err.count(".data from"), int(moves), "how often it says so")
        expect(t.ld_try("-o", "p", a, "-T", "s.ld").err, "", "without the option")
    t.refused(t.ld_try("-o", "p", a, "-T", "s.ld", "--warn-section-align", "--fatal-warnings"), "NPKLD-SCR-023", ".data")


@case
def outputs_in_spite_of_errors(t):
    """--noinhibit-exec writes the output all the same if there may be some use in it. The errors are only warnings then."""
    exits = " mov $60, %eax\n xor %edi, %edi\n syscall\n"
    main = t.obj("m.c", "extern int missing(void); int d = 1; int main(int n, char **v){ return n > 5 ? missing() : 2 + d; }")
    whole = t.obj("w.c", "int d = 1; int main(void){ return 2 + d; }")
    twice = t.obj("d.c", "int d = 2;")
    far = t.obj("f.s", ".globl _start, far\n_start: movl $far, %eax\n" + exits)
    dropped = t.obj("g.s", ".globl _start\n_start:" + exits + '.data\n .quad .Lx\n .section .gone,"a"\n.Lx: .byte 1\n')
    t.file("drop.ld", "SECTIONS { . = 0x401000; .text : { *(.text) } . = 0x402000; .data : { *(.data) } /DISCARD/ : { *(.gone) } }")
    t.file("assert.ld", "SECTIONS { . = 0x401000; .text : { *(.text) } ASSERT(0, \"never true\") }")
    lazy = ["-Wl,-z,lazy"][:t.linker == "lld"]  # otherwise the loader looks for the function, and gives up
    for args, value, code, what in (
            ((whole, twice), 3, "NPKLD-SYM-001", "d"), ((main, *lazy), 3, "NPKLD-SYM-002", "missing"),
            ((far, "--defsym=far=0x1234567890"), 0, "NPKLD-REL-004", "far"),
            ((dropped, "-T", "drop.ld"), 0, "NPKLD-REL-009", ".gone"),
            ((far, "--defsym=far=1", "-T", "assert.ld"), 0, "NPKLD-SCR-009", "never true")):
        def link(*options):
            if value:
                return t.cc_link("p", *args, *["-Wl," + option for option in options])
            return t.ld_try("-o", "p", *args, *options)

        t.refused(link(), code, what)
        expect((t.dir / "p").exists(), False, f"an output without the option for {what}")
        if t.npkld:
            t.refused(link("--noinhibit-exec", "--fatal-warnings"), code, what)
            expect((t.dir / "p").exists(), False, f"an output with --fatal-warnings for {what}")
        r = link("--noinhibit-exec")
        expect(r.rc, 0, f"exit code of the link for {what} ({r.err})")
        expect_in(what, r.err, "what is wrong")
        if t.npkld:
            expect_in(code + " [Warning]", r.err, "what is wrong")
        expect(t.run("p").rc, value, f"exit code of the program for {what}")
        (t.dir / "p").unlink()
    # Without all inputs there is nothing to write.
    t.refused(t.ld_try("-o", "p", far, "--noinhibit-exec", "-lnowhere"), "NPKLD-CLI-005", "nowhere")
    expect((t.dir / "p").exists(), False, "an output without all inputs")


@case(differs={"bfd": "has no such option"})
def everything_to_do_a_link_again(t):
    """--reproduce packs the arguments and all files that were read, so that someone else can do the same link."""
    here = t.dir / "a place"
    here.mkdir()
    t.obj("a place/m.c", "int one(void), two(void), three(void); int main(void){ return one() * two() * three(); }")
    t.ar("lib/libone.a", t.obj("one.c", "int one(void){ return 2; }"))
    t.obj("lib/two.c", "int two(void){ return 3; }")
    t.obj("three.c", "int three(void){ return 7; }")
    t.file("lib/libboth.so", f"INPUT({t.dir}/lib/two.o)")
    t.file("a place/list", "../three.o -Map=out/map\n")
    (here / "out").mkdir()
    r = subprocess.run(["gcc", "-B", t.dir / ".tools", "-o", "out/p", "m.o", "-L../lib", "-lone", "-lboth", "-Wl,@list",
                        "-Wl,--reproduce=../case.tar"], cwd=here, capture_output=True, text=True)
    expect(r.returncode, 0, r.stderr)
    first, written = (here / "out/p").read_bytes(), (here / "out/map").read_bytes()
    for name in "a place", "lib":  # it has to do without the files themselves
        shutil.rmtree(t.dir / name)
    with tarfile.open(t.dir / "case.tar") as tar:
        tar.extractall(t.dir, filter="data")
    top = t.dir / "case"
    if t.npkld:
        lines = [line.strip() for line in (top / "version.txt").read_text().splitlines() if line.startswith("    ")]
        expect(len(lines), 2, "lines to type")
        t.must(["sh", "-c", f"cd case; {lines[0]} && {lines[1].replace('npkld', str(t.ld_path), 1)}"])
        expect((top / str(here).lstrip("/") / "out/map").read_bytes(), written, "the map")
        again = top / str(here).lstrip("/") / "out/p"
    else:
        t.must(["sh", "-c", f"cd case; {t.ld_path} @response.txt -o p"])
        again = top / "p"
    expect(again.read_bytes(), first, "the program")
    # One can tell what is wrong with a link that fails.
    far = t.obj("f.s", "call nowhere")
    t.refused(t.ld_try("-o", "p", far, "--reproduce=bad.tar"), "NPKLD-SYM-002", "nowhere")
    with tarfile.open(t.dir / "bad.tar") as tar:
        expect([name for name in tar.getnames() if name.endswith("/f.o")] != [], True, "the input of a link that fails")
    if t.npkld:
        for file in "/nowhere/x.tar", "/dev/full":
            r = t.refused(t.ld_try("-o", "p", t.obj("s.s", RET), "--reproduce=" + file), "NPKLD-OUT-001", file)
            expect(r.rc, 2, f"exit code with {file}")


@case(differs={"bfd": "has no such option"})
def absolute_names_from_somewhere_else(t):
    """--chroot=DIR: files with absolute names are looked up below DIR."""
    t.file("root/some/where/a.o", (t.dir / t.obj("a.s", RET)).read_bytes())
    t.file("root/some/s.ld", "INPUT(/some/where/a.o)")
    for file in "/some/where/a.o", "/some/s.ld":
        t.refused(t.ld_try("-o", "p", file), "NPKLD-CLI-004", file)
        t.ld("p", "--chroot", "root", file)
    t.file("root/some/t.ld", "SECTIONS { . = 0x700000; .text : { *(.text) } }")
    t.file("root/some/names", "_start")
    if t.npkld:  # for ld.lld, directories stay where they are, and so do the scripts of -T
        t.ld("p", "--chroot", "root", "-L/some/where", "-l:a.o")
        elf = t.elf(t.ld("p", "--chroot", "root", "-T", "/some/t.ld", "/some/where/a.o", "--retain-symbols-file=/some/names"))
        expect((elf.section(".text")["sh_addr"], elf.sym_names()), (0x700000, ["_start"]), "what the files say")


@case(differs={"bfd": "has no such option"})
def names_of_all_lengths_in_an_archive(t):
    """--reproduce: a name of more than 100 bytes stands in two parts or in a record of its own. All come back."""
    before = len(f"case{t.dir}/")
    any_of_them = (t.dir / t.obj("b.s", 'nop\n.ascii "which"')).read_bytes()
    files = {}
    for length in range(max(150, before + 1), 160):
        for rest in range(98, 104):
            path = f"{'d' * (length - before)}/{'f' * (rest - 2)}.o"
            files[path] = any_of_them.replace(b"which", f"{len(files):5}".encode())
            t.file(path, files[path])
    t.ld("p", t.obj("a.s", RET), *files, "--reproduce=case.tar")
    with tarfile.open(t.dir / "case.tar") as tar:
        found = {name.removeprefix(f"case{t.dir}/"): tar.extractfile(name).read() for name in tar.getnames() if name.endswith("ff.o")}
    expect(list(found), list(files), "names in the archive")
    expect(found, files, "files in the archive")


@case
def nothing_is_said_twice(t):
    """A link that has to begin anew, because a script puts something far away, doesn't repeat what it has said."""
    t.ar("libx.a", t.obj("f.s", ".globl f\nf: ret\n"))
    a = t.obj("a.s", ".globl _start, one, two\n_start: mov far@GOTPCREL(%rip), %rax\n call f\n"
                     ".section .text.one,\"ax\"\none: nop\nret\n.section .text.two,\"ax\"\ntwo: nop\nret\n"
                     ".section .far,\"aw\"\n.globl far\nfar: .quad _start\n")
    t.file("s.ld", "SECTIONS { . = 0x10000; .text : { *(.text*) } .got : { *(.got) } . = 0x200000000; .far : { *(.far) } }")
    t.file("calls.txt", "nobody one 1\n_start one 2\n")
    more = [] if t.linker == "bfd" else ["--why-extract=-", "--print-archive-stats=-", "--icf=all", "--print-icf-sections",
                                         "--print-gc-sections", "--gc-sections", "-u", "one", "-u", "two",
                                         "--call-graph-ordering-file=calls.txt", "--print-symbol-order=-", "--call-graph-profile-sort=hfsort"]
    if t.linker != "bfd":
        more += ["--keep-unique=no_one"]
    if t.linker != "lld":
        more += ["-pie", "-z", "report-relative-reloc"]
    r = t.ld_try("-v", "-t", "-y", "far", "-T", "s.ld", "-o", "p", a, "libx.a", *more)
    expect(r.rc, 0, f"exit code of the link ({r.err})")
    lines = r.out.splitlines()
    expect(sorted(line for line in set(lines) if lines.count(line) > 1), [], "lines that come twice")
    warnings = [line for line in r.err.splitlines() if "nobody" in line]
    expect(len(warnings), int(t.linker != "bfd"), "warnings about a name that isn't there")
    if t.npkld:
        expect(r.err.count("no_one"), 1, "warnings about another one")
    if t.linker != "bfd":
        expect(sum("identical" in line for line in lines), 1, "functions that were left out for another one")
    if t.linker != "lld":
        expect((r.out + r.err).count("R_X86_64_RELATIVE"), 2, "words that depend on the address")
    expect(t.elf("p").sym("far")["value"], 0x200000000, "address of far")
