"""Made-up symbols of Rust in the form that begins with `_R`, and what they stand for.

make(rnd) builds something at random that such a symbol can name: functions, closures, methods in
an `impl`, with types, lifetimes and constants for arguments. Then it writes the symbol as Rust's
RFC 2603 and the rustc book say, and what people would write for it. Neither looks at the other, so npkld's reading
has something to be compared with.
"""

LETTERS = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
BASIC = {"a": "i8", "b": "bool", "c": "char", "d": "f64", "e": "str", "f": "f32", "h": "u8", "i": "isize", "j": "usize",
         "l": "i32", "m": "u32", "n": "i128", "o": "u128", "s": "i16", "t": "u16", "u": "()", "v": "...", "x": "i64",
         "y": "u64", "z": "!", "p": "_"}
NAMES = ["f", "new", "Vec", "a_b", "_x", "__", "T1", "core", "alloc", "Iterator", "x" * 40, "gödel", "ñ", "日本語", "a_ü_b",
         "საჭმელად_გემრიელი_სადილი", "ß1", "é_", "𝒳y"]
SIGNED, UNSIGNED = "ailnsx", "hjmoty"
SPECIAL = {9: "\\t", 10: "\\n", 13: "\\r", 39: "\\'", 92: "\\\\"}


# --- making something

def identifier(rnd):
    name = rnd.choice(NAMES)
    if rnd.random() < .1: # letters from anywhere in Unicode
        name = "".join(chr(rnd.choice([rnd.randrange(97, 123), rnd.randrange(0xa1, 0x250), rnd.randrange(0x4e00, 0xa000),
                                       rnd.randrange(0xe000, 0x110000)])) for _ in range(rnd.randrange(1, 14)))
    return rnd.choice([0, 0, 0, 1, 2, 12, 63, 64, 5000, 1 << 50]), name


def path(rnd, depth, bound):
    kind = "C" if depth <= 0 else rnd.choice("CNNNNIIMXY")
    if kind == "C":
        return "C", identifier(rnd)
    if kind == "N":
        space = rnd.choice("vvvttCCSAq")
        name = identifier(rnd)
        return "N", space, path(rnd, depth - 1, bound), (name[0], "") if rnd.random() < .5 and space in "CSA" else name
    if kind == "I":
        inner = path(rnd, depth - 1, bound)
        return ("I", inner, [argument(rnd, depth - 1, bound) for _ in range(rnd.randrange(4))])
    impl = (rnd.randrange(3), path(rnd, depth - 2, 0)) if kind in "MX" else None
    trait = path(rnd, depth - 1, bound) if kind in "XY" else None
    return kind, impl, type_(rnd, depth - 1, bound), trait


def argument(rnd, depth, bound, kinds="LKTTT"):
    kind = rnd.choice(kinds)
    if kind == "L":
        return "L", rnd.randint(0, bound)
    return ("K", constant(rnd)) if kind == "K" else ("T", type_(rnd, depth, bound))


def constant(rnd):
    kind = rnd.choice("pbc" + SIGNED + UNSIGNED)
    if kind == "p":
        return "p", 0
    if kind == "b":
        return "b", rnd.randrange(2)
    if kind == "c":
        return "c", rnd.choice([0, 9, 10, 13, 32, 34, 39, 65, 92, 126, 127, 0xe9, 0x4e00, 0x1f600, 0x10ffff])
    value = rnd.choice([0, 1, 9, 10, 255, 1 << 31, (1 << 64) - 1, 1 << 64, (1 << 100) + 7, rnd.getrandbits(60)])
    return kind, -value if kind in SIGNED and value and rnd.random() < .4 else value


