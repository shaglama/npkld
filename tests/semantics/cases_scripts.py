"""Links with a -T linker script."""

import struct
import subprocess

from harness import (LINKERS, PF_R, PF_W, PF_X, PT_GNU_RELRO, PT_LOAD, PT_NOTE, PT_TLS, SHF_ALLOC, SHF_EXECINSTR,
                     SHF_WRITE, SHN_ABS, SHN_COMMON, STB_GLOBAL, STB_LOCAL, STT_FUNC, case, expect, expect_in)

SHT_PROGBITS, SHT_NOTE, SHT_NOBITS = 1, 7, 8
DT_TEXTREL = 22
# What a dynamic program needs, for scripts with a layout of their own.
DYNAMIC = """
  .interp : { *(.interp) } .gnu.hash : { *(.gnu.hash) } .dynsym : { *(.dynsym) } .dynstr : { *(.dynstr) }
  .gnu.version : { *(.gnu.version) } .gnu.version_r : { *(.gnu.version_r) }
  .rela.dyn : { *(.rela.dyn .rela.got) } .rela.plt : { *(.rela.plt .rela.iplt) }
"""
CODE = """
  .init : { *(.init) } .plt : { *(.plt .iplt) } .plt.got : { *(.plt.got) } .plt.sec : { *(.plt.sec) }
  .text : { *(.text .text.*) } .fini : { *(.fini) }
"""
RET = ".text\n.globl _start\n.type _start,@function\n_start: ret\n"
RX = '"ax",@progbits'
RO = '"a",@progbits'
RW = '"aw",@progbits'
BSS = '"aw",@nobits'


def section(name, body, kind=RO):
    return f".section {name},{kind}\n{body}\n"


def bytes_in(name, values, kind=RO):
    return section(name, "".join(f" .byte {v}\n" for v in values), kind)


def script(t, text, name="s.ld"):
    t.file(name, text)
    return "-T" + name


def assigned(t, text, *args, more=""):
    """The values of the symbols that a script assigns, by name."""
    a = t.obj("a.s", RET + more)
    elf = t.elf(t.ld("p", a, script(t, text), *args))
    return {s["name"]: s["value"] for s in elf.symbols() if s["name"]}


def picked(values, *names):
    return tuple(values[n] for n in names)


def lettered(t, *names):
    """An object for each name, with its last letter in .all."""
    return [t.obj(name + ".s", bytes_in(".all", [ord(name[-1])], RW)) for name in names]


def order(t, *args):
    """The letters in .all after a link."""
    return t.elf(t.ld("p", *args)).content(".all").decode()


# --- whole programs ----------------------------------------------------------

@case(differs={"lld": "doesn't know the ALIGNOF(NEXT_SECTION) in it"})
def default_script_of_gnu_ld(t):
    """The script that GNU ld has built in lays out programs that run, whatever their kind."""
    a = t.obj("a.c", """
        #include <stdio.h>
        static __thread int tl = 7; __thread int tz;
        static int order[4], n;
        __attribute__((constructor(200))) static void c2(void){ order[n++] = 2; }
        __attribute__((constructor(101))) static void c1(void){ order[n++] = 1; }
        __attribute__((constructor)) static void c3(void){ order[n++] = 3; }
        __attribute__((destructor)) static void d1(void){ puts("bye"); }
        extern char __bss_start[], _end[], _edata[], _etext[], __executable_start[];
        int zeros[100];
        int main(int argc, char **argv){
            tz += tl; zeros[5] = argc;
            printf("%d %d %d%d%d\\n", tz, zeros[5], order[0], order[1], order[2]);
            return !(__executable_start < _etext && _etext < _edata && _edata <= __bss_start && __bss_start < _end);
        }""", "-O1", "-fPIE")
    for mode in ("-no-pie", "-static", "-pie", "-static-pie"):
        text = subprocess.run([LINKERS["bfd"], "--verbose", "-pie" if "pie" in mode[1:4] else "-no-pie"],
                              capture_output=True, text=True).stdout.split("=" * 50)[1]
        t.link("p", a, mode, "-Wl," + script(t, text))
        t.prints("p", "7 1 123\nbye")


@case
def exceptions_and_threads_with_a_small_script(t):
    """Unwind tables, thread-local data and constructors work in a layout of one's own."""
    a = t.obj("a.cpp", """
        #include <cstdio>
        #include <stdexcept>
        thread_local int count = 40; thread_local int zero;
        struct Early { int v; Early() : v(2) {} } early;
        static int thrower(int n){ if (n > 1) throw std::runtime_error("caught"); return n; }
        int main(){ try { thrower(early.v); } catch (std::exception &e) {
            count += early.v + zero; std::printf("%s %d\\n", e.what(), count); } return 0; }""", "-O1", "-fPIE")
    s = script(t, """
        SECTIONS {
          . = SIZEOF_HEADERS;""" + DYNAMIC + """
          .rodata : { *(.rodata .rodata.* .gcc_except_table .gcc_except_table.*) }
          .eh_frame_hdr : { *(.eh_frame_hdr) }
          .eh_frame : { KEEP(*(.eh_frame)) }
          . = ALIGN(0x1000);
          """ + CODE + """
          . = ALIGN(0x1000);
          .tdata : { *(.tdata .tdata.*) }
          .tbss : { *(.tbss .tbss.*) }
          .init_array : { __init_array_start = .; KEEP(*(SORT_BY_INIT_PRIORITY(.init_array.*) .init_array)) __init_array_end = .; }
          .fini_array : { __fini_array_start = .; KEEP(*(.fini_array .fini_array.*)) __fini_array_end = .; }
          PROVIDE_HIDDEN(__preinit_array_start = .); PROVIDE_HIDDEN(__preinit_array_end = .);
          PROVIDE_HIDDEN(__rela_iplt_start = .); PROVIDE_HIDDEN(__rela_iplt_end = .);
          .data.rel.ro : { *(.data.rel.ro .data.rel.ro.*) }
          .dynamic : { *(.dynamic) }
          .got : { *(.got .got.plt) }
          . = ALIGN(0x1000);
          .data : { *(.data .data.*) }
          .bss : { *(.bss .bss.* COMMON) }
        }""")
    t.prints(t.link("p", a, "-pie", "-Wl," + s, cc="g++"), "caught 42")
    t.prints(t.link("q", a, "-static-pie", "-Wl," + s, cc="g++"), "caught 42")


# --- addresses ---------------------------------------------------------------

@case
def sections_go_where_the_script_says(t):
    """Output sections follow `.`, alignments and addresses, whatever the order of the inputs."""
    a = t.obj("a.s", RET + bytes_in(".rodata", [1, 2, 3]) + bytes_in(".data", [4] * 5, RW) +
              section(".bss", " .zero 100", BSS) + bytes_in(".mine", [9]))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS {
          . = 0x100000;
          .data : { *(.data) }
          .rodata : ALIGN(64) { *(.rodata) }
          . = ALIGN(0x1000);
          .text : { *(.text) }
          .mine 0x105010 : { *(.mine) }
          .bss ALIGN(0x100) : { *(.bss) }
        }""")))
    wanted = {".data": 0x100000, ".rodata": 0x100040, ".text": 0x101000, ".mine": 0x105010, ".bss": 0x105100}
    expect({n: elf.section(n)["sh_addr"] for n in wanted}, wanted, "addresses")
    for name in wanted:
        sh = elf.section(name)
        for ph in elf.segments(PT_LOAD):
            if ph["p_vaddr"] <= sh["sh_addr"] < ph["p_vaddr"] + ph["p_memsz"] and name != ".bss":
                expect(sh["sh_offset"] - ph["p_offset"], sh["sh_addr"] - ph["p_vaddr"], f"{name} in its load")
                expect((ph["p_vaddr"] - ph["p_offset"]) % ph["p_align"], 0, "the load can be mapped")
                break
        else:
            expect(name, ".bss", "section without a load")


@case
def several_scripts_count_as_one(t):
    """-T may be given several times, for instance for the memory and for the sections."""
    a = t.obj("a.s", ".globl _start\n_start: ret\n" + bytes_in(".rodata", [1, 2, 3]))
    t.file("memory.ld", "MEMORY { ROM : ORIGIN = 0x100000, LENGTH = 1M }\nfirst = 1;")
    t.file("text.ld", "SECTIONS { .text : { *(.text) } > ROM }\nsecond = first + 1;")
    t.file("rest.ld", "SECTIONS { .rodata : { *(.rodata) } > ROM }")
    elf = t.elf(t.ld("p", a, "-Tmemory.ld", "-T", "text.ld", "--script=rest.ld"))
    text, constants = elf.section(".text"), elf.section(".rodata")
    expect((text["sh_addr"], constants["sh_addr"] - text["sh_addr"] - text["sh_size"] < 16), (0x100000, True), "addresses")
    expect([elf.sym(n)["value"] for n in ("first", "second")], [1, 2], "symbols")


@case
def last_of_script_and_defsym_counts(t):
    """--defsym is an assignment at its place on the command line: a script behind it replaces it, one before it doesn't."""
    a = t.obj("a.s", ".globl _start\n_start: ret\n.zero 63\n.globl here\nhere: ret\n")
    t.file("s.ld", "x = 7; y = DEFINED(y) ? y : 8; PROVIDE(z = 9); SECTIONS { .text : { *(.text) } }")

    def values(*args):
        elf = t.elf(t.ld("p", a, *args))
        here = elf.sym("here")["value"]
        return tuple({here: "here", here + 1: "here+1"}.get(v, v) for v in (elf.sym(n)["value"] for n in "xyz"))

    def options(value):
        return [f"--defsym={name}={value}" for name in "xyz"]

    for value, result in (("5", 5), ("here", "here"), ("here+1", "here+1"), ("5*2", 10)):
        expect(values(*options(value), "-Ts.ld"), (7, result, result), f"values with --defsym=...={value} before the script")
        expect(values("-Ts.ld", *options(value)), (result,) * 3, f"values with --defsym=...={value} behind it")
        for other in ("6", "here+1", "2*3"):
            expect(values(*options(other), *options(value)), (result,) * 3, f"values with {other} and then {value}")


@case
def symbols_mark_places(t):
    """Assignments inside and between output sections give the address at that point."""
    a = t.obj("a.s", RET + bytes_in(".data", [1] * 6, RW) + section(".bss", " .zero 10", BSS))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS {
          before = .;
          .text 0x400000 : { text_start = .; *(.text) text_end = .; }
          between = .;
          .data 0x500000 : { *(.data) data_end = .; . = ALIGN(16); aligned = .; }
          .bss : { bss_start = .; *(.bss) . += 6; bss_end = .; }
          _end = .;
          size_of_bss = SIZEOF(.bss);
          distance = bss_end - bss_start;
          number = 0x1234;
          absolute = ABSOLUTE(bss_end);
        }""")))
    got = {s["name"]: s["value"] for s in elf.symbols()}
    expect(picked(got, "before", "text_start", "text_end", "between"), (0, 0x400000, 0x400001, 0x400001), "code")
    expect(picked(got, "data_end", "aligned", "bss_start", "bss_end", "_end"),
           (0x500006, 0x500010, 0x500010, 0x500020, 0x500020), "data")
    expect(picked(got, "size_of_bss", "distance", "number", "absolute"), (16, 16, 0x1234, 0x500020), "numbers")
    expect((elf.home("text_end"), elf.home("aligned"), elf.home("bss_end")), (".text", ".data", ".bss"), "sections")
    for name in ("number", "absolute"):
        expect(elf.sym(name)["shndx"], SHN_ABS, f"section of {name}")


@case(differs={"lld": "takes a plain number for an address and refuses to go back to it"})
def number_for_dot_counts_from_the_section(t):
    """Inside an output section, `. = 0x40` means its start and 0x40."""
    got = assigned(t, """
        SECTIONS { .text 0x10000 : { *(.text) . = 0x40; here = .; . = here + 8; there = .; . = . + 8; last = .; } }""")
    expect(picked(got, "here", "there", "last"), (0x10040, 0x10048, 0x10050), "addresses")


@case
def what_stands_further_down_is_known(t):
    """Expressions may use sizes, addresses and symbols that come later in the script."""
    got = assigned(t, """
        SECTIONS {
          total = SIZEOF(.text) + SIZEOF(.data);
          data_at = ADDR(.data);
          copy = later + 1;
          . = 0x1000 + SIZEOF(.data) * 16;
          .text : { *(.text) }
          .data ALIGN(0x100) : { *(.data) later = .; }
        }""", more=bytes_in(".data", [1, 2, 3], RW))
    expect(picked(got, "total", "data_at", "copy", "later"), (4, 0x1100, 0x1104, 0x1103), "values")


@case
def load_addresses_follow_at(t):
    """AT(...) sets a load address, and the sections behind keep the distance to it."""
    a = t.obj("a.s", RET + bytes_in(".rodata", [1]) + bytes_in(".data", [2] * 4, RW) + section(".bss", " .zero 8", BSS))
    elf = t.elf(t.ld("p", a, script(t, """
        BASE = 0xffffffff80000000;
        SECTIONS {
          . = BASE + 0x100000;
          .text : AT(ADDR(.text) - BASE) { *(.text) }
          . = ALIGN(0x1000);
          .rodata : { *(.rodata) }
          . = ALIGN(0x1000);
          .data : AT(0x700000) { *(.data) }
          .bss : { *(.bss) }
          rodata_lma = LOADADDR(.rodata);
          data_lma = LOADADDR(.data);
          bss_lma = LOADADDR(.bss);
        }""")))
    got = {s["name"]: s["value"] for s in elf.symbols()}
    expect(picked(got, "rodata_lma", "data_lma", "bss_lma"), (0x101000, 0x700000, 0x700004), "LOADADDR")
    paddr = {ph["p_vaddr"] & 0xffffffff: ph["p_paddr"] for ph in elf.segments(PT_LOAD)}
    expect(paddr.get(0x80102000), 0x700000, "p_paddr of the data")
    expect(paddr.get(0x80100000), 0x100000, "p_paddr of the code")


@case
def regions_hold_their_sections(t):
    """>region puts a section behind the last one there, and AT>region its contents elsewhere."""
    a = t.obj("a.s", RET + bytes_in(".rodata", [1] * 3) + bytes_in(".data", [2] * 4, RW) +
              section(".bss", " .zero 8", BSS))
    elf = t.elf(t.ld("p", a, script(t, """
        MEMORY { rom (rx) : ORIGIN = 0x8000000, LENGTH = 64K   ram (rw) : org = 0x20000000, len = 0x2000 }
        REGION_ALIAS("LOADS", rom);
        SECTIONS {
          .text : { *(.text) } > rom
          .rodata : ALIGN(4) { *(.rodata) } > rom
          .data : ALIGN(4) { data_start = .; *(.data) data_end = .; } > ram AT> LOADS
          .bss : ALIGN(4) { *(.bss) } > ram
          data_load = LOADADDR(.data);
          stack_top = ORIGIN(ram) + LENGTH(ram);
        }""")))
    got = {s["name"]: s["value"] for s in elf.symbols()}
    expect({n: elf.section(n)["sh_addr"] for n in (".text", ".rodata", ".data", ".bss")},
           {".text": 0x8000000, ".rodata": 0x8000004, ".data": 0x20000000, ".bss": 0x20000004}, "addresses")
    expect(picked(got, "data_load", "stack_top"), (0x8000008, 0x20002000), "LOADADDR, LENGTH")


@case(differs={"bfd": "counts read-only data as writable, unless the region is named"})
def regions_are_chosen_by_attributes(t):
    """A section that names no region goes to the first one for sections like it."""
    a = t.obj("a.s", RET + bytes_in(".data", [2] * 4, RW) + bytes_in(".rodata", [3]))
    elf = t.elf(t.ld("p", a, script(t, """
        MEMORY { ram (w!x) : ORIGIN = 0x20000, LENGTH = 1K  rom (rx) : ORIGIN = 0x10000, LENGTH = 1K }
        SECTIONS { .text : { *(.text) }  .data : { *(.data) }  .rodata : { *(.rodata) } }""")))
    expect([elf.section(n)["sh_addr"] for n in (".text", ".data", ".rodata")], [0x10000, 0x20000, 0x10001], "addresses")


@case
def full_region_is_refused(t):
    """What doesn't fit into a region is an error that names it."""
    a = t.obj("a.s", RET + section(".data", " .zero 100", RW))
    r = t.ld_try("-o", "p", a, script(t, """
        MEMORY { rom : ORIGIN = 0, LENGTH = 1K  small : ORIGIN = 0x10000, LENGTH = 90 }
        SECTIONS { .text : { *(.text) } > rom  .data : { *(.data) } > small }"""))
    t.refused(r, "NPKLD-SCR-008", "small, by 10 bytes, beginning with .data")


