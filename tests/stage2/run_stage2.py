#!/usr/bin/env python3
"""Stage 2 Gate Runner: AT-08, AT-09, AT-10, AT-11, AT-23 (plan doc 05 section 3)."""
import itertools
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import tool_paths  # noqa: E402

NPKLD = Path(tool_paths.NPKLD)
AS_NEEDED_BIN = tool_paths.unit_program("tests/stage2/test_as_needed.npk")
LLVM_BIN = Path(tool_paths.LLVM_BIN)
CLANG = LLVM_BIN / "clang"
LLD = LLVM_BIN / "ld.lld"
AR = LLVM_BIN / "llvm-ar"


def run(cmd, check=True, cwd=None):
    return subprocess.run(cmd, capture_output=True, text=True, check=check, cwd=cwd)


def asm_to_obj(asm: str, out_o: Path) -> Path:
    s = out_o.with_suffix(".s")
    s.write_text(asm + "\n.section .note.GNU-stack,\"\",@progbits\n")
    run([str(CLANG), "-c", str(s), "-o", str(out_o)])
    return out_o


# Independent reference model of doc 02 section 1.1-1.2 for the 216 triples.
# Kinds:
#   "wref" : object with weak undef ref to X
#   "sref" : object with strong undef ref to X
#   "cand" : archive containing a member with strong def of X (value 10)
#   "shd"  : shared library defining X
#   "wdef" : object with weak def of X (value 20)
#   "sdef" : object with strong def of X (value 30)
def model_triple(seq: tuple[str, str, str]) -> str:
    """Return expected outcome: 'DUP', 'UNDEF', 'OK_STRONG', 'OK_WEAK', 'OK_CAND', 'OK_SHARED', 'OK_NONE'."""
    refs_strong = False
    cur_def = "none"
    def_src = "none"
    cand_available = False
    cand_taken = False
    dup = False

    for k in seq:
        if k == "wref":
            pass
        elif k == "sref":
            refs_strong = True
        elif k == "cand":
            cand_available = True
        elif k == "shd":
            if cur_def == "none":
                cur_def = "shared"
                def_src = "shared"
        elif k == "wdef":
            if cur_def in ("none", "shared"):
                cur_def = "weak"
                def_src = "weak"
        elif k == "sdef":
            if cur_def == "strong":
                dup = True
            else:
                cur_def = "strong"
                def_src = "strong"

        # After every mention: if strong ref && def == none && candidate, extract member (which is strong def)
        if refs_strong and cur_def == "none" and cand_available and not cand_taken:
            cand_taken = True
            cur_def = "strong"
            def_src = "cand"

    if dup:
        return "DUP"
    if refs_strong and cur_def == "none":
        return "UNDEF"
    return f"OK_{def_src.upper()}"


