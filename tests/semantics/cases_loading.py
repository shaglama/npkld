"""What is left to the loader: thread-local variables, relocations, and the tables it finds names with."""

import struct

from harness import PT_TLS, SHN_COMMON, STT_TLS, case, expect, expect_in, expect_not_in

R_X86_64_RELATIVE, R_X86_64_DTPMOD64, R_X86_64_TPOFF64, R_X86_64_TLSDESC = 8, 16, 18, 36
DT_HASH, DT_RELASZ, DT_FLAGS, DT_RELRSZ, DT_RELR, DT_RELRENT, DT_GNU_HASH = 4, 8, 30, 35, 36, 37, 0x6FFFFEF5
DT_TEXTREL, DF_TEXTREL, DF_STATIC_TLS = 22, 4, 0x10
FOUR_KINDS = ("-no-pie", "-static", "-pie", "-static-pie")

VARIABLES = """
    __thread int counter = 5;                       /* found by name */
    static __thread int own = 7, other[4] = {1, 2, 3, 4};   /* counted from the block's start */
    extern __thread int elsewhere;
    extern __thread int absent __attribute__((weak));
    int *lib_counter(void){ return &counter; }
    int lib_sum(int i){ own++; return own + other[i & 3]; }
    int *lib_else(void){ return &elsewhere; }
    int lib_absent(void){ return &absent != 0; }
    """
USER = """
    #include <stdio.h>
    extern __thread int counter;
    __thread int elsewhere = 100;
    static __thread int mine = 3;
    static __thread char zeros[64];
    int *lib_counter(void), lib_sum(int), *lib_else(void);
    int main(void){
        counter += 1; mine += 2; zeros[3] = 4;
        printf("%d %d %d %d %d %d\\n", counter, *lib_counter(), mine + zeros[3], lib_sum(1), *lib_else() + elsewhere,
               &counter == lib_counter() && &elsewhere == lib_else());
        return 0; }"""
LOADER = """
    #include <dlfcn.h>
    #include <stdio.h>
    __thread int elsewhere = 100;
    int main(int argc, char **argv){
        void *lib = dlopen(argv[1], RTLD_NOW);
        if (!lib) { puts(dlerror()); return 1; }
        int (*sum)(int) = dlsym(lib, "lib_sum"), *(*other)(void) = dlsym(lib, "lib_else");
        printf("%d %d %d\\n", sum(1), *other(), dlsym(lib, "no_such_name") == 0);
        return 0; }"""


# --- thread-local variables --------------------------------------------------

@case(differs={"lld": "doesn't allocate a TLS segment for .tls_common"})
def thread_local_common(t):
    """A TLS common needs zeroed space in each thread, even when no other TLS section exists."""
    a = t.obj("a.s", ".tls_common counter,4,32\n")
    b = t.obj("b.s", ".tls_common counter,16,4\n")
    lib = t.elf(t.ld("libcounters.so", "-shared", a, b))
    symbol = lib.dynsym("counter")
    expect((symbol["type"], symbol["size"], symbol["value"]), (STT_TLS, 16, 0), "TLS symbol")
    expect(lib.home("counter"), ".tbss")
    tls, = lib.segments(PT_TLS)
    expect((tls["p_filesz"], tls["p_memsz"], tls["p_align"]), (0, 16, 32), "TLS template")
    main = t.obj("main.c", """
        #include <pthread.h>
        #include <stdio.h>
        extern __thread int counter[4];
        void *worker(void *p) { printf("%d ", counter[3]); counter[3] = 5; return 0; }
        int main(void) {
            pthread_t id;
            counter[3] = 7;
            if (pthread_create(&id, 0, worker, 0) || pthread_join(id, 0)) return 1;
            printf("%d\\n", counter[3]);
        }""")
    for inputs in (["-L.", "-lcounters"], [a, b]):
        t.link("p", main, "-pthread", *inputs)
        t.prints("p", "0 7")