@case(differs={"lld": "wants a region for every section"})
def empty_sections_need_no_region(t):
    """Assemblers add an empty .data and .bss to every object, and nobody has to say where they go."""
    a = t.obj("a.s", RET)
    for data in "", ".data : { *(.data) } .bss : { *(.bss) }":
        elf = t.elf(t.ld("p", a, script(t, "MEMORY { ram : ORIGIN = 0x7000, LENGTH = 1K } SECTIONS { .text 0x7c00 : { *(.text) } " + data + " }")))
        expect(elf.section(".text")["sh_addr"], 0x7c00, "address")
    b = t.obj("b.s", RET + bytes_in(".data", [1], RW))
    r = t.ld_try("-o", "p", b, script(t, "MEMORY { ram : ORIGIN = 0x7000, LENGTH = 1K } SECTIONS { .text 0x7c00 : { *(.text) } }"))
    t.refused(r, "NPKLD-SCR-015", ".data")


@case(differs={"bfd": "only warns about a region that doesn't exist"})
def unknown_regions_are_refused(t):
    """A region that doesn't exist, or none for a section, is an error."""
    a = t.obj("a.s", RET + bytes_in(".data", [1], RW))
    memory = "MEMORY { rom (rx!w) : ORIGIN = 0, LENGTH = 1K }\n"
    r = t.ld_try("-o", "p", a, script(t, memory + "SECTIONS { .text : { *(.text) } > rim }"))
    t.refused(r, "NPKLD-SCR-015", "rim")
    r = t.ld_try("-o", "p", a, script(t, memory + "SECTIONS { .text : { *(.text) } > rom\n .data : { *(.data) } }"))
    t.refused(r, "NPKLD-SCR-015", "line 3: .data")


# --- expressions -------------------------------------------------------------

@case
def operators_bind_as_in_c(t):
    """Precedence, functions and suffixes of numbers."""
    wanted = {  # GNU ld reads "l" and "o" as LENGTH and ORIGIN
        "a = 1 + 2 * 3": 7, "b = (1 + 2) * 3": 9, "c = 20 - 5 - 3": 12, "d = 1 << 4 | 3": 19, "e = 7 & 3 ^ 1": 2,
        "f = 1 ? 5 : 6": 5, "g = 0 ? 5 : 1 ? 7 : 8": 7, "h = 3 > 2 && 2 > 3 || 1 == 1": 1, "i = ~0 & 0xff": 255,
        "j = !5 + 1": 1, "k = 2K + 1M": 0x100800, "A = MAX(3, 9) - MIN(3, 9)": 6, "m = ALIGN(0x1234, 0x100)": 0x1300,
        "n = 17 / 5 + 17 % 5": 5, "B = 0x10 != 16": 0, "p = -1": 0xFFFFFFFFFFFFFFFF,
        "r = 1 + (2 << 3)": 17, "s = 100 >= 100": 1, "t = 0xFF >> 4": 15, "u = LOG2CEIL(1000)": 10,
        "w = 4 - -3": 7, "x = CONSTANT(COMMONPAGESIZE)": 4096,
        "y = ALIGNOF(.text)": 32, "z = SEGMENT_START(\"none\", 0x77)": 0x77,
    }
    text = "SECTIONS { .text : { *(.text) } " + " ".join(f"{e};" for e in wanted) + " }"
    got = assigned(t, text, more=".text\n .p2align 5\n nop\n")
    for expression, value in wanted.items():
        expect(got[expression[0]], value, expression)


@case(differs={"lld": "divides without signs"})
def division_has_signs(t):
    """Quotients are rounded towards zero, and remainders have the sign of the dividend."""
    wanted = {"a": ("-4 / 2 + 10", 8), "b": ("-7 / 2", -3), "c": ("7 / -2", -3), "d": ("-7 / -2", 3),
              "e": ("-7 % 4", -3), "f": ("7 % -4", 3)}
    if t.linker != "bfd":  # which crashes
        wanted["g"] = ("(1 << 63) / -1", 1 << 63)
    got = assigned(t, "SECTIONS { .text : { *(.text) } " + " ".join(f"{n} = {e};" for n, (e, _) in wanted.items()) + " }")
    for name, (expression, value) in wanted.items():
        expect(got[name], value & (1 << 64) - 1, expression)


@case
def assignments_with_operators(t):
    """`x += 1` and its like, for symbols and for `.`."""
    got = assigned(t, """
        SECTIONS {
          a = 5; a += 3; b = 5; b -= 1; c = 5; c *= 4; d = 50; d /= 7; e = 1; e <<= 5; f = 64; f >>= 2;
          g = 6; g &= 3; h = 6; h |= 1; . = 0x1000; . += 0x234; i = .; .text : { *(.text) }
        }""")
    expect(picked(got, *"abcdefghi"), (8, 4, 20, 7, 32, 16, 2, 7, 0x1234), "values")


@case
def division_by_zero_is_refused(t):
    """An expression without a value is an error with its line."""
    r = t.ld_try("-o", "p", t.obj("a.s", RET), script(t, "a = 0;\nb = 5 / a;\nSECTIONS { .text : { *(.text) } }"))
    t.refused(r, "NPKLD-SCR-013", "line 2: division by zero")


@case
def undefined_symbol_in_a_script_is_refused(t):
    """A script can't use a symbol that nobody defines, unless it asks with DEFINED."""
    a = t.obj("a.s", RET)
    r = t.ld_try("-o", "p", a, script(t, "SECTIONS { .text : { *(.text) }\n x = nowhere + 4; }"))
    t.refused(r, "NPKLD-SYM-002", "line 2: nowhere")
    got = assigned(t, "SECTIONS { x = DEFINED(nowhere) ? nowhere : 3; y = DEFINED(_start) ? 4 : 5; .text : { *(.text) } }")
    expect(picked(got, "x", "y"), (3, 4), "DEFINED")


@case(differs={"lld": "checks an ASSERT in the first pass, before it knows sizes"})
def assertions_are_checked_at_the_end(t):
    """ASSERT sees the final values, wherever it stands."""
    a = t.obj("a.s", RET)
    text = "ASSERT(SIZEOF(.text) == {}, \"wrong size\")\nSECTIONS {{ .text : {{ *(.text) ASSERT(. < {}, \"too far\"); }} }}"
    t.ld("p", a, script(t, text.format(1, "0x1000")))
    t.refused(t.ld_try("-o", "p", a, script(t, text.format(2, "0x1000"))), "NPKLD-SCR-009", "line 1: wrong size")
    t.refused(t.ld_try("-o", "p", a, script(t, text.format(1, "0"))), "NPKLD-SCR-009", "line 2: too far")


# --- symbols -----------------------------------------------------------------

@case
def provide_only_what_is_needed(t):
    """PROVIDE defines a symbol that something refers to and no object defines."""
    a = t.obj("a.s", ".text\n.globl _start, mine\n_start: .quad wanted, secret\nmine: .byte 0\n")
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS {
          .text 0x1000 : { *(.text) }
          PROVIDE(wanted = 5); PROVIDE(unwanted = 6); PROVIDE(mine = 7); PROVIDE_HIDDEN(secret = 8);
          HIDDEN(own = 9); plain = 10;
        }""")))
    names = elf.sym_names()
    expect("unwanted" in names, False, "unwanted is there")
    expect([elf.sym(n)["value"] for n in ("wanted", "mine", "secret", "own", "plain")], [5, 0x1010, 8, 9, 10], "values")
    expect([elf.sym(n)["bind"] for n in ("secret", "own", "plain")], [STB_LOCAL, STB_LOCAL, STB_GLOBAL], "binding")
    expect(elf.content(".text")[:16], (5).to_bytes(8, "little") + (8).to_bytes(8, "little"), "references")


@case
def assignment_replaces_an_objects_symbol(t):
    """A script's symbol counts more than an object's of the same name."""
    a = t.obj("a.s", ".text\n.globl _start, both\n_start: .quad both\nboth: .byte 0\n")
    elf = t.elf(t.ld("p", a, script(t, "SECTIONS { .text 0x1000 : { *(.text) } both = 0x77; }")))
    expect((elf.sym("both")["value"], elf.content(".text")[0]), (0x77, 0x77), "both")


@case
def symbol_can_stand_for_another(t):
    """`new = old` gives a function another name, with its address and section."""
    a = t.obj("a.s", ".text\n.globl _start, real\n_start: call other\n ret\n.type real,@function\nreal: ret\n")
    elf = t.elf(t.ld("p", a, script(t, "other = real; SECTIONS { .text 0x1000 : { *(.text) } }")))
    expect((elf.sym("other")["value"], elf.home("other")), (elf.sym("real")["value"], ".text"), "other")
    expect(elf.sym("other")["type"], STT_FUNC, "type of other")


@case(differs={"bfd": "doesn't look for the names in an expression in archives"})
def script_takes_members_from_archives(t):
    """What an expression needs, and what a PROVIDE in use needs, comes from archives."""
    t.obj("one.s", ".globl one\n.data\n .byte 1\none: .byte 2\n")
    t.obj("two.s", ".globl two\n.data\n .byte 3\ntwo: .byte 4\n")
    t.obj("three.s", ".globl three\n.data\nthree: .byte 5\n")
    t.ar("lib.a", "one.o", "two.o", "three.o")
    a = t.obj("a.s", ".text\n.globl _start\n_start: .quad alias\n")
    elf = t.elf(t.ld("p", a, "lib.a", script(t, """
        SECTIONS { .text 0x1000 : { *(.text) } .data 0x2000 : { *(.data) }
          first = one; PROVIDE(alias = two); PROVIDE(unused = three); }""")))
    expect("three" in elf.sym_names(), False, "three was taken")
    expect((elf.sym("first")["value"], elf.sym("alias")["value"]), (elf.sym("one")["value"], elf.sym("two")["value"]),
           "values")


@case
def addresses_in_a_pie_are_relocated(t):
    """A script's address moves with the image, a number doesn't."""
    a = t.obj("a.c", """
        extern char data_start[], marker[], size[]; char *where = data_start, *what = size; int value = 3;
        int main(void){ return !(where <= (char*)&value && (char*)&value < marker && (unsigned long)what == 0x123); }""", "-fPIE")
    t.file("s.ld", """
        SECTIONS {
          . = SIZEOF_HEADERS;""" + DYNAMIC + """
          .rodata : { *(.rodata*) }
          .eh_frame : { *(.eh_frame) }
          . = ALIGN(0x1000);
          """ + CODE + """
          . = ALIGN(0x1000);
          .init_array : { *(.init_array) } .fini_array : { *(.fini_array) } .dynamic : { *(.dynamic) }
          .got : { *(.got .got.plt) }
          .data : { data_start = .; *(.data) marker = .; } .bss : { *(.bss) }
          size = 0x123;
        }""")
    t.prints(t.link("p", a, "-pie", "-Wl,-Ts.ld"), "")


@case(differs={"bfd": "only knows them for input sections of that name"})
def start_and_stop_go_by_output_names(t):
    """__start_x speaks of the output section x, which a script may fill from others."""
    a = t.obj("a.s", RET + section(".data", " .quad __start_things, __stop_things", RW) +
              bytes_in("part.a", [1, 2]) + bytes_in("part.b", [3]))
    elf = t.elf(t.ld("p", a, script(t, "SECTIONS { .text 0x1000 : { *(.text) } things : { *(part.*) } .data : { *(.data) } }")))
    start = elf.section("things")["sh_addr"]
    expect(elf.content(".data"), start.to_bytes(8, "little") + (start + 3).to_bytes(8, "little"), "__start and __stop")


# --- which section goes where ------------------------------------------------

@case
def first_pattern_that_fits_counts(t):
    """A section goes to the first pattern in the script that takes it, and only there."""
    a = t.obj("a.s", RET + bytes_in(".rodata.a", [1]) + bytes_in(".rodata.b", [2]) + bytes_in(".rodata", [3]))
    b = t.obj("b.s", bytes_in(".rodata.a", [4]) + bytes_in(".rodata.c", [5]))
    elf = t.elf(t.ld("p", a, b, script(t, """
        SECTIONS {
          .text 0x1000 : { *(.text) }
          .first : { *b.o(.rodata.a) *(.rodata.b) }
          .second : { *(.rodata.[ab]) }
          .third : { *(.rodata .rodata.?) }
        }""")))
    expect([list(elf.content(n)) for n in (".first", ".second", ".third")], [[4, 2], [1], [3, 5]], "contents")


@case(differs={"lld": "applies EXCLUDE_FILE to all the patterns behind it"})
def files_can_be_excluded(t):
    """EXCLUDE_FILE, for one pattern or for all behind it, and archive:member."""
    for name, value in (("a", 1), ("b", 2), ("c", 3)):
        t.obj(f"{name}.s", (RET if name == "a" else f".globl {name}\n.set {name}, 0\n") + bytes_in(".rodata", [value]) +
              bytes_in(".extra", [value + 10]))
    t.ar("lib.a", "c.o")
    elf = t.elf(t.ld("p", "a.o", "b.o", "-u", "c", "lib.a", script(t, """
        SECTIONS {
          .text 0x1000 : { *(.text) }
          .member : { *lib.a:c.o(.rodata) }
          .loose : { :*b.o(.extra) }
          .others : { *(EXCLUDE_FILE(*a.o) .rodata .extra) }
          .rest : { *(.rodata .extra) }
        }""")))
    expect([list(elf.content(n)) for n in (".member", ".loose", ".others", ".rest")], [[3], [12], [11, 2, 13], [1]],
           "contents")


@case
def patterns_can_sort(t):
    """SORT_BY_NAME, SORT_BY_ALIGNMENT, SORT_BY_INIT_PRIORITY, and one inside another."""
    a = t.obj("a.s", RET + "".join(
        bytes_in(f".n.{name}", [value]) for name, value in (("c", 3), ("a", 1), ("b", 2))) + "".join(
        section(f".al.{i}", f" .p2align {p}\n .byte {i}") for i, p in enumerate((0, 3, 1, 2))) + "".join(
        bytes_in(f".p.{number}", [value]) for number, value in (("200", 2), ("00030", 1), ("65535", 3))) + "".join(
        section(f".two.{name}", f" .p2align {p}\n .byte {v}")
        for name, p, v in (("b", 1, 3), ("a", 1, 2), ("z", 2, 1))))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS {
          .text 0x1000 : { *(.text) }
          .names : { *(SORT(.n.*)) }
          .aligned : { *(SORT_BY_ALIGNMENT(.al.*)) }
          .numbers : { *(SORT_BY_INIT_PRIORITY(.p.*)) }
          .both : { *(SORT_BY_ALIGNMENT(SORT_BY_NAME(.two.*))) }
        }""")))
    expect(list(elf.content(".names")), [1, 2, 3], ".names")
    expect([b for b in elf.content(".aligned")], [1, 0, 0, 0, 3, 0, 2, 0], ".aligned")
    expect(list(elf.content(".numbers")), [1, 2, 3], ".numbers")
    expect([b for b in elf.content(".both") if b], [1, 2, 3], ".both")


@case(differs={"lld": "sorts what each pattern takes by itself, and leaves the rest where it stands"})
def patterns_of_a_statement_sort_together(t):
    """What several patterns with the same SORT take is sorted together, in front of what isn't sorted."""
    a = t.obj("a.s", RET + "".join(
        section(name, f" .p2align {p}\n .byte {v}") for name, p, v in (
            (".m.5", 0, 0x50), (".a.1", 1, 0xa1), (".b.2", 3, 0xb2), (".a.3", 4, 0xa3), (".m.4", 0, 0x40), (".b.4", 2, 0xb4),
            (".b.0", 0, 0xb0))))
    for patterns, order in (("SORT(.b.*) SORT(.a.*)", [0xa1, 0xa3, 0xb0, 0xb2, 0xb4]),
                            ("SORT_BY_ALIGNMENT(.a.*) SORT_BY_ALIGNMENT(.b.*)", [0xa3, 0xb2, 0xb4, 0xa1, 0xb0]),
                            (".m.4 SORT_BY_INIT_PRIORITY(.b.*) .m.5 SORT_BY_INIT_PRIORITY(.a.*)",
                             [0xb0, 0xa1, 0xb2, 0xa3, 0xb4, 0x50, 0x40]),
                            ("SORT_NONE(.b.*) .a.*", [0xa1, 0xb2, 0xa3, 0xb4, 0xb0])):
        elf = t.elf(t.ld("p", a, script(t, "SECTIONS { .text : { *(.text) } .all : { *(%s) } }" % patterns)))
        expect([b for b in elf.content(".all") if b], order, patterns)


