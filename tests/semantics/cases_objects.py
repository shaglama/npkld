"""What -r makes: one object of many, which has to be as good as its parts."""

import struct

from cases_folding import clang
from cases_output import properties, property_note
from harness import (SHF_COMPRESSED, SHF_EXECINSTR, SHF_LINK_ORDER, SHN_ABS, SHN_COMMON, SHN_UNDEF, STB_GLOBAL,
                     STB_WEAK, case, expect, expect_in, expect_not_in)

RET = ".text\n.globl _start\n.type _start,@function\n_start: ret\n"
SHT_GROUP, SHF_MERGE, SHF_STRINGS, SHF_GROUP, SHF_RETAIN, SHF_EXCLUDE = 17, 0x10, 0x20, 0x200, 0x200000, 0x80000000
R_X86_64_64, R_X86_64_PC32, R_X86_64_PLT32, R_X86_64_TPOFF32, R_X86_64_PC64 = 1, 2, 4, 23, 24


def groups(elf):
    """(signature, flags, names of the members) of every group."""
    found = []
    syms = elf.symbols()
    for sh in elf.shdrs[1:]:
        if sh["sh_type"] == SHT_GROUP:
            flags, *members = struct.unpack(f"<{sh['sh_size'] // 4}I", elf.section_bytes(sh))
            for m in members:
                expect(bool(elf.shdrs[m]["sh_flags"] & SHF_GROUP), True, f"SHF_GROUP of {elf.shdrs[m]['name']}")
            found.append((syms[sh["sh_info"]]["name"], flags, sorted(elf.shdrs[m]["name"] for m in members)))
    return sorted(found)


# --- as good as the parts ----------------------------------------------------

@case
def joined_objects_do_what_their_parts_do(t):
    """A program doesn't depend on whether its objects are joined first, once or twice."""
    a = t.obj("a.c", """
        int printf(const char*, ...); extern int get(int), common_one; extern __thread int counted;
        extern const char *const names[]; static int calls = 3; static int zeros[5];
        static __attribute__((constructor)) void begin(void){ calls++; common_one += 5; }
        __attribute__((weak)) int chosen(void){ return 1; }
        extern int absent(void) __attribute__((weak));
        int main(void){
            counted += zeros[2];
            printf("%s %s %d %d %d %d %d\\n", names[0], names[1], get(2), calls, common_one, counted, chosen() + !absent);
            return 0; }""", "-fPIC", "-fcommon")
    b = t.obj("b.c", """
        int common_one; __thread int counted = 7; static __thread int own = 2; static int calls = 10;
        const char *const names[] = {"one", "two"}; int chosen(void){ return 20; }
        static __attribute__((noinline)) int add(int x){ return x + calls + own; }
        int (*const table[])(int) = {add, add};
        int get(int x){ return table[x & 1](x) + counted; }""", "-fPIC", "-fcommon")
    c = t.obj("c.c", """
        extern int common_one; static int resolved(void){ return 3; } static void *choose(void){ return resolved; }
        int picked(void) __attribute__((ifunc("choose")));
        static __attribute__((constructor)) void begin(void){ common_one += picked(); }""", "-fPIC", "-fcommon")
    t.link("ab.o", a, b, "-r")
    t.link("abc.o", "ab.o", c, "-r")
    for objects in ([a, b, c], ["ab.o", c], ["abc.o"]):
        for kind in (["-pie"], ["-no-pie"], ["-static"], ["-static-pie"], ["-pie", "-Wl,--gc-sections"]):
            t.prints(t.link("p", *objects, *kind), "one two 21 4 8 7 21")


@case
def exceptions_cross_joined_objects(t):
    """Unwind tables and the copies of inline functions survive, and each only once."""
    common = """
        #include <stdexcept>
        inline int counted(){ static int n = 0; return ++n; }
        template<class T> __attribute__((noinline)) void raise(T v){ if (counted() > 0) throw v; }\n"""
    a = t.obj("a.cpp", common + """
        #include <cstdio>
        int inner(int);
        int main(){
            int sum = 0;
            for (int i = 0; i < 3; i++) try { sum += inner(i); } catch (int e) { sum += e; } catch (const std::exception &e) { sum += 100; }
            try { raise(5L); } catch (long e) { sum += e; }
            std::printf("%d %d\\n", sum, counted()); }""")
    b = t.obj("b.cpp", common + """
        int inner(int x){ if (x == 1) raise(10); if (x == 2) raise(std::runtime_error("two")); return 1; }""")
    t.link("ab.o", a, b, "-r", cc="g++")
    t.link("a1.o", a, "-r", cc="g++")
    for objects in ([a, b], ["ab.o"], ["a1.o", b]):
        for kind in (["-pie"], ["-static"], ["-pie", "-Wl,--gc-sections"]):
            t.prints(t.link("p", *objects, *kind, cc="g++"), "116 4")
            expect(t.elf("p").sym_names().count("_ZZ7countedvE1n"), 1, "copies of the counter")


