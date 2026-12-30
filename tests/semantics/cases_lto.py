"""Link-time optimization: objects with GCC's own code, which GCC makes ordinary ones of during the link."""

import os
import re

from cases_options import PT_GNU_STACK
from cases_output import properties, property_note
from harness import Failed, case, expect, expect_in, expect_not_in

LLD = {"lld": "leaves out GCC's own code"}
# GNU ld loads a library of GCC, which does what npkld does itself.
OURS = {"lld": "leaves out GCC's own code", "bfd": "asks GCC's library, which has its own words"}

MAIN = ('#include <stdio.h>\nint f(int); int g(int); extern int v;\n'
        'int main(int c, char **a) { printf("%d %d %d\\n", f(c), g(c), v); return 0; }\n')
F = "int v = 3; int f(int x) { return x + v; } int unused(void) { return 1; }\n"
G = "int h(int); int g(int x) { return h(x) * 2; }\n"
H = "int h(int x) { return x - 9; }\n"
SAID = "4 -16 3"


def code(t, name, source, *flags):
    """An object with GCC's own code, and no other unless `flags` say so."""
    return t.obj(name, source, "-O2", "-flto", *flags)


def four(t):
    """A program of four objects, of which the last has ordinary code."""
    return code(t, "main.c", MAIN), code(t, "f.c", F), code(t, "g.c", G), t.obj("h.c", H, "-O2")


def lto_ar(t, name, *members, flags="rcsD"):
    t.must(["gcc-ar", flags, name, *members])
    return name


def attempt(t, out, *args, cc="gcc"):
    """Link through the compiler, which has a directory of its own for what it makes on the way."""
    (t.dir / "way").mkdir(exist_ok=True)
    return t.command([cc, "-B.tools/", "-O2", "-o", out, *args], env={"TMPDIR": str(t.dir / "way")})


def link(t, out, *args, cc="gcc"):
    """The same, which has to succeed and to leave nothing behind."""
    r = attempt(t, out, *args, cc=cc)
    if r.rc:
        raise Failed(f"{args}: {r.err}")
    if "-save-temps" not in args:
        expect(os.listdir(t.dir / "way"), [], f"files that the link with {args} left behind")
    return t.sound(out)


def told(t, out, *args, cc="gcc"):
    """What GCC is told about each symbol, as `file:name`. Such files are kept with -save-temps."""
    link(t, out, *args, "-save-temps", cc=cc)
    lines = (t.dir / f"{out}.res").read_text().splitlines()
    outcomes, file = {}, ""
    for line in lines[1:]:
        words = line.split()
        if len(words) == 2:
            file = words[0]
            continue
        outcomes.setdefault(f"{file}:{words[3]}", []).append(words[2])
    expect(int(lines[0]), sum(len(line.split()) == 2 for line in lines[1:]), "number of objects")
    return {name: " ".join(what) for name, what in outcomes.items()}


# --- programs and libraries --------------------------------------------------

@case(differs=LLD)
def code_of_gcc_in_programs(t):
    """GCC compiles its own code once the linker knows what it's for. It sees all of the program, so that
    functions of one file end up in those of another."""
    objects = four(t)
    for how in ("-no-pie", "-pie", "-static", "-static-pie"):
        link(t, "p", how, *objects)
        t.prints("p", SAID)
        names = set(t.elf("p").sym_names())
        expect(sorted(names & {"main", "f", "g", "h", "unused"}), ["h", "main"], f"functions that are left with {how}")


@case(differs=LLD)
def code_of_gcc_beside_ordinary_code(t):
    """Objects can have both. Which one counts depends on whether GCC's plugin is asked for."""
    main, f, g, h = four(t)
    both = code(t, "both.c", G, "-ffat-lto-objects")
    fat = [code(t, name, text, "-ffat-lto-objects") for name, text in (("main2.c", MAIN), ("f2.c", F))]
    link(t, "p", main, f, both, h)
    t.prints("p", SAID)
    expect_not_in("g", t.elf("p").sym_names(), "functions")
    link(t, "q", "-fno-lto", *fat, both, h)
    t.prints("q", SAID)
    expect_in("g", t.elf("q").sym_names(), "functions")