@case(differs={"lld": "turns the order of the inputs around, and leaves what has no number in it"})
def reverse_sorts_from_the_end(t):
    """REVERSE turns a sorted pattern around, and sorts by name if nothing else is said."""
    a = t.obj("a.s", RET + "".join(bytes_in(name, [v]) for name, v in (
        (".m.b", 0xb), (".m.2", 2), (".m.a", 0xa), (".m.10", 0x10), (".m.a", 0xaa))))
    for pattern, order in (("REVERSE(.m.*)", [0xb, 0xa, 0xaa, 2, 0x10]),
                           ("REVERSE(SORT_BY_NAME(.m.*))", [0xb, 0xa, 0xaa, 2, 0x10]),
                           ("SORT(REVERSE(EXCLUDE_FILE(b.o) .m.*))", [0xb, 0xa, 0xaa, 2, 0x10]),
                           ("SORT_BY_INIT_PRIORITY(.m.*)", [2, 0x10, 0xa, 0xaa, 0xb]),
                           ("REVERSE(SORT_BY_INIT_PRIORITY(.m.*))", [0xb, 0xa, 0xaa, 0x10, 2])):
        elf = t.elf(t.ld("p", a, script(t, "SECTIONS { .text : { *(.text) } .all : { *(%s) } }" % pattern)))
        expect(list(elf.content(".all")), order, pattern)
    text = "SECTIONS { .text : { *(.text) } .all : { *(REVERSE(SORT_BY_ALIGNMENT(.m.*))) } }"
    t.refused(t.ld_try("-o", "p", a, script(t, text)), "NPKLD-SCR-003", "REVERSE")


@case
def option_sorts_what_the_script_does_not(t):
    """--sort-section sorts what patterns without SORT take, and what a single SORT finds equal."""
    a, b = (t.obj(name, code + "".join(section(sec, f" .p2align {p}\n .byte {v}", RW) for sec, p, v in secs))
            for name, code, secs in (
                ("a.s", RET, ((".m.d", 0, 0xd), (".m.c", 0, 0xc), (".m.a", 1, 0xa), (".m", 2, 1))),
                ("b.s", "", ((".m.b", 2, 0xb), (".m.a", 3, 0xaa), (".m", 0, 2)))))
    for patterns, how, wanted in (
            ("*(.m .m.*)", "name", [1, 2, 0xa, 0xaa, 0xb, 0xc, 0xd]),
            ("*(.m .m.*)", "alignment", [0xaa, 1, 0xb, 0xa, 0xd, 0xc, 2]),
            ("*(.m) *(.m.*)", "alignment", [1, 2, 0xaa, 0xb, 0xa, 0xd, 0xc]),
            ("*(SORT_NONE(.m.*))", "name", [0xd, 0xc, 0xa, 0xb, 0xaa]),
            ("*(SORT(.m.*))", "alignment", [0xaa, 0xa, 0xb, 0xc, 0xd]),
            ("*(SORT_BY_ALIGNMENT(.m.*))", "name", [0xaa, 0xb, 0xa, 0xc, 0xd]),
            ("*(SORT(SORT_BY_ALIGNMENT(.m.*)))", "name", [0xaa, 0xa, 0xb, 0xc, 0xd]),
            ("*(SORT_BY_INIT_PRIORITY(.m.*))", "alignment", [0xa, 0xaa, 0xb, 0xc, 0xd])):
        if t.linker == "lld" and "PRIORITY" in patterns:  # sorts constructors by alignment then
            continue
        elf = t.elf(t.ld("p", a, b, script(t, "SECTIONS { .text : { *(.text) } .all : { %s } }" % patterns), "--sort-section=" + how))
        expect([v for v in elf.content(".all") if v], wanted, f"{patterns} by {how}")


@case(differs={"lld": "can't sort files"})
def files_are_sorted_by_name(t):
    """SORT and REVERSE around the file sort by its path, and by the names of members in an archive."""
    inputs = [t.obj("z.s", RET + bytes_in(".m.1", [0x21]) + bytes_in(".m.0", [0x20]))]
    for name, v in (("c", 3), ("y", 0x19), ("a", 1), ("b", 2)):
        inputs.append(t.obj(name + ".s", bytes_in(".m.1", [v << 4 & 0xff | 1]) + bytes_in(".m.0", [v << 4 & 0xff])))
    t.ar("m.a", inputs[1], inputs[3])  # c and a
    order = [inputs[0], inputs[2], "--whole-archive", "m.a", "--no-whole-archive", inputs[4]]
    for files, patterns, values in (
            ("SORT(*)", ".m.*", [0x21, 0x20, 0x11, 0x10, 0x31, 0x30, 0x91, 0x90, 0x21, 0x20]),
            ("SORT_BY_NAME(*)", "SORT(.m.*)", [0x20, 0x21, 0x10, 0x11, 0x30, 0x31, 0x90, 0x91, 0x20, 0x21]),
            ("REVERSE(*)", ".m.0", [0x20, 0x90, 0x30, 0x10, 0x20]),
            ("REVERSE(SORT(*))", "REVERSE(.m.*)", [0x21, 0x20, 0x91, 0x90, 0x31, 0x30, 0x11, 0x10, 0x21, 0x20]),
            ("SORT(EXCLUDE_FILE(z.o *y.o) *)", ".m.0", [0x20, 0x10, 0x30]),
            ("SORT_NONE(*)", ".m.0", [0x20, 0x90, 0x30, 0x10, 0x20])):
        text = "SECTIONS { .text : { *(.text) } .all : { KEEP(%s(%s)) } }" % (files, patterns)
        elf = t.elf(t.ld("p", *order, script(t, text)))
        expect(list(elf.content(".all")), values, files + patterns)
    t.refused(t.ld_try("-o", "p", *order, script(t, "SECTIONS { .all : { SORT_BY_ALIGNMENT(*)(.m.*) } }")), "NPKLD-SCR-003",
              "SORT_BY_ALIGNMENT")


@case
def flags_choose_sections(t):
    """INPUT_SECTION_FLAGS takes only sections that have some flags, and don't have others."""
    a = t.obj("a.s", RET + bytes_in(".m.ro", [1]) + bytes_in(".m.rw", [2], RW) + bytes_in(".m.code", [3], RX) +
              section(".m.text", '.asciz "t"', '"aMS",@progbits,1'))
    b = t.obj("b.s", bytes_in(".m.ro", [4]) + bytes_in(".m.rw", [5], RW))
    for flags, files, values in (("SHF_WRITE", "*", [2, 5]), ("SHF_ALLOC & !SHF_WRITE", "*", [1, 3, ord("t"), 0, 4]),
                                 ("!SHF_WRITE & !SHF_MERGE & !SHF_EXECINSTR", "*", [1, 4]),
                                 ("SHF_MERGE&SHF_STRINGS", "a.o", [ord("t"), 0])):
        text = "SECTIONS { .text : { *(.text) } .all : { INPUT_SECTION_FLAGS(%s) %s(.m.*) } .rest : { *(.m.*) } }"
        elf = t.elf(t.ld("p", a, b, script(t, text % (flags, files))))
        expect(list(elf.content(".all")), values, flags)
        expect(len(elf.content(".all")) + len(elf.content(".rest")), 7, "bytes of both")
    text = "SECTIONS { .text : { *(.text) } .all : { KEEP(INPUT_SECTION_FLAGS(SHF_WRITE) *(.m.*)) } .rest : { *(.m.*) } }"
    elf = t.elf(t.ld("p", a, b, "--gc-sections", script(t, text)))
    expect(list(elf.content(".all")), [2, 5], "with --gc-sections")
    if t.npkld:
        text = "SECTIONS { .text : { *(.text) } .all : { INPUT_SECTION_FLAGS(SHF_WRITE) EXCLUDE_FILE(a.o) *(.m.*) } }"
        expect(list(t.elf(t.ld("p", a, b, script(t, text))).content(".all")), [5], "with EXCLUDE_FILE")
        for flags in ("SHF_WRITABLE", "", "SHF_ALLOC && SHF_WRITE", "SHF_ALLOC | SHF_WRITE"):
            t.refused(t.ld_try("-o", "p", a, script(t, "SECTIONS { .all : { INPUT_SECTION_FLAGS(%s) *(*) } }" % flags)),
                      "NPKLD-SCR-002", "line 1")


@case(differs={"lld": "takes ASCIZ for the name of a file"})
def texts_in_a_section(t):
    """ASCIZ puts a text with a zero at its end into a section, with a few signs behind backslashes."""
    a = t.obj("a.s", RET)
    text = r"""SECTIONS { .text : { *(.text) } .t : {
        first = .; ASCIZ "This is 16 bytes" second = .; ASCIZ "" ASCIZ word ; BYTE(9)
        ASCIZ "a\tb\r\n\\ \q \101\1012\400\7" last = .; } }"""
    elf = t.elf(t.ld("p", a, script(t, text)))
    expect(elf.content(".t"), b"This is 16 bytes\0\0word\0\x09a\tb\r\n\\ q AA2 0\x07\0", ".t")
    start = elf.section(".t")["sh_addr"]
    expect([elf.sym(n)["value"] - start for n in ("first", "second", "last")], [0, 17, elf.section(".t")["sh_size"]], "symbols")
    if t.npkld:
        t.refused(t.ld_try("-o", "p", a, script(t, "SECTIONS { .t : { ASCIZ ; } }")), "NPKLD-SCR-002", "ASCIZ")


@case
def keep_protects_from_gc(t):
    """KEEP makes a section a root, and what it refers to stays as well."""
    a = t.obj("a.s", RET + section(".table", " .quad used") + bytes_in(".dead", [1]) +
              section(".text.used", ".globl used\nused: ret", RX) + section(".text.dead", ".globl dead\ndead: ret", RX))
    elf = t.elf(t.ld("p", a, "--gc-sections", script(t, """
        SECTIONS { .text 0x1000 : { *(.text .text.*) } .table : { KEEP(*(.table)) } .dead : { *(.dead) } }""")))
    expect(("used" in elf.sym_names(), "dead" in elf.sym_names()), (True, False), "functions that stay")
    expect((".table" in elf.section_names(), ".dead" in elf.section_names()), (True, False), "sections that stay")


@case
def discarded_sections_are_gone(t):
    """/DISCARD/ drops sections, but not those that something needs."""
    a = t.obj("a.s", RET + bytes_in(".junk", [1]) + bytes_in(".data", [2], RW))
    text = "SECTIONS {{ .text 0x1000 : {{ *(.text) }} /DISCARD/ : {{ *({}) }} .data : {{ *(.data) }} }}"
    elf = t.elf(t.ld("p", a, script(t, text.format(".junk .comment .note*"))))
    expect([n for n in elf.section_names() if n in (".junk", ".comment", ".note.gnu.property")], [], "sections")
    b = t.obj("b.s", RET + " .quad gone\n" + section(".junk", ".globl gone\ngone: .byte 1"))
    t.refused(t.ld_try("-o", "p", b, script(t, text.format(".junk"))), "NPKLD-REL-009", "gone")


@case
def what_describes_a_discarded_section_goes_too(t):
    """/DISCARD/ takes along what describes a section, and what describes that."""
    a = t.obj("a.s", RET + section("gone", ".quad 1") + section("about", ".quad 2", '"ao",@progbits,gone')
              + section("deeper", ".quad 3", '"ao",@progbits,about') + section("other", ".quad 4", '"ao",@progbits,.text'))
    names = t.elf(t.ld("p", a, script(t, "SECTIONS { .text 0x1000 : { *(.text) } /DISCARD/ : { *(gone) } }"))).section_names()
    expect([n in names for n in ("gone", "about", "deeper", "other")], [False, False, False, True], "sections in the output")


@case
def orphans_go_to_their_like(t):
    """A section that the script doesn't mention stands behind the last one with its flags."""
    a = t.obj("a.s", RET + bytes_in(".rodata", [1]) + bytes_in(".data", [2], RW) + section(".bss", " .zero 4", BSS) +
              section(".text.lost", " ret", RX) + bytes_in(".lost", [3]) + bytes_in(".lostdata", [4], RW) +
              section(".lostbss", " .zero 4", BSS))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS { . = 0x10000; .rodata : { *(.rodata) } . = 0x20000; .text : { *(.text) } text_end = .;
                   . = 0x30000; .data : { *(.data) } .bss : { *(.bss) } _end = .; }""")))
    at = {n: elf.section(n)["sh_addr"] >> 16 for n in (".lost", ".text.lost", ".lostdata", ".lostbss")}
    expect(at, {".lost": 1, ".text.lost": 2, ".lostdata": 3, ".lostbss": 3}, "where they went")
    expect(elf.section(".lostbss")["sh_addr"] >= elf.section(".bss")["sh_addr"] + 4, True, ".lostbss behind .bss")
    expect(elf.section(".lostdata")["sh_addr"] < elf.section(".bss")["sh_addr"], True, ".lostdata before .bss")


@case
def orphans_can_be_reported(t):
    """--orphan-handling: place, warn, error or discard."""
    a = t.obj("a.s", RET + bytes_in(".lost", [3]))
    s = script(t, "SECTIONS { .text 0x1000 : { *(.text) } /DISCARD/ : { *(.note* .comment) } }")
    ways = [("place", 0, True), ("warn", 0, True), ("error", 1, None)]
    if t.linker != "lld":
        ways.append(("discard", 0, False))
    for how, rc, stays in ways:
        r = t.ld_try("-o", "p", a, s, f"--orphan-handling={how}")
        expect(r.rc != 0, rc != 0, f"--orphan-handling={how} fails")
        if stays is not None:
            expect(".lost" in t.elf("p").section_names(), stays, f"--orphan-handling={how} keeps it")
        if how in ("warn", "error"):
            expect_in(".lost", r.err, "message")
            if t.npkld:
                expect_in("NPKLD-SCR-010", r.err, "message")


@case
def only_if_picks_a_variant(t):
    """ONLY_IF_RO and ONLY_IF_RW choose by what the inputs are."""
    text = """SECTIONS {{ .text 0x1000 : {{ *(.text) }}
        .thing 0x10000 : ONLY_IF_RO {{ *(.thing) }}
        .thing 0x20000 : ONLY_IF_RW {{ *(.thing) }} }}""".format()
    for kind, address in ((RO, 0x10000), (RW, 0x20000)):
        elf = t.elf(t.ld("p", t.obj("a.s", RET + bytes_in(".thing", [1], kind)), script(t, text)))
        expect(elf.section(".thing")["sh_addr"], address, f"address with {kind}")


@case
def equal_strings_are_merged(t):
    """Mergeable sections are merged, wherever the script puts them."""
    kind = '"aMS",@progbits,1'
    a = t.obj("a.s", RET + " .quad one, two\n" + section(".rodata.str1.1", 'one: .string "same"\n .string "other"', kind))
    b = t.obj("b.s", ".data\n .quad three\n" + section(".rodata.str1.1", 'two: .string "x"\nthree: .string "same"', kind) +
              ".globl two\n")
    elf = t.elf(t.ld("p", a, b, "-O1", script(t, """
        SECTIONS { .text 0x1000 : { *(.text) }
                   .strings : { LONG(0x11223344) *(.rodata.*) end_of_strings = .; } .data : { *(.data) } }""")))
    data = elf.content(".strings")
    expect(data[:4], bytes([0x44, 0x33, 0x22, 0x11]), "number in front")
    expect(data.count(b"same\0"), 1, "copies of the string")
    base = elf.section(".strings")["sh_addr"]
    where = [int.from_bytes(p, "little") - base for p in (elf.content(".text")[1:9], elf.content(".text")[9:17],
                                                         elf.content(".data")[:8])]
    expect([data[w:data.index(b"\0", w)] for w in where], [b"same", b"x", b"same"], "strings that are referred to")
    expect(elf.sym("end_of_strings")["value"], base + len(data), "end of the strings")


# --- contents ----------------------------------------------------------------

@case(differs={"lld": "has no `.` in BYTE()"})
def script_can_write_data(t):
    """BYTE, SHORT, LONG and QUAD, with values that layout decides."""
    a = t.obj("a.s", RET + bytes_in(".data", [0xAA], RW))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS { .text 0x1000 : { *(.text) }
          .out : { BYTE(1) SHORT(0x203) LONG(0x4050607) QUAD(ADDR(.last)) *(.data) BYTE(.) SQUAD(-1) }
          .last 0x5000 : { LONG(SIZEOF(.out)) } }""")))
    out = elf.section(".out")
    here = (out["sh_addr"] + 16) & 0xFF
    expect(elf.content(".out"), bytes([1, 3, 2, 7, 6, 5, 4, 0, 0x50, 0, 0, 0, 0, 0, 0, 0xAA, here]) + b"\xff" * 8, ".out")
    expect((elf.content(".last"), out["sh_type"]), (bytes([25, 0, 0, 0]), SHT_PROGBITS), ".last")


