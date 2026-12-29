"""What the output file consists of."""

import re
import struct

from harness import (DT_NEEDED, PF_R, PF_W, PF_X, PT_GNU_PROPERTY, PT_GNU_RELRO, PT_LOAD, PT_TLS, SHF_ALLOC,
                     SHF_COMPRESSED, SHF_LINK_ORDER, SHN_ABS, SHN_UNDEF, STB_GLOBAL, STB_LOCAL, STB_WEAK, STT_FILE, STT_FUNC, Failed,
                     case, expect, expect_in, expect_not_in)

RET = ".text\n.globl _start\n.type _start,@function\n_start: ret\n"


def property_note(features=None, isa=None):
    """Assembler for a .note.gnu.property with these values."""
    words = []
    for number, value in ((0xC0000002, features), (0xC0008002, isa)):
        if value is not None:
            words += [number, 4, value, 0]
    body = "".join(f" .long {w}\n" for w in words)
    return (f'.section .note.gnu.property,"a",@note\n .p2align 3\n .long 4, {4 * len(words)}, 5\n'
            f' .asciz "GNU"\n{body}.text\n')


def properties(elf):
    """What the one property note of the output says."""
    data = elf.content(".note.gnu.property")
    name_size, size, kind, name = struct.unpack_from("<III4s", data)
    expect((name_size, kind, name, len(data)), (4, 5, b"GNU\0", 16 + size), "one property note")
    found = {}
    at = 16
    while at < len(data):
        number, length = struct.unpack_from("<II", data, at)
        found[number], = struct.unpack_from("<I", data, at + 8)
        at += 8 + (length + 7 & ~7)
    return found


# --- symbols -----------------------------------------------------------------

@case
def symbol_table_has_locals_first(t):
    """.symtab names the files and their static functions, the hidden ones among them."""
    a = t.obj("a.c", """
        static __attribute__((noinline)) int quiet(int x){ return x + 1; }
        __attribute__((visibility("hidden"))) int hidden(int x){ return quiet(x); }
        __attribute__((weak)) int weak(int x){ return x; }
        extern int absent(void) __attribute__((weak));
        int main(int argc, char **argv){ return absent ? absent() : hidden(argc) - weak(2); }""", "-O1")
    elf = t.elf(t.link("p", a))
    expect(elf.sym("a.c")["type"], STT_FILE, "a.c")
    for name, bind in (("quiet", STB_LOCAL), ("hidden", STB_LOCAL), ("main", STB_GLOBAL), ("weak", STB_WEAK)):
        if not (name == "hidden" and t.linker == "bfd"):  # it keeps the binding
            expect((elf.sym(name)["bind"], elf.sym(name)["type"]), (bind, STT_FUNC), name)
        expect(elf.home(name), ".text", f"section of {name}")
    absent = elf.sym("absent")
    expect((absent["bind"], absent["shndx"]), (STB_WEAK, SHN_UNDEF), "absent")
    binds = [s["bind"] for s in elf.symbols()]
    first_global = elf.section(".symtab")["sh_info"]
    expect(all(b == STB_LOCAL for b in binds[:first_global]), True, "locals below sh_info")
    expect(all(b != STB_LOCAL for b in binds[first_global:]), True, "globals from sh_info on")


@case
def mentioned_name_is_imported(t):
    """A name without a relocation still needs its library, as libstdc++ relies on."""
    t.obj("lib.c", "int only_named(void){ return 1; }", "-fPIC")
    t.link("libn.so", "lib.o", "-shared", "-Wl,-soname,libn.so")
    a = t.obj("a.s", ".globl main\nmain: xorl %eax,%eax\n ret\n.globl only_named")
    elf = t.elf(t.link("p", a, "-Wl,--as-needed", "libn.so"))
    expect_in("only_named", elf.dynsym_names(), ".dynsym")
    expect_in("libn.so", elf.dynamic_strings(DT_NEEDED), "DT_NEEDED")
    expect_in("only_named", t.elf(t.link("s.so", a, "-shared")).dynsym_names(), ".dynsym of a library")


@case
def unneeded_library_leaves_no_trace(t):
    """A library that isn't needed adds nothing to the symbol tables."""
    t.obj("lib.c", "int one(void){ return 1; } int two(void){ return 2; }", "-fPIC")
    t.link("libu.so", "lib.o", "-shared")
    elf = t.elf(t.link("p", t.obj("a.c", "int main(void){ return 0; }"), "-Wl,--as-needed", "libu.so"))
    for names, what in ((elf.sym_names(), ".symtab"), (elf.dynsym_names(), ".dynsym")):
        expect_not_in("one", names, what)
    expect_not_in("libu.so", elf.dynamic_strings(DT_NEEDED), "DT_NEEDED")


