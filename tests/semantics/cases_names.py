"""Names: which of them the rules of version scripts and lists take, how C++ ones are shown, and
where in the source messages find the place that they are about."""

import json
import os
import re

from harness import LLVM_BIN, case, expect, expect_in, expect_not_in

# Symbols, and what they are in C++.
CPP = {
    "_ZN2ns3FooC1Ev": "ns::Foo::Foo()",
    "_ZN2ns3FooC2Ev": "ns::Foo::Foo()",
    "_ZN2ns3Foo3barEi": "ns::Foo::bar(int)",
    "_ZN2ns3Foo3barEc": "ns::Foo::bar(char)",
    "_ZN2ns3varE": "ns::var",
    "_ZN2ns4nestENS_3BoxINS0_IiEEEE": "ns::nest(ns::Box<ns::Box<int> >)",
    "_Z3twoid": "two(int, double)",
}


def functions(*names):
    return "".join(f'.globl "{name}"\n.type "{name}", @function\n"{name}": ret\n' for name in names)


def exported(t, obj, rules):
    """{name: version} of a library whose version script has these rules."""
    t.file("v.map", rules)
    t.ld("l.so", "-shared", obj, "--version-script=v.map")
    return dict(name.partition("@@")[::2] for name in t.versioned_names("l.so"))


def among(pairs):
    """The symbols for these names of C++, with their version."""
    return {name: version for version, cpp in pairs for name, text in {**CPP, "plain": "plain"}.items() if text in cpp}


# --- version scripts ----------------------------------------------------------

@case
def cpp_names_in_version_scripts(t):
    """extern "C++" { ... } has what the symbols are in C++, and in quotes that is all of it."""
    a = t.obj("a.s", functions(*CPP, "plain"))
    foo = ["ns::Foo::Foo()", "ns::Foo::bar(int)", "ns::Foo::bar(char)"]
    nest = "ns::nest(ns::Box<ns::Box<int> >)"
    for rules, names in (
            ('V1 { global: extern "C++" { ns::Foo::*; "two(int, double)"; }; local: *; };', [("V1", foo + ["two(int, double)"])]),
            ('V1 { global: extern "C++" { "ns::Foo::bar(int)" }; local: *; };', [("V1", ["ns::Foo::bar(int)"])]),
            ('V1 { global: extern "C++" { ns::Foo::?ar*; ns::[v]ar; plain; }; local: extern "C++" { *; }; };',
             [("V1", ["ns::Foo::bar(int)", "ns::Foo::bar(char)", "ns::var", "plain"])]),
            # Without extern "C++" it's about the symbols themselves, and with it never.
            ("V1 { global: ns::*; _ZN2ns3varE; local: *; };", [("V1", ["ns::var"])]),
            ('V1 { global: extern "C++" { _ZN2ns3varE; ns::Foo::Foo*; }; local: *; };', [("V1", ["ns::Foo::Foo()"])]),
            ('V1 { global: extern "C++" { ns::*; }; local: *; }; V2 { global: extern "C++" { ns::Foo::*; }; plain; } V1;',
             [("V1", ["ns::var", nest]), ("V2", foo + ["plain"])]),
            ('{ global: extern "C++" { ns::*; }; local: extern "C++" { "ns::var"; "ns::Foo::Foo()"; }; *; };',
             [("", foo[1:] + [nest])])):
        if t.linker == "lld" and "_ZN2ns3varE; ns" in rules:
            continue  # there it's an error that this name isn't defined
        expect(exported(t, a, rules), among(names), rules)
    # At the end of template arguments, c++filt has `> >`, and ld.lld only `>>`.
    for name in (nest, nest.replace("> >", ">>")):
        if t.linker != {nest: "lld"}.get(name, "bfd"):
            rules = f'V1 {{ global: extern "C++" {{ "{name}"; }}; local: *; }};'
            expect(exported(t, a, rules), among([("V1", [nest])]), rules)