@case
def fill_in_front_of_discarded_sections(t):
    """The name /DISCARD/ behind a pattern isn't a division."""
    a = t.obj("a.s", RET + bytes_in(".gone", [1]))
    for pattern, byte in ("0x90909090", 0x90), ("0x24242424 / 2", 0x12), ("(0x90909090)", 0x90):
        if t.linker == "lld" and "/" in pattern:
            continue  # does take the name for one there
        elf = t.elf(t.ld("p", a, script(t, "SECTIONS { .text 0x1000 : { *(.text) . = ALIGN(4); } =%s /DISCARD/ : { *(.gone) } }" % pattern)))
        expect(elf.content(".text")[-1], byte, "the last byte with =" + pattern)
        expect(".gone" in elf.section_names(), False, "the discarded section is there")


@case
def gaps_are_filled(t):
    """=pattern for a whole section, FILL from its place on."""
    a = t.obj("a.s", RET + bytes_in(".one", [1]) + section(".two", " .p2align 2\n .byte 2") + bytes_in(".three", [3]))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS { .text 0x1000 : { *(.text) }
          .a 0x2000 : { *(.one) *(.two) . = ALIGN(8); } =0xDEAD
          .b 0x3000 : { *(.three) . = ALIGN(4); FILL(0x99) BYTE(5) . += 3; } = 0x01020304
          .c 0x4000 : { BYTE(1) . = ALIGN(4); BYTE(2) } }""")))
    if t.linker == "lld":  # patterns have 4 bytes there, and begin at the section's start
        expect(elf.content(".c"), bytes([1, 0, 0, 0, 2]), ".c")
        return
    expect(elf.content(".a"), bytes([1, 0xDE, 0xAD, 0xDE, 2, 0xDE, 0xAD, 0xDE]), ".a")
    expect(elf.content(".b"), bytes([3, 1, 2, 3, 5, 0x99, 0x99, 0x99]), ".b")
    expect(elf.content(".c"), bytes([1, 0, 0, 0, 2]), ".c")


@case
def sections_without_contents(t):
    """(NOLOAD) keeps contents out of the file, (INFO) keeps a section out of memory."""
    a = t.obj("a.s", RET + bytes_in(".noload", [1, 2]) + bytes_in(".info", [3, 4]) + section(".bss", " .zero 5", BSS) +
              bytes_in(".after", [5]))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS { .text 0x1000 : { *(.text) }
          .noload (NOLOAD) : { *(.noload) } .after : { *(.after) } .bss : { *(.bss) } .info 0 (INFO) : { *(.info) } }""")))
    expect(elf.section(".noload")["sh_type"], SHT_NOBITS, "type of .noload")
    info = elf.section(".info")
    expect((info["sh_flags"] & SHF_ALLOC, elf.content(".info")), (0, bytes([3, 4])), ".info")
    expect(elf.section(".after")["sh_addr"], elf.section(".noload")["sh_addr"] + 2, "address of .after")


@case
def flags_come_from_the_inputs(t):
    """An output section has the flags and types of its inputs, also if data was added."""
    a = t.obj("a.s", RET + bytes_in(".data", [1], RW) + section(".note.x", " .long 0,0,0", '"a",@note') +
              section(".bss", " .zero 4", BSS))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS { .note : { *(.note.*) } .text 0x1000 : { *(.text) } .rw 0x2000 : { *(.data) BYTE(1) }
                   .zeros : { *(.bss) . += 8; } }""")))
    flags = {n: elf.section(n)["sh_flags"] & 7 for n in (".note", ".text", ".rw", ".zeros")}
    expect(flags, {".note": SHF_ALLOC, ".text": SHF_ALLOC | SHF_EXECINSTR, ".rw": SHF_ALLOC | SHF_WRITE,
                   ".zeros": SHF_ALLOC | SHF_WRITE}, "flags")
    expect([elf.section(n)["sh_type"] for n in (".note", ".zeros")], [SHT_NOTE, SHT_NOBITS], "types")
    expect(elf.section(".zeros")["sh_size"], 12, "size of .zeros")
    expect(len(elf.segments(PT_NOTE)), 1, "PT_NOTE")


# --- loads and program headers -----------------------------------------------

def loads(elf):
    return [(p["p_vaddr"], p["p_memsz"], p["p_flags"]) for p in elf.segments(PT_LOAD)]


@case
def loads_are_divided_by_flags(t):
    """Sections with other permissions get another load if they are on another page."""
    a = t.obj("a.s", RET + bytes_in(".rodata", [1] * 3) + bytes_in(".data", [2] * 5, RW) + section(".bss", " .zero 64", BSS))
    elf = t.elf(t.ld("p", a, "-z", "noexecstack", script(t, """
        SECTIONS { . = 0x10000; .text : { *(.text) } . = ALIGN(0x1000); .rodata : { *(.rodata) }
                   . = ALIGN(0x1000); .data : { *(.data) } .bss : { *(.bss) } }""")))
    got = [p for p in loads(elf) if p[1]]
    expect(got[0][2] & PF_X, PF_X, "flags of the code")
    expect([p for p in got if p[0] >= 0x11000], [(0x11000, 3, PF_R), (0x12000, 69, PF_R | PF_W)], "loads")
    data = [p for p in elf.segments(PT_LOAD) if p["p_vaddr"] == 0x12000][0]
    expect(data["p_filesz"], 5, "contents of the data")


@case
def page_with_everything_gets_a_warning(t):
    """A page that is writable and executable works, with a warning that can be turned off."""
    a = t.obj("a.s", RET + bytes_in(".data", [2], RW))
    s = script(t, "SECTIONS { . = 0x10000; .text : { *(.text) } .data : { *(.data) } }")
    r = t.ld_try("-o", "p", a, s)
    expect((r.rc, [p[2] for p in loads(t.elf("p"))][:1]), (0, [PF_R | PF_W | PF_X] if t.linker != "lld" else [PF_R | PF_X]),
           "exit code, flags")
    if t.linker == "lld":  # makes two loads on the same page, of which the second replaces the first
        return
    expect_in("NPKLD-LAY-004" if t.npkld else "RWX", r.err, "warning")
    r = t.ld_try("-o", "p", a, s, "--no-warn-rwx-segments")
    expect((r.rc, r.err), (0, ""), "without the warning")


@case(differs={"bfd": "adds a page for the headers if there is no room"})
def headers_need_room(t):
    """The headers of the file are only loaded if they fit in front of the first section."""
    a = t.obj("a.s", RET)
    text = "SECTIONS {{ .text {} : {{ *(.text) }} headers = SIZEOF_HEADERS; }}"
    elf = t.elf(t.ld("p", a, script(t, text.format("0x10000 + SIZEOF_HEADERS"))))
    size = elf.sym("headers")["value"]
    expect(size >= 64 + 56, True, "room for headers")
    first = elf.segments(PT_LOAD)[0]
    expect((first["p_vaddr"], first["p_offset"]), (0x10000, 0), "load with the headers")
    elf = t.elf(t.ld("p", a, script(t, text.format("0x10000"))))
    first = elf.segments(PT_LOAD)[0]
    expect((first["p_vaddr"], first["p_offset"] % 0x1000 == 0 and first["p_offset"] > 0), (0x10000, True), "load without")


@case
def start_of_the_headers(t):
    """__ehdr_start is 0 if the headers aren't loaded, so that programs don't take something else for them."""
    a = t.obj("a.s", RET + ".weak __ehdr_start\n.hidden __ehdr_start\n" + section(".rodata", " .quad __ehdr_start"))
    for start, wanted in (("0x10000 + SIZEOF_HEADERS", 0x10000), ("0x10000", 0)):
        elf = t.elf(t.ld("p", a, script(t, f"SECTIONS {{ . = {start}; .text : {{ *(.text) }} .rodata : {{ *(.rodata) }} }}")))
        expect(int.from_bytes(elf.content(".rodata"), "little"), wanted, f"__ehdr_start with the code at {start}")


@case(differs={"lld": "lists the loads in the order of their sections"})
def loads_ascend(t):
    """The loads are sorted by address, as ELF wants them, even if the sections of the script aren't."""
    a = t.obj("a.s", RET + bytes_in(".data", [2], RW) + bytes_in(".rodata", [3]))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS { .text 0x30000 : { *(.text) } .data 0x20000 : { *(.data) } .rodata 0x10000 : { *(.rodata) } }""")))
    expect([p[0] for p in loads(elf) if p[0] % 0x10000 == 0], [0x10000, 0x20000, 0x30000], "addresses of the loads")
    data = (t.dir / "p").read_bytes()
    for ph in elf.segments(PT_LOAD):
        name = {0x10000: ".rodata", 0x20000: ".data", 0x30000: ".text"}.get(ph["p_vaddr"])
        if name:
            expect(data[ph["p_offset"]:ph["p_offset"] + ph["p_filesz"]], elf.content(name), f"load of {name}")


@case(differs={"lld": "gives two sections one place in the file, and says so"})
def addresses_go_down_within_a_page(t):
    """What shares a page has one load, in whatever order the script lists the sections."""
    a = t.obj("a.s", ".globl _start\n_start: mov high(%rip), %edi\n sub low(%rip), %edi\n add zeros(%rip), %edi\n"
                     " mov $60, %eax\n syscall\n" + section(".low", "low: .long 2", RW) +
              section(".high", "high: .long 7", RW) + section(".zeros", "zeros: .zero 16", BSS))
    backward = "{} SECTIONS {{ .text 0x410000 : {{ *(.text) }} {}  .high 0x420100 : {{ *(.high) }} {}  .low 0x420000 : {{ *(.low) }}  .zeros : {{ *(.zeros) }} }}"
    region = """MEMORY {{ ram (rw) : ORIGIN = 0x420000, LENGTH = 64K }} {}
        SECTIONS {{ .text 0x410000 : {{ *(.text) }} {}  .low : {{ *(.low) }} >ram {}
          .high ALIGN(0x100) : {{ *(.high) }}  .zeros : {{ *(.zeros) }} >ram }}"""
    for text in (backward, region):
        for phdrs in (("PHDRS { text PT_LOAD; data PT_LOAD; }", ":text", ":data"), ("", "", "")):
            elf = t.elf(t.ld("p", a, script(t, text.format(*phdrs))))
            expect({n: elf.section(n)["sh_addr"] for n in (".low", ".high", ".zeros")},
                   {".low": 0x420000, ".high": 0x420100, ".zeros": 0x420004}, "addresses")
            expect(t.run("p").rc, 5, f"exit code with {text.format(*phdrs)}")


@case
def phdrs_lists_the_headers(t):
    """With PHDRS, the file has those headers and no others."""
    a = t.obj("a.s", RET + bytes_in(".rodata", [1] * 3) + bytes_in(".data", [2] * 4, RW) + section(".bss", " .zero 8", BSS) +
              section(".note.x", " .long 4,4,1\n .long 0,0", '"a",@note'))
    elf = t.elf(t.ld("p", a, script(t, """
        PHDRS { headers PT_PHDR PHDRS; code PT_LOAD FILEHDR PHDRS FLAGS(5); info PT_NOTE;
                rw PT_LOAD FLAGS(6) AT(0x900000); other 0x60000001 FLAGS(0x7); }
        SECTIONS {
          . = 0x400000 + SIZEOF_HEADERS;
          .note : { *(.note.*) } :code :info
          .text : { *(.text) } :code
          .rodata : { *(.rodata) }
          . = ALIGN(0x1000);
          .data : { *(.data) } :rw
          .bss : { *(.bss) }
        }""")))
    expect([(p["p_type"], p["p_flags"]) for p in elf.phdrs],
           [(6, 4), (PT_LOAD, 5), (PT_NOTE, 4), (PT_LOAD, 6), (0x60000001, 7)], "types and flags")
    size = 64 + 5 * 56
    header, code, note, rw, _ = elf.phdrs
    expect((header["p_offset"], header["p_vaddr"], header["p_filesz"]), (64, 0x400040, size - 64), "PT_PHDR")
    expect((code["p_offset"], code["p_vaddr"], code["p_filesz"]),
           (0, 0x400000, elf.section(".rodata")["sh_addr"] + 3 - 0x400000), "first load")
    expect((note["p_vaddr"], note["p_filesz"]), (0x400000 + size, 20), "PT_NOTE")
    expect((rw["p_vaddr"], rw["p_paddr"], rw["p_filesz"], rw["p_memsz"]), (0x401000, 0x900000, 4, 12), "second load")


@case
def sections_can_stay_out_of_loads(t):
    """:NONE takes sections out of all headers until another one is named."""
    a = t.obj("a.s", RET + bytes_in(".rodata", [1] * 3) + bytes_in(".data", [2] * 4, RW))
    elf = t.elf(t.ld("p", a, script(t, """
        PHDRS { code PT_LOAD; }
        SECTIONS { . = 0x400000; .text : { *(.text) } :code .rodata 0x500000 : { *(.rodata) } :NONE .data : { *(.data) } }""")))
    expect(loads(elf), [(0x400000, 1, PF_R | PF_X)], "loads")
    expect((list(elf.content(".rodata")), list(elf.content(".data"))), ([1] * 3, [2] * 4), "contents")


@case
def kernel_with_phdrs_and_relocations(t):
    """The usual script of a kernel that a boot loader places: position-independent, with PHDRS."""
    a = t.obj("k.c", """
        extern char kernel_end[]; static int table[4] = {1, 2, 3, 4}; int *where = table; char *finish = kernel_end;
        const char text[] = "kernel"; int zeros[1000];
        void kmain(void){ for (;;) zeros[where[1]] += text[2]; }""", "-ffreestanding", "-fPIE", "-mno-red-zone", "-O1",
              "-fno-asynchronous-unwind-tables")
    elf = t.elf(t.ld("p", a, "-pie", "--no-dynamic-linker", "-z", "text", "-z", "max-page-size=0x1000", script(t, """
        OUTPUT_FORMAT(elf64-x86-64)
        ENTRY(kmain)
        PHDRS { text PT_LOAD FLAGS((1 << 0) | (1 << 2)); rodata PT_LOAD FLAGS((1 << 2)); data PT_LOAD FLAGS((1 << 1) | (1 << 2));
                dynamic PT_DYNAMIC FLAGS((1 << 1) | (1 << 2)); }
        SECTIONS {
          . = 0xffffffff80000000;
          .text : { *(.text .text.*) } :text
          . += CONSTANT(MAXPAGESIZE);
          .rodata : { *(.rodata .rodata.*) } :rodata
          .dynstuff : { *(.dynsym) } .dynstr : { *(.dynstr) } .gnu.hash : { *(.gnu.hash) } .hash : { *(.hash) }
          .rela : { *(.rela.*) }
          . += CONSTANT(MAXPAGESIZE);
          .data : { *(.data .data.*) } :data
          .got : { *(.got .got.plt) }
          .dynamic : { *(.dynamic) } :data :dynamic
          .bss : { *(.bss .bss.*) *(COMMON) } :data
          kernel_end = .;
          /DISCARD/ : { *(.eh_frame*) *(.note .note.*) *(.comment) }
        }""")))
    base = 0xffffffff80000000
    expect([p["p_type"] for p in elf.phdrs], [PT_LOAD, PT_LOAD, PT_LOAD, 2], "headers")
    expect(elf.e_entry, base, "entry")
    data = elf.section(".data")
    relative = {off: add & (1 << 64) - 1 for off, typ, _, add in elf.relocs(".rela") if typ == 8}
    expect(relative, {elf.sym("where")["value"]: elf.sym("table")["value"], elf.sym("finish")["value"]: elf.sym("kernel_end")["value"]},
           "relative relocations")
    expect(data["sh_addr"] > base + 0x2000, True, "address of .data")
    expect(elf.sym("kernel_end")["value"], elf.section(".bss")["sh_addr"] + elf.section(".bss")["sh_size"], "kernel_end")


@case(differs={"lld": "lets the header say where its sections are loaded, whatever the script says"})
def header_with_sections_loaded_elsewhere(t):
    """One header can't be right for addresses and for load addresses if the distances differ. Then the latter count."""
    a = t.obj("a.s", RET + bytes_in(".one", [1] * 14) + bytes_in(".two", [2] * 5) + bytes_in(".three", [3] * 4, RW) + section(".bss", " .zero 8", BSS))
    text = "PHDRS { text PT_LOAD; data PT_LOAD; } SECTIONS { .text 0x1000 : %s { *(.text) } :text %s .three : { *(.three) } .bss : { *(.bss) } }"
    for where, sections, vaddr, paddr, contents in (
            ("", "OVERLAY 0x2000 : AT(0x4000) { .one { *(.one) } .two { *(.two) } } :data", 0x2000, 0x4000, b"\1" * 14 + b"\2" * 5),
            ("", ".one 0x2000 : AT(0x4000) { *(.one) } :data .two 0x3000 : AT(0x4010) { *(.two) }", 0x2000, 0x4000, b"\1" * 14 + bytes(2) + b"\2" * 5),
            ("", ".one 0x2000 : AT(0x4010) { *(.one) } :data .two 0x3000 : AT(0x4000) { *(.two) }", 0x3000, 0x4000, b"\2" * 5 + b"\3" * 4)):
        elf = t.elf(t.ld("p", a, script(t, text % (where, sections))))
        data = elf.segments(PT_LOAD)[1]
        expect((data["p_vaddr"], data["p_paddr"]), (vaddr, paddr), f"{sections}: p_vaddr, p_paddr")
        expect(elf.data[data["p_offset"]:][:len(contents)], contents, f"{sections}: contents")
        expect([elf.content(n) for n in (".one", ".two", ".three")], [b"\1" * 14, b"\2" * 5, b"\3" * 4], "contents of the sections")
    r = t.ld_try("-o", "p", a, script(t, text % ("AT(0x4005)", ".one 0x2000 : AT(0x4010) { *(.one) } :data .two 0x3000 : AT(0x4000) { *(.two) }")))
    if t.npkld:  # GNU ld loads zeros over the code
        t.refused(r, "NPKLD-SCR-016", "other sections are loaded between those of data")


