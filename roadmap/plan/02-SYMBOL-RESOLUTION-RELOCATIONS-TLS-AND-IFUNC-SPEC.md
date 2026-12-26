# 02 — Symbol Resolution, x86-64 Relocations, `STT_GNU_IFUNC` & TLS Relaxation Specification

## 1. Global Symbol Precedence, Visibility & Synthetic Symbols

1. **Precedence Transitions** (mechanically verified in `phase0-seed/src/contracts/elf64_spec.npk`):
   - `StrongDef + StrongDef` -> `NPKLD-SYM-001` duplicate symbol diagnostic citing both `file:section+offset`.
   - `StrongDef` overrides `WeakDef`, `CommonDef`, `SharedDef`, and `LazyArchive`.
   - `CommonDef + CommonDef` (`SHN_COMMON = 0xFFF2`) -> `size = max(size_a, size_b)`, `align = max(align_a, align_b)`, allocated in `.bss`.
   - `UndefinedStrong` extracts `LazyArchive`; `UndefinedWeak` **never** extracts `LazyArchive` and resolves to VMA `0` when left undefined.
2. **Visibility Lattice**: Most-restrictive wins across declarations (`STV_INTERNAL > STV_HIDDEN > STV_PROTECTED > STV_DEFAULT`). Any `STV_HIDDEN` symbol is non-preemptible and omitted from `.dynsym`.
3. **Copy Relocations & Canonical PLT (Non-PIE `DynamicExec`)**:
   - Direct data read/write against an `STT_OBJECT` in a DSO allocates `st_size` aligned bytes in `.bss.rel.ro` (if DSO section is read-only) or `.bss` and emits `R_X86_64_COPY (5)` in `.rela.dyn` (aliasing any weak/strong DSO synonyms at the same `(dso_id, st_shndx, st_value)`!).
   - Address-taken function pointer against an `STT_FUNC` in a DSO (`R_X86_64_64` / `32` / `32S`) binds the symbol's `st_value` in `.dynsym` (`st_shndx = SHN_UNDEF`, non-zero `st_value`) to its canonical 16-byte `.plt` stub.
