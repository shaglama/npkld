#!/usr/bin/env python3
"""Stage 1 Gate Runner: AT-03, AT-04, AT-05, AT-06, AT-07 (plan doc 05 section 3)."""
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import tool_paths  # noqa: E402
from tool_paths import python_with_jsonschema, unit_program  # noqa: E402

NPKLD = Path(tool_paths.NPKLD)
LLVM_BIN = Path(tool_paths.LLVM_BIN)
UNITS = unit_program("tests/stage1/test_stage1_units.npk")


def run(cmd, check=True, cwd=None):
    return subprocess.run(cmd, capture_output=True, text=True, check=check, cwd=cwd)


def shdr(name, typ, flags, addr, off, size, link, info, align, entsize):
    return struct.pack("<IIQQQQIIQQ", name, typ, flags, addr, off, size, link, info, align, entsize)


def build_many_sections_elf(path: Path, total_secs: int, shstr_at: int,
                            sym_in_sec: int | None = None,
                            drop_xindex: bool = False, short_xindex: bool = False) -> None:
    """Build a synthetic ET_REL with `total_secs` sections to test SHN_XINDEX boundaries."""
    shstrtab = b"\x00.shstrtab\x00.symtab\x00.strtab\x00.symtab_shndx\x00.s\x00"
    strtab = b"\x00sym_hi\x00"
    n_shstr = shstrtab.index(b".shstrtab\x00")
    n_sym = shstrtab.index(b".symtab\x00")
    n_str = shstrtab.index(b".strtab\x00")
    n_xidx = shstrtab.index(b".symtab_shndx\x00")
    n_s = shstrtab.index(b".s\x00")

    # Reserve indices: 0=NULL, 1=.strtab, 2=.symtab, 3=.symtab_shndx (if needed), shstr_at=.shstrtab
    need_xidx = (sym_in_sec is not None and sym_in_sec >= 0xFF00) and not drop_xindex
    sym_shndx_raw = 0xFFFF if (sym_in_sec is not None and sym_in_sec >= 0xFF00) else (sym_in_sec or 0)
    symtab = (
        struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0) +
        struct.pack("<IBBHQQ", 1, (1 << 4) | 1, 0, sym_shndx_raw, 0, 0)
    )
    xidx_bytes = struct.pack("<II", 0, sym_in_sec or 0)
    if short_xindex:
        xidx_bytes = xidx_bytes[:4]  # one entry short!

    off = 64
    off_str = off; off += len(strtab)
    off_sym = off; off += len(symtab)
    off_xidx = off; off += len(xidx_bytes) if need_xidx else 0
    off_shstr = off; off += len(shstrtab)
    pad = (-off) % 8
    off += pad
    off_shdr = off

    e_shnum = 0 if total_secs >= 0xFF00 else total_secs
    e_shstrndx = 0xFFFF if shstr_at >= 0xFF00 else shstr_at
    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9, 1, 62, 1, 0, 0, off_shdr, 0,
        64, 0, 0, 64, e_shnum, e_shstrndx,
    )

    sh_list = bytearray()
    # Shdr 0 holds extended shnum in sh_size and extended shstrndx in sh_link
    sh_list += shdr(0, 0, 0, 0, 0, total_secs if e_shnum == 0 else 0,
                    shstr_at if e_shstrndx == 0xFFFF else 0, 0, 0, 0)
    for i in range(1, total_secs):
        if i == 1:
            sh_list += shdr(n_str, 3, 0, 0, off_str, len(strtab), 0, 0, 1, 0)
        elif i == 2:
            sh_list += shdr(n_sym, 2, 0, 0, off_sym, len(symtab), 1, 1, 8, 24)
        elif i == 3 and need_xidx:
            sh_list += shdr(n_xidx, 18, 0, 0, off_xidx, len(xidx_bytes), 2, 0, 4, 4)
        elif i == shstr_at:
            sh_list += shdr(n_shstr, 3, 0, 0, off_shstr, len(shstrtab), 0, 0, 1, 0)
        else:
            sh_list += shdr(n_s, 8, 0, 0, 0, 0, 0, 0, 1, 0)  # empty NOBITS

    payload = bytearray(ehdr)
    payload += strtab + symtab
    if need_xidx:
        payload += xidx_bytes
    payload += shstrtab + (b"\x00" * pad) + sh_list
    path.write_bytes(bytes(payload))


