"""In which order the sections of the inputs stand, if an option says so."""

import os
import struct

from cases_folding import clang
from harness import DT_NEEDED, case, expect, expect_in, expect_not_in
from tool_paths import LLVM_BIN

FEW = {"bfd": "has no such option"}
GNU = {"lld": "has no such option"}
# A section of its own for each name, with the name's place in the list as first byte.
HEAD = '.section {0},"{1}"\n{2}: .byte {3}, 0, 0, 0\n'


def sections(*rows):
    """Assembly for (section, flags, symbol) rows, and _start in .text."""
    return ".text\n.globl _start\n_start: .byte 0xc3, 0, 0, 0\n" + "".join(HEAD.format(*row, i + 1) for i, row in enumerate(rows))


CODE = sections((".text.a", "ax", "a"), (".text.b", "ax", "b"), (".text.c", "ax", "c"), (".text.d", "ax", "d"),
                (".text.unlikely.u", "ax", "u"), (".text.hot.h", "ax", "h"), (".rodata.p", "a", "p"), (".rodata.q", "a", "q"),
                (".data.x", "aw", "x"), (".data.y", "aw", "y")) + ".globl a, b, q\n.comm z1, 8\n.comm z2, 8\n"


def order(elf, section=".text"):
    """The symbols of a section by their addresses."""
    names = [s for s in elf.symbols() if s["name"] and s["type"] != 3 and s["shndx"] < len(elf.shdrs)
             and elf.shdrs[s["shndx"]]["name"] == section and s["name"] not in ("_edata", "_end", "__bss_start", "etext", "edata")]
    return " ".join(s["name"] for s in sorted(names, key=lambda s: s["value"]))


# --- by name -----------------------------------------------------------------

@case(differs=FEW)
def sections_in_the_order_of_a_list(t):
    """--symbol-ordering-file: what holds the symbols it names comes first in its output section."""
    a = t.obj("a.s", CODE)
    t.file("order.txt", "# the hot ones\nh\n   c  \n\nq\nz2\ny\na\nc\n")
    plain = t.elf(t.ld("p", a))
    expect([order(plain, n) for n in (".rodata", ".data")], ["p q", "x y"], "the usual order")
    for args in (["--symbol-ordering-file=order.txt"], ["--symbol-ordering-file", "order.txt", "--gc-sections", "-u", "a", "-u", "q"]):
        r = t.must([t.ld_path, "-o", "p", a, *args])
        elf = t.elf(t.sound("p"))
        if "-u" in args:
            expect([order(elf, n) for n in (".text", ".rodata")], ["a _start", "q"], "what is left")
            if t.npkld:
                expect(t.must([t.ld_path, "-o", "p", a, *args, "--print-symbol-order=-"]).out, "q\na\n", "the list of what is left")
            continue
        rest = "u _start b d" if t.npkld else "_start b d u"
        expect(order(elf), f"h c a {rest}", "order of the code")
        expect([order(elf, n) for n in (".rodata", ".data", ".bss")], ["q p", "y x", "z2 z1"], "order of the data")
        if t.npkld:
            expect(r.err, "", "nothing is said")
    expect(elf.sym("a")["value"] % 4, 0, "alignment")


@case(differs=FEW)
def names_in_a_list_that_nothing_has(t):
    """A name that isn't there gets a warning, unless --no-warn-symbol-ordering is given."""
    a = t.obj("a.s", CODE + ".globl elsewhere\ncall elsewhere\n.weak elsewhere\n.long _end - .\n")
    t.file("order.txt", "b\nnobody\nelsewhere\n")
    r = t.must([t.ld_path, "-o", "p", "--symbol-ordering-file=order.txt", a])
    expect_in("nobody", r.err, "warnings")
    expect_in("elsewhere", r.err, "warnings")
    if t.npkld:
        expect_in("NPKLD-SYM-012 [Warning] an option names a symbol that isn't defined: order.txt:2: nobody", r.err, "warnings")
    for args in (["--no-warn-symbol-ordering"], ["--warn-symbol-ordering", "--no-warn-symbol-ordering"]):
        expect(t.must([t.ld_path, "-o", "p", "--symbol-ordering-file=order.txt", *args, a]).err, "", f"warnings with {args}")
    r = t.must([t.ld_path, "-o", "p", "--symbol-ordering-file=order.txt", "--no-warn-symbol-ordering", "--warn-symbol-ordering", a])
    expect_in("nobody", r.err, "the last one counts")
    if t.npkld:
        for name, args in ("_end", []), ("mine", ["--defsym=mine=4"]):
            t.file("order.txt", f"{name}\nb\n")
            r = t.must([t.ld_path, "-o", "p", "--symbol-ordering-file=order.txt", a, *args])
            expect(r.err, "", f"warnings about {name}, which the linker defines")
    t.refused(t.ld_try("-o", "p", "--symbol-ordering-file=nowhere.txt", a), "NPKLD-CLI-004", "nowhere.txt")


