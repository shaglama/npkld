# npkld

A linker for x86-64 Linux, written in [Nitpick](https://github.com/alternative-intelligence-cp/nitpick). It can take the place of GNU ld or ld.lld in links made by GCC, Clang or Nitpick, and turns their objects into programs, position-independent programs, shared libraries, images laid out by a linker script, or larger objects.

It is written from the specifications, with no code from other linkers, and it is one static program without any library.

> **Status: 0.1.0.** npkld links itself, the C and C++ programs of a normal distribution, and a program with 57 MB of LLVM in it. SQLite, Lua, zlib, libpng and others pass their own tests when linked by it. But it's young, and it's compiled by a compiler that calls itself experimental. [What it doesn't do](docs/DIFFERENCES.md) is written down, and an option it doesn't know is an error, so you'll notice when something is missing.

## Quick start

You need LLVM 20.1.8 (`opt`, `llc`, `ld.lld`, `clang`, `llvm-as`), Git and a shell.

```bash
export LLVM_BIN=/usr/lib/llvm-20/bin
scripts/toolchain.sh                        # fetches and builds the Nitpick compiler, once
scripts/build.sh -O2 src/npkld.npk          # makes build/npkld
```

**With GCC**, put a link named `ld` into a directory of its own, and name that directory with `-B`:

```bash
mkdir -p ~/npkld && ln -s "$PWD/build/npkld" ~/npkld/ld
gcc -B$HOME/npkld hello.c -o hello
```

**With Clang**, name the linker itself:

```bash
clang --ld-path=$PWD/build/npkld hello.c -o hello
```

**In a build system**, put the same option where the linker's flags go:

```bash
make LDFLAGS=-B$HOME/npkld
cmake -B build -DCMAKE_EXE_LINKER_FLAGS=-B$HOME/npkld -DCMAKE_SHARED_LINKER_FLAGS=-B$HOME/npkld
```

**By itself:**

```bash
build/npkld -static -o prog start.o other.o
```

To see which linker ran, add `-Wl,--version` to the compiler's command line.

## What it does

- **Kinds of output**: static programs, static PIE, PIE, position-dependent dynamic programs, shared libraries, flat binary images, and objects joined into one (`-r`).
- **Inputs**: objects, archives of all common kinds (thin ones too), shared libraries, the linker scripts that stand for libraries such as glibc's `libc.so`, compressed debug sections, any file as data, and the names of a program that is linked already.
- **Symbols**: weak, common, hidden, protected, unique and versioned symbols, version scripts, `--wrap`, `--defsym`, `-Bsymbolic`, and duplicates resolved as the other linkers do.
- **Relocations**: all that GCC and Clang produce for x86-64, whatever the code model and with APX instructions too: shortened GOT loads, all four models of thread-local variables, descriptors, and IFUNC. They can stay in the output, for tools that move it (`-q`).
- **Link-time optimization** with GCC: `gcc -flto` works as it does with GNU ld.
- **Order**: functions and data stand as a list, a profile of calls, or a script wants them.
- **Smaller outputs**: `--gc-sections`, equal functions, strings and constants once, unwind records without those of dropped code, packed relocations, debug sections compressed with zlib or Zstandard.
- **Linker scripts**: `SECTIONS`, `MEMORY`, `PHDRS`, expressions, and so on, [as described here](docs/LINKER-SCRIPTS.md). They are enough for kernels such as Linux and their modules, firmware, and the script that GNU ld has built in.
- **Protection**: no memory is both writable and executable, tables of the loader are read-only after the start, and the stack isn't executable, unless you ask for it.
- **Diagnostics** with a code, a place and all references to an undefined symbol, [as text or as JSON](docs/DIAGNOSTICS.md).
- **The same bytes** from the same inputs, unless you ask for a random build ID.

What is left out, above all: link-time optimization with LLVM, several threads, and other processors than x86-64. [Here is all of it, with the reasons](docs/DIFFERENCES.md#what-npkld-lacks).

## How fast it is

| Link | npkld | ld.lld | ld.lld, one thread | GNU ld |
|---|---|---|---|---|
| "Hello" in C, 16 kB | 5.2 ms, 20 MB | 29.9 ms, 78 MB | 33.3 ms, 77 MB | 20.0 ms, 20 MB |
| part of LLVM, 57 MB | 0.90 s, 428 MB | 0.43 s, 496 MB | 0.62 s, 496 MB | 3.85 s, 402 MB |

[PERFORMANCE.md](docs/PERFORMANCE.md) says how this was measured, and why it is so.

## Documentation

| Page | What is in it |
| --- | --- |
| [Options](docs/OPTIONS.md) | every option, those that are ignored, and those that are refused |
| [Linker scripts](docs/LINKER-SCRIPTS.md) | the language, and what npkld makes of it |
| [Diagnostics](docs/DIAGNOSTICS.md) | exit codes, every message, and the JSON report |
| [Differences](docs/DIFFERENCES.md) | where npkld behaves differently from ld.lld and GNU ld, on purpose |
| [Architecture](docs/ARCHITECTURE.md) | how the program is built, and how to add to it |
| [Performance](docs/PERFORMANCE.md) | times and memory, and where they come from |
| [Testing](docs/TESTING.md) | running the tests and writing new ones |
| [Standards and versions](docs/PINS.md) | the documents it follows, and the tools it needs |
| [Specification](roadmap/plan/README.md) | what the linker has to do in detail, and the plan it was built by |

## Tests

```bash
scripts/verify_all.sh --quick
```

runs small links whose result is known, with npkld and with both other linkers, compares random links with ld.lld, feeds npkld damaged files, and checks outputs with a separate reader. [TESTING.md](docs/TESTING.md) has the details.

## License

[Apache License 2.0](LICENSE)
