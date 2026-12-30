"""What the semantics cases are written with.

A case is a function that gets a Box: a directory of its own, in which it
compiles small sources, links them, and looks at the result. The linker under
test is build/npkld (or $NPKLD); run_semantics.py --linker lld|bfd runs the same
cases with another linker, to check that they expect what everybody does.
"""

import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from elf_audit import ElfFile, check_kept_relocs, check_tables  # noqa: E402
from tool_paths import LLVM_BIN, NPKLD  # noqa: E402

LINKERS = {
    "npkld": NPKLD,
    "lld": os.path.join(LLVM_BIN, "ld.lld"),
    "bfd": shutil.which("ld.bfd") or "/usr/bin/ld",
}
# The diagnostic codes that came up, for the check that every one has a case.
SEEN_CODES = set()
NOTE_STACK = '\n.section .note.GNU-stack,"",@progbits\n'

ET_REL = 1
SHT_SYMTAB, SHT_DYNSYM = 2, 11
STB_LOCAL, STB_GLOBAL, STB_WEAK, STB_GNU_UNIQUE = 0, 1, 2, 10
STT_NOTYPE, STT_OBJECT, STT_FUNC, STT_SECTION, STT_FILE, STT_TLS, STT_GNU_IFUNC = 0, 1, 2, 3, 4, 6, 10
STV_DEFAULT, STV_HIDDEN, STV_PROTECTED = 0, 2, 3
SHN_UNDEF, SHN_ABS, SHN_COMMON = 0, 0xFFF1, 0xFFF2
SHF_WRITE, SHF_ALLOC, SHF_EXECINSTR, SHF_LINK_ORDER, SHF_COMPRESSED = 1, 2, 4, 0x80, 0x800
PT_LOAD, PT_NOTE, PT_TLS, PT_GNU_PROPERTY, PT_GNU_RELRO = 1, 4, 7, 0x6474E553, 0x6474E552
PF_X, PF_W, PF_R = 1, 2, 4
DT_NEEDED, DT_SONAME, DT_RPATH, DT_RUNPATH = 1, 14, 15, 29


class Failed(Exception):
    """A case didn't get what it expected."""


class Case:
    def __init__(self, func, differs):
        self.func = func
        self.name = func.__name__
        self.topic = func.__module__.removeprefix("cases_")
        self.doc = (func.__doc__ or "").strip().splitlines()[0]
        self.differs = differs


CASES = []


def case(func=None, *, differs=None):
    """Register a case. `differs` maps a linker to how it's known to differ."""
    def register(f):
        CASES.append(Case(f, differs or {}))
        return f
    return register(func) if func else register


def expect(actual, wanted, what="result"):
    if actual != wanted:
        raise Failed(f"{what}: expected {wanted!r}, got {actual!r}")


def expect_in(part, whole, what="output"):
    if part not in whole:
        raise Failed(f"{what}: expected {part!r} in {whole!r}")


def expect_not_in(part, whole, what="output"):
    if part in whole:
        raise Failed(f"{what}: didn't expect {part!r} in {whole!r}")


def catalog_codes():
    """Every code that src/contracts/diag_catalog.npk defines."""
    text = (ROOT / "src/contracts/diag_catalog.npk").read_text()
    rows = re.findall(r"^pub fixed int64:\w+\s*= ([A-Z]{3}) \+ (\d+)i64;", text, re.M)
    return {f"NPKLD-{sub}-{int(num):03}" for sub, num in rows}


class Elf(ElfFile):
    """An output file, with the questions that the cases ask about it."""

    def symbols(self, typ=SHT_SYMTAB):
        return self.read_symtab(typ)

    def sym(self, name, typ=SHT_SYMTAB):
        found = [s for s in self.read_symtab(typ) if s["name"] == name]
        if len(found) != 1:
            raise Failed(f"{self.path}: {len(found)} symbols {name!r}")
        return found[0]

    def dynsym(self, name):
        return self.sym(name, SHT_DYNSYM)

    def dynsym_names(self):
        return sorted(s["name"] for s in self.read_symtab(SHT_DYNSYM)[1:])

    def sym_names(self):
        return sorted(s["name"] for s in self.read_symtab(SHT_SYMTAB)[1:])

    def home(self, name):
        """The section that a symbol of .symtab is in."""
        shndx = self.sym(name)["shndx"]
        return self.shdrs[shndx]["name"] if shndx < len(self.shdrs) else hex(shndx)

    def section(self, name):
        sh = self.section_by_name(name)
        if sh is None:
            raise Failed(f"{self.path}: no section {name}")
        return sh

    def section_names(self):
        return [sh["name"] for sh in self.shdrs[1:]]

    def content(self, name):
        return self.section_bytes(self.section(name))

    def segments(self, p_type):
        return [p for p in self.phdrs if p["p_type"] == p_type]

    def dynamic(self, tag):
        return [v for t, v in self.read_dynamic() if t == tag]

    def dynamic_strings(self, tag):
        table = self.content(".dynstr")
        return [table[v: table.index(b"\0", v)].decode() for v in self.dynamic(tag)]

    def relocs(self, name):
        """(offset, type, symbol name, addend) for each entry of a SHT_RELA section.

        A section symbol goes by the name of its section."""
        sh = self.section_by_name(name)
        if sh is None:
            return []
        in_object = self.shdrs[sh["sh_link"]]["sh_type"] == SHT_SYMTAB
        syms = self.read_symtab(SHT_SYMTAB if in_object else SHT_DYNSYM)
        out = []
        for off, info, add in struct.iter_unpack("<QQq", self.section_bytes(sh)):
            sym = syms[info >> 32] if info >> 32 else {"type": STT_NOTYPE, "name": ""}
            called = self.shdrs[sym["shndx"]]["name"] if sym["type"] == STT_SECTION else sym["name"]
            out.append((off, info & 0xFFFFFFFF, called, add))
        return out

    def kept_relocs(self, name):
        """The same for what --emit-relocs keeps about section `name`, with offsets in it.
        Their fields must hold what they say."""
        found = check_kept_relocs(self)
        expect(found.get("findings", []), [], "relocations that don't fit")
        start = self.section(name)["sh_addr"]
        return [(off - start, *rest) for off, *rest in self.relocs(".rela" + name)]


