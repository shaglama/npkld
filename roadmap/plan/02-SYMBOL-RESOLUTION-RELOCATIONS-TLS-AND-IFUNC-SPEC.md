# 02 — Symbols, Relocations, IFUNC & TLS

## 1. Symbols

### 1.1 What's kept for each name

One rank can't hold what's known about a name: a weak reference and then a strong one must still take an archive member, and a definition from a library mustn't be forgotten because a reference follows. So a symbol has separate parts, and each new mention changes only its own.

| Part | Values |
| :--- | :--- |
| `refs` | flags: strong from an object, weak from an object, from a shared library |
| `def` | none, shared, weak, common, strong; with file, section, value, size, type, version |
| `candidate` | none, or the first archive member that has the name |
| `visibility` | the strictest of all mentions in objects |
| `export` | whether the output must export it (referred to by a library, `-E`, a dynamic list, or a shared output) |

### 1.2 Rules for `def`

Rows are what's there, columns what comes.

| | none | shared | weak | common | strong |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **none** | – | take | take | take | take |
| **shared** | keep | keep the first | take | take | take |
| **weak** | keep | keep | keep the first | take | take |
| **common** | keep | keep | keep | merge: larger size, larger alignment | take |
| **strong** | keep | keep | keep | keep | error `NPKLD-SYM-001`, with both places |

