"""Where the relocations of the inputs lead in an output (doc 04 section 3, AT-32).

    python3 tests/relocations/checker.py OUTPUT MAP

The map says where the sections of the inputs went. From there every relocation is followed:
which address does its field hold now, what does the GOT slot hold that an instruction reads,
what will the loader put there, and is an instruction that the linker changed one that does the
same? It has to be what the input refers to. Strings and constants, which the linker joins, are
compared by their contents, and the records in .eh_frame one by one.

This shares no code with npkld, and works for the outputs and maps of ld.lld as well.
"""

import bisect
import collections
import functools
import pathlib
import re
import struct
import sys
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import elf_audit as elf  # noqa: E402

WORD = (1 << 64) - 1

NAMES = {getattr(elf, name): name.removeprefix("R_X86_64_") for name in dir(elf) if name.startswith("R_X86_64_")}
NAMES.update({43: "CODE_4_GOTPCRELX", 44: "CODE_4_GOTTPOFF", 45: "CODE_4_GOTPC32_TLSDESC",
              49: "CODE_6_GOTPCRELX", 50: "CODE_6_GOTTPOFF"})
SLOT_LOADS = (elf.R_X86_64_GOTPCREL, elf.R_X86_64_GOTPCRELX, elf.R_X86_64_REX_GOTPCRELX, 43, 49)
OFFSET_LOADS = (elf.R_X86_64_GOTTPOFF, 44, 50)
DESCRIPTORS = (elf.R_X86_64_GOTPC32_TLSDESC, 45)

THREAD_POINTER = bytes.fromhex("64488b042500000000")  # mov %fs:0, %rax
PADDING = re.compile(rb"(?:\x66*(?:\x90|\x2e?\x0f\x1f(?:\x00|\x40.|\x44..|\x80.{4}|\x84.{5})))*", re.DOTALL)
BINARY = ("add", "or", "adc", "sbb", "and", "sub", "xor", "cmp")


def unpacked(file, sh):
    """The contents of a section, which may be compressed."""
    raw = file.section_bytes(sh)
    if not sh["sh_flags"] & elf.SHF_COMPRESSED:
        return raw
    return zlib.decompress(raw[24:]) if raw[0] == 1 else elf.zstd.decompress(raw[24:])


@functools.lru_cache(maxsize=40000)
def read_object(path, offset, size, _changed):
    with open(path, "rb") as file:
        file.seek(offset)
        return Object(elf.ElfFile(file.read(size), path))


@functools.lru_cache(maxsize=100)
def read_members(path, _changed):
    """The places and sizes of the objects in an archive, by name."""
    data, found, names, at = pathlib.Path(path).read_bytes(), collections.defaultdict(list), b"", 8
    if data[:8] != b"!<arch>\n":
        raise ValueError(f"{path} is no archive")
    while at + 60 <= len(data):
        name, size = data[at:at + 16].rstrip(), int(data[at + 48:at + 58])
        body = at + 60
        if name == b"//":
            names = data[body:body + size]
        elif data[body:body + 4] == b"\x7fELF":
            if name[1:].isdigit():
                start = int(name[1:])
                name = names[start:names.index(b"/", start)]
            found[name.rstrip(b"/").decode()].append((body, size))
        at = body + size + (size & 1)
    return found


def open_input(name):
    """The object that a map calls `name`: a file, or archive.a(member.o). None if there isn't exactly one."""
    archive = re.fullmatch(r"(.*\.a)\((.*)\)", name)
    path = pathlib.Path(archive.group(1) if archive else name)
    if not path.is_file():
        return None
    stat = path.stat()
    if not archive:
        return read_object(str(path), 0, stat.st_size, stat.st_mtime_ns)
    places = read_members(str(path), stat.st_mtime_ns)[archive.group(2)]
    return read_object(str(path), *places[0], stat.st_mtime_ns) if len(places) == 1 else None


class Object:
    """An input."""

    def __init__(self, file):
        self.file = file
        self.sections = file.shdrs
        self.symbols = file.read_symtab(elf.SHT_SYMTAB)
        self.contents = {}
        self.tables = [sh for sh in file.shdrs if sh["sh_type"] in elf.RELOCATIONS]
        self.groups = {}  # section -> the name of its COMDAT group
        for sh in file.shdrs:
            if sh["sh_type"] == elf.SHT_GROUP:
                kind, *members = [word for word, in struct.iter_unpack("<I", file.section_bytes(sh))]
                name = self.symbols[sh["sh_info"]]["name"]
                self.groups.update(dict.fromkeys(members, name) if kind & 1 else {})
        self.checks_stack = any(sh["name"] == ".note.GNU-split-stack" for sh in file.shdrs)
        self.by_name = collections.defaultdict(list)
        for sh in file.shdrs[1:]:
            self.by_name[sh["name"]].append(sh)

    def bytes_of(self, index):
        if index not in self.contents:
            self.contents[index] = unpacked(self.file, self.sections[index])
        return self.contents[index]

    def size_of(self, sh):
        """The size, once it's unpacked."""
        if not sh["sh_flags"] & elf.SHF_COMPRESSED:
            return sh["sh_size"]
        return struct.unpack_from("<Q", self.file.data, sh["sh_offset"] + 8)[0]

    def piece(self, index, position):
        """The rest of the string or the constant at a position in a mergeable section."""
        sh, raw = self.sections[index], self.bytes_of(index)
        unit = sh["sh_entsize"] or 1
        start = position - position % unit
        if not 0 <= position < len(raw):
            return None
        end = start + unit
        if sh["sh_flags"] & elf.SHF_STRINGS:
            while raw[end - unit:end].strip(b"\0") and end < len(raw):
                end += unit
        return raw[position:end]


def read_map(text):
    """The lines of a map: address, size and what's there. An input's section has 8 blanks before it, a symbol 16."""
    # Behind an empty line npkld lists the symbols without a section.
    for line in text.partition("\n\n")[0].splitlines()[1:]:
        fields = re.match(r" *([0-9a-f]+) +[0-9a-f]+ +([0-9a-f]+) +\d+ (.*)", line)
        if not fields:
            raise ValueError(f"the map has the line {line!r}")
        yield int(fields[1], 16), int(fields[2], 16), fields[3]


Loaded = collections.namedtuple("Loaded", "type name addend at")  # `at` is where the addend is in the file


