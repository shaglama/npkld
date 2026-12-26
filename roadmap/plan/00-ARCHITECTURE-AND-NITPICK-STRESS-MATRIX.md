# 00 — `npkld` Architecture, the Commands It Must Take, & Known Traps

## 1. Exact Linker Contracts Audited Across `nitpick` and `npkcee`

Reading Nitpick (`3f8b455`) and `npkcee` (its `src/npkcee.npk`) establishes the exact real-world invocations `npkld` must satisfy as a drop-in linker:

1. **Nitpick Compiler & Runtime (`npkrt.o` Static Contract)**:
   - Command: `npkld -static -o <out> <program.o> .nitpick/build/npkrt.o`.
   - **`npkrt.o` `%fs:0x70` Split-Stack Invariant**: `npkrt.ll` defines `_start`, `__morestack`, `__morestack_non_split`, and calls `arch_prctl(ARCH_SET_FS = 0x1002)` itself to set the FS base; the stack boundary that Nitpick checks is then at `%fs:0x70` (with zero `PT_TLS` and strictly two undefined symbols: `main` and `npk_failsafe`). `npkld` preserves `.note.GNU-split-stack` / `.note.GNU-no-split-stack` awareness and never injects glibc TLS/CRT startup into `-static` freestanding links.
2. **`npkcee` (`npkcee.npk`) System V C17/C23 Driver Contract**:
   - `npkcee` runs the linker itself; what follows is the linker's own argument list, in order, and is what gate `AT-03` replays. A user's `-Wl,-E` reaches the linker as `-E`.
   - Always first: `--hash-style=gnu --eh-frame-hdr -m elf_x86_64`.
   - Then one of `-shared`, `-static`, or `[-pie] -dynamic-linker /lib64/ld-linux-x86-64.so.2` (glibc) or `/lib/ld-musl-x86_64.so.1` (musl); `npkcee` never passes `-no-pie`. Then `-o <out>`.
   - Then files, by full path and in this order: `[Scrt1.o | crt1.o] crti.o [crtbeginT.o | crtbeginS.o | crtbegin.o]` ... user `.o`/`.a`/`.so` ... `[-lgcc --as-needed -lgcc_s --no-as-needed -lc -lgcc | --start-group -lgcc -lgcc_eh -lc --end-group]` ... `[crtendS.o | crtend.o] crtn.o`.
   - Options that come from users and from `tests/projects.sh`: `-E` or `--export-dynamic`, `-s` (`--strip-all`), `-L<dir>`, `-l<name>`, `-l:<filename>`, `-soname`, `-rpath`, `--gc-sections`, `-z relro`, `-z now`, `-z noexecstack`.

## 2. Data-Oriented Flat-Table Pipeline & CLI Exit Codes

```
CLI & Implicit Script Expansion (libc.so GROUP/AS_NEEDED)
  -> Input Reading (.o / .a lazy index / .so dynsym)
  -> Deterministic Global Symbol Resolution, COMDAT Dedup & --gc-sections BFS
  -> SHF_MERGE String/Const Dedup, .init_array Priority Sort & GOT/PLT/TLS/IFUNC Sizing
  -> Four-load layout with RELRO, then values of the linker's own symbols
  -> Relocations and the instruction changes decided by the scan
  -> Final Byte Writer (.gnu.hash, .eh_frame_hdr, --build-id, -Map)
```
The scan decides everything that changes a size: which slots, stubs, copies and changed instructions there are (doc 02 §2.3). Layout then runs once, and nothing after it changes a size. So there's no loop between them.

- Exit codes: `0` clean link; `1` link error (undefined symbol, duplicate strong definition, relocation overflow, disallowed textrel); `2` CLI usage or file I/O failure; `3` internal `npkld` invariant defect (`failsafe`). The output is written beside its final name and renamed, so a failed link leaves no file. The seed program's own exit codes, 81 to 99, are its own and aren't part of this list.

### Kinds of output

| `LinkMode` | Options | Base | Interpreter | Relocates itself |
| :--- | :--- | :---: | :---: | :---: |
| `StaticExec` | `-static` | 0x400000 | no | only `IRELATIVE` |
| `StaticPie` | `-static -pie --no-dynamic-linker` | 0 | no | yes |
| `DynamicExec` | none | 0x400000 | yes | no, the loader does |
| `PieExec` | `-pie` | 0 | yes | no, the loader does |
| `SharedDso` | `-shared` | 0 | no | no, the loader does |
| `FlatBinary` | `-T` with `--oformat=binary` | the script's | no | no |

### Diagnostics

A diagnostic has a code, a severity and a message, and may have a **place** (file, archive member, section, offset, symbol; each only if there is one) and **related** places, each with a word on what it is. A doubled symbol has its second definition as the place and the first as a related one. Usage and file errors have no place. The report's output name and link mode are left out when the command line was wrong before they were known. Every code is one row in `src/contracts/diag_catalog.npk`; a test checks that each is raised by a fixture.

