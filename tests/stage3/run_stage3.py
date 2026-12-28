#!/usr/bin/env python3
"""Stage 3 Gate Verification Suite (AT-12, AT-13, AT-14, AT-16, AT-17, AT-18)."""

import os
import pathlib
import struct
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
NPKLD = str(ROOT / "build/npkld")
AUDIT = str(ROOT / "tests/elf_audit.py")
LLVM_BIN = os.environ.get("LLVM_BIN", "/usr/lib/llvm-20/bin")
CC = os.path.join(LLVM_BIN, "clang")
CXX = os.path.join(LLVM_BIN, "clang++")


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


def audit(path, mode, extra_args=None):
    cmd = ["python3", AUDIT, str(path), "--mode", mode]
    for a in (extra_args or []):
        cmd.append(f"--arg={a}")
    r = run_cmd(cmd)
    if r.returncode != 0:
        raise AssertionError(f"elf_audit failed on {path} ({mode}):\n{r.stderr}\n{r.stdout}")


def test_at12(td: pathlib.Path):
    d = td / "at12"
    d.mkdir()
    # Shared library exporting:
    # - shared_var & shared_var_alias (two names at same address -> COPY with alias)
    # - ro_shared_const (const int -> COPY into .bss.rel.ro!)
    # - lib_fn (for canonical PLT pointer equality across exe & DSO)
    # - plt_got_fn (called AND address taken -> .plt.got 8B stub!)
    # - prot_data (STV_PROTECTED -> COPY must be refused with NPKLD-SYM-003!)
    (d / "lib.c").write_text(r'''
int shared_var = 1234;
extern int shared_var_alias __attribute__((alias("shared_var")));
const int ro_shared_const = 7777;
__attribute__((visibility("protected"))) int prot_data = 99;

int lib_fn(int x) { return x * 3 + 1; }
int plt_got_fn(int x) { return x + 100; }

void *dso_get_lib_fn(void) { return (void *)&lib_fn; }
int dso_read_var(void) { return shared_var; }
int dso_read_alias(void) { return shared_var_alias; }
void dso_write_alias(int v) { shared_var_alias = v; }
const int *dso_get_ro_ptr(void) { return &ro_shared_const; }
''')
    subprocess.run([CC, "-fPIC", "-O2", "-c", d / "lib.c", "-o", d / "lib.o"], check=True)
    r = run_cmd([NPKLD, "-shared", "-soname", "libat12.so", "-o", str(d / "libat12.so"),
                 CRT_I, CRTBS, str(d / "lib.o"), *LIB_DIRS, "-lc", CRTES, CRT_N])
    assert r.returncode == 0, f"libat12.so link failed: {r.stderr}"
    audit(d / "libat12.so", "SharedDso")

    # PDE executable (non-PIE) taking address of lib_fn, referencing shared_var directly (COPY),
    # and taking address + calling plt_got_fn.
    (d / "main.c").write_text(r'''
#include <stdint.h>
#include <stdio.h>
extern int shared_var;
extern int shared_var_alias;
extern const int ro_shared_const;
extern int lib_fn(int);
extern int plt_got_fn(int);
extern void *dso_get_lib_fn(void);
extern int dso_read_var(void);
extern int dso_read_alias(void);
extern void dso_write_alias(int);
extern const int *dso_get_ro_ptr(void);

int main(void) {
    if (shared_var != 1234 || shared_var_alias != 1234) return 1;
    uintptr_t volatile a1 = (uintptr_t)&shared_var;
    uintptr_t volatile a2 = (uintptr_t)&shared_var_alias;
    if (a1 != a2) { fprintf(stderr, "copy alias mismatch %lx != %lx\n", a1, a2); return 2; }
    shared_var = 5555;
    if (dso_read_var() != 5555 || dso_read_alias() != 5555) return 3;
    dso_write_alias(8888);
    if (shared_var != 8888 || shared_var_alias != 8888) return 4;
    if (ro_shared_const != 7777) return 5;
    if ((uintptr_t)dso_get_ro_ptr() != (uintptr_t)&ro_shared_const) return 6;
    void *p_exe = (void *)&lib_fn;
    void *p_dso = dso_get_lib_fn();
    if (p_exe != p_dso) {
        fprintf(stderr, "fn ptr mismatch: exe=%p dso=%p\n", p_exe, p_dso);
        return 7;
    }
    int (*fp)(int) = &plt_got_fn;
    if (lib_fn(10) != 31 || plt_got_fn(5) != 105 || fp(7) != 107) return 8;
    printf("AT12_OK\n");
    return 0;
}
''')
    subprocess.run([CC, "-fno-pie", "-O2", "-c", d / "main.c", "-o", d / "main.o"], check=True)
    r = link_c_exe(d / "app", [d / "main.o"], mode="DynamicExec",
                   extra_libs=[f"-L{d}", "-lat12"], rpath=d)
    assert r.returncode == 0, f"at12 app link failed: {r.stderr}"
    audit(d / "app", "DynamicExec")
    rr = run_cmd([str(d / "app")])
    assert rr.returncode == 0 and rr.stdout.strip() == "AT12_OK", f"at12 run failed: rc={rr.returncode} out={rr.stdout!r} err={rr.stderr!r}"

    # Verify .plt.got exists on PIE executable where function has both GOT slot and PLT call!
    (d / "pg.c").write_text(r'''
#include <stdio.h>
extern int plt_got_fn(int);
int (* volatile g_fp)(int) = plt_got_fn;
int main(void) {
    int a = plt_got_fn(10);
    int b = g_fp(20);
    printf("PG=%d,%d\n", a, b);
    return 0;
}
''')
    subprocess.run([CC, "-fPIE", "-O2", "-c", d / "pg.c", "-o", d / "pg.o"], check=True)
    r = link_c_exe(d / "pg_app", [d / "pg.o"], mode="PieExec",
                   extra_libs=[f"-L{d}", "-lat12"], rpath=d)
    assert r.returncode == 0, f"pg_app link failed: {r.stderr}"
    audit(d / "pg_app", "PieExec")
    rr = run_cmd([str(d / "pg_app")])
    assert rr.returncode == 0 and rr.stdout.strip() == "PG=110,120", f"pg_app run failed: {rr.returncode} {rr.stdout!r}"
    # Check readelf shows .plt.got!
    re_out = run_cmd(["readelf", "-WS", str(d / "pg_app")]).stdout
    assert ".plt.got" in re_out, f"expected .plt.got in pg_app sections:\n{re_out}"

    # Verify protected data COPY is refused with NPKLD-SYM-003!
    (d / "bad_prot.c").write_text("extern int prot_data;\nint main(void) { return prot_data; }\n")
    subprocess.run([CC, "-fno-pie", "-O2", "-c", d / "bad_prot.c", "-o", d / "bad_prot.o"], check=True)
    r = link_c_exe(d / "bad_prot", [d / "bad_prot.o"], mode="DynamicExec",
                   extra_libs=[f"-L{d}", "-lat12"], rpath=d)
    assert r.returncode == 1 and "NPKLD-SYM-003" in r.stderr, f"expected NPKLD-SYM-003, got rc={r.returncode} err={r.stderr!r}"
    print("AT-12 pass: GOT, .plt & .plt.got, COPY+aliases+.bss.rel.ro, canonical PLT ptr equality, protected COPY refused")


