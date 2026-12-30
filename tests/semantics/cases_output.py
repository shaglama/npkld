"""What the output file consists of."""

import random
import re
import struct

from harness import (LINKERS, DT_NEEDED, PF_R, PF_W, PF_X, PT_GNU_PROPERTY, PT_GNU_RELRO, PT_LOAD, PT_TLS, SHF_ALLOC,
                     SHF_COMPRESSED, SHF_LINK_ORDER, SHN_ABS, SHN_UNDEF, STB_GLOBAL, STB_LOCAL, STB_WEAK, STT_FILE, STT_FUNC, Elf, Failed,
                     case, expect, expect_in, expect_not_in)

R_X86_64_JUMP_SLOT = 7
RET = ".text\n.globl _start\n.type _start,@function\n_start: ret\n"


def property_note(features=None, isa=None, used=None):
    """Assembler for a .note.gnu.property with these values."""
    words = []
    for number, value in ((0xC0000002, features), (0xC0008002, isa), (0xC0010002, used)):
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
        found[number] = struct.unpack_from("<I", data, at + 8)[0] if length else 0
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


# Functions in .ctors, .dtors and the newer sections, which print their names. Compilers align the lists to 8 bytes.
OLD_ARRAYS = """
    #include <stdio.h>
    typedef void (*Function)(void);
    #define LIST(number, name, ...) \\
        __attribute__((section(name), used, aligned(8))) static Function list_##number[] = {__VA_ARGS__}
    #define F(name) static void name(void){ printf(#name " "); }
    F(c1) F(c2) F(c100) F(c200) F(i) F(i150) F(d1) F(d2) F(d100) F(d200) F(f) F(f150)
    LIST(1, ".ctors", c1, c2); LIST(2, ".ctors.65435", c100); LIST(3, ".ctors.65335", c200);
    LIST(4, ".init_array", i); LIST(5, ".init_array.00150", i150);
    LIST(6, ".dtors", d1, d2); LIST(7, ".dtors.65435", d100); LIST(8, ".dtors.65335", d200);
    LIST(9, ".fini_array", f); LIST(10, ".fini_array.00150", f150);
    """
OLD_ORDER = "c100 i150 c200 c2 c1 i more2 more1 main f d1 d2 d200 f150 d100"


@case(differs={"lld": "leaves the lists as they are, and nothing runs them"})
def old_constructors_run_too(t):
    """.ctors and .dtors of old compilers become part of .init_array and .fini_array, turned around."""
    a = t.obj("a.c", OLD_ARRAYS + 'int main(void){ printf("main "); return 0; }', "-fPIE")
    b = t.obj("b.c", """
        #include <stdio.h>
        static void more1(void){ printf("more1 "); }
        static void more2(void){ printf("more2 "); }
        __attribute__((section(".ctors"), used, aligned(8))) static void (*list[])(void) = {more1, more2};""", "-fPIE")
    script = t.must([LINKERS["bfd"], "--verbose"]).out.split("=" * 50)[1]
    for kind in (["-no-pie"], ["-static"], ["-pie"], ["-static-pie"], ["-pie", "-Wl,--gc-sections"], ["-pie", "-Wl,-Ttext=0x10000000"],
                 ["-no-pie", "-Wl,-T," + t.file("s.ld", script)]):
        t.link("p", a, b, *kind)
        t.prints("p", OLD_ORDER)
        expect_not_in(".ctors", t.elf("p").section_names(), f"sections with {kind}")
    # An object keeps them for the last link.
    joined = t.elf(t.ld("r.o", "-r", a))
    expect(joined.section(".ctors")["sh_size"], 16, ".ctors in an object")
    t.link("p", "r.o", b)
    t.prints("p", OLD_ORDER)


@case(differs={"lld": "leaves the lists as they are, and nothing runs them"})
def marks_of_old_constructors_stay(t):
    """GCC's crtbegin.o and crtend.o used to mark the lists with -1 and 0. What runs there finds nothing left."""
    begin = t.obj("crtbegin.s", '.section .ctors,"aw"\n.quad -1\n.section .dtors,"aw"\n.quad -1\n')
    end = t.obj("crtendS.s", """
        .section .ctors,"aw"\n list_end: .quad 0\n .section .dtors,"aw"\n .quad 0
        .section .init,"ax"\n call run\n
        .text\nrun: lea list_end-8(%rip), %rbx
        1: mov (%rbx), %rax\n cmp $-1, %rax\n je 2f\n call *%rax\n sub $8, %rbx\n jmp 1b\n2: ret\n""")
    a = t.obj("a.c", OLD_ARRAYS + 'int main(void){ printf("main "); return 0; }', "-fPIE")
    t.ar("lib.a", "crtendS.o")
    for last in (end, "-Wl,--whole-archive,lib.a,--no-whole-archive"):
        t.link("p", begin, a, last)
        expect(t.elf("p").content(".ctors"), b"\xff" * 8 + bytes(8), "marks")
        t.prints("p", OLD_ORDER.replace("more2 more1 ", ""))


