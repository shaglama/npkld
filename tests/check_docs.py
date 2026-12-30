#!/usr/bin/env python3
"""The documents name what there is (gate `docs`).

    python3 tests/check_docs.py

- The README's GCC and Clang examples both invoke npkld and run the resulting executable.
- docs/OPTIONS.md describes the options that the parser in src/driver/ knows, and no others. npkld
  takes each of them in every form in which it may be written. What is described as the
  default or as without effect doesn't change the output, and what is described as refused is.
  It has the names that src/resolve/synth_syms.npk defines, which programs can refer to.
- docs/DIAGNOSTICS.md has the codes, severities and texts of the catalog, and npkld prints
  the messages that it shows.
- docs/LINKER-SCRIPTS.md has every word that the parser of scripts knows. Its examples work,
  and what it calls unsupported is refused.
- docs/TESTING.md names the gates, docs/ARCHITECTURE.md the source files.
- In all Markdown files, links lead somewhere, and paths and codes exist.
"""

import collections
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

from tool_paths import LLVM_BIN, NPKLD, ROOT

faults = []


def fault(where, what):
    faults.append(f"{where}: {what}")


def read(path):
    return (ROOT / path).read_text()


# --- Markdown -----------------------------------------------------------------

FENCE = re.compile(r"^```(\w*)\n(.*?)^```$", re.M | re.S)


def prose(text):
    """The text without its fenced blocks."""
    return FENCE.sub("", text)


def spans(text):
    """What stands in `code`."""
    return re.findall(r"`([^`\n]+)`", text)


def headings(text):
    """(level, heading) for each."""
    return [(len(m[1]), m[2]) for m in re.finditer(r"^(#+) (.*)$", prose(text), re.M)]


def section(text, name):
    """Find headings outside code blocks, keeping the original example text."""
    masked = FENCE.sub(lambda match: " " * len(match[0]), text)
    m = re.search(rf"^(#+) {re.escape(name)}$(.*?)(?=^#{{1,2}} |\Z)", masked, re.M | re.S)
    return text[m.start(2):m.end(2)] if m else ""


def rows(text):
    """(heading, cells) for the rows of all tables."""
    under = ""
    for line in prose(text).splitlines():
        if line.startswith("#"):
            under = line.lstrip("#").strip()
        elif line.startswith("|") and not re.fullmatch(r"[|: -]+", line):
            cells = re.split(r"(?<!\\)\|", line.strip()[1:-1])
            yield under, [cell.strip().replace("\\|", "|") for cell in cells]