@case(differs={"lld": "takes no block in another one"})
def blocks_for_other_languages(t):
    """extern blocks may stand in one another, only the last name may lack its `;`, and other languages are refused."""
    a = t.obj("a.s", functions("_ZN2ns3varE", "_Z3twoid", "plain", "other"))
    rules = 'V1 { global: extern "C" { plain; extern "C++" { ns::*; extern "C" { _Z* } }; }; other; local: *; };'
    expect(set(exported(t, a, rules)), {"_ZN2ns3varE", "_Z3twoid", "plain", "other"}, "exports")
    for wrong in ('V1 { global: extern "C++" { ns::*; } };', 'V1 { global: extern "C" { global: plain; }; };',
                  'V1 { global: extern "C++" { ns::*; };', 'V1 { global: extern "Java" { x; }; };'):
        if t.linker == "bfd" and "Java" in wrong:
            continue  # it takes any word there
        t.file("v.map", wrong)
        t.refused(t.ld_try("-o", "l.so", "-shared", a, "--version-script=v.map"), "NPKLD-SCR-011", "v.map")


@case
def cpp_names_in_other_lists(t):
    """Dynamic lists and VERSION { ... } in a linker script have the same blocks."""
    a = t.obj("a.s", functions(*CPP, "plain", "_start"))
    t.file("list", '{ extern "C++" { "ns::Foo::bar(int)"; two*; }; plain; };')
    options = ["--dynamic-list=list"] if t.linker == "bfd" else ["--dynamic-list=list", "--export-dynamic-symbol-list=list"]
    for option in options:
        names = t.elf(t.ld("p", "-pie", a, option)).dynsym_names()
        expect(set(names) - {""}, {"_ZN2ns3Foo3barEi", "_Z3twoid", "plain"}, option)
    if t.linker == "lld":
        return  # it has no VERSION
    t.file("s.ld", 'VERSION { V1 { global: extern "C++" { ns::Foo::* }; local: *; }; }')
    t.ld("l.so", "-shared", a, "s.ld")
    expect(t.versioned_names("l.so"), {f"{n}@@V1" for n, text in CPP.items() if text.startswith("ns::Foo::")}, "with VERSION")


@case
def cpp_names_with_a_version(t):
    """A C++ function that .symver gave a version is hidden by the rules for its name without that."""
    a = t.obj("a.s", ".globl old, new, user\n.symver old, _ZN2ns1fEv@V1\n.symver new, _ZN2ns1fEv@@V2\nold: ret\nnew: ret\nuser: ret\n")
    for blocks, names in (('V1 { global: user; extern "C++" { ns::*; }; local: *; }; V2 { } V1;', {"_ZN2ns1fEv@V1", "_ZN2ns1fEv@@V2"}),
                          ('V1 { global: user; local: old; new; extern "C++" { "ns::f()"; }; }; V2 { } V1;', {"_ZN2ns1fEv@@V2"})):
        if t.linker == "lld" and "local: old" in blocks:
            continue  # it also hides the name that has the other version
        t.file("v.map", blocks)
        t.ld("p", "-shared", a, "--version-script=v.map")
        expect(t.versioned_names("p"), names | {"user@@V1"}, blocks)


@case
def cpp_names_can_be_checked(t):
    """--no-undefined-version: a name in extern "C++" has to be there, and a pattern may match nothing."""
    a = t.obj("a.s", functions(*CPP))
    rules = 'V1 { global: extern "C++" { "ns::Foo::bar(int)"; ns::var; ns::none*; %s }; local: *; };'
    t.file("v.map", rules % "")
    t.ld("l.so", "-shared", a, "--version-script=v.map", "--no-undefined-version")
    t.file("v.map", rules % '"ns::Foo::bar(long)";')
    r = t.ld_try("-o", "l.so", "-shared", a, "--version-script=v.map", "--no-undefined-version")
    t.refused(r, "NPKLD-SYM-011", "ns::Foo::bar(long)")