After every mention: if `refs` has a strong one, `def` is none and there's a `candidate`, the member is taken. A shared definition satisfies a reference, so no member is taken for it afterwards; a member that was taken earlier stays. A common definition doesn't take a member that has a real one (`ld.lld` may do so for Fortran; it's a listed difference).

The table is 5 × 5, and its fixtures are all 25 pairs. The order matters across three mentions, so there are also the triples of {weak reference, strong reference, candidate, shared, weak, strong} in every order, 216 of them, with the answers worked out from the rules above by a separate small program and compared with `ld.lld`.

### 1.3 What's undefined at the end

- A strong reference with no definition is an error, or in a shared output is left to the loader unless `-z defs`.
- A weak reference with no definition has the value 0 in a static output. In a dynamic one it stays in `.dynsym` if it needs a dynamic relocation, since a library loaded at run time may have it, and is 0 otherwise. A weak reference bound to a shared definition is an ordinary import.
- "Not defined", "defined as absolute 0" and "at address 0" are three different things in the table and in `-Map`.

### 1.4 Visibility and replacement

A symbol is **preemptible** if it's exported from a shared output with default visibility and no `-Bsymbolic`, or if its definition is in a shared library. Hidden and internal symbols are never exported. A protected one is exported and not preemptible.

### 1.5 Data copied into the program, and function addresses

Only for a position-dependent or PIE **program**, never for a shared output:

- **Copy** (`R_X86_64_COPY`): when a relocation that can't go through the GOT refers to an `STT_OBJECT` of a library. The object must have a size and default visibility: a protected one is an error, because the library would go on using its own. The space has the smallest alignment of the library's section and the symbol's own address, and stands in `.bss.rel.ro` if that section isn't writable, otherwise in `.bss`. Every other name the library has at the same section and value, in whatever version, is bound to the copy and exported, so both names stay one variable. `-z nocopyreloc` makes it an error.
- **One address for a function**: when a position-dependent program takes the address of a library's function without the GOT, that address is its PLT entry, and `.dynsym` has it with section 0 and this value, so that the library compares equal. A GOT load needs none of it.
- IFUNC symbols of a library get neither: their address comes from the GOT.

Fixtures: a library and a program that write through both names of one variable and read each other's value; one function pointer compared in both.

### 1.6 Names the linker makes

Made only when referred to and not defined by an object. Hidden, except where the table says otherwise.

| Name | Value |
| :--- | :--- |
| `__ehdr_start`, `__executable_start` | start of the image |
| `_DYNAMIC` | `.dynamic`, only with one |
| `_GLOBAL_OFFSET_TABLE_` | start of `.got.plt` |
| `__preinit_array_start/_end`, `__init_array_start/_end`, `__fini_array_start/_end` | ends of those sections; both 0 when there is none |
| `__rela_iplt_start/_end` | `.rela.iplt`, only in a static position-dependent program; otherwise left undefined and weak, so 0 |
| `etext`, `edata`, `end` and their forms with `_`, `__bss_start` | ends of the code, of the data with contents, of everything; start of `.bss` |
| `__dso_handle` | start of the image |
| `__start_NAME`, `__stop_NAME` | ends of output section NAME, if it's a C identifier; protected |

They get their values after layout, except that whether they exist is known before.

## 2. Relocations

The reference is the x86-64 psABI; `docs/PINS.md` names its version and date.

`S` symbol, `A` addend, `P` place, `G` offset of the symbol's GOT slot from `GOT`, `GOT` = `_GLOBAL_OFFSET_TABLE_`, `L` its PLT entry, `Z` size, `TLS` start of the TLS image, `TP(S)` as in §4.

**Link-time addresses and load bias.** Every address here is one in the image as linked, whose base is 0x400000 for a position-dependent program and 0 for the rest. The loader adds its bias when it applies a `RELATIVE` relocation, whose addend is the link-time `S + A`. `npkld` never adds a bias.

### 2.1 Accepted in input: 25 types

| Type | Bytes | Value | Must fit |
| :--- | :---: | :--- | :--- |
| `NONE` 0 | 0 | – | – |
| `64` 1 | 8 | S+A | – |
| `PC32` 2 | 4 | S+A−P | signed |
| `PLT32` 4 | 4 | L+A−P, or S+A−P if S isn't preemptible and isn't an IFUNC | signed |
| `GOTPCREL` 9 | 4 | G+GOT+A−P | signed |
| `32` 10 | 4 | S+A | unsigned |
| `32S` 11 | 4 | S+A | signed |
| `16` 12, `8` 14 | 2, 1 | S+A | signed or unsigned |
| `PC16` 13, `PC8` 15 | 2, 1 | S+A−P | signed |
| `DTPOFF64` 17 | 8 | S+A−TLS | debug sections, and the relaxed LD of §4 |
| `TLSGD` 19, `TLSLD` 20 | 4 | §4 | signed |
| `DTPOFF32` 21 | 4 | S+A−TLS | signed |
| `GOTTPOFF` 22 | 4 | §4 | signed |
| `TPOFF32` 23 | 4 | TP(S)+A | signed; programs only |
| `PC64` 24 | 8 | S+A−P | – |
| `GOTOFF64` 25 | 8 | S+A−GOT | – |
| `GOTPC32` 26, `GOTPC64` 29 | 4, 8 | GOT+A−P | signed for 26 |
| `SIZE32` 32, `SIZE64` 33 | 4, 8 | Z+A | unsigned for 32 |
| `GOTPCRELX` 41, `REX_GOTPCRELX` 42 | 4 | as 9, or §2.3 | signed |

**Refused by name:** those that only a loader reads (`COPY` 5, `GLOB_DAT` 6, `JUMP_SLOT` 7, `RELATIVE` 8, `DTPMOD64` 16, `TPOFF64` 18, `IRELATIVE` 37, `RELATIVE64` 38), those of the large code model (`GOT32` 3, `GOT64` 27, `GOTPCREL64` 28, `GOTPLT64` 30, `PLTOFF64` 31), TLS descriptors (34, 35, 36), 39 and 40, which are reserved, and every number above 42, such as those for APX. That's all 43 numbers from 0 to 42: 25 accepted, 16 refused, 2 reserved.

Each accepted type has a fixture with bytes worked out by hand at its smallest and largest value, and one past each end that must give `NPKLD-REL-004` with symbol, place and value.

### 2.2 What needs the loader

| Field | Static program | PIE, static PIE | Shared |
| :--- | :--- | :--- | :--- |
| `64` to an address in the image | value | `RELATIVE` | `RELATIVE`, or `64` against the symbol if it's preemptible |
| `64` to an absolute symbol | value | value | value, or `64` if preemptible |
| `64` to a library's symbol | – | `64`, or §1.5 | `64` |
| `32`, `32S`, `16`, `8` to an address | value | error: suggests `-fPIE` | error: suggests `-fPIC` |
| `PC32` to a library's symbol, or a preemptible one | – | §1.5, or the PLT for a call | error: suggests `-fPIC` |

A dynamic relocation in a section that isn't writable is an error (`-z text` is always on).

### 2.3 Loads from the GOT that needn't be

For 41 and 42 with addend −4, and only if the instruction is one of these:

| Before | After |
| :--- | :--- |
| `[REX.W] 8B /r`, ModR/M `mod=00 rm=101` (`mov`) | `8D` (`lea`), field S−P−4 |
| `FF 15` (`call *`) | `67 E8`, field S−P−4 |
| `FF 25` (`jmp *`) | `E9` one byte earlier, field S−P−3, then `90` |

The bytes read must lie in the section, and the ModR/M byte is checked. A 32-bit `mov` without REX.W is allowed only in the static program. The symbol must be defined in the image, not preemptible, not an IFUNC, not absolute and not an undefined weak one. In any other case the load and its slot stay.

**When it's decided.** Slots change sizes, and sizes change addresses. So it's decided once, before layout, by a bound that needs no addresses: if all allocated sections with their alignments and headers come to less than 2³¹ − 2²⁰ bytes, then every distance in the image fits, and all eligible loads are changed. If not, or with `-T`, none is. The range check in the writer is still there; if it ever fails for a changed load, that's a defect in `npkld` (exit 3) and not a wrong program.

A slot is made if any reference still needs it. So a symbol with one changed load and one plain `GOTPCREL` keeps its slot.

## 3. IFUNC

An IFUNC symbol **defined in the image** gets a slot in `.got.plt` (or `.got` with `-z now`), an entry `FF 25 slot` padded to 16 bytes in `.iplt`, and an `R_X86_64_IRELATIVE` for the slot with the resolver's address as addend. Calls go to the entry. If its address is taken in a position-dependent program, that's the entry's address everywhere. A PIE or shared image loads the slot.

An IFUNC **imported** from a library is an ordinary import: `JUMP_SLOT` or `GLOB_DAT` against its name, and the loader calls the resolver.

| Output | Who applies `IRELATIVE` | Where |
| :--- | :--- | :--- |
| Static, position-dependent | the C library's start code, from `__rela_iplt_start` to `__rela_iplt_end` | `.rela.iplt` |
| Static PIE | the program's own relocation code, from `DT_RELA` or `DT_JMPREL`; the two names are 0 | end of `.rela.dyn` |
| Dynamic, shared | the loader | end of `.rela.dyn` |

In one range, `RELATIVE` comes first, then the others, then `IRELATIVE`. That ordering is all that's promised. It says nothing about other libraries, about resolvers that call imported functions, or about `.rela.plt` after `.rela.dyn`.

Fixtures, each under glibc and, where it has IFUNC, musl: a resolver that counts its calls and must see 1; one that reads a relocated pointer; a static, a static PIE, a PIE and a shared case; a function pointer compared across two objects.

## 4. Thread-local storage

`PT_TLS` starts at an address that's a multiple of its alignment. Then `TP(S) = (S − TLS) − align_up(memsz, align)`.

Every rewrite reads the whole instruction pair, checks each fixed byte, and otherwise stops with `NPKLD-TLS-002`. The relocation of the call to `__tls_get_addr` must be the next one, at the place given here, and it's used up: it makes no PLT entry and no reference.

| Pair in the input | Local in a program | Imported, in a program |
| :--- | :--- | :--- |
| GD: `66 48 8D 3D x` and `66 66 48 E8 y` (`PLT32`), or `66 48 FF 15 y` (`GOTPCRELX`) for `-fno-plt`; the field of `TLSGD` is 4 bytes in, that of the call 12 | `64 48 8B 04 25 00000000`, `48 81 C0 TP` | `64 48 8B 04 25 00000000`, `48 03 05 gottpoff` with a slot and `TPOFF64` |
| LD: `48 8D 3D x` and `E8 y` (12 bytes) | `66 66 66 64 48 8B 04 25 00000000` | the same: LD is always this module |
| LD: `48 8D 3D x` and `FF 15 y` (13 bytes) | the same with one more `66` | the same |
| IE `mov`: `48/4C 8B /r` | `48/49 C7 C0+r TP` | stays |
| IE `add`: `48/4C 03 /r` | `48/49 81 C0+r TP` | stays |

- For IE, the register's fourth bit is in REX.R and must go to REX.B: `4C 8B 25` (`r12`) becomes `49 C7 C4`.
- **`DTPOFF32` and `DTPOFF64` go with LD.** If the output is a program, every LD in it is rewritten, so every `DTPOFF32` in code becomes `TP(S) + A`. In a shared output none is. In debug sections `DTPOFF*` always stays the offset in the module.
- In a **shared** output: GD takes two GOT slots with `DTPMOD64` and `DTPOFF64` (for a symbol that isn't preemptible, `DTPMOD64` against symbol 0 and the offset written in the slot). LD takes one pair for the whole module, with `DTPMOD64` against symbol 0 and 0. IE takes a slot with `TPOFF64` and sets `DF_STATIC_TLS`; such a library can fail to load with `dlopen` when the C library has no static space left. `TPOFF32` is an error.
- A TLS symbol used by a relocation that isn't for TLS, or the other way round, is an error.

Known answers, from GCC 13 objects linked by `ld.lld`: `mov def@gottpoff(%rip), %r12` with the variable at −4 becomes `49 C7 C4 FC FF FF FF`. The GD rows were seen with and without `-fno-plt`. `ld.lld` writes `lea` where this table has `add`, and both are right.
