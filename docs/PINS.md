# Standards and versions

What npkld follows, and the versions of the tools that it is built and tested with.

## Standards

| Subject | Document |
| --- | --- |
| x86-64: relocation types, GOT and PLT, shortened GOT loads, IFUNC, unwind tables | *System V Application Binary Interface, AMD64 Architecture Processor Supplement* ([psABI](https://gitlab.com/x86-psABIs/x86-64-ABI)), version 1.0, chapters 3 to 5. The relocation types are those from 0 to 51, with the ones for APX. |
| ELF: sections, symbols, groups, extended numbering, mergeable sections, program headers | *System V Application Binary Interface* (gABI), edition 4.1, with its later drafts |
| Compressed sections | gABI, "Section Compression", with [`ELFCOMPRESS_ZSTD`](https://groups.google.com/g/generic-abi/c/satyPkuMisk). The data itself: RFC 1950 and 1951 (zlib), RFC 8878 (Zstandard) |
| Compact relocations | [CREL](https://groups.google.com/g/generic-abi/c/ppkaxtLb0P0), as proposed for the gABI in 2024 and as Clang 20 writes it with `-Wa,--crel,--allow-experimental-crel` |
| Packed relative relocations | [`SHT_RELR`](https://groups.google.com/g/generic-abi/c/bX460iggiKg), as accepted for the gABI: an even entry is an address, an odd one a bitmap |
| Thread-local variables | Ulrich Drepper, *ELF Handling For Thread-Local Storage*, version 0.21, section 4.4 |
| Descriptors for thread-local variables | Alexandre Oliva, [*Thread-Local Storage Descriptors for IA32 and AMD64/EM64T*](https://www.fsfla.org/~lxoliva/writeups/TLS/RFC-TLSDESC-x86.txt), version 0.9.6 |
| Unwind tables, `.eh_frame_hdr`, symbol versions | *Linux Standard Base Core Specification* 5.0, and what glibc and GNU ld do beyond it: `.gnu.hash`, `PT_GNU_RELRO`, `PT_GNU_STACK` |
| Names of C++ | [*Itanium C++ ABI*](https://itanium-cxx-abi.github.io/cxx-abi/abi.html), section 5.1 |
| Names of Rust | [RFC 2603](https://rust-lang.github.io/rfcs/2603-rust-symbol-name-mangling-v0.html) and the [*v0 Symbol Format*](https://doc.rust-lang.org/rustc/symbol-mangling/v0.html) of the rustc book, for symbols that begin with `_R`. RFC 3492 (Punycode) |
| Link-time optimization | [*Linker Plugin Interface*](https://gcc.gnu.org/wiki/whopr/driver) of GCC's wiki: the words for what becomes of a symbol, and the list of names in an object. What GCC passes to its `lto-wrapper` was observed with `gcc -v -save-temps` |
| Debug information | *DWARF Debugging Information Format*, versions 2 to 5: the line tables and the entries for variables, for messages, and what becomes of references to dropped code |
| Package notes | [UAPI.8](https://uapi-group.org/specifications/specs/package_metadata_for_executable_files/), *Package Metadata for Executable Files*, version 1.0 |
| Digests for the build ID | RFC 7693 (BLAKE2b), FIPS 180-4 (SHA-1, SHA-256), RFC 1321 (MD5) |
| The order of functions by who calls whom | Guilherme Ottoni and Bertrand Maher, *Optimizing Function Placement for Large-Scale Data-Center Applications*, CGO 2017 |
| Linker scripts and options | the manual of GNU ld 2.46, and what ld.lld 20.1.8 does. Where they differ, see [DIFFERENCES.md](DIFFERENCES.md). |

## Tools

[`tests/tools.toml`](../tests/tools.toml) has these versions with the checksums of the programs and of the files that are linked, such as `crt1.o`. The scripts in `scripts/` refuse another Nitpick, LLVM or NIKOS.

| Tool | Version | What for |
| --- | --- | --- |
| Nitpick | commit `2ab8d2c4b258` | the compiler; `scripts/toolchain.sh` fetches and builds it in `.nitpick/` |
| LLVM: `opt`, `llc`, `ld.lld`, `clang`, `llvm-as`, `llvm-dwarfdump` | 20.1.8 | building npkld, compiling tests, and comparing with ld.lld |
| GNU ld, `readelf` | 2.46 | comparing outputs |
| GCC | 15.2.0 | the driver in the tests |
| glibc | 2.43 | what test programs are linked with |
| GDB | 17.1 | is the debug information right? |
| NIKOS | 2.5.2 | proofs about the contracts |
| Z3 | 4.16.0 | for `prove` statements in Nitpick; npkld has none so far |

To move to another version, change `tests/tools.toml`, run `scripts/verify_all.sh`, and look at every case whose result is new. The checksums of a tool are those of `sha256sum` over the program itself.