def anchors(text):
    """The anchors that GitHub makes of the headings."""
    seen = collections.Counter()
    for _, heading in headings(text):
        plain = re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", heading).replace("`", "")
        slug = re.sub(r"[^\w\- ]", "", plain.lower()).replace(" ", "-")
        yield slug if seen[slug] == 0 else f"{slug}-{seen[slug]}"
        seen[slug] += 1


# --- links ----------------------------------------------------------------------

ASSEMBLY = {
    # A program with something in it for most options: a load from the GOT, an address for
    # the loader to fill in, unwind and debug sections, strings, a function that nobody
    # calls, and symbols of several kinds.
    "main.s": """.section .text.boot,"ax",@progbits
        .globl _start
        .type _start, @function
        _start: .cfi_startproc
        call work@PLT
        movq room@GOTPCREL(%rip), %rcx
        movl %eax, %edi
        movl $60, %eax
        syscall
        .cfi_endproc
        .size _start, . - _start
        .section .text.unused,"ax",@progbits
        .Lunused: ret
        .data
        .balign 8
        number: .quad 7, room
        .globl single
        .type single, @gnu_unique_object
        .size single, 4
        single: .long 1
        .bss
        room: .zero 100
        .section .rodata
        text: .ascii "hello"
        .section .rodata.str1.1,"aMS",@progbits,1
        .Lstring: .string "hello"
        .section .debug_str,"MS",@progbits,1
        .string "main.s"
        """,
    # A function that comes from an archive or from a shared library.
    "work.s": """.text
        .globl work
        .type work, @function
        work: leaq table(%rip), %rax
        movl 4(%rax), %eax
        ret
        .size work, . - work
        .section .rodata
        table: .long 1, 2, 3
        """,
    # Those of the sample messages.
    "undefined.s": """.file 1 "main.c"
        .globl main
        .type main, @function
        main: .loc 1 4
        .fill 41, 1, 0x90
        .loc 1 5
        call compress
        .size main, . - main
        """,
    "a.s": ".bss\n .globl init\n init: .zero 4\n",
    "b.s": ".bss\n .globl init\n init: .zero 4\n",
}

FILES = {
    "place.ld": """SECTIONS {
            . = 0x400000 + SIZEOF_HEADERS;
            .text : { *(.text .text.*) }
            . = ALIGN(CONSTANT(MAXPAGESIZE));
            .data : { *(.data .data.*) }
        }""",
    "names.list": "{ work; _st*; };",
    "kept.list": "_start\nwork\n",
    "calls.list": "_start work 5\n",
    "first.ld": ".text : { *(.text.work) }\n",
    "files.list": "nothing.o = other.o\n",
    "versions.map": "V1 { global: work; local: *; };",
}


class Links:
    """A directory with small inputs, and npkld at work in it."""

    def __init__(self, folder):
        self.folder = pathlib.Path(folder)
        self.count = 0
        for name, text in {**ASSEMBLY, **FILES}.items():
            (self.folder / name).write_text(text)
        for name, text in ASSEMBLY.items():
            self.assemble(name[:-2] + ".o", text)
        for command in (["ar", "rcs", "libwork.a", "work.o"], [NPKLD, "-shared", "work.o", "-o", "libshared.so"],
                        [NPKLD, "main.o", "work.o", "-o", "host"]):
            subprocess.run(command, cwd=folder, check=True)
        self.inputs = {"static": ["main.o", "libwork.a"], "dynamic": ["main.o", "libshared.so"],
                       "library": ["-shared", "main.o", "libwork.a"]}
        # What a link without further options gives.
        self.plain = {}
        for kind in self.inputs:
            result = self.link(kind, [])
            assert result.returncode == 0 and not result.stderr, result.stderr
            self.plain[kind] = (self.folder / "out").read_bytes()

    def assemble(self, name, text):
        """The object says all that npkld may ask about, so that no option gives a warning."""
        text += '\n.section .note.GNU-stack,"",@progbits\n.section .note.gnu.property,"a",@note\n.balign 8\n'
        text += '.long 4, 16, 5\n.asciz "GNU"\n.long 0xc0000002, 4, 15, 0\n'
        subprocess.run([os.path.join(LLVM_BIN, "clang"), "-c", "-Wa,-L", "-x", "assembler", "-", "-o", name], cwd=self.folder,
                       input=text, text=True, check=True)

    def run(self, *arguments):
        self.count += 1
        return subprocess.run([NPKLD, *arguments], cwd=self.folder, capture_output=True, text=True)

    def link(self, kind, options, before=()):
        return self.run(*before, "-L", ".", *self.inputs[kind], "-o", "out", *options)


# --- options ----------------------------------------------------------------------

BRANCH = re.compile(r"if \((.*?)\) \{\s*(.*?)\}", re.S)


def words(code, argument):
    """The names with which a piece of the parser compares `argument`."""
    found = set(re.findall(rf'str_eq\({argument}, "([^"]*)"\)', code))
    for several in re.findall(rf'one_of\("([^"]*)", {argument}\)', code):
        found.update(several.split())
    return found


def options_in_code():
    """What the parser knows: all options, those without effect, the refused ones, and the
    values that it knows by name. Keywords of -z are written `-z NAME`."""
    source = "".join(read(f"src/driver/{name}.npk") for name in ("cli", "option_values", "z_keywords"))
    bodies = dict(re.findall(r"^(?:pub )?func:(\w+) = [^\n]*\{\n(.*?)^\};", source, re.M | re.S))
    known = {name for body in ("takes_value", "is_ignored_flag", "is_ignored_value", "is_unsupported", "apply_value",
                               "apply_input_state", "apply_flag", "apply_optional")
             for name in words(bodies[body], "name")}
    silent = words(bodies["is_ignored_flag"], "name") | words(bodies["is_ignored_value"], "name")
    refused = words(bodies["is_unsupported"], "name")
    for condition, action in BRANCH.findall(bodies["apply_optional"] + bodies["apply_value"]):
        if action.strip() == "pass Applied.Yes;" and "one_of" in condition:
            silent |= words(condition, "name")
        elif 'if (raw str_eq(v, "none")) { pass Applied.Yes;' in action: # refused with any other value
            silent |= words(condition, "name")
            refused |= words(condition, "name")
    closed = words(bodies["is_unsupported_z"], "a")
    known |= {f"-z {word}" for word in words(bodies["apply_z"], "a") | words(bodies["apply_z"], "key") | closed}
    refused |= {f"-z {word}" for word in closed}
    for condition, action in BRANCH.findall(bodies["apply_z"]):
        found = {f"-z {word}" for word in words(condition, "a")}
        if action.strip() == "pass Applied.Yes;":
            silent |= found
    return known - {"z"}, silent, refused, words(source, "v")


Option = collections.namedtuple("Option", "span name sep value optional under text")


def options_in_page(page):
    """The options of docs/OPTIONS.md, as (span, name, what separates the value, its
    placeholder, whether it may be left out, heading, description)."""
    for under, cells in rows(page):
        for span in spans(cells[0]):
            m = re.fullmatch(r"(-z |--?)([^=\[ ]+)(?:(\[?)([= ])([^\]]+)\]?)?", span)
            if m:
                name = m[1] + m[2] if m[1] == "-z " else m[2]
                yield Option(span, name, m[4], m[5], bool(m[3]), under, cells[1])


def spellings(option, value):
    """Every way to write an option, by the rules under "How options are written"."""
    name = option.name
    if name.startswith("-z "):
        word = name[3:] + (f"={value}" if option.value else "")
        return [["-z", word], ["-z" + word]]
    dashes = ["--"] if name.startswith("o") and len(name) > 1 else ["-", "--"]
    ways = []
    if not option.value or option.optional:
        ways += [[dash + name] for dash in dashes]
    if option.value and len(name) == 1:
        ways += [["-" + name, value], ["--" + name, value]] + ([["-" + name + value]] if name != "f" else [])
    elif option.value:
        ways += [[f"{dash}{name}={value}"] for dash in dashes]
        if not option.optional:
            ways += [[dash + name, value] for dash in dashes]
    return ways


# A value for each option that takes one: by its name, or by what the page calls the value.
VALUES = {
    "o": "out", "output": "out", "oformat": "elf64-x86-64", "m": "elf_x86_64",
    "I": "/lib/loader", "dynamic-linker": "/lib/loader",
    "l": "work", "library": "work",
    "T": "place.ld", "script": "place.ld", "dT": "place.ld", "default-script": "place.ld", "just-symbols": "host", "defsym": "zero=0", "section-start": ".text=0x500000",
    "version-script": "versions.map", "dynamic-list": "names.list", "export-dynamic-symbol-list": "names.list",
    "retain-symbols-file": "kept.list",
    "exclude-libs": "ALL", "unresolved-symbols": "report-all", "orphan-handling": "place",
    "hash-style": "both", "pack-dyn-relocs": "relr", "build-id": "0x1234", "package-metadata": '{"type":"none"}',
    "Map": "out.map", "json-diag": "out.json", "dependency-file": "out.d", "compress-debug-sections": "zstd", "-z cet-report": "error",
    "-z start-stop-visibility": "hidden",
    "-z lam-report": "error", "-z lam-u48-report": "error", "-z lam-u57-report": "error", "-z call-nop": "suffix-nop",
    "demangle": "gnu-v3", "sort-section": "name", "a": "default", "rsp-quoting": "posix",
    "remap-inputs": "nothing.o=other.o", "remap-inputs-file": "files.list", "why-extract": "why.txt",
    "print-archive-stats": "stats.txt", "undefined-glob": "wor?", "N": "3",
    "icf": "all", "symbol-ordering-file": "kept.list", "call-graph-ordering-file": "calls.list", "call-graph-profile-sort": "none",
    "print-symbol-order": "order.list", "section-ordering-file": "first.ld", "shuffle-sections": "*=7",
    "compress-sections": ".comm*=zlib", "reproduce": "case.tar", "-z isa-level-report": "all",
    "FORMAT": "default", "LEVEL": "2", "SYMBOL": "_start", "ADDRESS": "0x500000", "SIZE": "0x10000", "PATTERN": "_st*", "DIR": ".", "NAME": "libx.so.1",
}
# What has to stand in front of an option, or behind it.
PARTNERS = {"pop-state": ("--push-state", None), "start-group": (None, "--end-group"), "(": (None, "-)"),
            "end-group": ("--start-group", None), ")": ("-(", None),
            "start-lib": (None, "--end-lib"), "end-lib": ("--start-lib", None),
            **{name: ("-shared", None) for name in ("F", "filter", "f", "auxiliary", "no-define-common")}}
# With these, a shared library is an error.
ONLY_STATIC = {"r", "i", "relocatable", "Ur"}

NO_EFFECT, REFUSED = "Accepted without effect", "Refused"


def check_options(links):
    page = read("docs/OPTIONS.md")
    options = list(options_in_page(page))
    known, silent, refused, values = options_in_code()
    where = "docs/OPTIONS.md"

    for under, code in ((None, known), (NO_EFFECT, silent), (REFUSED, refused)):
        described = {option.name for option in options if under in (None, option.under)}
        place = f" under \"{under}\"" if under else ""
        for name in sorted(code - described):
            fault(where, f"{name} isn't described{place}")
        for name in sorted(described - code):
            fault(where, f"{name} is described{place}, but the parser doesn't treat it so")
    for name, times in collections.Counter(option.name for option in options).items():
        if times > 1:
            fault(where, f"{name} is described {times} times")
    in_page = " ".join(spans(page))
    for value in sorted(values):
        if not re.search(rf"(?:^|[ =]){re.escape(value)}(?= |$)", in_page):
            fault(where, f"the value {value} isn't described")

    for option in options:
        if option.under == REFUSED:
            continue
        value = option.value and VALUES.get(option.name, VALUES.get(option.value, option.value))
        same = option.under == NO_EFFECT or re.search(r"(?:^The|This is the) default[.:]", option.text)
        first, last = PARTNERS.get(option.name, (None, None))
        before = [first] if first else []
        for number, words_ in enumerate(spellings(option, value)):
            both = number == 0 and option.name not in ONLY_STATIC
            for kind in links.inputs if same else ["static", "dynamic"] if both else ["static"]:
                result = links.link(kind, words_ + ([last] if last else []), before)
                messages = result.stderr
                if option.name == "json-diag" and messages.startswith("{") and not json.loads(messages)["diagnostics"]:
                    messages = ""
                shown = f"{' '.join(words_)} ({kind})"
                if result.returncode or messages:
                    fault(where, f"{shown} gives exit code {result.returncode}: {messages.strip()[:300]}")
                elif same and (links.folder / "out").read_bytes() != links.plain[kind]:
                    fault(where, f"{shown} changes the output, but shouldn't")
        # Values that the description names.
        if option.value in ("HOW", "STYLE", "KIND", "FORMAT", "EMULATION"):
            for value in spans(option.text):
                if re.fullmatch(r"[a-z][a-z0-9_-]*", value):
                    result = links.link("static", spellings(option, value)[-1])
                    if result.returncode or result.stderr:
                        fault(where, f"{option.span} doesn't take {value}: {result.stderr.strip()[:300]}")

    for span in [option.span for option in options if option.under == REFUSED] + \
                [span for span in spans(section(page, REFUSED).split("\n\n")[-1]) if span.startswith("-")]:
        result = links.link("static", span.split(" "))
        if result.returncode != 2 or "NPKLD-CLI-003" not in result.stderr:
            fault(where, f"{span} isn't refused as described: exit code {result.returncode} {result.stderr.strip()[:300]}")

    names = {option.name for option in options}
    overview = links.run("--help").stdout
    for text in re.findall(r"(?<!\S)(-z \S+|--?[^\s=\[]+)", overview):
        if text.startswith("-z "):
            here = {f"-z {word}" for word in text[3:].split("|")}
        else: # -lNAME is the letter l and a placeholder
            here = {re.sub(r"^([A-Za-z])[A-Z]{3,}$", r"\1", text.lstrip("-"))}
        for name in here - names:
            fault("npkld --help", f"{name} isn't in {where}")
    return f"{len(names)} options"


def check_names(links):
    where = "docs/OPTIONS.md"
    described = {name for under, cells in rows(read(where)) if under == "Names that npkld defines"
                 for name in spans(cells[0])}
    for name in list(described):
        if "init_array" in name: # the page has one row for three sections
            described |= {name.replace("init_array", other) for other in ("preinit_array", "fini_array")}
    source = read("src/resolve/synth_syms.npk")
    made = set(re.findall(r'make_named\(s, "(\w+)"', source)) | set(re.findall(r'intern_str\(s, "(\w+)"\)', source))
    made |= {f"{start}NAME" for start in re.findall(r'str_starts_lit\(s, name, "(\w+)"\)', source)}
    for name in sorted(made ^ described):
        fault(where, f"the name {name} " + ("isn't described" if name in made else "is described, but npkld doesn't define it"))

    # A program that refers to all of them. One is only there with a loader.
    lines = [".globl _start", "_start: leaq _TLS_MODULE_BASE_@tlsdesc(%rip), %rax", "call *_TLS_MODULE_BASE_@tlscall(%rax)",
             '.section .tdata,"awT",@progbits', ".long 1", '.section NAME,"aw",@progbits', ".quad 1", ".weak _DYNAMIC"]
    lines += [f".quad {name}" for name in sorted(described - {"_TLS_MODULE_BASE_"})]
    links.assemble("names.o", "\n".join(lines) + "\n")
    for options, absent in (["-static"], {"_DYNAMIC"}), (["-pie"], {"__rela_iplt_start", "__rela_iplt_end"}):
        result = links.run("names.o", *options, "-Map=names.map", "-o", "names")
        if result.returncode or result.stderr:
            fault(where, f"npkld doesn't define all names with {options}: {result.stderr.strip()[:500]}")
            continue
        found = set(re.findall(r" SYNTH (\S+)", (links.folder / "names.map").read_text()))
        for name in sorted(described):
            if (name in found) == (name in absent):
                fault(where, f"{name} is {'defined' if name in found else 'missing'} with {options}")
    return f"{len(described)} names"


# --- messages -----------------------------------------------------------------------

def catalog():
    """code -> (severity, text), from the source."""
    source = read("src/contracts/diag_catalog.npk")
    severity_of, text_of = (re.search(rf"^pub func:{name} = .*?^\}};", source, re.M | re.S)[0]
                            for name in ("diag_severity", "diag_text"))
    severities = {}
    for condition, action in BRANCH.findall(severity_of):
        for name in re.findall(r"code == (\w+)", condition):
            severities.setdefault(name, re.search(r"DiagSeverity\.(\w+)", action)[1])
    texts = {name: text.replace('\\"', '"') for name, text in
             re.findall(r'if \(code == (\w+)\)\s*\{ pass "((?:[^"\\]|\\.)*)"; \}', text_of)}
    return {f"NPKLD-{subsystem}-{int(number):03}": (severities.get(name, "Error"), texts.get(name, "?"))
            for name, subsystem, number in
            re.findall(r"^pub fixed int64:(\w+)\s*= ([A-Z]{3}) \+ (\d+)i64;", source, re.M)}


def check_messages(links, codes):
    where = "docs/DIAGNOSTICS.md"
    page = read(where)
    described = {}
    for _, cells in rows(page):
        code = cells[0].strip("`")
        if code.startswith("NPKLD-"):
            if code in described:
                fault(where, f"{code} is described twice")
            described[code] = tuple(cells[1:3])
    for code in sorted(codes.keys() - described.keys()):
        fault(where, f"{code} isn't described")
    for code, texts in described.items():
        if codes.get(code) != texts:
            fault(where, f"{code} is {texts} here and {codes.get(code)} in the catalog")

    shown = FENCE.search(section(page, "What a message looks like"))[2].splitlines()
    (links.folder / "main.o").rename(links.folder / "kept.o")
    (links.folder / "undefined.o").rename(links.folder / "main.o")
    printed = links.run("main.o").stderr + links.run("a.o", "b.o").stderr
    for line in shown:
        if line not in printed.splitlines():
            fault(where, f"npkld doesn't print the sample {line!r}, but:\n{printed}")
    report = json.loads(FENCE.search(section(page, "The JSON report"))[2])
    printed = links.run("main.o", "libshared.so", "-o", "prog", "--json-diag").stderr
    if report != json.loads(printed):
        fault(where, f"the sample report isn't what npkld writes: {printed}")
    (links.folder / "kept.o").rename(links.folder / "main.o")
    return f"{len(codes)} messages"