@case(differs={"lld": "names it by the whole path of the output"})
def library_without_a_soname_is_called_like_its_file(t):
    """The first of a library's versions is its name, which must not depend on the directory."""
    t.file("v.map", "V1 { global: one; local: *; };")
    a = t.obj("a.c", "int one(void){ return 1; }", "-fPIC")
    outputs = []
    for directory in ("here", "there"):
        t.file(f"{directory}/note", "")
        t.ld(f"{directory}/libone.so", a, "-shared", "--version-script=v.map")
        outputs.append((t.dir / directory / "libone.so").read_bytes())
    expect(outputs[0] == outputs[1], True, "the same bytes")
    names = t.elf("here/libone.so").content(".dynstr").split(b"\0")
    expect_in(b"libone.so", names, ".dynstr")


@case
def linker_made_names_have_a_section(t):
    """An address that the linker makes up moves with a PIE, so it isn't absolute."""
    a = t.obj("a.c", """
        extern char __ehdr_start[] __attribute__((visibility("hidden"))), _end[], _edata[], _etext[];
        extern void (*__init_array_start[])(void) __attribute__((visibility("hidden")));
        extern void (*__init_array_end[])(void) __attribute__((visibility("hidden")));
        int printf(const char*, ...); char zeros[100]; int data = 5;
        static __attribute__((constructor)) void first(void){ data++; }
        int main(void){ printf("%.3s %d %d %d %d\\n", __ehdr_start + 1, __init_array_end > __init_array_start,
                               _etext > (char*)main, _edata > (char*)&data, _end > zeros); return 0; }""")
    t.prints(t.link("p", a, "-pie"), "ELF 1 1 1 1")
    elf = t.elf("p")
    for name in ("__ehdr_start", "_end", "_edata", "_etext", "__init_array_start", "__init_array_end"):
        expect(elf.sym(name)["shndx"] not in (SHN_ABS, SHN_UNDEF), True, f"{name} has a section")
    expect((elf.home("__init_array_start"), elf.home("__init_array_end")), (".init_array", ".init_array"), "their section")
    expect(elf.home("_DYNAMIC"), ".dynamic", "section of _DYNAMIC")


@case(differs={"lld": "doesn't define them"})
def names_from_the_script_of_gnu_ld(t):
    """GNU ld's own script defines two names more than ld.lld, however it lays out the image."""
    a = t.obj("a.c", """
        extern char __tdata_start[] __attribute__((visibility("hidden"))), __etext[], etext[];
        __thread int v = 5;
        int main(void){ return !(__etext == etext && *(int*)__tdata_start == 5 && v == 5); }""")
    for kind in (["-pie"], ["-no-pie"], ["-static"], ["-no-pie", "-Wl,-Ttext-segment=0x600000"]):
        expect(t.run(t.link("p", a, *kind)).rc, 0, " ".join(kind))
        expect(t.elf("p").home("__tdata_start"), ".tdata", "its section")


@case
def tables_of_an_object_are_no_contents(t):
    """The symbol table and the names of an input stay behind, even if a flag says that they're loaded."""
    t.obj("a.s", RET)
    data = bytearray((t.dir / "a.o").read_bytes())
    for sh in t.elf("a.o").shdrs:
        if sh["name"] in (".symtab", ".strtab", ".shstrtab"):
            struct.pack_into("<Q", data, t.elf("a.o").e_shoff + 64 * sh["idx"] + 8, SHF_ALLOC)
    elf = t.elf(t.ld("p", t.file("b.o", bytes(data))))
    tables = [(sh["name"], sh["sh_flags"]) for sh in elf.shdrs if "tab" in sh["name"]]
    expect(sorted(tables), [(".shstrtab", 0), (".strtab", 0), (".symtab", 0)], "tables and their flags")


@case(differs={"lld": "leaves EI_OSABI alone, so that readelf can't name these symbols"})
def gnu_symbols_need_the_gnu_abi(t):
    """Unique symbols and IFUNCs mean something only with ELFOSABI_GNU."""
    unique = t.obj("u.cpp", "template<class T> struct A{ static int n; }; template<class T> int A<T>::n = 3;"
                            "int main(){ return A<int>::n - 3; }")
    plain = t.obj("p.c", "int main(void){ return 0; }")
    expect(t.elf(t.link("u", unique, cc="g++")).data[7], 3, "EI_OSABI with a unique symbol")
    expect(t.elf(t.link("p", plain)).data[7], 0, "EI_OSABI of a plain program")