@case
def debugger_finds_the_lines_of_joined_objects(t):
    """The line numbers and names in debug information lead to the right functions."""
    a = t.obj("a.c", "int one(void){\n return 1; }\nint three(void);\nint main(void){\n return one() + three() - 4; }", "-g", "-gz=none")
    b = t.obj("b.c", "\n\n\nstatic int hidden(void){\n return 1; }\nint three(void){\n return hidden() + 2; }", "-g", "-gz=zlib")
    t.link("ab.o", a, b, "-r")
    elf = t.elf(t.link("p", "ab.o", "-no-pie"))
    for name, line in (("one", "a.c:1"), ("main", "a.c:4"), ("hidden", "b.c:4"), ("three", "b.c:6")):
        r = t.must(["addr2line", "-f", "-s", "-e", "p", hex(elf.sym(name)["value"])])
        expect(r.out.split(), [name, line], f"where {name} is")


# --- the file ----------------------------------------------------------------

@case
def joined_object_is_an_object(t):
    """It has the type of one and no program headers, and what drivers ask for programs changes nothing."""
    a = t.obj("a.c", "extern int x; int f(int y){ return x + y; } int z; const char *s = \"s\";")
    b = t.obj("b.c", "int x = 5; static int g(void){ return 2; } int (*h)(void) = g;")
    elf = t.elf(t.ld("j.o", a, b, "-r"))
    expect((elf.e_type, elf.e_phoff, elf.e_phnum, elf.e_entry), (1, 0, 0, 0), "header")
    for name in (".got", ".dynamic", ".dynsym", ".interp", ".eh_frame_hdr", ".hash"):
        expect_not_in(name, elf.section_names(), "sections")
    expect({sh["sh_addr"] for sh in elf.shdrs}, {0}, "addresses")
    t.ld("k.o", a, b, "-r", "-e", "f", "--eh-frame-hdr", "--hash-style=both", "-z", "now", "-z", "relro",
         "-dynamic-linker", "/lib64/ld.so", "--no-undefined", "--as-needed")
    expect((t.dir / "k.o").read_bytes() == (t.dir / "j.o").read_bytes(), True, "the same file with a driver's options")
    for option in ("--relocatable", *(("-i", "-Ur") if t.linker != "lld" else ())):
        t.ld("k.o", a, b, option)
        expect((t.dir / "k.o").read_bytes() == (t.dir / "j.o").read_bytes(), True, f"the same file with {option}")


@case
def relocations_move_with_their_sections(t):
    """A reference to a place in a section gets the way there added; one to a symbol stays as it is."""
    a = t.obj("a.s", ".globl f\nf: call g\n lea here(%rip), %rax\n ret\n.data\n.quad 1\nhere: .quad f, here + 2\n")
    b = t.obj("b.s", ".globl g\ng: lea there(%rip), %rax\n ret\n.data\n.quad 2, 3\nthere: .quad g - ., there, other\n")
    elf = t.elf(t.ld("j.o", a, b, "-r"))
    g, there = elf.sym("g")["value"], 24 + 16
    expect(elf.relocs(".rela.text"), [(1, R_X86_64_PLT32, "g", -4), (8, R_X86_64_PC32, ".data", 8 - 4),
                                      (g + 3, R_X86_64_PC32, ".data", there - 4)], ".rela.text")
    expect(elf.relocs(".rela.data"), [(8, R_X86_64_64, "f", 0), (16, R_X86_64_64, ".data", 10), (there, R_X86_64_PC64, "g", 0),
                                      (there + 8, R_X86_64_64, ".data", there), (there + 16, R_X86_64_64, "other", 0)],
           ".rela.data")
    expect(elf.section(".rela.data")["sh_info"], elf.section(".data")["idx"], "what .rela.data is about")
    expect(elf.sym("other")["shndx"], SHN_UNDEF, "other")


# --- groups ------------------------------------------------------------------

SHARED = """.globl {own}\n{own}: call shared\n ret
.section .text.shared,"axG",@progbits,shared,comdat\n.weak shared\nshared: call helper\n ret
.section .rodata.shared,"aG",@progbits,shared,comdat\n.quad shared\n"""


@case
def groups_stay_groups(t):
    """Of two groups of one name one stays, and as a group: another object may bring it again."""
    a, b, c = (t.obj(f"{own}.s", SHARED.format(own=own)) for own in "abc")
    main = t.obj("main.s", RET + "call a\ncall b\ncall c\n.globl helper\nhelper: ret\n")
    elf = t.elf(t.ld("j.o", a, b, "-r"))
    members = [".rela.rodata.shared", ".rela.text.shared", ".rodata.shared", ".text.shared"]
    expect(groups(elf), [("shared", 1, members)], "groups")
    expect(elf.shdrs[1]["sh_type"], SHT_GROUP, "the first section, as the list has to stand before the members")
    for objects in (["j.o", c], [c, "j.o"], ["j.o", "j2.o"]):
        t.ld("j2.o", c, "-r")
        out = t.elf(t.ld("p", main, *objects))
        expect(out.sym_names().count("shared"), 1, "copies")
        expect(len(out.content(".rodata")), 8, "size of .rodata")
        expect(struct.unpack("<Q", out.content(".rodata"))[0], out.sym("shared")["value"], "what the kept copy refers to")