def test_at13(td: pathlib.Path):
    d = td / "at13"
    d.mkdir()
    # Local IFUNC across 2 objects: resolver increments count (must be 1),
    # reads a relocated global pointer (RELATIVE must run before IRELATIVE!),
    # and function pointer equality across a.o and b.o holds.
    (d / "ifunc_a.c").write_text(r'''
static int impl_val = 42;
static int *reloc_ptr = &impl_val;
int resolver_calls = 0;

static int real_impl(int x) { return x + *reloc_ptr; }
static int (*resolve_my_ifunc(void))(int) {
    resolver_calls += 1;
    if (*reloc_ptr != 42) return (int (*)(int))0;
    return real_impl;
}
int my_ifunc(int x) __attribute__((ifunc("resolve_my_ifunc")));

void *addr_from_a(void) { return (void *)&my_ifunc; }
''')
    (d / "ifunc_b.c").write_text(r'''
#include <stdio.h>
extern int my_ifunc(int x);
extern int resolver_calls;
extern void *addr_from_a(void);

int main(void) {
    void *pa = addr_from_a();
    void *pb = (void *)&my_ifunc;
    int r1 = my_ifunc(8);
    int r2 = ((int (*)(int))pb)(10);
    if (pa != pb) { fprintf(stderr, "ptr mismatch %p != %p\n", pa, pb); return 1; }
    if (resolver_calls != 1) { fprintf(stderr, "resolver_calls=%d\n", resolver_calls); return 2; }
    if (r1 != 50 || r2 != 52) { fprintf(stderr, "bad results %d %d\n", r1, r2); return 3; }
    printf("IFUNC_OK:%d:%d:%d\n", resolver_calls, r1, r2);
    return 0;
}
''')
    # Test PieExec, DynamicExec, StaticExec, StaticPie!
    for label, mode, cflags in [
        ("pie", "PieExec", ["-fPIE"]),
        ("pde", "DynamicExec", ["-fno-pie"]),
        ("static", "StaticExec", ["-fno-pie"]),
        ("static_pie", "StaticPie", ["-fPIE"]),
    ]:
        oa = d / f"a_{label}.o"
        ob = d / f"b_{label}.o"
        exe = d / f"ifunc_{label}"
        subprocess.run([CC, *cflags, "-O2", "-c", d / "ifunc_a.c", "-o", oa], check=True)
        subprocess.run([CC, *cflags, "-O2", "-c", d / "ifunc_b.c", "-o", ob], check=True)
        r = link_c_exe(exe, [oa, ob], mode=mode)
        assert r.returncode == 0, f"AT-13 {label} link failed: {r.stderr}"
        audit(exe, mode)
        rr = run_cmd([str(exe)])
        assert rr.returncode == 0 and rr.stdout.strip() == "IFUNC_OK:1:50:52", (
            f"AT-13 {label} run failed: rc={rr.returncode} out={rr.stdout!r} err={rr.stderr!r}"
        )

    # Also test SharedDso: (a) hidden local IRELATIVE inside DSO (calls==1) and (b) exported IFUNC imported by exe!
    (d / "dso_ifunc.c").write_text(r'''
static int impl_val = 42;
static int *reloc_ptr = &impl_val;
static int local_calls = 0;
int exp_calls = 0;
static int real_impl(int x) { return x + *reloc_ptr; }

static int (*resolve_local(void))(int) {
    local_calls += 1;
    if (*reloc_ptr != 42) return (int (*)(int))0;
    return real_impl;
}
__attribute__((visibility("hidden"))) int local_dso_ifunc(int x) __attribute__((ifunc("resolve_local")));

static int (*resolve_exp(void))(int) {
    exp_calls += 1;
    if (*reloc_ptr != 42) return (int (*)(int))0;
    return real_impl;
}
int exp_dso_ifunc(int x) __attribute__((ifunc("resolve_exp")));

int dso_check_local(void) { return (local_calls == 1 && local_dso_ifunc(8) == 50) ? 1 : 0; }
void *dso_addr_exp(void) { return (void *)&exp_dso_ifunc; }
''')
    (d / "imp_main.c").write_text(r'''
#include <stdio.h>
extern int dso_check_local(void);
extern int exp_dso_ifunc(int);
extern void *dso_addr_exp(void);
extern int exp_calls;
int main(void) {
    if (!dso_check_local()) return 1;
    void *pa = dso_addr_exp();
    void *pb = (void *)&exp_dso_ifunc;
    if (pa != pb) return 2;
    if (exp_dso_ifunc(8) != 50 || ((int (*)(int))pb)(10) != 52) return 3;
    if (exp_calls < 1) return 4;
    printf("DSO_IFUNC_OK:%d\n", exp_calls);
    return 0;
}
''')
    subprocess.run([CC, "-fPIC", "-O2", "-c", d / "dso_ifunc.c", "-o", d / "dso_ifunc.o"], check=True)
    subprocess.run([CC, "-fPIE", "-O2", "-c", d / "imp_main.c", "-o", d / "imp_main.o"], check=True)
    r = run_cmd([NPKLD, "-shared", "-soname", "libifunc.so", "-o", str(d / "libifunc.so"),
                 CRT_I, CRTBS, str(d / "dso_ifunc.o"), *LIB_DIRS, "-lc", CRTES, CRT_N])
    assert r.returncode == 0, f"libifunc.so link failed: {r.stderr}"
    audit(d / "libifunc.so", "SharedDso")
    r = link_c_exe(d / "ifunc_imp", [d / "imp_main.o"], mode="PieExec",
                   extra_libs=[f"-L{d}", "-lifunc"], rpath=d)
    assert r.returncode == 0, f"ifunc_imp link failed: {r.stderr}"
    audit(d / "ifunc_imp", "PieExec")
    rr = run_cmd([str(d / "ifunc_imp")])
    assert rr.returncode == 0 and rr.stdout.strip().startswith("DSO_IFUNC_OK:"), f"ifunc_imp failed: {rr.returncode} {rr.stdout!r} {rr.stderr!r}"
    print("AT-13 pass: local & imported IFUNC across StaticExec, StaticPie, PieExec, DynamicExec, SharedDso (calls==1, RELATIVE before IRELATIVE, ptr eq)")