@case
def rules_that_match_the_same_name(t):
    """The first version with just the name counts, then the last pattern behind global:, behind local:, and `*`."""
    a = t.obj("a.s", functions("foo", "fob", "bar"))
    for rules, names in (
            ("V1 { global: foo; local: *; }; V2 { global: foo; } V1;", {"foo": "V1"}),
            ("V1 { global: foo; local: foo; *; };", {"foo": "V1"}),
            ("V1 { global: f*; local: *; }; V2 { global: fo*; } V1;", {"foo": "V2", "fob": "V2"}),
            ("V1 { global: foo; local: *; }; V2 { global: f*; } V1;", {"foo": "V1", "fob": "V2"}),
            ("V1 { global: f*; local: fo?; *; };", {"foo": "V1", "fob": "V1"}),
            ("V1 { global: f*; local: fob; *; };", {"foo": "V1"}),
            ("V1 { local: f*; }; V2 { global: fo?; bar; } V1;", {"foo": "V2", "fob": "V2", "bar": "V2"}),
            ("V1 { global: *; local: f*; };", {"bar": "V1"}),
            ("V1 { global: *; local: *; };", {"foo": "V1", "fob": "V1", "bar": "V1"}),
            ("V1 { global: bar; }; V2 { global: *; } V1;", {"foo": "V2", "fob": "V2", "bar": "V1"}),
            ("V1 { global: fo?; bar; }; V2 { local: f*; } V1;", {"foo": "V1", "fob": "V1", "bar": "V1"})):
        if t.linker == "lld" and "V2 { local: f*;" in rules:
            continue  # the pattern behind local: wins, because it comes later
        expect(exported(t, a, rules), names, rules)


@case(differs={"bfd": "says nothing, or refuses the script"})
def name_twice_in_a_version_script(t):
    """If two rules with just one name contradict one another, there is a warning. The first version counts."""
    a = t.obj("a.s", functions("foo", "_Z3twoid"))
    for rules, both in (("V1 { global: foo; }; V2 { global: foo; } V1;", "foo in V1 and V2"),
                        ("V1 { global: foo; local: foo; };", "foo in V1 behind global: and local:"),
                        ("V1 { local: foo; }; V2 { global: foo; } V1;", "foo in V1 and V2"),
                        ('V1 { global: extern "C++" { "two(int, double)"; }; }; V2 { global: _Z3twoid; } V1;',
                         "two(int, double) in V1 and V2")):
        t.file("v.map", rules)
        r = t.ld_try("-o", "l.so", "-shared", a, "--version-script=v.map")
        expect(r.rc, 0, "exit code")
        expect_in(f"NPKLD-SCR-022 [Warning] a version script has a name twice, and only one of them counts: {both}"
                  if t.npkld else "attempt to reassign symbol", r.err, rules)
    for rules in ("V1 { global: foo; foo; local: *; };", "V1 { global: foo; }; V2 { global: fo*; } V1;"):
        t.file("v.map", rules)
        expect(t.ld_try("-o", "l.so", "-shared", a, "--version-script=v.map").err, "", rules)


@case
def odd_characters_in_patterns(t):
    """A backslash takes the meaning from what follows, and a `]` that comes first in brackets is one of the characters."""
    a = t.obj("a.s", functions("f*", "foo", "b[1]", "b1", "x]", "x-", "xa", "xb"))
    for pattern, names in ((r"f\*", ["f*"]), ("f*", ["f*", "foo"]), (r"b\[1]", ["b[1]"]), ("b[1]", ["b1"]), ("x[]a]", ["x]", "xa"]),
                           ("x[a-]", ["x-", "xa"]), ("x[!]-]", ["xa", "xb"]), ("x[^a-b]", ["x]", "x-"]), ("[a-b][0-9]", ["b1"])):
        if t.linker != "lld" or pattern != "x[!]-]":  # which takes nothing there
            expect(set(exported(t, a, f"V1 {{ global: {pattern}; local: *; }};")), set(names), pattern)


# --- how names of C++ are shown -----------------------------------------------

@case
def messages_show_names_of_cpp(t):
    """Messages have what a symbol is in C++, unless --no-demangle, and the report has the symbol."""
    a = t.obj("a.cpp", "namespace ns { struct Foo { void gone(int) const; }; } int main() { ns::Foo().gone(1); }")
    t.obj("b.cpp", "int main() { } namespace ns { int twice; }")
    t.obj("c.cpp", "namespace ns { int twice; }")
    symbol, name = "_ZNK2ns3Foo4goneEi", "ns::Foo::gone(int) const"
    ways = [([], name), (["--no-demangle"], symbol), (["--no-demangle", "--demangle"], name)]
    if t.linker != "lld":
        ways += [(["--demangle=none"], symbol), (["--no-demangle", "--demangle=gnu-v3"], name), (["--demangle=auto"], name)]
    for options, shown in ways:
        r = t.refused(t.ld_try("-o", "p", "-e", "main", a, *options), "NPKLD-SYM-002")
        expect_in(shown, r.err, f"message with {options}")
        expect_not_in(symbol if shown == name else name, r.err, f"message with {options}")
    t.refused(t.ld_try("-o", "p", "-e", "main", "b.o", "c.o"), "NPKLD-SYM-001", "ns::twice")
    if t.npkld:
        t.refused(t.ld_try("-o", "p", a, "--demangle=pascal"), "NPKLD-CLI-002", "--demangle=pascal")
        report = json.loads(t.ld_try("-o", "p", "-e", "main", a, "--json-diag").err)
        entry, = [d for d in report["diagnostics"] if d["code"] == "NPKLD-SYM-002" and symbol in d["message"]]
        expect(entry["place"]["symbol"], symbol, "symbol in the report")


