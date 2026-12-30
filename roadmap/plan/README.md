# `npkld` — Clean-Room System V AMD64 ELF64 Static & Dynamic Linker Written in Nitpick (`Master Blueprint`)

**`npkld`** is a deterministic, data-oriented ELF64 static, PIE, dynamic, shared-library, and freestanding flat-binary linker written **100% in `--extra-picky=no-wildx` Nitpick (`.npk`)**. Modeled on the flat-table determinism of `lld` and `mold` while anchored to Nitpick's `safety > correctness > performance > all else` hierarchy, `npkld` takes the place of `ld.lld` for the links that Nitpick and its tools make:

1. **Zero-Libc Nitpick Self-Linking (`npkc` + `npkrt.o`)**: Links static Nitpick executables directly while respecting `npkrt.o`'s custom `arch_prctl(ARCH_SET_FS)` `%fs:0x70` split-stack TLS layout and two-symbol (`{main, npk_failsafe}`) freestanding floor.
2. **Full `npkcee` & System C17 Compatibility**: Takes the argument lists that `npkcee` passes (doc 00 §1), parses Debian/Ubuntu's implicit ASCII `libc.so` / `libm.so` `GROUP ( ... AS_NEEDED ( ... ) )` scripts, handles static & dynamic `STT_GNU_IFUNC` (`__rela_iplt_start`), and handles the four TLS models (`GD`, `LD`, `IE`, `LE`) and TLS descriptors.
3. **Output-Verified W^X & RELRO Hardening**: Four loads (`R`, `RX`, `RW` made read-only after start, `RW`), and two more if there's large data; no page both writable and executable unless `-N` asks for it, a stack that isn't executable, and a separate reader of ELF that audits the outputs of the tests (doc 04 §2).

## 1. Blueprint Manifest & Reading Order

| File | Scope & Engineering Purpose |
| :--- | :--- |
| [`00-ARCHITECTURE-AND-NITPICK-STRESS-MATRIX.md`](./00-ARCHITECTURE-AND-NITPICK-STRESS-MATRIX.md) | What Nitpick and `npkcee` ask of a linker, the pipeline, kinds of output, diagnostics, the **12 ports**, and known traps. |
| [`01-ELF64-ARCHIVES-AND-LINKER-SCRIPT-INPUT-SPEC.md`](./01-ELF64-ARCHIVES-AND-LINKER-SCRIPT-INPUT-SPEC.md) | ELF objects and libraries with their limits, groups, mergeable sections, archives and which members are taken, GCC's code for link-time optimization, scripts, flat output, versions. |
| [`02-SYMBOL-RESOLUTION-RELOCATIONS-TLS-AND-IFUNC-SPEC.md`](./02-SYMBOL-RESOLUTION-RELOCATIONS-TLS-AND-IFUNC-SPEC.md) | What's kept for each name and how mentions combine, copies and function addresses, the 42 accepted relocations and the refused ones, changed GOT loads, functions that check their stack, IFUNC, TLS with exact bytes. |
| [`03-SEGMENT-LAYOUT-DYNAMIC-TABLES-RELRO-AND-UNWIND-SPEC.md`](./03-SEGMENT-LAYOUT-DYNAMIC-TABLES-RELRO-AND-UNWIND-SPEC.md) | The loads with worked examples, dynamic tags, hash, packed relocations, GOT and PLT bytes, `--gc-sections`, unwind tables, debug sections, build ID, joined objects, compressed debug sections, relocations that stay. |
| [`04-VERIFICATION-ORACLES-AND-TARGET-LADDER.md`](./04-VERIFICATION-ORACLES-AND-TARGET-LADDER.md) | The audit of outputs, small links with known results, comparison with `ld.lld`, damaged inputs, loader and debugger, repeatability, and the **6-rung ladder**. |
| [`05-MASTER-PARALLEL-EXECUTION-PLAN.md`](./05-MASTER-PARALLEL-EXECUTION-PLAN.md) | Stages, **40 work packages** with their files, 32 gates with their answers, dependencies, and what is left out. |
| [`npkld-contracts.schema.json`](./npkld-contracts.schema.json) | JSON Schema (2020-12) with three entry points: `DiagnosticReportV1`, `ElfAuditReportV1` and `WorkspaceConfigV1`. The root accepts any of the three. |
| [`npkld-workspace.toml`](./npkld-workspace.toml) | An example of a `WorkspaceConfigV1`. Nothing reads it; the versions that count are in `tests/tools.toml`. |

## 2. Status

The plan has been carried out. Since then these documents are the specification of what there is: they say what `npkld` does, down to single bytes, and why. Whoever changes that, changes them too. How the program is built, and how to use it, is in [docs/](../../docs/ARCHITECTURE.md).

What the plan says of other linkers and of glibc was first tried with LLD 18.1.3, GNU `ld` 2.42, GCC 13.3 and glibc 2.39. The gates now compare with LLD 20.1.8, GNU `ld` 2.46, GCC 15.2 and glibc 2.43 ([docs/PINS.md](../../docs/PINS.md)), and these decide.
