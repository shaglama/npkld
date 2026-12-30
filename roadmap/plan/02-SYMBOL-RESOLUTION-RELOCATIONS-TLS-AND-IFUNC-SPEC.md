# 02 — Symbols, Relocations, IFUNC & TLS

## 1. Symbols

### 1.1 What's kept for each name

One rank can't hold what's known about a name: a weak reference and then a strong one must still take an archive member, and a definition from a library mustn't be forgotten because a reference follows. So a symbol has separate parts, and each new mention changes only its own.

| Part | Values |
| :--- | :--- |
| `refs` | flags: strong from an object, weak from an object, from a shared library, strong and without a version from a shared library, by an option |
| `def` | none, shared, weak, common, strong; with file, section, value, size, type, version |
| `candidate` | none, or the first archive member that has the name |
| `visibility` | the strictest of all mentions in objects |
| `export` | whether the output must export it (§1.4) |

Names that `-u`, `--require-defined`, `-e`, `--defsym` or a linker script speak of count as strong references from an object. With `--wrap=foo`, what an object leaves undefined as `foo` is a reference to `__wrap_foo`, and `__real_foo` is one to `foo`. A file that defines `foo` goes on using its own.

### 1.2 Rules for `def`

Rows are what's there, columns what comes.

| | none | shared | weak | common | strong |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **none** | – | take | take | take | take |
| **shared** | keep | keep the first | take | take | take |
| **weak** | keep | keep | keep the first | take | take |
| **common** | keep | keep | keep | merge: larger size, larger alignment | take |
| **strong** | keep | keep | keep | keep | error `NPKLD-SYM-001`, with both places |

- Two strong definitions agree, and are no error, if they give the name the same number (`SHN_ABS`), or the same place in one section: `.symver foo, foo@@V` leaves `foo` in the object as well. The version is kept, whichever name comes first. `-z muldefs` and `--allow-multiple-definition` keep the first of any two.
- If a common symbol and an object of a library meet, the common one has the larger of both sizes, whichever came first: the library may have been built from the same `int buffer[];`.
- A symbol whose visibility isn't the default is never bound to a library.
- `--defsym` and the assignments of a linker script replace every definition. Only `PROVIDE` keeps back.

After every mention: if `refs` has a strong one, from an object or without a version from a library, `def` is none and there's a `candidate`, the member is taken. A shared definition satisfies a reference, so no member is taken for it afterwards; a member that was taken earlier stays. A common definition doesn't take a member that has a real one. GNU `ld` does that, `ld.lld` only with `--fortran-common`.

The table is 5 × 5, and its fixtures are all 25 pairs. The order matters across three mentions, so there are also the triples of {weak reference, strong reference, candidate, shared, weak, strong} in every order, 216 of them, with the answers worked out from the rules above by a separate small program and compared with `ld.lld`.

Once all inputs are read, each common symbol that's left gets a zeroed section `COMMON` of its own, and is a definition like any other from then on. One of the medium code model gets `LARGE_COMMON`, which is large data (doc 01 §1.1). If common symbols of both kinds meet, the result is an ordinary one, since only that is near enough for everybody.

### 1.3 What's undefined at the end

- **Strong references** without a definition are an error in a program (`NPKLD-SYM-002`), and in a shared output are left to the loader. The last of `--no-undefined`, `-z defs`, `-z undefs` and `--unresolved-symbols` changes that. Only the relocations of kept sections count. A name that is hidden, internal or protected must always be defined, because no other module can help, and a local one by its own file. The message gives the place of the first use, up to three more, and the number of the rest.
- **What a program is allowed to lack** becomes weak in it. The loader would refuse a strong name that it can't find under `-z now`, but takes a definition if there turns out to be one.
- **Weak references** without a definition have the value 0 in a static output. In a dynamic one the name stays in `.dynsym`, since a library loaded at run time may have it; with `--gc-sections` only if a kept section needs it. Where the address has to be known now, as in read-only data or for a distance, it's 0 in a program at a fixed address and `NPKLD-REL-005` elsewhere. A weak reference bound to a shared definition is an ordinary import.
- **Shared libraries among the inputs** are asked, too, what they lack, if the output is a program (`--no-allow-shlib-undefined`, or `--allow-shlib-undefined` for not asking). A strong name without a version that no library defines and the program doesn't export is `NPKLD-SYM-010`. One with a version is some other library's business. A library is only asked if everything it needs is in the link, and if the output needs it (doc 01 §1.4).
- "Not defined", "defined as absolute 0" and "at address 0" are three different things in the table and in `-Map`.

