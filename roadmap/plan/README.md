# `npkld` — Clean-Room System V AMD64 ELF64 Static & Dynamic Linker Written in Nitpick (`Master Blueprint`)

**`npkld`** is a deterministic, data-oriented ELF64 static, PIE, dynamic, shared-library, and freestanding flat-binary linker written **100% in `--extra-picky=no-wildx` Nitpick (`.npk`)**. Modeled on the flat-table determinism of `lld` and `mold` while anchored to Nitpick's `safety > correctness > performance > all else` hierarchy, `npkld` serves as the **drop-in native replacement for `ld.lld-20`** across the entire Nitpick stack:

1. **Zero-Libc Nitpick Self-Linking (`npkc` + `npkrt.o`)**: Links static Nitpick executables directly while respecting `npkrt.o`'s custom `arch_prctl(ARCH_SET_FS)` `%fs:0x70` split-stack TLS layout and two-symbol (`{main, npk_failsafe}`) freestanding floor.
2. **Full `npkcee` & System C17 Compatibility**: Accepts the exact GNU/LLVM linker CLI surface emitted by `npkcee` (`--hash-style=gnu --eh-frame-hdr -m elf_x86_64`, `-static`, `-pie`, `-shared`, `Scrt1.o`/`crt1.o`/`crtbegin*.o`, `-L`, `-l`, `-Wl,-E`, `--as-needed`, `--gc-sections`), parses Debian/Ubuntu's implicit ASCII `libc.so` / `libm.so` `GROUP ( ... AS_NEEDED ( ... ) )` scripts, handles static & dynamic `STT_GNU_IFUNC` (`__rela_iplt_start`), and relaxes all four x86-64 Variant-II TLS models (`GD`, `LD`, `IE`, `LE`).
3. **Output-Verified W^X & RELRO Hardening**: Enforces strict 4 KiB 4-segment `W^X` (`R`, `RX`, `RW-RELRO`, `RW-DATA`) separation, page-aligned `PT_GNU_RELRO` protection under `-z relro -z now`, non-executable `PT_GNU_STACK`, sorted `.eh_frame_hdr` unwind tables, and Z3-verified output ELF invariants.

## 1. Blueprint Manifest & Reading Order

| File | Scope & Engineering Purpose |
| :--- | :--- |
| [`00-ARCHITECTURE-AND-NITPICK-STRESS-MATRIX.md`](./00-ARCHITECTURE-AND-NITPICK-STRESS-MATRIX.md) | Flat-table deterministic linker architecture, exact `npkc` (`npkrt.o`) & `npkcee` (`src/npkcee.npk`) CLI contract, `npkcee` `FINDINGS.md`/`CHANGES.md` adaptations, frozen **12-Port Catalog (`PORT-01`..`PORT-12`)**, and `npkc` / Z3 / `NIKOS` stress matrix. |
| [`01-ELF64-ARCHIVES-AND-LINKER-SCRIPT-INPUT-SPEC.md`](./01-ELF64-ARCHIVES-AND-LINKER-SCRIPT-INPUT-SPEC.md) | ELF64 `.o`/`.so` parser (`SHN_XINDEX` >65,280 sections, `SHT_GROUP` `GRP_COMDAT`, `SHF_MERGE / SHF_STRINGS` fragment-offset dedup, `.init_array.<prio>` sorting), Unix/GNU/SYM64/BSD/thin `ar` archives with **`lld`/`mold` lazy archive memoization**, Debian/Ubuntu ASCII `libc.so` `GROUP`/`AS_NEEDED` parser, freestanding `-T script.ld` + `--oformat=binary`, and `--version-script`. |
| [`02-SYMBOL-RESOLUTION-RELOCATIONS-TLS-AND-IFUNC-SPEC.md`](./02-SYMBOL-RESOLUTION-RELOCATIONS-TLS-AND-IFUNC-SPEC.md) | Complete symbol precedence & visibility matrix (`R_X86_64_COPY`, canonical PLT, `__start_`/`__stop_`), **all 34 x86-64 relocations (`0..42`)**, `GOTPCRELX`/`REX_GOTPCRELX` `mov->lea` relaxation, **static vs `-static-pie` `STT_GNU_IFUNC` double-execution guard**, and **all 4 x86-64 TLS models (`GD`/`LD`/`IE`/`LE`) with exact Drepper byte rewrites**. |
| [`03-SEGMENT-LAYOUT-DYNAMIC-TABLES-RELRO-AND-UNWIND-SPEC.md`](./03-SEGMENT-LAYOUT-DYNAMIC-TABLES-RELRO-AND-UNWIND-SPEC.md) | 4 KiB `W^X` `PT_LOAD` & `PT_GNU_RELRO` page layout, `.gnu.hash` DJB `5381` 64-bit bloom filter & chain termination, 16B `.plt` / 8B `.plt.got` stubs, `.eh_frame` dead-FDE GC pruning & `.eh_frame_hdr` binary-search table, DWARF `-g` relocation, `--build-id`, and `-Map`. |
| [`04-VERIFICATION-ORACLES-AND-TARGET-LADDER.md`](./04-VERIFICATION-ORACLES-AND-TARGET-LADDER.md) | Output-ELF Z3 structural verifier (`W^X`, `RELRO`, `.gnu.hash`, relocation bounds), differential link+run oracle vs `ld.lld-20`, 100k corrupted-ELF/archive zero-ICE fuzzer, and **6-Rung Trophy Ladder**. |
| [`05-MASTER-PARALLEL-EXECUTION-PLAN.md`](./05-MASTER-PARALLEL-EXECUTION-PLAN.md) | 6-stage roadmap (`Stage 0`..`Stage 5`), **6 zero-collision tracks (`Tracks A`..`F`)** + single-writer fast-path notes, **40 work packages (`WP-00`..`WP-39`)**, **12 ports (`PORT-01`..`PORT-12`)**, and **26 acceptance gates (`AT-01`..`AT-26`)**. |
| [`npkld-contracts.schema.json`](./npkld-contracts.schema.json) | Draft 2020-12 JSON Schema validating structured link diagnostics, ELF Z3 audit reports, and workspace configs. |
| [`npkld-workspace.toml`](./npkld-workspace.toml) | Reference TOML 1.0 toolchain & verification suite configuration (`llvm = "20.1.8"`, `z3 = "4.16.0"`). |
| [`check_npkld_plan.py`](./check_npkld_plan.py) | Zero-dependency Python 3.11+ verifier checking schemas, TOML parity, 40 WPs, zero parallel path collisions, 12-port ownership, 26 acceptance gates, and `.npk` Phase-0 seed parity under `python3 -Werror -B`. |
| [`phase0-seed/`](./phase0-seed/PHASE0-DISPATCH-BRIEF.md) | Live `npkc --extra-picky=no-wildx` compiled & `NIKOS`-proved `SAFE` Phase-0 Nitpick seed (`src/contracts/*.npk`, `src/npkld_seed.npk`, `verify_seed.sh`). |

## 2. One-Command Verification (Runs Offline Today)

```bash
python3 -Werror -B check_npkld_plan.py
bash phase0-seed/verify_seed.sh
```
