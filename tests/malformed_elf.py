#!/usr/bin/env python3
"""AT-25: Directed + seeded damaged-input robustness suite (doc 04 §3).

    malformed_elf.py [--first N] [--count N] [--workers N]

The damaged inputs are numbered, and a number always gives the same one. Those that npkld
fails on are kept in build/malformed.

Every damaged input runs with bounded time and output size:
  - exit 1 MUST emit an NPKLD-* diagnostic on stderr
  - exit 0 is allowed ONLY if elf_audit.py passes on the output (a linker script may
    ask for anything, so what it lays out isn't audited)
  - exit 2 is allowed ONLY when the output is over the limit, 256 MiB, or when a damaged
    linker script or thin archive names a file that isn't there
  - exit 3 (internal defect / failsafe!), signal, or timeout is a FAILURE!

Two of five are linked with compressed debug sections, one in each format, every third one
with --emit-relocs, and a quarter with one of the options in RARE. Every tenth one is also joined with -r, by the same rules
and in two of three cases with compression. The object that comes out must then link or fail
as the input itself did. Another tenth is linked once more between --start-lib and --end-lib.
And with another one, a damaged program gives its names to --just-symbols, by the same rules,
and with one more, a damaged file says in which order the sections of an object stand. Most
objects with GCC's own code are linked with a program that stands for GCC and takes them all.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
import os
import pathlib
import random
import resource
import struct
import subprocess
import sys
import tempfile

import elf_audit
from tool_paths import LLVM_BIN, NPKLD

ROOT = pathlib.Path(__file__).resolve().parents[1]
CC = os.path.join(LLVM_BIN, "clang")
KEPT = ROOT / "build/malformed"
AUDIT_MEMORY = 2 << 30
THIN = b"!<thin>"
BINARIES = (b"\x7fELF\x02\x01\x01", b"!<arch>", THIN)
PACKED = [["--compress-debug-sections=zlib"], ["--compress-debug-sections=zstd"]]
# Options that make npkld look at more of an input, say more about it, or do more with it.
RARE = [["--gc-sections"], ["-z", "notext"], ["--why-extract=/dev/null"], ["-Map=/dev/null", "--print-map-discarded"], ["--cref"],
        ["-z", "unique-symbol"], ["-z", "mark-plt"], ["-z", "nosectionheader"], ["--fortran-common"], ["--reproduce=/dev/null"],
        ["--unique"], ["--compress-sections=.debug*=zlib"], ["--compress-sections=.comment=zstd"], ["--default-symver"],
        ["-z", "report-relative-reloc"], ["-z", "isa-level-report=all"], ["-z", "indirect-extern-access"], ["-pie"],
        ["--warn-section-align"], ["--noinhibit-exec"], ["-z", "pack-relative-relocs", "-pie"], ["-shared", "-u", "_start"], ["-s"], ["-S"],
        ["-x"], ["--trace"], ["-N"], ["-n"], ["--oformat=binary"], ["--warn-common"], ["--no-relax"], ["--hash-style=both"],
        ["--export-dynamic"], ["--package-metadata={}"], ["--just-symbols=program"], ["--no-gc-sections"], ["--icf=all"], ["--icf=safe"]]
# These are for objects that have something twice, and say how often one function calls another.
FOLDING = [["--icf=all"], ["--icf=safe"], ["--icf=all", "--ignore-data-address-equality", "--print-icf-sections"]]
ORDERING = [[], ["--symbol-ordering-file=names.txt"], ["--shuffle-sections=*=5"], ["--call-graph-profile-sort=none"], ["--print-symbol-order=/dev/null"]]
# With these, the output isn't what the audit is about.
UNLIKE = ("nosectionheader", "-N", "-n", "--oformat=binary")


# Something of everything that an object can ask of a linker.
RICH_OBJECT = r"""
#pragma comment(lib, "ok.a")
__thread int counted = 5;
static __thread int zeros[3];
int common[4];
extern int absent(void) __attribute__((weak));
static int chosen(void) { return 1; }
static void *choose(void) { return chosen; }
int picked(void) __attribute__((ifunc("choose")));
const char *const names[] = {"one", "two", "the other one"};
static int table[] = {1, 2, 3};
int *const inside = &table[1];
__attribute__((constructor)) static void begin(void) { counted++; }
__attribute__((section("marks"), used)) static int mark = 7;
extern int __start_marks[], __stop_marks[];
int work(int n) {
    int (*call)(void) = picked;
    if (absent) n += absent();
    zeros[n & 1] = common[n & 3] + *inside;
    return call() + counted + zeros[0] + names[n & 1][0] + (int)(__stop_marks - __start_marks);
}
void _start(void) { work(1); for (;;) __asm__("hlt"); }
__asm__(".section .text.shared,\"axG\",@progbits,shared,comdat\n.weak shared\nshared: .cfi_startproc\nret\n.cfi_endproc\n"
        ".section .data.rel.ro,\"aw\",@progbits\n.quad shared, common + 4\n.text\n"
        ".globl versioned\nversioned: ret\n.symver versioned, versioned@@V1\n");
