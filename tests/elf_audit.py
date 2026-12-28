#!/usr/bin/env python3
"""Independent ELF64 output auditor for npkld (doc 04 section 2, WP-36).

Shares zero code with npkld. Parses an output ELF64 file and optional input
object files, verifies all 8 checks (Mapping, Sections, Relro, Exports,
GnuHash, DynamicTags, Relocations, UnwindTable), and emits ElfAuditReportV1 JSON.
"""

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

AUDIT_VERSION = "1.0.0"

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
SHT_DYNAMIC = 6
SHT_NOTE = 7
SHT_NOBITS = 8
SHT_DYNSYM = 11
SHT_INIT_ARRAY = 14
SHT_FINI_ARRAY = 15
SHT_PREINIT_ARRAY = 16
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
SHF_TLS = 0x400

STB_LOCAL = 0
STV_DEFAULT = 0
STV_INTERNAL = 1
STV_HIDDEN = 2
STV_PROTECTED = 3
SHN_UNDEF = 0
SHN_ABS = 0xFFF1

DT_NULL = 0
DT_NEEDED = 1
DT_PLTRELSZ = 2
DT_PLTGOT = 3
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
DT_JMPREL = 23
DT_INIT_ARRAY = 25
DT_FINI_ARRAY = 26
DT_INIT_ARRAYSZ = 27
DT_FINI_ARRAYSZ = 28
DT_RUNPATH = 29
DT_FLAGS = 30
DT_PREINIT_ARRAY = 32
DT_PREINIT_ARRAYSZ = 33
DT_GNU_HASH = 0x6FFFFEF5
DT_VERSYM = 0x6FFFFFF0
DT_RELACOUNT = 0x6FFFFFF9
DT_FLAGS_1 = 0x6FFFFFFB
DT_VERDEF = 0x6FFFFFFC
DT_VERDEFNUM = 0x6FFFFFFD
DT_VERNEED = 0x6FFFFFFE
DT_VERNEEDNUM = 0x6FFFFFFF

DF_SYMBOLIC = 0x2
DF_BIND_NOW = 0x8
DF_STATIC_TLS = 0x10
DF_1_NOW = 0x1
DF_1_NODELETE = 0x8
DF_1_PIE = 0x08000000

R_X86_64_NONE = 0
R_X86_64_64 = 1
R_X86_64_PC32 = 2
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
R_X86_64_PC64 = 24
R_X86_64_SIZE32 = 32
R_X86_64_SIZE64 = 33
R_X86_64_IRELATIVE = 37
R_X86_64_GOTPCRELX = 41
R_X86_64_REX_GOTPCRELX = 42


def gnu_hash(name: str) -> int:
    h = 5381
    for b in name.encode("utf-8"):
        h = ((h << 5) + h + b) & 0xFFFFFFFF
    return h


def align_up(v: int, al: int) -> int:
    return (v + al - 1) & ~(al - 1)