def test_at14(td: pathlib.Path):
    d = td / "at14"
    d.mkdir()
    # Part 1: 6-file constructor priority order (.init_array.101, 102, 200, unnumbered x2, 65535)
    (d / "c_common.h").write_text("extern int log_buf[16]; extern int log_n;\n")
    files = [
        ("c1.c", '__attribute__((constructor(200))) static void f200(void){ log_buf[log_n++] = 200; }'),
        ("c2.c", '__attribute__((constructor)) static void fn1(void){ log_buf[log_n++] = 9001; }'),
        ("c3.c", '__attribute__((constructor(102))) static void f102(void){ log_buf[log_n++] = 102; }'),
        ("c4.c", '__attribute__((constructor(65534))) static void f65534(void){ log_buf[log_n++] = 65534; }'),
        ("c5.c", '__attribute__((constructor)) static void fn2(void){ log_buf[log_n++] = 9002; }'),
        ("c6.c", '__attribute__((constructor(101))) static void f101(void){ log_buf[log_n++] = 101; }'),
    ]
    objs = []
    for fname, body in files:
        (d / fname).write_text(f'#include "c_common.h"\n{body}\n')
        obj = d / (fname[:-2] + ".o")
        subprocess.run([CC, "-fPIE", "-O2", "-c", d / fname, "-o", obj], check=True)
        objs.append(obj)
    (d / "cmain.c").write_text(r'''
#include <stdio.h>
int log_buf[16];
int log_n = 0;
int main(void) {
    for (int i = 0; i < log_n; i++) printf("%s%d", i ? "," : "", log_buf[i]);
    printf("\n");
    return 0;
}
''')
    subprocess.run([CC, "-fPIE", "-O2", "-c", d / "cmain.c", "-o", d / "cmain.o"], check=True)
    r = link_c_exe(d / "ctors_app", objs + [d / "cmain.o"], mode="PieExec")
    assert r.returncode == 0, f"ctors link failed: {r.stderr}"
    audit(d / "ctors_app", "PieExec")
    rr = run_cmd([str(d / "ctors_app")])
    assert rr.returncode == 0 and rr.stdout.strip() == "101,102,200,65534,9001,9002", (
        f"constructor order mismatch: got {rr.stdout.strip()!r}"
    )

    # Part 2: Four-load layout geometry verification (doc 03 §1):
    # (a) Fixture with .rodata + .text + .tdata(4B) + .tbss(28B, align 16) + .data.rel.ro(0x210) + .data(0x10) + .bss(0x1000, align 64)
    (d / "layout1.s").write_text(r'''
.section .rodata,"a",@progbits
.p2align 4
.space 0x100
.section .text,"ax",@progbits
.globl _start
.p2align 4
_start:
  .space 0x1D0, 0x90
.section .tdata,"awT",@progbits
.p2align 2
.long 0x11223344
.section .tbss,"awT",@nobits
.p2align 4
.space 28
.section .data.rel.ro,"aw",@progbits
.p2align 3
.space 0x210
.section .data,"aw",@progbits
.p2align 3
.space 0x10
.section .bss,"aw",@nobits
.p2align 6
.space 0x1000
.section .note.GNU-stack,"",@progbits
''')
    subprocess.run([CC, "-c", d / "layout1.s", "-o", d / "layout1.o"], check=True)
    r = run_cmd([NPKLD, "-static", "-pie", "--no-dynamic-linker", "-z", "now", "-o", str(d / "l1"), str(d / "layout1.o")])
    assert r.returncode == 0, f"layout1 link failed: {r.stderr}"
    audit(d / "l1", "StaticPie")
    # Inspect segments directly with ElfFile from elf_audit
    sys.path.insert(0, str(ROOT / "tests"))
    import elf_audit
    e1 = elf_audit.ElfFile((d / "l1").read_bytes(), str(d / "l1"))
    loads = [p for p in e1.phdrs if p["p_type"] == elf_audit.PT_LOAD]
    assert len(loads) == 4, f"expected 4 PT_LOADs, got {len(loads)}"
    tls_p = [p for p in e1.phdrs if p["p_type"] == elf_audit.PT_TLS][0]
    relro_p = [p for p in e1.phdrs if p["p_type"] == elf_audit.PT_GNU_RELRO][0]
    # Check exact TLS & RELRO invariants from doc 03 §1
    assert tls_p["p_filesz"] == 4 and tls_p["p_memsz"] == 0x2C and tls_p["p_align"] == 16
    assert tls_p["p_vaddr"] == loads[2]["p_vaddr"] and (tls_p["p_vaddr"] % 16) == 0
    assert relro_p["p_vaddr"] == loads[2]["p_vaddr"] and relro_p["p_memsz"] == loads[2]["p_memsz"]
    assert (relro_p["p_vaddr"] + relro_p["p_memsz"]) % 0x1000 == 0
    # Verify .tbss took ZERO addresses from subsequent .data.rel.ro!
    drro = e1.section_by_name(".data.rel.ro")
    assert drro["sh_addr"] == tls_p["p_vaddr"] + 8, f"expected .data.rel.ro at tls+8, got {drro['sh_addr']:#x} vs {tls_p['p_vaddr']:#x}"
    # Verify LOAD 3 starts on next page with matching page offset and .bss aligned to 64
    assert (loads[3]["p_vaddr"] >> 12) == ((relro_p["p_vaddr"] + relro_p["p_memsz"]) >> 12)
    assert loads[3]["p_offset"] == loads[2]["p_offset"] + loads[2]["p_filesz"]
    bss = e1.section_by_name(".bss")
    assert (bss["sh_addr"] % 64) == 0 and bss["sh_size"] == 0x1000

    # (b) Fixture with 8192-byte input alignment!
    (d / "layout2.s").write_text(r'''
.section .text,"ax",@progbits
.globl _start
.p2align 13
_start:
  ret
.section .data,"aw",@progbits
.p2align 13
.quad 0x12345678
.section .note.GNU-stack,"",@progbits
''')
    subprocess.run([CC, "-c", d / "layout2.s", "-o", d / "layout2.o"], check=True)
    r = run_cmd([NPKLD, "-static", "-o", str(d / "l2"), str(d / "layout2.o")])
    assert r.returncode == 0, f"layout2 link failed: {r.stderr}"
    audit(d / "l2", "StaticExec")
    e2 = elf_audit.ElfFile((d / "l2").read_bytes(), str(d / "l2"))
    t2 = e2.section_by_name(".text")
    d2 = e2.section_by_name(".data")
    assert (t2["sh_addr"] % 8192) == 0 and (d2["sh_addr"] % 8192) == 0
    for lp in [p for p in e2.phdrs if p["p_type"] == elf_audit.PT_LOAD]:
        assert (lp["p_offset"] % lp["p_align"]) == (lp["p_vaddr"] % lp["p_align"])

    # (c) Fixture with .bss.rel.ro (already verified in at12/app — check PT_GNU_RELRO covers .bss.rel.ro!)
    e_at12 = elf_audit.ElfFile((td / "at12/app").read_bytes(), str(td / "at12/app"))
    brr = e_at12.section_by_name(".bss.rel.ro")
    assert brr is not None and brr["sh_size"] > 0, "expected .bss.rel.ro in at12/app"
    r_at12 = [p for p in e_at12.phdrs if p["p_type"] == elf_audit.PT_GNU_RELRO][0]
    assert brr["sh_addr"] >= r_at12["p_vaddr"] and (brr["sh_addr"] + brr["sh_size"]) <= (r_at12["p_vaddr"] + r_at12["p_memsz"])
    print("AT-14 pass: four-load geometry (.tbss 0-advance, RELRO page-end, 8192B align, .bss.rel.ro) + 6-file constructor priority order")