@case
def scripts_can_keep_old_constructors(t):
    """A script that puts .ctors somewhere else gets them as they are, for its program to run them."""
    a = t.obj("a.s", """
        .text\n .globl _start\n_start: ret\none: ret\ntwo: ret
        .section .ctors,"aw"\n .quad one, two\n .section .ctors.65000,"aw"\n .quad _start\n""")
    t.file("own.ld", "SECTIONS { .text 0x1000 : { *(.text) } .data : { *(SORT(.ctors.*)) *(.ctors) } }")
    elf = t.elf(t.ld("p", a, "-Town.ld"))
    expect(struct.unpack("<3Q", elf.content(".data")), (0x1000, 0x1001, 0x1002), "list")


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


@case(differs={"bfd": "does that without being asked"})
def strings_share_their_ends(t):
    """With -O2, a string that another one ends with is a part of that."""
    texts = ["hello world", "world", "d", "world!", "held"]
    a = t.obj("a.c", f"""
        int printf(const char *, ...);
        const char *all[] = {{ {", ".join(f'"{text}"' for text in texts)} }};
        int main(void) {{ for (int i = 0; i < 5; i++) printf("%s,%ld;", all[i], (long)(all[i] - all[0])); }}""", "-O1")
    for options, shared in ([], False), (["-Wl,-O1"], False), (["-Wl,-O2"], True), (["-Wl,-O3"], True), (["-Wl,-O2,-O0"], False):
        places = dict(word.split(",") for word in t.run(t.link("p", a, *options)).out.split(";")[:5])
        expect(list(places), texts, f"strings with {options}")
        expect((places["world"] == "6", places["d"] in ("10", str(int(places["held"]) + 3))), (shared, shared), f"places with {options}")
    t.refused(t.cc_link("p", a, "-Wl,-Ofast"), "NPKLD-CLI-001", "fast")


@case
def strings_with_all_kinds_of_ends(t):
    """Whatever strings there are, of characters of 1, 2 or 4 bytes, each reference finds its own."""
    rng = random.Random(6)
    for width, align in (1, 1), (1, 2), (1, 8), (2, 2), (2, 8), (4, 4):
        alphabet = [1, 0x61, 0xFF] if width == 1 else [1, 0x100, 0x8000] if width == 2 else [1, 0x100, 0x80000000]
        strings = [()]
        for _ in range(500):  # most end like an earlier one, some with very much of it
            end = rng.choice(strings)[-rng.randrange(1, 40):] if rng.random() < 0.8 else ()
            strings.append(tuple(rng.choices(alphabet, k=rng.randrange(4))) + end)
        size = {1: ".byte", 2: ".2byte", 4: ".4byte"}[width]
        objs = []
        for name, some in ("a", strings[:300]), ("b", strings[300:]):
            text = "".join(f".balign {align}\n.L{i}: {size} {', '.join(map(str, (*one, 0)))}\n" for i, one in enumerate(some))
            table = "".join(f".quad .L{i}\n" for i in range(len(some)))
            objs.append(t.obj(f"{name}.s", f'.section .rodata.str{width}.{align},"aMS",@progbits,{width}\n{text}.data\n{table}'
                              + RET * (name == "a")))
        t.ld("ab.o", "-r", "-O2", *objs)
        for inputs in objs, ["ab.o"]:
            elf = t.elf(t.ld("p", "-O2", *inputs))
            home, data = elf.section(".rodata"), elf.content(".rodata")
            for string, (address,) in zip(strings, struct.iter_unpack("<Q", elf.content(".data")), strict=True):
                at = address - home["sh_addr"]
                found = tuple(int.from_bytes(data[k:k + width], "little") for k in range(at, at + (len(string) + 1) * width, width))
                expect((found, address % align), ((*string, 0), 0), f"a string of {width}-byte characters aligned to {align}")
            if t.npkld and width == align:
                there = set(strings)
                whole = there - {one[k:] for one in there for k in range(1, len(one) + 1)}
                expect(len(data), sum((len(one) + 1) * width for one in whole), f"size for {width}-byte characters")


@case
def sections_that_share_their_bytes(t):
    """Two mergeable sections may lie in the same bytes of a file, one of strings and one of constants."""
    a = t.obj("a.s", '.section .rodata.str1.1,"aMS",@progbits,1\n.LA: .string "abc"\n.LC: .string "def"\n'
              '.section .rodata.cst8,"aM",@progbits,8\n.LB: .ascii "12345678"\n.data\n.quad .LA, .LB, .LC + 1\n' + RET)
    whole, elf = bytearray((t.dir / a).read_bytes()), t.elf(a)
    strings, constant = elf.section(".rodata.str1.1"), elf.section(".rodata.cst8")
    header = int.from_bytes(whole[40:48], "little") + elf.shdrs.index(constant) * 64
    struct.pack_into("<Q", whole, header + 24, strings["sh_offset"])
    front = t.obj("front.s", '.section .rodata.str1.1,"aMS",@progbits,1\n.string "something in front"\n')
    elf = t.elf(t.ld("p", front, t.file("b.o", bytes(whole))))
    home, data = elf.section(".rodata"), elf.content(".rodata")
    places = [address - home["sh_addr"] for (address,) in struct.iter_unpack("<Q", elf.content(".data"))]
    expect([data[at:at + size] for at, size in zip(places, (4, 8, 3), strict=True)], [b"abc\0", b"abc\0def\0", b"ef\0"], "what the addresses lead to")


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


