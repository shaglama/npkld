# 01 — Objects, Shared Libraries, Archives, Scripts & Versions

## 1. ELF64 inputs (`src/input/elf_reader.npk`)

Every read goes through `BinCursor`, which checks an offset and a length against the slice and returns a `Result`. A table is read only after `offset + count * entsize` is known not to overflow and to lie inside the file.

### 1.1 Header and section numbers

- Accepted: `\x7fELF`, class 2, data 1, version 1 in both places, machine 62, type `ET_REL` or `ET_DYN`, `e_ehsize` 64, `e_shentsize` 64. Anything else is refused with the field's name.
- Three separate escapes, each with its own table:

| When | True value is in |
| :--- | :--- |
| there are 65,280 (`0xFF00`) sections or more: `e_shnum` is 0 | `shdr[0].sh_size` |
| the name table's index is 65,280 or more: `e_shstrndx` is `0xFFFF` | `shdr[0].sh_link` |
| a symbol's section index is 65,280 or more: `st_shndx` is `0xFFFF` | the same entry of the `SHT_SYMTAB_SHNDX` section whose `sh_link` is that symbol table |

  `SHT_SYMTAB_SHNDX` is a table beside the symbol table, one 32-bit number per symbol. Nothing in it is followed further, so it can't form a cycle. `0xFFFF` without such a table is an error, and so are `e_shnum` 0 with `sh_size` 0 while `e_shoff` isn't 0, a table of the wrong length, and an index past the last section.
- `st_shndx` of `SHN_ABS`, `SHN_COMMON` and `SHN_UNDEF` are what they say, and `0xFF02` is a common symbol of the medium code model. A common symbol can't be local, and has a name. Other reserved values are refused. The same numbers in an `SHT_SYMTAB_SHNDX` table mean real sections: number 65,521 isn't `SHN_ABS`, and 65,522 isn't `SHN_COMMON`.
- **Large data**, which the medium code model may put further away than 2 GiB, is a loaded section with the flag `SHF_X86_64_LARGE`, or one called `.ldata`, `.lrodata` or `.lbss`, with or without a period and more behind it: GCC forgets the flag for some, and other linkers join them by their names. Code and thread-local sections never count as large data.
- `SHT_NOBITS` sections have a size and no bytes; their `sh_offset` isn't checked.
- An object with no sections is refused. A shared library is read through its section headers; one without them (`sstrip`) is refused by name.
- Limits: an alignment is a power of two up to 256 MiB, and a NOBITS section or a common symbol has at most 2⁴⁷ bytes. Relocations are `SHT_RELA`, and one table belongs to one section. `SHT_REL` is refused, except for what Clang says about who calls whom (doc 03 §1.1). `SHT_CREL`, the compact form, is unpacked behind the files (`src/input/crel.npk`): it has to fill its section exactly, and to have addends.
- A section of an unknown type is refused if the type is one that all systems share, or one that belongs to programs and the section is loaded. Others are copied.
- An object that holds nothing but code for link-time optimization, which is LLVM's bitcode or has GCC's symbol `__gnu_lto_slim`, is refused as such (`NPKLD-ELF-011`), unless GCC compiles it (§1.9). One with ordinary code beside it is an ordinary object then.
- Libraries that an object names itself are inputs too (§1.8).
- `.sframe` tables are left out: they can't be joined by putting one behind the other, and `.eh_frame` says the same. So is `.note.gnu.build-id`, which identifies the input: a program would have two of them, and debuggers take the first.
- Symbol, string and relocation tables are about the object and never contents, whatever their flags say.
- Fixtures: 65,279, 65,280 and 65,281 sections; a name table at index 65,279 and 65,280; a symbol in section 65,280; each table missing or one entry short.

### 1.2 Groups

A group has a 32-bit flag word and section indices. Its signature is the symbol `sh_info` of the symbol table `sh_link`; if that's a section symbol, the section's name. With `GRP_COMDAT` the first group of a signature stays, and the members of later ones are dropped before their symbols are entered. "First" is the order of §2.3. A member listed in two groups, or the group itself, is an error. With `-r` the group that stays goes out as one (doc 03 §7).