# --- sections ----------------------------------------------------------------

@case
def sections_are_joined_by_family(t):
    """.text.hot and the like become .text, and other names stay as they are."""
    a = t.obj("a.s", RET + """
        .section .text.hot.f,"ax",@progbits; ret
        .section .text.unlikely,"ax",@progbits; ret
        .section .rodata.cst8,"aM",@progbits,8; .quad 1
        .section .rodata.str1.1,"aMS",@progbits,1; .asciz "x"
        .section .data.x,"aw",@progbits; .quad 1
        .section .data.rel.ro.local,"aw",@progbits; .quad 1
        .section .bss.y,"aw",@nobits; .zero 8
        .section .tdata.z,"awT",@progbits; .quad 1
        .section .tbss.z,"awT",@nobits; .quad 0
        .section .init_array.5,"aw",@init_array; .quad _start
        .section .gcc_except_table.f,"a",@progbits; .quad 1
        .section .rodatax,"a",@progbits; .quad 1
        .section my.data,"aw",@progbits; .quad 1
        .section my.info,"",@progbits; .quad 1
    """)
    elf = t.elf(t.ld("p", a, "-z", "noseparate-code") if t.linker == "bfd" else t.ld("p", a))
    names = elf.section_names()
    for name in (".text", ".rodata", ".data", ".data.rel.ro", ".bss", ".tdata", ".tbss", ".init_array",
                 ".gcc_except_table", ".rodatax", "my.data", "my.info"):
        expect(names.count(name), 1, f"sections {name}")
    expect([n for n in names if re.search(r"\.(hot|unlikely|cst8|str1|x|y|z|local|5|f)\b", n)], [], "input names left over")
    info = elf.section("my.info")
    expect((info["sh_flags"] & SHF_ALLOC, info["sh_addr"], elf.content("my.info")[0]), (0, 0, 1), "my.info isn't loaded")


@case
def constructors_run_in_order(t):
    """By priority first, then in the order of the files; destructors the other way."""
    body = """
        int puts(const char*);
        __attribute__((constructor(%d))) static void c1(void){ puts("%s-early"); }
        __attribute__((constructor)) static void c2(void){ puts("%s"); }
        __attribute__((destructor)) static void d2(void){ puts("%s-bye"); }
    """
    a = t.obj("a.c", body % (300, "a", "a", "a") + 'int main(void){ puts("main"); return 0; }')
    b = t.obj("b.c", body % (200, "b", "b", "b"))
    t.prints(t.link("p", a, b), "b-early\na-early\na\nb\nmain\nb-bye\na-bye")


@case
def equal_strings_are_stored_once(t):
    """Strings of several files share their storage, in .rodata and in .comment."""
    objs = [t.obj(f"{n}.c", f'const char *{n}(void){{ return "the same words"; }}'
                            + ("int main(void){ return b() != a(); }" if n == "a" else "")
                            .replace("int main", "const char *b(void); int main"), "-O1") for n in "ab"]
    t.prints(t.link("p", *objs), "")
    elf = t.elf("p")
    expect(elf.data.count(b"the same words"), 1, "copies of the string")
    comment = [c for c in elf.content(".comment").split(b"\0") if c and b"LLD" not in c]
    expect(len(comment), len(set(comment)), "distinct strings in .comment")


# Prints the strings that a table of distances refers to, and the one that by_code() finds.
STRING_TABLE = """
    #include <stdio.h>
    extern const int table[3]; int by_code(const char **);
    int main(void){ for (int i = 0; i < 3; i++) printf("%s ", (const char *)&table[i] + table[i]);
                    const char *s; int r = by_code(&s); printf("%s %d\\n", s, r); return 0; }"""
STRINGS = '.section .rodata.str1.1,"aMS",@progbits,1\n'
DISTANCES = ('.section .rodata.t,"a",@progbits\n.globl table\n.balign 4\ntable:\n'
             + "".join(f".long .rodata.str1.1 + {at} - .\n" for at in (0, 5, 9)))


@case
def tables_of_distances_find_their_strings(t):
    """The addend of a distance to a section symbol is taken as it is. Clang writes such tables."""
    a = t.obj("a.c", STRING_TABLE)
    b = t.obj("b.s", STRINGS + '.string "a"\n.string "wanted"\n.Ls: .string "gh"\n.text\n.globl by_code\n'
                     + "by_code: lea .Ls(%rip), %rax\nmov %rax, (%rdi)\nmov $7, %eax\nret\n")
    c = t.obj("c.s", STRINGS + '.string "x"\n.string "wanted"\n.string "a"\n' + DISTANCES)
    for flag in ("-pie", "-no-pie", "-static"):
        t.prints(t.link("p" + flag, a, b, c, flag), "x ted a gh 7")
        expect(t.elf("p" + flag).data.count(b"\0wanted\0"), 1, "copies of the string in both files")