class Output:
    """What an output holds, and what the loader makes of it."""

    def __init__(self, data, map_text):
        self.file = file = elf.ElfFile(data, "the output")
        self.data = data
        self.sections = {sh["name"]: sh for sh in file.shdrs[1:]}
        self.loads = [(p["p_vaddr"], p["p_offset"], p["p_filesz"], p["p_flags"]) for p in file.phdrs
                      if p["p_type"] == elf.PT_LOAD]
        dynamic = dict(file.read_dynamic())
        self.is_program = file.e_type == 2 or any(p["p_type"] == elf.PT_INTERP for p in file.phdrs) or \
            bool(dynamic.get(elf.DT_FLAGS_1, 0) & elf.DF_1_PIE)
        keeps_its_own = self.is_program or dynamic.get(elf.DT_FLAGS, 0) & elf.DF_SYMBOLIC
        tls = next((p for p in file.phdrs if p["p_type"] == elf.PT_TLS), None)
        self.block = tls["p_vaddr"] if tls else 0
        self.pointer = elf.align_up(tls["p_vaddr"] + tls["p_memsz"], tls["p_align"] or 1) if tls else 0

        self.symbols = {}
        for sym in file.read_symtab(elf.SHT_SYMTAB):
            if sym["shndx"] and (sym["bind"] or sym["vis"] in (elf.STV_HIDDEN, elf.STV_INTERNAL)):
                if sym["bind"] or sym["name"] not in self.symbols:
                    self.symbols[sym["name"].split("@")[0]] = sym
        got = self.sections.get(".got.plt") or self.sections.get(".got")
        self.got = self.symbols["_GLOBAL_OFFSET_TABLE_"]["value"] if "_GLOBAL_OFFSET_TABLE_" in self.symbols else \
            got["sh_addr"] if got else 0
        # What the loader looks up, since it's in another module, or another one may replace it
        self.by_name = {sym["name"] for sym in file.read_symtab(elf.SHT_DYNSYM) if not sym["shndx"] or not
                        keeps_its_own and sym["vis"] == elf.STV_DEFAULT}
        self.twice = []
        self.loader = self.read_loader()
        self.places = collections.defaultdict(list)  # (file, section) -> [(address, size, output section)]
        self.copies = {}                             # (group, section, size) -> address, for what isn't loaded, or None
        self.parts = set()                           # files that others were joined from
        self.folded = {}                             # (file, section) -> the same of an equal one that is there for it
        self.moved = set()                           # names of what is defined in such sections
        self.own = []                                # what the linker made: (start, end)
        self.read_places(map_text)

    def read_loader(self):
        """What the loader fills in, by place."""
        found, dynsyms = {}, self.file.read_symtab(elf.SHT_DYNSYM)
        for sh in self.file.shdrs[1:]:
            entries = []
            if sh["sh_type"] == elf.SHT_RELA and sh["sh_flags"] & elf.SHF_ALLOC:
                for i, (place, sym, kind, addend) in enumerate(elf.relas(self.file, sh)):
                    name = dynsyms[sym]["name"] if sym else ""
                    entries.append((place, Loaded(kind, name, addend, sh["sh_offset"] + 24 * i + 16)))
            elif sh["sh_type"] == elf.SHT_RELR:
                for place in elf.packed_places(self.file.section_bytes(sh)):
                    entries.append((place, Loaded(elf.R_X86_64_RELATIVE, "", self.word(place), self.offset(place))))
            for place, entry in entries:
                if place in found:
                    self.twice.append(place)
                found[place] = entry
        return found

    def read_places(self, text):
        section = None
        for address, size, what in read_map(text):
            if not what.startswith(" "):
                section = what
            elif what[8] != " ":
                name, _, inside = what.strip().rpartition(":(")
                if not name.startswith("<internal>"):
                    self.places[name, inside[:-1]].append((address, size, section))
                elif section in self.sections and self.sections[section]["sh_flags"] & elf.SHF_ALLOC:
                    self.own.append((address, address + size))

    def read_folded(self, text):
        """What --print-icf-sections says."""
        kept = None
        for line in text.splitlines():
            name, _, inside = line.partition(" section ")[2].rpartition(":(")
            if line.startswith("selected section "):
                kept = name, inside[:-1]
            elif line.startswith("  removing identical section "):
                self.folded[name, inside[:-1]] = kept

    def offset(self, address):
        """Where the file has what will be at an address, or None."""
        for start, offset, size, _ in self.loads:
            if start <= address < start + size:
                return offset + address - start
        return None

    def read(self, address, size):
        at = self.offset(address)
        return None if at is None else bytes(self.data[at:at + size])

    def word(self, address):
        raw = self.read(address, 8)
        return int.from_bytes(raw, "little") if raw is not None and len(raw) == 8 else None

    def held(self, place):
        """What the word at an address will hold: ("at", address), ("name", name, addend), ("resolver", address),
        and for thread-locals ("offset", address), ("module", name) or ("in block", address or name)."""
        entry = self.loader.get(place)
        if entry is None:
            word = self.word(place)
            return ("nothing",) if word is None else ("at", word)
        kind, name, addend, _ = entry
        if kind == elf.R_X86_64_RELATIVE:
            return "at", addend & WORD
        if kind == elf.R_X86_64_IRELATIVE:
            return "resolver", addend & WORD
        if kind in (elf.R_X86_64_64, elf.R_X86_64_GLOB_DAT, elf.R_X86_64_JUMP_SLOT):
            return "name", name, addend
        if kind == elf.R_X86_64_TPOFF64:
            return ("name", name, addend) if name else ("offset", self.block + addend)
        if kind == elf.R_X86_64_DTPMOD64:
            return "module", name
        if kind in (elf.R_X86_64_DTPOFF64, 36):  # 36: a descriptor
            return ("name", name, addend) if name else ("in block", self.block + addend)
        return "type", kind, name, addend

    def behind_stub(self, address):
        """What the slot holds that a stub at an address jumps through, or None if there's no stub."""
        code = self.read(address, 16)
        if not code or address % 8 or not any(start <= address < end for start, end in self.own):
            return None
        jump = re.match(rb"(?:\xf3\x0f\x1e\xfa)?\xf2?\xff\x25(.{4})", code, re.DOTALL)
        return self.held(address + jump.end() + int.from_bytes(jump[1], "little", signed=True)) if jump else None