A section with `SHF_LINK_ORDER` describes the one that its `sh_link` names. When that is dropped, here, for its `SHF_EXCLUDE`, or by a linker script's `/DISCARD/`, so is the description, and whatever describes it in turn: a table of functions must not list the copy that stays twice.

A symbol of a dropped section may still be referred to: by debug and unwind sections (doc 03 §5), and by name from anywhere, as the copy that stays has the same names. A reference to a local symbol of a dropped section from code or data is `NPKLD-REL-009`.

### 1.3 Mergeable sections

- Merged: `SHF_MERGE` with `SHF_STRINGS` and entry size 1, 2 or 4, and `SHF_MERGE` alone with entry size 1 to 64, when the size is a multiple of the entry size, the section isn't writable, executable or thread-local, and no relocation applies **to** it. Any other mergeable section is kept whole, as an ordinary one, and so is one whose last string has no end.
- Two pieces are the same when their bytes are the same. The hash finds candidates, and the comparison decides. Pieces are kept apart by output section, flags and entry size, and strings also by alignment; constants of several alignments share a pool with the greatest. Each piece is placed at the alignment of its pool.
- With `-O2`, a string that another one of its pool ends with has its place in that one, as "bc" in "abc" (`src/resolve/str_tails.npk`). It has to be aligned there as its pool asks.
- **Finding the piece a relocation means.** For a named symbol it's the piece that holds `st_value`, and the addend is added afterwards. For a section symbol it's the piece that holds `st_value + r_addend`, with the addend as it is. Assemblers only write a section symbol if nothing but the place in the section is in the addend, and otherwise name the string's own symbol. So this is right for addresses and for distances in data, and Clang's tables of distances to strings count on it.
- **Sections that stay whole.** A reference by the section symbol to outside the section fits no piece. If it's a distance in code, the addend is also less by the bytes from the field to the end of the instruction, and nothing says how many those are: 4 for a plain `disp32`, more with an immediate behind it. NASM writes such references. Clang does too if the rest of the addend comes out as 0, and then nothing has to be added back. The two can't be told apart. In both cases the section is kept as it is, as if it weren't mergeable. So it is if a named symbol stands at its end, where no piece is: such a label ends a table, and only makes sense behind what's in front of it.
- Fixture: `.rodata.str1.1` with three strings, a reference to the middle of the second by an address and by a distance in data, both against the section symbol.

### 1.4 Shared libraries

- `DT_SONAME` names the dependency. Without one it's the path as it was found through `-l`, reduced to its last part, and the path **as it was written** when the file was given directly.
- Symbols come from `.dynsym`, with versions as in §4. Hidden and internal ones aren't taken.
- `--as-needed` applies to the libraries after it until `--no-as-needed`; `--push-state` and `--pop-state` save and restore it, with `-Bstatic` and `--whole-archive`. Such a library is needed if a strong reference from a regular object, in a section that's kept, ends up bound to it. A weak reference alone doesn't make it needed. A library named twice is needed if either mention says so.
- `DT_NEEDED` follows the order of the command line, each name once. A library whose name is already in the link isn't read again, under whatever path it comes.
- In a static link a shared library is an error (`NPKLD-ELF-012`): behind `-static` or `-Bstatic`, and with a flat image or an object (`-r`) as the output.
- When the output is a program, every library that it needs is checked: each strong undefined symbol of it must be defined by an input or by another library of the link (`NPKLD-SYM-010`). That's left out for a library which itself needs one that isn't among the inputs. `--allow-shlib-undefined` and `--no-allow-shlib-undefined` decide otherwise.

### 1.5 Compressed sections