# --- linker scripts --------------------------------------------------------------------

# A statement with each word that is refused, and whether it stands in a section.
UNSUPPORTED = {
    "ASCII": 'SECTIONS { .a : { ASCII (8) "text" } }', "SPECIAL": "SECTIONS { .a : SPECIAL { *(.a) } }",
}


def check_scripts(links):
    where = "docs/LINKER-SCRIPTS.md"
    page = read(where)
    source = read("src/input/layout_script.npk") + read("src/input/linker_script.npk")
    known = set(re.findall(r'"([A-Z][A-Z_]+)"', source))
    for word in sorted(known):
        if not re.search(rf"\b{word}\b", page):
            fault(where, f"{word} isn't described")

    examples = [text for language, text in FENCE.findall(page) if language == "ld"]
    for number, text in enumerate(examples, 1):
        (links.folder / "example.ld").write_text(text)
        for options in [], ["--oformat=binary", "--print-memory-usage"]:
            result = links.link("static", ["-T", "example.ld", *options])
            if result.returncode or result.stderr:
                fault(where, f"example {number} fails with {options}: {result.stderr.strip()[:500]}")

    refused = [word for word in spans(section(page, "Not supported").strip().split("\n")[0]) if word.isupper()]
    for word in refused:
        if word not in UNSUPPORTED:
            if not word.startswith("NPKLD-"):
                fault("tests/check_docs.py", f"UNSUPPORTED has no statement with {word}")
            continue
        (links.folder / "refused.ld").write_text(UNSUPPORTED[word])
        result = links.link("static", ["-T", "refused.ld"])
        if result.returncode != 1 or "NPKLD-SCR-003" not in result.stderr:
            fault(where, f"{word} isn't refused as described: exit code {result.returncode} {result.stderr.strip()[:300]}")
    for word in sorted(UNSUPPORTED.keys() - set(refused)):
        fault(where, f"{word} is refused, which isn't described")
    return f"{len(known)} words of scripts, {len(examples)} examples"