@case(differs={"lld": "leaves the record there, without a function", "bfd": "leaves a relocation of no type there"})
def dropped_copies_leave_nothing_behind(t):
    """The unwind record of a function goes with it, and debug information says that it isn't there."""
    source = (".globl {0}\n{0}: .cfi_startproc\nret\n.cfi_endproc\n"
              '.section .text.both,"axG",@progbits,both,comdat\n.weak both\nboth: .cfi_startproc\nret\n.cfi_endproc\n'
              '.section .debug_info,""\n.quad both, {0}\n')
    a, b = t.obj("a.s", source.format("a")), t.obj("b.s", source.format("b"))
    elf = t.elf(t.ld("j.o", a, b, "-r"))
    expect(len(elf.relocs(".rela.eh_frame")), 3, "functions with a record")
    expect([(at, name) for at, _, name, _ in elf.relocs(".rela.debug_info")],
           [(0, "both"), (8, "a"), (16, "both"), (24, "b")], "what debug information refers to")
    t.ld("p", t.obj("s.s", RET), "j.o", "--eh-frame-hdr")
    expect(struct.unpack_from("<I", t.elf("p").content(".eh_frame_hdr"), 8)[0], 3, "entries of the search table")


@case
def joined_debug_sections_are_compressed(t):
    """With -r too. What the relocations refer to is a place in what the section unpacks to."""
    source = ("template <typename T> struct box { T a, b; T sum() const { return a + b; } };\n"
              "int {0}(int x) {{ box<int> i{{x, 1}}; box<long> l{{x, 2}}; return i.sum() + l.sum(); }}\n")
    a, b = (t.obj(f"{n}.cc", source.replace("{0}", n).replace("{{", "{").replace("}}", "}"), "-g") for n in "ab")
    main = t.obj("m.cc", "int a(int); int b(int); int main() { return a(1) + b(2) != 12; }", "-g")
    plain = t.elf(t.ld("plain.o", a, b, "-r"))
    names = [name for name in plain.section_names() if name.startswith(".debug_")]
    program = t.elf(t.link("p", main, "plain.o", cc="g++"))
    for form in ("zlib", "zstd"):
        packed = t.elf(t.ld("packed.o", a, b, "-r", f"--compress-debug-sections={form}"))
        expect(bool(packed.section(".debug_info")["sh_flags"] & SHF_COMPRESSED), True, f"compressed with {form}")
        expect(packed.relocs(".rela.debug_info"), plain.relocs(".rela.debug_info"), f"relocations with {form}")
        again = t.unpacked("packed.o")
        for name in names:
            expect(again.content(name) == plain.content(name), True, f"{name} from {form}")
        linked = t.elf(t.link("q", main, "packed.o", cc="g++"))
        expect(t.run("q").rc, 0, "exit code")
        for name in names:
            expect(linked.content(name) == program.content(name), True, f"{name} of the program, from {form}")


@case
def groups_can_be_dissolved(t):
    """With --force-group-allocation their members are ordinary sections."""
    a, b = (t.obj(f"{own}.s", SHARED.format(own=own)) for own in "ab")
    elf = t.elf(t.ld("j.o", a, b, "-r", "--force-group-allocation"))
    expect(groups(elf), [], "groups")
    expect([sh["name"] for sh in elf.shdrs if sh["sh_flags"] & SHF_GROUP], [], "members")
    expect(len(elf.content(".rodata.shared")), 8, "copies")


# --- sections ----------------------------------------------------------------

@case
def sections_of_other_names_stay_apart(t):
    """Only sections of the same name are joined, so that --gc-sections has as much to choose from later."""
    source = ('.section .text.{0},"ax"\n.globl {0}\n{0}: ret\n.section .data.rel.ro,"aw"\n.quad {0}\n'
              '.section .init_array.{1},"aw",@init_array\n.quad {0}\n.section .bss.{0},"aw",@nobits\n.zero 8\n')
    a, b = t.obj("a.s", source.format("a", "00200")), t.obj("b.s", source.format("b", "00100"))
    elf = t.elf(t.ld("j.o", a, b, "-r"))
    found = [n for n in elf.section_names() if n.startswith((".text.", ".data.", ".init_array", ".bss."))]
    expect(sorted(found), [".bss.a", ".bss.b", ".data.rel.ro", ".init_array.00100", ".init_array.00200", ".text.a", ".text.b"],
           "sections")
    expect(elf.section(".data.rel.ro")["sh_size"], 16, "size of the joined one")
    out = t.elf(t.ld("p", t.obj("s.s", RET), "j.o"))
    expect(struct.unpack("<2Q", out.content(".init_array")), (out.sym("b")["value"], out.sym("a")["value"]), "order by priority")


@case(differs={"lld": "joins what is to be kept with the rest"})
def sections_of_other_kinds_stay_apart(t):
    """What has to be kept, and what programs don't get, isn't joined with others of its name."""
    a = t.obj("a.s", '.section keep,"aw"\n.quad 1\n.section keep,"awR"\n.quad 2\n.section note,"e"\n.quad 3\n')
    b = t.obj("b.s", '.section keep,"aw"\n.quad 4\n.section keep,"awR"\n.quad 5\n.section note,"e"\n.quad 6\n')
    elf = t.elf(t.ld("j.o", a, b, "-r"))
    found = {(sh["name"], sh["sh_flags"] & (SHF_RETAIN | SHF_EXCLUDE)): struct.unpack("<2Q", elf.section_bytes(sh))
             for sh in elf.shdrs if sh["name"] in ("keep", "note")}
    expect(found, {("keep", 0): (1, 4), ("keep", SHF_RETAIN): (2, 5), ("note", SHF_EXCLUDE): (3, 6)}, "sections")
    out = t.elf(t.ld("p", t.obj("s.s", RET), "j.o", "--gc-sections"))
    expect(struct.unpack("<2Q", out.content("keep")), (2, 5), "what --gc-sections keeps")
    expect_not_in("note", out.section_names(), "sections of the program")