`SHF_COMPRESSED` with an `Elf64_Chdr` (type 1 is zlib, 2 is Zstandard), and the older `.zdebug_*`: `ZLIB`, the size as 8 bytes with the highest first, then a zlib stream. The section is unpacked when it's read and is an ordinary one from then on, with the size and alignment that the header names; `.zdebug_info` becomes `.debug_info`. A stream that ends early, has another size, or whose Adler-32 or XXH64 checksum doesn't fit is `NPKLD-ELF-007`. Debug sections that `-s` or `-S` drops aren't unpacked. How the output's are packed is in doc 03 §8.

### 1.6 Any file as data (`src/input/binary_file.npk`)

What `-b binary` precedes is an object with one section, `.data`, writable and aligned to 8, that holds the bytes of the file. It has the global symbols `_binary_PATH_start`, `_binary_PATH_end` and `_binary_PATH_size`, of which the last is absolute. PATH is the path as it was opened, with `_` for what is neither letter nor digit. They are `STT_OBJECT` without a size. All this is as `ld.lld` does it. No byte of the file is looked at, so archives and shared libraries are data too.

Such a file has no code, so it says nothing about stacks and processor features, and a missing note of it takes nothing away from the others (doc 03 §1, §7).

### 1.7 The names of another program (`src/input/names_file.npk`)

`--just-symbols=FILE`, and `-R FILE` if there is a file with this name, gives an object without sections. Its symbols are those of the file's `.symtab` that are defined, not thread-local, and global. An entry that is `STB_LOCAL` but hidden or internal counts too: `ld.lld` and `npkld` write global symbols of these kinds that way. Each is absolute, with the value, size, type and visibility that it has there. `foo@@V` is `foo`, and `foo@V` isn't taken.

The file has to be `ET_EXEC`, since only then the values are addresses (`NPKLD-ELF-002`), and have a `.symtab` (`NPKLD-ELF-008`).

Such a definition is weaker than any other in an object, a script or an option, in every order, and stronger than those of shared libraries. The first of several files counts. The names of doc 02 §1.6 are never taken from there, as `npkld` defines them itself. With `-r`, only the names that something refers to are written.

### 1.8 Libraries that objects ask for (`src/input/asked_libs.npk`)

A section of the type `SHT_LLVM_DEPENDENT_LIBRARIES` (`0x6FFF4C04`), which Clang calls `.deplibs`, has names with a zero byte behind each. They are looked up when all inputs of the command line and the archive members they need are there, each name once, in the order of the objects: first as `-lNAME` would do it, then as a file NAME in the directories of `-L` or here. A name that leads nowhere is `NPKLD-CLI-005`. `-Bstatic` and `--as-needed` hold as they do at the end of the command line. What is found this way can take members and ask for more libraries in turn.

A section that goes with a dropped group asks for nothing. With `-r` the names stay in the object, and with `--no-dependent-libraries` nobody looks at them.

### 1.9 GCC's own code (`src/input/gcc_code.npk`, `src/driver/lto.npk`)

Only with `-plugin-opt=…/lto-wrapper`. An object with a section `.gnu.lto_.symtab.ID` then counts for the names in it, whatever else it has. An entry is: the name with a zero byte behind it, that of its COMDAT group in the same way, one byte for the kind (0 defined, 1 weak, 2 undefined, 3 weak and undefined, 4 common), one for the visibility (0 default, 1 protected, 2 internal, 3 hidden), the size in 8 bytes, and the number of the symbol in 4. An entry that ends too early or has other numbers is `NPKLD-ELF-008`. An object that `ld -r` has made can have several such sections.

These names resolve like those of any object, with groups and archives. When all is settled, before anything is dropped, the file of `-fresolution=` is written, if there is one: the number of objects, and for each a line with its name and the number of its symbols, then for each symbol its number, the ID in hexadecimal, what became of it, and its name:

| Word | For a symbol that |
| :--- | :--- |
| `PREVAILING_DEF` | counts, and that ordinary code, an option or a script refers to, or a later link may (`-r`) |
| `PREVAILING_DEF_IRONLY` | counts, and only GCC's code refers to it |
| `PREVAILING_DEF_IRONLY_EXP` | the same, but the output exports it |
| `PREEMPTED_REG`, `PREEMPTED_IR` | is defined better elsewhere: by ordinary code, an option or a script, or in GCC's code |
| `RESOLVED_IR`, `RESOLVED_EXEC`, `RESOLVED_DYN` | is undefined here, but defined in GCC's code, elsewhere in the output, or in a library |
| `UNDEF` | is defined nowhere |