## 3. Frozen 12-Port Catalog (`PORT-01`..`PORT-12`)

| Port ID | Contract Module / Interface | Owner WP | Primary Path |
| :--- | :--- | :--- | :--- |
| `PORT-01` | `HandlesAndElf64SpecV1` (`FileId`..`FdeId`, `LinkMode`, `DefKind`, `RefFlags`) | `WP-01` | `src/contracts/handles.npk` |
| `PORT-02` | `DiagAndSessionV1` (`NPKLD-*` catalog, CLI options, single `Session`) | `WP-02` | `src/contracts/session.npk` |
| `PORT-03` | `BinaryCursorAndScriptAstV1` (bounds-checked slice reader, script AST) | `WP-06` | `src/io/cursor.npk` |
| `PORT-04` | `Elf64ObjAndDsoReaderV1` (`ET_REL`/`ET_DYN`, `SHN_XINDEX`, `SHT_GROUP`) | `WP-09` | `src/input/elf_reader.npk` |
| `PORT-05` | `UnixArchiveAndScriptV1` (`ar`/`SYM64`/thin + `GROUP`/`AS_NEEDED`/`-T`) | `WP-12` | `src/input/archive.npk` |
| `PORT-06` | `GlobalSymbolResolverV1` (precedence matrix, lazy archive memoization, `COMMON`) | `WP-16` | `src/resolve/symtab.npk` |
| `PORT-07` | `GcAndMergeFragmentsV1` (`--gc-sections` mark-sweep, `SHF_MERGE` map) | `WP-19` | `src/resolve/gc_merge.npk` |
| `PORT-08` | `TargetOpsAndGotPltTlsV1` (`TargetOps`, GOT/PLT/IFUNC/COPY/TLS slots) | `WP-22` | `src/target/x86_64_scan.npk` |
| `PORT-09` | `WxRelroPageLayoutV1` (four loads, `PT_GNU_RELRO`, `PT_TLS`, order of constructors) | `WP-26` | `src/layout/segments.npk` |
| `PORT-10` | `DynamicAndEhFrameTablesV1` (`.gnu.hash`, `.dynamic`, `.eh_frame_hdr`) | `WP-29` | `src/layout/dyn_eh.npk` |
| `PORT-11` | `X8664RelocAndRelaxEngineV1` (the 25 types of doc 02 §2.1 and the changes of §2.3 and §4) | `WP-32` | `src/reloc/apply_x64.npk` |
| `PORT-12` | `FinalElfWriterAndMapV1` (`Ehdr`/`Phdr`/`Shdr`, `--oformat=binary`, `--build-id`, `-Map`) | `WP-35` | `src/emit/writer.npk` |

## 4. Eight Known Traps

| Practitioner Failure Mode | Symptom in Naive Linkers | `npkld` Engineered Solution |
| :--- | :--- | :--- |
| **Debian/Ubuntu `libc.so` & `libm.so` are ASCII text** | `"bad ELF magic"` on `-lc` / `-lm` | Automatic magic sniffing routes non-ELF/non-`ar` inputs to `src/input/linker_script.npk` (`OUTPUT_FORMAT`, `GROUP`, `INPUT`, `AS_NEEDED`). |
| **Static vs `-static-pie` `STT_GNU_IFUNC` crash** | Immediate segfault in `__libc_start_main` (`memcpy` resolver) | `.rela.iplt` and the two names around it exist **only** in a static, position-dependent program. In the others the names stay undefined and weak, so they're 0 and glibc's own loop over them does nothing (doc 02 §3). |
| **Undefined `STB_WEAK` pulling archive members** | Bloated binaries or surprise duplicate symbols from `libgcc.a` | A weak reference alone never takes a member. The candidate is remembered, so a strong reference that comes later does (doc 02 §1.2). |
| **Library order cycles (`liba.a` <-> `libb.a`)** | Undefined references unless wrapped in `--start-group` | `lld`/`mold`-style global lazy archive symbol memoization indexes `.a` directories on sight and extracts on demand regardless of CLI order. |
| **`SHF_MERGE` section-symbol addend corruption** | Wrong string literals printed at runtime (`rodata.str1.1 + 14`) | The piece is found from the relocation's target and not from the bare addend, which in a PC-relative relocation includes the distance to the next instruction (doc 01 §1.3). |
| **`GOTPCRELX` relaxation out-of-range (>2 GiB)** | Truncated 32-bit `lea` displacement in huge binaries | Decided before layout by a bound on the whole image, so slots aren't dropped and then missed (doc 02 §2.3). |
| **`--gc-sections` dropping `.init_array` or live `.eh_frame` FDEs** | Constructors never run, or dead FDEs break binary search | The full list of roots is doc 03 §3; an FDE lives and dies with the section its first address points to. |
| **Misaligned `PT_GNU_RELRO` end address** | `ld.so` `mprotect(PROT_READ)` either leaves `.got` writable or faults `.data` | RELRO is a load of its own whose memory size ends on a page (doc 03 §1). |