### 1.4 Visibility and replacement

**Exported** are, from a shared output, all definitions with default or protected visibility; from a program, those that a library refers to or defines as well, that `-E`, `--export-dynamic-symbol` or a dynamic list asks for. A version script can hide them (doc 01 §4), and so can `--exclude-libs` for whole archives. Hidden and internal symbols are never exported.

A symbol is **preemptible**, which means that only the loader knows its address, in these cases:

- its definition is in a shared library;
- it's undefined, with default visibility, and the output has a loader;
- it's exported from a shared output with default visibility and nothing binds it. `-Bsymbolic` binds all, `-Bsymbolic-functions` functions, the two forms with `-non-weak` the same without weak definitions, and a dynamic list what it doesn't name.

What a program defines is never replaced.

### 1.5 Data copied into the program, and function addresses

Only for a position-dependent or PIE **program**, never for a shared output:

- **Copy** (`R_X86_64_COPY`): when a relocation that can't go through the GOT refers to an `STT_OBJECT` of a library. The object must have a size (`NPKLD-SYM-005`) and default visibility: a protected one is an error (`NPKLD-SYM-003`), because the library would go on using its own. The space is aligned like the library's section, or less if the object's own address has less. It stands in `.lbss` if that section is large data, in `.bss.rel.ro` if it isn't writable or lies in what the library protects after relocation, and otherwise in `.bss`. Every other name the library has at the same section and value, in whatever version, is bound to the copy and exported, so both names stay one variable. `-z nocopyreloc` makes it an error (`NPKLD-SYM-004`).
- **One address for a function**: when a program takes the address of a library's function without the GOT, that address is its PLT entry, and `.dynsym` has it with section 0 and this value, so that the library compares equal. A PIE does this too if it computes the address by distance, as `lea f(%rip)` does. A GOT load needs none of it.
- An IFUNC of a library is a function like any other to the program, since the loader calls the resolver.
- A symbol without a type can be neither, and is an error (`NPKLD-REL-005`).

Fixtures: a library and a program that write through both names of one variable and read each other's value; one function pointer compared in both.

### 1.6 Names the linker makes

Made only when something refers to them and no object defines them. A library may ask for them too, if it lacks them. But one that has its own `end` or `__start_x` means itself: that's neither a reference nor a definition here. All are hidden, except where the table says otherwise.

| Name | Value |
| :--- | :--- |
| `__executable_start`, `__dso_handle` | start of the image |
| `__ehdr_start` | the headers, or 0 if they aren't in memory |
| `_DYNAMIC` | `.dynamic`, in every output that has one |
| `_GLOBAL_OFFSET_TABLE_` | start of `.got.plt`, or of `.got` without one |
| `__preinit_array_start/_end`, `__init_array_start/_end`, `__fini_array_start/_end` | ends of those sections; both the start of the image when there is none |
| `__rela_iplt_start/_end` | `.rela.iplt`, only in a static position-dependent program; otherwise left undefined and weak, so 0 |
| `etext`, `edata`, `end`, their forms with `_`, and `__etext` | ends of the code, of the data with contents (without large data), of everything. Visible in programs, so that libraries can ask for them |
| `__bss_start` | start of `.bss`; visible like these |
| `__tdata_start` | start of `.tdata` |
| `_TLS_MODULE_BASE_` | start of the thread-local block, a thread-local symbol (§4) |
| `__start_NAME`, `__stop_NAME` | ends of output section NAME, if it's a C identifier; protected, or as `-z start-stop-visibility` says. If `--gc-sections` has taken all sections of that name, they are undefined |

`etext`, `edata`, `end`, `__bss_start` and `__tdata_start` are left to a linker script that has `SECTIONS`.

Whether they exist is settled before the relocations are looked at. They get their values after layout, with the number of the section they belong to: only what a script or an option gives as a plain number is absolute.

## 2. Relocations