@case(differs=FEW)
def local_names_in_a_list(t):
    """A name in a list means all local symbols that are called so."""
    a, b = (t.obj(f"{n}.s", f'.section .text.1,"ax"\nfirst{n}: nop\n.section .text.2,"ax"\nhelper: nop\n{n}2: nop\n'
                            ".text\n.weak _start\n_start: ret\n") for n in "ab")
    t.file("order.txt", "helper\n")
    elf = t.elf(t.ld("p", "--symbol-ordering-file=order.txt", a, b))
    names = [n for n in order(elf).split() if n != "helper"]
    expect(names[:2], ["a2", "b2"], "what comes first")
    t.file("order.txt", "a2\nfirsta\nhelper\n")
    elf = t.elf(t.ld("p", "--symbol-ordering-file=order.txt", a, b))
    names = [n for n in order(elf).split() if n != "helper"]
    expect(names[:3], ["a2", "firsta", "b2"], "a section with two of the names")


@case(differs=FEW)
def order_inside_of_a_script(t):
    """With a linker script, a list orders what each of its statements takes."""
    a = t.obj("a.s", CODE)
    t.file("order.txt", "c\nd\nb\nq\ny\n")
    t.file("p.ld", "SECTIONS { . = 0x400000; .text : { *(.text .text.[ab]) *(.text.*) } .rodata : { *(.rodata.*) } "
                   ". = ALIGN(4096); .data : { *(SORT(.data.*)) } }")
    elf = t.elf(t.ld("p", "-T", "p.ld", "--symbol-ordering-file=order.txt", a))
    expect([order(elf, n) for n in (".text", ".rodata", ".data")], ["b _start a c d u h", "q p", "y x"], "order")


@case(differs={"lld": "lets constructors run in the order of the list", **FEW})
def what_a_list_does_not_move(t):
    """Constructors run in the order of the inputs, and pieces of one function stay together. What describes a
    section stands where that one does."""
    parts = [t.obj(f"a{n}.c", f"""
        int printf(const char *, ...);
        static void run{n}(void) {{ printf("{n} "); }}
        __attribute__((section(".init_array"), used)) static void (*const at{n})(void) = run{n};
        __asm__(".section .init,\\"ax\\"\\ninit{n}: nop\\n.text");""", "-O2", "-ffunction-sections") for n in (1, 2, 3)]
    a = t.obj("a.c", "int puts(const char *); int main(void) { puts(\"main\"); return 0; }", "-ffunction-sections")
    t.file("order.txt", "main\nat3\nat2\nrun3\ninit3\n__do_global_dtors_aux\n")
    elf = t.elf(t.link("p", a, *parts, "-Wl,--symbol-ordering-file=order.txt,--no-warn-symbol-ordering"))
    t.prints("p", "1 2 3 main")
    expect(order(elf).split()[:2], ["main", "run3"], "what comes first")
    expect(order(elf, ".init"), "_init init1 init2 init3", "pieces of a function")
    c = t.obj("c.s", "".join(f'.section .text.{n},"ax"\n{n}: nop; nop\n.section notes.x,"ao",@progbits,.text.{n}\nnote_{n}: .byte {i}\n'
                             for i, n in enumerate("abcd")) + ".text\n.globl _start\n_start: ret\n")
    t.file("order2.txt", "note_a\nd\nb\n")
    elf = t.elf(t.ld("q", "--symbol-ordering-file=order2.txt", c))
    expect(elf.content("notes.x"), bytes([3, 1, 0, 2]), "descriptions")
    d = t.obj("d.s", sections((".text.a", "ax", "a"), (".text.b", "ax", "b")) + '.section .text.m,"axo",@progbits,.text.a\nm: ret\n')
    t.file("calls.txt", "m b 100\na b 1\n")
    t.ld("q", "--call-graph-ordering-file=calls.txt", "--print-symbol-order=got.txt", d)
    expect((t.dir / "got.txt").read_text(), "a\nb\n", "the list without what stands with another section")


