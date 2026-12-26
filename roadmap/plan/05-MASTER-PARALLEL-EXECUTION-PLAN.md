# 05 — `npkld` Work Plan (40 Work Packages, 6 Tracks, 27 Gates)

> **One writer or several.** All shared types live in `src/contracts/*.npk` (`WP-00`..`WP-04`). One writer goes through the stages in order. Several can share the tracks after the thin path (`AT-27`), each keeping to its own files; §4 says who waits for whom.

## 1. Stages

- **Stage 0 (`WP-00`..`WP-04`, `WP-37`)**: The pinned toolchain and builder, contracts, and **the thin path**: `src/npkld.npk` reads one object, then two, and writes a static `ET_EXEC` with the relocations `64`, `PC32`, `PLT32` and `32S`. First a hand-made object of a few bytes, then a Nitpick program with `npkrt.o`. Ports are frozen when both run.
- **Stage 1 (`WP-05`..`WP-13`)**: Command line, diagnostics, the ELF reader, unwind records, archives, scripts, version scripts.
- **Stage 2 (`WP-14`..`WP-19`)**: Names, groups, the symbol table, members of archives, the linker's own symbols, merging, dropping. At its end the thin path has grown enough for **the first self-link** (`AT-23`), which needs no more relocation types than Nitpick's own objects have.
- **Stage 3 (`WP-20`..`WP-29`)**: The scan, slots and stubs, IFUNC and TLS plans, the four loads, scripts with `-T`, dynamic tables, hash, unwind table. It's brought up in three steps, each run under the real loader before the next: a program that imports one function without a version; one versioned call to libc; a library that exports one function.
- **Stage 4 (`WP-30`..`WP-36`)**: All 25 relocation types, the changed instructions, build ID, map, the writer, and the audit. A static PIE that relocates itself is the first thing tried here.
- **Stage 5 (`WP-38`, `WP-39`)**: The large comparisons, damaged input and the rungs.

**First release.** Static, PIE, position-dependent and shared outputs for C and Nitpick programs, archives, distribution scripts, versions, `-z now`, and rungs 1 and 3 to 5. `-T` and flat images, thin archives and `-z lazy` can follow. This cut is a proposal (§5).

`WP-37` writes the first, small version of each file it needs. After `AT-27` each file belongs to the package that the table names.

## 2. Work Package Table (`WP-00`..`WP-39`)