@case
def descriptions_stay_with_what_they_describe(t):
    """Two sections with SHF_LINK_ORDER are joined only if they describe parts of one section."""
    about = '.section about,"ao",@progbits,{0}\n.quad {1}\n'
    a = t.obj("a.s", '.section .text.a,"ax"\nret\n' + about.format(".text.a", 1) + ".text\nret\n" + about.format(".text", 2))
    b = t.obj("b.s", '.section .text.b,"ax"\nret\n' + about.format(".text.b", 3) + ".text\nret\n" + about.format(".text", 4))
    elf = t.elf(t.ld("j.o", a, b, "-r"))
    found = {elf.shdrs[sh["sh_link"]]["name"]: elf.section_bytes(sh)[::8] for sh in elf.shdrs if sh["name"] == "about"}
    expect(all(sh["sh_flags"] & SHF_LINK_ORDER for sh in elf.shdrs if sh["name"] == "about"), True, "SHF_LINK_ORDER")
    expect(found, {".text.a": b"\1", ".text.b": b"\3", ".text": b"\2\4"}, "what they describe")


@case
def strings_of_a_joined_object(t):
    """Mergeable sections can still be merged, and every reference finds its string."""
    a = t.obj("a.c", 'const char *a1 = "both", *a2 = "only a", *a3 = "th";', "-O1")
    b = t.obj("b.c", 'const char *b1 = "only b", *b2 = "both"; const char *b3(void){ return "both"; }', "-O1")
    elf = t.elf(t.ld("j.o", a, b, "-r"))
    section = elf.section(".rodata.str1.1")
    expect((section["sh_flags"] & (SHF_MERGE | SHF_STRINGS), section["sh_entsize"]), (SHF_MERGE | SHF_STRINGS, 1), "flags and size")
    strings = elf.section_bytes(section)
    found = {strings[add:strings.index(b"\0", add)] for _, _, name, add in elf.relocs(".rela.data.rel.local") + elf.relocs(".rela.data")
             if name == ".rodata.str1.1"}
    expect(found, {b"both", b"only a", b"only b", b"th"}, "what the pointers lead to")
    out = t.elf(t.ld("p", t.obj("s.s", RET), "j.o"))
    expect(out.content(".rodata").count(b"both"), 1, "copies in the program")


@case
def object_with_very_many_sections(t):
    """From 65,280 sections on their number and those of the symbols stand elsewhere in the file."""
    functions = ('.macro function\n.section .text.f\\@,"ax"\n.globl f\\@\nf\\@: mov $\\@, %eax\nret\n.endm\n'
                 ".rept 33000\nfunction\n.endr\n")
    a = t.obj("a.s", functions)
    b = t.obj("b.s", functions.replace("f\\@", "g\\@"))
    main = t.obj("main.s", RET.replace("ret", "call f32999\npush %rax\ncall g32999\npop %rdi\nadd %eax, %edi\n"
                                       "sub $65990, %edi\nmov $60, %eax\nsyscall"))
    t.ld("j.o", main, a, b, "-r")
    header = t.must(["readelf", "-hW", "j.o"]).out
    expect_in("Number of section headers:         0 (660", header, "header")
    expect(t.run(t.ld("p", "j.o")).rc, 8, "exit code: 2 * 32999 - 65990")


@case
def unused_sections_of_a_joined_object(t):
    """--gc-sections has nothing to start from by itself, so -r needs a name to keep."""
    a = t.obj("a.s", ".globl f\n.section .text.f,\"ax\"\nf: call g\n.section .text.g,\"ax\"\ng: ret\n"
                     ".section .text.idle,\"ax\"\n.globl idle\nidle: call absent\n")
    for root in (["-e", "f"], ["-u", "f"], ["--require-defined=f"])[:2 if t.linker == "lld" else 3]:
        elf = t.elf(t.ld("j.o", a, "-r", "--gc-sections", *root))
        names = [n for n in elf.section_names() if n.startswith(".text.")]
        expect(names, [".text.f", ".text.g"], f"sections with {root}")
        expect_not_in("idle", elf.sym_names(), "symbols")
    for text, kept in (("ENTRY(f)", [".text.f", ".text.g"]), ("EXTERN(idle)", [".text.idle"])):
        t.file("root.ld", text + "\nSECTIONS { }")
        names = t.elf(t.ld("j.o", a, "-r", "--gc-sections", "-T", "root.ld")).section_names()
        expect([n for n in names if n.startswith(".text.")], kept, f"sections with {text} in a script")


# --- symbols -----------------------------------------------------------------

@case
def common_symbols_stay_common(t):
    """The largest size and alignment count, and only the last link gives them a place."""
    a = t.obj("a.s", ".comm one, 4, 4\n.comm two, 4, 16\n.globl f\nf: mov one(%rip), %eax\n")
    b = t.obj("b.s", ".comm one, 24, 8\n.data\n.globl two\ntwo: .long 7\n")
    elf = t.elf(t.ld("j.o", a, b, "-r"))
    one = elf.sym("one")
    expect((one["shndx"], one["value"], one["size"]), (SHN_COMMON, 8, 24), "one (section, alignment, size)")
    expect(elf.home("two"), ".data", "two")


