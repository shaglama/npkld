# 03 — Strict `W^X` Segment Layout, `PT_GNU_RELRO`, `.gnu.hash` & `.eh_frame_hdr` Specification

## 1. Four-Segment 4 KiB `W^X` Layout & `PT_GNU_RELRO` Boundary

Base virtual address defaults to `0x400000` for `-static` / `-no-pie` executables and `0x0` for `-pie` / `-shared` DSOs. Every `PT_LOAD` transitions onto a fresh 4 KiB (`0x1000`) virtual page so **no page is ever simultaneously writable and executable (`W^X`)**:

1. **`PT_LOAD #0` (`PF_R`)**: `Elf64_Ehdr`, `Elf64_Phdr[]` (`PT_PHDR`), `[.interp]` (`PT_INTERP`), `.note.gnu.build-id` / `.note.ABI-tag` (`PT_NOTE`), `[.gnu.hash]`, `[.dynsym]`, `[.dynstr]`, `[.gnu.version*]`, `[.rela.dyn]`, `[.rela.plt]`, `.rodata*`, `.eh_frame_hdr` (`PT_GNU_EH_FRAME`), `.eh_frame`.
2. **`PT_LOAD #1` (`PF_R | PF_X`, `align_up(vma, 0x1000)`)**: `.init`, `[.plt]`, `[.plt.got]`, `[.iplt]`, `.text*`, `.fini`.
3. **`PT_LOAD #2` (`PF_R | PF_W`, `align_up(vma, 0x1000)`) — RELRO Prefix**:
   - `[.tdata]` (+ virtual `[.tbss]` recorded in `PT_TLS`), `.preinit_array`, `.init_array` (sorted numerically by `.init_array.<00000..65535>` then input order), `.fini_array`, `[.dynamic]` (`PT_DYNAMIC`), `.got` (including all `-z now` jump slots!), `.data.rel.ro`, `.bss.rel.ro` (`COPY` relocs to `const` DSO objects).
   - **Exact RELRO Padding**: Pad file/VMA up to `relro_end = align_up_pow2(cur_vma, 4096)`. Emit `PT_GNU_RELRO` spanning `[relro_start, relro_end)` so `ld.so` `mprotect(..., PROT_READ)` locks the entire page range cleanly without touching writable `.data`/`.bss`!
4. **Writable Tail (continuing `PT_LOAD #2` at `relro_end`)**: `[.got.plt]` (only when `-z lazy`), `.data*`, `.bss*` (`SHT_NOBITS`, `p_memsz >= p_filesz`).
5. **`PT_GNU_STACK`**: Emitted unconditionally with `p_flags = PF_R | PF_W` (non-executable stack unless `-z execstack` is explicitly passed).

## 2. `.gnu.hash` Bloom Filter & Bucket Table (`src/layout/dyn_eh.npk`)

1. Partition `.dynsym` into:
   - `[0]` `STN_UNDEF`, plus all imported `SHN_UNDEF` symbols (`index < symoffset`).
   - `[symoffset .. N)` exported defined symbols, sorted by `bucket = djb_hash(name) % nbuckets` (`nbuckets = max(1, exported_count / 2)`).
2. DJB hash (`phase0-seed` verified): `h = 5381`; `h = ((h * 33) + byte) & 0xffffffff`.
3. 64-bit Bloom filter (`bloom_size` = power-of-two `>= max(1, exported_count / 8)`, `bloom_shift = 6`):
   - `word_idx = (h / 64) % bloom_size`
   - `bloom[word_idx] |= (1u64 << (h % 64)) | (1u64 << ((h >> 6) % 64))`
4. `buckets[b]` stores the first `.dynsym` index in bucket `b` (`0` if empty); `chains[i - symoffset]` stores `(h & ~1u32) | (is_last_in_bucket ? 1u32 : 0u32)`.

## 3. `.eh_frame` GC Pruning, `.eh_frame_hdr`, DWARF `-g` & Reproducible `--build-id`

- **`.eh_frame` CIE/FDE Splitter & `--eh-frame-hdr`**:
  - Splits every input `.eh_frame` into discrete `CIE` (`cie_id == 0`) and `FDE` (`cie_id != 0`, linked to its parent `CIE` at `record_off + 4 - cie_id`) records.
  - Under `--gc-sections`, drops any `FDE` whose initial-PC relocation targets a discarded section (preventing zero-PC entries from corrupting unwind lookup!).
  - Emits `.eh_frame_hdr` (`version = 1`, `eh_frame_ptr_enc = 0x1b`, `fde_count_enc = 0x03`, `table_enc = 0x3b`) with `(init_pc_rel_s32, fde_ptr_rel_s32)` pairs sorted strictly ascending by `init_pc_rel_s32`.
- **DWARF Debug Section Relocation**: Applies `R_X86_64_64` / `R_X86_64_32` relocations inside non-`SHF_ALLOC` `.debug_*` sections (resolving dead/GC'd function references to `0` so GDB never confuses dead ranges with `.text` start!).
- **Deterministic `--build-id`**: `--build-id=fast` writes a 16-byte Note (`NT_GNU_BUILD_ID = 3`, owner `"GNU\0"`) using the first 16 bytes of `nhash.sha256_bytes` over the finalized image (with the 16-byte digest field zeroed during hashing), guaranteeing 100% bit-for-bit reproducible binaries across machines.