Finding = collections.namedtuple("Finding", "file section offset what")


class Checked:
    """The result: how many relocations of each type were followed, what's wrong, and which bytes decided."""

    def __init__(self):
        self.count = collections.Counter()
        self.findings = []
        self.deciding = []  # (file, section, offset, where the bytes are in the output, how many, what kind)
        self.places = set()  # where the inputs ask for an address of 8 bytes
        self.strong = set()  # names
        self.weak = collections.defaultdict(list)  # name -> [where a definition of it is]


def signed(raw):
    return int.from_bytes(raw, "little", signed=True)


def instruction(code, offset, kind):
    """The instruction in front of a field: bits for its registers and its size as the prefix REX2 has them, opcode,
    ModRM byte, and what else its prefix says."""
    if kind in (49, 50):  # EVEX, where some bits are inverted
        mark, first, second, third = code[offset - 6:offset - 2]
        bits = (~first >> 5 & 7) | (second >> 4 & 8) | (first << 1 & 0x10) | (~first << 2 & 0x40)
        rest = mark, first & 7, second & 0x7B, third
    elif kind in (43, 44, 45):  # REX2
        bits, rest = code[offset - 3], code[offset - 4]
    elif kind in (elf.R_X86_64_GOTPCREL, elf.R_X86_64_GOTPCRELX):  # none, or it may be none
        bits, rest = 0, 0
    else:  # REX
        bits, rest = code[offset - 3] & 0x0F, code[offset - 3] & 0xF0
    return bits, code[offset - 2], code[offset - 1], rest


def operation(bits, opcode, modrm, rest):
    """What such an instruction does: (name, register, 64 bits or not, the rest of the prefix), and what its field is."""
    wide = bool(bits & 8)
    register, other = (modrm >> 3 & 7) | (bits & 4) << 1 | (bits & 0x40) >> 2, (modrm & 7) | (bits & 1) << 3 | bits & 0x10
    name = field = None
    if modrm & 0xC7 == 5:  # relative to %rip
        field = "distance" if opcode == 0x8D else "slot"
        if opcode == 0xFF:
            name, register = {0x15: "call", 0x25: "jmp"}.get(modrm), None
        elif opcode & 0xC7 == 3 or opcode == 1:  # an addition can have its operands in any order
            name = BINARY[opcode >> 3]
        else:
            name = {0x8B: "mov", 0x8D: "mov", 0x85: "test"}.get(opcode)
    elif modrm >> 6 == 3:
        kind, register, field = modrm >> 3 & 7, other, "constant"
        name = BINARY[kind] if opcode == 0x81 else {(0xC7, 0): "mov", (0xF7, 0): "test"}.get((opcode, kind))
    elif opcode == 0x8D and modrm >> 6 == 2 and modrm & 7 != 4 and other == register:  # lea constant(%rax), %rax
        name, field = "add", "constant"
    return (name, register, wide, rest), field if name else None


def which(sizes, there, ordered=True):
    """Sections of one name have these sizes, and some of them are there. For each of those: which ones of them it can
    be. Those there have the same order, or if they went through a -r at least those of the same size."""
    if not ordered:
        chances, seen = [[i for i, other in enumerate(sizes) if other == size] for size in there], collections.Counter()
        for k, size in enumerate(there):
            if len(chances[k]) == there.count(size):
                chances[k] = [chances[k][seen[size]]]
            seen[size] += 1
        return chances

    def leftmost(sizes, there):
        found, i = [], 0
        for size in there:
            while i < len(sizes) and sizes[i] != size:
                i += 1
            found.append(i)
            i += 1
        return found

    first = leftmost(sizes, there)
    last = [len(sizes) - 1 - i for i in reversed(leftmost(sizes[::-1], there[::-1]))]
    return [[i for i in range(a, b + 1) if sizes[i] == size] if b < len(sizes) and a >= 0 else []
            for a, b, size in zip(first, last, there)]


