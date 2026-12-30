"""How fast npkld links, next to ld.lld and GNU ld. docs/PERFORMANCE.md has results.

    python3 tests/bench.py [--rounds N] [hello] [llvm] [debug] [inputs]

`hello` is a C program with the shared glibc. `llvm` is a program with LLVM's X86 back
end and optimizer from its static libraries (llvm-20-dev on Debian and Ubuntu), about
1200 objects and 57 MB of output; it is left out if they aren't beside $LLVM_BIN.
`debug` is made of 200 C files, compiled with -g3, and is linked five times: with debug
sections as they are, with compressed ones in the inputs (`debug-zlib`, `debug-zstd`), and
with compressed ones in the output (`debug-to-zlib`, `debug-to-zstd`). To compile them takes
half a minute.
The optional `inputs` group stresses response file parsing, --defsym and explicit
version lookups. The default run includes only hello, llvm and debug.

The linkers take turns, so that whatever else the machine does slows all of them down
alike. The table has the size of npkld's output, the median of the times and the peak
memory. $NPKLD is the npkld to measure, by default build/npkld.
"""

import argparse
import glob
import os
import pathlib
import random
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

from tool_paths import LLVM_BIN, NPKLD

LLVM_BIN = pathlib.Path(LLVM_BIN)

HELLO = '#include <stdio.h>\nint main(void) { puts("it runs"); return 0; }\n'
PARTS = ["TargetInfo", "Target", "TargetMC", "AsmPrinter", "AsmParser"]
LLVM = "\n".join([
    "#include <stdio.h>",
    *(f"void LLVMInitializeX86{part}(void);" for part in PARTS),
    "int LLVMParseIRInContext(void *, void *, void **, char **); void *LLVMContextCreate(void);",
    "int LLVMRunPasses(void *, const char *, void *, void *);",
    "int LLVMTargetMachineEmitToFile(void *, void *, const char *, int, char **);",
    "int main(int argc, char **argv) {",
    *(f"    LLVMInitializeX86{part}();" for part in PARTS),
    "    void *context = LLVMContextCreate();",
    "    if (argc > 5) {",  # never, but the linker doesn't know that
    "        LLVMParseIRInContext(context, 0, 0, 0); LLVMRunPasses(0, 0, 0, 0);",
    "        LLVMTargetMachineEmitToFile(0, 0, 0, 0, 0);",
    "    }",
    '    puts(context ? "it runs" : "no context"); return 0;',
    "}"])


def debug_source(number):
    """One of the files of `debug`: 400 types, and a function for each."""
    numbers = random.Random(number)
    lines = [f"#include <{name}.h>" for name in
             ("stdio", "stdlib", "string", "math", "pthread", "signal", "sys/socket")]
    for k in range(400):
        name = f"{number}_{k}"
        lines += [
            f"struct s{name} {{ int a{k}; long b{k}[{numbers.randrange(1, 99)}]; struct s{name} *next; }};",
            f"int f{name}(struct s{name} *p, int n) {{",
            f"    int t = {numbers.randrange(9999)};",
            f"    for (int j = 0; j < n; j++) t += p->a{k} * j ^ (int)p->b{k}[0];",
            f"    if (p->next) t += f{name}(p->next, n - 1);",
            "    return t;", "}"]
    return "\n".join(lines) + "\n"


def debug_objects(folder):
    """The objects of `debug`, by how their debug sections are compressed."""
    kinds = {kind: [f"{kind}{i}.o" for i in range(200)] for kind in ("none", "zlib", "zstd")}

    def make(i):
        (folder / f"part{i}.c").write_text(debug_source(i))
        subprocess.run(["gcc", "-O1", "-g3", "-fPIE", "-c", f"part{i}.c", "-o", kinds["none"][i]],
                       cwd=folder, check=True)
        for kind in ("zlib", "zstd"):
            subprocess.run(["objcopy", f"--compress-debug-sections={kind}", kinds["none"][i], kinds[kind][i]],
                           cwd=folder, check=True)
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        list(pool.map(make, range(200)))
    return kinds


def link_arguments(folder, name, source, libs=()):
    """What GCC passes to the linker for this program, but for the output and its LTO plugin."""
    (folder / f"{name}.c").write_text(source)
    subprocess.run(["gcc", "-O1", "-fPIE", "-c", f"{name}.c"], cwd=folder, check=True)
    shown = subprocess.run(["gcc", "-###", "-pie", "-o", "OUT", f"{name}.o", *libs],
                           cwd=folder, check=True, capture_output=True, text=True).stderr
    linking = next(line for line in shown.splitlines() if "/collect2" in line.split("COLLECT_", 1)[0])
    args, out = iter(shlex.split(linking)[1:]), []
    for arg in args:
        if arg in ("-o", "-plugin"):
            next(args)
        elif not arg.startswith("-plugin-opt"):
            out.append(arg)
    return out


