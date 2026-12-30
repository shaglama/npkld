"""Mistakes and damaged inputs: each is refused, or warned about, under its own code.

run_semantics.py checks at the end of a full run that every code of the catalog
was seen, so a new code needs a case here or in another topic.
"""

import json
import os
import struct

from harness import DT_NEEDED, LLVM_BIN, STT_OBJECT, case, expect, expect_in, expect_not_in, Failed

# Offsets of the fields of a section header.
TYPE, FLAGS, ADDR, OFFSET, SIZE, LINK, INFO, ALIGN, ENTSIZE = 4, 8, 16, 24, 32, 40, 44, 48, 56
WIDE = {FLAGS, ADDR, OFFSET, SIZE, ALIGN, ENTSIZE}

MAIN = "int main(void) { return 0; }"


def sections(data):
    """{name: (offset of the header, offset of the contents, size)}"""
    table = struct.unpack_from("<Q", data, 40)[0]
    count, names = struct.unpack_from("<HH", data, 60)
    rows = [(table + 64 * i, *struct.unpack_from("<QQ", data, table + 64 * i + OFFSET)) for i in range(count)]
    found = {}
    for at, off, size in rows:
        name = rows[names][1] + struct.unpack_from("<I", data, at)[0]
        found.setdefault(data[name:data.index(b"\0", name)].decode(), (at, off, size))
    return found


def damage(t, path, section, field=None, value=0, at=None, fmt="<I"):
    """Overwrite a field of a section's header, or with `at` a value in its contents."""
    data = bytearray((t.dir / path).read_bytes())
    header, off, size = sections(data)[section]
    if at is None:
        struct.pack_into("<Q" if field in WIDE else "<I", data, header + field, value)
    else:
        struct.pack_into(fmt, data, off + (at if at >= 0 else size + at), value)
    return t.file("bad_" + os.path.basename(path), bytes(data))


def refuses(t, code, *args, also=""):
    """The link must fail under `code`, leaving no output file."""
    r = t.refused(t.ld_try("-o", "out", *args), code, also)
    if (t.dir / "out").exists():
        raise Failed("there is an output file")
    return r


def warns(t, code, *args, also="", say="warning"):
    """The link must work, with this warning."""
    r = t.must([t.ld_path, "-o", "out", *args])
    expect_in(code if t.npkld else say, r.err, "diagnostics")
    if also:
        expect_in(also, r.err, "diagnostics")
    return r


def warns_not(t, *args):
    r = t.must([t.ld_path, "-o", "out", *args])
    expect(r.err, "", "diagnostics")


# --- the command line and files -----------------------------------------------


@case
def unknown_option(t):
    """An option that doesn't exist is refused by name."""
    r = refuses(t, "NPKLD-CLI-002", "--no-such-option", "x.o")
    expect_in("--no-such-option", r.err)


@case
def option_without_value(t):
    """An option at the end that needs a value."""
    refuses(t, "NPKLD-CLI-001", "x.o", "-soname")


@case
def end_of_a_group_that_never_began(t):
    """--end-group and -) need a --start-group."""
    refuses(t, "NPKLD-CLI-001", "x.o", "--end-group", also="--end-group")
    refuses(t, "NPKLD-CLI-001", "-(", "x.o", "-)", "-)", also="--end-group")


@case
def start_lib_and_end_lib_without_each_other(t):
    """--start-lib needs an --end-lib, or what the compiler adds at the end would be left out."""
    refuses(t, "NPKLD-CLI-001", "x.o", "--end-lib", also="--end-lib")
    refuses(t, "NPKLD-CLI-001", "--start-lib", "x.o", also="--end-lib")
    refuses(t, "NPKLD-CLI-001", "--start-lib", "--start-lib", "x.o", "--end-lib", also="--start-lib")


@case(differs={"lld": "makes an index"})
def unsupported_option(t):
    """An option that other linkers have is refused rather than ignored."""
    refuses(t, "NPKLD-CLI-003", "--gdb-index", t.obj("a.c", MAIN))


@case
def missing_input_file(t):
    """An input file that isn't there."""
    r = refuses(t, "NPKLD-CLI-004", "nowhere.o", also="nowhere.o: no such file or directory")
    expect_in("nowhere.o", r.err)


@case
def input_is_a_directory(t):
    """A directory where an object should be."""
    (t.dir / "dir").mkdir()
    refuses(t, "NPKLD-CLI-004", "dir", also="dir: is a directory")


@case
def input_not_allowed(t):
    """An input that the user may not read."""
    t.obj("a.c", MAIN)
    (t.dir / "a.o").chmod(0)
    if os.geteuid() != 0:  # root may read everything
        refuses(t, "NPKLD-CLI-004", "a.o", "-e", "main", also="a.o: permission denied")


@case
def missing_library(t):
    """A library that no directory has."""
    r = refuses(t, "NPKLD-CLI-005", t.obj("a.c", MAIN), "-lnowhere")
    expect_in("nowhere", r.err)


@case
def no_inputs(t):
    """Nothing to link."""
    refuses(t, "NPKLD-CLI-006")


@case(differs={"bfd": "takes the last of the two"})
def shared_and_pie(t):
    """-shared and -pie contradict each other."""
    refuses(t, "NPKLD-CLI-007", "-shared", "-pie", t.obj("a.c", MAIN, "-fPIC"))


@case
def output_in_missing_directory(t):
    """The output can't be written: exit code 2, not 1."""
    r = refuses(t, "NPKLD-OUT-001", t.obj("a.c", MAIN), "-e", "main", "-o", "nowhere/out",
                also="nowhere/out: no such file or directory")
    if t.npkld:
        expect(r.rc, 2, "exit code")