def test_at16(td: pathlib.Path):
    d = td / "at16"
    d.mkdir()
    # Runtime W^X / RELRO / RO protection test:
    # Child processes try to write to: (1) GOT entry, (2) RELRO variable, (3) .rodata string -> each SIGSEGV at exact si_addr!
    # (4) Writing to .data adjacent to RELRO succeeds!
    (d / "prot.c").write_text(r'''
#define _GNU_SOURCE
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

extern void * _GLOBAL_OFFSET_TABLE_[];
static int dummy_target = 1;
int * const relro_var = &dummy_target;   // goes in .data.rel.ro under -fPIE!
const char ro_str[] = "immutable_rodata_string";
int rw_data = 10;

static volatile uintptr_t g_fault_addr = 0;

static void segv_handler(int sig, siginfo_t *info, void *uctx) {
    (void)sig; (void)uctx;
    uintptr_t got = (uintptr_t)info->si_addr;
    if (got == g_fault_addr) _exit(77);
    _exit(88);
}

static int test_write_must_fault(void *addr) {
    pid_t pid = fork();
    if (pid == 0) {
        g_fault_addr = (uintptr_t)addr;
        struct sigaction sa = {0};
        sa.sa_sigaction = segv_handler;
        sa.sa_flags = SA_SIGINFO;
        sigaction(SIGSEGV, &sa, NULL);
        *(volatile unsigned char *)addr = 0x42;
        _exit(11); // should never reach here!
    }
    int status = 0;
    waitpid(pid, &status, 0);
    return WIFEXITED(status) && WEXITSTATUS(status) == 77;
}

int main(void) {
    // 1. Write to GOT (.got.plt under -z now is inside RELRO!)
    if (!test_write_must_fault((void *)&_GLOBAL_OFFSET_TABLE_[0])) {
        fprintf(stderr, "GOT write did NOT fault at exact addr!\n");
        return 1;
    }
    // 2. Write to .data.rel.ro variable
    if (!test_write_must_fault((void *)&relro_var)) {
        fprintf(stderr, "RELRO var write did NOT fault at exact addr!\n");
        return 2;
    }
    // 3. Write to .rodata string
    if (!test_write_must_fault((void *)&ro_str[0])) {
        fprintf(stderr, "RODATA write did NOT fault at exact addr!\n");
        return 3;
    }
    // 4. Write to .data adjacent to RELRO MUST succeed
    rw_data = 999;
    if (rw_data != 999) return 4;
    printf("AT16_PROT_OK\n");
    return 0;
}
''')
    subprocess.run([CC, "-fPIE", "-O2", "-c", d / "prot.c", "-o", d / "prot.o"], check=True)
    r = link_c_exe(d / "prot", [d / "prot.o"], mode="PieExec", extra_flags=["-z", "relro", "-z", "now"])
    assert r.returncode == 0, f"AT-16 link failed: {r.stderr}"
    audit(d / "prot", "PieExec", ["-z", "relro", "-z", "now"])
    rr = run_cmd([str(d / "prot")])
    assert rr.returncode == 0 and rr.stdout.strip() == "AT16_PROT_OK", (
        f"AT-16 runtime check failed: rc={rr.returncode} out={rr.stdout!r} err={rr.stderr!r}"
    )
    print("AT-16 pass: runtime SIGSEGV at exact si_addr for GOT, .data.rel.ro, and .rodata; .data write succeeds")