def type_(rnd, depth, bound):
    kind = rnd.choice(list(BASIC)) if depth <= 0 or rnd.random() < .3 else rnd.choice("PPPASTTRRQOWFFDD")
    if kind in BASIC:
        return "basic", kind
    d = depth - 1
    if kind == "P":
        return "path", path(rnd, d, bound)
    if kind == "A":
        return "A", type_(rnd, d, bound), constant(rnd)
    if kind in "SOW":
        return kind, type_(rnd, d, bound)
    if kind == "T":
        return "T", [type_(rnd, d, bound) for _ in range(rnd.randrange(4))]
    if kind in "RQ":
        return kind, rnd.choice([None, rnd.randint(0, bound)]), type_(rnd, d, bound)
    new = rnd.choice([0, 0, 1, 2, 30])
    if kind == "F":
        abi = rnd.choice([None, None, "C", "system", "C_cmse_nonsecure_call"])
        return "F", new, rnd.random() < .3, abi, [type_(rnd, d, bound + new) for _ in range(rnd.randrange(3))], type_(rnd, d, bound + new)
    traits = [(path(rnd, d, bound + new), [(rnd.choice(NAMES), argument(rnd, d - 1, bound + new, "KTTT"))
                                           for _ in range(rnd.choice([0, 0, 1, 2]))]) for _ in range(rnd.randrange(1, 4))]
    return "D", new, traits, rnd.randint(0, bound)


# --- what it's called

def lifetime(number, bound):
    at = bound - number
    return "'_" if not number else "'" + chr(97 + at) if at < 26 else f"'_{at}"


def binder(new, bound):
    return "for<" + ", ".join(lifetime(1, bound + k + 1) for k in range(new)) + "> " if new else ""


def show_open(it, bound, is_value):
    """A path, and whether a `>` has to follow."""
    kind = it[0]
    if kind == "C":
        return it[1][1], False
    if kind == "N":
        _, space, inner, (number, name) = it
        text = show_path(inner, bound, is_value)
        if space.islower():
            return text + "::" + name, False
        return f"{text}::{{{ {'C': 'closure', 'S': 'shim'}.get(space, space)}{':' * bool(name)}{name}#{number}}}", False
    if kind == "I":
        return show_path(it[1], bound, is_value) + ("::<" if is_value else "<") + ", ".join(show_argument(a, bound) for a in it[2]), True
    trait = " as " + show_path(it[3], bound, False) if it[3] else ""
    return "<" + show_type(it[2], bound) + trait + ">", False


def show_path(it, bound, is_value):
    text, is_open = show_open(it, bound, is_value)
    return text + ">" * is_open


def show_argument(it, bound):
    return lifetime(it[1], bound) if it[0] == "L" else show_constant(it[1]) if it[0] == "K" else show_type(it[1], bound)


def show_constant(it):
    kind, value = it
    if kind == "p":
        return "_"
    if kind == "b":
        return "true" if value else "false"
    if kind == "c":
        return "'" + SPECIAL.get(value, chr(value) if 32 <= value <= 126 else f"\\u{{{value:x}}}") + "'"
    return "-" * (value < 0) + (str(abs(value)) if abs(value) < 1 << 64 else hex(abs(value)))


def show_type(it, bound):
    kind = it[0]
    if kind == "basic":
        return BASIC[it[1]]
    if kind == "path":
        return show_path(it[1], bound, False)
    if kind == "A":
        return f"[{show_type(it[1], bound)}; {show_constant(it[2])}]"
    if kind == "T":
        return "(" + ", ".join(show_type(t, bound) for t in it[1]) + "," * (len(it[1]) == 1) + ")"
    if kind in "SOW":
        return {"S": "[", "O": "*mut ", "W": "*const "}[kind] + show_type(it[1], bound) + "]" * (kind == "S")
    if kind in "RQ":
        name = lifetime(it[1], bound) + " " if it[1] else ""
        return "&" + name + "mut " * (kind == "Q") + show_type(it[2], bound)
    if kind == "F":
        _, new, is_unsafe, abi, takes, gives = it
        text = binder(new, bound) + "unsafe " * is_unsafe + (f'extern "{abi.replace("_", "-")}" ' if abi else "")
        text += "fn(" + ", ".join(show_type(t, bound + new) for t in takes) + ")"
        return text + ("" if gives == ("basic", "u") else " -> " + show_type(gives, bound + new))
    _, new, traits, last = it
    parts = []
    for trait, known in traits:
        text, is_open = show_open(trait, bound + new, False)
        for name, what in known:
            text += (", " if is_open else "<") + name + " = " + show_argument(what, bound + new)
            is_open = True
        parts.append(text + ">" * is_open)
    return "dyn " + binder(new, bound) + " + ".join(parts) + (" + " + lifetime(last, bound) if last else "")


