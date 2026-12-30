"""Equal functions and constants that are in the output once (--icf)."""

import os
import re
import struct

from harness import case, expect, expect_in
from tool_paths import LLVM_BIN

NONE = {"bfd": "has no such option"}
SAFE = {**NONE, "lld": "folds nothing of objects without a list of used addresses"}
OWN = ("-O2", "-ffunction-sections", "-fdata-sections")  # a section for each function and object
SHT_LLVM_ADDRSIG = 0x6FFF4C03
START = ".text\n.globl _start\n_start: ret\n"


def clang(t, name, source, *flags):
    """An object of clang, which lists the symbols whose address is used."""
    t.file(name, source)
    out = f"{name.rpartition('.')[0]}-clang.o"
    t.must([os.path.join(LLVM_BIN, "clang"), "-c", name, "-o", out, *OWN, *flags])
    return out


def removed(t, out, *args):
    """Link, and return what --print-icf-sections says: {name of a dropped section: name of the one that stays}."""
    said = t.must([t.ld_path, "-o", out, *args, "--print-icf-sections"]).out
    t.sound(out)
    found, stays = {}, None
    for line in said.splitlines():
        kind, name = re.fullmatch(r"(selected section|  removing identical section) \S+:\((.*)\)", line).groups()
        if kind[0] == "s":
            stays = name
        else:
            found[name] = stays
    return found


def together(elf, *names):
    """Whether all these symbols have one value."""
    return len({elf.sym(name)["value"] for name in names}) == 1


# --- what is equal -----------------------------------------------------------

TWINS = """
    int printf(const char *, ...);
    int seen;
    __attribute__((noinline)) int one(int x) { seen = x; return x * 3 + 1; }
    __attribute__((noinline)) int two(int x) { seen = x; return x * 3 + 1; }
    __attribute__((noinline)) int other(int x) { seen = x; return x * 3 + 2; }
    int main(void) { int a = one(1), b = two(2), c = other(3); printf("%d %d %d %d\\n", a, b, c, seen); }"""


@case(differs=NONE)
def equal_functions_are_there_once(t):
    """--icf=all keeps one of two equal functions, and both names lead to it."""
    a = t.obj("a.c", TWINS, *OWN, "-fno-ipa-icf")
    for kind in "-no-pie", "-pie", "-static", "-static-pie":
        for how, once in ((["-Wl,--icf=all"], True), ([], False), (["-Wl,--icf=none"], False),
                          (["-Wl,--icf=all,--icf=none"], False), (["-Wl,--icf=none", "-Wl,--icf=all"], True),
                          (["-Wl,--icf=all", "-Wl,--gc-sections"], True)):
            elf = t.elf(t.link("p", a, kind, *how))
            t.prints("p", "4 7 11 3")
            expect(together(elf, "one", "two"), once, f"one place for both with {kind} {how}")
            expect(together(elf, "one", "other"), False, "one place for different ones")
    small, big = (t.elf(t.link("p", a, *how)).section(".text")["sh_size"] for how in (["-Wl,--icf=all"], []))
    expect(small < big, True, "smaller code")


@case(differs={**NONE, "lld": "doesn't know the option"})
def switch_that_turns_folding_off(t):
    """--no-icf-sections is gold's way to say --icf=none."""
    a = t.obj("a.c", TWINS, *OWN, "-fno-ipa-icf")
    expect(together(t.elf(t.link("p", a, "-Wl,--icf=all", "-Wl,--no-icf-sections")), "one", "two"), False, "folded")


@case(differs=NONE)
def list_of_folded_sections(t):
    """--print-icf-sections says which section stays and which ones go."""
    a = t.obj("a.s", "".join(f'.section .text.{n},"ax"\n{n}: nop\nret\n' for n in "abc") + START)
    b = t.obj("b.s", '.section .text.d,"ax"\nnop\nret\n.section .text.e,"ax"\nnop\nnop\nret')
    said = t.must([t.ld_path, "-o", "p", a, b, "--icf=all", "--print-icf-sections"]).out
    expect(said, "selected section a.o:(.text.a)\n  removing identical section a.o:(.text.b)\n"
                 "  removing identical section a.o:(.text.c)\n  removing identical section b.o:(.text.d)\n", "the list")
    for quiet in (["--icf=all"], ["--print-icf-sections"], ["--icf=all", "--print-icf-sections", "--no-print-icf-sections"]):
        expect(t.must([t.ld_path, "-o", "p", a, b, *quiet]).out, "", f"output with {quiet}")