@case(differs=FEW)
def order_of_folded_functions(t):
    """A name also means the section that --icf has kept for it."""
    a = t.obj("a.s", '.section .text.a,"ax"\na: nop; ret\n.section .text.b,"ax"\nb: nop; nop; ret\n.section .text.c,"ax"\nc: nop; ret\n'
                     ".text\n.globl _start\n_start: ret\n")
    t.file("order.txt", "b\nc\n_start\n")
    elf = t.elf(t.ld("p", "--icf=all", "--symbol-ordering-file=order.txt", a))
    expect([elf.sym(n)["value"] - elf.section(".text")["sh_addr"] for n in ("b", "a", "c", "_start")], [0, 3, 3, 5], "places")


# --- by calls ----------------------------------------------------------------

@case(differs=FEW)
def order_by_who_calls_whom(t):
    """--call-graph-ordering-file puts a function behind the one that calls it most, and what is called often first."""
    a = t.obj("a.s", CODE)
    t.file("calls.txt", "c a 100\na d 50\n_start b 5\nh b 70\nh q 1000000\n")
    if t.npkld:
        t.file("calls.txt", "# caller callee count\nc a 100\n  a\td 50 # and more\n_start b 5\n\nh b 70\nh q 1000000\n")
    for how in "hfsort", "cdsort":
        elf = t.elf(t.ld("p", "--call-graph-ordering-file=calls.txt", f"--call-graph-profile-sort={how}", a,
                         "--print-symbol-order=got.txt", "--warn-symbol-ordering"))
        # c, a, d: 150 calls for 12 bytes; h, b: 75 for 8; _start: none.
        rest = " u" if how == "hfsort" or t.npkld else ""
        if rest:
            expect(order(elf), "c a d h b _start u", f"order of the code with {how}")
            expect((t.dir / "got.txt").read_text(), "c\na\nd\nh\nb\n_start\n", f"list with {how}")
        expect(order(elf, ".rodata"), "p q", "what no function next to it calls stays")
    usual = order(t.elf(t.ld("q", a)))
    expect(order(t.elf(t.ld("q", "--call-graph-ordering-file=calls.txt", "--call-graph-profile-sort=none", a))), usual, "unsorted")
    # The list is one for --symbol-ordering-file.
    again = t.elf(t.ld("q", "--symbol-ordering-file=got.txt", a))
    if t.npkld:
        expect(order(again), order(elf), "the same order again")


@case(differs={"lld": "adds numbers up until they start at 0 again", **FEW})
def how_functions_are_put_together(t):
    """All calls of one function by another count together. The most frequent ones are looked at first, what
    is called often for its size stands in front, and nothing gets longer than a large page."""
    code = "".join(f'.section .text.{n},"ax"\n{n}: .skip {size}, 0x90\n' for n, size in (
        ("d", 4), ("a", 4), ("b", 4), ("p", 400), ("m", 4), ("q", 4), ("n", 4), ("big1", 1500000), ("big2", 1500000)))
    a = t.obj("a.s", code + ".text\n.globl _start\n_start: ret\n")

    def ordered(calls):
        t.file("calls.txt", calls)
        return order(t.elf(t.ld("p", "--call-graph-ordering-file=calls.txt", "--call-graph-profile-sort=hfsort", a)))
    for calls, first in (("a d 30\nb d 40\na d 30\n", "a d b"), ("a d 10\na b 100\n", "a b d"), ("m p 100\nn q 50\n", "n q m p"),
                         ("big1 big2 100\n", "big2 big1"),
                         ("a b 9223372036854775807\nn q 1\na b 9223372036854775807\nm p 9223372036854775807\n", "a b m p n q")):
        expect(ordered(calls)[:len(first)], first, f"order for {calls!r}")
    # What isn't linked counts for nothing.
    t.file("calls.txt", "a big1 100\nbig1 b 90\nm b 10\n")
    keep = [word for name in ("a", "b", "m") for word in ("-u", name)]
    b = t.obj("b.s", code + ".globl a, b, m\n.text\n.globl _start\n_start: ret\n")
    elf = t.elf(t.ld("p", "--call-graph-ordering-file=calls.txt", "--call-graph-profile-sort=hfsort", "--gc-sections", *keep, b))
    expect(order(elf), "m b _start a", "order without what is left out")