@case
def output_is_a_directory(t):
    """The output can't replace a directory."""
    (t.dir / "dir").mkdir()
    refuses(t, "NPKLD-OUT-002", t.obj("a.c", MAIN), "-e", "main", "-o", "dir", also="dir: is a directory")
    expect(sorted(p.name for p in t.dir.iterdir() if "tmp" in p.name), [], "files left behind")


@case
def output_in_protected_directory(t):
    """The output's directory may not be written to."""
    t.obj("a.c", MAIN)
    (t.dir / "dir").mkdir()
    (t.dir / "dir").chmod(0o555)
    if os.geteuid() != 0:
        refuses(t, "NPKLD-OUT-001", "a.o", "-e", "main", "-o", "dir/out", also="its directory isn't writable")


@case
def output_without_room(t):
    """The disk is full: the message says how far it got."""
    refuses(t, "NPKLD-OUT-001", t.obj("a.c", MAIN), "-e", "main", "-o", "/dev/full",
            also="/dev/full: only 0 of ")


@case(differs={"bfd": "links all the same"})
def map_in_missing_directory(t):
    """The map can't be written."""
    refuses(t, "NPKLD-OUT-003", t.obj("a.c", MAIN), "-e", "main", "-Map=nowhere/map")


@case(differs={"lld": "has no such option", "bfd": "has no such option"})
def report_in_missing_directory(t):
    """The JSON report can't be written: the link says so and doesn't count as clean."""
    r = t.ld_try(t.obj("a.c", MAIN), "-e", "main", "-o", "out", "--json-diag=nowhere/x.json")
    expect_in("NPKLD-OUT-001", r.err)
    expect(r.rc, 2, "exit code")


@case(differs={"lld": "has no such option", "bfd": "has no such option"})
def report_with_odd_names(t):
    """Names with quotes, control characters and broken UTF-8 don't break the JSON report."""
    a = t.obj("a.s", ".globl _start\n_start: call name_one\n call name_two\n")
    data = (t.dir / a).read_bytes()
    data = data.replace(b"name_one", b'"ab"\\\n\t\r').replace(b"name_two", b"\xc3\xa9\xff\x01\xed\xa0\x80\xe2")
    r = t.ld_try(t.file("b.o", data), "-o", "out", "--json-diag")
    names = [d["place"]["symbol"] for d in json.loads(r.err)["diagnostics"]]
    expect(sorted(names), ['"ab"\\\n\t\r', "\u00e9\ufffd\x01\ufffd\ufffd\ufffd\ufffd"], "names")


@case(differs={"lld": "crashes", "bfd": "needs less"})
def out_of_memory(t):
    """Running out of memory is reported, with exit code 3."""
    t.obj("a.c", MAIN)
    r = t.command(["bash", "-c", f"ulimit -v 40000; exec {t.ld_path} -e main -o out a.o"])
    expect(r.rc, 3, "exit code")
    expect_in("NPKLD-GEN-001", r.err)
    expect_in("out of memory", r.err)


# --- objects ------------------------------------------------------------------


@case
def object_for_another_machine(t):
    """A 32-bit object."""
    refuses(t, "NPKLD-ELF-002", t.obj("a.c", MAIN), t.obj("b.c", "int g;", "-m32"), "-e", "main")


