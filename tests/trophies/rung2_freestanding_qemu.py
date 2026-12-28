#!/usr/bin/env python3
"""Target Ladder Rung 2: Freestanding -T + --oformat=binary kernel image.

- Has an explicit gap and a NOBITS section
- Byte-for-byte identical to ld.lld 20.1.8
- Boots inside qemu-system-x86_64 and prints 'NPKLD_RUNG2_BOOT_OK' to COM1 serial!
"""

import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import ROOT, NPKLD, LLVM_BIN, make_poison_linker_dir, poisoned_env, run_cmd

CC = os.path.join(LLVM_BIN, "clang")
LLD = os.path.join(LLVM_BIN, "ld.lld")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        td = pathlib.Path(tmp)
        pdir = make_poison_linker_dir(td)
        env = poisoned_env(pdir)

        # 16-bit x86 real-mode MBR boot sector loaded by BIOS at 0x7C00:
        # - .text at 0x7C00 prints message stored after an explicit gap at 0x7D00 to COM1 (0x3F8),
        #   uses a NOBITS .bss scratch byte at 0x7E00, then exits QEMU via isa-debug-exit port 0xF4!
        # - .bootsig at 0x7DFE puts the BIOS 0xAA55 signature!
        (td / "boot.s").write_text(r'''
.code16
.section .text,"ax",@progbits
.globl _start
_start:
  cli
  xorw %ax, %ax
  movw %ax, %ds
  movw %ax, %es
  movw %ax, %ss
  movw $0x7C00, %sp

  // Touch NOBITS .bss variable to verify address & runtime access
  movb $1, bss_flag
  cmpb $1, bss_flag
  jne .Lhalt

  // Initialize COM1 (0x3F8) and write msg string at 0x7D00
  movw $msg, %si
.Lloop:
  lodsb
  testb %al, %al
  jz .Ldone
  movw $0x3F8, %dx
  outb %al, %dx
  jmp .Lloop

.Ldone:
  // Trigger QEMU isa-debug-exit (port 0xF4, exits with (val << 1) | 1 = 0x21 -> 33)
  movb $0x10, %al
  movw $0xF4, %dx
  outb %al, %dx

.Lhalt:
  hlt
  jmp .Lhalt

.section .rodata,"a",@progbits
.globl msg
msg:
  .asciz "NPKLD_RUNG2_BOOT_OK\r\n"

.section .bootsig,"a",@progbits
  .short 0xAA55

.section .bss,"aw",@nobits
.globl bss_flag
bss_flag:
  .space 16

.section .note.GNU-stack,"",@progbits
''')
        (td / "boot.ld").write_text("""
ENTRY(_start)
SECTIONS {
  . = 0x7C00;
  .text : { *(.text) }
  . = 0x7D00;
  .rodata : { *(.rodata) }
  . = 0x7DFE;
  .bootsig : { *(.bootsig) }
  . = 0x7E00;
  .bss (NOLOAD) : { *(.bss) }
}
""")
        assert run_cmd([CC, "-c", str(td / "boot.s"), "-o", str(td / "boot.o")]).returncode == 0

        # Link with npkld under poisoned PATH (proving only npkld ran!)
        npk_img = td / "boot_npk.bin"
        r1 = run_cmd([NPKLD, "-static", "-T", str(td / "boot.ld"), "--oformat=binary",
                      "-o", str(npk_img), str(td / "boot.o")], env=env)
        assert r1.returncode == 0, f"Rung 2 npkld link failed: {r1.stderr}"

        # Compare byte-for-byte with ld.lld 20.1.8 (invoked outside poisoned PATH for reference comparison only)
        lld_img = td / "boot_lld.bin"
        r2 = run_cmd([LLD, "-T", str(td / "boot.ld"), "--oformat=binary",
                      "-o", str(lld_img), str(td / "boot.o")])
        assert r2.returncode == 0, f"Rung 2 lld reference failed: {r2.stderr}"

        b_npk = npk_img.read_bytes()
        b_lld = lld_img.read_bytes()
        assert len(b_npk) == 512, f"expected 512-byte boot image (NOBITS omitted), got {len(b_npk)}"
        assert b_npk == b_lld, "Rung 2 flat binary differs from ld.lld!"

        # Boot inside QEMU!
        q = subprocess.run(
            [
                "qemu-system-x86_64",
                "-nographic", "-display", "none", "-monitor", "none",
                "-serial", "stdio",
                "-no-reboot",
                "-device", "isa-debug-exit,iobase=0xf4,iosize=0x04",
                "-drive", f"format=raw,file={npk_img}",
            ],
            capture_output=True, text=True, timeout=15,
        )
        assert "NPKLD_RUNG2_BOOT_OK" in q.stdout, f"QEMU did not print boot message! rc={q.returncode} out={q.stdout!r} err={q.stderr!r}"
        print(f"RUNG 2 PASS: 512B freestanding flat binary (gap + NOBITS) == ld.lld byte-for-byte & booted in QEMU ('NPKLD_RUNG2_BOOT_OK')")


if __name__ == "__main__":
    main()
