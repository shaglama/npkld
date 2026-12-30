#!/usr/bin/env python3
"""Target Ladder Rung 6: The whole native chain — npkc, npkcee, and noom!

- npkc linked by npkld alone compiles a Nitpick program cleanly
- npkcee + npkcee_core linked by npkld alone pass npkcee's compiler checks
- noom (both pure-Nitpick noom-npk compiled by npkld-linked npkc AND ISO C17
  noom-c compiled by npkld-linked npkcee, both linked by npkld alone!) run
  720 tics in bit-for-bit frame-for-frame lockstep (hashes.tsv, final.ppm, demo.wav)
- Separate window-test line: ../noom/tests/test_x11_mock_server.py on both binaries!
"""

import os
import pathlib
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import (
    ROOT, REPOS, NPKLD, AUDIT, LLVM_BIN,
    make_poison_linker_dir, poisoned_env, run_cmd,
)

NPKCEE_DIR = REPOS / "npkcee"
NOOM_DIR = REPOS / "noom"


def end_of_the_tour() -> str:
    """How 720 tics of the game end, as its own README says. That changes with the game."""
    said = re.search(r"final_act=\d+ awakened=\d+ complete=\d+ secrets=\d+ journals=\d+ digest=[0-9a-f]{16}",
                     (NOOM_DIR / "README.md").read_text())
    assert said, "the README of noom doesn't say how its tour of 720 tics ends"
    return "tics=720 " + said.group()