Of several definitions in one object the strongest counts: an ordinary one, the largest common one, a weak one.

Then `lto-wrapper` gets `-fresolution=FILE`, `-flinker-output=` with `exec`, `pie`, `dyn` or `rel`, or `nolto-rel` if ordinary objects are among the inputs of `-r`, and the names: `PATH`, or `ARCHIVE@0xOFFSET` for a member, where OFFSET is that of its contents. `-linker-output-known` leaves out the second. If the arguments have more than 100,000 bytes, they stand in `FILE.args`, which is removed afterwards. On its standard output `lto-wrapper` names the objects that it has made, one on each line. If its exit code isn't 0, that's `NPKLD-ELF-013`.

The link begins again with these objects behind the input that brought the first GCC's code. What was compiled has no names any more. If the link needs another member with GCC's code now, it's too late for it, and it counts as an ordinary object.

Without `lto-wrapper`, `-r` copies GCC's sections if all objects have some. If only a few do, they are left out, and an object that has nothing else is an error.

## 2. Archives (`src/input/archive.npk`)

### 2.1 Reading

- Members begin at even offsets, behind a 60-byte header that ends in `` `\n``. Sizes and offsets are decimal; anything else in the field is an error.
- `!<arch>\n` with `/` (32-bit, big-endian) or `/SYM64/` (64-bit) as the index, told apart by that member's **name**. A small archive may have a 64-bit index.
- `//` holds long names, ended by `/\n`; `/123` points into it. BSD's `#1/len` puts the name before the data, inside the member's size; a BSD index `__.SYMDEF` or `__.SYMDEF SORTED` is refused with advice to run `ranlib`.
- Thin archives (`!<thin>\n`): index and name table are inside, members are paths, relative to the archive's directory or whole ones. A member that isn't there is an input that can't be read (`NPKLD-CLI-004`). `/12:78` is a member of another archive: its path is at 12 in the table of names, and the member's header at 78 in that archive.
- An archive with objects and no index is an error, not an empty archive. With `--whole-archive` it doesn't matter, as nobody asks the index.
- An archive that's named again isn't read again. What it can give has been a candidate since the first time.

### 2.2 Taking members

Every archive's index is read when the archive is met, and its names become *candidates* (doc 02 §1). A member is taken when a strong undefined reference meets a candidate, whichever came first. So a library may stand before its user, `--start-group` changes nothing, and `ld.lld` behaves the same: in all six orders of an object with a weak reference, one with a strong reference and an archive that has the symbol, `ld.lld` takes the member.

- A name in several archives, or several members: the first in the order of the command line, then in the order of the index. `NPKLD-ARC-010`, a warning that's off by default, names the others.
- A member is taken once, however many of its names are wanted.
- `--whole-archive` takes all members at that place.
- `-u name` and `--undefined=name` count as strong references. `--require-defined=name` also asks that it's defined.
- A strong reference of a shared library takes a member too, if it asks for no version: the program then has to give the library what it lacks.
- An entry `foo@@V` of the index offers what a plain `foo` refers to.
- The symbols in the expressions of a script and of `--defsym` count like `-u`, those of a `PROVIDE` only if it counts itself. `DEFINED(name)` just asks.
- The entry symbol is asked for when all inputs have been read, since a script among them may name another one.
- An object between `--start-lib` and `--end-lib` is an archive with one member and no name. Its index is its symbol table: what is neither local nor undefined there. Nothing else of it is read, or checked, before it's taken. `--whole-archive` and `--exclude-libs` don't concern it, as with `ld.lld`.

This differs from GNU `ld`, where order matters. `--warn-backrefs` says where the result would: where a member is wanted by something behind the last mention of its archive. If that something is from the same archive, the same `--start-group` or the same `--start-lib`, GNU `ld` would find the member along with it.

