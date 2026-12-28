#!/usr/bin/env python3
"""Target Ladder Rung 5: npkcee's 8 real C programs built & tested via npkcee --ld-path=npkld.

Programs (doc 04 §4):
  1. QOI (qoi_there_and_back matches Clang)
  2. xxHash (sanity_test -> OK)
  3. LZ4 (fuzzer -i100 -s1 & frametest -i500 -s1)
  4. Lua (full testes/all.lua -> final OK)
  5. SQLite (sqlite3 query diff vs Clang + fuzzcheck fuzzdata{1,2,3,5}.db -> 0 errors)
  6. zlib (./configure --static && make test -> zlib test OK)
  7. libpng (pngvalid --standard on npkld-built libpng.a + libz.a -> PASS: pngvalid)
  8. chibicc (3-stage self-hosting C compiler -> stage2/test/vla.exe)

All builds happen in a private temp directory (../npkcee is strictly read-only),
with a poisoned ld/ld.lld PATH proving ONLY npkld performed linking!
"""

from concurrent.futures import ThreadPoolExecutor
import glob
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (
    ROOT, REPOS, NPKLD, NPKCEE, LLVM_BIN,
    make_poison_linker_dir, poisoned_env, make_npkcee_wrapper, run_cmd,
)

NPKCEE_DIR = REPOS / "npkcee"
SUITES = NPKCEE_DIR / "build/suites"
SQLITE_GEN = NPKCEE_DIR / "build/projects/sqlite-source"


def compile_parallel(cc_bin, flags, srcs, out_dir, env):
    out_dir.mkdir(parents=True, exist_ok=True)

    def one(f):
        o = str(out_dir / (os.path.basename(f)[:-2] + ".o"))
        r = run_cmd([str(cc_bin), "-w", *flags, "-c", str(f), "-o", o], env=env)
        assert r.returncode == 0, f"compile {f} failed:\n{r.stderr[:1000]}"
        return o

    with ThreadPoolExecutor(max_workers=8) as ex:
        return list(ex.map(one, srcs))


def run_qoi(td, cc, env):
    d = td / "qoi"
    d.mkdir()
    src = NPKCEE_DIR / "tests/projects/qoi_there_and_back.c"
    r1 = run_cmd([str(cc), "-w", "-O2", f"-I{SUITES / 'qoi'}", str(src), "-o", str(d / "qoi_npk")], env=env)
    assert r1.returncode == 0, f"qoi build failed: {r1.stderr}"
    # Reference digest from clang-20 (outside poisoned PATH, reference only)
    ref = run_cmd([os.path.join(LLVM_BIN, "clang"), "-w", "-O2", f"-I{SUITES / 'qoi'}", str(src), "-o", str(d / "qoi_ref")])
    assert ref.returncode == 0
    o_npk = run_cmd([str(d / "qoi_npk")], env=env)
    o_ref = run_cmd([str(d / "qoi_ref")])
    assert o_npk.returncode == 0 and o_npk.stdout == o_ref.stdout and len(o_npk.stdout.strip()) > 0
    print(f"  [Rung 5.1] QOI: pass ({o_npk.stdout.strip()})")


def run_xxhash(td, cc, env):
    d = td / "xxhash"
    d.mkdir()
    r = run_cmd([str(cc), "-w", "-O2", f"-I{SUITES / 'xxhash'}",
                 str(SUITES / "xxhash/tests/sanity_test.c"), "-o", str(d / "test")], env=env)
    assert r.returncode == 0, f"xxhash build failed: {r.stderr}"
    rr = run_cmd([str(d / "test")], env=env)
    assert rr.returncode == 0 and "OK" in (rr.stdout + rr.stderr), f"xxhash failed: {rr.returncode} {rr.stdout} {rr.stderr}"
    print("  [Rung 5.2] xxHash: pass (sanity_test OK)")


def run_lz4(td, cc, env):
    d = td / "lz4"
    L = SUITES / "lz4"
    srcs = (
        sorted(glob.glob(str(L / "lib/*.c")))
        + [str(L / "tests/fuzzer.c"), str(L / "tests/frametest.c"),
           str(L / "tests/loremOut.c"), str(L / "programs/lorem.c")]
    )
    compile_parallel(cc, ["-O2", f"-I{L}/lib", f"-I{L}/programs", f"-I{L}/tests", "-DXXH_NAMESPACE=LZ4_"], srcs, d, env)
    r1 = run_cmd([str(cc), *[str(d / f"{x}.o") for x in ("fuzzer", "lorem", "loremOut", "lz4", "lz4hc", "xxhash")],
                  "-o", str(d / "fuzzer")], env=env)
    assert r1.returncode == 0, f"lz4 fuzzer link failed: {r1.stderr}"
    r2 = run_cmd([str(cc), *[str(d / f"{x}.o") for x in ("frametest", "lorem", "loremOut", "lz4", "lz4hc", "lz4frame", "lz4file", "xxhash")],
                  "-o", str(d / "frametest")], env=env)
    assert r2.returncode == 0, f"lz4 frametest link failed: {r2.stderr}"
    t1 = run_cmd([str(d / "fuzzer"), "-i100", "-s1"], env=env)
    assert t1.returncode == 0 and "ratio with dict" in (t1.stdout + t1.stderr), f"lz4 fuzzer fail: {t1.stderr}"
    t2 = run_cmd([str(d / "frametest"), "-i500", "-s1"], env=env)
    assert t2.returncode == 0 and "All tests completed" in (t2.stdout + t2.stderr), f"lz4 frametest fail: {t2.stderr}"
    print("  [Rung 5.3] LZ4: pass (fuzzer -i100 + frametest -i500)")