def main():
    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        pdir = make_poison_linker_dir(td)
        env = poisoned_env(pdir, {"LLVM_BIN": LLVM_BIN, "NPKCEE_LLVM": LLVM_BIN})

        # 1. Link npkc from pinned .nitpick/build/npkc.o + npkrt.o using ONLY npkld!
        npkrt = str(ROOT / ".nitpick/build/npkrt.o")
        npkc_o = ROOT / ".nitpick/build/npkc.o"
        assert npkc_o.exists(), "pinned .nitpick/build/npkc.o missing"
        npkc_by_npkld = td / "npkc_by_npkld"
        r1 = run_cmd([NPKLD, "-static", "-o", str(npkc_by_npkld), str(npkc_o), npkrt], env=env)
        assert r1.returncode == 0, f"npkc link failed: {r1.stderr}"
        assert run_cmd(["python3", AUDIT, str(npkc_by_npkld), "--mode", "StaticExec", "--arg=-static"], env=env).returncode == 0
        # Verify npkld-linked npkc compiles seed.npk and links with npkld!
        seed_ll = td / "seed.ll"
        seed_o = td / "seed.o"
        seed_bin = td / "seed"
        assert run_cmd([str(npkc_by_npkld), "--extra-picky=no-wildx",
                        str(ROOT / "tests/seed/seed.npk"), "-o", str(seed_ll)], env=env).returncode == 0
        assert run_cmd([os.path.join(LLVM_BIN, "llc"), "-O2", "-filetype=obj",
                        str(seed_ll), "-o", str(seed_o)], env=env).returncode == 0
        assert run_cmd([NPKLD, "-static", "-o", str(seed_bin), str(seed_o), npkrt], env=env).returncode == 0
        rs = run_cmd([str(seed_bin)], env=env)
        assert rs.returncode == 0 and rs.stdout == (ROOT / "tests/seed/expected.txt").read_text()
        print(f"  [Rung 6a] npkc linked by npkld ({npkc_by_npkld.stat().st_size} bytes) compiled seed.npk -> linked by npkld -> exact match")

        # 2. Link npkcee and npkcee_core from ../npkcee/build/*.o using ONLY npkld!
        #    npkcee expects its own headers at $NPKCEE_HOME/../include (symlinked read-only).
        nc_root = td / "npkcee_root"
        nc_dir = nc_root / "build"
        nc_dir.mkdir(parents=True)
        os.symlink(str(NPKCEE_DIR / "include"), str(nc_root / "include"))
        nc_rt = str(NPKCEE_DIR / ".nitpick/build/npkrt.o")
        npkcee_bin = nc_dir / "npkcee"
        npkcee_core_bin = nc_dir / "npkcee_core"
        assert run_cmd([NPKLD, "-static", "-o", str(npkcee_bin),
                        str(NPKCEE_DIR / "build/npkcee.o"), nc_rt], env=env).returncode == 0
        assert run_cmd([NPKLD, "-static", "-o", str(npkcee_core_bin),
                        str(NPKCEE_DIR / "build/npkcee_core.o"), nc_rt], env=env).returncode == 0
        assert run_cmd(["python3", AUDIT, str(npkcee_bin), "--mode", "StaticExec", "--arg=-static"], env=env).returncode == 0
        assert run_cmd(["python3", AUDIT, str(npkcee_core_bin), "--mode", "StaticExec", "--arg=-static"], env=env).returncode == 0

        nc_env = dict(env, NPKCEE_HOME=str(nc_dir), NPKCEE_LLVM=LLVM_BIN)
        # Smoke test npkld-linked npkcee + npkcee_core + npkld on a C program!
        hello_c = td / "h.c"
        hello_c.write_text('#include <stdio.h>\nint main(void){printf("NATIVE_CHAIN_OK\\n");return 0;}\n')
        hello_exe = td / "h"
        rh = run_cmd([str(npkcee_bin), f"--ld-path={NPKLD}", "-O2", str(hello_c), "-o", str(hello_exe)], env=nc_env)
        assert rh.returncode == 0, f"npkld-linked npkcee failed: {rh.stderr}"
        rhe = run_cmd([str(hello_exe)], env=nc_env)
        assert rhe.returncode == 0 and rhe.stdout.strip() == "NATIVE_CHAIN_OK"
        print(f"  [Rung 6b] npkcee ({npkcee_bin.stat().st_size}B) + npkcee_core ({npkcee_core_bin.stat().st_size}B) linked by npkld alone -> compiled & linked C cleanly")

        # 3. Build BOTH noom-npk (pure Nitpick via npkld-linked npkc + npkld) AND
        #    noom-c-npkcee (ISO C17 via npkld-linked npkcee + npkld) in private temp dir!
        noom_b = td / "noom_build"
        noom_b.mkdir()
        noom_ll = noom_b / "noom_npk.ll"
        noom_bc = noom_b / "noom_npk.opt.bc"
        noom_o = noom_b / "noom_npk.o"
        noom_npk_bin = noom_b / "noom-npk"
        assert run_cmd([str(npkc_by_npkld), "--extra-picky=no-wildx",
                        str(NOOM_DIR / "npk/src/main.npk"), "-o", str(noom_ll)], env=env).returncode == 0
        assert run_cmd([os.path.join(LLVM_BIN, "opt"), "-O2", str(noom_ll), "-o", str(noom_bc)], env=env).returncode == 0
        assert run_cmd([os.path.join(LLVM_BIN, "llc"), "-O2", "-filetype=obj", "-relocation-model=static",
                        str(noom_bc), "-o", str(noom_o)], env=env).returncode == 0
        assert run_cmd([NPKLD, "-static", "-o", str(noom_npk_bin), str(noom_o), npkrt], env=env).returncode == 0
        assert run_cmd(["python3", AUDIT, str(noom_npk_bin), "--mode", "StaticExec", "--arg=-static"], env=env).returncode == 0

        c_srcs = [
            str(NOOM_DIR / "c/src" / name)
            for name in ("fixed_math.c", "assets_proc.c", "world_maps.c", "sim_game.c",
                         "render_25d.c", "audio_synth.c", "demo_lump.c", "x11_linux.c", "main.c")
        ]
        noom_c_bin = noom_b / "noom-c-npkcee"
        rnc = run_cmd([str(npkcee_bin), f"--ld-path={NPKLD}", "-std=c17", "-O2",
                       f"-I{NOOM_DIR / 'c/include'}", *c_srcs, "-o", str(noom_c_bin)], env=nc_env)
        assert rnc.returncode == 0, f"noom-c-npkcee build failed: {rnc.stderr}"
        assert run_cmd(["python3", AUDIT, str(noom_c_bin), "--mode", "PieExec"], env=env).returncode == 0

        # Run 720-tic Director's Cut lockstep across BOTH binaries!
        for tag, bpath in (("npk", noom_npk_bin), ("c", noom_c_bin)):
            ed = noom_b / f"run_{tag}"
            (ed / "ppms").mkdir(parents=True)
            ro = run_cmd([
                str(bpath), "--headless", "--demo", "--bench",
                "--dump-ppm", str(ed / "final.ppm"),
                "--dump-ppm-dir", str(ed / "ppms"),
                "--dump-wav", str(ed / "demo.wav"),
                "--trace-hashes", str(ed / "hashes.tsv"),
            ], env=env, timeout=60)
            assert ro.returncode == 0, f"noom-{tag} run failed: {ro.stderr}"
            assert end_of_the_tour() in ro.stdout, (
                f"noom-{tag} unexpected summary: {ro.stdout}"
            )
            print(f"  [Rung 6c-{tag}] {ro.stdout.strip()}")

        assert (noom_b / "run_npk/hashes.tsv").read_bytes() == (noom_b / "run_c/hashes.tsv").read_bytes()
        assert (noom_b / "run_npk/final.ppm").read_bytes() == (noom_b / "run_c/final.ppm").read_bytes()
        assert (noom_b / "run_npk/demo.wav").read_bytes() == (noom_b / "run_c/demo.wav").read_bytes()
        print("  [Rung 6c] noom 720-tic lockstep: noom-npk == noom-c-npkcee (0 bytes diff across 720 tics, PPM, WAV)")

        # Separate window test line (doc 04 §4): AF_UNIX X11 mock server on BOTH binaries!
        rx11 = run_cmd(["python3", str(NOOM_DIR / "tests/test_x11_mock_server.py"),
                        str(noom_npk_bin), str(noom_c_bin)], env=env, timeout=60)
        assert rx11.returncode == 0, f"noom X11 window test failed:\n{rx11.stdout}\n{rx11.stderr}"
        print("  [Rung 6d - window test] noom AF_UNIX X11 mock server passed on BOTH noom-npk and noom-c-npkcee")

    print("RUNG 6 PASS: entire native chain (npkc + npkcee + npkcee_core + noom-npk & noom-c-npkcee + X11 window test) linked by npkld alone!")


if __name__ == "__main__":
    main()