@case(differs=NONE)
def functions_that_call_each_other(t):
    """Equal are also functions that call themselves, or each other, if the called ones are equal then."""
    pair = """
        int even{0}(unsigned); int odd{0}(unsigned);
        __attribute__((noinline)) int even{0}(unsigned n) {{ return n ? odd{0}(n - 1) * 3 : 1; }}
        __attribute__((noinline)) int odd{0}(unsigned n) {{ return n ? even{0}(n - 1) * 5 : 0; }}"""
    a = t.obj("a.c", pair.format(1) + pair.format(2) + pair.format(3).replace("* 5", "* 7") + """
        __attribute__((noinline)) int self1(int n) { return n ? self1(n - 1) + even1(n) : 0; }
        __attribute__((noinline)) int self2(int n) { return n ? self2(n - 1) + even2(n) : 0; }
        __attribute__((noinline)) int self3(int n) { return n ? self3(n - 1) + even3(n) : 0; }
        int printf(const char *, ...);
        int main(void) { printf("%d %d %d %d %d %d\\n", even1(4), even2(4), even3(4), self1(4), self2(4), self3(4)); }""",
              *OWN[1:], "-O1", "-fno-ipa-icf", "-fno-inline")
    elf = t.elf(t.link("p", a, "-Wl,--icf=all"))
    t.prints("p", "225 225 441 240 240 462")
    for name in "even", "odd", "self":
        expect(together(elf, name + "1", name + "2"), True, f"{name} is folded")
        expect(together(elf, name + "1", name + "3"), False, f"the other {name} is folded")


@case(differs=NONE)
def what_makes_sections_different(t):
    """Not equal are sections with other bytes, flags, targets, addends or kinds of relocations."""
    text = '.section .text.{},"ax"\n{}\n'
    code = {
        "a": "call f; ret", "b": "call f; ret",         # the same
        "c": "call g; ret",                             # another target
        "d": "call f + 1; ret",                         # another addend
        "e": ".byte 0xe8; .long f; ret",                # another type
        "f1": "call f; ret; nop",                       # another size
        "g1": "call u; ret", "h": "call u; ret",        # the same, undefined
        "i": "call f; nop",                             # other bytes
        "j": "ret; call f",                             # another place
    }
    a = t.obj("a.s", "".join(text.format(n, c) for n, c in code.items()) + ".weak u\n.text\n.globl _start\n_start: ret\n"
              "f: nop; nop; ret\ng: nop; ret\n"
              '.section .rodata.r,"a"\n.quad 1\n.section .rodata.x,"ax"\n.quad 1\n.section .data.rel.ro.x,"aw"\n.quad 1\n'
              '.section .data.x,"aw"\n.quad 1\n.section .data.y,"aw"\n.quad 1\n.section .bss.x,"aw",@nobits\n.zero 8\n'
              '.section .bss.y,"aw",@nobits\n.zero 8\n.section .tdata.x,"awT"\n.quad 1\n.section .tdata.y,"awT"\n.quad 1\n'
              '.section .rodata.s,"a"\n.quad 1\n')
    expect(removed(t, "p", "--icf=all", "--ignore-data-address-equality", a),
           {".text.b": ".text.a", ".text.h": ".text.g1", ".rodata.s": ".rodata.r"}, "folded")


@case(differs=NONE)
def constants_and_strings_that_functions_use(t):
    """Two functions are equal if their strings and constants are, wherever these are."""
    a = t.obj("a.c", """
        int puts(const char *); int sink;
        __attribute__((noinline)) double first(double x) { sink++; puts("the same"); return x * 1.2345; }
        __attribute__((noinline)) double other(double x) { sink++; puts("another!"); return x * 1.2345; }
        double second(double);
        int main(void) { return first(2) != second(2) || other(3) == 0; }""", *OWN)
    b = t.obj("b.c", """
        int puts(const char *); extern int sink;
        __attribute__((noinline)) double unlike(double x) { sink++; puts("the same"); return x * 5.4321; }
        __attribute__((noinline)) double second(double x) { sink++; puts("the same"); return x * 1.2345; }""", *OWN)
    elf = t.elf(t.link("p", a, b, "-Wl,--icf=all"))
    t.prints("p", "the same\nthe same\nanother!")
    expect(together(elf, "first", "second"), True, "folded")
    expect(together(elf, "first", "other") or together(elf, "first", "unlike"), False, "different ones are folded")


