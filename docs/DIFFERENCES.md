# Differences from GNU ld and ld.lld

This page covers the main differences between npkld, GNU ld and ld.lld on x86-64 Linux. Check [what npkld lacks](#what-npkld-lacks) before switching an existing build.

The suite in [`tests/semantics/`](../tests/semantics) checks this. Its cases say what the output must mean, all three linkers have to pass them, and a case that one of the others doesn't pass names the reason. `python3 tests/semantics/run_semantics.py --linker lld` (or `bfd`) prints them as `[DIFF]`. The comparisons were made with GNU ld 2.46 and ld.lld 20.1.8.

- [Coming from GNU ld](#coming-from-gnu-ld)
- [Coming from ld.lld](#coming-from-ldlld)
- [What npkld lacks](#what-npkld-lacks)
- [Defaults](#defaults)
- [Inputs and symbols](#inputs-and-symbols)
- [Equal functions](#equal-functions)
- [The order of sections](#the-order-of-sections)
- [Linker scripts](#linker-scripts)
- [Relocations and thread-local storage](#relocations-and-thread-local-storage)
- [Joined objects](#joined-objects)
- [Kept relocations](#kept-relocations)
- [Reports and messages](#reports-and-messages)
- [How the files look](#how-the-files-look)

## Coming from GNU ld

- **Archives may stand in any order.** npkld goes back to earlier archives as ld.lld does, so groups aren't needed. A program can therefore get another definition than with GNU ld if several archives have one. `--warn-backrefs` finds links that depend on it.
- **An executable stack needs `-z execstack`.** GNU ld gives a program one if any object asks for it, or lacks the note that it doesn't need it.
- **Text relocations need `-z notext`**, as with ld.lld. GNU ld only warns when the loader has to change code or constants.
- **A common symbol doesn't take a member out of an archive** that defines it with a value, unless `--fortran-common` is given. It's the same with ld.lld.
- **Functions are bound at the start**, unless `-z lazy` is given.
- **Link-time optimization needs no plugin.** npkld calls GCC's `lto-wrapper` itself and doesn't load GCC's library. Other plugins, such as LLVM's, have no effect.

## Coming from ld.lld

- **An archive without an index is refused**, as by GNU ld. ld.lld makes one itself. Run `ranlib`.
- **Usual directories are searched** without `-L`, as by GNU ld. ld.lld only knows those that are given.
- **`__start_NAME` and `__stop_NAME` keep their sections** under `--gc-sections`, as with GNU ld. Give `-z start-stop-gc` for ld.lld's behavior.
- **Version scripts may name symbols that don't exist**, as with GNU ld. Give `--no-undefined-version` for ld.lld's check. It looks at the exports only, not at names behind `local:`.
- **Permitted undefined symbols become weak in programs.** ld.lld leaves them strong, so that under `-z now` the loader refuses to start the program.
- **Link-time optimization is GCC's**, as with GNU ld, and not LLVM's.
- **One thread.** ld.lld uses all processors. [PERFORMANCE.md](PERFORMANCE.md) compares them.

## What npkld lacks

The others have these. npkld leaves them out on purpose, and says so if something needs them:

| Missing | What happens | Why |
|---|---|---|
| Link-time optimization with LLVM | `NPKLD-ELF-011` for bitcode | Only LLVM's libraries can read bitcode. GCC has a separate program that compiles its own code for any linker; LLVM's part for that is in ld.lld. |
| 32-bit code (`-m elf_i386`) and other processors | `NPKLD-CLI-003`, or `NPKLD-ELF-002` for an object | npkld is for x86-64 and Linux. |
| Several threads | `--threads` has no effect | They would save a third of the time at most, see [PERFORMANCE.md](PERFORMANCE.md#large-links). |
| Flat images above 1 GiB | `NPKLD-LAY-002` | Such an image is nearly all zeros, because a script has put two sections far apart. |
| An `--image-base` that isn't a multiple of 4096 | `NPKLD-CLI-001` | Linux maps whole pages only, so it couldn't start the program. |
| `.sframe` in the output | It's left out | Its format still changes with GNU's assembler. Whoever walks the stack has `.eh_frame`, which is always there. |
| Two script commands | `NPKLD-SCR-003`, see [the list](LINKER-SCRIPTS.md#not-supported) | No manual describes them. |
| `--gdb-index` and other options | `NPKLD-CLI-003`, see [the list](OPTIONS.md#refused) | The list has a reason for each. |
| Any option that isn't on that page | `NPKLD-CLI-002` | |

## Defaults

| | npkld | GNU ld | ld.lld |
|---|---|---|---|
| Binding of functions | `-z now` | `-z lazy` | `-z lazy` |
| Relocated data | `-z relro` | `-z relro` on Linux | `-z relro` |
| Pages for code | `-z noseparate-code` | `-z separate-code` | `-z noseparate-code` |
| Address of a program that isn't position-independent | 0x400000 | 0x400000 | 0x200000 |
| `--hash-style` | `gnu` | as it was built: `gnu` on Debian and Ubuntu | `both` |
| Loader, if `--dynamic-linker` is missing | `/lib64/ld-linux-x86-64.so.2` | `/lib/ld64.so.1`, which few systems have | none |
| Names in version scripts that don't exist | allowed | allowed | an error |
| `__start_` and `__stop_` keep sections | yes | yes | no |

GCC passes `-dynamic-linker` and `--eh-frame-hdr` anyway, and on many distributions also `--as-needed`, `-z now`, `--build-id` and `--hash-style=gnu`.

## Inputs and symbols

- Shared libraries that `--as-needed` leaves out aren't checked for undefined symbols. ld.lld checks them all the same. GNU ld also looks for the libraries that libraries need, for which `-rpath-link` is; npkld doesn't, and only checks a library if all that it needs is among the inputs.
- Damaged inputs are refused in more cases than by the others: ld.lld doesn't check section groups, short version tables, or whether two files agree that a symbol is thread-local; GNU ld doesn't check section indices of symbols, and copies damaged unwind tables as they are.
- A name that an object calls local and doesn't define is an undefined symbol, as with ld.lld, and still is after `-r`. GNU ld puts it at address 0.
- `--start-lib` without `--end-lib` is refused. ld.lld accepts it, and then leaves out what the compiler puts at the end, such as `crtn.o`. GNU ld has neither option.
- With `-b binary`, an archive is data like any other file, as with ld.lld. GNU ld takes members out of it all the same. It also leaves no room to align the data to 8 bytes, as the two others do.
- With `--just-symbols`, what the link defines itself counts, wherever it stands. GNU ld prefers the other program's definition if its file stands in front, and ld.lld reports two definitions. It also takes `_end` and its like from the other program.
- `--just-symbols` refuses files whose names have no fixed addresses, and those without a symbol table. ld.lld takes the names of any file, also local and thread-local ones, but doesn't find the hidden ones of a program that it has linked itself. Both others say nothing if a file has no names.
- For `--defsym` chains with offsets, npkld and ld.lld use the final address of the target even when the target comes later. GNU ld can use an earlier address. npkld reports a cycle between aliases as `NPKLD-SCR-013`.
- Like GNU ld, npkld allocates `.tls_common` symbols in the thread-local storage template. ld.lld 20 can reject a shared library whose only thread-local data comes from these declarations.
- `-R FILE` means `--just-symbols`, as with GNU ld. For ld.lld it's always a run path.
- `-l` passes over libraries for other processors, as with GNU ld. ld.lld takes the first one with the right name, and then complains about it.
- `--remap-inputs` holds for all inputs, also those that `-l` finds, as with ld.lld. GNU ld only looks at the names of files behind the option. If several patterns fit, the first one counts, as with GNU ld.
- What `--undefined-glob` names is kept by `--gc-sections`, like what `-u` names. ld.lld takes such members from archives and then drops them again.
- A symbol that may be missing by `--ignore-unresolved-symbol` is still looked for by the loader. With GNU ld it's 0 for good.
- With `-static -pie` or `-static-pie`, a shared library that stands in front of `-static` makes the program dynamic, as with GNU ld.
- `-shared -pie` is an error, as with ld.lld. GNU ld takes the last one.
- Of the macros that `gcc -g3` writes for a header, one copy stays, and the debug information of all objects refers to it, as with GNU ld. With ld.lld only the first object's does.
- The lists of functions in `.ctors` and `.dtors`, which GCC made up to version 4.6, become part of `.init_array` and `.fini_array`, as with GNU ld. ld.lld leaves them as they are, and today's C libraries don't run them.
- An object that keeps the name `foo` beside `foo@@V`, as `.symver foo, foo@@V` alone does, links as with ld.lld. For GNU ld that's a duplicate, except with `-r`.
- A version script that declares a version twice is refused, as by GNU ld. ld.lld writes the version twice, and the loader only finds the first.
- If several lines of a version script fit a symbol, [the same one counts](OPTIONS.md#version-scripts) as with GNU ld. In ld.lld a pattern behind `local:` also wins over one behind `global:` in an earlier version, and in a block without a name `local:` wins if both have the same name.
- A name that occurs twice in a version script gives a warning, as with ld.lld. GNU ld says nothing, or refuses the script.
- What a library has in `DT_AUDIT` joins the `DT_DEPAUDIT` of programs that need it, as with GNU ld, which also takes it from libraries that `--as-needed` leaves out. ld.lld knows neither.
- What a dynamic list names can be replaced even in a library with `-Bsymbolic`, as with GNU ld. ld.lld sets `DF_SYMBOLIC` all the same, and with it the loader takes the library's own definition.
- With `-z start-stop-visibility=default`, another module can replace `__start_NAME`, as with ld.lld. GNU ld never lets it, and exports the names even if they're hidden.
- Libraries that an object asks for itself, as with Clang's `#pragma comment(lib, ...)`, are linked, as with ld.lld. GNU ld takes no notice of that.
- `--unique` leaves sections with usual names together, as with GNU ld. ld.lld has it without patterns, and then joins no sections at all.
- GNU ld adds a symbol for each version that a library has, called like the version. npkld and ld.lld don't.
- Like GNU ld, npkld resolves a reference to `f@V1` against an object or archive member defining `f@@V1`. When a library supplies both `f` and `f@V1` through the same default definition, npkld writes one dynamic import. The pinned ld.lld rejects the first case and emits two imports in the second.
- Relocations in the compact form that Clang writes with `--crel` are read, as by ld.lld. GNU ld refuses such objects.
- The messages in `.gnu.warning.*` sections, which GNU ld prints for functions like `tmpnam`, are left out without a word.

## Equal functions

`--icf` is an option of ld.lld (and of gold). GNU ld doesn't have it.

- `--icf=safe` works for objects of all compilers, since npkld looks at how they use their functions. ld.lld only takes functions from objects with a list of used addresses, as Clang writes it. It folds nothing of GCC's, or of objects that went through `strip` or `ld -r`.
- Functions are equal only if their unwind records are. ld.lld doesn't compare these. With `--icf=all` it then folds the rarely used parts that GCC splits off (`.text.unlikely.*`) of functions with different stack frames, and a program that throws an exception from there crashes.
- Functions with handlers for exceptions are folded if the handlers are equal too. ld.lld never folds them.
- What belongs to a function by `SHF_LINK_ORDER` has to be equal. ld.lld drops it with the function, without looking.
- `__attribute__((retain))`, `KEEP` and `--unique` keep a section from being folded. ld.lld takes no notice of them there.
- With `--emit-relocs`, debug information about a function that was left out has no relocation for its address. ld.lld keeps one that leads to the other function, though the field holds 0.

## The order of sections

GNU ld has `--section-ordering-file`, and ld.lld has the other [options for the order](OPTIONS.md#the-order-of-sections).

- `#` begins a comment anywhere in a line of these files. ld.lld only knows it at the start.
- If both `--symbol-ordering-file` and `--call-graph-ordering-file` are given, the first counts. ld.lld refuses that. It also warns about names that occur twice or whose section was dropped.
- A list doesn't change in which order constructors run. ld.lld moves them too.
- `hfsort` and `cdsort` are one method, called C3. In ld.lld, `cdsort` is another one, and the default.
- `--print-symbol-order` works for each of them, and for `--symbol-ordering-file`. ld.lld writes nothing with `cdsort`.
- `--shuffle-sections` gives another order than ld.lld with the same number.

## Linker scripts

Where the two disagree, npkld follows the manual of GNU ld:

- A plain number for `.` inside of an output section counts from the section's start. ld.lld takes it for an address.
- `/` and `%` count with signs. ld.lld divides without.
- `ASSERT` is checked when all addresses are final. ld.lld checks it in its first pass too, when sizes aren't known yet.
- `EXCLUDE_FILE` in front of one pattern counts for this one only. ld.lld applies it to all behind it.
- What the patterns of one statement take with the same `SORT` is sorted together, as with GNU ld, and stands in front of what they take without. ld.lld sorts for each pattern and keeps their order. In `*(.a SORT(.b*) SORT(.c*))`, `.a` is the last one with npkld, and the first with ld.lld.
- What `SORT_BY_INIT_PRIORITY` finds equal is sorted by name, and so is what has no number. ld.lld leaves both in the order of the inputs.
- `REVERSE` by itself sorts by name, from the last one to the first. ld.lld turns the order of the inputs around.
- Files can be sorted, and `ASCIZ` puts texts into sections. ld.lld takes `SORT` and `ASCIZ` for names of files, or stops.
- `.` works in `BYTE()` and its like, and `ALIGNOF(NEXT_SECTION)` is known. So are `STARTUP` and `FORCE_GROUP_ALLOCATION`.
- A file without wildcards in front of brackets, as in `boot.o(.text)`, is an input, and an error if it's nowhere. ld.lld takes nothing then, and doesn't say so.
- `archive.a(.text)` takes the sections of all members, and `EXCLUDE_FILE(*archive.a)` leaves them out. For ld.lld, both need a colon behind the archive.
- Files can have wildcards in quotes. In ld.lld, only sections can.
- Whether the loader may fill in an address depends on the output section: constants that the script puts among writable data may have some, and data in a `(READONLY)` section may not. ld.lld goes by the section of the object.
- `--oformat` counts more than `OUTPUT_FORMAT`. ld.lld does it the other way round. `TARGET` says what the output is if nothing else does, in a `-T` script.
- A script can go back to lower addresses, as regions of memory make it do. ld.lld then lists the loads out of order, or stops because two sections have the same place in the file.
- The `SECTIONS` of a script among the inputs only add to the layout, with a warning, as one may have forgotten `-T`. ld.lld takes them for all of the layout.
- What `INSERT` adds goes into the script of `--default-script`. ld.lld doesn't read that one if there's any other.
- `INSERT` moves assignments along with the sections. ld.lld leaves them where they are, so that they get other values.
- An `OVERLAY` has symbols for the load addresses of its sections, and it can have regions, headers, a fill, `SUBALIGN` and `NOCROSSREFS`. ld.lld knows an address and `AT`. Without an address, it doesn't align the sections.
- Empty sections need no region. ld.lld wants one for all.
- If the sections of a header in `PHDRS` are at different distances from their load addresses, they stand in the file as they're loaded. ld.lld goes by the addresses, and what's loaded isn't where `LOADADDR` says.

Where npkld isn't like GNU ld:

- If one statement has patterns with and without `SORT`, GNU ld mixes what they take. A section that isn't sorted then stands somewhere among the others, depending on its name and on the order of the inputs.
- The attributes of memory regions, `(rx)` and `(rw)`, mean what they say. GNU ld counts read-only data as writable.
- A region that doesn't exist is an error. GNU ld warns.
- If there is no room for the headers in front of the first section, they aren't in memory. GNU ld adds a page for them. ld.lld never moves them away from the start of the image, even if `-Ttext` puts a section there.
- `__start_` and `__stop_` work for the names of output sections, as with ld.lld.
- Names in the script's expressions are looked up in archives, as with ld.lld.
- A backslash in the pattern for a section makes the next character stand for itself, as with ld.lld and as GNU ld's manual says. GNU ld itself looks for a backslash.
- `INPUT` in a `-T` script looks beside the script first, as with ld.lld and as GNU ld's manual says. GNU ld itself doesn't look there at all.
- Files that `INCLUDE` or a pattern names are looked for beside the script too, if they're nowhere else.
- A file is linked once, even if the script has two names for it. GNU ld links it for each of them.
- `STARTUP` in a script among the inputs is refused. GNU ld ignores it there.
- `AT>` aligns the load address as the section needs, as GNU ld's manual says. GNU ld itself packs the sections. ld.lld also leaves the room that is between their addresses.
- The sections of an `OVERLAY` are always loaded one behind the other. GNU ld loads one that has other flags than the one before, or no contents, at the address where it's used, and warns that the dot moved backwards.
- What overlaps an `OVERLAY` is an error, and `INSERT` finds its sections. GNU ld doesn't notice the first, and refuses the second.
- `INSERT` may stand in any of several scripts, and in one among the inputs. For GNU ld its script has to be the first.
- `-Ttext=0x401000` works although the image starts at 0x400000. In GNU ld's script, stubs already stand there.
- A flat image has just the bytes from the lowest to the highest load address. GNU ld rounds to pages between sections of its own script; ld.lld counts sections without contents for the lowest address.

## Relocations and thread-local storage

- npkld shortens thread-local code only if the instructions are the ones of the ABI, and reports others. ld.lld changes the bytes all the same.
- An address of a library's function that a PIE computes by distance works, as with ld.lld. GNU ld refuses it.
- A stub that is too far from its slot is an error, as with GNU ld. A linker script can lead to it. ld.lld doesn't notice, and the stub jumps somewhere else.
- A shared library can use an IFUNC of the program, which exports the stub of it. GNU ld and ld.lld export the resolver, and glibc refuses to start the program.
- NASM's references from code to strings, which only name the section and a distance, find their strings. GNU ld warns and takes another place, and ld.lld refuses some. The strings of such a section aren't merged.
- A library's symbol without a type can't be bound to a program at a fixed address, because a function needs a stub and an object needs a copy. GNU ld guesses.
- With `-z notext`, a program at a fixed address still has copies of a library's objects, as with GNU ld. Where there can't be one, because the object is protected or `-z nocopyreloc` is given, the loader fills in the address, as with ld.lld.
- `-z notext` doesn't help a static program that can be loaded anywhere. The others link it, and it crashes at the start.
- Code that wasn't compiled for being moved has unwind records with addresses. In a program or library that is moved, they become distances, and that needs no `-z notext`. ld.lld refuses such records. GNU ld refuses those with short addresses, and leaves some of the others to the loader. Records that don't even say that they hold addresses, which no compiler writes, are an error (`NPKLD-REL-003`). GNU ld makes them longer, so that they can say it.
- TLS descriptors are filled when the module is loaded, as with ld.lld. GNU ld fills them at the first use.
- A label behind the last string or constant of a mergeable section is taken, as GNU ld does, and the section stays as it is. ld.lld refuses that.
- An offset in the module's block (`foo@dtpoff`) that stands in data stays one, as with GNU ld. ld.lld takes data for code, and in a program puts the offset from the thread pointer there.
- `add %r24, foo@gottpoff(%rip), %r11` and the like, with the registers of APX and three operands, keep their registers in a program, as with GNU ld. ld.lld 20 adds `%r16` in place of `%r24`.
- What debug information says about a string that `--gc-sections` dropped is 0, as for everything else that was dropped. With ld.lld it leads to the first of the strings that stay. GNU ld keeps the strings of a section all or not at all.
- An output with TLS descriptors needs the version `GLIBC_ABI_GNU2_TLS` if the glibc that is linked has it, as with GNU ld 2.46. ld.lld never asks for it.
- Functions compiled with `-fsplit-stack` ask for more stack where they call code that was compiled without it, as with ld.lld. That also works behind the `endbr64` that GCC puts first on many systems, for which ld.lld gives an error. GNU ld changes nothing, and such a program can crash. `--split-stack-adjust-size` says how much more, as with gold; ld.lld looks at it only for PowerPC.
- Unwind records for no code at all, which Clang writes with `-fbasic-block-sections`, aren't in the search table, as with GNU ld. In ld.lld's table such a record can hide the one of the function behind it, whose exceptions then aren't caught.
- Code of the medium and the large model (`-mcmodel`) links completely. ld.lld refuses large common symbols, and thread-local variables in the way that GCC's large model uses them.
- With `-z pack-relative-relocs`, the output needs `GLIBC_ABI_DT_RELR` only if there are packed relocations.
- `-z call-nop` refuses bytes that would do something beside a call. GNU ld writes them, and the program crashes.

## Joined objects

With `-r`, linking the object that comes out gives what linking its parts gives. Objects joined by any of the three linkers can be linked by the two others, with these exceptions and differences:

- ld.lld's `-r -x` drops the names of section groups that belong to local symbols, such as GCC's for constructors. The next link then takes different groups for the same one. npkld keeps the names, as GNU ld does.
- `-s` and `-S` do for an object what they do for a program, as with GNU ld. ld.lld keeps local symbols with `-s`, and debug sections with `-S`.
- `--gc-sections` needs a symbol to start from, as with GNU ld. ld.lld takes the option without one, and leaves out everything.
- Sections that have to be kept (`__attribute__((retain))`) aren't joined with others of their name, as with GNU ld. With ld.lld the others then have to be kept too.
- When a group is dropped because another file has it as well, its unwind records go with it. ld.lld leaves records without a function, and GNU ld leaves an empty relocation.
- An object made of nothing but data with `-b binary` says that it needs no executable stack and doesn't mind a shadow stack. With GNU ld's, which says nothing, programs lose their shadow stack.
- Of the names that come from `--just-symbols`, the object has those that it refers to. ld.lld puts all of them into it, and GNU ld crashes.
- Another object that says nothing about its stack stays silent. ld.lld adds a note that no executable stack is needed, so that nobody can warn about the object any more.
- The object has at most one build ID, its own. GNU ld keeps those of the parts too.
- The property note keeps all that the last link can use. ld.lld forgets which level of the instruction set the code needs.
- Equal strings are merged, in debug information too. GNU ld doesn't merge those.
- Code compiled with `-fsplit-stack` can't be joined with other code (`NPKLD-REL-011`), as with gold: the next link couldn't tell which functions need more stack. GNU ld and ld.lld join them, and the program can crash.
- `--oformat=binary`, `--image-base`, `-Ttext` and `--section-start` are errors with `-r`. The others ignore them.

## Kept relocations

With `--emit-relocs`, every relocation that npkld keeps says how the bytes in its place come about: work out what it asks for with the symbols of the output, and you get what's there. The others have exceptions:

- **Rewritten instructions.** npkld's relocations are about the new ones. ld.lld keeps the old ones. So where `cmp foo@GOTPCREL(%rip), %rax` has become `cmp $foo, %rax`, the kernel's `relocs` doesn't learn that there is an address. GNU ld describes the new ones for loads from the GOT, but keeps the old ones for thread-local accesses.
- **Unwind records.** ld.lld keeps no relocations of `.eh_frame`.
- **References to what was left out.** They have no relocation. The others leave an empty one, of the type `R_X86_64_NONE`.
- **Addresses that the loader changes.** Both are there, the relocation and the address as it is before the program is moved. ld.lld leaves a 0 in its place.
- **Together with `-s`**, the symbols that the relocations need stay. ld.lld refuses the two options together, and GNU ld does if one of the symbols is local.

## Reports and messages

- Messages have [codes](DIAGNOSTICS.md). The words `undefined symbol: NAME` are the same as in ld.lld.
- For a reference from data, a message names the line where the variable is declared, wherever in it the reference stands. GNU ld and ld.lld only do so for what is at its start.
- Names of C++ look as GNU ld shows them, such as `Box<Box<int> >`; ld.lld writes `Box<Box<int>>`. `extern "C++"` takes both.
- Names of Rust, in both of their forms, also look as with GNU ld, except that what a compiler adds to a symbol is shown as for C++: `core::fmt::write [clone .llvm.123]`. Constants have the digits that they have in Rust, where GNU ld leaves out the first one of numbers above 64 bits.
- `-Map` writes the columns of ld.lld. GNU ld has another format. A map that can't be written is an error; for GNU ld it isn't. The table of `--cref` looks like GNU ld's, but leaves out names that only libraries have, and doesn't tell versions apart.
- `--print-gc-sections` writes to standard output, as ld.lld does. GNU ld uses standard error.
- `--dependency-file` lists the members of thin archives, which the others leave out. It quotes spaces, tabs, colons, `$` and `#` for Make. The pinned GNU ld and ld.lld both leave colons and tabs unescaped.
- `-y` also names definitions in archives that weren't used.
- `--warn-backrefs-exclude` also takes the path of the archive alone, as in `*/libc.a`. For ld.lld the pattern has to fit the member behind it too, as in `*/libc.a(*)`.
- An object that asks for an executable stack gives a warning (`NPKLD-LAY-020`), which GNU ld gives unless its distribution turned it off.
- `--noinhibit-exec` together with `--fatal-warnings` writes nothing if something is wrong, as with ld.lld. GNU ld does.
- `--reproduce` writes the expanded arguments to `response.txt` with a leading `--chroot` pointing to the saved inputs. The original response files are unnecessary. ld.lld rewrites paths instead. The two archive formats aren't interchangeable.
- `-z report-relative-reloc` names the symbol for each slot of the GOT, and the output as its place. GNU ld names the object that needed the slot first.

## How the files look

None of these changes what a program does. They matter if you compare files byte by byte.

- The order of sections, and the padding between them, is npkld's own. Padding in code is `INT3`, as in ld.lld; only `.init` and `.fini` have NOPs, because control runs through them.
- Code that a compiler marks as hot, cold, or for the start or the end of the program is grouped [in the order of GNU ld](OPTIONS.md#keywords-of--z). ld.lld keeps the order of the inputs. It also knows `--sort-section` only for linker scripts.
- The stubs of the PLT are the same as in GNU ld and ld.lld, also those with `ENDBR64`, but an IFUNC of the program always has its stub in `.iplt`. They have unwind information, as with GNU ld, and here those in static programs too. ld.lld makes none.
- The property note says what all objects say about IBT and shadow stacks, which level of the instruction set they need, and whether others may have copies of the output's objects. ld.lld leaves out the last two, and GNU ld adds a few more properties.
- Several sections of the loader are only there if something needs them, such as `.got.plt`, `.hash` and `.eh_frame_hdr`.
- Large data of the medium code model stands behind all other data, with the constants in `.lrodata` first, about as with GNU ld. ld.lld puts these constants in front of everything unless `-z lrodata-after-bss` is given.
- Strings are merged by their ends only with `-O2`, as with ld.lld: then `"bar"` is found in `"foobar"`. GNU ld always does that.
- The words that the loader is going to write have their values already, as with ld.lld's `--apply-dynamic-relocs`. ld.lld leaves them 0 otherwise. GNU ld fills in addresses, but not the numbers to add to a symbol.
- `--retain-symbols-file` chooses what stays in `.symtab`, as with GNU ld. ld.lld takes the list for a version script: the library no longer exports what isn't in it, and `.symtab` stays as it is.
- `.symtab` has no hidden symbols that are weak and undefined. A copied object of a library stays weak if it was, as with GNU ld.
- With `--compress-debug-sections`, the compressed sections have the alignment 8, which the numbers at their beginning need, and `-Map` shows how long the contents are, as with GNU ld. ld.lld gives them the alignment 1, and its map shows what is left of their length. All three leave the same sections as they are, those that wouldn't get shorter.
- In a program at a fixed address, an instruction like `cmp foo@GOTPCREL(%rip), %rax` gets the address itself, and `foo` needs no slot, as with GNU ld. ld.lld does so only if the instruction has a prefix.
- The versions of a shared library without a soname begin with the name of its file. ld.lld takes the whole path as it was given with `-o`.
- The build ID has 16 bytes. Those of the others have 20, as `--build-id=sha1` gives.
- `.comment` doesn't say who linked the file, unless `--enable-linker-version` is given, as with GNU ld. ld.lld always says it.
- `.ctf` sections, in which `gcc -gctf` describes the types of C, stand behind each other, so that only the first is found, as with ld.lld. GNU ld makes one of them.
- `.sframe` sections are left out, as npkld doesn't merge them. GNU ld does; ld.lld puts them behind each other, so that only the first is found.
