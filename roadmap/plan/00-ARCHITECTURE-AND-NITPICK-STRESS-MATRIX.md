# 00 — `npkld` Architecture, the Commands It Must Take, & Known Traps

## 1. What Nitpick and `npkcee` ask of a linker

**Nitpick** links with `-static -o OUT PROGRAM.o npkrt.o`, and nothing else gets into such a program.

- `npkrt.o` is the whole runtime. It has `_start`, sets `%fs` itself with `arch_prctl(ARCH_SET_FS)`, has no thread-local section, and leaves two names undefined: `main` and `npk_failsafe`. So a static link may bring in nothing of a C library that wasn't asked for.
- Every function that Nitpick compiles compares its stack pointer with a limit at `%fs:0x70`. `npkrt.o` is marked as something that such functions can call and that doesn't check itself (`.note.GNU-split-stack`, `.note.GNU-no-split-stack`). If ordinary C code gets into the link after all, doc 02 §2.4 lets its callers end in `__morestack_non_split`, where the runtime stops the program before the stack runs over.

**`npkcee`**, the C compiler, runs the linker itself (`../npkcee/src/npkcee.npk`). Its arguments, in order, are what gate `AT-03` replays:

1. `--no-mmap-output-file --undefined-version`, only if the linker is called `ld.lld`.
2. `--hash-style=gnu --eh-frame-hdr -m elf_x86_64`.
3. The kind of output: `-shared`; or `-static`; or `-static -pie --no-dynamic-linker -z text`; or `-pie`, if it's wanted, and `-dynamic-linker /lib64/ld-linux-x86-64.so.2` (glibc) or `/lib/ld-musl-x86_64.so.1` (musl). It never passes `-no-pie`. `--sysroot=DIR` may follow, then `-o OUT`.
4. Files by their full paths: `rcrt1.o`, `Scrt1.o` or `crt1.o` (not for a library), `crti.o`, and `crtbeginT.o`, `crtbeginS.o` or `crtbegin.o`.
5. Objects, archives, libraries, and what the user gave with `-Wl`, `-L` and `-l`, in the order of the command line; then `-L` for each usual directory.
6. `-lgcc --as-needed -lgcc_s --no-as-needed -lc -lgcc`, or for static programs and musl `--start-group -lgcc -lgcc_eh -lc --end-group`.
7. `crtendS.o` or `crtend.o`, and `crtn.o`.

Users, and the projects of `../npkcee/tests/projects.sh`, add `-E`, `-s`, `-l:FILE`, `-soname`, `-rpath`, `--gc-sections`, `-z relro`, `-z now` and `-z noexecstack`. `npkcee -r` asks for `-r` (doc 03 §7), and `npkcee -gz` for `--compress-debug-sections` (doc 03 §8).

GCC and Clang pass much the same, and builds of other projects pass a lot more. [docs/OPTIONS.md](../../docs/OPTIONS.md) has every option that is taken, and every known one that is refused.

## 2. The way through the program

```
command line
  -> scripts of -T, version scripts, lists of names
  -> inputs: objects, libraries, scripts; archives by their index, a member when something wants it
  -> what every name means: groups, common symbols, --defsym, names of scripts and of the linker, exports
  -> what stays: --gc-sections, one of several equal strings, the libraries that are needed
  -> the scan: which slots, stubs, copies and changed instructions there are
  -> layout: the four loads with RELRO, or what a linker script says
  -> contents, relocations, dynamic tables, unwind table, symbol table, headers
  -> build ID, file, map, dependency file
```

The state is one `Session` full of flat tables, whose rows refer to each other by numbers of 13 types. [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) describes the program itself.

The scan decides everything that changes a size (doc 02 §2.3). So the standard layout runs once, and nothing after it changes a size. A linker script is gone through until a round changes nothing, 16 times at most, because its expressions may speak of what comes later. If the layout then turns out not to suit what the scan has decided, the link is done once more from the start without it: without changed GOT loads and without packed relocations. There's no loop beyond that.