@case
def messages_name_a_symbol_once(t):
    """The place in a message has a symbol only if it's another one than the message is about."""
    a = t.obj("a.s", ".globl _start\n_start: call lost\n.data\n.quad lost\n")
    r = t.refused(t.ld_try("-o", "p", a), "NPKLD-SYM-002", "lost")
    if t.npkld:
        expect(r.err, "npkld: NPKLD-SYM-002 [Error] a.o:.text+0x1 in _start: undefined symbol: lost\n"
                      "  note: also referenced here: a.o:.data+0x0\n", "message")
        b = t.obj("b.s", ".globl _start\n_start: ret\n")
        r = t.refused(t.ld_try("-o", "p", b, "--defsym=name=lost"), "NPKLD-SYM-002", "lost")
        expect(r.err, "npkld: NPKLD-SYM-002 [Error] 'name': undefined symbol: lost (named by --defsym)\n", "message")


@case
def messages_show_names_of_rust(t):
    """Rust makes symbols in two forms. An older one looks like C++, and a newer one begins with _R."""
    old, new = "_ZN4core3fmt5write17h02d433f1aa751ac7E", "_RINvMs0_Cs1234_7mycrateNtB6_4Tree4sizeAhj3_E"
    a = t.obj("a.s", f".globl _start\n_start: call {old}\ncall {new}\n")
    for options, shown in ([], ["core::fmt::write", "<mycrate::Tree>::size::<[u8; 3]>"]), (["--no-demangle"], [old, new]):
        r = t.refused(t.ld_try("-o", "p", a, *options), "NPKLD-SYM-002")
        for name in shown:
            expect_in(name, r.err, f"message with {options}")
    # A version script can name them too.
    b = t.obj("b.s", functions(old, new, "_start"))
    t.file("p.ver", 'V { global: extern "C++" { core::fmt::*; "<mycrate::Tree>::size::<[u8; 3]>"; }; local: *; };')
    elf = t.elf(t.ld("p.so", "-shared", "--version-script=p.ver", b))
    expect(sorted(name for name in elf.dynsym_names() if name not in ("", "V")), [new, old], "names that are exported")


@case
def map_shows_names_of_cpp(t):
    """The map has what the symbols are in C++, and the names of sections as they are."""
    a = t.obj("a.s", '.section .text._ZN2ns3Foo3barEi,"ax",@progbits\n' + functions("_ZN2ns3Foo3barEi", "_RNvC1a1f", "_start"))
    t.ld("p", a, "-Map=p.map")
    lines = (t.dir / "p.map").read_text().splitlines()
    expect(sum(line.endswith(" a::f") for line in lines), 1, "lines with a function of Rust in the map")
    for options, there, not_there in (([], "ns::Foo::bar(int)", None), (["--no-demangle"], "_ZN2ns3Foo3barEi", "ns::Foo::bar(int)")):
        t.ld("p", a, "-Map=p.map", *options)
        text = (t.dir / "p.map").read_text()
        lines = [line for line in text.splitlines() if line.endswith(there) and ".text._ZN" not in line]
        expect(len(lines), 1, f"lines with {there} in the map")
        expect_in(".text._ZN2ns3Foo3barEi", text, "map")
        if not_there:
            expect_not_in(not_there, text, "map")


# --- where a place is ---------------------------------------------------------

LINES = {
    "inc/deep.h": "int lost(int);\nstatic inline int deep(int x)\n{\n    return lost(x) * 2;\n}\n",
    "src/main.c": """#include "deep.h"
int gone(int);
static int helper(int x)
{
    return gone(x)
        + 1;
}
int main(void)
{
    int n = helper(3);
    return deep(n) + gone(2);
}
""",
}


