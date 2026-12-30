# 05 — `npkld` Work Plan (40 Work Packages, 6 Tracks, 29 Gates)

> The plan that `npkld` was built by, with what came of it. All 40 packages are done. The numbers stay, because comments in the code name the packages (`WP-05`) and the tests name the gates (`AT-03`). What is still open is in §5.

## 1. Stages

- **Stage 0 (`WP-00`..`WP-04`, `WP-37`)**: The pinned toolchain and builder, contracts, and **the thin path**: `src/npkld.npk` reads one object, then two, and writes a static `ET_EXEC` with the relocations `64`, `PC32`, `PLT32` and `32S`. First a hand-made object of a few bytes, then a Nitpick program with `npkrt.o`.
- **Stage 1 (`WP-05`..`WP-13`)**: Command line, diagnostics, the ELF reader, unwind records, archives, scripts, version scripts.
- **Stage 2 (`WP-14`..`WP-19`)**: Names, the symbol table, members of archives, the linker's own symbols, merging, dropping. At its end the thin path has grown enough for **the first self-link** (`AT-23`).
- **Stage 3 (`WP-20`..`WP-29`)**: The scan, slots and stubs, IFUNC and TLS plans, the loads, scripts with `-T`, dynamic tables, hash, unwind table.
- **Stage 4 (`WP-30`..`WP-36`)**: All 42 relocation types, the changed instructions, build ID, map, the writer, and the audit.
- **Stage 5 (`WP-38`, `WP-39`)**: The large comparisons, damaged input and the rungs.

**Version 0.1.0** has static, PIE, position-dependent, shared and flat outputs, joined objects, archives of all kinds but BSD's, linker scripts, symbol versions, immediate and lazy binding, all four TLS models and TLS descriptors, the small, medium and large code models, packed relocations, relocations that stay in the output, and compressed debug sections, read and written. All six rungs pass.

## 2. Work Package Table (`WP-00`..`WP-39`)

Each file belongs to one package. [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) says what each is for.