@case(differs=NONE)
def largest_alignment_of_equal_sections(t):
    """The section that stays has the alignment of the strictest."""
    a = t.obj("a.s", '.text\n.globl _start, x, y\n_start: ret\n.section .text.x,"ax"\nx: nop\nret\n'
                     '.section .text.y,"ax"\n.p2align 6\ny: nop\nret\n')
    elf = t.elf(t.ld("p", "--icf=all", a))
    expect(together(elf, "x", "y"), True, "folded")
    expect(elf.sym("x")["value"] % 64, 0, "address modulo 64")


# --- whose address counts ----------------------------------------------------

ADDRESSES = """
    int printf(const char *, ...);
    int seen;
    #define TWO(name, n) \\
        __attribute__((noinline)) int name##1(int x) { seen = x; return x * n + 1; } \\
        __attribute__((noinline)) int name##2(int x) { seen = x; return x * n + 1; }
    TWO(called, 3) TWO(taken, 5) TWO(passed, 7) TWO(jumped, 9)
    __attribute__((noinline)) int same(int (*f)(int), int (*g)(int)) { return f == g; }
    int (*volatile p)(int) = taken1; int (*volatile q)(int) = taken2;
    __attribute__((noinline)) int leave1(int x) { return jumped1(x * 2); }
    __attribute__((noinline)) int leave2(int x) { return jumped2(x * 2); }
    int main(void) {
        printf("%d %d %d %d\\n", called1(1), called2(2), leave1(3), leave2(4));
        printf("%d %d\\n", p == q, same(passed1, passed2));
    }"""


def check_addresses(t, a):
    for kind in "-no-pie", "-pie":
        elf = t.elf(t.link("p", a, kind, "-Wl,--icf=safe"))
        t.prints("p", "4 7 55 73\n0 0")
        for name, once in ("called", True), ("taken", False), ("passed", False), ("jumped", True), ("leave", True):
            expect(together(elf, name + "1", name + "2"), once, f"one place for both of {name} with {kind}")
        t.prints(t.link("p", a, kind, "-Wl,--icf=all"), "4 7 55 73\n1 1")


@case(differs=SAFE)
def functions_whose_address_is_used(t):
    """With --icf=safe functions whose address is used keep one of their own. GCC doesn't say which those are."""
    check_addresses(t, t.obj("a.c", ADDRESSES, *OWN, "-fno-ipa-icf", "-fPIE"))
    check_addresses(t, t.obj("b.c", ADDRESSES, *OWN, "-fno-ipa-icf", "-fPIC", "-fno-plt"))


@case(differs=NONE)
def functions_whose_address_clang_lists(t):
    """The same for clang's objects, which list the symbols."""
    check_addresses(t, clang(t, "a.c", ADDRESSES, "-fPIE"))


