# Performance

In the December 2026 measurements below, npkld linked a small C program in about 5 ms and a 57 MB LLVM program in 0.90 s. Startup costs dominate the small link. On the large link, the multithreaded ld.lld completed in 0.43 s and GNU ld took 3.85 s. Times depend on the machine, linker build and inputs.

## Results

| Link | npkld | ld.lld | ld.lld, one thread | GNU ld |
|---|---|---|---|---|
| `hello`, 16 kB | 5.2 ms, 20 MB | 29.9 ms, 78 MB | 33.3 ms, 77 MB | 20.0 ms, 20 MB |
| `llvm`, 57 MB | 0.90 s, 428 MB | 0.43 s, 496 MB | 0.62 s, 496 MB | 3.85 s, 402 MB |
| `debug`, 56 MB | 0.49 s, 252 MB | 0.21 s, 300 MB | 0.34 s, 299 MB | 0.97 s, 137 MB |
| `debug-zlib`, 56 MB | 0.74 s, 267 MB | 0.20 s, 275 MB | 0.47 s, 274 MB | 1.17 s, 137 MB |
| `debug-zstd`, 56 MB | 0.78 s, 268 MB | 0.21 s, 274 MB | 0.38 s, 273 MB | 1.05 s, 138 MB |
| `debug-to-zlib`, 27 MB | 1.05 s, 258 MB | 0.32 s, 300 MB | 0.77 s, 295 MB | 2.81 s, 170 MB |
| `debug-to-zstd`, 21 MB | 0.70 s, 256 MB | 0.28 s, 319 MB | 0.45 s, 288 MB | 1.05 s, 170 MB |

The first column gives npkld's output size. The other columns report the median elapsed time and the median of the peak resident memory across runs. The benchmark runs each linked program and checks both its output and exit status.

- `hello` is a C program that prints a line, linked with the shared glibc.
- `llvm` is a program with LLVM's optimizer and its x86 code generator, from 223 static libraries. About 1200 of their objects go into it.
- `debug` is made of 200 C files, compiled with `-g3`. Nearly everything in it is debug information: 60 MB of debug sections, and as much again for their relocations. For `debug-zlib` and `debug-zstd` these sections are compressed in the inputs, for `debug-to-zlib` and `debug-to-zstd` in the output.

They were measured in December 2026 on a virtual machine with 16 processors of a Xeon Gold 6146 at 3.2 GHz, with Ubuntu, GCC 15.2, ld.lld 20.1.8 and GNU ld 2.46. The arguments are those that `gcc` passes to its linker, `--build-id` included. The linkers took turns, so that whatever else the machine did slowed all of them down alike. All inputs were in the page cache.