@case(differs=FEW)
def calls_that_are_written_wrongly(t):
    """Lines of a call graph need two names and a number, and names that aren't there get a warning."""
    a = t.obj("a.s", CODE)
    for line in "a b", "a b c", "a b 3 4", "a b -3", "a":
        t.file("calls.txt", f"a b 1\n{line}\n")
        t.refused(t.ld_try("-o", "p", "--call-graph-ordering-file=calls.txt", a), "NPKLD-CLI-001", "calls.txt:2")
    t.file("calls.txt", "a b 1\nnobody b 7\n")
    args = [t.ld_path, "-o", "p", "--call-graph-ordering-file=calls.txt", a]
    expect_in("nobody", t.must(args).err, "warning")
    expect(t.must([*args, "--no-warn-symbol-ordering"]).err, "", "warning")
    t.refused(t.ld_try("-o", "p", "--call-graph-profile-sort=best", a), "NPKLD-CLI-001", "--call-graph-profile-sort")
    t.refused(t.ld_try("-o", "p", "--call-graph-ordering-file=nowhere.txt", a), "NPKLD-CLI-004", "nowhere.txt")


CALLS = ".cg_profile {}, {}, {}\n"
CHAIN = sections((".text.a", "ax", "a"), (".text.b", "ax", "b"), (".text.c", "ax", "c")) + ".globl a, b, c\n"


@case(differs={"bfd": "doesn't look at the profile"})
def order_by_the_profile_in_objects(t):
    """Clang writes down how often functions call each other, if it has a profile. It counts by itself."""
    profiled = CHAIN + CALLS.format("c", "a", 1000) + CALLS.format("_start", "c", 9) + CALLS.format("b", "c", 5)
    a = clang(t, "a.s", profiled)
    how = [] if t.npkld else ["--call-graph-profile-sort=hfsort"]
    elf = t.elf(t.ld("p", a, *how))
    expect(order(elf), "_start c a b", "order")
    expect([n for n in elf.section_names() if "call-graph" in n], [], "the profile isn't in the output")
    expect(order(t.elf(t.ld("p", "--call-graph-profile-sort=none", a))), "_start a b c", "unsorted")
    # A file takes the place of that.
    t.file("calls.txt", "b c 6\na b 3\n")
    expect(order(t.elf(t.ld("p", "--call-graph-ordering-file=calls.txt", a, *how))), "a b c _start", "with a file")
    expect(order(t.elf(t.ld("p", clang(t, "b.s", profiled, "-Wa,--crel,--allow-experimental-crel"), *how))), "_start c a b", "in compact form")
    # A damaged profile is no reason to fail. This one lacks a number.
    whole, sh = bytearray((t.dir / a).read_bytes()), t.elf(a).section(".llvm.call-graph-profile")
    header = int.from_bytes(whole[40:48], "little") + sh["idx"] * 64
    struct.pack_into("<Q", whole, header + 32, 16)
    if t.npkld:
        expect(order(t.elf(t.ld("p", t.file("c.o", bytes(whole))))), "_start a b c", "damaged")
    # A list of names counts more.
    t.file("order.txt", "b\n")
    if t.npkld:
        expect(order(t.elf(t.ld("p", "--symbol-ordering-file=order.txt", a))), "b _start a c", "with a list of names")


@case
def object_with_a_profile(t):
    """What clang makes with -fprofile-use can be linked, alone and in a shared library, and joined with -r."""
    t.file("a.c", """
        int printf(const char *, ...);
        __attribute__((noinline)) int leaf(int x) { __asm__(""); return x * 3; }
        __attribute__((noinline)) int cold(int x) { __asm__(""); return x * 5; }
        __attribute__((noinline)) int mid(int x) { return leaf(x) + leaf(x + 1); }
        int main(int argc, char **argv) {
            int s = 0;
            for (int i = 0; i < 1000; i++) s += mid(i);
            printf("%d\\n", argc > 5 ? cold(s) : s); }""")
    t.file("a.prof", "main:3000:1\n 0: 1\n 2: 1000 mid:1000\n 3: 1\nmid:3000:1000\n 0: 1000 leaf:2000\nleaf:2000:2000\n 0: 2000\n")
    t.must([os.path.join(LLVM_BIN, "clang"), "-O2", "-g1", "-fPIC", "-ffunction-sections", "-fprofile-sample-use=a.prof", "-c", "a.c"])
    expect_in(".rel.llvm.call-graph-profile", " ".join(t.elf("a.o").section_names()), "sections of the object")
    for kind in "-no-pie", "-pie", "-static":
        t.link("p", "a.o", kind)
        t.prints("p", "3000000")
    t.must([t.ld_path, "-r", "-o", "b.o", "a.o"])
    t.link("p", "b.o")
    t.prints("p", "3000000")