def test_at17(td: pathlib.Path):
    d = td / "at17"
    d.mkdir()
    # Generate a shared library exporting 1,000 functions + versioned foo@V1 & foo@@V2 + hidden local symbol!
    lines = []
    for i in range(1000):
        lines.append(f"int exp_sym_{i:04d}(void) {{ return {i + 1000}; }}")
    lines.append("int hidden_internal_fn(void) { return -1; }")
    lines.append("int foo_v1(void) { return 1; }")
    lines.append("int foo_v2(void) { return 2; }")
    lines.append('__asm__(".symver foo_v1, foo@V1");')
    lines.append('__asm__(".symver foo_v2, foo@@V2");')
    (d / "biglib.c").write_text("\n".join(lines) + "\n")
    (d / "biglib.ver").write_text("""
V1 {
  global:
    exp_sym_*;
    foo;
  local:
    hidden_internal_fn;
    foo_v1;
    foo_v2;
    *;
};
V2 {
  global:
    foo;
} V1;
""")
    subprocess.run([CC, "-fPIC", "-O2", "-c", d / "biglib.c", "-o", d / "biglib.o"], check=True)
    r = run_cmd([NPKLD, "-shared", "-soname", "libbig1000.so",
                 f"--version-script={d / 'biglib.ver'}",
                 "-o", str(d / "libbig1000.so"),
                 CRT_I, CRTBS, str(d / "biglib.o"), *LIB_DIRS, "-lc", CRTES, CRT_N])
    assert r.returncode == 0, f"AT-17 libbig1000.so link failed: {r.stderr}"
    audit(d / "libbig1000.so", "SharedDso", [f"--version-script={d / 'biglib.ver'}"])

    # Driver using dlopen, dlsym, dlvsym on all 1,000 exports + 1,000 absent names + V1/V2 + hidden!
    (d / "dltest.c").write_text(r'''
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>

int main(int argc, char **argv) {
    void *h = dlopen(argv[1], RTLD_NOW);
    if (!h) { fprintf(stderr, "dlopen failed: %s\n", dlerror()); return 1; }
    char name[64];
    for (int i = 0; i < 1000; i++) {
        snprintf(name, sizeof(name), "exp_sym_%04d", i);
        int (*fn)(void) = (int (*)(void))dlsym(h, name);
        if (!fn) { fprintf(stderr, "dlsym missing %s\n", name); return 2; }
        if (fn() != i + 1000) { fprintf(stderr, "wrong val for %s\n", name); return 3; }
    }
    for (int i = 0; i < 1000; i++) {
        snprintf(name, sizeof(name), "absent_sym_%04d", i);
        if (dlsym(h, name) != NULL) { fprintf(stderr, "false hit %s\n", name); return 4; }
    }
    if (dlsym(h, "hidden_internal_fn") != NULL) { fprintf(stderr, "hidden symbol leaked!\n"); return 5; }
    int (*f_def)(void) = (int (*)(void))dlsym(h, "foo");
    int (*f_v1)(void) = (int (*)(void))dlvsym(h, "foo", "V1");
    int (*f_v2)(void) = (int (*)(void))dlvsym(h, "foo", "V2");
    if (!f_def || !f_v1 || !f_v2) { fprintf(stderr, "versioned lookup failed: def=%p v1=%p v2=%p\n", (void*)f_def, (void*)f_v1, (void*)f_v2); return 6; }
    if (f_def() != 2 || f_v1() != 1 || f_v2() != 2) { fprintf(stderr, "versioned vals: %d %d %d\n", f_def(), f_v1(), f_v2()); return 7; }
    dlclose(h);
    printf("AT17_OK:1000:V1=%d:V2=%d\n", 1, 2);
    return 0;
}
''')
    subprocess.run([CC, "-fPIE", "-O2", "-c", d / "dltest.c", "-o", d / "dltest.o"], check=True)
    r = link_c_exe(d / "dltest", [d / "dltest.o"], mode="PieExec")
    assert r.returncode == 0, f"AT-17 dltest link failed: {r.stderr}"
    audit(d / "dltest", "PieExec")
    rr = run_cmd([str(d / "dltest"), str(d / "libbig1000.so")])
    assert rr.returncode == 0 and rr.stdout.strip() == "AT17_OK:1000:V1=1:V2=2", (
        f"AT-17 run failed: rc={rr.returncode} out={rr.stdout!r} err={rr.stderr!r}"
    )
    print("AT-17 pass: 1,000 exports + 1,000 non-exports + foo@V1/foo@@V2 + hidden local verified by dlopen/dlsym/dlvsym & audit")


