# 04 — `npkld` Verification Oracles & 6-Rung Trophy Ladder

## 1. Four Automated Verification Oracles

1. **Z3 Output-ELF Structural Soundness Auditor (`tests/elf_proofs.py`)**:
   - Inspects actual ELF64 binaries emitted by `npkld` and verifies via Z3 (`4.16.0`):
     - **Strict `W^X`**: `∀ p ∈ Phdrs: ¬((p.p_flags & PF_W) != 0 ∧ (p.p_flags & PF_X) != 0)`, and no two `PT_LOAD` segments with differing `PF_W`/`PF_X` permissions share a 4 KiB page (`(vma >> 12)` disjoint).
     - **`PT_GNU_RELRO` Exactness**: `relro.p_vaddr` and `relro.p_vaddr + relro.p_memsz` align to `0x1000` (or cover the entire prefix up to `.data`), enclose `.dynamic` and `.got` completely, and exclude `.data` and `.bss`.
     - **`.gnu.hash` Completeness**: Every exported defined symbol in `.dynsym[symoffset..]` passes the bloom filter check and terminates cleanly in its `buckets[h % nbuckets]` chain; `.eh_frame_hdr` table is strictly monotonic.
2. **Differential Link & Execution Oracle vs `ld.lld-20` (`tests/diff_lld.py`)**:
   - Links 5,000 generated multi-TU object/archive/DSO graphs (weak/strong/common triangles, COMDAT groups, `SHF_MERGE` interior string offsets, 4-model `__thread` TLS variables, `STT_GNU_IFUNC` resolvers, `R_X86_64_COPY` globals, function-pointer equality across executable <-> `.so`) with both `npkld` and `ld.lld-20`, asserting identical exit codes and stdout.
3. **100,000 Corrupted-ELF & Archive Zero-ICE Fuzzer (`tests/malformed_elf.py`)**:
   - Feeds `npkld` 100,000 mutated `.o`, `.a`, `.so`, and linker-script files (out-of-bounds `sh_offset`, cyclic `SHN_XINDEX`, truncated `ar` headers, recursive `GROUP ( libc.so )` self-includes, unaligned `SHT_RELA`); asserts `0` exit-code-3 traps or crashes.
4. **GDB Backtrace & Dynamic Loader Audit (`tests/unwind_dlopen.py`)**:
   - Runs `LD_AUDIT` / `LD_BIND_NOW=1`, C/C++ exception/backtrace unwinding through `.eh_frame_hdr`, and GDB breakpoint/variable inspection on `-g` executables linked by `npkld`.

## 2. The 6-Rung Real-World Trophy Ladder

| Rung | Target | What Must Pass |
| :---: | :--- | :--- |
| **Rung 1** | **Nitpick Static Zero-Libc Self-Link (`npkrt.o`)** | `npkld -static` links `npkld` itself, `npkasm`, `npkmake`, and `noom-npk` against `npkrt.o`, passing `noom-npk` 720-tic lockstep (`digest=2102df0305e182c1`). |
| **Rung 2** | **`npkasm` Freestanding & `-T` Linker-Script Targets** | Multi-object `npkasm` ELF64 programs + `-T kernel.ld --oformat=binary` flat image matching `ld.lld` layout byte-for-byte. |
| **Rung 3** | **`npkcee` + `c-testsuite` (`220/220`, Static & Dynamic)** | All 220 `c-testsuite` programs compiled by `npkcee` (`-O0` and `-O2`) and linked by `npkld` in `-no-pie`, `-pie`, and `-static` glibc/musl modes. |
| **Rung 4** | **TLS (`GD`/`LD`/`IE`/`LE`), `IFUNC` & `dlopen` `.so` Suite** | Multi-threaded `pthread` 4-model TLS torture test + static/dynamic `STT_GNU_IFUNC` + `npkld -shared` plugins loaded via `dlopen`/`dlsym` (including Lua `-Wl,-E`). |
| **Rung 5** | **`npkcee` Real-World C Corpus (`projects.sh`)** | QOI, xxHash, LZ4, Lua 5.4.7, SQLite 3.50.4 (`fuzzcheck`), zlib, libpng, and `chibicc` 3-stage self-bootstrap all linked exclusively by `npkld`. |
| **Rung 6** | **Full Nitpick Native Chain (`npkc` + `npkcee` + `npkasm` + `npkld`)** | `npkld` (linked by `npkld`!) links `npkc`, `npkcee`, `npkasm`, and `noom-c` (`noom` v1.1 720-tic lockstep + live X11 `MIT-SHM` wire gate green, zero `ld.lld` invocations). |
