# 04 — How `npkld` Is Checked, & the Target Ladder

## 1. Pinned tools and inputs

`tests/tools.toml` names version and SHA-256 of `ld.lld` 20.1.8, GNU `ld`, GCC and Clang, `readelf`, `llvm-dwarfdump`, GDB, Z3 4.16.0, NIKOS, `npkc`, `npkrt.o`, and of the glibc, musl and `libgcc` files that are linked. A missing tool fails its gate. Passed, failed and not run are counted apart, and a gate with something not run isn't passed.

## 2. The audit of an output (`tests/elf_audit.py`)

A separate reader of ELF, which shares no code with `npkld`. It's given the output **and the inputs**, and works out for itself what should be there. It writes an `ElfAuditReportV1`.

| Check | What must hold |
| :--- | :--- |
| Mapping | `p_offset ≡ p_vaddr` modulo `p_align`; ranges inside the file; `p_filesz ≤ p_memsz`; loads in ascending order, with no page in two loads whose rights differ; none writable and executable. `PT_GNU_STACK` may be executable only if the command line had `-z execstack` |
| Sections and segments | each loaded section inside one load, NOBITS only behind the file part, `.tdata`/`.tbss` as doc 03 §1 |
| RELRO | starts at a load's start; ends at a multiple of the page size; holds `.dynamic`, `.got`, the arrays, and `.got.plt` exactly when `-z now`; no page of it has `.data` or `.bss` |
| Exports | the set is worked out from the inputs and options, and must be equal to the defined part of `.dynsym` |
| `.gnu.hash` | `symoffset` is the first export; **looking up** each export by the loader's algorithm gives its own index; 1,000 names that aren't there give nothing; every chain ends |
| Dynamic tags | each tag of doc 03 §2.1, present exactly when it should be, with the value recomputed |
| Relocations | each relocation of a kept section is recomputed from the inputs' values and the output's symbol addresses, and the bytes in the output compared. Changed instructions are decoded and must be one of the allowed forms with the same target |
| Unwind table | sorted, one entry for each kept FDE, each pointing at the record that covers its address |

Address arithmetic with ranges, such as "no two pages overlap", may be given to Z3 or done with integers; the check is the same.

The audit is tested itself: 30 outputs with one planted fault each (a wrong `symoffset`, RELRO one page short, a swapped hash chain, a relocation off by 4) must each be caught by the named check.

**Protection at run time** is another test: a program tries to write to its GOT and to a string, in a child process, and must get a signal at that address.

## 3. The other oracles

- **Against `ld.lld`** (`tests/diff_lld.py`). 5,000 link jobs from fixed seeds. The generator says of each whether it should link, and if not, which error is due; if so, what the program prints. A case passes when (a) `npkld` does what the generator says, and (b) `ld.lld` does too, or the case is on the list of stated differences. Exit codes of the linkers and of the programs are compared separately. "Both failed" never counts as a pass for a job that should link. The program prints the values and addresses' equalities that it's about.
- **Damaged inputs** (`tests/malformed_elf.py`). 100,000 from fixed seeds and a corpus, each with 10 seconds, 1 GiB and 256 MiB of output. Exit 1 needs a diagnostic. Exit 0 is allowed, and then the audit must pass. Exit 2, 3, a signal or a limit is a failure. Directed cases: every count and offset field at its maximum, a script that includes itself, a compressed section, an archive member that says it's longer than the file.
- **The loader and the debugger** (`tests/unwind_dlopen.py`). Each program runs with `LD_BIND_NOW=1` and without, under glibc and musl. Exceptions through three functions, one of them dropped and re-added by `--gc-sections`. `backtrace()` with the expected names. GDB stops at a stated line and prints a stated variable. `dlopen` of a library with each TLS model.
- **The same bytes again** (`tests/repeat.py`). The same link in two directories, with another `TMPDIR`, `LANG`, clock and user, and with the inputs copied, gives the same file. The build ID is compared with one worked out by `sha256sum` and `sha1sum` in the test.
- **Proofs.** Range tests, `align_up`, the TLS offset and the hash step are compared with formulas for all inputs in their stated domains, as in `npkasm`'s plan: `align_up` for a power of two from 1 to 2⁴⁰ and an address up to 2⁶²; the filter's shift from 0 to 31. Outside its domain a function has no answer to give, and its `requires` says so. The hash of `main` is 2,090,499,946, and with shift 26 its two bits are 42 and 31: the mask is `0x0000040080000000`.

## 4. The ladder

Every rung links with `npkld` alone, and `strace` or a wrapper named `ld.lld` in `PATH` that fails shows that no other linker ran **during the rung's links**. How the inputs were made is stated and isn't covered by that.

| Rung | Target | Passes when |
| :---: | :--- | :--- |
| **1** | Nitpick programs, static | `npkld`, linked by `ld.lld`, links itself to N1; N1 links the same objects to N2; N1 and N2 are the same bytes, and N1 passes the suite. `npkasm` and `npkmake` linked the same way pass theirs, once they exist |
| **2** | Freestanding programs and `-T` images | A kernel image with a gap and a NOBITS section has the same bytes as `ld.lld`'s, and boots to its message in QEMU |
| **3** | C programs through `npkcee` | The 220 programs of `c-testsuite`, at `-O0` and `-O2`, as `-no-pie`, `-pie` and `-static`, with glibc and musl: the expected output of each comes with the suite |
| **4** | TLS, IFUNC, `dlopen` | The fixtures of doc 02 §3 and §4, run by 8 threads; Lua linked with `-E`, loading a module that calls back |
| **5** | `npkcee`'s set of real programs | Their own tests pass: QOI, xxHash, LZ4, Lua, SQLite's `fuzzcheck`, zlib, libpng, and chibicc building itself in three stages |
| **6** | The whole native chain | `npkc` and `npkcee`, linked by `npkld`, pass their suites. The game *noom*, built with them, gives the digest `2102df0305e182c1` after 720 tics; its window test is a separate line |

*noom*'s source, its input recording and the way its digest is made aren't pinned here (doc 05 §5). Until they are, that part of rung 6 can't be run, and the rest can.
