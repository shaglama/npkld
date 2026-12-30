#!/usr/bin/env python3
"""Independent ELF64 output auditor for npkld (doc 04 section 2, WP-36).

Shares zero code with npkld. Parses an output ELF64 file and optional input
object files, makes its checks (Mapping, Sections, Relro, Exports, GnuHash, Versions, DynamicTags,
Relocations, KeptRelocations, Stubs, UnwindTable, Compressed), and emits ElfAuditReportV1 JSON.
"""

import argparse
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

try:
    from compression import zstd
except ImportError:
    zstd = None  # it came with Python 3.14

AUDIT_VERSION = "1.4.0"

PT_LOAD = 1
PT_DYNAMIC = 2
PT_INTERP = 3
PT_NOTE = 4
PT_PHDR = 6
PT_TLS = 7
PT_GNU_EH_FRAME = 0x6474E550
PT_GNU_STACK = 0x6474E551
PT_GNU_RELRO = 0x6474E552

PF_X = 1
PF_W = 2
PF_R = 4

SHT_NULL = 0
SHT_PROGBITS = 1
SHT_SYMTAB = 2
SHT_STRTAB = 3
SHT_RELA = 4
SHT_HASH = 5
SHT_DYNAMIC = 6
SHT_NOTE = 7
SHT_NOBITS = 8
SHT_REL = 9
SHT_DYNSYM = 11
SHT_INIT_ARRAY = 14
SHT_FINI_ARRAY = 15
SHT_PREINIT_ARRAY = 16
SHT_GROUP = 17
SHT_SYMTAB_SHNDX = 18
SHT_RELR = 19
SHT_CREL = 20
SHT_CREL_LLVM = 0x40000014
SHT_GNU_HASH = 0x6FFFFFF6
SHT_GNU_VERDEF = 0x6FFFFFFD
SHT_GNU_VERNEED = 0x6FFFFFFE
SHT_GNU_VERSYM = 0x6FFFFFFF
SHT_X86_64_UNWIND = 0x70000001

SHF_WRITE = 0x1
SHF_ALLOC = 0x2
SHF_EXECINSTR = 0x4
SHF_MERGE = 0x10
SHF_STRINGS = 0x20
SHF_INFO_LINK = 0x40
SHF_TLS = 0x400
SHF_COMPRESSED = 0x800
SHF_X86_64_LARGE = 0x10000000
SHF_EXCLUDE = 0x80000000

STB_LOCAL = 0
STV_DEFAULT = 0
STV_INTERNAL = 1
STV_HIDDEN = 2
STV_PROTECTED = 3
SHN_UNDEF = 0
SHN_ABS = 0xFFF1
STT_SECTION = 3
STT_TLS = 6
STT_GNU_IFUNC = 10

DT_NULL = 0
DT_NEEDED = 1
DT_PLTRELSZ = 2
DT_PLTGOT = 3
DT_HASH = 4
DT_STRTAB = 5
DT_SYMTAB = 6
DT_RELA = 7
DT_RELASZ = 8
DT_RELAENT = 9
DT_STRSZ = 10
DT_SYMENT = 11
DT_INIT = 12
DT_FINI = 13
DT_SONAME = 14
DT_RPATH = 15
DT_PLTREL = 20
DT_DEBUG = 21
DT_TEXTREL = 22
DT_JMPREL = 23
DT_INIT_ARRAY = 25
DT_FINI_ARRAY = 26
DT_INIT_ARRAYSZ = 27
DT_FINI_ARRAYSZ = 28
DT_RUNPATH = 29
DT_FLAGS = 30
DT_PREINIT_ARRAY = 32
DT_PREINIT_ARRAYSZ = 33
DT_RELRSZ = 35
DT_RELR = 36
DT_RELRENT = 37
DT_GNU_HASH = 0x6FFFFEF5
DT_VERSYM = 0x6FFFFFF0
DT_RELACOUNT = 0x6FFFFFF9
DT_FLAGS_1 = 0x6FFFFFFB
DT_VERDEF = 0x6FFFFFFC
DT_VERDEFNUM = 0x6FFFFFFD
DT_VERNEED = 0x6FFFFFFE
DT_VERNEEDNUM = 0x6FFFFFFF

DF_SYMBOLIC = 0x2
DF_TEXTREL = 0x4
DF_BIND_NOW = 0x8
DF_STATIC_TLS = 0x10
DF_1_NOW = 0x1
DF_1_NODELETE = 0x8
DF_1_PIE = 0x08000000

R_X86_64_NONE = 0
R_X86_64_64 = 1
R_X86_64_PC32 = 2
R_X86_64_GOT32 = 3
R_X86_64_PLT32 = 4
R_X86_64_COPY = 5
R_X86_64_GLOB_DAT = 6
R_X86_64_JUMP_SLOT = 7
R_X86_64_RELATIVE = 8
R_X86_64_GOTPCREL = 9
R_X86_64_32 = 10
R_X86_64_32S = 11
R_X86_64_16 = 12
R_X86_64_PC16 = 13
R_X86_64_8 = 14
R_X86_64_PC8 = 15
R_X86_64_DTPMOD64 = 16
R_X86_64_DTPOFF64 = 17
R_X86_64_TPOFF64 = 18
R_X86_64_TLSGD = 19
R_X86_64_TLSLD = 20
R_X86_64_DTPOFF32 = 21
R_X86_64_GOTTPOFF = 22
R_X86_64_TPOFF32 = 23
R_X86_64_PC64 = 24
R_X86_64_GOTOFF64 = 25
R_X86_64_GOTPC32 = 26
R_X86_64_GOT64 = 27
R_X86_64_GOTPCREL64 = 28
R_X86_64_GOTPC64 = 29
R_X86_64_GOTPLT64 = 30
R_X86_64_PLTOFF64 = 31
R_X86_64_SIZE32 = 32
R_X86_64_SIZE64 = 33
R_X86_64_GOTPC32_TLSDESC = 34
R_X86_64_TLSDESC_CALL = 35
R_X86_64_IRELATIVE = 37
R_X86_64_GOTPCRELX = 41
R_X86_64_REX_GOTPCRELX = 42
PCREL_TYPES = (R_X86_64_PC32, R_X86_64_PLT32, R_X86_64_PC16, R_X86_64_PC8, R_X86_64_PC64)

# What the field of a relocation holds, by its type: a formula, and the width of the field.
# S is the symbol's address, A the addend, P the place, Z the symbol's size, B the start of the
# GOT, T and D the offsets of a thread-local variable from the thread pointer and in its
# block. G is the address of a GOT slot, of which the audit only knows what it must hold.
FIELDS = {
    R_X86_64_64: ("S+A", 8), R_X86_64_32: ("S+A", 4), R_X86_64_32S: ("S+A", 4),
    R_X86_64_16: ("S+A", 2), R_X86_64_8: ("S+A", 1),
    R_X86_64_PC64: ("S+A-P", 8), R_X86_64_PC32: ("S+A-P", 4), R_X86_64_PLT32: ("S+A-P", 4),
    R_X86_64_PC16: ("S+A-P", 2), R_X86_64_PC8: ("S+A-P", 1),
    R_X86_64_GOTPC32: ("B+A-P", 4), R_X86_64_GOTPC64: ("B+A-P", 8), R_X86_64_GOTOFF64: ("S+A-B", 8),
    R_X86_64_PLTOFF64: ("S+A-B", 8),
    R_X86_64_SIZE32: ("Z+A", 4), R_X86_64_SIZE64: ("Z+A", 8),
    R_X86_64_TPOFF32: ("T+A", 4), R_X86_64_TPOFF64: ("T+A", 8),
    R_X86_64_DTPOFF32: ("D+A", 4), R_X86_64_DTPOFF64: ("D+A", 8),
    R_X86_64_GOTPCREL: ("G+A-P", 4), R_X86_64_GOTPCRELX: ("G+A-P", 4), R_X86_64_REX_GOTPCRELX: ("G+A-P", 4),
    R_X86_64_GOTPCREL64: ("G+A-P", 8), R_X86_64_GOT64: ("G+A-B", 8), R_X86_64_GOTPLT64: ("G+A-B", 8),
    R_X86_64_GOT32: ("G+A-B", 4),
    R_X86_64_TLSGD: ("G+A-P", 4), R_X86_64_TLSLD: ("G+A-P", 4), R_X86_64_GOTTPOFF: ("G+A-P", 4),
    R_X86_64_GOTPC32_TLSDESC: ("G+A-P", 4),
    # APX: the same with longer prefixes
    43: ("G+A-P", 4), 44: ("G+A-P", 4), 45: ("G+A-P", 4), 46: ("G+A-P", 4), 47: ("G+A-P", 4), 48: ("G+A-P", 4),
    49: ("G+A-P", 4), 50: ("G+A-P", 4), 51: ("G+A-P", 4),
}
HOLD_ADDRESS = (R_X86_64_GOTPCREL, R_X86_64_GOTPCRELX, R_X86_64_REX_GOTPCRELX, R_X86_64_GOTPCREL64,
                R_X86_64_GOT64, R_X86_64_GOTPLT64, R_X86_64_GOT32, 43, 46, 49)
HOLD_OFFSET = (R_X86_64_GOTTPOFF, 44, 47, 50)


def gnu_hash(name: str) -> int:
    h = 5381
    for b in name.encode("utf-8", errors="surrogateescape"):
        h = ((h << 5) + h + b) & 0xFFFFFFFF
    return h


def sysv_hash(name: str) -> int:
    h = 0
    for b in name.encode("utf-8", errors="surrogateescape"):
        h = ((h << 4) + b) & 0xFFFFFFFF
        h ^= (h >> 24) & 0xF0
        h &= 0x0FFFFFFF
    return h


def align_up(v: int, al: int) -> int:
    return (v + al - 1) & ~(al - 1)


def read_cstr(blob: bytes, off: int) -> str:
    if off < 0 or off >= len(blob):
        return ""
    end = blob.find(b"\x00", off)
    if end == -1:
        end = len(blob)
    return blob[off:end].decode("utf-8", errors="surrogateescape")  # a name may be any bytes