### 2.3 Order

The order of files is the order of the command line, with each script's files in the place of the script (§3.3) and each taken member after everything taken before it. It's the only order that decides "first".

## 3. Scripts (`src/input/linker_script.npk`, `src/input/layout_script.npk`)

A file that's neither ELF nor an archive is read as a script; if its first word isn't a known command, the message says that the file is neither. The language is the same everywhere, and [`docs/LINKER-SCRIPTS.md`](../../docs/LINKER-SCRIPTS.md) describes it. What follows is where it comes from, and what decides when that page doesn't.

### 3.1 Among the inputs

`GROUP` and `INPUT` name files that are read in the place of the script (§3.3). Scripts may name scripts to a depth of 16, which is `npkld`'s own limit; a script that names itself is reported as that. Any other statement counts as if it stood in a `-T` script, with these exceptions: `SECTIONS` only adds to the layout (§3.2), `TARGET` says nothing about the output, and `STARTUP` is refused.

Two real ones from Ubuntu 24.04 are fixtures:

```
OUTPUT_FORMAT(elf64-x86-64)
GROUP ( /lib/x86_64-linux-gnu/libc.so.6 /usr/lib/x86_64-linux-gnu/libc_nonshared.a  AS_NEEDED ( /lib64/ld-linux-x86-64.so.2 ) )
```
```
GROUP ( /lib/x86_64-linux-gnu/libm.so.6  AS_NEEDED ( /lib/x86_64-linux-gnu/libmvec.so.1 ) )
```

`libm.a` and `libgcc_s.so` are scripts there too.

### 3.2 With `-T`

**Several scripts** are one, in the order of the command line. A `--defsym` that only a script can express, or whose symbol a script assigns outside of `PROVIDE`, is an assignment at its place among the `-T` files, so the last one counts. What `npkld` doesn't know is refused by name (`NPKLD-SCR-003`), and so is `PHDRS` without `SECTIONS`.

**Order of the statements** (`src/input/script_order.npk`). A layout consists of the statements of the scripts that have `SECTIONS`. Two things only add to one: statements that `INSERT` moves, which are all since the last `INSERT` or the start of the script, and the `SECTIONS` of a script among the inputs, which come last and lead to `NPKLD-SCR-020`. If nothing else is there, they add to the built-in script (§3.5).

- `BEFORE` is the place in front of the section's own description. `AFTER` is behind the symbols that are assigned after it, but in front of an assignment to `.`. If no section follows at all, it's the end.
- The `INSERT`s are carried out in their order, so a later one can name a section that an earlier one moved. One that names no section is `NPKLD-SCR-019`.
- Patterns are tried in the order in which the scripts were read, not in the one in which the sections stand. So those of `INSERT` come before the built-in ones.
- Orphans look for a place among the sections of the layout itself, not among those that were added.
- With `-r` all of this is ignored.

**`--section-ordering-file`** is read before all scripts, as the inside of a `SECTIONS`. When the order of the statements is known, what it has for an output section goes to the front of the statements of that section. Its patterns so come before the others of the same output section, but behind those of output sections further up: patterns are sorted by the place of their output section.

**Rounds.** The statements are gone through from top to bottom, again and again until no address, no size and no symbol changes: at most 16 times, or it's `NPKLD-SCR-013`. One more round then reports what's wrong, and notes the data and the gaps that go into the file.

**The location counter.**

- In an output section `.` counts from its start, so a plain number does too: `. = 0x40` goes to the 65th byte.
- It can't go backwards (`NPKLD-SCR-007`): never in a section, and outside only behind a section that stood in a region. The address of a section's own description may be anywhere.
- A given address isn't aligned, but warned about if it doesn't suit the contents (`NPKLD-SCR-018`). `ALIGN(n)` is applied to it.
- `.tbss` takes no addresses from what follows. A section that isn't loaded is at 0.

**Which sections there are.** One without input sections exists if it holds data or moves `.`, and has flags with which it can share a load with the one before. One that only assigns symbols isn't in the output, and the symbols get their values all the same.

