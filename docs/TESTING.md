# Testing npkld

- [Running the tests](#running-the-tests)
- [What the tests need](#what-the-tests-need)
- [On GitHub](#on-github)
- [The gates](#the-gates)
- [Writing a case](#writing-a-case)
- [When something fails](#when-something-fails)
- [Measuring](#measuring)
- [Larger trials](#larger-trials)

## Running the tests

Start with the [build tools](../README.md#build-from-source), Python 3, Make, GCC and G++, GNU binutils, Clang and `llvm-ar`. From the repository root, choose the scope that fits your checkout.

```bash
# Standalone checkout, including the README's GCC and Clang examples
scripts/verify_all.sh semantics docs

# Compare the same cases with both reference linkers and an unoptimized build
scripts/verify_all.sh semantics semantics-O0 semantics-bfd semantics-lld

# With all the dependencies below installed
scripts/verify_all.sh --quick
scripts/verify_all.sh
```

The script builds npkld at `-O0` and `-O2`, runs the selected test groups (called gates) in parallel, and prints a summary. Each run replaces the previous logs in `build/verify/`. Look in `build/verify/GATE.log` for a gate's full output. A requested gate that fails to report a result counts as a failure.

`--quick` reduces the random inputs and skips `rung1`, `rung3` and `rung5`. It still runs `nikos`, `rung4` and `rung6`, which require additional tools and adjacent repositories. For a standalone checkout with the CI tools installed, use the [CI command](#on-github).

| Command | What it does |
| --- | --- |
| `scripts/verify_all.sh semantics stage4` | runs only these gates |
| `scripts/verify_all.sh --skip nikos` | runs all others |
| `scripts/verify_all.sh --list` | names the gates |
| `JOBS=4 scripts/verify_all.sh` | runs four at a time instead of one for each processor |
| `python3 tests/semantics/run_semantics.py weak` | runs only the small links whose name contains "weak", which takes a second |

After rebuilding, run a single case for fast feedback. Run the full suite before a release.

## What the tests need

They were written for Ubuntu on x86-64. The outputs are compared with those of particular versions of other tools, so the versions count: `tests/tools.toml` names them, with their checksums, and [PINS.md](PINS.md) explains them.

| What | Needed for | Variable, and where it's looked for without it |
| --- | --- | --- |
| LLVM 20.1.8 with `clang`, `clang++`, `ld.lld`, `opt`, `llc`, `llvm-as`, `llvm-ar` and `llvm-dwarfdump` | building npkld, and most gates | `LLVM_BIN`, `/usr/lib/llvm-20/bin` |
| GCC, G++, GNU Make and GNU binutils including `ld.bfd`, `ar`, `objcopy` and `readelf` | most gates | `PATH` |
| Python 3 (3.14 for the part of `unpack` that is about Zstandard) | all gates | `PATH` |
| GDB | `unwind` | `PATH` |
| QEMU for x86-64 | `rung2` | `PATH` |
| NIKOS 2.5.2 | `nikos` | `NIKOS_BIN`, `~/.local/nikos/bin` |
| musl 1.2.5 | `rung3` | `MUSL_ROOT`, `~/.local/musl` |
| a Python with the package `jsonschema` | `stage1`, `stage4`, `thin` | `JSONSCHEMA`, a virtual environment in `~/.cache`, or the Python that runs the test |
| the repositories `npkcee`, `npkasm`, `npkmake` and `noom`, built, beside this one | `rung1`, `rung3` to `rung6` | `..` |

Use `--skip` for gates whose prerequisites are unavailable. Explicit gate names select only those gates.

Two more variables:

- `NPKLD` is the linker that is tested, by default `build/npkld`. So a test can be run with two builds and the results compared.
- `TMPDIR` is where the gates put their files, by default `/tmp`. A full run writes several gigabytes in all, so choose another place if there isn't room for that.

## On GitHub

Every pull request goes through the gates on one of GitHub's machines, and so does whatever gets into `main`. [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) runs `scripts/verify_all.sh` there as you would here, with Ubuntu 26.04, whose GCC, GNU ld and glibc are those that the tests were written with. [`setup-tools.sh`](../.github/ci/setup-tools.sh) gets LLVM and the compiler, and stops if one of them doesn't have the checksum in `tests/tools.toml` or [`pins.env`](../.github/ci/pins.env).

To run the same 20 gates locally, use

```bash
scripts/verify_all.sh --skip nikos --skip rung1 --skip rung3 --skip rung4 --skip rung5 --skip rung6
```

These six exclusions cover NIKOS and the projects normally built beside npkld. The remaining gates still need GDB, QEMU, `jsonschema` and the compiler tools listed above.

If the check is red, open the step *Gates*. Its table says which gate failed, and what that gate printed last stands below. `scripts/verify_all.sh GATE` runs the same gate here.

## The gates

The numbers `AT-01` to `AT-32` are those of [the plan](../roadmap/plan/05-MASTER-PARALLEL-EXECUTION-PLAN.md), which says what each of them has to show.

| Gate | What it checks |
| --- | --- |
| `semantics` | More than 500 small links whose result is known: what a program prints, what a library exports, which mistakes are refused, and that every diagnostic code comes up. `tests/elf_audit.py` looks at each image, whatever the question was. |
| `semantics-O0` | The same with npkld built without optimization, which would show a fault of the compiler. |
| `semantics-lld`, `semantics-bfd` | The same with ld.lld and with GNU ld. A case that one of them sees in another way says so, and why. So the cases can't expect what only npkld does without anybody noticing. |
| `diff` | 5,000 random links, compared with ld.lld: does it link, and does the program print the same? For every fourth one, npkld joins some of the inputs with `-r` first, for every third, `--start-lib` stands in for archives, two of seven are linked with `--icf`, and every fifth keeps its relocations. The tables of each output are audited. |
| `malformed` | 100,000 damaged objects, archives, libraries and scripts. npkld must report an error or write a sound output. For every fourth input, that's with options that are rarely used, such as `--emit-relocs`, `-z notext` or a compression. It must not crash, hang or fill the disk. Every tenth input is joined with `-r` too, and what comes out must link or fail like the input itself. Another tenth is also linked behind `--start-lib`, with a third one a damaged program gives its names to `--just-symbols`, and with a fourth one a damaged file says in which order sections stand. Some inputs hold GCC's own code, which a small program compiles in place of GCC. |
| `relocations` | One program in C, C++ and assembly, which GCC and Clang compile in 25 ways: code models, forms of thread-local code, debug information, sanitizers. It becomes 79 programs and libraries, some with equal functions folded, each prints what it should, and `tests/relocations/checker.py` follows every relocation of every input: the field, the GOT slot or the changed instruction has to lead to what the input names. Then it has to find almost 4,000 fields that were changed on purpose. |
| `unpack` | Compressed sections with random contents, and damaged ones. npkld must read what other programs have packed, and they must read what npkld packs. |
| `versions` | 500 random version scripts whose names and patterns get in each other's way. The library has to export the same as from GNU ld. |
| `demangle` | What 855 symbols of C++ and Rust stand for, and 20,000 made-up ones of Rust, and that 50,000 damaged ones do no harm. |
| `seed`, `nikos` | The rules about ranges, alignment and hashes in `src/contracts`, tried out and proved, and the constants there, compared with those of `elf.h`. |
| `thin` | The smallest programs there are. |
| `stage1` | Options, archives, scripts, damaged headers. |
| `stage2` | Which definition wins, merged strings, unwind records, and that npkld can link itself. |
| `stage3` | Relocations before layout, the loads, dynamic tables, unwind tables, linker scripts. |
| `stage4` | Every relocation type at the edges of its range, and outputs of all kinds in front of a separate reader, `tests/elf_audit.py`, which works out for itself what should be in them. |
| `repeat` | The same bytes from the same inputs, whatever the directory and the environment. Build IDs, maps. |
| `unwind` | Exceptions, `backtrace`, GDB, `dlopen` and lazy binding. |
| `rung1` | npkld, npkasm and npkmake, linked by npkld. The npkld linked by itself links itself again to the same bytes. |
| `rung2` | A kernel image from a linker script, started in QEMU. |
| `rung3` | The 220 programs of c-testsuite, in twelve ways each, with glibc and musl. |
| `rung4` | Thread-local variables with many threads, IFUNC, `dlopen`, and Lua with a module. |
| `rung5` | QOI, xxHash, LZ4, Lua, SQLite, zlib, libpng and chibicc, linked by npkld, pass their own tests. |
| `rung6` | The Nitpick compiler, the C compiler npkcee, and the game noom, linked by npkld. |
| `docs` | Checks the options, diagnostics, script examples, gate names, source inventory and local links. Compiles and runs the README's C program with GCC and Clang, verifying that both used npkld. |

`stage1`, `stage2` and `demangle` also run small Nitpick programs that call parts of npkld directly. They are built in `build/units` whenever something in `src/` has changed, which takes a quarter of a minute for each.

## Writing a case

If you find a link that goes wrong, or add an option, write a case for it. Cases are in `tests/semantics/cases_*.py`. This is one:

```python
@case(differs={"bfd": "takes the archive member that defines the common symbol"})
def common_symbol_leaves_archive_alone(t):
    """A common symbol is a definition: it takes no member of an archive (as ld.lld)."""
    t.obj("d.c", "int tab[4]={5,6,7,8};")
    t.ar("libd.a", "d.o")
    main = t.obj("m.c", "int tab[4]; int main(void){ return tab[0]; }", "-fcommon")
    expect(t.run(t.link("p", main, "libd.a")).rc, 0, "exit code")
```

The argument `t` is a directory of its own, in which the case compiles and links. The first line of the docstring says what is right. `differs` names the linkers that see it in another way.

| To do this | write |
| --- | --- |
| compile C, C++ or assembly | `t.obj("a.c", source, "-fPIC")`; the ending tells the language, the object is `a.o` |
| write some other file, or an archive | `t.file("v.map", text)`, `t.ar("liba.a", "a.o")` |
| link with GCC as the driver | `t.link("prog", "a.o", "-lm")` |
| call the linker itself | `t.ld("prog", "a.o", "--gc-sections")` |
| run the program and compare what it prints | `t.prints("prog", "42")` |
| look into the output | `t.elf("prog").section(".data")`, `.sym("main")`, `.dynsym_names()`, `.segments(PT_LOAD)` and others |
| have the linker refuse something | `t.refused(t.ld_try("a.o", "--nonsense"), "NPKLD-CLI-002", "nonsense")` |

`tests/semantics/harness.py` has all of them. Try the case with all three linkers:

```bash
python3 tests/semantics/run_semantics.py common_symbol
python3 tests/semantics/run_semantics.py common_symbol --linker lld
python3 tests/semantics/run_semantics.py common_symbol --linker bfd
```

If npkld differs from both others on purpose, [DIFFERENCES.md](DIFFERENCES.md) should say why.

## When something fails

- `python3 tests/semantics/run_semantics.py --keep NAME` keeps the directory of a case and prints where it is.
- `-Map=FILE` shows where everything went, `-t` which files were read, `-y SYMBOL` who defines and uses a symbol, `--cref` the same for all of them, and `--print-gc-sections` what was dropped.
- `python3 tests/elf_audit.py OUTPUT --mode PieExec` looks for faults in an output. The other modes are `StaticExec`, `StaticPie`, `DynamicExec` and `SharedDso`.
- `python3 tests/relocations/checker.py OUTPUT MAP` follows the relocations of all inputs into an output, wherever it comes from. The map is what `-Map` wrote, and the names in it must lead to the inputs from the directory where you call this. It works for the outputs of ld.lld too.
- `python3 tests/relocations/run_relocations.py mcmodel=large --keep DIR` does only the ways of compiling that contain these words, and leaves all files in `DIR`. With `--linker lld`, ld.lld does the links.
- To see what GCC passes to the linker, add `-###` to its command line.
- The random inputs of `diff`, `malformed` and `versions` are numbered, and a number always stands for the same one. `python3 tests/diff_lld.py --first 4711 --count 1 --keep` does number 4711 again, keeps its files and shows the commands if it fails. `malformed` keeps the inputs that npkld failed on in `build/malformed`. Other numbers are other inputs: `python3 tests/malformed_elf.py --first 100000`.

## Measuring

```bash
python3 tests/bench.py
```

links a small program, a large one and one full of debug information with npkld, ld.lld and GNU ld in turn, and prints a table with times and memory. `python3 tests/bench.py hello` runs only the small one. The optional `python3 tests/bench.py inputs` stresses large argument lists, response files and versioned imports. [Performance](PERFORMANCE.md) describes the inputs and measurements.

## Larger trials

These take too long for a gate, or need sources that aren't in this repository. They were done by hand for version 0.1.0, in December 2026:

| What | How it was linked | What it showed |
| --- | --- | --- |
| Linux 6.18.71, `x86_64_defconfig` with debug information, live patching and more modules | by npkld at each step: modules, vDSO, `vmlinux` with its relocations, decompressor | It starts in QEMU, at another random address each time, and names the right functions in a stack trace. XFS, Btrfs, FUSE and others load as modules. |
| CPython 3.12.8, `configure --with-lto` | by `gcc -flto` | It passes its own tests. (Those that need a network weren't run.) |
| Lua 5.4.7 with `-O2 -flto` | by `gcc -flto` | It works. |
| A compiler made of LLVM's libraries, 81 MB with its relocations | with `-q`, then rearranged by LLVM's BOLT | The rearranged one writes the same object, byte by byte. |
| A C++ program with exceptions, `switch` tables and virtual functions | the same, also with a profile from BOLT's own instrumentation | It works like the one that GNU ld linked. |

The configuration of Linux only knows GNU ld and ld.lld by name. And its start-up code has parts for 16 and 32 bits, which npkld doesn't link. A script called `ld` takes care of both, with `make LD=/path/to/that/ld`:

```sh
#!/bin/sh
case "$*" in
--version | *"-m elf_i386"*) exec /usr/bin/ld "$@" ;;
esac
exec /path/to/npkld "$@"
```
