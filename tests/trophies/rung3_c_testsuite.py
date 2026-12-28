#!/usr/bin/env python3
"""Target Ladder Rung 3: All 220 programs of c-testsuite through npkcee --ld-path=npkld.

Tests -O0 and -O2 across:
  - glibc: -pie, -no-pie, -static
  - musl 1.2.5 (local ~/.local/musl): -pie, -no-pie, -static
With poisoned PATH proving ONLY npkld performed linking.
"""

from concurrent.futures import ProcessPoolExecutor
import glob
import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (
    ROOT, REPOS, NPKLD, NPKCEE, LLVM_BIN, MUSL_LIB, MUSL_INC,
    make_poison_linker_dir, poisoned_env,
)

SUITE_DIR = REPOS / "npkcee/build/suites/c-testsuite/tests/single-exec"


def run_glibc_batch(args_tuple):
    files, opt, link_flag, poison_dir, work_base = args_tuple
    env = poisoned_env(pathlib.Path(poison_dir), {"NPKCEE_LLVM": LLVM_BIN})
    wdir = pathlib.Path(work_base) / f"g_{os.getpid()}"
    wdir.mkdir(parents=True, exist_ok=True)
    out = str(wdir / "prog")

    passed = 0
    fails = []
    for f in files:
        exp = pathlib.Path(f + ".expected").read_bytes()
        cmd = [NPKCEE, f"--ld-path={NPKLD}", "-w", opt, link_flag, f, "-lm", "-o", out]
        r = subprocess.run(cmd, cwd=str(wdir), env=env, capture_output=True, timeout=30)
        if r.returncode != 0:
            fails.append((os.path.basename(f), f"compile/link rc={r.returncode}: {r.stderr.decode(errors='replace')[:200]}"))
            continue
        rr = subprocess.run([out], cwd=str(wdir), env=env, capture_output=True, timeout=10)
        if rr.returncode != 0 or rr.stdout != exp:
            fails.append((os.path.basename(f), f"run rc={rr.returncode} out={rr.stdout!r} != exp={exp!r}"))
            continue
        passed += 1
    return passed, fails


def run_musl_batch(args_tuple):
    files, opt, link_flag, poison_dir, work_base, gcc_dir = args_tuple
    env = poisoned_env(pathlib.Path(poison_dir), {"NPKCEE_LLVM": LLVM_BIN})
    wdir = pathlib.Path(work_base) / f"m_{os.getpid()}"
    wdir.mkdir(parents=True, exist_ok=True)
    obj = str(wdir / "prog.o")
    out = str(wdir / "prog")
    musl_ld = str(MUSL_LIB / "libc.so")

    passed = 0
    fails = []
    for f in files:
        exp = pathlib.Path(f + ".expected").read_bytes()
        pic_fl = "-fno-pie" if link_flag in ("-no-pie", "-static") else "-fPIE"
        # Compile with npkcee using local musl headers (no system musl needed!)
        c_cmd = [NPKCEE, "-w", opt, pic_fl, "-nostdinc", "-isystem", str(MUSL_INC),
                 "-isystem", str(REPOS / "npkcee/include"), "-c", f, "-o", obj]
        rc = subprocess.run(c_cmd, cwd=str(wdir), env=env, capture_output=True, timeout=30)
        if rc.returncode != 0:
            fails.append((os.path.basename(f), f"musl compile rc={rc.returncode}: {rc.stderr.decode(errors='replace')[:200]}"))
            continue

        # Link with npkld against local musl 1.2.5 CRT & libc!
        if link_flag == "-static":
            l_cmd = [NPKLD, "--hash-style=gnu", "--eh-frame-hdr", "-m", "elf_x86_64", "-static",
                     "-o", out, str(MUSL_LIB / "crt1.o"), str(MUSL_LIB / "crti.o"),
                     f"{gcc_dir}/crtbeginT.o", obj,
                     f"-L{MUSL_LIB}", f"-L{gcc_dir}",
                     "--start-group", "-lgcc", "-lgcc_eh", "-lc", "-lm", "--end-group",
                     f"{gcc_dir}/crtend.o", str(MUSL_LIB / "crtn.o")]
        elif link_flag == "-pie":
            l_cmd = [NPKLD, "--hash-style=gnu", "--eh-frame-hdr", "-m", "elf_x86_64",
                     "-pie", "-dynamic-linker", musl_ld,
                     "-o", out, str(MUSL_LIB / "Scrt1.o"), str(MUSL_LIB / "crti.o"),
                     f"{gcc_dir}/crtbeginS.o", obj,
                     f"-L{MUSL_LIB}", f"-L{gcc_dir}", "-rpath", str(MUSL_LIB),
                     "-lc", "-lgcc", f"{gcc_dir}/crtendS.o", str(MUSL_LIB / "crtn.o")]
        else:  # -no-pie
            l_cmd = [NPKLD, "--hash-style=gnu", "--eh-frame-hdr", "-m", "elf_x86_64",
                     "-dynamic-linker", musl_ld,
                     "-o", out, str(MUSL_LIB / "crt1.o"), str(MUSL_LIB / "crti.o"),
                     f"{gcc_dir}/crtbegin.o", obj,
                     f"-L{MUSL_LIB}", f"-L{gcc_dir}", "-rpath", str(MUSL_LIB),
                     "-lc", "-lgcc", f"{gcc_dir}/crtend.o", str(MUSL_LIB / "crtn.o")]

        rl = subprocess.run(l_cmd, cwd=str(wdir), env=env, capture_output=True, timeout=30)
        if rl.returncode != 0:
            fails.append((os.path.basename(f), f"musl link rc={rl.returncode}: {rl.stderr.decode(errors='replace')[:200]}"))
            continue
        rr = subprocess.run([out], cwd=str(wdir), env=env, capture_output=True, timeout=10)
        if rr.returncode != 0 or rr.stdout != exp:
            fails.append((os.path.basename(f), f"musl run rc={rr.returncode} out={rr.stdout!r} != exp={exp!r}"))
            continue
        passed += 1
    return passed, fails