@case(differs=LLD)
def what_gcc_is_told(t):
    """For each symbol, GCC has to know whose definition counts, and who else refers to it."""
    main = code(t, "a.c", '#include <stdio.h>\nint own(void) { return 1; } int needed(void) { return 2; }\n'
                          '__attribute__((weak)) int both(void) { return 3; } __attribute__((weak)) int first(void) { return 4; }\n'
                          '__attribute__((weak)) int nobody(void); int other(void), regular(void);\n'
                          'int main(void) { printf("%d %d %d %d %d\\n", own(), both(), first(), nobody ? 1 : 0, other() + regular()); }\n')
    second = code(t, "b.c", "int both(void) { return 5; } __attribute__((weak)) int first(void) { return 6; }\n"
                            "int own(void); int other(void) { return own() * 100; }\n")
    regular = t.obj("r.c", "int needed(void); int regular(void) { return needed() * 1000; }\n")
    outcomes = told(t, "p", main, second, regular)
    t.prints("p", "1 5 4 0 2100")
    expect({name: outcomes[name] for name in outcomes if not name.endswith(":printf")}, {
        "a.o:main": "PREVAILING_DEF", "a.o:own": "PREVAILING_DEF_IRONLY", "a.o:needed": "PREVAILING_DEF",
        "a.o:both": "PREEMPTED_IR", "a.o:first": "PREVAILING_DEF_IRONLY", "a.o:nobody": "UNDEF",
        "a.o:other": "RESOLVED_IR", "a.o:regular": "RESOLVED_EXEC",
        "b.o:both": "PREVAILING_DEF_IRONLY", "b.o:first": "PREEMPTED_IR", "b.o:own": "RESOLVED_IR",
        "b.o:other": "PREVAILING_DEF_IRONLY"}, "what becomes of the symbols")


@case(differs=LLD)
def ordinary_code_wins_over_code_of_gcc(t):
    """A weak function in GCC's code gives way to a strong one in ordinary code."""
    a = code(t, "a.c", '#include <stdio.h>\n__attribute__((weak)) int f(void) { return 1; }\nint main(void) { printf("%d\\n", f()); }\n')
    b = t.obj("b.c", "int f(void) { return 2; }\n")
    for order in ([a, b], [b, a]):
        expect(told(t, "p", *order)["a.o:f"], "PREEMPTED_REG", "what becomes of f")
        t.prints("p", "2")


@case(differs=LLD)
def symbols_that_libraries_refer_to(t):
    """What a library may call stays in the program, even if nothing in the program does."""
    t.cc_link("libs.so", "-shared", "-fPIC", t.obj("s.c", "int back(void); int go(void) { return back() + 1; }\n", "-fPIC"))
    a = code(t, "a.c", '#include <stdio.h>\nint go(void); int back(void) { return 40; } int idle(void) { return 1; }\n'
                       'int main(void) { printf("%d\\n", go()); }\n')
    outcomes = told(t, "p", a, "libs.so")
    t.prints("p", "41")
    expect([outcomes["a.o:back"], outcomes["a.o:idle"]], ["PREVAILING_DEF_IRONLY_EXP", "PREVAILING_DEF_IRONLY"], "back and idle")
    if t.npkld: # GNU ld hasn't looked at a library's names yet
        expect(outcomes["a.o:go"], "RESOLVED_DYN", "what becomes of go")
    names = t.elf("p").sym_names()
    expect(["back" in names, "idle" in names], [True, False], "whether back and idle are there")


@case(differs=LLD)
def code_of_gcc_in_a_library(t):
    """GCC keeps what the library exports, which visibility and version scripts decide."""
    a = code(t, "a.c", '__attribute__((visibility("hidden"))) int hid(void) { return 1; } int also(void) { return 5; }\n'
                       'int pub(void) { return hid() + 3; }\n', "-fPIC")
    outcomes = told(t, "liba.so", "-shared", "-fPIC", a)
    expect([outcomes[f"a.o:{name}"] for name in ("hid", "pub", "also")],
           ["PREVAILING_DEF_IRONLY", "PREVAILING_DEF_IRONLY_EXP", "PREVAILING_DEF_IRONLY_EXP"], "what becomes of the symbols")
    expect(set(t.elf("liba.so").dynsym_names()) & {"hid", "pub", "also"}, {"pub", "also"}, "exports")
    t.file("v.map", "V1 { global: pub; local: *; };\n")
    link(t, "libb.so", "-shared", "-fPIC", "-Wl,--version-script=v.map", a)
    expect({name for name in t.versioned_names("libb.so") if "pub" in name or "also" in name}, {"pub@@V1"}, "exports with a script")
    link(t, "p", "-pie", code(t, "m.c", '#include <stdio.h>\nint pub(void); int main(void) { printf("%d\\n", pub()); }\n'), "libb.so")
    t.prints("p", "4")


@case(differs=LLD)
def versions_in_code_of_gcc(t):
    """A function can have a version for old programs and one for new ones, as GCC's attribute symver says."""
    a = code(t, "a.c", '__attribute__((symver("fun@V1"))) int before(void) { return 1; }\n'
                       '__attribute__((symver("fun@@V2"))) int now(void) { return 2; }\n', "-fPIC")
    t.file("v.map", "V1 { global: fun; local: *; }; V2 { global: fun; } V1;\n")
    link(t, "liba.so", "-shared", "-fPIC", "-Wl,--version-script=v.map", a)
    expect({name for name in t.versioned_names("liba.so") if "fun" in name}, {"fun@V1", "fun@@V2"}, "versions of fun")
    link(t, "p", code(t, "m.c", '#include <stdio.h>\nint fun(void); int main(void) { printf("%d\\n", fun()); }\n'), "liba.so")
    t.prints("p", "2")