class Follower:
    """Follows the relocations of one input."""

    def __init__(self, output, name, obj, result):
        self.output, self.name, self.object, self.result = output, name, obj, result
        self.home = {}     # section -> (address, output section)
        self.unclear = set()
        self.folded = set()
        self.place_sections()
        self.place_folded()

    def place_sections(self):
        """Find the sections of this input in the map. Those of the same name stand there in their order."""
        def described(sh):
            return sh["sh_link"] if sh["sh_flags"] & 0x80 else 0  # SHF_LINK_ORDER

        groups = sorted(self.object.by_name.items(), key=lambda group: any(map(described, group[1])))
        for name, mine in groups:
            there = self.output.places.get((self.name, name), ())
            if any(map(described, mine)):  # they stand in the order of what they describe, or are gone with it
                mine = [sh for sh in mine if not described(sh) or described(sh) in self.home]
                mine.sort(key=lambda sh: self.home.get(described(sh), (0,))[0])
            sizes = [self.object.size_of(sh) for sh in mine]
            chances = which(sizes, [place[1] for place in there], self.name not in self.output.parts)
            for (address, size, section), chances in zip(there, chances):
                for sh in (mine[i] for i in chances):
                    if sh["idx"] in self.object.groups and not sh["sh_flags"] & elf.SHF_ALLOC:
                        copy = self.object.groups[sh["idx"]], name, size
                        self.output.copies[copy] = address if len(chances) == 1 else self.output.copies.get(copy)
                if len(chances) != 1:
                    self.unclear.update(mine[i]["idx"] for i in chances)
                    self.result.count["sections that can't be told apart"] += 1
                    continue
                sh = mine[chances[0]]
                self.home[sh["idx"]] = address, section
                if address % (sh["sh_addralign"] or 1) and not sh["sh_flags"] & elf.SHF_COMPRESSED:
                    self.wrong(name, 0, f"stands at {address:#x}, which isn't a multiple of {sh['sh_addralign']}")

    def place_folded(self):
        """Sections of this input that are in the output as the equal ones of others are where those are."""
        for name, mine in self.object.by_name.items():
            kept = self.output.folded.get((self.name, name))
            if not kept:
                continue
            there = self.output.places[kept]
            mine = [sh for sh in mine if sh["idx"] not in self.home and there and self.object.size_of(sh) == there[0][1]]
            if len(there) != 1 or len(mine) != 1:
                self.wrong(name, 0, f"was folded, but it isn't clear where: {len(mine)} sections, {len(there)} places")
                continue
            index, (address, _, section) = mine[0]["idx"], there[0]
            self.home[index] = address, section
            self.folded.add(index)
            self.result.count["folded sections"] += 1
            self.output.moved.update(sym["name"].split("@")[0] for sym in self.object.symbols if sym["bind"] and sym["shndx"] == index)
            if address % (mine[0]["sh_addralign"] or 1):
                self.wrong(name, 0, f"was folded and stands at {address:#x}, which isn't a multiple of {mine[0]['sh_addralign']}")

    def is_folded(self, sym):
        """Whether a symbol is defined in a section that another one stands for."""
        return sym["shndx"] in self.folded if sym["bind"] == elf.STB_LOCAL else sym["name"].split("@")[0] in self.output.moved

    def add_parts(self, map_text):
        """This input was joined from others. Tell the output where their sections are. Returns the names."""
        blocks = collections.defaultdict(list)  # name of a section here -> [[(file, section, offset, size)]]
        for address, size, what in read_map(map_text):
            if not what.startswith(" "):
                parts = []
                blocks[what].append(parts)
            elif what[8] != " " and not what.strip().startswith("<internal>"):
                name, _, inside = what.strip().rpartition(":(")
                parts.append((name, inside[:-1], address, size))
        names = {}
        for section, lists in blocks.items():
            for sh, parts in zip(self.object.by_name[section], lists):
                for name, inside, offset, size in parts:
                    names[name] = True
                    if sh["idx"] in self.home:
                        address, there = self.home[sh["idx"]]
                        self.output.places[name, inside].append((address + offset, size, there))
        self.output.parts.update(names)
        return names

    def wrong(self, section, offset, what):
        self.result.findings.append(Finding(self.name, section, offset, what))

    def follow_all(self):
        for table in self.object.tables:
            target = self.object.sections[table["sh_info"]]
            if target["idx"] in self.home and target["sh_type"] != elf.SHT_NOBITS and target["name"] != ".eh_frame":
                self.follow_section(table, target)
        self.check_definitions()

    def check_definitions(self):
        """The symbol table has to say where this input's definitions are."""
        for sym in self.object.symbols:
            name, value = sym["name"].split("@")[0], sym["value"]
            theirs = self.output.symbols.get(name)
            if sym["bind"] == elf.STB_LOCAL or theirs is None:
                continue
            if sym["shndx"] == 0xFFF2:  # a common symbol, whose value is its alignment
                if theirs["value"] % value or theirs["size"] < sym["size"]:
                    self.wrong("COMMON", 0, f"{name} is at {theirs['value']:#x} with {theirs['size']} bytes")
                self.result.count["common symbols"] += 1
            if sym["shndx"] not in self.home:
                continue
            want = self.home[sym["shndx"]][0] + value - (self.output.block if sym["type"] == elf.STT_TLS else 0)
            right = theirs["value"] == want or self.output.behind_stub(theirs["value"]) == ("resolver", want)
            if sym["bind"] == 2:  # another one may have won
                self.result.weak[name].append(right)
                continue
            self.result.strong.add(name)
            self.result.count["definitions"] += 1
            if not right:
                self.wrong(self.object.sections[sym["shndx"]]["name"], value,
                           f"the symbol {name} says {theirs['value']:#x}, and it's at {want:#x}")

    def wanted(self, sym):
        """What a symbol of this input stands for in the output:
        ("at", address), ("name", name), ("contents", section, position), None if that isn't clear, or if it isn't there
        ("gone", the address of the same in another copy of its group)."""
        index = sym["shndx"]
        if sym["bind"] == elf.STB_LOCAL:
            if index == elf.SHN_ABS:
                return "at", sym["value"]
            if index == elf.SHN_UNDEF:
                return "at", 0
            if index in self.home:
                return "at", self.home[index][0] + sym["value"]
            sh = self.object.sections[index]
            if sh["name"] == ".eh_frame":  # GCC's crtbeginT.o takes the start of all records from an empty one
                return None if sh["sh_size"] else ("at", self.output.sections[".eh_frame"]["sh_addr"])
            if index in self.unclear:
                return None
            if sh["sh_flags"] & elf.SHF_MERGE and sh["sh_size"]:
                return "contents", index, sym["value"]
            copy = self.object.groups.get(index), sh["name"], self.object.size_of(sh)
            if copy not in self.output.copies:
                return "gone", None
            address = self.output.copies[copy]
            return None if address is None else ("gone", address + sym["value"])
        name = sym["name"].split("@")[0]
        known = self.output.symbols.get(name)
        if known is not None:
            return "at", known["value"] + (self.output.block if known["type"] == elf.STT_TLS else 0)
        if name in self.output.by_name:
            return "name", name
        if index not in (elf.SHN_UNDEF, elf.SHN_ABS) and index < 0xFF00:
            return "gone", None
        return "at", 0  # an absent weak symbol

    def follow_section(self, table, target):
        output, result = self.output, self.result
        base, section = self.home[target["idx"]]
        header = output.sections[section]
        loaded = bool(header["sh_flags"] & elf.SHF_ALLOC)
        before = self.object.bytes_of(target["idx"])
        at = output.offset(base) if loaded else header["sh_offset"] + base
        after = bytes(output.data[at:at + len(before)]) if at is not None else b""
        if header["sh_type"] == elf.SHT_NOBITS or len(after) != len(before):
            self.wrong(target["name"], 0, "isn't in the file")
            return
        if header["sh_flags"] & elf.SHF_COMPRESSED:
            after = unpacked(output.file, header)[base:base + len(before)]
        code = Code(self, target, before, after, base, loaded, at)
        if target["idx"] in self.folded:
            self.compare_rest(table, target, before, after)
        done = 0  # up to here a changed sequence has replaced the instructions
        for offset, index, kind, addend in elf.relas(self.object.file, table):
            if kind == elf.R_X86_64_NONE:
                continue
            if offset < done:
                result.count["calls of __tls_get_addr"] += 1
                continue
            sym = self.object.symbols[index]
            wanted = self.wanted(sym)
            if wanted is None:
                result.count["to sections that can't be told apart"] += 1
                continue
            result.count[NAMES.get(kind, f"type {kind}")] += 1
            found, done = code.follow(offset, kind, addend, sym, wanted) if loaded else \
                (code.debug_field(offset, kind, addend, sym, wanted), 0)
            if found:
                name = sym["name"] or self.object.sections[min(sym["shndx"], len(self.object.sections) - 1)]["name"]
                self.wrong(target["name"], offset, f"{NAMES.get(kind, kind)} {name}{addend:+#x} {found}")


    def compare_rest(self, table, target, before, after):
        """All of a folded section that isn't about a relocation has to be what the other one has there."""
        near = set()  # an instruction can change up to 6 bytes before a field, and a sequence up to 18 bytes behind it
        for offset, *_ in elf.relas(self.object.file, table):
            near.update(range(offset - 6, offset + 18))
        for i, (old, new) in enumerate(zip(before, after)):
            if old != new and i not in near:
                self.wrong(target["name"], i, f"was folded, and has {new:#x} there, not {old:#x}")
                return