def main():
    files = sorted(glob.glob(str(SUITE_DIR / "*.c")))
    assert len(files) >= 220, f"expected 220 c-testsuite files, found {len(files)}"
    workers = min(16, os.cpu_count() or 4)
    gcc_dir = os.path.dirname(subprocess.check_output(["gcc", "-print-file-name=crtbeginS.o"], text=True).strip())

    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        pdir = make_poison_linker_dir(td)

        # glibc matrix: 220 programs x (-O0, -O2) x (-pie, -no-pie, -static)
        for opt in ("-O0", "-O2"):
            for lf in ("-pie", "-no-pie", "-static"):
                chunk = max(1, (len(files) + workers - 1) // workers)
                batches = [(files[i:i + chunk], opt, lf, str(pdir), str(td)) for i in range(0, len(files), chunk)]
                tot = 0
                all_f = []
                with ProcessPoolExecutor(max_workers=workers) as ex:
                    for p, fl in ex.map(run_glibc_batch, batches):
                        tot += p
                        all_f.extend(fl)
                if all_f:
                    print(f"RUNG 3 FAIL [glibc {opt} {lf}]: {len(all_f)}/{len(files)} failed; first 5:", file=sys.stderr)
                    for x in all_f[:5]:
                        print(" ", x, file=sys.stderr)
                    sys.exit(1)
                print(f"  [Rung 3] glibc {opt} {lf:7s}: {tot}/{len(files)} passed")

        # musl 1.2.5 matrix: 220 programs x (-O0, -O2) x (-pie, -no-pie, -static)
        assert (MUSL_LIB / "libc.so").exists(), "local musl not installed under ~/.local/musl"
        for opt in ("-O0", "-O2"):
            for lf in ("-pie", "-no-pie", "-static"):
                chunk = max(1, (len(files) + workers - 1) // workers)
                batches = [(files[i:i + chunk], opt, lf, str(pdir), str(td), gcc_dir) for i in range(0, len(files), chunk)]
                tot = 0
                all_f = []
                with ProcessPoolExecutor(max_workers=workers) as ex:
                    for p, fl in ex.map(run_musl_batch, batches):
                        tot += p
                        all_f.extend(fl)
                if all_f:
                    print(f"RUNG 3 FAIL [musl {opt} {lf}]: {len(all_f)}/{len(files)} failed; first 5:", file=sys.stderr)
                    for x in all_f[:5]:
                        print(" ", x, file=sys.stderr)
                    sys.exit(1)
                print(f"  [Rung 3] musl  {opt} {lf:7s}: {tot}/{len(files)} passed")

    print(f"RUNG 3 PASS: all {len(files)} c-testsuite programs x 12 configs (glibc+musl, -O0/-O2, -pie/-no-pie/-static) = {len(files)*12}/{len(files)*12}")


if __name__ == "__main__":
    main()