**Regions.** A region is full up to the end of the last section that was put into it, whatever address that asked for. `AT>` fills its region only with sections that have contents. The load address is the one of `AT(…)`, or the next free place of `AT>`. Otherwise it's as far from the address as for the section before, if that one is in the same region and has no `AT>`, and doesn't have a higher address; else the address itself. An output section without a region is `NPKLD-SCR-015` only if something in it takes room.

**Overlays.** `OVERLAY` is short for sections with one address and load addresses in a row, each followed by `PROVIDE` for `__load_start_NAME` and `__load_stop_NAME`. The first section that's in the output finds the start as any other section does, alignment included. The others begin there too, with `NPKLD-SCR-018` if that isn't aligned for them, and are loaded where the one before ends, also if that has no contents. Behind the last one, `.` is the end of the longest. One without input sections is empty, and its symbols are both the place where it would be loaded. The sections stay together: what goes in front of one of them or behind it, orphans and `INSERT` included, goes in front of all or behind all.

**`NOCROSSREFS`** (`src/layout/cross_refs.npk`). Once all sections have their places, every relocation in a listed output section is looked at, also with `-r`. If its symbol is in another section of the list, or in the first one for `NOCROSSREFS_TO`, that's `NPKLD-SCR-021`, no matter whether it's a local symbol, one of the script, or used through the GOT. Unwind records don't count. Names that no output section has are ignored.

**Sorting.** The patterns in one pair of brackets make one block for each way of sorting, in the order in which these first occur, and a last one for all patterns that don't sort. So `.init_array.*` and `.ctors.*` in GNU `ld`'s script are sorted by their numbers as one. With `SORT_BY_INIT_PRIORITY`, names without a number come behind those with one, and equal numbers are sorted by name. `REVERSE` turns the comparison around, not the result: what's equal keeps the order of the inputs. With a sorted file, the whole statement is one block, first by the path of the file or archive, then by the name of the member, and only then as above; what `npkld` makes itself has no file and comes first. `--sort-section` counts as the `SORT` of every pattern that has none, and as the inner one where there's only `SORT_BY_NAME` or `SORT_BY_ALIGNMENT`.

**Orphans** are sections that no pattern takes. One joins the output section that has its name. The others get one of their own behind the last one of their kind:

| Kind | Behind the last with | or else |
| :--- | :--- | :--- |
| constants | constants | code, then anything loaded |
| code | code | constants, then anything loaded |
| `.tdata` | `.tdata`; in front of the first `.tbss` | data, then anything with contents |
| `.tbss` | `.tbss` | `.tdata`, data, then anything with contents |
| data | data | anything with contents |
| `.bss` | `.bss` | anything loaded |
| large data | anything loaded | |
| not loaded | | at the end |

"Anything" is never large data here, which nothing else may stand behind. Assignments to symbols directly behind that section stay with it. Several orphans at one place have the order of the standard layout. `--orphan-handling=place|warn|error|discard` decides whether that's right.

**Values.** 64 bits; `/` and `%` have signs, as in GNU `ld`. A symbol assigned in an output section belongs to it, and one assigned outside through `.` to the section before. A plain number stays one, also in a PIE, where a PC-relative reference to it is then allowed. An assignment replaces the definition of an object.

**Loads.** The sections are taken by address: with regions of memory, a script can come back to a page where it left off. A section begins a new load if its distance to its load address is another, or if it overlaps the one before (`--no-check-sections`). If it isn't on the page where the last one ended, it also does if it has other rights, if it has contents and the last one had none, or if a whole page between them would be unused. What shares a page shares a load, and if that makes it writable and executable, `NPKLD-LAY-004` warns. With `-N` every load has all rights, so they divide nothing. The headers of the file are part of the first one if they fit in front of it in its page. `PT_GNU_RELRO` covers what `DATA_SEGMENT_ALIGN` and `DATA_SEGMENT_RELRO_END` enclose, and otherwise there is none.