"""

# Functions and constants that are there twice, for --icf, with all that belongs to a function.
TWINS_OBJECT = """
int seen;
void __gcc_personality_v0(void) { }
static void undo(int *held) { seen -= *held; }
__attribute__((noinline)) void step(int n) { seen += n; }
#define TWICE(what) what(1) what(2)
#define FIRST(i) const int fixed##i[] = {3, 1, 4, 1, 5}; int even##i(int); int odd##i(int);
#define SECOND(i) __attribute__((noinline)) int twin##i(int n) { \\
        __attribute__((cleanup(undo))) int held = n; step(n); return fixed##i[n & 3]; } \\
    __attribute__((noinline)) int even##i(int n) { return n ? odd##i(n - 1) + 2 : 1; } \\
    __attribute__((noinline)) int odd##i(int n) { return n ? even##i(n - 1) * 3 : 0; } \\
    __attribute__((weak)) int chosen##i(void) { return 7; } static int (*own##i)(void) = chosen##i; \\
    int asked##i(void) { return own##i() + sizeof "ab" + "abc"[seen & 1]; }
TWICE(FIRST) TWICE(SECOND)
__asm__(".cg_profile _start, twin1, 20\\n.cg_profile twin1, step, 300\\n.cg_profile even2, odd2, 7\\n.cg_profile _start, odd2, 9");
void _start(void) { step(twin1(1) + twin2(2) + even1(3) + even2(4) + asked1() + asked2()); for (;;) __asm__("hlt"); }
"""

# Whatever is said about it names functions and lines, which npkld reads from its line table.
LINES_OBJECT = """
int absent(int);
extern int missing[];
int *pointer = missing + 1;
static int helper(int n) {
  return absent(n) + absent(2);
}
int _start(int n)
{
  if (n) return helper(n);
  return absent(n + 1);
}
"""
# An object with GCC's own code, for link-time optimization. npkld only reads the names in it: name, COMDAT group,
# kind, visibility, size and number.
CODE_NAMES = [("_start", "", 0, 0, 0, 200), ("chosen", "", 1, 0, 0, 197), ("unseen", "", 0, 3, 0, 221),
              ("_Z3addIiET_S0_S0_", "_Z3addIiET_S0_S0_", 1, 0, 0, 227), ("_Z3addIdET_S0_S0_", "_Z3addIdET_S0_S0_", 1, 0, 0, 235),
              ("common", "", 4, 0, 4, 214), ("other", "", 4, 1, 400, 216), ("needed", "", 2, 0, 0, 240), ("absent", "", 3, 0, 0, 241),
              ("fun@V1", "", 0, 0, 0, 250), ("fun@@V2", "", 0, 0, 0, 251)]
CODE_OBJECT = "\n".join(
    [".file \"code.cpp\"", ".comm __gnu_lto_slim,1,1", ".globl __gnu_lto_slim"]
    + [f'.section {name},"e",@progbits\n.zero {size}' for name, size in (
        (".gnu.lto_.lto.1f", 8), (".gnu.lto__start.4.1f", 70), (".gnu.lto_.decls.1f", 200), (".gnu.lto_.opts", 40))]
    + [f'.section .gnu.lto_.symtab.{part},"e",@progbits\n' + "\n".join(
        f'.asciz "{name}"\n.asciz "{group}"\n.byte {kind}, {seen}\n.quad {size}\n.long {slot}' for name, group, kind, seen, size, slot in names)
       for part, names in (("1f", CODE_NAMES[:9]), ("2e", CODE_NAMES[4:]))]
    + ['.section .note.GNU-stack,"",@progbits', ""])
# Says that it has made ok.o of that.
WRAPPER = "#!/bin/sh\necho ok.o\n"
COMPILES = ["-plugin-opt=./lto-wrapper", "-plugin-opt=-fresolution=/dev/null", "--plugin-save-temps"]

# What options may read to find out what comes first.
ORDERS = [b"# names\ntwin2\n  step\nabsent\n\nfixed1 # the first one\n",
          b"_start twin1 20\ntwin1 step 300\nstep twin2 18446744073709551615\neven2 odd2 0x7 # and more\n",
          b".text : { *(.text.step) twins.o(.text.odd? .text.even?) mark = . + 8; BYTE(1) }\n/* more */ .data : { KEEP(*(SORT(.data.*))) }\n"
          b".rodata : { *(EXCLUDE_FILE(*crt*.o) .rodata.fixed*) }\n"]
# And of what a linker script can say.
RICH_SCRIPT = """
ENTRY(_start) SEARCH_DIR(.) EXTERN(work)
MEMORY { rom (rx) : ORIGIN = 0x10000, LENGTH = 64K  ram (rw!x) : ORIGIN = 0x200000, LENGTH = 1M }
PHDRS { text PT_LOAD FILEHDR PHDRS FLAGS(5); data PT_LOAD; tls PT_TLS; }
base = DEFINED(base) ? base : 1 << 4 | 3;
SECTIONS {
  . = ORIGIN(rom) + SIZEOF_HEADERS;
  .text : ALIGN(16) { *(.text .text.*) KEEP(*(.init)) . = ALIGN(8); etext = .; } >rom :text =0x90909090
  .rodata : { *(EXCLUDE_FILE(*crt*.o) .rodata* SORT_BY_ALIGNMENT(SORT_BY_NAME(.rodata.*))) } >rom
  .eh_frame : { KEEP(*(.eh_frame)) }
  .tdata : { *(.tdata .tdata.*) } >ram AT>rom :data :tls
  .tbss : { *(.tbss) }
  .data BLOCK(0x100) : SUBALIGN(8) {
    begin = .; *(.data SORT(.data.*) .got .got.plt .init_array) BYTE(1) LONG(2 + 3 * 4) QUAD(ADDR(.text))
    . += 0x10; FILL(0xDEAD) end = ABSOLUTE(.);
  } >ram AT>rom :data
  .bss (NOLOAD) : { *(.bss .bss.*) *(COMMON) } >ram
  PROVIDE(finish = MAX(., LOADADDR(.data) + SIZEOF(.data)));
  ASSERT(SIZEOF(.text) < LENGTH(rom), "too big")
  /DISCARD/ : { *(.comment .note.*) }
}
"""


def build_seed_corpus(cdir: pathlib.Path) -> tuple:
    """Directed malformed cases, the valid files that others are made from (objects, archives, a
    shared library, linker scripts), and a program."""
    (cdir / "ok.s").write_text(r'''
.text
.globl _start
_start:
  .cfi_startproc
  mov $60, %eax
  xor %edi, %edi
  syscall
  .cfi_endproc
.section .rodata,"a",@progbits
  .asciz "hello"
.section .note.GNU-stack,"",@progbits
''')
    subprocess.run([CC, "-c", str(cdir / "ok.s"), "-o", str(cdir / "ok.o")], check=True)
    ok_obj = (cdir / "ok.o").read_bytes()

    # Debug information, compressed in both ways. No name of a directory may get into it,
    # or the damaged inputs would be others each time.
    (cdir / "rich.c").write_text(RICH_OBJECT)
    packed_objs = []
    for method in ("zlib", "zstd"):
        subprocess.run([CC, "-c", "-g", f"-gz={method}", "-O1", "-fdebug-compilation-dir=.", "rich.c",
                        "-o", f"{method}.o"], cwd=cdir, check=True)
        packed_objs.append((cdir / f"{method}.o").read_bytes())
    (cdir / "lines.c").write_text(LINES_OBJECT)
    lines_objs = []
    for version in ("5", "4"):
        subprocess.run([CC, "-c", f"-gdwarf-{version}", "-fdebug-compilation-dir=.", "lines.c", "-o", "lines.o"], cwd=cdir, check=True)
        lines_objs.append((cdir / "lines.o").read_bytes())

    # Valid archive seed
    subprocess.run([os.path.join(LLVM_BIN, "llvm-ar"), "rcs", str(cdir / "ok.a"), str(cdir / "ok.o")], check=True)
    ok_arc = (cdir / "ok.a").read_bytes()

    # Valid shared library seed
    (cdir / "s.c").write_text("int f(void){return 1;}\n")
    subprocess.run([CC, "-fPIC", "-c", str(cdir / "s.c"), "-o", str(cdir / "s.o")], check=True)
    subprocess.run([NPKLD, "-shared", "-soname", "libs.so", "-o", str(cdir / "ok.so"), str(cdir / "s.o")], check=True)
    ok_so = (cdir / "ok.so").read_bytes()

    # A thin archive names files, and members of other archives. The damaged ones look for them from
    # directories beside this one.
    made = cdir.parent / "work/made"
    made.mkdir()
    subprocess.run(["ar", "rcsT", "thin.a", "../../corpus/ok.a", "../../corpus/s.o"], cwd=made, check=True)
    thin_arc = (made / "thin.a").read_bytes()

    directed = []

    def add_dir(name: str, data: bytes, extra_args=None, code=1):
        directed.append((name, data, extra_args or [], code))

    # 1. Empty & short files
    add_dir("empty", b"")
    add_dir("short_3", b"\x7fEL")
    add_dir("short_63", ok_obj[:63])
    add_dir("bad_magic", b"XXXX" + ok_obj[4:])

    # 2. Every ELF header count & offset field at its maximum!
    for label, off, fmt, val in [
        ("elf32", 4, "<B", 1),
        ("big_endian", 5, "<B", 2),
        ("bad_ev", 6, "<B", 9),
        ("bad_etype", 16, "<H", 2),
        ("bad_emach", 18, "<H", 183),
        ("max_shoff", 40, "<Q", 0xFFFFFFFFFFFFFFFF),
        ("zero_shoff", 40, "<Q", 0),
        ("max_shnum", 60, "<H", 0xFFFF),
        ("max_shstrndx", 62, "<H", 0xFFFE),
        ("bad_ehsize", 52, "<H", 0xFFFF),
        ("bad_shentsize", 58, "<H", 0xFFFF),
        ("xindex_no_sh0", 60, "<HH", (0, 0xFFFF)),
    ]:
        b = bytearray(ok_obj)
        if isinstance(val, tuple):
            struct.pack_into(fmt, b, off, *val)
        else:
            struct.pack_into(fmt, b, off, val)
        add_dir(f"ehdr_{label}", bytes(b))

    # 3. Section header extremes (max sh_offset, max sh_size, max sh_addralign, SHF_COMPRESSED, SHT_REL, NOBITS 0xFFFFFFFFFFFFFFFF)
    ef = elf_audit.ElfFile(ok_obj, "ok.o")
    text_sh = ef.section_by_name(".text")
    t_off = ef.e_shoff + text_sh["idx"] * 64
    for label, field_off, fmt, val in [
        ("compressed_sec", 8, "<Q", text_sh["sh_flags"] | 0x800),
        ("max_sh_offset", 24, "<Q", 0xFFFFFFFFFFFFFFFF),
        ("max_sh_size", 32, "<Q", 0xFFFFFFFFFFFFFFFF),
        ("max_sh_align", 48, "<Q", 0x8000000000000000),
        ("nonpow2_align", 48, "<Q", 3),
        ("nobits_max_size", 4, "<I", 8),  # paired below
        ("sht_rel", 4, "<I", 9),
    ]:
        b = bytearray(ok_obj)
        struct.pack_into(fmt, b, t_off + field_off, val)
        if label == "nobits_max_size":
            struct.pack_into("<Q", b, t_off + 32, 0xFFFFFFFFFFFFFFFF)
        add_dir(f"shdr_{label}", bytes(b))

    # 4. Symbol table extremes (SHN_XINDEX without table, bad shndx, huge SHN_COMMON)
    sym_sh = ef.section_by_type(elf_audit.SHT_SYMTAB)
    for label, mut in [
        ("sym_xindex_missing", lambda b: struct.pack_into("<H", b, sym_sh["sh_offset"] + 24 + 6, 0xFFFF)),
        ("sym_shndx_oob", lambda b: struct.pack_into("<H", b, sym_sh["sh_offset"] + 24 + 6, 5000)),
        ("sym_common_huge", lambda b: struct.pack_into("<HQQ", b, sym_sh["sh_offset"] + 24 + 6, 0xFFF2, 0x1000, 0xFFFFFFFFFFFFFFFF)),
        ("sym_name_oob", lambda b: struct.pack_into("<I", b, sym_sh["sh_offset"] + 24 + 0, 0xFFFFFFFF)),
    ]:
        b = bytearray(ok_obj)
        mut(b)
        add_dir(label, bytes(b))

    # 5. Archive extremes (member longer than file, no index, BSD __.SYMDEF, truncated)
    add_dir("arc_trunc_hdr", b"!<arch>\n" + b"x" * 20)
    add_dir("arc_oversize_member", b"!<arch>\n" + b"/               0           0     0     0       999999999 `\nxxxx")
    add_dir("arc_no_index", b"!<arch>\n" + b"foo.o/          0           0     0     644     " + f"{len(ok_obj):<10}".encode() + b"`\n" + ok_obj)
    add_dir("arc_bsd_symdef", b"!<arch>\n" + b"__.SYMDEF       0           0     0     644     4         `\n\x00\x00\x00\x00")
    add_dir("arc_thin_missing", b"!<thin>\n" + b"/               0           0     0     0       4         `\n\x00\x00\x00\x00" +
            b"../escape.o/    0           0     0     644     10        `\n", extra_args=["--whole-archive"], code=2)

    # 6. Self-including implicit linker script
    self_scr = cdir / "self_inc.ld"
    self_scr.write_text(f"INPUT ( {self_scr} )\n")
    directed.append(("script_self_cycle", None, [str(self_scr)], 1))

    subprocess.run([CC, "-c", "-O1", "-fPIC", "-fcommon", "rich.c", "-o", "rich.o"], cwd=cdir, check=True)
    rich_obj = (cdir / "rich.o").read_bytes()
    (cdir / "twins.c").write_text(TWINS_OBJECT)
    subprocess.run([CC, "-c", "-g", "-O1", "-fPIC", "-ffunction-sections", "-fdata-sections", "-fexceptions", "-fstack-size-section",
                    "-fdebug-compilation-dir=.", "twins.c", "-o", "twins.o"], cwd=cdir, check=True)
    twins_obj = (cdir / "twins.o").read_bytes()
    (cdir / "names.txt").write_bytes(ORDERS[0])
    subprocess.run([CC, "-c", "-O1", "-fPIC", "-Wa,--crel,--allow-experimental-crel", "rich.c", "-o", "crel.o"], cwd=cdir, check=True)
    crel_obj = (cdir / "crel.o").read_bytes()
    (cdir / "code.s").write_text(CODE_OBJECT)
    subprocess.run([CC, "-c", "code.s", "-o", "code.o"], cwd=cdir, check=True)
    code_obj = (cdir / "code.o").read_bytes()
    (cdir / "lto-wrapper").write_text(WRAPPER)
    (cdir / "lto-wrapper").chmod(0o755)
    scripts = [RICH_SCRIPT.encode(), RICH_SCRIPT.encode() + b"INPUT(rich.o)\n"]

    # A program, and an object that uses names of it.
    subprocess.run([NPKLD, "-w", "--image-base=0x10000000", "-o", "program", "rich.o", "s.o"], cwd=cdir, check=True)
    (cdir / "user.s").write_text(".globl _start\n_start: call f\n call work\n mov $names, %eax\n ret\n"
                                 '.section .note.GNU-stack,"",@progbits\n')
    subprocess.run([CC, "-c", "user.s", "-o", "user.o"], cwd=cdir, check=True)

    seeds = [ok_obj, *packed_objs, *lines_objs, rich_obj, twins_obj, crel_obj, code_obj,
             *scripts, ok_arc, thin_arc, ok_so, b"INPUT ( nonexist.o )\n", b"GROUP ( AS_NEEDED ( bad ) )\n"]
    return directed, seeds, (cdir / "program").read_bytes()


def damaged(seeds: list, number: int) -> tuple:
    """The damaged input of this number, and the options that it's linked with."""
    rng = random.Random(0xA7250000 + number)
    base = bytearray(rng.choice(seeds))
    op = rng.randint(0, 6)
    if op == 0 and len(base) > 4:
        # Flip 1..4 random bytes
        for _ in range(rng.randint(1, 4)):
            pos = rng.randrange(len(base))
            base[pos] ^= (1 << rng.randrange(8))
    elif op == 1 and len(base) > 8:
        # Truncate at random point
        base = base[:rng.randrange(1, len(base))]
    elif op == 2 and len(base) > 16:
        # Overwrite a 2/4/8-byte field with 0xFF..FF or 0
        pos = rng.randrange(0, len(base) - 8)
        val = rng.choice([0, 0xFFFF, 0xFFFFFFFF, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFFFFFFFFFF])
        struct.pack_into("<Q", base, pos, val)
    elif op == 3:
        # Random garbage bytes with ELF or ar header prefix
        prefix = rng.choice([b"\x7fELF\x02\x01\x01\x00", b"!<arch>\n", b"!<thin>\n", b"GROUP ( ", b""])
        base = bytearray(prefix + rng.randbytes(rng.randint(0, 128)))
    elif op == 4 and len(base) > 8:
        # Zero out a slice
        lo = rng.randrange(len(base))
        hi = min(len(base), lo + rng.randint(1, 32))
        for p in range(lo, hi):
            base[p] = 0
    elif op == 5 and base[:4] == b"\x7fELF":
        # A few fields side by side get extreme values, in a section that may be a small one
        sections = [sh for sh in elf_audit.ElfFile(bytes(base), "").shdrs[1:] if sh["sh_type"] != 8 and sh["sh_size"] >= 4]
        chosen = rng.choice(sections)
        pos = chosen["sh_offset"] + rng.randrange(0, chosen["sh_size"] - 3, rng.choice((1, 4)))
        value = rng.choice((b"\xff\xff\xff\xff", b"\xff\xff\xff\x7f", b"\0\0\0\x80", b"\1\0\0\0")) * rng.randint(1, 5)
        base[pos:pos + len(value)] = value
    else:
        # Splice two seeds
        other = rng.choice(seeds)
        cut1 = rng.randrange(len(base) + 1)
        cut2 = rng.randrange(len(other) + 1)
        base = bytearray(base[:cut1] + other[cut2:])
    # -static doesn't look into shared libraries.
    options = ["-static"] if rng.random() < 0.5 else []
    options += ([[], [], [], *PACKED])[number % 5]
    if rng.random() < 0.25:
        options += rng.choice(RARE)
    if b"twin2" in base:
        options += FOLDING[number % 3] + ORDERING[number % 5]
    if b".gnu.lto_" in base and number % 9:
        options += COMPILES
    if number % 3 == 1 and not any(option in ("nosectionheader", "--oformat=binary") for option in options):
        options += ["--emit-relocs"]
    return bytes(base), options


