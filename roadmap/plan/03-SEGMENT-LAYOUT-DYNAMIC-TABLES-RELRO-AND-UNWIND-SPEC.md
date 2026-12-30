# 03 — Layout, Dynamic Tables, Unwind Tables & Output

## 1. The standard layout (`src/layout/sec_group.npk`, `src/layout/segments.npk`)

This is the layout when no linker script has `SECTIONS`. Doc 01 §3 has the other one.

### Output sections

- Input sections of one name are joined, in the order of the files. Names that a compiler numbers or takes from a function belong to a family, which has the name up to the period: `.text`, `.rodata`, `.data`, `.bss`, `.data.rel.ro`, `.bss.rel.ro`, `.tdata`, `.tbss`, `.preinit_array`, `.init_array`, `.fini_array`, `.gcc_except_table`, and `.ltext`, `.lrodata`, `.ldata`, `.lbss` of the larger code models. `.gnu.linkonce.*` goes where its letters say. Common symbols go to `.bss`, or to `.lbss` if they are large.
- One name can make several output sections: loaded and other sections stay apart, and so do thread-local and other ones, and large and other data.
- An output section has every flag that one of its inputs has. Its type and its entry size are those of the inputs if they all agree, and otherwise `SHT_PROGBITS` and 0.
- **What isn't loaded** goes out too: debug information, `.comment`, and all that isn't about linking. Left out are symbol, string, relocation and group tables, sections with `SHF_EXCLUDE` (even if they're loaded), Clang's notes to the linker (`SHT_LLVM_*`), `.note.GNU-*`, `.gnu.warning.*` and `.gnu.lto_*`. `-s` and `-S` also leave out `.debug*`, `.zdebug*`, `.gnu.debuglto_*`, `.gnu.linkonce.wi.*`, `.stab*`, `.line` and `.gdb_index`. A flat image has none of these sections.
- **Order of constructors.** `.init_array.N` and `.init_array`: numbered ones first, by number, then those without a number (which count as 65536), and in the order of the files among equals. `.fini_array` likewise; the C library runs it backwards.
- **Order of code.** `.text` is grouped by what compilers say about it, in the order of GNU `ld`'s script: `.text.unlikely`, `.text.split`, `.text.exit`, `.text.startup`, `.text.hot`, `.text.sorted` and all the rest, each with the names that go on after a period. `.text.sorted.*` is sorted by name, as the numbers in it come from a profile. In the other groups, the inputs keep their order. With `-z keep-text-section-prefix` the first five and `.text.unknown` are output sections of their own, which stand in this order in front of `.text`.
- **`--sort-section`** sorts the members of the output sections that are named after a family (`.text` and the like in the list above), by name or with the greatest alignment first. The groups of the code and the numbers of the constructors count more. `.gcc_except_table` and all others keep the order of the inputs, because they may be tables.
- **An order that options ask for** (`src/layout/section_order.npk`). It's found before anything is grouped, and kept as a number for each input section. Sections with a number stand first in their output section, and with a linker script first among what one statement takes. That comes last of all sorting, so it counts more than the groups of the code and `SORT`.
  - `--symbol-ordering-file`: the number of a section is the line of the first name in the file that it defines.
  - **Calls** (`src/layout/call_order.npk`). Pairs of functions with a number come from `--call-graph-ordering-file`, or else from the `SHT_LLVM_CALL_GRAPH_PROFILE` sections of the objects: 8 bytes for each pair, whose names are two relocations. Only pairs in one output section matter. The method is C3 (G. Ottoni and B. Maher, CGO 2017): each function is a cluster at first. From the one that's called most to the one that's called least, the cluster of each goes behind that of the function that calls it most, unless both together have more than 2 MiB, the size of a large page. The clusters are then sorted by how often their functions are called for each byte.
  - `--shuffle-sections`: the input sections that a pattern takes change places with each other, before all else. SplitMix64 makes the numbers from the seed.
  - Never moved are arrays of constructors (except by `--shuffle-sections`), the pieces of `.init`, `.fini`, `.ctors`, `.dtors`, `.jcr` and `.tm_clone_table`, whose first and last ones come from the compiler's own objects, merged pieces, unwind records, and descriptions.
- **Older lists** (`src/layout/old_arrays.npk`). `.ctors` was run from its end and `.dtors` from its start, so each is turned around, word by word and with its relocations, and is an `.init_array` or a `.fini_array` from then on. `.ctors.N` becomes number 65535 − N. The `-1` and the `0` with which GCC's `crtbegin.o` and `crtend.o` enclosed the lists stay in a `.ctors` of their own. With a script, only what it puts into `.init_array` or `.fini_array` is turned around, and with `-r` nothing is. Contents that aren't 8 bytes for each entry are `NPKLD-LAY-001`.
- **Descriptions.** A section with `SHF_LINK_ORDER` describes the one that its `sh_link` names, for instance the places in a function that can be patched. In their output section, such sections have the order in which those that they describe stand in the output, and the ones that name none come last. With a linker script, that's so among the sections that one pattern takes. The output section keeps the flag if all its inputs have it, and names the output section that its first member describes.
- Between two inputs, code is filled with `INT3`, but `.init` and `.fini` with NOPs, because control runs through them. Data is filled with zeros.

### Loads

The page size is 0x1000. `-z max-page-size` may raise it, or lower it for images that nobody maps page by page. For every `PT_LOAD`, `p_offset ≡ p_vaddr` modulo `p_align`.

| | Flags | Contents, in order |
| :--- | :---: | :--- |
| LOAD 0 | R | ELF header, program headers, `.interp`, `.note.gnu.property`, `.note.gnu.build-id`, other notes, `.gnu.hash`, `.hash`, `.dynsym`, `.dynstr`, `.gnu.version`, `.gnu.version_d`, `.gnu.version_r`, `.rela.dyn`, `.relr.dyn`, `.rela.plt`, `.rela.iplt`, `.rodata`, other constants, `.gcc_except_table`, `.eh_frame_hdr`, `.eh_frame` |
| LOAD 1 | R X | `.init`, `.plt`, `.plt.got`, `.plt.sec`, `.iplt`, `.text`, other code, `.fini`, `.ltext` |
| LOAD 2 | R W, read-only after start | `.tdata`, `.tbss`, `.preinit_array`, `.init_array`, `.fini_array`, `.data.rel.ro`, `.dynamic`, `.got`, with `-z now` also `.got.plt`, then `.bss.rel.ro` and padding |
| LOAD 3 | R W | with `-z lazy` `.got.plt`, then `.data`, other data, `.tm_clone_table`, `.bss`, other zeroed sections |
| LOAD 4 | R | `.lrodata` and other large constants |
| LOAD 5 | R W | `.ldata` and others, `.lbss` |

Sections that share a place stand in the order in which they first come up in the inputs. The last two loads are for large data (doc 01 §1.1), which stands behind all that code expects to be near.

**LOAD 2 and 3 can't be one.** LOAD 2 ends with NOBITS sections (`.bss.rel.ro`, padding), and LOAD 3 has file contents again. In one segment the hole would have to be written as zeros. Zeroed sections stand at the end of their load for the same reason. One that has contents behind it all the same, such as a zeroed section in LOAD 0, takes room in the file. A load without any bytes is left out, and its sections count as part of the one before.

- **Rounding.** Each load begins at the next address that's on a new page and has the same place in its page as the file offset has. So the file has no padding between loads, and a page of the file may be mapped twice, once for each side. `-z separate-code` begins a new page of the file wherever code and other loads meet, and `-z separate-loadable-segments` for every load. With `-n` (`--nmagic`) loads aren't aligned to pages at all, and nothing is protected after the start. With `-N` (`--omagic`) LOAD 0 to 3 are one as well, and LOAD 4 and 5 another one, both with all rights.
- **No page is both writable and executable.** That's about addresses. An output section that would have to be both, because one input asks for it or two inputs of one name ask for one each, is an error (`NPKLD-LAY-004`). Only `-N` allows it.
- **RELRO.** `PT_GNU_RELRO` begins where LOAD 2 begins and its memory size reaches to the next multiple of the page size. The padding is memory only. LOAD 3 begins on the page after. With `-z norelro` LOAD 2 is still one of its own, but has neither the header nor the padding.
- **TLS.** `PT_TLS` covers `.tdata` and `.tbss`. Its alignment is the greatest of its sections', and its start is a multiple of it. File size is `.tdata`, memory size both. `.tbss` takes no addresses from what follows: the next section begins where `.tdata` ended.
- **Input alignment** is kept: an output section has the greatest alignment of its inputs, each input is put at a multiple of its own, and a load's alignment is the greater of the page size and its sections'.
- **Program headers**, in this order: `PT_PHDR` and `PT_INTERP` (when there's an interpreter), the loads, `PT_DYNAMIC`, one `PT_NOTE` for each run of notes with one alignment, `PT_GNU_PROPERTY`, `PT_TLS`, `PT_GNU_EH_FRAME`, `PT_GNU_STACK` (its memory size is `-z stack-size`), `PT_GNU_RELRO`.
- **Too big** (`NPKLD-LAY-005`): an image of more than 2⁴⁷ bytes or one that goes past the last address, more than 65,000 sections or program headers, and an object of a library of more than 2³⁴ bytes to copy.

### Worked example

A program with `-z now`, `.rodata` 0x100, code 0x1D0, `.tdata` 4 bytes and `.tbss` 28 with alignment 16, RELRO data 0x210, `.data` 0x10 and `.bss` 0x1000 with alignment 64. LOAD 0 is 0x700 long.

| | `p_offset` | `p_vaddr` | `p_filesz` | `p_memsz` |
| :--- | ---: | ---: | ---: | ---: |
| LOAD 0 | 0x000 | 0x0000 | 0x700 | 0x700 |
| LOAD 1 | 0x700 | 0x1700 | 0x1D0 | 0x1D0 |
| LOAD 2 | 0x8D0 | 0x28D0 | 0x218 | 0x730 |
| LOAD 3 | 0xAE8 | 0x3AE8 | 0x10 | 0x1018 |
| TLS | 0x8D0 | 0x28D0 | 0x4 | 0x2C |
| GNU_RELRO | 0x8D0 | 0x28D0 | 0x218 | 0x730 |

`.tdata` is at 0x28D0, a multiple of 16; `.tbss` begins at 0x28E0 on paper, and the next section at 0x28D8. RELRO ends at 0x3000. `.data` is 0x3AE8 to 0x3AF8, and `.bss` starts at the next multiple of 64, 0x3B00. This and two more, one with an input aligned to 8,192 and one with `.bss.rel.ro`, are fixtures with these numbers.

### Notes that the linker makes

- `.note.gnu.property` is made from those of the objects, whose own ones don't go out. It says that the output works with a shadow stack if all objects do or `-z shstk` is given, and that each indirect jump leads to an `ENDBR64` if all objects do or `-z ibt` is given. The PLT suits the latter (§2.3). And it names each level of the instruction set that some object needs.
- `.note.gnu.build-id` is described in §6, and `.note.package` has the text of `--package-metadata`.
- §7 says what's different in an object.

### Stack

`PT_GNU_STACK` has R and W. An input whose `.note.GNU-stack` is executable, or an object with code and without that note, gives a warning (`NPKLD-LAY-020`), or an error with `--error-execstack`, and changes nothing. Only `-z execstack` makes the stack executable; then the audit (doc 04 §2) allows that one header.

## 2. Dynamic outputs

### 2.1 What's in `.dynamic`

In this order:

| Tag | When | Value |
| :--- | :--- | :--- |
| `NEEDED` | one for each library that's needed, in order | offset in `.dynstr` |
| `SONAME` | given | offset in `.dynstr` |
| `RUNPATH`, or `RPATH` with `--disable-new-dtags` | given | offset in `.dynstr` |
| `FILTER`, `AUXILIARY` | one for each `-F` and `-f` | offset in `.dynstr` |
| `AUDIT`, `DEPAUDIT` | given; the second also if a needed library has an `AUDIT` | offset in `.dynstr`: the names with colons between them, each one once |
| `INIT`, `FINI` | the functions of `-init` and `-fini` (`_init` and `_fini`, if nothing is said) are defined here | address |
| `PREINIT_ARRAY*`, `INIT_ARRAY*`, `FINI_ARRAY*` | not empty; the first one only in programs | address and bytes |
| `HASH`, `GNU_HASH` | as `--hash-style` says | address |
| `STRTAB`, `SYMTAB`, `STRSZ`, `SYMENT` | always | address, address, bytes, 24 |
| `DEBUG` | programs | 0 |
| `RELA`, `RELASZ`, `RELAENT`, `RELACOUNT` | `.rela.dyn` isn't empty | address, bytes, 24, how many `RELATIVE`s lead (if any) |
| `RELR`, `RELRSZ`, `RELRENT` | `.relr.dyn` isn't empty | address, bytes, 8 |
| `PLTGOT`, `PLTRELSZ`, `PLTREL`, `JMPREL` | `.rela.plt` isn't empty | `.got.plt`, bytes, 7 (`DT_RELA`), address |
| `FLAGS` | not 0 | `DF_BIND_NOW` 8 with `-z now`, `DF_STATIC_TLS` 16, `DF_SYMBOLIC` 2 with `-Bsymbolic`, `DF_ORIGIN` 1 with `-z origin`, `DF_TEXTREL` 4 |
| `TEXTREL` | a relocation in a section that isn't writable (`-z notext`) | 0 |
| `FLAGS_1` | not 0 | `DF_1_NOW` 1 with `-z now`, `DF_1_PIE` 0x08000000, and those of other `-z` options, such as `DF_1_NODELETE` 8 |
| `GNU_FLAGS_1` | not 0 | `DF_GNU_1_UNIQUE` 1 with `-z unique` |
| `VERSYM`, `VERDEF`, `VERDEFNUM`, `VERNEED`, `VERNEEDNUM` | versions are used | address, address, count, address, count |
| `NULL` | last | 0 |

`.rela.dyn` and `.rela.plt` don't overlap, and `RELASZ` doesn't include the second. Addresses are link-time ones.

A **static PIE** has `.dynamic` with the tags that apply, no `NEEDED`, no `INTERP`, `DF_1_PIE`, and an empty `.dynsym` but for entry 0. Its start code finds `_DYNAMIC` by itself and applies `RELATIVE` and `IRELATIVE`.

### 2.2 Symbol table and hash

`.dynsym` is: entry 0, imports in the order in which they were first named, then exports sorted by hash bucket and by name inside a bucket. A function of a library whose address is a stub here (doc 02 §1.5) stands among the exports, since the loader has to find it. Every table that names a dynamic symbol (`.rela.*`, `.gnu.version`, `.gnu.hash`, `.hash`) is written after that order is fixed, from one map.

`.gnu.hash`: `nbuckets`, `symoffset`, the number of 64-bit words of the filter, shift 26; then filter, buckets, chains.

- Hash: from 5381, `h * 33 + byte` in 32 bits. `main` gives 2,090,499,946.
- Filter words: the smallest power of two that's at least exports ÷ 5. For each export, bits `h % 64` and `(h >> 26) % 64` of word `(h / 64) % words`.
- Buckets: exports ÷ 4, at least 1. A bucket holds the index of its first symbol, or 0.
- Chain: `h` with bit 0 cleared, or set at the last of its bucket.
- Shift 26 and not 6: with 6 the second bit comes from the same bits of the hash that choose the word, so it would hardly filter anything.
- With no exports: 1 bucket, `symoffset` is the number of symbols, one filter word of 0. Loaders need the table all the same.

`--hash-style=gnu` is what compilers on most distributions pass, and the default. `sysv` makes the older `.hash` instead, and `both` makes both. `.hash` has one bucket for each symbol, imports included, and puts each symbol in front of its chain.

### 2.3 GOT and PLT

`.got` holds data slots, in the order in which the scan of the relocations first needed one for a symbol. `.got.plt` begins with three reserved words: the address of `.dynamic` (or 0), and two that the loader fills in. It exists if there are stubs in `.plt`, or if something counts from the GOT's start. `_GLOBAL_OFFSET_TABLE_` is its start, or that of `.got` without it.

With `-z lazy`:

```
PLT0   FF 35 <GOTPLT+8 - next>     push the module's word
       FF 25 <GOTPLT+16 - next>    jump to the loader
       0F 1F 40 00
PLTn   FF 25 <slot n - next>       jump through the slot
       68 <n>                      its number in .rela.plt
       E9 <PLT0 - next>
```
The slot begins with the address of the `push`. With `-z now` the same entries are used, all slots are filled before the program starts, and `.got.plt` is in RELRO. A function that also has a data slot, because its address is taken, gets the 8-byte entry `FF 25 <slot> 66 90` in `.plt.got` instead and no `JUMP_SLOT`. That can't be done if the stub itself is the function's address, as the slot would then lead back to it.

If the output says that each indirect jump leads to an `ENDBR64` (§1), or `-z ibtplt` is given, everything that a slot or a pointer can lead to begins with one. The two halves of an entry don't fit into 16 bytes then, so the jumps have a section of their own, `.plt.sec`:
```
PLT0       as above, since only direct jumps lead there

.plt       F3 0F 1E FA                 ENDBR64
           68 <n>                      its number in .rela.plt
           E9 <PLT0 - next>
           66 90

.plt.sec   F3 0F 1E FA                 ENDBR64
           FF 25 <slot n - next>       jump through the slot
           66 0F 1F 44 00 00
```
Calls and addresses lead to `.plt.sec`, and the slot to `.plt` at first. In `.plt.got` and `.iplt`, the entries are as in `.plt.sec`.

A linker script can put the slots anywhere. If one is more than 2 GiB from its entry, that's `NPKLD-REL-004`.

IFUNC symbols of the image have their stubs in `.iplt` (doc 02 §3).

### 2.4 Relocations for the loader

**`.rela.dyn`** is sorted by class, in a class by the number of the symbol, and for one symbol by address, since loaders remember the last one they looked up:

1. `RELATIVE`. `DT_RELACOUNT` is their number. The address stands in the addend and in the relocated word too, unless `--no-apply-dynamic-relocs` is given: then every word that an entry of `.rela.dyn` names is 0.
2. All others.
3. Those against an IFUNC that this image defines but another module may replace, since the loader may have to call the resolver for them.
4. `IRELATIVE`, whose resolvers may use whatever comes before.

`TPOFF64` and `TLSDESC` for a variable of this image name symbol 0, and their addend is the variable's offset in the thread-local block.

**`.rela.plt`** has a `JUMP_SLOT` for each stub in `.plt`, in the order of the stubs, because stub n names entry n. **`.rela.iplt`** is for static programs at a fixed address, whose start code finds it by the names of doc 02 §1.6. All other outputs have their `IRELATIVE`s in `.rela.dyn`.

**`.relr.dyn`** takes the place of `RELATIVE` entries with `-z pack-relative-relocs` or `--pack-dyn-relocs=relr`. Each entry is a 64-bit word. An even one is the address of a word to relocate. An odd one says with bits 1 to 63 which of the 63 words behind the last place are relocated too; the next odd one goes on from there. The relocated words hold their link-time addresses, as there's no addend.

- An address must be even. So words at odd offsets, and those in sections with an alignment of 1, stay in `.rela.dyn`. If a linker script puts a section at an odd address after all, the whole link is done once more without packing.
- Every output section begins with an even entry, so the size of the table doesn't depend on addresses. With a linker script it's counted in every round. It may grow, but never shrinks, so that the rounds come to an end; entries that are left over are 1, which relocates nothing.
- An older loader would ignore the table, and the program would crash. That's why with the `-z` option the output needs the version `GLIBC_ABI_DT_RELR` of the C library, which glibc 2.36 and later have. It's added if there are packed relocations and if a `libc.so.*` is needed that has versions called `GLIBC_2.…`.

**`GLIBC_ABI_GNU2_TLS`** is such a version too. It says that a call through a TLS descriptor keeps all registers, which wasn't so before glibc 2.40. An output needs it if a `TLSDESC` is left in `.rela.dyn` and the `libc.so.*` among the inputs defines it, with `--gnu2-tls-tag` also if that one doesn't, and with `--no-gnu2-tls-tag` never.

## 3. Keeping only what's used (`--gc-sections`)

**Roots:** the entry symbol; `-u`, `--require-defined`, `-init`, `-fini`; every symbol that's exported or referred to by a library; `.init`, `.fini`, `.preinit_array*`, `.init_array*`, `.fini_array*`, `.ctors*`, `.dtors*`; notes that aren't in a group; sections with `SHF_GNU_RETAIN`; `KEEP(…)`; the target of a script's assignments.

**Edges:** a relocation from a kept section keeps its target, also through a weak reference, and also if it is `R_X86_64_NONE`, which is written for just that. A group is kept or dropped whole, with those of its members that aren't loaded. `SHF_LINK_ORDER` follows its section, loaded or not. A piece of a mergeable section is kept by references to it. Those from debug sections keep nothing, and find a piece that's gone as they find a section that's gone (§5.2).

- `__start_NAME` or `__stop_NAME` in a kept section keeps all input sections called NAME, as GNU `ld` does. `-z start-stop-gc` turns that off, which is `ld.lld`'s default. A program that depends on it links with GNU `ld` and fails with plain `ld.lld --gc-sections`, so the safe choice is the default here.
- Unwind records keep nothing by themselves. When a function is kept, so are its record, its personality routine and its exception table (LSDA). The tables of dropped functions go, which `ld.lld` keeps, and with them what they refer to.
- Debug sections are kept with all their strings, and keep nothing.

### 3.1 Equal functions (`--icf`, `src/resolve/fold.npk`, `src/resolve/addr_uses.npk`)

**What is compared:** loaded `PROGBITS` sections of objects that are still there after `--gc-sections` and can't change: code, constants, and `.data.rel.ro*`. Not those that must stay as they are: `SHF_GNU_RETAIN`, `KEEP`, `--unique`, `.init`, `.fini`, names that are C identifiers, TLS, objects of split-stack code. A loaded section that belongs to one of them by `SHF_LINK_ORDER` is compared along with it.

**What equal means:** same flags, size, bytes and output section; the same types of relocations at the same offsets, which lead to the same place, to equal pieces of mergeable sections, or to the same offset in equal sections; the same number of unwind records with the same CIE and, but for the zeros that fill them up, the same contents; equal companions. Relocations against absent, imported, replaceable and IFUNC symbols are equal if they name the same symbol.

**How it's found:** "equal" is defined by itself, since functions call each other, and the largest solution is wanted: `even` and `odd` are equal to another such pair. So all that could be equal counts as such, and is taken apart. Each section starts with a hash value of all that is known without the others. In each round its new value is made of the old one and those of the sections it refers to. When a round makes no more groups than there were, it's done. Then every member is compared with the first of its group, byte by byte, with "equal" as the groups say. If two differ, two hash values were the same by chance, and nothing is folded.

**Whose address counts:** C and C++ promise that different functions and objects have different addresses. `--icf=all` breaks that for code. `safe` keeps it where the address can be seen:

| Object | Uses |
| :--- | :--- |
| with `.llvm_addrsig`, whose `sh_link` is the symbol table | the symbols in that list. Tools that change the symbol table without knowing the list leave `sh_link` at 0, and then the numbers in it mean nothing |
| any other | a relocation in a loaded section that leads to the start of a function and isn't `PLT32`, `PLTOFF64` or a size, nor the field of a `call`, `jmp`, `jcc`, or an indirect one through the GOT. Not those in `_ZTV*` and `_ZTC*`, tables of virtual functions, whose addresses C++ doesn't compare. Not distances into a function, as in jump tables. If more than the start of a section has a name, each place counts. And a `lea` that computes the start of its own section, for which assemblers need no relocation |
| any, about data | all symbols with a name, in both ways of folding. `--ignore-data-address-equality` lifts that |

Exported symbols, `--keep-unique`, and what a script's expressions have asked for count always.

**Folding:** the first of each group stays, with the largest alignment of all. Symbols of the others lead there. Their unwind records and companions go. In debug sections, what refers to a function that was left out gets the marker for a dropped one (§5.2), or a debugger would find two functions at one place; only `.debug_line` keeps the place, as both have source lines there.

`ld.lld` doesn't compare unwind records. That goes wrong with the cold parts that GCC splits off: `call fail` is the same in all of them, but the frame around it isn't. `exceptions_from_folded_cold_parts` in `tests/semantics/cases_folding.py` crashes there.

## 4. Strings, constants and the symbol table

After dropping, each group of mergeable pieces (doc 01 §1.3) gets its places in order of first use. That order depends only on the order of the files.

Relocations say where in the input a string begins, in debug information millions of times and in any order. `Session.piece_marks` has the piece in which every 64 bytes of a section begin, so that only the few between two of these marks are looked at.

With `-O2` or more, a string that others of its group end with gets no place of its own. It lies in the longest of these, unless its alignment doesn't allow that. To find them, the strings are sorted by their characters from the last to the first. Then each one that others end with stands right before one of these.

**`.symtab`** begins with local symbols: hidden ones that the linker made, then for each file its own local ones and those of its global ones that nobody outside of the output can see, last those that `--defsym` made. The global ones follow in the order in which they were first named.

- Left out are section symbols, unless §9 needs them, and all symbols of dropped sections and pieces.
- Labels that begin with `.L` are left out where assemblers only keep them for a mergeable section. `-X` leaves out all of them, `-x` all local symbols, and `--discard-none` nothing.
- An undefined name is listed if something still refers to it and its visibility is the default; with `--gc-sections` only if it's in `.dynsym` too.
- A name that `.symver` gave a version stands there without it.
- A copied object (doc 02 §1.5) keeps the binding that it has in the library.
- Each name is in `.strtab` once. `.symtab`, `.strtab`, `.shstrtab` and the section headers are the end of the file.

If a unique or an IFUNC symbol is defined, the header's OSABI is GNU.

**The entry** is the value of the symbol that `-e` or `ENTRY` names, or that number, and `_start` if nothing is said. If it isn't defined, a program starts at the beginning of `.text`, or of the first code without one, with a warning (`NPKLD-LAY-003`). A shared library has an entry only if it's asked for.

## 5. Unwind tables and debug sections

### 5.1 `.eh_frame`

- A record has a 4-byte length; the value `FFFFFFFF` means that an 8-byte length follows; 0 ends the section. The ID field stands directly after the length, 4 bytes in either form in `.eh_frame`. An FDE's ID is the distance from **that field** back to its CIE. So in the common form the CIE is at `record + 4 − ID`, and in the long form at `record + 12 − ID`.
- Supported CIEs: version 1 or 3; augmentation empty, or `z` with `R`, `P`, `L`, `S`, `B`, `G`. Pointer formats: `absptr`, `udata2/4/8`, `sdata2/4/8`, plain or `pcrel`, with `indirect` for `P`. Any other is `NPKLD-EHF-003`, a warning. The sections of all inputs are then copied as they are.
- A relocation may fill in addresses, but not the length of a record, its ID, or the format that a CIE states: then the table wouldn't be what was read. That's `NPKLD-EHF-001`, like a record that is longer than its section.
- An FDE belongs to the section that its first address's **relocation** points to. If that section was dropped, so is the FDE. A CIE that no FDE uses is dropped. CIEs are equal, and become one, if their bytes are and their relocations have the same targets.
- The output has all CIEs first, then the FDEs in the order of the inputs, each with a new ID, those for the stubs, and 4 bytes of zero.
- **Addresses become distances** in an image that can be loaded anywhere. Code that wasn't made for that has formats without `pcrel`, and the loader would have to change what's read-only. So 8 bytes with an address get `pcrel` and `sdata8`, 4 bytes `pcrel` and `sdata4`, and the CIE says so. The routine that `P` names is mostly in a library. Then the format is `indirect` too, and the distance is one to its slot in `.got`. A 0, which says that there's none, stays 0. Only a CIE that has no `R` can't say how its FDEs hold addresses. It stays as it is, which is an error (`NPKLD-REL-003`).
- **The stubs** of §2.3 get records too, unless `--no-ld-generated-unwind-info` is given or no input has any: one for each of `.plt`, `.plt.got`, `.plt.sec` and `.iplt` as a whole. They use the CIE that nearly all code has, in which the caller's part of the stack begins at `rsp + 8`, or bring it along. That's right everywhere but in `.plt`, whose record says more: `rsp + 16` at the start of PLT0, `rsp + 24` behind its `push`, and `rsp + 8 + ((rip & 15) >= 11) * 8` in the other entries, since the number has been pushed there after 11 of the 16 bytes. With `ENDBR64` it's 9. A linker script can put stubs more than 2 GiB from `.eh_frame`. Their record is then one for no bytes at the address 0, which readers pass over.
- `.eh_frame_hdr`, for `--eh-frame-hdr`: `01 1B 03 3B`, the address of `.eh_frame`, the count, then pairs `(first address, record)`, both relative to the header, sorted by address. A distance that doesn't fit 32 bits is an error. With sections that were copied as they are, it only says where they begin, and that it has no table: `01 1B FF FF` and the address.
- A record for no bytes, as Clang writes for an empty block, isn't in the table: a search would find it in place of the record for what begins at the same address, and the exception would find nobody to catch it. If there are still two records for one address, the first is kept, with a warning.

### 5.2 Debug sections

Relocations in sections that aren't loaded are applied without any dynamic part. A reference to a dropped section gets a marker that readers know: 1 in `.debug_ranges` and `.debug_loc`, where 0 ends a list, all ones in `.debug_names`, and 0 elsewhere. `ld.lld` does the same. A debugger may still show such an entry, so what's tested is that a kept function's lines are right, and nothing is claimed about the rest.

A section that was dropped with its group is another matter if it isn't loaded either and the group that was kept has one of the same name and size: the reference then leads to that one. `gcc -g3` puts the macros of each header into a group, and every object that includes the header refers to its own copy. GNU `ld` does this too. `ld.lld` writes 0, and a debugger then shows the macros of the first object in place of those of all others. The two copies of a *function* may differ, so that a reference to one says nothing about the other: it gets the marker.

## 6. Build ID, map and writing

- `--build-id=fast` writes a note with name length 4, content length 16, type 3, `GNU\0`: 32 bytes in all. The content is BLAKE2b with a digest of 16 bytes (RFC 7693, no key) over the file with those 16 bytes as zero, which `b2sum -l 128` works out as well. `md5` has 16 bytes, `sha1` 20 and `sha256` 32, over the file with their own bytes as zero. `ld.lld`'s own `fast` has 8 bytes from another hash, and its `sha1` is a digest of digests, so the IDs of the two differ. `0xHEX` is the ID itself, and `none` makes no note. `uuid` takes 16 bytes from the kernel (`getrandom`): the only thing in an output that isn't the same the next time, and only if it's asked for.
- Why BLAKE2b: `fast` is what `--build-id` alone means, which many compilers pass always, and the file is hashed whole. SHA-256 took more than a fifth of a large link (0.23 s for 57 MB), BLAKE2b takes a third of that and is no weaker.
- **`-Map`** has the columns of `ld.lld`: address, load address, size, alignment, then an output section, in it the input sections, and in those the symbols. Symbols that no input section has follow under a heading of their own: undefined and absolute ones, imports, and the linker's.
- **`--cref`** adds the table of GNU `ld`, or prints it if there's no map: a line for each symbol that an object has, sorted by the bytes of the name as the map shows it. The file that defines it stands in column 51, and the others below it in the order of the inputs. Files that the link leaves out aren't there, but dropped sections make no difference.
- **Writing.** The image goes to `PATH.npkld.tmp.PID` beside the output, which then takes the output's name. So nobody sees half a file, a failed link leaves the old one alone, and a program that's running can be replaced. If the output is a device or another special file, it's written directly. An output has the rights 0777 and a report 0666, without those that `umask` takes away.
- The same inputs give the same file. Nothing from the clock, the environment, memory addresses, or the names of temporary files goes in. The path of an input isn't in the output, except `DT_NEEDED` for a library given by its path, and nothing but the last part of the output's name can be. `-Map` has paths as they were written.
- The proof of that is doc 04 §3: two directories, two environments, and the inputs copied elsewhere.

## 7. Objects made of others (`src/layout/object_layout.npk`, `src/emit/object_*.npk`)

`-r` makes an `ET_REL` file. One rule stands behind all others here: **linking that file gives what linking its parts gives.** So nothing is decided that the last link could still decide, but everything that depends on which file something came from.

**The file.** No entry, no program headers, no names that the linker makes, no dynamic tables, no `.eh_frame_hdr`. The section headers are: the groups, the loaded sections, the others, the relocations of each section that has some, `.symtab`, `.symtab_shndx` if it's needed, `.strtab`, `.shstrtab`. There may be more than 65,280 sections, with the escapes of doc 01 §1.1. OSABI is GNU if there's a unique or an IFUNC symbol, or a section with `SHF_GNU_RETAIN`.

**Sections.**

- Two are joined if they have the same whole name, not just one family as in §1, and agree in `SHF_ALLOC`, `SHF_TLS`, `SHF_X86_64_LARGE`, `SHF_GNU_RETAIN` and `SHF_EXCLUDE`. So `--gc-sections` and the order of constructors still have something to work with later.
- One with `SHF_LINK_ORDER` is only joined with others that describe parts of the same output section.
- What §1 leaves out because it's meant for a linker goes out: `SHF_EXCLUDE`, `.note.GNU-*`, `.gnu.warning.*`, and Clang's notes on libraries and options. Its tables by symbol number (`SHT_LLVM_ADDRSIG`, `SHT_LLVM_CALL_GRAPH_PROFILE`) don't, and what's for link-time optimization doesn't either, since it wouldn't fit the joined code.
- **Groups.** The first of each signature stays, as in every link, and is still a group. Its members are never joined with anything, and its list is written anew: the flags, then the new numbers of the members that are left, each with that of its relocations. The signature is a global symbol, or a local one of that file; if the table has neither, it gets a local symbol of that name. `--force-group-allocation` makes ordinary sections of the members.
- **Mergeable sections** are merged as in §4 and keep their flags, so that it can be done again. If a script puts something else between the pieces, or the pieces can't be told apart any more, the flags go.

**Relocations** aren't applied. Each one moves with its section, and refers to

| what it referred to | from now on |
| :--- | :--- |
| a global symbol | the same |
| a local symbol | the same, which then is in the table even with `-x` or `-s` |
| the symbol of a section | the symbol of the output section, with the way there in the addend. For a merged string that's the way to the piece that value and addend select (doc 01 §1.3) |
| the same, where the addend doesn't mean a place in the section, as for a slot in the GOT | a local symbol without a name at the place where the input section went |
| something in a group that was dropped, if another copy stays that is the same (§5.2) | that copy |
| something else that was dropped | nothing: in debug and unwind sections the field gets the marker of §5.2 and the relocation goes, elsewhere it's `NPKLD-REL-009` |

Images can keep their relocations too, by the same table (§9).

Their types and offsets are checked as in other links. Whether a value fits its field, nobody can know yet.

**Symbols.** First those of sections, as far as relocations need them, then file by file the local ones, with the names of the source files, then the signatures of groups, and the global ones in the order in which they were first named. A name has its version, as `name@V` or `name@@V`. Common symbols stay common, with the largest size and alignment, and `-d` gives them a place. An undefined one is there if something refers to it, or if it's asked for by `-u`. `-x`, `-X` and `-s` leave out local ones that neither a relocation nor a group needs. `--defsym` can't give a common symbol another name, as that would need its place (`NPKLD-SYM-002`).

**Unwind records** are taken over one by one as in §5.1, each CIE once, without those of dropped functions. The four zero bytes at the end are only there if an input has them, since a record behind them would never be found.

**Notes.**

- `.note.gnu.property` has all properties whose rule is known, by the ranges of their numbers: bits that count only if every object has them, bits of which one object is enough, the largest stack size. §1 says what an image keeps of that.
- `.note.GNU-stack` is there if an input has it, and executable if one of them is, as with GNU `ld`. `-z execstack` and `-z noexecstack` decide by themselves. If no input has the note, the output has none, and goes on counting as an object that might need such a stack.
- An object that holds nothing but files as data (doc 01 §1.6) has both notes: it needs no executable stack, and has no code that a shadow stack or branch tracking could break.
- `.note.GNU-split-stack` and its like say of a whole file that its functions check their stack. A file with it can't be joined with one that has code and lacks it (`NPKLD-REL-011`).
- `--build-id` and `--package-metadata` work as in §6. The build IDs of the inputs are left out as always.

**`--gc-sections`** has no root unless `-e`, `-u`, `--require-defined`, `ENTRY` or `EXTERN` names one. Without any it's an error (`NPKLD-CLI-007`), as with GNU `ld`. `__start_NAME` keeps the sections called `NAME` although only the last link defines it.

**A linker script** says what's joined, in which order and under which name, what's discarded, and which data and symbols there are. Every section begins at 0: addresses of sections, load addresses, `MEMORY` and `PHDRS` are read and have no effect. `OUTPUT_FORMAT(binary)` is an error. The script for the Linux kernel's modules is the example.

## 8. Compressed debug sections (`src/emit/pack_debug.npk`)

`--compress-debug-sections` packs the sections of the output whose names begin with `.debug_` and that aren't loaded, each for itself. By then they are complete, with their relocations applied. `--compress-sections=PATTERN=HOW` does it for any others that aren't loaded, and says for all of them how; the last pattern that fits counts.

- A packed section has the flag `SHF_COMPRESSED` and begins with an `Elf64_Chdr`: the method (1 for zlib, 2 for Zstandard), four bytes of zero, then the size and the alignment of what's inside. The section's own alignment is 8, for the sake of these numbers. `ld.lld` gives it 1.
- One that doesn't get shorter, its header counted, stays as it is.
- What stands behind a section that got shorter moves up in the file. That's harmless: in a program nothing is loaded from there, and in an object nothing counts by offsets in the file.
- Everything else about the section goes by what's inside: relocations and symbols of a joined object (as the ELF specification wants it), and the sizes in `-Map`. `ld.lld`'s map has the size of what's left.
- The same inputs give the same bytes, so there is no level to choose, and nothing depends on the time it takes.

**Finding repeats** (`src/io/repeats.npk`). Both formats say: so many bytes as they are, then so many that stood so far back. A table with 2¹⁶ slots knows for the next few bytes (3 for zlib, 5 for Zstandard) the last two places that had the same. The longer of the two repeats is taken, unless one that begins a byte later is longer still. For Zstandard the last two distances are tried first, because records of the same kind repeat them and it takes hardly any room to say so. Where nothing is found for long, more and more places are left out, up to 15 at once.

**zlib** (RFC 1950 and 1951, `src/io/deflate.npk`). Blocks of 128 KiB, with Huffman codes made for each, or as they are if that's shorter. A repeat reaches back 32 KiB at most, which is the format's limit. The Adler-32 of the contents ends the data.

**Zstandard** (RFC 8878, `src/io/zstd_pack.npk`). One frame, which states its length and has no checksum, like those of the others. Blocks of 128 KiB, as they are if that's shorter. Literals have a Huffman code, in four streams if they are many; the lengths and distances have tables of their own, the predefined ones, or a single value, whichever takes the least room. A repeat reaches back 1 MiB at most.

## 9. Relocations that stay (`src/emit/kept_relocs.npk`, `src/reloc/as_rewritten.npk`)

`--emit-relocs` keeps the relocations of an image, for whoever moves it or its functions afterwards. One rule stands behind the rest: **a kept relocation is true of the image.** Take its formula from doc 02 §2.1, put in the value of its symbol in the output, its addend and its place, and what comes out is in the field.

**The file.** An output section `NAME` with contents and relocations gets a section `.rela` + `NAME`: `SHT_RELA`, `SHF_INFO_LINK`, not loaded, address 0, `sh_link` to `.symtab`, `sh_info` to the section. They stand behind all other sections and in front of `.symtab`. A place is an address if the section is loaded, and an offset in it if it isn't. Nothing that's loaded changes, except the numbers in the ELF header that say where the section headers are, and the build ID.

**Which ones stay.** Those of all sections that go out, in the order of the inputs, and those of the records in `.eh_frame` that are kept. They refer to what the table in §7 says. None is left where the target was dropped, whatever the field holds then (§5.2), and none of type `NONE` without a symbol. What the linker makes has no relocations but those for the loader. A call that goes to `__morestack_non_split` now (doc 02 §2.4) says so.

**Changed instructions** (doc 02 §2.3 and §4). The old relocation would be wrong about the new instruction. A kernel that moves itself would miss an address, for example.

| Before | Relocation of the new instruction | Addend | Place |
| :--- | :--- | :---: | :---: |
| GOT load: `mov`, `call` | `PC32` | same | same |
| GOT load: `jmp` | `PC32` | same | − 1 |
| GOT load: `add` to `cmp`, `test` | `32S` | + 4 | same |
| `TLSGD`, now local-exec | `TPOFF32` | + 4 | + 8, in the large model + 9 |
| `TLSGD`, now initial-exec | `GOTTPOFF` | same | the same as in the row above |
| `TLSLD`, and the call behind it or behind `TLSGD` | none | | |
| `DTPOFF32`, `DTPOFF64` beside a `TLSLD` that has gone | `TPOFF32`, `TPOFF64` | same | same |
| `GOTTPOFF`, or `GOTPC32_TLSDESC`, now local-exec | `TPOFF32`, but none for `_TLS_MODULE_BASE_` | + 4 | same |
| `GOTPC32_TLSDESC`, now initial-exec | `GOTTPOFF` | same | same |
| `TLSDESC_CALL` of either | none | | |
| an address in `.eh_frame`, now a distance (§5.1) | `PC64` or `PC32`; `GOTPCREL64` or `GOTPCREL` if it's one to a slot | same | same |

**Symbols.** Those that relocations need are in `.symtab`, whatever `-x`, `-X` and `-s` say, with those of sections first. With `-s` there are no others.

**What the loader changes** has both: the dynamic relocation, and the kept one with the address as it's linked. That's in the field too, although the loader takes it from its own table, because the rule wouldn't hold otherwise. `ld.lld` leaves 0 there.

`-r` keeps relocations by itself, so there the option changes nothing. A flat image has no sections to hold them (`NPKLD-CLI-007`).

**The proof.** The audit works out every field (doc 04 §2, `KeptRelocations`). And a program for a fixed address is moved by nothing but its kept relocations to one 0x12340000 higher, where it must run.
