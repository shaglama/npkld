#!/usr/bin/env python3
"""AT-31: which rule of a version script counts (doc 04 section 3).

    python3 tests/version_scripts.py [--first N] [--count N] [--workers N]

Each number stands for a script with up to three versions, whose names and patterns get in
each other's way: exact ones and patterns, behind global: and local:, for C and for C++.
A library linked with it has to export the same names in the same versions as from GNU ld.
GNU ld refuses some scripts that have a name twice. npkld warns about these.
"""

import argparse
import collections
from concurrent.futures import ThreadPoolExecutor
import os
import pathlib
import random
import subprocess
import sys
import tempfile

from semantics.harness import LINKERS

NAMES = ["foo", "fob", "fa", "bar", "baz", "b", "qux"]
CPP_NAMES = {"_ZN2ns3fooEi": "ns::foo(int)", "_ZN2ns3fooEc": "ns::foo(char)", "_ZN2ns3barE": "ns::bar",
             "_ZN2ns1AC1Ev": "ns::A::A()", "_ZN2ns1AC2Ev": "ns::A::A()", "_Z3top3BoxIS_IiEE": "top(Box<Box<int> >)"}
PATTERNS = ["f*", "fo*", "fo?", "b*", "ba[rz]", "*a*", "?a*", "f[!a]*", "q*", "*o*", "f\\o*"]
CPP_PATTERNS = ["ns::*", "ns::f*", "ns::A::*", "*foo*", "*foo?int?", "top*", "n*", "*::*", "*foo?ch[a-c]r?", "*[*"]


def names(rnd):
    """A name, a pattern or a block of them, as it stands behind global: or local:."""
    kind = rnd.random()
    if kind < 0.3:
        parts = []
        for _ in range(rnd.randint(1, 3)):
            exact = [f'"{name}"' for name in CPP_NAMES.values()] + ["foo", "bar"]
            parts.append(rnd.choice(exact if rnd.random() < 0.5 else CPP_PATTERNS + PATTERNS[:4]))
        return 'extern "C++" { ' + "; ".join(parts) + rnd.choice(["; }", " }"])
    if kind < 0.6:
        return rnd.choice(NAMES + list(CPP_NAMES))
    return rnd.choice(PATTERNS) if kind < 0.9 else "*"


def make_script(number):
    rnd = random.Random(number)
    count = rnd.randint(1, 3)
    lines = []
    for version in range(1, count + 1):
        rules = ""
        for label in ("global", "local"):
            chosen = [names(rnd) for _ in range(rnd.randint(0, 3))]
            if chosen:
                rules += f" {label}: " + " ".join(name + ";" for name in chosen)
        name = "" if count == 1 and rnd.random() < 0.3 else f"V{version} "
        parent = f" V{version - 1}" if version > 1 and rnd.random() < 0.5 else ""
        lines.append(f"{name}{{{rules} }}{parent};\n")
    return "".join(lines)


def exports(linker, directory, number):
    """{name: version} of the library that a linker makes, or what it says instead."""
    out = directory / f"{number}.{linker}.so"
    run = subprocess.run([LINKERS[linker], "-shared", f"--version-script={directory / str(number)}", "-o", out,
                          directory / "names.o"], capture_output=True, text=True, timeout=60)
    if run.returncode:
        return run.stderr.strip() or f"exit code {run.returncode}"
    listed = subprocess.run(["nm", "-D", "--defined-only", "--with-symbol-versions", out], capture_output=True, text=True)
    out.unlink()
    rows = [line.split() for line in listed.stdout.splitlines()]
    # GNU ld also defines a symbol for each version.
    return dict(row[2].partition("@@")[::2] for row in rows if len(row) == 3 and row[1] != "A")


def compare(directory, number):
    text = make_script(number)
    script = directory / str(number)
    script.write_text(text)
    ours, theirs = (exports(linker, directory, number) for linker in ("npkld", "bfd"))
    script.unlink()
    if isinstance(theirs, str):
        if "duplicate expression" not in theirs or isinstance(ours, str):
            return "differs", f"GNU ld: {theirs}\n  npkld: {ours}\n{text}"
        return "refused by GNU ld", ""
    if ours == theirs:
        return "same", ""
    if isinstance(ours, dict):
        ours = {name: (ours.get(name, "not exported"), theirs.get(name, "not exported"))
                for name in sorted({*ours, *theirs}) if ours.get(name) != theirs.get(name)}
    return "differs", f"npkld and GNU ld: {ours}\n{text}"


def main():
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--first", type=int, default=0, metavar="N")
    options.add_argument("--count", type=int, default=500, metavar="N")
    options.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) // 4), metavar="N")
    args = options.parse_args()

    found = collections.Counter()
    with tempfile.TemporaryDirectory() as made:
        directory = pathlib.Path(made)
        source = "".join(f".globl {name}\n.type {name}, @function\n{name}: ret\n" for name in (*NAMES, *CPP_NAMES))
        subprocess.run(["gcc", "-c", "-x", "assembler", "-o", directory / "names.o", "-"], check=True,
                       input=source + '.section .note.GNU-stack, "", @progbits\n', text=True)
        with ThreadPoolExecutor(args.workers) as pool:
            numbers = range(args.first, args.first + args.count)
            for number, (verdict, what) in zip(numbers, pool.map(lambda n: compare(directory, n), numbers)):
                found[verdict] += 1
                if what and found[verdict] <= 10:
                    print(f"script {number}: {what}")
    if found["differs"]:
        sys.exit(f"AT-31 FAIL: {found['differs']} of {args.count} scripts have another meaning than for GNU ld")
    print(f"AT-31 pass: {found['same']} version scripts mean the same for npkld and GNU ld, "
          f"which refuses {found['refused by GNU ld']} others")


if __name__ == "__main__":
    main()
