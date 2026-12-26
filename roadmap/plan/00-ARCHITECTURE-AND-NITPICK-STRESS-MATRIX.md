# 00 — `npkld` Architecture, Ecosystem Link Contracts & Nitpick Stress Matrix

## 1. Exact Linker Contracts Audited Across `nitpick` and `npkcee`

Reading Nitpick (`3f8b455`) and `npkcee` (its `src/npkcee.npk`) establishes the exact real-world invocations `npkld` must satisfy as a drop-in linker:

1. **Nitpick Compiler & Runtime (`npkrt.o` Static Contract)**:
   - Command: `npkld -static -o <out> <program.o> .nitpick/build/npkrt.o`.
   - **`npkrt.o` `%fs:0x70` Split-Stack Invariant**: `npkrt.ll` defines `_start`, `__morestack`, `__morestack_non_split`, and calls `arch_prctl(ARCH_SET_FS = 0x1002)` directly to store Nitpick's split-stack boundary at `%fs:0x70` (with zero `PT_TLS` and strictly two undefined symbols: `main` and `npk_failsafe`). `npkld` preserves `.note.GNU-split-stack` / `.note.GNU-no-split-stack` awareness and never injects glibc TLS/CRT startup into `-static` freestanding links.
2. **`npkcee` (`npkcee.npk`) System V C17/C23 Driver Contract**:
   - Always passes: `--hash-style=gnu --eh-frame-hdr -m elf_x86_64`.
   - Modes: `-static`, `-shared`, `-pie` / `-no-pie`, `-dynamic-linker /lib64/ld-linux-x86-64.so.2` (glibc) or `/lib/ld-musl-x86_64.so.1` (musl).
   - CRT bracket sequence: `[Scrt1.o | crt1.o] crti.o [crtbeginT.o | crtbeginS.o | crtbegin.o]` ... user `.o`/`.a`/`.so` ... `[-lgcc --as-needed -lgcc_s --no-as-needed -lc -lgcc | --start-group -lgcc -lgcc_eh -lc --end-group]` ... `[crtendS.o | crtend.o] crtn.o`.
   - Project flags exercised by `tests/projects.sh`: `-Wl,-E` (`--export-dynamic` for Lua C modules), `-s` (`--strip-all`), `-L<dir>`, `-l<name>`, `-l:<filename>`, `-soname`, `-rpath`, `--gc-sections`, `-z relro`, `-z now`, `-z noexecstack`.

## 2. Data-Oriented Flat-Table Pipeline & CLI Exit Codes

```
CLI & Implicit Script Expansion (libc.so GROUP/AS_NEEDED)
  -> Parallel-Ready Flat Input Ingestion (.o / .a lazy index / .so dynsym)
  -> Deterministic Global Symbol Resolution, COMDAT Dedup & --gc-sections BFS
  -> SHF_MERGE String/Const Dedup, .init_array Priority Sort & GOT/PLT/TLS/IFUNC Sizing
  -> Strict 4 KiB W^X + PT_GNU_RELRO Page Layout & Synthetic Symbol Binding
  -> x86-64 Relocation & Relaxation Pass (0..42, GOTPCRELX, TLS GD/LD/IE->LE, DWARF)
  -> Final Byte Writer (.gnu.hash, .eh_frame_hdr, --build-id, -Map)
```
- Exit codes: `0` clean link; `1` link error (undefined symbol, duplicate strong definition, relocation overflow, disallowed textrel); `2` CLI usage or file I/O failure; `3` internal `npkld` invariant defect (`failsafe`).

## 3. Frozen 12-Port Catalog (`PORT-01`..`PORT-12`)

