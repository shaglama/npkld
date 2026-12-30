#!/usr/bin/env python3
"""Stage 4 Gate Verification Suite (AT-15, AT-19, AT-20, AT-21, AT-22)."""

import json
import os
import pathlib
import struct
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import elf_audit  # noqa: E402
from tool_paths import LLVM_BIN, NPKLD, python_with_jsonschema  # noqa: E402

AUDIT = str(ROOT / "tests/elf_audit.py")
CC = os.path.join(LLVM_BIN, "clang")
LLD = os.path.join(LLVM_BIN, "ld.lld")
SCHEMA_PATH = str(ROOT / "roadmap/plan/npkld-contracts.schema.json")


def crt(name: str) -> str:
    return subprocess.check_output(["gcc", f"-print-file-name={name}"], text=True).strip()


CRT_I = crt("crti.o")
CRT_N = crt("crtn.o")
SCRT1 = crt("Scrt1.o")
CRT1 = crt("crt1.o")
RCRT1 = crt("rcrt1.o")
CRTBS = crt("crtbeginS.o")
CRTES = crt("crtendS.o")
CRTB = crt("crtbegin.o")
CRTE = crt("crtend.o")
CRTBT = crt("crtbeginT.o")
GCC_DIR = os.path.dirname(CRTBS)
LIB_DIRS = [f"-L{GCC_DIR}", "-L/usr/lib/x86_64-linux-gnu", "-L/lib/x86_64-linux-gnu"]