@case(differs=SAFE)
def ways_to_use_an_address(t):
    """What counts as a use of a function's address, and what doesn't."""
    twins = "".join(f'.section .text.{n}{i},"ax"\n.type {n}{i},@function\n{n}{i}: {body}\nnop; nop; ret\n'
                    for i in (1, 2) for n, body in (
                        ("called", ".rept 1; .endr"), ("jumped", "nop"), ("maybe", "nop; nop"), ("got", "xorl %eax, %eax"),
                        ("loaded", "xorl %ebx, %ebx"), ("lea", "xorl %ecx, %ecx"), ("abs", "xorl %edx, %edx"),
                        ("data", "xorl %esi, %esi"), ("own", "0: lea 0b(%rip), %rax"), ("near", "1: xorl %edi, %edi; lea 2f(%rip), %rax; 2: "),
                        ("table", "xorl %ebp, %ebp"), ("sized", "xorl %esp, %esp"), ("inner", "xorl %eax, %ebx"),
                        ("offset", "xorl %eax, %ecx"), ("tail", "xorl %eax, %edx")))
    a = t.obj("a.s", twins + """
        .text
        .globl _start
        _start:
            call called1; call called2; jmp jumped1; jmp jumped2; je maybe1; je maybe2
            call *got1@GOTPCREL(%rip); call *got2@GOTPCREL(%rip); jmp *tail1@GOTPCREL(%rip); jmp *tail2@GOTPCREL(%rip)
            movq loaded1@GOTPCREL(%rip), %rax; movq loaded2@GOTPCREL(%rip), %rax
            leaq lea1(%rip), %rax; leaq lea2(%rip), %rax
            movl $abs1, %eax; movl $abs2, %eax
            movl $inner1 + 2, %eax; movl $inner2 + 2, %eax
            ret
        .data
            .quad data1, data2
        .section .rodata.sizes,"a"
            .quad sized1@SIZE, sized2@SIZE
        .section .rodata.jumps,"a"
            t: .long table1 + 2 - t, table2 + 2 - t, offset1 - t, offset2 - t
        """)
    found = removed(t, "p", "-no-pie", "--icf=safe", a)
    expect(sorted(found), [f".text.{n}2" for n in ("called", "got", "inner", "jumped", "maybe", "near", "sized", "table", "tail")],
           "folded")
    # When the start isn't the only place with a name, what refers to the section says nothing.
    b = t.obj("b.s", "".join(f'.section .text.{n},"ax"\n{n}: nop\n.globl {n}_in\n{n}_in: ret\n' for n in "xy") +
              ".text\n.globl _start\n_start: ret\n.data\n.quad x_in, y_in\n")
    expect(removed(t, "p", "--icf=safe", b), {}, "folded although the second place is used")
    expect(removed(t, "p", "--icf=all", b), {".text.y": ".text.x"}, "folded with all")


@case(differs=SAFE)
def virtual_functions_may_be_equal(t):
    """That a table of virtual functions has the address of one doesn't keep it from being folded."""
    a = t.obj("a.cc", """
        #include <cstdio>
        struct Shape { virtual int sides() const = 0; virtual ~Shape(); };
        Shape::~Shape() { }
        struct Square : Shape { int sides() const override; }; int Square::sides() const { return 4; }
        struct Kite : Shape { int sides() const override; }; int Kite::sides() const { return 4; }
        struct Star : Shape { int sides() const override; }; int Star::sides() const { return 10; }
        int plain1() { return 4; }  int plain2() { return 4; }
        int (*volatile p)() = plain1; int (*volatile q)() = plain2;
        int main() {
            Shape *volatile all[] = {new Square, new Kite, new Star};
            for (Shape *s : all) { std::printf("%d ", s->sides()); delete s; }
            std::printf("%d\\n", p == q);
        }""", *OWN, "-fno-ipa-icf", "-fPIE", "-fno-devirtualize-speculatively")
    elf = t.elf(t.link("p", a, "-Wl,--icf=safe", cc="g++"))
    t.prints("p", "4 4 10 0")
    expect(together(elf, "_ZNK6Square5sidesEv", "_ZNK4Kite5sidesEv"), True, "one place for both")


@case(differs=NONE)
def objects_with_and_without_addresses(t):
    """Two objects have addresses of their own unless --ignore-data-address-equality says that it doesn't matter."""
    source = """
        int printf(const char *, ...);
        const int first[4] = {1, 2, 3, 4}; const int second[4] = {1, 2, 3, 4};
        __attribute__((noinline)) int get1(int i) { return first[i]; }
        __attribute__((noinline)) int get2(int i) { return second[i]; }
        const int *volatile p, *volatile q;
        int main(int argc, char **argv) {
            p = first; q = second;
            printf("%d %d %d\\n", get1(argc), get2(argc + 1), p == q);
        }"""
    for a in t.obj("a.c", source, *OWN, "-fno-ipa-icf", "-fPIE"), clang(t, "a.c", source, "-fPIE"):
        for how, once in (["--icf=all"], False), (["--icf=all", "--ignore-data-address-equality"], True), (
                ["--ignore-data-address-equality"], False):
            elf = t.elf(t.link("p", a, *("-Wl," + h for h in how)))
            expect(together(elf, "first", "second"), once, f"one place for both constants with {how}")
            expect(together(elf, "get1", "get2"), once, f"one place for the functions that use them with {how}")
            t.prints("p", f"2 3 {int(once)}")