@case(differs={"lld": "refuses it, as no string stands there"})
def labels_at_the_end_of_constants(t):
    """A label behind the last string or constant stays there. The sections are left as they are."""
    third = 5 if t.npkld else 7  # GNU ld joins equal ones all the same, and the table gets shorter
    table = f'.section .rodata.cst8,"aM",@progbits,8\nfirst: .quad 5, 6, {third}\nlast:\n'
    text = STRINGS + 'word: .string "ab"\n.string "cd"\nend:\n'
    a = t.obj("a.s", RET + "lea last(%rip), %rax\nlea end(%rip), %rax\nlea first(%rip), %rax\nlea word(%rip), %rax\n" + table + text)
    elf = t.elf(t.ld("p", a, "--gc-sections"))
    code = elf.section(".text")
    fields = [elf.section_bytes(code)[at + 3:at + 7] for at in range(1, 29, 7)]
    last, end, first, word = (code["sh_addr"] + 1 + 7 * (i + 1) + int.from_bytes(field, "little", signed=True)
                              for i, field in enumerate(fields))
    expect((last - first, end - word), (24, 6), "the distances from the first ones to the ends")
    at = elf.vaddr_to_foff(first)
    expect(elf.data[at:at + 24], struct.pack("<3Q", 5, 6, third), "the table")


@case(differs={"lld": "refers to the string at the start of the output section"})
def descriptions_of_unused_strings(t):
    """With --gc-sections debug information keeps no string. What it says about one that's gone must not lead to another."""
    a = t.obj("a.s", RET + "lea used(%rip), %rax\n" + STRINGS + 'used: .string "used"\nidle: .string "idle"\n'
                     + ".section .debug_about\n.quad .rodata.str1.1 + 5, idle, .rodata.str1.1, used\n")
    elf = t.elf(t.ld("p", a, "--gc-sections"))
    found = [elf.vaddr_to_foff(address) for address in struct.unpack("<4Q", elf.content(".debug_about"))]
    strings = [elf.data[at:at + 5] if at else None for at in found]
    kept = [b"idle\0"] * 2 if t.linker == "bfd" else [None] * 2  # GNU ld keeps or drops a section whole
    expect(strings, kept + [b"used\0"] * 2, "what the fields lead to")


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


def unmarked(elf):
    """The stubs, and the places where slots lead to at first, that don't begin with ENDBR64."""
    mark, places = bytes.fromhex("f30f1efa"), []
    for name in (".plt", ".plt.got", ".plt.sec", ".iplt"):
        if name in elf.section_names():
            code, start = elf.content(name), elf.section(name)["sh_addr"]
            places += [start + at for at in range(16 * (name == ".plt"), len(code), 16)]
    for slot, kind, _, _ in elf.relocs(".rela.plt"):
        if kind == R_X86_64_JUMP_SLOT:
            places.append(struct.unpack_from("<Q", elf.data, elf.vaddr_to_foff(slot))[0])
    return [hex(at) for at in places if elf.data[elf.vaddr_to_foff(at):][:4] != mark]


@case
def stubs_for_branch_tracking(t):
    """If the output says that each indirect jump leads to an ENDBR64, that holds for the stubs too."""
    there = "int called(int x){ return x + 1; } int held(int x){ return x * 2; } int once(int x){ return x - 3; }"
    t.link("libl.so", t.obj("l.c", there, "-fPIC", "-fcf-protection=full"), "-shared")
    main = """
        #include <stdio.h>
        int called(int), held(int), once(int);
        static int five(void){ return 5; }
        static void *choose(void){ return five; }
        int chosen(void) __attribute__((ifunc("choose")));
        int (*volatile pointer)(int) = held;
        int main(void){ printf("%d %d %d %d %d", called(1), held(2), pointer(3), once(4), chosen()); return 0; }"""
    # The C library's objects say it on some systems only.
    claim = "-Wl,-z,force-ibt" if t.linker == "lld" else "-Wl,-z,ibt"
    for kind, code in (("-pie", "-fPIC"), ("-no-pie", "-fno-pic")):
        a = t.obj("a.c", main, "-fcf-protection=full", code)
        for binding in ("now", "lazy"):
            elf = t.elf(t.link("p", a, "libl.so", kind, claim, f"-Wl,-z,{binding}"))
            t.prints("p", "2 4 6 1 5")
            expect(properties(elf)[0xC0000002] & 1, 1, f"the claim with {kind} and {binding}")
            expect(unmarked(elf), [], f"places without the mark with {kind} and {binding}")