class Result:
    def __init__(self, proc):
        self.rc = proc.returncode
        self.out = proc.stdout.decode(errors="replace")
        self.err = proc.stderr.decode(errors="replace")


class Box:
    def __init__(self, directory, linker):
        self.dir = pathlib.Path(directory)
        self.linker = linker
        self.ld_path = LINKERS[linker]
        tools = self.dir / ".tools"
        tools.mkdir()
        (tools / "ld").symlink_to(self.ld_path)

    @property
    def npkld(self):
        return self.linker == "npkld"

    def command(self, argv, env=None, stdin=None, timeout=60):
        full = dict(os.environ, LC_ALL="C", **(env or {}))
        proc = subprocess.run([str(a) for a in argv], cwd=self.dir, env=full, capture_output=True,
                              input=stdin, timeout=timeout)
        result = Result(proc)
        SEEN_CODES.update(re.findall(r"NPKLD-[A-Z]{3}-[0-9]{3}", result.err))
        return result

    def must(self, argv, **kw):
        r = self.command(argv, **kw)
        if r.rc != 0:
            raise Failed(f"{' '.join(map(str, argv))}\n{r.err}{r.out}")
        return r

    # --- inputs --------------------------------------------------------------

    def file(self, name, content):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            content = content.encode()
        path.write_bytes(content)
        return name

    def program(self, name, content):
        """Write a file that can be run. Another process writes it, because whatever this one starts
        in the meantime for another case would hold it open: the "text file" would be "busy"."""
        self.file(name + ".data", content)
        self.must(["install", "-m", "755", name + ".data", name])
        return name

    def obj(self, name, source, *flags):
        """Compile `source`; the ending of `name` tells its language. The object is NAME.o."""
        if name.endswith(".s"):
            source += NOTE_STACK
        self.file(name, source)
        out = str(pathlib.PurePath(name).with_suffix(".o"))
        self.must(["gcc", "-c", name, "-o", out, *flags])
        return out

    def ar(self, name, *members, flags="rcsD"):
        (self.dir / name).parent.mkdir(parents=True, exist_ok=True)
        self.must(["ar", flags, name, *members])
        return name

    # --- links ---------------------------------------------------------------

    def cc_link(self, out, *args, cc="gcc"):
        return self.command([cc, "-B.tools/", "-o", out, *args])

    def link(self, out, *args, cc="gcc"):
        """Link with the compiler driver, which has to succeed."""
        self.must([cc, "-B.tools/", "-o", out, *args])
        return self.sound(out)

    def ld_try(self, *args):
        return self.command([self.ld_path, *args])

    def ld(self, out, *args):
        """Call the linker itself."""
        self.must([self.ld_path, "-o", out, *args])
        return self.sound(out)

    def sound(self, out):
        """The tables of an image that npkld made must agree with each other."""
        path = self.dir / out
        if not self.npkld or not path.is_file() or path.read_bytes()[:4] != b"\x7fELF":
            return out
        elf = self.elf(out)
        if elf.e_type != ET_REL and elf.shdrs:
            wrong = [found for check in check_tables(elf) for found in check.get("findings", [])]
            expect(wrong, [], f"what the audit finds in {out}")
        return out

    def refused(self, result, code="", also=""):
        """The link must have failed, for npkld with this diagnostic."""
        if result.rc == 0:
            raise Failed("the link should have been refused")
        if self.npkld:
            if "Segmentation" in result.err or result.rc == 3:
                raise Failed(f"crashed: {result.err}")
            if code:
                expect_in(code, result.err, "diagnostics")
            if also:
                expect_in(also, result.err, "diagnostics")
        return result

    # --- outputs -------------------------------------------------------------

    def run(self, exe, *args, env=None):
        full = {"LD_LIBRARY_PATH": str(self.dir)}
        full.update(env or {})
        return self.command([f"./{exe}", *args], env=full, timeout=20)

    def prints(self, exe, text, *args, rc=0, env=None):
        """The program must print exactly `text`, blanks at the end aside."""
        r = self.run(exe, *args, env=env)
        expect((r.rc, r.out.rstrip()), (rc, text), f"{exe} (exit code, output) {r.err}")

    def elf(self, name):
        return Elf((self.dir / name).read_bytes(), name)

    def unpacked(self, name):
        """The same file without compression."""
        self.must(["objcopy", "--decompress-debug-sections", name, name + ".plain"])
        return self.elf(name + ".plain")

    def versioned_names(self, name):
        """The dynamic symbols of an output with their versions, as in open@@V1."""
        lines = self.must(["readelf", "-W", "--dyn-syms", name]).out.splitlines()
        # GNU ld also defines a symbol for each version, which isn't one of the inputs'.
        return {w[7] for w in map(str.split, lines) if len(w) > 7 and w[0] != "Num:" and w[6] != "ABS"}