@case(differs=SAFE)
def constants_without_a_name(t):
    """Nobody can ask for the address of a constant that has no name, so equal ones are there once."""
    a = t.obj("a.s", ".text\n.globl _start\n_start: movl .rodata.x(%rip), %eax; movl .rodata.y(%rip), %eax; ret\n"
                     '.section .rodata.x,"a"\n.long 1, 2, 3\n.section .rodata.y,"a"\n.long 1, 2, 3\n'
                     '.section .rodata.z,"a"\nz: .long 1, 2, 3\n')
    for how in "safe", "all":
        expect(removed(t, "p", f"--icf={how}", a), {".rodata.y": ".rodata.x"}, f"folded with {how}")


@case(differs=NONE)
def symbols_that_stay_unique(t):
    """--keep-unique=SYMBOL leaves a section alone, and names that aren't there get a warning."""
    a = t.obj("a.s", "".join(f'.globl {n}\n.section .text.{n},"ax"\n{n}: nop; ret\n' for n in "abcd") + START)
    expect(removed(t, "p", "--icf=all", a), {f".text.{n}": ".text.a" for n in "bcd"}, "folded")
    expect(removed(t, "p", "--icf=all", "--keep-unique=b", "--keep-unique", "c", a), {".text.d": ".text.a"}, "folded")
    r = t.must([t.ld_path, "-o", "p", "--icf=all", "--keep-unique=nobody", a])
    expect_in("nobody", r.err, "warning")
    if t.npkld:
        expect_in("NPKLD-SYM-012", r.err, "warning")
    expect(t.must([t.ld_path, "-o", "p", "--keep-unique=nobody", a]).err, "", "nothing is said without --icf")


@case(differs=NONE)
def what_other_modules_may_compare(t):
    """--icf=safe doesn't fold functions that a library exports, but its hidden ones."""
    a = clang(t, "a.c", """
        int seen;
        int shown1(int x) { seen = x; return x * 3; }  int shown2(int x) { seen = x; return x * 3; }
        #pragma GCC visibility push(hidden)
        __attribute__((noinline)) int inner1(int x) { seen = x; return x * 5; }
        __attribute__((noinline)) int inner2(int x) { seen = x; return x * 5; }
        #pragma GCC visibility pop
        int use(int x) { return inner1(x) + inner2(x); }""", "-fPIC")
    for how, shown in ("safe", False), ("all", True):
        elf = t.elf(t.link("a.so", a, "-shared", f"-Wl,--icf={how}"))
        expect(together(elf, "inner1", "inner2"), True, f"hidden ones with {how}")
        expect(together(elf, "shown1", "shown2"), shown, f"exported ones with {how}")
        expect(elf.dynsym("shown1")["value"] == elf.dynsym("shown2")["value"], shown, f".dynsym with {how}")


@case(differs=NONE)
def list_of_addresses_that_is_out_of_date(t):
    """Tools that change the symbol table make clang's list useless. Then nothing may be taken from it."""
    a = clang(t, "a.c", ADDRESSES, "-fPIE")
    expect([sh["sh_type"] for sh in t.elf(a).shdrs].count(SHT_LLVM_ADDRSIG), 1, "lists in the object")
    t.must(["ld", "-r", "-o", "joined.o", a])
    t.must(["objcopy", "--strip-unneeded", a, "stripped.o"])
    for b in "joined.o", "stripped.o":
        for sh in t.elf(b).shdrs:
            if sh["sh_type"] == SHT_LLVM_ADDRSIG:
                expect(sh["sh_link"], 0, "a list without its symbol table")
        t.link("p", b, "-Wl,--icf=safe")
        t.prints("p", "4 7 55 73\n0 0")


# --- what is said about functions --------------------------------------------