@case(differs={"lld": "refuses it, as the first string is meant by an addend below 0",
               "bfd": "warns, and refers to somewhere else"})
def code_refers_to_a_string_by_its_section(t):
    """NASM refers to strings like this. The addend is less by the bytes up to the end of the
    instruction, so it doesn't say which string is meant, and the section stays whole."""
    a = t.obj("a.c", STRING_TABLE)
    b = t.obj("b.s", STRINGS + '.string "a"\n.string "wanted"\n.string "gh"\n')
    c = t.obj("c.s", STRINGS + '.string "x"\n.string "wanted"\n.string "a"\n' + DISTANCES
                     + ".text\n.globl by_code\nby_code: lea .rodata.str1.1 + 2(%rip), %rax\nmov %rax, (%rdi)\n"
                     + "xor %eax, %eax\ncmpl $0x746e6177, .rodata.str1.1 + 2(%rip)\nsete %al\nret\n")
    for flag in ("-pie", "-static"):
        t.prints(t.link("p" + flag, a, b, c, flag), "x ted a wanted 1")


@case
def sizes_of_symbols(t):
    """A field can hold the size of a symbol and a number, even if it names a section of merged strings."""
    fields = "".join(f".reloc ., R_X86_64_SIZE64, {what} + 8\n.quad 0\n" for what in (".rodata.str1.1", "three"))
    a = t.obj("a.s", STRINGS + '.string "a"\n.string "wanted"\n.text\n.globl _start\n_start: ret\n'
                     + ".data\n.type three, @object\n.size three, 24\nthree: .quad 1, 2, 3\n"
                     + '.section about,"a",@progbits\n' + fields + ".section .debug_about\n" + fields)
    elf = t.elf(t.ld("p", a))
    for section in ("about", ".debug_about"):
        expect(struct.unpack("<2Q", elf.content(section)), (8, 32), f"sizes in {section}")


@case
def descriptions_stand_like_the_described(t):
    """Sections with SHF_LINK_ORDER get the order of the sections that they describe."""
    functions = "".join(f'.section .text.{n},"ax",@progbits\n.globl {n}\n{n}: ret\n.fill {i + 1}, 1, 0x90\n'
                        for i, n in enumerate(("one", "two", "three", "_start")))
    tables = "".join(f'.section {name},"{flags}o",@progbits,.text.{n}\n.quad {n}\n'
                     for n in ("three", "_start", "one", "two") for name, flags in (("about", "a"), (".note_of", "")))
    a = t.obj("a.s", functions + tables)
    t.file("s.ld", """SECTIONS { . = 0x10000; .text : { *(.text.two) *(.text.three) *(.text*) }
                      .rodata : { *(.rodata*) } about : { *(about) } }""")
    for name, args, order in (("std", [], ["one", "two", "three", "_start"]),
                              ("scr", ["-T", "s.ld"], ["two", "three", "one", "_start"])):
        elf = t.elf(t.ld(name, a, *args))
        code = elf.section(".text")
        for section in ("about", ".note_of"):
            found = [int.from_bytes(elf.content(section)[i:i + 8], "little") for i in range(0, 32, 8)]
            expect(found, [elf.sym(n)["value"] for n in order], f"{section} in {name}")
            sh = elf.section(section)
            expect((bool(sh["sh_flags"] & SHF_LINK_ORDER), sh["sh_link"]), (True, code["idx"]), f"what {section} describes")


@case(differs={"lld": "refuses the second object"})
def what_describes_a_dropped_function_goes_too(t):
    """Of a function that two objects have, one copy is dropped, with what describes it and what describes that."""
    def source(own):
        return (f'.section .text.{own},"ax",@progbits\n.globl {own}\n{own}: ret\n'
                f'.section about,"ao",@progbits,.text.{own}\n.quad {own}\n'
                '.section .text.both,"axG",@progbits,both,comdat\n.weak both\nboth: ret\n'
                '.section about,"ao",@progbits,.text.both\n.quad both\n'
                '.section about_both,"ao",@progbits,.text.both\n.quad 1\n'
                '.section deeper,"ao",@progbits,about_both\n.quad 2\n')
    elf = t.elf(t.ld("p", t.obj("s.s", RET), t.obj("a.s", source("a")), t.obj("b.s", source("b"))))
    found = struct.unpack("<3Q", elf.content("about"))
    expect(sorted(found), sorted(elf.sym(n)["value"] for n in ("a", "both", "b")), "functions described")
    expect([len(elf.content(n)) for n in ("about_both", "deeper")], [8, 8], "sizes of what describes the function")