def npkld(corpus: str, *args) -> subprocess.CompletedProcess:
    """Scripts find other files from the corpus. A file that gets too long is an error and not
    a signal, as in Python itself."""
    return subprocess.run([NPKLD, *map(str, args)], cwd=corpus, capture_output=True, timeout=10, restore_signals=False)


def bad_exit(r: subprocess.CompletedProcess, data: bytes) -> str:
    """What is wrong with how npkld ended, or "" if nothing is."""
    if r.returncode == 1:
        return "" if b"NPKLD-" in r.stderr else f"exit 1 without NPKLD- diag: {r.stderr[:120]!r}"
    names_files = data[:7] == THIN or data[:7] not in BINARIES or b".deplibs" in data
    unread = names_files and (b"NPKLD-CLI-004" in r.stderr or b"NPKLD-CLI-005" in r.stderr)
    if r.returncode == 0 or (r.returncode == 2 and (unread or b"NPKLD-OUT-001" in r.stderr)):
        return ""
    return f"BAD EXIT {r.returncode}: {r.stderr[:160]!r}"


def fields_overlap(data: bytes) -> bool:
    """Whether two relocations are for the same bytes, so that the second one spoils the first.
    A thread-local access may be rewritten from 4 bytes before its field to 12 behind it."""
    if data[:4] != b"\x7fELF":
        return False
    elf = elf_audit.ElfFile(data, "")
    for sh in elf.shdrs:
        if sh["sh_type"] not in elf_audit.RELOCATIONS:
            continue
        ranges = []
        if sh["sh_type"] == elf_audit.SHT_RELA:
            sh = dict(sh, sh_size=sh["sh_size"] // 24 * 24)
        for place, _, r_type, _ in elf_audit.relas(elf, sh):
            wide = r_type in (elf_audit.R_X86_64_TLSGD, elf_audit.R_X86_64_TLSLD)
            width = elf_audit.FIELDS.get(r_type, ("", 0))[1]
            ranges.append((place - 4 * wide, place + (8 if wide else width)))
        ranges.sort()
        if any(second[0] < first[1] for first, second in zip(ranges, ranges[1:])):
            return True
    return False


def verdict(r: subprocess.CompletedProcess, data: bytes, options: list, out_path: pathlib.Path) -> str:
    """What is wrong with how npkld took this input, or "" if nothing is."""
    why = bad_exit(r, data)
    if why or r.returncode != 0 or data[:7] not in BINARIES or any(option in UNLIKE for option in options):
        return why
    # An output with absurd sizes mustn't cost the machine its memory.
    limits = resource.getrlimit(resource.RLIMIT_AS)
    resource.setrlimit(resource.RLIMIT_AS, (AUDIT_MEMORY, limits[1]))
    try:
        dynamic = elf_audit.ElfFile(out_path.read_bytes(), "").section_by_name(".dynamic")
        rep = elf_audit.audit_elf(str(out_path), "DynamicExec" if dynamic else "StaticExec", options, [])
    except Exception as exc:
        return f"exit 0 unreadable ELF: {type(exc).__name__} {exc}"
    finally:
        resource.setrlimit(resource.RLIMIT_AS, limits)
    bad = [c for c in rep["checks"] if c["result"] == "Failed"]
    if b"NPKLD-EHF-003" in r.stderr:  # it says that .eh_frame was copied as it was
        bad = [c for c in bad if c["name"] != "UnwindTable"]
    # What a damaged input says wrongly of itself, the output says too: an address far outside, the distance to a
    # function where its unwind record promises the address, or two values for one place.
    own = ("is no address of the image", "as it is, and it moves")
    if bad and fields_overlap(data):
        bad = [c for c in bad if c["name"] != "KeptRelocations"]
        own += ("is moved twice",)
    for check in bad:
        check["findings"] = [finding for finding in check["findings"] if not finding.endswith(own)]
    bad = [c for c in bad if c["findings"]]
    return f"exit 0 failed audit: {bad}" if bad else ""


def verdict_on_join(corpus: str, data: bytes, packed: list, options: list, in_path: pathlib.Path, alone: int) -> str:
    """What is wrong with how -r takes this input, which ended with the exit code `alone` before."""
    joined = in_path.with_name("joined.o")
    r = npkld(corpus, "-r", "-u", "_start", *packed, "-o", joined, in_path)
    why = bad_exit(r, data)
    if why or r.returncode != 0 or data[:7] not in BINARIES:
        return why and f"-r: {why}"
    r = npkld(corpus, *options, "-o", in_path.with_name("from_joined"), joined)
    return "" if r.returncode == alone else f"exit {r.returncode} after -r, {alone} without: {r.stderr[:160]!r}"


def verdict_on_lib(corpus: str, data: bytes, options: list, in_path: pathlib.Path, out_path: pathlib.Path) -> str:
    """What is wrong with how npkld takes this input if it's only offered."""
    r = npkld(corpus, *options, "-u", "_start", "-o", out_path, "--start-lib", in_path, "--end-lib")
    why = verdict(r, data, options, out_path)
    return why and f"--start-lib: {why}"


def verdict_on_names(corpus: str, data: bytes, options: list, in_path: pathlib.Path, out_path: pathlib.Path) -> str:
    """What is wrong with how npkld takes the names of this program."""
    r = npkld(corpus, *options, "-o", out_path, "user.o", "--just-symbols", in_path)
    why = verdict(r, data, options, out_path)
    return why and f"--just-symbols: {why}"


def verdict_on_order(corpus: str, number: int, in_path: pathlib.Path, out_path: pathlib.Path) -> str:
    """What is wrong with how npkld takes a damaged file about the order of sections."""
    option = ("--symbol-ordering-file", "--call-graph-ordering-file", "--section-ordering-file")[number // 10 % 3]
    data, options = damaged(ORDERS, number)
    in_path.write_bytes(data)
    r = npkld(corpus, *options, "-w", "-o", out_path, f"{option}={in_path}", "twins.o")
    if r.returncode == 2 and b"NPKLD-CLI-" in r.stderr:  # a line that says nothing, or a file that isn't there
        return ""
    why = verdict(r, b"\x7fELF\x02\x01\x01", options, out_path)
    return why and f"{option}: {why}"


def run_worker(args_tuple):
    first, count, seeds, program, work_base, corpus = args_tuple
    limit = 256 << 20
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    wdir = pathlib.Path(work_base) / f"w_{first}"
    wdir.mkdir(parents=True, exist_ok=True)
    in_path = wdir / "fuzz_in"
    out_path = wdir / "fuzz_out"

    linked = 0
    failures = []
    for number in range(first, first + count):
        data, options = damaged(seeds, number)
        in_path.write_bytes(data)
        try:
            r = npkld(corpus, *options, "-o", out_path, in_path)
            why = verdict(r, data, options, out_path)
            if not why and number % 10 == 0:
                packed = ([[], *PACKED])[number // 10 % 3]
                why = verdict_on_join(corpus, data, packed, options, in_path, r.returncode)
            if not why and number % 10 == 5:
                why = verdict_on_lib(corpus, data, options, in_path, out_path)
            if not why and number % 10 == 3:
                data, options = damaged([program], number)
                in_path.write_bytes(data)
                why = verdict_on_names(corpus, data, options, in_path, out_path)
            if not why and number % 10 == 7:
                why = verdict_on_order(corpus, number, in_path, out_path)
                data = in_path.read_bytes() if why else data
            linked += r.returncode == 0
        except subprocess.TimeoutExpired:
            why = "TIMEOUT"
        if why:
            KEPT.mkdir(parents=True, exist_ok=True)
            (KEPT / str(number)).write_bytes(data)
            failures.append(f"number {number} {' '.join(options)}: {why}")
            if len(failures) >= 5:
                break
    return linked, failures


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--first", type=int, default=0, help="the number of the first damaged input")
    ap.add_argument("--count", type=int, default=100000)
    ap.add_argument("--workers", type=int, default=min(16, os.cpu_count() or 4))
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        cdir = td / "corpus"
        cdir.mkdir()
        wdir = td / "work"
        wdir.mkdir()

        directed, seeds, program = build_seed_corpus(cdir)

        # 1. Run every directed malformed case first!
        dir_pass = 0
        for name, data, extra, code in directed:
            if data is not None:
                p = cdir / f"dir_{name}"
                p.write_bytes(data)
                cmd = [NPKLD, "-static", "-o", str(wdir / f"out_{name}")] + extra + [str(p)]
            else:
                cmd = [NPKLD, "-static", "-o", str(wdir / f"out_{name}")] + extra
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if r.returncode != code or "NPKLD-" not in r.stderr:
                print(f"AT-25 DIRECTED FAIL [{name}]: rc={r.returncode} stderr={r.stderr!r}", file=sys.stderr)
                sys.exit(1)
            dir_pass += 1

        # 2. Run seeded fuzz mutations across workers!
        share = max(1, (args.count + args.workers - 1) // args.workers)
        stop = args.first + args.count
        tasks = [(n, min(share, stop - n), seeds, program, str(wdir), str(cdir)) for n in range(args.first, stop, share)]
        linked = 0
        all_fail = []
        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            for ok, fl in ex.map(run_worker, tasks):
                linked += ok
                all_fail.extend(fl)

        if all_fail:
            print(f"AT-25 FAIL: {len(all_fail)} or more of {args.count}, kept in {KEPT}; first 10:", file=sys.stderr)
            for item in all_fail[:10]:
                print(" ", item, file=sys.stderr)
            sys.exit(1)

        print(f"AT-25 pass: {dir_pass} directed + {args.count} seeded damaged inputs, from number {args.first} "
              f"({linked} linked all the same, 0 defects/signals/timeouts)")


if __name__ == "__main__":
    main()