@case(differs=NONE)
def exceptions_from_folded_functions(t):
    """Equal functions are folded only if they catch the same, and exceptions still find their way."""
    source = """
        #include <cstdio>
        #include <stdexcept>
        __attribute__((noinline)) void fail(int x) { if (x == 1) throw 7; if (x == 2) throw std::runtime_error("two"); }
        #define CATCH(name, what) __attribute__((noinline)) int name(int x) { \\
            try { fail(x); fail(x + 1); } catch (what) { return x + 40; } return x; }
        CATCH(ints1, int) CATCH(ints2, int) CATCH(others, std::exception &)
        struct Noisy { int n; ~Noisy(); }; int gone;
        __attribute__((noinline)) Noisy::~Noisy() { gone += n; }
        __attribute__((noinline)) int clean1(int x) { Noisy a{x}; fail(x); return x * 2; }
        __attribute__((noinline)) int clean2(int x) { Noisy a{x}; fail(x); return x * 2; }
        template <class F> int all(F f, int x) {
            try { return f(x); } catch (std::exception &e) { return 100; } catch (int n) { return 200 + n; } }
        int main() {
            for (int x = 0; x < 4; x++) std::printf("%d %d %d %d %d ", all(ints1, x), all(ints2, x), all(others, x), all(clean1, x), all(clean2, x));
            std::printf("%d\\n", gone);
        }"""
    wanted = "40 40 207 0 0 41 41 207 207 207 100 100 42 100 100 3 3 3 6 6 12"
    flags = ["-fPIE", "-fno-reorder-blocks-and-partition"]
    for a in t.obj("a.cc", source, *OWN, "-fno-ipa-icf", *flags), clang(t, "a.cc", source, "-fPIE"):
        for how in "none", "safe", "all":
            for kind in "-no-pie", "-pie", "-static":
                elf = t.elf(t.link("p", a, f"-Wl,--icf={how}", kind, cc="g++"))
                t.prints("p", wanted)
                expect(together(elf, "_Z5ints1i", "_Z6othersi"), False, "different handlers are folded")
                if how == "all" and t.npkld:  # ld.lld folds no function that has handlers
                    expect(together(elf, "_Z6clean1i", "_Z6clean2i"), True, "one place for equal ones")


@case(differs={**NONE, "lld": "folds functions whose unwind records differ, so that the program crashes"})
def exceptions_from_folded_cold_parts(t):
    """The cold parts of two functions may have the same bytes, but other frames. Then they aren't equal."""
    a = t.obj("a.cc", """
        #include <cstdio>
        extern "C" __attribute__((noreturn, noinline)) void fail() { throw 7; }
        extern "C" __attribute__((noipa)) long id(long x) { asm volatile("" : "+r"(x)); return x; }
        extern "C" __attribute__((noinline)) long few(long n) {
            long a = id(n);
            if (__builtin_expect(n > 5, 0)) fail();
            return a + id(a);
        }
        extern "C" __attribute__((noinline)) long many(long n) {
            long a = id(n), b = id(a + 1), c = id(b + 1), d = id(c + 1), e = id(d + 1);
            if (__builtin_expect(n > 5, 0)) fail();
            return id(a) + id(b) + id(c) + id(d) + id(e) + a + b + c + d + e;
        }
        extern "C" __attribute__((noinline)) long guarded(long (*f)(long), long n) {
            long a = id(1), b = id(2), c = id(3), d = id(4), e = id(5);
            try { a += f(n); } catch (int seven) { a += seven; }
            return a * 10000 + b * 1000 + c * 100 + d * 10 + e;
        }
        int main() { std::printf("%ld %ld\\n", guarded(few, 9), guarded(many, 9)); }""", *OWN)
    for how in "none", "safe", "all":
        t.link("p", a, f"-Wl,--icf={how}", cc="g++")
        t.prints("p", "82345 82345")


@case(differs={**NONE, "lld": "drops the descriptions without looking at them"})
def descriptions_go_with_their_functions(t):
    """What belongs to one function (SHF_LINK_ORDER) goes with it, and has to be equal too."""
    source = '.section .text.{0},"ax"\n{0}: nop; ret\n.section notes.x,"ao",@progbits,.text.{0}\n.long {1}\n' \
             '.section .stack_sizes,"o",@progbits,.text.{0}\n.quad {0}\n.byte {1}\n'
    a = t.obj("a.s", "".join(source.format(n, v) for n, v in (("a", 1), ("b", 2), ("c", 1), ("d", 2), ("e", 3))) + START)
    elf = t.elf(t.ld("p", "--icf=all", a))
    places = [elf.sym(n)["value"] for n in "abcde"]
    expect(places[0] == places[2] and places[1] == places[3] and len(set(places)) == 3, True, f"what is folded: {places}")
    expect(sorted(struct.unpack("<3I", elf.content("notes.x"))), [1, 2, 3], "descriptions")
    sizes = elf.content(".stack_sizes")
    expect(sorted(struct.iter_unpack("<QB", sizes)), sorted(zip(places[:2] + places[4:], (1, 2, 3))), "stack sizes")
    # Two descriptions of one function are no reason to drop one of them.
    b = t.obj("b.s", '.section .text.f,"ax"\nf: nop; ret\n' + "".join(
        f'.section notes.x,"ao",@progbits,.text.f,unique,{n}\n.long 5\n' for n in (1, 2)) + START)
    expect(t.elf(t.ld("p", "--icf=all", b)).content("notes.x"), struct.pack("<2I", 5, 5), "both descriptions")


