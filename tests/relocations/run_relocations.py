#!/usr/bin/env python3
"""AT-32: every relocation of a real program leads where it should (doc 04 section 3).

    python3 tests/relocations/run_relocations.py [WORD...] [--workers N] [--linker lld] [--keep DIR]

The program in this directory has what compilers make relocations for: tables of strings, of
functions and of code, thread-local variables, functions that the loader chooses, virtual
tables, exceptions, common and absent symbols, large arrays. GCC and Clang compile it in many
ways, and it's linked as a program and as a library with a program, with glibc and libstdc++
inside or as libraries. Each output has to print what it should, and checker.py follows each
relocation of each input into it, those of the libraries' members too.

Then a few of the bytes that decide where relocations lead are changed in each output. The
checker has to find every one of these, or it couldn't find a mistake of npkld's either.

With WORDs only the ways of compiling run that contain one of them.
"""

import argparse
import collections
from concurrent.futures import ProcessPoolExecutor
import os
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import checker  # noqa: E402
from tool_paths import LLVM_BIN, NPKLD  # noqa: E402

LINKERS = {"npkld": NPKLD, "lld": f"{LLVM_BIN}/ld.lld"}
COMPILERS = {"gcc": ("gcc", "g++"), "clang": (f"{LLVM_BIN}/clang", f"{LLVM_BIN}/clang++")}

PRINTED = """\
Monday 30, Tuesday 14, Wednesday 2, Thursday 9, Friday 41, Saturday 39, Sunday 27, day 45, 
6 22.75 603 52765 6
zero/one/two/three/zero/wo//
751 40006 1 15 5773 52
"""

# How to compile, and the links with these objects. A link starts with what is made:
#   program    everything in one file
#   library    everything but main.cc in a shared library
#   half       main.cc and shapes.cc in a program, the others in a shared library
#   joined     objects are joined by -r in two steps, and then linked to a program
GC = "-Wl,--gc-sections"
FOLD = "-Wl,--icf=all"
WAYS = {
    "gcc -O2 -fno-pie": [
        "program -static", f"program -static {GC}", "half -no-pie", "half -no-pie -Wl,-z,lazy", "joined -static"],
    "gcc -O2 -fPIC": [
        "program -static-pie", "program -no-pie", "library -pie", "half -pie -Wl,-z,pack-relative-relocs", "joined -pie"],
    "gcc -Os -fPIC -ffunction-sections -fdata-sections -g3 -fdebug-types-section": [
        f"program -pie {GC}", f"library -pie {GC} -Wl,-Bsymbolic", f"joined -pie {GC}"],
    "gcc -O2 -fPIE -ffunction-sections -fdata-sections -g": [
        f"program -pie {FOLD}", f"program -static {GC} {FOLD} -Wl,--ignore-data-address-equality", "program -static -Wl,--icf=safe"],
    "gcc -O2 -fPIC -mtls-dialect=gnu2 -fno-plt": [
        "library -pie", "half -no-pie", "program -static"],
    "gcc -O2 -fno-pie -mcmodel=medium": ["program -no-pie", "program -static"],
    "gcc -O2 -fno-pie -mcmodel=large": [
        "program -static", "half -no-pie", "program -pie -Wl,-z,notext", "half -pie -Wl,-z,notext"],
    "gcc -O2 -fPIC -mcmodel=large": ["library -pie", "program -pie"],
    "gcc -O1 -fPIE -fsplit-stack": ["program -pie -fsplit-stack"],
    "gcc -O0 -g -gz=zlib -fPIE": ["program -pie", "program -pie -Wl,--compress-debug-sections=zlib"],
    "gcc -O2 -fPIC --coverage": ["program -pie --coverage"],
    "gcc -O2 -fno-pie -pg": ["program -no-pie -pg"],
    "gcc -O1 -fPIC -fsanitize=address,undefined": ["program -pie -fsanitize=address,undefined"],
    "gcc -O2 -fPIC -fpatchable-function-entry=4,2 -fcf-protection=full -fstack-protector-all": [
        f"program -pie {GC}"],
    "clang -O2 -fno-pie": ["program -static", "half -no-pie"],
    "clang -O2 -fPIC": [
        "program -static -no-pie", "library -pie -Wl,-z,lazy", "half -no-pie", "joined -pie"],
    "clang -Os -fPIC -ffunction-sections -fdata-sections -g -gdwarf-5 -gpubnames": [
        f"program -pie {GC}", f"program -static {GC}", f"half -pie {GC}"],
    "clang -O1 -fPIC -ffunction-sections -g -gdwarf-4 -fdebug-types-section -ggnu-pubnames": [
        f"program -pie {GC}", f"joined -static-pie {GC}"],
    "clang -O2 -fPIC -ffunction-sections -fdata-sections -g -fstack-size-section": [
        f"library -pie {FOLD}", f"program -static {GC} {FOLD} -Wl,--ignore-data-address-equality", "program -static -Wl,--icf=safe"],
    "clang -O2 -fPIC -mtls-dialect=gnu2 -fno-plt": ["library -pie -Wl,-z,pack-relative-relocs", "program -pie"],
    "clang -O2 -fPIC -mcmodel=medium": ["library -pie", "program -pie"],
    "clang -O2 -fno-pie -mcmodel=large": ["program -static", "program -pie -Wl,-z,notext"],
    "clang -O2 -fPIC -g -ffunction-sections -Wa,--crel,--allow-experimental-crel": ["program -pie", "library -pie", "joined -static-pie"],
    "clang -O2 -fPIC -fbasic-block-sections=all": ["program -pie", "program -static"],
    "clang -O2 -fPIC -fpatchable-function-entry=4,2 -ffunction-sections -fstack-size-section": [f"library -pie {GC}"],
}