class Code:
    """The contents of one input section before and after the link."""

    def __init__(self, follower, header, before, after, base, loaded, at):
        self.follower, self.output, self.object = follower, follower.output, follower.object
        self.header, self.before, self.after, self.base, self.loaded, self.at = header, before, after, base, loaded, at
        self.changed_descriptors = set()

    def number(self, offset, width):
        if not 0 <= offset <= len(self.after) - width:
            return None
        return signed(self.after[offset:offset + width])

    def decided_by(self, offset, at, width, kind):
        """Note which bytes of the file decide where a relocation leads."""
        self.follower.result.deciding.append((self.follower.name, self.header["name"], offset, at, width, kind))

    # --- what's wrong with a target ------------------------------------------------

    def compare(self, found, wanted, sym, addend, by_name_only=False):
        """Why `found` isn't what's wanted, or None. It's as from Output.held(), but the addend has been taken off."""
        output = self.output
        if wanted[0] == "gone":
            return "refers to a section that isn't there"
        if wanted[0] == "name":
            if found[0] == "at" and found[1]:
                found = self.through_stub(found[1]) or found
            # Code that can't ask the loader takes 0 for a weak symbol that isn't there.
            if found == wanted or found == ("at", 0) and sym["bind"] == 2 and not by_name_only:
                return None
            return f"leads to {show(found)}, not to {wanted[1]}"
        if wanted[0] == "contents":
            return self.compare_contents(found, wanted, sym, addend)
        address, name = wanted[1], sym["name"].split("@")[0]
        if found[0] == "at" and (found[1] - address) & WORD == 0:
            ours = sym["bind"] == elf.STB_LOCAL or name not in output.by_name or not by_name_only
            return None if ours else f"leads to its own {name}, which another module may replace"
        through = self.through_stub(found[1]) if found[0] == "at" else found
        if through and (through in (self.through_stub(address), ("resolver", address)) or
                        sym["bind"] and through == ("name", name)):
            return None
        return f"leads to {show(found)}, not to {address:#x}"

    def through_stub(self, address):
        """What a stub at this address leads to, or None if there's none."""
        held = self.output.behind_stub(address & WORD)
        return self.drop_addend(held) if held else None

    def compare_contents(self, found, wanted, sym, addend):
        """Compare strings and constants, which stand somewhere else now."""
        _, index, position = wanted
        header = self.object.sections[index]
        inside = addend if sym["type"] == elf.STT_SECTION else 0
        piece = self.object.piece(index, position + inside)
        if piece is None:
            return "leads to the end of a section that was taken apart"
        if found[0] != "at":
            return f"leads to {show(found)}, not to {piece[:40]}"
        place = (found[1] + inside) & WORD
        if header["sh_flags"] & elf.SHF_ALLOC:
            there = self.output.read(place, len(piece))
        else:
            home = self.output.sections.get(header["name"])
            there = unpacked(self.output.file, home)[place:place + len(piece)] if home else None
        if there != piece:
            return f"finds {there and there[:40]} at {place:#x}, not {piece[:40]}"
        aligned = header["sh_addralign"] if not header["sh_flags"] & elf.SHF_STRINGS else 1
        if (place - position - inside) % (aligned or 1):
            return f"finds its constant at {place:#x}, which isn't a multiple of {aligned}"
        return None

    # --- the types -----------------------------------------------------------------

    def debug_field(self, offset, kind, addend, sym, wanted):
        """What's wrong with a field in a section that isn't loaded, or None."""
        width = elf.FIELDS[kind][1] if kind in elf.FIELDS else 0
        value = self.number(offset, width) if width else None
        if value is None:
            return "can't be in a section that isn't loaded"
        if not self.output.sections[self.follower.home[self.header["idx"]][1]]["sh_flags"] & elf.SHF_COMPRESSED:
            self.decided_by(offset, self.at + offset, width, "string" if wanted[0] == "contents" else "field")
        mask = (1 << 8 * width) - 1
        if kind != elf.R_X86_64_32S and not elf.FIELDS[kind][0].endswith("-P"):
            value &= mask
        right = {{".debug_loc": 1, ".debug_ranges": 1, ".debug_names": -1}.get(self.header["name"], 0) & mask}
        if self.follower.is_folded(sym) and self.header["name"] != ".debug_line":  # it would have two functions
            return None if value & mask in right else f"says that there's {value & mask:#x}, which is folded into another one"
        if value & mask in right and wanted[0] == "contents":
            if self.object.sections[wanted[1]]["sh_flags"] & elf.SHF_ALLOC:
                return None  # with --gc-sections a string can be gone that only debug information refers to
        if wanted[0] in ("gone", "name"):
            if wanted[0] == "name" or wanted[1] is not None:
                right.add((addend + (wanted[1] if wanted[0] == "gone" else 0)) & mask)
            return None if value & mask in right else f"holds {value & mask:#x}, not one of {[hex(n) for n in right]}"
        if kind in (elf.R_X86_64_DTPOFF32, elf.R_X86_64_DTPOFF64):
            value += self.output.block
        elif elf.FIELDS[kind][0] == "Z+A":
            return None if value - addend == sym["size"] else f"says {value:#x}"
        elif elf.FIELDS[kind][0].endswith("-P"):
            value += self.base + offset
        return self.compare(("at", value - addend), wanted, sym, addend)

    def slot(self, offset, address):
        """What a GOT slot holds, which the relocation at `offset` leads through."""
        if address % 8 or not any(start <= address < end for start, end in self.output.own):
            return ("no slot", address)
        entry = self.output.loader.get(address)
        if entry is None or entry.type in (elf.R_X86_64_RELATIVE, elf.R_X86_64_IRELATIVE, elf.R_X86_64_TPOFF64):
            self.decided_by(offset, entry.at if entry else self.output.offset(address), 8, "slot")
        return self.output.held(address)

    def follow(self, offset, kind, addend, sym, wanted):
        """What's wrong with a field in a loaded section, or None, and where the instructions end that it's a part of."""
        place = self.base + offset
        formula, width = elf.FIELDS.get(kind, ("", 0))
        value = self.number(offset, width) if width else None
        if kind == elf.R_X86_64_TLSDESC_CALL:
            return self.descriptor_call(offset, sym), 0
        if kind in (elf.R_X86_64_TLSGD, elf.R_X86_64_TLSLD):
            return self.dynamic_thread_local(offset, kind, sym, wanted)
        if value is None:
            return "isn't of a type that is known here, or outside its section", 0
        note = "string" if wanted[0] == "contents" else "field"
        if kind == elf.R_X86_64_64:
            entry = self.output.loader.get(place)
            self.follower.result.places.add(place)
            if entry is None or entry.type in (elf.R_X86_64_RELATIVE, elf.R_X86_64_IRELATIVE):
                self.decided_by(offset, entry.at if entry else self.at + offset, 8, note)
            held = self.output.held(place)
            if held[0] == "name":
                found = held[:2] if held[2] == addend else (*held[:2], f"{held[2]:+#x} instead of {addend:+#x}")
            else:
                found = held[0], held[1] if held[0] == "resolver" else (held[1] - addend) & WORD
            return self.compare(found, wanted, sym, addend, by_name_only=True), 0
        if kind in SLOT_LOADS:
            return self.slot_load(offset, kind, addend, sym, wanted), 0
        if kind in OFFSET_LOADS + DESCRIPTORS:
            return self.thread_local_load(offset, kind, addend, sym, wanted), 0
        self.decided_by(offset, self.at + offset, width, note)
        mask = (1 << 8 * width) - 1
        if formula == "Z+A":
            size = self.output.symbols.get(sym["name"], sym)["size"]
            return None if (value - addend - size) & mask == 0 else f"says {value:#x}, not {size + addend:#x}", 0
        if formula in ("T+A", "D+A"):
            # A program's own code may count from the thread pointer once it has been changed.
            starts = [self.output.pointer] if formula == "T+A" else [self.output.block]
            if formula == "D+A" and self.header["sh_flags"] & elf.SHF_EXECINSTR and self.output.is_program:
                starts.append(self.output.pointer)
            reasons = [self.compare(("at", start + value - addend), wanted, sym, addend) for start in starts]
            return None if None in reasons else reasons[0], 0
        value = value - addend + (place if formula.endswith("-P") else self.output.got if formula.endswith("-B") else 0)
        if formula.startswith("B"):
            got = self.output.got
            return None if value == got else f"leads to {value:#x}, and the GOT starts at {got:#x}", 0
        if formula.startswith("G"):
            return self.compare(self.drop_addend(self.slot(offset, value)), wanted, sym, addend), 0
        if formula == "S+A" and kind != elf.R_X86_64_32S:
            value &= mask
        if sym["name"] == "__morestack" and self.object.checks_stack:
            other = self.output.symbols.get("__morestack_non_split")  # asks for more, if this calls code that doesn't ask
            if other and value == other["value"]:
                return None, 0
        by_name = kind == elf.R_X86_64_PLT32
        return self.compare(("at", value), wanted, sym, addend, by_name_only=by_name), 0

    @staticmethod
    def drop_addend(held):
        """A slot is for the symbol itself."""
        if held[0] == "name":
            return held[:2] if held[2] == 0 else (*held[:2], f"with the addend {held[2]:+#x}")
        return held

    def slot_load(self, offset, kind, addend, sym, wanted):
        """An instruction that reads an address from the GOT, or did so before."""
        place, value = self.base + offset, self.number(offset, 4)
        old, new = instruction(self.before, offset, kind), instruction(self.after, offset, kind)
        did, _ = operation(*old)
        self.decided_by(offset, self.at + offset, 4, "field")
        if old == new:
            held = self.drop_addend(self.slot(offset, place + value - addend))
            return self.compare(held, wanted, sym, addend, by_name_only=True)
        if kind == elf.R_X86_64_GOTPCREL:
            return "was changed, though its type doesn't allow that"
        if did[0] in ("call", "jmp"):
            whole = self.after[offset - 2:offset + 4]
            direct = {"call": b"\xe8", "jmp": b"\xe9"}[did[0]]
            if whole[:2] == b"\x67\xe8" and did[0] == "call" or whole[:2] == b"\x90" + direct:
                target = place + 4 + value
            elif whole[:1] == direct and whole[5:] == b"\x90":
                target = place + 3 + signed(whole[1:5])
            else:
                return f"was turned into {whole.hex()}"
            self.note_change(kind, did[0])
            return self.compare(("at", target), wanted, sym, 0, by_name_only=True)
        does, field = operation(*new)
        if does != did or field not in ("distance", "constant"):
            return f"was turned into {self.after[offset - 6:offset + 4].hex()}, which does something else"
        self.note_change(kind, did[0], field)
        if field == "distance":
            target = place + 4 + value
        else:  # without REX.W the processor clears the upper half
            target = value if does[2] else value & 0xFFFFFFFF
        return self.compare(("at", target), wanted, sym, 0, by_name_only=True)

    def thread_local_load(self, offset, kind, addend, sym, wanted):
        """An instruction that reads an offset from the thread pointer, or the address of a descriptor."""
        place, value = self.base + offset, self.number(offset, 4)
        old, new = instruction(self.before, offset, kind), instruction(self.after, offset, kind)
        self.decided_by(offset, self.at + offset, 4, "field")
        if wanted[0] == "at" and sym["name"] == "_TLS_MODULE_BASE_":
            wanted = "at", self.output.block if old == new else self.output.pointer
        if old == new:
            slot = place + value - addend
            held = self.slot(offset, slot)
            if kind in DESCRIPTORS:
                entry = self.output.loader.get(slot)
                if entry is None or entry.type != 36:
                    return f"leads to {show(held)}, which is no descriptor"
                held = ("at", held[1]) if held[0] == "in block" else self.drop_addend(held)
                return self.compare(held, wanted, sym, addend)
            return self.compare(self.offset_held(held), wanted, sym, addend)
        if kind in DESCRIPTORS:
            self.changed_descriptors.add(sym["idx"])
            old = old[0], 0x8B, *old[2:]  # it reads the offset now, or gets it as a constant
        (does, field), (did, _) = operation(*new), operation(*old)
        if does != did or field not in ("slot", "constant"):
            return f"was turned into {self.after[offset - 6:offset + 4].hex()}, which does something else"
        self.note_change(kind, did[0], field)
        if field == "slot":
            return self.compare(self.offset_held(self.slot(offset, place + 4 + value)), wanted, sym, addend)
        return self.compare(("at", self.output.pointer + value), wanted, sym, addend)

    def note_change(self, kind, *form):
        self.follower.result.count[f"{NAMES[kind]} changed: {' to '.join(form)}"] += 1

    def offset_held(self, held):
        """The variable whose offset from the thread pointer is in a slot."""
        if held[0] == "at":
            return "at", (self.output.pointer + held[1]) & WORD
        if held[0] == "offset":
            return "at", held[1]
        return self.drop_addend(held)

    def descriptor_call(self, offset, sym):
        code = self.after[offset:offset + 2]
        want = b"\x66\x90" if sym["idx"] in self.changed_descriptors else self.before[offset:offset + 2]
        return None if code == want else f"is {code.hex()} now, not {want.hex()}"

    def dynamic_thread_local(self, offset, kind, sym, wanted):
        """The instructions that call __tls_get_addr, or did so before."""
        first = offset - (4 if kind == elf.R_X86_64_TLSGD and self.before[offset - 4] == 0x66 else 3)
        rest = self.before[offset + 4:]
        call = 6 if rest[:2] == b"\xff\x15" else 5 if rest[:1] == b"\xe8" else 15 if rest[:1] == b"\x48" else 8
        length = offset + 4 - first + call
        old, new = self.before[first:first + length], self.after[first:first + length]
        place, value = self.base + offset, self.number(offset, 4)
        if old[:offset - first] == new[:offset - first]:
            self.decided_by(offset, self.at + offset, 4, "field")
            slot = place + 4 + value
            module, variable = self.slot(offset, slot), self.output.held(slot + 8)
            if module[0] != "module":
                return f"leads to {show(module)}, which is no pair for __tls_get_addr", 0
            if kind == elf.R_X86_64_TLSLD:
                right = module[1] == "" and variable == ("at", 0)
                return None if right else f"leads to a pair for {show(module)} and {show(variable)}", 0
            if module[1]:
                right = module[1] == sym["name"] and variable == ("name", module[1], 0)
                return None if right else f"leads to a pair for {module[1]} and {show(variable)}", 0
            if variable[0] == "at":
                variable = "at", self.output.block + variable[1]
            elif variable[0] == "in block":
                variable = "at", variable[1]
            return self.compare(variable, wanted, sym, 0), 0
        end = first + length
        start = PADDING.match(new).end() if not new.startswith(THREAD_POINTER) else 0
        while new[start:start + 1] == b"\x66":
            start += 1  # prefixes that mean nothing here
        if new[start:start + 9] != THREAD_POINTER:
            return f"was turned into {new.hex()}", end
        rest, behind = new[start + 9:], start + 9 + 7
        self.note_change(kind, f"{length} bytes", "slot" if rest[:3] == b"\x48\x03\x05" else "constant")
        if kind == elf.R_X86_64_TLSLD:
            return None if PADDING.fullmatch(rest) else f"was turned into {new.hex()}", end
        if not PADDING.fullmatch(rest[7:]):
            return f"was turned into {new.hex()}", end
        self.decided_by(offset, self.at + first + start + 12, 4, "field")
        value = signed(rest[3:7])
        if rest[:3] in (b"\x48\x8d\x80", b"\x48\x81\xc0"):
            return self.compare(("at", self.output.pointer + value), wanted, sym, 0), end
        if rest[:3] == b"\x48\x03\x05":
            return self.compare(self.offset_held(self.slot(offset, self.base + first + behind + value)), wanted, sym, 0), end
        return f"was turned into {new.hex()}", end