The reference is the x86-64 psABI; `docs/PINS.md` names its version and date.

`S` symbol, `A` addend, `P` place, `G` offset of the symbol's GOT slot from `GOT`, `GOT` = `_GLOBAL_OFFSET_TABLE_`, `L` its PLT entry, `Z` size, `TLS` start of the TLS image, `TP(S)` as in §4.

**Link-time addresses and load bias.** Every address here is one in the image as linked, whose base is 0x400000 for a position-dependent program and 0 for the rest. The loader adds its bias when it applies a `RELATIVE` relocation, whose addend is the link-time `S + A`. `npkld` never adds a bias.

### 2.1 Accepted in input: 42 types

| Type | Bytes | Value | Must fit |
| :--- | :---: | :--- | :--- |
| `NONE` 0 | 0 | – | – |
| `64` 1 | 8 | S+A | – |
| `PC32` 2 | 4 | S+A−P | signed |
| `GOT32` 3, `GOT64` 27, `GOTPLT64` 30 | 4, 8, 8 | G+A | signed for 3 |
| `PLT32` 4 | 4 | L+A−P, or S+A−P if S isn't preemptible and isn't an IFUNC | signed |
| `GOTPCREL` 9, `GOTPCREL64` 28 | 4, 8 | G+GOT+A−P | signed for 9 |
| `32` 10 | 4 | S+A | unsigned |
| `32S` 11 | 4 | S+A | signed |
| `16` 12, `8` 14 | 2, 1 | S+A | signed or unsigned |
| `PC16` 13, `PC8` 15 | 2, 1 | S+A−P | signed |
| `DTPOFF64` 17 | 8 | S+A−TLS | – |
| `TPOFF64` 18 | 8 | TP(S)+A | programs only |
| `TLSGD` 19, `TLSLD` 20 | 4 | §4 | signed |
| `DTPOFF32` 21 | 4 | S+A−TLS | signed |
| `GOTTPOFF` 22 | 4 | §4 | signed |
| `TPOFF32` 23 | 4 | TP(S)+A | signed; programs only |
| `PC64` 24 | 8 | S+A−P | – |
| `GOTOFF64` 25 | 8 | S+A−GOT | – |
| `GOTPC32` 26, `GOTPC64` 29 | 4, 8 | GOT+A−P | signed for 26 |
| `PLTOFF64` 31 | 8 | L+A−GOT, or S+A−GOT as with `PLT32` | – |
| `SIZE32` 32, `SIZE64` 33 | 4, 8 | Z+A | unsigned for 32 |
| `GOTPC32_TLSDESC` 34 | 4 | §4 | signed |
| `TLSDESC_CALL` 35 | 0 | marks the instruction, §4 | – |
| `GOTPCRELX` 41, `REX_GOTPCRELX` 42 | 4 | as 9, or §2.3 | signed |
| `CODE_4_…` 43–45, `CODE_5_…` 46–48, `CODE_6_…` 49–51 | 4 | `…_GOTPCRELX` as 41, `…_GOTTPOFF` as 22, `…_GOTPC32_TLSDESC` as 34 | signed |

The last nine come with the instructions of APX. Their prefixes are longer, so that the instruction begins 4, 5 or 6 bytes in front of the field instead of 3.

**Refused by name:** those that only a loader reads (`COPY` 5, `GLOB_DAT` 6, `JUMP_SLOT` 7, `RELATIVE` 8, `DTPMOD64` 16, `TLSDESC` 36, `IRELATIVE` 37, `RELATIVE64` 38), 39 and 40, which are reserved, and every number above 51. That's all 52 numbers from 0 to 51: 42 accepted, 8 refused, 2 reserved.

A section that isn't loaded, such as debug information, has no address, and nothing there can use the GOT or a stub. Only `NONE`, `64`, `32`, `32S`, `16`, `8`, `PC64`, `PC32`, `PC16`, `PC8`, `SIZE32`, `SIZE64`, `DTPOFF32` and `DTPOFF64` are accepted in one. For distances, the output section counts as being at address 0, as with other linkers.

Each accepted type has a fixture with bytes worked out by hand at its smallest and largest value, and one past each end that must give `NPKLD-REL-004` with symbol, place and value.