@case
def what_belongs_to_unused_code_goes_too(t):
    """--gc-sections drops what isn't loaded with its group, or with the section that it describes."""
    group = lambda name: (f'.section .text.{name},"axG",@progbits,{name},comdat\n.weak {name}\n{name}: ret\n'
                          f'.section notes_{name},"G",@progbits,{name},comdat\n.quad 1\n')
    a = t.obj("a.s", RET + "call used\n" + group("used") + group("unused")
              + '.section notes_alone,"G",@progbits,alone,comdat\n.quad 1\n.section .text.gone,"ax"\nret\n'
              '.section sizes,"o",@progbits,.text\n.quad 7\n.section sizes,"o",@progbits,.text.gone\n.quad 8\n')
    elf = t.elf(t.ld("p", a, "--gc-sections"))
    expect([n for n in elf.section_names() if n.startswith("notes_")], ["notes_used", "notes_alone"], "what isn't loaded")
    expect(elf.content("sizes"), struct.pack("<Q", 7), "descriptions")


@case(differs={"lld": "refers to the start of the section"})
def debug_information_of_dropped_copies(t):
    """Objects share GCC's macros of a header as a group. Whoever refers to a dropped copy means the one that stays."""
    def source(own):
        return (f'.section .debug_info,"",@progbits\n.long shared, own\n.section .debug_macro,"",@progbits\n'
                f'own: .ascii "{own}"\n.section .debug_macro,"G",@progbits,both,comdat\nshared: .rept 100\n.ascii "both"\n.endr\n')
    for packed in ("none", "zlib"):
        a, b = (t.obj(f"{n}_{packed}.s", (RET if n == "a" else "") + source(n * 4), f"-Wa,--compress-debug-sections={packed}")
                for n in "ab")
        elf = t.elf(t.ld("p", a, b))
        macros = elf.content(".debug_macro")
        found = [macros[at:at + 4] for at in struct.unpack("<4I", elf.content(".debug_info"))]
        expect(found, [b"both", b"aaaa", b"both", b"bbbb"], f"what is referred to ({packed})")
        expect(len(macros), 408, "size of the macros")


@case
def a_reference_that_changes_nothing_keeps_its_target(t):
    """R_X86_64_NONE has no effect on the bytes; compilers and assemblers write it to keep a section."""
    a = t.obj("a.s", RET + ".reloc ., R_X86_64_NONE, wanted\n"
              '.section wants,"a"\nwanted: .quad 1\n.section other,"a"\n.quad 2\n')
    names = t.elf(t.ld("p", a, "--gc-sections")).section_names()
    expect([n for n in ("wants", "other") if n in names], ["wants"], "sections that stay")


@case
def big_alignment_holds_at_run_time(t):
    """An object may ask for more than a page of alignment."""
    a = t.obj("a.c", """
        int printf(const char*, ...); _Alignas(65536) int far = 1; _Alignas(16384) char zeros[3];
        int main(void){ printf("%lu %lu\\n", (unsigned long)&far % 65536, (unsigned long)zeros % 16384); return 0; }""")
    for flag in ("-pie", "-no-pie", "-static"):
        t.prints(t.link("p" + flag, a, flag), "0 0")


@case
def thread_locals_keep_their_alignment(t):
    """Thread-local variables are aligned in every thread, initialised or not."""
    a = t.obj("a.c", """
        #include <pthread.h>
        #include <stdio.h>
        _Thread_local char c = 1; _Thread_local _Alignas(64) int x = 7; _Thread_local _Alignas(128) int z;
        static void *f(void *p){ *(long*)p = (long)&x % 64 + (long)&z % 128 + (x != 7) + z + (c != 1); return 0; }
        int main(void){ long r = -1, m = -1; pthread_t t; pthread_create(&t, 0, f, &r); pthread_join(t, 0); f(&m);
                        printf("%ld %ld\\n", r, m); return 0; }""", "-O1")
    for flag in ("-pie", "-static"):
        t.prints(t.link("p" + flag, a, flag), "0 0")
    tls, = t.elf("p-pie").segments(PT_TLS)
    expect(tls["p_align"], 128, "alignment of PT_TLS")