@case(differs=LLD)
def code_of_gcc_for_cpp(t):
    """Templates are in every object that uses them, in groups of which one counts."""
    head = ("#include <string>\n#include <vector>\n#include <cstdio>\nstruct E { int v; }; std::string make(int); void thrower(int);\n"
            "template<class T> T add(T a, T b) { return a + b; }\n")
    first = head + ("int main() { std::vector<std::string> v; for (int i = 0; i < 3; i++) v.push_back(make(i));\n"
                    'try { thrower(3); } catch (E &e) { printf("%d ", e.v); } printf("%s\\n", add(v[0], v[2]).c_str()); }\n')
    second = head + ('std::string make(int i) { std::vector<std::string> w(4, std::to_string(i)); w.push_back("x"); return add(w[1], w[4]); }\n'
                     "void thrower(int x) { if (x) throw E{x}; }\n")
    a, b = code(t, "a.cpp", first), code(t, "b.cpp", second)
    ordinary = t.obj("c.cpp", second, "-O2")
    for objects in ([a, b], [a, ordinary], [ordinary, a], ["-static", a, b]):
        link(t, "p", *objects, cc="g++")
        t.prints("p", "3 0x2x")
    outcomes = told(t, "p", ordinary, a, cc="g++")
    shared = [name for name in outcomes if name.startswith("a.o:_ZSt") or name.startswith("a.o:_ZNSt")]
    expect("PREEMPTED_REG" in {outcomes[name] for name in shared}, True, "whether the other object's templates count")


@case(differs=LLD)
def common_symbols_in_code_of_gcc(t):
    """Of common symbols the largest counts, whoever has it."""
    first = '#include <stdio.h>\nint c; int many[4]; void show(void); int main(void) { c = 4; many[3] = 6; show(); }\n'
    second = '#include <stdio.h>\nint c; int many[40]; void show(void) { many[39] = 7; printf("%d %d %d\\n", c, many[3], many[39]); }\n'
    a = code(t, "a.c", first, "-fcommon", "-w")
    b, ordinary = code(t, "b.c", second, "-fcommon", "-w"), t.obj("c.c", second, "-O2", "-fcommon")
    for objects in ([a, b], [b, a], [a, ordinary], [ordinary, a]):
        outcomes = told(t, "p", "-w", *objects)
        t.prints("p", "4 6 7")
        if b in objects:
            expect(outcomes["b.o:many"], "PREVAILING_DEF_IRONLY", "whose array counts")
        expect(outcomes["a.o:many"].startswith("PREVAILING"), False, "whether the small array counts")


# --- where the objects come from ---------------------------------------------

@case(differs=LLD)
def archives_with_code_of_gcc(t):
    """GCC finds a member of an archive by the archive's name and where in it the member is."""
    main, f, g, h = four(t)
    unwanted = code(t, "u.c", "int lost(void); int nobody_asks(void) { return lost(); }\n")
    lto_ar(t, "liball.a", unwanted, f, g, h)
    lto_ar(t, "libthin.a", unwanted, f, g, h, flags="rcsDT")
    lto_ar(t, "lib1.a", f)
    lto_ar(t, "lib2.a", g, h)
    for args in ([main, "liball.a"], [main, "libthin.a"], [main, "lib1.a", "lib2.a"], [main, "-L.", "-lall"],
                 [main, "-Wl,--whole-archive", "lib1.a", "lib2.a", "-Wl,--no-whole-archive"],
                 [t.obj("m2.c", MAIN), "liball.a"]):
        link(t, "p", *args)
        t.prints("p", SAID)
    outcomes = told(t, "p", main, "liball.a")
    places = {name.partition(":")[0] for name in outcomes} - {"main.o"}
    data = (t.dir / "liball.a").read_bytes()
    starts = {f"liball.a@{hex(data.index((t.dir / name).read_bytes()))}" for name in (f, g)}
    expect(places, starts, "names of the members")
    expect({name.partition(":")[0] for name in told(t, "p", main, "libthin.a")}, {"main.o", "f.o", "g.o"}, "names of thin members")
    if t.npkld: # which takes a value for a common symbol only if it's asked to, but no other common symbol
        common = code(t, "m3.c", MAIN.replace("extern int v", "int v"), "-fcommon")
        lto_ar(t, "libcommon.a", code(t, "c.c", "int v; int more(void) { return 1; }\n", "-fcommon"))
        lto_ar(t, "libvalue.a", code(t, "v.c", "int v = 7;\n"))
        for option, value in (("--fortran-common", 7), ("--no-fortran-common", 0)):
            outcomes = told(t, "p", common, "libcommon.a", "libvalue.a", t.obj("fgh.c", "int f(int x) { return x; }\n" + G + H), f"-Wl,{option}")
            t.prints("p", f"1 -16 {value}")
            expect([name for name in outcomes if name.startswith("libcommon.a")], [], "symbols of a member that nobody needs")