# --- by a script -------------------------------------------------------------

@case(differs=GNU)
def script_for_the_start_of_sections(t):
    """--section-ordering-file says with the words of linker scripts what comes first in output sections."""
    a = t.obj("a.s", CODE)
    t.file("first.ld", ".text : { *(.text.c) ; *(.rodata.q) KEEP(*(.text.a)) mark = .; }\n/* data */ .data : { a.o(.data.y) LONG(7) }\n"
                       ".text : { *(SORT(.text.[bd])) }\n")
    elf = t.elf(t.ld("p", "--section-ordering-file=first.ld", a))
    expect(order(elf).replace(" mark", ""), "c q a b d u h _start", "order of the code")
    expect(elf.sym("mark")["value"], elf.sym("b")["value"], "the place between them")
    expect([order(elf, ".rodata"), order(elf, ".data")], ["p", "y x"], "order of the data")
    expect(elf.sym("x")["value"] - elf.sym("y")["value"], 8, "room for the number between them")
    # And for the sections of another script. What stands further up in that keeps its own.
    t.file("p.ld", "SECTIONS { . = 0x400000; .first : { *(.text.c) } .text : { *(.text .text.*) } .rodata : { *(.rodata*) } "
                   ". = ALIGN(4096); .data : { *(.data*) } }")
    elf = t.elf(t.ld("p", "-T", "p.ld", "--section-ordering-file", "first.ld", a))
    expect([order(elf, n) for n in (".first", ".text", ".rodata", ".data")], ["c", "q a b mark d _start u h", "p", "y x"], "order")


@case(differs=GNU)
def script_for_the_start_of_a_real_program(t):
    """The same with a program that has everything a program has."""
    a = t.obj("a.cc", """
        #include <cstdio>
        #include <stdexcept>
        #include <string>
        thread_local int counted = 3; static std::string word = "word";
        __attribute__((noinline)) void fail(int n) { if (n > 2) throw std::runtime_error(word); }
        int main() { try { fail(1); fail(++counted); } catch (std::exception &e) { std::printf("%s %d\\n", e.what(), counted); } }""",
              "-O2", "-ffunction-sections", "-fdata-sections", "-fPIE")
    t.file("first.ld", ".text : { *(.text._Z4faili) *(.text.startup.main) }\n.data : { *(.data.marked) }\n")
    for kind in "-no-pie", "-pie", "-static", "-static-pie":
        elf = t.elf(t.link("p", a, kind, "-Wl,--section-ordering-file=first.ld", cc="g++"))
        t.prints("p", "word 4")
        expect(order(elf).split()[0], "_Z4faili", f"what comes first with {kind}")


@case
def wrong_scripts_for_the_start_of_sections(t):
    """Such a script can only say what stands in sections that are there."""
    a = t.obj("a.s", CODE)
    for text, code, also in ((".mine : { *(.text.c) }", "NPKLD-SCR-019", ".mine"),
                             (".text 0x5000 : { *(.text.c) }", "NPKLD-SCR-002", ".text"),
                             (".text : { *(.text.c) } >ram", "NPKLD-SCR-002", ".text"),
                             ("SECTIONS { .text : { *(.text.c) } }", "NPKLD-SCR-002", "first.ld"),
                             (".text : { *(.text.c)", "NPKLD-SCR-002", "first.ld"),
                             (".text : { nowhere.o(.text.c) }", "NPKLD-CLI-004", "nowhere.o")):
        t.file("first.ld", text)
        t.refused(t.ld_try("-o", "p", "--section-ordering-file=first.ld", a), code, also)
    t.refused(t.ld_try("-o", "p", "--section-ordering-file=nowhere.ld", a), "NPKLD-CLI-004", "nowhere.ld")