| WP ID | Stage / Track | Tier | Owned Paths | Ports (`Consumed -> Provided`) | Deliverables & Gate |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `WP-00` | `Stage 0` | `TIER-S` | `scripts/toolchain.sh`, `scripts/build.sh`, `tests/tools.toml` | `NONE -> NONE` | Pinned Nitpick, `npkrt.o`, tools and C library files, checked by hash; the builder; the seed and its gate as §6 asks (`AT-01`, `AT-02`) |
| `WP-01` | `Stage 0` | `TIER-M` | `src/contracts/handles.npk`, `src/contracts/elf64_spec.npk` | `NONE -> PORT-01` | 13 `int64` handles, `LinkMode` with `StaticPie`, `DefKind`, `RefFlags`, range tests with their domains (`AT-01`, `AT-02`) |
| `WP-02` | `Stage 0` | `TIER-M` | `src/contracts/diag_catalog.npk`, `src/contracts/session.npk` | `PORT-01 -> PORT-02` | `NPKLD-*` catalog, link options, single `Session` (`AT-01`) |
| `WP-03` | `Stage 0` | `TIER-M` | `src/contracts/elf_raw.npk` | `PORT-01 -> NONE` | ELF64 constants and record layouts, checked against the system's `elf.h` by a generated test (`AT-04`) |
| `WP-04` | `Stage 0` | `TIER-M` | `src/contracts/ir_link.npk` | `PORT-01, PORT-02 -> NONE` | `InputFile`, `InputSec`, `MergeFrag`, `Symbol` (doc 02 §1.1), `OutSec`, `Phdr`, `SlotPlan` (`AT-27`) |
| `WP-05` | `Stage 1 / Track A` | `TIER-M` | `src/driver/cli.npk`, `src/driver/search_paths.npk` | `PORT-01, PORT-02 -> NONE` | The options of doc 00 §1 and those named in docs 01 to 03; an unknown one is refused (`AT-03`) |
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
| `WP-16` | `Stage 2 / Track C` | `TIER-H` | `src/resolve/symtab.npk` | `PORT-04, PORT-05, WP-14, WP-15 -> PORT-06` | Doc 02 §1.1 to §1.4 and the queue of members to take (`AT-08`, `AT-09`) |
| `WP-17` | `Stage 2 / Track C` | `TIER-M` | `src/resolve/synth_syms.npk` | `PORT-06 -> NONE` | `__start_`/`__stop_`, `__ehdr_start`, `_DYNAMIC`, `__rela_iplt_*` rules (`AT-09`) |
| `WP-18` | `Stage 2 / Track C` | `TIER-H` | `src/resolve/str_merge.npk` | `PORT-04 -> NONE` | Doc 01 §1.3 (`AT-10`) |
| `WP-19` | `Stage 2 / Track C` | `TIER-H` | `src/resolve/gc_merge.npk` | `PORT-06, WP-10, WP-18 -> PORT-07` | Doc 03 §3: roots, edges, start/stop names, unwind records (`AT-10`, `AT-11`) |
| `WP-20` | `Stage 3 / Track D` | `TIER-M` | `src/target/target_ops.npk` | `PORT-01, PORT-02 -> NONE` | Modular `TargetOps` dispatch table (x86-64 primary + secondary hooks) (`AT-12`) |
| `WP-21` | `Stage 3 / Track D` | `TIER-H` | `src/target/tls_ifunc_plan.npk` | `PORT-06, PORT-07 -> NONE` | Which row of doc 02 §3 and §4 applies to each reference (`AT-13`) |
| `WP-22` | `Stage 3 / Track D` | `TIER-H` | `src/target/x86_64_scan.npk` | `PORT-06, PORT-07, WP-20, WP-21 -> PORT-08` | `SlotPlan`: every slot, stub, copy, dynamic relocation and changed instruction, before layout (`AT-12`, `AT-13`) |
| `WP-23` | `Stage 3 / Track D` | `TIER-S` | `src/target/plt_stubs.npk` | `PORT-08 -> NONE` | Canonical 16-byte `.plt` & 8-byte `.plt.got` x86-64 machine-code templates (`AT-12`) |
| `WP-24` | `Stage 3 / Track E` | `TIER-M` | `src/layout/sec_group.npk` | `PORT-07, PORT-08 -> NONE` | Output section coalescing & `.init_array.<prio>` numeric sorter (`AT-14`) |
| `WP-25` | `Stage 3 / Track E` | `TIER-M` | `src/layout/script_eval.npk` | `PORT-05, PORT-07 -> NONE` | Freestanding `-T` `MEMORY`/`SECTIONS`/`.` location-counter evaluator (`AT-15`) |
| `WP-26` | `Stage 3 / Track E` | `TIER-H` | `src/layout/segments.npk` | `PORT-07, PORT-08, WP-24, WP-25 -> PORT-09` | Doc 03 §1 with its worked examples (`AT-14`, `AT-16`) |
| `WP-27` | `Stage 3 / Track E` | `TIER-M` | `src/layout/gnu_hash.npk` | `PORT-06, PORT-09 -> NONE` | `.gnu.hash` DJB `5381` 64-bit bloom filter, buckets, & chains (`AT-17`) |
| `WP-28` | `Stage 3 / Track E` | `TIER-M` | `src/layout/eh_frame_hdr.npk` | `PORT-07, PORT-09 -> NONE` | Dead-FDE pruning & sorted `.eh_frame_hdr` binary-search builder (`AT-18`) |
| `WP-29` | `Stage 3 / Track E` | `TIER-H` | `src/layout/dyn_eh.npk` | `PORT-08, PORT-09, WP-27, WP-28 -> PORT-10` | Doc 03 §2: tags, `.dynsym` order, versions, `.rela.*` (`AT-17`, `AT-18`) |
| `WP-30` | `Stage 4 / Track D` | `TIER-H` | `src/reloc/tls_rewrite.npk` | `PORT-08, PORT-09 -> NONE` | The rewrites of doc 02 §4, each byte of the input checked (`AT-19`) |
| `WP-31` | `Stage 4 / Track D` | `TIER-M` | `src/reloc/gotpcrelx.npk` | `PORT-08, PORT-09 -> NONE` | The three changes of doc 02 §2.3 (`AT-20`) |
| `WP-32` | `Stage 4 / Track D` | `TIER-H` | `src/reloc/apply_x64.npk` | `PORT-09, PORT-10, WP-30, WP-31 -> PORT-11` | The 25 accepted types, the refused ones by name, debug sections (`AT-19`, `AT-20`) |
| `WP-33` | `Stage 4 / Track E` | `TIER-S` | `src/emit/build_id.npk` | `PORT-09 -> NONE` | Deterministic SHA-256/SHA-1 `--build-id=fast/sha1/none` `NT_GNU_BUILD_ID` (`AT-21`) |
| `WP-34` | `Stage 4 / Track E` | `TIER-S` | `src/emit/map_file.npk` | `PORT-09, PORT-10 -> NONE` | Sorted `-Map=FILE` VMA / Size / Align / Section / Symbol reporter (`AT-21`) |
| `WP-35` | `Stage 4 / Track E` | `TIER-H` | `src/emit/writer.npk` | `PORT-10, PORT-11, WP-33 -> PORT-12` | The file, `--strip-all`, flat output with gaps, write and rename (`AT-15`, `AT-21`) |
| `WP-36` | `Stage 4 / Track F` | `TIER-M` | `tests/elf_audit.py` | `PORT-12 -> NONE` | The audit of doc 04 §2 and its 30 planted faults; its first checks run from the thin path on (`AT-22`) |
| `WP-37` | `Stage 0` | `TIER-H` | `src/npkld.npk`, `tests/thin/` | `PORT-01, PORT-02 -> NONE` | The thin path, `failsafe`, and from then on the program's top level; every later package adds its part to it (`AT-23`, `AT-27`) |
| `WP-38` | `Stage 5` | `TIER-H` | `tests/diff_lld.py`, `tests/malformed_elf.py`, `tests/unwind_dlopen.py`, `tests/repeat.py` | `PORT-12 -> NONE` | Doc 04 §3. Small versions run with each stage (`AT-21`, `AT-24`, `AT-25`) |
| `WP-39` | `Stage 5` | `TIER-H` | `tests/trophies/` | `PORT-12 -> NONE` | The six rungs of doc 04 §4, each with its command and its answer (`AT-26`) |