def read_cstr(blob: bytes, off: int) -> str:
    if off < 0 or off >= len(blob):
        return ""
    end = blob.find(b"\x00", off)
    if end == -1:
        end = len(blob)
    return blob[off:end].decode("utf-8", errors="replace")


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
    page_rights = {}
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
            for pg in range(lo_pg, hi_pg + 1):
                if pg in page_rights and page_rights[pg] != p["p_flags"]:
                    findings.append(f"page {pg:#x} mapped in two LOADs with differing rights")
                page_rights[pg] = p["p_flags"]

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
        tp = tls_phdrs[0]
        tdata = elf.section_by_name(".tdata")
        tbss = elf.section_by_name(".tbss")
        exp_al = max(tdata["sh_addralign"] if tdata else 1, tbss["sh_addralign"] if tbss else 1)
        if tp["p_align"] != exp_al:
            findings.append(f"PT_TLS p_align {tp['p_align']} != expected {exp_al}")
        if (tp["p_vaddr"] % tp["p_align"]) != 0:
            findings.append(f"PT_TLS p_vaddr {tp['p_vaddr']:#x} not aligned to {tp['p_align']}")
        if tdata:
            if tp["p_vaddr"] != tdata["sh_addr"] or tp["p_filesz"] != tdata["sh_size"]:
                findings.append("PT_TLS does not match .tdata vaddr/filesz")
        elif tp["p_filesz"] != 0:
            findings.append("PT_TLS p_filesz != 0 without .tdata")
        if tbss:
            tb_start = align_up(tp["p_vaddr"] + tp["p_filesz"], tbss["sh_addralign"] or 1)
            exp_memsz = (tb_start + tbss["sh_size"]) - tp["p_vaddr"]
            if tp["p_memsz"] != exp_memsz:
                findings.append(f"PT_TLS p_memsz {tp['p_memsz']:#x} != expected {exp_memsz:#x}")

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
    relro_pages = set(range(relro_lo >> 12, ((relro_hi - 1) >> 12) + 1)) if r["p_memsz"] > 0 else set()

    must_be_in = {".dynamic", ".got", ".preinit_array", ".init_array", ".fini_array", ".data.rel.ro", ".bss.rel.ro"}
    for sh in elf.shdrs[1:]:
        if sh["sh_size"] == 0 or not (sh["sh_flags"] & SHF_ALLOC):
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
        elif nm in (".data", ".bss"):
            examined += 1
            lo = sh["sh_addr"] >> 12
            hi = (sh["sh_addr"] + sh["sh_size"] - 1) >> 12
            if any(pg in relro_pages for pg in range(lo, hi + 1)):
                findings.append(f"section {nm} shares a page with PT_GNU_RELRO")
    examined = max(examined, 1)
    res = "Passed" if not findings else "Failed"
    out = {"name": "Relro", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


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

    gh_sh = elf.section_by_type(SHT_GNU_HASH)
    symoffset = 1
    if gh_sh and gh_sh["sh_size"] >= 16:
        _, symoffset, _, _ = struct.unpack_from("<IIII", elf.section_bytes(gh_sh), 0)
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


def check_gnu_hash(elf: ElfFile) -> dict:
    has_dyn = any(p["p_type"] == PT_DYNAMIC for p in elf.phdrs)
    if not has_dyn:
        return {"name": "GnuHash", "result": "DoesNotApply", "examined": 0}
    findings = []
    gh_sh = elf.section_by_type(SHT_GNU_HASH)
    if not gh_sh:
        return {"name": "GnuHash", "result": "Failed", "examined": 0, "findings": ["missing .gnu.hash"]}
    raw = elf.section_bytes(gh_sh)
    if len(raw) < 16:
        return {"name": "GnuHash", "result": "Failed", "examined": 0, "findings": [".gnu.hash truncated (<16B)"]}

    nbuckets, symoffset, bloom_size, bloom_shift = struct.unpack_from("<IIII", raw, 0)
    dynsyms = elf.read_symtab(SHT_DYNSYM)
    nexp = len(dynsyms) - symoffset
    examined = 0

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
        examined = 1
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


def classify_out_name(sh: dict) -> str:
    fl = sh["sh_flags"]
    nm = sh["name"]
    if fl & SHF_EXECINSTR:
        if nm in (".init", ".fini"):
            return nm
        return ".text"
    if fl & SHF_WRITE:
        if nm.startswith(".preinit_array"):
            return ".preinit_array"
        if nm.startswith(".init_array"):
            return ".init_array"
        if nm.startswith(".fini_array"):
            return ".fini_array"
        if nm.startswith(".data.rel.ro"):
            return ".data.rel.ro"
        return ".bss" if sh["sh_type"] == SHT_NOBITS else ".data"
    if nm == ".eh_frame" or sh["sh_type"] == SHT_X86_64_UNWIND:
        return ".eh_frame"
    if sh["sh_type"] == SHT_NOTE or nm.startswith(".note"):
        return nm
    return ".rodata"


def is_merge_sec(sh: dict, reloc_targets: set, obj_idx: int) -> bool:
    fl = sh["sh_flags"]
    if sh["sh_type"] == SHT_NOBITS or sh["sh_size"] == 0:
        return False
    if not (fl & SHF_ALLOC) or not (fl & SHF_MERGE):
        return False
    if (fl & SHF_WRITE) or (fl & SHF_EXECINSTR):
        return False
    if (obj_idx, sh["idx"]) in reloc_targets:
        return False
    es = sh["sh_entsize"]
    if fl & SHF_STRINGS:
        return es in (1, 2, 4) and (sh["sh_size"] % es) == 0
    return 1 <= es <= 64 and (sh["sh_size"] % es) == 0


def split_merge_frags_py(obj: ElfFile, sh: dict) -> list:
    raw = obj.section_bytes(sh)
    es = sh["sh_entsize"]
    al = max(sh["sh_addralign"] or 1, es)
    fl = sh["sh_flags"] & (SHF_ALLOC | SHF_MERGE | SHF_STRINGS)
    is_str = bool(sh["sh_flags"] & SHF_STRINGS)
    if is_str and raw[-es:] != (b"\x00" * es):
        return []
    frags = []
    pos = 0
    while pos < len(raw):
        start = pos
        if is_str:
            while pos < len(raw):
                z = raw[pos:pos + es] == (b"\x00" * es)
                pos += es
                if z:
                    break
        else:
            pos += es
        frags.append((start, pos - start, al, es, fl, raw[start:pos]))
    return frags


def check_relocations(elf: ElfFile, input_paths: list, link_mode: str, zf: dict) -> dict:
    findings = []
    examined = 0
    dynsyms = elf.read_symtab(SHT_DYNSYM)
    loads = [p for p in elf.phdrs if p["p_type"] == PT_LOAD]

    # Part A: validate all output dynamic relocation tables (.rela.dyn, .rela.plt, .rela.iplt).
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
            if rname == ".rela.dyn":
                if r_type == R_X86_64_RELATIVE:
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

    # Part B: for static non-GC non-script links with ET_REL inputs, independently recompute
    # every input relocation byte-for-byte.
    if not input_paths:
        if examined == 0:
            return {"name": "Relocations", "result": "NotRun", "examined": 0}
        res = "Passed" if not findings else "Failed"
        out = {"name": "Relocations", "result": res, "examined": examined}
        if findings:
            out["findings"] = findings[:20]
        return out

    if link_mode == "StaticExec" and not zf["gc_sections"] and not zf["has_script"]:
        out_syms = {}
        for sym in elf.read_symtab(SHT_SYMTAB):
            if sym["name"] and sym["bind"] != STB_LOCAL:
                out_syms[sym["name"]] = sym
        out_secs = {sh["name"]: sh for sh in elf.shdrs[1:]}

        in_objs = []
        for p in input_paths:
            data = Path(p).read_bytes()
            if data[:4] == b"\x7fELF":
                obj = ElfFile(data, p)
                if obj.e_type == 1:
                    in_objs.append(obj)

        reloc_targets = set()
        for oi, obj in enumerate(in_objs):
            for sh in obj.shdrs[1:]:
                if sh["sh_type"] == SHT_RELA and sh["sh_size"] > 0:
                    reloc_targets.add((oi, sh["sh_info"]))

        merged_secs = {}
        for oi, obj in enumerate(in_objs):
            for sh in obj.shdrs[1:]:
                if is_merge_sec(sh, reloc_targets, oi):
                    frags = split_merge_frags_py(obj, sh)
                    if frags:
                        merged_secs[(oi, sh["idx"])] = frags

        sec_offsets = {}
        cur_sizes = {}
        merge_key_to_out = {}
        for load_target in (0, 1, 2, 3):
            for nb_pass in (0, 1):
                for oi, obj in enumerate(in_objs):
                    for sh in obj.shdrs[1:]:
                        if not (sh["sh_flags"] & SHF_ALLOC) or (oi, sh["idx"]) in merged_secs:
                            continue
                        oname = classify_out_name(sh)
                        if oname == ".eh_frame":
                            continue
                        is_nb = sh["sh_type"] == SHT_NOBITS
                        if (nb_pass == 0 and is_nb) or (nb_pass == 1 and not is_nb):
                            continue
                        fl = sh["sh_flags"]
                        if fl & SHF_EXECINSTR:
                            lidx = 1
                        elif fl & SHF_WRITE:
                            lidx = 2 if oname in (".preinit_array", ".init_array", ".fini_array", ".data.rel.ro") else 3
                        else:
                            lidx = 0
                        if lidx != load_target:
                            continue
                        al = sh["sh_addralign"] or 1
                        cur = cur_sizes.get(oname, 0)
                        aligned = align_up(cur, al)
                        sec_offsets[(oi, sh["idx"])] = (oname, aligned)
                        cur_sizes[oname] = aligned + sh["sh_size"]
                if load_target == 0 and nb_pass == 0:
                    for (oi, shndx), frags in merged_secs.items():
                        for src_off, fsz, al, es, fl, fbytes in frags:
                            k = (fl, es, al, fbytes)
                            if k not in merge_key_to_out:
                                cur = cur_sizes.get(".rodata", 0)
                                aligned = align_up(cur, al)
                                merge_key_to_out[k] = (".rodata", aligned)
                                cur_sizes[".rodata"] = aligned + fsz

        def resolve_merged(oi: int, shndx: int, off_in_sec: int):
            for src_off, fsz, al, es, fl, fbytes in merged_secs[(oi, shndx)]:
                if src_off <= off_in_sec < src_off + fsz:
                    oname, ooff = merge_key_to_out[(fl, es, al, fbytes)]
                    return out_secs[oname]["sh_addr"] + ooff + (off_in_sec - src_off)
            return None

        for oi, obj in enumerate(in_objs):
            in_syms = obj.read_symtab(SHT_SYMTAB)
            for sh in obj.shdrs[1:]:
                if sh["sh_type"] != SHT_RELA:
                    continue
                target_idx = sh["sh_info"]
                if (oi, target_idx) not in sec_offsets:
                    continue
                oname, off_in_out = sec_offsets[(oi, target_idx)]
                if oname == ".eh_frame":
                    continue
                osh = out_secs.get(oname)
                if osh is None or osh["sh_type"] == SHT_NOBITS:
                    continue
                sec_va = osh["sh_addr"] + off_in_out
                sec_foff = osh["sh_offset"] + off_in_out
                rela_raw = obj.section_bytes(sh)
                for ri in range(len(rela_raw) // 24):
                    r_off, r_info, r_add = struct.unpack_from("<QQq", rela_raw, ri * 24)
                    r_sym = r_info >> 32
                    r_type = r_info & 0xFFFFFFFF
                    if r_type == R_X86_64_NONE:
                        continue
                    examined += 1
                    isym = in_syms[r_sym]
                    add_eff = r_add
                    if isym["type"] == 3 and (oi, isym["shndx"]) in merged_secs:
                        bias = 4 if r_type in (R_X86_64_PC32, R_X86_64_PLT32, R_X86_64_PC16, R_X86_64_PC8, R_X86_64_PC64) else 0
                        mv = resolve_merged(oi, isym["shndx"], isym["value"] + r_add + bias)
                        S = mv - bias
                        add_eff = 0
                    elif isym["bind"] != STB_LOCAL and isym["name"]:
                        gs = out_syms.get(isym["name"])
                        if gs is None:
                            continue
                        S = gs["value"]
                    elif isym["shndx"] == SHN_ABS:
                        S = isym["value"]
                    elif (oi, isym["shndx"]) in merged_secs:
                        S = resolve_merged(oi, isym["shndx"], isym["value"])
                    elif (oi, isym["shndx"]) in sec_offsets:
                        toname, toff = sec_offsets[(oi, isym["shndx"])]
                        S = out_secs[toname]["sh_addr"] + toff + isym["value"]
                    else:
                        S = 0
                    P = sec_va + r_off
                    dst = sec_foff + r_off
                    if r_type == R_X86_64_64:
                        want = (S + add_eff) & 0xFFFFFFFFFFFFFFFF
                        (got,) = struct.unpack_from("<Q", elf.data, dst)
                        if got != want:
                            findings.append(f"{obj.path}+{r_off:#x} R_X86_64_64: got {got:#x} want {want:#x}")
                    elif r_type in (R_X86_64_PC32, R_X86_64_PLT32):
                        want = (S + add_eff - P) & 0xFFFFFFFF
                        (got,) = struct.unpack_from("<I", elf.data, dst)
                        if got != want:
                            findings.append(f"{obj.path}+{r_off:#x} PC32/PLT32: got {got:#x} want {want:#x}")
                    elif r_type in (R_X86_64_32, R_X86_64_32S):
                        want = (S + add_eff) & 0xFFFFFFFF
                        (got,) = struct.unpack_from("<I", elf.data, dst)
                        if got != want:
                            findings.append(f"{obj.path}+{r_off:#x} 32/32S: got {got:#x} want {want:#x}")
                    elif r_type in (R_X86_64_REX_GOTPCRELX, R_X86_64_GOTPCRELX):
                        op = elf.data[dst - 2]
                        modrm = elf.data[dst - 1]
                        if op == 0x8D and (modrm & 0xC7) == 0x05:
                            want = (S - P - 4) & 0xFFFFFFFF
                            (got,) = struct.unpack_from("<I", elf.data, dst)
                            if got != want:
                                findings.append(f"{obj.path}+{r_off:#x} relaxed GOTPCRELX lea: got {got:#x} want {want:#x}")
                        elif op == 0x67 and modrm == 0xE8:
                            want = (S - P - 4) & 0xFFFFFFFF
                            (got,) = struct.unpack_from("<I", elf.data, dst)
                            if got != want:
                                findings.append(f"{obj.path}+{r_off:#x} relaxed GOTPCRELX call: got {got:#x} want {want:#x}")
                        elif op == 0xE9 and elf.data[dst + 3] == 0x90:
                            want = (S - P - 3) & 0xFFFFFFFF
                            (got,) = struct.unpack_from("<I", elf.data, dst - 1)
                            if got != want:
                                findings.append(f"{obj.path}+{r_off:#x} relaxed GOTPCRELX jmp: got {got:#x} want {want:#x}")

    res = "Passed" if not findings else "Failed"
    out = {"name": "Relocations", "result": res, "examined": examined}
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
    if app == 0x10:  # DW_EH_PE_pcrel
        v = (field_va + v) & 0xFFFFFFFFFFFFFFFF
    return v, pos


def check_unwind_table(elf: ElfFile) -> dict:
    eh_sh = elf.section_by_name(".eh_frame")
    hdr_sh = elf.section_by_name(".eh_frame_hdr")
    has_eh_ph = any(p["p_type"] == PT_GNU_EH_FRAME for p in elf.phdrs)
    if not eh_sh and not hdr_sh and not has_eh_ph:
        return {"name": "UnwindTable", "result": "DoesNotApply", "examined": 0}

    findings = []
    examined = 0
    cies = {}  # offset_in_eh -> fde_enc
    fdes = {}  # fde_va -> pc_begin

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
                fde_enc = 0x00
                if aug.startswith("z"):
                    alen, p = read_uleb(raw, p)
                    aend = p + alen
                    for ch in aug[1:]:
                        if ch == "R" and p < aend:
                            fde_enc = raw[p]
                            p += 1
                        elif ch == "L" and p < aend:
                            p += 1
                        elif ch == "P" and p < aend:
                            penc = raw[p]
                            p += 1
                            _, p = decode_eh_ptr(raw, p, penc, eh_sh["sh_addr"] + p)
                cies[pos] = fde_enc
            else:
                cie_off = (pos + hdr_sz) - cid
                if cie_off not in cies:
                    findings.append(f".eh_frame FDE at +{pos:#x} has invalid CIE_pointer -> {cie_off:#x}")
                else:
                    fde_enc = cies[cie_off]
                    pc_pos = pos + hdr_sz + 4
                    pc_begin, _ = decode_eh_ptr(raw, pc_pos, fde_enc, eh_sh["sh_addr"] + pc_pos)
                    fdes[eh_sh["sh_addr"] + pos] = pc_begin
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
        check_gnu_hash(elf),
        check_dynamic_tags(elf, link_mode, zf),
        check_relocations(elf, inputs, link_mode, zf),
        check_unwind_table(elf),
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