@case
def wrong_phdrs_are_refused(t):
    """Unknown names, and headers without room for what they should hold."""
    a = t.obj("a.s", RET + bytes_in(".rodata", [1] * 3))
    r = t.ld_try("-o", "p", a, script(t, "PHDRS { code PT_LOAD; }\nSECTIONS { .text 0x1000 : { *(.text) } :kode }"))
    t.refused(r, "NPKLD-SCR-016", "kode")
    r = t.ld_try("-o", "p", a, script(t, """PHDRS { code PT_LOAD FILEHDR PHDRS; }
        SECTIONS { .text 0x40 : { *(.text) } :code }"""))
    if t.linker != "lld":
        t.refused(r, "NPKLD-SCR-016", "no room")
    if t.npkld:
        r = t.ld_try("-o", "p", a, script(t, "PHDRS { code PT_LOAD; }"))
        t.refused(r, "NPKLD-SCR-016")


@case
def relro_is_what_the_script_marks(t):
    """DATA_SEGMENT_ALIGN and DATA_SEGMENT_RELRO_END decide what is read-only after start."""
    a = t.obj("a.s", RET + section(".data.rel.ro", " .quad _start", RW) + bytes_in(".data", [2] * 4, RW))
    elf = t.elf(t.ld("p", a, "-z", "relro", script(t, """
        SECTIONS {
          . = 0x400000; .text : { *(.text) }
          . = DATA_SEGMENT_ALIGN(CONSTANT(MAXPAGESIZE), CONSTANT(COMMONPAGESIZE));
          .data.rel.ro : { *(.data.rel.ro) }
          . = DATA_SEGMENT_RELRO_END(0, .);
          .data : { *(.data) } . = DATA_SEGMENT_END(.);
        }""")))
    relro = elf.segments(PT_GNU_RELRO)
    expect(len(relro), 1, "PT_GNU_RELRO")
    stop = relro[0]["p_vaddr"] + relro[0]["p_memsz"]
    expect((relro[0]["p_vaddr"], stop % 0x1000), (elf.section(".data.rel.ro")["sh_addr"], 0), "what it covers")
    expect(elf.section(".data")["sh_addr"], stop, "address of .data")


@case
def thread_local_data_takes_no_room(t):
    """.tbss has an address, but what follows it stands at the same one."""
    a = t.obj("a.s", RET + section(".tdata", " .long 1", '"awT",@progbits') + section(".tbss", " .zero 40", '"awT",@nobits') +
              bytes_in(".data", [2] * 4, RW))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS { .text 0x1000 : { *(.text) } . = ALIGN(0x1000);
                   .tdata : { *(.tdata) } .tbss : { *(.tbss) } .data : { *(.data) } }""")))
    expect([elf.section(n)["sh_addr"] for n in (".tdata", ".tbss", ".data")], [0x2000, 0x2004, 0x2004], "addresses")
    tls = elf.segments(PT_TLS)
    expect([(p["p_vaddr"], p["p_filesz"], p["p_memsz"]) for p in tls], [(0x2000, 4, 44)], "PT_TLS")


# --- overlays ----------------------------------------------------------------

def overlay_parts(t):
    """An object with sections for an OVERLAY: 14 bytes, 5 bytes and 21 bytes."""
    names = [f"__load_{end}_{name}" for name in ("one", "two", "x3", "none") for end in ("start", "stop")]
    return t.obj("parts.s", RET + bytes_in(".one", [1] * 14, RX) + bytes_in(".two", [2] * 5, RX) + bytes_in(".x-3", [3] * 21, RX) +
                 bytes_in(".data", [4] * 4, RW) + section(".refs", "".join(f" .weak {n}\n .quad {n}\n" for n in names)))


def loaded_from(elf, address):
    """Where the sections at an address are loaded from, and how many bytes."""
    return [(p["p_paddr"], p["p_filesz"]) for p in elf.segments(PT_LOAD) if p["p_vaddr"] == address]


@case(differs={"lld": "defines no symbols for the load addresses"})
def overlay_shares_an_address(t):
    """The sections of an OVERLAY begin at one address, and are loaded one behind the other."""
    a = overlay_parts(t)
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS { .text 0x1000 : { *(.text .refs) }
          OVERLAY 0x2000 : AT(0x5001) { .one { *(.one) } .none { *(.none) } .two { *(.two) } .x-3 { *(.x-3) } }
          after = .;
          .data 0x3000 : { *(.data) } }""")))
    names = [".one", ".two", ".x-3"]
    expect([elf.section(n)["sh_addr"] for n in names], [0x2000] * 3, "addresses")
    expect([elf.content(n) for n in names], [b"\1" * 14, b"\2" * 5, b"\3" * 21], "contents")
    expect(loaded_from(elf, 0x2000), [(0x5001, 14), (0x500f, 5), (0x5014, 21)], "load addresses and sizes")
    expect(elf.sym("after")["value"], 0x2000 + 21, "`.` behind the overlay, which goes to the end of its longest section")
    words = list(struct.unpack("<8Q", elf.content(".text")[1:65]))
    expect(words[:6], [0x5001, 0x500f, 0x500f, 0x5014, 0x5014, 0x5029], "__load_start_ and __load_stop_ of all sections")
    expect(words[6], words[7], "__load_start_ and __load_stop_ of an empty section")


@case(differs={"lld": "gives the first section no alignment either"})
def overlay_begins_at_dot(t):
    """Without an address, an OVERLAY begins where its first section may."""
    a = t.obj("a.s", RET + section(".one", " .p2align 4\n .quad 1, 2", RX) + bytes_in(".two", [3] * 3, RX))
    text = "SECTIONS { .text 0x1000 : { *(.text) } OVERLAY : { .one { *(.one) } .none { *(.none) } .two { *(.two) } .three { *(.three) } } }"
    elf = t.elf(t.ld("p", a, script(t, text)))
    expect([elf.section(n)["sh_addr"] for n in (".one", ".two")], [0x1010] * 2, "addresses")
    expect(loaded_from(elf, 0x1010)[-1], (0x1020, 3), "where the second section is loaded")
    if t.npkld:  # GNU ld pads the third section to the address that it needs
        b = t.obj("b.s", section(".three", " .p2align 5\n .quad 4", RX))
        r = t.ld_try("-o", "p", a, b, script(t, text))
        expect((r.rc, t.elf("p").section(".three")["sh_addr"]), (0, 0x1010), "exit code, address of the third section")
        expect_in("NPKLD-SCR-018 [Warning]", r.err, "warning")
        expect_in(".three", r.err, "warning")


@case(differs={"lld": "knows no regions for overlays"})
def overlays_in_regions(t):
    """In a region, only the longest section of an OVERLAY counts. All of them need room where they're loaded from."""
    a = overlay_parts(t)
    text = """
        MEMORY { rom : ORIGIN = 0x8000, LENGTH = %d  ram : ORIGIN = 0x100, LENGTH = %d }
        SECTIONS { .text : { *(.text) BYTE(0) BYTE(0) } > rom
                   OVERLAY : { .one { *(.one) } .two { *(.two) } } > ram AT> rom
                   OVERLAY : { .x-3 { *(.x-3) } .data { *(.data) } } > ram AT> rom
                   /DISCARD/ : { *(.refs) } }"""
    elf = t.elf(t.ld("p", a, script(t, text % (47, 35))))
    expect([elf.section(n)["sh_addr"] for n in (".one", ".two", ".x-3", ".data")], [0x100, 0x100, 0x10e, 0x10e], "addresses")
    expect(loaded_from(elf, 0x100) + loaded_from(elf, 0x10e), [(0x8003, 14), (0x8011, 5), (0x8016, 21), (0x802b, 4)], "load addresses")
    t.refused(t.ld_try("-o", "p", a, script(t, text % (47, 34))), "NPKLD-SCR-008", "ram, by 1 bytes, beginning with .x-3")
    t.refused(t.ld_try("-o", "p", a, script(t, text % (46, 35))), "NPKLD-SCR-008", "rom, by 1 bytes, beginning with .data")


@case(differs={"lld": "knows only an address and AT for overlays"})
def overlay_has_options_for_all(t):
    """What stands behind the brace of an OVERLAY is for the sections that say nothing else."""
    elf = t.elf(t.ld("p", overlay_parts(t), script(t, """
        PHDRS { text PT_LOAD; one PT_LOAD; rest PT_LOAD; }
        SECTIONS { .text 0x1000 : { *(.text) } :text
          OVERLAY 0x2000 : AT(0x5000) SUBALIGN(8) { .one { *(.one) . = 18; } :one =0xaabb  .two { *(.two) *(.x-3) } } :rest =0xcc
          /DISCARD/ : { *(.refs .data) } }""")))
    expect(elf.content(".one"), b"\1" * 14 + b"\xaa\xbb" * 2, "a section with a fill of its own")
    expect(elf.content(".two"), b"\2" * 5 + b"\xcc" * 3 + b"\3" * 21, "a section without")
    expect([(p["p_vaddr"], p["p_paddr"], p["p_filesz"]) for p in elf.segments(PT_LOAD)],
           [(0x1000, 0x1000, 1), (0x2000, 0x5000, 18), (0x2000, 0x5012, 29)], "loads")


@case(differs={"bfd": "lets other sections overlap those of an overlay, and finds none of these for INSERT",
               "lld": "has no INSERT for all of an overlay"})
def overlay_keeps_together(t):
    """Nothing else may stand at the addresses of an OVERLAY, and INSERT puts nothing between its sections."""
    a = overlay_parts(t)
    text = "SECTIONS { .text 0x1000 : { *(.text .refs) } OVERLAY 0x2000 : { .x-3 { *(.x-3) } .one { *(.one) } .two { *(.two) } } .data %s : { *(.data) } }"
    t.refused(t.ld_try("-o", "p", a, script(t, text % "0x2010")), "NPKLD-SCR-014", ".x-3 and .data at 0x2010")
    base = script(t, text % "")
    for where, address in ("BEFORE .one", 0x1041), ("BEFORE .x-3", 0x1041), ("AFTER .x-3", 0x2015), ("AFTER .two", 0x2015):
        elf = t.elf(t.ld("p", a, base, script(t, "SECTIONS { .new : { BYTE(9) } } INSERT " + where + ";", "new.ld")))
        expect(elf.section(".new")["sh_addr"], address, where)
        expect([elf.section(n)["sh_addr"] for n in (".x-3", ".one", ".two")], [0x2000] * 3, "addresses of the overlay")


@case(differs={"lld": "defines no symbols for the load addresses"})
def program_swaps_its_overlays(t):
    """A flat image that brings one section of its OVERLAY after the other to where it runs."""
    image = t.obj("image.c", """
        extern char __load_start_ov1[], __load_stop_ov1[], __load_start_ov2[], __load_stop_ov2[], area[];
        int first(int), second(int);
        static void bring(const char *from, const char *stop) { volatile char *to = area; while (from < stop) *to++ = *from++; }
        __attribute__((section(".entry"))) int entry(int x) {
            bring(__load_start_ov1, __load_stop_ov1);
            x = first(x);
            bring(__load_start_ov2, __load_stop_ov2);
            return second(x);
        }
        __attribute__((section(".ov1"))) int first(int x) { return x * 3; }
        __attribute__((section(".ov2"))) int second(int x) { return x + 7; }
        """, "-O1", "-ffreestanding", "-fno-pic", "-fno-stack-protector", "-fcf-protection=none", "-fno-asynchronous-unwind-tables")
    t.ld("image.bin", image, "--oformat=binary", script(t, """
        ENTRY(entry)
        SECTIONS { .text 0x10000000 : { *(.entry .text) }
          OVERLAY 0x10010000 : AT(LOADADDR(.text) + SIZEOF(.text)) { .ov1 { *(.ov1) } .ov2 { *(.ov2) } }
          area = ADDR(.ov1);
          /DISCARD/ : { *(.note* .comment) } }"""))
    host = t.obj("host.c", """
        #include <stdio.h>
        #include <sys/mman.h>
        int main(void) {
            int all = PROT_READ | PROT_WRITE | PROT_EXEC, how = MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE;
            char *p = mmap((void *)0x10000000, 0x20000, all, how, -1, 0);
            FILE *f = fopen("image.bin", "rb");
            if (p == MAP_FAILED || !f || !fread(p, 1, 0x10000, f)) return 1;
            printf("%d\\n", ((int (*)(int))p)(5));
        }""", "-fPIE")
    t.prints(t.link("host", host, "-pie"), "22")


@case(differs={"lld": "overlooks references to symbols that a script defines"})
def nocrossrefs_keeps_sections_apart(t):
    """No section of NOCROSSREFS may refer to another one, and only the first of NOCROSSREFS_TO mustn't be referred to."""
    a = t.obj("a.s", """
        .globl _start, two
        .comm big, 8
        .text
        _start: call one
         call two
        .section .one,"ax"
        one: lea inner(%rip), %rax
         ret
        .section .two,"ax"
        two: ret
        inner: ret
        .section .three,"ax"
         mov two@GOTPCREL(%rip), %rax
         call begin_one
         ret
        .section .four,"ax"
         lea big(%rip), %rax
        """)
    layout = """SECTIONS { .text 0x1000 : { *(.text) } .one : { begin_one = .; *(.one) } .two : { *(.two) } .three : { *(.three) }
                           .four : { *(.four) } .got : { *(.got*) } .bss : { *(.bss COMMON) } }\n"""
    for command, wrong in (("NOCROSSREFS(.one .two)", (".one", ".two")), ("NOCROSSREFS(.nowhere .two .three)", (".three", ".two")),
                           ("NOCROSSREFS(.one .three)", (".three", ".one")), ("NOCROSSREFS(.bss .four)", (".four", ".bss")),
                           ("NOCROSSREFS_TO(.two .one)", (".one", ".two")), ("NOCROSSREFS_TO(.two .three)", (".three", ".two")),
                           ("NOCROSSREFS(.one .four) NOCROSSREFS(.two .four) NOCROSSREFS(.nowhere .one)", None),
                           ("NOCROSSREFS_TO(.one .two .four) NOCROSSREFS_TO(.three .one .two)", None)):
        for option in [], ["-r"]:
            if option and "bss" in command:
                continue  # -r leaves common symbols without a place
            r = t.ld_try("-o", "p", a, script(t, layout + command), *option)
            if wrong is None:
                expect(r.rc, 0, f"{command} {option}: exit code")
                continue
            t.refused(r, "NPKLD-SCR-021", "from {} to {}".format(*wrong))
            if not t.npkld:
                expect_in("cross reference", r.err, f"{command} {option}")


@case
def overlay_without_cross_references(t):
    """NOCROSSREFS behind the colon of an OVERLAY is about all of its sections."""
    a = t.obj("a.s", RET + section(".one", " call two\n ret", RX) + section(".two", " .globl two\ntwo: ret", RX))
    text = "SECTIONS { .text 0x1000 : { *(.text) } OVERLAY 0x2000 : %s { .one { *(.one) } .two { *(.two) } } }"
    t.ld("p", a, script(t, text % ""))
    t.refused(t.ld_try("-o", "p", a, script(t, text % "NOCROSSREFS AT(0x5000)")), "NPKLD-SCR-021", "from .one to .two")


