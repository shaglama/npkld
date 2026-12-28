#!/usr/bin/env python3
"""Independent ELF64 output auditor for npkld (plan doc 04 section 2, WP-36).

Shares zero code with npkld. Reads the linked ELF64 output (and optionally its
input objects) and emits an ElfAuditReportV1 JSON object conforming to
roadmap/plan/npkld-contracts.schema.json.
"""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

AUDIT_VERSION = "0.1.0"

PT_LOAD = 1
PT_DYNAMIC = 2
PT_INTERP = 3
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
SHT_NOBITS = 8
SHT_DYNSYM = 11
SHT_GNU_HASH = 0x6FFFFFF6
SHT_SYMTAB_SHNDX = 18

SHF_WRITE = 1
SHF_ALLOC = 2
SHF_EXECINSTR = 4
SHF_MERGE = 0x10
SHF_STRINGS = 0x20
SHF_TLS = 0x400

SHN_UNDEF = 0
SHN_ABS = 0xFFF1
SHN_COMMON = 0xFFF2
SHN_XINDEX = 0xFFFF

STB_LOCAL = 0

R_X86_64_NONE = 0
R_X86_64_64 = 1
R_X86_64_PC32 = 2
R_X86_64_PLT32 = 4
R_X86_64_32 = 10
R_X86_64_32S = 11
R_X86_64_16 = 12
R_X86_64_PC16 = 13
R_X86_64_8 = 14
R_X86_64_PC8 = 15
R_X86_64_PC64 = 24
R_X86_64_SIZE32 = 32
R_X86_64_SIZE64 = 33
R_X86_64_GOTPCRELX = 41
R_X86_64_REX_GOTPCRELX = 42


def cstr_at(buf: bytes, off: int) -> str:
    if off < 0 or off >= len(buf):
        return ""
    end = buf.find(b"\x00", off)
    if end == -1:
        end = len(buf)
    return buf[off:end].decode("utf-8", errors="replace")


class ElfFile:
    def __init__(self, data: bytes, path: str = ""):
        self.data = data
        self.path = path
        if len(data) < 64 or data[:4] != b"\x7fELF":
            raise ValueError(f"{path}: not an ELF64 file")
        (
            self.e_ident,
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
        ) = struct.unpack_from("<16sHHIQQQIHHHHHH", data, 0)

        self.phdrs = []
        if self.e_phoff and self.e_phnum:
            for i in range(self.e_phnum):
                off = self.e_phoff + i * self.e_phentsize
                p = struct.unpack_from("<IIQQQQQQ", data, off)
                self.phdrs.append({
                    "p_type": p[0], "p_flags": p[1], "p_offset": p[2],
                    "p_vaddr": p[3], "p_paddr": p[4], "p_filesz": p[5],
                    "p_memsz": p[6], "p_align": p[7],
                })

        self.shdrs = []
        shnum = self.e_shnum
        shstrndx = self.e_shstrndx
        if self.e_shoff:
            if shnum == 0:
                sh0 = struct.unpack_from("<IIQQQQIIQQ", data, self.e_shoff)
                shnum = sh0[5]
            if shstrndx == SHN_XINDEX:
                sh0 = struct.unpack_from("<IIQQQQIIQQ", data, self.e_shoff)
                shstrndx = sh0[6]
            for i in range(shnum):
                off = self.e_shoff + i * self.e_shentsize
                s = struct.unpack_from("<IIQQQQIIQQ", data, off)
                self.shdrs.append({
                    "idx": i, "sh_name": s[0], "sh_type": s[1], "sh_flags": s[2],
                    "sh_addr": s[3], "sh_offset": s[4], "sh_size": s[5],
                    "sh_link": s[6], "sh_info": s[7], "sh_addralign": s[8],
                    "sh_entsize": s[9], "name": "",
                })
            if 0 <= shstrndx < len(self.shdrs):
                ss = self.shdrs[shstrndx]
                shstr = data[ss["sh_offset"]:ss["sh_offset"] + ss["sh_size"]]
                for sh in self.shdrs:
                    sh["name"] = cstr_at(shstr, sh["sh_name"])

    def section_bytes(self, sh: dict) -> bytes:
        if sh["sh_type"] == SHT_NOBITS:
            return b"\x00" * sh["sh_size"]
        return self.data[sh["sh_offset"]:sh["sh_offset"] + sh["sh_size"]]

    def read_symtab(self, sh_type: int = SHT_SYMTAB) -> list:
        syms = []
        st = next((s for s in self.shdrs if s["sh_type"] == sh_type), None)
        if not st or st["sh_entsize"] != 24:
            return syms
        str_sh = self.shdrs[st["sh_link"]]
        strtab = self.section_bytes(str_sh)
        xidx = None
        for s in self.shdrs:
            if s["sh_type"] == SHT_SYMTAB_SHNDX and s["sh_link"] == st["idx"]:
                xidx = self.section_bytes(s)
                break
        raw = self.section_bytes(st)
        count = len(raw) // 24
        for i in range(count):
            sn, si, so, shndx, sv, sz = struct.unpack_from("<IBBHQQ", raw, i * 24)
            if shndx == SHN_XINDEX and xidx is not None:
                (shndx,) = struct.unpack_from("<I", xidx, i * 4)
            syms.append({
                "idx": i,
                "name": cstr_at(strtab, sn),
                "bind": si >> 4,
                "type": si & 0xF,
                "vis": so & 3,
                "shndx": shndx,
                "value": sv,
                "size": sz,
            })
        return syms


