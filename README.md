# npkld — Clean-Room System V AMD64 ELF64 Linker in Nitpick

`npkld` is a clean-room System V AMD64 ELF64 static, static-PIE, position-dependent dynamic, PIE, shared-library, and freestanding flat-binary linker written 100% in `--extra-picky=no-wildx` Nitpick (`.npk`).

## Building

```bash
export LLVM_BIN=/usr/lib/llvm-20/bin
scripts/toolchain.sh                         # bootstrap pinned Nitpick compiler + runtime
scripts/build.sh -O2 src/npkld.npk build/npkld
```

## Capabilities

- **Output modes**: `-static`, `-static -pie --no-dynamic-linker`, `-pie`, position-dependent dynamic executables, `-shared`, and freestanding `-T <script> --oformat=binary` flat images.
- **Inputs**: ELF64 `ET_REL` (including `SHN_XINDEX` >65,280 sections and `GRP_COMDAT`), `ET_DYN` shared libraries, GNU/SysV/64-bit `/SYM64/`/thin archives (`--whole-archive`, `--as-needed`, `--push-state`/`--pop-state`, `--warn-backrefs`), Debian/Ubuntu `INPUT`/`GROUP`/`AS_NEEDED`/`OUTPUT_FORMAT` implicit scripts, `-T` `MEMORY`/`SECTIONS` scripts, `--version-script`, and `--dynamic-list`.
- **Linking & codegen**: Full System V symbol resolution (`Strong`, `Weak`, `Common`, `Shared`, versioned `@`/`@@`), `--gc-sections` (with `__start_NAME`/`__stop_NAME` retention and `-z start-stop-gc`), `SHF_MERGE` string/constant deduplication, all 25 accepted x86-64 relocation types with exact range checks, `GOTPCRELX`/`REX_GOTPCRELX` relaxations, `GD`/`LD`/`IE`/`LE` TLS model rewrites, local & imported `STT_GNU_IFUNC` (`.iplt` / `R_X86_64_IRELATIVE`), `R_X86_64_COPY` with aliases and `.bss.rel.ro`, canonical PLT pointer equality, `.plt`/`.plt.got`, four-load W^X + RELRO layout (`-z now`/`-z lazy`/`-z relro`/`-z norelro`/`-z max-page-size`), `.gnu.hash`, compacted `.eh_frame` + sorted `.eh_frame_hdr`, preserved `.debug_*` sections with tombstones, deterministic SHA-256 (`--build-id=fast`) & SHA-1 (`--build-id=sha1`) notes, `-Map=FILE`, and `--json-diag`.
- **Diagnostics & exit codes**: `0` clean link, `1` link/input error (`NPKLD-*`), `2` CLI/IO error, `3` internal invariant defect (`failsafe`).

## Architecture

See [roadmap/plan/README.md](roadmap/plan/README.md) for the complete specification (docs 00–05, 40 work packages `WP-00`..`WP-39`, 12 ports `PORT-01`..`PORT-12`, 27 acceptance gates `AT-01`..`AT-27`, and the 6-rung Target Ladder).

## Verification

Run the full 27-gate verification suite:

```bash
bash scripts/verify_all.sh
```