@case
def thread_local_common_in_objects(t):
    """An intermediate link must preserve the TLS type even when changing the type of ordinary commons."""
    a = t.obj("a.s", ".tls_common counter,4,16\n")
    for args in ([], ["-z", "common"], ["-z", "nocommon"]):
        if t.linker == "lld" and args:
            continue
        s = t.elf(t.ld("part.o", "-r", a, *args)).sym("counter")
        expect((s["type"], s["shndx"], s["value"]), (STT_TLS, SHN_COMMON, 16), str(args))
    if t.npkld:
        allocated = t.elf(t.ld("part.o", "-r", "-d", a))
        expect(allocated.home("counter"), ".tbss")
        expect(t.elf(t.ld("lib.so", "-shared", "part.o")).dynsym("counter")["value"], 0)
        t.file("tls.ld", "SECTIONS { .locals : { *(.tcommon) } .bss : { *(COMMON) } }")
        expect(t.elf(t.ld("p", "-Ttls.ld", a)).home("counter"), ".locals")


@case
def every_model_of_thread_locals(t):
    """Descriptors and calls of __tls_get_addr, in a library and shortened in programs."""
    for flags in (["-mtls-dialect=gnu"], ["-mtls-dialect=gnu2"], ["-mtls-dialect=gnu", "-fno-plt"]):
        for level in ("-O0", "-O2"):
            lib = t.obj("v.c", VARIABLES, "-fPIC", level, *flags)
            user = t.obj("m.c", USER, "-fPIC", level, *flags)
            t.link("libv.so", lib, "-shared")
            for kind in ("-no-pie", "-pie"):
                t.link("p", user, kind, "-L.", "-lv")
                t.prints("p", "6 6 9 10 200 1")
            for kind in FOUR_KINDS:
                t.link("p", user, lib, kind)
                t.prints("p", "6 6 9 10 200 1")


@case
def thread_locals_of_a_loaded_library(t):
    """A library that comes after the start, whose variables have no place in the initial block."""
    t.link("loader", t.obj("l.c", LOADER), "-rdynamic", "-ldl")
    big = "__thread char big[100000] = {1};\n"
    for dialect in ("gnu", "gnu2"):
        a = t.obj("v.c", big + VARIABLES, "-fPIC", "-O2", f"-mtls-dialect={dialect}")
        t.link("libv.so", a, "-shared")
        t.prints("loader", "10 100 1", "./libv.so")
        expect(sum(t.elf("libv.so").dynamic(DT_FLAGS)) & DF_STATIC_TLS, 0, "a flag for the initial block")


@case
def descriptors_in_a_library(t):
    """The loader fills in descriptors: by name, or by the offset for what is the library's own."""
    a = t.obj("v.c", VARIABLES + '__attribute__((visibility("hidden"))) __thread int hidden = 1;\n'
              "int *lib_hidden(void){ return &hidden; }", "-fPIC", "-O2", "-mtls-dialect=gnu2")
    elf = t.elf(t.link("libv.so", a, "-shared"))
    found = {(name, add) for section in (".rela.dyn", ".rela.plt")
             for _, kind, name, add in elf.relocs(section) if kind == R_X86_64_TLSDESC}
    hidden = elf.sym("hidden")["value"]
    expect(found, {("counter", 0), ("elsewhere", 0), ("absent", 0), ("", 0), ("", hidden)}, "descriptors")
    base = elf.sym("_TLS_MODULE_BASE_")
    expect((base["type"], base["value"]), (STT_TLS, 0), "_TLS_MODULE_BASE_")


@case
def descriptors_leave_nothing_in_a_program(t):
    """A program knows where its variables are, and for those of a library it needs one word."""
    user = t.obj("m.c", USER, "-fPIC", "-O2", "-mtls-dialect=gnu2")
    lib = t.obj("v.c", VARIABLES, "-fPIC", "-O2")
    t.link("libv.so", lib, "-shared")
    elf = t.elf(t.link("p", user, "-pie", "-L.", "-lv"))
    kinds = [(kind, name) for _, kind, name, _ in elf.relocs(".rela.dyn") if kind in (R_X86_64_TLSDESC, R_X86_64_TPOFF64)]
    wanted = [(R_X86_64_TPOFF64, "counter")]
    if t.linker == "bfd":  # goes this way for an exported variable of the program too
        wanted.append((R_X86_64_TPOFF64, "elsewhere"))
    expect(sorted(kinds), sorted(wanted), "relocations")