def run_lua(td, cc, env):
    d = td / "lua"
    L = SUITES / "lua"
    srcs = [f for f in sorted(glob.glob(str(L / "l*.c")))
            if not os.path.basename(f).startswith(("ltests", "onelua"))]
    objs = compile_parallel(cc, ["-O2", "-std=gnu99", "-DLUA_USE_LINUX", "-DLUA_COMPAT_5_3"], srcs, d, env)
    rl = run_cmd([str(cc), *objs, "-o", str(d / "lua"), "-Wl,-E", "-lm", "-ldl"], env=env)
    assert rl.returncode == 0, f"lua link failed: {rl.stderr}"
    shutil.copytree(L / "testes", d / "testes")
    rt = subprocess.run(["sh", "-c", 'ulimit -s unlimited && exec ../lua -e"_U=true" all.lua'],
                        cwd=str(d / "testes"), env=env, capture_output=True, text=True, timeout=180)
    assert rt.returncode == 0 and "final OK" in rt.stdout, f"lua all.lua failed: rc={rt.returncode}\n{rt.stdout[-500:]}\n{rt.stderr[-500:]}"
    print("  [Rung 5.4] Lua: pass (full testes/all.lua -> final OK)")


def run_sqlite(td, cc, env):
    d = td / "sqlite"
    d.mkdir()
    S = SUITES / "sqlite"
    assert (SQLITE_GEN / "sqlite3.c").exists(), "sqlite3.c missing in ../npkcee/build/projects/sqlite-source"
    with_fl = ["-DSQLITE_ENABLE_FTS5", "-DSQLITE_ENABLE_RTREE", "-DSQLITE_ENABLE_MATH_FUNCTIONS",
               "-DSQLITE_ENABLE_DBSTAT_VTAB", "-DSQLITE_ENABLE_DESERIALIZE"]
    r1 = run_cmd([str(cc), "-w", "-O2", *with_fl, str(SQLITE_GEN / "sqlite3.c"), str(SQLITE_GEN / "shell.c"),
                  "-lm", "-o", str(d / "sqlite")], env=env)
    assert r1.returncode == 0, f"sqlite build failed: {r1.stderr[:1000]}"
    sql_in = (NPKCEE_DIR / "tests/projects/sqlite.sql").read_text()
    rq = subprocess.run([str(d / "sqlite")], input=sql_in, capture_output=True, text=True, env=env, timeout=60)
    assert rq.returncode == 0 and rq.stdout == (SQLITE_GEN / "clang.txt").read_text(), "sqlite output differs from Clang"

    # Build & run fuzzcheck!
    mk_txt = (S / "main.mk").read_text()
    defs = sorted({m.group(1) for m in re.finditer(r"^  (-DSQLITE_[A-Z0-9_=]*)", mk_txt, re.M)
                   if "DEBUG" not in m.group(1) and "DEPRECATED" not in m.group(1)})
    fsrcs = [
        S / "test/fuzzcheck.c", S / "test/ossfuzz.c", S / "test/fuzzinvariants.c", S / "test/vt02.c",
        S / "ext/recover/sqlite3recover.c", S / "ext/recover/dbdata.c",
        S / "ext/misc/percentile.c", S / "ext/misc/randomjson.c",
        SQLITE_GEN / "sqlite3.c",
    ]
    fobjs = compile_parallel(cc, ["-O2", *defs, f"-I{SQLITE_GEN}", f"-I{S}/ext/recover", f"-I{S}/test"], fsrcs, d / "fc", env)
    rf = run_cmd([str(cc), *fobjs, "-lm", "-lpthread", "-o", str(d / "fuzzcheck")], env=env)
    assert rf.returncode == 0, f"sqlite fuzzcheck link failed: {rf.stderr[:1000]}"
    dbs = [str(S / f"test/fuzzdata{k}.db") for k in (1, 2, 3, 5)]
    rfc = run_cmd([str(d / "fuzzcheck"), *dbs], env=env, timeout=180)
    assert rfc.returncode == 0 and "0 errors" in rfc.stdout, f"sqlite fuzzcheck failed: {rfc.returncode}\n{rfc.stdout[-500:]}\n{rfc.stderr[-500:]}"
    print("  [Rung 5.5] SQLite: pass (CLI query diff == Clang + fuzzcheck fuzzdata1,2,3,5 -> 0 errors)")