@case
def truncated_object(t):
    """An object that ends in the middle."""
    a = t.obj("a.c", MAIN)
    data = (t.dir / a).read_bytes()
    refuses(t, "NPKLD-ELF-003", t.file("b.o", data[:len(data) // 2]))


@case(differs={"bfd": "doesn't check it"})
def section_index_out_of_range(t):
    """A symbol in a section that doesn't exist."""
    a = t.obj("a.c", MAIN)
    refuses(t, "NPKLD-ELF-004", damage(t, a, ".symtab", at=-18, value=0x7000, fmt="<H"), "-e", "main")


@case
def library_without_section_headers(t):
    """A shared library whose section headers were removed."""
    t.obj("a.c", "int f(void) { return 1; }", "-fPIC")
    t.ld("liba.so", "-shared", "a.o")
    data = bytearray((t.dir / "liba.so").read_bytes())
    struct.pack_into("<Q", data, 40, 0)
    struct.pack_into("<HH", data, 60, 0, 0)
    use = t.obj("b.c", "int f(void); int main(void) { return f(); }")
    refuses(t, "NPKLD-ELF-005", use, t.file("libb.so", bytes(data)), "-e", "main")


@case(differs={"bfd": "refuses the file"})
def section_header_not_in_use(t):
    """A section header of type SHT_NULL isn't in use, so nothing else in it counts."""
    a = t.obj("a.c", 'int main(void) { return 7; } int x[4] __attribute__((section("junk"))) = {1};')
    for field, value in ((SIZE, 1 << 40), (OFFSET, 1 << 63), (ALIGN, 3), (TYPE, 0)):
        a = damage(t, a, "junk", field, value)
    # Nothing refers to what was in it.
    expect(t.run(t.link("p", a)).rc, 7, "exit code")


GROUP = """
.section .text.f,"axG",@progbits,f,comdat
.weak f
f: ret
.text
.globl main
main: ret
"""


@case(differs={"lld": "doesn't check it"})
def damaged_group(t):
    """A section group that lists a section which doesn't exist."""
    a = t.obj("a.s", GROUP)
    refuses(t, "NPKLD-ELF-006", damage(t, a, ".group", at=4, value=0x7000), "-e", "main")


@case
def damaged_compressed_section(t):
    """Compressed debug information whose method is unknown, or whose data is damaged."""
    a = t.obj("a.c", MAIN, "-g", "-gz=zlib")
    refuses(t, "NPKLD-ELF-007", damage(t, a, ".debug_info", at=0, value=7), "-e", "main", also="unknown method 7")
    bad = damage(t, a, ".debug_info", at=60, value=0xFFFFFFFF)
    refuses(t, "NPKLD-ELF-007", bad, "-e", "main", also=".debug_info: ")
    t.link("p", bad, "-Wl,-S")
    expect(t.run("p").rc, 0, "exit code without debug information")


@case
def shared_library_in_a_static_link(t):
    """-static, -Bstatic, -n and flat images rule out shared libraries, also when they're named directly."""
    t.ld("libx.so", t.obj("x.c", "int x(void){ return 3; }", "-fPIC"), "-shared")
    a = t.obj("a.c", "int x(void); int main(void){ return x(); }")
    for args in (("-static", a, "libx.so"), (a, "-Bstatic", "libx.so"), ("-n", a, "libx.so"),
                 ("-static", "-shared", a, "libx.so"), ("--oformat=binary", a, "libx.so")):
        refuses(t, "NPKLD-ELF-012", *args, "-e", "main", also="libx.so")
    t.file("libs.ld", "INPUT(libx.so)\n")
    refuses(t, "NPKLD-ELF-012", "-static", a, "libs.ld", "-e", "main", also="libx.so")
    t.ld("p", a, "-Bstatic", "-Bdynamic", "libx.so", "-e", "main")
    expect(t.elf("p").dynamic_strings(DT_NEEDED), ["libx.so"], "a library behind -Bdynamic")


@case
def damaged_symbol_table(t):
    """A symbol table whose entries have the wrong size."""
    a = t.obj("a.c", MAIN)
    refuses(t, "NPKLD-ELF-008", damage(t, a, ".symtab", ENTSIZE, 23), "-e", "main")


def damaged_common_symbol(t, field, fmt, value):
    """An object with a common symbol in which one field was overwritten."""
    a = t.obj("a.c", "int both; " + MAIN, "-fcommon")
    number = [y["name"] for y in t.elf(a).symbols()].index("both")
    return damage(t, a, ".symtab", at=24 * number + field, value=value, fmt=fmt)


@case
def local_common_symbol(t):
    """A common symbol that is local couldn't be joined with others."""
    a = damaged_common_symbol(t, 4, "<B", STT_OBJECT)
    refuses(t, "NPKLD-ELF-008", a, "-e", "main", also="common symbol that is local")


@case(differs={"lld": "has a symbol without a name"})
def common_symbol_without_a_name(t):
    """One without a name couldn't be joined with others either."""
    a = damaged_common_symbol(t, 0, "<I", 0)
    refuses(t, "NPKLD-ELF-008", a, "-e", "main", also="or has no name")


CALL = "int f(void); int main(void) { return f(); } int g(void) { return 0; }"


@case(differs={"lld": "takes the usual size"})
def damaged_relocation_table(t):
    """A relocation table whose entries have the wrong size."""
    a = t.obj("a.c", CALL)
    refuses(t, "NPKLD-ELF-009", damage(t, a, ".rela.text", ENTSIZE, 23), "-e", "main",
            "--unresolved-symbols=ignore-all")


@case
def relocation_out_of_bounds(t):
    """A relocation behind the end of its section."""
    a = t.obj("a.c", CALL)
    for place in (0x100000,) if t.linker == "lld" else (0x100000, 2**64 - 1):  # ld.lld writes in front of the section
        b = damage(t, a, ".rela.text", at=0, value=place, fmt="<Q")
        refuses(t, "NPKLD-REL-006", b, "-e", "main", "--unresolved-symbols=ignore-all")


@case
def relocation_symbol_out_of_range(t):
    """A relocation against a symbol that doesn't exist."""
    a = t.obj("a.c", CALL)
    b = damage(t, a, ".rela.text", at=12, value=0x7000)
    refuses(t, "NPKLD-REL-007", b, "-e", "main", "--unresolved-symbols=ignore-all",
            also=":.text: relocation references invalid symbol index: 28672, and the last")


VERSIONED = "int f(void) { return 1; }"


def versioned_library(t):
    t.obj("v.c", VERSIONED, "-fPIC")
    t.file("v.map", "V1 { global: f; local: *; };")
    return t.ld("libv.so", "-shared", "-soname=libv.so", "v.o", "--version-script=v.map")


@case
def damaged_version_definitions(t):
    """A table of version definitions that points out of itself."""
    use = t.obj("b.c", "int f(void); int main(void) { return f(); }")
    lib = versioned_library(t)
    data = (t.dir / lib).read_bytes()
    second = struct.unpack_from("<I", data, sections(data)[".gnu.version_d"][1] + 16)[0]
    b = damage(t, lib, ".gnu.version_d", at=second + 12, value=0x100000)
    refuses(t, "NPKLD-ELF-010", use, b, "-e", "main")


@case(differs={"lld": "takes what is there"})
def short_version_table(t):
    """A version table with fewer entries than there are symbols."""
    use = t.obj("b.c", "int f(void); int main(void) { return f(); }")
    b = damage(t, versioned_library(t), ".gnu.version", SIZE, 2)
    refuses(t, "NPKLD-ELF-010", use, b, "-e", "main")


@case
def code_for_link_time_optimization(t):
    """GCC's slim LTO objects have no code in them, which the message says. Fat ones do."""
    a = t.obj("a.c", "int f(void); int main(void) { return f(); }")
    source = "int f(void) { return 0; }"
    refuses(t, "NPKLD-ELF-011", a, t.obj("slim.c", source, "-flto", "-fno-fat-lto-objects"), "-e", "main", also="slim.o")
    t.link("p", a, t.obj("fat.c", source, "-flto", "-ffat-lto-objects"))
    expect(t.run("p").rc, 0, "exit code of a program with a fat object")


@case(differs={"lld": "compiles it"})
def llvm_bitcode(t):
    """clang -flto writes LLVM's own code instead of an object, also into archives."""
    t.file("b.c", "int f(void) { return 0; }")
    t.must([os.path.join(LLVM_BIN, "clang"), "-flto", "-c", "b.c"])
    a = t.obj("a.c", "int f(void); int main(void) { return f(); }")
    refuses(t, "NPKLD-ELF-011", a, "b.o", "-e", "main", also="b.o")
    t.must([os.path.join(LLVM_BIN, "llvm-ar"), "rcs", "libb.a", "b.o"])
    refuses(t, "NPKLD-ELF-011", a, "libb.a", "-e", "main", also="libb.a(b.o)")


# --- archives -----------------------------------------------------------------


def archive(t):
    t.obj("m.c", "int f(void) { return 1; }")
    t.obj("b.c", "int f(void); int main(void) { return f(); }")
    return t.ar("libm1.a", "m.o")


@case
def damaged_member_header(t):
    """A member whose header doesn't end as it should."""
    data = bytearray((t.dir / archive(t)).read_bytes())
    at = data.index(b"m.o/")
    data[at + 58:at + 60] = b"xx"
    refuses(t, "NPKLD-ARC-001", "b.o", t.file("bad.a", bytes(data)), "-e", "main")


@case
def truncated_archive(t):
    """An archive that ends within a member."""
    data = (t.dir / archive(t)).read_bytes()
    refuses(t, "NPKLD-ARC-005", "b.o", t.file("bad.a", data[:-200]), "-e", "main")


@case
def member_that_is_no_object(t):
    """The index names a member that is no ELF file."""
    data = bytearray((t.dir / archive(t)).read_bytes())
    at = data.index(b"\x7fELF")
    data[at:at + 4] = b"text"
    refuses(t, "NPKLD-ELF-001", "b.o", t.file("bad.a", bytes(data)), "-e", "main")


@case(differs={"lld": "makes an index itself"})
def archive_without_index(t):
    """An archive of objects that ranlib hasn't seen."""
    archive(t)
    t.ar("plain.a", "m.o", flags="rcSD")
    refuses(t, "NPKLD-ARC-002", "b.o", "plain.a", "-e", "main", also="run ranlib")


@case(differs={"lld": "makes an index itself"})
def archive_with_bsd_index(t):
    """The index that BSD's ranlib makes isn't read."""
    data = bytearray((t.dir / archive(t)).read_bytes())
    data[8:24] = b"__.SYMDEF       "
    refuses(t, "NPKLD-ARC-003", "b.o", t.file("bad.a", bytes(data)), "-e", "main")


@case
def thin_archive_whose_member_is_gone(t):
    """The member of a thin archive is a file of its own, which may be missing."""
    archive(t)
    t.must(["ar", "rcsT", "thin.a", "m.o"])
    (t.dir / "m.o").unlink()
    refuses(t, "NPKLD-CLI-004", "b.o", "thin.a", "-e", "main", also="thin.a(m.o)")


@case
def thin_archive_whose_archive_has_changed(t):
    """For a member of another archive, a thin archive says where in it the member is."""
    plain = archive(t)
    t.must(["ar", "rcsT", "thin.a", plain])
    old = (t.dir / plain).read_bytes()
    at = str(old.index(b"m.o/"))
    thin = (t.dir / "thin.a").read_bytes()
    entry = b"/0:" + at.encode()
    expect(thin.count(entry), 1, "names of members in the thin archive")
    wrong = [("another place", thin.replace(entry, f"/0:{int(at) + 2:<{len(at)}}".encode()), old, f"{plain} has no such member"),
             ("no place", thin.replace(entry, b"/0:" + b" " * len(at)), old, "where in another archive"),
             ("the name of an object", thin, (t.dir / "m.o").read_bytes(), "which is no archive")]
    for what, outer, inner, says in wrong:
        t.file("bad.a", outer)
        t.file(plain, inner)
        result = t.ld_try("b.o", "bad.a", "-e", "main")
        expect(result.rc != 0, True, f"refused with {what}")
        if t.npkld:
            t.refused(result, "NPKLD-ARC-001", says)


@case(differs={"lld": "has no such option", "bfd": "has no such option"})
def symbol_in_two_archives(t):
    """--warn-archive-duplicates: two members define a symbol, and the first is taken."""
    a = archive(t)
    t.obj("n.c", "int f(void) { return 2; } int unused(void) { return 3; }")
    t.obj("o.c", "int unused(void) { return 4; }")
    libs = [a, t.ar("libn.a", "n.o"), t.ar("libo.a", "o.o")]
    r = warns(t, "NPKLD-ARC-010", "b.o", *libs, "-e", "main", "--warn-archive-duplicates")
    expect_in("libn.a(n.o)", r.err)
    expect_in("taken from: libm1.a(m.o)", r.err)
    expect_not_in("unused", r.err)
    warns_not(t, "b.o", *libs, "-e", "main")


# --- symbols ------------------------------------------------------------------


@case
def undefined_symbol_names_its_user(t):
    """An undefined symbol is reported with the place that needs it."""
    r = refuses(t, "NPKLD-SYM-002", t.obj("a.c", CALL), "-e", "main")
    expect_in("a.o", r.err)
    expect_in("f", r.err)


@case
def duplicate_symbol_names_both(t):
    """Two definitions of one symbol are reported with both files."""
    r = refuses(t, "NPKLD-SYM-001", t.obj("a.c", MAIN), t.obj("b.c", MAIN), "-e", "main")
    expect_in("a.o", r.err)
    expect_in("b.o", r.err)


def data_library(t, size=".size x, 4"):
    t.obj("x.s", f".data\n.globl x\n.type x, @object\n{size}\nx: .long 7\n")
    return t.ld("libx.so", "-shared", "-soname=libx.so", "x.o")


READ = ".globl _start\n_start: movl x(%rip), %eax\n ret\n"


@case
def copy_forbidden(t):
    """-z nocopyreloc: an object of a library can't move into the program."""
    lib = data_library(t)
    refuses(t, "NPKLD-SYM-004", t.obj("a.s", READ), lib, "-z", "nocopyreloc", "-z", "text")


@case(differs={"bfd": "copies nothing"})
def copy_of_unknown_size(t):
    """An object of a library whose size isn't known can't be copied."""
    refuses(t, "NPKLD-SYM-005", t.obj("a.s", READ), data_library(t, size=""))


@case(differs={"bfd": "has no such option"})
def back_reference(t):
    """--warn-backrefs: an archive is needed by something behind it."""
    archive(t)
    warns(t, "NPKLD-SYM-007", "libm1.a", "b.o", "-e", "main", "--warn-backrefs")
    warns_not(t, "b.o", "libm1.a", "-e", "main", "--warn-backrefs")
    # What else is needed from the same archive or group comes along with it.
    t.obj("c.c", "int main(void); int start(void) { return main(); }")
    b = t.ar("libb.a", "b.o")
    for before in (["--start-group", "libm1.a", b, "--end-group"], ["--start-lib", "m.o", "b.o", "--end-lib"]):
        r = warns(t, "NPKLD-SYM-007", *before, "c.o", "-e", "start", "--warn-backrefs", also="main")
        expect(r.err.count("backward reference"), 1, f"warnings with {before}")


@case(differs={"bfd": "has no such option"})
def back_references_that_are_known(t):
    """--warn-backrefs-exclude: patterns for archives and members that may be needed from behind."""
    archive(t)
    link = ["libm1.a", "b.o", "-e", "main", "--warn-backrefs", "--warn-backrefs-exclude"]
    for pattern in ("*libm1.a(*)", "*(m.o)", "*") + (("libm1.a", "*.a") if t.npkld else ()):
        warns_not(t, *link, pattern)
    for pattern in ("m.o", "libm2.a*", ""):
        warns(t, "NPKLD-SYM-007", *link, pattern)
    warns_not(t, *link, "nothing", "--warn-backrefs-exclude=*(m.o)")
    warns_not(t, "--start-lib", "m.o", "--end-lib", "b.o", "-e", "main", "--warn-backrefs", "--warn-backrefs-exclude=m.*")


@case
def symbol_with_unknown_version(t):
    """.symver names a version that the version script doesn't have."""
    t.file("v.map", "V1 { global: g; };")
    for name in ("f@@V9", "f@V9"):
        a = t.obj("a.s", f".globl f_1\n.type f_1, @function\nf_1: ret\n.symver f_1, {name}\n")
        result = refuses(t, "NPKLD-SYM-009", "-shared", a, "--version-script=v.map", also="no such version: f@V9")
        expect_not_in("f@V9@V9", result.err)


@case
def broken_version_script(t):
    """A mistake in a version script is reported with its line."""
    a = t.obj("a.c", VERSIONED, "-fPIC")
    t.file("v.map", "V1 {\n  global: f\n  local: *; };\n")
    r = refuses(t, "NPKLD-SCR-011", "-shared", a, "--version-script=v.map")
    expect_in("v.map: version script syntax error: line 3:" if t.npkld else "v.map:3:", r.err, "message")


@case
def anonymous_version_beside_others(t):
    """A version without a name is the only one of its script."""
    a = t.obj("a.c", "int a(void){ return 1; } int b(void){ return 2; }", "-fPIC")
    for text in ("{ global: a; };\nV1 { global: b; };", "V1 { global: b; };\n{ global: a; };",
                 "{ global: a; };\n{ global: b; };"):
        t.file("v.map", text)
        r = refuses(t, "NPKLD-SCR-011", "-shared", a, "--version-script=v.map")
        if t.npkld:
            expect_in("line 2: a version without a name can't stand beside others", r.err, "message")


@case(differs={"lld": "writes the version twice"})
def version_declared_twice(t):
    """A second version of the same name would never be found."""
    a = t.obj("a.c", VERSIONED, "-fPIC")
    t.file("v.map", "V1 { global: f; };\nV1 { local: *; };\n")
    refuses(t, "NPKLD-SCR-011", "-shared", a, "--version-script=v.map", also="V1")


@case
def script_includes_itself(t):
    """A script that includes itself is stopped."""
    t.file("s.ld", "INCLUDE s.ld\n")
    r = refuses(t, "NPKLD-SCR-004", "-T", "s.ld", t.obj("a.c", MAIN))
    expect_in("s.ld", r.err)


@case(differs={"lld": "has no such limit"})
def scripts_nested_too_deep(t):
    """Twenty scripts that include each other are too many."""
    for i in range(20):
        t.file(f"s{i}.ld", f"INCLUDE s{i + 1}.ld\n")
    t.file("s20.ld", "ENTRY(main)\n")
    refuses(t, "NPKLD-SCR-005", "-T", "s0.ld", t.obj("a.c", MAIN))


# --- relocations --------------------------------------------------------------


@case(differs={"bfd": "leaves it out"})
def relocation_for_the_loader(t):
    """Relocations that only the loader applies don't belong in objects."""
    a = t.obj("a.s", ".globl _start\n_start: ret\n.data\nx: .quad 0\n .reloc x, R_X86_64_GLOB_DAT, x\n")
    r = refuses(t, "NPKLD-REL-001", a)
    if t.npkld:
        expect_in("R_X86_64_GLOB_DAT", r.err)


@case
def unknown_relocation(t):
    """A relocation type that the ABI doesn't define."""
    a = t.obj("a.c", CALL)
    types = [(52, "NPKLD-REL-001")]
    if t.npkld:
        types.append((39, "NPKLD-REL-002"))  # which GNU ld still takes
    for number, code in types:
        b = damage(t, a, ".rela.text", at=8, value=number)
        r = refuses(t, code, b, "-e", "main", "--unresolved-symbols=ignore-all")
        if t.npkld:
            expect_in(str(number), r.err)


@case(differs={"bfd": "writes to the code, with a warning"})
def address_in_code_of_a_library(t):
    """An absolute address in code would have to be written at run time."""
    a = t.obj("a.s", ".globl f\nf: movabsq $x, %rax\n ret\n.data\n.globl x\nx: .long 1\n")
    r = refuses(t, "NPKLD-REL-003", "-shared", a)
    expect_in("a.o", r.err)


ADDRESS_IN_CONSTANTS = ".globl main\nmain: movl $42, %eax\n ret\n.data\n.globl x\nx: .long 1\n.section .rodata\n.quad x, x\n"


@case(differs={"lld": "has no such option"})
def loader_writes_to_constants(t):
    """--warn-textrel: -z notext makes the loader write to read-only memory. One warning for each section."""
    a = t.obj("a.s", ADDRESS_IN_CONSTANTS)
    ways = [([], 0), (["--warn-textrel"], 1)]
    if t.npkld:
        ways += [(["--warn-textrel", "--no-warn-textrel"], 0)]
    for args, count in ways:
        r = t.must(["gcc", "-B.tools/", "-pie", "-o", "p", a, "-Wl,-z,notext", *("-Wl," + arg for arg in args)])
        expect(r.err.count("DT_TEXTREL"), count, f"warnings with {args}")
        if t.npkld:
            expect(r.err.count("NPKLD-REL-012 [Warning]"), count, f"warnings with {args}")
    t.refused(t.cc_link("p", "-pie", a, "-Wl,-z,notext,--warn-textrel,--fatal-warnings"), "NPKLD-REL-012")
    # Without such an address there is nothing to say.
    r = t.must(["gcc", "-B.tools/", "-pie", "-o", "p", t.obj("b.c", "int main(void) { return 0; }"), "-Wl,-z,notext,--warn-textrel"])
    expect(r.err, "", "warnings")


@case(differs={"lld": "never warns", "bfd": "has no such option"})
def resolvers_called_while_constants_change(t):
    """--warn-ifunc-textrel: old loaders take the right to run code away from what they write to."""
    a = t.obj("a.s", ADDRESS_IN_CONSTANTS)
    b = t.obj("b.c", """static int f1(void) { return 1; } static void *choose(void) { return f1; }
                        int f(void) __attribute__((ifunc("choose"))); int call(void) { return f(); }""", "-fPIE")
    for args, wanted in (([a, b], False), ([a, b, "-Wl,--warn-ifunc-textrel"], True),
                         ([a, b, "-Wl,--warn-ifunc-textrel,--no-warn-ifunc-textrel"], False), ([a, "-Wl,--warn-ifunc-textrel"], False)):
        r = t.must(["gcc", "-B.tools/", "-pie", "-o", "p", *args, "-Wl,-z,notext"])
        expect("glibc" in r.err, wanted, f"a warning with {args}")
        if t.npkld:
            expect("NPKLD-REL-012" in r.err, wanted, f"a warning with {args}")


@case(differs={"lld": "makes a program that crashes", "bfd": "makes a program that crashes"})
def constants_nobody_can_change(t):
    """A program without a loader can't write to its own constants, whatever -z notext says."""
    r = t.refused(t.cc_link("p", "-static-pie", t.obj("a.s", ADDRESS_IN_CONSTANTS), "-Wl,-z,notext"), "NPKLD-REL-003", "recompile with -fPIE")
    expect_not_in("allow it", r.err)


@case(differs={"lld": "doesn't check it"})
def thread_local_mismatch(t):
    """A thread-local variable in one file is an ordinary one in another."""
    a = t.obj("a.c", "__thread int x = 1; int g;")
    b = t.obj("b.c", "extern int x; int main(void) { return x; }")
    refuses(t, "NPKLD-SYM-006", b, a, "-e", "main")


@case
def thread_local_offset_in_a_library(t):
    """Code compiled for a program can't be part of a library."""
    a = t.obj("a.c", "__thread int x = 1; int f(void) { return x; }", "-fno-pic", "-ftls-model=local-exec")
    refuses(t, "NPKLD-TLS-003", "-shared", a)


@case(differs={"lld": "shortens it all the same"})
def broken_thread_local_code(t):
    """Code for a thread-local variable that isn't in the form the ABI wants can't be shortened."""
    a = t.obj("a.s", """.globl _start
_start: leaq x@tlsgd(%rip), %rdi
 call __tls_get_addr@PLT
 nop
 ret
.section .tdata,"awT"
.globl x
x: .long 1
""")
    refuses(t, "NPKLD-TLS-002", a, t.obj("g.c", "void *__tls_get_addr(void *p) { return p; }"))


@case(differs={"lld": "goes by what is left of it", "bfd": "doesn't look"})
def load_that_another_relocation_changes(t):
    """An instruction that should be shortened, and isn't the same any more when its turn comes."""
    a = t.obj("a.s", """.globl _start, var, opcode
.set opcode, 0x12
_start: .reloc .+1, R_X86_64_8, opcode
 movq var@GOTPCREL(%rip), %rax
 ret
.data
var: .quad 1
""")
    refuses(t, "NPKLD-REL-008", a)
    t.ld("out", a, "--no-relax")


# --- layout -------------------------------------------------------------------


@case(differs={"lld": "keeps them"})
def old_constructors(t):
    """.ctors and .dtors hold addresses of 8 bytes and nothing else."""
    for number, rest in enumerate(('.section .ctors,"aw"\n .quad main\n .long 1', '.section .dtors.1,"aw"\n .long 1\n .quad main\n .long 1')):
        a = t.obj(f"a{number}.s", ".globl main\nmain: ret\n" + rest + "\n")
        for args in ((), ("-Ttext=0x10000",)):
            r = refuses(t, "NPKLD-LAY-001", a, "-e", "main", *args)
            expect_in(rest.split('"')[0].split()[1].strip(","), r.err)


@case(differs={"lld": "writes it", "bfd": "writes it"})
def flat_image_too_big(t):
    """Two sections 2 GiB apart don't make a flat image."""
    a = t.obj("a.c", MAIN)
    t.file("s.ld", "SECTIONS { .text 0x1000 : { *(.text) } .far 0x80000000 : { BYTE(1) } /DISCARD/ : { *(.comment .note* .eh_frame) } }")
    refuses(t, "NPKLD-LAY-002", a, "-T", "s.ld", "--oformat=binary")


@case
def missing_entry(t):
    """An entry symbol that doesn't exist gives a warning, and the program starts with its code."""
    r = warns(t, "NPKLD-LAY-003", t.obj("a.c", MAIN), "-e", "nowhere", also="nowhere")
    expect(r.rc, 0)
    if t.npkld:
        e = t.elf("out")
        expect(e.e_entry, e.section(".text")["sh_addr"], "entry")


@case(differs={"lld": "says nothing", "bfd": "says nothing, as Debian and Ubuntu build it"})
def executable_stack_note(t):
    """An object without .note.GNU-stack gives a warning."""
    t.file("a.s", ".globl _start\n_start: ret\n")
    t.must(["as", "a.s", "-o", "a.o"])
    warns(t, "NPKLD-LAY-020", "a.o", also="a.o")


@case(differs={"lld": "has no such options"})
def warnings_about_memory_can_be_errors(t):
    """--error-execstack and --error-rwx-segments make errors of two warnings, if they aren't turned off."""
    t.file("a.s", ".globl _start\n_start: ret\n" + ".section .note.GNU-stack,\"x\",@progbits\n")
    t.must(["as", "a.s", "-o", "a.o"])
    t.obj("b.s", '.globl _start\n.section .both,"awx"\n_start: ret\n')
    t.file("s.ld", "PHDRS { a PT_LOAD FLAGS(7); } SECTIONS { . = 0x400000; .t : { *(.both) } :a }")
    for name, code, args, say in (("execstack", "NPKLD-LAY-020", ["a.o"], "executable stack"),
                                  ("rwx-segments", "NPKLD-LAY-004", ["b.o", "-T", "s.ld"], "RWX")):
        warns(t, code, *args, say=say)
        warns(t, code, *args, f"--error-{name}", f"--no-error-{name}", say=say)
        warns_not(t, *args, f"--error-{name}", f"--no-warn-{name}")
        warns_not(t, *args, f"--no-warn-{name}", f"--error-{name}")
        (t.dir / "out").unlink()
        refuses(t, code, *args, f"--error-{name}", also="[Error]")
    warns_not(t, "a.o", "-z", "execstack", "--error-execstack")  # this asks for one


# --- unwind tables ------------------------------------------------------------

FRAMES = """
.globl main
main:
.cfi_startproc
 ret
.cfi_endproc
.globl f
f:
.cfi_startproc
 ret
.cfi_endproc
"""


@case(differs={"bfd": "copies it as it is"})
def truncated_unwind_record(t):
    """A record that is longer than its section."""
    b = damage(t, t.obj("a.s", FRAMES), ".eh_frame", at=0, value=0x1000)
    refuses(t, "NPKLD-EHF-001", b, "-e", "main", "--eh-frame-hdr")


@case(differs={"bfd": "copies it as it is"})
def lengths_beyond_all_bounds(t):
    """Unwind records with lengths that are too large for a sum with what stands before them."""
    everything = ", ".join(["0xff"] * 9 + ["1"])
    start = '.globl _start\n_start: ret\n.section .eh_frame,"a",@unwind\n'
    long = t.obj("long.s", start + ".long -1\n.quad -1\n.long 0\n")
    refuses(t, "NPKLD-EHF-001", long, "--eh-frame-hdr", also="extends past")
    # The length of what an FDE says for the language. That it has none is all that a linker can make of it.
    data = t.obj("data.s", start + f"""
        1: .long 3f - 2f
        2: .long 0
        .byte 1
        .string "zLR"
        .byte 1, 0x78, 16, 2, 0x1b, 0x1b, 0x0c, 7, 8
        .balign 8
        3: .long 5f - 4f
        4: .long 4b - 1b, _start - ., 1
        .byte {everything}
        .balign 8
        5:""")
    t.ld("out", data, "--eh-frame-hdr")


@case(differs={"bfd": "gives it the letters for that"})
def unwind_record_without_a_format(t):
    """A common record from before there were letters for the format of addresses. They can only stay what they are."""
    a = t.obj("a.s", """
        .globl _start
        _start: ret
        .section .eh_frame,"a",@unwind
        1: .long 3f - 2f
        2: .long 0
        .byte 1
        .string ""
        .byte 1, 0x78, 16, 0x0c, 7, 8, 0x90, 1
        .balign 8
        3: .long 5f - 4f
        4: .long 4b - 1b
        .quad _start, 1
        .balign 8
        5:""")
    t.ld("fixed", a, "--eh-frame-hdr")
    refuses(t, "NPKLD-REL-003", a, "-pie", "--eh-frame-hdr", also="recompile with -fPIE")


@case(differs={"lld": "writes over it", "bfd": "writes over it"})
def relocated_unwind_record(t):
    """A relocation that changes the length of a record, its kind, or the format that it states."""
    a = t.obj("a.s", FRAMES)
    for place in (0, 4, 9, 0x18, 0x1C):  # two of them in the common record, one in its format, two behind it
        b = damage(t, a, ".rela.eh_frame", at=0, value=place, fmt="<Q")
        refuses(t, "NPKLD-EHF-001", b, "-e", "main", also="relocation changes")
        t.ld("out", damage(t, b, ".rela.eh_frame", at=8, value=0), "-e", "main")  # R_X86_64_NONE does nothing
        os.remove(t.dir / "out")


@case(differs={"bfd": "copies it as it is"})
def unwind_record_without_cie(t):
    """An entry for a function that refers to no common record."""
    data = (t.dir / t.obj("a.s", FRAMES)).read_bytes()
    _, off, _ = sections(data)[".eh_frame"]
    first = 4 + struct.unpack_from("<I", data, off)[0]
    b = damage(t, "a.o", ".eh_frame", at=first + 4, value=first + 2)
    refuses(t, "NPKLD-EHF-002", b, "-e", "main", "--eh-frame-hdr")


@case(differs={"lld": "says nothing", "bfd": "makes no table"})
def unknown_augmentation(t):
    """A common record that can't be read: the section is copied without a search table."""
    data = (t.dir / t.obj("a.s", FRAMES)).read_bytes()
    _, off, _ = sections(data)[".eh_frame"]
    expect(data[off + 9:off + 12], b"zR\0", "augmentation")
    b = damage(t, "a.o", ".eh_frame", at=10, value=ord("Q"), fmt="<B")
    warns(t, "NPKLD-EHF-003", b, "-e", "main", "--eh-frame-hdr")


@case(differs={"lld": "keeps one of them without a word", "bfd": "keeps both without a word"})
def two_records_for_a_function(t):
    """Two entries for one function: the first counts."""
    a = t.obj("a.s", FRAMES)
    data = (t.dir / a).read_bytes()
    _, off, _ = sections(data)[".rela.eh_frame"]
    second = damage(t, a, ".rela.eh_frame", at=24 + 16, value=struct.unpack_from("<q", data, off + 16)[0], fmt="<q")
    warns(t, "NPKLD-EHF-004", second, "-e", "main", "--eh-frame-hdr")


@case
def unwind_table_too_far(t):
    """A search table that is 4 GiB from the code it describes."""
    t.file("s.ld", """SECTIONS {
      .eh_frame_hdr 0x10000 : { *(.eh_frame_hdr) }
      .eh_frame : { *(.eh_frame) }
      .text 0x200000000 : { *(.text) }
    }""")
    a = t.obj("a.s", FRAMES.replace("main", "_start") + '.section .eh_frame,"a",@unwind\n')
    refuses(t, "", a, "-T", "s.ld", "--eh-frame-hdr")


@case(differs={"bfd": "calls it for each reference, and shows nothing of what it says"})
def a_program_that_knows_what_is_missing(t):
    """--error-handling-script: it's told about each library and each symbol that is missing, before the messages."""
    a = t.obj("a.s", ".globl _start\n_start: call lost1\ncall lost1\ncall _Z5lost2i\n.weak weakly\ncall weakly\n")
    b = t.obj("b.s", ".globl f\nf: call lost1\n")
    t.program("ask", '#!/bin/sh\necho "$# $1 $2"\n')
    t.program("fail", '#!/bin/sh\necho "$2"\nexit 3\n')
    r = t.refused(t.ld_try("-o", "p", a, b, "--error-handling-script=./ask"), "NPKLD-SYM-002")
    expect(sorted(r.out.splitlines()), ["2 undefined-symbol _Z5lost2i", "2 undefined-symbol lost1"], "what it's told about symbols")
    r = t.refused(t.ld_try("-o", "p", a, b, "-lnone", "-lnone2", *["-lnone"][:t.npkld], "--error-handling-script", "./ask"), "NPKLD-CLI-005")
    expect(r.out.splitlines(), ["2 missing-lib none", "2 missing-lib none2"], "what it's told about libraries")
    r = t.refused(t.ld_try("-o", "p", a, b, "--error-handling-script=./fail"), "NPKLD-CLI-009")
    expect(sorted(r.out.splitlines()), ["_Z5lost2i", "lost1"], "names that it gets, even if it fails")
    expect_in("exit code 3" if t.npkld else "exited with code 3", r.err, "message about the program")
    if t.npkld:
        expect(r.err.count("NPKLD-CLI-009"), 1, "messages about it")
    r = t.refused(t.ld_try("-o", "p", a, "--error-handling-script=./none"), "NPKLD-CLI-009")
    expect_in("can't be started" if t.npkld else "failed to execute", r.err, "message about a program that isn't there")
    r = t.ld_try("-o", "p", a, b, "--error-handling-script=./ask", "--unresolved-symbols=ignore-all")
    expect((r.rc, r.out), (0, ""), "exit code of a link without errors, and what the program says")
    r = t.ld_try("-o", "p", a, b, "--error-handling-script=./ask", "--warn-unresolved-symbols")
    expect((r.rc, r.out), (0, ""), "the same with warnings only")
    if t.npkld: # ld.lld says nothing of these
        t.ld("libs.so", "-shared", t.obj("s.s", ".globl g\ng: call lost3@PLT\n"))
        for other, code, name in (("4", "NPKLD-SYM-010", "lost3"), ("lost4", "NPKLD-SYM-002", "lost4")):
            r = t.refused(t.ld_try("-o", "p", b, "libs.so", "-e", "f", f"--defsym=lost1={other}", "--error-handling-script=./ask"), code)
            expect(r.out, f"2 undefined-symbol {name}\n", "what a library or an option lacks")