@case
def one_variable_with_both_dialects(t):
    """Objects that find the same variable in different ways agree on where it is."""
    t.link("libv.so", t.obj("a.c", "__thread int v = 4; int *old(void){ return &v; }", "-fPIC", "-mtls-dialect=gnu"),
           t.obj("b.c", "extern __thread int v; int *new(void){ return &v; }", "-fPIC", "-mtls-dialect=gnu2"),
           t.obj("c.c", "extern __thread int v; int initial(void){ return v; }", "-fPIC", "-ftls-model=initial-exec"), "-shared")
    expect(sum(t.elf("libv.so").dynamic(DT_FLAGS)) & DF_STATIC_TLS, DF_STATIC_TLS, "the flag for the initial block")
    m = t.obj("m.c", """#include <stdio.h>
        int *old(void), *new(void), initial(void);
        int main(void){ *old() += 1; printf("%d %d\\n", old() == new(), initial()); return 0; }""")
    t.link("p", m, "-L.", "-lv")
    t.prints("p", "1 5")


@case(differs={"lld": "doesn't look at the call"})
def other_code_with_a_descriptor_is_refused(t):
    """Only the instructions that the ABI names can be shortened."""
    head = ".text\n.globl _start\n_start:\n"
    tail = '\n.section .tdata,"awT",@progbits\n.globl v\nv: .long 1\n'
    load = t.obj("a.s", head + " movq 0(%rip), %rax\n .reloc .-4, R_X86_64_GOTPC32_TLSDESC, v-4\n call *v@tlscall(%rax)" + tail)
    t.refused(t.ld_try("-o", "p", load), "NPKLD-TLS-002")
    jump = t.obj("b.s", head + " leaq v@tlsdesc(%rip), %rax\n .reloc ., R_X86_64_TLSDESC_CALL, v\n jmp *(%rax)" + tail)
    t.refused(t.ld_try("-o", "p", jump), "NPKLD-TLS-002")


# --- packed relocations ------------------------------------------------------

def moved_words(elf):
    """The places in .relr.dyn, and those with a RELATIVE entry in .rela.dyn."""
    packed = []
    if elf.section_by_name(".relr.dyn"):
        at = 0
        for word, in struct.iter_unpack("<Q", elf.content(".relr.dyn")):
            if word & 1 == 0:
                packed.append(word)
                at = word + 8
                continue
            packed += [at + 8 * i for i in range(63) if word >> i + 1 & 1]
            at += 8 * 63
    return packed, [off for off, kind, _, _ in elf.relocs(".rela.dyn") if kind == R_X86_64_RELATIVE]


POINTERS = """
    #include <stdio.h>
    static int x = 4;
    int *many[300] = { &x, &x, 0, &x, [70] = &x, [150] = &x, [151] = &x, [299] = &x };
    static int *const constant[2] = { &x, &x };
    struct __attribute__((packed)) { char c; int *p; } odd = { 1, &x };
    __attribute__((aligned(2))) struct __attribute__((packed)) { short c; int *p; } even = { 1, &x };
    extern int main(void); int (*self)(void) = main;
    __attribute__((constructor)) static void early(void){ x++; }
    int main(void){
        int sum = 0;
        for (int i = 0; i < 300; i++) if (many[i]) sum += *many[i];
        printf("%d %d %d %d %d\\n", sum, *odd.p, *even.p, *constant[1], self == main);
        return 0; }"""