@case
def branch_tracking_needs_every_object(t):
    """One object that doesn't say it is enough for an output without the claim, and with plain stubs."""
    marked = t.obj("a.s", property_note(3) + ".globl f\nf: call there@PLT")
    plain = t.obj("b.s", property_note(2) + "nop")
    elf = t.elf(t.ld("a.so", "-shared", marked))
    expect((properties(elf)[0xC0000002], unmarked(elf)), (3, []), "claims and unmarked stubs")
    expect(len(elf.content(".plt.sec")), 16, "size of .plt.sec")
    elf = t.elf(t.ld("b.so", "-shared", marked, plain))
    expect((properties(elf)[0xC0000002], ".plt.sec" in elf.section_names()), (2, False), "claims and .plt.sec")
    if t.linker != "lld":
        elf = t.elf(t.ld("c.so", "-shared", "-z", "ibtplt", marked, plain))
        expect((properties(elf)[0xC0000002], unmarked(elf)), (2, []), "claims and unmarked stubs with -z ibtplt")


@case
def objects_without_protection_are_reported(t):
    """-z cet-report names the objects because of which the output can't claim something."""
    full = t.obj("full.s", property_note(3) + RET)
    half = t.obj("half.s", property_note(1) + "nop")
    none = t.obj("none.s", "nop")
    for how in ("none", "warning", "error"):
        r = t.ld_try("-o", "p", "-z", f"cet-report={how}", full, half, none)
        expect(r.rc, int(how == "error"), f"exit code with {how}")
        named = [name for name in (full, half, none) if name in r.err]
        expect(named, [] if how == "none" else [half, none], f"objects with {how}")
    if t.npkld:
        expect_in("half.o: object doesn't have the properties that an option asks for: SHSTK", r.err)
        expect_in("none.o: object doesn't have the properties that an option asks for: IBT and SHSTK", r.err)
        # What an option claims is nobody's fault.
        r = t.ld_try("-o", "p", "-z", "cet-report=error", "-z", "shstk", full, half)
        expect((r.rc, r.err), (0, ""), "with -z shstk")
        r = t.ld_try("-o", "p", "-z", "cet-report=error", "-z", "shstk", "-z", "ibt", full, none)
        expect((r.rc, r.err), (0, ""), "with -z shstk and -z ibt")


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


def cross_references(text):
    """The table of --cref: the files of each symbol, in the order of the lines."""
    lines = text.split("\nCross Reference Table\n\nSymbol" + " " * 44 + "File\n")[1].split("\n")
    table = {}
    for line in lines[:lines.index("")]:
        name = line[:50].rstrip() or name
        if line[49:50].strip():  # it's longer than the column
            name = line.rsplit(" ", 1)[0]
        table.setdefault(name, []).append(line[len(name) if line[0] != " " else 0:].strip())
    return table


@case
def cross_reference_table(t):
    """--cref tells for each symbol which file defines it, and then which others have it."""
    long_name = "a_name_that_is_longer_than_the_column_of_the_files"
    a = t.obj("a.cc", f"""namespace ns {{ int twice(int); }}
        extern "C" {{ int {long_name}(); extern int shared, absent __attribute__((weak)); int from_library(); void _start(); }}
        void _start() {{ ns::twice({long_name}() + shared + from_library() + (&absent != 0)); }}""", "-fno-pie")
    b = t.obj("b.cc", f"""namespace ns {{ int twice(int x) {{ return 2 * x; }} }} static int own = 5;
        extern "C" {{ int shared = 3; int {long_name}() {{ return own; }} int unused() {{ return 1; }} }}""", "-fno-pie")
    c = t.obj("c.c", "extern int shared; int zebra(void) { return shared; }")
    t.ld("libs.so", "-shared", t.obj("s.c", "int from_library(void) { return 1; } int more(void) { return 2; }", "-fpic"))
    expected = {"_start": ["a.o"], "absent": ["a.o"], long_name: ["b.o", "a.o"], "from_library": ["libs.so", "a.o"],
                "ns::twice(int)": ["b.o", "a.o"], "shared": ["b.o", "a.o", "c.o"], "unused": ["b.o"], "zebra": ["c.o"]}
    if t.linker == "lld":
        del expected["absent"]
    r = t.must([t.ld_path, "-o", "p", a, b, c, "libs.so", "--cref"])
    table = cross_references(r.out)
    if t.linker == "bfd":  # lists the names of libraries as well
        table = {name: files for name, files in table.items() if name in expected}
        table["shared"].sort()
        expected["shared"].sort()
    expect(table, expected, "table")
    if t.linker != "lld":  # keeps the order of the inputs
        expect(list(table), sorted(expected), "order")
    r = t.must([t.ld_path, "-o", "p", a, b, c, "libs.so", "--cref", "--no-demangle", "-Map=p.map"])
    expect(r.out, "", "standard output")
    table = cross_references((t.dir / "p.map").read_text())
    expect(table["_ZN2ns5twiceEi"], ["b.o", "a.o"], "table behind the map, with --no-demangle")
    if t.npkld:
        r = t.must([t.ld_path, "-r", "-o", "j.o", c, a, "--cref"])
        expect(cross_references(r.out)["shared"], ["c.o", "a.o"], "table of a joined object")
        expect(t.must([t.ld_path, "-o", "p", a, b, "libs.so", "--cref", "--no-cref"]).out, "", "with --no-cref")