| Port ID | Contract Module / Interface | Owner WP | Primary Path |
| :--- | :--- | :--- | :--- |
| `PORT-01` | `HandlesAndElf64SpecV1` (`FileId`..`FdeId`, `LinkMode`, `SymRank`) | `WP-01` | `src/contracts/handles.npk` |
| `PORT-02` | `DiagAndSessionV1` (`NPKLD-*` catalog, CLI options, single `Session`) | `WP-02` | `src/contracts/session.npk` |
| `PORT-03` | `BinaryCursorAndScriptAstV1` (bounds-checked slice reader, script AST) | `WP-06` | `src/io/cursor.npk` |
| `PORT-04` | `Elf64ObjAndDsoReaderV1` (`ET_REL`/`ET_DYN`, `SHN_XINDEX`, `SHT_GROUP`) | `WP-09` | `src/input/elf_reader.npk` |
| `PORT-05` | `UnixArchiveAndScriptV1` (`ar`/`SYM64`/thin + `GROUP`/`AS_NEEDED`/`-T`) | `WP-12` | `src/input/archive.npk` |
| `PORT-06` | `GlobalSymbolResolverV1` (precedence matrix, lazy archive memoization, `COMMON`) | `WP-16` | `src/resolve/symtab.npk` |
| `PORT-07` | `GcAndMergeFragmentsV1` (`--gc-sections` mark-sweep, `SHF_MERGE` map) | `WP-19` | `src/resolve/gc_merge.npk` |
| `PORT-08` | `TargetOpsAndGotPltTlsV1` (`TargetOps`, GOT/PLT/IFUNC/COPY/TLS slots) | `WP-22` | `src/target/x86_64_scan.npk` |
| `PORT-09` | `WxRelroPageLayoutV1` (4-segment `W^X`, `PT_GNU_RELRO`, `.init_array` sort) | `WP-26` | `src/layout/segments.npk` |
| `PORT-10` | `DynamicAndEhFrameTablesV1` (`.gnu.hash`, `.dynamic`, `.eh_frame_hdr`) | `WP-29` | `src/layout/dyn_eh.npk` |
| `PORT-11` | `X8664RelocAndRelaxEngineV1` (relocs `0..42`, `GOTPCRELX`, TLS `GD/LD/IE->LE`) | `WP-32` | `src/reloc/apply_x64.npk` |
| `PORT-12` | `FinalElfWriterAndMapV1` (`Ehdr`/`Phdr`/`Shdr`, `--oformat=binary`, `--build-id`, `-Map`) | `WP-35` | `src/emit/writer.npk` |

## 4. Top 8 Real-World Linker Traps & `npkld` Mitigations

| Practitioner Failure Mode | Symptom in Naive Linkers | `npkld` Engineered Solution |
| :--- | :--- | :--- |
| **Debian/Ubuntu `libc.so` & `libm.so` are ASCII text** | `"bad ELF magic"` on `-lc` / `-lm` | Automatic magic sniffing routes non-ELF/non-`ar` inputs to `src/input/linker_script.npk` (`OUTPUT_FORMAT`, `GROUP`, `INPUT`, `AS_NEEDED`). |
| **Static vs `-static-pie` `STT_GNU_IFUNC` crash** | Immediate segfault in `__libc_start_main` (`memcpy` resolver) | Emits `.rela.iplt` + `__rela_iplt_start`/`__rela_iplt_end` **only** in static non-PIE executables; leaves symbols `0` in `-pie`/`-static-pie` so glibc never double-runs resolvers! |
| **Undefined `STB_WEAK` pulling archive members** | Bloated binaries or surprise duplicate symbols from `libgcc.a` | Enforced in `resolve_symbol_pair` (`phase0-seed`): `UndefinedWeak` + `LazyArchive` -> `KeepExisting` (`0`), never extracts archive member. |
| **Library order cycles (`liba.a` <-> `libb.a`)** | Undefined references unless wrapped in `--start-group` | `lld`/`mold`-style global lazy archive symbol memoization indexes `.a` directories on sight and extracts on demand regardless of CLI order. |
| **`SHF_MERGE` section-symbol addend corruption** | Wrong string literals printed at runtime (`rodata.str1.1 + 14`) | Maps `(sec_id, raw_offset)` -> `(merged_frag_id, intra_string_off)` before applying `STT_SECTION` relocations! |
| **`GOTPCRELX` relaxation out-of-range (>2 GiB)** | Truncated 32-bit `lea` displacement in huge binaries | Checks `fits_reloc_s32(S + A - P)` *before* rewriting `0x8b mov` -> `0x8d lea`; keeps GOT load safely when out of range. |
| **`--gc-sections` dropping `.init_array` or live `.eh_frame` FDEs** | Constructors never run, or dead FDEs break binary search | Seeds GC roots with `_start`, `.init*`/`.fini*`, `.preinit_array`, `SHT_NOTE`, `KEEP(...)`, and prunes FDEs by reverse-edge liveness of their target code section. |
| **Misaligned `PT_GNU_RELRO` end address** | `ld.so` `mprotect(PROT_READ)` either leaves `.got` writable or faults `.data` | Pads end of RELRO group (`.init_array`, `.fini_array`, `.dynamic`, `.got`, `.data.rel.ro`) with `align_up_pow2(addr, 4096)` before writable `.got.plt`/`.data`/`.bss` begin. |