With `-r` the way ends differently: behind "what stays", the sections are joined and written with their relocations and symbols, and nothing is scanned, applied or given an address (doc 03 §7).

- **Exit codes.** 0: the output is there. 1: something is wrong with the inputs, such as an undefined symbol or a relocation out of range. 2: something is wrong with the command line, or a file can't be read or written, and nothing worse. 3: an invariant of `npkld` doesn't hold, or memory is used up (`failsafe`). The seed program's own exit codes, 81 to 99, aren't part of this list.
- The output is written beside its final name and renamed. So a failed link leaves no new file, and an older one is still there.

### Kinds of output

| `LinkMode` | Options | Base | Interpreter | Relocates itself |
| :--- | :--- | :---: | :---: | :---: |
| `StaticExec` | `-static` | 0x400000 | no | only `IRELATIVE` |
| `StaticPie` | `-static -pie` | 0 | no | yes |
| `DynamicExec` | none | 0x400000 | yes | no, the loader does |
| `PieExec` | `-pie` | 0 | yes | no, the loader does |
| `SharedDso` | `-shared` | 0 | no | no, the loader does |
| `FlatBinary` | `--oformat=binary`, or `OUTPUT_FORMAT(binary)` in a script | 0x400000, or the script's | no | no |
| `Relocatable` | `-r` | none | no | no, it isn't linked yet |

- `--image-base` and a linker script put the image elsewhere.
- Of `-pie` and `-no-pie` the last one counts. Nothing takes `-static` back. `-shared` with `-pie` is an error (`NPKLD-CLI-007`), and so is `-r` with either, with `--oformat=binary` or with an option that gives an address.
- `-n` (`--nmagic`) and `-N` (`--omagic`) take only archives for `-l`, and nothing is protected after the start.
- When the inputs are read, a `DynamicExec` without any shared library becomes a `StaticExec`: there's nothing for a loader to do. A `StaticExec` or `StaticPie` with one, which stands in front of `-static` then, becomes a `DynamicExec` or `PieExec`.

### Diagnostics

A diagnostic has a code, a severity and a message, and may have a **place** (file, archive member, section, offset, symbol, function or object, line of the source; each only if there is one) and **related** places, each with a word on what it is. The function or object is the smallest symbol whose range has the offset. If there's none, it's the last label without a size in front of it, unless a symbol with a size ends in between. The line of a place in code comes from `.debug_line` (`src/input/line_table.npk`), and that of one in data from the entry of the variable in `.debug_info` (`src/input/data_lines.npk`), whose address is where the object begins. If the entry only defines what another one declares, it takes from that what it doesn't say itself. Both are read in the formats of DWARF 2 to 5, and one that can't be read is no error. A doubled symbol has its second definition as the place and the first as a related one. Usage and file errors have no place. The report's output name and link mode are left out when the command line was wrong before they were known. As much as possible is reported in one go: all undefined symbols, all missing libraries.

Every code is one row in `src/contracts/diag_catalog.npk`. Gate `AT-28` checks that each is raised by a case. `GEN-001` is for a defect of `npkld` itself, and for a lack of memory, which is what its case brings about.

## 3. Catalog of the 12 ports (`PORT-01`..`PORT-12`)

A port is what one part of the program offers to the others.