| WP ID | Stage / Track | Owned Paths | Ports (`Consumed -> Provided`) | Deliverables & Gate |
| :--- | :--- | :--- | :--- | :--- |
| `WP-00` | `Stage 0` | `scripts/toolchain.sh`, `scripts/build.sh`, `scripts/pins.sh`, `scripts/verify_all.sh`, `tests/tools.toml` | `NONE -> NONE` | Pinned Nitpick, `npkrt.o`, tools and C library files; the builder; the seed and its gate as §6 asks (`AT-01`, `AT-02`) |
| `WP-01` | `Stage 0` | `src/contracts/handles.npk`, `src/contracts/elf64_spec.npk` | `NONE -> PORT-01` | 13 `int64` handles, `LinkMode` with `StaticPie`, `DefKind`, `RefFlags`, range tests with their domains (`AT-01`, `AT-02`) |
| `WP-02` | `Stage 0` | `src/contracts/diag_catalog.npk`, `src/contracts/session.npk` | `PORT-01 -> PORT-02` | `NPKLD-*` catalog, link options, single `Session` (`AT-01`, `AT-28`) |
| `WP-03` | `Stage 0` | `src/contracts/elf_raw.npk` | `PORT-01 -> NONE` | ELF64 constants and record sizes, checked against the system's `elf.h` (`AT-01`) |
| `WP-04` | `Stage 0` | `src/contracts/ir_link.npk` | `PORT-01, PORT-02 -> NONE` | `InputFile`, `InputSec`, `Symbol` (doc 02 §1.1), `OutSec`, `Phdr`, `SlotPlan`, the script's tables (`AT-01`) |
| `WP-05` | `Stage 1 / Track A` | `src/driver/cli.npk`, `src/driver/option_values.npk`, `src/driver/z_keywords.npk`, `src/driver/search_paths.npk`, `src/driver/trace.npk`, `src/driver/lto.npk`, `src/driver/error_script.npk`, `src/driver/reproduce.npk` | `PORT-01, PORT-02 -> NONE` | The options of [docs/OPTIONS.md](../../docs/OPTIONS.md); an unknown one is refused (`AT-03`) |
| `WP-06` | `Stage 1 / Track A` | `src/io/cursor.npk`, `src/io/region.npk`, `src/io/paths.npk`, `src/io/sort.npk`, `src/io/text_buf.npk`, `src/io/tar_file.npk`, `src/io/child.npk` | `PORT-01, PORT-02 -> PORT-03` | Bounds-checked `BinCursor`; tables that grow in place; file names, sorting, text; archives for `tar` (`AT-04`, `AT-28`) |
| `WP-07` | `Stage 1 / Track A` | `src/io/diag_json.npk`, `src/input/source_lines.npk`, `src/input/line_table.npk`, `src/input/data_lines.npk`, `src/input/dwarf_bytes.npk`, `src/resolve/mangled_name.npk`, `src/resolve/demangle.npk`, `src/resolve/rust_name.npk` | `PORT-02 -> NONE` | `NPKLD-*` diagnostics as text, with names of C++ and Rust and lines of the source, and with `--json-diag` (`AT-03`, `AT-28`, `AT-30`) |
| `WP-08` | `Stage 1 / Track B` | `src/input/elf_validate.npk` | `PORT-03 -> NONE` | ELF64 header, `SHN_XINDEX`, and section bounds (`AT-04`) |
| `WP-09` | `Stage 1 / Track B` | `src/input/elf_reader.npk`, `src/input/reloc_view.npk`, `src/input/crel.npk`, `src/input/gcc_code.npk`, `src/input/unpack.npk`, `src/input/binary_file.npk`, `src/input/names_file.npk`, `src/input/asked_libs.npk`, `src/io/inflate.npk`, `src/io/zstd.npk` | `PORT-02, PORT-03 -> PORT-04` | Objects and libraries: groups, of which the first one counts, `.dynsym`, `.gnu.version*`, compressed sections, any file as data, the names of another program, libraries that objects ask for (`AT-04`, `AT-05`, `AT-29`) |
| `WP-10` | `Stage 1 / Track B` | `src/input/eh_split.npk` | `PORT-04 -> NONE` | `.eh_frame` as records (`AT-05`) |
| `WP-11` | `Stage 1 / Track B` | `src/input/script_lexer.npk`, `src/input/linker_script.npk`, `src/input/layout_script.npk`, `src/input/default_script.npk`, `src/input/script_order.npk`, `src/input/script_inputs.npk` | `PORT-03 -> NONE` | Scripts among the inputs, scripts of `-T`, and the one for `-Ttext` and its like (`AT-06`) |
| `WP-12` | `Stage 1 / Track B` | `src/input/archive.npk` | `PORT-03, PORT-04 -> PORT-05` | Archives with an index of 32 or 64 bits, thin ones, and what kind of file an input is (`AT-06`, `AT-07`) |
| `WP-13` | `Stage 1 / Track B` | `src/input/version_script.npk`, `src/input/name_list.npk`, `src/resolve/name_rules.npk` | `PORT-03, WP-07 -> NONE` | `--version-script` and `--dynamic-list`, and which of their rules counts; plain lists of names (`AT-07`, `AT-31`) |
| `WP-14` | `Stage 2 / Track C` | `src/resolve/intern.npk` | `PORT-01, PORT-02 -> NONE` | Every name once (`AT-08`) |
| `WP-15` | `Stage 2 / Track C` | `src/resolve/exports.npk` | `PORT-04 -> NONE` | What the output exports, what the loader may replace, which libraries are needed (`AT-09`, `AT-22`) |
| `WP-16` | `Stage 2 / Track C` | `src/resolve/symtab.npk`, `src/resolve/cli_syms.npk`, `src/resolve/undefined.npk` | `PORT-04, PORT-05, WP-14, WP-15 -> PORT-06` | Doc 02 §1.1 to §1.4, common symbols, and the queue of members to take (`AT-08`, `AT-09`) |
| `WP-17` | `Stage 2 / Track C` | `src/resolve/synth_syms.npk`, `src/resolve/script_syms.npk` | `PORT-06 -> NONE` | `__start_`/`__stop_`, `__ehdr_start`, `_DYNAMIC`, `__rela_iplt_*`, and the symbols of a script (`AT-09`, `AT-28`) |
| `WP-18` | `Stage 2 / Track C` | `src/resolve/str_merge.npk`, `src/resolve/str_tails.npk` | `PORT-04 -> NONE` | Doc 01 §1.3, doc 03 §4 (`AT-10`) |
| `WP-19` | `Stage 2 / Track C` | `src/resolve/gc_merge.npk`, `src/resolve/fold.npk`, `src/resolve/addr_uses.npk` | `PORT-06, WP-10, WP-18 -> PORT-07` | Doc 03 §3: roots, edges, start/stop names, unwind records, equal functions (`AT-10`, `AT-11`, `AT-28`) |
| `WP-20` | `Stage 3 / Track D` | `src/target/target_ops.npk` | `PORT-01, PORT-02 -> NONE` | `TargetOps`: where the image begins, and how large it may be for changed loads (`AT-12`) |
| `WP-21` | `Stage 3 / Track D` | `src/target/tls_ifunc_plan.npk` | `PORT-06, PORT-07 -> NONE` | Which row of doc 02 §3 and §4 applies to each reference (`AT-13`, `AT-19`) |
| `WP-22` | `Stage 3 / Track D` | `src/target/x86_64_scan.npk`, `src/target/slots.npk` | `PORT-06, PORT-07, WP-20, WP-21 -> PORT-08` | `SlotPlan`: every slot, stub, copy, dynamic relocation and changed instruction, before layout (`AT-12`, `AT-13`) |
| `WP-23` | `Stage 3 / Track D` | `src/target/plt_stubs.npk` | `PORT-08 -> NONE` | The bytes of `.plt`, `.plt.got`, `.plt.sec` and `.iplt` (`AT-12`) |
| `WP-24` | `Stage 3 / Track E` | `src/layout/sec_group.npk`, `src/layout/section_order.npk`, `src/layout/call_order.npk`, `src/layout/made_secs.npk`, `src/layout/old_arrays.npk`, `src/layout/object_layout.npk` | `PORT-07, PORT-08 -> NONE` | Which output section each section goes to, also with `-r`, the order of constructors, and that of functions if an option gives one; the linker's own sections (`AT-14`, `AT-28`) |
| `WP-25` | `Stage 3 / Track E` | `src/layout/script_match.npk`, `src/layout/script_expr.npk`, `src/layout/script_group.npk`, `src/layout/script_layout.npk`, `src/layout/cross_refs.npk` | `PORT-05, PORT-07 -> NONE` | The layout that a script of `-T` asks for (`AT-15`, `AT-28`) |
| `WP-26` | `Stage 3 / Track E` | `src/layout/segments.npk` | `PORT-07, PORT-08, WP-24, WP-25 -> PORT-09` | Doc 03 §1 with its worked examples (`AT-14`, `AT-16`) |
| `WP-27` | `Stage 3 / Track E` | `src/layout/gnu_hash.npk` | `PORT-06, PORT-09 -> NONE` | The order of `.dynsym`, `.gnu.hash` and `.hash` (`AT-17`) |
| `WP-28` | `Stage 3 / Track E` | `src/layout/eh_frame_hdr.npk`, `src/target/stub_frames.npk` | `PORT-07, PORT-09 -> NONE` | `.eh_frame` without the records of dropped code, but with some for the stubs, and the table to search it (`AT-18`) |
| `WP-29` | `Stage 3 / Track E` | `src/layout/dyn_eh.npk`, `src/layout/dyn_relocs.npk`, `src/layout/relr.npk`, `src/layout/relative_report.npk`, `src/layout/property_note.npk`, `src/layout/package_note.npk` | `PORT-08, PORT-09, WP-27, WP-28 -> PORT-10` | Doc 03 §2: tags, versions, `.rela.*`, `.relr.dyn`; notes (`AT-17`, `AT-18`, `AT-22`) |
| `WP-30` | `Stage 4 / Track D` | `src/reloc/tls_rewrite.npk` | `PORT-08, PORT-09 -> NONE` | The rewrites of doc 02 §4, each byte of the input checked (`AT-19`) |
| `WP-31` | `Stage 4 / Track D` | `src/reloc/gotpcrelx.npk`, `src/reloc/split_stack.npk` | `PORT-08, PORT-09 -> NONE` | The changes of doc 02 §2.3 and §2.4 (`AT-20`, `AT-28`) |
| `WP-32` | `Stage 4 / Track D` | `src/reloc/apply_x64.npk`, `src/reloc/addresses.npk` | `PORT-09, PORT-10, WP-30, WP-31 -> PORT-11` | The 42 accepted types, the refused ones by name, debug sections (`AT-19`, `AT-20`) |
| `WP-33` | `Stage 4 / Track E` | `src/emit/build_id.npk`, `src/io/digest.npk` | `PORT-09 -> NONE` | `NT_GNU_BUILD_ID` from BLAKE2b, MD5, SHA-1 or SHA-256, or at random (`AT-21`) |
| `WP-34` | `Stage 4 / Track E` | `src/emit/map_file.npk`, `src/emit/cross_table.npk`, `src/emit/memory_usage.npk`, `src/emit/dep_file.npk`, `src/emit/archive_reports.npk` | `PORT-09, PORT-10 -> NONE` | `-Map`, `--cref`, `--print-memory-usage`, `--dependency-file`, `--why-extract`, `--print-archive-stats` (`AT-21`, `AT-28`) |
| `WP-35` | `Stage 4 / Track E` | `src/emit/writer.npk`, `src/emit/symtab_out.npk`, `src/emit/str_table.npk`, `src/emit/object_out.npk`, `src/emit/object_syms.npk`, `src/emit/kept_relocs.npk`, `src/reloc/as_rewritten.npk`, `src/emit/pack_debug.npk`, `src/io/repeats.npk`, `src/io/bit_sink.npk`, `src/io/deflate.npk`, `src/io/zstd_pack.npk`, `src/io/out_file.npk` | `PORT-10, PORT-11, WP-33 -> PORT-12` | The file, `--strip-all`, flat output with gaps, joined objects (doc 03 §7), compressed debug sections (doc 03 §8), relocations that stay (doc 03 §9), write and rename (`AT-15`, `AT-21`, `AT-24`, `AT-28`, `AT-29`) |
| `WP-36` | `Stage 4 / Track F` | `tests/elf_audit.py` | `PORT-12 -> NONE` | The audit of doc 04 §2 and its 55 planted faults (`AT-22`) |
| `WP-37` | `Stage 0` | `src/npkld.npk`, `tests/thin/` | `PORT-01, PORT-02 -> NONE` | The thin path, `failsafe`, and the program's top level (`AT-23`, `AT-27`) |
| `WP-38` | `Stage 5` | `tests/diff_lld.py`, `tests/malformed_elf.py`, `tests/unpack.py`, `tests/demangle.py`, `tests/version_scripts.py`, `tests/unwind_dlopen.py`, `tests/repeat.py`, `tests/semantics/`, `tests/relocations/` | `PORT-12 -> NONE` | Doc 04 §3 (`AT-21`, `AT-24`, `AT-25`, `AT-28` to `AT-32`) |
| `WP-39` | `Stage 5` | `tests/trophies/` | `PORT-12 -> NONE` | The six rungs of doc 04 §4 (`AT-26`) |