def check_mapping(elf: ElfFile, args: list) -> dict:
    findings = []
    examined = 0
    loads = [p for p in elf.phdrs if p["p_type"] == PT_LOAD]
    allow_execstack = False
    for idx, a in enumerate(args):
        if a == "-zexecstack" or (a == "-z" and idx + 1 < len(args) and args[idx + 1] == "execstack"):
            allow_execstack = True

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
            if (p["p_flags"] & PF_X) and not allow_execstack:
                findings.append("PT_GNU_STACK is executable without -z execstack")

    res = "Passed" if not findings else "Failed"
    out = {"name": "Mapping", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings
    return out


def check_sections(elf: ElfFile) -> dict:
    findings = []
    examined = 0
    loads = [p for p in elf.phdrs if p["p_type"] == PT_LOAD]
    for sh in elf.shdrs[1:]:
        if not (sh["sh_flags"] & SHF_ALLOC):
            continue
        examined += 1
        # .tbss occupies no virtual address space after .tdata (doc 03 section 1)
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
    res = "Passed" if not findings else "Failed"
    out = {"name": "Sections", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings
    return out


def check_relro(elf: ElfFile, args: list) -> dict:
    relros = [p for p in elf.phdrs if p["p_type"] == PT_GNU_RELRO]
    if not relros:
        return {"name": "Relro", "result": "DoesNotApply", "examined": 0}
    findings = []
    r = relros[0]
    loads = [p for p in elf.phdrs if p["p_type"] == PT_LOAD]
    if not any(p["p_vaddr"] == r["p_vaddr"] for p in loads):
        findings.append("PT_GNU_RELRO does not start at a PT_LOAD start")
    end_va = r["p_vaddr"] + r["p_memsz"]
    if (end_va % 4096) != 0:
        findings.append(f"PT_GNU_RELRO end {end_va:#x} not page-aligned")
    relro_pages = set(range(r["p_vaddr"] >> 12, ((end_va - 1) >> 12) + 1)) if r["p_memsz"] > 0 else set()
    for sh in elf.shdrs[1:]:
        if sh["name"] in (".data", ".bss") and sh["sh_size"] > 0:
            lo = sh["sh_addr"] >> 12
            hi = (sh["sh_addr"] + sh["sh_size"] - 1) >> 12
            if any(pg in relro_pages for pg in range(lo, hi + 1)):
                findings.append(f"section {sh['name']} shares a page with PT_GNU_RELRO")
    res = "Passed" if not findings else "Failed"
    out = {"name": "Relro", "result": res, "examined": 1}
    if findings:
        out["findings"] = findings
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
    if nm == ".eh_frame" or sh["sh_type"] == 0x70000001:
        return ".eh_frame"
    if sh["sh_type"] == 7 or nm.startswith(".note"):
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


def check_relocations(elf: ElfFile, input_paths: list) -> dict:
    if not input_paths:
        return {"name": "Relocations", "result": "NotRun", "examined": 0}
    findings = []
    examined = 0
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
            if obj.e_type == 1:  # ET_REL
                in_objs.append(obj)

    reloc_targets = set()
    for oi, obj in enumerate(in_objs):
        for sh in obj.shdrs[1:]:
            if sh["sh_type"] == SHT_RELA and sh["sh_size"] > 0:
                reloc_targets.add((oi, sh["sh_info"]))

    # Identify SHF_MERGE sections (including PC-rel section-sym safety fallback)
    merged_secs = {}  # (oi, shndx) -> list of (src_off, sz, al, es, fl, data_bytes)
    for oi, obj in enumerate(in_objs):
        for sh in obj.shdrs[1:]:
            if is_merge_sec(sh, reloc_targets, oi):
                frags = split_merge_frags_py(obj, sh)
                if frags:
                    merged_secs[(oi, sh["idx"])] = frags

    # Reconstruct each input section's exact placement inside its output section
    sec_offsets = {}  # (obj_idx, shndx) -> (out_sec_name, out_offset)
    cur_sizes = {}
    merge_key_to_out = {}  # (fl, es, al, bytes) -> (out_sec_name, out_offset)
    for load_target in (0, 1, 2, 3):
        for nb_pass in (0, 1):
            for oi, obj in enumerate(in_objs):
                for sh in obj.shdrs[1:]:
                    if not (sh["sh_flags"] & SHF_ALLOC):
                        continue
                    if (oi, sh["idx"]) in merged_secs:
                        continue
                    is_nb = sh["sh_type"] == SHT_NOBITS
                    if (nb_pass == 0 and is_nb) or (nb_pass == 1 and not is_nb):
                        continue
                    oname = classify_out_name(sh)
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
                    aligned = (cur + al - 1) & ~(al - 1)
                    sec_offsets[(oi, sh["idx"])] = (oname, aligned)
                    cur_sizes[oname] = aligned + sh["sh_size"]
            if load_target == 0 and nb_pass == 0:
                for (oi, shndx), frags in merged_secs.items():
                    for src_off, fsz, al, es, fl, fbytes in frags:
                        k = (fl, es, al, fbytes)
                        if k not in merge_key_to_out:
                            cur = cur_sizes.get(".rodata", 0)
                            aligned = (cur + al - 1) & ~(al - 1)
                            merge_key_to_out[k] = (".rodata", aligned)
                            cur_sizes[".rodata"] = aligned + fsz

    def resolve_merged(oi: int, shndx: int, off_in_sec: int):
        for src_off, fsz, al, es, fl, fbytes in merged_secs[(oi, shndx)]:
            if src_off <= off_in_sec < src_off + fsz:
                oname, ooff = merge_key_to_out[(fl, es, al, fbytes)]
                return out_secs[oname]["sh_addr"] + ooff + (off_in_sec - src_off)
        return None

    # Now independently verify every relocation of every alloc input section.
    for oi, obj in enumerate(in_objs):
        in_syms = obj.read_symtab(SHT_SYMTAB)
        for sh in obj.shdrs[1:]:
            if sh["sh_type"] != SHT_RELA:
                continue
            target_idx = sh["sh_info"]
            if (oi, target_idx) not in sec_offsets:
                continue
            oname, off_in_out = sec_offsets[(oi, target_idx)]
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
                    Z = isym["size"]
                elif isym["bind"] != STB_LOCAL and isym["name"]:
                    gs = out_syms.get(isym["name"])
                    if gs is None:
                        findings.append(f"{obj.path}: missing output symbol {isym['name']}")
                        continue
                    S = gs["value"]
                    Z = gs["size"]
                elif isym["shndx"] == SHN_ABS:
                    S = isym["value"]
                    Z = isym["size"]
                elif (oi, isym["shndx"]) in merged_secs:
                    S = resolve_merged(oi, isym["shndx"], isym["value"])
                    Z = isym["size"]
                elif (oi, isym["shndx"]) in sec_offsets:
                    toname, toff = sec_offsets[(oi, isym["shndx"])]
                    S = out_secs[toname]["sh_addr"] + toff + isym["value"]
                    Z = isym["size"]
                else:
                    S = 0
                    Z = isym["size"]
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
                    else:
                        findings.append(f"{obj.path}+{r_off:#x} GOTPCRELX: unrecognized instruction bytes {op:#x} {modrm:#x}")
    res = "Passed" if not findings else "Failed"
    out = {"name": "Relocations", "result": res, "examined": examined}
    if findings:
        out["findings"] = findings[:20]
    return out


def audit_elf(output_path: str, link_mode: str, link_args: list, inputs: list) -> dict:
    data = Path(output_path).read_bytes()
    elf = ElfFile(data, output_path)
    sha = hashlib.sha256(data).hexdigest()

    has_dyn = any(p["p_type"] == PT_DYNAMIC for p in elf.phdrs)
    has_eh_hdr = any(p["p_type"] == PT_GNU_EH_FRAME for p in elf.phdrs)

    checks = [
        check_mapping(elf, link_args),
        check_sections(elf),
        check_relro(elf, link_args),
        {"name": "Exports", "result": "NotRun" if has_dyn else "DoesNotApply", "examined": 0},
        {"name": "GnuHash", "result": "NotRun" if has_dyn else "DoesNotApply", "examined": 0},
        {"name": "DynamicTags", "result": "NotRun" if has_dyn else "DoesNotApply", "examined": 0},
        check_relocations(elf, inputs),
        {"name": "UnwindTable", "result": "NotRun" if has_eh_hdr else "DoesNotApply", "examined": 0},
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
