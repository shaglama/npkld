#!/usr/bin/env python3
"""AT-21: Reproducibility, --build-id=fast/sha1/sha256/0xHEX, and -Map verification (doc 04 §3)."""

import hashlib
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
NPKLD = str(ROOT / "build/npkld")
AUDIT = str(ROOT / "tests/elf_audit.py")
LLVM_BIN = os.environ.get("LLVM_BIN", "/usr/lib/llvm-20/bin")
CC = os.path.join(LLVM_BIN, "clang")

sys.path.insert(0, str(ROOT / "tests"))
import elf_audit


def crt(name: str) -> str:
    return subprocess.check_output(["gcc", f"-print-file-name={name}"], text=True).strip()


def run_cmd(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


# The size of the ID and the command that works out the same one.
DIGESTS = {"fast": (16, ["b2sum", "-l", "128"]), "sha1": (20, ["sha1sum"]), "sha256": (32, ["sha256sum"])}


def verify_build_id(path: pathlib.Path, kind: str, expected_hex=None):
    data = bytearray(path.read_bytes())
    ef = elf_audit.ElfFile(bytes(data), str(path))
    sh = ef.section_by_name(".note.gnu.build-id")
    assert sh is not None, f"missing .note.gnu.build-id in {path}"
    off = sh["sh_offset"]
    namesz, descsz, ntype = struct.unpack_from("<III", data, off)
    assert namesz == 4 and ntype == 3 and data[off + 12:off + 16] == b"GNU\x00"
    got = bytes(data[off + 16:off + 16 + descsz]).hex()
    if kind == "hex":
        assert got == expected_hex.lower(), f"--build-id=0x{expected_hex} gave {got}"
        return
    size, command = DIGESTS[kind]
    assert descsz == size and sh["sh_size"] == 16 + size, f"--build-id={kind} has {descsz} bytes"
    data[off + 16:off + 16 + size] = bytes(size)
    want = subprocess.run(command, input=bytes(data), capture_output=True, check=True).stdout.split()[0].decode()
    assert got == want, f"--build-id={kind} gave {got}, {command[0]} {want}"


def main():
    crti, crtn = crt("crti.o"), crt("crtn.o")
    scrt1 = crt("Scrt1.o")
    crtbS, crteS = crt("crtbeginS.o"), crt("crtendS.o")
    gcc_dir = os.path.dirname(crtbS)
    lib_dirs = [f"-L{gcc_dir}", "-L/usr/lib/x86_64-linux-gnu", "-L/lib/x86_64-linux-gnu"]

    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        dir_a = td / "build_alpha_111"
        dir_b = td / "build_beta_completely_different_name_999"
        dir_a.mkdir()
        dir_b.mkdir()

        src = r'''
#include <stdio.h>
const char *msg = "reproducible_npkld";
int g_arr[4] = {10, 20, 30, 40};
extern int weak_absent_sym(void) __attribute__((weak));
int main(void) {
    printf("%s:%d:%p\n", msg, g_arr[2], (void *)weak_absent_sym);
    return 0;
}
'''
        (dir_a / "prog.c").write_text(src)
        subprocess.run([CC, "-fPIE", "-O2", "-c", dir_a / "prog.c", "-o", dir_a / "prog.o"], check=True)
        shutil.copyfile(dir_a / "prog.o", dir_b / "copied_input_obj.o")

        for bid_flag, bid_kind, hex_val in [
            ("--build-id=fast", "fast", None),
            ("--build-id=sha1", "sha1", None),
            ("--build-id=sha256", "sha256", None),
            ("--build-id=0xdeadbeef01234567", "hex", "deadbeef01234567"),
            ("--build-id=none", "none", None),
        ]:
            out_a = dir_a / f"out_{bid_kind}"
            out_b = dir_b / f"other_name_{bid_kind}"
            map_a = dir_a / f"out_{bid_kind}.map"
            env_a = dict(os.environ, TMPDIR=str(dir_a), LANG="C", TZ="UTC")
            env_b = dict(os.environ, TMPDIR=str(dir_b), LANG="POSIX", TZ="America/New_York")

            cmd_a = [NPKLD, "--eh-frame-hdr", "--hash-style=gnu", "-m", "elf_x86_64",
                     "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2", "-pie",
                     bid_flag, f"-Map={map_a}", "-o", str(out_a),
                     scrt1, crti, crtbS, "prog.o", *lib_dirs, "-lc", "-lgcc", crteS, crtn]
            cmd_b = [NPKLD, "--eh-frame-hdr", "--hash-style=gnu", "-m", "elf_x86_64",
                     "-dynamic-linker", "/lib64/ld-linux-x86-64.so.2", "-pie",
                     bid_flag, "-o", str(out_b),
                     scrt1, crti, crtbS, "copied_input_obj.o", *lib_dirs, "-lc", "-lgcc", crteS, crtn]

            ra = run_cmd(cmd_a, cwd=str(dir_a), env=env_a)
            assert ra.returncode == 0, f"link A ({bid_flag}) failed: {ra.stderr}"
            rb = run_cmd(cmd_b, cwd=str(dir_b), env=env_b)
            assert rb.returncode == 0, f"link B ({bid_flag}) failed: {rb.stderr}"

            ba = out_a.read_bytes()
            bb = out_b.read_bytes()
            assert ba == bb, f"non-reproducible output for {bid_flag}: len {len(ba)} vs {len(bb)}"
            assert b"build_alpha_111" not in ba and b"prog.o" not in ba and b"copied_input_obj.o" not in bb

            if bid_kind != "none":
                verify_build_id(out_a, bid_kind, hex_val)
            else:
                ef = elf_audit.ElfFile(ba, str(out_a))
                assert ef.section_by_name(".note.gnu.build-id") is None

            aud = run_cmd(["python3", AUDIT, str(out_a), "--mode", "PieExec"])
            assert aud.returncode == 0, f"audit failed on {out_a}: {aud.stderr}"
            rr = run_cmd([str(out_a)])
            assert rr.returncode == 0 and rr.stdout.startswith("reproducible_npkld:30:")

            mtxt = map_a.read_text()
            assert "prog.o:(.text)" in mtxt and "main" in mtxt and "UNDEF weak_absent_sym" in mtxt

        # Verify --build-id=uuid is refused (cannot be repeated)
        r_uuid = run_cmd([NPKLD, "--build-id=uuid", "-o", str(dir_a / "bad"), str(dir_a / "prog.o")])
        assert r_uuid.returncode == 2 and "NPKLD-CLI-" in r_uuid.stderr

    print("AT-21 pass: bit-identical across dirs/env/renamed inputs; build-id as b2sum/sha1sum/sha256sum give it & -Map verified; uuid refused")


if __name__ == "__main__":
    main()