@case(differs={"lld": "leaves out GCC's own code", "bfd": "has no --start-lib"})
def objects_with_code_of_gcc_as_a_library(t):
    """--start-lib: such objects are taken if something wants them."""
    main, f, g, h = four(t)
    unwanted = code(t, "u.c", "int lost(void); int nobody_asks(void) { return lost(); }\n")
    weak = code(t, "w.c", "int lost(void); __attribute__((weak)) int f(int); int perhaps(void) { return f ? lost() : 0; }\n")
    outcomes = told(t, "p", main, "-Wl,--start-lib", unwanted, weak, f, g, h, "-Wl,--end-lib")
    t.prints("p", SAID)
    expect({name.partition(":")[0] for name in outcomes}, {"main.o", "f.o", "g.o"}, "objects that GCC compiles")


@case(differs=LLD)
def what_gcc_brings_in(t):
    """GCC may call functions that no input asked for, and archives still have them."""
    a = code(t, "a.c", '#include <stdio.h>\n#include <string.h>\nint main(int c, char **v) { char b[300]; memset(b, c, sizeof b);\n'
                       '__int128 x = c * 700; x /= (c + 6); printf("%d %d\\n", b[c + 200], (int)x); }\n')
    for how in ("-static", "-pie"):
        link(t, "p", how, a)
        t.prints("p", "1 100")


@case(differs=LLD)
def files_of_a_link_with_code_of_gcc(t):
    """A dependency file and -t name what was there before, and with -save-temps GCC's objects stay."""
    objects = four(t)
    link(t, "p", *objects, "-Wl,--dependency-file=p.d")
    names = (t.dir / "p.d").read_text()
    for name in objects:
        expect_in(name, names, "dependencies")
    expect_not_in("ltrans", names, "dependencies")
    lines = attempt(t, "p", *objects, "-Wl,-t").out.splitlines()
    expect([line for line in lines if line in objects], list(objects), "inputs that -t shows")
    link(t, "p", *objects, "-save-temps")
    expect((t.dir / "p.ltrans0.ltrans.o").exists(), True, "whether GCC's object is there with -save-temps")
    r = attempt(t, "p", *objects, "-Wl,-plugin-save-temps")
    expect((r.rc, any(name.endswith(".o") for name in os.listdir(t.dir / "way"))), (0, True), "GCC's objects with -plugin-save-temps")


@case(differs={"lld": "leaves out GCC's own code", "bfd": "tells GCC everything in a file, and in other words"})
def more_objects_than_a_command_line_holds(t):
    """The names go into a file if they are too long for a command line, whatever is in them."""
    where = "it's a \"long\" way \\ " + "x" * 200
    deep = "/".join([where] * 14)
    (t.dir / deep).mkdir(parents=True)
    count = 40
    parts = [code(t, f"part{i}.c", f"int part{i}(void) {{ return {i}; }}\n") for i in range(count)]
    lto_ar(t, "libparts.a", *parts)
    os.rename(t.dir / "libparts.a", t.dir / deep / "libparts.a")
    names = [f"part{i}" for i in range(count)]
    main = code(t, "main.c", "#include <stdio.h>\n" + "".join(f"int {name}(void);\n" for name in names)
                + 'int main(void) { printf("%d\\n", ' + " + ".join(f"{name}()" for name in names) + "); }\n")
    t.file("say", '#!/bin/sh\nfor a in "$@"; do case "$a" in @*) cp "${a#@}" said.txt; echo "$a" > where.txt;; esac; done\nexit 1\n')
    t.program("lto-wrapper", (t.dir / "say").read_text())
    r = t.refused(t.ld_try("-o", "p", main, f"{deep}/libparts.a", "-e", "main", "-plugin-opt=./lto-wrapper",
                           "-plugin-opt=-fresolution=p.res"), "NPKLD-ELF-013")
    expect_in("./lto-wrapper: exit code 1", r.err, "message")
    said = (t.dir / "said.txt").read_text()
    expect((t.dir / "where.txt").read_text().strip(), "@p.res.args", "name of the file")
    expect((t.dir / "p.res.args").exists(), False, "whether it's still there")
    words = [re.sub(r"\\(.)", r"\1", line) for line in said.splitlines()]
    expect([words[:3], len(words)], [["-fresolution=p.res", "-flinker-output=exec", "main.o"], count + 3], "arguments")
    expect(all(word.startswith(f"{deep}/libparts.a@0x") for word in words[3:]), True, "names of the members")
    expect_in(r"/it\'s\ a\ \"long\"\ way\ \\\ xxx", said, "names as they stand in the file")


