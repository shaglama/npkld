"""What the options do."""

import os
import stat

from harness import (DT_NEEDED, DT_RPATH, DT_RUNPATH, DT_SONAME, PF_R, PF_W, PF_X, PT_LOAD, SHT_SYMTAB, STB_GLOBAL,
                     STB_GNU_UNIQUE, STT_SECTION, case, expect, expect_in, expect_not_in)

PT_DYNAMIC, PT_INTERP, PT_NOTE, PT_GNU_STACK, PT_GNU_EH_FRAME = 2, 3, 4, 0x6474E551, 0x6474E550
DT_INIT, DT_FINI, DT_FLAGS, DT_FLAGS_1, DT_GNU_HASH = 12, 13, 30, 0x6FFFFFFB, 0x6FFFFEF5
DT_FILTER, DT_AUXILIARY, DT_AUDIT, DT_DEPAUDIT = 0x7FFFFFFF, 0x7FFFFFFD, 0x6FFFFEFC, 0x6FFFFEFB
DT_GNU_FLAGS_1, DF_GNU_1_UNIQUE = 0x6FFFFDF4, 1
RET = ".text\n.globl _start\n.type _start,@function\n_start: ret\n"
HELLO = '#include <stdio.h>\nint main(void){ puts("hello"); return 0; }'
FOUR_KINDS = ("-no-pie", "-static", "-pie", "-static-pie")
# Needs constructors, unwind tables and thread-local data.
HOSTED = """
    #include <cstdio>
    #include <stdexcept>
    thread_local int count = 40; thread_local int zero;
    struct Early { int v; Early() : v(2) {} } early;
    int main(){ try { throw std::runtime_error("caught"); } catch (std::exception &e) {
        count += early.v + zero; std::printf("%s %d\\n", e.what(), count); } return 0; }"""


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
    a = t.obj("a.cpp", HOSTED, "-O1", "-fPIE")
    for kind in FOUR_KINDS:
        t.link("p", a, kind, "-Wl,-Ttext=0x10000000", cc="g++")
        expect(t.elf("p").section(".text")["sh_addr"], 0x10000000, f"address of .text with {kind}")
        t.prints("p", "caught 42")


@case(differs={"lld": "leaves the headers at the image base, whatever else stands there"})
def sections_below_the_rest(t):
    """Programs find their headers even if -Tdata and its like put a section below them, and the loads ascend."""
    a = t.obj("a.cpp", HOSTED, "-O1", "-fPIE")
    places = [["-Ttext=0x200000"], ["-Tdata=0x200000"], ["-Tbss=0x100000"], ["--section-start=.rodata=0x100000"],
              ["-Ttext=0x300000", "-Tdata=0x200000", "-Tbss=0x100000"]]
    if t.npkld:
        # GNU ld puts the headers at 0xf000 here, where Linux maps nothing,
        places.append(["-Ttext=0x10000", "-Tdata=0x800000"])
        places.append(["-Ttext=0x401000"])  # and here it has the stubs already
    for args in places:
        for kind in ("-no-pie", "-static"):
            t.link("p", a, kind, *("-Wl," + arg for arg in args), cc="g++")
            loads = [ph["p_vaddr"] for ph in t.elf("p").segments(PT_LOAD)]
            expect(loads, sorted(loads), f"addresses of the loads with {args} {kind}")
            t.prints("p", "caught 42")