@case(differs=NONE)
def patchable_functions_are_listed_once(t):
    """The list of places to patch has one entry for functions that have become one."""
    a = t.obj("a.c", """
        extern unsigned long __start___patchable_function_entries[], __stop___patchable_function_entries[];
        int printf(const char *, ...); int seen;
        __attribute__((noinline)) int one(int x) { seen = x; return x * 3 + 1; }
        __attribute__((noinline)) int two(int x) { seen = x; return x * 3 + 1; }
        int main(void) {
            unsigned long *from = __start___patchable_function_entries, *to = __stop___patchable_function_entries;
            printf("%d %d %d\\n", one(1), two(2), (int)(to - from)); }""", *OWN, "-fno-ipa-icf", "-fpatchable-function-entry=2")
    t.link("p", a)
    t.prints("p", "4 7 3")
    t.link("p", a, "-Wl,--icf=all")
    t.prints("p", "4 7 2")


@case(differs={**NONE, "lld": "keeps relocations that don't fit"})
def kept_relocations_of_folded_functions(t):
    """--emit-relocs has relocations only for what still refers to a place, and they lead there."""
    a = t.obj("a.c", TWINS, *OWN, "-g", "-fno-ipa-icf")
    for kind in "-no-pie", "-pie":
        elf = t.elf(t.link("p", a, kind, "-Wl,--icf=all,--emit-relocs"))
        t.prints("p", "4 7 11 3")
        kept = elf.kept_relocs(".debug_info")
        place = elf.sym("one")["value"]
        expect(len([r for r in kept if r[2] in ("one", "two") or r[2:] == (".text", place - elf.section(".text")["sh_addr"])]), 1,
               f"what .debug_info says about the place of both: {kept}")


@case(differs=NONE)
def records_that_end_a_file(t):
    """The last unwind record of a file is filled up with zeros. That doesn't make another one of it."""
    function = '.section .text.{0},"ax"\n{0}: .cfi_startproc\n{1}ret\n.cfi_endproc\n'
    for pushed in range(4):
        body = "".join(f"push %rbx\n.cfi_adjust_cfa_offset 8\n.cfi_remember_state\n{'nop;' * i}" for i in range(pushed))
        body = "nop; nop\n" + body
        a = t.obj("a.s", function.format("a", body) + function.format("other", "nop\n" + body) + START)
        b = t.obj("b.s", function.format("b", body))
        expect(removed(t, "p", "--icf=all", a, b), {".text.b": ".text.a"}, f"folded with {pushed} registers")


@case(differs=NONE)
def debug_information_of_folded_functions(t):
    """A debugger finds one function at each place. The other has no place, but its lines still count."""
    a = t.obj("a.c", TWINS, *OWN, "-g", "-gdwarf-5", "-fno-ipa-icf")
    elf = t.elf(t.link("p", a, "-Wl,--icf=all"))
    place = elf.sym("one")["value"]
    expect(place, elf.sym("two")["value"], "one place for both")
    said = t.must(["readelf", "--debug-dump=info", "p"]).out
    entries = {m[1]: int(m[2], 16) for m in re.finditer(r"DW_AT_name\s*: (one|two)\n.*?DW_AT_low_pc\s*: (\S+)", said, re.S)}
    expect(entries, {"one": place, "two": 0}, "DW_AT_low_pc")
    lines = t.must(["readelf", "--debug-dump=decodedline", "p"]).out
    at = {int(m[1]) for m in re.finditer(rf"^a\.c\s+(\d+)\s+0x{place:x}\b", lines, re.M)}
    expect(at, {4, 5}, "source lines at the place of both")


# --- what is left alone ------------------------------------------------------