@case
def cross_references_of_unused_library(t):
    """--cref leaves out libraries that --as-needed leaves out."""
    a = t.obj("a.s", ".globl _start, given\n_start: ret\n given: ret\n")
    t.ld("libs.so", "-shared", t.obj("s.s", ".globl given, other\n given: ret\n other: ret\n"))
    r = t.must([t.ld_path, "-o", "p", a, "--as-needed", "libs.so", "--cref"])
    expect(cross_references(r.out)["given"], ["a.o"], "files")
    # Libraries that are used count, whatever they do with a symbol.
    t.ld("libt.so", "-shared", t.obj("t.s", ".globl asks\n asks: ret\n .data\n .quad given, other\n"))
    b = t.obj("b.s", ".globl _start, given\n_start: jmp asks@PLT\n jmp other@PLT\n given: ret\n")
    r = t.must([t.ld_path, "-o", "p", b, "libs.so", "libt.so", "--cref"])
    table = cross_references(r.out)
    expect((table["asks"], table["other"][0]), (["libt.so", "b.o"], "libs.so"), "files of what libraries have")
    if t.linker != "lld":  # never lists libraries that refer to something
        expect(sorted(table["given"]), ["b.o", "libs.so", "libt.so"], "files of what the program has")
        expect(sorted(table["other"]), ["b.o", "libs.so", "libt.so"], "files of what a library has")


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


# --- relocations that stay ---------------------------------------------------

R_64, R_PC32, R_PLT32, R_32, R_32S, R_GOTTPOFF, R_TPOFF32, R_PC64 = 1, 2, 4, 10, 11, 22, 23, 24


@case
def relocations_stay_on_request(t):
    """--emit-relocs keeps the relocations of every section beside it, with their new places."""
    t.obj("a.s", """
        .globl _start
        _start: call f
        movq $table+8, %rax
        movl inner(%rip), %eax
        .section .data.a,"aw"
        .globl table
        table: .quad f, _start+1
        inner: .long 5
        .section .debug_info,"",@progbits
        .quad f
        """)
    t.obj("b.s", ".globl f\nf: jmp .Lb\n.section .text.b,\"ax\"\nnop\n.Lb: ret\n.data\n.byte 1\n.p2align 3\nown: .quad own")
    plain = t.elf(t.ld("p", "a.o", "b.o"))
    expect([n for n in plain.section_names() if n.startswith(".rela")], [], "relocations without the option")
    elf = t.elf(t.ld("q", "-q", "a.o", "b.o"))
    for name in (".text", ".data", ".debug_info"):
        expect(elf.content(name), plain.content(name) if name != ".debug_info" else elf.content(name), f"contents of {name}")
        sh = elf.section(".rela" + name)
        expect((sh["sh_type"], sh["sh_flags"], sh["sh_addr"], sh["sh_entsize"]), (4, 0x40, 0, 24), f"header of .rela{name}")
        expect((elf.shdrs[sh["sh_info"]]["name"], elf.shdrs[sh["sh_link"]]["name"]), (name, ".symtab"), f"sections of .rela{name}")
    at_b = elf.sym("f")["value"] - elf.section(".text")["sh_addr"]
    expect(sorted(elf.kept_relocs(".text"))[:3],
           [(1, R_PLT32, "f", -4), (8, R_32S, "table", 8), (14, R_PC32, ".data", 12)], "about .text")
    expect([r[:3] for r in elf.kept_relocs(".text") if r[0] > at_b], [(at_b + 1, R_PC32, ".text")], "about f")
    expect(sorted(elf.kept_relocs(".data")),
           [(0, R_64, "f", 0), (8, R_64, "_start", 1), (32, R_64, ".data", 32)], "about .data")
    expect(elf.kept_relocs(".debug_info"), [(0, R_64, "f", 0)], "about .debug_info")
    t.ld("q2", "--emit-relocs", "a.o", "b.o")
    expect((t.dir / "q2").read_bytes() == (t.dir / "q").read_bytes(), True, "the same by its long name")