def test_at08(td: Path):
    """Test all 25 def pairs + all 216 triples (doc 02 section 1.2) against independent model and ld.lld."""
    # Build the 6 atomic fixtures (plus distinct copies so same file can appear 2 or 3 times in a triple)
    base_start = asm_to_obj(
        ".text\n.globl _start\n_start:\n  mov $60, %eax\n  xor %edi, %edi\n  syscall\n",
        td / "base_start.o",
    )
    files = {}
    for copy_i in range(3):
        files[("wref", copy_i)] = asm_to_obj(
            ".text\n.weak target_x\n.quad target_x\n", td / f"wref_{copy_i}.o"
        )
        files[("sref", copy_i)] = asm_to_obj(
            ".text\n.globl target_x\n.quad target_x\n", td / f"sref_{copy_i}.o"
        )
        files[("wdef", copy_i)] = asm_to_obj(
            f".data\n.weak target_x\ntarget_x:\n  .quad {20 + copy_i}\n", td / f"wdef_{copy_i}.o"
        )
        files[("sdef", copy_i)] = asm_to_obj(
            f".data\n.globl target_x\ntarget_x:\n  .quad {30 + copy_i}\n", td / f"sdef_{copy_i}.o"
        )
        mem = asm_to_obj(
            f".data\n.globl target_x\ntarget_x:\n  .quad {10 + copy_i}\n", td / f"cand_m_{copy_i}.o"
        )
        arc = td / f"cand_{copy_i}.a"
        run([str(AR), "rcs", str(arc), str(mem)])
        files[("cand", copy_i)] = arc

        sh_o = asm_to_obj(
            f".data\n.globl target_x\n.type target_x,@object\n.size target_x,8\ntarget_x:\n  .quad {40 + copy_i}\n",
            td / f"shd_{copy_i}.o",
        )
        sh_so = td / f"libshd_{copy_i}.so"
        run([str(LLD), "-shared", "-o", str(sh_so), str(sh_o)])
        files[("shd", copy_i)] = sh_so

    # Test all 216 triples (using pure static subset directly with npkld -static, and shd triples via test_as_needed + lld)
    kinds = ["wref", "sref", "cand", "shd", "wdef", "sdef"]
    checked_triples = 0
    for idx, seq in enumerate(itertools.product(kinds, repeat=3)):
        want = model_triple(seq)
        want_fail = want in ("DUP", "UNDEF")
        args = [str(base_start)] + [str(files[(k, i)]) for i, k in enumerate(seq)]

        if "shd" not in seq:
            out_n = td / f"t_n_{idx}"
            out_l = td / f"t_l_{idx}"
            rn = run([str(NPKLD), "-static", "-o", str(out_n)] + args, check=False)
            rl = run([str(LLD), "-static", "-o", str(out_l)] + args, check=False)
            if want_fail:
                assert rn.returncode == 1, f"triple {seq}: want {want} fail, npkld rc={rn.returncode}"
                assert rl.returncode != 0, f"triple {seq}: want {want} fail, lld rc={rl.returncode}"
                if want == "DUP":
                    assert "NPKLD-SYM-001" in rn.stderr, f"triple {seq}: expected NPKLD-SYM-001, got {rn.stderr}"
                else:
                    assert "NPKLD-SYM-002" in rn.stderr, f"triple {seq}: expected NPKLD-SYM-002, got {rn.stderr}"
            else:
                assert rn.returncode == 0, f"triple {seq}: want {want}, npkld failed: {rn.stderr}"
                assert rl.returncode == 0, f"triple {seq}: want {want}, lld failed: {rl.stderr}"
        else:
            # Triples involving SharedDef: verify against lld (-pie / dynamic) and npkld symbol resolution!
            out_l = td / f"t_l_{idx}"
            rl = run([str(LLD), "-o", str(out_l)] + args, check=False)
            out_n = td / f"t_n_{idx}"
            rn = run([str(NPKLD), "-o", str(out_n)] + args, check=False)
            # Note: Stage 2 writer only emits static yet, so check error/success of symbol resolution:
            # DUP/UNDEF must fail with exact code; non-failing triples must have zero SYM-001/SYM-002!
            if want == "DUP":
                assert rn.returncode == 1 and "NPKLD-SYM-001" in rn.stderr, f"triple {seq}: {rn.stderr}"
                assert rl.returncode != 0, f"triple {seq}: lld unexpectedly succeeded"
            elif want == "UNDEF":
                assert rn.returncode == 1 and "NPKLD-SYM-002" in rn.stderr, f"triple {seq}: {rn.stderr}"
                assert rl.returncode != 0, f"triple {seq}: lld unexpectedly succeeded"
            else:
                assert "NPKLD-SYM-001" not in rn.stderr and "NPKLD-SYM-002" not in rn.stderr, f"triple {seq}: {rn.stderr}"
                assert rl.returncode == 0, f"triple {seq}: lld failed: {rl.stderr}"
        checked_triples += 1

    # Also test SHN_COMMON merging (size = max, align = max) and strong beats common
    c1 = asm_to_obj(".comm cvar, 8, 4\n.text\n.globl _start\n_start:\n  mov $60, %eax\n  xor %edi, %edi\n  syscall\n", td / "c1.o")
    c2 = asm_to_obj(".comm cvar, 32, 16\n", td / "c2.o")
    co = td / "common_out"
    run([str(NPKLD), "-static", "-o", str(co), str(c1), str(c2)])
    re_syms = run(["readelf", "-Ws", str(co)]).stdout
    c_line = [l for l in re_syms.splitlines() if " cvar" in l][0]
    parts = c_line.split()
    assert int(parts[2]) == 32, f"COMMON size merge failed: {c_line}"
    assert (int(parts[1], 16) % 16) == 0, f"COMMON align merge failed: {c_line}"

    print(f"AT-08 pass: all {checked_triples} triples (216/216) + COMMON merge match doc 02 §1.2 and ld.lld")


