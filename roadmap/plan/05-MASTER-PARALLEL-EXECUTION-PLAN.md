# 05 — `npkld` Master Execution Plan (40 Work Packages, 6 Tracks, 26 Gates)

> **Single-Writer vs Multi-Agent Note**: All shared types reside in `src/contracts/*.npk` (`WP-00`..`WP-04`). A single writer can execute `Stage 0 -> Stage 5` sequentially, or 6 parallel workers can execute `Tracks A..F` (`WP-05`..`WP-36`) with `0` file-path collisions (enforced mechanically by `check_npkld_plan.py`).

## 1. Stage Roadmap (`Stage 0`..`Stage 5`)

- **Stage 0 (`WP-00`..`WP-04`)**: Frozen contracts (`handles.npk`, `elf64_spec.npk`, `diag_catalog.npk`, `session.npk`), `scripts/build.sh`, and `NIKOS` seed proof.
- **Stage 1 (`WP-05`..`WP-14`)**: GNU/LLVM-compatible CLI parser, bounds-checked `BinCursor`, ELF64 `.o`/`.so` reader (`SHN_XINDEX`, `SHT_GROUP`), Unix/GNU/SYM64/thin `ar` reader, and implicit/freestanding linker-script + `--version-script` parser.
- **Stage 2 (`WP-15`..`WP-20`)**: Global symbol table, precedence matrix, lazy archive memoization, `COMMON` merging, `--gc-sections` BFS mark-sweep, and `SHF_MERGE | SHF_STRINGS` fragment deduplicator (`Rung 1` static `npkrt.o` link unlocks at end of Stage 2/3!).
- **Stage 3 (`WP-21`..`WP-30`)**: `TargetOps` x86-64 relocation scanner (GOT/PLT/COPY/IFUNC/TLS slot allocation), 4 KiB `W^X` + `PT_GNU_RELRO` page layout, `.init_array` priority sorting, synthetic symbols, `.gnu.hash`, `.dynamic`, `.plt`/`.plt.got`, and `.eh_frame` GC + `.eh_frame_hdr`.
- **Stage 4 (`WP-31`..`WP-36`)**: x86-64 relocation applicator (`0..42`), `GOTPCRELX` `mov->lea` relaxation, 4-model TLS byte rewrites (`GD/LD/IE->LE`), DWARF `-g` relocation, `--build-id=sha1|fast`, `--oformat=binary`, `-Map`, and Z3 ELF auditor.
- **Stage 5 (`WP-37`..`WP-39`)**: Top-level `npkld` driver integration, 5k `ld.lld` differential suite + 100k corrupted-ELF zero-ICE fuzzer, and Rungs 1–6 trophy verification (`npkc`, `npkcee`, `npkasm`, `noom`).

## 2. Work Package Table (`WP-00`..`WP-39`)