## 3. Gates

Each has a fixture in the repository and a stated answer. `scripts/verify_all.sh` runs them all; [docs/TESTING.md](../../docs/TESTING.md) says which of its lines stands for which.

| Gate | Passes when | Where the answer comes from |
| :--- | :--- | :--- |
| `AT-01` | The seed builds at `-O0` and `-O2` with the pinned tools, and **each** prints exactly the expected line and exits 0; the constants are those of the system's `elf.h` | The text in the fixture; `elf.h` |
| `AT-02` | NIKOS has run, and reports 0 errors and 0 warnings on the named entry point; the report is kept. **Not installed is not passed** | Hand-worked values, asserted in the entry point |
| `AT-03` | `npkcee`'s argument lists for the four kinds of link with both C libraries, and Nitpick's own, are read as doc 00 §1 says; 32 wrong ones are refused, with a report that fits the schema | The lists, recorded from `npkcee` |
| `AT-04` | Objects with 65,279 to 65,281 sections, and two whose extended index is missing or short; objects of GCC, Clang and Nitpick; `libc.so.6` and `libm.so.6` with their names and versions | By hand; `readelf` |
| `AT-05` | A group with one signature in three files, of which the first counts; unwind records with short, long and ending lengths, and an augmentation that isn't supported | By hand |
| `AT-06` | The two scripts of doc 01 §3.1, a script for `-T`, one that names itself, and commands that are refused | By hand |
| `AT-07` | Archives of each kind in doc 01 §2.1, with an odd-sized member and a 64-bit index in a small file; the version fixture of doc 01 §4 | By hand; the exit code of the program |
| `AT-08` | The 216 triples of doc 02 §1.2, and common symbols of different size | A separate program for the rules; `ld.lld` |
| `AT-09` | Two archives that need each other; the six orders of weak, strong and archive; a member wanted under two names is taken once; needed and unneeded libraries; one without a `SONAME` | By hand; `readelf` |
| `AT-10` | The fixture of doc 01 §1.3; strings of 1, 2 and 4 bytes; constants of 4, 8, 16 and 32 | The program prints the string; the section's size by hand |
| `AT-11` | Each root and edge of doc 03 §3 has a section that only it keeps, and one that nothing does | The list of kept symbols, by hand |
| `AT-12` | Slots, both kinds of PLT entry, copies with two names, function addresses compared across a library; protected data refused | The program's output |
| `AT-13` | IFUNCs in all five kinds of link, defined here and in a library | The resolver runs once; the output |
| `AT-14` | The worked examples of doc 03 §1 give those numbers; constructors in six files run in the stated order | Doc 03 §1; by hand |
| `AT-15` | Flat images with a gap, NOBITS in the middle and at the end, two regions and an orphan | `ld.lld`'s bytes; by hand for the gap |
| `AT-16` | Writing to the GOT, a RELRO variable and a string each ends in a signal at that address; writing to `.data` next to RELRO doesn't | By hand |
| `AT-17` | `dlsym` and `dlvsym` find 1,000 exports, and none of 1,000 other names | The generator |
| `AT-18` | An exception and `backtrace()` through kept functions, with others dropped; records in long form | The expected names |
| `AT-19` | Each row of doc 02 §4: the instruction bytes, then value and address of the variable in 8 threads, with alignments of 1, 16 and 64 | The table; the program checks itself |
| `AT-20` | The absolute types with 8, 16 and 32 bits at both limits and one past each, the relative ones past a limit; all that count from the GOT; each refused and each reserved number; the changed loads and the reasons not to change one | Bytes by hand |
| `AT-21` | Doc 04 §3, "the same bytes again" | `b2sum`, `md5sum`, `sha1sum`, `sha256sum` |
| `AT-22` | The audit on 135 outputs of all kinds, on 24 with their inputs, and its 55 planted faults | Doc 04 §2 |
| `AT-23` | Rung 1's self-link: N1 and N2 are the same bytes, and N1 passes the thin path | Itself |
| `AT-24` | 5,000 links as doc 04 §3 says | The generator, and `ld.lld` |
| `AT-25` | 100,000 damaged inputs as doc 04 §3 says | The rules there |
| `AT-26` | Rungs 1 to 6, each reported by itself | Doc 04 §4 |
| `AT-27` | **The thin path.** A program made by hand exits 7, from one object and from two; a Nitpick program with `npkrt.o` prints its line and exits 0; the audit passes on all | By hand; the line |
| `AT-28` | The small links of doc 04 §3, with three linkers, and every diagnostic code | By hand; stated differences |
| `AT-29` | Compressed sections as doc 04 §3 says | The generator |
| `AT-30` | Names of C++ as doc 04 §3 says | `c++filt`; by hand |
| `AT-31` | 500 version scripts as doc 04 §3 says | GNU `ld` |
| `AT-32` | Every relocation of a program in 25 ways of compiling, as doc 04 §3 says, and almost 4,000 planted faults | `checker.py`; the lines that the program prints |