# --- the symbol

def base62(n):
    """0 is `_`, 1 is `0_` and so on."""
    if not n:
        return "_"
    text, n = LETTERS[(n - 1) % 62] + "_", (n - 1) // 62
    while n:
        text, n = LETTERS[n % 62] + text, n // 62
    return text


class Writer:
    """Writes a symbol. What was there before is written as `B` and its place, if it's shorter."""

    def __init__(self):
        self.text = ""
        self.places = {}

    def number(self, n):
        self.text += base62(n)

    def marked(self, letter, n):
        """The same behind a letter, or nothing at all for 0."""
        if n:
            self.text += letter
            self.number(n - 1)

    def was_there(self, what):
        key = repr(what)
        if key in self.places:
            self.text += "B"
            self.number(self.places[key])
            return True
        self.places[key] = len(self.text)
        return False

    def word(self, name):
        if not name.isascii():
            head, _, tail = name.encode("punycode").decode().rpartition("-")
            name = head + "_" * bool(head) + tail
            self.text += "u"
        self.text += f"{len(name)}{'_' if name[:1].isdigit() or name[:1] == '_' else ''}{name}"

    def identifier(self, it):
        self.marked("s", it[0])
        self.word(it[1])

    def path(self, it):
        if self.was_there(it):
            return
        kind = it[0]
        self.text += kind
        if kind == "C":
            self.identifier(it[1])
        elif kind == "N":
            self.text += it[1]
            self.path(it[2])
            self.identifier(it[3])
        elif kind == "I":
            self.path(it[1])
            for argument in it[2]:
                self.argument(argument)
            self.text += "E"
        else:
            if it[1]:
                self.marked("s", it[1][0])
                self.path(it[1][1])
            self.type(it[2])
            if it[3]:
                self.path(it[3])

    def argument(self, it):
        kind, what = it
        if kind != "T":
            self.text += kind
        (self.number if kind == "L" else self.constant if kind == "K" else self.type)(what)

    def constant(self, it):
        if it[0] == "p":
            self.text += "p"
        elif not self.was_there(it):
            self.text += f"{it[0]}{'n' * (it[1] < 0)}{abs(it[1]):x}_"

    def type(self, it):
        kind = it[0]
        if kind == "basic":
            self.text += it[1]
            return
        if kind == "path":
            self.path(it[1])
            return
        if self.was_there(it):
            return
        self.text += "P" if kind == "W" else kind
        if kind in "SOWA":
            self.type(it[1])
            if kind == "A":
                self.constant(it[2])
        elif kind == "T":
            self.types(it[1])
        elif kind in "RQ":
            if it[1] is not None:
                self.text += "L"
                self.number(it[1])
            self.type(it[2])
        elif kind == "F":
            self.marked("G", it[1])
            self.text += "U" * it[2]
            if it[3]:
                self.text += "K"
                self.text += "C" if it[3] == "C" else f"{len(it[3])}{it[3]}"
            self.types(it[4])
            self.type(it[5])
        else:
            self.marked("G", it[1])
            for trait, known in it[2]:
                self.path(trait)
                for name, what in known:
                    self.text += "p"
                    self.word(name)
                    self.argument(what)
            self.text += "EL"
            self.number(it[3])

    def types(self, them):
        for it in them:
            self.type(it)
        self.text += "E"


def make(rnd):
    """A symbol and what it stands for."""
    it = path(rnd, rnd.randrange(1, 7), 0)
    writer = Writer()
    writer.path(it)
    if rnd.random() < .3:
        writer.path(("C", identifier(rnd))) # the crate that it was made for
    clone = rnd.choice(["", "", "", ".llvm.12345678901234567890", ".cold"])
    return "_R" + writer.text + clone, show_path(it, 0, True) + (f" [clone {clone}]" if clone else "")
