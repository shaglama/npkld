# How npkld is built

This page is for people who want to change npkld, or to find out why it does what it does. It describes the program as it is: the way from the command line to the output file, the tables in between, and what each source file is for.

What a linker has to do, down to single bytes, is written down in [the specification](../roadmap/plan/README.md). Comments in the code refer to it as "doc 02 section 2.3".

- [The way of a link](#the-way-of-a-link)
- [Tables and handles](#tables-and-handles)
- [Memory](#memory)
- [Sections](#sections)
- [Symbols](#symbols)
- [Relocations](#relocations)
- [Layout](#layout)
- [Joined objects](#joined-objects)
- [When a link runs twice](#when-a-link-runs-twice)
- [Other programs](#other-programs)
- [Errors](#errors)
- [Rules the code keeps](#rules-the-code-keeps)
- [The source files](#the-source-files)
- [How to add something](#how-to-add-something)

## The way of a link

The function `link` in `src/npkld.npk` is the whole link, one step after the other. A step reads what earlier steps have put into the tables, and no step goes back.

```
command line                                              driver/cli
  │
  ▼  read -T scripts, version scripts, lists of names     input/layout_script, version_script, name_list
  ▼  read the inputs, and take members from archives      input/archive, elf_reader, linker_script
  │    ... resolving symbols on the way                   resolve/symtab
  │
  ├─ what does every name mean?
  │    common symbols, --defsym, names of scripts,        resolve/cli_syms, script_syms
  │    names that the linker makes, what is exported      resolve/synth_syms, exports
  │
  ├─ what stays?
  │    --gc-sections, equal strings and constants         resolve/gc_merge, str_merge
  │    equal functions, for --icf                         resolve/fold, addr_uses
  │    the libraries that are needed                      resolve/exports
  │
  ├─ what does every relocation need?
  │    GOT slots, stubs, copies, dynamic relocations      target/x86_64_scan, slots
  │    then the dynamic tables                            layout/dyn_eh, gnu_hash, relr
  │                                                       (the sizes of all sections are known now)
  ├─ where does everything go?
  │    what options want to have first                    layout/section_order, call_order
  │    the usual layout                                   layout/sec_group, segments
  │    or that of a linker script                         layout/script_match, _group, _layout
  │
  ▼  write contents, relocations, tables and headers      emit/writer, reloc/apply_x64
  ▼  build ID, map, dependency file                       emit/build_id, map_file, dep_file
output file
```

`-r` leaves this way behind "what stays?" and goes [one of its own](#joined-objects).

The scan of the relocations decides everything that changes a size: which slots and stubs there are, which instructions get shorter. So the usual layout runs once, and nothing after it changes a size. Only a linker script needs several rounds, because its expressions may speak of things that stand further down.

## Tables and handles

All state is in one `Session` (`src/contracts/session.npk`), which is passed to every function that needs it. There are no global variables.

A `Session` is mostly tables: flat arrays of records. Records refer to each other by *handles*, which are numbers in a small type of their own (`SymId`, `SecId`, `OutSecId`, … in `src/contracts/handles.npk`). The compiler thus refuses a symbol where a section is meant. Handles count from 1, and 0 stands for "none".

| Table | One record is | Filled by |
| --- | --- | --- |
| `files` | an object, an archive member or a shared library | `input/elf_reader.npk` |
| `input_secs` | a section of an object, a common symbol, or a section that the linker makes | `input/elf_reader.npk`, `layout/made_secs.npk` |
| `input_syms` | an entry in the symbol table of one file | `input/elf_reader.npk` |
| `strings` | a name; every name is in it once | `resolve/intern.npk` |
| `symbols` | what a name stands for in the whole link | `resolve/symtab.npk` |
| `pieces` | one string or constant of a mergeable section | `resolve/str_merge.npk` |
| `eh_cies`, `eh_fdes` | a record of `.eh_frame` | `input/eh_split.npk` |
| `archives`, `archive_members` | an archive, and a member that its index names | `input/archive.npk` |
| `script` | statements, patterns, memory regions and expressions of the linker scripts | `input/layout_script.npk` |
| `got_slots`, `plt_slots`, `dyn_relocs` | what relocations need | `target/slots.npk` |
| `out_secs`, `phdrs` | a section and a program header of the output | `layout/` |

The records are defined in `src/contracts/ir_link.npk`.

**Names are numbers.** A `StrId` is the place of a name in the table `strings`, so two names are equal if their numbers are. The record of a name also says which symbol has it, which COMDAT group was kept under it, which archive members define it, and which output section is called that. After a name has been read once, nothing is ever looked up by its text again.

## Memory

Long tables, the input files and the output live in *regions* (`src/io/region.npk`). A region is a range of addresses that is reserved at the start and filled with memory as it is used. So a table grows without being copied, and what refers to it stays valid. The regions share out the address space there is: 16 TiB, or what `ulimit -v` allows. Short tables are ordinary lists.

- **Inputs** are mapped into one region, side by side. A place in any input is one number, the offset in `Session.raw_bytes`, and parts of files that nobody looks at cost nothing. Relocations are never copied, but read where they lie (`src/input/reloc_view.npk`). What compressed sections unpack to is put behind the files, and nothing after that has to know.
- **The output** is made in memory as one image and written in one go, to a file beside its final place that is then renamed. So there is never half an output, and a link that fails leaves the old file alone. If debug sections are to be compressed, that happens in the image once their contents are complete, and what stands behind them moves up.

## Sections

Every input section has a `SecBody`, which says where its contents come from:

| `SecBody` | Contents |
| --- | --- |
| `FromFile` | copied from the input, with its relocations applied |
| `Pieces` | strings or constants; of several equal ones, one is kept in the pool of the output section |
| `Records` | `.eh_frame`, taken over record by record without those of dropped functions |
| `FromLinker` | made by the linker: `.got`, `.plt`, `.dynamic`, notes and others |

The sections that the linker makes stand in the same table as those of the inputs (`src/layout/made_secs.npk`). Layout, linker scripts and the map treat them like all others. They exist before the scan, get their sizes after it, and the empty ones are dropped.

## Symbols

For each name, a `Symbol` keeps apart who refers to it, who defines it and how, and which archive offers a definition. The function `def_combine` in `src/contracts/elf64_spec.npk` says what comes of two definitions. So the order of the inputs only counts where the rules say that it does, as with two weak definitions.

An archive's index is read when the archive is met, and its members are taken when something asks for them, whether that comes before or after the archive. That is how ld.lld does it. An object behind `--start-lib` is entered as an archive with one member. `--warn-backrefs` reports where a linker that reads from left to right wouldn't find a symbol.

An archive member defining `f@@V1` can satisfy requests for both `f` and `f@V1`. For explicit versions, `src/resolve/symtab.npk` indexes each shared library's definitions by name and version on demand. It combines the two names when they resolve to the same default definition, before section collection for objects and after `--as-needed` for libraries. This keeps a single dynamic symbol and set of relocation slots.

Common definitions become zero-filled input sections. Ordinary commons use `COMMON` and normally go in `.bss`. Thread-local commons use `.tcommon`, carry the TLS flag and normally go in `.tbss`. The distinction lets the loader allocate independent storage for each thread.

`src/resolve/exports.npk` then settles what the output exports and what the loader may replace, from visibility, version scripts, `-Bsymbolic` and the kind of output. Which line of a version script counts for a symbol is up to `src/resolve/name_rules.npk`.

The tables only have symbols as the objects do. What one stands for in C++ or Rust is worked out when it's shown, in a message or in the map, or when a version script asks for it with `extern "C++"`: `src/resolve/mangled_name.npk` reads a symbol into a small tree, and `src/resolve/demangle.npk` writes that as text. Rust's newer symbols read like what they stand for, so `src/resolve/rust_name.npk` writes the text at once. Since damaged objects can have symbols that are nested without end or stand for gigabytes of text, both have limits, and a symbol that exceeds them is shown as it is.

## Relocations

There are two passes. The first one decides, the second one writes.

1. **The scan** (`src/target/x86_64_scan.npk`) goes over the relocations of all loaded sections that are kept. It checks that each is allowed, notes what its symbol needs (`Symbol.needs`: a slot, a stub, a fixed address), and chooses the shorter forms of thread-local accesses and of instructions that use the GOT. For the latter it compares the bytes of the whole instruction sequence. What it decides about a relocation is one byte in `Session.rel_state`. At its end, `src/target/slots.npk` gives out the slots in the order in which the symbols first needed one.
2. **The application** (`src/reloc/apply_x64.npk`) writes contents and values into the image. What can still go wrong is a value that doesn't fit into its field.

Whatever writes an address, asks `src/reloc/addresses.npk` for it: contents, the GOT, unwind tables, dynamic relocations and symbol tables alike.

With `--emit-relocs` they are gone over once more, by the same code as for [joined objects](#joined-objects), which writes them behind the image. For an instruction that was replaced, `src/reloc/as_rewritten.npk` says which relocation the new one has.

## Layout

**The usual one** has four loads, each with pages of its own: read-only data, code, data that becomes read-only after the start (RELRO), and writable data. Two more stand behind these if there is large data of the medium code model, which may lie further away than ordinary instructions reach: one for constants, one for variables. `src/layout/sec_group.npk` decides which output section an input section goes to and in what order they stand, `src/layout/segments.npk` gives out addresses and file offsets.

**A linker script** is worked through in four steps:

1. `src/layout/script_match.npk` finds the pattern that takes each input section.
2. `src/layout/script_group.npk` puts them in order, and finds a place for those that the script doesn't mention.
3. `src/layout/script_layout.npk` goes over the statements from top to bottom, again and again until nothing moves any more, with `src/layout/script_expr.npk` for the values of expressions.
4. A last round reports errors and notes what goes into the file. Then `src/layout/cross_refs.npk` looks for references that `NOCROSSREFS` forbids.

`-Ttext`, `--section-start` and the like use the same way, with a script that is built in (`src/input/default_script.npk`).

## Joined objects

`-r` makes an object, which has no addresses and nothing for a loader. It shares the reading, the names, `--gc-sections`, and the way of linker scripts with all other links. In place of the scan, the usual layout and the application of relocations, the function `join_objects` in `src/npkld.npk` does this:

1. `src/layout/object_layout.npk` finds an output section for each section that no script places: one with the same name and of the same kind, or a new one. Section groups stay groups, and each of their members an output section of its own.
2. `layout_object` in `src/layout/script_layout.npk` gives every section its place in its output section. If there's no script, that's as if there were an empty one.
3. `src/emit/kept_relocs.npk` goes over all relocations, first to count them and to find out which symbols they need, and later to write them. Each one moves with its section, and refers to its symbol or to a place in an output section.
4. `src/emit/object_syms.npk` writes the symbols in between, and `src/emit/object_out.npk` puts the file together.

Linking the object has to give what linking its parts gives. So what depends on which file a section came from is decided here, as the next link sees only one file, and everything else is left to that link. The rules are in [the specification](../roadmap/plan/03-SEGMENT-LAYOUT-DYNAMIC-TABLES-RELRO-AND-UNWIND-SPEC.md), section 7.

## When a link runs twice

Some decisions are made before the layout and can turn out not to suit it:

- instructions that do without their slot in the GOT, when the target is more than 2 GiB away from the code, or its address too large to stand in the instruction itself,
- packed relocations (`-z pack-relative-relocs`), when a word that the loader has to move is at an odd address.

Then `Session.start_over` is set, and `main` runs the link once more without the two. That's rare. A linker script can put anything anywhere, but without one, slots are only avoided if the sizes of all sections leave room for it, so the image has to come very close to 2 GiB.

Link-time optimization always takes two runs. In the first, `src/input/gcc_code.npk` enters objects with GCC's own code with nothing but the names that they define and need, which is enough to resolve all symbols and to take members from archives. Then `src/driver/lto.npk` writes down for GCC what became of each symbol, calls its `lto-wrapper`, and notes the names of the objects that this has made. In the second run, these stand in the place of the first object with GCC's code, and those with GCC's code are there without names, sections or symbols.

What one run finds out for the next is in `Session.found`. Everything else begins from nothing, so that the second run can't depend on the first in ways that nobody knows of.

## Other programs

npkld starts other programs in two cases, and only if an option names them: GCC's `lto-wrapper`, and the one for `--error-handling-script`. `src/io/child.npk` starts them without a shell, with npkld's own environment, and waits until they are done. This is also the only place where npkld looks at its environment: with `-save-temps` among GCC's options in `COLLECT_GCC_OPTIONS`, the objects that GCC makes are kept.

## Errors

`src/io/diag_json.npk` records what is wrong and goes on, so that one run reports as much as possible. Each message has a code from `src/contracts/diag_catalog.npk`, a severity, and a place in the inputs if there is one. All codes are explained in [DIAGNOSTICS.md](DIAGNOSTICS.md). At the end, `src/input/source_lines.npk` goes over the files that messages name, once for each file, and finds out in which functions and on which lines of the source the places are.

Damaged inputs are errors like any other: every read of an input checks its range, either in the cursor (`src/io/cursor.npk`) or once for a whole table. A fault in npkld itself, such as an index outside of a table or a number that overflows, ends in `failsafe`, which reports `NPKLD-GEN-001` with exit code 3. So does running out of memory.

## Rules the code keeps

- **The same inputs give the same bytes by default.** Input order determines the order of output records. The explicit exceptions are `--build-id=uuid` and a zero seed for `--shuffle-sections`.
- **One thread.** What this costs and why it is still fast is explained in [PERFORMANCE.md](PERFORMANCE.md).
- **No library but Nitpick's own.** npkld is a static program without libc and talks to the kernel itself.
- **Raw memory in one place.** Numbers become slices of memory in `src/io/region.npk` and nowhere else, and each of its functions checks its range first. `src/io/child.npk` has pointers for what the kernel needs to start a program. All other code uses slices and lists, whose accesses the language checks.
- **No code made at run time**: npkld is compiled with `--extra-picky=no-wildx`, which refuses that.
- **Unknown things are refused**, never skipped: options, relocation types, statements of scripts. A link that works has done what was asked.

## The source files

About 33,500 lines, all in `src/`. Every file begins with a comment that says more.

### Main program

| File | What it does |
| --- | --- |
| `src/npkld.npk` | the order of the steps, exit codes, `failsafe` |

### `contracts`: what all others share

| File | What it does |
| --- | --- |
| `src/contracts/handles.npk` | the types of handles |
| `src/contracts/session.npk` | options, `Session`, and their first values |
| `src/contracts/ir_link.npk` | the records of the tables |
| `src/contracts/elf_raw.npk` | constants of the ELF format, and the relocation types |
| `src/contracts/elf64_spec.npk` | small rules without side effects: how definitions combine, ranges of values, alignment, hashes |
| `src/contracts/diag_catalog.npk` | codes, severities and texts of all messages |

### `driver`: the command line

| File | What it does |
| --- | --- |
| `src/driver/cli.npk` | options, from arguments and response files |
| `src/driver/option_values.npk` | what the values of options mean |
| `src/driver/z_keywords.npk` | the keywords of `-z` |
| `src/driver/search_paths.npk` | where libraries and scripts are looked for, and which files take the place of others |
| `src/driver/trace.npk` | `-y`, which tells where a symbol is defined and used |
| `src/driver/lto.npk` | link-time optimization: what GCC has to know, and starting it |
| `src/driver/error_script.npk` | `--error-handling-script` |
| `src/driver/reproduce.npk` | `--reproduce`, which packs all that is needed to do a link again |

### `input`: reading

| File | What it does |
| --- | --- |
| `src/input/archive.npk` | archives, taking members, and what kind of file an input is |
| `src/input/elf_reader.npk` | objects and shared libraries |
| `src/input/gcc_code.npk` | objects with GCC's own code: their names |
| `src/input/elf_validate.npk` | the ELF header and the bounds of the section table |
| `src/input/crel.npk` | relocations in compact form, unpacked |
| `src/input/unpack.npk` | compressed sections |
| `src/input/binary_file.npk` | any file as data, for `-b binary` |
| `src/input/names_file.npk` | the names of another program, for `--just-symbols` |
| `src/input/asked_libs.npk` | the libraries that objects ask for themselves |
| `src/input/reloc_view.npk` | relocations, where they lie in the inputs |
| `src/input/eh_split.npk` | `.eh_frame`, cut into records |
| `src/input/source_lines.npk` | the function and the line of the source that the place in a message belongs to |
| `src/input/line_table.npk` | `.debug_line`, which has the lines of code |
| `src/input/data_lines.npk` | `.debug_info`, for the lines of variables |
| `src/input/dwarf_bytes.npk` | the numbers and texts of both |
| `src/input/linker_script.npk` | scripts among the inputs, such as glibc's `libc.so` |
| `src/input/script_order.npk` | the order of the statements of all scripts; `INSERT`, `--section-ordering-file`, and where each `--defsym` stands |
| `src/input/layout_script.npk` | scripts given with `-T` |
| `src/input/script_inputs.npk` | the files that scripts name, and their places among the inputs |
| `src/input/script_lexer.npk` | the words of both |
| `src/input/default_script.npk` | the built-in script, for `-Ttext` and the like, and for `INSERT` |
| `src/input/version_script.npk` | version scripts and dynamic lists |
| `src/input/name_list.npk` | the lists of `--retain-symbols-file`, `--remap-inputs-file`, `--symbol-ordering-file` and `--call-graph-ordering-file` |

### `resolve`: names, and what is kept

| File | What it does |
| --- | --- |
| `src/resolve/intern.npk` | the table of names |
| `src/resolve/symtab.npk` | global symbols |
| `src/resolve/cli_syms.npk` | `-u`, `-e`, `--defsym`, `--require-defined` |
| `src/resolve/script_syms.npk` | names that a linker script assigns or uses |
| `src/resolve/synth_syms.npk` | names that the linker makes, such as `__bss_start` |
| `src/resolve/undefined.npk` | undefined symbols and who refers to them |
| `src/resolve/name_rules.npk` | which line of a version script or list counts for a symbol, and what a pattern matches |
| `src/resolve/exports.npk` | exports, versions, libraries that are needed |
| `src/resolve/gc_merge.npk` | `--gc-sections` |
| `src/resolve/str_merge.npk` | equal strings and constants |
| `src/resolve/str_tails.npk` | strings that others end with, for `-O2` |
| `src/resolve/addr_uses.npk` | which functions and constants need an address of their own, for `--icf` |
| `src/resolve/fold.npk` | equal functions and constants, for `--icf` |
| `src/resolve/mangled_name.npk` | C++ symbols such as `_ZN2ns3varE`, taken apart |
| `src/resolve/demangle.npk` | and written as the source has them, `ns::var` |
| `src/resolve/rust_name.npk` | the same for symbols of Rust that begin with `_R` |

### `target`: what x86-64 needs before layout

| File | What it does |
| --- | --- |
| `src/target/x86_64_scan.npk` | the scan of the relocations |
| `src/target/tls_ifunc_plan.npk` | thread-local accesses and their shorter forms |
| `src/target/slots.npk` | GOT slots, stubs, copies of library objects, dynamic relocations |
| `src/target/plt_stubs.npk` | the machine code of the stubs |
| `src/target/stub_frames.npk` | the unwind records of the stubs |
| `src/target/target_ops.npk` | base address, and the limit for avoided slots |

### `layout`: places and tables

| File | What it does |
| --- | --- |
| `src/layout/made_secs.npk` | the sections that the linker makes |
| `src/layout/section_order.npk` | what stands first in an output section, if an option says so, and `--shuffle-sections` |
| `src/layout/call_order.npk` | the order of functions by who calls whom |
| `src/layout/sec_group.npk` | output sections and their order |
| `src/layout/old_arrays.npk` | `.ctors` and `.dtors`, which become `.init_array` and `.fini_array` |
| `src/layout/object_layout.npk` | output sections of an object that is made of others |
| `src/layout/segments.npk` | addresses, file offsets, program headers |
| `src/layout/script_match.npk` | which pattern of a script takes a section |
| `src/layout/script_group.npk` | the order that a script asks for, and the sections it doesn't mention |
| `src/layout/script_layout.npk` | addresses, loads and file offsets with a script |
| `src/layout/script_expr.npk` | values of expressions |
| `src/layout/cross_refs.npk` | references that `NOCROSSREFS` forbids |
| `src/layout/dyn_eh.npk` | `.dynamic`, `.dynsym`, `.dynstr`, versions |
| `src/layout/gnu_hash.npk` | the order of `.dynsym`, `.gnu.hash`, `.hash` |
| `src/layout/dyn_relocs.npk` | `.rela.dyn`, `.rela.plt`, `.rela.iplt` |
| `src/layout/relr.npk` | `.relr.dyn`, the packed form |
| `src/layout/relative_report.npk` | `-z report-relative-reloc` |
| `src/layout/eh_frame_hdr.npk` | `.eh_frame` and its search table |
| `src/layout/property_note.npk` | `.note.gnu.property` |
| `src/layout/package_note.npk` | `.note.package`, and npkld's name in `.comment` |

### `reloc`: values

| File | What it does |
| --- | --- |
| `src/reloc/addresses.npk` | the final address of anything |
| `src/reloc/apply_x64.npk` | writing the values of relocations |
| `src/reloc/gotpcrelx.npk` | instructions that do without their slot in the GOT |
| `src/reloc/tls_rewrite.npk` | shortened thread-local accesses |
| `src/reloc/as_rewritten.npk` | the relocations that the instructions of the last two have, for `--emit-relocs` |
| `src/reloc/split_stack.npk` | functions with `-fsplit-stack` that call code without it |

### `emit`: writing

| File | What it does |
| --- | --- |
| `src/emit/writer.npk` | contents, headers, and the order of writing |
| `src/emit/symtab_out.npk` | `.symtab` |
| `src/emit/str_table.npk` | `.strtab` and `.shstrtab` |
| `src/emit/object_out.npk` | the file for `-r` |
| `src/emit/object_syms.npk` | its symbol table |
| `src/emit/kept_relocs.npk` | the relocations in it, and those that `--emit-relocs` keeps in an image |
| `src/emit/pack_debug.npk` | `--compress-debug-sections`, `--compress-sections` |
| `src/emit/build_id.npk` | `--build-id` |
| `src/emit/map_file.npk` | `-Map` |
| `src/emit/cross_table.npk` | `--cref` |
| `src/emit/memory_usage.npk` | `--print-memory-usage` |
| `src/emit/dep_file.npk` | `--dependency-file` |
| `src/emit/archive_reports.npk` | `--why-extract`, `--print-archive-stats` |

### `io`: tools

| File | What it does |
| --- | --- |
| `src/io/region.npk` | memory: regions, copying, comparing, loading and storing numbers |
| `src/io/cursor.npk` | reading inputs with checks |
| `src/io/out_file.npk` | writing files |
| `src/io/child.npk` | starting another program |
| `src/io/tar_file.npk` | writing archives for `tar` |
| `src/io/paths.npk` | names of files, and why one can't be read or written |
| `src/io/diag_json.npk` | messages, as text and as JSON |
| `src/io/text_buf.npk` | putting text together |
| `src/io/sort.npk` | sorting by a number or by a text |
| `src/io/inflate.npk` | unpacking zlib |
| `src/io/zstd.npk` | unpacking Zstandard |
| `src/io/repeats.npk` | finding repeated bytes, for both ways of packing |
| `src/io/bit_sink.npk` | writing bits and Huffman codes, for both |
| `src/io/deflate.npk` | packing as zlib |
| `src/io/zstd_pack.npk` | packing as Zstandard |
| `src/io/digest.npk` | BLAKE2b, SHA-256, SHA-1, MD5 |

## How to add something

Build with `scripts/build.sh -O2 src/npkld.npk`, and run the tests that [TESTING.md](TESTING.md) describes. In each case below, a test fails if a step is forgotten.

**An option.** Add a field to `Options` in `src/contracts/session.npk`, its first value to `options_default`, and its name to `src/driver/cli.npk`, or to `src/driver/z_keywords.npk` for a keyword of `-z`. Describe it in [OPTIONS.md](OPTIONS.md); `tests/check_docs.py` compares that page with the code. Add a case to `tests/semantics/cases_options.py` or `tests/semantics/cases_rare.py` and see whether ld.lld and GNU ld agree with it.

**A message.** Add its number, severity and text to `src/contracts/diag_catalog.npk` and a line to [DIAGNOSTICS.md](DIAGNOSTICS.md). The semantics suite needs a case that raises it, or a full run fails.

**A relocation type.** Its number and its line in the table of traits go to `src/contracts/elf_raw.npk`. The scan decides what it needs, `src/reloc/apply_x64.npk` writes it, and the gate AT-20 in `tests/stage4` tries it at the edges of its range.

**A section that the linker makes.** Add it to `Made` and to `add_made_sections`, which have the same order, in `src/layout/made_secs.npk`. Set its size before layout with `set_made_size`, write it from `src/emit/writer.npk`, and give it a place in `src/layout/sec_group.npk`.