# --- checks ------------------------------------------------------------------

@case
def overlaps_are_refused(t):
    """Two sections at one address are an error, unless --no-check-sections allows it."""
    a = t.obj("a.s", RET + bytes_in(".rodata", [1] * 3) + bytes_in(".data", [2] * 4, RW))
    s = script(t, "SECTIONS { .text 0x1000 : { *(.text) } .rodata 0x2000 : { *(.rodata) } .data 0x2002 : { *(.data) } }")
    t.refused(t.ld_try("-o", "p", a, s), "NPKLD-SCR-014", ".rodata and .data at 0x2002")
    t.ld("p", a, s, "--no-check-sections")
    elf = t.elf("p")
    expect((list(elf.content(".rodata"))[:2], list(elf.content(".data"))), ([1, 1], [2] * 4), "contents")
    s = script(t, """SECTIONS { .text 0x1000 : { *(.text) } .rodata 0x2000 : AT(0x5000) { *(.rodata) }
                               .data 0x3000 : AT(0x5002) { *(.data) } }""")
    t.refused(t.ld_try("-o", "p", a, s), "NPKLD-SCR-014", "load address 0x5002")


@case
def going_backwards_is_refused(t):
    """`.` can't go back inside a section."""
    a = t.obj("a.s", RET + bytes_in(".data", [2] * 40, RW))
    r = t.ld_try("-o", "p", a, script(t, "SECTIONS { .text 0x1000 : { *(.text) }\n.data 0x2000 : { *(.data)\n. = 0x10; } }"))
    t.refused(r, "NPKLD-SCR-007", "line 3")


@case
def misaligned_address_gets_a_warning(t):
    """An explicit address counts more than the alignment of the inputs, with a warning."""
    a = t.obj("a.s", RET + section(".data", " .p2align 4\n .quad 1", RW))
    r = t.ld_try("-o", "p", a, script(t, "SECTIONS { .text 0x1000 : { *(.text) }\n.data 0x2004 : { *(.data) } }"))
    if t.linker == "bfd":  # aligns the contents inside the section instead
        return
    expect((r.rc, t.elf("p").section(".data")["sh_addr"]), (0, 0x2004), "exit code, address")
    if t.npkld:
        expect_in("NPKLD-SCR-018 [Warning]", r.err, "warning")
        expect_in(".data", r.err, "warning")


@case
def wrong_syntax_is_refused_with_its_line(t):
    """What can't be read, and what isn't supported, is named with its line."""
    a = t.obj("a.s", RET)
    for text, code, also in (
            ("SECTIONS {\n .text : { *(.text }\n}", "NPKLD-SCR-002", "line 2"),
            ("SECTIONS {\n .text : { *(.text) }\n\n x = ; }", "NPKLD-SCR-002", "line 4"),
            ("SECTIONS { .text : { *(.text) }", "NPKLD-SCR-002", "line 1"),
            ("MEMORY { rom (rq) : ORIGIN = 0, LENGTH = 1K }", "NPKLD-SCR-002", "line 1"),
            ("SECTIONS { OVERLAY 0x1000 :\n { .a : { *(.a) } } }", "NPKLD-SCR-002", "line 2: expected '{' behind the output section .a"),
            ("SECTIONS { OVERLAY 0x1000 :\n ALIGN(8) { .a { *(.a) } } }", "NPKLD-SCR-002", "line 2: expected '{' before ALIGN"),
            ("SECTIONS { OVERLAY 0x1000 : {\n . = 5; } }", "NPKLD-SCR-002", "line 2"),
            ("SECTIONS { OVERLAY 0x1000 : { .a { *(.a) }", "NPKLD-SCR-002", "line 1: expected '}' behind the sections of an OVERLAY"),
            ("NOCROSSREFS(.a", "NPKLD-SCR-002", "line 1: expected ')' behind NOCROSSREFS"),
            ("/* never closed", "NPKLD-SCR-002", "line 1"),
            ("x = 1;\nFROBNICATE(x)", "NPKLD-SCR-003", "line 2: FROBNICATE"),
            ("x = 1;\nFROBNICATE\n\n\n(x)", "NPKLD-SCR-003", "line 2: FROBNICATE")):
        r = t.ld_try("-o", "p", a, script(t, text))
        t.refused(r, code, also)


@case(differs={"lld": "knows no such command"})
def common_symbols_of_objects_get_their_place(t):
    """FORCE_COMMON_ALLOCATION: with -r, common symbols go into .bss, as with -d."""
    a = t.obj("a.c", "int shared;", "-fcommon")
    for args, there in ([], False), ([script(t, "FORCE_COMMON_ALLOCATION")], True), (["s.ld"], True), (["-d"], True):
        elf = t.elf(t.ld("o.o", "-r", a, *args))
        expect((elf.home("shared") == ".bss", elf.sym("shared")["shndx"] == SHN_COMMON), (there, not there), f"with {args}")


@case(differs={"lld": "knows no such command"})
def the_name_of_the_linker_in_a_section(t):
    """LINKER_VERSION puts the linker's name where it stands, if --enable-linker-version is given."""
    a = t.obj("a.s", RET + '.data\n .byte 1\n')
    place = script(t, "SECTIONS { . = 0x401000; .text : { *(.text) } . = 0x402000; .data : { *(.data) LINKER_VERSION; BYTE(7) } }")
    expect(t.elf(t.ld("p", a, place)).content(".data"), b"\1\7", "without the option")
    data = t.elf(t.ld("p", a, "--enable-linker-version", place)).content(".data")
    who = b"npkld " if t.npkld else b"GNU ld "
    expect((data[:1 + len(who)], data[-2:], data.count(b"\0")), (b"\1" + who, b"\0\7", 1), "with it")


@case
def unsupported_commands_are_named(t):
    """The parts of the language that npkld doesn't have are refused, not ignored."""
    a = t.obj("a.s", RET)
    if not t.npkld:
        return
    for text, what in (("SECTIONS { .text : { *(.text) ASCII (8) \"x\" } }", "ASCII"),
                       ("SECTIONS { .text : SPECIAL { *(.text) } }", "SPECIAL")):
        t.refused(t.ld_try("-o", "p", a, script(t, text)), "NPKLD-SCR-003", what)
    for text in "OUTPUT_FORMAT(elf32-i386)", "TARGET(elf32-i386)":
        t.refused(t.ld_try("-o", "p", a, script(t, text)), "NPKLD-SCR-006", "elf32-i386")


@case
def tables_of_the_linker_can_be_discarded(t):
    """The tables for a loader, for a kernel without one, but not those that code needs."""
    a = t.obj("a.s", ".text\n.globl _start\n_start: lea _start(%rip), %rax\n ret\n")
    tables = ".interp .dynsym .dynstr .hash .gnu.hash .dynamic .note* .comment .eh_frame*"
    text = "SECTIONS {{ . = 0x1000; .text : {{ *(.text) }} . = ALIGN(0x1000); /DISCARD/ : {{ *({}) }} }}"
    elf = t.elf(t.ld("p", a, "-pie", script(t, text.format(tables))))
    expect([sh["name"] for sh in elf.shdrs if sh["sh_flags"] & SHF_ALLOC and sh["sh_size"]], [".text"], "loaded sections")
    expect([p["p_type"] for p in elf.phdrs if p["p_type"] in (2, 3)], [], "PT_DYNAMIC, PT_INTERP")
    if t.npkld:
        t.link("libx.so", t.obj("x.c", "int x(void){ return 1; }", "-fPIC"), "-shared")
        b = t.obj("b.c", "int x(void); void _start(void){ x(); }", "-fPIE")
        for name in (".rela.plt", ".got.plt", ".plt"):
            t.refused(t.ld_try("-o", "p", b, "libx.so", "-pie", script(t, text.format(name))), "NPKLD-SCR-017", name)


@case(differs={"lld": "writes stubs that jump somewhere else"})
def stubs_reach_their_slots(t):
    """A stub has 32 bits for the distance to its slot, and a script may put more between them."""
    t.link("libl.so", t.obj("l.c", "int f(void){ return 1; } int g(void){ return 2; }", "-fPIC"), "-shared")
    a = t.obj("a.s", """
        .globl _start
        _start: call f@PLT
        call g@PLT
        call chosen@PLT
        .type chosen, @gnu_indirect_function
        chosen: ret
        .data
        .quad g""")
    layout = """SECTIONS {{ . = 0x400000 + SIZEOF_HEADERS;
        .plt : {{ *(.plt .plt.*) }} .iplt : {{ *(.iplt) }} .text : {{ *(.text) }}
        . = {:#x}; .got : {{ *(.got) }} .got.plt : {{ *(.got.plt) }} .data : {{ *(.data) }} }}"""
    t.ld("p", script(t, layout.format(0x80000000)), a, "libl.so")
    for option in ("ibtplt", "relro"):
        r = t.refused(t.ld_try("-o", "p", "-z", option, script(t, layout.format(0x80800000)), a, "libl.so"), "NPKLD-REL-004")
        expect_in("'f'" if t.npkld else "f", r.err)
        if t.npkld:
            expect_in("is more than 2 GiB from .got.plt", r.err)
            expect_in("'chosen': relocation value out of range: a stub in .iplt is more than 2 GiB from .got", r.err)


# --- commands ----------------------------------------------------------------

@case
def commands_name_inputs_and_output(t):
    """INPUT, GROUP, OUTPUT, ENTRY, EXTERN, SEARCH_DIR and INCLUDE."""
    (t.dir / "libs").mkdir()
    (t.dir / "parts").mkdir()
    t.obj("a.s", ".text\n.globl begin\nbegin: call one\n ret\n")
    t.obj("one.s", ".text\n.globl one\none: ret\n")
    t.obj("two.s", ".text\n.globl two\ntwo: ret\n")
    t.ar("libs/libone.a", "one.o", "two.o")
    t.file("parts/more.ld", "from_include = 5;\n")
    t.file("parts/inside.ld", "*(.text)\n text_end = .;\n")
    t.must([t.ld_path, "-Lparts", script(t, """
        OUTPUT_FORMAT("elf64-x86-64", "elf64-x86-64", "elf64-x86-64") OUTPUT_ARCH(i386:x86-64)
        SEARCH_DIR(libs) OUTPUT(result) ENTRY(begin) EXTERN(two)
        INPUT(a.o) GROUP(-lone)
        INCLUDE more.ld
        SECTIONS { .text 0x1000 : { INCLUDE inside.ld } }""")])
    elf = t.elf("result")
    names = elf.sym_names()
    expect([n in names for n in ("begin", "one", "two", "from_include")], [True] * 4, "symbols")
    expect(elf.sym("text_end")["value"], 0x1000 + elf.section(".text")["sh_size"], "text_end")


@case
def files_of_a_script_stand_in_its_place(t):
    """INPUT in a -T script adds its files where the script stands, with what the options in front say."""
    lettered(t, "a", "b", "c", "e", "m", "n")
    t.ar("lib.a", "m.o", "n.o")
    all_of_it = " SECTIONS { .all 0x1000 : { *(.all) } }"
    one = script(t, "INPUT(c.o)" + all_of_it)
    for args, wanted in ((["a.o", one, "b.o"], "acb"), ([one, "a.o", "b.o"], "cab"), (["a.o", "b.o", one], "abc"),
                         (["a.o", script(t, "INPUT(c.o)", "1.ld"), "b.o", script(t, "GROUP(e.o)" + all_of_it, "2.ld")], "acbe")):
        expect(order(t, *args), wanted, f"order with {args}")
    text = script(t, "INPUT(lib.a)" + all_of_it)
    expect(order(t, "a.o", "--whole-archive", text, "--no-whole-archive", "b.o"), "amnb", "--whole-archive in front of it")
    expect(order(t, "a.o", text, "--whole-archive", "b.o"), "ab", "--whole-archive behind it")


@case(differs={"lld": "doesn't know the command"})
def startup_is_the_first_input(t):
    """STARTUP names the file that all others follow."""
    a, b, c, e = lettered(t, "a", "b", "libs/c", "e")
    all_of_it = " SECTIONS { .all 0x1000 : { *(.all) } }"
    expect(order(t, a, "-Llibs", script(t, "INPUT(e.o) STARTUP(c.o)" + all_of_it), b), "caeb", "order")
    t.refused(t.ld_try("-o", "p", a, script(t, "STARTUP(a.o)\nSTARTUP(e.o)" + all_of_it)), "NPKLD-SCR-002", "line 2: a second STARTUP")
    t.refused(t.ld_try("-o", "p", a, script(t, "STARTUP(d.o)" + all_of_it)), "NPKLD-CLI-004", "d.o")
    if t.npkld:  # GNU ld says nothing, and puts it nowhere
        t.refused(t.ld_try("-o", "p", a, t.file("in.ld", "STARTUP(e.o)"), b), "NPKLD-SCR-003", "STARTUP")


@case(differs={"lld": "takes no file that only a pattern names, and finds nothing wrong with that"})
def patterns_name_inputs(t):
    """A file in front of brackets is an input, if it has no wildcards. An archive stands for its members."""
    a, b, c, e, m, n = lettered(t, "a", "b", "c", "libs/e", "parts/m", "parts/n")
    t.ar("lib.a", m, n)
    for text, args, wanted in (("c.o(.all) *(.all)", [a, "SCRIPT", b], "cab"), ("*(.all)", [a, "SCRIPT", b], "ab"),
                               ("*(.all) KEEP(c.o(.all))", [a, "SCRIPT", b], "acb"), ("e.o(.all) *(.all)", [a, "SCRIPT", b], "eab"),
                               ("*(EXCLUDE_FILE(c.o) .all)", [a, "SCRIPT", b], "ab"), ("b.o(.all) *(.all)", [a, "SCRIPT", b], "ba"),
                               ("lib.a(.all) *(.all)", [a, "--whole-archive", "SCRIPT"], "mna"),
                               ("lib.a(.all) *(.all)", [a, "SCRIPT"], "a")):
        name = script(t, "SECTIONS { .all 0x1000 : { %s } }" % text)
        expect(order(t, "-Llibs", *[name if x == "SCRIPT" else x for x in args]), wanted, f"{text} with {args}")
    t.refused(t.ld_try("-o", "p", a, script(t, "SECTIONS {\n.all : { d.o(.all) } }")), "NPKLD-CLI-004", "line 2: d.o")
    if t.npkld:  # GNU ld wants a file with this name all the same
        expect(order(t, a, "--whole-archive", "lib.a", script(t, "SECTIONS { .all : { n.o(.all) *(.all) } }")), "nam", "a member")


@case(differs={"lld": "doesn't leave out members by the name of their archive alone"})
def patterns_and_archives(t):
    """A pattern without a colon is for the names of members, except in EXCLUDE_FILE."""
    a, m, n = lettered(t, "a", "parts/m", "parts/n")
    t.ar("lib.a", m, n)
    for text, wanted in (("*lib.a(.all) *(.all)", "amn"), ("*lib.a:(.all) *(.all)", "mna"), ("lib.a(.all) *(.all)", "mna"),
                         ("*n.o(.all) *(.all)", "nam"), ("lib.a:n.o(.all) *(.all)", "nam"), (":a.o(.all) *(.all)", "amn"),
                         (":n.o(.all) *(.all)", "amn"), ("*(EXCLUDE_FILE(*lib.a) .all) *(.all)", "amn"),
                         ("*(EXCLUDE_FILE(a.o) .all) *(.all)", "mna"), ("*(EXCLUDE_FILE(*lib.a:m.o a.o) .all) *(.all)", "nam")):
        expect(order(t, a, "--whole-archive", "lib.a", script(t, "SECTIONS { .all : { %s } }" % text)), wanted, text)


