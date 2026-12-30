# 04 — How `npkld` Is Checked, & the Target Ladder

[docs/TESTING.md](../../docs/TESTING.md) says how to run the tests and how to write one. This document says what they have to show. The numbers `AT-01` to `AT-32` are the gates of doc 05 §3.

## 1. Pinned tools and inputs

`tests/tools.toml` names a version and a SHA-256 for everything that an answer depends on: Nitpick with its `npkrt.o`, LLVM 20.1.8, GNU `ld` and `readelf` 2.46, GCC 15.2.0, GDB 17.1, Z3 4.16.0, NIKOS 2.5.2, and the files of glibc 2.43 and of `libgcc` that get into outputs. The scripts refuse a Nitpick with another checksum, and an LLVM or NIKOS of another version. The rest is written down, so that a result that changes can be traced to a tool that did.

- A missing tool fails its gate.
- Passed, failed and not run are counted apart.
- Every gate has a directory of its own, and builds the programs that it runs beside `build/npkld` itself. So nothing depends on what an earlier run left behind.
- The rungs 1 and 3 to 6 use the repositories `npkcee`, `npkasm`, `npkmake` and `noom` beside this one, and never write to them. Rung 3 needs musl, which `tests/tools.toml` doesn't name.

## 2. The audit of an output (`tests/elf_audit.py`)

A separate reader of ELF, which shares no code with `npkld`. It's given the output, the options and, where there are some, the inputs. It works out for itself what should be there, and writes an `ElfAuditReportV1`.

| Check | What must hold |
| :--- | :--- |
| `Mapping` | `p_offset ≡ p_vaddr` modulo `p_align`; ranges inside the file; `p_filesz ≤ p_memsz`; loads in ascending order, with no page in two loads whose rights differ; none writable and executable. `PT_GNU_STACK` may be executable only if the command line had `-z execstack` |
| `Sections` | Each loaded section is inside one load, NOBITS only behind the file part, `.tdata` and `.tbss` as doc 03 §1 |
| `Relro` | It starts where a load does and ends at a page; it holds `.dynamic`, `.got`, the arrays, and `.got.plt` exactly when binding is immediate; no page of it has `.data` or `.bss` |
| `Exports` | The set is worked out from the inputs and options, and must be equal to the defined part of `.dynsym` |
| `GnuHash` | `symoffset` is the first export; **looking up** each export by the loader's algorithm gives its own index; 1,000 names that aren't there give nothing; every chain ends. The same for `.hash`, if there is one |
| `Versions` | Each version that the image defines or needs has the hash of its name and a number of its own, those that it needs belong to a library in `DT_NEEDED`, and each name in `.dynsym` has one that's there |
| `DynamicTags` | Each tag of doc 03 §2.1, present exactly when it should be, with the value worked out again |
| `Relocations` | The dynamic ones are in the loader's order and point into writable places, also those that are packed in `.relr.dyn`. Each field that the linker filled in is computed again from the inputs' values and the output's addresses. That needs to know where each section went, so it isn't done with archives, `--gc-sections` or a linker script. Changed instructions must be one of the allowed forms with the same target. With `--emit-relocs`, no relocation of an input may be missing |
| `KeptRelocations` | Each relocation that `--emit-relocs` left says what's in its field (doc 03 §9): its value is worked out from the output's own symbols, and a slot of the GOT is looked into. The headers of the sections that hold them are right |
| `Stubs` | The PLT consists of the instructions of doc 03 §2.3 and nothing else. Each stub jumps through a slot that the loader fills; each lazy slot leads to the request for its own relocation at first; and if the property note says so, each entry begins with `ENDBR64` |
| `UnwindTable` | Sorted, one entry for each kept FDE that covers something, each pointing at the record that covers its address |
| `Compressed` | A section with `SHF_COMPRESSED` isn't loaded, has the alignment 8, begins with a method that is known, an alignment that is a power of two, and a length that isn't less than its own, and unpacks to just that length |

The audit itself is tested (`AT-22`):

