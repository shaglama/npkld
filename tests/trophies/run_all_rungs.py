#!/usr/bin/env python3
"""Master Target Ladder Runner (AT-26: Rungs 1..6 reported individually)."""

import os
import pathlib
import subprocess
import sys

DIR = pathlib.Path(__file__).resolve().parent
RUNGS = [
    ("Rung 1 (Nitpick static: npkld N1==N2, npkasm, npkmake)", DIR / "rung1_nitpick_static.py"),
    ("Rung 2 (Freestanding -T flat binary + QEMU boot)",       DIR / "rung2_freestanding_qemu.py"),
    ("Rung 3 (c-testsuite 220 x 12 configs: glibc + musl)",    DIR / "rung3_c_testsuite.py"),
    ("Rung 4 (8-thread TLS + IFUNC + dlopen + Lua -E mod)",    DIR / "rung4_tls_ifunc_lua.py"),
    ("Rung 5 (8 real C programs: QOI..SQLite..chibicc)",       DIR / "rung5_real_programs.py"),
    ("Rung 6 (Whole native chain: npkc, npkcee, noom + X11)",  DIR / "rung6_native_chain.py"),
]


def main():
    env = dict(os.environ)
    env.setdefault("LLVM_BIN", "/usr/lib/llvm-20/bin")
    results = []
    any_fail = False
    for label, script in RUNGS:
        print(f"=== Running {label} ===", flush=True)
        r = subprocess.run(["python3", str(script)], env=env)
        ok = (r.returncode == 0)
        results.append((label, "PASS" if ok else "FAIL"))
        if not ok:
            any_fail = True
    print("\n=== TARGET LADDER SUMMARY (AT-26) ===")
    for label, st in results:
        print(f"  [{st}] {label}")
    sys.exit(1 if any_fail else 0)


if __name__ == "__main__":
    main()
