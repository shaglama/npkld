# Linker scripts

npkld understands the language of GNU ld's linker scripts, including the default script that `ld --verbose` prints. Where GNU ld and ld.lld disagree about the meaning, npkld does what the GNU ld manual says; [DIFFERENCES.md](DIFFERENCES.md#linker-scripts) lists the cases.

- [How a script comes in](#how-a-script-comes-in)
- [An example](#an-example)
- [Adding to the usual layout](#adding-to-the-usual-layout)
- [Commands](#commands)
- [Files that a script names](#files-that-a-script-names)
- [Output sections](#output-sections)
- [Which input sections go where](#which-input-sections-go-where)
- [Expressions](#expressions)
- [Memory regions and load addresses](#memory-regions-and-load-addresses)
- [Overlays](#overlays)
- [Program headers](#program-headers)
- [What npkld adds](#what-npkld-adds)
- [Flat images](#flat-images)
- [The built-in script](#the-built-in-script)
- [Not supported](#not-supported)

## How a script comes in

- **`-T FILE`**. The option may be given several times, for instance once for the memory and once for the sections. All scripts count as one. The [files that a script names](#files-that-a-script-names) are inputs in the place where its `-T` stands, and options like `--whole-archive` count for them if they stand in front of it.
- **`--default-script=FILE`**, or `-dT FILE`, is for tools that call the linker: a `-T` that doesn't count if there is another one, unless that only adds to it [with `INSERT`](#adding-to-the-usual-layout).
- **Among the inputs**. A text file there is a script too: `libc.so` of glibc is one, which names the real libraries. Any statement of a `-T` script may stand in it, except `STARTUP`, which would come too late there. But `SECTIONS` only [adds to the layout](#adding-to-the-usual-layout).
- **`--defsym=NAME=EXPRESSION`** is an assignment at its place on the command line. Behind a `-T` it replaces what the script says about this symbol; in front of it, the script has the last word.
- **`-Ttext`, `-Tdata`, `-Tbss` and `--section-start`** use a [built-in script](#the-built-in-script) if no other has `SECTIONS`.

A script without `SECTIONS` leaves the layout alone. It can still define symbols, name the entry, or add inputs.

## An example

For a machine whose program is in ROM and copies its data to RAM:

```ld
ENTRY(_start)

MEMORY {
    ROM (rx) : ORIGIN = 0x100000, LENGTH = 512K
    RAM (rw) : ORIGIN = 0x800000, LENGTH = 1M
}

SECTIONS {
    .text : {
        KEEP(*(.text.boot))
        *(.text .text.*)
    } > ROM
    .rodata : { *(.rodata .rodata.*) } > ROM

    /* The data stands in ROM and is used in RAM. */
    .data : ALIGN(16) {
        data_start = .;
        *(.data .data.*)
        data_end = .;
    } > RAM AT> ROM
    data_in_rom = LOADADDR(.data);

    .bss (NOLOAD) : {
        bss_start = .;
        *(.bss .bss.* COMMON)
        . = ALIGN(16);
        bss_end = .;
    } > RAM

    stack_top = ORIGIN(RAM) + LENGTH(RAM);
    ASSERT(stack_top - bss_end >= 64K, "not enough room for the stack")

    /DISCARD/ : { *(.comment) *(.note.*) *(.eh_frame) }
}
```

`npkld -T rom.ld --oformat=binary -o rom.bin *.o` writes the bytes for the ROM, and `--print-memory-usage` says how full the regions are.

## Adding to the usual layout

A script with `SECTIONS` replaces the whole layout. If a program only needs one more section in a certain place, `INSERT` puts it there and leaves the rest as it is:

```ld
SECTIONS {
    .plugins : ALIGN(64) {
        plugins_start = .;
        KEEP(*(.plugins))
        plugins_end = .;
    }
}
INSERT AFTER .data;
```

`gcc main.o -Wl,-T,plugins.ld` links an ordinary program, with `.plugins` behind `.data`. `INSERT AFTER section` and `INSERT BEFORE section` move all statements of the script since the last `INSERT`, assignments included. The other sections come from a second script with `SECTIONS`, if there is one, or that of `--default-script`, or else from the [built-in script](#the-built-in-script), which has all the usual names. A name that is in neither is an error (`NPKLD-SCR-019`).

- The input sections that the script names go where it says, even if the other layout would take them too.
- `AFTER` leaves the symbols that mark the end of a section with it. `_edata` and `__bss_start` count what stands behind `.data`.
- In an object made with `-r`, places have no meaning, and `INSERT` has no effect.

The `SECTIONS` of a script *among the inputs*, without `-T`, are added behind all others, `.bss` included. This is of use for very large data that must not stand between code and its variables. As it may also be a forgotten `-T`, there is a warning (`NPKLD-SCR-020`).

### Only the start of a section

`--section-ordering-file=FILE` leaves the layout as it is and only says what comes first in some of the output sections:

```
.text : {
    *(.text.hot_loop .text.hot_loop_helper)
    parser.o(.text.*)
}
.data : { *(.data.counters) }
```

The file has what could stand inside of `SECTIONS`, but of each output section only its name and [what stands in it](#output-sections): no address, no region, no header. A section that isn't in the layout is an error (`NPKLD-SCR-019`), and anything else than a name is `NPKLD-SCR-002`. The layout is that of the `-T` scripts, or else the [built-in script](#the-built-in-script). Its own statements follow, and take what is left. If an output section further up in the layout takes a section too, that one gets it.

For a list of functions, [`--symbol-ordering-file`](OPTIONS.md#the-order-of-sections) is easier to write.

## Commands

These stand outside of all braces:

| Command | Meaning |
|---|---|
| `SECTIONS { ... }` | The output sections, in their order. It may occur several times. |
| `INSERT AFTER section`, `INSERT BEFORE section` | Move all statements so far [into another layout](#adding-to-the-usual-layout). |
| `MEMORY { ... }` | [Regions of memory](#memory-regions-and-load-addresses). |
| `REGION_ALIAS(name, region)` | Another name for a region. |
| `PHDRS { ... }` | [Program headers](#program-headers). |
| `ENTRY(symbol)` | Where the program starts. `-e` counts more. |
| `EXTERN(symbol ...)` | Like `-u`. |
| `INPUT(file ...)`, `GROUP(file ...)` | More [inputs](#files-that-a-script-names): files, `-lNAME` or `-l:FILE`. `AS_NEEDED(...)` inside is like `--as-needed`. |
| `STARTUP(file)` | An input that comes before all others. There can be one. |
| `TARGET(name)` | Like `-b`: with `binary`, the next files are data, up to the next `TARGET` or `-b`; `elf64-x86-64` or `default` ends that. In a `-T` script without `OUTPUT_FORMAT`, the last one is the format of the output too. |
| `INCLUDE file` | The statements of another file. It may also stand in braces. Up to 16 deep. |
| `SEARCH_DIR(dir)` | Like `-L`. `-nostdlib` turns it off. |
| `OUTPUT(file)` | Like `-o`, which counts more. |
| `OUTPUT_FORMAT(name)` | `elf64-x86-64`, or `binary` for a [flat image](#flat-images). `--oformat` counts more. |
| `OUTPUT_ARCH(name)` | It has to be some x86. |
| `ASSERT(expression, "text")` | An error with this text if the value is 0. |
| `symbol = expression;` | Define a symbol. The operators of C that combine with `=` work too: `+=`, `-=`, `*=`, `/=`, `<<=`, `>>=`, `&=`, `\|=`, `^=`. |
| `PROVIDE(symbol = expression)` | Define it only if something refers to it and nothing else defines it. |
| `HIDDEN(symbol = expression)`, `PROVIDE_HIDDEN(...)` | The same, but don't export it. |
| `VERSION { ... }` | What a [version script](OPTIONS.md#version-scripts) has in it, for a library. |
| `NOCROSSREFS(section ...)` | It's an error (`NPKLD-SCR-021`) if one of these output sections refers to another one of them, for instance because they are never in memory together. |
| `NOCROSSREFS_TO(section other ...)` | The same if one of the others refers to the first. |
| `FORCE_GROUP_ALLOCATION` | Like `--force-group-allocation`: with `-r`, section groups end. |
| `FORCE_COMMON_ALLOCATION` | Like `-d`, allocate common symbols even in a relocatable link (`-r`). |
| `INHIBIT_COMMON_ALLOCATION` | Like `--no-define-common`: a library leaves its common symbols to the program. |

`LD_FEATURE` is accepted and does nothing.

## Files that a script names

`INPUT`, `GROUP` and `STARTUP` add inputs, and so does a file that stands in front of the brackets of an [input section description](#which-input-sections-go-where) and has no wildcards, unless some input has this name: with `boot.o(.text)` in a script, `boot.o` need not be on the command line. If there is no such file, that's an error (`NPKLD-CLI-004`).

A relative name is looked up in several places, one after the other:

| Named by | Places |
|---|---|
| `INPUT`, `GROUP`, `STARTUP` | beside the script, the current directory, the `-L` directories |
| `INCLUDE`, patterns | the current directory, the `-L` directories, beside the script |

For a script inside `--sysroot=DIR`, npkld tries an absolute input path under `DIR` first, then at its original location. For example, `INPUT(/lib/start.o)` in `/sdk/app.ld` with `--sysroot=/sdk` tries `/sdk/lib/start.o` first. A script in `/sdk2` uses `/lib/start.o` directly. An input beginning with `=` or `$SYSROOT` explicitly selects the sysroot from any script.

## Output sections

```
name [address] [(type)] : [AT(address)] [ALIGN(n)] [SUBALIGN(n)] [constraint] {
    statements
} [> region] [AT> region] [:header ...] [= fill]
```

| Part | Meaning |
|---|---|
| `address` | Where the section starts. Without it, the section follows the one before, aligned as its contents need. A given address isn't changed; if it isn't aligned, there is a warning. |
| `(NOLOAD)` | It has an address, but the file has no contents for it. |
| `(INFO)`, `(COPY)`, `(DSECT)`, `(OVERLAY)` | It isn't loaded at all. |
| `(READONLY)`, `(TYPE = type)` | Change its flags or its type: `SHT_PROGBITS`, `SHT_NOTE`, `SHT_NOBITS`, `SHT_INIT_ARRAY`, `SHT_FINI_ARRAY`, `SHT_PREINIT_ARRAY`, or a number. |
| `AT(address)` | Its load address. |
| `ALIGN(n)` | Align its start, even if there is an address. |
| `SUBALIGN(n)` | Align each input section in it like this instead of as it asks for. |
| `ALIGN_WITH_INPUT` | Accepted. |
| `ONLY_IF_RO`, `ONLY_IF_RW` | Use this description only if all input sections are read-only, or all are writable. |
| `> region`, `AT> region` | Take the address, or the load address, from a [region](#memory-regions-and-load-addresses). |
| `:header` | Put it, and the sections behind it, into these [program headers](#program-headers). |
| `= fill` | What stands in gaps. |

In the braces may stand:

| Statement | Meaning |
|---|---|
| `file(section ...)` | [Input sections](#which-input-sections-go-where). |
| `KEEP(file(section ...))` | The same, and `--gc-sections` doesn't take them. |
| `BYTE(x)`, `SHORT(x)`, `LONG(x)`, `QUAD(x)`, `SQUAD(x)` | A number of 1, 2, 4 or 8 bytes. |
| `ASCIZ "text"` | The text, and a zero byte behind it. `\n`, `\r` and `\t` work as in C, and so do up to three octal digits behind a backslash. |
| `LINKER_VERSION` | npkld's name and version, and a zero byte behind it, if `--enable-linker-version` is given. |
| `FILL(fill)` | What stands in gaps from here on. |
| assignments, `ASSERT`, `INCLUDE` | As above. |

`CONSTRUCTORS` and `CREATE_OBJECT_SYMBOLS` are accepted and do nothing.

A fill of the form `0x90CC` is a sequence of bytes that is repeated; any other expression gives four bytes. Without a fill, gaps in code hold `INT3` (NOPs in `.init` and `.fini`, through which control runs) and gaps in data hold zeros.

A section without contents is left out, unless the script gives it data or moves `.` in it. Symbols that are defined in it get their values all the same. `/DISCARD/` throws its input sections away, together with those that describe them (`SHF_LINK_ORDER`). What refers to them is an error (`NPKLD-REL-009`), as is discarding a section that the output can't do without.

## Which input sections go where

`file(section ...)` takes the sections whose file and name fit the patterns, in the order of the inputs. The first statement in the script that fits a section gets it. Sections that describe others, such as Clang's lists of patchable functions, stand in the order of what they describe (`SHF_LINK_ORDER`).

- `*`, `?`, `[a-z]` and `[!a-z]` are patterns, also in quotes, which let a name have blanks. A backslash makes the next character stand for itself. A lone file name takes all its sections.
- A file is compared with its path as it is on the command line, and a member of an archive with its own name. So `*boot.o(.text)` finds both `build/boot.o` and a member `boot.o`. A file that a script names has that name too, wherever it was found.
- `archive.a:member.o` means a member, `archive.a:` all of them, and `:file.o` a file that isn't in an archive. All three parts can have wildcards. `archive.a(.text)` without them stands for all members too, but `*archive.a(.text)` is only for files with such a name.
- `COMMON` selects ordinary common symbols and `LARGE_COMMON` selects large ones. To place thread-local commons declared with the assembler's `.tls_common`, use `.tbss : { *(.tbss .tbss.*) *(.tcommon) }`.
- `EXCLUDE_FILE(pattern ...)` in front of a section's pattern leaves out these files for that pattern. In front of the file's pattern it counts for all patterns in the brackets. Here `*archive.a` leaves out all members.
- `INPUT_SECTION_FLAGS(flags)` in front of the file takes only sections with these flags. `INPUT_SECTION_FLAGS(SHF_ALLOC & !SHF_WRITE) *(*)` stands for all that is loaded and can't be written. The flags are `SHF_WRITE`, `SHF_ALLOC`, `SHF_EXECINSTR`, `SHF_MERGE`, `SHF_STRINGS`, `SHF_INFO_LINK`, `SHF_LINK_ORDER`, `SHF_GROUP`, `SHF_TLS`, `SHF_COMPRESSED`, `SHF_EXCLUDE`, `SHF_GNU_RETAIN`, `SHF_X86_64_LARGE`, and numbers.
- `SORT_BY_NAME`, or `SORT`, `SORT_BY_ALIGNMENT` and `SORT_BY_INIT_PRIORITY` sort what a pattern takes. They may be nested once: the inner one sorts what the outer one leaves equal. If several patterns in the brackets have the same `SORT`, all that they take is sorted together. What has no `SORT`, or `SORT_NONE`, stands behind that.
- `--sort-section=name` or `--sort-section=alignment` on the command line sorts what a pattern without `SORT` takes, and what a single `SORT_BY_NAME` or `SORT_BY_ALIGNMENT` leaves equal. Everything else stays as the script says. `SORT_NONE` is for sections that have to keep the order of the inputs even then, such as `.init`.
- `REVERSE` around a `SORT`, or in its brackets, turns the order around, as in `*(REVERSE(SORT_BY_INIT_PRIORITY(.stop.*)))`. By itself it sorts by name, beginning with the last one. There is none for alignments.
- `SORT(file)(section ...)` goes through the files by their names, and `REVERSE(file)(section ...)` begins with the last one. The members of an archive stand where the archive does, by their own names. In each file the brackets say what comes first.
- `.ctors` and `.dtors` are the older forms of `.init_array` and `.fini_array`. If the script puts them into those, they are turned around, so that all runs in the right order. Anywhere else they stay as they are.

Sections that nothing takes are *orphans*. They are placed behind the last section of their kind (code, constants, thread-local data, data, or data without contents) under their own name. Large data of the medium code model, such as `.ldata`, goes behind everything else. `--orphan-handling` can warn about them, refuse them or throw them away.

## Expressions

Numbers are decimal, hexadecimal (`0x10`) or octal (`010`), and may end in `K`, `M` or `G`. All values have 64 bits. The operators are those of C with their precedence, `?:` included; `/` and `%` count with signs, as in GNU ld.

`.` is the address at which the next thing goes. In an output section, it counts from the start of the section, so `. = 0x40;` moves to its 65th byte. Assigning to it leaves a gap; it can't go backwards.

Symbols that are defined inside an output section belong to it and move with it. Outside, a symbol defined through `.` belongs to the section before it, and one that is just a number stays that number wherever the program is loaded. `ABSOLUTE` makes a number out of an address.

| Function | Value |
|---|---|
| `ADDR(section)`, `LOADADDR(section)` | Its address, or its load address. |
| `SIZEOF(section)`, `ALIGNOF(section)` | Its size, or its alignment; 0 if there is no such section. `ALIGNOF(NEXT_SECTION)` asks for the next one that exists. |
| `ORIGIN(region)`, `LENGTH(region)` | Where a memory region starts, and its length. |
| `DEFINED(symbol)` | 1 if the symbol is defined, else 0. |
| `ALIGN(n)`, `ALIGN(x, n)` | `.`, or `x`, rounded up to a multiple of `n`. `BLOCK(n)` and `NEXT(n)` are older forms of the first. |
| `MAX(a, b)`, `MIN(a, b)`, `LOG2CEIL(x)` | What they say. |
| `ABSOLUTE(x)` | `x` as a plain number. |
| `CONSTANT(MAXPAGESIZE)`, `CONSTANT(COMMONPAGESIZE)` | The sizes given with `-z max-page-size` and `-z common-page-size`, both 4096 by default. The second is never above the first. |
| `SIZEOF_HEADERS` | The size of the ELF header and the program headers. |
| `SEGMENT_START(name, x)` | The address that `-Ttext-segment`, `-Ttext`, `-Tdata` or `-Tbss` gives for `text-segment`, `text`, `data` or `bss`, otherwise `x`. |
| `DATA_SEGMENT_ALIGN(m, c)`, `DATA_SEGMENT_RELRO_END(o, x)`, `DATA_SEGMENT_END(x)` | They mark what becomes read-only once the program has started; see [below](#what-npkld-adds). |
| `ASSERT(x, "text")` | `x`, or an error if it is 0. |

An expression may speak of what stands further down: npkld goes over the script until nothing changes any more, up to 16 times. If it never settles, that's an error (`NPKLD-SCR-013`).

An assignment replaces the definition of an object, and the last of several assignments counts.

## Memory regions and load addresses

```
MEMORY {
    name (attributes) : ORIGIN = expression, LENGTH = expression
}
```

`org`, `o`, `len` and `l` are short for the two words. A section goes into the region that `>` names. If it names none but there are regions, the first one whose attributes fit takes it: `r` for read-only, `w` for writable, `x` for code, `a`, `i` and `l` for anything loaded, and `!` in front of those that must not apply. Without such a region, that's an error (`NPKLD-SCR-015`), except for empty sections like the `.data` and `.bss` that an assembler adds to every object. A section that sticks out of its region is one too (`NPKLD-SCR-008`), and the message says by how much.

Every region remembers how far it is filled, so sections can alternate between regions. The load address of a section, which is where a boot loader finds its contents, is

1. the value of `AT(...)`,
2. the next free place in the region that `AT>` names, aligned as the section needs,
3. as far from the address as for the section before, if both are in the same region, that one had no `AT>` and the addresses don't go back, or
4. the address itself.

## Overlays

If there's too little memory for all of a program, several parts of it can use the same addresses, one after the other. `OVERLAY` describes such sections. It stands among the others in `SECTIONS`:

```
OVERLAY [address] : [NOCROSSREFS] [AT(address)] [SUBALIGN(n)] {
    name { statements } [:header ...] [= fill]
    ...
} [> region] [AT> region] [:header ...] [= fill]
```

All of its sections begin at one address, and are loaded one directly behind the other. Without an address, that's the next free one, aligned for the first section. `.` goes on behind the longest section, and only that one counts for the region. What stands behind the last brace is for all sections that don't say something else.

For each section there are two symbols if something refers to them: `__load_start_NAME` and `__load_stop_NAME` tell where it's loaded, and where that ends. What C doesn't allow in names is left out of `NAME`. With these, a program brings a section to the place where it's used:

```ld
MEMORY {
    ROM (rx) : ORIGIN = 0x100000, LENGTH = 512K
    RAM (rw) : ORIGIN = 0x800000, LENGTH = 64K
}

SECTIONS {
    .text : { *(.text .text.*) *(.rodata .rodata.*) } > ROM
    OVERLAY : NOCROSSREFS {
        .menu { *(.menu) }
        .game { *(.game) }
    } > RAM AT> ROM
    stage = ADDR(.menu);
    .data : { *(.data .data.*) } > RAM AT> ROM
    .bss : { *(.bss .bss.* COMMON) } > RAM
}
```

```c
extern char __load_start_game[], __load_stop_game[], stage[];

memcpy(stage, __load_start_game, __load_stop_game - __load_start_game);
```

`NOCROSSREFS` makes sure that no section of the overlay refers to another one, which isn't there at that time. Nothing else gets between its sections: orphans go behind all of them, and `INSERT` beside one of them means beside all.

## Program headers

Without `PHDRS`, npkld makes the headers. It takes the sections in the order of their addresses, which needn't be that of the script. A new load begins where the distance to the load address changes, and on another page also where the permissions change, where contents follow a section without contents, or where a whole page would be unused. Sections with different permissions *on one page* share a load. If this makes a load both writable and executable, there is a warning (`NPKLD-LAY-004`); an `ALIGN(CONSTANT(MAXPAGESIZE))` between them helps. With `-N` permissions don't count: every load is writable and executable, without a warning.

The ELF header and the program headers are part of the first load if there is room for them in front of its first section, which `. = 0x400000 + SIZEOF_HEADERS` provides. Without them in memory, a dynamic program can't work, but a static one can.

With `PHDRS`, the output has just the headers that are listed:

```ld
PHDRS {
    headers PT_PHDR PHDRS;
    text PT_LOAD FILEHDR PHDRS;
    data PT_LOAD FLAGS(6);
    stack PT_GNU_STACK FLAGS(6);
}

SECTIONS {
    . = 0x400000 + SIZEOF_HEADERS;
    .text : { *(.text .text.*) } :text
    .rodata : { *(.rodata .rodata.*) }
    . = ALIGN(CONSTANT(MAXPAGESIZE));
    .data : { *(.data .data.*) } :data
    .bss : { *(.bss .bss.* COMMON) }
}
```

A `:name` behind an output section puts it into this header, and the following sections as well until the next one. A section can be in several headers, but only in one `PT_LOAD`, and `:NONE` stands for none. A `PT_LOAD` goes from the lowest to the highest address of its sections, and no others may stand between them. But if they're not all equally far from their load addresses, as in an [overlay](#overlays), one header can't be right for both. Then it goes by the load addresses, and so does the place of the sections in the file. `FILEHDR` and `PHDRS` put the ELF header and the table of headers in front of the first section of a load; `AT(address)` sets its load address, and `FLAGS(n)` its permissions: 4 to read, 2 to write, 1 to execute.

The types are `PT_LOAD`, `PT_PHDR`, `PT_INTERP`, `PT_DYNAMIC`, `PT_TLS`, `PT_NOTE`, `PT_GNU_STACK`, `PT_GNU_RELRO`, `PT_GNU_EH_FRAME`, `PT_GNU_PROPERTY`, `PT_SHLIB`, `PT_NULL`, or a number. A dynamic program needs a `PT_INTERP` for `.interp` and a `PT_DYNAMIC` for `.dynamic`, thread-local variables need a `PT_TLS` for `.tdata` and `.tbss`, and exceptions a `PT_GNU_EH_FRAME` for `.eh_frame_hdr`.

## What npkld adds

The sections that the linker makes itself can be placed like input sections: `.got`, `.got.plt`, `.plt`, `.plt.got`, `.plt.sec`, `.iplt`, `.rela.dyn`, `.rela.plt`, `.rela.iplt`, `.relr.dyn`, `.dynsym`, `.dynstr`, `.gnu.hash`, `.hash`, `.gnu.version`, `.gnu.version_d`, `.gnu.version_r`, `.dynamic`, `.interp`, `.eh_frame`, `.eh_frame_hdr`, `.note.gnu.build-id`, `.note.gnu.property` and `.note.package`. Those that the script doesn't mention are orphans.

- The unwind table `.eh_frame` is built anew even if the script renames it. `.eh_frame_hdr`, by which it's searched, needs `--eh-frame-hdr`, which GCC and Clang pass.
- Protection of relocated data (`PT_GNU_RELRO`) needs `DATA_SEGMENT_ALIGN` and `DATA_SEGMENT_RELRO_END` in the script, as it is there that everything is arranged on pages. The built-in script and GNU ld's have them.
- A script with `SECTIONS` has to define `etext`, `edata`, `end` and `__bss_start` itself if something needs them. The [other names](OPTIONS.md#names-that-npkld-defines) are there with a script too.
- Instructions that load an address from the GOT are shortened with scripts too. Should code and data turn out to be more than 2 GiB apart, npkld links once more without that.

## Flat images

`--oformat=binary`, or `OUTPUT_FORMAT(binary)`, writes the bytes of the image without headers. The first byte is that of the lowest load address of a section with contents, and gaps are zeros. Sections without contents, such as `.bss`, aren't in the file and don't make it longer; whoever loads the image has to clear them.

This works with a script, with `-Ttext=0x7c00` for a boot sector, and with neither. Only objects and archives can be linked this way. An image may have up to 1 GiB (`NPKLD-LAY-002`).

## The built-in script

`-Ttext` and its like can't use npkld's normal layout, in which constants come before the code, and `INSERT` needs a script to insert into. They use a script in the order of GNU ld's: headers and tables for the loader, code, constants, thread-local data, arrays of constructors, relocated data, data, data without contents, and the large data of the medium code model. Only `.text` is the first section with code, so that `-Ttext=0x401000` doesn't collide with stubs in front of it. With `-n` and `-N` nothing in it is aligned to pages, so `-N -Ttext=0x7c00` puts constants and data right behind the code.

If the options leave no room for the headers in front of the sections, or put a section below the usual address, the headers get a page of their own below everything else, but not below 0x10000, where Linux maps nothing.

## Not supported

These are refused by name (`NPKLD-SCR-003`): `ASCII` and `SPECIAL`.

No manual describes them. GNU ld takes `ASCII` for the name of a file, and does nothing when an output section is `SPECIAL`. For texts there is `ASCIZ`.