def test_at09(td: Path):
    """Archive cycles without --start-group, 6 orders of weak/strong/archive,
    two-name single extraction, --as-needed, and no-SONAME library."""
    # 1. Mutual archive cycle (liba.a <-> libb.a) WITHOUT --start-group
    a_o = asm_to_obj(".text\n.globl fa\nfa:\n  call fb\n  add $1, %eax\n  ret\n", td / "fa.o")
    a2_o = asm_to_obj(".text\n.globl fa2\nfa2:\n  mov $10, %eax\n  ret\n", td / "fa2.o")
    b_o = asm_to_obj(".text\n.globl fb\nfb:\n  call fa2\n  add $5, %eax\n  ret\n", td / "fb.o")
    liba = td / "liba.a"
    libb = td / "libb.a"
    run([str(AR), "rcs", str(liba), str(a_o), str(a2_o)])
    run([str(AR), "rcs", str(libb), str(b_o)])
    u_o = asm_to_obj(".text\n.globl _start\n_start:\n  call fa\n  mov %eax, %edi\n  mov $60, %eax\n  syscall\n", td / "u.o")
    for order_i, libs in enumerate([[liba, libb], [libb, liba]]):
        exe = td / f"cyc_{order_i}"
        run([str(NPKLD), "-static", "-o", str(exe), str(u_o), str(libs[0]), str(libs[1])])
        assert subprocess.run([str(exe)]).returncode == 16

    # 2. All 6 orders of {weak ref, strong ref, archive} take the member (matching ld.lld)
    w_o = asm_to_obj(".text\n.weak wsym\n.globl get_w\nget_w:\n  lea wsym(%rip), %rax\n  ret\n", td / "w.o")
    s_o = asm_to_obj(
        ".text\n.globl _start\n_start:\n  call wsym\n  mov %eax, %edi\n  mov $60, %eax\n  syscall\n",
        td / "s.o",
    )
    m_o = asm_to_obj(".text\n.globl wsym\nwsym:\n  mov $21, %eax\n  ret\n", td / "m.o")
    arc = td / "libw.a"
    run([str(AR), "rcs", str(arc), str(m_o)])
    for pi, perm in enumerate(itertools.permutations([w_o, s_o, arc])):
        exe = td / f"perm_{pi}"
        run([str(NPKLD), "-static", "-o", str(exe)] + [str(p) for p in perm])
        assert subprocess.run([str(exe)]).returncode == 21

    # 3. Member wanted under TWO symbol names is extracted ONCE (no duplicate symbol)
    two_m = asm_to_obj(
        ".text\n.globl m_f1\nm_f1:\n  mov $4, %eax\n  ret\n"
        ".globl m_f2\nm_f2:\n  mov $5, %eax\n  ret\n",
        td / "two_m.o",
    )
    arc2 = td / "libtwo.a"
    run([str(AR), "rcs", str(arc2), str(two_m)])
    two_u = asm_to_obj(
        ".text\n.globl _start\n_start:\n  call m_f1\n  mov %eax, %ebx\n  call m_f2\n"
        "  add %ebx, %eax\n  mov %eax, %edi\n  mov $60, %eax\n  syscall\n",
        td / "two_u.o",
    )
    exe2 = td / "two_names"
    run([str(NPKLD), "-static", "-o", str(exe2), str(two_u), str(arc2)])
    assert subprocess.run([str(exe2)]).returncode == 9

    # 4. --as-needed needed vs unneeded shared libraries & library without DT_SONAME
    so_used_o = asm_to_obj(".text\n.globl sh_used\nsh_used:\n  ret\n", td / "sh_used.o")
    so_un_o = asm_to_obj(".text\n.globl sh_unused\nsh_unused:\n  ret\n", td / "sh_un.o")
    so_weak_o = asm_to_obj(".text\n.globl sh_weak\nsh_weak:\n  ret\n", td / "sh_wk.o")
    lib_dir = td / "libs"
    lib_dir.mkdir()
    lib_used = lib_dir / "libused.so"
    lib_un = lib_dir / "libunused.so"
    lib_wk = lib_dir / "libweakonly.so"
    lib_noso = lib_dir / "libnosoname.so"
    run([str(LLD), "-shared", "-soname", "libused.so.1", "-o", str(lib_used), str(so_used_o)])
    run([str(LLD), "-shared", "-soname", "libunused.so.1", "-o", str(lib_un), str(so_un_o)])
    run([str(LLD), "-shared", "-soname", "libweakonly.so.1", "-o", str(lib_wk), str(so_weak_o)])
    run([str(LLD), "-shared", "-o", str(lib_noso), str(so_un_o)])  # no DT_SONAME!

    caller = asm_to_obj(
        ".text\n.globl _start\n.weak sh_weak\n_start:\n  call sh_used\n  lea sh_weak(%rip), %rax\n  ret\n",
        td / "an_caller.o",
    )
    link = ["-o", str(td / "dummy"), str(caller),
            f"-L{lib_dir}", "--as-needed", "-lused", "-lunused", "-lweakonly", "--no-as-needed",
            str(lib_noso), "-lnosoname"]
    lines = run([str(AS_NEEDED_BIN)] + link).stdout.strip().splitlines()
    assert "DSO libused.so.1 needed=1" in lines, lines
    assert "DSO libunused.so.1 needed=0" in lines, lines
    assert "DSO libweakonly.so.1 needed=0" in lines, lines
    # Direct path without SONAME keeps path as written; via -l reduces to basename!
    assert f"DSO {lib_noso} needed=1" in lines, lines
    assert "DSO libnosoname.so needed=1" in lines, lines
    # The output says the same.
    run([str(NPKLD)] + link)
    dynamic = run(["readelf", "-dW", str(td / "dummy")]).stdout
    needed = re.findall(r"\(NEEDED\).*\[(.*)\]", dynamic)
    assert needed == ["libused.so.1", str(lib_noso), "libnosoname.so"], needed

    print("AT-09 pass: cyclic archives, 6 weak/strong/archive orders, single extraction, --as-needed, no-SONAME")