@case(differs={"lld": "takes no file that only a pattern names, and compares files with their paths only"})
def files_go_by_the_names_that_scripts_give(t):
    """A file from a -L directory is known by the name in INPUT, too, but not to wildcards."""
    a, k, m, n = lettered(t, "a", "libs/k", "parts/m", "parts/n")
    t.ar("libs/libr.a", m, n)
    for text, wanted in (("INPUT(k.o) SECTIONS { .all : { k.o(.all) *(.all) } }", "ka"),
                         ("INPUT(k.o) SECTIONS { .all : { k?o(.all) *(.all) } }", "ak"),
                         ("INPUT(libr.a) SECTIONS { .all : { libr.a(.all) *(.all) } }", "mna")):
        expect(order(t, a, "-Llibs", "--whole-archive", script(t, text)), wanted, text)
    if t.npkld:  # GNU ld takes a file with two names twice
        for inputs, text, wanted in (([a], "INPUT(k.o) SECTIONS { .all : { libs/k.o(.all) *(.all) } }", "ka"),
                                     ([a, k], "SECTIONS { .all : { k.o(.all) *(.all) } }", "ka"),
                                     ([a], "SECTIONS { .all : { libs/k.o(.all) *(.all) k.o(.all) } }", "ka"),
                                     ([a], "INPUT(libs/k.o) SECTIONS { .all : { k.o(.all) *(.all) } }", "ka")):
            expect(order(t, *inputs, "-Llibs", script(t, text)), wanted, text)
            t.file("in.ld", text.replace(".all :", ".new :"))
            if len(inputs) == 2:
                elf = t.elf(t.ld("p", *inputs, "-Llibs", "in.ld", script(t, "SECTIONS { .all : { a.o(.all) } }", "rest.ld")))
                expect(elf.content(".new"), b"k", "in a script among the inputs")


@case
def where_scripts_look_for_files(t):
    """INCLUDE and patterns begin in the current directory, and INPUT beside the script. The -L directories follow."""
    a = lettered(t, "a")[0]
    for place, letter in (("", "c"), ("libs/", "l"), ("parts/", "p")):
        t.file(place + "x.s", bytes_in(".all", [ord(letter)], RW))
        t.file(place + "add.ld", "BYTE(%d)\n" % ord(letter))
        t.must(["gcc", "-c", place + "x.s", "-o", place + "x.o"])
    named = {"INCLUDE": "SECTIONS { .all : { INCLUDE add.ld *(.all) } }", "INPUT": "INPUT(x.o) SECTIONS { .all : { *(.all) } }",
             "pattern": "SECTIONS { .all : { x.o(.all) *(.all) } }"}
    wanted = {"INCLUDE": ["ca", "la"], "INPUT": ["ap", "ap"], "pattern": ["ca", "xa"]}
    if t.linker == "bfd":  # does otherwise than its manual says, though only for -T
        wanted["INPUT"] = ["ac", "al"]
    for round in range(2):
        for how, text in named.items():
            if how == "pattern" and (t.linker == "lld" or round == 1):
                continue
            expect(order(t, a, "-Llibs", script(t, text, "parts/s.ld")), wanted[how][round], f"{how}, round {round}")
        for name in ("x.o", "add.ld"):
            (t.dir / name).unlink(missing_ok=True)
    expect(order(t, a, script(t, "INPUT(x.o) SEARCH_DIR(libs) SECTIONS { .all : { *(.all) } }"))
           if t.linker != "lld" else "al", "al", "SEARCH_DIR behind INPUT")


@case(differs={"lld": "knows no wildcards in the quoted names of files"})
def quotes_leave_wildcards_alone(t):
    """Quotation marks let a name have blanks, and * and ? mean the same in them."""
    a, b = lettered(t, "a", "b")
    c = t.obj("c.s", bytes_in('".all of it"', [ord("c")], RW))
    for text, wanted in (('*(".al*")', "abc"), ('*(".all of it") *(.all)', "cab"), ('"b*"(.all) *(".all*")', "bac"),
                         ('"b.o"(.all) *(.all)', "ba"), ('*(EXCLUDE_FILE("a*") ".all") *(.all)', "ba")):
        expect(order(t, a, b, c, script(t, "SECTIONS { .all : { %s } /DISCARD/ : { *(.all*) } }" % text)), wanted, text)


@case
def target_is_like_format(t):
    """TARGET(binary) makes the next inputs data, up to the next -b."""
    a = t.obj("a.s", RET)
    t.file("some.txt", "any text")
    t.file("more.txt", "and more")
    text = "%sTARGET(binary) INPUT(some.txt) %s SECTIONS { .text : { *(.text) } .data : { *(.data) } }"
    elf_too = "OUTPUT_FORMAT(elf64-x86-64) "
    ends = script(t, text % (elf_too, "TARGET(elf64-x86-64)"), "ends.ld")
    goes_on = script(t, text % (elf_too, ""), "on.ld")
    for args, wanted in (([a, ends], b"any text"), ([ends, a], b"any text"), ([a, goes_on, "more.txt"], b"any textand more"),
                         ([goes_on, "-b", "default", a], b"any text"),
                         ([a, t.file("in.ld", "TARGET(binary) INPUT(some.txt)"), "more.txt"], b"any textand more")):
        elf = t.elf(t.ld("p", *args))
        expect(elf.content(".data"), wanted, f".data with {args}")
        # GNU ld finds ./some.txt beside in.ld, and names the symbols after that.
        expect([s["value"] for s in elf.symbols() if s["name"].endswith("some_txt_size")], [8], "size")
    t.refused(t.ld_try("-o", "p", a, script(t, "TARGET(nonsense) INPUT(a.o)")), "NPKLD-SCR-006", "nonsense")


@case(differs={"lld": "lets the script have the last word, and TARGET say nothing about the output"})
def formats_of_the_output(t):
    """--oformat counts more than OUTPUT_FORMAT, and that more than TARGET."""
    a = t.obj("a.s", RET)
    body = " SECTIONS { .text 0x1000 : { *(.text) } /DISCARD/ : { *(*) } }"
    for text, option, flat in (("OUTPUT_FORMAT(binary)", [], True), ("OUTPUT_FORMAT(binary)", ["--oformat=elf64-x86-64"], False),
                               ("OUTPUT_FORMAT(elf64-x86-64)", ["--oformat=binary"], True), ("TARGET(binary)", [], True),
                               ("TARGET(binary) OUTPUT_FORMAT(elf64-x86-64)", [], False),
                               ("OUTPUT_FORMAT(elf64-x86-64) TARGET(binary)", [], False),
                               ("TARGET(binary) TARGET(default)", [], False), ("TARGET(binary)", ["--oformat=elf64-x86-64"], False)):
        t.ld("p", a, script(t, text + body), *option)
        data = (t.dir / "p").read_bytes()
        expect(data[:4] != b"\x7fELF", flat, f"{text} {option}: a flat image")
        if flat:
            expect(data, b"\xc3", text)
    if t.npkld:
        r = t.ld_try("-o", "p", a, "--emit-relocs", script(t, "OUTPUT_FORMAT(binary)" + body))
        t.refused(r, "NPKLD-CLI-007", "--emit-relocs")
        t.link("libx.so", t.obj("x.c", "int x(void){ return 1; }", "-fPIC"), "-shared")
        flat = t.file("flat.ld", "OUTPUT_FORMAT(binary)")
        for args in ([a, "libx.so", flat], [a, flat, "libx.so"], ["-T", flat, a, "libx.so"]):
            t.refused(t.ld_try("-o", "p", *args), "NPKLD-ELF-012", "libx.so")


@case
def versions_in_a_script(t):
    """VERSION { ... } has what a version script has, and stands in any script."""
    a = t.obj("a.s", ".text\n" + "".join(f".globl {n}\n.type {n},@function\n{n}: ret\n" for n in ("one", "two", "three")))
    text = "VERSION { V1 { global: one; local: th*; };%s }\n# a } in a comment\nsize = 5;\n"
    t.file("in.ld", text % " V2 { two; } V1;")
    t.file("v.map", "V2 { two; } V1;\n")
    layout = "SECTIONS { . = SIZEOF_HEADERS; " + DYNAMIC + CODE + " .dynamic : { *(.dynamic) } }"
    for args in (["-Tin.ld"], ["in.ld"], [script(t, text % " V2 { two; } V1;" + layout)],
                 [script(t, text % "", "1.ld"), "--version-script=v.map"], [script(t, text % "" + "VERSION { V2 { two; } V1; }")]):
        t.ld("p.so", a, "-shared", "-z", "noexecstack", *args)
        expect(t.versioned_names("p.so") - {"size"}, {"one@@V1", "two@@V2"}, f"names with {args}")
    t.refused(t.ld_try("-o", "p.so", a, "-shared", script(t, "\nVERSION {\n V1 { one }; }")), "NPKLD-SCR-011", "line 3")
    t.refused(t.ld_try("-o", "p.so", a, "-shared", script(t, "VERSION { V1 { one; };")), "NPKLD-SCR-011", "expected '}'")
    t.refused(t.ld_try("-o", "p.so", a, "-shared", script(t, "VERSION { V1 { one; }; }\n\nFROBNICATE")), "NPKLD-SCR-003", "line 3")


@case(differs={"lld": "doesn't know the command"})
def script_joins_groups(t):
    """FORCE_GROUP_ALLOCATION is the --force-group-allocation of scripts."""
    a = t.obj("a.s", section(".text.f", ".weak f\nf: ret", '"axG",@progbits,f,comdat'))
    for text, groups in (("", 1), ("FORCE_GROUP_ALLOCATION", 0)):
        elf = t.elf(t.ld("r.o", "-r", a, script(t, text + " SECTIONS { .text : { *(.text .text.*) } }")))
        expect(sum(sh["sh_type"] == 17 for sh in elf.shdrs), groups, "groups")
        expect(elf.content(".text") if not groups else b"\xc3", b"\xc3", ".text")


@case
def scripts_can_name_a_library_by_its_file(t):
    """INPUT(-l:FILE) searches the -L directories for this file name, in every kind of script."""
    (t.dir / "libs").mkdir()
    a = t.obj("a.s", RET + " call one\n")
    t.obj("one.s", ".text\n.globl one\none: ret\n")
    t.ar("libs/odd-name.a", "one.o")
    names = t.file("names.ld", "GROUP(-l:odd-name.a)\n")
    for how in ([a, names], [a, "-T", names]):
        t.ld("p", "-Llibs", *how)
        expect("one" in t.elf("p").sym_names(), True, f"one is there with {how}")
    expect(t.ld_try("-o", "p", a, names).rc != 0, True, "refused without the directory")


@case
def inputs_can_be_scripts(t):
    """A text file among the inputs can assign symbols, name other files and choose the entry."""
    a = t.obj("a.s", ".text\n.globl begin\nbegin: .quad mmio, one, maybe\n")
    t.obj("one.s", ".data\n.globl one, two\none: .byte 0\ntwo: .byte 0\n")
    t.ar("lib.a", "one.o")
    t.file("more.ld", "ENTRY(begin)\nmmio = 0xfee00000;\nPROVIDE(maybe = 6); PROVIDE(never = 7);\nINPUT(lib.a)\n")
    elf = t.elf(t.ld("p", a, "more.ld"))
    expect([elf.sym(n)["value"] for n in ("mmio", "maybe")], [0xfee00000, 6], "values")
    expect("never" in elf.sym_names(), False, "never is there")
    expect(elf.e_entry, elf.sym("begin")["value"], "entry")
    expect(elf.section(".text")["sh_flags"] & 7, SHF_ALLOC | SHF_EXECINSTR, "the usual layout")
    r = t.ld_try("-o", "p", a, t.file("text.o", "Hello, this is no linker script.\n"))
    t.refused(r, "NPKLD-SCR-001", "Hello")


# Prints what it finds in sections that nobody has heard of. Other scripts say where they go.
MINE = """
#include <stdio.h>
#define IN(name) __attribute__((section(name), used))
extern char mine_start[], mine_end[], theirs[], _edata[], __bss_start[], _end[];
int data = 5, zeros[100]; static __thread int tl = 7;
IN(".mine") int mine[] = {1, 2}; IN(".other") int other = 3; IN(".mine_ro") const volatile int ro = 4;
IN(".mine_code") __attribute__((noinline)) int code(void){ return zeros[7] + 5; }
int main(void){
    mine[0]++; other++; data++; tl++; zeros[7]++;
    printf("%d %d %d %d %d %d %d\\n", (int)(mine_end - mine_start), mine[0], other, ro, code(), tl, zeros[7]);
    return 0; }"""


@case
def insert_adds_to_the_usual_layout(t):
    """INSERT puts sections beside those of the built-in script, and hosted programs run."""
    a = t.obj("a.c", MINE, "-O1", "-fPIE")
    s = "-Wl," + script(t, """
        SECTIONS { .mine : ALIGN(64) { mine_start = .; KEEP(*(.mine)) mine_end = .; } } INSERT AFTER .data;
        SECTIONS { .mine_ro : { *(.mine_ro) } } INSERT AFTER .rodata;
        SECTIONS { .mine_code : { *(.mine_code) } } INSERT BEFORE .text;""")
    for kind in ("-no-pie", "-static", "-pie", "-static-pie"):
        t.link("p", a, kind, s, "-Wl,--gc-sections,-z,noexecstack")
        t.prints("p", "8 2 4 4 6 8 1")
        elf = t.elf("p")
        at = {n: elf.section(n)["sh_addr"] for n in (".mine_code", ".text", ".rodata", ".mine_ro", ".data", ".mine", ".bss")}
        order = [".mine_code", ".text", ".rodata", ".mine_ro", ".data", ".mine", ".bss"]
        if t.linker == "lld":  # whose own layout has the constants in front
            order = order[2:4] + order[:2] + order[4:]
        expect(sorted(at, key=at.get), order, f"order with {kind}")
        expect((at[".mine"] % 64, elf.sym("mine_start")["value"]), (0, at[".mine"]), "where .mine starts")
    t.link("libm.so", t.obj("m.c", "int data = 1; __attribute__((section(\".mine\"))) int m = 2; extern char mine_start[];"
                            "int *f(void){ return (int*)mine_start; }", "-fPIC"), "-shared",
           "-Wl," + script(t, "SECTIONS { .mine : { mine_start = .; *(.mine) } } INSERT AFTER .data;", "lib.ld"))
    elf = t.elf("libm.so")
    expect(elf.sym("m")["value"], elf.section(".mine")["sh_addr"], "in a library")


@case(differs={"lld": "leaves the symbols where they are, and moves only the sections"})
def insert_moves_symbols_too(t):
    """All statements since the last INSERT move, and end up behind what marks the end of the section."""
    a = t.obj("a.s", RET + "".join(bytes_in(n, [1], RW) for n in (".data", ".one", ".two", ".rest")))
    s = script(t, """
        SECTIONS { before = .; .one : { *(.one) } after = .; } INSERT AFTER .data;
        SECTIONS { .two : { *(.two) } } INSERT AFTER .one;""")
    names = "data_end", "before", "after", "last"
    for rest, values, places in (
            (".rest : { *(.rest) }", [1, 1, 2, 16], [0, 1, 2, 16]),
            # With no section behind it, all that follows belongs to .data.
            ("/DISCARD/ : { *(.rest) } .rest : { } x = 1;", [1, 1, 2, 16], [0, 1, 2]),
            ("", [1, 16, 17, 16], [0, 1, 16, 17])):
        base = t.file("base.ld", """SECTIONS { . = 0x10000; .text : { *(.text) } . = 0x20000;
            .data : { *(.data) } data_end = .; . = ALIGN(16); last = .; %s }""" % rest)
        # GNU ld needs the script with INSERT first, as it takes everything in front of it.
        elf = t.elf(t.ld("p", a, s, "-T", base))
        expect([elf.sym(n)["value"] - 0x20000 for n in names], values, f"symbols in front of {rest!r}")
        expect([sh["sh_addr"] - 0x20000 for sh in elf.shdrs if sh["name"] in (".data", ".one", ".two", ".rest")],
               places, f"sections in front of {rest!r}")


@case
def insert_leaves_other_sections_alone(t):
    """What no script mentions stays with its kind, wherever INSERT put something of that kind."""
    a = t.obj("a.s", RET + bytes_in(".data", [1], RW) + bytes_in(".one", [2], RW) + bytes_in(".two", [3], RW)
              + section(".bss", " .zero 8", BSS))
    elf = t.elf(t.ld("p", a, script(t, "SECTIONS { .one : { *(.one) } } INSERT AFTER .bss;")))
    order = sorted((".data", ".two", ".bss", ".one"), key=lambda n: elf.section(n)["sh_addr"])
    expect(order, [".data", ".two", ".bss", ".one"], "order")


@case
def insert_needs_its_section(t):
    """A section to stand beside has to be there. In an object, places don't matter."""
    a = t.obj("a.s", RET + bytes_in(".one", [2], RW))
    t.refused(t.ld_try("-o", "p", a, script(t, "SECTIONS { .one : { *(.one) } }\nINSERT AFTER .nowhere;")),
              "NPKLD-SCR-019", "line 2: .nowhere")
    t.refused(t.ld_try("-o", "p", a, script(t, "SECTIONS { .one : { *(.one) } } INSERT .data;")), "NPKLD-SCR-002", "AFTER or BEFORE")
    t.refused(t.ld_try("-o", "p", a, script(t, "SECTIONS { .one : { *(.one) } } INSERT AFTER")), "NPKLD-SCR-002", "INSERT")
    if t.linker != "bfd":  # looks for it all the same
        elf = t.elf(t.ld("r.o", "-r", a, script(t, "SECTIONS { .new : { *(.one) } } INSERT AFTER .nowhere;" if t.npkld else
                                                "SECTIONS { .new : { *(.one) } } INSERT AFTER .text;")))
        expect(elf.content(".new"), b"\x02", "in an object")


