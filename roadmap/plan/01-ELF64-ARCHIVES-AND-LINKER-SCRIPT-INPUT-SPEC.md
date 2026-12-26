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
- `st_shndx` of `SHN_ABS`, `SHN_COMMON` and `SHN_UNDEF` are what they say. Other reserved values are refused.
- `SHT_NOBITS` sections have a size and no bytes; their `sh_offset` isn't checked.
- An object with no sections is refused. A shared library is read through its section headers; one without them (`sstrip`) is refused by name.
- Fixtures: 65,279, 65,280 and 65,281 sections; a name table at index 65,279 and 65,280; a symbol in section 65,280; each table missing or one entry short.

### 1.2 Groups

A group has a 32-bit flag word and section indices. Its signature is the symbol `sh_info` of the symbol table `sh_link`; if that's a section symbol, the section's name. With `GRP_COMDAT` the first group of a signature stays, and the members of later ones are dropped before their symbols are entered. "First" is the order of §2.3. A member listed in two groups, or the group itself, is an error.

A local symbol of a dropped section may still be referred to, by debug and unwind sections (doc 03 §5) and by nothing else.

### 1.3 Mergeable sections

- Merged: `SHF_MERGE` with `SHF_STRINGS` and entry size 1, 2 or 4, and `SHF_MERGE` alone with entry size 1 to 64, when the size is a multiple of the entry size, the section isn't writable and no relocation applies **to** it. Any other mergeable section is kept whole, as an ordinary one.
- Two pieces are the same when their bytes are the same. The hash finds candidates, and the comparison decides. Pieces are kept apart by output section, flags, entry size and alignment, and each is placed at its section's alignment if that's greater than the entry size.
- No tail merging ("abc" and "bc"): a possible later step.
- **Finding the piece a relocation means.** For a named symbol it's the piece that holds `st_value`, and the addend is added afterwards. For a section symbol the target is `st_value + r_addend + bias`, where the bias is 0 for absolute relocations. For PC-relative ones it's the number of bytes from the relocated field to the end of the instruction, which the relocation doesn't say: 4 for a plain `disp32`, more with an immediate behind it. Assemblers avoid this case by naming a local symbol, so `npkld` accepts a PC-relative relocation against a mergeable section's symbol only when `st_value + r_addend + 4` lies in the section, uses that as the target, and keeps the difference between it and the piece's start. When it's outside, the whole input section is kept unmerged instead.
- Fixture: `.rodata.str1.1` with three strings, a reference to the middle of the second by an absolute and by a PC-relative relocation, both against the section symbol.

### 1.4 Shared libraries

- `DT_SONAME` names the dependency. Without one it's the path as it was found through `-l`, reduced to its last part, and the path **as it was written** when the file was given directly.
- Symbols come from `.dynsym`, with versions as in §4. Hidden and internal ones aren't taken.
- `--as-needed` applies to the libraries after it until `--no-as-needed`; `--push-state` and `--pop-state` save and restore it, with `-Bstatic` and `--whole-archive`. Such a library is needed if a strong reference from a regular object, in a section that's kept, ends up bound to it. A weak reference alone doesn't make it needed. A library named twice is needed if either mention says so.
- `DT_NEEDED` follows the order of the command line, each name once.

## 2. Archives (`src/input/archive.npk`)

### 2.1 Reading

- Members begin at even offsets, behind a 60-byte header that ends in `` `\n``. Sizes and offsets are decimal; anything else in the field is an error.
- `!<arch>\n` with `/` (32-bit, big-endian) or `/SYM64/` (64-bit) as the index, told apart by that member's **name**. A small archive may have a 64-bit index.
- `//` holds long names, ended by `/\n`; `/123` points into it. BSD's `#1/len` puts the name before the data, inside the member's size; a BSD index `__.SYMDEF` or `__.SYMDEF SORTED` is refused with advice to run `ranlib`.
- Thin archives (`!<thin>\n`): index and name table are inside, members are paths relative to the archive's directory, opened with `nfs.open_beneath`. A name that leaves the directory is refused.
- An archive with objects and no index is an error, not an empty archive.

### 2.2 Taking members

Every archive's index is read when the archive is met, and its names become *candidates* (doc 02 §1). A member is taken when a strong undefined reference meets a candidate, whichever came first. So a library may stand before its user, `--start-group` changes nothing, and `ld.lld` behaves the same: in all six orders of an object with a weak reference, one with a strong reference and an archive that has the symbol, `ld.lld` takes the member.