# What ld.lld can't link, or doesn't link right (docs/DIFFERENCES.md)
NOT_FOR_LLD = ("-fPIC -mcmodel=large",  # it changes only the shorter forms of thread-local code
               "-fsplit-stack",         # it doesn't know how functions of today begin
               "-gdwarf-4",             # debug information about unused strings leads to others
               "-Bsymbolic",            # the name of a thread-local variable, and the place of its own one
               "--icf=all",             # it folds functions whose unwind records differ
               "-fstack-size-section")  # with -g: strings that .debug_addr leads to, as above

CHANGED_PER_OUTPUT = 60

# All of this has to be seen, whatever the compilers do: types of relocations, and changed instructions.
# No assembler makes the types that are left out.
TYPES = [checker.NAMES[kind] for kind in (*checker.elf.FIELDS, checker.elf.R_X86_64_TLSDESC_CALL)
         if kind not in (checker.elf.R_X86_64_GOTPLT64, 46, 47, 48, 51)]
CHANGES = [f"{kind} changed: {form}" for kind, forms in (
    ("GOTPCRELX", ("call", "jmp", "mov to distance", "test to constant", "cmp to constant")),
    ("REX_GOTPCRELX", ("mov to distance", "test to constant", *(f"{name} to constant" for name in checker.BINARY))),
    ("CODE_4_GOTPCRELX", ("mov to distance", "xor to constant")),
    ("GOTTPOFF", ("mov to constant", "add to constant")),
    ("CODE_4_GOTTPOFF", ("mov to constant", "add to constant")),
    ("CODE_6_GOTTPOFF", ("add to constant",)),
    ("GOTPC32_TLSDESC", ("mov to slot", "mov to constant")),
    ("CODE_4_GOTPC32_TLSDESC", ("mov to constant",)),
    ("TLSGD", ("16 bytes to slot", "16 bytes to constant", "22 bytes to slot", "22 bytes to constant")),
    ("TLSLD", ("12 bytes to constant", "13 bytes to constant", "22 bytes to constant")),
) for form in forms]


class Failed(Exception):
    pass


def run(argv, **how):
    done = subprocess.run([str(word) for word in argv], capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL, **how)
    if done.returncode:
        raise Failed(f"exit code {done.returncode} of {' '.join(map(str, argv))[:300]}\n{done.stderr.strip()[:1500]}")
    return done