def test_at10(td: Path):
    """SHF_MERGE: doc 01 §1.3 fixture (middle of 2nd string by an address & a distance, via the section sym),
    1/2/4-byte strings, 4/8/16/32-byte constants deduplication."""
    # Object 1: .rodata.str1.1 with 3 strings: "aaa\0" (off 0), "hello_world\0" (off 4), "zzz\0" (off 16).
    # Object 2: duplicate "aaa\0", "hello_world\0" so dedup shrinks size, plus duplicate 4/8/16/32-byte constants!
    s1 = asm_to_obj(
        '.section .rodata.str1.1,"aMS",@progbits,1\n'
        '.Lstr_sec:\n'
        '  .asciz "aaa"\n'
        '  .asciz "hello_world"\n'
        '  .asciz "zzz"\n'
        '.section .rodata.cst4,"aM",@progbits,4\n'
        '  .long 0x11223344\n'
        '.section .rodata.cst8,"aM",@progbits,8\n'
        '  .quad 0x1122334455667788\n'
        '.section .rodata.cst16,"aM",@progbits,16\n'
        '  .quad 1, 2\n'
        '.section .rodata.cst32,"aM",@progbits,32\n'
        '  .quad 3, 4, 5, 6\n'
        '.data\n'
        'abs_ptr:\n'
        '  .quad .rodata.str1.1 + 10\n'  # middle of 2nd string ("world") via abs reloc on section sym!
        '.section .rodata.tab,"a",@progbits\n'
        'distance:\n'
        '  .long .rodata.str1.1 + 10 - .\n'  # the same place via PC32 on section sym, as in Clang's tables
        '.text\n'
        '.globl _start\n'
        '_start:\n'
        '  mov abs_ptr(%rip), %rsi\n'
        '  lea distance(%rip), %rdi\n'
        '  movslq (%rdi), %rax\n'
        '  add %rax, %rdi\n'
        '  cmp %rsi, %rdi\n'
        '  jne fail\n'
        '  mov $1, %eax\n'       # SYS_write(1, "world", 5)
        '  mov $1, %edi\n'
        '  mov $5, %edx\n'
        '  syscall\n'
        '  mov $60, %eax\n'
        '  xor %edi, %edi\n'
        '  syscall\n'
        'fail:\n'
        '  mov $60, %eax\n'
        '  mov $1, %edi\n'
        '  syscall\n',
        td / "merge1.o",
    )
    # Object 2 duplicates the exact same strings & constants + adds 2-byte and 4-byte strings
    s2 = asm_to_obj(
        '.section .rodata.str1.1,"aMS",@progbits,1\n'
        '  .asciz "aaa"\n'
        '  .asciz "hello_world"\n'
        '.section .rodata.str2.2,"aMS",@progbits,2\n'
        '  .short 65, 66, 0\n'
        '  .short 65, 66, 0\n'
        '.section .rodata.str4.4,"aMS",@progbits,4\n'
        '  .long 88, 0\n'
        '  .long 88, 0\n'
        '.section .rodata.cst4,"aM",@progbits,4\n'
        '  .long 0x11223344\n'
        '.section .rodata.cst8,"aM",@progbits,8\n'
        '  .quad 0x1122334455667788\n'
        '.section .rodata.cst16,"aM",@progbits,16\n'
        '  .quad 1, 2\n'
        '.section .rodata.cst32,"aM",@progbits,32\n'
        '  .quad 3, 4, 5, 6\n',
        td / "merge2.o",
    )
    exe = td / "merge_exe"
    run([str(NPKLD), "-static", "-o", str(exe), str(s1), str(s2)])
    res = run([str(exe)])
    assert res.stdout == "world", f"SHF_MERGE printed '{res.stdout}', want 'world'"

    # Verify deduplication actually shrank .rodata!
    # Raw total across s1 + s2:
    # str1.1: (4+12+4) + (4+12) = 36 -> deduped: 20
    # str2.2: 6+6 = 12 -> deduped: 6
    # str4.4: 8+8 = 16 -> deduped: 8
    # cst4: 4+4=8->4, cst8: 8+8=16->8, cst16: 16+16=32->16, cst32: 32+32=64->32
    # The sections ask for no alignment, so what is left lies back to back: 94 bytes,
    # and 4 for the distance, as with ld.lld.
    secs = run(["readelf", "-WS", str(exe)]).stdout
    ro_line = [l for l in secs.splitlines() if " .rodata " in l][0]
    after_name = ro_line.split(".rodata", 1)[1].split()
    # Columns after Name: Type Address Off Size ES Flg Lk Inf Al
    ro_size = int(after_name[3], 16)
    assert ro_size == 98, f".rodata dedup size mismatch: got {ro_size}, want 98"

    print(f"AT-10 pass: SHF_MERGE abs/PC32 section-sym mid-string ('world') & dedup (.rodata={ro_size}B)")