| WP ID | Stage / Track | Tier | Owned Paths | Ports (`Consumed -> Provided`) | Deliverables & Gate |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `WP-00` | `Stage 0` | `TIER-S` | `scripts/build.sh` | `NONE -> NONE` | Out-of-tree `npkc --extra-picky=no-wildx` builder (`AT-01`) |
| `WP-01` | `Stage 0` | `TIER-M` | `src/contracts/handles.npk`, `src/contracts/elf64_spec.npk` | `NONE -> PORT-01` | 13 `int64` handles, precedence/reloc/RELRO/`.gnu.hash` specs (`AT-01`, `AT-02`) |
| `WP-02` | `Stage 0` | `TIER-M` | `src/contracts/diag_catalog.npk`, `src/contracts/session.npk` | `PORT-01 -> PORT-02` | `NPKLD-*` catalog, link options, single `Session` (`AT-01`) |
| `WP-03` | `Stage 0` | `TIER-M` | `src/contracts/elf_raw.npk` | `PORT-01 -> NONE` | Exact ELF64 constants (`SHT_*`, `SHF_*`, `PT_*`, `DT_*`, `R_X86_64_*`) (`AT-02`) |
| `WP-04` | `Stage 0` | `TIER-M` | `src/contracts/ir_link.npk` | `PORT-01, PORT-02 -> NONE` | Frozen `InputFile`, `InputSec`, `MergeFrag`, `Symbol`, `OutSec`, `Phdr` (`AT-02`) |
| `WP-05` | `Stage 1 / Track A` | `TIER-M` | `src/driver/cli.npk`, `src/driver/search_paths.npk` | `PORT-01, PORT-02 -> NONE` | Full `ld.lld`/`npkcee.npk` CLI flag parser (`-L`, `-l`, `-z`, `--as-needed`) (`AT-03`) |
| `WP-06` | `Stage 1 / Track A` | `TIER-M` | `src/io/cursor.npk` | `PORT-01, PORT-02 -> PORT-03` | Total bounds-checked `BinCursor` & `ScriptAst` structures (`AT-04`) |
| `WP-07` | `Stage 1 / Track A` | `TIER-S` | `src/io/diag_json.npk` | `PORT-02 -> NONE` | Structured `NPKLD-*` diagnostic & `--json-diag` formatter (`AT-03`) |
| `WP-08` | `Stage 1 / Track B` | `TIER-M` | `src/input/elf_validate.npk` | `PORT-03 -> NONE` | ELF64 header, `SHN_XINDEX`, and section-bounds verifier (`AT-04`) |
| `WP-09` | `Stage 1 / Track B` | `TIER-H` | `src/input/elf_reader.npk` | `PORT-02, PORT-03 -> PORT-04` | `.o` & `.so` reader (`SHT_GROUP` COMDAT, `.dynsym`, `.gnu.version*`) (`AT-04`, `AT-05`) |
| `WP-10` | `Stage 1 / Track B` | `TIER-M` | `src/input/eh_split.npk` | `PORT-04 -> NONE` | `.eh_frame` length-prefixed CIE & FDE record splitter (`AT-05`) |
| `WP-11` | `Stage 1 / Track B` | `TIER-M` | `src/input/linker_script.npk` | `PORT-03 -> NONE` | Debian/Ubuntu `GROUP`/`AS_NEEDED` + `-T` `ENTRY`/`SECTIONS` parser (`AT-06`) |
| `WP-12` | `Stage 1 / Track B` | `TIER-H` | `src/input/archive.npk` | `PORT-03, PORT-04 -> PORT-05` | Unix/GNU/`SYM64`/BSD/thin `ar` directory reader + script dispatcher (`AT-06`, `AT-07`) |
| `WP-13` | `Stage 1 / Track B` | `TIER-S` | `src/input/version_script.npk` | `PORT-03 -> NONE` | `--version-script` global/local/wildcard visibility parser (`AT-07`) |
| `WP-14` | `Stage 2 / Track C` | `TIER-M` | `src/resolve/intern.npk` | `PORT-01, PORT-02 -> NONE` | Flat FNV-1a symbol-name interner (`0` allocation views) (`AT-08`) |
| `WP-15` | `Stage 2 / Track C` | `TIER-M` | `src/resolve/comdat_common.npk` | `PORT-04 -> NONE` | `GRP_COMDAT` first-wins filter & `SHN_COMMON` max-size/align merger (`AT-08`) |
| `WP-16` | `Stage 2 / Track C` | `TIER-H` | `src/resolve/symtab.npk` | `PORT-04, PORT-05 -> PORT-06` | Global symbol precedence engine + lazy archive memoization queue (`AT-08`, `AT-09`) |
| `WP-17` | `Stage 2 / Track C` | `TIER-M` | `src/resolve/synth_syms.npk` | `PORT-06 -> NONE` | `__start_`/`__stop_`, `__ehdr_start`, `_DYNAMIC`, `__rela_iplt_*` rules (`AT-09`) |
| `WP-18` | `Stage 2 / Track C` | `TIER-H` | `src/resolve/str_merge.npk` | `PORT-04 -> NONE` | `SHF_MERGE / SHF_STRINGS` & fixed-stride dedup + interior-offset map (`AT-10`) |
| `WP-19` | `Stage 2 / Track C` | `TIER-H` | `src/resolve/gc_merge.npk` | `PORT-06 -> PORT-07` | `--gc-sections` BFS mark-sweep (preserving `.init_array`/notes/roots) (`AT-10`, `AT-11`) |
| `WP-20` | `Stage 3 / Track D` | `TIER-M` | `src/target/target_ops.npk` | `PORT-01, PORT-02 -> NONE` | Modular `TargetOps` dispatch table (x86-64 primary + secondary hooks) (`AT-12`) |
| `WP-21` | `Stage 3 / Track D` | `TIER-H` | `src/target/tls_ifunc_plan.npk` | `PORT-06, PORT-07 -> NONE` | IFUNC `.iplt` planner & 4-model TLS (`GD`/`LD`/`IE`/`LE`) eligibility check (`AT-13`) |
| `WP-22` | `Stage 3 / Track D` | `TIER-H` | `src/target/x86_64_scan.npk` | `PORT-06, PORT-07 -> PORT-08` | Relocation pre-pass allocating `.got`, `.plt`, `.plt.got`, and `COPY` slots (`AT-12`, `AT-13`) |
| `WP-23` | `Stage 3 / Track D` | `TIER-S` | `src/target/plt_stubs.npk` | `PORT-08 -> NONE` | Canonical 16-byte `.plt` & 8-byte `.plt.got` x86-64 machine-code templates (`AT-12`) |
| `WP-24` | `Stage 3 / Track E` | `TIER-M` | `src/layout/sec_group.npk` | `PORT-07, PORT-08 -> NONE` | Output section coalescing & `.init_array.<prio>` numeric sorter (`AT-14`) |
| `WP-25` | `Stage 3 / Track E` | `TIER-M` | `src/layout/script_eval.npk` | `PORT-05, PORT-07 -> NONE` | Freestanding `-T` `MEMORY`/`SECTIONS`/`.` location-counter evaluator (`AT-15`) |
| `WP-26` | `Stage 3 / Track E` | `TIER-H` | `src/layout/segments.npk` | `PORT-07, PORT-08 -> PORT-09` | Strict 4 KiB `W^X` `PT_LOAD` & page-aligned `PT_GNU_RELRO` allocator (`AT-14`, `AT-16`) |
| `WP-27` | `Stage 3 / Track E` | `TIER-M` | `src/layout/gnu_hash.npk` | `PORT-06, PORT-09 -> NONE` | `.gnu.hash` DJB `5381` 64-bit bloom filter, buckets, & chains (`AT-17`) |
| `WP-28` | `Stage 3 / Track E` | `TIER-M` | `src/layout/eh_frame_hdr.npk` | `PORT-07, PORT-09 -> NONE` | Dead-FDE pruning & sorted `.eh_frame_hdr` binary-search builder (`AT-18`) |
| `WP-29` | `Stage 3 / Track E` | `TIER-H` | `src/layout/dyn_eh.npk` | `PORT-08, PORT-09 -> PORT-10` | `.dynamic`, `.dynsym`, `.dynstr`, `.rela.dyn`, `.rela.plt`, `.rela.iplt` (`AT-17`, `AT-18`) |
| `WP-30` | `Stage 4 / Track D` | `TIER-H` | `src/reloc/tls_rewrite.npk` | `PORT-08, PORT-09 -> NONE` | Exact Drepper x86-64 `GD->LE` (16B), `LD->LE` (12B), `IE->LE`, `GD->IE` rewrites (`AT-19`) |
| `WP-31` | `Stage 4 / Track D` | `TIER-M` | `src/reloc/gotpcrelx.npk` | `PORT-08, PORT-09 -> NONE` | `GOTPCRELX`/`REX_GOTPCRELX` `0x8b -> 0x8d` `mov -> lea` relaxer (`AT-20`) |
| `WP-32` | `Stage 4 / Track D` | `TIER-H` | `src/reloc/apply_x64.npk` | `PORT-09, PORT-10 -> PORT-11` | Full x86-64 relocation engine (`0..42`), overflow diagnostics, DWARF `-g` (`AT-19`, `AT-20`) |
| `WP-33` | `Stage 4 / Track E` | `TIER-S` | `src/emit/build_id.npk` | `PORT-09 -> NONE` | Deterministic SHA-256/SHA-1 `--build-id=fast/sha1/none` `NT_GNU_BUILD_ID` (`AT-21`) |
| `WP-34` | `Stage 4 / Track E` | `TIER-S` | `src/emit/map_file.npk` | `PORT-09, PORT-10 -> NONE` | Sorted `-Map=FILE` VMA / Size / Align / Section / Symbol reporter (`AT-21`) |
| `WP-35` | `Stage 4 / Track E` | `TIER-H` | `src/emit/writer.npk` | `PORT-10, PORT-11 -> PORT-12` | Final ELF64 (`ET_EXEC`/`ET_DYN`), `--strip-all`, and `--oformat=binary` writer (`AT-21`) |
| `WP-36` | `Stage 4 / Track F` | `TIER-M` | `tests/elf_proofs.py` | `PORT-09, PORT-10, PORT-12 -> NONE` | Z3 output-ELF `W^X`, `PT_GNU_RELRO`, `.gnu.hash`, & reloc range verifier (`AT-22`) |
| `WP-37` | `Stage 5` | `TIER-M` | `src/npkld.npk` | `PORT-01, PORT-02, PORT-03, PORT-04, PORT-05, PORT-06, PORT-07, PORT-08, PORT-09, PORT-10, PORT-11, PORT-12 -> NONE` | Top-level `npkld` static executable & `failsafe` wiring (`AT-23`) |
| `WP-38` | `Stage 5` | `TIER-H` | `tests/diff_lld.py`, `tests/malformed_elf.py`, `tests/unwind_dlopen.py` | `PORT-12 -> NONE` | 5k `ld.lld` differential suite, 100k malformed-ELF fuzzer, GDB/dlopen tests (`AT-24`, `AT-25`) |
| `WP-39` | `Stage 5` | `TIER-H` | `tests/trophies/` | `PORT-12 -> NONE` | Rungs 1–6: `npkrt.o` self-link, `c-testsuite`, `projects.sh`, `noom` 720-tic lockstep (`AT-26`) |