def show(found):
    return " ".join(f"{part:#x}" if isinstance(part, int) else str(part) for part in found if part != "at")


# --- unwind information ------------------------------------------------------------

def read_frames(raw, pointer):
    """The records of an .eh_frame section: (position, code, how long it is, language data, instructions, and of its
    CIE the version, augmentation, factors, register, routine for exceptions, encodings and instructions).
    pointer(position, encoding) gives the address that is at a position."""
    shared, records, at = {}, [], 0
    while at + 4 <= len(raw):
        size, = struct.unpack_from("<I", raw, at)
        start, end = at + 4, at + 4 + size
        if size == 0:
            at = start
            continue
        link, = struct.unpack_from("<I", raw, start)
        if link == 0:
            text = raw[start + 5:raw.index(b"\0", start + 5)].decode()
            position = start + 5 + len(text) + 1
            code, position = elf.read_uleb(raw, position)
            data, position = elf.read_sleb(raw, position)
            register, position = elf.read_uleb(raw, position)
            ways, routine = {"R": 0, "L": 0xFF}, None
            if text.startswith("z"):
                size, position = elf.read_uleb(raw, position)
                behind = position + size
                for letter in text[1:]:
                    if letter in "RLP":
                        ways[letter] = raw[position]
                        position += 1
                    if letter == "P":
                        routine = pointer(position, ways["P"])
                        position += elf.decode_eh_ptr(raw, position, ways["P"], 0)[1] - position
                position = behind
            shared[at] = ways, (raw[start + 4], text, code, data, register, routine, tuple(sorted(ways.items())),
                                trimmed(raw[position:end]))
        else:
            ways, about = shared[start - link]
            position = start + 4
            where = pointer(position, ways["R"])
            position = elf.decode_eh_ptr(raw, position, ways["R"], 0)[1]
            length, position = elf.decode_eh_ptr(raw, position, ways["R"] & 0x0F, 0)
            language = None
            if about[1].startswith("z"):
                size, position = elf.read_uleb(raw, position)
                if size:
                    language = pointer(position, ways["L"])
                position += size
            records.append((at, where, length, language, trimmed(raw[position:end]), about))
        at = end
    return records