def run_zlib_and_libpng(td, cc, env):
    # zlib
    zd = td / "zlib"
    shutil.copytree(SUITES / "zlib", zd)
    z_env = dict(env, CC=str(cc))
    r1 = run_cmd(["sh", "-c", f'CC="{cc}" ./configure --static && make -j8 && make test'], cwd=str(zd), env=z_env)
    assert r1.returncode == 0 and "zlib test OK" in (r1.stdout + r1.stderr), f"zlib failed:\n{r1.stdout[-500:]}\n{r1.stderr[-500:]}"
    print("  [Rung 5.6] zlib: pass (configure --static && make test -> zlib test OK)")

    # libpng (linked against our npkld-built libz.a!)
    pd = td / "libpng"
    pd.mkdir()
    r2 = run_cmd([
        "cmake",
        f"-DCMAKE_C_COMPILER={cc}",
        f"-DZLIB_INCLUDE_DIR={zd}",
        f"-DZLIB_LIBRARY={zd / 'libz.a'}",
        "-DPNG_SHARED=OFF",
        str(SUITES / "libpng"),
    ], cwd=str(pd), env=env)
    assert r2.returncode == 0, f"libpng cmake failed:\n{r2.stdout[-500:]}\n{r2.stderr[-500:]}"
    r3 = run_cmd(["make", "-j8", "png_static"], cwd=str(pd), env=env)
    assert r3.returncode == 0, f"libpng make failed:\n{r3.stdout[-500:]}\n{r3.stderr[-500:]}"
    r4 = run_cmd([str(cc), "-w", "-O2", f"-I{pd}", f"-I{zd}", f"-I{SUITES / 'libpng'}",
                  str(SUITES / "libpng/contrib/libtests/pngvalid.c"),
                  str(pd / "libpng.a"), str(zd / "libz.a"), "-lm", "-o", str(pd / "pngvalid")], env=env)
    assert r4.returncode == 0, f"libpng pngvalid link failed: {r4.stderr}"
    r5 = run_cmd([str(pd / "pngvalid"), "--standard"], env=env, timeout=120)
    assert r5.returncode == 0 and "PASS: pngvalid" in r5.stdout, f"pngvalid failed: {r5.returncode} {r5.stdout[-300:]}"
    print("  [Rung 5.7] libpng: pass (pngvalid --standard on npkld-built libpng.a + libz.a -> PASS)")


def run_chibicc(td, cc, env):
    cd = td / "chibicc"
    shutil.copytree(SUITES / "chibicc", cd, ignore=shutil.ignore_patterns(".git"))
    # chibicc itself invokes `ld` and `as -c` (binutils 2.46 treats -c as --compress-debug-sections;
    # npkld refuses SHF_COMPRESSED per doc 01 §1.1). Route `ld` directly to OUR npkld while keeping
    # ld.lld/ld.bfd/ld.gold/ld.mold poisoned, and disable DWARF compression in GNU as.
    cbin = td / "chibicc_bin"
    cbin.mkdir()
    os.symlink(NPKLD, str(cbin / "ld"))
    os.symlink(str(cc), str(cbin / "cc"))
    as_w = cbin / "as"
    as_w.write_text('#!/bin/sh\nexec /usr/bin/as "$@" --nocompress-debug-sections\n')
    as_w.chmod(0o755)
    c_env = dict(env, PATH=f"{cbin}:{env['PATH']}")
    r = run_cmd(["make", "-C", str(cd), "-j8", f"CC={cc}", "test-all"], env=c_env, timeout=240)
    assert r.returncode == 0 and "stage2/test/vla.exe" in (r.stdout + r.stderr), (
        f"chibicc failed: rc={r.returncode}\n{r.stdout[-800:]}\n{r.stderr[-800:]}"
    )
    print("  [Rung 5.8] chibicc: pass (3-stage self-hosting C compiler -> stage2/test/vla.exe, all linked by npkld)")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        pdir = make_poison_linker_dir(td)
        env = poisoned_env(pdir, {"NPKCEE_LLVM": LLVM_BIN, "LLVM_BIN": LLVM_BIN})
        cc = make_npkcee_wrapper(td, "cc_npkld", extra_flags=["-w", "-O2"])

        run_qoi(td, cc, env)
        run_xxhash(td, cc, env)
        run_lz4(td, cc, env)
        run_lua(td, cc, env)
        run_sqlite(td, cc, env)
        run_zlib_and_libpng(td, cc, env)
        run_chibicc(td, cc, env)

    print("RUNG 5 PASS: all 8 real C programs (QOI, xxHash, LZ4, Lua, SQLite+fuzzcheck, zlib, libpng, chibicc 3-stage) built & passed with npkld")


if __name__ == "__main__":
    main()