- It passes 135 outputs, which are 27 sets of options in five kinds of link, and 24 outputs together with their inputs.
- It's given 61 outputs with one planted fault each, such as a wrong `symoffset`, RELRO a page short, a swapped hash chain, a relocation off by 4, or a compressed section that ends early. The check that is named for the fault must find it.

It looks at the file only. Whether the kernel and the loader protect what they should is seen by a program that writes to its GOT and to a string, each in a child process, and must get a signal at that address (`AT-16`).

## 3. The other oracles

**Small links whose result is known** (`tests/semantics`, `AT-28`). Each case links something for one question, such as "which of two definitions wins?", and knows the answer from the ELF specifications or by thinking. All cases run with `npkld`, with `ld.lld` and with GNU `ld`. If one of the two others sees a case differently, the case must name it and say why. So no case can expect what only `npkld` does without anybody noticing. Each image that `npkld` makes is also audited, as far as that needs neither its inputs nor its options (`check_tables`). Together the cases raise every diagnostic code that can be raised.

**Against `ld.lld`** (`tests/diff_lld.py`, `AT-24`). 5,000 numbered links from a generator that says of each whether it should work, and if so, what the program prints. Both linkers must do as it says. "Both failed" is no pass for a job that should link. In every fourth job `npkld -r` joins some of the inputs first, and in every third the objects of the archives stand between `--start-lib` and `--end-lib`. Both linkers must still make the same program of them. Every fifth keeps its relocations, unless it's linked with `-s`, and two of seven are linked with `--icf`. The audit looks at the tables of all that `npkld` makes.

**Every relocation of real programs** (`tests/relocations`, `AT-32`). A program in C and C++ has what compilers make relocations for: tables of strings, functions and code, thread-local variables, IFUNC, virtual tables, exceptions, common and absent symbols, large arrays. An assembly file adds the types and instructions that compilers write rarely. GCC and Clang compile it in 25 ways, and each is linked as a program and as a library with a program, with the C and C++ libraries inside or not, some through two steps of `-r`. Each program prints what is known.

`checker.py` shares no code with `npkld`. It takes from the map where each section went, and follows each relocation of each input from there, those of the C library's members too: what the field holds, what the loader will put into a slot, whether a changed instruction does the same with the same register. That must be what the input names. Merged strings and constants are compared by their contents, and unwind records one by one. All types that assemblers write and all changes of instructions must come up. Then some 50 of the fields it has read are changed in each output, and it must find each. The same runs with `ld.lld` (`--linker lld`), so the rules aren't only `npkld`'s; what `ld.lld` does otherwise is named in `run_relocations.py`.

**Damaged inputs** (`tests/malformed_elf.py`, `AT-25`). 33 written by hand, such as counts and offsets at their maximum, a script that includes itself, or an archive member longer than the file; and 100,000 numbered ones, made by damaging good inputs. Every fourth is linked with options that are rarely used, and with every tenth one, a damaged file for one of the options about the order of sections is read too. Each has 10 seconds and may write 256 MiB.

| What `npkld` does | Verdict |
| :--- | :--- |
| exit 1 | it must have printed a diagnostic |
| exit 0 | the output must pass the audit; what a damaged linker script asked for isn't audited |
| exit 2 | only when the output would be over the limit, or when a damaged linker script names a file that isn't there |
| exit 3, a signal, no end | failure |

Every tenth input is also joined with `-r`, by the same rules. If that gives an object, linking it must end like linking the input itself. Another tenth is linked again between `--start-lib` and `--end-lib`, and with a third one a damaged program gives its names to `--just-symbols`, both by the same rules. In two of five links, and in two of three joined objects, the debug sections are packed as well. Every third link keeps its relocations. One of the good inputs is an object with GCC's own code; a small program that takes any such object stands for `lto-wrapper`.