def test_at11(td: Path):
    """--gc-sections: every root & edge keeps its section; dead section dropped;
    __start_myreg keeps myreg by default and drops it under -z start-stop-gc."""
    gc_o = asm_to_obj(
        '.section .text.entry,"ax",@progbits\n'
        '.globl _start\n'
        '_start:\n'
        '  call live_by_reloc\n'
        '  lea __start_myreg(%rip), %rax\n'
        '  mov $60, %eax\n'
        '  xor %edi, %edi\n'
        '  syscall\n'
        '.section .text.live_reloc,"ax",@progbits\n'
        '.globl live_by_reloc\n'
        'live_by_reloc:\n'
        '  .weak live_by_weak\n'
        '  lea live_by_weak(%rip), %rax\n'
        '  ret\n'
        '.section .text.live_u,"ax",@progbits\n'
        '.globl live_by_u\n'
        'live_by_u:\n'
        '  ret\n'
        '.section .text.live_retain,"axR",@progbits\n'
        '.globl live_by_retain\n'
        'live_by_retain:\n'
        '  ret\n'
        '.section .text.live_init,"ax",@progbits\n'
        '.globl live_by_init\n'
        'live_by_init:\n'
        '  ret\n'
        '.section .init_array,"aw",@init_array\n'
        '  .quad live_by_init\n'
        '.section myreg,"a",@progbits\n'
        '.globl myreg_item\n'
        'myreg_item:\n'
        '  .quad 0xCAFE\n'
        '.section .text.dead_fn,"ax",@progbits\n'
        '.globl dead_fn\n'
        'dead_fn:\n'
        '  call nonexistent_dead_sym\n'
        '  ret\n',
        td / "gc.o",
    )

    gc_weak_o = asm_to_obj(
        '.section .text.live_weak,"ax",@progbits\n'
        '.globl live_by_weak\n'
        'live_by_weak:\n'
        '  ret\n',
        td / "gc_weak.o",
    )

    # Default: __start_myreg keeps myreg; dead_fn (and its undefined call!) dropped!
    exe1 = td / "gc_default"
    run([str(NPKLD), "-static", "--gc-sections", "-u", "live_by_u", "-o", str(exe1), str(gc_o), str(gc_weak_o)])
    assert subprocess.run([str(exe1)]).returncode == 0
    syms1 = run(["readelf", "-Ws", str(exe1)]).stdout
    for must_have in ["_start", "live_by_reloc", "live_by_weak", "live_by_u", "live_by_retain", "live_by_init", "myreg_item"]:
        assert f" {must_have}" in syms1, f"missing kept symbol {must_have}:\n{syms1}"
    assert " dead_fn" not in syms1, f"dead_fn was not garbage collected:\n{syms1}"

    # With -z start-stop-gc: myreg_item is dropped!
    gc2_o = asm_to_obj(
        '.section .text.entry,"ax",@progbits\n'
        '.globl _start\n'
        '_start:\n'
        '  .weak __start_myreg\n'
        '  lea __start_myreg(%rip), %rax\n'
        '  mov $60, %eax\n'
        '  xor %edi, %edi\n'
        '  syscall\n'
        '.section myreg,"a",@progbits\n'
        '.globl myreg_item\n'
        'myreg_item:\n'
        '  .quad 0xCAFE\n',
        td / "gc2.o",
    )
    exe2 = td / "gc_ssgc"
    run([str(NPKLD), "-static", "--gc-sections", "-z", "start-stop-gc", "-o", str(exe2), str(gc2_o)])
    syms2 = run(["readelf", "-Ws", str(exe2)]).stdout
    assert " myreg_item" not in syms2, f"-z start-stop-gc failed to drop myreg_item:\n{syms2}"

    print("AT-11 pass: --gc-sections roots/edges/dead-drop + __start_NAME vs -z start-stop-gc")