@case
def messages_name_function_and_line(t):
    """A message says in which function a reference stands, and on which line, for DWARF 2 to 5 of GCC and Clang."""
    for name, text in LINES.items():
        t.file(name, text)
    compilers = {"gcc": ["", "-gdwarf-5", "-gdwarf-4", "-gdwarf-2", "-g -gdwarf64", "-g -ffunction-sections", "-g -gz=zlib", "-g -gz=zstd"],
                 os.path.join(LLVM_BIN, "clang"): ["-gdwarf-5", "-gdwarf-4", "-gdwarf-2", "-gdwarf-5 -gdwarf64"]}
    for cc, ways in compilers.items():
        for way in ways:
            if t.linker == "bfd" and "64" in way:
                continue  # it can't read these tables
            t.must([cc, "-c", "-Iinc", *way.split(), "src/main.c", "-o", "a.o"])
            if way == "-gdwarf-4":
                t.ld("joined.o", "-r", "a.o")
                t.must(["mv", "joined.o", "a.o"])
            r = t.refused(t.ld_try("-o", "p", "-e", "main", "a.o"), "NPKLD-SYM-002")
            places = [("helper", "src/main.c:5"), ("main", "src/main.c:11"), ("deep", "inc/deep.h:4")]
            for function, line in places:
                expect_in(function, r.err, f"message with {cc} {way}")
                if way:
                    expect_in(line, r.err, f"message with {cc} {way}")
                if t.npkld:
                    expect_in(f" in {function} ({line}): " if way and function == "deep" else
                              f" in {function} ({line})" if way else f" in {function}", r.err, f"message with {cc} {way}")


DATA = """
extern int lost1, lost2, lost3, lost4, lost5, lost6, lost7;
struct Box {
  static int *held;
  template <class T> static int *each;
};
int *Box::held = &lost1;
template <class T>
int *Box::each = &lost2;
template int *Box::each<int>;
namespace deep {
  inline int *shared = &lost3;
}
__attribute__((tls_model("local-exec"))) thread_local int *own = &lost4;
static int *const fixed[] = {
   0, &lost5, &lost7 };
extern "C" int _start(int n) {
  static int *kept[2] = { nullptr, &lost6 };
  return *kept[n] + *deep::shared + *own + *fixed[n];
}
"""


@case(differs={"lld": "names no line for what isn't at the start of an object", "bfd": "names no line for what isn't at the start of an object"})
def messages_name_lines_of_data(t):
    """For a reference in data, a message says on which line the variable is declared. That's in .debug_info of DWARF 2 to 5."""
    t.file("a.cpp", DATA)
    compilers = {"g++": ["-g", "-gdwarf-4", "-gdwarf-3 -gstrict-dwarf", "-gdwarf-2", "-g -gdwarf64", "-g -fdata-sections -fPIC", "-gz=zstd -g"],
                 os.path.join(LLVM_BIN, "clang++"): ["-gdwarf-5", "-gdwarf-4", "-gdwarf-2", "-gdwarf-5 -gdwarf64 -fPIC"]}
    for cc, ways in compilers.items():
        for way in ways:
            t.must([cc, "-c", *way.split(), "a.cpp", "-o", "a.o"])
            if way == "-gdwarf-4":
                t.ld("joined.o", "-r", "a.o")
                t.must(["mv", "joined.o", "a.o"])
            r = t.refused(t.ld_try("-o", "p", "a.o"), "NPKLD-SYM-002")
            # GCC names the definition, and Clang the declaration in the class.
            lines = (7, 9, 12, 14, 15, 18, 15) if cc == "g++" else (4, 5, 12, 14, 15, 18, 15)
            names = ("Box::held", "Box::each<int>", "deep::shared", "own", "fixed", "_start::kept", "fixed")
            for number, (name, line) in enumerate(zip(names, lines), 1):
                if t.npkld:
                    expect_in(f" in {name} (a.cpp:{line}): undefined symbol: lost{number}\n", r.err, f"message with {cc} {way}")
                else:
                    expect_in(f"a.cpp:{line}", r.err, f"message with {cc} {way}")
    # A number that is the same for all variables stands only once, and a unit can be part of another.
    t.file("b.cpp", "extern int lost1, lost2;\n\nint *a = &lost1; int *b = &lost2;\n")
    t.must(["g++", "-S", "-gdwarf-5", "-dA", "b.cpp"])
    text = (t.dir / "b.s").read_text()
    expect_in("DW_FORM_implicit_const", text, "the assembly")
    t.file("part.s", re.sub(r"0x1(\s*# DW_UT_compile)", r"0x3\1", text))
    for source in "b.s", "part.s":
        t.must(["g++", "-c", source, "-o", "b.o"])
        expect_in("b.cpp:3", t.refused(t.ld_try("-o", "p", "b.o"), "NPKLD-SYM-002").err, f"message with {source}")
    # Nothing is made up if the debug information is somewhere else.
    t.must(["g++", "-c", "-g", "-gsplit-dwarf", "a.cpp", "-o", "a.o"])
    r = t.refused(t.ld_try("-o", "p", "a.o"), "NPKLD-SYM-002")
    if t.npkld:
        expect_in(" in Box::held: undefined symbol: lost1", r.err, "message without a line")


