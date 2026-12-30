# npkld

[![CI](https://github.com/shaglama/npkld/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/shaglama/npkld/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

**npkld is an ELF linker for x86-64 Linux, written in [Nitpick](https://github.com/alternative-intelligence-cp/nitpick).** Use it with GCC, Clang or Nitpick to build executables, shared libraries, relocatable objects and flat binary images. The linker itself is a single static executable, built from the specifications without code from other linkers.

**Status** — Version 0.1.0 is experimental. npkld links itself and runs the test suites of projects including SQLite, Lua, zlib and libpng. It supports GCC LTO and native Clang objects. It runs single-threaded and cannot link LLVM bitcode or 32-bit objects. Check the [compatibility guide](docs/DIFFERENCES.md) before switching a build.

## Build from source

On x86-64 Linux, install Git, standard shell tools and **LLVM 20.1.8** with `opt`, `llc`, `ld.lld` and `llvm-as`. Set `LLVM_BIN` to the directory containing those tools. From the repository root, run

```bash
export LLVM_BIN=/usr/lib/llvm-20/bin
scripts/toolchain.sh
scripts/build.sh -O2 src/npkld.npk
build/npkld --version
```

`scripts/toolchain.sh` fetches the [pinned compiler](tests/tools.toml) into `.nitpick/`, builds it and checks its outputs. Subsequent builds reuse it. The linker is now at `build/npkld`.

## Link a C program

These examples use GCC, Clang and the system C development files. Both compilers supply the startup objects and libraries. Each command uses npkld for this link only. The `-Wl,-v` flag prints the linker version and continues linking.

```bash
mkdir -p build/demo/bin
cat > build/demo/hello.c <<'EOF'
#include <stdio.h>
int main(void) { puts("Hello from npkld"); }
EOF

# GCC looks for a program named ld in the directory given to -B.
ln -sfn "$PWD/build/npkld" build/demo/bin/ld
gcc -B"$PWD/build/demo/bin/" -Wl,-v build/demo/hello.c -o build/demo/hello
build/demo/hello

# Clang accepts the path to the linker directly.
"$LLVM_BIN/clang" --ld-path="$PWD/build/npkld" -Wl,-v build/demo/hello.c -o build/demo/hello-clang
build/demo/hello-clang
```

Each link should print `npkld 0.1.0` followed by its compatibility note. Both programs should print `Hello from npkld`.

## Use it in a project

For a GCC project that honors `LDFLAGS`, use the directory from the example above. Replace `/path/to/project` with the project's source directory.

```bash
make -C /path/to/project LDFLAGS="-B$PWD/build/demo/bin/"

cmake -S /path/to/project -B build/project \
  -DCMAKE_EXE_LINKER_FLAGS="-B$PWD/build/demo/bin/" \
  -DCMAKE_SHARED_LINKER_FLAGS="-B$PWD/build/demo/bin/"
cmake --build build/project
```

For a freestanding program that provides its own `_start`, invoke the linker directly. This example writes a map of the input sections and their final addresses.

```bash
build/npkld -static -o prog -Map=prog.map start.o other.o
```

If a link fails, look up its [diagnostic code](docs/DIAGNOSTICS.md). Add `--json-diag=link.json` for a machine-readable report or `--reproduce=link.tar` to save the inputs and arguments for replay. Pass these options through a compiler with `-Wl,`. Check the contents of a replay archive before sharing it.

## Capabilities

- **Inputs and outputs** include regular and thin archives, shared libraries, raw data, compressed debug sections, static and dynamic executables, PIE, static PIE, shared objects, partial links (`-r`) and flat images.
- **Symbol resolution** supports weak and common symbols, thread-local storage, IFUNC, symbol versions, `--wrap` and `--defsym`. Archives can precede their users. Use `--warn-backrefs` to check for order dependencies and `--warn-common` to find conflicting declarations.
- **Layout and size** can be controlled with [linker scripts](docs/LINKER-SCRIPTS.md), profile-guided section ordering, `--gc-sections`, identical code folding, packed relocations, and zlib or Zstandard debug compression.
- **Reproducible builds** produce the same bytes from the same inputs by default. A random build ID (`--build-id=uuid`) or zero shuffle seed (`--shuffle-sections=PATTERN=0`) requests randomness.

## Tests

With Python 3, Make, GCC and G++, GNU binutils, Clang and `llvm-ar` installed alongside the build tools, start with

```bash
scripts/verify_all.sh semantics docs
```

This builds both optimization levels, runs the linker behavior tests and checks the documentation, including the C example above. See [Testing](docs/TESTING.md) for the full requirements, the [GitHub CI command](docs/TESTING.md#on-github) and how to run one case.

## Reference

| Guide | Contents |
| --- | --- |
| [Options](docs/OPTIONS.md) | Command-line syntax, defaults, ignored flags and unsupported options |
| [Linker scripts](docs/LINKER-SCRIPTS.md) | Section placement, memory regions, program headers and expressions |
| [Diagnostics](docs/DIAGNOSTICS.md) | Error codes, suggested fixes, exit status and JSON format |
| [Compatibility](docs/DIFFERENCES.md) | Differences from GNU ld and ld.lld |
| [Architecture](docs/ARCHITECTURE.md) | The linking process, data structures and source files |
| [Performance](docs/PERFORMANCE.md) | Benchmarks, peak memory and how to reproduce measurements |
| [Testing](docs/TESTING.md) | Test dependencies, CI and writing regression cases |
| [Standards and versions](docs/PINS.md) | ABI specifications and toolchain versions |
| [Design plan](roadmap/plan/README.md) | Original requirements and implementation stages |

## License

[Apache License 2.0](LICENSE)