@case
def huge_zeroed_data_takes_no_file_space(t):
    """More than 4 GiB of zeroed data is fine: it isn't in the file."""
    a = t.obj("a.s", RET + '.section .lbss,"awl",@nobits\n.globl huge\nhuge: .zero 0x140000000\n')
    t.ld("p", a)
    elf = t.elf("p")
    expect(len(elf.data) < 100000, True, "the file is small")
    expect(max(p["p_memsz"] for p in elf.segments(PT_LOAD)) >= 0x140000000, True, "it's in a segment")


# --- segments and notes ------------------------------------------------------

@case
def property_notes_are_merged(t):
    """The output has shadow stack support if every object has it, in one note."""
    a = t.obj("a.s", property_note(3, 1) + RET)
    b = t.obj("b.s", property_note(2, 4) + "ret")
    c = t.obj("c.s", property_note(1) + "ret")
    plain = t.obj("d.s", "ret")
    elf = t.elf(t.ld("ab", a, b))
    expect(properties(elf).get(0xC0000002), 2, "features of a and b")
    if t.linker != "lld":
        expect(properties(elf).get(0xC0008002), 5, "instruction sets that a or b needs")
    note, = elf.segments(PT_GNU_PROPERTY)
    expect(note["p_vaddr"], elf.section(".note.gnu.property")["sh_addr"], "PT_GNU_PROPERTY")
    for other in (c, plain):
        elf = t.elf(t.ld("x", a, b, other))
        if ".note.gnu.property" in elf.section_names():
            expect(properties(elf).get(0xC0000002), None, f"features with {other}")
        elf = t.elf(t.ld("y", "-z", "shstk", a, other))
        expect(properties(elf)[0xC0000002] & 2, 2, f"shadow stack with {other} and -z shstk")


@case(differs={"lld": "doesn't know the old form, .zdebug_info"})
def compressed_debug_sections(t):
    """Compressed debug sections are unpacked, and then merged and relocated like others."""
    source = """
        struct pair { int left; double right; };
        double half(struct pair *p){ return p->right / 2 + p->left; }
        int main(void){ struct pair p = {1, 2}; return half(&p) != 2; }"""
    plain = t.elf(t.link("p", t.obj("a.c", source, "-g")))
    names = [name for name in plain.section_names() if name.startswith(".debug_")]
    expect({".debug_info", ".debug_str", ".debug_line"} <= set(names), True, "debug sections")
    for form in ("zlib", "zstd", "zlib-gnu"):
        a = t.obj("a.c", source, "-g", f"-Wa,--compress-debug-sections={form}")
        elf = t.elf(t.link("p", a))
        for name in names:
            expect(elf.content(name) == plain.content(name), True, f"{name} from {form}")
        t.prints("p", "")


@case
def debug_sections_are_compressed_on_request(t):
    """--compress-debug-sections makes the file smaller, and tools read the same from it."""
    a = t.obj("a.c", """
        #include <stdio.h>
        struct pair { int left; double right; };
        static __attribute__((noinline)) double half(struct pair *p){ return p->right / 2 + p->left; }
        int main(void){ struct pair p = {1, 2}; printf("%d\\n", (int)half(&p)); return 0; }""", "-g")
    plain = t.elf(t.link("p", a))
    names = [name for name in plain.section_names() if name.startswith(".debug_")]
    for form, number in ("zlib", 1), ("zstd", 2):
        packed = t.elf(t.link("q", a, f"-Wl,--compress-debug-sections={form}"))
        t.prints("q", "2")
        expect(len(packed.data) < len(plain.data), True, f"smaller with {form}")
        for name in (".debug_info", ".debug_str"):
            sh = packed.section(name)
            expect(sh["sh_flags"], plain.section(name)["sh_flags"] | SHF_COMPRESSED, f"flags of {name}")
            expect(struct.unpack_from("<IIQQ", packed.content(name)), (number, 0, plain.section(name)["sh_size"], 1),
                   f"the front of {name}")
        again = t.unpacked("q")
        for name in names:
            expect(again.content(name) == plain.content(name), True, f"{name} from {form}")
        expect_in("a.c:5", t.must(["addr2line", "-e", "q", hex(packed.sym("main")["value"])]).out)


