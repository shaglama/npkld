# 01 — ELF64 Objects, Unix Archives & Linker Script Input Specification

## 1. Bounds-Checked ELF64 `.o` & `.so` Ingestion (`src/input/elf_reader.npk`)

Every raw byte slice passes through a total, `never fails`-friendly `BinCursor` (`read_u8/u16le/u32le/u64le/u32be/u64be` returning `Result<T>` with zero wild pointer arithmetic):
- **Header & Extended Section Numbering (`SHN_XINDEX = 0xFFFF`)**:
  - Validates `\x7fELF`, `ELFCLASS64 (2)`, `ELFDATA2LSB (1)`, `EV_CURRENT (1)`, `EM_X86_64 (62)`, and `e_type ∈ {ET_REL (1), ET_DYN (3)}`.
  - When `e_shnum == 0 && e_shoff != 0`, reads true section count from `shdr[0].sh_size`; when `e_shstrndx == 0xFFFF`, reads true section-name string table index from `shdr[0].sh_link`; resolves `st_shndx == 0xFFFF` via companion `SHT_SYMTAB_SHNDX (18)`.
- **`SHT_GROUP` (`GRP_COMDAT = 0x1`) Deduplication**:
  - Parses 32-bit group flag word + member section indices; uses symbol `sh_info` in `.symtab` (`sh_link`) as canonical group signature. First group encountered wins; duplicate group member sections are marked `discarded = true` before symbol insertion.
- **`SHF_MERGE (0x10)` & `SHF_STRINGS (0x20)` Splitting**:
  - Splits `SHF_MERGE | SHF_STRINGS` (`sh_entsize == 1`) into NUL-terminated `MergeFrag` slices hashed by 64-bit FNV-1a and deduplicated in a deterministic canonical table (with sorted offset lookup binary-searched per input section so `STT_SECTION + addend` resolves to the exact interior byte of the merged string!).
  - Fixed-stride `SHF_MERGE` (`sh_entsize ∈ {4, 8, 16}`, e.g., `.rodata.cst8`) deduplicates aligned `sh_entsize` chunks.
- **Shared Object (`.so`, `ET_DYN`) Symbol Extraction**:
  - Honors `--as-needed` (`needed = false` until a strong undefined symbol binds to an exported `.dynsym` entry of that DSO).
  - Extracts `DT_SONAME` (fallback: basename), `.dynsym`/`.dynstr`, and `.gnu.version` / `.gnu.version_d` default version tags (`VER_NDX_GLOBAL` / default `@@VER`) so glibc versioned symbols (`[email protected]_2.2.5`) bind cleanly.

## 2. Unix `ar` Archives & Lazy Symbol Memoization (`src/input/archive.npk`)

Supports all four archive variants encountered on Linux toolchains:
1. Standard GNU/SysV `"!<arch>\n"` with 32-bit big-endian `/` symbol directory and `//` long-filename string table (`/<decimal_off>`).
2. 64-bit `"/SYM64/         "` big-endian symbol directory (archives > 4 GiB).
3. BSD `#1/<len>` inline extended member names.
4. GNU Thin Archives `"!<thin>\n"` (`llvm-ar rcsT`), resolving external member paths relative to the archive's directory via `nfs.open_beneath`.

**Lazy Memoization Rule**: Unless `--whole-archive` is active, archive members are *not* parsed eagerly. Their directory entries populate `Session.lazy_archive_syms` (`SymId -> (ArchiveId, member_file_off)`). Whenever an `UndefinedStrong` symbol exists or arrives, `npkld` extracts and parses that archive member on the spot—iterating a flat work queue until fixed point with zero `--start-group` rescan loops!

## 3. Minimal Linker Scripts (`GROUP`/`AS_NEEDED`, `-T`, `--version-script`)

1. **Implicit Distro Scripts (`libc.so`, `libm.so`, `libgcc_s.so`)**:
   - Lexer strips `/* ... */` comments; parses `OUTPUT_FORMAT(...)`, `GROUP ( item... )`, `INPUT ( item... )`, `AS_NEEDED ( item... )`, and `SEARCH_DIR(...)`, resolving sysroot-prefixed paths and `-l<lib>` items recursively (bounded to depth `16`).
2. **Freestanding `-T script.ld` & `--oformat=binary`**:
   - Supports `ENTRY(sym)`, `MEMORY { name (rwx) : ORIGIN = expr, LENGTH = expr }`, and `SECTIONS { . = expr; .text : ALIGN(n) { KEEP(*(.boot)) *(.text*) } >ram }`, `PROVIDE(sym = expr)`, `PROVIDE_HIDDEN(sym = expr)`, and `.` location-counter arithmetic (`+`, `-`, `*`, `&`, `|`, `ALIGN(x, a)`).
3. **Version Scripts (`--version-script FILE`)**:
   - Parses `[VER_TAG] { global: sym_or_glob; ... local: *; };` to control `.dynsym` export vs forced `STV_HIDDEN` localization in `-shared` DSOs.