### 2.2 What needs the loader

| Field | Program at a fixed address | PIE, static PIE | Shared |
| :--- | :--- | :--- | :--- |
| `64` to an address in the image | value | `RELATIVE` | `RELATIVE`, or `64` against the symbol if it's preemptible |
| `64` to an absolute symbol | value | value | value, or `64` if preemptible |
| `64` to a library's symbol | `64` in writable data, otherwise §1.5, or `64` with `-z notext` if §1.5 can't be done | `64` | `64` |
| `32`, `32S`, `16`, `8` to an address | value | error: suggests `-fPIE` | error: suggests `-fPIC` |
| `PC32` and its like, `GOTOFF64` and `PLTOFF64`, to a library's symbol or a preemptible one | §1.5 | §1.5 | error: suggests `-fPIC` |
| the same to an absolute symbol | value | error, unless a linker script made it: its numbers are mostly addresses in the image | the same |
| `PLT32`, `PLTOFF64` to such a symbol | its stub | its stub | its stub |
| `SIZE32`, `SIZE64` of such a symbol | the same against the symbol | the same | the same |

These errors are `NPKLD-REL-005`. A dynamic relocation in a section that isn't writable is one too (`NPKLD-REL-003`), unless `-z notext` is given: then `.dynamic` has `DT_TEXTREL` and `DF_TEXTREL`, and `--warn-textrel` names the sections (`NPKLD-REL-012`). The output section counts if a script says which one it is. `.eh_frame` gets distances in place of addresses, so it needs none (doc 03 §5.1). In a static PIE, which no loader moves, it stays an error. Doc 03 §2.4 has the tables that the loader reads.

### 2.3 Loads from the GOT that needn't be

For 41, 42 and 43 with addend −4, and only if the instruction is one of these:

| Before | After |
| :--- | :--- |
| `[REX] 8B /r`, ModR/M `mod=00 rm=101` (`mov`), or with 43 `D5 P 8B /r`, where `P` has bit W and not bit M0 | `8D` (`lea`), field S−P−4 |
| `FF 15` (`call *`) | `67 E8`, field S−P−4 |
| `FF 25` (`jmp *`) | `E9` one byte earlier, field S−P−3, then `90` |
| the prefixes and ModR/M of the first row with `03+8n`: `add`, `or`, `adc`, `sbb`, `and`, `sub`, `xor`, `cmp` | `81 /n`, field S |
| the same with `85` (`test`) | `F7 /0`, field S |

In the last two rows the instruction holds the address itself, so they are only for a program at a fixed address. The register goes from ModR/M's `reg` to its `rm`, and in the prefix from R to B. With 42 there must be a REX byte for that.

The bytes read must lie in the section, and the ModR/M byte is checked. The symbol must be defined in the image, not preemptible, not an IFUNC, not absolute and not an undefined weak one. In any other case the load and its slot stay. If the instruction isn't one of these any more when its turn comes, another relocation has written over it (`NPKLD-REL-008`).

**When it's decided.** Slots change sizes, and sizes change addresses. So it's decided once, before layout, by sums that need no addresses. The sizes and alignments of all loaded sections, and of the objects that a library's copies need, with 1 MiB for headers, tables, slots and stubs:

- if those of everything but large data come to less than 2³¹ − 2²⁰ bytes, loads are changed whose target isn't large data;
- if those of everything do, the others are changed too, and so are loads of the linker's own names, which can be anywhere;
- instructions hold addresses if the first sum also stays below that limit when it's counted from the image's base.

A linker script can put sections anywhere. With one, loads whose target isn't large data are always changed, instructions always hold addresses, and the second rule decides on the other loads. If the writer then finds a distance or an address that doesn't fit, with a script or without, the whole link is done once more with nothing changed.

A slot is made if any reference still needs it. So a symbol with one changed load and one plain `GOTPCREL` keeps its slot. `--no-relax` changes no load.

### 2.4 Functions that check their stack

`-fsplit-stack` makes a function begin by comparing the stack pointer with a limit at `%fs:0x70`, and call `__morestack` if its frame doesn't fit. Nitpick compiles all functions like that (doc 00 §1). The section `.note.GNU-split-stack` marks such an object, and `.note.GNU-no-split-stack` beside it says that some of its functions don't check. The output has neither.