def test_at18(td: pathlib.Path):
    d = td / "at18"
    d.mkdir()
    # C++ exception unwind + glibc backtrace() with --gc-sections dropping dead functions!
    (d / "unwind.cpp").write_text(r'''
#include <execinfo.h>
#include <cstdio>
#include <cstring>
#include <stdexcept>

__attribute__((noinline, visibility("hidden"))) int dead_func_alpha(int x) { return x + 111; }
__attribute__((noinline, visibility("hidden"))) int dead_func_beta(int x) { return x + 222; }

static bool saw_f1 = false, saw_f2 = false, saw_f3 = false;

extern "C" __attribute__((noinline)) int level3(int x) {
    void *bt[32];
    int n = backtrace(bt, 32);
    char **syms = backtrace_symbols(bt, n);
    for (int i = 0; i < n; i++) {
        if (strstr(syms[i], "level1")) saw_f1 = true;
        if (strstr(syms[i], "level2")) saw_f2 = true;
        if (strstr(syms[i], "level3")) saw_f3 = true;
    }
    if (x > 0) throw std::runtime_error("boom_from_level3");
    return x;
}

extern "C" __attribute__((noinline)) int level2(int x) {
    volatile int k = level3(x + 1);
    return k + 1;
}

extern "C" __attribute__((noinline)) int level1(int x) {
    volatile int k = level2(x + 1);
    return k + 1;
}

int main() {
    bool caught = false;
    try {
        level1(1);
    } catch (const std::runtime_error &e) {
        if (strcmp(e.what(), "boom_from_level3") == 0) caught = true;
    }
    if (!caught || !saw_f1 || !saw_f2 || !saw_f3) {
        fprintf(stderr, "unwind fail: caught=%d f1=%d f2=%d f3=%d\n", caught, saw_f1, saw_f2, saw_f3);
        return 1;
    }
    printf("AT18_UNWIND_OK\n");
    return 0;
}
''')
    subprocess.run([CXX, "-fPIE", "-O2", "-ffunction-sections", "-fdata-sections",
                    "-c", d / "unwind.cpp", "-o", d / "unwind.o"], check=True)
    r = link_c_exe(d / "unwind_app", [d / "unwind.o"], mode="PieExec",
                   extra_flags=["--gc-sections", "-E"],
                   extra_libs=["-lstdc++", "-lm"])
    assert r.returncode == 0, f"AT-18 link failed: {r.stderr}"
    audit(d / "unwind_app", "PieExec", ["--gc-sections", "-E"])
    # Verify dead functions were actually dropped!
    nm_out = run_cmd(["readelf", "-sW", str(d / "unwind_app")]).stdout
    assert "dead_func_alpha" not in nm_out and "dead_func_beta" not in nm_out, "dead functions not GC'd!"
    rr = run_cmd([str(d / "unwind_app")])
    assert rr.returncode == 0 and rr.stdout.strip() == "AT18_UNWIND_OK", (
        f"AT-18 run failed: rc={rr.returncode} out={rr.stdout!r} err={rr.stderr!r}"
    )

    # Also test a hand-crafted 64-bit long-form (0xFFFFFFFF + 8B length) .eh_frame record!
    (d / "long_eh.s").write_text(r'''
.text
.globl _start
.type _start, @function
_start:
  mov $60, %eax
  xor %edi, %edi
  syscall
.Lend:

.section .eh_frame,"a",@unwind
.Lcie:
  .long 0xffffffff
  .quad .Lcie_end - .Lcie_id
.Lcie_id:
  .long 0
  .byte 1
  .asciz "zR"
  .uleb128 1
  .sleb128 -8
  .byte 16
  .uleb128 1
  .byte 0x1b
  .p2align 3
.Lcie_end:

.Lfde:
  .long 0xffffffff
  .quad .Lfde_end - .Lfde_id
.Lfde_id:
  .long .Lfde_id - .Lcie
  .long _start - .
  .long .Lend - _start
  .uleb128 0
  .p2align 3
.Lfde_end:
  .long 0
.section .note.GNU-stack,"",@progbits
''')
    subprocess.run([CC, "-c", d / "long_eh.s", "-o", d / "long_eh.o"], check=True)
    r = run_cmd([NPKLD, "-static", "--eh-frame-hdr", "-o", str(d / "long_eh"), str(d / "long_eh.o")])
    assert r.returncode == 0, f"AT-18 long_eh link failed: {r.stderr}"
    audit(d / "long_eh", "StaticExec")
    rr = run_cmd([str(d / "long_eh")])
    assert rr.returncode == 0, f"long_eh run failed: {rr.returncode}"
    print("AT-18 pass: C++ exception + backtrace() unwind with --gc-sections + .eh_frame_hdr + 64-bit long-form .eh_frame")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        test_at12(td)
        test_at13(td)
        test_at14(td)
        test_at16(td)
        test_at17(td)
        test_at18(td)
    print("ALL STAGE 3 GATES (AT-12, AT-13, AT-14, AT-16, AT-17, AT-18) PASSED!")


if __name__ == "__main__":
    main()