@case
def what_is_compressed(t):
    """Debug sections that aren't loaded, if they get shorter with their header. Others keep their contents."""
    a = t.obj("a.s", RET + """
        .section .debug_small,"",@progbits; .fill 8,4,7
        .section .debug_loaded,"a",@progbits; .fill 100,4,7
        .section notes,"",@progbits; .fill 100,4,7
        .section .debug_big,"",@progbits; .p2align 4; .fill 100,4,7
        .section .debug_words,"MS",@progbits,1; .rept 40; .asciz "word word and a word"; .asciz "other words \\+"; .endr
        .section .debug_end,"",@progbits; .fill 100,4,9; .byte 1""")
    t.file("s.ld", "SECTIONS { . = 0x10000; .text : { *(.text) } .debug_big 0 : { *(.debug_big) } notes 0 : { *(notes) }"
                   " .debug_loaded : { *(.debug_loaded) } .debug_words 0 : { *(.debug_words) } }")
    for args in (), ("-T", "s.ld"):
        plain = t.elf(t.ld("p", a, *args))
        packed = t.elf(t.ld("q", a, *args, "--compress-debug-sections=zlib"))
        again = t.unpacked("q")
        found = {}
        for sh in packed.shdrs:
            if "debug" in sh["name"] or sh["name"] == "notes":
                found[sh["name"]] = bool(sh["sh_flags"] & SHF_COMPRESSED)
                expect(again.content(sh["name"]), plain.content(sh["name"]), f"{sh['name']} {args}")
                if found[sh["name"]] and t.linker != "lld":  # it asks for no alignment
                    expect((sh["sh_addralign"], sh["sh_offset"] % 8), (8, 0), f"alignment of {sh['name']}")
        expect(found, {".debug_small": False, ".debug_loaded": False, "notes": False, ".debug_big": True,
                       ".debug_words": True, ".debug_end": True}, f"what is compressed {args}")


@case
def excluded_sections_are_left_out(t):
    """The flag `e` says that a section is only for the linker, whether it's loaded or not."""
    a = t.obj("a.s", RET + "".join(f'.section .{name},"{flags}",@progbits\n.long {name}\n.globl {name}\n{name} = 1\n'
                                   for name, flags in (("one", "ae"), ("two", "awe"), ("three", "e"), ("four", "a"))) +
              '.section .five,"ae",@progbits\n.globl five\nfive: .long 5\n')
    ours = {".one", ".two", ".three", ".four", ".five"}
    expect(ours & set(t.elf(t.ld("p", a)).section_names()), {".four"}, "sections")
    expect(ours & set(t.elf(t.ld("j.o", a, "-r")).section_names()), ours, "sections of a joined object")
    expect(ours & set(t.elf(t.ld("p", "j.o")).section_names()), {".four"}, "sections of a program made from it")
    r = t.ld_try("-o", "p", a, t.obj("b.s", '.section .use,"a",@progbits\n.quad five'))
    t.refused(r, "NPKLD-SYM-002", "five")


@case(differs={"lld": "refuses it"})
def descriptions_of_excluded_sections(t):
    """What describes a section that is only for the linker goes with it."""
    a = t.obj("a.s", RET + "".join(f'.section .{name},"{flags},@progbits{of}\n.quad 1\n' for name, flags, of in (
        ("one", 'ae"', ""), ("two", 'ao"', ",.one"), ("three", 'ao"', ",.two"), ("four", 'ao"', ",.text"))))
    ours = {".one", ".two", ".three", ".four"}
    expect(ours & set(t.elf(t.ld("p", a)).section_names()), {".four"}, "sections")
    expect(ours & set(t.elf(t.ld("p", t.ld("j.o", "-r", a))).section_names()), {".four"}, "sections of a joined object")


@case(differs={"lld": "puts them behind each other, so that only the first is found", "bfd": "makes one of them"})
def tables_of_stack_frames_are_left_out(t):
    """.sframe tables can't just be put behind each other. .eh_frame has all that they say."""
    a = t.obj("a.c", "int f(int); int main(void) { return f(1); }", "-Wa,--gsframe")
    b = t.obj("b.c", "int f(int x) { return x - 1; }", "-Wa,--gsframe")
    expect_in(".sframe", t.elf(a).section_names(), "the object")
    t.link("p", a, b)
    expect(t.run("p").rc, 0, "exit code")
    names = t.elf("p").section_names()
    expect((".sframe" in names, ".eh_frame" in names), (False, True), "tables")