# --- by chance ---------------------------------------------------------------

@case(differs=FEW)
def sections_in_any_other_order(t):
    """--shuffle-sections changes the order of the inputs, for finding out what depends on it."""
    a = t.obj("a.s", sections(*((f".text.f{n:02}", "ax", f"f{n:02}") for n in range(40)), (".rodata.p", "a", "p"), (".rodata.q", "a", "q")))
    usual = order(t.elf(t.ld("p", a)))

    def shuffled(*how):
        return order(t.elf(t.ld("p", a, *(f"--shuffle-sections={h}" for h in how))))
    one, two = shuffled("*=1"), shuffled("*=2")
    expect(sorted(one.split()) == sorted(two.split()) == sorted(usual.split()), True, "nothing is lost")
    expect(len({one, two, usual}), 3, "different orders")
    expect(shuffled("*=1"), one, "the same seed again")
    expect(shuffled(".rodata*=1"), usual, "only what the pattern takes")
    expect(shuffled(".text.f0[0-3]=-1"), usual.replace("f00 f01 f02 f03", "f03 f02 f01 f00"), "turned around")
    expect(shuffled(".text.f0[0-3]=-1", ".text.f0[0-3]=-1"), usual, "and back")
    expect(shuffled("*=0") == shuffled("*=0"), False, "seed 0 means any")
    t.file("p.ld", "SECTIONS { . = 0x400000; .text : { *(.text) *(.text.f0*) *(.text.*) } }")
    expect(order(t.elf(t.ld("p", a, "-T", "p.ld", "--shuffle-sections=.text*=-1"))),
           " ".join(["_start", *(f"f{n:02}" for n in (*range(9, -1, -1), *range(39, 9, -1)))]), "turned around in a script")
    for wrong in "5", "*", "*=", "*=x", "=5":
        if t.npkld or wrong != "=5":
            t.refused(t.ld_try("-o", "p", a, f"--shuffle-sections={wrong}"), "NPKLD-CLI-001", "--shuffle-sections")


@case(differs=FEW)
def program_in_any_other_order(t):
    """What the compiler's own objects put around others stays there."""
    a = t.obj("a.cc", """
        #include <cstdio>
        #include <stdexcept>
        struct Noted { Noted(int n) { std::printf("%d ", n); } };
        static Noted first(1);
        __attribute__((init_priority(200))) static Noted early(0);
        int main() { try { throw std::runtime_error("caught"); } catch (std::exception &e) { std::printf("%s\\n", e.what()); } }""",
              "-O2", "-ffunction-sections", "-fdata-sections", "-fPIE")
    for kind in "-no-pie", "-pie", "-static":
        for seed in 1, 2, -1:
            if t.npkld or seed == -2:
                t.link("p", a, kind, f"-Wl,--shuffle-sections=*={seed}", cc="g++")
                t.prints("p", "0 1 caught")
        t.link("p", a, kind, "-Wl,--shuffle-sections=.text*=7", cc="g++")
        t.prints("p", "0 1 caught")
    # Constructors without a number are the ones that mustn't depend on the order.
    many = [t.obj(f"{n}.c", f"int puts(const char *); __attribute__((constructor)) static void f(void) {{ puts(\"{n}\"); }}") for n in "xyz"]
    m = t.obj("m.c", "int main(void) { return 0; }")
    t.link("p", m, *many)
    t.prints("p", "x\ny\nz")
    t.link("p", m, *many, "-Wl,--shuffle-sections=.init_array*=-1")
    t.prints("p", "z\ny\nx")


# --- objects -----------------------------------------------------------------

@case(differs={"lld": "takes no notice of the options", "bfd": "knows only one of the options, and that one works"})
def no_order_for_objects(t):
    """-r leaves the order to the link that follows."""
    a = t.obj("a.s", CODE)
    t.file("order.txt", "a\n")
    t.file("calls.txt", "a b 1\n")
    t.file("first.ld", ".text : { *(.text.c) }\n")
    for option in "--symbol-ordering-file=order.txt", "--call-graph-ordering-file=calls.txt", "--section-ordering-file=first.ld", \
                  "--shuffle-sections=*=1":
        t.refused(t.ld_try("-r", "-o", "b.o", option, a), "NPKLD-CLI-007", option.partition("=")[0])