def check_quick_start():
    """Run the C example as printed, in a clean directory with just the linker."""
    where = "README.md"
    page = section(read(where), "Link a C program")
    blocks = [body for language, body in FENCE.findall(page) if language == "bash"]
    if len(blocks) != 1:
        fault(where, "expected a single GCC and Clang example under 'Link a C program'")
        return ""
    version = subprocess.check_output([NPKLD, "--version"], text=True).strip()
    with tempfile.TemporaryDirectory() as folder:
        build = pathlib.Path(folder) / "build"
        build.mkdir()
        (build / "npkld").symlink_to(NPKLD)
        result = subprocess.run(["bash", "-eu", "-c", blocks[0]], cwd=folder,
                                env=dict(os.environ, LLVM_BIN=LLVM_BIN),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = result.stdout.splitlines()
    if result.returncode or lines.count(version) != 2 or lines.count("Hello from npkld") != 2:
        fault(where, f"the GCC and Clang example failed:\n{result.stdout[-1000:]}")
    if version.split(" (")[0] not in page:
        fault(where, f"update the expected linker version to {version}")
    return "GCC and Clang quick start"


# --- gates, source files, links ------------------------------------------------------------

def check_lists():
    listed = subprocess.run([ROOT / "scripts/verify_all.sh", "--list"], capture_output=True, text=True, check=True)
    gates = {line.split()[0] for line in listed.stdout.splitlines()}
    described = {name for under, cells in rows(read("docs/TESTING.md")) if under == "The gates" for name in spans(cells[0])}
    for name in sorted(gates ^ described):
        fault("docs/TESTING.md", f"the gate {name} is " + ("missing" if name in gates else "described, but there is none"))

    where = "docs/ARCHITECTURE.md"
    page = read(where)
    files = {str(path.relative_to(ROOT)) for path in (ROOT / "src").rglob("*.npk")}
    for path in sorted(files - set(spans(page))):
        fault(where, f"{path} isn't described")
    source = "\n".join(read(path) for path in sorted(files))
    names = set(re.findall(r"\w+", source))
    for span in spans(prose(page)):
        if re.fullmatch(r"[A-Za-z]\w*(\.\w+)?", span) and not set(span.split(".")) <= names:
            fault(where, f"there is no {span} in the source")

    for path in (ROOT / "docs").glob("*.md"):
        if f"(docs/{path.name})" not in read("README.md"):
            fault("README.md", f"no link to docs/{path.name}")
    return f"{len(gates)} gates, {len(files)} source files"


def check_markdown(codes):
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"],
                            cwd=ROOT, capture_output=True, text=True, check=True)
    pages = {path: read(path) for path in listed.stdout.splitlines() if (ROOT / path).exists()}
    links = 0
    for path, text in pages.items():
        plain = prose(text)
        targets = re.findall(r"\]\(([^)\s]+)\)", re.sub(r"`[^`\n]*`", "", plain))
        for target in targets:
            if re.match(r"[a-z]+:", target):
                continue # on the web
            links += 1
            name, _, anchor = target.partition("#")
            file = ((ROOT / path).parent / name).resolve() if name else ROOT / path
            if not file.exists():
                fault(path, f"the link {target} leads nowhere")
            elif anchor and anchor not in anchors(file.read_text()):
                fault(path, f"there is no heading for the link {target}")
        contents = {target[1:] for target in targets if target.startswith("#")}
        if re.search(r"^- \[[^]]*\]\(#", plain, re.M):
            second = [anchor for (level, _), anchor in zip(headings(text), anchors(text)) if level == 2]
            for anchor in second:
                if anchor not in contents:
                    fault(path, f"the heading #{anchor} isn't in the table of contents")
        for name in sorted(set(re.findall(r"(?<![\w./*<-])(?:src|tests|scripts|docs|roadmap)/[\w./*-]*[\w*/]", text))):
            if not any(ROOT.glob(name)):
                fault(path, f"there is no {name}")
        for code in sorted(set(re.findall(r"NPKLD-[A-Z]{3}-\d{3}", text)) - codes.keys()):
            fault(path, f"there is no {code}")
    return f"{links} links in {len(pages)} Markdown files"


def main():
    codes = catalog()
    with tempfile.TemporaryDirectory() as folder:
        links = Links(folder)
        done = [check_options(links), check_names(links), check_messages(links, codes), check_scripts(links)]
    done += [check_quick_start(), check_lists(), check_markdown(codes)]
    if faults:
        print("\n".join(faults))
        sys.exit(f"{len(faults)} faults in the documents")
    print(f"docs pass: {', '.join(done)}; {links.count} links tried")


if __name__ == "__main__":
    main()