To repeat the measurements after [building npkld](../README.md#build-from-source), run

```bash
python3 tests/bench.py                  # all of them, a few minutes
python3 tests/bench.py --rounds 3 llvm  # just one, and less precisely
```

`llvm` needs the static libraries of LLVM, which are in the package `llvm-20-dev` on Debian and Ubuntu.

## Large argument lists and versioned imports

The optional `inputs` group keeps the C program small and varies the work needed to parse arguments or resolve symbols. Run it separately on each build you want to compare. Use the same toolchain and a quiet machine.

```bash
python3 tests/bench.py --rounds 7 inputs
# To compare a second build, set NPKLD to its path.
NPKLD=build/npkld-O0 python3 tests/bench.py --rounds 7 inputs
```

| Workload | Input | What it exercises |
| --- | --- | --- |
| `defsym` | 15,000 distinct `--defsym` assignments | A table indexed by interned name identifies the last assignment without scanning all earlier options. |
| `response` | One quoted soname containing 25,000 repeated characters | The response parser reuses a byte buffer and copies each completed word once. |
| `versions` | 10,000 explicit version requests against one shared library | The linker builds a sorted index on demand and searches it by name and version. Ordinary unversioned links skip this index. |

These synthetic cases make scaling problems easier to reproduce. They do not predict speedups for everyday C or C++ builds. Preparing the inputs and running the programs are outside the measured link time.

## Small links

In the same environment, `--version` alone took 28 ms with Ubuntu's `ld.lld`, which loads the LLVM shared library, 1.8 ms with GNU ld and 0.9 ms with npkld. npkld is a single static executable. It reserves virtual address space at startup and commits pages as it writes to them.

## Large links

This is where the time for `llvm` goes:

| Step | Share |
|---|---:|
| Reading archives, objects and symbols, and deciding which members are needed | 36% |
| Unwind tables, equal strings, what isn't used | 10% |
| Looking at all relocations | 10% |
| Dynamic tables and layout | 8% |
| Copying contents, applying relocations | 14% |
| Symbol table, section headers | 5% |
| Build ID | 11% |
| Writing the file | 5% |

What makes it fast, compared with a simple way of doing the same:

- **Inputs are mapped, not read.** All files lie side by side in one range of addresses, so that a place in any input is one number. Members that aren't needed are never touched.
- **Every name is stored once.** After that it's a number, and the symbol, the COMDAT group and the archive member of a name are found by this number, without a search. In `llvm`, archives and objects mention a name 850,000 times, and each of these costs one look into a hash table.
- **A place in a section of strings is found at once.** Debug information refers to its names by where they stand in the input, millions of times. A table says for every 64 bytes which string begins there.
- **Relocations stay in the inputs.** They are read where they lie, twice. All that the first pass leaves for the second is one byte for each.
- **Long tables never move.** Each has a range of addresses of its own, large enough for anything, and grows in it without copying. Long ones ask the kernel for huge pages.
- **The output is made in memory and written at once.** Contents are copied to their place a single time.

One thread does all of it. Several could do the work on contents, relocations and the build ID, which is about a third of the time. The rest depends on the order of the inputs or changes tables that everything shares. The simpler program is worth more than this third, so it stays that way.

## Debug information

npkld merges equal strings, applies the relocations of debug sections, and puts another value for code that was dropped, like the others do. It doesn't build an index (`--gdb-index`).

Compressed sections are unpacked as they are read. npkld does this with its own code, at about 250 MB/s for zlib and 210 MB/s for Zstandard. The libraries that ld.lld uses reach 310 and 660 MB/s on one processor.

With `--compress-debug-sections` npkld packs the output's debug sections, at about 70 MB/s for zlib and 140 MB/s for Zstandard. There are no levels to choose from. This is how large `debug` becomes:

| | npkld | ld.lld | GNU ld |
|---|---:|---:|---:|
| not compressed | 56.0 MB | 56.0 MB | 56.0 MB |
| `zlib` | 27.0 MB | 27.5 MB | 26.6 MB |
| `zstd` | 20.7 MB | 21.6 MB | 20.8 MB |

So Zstandard is both faster and smaller. It's also younger: take zlib if the file has to be read by older tools.

## The build ID

GCC asks for one with every link. It's a digest of the whole output, so its speed counts:

| Option | Speed | Digest |
|---|---:|---|
| `--build-id`, `--build-id=fast` | 630 MB/s | BLAKE2b, 16 bytes |
| `--build-id=md5` | 270 MB/s | MD5, 16 bytes |
| `--build-id=sha1` | 180 MB/s | SHA-1, 20 bytes |
| `--build-id=sha256` | 210 MB/s | SHA-256, 32 bytes |
| `--build-id=0xHEX` | | the number that's given |
| `--build-id=uuid` | | 16 random bytes |
| `--build-id=none` | | none |

Outputs that differ have different digests, for all practical purposes. Only somebody who sets out to can make two files with the same MD5 or SHA-1. If nothing asks for a certain kind, take the first.

## Memory

Of the 428 MB for `llvm`, 214 MB are pages of the inputs, which the kernel shares with its file cache and can drop at any time. The other half is the output, 57 MB, and the tables.

npkld works with little address space as well: `hello` can be linked under `ulimit -v 100000`, which is 100 MB. GNU ld needs 30 MB for that, ld.lld 300 MB.

The address space it reserves, 16 TiB if it gets them, costs nothing. If there is a limit, npkld takes the largest power of two that fits, and gives a quarter of that to the inputs. An input that doesn't fit is refused with `NPKLD-CLI-004`.
