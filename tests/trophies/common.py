#!/usr/bin/env python3
"""Shared helpers for Target Ladder Rungs 1..6 (WP-39, AT-26).

Provides a poisoned-PATH directory containing failing stubs for ld, ld.lld,
ld.bfd, ld.gold, and ld.mold so every rung proves that ONLY npkld performed
linking (doc 04 section 4).
"""

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from tool_paths import MUSL_ROOT  # noqa: E402

REPOS = ROOT.parent
NPKLD = str(ROOT / "build/npkld")
AUDIT = str(ROOT / "tests/elf_audit.py")
LLVM_BIN = os.environ.get("LLVM_BIN", "/usr/lib/llvm-20/bin")
NPKCEE = str(REPOS / "npkcee/build/npkcee")
MUSL_LIB = MUSL_ROOT / "usr/lib/x86_64-linux-musl"
MUSL_INC = MUSL_ROOT / "usr/include/x86_64-linux-musl"


def make_poison_linker_dir(base: pathlib.Path) -> pathlib.Path:
    """Create a directory with failing stubs for every non-npkld linker name."""
    pdir = base / "poison_ld"
    pdir.mkdir(parents=True, exist_ok=True)
    stub = '#!/bin/sh\necho "FORBIDDEN LINKER INVOKED: $0 $*" >&2\nexit 99\n'
    for name in ("ld", "ld.lld", "ld.lld-20", "ld.bfd", "ld.gold", "ld.mold", "x86_64-linux-gnu-ld"):
        p = pdir / name
        p.write_text(stub)
        p.chmod(0o755)
    return pdir


def poisoned_env(poison_dir: pathlib.Path, extra: dict = None) -> dict:
    env = dict(os.environ)
    env["PATH"] = f"{poison_dir}:{env.get('PATH', '')}"
    if extra:
        env.update(extra)
    return env


def make_npkcee_wrapper(base: pathlib.Path, name: str = "cc_npkld",
                        extra_flags=None, npkcee_bin: str = NPKCEE,
                        npkld_bin: str = NPKLD) -> pathlib.Path:
    """Create a C compiler wrapper invoking npkcee --ld-path=<npkld_bin>."""
    w = base / name
    fl = " ".join(f'"{x}"' for x in (extra_flags or []))
    w.write_text(
        f'#!/bin/sh\nexec "{npkcee_bin}" --ld-path="{npkld_bin}" {fl} "$@"\n'
    )
    w.chmod(0o755)
    return w


def run_cmd(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)