def move_image(data, by):
    """Move a program that is linked for a fixed address, by nothing but the relocations that it
    keeps, as a kernel does that chooses its place at random."""
    elf, data = Elf(data), bytearray(data)
    for sh in elf.shdrs[1:]:
        about = elf.shdrs[sh["sh_info"]]
        if sh["sh_type"] != 4 or not about["sh_flags"] & SHF_ALLOC:
            continue
        syms = elf.symbols()
        for place, info, _ in struct.iter_unpack("<QQq", elf.section_bytes(sh)):
            at = place - about["sh_addr"] + about["sh_offset"]
            form = {R_64: "<Q", R_32: "<I", R_32S: "<i"}.get(info & 0xFFFFFFFF)
            if form and syms[info >> 32]["shndx"] not in (SHN_UNDEF, SHN_ABS):
                struct.pack_into(form, data, at, struct.unpack_from(form, data, at)[0] + by)
    for i, p in enumerate(elf.phdrs):
        struct.pack_into("<QQ", data, elf.e_phoff + 56 * i + 16, p["p_vaddr"] + by, p["p_paddr"] + by)
    struct.pack_into("<Q", data, 24, elf.e_entry + by)
    return bytes(data)


@case
def a_program_can_be_moved_by_its_relocations(t):
    """Together the kept relocations name every address in the image, so that it runs elsewhere."""
    flags = ["-O2", "-fno-pic", "-fno-pie", "-ffreestanding", "-fno-stack-protector", "-fcf-protection=none"]
    t.obj("a.c", """
        extern const char *const words[]; extern int (*const steps[])(int); int pick(int);
        int count = 3; int *where = &count; static int hidden = 4; int *there[2] = {&hidden, &hidden + 1};
        static long call(long n, long a, const void *b, long c) {
            long r; __asm__ volatile("syscall" : "=a"(r) : "a"(n), "D"(a), "S"(b), "d"(c) : "rcx", "r11", "memory"); return r; }
        static void say(const char *w) { long n = 0; while (w[n]) n++; call(1, 1, w, n); }
        void start(void) {
            for (int i = 0; i < *where; i++) say(words[i]);
            int v = 1;
            for (int i = 0; i < *there[0]; i++) v = steps[i](v) + pick(i);
            say("done\\n");
            call(60, v - 21 + (there[1] - &hidden - 1), 0, 0);
        }
        __asm__(".globl _start\\n_start: and $-16, %rsp\\n call start");
        """, *flags)
    t.obj("b.c", """
        const char *const words[] = {"moved ", "and ", "done\\n"};
        static int twice(int v) { return 2 * v; } static int more(int v) { return v + 1; }
        int (*const steps[])(int) = {twice, more, twice, more};
        int pick(int i) { switch (i) { case 0: return 1; case 1: return 2; case 2: return more(3);
                          case 3: return 4; case 4: return twice(9); case 5: return 77; default: return 0; } }
        """, *flags, "-fno-inline", "-fno-tree-switch-conversion", "--param=case-values-threshold=2")
    t.prints(t.ld("p", "-q", "a.o", "b.o"), "moved and done\ndone")
    absolute = sum(r[1] in (R_64, R_32, R_32S) for name in (".text", ".rodata", ".data") for r in t.elf("p").kept_relocs(name))
    expect(absolute > 20, True, f"{absolute} addresses to be changed")
    t.program("moved", move_image((t.dir / "p").read_bytes(), 0x12340000))
    t.prints("moved", "moved and done\ndone")


@case(differs={"lld": "keeps the type of a load from the GOT for what isn't one any more"})
def rewritten_loads_have_other_relocations(t):
    """Where the linker rewrote an instruction, the relocation is about the new one."""
    a = t.obj("a.s", """
        .globl _start
        _start: xorl %edi, %edi
        movq v@GOTPCREL(%rip), %rax
        cmpq v@GOTPCREL(%rip), %rax
        setne %dil
        movq $v, %rbx
        testq %rbx, v@GOTPCREL(%rip)
        sete %cl
        orb %cl, %dil
        call *f@GOTPCREL(%rip)
        jmp *g@GOTPCREL(%rip)
        .globl f, g
        f: ret
        g: movl $60, %eax
        syscall
        .data
        .quad 0
        .globl v
        v: .quad 0
        """)
    t.prints(t.ld("p", "-q", a), "")
    elf = t.elf("p")
    kept = elf.kept_relocs(".text")
    expect([(kind, about, add) for _, kind, about, add in kept[1:]],
           [(R_32S, "v", 0), (R_32S, "v", 0), (R_32S, "v", 0), (R_PC32, "f", -4), (R_PC32, "g", -4)], "relocations")
    expect(kept[0][1:] in ((R_PC32, "v", -4), (R_32S, "v", 0)), True, f"{kept[0]} is about lea or mov")
    code = elf.content(".text")
    expect(code[kept[-1][0] - 1], 0xE9, "the jump before its field")
    t.program("moved", move_image((t.dir / "p").read_bytes(), 0x12340000))
    t.prints("moved", "")


