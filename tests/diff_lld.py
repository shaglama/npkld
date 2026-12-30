#!/usr/bin/env python3
"""AT-24: 5,000 seeded differential link jobs comparing npkld against ld.lld 20.1.8 (doc 04 §3).

    diff_lld.py [--first N] [--count N] [--workers N] [--keep]

The jobs are numbered, and a number always gives the same one. With --keep the inputs stay,
and the commands of a job that fails can be repeated.

In every fourth job npkld joins some of the inputs with -r first. That must change nothing,
whichever linker goes on with the object. In every third, the objects of the archives stand
between --start-lib and --end-lib instead, which must change nothing either. In every fifth,
unless it asks for -s, both linkers keep the relocations. The audit looks at the tables of all
that npkld makes. In two of seven, both linkers fold equal functions.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
import os
import pathlib
import random
import shlex
import shutil
import subprocess
import sys
import tempfile

import elf_audit
from tool_paths import LLVM_BIN, NPKLD

ROOT = pathlib.Path(__file__).resolve().parents[1]
CC = os.path.join(LLVM_BIN, "clang")
LLD = os.path.join(LLVM_BIN, "ld.lld")
AR = os.path.join(LLVM_BIN, "llvm-ar")


def crt(name: str) -> str:
    return subprocess.check_output(["gcc", f"-print-file-name={name}"], text=True).strip()


CRT_I, CRT_N = crt("crti.o"), crt("crtn.o")
SCRT1, CRT1 = crt("Scrt1.o"), crt("crt1.o")
CRTBS, CRTES = crt("crtbeginS.o"), crt("crtendS.o")
CRTB, CRTE = crt("crtbegin.o"), crt("crtend.o")
GCC_DIR = os.path.dirname(CRTBS)
LIB_DIRS = [f"-L{GCC_DIR}", "-L/usr/lib/x86_64-linux-gnu", "-L/lib/x86_64-linux-gnu"]


def build_pool(pool_dir: pathlib.Path) -> dict:
    """Compile a rich reusable pool of ET_REL objects, archives, and shared libraries."""
    pool = {}

    def compile_c(name: str, code: str, pic: bool = True, extra=None) -> str:
        cpath = pool_dir / f"{name}.c"
        opath = pool_dir / f"{name}.o"
        cpath.write_text(code)
        fl = ["-fPIE" if pic else "-fno-pie", "-O2", "-ffunction-sections", "-fdata-sections"] + (extra or [])
        subprocess.run([CC, *fl, "-c", str(cpath), "-o", str(opath)], check=True)
        return str(opath)

    # Parameterized main drivers (PIE and PDE) that print computed values & pointer equalities
    for pic_tag, is_pic in (("pie", True), ("pde", False)):
        pool[f"main_{pic_tag}"] = compile_c(f"main_{pic_tag}", r'''
#include <stdio.h>
extern int val_a(void);
extern int val_b(void);
extern int val_c(void);
extern int common_var;
extern int weak_opt(void) __attribute__((weak));
extern const char *merged_s1(void);
extern const char *merged_s2(void);
int main(void) {
    int w = weak_opt ? weak_opt() : -1;
    printf("V:%d:%d:%d:%d:%d:%d\n", val_a(), val_b(), val_c(), common_var, w,
           merged_s1()[0] == merged_s2()[0] ? 1 : 0);
    return 0;
}
''', pic=is_pic)

        # Strong/weak definitions of val_a (values 10, 20, 30)
        for v in (10, 20, 30):
            pool[f"a_strong_{v}_{pic_tag}"] = compile_c(f"a_s_{v}_{pic_tag}", f"int val_a(void){{return {v};}}\n", pic=is_pic)
            pool[f"a_weak_{v}_{pic_tag}"] = compile_c(f"a_w_{v}_{pic_tag}", f"__attribute__((weak)) int val_a(void){{return {v};}}\n", pic=is_pic)
        # val_b with TLS, SHF_MERGE strings, and dead functions for --gc-sections
        for v in (1, 2, 3, 4):
            pool[f"b_strong_{v}_{pic_tag}"] = compile_c(
                f"b_s_{v}_{pic_tag}",
                f'static __thread int tb = {v * 7};\n'
                f'int dead_b_{v}(void){{return 999;}}\n'
                f'int val_b(void){{return tb;}}\n'
                f'const char *merged_s1(void){{return "hello_merge_world";}}\n',
                pic=is_pic,
            )
            pool[f"c_strong_{v}_{pic_tag}"] = compile_c(
                f"c_s_{v}_{pic_tag}",
                f'int common_var;\n'
                f'int val_c(void){{return {v * 11};}}\n'
                f'const char *merged_s2(void){{return "hello_merge_world";}}\n',
                pic=is_pic, extra=["-fcommon"],
            )
        # Strong initialized common_var override (value 55) and weak_opt providers (values 77, 88)
        pool[f"common_init_55_{pic_tag}"] = compile_c(f"ci55_{pic_tag}", "int common_var = 55;\n", pic=is_pic)
        pool[f"wopt_77_{pic_tag}"] = compile_c(f"w77_{pic_tag}", "int weak_opt(void){return 77;}\n", pic=is_pic)
        pool[f"wopt_88_{pic_tag}"] = compile_c(f"w88_{pic_tag}", "__attribute__((weak)) int weak_opt(void){return 88;}\n", pic=is_pic)
        # Unresolved ref object (for guaranteed link-error jobs)
        pool[f"undef_ref_{pic_tag}"] = compile_c(f"uref_{pic_tag}", "extern int does_not_exist_xyz(void);\nint pull_u(void){return does_not_exist_xyz();}\n", pic=is_pic)
        pool[f"use_undef_{pic_tag}"] = compile_c(f"uuse_{pic_tag}", "extern int does_not_exist_xyz(void);\nint val_a(void){return does_not_exist_xyz();}\n", pic=is_pic)

    # Archives for val_a (lazy extraction)
    pool["members"] = {}
    for pic_tag in ("pie", "pde"):
        for v in (10, 20, 30):
            ap = pool_dir / f"liba_{v}_{pic_tag}.a"
            subprocess.run([AR, "rcs", str(ap), pool[f"a_strong_{v}_{pic_tag}"]], check=True)
            pool[f"arc_a_{v}_{pic_tag}"] = str(ap)
            pool["members"][str(ap)] = pool[f"a_strong_{v}_{pic_tag}"]
        ap_w = pool_dir / f"libw_77_{pic_tag}.a"
        subprocess.run([AR, "rcs", str(ap_w), pool[f"wopt_77_{pic_tag}"]], check=True)
        pool[f"arc_w_77_{pic_tag}"] = str(ap_w)
        pool["members"][str(ap_w)] = pool[f"wopt_77_{pic_tag}"]

    # Shared library providing val_a = 99 (linked with ld.lld so both linkers share identical input .so)
    so_o = compile_c("so_a99", "int val_a(void){return 99;}\n", pic=True, extra=["-fPIC"])
    so_p = pool_dir / "liba99.so"
    subprocess.run([CC, "-fuse-ld=lld", "-shared", "-Wl,-soname,liba99.so", so_o, "-o", str(so_p)], check=True)
    pool["so_a99"] = str(so_p)
    pool["pool_dir"] = str(pool_dir)
    return pool


def make_job(idx: int, pool: dict) -> dict:
    """Deterministic seeded generator producing link inputs + exact predicted outcome."""
    rng = random.Random(0x4E504B4C + idx)
    is_pie = rng.choice([True, False])
    pt = "pie" if is_pie else "pde"
    gc = rng.choice([True, False])
    bind_now = rng.choice([True, False])
    strip = rng.choice([True, False])
    export_dyn = rng.choice([True, False])
    as_needed = rng.choice([True, False])

    objs = [pool[f"main_{pt}"]]
    b_v = rng.choice([1, 2, 3, 4])
    c_v = rng.choice([1, 2, 3, 4])
    objs.append(pool[f"b_strong_{b_v}_{pt}"])
    objs.append(pool[f"c_strong_{c_v}_{pt}"])

    # Decide common_var value
    if rng.random() < 0.45:
        objs.append(pool[f"common_init_55_{pt}"])
        exp_common = 55
    else:
        exp_common = 0

    # Decide weak_opt value
    w_choice = rng.choice(["none", "strong77", "weak88", "arc77_no_extract"])
    if w_choice == "none":
        exp_w = -1
    elif w_choice == "strong77":
        objs.append(pool[f"wopt_77_{pt}"])
        exp_w = 77
    elif w_choice == "weak88":
        objs.append(pool[f"wopt_88_{pt}"])
        exp_w = 88
    else:
        # Archive after weak undef ref must NOT be extracted!
        objs.append(pool[f"arc_w_77_{pt}"])
        exp_w = -1

    # Decide val_a scenario (including deliberate duplicate & undefined error cases!)
    scen = rng.choice([
        "strong", "weak", "strong_over_weak", "weak_over_weak", "arc",
        "strong_beats_arc", "shared_99", "strong_beats_shared",
        "dup_strong_error", "undef_error",
    ])
    should_link = True
    exp_a = 0
    uses_so = False

    if scen == "strong":
        v = rng.choice([10, 20, 30])
        objs.append(pool[f"a_strong_{v}_{pt}"])
        exp_a = v
    elif scen == "weak":
        v = rng.choice([10, 20, 30])
        objs.append(pool[f"a_weak_{v}_{pt}"])
        exp_a = v
    elif scen == "strong_over_weak":
        v1, v2 = rng.sample([10, 20, 30], 2)
        if rng.choice([True, False]):
            objs.extend([pool[f"a_weak_{v1}_{pt}"], pool[f"a_strong_{v2}_{pt}"]])
        else:
            objs.extend([pool[f"a_strong_{v2}_{pt}"], pool[f"a_weak_{v1}_{pt}"]])
        exp_a = v2
    elif scen == "weak_over_weak":
        v1, v2 = rng.sample([10, 20, 30], 2)
        objs.extend([pool[f"a_weak_{v1}_{pt}"], pool[f"a_weak_{v2}_{pt}"]])
        exp_a = v1  # first weak wins!
    elif scen == "arc":
        v = rng.choice([10, 20, 30])
        objs.append(pool[f"arc_a_{v}_{pt}"])
        exp_a = v
    elif scen == "strong_beats_arc":
        v1, v2 = rng.sample([10, 20, 30], 2)
        objs.extend([pool[f"a_strong_{v1}_{pt}"], pool[f"arc_a_{v2}_{pt}"]])
        exp_a = v1
    elif scen == "shared_99":
        uses_so = True
        exp_a = 99
    elif scen == "strong_beats_shared":
        v = rng.choice([10, 20, 30])
        objs.append(pool[f"a_strong_{v}_{pt}"])
        uses_so = True
        exp_a = v
    elif scen == "dup_strong_error":
        v1, v2 = rng.sample([10, 20, 30], 2)
        objs.extend([pool[f"a_strong_{v1}_{pt}"], pool[f"a_strong_{v2}_{pt}"]])
        should_link = False
    elif scen == "undef_error":
        objs.append(pool[f"use_undef_{pt}"])
        should_link = False

    flags = ["--eh-frame-hdr", "--hash-style=gnu", "-m", "elf_x86_64",
             "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2"]
    if is_pie:
        flags.append("-pie")
    if gc:
        flags.append("--gc-sections")
    if idx % 7 in (2, 5):
        flags.append("--icf=all" if idx % 7 == 2 else "--icf=safe")
    flags += ["-z", "now" if bind_now else "lazy"]
    if strip:
        flags.append("-s")
    elif idx % 5 == 2:
        flags.append("--emit-relocs")
    if export_dyn:
        flags.append("-E")
    if uses_so:
        flags += ["-rpath", pool["pool_dir"]]

    c1, cb, ce = (SCRT1, CRTBS, CRTES) if is_pie else (CRT1, CRTB, CRTE)
    tail = list(LIB_DIRS)
    if uses_so:
        if as_needed:
            tail += ["--as-needed", f"-L{pool['pool_dir']}", "-la99", "--no-as-needed"]
        else:
            tail += [f"-L{pool['pool_dir']}", "-la99"]
    tail += ["-lc", "-lgcc", "--as-needed", "-lgcc_s", "--no-as-needed", ce, CRT_N]

    return {
        "idx": idx,
        "scen": scen,
        "flags": flags,
        "head": [c1, CRT_I, cb],
        "objs": objs,
        "tail": tail,
        "members": pool["members"] if idx % 3 == 1 else {},
        "should_link": should_link,
        "expect_out": f"V:{exp_a}:{b_v * 7}:{c_v * 11}:{exp_common}:{exp_w}:1" if should_link else None,
    }


def without_archives(arguments: list, members: dict) -> list:
    """The same with the object of each archive, for those whose object is known."""
    out = []
    for a in arguments:
        out += ["--start-lib", members[a], "--end-lib"] if a in members else [a]
    return out


def commands(job: dict, joined: str) -> tuple:
    """A command that joins some of the inputs, or none, and the arguments of the link after it."""
    join, link = join_first(job, joined)
    return without_archives(join, job["members"]), without_archives(link, job["members"])


def join_first(job: dict, out: str) -> tuple:
    inputs = job["head"] + job["objs"]
    if job["idx"] % 4 != 3 or not job["should_link"]:
        return [], [*job["flags"], *inputs, *job["tail"]]
    rng = random.Random(job["idx"])
    first, stop = sorted(rng.sample(range(len(inputs) + 1), 2))
    if any(name.endswith(".a") for name in inputs[first:stop]):
        first = 0  # what an archive has to add depends on all the inputs before it
    options = rng.choice([[], ["-x"], ["-S"], ["--build-id"], ["--force-group-allocation"]])
    return ([NPKLD, "-r", *options, "-o", out, *inputs[first:stop]],
            [*job["flags"], *inputs[:first], out, *inputs[stop:], *job["tail"]])


def run_batch(args_tuple):
    batch_jobs, work_base = args_tuple
    pid = os.getpid()
    wdir = pathlib.Path(work_base) / f"w_{pid}"
    wdir.mkdir(parents=True, exist_ok=True)
    out_npk = str(wdir / "out_npk")
    out_lld = str(wdir / "out_lld")
    joined = str(wdir / "joined.o")

    passed = 0
    failures = []
    for job in batch_jobs:
        join, common = commands(job, joined)
        if join:
            r = subprocess.run(join, capture_output=True, text=True)
            if r.returncode or r.stderr:
                failures.append((job["idx"], job["scen"], f"npkld -r failed ({r.returncode}): {r.stderr[:160]}"))
                continue
        r_npk = subprocess.run([NPKLD, "-o", out_npk] + common, capture_output=True, text=True)
        r_lld = subprocess.run([LLD, "-o", out_lld] + common, capture_output=True, text=True)

        if not job["should_link"]:
            if r_npk.returncode != 1 or "NPKLD-" not in r_npk.stderr:
                failures.append((job["idx"], job["scen"], f"npkld expected exit 1+diag, got {r_npk.returncode}: {r_npk.stderr[:120]}"))
                continue
            if r_lld.returncode == 0:
                failures.append((job["idx"], job["scen"], "lld unexpectedly linked error job"))
                continue
            passed += 1
        else:
            if r_npk.returncode != 0:
                failures.append((job["idx"], job["scen"], f"npkld link failed ({r_npk.returncode}): {r_npk.stderr[:160]}"))
                continue
            if r_lld.returncode != 0:
                failures.append((job["idx"], job["scen"], f"lld link failed ({r_lld.returncode}): {r_lld.stderr[:160]}"))
                continue
            # Run both executables and compare against generator's expected output!
            # (Run output for every job when idx % 5 == 0 or all jobs — fast enough to run ALL 5,000!)
            e_npk = subprocess.run([out_npk], capture_output=True, text=True)
            e_lld = subprocess.run([out_lld], capture_output=True, text=True)
            if e_npk.returncode != 0 or e_npk.stdout.strip() != job["expect_out"]:
                failures.append((job["idx"], job["scen"], f"npkld run={e_npk.returncode} {e_npk.stdout.strip()!r} != want {job['expect_out']!r}"))
                continue
            if e_lld.returncode != 0 or e_lld.stdout.strip() != job["expect_out"]:
                failures.append((job["idx"], job["scen"], f"lld run={e_lld.returncode} {e_lld.stdout.strip()!r} != want {job['expect_out']!r}"))
                continue
            checks = elf_audit.check_tables(elf_audit.ElfFile(pathlib.Path(out_npk).read_bytes(), out_npk))
            wrong = [check for check in checks if check["result"] == "Failed" or (
                "--emit-relocs" in job["flags"] and check["name"] == "KeptRelocations" and check["result"] != "Passed")]
            if wrong:
                failures.append((job["idx"], job["scen"], f"the audit finds {str(wrong)[:300]}"))
                continue
            passed += 1
    return passed, failures


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--first", type=int, default=0, help="the number of the first job")
    ap.add_argument("--count", type=int, default=5000)
    ap.add_argument("--workers", type=int, default=min(16, os.cpu_count() or 4))
    ap.add_argument("--keep", action="store_true", help="keep the directory with the inputs")
    args = ap.parse_args()

    td = pathlib.Path(tempfile.mkdtemp())
    try:
        pool_dir = td / "pool"
        pool_dir.mkdir()
        work_dir = td / "work"
        work_dir.mkdir()

        pool = build_pool(pool_dir)
        jobs = [make_job(i, pool) for i in range(args.first, args.first + args.count)]
        chunk = max(1, (len(jobs) + args.workers - 1) // args.workers)
        batches = [(jobs[i:i + chunk], str(work_dir)) for i in range(0, len(jobs), chunk)]

        total_pass = 0
        all_fail = []
        with ProcessPoolExecutor(max_workers=args.workers) as ex:
            for p, f in ex.map(run_batch, batches):
                total_pass += p
                all_fail.extend(f)

        if all_fail:
            print(f"AT-24 FAIL: {len(all_fail)}/{args.count} failed; first 10:", file=sys.stderr)
            by_number = {job["idx"]: job for job in jobs}
            for item in all_fail[:10]:
                print(" ", item, file=sys.stderr)
                if args.keep:
                    join, link = commands(by_number[item[0]], str(td / "joined.o"))
                    for command in (join, [NPKLD, "-o", str(td / "out"), *link]):
                        if command:
                            print("   ", shlex.join(command), file=sys.stderr)
            sys.exit(1)
        print(f"AT-24 pass: {total_pass}/{args.count} seeded differential link+run jobs match generator & ld.lld 20.1.8 (0 failures)")
    finally:
        if args.keep:
            print(f"the inputs are in {td}")
        else:
            shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    main()