@case
def messages_name_lines_of_definitions(t):
    """For a function that is defined twice, both definitions are named with their lines."""
    a = t.obj("a.cpp", "namespace ns { int f(int); }\n\nint ns::f(int)\n{\n  return 1;\n}\nint main() { }\n", "-g")
    b = t.obj("b.cpp", "namespace ns { int f(int); }\nint ns::f(int)\n{\n  return 2;\n}\n", "-g")
    r = t.refused(t.ld_try("-o", "p", "-e", "main", a, b), "NPKLD-SYM-001", "ns::f(int)")
    for line in ("a.cpp:4", "b.cpp:3"):
        expect_in(line, r.err, "message")
    if t.npkld:
        expect(r.err, "npkld: NPKLD-SYM-001 [Error] b.o:.text+0x0 (b.cpp:3): duplicate symbol definition: ns::f(int)\n"
                      "  note: previous definition: a.o:.text+0x0 (a.cpp:4)\n", "message")


@case
def labels_and_objects_have_places(t):
    """What follows a label without a size belongs to it, and what stands behind a function with one to nothing."""
    a = t.obj("a.s", """.globl _start
        .text
        nop
        _start: call lost1
        inner: call lost2
        .type sized, @function
        sized: call lost3
        retry: call lost4
        .size sized, . - sized
        call lost5
        after: call lost6
        .data
        .quad lost7
        .type thing, @object
        .size thing, 8
        thing: .quad lost8
        .quad lost9""")
    r = t.refused(t.ld_try("-o", "p", a), "NPKLD-SYM-002")
    if t.npkld:
        places = dict(line.partition("[Error] ")[2].partition(": undefined symbol: ")[::2] for line in r.err.splitlines())
        expect(places, {"a.o:.text+0x2 in _start": "lost1", "a.o:.text+0x7 in inner": "lost2", "a.o:.text+0xc in sized": "lost3",
                        "a.o:.text+0x11 in sized": "lost4", "a.o:.text+0x16": "lost5", "a.o:.text+0x1b in after": "lost6",
                        "a.o:.data+0x0": "lost7", "a.o:.data+0x8 in thing": "lost8", "a.o:.data+0x10": "lost9"}, "places")


@case
def reports_have_functions_and_lines(t):
    """The JSON report has the function as `inside`, and the line with its file. A place can have a symbol as well."""
    a = t.obj("a.cpp", "extern __thread int x;\nnamespace ns { int f() {\n  return x; } }\nint gone();\nint g() { return gone(); }\n",
              "-g", "-ftls-model=local-exec")
    t.obj("x.c", "__thread int x = 1;")
    options = ["-shared", "-z", "defs", a, "x.o"]
    r = t.refused(t.ld_try("-o", "l.so", *options), "NPKLD-TLS-003")
    if not t.npkld:
        return
    expect_in(" 'x' in ns::f() (a.cpp:3): a shared library cannot use the local-exec TLS model", r.err, "message")
    report = json.loads(t.ld_try("-o", "l.so", *options, "--json-diag").err)
    places = {d["code"]: d["place"] for d in report["diagnostics"]}
    for code, symbol, inside, line in (("NPKLD-TLS-003", "x", "_ZN2ns1fEv", 3), ("NPKLD-SYM-002", "_Z4gonev", "_Z1gv", 5)):
        place = {key: places[code].get(key) for key in ("symbol", "inside", "source", "line")}
        expect(place, {"symbol": symbol, "inside": inside, "source": "a.cpp", "line": line}, code)
