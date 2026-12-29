# 03 — Layout, Dynamic Tables, Unwind Tables & Output

## 1. Segments

Page size 0x1000 (`-z max-page-size` may raise it). For every `PT_LOAD`, `p_offset ≡ p_vaddr` modulo `p_align`.

| | Flags | Contents, in order |
| :--- | :---: | :--- |
| LOAD 0 | R | ELF header, program headers, `.interp`, notes, `.gnu.hash`, `.dynsym`, `.dynstr`, `.gnu.version`, `.gnu.version_d`, `.gnu.version_r`, `.rela.dyn`, `.rela.plt`, `.rela.iplt`, `.rodata*`, `.eh_frame_hdr`, `.eh_frame` |
| LOAD 1 | R X | `.init`, `.plt`, `.iplt`, `.text*`, `.fini` |
| LOAD 2 | R W, read-only after start | `.tdata`, `.tbss`, `.preinit_array`, `.init_array`, `.fini_array`, `.data.rel.ro*`, `.dynamic`, `.got`, with `-z now` also `.got.plt`, then `.bss.rel.ro` and padding |
| LOAD 3 | R W | with `-z lazy` `.got.plt`, then `.data*`, `.bss*`, `COMMON` |

**Four `PT_LOAD`s, not three.** LOAD 2 ends with NOBITS sections (`.bss.rel.ro`, padding), and LOAD 3 has file contents again. In one segment the hole would have to be written as zeros. A load with nothing in it is left out.