def trimmed(instructions):
    """Without the padding, which is DW_CFA_nop."""
    return instructions.rstrip(b"\0")


def loosened(about):
    """What a CIE says of an input that holds addresses, in an output that can be loaded anywhere: that has the
    distances to the same places, or to a slot of the GOT that holds the address of a routine in a library."""
    ways = dict(about[6])
    for letter, way in ways.items():
        if way != 0xFF and not way & 0x70:
            ways[letter] = way & 0x80 | 0x10 | {3: 0x0B, 0x0B: 0x0B}.get(way & 0x0F, 0x0C)
            if letter == "P" and about[5][0] != "at":
                ways[letter] |= 0x80
    return (*about[:6], tuple(sorted(ways.items())), *about[7:])


def follow_frames(output, followers, result):
    """Every function that is in the output keeps its record in .eh_frame, and there are no others."""
    header = output.sections.get(".eh_frame")
    if header is None or not header["sh_flags"] & elf.SHF_ALLOC:
        return
    raw, start = output.file.section_bytes(header), header["sh_addr"]

    def there(position, way):
        if way == 0xFF:
            return None
        value = elf.decode_eh_ptr(raw, position, way, start + position)[0]
        held = output.held(value) if way & 0x80 and value else output.behind_stub(value)
        return held[:2] if held else ("at", value)

    stubs = {sh["sh_addr"]: sh["sh_size"] for name, sh in output.sections.items() if name in (".plt", ".plt.got", ".plt.sec", ".iplt")}
    left, all_there = collections.defaultdict(list), collections.defaultdict(list)
    for position, where, *record in read_frames(raw, there):
        code, _ = elf.decode_eh_ptr(raw, position + 8, dict(record[-1][6])["R"], start + position + 8)
        if stubs.get(code) != record[0]:  # otherwise it's one of the linker's own, about a section with its stubs
            left[where].append((position, record))
            all_there[where].append(record)
    for follower in followers:
        obj = follower.object
        for table in obj.tables:
            target = obj.sections[table["sh_info"]]
            if target["name"] != ".eh_frame":
                continue
            wanted, folded = {}, set()
            for offset, index, _, addend in elf.relas(obj.file, table):
                to = follower.wanted(obj.symbols[index])
                if follower.is_folded(obj.symbols[index]):
                    folded.add(offset)
                wanted[offset] = ("at", to[1] + addend) if to and to[0] == "at" else to

            def here(position, way):
                if way == 0xFF:
                    return None
                to = wanted.get(position, ("at", 0))
                if to and to[0] == "at" and way & 0x80 and to[1]:
                    return output.held(to[1])[:2]
                return to

            for position, where, *record in read_frames(obj.bytes_of(target["idx"]), here):
                if where and where[0] == "gone":
                    continue
                if output.file.e_type == 3:
                    record[-1] = loosened(record[-1])
                result.count["records in .eh_frame"] += 1
                if where is None or where[0] != "at":
                    follower.wrong(".eh_frame", position, "has a function whose place isn't clear")
                    continue
                if position + 8 in folded:  # the one of the other function does for both
                    if record not in all_there[where]:
                        follower.wrong(".eh_frame", position, f"what {where[1]:#x} was folded into has another record: "
                                                              f"{all_there[where][:1]}, not {record}")
                    continue
                same = next((entry for entry in left[where] if entry[1] == record), None)
                if same:
                    left[where].remove(same)
                    at = header["sh_offset"] + same[0] + 8
                    result.deciding.append((follower.name, ".eh_frame", position, at, 4, "record"))
                else:
                    others = [entry[1] for entry in left[where]]
                    follower.wrong(".eh_frame", position, f"the record of {where[1]:#x} is missing or differs: "
                                                          f"{others[:1]}, not {record}")
    for where, records in left.items():
        for position, _ in records:
            result.findings.append(Finding("the output", ".eh_frame", position, f"has a record of {show(where)} that no "
                                                                                "input has"))