@case(differs={"lld": "keeps the types of the long forms", "bfd": "keeps the types of the long forms"})
def rewritten_thread_locals_have_other_relocations(t):
    """What is left of a thread-local access is an offset, or the place of a slot that holds one."""
    source = """
        __thread int here = 5; static __thread int own = 6; extern __thread int there;
        int *a(void) { return &here; } int *b(void) { return &own; } int *c(void) { return &there; }
        """
    t.obj("m.c", """
        #include <stdio.h>
        int *a(void); int *b(void); int *c(void); int main(void) { printf("%d %d %d\\n", *a(), *b(), *c()); return 0; }""")
    t.obj("there.c", "__thread int before = 1; __thread int there = 7;")
    t.link("libthere.so", t.obj("shared.c", "__thread int before = 1; __thread int there = 7;", "-fPIC"), "-shared")
    for dialect in ("gnu", "gnu2"):
        t.obj("a.c", source, "-O1", "-fPIC", "-ftls-model=global-dynamic", f"-mtls-dialect={dialect}")
        t.obj("l.c", "static __thread int x[2] = {1, 2}; int *d(int i) { return &x[i]; }", "-O1", "-fPIC",
              "-ftls-model=local-dynamic", f"-mtls-dialect={dialect}")
        for name, args in (("static", ["-static", "there.o"]), ("dynamic", ["libthere.so"])):
            t.prints(t.link("p", "m.o", "a.o", "l.o", *args, "-Wl,-q"), "5 6 7")
            elf = t.elf("p")
            found = {(about, kind) for _, kind, about, _ in elf.kept_relocs(".text") if about in ("here", "own", "there", "x")}
            expect(found, {("here", R_TPOFF32), ("own", R_TPOFF32), ("x", R_TPOFF32),
                           ("there", R_TPOFF32 if name == "static" else R_GOTTPOFF)}, f"{dialect}, {name}")
            expect([r for r in elf.relocs(".rela.text") if r[2] in ("__tls_get_addr", "_TLS_MODULE_BASE_")], [], "calls that are gone")


@case
def kept_relocations_bring_their_symbols(t):
    """A symbol that a kept relocation refers to stays, whatever -x and --gc-sections say."""
    t.obj("a.s", """
        .globl _start
        _start: leaq .Lword(%rip), %rax
        leaq word(%rip), %rax
        movl $absent, %eax
        .weak absent
        .section .text.unused,"ax"
        unused: leaq other(%rip), %rax
        .section .rodata.str1.1,"aMS",@progbits,1
        .Lword: .string "one"
        word: .string "two"
        other: .string "three"
        .section .debug_info,"",@progbits
        .long 1
        .quad unused, _start
        """)
    for flag in ("-x", "-X", "--discard-none"):
        elf = t.elf(t.ld("p", "-q", flag, "--gc-sections", "a.o"))
        expect([r[1:] for r in elf.kept_relocs(".text")],
               [(R_PC32, ".Lword", -4), (R_PC32, "word", -4), (R_32, "absent", 0)], f"relocations with {flag}")
        expect(elf.sym("absent")["shndx"], SHN_UNDEF, "the absent one")
        # GNU ld and ld.lld leave one of no type for what was dropped.
        expect([r for r in elf.kept_relocs(".debug_info") if r[1]], [(12, R_64, "_start", 0)], "about .debug_info")
    elf = t.elf(t.ld("p", "-q", "-S", "a.o"))
    expect([n for n in elf.section_names() if "debug" in n], [], "nothing about debug information with -S")


@case(differs={"lld": "keeps none about .eh_frame"})
def unwind_records_keep_their_relocations(t):
    """The records of .eh_frame move one by one, and their relocations with them."""
    body = """
        .cfi_startproc
        .cfi_personality 0x1b, person
        nop
        ret
        .cfi_endproc
        """
    t.obj("a.s", f".globl _start\n_start: {body}.section .text.no,\"ax\"\nno: {body}")
    t.obj("b.s", f".globl person\nperson: ret\n.globl f\nf: {body}")
    elf = t.elf(t.ld("p", "-q", "--gc-sections", "-u", "f", "a.o", "b.o"))
    kept = [r for r in elf.kept_relocs(".eh_frame") if r[1]]
    text = elf.section(".text")["sh_addr"]
    expect([r[1:3] for r in kept], [(R_PC32, "person"), (R_PC32, ".text"), (R_PC32, ".text")], "relocations")
    expect([r[3] for r in kept[1:]], [0, elf.sym("f")["value"] - text], "the two functions that are left")


