# `npkld` — Clean-Room System V AMD64 ELF64 Static & Dynamic Linker Written in Nitpick (`Master Blueprint`)

**`npkld`** is a deterministic, data-oriented ELF64 static, PIE, dynamic, shared-library, and freestanding flat-binary linker written **100% in `--extra-picky=no-wildx` Nitpick (`.npk`)**. Modeled on the flat-table determinism of `lld` and `mold` while anchored to Nitpick's `safety > correctness > performance > all else` hierarchy, `npkld` takes the place of `ld.lld` for the links that Nitpick and its tools make:

1. **Zero-Libc Nitpick Self-Linking (`npkc` + `npkrt.o`)**: Links static Nitpick executables directly while respecting `npkrt.o`'s custom `arch_prctl(ARCH_SET_FS)` `%fs:0x70` split-stack TLS layout and two-symbol (`{main, npk_failsafe}`) freestanding floor.
2. **Full `npkcee` & System C17 Compatibility**: Takes the argument lists that `npkcee` passes (doc 00 §1), parses Debian/Ubuntu's implicit ASCII `libc.so` / `libm.so` `GROUP ( ... AS_NEEDED ( ... ) )` scripts, handles static & dynamic `STT_GNU_IFUNC` (`__rela_iplt_start`), and handles the four TLS models (`GD`, `LD`, `IE`, `LE`).
3. **Output-Verified W^X & RELRO Hardening**: Four loads (`R`, `RX`, `RW` made read-only after start, `RW`), no page both writable and executable, a stack that isn't executable, and an audit of each output by a separate reader (doc 04 §2).

## 1. Blueprint Manifest & Reading Order

| File | Scope & Engineering Purpose |
| :--- | :--- |
| [`00-ARCHITECTURE-AND-NITPICK-STRESS-MATRIX.md`](./00-ARCHITECTURE-AND-NITPICK-STRESS-MATRIX.md) | The pipeline, the exact command lines, kinds of output, diagnostics, the **12 ports**, and eight known traps. |
| [`01-ELF64-ARCHIVES-AND-LINKER-SCRIPT-INPUT-SPEC.md`](./01-ELF64-ARCHIVES-AND-LINKER-SCRIPT-INPUT-SPEC.md) | ELF objects and libraries with their limits, groups, mergeable sections, archives and which members are taken, scripts, flat output, versions. |
| [`02-SYMBOL-RESOLUTION-RELOCATIONS-TLS-AND-IFUNC-SPEC.md`](./02-SYMBOL-RESOLUTION-RELOCATIONS-TLS-AND-IFUNC-SPEC.md) | What's kept for each name and how mentions combine, copies and function addresses, the 25 accepted relocations and the refused ones, changed GOT loads, IFUNC, TLS with exact bytes. |
| [`03-SEGMENT-LAYOUT-DYNAMIC-TABLES-RELRO-AND-UNWIND-SPEC.md`](./03-SEGMENT-LAYOUT-DYNAMIC-TABLES-RELRO-AND-UNWIND-SPEC.md) | The four loads with a worked example, dynamic tags, hash, GOT and PLT bytes, `--gc-sections`, unwind tables, debug sections, build ID. |
| [`04-VERIFICATION-ORACLES-AND-TARGET-LADDER.md`](./04-VERIFICATION-ORACLES-AND-TARGET-LADDER.md) | The audit of outputs, comparison with `ld.lld`, damaged inputs, loader and debugger, repeatability, and the **6-rung ladder**. |
| [`05-MASTER-PARALLEL-EXECUTION-PLAN.md`](./05-MASTER-PARALLEL-EXECUTION-PLAN.md) | Stages, **40 work packages**, 27 gates with their answers, dependencies, and the open points. |
| [`npkld-contracts.schema.json`](./npkld-contracts.schema.json) | JSON Schema (2020-12) with three entry points: `DiagnosticReportV1`, `ElfAuditReportV1` and `WorkspaceConfigV1`. The root accepts any of the three. |
| [`npkld-workspace.toml`](./npkld-workspace.toml) | Reference TOML 1.0 toolchain & verification suite configuration (`llvm = "20.1.8"`, `z3 = "4.16.0"`). |

## 2. Status

This is a plan. Nothing in it is built. What it says of other linkers and of glibc was tried with LLD 18.1.3, GNU `ld` 2.42, GCC 13.3 and glibc 2.39 on Ubuntu 24.04; the pinned LLD 20.1.8 decides where they differ. What it says that Nitpick, Z3 or NIKOS will do is a task with a gate, and not a result.
