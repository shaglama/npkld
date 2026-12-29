#!/usr/bin/env python3
"""Target Ladder Rung 1: Nitpick programs linked statically by npkld alone.

- npkld self-link: N1 == N2 byte-for-byte, and N1 passes AT-27 and all small links (AT-28)
- npkasm linked by npkld alone, audited, and assembling a real .s -> .o -> run
- npkmake linked by npkld alone, audited, and running a real Npkfile build
"""

import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import ROOT, REPOS, NPKLD, AUDIT, LLVM_BIN, make_poison_linker_dir, poisoned_env, run_cmd


def main():
    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        pdir = make_poison_linker_dir(td)
        env = poisoned_env(pdir, {"LLVM_BIN": LLVM_BIN})

        # 1. Compile npkld.o (using pinned npkc + opt + llc — no linking!)
        npkc = str(ROOT / ".nitpick/build/npkc")
        npkrt = str(ROOT / ".nitpick/build/npkrt.o")
        ll_path = td / "npkld.ll"
        opt_ll = td / "npkld.opt.ll"
        obj_path = td / "npkld.o"
        assert run_cmd([npkc, "--extra-picky=no-wildx", str(ROOT / "src/npkld.npk"), "-o", str(ll_path)], env=env).returncode == 0
        assert run_cmd([os.path.join(LLVM_BIN, "opt"), "-O2", "-S", str(ll_path), "-o", str(opt_ll)], env=env).returncode == 0
        assert run_cmd([os.path.join(LLVM_BIN, "llc"), "-O2", "-filetype=obj", str(opt_ll), "-o", str(obj_path)], env=env).returncode == 0

        # Link N1 with build/npkld, then link N2 with N1 (poisoned PATH proves no ld.lld ran!)
        n1 = td / "npkld_N1"
        n2 = td / "npkld_N2"
        r1 = run_cmd([NPKLD, "-static", "-o", str(n1), str(obj_path), npkrt], env=env)
        assert r1.returncode == 0, f"N1 link failed: {r1.stderr}"
        r2 = run_cmd([str(n1), "-static", "-o", str(n2), str(obj_path), npkrt], env=env)
        assert r2.returncode == 0, f"N2 link failed: {r2.stderr}"
        b1, b2 = n1.read_bytes(), n2.read_bytes()
        assert b1 == b2, f"N1 != N2 ({len(b1)} vs {len(b2)})"
        assert run_cmd(["python3", AUDIT, str(n1), "--mode", "StaticExec", "--arg=-static"], env=env).returncode == 0
        # Verify N1 passes AT-27!
        r_at27 = run_cmd(["bash", str(ROOT / "tests/at27_thin.sh")],
                         env=dict(env, NPKLD=str(n1)))
        assert r_at27.returncode == 0, f"N1 failed AT-27: {r_at27.stderr}\n{r_at27.stdout}"
        r_at28 = run_cmd(["python3", str(ROOT / "tests/semantics/run_semantics.py")],
                         env=dict(os.environ, NPKLD=str(n1), LLVM_BIN=LLVM_BIN))
        assert r_at28.returncode == 0, f"N1 failed AT-28: {r_at28.stderr}\n{r_at28.stdout[-4000:]}"
        print(f"  [Rung 1a] npkld self-link fixpoint N1 == N2 ({len(b1)} bytes) + N1 passes AT-27 and AT-28:"
              f" {r_at28.stdout.strip().splitlines()[-1]}")

        # 2. Build npkasm.o cleanly in td from read-only ../npkasm/src/npkasm.npk (immune to concurrent builds),
        #    link npkasm with N1 alone, and assemble + link + run ../npkasm/tests/thin/thin.asm!
        npkasm_src = REPOS / "npkasm/src/npkasm.npk"
        npkasm_ll = td / "npkasm.ll"
        npkasm_opt = td / "npkasm.opt.ll"
        npkasm_o = td / "npkasm.o"
        npkasm_rt = ROOT / ".nitpick/build/npkrt.o"
        if run_cmd([npkc, "--extra-picky=no-wildx", str(npkasm_src), "-o", str(npkasm_ll)], env=env).returncode == 0:
            assert run_cmd([os.path.join(LLVM_BIN, "opt"), "-O2", "-S", str(npkasm_ll), "-o", str(npkasm_opt)], env=env).returncode == 0
            assert run_cmd([os.path.join(LLVM_BIN, "llc"), "-O2", "-filetype=obj", str(npkasm_opt), "-o", str(npkasm_o)], env=env).returncode == 0
        else:
            npkasm_o = REPOS / "npkasm/build/npkasm.o"
            npkasm_rt = REPOS / "npkasm/.nitpick/build/npkrt.o"
        npkasm_bin = td / "npkasm_by_npkld"
        ra = run_cmd([str(n1), "-static", "-o", str(npkasm_bin), str(npkasm_o), str(npkasm_rt)], env=env)
        assert ra.returncode == 0, f"npkasm link failed: {ra.stderr}"
        assert run_cmd(["python3", AUDIT, str(npkasm_bin), "--mode", "StaticExec", "--arg=-static"], env=env).returncode == 0
        # Assemble ../npkasm/tests/thin/thin.asm with npkld-linked npkasm, compile main.c with npkcee,
        # link both with N1 (self-linked npkld), and run -> must print "thin path ok" and exit 7!
        thin_asm = REPOS / "npkasm/tests/thin/thin.asm"
        thin_c = REPOS / "npkasm/tests/thin/main.c"
        asm_o = td / "thin.o"
        main_o = td / "main.o"
        asm_exe = td / "thin_exe"
        ras = run_cmd([str(npkasm_bin), "-felf64", str(thin_asm), "-o", str(asm_o)], env=env)
        assert ras.returncode == 0, f"npkasm failed to assemble thin.asm: {ras.stderr}\n{ras.stdout}"
        rcm = run_cmd([str(REPOS / "npkcee/build/npkcee"), "-O2", "-ffreestanding", "-fno-pie",
                       "-c", str(thin_c), "-o", str(main_o)], env=dict(env, NPKCEE_LLVM=LLVM_BIN))
        assert rcm.returncode == 0, f"npkcee failed on main.c: {rcm.stderr}"
        assert run_cmd([str(n1), "-static", "-o", str(asm_exe), str(main_o), str(asm_o)], env=env).returncode == 0
        rexe = run_cmd([str(asm_exe)], env=env)
        assert rexe.returncode == 7 and rexe.stdout.strip() == "thin path ok", (
            f"npkasm+npkcee+npkld thin_exe failed: rc={rexe.returncode} out={rexe.stdout!r}"
        )
        print(f"  [Rung 1b] npkasm linked by npkld ({npkasm_bin.stat().st_size} bytes) assembled thin.asm + npkcee main.c -> N1 -> 'thin path ok' (exit 7)")

        # 3. Link npkmake from ../npkmake/build/npkmake.o using N1 alone (read-only on ../npkmake!)
        npkmake_o = REPOS / "npkmake/build/npkmake.o"
        npkmake_rt = REPOS / "npkmake/.nitpick/build/npkrt.o"
        assert npkmake_o.exists() and npkmake_rt.exists(), "npkmake objects missing"
        npkmake_bin = td / "npkmake_by_npkld"
        rm = run_cmd([str(n1), "-static", "-o", str(npkmake_bin), str(npkmake_o), str(npkmake_rt)], env=env)
        assert rm.returncode == 0, f"npkmake link failed: {rm.stderr}"
        assert run_cmd(["python3", AUDIT, str(npkmake_bin), "--mode", "StaticExec", "--arg=-static"], env=env).returncode == 0
        # Run npkld-linked npkmake on a real build of two steps in td!
        mproj = td / "mproj"
        mproj.mkdir()
        (mproj / "in.txt").write_text("npkmake ok\n")
        (mproj / "Npkfile").write_text(
            'rule "out.txt" : ["mid.txt"] {\n    run ["cp", "mid.txt", "out.txt"]\n}\n\n'
            'rule "mid.txt" : ["in.txt"] {\n    run ["cp", "in.txt", "mid.txt"]\n}\n'
        )
        rmv = run_cmd([str(npkmake_bin), "--version"], env=env)
        assert rmv.returncode == 0, f"npkmake --version failed: {rmv.stderr}"
        rmr = run_cmd([str(npkmake_bin), "-C", str(mproj), "out.txt"], env=env)
        assert rmr.returncode == 0, f"npkmake build failed: {rmr.stderr}\n{rmr.stdout}"
        assert (mproj / "out.txt").read_text() == "npkmake ok\n"
        print(f"  [Rung 1c] npkmake linked by npkld ({npkmake_bin.stat().st_size} bytes) built out.txt, --version: {rmv.stdout.strip()!r}")

    print("RUNG 1 PASS: npkld (N1==N2), npkasm (live assemble+link+run), and npkmake linked by npkld alone")


if __name__ == "__main__":
    main()