@case
def read_only_after_relocation(t):
    """Constant data with addresses is read-only once the program runs, and data beside it isn't."""
    a = t.obj("a.c", """
        #include <signal.h>
        #include <stdio.h>
        #include <unistd.h>
        int target; int *const fixed[2] = {&target, &target}; int *writable[2] = {&target, &target};
        static void caught(int n){ (void)n; _exit(write(1, "fault\\n", 6) != 6); }
        int main(void){ writable[1] = 0; signal(SIGSEGV, caught); *(int *volatile *)&fixed[1] = 0; puts("written");
                        return 1; }""", "-fPIE")
    t.prints(t.link("p", a, "-pie", "-Wl,-z,relro"), "fault")
    elf = t.elf("p")
    relro, = elf.segments(PT_GNU_RELRO)
    stop = relro["p_vaddr"] + relro["p_memsz"]
    for name in (".data.rel.ro", ".dynamic", ".init_array"):
        sh = elf.section(name)
        expect(relro["p_vaddr"] <= sh["sh_addr"] and sh["sh_addr"] + sh["sh_size"] <= stop, True, f"{name} in RELRO")
    expect(elf.section(".data")["sh_addr"] >= stop, True, ".data behind RELRO")


@case
def no_page_is_writable_and_executable(t):
    """Code, constants and data are in segments of their own."""
    a = t.obj("a.c", 'const char c[] = "x"; int d = 1; int main(void){ return d + c[0] == 0; }')
    for flag in ("-pie", "-no-pie", "-static", "-static-pie"):
        elf = t.elf(t.link("p" + flag, a, flag))
        flags = {p["p_flags"] for p in elf.segments(PT_LOAD)}
        expect(flags, {PF_R, PF_R | PF_X, PF_R | PF_W}, f"segments with {flag}")


@case
def entry_falls_back_to_text(t):
    """Without its entry symbol a program starts at the start of .text, with a warning."""
    a = t.obj("a.s", ".text\n nop\n.globl other\nother: ret")
    r = t.ld_try("-o", "p", a, "-e", "missing")
    expect(r.rc, 0, "exit code")
    elf = t.elf("p")
    if t.linker != "lld":  # it leaves the entry at 0
        expect(elf.e_entry, elf.section(".text")["sh_addr"], "entry")
    expect_in("missing", r.err, "warning")
    if t.npkld:
        expect_in("NPKLD-LAY-003", r.err, "warning")
    expect(t.elf(t.ld("q", a, "-e", "other")).e_entry, elf.section(".text")["sh_addr"] + 1, "entry of other")
    expect(t.elf(t.ld("n", a, "-e", "0x1234")).e_entry, 0x1234, "entry given as a number")
    r = t.ld_try("-shared", "-o", "l.so", a)
    expect((r.rc, r.err), (0, ""), "a library needs no entry")


# --- the map -----------------------------------------------------------------

@case(differs={"bfd": "has another format"})
def map_lists_what_went_where(t):
    """-Map gives every section's place, the inputs in it and their symbols."""
    a = t.obj("a.c", "static int quiet(void){ return 4; } int loud = 3; int main(void){ return loud - 3 + quiet() - 4; }")
    t.link("p", a, "-Wl,-Map=p.map")
    elf = t.elf("p")
    text = (t.dir / "p.map").read_text()
    for name in ("main", "quiet", "loud"):
        line = f"{elf.sym(name)['value']:16x} "
        if not [ln for ln in text.splitlines() if ln.startswith(line) and ln.split()[-1] == name]:
            raise Failed(f"the map doesn't have {name} at {line.strip()}")
    expect_in("a.o:(.text)", text, "map")
    expect_in(".interp", text, "map")
    r = t.cc_link("q", a, "-Wl,-Map=-")
    expect(r.rc, 0, "exit code of -Map=-")
    expect_in("a.o:(.text)", r.out, "map on standard output")


@case(differs={"bfd": "fills with NOPs everywhere"})
def padding_between_functions_traps(t):
    """What stands between functions is INT3, so that nothing can run there unnoticed."""
    a = t.obj("a.s", """
        .text
        .globl _start
        _start: ret
        .section .text.two,"ax",@progbits
        .p2align 3
        ret
        .section .rodata,"a",@progbits
        .byte 1
        .section .rodata.two,"a",@progbits
        .p2align 2
        .byte 2
        """)
    elf = t.elf(t.ld("p", a))
    expect(elf.content(".text"), b"\xc3" + b"\xcc" * 7 + b"\xc3", ".text")
    expect(elf.content(".rodata"), b"\1\0\0\0\2", ".rodata")


@case(differs={"lld": "fills with INT3 there as well"})
def parts_of_init_run_one_after_the_other(t):
    """.init and .fini are put together from parts, so padding in them must be harmless."""
    t.obj("a.s", """
        .section .init,"ax",@progbits
        .globl _start
        _start: xorl %edi, %edi
        """)
    t.obj("b.s", """
        .section .init,"ax",@progbits
        .p2align 5
        movl $60, %eax
        syscall
        """)
    t.prints(t.ld("p", "a.o", "b.o"), "")