class ElfFile:
    def __init__(self, data: bytes, path: str = "<mem>"):
        self.data = data
        self.path = path
        if len(data) < 64 or data[:4] != b"\x7fELF":
            raise ValueError(f"{path}: not an ELF file")
        if data[4] != 2 or data[5] != 1:
            raise ValueError(f"{path}: not ELF64 little-endian")
        (
            self.e_type,
            self.e_machine,
            self.e_version,
            self.e_entry,
            self.e_phoff,
            self.e_shoff,
            self.e_flags,
            self.e_ehsize,
            self.e_phentsize,
            self.e_phnum,
            self.e_shentsize,
            self.e_shnum,
            self.e_shstrndx,
        ) = struct.unpack_from("<HHIQQQIHHHHHH", data, 16)

        self.phdrs = []
        for i in range(self.e_phnum):
            off = self.e_phoff + i * self.e_phentsize
            if off + 56 > len(data):
                break
            p_type, p_flags, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align = (
                struct.unpack_from("<IIQQQQQQ", data, off)
            )
            self.phdrs.append({
                "idx": i,
                "p_type": p_type,
                "p_flags": p_flags,
                "p_offset": p_offset,
                "p_vaddr": p_vaddr,
                "p_paddr": p_paddr,
                "p_filesz": p_filesz,
                "p_memsz": p_memsz,
                "p_align": p_align,
            })

        self.shdrs = []
        for i in range(self.e_shnum):
            off = self.e_shoff + i * self.e_shentsize
            if off + 64 > len(data):
                break
            (
                sh_name, sh_type, sh_flags, sh_addr, sh_offset,
                sh_size, sh_link, sh_info, sh_addralign, sh_entsize,
            ) = struct.unpack_from("<IIQQQQIIQQ", data, off)
            self.shdrs.append({
                "idx": i,
                "sh_name": sh_name,
                "sh_type": sh_type,
                "sh_flags": sh_flags,
                "sh_addr": sh_addr,
                "sh_offset": sh_offset,
                "sh_size": sh_size,
                "sh_link": sh_link,
                "sh_info": sh_info,
                "sh_addralign": sh_addralign,
                "sh_entsize": sh_entsize,
                "name": "",
            })

        if 0 <= self.e_shstrndx < len(self.shdrs):
            st = self.shdrs[self.e_shstrndx]
            blob = data[st["sh_offset"]: st["sh_offset"] + st["sh_size"]]
            for sh in self.shdrs:
                sh["name"] = read_cstr(blob, sh["sh_name"])

    def section_by_name(self, name: str):
        for sh in self.shdrs[1:]:
            if sh["name"] == name:
                return sh
        return None

    def section_by_type(self, typ: int):
        for sh in self.shdrs[1:]:
            if sh["sh_type"] == typ:
                return sh
        return None

    def section_bytes(self, sh: dict) -> bytes:
        return self.data[sh["sh_offset"]: sh["sh_offset"] + sh["sh_size"]]

    def vaddr_to_foff(self, va: int):
        for p in self.phdrs:
            if p["p_type"] == PT_LOAD and p["p_vaddr"] <= va < p["p_vaddr"] + p["p_filesz"]:
                return p["p_offset"] + (va - p["p_vaddr"])
        return None

    def read_symtab(self, typ: int) -> list:
        sh = self.section_by_type(typ)
        if not sh or sh["sh_link"] >= len(self.shdrs):
            return []
        strtab = self.section_bytes(self.shdrs[sh["sh_link"]])
        raw = self.section_bytes(sh)
        syms = []
        for i in range(len(raw) // 24):
            st_name, st_info, st_other, st_shndx, st_value, st_size = struct.unpack_from(
                "<IBBHQQ", raw, i * 24
            )
            syms.append({
                "idx": i,
                "name": read_cstr(strtab, st_name),
                "st_name": st_name,
                "bind": st_info >> 4,
                "type": st_info & 0xF,
                "vis": st_other & 0x3,
                "shndx": st_shndx,
                "value": st_value,
                "size": st_size,
            })
        return syms

    def read_dynamic(self) -> list:
        sh = self.section_by_type(SHT_DYNAMIC)
        if not sh:
            for p in self.phdrs:
                if p["p_type"] == PT_DYNAMIC:
                    raw = self.data[p["p_offset"]: p["p_offset"] + p["p_filesz"]]
                    break
            else:
                return []
        else:
            raw = self.section_bytes(sh)
        entries = []
        for i in range(len(raw) // 16):
            tag, val = struct.unpack_from("<qQ", raw, i * 16)
            entries.append((tag, val))
            if tag == DT_NULL:
                break
        return entries


def parse_z_flags(args: list) -> dict:
    flags = {
        "execstack": False,
        "bind_now": True,
        "relro": True,
        "max_page_size": 4096,
        "export_dynamic": False,
        "gc_sections": False,
        "emit_relocs": False,
        "has_script": False,
        "has_ver_script": False,
        "has_dyn_list": False,
    }
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-z" and i + 1 < len(args):
            z = args[i + 1]
            i += 2
        elif a.startswith("-z") and len(a) > 2:
            z = a[2:]
            i += 1
        else:
            if a in ("-E", "--export-dynamic"):
                flags["export_dynamic"] = True
            elif a == "--gc-sections":
                flags["gc_sections"] = True
            elif a in ("-q", "--emit-relocs"):
                flags["emit_relocs"] = True
            elif a == "-T" or a.startswith("-T") or a.startswith("--script="):
                flags["has_script"] = True
            elif a.startswith("--version-script"):
                flags["has_ver_script"] = True
            elif a.startswith("--dynamic-list"):
                flags["has_dyn_list"] = True
            i += 1
            continue
        if z == "execstack":
            flags["execstack"] = True
        elif z == "noexecstack":
            flags["execstack"] = False
        elif z == "now":
            flags["bind_now"] = True
        elif z == "lazy":
            flags["bind_now"] = False
        elif z == "relro":
            flags["relro"] = True
        elif z == "norelro":
            flags["relro"] = False
        elif z.startswith("max-page-size="):
            try:
                flags["max_page_size"] = int(z.split("=", 1)[1], 0)
            except ValueError:
                pass
    return flags


def check_mapping(elf: ElfFile, zf: dict) -> dict:
    findings = []
    examined = 0
    loads = [p for p in elf.phdrs if p["p_type"] == PT_LOAD]
    if not loads:
        findings.append("no PT_LOAD program headers")
    pages = []  # (first, last, rights) of the loads so far
    prev_end = None
    for i, p in enumerate(loads):
        examined += 1
        al = p["p_align"]
        if al == 0 or (al & (al - 1)) != 0:
            findings.append(f"LOAD {i}: invalid p_align {al}")
        elif (p["p_offset"] % al) != (p["p_vaddr"] % al):
            findings.append(
                f"LOAD {i}: p_offset {p['p_offset']:#x} != p_vaddr {p['p_vaddr']:#x} mod {al:#x}"
            )
        if p["p_offset"] + p["p_filesz"] > len(elf.data):
            findings.append(f"LOAD {i}: file range exceeds file size")
        if p["p_filesz"] > p["p_memsz"]:
            findings.append(f"LOAD {i}: p_filesz > p_memsz")
        if (p["p_flags"] & PF_W) and (p["p_flags"] & PF_X):
            findings.append(f"LOAD {i}: W^X violation (writable and executable)")
        if prev_end is not None and p["p_vaddr"] < prev_end:
            findings.append(f"LOAD {i}: non-ascending p_vaddr {p['p_vaddr']:#x} < {prev_end:#x}")
        prev_end = p["p_vaddr"] + p["p_memsz"]
        if p["p_memsz"] > 0:
            lo_pg = p["p_vaddr"] >> 12
            hi_pg = (p["p_vaddr"] + p["p_memsz"] - 1) >> 12
            for first, last, rights in pages:
                if rights != p["p_flags"] and max(first, lo_pg) <= min(last, hi_pg):
                    findings.append(f"page {max(first, lo_pg):#x} mapped in two LOADs with differing rights")
            pages.append((lo_pg, hi_pg, p["p_flags"]))

    for p in elf.phdrs:
        if p["p_type"] == PT_GNU_STACK:
            examined += 1
            if (p["p_flags"] & PF_X) and not zf["execstack"]:
                findings.append("PT_GNU_STACK is executable without -z execstack")

    res = "Passed" if not findings else "Failed"
    out = {"name": "Mapping", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


def check_sections(elf: ElfFile) -> dict:
    findings = []
    examined = 0
    loads = [p for p in elf.phdrs if p["p_type"] == PT_LOAD]
    for sh in elf.shdrs[1:]:
        if not (sh["sh_flags"] & SHF_ALLOC):
            continue
        examined += 1
        if (sh["sh_flags"] & SHF_TLS) and sh["sh_type"] == SHT_NOBITS:
            continue
        matched = None
        for p in loads:
            if sh["sh_addr"] >= p["p_vaddr"] and (sh["sh_addr"] + sh["sh_size"]) <= (p["p_vaddr"] + p["p_memsz"]):
                matched = p
                break
        if matched is None:
            findings.append(f"section {sh['name']} ({sh['sh_addr']:#x}+{sh['sh_size']:#x}) not inside any PT_LOAD")
            continue
        file_end_va = matched["p_vaddr"] + matched["p_filesz"]
        if sh["sh_type"] == SHT_NOBITS:
            if sh["sh_addr"] < file_end_va:
                findings.append(f"NOBITS section {sh['name']} overlaps file-backed portion of LOAD")
        else:
            if sh["sh_addr"] + sh["sh_size"] > file_end_va:
                findings.append(f"PROGBITS section {sh['name']} extends past p_filesz")
            expected_off = matched["p_offset"] + (sh["sh_addr"] - matched["p_vaddr"])
            if sh["sh_size"] > 0 and sh["sh_offset"] != expected_off:
                findings.append(
                    f"section {sh['name']} sh_offset {sh['sh_offset']:#x} != {expected_off:#x}"
                )

    tls_phdrs = [p for p in elf.phdrs if p["p_type"] == PT_TLS]
    if tls_phdrs:
        examined += 1
        # The segment is the thread-local sections, whatever their names: first those with
        # contents, then those without.
        tp = tls_phdrs[0]
        parts = [sh for sh in elf.shdrs if sh["sh_flags"] & SHF_TLS and sh["sh_flags"] & SHF_ALLOC]
        exp_al = max((sh["sh_addralign"] or 1 for sh in parts), default=1)
        if tp["p_align"] != exp_al:
            findings.append(f"PT_TLS p_align {tp['p_align']} != expected {exp_al}")
        if (tp["p_vaddr"] % tp["p_align"]) != 0:
            findings.append(f"PT_TLS p_vaddr {tp['p_vaddr']:#x} not aligned to {tp['p_align']}")
        filled = [sh for sh in parts if sh["sh_type"] != SHT_NOBITS]
        file_end = max((sh["sh_addr"] + sh["sh_size"] for sh in filled), default=tp["p_vaddr"])
        if parts and tp["p_vaddr"] != min(sh["sh_addr"] for sh in parts):
            findings.append("PT_TLS does not start with the first thread-local section")
        if tp["p_filesz"] != file_end - tp["p_vaddr"]:
            findings.append(f"PT_TLS p_filesz {tp['p_filesz']:#x} != expected {file_end - tp['p_vaddr']:#x}")
        mem_end = file_end
        for sh in parts:
            if sh["sh_type"] == SHT_NOBITS:
                mem_end = align_up(mem_end, sh["sh_addralign"] or 1) + sh["sh_size"]
        if tp["p_memsz"] != mem_end - tp["p_vaddr"]:
            findings.append(f"PT_TLS p_memsz {tp['p_memsz']:#x} != expected {mem_end - tp['p_vaddr']:#x}")

    res = "Passed" if not findings else "Failed"
    out = {"name": "Sections", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


def check_relro(elf: ElfFile, zf: dict) -> dict:
    relros = [p for p in elf.phdrs if p["p_type"] == PT_GNU_RELRO]
    if not relros:
        return {"name": "Relro", "result": "DoesNotApply", "examined": 0}
    findings = []
    examined = 0
    r = relros[0]
    page = zf["max_page_size"]
    loads = [p for p in elf.phdrs if p["p_type"] == PT_LOAD]
    if not any(p["p_vaddr"] == r["p_vaddr"] for p in loads):
        findings.append("PT_GNU_RELRO does not start at a PT_LOAD start")
    end_va = r["p_vaddr"] + r["p_memsz"]
    if (end_va % page) != 0:
        findings.append(f"PT_GNU_RELRO end {end_va:#x} not aligned to page {page:#x}")
    relro_lo = r["p_vaddr"]
    relro_hi = end_va

    must_be_in = {".dynamic", ".got", ".preinit_array", ".init_array", ".fini_array", ".data.rel.ro", ".bss.rel.ro"}
    for sh in elf.shdrs[1:]:
        # What can't be written anyway needs no protection, and large data gets none.
        if sh["sh_size"] == 0 or sh["sh_flags"] & (SHF_ALLOC | SHF_WRITE | SHF_X86_64_LARGE) != SHF_ALLOC | SHF_WRITE:
            continue
        nm = sh["name"]
        in_relro = (sh["sh_addr"] >= relro_lo and (sh["sh_addr"] + sh["sh_size"]) <= relro_hi)
        if nm in must_be_in:
            examined += 1
            if not in_relro:
                findings.append(f"section {nm} not inside PT_GNU_RELRO")
        elif nm == ".got.plt":
            examined += 1
            if zf["bind_now"] and not in_relro:
                findings.append(".got.plt not inside PT_GNU_RELRO under -z now")
            elif (not zf["bind_now"]) and in_relro:
                findings.append(".got.plt inside PT_GNU_RELRO under -z lazy")
        elif nm in (".data", ".bss") and not sh["sh_flags"] & SHF_TLS:
            examined += 1
            lo = sh["sh_addr"] >> 12
            hi = (sh["sh_addr"] + sh["sh_size"] - 1) >> 12
            if r["p_memsz"] > 0 and lo <= (relro_hi - 1) >> 12 and relro_lo >> 12 <= hi:
                findings.append(f"section {nm} shares a page with PT_GNU_RELRO")
    examined = max(examined, 1)
    res = "Passed" if not findings else "Failed"
    out = {"name": "Relro", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


def first_export(elf: ElfFile, dynsyms: list) -> int:
    """Where the symbols begin that others may look up: .gnu.hash says so, or else what is defined."""
    gh_sh = elf.section_by_type(SHT_GNU_HASH)
    if gh_sh and gh_sh["sh_size"] >= 16:
        return struct.unpack_from("<IIII", elf.section_bytes(gh_sh), 0)[1]
    return next((s["idx"] for s in dynsyms[1:] if s["shndx"] != SHN_UNDEF), len(dynsyms))


def check_exports(elf: ElfFile, link_mode: str, zf: dict, input_paths: list) -> dict:
    has_dyn = any(p["p_type"] == PT_DYNAMIC for p in elf.phdrs)
    if not has_dyn:
        return {"name": "Exports", "result": "DoesNotApply", "examined": 0}
    findings = []
    dynsyms = elf.read_symtab(SHT_DYNSYM)
    examined = len(dynsyms)
    if not dynsyms:
        findings.append("missing .dynsym in dynamic ELF")
        return {"name": "Exports", "result": "Failed", "examined": 0, "findings": findings}
    if dynsyms[0]["name"] != "" or dynsyms[0]["shndx"] != 0 or dynsyms[0]["value"] != 0:
        findings.append(".dynsym[0] is not STN_UNDEF")

    if link_mode == "StaticPie":
        if len(dynsyms) != 1:
            findings.append(f"StaticPie .dynsym must have only entry 0, got {len(dynsyms)}")
        res = "Passed" if not findings else "Failed"
        out = {"name": "Exports", "result": res, "examined": examined}
        if findings:
            out["findings"] = findings[:20]
        return out

    symoffset = first_export(elf, dynsyms)
    if symoffset < 1 or symoffset > len(dynsyms):
        findings.append(f"invalid symoffset {symoffset} for dynsym len {len(dynsyms)}")
        symoffset = min(max(symoffset, 1), len(dynsyms))

    for sym in dynsyms[1:symoffset]:
        if sym["shndx"] != SHN_UNDEF:
            findings.append(f"import dynsym[{sym['idx']}] ({sym['name']}) has non-zero shndx {sym['shndx']}")
    for sym in dynsyms[symoffset:]:
        if sym["shndx"] == SHN_UNDEF and sym["value"] == 0:
            findings.append(f"export dynsym[{sym['idx']}] ({sym['name']}) has SHN_UNDEF and st_value=0")
        if sym["bind"] == STB_LOCAL:
            findings.append(f"export dynsym[{sym['idx']}] ({sym['name']}) has STB_LOCAL")
        if sym["vis"] in (STV_HIDDEN, STV_INTERNAL):
            findings.append(f"export dynsym[{sym['idx']}] ({sym['name']}) has hidden/internal visibility")

    # Independent cross-check from ET_REL inputs when no script/version-script/gc obscures the set.
    if input_paths and link_mode == "SharedDso" and not zf["has_ver_script"] and not zf["gc_sections"]:
        expected = set()
        for p in input_paths:
            d = Path(p).read_bytes()
            if d[:4] == b"\x7fELF":
                obj = ElfFile(d, p)
                if obj.e_type == 1:
                    for s in obj.read_symtab(SHT_SYMTAB):
                        if s["bind"] != STB_LOCAL and s["shndx"] != SHN_UNDEF and s["name"]:
                            if s["vis"] not in (STV_HIDDEN, STV_INTERNAL):
                                base = s["name"].split("@", 1)[0]
                                expected.add(base)
        actual = {s["name"] for s in dynsyms[symoffset:]}
        missing = sorted(expected - actual)
        if missing:
            findings.append(f"missing expected DSO exports: {missing[:10]}")

    res = "Passed" if not findings else "Failed"
    out = {"name": "Exports", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


def check_sysv_hash(elf: ElfFile, sh: dict) -> tuple:
    """The older table, .hash: it lists every dynamic symbol, imports too."""
    raw = elf.section_bytes(sh)
    dynsyms = elf.read_symtab(SHT_DYNSYM)
    if len(raw) < 8:
        return 0, [".hash truncated (<8B)"]
    nbucket, nchain = struct.unpack_from("<II", raw, 0)
    if nchain != len(dynsyms) or nbucket < 1 or len(raw) != 8 + 4 * (nbucket + nchain):
        return 1, [f".hash: nbucket {nbucket}, nchain {nchain}, size {len(raw)} for {len(dynsyms)} symbols"]
    buckets = struct.unpack_from(f"<{nbucket}I", raw, 8)
    chains = struct.unpack_from(f"<{nchain}I", raw, 8 + 4 * nbucket)
    findings = []

    def names_for(name: str) -> list:
        found, idx = [], buckets[sysv_hash(name) % nbucket]
        while idx != 0 and idx < nchain and len(found) <= nchain:
            found.append(idx)
            idx = chains[idx]
        if idx != 0:
            findings.append(f".hash: the chain for {name} doesn't end")
        return found

    for sym in dynsyms[1:]:
        if sym["idx"] not in names_for(sym["name"]):
            findings.append(f"{sym['name']} (idx {sym['idx']}) not found via .hash")
    known = {s["name"] for s in dynsyms}
    for k in range(1000):
        nm = f"__npkld_audit_absent_sym_{k}__"
        if nm not in known and any(dynsyms[i]["name"] == nm for i in names_for(nm)):
            findings.append(f"absent symbol {nm} falsely found in .hash")
    return len(dynsyms) + 1000, findings


def check_gnu_hash(elf: ElfFile) -> dict:
    has_dyn = any(p["p_type"] == PT_DYNAMIC for p in elf.phdrs)
    if not has_dyn:
        return {"name": "GnuHash", "result": "DoesNotApply", "examined": 0}
    findings = []
    gh_sh = elf.section_by_type(SHT_GNU_HASH)
    old_sh = elf.section_by_type(SHT_HASH)
    old_examined = 0
    if old_sh:
        old_examined, findings = check_sysv_hash(elf, old_sh)
    if old_sh and not gh_sh:
        out = {"name": "GnuHash", "result": "Failed" if findings else "Passed", "examined": old_examined}
        if findings:
            out["findings"] = findings[:20]
        return out
    if not gh_sh:
        return {"name": "GnuHash", "result": "Failed", "examined": 0, "findings": ["missing .gnu.hash"]}
    raw = elf.section_bytes(gh_sh)
    if len(raw) < 16:
        return {"name": "GnuHash", "result": "Failed", "examined": 0, "findings": [".gnu.hash truncated (<16B)"]}

    nbuckets, symoffset, bloom_size, bloom_shift = struct.unpack_from("<IIII", raw, 0)
    dynsyms = elf.read_symtab(SHT_DYNSYM)
    nexp = len(dynsyms) - symoffset
    examined = old_examined

    if nbuckets < 1:
        findings.append("nbuckets < 1")
    if bloom_size < 1 or (bloom_size & (bloom_size - 1)) != 0:
        findings.append(f"bloom_size {bloom_size} not power of two")
    if bloom_shift != 26:
        findings.append(f"bloom_shift {bloom_shift} != 26")
    if symoffset < 1 or symoffset > len(dynsyms):
        findings.append(f"symoffset {symoffset} out of range 1..{len(dynsyms)}")
        return {"name": "GnuHash", "result": "Failed", "examined": 1, "findings": findings}

    need_len = 16 + bloom_size * 8 + nbuckets * 4 + nexp * 4
    if len(raw) < need_len:
        findings.append(f".gnu.hash size {len(raw)} < expected {need_len}")
        return {"name": "GnuHash", "result": "Failed", "examined": 1, "findings": findings}

    bloom = list(struct.unpack_from(f"<{bloom_size}Q", raw, 16))
    buckets = list(struct.unpack_from(f"<{nbuckets}I", raw, 16 + bloom_size * 8))
    chains = list(struct.unpack_from(f"<{nexp}I", raw, 16 + bloom_size * 8 + nbuckets * 4))

    if nexp == 0:
        examined += 1
        if nbuckets != 1 or bloom_size != 1 or bloom[0] != 0 or buckets[0] != 0:
            findings.append("zero-export .gnu.hash must have nbuckets=1, bloom=[0], bucket=[0]")
    else:
        # Check every bucket chain terminates cleanly
        for bi, bstart in enumerate(buckets):
            if bstart == 0:
                continue
            if bstart < symoffset or bstart >= len(dynsyms):
                findings.append(f"bucket[{bi}] = {bstart} out of export range")
                continue
            idx = bstart
            terminated = False
            while idx < len(dynsyms):
                ch = chains[idx - symoffset]
                if ch & 1:
                    terminated = True
                    break
                idx += 1
            if not terminated:
                findings.append(f"bucket[{bi}] chain did not terminate")

    def loader_lookup(name: str):
        h = gnu_hash(name)
        word = bloom[(h // 64) % bloom_size]
        mask = (1 << (h & 63)) | (1 << ((h >> bloom_shift) & 63))
        if (word & mask) != mask:
            return None
        b = buckets[h % nbuckets]
        if b == 0 or b < symoffset:
            return None
        idx = b
        while idx < len(dynsyms):
            ch = chains[idx - symoffset]
            if (ch & ~1) == (h & ~1) and dynsyms[idx]["name"] == name:
                return idx
            if ch & 1:
                break
            idx += 1
        return None

    # Look up every exported symbol (allow duplicate base names with versions by checking found index matches name)
    for sym in dynsyms[symoffset:]:
        examined += 1
        found = loader_lookup(sym["name"])
        if found is None:
            findings.append(f"export {sym['name']} (idx {sym['idx']}) not found via .gnu.hash")
        elif dynsyms[found]["name"] != sym["name"]:
            findings.append(f"lookup {sym['name']} returned wrong symbol {dynsyms[found]['name']}")

    # Look up 1,000 non-existent names
    export_names = {s["name"] for s in dynsyms[symoffset:]}
    for k in range(1000):
        nm = f"__npkld_audit_absent_sym_{k}__"
        if nm in export_names:
            continue
        examined += 1
        if loader_lookup(nm) is not None:
            findings.append(f"absent symbol {nm} falsely found in .gnu.hash")
            break

    res = "Passed" if not findings else "Failed"
    out = {"name": "GnuHash", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


def chain(raw: bytes, at: int, layout: str, count: int):
    """`count` records from `at` on. Each one ends with the distance to the next, and the last one with 0."""
    for left in range(count - 1, -1, -1):
        if at < 0 or at + struct.calcsize(layout) > len(raw):
            raise ValueError(f"a record at {at:#x} isn't inside its section")
        record = struct.unpack_from(layout, raw, at)
        if bool(record[-1]) != bool(left):
            raise ValueError(f"the record at {at:#x} says that the next one is {record[-1]} bytes on, and {left} are left")
        yield at, record[:-1]
        at += record[-1]


def check_versions(elf: ElfFile) -> dict:
    """The versions that a library defines (.gnu.version_d), those that the image needs of its libraries
    (.gnu.version_r), and which of all of them each name has (.gnu.version)."""
    defined, needed, names = (elf.section_by_type(t) for t in (SHT_GNU_VERDEF, SHT_GNU_VERNEED, SHT_GNU_VERSYM))
    if not (defined or needed or names):
        return {"name": "Versions", "result": "DoesNotApply", "examined": 0}
    findings, examined = [], 0
    entries = elf.read_dynamic()
    tags = dict(entries)
    for sh, tag, count_tag in ((defined, DT_VERDEF, DT_VERDEFNUM), (needed, DT_VERNEED, DT_VERNEEDNUM), (names, DT_VERSYM, None)):
        if not sh:
            continue
        if tags.get(tag) != sh["sh_addr"]:
            findings.append(f"{sh['name']} is at {sh['sh_addr']:#x}, and .dynamic says {tags.get(tag)}")
        if count_tag and tags.get(count_tag) != sh["sh_info"]:
            findings.append(f"{sh['name']} has {sh['sh_info']} records, and .dynamic says {tags.get(count_tag)}")

    def strings(sh: dict) -> bytes:
        return elf.section_bytes(elf.shdrs[sh["sh_link"]]) if sh["sh_link"] < len(elf.shdrs) else b""

    own, all_of_them = set(), {0: "", 1: ""}  # by number: 0 is for local names, 1 for those without a version

    def enter(number: int, hashed: int, version: str):
        if hashed != sysv_hash(version):
            findings.append(f"version {version} has the hash {hashed:#x}, not {sysv_hash(version):#x}")
        if number in all_of_them and (number, version) != (1, all_of_them[1]):
            findings.append(f"version {version} has the number {number}, as {all_of_them[number]!r} does")
        all_of_them[number] = version

    try:
        if defined:
            raw, text = elf.section_bytes(defined), strings(defined)
            for at, (form, flags, number, count, hashed, first) in chain(raw, 0, "<HHHHIII", defined["sh_info"]):
                parts = [read_cstr(text, name) for _, (name,) in chain(raw, at + first, "<II", count)]
                examined += 1
                # The first record is about the library itself.
                if (form, flags & 1, number == 1) != (1, int(at == 0), at == 0) or not parts:
                    findings.append(f"{defined['name']}+{at:#x}: form {form}, flags {flags}, number {number}, {count} names")
                    continue
                if at == 0:
                    called = [read_cstr(text, v) for t, v in entries if t == DT_SONAME]
                    if called and called != parts:
                        findings.append(f"the library is called {parts} here, and its DT_SONAME is {called}")
                    all_of_them[1] = parts[0]
                enter(number, hashed, parts[0])
                own.add(number)
        if needed:
            raw, text = elf.section_bytes(needed), strings(needed)
            libraries = [read_cstr(text, v) for t, v in entries if t == DT_NEEDED]
            for at, (form, count, file, first) in chain(raw, 0, "<HHIII", needed["sh_info"]):
                library = read_cstr(text, file)
                if form != 1 or library not in libraries:
                    findings.append(f"{needed['name']}+{at:#x}: form {form}, versions of {library}, needed are {libraries}")
                for _, (hashed, flags, number, name) in chain(raw, at + first, "<IHHII", count):
                    examined += 1
                    enter(number, hashed, read_cstr(text, name))
    except ValueError as damaged:
        findings.append(str(damaged))
    if names:
        syms = elf.read_symtab(SHT_DYNSYM)
        raw = elf.section_bytes(names)
        numbers = [n & 0x7FFF for n in struct.unpack(f"<{len(raw) // 2}H", raw[:len(raw) // 2 * 2])]
        if len(numbers) != len(syms):
            findings.append(f"{len(numbers)} numbers for {len(syms)} names")
        for sym, number in zip(syms, numbers):
            examined += 1
            if number not in all_of_them:
                findings.append(f"{sym['name']} has the version {number}, which isn't there")
            elif sym["shndx"] == SHN_UNDEF and number > 1 and number in own:
                findings.append(f"{sym['name']} is another file's, and has the version {all_of_them[number]} of this one")
    elif own or len(all_of_them) > 2:
        findings.append("there are versions, but no .gnu.version")
    out = {"name": "Versions", "result": "Failed" if findings else "Passed", "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


def check_dynamic_tags(elf: ElfFile, link_mode: str, zf: dict) -> dict:
    has_dyn = any(p["p_type"] == PT_DYNAMIC for p in elf.phdrs)
    if not has_dyn:
        return {"name": "DynamicTags", "result": "DoesNotApply", "examined": 0}
    findings = []
    entries = elf.read_dynamic()
    examined = len(entries)
    if not entries or entries[-1][0] != DT_NULL:
        findings.append(".dynamic not terminated by DT_NULL")
    tags = {}
    needed = []
    for t, v in entries:
        if t == DT_NEEDED:
            needed.append(v)
        elif t != DT_NULL:
            tags[t] = v

    def expect_tag(tag: int, want: int, label: str):
        if tag not in tags:
            findings.append(f"missing {label}")
        elif tags[tag] != want:
            findings.append(f"{label} = {tags[tag]:#x}, want {want:#x}")

    sec_sym = elf.section_by_type(SHT_DYNSYM)
    sec_str = elf.section_by_name(".dynstr")
    sec_gh = elf.section_by_type(SHT_GNU_HASH)
    if sec_sym:
        expect_tag(DT_SYMTAB, sec_sym["sh_addr"], "DT_SYMTAB")
        expect_tag(DT_SYMENT, 24, "DT_SYMENT")
    if sec_str:
        expect_tag(DT_STRTAB, sec_str["sh_addr"], "DT_STRTAB")
        expect_tag(DT_STRSZ, sec_str["sh_size"], "DT_STRSZ")
    if sec_gh:
        expect_tag(DT_GNU_HASH, sec_gh["sh_addr"], "DT_GNU_HASH")
    sec_old = elf.section_by_type(SHT_HASH)
    if sec_old:
        expect_tag(DT_HASH, sec_old["sh_addr"], "DT_HASH")
    elif DT_HASH in tags:
        findings.append("DT_HASH without .hash")
    sec_relr = elf.section_by_type(SHT_RELR)
    if sec_relr and sec_relr["sh_size"] > 0:
        expect_tag(DT_RELR, sec_relr["sh_addr"], "DT_RELR")
        expect_tag(DT_RELRSZ, sec_relr["sh_size"], "DT_RELRSZ")
        expect_tag(DT_RELRENT, 8, "DT_RELRENT")
    elif DT_RELR in tags:
        findings.append("DT_RELR without .relr.dyn")

    sec_rd = elf.section_by_name(".rela.dyn")
    sec_rp = elf.section_by_name(".rela.plt")
    sec_gp = elf.section_by_name(".got.plt")
    if sec_rd and sec_rd["sh_size"] > 0:
        expect_tag(DT_RELA, sec_rd["sh_addr"], "DT_RELA")
        expect_tag(DT_RELASZ, sec_rd["sh_size"], "DT_RELASZ")
        expect_tag(DT_RELAENT, 24, "DT_RELAENT")
        raw_rd = elf.section_bytes(sec_rd)
        lead_rel = 0
        for i in range(len(raw_rd) // 24):
            _, r_info, _ = struct.unpack_from("<QQq", raw_rd, i * 24)
            if (r_info & 0xFFFFFFFF) == R_X86_64_RELATIVE:
                lead_rel += 1
            else:
                break
        if lead_rel > 0:
            expect_tag(DT_RELACOUNT, lead_rel, "DT_RELACOUNT")
    if sec_rp and sec_rp["sh_size"] > 0:
        expect_tag(DT_JMPREL, sec_rp["sh_addr"], "DT_JMPREL")
        expect_tag(DT_PLTRELSZ, sec_rp["sh_size"], "DT_PLTRELSZ")
        expect_tag(DT_PLTREL, DT_RELA, "DT_PLTREL")
        if sec_gp:
            expect_tag(DT_PLTGOT, sec_gp["sh_addr"], "DT_PLTGOT")
    if sec_rd and sec_rp and sec_rd["sh_size"] > 0 and sec_rp["sh_size"] > 0:
        if sec_rd["sh_addr"] < sec_rp["sh_addr"] + sec_rp["sh_size"] and sec_rp["sh_addr"] < sec_rd["sh_addr"] + sec_rd["sh_size"]:
            findings.append(".rela.dyn and .rela.plt overlap")

    for sname, t_arr, t_sz in (
        (".preinit_array", DT_PREINIT_ARRAY, DT_PREINIT_ARRAYSZ),
        (".init_array", DT_INIT_ARRAY, DT_INIT_ARRAYSZ),
        (".fini_array", DT_FINI_ARRAY, DT_FINI_ARRAYSZ),
    ):
        sh = elf.section_by_name(sname)
        if sh and sh["sh_size"] > 0:
            expect_tag(t_arr, sh["sh_addr"], f"DT for {sname}")
            expect_tag(t_sz, sh["sh_size"], f"DTSZ for {sname}")

    df = tags.get(DT_FLAGS, 0)
    df1 = tags.get(DT_FLAGS_1, 0)
    if zf["bind_now"]:
        if not (df & DF_BIND_NOW) or not (df1 & DF_1_NOW):
            findings.append("-z now missing DF_BIND_NOW / DF_1_NOW")
    else:
        if (df & DF_BIND_NOW) or (df1 & DF_1_NOW):
            findings.append("-z lazy must not set DF_BIND_NOW / DF_1_NOW")

    if (DT_TEXTREL in tags) != bool(df & DF_TEXTREL):
        findings.append("DT_TEXTREL and DF_TEXTREL don't agree")

    if link_mode in ("PieExec", "StaticPie"):
        if not (df1 & DF_1_PIE):
            findings.append(f"{link_mode} missing DF_1_PIE")
    if link_mode == "StaticPie":
        if needed:
            findings.append("StaticPie must not have DT_NEEDED")
        if any(p["p_type"] == PT_INTERP for p in elf.phdrs):
            findings.append("StaticPie must not have PT_INTERP")

    res = "Passed" if not findings else "Failed"
    out = {"name": "DynamicTags", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


# --- a model of where every input section goes (doc 01 section 1.3, doc 03 section 1)

FAMILIES = (
    ".text", ".rodata", ".data.rel.ro", ".data", ".bss.rel.ro", ".bss", ".tdata", ".tbss",
    ".init_array", ".fini_array", ".preinit_array", ".gcc_except_table", ".lrodata", ".ldata", ".lbss", ".ltext",
)
LINKONCE = {
    "d.rel.ro": ".data.rel.ro", "tb": ".tbss", "td": ".tdata", "t": ".text",
    "r": ".rodata", "d": ".data", "b": ".bss", "lr": ".lrodata", "l": ".ldata", "lb": ".lbss", "wi": ".debug_info",
}
NOT_IN_OUTPUT = {
    SHT_NULL, SHT_SYMTAB, SHT_STRTAB, SHT_RELA, SHT_REL, SHT_CREL, SHT_CREL_LLVM, SHT_GROUP, SHT_SYMTAB_SHNDX,
    0x6FFF4C01, 0x6FFF4C03, 0x6FFF4C04, 0x6FFF4C09,  # notes from LLVM to the linker
    0x6FFFFFF4,  # .sframe, which can't be joined
}


def out_name(name: str) -> str:
    """The name of the output section for an input section."""
    for family in FAMILIES:
        if name == family or name.startswith(family + "."):
            return family
    m = re.match(r"\.gnu\.linkonce\.(d\.rel\.ro|tb|td|wi|[trdb])\.", name)
    return LINKONCE[m.group(1)] if m else name


def goes_out(sh: dict) -> bool:
    name, flags = sh["name"], sh["sh_flags"]
    if sh["sh_type"] in NOT_IN_OUTPUT or flags & SHF_EXCLUDE:
        return False
    if sh["sh_type"] == SHT_X86_64_UNWIND or (name == ".eh_frame" and flags & SHF_ALLOC):
        return False  # goes out record by record
    if name == ".note.gnu.property":
        return False  # the linker writes one of its own
    return bool(flags & SHF_ALLOC) or not name.startswith((".note.GNU-", ".gnu.warning.", ".gnu.lto_"))


# The kinds of sections that relocations for the linker come in.
RELOCATIONS = (SHT_RELA, SHT_CREL, SHT_CREL_LLVM)


def crels(raw: bytes):
    """The same in compact form, where each one only says what is different from the one before."""
    rest = iter(raw)

    def number(signed: bool) -> int:
        value = shift = 0
        for byte in rest:
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return value - (1 << shift) if signed and byte & 64 else value
        raise ValueError("a relocation ends too early")
    front = number(False)
    flags = 3 if front & 4 else 2
    place = symbol = kind = addend = 0
    for _ in range(front >> 3):
        byte = next(rest)
        place += (byte & 127) >> flags
        if byte & 128:
            place += number(False) << 7 - flags
        symbol += number(True) if byte & 1 else 0
        kind += number(True) if byte & 2 else 0
        addend += number(True) if flags == 3 and byte & 4 else 0
        yield place << (front & 3), symbol, kind, addend


def relas(obj: ElfFile, sh: dict):
    """The relocations of one SHT_RELA or SHT_CREL section: offset, symbol, type, addend."""
    if sh["sh_type"] != SHT_RELA:
        yield from crels(obj.section_bytes(sh))
        return
    for r_off, r_info, r_add in struct.iter_unpack("<QQq", obj.section_bytes(sh)):
        yield r_off, r_info >> 32, r_info & 0xFFFFFFFF, r_add


def pieces_of(obj: ElfFile, sh: dict) -> list:
    """(start, bytes) of every entry of a mergeable section, or [] if it stays whole."""
    fl, es, raw = sh["sh_flags"], sh["sh_entsize"], obj.section_bytes(sh)
    if not fl & SHF_MERGE or fl & (SHF_WRITE | SHF_EXECINSTR | SHF_TLS):
        return []
    if sh["sh_type"] == SHT_NOBITS or not raw or not 1 <= es <= 64 or len(raw) % es:
        return []
    if any(r["sh_type"] in RELOCATIONS and r["sh_info"] == sh["idx"] and r["sh_size"] for r in obj.shdrs[1:]):
        return []
    if not fl & SHF_STRINGS:
        return [(i, raw[i:i + es]) for i in range(0, len(raw), es)]
    zero = b"\0" * es
    if es not in (1, 2, 4) or raw[-es:] != zero:
        return []
    out, start = [], 0
    for i in range(0, len(raw), es):
        if raw[i:i + es] == zero:
            out.append((start, raw[start:i + es]))
            start = i + es
    return out


class Placement:
    """Where every section of a list of objects belongs in the output."""

    def __init__(self, objs: list):
        self.whole = {}   # (object, section) -> (output key, offset)
        self.pieces = {}  # (object, section) -> [(start, size, output key, offset)]
        dropped = self.dropped_groups(objs)
        members, pools = {}, {}
        for oi, obj in enumerate(objs):
            unclear = self.unclear(obj)
            for sh in obj.shdrs[1:]:
                at = (oi, sh["idx"])
                if at in dropped or not goes_out(sh):
                    continue
                fl, al = sh["sh_flags"], sh["sh_addralign"] or 1
                key = (out_name(sh["name"]), bool(fl & SHF_ALLOC), bool(fl & SHF_TLS))
                cut = [] if sh["idx"] in unclear else pieces_of(obj, sh)
                if not cut:
                    members.setdefault(key, []).append((at, sh, al))
                    continue
                strings = bool(fl & SHF_STRINGS)
                pool = pools.setdefault((key, strings, sh["sh_entsize"], al if strings else 0), {"al": 1, "in": []})
                pool["al"] = max(pool["al"], al)
                pool["in"].append((at, cut))
        size = {}
        for key, group in members.items():
            if key[0] in (".init_array", ".fini_array"):
                group.sort(key=lambda m: self.priority(m[1]["name"]))
            pos = 0
            for at, sh, al in group:
                pos = align_up(pos, al)
                self.whole[at] = (key, pos)
                pos += sh["sh_size"]
            size[key] = pos
        for (key, *_), pool in pools.items():
            base, pos, known = align_up(size.get(key, 0), pool["al"]), 0, {}
            for at, cut in pool["in"]:
                for start, data in cut:
                    if data not in known:
                        pos = align_up(pos, pool["al"])
                        known[data] = pos
                        pos += len(data)
                    self.pieces.setdefault(at, []).append((start, len(data), key, base + known[data]))
            size[key] = base + pos

    @staticmethod
    def priority(name: str) -> int:
        number = name.split(".", 2)[2] if name.count(".") > 1 else ""
        return int(number) if number.isdigit() and int(number) < 65536 else 65536

    @staticmethod
    def dropped_groups(objs: list) -> set:
        """The members of COMDAT groups that another object has too."""
        dropped, seen = set(), set()
        for oi, obj in enumerate(objs):
            syms = obj.read_symtab(SHT_SYMTAB)
            for sh in obj.shdrs[1:]:
                if sh["sh_type"] != SHT_GROUP:
                    continue
                words = [w for (w,) in struct.iter_unpack("<I", obj.section_bytes(sh))]
                if not words or not words[0] & 1:
                    continue
                sig = syms[sh["sh_info"]]
                name = obj.shdrs[sig["shndx"]]["name"] if sig["type"] == 3 else sig["name"]
                if name in seen:
                    dropped.update((oi, w) for w in words[1:])
                seen.add(name)
        return dropped

    @staticmethod
    def unclear(obj: ElfFile) -> set:
        """Sections that can't be cut up: a reference by their section symbol points outside
        them, or is a distance in code, which doesn't say where its instruction ends."""
        out, syms = set(), obj.read_symtab(SHT_SYMTAB)
        for sh in obj.shdrs[1:]:
            if sh["sh_type"] not in RELOCATIONS:
                continue
            in_code = bool(obj.shdrs[sh["sh_info"]]["sh_flags"] & SHF_EXECINSTR)
            for _, sym, r_type, addend in relas(obj, sh):
                isym = syms[sym]
                if isym["type"] == 3 and isym["shndx"] < len(obj.shdrs):
                    size = obj.shdrs[isym["shndx"]]["sh_size"]
                    if not 0 <= isym["value"] + addend < size or in_code and r_type in PCREL_TYPES:
                        out.add(isym["shndx"])
        return out

    def find(self, at: tuple, offset: int):
        """(output key, offset) of a place in an input section, or None."""
        if at in self.whole:
            key, base = self.whole[at]
            return key, base + offset
        for start, size, key, base in self.pieces.get(at, ()):
            if start <= offset < start + size:
                return key, base + offset - start
        return None


def packed_places(raw: bytes) -> list:
    """Decode .relr.dyn: an even word is a place, an odd one a bitmap of the 63 words behind the last."""
    places, where = [], 0
    for (word,) in struct.iter_unpack("<Q", raw):
        if word & 1 == 0:
            places.append(word)
            where = word + 8
        else:
            places += [where + 8 * bit for bit in range(63) if word >> (bit + 1) & 1]
            where += 63 * 8
    return places


def check_packed(elf: ElfFile, findings: list) -> dict:
    """Which words .relr.dyn moves, and the addresses they hold in the file."""
    sh = elf.section_by_type(SHT_RELR)
    if not sh:
        return {}
    if sh["sh_size"] % 8 != 0 or sh["sh_entsize"] != 8:
        findings.append(f".relr.dyn: size {sh['sh_size']}, entry size {sh['sh_entsize']}")
        return {}
    loads = [p for p in elf.phdrs if p["p_type"] == PT_LOAD]
    held = {}
    for place in packed_places(elf.section_bytes(sh)):
        home = next((p for p in loads if p["p_vaddr"] <= place and place + 8 <= p["p_vaddr"] + p["p_filesz"]), None)
        if home is None:
            findings.append(f".relr.dyn: {place:#x} isn't in the file")
            continue
        if place in held:
            findings.append(f".relr.dyn: {place:#x} is moved twice")
        at = place - home["p_vaddr"] + home["p_offset"]
        held[place] = int.from_bytes(elf.data[at:at + 8], "little")
        if not any(p["p_vaddr"] <= held[place] <= p["p_vaddr"] + p["p_memsz"] for p in loads):
            findings.append(f".relr.dyn: {place:#x} holds {held[place]:#x}, which is no address of the image")
    return held


def check_input_relocs(elf: ElfFile, objs: list, link_mode: str, moved: dict, keeps: bool, findings: list) -> int:
    """Compute every relocated field of the inputs again and compare it with the output.
    `moved` holds what the loader adds the load address to, by place. If the output `keeps`
    relocations, it must have one for each of these fields."""
    placed = Placement(objs)
    kept = {(sh["sh_info"], r_off) for sh in elf.shdrs[1:] if sh["sh_type"] == SHT_RELA and not sh["sh_flags"] & SHF_ALLOC
            for r_off, *_ in relas(elf, sh)}
    headers = {(sh["name"], bool(sh["sh_flags"] & SHF_ALLOC), bool(sh["sh_flags"] & SHF_TLS)): sh
               for sh in elf.shdrs[1:]}
    static = link_mode == "StaticExec"
    globals_ = {s["name"]: s for s in elf.read_symtab(SHT_SYMTAB) if s["name"] and s["shndx"] != SHN_UNDEF}
    examined = 0

    def value(oi: int, isym: dict, addend: int):
        """S + A, or None if this model doesn't say."""
        at = (oi, isym["shndx"])
        if isym["type"] == 3 and at in placed.pieces:
            found = placed.find(at, isym["value"] + addend)
            return headers[found[0]]["sh_addr"] + found[1] if found else None
        if isym["bind"] != STB_LOCAL:
            known = globals_.get(isym["name"]) if static else None
            return known["value"] + addend if known and known["type"] != STT_TLS else None
        if isym["shndx"] == SHN_ABS:
            return isym["value"] + addend
        if isym["type"] in (STT_TLS, STT_GNU_IFUNC):
            return None
        found = placed.find(at, isym["value"])
        return headers[found[0]]["sh_addr"] + found[1] + addend if found else None

    for oi, obj in enumerate(objs):
        syms = obj.read_symtab(SHT_SYMTAB)
        for sh in obj.shdrs[1:]:
            if sh["sh_type"] not in RELOCATIONS or (oi, sh["sh_info"]) not in placed.whole:
                continue
            key, base = placed.whole[(oi, sh["sh_info"])]
            osh = headers.get(key)
            if osh is None:
                if key[1]:
                    findings.append(f"no output section {key[0]}")
                continue  # stripped debug information
            if osh["sh_type"] == SHT_NOBITS:
                continue
            for r_off, sym, r_type, addend in relas(obj, sh):
                S_A = value(oi, syms[sym], addend)
                if S_A is None:
                    continue
                P, dst = osh["sh_addr"] + base + r_off, osh["sh_offset"] + base + r_off
                what = f"{Path(obj.path).name}:{key[0]}+{r_off:#x}"
                jump = r_type == R_X86_64_GOTPCRELX and elf.data[dst - 2] == 0xE9 and elf.data[dst + 3] == 0x90
                if keeps and r_type != R_X86_64_NONE and (osh["idx"], P - jump) not in kept:
                    findings.append(f"{what} type {r_type}: the output doesn't keep it")
                if r_type == R_X86_64_64 and key[1] and not static and syms[sym]["shndx"] != SHN_ABS:
                    examined += 1
                    if moved.get(P) != S_A:
                        findings.append(f"{what}: relative relocation for {moved.get(P)}, want {S_A:#x}")
                    continue
                if r_type == R_X86_64_64 and (static or not key[1]):
                    want, width = S_A, 8
                elif r_type in (R_X86_64_32, R_X86_64_32S):
                    want, width = S_A, 4
                elif r_type in (R_X86_64_PC32, R_X86_64_PLT32):
                    want, width = S_A - P, 4
                elif r_type in (R_X86_64_REX_GOTPCRELX, R_X86_64_GOTPCRELX):
                    op, modrm = elf.data[dst - 2], elf.data[dst - 1]
                    if (op == 0x8D and modrm & 0xC7 == 0x05) or (op == 0x67 and modrm == 0xE8):
                        want, width = S_A - P, 4
                    elif op == 0xE9 and elf.data[dst + 3] == 0x90:
                        want, width, dst = S_A - P + 1, 4, dst - 1
                    else:
                        continue
                else:
                    continue
                examined += 1
                want &= (1 << (8 * width)) - 1
                got = int.from_bytes(elf.data[dst:dst + width], "little")
                if got != want:
                    findings.append(f"{what} type {r_type}: got {got:#x} want {want:#x}")
    return examined


def check_relocations(elf: ElfFile, input_paths: list, link_mode: str, zf: dict) -> dict:
    findings = []
    examined = 0
    dynsyms = elf.read_symtab(SHT_DYNSYM)
    loads = [p for p in elf.phdrs if p["p_type"] == PT_LOAD]

    # Part A: every relocation the output leaves to the loader or to itself.
    moved = check_packed(elf, findings)
    examined += len(moved)
    places = set(moved)
    for rname in (".rela.dyn", ".rela.plt", ".rela.iplt"):
        rsh = elf.section_by_name(rname)
        if not rsh or rsh["sh_size"] == 0:
            continue
        raw_r = elf.section_bytes(rsh)
        seen_non_rel = False
        seen_irel = False
        for i in range(len(raw_r) // 24):
            r_off, r_info, r_add = struct.unpack_from("<QQq", raw_r, i * 24)
            r_sym = r_info >> 32
            r_type = r_info & 0xFFFFFFFF
            examined += 1
            if dynsyms and r_sym >= len(dynsyms):
                findings.append(f"{rname}[{i}]: r_sym {r_sym} >= dynsym len {len(dynsyms)}")
            if not any(p["p_vaddr"] <= r_off < p["p_vaddr"] + p["p_memsz"] for p in loads):
                findings.append(f"{rname}[{i}]: r_offset {r_off:#x} outside PT_LOAD")
            places.add(r_off)
            if rname == ".rela.dyn":
                if r_type == R_X86_64_RELATIVE:
                    if r_off in moved:
                        findings.append(f".rela.dyn[{i}]: {r_off:#x} is moved twice")
                    moved[r_off] = r_add
                    if seen_non_rel:
                        findings.append(f".rela.dyn[{i}]: RELATIVE after non-RELATIVE")
                else:
                    seen_non_rel = True
                if r_type == R_X86_64_IRELATIVE:
                    seen_irel = True
                elif seen_irel:
                    findings.append(f".rela.dyn[{i}]: non-IRELATIVE after IRELATIVE")
            elif rname == ".rela.plt" and r_type != R_X86_64_JUMP_SLOT:
                findings.append(f".rela.plt[{i}]: unexpected r_type {r_type}")
            elif rname == ".rela.iplt" and r_type != R_X86_64_IRELATIVE:
                findings.append(f".rela.iplt[{i}]: unexpected r_type {r_type}")

    # The loader only makes read-only memory writable if it's told to.
    fixed = [p for p in loads if p["p_flags"] & PF_W == 0]
    text = sorted(r_off for r_off in places if any(p["p_vaddr"] <= r_off < p["p_vaddr"] + p["p_memsz"] for p in fixed))
    told = any(tag == DT_TEXTREL for tag, _ in elf.read_dynamic())
    if text and not told:
        findings.append(f"a relocation at {text[0]:#x}, which isn't writable, without DT_TEXTREL")
    if told and not text:
        findings.append("DT_TEXTREL without a relocation in memory that isn't writable")

    # Part B: the fields that the linker filled in itself. With an archive among the
    # inputs, --gc-sections or a script the model can't tell what goes where.
    objs = []
    for p in input_paths:
        data = Path(p).read_bytes()
        if data[:4] != b"\x7fELF":
            objs = None
            break
        obj = ElfFile(data, p)
        if obj.e_type == 1:
            objs.append(obj)
    if objs and not zf["gc_sections"] and not zf["has_script"]:
        examined += check_input_relocs(elf, objs, link_mode, moved, zf["emit_relocs"], findings)

    if examined == 0:
        return {"name": "Relocations", "result": "NotRun", "examined": 0}
    res = "Passed" if not findings else "Failed"
    out = {"name": "Relocations", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


class KeptFields:
    """What the fields of an image's relocations must hold, by its own symbol table."""

    def __init__(self, elf: ElfFile):
        self.elf = elf
        self.syms = elf.read_symtab(SHT_SYMTAB)
        got = elf.section_by_name(".got.plt") or elf.section_by_name(".got")
        self.got = got["sh_addr"] if got else 0
        self.slots = [sh for sh in elf.shdrs[1:] if sh["name"] in (".got", ".got.plt")]
        self.stubs = [sh for sh in elf.shdrs[1:] if sh["name"].startswith((".plt", ".iplt"))]
        self.tls = next((p for p in elf.phdrs if p["p_type"] == PT_TLS), None)
        dynsyms = elf.read_symtab(SHT_DYNSYM)
        self.loader = {}  # what the loader fills in: place -> type, name, addend
        for sh in elf.shdrs[1:]:
            if sh["sh_type"] == SHT_RELA and sh["sh_flags"] & SHF_ALLOC:
                for place, sym, r_type, addend in relas(elf, sh):
                    self.loader[place] = r_type, dynsyms[sym]["name"] if sym < len(dynsyms) else "", addend
        self.loader.update({place: (R_X86_64_RELATIVE, "", held) for place, held in check_packed(elf, []).items()})

    def offset(self, sym: dict) -> int:
        """A thread-local variable's offset in its block. Other symbols have an address."""
        return sym["value"] - (0 if sym["type"] == STT_TLS else self.tls["p_vaddr"])

    def from_pointer(self, sym: dict) -> int:
        end = align_up(self.tls["p_vaddr"] + self.tls["p_memsz"], self.tls["p_align"] or 1)
        return self.tls["p_vaddr"] + self.offset(sym) - end

    def wrong_slot(self, slot: int, sym: dict, r_type: int) -> str:
        """What is wrong with the GOT slot that a field leads to, or ""."""
        if slot % 8 or not any(sh["sh_addr"] <= slot < sh["sh_addr"] + sh["sh_size"] for sh in self.slots):
            return f"leads to {slot:#x}, which is no GOT slot"
        at = self.elf.vaddr_to_foff(slot)
        held = int.from_bytes(self.elf.data[at:at + 8], "little")
        loader = self.loader.get(slot)
        if r_type in HOLD_ADDRESS:
            if loader and loader[0] in (R_X86_64_GLOB_DAT, R_X86_64_JUMP_SLOT):
                same = loader[1] == sym["name"].split("@")[0]  # GNU ld adds the version there
                return "" if same else f"leads to the slot of {loader[1]}"
            if loader and loader[0] == R_X86_64_IRELATIVE:
                return ""
            held = loader[2] if loader else held
            return "" if held == sym["value"] else f"leads to a slot with {held:#x}, not {sym['value']:#x}"
        if r_type in HOLD_OFFSET and not loader and self.tls and sym["shndx"] != SHN_UNDEF:
            want = self.from_pointer(sym) & (1 << 64) - 1
            return "" if held == want else f"leads to a slot with {held:#x}, not {want:#x}"
        return ""

    def wrong(self, field: bytes, place: int, sym: dict, r_type: int, addend: int) -> str:
        """What is wrong with a field that has this relocation, or "" if nothing is."""
        formula, width = FIELDS[r_type]
        base = {"P": place, "B": self.got, "A": 0}[formula[-1]]
        target = int.from_bytes(field, "little", signed=True) - addend + base
        if formula[0] == "G":
            return self.wrong_slot(target, sym, r_type)
        there = sym["shndx"] != SHN_UNDEF
        if formula[0] in "TD" and there and not self.tls:
            return "is about a thread-local variable, and there are none"
        start = self.tls["p_vaddr"] if sym["type"] == STT_TLS and self.tls else 0
        first = {"S": lambda: start + sym["value"], "Z": lambda: sym["size"], "B": lambda: self.got,
                 "T": lambda: self.from_pointer(sym) if there else 0,
                 "D": lambda: self.offset(sym) if there else 0}[formula[0]]()
        if (first - target) % (1 << (8 * width)) == 0:
            return ""
        if formula in ("S+A-P", "S+A-B") and any(0 <= target - sh["sh_addr"] < sh["sh_size"] for sh in self.stubs):
            return ""  # a call by a stub
        return f"leads to {target:#x}, not {first:#x}"


def unpacked(elf: ElfFile, sh: dict):
    """The contents of a section that may be compressed, or None if they can't be read."""
    raw = elf.section_bytes(sh)
    if not sh["sh_flags"] & SHF_COMPRESSED:
        return raw
    if why_not_compressed(sh, raw) or (raw[0] == 2 and not zstd):
        return None
    return zlib.decompress(raw[24:]) if raw[0] == 1 else zstd.decompress(raw[24:])


def check_kept_relocs(elf: ElfFile) -> dict:
    """Relocations that stay in an image say what their fields hold."""
    # Without flags and a number of a section they are the loader's, which a script has taken out of the image.
    tables = [sh for sh in elf.shdrs[1:] if sh["sh_type"] == SHT_RELA and not sh["sh_flags"] & SHF_ALLOC and
              (sh["sh_flags"] or sh["sh_info"])]
    if not tables:
        return {"name": "KeptRelocations", "result": "DoesNotApply", "examined": 0}
    symtab = elf.section_by_type(SHT_SYMTAB)
    findings, examined = [], 0
    fields = KeptFields(elf)
    for sh in tables:
        target = elf.shdrs[sh["sh_info"]] if sh["sh_info"] < len(elf.shdrs) else elf.shdrs[0]
        if sh["name"] != ".rela" + target["name"] or not target["sh_type"] or target["sh_type"] == SHT_NOBITS:
            findings.append(f"{sh['name']} is said to be about section {sh['sh_info']} {target['name']}")
            continue
        if not symtab or sh["sh_link"] != symtab["idx"] or sh["sh_flags"] != SHF_INFO_LINK or \
                sh["sh_entsize"] != 24 or sh["sh_size"] % 24 or sh["sh_offset"] % 8:
            findings.append(f"{sh['name']} has a wrong header")
            continue
        contents = unpacked(elf, target)
        if contents is None:
            continue
        for i, (place, sym, r_type, addend) in enumerate(relas(elf, sh)):
            examined += 1
            what = f"{sh['name']}[{i}] at {place:#x}, type {r_type},"
            if sym >= len(fields.syms):
                findings.append(f"{what} has no symbol {sym}")
            elif r_type not in (R_X86_64_NONE, R_X86_64_TLSDESC_CALL):
                at, width = place - target["sh_addr"], FIELDS.get(r_type, ("", 0))[1]
                if not width or at < 0 or at + width > len(contents):
                    findings.append(f"{what} is of an unknown type or outside its section")
                    continue
                why = fields.wrong(contents[at:at + width], place, fields.syms[sym], r_type, addend)
                if why:
                    findings.append(f"{what} {why}")
    out = {"name": "KeptRelocations", "result": "Failed" if findings else "Passed", "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


def read_uleb(buf: bytes, pos: int):
    val = 0
    sh = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << sh
        if not (b & 0x80):
            return val, pos
        sh += 7
    return val, pos


def read_sleb(buf: bytes, pos: int):
    val = 0
    sh = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << sh
        sh += 7
        if not (b & 0x80):
            if b & 0x40:
                val |= -(1 << sh)
            return val, pos
    return val, pos


def decode_eh_ptr(buf: bytes, pos: int, enc: int, field_va: int):
    if enc == 0xFF:
        return 0, pos
    fmt = enc & 0x0F
    app = enc & 0x70
    if fmt in (0x00, 0x04):
        (v,) = struct.unpack_from("<Q", buf, pos)
        pos += 8
    elif fmt == 0x02:
        (v,) = struct.unpack_from("<H", buf, pos)
        pos += 2
    elif fmt == 0x03:
        (v,) = struct.unpack_from("<I", buf, pos)
        pos += 4
    elif fmt == 0x0A:
        (v,) = struct.unpack_from("<h", buf, pos)
        pos += 2
    elif fmt == 0x0B:
        (v,) = struct.unpack_from("<i", buf, pos)
        pos += 4
    elif fmt == 0x0C:
        (v,) = struct.unpack_from("<q", buf, pos)
        pos += 8
    else:
        return 0, pos
    if app == 0x10 and v:  # DW_EH_PE_pcrel. 0 says that there's none
        v = (field_va + v) & 0xFFFFFFFFFFFFFFFF
    return v, pos


# The code of the PLT, by what it's for. The letters name the distances and the number in it.
ENDBR64 = b"\xf3\x0f\x1e\xfa"
STUB_CODE = [(kind, re.compile(code, re.DOTALL)) for kind, code in (
    ("start", rb"\xff\x35(?P<word>.{4})\xff\x25(?P<slot>.{4})\x0f\x1f\x40\x00"),
    ("jump and request", rb"\xff\x25(?P<slot>.{4})(?P<request>\x68)(?P<n>.{4})\xe9(?P<start>.{4})"),
    ("jump", rb"\xff\x25(?P<slot>.{4})(?:\x66\x90|\x90{10})"),
    ("marked request", ENDBR64 + rb"\x68(?P<n>.{4})\xe9(?P<start>.{4})\x66\x90"),
    ("marked jump", ENDBR64 + rb"\xff\x25(?P<slot>.{4})\x66\x0f\x1f\x44\x00\x00"),
    ("padding", rb"\xcc+"),
)]


def claims_branch_tracking(elf: ElfFile) -> bool:
    """Whether the property note says that each indirect jump leads to an ENDBR64."""
    sh = elf.section_by_name(".note.gnu.property")
    data = elf.section_bytes(sh) if sh else b""
    at = 16
    while at + 12 <= len(data):
        kind, size, value = struct.unpack_from("<III", data, at)
        if kind == 0xC0000002:
            return bool(value & 1)
        at += 8 + align_up(size, 8)
    return False


def check_stubs(elf: ElfFile) -> dict:
    """Decode the PLT. Each stub jumps through a slot that the loader fills. Until it has filled one
    for lazy binding, that leads to the request for the relocation of just this slot."""
    parts = [sh for sh in elf.shdrs[1:] if sh["name"] in (".plt", ".plt.got", ".plt.sec", ".iplt") and
             sh["sh_type"] == SHT_PROGBITS and sh["sh_size"]]
    if not parts:
        return {"name": "Stubs", "result": "DoesNotApply", "examined": 0}
    findings, examined = [], 0
    dynamic = dict(elf.read_dynamic())
    filled = {}  # by the loader: slot -> type
    for sh in elf.shdrs[1:]:
        if sh["sh_type"] == SHT_RELA and sh["sh_flags"] & SHF_ALLOC:
            filled.update({place: r_type for place, _, r_type, _ in relas(elf, sh)})
    lazy = []  # entry n of .rela.plt is for the slot lazy[n]
    if DT_JMPREL in dynamic:
        at, size = elf.vaddr_to_foff(dynamic[DT_JMPREL]), dynamic.get(DT_PLTRELSZ, 0)
        if at is not None:
            lazy = [struct.unpack_from("<Q", elf.data, i)[0] for i in range(at, min(at + size, len(elf.data) - 23), 24)]
    tracked = claims_branch_tracking(elf)
    got = dynamic.get(DT_PLTGOT, 0)
    start, requests, jumps = None, {}, []
    for sh in parts:
        code, at = elf.section_bytes(sh), 0
        while at < len(code):
            where = f"{sh['name']}+{at:#x}"
            kind, m = next(((kind, m) for kind, pattern in STUB_CODE if (m := pattern.match(code, at))), ("", None))
            if m is None:
                findings.append(f"{where}: no known code: {code[at:at + 16].hex()}")
                break
            at = m.end()
            if kind == "padding":
                continue
            examined += 1
            # Distances count from the end of the instruction, which is that of the field.
            to = {name: sh["sh_addr"] + m.end(name) + int.from_bytes(m[name], "little", signed=True)
                  for name in m.groupdict() if name in ("word", "slot", "start")}
            if tracked and kind in ("jump", "jump and request"):
                findings.append(f"{where}: no ENDBR64, though the property note claims it")
            if kind == "start":
                start = sh["sh_addr"] + m.start()
                if (to["word"], to["slot"]) != (got + 8, got + 16):
                    findings.append(f"{where}: uses {to['word']:#x} and {to['slot']:#x}, but the GOT is at {got:#x}")
                continue
            if "slot" in to:
                jumps.append(to["slot"])
                if filled.get(to["slot"]) not in (R_X86_64_JUMP_SLOT, R_X86_64_GLOB_DAT, R_X86_64_IRELATIVE):
                    findings.append(f"{where}: jumps through {to['slot']:#x}, which the loader doesn't fill")
            if "start" in to:
                n = int.from_bytes(m["n"], "little")
                requests[n] = sh["sh_addr"] + (m.start("request") if kind == "jump and request" else m.start())
                if to["start"] != start:
                    findings.append(f"{where}: goes on at {to['start']:#x}, not at the start of .plt")
                if n >= len(lazy) or (kind == "jump and request" and lazy[n] != to["slot"]):
                    findings.append(f"{where}: asks for relocation {n}, which is for another slot")
    for n, slot in enumerate(lazy):
        if filled.get(slot) != R_X86_64_JUMP_SLOT:
            continue
        at = elf.vaddr_to_foff(slot)
        held = int.from_bytes(elf.data[at:at + 8], "little") if at is not None else None
        if held is None or held != requests.get(n):
            findings.append(f"slot {slot:#x} doesn't lead to the request for relocation {n}")
        if jumps.count(slot) != 1:
            findings.append(f"{jumps.count(slot)} stubs jump through the slot {slot:#x}")
    out = {"name": "Stubs", "result": "Failed" if findings else "Passed", "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


def check_unwind_table(elf: ElfFile) -> dict:
    eh_sh = elf.section_by_name(".eh_frame")
    hdr_sh = elf.section_by_name(".eh_frame_hdr")
    if eh_sh and not eh_sh["sh_flags"] & SHF_ALLOC:
        eh_sh = None  # an input's own, which nothing unwinds by
    has_eh_ph = any(p["p_type"] == PT_GNU_EH_FRAME for p in elf.phdrs)
    if not eh_sh and not hdr_sh and not has_eh_ph:
        return {"name": "UnwindTable", "result": "DoesNotApply", "examined": 0}

    findings = []
    examined = 0
    cies = {}  # offset_in_eh -> fde_enc, lsda_enc
    fdes = {}  # fde_va -> pc_begin
    # What can be loaded anywhere holds no address, unless the loader fills it in.
    moves = eh_sh and elf.e_type == 3
    filled = KeptFields(elf).loader if moves else {}

    def pointer(at: int, enc: int, what: str) -> int:
        """The pointer at `at` of .eh_frame, and the end of it."""
        value, end = decode_eh_ptr(raw, at, enc, eh_sh["sh_addr"] + at)
        if moves and value and enc != 0xFF and not enc & 0x70 and eh_sh["sh_addr"] + at not in filled:
            findings.append(f".eh_frame+{at:#x} holds the address of {what} as it is, and it moves")
        return value, end

    if eh_sh:
        raw = elf.section_bytes(eh_sh)
        pos = 0
        while pos + 4 <= len(raw):
            (len32,) = struct.unpack_from("<I", raw, pos)
            if len32 == 0:
                break
            if len32 == 0xFFFFFFFF:
                if pos + 12 > len(raw):
                    findings.append(f".eh_frame truncated 64-bit length at +{pos:#x}")
                    break
                (len64,) = struct.unpack_from("<Q", raw, pos + 4)
                hdr_sz = 12
                rec_end = pos + 12 + len64
            else:
                hdr_sz = 4
                rec_end = pos + 4 + len32
            if rec_end > len(raw) or pos + hdr_sz + 4 > rec_end:
                findings.append(f".eh_frame record at +{pos:#x} exceeds section")
                break
            (cid,) = struct.unpack_from("<I", raw, pos + hdr_sz)
            examined += 1
            if cid == 0:
                # Parse CIE augmentation to recover 'R' encoding
                p = pos + hdr_sz + 4
                ver = raw[p]
                p += 1
                aug_end = raw.find(b"\x00", p, rec_end)
                aug = raw[p:aug_end].decode("ascii", errors="replace") if aug_end != -1 else ""
                p = (aug_end + 1) if aug_end != -1 else rec_end
                _, p = read_uleb(raw, p)  # code_align
                _, p = read_sleb(raw, p)  # data_align
                if ver == 1:
                    p += 1
                else:
                    _, p = read_uleb(raw, p)
                fde_enc, lsda_enc = 0x00, 0xFF
                if aug.startswith("z"):
                    alen, p = read_uleb(raw, p)
                    aend = p + alen
                    for ch in aug[1:]:
                        if ch == "R" and p < aend:
                            fde_enc = raw[p]
                            p += 1
                        elif ch == "L" and p < aend:
                            lsda_enc = raw[p]
                            p += 1
                        elif ch == "P" and p < aend:
                            penc = raw[p]
                            p += 1
                            _, p = pointer(p, penc, "a routine")
                cies[pos] = fde_enc, lsda_enc
            else:
                cie_off = (pos + hdr_sz) - cid
                if cie_off not in cies:
                    findings.append(f".eh_frame FDE at +{pos:#x} has invalid CIE_pointer -> {cie_off:#x}")
                else:
                    fde_enc, lsda_enc = cies[cie_off]
                    pc_begin, p = pointer(pos + hdr_sz + 4, fde_enc, "code")
                    fdes[eh_sh["sh_addr"] + pos] = pc_begin
                    p += decode_eh_ptr(bytes(8), 0, fde_enc & 0x0F, 0)[1]  # how long the code is
                    if lsda_enc != 0xFF and p < rec_end:
                        alen, p = read_uleb(raw, p)
                        size = decode_eh_ptr(bytes(8), 0, lsda_enc, 0)[1]
                        if size <= alen <= rec_end - p:
                            pointer(p, lsda_enc, "language data")
            pos = rec_end

    if hdr_sh:
        hraw = elf.section_bytes(hdr_sh)
        if len(hraw) < 12:
            findings.append(".eh_frame_hdr truncated (<12B)")
        else:
            ver, eh_enc, cnt_enc, tbl_enc = hraw[0], hraw[1], hraw[2], hraw[3]
            if (ver, eh_enc, cnt_enc, tbl_enc) != (1, 0x1B, 0x03, 0x3B):
                findings.append(f".eh_frame_hdr header bytes {hraw[:4].hex()} != 011b033b")
            (eh_rel, fde_cnt) = struct.unpack_from("<iI", hraw, 4)
            eh_ptr = (hdr_sh["sh_addr"] + 4 + eh_rel) & 0xFFFFFFFFFFFFFFFF
            if eh_sh and eh_ptr != eh_sh["sh_addr"]:
                findings.append(f".eh_frame_hdr eh_frame_ptr {eh_ptr:#x} != .eh_frame {eh_sh['sh_addr']:#x}")
            if 12 + fde_cnt * 8 > len(hraw):
                findings.append(f".eh_frame_hdr fde_count {fde_cnt} exceeds section size")
            else:
                prev_pc = None
                for i in range(fde_cnt):
                    pc_r, fde_r = struct.unpack_from("<ii", hraw, 12 + i * 8)
                    pc = (hdr_sh["sh_addr"] + pc_r) & 0xFFFFFFFFFFFFFFFF
                    fva = (hdr_sh["sh_addr"] + fde_r) & 0xFFFFFFFFFFFFFFFF
                    examined += 1
                    if prev_pc is not None and pc <= prev_pc:
                        findings.append(f".eh_frame_hdr not strictly sorted at [{i}]: {pc:#x} <= {prev_pc:#x}")
                    prev_pc = pc
                    if fva not in fdes:
                        findings.append(f".eh_frame_hdr[{i}] points to unknown FDE {fva:#x}")
                    elif fdes[fva] != pc:
                        findings.append(f".eh_frame_hdr[{i}] pc {pc:#x} != FDE initial_location {fdes[fva]:#x}")

    res = "Passed" if not findings else "Failed"
    out = {"name": "UnwindTable", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


def why_not_compressed(sh: dict, raw: bytes) -> str:
    """What is wrong with a compressed section, or "" if nothing is."""
    if sh["sh_flags"] & SHF_ALLOC or sh["sh_type"] == SHT_NOBITS:
        return "is loaded, or has no contents"
    if len(raw) != sh["sh_size"] or len(raw) < 24 or sh["sh_offset"] % 8:
        return "has no complete header at a multiple of 8"
    method, reserved, size, align = struct.unpack_from("<IIQQ", raw)
    if method not in (1, 2) or reserved or align & (align - 1):
        return f"has a wrong header: method {method}, {reserved}, alignment {align}"
    if len(raw) >= size:
        return f"takes {len(raw)} bytes for {size}"
    if method == 2 and not zstd:
        return ""
    stream = zlib.decompressobj() if method == 1 else zstd.ZstdDecompressor()
    try:
        plain = stream.decompress(raw[24:])
    except (zlib.error, zstd.ZstdError if zstd else zlib.error) as exc:
        return f"can't be unpacked: {exc}"
    if not stream.eof or stream.unused_data or len(plain) != size:
        return f"holds {len(plain)} bytes and not {size}, or doesn't end where it should"
    return ""


def check_compressed(elf: ElfFile) -> dict:
    packed = [sh for sh in elf.shdrs[1:] if sh["sh_flags"] & SHF_COMPRESSED]
    if not packed:
        return {"name": "Compressed", "result": "DoesNotApply", "examined": 0}
    whys = [(sh["name"], why_not_compressed(sh, elf.section_bytes(sh))) for sh in packed]
    findings = [f"section {name} {why}" for name, why in whys if why]
    out = {"name": "Compressed", "result": "Failed" if findings else "Passed", "examined": len(packed)}
    if findings:
        out["findings"] = findings[:20]
    return out


def check_tables(elf: ElfFile) -> list:
    """Whatever can be seen from the file alone, without the options and inputs it was made with."""
    return [
        check_gnu_hash(elf),
        check_versions(elf),
        check_kept_relocs(elf),
        check_stubs(elf),
        check_unwind_table(elf),
        check_compressed(elf),
    ]


def audit_elf(output_path: str, link_mode: str, link_args: list, inputs: list) -> dict:
    data = Path(output_path).read_bytes()
    elf = ElfFile(data, output_path)
    sha = hashlib.sha256(data).hexdigest()
    zf = parse_z_flags(link_args)

    checks = [
        check_mapping(elf, zf),
        check_sections(elf),
        check_relro(elf, zf),
        check_exports(elf, link_mode, zf, inputs),
        check_dynamic_tags(elf, link_mode, zf),
        check_relocations(elf, inputs, link_mode, zf),
        *check_tables(elf),
    ]

    return {
        "auditVersion": AUDIT_VERSION,
        "output": output_path,
        "outputSha256": sha,
        "linkMode": link_mode,
        "arguments": link_args,
        "checks": checks,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="npkld independent ELF64 output auditor")
    ap.add_argument("output", help="Path to linked ELF64 output")
    ap.add_argument("--mode", default="StaticExec",
                    choices=["StaticExec", "StaticPie", "DynamicExec", "PieExec", "SharedDso", "FlatBinary"])
    ap.add_argument("--input", action="append", default=[], help="Input .o file(s) used to produce output")
    ap.add_argument("--arg", action="append", default=[], help="Linker CLI argument(s)")
    ap.add_argument("--json-out", help="Write ElfAuditReportV1 JSON to file")
    args = ap.parse_args()

    report = audit_elf(args.output, args.mode, args.arg, args.input)
    txt = json.dumps(report, indent=2)
    if args.json_out:
        Path(args.json_out).write_text(txt + "\n")
    else:
        print(txt)

    failed = [c for c in report["checks"] if c["result"] == "Failed"]
    if failed:
        for c in failed:
            print(f"AUDIT FAIL [{c['name']}]: {c.get('findings', [])}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