## 3. Acceptance Gates (`AT-01`..`AT-26`)

| Gate ID | Verification Command / Pass Criterion |
| :--- | :--- |
| `AT-01` | `bash phase0-seed/verify_seed.sh` compiles under `npkc --extra-picky=no-wildx` and passes `-O0 == -O2`. |
| `AT-02` | `NIKOS` proves `npk.npkld_seed.nikos_proof_harness` `SAFE` (`0` unsafe checks, `0` warnings). |
| `AT-03` | CLI parser accepts every flag emitted by `npkc`, `npkcee` (`src/npkcee.npk`), and `tests/projects.sh`. |
| `AT-04` | ELF64 reader parses standard `.o`/`.so` plus synthetic >65,300-section `SHN_XINDEX` objects cleanly. |
| `AT-05` | `SHT_GROUP` COMDAT deduplication and `.eh_frame` CIE/FDE splitting pass multi-TU C++/C object fixtures. |
| `AT-06` | Implicit ASCII linker-script parser resolves Debian/Ubuntu `/usr/lib/x86_64-linux-gnu/libc.so` and `libm.so`. |
| `AT-07` | Unix/GNU/`SYM64`/BSD/thin `ar` reader and `--version-script` visibility filters pass archive fixtures. |
| `AT-08` | Global symbol precedence & `SHN_COMMON` max-size/max-align rules match `ld.lld-20` across all 9x9 rank pairs. |
| `AT-09` | Lazy archive memoization resolves cyclic `liba.a <-> libb.a` without `--start-group` and keeps `UndefinedWeak == 0`. |
| `AT-10` | `SHF_MERGE / SHF_STRINGS` deduplicates C strings while preserving exact `STT_SECTION + addend` interior offsets. |
| `AT-11` | `--gc-sections` reclaims dead sections while keeping `_start`, `.init_array`, `SHT_NOTE`, and `__start_`/`__stop_`. |
| `AT-12` | GOT, PLT (`.plt` 16B / `.plt.got` 8B), canonical PLT, and `R_X86_64_COPY` dynamic relocations execute cleanly. |
| `AT-13` | Static (`__rela_iplt_start`), `-static-pie` (no double-exec), and dynamic `STT_GNU_IFUNC` resolvers pass on glibc. |
| `AT-14` | `.init_array.<prio>` priority sorting and 4 KiB `W^X` `PT_LOAD` page boundaries pass runtime constructor order tests. |
| `AT-15` | Freestanding `-T script.ld` + `--oformat=binary` matches `ld.lld` flat image SHA-256 byte-for-byte. |
| `AT-16` | `-z relro -z now` `PT_GNU_RELRO` page alignment verified read-only at runtime (`mprotect` write-fault check). |
| `AT-17` | `.gnu.hash` bloom filter & bucket chains pass `ld.so` lookup and `dlopen`/`dlsym` symbol resolution tests. |
| `AT-18` | Pruned `.eh_frame` + sorted `.eh_frame_hdr` pass `llvm-dwarfdump` and live stack-unwinding / `backtrace()` tests. |
| `AT-19` | All 4 x86-64 TLS models (`GD`, `LD`, `IE`, `LE`) and relaxations pass multi-threaded `pthread` stress tests. |
| `AT-20` | All 34 x86-64 relocations (`0..42`), `GOTPCRELX` `mov->lea`, and DWARF `-g` debug relocations pass GDB inspection. |
| `AT-21` | Repeated links with `--build-id=fast/sha1` produce 100% bit-for-bit identical ELF binaries and `-Map` outputs. |
| `AT-22` | Z3 output-ELF verifier (`tests/elf_proofs.py`) proves `W^X`, `PT_GNU_RELRO`, and `.gnu.hash` invariants on 100 binaries. |
| `AT-23` | Rung 1: `npkld -static` self-links `npkld` + `npkrt.o` (Stage-1 == Stage-2 fixed-point!) and `noom-npk`. |
| `AT-24` | 5,000 multi-TU cases in `tests/diff_lld.py` match `ld.lld-20` exit codes and stdout 100%. |
| `AT-25` | 100,000 corrupted `.o`/`.a`/`.so`/script inputs in `tests/malformed_elf.py` yield `0` exit-code-3 traps or crashes. |
| `AT-26` | Rungs 3–6 pass: `c-testsuite` (`220/220`), Lua, SQLite `fuzzcheck`, `chibicc` 3-stage bootstrap, and `noom` 720-tic lockstep (`2102df0305e182c1`). |