class Way:
    """One way of compiling, in a directory of its own, and all links with it."""

    def __init__(self, options, linker, directory):
        self.compiler, *self.flags = options.split()
        self.linker, self.directory, self.joins, self.folded = linker, directory, {}, ""
        self.count, self.wrong, self.changed, self.links = collections.Counter(), [], 0, 0
        (directory / "ld").symlink_to(LINKERS[linker])  # GCC looks for a program of this name
        self.driver = [COMPILERS[self.compiler][1],
                       f"-B{directory}" if self.compiler == "gcc" else f"--ld-path={LINKERS[linker]}"]

    def compile(self):
        for name in ("near.c", "far.c", "shapes.cc", "main.cc"):
            standard = ["-std=c++17"] if name.endswith(".cc") else []
            for end, flags in ((".o", self.flags), (".pic.o", [*self.flags, "-fPIC"])):
                if end == ".o" or "-fPIC" not in self.flags:  # a library needs it
                    run([COMPILERS[self.compiler][name.endswith(".cc")], *standard, *flags, "-c", HERE / name,
                         "-o", self.directory / f"{name.partition('.')[0]}{end}"], cwd=self.directory)
        for name, marks in (("rare", ["PROGRAM"]), ("rare_joined", ["PROGRAM", "APART"]), ("rare_library", [])):
            marks += ["LLD", "APART"] if self.linker == "lld" else []
            run(["gcc", *(f"-Wa,--defsym,{mark}=1" for mark in marks), "-c", HERE / "rare.s",
                 "-o", self.directory / f"{name}.o"])

    def link(self, output, *words):
        """Link, and return what the checker says about the output."""
        always = ["-Wl,--defsym=tiny=0x42,--defsym=small=0x1234", f"-Wl,-Map={output}.map"]
        if self.linker == "lld":
            always.append("-Wl,-z,nostart-stop-gc")  # what the others do
        if any("--icf" in word for word in words):
            always.append("-Wl,--print-icf-sections")
        self.folded = run([*self.driver, "-o", output, *words, *always], cwd=self.directory).stdout
        self.links += 1
        return self.follow(self.directory / output)

    def follow(self, output):
        data, text = output.read_bytes(), pathlib.Path(f"{output}.map").read_text()
        here = os.getcwd()
        os.chdir(self.directory)  # the map has the names as they were given
        try:
            result = checker.check(data, text, self.joins, self.folded)
            self.count += result.count
            for finding in result.findings:
                place = f"{finding.file}:({finding.section}+{finding.offset:#x})"
                self.wrong.append(f"{output.name}: {place} {finding.what}")
            if not result.findings:
                self.prove(output.name, data, text, result.deciding)
        finally:
            os.chdir(here)

    def prove(self, name, data, text, deciding):
        """Change some of the bytes that decide where relocations lead. All of that has to be found."""
        rng = random.Random(name)
        kinds = collections.defaultdict(list)
        for place in deciding:
            kinds[place[5], place[4]].append(place)
        changes, taken = [], set()
        for places in kinds.values():  # some of every kind
            for place in rng.sample(places, min(len(places), CHANGED_PER_OUTPUT // len(kinds) + 1)):
                *_, at, width, kind = place
                if not taken & set(range(at, at + width)):
                    taken.update(range(at, at + width))
                    value = int.from_bytes(data[at:at + width], "little")
                    # The text one byte further on is another one. Elsewhere any bit matters.
                    value = value + 1 if kind == "string" else value ^ 1 << rng.randrange(8 * width)
                    changes.append((place, (value % (1 << 8 * width)).to_bytes(width, "little")))

        def unseen(changes):
            """Those that the checker doesn't see when all of these are made."""
            changed = bytearray(data)
            for (*_, at, width, _), value in changes:
                changed[at:at + width] = value
            found = {(f.file, f.section, f.offset) for f in checker.check(bytes(changed), text, self.joins, self.folded).findings}
            return [change for change in changes if change[0][:3] not in found]

        for change in unseen(changes):
            if unseen([change]):  # two that are made together can give two functions each other's record
                file, section, offset, at, width, kind = change[0]
                self.wrong.append(f"{name}: the checker doesn't see that the {kind} was changed of "
                                  f"{file}:({section}+{offset:#x}), {width} bytes at {at:#x}")
        self.changed += len(changes)

    def make(self, link):
        what, *options = link.split()
        name = f"{what}{self.links}"
        objects = ["main.o", "shapes.o", "near.o", "far.o"]
        if what == "program":
            self.link(name, *objects, "rare.o", *options)
        elif what == "joined":
            for output, *parts in (("first.o", *objects[1:3]), ("second.o", "first.o", "far.o", "rare_joined.o")):
                run([LINKERS[self.linker], "-r", "-o", output, *parts, f"-Map={output}.map"], cwd=self.directory)
                self.joins[output] = (self.directory / f"{output}.map").read_text()
            self.link(name, "main.o", "second.o", *options)
        else:
            mine = {"library": objects[:1], "half": objects[:2]}[what]
            for_library = [word for word in options if word not in ("-pie", "-no-pie")]
            library = f"lib{name}.so"
            theirs = [name for name in objects if name not in mine]
            if "-fPIC" not in self.flags:
                theirs = [name.replace(".o", ".pic.o") for name in theirs]
            self.link(library, "-shared", f"-Wl,-soname={library}", *theirs, "rare_library.o", *for_library)
            self.link(name, *mine, library, "-Wl,-rpath,$ORIGIN", *options)
        printed = run([self.directory / name], cwd=self.directory,
                      env=dict(os.environ, ASAN_OPTIONS="detect_leaks=0")).stdout
        if printed != PRINTED:
            self.wrong.append(f"{name} prints other things:\n{printed}")


def try_way(task):
    """Compile in one way and link in all that belong to it."""
    options, linker, keep = task
    name = os.path.join(keep, options.replace(" ", "")) if keep else tempfile.mkdtemp(prefix="npkld-relocations-")
    folder = pathlib.Path(name).resolve()
    folder.mkdir(exist_ok=True, parents=True)
    try:
        way = Way(options, linker, folder)
        try:
            way.compile()
            for link in WAYS[options]:
                if linker == "lld" and any(what in f"{options} {link}" for what in NOT_FOR_LLD):
                    continue
                try:
                    way.make(link)
                except Failed as failure:
                    way.wrong.append(f"{link}: {failure}")
        except Failed as failure:
            way.wrong.append(str(failure))
        return options, way.links, way.count, way.changed, way.wrong
    finally:
        if not keep:
            shutil.rmtree(folder, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("words", nargs="*")
    parser.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    parser.add_argument("--linker", choices=LINKERS, default="npkld")
    parser.add_argument("--keep", help="leave the files in this directory")
    args = parser.parse_args()
    chosen = [way for way in WAYS if not args.words or any(word in way for word in args.words)]
    count, links, changed, wrong = collections.Counter(), 0, 0, []
    with ProcessPoolExecutor(args.workers) as pool:
        tasks = [(way, args.linker, args.keep) for way in chosen]
        for options, linked, seen, altered, faults in pool.map(try_way, tasks):
            count, links, changed = count + seen, links + linked, changed + altered
            wrong += [f"[{options}] {fault}" for fault in faults]
    if chosen == list(WAYS) and args.linker == "npkld":
        wrong += [f"[{chosen[0]}] or any other way: nothing had {what}" for what in TYPES + CHANGES if not count[what]]
    if wrong:
        # The first ones of every way of compiling: one mistake shows in many places.
        some = [fault for way in chosen for fault in [f for f in wrong if f.startswith(f"[{way}]")][:3]]
        print(f"AT-32 FAIL: {len(wrong)} wrong, the first of them:", *(fault[:600] for fault in some), sep="\n  ")
        sys.exit(1)
    print(", ".join(f"{kind} {number}" for kind, number in count.most_common()))
    print(f"AT-32 pass: {links} outputs in {len(chosen)} ways of compiling; {changed} changed fields were all found")


if __name__ == "__main__":
    main()
