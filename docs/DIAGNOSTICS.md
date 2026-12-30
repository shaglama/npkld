# Diagnostics

Every message has a code that stays the same between versions, so scripts can rely on it. The codes, their severity and their text come from [`src/contracts/diag_catalog.npk`](../src/contracts/diag_catalog.npk), and `tests/check_docs.py` compares this page with it.

- [What a message looks like](#what-a-message-looks-like)
- [Exit codes](#exit-codes)
- [The JSON report](#the-json-report)
- [All codes](#all-codes)

## What a message looks like

```
npkld: NPKLD-SYM-002 [Error] main.o:.text+0x2a in main (main.c:5): undefined symbol: compress
npkld: NPKLD-SYM-001 [Error] b.o:.bss+0x0: duplicate symbol definition: init
  note: previous definition: a.o:.bss+0x0
```

After the code and the severity comes the place, as far as it is known: the file, with the archive member in brackets, the section and the offset in it, and the function or object that has the bytes there. If the file has debug information (`-g`), the line of the source follows in brackets: that of the code, or the one that declares the variable. If the place refers to a symbol that the rest of the message doesn't name, that stands behind the offset, in quotes: `a.o:.text+0x7 'counter' in main (a.c:12)`.

Then come the text for the code and the details. Notes name other places that have to do with it.

Names of C++ and Rust are shown as the source has them, `ns::Foo::bar(int)` for the symbol `_ZN2ns3Foo3barEi`. With [`--no-demangle`](OPTIONS.md#reports) you see the symbols themselves.

Messages go to standard error at the end of the link. npkld reports everything it finds in a phase, for instance all undefined symbols, before it stops.

| Severity | Meaning |
|---|---|
| Warning | The output is written all the same. `-w` hides warnings, `--fatal-warnings` makes them errors. |
| Error | Something is wrong with the inputs. There is no output. |
| Fatal | Something is wrong with the command line, or a file can't be read or written. |

If the link fails, an output file from an earlier link is left as it is: npkld writes to a temporary file and renames it at the end.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | The output is there, possibly with warnings. |
| 1 | An error in the inputs: an undefined symbol, a damaged file, a relocation out of range. |
| 2 | An error in the command line, or in reading or writing a file. If there are errors in the inputs as well, the code is 1. |
| 3 | npkld ran out of memory, or it has a bug. The message is `NPKLD-GEN-001`. |

## The JSON report

`--json-diag` writes one line of JSON to standard error instead of the text; `--json-diag=FILE` writes it to a file in addition to the text. The report is there for every link, also for one without messages, but not with exit code 3.

```json
{
  "linkerVersion": "0.1.0",
  "outputFile": "prog",
  "linkMode": "DynamicExec",
  "exitCode": 1,
  "diagnostics": [
    {
      "code": "NPKLD-SYM-002",
      "severity": "Error",
      "message": "undefined symbol: compress",
      "place": { "file": "main.o", "section": ".text", "offset": 42, "symbol": "compress",
                 "inside": "main", "source": "main.c", "line": 5 }
    }
  ]
}
```

`linkMode` is `StaticExec`, `StaticPie`, `DynamicExec`, `PieExec`, `SharedDso`, `FlatBinary` or `Relocatable`. It and `outputFile` are missing if the command line is wrong. `place` has only the keys that are known: `file`, `member`, `section`, `offset`, `symbol`, `inside`, which is the function or object that has the bytes, and `source` with `line`. `related` is a list of notes, each with `what` and a `place`. Symbols are always as the objects have them, also in `message`. Names in damaged files may hold any bytes; what isn't UTF-8 becomes U+FFFD, so that the report is always valid.

The schema is `DiagnosticReportV1` in [`npkld-contracts.schema.json`](../roadmap/plan/npkld-contracts.schema.json).

## All codes

### General

| Code | Severity | Text | What it means |
|---|---|---|---|
| `NPKLD-GEN-001` | Fatal | internal error | The message says `out of memory`, `out of stack space`, or what went wrong inside npkld. The latter is a bug worth reporting. The exit code is 3. |

### The command line and files

| Code | Severity | Text | What it means |
|---|---|---|---|
| `NPKLD-CLI-001` | Fatal | invalid command line | An option lacks its value, or has one that makes no sense. |
| `NPKLD-CLI-002` | Fatal | unknown option | There is no such option. [OPTIONS.md](OPTIONS.md) lists those that there are. |
| `NPKLD-CLI-003` | Fatal | unsupported option | npkld knows the option but [doesn't do what it asks for](OPTIONS.md#refused). |
| `NPKLD-CLI-004` | Fatal | cannot read input file | The message says why: it isn't there, it's a directory, permission is missing, or a limit like `ulimit -v` leaves no address space for it. With the line of a script, it's a file that [only a pattern names](LINKER-SCRIPTS.md#files-that-a-script-names). If you mean a member of an archive, write `archive.a:member.o`, or `*member.o`. |
| `NPKLD-CLI-005` | Error | cannot find library | No directory has what `-l`, or an object by itself (`#pragma comment(lib, ...)`), asks for. Name its directory with `-L`. Under `-static` and with `-r` only `libNAME.a` counts. |
| `NPKLD-CLI-006` | Fatal | no input files | There is nothing to link. |
| `NPKLD-CLI-007` | Fatal | conflicting linker options | Two options ask for different files, such as `-shared` and `-pie`, or `-r` and `-pie`. Or `--gc-sections` is given with `-r` and nothing says what to keep, or `--filter` or `--no-define-common` without `-shared`, or `-z nosectionheader` with an output that is nothing without its sections, or `--compress-sections` with one that is loaded. |
| `NPKLD-CLI-008` | Warning | library is for another kind of processor, so the search goes on | `-l` has found a library for another processor, or for programs of 32 bits, and takes the next one of this name. If there is none, you have only the wrong one. `--no-warn-search-mismatch` turns this off. |
| `NPKLD-CLI-009` | Warning | the program for --error-handling-script failed | It can't be started, or ended with an error. It's said once. |
| `NPKLD-OUT-001` | Fatal | failed to write output file | The output, a report, the dependency file or the archive of `--reproduce` can't be written. If only some of the bytes could, the disk is full, or a quota or limit is reached. |
| `NPKLD-OUT-002` | Fatal | failed to atomically rename output file | The finished output can't take its place, for instance because a directory has this name. |
| `NPKLD-OUT-003` | Fatal | failed to write -Map file | Then there is no output either. |

### Objects and shared libraries

| Code | Severity | Text | What it means |
|---|---|---|---|
| `NPKLD-ELF-001` | Error | invalid ELF magic | An archive member that the index names isn't an ELF file. |
| `NPKLD-ELF-002` | Error | unsupported or invalid ELF header field | Most often an object for another machine, or a 32-bit one. Or a program that is linked already: `-R FILE` takes [its names](OPTIONS.md#names-of-another-program). Or a section has a type that no standard knew when npkld was written, so that leaving it out could go wrong. |
| `NPKLD-ELF-003` | Error | truncated ELF structure | The file ends too early, or a table points behind its end. |
| `NPKLD-ELF-004` | Error | invalid section index or SHT_SYMTAB_SHNDX | A symbol is in a section that doesn't exist. |
| `NPKLD-ELF-005` | Error | ELF file has no section headers | They were removed, for instance by `sstrip`. |
| `NPKLD-ELF-006` | Error | invalid SHT_GROUP section | A group of sections lists one that doesn't exist, or that is in another group. |
| `NPKLD-ELF-007` | Error | a compressed section cannot be unpacked | Its method is unknown, its data is damaged, or it is one that a program loads, which may not be compressed. |
| `NPKLD-ELF-008` | Error | invalid symbol table entry | A symbol table is damaged, or there are several. Or a program that `-R` names has none, as it's stripped. |
| `NPKLD-ELF-009` | Error | invalid relocation section | Its entries have the wrong size or are damaged, or it is for a section that doesn't exist. |
| `NPKLD-ELF-010` | Error | invalid GNU symbol version table | The versions of a shared library's symbols can't be read. |
| `NPKLD-ELF-011` | Error | the file holds only code for link-time optimization, and nobody compiles it | GCC compiles its own code if you [link with `gcc`](OPTIONS.md#link-time-optimization). Otherwise compile without `-flto`, or with `-ffat-lto-objects`, which adds ordinary code. That's also what to do about code of `clang -flto`. |
| `NPKLD-ELF-012` | Error | a shared library cannot be linked statically | It stands behind `-static` or `-Bstatic`, or the output is a flat image or an object (`-r`). |
| `NPKLD-ELF-013` | Error | link-time optimization failed | GCC says why, right in front of this message. The details have the program that npkld has called, and how it ended. |
| `NPKLD-ELF-014` | Warning | the output has no code for link-time optimization, because some of the inputs have none | With `-r`: objects with and without such code can't become one that has both. The output is all right, but a later link can't optimize it. |

### Archives

| Code | Severity | Text | What it means |
|---|---|---|---|
| `NPKLD-ARC-001` | Error | invalid archive member header | The archive is damaged. |
| `NPKLD-ARC-002` | Error | archive has object members but no symbol index | Run `ranlib` on it. |
| `NPKLD-ARC-003` | Error | BSD archive index not supported; run ranlib | GNU's or LLVM's `ranlib` make the usual index. |
| `NPKLD-ARC-005` | Error | truncated archive | The archive ends within a member. |
| `NPKLD-ARC-010` | Warning | symbol also provided by another archive member | `--warn-archive-duplicates`: the note says which member was taken. |

### Linker scripts and version scripts

The details begin with the number of the line.

| Code | Severity | Text | What it means |
|---|---|---|---|
| `NPKLD-SCR-001` | Error | file is not an ELF object, an archive or a linker script | An input whose kind npkld doesn't recognize. |
| `NPKLD-SCR-002` | Error | linker script syntax error | |
| `NPKLD-SCR-003` | Error | unsupported linker script command | It is one of [those that npkld lacks](LINKER-SCRIPTS.md#not-supported), or there is no such command. |
| `NPKLD-SCR-004` | Error | linker script includes itself | Directly or through others. |
| `NPKLD-SCR-005` | Error | linker script nesting exceeds limit of 16 | |
| `NPKLD-SCR-006` | Error | unsupported format or architecture (expected elf64-x86-64 or binary) | In `OUTPUT_FORMAT`, `TARGET` or `OUTPUT_ARCH`. The last one takes everything that begins with `i386` or `x86`. |
| `NPKLD-SCR-007` | Error | linker script moved location counter backwards | `.` can only grow within a section, and between sections unless they are in memory regions. |
| `NPKLD-SCR-008` | Error | output section overflows MEMORY region | The message says by how many bytes, and which section is the first that sticks out. |
| `NPKLD-SCR-009` | Error | linker script ASSERT failed | The details are the script's own words. |
| `NPKLD-SCR-010` | Warning | the linker script has no place for this section | `--orphan-handling=warn`. With `error` it is an error. |
| `NPKLD-SCR-011` | Error | version script syntax error | Also in a dynamic list, and for an unknown parent or a version that is declared twice. |
| `NPKLD-SCR-013` | Error | linker script expression has no value | Check for division by zero, undefined names, circular `--defsym` aliases or addresses that never settle. |
| `NPKLD-SCR-014` | Error | output sections overlap | `--no-check-sections` allows it. |
| `NPKLD-SCR-015` | Error | no MEMORY region for output section | The region that `>` names doesn't exist, or there are regions but none is for this kind of section. Empty sections need none. |
| `NPKLD-SCR-016` | Error | PHDRS cannot be laid out | The headers in the script contradict the sections, for instance if they have no room in front of them. |
| `NPKLD-SCR-017` | Error | the output cannot do without a discarded section | `/DISCARD/` took a section of npkld's own to which code refers. |
| `NPKLD-SCR-018` | Warning | output section is not aligned as its contents need | The script gives an address that isn't aligned. Add `ALIGN`. |
| `NPKLD-SCR-019` | Error | the linker script has no such output section | `INSERT AFTER`, `INSERT BEFORE` or a file for `--section-ordering-file` names a section that neither the other scripts nor the [built-in one](LINKER-SCRIPTS.md#the-built-in-script) have. |
| `NPKLD-SCR-020` | Warning | a script among the inputs adds its sections behind all others, where -T would make it the layout | If the script is the whole layout, give it with `-T`. If it's right to [add to the usual one](LINKER-SCRIPTS.md#adding-to-the-usual-layout), say where with `INSERT`, or leave it like this. |
| `NPKLD-SCR-021` | Error | reference between output sections that NOCROSSREFS keeps apart | Also for `NOCROSSREFS_TO`, and for `NOCROSSREFS` in an [`OVERLAY`](LINKER-SCRIPTS.md#overlays). Such sections may never be in memory together. Move what both need to a section that always is. |
| `NPKLD-SCR-022` | Warning | a version script has a name twice, and only one of them counts | It's the one in the first version, and the one behind `global:` if both are in the same one. See [which line counts](OPTIONS.md#version-scripts). |
| `NPKLD-SCR-023` | Warning | output section moves up to be aligned | Only with `--warn-section-align`. What's in the section has to be aligned, and `.` isn't in front of it, so there is a gap. |

### Symbols

| Code | Severity | Text | What it means |
|---|---|---|---|
| `NPKLD-SYM-001` | Error | duplicate symbol definition | The note names the first definition. `--allow-multiple-definition` takes it. |
| `NPKLD-SYM-002` | Error | undefined symbol | Nothing defines it. The place says what needs it. `--warn-unresolved-symbols` makes this a warning. If the message calls the symbol local, only its own file could define it: with Clang, a name behind `.local` in assembly code may get by without. |
| `NPKLD-SYM-003` | Error | a program cannot take over a protected symbol of a shared library | The program would need a copy of an object, or a stub of a function, that the library wouldn't use. Compile the program with `-fPIC` or `-fPIE`. |
| `NPKLD-SYM-004` | Error | an object of a shared library would have to be copied, which -z nocopyreloc forbids | Compile the program with `-fPIC` or `-fPIE`. |
| `NPKLD-SYM-005` | Error | cannot copy an object of a shared library whose size is unknown | The library was made from assembly code without `.size`. |
| `NPKLD-SYM-006` | Error | thread-local symbol used by an ordinary relocation, or the other way round | One file declares a variable with `__thread` or `thread_local`, and the other without. |
| `NPKLD-SYM-007` | Warning | backward reference to earlier archive | `--warn-backrefs`: a linker that reads archives in order would not find this. |
| `NPKLD-SYM-008` | Error | symbol required by --require-defined is not defined | |
| `NPKLD-SYM-009` | Error | the version script has no such version | An object asks for it with `.symver`. |
| `NPKLD-SYM-010` | Error | undefined symbol of a shared library | A library among the inputs needs something that neither the program nor any other input has. `--allow-shlib-undefined` turns the check off. |
| `NPKLD-SYM-011` | Error | a version script names a symbol that isn't defined | `--no-undefined-version`. |
| `NPKLD-SYM-012` | Warning | an option names a symbol that isn't defined | `--keep-unique`, or a line in the file of `--symbol-ordering-file` or `--call-graph-ordering-file`. `--no-warn-symbol-ordering` turns it off for the files. |
| `NPKLD-SYM-013` | Warning | conflicting common symbol | `--warn-common` found two common definitions or a common and a strong definition. Check that the declarations agree. In C, put one definition in a source file and an `extern` declaration in the header. |
| `NPKLD-SYM-014` | Error | no provider for versioned import | An object requests a specific version such as `f@V2`. Use `readelf --dyn-syms --wide` to find a library exporting `f@V2` or `f@@V2` and include it in the link. A plain import could bind to an incompatible version. |

### Relocations

| Code | Severity | Text | What it means |
|---|---|---|---|
| `NPKLD-REL-001` | Error | refused relocation type | The type is unknown, or one that only the loader applies. |
| `NPKLD-REL-002` | Error | reserved relocation type | The ABI has no meaning for this number. |
| `NPKLD-REL-003` | Error | dynamic relocation in non-writable section (-z text) | Code or constants hold an address that is only known at run time. Compile with `-fPIC`, or `-fPIE` for a program. If that can't be done, [`-z notext`](OPTIONS.md#keywords-of--z) allows it. |
| `NPKLD-REL-004` | Error | relocation value out of range | The target is too far away. The details give the value and the range. More than 2 GiB of code and data need `-mcmodel=medium`. |
| `NPKLD-REL-005` | Error | relocation needs a value that only the loader knows | Compile with `-fPIC`, or `-fPIE` for a program, or link with `-no-pie`. |
| `NPKLD-REL-006` | Error | relocation offset out of section bounds | The object is damaged. |
| `NPKLD-REL-007` | Error | relocation references invalid symbol index | The object is damaged. |
| `NPKLD-REL-008` | Error | another relocation changes the instruction that loads an address | npkld was about to shorten the instruction. The object is damaged, or changes its own code on purpose; then link with `--no-relax`. |
| `NPKLD-REL-009` | Error | relocation refers to a symbol in a discarded section | A linker script put it into `/DISCARD/`, or it is in a group of which another file's copy was kept. |
| `NPKLD-REL-010` | Error | a function that checks its stack calls one that doesn't, and can't be made to ask for more | The caller was compiled with `-fsplit-stack`, or by Nitpick, and what it calls was not. The message says what is in the way: `__morestack_non_split` isn't defined, or the caller doesn't begin like the functions of GCC, Clang and Nitpick. |
| `NPKLD-REL-011` | Error | functions that check their stack and others can't be in one object | With `-r`, code compiled with `-fsplit-stack` is joined with code that wasn't. Nobody could tell them apart later. Join each kind on its own. |
| `NPKLD-REL-012` | Warning | the loader has to write to memory that is meant to be read-only (DT_TEXTREL) | `--warn-textrel`, once for each section, or `--warn-ifunc-textrel`. The details name the first place in the section. |

### Thread-local storage

| Code | Severity | Text | What it means |
|---|---|---|---|
| `NPKLD-TLS-002` | Error | malformed TLS instruction sequence | The instructions around the relocation aren't those of the ABI. Compilers never do this. |
| `NPKLD-TLS-003` | Error | a shared library cannot use the local-exec TLS model | Compile with `-fPIC`. |

### Layout

| Code | Severity | Text | What it means |
|---|---|---|---|
| `NPKLD-LAY-001` | Error | .ctors or .dtors is no list of addresses | GCC before 4.7 made these sections, and each has 8 bytes for every function. This one is damaged, or it's something else with that name. |
| `NPKLD-LAY-002` | Error | flat binary output exceeds 1 GiB limit | Sections are far apart. `AT` gives them load addresses that aren't. |
| `NPKLD-LAY-003` | Warning | entry symbol not found; the program starts at its first code | |
| `NPKLD-LAY-004` | Error | writable and executable at the same time | An object has such a section. If a linker script leads to it, this is a warning, which `--no-warn-rwx-segments` turns off and `--error-rwx-segments` makes an error. With `-N` it's neither. |
| `NPKLD-LAY-005` | Error | output is too big | Its addresses reach beyond 2^47, or it has more than 65,000 sections. |
| `NPKLD-LAY-020` | Warning | object asks for an executable stack, or has no .note.GNU-stack; the stack stays non-executable | Add `.section .note.GNU-stack,"",@progbits` to the assembly code. Only `-z execstack` makes the stack executable. `--error-execstack` makes this an error. |
| `NPKLD-LAY-021` | Warning | object doesn't have the properties that an option asks for | With `-z cet-report` these are IBT and SHSTK: compile it with `-fcf-protection`, or let assembly code say it. With `-z lam-report` they are LAM_U48 and LAM_U57, which only assembly code says so far. If the option says `error`, this is an error. |

### Unwind tables

| Code | Severity | Text | What it means |
|---|---|---|---|
| `NPKLD-EHF-001` | Error | damaged .eh_frame record | It's longer than its section, or a relocation changes its length or its format. |
| `NPKLD-EHF-002` | Error | invalid CIE pointer in .eh_frame FDE | The object is damaged. |
| `NPKLD-EHF-003` | Warning | unsupported .eh_frame CIE augmentation; copying section without .eh_frame_hdr | Exceptions still work, but finding the handler takes longer. |
| `NPKLD-EHF-004` | Warning | duplicate .eh_frame FDE for address; keeping first | Two records describe one function. |
| `NPKLD-EHF-005` | Error | .eh_frame_hdr offset overflows 32-bit signed range | A linker script put the table more than 2 GiB from the code. |