Such functions can call each other. If one refers to a function in an object without the first mark, or in a library, it has to ask for more stack than its own frame needs, because nobody else will. gold and `ld.lld` see to that, and so does `npkld`. The start of the function is changed, behind an `endbr64` if there is one:

| Before | After |
| :--- | :--- |
| `64 48 3B 24 25 disp32` (`cmp %fs:disp32, %rsp`) | `F9` (`stc`), which the jump behind it takes for "too little", and a NOP of 8 bytes |
| `4C 8D 94 24 disp32`, `64 4C 3B 14 25` (`lea disp32(%rsp), %r10`, `cmp` with it), or the same with `%r11`: `9C` and `1C` | `disp32` − 0x4000, or minus the number in `--split-stack-adjust-size` |

And its calls of `__morestack` go to `__morestack_non_split`, which provides enough for ordinary code in libgcc, and ends the program in Nitpick's runtime. Names that begin with `__morestack` don't count as ordinary code.

It's an error (`NPKLD-REL-010`) if `__morestack_non_split` isn't defined, if the function has no direct call of `__morestack`, and if it begins in another way. The last one is only accepted if the object has the second mark; then the function stays as it is.

## 3. IFUNC

An IFUNC symbol **defined in the image** that something refers to gets a slot in `.got`, with an `R_X86_64_IRELATIVE` whose addend is the resolver's address. That fills it with the function that the resolver chose. The rest depends on the references:

| Reference | Leads to | Symbol in the tables |
| :--- | :--- | :--- |
| a call: `PLT32`, `PLTOFF64` | an entry in `.iplt`: `FF 25 slot`, padded to 16 bytes with NOPs, or one with `ENDBR64` (doc 03 §2.3) | as defined: an IFUNC at its resolver |
| a load from the GOT | the same slot, so the function itself | the same |
| any that needs an address now: `PC32`, `64`, `32` and their like | the entry, which is then the function's address everywhere. Loads from the GOT find it in a slot of their own. | a function at the entry, without a size, so that nobody takes the entry for the resolver |

One that a **program exports** always gets the address of the third row. The loader relocates libraries before the program and can't have a resolver of the program called at that time; glibc refuses to start such a program. The entry is only used later, when its slot has been filled.

An IFUNC **imported** from a library, or one that the loader may replace, is an ordinary import: `JUMP_SLOT` or `GLOB_DAT` against its name, and the loader calls the resolver.

| Output | Who applies `IRELATIVE` | Where |
| :--- | :--- | :--- |
| Static, position-dependent | the C library's start code, from `__rela_iplt_start` to `__rela_iplt_end` | `.rela.iplt` |
| Static PIE | the program's own relocation code, from `DT_RELA`; the two names are 0 | end of `.rela.dyn` |
| Dynamic, shared | the loader | end of `.rela.dyn` |

In one range, `RELATIVE` comes first, then the others, then those that make the loader call a resolver of this image, `IRELATIVE` last (doc 03 §2.4). That ordering is all that's promised. It says nothing about other libraries, about resolvers that call imported functions, or about `.rela.plt` after `.rela.dyn`.

Fixtures, each under glibc and, where it has IFUNC, musl: a resolver that counts its calls and must see 1; one that reads a relocated pointer; a static, a static PIE, a PIE and a shared case; a function pointer compared across two objects; a library that calls an IFUNC of the program.

## 4. Thread-local storage

`PT_TLS` starts at an address that's a multiple of its alignment. Then `TP(S) = (S − TLS) − align_up(memsz, align)`.

Every rewrite reads the whole instruction pair, checks each fixed byte, and otherwise stops with `NPKLD-TLS-002`. The relocation of the call to `__tls_get_addr` must be the next one, at the place given here, and it's used up: it makes no PLT entry and no reference. A static program without the C library's `__tls_get_addr` can therefore be linked.