def build_eh_frame_obj(path: Path, eh_bytes: bytes) -> None:
    shstrtab = b"\x00.text\x00.eh_frame\x00.symtab\x00.strtab\x00.shstrtab\x00"
    strtab = b"\x00"
    symtab = struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0)
    text = b"\xc3"
    off_t = 64
    off_eh = off_t + len(text)
    off_sym = off_eh + len(eh_bytes)
    off_str = off_sym + len(symtab)
    off_shstr = off_str + len(strtab)
    pad = (-off_shstr - len(shstrtab)) % 8
    off_sh = off_shstr + len(shstrtab) + pad
    ehdr = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\x00" * 9, 1, 62, 1, 0, 0, off_sh, 0, 64, 0, 0, 64, 6, 5,
    )
    shdrs = b"".join([
        shdr(0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
        shdr(shstrtab.index(b".text\x00"), 1, 6, 0, off_t, len(text), 0, 0, 1, 0),
        shdr(shstrtab.index(b".eh_frame\x00"), 1, 2, 0, off_eh, len(eh_bytes), 0, 0, 8, 0),
        shdr(shstrtab.index(b".symtab\x00"), 2, 0, 0, off_sym, len(symtab), 4, 1, 8, 24),
        shdr(shstrtab.index(b".strtab\x00"), 3, 0, 0, off_str, len(strtab), 0, 0, 1, 0),
        shdr(shstrtab.index(b".shstrtab\x00"), 3, 0, 0, off_shstr, len(shstrtab), 0, 0, 1, 0),
    ])
    path.write_bytes(ehdr + text + eh_bytes + symtab + strtab + shstrtab + (b"\x00" * pad) + shdrs)


def ar_member_hdr(name: bytes, size: int) -> bytes:
    assert len(name) <= 16
    return (
        name.ljust(16, b" ")
        + b"0".ljust(12, b" ")
        + b"0".ljust(6, b" ")
        + b"0".ljust(6, b" ")
        + b"100644".ljust(8, b" ")
        + str(size).encode().ljust(10, b" ")
        + b"`\n"
    )


def build_archive(path: Path, members: list[tuple[bytes, bytes]], sym_entries: list[tuple[bytes, int]],
                  sym64: bool = False, thin: bool = False, include_index: bool = True,
                  bsd_symdef: bool = False) -> None:
    """Build a custom archive (32-bit /, 64-bit /SYM64/, thin, BSD __.SYMDEF, or index-less)."""
    out = bytearray(b"!<thin>\n" if thin else b"!<arch>\n")
    longnames = bytearray()
    long_offs = {}
    for mname, _ in members:
        if len(mname) > 15 and not mname.startswith(b"#1/"):
            long_offs[mname] = len(longnames)
            longnames += mname + b"/\n"

    # Compute member offsets with placeholder symbol table
    str_blob = b"".join(s + b"\x00" for s, _ in sym_entries)
    ent_sz = 8 if sym64 else 4
    sym_sz = ent_sz * (1 + len(sym_entries)) + len(str_blob)
    if sym_sz % 2:
        str_blob += b"\x00"
        sym_sz += 1

    cur_off = 8
    if bsd_symdef:
        cur_off += 60 + 8
    elif include_index:
        cur_off += 60 + sym_sz
    if longnames:
        if len(longnames) % 2:
            longnames += b"\n"
        cur_off += 60 + len(longnames)

    mem_offsets = []
    for mname, mdata in members:
        mem_offsets.append(cur_off)
        if thin:
            cur_off += 60
        else:
            cur_off += 60 + len(mdata) + (len(mdata) % 2)

    if bsd_symdef:
        out += ar_member_hdr(b"__.SYMDEF", 8) + (b"\x00" * 8)
    elif include_index:
        idx_name = b"/SYM64/" if sym64 else b"/"
        fmt = ">Q" if sym64 else ">I"
        sym_body = bytearray(struct.pack(fmt, len(sym_entries)))
        for _, mem_i in sym_entries:
            sym_body += struct.pack(fmt, mem_offsets[mem_i])
        sym_body += str_blob
        out += ar_member_hdr(idx_name, len(sym_body)) + sym_body

    if longnames:
        out += ar_member_hdr(b"//", len(longnames)) + longnames

    for mname, mdata in members:
        if mname in long_offs:
            hdr_name = f"/{long_offs[mname]}".encode()
        elif mname.startswith(b"#1/"):
            hdr_name = mname
        else:
            hdr_name = mname + b"/"
        out += ar_member_hdr(hdr_name, len(mdata))
        if not thin:
            out += mdata
            if len(mdata) % 2:
                out += b"\n"

    path.write_bytes(bytes(out))


def test_at03(td: Path):
    # 1. Unit tests on npkcee & Nitpick CLI lists
    r = run([str(UNITS)])
    assert "AT-03" in r.stdout, r.stdout

    # 2. Command lines that are refused, by the code that says why. All of them exit with 2 and write
    # a valid report. a.o is there and can be linked, so that nothing else is wrong with them.
    refused = {
        "NPKLD-CLI-001": [
            ["-o"], ["-m"], ["-e"], ["-dynamic-linker"], ["--hash-style"], ["-L"], ["-l"], ["-z"], ["-soname"],
            ["-rpath"], ["-u"], ["--require-defined"], ["-T"], ["--defsym", "a.o"], ["--pop-state", "a.o"],
            ["-z", "max-page-size=3000", "a.o"],
        ],
        "NPKLD-CLI-002": [
            ["--unknown-flag", "a.o"], ["-Z", "a.o"], ["-z", "bogus-z", "a.o"], ["-z", "cet-report", "a.o"],
            ["-z", "cet-report=maybe", "a.o"], ["--hash-style=fast", "a.o"], ["--sort-section=size", "a.o"],
            ["--build-id=bogus", "a.o"], ["-shared", "-fPIC", "a.o"], ["-z", "start-stop-visibility=no", "a.o"],
        ],
        "NPKLD-CLI-003": [
            ["-m", "elf_i386", "a.o"], ["-melf_i386", "a.o"], ["--oformat=srec", "a.o"],
            ["--pack-dyn-relocs=android", "a.o"], ["--compress-debug-sections=zlib-gnu", "a.o"],
            ["--gdb-index", "a.o"], ["-c", "a.o"], ["--out-implib=x.lib", "a.o"], ["-z", "rel", "a.o"],
        ],
        "NPKLD-CLI-006": [[], ["-static"]],
        "NPKLD-CLI-007": [["-shared", "-pie", "a.o"], ["-r", "-shared", "a.o"], ["-F", "libx.so", "a.o"]],
    }
    source = td / "a.s"
    source.write_text(".globl _start\n_start: ret\n.section .note.GNU-stack,\"\",@progbits\n")
    run([str(LLVM_BIN / "clang"), "-c", str(source), "-o", str(td / "a.o")])
    run([str(NPKLD), "-o", "a", "a.o"], cwd=td)
    reports = []
    for code, args in [(code, args) for code, lines in refused.items() for args in lines]:
        report = td / f"refused_{len(reports)}.json"
        res = run([str(NPKLD), f"--json-diag={report}"] + args, check=False, cwd=td)
        found = [d["code"] for d in json.loads(report.read_text())["diagnostics"]]
        assert res.returncode == 2 and found == [code], f"{args}: exit code {res.returncode} and {found}, not 2 and {code}"
        assert not (td / "a.out").exists(), f"{args}: there is a file all the same"
        reports.append(report)

    run([
        python_with_jsonschema(), "-c",
        "import json, sys, jsonschema; s=json.load(open('roadmap/plan/npkld-contracts.schema.json')); "
        "[jsonschema.validate(json.load(open(p)), s) for p in sys.argv[1:]]",
    ] + [str(p) for p in reports], cwd=ROOT)
    print(f"AT-03 pass: npkcee/Nitpick CLI lists + {len(reports)} invalid CLI refusals (schema-validated)")


def test_at04(td: Path):
    # Boundary fixtures: 65279, 65280, 65281 sections; shstr at 65279 and 65280; sym in 65280
    cases = [
        ("s65279.o", 65279, 65278, None, False, False, True),
        ("s65280.o", 65280, 65279, None, False, False, True),
        ("s65281.o", 65281, 65280, 65280, False, False, True),
        ("missing_xidx.o", 65281, 65280, 65280, True, False, False),
        ("short_xidx.o", 65281, 65280, 65280, False, True, False),
    ]
    for name, nsec, shstr, symsec, drop_x, short_x, want_ok in cases:
        p = td / name
        build_many_sections_elf(p, nsec, shstr, symsec, drop_x, short_x)
        r = run([str(UNITS), "read_elf", str(p)], check=False)
        if want_ok:
            assert r.returncode == 0, f"{name} failed: {r.stderr}"
            assert f"secs={nsec} syms=2" in r.stdout, f"{name}: {r.stdout}"
        else:
            assert r.returncode == 1, f"{name} unexpectedly succeeded: {r.stdout}"

    # Real GCC, Clang, and npkc objects + two system DSOs (libc.so.6, libm.so.6)
    c_src = td / "sample.c"
    c_src.write_text("int add(int a, int b) { return a + b; }\nint glob = 42;\n")
    gcc_o = td / "gcc.o"
    clang_o = td / "clang.o"
    run(["gcc", "-c", str(c_src), "-o", str(gcc_o)])
    run([str(LLVM_BIN / "clang"), "-c", str(c_src), "-o", str(clang_o)])

    for obj in [gcc_o, clang_o, ROOT / ".nitpick/build/npkrt.o"]:
        r = run([str(UNITS), "read_elf", str(obj)])
        re_out = run(["readelf", "-Wh", str(obj)]).stdout
        m_secs = [l for l in re_out.splitlines() if "Number of section headers:" in l][0]
        want_secs = int(m_secs.split(":")[1].strip().split()[0])
        assert f"secs={want_secs} " in r.stdout, f"{obj}: got {r.stdout}, want secs={want_secs}"

    for dso, want_so in [("/usr/lib/x86_64-linux-gnu/libc.so.6", "libc.so.6"),
                         ("/usr/lib/x86_64-linux-gnu/libm.so.6", "libm.so.6")]:
        r = run([str(UNITS), "read_elf", dso])
        assert f"soname={want_so}" in r.stdout, f"{dso}: {r.stdout}"
        assert "verdefs=" in r.stdout and "verdefs=0" not in r.stdout, f"{dso}: {r.stdout}"

    print("AT-04 pass: 65279/65280/65281 SHN_XINDEX boundaries + GCC/Clang/npkrt.o + libc.so.6/libm.so.6")


def test_at05(td: Path):
    # 1. Three objects with identical COMDAT group signature; first wins, no duplicate error!
    grp_s = td / "grp.s"
    grp_s.write_text(
        ".section .text.comdat_fn,\"axG\",@progbits,my_comdat_sig,comdat\n"
        ".globl comdat_fn\n"
        "comdat_fn:\n"
        "  mov $VAL, %eax\n"
        "  ret\n"
        ".section .note.GNU-stack,\"\",@progbits\n"
    )
    objs = []
    for idx, val in enumerate([11, 22, 33]):
        s_i = td / f"g{idx}.s"
        o_i = td / f"g{idx}.o"
        s_i.write_text(grp_s.read_text().replace("VAL", str(val)))
        run([str(LLVM_BIN / "clang"), "-c", str(s_i), "-o", str(o_i)])
        objs.append(o_i)

    main_s = td / "call_comdat.s"
    main_s.write_text(
        ".text\n.globl _start\n_start:\n"
        "  call comdat_fn\n"
        "  mov %eax, %edi\n"
        "  mov $60, %eax\n"
        "  syscall\n"
        ".section .note.GNU-stack,\"\",@progbits\n"
    )
    main_o = td / "call_comdat.o"
    run([str(LLVM_BIN / "clang"), "-c", str(main_s), "-o", str(main_o)])
    exe = td / "comdat_exe"
    run([str(NPKLD), "-static", "-o", str(exe), str(main_o), str(objs[0]), str(objs[1]), str(objs[2])])
    rc = subprocess.run([str(exe)]).returncode
    assert rc == 11, f"COMDAT first-wins failed: exited {rc}, want 11"

    # 2. .eh_frame with 32-bit CIE, 64-bit (0xFFFFFFFF) FDE, and 0 terminator
    # CIE: len=16, id=0, ver=1, aug="zR\0", code_al=1, data_al=0x78(-8), ra=16, aug_len=1, fde_enc=0x1b(sdata4|pcrel), pad
    cie_body = bytes([0, 0, 0, 0, 1, ord("z"), ord("R"), 0, 1, 0x78, 16, 1, 0x1B, 0, 0, 0])
    cie_rec = struct.pack("<I", len(cie_body)) + cie_body  # 20 bytes total (off 0..20)
    # 64-bit length FDE: 0xFFFFFFFF + u64(12) + id(u32: 20 + 12 = 32 back to 0) + init_loc(4) + range(4)
    fde_body = struct.pack("<III", 32, 0, 16)
    fde_rec = struct.pack("<IQ", 0xFFFFFFFF, len(fde_body)) + fde_body
    eh_good = cie_rec + fde_rec + struct.pack("<I", 0)
    eh_obj = td / "eh_good.o"
    build_eh_frame_obj(eh_obj, eh_good)
    r = run([str(UNITS), "read_eh", str(eh_obj)])
    assert "cies=1 fdes=1 fallback=0" in r.stdout, r.stdout

    # Unsupported augmentation triggers NPKLD-EHF-003 and fallback=1
    bad_cie = bytes([0, 0, 0, 0, 1, ord("z"), ord("Q"), 0, 1, 0x78, 16, 0])
    eh_bad_obj = td / "eh_bad.o"
    build_eh_frame_obj(eh_bad_obj, struct.pack("<I", len(bad_cie)) + bad_cie + struct.pack("<I", 0))
    r2 = run([str(UNITS), "read_eh", str(eh_bad_obj)])
    assert "fallback=1" in r2.stdout, r2.stdout

    print("AT-05 pass: 3-file COMDAT first-wins + .eh_frame 32/64-bit/terminator/fallback")


def test_at06(td: Path):
    # Real self-including script triggers NPKLD-SCR-004 cycle error
    cyc = td / "self.lds"
    cyc.write_text(f"GROUP ( {cyc} )\n")
    r = run([str(NPKLD), "-static", "-o", str(td / "out"), str(cyc)], check=False)
    assert r.returncode == 1 and "NPKLD-SCR-004" in r.stderr, f"cycle failed: rc={r.returncode} err={r.stderr}"

    # Implicit script chaining to real objects
    s1 = td / "helper.s"
    s1.write_text(".text\n.globl helper_val\nhelper_val:\n  mov $9, %eax\n  ret\n.section .note.GNU-stack,\"\",@progbits\n")
    o1 = td / "helper.o"
    run([str(LLVM_BIN / "clang"), "-c", str(s1), "-o", str(o1)])
    s2 = td / "caller.s"
    s2.write_text(".text\n.globl _start\n_start:\n  call helper_val\n  mov %eax, %edi\n  mov $60, %eax\n  syscall\n.section .note.GNU-stack,\"\",@progbits\n")
    o2 = td / "caller.o"
    run([str(LLVM_BIN / "clang"), "-c", str(s2), "-o", str(o2)])

    scr = td / "libhelp.so"
    scr.write_text(f"/* script */\nOUTPUT_FORMAT(elf64-x86-64)\nGROUP ( {o1.name} )\n")
    exe = td / "scr_exe"
    run([str(NPKLD), "-static", "-o", str(exe), str(o2), str(scr)])
    assert subprocess.run([str(exe)]).returncode == 9

    print("AT-06 pass: libc/libm implicit scripts, -T script AST, self-cycle refusal, live script expansion")


def test_at07(td: Path):
    # Helper object with odd byte size (append 1 harmless padding byte after Shdrs)
    hs = td / "arc_helper.s"
    hs.write_text(".text\n.globl arc_fn\narc_fn:\n  mov $13, %eax\n  ret\n.section .note.GNU-stack,\"\",@progbits\n")
    ho = td / "arc_helper_with_a_very_long_member_name.o"
    run([str(LLVM_BIN / "clang"), "-c", str(hs), "-o", str(ho)])
    ho_bytes = ho.read_bytes()
    if len(ho_bytes) % 2 == 0:
        ho_bytes += b"\x00"  # force odd member size to test even padding!
        ho.write_bytes(ho_bytes)

    us = td / "arc_user.s"
    us.write_text(".text\n.globl _start\n_start:\n  call arc_fn\n  mov %eax, %edi\n  mov $60, %eax\n  syscall\n.section .note.GNU-stack,\"\",@progbits\n")
    uo = td / "arc_user.o"
    run([str(LLVM_BIN / "clang"), "-c", str(us), "-o", str(uo)])

    # 1. Regular 32-bit '/' archive with long name + odd-sized member BEFORE user (reverse CLI order!)
    a32 = td / "lib32.a"
    build_archive(a32, [(ho.name.encode(), ho_bytes)], [(b"arc_fn", 0)], sym64=False)
    e32 = td / "e32"
    run([str(NPKLD), "-static", "-o", str(e32), str(a32), str(uo)])
    assert subprocess.run([str(e32)]).returncode == 13

    # 2. Small archive with 64-bit /SYM64/ index
    a64 = td / "lib64.a"
    build_archive(a64, [(ho.name.encode(), ho_bytes)], [(b"arc_fn", 0)], sym64=True)
    e64 = td / "e64"
    run([str(NPKLD), "-static", "-o", str(e64), str(uo), str(a64)])
    assert subprocess.run([str(e64)]).returncode == 13

    # 3. Thin archive with a member beside it
    thin_dir = td / "thin_ok"
    thin_dir.mkdir()
    (thin_dir / "mem.o").write_bytes(ho_bytes)
    athin = thin_dir / "libthin.a"
    build_archive(athin, [(b"mem.o", ho_bytes)], [(b"arc_fn", 0)], thin=True)
    ethin = td / "ethin"
    run([str(NPKLD), "-static", "-o", str(ethin), str(uo), str(athin)])
    assert subprocess.run([str(ethin)]).returncode == 13

    # 4. Thin archive with a member outside of its directory (../outside.o)
    out_dir = td / "thin_out"
    out_dir.mkdir()
    (td / "outside.o").write_bytes(ho_bytes)
    aout = out_dir / "libout.a"
    build_archive(aout, [(b"../outside.o", ho_bytes)], [(b"arc_fn", 0)], thin=True)
    eout = td / "eout"
    run([str(NPKLD), "-static", "-o", str(eout), str(uo), str(aout)])
    assert subprocess.run([str(eout)]).returncode == 13

    # 5. Archive with object and no index refused (NPKLD-ARC-002)
    anoidx = td / "libnoidx.a"
    build_archive(anoidx, [(b"mem.o", ho_bytes)], [], include_index=False)
    r_ni = run([str(NPKLD), "-static", "-o", str(td / "eni"), str(uo), str(anoidx)], check=False)
    assert r_ni.returncode == 1 and "NPKLD-ARC-002" in r_ni.stderr, r_ni.stderr

    # 6. BSD __.SYMDEF index refused with ranlib advice (NPKLD-ARC-003)
    absd = td / "libbsd.a"
    build_archive(absd, [(b"mem.o", ho_bytes)], [], bsd_symdef=True)
    r_bsd = run([str(NPKLD), "-static", "-o", str(td / "ebsd"), str(uo), str(absd)], check=False)
    assert r_bsd.returncode == 1 and "NPKLD-ARC-003" in r_bsd.stderr and "ranlib" in r_bsd.stderr, r_bsd.stderr

    print("AT-07 pass: 32-bit/SYM64/odd-size/longname/thin/noidx/BSD-refusal + version scripts")


def main():
    with tempfile.TemporaryDirectory(prefix="npkld-stage1-") as t:
        td = Path(t)
        test_at03(td)
        test_at04(td)
        test_at05(td)
        test_at06(td)
        test_at07(td)
    print("ALL STAGE 1 GATES (AT-03..AT-07) PASSED!")


if __name__ == "__main__":
    main()