## 3. Gates

Each has a fixture in the repository and a stated answer. "From" is the stage in which it first runs in full.

| Gate | From | Passes when | Where the answer comes from |
| :--- | :---: | :--- | :--- |
| `AT-01` | 0 | The seed builds at `-O0` and `-O2` with the pinned tools, and **each** prints exactly the expected line and exits 0 | The text in the fixture |
| `AT-02` | 0 | NIKOS has run, and reports 0 errors and 0 warnings on the named entry points; the report is kept. **Not installed is not passed** | Hand-worked values, asserted in the entry points |
| `AT-03` | 1 | `npkcee`'s argument lists for the four kinds of link with both C libraries, and Nitpick's own, are read as doc 00 §1 says; 30 wrong ones are refused | The lists, recorded from `npkcee` |
| `AT-04` | 1 | The boundary fixtures of doc 01 §1.1, GCC's, Clang's and `npkc`'s objects, and two libraries: every section and symbol as `readelf` shows it | `readelf`; by hand for the boundaries |
| `AT-05` | 1 | Groups with one signature in three files; unwind records with short, long and ending lengths and each supported augmentation | By hand |
| `AT-06` | 1 | The two scripts of doc 01 §3.1 and one that names itself | The list of files, by hand |
| `AT-07` | 1 | Archives of each kind in doc 01 §2.1, with an odd-sized member and a 64-bit index in a small file; the version fixture of §4 | By hand; the program prints 2 and 1 |
| `AT-08` | 2 | The 25 pairs and 216 triples of doc 02 §1.2 | A separate program for the rules; `ld.lld` |
| `AT-09` | 2 | Two archives that need each other; the six orders of weak, strong and archive; a member wanted under two names is taken once; needed and unneeded libraries; one without a `SONAME` | By hand; `ld.lld` |
| `AT-10` | 2 | The fixture of doc 01 §1.3; strings of 1, 2 and 4 bytes; constants of 4, 8, 16 and 32 | The program prints the strings; the section's bytes by hand |
| `AT-11` | 2 | Each root and edge of doc 03 §3 has a section that only it keeps, and one that nothing does | The list of kept sections, by hand |
| `AT-12` | 3 | Slots, both kinds of PLT entry, copies with two names, function addresses compared across a library; protected data refused | The program's output |
| `AT-13` | 3 | The fixtures of doc 02 §3 | The resolver's count is 1; the output |
| `AT-14` | 3 | The three worked examples of doc 03 §1 give those numbers; constructors in six files run in the stated order | Doc 03 §1; by hand |
| `AT-15` | 4 | Flat images with a gap, a NOBITS section, two regions and an orphan | `ld.lld`'s bytes; by hand for the gap |
| `AT-16` | 3 | Writing to the GOT, a RELRO variable and a string each ends in a signal at that address; writing to `.data` next to RELRO doesn't | By hand |
| `AT-17` | 3 | Loader, `dlsym` and `dlvsym` find 1,000 exports and not 1,000 others | The generator |
| `AT-18` | 3 | An exception and `backtrace()` through kept functions, with others dropped; records in long form | The expected names |
| `AT-19` | 4 | Each row of doc 02 §4: the instruction bytes, then value and address of the variable in 8 threads, with alignments of 1, 16 and 64 | The table; the program checks itself |
| `AT-20` | 4 | Each accepted relocation at its two limits and one past each; each refused one; each changed instruction and each reason not to | Bytes by hand |
| `AT-21` | 4 | Doc 04 §3, "the same bytes again" | `sha256sum`, `sha1sum` |
| `AT-22` | 4 | The audit on 100 outputs of all kinds, and its 30 planted faults | Doc 04 §2 |
| `AT-23` | 2 | Rung 1's self-link: N1 and N2 are the same bytes, and N1 passes the suite so far | Itself, and the suite |
| `AT-24` | 5 | Doc 04 §3 against `ld.lld` | The generator, and `ld.lld` |
| `AT-25` | 5 | Doc 04 §3, damaged inputs | The rules there |
| `AT-26` | 5 | Rungs 1 to 6, each reported by itself | Doc 04 §4 |
| `AT-27` | 0 | **The thin path.** A 40-byte program made by hand exits 7; a Nitpick program with `npkrt.o` prints its line and exits 0; the audit's mapping and relocation checks pass on both | By hand; the line |