**`PHDRS`** gives just the headers that it lists. It's an error (`NPKLD-SCR-016`) if a section names one that isn't there, if a section is in two loads, if the addresses of others are between those of a load, or if there's no room for the headers of the file that it asks for. If the sections with contents of one `PT_LOAD` aren't all equally far from their load addresses, the load goes by these: it begins with the lowest one, the sections have the same distances in the file, and the load addresses of others mustn't be between them. A section without contents counts if it's as far from its load address as the one before.

**Checks.** Two sections with one address or load address are `NPKLD-SCR-014`, unless `--no-check-sections` is given or an `OVERLAY` gives them that address. A region that's too small is `NPKLD-SCR-008`, with the number of bytes. `/DISCARD/` may drop the loader's tables, but not what code needs, such as the GOT (`NPKLD-SCR-017`).

**What else is different with `SECTIONS`:** `.ctors` and `.dtors` stay as they are unless they go to `.init_array` or `.fini_array` (doc 03 §1), there's no warning about the stack unless the script is the built-in one for `INSERT`, and `.eh_frame_hdr` needs an `.eh_frame`. Doc 02 §2.3 says when loads from the GOT are shortened.

**`--default-script`** names a script that's read behind those of `-T`, if there are none, or if they have `INSERT` but no `SECTIONS` without one. It's a `-T` like the others then.

### 3.3 The files that scripts name (`src/input/script_inputs.npk`)

**Where they stand.** Those of a `-T` script are inputs at its place on the command line, with the state that `--as-needed`, `--whole-archive`, `-Bstatic` and `-b` have there. The file of `STARTUP` comes before all inputs. All `-T` scripts are read before the first input, and only then the names are looked up, so that a `SEARCH_DIR` may stand behind the `INPUT` that needs it.

**Where they are found.** A path that begins with `/` is tried under `--sysroot` first if the script itself is under it, then as it stands. A relative one is tried in these places: for `INPUT`, `GROUP` and `STARTUP` beside the script, from the current directory, in the `-L` directories; for `INCLUDE`, `-T` and patterns from the current directory, in the `-L` directories, beside the script. `-lname` and `-l:file` go through the search path as on the command line.

**Files in patterns.** A name in front of the brackets that has neither wildcards nor a colon is an input if there's a file with it, unless another input is called so already: by its path, by the name in `INPUT`, or as a member. In a `-T` script it stands among the files of `INPUT` as the statements do; in a script among the inputs it comes behind all inputs. If there's neither a file nor an input, that's `NPKLD-CLI-004`. A file that is an input already under another path gets this name too, and isn't read twice. Names in `EXCLUDE_FILE` are never inputs.

**What a pattern is compared with:**

| Pattern | Fits |
| :--- | :--- |
| without a colon | the name of a member, or the path of any other file |
| the same, without wildcards | also the file or the archive, with all its members, that has this path or is called so in a script |
| the same, in `EXCLUDE_FILE` | also members whose archive has a path that fits |
| `archive:member` | members, by both names; nothing behind the colon is any member |
| `:file` | files that aren't members, by their path |

**`TARGET`** is a `-b` at this place: it counts for the next files of the script and for what follows on the command line up to the next `-b`, later scripts included. What only a pattern names is never data. The output's format is what `--oformat` says, else the last `OUTPUT_FORMAT`, else the last `TARGET` of a `-T` script, else ELF.

### 3.4 Flat output

`--oformat=binary` writes the bytes of the allocated sections that have contents, by load address (LMA). The first byte is the lowest such address. Gaps are zeros. NOBITS sections at the end are left out, and one with contents after it is zeros. An image over 1 GiB is refused, since a wrong LMA is the usual cause. It works without a script too, with the standard layout.

### 3.5 Options that place sections