@case(differs=OURS)
def what_gcc_has_to_make(t):
    """GCC has to know what kind of output its objects are for. If an option says that it does, nobody tells it."""
    a = code(t, "a.c", "int _start(void) { return 0; }\n")
    ordinary = t.obj("b.c", "int b;\n")
    t.program("lto-wrapper", "#!/bin/sh\necho $* > said.txt\nexit 1\n")
    for how, words in ((["-static"], "-flinker-output=exec a.o"), (["-no-pie"], "-flinker-output=exec a.o"),
                       (["-pie"], "-flinker-output=pie a.o"), (["-static", "-pie", "--no-dynamic-linker"], "-flinker-output=pie a.o"),
                       (["-shared"], "-flinker-output=dyn a.o"), (["-r"], "-flinker-output=rel a.o"),
                       (["-r", ordinary], "-flinker-output=nolto-rel a.o"), (["-plugin-opt=-linker-output-known"], "a.o"),
                       (["-plugin-opt=-fresolution=x.res"], "-fresolution=x.res -flinker-output=exec a.o")):
        t.refused(t.ld_try("-o", "p", a, *how, "-plugin-opt=./lto-wrapper"), "NPKLD-ELF-013")
        expect((t.dir / "said.txt").read_text().strip(), words, f"arguments of lto-wrapper with {how}")


@case(differs=LLD)
def notes_beside_code_of_gcc(t):
    """What a program says about stacks and processors comes from what GCC has made, not from its own code."""
    flags = ("-fcf-protection=full",)
    link(t, "p", *flags, code(t, "main.c", MAIN, *flags), code(t, "f.c", F, *flags), code(t, "g.c", G + H, *flags))
    link(t, "q", *flags, t.obj("main2.c", MAIN, *flags), t.obj("f2.c", F, *flags), t.obj("g2.c", G + H, *flags))
    p, q = t.elf("p"), t.elf("q")
    expect(properties(p), properties(q), "properties")
    expect(p.segments(PT_GNU_STACK)[0]["p_flags"], q.segments(PT_GNU_STACK)[0]["p_flags"], "flags of the stack")
    if t.npkld: # which begins again after GCC, and mustn't forget what it had to say
        r = attempt(t, "p", *flags, "main.o", "f.o", "g.o", t.obj("bare.s", ".globl bare\nbare: ret\n"), "-Wl,-z,cet-report=warning")
        expect((r.rc, r.err.count("NPKLD-LAY-021"), "bare.o" in r.err), (0, 1, True), "exit code, and warnings about an object without the note")
        r = attempt(t, "p", *flags, "main.o", "f.o", "g.o", t.obj("new.s", property_note(isa=4) + "nop\n"), "-Wl,-z,isa-level-report=needed")
        expect((r.rc, r.out.count("new.o: x86 ISA needed: x86-64-v3\n")), (0, 1), "exit code, and reports about an object that needs a newer processor")


# --- lists that GCC doesn't write by itself ----------------------------------

DEFINED, WEAK, UNDEFINED = 0, 1, 2


def listed(t, name, *lists):
    """An object with GCC's lists of names, but without its code: (name, group, kind) for each name."""
    return t.obj(name, "\n".join(
        f'.section .gnu.lto_.symtab.{part}a,"e",@progbits\n' + "".join(
            f'.asciz "{symbol}"\n.asciz "{group}"\n.byte {kind}, 0\n.quad 0\n.long {slot}\n' for slot, (symbol, group, kind) in enumerate(names))
        for part, names in enumerate(lists, 1)) + ".comm __gnu_lto_slim,1,1\n")


@case(differs=OURS)
def lists_of_names_in_code_of_gcc(t):
    """An object can have several lists, and strong definitions in groups. What GCC makes can't need more of its code."""
    t.program("lto-wrapper", '#!/bin/sh\nfor a in "$@"; do case "$a" in -fresolution=*) cp "${a#*=}" said.txt;; esac; done\necho ok.o\n')
    how = ("-plugin-opt=./lto-wrapper", "-plugin-opt=-fresolution=p.res", "--plugin-save-temps")
    t.obj("ok.s", ".globl _start, once, far\n_start: ret\nonce: ret\nfar: ret\n")
    a = listed(t, "a.s", [("_start", "", DEFINED), ("once", "once", DEFINED), ("far", "", UNDEFINED)])
    b = listed(t, "b.s", [("once", "once", DEFINED)], [("far", "", DEFINED), ("once", "once", DEFINED)])
    c = listed(t, "c.s", [("lost", "", UNDEFINED)], [("lost", "", UNDEFINED), ("idle", "", DEFINED)])
    t.ld("p", *how, a, "--start-lib", c, b, "--end-lib")
    expect((t.dir / "said.txt").read_text().splitlines(), [
        "2", "a.o 3", "0 1a PREVAILING_DEF _start", "1 1a PREVAILING_DEF_IRONLY once", "2 1a RESOLVED_IR far",
        "b.o 3", "0 1a PREEMPTED_IR once", "0 2a PREVAILING_DEF_IRONLY far", "1 2a PREEMPTED_IR once"], "what GCC is told")
    twice = listed(t, "d.s", [("once", "", DEFINED)])
    t.refused(t.ld_try("-o", "p", *how, a, b, twice), "NPKLD-SYM-001", "once")

    # What GCC has made stands where its code was, and may need something from an archive in front of it.
    t.obj("ok.s", ".globl _start\n_start: jmp late\nmade: ret\n")
    t.ar("libwith.a", t.obj("with.s", ".globl late\nlate: ret\n"))
    one, two = (t.obj(f"{name}.s", f".globl {name}\n{name}: ret\n") for name in ("one", "two"))
    elf = t.elf(t.ld("p", *how, "libwith.a", one, a, two, b))
    expect(sorted(("one", "made", "two", "late"), key=lambda name: elf.sym(name)["value"]), ["one", "made", "late", "two"], "order")
    t.ld("p", *how, "libwith.a", a, b)
    t.ar("liblate.a", listed(t, "late.s", [("late", "", DEFINED)]))
    r = t.refused(t.ld_try("-o", "p", *how, a, b, "liblate.a"), "NPKLD-ELF-011", "late.o")
    expect_in("only what GCC has made of the others needs it", r.err, "message")