- **Rounding.** Each load begins at the next address that's on a new page and has the same place in its page as the file offset has. So the file has no padding between loads, and a page of the file may be mapped twice, once for each side. "No page is both writable and executable" is about addresses.
- **RELRO.** `PT_GNU_RELRO` begins where LOAD 2 begins and its memory size reaches to the next multiple of the page size. The padding is memory only. LOAD 3 begins on the page after.
- **TLS.** `PT_TLS` covers `.tdata` and `.tbss`. Its alignment is the greater of the two, and its start is a multiple of it. File size is `.tdata`, memory size both. `.tbss` takes no addresses from what follows: the next section begins where `.tdata` ended.
- **Input alignment** is kept: an output section has the greatest alignment of its inputs, each input is put at a multiple of its own, and a load's alignment is the greater of the page size and its sections'.
- **Order of constructors.** `.init_array.N` and `.init_array`: numbered ones first, by number, then those without a number (which count as 65536), and in the order of the files among equals. `.fini_array` likewise; the C library runs it backwards. `.ctors` and `.dtors` are refused with a message, unless empty.
- **Other headers:** `PT_PHDR` (when there's an interpreter), `PT_INTERP`, `PT_DYNAMIC`, `PT_GNU_EH_FRAME`, one `PT_NOTE` for each run of notes with one alignment, `PT_GNU_PROPERTY`, `PT_GNU_STACK`.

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

### Stack

`PT_GNU_STACK` has R and W. An input whose `.note.GNU-stack` is executable, or an object with code and without that note, gives a warning (`NPKLD-LAY-020`) and changes nothing. Only `-z execstack` makes the stack executable; then the audit (doc 04 §2) allows that one header.

## 2. Dynamic outputs

### 2.1 What's in `.dynamic`

| Tag | When | Value |
| :--- | :--- | :--- |
| `NEEDED` | one for each library that's needed, in order | offset in `.dynstr` |
| `SONAME`, `RUNPATH` (`RPATH` with `--disable-new-dtags`) | given | offset in `.dynstr` |
| `FLAGS` | not 0 | `DF_BIND_NOW` 8 with `-z now`, `DF_STATIC_TLS` 16, `DF_SYMBOLIC` 2 |
| `FLAGS_1` | not 0 | `DF_1_NOW` 1 with `-z now`, `DF_1_PIE` 0x08000000, `DF_1_NODELETE` 8 |
| `DEBUG` | programs | 0 |
| `RELA`, `RELASZ`, `RELAENT`, `RELACOUNT` | `.rela.dyn` isn't empty | address, bytes, 24, how many `RELATIVE`s lead |
| `JMPREL`, `PLTRELSZ`, `PLTREL`, `PLTGOT` | `.rela.plt` isn't empty | address, bytes, 7 (`DT_RELA`), `.got.plt` |
| `SYMTAB`, `SYMENT`, `STRTAB`, `STRSZ` | always | address, 24, address, bytes |
| `GNU_HASH` | always | address |
| `PREINIT_ARRAY*`, `INIT_ARRAY*`, `FINI_ARRAY*` | not empty | address and bytes |
| `INIT`, `FINI` | the symbols `_init`, `_fini` are defined | address |
| `VERSYM`, `VERDEF`, `VERDEFNUM`, `VERNEED`, `VERNEEDNUM` | versions are used | address, count |
| `NULL` | last | 0 |

`.rela.dyn` and `.rela.plt` don't overlap, and `RELASZ` doesn't include the second. Addresses are link-time ones.

A **static PIE** has `.dynamic` with the tags that apply, no `NEEDED`, no `INTERP`, `DF_1_PIE`, and an empty `.dynsym` but for entry 0. Its start code finds `_DYNAMIC` by itself and applies `RELATIVE` and `IRELATIVE`.

### 2.2 Symbol table and hash

`.dynsym` is: entry 0, imports in the order of their first reference, then exports sorted by hash bucket and by name inside a bucket. Every table that names a dynamic symbol (`.rela.*`, `.gnu.version`, `.gnu.hash`) is written after that order is fixed, from one map.

`.gnu.hash`: `nbuckets`, `symoffset`, the number of 64-bit words of the filter, shift 26; then filter, buckets, chains.

- Hash: from 5381, `h * 33 + byte` in 32 bits. `main` gives 2,090,499,946.
- Filter words: the smallest power of two that's at least exports ÷ 5. For each export, bits `h % 64` and `(h >> 26) % 64` of word `(h / 64) % words`.
- Buckets: exports ÷ 4, at least 1. A bucket holds the index of its first symbol, or 0.
- Chain: `h` with bit 0 cleared, or set at the last of its bucket.
- Shift 26 and not 6: with 6 the second bit comes from the same bits of the hash that choose the word, so it would hardly filter anything.
- With no exports: 1 bucket, `symoffset` is the number of symbols, one filter word of 0. Loaders need the table all the same.

`--hash-style=gnu` is what `npkcee` passes and the default. `both` and `sysv` are refused by name. The schema says so too.

### 2.3 GOT and PLT

`.got` holds data slots. `.got.plt` begins with three reserved words: the address of `.dynamic` (or 0), and two that the loader fills in. `_GLOBAL_OFFSET_TABLE_` is its start.

With `-z lazy`:

```
PLT0   FF 35 <GOTPLT+8 - next>     push the module's word
       FF 25 <GOTPLT+16 - next>    jump to the loader
       0F 1F 40 00
PLTn   FF 25 <slot n - next>       jump through the slot
       68 <n>                      its number in .rela.plt
       E9 <PLT0 - next>
```
The slot begins with the address of the `push`. With `-z now` the same entries are used, all slots are filled before the program starts, and `.got.plt` is in RELRO. A function that also has a data slot, because its address is taken, gets the 8-byte entry `FF 25 <slot> 66 90` instead and no `JUMP_SLOT`. Entries for CET (`endbr64`) are a later step; `-z ibt` is refused, and `PT_GNU_PROPERTY` never claims IBT.

## 3. Keeping only what's used (`--gc-sections`)

**Roots:** the entry symbol; `-u`, `--require-defined`, `-init`, `-fini`; every symbol that's exported or referred to by a library; `.init`, `.fini`, `.preinit_array*`, `.init_array*`, `.fini_array*`, `.ctors*`, `.dtors*`; notes that aren't in a group; sections with `SHF_GNU_RETAIN`; `KEEP(…)`; the target of a script's assignments.

**Edges:** a relocation from a kept section keeps its target, also through a weak reference. A group is kept or dropped whole. `SHF_LINK_ORDER` follows its section. A piece of a mergeable section is kept by references to it.

- `__start_NAME` or `__stop_NAME` in a kept section keeps all input sections called NAME, as GNU `ld` does. `-z start-stop-gc` turns that off, which is `ld.lld`'s default. A program that depends on it links with GNU `ld` and fails with plain `ld.lld --gc-sections`, so the safe choice is the default here.
- Unwind records keep nothing by themselves. When a function is kept, so are its record, its personality routine and its LSDA.
- Debug sections are kept, and keep nothing.

## 4. Strings and constants

After dropping, each group of mergeable pieces (doc 01 §1.3) gets its places in order of first use. That order depends only on the order of the files.

## 5. Unwind tables and debug sections

### 5.1 `.eh_frame`

- A record has a 4-byte length; the value `FFFFFFFF` means that an 8-byte length follows; 0 ends the section. The ID field stands directly after the length, 4 bytes in either form in `.eh_frame`. An FDE's ID is the distance from **that field** back to its CIE. So in the common form the CIE is at `record + 4 − ID`, and in the long form at `record + 12 − ID`.
- Supported CIEs: version 1 or 3; augmentation empty, or `z` with `R`, `P`, `L`, `S`, `B`, `G`. Pointer formats: `absptr`, `udata2/4/8`, `sdata2/4/8`, plain or `pcrel`, with `indirect` for `P`. Any other is `NPKLD-EHF-003`, and the section is then copied whole without a search table.
- An FDE belongs to the section that its first address's **relocation** points to. If that section was dropped, so is the FDE. A CIE that no FDE uses is dropped; equal CIEs with the same personality become one. Each FDE's ID is written anew. A 4-byte zero ends the output.
- `.eh_frame_hdr`: `01 1B 03 3B`, the address of `.eh_frame`, the count, then pairs `(first address, record)`, both relative to the header, sorted by address. Two records for one address: the first is kept, with a warning. A distance that doesn't fit 32 bits is an error.

### 5.2 Debug sections

Relocations in sections that aren't loaded are applied without any dynamic part. A reference to a dropped section gets a marker that readers know: 1 in `.debug_ranges` and `.debug_loc`, 0 elsewhere. `ld.lld` does the same. A debugger may still show such an entry, so what's tested is that a kept function's lines are right, and nothing is claimed about the rest.

## 6. Build ID, map and names

- `--build-id=fast` writes a note with name length 4, content length 16, type 3, `GNU\0`: 32 bytes in all. The content is BLAKE2b with a digest of 16 bytes (RFC 7693, no key) over the file with those 16 bytes as zero, which `b2sum -l 128` works out as well. `sha1` has 20 bytes and `sha256` 32, over the file with their own bytes as zero. `ld.lld`'s own `fast` has 8 bytes from another hash, and its `sha1` is a digest of digests, so the IDs of the two differ. `none`, `0xHEX` and `uuid` (refused, since it can't be repeated) are the others.
- Why BLAKE2b: `fast` is what `--build-id` alone means, which many compilers pass always, and the file is hashed whole. SHA-256 took more than a fifth of a large link (0.23 s for 57 MB), BLAKE2b takes a third of that and is no weaker.
- The same inputs give the same file. Nothing from the clock, the environment, memory addresses, or the names of temporary files goes in. The path of an input isn't in the output, except `DT_NEEDED` for a library given by its path. `-Map` has paths as they were written.
- The proof of that is doc 04 §3: two directories, two environments, and the inputs copied elsewhere.
