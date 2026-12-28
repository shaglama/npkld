#!/usr/bin/env python3
"""Stage 5 Oracle: Loader (lazy & LD_BIND_NOW=1), C++ exceptions, backtrace(),
GDB debug-info line/variable check, and dlopen() TLS models (doc 04 §3, WP-38)."""

import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
NPKLD = str(ROOT / "build/npkld")
AUDIT = str(ROOT / "tests/elf_audit.py")
LLVM_BIN = os.environ.get("LLVM_BIN", "/usr/lib/llvm-20/bin")
CC = os.path.join(LLVM_BIN, "clang")
CXX = os.path.join(LLVM_BIN, "clang++")


def crt(name: str) -> str:
    return subprocess.check_output(["gcc", f"-print-file-name={name}"], text=True).strip()


CRT_I, CRT_N = crt("crti.o"), crt("crtn.o")
SCRT1 = crt("Scrt1.o")
CRTBS, CRTES = crt("crtbeginS.o"), crt("crtendS.o")
GCC_DIR = os.path.dirname(CRTBS)
LIB_DIRS = [f"-L{GCC_DIR}", "-L/usr/lib/x86_64-linux-gnu", "-L/lib/x86_64-linux-gnu"]


def run_cmd(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def link_pie(out, objs, extra_flags=None, extra_libs=None, rpath=None):
    cmd = [NPKLD, "--eh-frame-hdr", "--hash-style=gnu", "-m", "elf_x86_64",
           "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2", "-pie"]
    if rpath:
        cmd += ["-rpath", str(rpath)]
    cmd += list(extra_flags or []) + ["-o", str(out), SCRT1, CRT_I, CRTBS]
    cmd += [str(o) for o in objs] + LIB_DIRS + list(extra_libs or [])
    cmd += ["-lc", "-lgcc", "--as-needed", "-lgcc_s", "--no-as-needed", CRTES, CRT_N]
    return run_cmd(cmd)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)

        # 1. C++ exceptions + backtrace() across 3 functions, tested both WITH and WITHOUT --gc-sections,
        #    and run under BOTH -z lazy (default & LD_BIND_NOW=1) and -z now!
        (td / "exc.cpp").write_text(r'''
#include <execinfo.h>
#include <cstdio>
#include <cstring>
#include <stdexcept>

__attribute__((noinline, visibility("hidden"))) int drop_me(int x) { return x * 7; }

static bool seen1 = false, seen2 = false, seen3 = false;

extern "C" __attribute__((noinline)) int fn_three(int v) {
    void *bt[32];
    int n = backtrace(bt, 32);
    char **s = backtrace_symbols(bt, n);
    for (int i = 0; i < n; i++) {
        if (strstr(s[i], "fn_one")) seen1 = true;
        if (strstr(s[i], "fn_two")) seen2 = true;
        if (strstr(s[i], "fn_three")) seen3 = true;
    }
    if (v > 0) throw std::runtime_error("caught_3");
    return v;
}
extern "C" __attribute__((noinline)) int fn_two(int v) { volatile int r = fn_three(v + 1); return r + 1; }
extern "C" __attribute__((noinline)) int fn_one(int v) { volatile int r = fn_two(v + 1); return r + 1; }

int main() {
    bool ok = false;
    try { fn_one(10); }
    catch (const std::runtime_error &e) { ok = (strcmp(e.what(), "caught_3") == 0); }
    if (!ok || !seen1 || !seen2 || !seen3) return 1;
    printf("EXC_BT_OK\n");
    return 0;
}
''')
        subprocess.run([CXX, "-fPIE", "-O2", "-ffunction-sections", "-c", td / "exc.cpp", "-o", td / "exc.o"], check=True)
        for label, extra in [
            ("gc_now", ["--gc-sections", "-E", "-z", "now"]),
            ("gc_lazy", ["--gc-sections", "-E", "-z", "lazy"]),
            ("nogc_now", ["-E", "-z", "now"]),
        ]:
            out = td / f"exc_{label}"
            r = link_pie(out, [td / "exc.o"], extra_flags=extra, extra_libs=["-lstdc++", "-lm"])
            assert r.returncode == 0, f"{label} link failed: {r.stderr}"
            syms = run_cmd(["readelf", "-sW", str(out)]).stdout
            if "--gc-sections" in extra:
                assert "drop_me" not in syms
            else:
                assert "drop_me" in syms
            for env_extra in ({}, {"LD_BIND_NOW": "1"}):
                rr = run_cmd([str(out)], env=dict(os.environ, **env_extra))
                assert rr.returncode == 0 and rr.stdout.strip() == "EXC_BT_OK", f"{label} failed: {rr.returncode} {rr.stderr}"

        # 2. GDB line & variable test with DWARF preserved (including --gc-sections tombstones!)
        (td / "dbg.c").write_text(
            "/* line 1 */\n"
            "#include <stdio.h>\n"
            "__attribute__((noinline, visibility(\"hidden\"))) int unused_dbg_fn(int z) { return z + 99; }\n"
            "__attribute__((noinline)) int compute_answer(int a, int b) {\n"
            "    int target_var = a * 10 + b;\n"
            "    return target_var + 1;\n"  # line 6!
            "}\n"
            "int main(void) {\n"
            "    int res = compute_answer(4, 2);\n"
            "    printf(\"%d\\n\", res);\n"
            "    return 0;\n"
            "}\n"
        )
        subprocess.run([CC, "-fPIE", "-g", "-O0", "-ffunction-sections", "-c", td / "dbg.c", "-o", td / "dbg.o"], check=True)
        r = link_pie(td / "dbg_app", [td / "dbg.o"], extra_flags=["--gc-sections"])
        assert r.returncode == 0, f"dbg_app link failed: {r.stderr}"
        assert run_cmd(["python3", AUDIT, str(td / "dbg_app"), "--mode", "PieExec", "--arg=--gc-sections"]).returncode == 0
        gdb_r = run_cmd([
            "gdb", "-q", "-batch",
            "-ex", f"break {td / 'dbg.c'}:6",
            "-ex", "run",
            "-ex", "print target_var",
            "-ex", "continue",
            str(td / "dbg_app"),
        ])
        assert gdb_r.returncode == 0, f"gdb failed: {gdb_r.stderr}"
        assert "$1 = 42" in gdb_r.stdout, f"GDB did not print expected target_var=42:\n{gdb_r.stdout}\n{gdb_r.stderr}"

        # 3. dlopen() of shared libraries covering GD, LD, and IE TLS models under lazy and LD_BIND_NOW=1!
        for model in ("global-dynamic", "local-dynamic", "initial-exec"):
            (td / f"dl_{model}.c").write_text(f'''
static __thread int __attribute__((tls_model("{model}"), aligned(16))) tls_x = 1234;
int read_tls(int delta) {{ tls_x += delta; return tls_x; }}
''')
            subprocess.run([CC, "-fPIC", "-O2", "-c", td / f"dl_{model}.c", "-o", td / f"dl_{model}.o"], check=True)
            so = td / f"libdl_{model}.so"
            r = run_cmd([NPKLD, "-shared", "-soname", so.name, "-o", str(so),
                         CRT_I, CRTBS, str(td / f"dl_{model}.o"), *LIB_DIRS, "-lc", CRTES, CRT_N])
            assert r.returncode == 0, f"{so} link failed: {r.stderr}"
            assert run_cmd(["python3", AUDIT, str(so), "--mode", "SharedDso"]).returncode == 0

        (td / "dl_host.c").write_text(r'''
#include <dlfcn.h>
#include <stdio.h>
int main(int argc, char **argv) {
    for (int i = 1; i < argc; i++) {
        void *h = dlopen(argv[i], RTLD_NOW);
        if (!h) { fprintf(stderr, "dlopen %s failed: %s\n", argv[i], dlerror()); return 1; }
        int (*fn)(int) = (int (*)(int))dlsym(h, "read_tls");
        if (!fn) { fprintf(stderr, "dlsym failed\n"); return 2; }
        if (fn(6) != 1240 || fn(10) != 1250) return 3;
        dlclose(h);
    }
    printf("DLOPEN_TLS_ALL_OK\n");
    return 0;
}
''')
        subprocess.run([CC, "-fPIE", "-O2", "-c", td / "dl_host.c", "-o", td / "dl_host.o"], check=True)
        assert link_pie(td / "dl_host", [td / "dl_host.o"]).returncode == 0
        sos = [str(td / f"libdl_{m}.so") for m in ("global-dynamic", "local-dynamic", "initial-exec")]
        for env_extra in ({}, {"LD_BIND_NOW": "1"}):
            rr = run_cmd([str(td / "dl_host"), *sos], env=dict(os.environ, **env_extra))
            assert rr.returncode == 0 and rr.stdout.strip() == "DLOPEN_TLS_ALL_OK", f"dl_host failed: {rr.returncode} {rr.stderr}"

    print("unwind_dlopen pass: C++ exceptions + backtrace (lazy/LD_BIND_NOW=1/GC) + GDB DWARF line/var ($1=42) + dlopen GD/LD/IE TLS")


if __name__ == "__main__":
    main()
