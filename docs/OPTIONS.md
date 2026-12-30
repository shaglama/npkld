# Options

This page lists npkld's options, including the GNU ld and ld.lld options it [accepts without effect](#accepted-without-effect) or [refuses](#refused). See [DIFFERENCES.md](DIFFERENCES.md) for compatibility notes.

`tests/check_docs.py` compares this page with the option parser in [`src/driver/`](../src/driver), so neither has an option that the other lacks.

- [How options are written](#how-options-are-written)
- [The kind of output](#the-kind-of-output)
- [Inputs](#inputs)
- [Symbols](#symbols)
- [Exports and shared libraries](#exports-and-shared-libraries)
- [Addresses and layout](#addresses-and-layout)
- [The order of sections](#the-order-of-sections)
- [What is left out or compressed](#what-is-left-out-or-compressed)
- [Link-time optimization](#link-time-optimization)
- [Errors and warnings](#errors-and-warnings)
- [Reports](#reports)
- [Keywords of -z](#keywords-of--z)
- [Accepted without effect](#accepted-without-effect)
- [Refused](#refused)

## How options are written

- One dash or two make no difference: `-soname X` is `--soname X`. The exception is what begins with an `o`, because `-oformat` means `-o format`; write `--oformat`.
- A value follows a `=` or is the next argument. Behind a single letter it may also follow directly: `-lm`, `-L/opt/lib`. Only `-f` needs the blank, as `-fPIC` is an option of compilers.
- Values in square brackets are optional and must follow a `=`: `--build-id=sha1`, but not `--build-id sha1`.
- `@FILE` reads arguments from a response file. Whitespace separates arguments outside single or double quotes. A backslash quotes the next byte except inside single quotes. Adjacent quoted and unquoted parts make one argument. Files can nest up to eight levels. Paths are relative to the working directory.
- If an option is given twice, the last one counts. "Repeatable" marks those that add up instead.
- An unknown option ends the link with exit code 2. npkld never skips what it doesn't understand, because the output would silently be something else than asked for.

Numbers may be decimal, or hexadecimal with `0x`.

## The kind of output

| Option | Effect |
|---|---|
| `-o FILE`, `--output=FILE` | Name of the output. Default: `a.out`. |
| `-static` | Take no shared libraries for what follows, like `-Bstatic`, and make a static program. With `-pie` this is a static PIE. |
| `-pie`, `--pic-executable` | A program that can be loaded at any address. |
| `-no-pie`, `--nopie` | A program at a fixed address. This is the default. |
| `-shared`, `-Bshareable` | A shared library. It can't be combined with `-pie`. |
| `-r`, `-i`, `--relocatable`, `-Ur` | One object made of all the inputs, to be linked again later. See [joined objects](#joined-objects). |
| `--force-group-allocation` | With `-r`: turn section groups into ordinary sections. |
| `-d`, `-dc`, `-dp` | Allocate common symbols during a relocatable link (`-r`). Ordinary commons go into `.bss`, large ones into `.lbss` and thread-local ones into `.tbss`. |
| `-q`, `--emit-relocs` | Keep the relocations in the file, for tools that move a finished program or parts of it. See [kept relocations](#kept-relocations). |
| `--oformat=FORMAT` | `elf64-x86-64`, the default, or `binary`: the bytes of the image without any headers, up to 1 GiB. See [flat images](LINKER-SCRIPTS.md#flat-images). It counts more than what a linker script says. |
| `-m EMULATION` | Only `elf_x86_64` is there. |
| `-I FILE`, `--dynamic-linker=FILE` | The loader of a dynamic program. Default: `/lib64/ld-linux-x86-64.so.2`. |
| `--no-dynamic-linker` | Name no loader. A static PIE relocates itself. |
| `-e SYMBOL`, `--entry=SYMBOL` | Where the program starts: a symbol, or an address. Default: `_start`, and without it the first byte of `.text` with a warning. A shared library has an entry only if this option or `ENTRY` names one. |
| `-n`, `--nmagic` | Don't align loads to pages, and take only static libraries, for boot loaders and the like. Linux doesn't run such programs, as sections with different permissions share pages. |
| `-N`, `--omagic` | The same, but everything is in one load that is writable and executable. That's for boot sectors, small kernels and code that changes itself. |
| `--no-nmagic`, `--no-omagic` | Take both back. |

Whether a program without `-pie` is static or dynamic follows from its inputs. If there is no shared library among them, it's static and needs no loader. If there is one, it's dynamic, even if `-static` stands behind that library.

### Joined objects

`-r` joins objects into one. Linking that one gives what linking its parts would give:

- Only sections of the same name and kind are joined. Relocations, common symbols, section groups and mergeable strings stay what they are, so that the last link can still work with them.
- Undefined symbols are no error. Archives give what the objects ask for, as in other links. Shared libraries are refused, because an object can't say that it needs one.
- `--gc-sections` needs to know where to start: from `-e`, `-u` or `--require-defined`, or from `ENTRY` or `EXTERN` in a script.
- `-s`, `-x` and `-X` leave out local symbols, except those that relocations refer to. Global symbols always stay; without them nothing could be linked to the object.
- A [linker script](LINKER-SCRIPTS.md) can join, order, rename and discard sections, add data and define symbols, as the one for the Linux kernel's modules does. The addresses and regions in it have no effect: every section of an object begins at 0.
- The object says that it needs an executable stack if one of its parts does. `-z execstack` and `-z noexecstack` decide otherwise.
- `--defsym`, `--wrap`, `-u`, `--build-id`, `-Map` and `--dependency-file` work as in other links.

`-r` can't be combined with `-shared`, `-pie`, `--oformat=binary`, `--image-base`, `-Ttext`, `--section-start` and the like. What else is about programs, such as `--eh-frame-hdr` or `-z now`, has no effect, as compilers pass it anyway.

### Kept relocations

A finished program has its addresses filled in, and nothing says any more where they are. `-q` keeps that knowledge, for programs like these:

- `relocs`, which comes with the Linux kernel and makes the list by which a kernel moves to a random address,
- `GenFw` of EDK2, which turns the modules of UEFI firmware into PE files,
- LLVM's BOLT, which puts functions next to each other that run together.

[TESTING.md](TESTING.md#larger-trials) tells how Linux and BOLT got along with npkld.

The program is the same as without the option, except for its build ID. Behind it, the file has:

- For each section with relocations, one called `.rela.NAME`, such as `.rela.text`. They speak of addresses and symbols in the output, not in the inputs.
- The symbols that these refer to, even if `-x`, `-X` or `-s` leaves out the others.

If npkld has replaced an instruction of the compiler, for example one that loaded an address from the GOT, the relocation is about the new one. A reference to something that was left out has none. Nor have the sections that npkld makes, such as `.got` and `.plt`; what the loader has to change in those stands in `.rela.dyn`.

An object made with `-r` has its relocations in any case. A flat image has no place for them, so the option is an error with `--oformat=binary`.

## Inputs

An input is an object, an archive, a shared library, or a linker script; the contents decide which, not the name. The order of archives doesn't matter: npkld looks through all of them until nothing is missing, so `--start-group` isn't needed.

| Option | Effect |
|---|---|
| `-l NAME`, `--library=NAME` | Search for `libNAME.so` and `libNAME.a`. `-l:FILE` searches for just this file name. |
| `-L DIR`, `--library-path=DIR` | Repeatable. Search here, before the usual directories. A leading `=` or `$SYSROOT` stands for the `--sysroot`. The position among the inputs doesn't matter. |
| `-Y DIR` | Repeatable. The same, but these are searched behind all of `-L`. Several are separated by a `:`. |
| `--sysroot=DIR` | Prefix the standard library directories with `DIR`. For a script inside `DIR`, look up absolute inputs there first. A script in a sibling directory such as `/sdk2` is outside `--sysroot=/sdk`. |
| `-nostdlib` | Search only the directories given with `-L` and `-Y`. |
| `-T FILE`, `--script=FILE` | Repeatable. Lay out the output as this [linker script](LINKER-SCRIPTS.md) says. The file may be in a `-L` directory. Several scripts count as one. |
| `-dT FILE`, `--default-script=FILE` | The same, but only if no `-T` replaces the layout. What a script [adds with `INSERT`](LINKER-SCRIPTS.md#adding-to-the-usual-layout) goes into this one. |
| `--just-symbols=FILE` | Repeatable. Take only the names of a program, with the addresses that they have there. See [names of another program](#names-of-another-program). `-R FILE` does the same if there is such a file. |
| `-Bstatic`, `-dn`, `-non_shared` | From here on `-l` finds only archives, and a shared library is an error. |
| `-Bdynamic`, `-dy`, `-call_shared` | Take that back. |
| `-a HOW` | The same two, as other systems write them: `archive`, or `shared` and `default`. |
| `--as-needed` | From here on a shared library is only recorded as needed if something refers to it. |
| `--no-as-needed` | Take that back. |
| `--whole-archive` | From here on take all members of archives, not just those that are wanted. |
| `--no-whole-archive` | Take that back. |
| `--push-state` | Remember the settings of `-Bstatic`, `--as-needed` and `--whole-archive`. |
| `--pop-state` | Return to what was remembered last. |
| `--start-group`, `-(` | Has no effect on what is linked. `--warn-backrefs` takes note of it. Groups may be nested. |
| `--end-group`, `-)` | The end of a group. |
| `--start-lib` | From here on take an object only if something needs it, like a member of an archive. Libraries and scripts are read as usual. |
| `--end-lib` | Take that back. It can't be left out. |
| `-b FORMAT`, `--format=FORMAT` | `binary`: from here on take [files as data](#files-as-data), whatever is in them. `default`, `elf` or `elf64-x86-64`: take that back. So does `TARGET` in a [linker script](LINKER-SCRIPTS.md#commands). |
| `--remap-inputs=PATTERN=FILE` | Repeatable. Link `FILE` in place of an input whose name, or whose path once it's found, fits the pattern. `/dev/null` leaves the input out. This holds for all inputs, wherever the option stands, and the first pattern that fits counts. |
| `--remap-inputs-file=FILE` | Repeatable. The same for a list, with a pattern and a file on each line, separated by blanks or a `=`. What follows a `#` is a comment. |
| `--dependent-libraries` | The default: link the libraries that an object names itself, as `#pragma comment(lib, "m")` makes Clang do for C. Each is searched for as with `-l`; if there is none, the name is that of a file, in a `-L` directory or here. They come behind all other inputs. |
| `--no-dependent-libraries` | Don't. |
| `--chroot=DIR` | Look up what has an absolute name below this directory, also the usual directories and what scripts name, and write there too. The archive of [`--reproduce`](#reports) needs that. |
| `--rsp-quoting=HOW` | How `@FILE` is read. Only `posix` is there, which is the way of a shell. |

`-l` searches the `-L` directories in their order, then those that Debian's GNU ld uses: `/usr/local/lib/x86_64-linux-gnu`, `/lib/x86_64-linux-gnu`, `/usr/lib/x86_64-linux-gnu`, `/usr/local/lib64`, `/lib64`, `/usr/lib64`, `/usr/local/lib`, `/lib` and `/usr/lib`. Within a directory, the shared library comes first. What is for another processor, or for programs of 32 bits, is passed over with a warning (`NPKLD-CLI-008`), and the search goes on.

### Files as data

`-b binary` puts the bytes of any file into `.data`, for programs that carry a picture or a font along. Three symbols say where they are. For `images/logo.png`:

| Symbol | What it is |
|---|---|
| `_binary_images_logo_png_start` | The first byte. Its address is a multiple of 8. |
| `_binary_images_logo_png_end` | What stands behind the last byte. |
| `_binary_images_logo_png_size` | The address of this one is the number of bytes. Position-independent code can't use it and takes the difference of the two others. |

The name is the path as it was given, with a `_` for everything but letters and digits. Compilers add inputs of their own at the end, so go back to other files before that:

```bash
gcc -B$HOME/npkld main.o -Wl,-b,binary images/logo.png -Wl,-b,default
```

`npkld -r -b binary -o logo.o images/logo.png` makes an object of the file, which any linker takes.

### Names of another program

Code can refer to functions and variables of a program that is linked already, if that one is always at the same address: the ROM of a board, a kernel, or a program that loads add-ons itself. `--just-symbols` takes the addresses from there, and nothing else. So the other program has to be in memory when they are used.

```bash
npkld -o add_on.bin add_on.o --just-symbols=host --oformat=binary -Ttext=0x20000000 -e start
```

- All global names of the program count, hidden ones too, but no local and no thread-local ones. The file needs its symbol table, so it mustn't be stripped. Objects, shared libraries and position-independent programs are refused (`NPKLD-ELF-002`), because their names have no fixed addresses.
- What the link defines itself counts more, wherever it stands: in an object, in a script or with `--defsym`. So do the [names that npkld defines](#names-that-npkld-defines), such as `_end`. Definitions of shared libraries count less. Of two such programs, the first one counts.
- In position-independent code, a jump by distance to such an address is an error (`NPKLD-REL-005`), since this output is moved and the other program isn't.

## Symbols

| Option | Effect |
|---|---|
| `-u SYMBOL`, `--undefined=SYMBOL` | Repeatable. Treat the symbol as referred to, so that an archive member that defines it is linked, and kept by `--gc-sections`. |
| `--require-defined=SYMBOL` | Repeatable. The same, and it's an error if nothing defines it. |
| `--undefined-glob=PATTERN` | Repeatable. The same as `-u` for every name of this form that an object defines or an archive offers. |
| `--defsym=NAME=VALUE` | Repeatable. Define a symbol as a number, another symbol or a linker script [expression](LINKER-SCRIPTS.md#expressions). The last definition of each name wins. Aliases can refer forward. For example, `--defsym=next=base+4 --defsym=base=_start` sets `next` four bytes past `_start`. |
| `--wrap=SYMBOL` | Repeatable. References to `SYMBOL` mean `__wrap_SYMBOL`, and those to `__real_SYMBOL` mean `SYMBOL`. |
| `-init SYMBOL` | The function to run when the output is loaded, `DT_INIT`. Default: `_init`, if there is one. |
| `-fini SYMBOL` | The function to run when it's unloaded, `DT_FINI`. Default: `_fini`, if there is one. |
| `--allow-multiple-definition` | Take the first of several definitions instead of reporting an error. |
| `--no-allow-multiple-definition` | The default. |
| `--fortran-common` | A common symbol, which is what `-fcommon` makes of `int shared;`, takes the member of an archive that has a value for it. |
| `--no-fortran-common` | The default. |
| `--no-define-common` | With `-shared`: leave the common symbols of the library to the program that loads it. |
| `--no-undefined` | Report undefined symbols in shared libraries too. |
| `--unresolved-symbols=HOW` | `report-all`, `ignore-all`, `ignore-in-object-files` or `ignore-in-shared-libs`. |
| `--ignore-unresolved-symbol=SYMBOL` | Repeatable. This one may be undefined, whatever holds for others. |
| `--warn-unresolved-symbols` | Only warn about undefined symbols. |
| `--error-unresolved-symbols` | The default. |
| `--allow-shlib-undefined` | Don't check that shared libraries among the inputs have all they need. This is the default for `-shared`. |
| `--no-allow-shlib-undefined` | Check that. This is the default for programs. |

An undefined symbol is an error in a program, but not in a shared library, where another module may have it. The last option that says otherwise counts: `--no-undefined`, `-z defs`, `-z undefs` or `--unresolved-symbols`. Three rules hold with all of them:

- A weak reference may stay undefined. Its address is 0.
- A symbol whose visibility is hidden, internal or protected must be defined, since no other module can help.
- If a program is allowed to lack a symbol, the reference becomes weak in the output. Otherwise the loader would refuse to start the program.

### Names that npkld defines

If an object refers to one of these names and no object defines it, npkld does:

| Name | Address |
|---|---|
| `__executable_start` | The start of the image. |
| `__ehdr_start` | The ELF header, or 0 if it isn't in memory. |
| `etext`, `_etext`, `__etext` | The end of the code. |
| `edata`, `_edata` | The end of the data that the file has. |
| `__bss_start` | The start of `.bss`, the data that starts as zeros. |
| `end`, `_end` | The end of the image. |
| `__start_NAME`, `__stop_NAME` | The start and the end of the section `NAME`, if that's a C identifier. |
| `__init_array_start`, `__init_array_end` | The functions to run before `main`. The same names exist for `preinit_array` and `fini_array`. |
| `__tdata_start` | `.tdata`, the initial values of thread-local variables. |
| `_GLOBAL_OFFSET_TABLE_` | `.got.plt`, or `.got` if there is none. |
| `_DYNAMIC` | `.dynamic`. A static program has none, and the name stays undefined. |
| `__rela_iplt_start`, `__rela_iplt_end` | The relocations that a static program at a fixed address applies itself. Other outputs leave them to the loader, and the names are 0. |
| `__dso_handle` | An address that stands for this module. |
| `_TLS_MODULE_BASE_` | The module's thread-local block, for code that uses TLS descriptors. |

A linker script with `SECTIONS` has to define `etext`, `edata`, `end`, `__bss_start` and `__tdata_start` itself.

## Exports and shared libraries

| Option | Effect |
|---|---|
| `-h NAME`, `--soname=NAME` | The name by which others need this library, `DT_SONAME`. |
| `-R DIR`, `--rpath=DIR` | Repeatable. A directory in which the loader looks for libraries, `DT_RUNPATH`. If `-R` gets the name of a file, it means [`--just-symbols`](#names-of-another-program). |
| `--disable-new-dtags` | Write `DT_RPATH` instead, which also counts for the libraries' own libraries. |
| `--enable-new-dtags` | The default. |
| `-F NAME`, `--filter=NAME` | Repeatable, and only with `-shared`. This library just says which names there are, and the loader takes them from the library `NAME`: `DT_FILTER`. |
| `-f NAME`, `--auxiliary=NAME` | The same, but what `NAME` doesn't have, or all if it isn't there, comes from this library: `DT_AUXILIARY`. |
| `--audit=NAME` | Repeatable. A library that watches what the loader does for this output: `DT_AUDIT`. |
| `-P NAME`, `--depaudit=NAME` | Repeatable. The same for the libraries that this output needs: `DT_DEPAUDIT`. What they have in their own `DT_AUDIT` is added. |
| `-E`, `--export-dynamic` | Export all symbols of a program, so that libraries it loads can use them. |
| `--no-export-dynamic` | The default: export only what a library among the inputs refers to or defines as well. |
| `--export-dynamic-symbol=PATTERN` | Repeatable. Export these symbols of a program. |
| `--export-dynamic-symbol-list=FILE` | Repeatable. Export those in a file like `{ one; two_*; };`. |
| `--dynamic-list=FILE` | Repeatable. The same. In a shared library, references to all other symbols are bound to its own definitions. |
| `--dynamic-list-data` | The same for all symbols of data. |
| `--dynamic-list-cpp-new` | The same for `operator new` and `operator delete` of C++. |
| `--dynamic-list-cpp-typeinfo` | The same for what C++ knows about types when a program runs. |
| `--version-script=FILE` | Repeatable. Say which symbols a shared library exports, and in which [version](#version-scripts). |
| `--no-undefined-version` | It's an error if a version script names a symbol that isn't defined. Patterns may match nothing. |
| `--undefined-version` | The default. |
| `--default-symver` | Give what is exported without a version one that's called like the library, by its soname. |
| `--exclude-libs=LIST` | Repeatable. Don't export what comes from these archives: names separated by `,` or `:`, or `ALL`. |
| `-Bsymbolic` | A shared library uses its own definitions, even if the program has others. |
| `-Bsymbolic-functions` | The same, but only for functions. |
| `-Bsymbolic-non-weak`, `-Bsymbolic-non-weak-functions` | The same as these two, but not for weak definitions. |
| `-Bno-symbolic` | The default. |
| `-Bgroup` | Set `DF_1_GROUP`: the library finds symbols only in itself and in the libraries that it needs. So undefined ones are an error, as with `--no-undefined`. |
| `--gnu-unique` | Keep `STB_GNU_UNIQUE` symbols, of which a process has only one. This is the default. |
| `--no-gnu-unique` | Make them ordinary global symbols, so that the library can be unloaded. |
| `--hash-style=STYLE` | The table by which the loader finds symbols: `gnu`, the default, `sysv` or `both`. |
| `--pack-dyn-relocs=HOW` | `relr` packs relative relocations into `.relr.dyn`, usually to a tenth of the size or less. `none` is the default. See `-z pack-relative-relocs`. |
| `--apply-dynamic-relocs` | Fill in what is known of the words that the loader is going to write, such as addresses before the program is moved. This is the default. |
| `--no-apply-dynamic-relocs` | Leave them 0, so that the file compresses better. The loader doesn't read them, except for those in `.relr.dyn`, which are filled in all the same. |
| `--gnu2-tls-tag` | If TLS descriptors are left in the output (GCC makes them with `-mtls-dialect=gnu2`), let it need the version `GLIBC_ABI_GNU2_TLS`. Then a glibc refuses to load it that doesn't say it handles them correctly. Before 2.40, calls through them could lose registers. Without this option it's the same if the glibc that is linked has this version. |
| `--no-gnu2-tls-tag` | Never let it need that version. |
| `--spare-dynamic-tags=N` | Leave room for this many entries at the end of `.dynamic`, for tools that add some to the finished file. Default: 0. |

### Version scripts

```
V1 { global: open; close; read_*; local: *; };
V2 { global: seek; extern "C++" { store::*; "store::Buffer::fill(int)"; }; } V1;
```

`V2` follows `V1`, which must stand before it. A block without a name, `{ ... };`, gives no version and only selects the exports; it has to be the only one in its file. The same text may stand in a linker script, as `VERSION { ... }`.

**Names.** `*`, `?`, `[a-z]` and `[!a-z]` are patterns, and a backslash makes the next character stand for itself. So does everything in quotes. Between the braces of `extern "C++"` stand names as C++ has them, functions with the types of their parameters, just as npkld shows them in messages. `extern "C" { ... }` is allowed too, and changes nothing. Dynamic lists have the same names and blocks.

**Which line counts.** If several fit a symbol, it's the first of these that exists:

1. the first version with just its name,
2. the last version with a pattern for it behind `global:`,
3. the last version with a pattern for it behind `local:`,
4. the last version with `*`.

If one version has the name, or `*`, behind both `global:` and `local:`, the former counts. A name that occurs twice and would mean something else each time gives a warning (`NPKLD-SCR-022`).

An object can use `.symver` to define `open@@V1` (the default version) or `open@V0` (a non-default version). This takes precedence over the script's choice of version for `open`. When building a shared library, declare each version in the script. A `local:` match in that version still hides the symbol unless a `global:` pattern there also matches it.

A reference to `open` can bind to `open@@V1`. A reference to `open@V1` can bind to either `open@V1` or `open@@V1`, including in an archive. A partial link (`-r`) preserves unresolved version requests. A final dynamic link needs a provider for each versioned import, even with `--unresolved-symbols=ignore-all`. Otherwise it would lose the version requirement ([NPKLD-SYM-014](DIAGNOSTICS.md#symbols)).

## Addresses and layout

| Option | Effect |
|---|---|
| `--image-base=ADDRESS` | Where the image starts: a multiple of 4096. Default: 0x400000 for a program at a fixed address, otherwise 0. |
| `-Ttext-segment=ADDRESS` | The same, written as a hexadecimal number. |
| `-Ttext=ADDRESS` | Put `.text` here. |
| `-Tdata=ADDRESS` | Put `.data` here. |
| `-Tbss=ADDRESS` | Put `.bss` here. |
| `--section-start=NAME=ADDRESS` | Repeatable. Put this output section here. |
| `--orphan-handling=HOW` | What to do with sections that the linker script doesn't mention: `place` them behind similar ones, which is the default, `warn`, `error` or `discard`. |
| `--sort-section=HOW` | Sort what else has the order of the inputs: by `name`, or by `alignment`, the greatest first. With a linker script, that's what its patterns [don't sort themselves](LINKER-SCRIPTS.md#which-input-sections-go-where). Without one, it's what goes into `.text`, `.rodata`, `.data`, `.bss` and others that are joined from sections like `.text.main`. |
| `--unique[=PATTERN]` | Repeatable. Don't join input sections with such names, but let each be an output section of its own. Without a pattern, these are all that no script has a place for, except those with usual names such as `.text` or `.data.rel.ro`. `__start_NAME` and `__stop_NAME` are about the first one then. |
| `--split-stack-adjust-size=SIZE` | How much more stack a function compiled with `-fsplit-stack` asks for if it calls code that wasn't. Default: 16384. |
| `--eh-frame-hdr` | Add a table to the unwind information by which the record of a function is found: `.eh_frame_hdr`, with a `PT_GNU_EH_FRAME` header. Without it, exceptions only work in static programs at a fixed address. GCC and Clang pass this option. |
| `--no-eh-frame-hdr` | The default. |
| `--ld-generated-unwind-info` | If the inputs have unwind information, add some for the stubs of the PLT. By that, a profiler or debugger finds the caller even from inside a stub. The default. |
| `--no-ld-generated-unwind-info` | Leave that out, as ld.lld always does. |
| `--relax` | The default: load an address directly instead of from the GOT where the distance allows it. |
| `--no-relax` | Leave these instructions as the compiler wrote them. |

The addresses of `-Ttext`, `-Tdata`, `-Tbss`, `--section-start` and `-Ttext-segment` are hexadecimal, with or without `0x`. If there is no linker script, these options (except `-Ttext-segment`) bring in a [built-in one](LINKER-SCRIPTS.md#the-built-in-script), in which the other sections follow the ones that were placed.

## The order of sections

By default, the sections of the inputs stand in their output section in the order of the command line, and [what compilers say about code](../roadmap/plan/03-SEGMENT-LAYOUT-DYNAMIC-TABLES-RELRO-AND-UNWIND-SPEC.md#output-sections), such as `.text.hot`, forms groups. A program that has much code and uses little of it at a time starts and runs faster if what's used together stands together, because the processor and the system then load fewer pages. These options change the order for that. They move whole sections, so the objects have to be made with `-ffunction-sections`, and with `-fdata-sections` for data.

| Option | Effect |
|---|---|
| `--symbol-ordering-file=FILE` | Put the sections that define these symbols first in their output sections, in the order of the file. It has a name in each line, and `#` begins a comment. A local name means all symbols that are called so. |
| `--call-graph-ordering-file=FILE` | Say who calls whom, and how often: each line has the name of the caller, that of the called function, and a number. npkld puts a function behind the one that calls it most, and what is called often for its size comes first. |
| `--call-graph-profile-sort=HOW` | Whether to do the same with what is in the objects: Clang writes such numbers into them if it has a profile (`-fprofile-use`). With `hfsort` or `cdsort` they count, unless there's a file. For npkld the two are the same, and the default. `none` turns this off, for a file too. |
| `--print-symbol-order=FILE` | Write the names that stand in the sections which were put first, in their order. `--symbol-ordering-file` can read that. `-` is standard output. |
| `--warn-symbol-ordering` | The default: warn if the two files name symbols that aren't defined (`NPKLD-SYM-012`). |
| `--no-warn-symbol-ordering` | Don't. |
| `--section-ordering-file=FILE` | Say with the words of [linker scripts](LINKER-SCRIPTS.md#only-the-start-of-a-section) what comes first in the output sections. |
| `--shuffle-sections=PATTERN=SEED` | Repeatable. Bring the input sections with such names into an order that has nothing to do with that of the inputs. It's the same for the same number, and another one for each link if that is `0`. With `-1` they are turned around. This shows whether something depends on the order that shouldn't, such as constructors (`.init_array*=-1`) or the speed of a program. |

If several of these are given, `--symbol-ordering-file` counts more than who calls whom, and both count more than the groups of the code, `--sort-section`, `SORT` in a linker script and `--shuffle-sections`. A linker script still decides to which output section and to which of its statements a section belongs, and these options only change the order in there. What `--gc-sections` drops isn't there, and for a function that `--icf` left out the one that stays is moved.

Some sections aren't moved, whatever the files say: the lists of functions that run at the start and at the end, since they run in this order, the pieces of `.init` and `.fini`, strings and constants that are merged, unwind records, and what belongs to another section by `SHF_LINK_ORDER`, which follows that one. `--shuffle-sections` moves the lists as well, but not the pieces.

With `-r` the order is left to the next link, and all but `--call-graph-profile-sort` and the warnings are refused (`NPKLD-CLI-007`).

## What is left out or compressed

| Option | Effect |
|---|---|
| `--gc-sections` | Leave out sections that nothing needs: neither the entry, the exports, `-u`, functions that run at the start or the end, `KEEP` in a linker script or `__attribute__((retain))`, nor another section that is needed. |
| `--no-gc-sections` | The default. |
| `--gc-keep-exported` | With `--gc-sections`: also keep every symbol that others could use if it were exported, which is all but the hidden ones. |
| `--print-gc-sections` | Name the sections that were left out, on standard output. |
| `--no-print-gc-sections` | The default. |
| `--icf=HOW` | Keep only one of several equal functions, and of equal constants. [Equal functions](#equal-functions) says which count as such. With `safe`, functions whose address the program uses stay apart. With `all` they don't, so that comparing two pointers to functions may have another result. `none` is the default. |
| `--no-icf-sections` | gold's name for `--icf=none`. |
| `--print-icf-sections` | Name the sections that stay and those that were left out for them, on standard output. |
| `--no-print-icf-sections` | The default. |
| `--keep-unique=SYMBOL` | Repeatable. With `--icf`, leave alone the section that defines the symbol. |
| `--ignore-data-address-equality` | With `--icf`, constants with a name may have the same address as others too. |
| `--ignore-function-address-equality` | Nobody compares addresses of functions. A program that isn't position-independent may then use the address of a function that its library protects, and gets another one than the library. |
| `-s`, `--strip-all` | Leave out debug sections and the symbol table. [An object](#joined-objects) keeps its global symbols. |
| `-S`, `--strip-debug` | Leave out debug sections only. |
| `--retain-symbols-file=FILE` | Of the symbol table, keep the names that stand in the file, separated by blanks or line ends, and those that relocations need. Debug sections stay: of this option, `-s` and `-S`, the last one counts. The names for the loader aren't affected. |
| `--compress-debug-sections=HOW` | Compress the debug sections of the output, each one if it gets shorter: with `zlib` or `zstd`, or with `none`, the default. `gcc -gz` and `gcc -gz=zstd` pass this option. `zlib-gabi` is another name for `zlib`. |
| `--compress-sections=PATTERN=HOW` | Repeatable. The same for all output sections with such names, which mustn't be loaded. The last pattern that fits counts, and more than `--compress-debug-sections`. A level behind the method, as in `zstd:9`, changes nothing. |
| `-O LEVEL` | With a level of 2 or more, strings that others end with have no place of their own, as `"bar"` with `"foobar"`. Lower levels are all the same: equal strings and constants are there once. |
| `-x`, `--discard-all` | Leave out all local symbols. |
| `-X`, `--discard-locals` | Leave out local symbols whose names begin with `.L`. |
| `--discard-none` | Keep all local symbols. By default those with `.L` in mergeable sections are left out. |

## Link-time optimization

With `-flto`, GCC writes its own form of the program into the objects and compiles it during the link, when it can see all of it. Nothing has to be done for that but to link with `gcc`:

```
gcc -O2 -flto -c one.c two.c
gcc -O2 -flto -B/opt/npkld one.o two.o -o program
```

GCC passes these on:

| Option | Effect |
|---|---|
| `--plugin-opt=TEXT` | Repeatable. `PATH/lto-wrapper` names GCC's program that compiles its own code, and turns link-time optimization on. `-fresolution=FILE` is where to tell it what became of each symbol. `-linker-output-known` says that it knows what kind of output is wanted. Everything else has no effect, as it's for a library of GCC's or for LLVM. |
| `--plugin-save-temps` | Keep the objects that GCC makes on the way. `gcc -v` shows their names. `gcc -save-temps` does the same and puts them beside the output. |

npkld first finds out what each symbol means, with all inputs and all members of archives that are needed. Then it calls `lto-wrapper`, with the environment that it has itself, and links the objects that this makes instead of those with GCC's code, in the place of the first of them. All other options work as usual. Two things to know:

- `--wrap` and `--defsym` change which symbol a call goes to. GCC doesn't know that, so a call of a function that stands in GCC's code too may go there directly, or even have the function in its place. It's the same with GNU ld.
- With `-r`, GCC joins its code into one object that a later link can still optimize. If there is ordinary code among the inputs, it makes ordinary code of all, and there is a warning (`NPKLD-ELF-014`). `gcc -flinker-output=nolto-rel` asks for that. Without `gcc`, `npkld -r` puts GCC's code from all inputs into the output as it is, if all of them have some.

Without `--plugin-opt`, the ordinary code of an object counts, and one that has none is refused (`NPKLD-ELF-011`). So is LLVM's bitcode, which `clang -flto` writes: only LLVM's libraries can compile that.

## Errors and warnings

[DIAGNOSTICS.md](DIAGNOSTICS.md) lists the messages by their codes.

| Option | Effect |
|---|---|
| `--fatal-warnings` | Treat warnings as errors. |
| `--no-fatal-warnings` | The default. |
| `-w`, `--no-warnings` | Leave out warnings. |
| `--noinhibit-exec` | Write the output in spite of errors if there may be some use in it, and only warn about them: missing symbols and those with several definitions, values that don't fit, references to what was left out, and what a linker script checks. With `--fatal-warnings` they stay errors. |
| `--error-handling-script=FILE` | Call this program for each library that isn't found, with `missing-lib` and its name, and for each symbol that nothing defines, with `undefined-symbol` and the symbol. It may know what to install, for example. What it says comes before the messages. |
| `--warn-backrefs` | Warn if a linker that reads archives in order, such as GNU ld, would need another order or a group. |
| `--no-warn-backrefs` | The default. |
| `--warn-backrefs-exclude=PATTERN` | Repeatable. Don't warn about these: a pattern for the path of an archive, such as `*/libc.a`, or for path and member, such as `*/libc.a(*.o)`. |
| `--no-warn-search-mismatch` | Pass over libraries for other processors without a word. |
| `--warn-textrel` | With `-z notext`, warn of each section that isn't writable and that the loader has to write to all the same. |
| `--no-warn-textrel` | The default. |
| `--warn-ifunc-textrel` | Warn if it has to do that in a file with IFUNCs. Old versions of glibc crash then. |
| `--no-warn-ifunc-textrel` | The default. |
| `--warn-archive-duplicates` | Warn if a symbol that an archive member was linked for is also defined by another member. |
| `--no-warn-archive-duplicates` | The default. |
| `--warn-common` | Warn when two objects declare the same common symbol or a strong definition overrides one (`NPKLD-SYM-013`). The warning names both files. |
| `--no-warn-common` | The default. Merge commons silently, taking the largest size and strictest alignment. |
| `--warn-section-align` | Warn if a section doesn't begin where a linker script puts it, because it has to be aligned (`NPKLD-SCR-023`). |
| `--check-sections` | The default: it's an error if sections overlap. |
| `--no-check-sections` | Let a linker script lay sections over each other. |
| `--warn-rwx-segments` | The default: warn if a linker script leads to a load that is both writable and executable. |
| `--no-warn-rwx-segments` | Don't. |
| `--error-rwx-segments` | Make an error of this warning, if it isn't turned off. |
| `--no-error-rwx-segments` | The default. |
| `--warn-execstack`, `--warn-execstack-objects` | The default: warn if an object asks for an executable stack. |
| `--no-warn-execstack` | Don't. |
| `--error-execstack` | Make an error of this warning, if it isn't turned off. |
| `--no-error-execstack` | The default. |

## Reports

| Option | Effect |
|---|---|
| `-Map=FILE` | Write where every section came from and went. `-` is standard output. |
| `-M`, `--print-map` | The same on standard output. |
| `--print-map-locals` | The default: the map has local symbols too. |
| `--no-print-map-locals` | Leave them out. |
| `--print-map-discarded` | Add the sections that were left out to the map. |
| `--no-print-map-discarded` | The default. |
| `--cref` | List which files have each symbol: first the one that defines it, then the others. The list follows the map, or goes to standard output if there's none. For a few symbols, `-y` is quicker to read. |
| `--no-cref` | The default. |
| `-t`, `--trace` | Name the input files as they are read. |
| `-y SYMBOL`, `--trace-symbol=SYMBOL` | Repeatable. Say which files define the symbol and which refer to it. |
| `--why-extract=FILE` | Write a table that says why each member of an archive is linked: the file that needed it, the member, and the symbol. `-` is standard output. |
| `--print-archive-stats=FILE` | Write how many members each archive has, and how many of them are linked. `-` is standard output. |
| `--demangle[=HOW]` | Show the names of C++ and Rust in messages and in the map as the source has them: `ns::Foo::bar(int)` instead of `_ZN2ns3Foo3barEi`. This is the default. `auto` and `gnu-v3` say the same, and `none` is `--no-demangle`. |
| `--no-demangle` | Show the symbols themselves. |
| `--print-memory-usage` | Say how full the `MEMORY` regions of the linker script are. |
| `--dependency-file=FILE` | Write a Make rule for the output and its inputs, including linker scripts. Escape spaces, tabs, colons, `#` and `$` in paths. Response files expand into arguments before dependency tracking begins. |
| `--reproduce=FILE` | Save the expanded arguments and link inputs in a tar archive, even if the link fails. Follow `version.txt` inside it to replay the link. |
| `--json-diag[=FILE]` | Report errors and warnings [as JSON](DIAGNOSTICS.md#the-json-report): on standard error instead of the text, or in the file on top of it. |
| `--build-id[=KIND]` | Mark the output with a number made from its contents: `fast`, which is the default (BLAKE2b, 16 bytes), `md5` (16 bytes), `sha1` (20 bytes), `sha256` (32 bytes), or a given number, `0xHEX`. With `uuid` it's a random number (16 bytes), so that each link gives another output. `none` takes the option back. |
| `--package-metadata[=JSON]` | Add a `.note.package` with this text, which tells where a core dump's program came from. `%XX` stands for a byte. |
| `--enable-linker-version` | Write npkld's name and version into `.comment`, where compilers have theirs. |
| `--disable-linker-version` | The default. |
| `-v`, `-V`, `--verbose` | Print the version, and stop if there are no inputs. |
| `--version` | Print the version and stop. |
| `--help`, `--target-help` | Print a short overview and stop. |
| `--print-output-format` | Print what `--oformat` can say, `elf64-x86-64` or `binary`, and stop if there are no inputs. |
| `--print-sysroot` | Print the `--sysroot` and stop. |

## Keywords of -z

| Option | Effect |
|---|---|
| `-z relro` | Make what the loader has to write, and nothing else, read-only before the program starts. This is the default. |
| `-z norelro` | Don't. |
| `-z now` | Find all functions of libraries when the program starts. This is the default. Together with `relro` it also protects the table of their addresses. |
| `-z lazy` | Find each function when it's called first. |
| `-z defs` | The same as `--no-undefined`. |
| `-z undefs` | Allow undefined symbols, in programs too. |
| `-z muldefs` | The same as `--allow-multiple-definition`. |
| `-z dynamic-undefined-weak` | The default: the loader looks for weak symbols that nothing among the inputs defines. |
| `-z nodynamic-undefined-weak` | They are 0 for good. |
| `-z copyreloc` | The default: a program that wasn't compiled as position-independent code gets copies of the library's objects that it uses. |
| `-z nocopyreloc` | Report an error instead, or with `-z notext` leave the addresses to the loader. |
| `-z text` | The default: it's an error if code or constants, which aren't writable, hold an address that only the loader knows. |
| `-z notext`, `-z textoff` | Allow that. The loader then makes this memory writable until it has filled in the addresses (`DT_TEXTREL`). That takes time, no other process can share the pages, and systems with strict rules refuse to load such a file. A static program that can be loaded anywhere has nobody to do it, so there it stays an error. |
| `-z execstack` | Ask for an executable stack. Without this option the stack isn't executable, whatever the objects ask for. |
| `-z shstk` | Say in the property note that the output works with a shadow stack, even if not all objects say so. |
| `-z ibt`, `-z force-ibt` | Say there that each indirect jump leads to an `ENDBR64`, even if not all objects say so. |
| `-z ibtplt` | Begin the stubs of the PLT with an `ENDBR64`, without saying that. |
| `-z cet-report=HOW` | Name the objects that don't say one of these two things, unless `-z shstk` or `-z ibt` says it for them. That's a `warning` or an `error` (`NPKLD-LAY-021`). `none` is the default. |
| `-z lam-u48`, `-z lam-u57` | Say there that the code leaves the 15 or 6 bits under the topmost one of an address alone, so that something else can be kept in them. The first includes the second. |
| `-z lam-u48-report=HOW`, `-z lam-u57-report=HOW`, `-z lam-report=HOW` | The same as `-z cet-report` for these two, one by one or together. |
| `-z x86-64-baseline`, `-z x86-64-v2`, `-z x86-64-v3`, `-z x86-64-v4` | Say there that the output needs the instructions of this level, besides those that the objects ask for. glibc refuses to start it on a processor that lacks them. |
| `-z isa-level-report=HOW` | Name the objects that need one of these levels (`needed`), or that use one if it's there (`used`), or both (`all`). `none` is the default. |
| `-z indirect-extern-access` | Say there that no other module may have a copy of this output's objects, or an address of its own for one of its functions. Then the output can use what it protects without the GOT, and the loader refuses programs that need a copy. It includes `-z nocopyreloc`. |
| `-z noindirect-extern-access` | Never say it. Without either, it's said if one of the objects does, as those compiled with `-mno-direct-extern-access`, and the output itself has no copies. |
| `-z memory-seal` | Ask there for a loader that seals the image, so that nobody can change the permissions of its memory any more. The one of glibc 2.43 doesn't do it yet. |
| `-z nomemory-seal` | The default. |
| `-z noexecstack` | The default. |
| `-z stack-size=SIZE` | The size of the main thread's stack, for loaders that look at it. |
| `-z start-stop-gc` | Let `--gc-sections` take sections that are only reachable through `__start_NAME` and `__stop_NAME`. |
| `-z nostart-stop-gc` | The default: a reference to these symbols keeps the sections called `NAME`. |
| `-z start-stop-visibility=HOW` | What other modules see of the two symbols: with `protected`, the default, they can use those of a library. With `default` they can also replace them. With `hidden` or `internal` they see nothing. |
| `-z max-page-size=SIZE` | Align loads for pages of this size, a power of two. The default is 4096, which is the least that Linux can load. |
| `-z common-page-size=SIZE` | What `CONSTANT(COMMONPAGESIZE)` is in linker scripts, a power of two. The default is 4096. npkld itself aligns everything for `max-page-size`. |
| `-z separate-code` | Start code on a page of the file of its own. Otherwise the page of the file where code ends and data begins is mapped for both, which makes a few constants executable, and the file smaller. |
| `-z separate-loadable-segments` | The same for all loads. |
| `-z noseparate-code` | The default. |
| `-z keep-text-section-prefix` | Make sections of their own of code that compilers call `.text.unlikely`, `.text.split`, `.text.exit`, `.text.startup`, `.text.hot` and `.text.unknown`, so that tools can tell how often it runs. A linker script decides this itself. |
| `-z nokeep-text-section-prefix` | The default: all of it goes into `.text`, but in this order, with `.text.sorted.*` behind the hot code, sorted by name, and the rest of the code at the end. So what runs often shares fewer pages with what doesn't. |
| `-z mark-plt` | Tell the loader in `.dynamic` where the stubs of the PLT are, and in the relocation of each slot where its stub jumps. With that, glibc 2.39 and later can turn the stubs into direct jumps, if the tunable `glibc.cpu.plt_rewrite` asks for it. Old versions of glibc can't load such a file: they add this number to the function's address. |
| `-z nomark-plt` | The default. |
| `-z call-nop=HOW` | What fills up a call that needn't go through the GOT and so is a byte shorter: `prefix-addr`, the default, puts the prefix `0x67` in front of it, and `suffix-nop` a NOP behind it. `prefix-N` and `suffix-N` take another byte, if it does nothing there: `0x90` or, in front, a prefix for a segment or `0x40`. |
| `-z nosectionheader` | Write only what is loaded: no section headers, no symbol table, no debug sections. The program runs, but tools like `objdump` and debuggers can't take it apart. |
| `-z sectionheader` | The default. |
| `-z unique-symbol` | Put a number behind the name of each local symbol, as in `helper.0` and `helper.1`, so that no two of them have one name. Tools that change the code of running programs find a function by its name. |
| `-z nounique-symbol` | The default. |
| `-z common`, `-z nocommon` | With `-r`, give ordinary common symbols the type `STT_COMMON` or `STT_OBJECT`. Thread-local commons always keep `STT_TLS`. |
| `-z pack-relative-relocs` | Pack relative relocations into `.relr.dyn`, and let the program need glibc 2.36, which is the first that can read it. |
| `-z nopack-relative-relocs` | The default. |
| `-z report-relative-reloc` | List the words that have to be moved with the image (`R_X86_64_RELATIVE`): the address, the value, and the symbol and the section that they come from. |
| `-z origin` | Set `DF_ORIGIN`: paths contain `$ORIGIN`. |
| `-z nodelete` | Set `DF_1_NODELETE`: `dlclose` doesn't unload the library. |
| `-z nodlopen` | Set `DF_1_NOOPEN`: `dlopen` refuses the library. |
| `-z nodefaultlib` | Set `DF_1_NODEFLIB`: the loader leaves out its usual directories. |
| `-z initfirst` | Set `DF_1_INITFIRST`: initialize this library before all others. |
| `-z interpose` | Set `DF_1_INTERPOSE`: search this library right behind the program. |
| `-z global` | Set `DF_1_GLOBAL`: later libraries see the symbols of this one. |
| `-z unique` | Set `DF_GNU_1_UNIQUE`: a process has the library once, even if `dlmopen` asks for another copy. |
| `-z nounique` | The default. |
| `-z loadfltr` | Set `DF_1_LOADFLTR`. |
| `-z nodump` | Set `DF_1_NODUMP`. |
| `-z globalaudit` | Set `DF_1_GLOBAUDIT`. |

### Equal functions

`--icf` compares sections, so it needs objects made with `-ffunction-sections`, and with `-fdata-sections` for constants. Two sections are equal if they have the same bytes and flags, and what they refer to is the same or equal in turn. What describes them has to be equal too: the unwind records with the handlers of exceptions, and other loaded sections that belong to them. All symbols of a section that is left out lead to the one that stays, and that has the strictest alignment of all.

Whose address counts:

- Clang's objects list the symbols whose address is used. Other objects say nothing about it. With `safe`, npkld then looks at how each function is used: whoever only calls it, or jumps to it, doesn't need its address, and neither does a table of virtual functions.
- Constants with a name count as used if the object doesn't say. Those without a name, such as strings and jump tables, don't.
- Functions and constants that another program or library can see are used for `safe`, and constants for `all` as well.

Never folded are writable data, thread-local data, `.init` and `.fini`, sections with a name that C can use (`__start_NAME`), and what `__attribute__((retain))`, `KEEP` in a linker script or `--unique` want to have as it is. Sections of different output sections aren't equal.

Debug information about a function that was left out has no address for it, and its source lines lead to the one that stays. So a debugger shows one of the functions, whichever was called.

## Accepted without effect

npkld always, or never, does what these ask for, or they only tune how another linker works. The output is the same with and without them.

| Option | Why |
|---|---|
| `-g`, `-EL`, `-Qy`, `--no-debug-names`, `--no-optimize-bb-jumps`, `--no-use-android-relr-tags`, `--no-accept-unknown-input-arch`, `--no-ctf-variables` | This is how npkld works anyway. |
| `--rpath-link=DIR` | Libraries that libraries need aren't searched for. |
| `--error-limit=N` | All errors are reported. |
| `--plugin=FILE`, `--flto[=HOW]`, `--flto-partition=HOW`, `--fuse-ld=NAME`, `--no-fat-lto-objects` | GCC passes these. npkld needs no library of GCC's for [link-time optimization](#link-time-optimization), and the rest is for GCC itself. |
| `--threads[=N]`, `--no-threads` | npkld uses one thread. |
| `--color-diagnostics[=WHEN]`, `--no-color-diagnostics` | Messages have no colors. |
| `--sort-common[=ORDER]` | Common symbols keep the order of the inputs. |
| `--rosegment`, `--no-rosegment` | Constants and code always are in different loads. |
| `--secure-plt` | The PLT is never writable. |
| `--no-gdb-index` | There is no `.gdb_index`. |
| `--strip-discarded` | Sections that are left out have no symbols. |
| `--discard-sframe` | `.sframe` sections are always left out. |
| `--no-add-needed`, `--no-copy-dt-needed-entries` | A library never counts as given because another one needs it. |
| `--warn-once`, `--no-warn-mismatch`, `--warn-constructors`, `--warn-multiple-gp`, `--warn-alternate-em` | There are no such warnings. |
| `-A NAME`, `--architecture=NAME`, `-G SIZE`, `--gpsize=SIZE`, `--qmagic`, `--traditional-format`, `--embedded-relocs`, `--force-exe-suffix`, `--assert=TEXT` | They are for other processors, systems and kinds of files. |
| `--stats`, `--no-stats`, `--keep-memory`, `--no-keep-memory`, `--reduce-memory-overheads`, `--mmap-output-file`, `--no-mmap-output-file`, `--map-whole-files`, `--no-map-whole-files`, `--hash-size=N`, `--max-cache-size=N` | They are about the insides of other linkers. |
| `-z combreloc`, `-z nocombreloc` | `.rela.dyn` is always sorted. |
| `-z lrodata-after-bss` | Large constants of the medium code model always stand behind all other data. |
| `-z rela` | The numbers to add always stand in the relocations. |
| `-z noextern-protected-data` | It turns off what npkld doesn't do. |

## Refused

These are known, but npkld doesn't do them. They end the link with exit code 2 and [`NPKLD-CLI-003`](DIAGNOSTICS.md), because leaving them out silently would give another output than asked for.

| Option | What it would do | Why it isn't there |
|---|---|---|
| `--randomize-section-padding=SEED` | Add gaps of random sizes in front of sections, to see how much a measured time depends on the addresses. | `--shuffle-sections` shows that too. |
| `--gdb-index` | Make an index for GDB. | `gdb-add-index`, which comes with GDB, adds it to the finished file. |
| `--debug-names` | Join the parts of `.debug_names`, an index for debuggers. | They work without it. |
| `--add-needed`, `--copy-dt-needed-entries` | Link against the libraries of libraries. | A program that calls a library has to name it. Otherwise it breaks as soon as the one between them does without it. |
| `--default-imported-symver` | Ask for a version of what a library exports without one. | The loader would find none, and say so each time the program starts. |
| `--enable-non-contiguous-regions`, `--enable-non-contiguous-regions-warnings` | With a linker script: put what doesn't fit into a region into the next one that has a place for it. | It's for microcontrollers with several small memories. |
| `-c FILE`, `--mri-script=FILE` | Read a script for the linker of Microtec Research (MRI). | A [linker script](LINKER-SCRIPTS.md) says the same and more. |
| `--split-by-file`, `--split-by-reloc` | Split sections that are large or have many relocations. | Only other kinds of files have such limits. |
| `--optimize-bb-jumps` | Take out jumps to the next instruction. | npkld never changes how long the code is. |
| `--no-strip-discarded` | Keep the symbols of sections that were left out. | They have no address. |
| `--ctf-variables`, `--ctf-share-types=HOW` | Say how to join the type information in `.ctf` sections. | They aren't joined but stand behind each other. |
| `--fat-lto-objects` | Link LLVM's own code, if an object has ordinary code too. | npkld takes the ordinary code. |
| `--time-trace=FILE`, `--time-trace-granularity=TIME` | Write how long the parts of the link take. | `perf` shows the same and more. |
| `--accept-unknown-input-arch`, `--execute-only`, `--out-implib=FILE`, `--use-android-relr-tags`, `-EB` | Things for other processors and systems. | npkld is for x86-64 and Linux. |
| `-z rel` | Put the numbers to add into the places that they are added to, and not into the relocations. | The ABI of x86-64 has them in the relocations. |
| `-z noreloc-overflow` | Cut off values that don't fit, without a word. | The program would go anywhere. `--noinhibit-exec` does it with a warning. |
| `-z nognustack` | Don't say whether the stack has to be executable. | glibc then makes those of new threads executable. |
| `-z extern-protected-data` | Let programs have copies of objects that a library protects. | The code of the library may use its own directly, and then the two see different values. |
| `-z retpolineplt` | Make stubs without indirect jumps, against the fault of processors called Spectre. | `-fno-plt` does without stubs, and `-mindirect-branch=thunk` without the jumps. |
| `-z rodynamic` | Make `.dynamic` read-only in the file already. | `-z relro` makes it read-only as soon as the loader has written what debuggers look for. |
| `-z ifunc-noplt` | Let the loader write the addresses of IFUNCs into the code. | It's for the kernel of FreeBSD. |
| `-z wxneeded` | Say that memory has to be writable and executable at the same time. | Only OpenBSD asks for that. |

Whatever isn't on this page is unknown to npkld (`NPKLD-CLI-002`), such as the options that other linkers have for other processors, for Windows, and for LLVM's link-time optimization.

`--pack-dyn-relocs=android`, `--pack-dyn-relocs=android+relr` and `--compress-debug-sections=zlib-gnu` are refused as well: only Android's loader reads its own format, and compressed sections called `.zdebug_*` are from before there was a standard for them. npkld still reads those.