def check(data, map_text, joins=None, folded=""):
    """Follow all relocations of the inputs that a map names. Returns a Checked. `joins` has the maps of inputs that
    were joined from others by -r, by name: then those are followed too, all the way. `folded` is what
    --print-icf-sections has said."""
    output, result = Output(data, map_text), Checked()
    output.read_folded(folded)
    followers, names = [], list(dict.fromkeys(name for name, _ in (*output.places, *output.folded)))
    for name in names:
        obj = open_input(name)
        if obj is None:
            result.findings.append(Finding(name, "", 0, "isn't there any more, or more than once"))
            continue
        followers.append(Follower(output, name, obj, result))
        if name in (joins or {}):
            names += followers[-1].add_parts(joins[name])
    result.count["inputs"] = len(followers)
    for follower in followers:
        follower.follow_all()
    for name, right in result.weak.items():
        result.count["weak definitions"] += 1
        if name not in result.strong and not any(right):
            result.findings.append(Finding("the output", "", 0, f"has {name} at none of its {len(right)} definitions"))
    follow_frames(output, [follower for follower in followers if follower.name not in output.parts], result)
    if joins:  # what they were joined from has the same records again
        follow_frames(output, [follower for follower in followers if follower.name not in joins], result)
    for place in output.twice:
        result.findings.append(Finding("the output", "", place, "is changed twice by the loader"))
    for place, entry in output.loader.items():
        ours = any(start <= place < end for start, end in output.own)
        if not ours and place not in result.places and entry.type not in (elf.R_X86_64_COPY,):
            result.findings.append(Finding("the output", "", place, f"is changed by the loader for no input: {entry}"))
    return result


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    result = check(pathlib.Path(sys.argv[1]).read_bytes(), pathlib.Path(sys.argv[2]).read_text())
    print(", ".join(f"{kind} {count}" for kind, count in result.count.most_common()))
    for finding in result.findings[:40]:
        print(f"{finding.file}:({finding.section}+{finding.offset:#x}) {finding.what}")
    print(f"{len(result.findings)} findings")
    sys.exit(bool(result.findings))


if __name__ == "__main__":
    main()