@case(differs=NONE)
def sections_that_are_never_folded(t):
    """Pieces of _init, tables with a name that C can use, and what somebody wants to keep, aren't folded."""
    a = t.obj("a.s", '.section table,"a",@progbits,unique,1\n.quad 1\n.section table,"a",@progbits,unique,2\n.quad 1\n' + START)
    expect(removed(t, "p", "--icf=all", a), {}, "tables")
    a = t.obj("a.s", '.section .text.a,"axR"\nnop; ret\n.section .text.b,"axR"\nnop; ret\n' + START)
    if t.npkld:  # ld.lld thinks that SHF_GNU_RETAIN is only about --gc-sections
        expect(removed(t, "p", "--icf=all", a), {}, "what has SHF_GNU_RETAIN")
    a, b = (t.obj(f"{n}.s", '.section .init,"ax"\ncall f\n.section .fini,"ax"\ncall f\n') for n in "ab")
    c = t.obj("c.s", '.section .init,"ax"\n.globl _start, f\n_start: xorl %ebx, %ebx\n'
                     ".text\nf: incl %ebx; ret\n"
                     '.section .init.z,"ax"\nnop')
    d = t.obj("d.s", '.section .init,"ax"\nmovl $1, %eax\nint $0x80\n')
    t.ld("p", "--icf=all", "-no-pie", c, a, b, d)
    expect(t.run("p").rc, 2, "how often the pieces of .init call the function")


@case(differs=NONE)
def sections_that_a_script_keeps(t):
    """KEEP() in a linker script is also about folding, and sections stay in the output section they belong to."""
    a = t.obj("a.s", "".join(f'.section .text.{n},"ax"\nnop; ret\n' for n in ("x1", "x2", "y1", "y2", "z1", "z2")) + START)
    t.file("p.ld", "SECTIONS { .text : { *(.text) *(.text.x*) } .other : { *(.text.y*) } .kept : { KEEP(*(.text.z*)) } }")
    found = removed(t, "p", "--icf=all", "-T", "p.ld", a)
    if t.npkld:
        expect(found, {".text.x2": ".text.x1", ".text.y2": ".text.y1"}, "folded")
    else:  # doesn't care about KEEP()
        expect(found, {".text.x2": ".text.x1", ".text.y2": ".text.y1", ".text.z2": ".text.z1"}, "folded")


@case(differs={**NONE, "lld": "folds them, so that they are in one place"})
def sections_of_their_own_are_not_folded(t):
    """--unique asks for an output section for each input section."""
    a = t.obj("a.s", "".join(f'.section .text.{n},"ax"\nnop; ret\n' for n in ("x1", "x2", "y1", "y2")) + START)
    expect(removed(t, "p", "--icf=all", "--unique=.text.x*", a), {".text.y2": ".text.y1"}, "folded")


@case(differs=NONE)
def nothing_is_folded_in_objects(t):
    """-r and --icf contradict each other."""
    a = t.obj("a.c", TWINS, *OWN, "-fno-ipa-icf")
    t.refused(t.ld_try("-r", "--icf=all", "-o", "b.o", a), "NPKLD-CLI-007", "--icf")
    t.must([t.ld_path, "-r", "--icf=none", "-o", "b.o", a])


@case
def unknown_way_to_fold(t):
    """--icf knows all, safe and none."""
    a = t.obj("a.s", START)
    t.refused(t.ld_try("-o", "p", "--icf=some", a), "NPKLD-CLI-001", "--icf")


@case(differs=NONE)
def protected_function_whose_address_nobody_compares(t):
    """--ignore-function-address-equality lets a program have an address of its own for a library's protected function."""
    t.link("a.so", t.obj("a.c", """
        __attribute__((visibility("protected"))) int guarded(void) { return 7; }
        int (*address(void))(void) { return guarded; }""", "-fPIC"), "-shared")
    b = t.obj("b.c", """
        int printf(const char *, ...);
        int guarded(void); int (*address(void))(void);
        int main(void) { printf("%d %d\\n", guarded(), address() == guarded); }""", "-fno-pic")
    t.refused(t.cc_link("p", "-no-pie", b, "a.so"), "NPKLD-SYM-003", "guarded")
    t.link("p", "-no-pie", b, "a.so", "-Wl,--ignore-function-address-equality")
    r = t.run("p")
    expect((r.rc, r.out), (0, "7 0\n"), "output")