@case(differs={"lld": "takes 1 for the size of pages with -n"})
def firmware_modules(t):
    """EDK2 links the modules of UEFI firmware like this. Another program makes PE files of them, by
    the relocations that they keep."""
    t.obj("m.c", """
        extern int other(int); extern const char *names[3]; extern int zero[100]; extern int ext;
        int *p = &ext; static int (*table[])(int) = { other, other };
        __attribute__((ms_abi)) int _ModuleEntryPoint(void *h, void *s) {
            zero[3] = names[1][0]; return other(zero[3]) + *p + table[zero[4] & 1](3) + ext; }""",
          "-Os", "-fpie", "-ffunction-sections", "-fdata-sections", "-fno-asynchronous-unwind-tables", "-mno-red-zone")
    t.obj("n.c", """
        const char *names[3] = { "one", "two", "three" }; int zero[100]; int ext = 5;
        int other(int x) { return x + ext; } int unused(int x) { return x * 3; }""",
          "-Os", "-fpie", "-ffunction-sections", "-fdata-sections", "-fno-asynchronous-unwind-tables", "-mno-red-zone")
    t.ar("lib.a", "m.o", "n.o")
    t.file("module.lds", """SECTIONS {
        . = PECOFF_HEADER_SIZE;
        .text : ALIGN(CONSTANT(COMMONPAGESIZE)) { *(.text .text.*) *(.rodata .rodata.*) *(.got .got.*) }
        .data ALIGN(ALIGNOF(.text)) : ALIGN(CONSTANT(COMMONPAGESIZE)) { *(.data .data.*) *(.bss .bss.*) }
        .eh_frame ALIGN(CONSTANT(COMMONPAGESIZE)) : { KEEP (*(.eh_frame)) }
        .rela (INFO) : { *(.rela .rela.*) }
        /DISCARD/ : { *(.note.*) *(.interp) *(.dynsym) *(.dynstr) *(.dynamic) *(.hash .gnu.hash) *(.comment) *(COMMON) } }""")
    elf = t.elf(t.ld("m.dll", "-n", "-q", "-pie", "--gc-sections", "-z", "common-page-size=0x40", "--oformat=elf64-x86-64",
                     "--entry", "_ModuleEntryPoint", "-u", "_ModuleEntryPoint", "--defsym=PECOFF_HEADER_SIZE=0x228",
                     "-T", "module.lds", "--start-group", "lib.a", "--end-group"))
    code, data = elf.section(".text"), elf.section(".data")
    expect((code["sh_addr"], data["sh_addr"] % 0x40, data["sh_addr"] < 0x1000), (0x240, 0, True), "addresses")
    addresses = [r for r in elf.kept_relocs(".data") if r[1] == R_64]
    loader = {place - data["sh_addr"]: add for place, _, _, add in elf.relocs(".rela")}
    expect((len(addresses), sorted(loader)), (6, sorted(r[0] for r in addresses)), "places of addresses")
    for at, value in loader.items():
        expect(struct.unpack_from("<Q", elf.content(".data"), at)[0], value, f"address at {at:#x} of .data")
    expect("unused" in [s["name"] for s in elf.symbols()], False, "the unused function")


@case(differs={"lld": "leaves out what the loader will write anyway"})
def moving_images_keep_relocations_too(t):
    """In a PIE or a library, what the linker is told stands beside what it tells the loader."""
    a = t.obj("a.c", """
        #include <stdio.h>
        extern int far; int near = 1; int *both[] = {&far, &near}; int g(void);
        int main(void) { printf("%d\\n", *both[0] + *both[1] + g()); return 0; }""", "-fPIC", "-O1")
    b = t.obj("b.c", "int far = 20; int h(void) { return 300; } int g(void) { return h(); }", "-fPIC", "-O1")
    t.link("libb.so", b, "-shared", "-Wl,-q")
    lib = t.elf("libb.so")
    expect([r[1:] for r in lib.kept_relocs(".text") if r[2] == "h"], [(R_PLT32, "h", -4)], "a call by a stub")
    t.prints(t.link("p", a, "libb.so", "-pie", "-Wl,-q"), "321")
    elf = t.elf("p")
    expect(sorted(r[2:] for r in elf.kept_relocs(".data.rel.ro" if ".rela.data.rel.ro" in elf.section_names() else ".data")
                  if r[2] in ("far", "near")), [("far", 0), ("near", 0)], "relocations of the table")
    expect(".rela.dyn" in elf.section_names(), True, "the loader has its own")


@case(differs={"lld": "refuses the two together", "bfd": "refuses them if a local symbol has to stay"})
def stripped_images_keep_what_relocations_need(t):
    """With -s and --emit-relocs only those symbols stay that a relocation refers to."""
    a = t.obj("a.s", """
        .globl _start
        _start: call f
        lea named(%rip), %rax
        .globl f, g
        f: ret
        g: ret
        .section .rodata.str1.1,"aMS",@progbits,1
        named: .string "x"
        unnamed: .string "y"
        """)
    elf = t.elf(t.ld("p", "-q", "-s", a))
    expect(elf.sym_names(), ["f", "named"], "symbols")
    expect([r[1:] for r in elf.kept_relocs(".text")], [(R_PLT32, "f", -4), (R_PC32, "named", -4)], "relocations")


@case
def relocations_of_other_outputs(t):
    """An object made with -r has relocations anyway, and a flat image has no place for any."""
    a = t.obj("a.s", ".globl _start\n_start: call f\n.globl f\nf: ret")
    t.ld("r1", "-r", a)
    t.ld("r2", "-r", "-q", a)
    expect((t.dir / "r1").read_bytes() == (t.dir / "r2").read_bytes(), True, "the same object with and without")
    if t.npkld:  # the others mostly say nothing and leave them out
        t.refused(t.ld_try("-q", "--oformat=binary", "-o", "p", a), "NPKLD-CLI-007", "a flat image has no place")