**Compressed sections** (`tests/unpack.py`, `AT-29`). Objects with 60 sections of random contents each, packed as zlib and Zstandard with other levels, strategies and pieces, must come out as they went in. `npkld` then packs the same contents in both ways, and Python's libraries must unpack them to the same bytes. Then the packed data is damaged. `npkld` refuses it (`NPKLD-ELF-007`), or accepts it where no checksum could tell.

**Names of C++ and Rust** (`tests/demangle.py`, `AT-30`). 855 symbols and what each stands for. Most come from GCC and Clang, which compiled one source with all kinds of templates and expressions; the others are written by hand. The texts are those of `c++filt`, except where the file says why not. `tests/rust_names.py` makes 20,000 more: it builds something at random that Rust could name, and writes both its symbol and its text. Then 50,000 of all these are damaged. `npkld` may show anything for these, but it mustn't fail. A few more would give a text without end or are nested very deeply, and have to be given up at once.

**Version scripts** (`tests/version_scripts.py`, `AT-31`). 500 numbered scripts with up to three versions, whose names and patterns get in each other's way: behind `global:` and `local:`, for C and for C++. A library linked with one has to export the same names in the same versions as from GNU `ld`. Those that GNU `ld` refuses, since it doesn't take every name twice, are only counted.

**The loader and the debugger** (`tests/unwind_dlopen.py`). With glibc, with and without `LD_BIND_NOW=1`:

- Exceptions through three functions, linked with and without `--gc-sections`, and `backtrace` with the expected names.
- GDB stops at a stated line and prints a stated variable.
- `dlopen` of libraries with each TLS model that a library can have.

**The same bytes again** (`tests/repeat.py`, `AT-21`). The same link in two directories, with another environment, and with the inputs copied to other names, gives the same file. The build ID is the one that `b2sum`, `md5sum`, `sha1sum` or `sha256sum` work out from the file, and with `uuid` another one each time.

**Proofs** (`AT-01`, `AT-02`). The range tests, `align_up`, the offsets of thread-local variables and the hash step are Nitpick functions whose `requires` states their domain. A seed program tries them at both ends of it. NIKOS shows that nothing in them can overflow, divide by zero or shift too far.

**The documents** (`tests/check_docs.py`). Every option and every diagnostic code is described, every path and every link leads somewhere, and the examples work.

## 4. The ladder

Every rung links with `npkld` alone. A directory in front of `PATH` has programs named `ld`, `ld.lld`, `ld.bfd`, `ld.gold`, `ld.mold` and so on that fail when they're called, so no other linker can slip in. How the inputs were made is another matter: LLVM and `npkcee` compile them.

| Rung | Target | Passes when |
| :---: | :--- | :--- |
| **1** | Nitpick programs, static | `npkld`, linked by `ld.lld`, links itself to N1; N1 links the same objects to N2; N1 and N2 are the same bytes, and N1 passes gate `AT-27` and all cases of `AT-28`. `npkasm`, linked by N1, assembles a program that runs, and `npkmake`, linked by N1, carries out a build |
| **2** | Freestanding programs and `-T` images | A kernel image with a gap and a NOBITS section has the same bytes as `ld.lld`'s, and boots to its message in QEMU |
| **3** | C programs through `npkcee` | The 220 programs of `c-testsuite`, at `-O0` and `-O2`, as `-no-pie`, `-pie` and `-static`, with glibc and musl: the expected output of each comes with the suite |
| **4** | TLS, IFUNC, `dlopen` | A thread-local variable aligned to 64 bytes in 8 threads, which call an IFUNC whose resolver runs once; Lua linked with `-E` loads a module that calls back |
| **5** | `npkcee`'s set of real programs | Their own tests pass: QOI, xxHash, LZ4, Lua, SQLite's `fuzzcheck`, zlib, libpng, and chibicc building itself in three stages |
| **6** | The whole native chain | `npkc`, linked by `npkld`, compiles the seed program, and `npkcee` a C program; both programs, linked by `npkld`, print what they should. The game *noom*, its Nitpick version built by the one and its C version by the other, gives the digest that its README names after 720 tics, with the same frames and sound from either. Its test in a window is reported by itself |