## 4. Who waits for whom

Beyond the table:

- Track A gives the cursor to B; B gives objects to C; C gives symbols and what's kept to D; D gives the `SlotPlan` to E; E gives addresses back to D for the relocations; D gives bytes to E's writer; F reads the finished file.
- So the tracks are a chain with one turn back (D, E, D, E), and not six independent lines. What can go side by side after the thin path: A with the audit in F; inside B, archives, scripts and versions; inside C, merging beside the symbol table; inside E, hash, unwind table, build ID and map.
- D doesn't need E's addresses to finish the `SlotPlan`, and E never changes it.
- Each hand-over has a fixture: a small, hand-written `Session` in the state the next package expects.

## 5. Open points

| | Question | Proposal |
| :--- | :--- | :--- |
| 1 | Is 0.1.0 the cut in §1? | Yes. It's what `npkcee` and Nitpick need. |
| 2 | Does `--gc-sections` keep sections named by `__start_`/`__stop_` by default? | Yes, as GNU `ld`. `ld.lld` drops them, and a program that relies on them then doesn't link. |
| 3 | Where are the source, input recording and digest procedure of *noom* pinned? | Name a public commit, or take it out of rung 6. |

## 6. The seed

The seed program isn't part of this plan's text. What it owes before `AT-01` and `AT-02` count:

- a build directory that the script makes itself, and removes only if it made it;
- the pinned tools, with their versions asserted, and no search of `PATH` or of a home directory;
- exact output and exit code for both builds, and a NIKOS step that fails when it can't run;
- its precedence function replaced by doc 02 §1, with all 25 pairs;
- the exact filter mask `0x0000040080000000` and not "isn't 0"; both ends of each range test; a line of output that says what was tested and no more.
