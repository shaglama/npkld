#!/usr/bin/env python3
"""AT-30: what symbols stand for in C++ and Rust (doc 04 section 3).

    python3 tests/demangle.py [--made N] [--damaged N] [--seed N]
    python3 tests/demangle.py --compare FILE...

names.tsv has symbols of every kind and what npkld has to show for them. rust_names.py makes N
more for Rust. Then N of all these are damaged, and a few made that would have a text without
end or are nested very deeply: npkld may show anything for the first and has to give up the
others, quickly and without a failure.
--compare looks at the symbols of real files instead, and names those for which c++filt has
another text. Not all of these are mistakes, and those of c++filt aren't the only text there
can be, so this isn't part of the gate.
"""

import argparse
import pathlib
import random
import subprocess
import sys
import time

import rust_names
from tool_paths import unit_program

LIST = pathlib.Path(__file__).with_name("names.tsv")
# Pieces of symbols: substitutions, parameters, literals, scopes, special names, lengths.
PIECES = """S_ S0_ S1_ T_ T0_ St E I N J X L Dp DT Dt sr K P R O F v i 1a Z _Z Ul Ut_ _ cv C1 D1 B1x W1m
            sZ sP sp cl il tl M A3_ Dv4_ DO Do Q Ty TnT_ Tt Tp TV GV Tc h0_ fp_ fL0p_ on dn gs
            9999999999 0 n H CI1 .x .1 _R C1a Nv B_ B0_ B7_ s_ s0_ u5 Kj1_ KB2_ L_ L0_
            FG_ G_ Dp1a EL_ Y X M Q""".split()
LONGEST = 65536  # bytes of a text


def shown(symbols):
    """What npkld shows for each symbol, and how long it took."""
    began = time.monotonic()
    text = "".join(symbol + "\n" for symbol in symbols)
    run = subprocess.run([unit_program("tests/stage2/demangle_names.npk")], input=text.encode(), capture_output=True, timeout=100)
    lines = run.stdout.decode(errors="replace").split("\n")[:-1]
    if run.returncode or len(lines) != len(symbols):
        at = symbols[len(lines)] if len(lines) < len(symbols) else "the end"
        sys.exit(f"AT-30 FAIL: exit code {run.returncode} near {at}")
    return lines, time.monotonic() - began


def monsters():
    """Symbols that are too much: nested deeply, or with arguments that double at every level."""
    digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    number = lambda n: digits[n] if n < 36 else digits[n // 36] + digits[n % 36]
    doubled = "1AIiiE" + "".join(f"S_IS{number(n)}_S{number(n)}_E" for n in range(60))
    twice = "_RINvC1a1f" # every type has the one before it two times
    before = "h"
    for _ in range(60):
        here = "B" + rust_names.base62(len(twice) - 2)
        twice += f"T{before}{before}E"
        before = here
    twice += "E"
    return ["_Z1f" + "P" * 200000 + "i", "_Z1f" + "N" * 200000, "_Z1fI" * 50000, "_Z1fIX" + "ng" * 100000 + "Li1EEEvv",
            "_Z1fDT" + "cv" * 100000, "_Z1f" + doubled, "_Z1fIiEv" + "DTcl" * 50000, "_Z1fI" + "J" * 100000,
            "_R" + "Nv" * 100000, "_RINvC1a1f" + "R" * 100000 + "hE", "_RY" + "FG_" * 60000, "_RMs_" * 50000, "_RINvC1a1fB_E",
            "_RINvC1a1fKB9_E", twice, "_RINvC1a1fFGzzzzzzzz_EuE", "_RNvC1au90000" + "a" * 90000]


def damage(rnd, symbols):
    """One of the symbols with something cut out, put in, replaced or repeated."""
    symbol = rnd.choice(symbols)
    for _ in range(rnd.choice([1, 1, 1, 2, 3, 6])):
        at = rnd.randrange(2, len(symbol) + 1) if len(symbol) > 2 else len(symbol)
        begin, size = rnd.randrange(len(symbol)), rnd.randrange(1, 25)
        piece = symbol[begin:begin + size]
        head, tail = symbol[:at], symbol[at:]
        symbol = rnd.choice((head + tail[rnd.randrange(1, 6):], head + rnd.choice(PIECES) + tail,
                             head + chr(rnd.randrange(33, 127)) + tail[1:], head + piece + tail,
                             head + piece * rnd.randrange(2, 9) + tail,
                             head + rnd.choice(symbols)[begin:begin + size] + tail))
    return symbol[:3000]


def compare(files):
    """Name the symbols of real files for which c++filt has another text."""
    symbols = set()
    for file in files:
        for options in ([], ["-D"]):
            listed = subprocess.run(["nm", "-j", *options, file], capture_output=True, text=True, errors="replace").stdout
            symbols.update(line.partition("@")[0] for line in listed.split("\n") if line.startswith(("_Z", "_R")))
    symbols = sorted(symbols)
    ours, _ = shown(symbols)
    text = "".join(symbol + "\n" for symbol in symbols)
    theirs = subprocess.run(["c++filt", "--no-verbose"], input=text, capture_output=True, text=True).stdout.split("\n")[:-1]
    others = [row for row in zip(symbols, ours, theirs) if row[1] != row[2]]
    for symbol, mine, other in others:
        print(f"{symbol}\n  npkld    {mine}\n  c++filt  {other}")
    print(f"{len(symbols)} symbols, {len(others)} of them with another text")


def main():
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--made", type=int, default=20000, metavar="N")
    options.add_argument("--damaged", type=int, default=50000, metavar="N")
    options.add_argument("--seed", type=int, default=1, metavar="N")
    options.add_argument("--compare", nargs="+", metavar="FILE")
    args = options.parse_args()
    if args.compare:
        compare(args.compare)
        return

    rows = [line.split("\t") for line in LIST.read_text().splitlines() if not line.startswith("#")]
    symbols = [symbol for symbol, _ in rows]
    lines, _ = shown(symbols)
    wrong = [(symbol, text, line) for (symbol, text), line in zip(rows, lines) if text != line]
    for symbol, text, line in wrong[:20]:
        print(f"{symbol}\n  expected {text}\n  shown    {line}")
    if wrong:
        sys.exit(f"AT-30 FAIL: {len(wrong)} of {len(rows)} symbols have another text")

    rnd = random.Random(args.seed)
    made = [row for row in (rust_names.make(rnd) for _ in range(args.made)) if len(row[1]) < LONGEST // 2]
    lines, _ = shown([symbol for symbol, _ in made])
    for (symbol, text), line in zip(made, lines):
        if text != line:
            sys.exit(f"AT-30 FAIL: {symbol}\n  expected {text}\n  shown    {line}")
    symbols += [symbol for symbol, _ in made[:1000]]

    damaged = [damage(rnd, symbols) for _ in range(args.damaged)]
    lines, seconds = shown(damaged)
    longest = max(map(len, lines), default=0)
    if longest > LONGEST:
        sys.exit(f"AT-30 FAIL: a text of {longest} characters")
    unread = sum(symbol == line for symbol, line in zip(damaged, lines))
    lines, more = shown(monsters())
    if lines != monsters() or more > 20:
        sys.exit(f"AT-30 FAIL: symbols that are too much took {more:.0f} s, or weren't given up")
    print(f"AT-30 pass: {len(rows) + len(made)} symbols stand for what they should; {len(damaged)} damaged ones in "
          f"{seconds:.1f} s, of which {unread} can't be read")


if __name__ == "__main__":
    main()