| Pair in the input | Local in a program | Imported, in a program |
| :--- | :--- | :--- |
| GD: `66 48 8D 3D x` and `66 66 48 E8 y` (`PLT32`), or `66 48 FF 15 y` (`GOTPCRELX`) for `-fno-plt`; the field of `TLSGD` is 4 bytes in, that of the call 12 | `64 48 8B 04 25 00000000`, `48 81 C0 TP` | `64 48 8B 04 25 00000000`, `48 03 05 gottpoff` with a slot and `TPOFF64` |
| LD: `48 8D 3D x` and `E8 y` (12 bytes) | `66 66 66 64 48 8B 04 25 00000000` | the same: LD is always this module |
| LD: `48 8D 3D x` and `FF 15 y` (13 bytes) | the same with one more `66` | the same |
| GD of the large model: `48 8D 3D x`, then `48 B8 y` (`PLTOFF64`), `48 01 D8` or `4C 01 F8`, `FF D0` (22 bytes) | the two of GD, then `66 0F 1F 44 00 00` | the same with its two |
| LD of the large model: the same bytes | `66 66 66 66 2E 0F 1F 84 00 00000000`, then `64 48 8B 04 25 00000000` | the same |
| IE `mov`: `48/4C 8B /r` | `48/49 C7 C0+r TP` | stays |
| IE `add`: `48/4C 03 /r` | `48/49 81 C0+r TP` | stays |
| Descriptor, the load of its address: `48/4C 8D /r` with `GOTPC32_TLSDESC` | `48/49 C7 C0+r TP` | `48/4C 8B /r gottpoff` with a slot and `TPOFF64` |
| Descriptor, the call: `FF 10` with `TLSDESC_CALL` | `66 90` | `66 90` |
| APX, prefix REX2 (`CODE_4_…`): `D5 P` with `8B`, `03` or `8D /r` | `D5 P′ C7` or `81 C0+r TP`, where P′ is `08` and P's bits R4 and R3 as B4 and B3 | IE stays; the descriptor's `8D` becomes `8B` |
| APX, prefix EVEX (`CODE_6_GOTTPOFF`): `62 … 03 /r`, or `01 /r` with a third operand | `62 … 81 C0+r TP`, again with R's bits in the places of B's | stays |

- For IE and descriptors, the register's fourth bit is in REX.R and must go to REX.B: `4C 8B 25` (`r12`) becomes `49 C7 C4`. In EVEX all these bits are inverted, but B4.
- The large model's sequences are 22 bytes each. The GOT's address is in `rbx` or `r15`, which the `add` in the middle tells.
- A descriptor's two instructions may stand apart, with others between them, so each is checked by itself. Local-dynamic code with descriptors takes the one of `_TLS_MODULE_BASE_` and adds `DTPOFF32`s. In a program the base becomes 0 and the offsets count from the thread pointer, as with LD.
- **`DTPOFF32` and `DTPOFF64` go with LD.** If the output is a program, every LD in it is rewritten, so every `DTPOFF32` in code becomes `TP(S) + A`. In a shared output none is. In data and in debug sections `DTPOFF*` always stays the offset in the module: no instruction beside it has been rewritten.
- In a **shared** output: GD takes two GOT slots with `DTPMOD64` and `DTPOFF64` (for a symbol that isn't preemptible, `DTPMOD64` against symbol 0 and the offset written in the slot). LD takes one pair for the whole module, with `DTPMOD64` against symbol 0 and 0. IE takes a slot with `TPOFF64` and sets `DF_STATIC_TLS`; such a library can fail to load with `dlopen` when the C library has no static space left. A descriptor is two words with one `R_X86_64_TLSDESC`, in `.rela.dyn` and so filled when the library is loaded; for a symbol that isn't preemptible it's against symbol 0, with the offset in the module as addend. `TPOFF32` is an error (`NPKLD-TLS-003`).
- An absent weak variable has the offset 0 from the thread pointer where that has to be known now: in a static program, and with `TPOFF32` in any at a fixed address. Otherwise its slot is the loader's.
- A TLS symbol used by a relocation that isn't for TLS, or the other way round, is an error (`NPKLD-SYM-006`), except that `SIZE32` and `SIZE64` ask any symbol for its size.

Known answers, from GCC 13 objects linked by `ld.lld`: `mov def@gottpoff(%rip), %r12` with the variable at −4 becomes `49 C7 C4 FC FF FF FF`. The GD rows were seen with and without `-fno-plt`. `ld.lld` writes `lea` where this table has `add`, and both are right.