`-Ttext`, `-Tdata`, `-Tbss` and `--section-start=NAME=ADDRESS` give an output section an address. If a script asks for it with `SEGMENT_START`, it gets it there; otherwise the section's description gets it. Without a script that has `SECTIONS` there is a built-in one (`src/input/default_script.npk`), which `INSERT` uses too. It has the order of GNU `ld`'s, as the standard layout has the constants in front of the code. Large data comes last: `.lbss` behind `.bss`, then `.lrodata` and `.ldata` on pages of their own. With `-n` and `-N` nothing is aligned to pages. In a pattern, `COMMON` takes ordinary common symbols and `LARGE_COMMON` the others. A section that nothing describes becomes an orphan with this address, at the end.

For the headers of the file, the built-in script leaves room in front of the lowest section. If there's none, they get a page of their own below, but not below 0x10000, where Linux maps nothing. Then they go in front of the first load that has room.

## 4. Versions

A symbol of a shared library is known by name **and** version.

- `.gnu.version` has one 16-bit number per dynamic symbol. 0 is local, 1 is global without a version. In any other, bit 15 means "not the default" and the rest is an index into `.gnu.version_d` (definitions) or `.gnu.version_r` (needs). Index 1 of the definitions isn't a version but the library itself, by its soname, or by the name of its file without directories.
- `foo@@V2` is the default, and what a plain `foo` binds to. `foo@V1` can only be reached by an object that names it (`.symver`).
- For each version that's used, the output gets a `Verneed` for the library with a `Vernaux`: hash, a new index, and the name. Indices are given out anew, from 2, after the output's own definitions. A weak reference sets `VER_FLG_WEAK` if every use is weak.
- A table that's too short, or whose entries point outside of it, is `NPKLD-ELF-010`.
- **Version scripts**: `{ global: …; local: …; };` and `NAME { … } PARENT;`, names with `*`, `?`, `[…]` and a backslash that takes the meaning from what follows, names in quotes, which stand for themselves, and the blocks `extern "C"` and `extern "C++"`, also in one another. The names in the latter are compared with what a symbol stands for in C++, with or without a blank in `> >`, or with the symbol if it isn't one of C++. `local:` takes a symbol out of `.dynsym`. It doesn't change its ELF visibility, though a symbol that isn't exported can't be replaced either. A named node becomes a definition with its parent. `VERSION { … }` in a linker script has the same in its braces, and is one more file.
- **Which rule counts** for a symbol: that of the first version with just its name; without one that of the last version with a pattern for it behind `global:`, then of the last with one behind `local:`, then of the last with `*`. If one version has the name or `*` in both places, `global:` does. GNU `ld` has the same order. A name that occurs twice and means something else each time is a warning (`NPKLD-SCR-022`).
- **What symbols stand for in C++** is in the *Itanium C++ ABI*, §5.1. `npkld` writes it as `c++filt` does, with a blank in `> >`. A symbol that isn't built by those rules stands for itself, and so does one that is nested more than 240 deep or would give more than 64 KiB of text. **Symbols of Rust** that begin with `_R` are described in its RFC 2603 and in the rustc book. Its older ones are built like those of C++, with a hash as the last part, which isn't shown.
- Errors in a script (`NPKLD-SCR-011`): a parent that hasn't been declared, a version declared twice, and a block without a name in a file with others. With `--no-undefined-version`, a name that nothing defines is one too (`NPKLD-SYM-011`); patterns may match nothing.
- A symbol that an object names `foo@@V` or `foo@V` with `.symver` has that version, whatever other blocks say about `foo`. The script must have it (`NPKLD-SYM-009`). If `foo` matches the `local:` part of the block of `V` and nothing in its `global:` part, it isn't exported. GNU `ld` goes by the same rule. So does `ld.lld` for `foo@V`; it hides `foo@@V` if any block names `foo` behind `local:`, but not for a pattern there.
- `--version-script`, `--dynamic-list` and `--export-dynamic-symbol-list` may be given several times, and all of them count. A dynamic list is `{ name; pattern; };`. In a program it adds exports; a shared library binds everything to itself that the list doesn't name.
- Fixture: a library made with `foo@V1` and `foo@@V2` and a name kept local. A program binds plain `foo` and gets 2; one that asks for `foo@V1` gets 1; the local name isn't found. `readelf -V` is compared with the hand-written table.