@case(differs={"lld": "has no such option"})
def common_symbols_get_their_place_on_demand(t):
    """-d, -dc and -dp let -r give them their place."""
    a = t.obj("a.s", ".comm one, 24, 8\n.globl f\nf: mov one(%rip), %eax\n")
    for option in ("-d", "-dc", "-dp"):
        elf = t.elf(t.ld("j.o", a, "-r", option))
        expect((elf.home("one"), elf.sym("one")["size"], elf.section(".bss")["sh_size"]), (".bss", 24, 24), option)


@case
def undefined_names_are_no_error(t):
    """What is missing may come from the objects of the last link. -u and --require-defined ask for more."""
    a = t.obj("a.s", ".globl f\nf: call strong\n call faint\n.weak faint\n")
    lib = t.ar("lib.a", t.obj("b.s", ".globl more\nmore: ret"), t.obj("c.s", ".globl never\nnever: ret"))
    elf = t.elf(t.ld("j.o", a, "-r", "-u", "more", lib))
    for name, bind in (("strong", STB_GLOBAL), ("faint", STB_WEAK)):
        expect((elf.sym(name)["shndx"], elf.sym(name)["bind"]), (SHN_UNDEF, bind), name)
    expect_in("more", elf.sym_names(), "what -u takes from the archive")
    expect_not_in("never", elf.sym_names(), "the rest of the archive")
    t.refused(t.ld_try("-r", "-o", "k.o", a, "--require-defined=strong"), "NPKLD-SYM-008", "strong")
    t.refused(t.ld_try("-r", "-o", "k.o", a, t.obj("d.s", ".globl f\nf: ret")), "NPKLD-SYM-001", "f")


STRIPPED = """.globl f\nf: movl needed@tpoff, %eax\n ret\nidle: ret\n.Lquiet: ret
.section .tdata,"awT"\n.long 1\nneeded: .long 2\n.section .debug_info,""\n.quad f\n"""


@case
def dropping_symbols_of_a_joined_object(t):
    """-x and -X leave what relocations refer to, and all global names."""
    check_dropped_symbols(t, ("-x", False, True), ("-X", True, True))


@case(differs={"lld": "keeps the local names, and with -S the debug information"})
def stripping_a_joined_object(t):
    """Without its global names nothing could be linked to it, so -s leaves these."""
    check_dropped_symbols(t, ("-s", False, False), ("-S", True, False))


def check_dropped_symbols(t, *options):
    a = t.obj("a.s", STRIPPED, "-Wa,-L")
    whole = t.elf(t.ld("j.o", a, "-r")).sym_names()
    for name in ("f", "needed", "idle"):
        expect_in(name, whole, "all names")
    for option, idle, debug in options:
        elf = t.elf(t.ld("k.o", a, "-r", option))
        names = elf.sym_names()
        expect(("f" in names, "needed" in names, "idle" in names), (True, True, idle), f"names with {option}")
        expect(".Lquiet" in names, option == "-S", f"names of the assembler with {option}")
        expect(".debug_info" in elf.section_names(), debug, f"debug information with {option}")
        expect(elf.relocs(".rela.text")[0][1:], (R_X86_64_TPOFF32, "needed", 0), f"relocation with {option}")
        t.ld("p", "k.o", "-e", "f")


@case
def versions_of_a_joined_object(t):
    """The version of a symbol stays a part of its name until the last link."""
    t.file("g.map", "G1 { global: g; }; G2 { global: g; local: *; };")
    g = t.obj("g.s", ".globl one, two\n.symver one, g@G1\n.symver two, g@@G2\none: ret\ntwo: ret\n")
    t.ld("libg.so", g, "-shared", "--version-script=g.map", "-soname", "libg.so")
    a = t.obj("a.s", ".globl old, new, user\n.symver old, f@V1\n.symver new, f@@V2\nold: ret\nnew: ret\n"
                     ".symver other, g@G1\nuser: call other@plt\n ret\n")
    t.file("v.map", "V1 { global: user; f; local: *; }; V2 { } V1;")
    t.ld("j.o", a, "-r")
    for objects in ([a], ["j.o"]):
        t.ld("lib.so", *objects, "-shared", "--version-script=v.map", "libg.so")
        expect(t.versioned_names("lib.so"), {"f@V1", "f@@V2", "user@@V1", "g@G1"}, "names")


VERSIONED_FUNCTION = """
    .globl impl
    .type impl, @function
    .symver impl, f@@V1
    impl: mov $42,%eax; ret
"""
VERSIONED_CALL = """
    .globl _start
    .symver wanted, f@V1
    _start: call wanted@PLT; mov %eax,%edi; mov $60,%eax; syscall
"""