## 4. What depends on what

Beyond the table:

- Track A gives the cursor to B; B gives objects to C; C gives symbols and what's kept to D; D gives the `SlotPlan` to E; E gives addresses back to D for the relocations; D gives bytes to E's writer; F reads the finished file.
- So the tracks are a chain with one turn back (D, E, D, E), and not six independent lines. What could go side by side after the thin path: A with the audit in F; inside B, archives, scripts and versions; inside C, merging beside the symbol table; inside E, hash, unwind table, build ID and map.
- D doesn't need E's addresses to finish the `SlotPlan`, and E never changes it.

## 5. What is left out

Nothing of the plan is open. Nothing that `npkcee` or Nitpick pass to a linker by themselves is missing either. What other linkers have and `npkld` doesn't was decided against, each for a reason:

| What | Why |
| :--- | :--- |
| Link-time optimization with LLVM | It takes LLVM's libraries, which are larger than `npkld` by far and written in C++. GCC's has its own program for any linker (doc 01 §1.9). |
| 32-bit x86 and other processors | `npkld` is for x86-64 (doc 00). A few links of a Linux kernel need another linker for that, see [docs/TESTING.md](../../docs/TESTING.md#larger-trials). |
| Several threads | They would save a third of the time at most, and Nitpick lends a table to one thread at a time. See [docs/PERFORMANCE.md](../../docs/PERFORMANCE.md). |
| `.sframe` in the output | GNU's assembler still changes the format. |
| `--gdb-index` and other options | [docs/OPTIONS.md](../../docs/OPTIONS.md#refused) has them all, with a reason for each. |

[docs/DIFFERENCES.md](../../docs/DIFFERENCES.md#what-npkld-lacks) says what happens if somebody asks for one of these.

Two notes on what the gates can't show:

- *noom*, `npkasm`, `npkmake` and `npkcee` are taken as they stand beside this repository. If one of them changes, rung 1 or 6 can fail without a fault of `npkld`.
- Instructions of APX are compared byte by byte with those that the assembler writes. No processor here can run them.

Decided: `--gc-sections` keeps sections named by `__start_` and `__stop_`, as GNU `ld` does. `ld.lld` drops them, and a program that relies on them then doesn't link.

## 6. The seed

`tests/seed/seed.npk` is a program of its own that tries out the contracts. What `AT-01` and `AT-02` ask of it and of the scripts:

- a build directory that the script makes itself, and removes only if it made it;
- the pinned tools, with their versions asserted, and no search of `PATH` or of a home directory;
- exact output and exit code for both builds, and a NIKOS step that fails when it can't run;
- the precedence function of doc 02 §1, with all 25 pairs;
- the exact filter mask `0x0000040080000000` for the name `main`, and not "isn't 0"; both ends of each range test; a line of output that says what was tested and no more.