# --- options -----------------------------------------------------------------

@case(differs=LLD)
def options_that_name_symbols_in_code_of_gcc(t):
    """What an option refers to has to stay, although nothing in the program needs it."""
    objects = four(t)
    link(t, "p", *objects, "-Wl,-u,unused")
    expect_in("unused", t.elf("p").sym_names(), "functions with -u")
    link(t, "p", *objects, "-Wl,--defsym=other=unused")
    elf = t.elf("p")
    expect(elf.sym("other")["value"], elf.sym("unused")["value"], "address of another name for unused")
    outcomes = told(t, "p", *objects[:3], "-Wl,--defsym=h=f") # h isn't in GCC's code, but f is
    t.prints("p", "4 8 3")
    if t.npkld: # GNU ld calls it undefined
        expect(outcomes["g.o:h"], "RESOLVED_EXEC", "what becomes of another name for f")
    outcomes = told(t, "p", *objects[:3], code(t, "h3.c", H), "-Wl,--defsym=h=f")
    t.prints("p", "4 8 3")
    if t.npkld:
        expect(outcomes["h3.o:h"], "PREEMPTED_REG", "what becomes of the function whose name now means f")
    link(t, "p", *objects, "-rdynamic")
    expect_in("unused", t.elf("p").dynsym_names(), "exports with -rdynamic")
    link(t, "p", "-nostdlib", "-static", "-Wl,-e,mine",
         code(t, "e.c", 'void mine(void) { __asm__ volatile ("syscall" : : "a"(60), "D"(7)); __builtin_unreachable(); }\n'))
    t.prints("p", "", rc=7)


@case(differs={"lld": "leaves out GCC's own code", "bfd": "loses the functions"})
def functions_that_gcc_would_drop(t):
    """-init and -fini name functions that only the loader calls, and a script can name others."""
    t.file("s.ld", "SECTIONS { .extra : { QUAD(unused) } } INSERT AFTER .data;\n")
    link(t, "p", "-no-pie", *four(t), "-Wl,-T,s.ld")
    elf = t.elf("p")
    expect(int.from_bytes(elf.content(".extra"), "little"), elf.sym("unused")["value"], "address of a function in the script")
    a = code(t, "a.c", '#include <stdio.h>\nvoid one(void) { puts("one"); } void three(void) { puts("three"); }\n'
                       'int main(void) { puts("two"); return 0; }\n')
    link(t, "p", a, "-Wl,-init,one,-fini,three")
    t.prints("p", "one\ntwo\nthree")


@case(differs=LLD)
def another_name_for_calls_in_code_of_gcc(t):
    """--wrap=f: calls of f go to __wrap_f, which has the one that is meant by __real_f."""
    a = code(t, "a.c", '#include <stdio.h>\nint f(int); int __real_f(int); int __wrap_f(int x) { return 100 + __real_f(x); }\n'
                       'int main(int c, char **v) { printf("%d\\n", f(c)); }\n')
    ordinary = t.obj("f.c", F)
    link(t, "p", a, ordinary, "-Wl,--wrap=f")
    t.prints("p", "104")
    caller = t.obj("m.c", MAIN.replace("g(c)", "0"))
    around = "int __real_f(int); int __wrap_f(int x) { return 100 + __real_f(x); }\n"
    for wrapper, wrapped in ((code(t, "w.c", around), code(t, "f3.c", F)), (code(t, "w.c", around), ordinary), (t.obj("w2.c", around), code(t, "f3.c", F))):
        link(t, "p", caller, wrapper, wrapped, "-Wl,--wrap=f")
        t.prints("p", "104 0 3")
    b = code(t, "b.c", '#include <stdio.h>\n#include <stdlib.h>\nvoid *__real_malloc(size_t); int n;\n'
                       'void *__wrap_malloc(size_t x) { n++; return __real_malloc(x); }\n'
                       'int main(void) { char *volatile p = malloc(4); p[0] = 1; printf("%d %d\\n", n, p[0]); free(p); return 0; }\n')
    link(t, "p", b, "-Wl,--wrap=malloc")
    t.prints("p", "1 1")


