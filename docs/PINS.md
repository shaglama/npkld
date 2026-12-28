# Reference Specification & Toolchain Pins (`docs/PINS.md`)

`npkld` targets System V AMD64 ELF64 on Linux. Exact reference documents and tool versions:

## ABI & Format Specifications
- **System V Application Binary Interface — AMD64 Architecture Processor Supplement (psABI)**:
  Version 1.0 (2024-03-04, `x86-64-psABI`, gitlab.com/x86-psABI/x86-64-ABI), Chapter 4 (Object Files: relocations 0..42, GOTPCRELX relaxations, IFUNC) and Chapter 5 (Program Loading & Dynamic Linking).
- **ELF Handling For Thread-Local Storage**:
  Ulrich Drepper, Version 0.21 (2013-02-05), Section 4.4 (x86-64 TLS ABI: GD, LD, IE, LE models and code sequences).
- **System V Generic ABI (gABI)**:
  SCO/Xinuos 4.1 + Generic ABI Updates (extended section numbering `SHN_XINDEX`, `SHT_SYMTAB_SHNDX`, `SHT_GROUP` / `GRP_COMDAT`, `SHF_MERGE` / `SHF_STRINGS`, `SHT_INIT_ARRAY` / `SHT_FINI_ARRAY` / `SHT_PREINIT_ARRAY`).
- **LSB Core Specification 5.0 / GNU Extensions**:
  `.eh_frame` & `.eh_frame_hdr` (DWARF Exception Header Encoding), `.gnu.hash` (DJB hash `5381`, 64-bit bloom filter with shift 26), `.gnu.version` / `.gnu.version_d` / `.gnu.version_r`, `PT_GNU_RELRO`, `PT_GNU_STACK`, `PT_GNU_EH_FRAME`, `NT_GNU_BUILD_ID`.
- **DWARF Debugging Information Format**:
  Version 5 (2017-02-13) for non-alloc debug section relocation and tombstone conventions (1 in `.debug_ranges`/`.debug_loc`, 0 elsewhere).

## Pinned Tools
See [`tests/tools.toml`](../tests/tools.toml) for exact versions and SHA-256 digests of:
- Nitpick (`2ab8d2c4b258d516400371dc8211d513b915d3cf`)
- LLVM / `ld.lld` / `clang` / `llc` / `opt` / `llvm-as` / `llvm-dwarfdump` (`20.1.8`)
- NIKOS (`2.5.2`)
- Z3 (`4.16.0`)
- GNU `ld` / `readelf` (`2.46`), GCC (`15.2.0`), GDB (`17.1`), glibc (`2.43`)