@case(differs={"lld": "doesn't bind f@V1 to f@@V1 in another object"})
def explicit_reference_to_default_version(t):
    """An explicit reference to the default version binds to its definition in an object or archive."""
    a = t.obj("a.s", VERSIONED_FUNCTION)
    b = t.obj("b.s", VERSIONED_CALL)
    lib = t.ar("lib.a", a)
    for inputs in ([a, b], [b, a], [b, lib], [a, b, lib]):
        expect(t.run(t.ld("p", *inputs, "--gc-sections")).rc, 42, str(inputs))
    part = t.elf(t.ld("part.o", "-r", b, a))
    expect_in("f@@V1", part.sym_names())
    expect_not_in("f@V1", part.sym_names())
    expect(t.run(t.ld("p", "part.o")).rc, 42)
    if t.npkld:
        for inputs in ([lib, b], ["--start-lib", a, "--end-lib", b], [b, "--start-lib", a, "--end-lib"]):
            expect(t.run(t.ld("p", *inputs)).rc, 42, str(inputs))
        expect_in("f@@V1", t.elf(t.ld("wanted.o", "-r", "--require-defined=f@V1", lib)).sym_names())
        wrong = t.obj("wrong.s", VERSIONED_CALL.replace("@V1", "@V2"))
        t.refused(t.ld_try("-o", "p", wrong, a), "NPKLD-SYM-002", "f@V2")


@case(differs={"lld": "uses two imports for f and f@V1"})
def one_import_of_default_version(t):
    """The plain and explicit names of the same library function need one dynamic symbol."""
    t.file("v.map", "V1 { global: f; local: *; };")
    lib = t.ld("libv.so", "-shared", t.obj("v.s", VERSIONED_FUNCTION), "--version-script=v.map")
    user = t.obj("b.s", VERSIONED_CALL.replace("call wanted@PLT", "call f@PLT; call wanted@PLT"))
    for inputs in ([user, lib], [lib, user]):
        elf = t.elf(t.ld("p", *inputs, "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2"))
        expect(elf.dynsym_names().count("f"), 1, str(inputs))
        expect(t.run("p").rc, 42)


@case
def distinct_versioned_imports(t):
    """A request for an older ABI must stay separate from the current default."""
    t.file("v.map", "V1 { global: f; local: *; }; V2 { global: f; } V1;")
    source = VERSIONED_FUNCTION.replace("@@V1", "@@V2") + """
        .globl old
        .type old, @function
        .symver old, f@V1
        old: mov $7,%eax; ret
    """
    lib = t.ld("libv.so", "-shared", t.obj("v.s", source), "--version-script=v.map")
    calls = "call f@PLT; mov %eax,%ebx; call wanted@PLT; add %ebx,%eax"
    user = t.obj("b.s", VERSIONED_CALL.replace("call wanted@PLT", calls))
    for inputs in ([user, "--as-needed", lib], [lib, user]):
        t.ld("p", *inputs, "--gc-sections", "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2")
        expect(t.versioned_names("p"), {"f@V1", "f@V2"}, str(inputs))
        expect(t.run("p").rc, 49)


@case
def missing_versioned_import(t):
    """A shared library cannot silently import f when its object required f@V2."""
    t.file("v.map", "V1 { global: f; local: *; };")
    lib = t.ld("libv.so", "-shared", t.obj("v.s", VERSIONED_FUNCTION), "--version-script=v.map")
    for binding in ("", ".weak wanted\n"):
        user = t.obj("b.s", binding + VERSIONED_CALL.replace("@V1", "@V2"))
        for extra in ([], [lib], ["--unresolved-symbols=ignore-all"]):
            t.refused(t.ld_try("-shared", user, *extra, "-o", "bad.so"), "NPKLD-SYM-014", "f@V2")
        if t.npkld:
            t.ld("part.o", "-r", user)
            expect_in("f@V2", t.elf("part.o").sym_names())
            t.ld("clean.so", "-shared", "--gc-sections", t.obj("dead.s", VERSIONED_CALL.replace(".globl _start", "")))
            expect_not_in("f", t.elf("clean.so").dynsym_names())


@case(differs={"bfd": "calls the second name a duplicate, except with -r"})
def two_names_for_one_place(t):
    """.symver f, f@@V1 gives the symbol a second name and leaves the first: that's no contradiction."""
    t.file("v.map", "V1 { global: *; };")
    for bind in (".weak", ".globl"):
        a = t.obj("a.s", f"{bind} f\n.globl user\n.symver f, f@@V1\nf: ret\nuser: call f@plt\n ret\n")
        t.ld("j.o", a, "-r")
        for o in (a, "j.o"):
            t.ld("p", o, "-e", "user")
            t.ld("lib.so", o, "-shared", "--version-script=v.map")
            expect(t.versioned_names("lib.so"), {"f@@V1", "user@@V1"}, f"exports with {bind} from {o}")
    other = t.obj("b.s", ".globl f\nnop\nf: ret\n")
    t.refused(t.ld_try("-o", "p", a, other, "-e", "user"), "NPKLD-SYM-001", "f")


@case
def symbols_made_for_a_joined_object(t):
    """--defsym and --wrap work as in a program, and the last link sees the result."""
    a = t.obj("a.s", ".globl f\nf: call g\n ret\n.data\n.quad 0\n.globl d\nd: .quad 1\n")
    b = t.obj("b.s", ".globl g\ng: ret\n")
    elf = t.elf(t.ld("j.o", a, b, "-r", "--defsym=alias=d", "--defsym=five=5", "--wrap=g"))
    expect((elf.home("alias"), elf.sym("alias")["value"]), (".data", 8), "alias")
    expect((elf.sym("five")["shndx"], elf.sym("five")["value"]), (SHN_ABS, 5), "five")
    expect(elf.relocs(".rela.text")[0][2], "__wrap_g", "what is called")
    expect((elf.sym("__wrap_g")["shndx"], elf.home("g")), (SHN_UNDEF, ".text"), "both names")