- A name in several archives, or several members: the first in the order of the command line, then in the order of the index. `NPKLD-ARC-010`, a warning that's off by default, names the others.
- A member is taken once, however many of its names are wanted.
- `--whole-archive` takes all members at that place.
- `-u name` and `--undefined=name` count as strong references. `--require-defined=name` also asks that it's defined.

This differs from GNU `ld`, where order matters. `--warn-backrefs` says where the result would.

### 2.3 Order

The order of files is the order of the command line, with each script's files in the place of the script and each taken member after everything taken before it. It's the only order that decides "first".

## 3. Scripts (`src/input/linker_script.npk`)

A file that's neither ELF nor an archive is read as a script; if its first word isn't a known command, the message says that the file is neither.

### 3.1 As a library

`/* */` comments, `OUTPUT_FORMAT(elf64-x86-64)` (anything else is refused), `GROUP`, `INPUT`, `AS_NEEDED`, `SEARCH_DIR`, `-lname`, quoted names. A path that begins with `/` is tried under `--sysroot` first if the script itself is under it, then as it stands. A relative one is looked for beside the script, then in the search path. Scripts may name scripts to a depth of 16, which is `npkld`'s own limit; a script that names itself is reported as that.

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

A stated subset, for flat images and small kernels:

- `ENTRY(sym)`, `MEMORY { name (attrs) : ORIGIN = n, LENGTH = n }`, `PROVIDE(sym = expr);`, `PROVIDE_HIDDEN`, `sym = expr;`, `ASSERT(expr, "text")`.
- `SECTIONS` with `. = expr;`, `. += expr;` and output sections `name [addr] [(NOLOAD)] : [AT(expr)] [ALIGN(n)] { … } [>region] [AT>region] [=fill]`. Inside: `*(pattern …)`, `file(pattern …)`, `KEEP(…)`, `SORT_BY_NAME`, `SORT_BY_INIT_PRIORITY`, `BYTE SHORT LONG QUAD`, assignments. `/DISCARD/`.
- Expressions: numbers with `K` and `M`, symbols, `.`, `+ - * / % & | ^ ~ << >>`, comparisons, `&& ||`, `?:`, brackets, `ALIGN(n)`, `ALIGN(x, n)`, `ADDR`, `LOADADDR`, `SIZEOF`, `ORIGIN`, `LENGTH`, `MAX`, `MIN`, `DEFINED`.
- `PHDRS`, `OVERLAY`, `INCLUDE`, `VERSION` and every other command are refused by name.
- A section that no pattern takes is an **orphan**: it's put after the last output section with the same flags, or at the end, with a warning (`--orphan-handling=place|warn|error|discard`).
- Moving `.` backwards is an error, and so is a full region.

### 3.3 Flat output

`--oformat=binary` writes the bytes of the allocated sections that have contents, by load address (LMA). The first byte is the lowest such address. Gaps are zeros. NOBITS sections at the end are left out, and one with contents after it is zeros. An image over 1 GiB is refused, since a wrong LMA is the usual cause.

## 4. Versions

A symbol of a shared library is known by name **and** version.

- `.gnu.version` has one 16-bit number per dynamic symbol. 0 is local, 1 is global without a version. In any other, bit 15 means "not the default" and the rest is an index into `.gnu.version_d` (definitions) or `.gnu.version_r` (needs). Index 1 of the definitions is the library's own name and isn't a version.
- `foo@@V2` is the default, and what a plain `foo` binds to. `foo@V1` can only be reached by an object that names it (`.symver`).
- For each version that's used, the output gets a `Verneed` for the library with a `Vernaux`: hash, a new index, and the name. Indices are given out anew, from 2, after the output's own definitions. A weak reference sets `VER_FLG_WEAK` if every use is weak.
- **Version scripts**: `{ global: …; local: …; };` and `NAME { … } PARENT;`, names with `*`, `?` and `[…]`, and `extern "C++"` refused. An exact name wins over a pattern, a later pattern over an earlier one, and `*` loses to all. `local:` takes a symbol out of `.dynsym`. It doesn't change its ELF visibility, though a symbol that isn't exported can't be replaced either. A named node becomes a definition with its parent.
- Fixture: a library made with `foo@V1` and `foo@@V2` and a name kept local. A program binds plain `foo` and gets 2; one that asks for `foo@V1` gets 1; the local name isn't found. `readelf -V` is compared with the hand-written table.