@case
def words_to_move_are_packed(t):
    """-z pack-relative-relocs: the same places as without it, in a fraction of the space."""
    a = t.obj("a.c", POINTERS, "-fPIC", "-O1")
    for kind in ("-pie", "-static-pie", "-shared"):
        plain = t.elf(t.link("plain", a, kind))
        expect(plain.section_by_name(".relr.dyn"), None, ".relr.dyn without the option")
        packed = t.elf(t.link("packed", a, kind, "-Wl,-z,pack-relative-relocs"))
        relr, rela = moved_words(packed)
        expect(len(set(relr)), len(relr), "places named once")
        expect(all(place % 2 == 0 for place in relr), True, "even places")
        expect(len(relr) + len(rela), len(moved_words(plain)[1]), "number of places")
        table = packed.section(".relr.dyn")
        expect(table["sh_size"] <= 8 * len(relr) // 2 + 64, True, f"{table['sh_size']} bytes are few")
        expect([packed.dynamic(tag) for tag in (DT_RELR, DT_RELRSZ, DT_RELRENT)],
               [[table["sh_addr"]], [table["sh_size"]], [8]], "dynamic tags")
        odd = packed.sym("odd")["value"] + 1
        expect(odd in rela and odd not in relr, True, "the odd one stays in .rela.dyn")
        if kind != "-shared":
            t.prints("packed", "35 5 5 5 1")


@case
def packing_needs_a_new_glibc(t):
    """An old glibc would leave the words as they are, so the program asks for one that does it."""
    a = t.obj("a.c", POINTERS, "-fPIC")
    elf = t.elf(t.link("p", a, "-pie", "-Wl,-z,pack-relative-relocs"))
    expect_in(b"GLIBC_ABI_DT_RELR\0", elf.content(".dynstr"), ".dynstr")
    t.prints("p", "35 5 5 5 1")
    elf = t.elf(t.link("p", a, "-pie", "-Wl,-z,pack-relative-relocs,-z,nopack-relative-relocs"))
    expect_not_in(b"GLIBC_ABI_DT_RELR\0", elf.content(".dynstr"), ".dynstr")
    expect(elf.section_by_name(".relr.dyn"), None, ".relr.dyn")


@case(differs={"lld": "asks for no such version"})
def descriptors_need_a_repaired_glibc(t):
    """Calls through TLS descriptors lost registers before glibc 2.40. An output that has some asks for a later one."""
    user = t.obj("user.c", 'int puts(const char *); __thread int own; int get(void) { puts("x"); return own; }',
                 "-O1", "-fPIC", "-mtls-dialect=gnu2")
    asks = lambda *args: b"GLIBC_ABI_GNU2_TLS\0" in t.elf(t.ld("p", user, *args)).content(".dynstr")
    t.obj("c.c", "int puts(const char *s) { return 0; } int other(void) { return 1; }", "-fPIC")
    names = "GLIBC_2.2.5 { global: puts; local: *; };"
    for age, more in (("old", ""), ("new", "GLIBC_ABI_GNU2_TLS { global: other; };")):
        (t.dir / age).mkdir()
        t.file("names.v", names + more)
        libc = t.ld(age + "/libc.so.6", "-shared", "c.o", "-soname", "libc.so.6", "--version-script=names.v")
        for option, expected in ((None, age == "new"), ("--gnu2-tls-tag", True), ("--no-gnu2-tls-tag", False)):
            expect(asks("-shared", libc, *([option] if option else [])), expected, f"{age} glibc with {option}")
    expect(asks(libc, "-e", "get", "--gnu2-tls-tag"), False, "a program, where no descriptor is left")


@case
def packed_words_under_a_script(t):
    """A linker script may move everything, and the table's size, which its addresses depend on, still fits."""
    a = t.obj("a.s", ".data\n.balign 8\n.globl tab\ntab:\n" + " .quad tab\n .quad 0\n" * 200 +
              ".section .late,\"aw\"\n.balign 8\n .quad tab, tab\n.text\n.globl foo\nfoo: ret\n")
    t.file("s.ld", """SECTIONS { . = 0x1000; .relr.dyn : { *(.relr.dyn) } .dynsym : { *(.dynsym) }
        .dynstr : { *(.dynstr) } .hash : { *(.hash) } .gnu.hash : { *(.gnu.hash) } .dynamic : { *(.dynamic) }
        .text : { *(.text) } .data : { . = . + SIZEOF(.relr.dyn); *(.data) } .late 0x9000 : { *(.late) } }""")
    elf = t.elf(t.ld("p.so", a, "-shared", "-Bsymbolic", "-z", "pack-relative-relocs", "-Ts.ld"))
    relr, rela = moved_words(elf)
    data = elf.section(".data")["sh_addr"] + elf.section(".relr.dyn")["sh_size"]
    data = data + 7 & ~7
    expect((sorted(relr), rela), ([data + 16 * i for i in range(200)] + [0x9000, 0x9008], []), "places")
    expect(elf.section(".relr.dyn")["sh_size"] <= 80, True, "size of the table")


@case
def words_at_odd_addresses_cannot_be_packed(t):
    """If a script puts them there, they get ordinary relocations."""
    a = t.obj("a.s", ".data\n.balign 8\n.globl tab\ntab: .quad tab, tab, foo\n.text\n.globl foo\nfoo: ret\n")
    t.file("s.ld", """SECTIONS { . = 0x1000; .dynsym : { *(.dynsym) } .dynstr : { *(.dynstr) } .hash : { *(.hash) }
        .gnu.hash : { *(.gnu.hash) } .rela.dyn : { *(.rela.dyn) } .relr.dyn : { *(.relr.dyn) } .text : { *(.text) }
        .dynamic : { *(.dynamic) } .data 0x5001 : SUBALIGN(1) { *(.data) } }""")
    elf = t.elf(t.ld("p.so", a, "-shared", "-Bsymbolic", "-z", "pack-relative-relocs", "-Ts.ld"))
    expect(moved_words(elf), ([], [0x5001, 0x5009, 0x5011]), "places")


# --- the places themselves ---------------------------------------------------

@case(differs={"bfd": "has no such options"})
def places_that_the_loader_fills(t):
    """--no-apply-dynamic-relocs leaves zeros there, except for the words that .relr.dyn only moves."""
    a = t.obj("a.c", POINTERS, "-fPIC", "-O1")
    for filled, *args in ((True, "--apply-dynamic-relocs"), (False, "--no-apply-dynamic-relocs"),
                          (False, "--no-apply-dynamic-relocs", "-z", "pack-relative-relocs")):
        elf = t.elf(t.link("p", a, "-pie", *("-Wl," + arg for arg in args)))
        word = lambda place: struct.unpack_from("<Q", elf.data, elf.vaddr_to_foff(place))[0]
        relr, rela = moved_words(elf)
        expect({word(place) != 0 for place in relr}, {True} if relr else set(), f"packed words are filled with {args}")
        expect({word(place) != 0 for place in rela}, {filled}, f"other words are filled with {args}")
        t.prints("p", "35 5 5 5 1")


# Adds up what three addresses in read-only memory lead to: 30 and what a library has.
CONSTANTS = """
.globl {main}
{main}:
 movq table(%rip), %rax
 movl (%rax), %eax
 movq table+8(%rip), %rcx
 addl (%rcx), %eax
 pushq %rax
 call *table+16(%rip)
 popq %rcx
 addl %ecx, %eax
 ret
.section .rodata
.balign 8
table: .quad own, value, function
.data
own: .long 30
"""
LIBRARY = "int value = 7; int function(void) { return 5; } "


def writes_to_constants(elf):
    """Whether the output tells the loader that it has to."""
    flag = any(flags & DF_TEXTREL for flags in elf.dynamic(DT_FLAGS))
    expect(bool(elf.dynamic(DT_TEXTREL)), flag, "DT_TEXTREL, and DF_TEXTREL in DT_FLAGS")
    return flag


@case
def addresses_in_constants(t):
    """With -z notext, the loader fills in addresses even where a program can't write."""
    lib = t.link("libv.so", "-shared", t.obj("v.c", LIBRARY, "-fPIC"))
    main = t.obj("main.s", CONSTANTS.format(main="main"))
    ways = [["-z", "notext"], ["-z", "text", "-z", "notext"], ["-z", "notext", "-z", "pack-relative-relocs"]]
    if t.linker != "lld":  # which doesn't know the other name
        ways.append(["-z", "textoff"])
    for args in ways:
        elf = t.elf(t.link("p", main, lib, "-pie", *("-Wl," + arg for arg in args)))
        expect(t.run("p").rc, 42, f"exit code with {args}")
        expect(writes_to_constants(elf), True, f"the loader has to write there with {args}")
    t.refused(t.cc_link("p", main, lib, "-pie", "-Wl,-z,notext,-z,text"), "NPKLD-REL-003", "or allow it with -z notext")
    # The same in a library.
    part = t.obj("part.s", CONSTANTS.format(main="sum"))
    elf = t.elf(t.link("libpart.so", "-shared", part, lib, "-Wl,-z,notext"))
    expect(writes_to_constants(elf), True, "the loader has to write to the library")
    t.link("q", t.obj("q.c", "int sum(void); int main(void) { return sum(); }"), "-Wl,--no-as-needed", "libpart.so", lib)
    expect(t.run("q").rc, 42, "exit code with the library")
    # Nothing changes for a program that doesn't need it.
    elf = t.elf(t.link("q", "q.o", "libpart.so", lib, "-pie", "-Wl,-z,notext"))
    if t.linker != "lld":  # which says so in any case
        expect(writes_to_constants(elf), False, "the loader has to write to a program without such addresses")


@case(differs={"bfd": "refuses a protected object all the same"})
def addresses_that_only_the_loader_can_give(t):
    """A program at a fixed address has copies of objects. With -z notext it does without them if need be."""
    lib = t.link("libv.so", "-shared", t.obj("v.c", LIBRARY, "-fPIC"))
    main = t.obj("main.s", CONSTANTS.format(main="main"))
    elf = t.elf(t.link("p", main, lib, "-no-pie", "-Wl,-z,notext,-z,nocopyreloc"))
    expect((t.run("p").rc, writes_to_constants(elf)), (42, True), "exit code without copies, writes to constants")
    t.obj("v.c", '__attribute__((visibility("protected"))) ' + LIBRARY, "-fPIC")
    t.link("libv.so", "-shared", "v.o")
    t.refused(t.cc_link("p", main, lib, "-no-pie"), "NPKLD-SYM-003")
    elf = t.elf(t.link("p", main, lib, "-no-pie", "-Wl,-z,notext"))
    expect((t.run("p").rc, writes_to_constants(elf)), (42, True), "exit code with a protected object, writes to constants")


# --- names -------------------------------------------------------------------

def sysv_hash(name):
    h = 0
    for c in name.encode():
        h = (h << 4) + c
        h ^= h >> 24 & 0xF0
        h &= 0x0FFFFFFF
    return h


def find_sysv(elf, name):
    """Look a name up in .hash as a loader does. Returns its number in .dynsym, or 0."""
    table = [w for w, in struct.iter_unpack("<I", elf.content(".hash"))]
    names = [s["name"] for s in elf.symbols(11)]
    buckets, chains = table[2:2 + table[0]], table[2 + table[0]:]
    expect(len(chains), table[1], "chains")
    expect(len(names), table[1], "symbols")
    at = buckets[sysv_hash(name) % len(buckets)]
    while at and names[at] != name:
        at = chains[at]
    return at


@case
def tables_to_find_names_with(t):
    """--hash-style: the table for GNU loaders, the one for all loaders, or both."""
    a = t.obj("a.c", "".join(f"int name_{i}(void){{ return {i}; }}\n" for i in range(200)) +
              VARIABLES + "int puts(const char *); int use(void){ return puts(\"\"); }", "-fPIC", "-O2")
    t.link("loader", t.obj("l.c", LOADER), "-rdynamic", "-ldl")
    for style, tags in (("gnu", [DT_GNU_HASH]), ("sysv", [DT_HASH]), ("both", [DT_HASH, DT_GNU_HASH])):
        elf = t.elf(t.link("libv.so", a, "-shared", f"-Wl,--hash-style={style}"))
        expect([tag for tag in (DT_HASH, DT_GNU_HASH) if elf.dynamic(tag)], tags, f"tables with {style}")
        t.prints("loader", "10 100 1", "./libv.so")
        if style == "gnu":
            continue
        expect(elf.dynamic(DT_HASH), [elf.section(".hash")["sh_addr"]], "address of .hash")
        for s in elf.symbols(11)[1:]:
            expect(find_sysv(elf, s["name"]), s["idx"], f"place of {s['name']}")
        expect(find_sysv(elf, "name_200"), 0, "a name that isn't there")