@case(differs=LLD)
def leaving_out_and_moving_code_of_gcc(t):
    """What GCC makes is linked like any other object."""
    objects = four(t)
    t.file("s.ld", "SECTIONS { .far 0x200000000 : { *(.far) } } INSERT AFTER .bss;\n")
    far = code(t, "far.c", '__attribute__((section(".far"))) int far_one = 5;\n')
    main = code(t, "m.c", '#include <stdio.h>\nextern int far_one; int f(int); int main(int c, char **v) { printf("%d %d\\n", f(c), far_one); }\n',
                "-mcmodel=large")
    link(t, "p", "-Wl,--gc-sections", *objects)
    t.prints("p", SAID)
    # Here the linker has to begin a third time, as shortened code wouldn't reach what the script puts so far away.
    reader = t.obj("r.c", "extern int far_one; int *where(void) { return &far_one; }\n", "-O2", "-fPIC")
    r = attempt(t, "p", "-mcmodel=large", "-no-pie", main, objects[1], far, reader, "-Wl,-T,s.ld", "-Wl,-t")
    expect(r.rc, 0, f"exit code of the link ({r.err})")
    t.prints("p", "4 5")
    lines = r.out.splitlines()
    expect([name for name in (main, far) if lines.count(name) != 1], [], "inputs that -t doesn't show once")
    expect(os.listdir(t.dir / "way"), [], "files that are left")


# --- -r ----------------------------------------------------------------------

@case(differs=LLD)
def joined_objects_with_code_of_gcc(t):
    """With -r, GCC joins its code into one object for a later link, unless ordinary code is among it."""
    main, f, g, h = four(t)
    more = code(t, "h2.c", H)

    def lists(name):
        return sum(section.startswith(".gnu.lto_.symtab") for section in t.elf(name).section_names())

    link(t, "r.o", "-r", main, f)
    expect(lists("r.o"), 1, "lists of symbols")
    link(t, "p", "r.o", g, h)
    t.prints("p", SAID)
    link(t, "s.o", "-r", "r.o", g, more)
    link(t, "p", "s.o")
    t.prints("p", SAID)

    r = attempt(t, "m.o", "-r", main, f, h)
    expect((r.rc, lists("m.o")), (0, 0), "exit code, and lists of symbols beside ordinary code")
    if t.npkld:
        expect(r.err.count("NPKLD-ELF-014"), 1, "warnings that there's nothing left to optimize")
    else:
        expect_in("incremental linking of LTO and non-LTO objects", r.out + r.err, "warning")
    link(t, "p", "m.o", g)
    t.prints("p", SAID)
    link(t, "n.o", "-r", "-flinker-output=nolto-rel", main, f)
    expect(lists("n.o"), 0, "lists of symbols, if only ordinary code is wanted")
    link(t, "p", "n.o", g, h)
    t.prints("p", SAID)


@case
def joined_objects_that_keep_code_of_gcc(t):
    """Without GCC, -r puts the code of all inputs into one object. GCC tells them apart later."""
    main, f, g, _ = four(t)
    more = code(t, "h2.c", H)
    source = "#include <string>\nint size(int); template<class T> T twice(T a) { return a + a; }\n"
    x = code(t, "x.cpp", source + 'int main() { return size(3) + twice(std::string("ab")).size(); }\n')
    y = code(t, "y.cpp", source + 'int size(int n) { return twice(std::string(n, \'c\')).size(); }\n')
    t.ld("r.o", "-r", main, f)
    t.ld("s.o", "-r", x, y)
    expect(sum(name.startswith(".gnu.lto_.symtab") for name in t.elf("r.o").section_names()), 2, "lists of symbols")
    if t.linker == "lld": # which can't link the result
        t.must(["ln", "-sf", "/usr/bin/ld", ".tools/ld"])
    link(t, "p", "r.o", g, more)
    t.prints("p", SAID)
    link(t, "q", "s.o", cc="g++")
    t.prints("q", "", rc=10)


@case
def names_that_a_joined_object_has_twice(t):
    """Such an object can define a name more than once. As always, a strong definition counts, or else the largest common one."""
    parts = [code(t, "a.c", '#include <stdio.h>\nextern int many[]; int f(void); void show(void);\n'
                            '__attribute__((weak)) int f(void) { return 1; }\nint few[3]; int main(void) { show(); few[2] += f(); printf("%d\\n", few[2]); }\n', "-fcommon"),
             code(t, "b.c", "int few[30]; int f(void) { return 2; } void show(void) { few[2] = 40; few[29] = 1; }\n", "-fcommon")]
    if t.linker == "lld": # which can't link the result
        t.must(["ln", "-sf", "/usr/bin/ld", ".tools/ld"])
    for order in (parts, parts[::-1]):
        t.must([t.ld_path, "-r", "-o", "r.o", *order])
        outcomes = told(t, "p", "r.o")
        t.prints("p", "42")
        if t.npkld: # GNU ld says something else, and GCC makes the best of it
            what = " ".join(["PREEMPTED_IR", "PREVAILING_DEF_IRONLY"][::1 if order == parts else -1])
            expect([outcomes["r.o:f"], outcomes["r.o:few"]], [what] * 2, f"which f and which array count in {order}")