@case
def default_script_waits_for_another(t):
    """--default-script and -dT are for links without -T, and see all options that stand behind them."""
    t.obj("a.s", RET)
    t.file("one.ld", "SECTIONS { . = DEFINED(base) ? base : 0x100000; .text : { *(.text) } }")
    t.file("two.ld", "INPUT(a.o) SECTIONS { . = 0x700000; .text : { *(.text) } }")
    start = lambda *args: t.elf(t.ld("p", *args)).sym("_start")["value"]
    expect(start("-dT", "one.ld", "a.o"), 0x100000, "-dT")
    expect(start("--default-script=one.ld", "a.o", "--defsym=base=0x200000"), 0x200000, "--defsym behind it")
    expect(start("--default-script", "one.ld", "-T", "two.ld"), 0x700000, "-T behind it")
    expect(start("-T", "two.ld", "-dT", "one.ld"), 0x700000, "-T in front of it")
    expect(start("-dT", "one.ld", "-dT", "two.ld"), 0x700000, "the last of two")
    t.refused(t.ld_try("-dT", "nowhere.ld", "a.o", "-o", "p"), "NPKLD-CLI-004", "nowhere.ld")
    t.refused(t.ld_try("-dT", "one.ld", "-o", "p"), "NPKLD-CLI-006")


@case(differs={"lld": "doesn't read it, as there is another script"})
def insert_goes_into_the_default_script(t):
    """A -T script with INSERT adds to the one of --default-script, in every order."""
    t.obj("a.s", RET + bytes_in(".one", [2], RW))
    t.file("base.ld", "SECTIONS { . = 0x100000; .text : { *(.text) } .data : { *(.data) } }")
    add = script(t, "SECTIONS { .one : { *(.one) } } INSERT AFTER .text;", "add.ld")
    for args in ((add, "-dT", "base.ld"), ("-dT", "base.ld", add)):
        elf = t.elf(t.ld("p", "a.o", *args, "--no-warn-rwx-segments"))
        expect([elf.section(n)["sh_addr"] for n in (".text", ".one")], [0x100000, 0x100001], f"places with {args}")


@case(differs={"lld": "takes it for the whole layout"})
def input_script_adds_sections(t):
    """SECTIONS in a script among the inputs come behind all others, with a question whether that's meant."""
    a = t.obj("a.c", MINE, "-O1", "-fPIE")
    s = t.file("add.ld", "SECTIONS { .mine : { mine_start = .; *(.mine) mine_end = .; } }")
    for kind in ("-no-pie", "-static", "-pie", "-static-pie"):
        r = t.cc_link("p", a, kind, s)
        expect_in("NPKLD-SCR-020" if t.npkld else "did you forget -T?", r.err, "warning")
        t.prints("p", "8 2 4 4 6 8 1")
        elf = t.elf("p")
        loaded = [sh for sh in elf.shdrs if sh["sh_flags"] & SHF_ALLOC and sh["sh_size"]]
        expect(max(loaded, key=lambda sh: sh["sh_addr"])["name"], ".mine", f"last section with {kind}")
    b = t.obj("b.s", RET + bytes_in(".data", [1], RW) + bytes_in(".one", [2], RW))
    elf = t.elf(t.ld("p", b, t.file("one.ld", "SECTIONS { .one : { *(.one) } }"),
                     script(t, "SECTIONS { . = 0x5000; .all : { *(.text) *(.data) } }")))
    expect([(elf.section(n)["sh_addr"], elf.content(n)) for n in (".all", ".one")],
           [(0x5000, b"\xc3\x01"), (0x5002, b"\x02")], "behind those of -T")


@case
def include_that_never_ends_is_refused(t):
    """A script that includes itself."""
    a = t.obj("a.s", RET)
    t.refused(t.ld_try("-o", "p", a, script(t, "x = 1;\nINCLUDE s.ld")), "NPKLD-SCR-004", "s.ld")
    t.refused(t.ld_try("-o", "p", a, script(t, "INCLUDE nowhere.ld")), "NPKLD-", "nowhere.ld")


@case
def script_without_sections_only_adds_symbols(t):
    """Without SECTIONS the layout is the linker's own."""
    a = t.obj("a.c", """
        #include <stdio.h>
        extern char number[], other[], unused[] __attribute__((weak)); int value = 3;
        int main(void){ printf("%d %d %d\\n", (int)(long)number, *(int*)other, unused == 0); return 0; }""", "-fPIE")
    s = script(t, "number = 0x123; other = value; PROVIDE(value = 7); ASSERT(number == 0x123, \"no\")")
    if t.linker == "bfd":  # which takes any -T script for a whole layout
        s = "s.ld"
    t.prints(t.link("p", a, "-no-pie", *(["-Wl," + s] if s != "s.ld" else [s])), "291 3 1")


@case
def command_line_and_script_symbols(t):
    """--defsym can use the script's symbols, and the script those of --defsym."""
    a = t.obj("a.s", RET)
    elf = t.elf(t.ld("p", a, "--defsym", "base=0x7000", "--defsym", "after=text_end", script(t, """
        SECTIONS { . = base; .text : { *(.text) text_end = .; } }""")))
    expect((elf.section(".text")["sh_addr"], elf.sym("after")["value"]), (0x7000, 0x7001), "address, --defsym")


@case
def section_named_twice(t):
    """A name that comes again in the script adds to the section, or makes another one."""
    a = t.obj("a.s", RET + bytes_in(".a1", [1]) + bytes_in(".b1", [2]) + bytes_in(".a2", [3]))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS { .text 0x1000 : { *(.text) } .a : { *(.a1) } .b : { *(.b1) } .a : { *(.a2) } }""")))
    whole = b"".join(elf.section_bytes(sh) for sh in elf.shdrs if sh["name"] in (".a", ".b"))
    expect(sorted(whole), [1, 2, 3], "contents")


@case
def commons_go_where_common_is(t):
    """COMMON names the common symbols, of all files or of one."""
    a = t.obj("a.s", RET + ".comm one,4,4\n.comm big,64,32\n")
    b = t.obj("b.s", ".comm two,8,8\n" + section(".bss", ".globl zero\nzero: .zero 4", BSS))
    elf = t.elf(t.ld("p", a, b, script(t, """
        SECTIONS { .text 0x1000 : { *(.text) } .special 0x2000 : { *b.o(COMMON) } .bss 0x3000 : { *(.bss) *(COMMON) } }""")))
    expect([elf.home(n) for n in ("one", "big", "two", "zero")], [".bss", ".bss", ".special", ".bss"], "sections")
    expect((elf.sym("two")["value"], elf.sym("zero")["value"], elf.sym("big")["value"] % 32), (0x2000, 0x3000, 0), "addresses")


@case
def alignment_can_be_replaced(t):
    """SUBALIGN sets the alignment of the inputs, ALIGN that of the output section."""
    a = t.obj("a.s", RET + section(".one", " .p2align 2\n .byte 1") + section(".two", " .p2align 5\n .byte 2"))
    elf = t.elf(t.ld("p", a, script(t, """
        SECTIONS { .text 0x1000 : { *(.text) }
          .tight : SUBALIGN(8) { *(.one) *(.two) } .wide : ALIGN(0x200) { BYTE(1) } }""")))
    data = elf.content(".tight")
    expect((data[0], data.index(2), elf.section(".tight")["sh_addr"] % 8), (1, 8, 0), ".tight")
    expect((elf.section(".wide")["sh_addr"] % 0x200, elf.section(".wide")["sh_addralign"]), (0, 0x200), ".wide")


@case
def sections_far_apart(t):
    """Code that is more than 2 GiB from its data reaches it through the GOT."""
    a = t.obj("a.s", """.text
        .globl _start
        _start: movq far@GOTPCREL(%rip), %rax
         movq near@GOTPCREL(%rip), %rbx
         movb (%rax), %dil
         addb (%rbx), %dil
         movl $60, %eax
         syscall
        .data
        .globl near
        near: .byte 2
        .section .far,"aw",@progbits
        .globl far
        far: .byte 40
        """)
    t.ld("p", a, script(t, """
        SECTIONS { . = 0x400000; .text : { *(.text) } . = ALIGN(0x1000); .got : { *(.got) } .data : { *(.data) }
                   .far 0x1c0000000 : { *(.far) } }"""))
    t.prints("p", "", rc=42)


@case
def unwind_tables_can_be_thrown_away(t):
    """A program without .eh_frame works, as long as nothing is thrown."""
    a = t.obj("a.c", "#include <stdio.h>\nint main(void){ puts(\"ok\"); return 0; }", "-fPIE")
    t.prints(t.link("p", a, "-pie", "-Wl," + script(t, """
        SECTIONS { . = SIZEOF_HEADERS; """ + DYNAMIC + """
          .rodata : { *(.rodata*) } . = ALIGN(0x1000); """ + CODE + """ . = ALIGN(0x1000);
          .init_array : { *(.init_array) } .fini_array : { *(.fini_array) } .dynamic : { *(.dynamic) } .got : { *(.got .got.plt) }
          . = ALIGN(0x1000); .data : { *(.data) } .bss : { *(.bss) }
          /DISCARD/ : { *(.eh_frame .eh_frame_hdr) } }""")), "ok")
    names = t.elf("p").section_names()
    expect([n for n in names if n.startswith(".eh_frame")], [], "unwind tables")
    expect(t.elf("p").segments(0x6474E550), [], "PT_GNU_EH_FRAME")


@case
def arrays_go_by_output_names(t):
    """The loader is told of .init_array only if the output has such a section."""
    a = t.obj("a.s", """
        .section .init_array,"aw",@init_array
        .quad f
        .text
        .globl f
        f: ret
        """)
    text = """SECTIONS {{ . = SIZEOF_HEADERS; {} .text : {{ *(.text) }} . = ALIGN(0x1000);
        .dynamic : {{ *(.dynamic) }} {} : {{ *(.init_array) }} }}"""
    for name, count in ((".init_array", 1), (".data", 0)):
        elf = t.elf(t.ld("p.so", a, "-shared", script(t, text.format(DYNAMIC, name))))
        expect((len(elf.dynamic(25)), elf.dynamic(27)), (count, [8] * count), f"DT_INIT_ARRAY and its size for {name}")


@case(differs={"lld": "goes by the section of the object"})
def addresses_go_by_the_output_section(t):
    """The loader can fill in an address if the script puts it among what's writable, and only there."""
    a = t.obj("a.s", """
        .globl _start
        _start: movq p(%rip), %rax
         movl (%rax), %edi
         movq q(%rip), %rax
         addl (%rax), %edi
         movl $60, %eax
         syscall
        .section .rodata.q,"a"
        .balign 8
        q: .quad own
        .data
        .balign 8
        p: .quad own
        own: .long 21
        """)
    start = "SECTIONS { . = SIZEOF_HEADERS; " + DYNAMIC + " .text : ALIGN(0x1000) { *(.text) } "
    writable = script(t, start + ".dynamic : ALIGN(0x1000) { *(.dynamic) } .data : { *(.rodata.q) *(.data) } }", "writable.ld")
    fixed = script(t, start + """ .fixed (READONLY) : ALIGN(0x1000) { *(.data) }
        .dynamic : ALIGN(0x1000) { *(.dynamic) } .data : { *(.rodata.q) } }""", "fixed.ld")
    args = [a, "-pie", "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2"]
    elf = t.elf(t.ld("p", *args, "-z", "text", writable))
    expect((t.run("p").rc, elf.dynamic(DT_TEXTREL)), (42, []), "exit code and DT_TEXTREL, all writable")
    t.refused(t.ld_try("-o", "p", *args, "-z", "text", fixed), "NPKLD-REL-003", "a.o:.data")
    elf = t.elf(t.ld("p", *args, "-z", "notext", fixed))
    expect((t.run("p").rc, elf.dynamic(DT_TEXTREL)), (42, [0]), "exit code and DT_TEXTREL, not all writable")


@case(differs={"lld": "writes a search table without entries"})
def search_table_needs_unwind_tables(t):
    """Without .eh_frame there's no .eh_frame_hdr either."""
    a = t.obj("a.c", "int f(void){ return 1; } void _start(void){ f(); }", "-O0")
    elf = t.elf(t.ld("p", a, "--eh-frame-hdr", script(t, """
        SECTIONS { .text 0x1000 : { *(.text) } .hdr : { *(.eh_frame_hdr) } /DISCARD/ : { *(.eh_frame) } }""")))
    expect([sh["sh_size"] for sh in elf.shdrs if sh["name"] == ".hdr" and sh["sh_size"] > 0], [], "size of the table")
    expect(elf.segments(0x6474E550), [], "PT_GNU_EH_FRAME")


@case
def how_full_the_regions_are(t):
    """--print-memory-usage: one line for each region, also if one is too small."""
    a = t.obj("a.s", RET + " .zero 99\n" + bytes_in(".data", [1] * 24, RW) + section(".bss", " .zero 1000", BSS) +
              section(".big", " .zero 2048", BSS))
    text = """
        MEMORY { rom : ORIGIN = 0x1000, LENGTH = %s  ram : ORIGIN = 0x8000, LENGTH = 64K  huge : ORIGIN = 0x100000, LENGTH = 3M
                 empty : ORIGIN = 0x5000, LENGTH = 17  a_name_of_many_letters : ORIGIN = 0x6000, LENGTH = 3000 }
        SECTIONS { .text : { *(.text) } >rom .data : { *(.data) } >ram AT>rom .bss : { *(.bss) } >ram
                   .big : { *(.big) } >huge /DISCARD/ : { *(.note* .comment) } }"""
    head = "Memory region         Used Size  Region Size  %age Used\n"
    rows = ("             ram:        1024 B        64 KB      1.56%\n"
            "            huge:          2 KB         3 MB      0.07%\n"
            "           empty:           0 B         17 B      0.00%\n"
            "a_name_of_many_letters:           0 B       3000 B      0.00%\n")
    rows = rows.replace("1024 B ", "  1 KB ")
    if t.linker == "lld":
        rows = rows.replace("empty:           0 B", "empty:          0 GB").replace("letters:           0 B", "letters:          0 GB")
    r = t.ld_try("-o", "p", a, script(t, text % "200"), "--print-memory-usage")
    expect((r.rc, r.out), (0, head + "             rom:         124 B        200 B     62.00%\n" + rows), "table")
    r = t.ld_try("-o", "p", a, script(t, text % "100"), "--print-memory-usage")
    t.refused(r, "NPKLD-SCR-008", "rom, by 24 bytes")
    expect(r.out, head + "             rom:         124 B        100 B    124.00%\n" + rows, "table of the link that failed")


# --- flat images -------------------------------------------------------------

@case(differs={"lld": "also counts sections without contents for the lowest address"})
def flat_image_goes_by_load_addresses(t):
    """--oformat=binary writes contents by load address, from the lowest one on."""
    a = t.obj("a.s", RET + bytes_in(".rodata", [1] * 3) + bytes_in(".data", [2] * 4, RW) + section(".bss", " .zero 64", BSS))
    s = script(t, """
        SECTIONS { .bss 0x100 : { *(.bss) } .text 0x7c00 : { *(.text) } .data 0x9000 : AT(0x7c10) { *(.data) }
                   .rodata 0x7c08 : AT(0x7c08) { *(.rodata) } }""")
    args = ["--oformat", "binary"] if t.linker != "npkld" else ["--oformat=binary"]
    t.ld("p.bin", a, s, *args)
    expect((t.dir / "p.bin").read_bytes(), b"\xc3" + bytes(7) + b"\1" * 3 + bytes(5) + b"\2" * 4, "image")


@case
def boot_sector(t):
    """The classic one: 512 bytes with a signature at the end."""
    a = t.obj("a.s", ".code16\n.text\n.globl _start\n_start: cli\n hlt\n jmp _start\n")
    s = script(t, """
        ENTRY(_start)
        SECTIONS { . = 0x7c00; .text : { *(.text) } .sign 0x7c00 + 510 : { SHORT(0xaa55) } /DISCARD/ : { *(.note* .comment) } }""")
    t.ld("p.bin", a, s, "--oformat=binary")
    data = (t.dir / "p.bin").read_bytes()
    expect((len(data), data[:4], data[-2:]), (512, b"\xfa\xf4\xeb\xfc", b"\x55\xaa"), "sector")