# --- options, scripts and notes ----------------------------------------------

@case
def script_for_a_joined_object(t):
    """A script joins, sorts and drops sections, as the Linux kernel's does for its modules."""
    export = ('.section ___ksymtab+{0},"a"\n.quad {0}\n.section .discard.{0},"aw"\n.quad {0}\n'
              '.section .text.{0},"ax"\n.globl {0}\n{0}: ret\n')
    a = t.obj("a.s", export.format("zeta") + export.format("alpha") + '.section .init.text,"ax"\n.globl start\nstart: call alpha\n')
    b = t.obj("b.s", export.format("mid"))
    t.file("module.lds", """SECTIONS {
        /DISCARD/ : { *(.discard) *(.discard.*) }
        __ksymtab 0 : ALIGN(8) { first_export = .; *(SORT(___ksymtab+*)) }
        .text 0 : { *(.text .text.[0-9a-zA-Z_]*) } }""")
    elf = t.elf(t.ld("m.ko", a, b, "-r", "-T", "module.lds"))
    names = elf.section_names()
    expect([n for n in names if n.startswith((".text", ".discard", "___k"))], [".text"], "sections")
    expect(sorted((at, name) for at, _, name, _ in elf.relocs(".rela__ksymtab")), [(0, "alpha"), (8, "mid"), (16, "zeta")], "exports")
    expect((elf.home("first_export"), elf.home("start")), ("__ksymtab", ".init.text"), "sections of symbols")
    expect({sh["sh_addr"] for sh in elf.shdrs}, {0}, "addresses")


@case(differs={"lld": "forgets what the code needs"})
def property_notes_are_joined(t):
    """Processor features are only claimed if all objects have them, needed ones if any does."""
    a = t.obj("a.s", property_note(features=3, isa=1) + "nop\n")
    b = t.obj("b.s", property_note(features=1, isa=2) + "nop\n")
    c = t.obj("c.s", "nop\n")
    expect(properties(t.elf(t.ld("j.o", a, b, "-r"))), {0xC0000002: 1, 0xC0008002: 3}, "properties of two")
    expect(properties(t.elf(t.ld("j.o", a, b, c, "-r"))), {0xC0008002: 3}, "properties of three")


@case(differs={"lld": "always writes a note that says there's no need"})
def notes_about_the_stack(t):
    """One object that needs an executable stack is enough. If none says anything, the result says nothing either."""
    note = '\n.section .note.GNU-stack,"{}",@progbits\n'
    for name, text in (("plain", note.format("")), ("needs", note.format("x")), ("silent", "")):
        t.file(f"{name}.s", f".globl {name}\n{name}: ret\n{text}")
        t.must(["as", f"{name}.s", "-o", f"{name}.o"])

    def says(*args):
        elf = t.elf(t.ld("j.o", "-r", *args))
        sh = elf.section_by_name(".note.GNU-stack")
        return sh and bool(sh["sh_flags"] & SHF_EXECINSTR)

    expect(says("plain.o"), False, "without need")
    expect(says("plain.o", "needs.o"), True, "with need")
    expect(says("silent.o"), None, "without a note")
    if t.npkld:
        expect((says("plain.o", "-z", "execstack"), says("needs.o", "-z", "noexecstack")), (True, False), "with an option")


@case
def joined_data_is_in_nobodys_way(t):
    """An object made of -b binary alone says that it needs no executable stack and minds no shadow stack."""
    t.ld("d.o", "-m", "elf_x86_64", "-r", "-b", "binary", t.file("data", "some bytes"))
    elf = t.elf("d.o")
    expect(elf.section_bytes(elf.section(".data")), b"some bytes", "contents")
    expect(elf.sym("_binary_data_end")["value"], 10, "end")
    a = t.obj("a.c", "extern char _binary_data_start[]; int main(void){ return _binary_data_start[5] - 'b'; }", "-fcf-protection")
    expect(t.run(t.link("p", a, "d.o")).rc, 0, "exit code")
    if t.npkld:
        expect(elf.section(".note.GNU-stack")["sh_flags"], 0, "flags of the note about the stack")
        expect(properties(elf), {0xC0000002: 3}, "properties")


@case
def ids_and_maps_of_joined_objects(t):
    """--build-id and -Map work for them as for programs."""
    a, b = t.obj("a.s", ".globl f\nf: ret\n.comm shared, 8, 4\n"), t.obj("b.s", ".data\n.globl d\nd: .quad 1\n")
    elf = t.elf(t.ld("j.o", a, b, "-r", "--build-id=0x12345678", "-Map=j.map"))
    expect(elf.content(".note.gnu.build-id")[16:], b"\x12\x34\x56\x78", "build ID")
    text = (t.dir / "j.map").read_text()
    for part in (".text", ".data", "a.o", "b.o"):
        expect_in(part, text, "map")
    t.ld("k.o", a, b, "-r", "--build-id=sha1")
    t.ld("l.o", a, b, "-r", "--build-id=sha1")
    expect((t.dir / "k.o").read_bytes() == (t.dir / "l.o").read_bytes(), True, "the same file twice")