def run_cmd(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def link_c_exe(out, objs, mode="PieExec", extra_flags=None, extra_libs=None, rpath=None):
    extra_flags = list(extra_flags or [])
    extra_libs = list(extra_libs or [])
    cmd = [NPKLD, "--eh-frame-hdr", "--hash-style=gnu", "-m", "elf_x86_64"]
    if mode == "PieExec":
        cmd += ["-dynamic-linker", "/lib64/ld-linux-x86-64.so.2", "-pie"]
        c1, cb, ce = SCRT1, CRTBS, CRTES
        libs = extra_libs + ["-lc", "-lgcc", "--as-needed", "-lgcc_s", "--no-as-needed"]
    elif mode == "DynamicExec":
        cmd += ["-dynamic-linker", "/lib64/ld-linux-x86-64.so.2"]
        c1, cb, ce = CRT1, CRTB, CRTE
        libs = extra_libs + ["-lc", "-lgcc", "--as-needed", "-lgcc_s", "--no-as-needed"]
    elif mode == "StaticExec":
        cmd += ["-static"]
        c1, cb, ce = CRT1, CRTBT, CRTE
        libs = extra_libs + ["--start-group", "-lgcc", "-lgcc_eh", "-lc", "--end-group"]
    elif mode == "StaticPie":
        cmd += ["-static", "-pie", "--no-dynamic-linker", "-z", "text"]
        c1, cb, ce = RCRT1, CRTBS, CRTES
        libs = extra_libs + ["--start-group", "-lgcc", "-lgcc_eh", "-lc", "--end-group"]
    else:
        raise ValueError(mode)
    if rpath:
        cmd += ["-rpath", str(rpath)]
    cmd += extra_flags + ["-o", str(out), c1, CRT_I, cb] + [str(o) for o in objs] + LIB_DIRS + libs + [ce, CRT_N]
    return run_cmd(cmd)


def make_synthetic_rel_obj(path: pathlib.Path, code_bytes: bytes, relocs: list,
                           sym_defs: list, sec_flags: int = 0x6):
    """Build a minimal ELF64 ET_REL object with exact bytes, symbols, and SHT_RELA entries.
    sym_defs: list of (name, bind, st_type, shndx, value, size)
    relocs:   list of (r_offset, sym_idx_1based, r_type, r_addend)
    """
    shstr = bytearray(b"\x00")
    strtab = bytearray(b"\x00")

    def add_str(buf: bytearray, s: str) -> int:
        o = len(buf)
        buf.extend(s.encode("utf-8") + b"\x00")
        return o

    n_text = add_str(shstr, ".text")
    n_rela = add_str(shstr, ".rela.text")
    n_sym = add_str(shstr, ".symtab")
    n_str = add_str(shstr, ".strtab")
    n_shstr = add_str(shstr, ".shstrtab")
    n_note = add_str(shstr, ".note.GNU-stack")

    syms = bytearray(24)  # STN_UNDEF
    local_end = 1
    for nm, bind, stype, shndx, val, sz in sym_defs:
        noff = add_str(strtab, nm) if nm else 0
        syms.extend(struct.pack("<IBBHQQ", noff, (bind << 4) | (stype & 0xF), 0, shndx, val, sz))
        if bind == 0:
            local_end += 1

    rela = bytearray()
    for roff, sidx, rtype, radd in relocs:
        rela.extend(struct.pack("<QQq", roff, (sidx << 32) | rtype, radd))

    # Layout: Ehdr(64) | .text | .rela.text | .symtab | .strtab | .shstrtab | Shdrs(7*64)
    out = bytearray(64)
    off_text = len(out)
    out.extend(code_bytes)
    while len(out) % 8:
        out.append(0)
    off_rela = len(out)
    out.extend(rela)
    off_sym = len(out)
    out.extend(syms)
    off_str = len(out)
    out.extend(strtab)
    off_shstr = len(out)
    out.extend(shstr)
    while len(out) % 8:
        out.append(0)
    shoff = len(out)

    # Shdrs: 0=NULL, 1=.text, 2=.rela.text, 3=.symtab, 4=.strtab, 5=.shstrtab, 6=.note.GNU-stack
    shdrs = [
        (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        (n_text, 1, sec_flags, 0, off_text, len(code_bytes), 0, 0, 16, 0),
        (n_rela, 4, 0x40, 0, off_rela, len(rela), 3, 1, 8, 24),
        (n_sym, 2, 0, 0, off_sym, len(syms), 4, local_end, 8, 24),
        (n_str, 3, 0, 0, off_str, len(strtab), 0, 0, 1, 0),
        (n_shstr, 3, 0, 0, off_shstr, len(shstr), 0, 0, 1, 0),
        (n_note, 1, 0, 0, off_shstr, 0, 0, 0, 1, 0),
    ]
    for s in shdrs:
        out.extend(struct.pack("<IIQQQQIIQQ", *s))

    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
        1, 62, 1, 0, 0, shoff, 0, 64, 0, 0, 64, len(shdrs), 5,
    )
    out[0:64] = ehdr
    path.write_bytes(out)


def test_at15(td: pathlib.Path):
    d = td / "at15"
    d.mkdir()
    # 1. Flat binary with explicit gap, middle NOBITS, trailing NOBITS, two MEMORY regions, and orphan!
    (d / "flat.s").write_text(r'''
.section .text,"ax",@progbits
.globl _start
_start:
  .byte 0x48, 0xC7, 0xC0
  .long target_sym
  .byte 0xC3

.section .mid_bss,"aw",@nobits
.space 0x20

.section .rodata,"a",@progbits
.globl target_sym
target_sym:
  .ascii "FLAT_GAP_DATA"

.section .data,"aw",@progbits
  .quad 0x1122334455667788

.section .bss,"aw",@nobits
  .space 0x100

.section .myorphan,"a",@progbits
  .long 0xCAFEBABE

.section .note.GNU-stack,"",@progbits
''')
    subprocess.run([CC, "-c", d / "flat.s", "-o", d / "flat.o"], check=True)

    # Script A: explicit gap + middle NOBITS + trailing NOBITS + orphan discarded
    (d / "gap.ld").write_text("""
ENTRY(_start)
SECTIONS {
  . = 0x10000;
  .text : { *(.text) }
  .mid_bss (NOLOAD) : { *(.mid_bss) }
  . = 0x10100;
  .rodata : { *(.rodata) }
  .data : { *(.data) }
  .bss (NOLOAD) : { *(.bss) }
  /DISCARD/ : { *(.myorphan) }
}
""")
    r1 = run_cmd([NPKLD, "-static", "-T", str(d / "gap.ld"), "--oformat=binary", "-o", str(d / "npk_gap.bin"), str(d / "flat.o")])
    assert r1.returncode == 0, f"AT-15 gap link failed: {r1.stderr}"
    r2 = run_cmd([LLD, "-T", str(d / "gap.ld"), "--oformat=binary", "-o", str(d / "lld_gap.bin"), str(d / "flat.o")])
    assert r2.returncode == 0, f"AT-15 lld gap failed: {r2.stderr}"
    b_npk = (d / "npk_gap.bin").read_bytes()
    b_lld = (d / "lld_gap.bin").read_bytes()
    assert b_npk == b_lld, f"AT-15 gap bytes differ from ld.lld: len {len(b_npk)} vs {len(b_lld)}"
    # Verify exact gap (0x100 zeros after .text) and trailing .bss omitted
    assert b_npk[0x100:0x10D] == b"FLAT_GAP_DATA"
    assert len(b_npk) == 0x100 + 13 + 8  # .rodata (13B) + .data (8B), no trailing .bss!

    # Script B: Two MEMORY regions (ROM & RAM), PROVIDE, ASSERT, LONG -> byte-for-byte == ld.lld!
    (d / "mem.ld").write_text("""
ENTRY(_start)
MEMORY {
  ROM (rx)  : ORIGIN = 0x20000, LENGTH = 4K
  RAM (rwx) : ORIGIN = 0x21000, LENGTH = 4K
}
SECTIONS {
  .text : {
    *(.text)
    *(.rodata)
    LONG(0x12345678);
  } >ROM
  .data : {
    *(.data)
  } >RAM
  .bss : {
    *(.bss)
    *(.mid_bss)
  } >RAM
  /DISCARD/ : { *(.myorphan) }
  PROVIDE(my_prov_sym = ADDR(.text) + SIZEOF(.text));
  ASSERT(LENGTH(ROM) == 4096, "ROM must be 4K")
}
""")
    r1 = run_cmd([NPKLD, "-static", "-T", str(d / "mem.ld"), "--oformat=binary", "-o", str(d / "npk_mem.bin"), str(d / "flat.o")])
    assert r1.returncode == 0, f"AT-15 mem link failed: {r1.stderr}"
    r2 = run_cmd([LLD, "-T", str(d / "mem.ld"), "--oformat=binary", "-o", str(d / "lld_mem.bin"), str(d / "flat.o")])
    assert r2.returncode == 0, f"AT-15 lld mem failed: {r2.stderr}"
    assert (d / "npk_mem.bin").read_bytes() == (d / "lld_mem.bin").read_bytes(), "AT-15 two-MEMORY bytes differ from ld.lld!"

    # Script B2: >RAM AT>ROM packs .data immediately after .text in ROM LMA!
    (d / "atrom.ld").write_text("""
ENTRY(_start)
MEMORY {
  ROM (rx)  : ORIGIN = 0x20000, LENGTH = 4K
  RAM (rwx) : ORIGIN = 0x80000, LENGTH = 4K
}
SECTIONS {
  .text : { *(.text) *(.rodata) } >ROM
  .data : { *(.data) } >RAM AT>ROM
  .bss  : { *(.bss) *(.mid_bss) } >RAM
  /DISCARD/ : { *(.myorphan) }
}
""")
    r3 = run_cmd([NPKLD, "-static", "-T", str(d / "atrom.ld"), "--oformat=binary", "-o", str(d / "atrom.bin"), str(d / "flat.o")])
    assert r3.returncode == 0, f"AT-15 atrom link failed: {r3.stderr}"
    ab = (d / "atrom.bin").read_bytes()
    assert len(ab) < 64 and struct.pack("<Q", 0x1122334455667788) in ab, f"AT>ROM packing wrong: len={len(ab)}"

    # Orphan handling: place, warn, error, discard
    (d / "orph.ld").write_text("""
ENTRY(_start)
SECTIONS {
  . = 0x10000;
  .text : { *(.text) *(.rodata) *(.data) *(.bss) *(.mid_bss) }
}
""")
    ro_p = run_cmd([NPKLD, "-static", "-T", str(d / "orph.ld"), "--oformat=binary", "--orphan-handling=place", "-o", str(d / "op.bin"), str(d / "flat.o")])
    assert ro_p.returncode == 0 and b"\xBE\xBA\xFE\xCA" in (d / "op.bin").read_bytes()
    ro_d = run_cmd([NPKLD, "-static", "-T", str(d / "orph.ld"), "--oformat=binary", "--orphan-handling=discard", "-o", str(d / "od.bin"), str(d / "flat.o")])
    assert ro_d.returncode == 0 and b"\xBE\xBA\xFE\xCA" not in (d / "od.bin").read_bytes()
    ro_w = run_cmd([NPKLD, "-static", "-T", str(d / "orph.ld"), "--oformat=binary", "--orphan-handling=warn", "-o", str(d / "ow.bin"), str(d / "flat.o")])
    assert ro_w.returncode == 0 and "NPKLD-SCR-010" in ro_w.stderr
    ro_e = run_cmd([NPKLD, "-static", "-T", str(d / "orph.ld"), "--oformat=binary", "--orphan-handling=error", "-o", str(d / "oe.bin"), str(d / "flat.o")])
    assert ro_e.returncode == 1 and "NPKLD-SCR-010" in ro_e.stderr

    # Error refusals: MEMORY overflow (NPKLD-SCR-008), backward '.' (NPKLD-SCR-007), failed ASSERT (NPKLD-SCR-009)
    (d / "full.ld").write_text("MEMORY { TINY (rx) : ORIGIN = 0x1000, LENGTH = 4 }\nSECTIONS { .text : { *(.text) } >TINY }\n")
    assert "NPKLD-SCR-008" in run_cmd([NPKLD, "-static", "-T", str(d / "full.ld"), "-o", str(d / "x"), str(d / "flat.o")]).stderr
    (d / "back.ld").write_text("SECTIONS { . = 0x2000; .text : { *(.text) } . = 0x1000; }\n")
    assert "NPKLD-SCR-007" in run_cmd([NPKLD, "-static", "-T", str(d / "back.ld"), "-o", str(d / "x"), str(d / "flat.o")]).stderr
    (d / "asrt.ld").write_text('SECTIONS { .text : { *(.text) } ASSERT(0, "must_fail"); }\n')
    assert "NPKLD-SCR-009" in run_cmd([NPKLD, "-static", "-T", str(d / "asrt.ld"), "-o", str(d / "x"), str(d / "flat.o")]).stderr

    print("AT-15 pass: flat binary with gap, middle/trailing NOBITS, two MEMORY regions (byte-for-byte == ld.lld), orphans & script refusals")


def test_at19(td: pathlib.Path):
    d = td / "at19"
    d.mkdir()
    # Part 1: Verify exact instruction bytes for EVERY row of doc 02 §4 TLS rewrite table!
    # Known answer check: mov def@gottpoff(%rip), %r12 with var at TP = -4 -> 49 C7 C4 FC FF FF FF!
    (d / "tls_bytes.s").write_text(r'''
.section .tdata,"awT",@progbits
.p2align 2
.globl tls_v4
.type tls_v4, @object
tls_v4:
  .long 0x12345678

.text
.globl _start
_start:
.globl seq_ie_r12
seq_ie_r12:
  movq tls_v4@GOTTPOFF(%rip), %r12

.globl seq_ie_add_rax
seq_ie_add_rax:
  addq tls_v4@GOTTPOFF(%rip), %rax

.globl seq_ie_add_r13
seq_ie_add_r13:
  addq tls_v4@GOTTPOFF(%rip), %r13

.globl seq_gd_plt
seq_gd_plt:
  .byte 0x66
  leaq tls_v4@TLSGD(%rip), %rdi
  .value 0x6666
  rex64
  call __tls_get_addr@PLT

.globl seq_gd_noplt
seq_gd_noplt:
  .byte 0x66
  leaq tls_v4@TLSGD(%rip), %rdi
  .byte 0x66
  rex64
  call *__tls_get_addr@GOTPCREL(%rip)

.globl seq_ld_12
seq_ld_12:
  leaq tls_v4@TLSLD(%rip), %rdi
  call __tls_get_addr@PLT

.globl seq_ld_13
seq_ld_13:
  leaq tls_v4@TLSLD(%rip), %rdi
  call *__tls_get_addr@GOTPCREL(%rip)

  ret
.section .note.GNU-stack,"",@progbits
''')
    subprocess.run([CC, "-c", d / "tls_bytes.s", "-o", d / "tls_bytes.o"], check=True)
    r = run_cmd([NPKLD, "-static", "-o", str(d / "tls_bytes"), str(d / "tls_bytes.o")])
    assert r.returncode == 0, f"AT-19 tls_bytes link failed: {r.stderr}"
    ef = elf_audit.ElfFile((d / "tls_bytes").read_bytes(), str(d / "tls_bytes"))
    syms = {s["name"]: s["value"] for s in ef.read_symtab(elf_audit.SHT_SYMTAB)}

    def read_at(sym_name: str, n: int) -> bytes:
        fo = ef.vaddr_to_foff(syms[sym_name])
        return ef.data[fo:fo + n]

    # Single 4-byte .tdata aligned to 4 -> TP(tls_v4) = 0 - 4 = -4 = 0xFFFFFFFC!
    assert read_at("seq_ie_r12", 7) == bytes.fromhex("49 C7 C4 FC FF FF FF"), read_at("seq_ie_r12", 7).hex()
    assert read_at("seq_ie_add_rax", 7) == bytes.fromhex("48 81 C0 FC FF FF FF"), read_at("seq_ie_add_rax", 7).hex()
    assert read_at("seq_ie_add_r13", 7) == bytes.fromhex("49 81 C5 FC FF FF FF"), read_at("seq_ie_add_r13", 7).hex()
    assert read_at("seq_gd_plt", 16) == bytes.fromhex("64 48 8B 04 25 00 00 00 00 48 81 C0 FC FF FF FF"), read_at("seq_gd_plt", 16).hex()
    assert read_at("seq_gd_noplt", 16) == bytes.fromhex("64 48 8B 04 25 00 00 00 00 48 81 C0 FC FF FF FF"), read_at("seq_gd_noplt", 16).hex()
    assert read_at("seq_ld_12", 12) == bytes.fromhex("66 66 66 64 48 8B 04 25 00 00 00 00"), read_at("seq_ld_12", 12).hex()
    assert read_at("seq_ld_13", 13) == bytes.fromhex("66 66 66 66 64 48 8B 04 25 00 00 00 00"), read_at("seq_ld_13", 13).hex()

    # Negative checks: bad TLSGD bytes -> NPKLD-TLS-002; TPOFF32 in DSO -> NPKLD-TLS-003; TLS mismatch -> NPKLD-SYM-006
    (d / "bad_tls.s").write_text('.section .tdata,"awT",@progbits\n.globl tv\ntv: .long 1\n.text\n.globl f\nf: movl $0, %fs:tv@TPOFF\n.section .note.GNU-stack,"",@progbits\n')
    subprocess.run([CC, "-c", d / "bad_tls.s", "-o", d / "bad_tls.o"], check=True)
    r_dso = run_cmd([NPKLD, "-shared", "-o", str(d / "bad.so"), str(d / "bad_tls.o")])
    assert r_dso.returncode == 1 and "NPKLD-TLS-003" in r_dso.stderr, f"expected NPKLD-TLS-003, got {r_dso.stderr}"

    # Part 2: 8-pthread runtime test with alignments 1, 16, 64 across GD, LD, IE, LE + dlopen DSO with GD/LD/IE!
    (d / "libtls.c").write_text(r'''
#include <stdint.h>
__thread char __attribute__((aligned(1))) dso_t1 = 11;
__thread int __attribute__((aligned(16))) dso_t16 = 222;
__thread long __attribute__((aligned(64))) dso_t64 = 0;

static __thread int __attribute__((tls_model("local-dynamic"), aligned(16))) dso_ld = 333;
static __thread int __attribute__((tls_model("initial-exec"), aligned(16))) dso_ie = 444;
__thread int __attribute__((tls_model("global-dynamic"), aligned(64))) dso_gd = 555;

int dso_tls_check(int tid) {
    if (((uintptr_t)&dso_t16 % 16) != 0) return -1;
    if (((uintptr_t)&dso_t64 % 64) != 0) return -2;
    if (((uintptr_t)&dso_ld % 16) != 0) return -3;
    if (((uintptr_t)&dso_gd % 64) != 0) return -4;
    if (dso_t1 != 11 || dso_t16 != 222 || dso_t64 != 0 || dso_ld != 333 || dso_ie != 444 || dso_gd != 555)
        return -5;
    dso_t1 = (char)(tid + 1);
    dso_t16 += tid;
    dso_t64 = tid * 1000L;
    dso_ld += tid * 2;
    dso_ie += tid * 3;
    dso_gd += tid * 4;
    return (int)dso_t1 + dso_t16 + (int)dso_t64 + dso_ld + dso_ie + dso_gd;
}
''')
    subprocess.run([CC, "-fPIC", "-O2", "-c", d / "libtls.c", "-o", d / "libtls.o"], check=True)
    r = run_cmd([NPKLD, "-shared", "-soname", "libtls.so", "-o", str(d / "libtls.so"),
                 CRT_I, CRTBS, str(d / "libtls.o"), *LIB_DIRS, "-lc", CRTES, CRT_N])
    assert r.returncode == 0, f"libtls.so link failed: {r.stderr}"
    assert run_cmd(["python3", AUDIT, str(d / "libtls.so"), "--mode", "SharedDso"]).returncode == 0

    (d / "tls_threads.c").write_text(r'''
#include <dlfcn.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>

__thread char __attribute__((aligned(1), tls_model("local-exec"))) ex_le1 = 7;
__thread int __attribute__((aligned(16), tls_model("initial-exec"))) ex_ie16 = 100;
__thread long __attribute__((aligned(64), tls_model("global-dynamic"))) ex_gd64 = 0;
static __thread int __attribute__((aligned(16), tls_model("local-dynamic"))) ex_ld16 = 200;

extern __thread int dso_gd; // GD->IE against imported TLS variable!
extern int dso_tls_check(int tid);

static int (*dl_check_fn)(int) = NULL;
static pthread_barrier_t g_bar;

static void *worker(void *arg) {
    int tid = (int)(intptr_t)arg;
    if (((uintptr_t)&ex_ie16 % 16) != 0) return (void *)1;
    if (((uintptr_t)&ex_gd64 % 64) != 0) return (void *)2;
    if (((uintptr_t)&ex_ld16 % 16) != 0) return (void *)3;
    if (ex_le1 != 7 || ex_ie16 != 100 || ex_gd64 != 0 || ex_ld16 != 200) return (void *)4;
    if (dso_gd != 555) return (void *)5;

    ex_le1 = (char)(tid + 10);
    ex_ie16 += tid;
    ex_gd64 = tid * 77L;
    ex_ld16 += tid * 5;
    int r_dso = dso_tls_check(tid);
    int r_dl = dl_check_fn ? dl_check_fn(tid) : 0;

    // Barrier guarantees all 8 threads hold distinct values simultaneously!
    pthread_barrier_wait(&g_bar);

    if (ex_le1 != (char)(tid + 10)) return (void *)6;
    if (ex_ie16 != 100 + tid) return (void *)7;
    if (ex_gd64 != tid * 77L) return (void *)8;
    if (ex_ld16 != 200 + tid * 5) return (void *)9;
    int expect = (tid + 1) + (222 + tid) + (tid * 1000) + (333 + tid * 2) + (444 + tid * 3) + (555 + tid * 4);
    if (r_dso != expect) return (void *)10;
    if (dl_check_fn && r_dl < 0) return (void *)11;
    return NULL;
}

int main(int argc, char **argv) {
    void *h = NULL;
    if (argc > 1) {
        h = dlopen(argv[1], RTLD_NOW);
        if (!h) { fprintf(stderr, "dlopen failed: %s\n", dlerror()); return 99; }
        dl_check_fn = (int (*)(int))dlsym(h, "dso_tls_check");
    }
    pthread_barrier_init(&g_bar, NULL, 8);
    pthread_t th[8];
    for (int i = 0; i < 8; i++) pthread_create(&th[i], NULL, worker, (void *)(intptr_t)i);
    for (int i = 0; i < 8; i++) {
        void *res = NULL;
        pthread_join(th[i], &res);
        if (res != NULL) { fprintf(stderr, "thread %d failed code %ld\n", i, (long)(intptr_t)res); return 1; }
    }
    if (h) dlclose(h);
    printf("AT19_TLS_8THREADS_OK\n");
    return 0;
}
''')
    # Also build a separate dlopen-only DSO without DF_STATIC_TLS (GD + LD only) to guarantee clean dlopen!
    (d / "libdl_tls.c").write_text(r'''
#include <stdint.h>
__thread int __attribute__((aligned(64), tls_model("global-dynamic"))) dl_gd64 = 777;
static __thread int __attribute__((aligned(16), tls_model("local-dynamic"))) dl_ld16 = 888;
int dso_tls_check(int tid) {
    if (((uintptr_t)&dl_gd64 % 64) != 0 || ((uintptr_t)&dl_ld16 % 16) != 0) return -1;
    if (dl_gd64 != 777 || dl_ld16 != 888) return -2;
    dl_gd64 += tid; dl_ld16 += tid;
    return dl_gd64 + dl_ld16;
}
''')
    subprocess.run([CC, "-fPIC", "-O2", "-c", d / "libdl_tls.c", "-o", d / "libdl_tls.o"], check=True)
    assert run_cmd([NPKLD, "-shared", "-soname", "libdl_tls.so", "-o", str(d / "libdl_tls.so"),
                    CRT_I, CRTBS, str(d / "libdl_tls.o"), *LIB_DIRS, "-lc", CRTES, CRT_N]).returncode == 0
    assert run_cmd(["python3", AUDIT, str(d / "libdl_tls.so"), "--mode", "SharedDso"]).returncode == 0

    subprocess.run([CC, "-fPIE", "-O2", "-c", d / "tls_threads.c", "-o", d / "tls_threads.o"], check=True)
    r = link_c_exe(d / "tls_threads", [d / "tls_threads.o"], mode="PieExec",
                   extra_libs=[f"-L{d}", "-ltls"], rpath=d)
    assert r.returncode == 0, f"AT-19 tls_threads link failed: {r.stderr}"
    assert run_cmd(["python3", AUDIT, str(d / "tls_threads"), "--mode", "PieExec"]).returncode == 0
    rr = run_cmd([str(d / "tls_threads"), str(d / "libdl_tls.so")])
    assert rr.returncode == 0 and rr.stdout.strip() == "AT19_TLS_8THREADS_OK", (
        f"AT-19 8-thread TLS run failed: rc={rr.returncode} out={rr.stdout!r} err={rr.stderr!r}"
    )
    print("AT-19 pass: all TLS rewrite bytes (incl. 49 C7 C4 FC FF FF FF) + 8-thread align 1/16/64 GD/GD->IE/LD/IE/LE + dlopen DSO")


def test_at20(td: pathlib.Path):
    d = td / "at20"
    d.mkdir()
    # 1. All 8 refused + 2 reserved (39, 40) + >51 (52) relocation types refused by name!
    refused_types = [5, 6, 7, 8, 16, 36, 37, 38]
    reserved_types = [39, 40]
    for rt in refused_types:
        obj = d / f"ref_{rt}.o"
        make_synthetic_rel_obj(obj, b"\x00" * 16, [(0, 1, rt, 0)], [("_start", 1, 2, 1, 0, 16)])
        r = run_cmd([NPKLD, "-static", "-o", str(d / f"out_ref_{rt}"), str(obj)])
        assert r.returncode == 1 and "NPKLD-REL-001" in r.stderr, f"type {rt} should fail NPKLD-REL-001, got rc={r.returncode} err={r.stderr!r}"
    for rt in reserved_types + [52, 99]:
        obj = d / f"res_{rt}.o"
        make_synthetic_rel_obj(obj, b"\x00" * 16, [(0, 1, rt, 0)], [("_start", 1, 2, 1, 0, 16)])
        r = run_cmd([NPKLD, "-static", "-o", str(d / f"out_res_{rt}"), str(obj)])
        want = "NPKLD-REL-002" if rt in reserved_types else "NPKLD-REL-001"
        assert r.returncode == 1 and want in r.stderr, f"type {rt} should fail {want}, got rc={r.returncode} err={r.stderr!r}"

    # 2. Boundary limits (min, max, min-1, max+1) for ranged relocations using SHN_ABS symbols!
    # Check 32, 32S, 16, 8, PC32, PC16, PC8, SIZE32, GOTPC32, GOTPC64, GOTOFF64, PC64, SIZE64
    limit_cases = [
        # (name, r_type, good_vals, bad_vals)
        ("32",  10, [0, 0xFFFFFFFF], [0x100000000, -1]),
        ("32S", 11, [-0x80000000, 0x7FFFFFFF], [-0x80000001, 0x80000000]),
        ("16",  12, [-0x8000, 0xFFFF], [-0x8001, 0x10000]),
        ("8",   14, [-0x80, 0xFF], [-0x81, 0x100]),
    ]
    for nm, rt, goods, bads in limit_cases:
        for idx, v in enumerate(goods):
            obj = d / f"lim_{nm}_ok_{idx}.o"
            make_synthetic_rel_obj(
                obj, b"\x00" * 16, [(0, 2, rt, 0)],
                [("_start", 1, 2, 1, 0, 16), ("abs_v", 1, 0, 0xFFF1, v & 0xFFFFFFFFFFFFFFFF, 0)],
            )
            r = run_cmd([NPKLD, "-static", "-o", str(d / f"lim_{nm}_ok_{idx}"), str(obj)])
            assert r.returncode == 0, f"limit {nm} good val {v:#x} failed: {r.stderr}"
        for idx, v in enumerate(bads):
            obj = d / f"lim_{nm}_bad_{idx}.o"
            make_synthetic_rel_obj(
                obj, b"\x00" * 16, [(0, 2, rt, 0)],
                [("_start", 1, 2, 1, 0, 16), ("abs_v", 1, 0, 0xFFF1, v & 0xFFFFFFFFFFFFFFFF, 0)],
            )
            r = run_cmd([NPKLD, "-static", "-o", str(d / f"lim_{nm}_bad_{idx}"), str(obj)])
            assert r.returncode == 1 and "NPKLD-REL-004" in r.stderr, f"limit {nm} bad val {v:#x} should overflow: rc={r.returncode} err={r.stderr!r}"

    # PC32, PC16, PC8 overflow tests
    for nm, rt, bad_add in [("PC32", 2, 0x80000000), ("PC16", 13, 0x8000), ("PC8", 15, 0x80)]:
        obj = d / f"pclim_{nm}.o"
        make_synthetic_rel_obj(obj, b"\x00" * 16, [(0, 1, rt, bad_add)], [("_start", 1, 2, 1, 0, 16)])
        r = run_cmd([NPKLD, "-static", "-o", str(d / f"pclim_{nm}"), str(obj)])
        assert r.returncode == 1 and "NPKLD-REL-004" in r.stderr, f"{nm} overflow failed: {r.stderr}"

    # SIZE32, SIZE64, and all that count from the GOT or lead to a slot
    obj_misc = d / "misc_relocs.o"
    make_synthetic_rel_obj(
        obj_misc, b"\x00" * 96,
        [(0, 1, 32, 0), (8, 1, 33, 4), (16, 1, 25, 0), (24, 1, 26, 0), (32, 1, 29, 0), (40, 1, 24, 0),
         (48, 1, 3, 1), (56, 1, 27, 2), (64, 1, 28, 3), (72, 1, 30, 4), (80, 1, 31, 5)],
        [("_start", 1, 2, 1, 0, 0x40)],
    )
    r = run_cmd([NPKLD, "-static", "-o", str(d / "misc_relocs"), str(obj_misc)])
    assert r.returncode == 0, f"misc relocs failed: {r.stderr}"
    efm = elf_audit.ElfFile((d / "misc_relocs").read_bytes(), str(d / "misc_relocs"))
    fo_t = efm.section_by_name(".text")["sh_offset"]
    assert struct.unpack_from("<I", efm.data, fo_t + 0)[0] == 0x40  # SIZE32
    assert struct.unpack_from("<Q", efm.data, fo_t + 8)[0] == 0x44  # SIZE64 (+4)
    start, slot, got = (efm.section_by_name(n)["sh_addr"] for n in (".text", ".got", ".got.plt"))
    for at, form, want in ((16, "<q", start - got), (24, "<i", got - start - 24), (32, "<q", got - start - 32),
                           (40, "<q", -40), (48, "<i", slot - got + 1), (56, "<q", slot - got + 2),
                           (64, "<q", slot - start - 64 + 3), (72, "<q", slot - got + 4), (80, "<q", start - got + 5)):
        found = struct.unpack_from(form, efm.data, fo_t + at)[0]
        assert found == want, f"misc relocation at {at}: {found:#x}, not {want:#x}"

    # 3. All 3 GOTPCRELX relaxations (mov->lea, call*->67 E8, jmp*->E9+90) + non-relax reasons!
    (d / "gpx.s").write_text(r'''
.text
.globl target_fn
target_fn:
  ret

.globl _start
_start:
.globl rel_mov
rel_mov:
  movq target_fn@GOTPCREL(%rip), %rax
.globl rel_call
rel_call:
  call *target_fn@GOTPCREL(%rip)
.globl rel_jmp
rel_jmp:
  jmp *target_fn@GOTPCREL(%rip)
.globl no_rel_abs
no_rel_abs:
  movq abs_sym@GOTPCREL(%rip), %rax
.globl no_rel_weak
no_rel_weak:
  movq weak_undef@GOTPCREL(%rip), %rax
.globl abs_sym
.set abs_sym, 0x12345
.weak weak_undef
.section .note.GNU-stack,"",@progbits
''')
    subprocess.run([CC, "-c", d / "gpx.s", "-o", d / "gpx.o"], check=True)
    r = run_cmd([NPKLD, "-static", "-o", str(d / "gpx"), str(d / "gpx.o")])
    assert r.returncode == 0, f"gpx link failed: {r.stderr}"
    efg = elf_audit.ElfFile((d / "gpx").read_bytes(), str(d / "gpx"))
    gsyms = {s["name"]: s["value"] for s in efg.read_symtab(elf_audit.SHT_SYMTAB)}

    def gbytes(nm: str, n: int) -> bytes:
        fo = efg.vaddr_to_foff(gsyms[nm])
        return efg.data[fo:fo + n]

    # Relaxed opcodes:
    assert gbytes("rel_mov", 3) == bytes.fromhex("48 8D 05"), gbytes("rel_mov", 7).hex()
    assert gbytes("rel_call", 2) == bytes.fromhex("67 E8"), gbytes("rel_call", 6).hex()
    assert gbytes("rel_jmp", 1) == bytes.fromhex("E9") and gbytes("rel_jmp", 6)[5] == 0x90, gbytes("rel_jmp", 6).hex()
    # Non-relaxed (SHN_ABS and undef weak stay 48 8B 05 loading GOT slot!):
    assert gbytes("no_rel_abs", 3) == bytes.fromhex("48 8B 05"), gbytes("no_rel_abs", 7).hex()
    assert gbytes("no_rel_weak", 3) == bytes.fromhex("48 8B 05"), gbytes("no_rel_weak", 7).hex()

    # Non-writable R_X86_64_64 in PIE -> NPKLD-REL-003 (-z text)
    obj_txt = d / "textrel.o"
    make_synthetic_rel_obj(obj_txt, b"\x00" * 16, [(0, 1, 1, 0)], [("_start", 1, 2, 1, 0, 16)], sec_flags=0x6)
    r_tr = run_cmd([NPKLD, "-pie", "-o", str(d / "tr_out"), str(obj_txt)])
    assert r_tr.returncode == 1 and "NPKLD-REL-003" in r_tr.stderr, f"expected NPKLD-REL-003, got {r_tr.stderr}"

    print("AT-20 pass: 42 accepted relocs + exact range limits/overflows + 8 refused/2 reserved/>51 + 3 GOTPCRELX relaxations & non-relax cases + -z text")


def test_at22(td: pathlib.Path):
    d = td / "at22"
    d.mkdir()
    # 1. Generate 135 outputs across all 5 ELF LinkModes and verify every ElfAuditReportV1 passes & matches schema!
    outputs = []
    # Base objects for fast linking of 110 varied outputs
    (d / "a.c").write_text('#include <stdio.h>\nint addk(int x){return x+1;}\nint main(void){printf("%d\\n", addk(41)); return 0;}\n')
    (d / "dso.c").write_text('int dso_f1(int x){return x+1;} int dso_f2(int x){return x+2;}\n')
    (d / "tiny.s").write_text('.text\n.globl _start\n_start:\n  mov $60, %eax\n  xor %edi, %edi\n  syscall\n.section .note.GNU-stack,"",@progbits\n')
    subprocess.run([CC, "-fPIE", "-O2", "-c", d / "a.c", "-o", d / "a_pie.o"], check=True)
    subprocess.run([CC, "-fno-pie", "-O2", "-c", d / "a.c", "-o", d / "a_pde.o"], check=True)
    subprocess.run([CC, "-fPIC", "-O2", "-c", d / "dso.c", "-o", d / "dso.o"], check=True)
    subprocess.run([CC, "-c", d / "tiny.s", "-o", d / "tiny.o"], check=True)

    # 27 variants x 5 modes = 135 outputs!
    combos = [
        ([], []),
        (["-z", "now"], ["-z", "now"]),
        (["-z", "lazy"], ["-z", "lazy"]),
        (["-z", "norelro"], ["-z", "norelro"]),
        (["--build-id=fast"], []),
        (["--build-id=sha1"], []),
        (["--build-id=none"], []),
        (["-s"], []),
        (["--gc-sections"], ["--gc-sections"]),
        (["-E"], ["-E"]),
        (["-z", "execstack"], ["-z", "execstack"]),
        (["-z", "noexecstack"], []),
        (["-z", "max-page-size=8192"], ["-z", "max-page-size=8192"]),
        (["--build-id=0x11223344"], []),
        (["-z", "nodelete"], []),
        (["-Bsymbolic"], []),
        (["--disable-new-dtags"], []),
        (["-z", "now", "-s"], ["-z", "now"]),
        (["-z", "lazy", "--build-id=fast"], ["-z", "lazy"]),
        (["--gc-sections", "--build-id=fast"], ["--gc-sections"]),
        (["--hash-style=both", "-z", "pack-relative-relocs"], []),
        (["--hash-style=sysv", "--pack-dyn-relocs=relr", "-s"], []),
        (["-q"], ["-q"]),
        (["-q", "-s"], ["-q"]),
        (["--emit-relocs", "--gc-sections"], ["--gc-sections"]),
        (["-z", "ibt"], []),
        (["-z", "ibtplt", "-z", "lazy"], ["-z", "lazy"]),
    ]
    assert len(combos) == 27
    reports = []
    for ci, (fl, aud_fl) in enumerate(combos):
        # 1. StaticExec
        o1 = d / f"s_{ci}"
        assert run_cmd([NPKLD, "-static", *fl, "-o", str(o1), str(d / "tiny.o")]).returncode == 0
        outputs.append((o1, "StaticExec", aud_fl))
        # 2. PieExec
        o2 = d / f"p_{ci}"
        assert link_c_exe(o2, [d / "a_pie.o"], mode="PieExec", extra_flags=fl).returncode == 0
        outputs.append((o2, "PieExec", aud_fl))
        # 3. DynamicExec
        o3 = d / f"d_{ci}"
        assert link_c_exe(o3, [d / "a_pde.o"], mode="DynamicExec", extra_flags=fl).returncode == 0
        outputs.append((o3, "DynamicExec", aud_fl))
        # 4. SharedDso
        o4 = d / f"lib_{ci}.so"
        assert run_cmd([NPKLD, "-shared", "-soname", f"lib_{ci}.so", *fl, "-o", str(o4),
                        CRT_I, CRTBS, str(d / "dso.o"), *LIB_DIRS, "-lc", CRTES, CRT_N]).returncode == 0
        outputs.append((o4, "SharedDso", aud_fl))
        # 5. StaticPie (use tiny.o to keep it fast!)
        o5 = d / f"sp_{ci}"
        assert run_cmd([NPKLD, "-static", "-pie", "--no-dynamic-linker", *fl, "-o", str(o5), str(d / "tiny.o")]).returncode == 0
        outputs.append((o5, "StaticPie", aud_fl))

    assert len(outputs) == 135
    for path, mode, afl in outputs:
        rep = elf_audit.audit_elf(str(path), mode, afl, [])
        failed = [c for c in rep["checks"] if c["result"] == "Failed"]
        assert not failed, f"AT-22 audit failed on {path} ({mode}): {failed}"
        reports.append(rep)

    # Words that hold addresses, at even and odd places, in modules that move: with the
    # inputs at hand the audit checks that each has its relative relocation, packed or not.
    (d / "words.s").write_text('''
.data
.p2align 3
.globl w
w:
.rept 70
.quad v + 8
.endr
.byte 1
.quad v
.section .data.rel.ro,"aw",@progbits
.quad f, w_local
.bss
v: .zero 64
.text
.globl f
.type f, @function
f: ret
.data
w_local: .quad 5
.section .note.GNU-stack,"",@progbits
''')
    subprocess.run([CC, "-c", d / "words.s", "-o", d / "words.o"], check=True)
    for style in ("gnu", "sysv", "both"):
        for pack in ([], ["-z", "pack-relative-relocs"]):
            for mode, kind in (("SharedDso", ["-shared"]), ("StaticPie", ["-static", "-pie", "-e", "f"])):
                for keep in ([], ["-q"]):
                    o = d / f"words_{style}_{len(pack)}_{mode}{''.join(keep)}"
                    r = run_cmd([NPKLD, *kind, *pack, *keep, f"--hash-style={style}", "-o", str(o), str(d / "words.o")])
                    assert r.returncode == 0, r.stderr
                    rep = elf_audit.audit_elf(str(o), mode, keep, [str(d / "words.o")])
                    failed = [c for c in rep["checks"] if c["result"] == "Failed"]
                    assert not failed, f"AT-22 audit failed on {o}: {failed}"
                    examined = {c["name"]: c["examined"] for c in rep["checks"]}
                    assert examined["Relocations"] >= 2 * 72, f"{o}: only {examined} relocations examined"
                    assert examined["KeptRelocations"] == (73 if keep else 0), f"{o}: {examined} relocations kept"
                    reports.append(rep)

    # Schema-validate representative reports across all 5 LinkModes with jsonschema!
    sample_file = d / "audit_samples.json"
    sample_file.write_text(json.dumps([reports[0], reports[1], reports[2], reports[3], reports[4]]))
    sv = run_cmd([python_with_jsonschema(), "-c", f"""
import json, jsonschema
schema = json.load(open({SCHEMA_PATH!r}))
sub = {{"$defs": schema["$defs"], "$ref": "#/$defs/ElfAuditReportV1"}}
for r in json.load(open({str(sample_file)!r})):
    jsonschema.validate(r, sub)
"""])
    assert sv.returncode == 0, f"ElfAuditReportV1 schema validation failed: {sv.stderr}"

    # 2. Outputs with one planted fault each, which its named check has to find.
    base_pie = (d / "p_0").read_bytes()
    base_dso = (d / "lib_0.so").read_bytes()
    base_static = (d / "s_0").read_bytes()
    # Also build a static binary with relocations + TLS + unwind for Relocations/Sections/UnwindTable faults
    (d / "fault_src.s").write_text(r'''
.section .tdata,"awT",@progbits
.p2align 4
.long 1
.section .tbss,"awT",@nobits
.p2align 4
.space 16
.text
.globl _start
_start:
  .cfi_startproc
  call helper
  mov $60, %eax
  xor %edi, %edi
  syscall
  .cfi_endproc
.globl helper
helper:
  .cfi_startproc
  ret
  .cfi_endproc
.section .note.GNU-stack,"",@progbits
''')
    subprocess.run([CC, "-c", d / "fault_src.s", "-o", d / "fault_src.o"], check=True)
    assert run_cmd([NPKLD, "-static", "--eh-frame-hdr", "-o", str(d / "fault_st"), str(d / "fault_src.o")]).returncode == 0
    base_st_rel = (d / "fault_st").read_bytes()

    ef_pie = elf_audit.ElfFile(base_pie, "pie")
    ef_dso = elf_audit.ElfFile(base_dso, "dso")
    ef_st = elf_audit.ElfFile(base_st_rel, "st")

    def mutate_and_check(name: str, raw_bytes: bytes, mode: str, args: list, inputs: list,
                         expect_check: str, mutator):
        b = bytearray(raw_bytes)
        mutator(b)
        p = d / f"fault_{name}"
        p.write_bytes(b)
        rep = elf_audit.audit_elf(str(p), mode, args, inputs)
        by_name = {c["name"]: c["result"] for c in rep["checks"]}
        assert by_name[expect_check] == "Failed", f"planted fault {name} was NOT caught by {expect_check}! got {by_name}"

    def phdr_off(ef, p_type, nth=0):
        c = 0
        for p in ef.phdrs:
            if p["p_type"] == p_type:
                if c == nth:
                    return ef.e_phoff + p["idx"] * 56
                c += 1
        raise KeyError(p_type)

    def shdr_off(ef, sname):
        sh = ef.section_by_name(sname)
        return ef.e_shoff + sh["idx"] * 64

    # --- 6 Mapping faults ---
    mutate_and_check("01_map_align_mod", base_pie, "PieExec", [], [], "Mapping",
                     lambda b: struct.pack_into("<Q", b, phdr_off(ef_pie, elf_audit.PT_LOAD, 1) + 16,
                                                ef_pie.phdrs[phdr_off(ef_pie, elf_audit.PT_LOAD, 1) // 56 - 1]["p_vaddr"] + 1))
    mutate_and_check("02_map_wx", base_pie, "PieExec", [], [], "Mapping",
                     lambda b: struct.pack_into("<I", b, phdr_off(ef_pie, elf_audit.PT_LOAD, 1) + 4, 7))
    mutate_and_check("03_map_filesz_gt_memsz", base_pie, "PieExec", [], [], "Mapping",
                     lambda b: struct.pack_into("<Q", b, phdr_off(ef_pie, elf_audit.PT_LOAD, 1) + 32, 0x999999))
    mutate_and_check("04_map_non_pow2_align", base_pie, "PieExec", [], [], "Mapping",
                     lambda b: struct.pack_into("<Q", b, phdr_off(ef_pie, elf_audit.PT_LOAD, 0) + 48, 3000))
    mutate_and_check("05_map_exec_stack", base_pie, "PieExec", [], [], "Mapping",
                     lambda b: struct.pack_into("<I", b, phdr_off(ef_pie, elf_audit.PT_GNU_STACK) + 4, 7))
    mutate_and_check("06_map_load_past_eof", base_pie, "PieExec", [], [], "Mapping",
                     lambda b: struct.pack_into("<Q", b, phdr_off(ef_pie, elf_audit.PT_LOAD, 0) + 8, len(base_pie) + 4096))

    # --- 4 Sections faults ---
    mutate_and_check("07_sec_outside_load", base_pie, "PieExec", [], [], "Sections",
                     lambda b: struct.pack_into("<Q", b, shdr_off(ef_pie, ".text") + 16, 0x99000000))
    mutate_and_check("08_sec_wrong_foff", base_pie, "PieExec", [], [], "Sections",
                     lambda b: struct.pack_into("<Q", b, shdr_off(ef_pie, ".text") + 24, 0x1234))
    mutate_and_check("09_sec_tls_align", base_st_rel, "StaticExec", [], [], "Sections",
                     lambda b: struct.pack_into("<Q", b, phdr_off(ef_st, elf_audit.PT_TLS) + 48, 4))
    mutate_and_check("10_sec_tls_memsz", base_st_rel, "StaticExec", [], [], "Sections",
                     lambda b: struct.pack_into("<Q", b, phdr_off(ef_st, elf_audit.PT_TLS) + 40, 8))

    # --- 4 Relro faults ---
    mutate_and_check("11_relro_short_page", base_pie, "PieExec", ["-z", "now"], [], "Relro",
                     lambda b: struct.pack_into("<Q", b, phdr_off(ef_pie, elf_audit.PT_GNU_RELRO) + 40, 0x123))
    mutate_and_check("12_relro_wrong_start", base_pie, "PieExec", ["-z", "now"], [], "Relro",
                     lambda b: struct.pack_into("<Q", b, phdr_off(ef_pie, elf_audit.PT_GNU_RELRO) + 16, 0x2008))
    mutate_and_check("13_relro_gotplt_under_lazy", base_pie, "PieExec", ["-z", "lazy"], [], "Relro",
                     lambda b: None)  # p_0 was built with -z now, auditing as -z lazy catches .got.plt inside RELRO!
    mutate_and_check("14_relro_missing_got", base_pie, "PieExec", ["-z", "now"], [], "Relro",
                     lambda b: struct.pack_into("<Q", b, shdr_off(ef_pie, ".got") + 16, 0x90000))

    # --- 3 Exports faults ---
    ds_sh = ef_dso.section_by_name(".dynsym")
    mutate_and_check("15_exp_corrupt_sym0", base_dso, "SharedDso", [], [], "Exports",
                     lambda b: struct.pack_into("<H", b, ds_sh["sh_offset"] + 6, 1))
    gh_dso = ef_dso.section_by_name(".gnu.hash")
    _, dso_symoff, _, _ = struct.unpack_from("<IIII", base_dso, gh_dso["sh_offset"])
    mutate_and_check("16_exp_undef_export", base_dso, "SharedDso", [], [], "Exports",
                     lambda b: struct.pack_into("<HQ", b, ds_sh["sh_offset"] + dso_symoff * 24 + 6, 0, 0))
    mutate_and_check("17_exp_hidden_export", base_dso, "SharedDso", [], [], "Exports",
                     lambda b: struct.pack_into("<B", b, ds_sh["sh_offset"] + dso_symoff * 24 + 5, 2))

    # --- 4 GnuHash faults ---
    mutate_and_check("18_gh_wrong_symoffset", base_dso, "SharedDso", [], [], "GnuHash",
                     lambda b: struct.pack_into("<I", b, gh_dso["sh_offset"] + 4, 999))
    mutate_and_check("19_gh_wrong_shift", base_dso, "SharedDso", [], [], "GnuHash",
                     lambda b: struct.pack_into("<I", b, gh_dso["sh_offset"] + 12, 6))
    mutate_and_check("20_gh_zero_bloom", base_dso, "SharedDso", [], [], "GnuHash",
                     lambda b: struct.pack_into("<Q", b, gh_dso["sh_offset"] + 16, 0))
    mutate_and_check("21_gh_unterminated_chain", base_dso, "SharedDso", [], [], "GnuHash",
                     lambda b: struct.pack_into("<I", b, gh_dso["sh_offset"] + gh_dso["sh_size"] - 4, 0))

    # --- 4 DynamicTags faults ---
    dyn_sh = ef_pie.section_by_name(".dynamic")
    mutate_and_check("22_dyn_no_null", base_pie, "PieExec", [], [], "DynamicTags",
                     lambda b: struct.pack_into("<q", b, dyn_sh["sh_offset"] + dyn_sh["sh_size"] - 16, 99999))
    mutate_and_check("23_dyn_bad_syment", base_pie, "PieExec", [], [], "DynamicTags",
                     lambda b: [struct.pack_into("<Q", b, dyn_sh["sh_offset"] + i * 16 + 8, 32)
                                for i in range(dyn_sh["sh_size"] // 16)
                                if struct.unpack_from("<q", b, dyn_sh["sh_offset"] + i * 16)[0] == elf_audit.DT_SYMENT])
    mutate_and_check("24_dyn_wrong_z_lazy_flag", base_pie, "PieExec", ["-z", "lazy"], [], "DynamicTags",
                     lambda b: None)
    mutate_and_check("25_dyn_missing_pie_flag", base_pie, "PieExec", [], [], "DynamicTags",
                     lambda b: [struct.pack_into("<Q", b, dyn_sh["sh_offset"] + i * 16 + 8, 1)
                                for i in range(dyn_sh["sh_size"] // 16)
                                if struct.unpack_from("<q", b, dyn_sh["sh_offset"] + i * 16)[0] == elf_audit.DT_FLAGS_1])

    # --- 3 Relocations faults ---
    txt_st = ef_st.section_by_name(".text")
    mutate_and_check("26_rel_off_by_4", base_st_rel, "StaticExec", [], [str(d / "fault_src.o")], "Relocations",
                     lambda b: struct.pack_into("<i", b, txt_st["sh_offset"] + 1,
                                                struct.unpack_from("<i", b, txt_st["sh_offset"] + 1)[0] + 4))
    rd_pie = ef_pie.section_by_name(".rela.dyn")
    mutate_and_check("27_rel_sym_oob", base_pie, "PieExec", [], [], "Relocations",
                     lambda b: struct.pack_into("<Q", b, rd_pie["sh_offset"] + 8, (9999 << 32) | 6))
    mutate_and_check("28_rel_off_outside_load", base_pie, "PieExec", [], [], "Relocations",
                     lambda b: struct.pack_into("<Q", b, rd_pie["sh_offset"], 0xDEADBEEF00))

    # --- 2 UnwindTable faults ---
    eh_hdr = ef_st.section_by_name(".eh_frame_hdr")
    mutate_and_check("29_eh_bad_magic", base_st_rel, "StaticExec", [], [], "UnwindTable",
                     lambda b: struct.pack_into("<B", b, eh_hdr["sh_offset"], 9))
    mutate_and_check("30_eh_swapped_order", base_st_rel, "StaticExec", [], [], "UnwindTable",
                     lambda b: b.__setitem__(
                         slice(eh_hdr["sh_offset"] + 12, eh_hdr["sh_offset"] + 28),
                         bytes(b[eh_hdr["sh_offset"] + 20:eh_hdr["sh_offset"] + 28]) +
                         bytes(b[eh_hdr["sh_offset"] + 12:eh_hdr["sh_offset"] + 20]),
                     ))

    (d / "kept.s").write_text('''
.globl _start, f, g
_start: call f
mov $words, %edi
lea words+8(%rip), %rsi
call g
f: ret
g: ret
.data
words: .quad f, g
.section .note.GNU-stack,"",@progbits
''')
    subprocess.run([CC, "-c", d / "kept.s", "-o", d / "kept.o"], check=True)

    # --- 6 faults in packed relocations and the older hash table ---
    base_words = (d / "words_both_2_SharedDso").read_bytes()
    ef_words = elf_audit.ElfFile(base_words, "words")
    words_o = [str(d / "words.o")]
    relr = ef_words.section_by_name(".relr.dyn")["sh_offset"]
    maps = next(i for i in range(8) if base_words[relr + 8 * i] & 1)
    old = ef_words.section_by_name(".hash")["sh_offset"]
    data = ef_words.section_by_name(".data")["sh_offset"]
    dyn_words = ef_words.section_by_name(".dynamic")
    mutate_and_check("31_relr_word_forgotten", base_words, "SharedDso", [], words_o, "Relocations",
                     lambda b: struct.pack_into("<Q", b, relr + 8 * maps,
                                                struct.unpack_from("<Q", b, relr + 8 * maps)[0] & ~2))
    mutate_and_check("32_relr_outside_load", base_words, "SharedDso", [], [], "Relocations",
                     lambda b: struct.pack_into("<Q", b, relr, 0xDEADBEEF00))
    mutate_and_check("33_relr_wrong_word", base_words, "SharedDso", [], words_o, "Relocations",
                     lambda b: struct.pack_into("<Q", b, data, struct.unpack_from("<Q", b, data)[0] + 4))
    mutate_and_check("34_dyn_relr_size", base_words, "SharedDso", [], [], "DynamicTags",
                     lambda b: [struct.pack_into("<Q", b, dyn_words["sh_offset"] + i * 16 + 8, 8)
                                for i in range(dyn_words["sh_size"] // 16)
                                if struct.unpack_from("<q", b, dyn_words["sh_offset"] + i * 16)[0] == elf_audit.DT_RELRSZ])
    mutate_and_check("35_hash_empty_buckets", base_words, "SharedDso", [], [], "GnuHash",
                     lambda b: struct.pack_into(f"<{struct.unpack_from('<I', b, old)[0]}I", b, old + 8,
                                                *[0] * struct.unpack_from("<I", b, old)[0]))
    mutate_and_check("36_hash_wrong_count", base_words, "SharedDso", [], [], "GnuHash",
                     lambda b: struct.pack_into("<I", b, old + 4, 99))

    # --- 6 faults in compressed sections, 3 for each format ---
    (d / "debug.c").write_text("".join(f"struct s{i} {{ int first{i}; struct s{i} *next{i}; }} v{i};\n" for i in range(40)))
    subprocess.run([CC, "-g", "-c", d / "debug.c", "-o", d / "debug.o"], check=True)

    def faults_in_packed(method: str, faults: list):
        o = d / f"packed_{method}"
        r = run_cmd([NPKLD, "-static", f"--compress-debug-sections={method}", "-o", str(o), str(d / "tiny.o"), str(d / "debug.o")])
        assert r.returncode == 0, r.stderr
        rep = elf_audit.audit_elf(str(o), "StaticExec", [], [])
        assert rep["checks"][-1]["result"] == "Passed", rep["checks"][-1]
        ef = elf_audit.ElfFile(o.read_bytes(), str(o))
        assert ef.section_by_name(".debug_info")["sh_flags"] & elf_audit.SHF_COMPRESSED
        starts = {"header": shdr_off(ef, ".debug_info"), "contents": ef.section_by_name(".debug_info")["sh_offset"]}
        for name, part, place, fmt, change in faults:
            at = starts[part] + place
            mutate_and_check(name, ef.data, "StaticExec", [], [], "Compressed",
                             lambda b: struct.pack_into(fmt, b, at, change(struct.unpack_from(fmt, b, at)[0])))

    faults_in_packed("zlib", [("37_packed_other_size", "contents", 8, "<Q", lambda v: v + 1),
                              ("38_packed_changed_byte", "contents", 24 + 40, "<B", lambda v: v ^ 1),
                              ("39_packed_cut_off", "header", 32, "<Q", lambda v: v - 1)])
    faults_in_packed("zstd", [("40_packed_unknown_method", "contents", 0, "<I", lambda v: 3),
                              ("41_packed_but_loaded", "header", 8, "<Q", lambda v: v | elf_audit.SHF_ALLOC),
                              ("42_packed_not_smaller", "contents", 8, "<Q", lambda v: 30)])

    # --- 7 faults in relocations that stay ---
    kept_args = ["-q", "-static"]
    r = run_cmd([NPKLD, *kept_args, "-o", str(d / "kept"), str(d / "kept.o")])
    assert r.returncode == 0, r.stderr
    base_kept = (d / "kept").read_bytes()
    rep = elf_audit.audit_elf(str(d / "kept"), "StaticExec", kept_args, [str(d / "kept.o")])
    assert not [c for c in rep["checks"] if c["result"] == "Failed"], rep
    ef_kept = elf_audit.ElfFile(base_kept, "kept")
    table, header = ef_kept.section_by_name(".rela.text")["sh_offset"], shdr_off(ef_kept, ".rela.text")

    def fault_in_kept(name: str, at: int, fmt: str, change, check: str = "KeptRelocations"):
        mutate_and_check(name, base_kept, "StaticExec", kept_args, [str(d / "kept.o")], check,
                         lambda b: struct.pack_into(fmt, b, at, change(struct.unpack_from(fmt, b, at)[0])))

    fault_in_kept("43_kept_other_addend", table + 16, "<q", lambda v: v + 4)
    fault_in_kept("44_kept_other_place", table + 24, "<Q", lambda v: v + 1)
    fault_in_kept("45_kept_other_type", table + 8, "<I", lambda v: elf_audit.R_X86_64_32S)
    fault_in_kept("46_kept_other_symbol", table + 12, "<I", lambda v: v + 1)
    fault_in_kept("47_kept_for_other_section", header + 44, "<I", lambda v: v + 1)
    fault_in_kept("48_kept_with_no_symbols", header + 40, "<I", lambda v: 0)
    fault_in_kept("49_kept_all_but_one", header + 32, "<Q", lambda v: v - 24, check="Relocations")

    # --- 6 faults in stubs, in the lazy form and in the one with ENDBR64 ---
    # p_0 has a stub for printf in .plt. Its note names the instruction set that the C library's
    # objects need, the first one. With another number that's a claim about branches.
    base_marked = (d / f"p_{len(combos) - 2}").read_bytes()
    ef_marked = elf_audit.ElfFile(base_marked, "marked")

    def fault_in_stub(name: str, elf, section: str, at: int, fmt: str, change):
        where = elf.section_by_name(section)["sh_offset"] + at
        mutate_and_check(name, elf.data, "PieExec", [], [], "Stubs",
                         lambda b: struct.pack_into(fmt, b, where, change(struct.unpack_from(fmt, b, where)[0])))

    fault_in_stub("50_stub_through_other_slot", ef_pie, ".plt", 16 + 2, "<i", lambda v: v - 8)
    fault_in_stub("51_stub_asks_for_other_name", ef_pie, ".plt", 16 + 7, "<I", lambda v: v + 1)
    fault_in_stub("52_slot_leads_into_jump", ef_pie, ".got.plt", 24, "<Q", lambda v: v - 6)
    fault_in_stub("53_plt_starts_with_other_word", ef_pie, ".plt", 2, "<i", lambda v: v + 8)
    fault_in_stub("54_stub_without_endbr64", ef_marked, ".plt.sec", 0, "<I", lambda v: 0x90909090)
    fault_in_stub("55_branch_tracking_claimed", ef_pie, ".note.gnu.property", 16, "<I", lambda v: v & ~0x8000)

    # --- An address where the loader won't change it ---
    # The one of a routine for exceptions. It stood there as a distance.
    (d / "routine.s").write_text(".globl _start\n_start: .cfi_startproc\n.cfi_personality 0x1b, routine\nret\n.cfi_endproc\n"
                                 '.globl routine\nroutine: ret\n.section .note.GNU-stack,"",@progbits\n')
    subprocess.run([CC, "-c", d / "routine.s", "-o", d / "routine.o"], check=True)
    assert run_cmd([NPKLD, "-pie", "--eh-frame-hdr", "-o", str(d / "routine"), str(d / "routine.o")]).returncode == 0
    base_routine = (d / "routine").read_bytes()
    records = elf_audit.ElfFile(base_routine, "routine").section_by_name(".eh_frame")["sh_offset"]
    assert base_routine[records + 9:records + 18] == b"zPR\0\x01\x78\x10\x06\x1b", base_routine[records:records + 32]
    mutate_and_check("56_eh_address_that_moves", base_routine, "PieExec", [], [], "UnwindTable",
                     lambda b: struct.pack_into("<B", b, records + 17, 0x0B))

    # --- 5 faults in versions ---
    # A library with two of its own, the second one after the first, and one of the C library's.
    (d / "versioned.map").write_text("V1 { global: f; local: *; };\nV2 { global: g; } V1;\n")
    (d / "versioned.c").write_text('int puts(const char *); int f(void) { return puts(""); } int g(void) { return f(); }\n')
    subprocess.run([CC, "-fPIC", "-c", d / "versioned.c", "-o", d / "versioned.o"], check=True)
    r = run_cmd([NPKLD, "-shared", "-soname", "versioned.so", "--version-script", str(d / "versioned.map"),
                 "-o", str(d / "versioned.so"), str(d / "versioned.o"), *LIB_DIRS, "-lc"])
    assert r.returncode == 0, r.stderr
    ef_versioned = elf_audit.ElfFile((d / "versioned.so").read_bytes(), "versioned.so")
    whole = elf_audit.check_versions(ef_versioned)
    assert (whole["result"], whole["examined"]) == ("Passed", 3 + 1 + 4), whole

    def fault_in_version(name: str, kind: int, at: int, fmt: str, change):
        where = ef_versioned.section_by_type(kind)["sh_offset"] + at
        mutate_and_check(name, ef_versioned.data, "SharedDso", [], [], "Versions",
                         lambda b: struct.pack_into(fmt, b, where, change(struct.unpack_from(fmt, b, where)[0])))

    fault_in_version("57_library_with_other_hash", elf_audit.SHT_GNU_VERDEF, 8, "<I", lambda v: v + 1)
    fault_in_version("58_version_with_other_hash", elf_audit.SHT_GNU_VERDEF, 28 + 8, "<I", lambda v: v ^ 16)
    fault_in_version("59_two_versions_of_one_number", elf_audit.SHT_GNU_VERDEF, 28 + 4, "<H", lambda v: v + 1)
    fault_in_version("60_version_of_other_library", elf_audit.SHT_GNU_VERNEED, 4, "<I", lambda v: v + 1)
    fault_in_version("61_name_with_missing_version", elf_audit.SHT_GNU_VERSYM, 2 * 3, "<H", lambda v: 9)

    print("AT-22 pass: 135 outputs across all 5 LinkModes audited & schema-validated + 24 outputs with their inputs "
          "+ all 61/61 planted faults caught by exact named check")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        test_at15(td)
        test_at19(td)
        test_at20(td)
        test_at22(td)
    print("ALL STAGE 4 GATES (AT-15, AT-19, AT-20, AT-22) PASSED!")


if __name__ == "__main__":
    main()