def input_links(folder):
    """Keep the program small and vary the work in the front end of the linker."""
    args = link_arguments(folder, "inputs", HELLO)
    (folder / "defs.rsp").write_text("".join(f"--defsym=a{i}={i}\n" for i in range(15000)))
    (folder / "long.rsp").write_text('--soname="lib' + 'a' * 25000 + '.so"\n')
    yield "defsym", [*args, "@defs.rsp"]
    yield "response", [*args, "@long.rsp"]

    # Build a library and a client that requests a particular version of every export.
    names = range(10000)
    (folder / "lib.s").write_text(".text\n" + "".join(
        f".globl f{i}\n.type f{i},@function\nf{i}: ret\n" for i in names))
    (folder / "refs.s").write_text(".data\n" + "".join(
        f".symver ref{i}, f{i}@V1\n.quad ref{i}\n" for i in names))
    (folder / "v.map").write_text("V1 { global: f*; };\n")
    for name in ("lib", "refs"):
        subprocess.run(["as", "--noexecstack", f"{name}.s", "-o", f"{name}.o"], cwd=folder, check=True)
    subprocess.run(["ld.bfd", "-shared", "--version-script=v.map", "lib.o", "-o", "libmany.so"],
                   cwd=folder, check=True)
    yield "versions", [*args, "refs.o", "libmany.so", "-rpath", "$ORIGIN"]


def run(command, folder):
    """Seconds and megabytes that the command takes."""
    began = time.perf_counter()
    process = subprocess.Popen(command, cwd=folder)
    _, status, usage = os.wait4(process.pid, 0)
    process.returncode = os.waitstatus_to_exitcode(status)
    if process.returncode != 0:
        sys.exit(f"exit code {process.returncode}: {shlex.join(command[:4])} ...")
    return time.perf_counter() - began, usage.ru_maxrss / 1000


def measure(name, args, linkers, rounds, folder):
    results = {label: [] for label in linkers}
    sizes = {}
    for _ in range(rounds):
        for label, command in linkers.items():
            results[label].append(run([*command, "-o", f"{name}.out", *args], folder))
            sizes[label] = (folder / f"{name}.out").stat().st_size / 1e6
            # The output has to work, or the time means nothing.
            result = subprocess.run([f"./{name}.out"], cwd=folder, capture_output=True, text=True)
            if result.returncode or result.stdout != "it runs\n":
                sys.exit(f"the program that {label} linked for {name} failed ({result.returncode}): {result.stderr}")
    times = [statistics.median(t for t, _ in runs) for runs in results.values()]
    memory = [statistics.median(m for _, m in runs) for runs in results.values()]
    print(f"| `{name}`, {sizes['npkld']:.3g} MB | " + " | ".join(
        f"{t:.2f} s, {m:.0f} MB" if t >= 0.1 else f"{t * 1000:.1f} ms, {m:.0f} MB"
        for t, m in zip(times, memory)) + " |", flush=True)
    return sizes


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rounds", type=int, default=7, help="how often each linker links the large programs")
    parser.add_argument("links", nargs="*", metavar="LINK", help="hello, llvm, debug (defaults) or inputs")
    options = parser.parse_args()
    links = options.links or ["hello", "llvm", "debug"]
    if options.rounds < 1:
        parser.error("--rounds must be positive")
    unknown = set(links) - {"hello", "llvm", "debug", "inputs"}
    if unknown:
        parser.error(f"unknown link: {', '.join(unknown)}")

    lld, bfd = LLVM_BIN / "ld.lld", shutil.which("ld.bfd")
    linkers = {"npkld": [NPKLD]}
    if lld.exists():
        linkers["ld.lld"] = [str(lld)]
        linkers["ld.lld, one thread"] = [str(lld), "--threads=1"]
    if bfd:
        linkers["GNU ld"] = [bfd]
    print("| Link | " + " | ".join(linkers) + " |\n|---|" + "---|" * len(linkers))

    with tempfile.TemporaryDirectory() as name:
        folder = pathlib.Path(name)
        if "hello" in links:
            measure("hello", link_arguments(folder, "hello", HELLO), linkers, options.rounds * 6, folder)
        if "inputs" in links:
            for name, args in input_links(folder):
                measure(name, args, linkers, options.rounds, folder)
        if "llvm" in links:
            libs = sorted(glob.glob(str(LLVM_BIN.parent / "lib/libLLVM*.a")))
            if libs:
                args = link_arguments(folder, "llvm", LLVM, [
                    "-Wl,--start-group", *libs, "-Wl,--end-group", "-lstdc++", "-lm", "-lz", "-lzstd", "-lxml2"])
                measure("llvm", args, linkers, options.rounds, folder)
            else:
                print("the link `llvm` is left out: there are no static libraries of LLVM", file=sys.stderr)
        if "debug" in links:
            kinds = debug_objects(folder)
            for kind, objects in kinds.items():
                name = "debug" if kind == "none" else f"debug-{kind}"
                measure(name, link_arguments(folder, name, HELLO, objects), linkers, options.rounds, folder)
            for kind in ("zlib", "zstd"):
                args = link_arguments(folder, f"debug-to-{kind}", HELLO, kinds["none"])
                sizes = measure(f"debug-to-{kind}", [f"--compress-debug-sections={kind}", *args], linkers,
                                options.rounds, folder)
                print(f"with {kind}: " + ", ".join(f"{label} {size:.1f} MB" for label, size in sizes.items()),
                      file=sys.stderr)


if __name__ == "__main__":
    main()