@case
def pages_of_the_file_can_be_kept_apart(t):
    """-z separate-code: no page of the file with code holds anything else, so nothing else becomes executable."""
    a = t.obj("a.cpp", HOSTED, "-O1", "-fPIE")
    kinds = ["-z,separate-code", "-z,separate-code,-z,max-page-size=0x10000"]
    if t.linker != "bfd":  # knows only the first
        kinds.append("-z,separate-loadable-segments")
    for kind in FOUR_KINDS:
        t.link("small", a, kind, "-Wl,-z,separate-code,-z,noseparate-code", cc="g++")
        t.prints("small", "caught 42")
        for args in kinds:
            t.link("p", a, kind, "-Wl," + args, cc="g++")
            t.prints("p", "caught 42")
            page = 0x10000 if "0x10000" in args else 0x1000
            loads = [(ph["p_flags"] & PF_X, set(range(ph["p_offset"] // page, (ph["p_offset"] + ph["p_filesz"] - 1) // page + 1)))
                     for ph in t.elf("p").segments(PT_LOAD) if ph["p_filesz"]]
            shared = [(a, b) for i, a in enumerate(loads) for b in loads[:i]
                      if a[1] & b[1] and (a[0] or b[0] or "segments" in args)]
            expect(shared, [], f"loads that share pages of the file with {args} {kind}")
            expect((t.dir / "small").stat().st_size < (t.dir / "p").stat().st_size, True, "padding costs room")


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
    # Boot loaders and firmware know no pages, or small ones.
    small = t.elf(t.ld("small", t.obj("s.s", RET + ".data\n .byte 1\n"), "-z", "max-page-size=0x40"))
    expect(max(p["p_align"] for p in small.segments(PT_LOAD)), 0x40, "alignment for pages of 64 bytes")
    if t.npkld:
        t.refused(t.ld_try("s.o", "-z", "max-page-size=0x30"), "NPKLD-CLI-001", "max-page-size=0x30")


@case
def usual_size_of_pages(t):
    """-z common-page-size is for scripts, which ask for it, and is never above the maximum."""
    a = t.obj("a.s", RET)
    t.file("s.ld", """SECTIONS { . = 0x10000; .text : ALIGN(CONSTANT(COMMONPAGESIZE)) { *(.text) }
                      usual = CONSTANT(COMMONPAGESIZE); most = CONSTANT(MAXPAGESIZE); }""")
    for args, usual, most in (([], 0x1000, 0x1000), (["common-page-size=0x40"], 0x40, 0x1000),
                              (["max-page-size=0x40"], 0x40, 0x40),
                              (["max-page-size=0x10000", "common-page-size=0x4000"], 0x4000, 0x10000)):
        elf = t.elf(t.ld("p", a, "-T", "s.ld", *(x for arg in args for x in ("-z", arg))))
        expect([elf.sym(n)["value"] for n in ("usual", "most")], [usual, most], " ".join(args) or "defaults")
        expect(elf.section(".text")["sh_addralign"], usual, "alignment of .text with " + " ".join(args))


@case
def nmagic(t):
    """-n doesn't align loads to pages, for programs that no pages are mapped for."""
    a = t.obj("a.s", RET + ".data\n .byte 1\n")
    elf = t.elf(t.ld("p", a, "-n"))
    expect(all(p["p_align"] < 0x1000 for p in elf.segments(PT_LOAD)), True, "small alignments")
    if t.linker != "bfd":
        expect(len((t.dir / "p").read_bytes()) < 0x1000, True, "small file")


# Changes its own code, and tells about it with its exit code.
CHANGING = """.globl _start
_start: movl $5, counter(%rip)
 movl $30, 1f + 1(%rip)
1: mov $1, %edi
 add counter(%rip), %edi
 add seven(%rip), %edi
 mov $60, %eax
 syscall
.section .rodata
seven: .long 7
.data
.balign 32
counter: .long 1
.bss
.balign 64
.zero 100
.section .note.GNU-stack,"",@progbits
"""


@case
def omagic(t):
    """-N puts everything in one load, which is writable and executable."""
    a = t.obj("a.s", CHANGING)
    everything = PF_R | PF_W | PF_X
    elf = t.elf(t.ld("p", a, "-N"))
    expect([p["p_flags"] for p in elf.segments(PT_LOAD)], [everything], "loads")
    expect(t.run("./p").rc, 42, "what the program says that has changed its code")
    expect(len((t.dir / "p").read_bytes()) < 0x1000, True, "small file")
    elf = t.elf(t.ld("p", a, "-N", "--no-omagic"))
    expect([p["p_flags"] & (PF_W | PF_X) == PF_W | PF_X for p in elf.segments(PT_LOAD)].count(True), 0,
           "writable and executable loads with --no-omagic behind it")
    # Sections that have to be both are no error then.
    t.ld("p", t.obj("b.s", CHANGING.replace(".globl", '.section .both, "awx"\n .globl', 1)), "-N")
    expect(t.run("./p").rc, 42, "a program in a section that is writable and executable")


@case
def omagic_at_an_address(t):
    """With -N and -Ttext, constants and data follow the code directly, as a boot sector needs it."""
    a = t.obj("a.s", CHANGING)
    for option in ("-N",) if t.linker == "bfd" else ("-N", "-n"):
        elf = t.elf(t.ld("p", a, option, "-Ttext", "0x7c00"))
        size = elf.section(".text")["sh_size"]
        expect([elf.section(n)["sh_addr"] for n in (".text", ".rodata", ".data", ".bss")],
               [0x7c00, 0x7c00 + size, 0x7c40, 0x7c80], "addresses with " + option)
    if t.linker != "lld":  # has no flat images with -Ttext
        t.ld("p.bin", a, "-N", "-Ttext", "0x7c00", "--oformat=binary")
        expect(len((t.dir / "p.bin").read_bytes()), 0x44, "size of the flat image")


@case
def omagic_with_script(t):
    """The sections of a script share a load with -N, except across whole pages that aren't used."""
    a = t.obj("a.s", CHANGING)
    t.file("s.ld", """SECTIONS { . = 0x100000; .text : { *(.text) } . = ALIGN(4096); .rodata : { *(.rodata) }
                      . = ALIGN(4096); .data : { *(.data) } .bss : { *(.bss) } }""")
    r = t.must([t.ld_path, "-o", "p", a, "-N", "-T", "s.ld"])
    loads = t.elf("p").segments(PT_LOAD)
    expect([(p["p_flags"], p["p_vaddr"], p["p_memsz"]) for p in loads], [(PF_R | PF_W | PF_X, 0x100000, 0x20a4)], "loads")
    if t.linker != "bfd":  # warns about what was asked for
        expect(r.err, "", "messages")
    t.file("far.ld", "SECTIONS { .text 0x100000 : { *(.text) *(.rodata) } .data 0x200000 : { *(.data) } }")
    t.ld("p", a, "-N", "-T", "far.ld")
    if t.linker != "lld":  # fills the file with zeros up to there
        expect([p["p_vaddr"] for p in t.elf("p").segments(PT_LOAD)], [0x100000, 0x200000], "loads that are far from each other")


@case
def omagic_with_large_data(t):
    """Large data of the medium code model has a load behind .bss with -N too, so the file stays small."""
    a = t.obj("a.s", CHANGING.replace(".zero 100", ".zero 0x100000")
              + '.section .ldata,"awl",@progbits\n .long 9\n .section .lrodata,"al",@progbits\n .long 9\n')
    elf = t.elf(t.ld("p", a, "-N"))
    expect([p["p_filesz"] < 0x2000 for p in elf.segments(PT_LOAD)], [True, True], "small loads")
    expect(elf.section(".ldata")["sh_addr"] > elf.section(".bss")["sh_addr"], True, ".ldata behind .bss")


# --- the order of sections ---------------------------------------------------

def letters(t, *sections, kind='"ax",@progbits'):
    """Assembler for sections that hold a letter each."""
    return "".join(section(name, f' .ascii "{letter}"', kind) for name, letter in sections)


@case(differs={"lld": "keeps the order of the inputs"})
def code_is_grouped_by_how_often_it_runs(t):
    """Compilers tell in the name of a section whether its code runs seldom, once or often. What belongs together stands together."""
    a = t.obj("a.s", ".text\n.globl _start\n_start: .ascii \"m\"\n" + letters(
        t, (".text.first", "f"), (".text.unlikely.one", "u"), (".text.hot.one", "h"), (".text.startup.main", "s")))
    b = t.obj("b.s", letters(
        t, (".text.sorted.3", "3"), (".text.exit", "e"), (".text.hot", "H"), (".text.sorted.2", "2"), (".text.unlikely", "U"),
        (".text.hotter", "x"), (".text", "n")))
    expect(t.elf(t.ld("p", a, b)).content(".text").replace(b"\xcc", b""), b"uUeshH23mfnx", "code")
    elf = t.elf(t.ld("p", a, b, "-Ttext=0x10000"))
    expect(sorted(elf.content(".text")[:8]), sorted(b"uUeshH23"), "what stands in front with -Ttext")


@case(differs={"bfd": "doesn't know the option"})
def kinds_of_code_can_stay_apart(t):
    """-z keep-text-section-prefix has a section for each kind of code."""
    names = (".text.unlikely", ".text.split", ".text.exit", ".text.startup", ".text.hot", ".text.unknown")
    a = t.obj("a.s", RET + letters(t, *((name + ".f", "f") for name in names), (".text.other", "o"), (".text.hot", "h")))
    elf = t.elf(t.ld("p", a, "-z", "keep-text-section-prefix"))
    expect(sorted(n for n in elf.section_names() if n.startswith(".text")), sorted((".text", *names)), "sections")
    expect((elf.content(".text.hot"), elf.content(".text")[-1:]), (b"fh", b"o"), "contents")
    elf = t.elf(t.ld("p", a, "-z", "keep-text-section-prefix", "-z", "nokeep-text-section-prefix"))
    expect([n for n in elf.section_names() if n.startswith(".text")], [".text"], "sections with the option taken back")


@case(differs={"lld": "only sorts what a script places"})
def sections_can_be_sorted_without_script(t):
    """--sort-section also sorts what compilers number or name after functions, but no tables."""
    rw = '"aw",@progbits'
    a, b = (t.obj(name, code + "".join(section(sec, f' .p2align {p}\n .ascii "{letter}"', rw) for sec, p, letter in secs))
            for name, code, secs in (
                ("a.s", RET, ((".data.z", 1, "z"), (".data", 0, "d"), (".table", 0, "1"), (".data.a", 2, "a"))),
                ("b.s", "", ((".data.b", 3, "b"), (".table", 2, "2"), (".data", 1, "D")))))
    for how, order in (("name", b"dDabz"), ("alignment", b"bazDd")):
        elf = t.elf(t.ld("p", a, b, "--sort-section", how))
        expect(elf.content(".data").replace(b"\0", b""), order, "data by " + how)
        expect(elf.content(".table").replace(b"\0", b""), b"12", "table")
    elf = t.elf(t.ld("p", a, b, "--sort-section=alignment", "-Tdata=0x500000"))
    expect(elf.content(".data").replace(b"\0", b""), b"bazDd", "data by alignment, with -Tdata")


# --- kinds of output ---------------------------------------------------------

@case
def program_without_libraries_needs_no_loader(t):
    """Without a shared library among the inputs, a program at a fixed address is static."""
    a = t.obj("a.s", RET)
    elf = t.elf(t.ld("p", a))
    expect([len(elf.segments(kind)) for kind in (PT_INTERP, PT_DYNAMIC)], [0, 0], "PT_INTERP, PT_DYNAMIC")
    elf = t.elf(t.ld("p", a, "-pie", "--no-dynamic-linker"))
    expect([len(elf.segments(kind)) for kind in (PT_INTERP, PT_DYNAMIC)], [0, 1], "the same for a PIE without a loader")
    elf = t.elf(t.ld("p", a, "-pie", "-dynamic-linker", "/lib/my-loader", "--no-dynamic-linker"))
    expect(len(elf.segments(PT_INTERP)), 0, "PT_INTERP if --no-dynamic-linker comes last")
    elf = t.elf(t.ld("p", a, "-pie", "--no-dynamic-linker", "-dynamic-linker", "/lib/my-loader"))
    expect(elf.content(".interp"), b"/lib/my-loader\0", "loader")


@case
def loads_of_addresses_are_shortened_on_demand(t):
    """--no-relax leaves instructions as they are, --relax takes that back."""
    a = t.obj("a.s", ".globl _start\n_start: movq there@GOTPCREL(%rip), %rax\n ret\n.data\n.globl there\nthere: .quad 1\n")
    for args, loads in (([], False), (["--no-relax"], True), (["--no-relax", "--relax"], False)):
        opcode = t.elf(t.ld("p", a, *args)).content(".text")[1]
        expect(opcode == 0x8B, loads, f"the address is loaded with {args}")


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
                      ("interpose", 0x400), ("nodefaultlib", 0x800), ("global", 2), ("loadfltr", 0x10),
                      ("nodump", 0x1000), ("globalaudit", 0x1000000)):
        if t.linker == "lld" and word in ("nodefaultlib", "loadfltr", "nodump", "globalaudit"):
            continue
        expect(one("-z", word) & bit, bit, f"DT_FLAGS_1 with -z {word}")
    expect(one(), 0, "DT_FLAGS_1 without any")


@case
def package_metadata(t):
    """--package-metadata: a note that tools of distributions read, with %XX for awkward characters."""
    a = t.obj("a.s", RET)
    text = '{"type":"deb","name":"x"}'
    escaped = '%7B"type":"deb"%2c"name":"x"%7d'
    for given in (text,) if t.linker == "bfd" else (text, escaped):
        elf = t.elf(t.ld("p", a, f"--package-metadata={given}"))
        note = elf.content(".note.package")
        expect(note[:4] + note[8:16], b"\x04\0\0\0" + bytes.fromhex("7e1afeca") + b"FDO\0", "name and type")
        expect(note[16:].rstrip(b"\0"), text.encode(), "text")
        expect(note[16 + len(text)], 0, "a zero behind it")
        expect(len(note) % 4, 0, "whole words")
        home, = [p for p in elf.segments(PT_NOTE) if p["p_vaddr"] <= elf.section(".note.package")["sh_addr"] <
                 p["p_vaddr"] + p["p_memsz"]]
        expect(home["p_flags"], PF_R, "in a PT_NOTE")
    expect_not_in(".note.package", t.elf(t.ld("p", a, f"--package-metadata={text}", "--package-metadata=")).section_names())
    if t.linker != "bfd":
        t.refused(t.ld_try("-o", "p", a, "--package-metadata=%7"), "NPKLD-CLI-001", "%7")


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
    own = [("--build-id", 16), ("--build-id=fast", 16), ("--build-id=sha256", 32)] if t.linker == "npkld" else [("--build-id", None)]
    for how, size in [("--build-id=md5", 16), ("--build-id=sha1", 20), ("--build-id=0x1234abcd", 4), *own]:
        first = note(a, how)
        if size:
            expect(len(first), size, f"size with {how}")
        expect(first, note(a, how), f"the same input with {how}")
        expect(first == note(b, how), size == 4, f"another input has the same with {how}")
    if t.linker != "lld":
        expect(note(a, "--build-id=0x12-34:ab")[:3], b"\x12\x34\xab", "given number")
    expect(".note.gnu.build-id" in t.elf(t.ld("p", a, "--build-id=sha1", "--build-id=none")).section_names(), False, "--build-id=none")
    first, second = note(a, "--build-id=uuid"), note(a, "--build-id=uuid")
    expect((len(first), len(second), first == second), (16, 16, False), "sizes of two random numbers, and whether they're the same")


@case
def build_id_of_an_input_is_dropped(t):
    """An object may have a build ID of its own, which would come first and be taken for the program's."""
    a = t.obj("a.s", RET + '.section .note.gnu.build-id,"a",@note\n.long 4, 4, 3\n.asciz "GNU"\n.long 0x11111111\n')
    expect(t.elf(t.ld("p", a, "--build-id=0x12345678")).content(".note.gnu.build-id")[16:], b"\x12\x34\x56\x78", "build ID")
    expect(".note.gnu.build-id" in t.elf(t.ld("q", a)).section_names(), False, "a note without --build-id")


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
    for args in (["-s"], ["-S", "-s"]):
        t.link("p", a, *("-Wl," + arg for arg in args))
        names = t.elf("p").section_names()
        expect([n for n in names if n.startswith(".debug") or n in (".symtab", ".strtab")], [], f"with {args}")
        t.prints("p", "hello")
    t.link("p", a, "-Wl,-s,-S")
    names = t.elf("p").section_names()
    expect((".debug_info" in names, ".symtab" in names), (False, True), "with -s -S")


@case(differs={"lld": "reads the list as a version script, and leaves .symtab as it is"})
def symbols_that_a_list_keeps(t):
    """With --retain-symbols-file, .symtab has the names of a list, and what relocations need."""
    a = t.obj("a.c", """
        int counter = 1; static int secret = 2;
        extern int elsewhere(int); extern int absent(void) __attribute__((weak));
        static __attribute__((noinline)) int helper(int n) { return n + secret; }
        __attribute__((noinline)) int work(int n) { return helper(n) + counter + (absent ? absent() : 0); }
        int main(void) { return work(3) + elsewhere(4); }
        """, "-g", "-O1", "-fPIC")
    b = t.obj("b.c", "static int idle = 1; int elsewhere(int n) { return n + idle; } int unused(void) { return 9; }")
    t.file("keep.txt", "main\n  helper\tcounter\nnowhere\nwork\n\n")

    def names(elf):
        return sorted(s["name"] for s in elf.read_symtab(SHT_SYMTAB) if s["name"] and s["type"] != STT_SECTION and s["name"] not in ("a.o", "b.o"))

    listed = ["counter", "helper", "main", "work"]
    if t.linker != "bfd":  # which names the object instead of the source
        listed.insert(0, "a.c")
    keep = "-Wl,--retain-symbols-file=keep.txt"
    for options in [keep], ["-s", keep], ["-Wl,-S", keep]:
        t.link("p", a, b, *options, "-Wl,-E")
        elf = t.elf("p")
        expect(names(elf), listed, f"symbols with {options}")
        expect(".debug_info" in elf.section_names(), True, f"debug information with {options}")
        expect("elsewhere" in elf.dynsym_names(), True, "exports")
        expect(t.run("p").rc, 11, "result")
    t.link("p", a, b, keep, "-Wl,-s")
    expect(".symtab" in t.elf("p").section_names(), False, "symbols if -s comes last")
    t.link("p", a, b, keep, "-Wl,-S")
    elf = t.elf("p")
    expect(("unused" in names(elf), ".debug_info" in elf.section_names()), (True, False), "the same with -S")

    elf = t.elf(t.ld("j.o", a, b, "-r", "--retain-symbols-file=keep.txt"))
    expect_in("absent", names(elf), "what a relocation refers to")
    expect({"unused", "secret", "idle", "b.c"} & set(names(elf)), set(), "names that no list and no relocation has")
    t.link("p", "j.o")
    expect(t.run("p").rc, 11, "result")
    t.refused(t.ld_try("-o", "p", a, b, "--retain-symbols-file=keep.txt", "--retain-symbols-file=keep.txt"),
              "NPKLD-CLI-001", "retain-symbols-file")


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
def last_option_about_undefined_symbols_counts(t):
    """What --unresolved-symbols and its like say can be taken back, but nothing makes up for a hidden symbol."""
    a = t.obj("a.c", "int missing(void); int _start(void){ return missing(); }", "-fPIC")
    ignore, report = "--unresolved-symbols=ignore-in-object-files", "--unresolved-symbols=report-all"
    libs = "--unresolved-symbols=ignore-in-shared-libs"
    for args, refused in (
            (["-z", "undefs"], False), (["-z", "defs", "-z", "undefs"], False), (["-z", "undefs", "-z", "defs"], True),
            ([ignore, "--no-undefined"], True), (["--no-undefined", ignore], False), ([ignore, libs], True),
            (["-shared", report], True), (["-shared", libs], True), (["-shared", report, ignore], False)):
        r = t.ld_try("-o", "p", a, *args)
        if refused:
            t.refused(r, "NPKLD-SYM-002", "missing")
        else:
            expect((r.rc, r.err), (0, ""), f"exit code and messages with {args}")
    b = t.obj("b.c", '__attribute__((visibility("hidden"))) int missing(void); int _start(void){ return missing(); }')
    for args in ([], ["-shared"]):
        t.refused(t.ld_try("-o", "p", b, "--unresolved-symbols=ignore-all", *args), "NPKLD-SYM-002", "missing")


@case(differs={"lld": "leaves the reference strong, so that the loader doesn't start the program"})
def programs_start_without_what_they_lack(t):
    """A program that may have undefined symbols starts, and gets them from a library that has them after all."""
    a = t.obj("a.c", """
        #include <stdio.h>
        extern int missing(void), number;
        int main(int argc, char **argv) {
            if (argc > 1) printf("%d %d\\n", missing(), number); else puts("started");
            return 0; }""", "-fPIC")
    t.link("libx.so", t.obj("x.c", "int number = 8; int missing(void){ return 7; }", "-fPIC"), "-shared")
    for option in ("--unresolved-symbols=ignore-all", "--warn-unresolved-symbols"):
        for kind in ("-pie", "-no-pie", "-static"):
            r = t.cc_link("p", a, kind, "-Wl," + option)
            expect((r.rc, "missing" in r.err), (0, "warn" in option), f"exit code, warning with {option} {kind}")
            t.prints("p", "started")
            if t.npkld and kind != "-static":
                expect(t.run("p", "x", env={"LD_PRELOAD": str(t.dir / "libx.so")}).out, "7 8\n", "with the library")


@case
def libraries_must_have_what_they_need(t):
    """A program is refused if one of its libraries needs a symbol that nobody defines."""
    lib = t.obj("l.c", "int missing(void); int f(void){ return missing(); }", "-fPIC")
    t.link("libl.so", lib, "-shared", "-nostdlib")
    a = t.obj("a.c", "int f(void); int main(void){ return f(); }", "-fPIE")
    t.refused(t.cc_link("p", a, "./libl.so"), "NPKLD-SYM-010", "missing")
    t.link("p", a, "./libl.so", "-Wl,--allow-shlib-undefined")
    t.link("p", a, "./libl.so", "-Wl,--unresolved-symbols=ignore-in-shared-libs")
    r = t.cc_link("p", a, "./libl.so", "-Wl,--unresolved-symbols=ignore-all,--no-allow-shlib-undefined")
    t.refused(r, "NPKLD-SYM-010", "missing")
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
def lists_of_names_add_up(t):
    """Version scripts and dynamic lists may be given several times, and all of them count."""
    a = t.obj("a.c", "int one, two, three;", "-fPIC", "-fno-common")
    for name in ("one", "two"):
        t.file(name + ".list", "{ " + name + "; };")
        t.file(name + ".map", name.upper() + " { global: " + name + "; };")
    t.file("rest.map", "REST { local: *; };")
    for option in ("--dynamic-list", "--export-dynamic-symbol-list"):
        t.ld("p", "-pie", "-e", "0", a, f"{option}=one.list", f"{option}=two.list")
        expect(t.elf("p").dynsym_names(), ["one", "two"], f"exports with two of {option}")
    t.ld("p", "-shared", a, "--version-script=one.map", "--version-script=two.map", "--version-script=rest.map")
    names = t.elf("p").dynsym_names()  # GNU ld has the versions there as well
    expect([n for n in names if n.islower()], ["one", "two"], "exports with several version scripts")


@case
def version_scripts_hide_names_with_a_version(t):
    """A name that .symver gave a version isn't exported if the block of that version keeps it local."""
    a = t.obj("a.s", ".globl old, new, user\n.symver old, f@V1\n.symver new, f@@V2\nold: ret\nnew: ret\nuser: ret\n")
    for blocks, names in (("V1 { global: user; local: *; }; V2 { } V1;", {"f@@V2"}),
                          ("V1 { global: user; f; local: *; }; V2 { } V1;", {"f@V1", "f@@V2"}),
                          ("V1 { global: user; local: *; }; V2 { global: f; } V1;", {"f@@V2"}),
                          ("V1 { global: user; local: old; new; }; V2 { local: f; } V1;", {"f@V1"}),
                          ("V1 { global: user; local: old; new; }; V2 { } V1;", {"f@V1", "f@@V2"})):
        t.file("v.map", blocks)
        t.ld("p", "-shared", a, "--version-script=v.map")
        expect(t.versioned_names("p"), names | {"user@@V1"}, blocks)


@case(differs={"lld": "checks this unless --undefined-version is given, and local names too"})
def version_scripts_can_be_checked(t):
    """--no-undefined-version: a version script may only name what the library defines."""
    a = t.obj("a.c", "int here, both[2]; extern int far; int get(void){ return far; }", "-fPIC", "-fcommon")
    t.obj("b.c", "int far;", "-fPIC")
    t.link("libb.so", "b.o", "-shared")
    t.file("good.map", "V1 { global: here; both; no_match*; local: *; gone; }; V2 { global: get; } V1;")
    t.file("bad.map", 'V1 { global: here; missing; local: *; }; V2 { global: far; extern "C" { "a b"; }; } V1;')
    t.file("plain.map", "{ global: lost; local: *; };")
    link = ["-shared", a, "./libb.so"]
    elf = t.elf(t.ld("p", *link, "--version-script=good.map", "--no-undefined-version"))
    expect([n for n in ("here", "both", "get") if elf.dynsym(n) is None], [], "exports that are missing")
    for script in ("bad.map", "plain.map"):
        t.ld("p", *link, f"--version-script={script}")
        t.ld("p", *link, f"--version-script={script}", "--no-undefined-version", "--undefined-version")
    result = t.ld_try(*link, "--version-script=bad.map", "--no-undefined-version")
    for name in ("missing in V1", "far in V2", "a b in V2"):
        t.refused(result, "NPKLD-SYM-011", name)
    t.refused(t.ld_try(*link, "--version-script=plain.map", "--no-undefined-version"), "NPKLD-SYM-011", "lost")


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
def defsym_forward_aliases(t):
    """An alias can name a later alias, including one whose target is in an archive."""
    t.ar("lib.a", t.obj("start.s", RET))
    aliases = ("--defsym=x=y", "--defsym=y=z", "--defsym=z=_start")
    for order in (aliases, aliases[::-1]):
        elf = t.elf(t.ld("p", *order, "lib.a"))
        expect([elf.sym(n)["value"] for n in "xyz"], [elf.sym("_start")["value"]] * 3)
    if t.npkld:
        elf = t.elf(t.ld("p", "start.o", "--defsym=x=absent", *aliases, "--defsym=z=7"))
        expect([elf.sym(n)["value"] for n in "xyz"], [7, 7, 7], "last definition wins")
        t.refused(t.ld_try("start.o", "--defsym=x=y", "--defsym=y=x"), "NPKLD-SCR-013", "circular --defsym")


@case(differs={"bfd": "uses provisional addresses for forward aliases with offsets"})
def defsym_alias_offsets(t):
    """A chain adds each offset once, including after a partial link and after script layout."""
    a = t.obj("a.s", RET + ".zero 16\n")
    args = ("--defsym=x=y+2", "--defsym=y=z-1", "--defsym=z=_start+4", "--defsym=w=y+5")
    for order in (args, args[::-1]):
        elf = t.elf(t.ld("p", a, *order))
        start = elf.sym("_start")["value"]
        expect([elf.sym(n)["value"] - start for n in "xyzw"], [5, 3, 4, 8])
    if t.npkld:
        t.ld("part.o", "-r", a, *args)
        elf = t.elf(t.ld("p", "part.o"))
        expect(elf.sym("x")["value"] - elf.sym("_start")["value"], 5)
        t.file("place.ld", "SECTIONS { .text 0x400000 : { *(.text) end = .; } point = x + 2; }")
        elf = t.elf(t.ld("p", "-Tplace.ld", a, "--defsym=x=y+1", "--defsym=y=end+4"))
        expect(elf.sym("point")["value"] - elf.sym("end")["value"], 7)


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


@case(differs={"bfd": "has no such options"})
def libraries_can_bind_what_is_not_weak(t):
    """-Bsymbolic-non-weak and -Bsymbolic-non-weak-functions leave weak definitions to the loader."""
    t.obj("a.c", """
        int strong(void) { return 1; }  __attribute__((weak)) int weak(void) { return 2; }
        int data = 3;  __attribute__((weak)) int weak_data = 4;
        int all(void) { return strong() + weak() + data + weak_data; }""", "-O0", "-fPIC")
    for option, left in (("-Bsymbolic-non-weak", ["weak", "weak_data"]),
                         ("-Bsymbolic-non-weak-functions", ["data", "weak", "weak_data"]),
                         ("-Bsymbolic-functions", ["data", "weak_data"])):
        elf = t.elf(t.ld("p.so", "-shared", "a.o", option))
        expect(sorted({r[2] for r in elf.relocs(".rela.dyn") + elf.relocs(".rela.plt")}), left, f"looked up with {option}")


@case
def archives_can_stay_private(t):
    """--exclude-libs hides what comes from archives."""
    t.obj("m.c", "int inner(void){ return 1; }", "-fPIC")
    t.ar("libm1.a", "m.o")
    a = t.obj("a.c", "int inner(void); int outer(void){ return inner(); }", "-fPIC")
    for libs, seen in (("ALL", False), ("libm1.a", False), ("libx.a:libm1.a", False), ("libx.a", True)):
        names = t.elf(t.ld("l.so", a, "libm1.a", "-shared", f"--exclude-libs={libs}")).dynsym_names()
        expect(("outer" in names, "inner" in names), (True, seen), f"exports with {libs}")
    if t.linker != "bfd":  # which doesn't know --start-lib
        names = t.elf(t.ld("l.so", a, "--start-lib", "m.o", "--end-lib", "-shared", "--exclude-libs=ALL")).dynsym_names()
        expect("inner" in names, True, "exports from an object that is no archive")


# --- inputs ------------------------------------------------------------------

@case(differs={"lld": "has no --audit and no --depaudit"})
def texts_for_the_loader(t):
    """--filter, --auxiliary, --audit and --depaudit name libraries in .dynamic. The last two make lists."""
    a = t.obj("a.c", "int g;", "-fPIC")
    elf = t.elf(t.ld("p.so", "-shared", a, "-F", "real.so", "-f", "one.so", "--auxiliary=two.so", "--audit=x.so",
                     "--depaudit=y.so", "--audit", "z.so", "--audit=x.so", "-soname", "p"))
    for tag, texts in ((DT_FILTER, ["real.so"]), (DT_AUXILIARY, ["one.so", "two.so"]), (DT_AUDIT, ["x.so:z.so"]),
                       (DT_DEPAUDIT, ["y.so"]), (DT_SONAME, ["p"])):
        expect(elf.dynamic_strings(tag), texts, f"entries with the tag {tag:#x}")
    t.link("p", t.obj("m.c", HELLO), "-Wl,--depaudit=y.so")
    expect(t.elf("p").dynamic_strings(DT_DEPAUDIT), ["y.so"], "the entry of a program")
    for option in ("--filter=real.so", "--auxiliary=one.so"):  # which stand for a library
        t.refused(t.cc_link("p", "m.o", "-Wl," + option), "NPKLD-CLI-007", option.split("=")[0])


@case(differs={"lld": "has no such options"})
def libraries_pass_on_their_auditors(t):
    """What a library names with --audit audits a program too, if it needs the library."""
    t.ld("one.so", "-shared", t.obj("one.c", "int f(void) { return 1; }", "-fPIC"), "--audit=x.so:y.so", "-soname", "one.so")
    t.ld("two.so", "-shared", t.obj("two.c", "int g(void) { return 1; }", "-fPIC"), "--audit=z.so", "-soname", "two.so")
    main = t.obj("m.c", "int f(void); int main(void) { return f(); }")
    named = lambda *args: t.elf(t.ld("p", main, "-e", "main", *args)).dynamic_strings(DT_DEPAUDIT)
    expect(named("one.so", "two.so"), ["x.so:y.so:z.so"], "with both libraries")
    if t.npkld:  # GNU ld also takes them from libraries that --as-needed leaves out
        expect(named("--as-needed", "one.so", "two.so"), ["x.so:y.so"], "with the one that is needed")
    expect(named("one.so", "--depaudit=y.so"), ["y.so:x.so"], "with --depaudit")


@case
def a_filter_stands_for_another_library(t):
    """The loader takes from the library of --auxiliary what is there, and the rest from this one."""
    t.obj("real.c", "int f(void) { return 1; }", "-fPIC")
    t.link("real.so", "-shared", "real.o", "-Wl,-soname,real.so")
    t.obj("own.c", "int f(void) { return 2; } int g(void) { return 3; }", "-fPIC")
    t.link("own.so", "-shared", "own.o", "-Wl,-soname,own.so", "-Wl,-f,real.so")
    t.obj("m.c", '#include <stdio.h>\nint f(void), g(void); int main(void){ printf("%d %d\\n", f(), g()); return 0; }')
    t.link("p", "m.o", "own.so")
    t.prints("p", "1 3")


@case(differs={"lld": "has no such option"})
def library_loaded_only_once(t):
    """-z unique asks the loader to have a library once, whatever the namespaces."""
    a = t.obj("a.c", "int g;", "-fPIC")
    flags = lambda *args: t.elf(t.ld("p.so", "-shared", a, *args)).dynamic(DT_GNU_FLAGS_1)
    expect(flags("-z", "unique"), [DF_GNU_1_UNIQUE], "DT_GNU_FLAGS_1")
    expect(flags("-z", "unique", "-z", "nounique"), [], "DT_GNU_FLAGS_1 after -z nounique")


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
def script_under_sysroot(t):
    """Only a script inside the sysroot redirects an absolute input to that tree."""
    host = t.obj("a.s", RET + ".globl x\n.set x, 1\n")
    target = t.obj("b.s", RET + ".globl x\n.set x, 2\n")
    path = t.dir / host
    t.file(f"sdk{path}", (t.dir / target).read_bytes())
    for folder, value in (("sdk", 2), ("sdk2", 1)):
        script = t.file(f"{folder}/in.ld", f"INPUT({path})\n")
        for suffix in ("", "/"):
            elf = t.elf(t.ld("p", f"--sysroot={t.dir}/sdk{suffix}", str(t.dir / script)))
            expect(elf.sym("x")["value"], value, f"script in {folder}, suffix {suffix!r}")


@case(differs={"lld": "stops at a directory named like the library"})
def directory_named_like_a_library(t):
    """A directory named libx.so doesn't hide a library later in the search path."""
    (t.dir / "one/libx.so").mkdir(parents=True)
    (t.dir / "two").mkdir()
    t.ar("two/libx.a", t.obj("x.s", ".globl x\n.set x, 42\n"))
    a = t.obj("a.s", RET + ".quad x\n")
    expect(t.elf(t.ld("p", a, "-Lone", "-Ltwo", "-lx")).sym("x")["value"], 42)


@case
def any_file_as_data(t):
    """-b binary: the bytes of a file, with symbols for their start, their end and their number."""
    text = t.file("sub/some-file.v1", "hello\n")
    empty = t.file("empty", "")
    main = t.obj("m.c", """
        #include <stdio.h>
        extern const char _binary_sub_some_file_v1_start[], _binary_sub_some_file_v1_end[], _binary_sub_some_file_v1_size[];
        extern const char _binary_empty_start[], _binary_empty_end[];
        int main(void){
            printf("%.*s", (int)(_binary_sub_some_file_v1_end - _binary_sub_some_file_v1_start), _binary_sub_some_file_v1_start);
            printf("%ld %ld\\n", (long)_binary_sub_some_file_v1_size, (long)(_binary_empty_end - _binary_empty_start));
            return 0; }""", "-fno-pie")
    for name in ("-b", "--format"):
        for default in ("default", "elf64-x86-64") if t.linker != "lld" else ("default", "elf"):
            t.prints(t.link("p", "-no-pie", main, f"-Wl,{name},binary", text, empty, f"-Wl,{name},{default}"), "hello\n6 0")
    expect(t.elf("p").home("_binary_sub_some_file_v1_start"), ".data", "section")
    a = t.obj("a.s", RET)
    if t.linker != "bfd":  # for which an archive always is one
        names = t.elf(t.ld("p", a, "-b", "binary", t.ar("libm.a", main), "-b", "default")).sym_names()
        expect(names, ["_binary_libm_a_end", "_binary_libm_a_size", "_binary_libm_a_start", "_start"], "symbols")
    t.file("place.ld", "SECTIONS { .text : { *(.text) } .blob : { *some-file*(.data) } .data : { *(.data) } }")
    t.ld("p", a, "--oformat=elf64-x86-64" if t.linker != "lld" else "-nostdlib", "-T", "place.ld", "-b", "binary", text)
    elf = t.elf("p")
    expect(elf.section_bytes(elf.section(".blob")), b"hello\n", "what a script finds by the name of the file")
    t.refused(t.ld_try("-o", "p", a, "-b", "srec", "nowhere"), "NPKLD-CLI-003", "--format=srec")


@case
def state_of_the_command_line(t):
    """-static, --as-needed and --whole-archive count for what follows, and can be saved."""
    t.link("libs.so", t.obj("s.c", "int s(void){ return 1; }", "-fPIC"), "-shared", "-nostdlib")
    t.obj("m.c", "int s(void){ return 2; }")
    t.ar("libs.a", "m.o")
    a = t.obj("a.c", "int s(void); int _start(void){ return s(); }")
    def needed(obj, *args):
        elf = t.elf(t.ld("p", obj, "-L.", *args))
        return elf.dynamic_strings(DT_NEEDED) if elf.section_by_name(".dynstr") else []

    expect(needed(a, "-ls"), ["libs.so"], "a shared library")
    for static in ("-Bstatic", "-static"):
        expect(needed(a, static, "-ls"), [], static)
        expect(needed(a, "--push-state", static, "--pop-state", "-ls"), ["libs.so"], f"--pop-state after {static}")
        expect(needed(a, static, "-Bdynamic", "-ls"), ["libs.so"], f"-Bdynamic after {static}")
        expect(needed(a, "-ls", static), ["libs.so"], f"{static} behind the library")
        expect(needed("-pie", a, static, "-Bdynamic", "-ls"), ["libs.so"], f"-pie {static}")
    b = t.obj("b.c", "int _start(void){ return 0; }")
    expect(needed(b, "-ls"), ["libs.so"], "a library that isn't used")
    expect(needed(b, "--as-needed", "-ls"), [], "--as-needed")
    expect(needed(b, "--as-needed", "--no-as-needed", "-ls"), ["libs.so"], "--no-as-needed")
    if t.npkld:
        t.refused(t.ld_try("-o", "p", a, "--pop-state"), "NPKLD-CLI-001", "--pop-state")


@case
def program_with_one_library_linked_statically(t):
    """-Wl,-static before one library and -Wl,-Bdynamic behind it leave the program a dynamic one."""
    t.link("libs.so", t.obj("s.c", "int s(void){ return 1; }", "-fPIC"), "-shared")
    t.obj("m.c", "int s(void){ return 2; }", "-fPIC")
    t.ar("libs.a", "m.o")
    a = t.obj("a.c", '#include <stdio.h>\nint s(void); int main(void){ printf("%d\\n", s()); return 0; }', "-fPIE")
    for kind in ("-pie", "-no-pie"):
        t.prints(t.link("p", a, "-L.", kind, "-Wl,-static", "-ls", "-Wl,-Bdynamic"), "2")
        expect(len(t.elf("p").segments(PT_INTERP)), 1, "PT_INTERP")


@case
def ways_to_write_an_option(t):
    """One dash or two, and a value behind a '=' or as the next argument. Only -output means -o utput."""
    a = t.obj("a.s", RET)

    def outputs(options, *ways):
        for way in ways:
            t.ld("p", a, *options, *way)
            yield (t.dir / "p").read_bytes()
    names = outputs(["-shared"], ["-soname=x.so"], ["-soname", "x.so"], ["--soname=x.so"], ["--soname", "x.so"],
                    ["-h", "x.so"], ["-hx.so"])
    expect(len(set(names)), 1, "outputs of six ways to name a library")
    nothing = outputs([], [], ["--compress-debug-sections=none"], ["--compress-debug-sections", "none"])
    expect(len(set(nothing)), 1, "outputs with and without an option that asks for nothing")
    a = t.obj("b.s", RET + '.section .debug_x,"",@progbits\n.fill 99,4,7')
    packed = outputs(["--compress-debug-sections=zlib"], [], ["--compress-debug-sections=none", "--compress-debug-sections=zlib"],
                     *([] if t.linker == "lld" else [["--compress-debug-sections=zlib-gabi"]]))
    expect(len(set(packed)), 1, "outputs of ways to ask for zlib")
    pages = outputs([], ["-z", "max-page-size=65536"], ["-zmax-page-size=65536"])
    expect(len(set(pages)), 1, "outputs of two ways to write -z")
    t.must([t.ld_path, a, "-output"])
    expect(t.elf("utput").e_type, 2, "type of the file")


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
def long_response_argument(t):
    """Quoted and unquoted parts of one argument stay together across buffer growth."""
    t.obj("a.s", RET)
    stem = "ab cd" * 5000
    t.file("args", f"""-shared --soname=lib"{stem}"' tail'\\ file.so a.o --defsym=last=7""")
    elf = t.elf(t.ld("p", "@args"))
    expect(elf.dynamic_strings(DT_SONAME) == [f"lib{stem} tail file.so"], True, "soname")
    expect(elf.sym("last")["value"], 7)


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


@case
def who_defines_a_symbol(t):
    """-y names the files that define a symbol or refer to it, also when the link fails."""
    a = t.obj("a.c", "int two(void); int common; int main(void){ return two() + common; }", "-fcommon")
    t.ar("libb.a", t.obj("b.c", "int two(void){ return 2; }"))
    t.ar("libc.a", t.obj("c.c", "int two(void){ return 3; }"))
    t.ld("libs.so", t.obj("s.c", "int two(void){ return 4; }", "-fPIC"), "-shared")
    r = t.ld_try("-o", "p", a, "libb.a", "libc.a", "-e", "main", "-y", "two", "-ycommon", "--trace-symbol=main")
    expect(r.rc, 0, "exit code")
    said = [line.removeprefix("ld: ").split("ld.bfd: ")[-1] for line in (r.out + r.err).splitlines()]
    for line in ("a.o: reference to two", "a.o: definition of main", "libb.a(b.o): definition of two"):
        expect_in(line, said, "the trace")
    if t.linker == "npkld":
        for line in ("a.o: common definition of common", "libc.a(c.o): unused definition of two"):
            expect_in(line, said, "the trace")
        expect(r.err, "", "warnings")
        t.file("m.ld", "SECTIONS { .text : { *(.text*) } two = .; }")
        r = t.ld_try("-o", "p", a, "-T", "m.ld", "--defsym=other=5", "-e", "main", "-y", "two", "-y", "other")
        expect(r.out, "a.o: reference to two\n--defsym: definition of other\nlinker script: definition of two\n", "trace")
    r = t.ld_try("-o", "p", a, "libs.so", "-e", "main", "-y", "two")
    expect_in("libs.so: " + ("" if t.linker == "bfd" else "shared ") + "definition of two", r.out + r.err, "a library")
    r = t.ld_try("-o", "p", a, "b.o", "c.o", "-e", "main", "-y", "two")
    expect(r.rc, 1, "exit code with two definitions")
    for o in ("b.o", "c.o") if t.linker == "npkld" else ("b.o",):
        expect_in(f"{o}: definition of two", r.out + r.err, "a failed link")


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


@case(differs={"bfd": "doesn't escape colons or tabs in dependency files",
               "lld": "doesn't escape colons or tabs in dependency files"})
def make_special_characters(t):
    """A colon or tab in a file name doesn't turn one Make dependency into several."""
    obj = t.obj("a.s", RET)
    t.file("Makefile", "p\\:out: ; @echo again\ninclude p.d\n")
    for name in ("a:b.o", "a\tb.o", "a\\:b.o", "a\\#b.o", "a\\\tb.o"):
        t.file(name, (t.dir / obj).read_bytes())
        t.ld("p:out", name, "--dependency-file=p.d")
        os.utime(t.dir / name, (1, 1))
        expect_in("up to date", t.must(["make", "-r", "p:out"]).out, repr(name))
        os.utime(t.dir / "p:out", (0, 0))
        expect_in("again", t.must(["make", "-r", "p:out"]).out, repr(name))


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
    a = t.obj("a.s", RET)
    for i, args in enumerate((["-v", a], [a, "-v"], ["--verbose", a], ["-V", "-o", "x", a])):
        r = t.ld_try("-o", f"p{i}", *args)  # only without inputs it's all there is to do
        expect((r.rc, (t.dir / args[args.index("-o") + 1] if "-o" in args else t.dir / f"p{i}").exists()), (0, True), str(args))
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