@case(differs={"lld": "makes an object that can't be linked", "bfd": "has a section for objects with both"})
def joined_objects_that_lose_code_of_gcc(t):
    """GCC would overlook the ordinary code beside its own, so that no such object is made."""
    main, f, g, h = four(t)
    r = t.refused(t.ld_try("-r", "-o", "r.o", main, h, f), "NPKLD-ELF-011")
    expect([r.err.count(name) for name in ("main.o:", "f.o:", "h.o:")], [1, 1, 0], "objects that messages name")
    both = code(t, "both.c", F, "-ffat-lto-objects")
    t.ld("r.o", "-r", both, h)
    expect([name for name in t.elf("r.o").section_names() if "lto" in name], [], "sections with GCC's code")
    link(t, "p", main, "r.o", g)
    t.prints("p", SAID)


# --- when something is wrong -------------------------------------------------

@case(differs=OURS)
def when_gcc_fails(t):
    """The link ends with an error if GCC can't compile its code, or isn't there."""
    a = code(t, "a.c", "int main(void) { return 0; }\n")
    t.program("one/lto-wrapper", "#!/bin/sh\necho sorry >&2\nexit 3\n")
    t.program("two/lto-wrapper", "#!/bin/sh\nkill -9 $$\n")
    for program, why in (("one", ": exit code 3\n"), ("two", ": it was ended by signal 9\n"), ("none", ": it can't be started")):
        r = t.refused(t.ld_try("-o", "p", a, "-e", "main", f"-plugin-opt={program}/lto-wrapper"), "NPKLD-ELF-013")
        expect_in(f"link-time optimization failed: {program}/lto-wrapper{why}", r.err, "message")
        expect((r.rc, (t.dir / "p").exists()), (1, False), "exit code, and whether there is an output")
    t.program("lto-wrapper", "#!/bin/sh\necho none.o\n")
    t.refused(t.ld_try("-o", "p", a, "-e", "main", "-plugin-opt=lto-wrapper"), "NPKLD-CLI-004", "none.o")
    # Something else that a plugin gets isn't meant for us.
    t.refused(t.ld_try("-o", "p", a, "-e", "main", "-plugin-opt=mylto-wrapper", "-plugin-opt=wrapper"), "NPKLD-ELF-011", "a.o")


@case(differs=LLD)
def wrong_symbols_in_code_of_gcc(t):
    """What is missing or there twice is found as in ordinary code."""
    main, f, g, h = four(t)
    r = t.refused(attempt(t, "p", main, f), "NPKLD-SYM-002")
    expect(sorted(name for name in ("f", "g", "h") if re.search(rf"\b{name}\b['\n]", r.err)), ["g"], "names in messages about undefined ones")
    twice = code(t, "twice.c", H)
    for objects in ([main, f, g, h, twice], [main, f, g, twice, h], [main, f, g, twice, code(t, "again.c", H)]):
        r = t.refused(attempt(t, "p", *objects), "NPKLD-SYM-001")
        for name in objects[3:]:
            expect_in(name, r.err, "message about h")
    expect(os.listdir(t.dir / "way"), [], "files that are left")
    if t.npkld: # GCC has nothing to do then
        t.program("lto-wrapper", "#!/bin/sh\necho called > called.txt\nexit 1\n")
        t.refused(t.ld_try("-o", "p", main, f, g, h, twice, "-e", "main", "-plugin-opt=./lto-wrapper"), "NPKLD-SYM-001", "h")
        expect((t.dir / "called.txt").exists(), False, "whether GCC was called")


@case(differs={"lld": "leaves out GCC's own code", "bfd": "reads on behind the end"})
def damaged_lists_in_code_of_gcc(t):
    """The list of symbols can end too early, or have numbers that mean nothing."""
    good = (t.dir / code(t, "a.c", "int main(void) { return 0; }\n")).read_bytes()
    at = good.index(b"main\0\0")
    for change, what in (((at + 6, 9), "kind"), ((at + 7, 4), "visibility"), ((at + 15, 0x80), "size"), ((at + 4, 65), "end of the name")):
        bad = bytearray(good)
        bad[change[0]] = change[1]
        if what == "end of the name":
            bad[at:at + 20] = b"A" * 20
        t.file("bad.o", bytes(bad))
        for how in (["bad.o"], ["--start-lib", "bad.o", "--end-lib"]):
            r = t.refused(t.ld_try("-o", "p", *how, "-e", "main", "-plugin-opt=lto-wrapper"), "NPKLD-ELF-008", "damaged .gnu.lto_.symtab")
            expect_in("bad.o", r.err, f"message about a wrong {what}")
    # A section of another kind isn't such a list, whatever it's called.
    a = t.obj("n.s", '.section .gnu.lto_.symtab.1,"e",@note\n.byte 1\n.text\n.globl _start\n_start: ret\n')
    t.ld("p", a, "-plugin-opt=lto-wrapper")