4. **Linker-Synthesized Symbols** (created on demand if referenced):
   - `__ehdr_start`, `_DYNAMIC`, `_GLOBAL_OFFSET_TABLE_`, `__init_array_start`/`__init_array_end`, `__fini_array_start`/`__fini_array_end`, `__preinit_array_start`/`__preinit_array_end`, `__rela_iplt_start`/`__rela_iplt_end` (static non-PIE only!), `__bss_start`, `_edata`/`edata`, `_end`/`end`, `__dso_handle`, and `__start_<C_ident>` / `__stop_<C_ident>` (marked `STV_PROTECTED` / non-GC'd when referenced).

## 2. Complete x86-64 Relocation & Relaxation Engine (`0..42`)

Let `S` = target VMA, `A` = `r_addend`, `P` = relocated VMA, `G` = GOT slot offset from `GOT`, `GOT` = `.got` VMA, `L` = PLT stub VMA, `B` = base load VMA (`0` for PIE/DSO), `Z` = `st_size`, `TPOFF(S) = (S - tls_vma) - align_up_pow2(tls_memsz, tls_align)`:

- **Direct & PC-Relative**:
  - `R_X86_64_64 (1)`: `u64 = S + A` (or emits dynamic `R_X86_64_RELATIVE` `B + S + A` / `R_X86_64_64` in `-pie`/`-shared`).
  - `R_X86_64_PC32 (2)`: `s32 = S + A - P` (checked via `fits_reloc_s32`; error `NPKLD-REL-004` if preemptible in `-shared` -> suggest `-fPIC`).
  - `R_X86_64_PLT32 (4)`: `s32 = (non_preemptible ? S : L) + A - P` (direct branch without PLT stub whenever target is defined locally/non-preemptible!).
  - `R_X86_64_32 (10)` (`fits_reloc_u32`), `R_X86_64_32S (11)` (`fits_reloc_s32`), `16 (12)`, `PC16 (13)`, `8 (14)`, `PC8 (15)`, `PC64 (24)`, `GOTOFF64 (25)`, `GOTPC32 (26)`, `GOT64 (27)`, `GOTPCREL64 (28)`, `GOTPC64 (29)`, `SIZE32 (32)`, `SIZE64 (33)`.
- **GOT & `GOTPCRELX` / `REX_GOTPCRELX` (`9`, `41`, `42`)**:
  - Default formula: `s32 = G + GOT + A - P` (allocating one 8-byte GOT slot initialized to `S` statically, or `R_X86_64_RELATIVE` / `R_X86_64_GLOB_DAT (6)` dynamically).
  - **`GOTPCRELX (41)` / `REX_GOTPCRELX (42)` Relaxation**: When `S` is non-preemptible, `A == -4`, `fits_reloc_s32(S + A - P)`, and byte `[P - 2]` is `0x8b` (`mov reg, [rip + disp32]`): rewrite `[P - 2]` to `0x8d` (`lea reg, [rip + disp32]`), write `s32 = S + A - P`, and omit the GOT slot!

## 3. `STT_GNU_IFUNC` (`10`) & All 4 x86-64 TLS Relaxations

1. **`STT_GNU_IFUNC` Protocol**:
   - Creates an 8-byte `.got.plt` / `.iplt.got` slot + 16-byte IPLT stub (`jmpq *slot(%rip)`).
   - Emits `R_X86_64_IRELATIVE (37)` with `r_offset = slot_vma`, `r_addend = resolver_fn_vma` placed in `.rela.iplt` (for `-static` non-PIE, bounded by `__rela_iplt_start`..`__rela_iplt_end`) or appended at the **tail** of `.rela.dyn`/`.rela.plt` (for `-pie`/`-shared`/dynamic, guaranteeing all `RELATIVE`/`GLOB_DAT` relocations complete before any IFUNC resolver runs!).
2. **Exact x86-64 Variant-II TLS Relaxations** ([Ulrich Drepper, *ELF Handling For Thread-Local Storage*](https://www.uclibc.org/docs/tls.pdf)):
   - **`GD -> LE`** (`R_X86_64_TLSGD = 19` in non-DSO executable to local/static TLS symbol, 16-byte sequence `66 48 8d 3d <disp32> 66 66 48 e8 <plt32>` at `P - 4`):
     Rewrite 16 bytes at `P - 4` to `64 48 8b 04 25 00 00 00 00` (`mov %fs:0, %rax`) + `48 81 c0 <tpoff32>` (`add $tpoff, %rax`), consuming the trailing `PLT32 __tls_get_addr` relocation!
   - **`LD -> LE`** (`R_X86_64_TLSLD = 20` in executable, 12-byte sequence `48 8d 3d <disp32> e8 <plt32>` at `P - 3`):
     Rewrite 12 bytes at `P - 3` to `66 66 66 64 48 8b 04 25 00 00 00 00` (`data16x3 mov %fs:0, %rax`), and resolve companion `R_X86_64_DTPOFF32 (21)` / `DTPOFF64 (17)` as `TPOFF(S) + A`!
   - **`IE -> LE`** (`R_X86_64_GOTTPOFF = 22` in executable to local TLS symbol):
     - `48 8b /r` (`mov var@GOTTPOFF(%rip), %reg`, `REX = 0x48` or `0x4c`) -> rewrite to `mov $tpoff32, %reg` (`(REX_B ? 0x49 : 0x48) 0xc7 (0xc0 | reg3) <tpoff32>`).
     - `48 03 /r` (`add var@GOTTPOFF(%rip), %reg`) -> rewrite to `add $tpoff32, %reg` (`(REX_B ? 0x49 : 0x48) 0x81 (0xc0 | reg3) <tpoff32>`).
   - **Unrelaxed DSO / External TLS**:
     - `TLSGD (19)` allocates a contiguous 16-byte GOT pair with `R_X86_64_DTPMOD64 (16)` + `R_X86_64_DTPOFF64 (17)`.
     - `TLSLD (20)` allocates one shared module-level 16-byte GOT pair with `R_X86_64_DTPMOD64 (16)` (`r_sym = 0`, `off = 0`).
     - `GOTTPOFF (22)` to external DSO symbol allocates an 8-byte GOT slot with `R_X86_64_TPOFF64 (18)` and sets `DF_STATIC_TLS` in `.dynamic`.
