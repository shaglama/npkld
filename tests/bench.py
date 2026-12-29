"""How fast npkld links, next to ld.lld and GNU ld. docs/PERFORMANCE.md has results.

    python3 tests/bench.py [--rounds N] [hello] [llvm]

`hello` is a C program with the shared glibc. `llvm` is a program with LLVM's X86 back
end and optimizer from its static libraries (llvm-20-dev on Debian and Ubuntu), about
1200 objects and 57 MB of output; it is left out if they aren't beside $LLVM_BIN.

The linkers take turns, so that whatever else the machine does slows all of them down
alike. The table has the median of the times and the peak memory. $NPKLD is the npkld to
measure, by default build/npkld.
"""

import argparse
import glob
import os
import pathlib
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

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
    for _ in range(rounds):
        for label, command in linkers.items():
            results[label].append(run([*command, "-o", f"{name}.out", *args], folder))
            # The output has to work, or the time means nothing.
            said = subprocess.run([f"./{name}.out"], cwd=folder, capture_output=True, text=True).stdout
            if said != "it runs\n":
                sys.exit(f"the program that {label} linked for {name} doesn't work")
    size = (folder / f"{name}.out").stat().st_size / 1e6
    times = [statistics.median(t for t, _ in runs) for runs in results.values()]
    memory = [statistics.median(m for _, m in runs) for runs in results.values()]
    print(f"| `{name}`, {size:.3g} MB | " + " | ".join(
        f"{t:.2f} s, {m:.0f} MB" if t >= 0.1 else f"{t * 1000:.1f} ms, {m:.0f} MB"
        for t, m in zip(times, memory)) + " |", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rounds", type=int, default=7, help="how often each linker links the large program")
    parser.add_argument("links", nargs="*", metavar="LINK", help="hello or llvm; both without this")
    options = parser.parse_args()
    unknown = set(options.links) - {"hello", "llvm"}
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
        if "hello" in options.links or not options.links:
            measure("hello", link_arguments(folder, "hello", HELLO), linkers, options.rounds * 6, folder)
        if "llvm" in options.links or not options.links:
            libs = sorted(glob.glob(str(LLVM_BIN.parent / "lib/libLLVM*.a")))
            if not libs:
                print("the link `llvm` is left out: there are no static libraries of LLVM", file=sys.stderr)
                return
            args = link_arguments(folder, "llvm", LLVM, [
                "-Wl,--start-group", *libs, "-Wl,--end-group", "-lstdc++", "-lm", "-lz", "-lzstd", "-lxml2"])
            measure("llvm", args, linkers, options.rounds, folder)


if __name__ == "__main__":
    main()