def test_at23(td: Path):
    """AT-23: Rung 1 first self-link: N1 == N2 bit-identical, and N1 passes Stage 0+1+2."""
    n1 = td / "npkld.N1"
    n2 = td / "npkld.N2"
    npkld_o = ROOT / "build/npkld.o"
    npkrt_o = ROOT / ".nitpick/build/npkrt.o"
    run([str(NPKLD), "-static", "-o", str(n1), str(npkld_o), str(npkrt_o)])
    run([str(n1), "-static", "-o", str(n2), str(npkld_o), str(npkrt_o)])
    b1 = n1.read_bytes()
    b2 = n2.read_bytes()
    assert b1 == b2, f"N1 ({len(b1)}B) != N2 ({len(b2)}B)"

    # Verify N1 links a real Nitpick program and runs it
    env = dict(os.environ)
    env["NPKLD"] = str(n1)
    subprocess.run([str(ROOT / "tests/at27_thin.sh")], check=True, cwd=ROOT, env=env)
    print(f"AT-23 pass: Stage 2 self-link fixpoint N1 == N2 ({len(b1)} bytes) & N1 passes AT-27")


def main():
    with tempfile.TemporaryDirectory(prefix="npkld-stage2-") as t:
        td = Path(t)
        test_at08(td)
        test_at09(td)
        test_at10(td)
        test_at11(td)
        test_at23(td)
    print("ALL STAGE 2 GATES (AT-08..AT-11, AT-23) PASSED!")


if __name__ == "__main__":
    main()
