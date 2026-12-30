#!/usr/bin/env python3
"""Compare the ELF64 constants of src/contracts/elf_raw.npk with those of /usr/include/elf.h (WP-03)."""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ELF_RAW = ROOT / "src/contracts/elf_raw.npk"

# What a name of elf_raw.npk is called in /usr/include/elf.h, or how it's made from that.
ALIASES = {
    "SHT_GNU_VERDEF": "SHT_GNU_verdef",
    "SHT_GNU_VERNEED": "SHT_GNU_verneed",
    "SHT_GNU_VERSYM": "SHT_GNU_versym",
    "SEC_ABS": "0xFFFF0000u | SHN_ABS",
    "SEC_COMMON": "0xFFFF0000u | SHN_COMMON",
    **{name: "GNU_" + name for name in ("PROPERTY_STACK_SIZE", "PROPERTY_NO_COPY_ON_PROTECTED", "PROPERTY_MEMORY_SEAL")},
    **{name: "GNU_PROPERTY_" + name for name in (
        "X86_FEATURE_1_AND", "X86_FEATURE_1_IBT", "X86_FEATURE_1_SHSTK", "X86_FEATURE_1_LAM_U48", "X86_FEATURE_1_LAM_U57",
        "X86_ISA_1_NEEDED", "X86_ISA_1_USED", "X86_ISA_1_BASELINE", "X86_ISA_1_V2", "X86_ISA_1_V3", "X86_ISA_1_V4")},
    "PROPERTY_1_NEEDED": "GNU_PROPERTY_1_NEEDED", "PROPERTY_1_INDIRECT_ACCESS": "GNU_PROPERTY_1_NEEDED_INDIRECT_EXTERN_ACCESS",
}
SKIP = {
    "ELF64_EHDR_SIZE", "ELF64_PHDR_SIZE", "ELF64_SHDR_SIZE",
    "ELF64_SYM_SIZE", "ELF64_RELA_SIZE", "ELF64_DYN_SIZE",
    "VER_NDX_LOCAL", "VER_NDX_GLOBAL", "VER_NDX_HIDDEN",
    # Not in glibc's header: the psABI, LLVM, SFrame and the note of systemd define these.
    "SHF_X86_64_LARGE", "SHN_X86_64_LCOMMON", "SEC_LARGE_COMMON", "SHT_GNU_SFRAME", "SHT_CREL", "SHT_CREL_LLVM", "FDO_NAME",
    "SHT_LLVM_LINKER_OPTIONS", "SHT_LLVM_ADDRSIG", "SHT_LLVM_DEPENDENT_LIBRARIES", "SHT_LLVM_CALL_GRAPH_PROFILE",
}
# Not in the header of glibc 2.43 (binutils has them): compared if the header defines them.
YOUNG = re.compile(r"R_X86_64_CODE_[456]_\w+|DT_GNU_FLAGS_1|DF_GNU_1_UNIQUE|GNU_PROPERTY_MEMORY_SEAL|"
                   r"GNU_PROPERTY_X86_FEATURE_1_LAM_\w+")

def parse_npk_val(raw: str) -> int:
    raw = raw.strip()
    m = re.match(r"^0([0-9A-Fa-f]+)hexu(?:8|16|32|64)$", raw)
    if m:
        return int(m.group(1), 16)
    m = re.match(r"^([0-9]+)u(?:8|16|32|64)$", raw)
    if m:
        return int(m.group(1), 10)
    raise ValueError(f"cannot parse npk literal: {raw}")

consts = []
for line in ELF_RAW.read_text().splitlines():
    m = re.match(r"^\s*pub fixed \w+:([A-Z0-9_]+)\s*=\s*([^;]+);", line)
    if not m:
        continue
    name, val = m.group(1), parse_npk_val(m.group(2))
    if name in SKIP:
        continue
    consts.append((name, ALIASES.get(name, name), val))

assert len(consts) >= 100, f"expected >=100 constants, got {len(consts)}"

c_lines = ["#include <elf.h>", "#include <stdio.h>", "#include <stdint.h>", "int main(void) {", "int bad = 0;"]
for npk_name, c_name, val in consts:
    comparison = (
        f'if ((uint64_t)({c_name}) != (uint64_t){val}ULL) {{ '
        f'fprintf(stderr, "MISMATCH {npk_name}: npk=%llu elf.h=%llu\\n", '
        f'(unsigned long long){val}ULL, (unsigned long long)(uint64_t)({c_name})); bad = 1; }}'
    )
    c_lines.extend([f"#ifdef {c_name}", comparison, "#endif"] if YOUNG.fullmatch(c_name) else [comparison])
# Also check struct sizes against Elf64_* types
c_lines.extend([
    'if (sizeof(Elf64_Ehdr) != 64) bad = 1;',
    'if (sizeof(Elf64_Phdr) != 56) bad = 1;',
    'if (sizeof(Elf64_Shdr) != 64) bad = 1;',
    'if (sizeof(Elf64_Sym)  != 24) bad = 1;',
    'if (sizeof(Elf64_Rela) != 24) bad = 1;',
    'if (sizeof(Elf64_Dyn)  != 16) bad = 1;',
    'return bad; }',
])

with tempfile.TemporaryDirectory(prefix="npkld-elfh-") as td:
    c_file = Path(td) / "check.c"
    exe = Path(td) / "check"
    c_file.write_text("\n".join(c_lines) + "\n")
    subprocess.run(["gcc", "-Wall", "-Werror", str(c_file), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True)

young = sum(1 for _, c_name, _ in consts if YOUNG.fullmatch(c_name))
print(f"elf_raw.npk check pass: {len(consts) - young} constants + 6 Elf64 struct sizes match /usr/include/elf.h")