@case
def what_cannot_be_joined(t):
    """-r makes no other kind of output, and takes no library that only a program could load."""
    a = t.obj("a.s", ".globl f\nf: ret\n")
    t.ld("liba.so", a, "-shared")
    own = ("--oformat=binary", "--image-base=0x10000", "-Ttext=0x1000") if t.npkld else () # others ignore these
    for option in ("-shared", "-pie", *own):
        t.refused(t.ld_try("-o", "j.o", a, "-r", option), "NPKLD-CLI-007", "-r and ")
    if t.linker != "lld": # it drops everything
        t.refused(t.ld_try("-o", "j.o", a, "-r", "--gc-sections"), "NPKLD-CLI-007", "-u")
    t.refused(t.ld_try("-o", "j.o", "-r", a, "liba.so"), "NPKLD-ELF-012")
    t.refused(t.ld_try("-o", "j.o", "-r", a, "-L.", "-la"), "NPKLD-CLI-005")
    t.ar("liba.a", a)
    expect_in("f", t.elf(t.ld("j.o", "-r", "-L.", "-u", "f", "-la")).sym_names(), "what is taken from the archive")


# --- what few objects have ---------------------------------------------------

SHT_REL, CREL, CREL_LLVM = 9, 20, 0x40000014


@case(differs={"bfd": "doesn't know such sections"})
def compact_relocations(t):
    """Clang writes relocations in a shorter form with --crel. They mean the same."""
    source = """
        int printf(const char *, ...);
        static int table[300]; int *near = &table[2], *far = &table[299]; const char *const names[] = {"one", "two", "three"};
        _Thread_local int own = 4;
        __attribute__((weak)) int absent(void);
        __attribute__((section(".text.unlikely"))) int rare(int n) { return n * own + (absent != 0); }
        int main(int n, char **v) { printf("%d %s %d\\n", (int)(far - near), names[n], rare(3)); return 0; }"""
    for flags in ([], ["-g", "-O1", "-ffunction-sections", "-fPIC"], ["-O2", "-mcmodel=large"]):
        a = clang(t, "a.c", source, *flags, "-Wa,--crel,--allow-experimental-crel")
        expect({sh["sh_type"] for sh in t.elf(a).shdrs} & {4, CREL_LLVM}, {CREL_LLVM}, "forms of relocations")
        for kind in "-static", "-pie":
            if flags or kind == "-static":
                t.link("p", a, kind)
                t.prints("p", "297 two 12")
        t.ld("j.o", "-r", a)
        t.link("p", "j.o", "-static")
        t.prints("p", "297 two 12")


@case(differs={"bfd": "doesn't know such sections", "lld": "knows only the number that Clang uses, and reads as much as it finds"})
def damaged_compact_relocations(t):
    """They have to fill their section, and to say what is added to an address."""
    a = clang(t, "a.s", RET + ".data\n.quad _start + 1, _start + 1000, _start - 1\n", "-Wa,--crel,--allow-experimental-crel")
    whole, elf = (t.dir / a).read_bytes(), t.elf(a)
    table = next(sh for sh in elf.shdrs if sh["sh_type"] == CREL_LLVM)
    at, front = table["sh_offset"], whole[table["sh_offset"]]
    expect((front >> 3, front & 4), (3, 4), "number of the relocations, and the mark for addends")

    def changed(place, *values):
        t.file("b.o", whole[:place] + bytes(values) + whole[place + len(values):])
        return "b.o"
    words = struct.unpack("<3Q", t.elf(t.ld("p", a)).content(".data"))
    kinds = int.from_bytes(whole[40:48], "little") + elf.shdrs.index(table) * 64 + 4
    expect(struct.unpack("<3Q", t.elf(t.ld("p", changed(kinds, CREL, 0, 0, 0))).content(".data")), words, "with the number of the proposal")
    for values, said in (([front + 8], "damaged SHT_CREL"), ([front - 8], "damaged SHT_CREL"), ([0xFC], "damaged SHT_CREL"),
                         ([0xFF] * table["sh_size"], "damaged SHT_CREL"),
                         ([0xFC] + [0xFF] * 8 + [1], "damaged SHT_CREL"), ([front - 4], "without addends")):
        t.refused(t.ld_try("-o", "p", changed(at, *values)), "NPKLD-ELF-009", said)
    t.refused(t.ld_try("-o", "p", changed(kinds + 40, 99)), "NPKLD-ELF-009", "sh_info")
    t.refused(t.ld_try("-o", "p", changed(kinds, SHT_REL, 0, 0, 0)), "NPKLD-ELF-009", "SHT_REL")


@case
def sections_of_an_unknown_kind(t):
    """What no standard knows can't be linked rightly. What belongs to a system may be copied."""
    known = ".section foo,\"{0}\",@{1}\n.quad 5\n"
    for flags, kind in ("a", 0x60000001), ("", 0x60000001), ("a", 0x6FFF0099):
        expect(t.elf(t.ld("p", clang(t, "a.s", RET + known.format(flags, kind)))).content("foo"), struct.pack("<Q", 5), f"section of type {kind:#x}")
    for flags, kind in ("a", 21), ("", 21), ("a", 0x5FFFFFFF), ("", 12), ("a", 0x80000001):
        t.refused(t.ld_try("-o", "p", clang(t, "a.s", RET + known.format(flags, kind))), "NPKLD-ELF-002", f"{kind:#x}")