| Port ID | Contract Module / Interface | Owner WP | Primary Path |
| :--- | :--- | :--- | :--- |
| `PORT-01` | `HandlesAndElf64SpecV1` (`FileId`..`FdeId`, `LinkMode`, `DefKind`, `RefFlags`) | `WP-01` | `src/contracts/handles.npk` |
| `PORT-02` | `DiagAndSessionV1` (`NPKLD-*` catalog, CLI options, single `Session`) | `WP-02` | `src/contracts/session.npk` |
| `PORT-03` | `BinaryCursorAndScriptAstV1` (bounds-checked reader; the script's tables are in `src/contracts/ir_link.npk`) | `WP-06` | `src/io/cursor.npk` |
| `PORT-04` | `Elf64ObjAndDsoReaderV1` (`ET_REL`/`ET_DYN`, `SHN_XINDEX`, `SHT_GROUP`) | `WP-09` | `src/input/elf_reader.npk` |
| `PORT-05` | `UnixArchiveAndScriptV1` (`ar`/`SYM64`/thin, and what kind of file an input is) | `WP-12` | `src/input/archive.npk` |
| `PORT-06` | `GlobalSymbolResolverV1` (precedence matrix, members on demand, `COMMON`) | `WP-16` | `src/resolve/symtab.npk` |
| `PORT-07` | `GcAndMergeFragmentsV1` (`--gc-sections` mark-sweep, `SHF_MERGE` map) | `WP-19` | `src/resolve/gc_merge.npk` |
| `PORT-08` | `TargetOpsAndGotPltTlsV1` (`TargetOps`, GOT/PLT/IFUNC/COPY/TLS slots) | `WP-22` | `src/target/x86_64_scan.npk` |
| `PORT-09` | `WxRelroPageLayoutV1` (four loads and two for large data, `PT_GNU_RELRO`, `PT_TLS`, order of constructors) | `WP-26` | `src/layout/segments.npk` |
| `PORT-10` | `DynamicAndEhFrameTablesV1` (`.gnu.hash`, `.dynamic`, `.eh_frame_hdr`) | `WP-29` | `src/layout/dyn_eh.npk` |
| `PORT-11` | `X8664RelocAndRelaxEngineV1` (the 42 types of doc 02 §2.1 and the changes of §2.3, §2.4 and §4) | `WP-32` | `src/reloc/apply_x64.npk` |
| `PORT-12` | `FinalElfWriterAndMapV1` (`Ehdr`/`Phdr`/`Shdr`, `--oformat=binary`, `--build-id`, `-Map`) | `WP-35` | `src/emit/writer.npk` |

## 4. Known traps

| What goes wrong | How it shows in a naive linker | What `npkld` does |
| :--- | :--- | :--- |
| **`libc.so` and `libm.so` are text** on Debian and Ubuntu | `"bad ELF magic"` on `-lc` / `-lm` | The first bytes decide what an input is. What is neither ELF nor an archive goes to `src/input/linker_script.npk` (doc 01 §3.1). |
| **`STT_GNU_IFUNC` in static programs** | A crash in `__libc_start_main`, because nobody has called the resolver of `memcpy` | `.rela.iplt` and the two names around it exist **only** in a static, position-dependent program. In the others the names stay undefined and weak, so they're 0 and glibc's own loop over them does nothing (doc 02 §3). |
| **The address of an IFUNC** | A library gets the resolver instead of the function, or two different addresses of one function | A symbol whose address is taken, or that a program exports, stands for its stub everywhere (doc 02 §3). |
| **A weak reference takes an archive member** | Large programs, or surprising duplicate symbols from `libgcc.a` | A weak reference alone never takes a member. The candidate is remembered, so a strong reference that comes later does (doc 02 §1.2). |
| **Libraries that need each other** (`liba.a` and `libb.a`) | Undefined references without `--start-group` | Every archive's index stays known, and a member is taken whenever something wants it, before or after the archive (doc 01 §2.2). |
| **References to merged strings by their section** | Wrong strings at run time | The place in the section, as the addend gives it, selects the string. Where a reference could mean two places, its section isn't merged (doc 01 §1.3). |
| **Changed GOT loads in huge programs** | A distance of more than 2 GiB in 32 bits | A bound on the size of the image decides before layout. If a distance is too great after all, the link starts again without such changes (doc 02 §2.3). |
| **`--gc-sections` takes too much** | Constructors never run, or records of dropped functions spoil the unwind table | The full list of roots is doc 03 §3. An unwind record lives and dies with the section its first address points to. |
| **Unwind records for no code** | An exception isn't caught, because an empty record hides the one behind it | Such records aren't in the search table (doc 03 §5.1). |
| **RELRO ends inside a page** | Part of the GOT stays writable, or `.data` faults | RELRO is a load of its own whose memory ends on a page (doc 03 §1). |
