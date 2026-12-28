#!/usr/bin/env python3
"""Build a minimal hand-crafted ELF64 ET_REL object whose _start exits with code 7,
plus a two-object variant that exercises R_X86_64_PC32, R_X86_64_PLT32, R_X86_64_64,
and R_X86_64_32S (plan doc 05 Stage 0 & gate AT-27)."""
import struct
import sys
from pathlib import Path


def make_single_exit7_obj(path: Path) -> None:
    # _start:
    #   b8 3c 00 00 00    mov eax, 60 (SYS_exit)
    #   bf 07 00 00 00    mov edi, 7
    #   0f 05             syscall
    # Total code: 12 bytes (padded to 16)
    code = bytes([
        0xB8, 0x3C, 0x00, 0x00, 0x00,
        0xBF, 0x07, 0x00, 0x00, 0x00,
        0x0F, 0x05,
        0x90, 0x90, 0x90, 0x90,
    ])
    shstrtab = b"\x00.text\x00.symtab\x00.strtab\x00.shstrtab\x00.note.GNU-stack\x00"
    strtab = b"\x00_start\x00"

    # Elf64_Sym: st_name, st_info, st_other, st_shndx, st_value, st_size
    sym_null = struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0)
    sym_start = struct.pack("<IBBHQQ", 1, (1 << 4) | 2, 0, 1, 0, len(code))  # STB_GLOBAL, STT_FUNC
    symtab = sym_null + sym_start

    # Layout: Ehdr(64) | .text(16) | .symtab(48) | .strtab | .shstrtab | pad | Shdrs(6*64)
    off_text = 64
    off_sym = off_text + len(code)
    off_str = off_sym + len(symtab)
    off_shstr = off_str + len(strtab)
    raw_end = off_shstr + len(shstrtab)
    pad = (-raw_end) % 8
    off_shdr = raw_end + pad

    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
        1,          # ET_REL
        62,         # EM_X86_64
        1,          # EV_CURRENT
        0,          # e_entry
        0,          # e_phoff
        off_shdr,   # e_shoff
        0,          # e_flags
        64, 0, 0,   # ehsize, phentsize, phnum
        64, 6, 4,   # shentsize, shnum, shstrndx
    )

    def shdr(name, typ, flags, addr, off, size, link, info, align, entsize):
        return struct.pack("<IIQQQQIIQQ", name, typ, flags, addr, off, size, link, info, align, entsize)

    n_text = shstrtab.index(b".text\x00")
    n_sym = shstrtab.index(b".symtab\x00")
    n_str = shstrtab.index(b".strtab\x00")
    n_shstr = shstrtab.index(b".shstrtab\x00")
    n_gnustk = shstrtab.index(b".note.GNU-stack\x00")

    shdrs = b"".join([
        shdr(0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        shdr(n_text, 1, 0x6, 0, off_text, len(code), 0, 0, 16, 0),
        shdr(n_sym, 2, 0, 0, off_sym, len(symtab), 3, 1, 8, 24),
        shdr(n_str, 3, 0, 0, off_str, len(strtab), 0, 0, 1, 0),
        shdr(n_shstr, 3, 0, 0, off_shstr, len(shstrtab), 0, 0, 1, 0),
        shdr(n_gnustk, 1, 0, 0, off_shdr, 0, 0, 0, 1, 0),
    ])

    path.write_bytes(ehdr + code + symtab + strtab + shstrtab + (b"\x00" * pad) + shdrs)


def make_two_obj_relocs(obj_a: Path, obj_b: Path) -> None:
    """Two-object program exercising R_X86_64_PLT32, R_X86_64_PC32, R_X86_64_32S, R_X86_64_64:
      obj_a: _start calls get_code (PLT32), reads ptr_to_val (PC32 -> .rodata ptr via 64),
             loads immediate addr of base_val (32S), sums them to exit 7.
      obj_b: defines get_code (returns 3), ro_val (2), base_val (2) -> 3 + 2 + 2 = 7.
    """
    # obj_b:
    # .text: get_code: b8 03 00 00 00 c3  (mov eax, 3; ret)
    # .rodata: ro_val: dd 2 (4 bytes); base_val: dd 2 (4 bytes)
    b_text = bytes([0xB8, 0x03, 0x00, 0x00, 0x00, 0xC3])
    b_ro = struct.pack("<II", 2, 2)
    b_shstr = b"\x00.text\x00.rodata\x00.symtab\x00.strtab\x00.shstrtab\x00.note.GNU-stack\x00"
    b_str = b"\x00get_code\x00ro_val\x00base_val\x00"
    b_syms = b"".join([
        struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0),
        struct.pack("<IBBHQQ", b_str.index(b"get_code\x00"), (1 << 4) | 2, 0, 1, 0, len(b_text)),
        struct.pack("<IBBHQQ", b_str.index(b"ro_val\x00"), (1 << 4) | 1, 0, 2, 0, 4),
        struct.pack("<IBBHQQ", b_str.index(b"base_val\x00"), (1 << 4) | 1, 0, 2, 4, 4),
    ])
    b_off_text = 64
    b_off_ro = b_off_text + len(b_text)
    b_off_sym = b_off_ro + len(b_ro)
    b_off_str = b_off_sym + len(b_syms)
    b_off_shstr = b_off_str + len(b_str)
    b_end = b_off_shstr + len(b_shstr)
    b_pad = (-b_end) % 8
    b_off_sh = b_end + b_pad
    b_ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9, 1, 62, 1, 0, 0, b_off_sh, 0, 64, 0, 0, 64, 7, 5,
    )
    def shdr(name, typ, flags, addr, off, size, link, info, align, entsize):
        return struct.pack("<IIQQQQIIQQ", name, typ, flags, addr, off, size, link, info, align, entsize)
    b_shdrs = b"".join([
        shdr(0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        shdr(b_shstr.index(b".text\x00"), 1, 0x6, 0, b_off_text, len(b_text), 0, 0, 16, 0),
        shdr(b_shstr.index(b".rodata\x00"), 1, 0x2, 0, b_off_ro, len(b_ro), 0, 0, 4, 0),
        shdr(b_shstr.index(b".symtab\x00"), 2, 0, 0, b_off_sym, len(b_syms), 4, 1, 8, 24),
        shdr(b_shstr.index(b".strtab\x00"), 3, 0, 0, b_off_str, len(b_str), 0, 0, 1, 0),
        shdr(b_shstr.index(b".shstrtab\x00"), 3, 0, 0, b_off_shstr, len(b_shstr), 0, 0, 1, 0),
        shdr(b_shstr.index(b".note.GNU-stack\x00"), 1, 0, 0, b_off_sh, 0, 0, 0, 1, 0),
    ])
    obj_b.write_bytes(b_ehdr + b_text + b_ro + b_syms + b_str + b_shstr + (b"\x00" * b_pad) + b_shdrs)

    # obj_a:
    # .text:
    #   0: e8 00 00 00 00          call get_code           (R_X86_64_PLT32 @ +1, addend -4)
    #   5: 48 8b 0d 00 00 00 00    mov rcx, [rip + disp32] (R_X86_64_PC32  @ +8, addend -4 -> ptr_ro)
    #  12: 03 01                   add eax, [rcx]          (eax += *ptr_ro == 2)
    #  14: 48 c7 c2 00 00 00 00    mov rdx, imm32s         (R_X86_64_32S   @ +17, addend 0 -> base_val)
    #  21: 03 02                   add eax, [rdx]          (eax += *base_val == 2)
    #  23: 89 c7                   mov edi, eax            (edi = 7)
    #  25: b8 3c 00 00 00          mov eax, 60
    #  30: 0f 05                   syscall
    a_text = bytes([
        0xE8, 0, 0, 0, 0,
        0x48, 0x8B, 0x0D, 0, 0, 0, 0,
        0x03, 0x01,
        0x48, 0xC7, 0xC2, 0, 0, 0, 0,
        0x03, 0x02,
        0x89, 0xC7,
        0xB8, 0x3C, 0x00, 0x00, 0x00,
        0x0F, 0x05,
    ])
    # .data: ptr_ro: dq ro_val (R_X86_64_64 @ +0)
    a_data = b"\x00" * 8
    a_shstr = b"\x00.text\x00.rela.text\x00.data\x00.rela.data\x00.symtab\x00.strtab\x00.shstrtab\x00.note.GNU-stack\x00"
    a_str = b"\x00_start\x00get_code\x00ro_val\x00base_val\x00ptr_ro\x00"
    # syms: 0 null, 1 local ptr_ro (in .data=sec 3), 2 global _start, 3 undef get_code, 4 undef ro_val, 5 undef base_val
    a_syms = b"".join([
        struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0),
        struct.pack("<IBBHQQ", a_str.index(b"ptr_ro\x00"), (0 << 4) | 1, 0, 3, 0, 8),
        struct.pack("<IBBHQQ", a_str.index(b"_start\x00"), (1 << 4) | 2, 0, 1, 0, len(a_text)),
        struct.pack("<IBBHQQ", a_str.index(b"get_code\x00"), (1 << 4) | 0, 0, 0, 0, 0),
        struct.pack("<IBBHQQ", a_str.index(b"ro_val\x00"), (1 << 4) | 0, 0, 0, 0, 0),
        struct.pack("<IBBHQQ", a_str.index(b"base_val\x00"), (1 << 4) | 0, 0, 0, 0, 0),
    ])
    # .rela.text:
    a_rela_text = b"".join([
        struct.pack("<QQq", 1, (3 << 32) | 4, -4),   # PLT32 -> get_code
        struct.pack("<QQq", 8, (1 << 32) | 2, -4),   # PC32  -> ptr_ro
        struct.pack("<QQq", 17, (5 << 32) | 11, 0),  # 32S   -> base_val
    ])
    # .rela.data:
    a_rela_data = struct.pack("<QQq", 0, (4 << 32) | 1, 0)  # 64 -> ro_val

    off_t = 64
    off_rt = off_t + len(a_text)
    off_d = off_rt + len(a_rela_text)
    off_rd = off_d + len(a_data)
    off_sym = off_rd + len(a_rela_data)
    off_str = off_sym + len(a_syms)
    off_shstr = off_str + len(a_str)
    end = off_shstr + len(a_shstr)
    pad = (-end) % 8
    off_sh = end + pad
    a_ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9, 1, 62, 1, 0, 0, off_sh, 0, 64, 0, 0, 64, 9, 7,
    )
    a_shdrs = b"".join([
        shdr(0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        shdr(a_shstr.index(b".text\x00"), 1, 0x6, 0, off_t, len(a_text), 0, 0, 16, 0),
        shdr(a_shstr.index(b".rela.text\x00"), 4, 0x40, 0, off_rt, len(a_rela_text), 5, 1, 8, 24),
        shdr(a_shstr.index(b".data\x00"), 1, 0x3, 0, off_d, len(a_data), 0, 0, 8, 0),
        shdr(a_shstr.index(b".rela.data\x00"), 4, 0x40, 0, off_rd, len(a_rela_data), 5, 3, 8, 24),
        shdr(a_shstr.index(b".symtab\x00"), 2, 0, 0, off_sym, len(a_syms), 6, 2, 8, 24),
        shdr(a_shstr.index(b".strtab\x00"), 3, 0, 0, off_str, len(a_str), 0, 0, 1, 0),
        shdr(a_shstr.index(b".shstrtab\x00"), 3, 0, 0, off_shstr, len(a_shstr), 0, 0, 1, 0),
        shdr(a_shstr.index(b".note.GNU-stack\x00"), 1, 0, 0, off_sh, 0, 0, 0, 1, 0),
    ])
    obj_a.write_bytes(
        a_ehdr + a_text + a_rela_text + a_data + a_rela_data + a_syms + a_str + a_shstr + (b"\x00" * pad) + a_shdrs
    )


if __name__ == "__main__":
    out_dir = Path(sys.argv[1])
    out_dir.mkdir(parents=True, exist_ok=True)
    make_single_exit7_obj(out_dir / "exit7.o")
    make_two_obj_relocs(out_dir / "main_a.o", out_dir / "helper_b.o")
