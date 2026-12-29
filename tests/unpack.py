#!/usr/bin/env python3
"""AT-29: compressed sections, in the inputs and in the output (doc 04 section 3).

    python3 tests/unpack.py [--objects N] [--damaged N] [--workers N]

Every object has 60 sections of random contents, each compressed by zlib or Zstandard at
another level, with another strategy and in other pieces. The output has to hold what
went in, and also what comes out of the output with --compress-debug-sections, once for
each format. Then the packed data is damaged: npkld has to refuse it with NPKLD-ELF-007,
or to accept it where the data has no checksum that could tell, and nothing else.
"""

import argparse
import collections
from concurrent.futures import ProcessPoolExecutor
import os
import pathlib
import random
import struct
import subprocess
import sys
import tempfile
import zlib

from tool_paths import NPKLD

try:
    from compression import zstd
except ImportError:
    zstd = None  # it came with Python 3.14

SHF_ALLOC, SHF_EXECINSTR, SHF_COMPRESSED = 2, 4, 0x800
SECTIONS = 60
DAMAGED_PER_TASK = 250


def make_object(sections):
    """An object with one PROGBITS section for each (name, flags, contents)."""
    names, headers, body = b"\0", [bytes(64)], bytearray(64)

    def add(name, kind, flags, data, align=1, link=0, info=0, entry=0):
        nonlocal names
        body.extend(bytes(-len(body) % align))
        headers.append(struct.pack("<IIQQQQIIQQ", len(names), kind, flags, 0, len(body), len(data),
                                   link, info, align, entry))
        names += name.encode() + b"\0"
        body.extend(data)

    for name, flags, data in sections:
        add(name, 1, flags, data)
    add(".note.GNU-stack", 1, 0, b"")
    add(".symtab", 2, 0, bytes(24), 8, link=len(headers) + 1, info=1, entry=24)
    add(".strtab", 3, 0, b"\0")
    add(".shstrtab", 3, 0, names + b".shstrtab\0")
    body.extend(bytes(-len(body) % 8))
    body[:64] = struct.pack("<16sHHIQQQIHHHHHH", b"\x7fELF\x02\x01\x01", 1, 62, 1, 0, 0, len(body), 0,
                            64, 0, 0, 64, len(headers), len(headers) - 1)
    return bytes(body) + b"".join(headers)


def sections_of(path):
    """The flags, the place, the alignment and the contents of every section, by name."""
    data = pathlib.Path(path).read_bytes()
    table = struct.unpack_from("<Q", data, 40)[0]
    count, names = struct.unpack_from("<HH", data, 60)
    rows = [struct.unpack_from("<IIQQQQIIQQ", data, table + 64 * i) for i in range(count)]
    start = rows[names][4]
    found = {}
    for name, kind, flags, _, offset, size, _, _, align, _ in rows:
        text = data[start + name:data.index(b"\0", start + name)].decode()
        found[text] = flags, offset, align, b"" if kind == 8 else data[offset:offset + size]
    return found


def random_size(rng):
    """How long a section is: often just about where the formats change something."""
    if rng.random() < 0.004:
        return rng.randrange(1000000, 3000000)  # more than npkld looks back
    return rng.choice((0, 1, 2, 5, 40, 100, 200, 300, 4000, 70000, 131072, 131073, 262144, 300000, rng.randrange(400000)))


def sample(rng, size):
    """Contents that make a compressor use all it has."""
    if size > 400000:  # pieces of what came before, from anywhere
        out = bytearray(rng.randbytes(200000))
        while len(out) < size:
            start = rng.randrange(len(out))
            out += out[start:start + rng.randrange(5, 70000)] + rng.randbytes(rng.randrange(4))
        return bytes(out[:size])
    kind = rng.randrange(10)
    if kind == 0:
        return rng.randbytes(size)
    if kind == 1:
        return bytes([rng.randrange(256)]) * size
    if kind == 2:
        return bytes(rng.choice(b"ab") for _ in range(size))
    if kind == 3:
        words = [rng.randbytes(rng.randrange(1, 12)) for _ in range(rng.randrange(2, 300))]
        out = bytearray()
        while len(out) < size:
            out += rng.choice(words)
        return bytes(out[:size])
    if kind == 4:
        line = b"int main(void) { return %d; }\n" % rng.randrange(99)
        return (line * (size // len(line) + 1))[:size]
    if kind == 5:  # records, as in tables
        return b"".join(struct.pack("<IHB", rng.randrange(1 << 20), rng.randrange(300), rng.randrange(4))
                        for _ in range(size // 7 + 1))[:size]
    if kind == 6:  # few symbols are frequent: long codes for the others
        return bytes(min(255, int(rng.expovariate(0.15))) for _ in range(size))
    if kind == 7:  # nothing new but one byte between pieces of what came before
        pieces = rng.randbytes(20000)
        out = bytearray(pieces)
        while len(out) < size:
            start = rng.randrange(19000)
            out += b"\0" + pieces[start:start + rng.randrange(6, 60)]
        return bytes(out[:size])
    if kind == 8:  # as many repeats as possible: words from two lists in turn, so from two distances
        out = bytearray(rng.randbytes(255 * 8))
        for back in (255 * 8, 254 * 8):
            out += out[-back:200 - back]
        lists = [[bytes([first]) + rng.randbytes(3) for first in rng.sample(range(256), n)] for n in (255, 254)]
        out += b"".join(lists[0][i % 255] + lists[1][i % 254] for i in range(size // 8 + 1))
        return bytes(out[:size])
    block = rng.randbytes(min(size, 40000) or 1)  # copies from far back
    return ((block + bytes(rng.randrange(60000)) + block) * (size // len(block) + 1))[:size]


def pack_zlib(rng, data):
    level, strategy, memory = rng.randrange(-1, 10), rng.randrange(5), rng.randrange(1, 10)
    packer = zlib.compressobj(level, zlib.DEFLATED, rng.randrange(9, 16), memory, strategy)
    out = b""
    if rng.random() < 0.4:
        cut = rng.randrange(len(data) + 1)
        flush = rng.choice((zlib.Z_SYNC_FLUSH, zlib.Z_FULL_FLUSH, zlib.Z_PARTIAL_FLUSH, zlib.Z_BLOCK))
        out = packer.compress(data[:cut]) + packer.flush(flush)
        data = data[cut:]
    return f"zlib, level {level}, strategy {strategy}, memory {memory}", out + packer.compress(data) + packer.flush()


def pack_zstd(rng, data):
    option = zstd.CompressionParameter
    options = {option.compression_level: rng.choice((-5, -1, 1, 2, 3, 5, 7, 9, 12, 15, 17, 19))}
    for chance, name, values in ((0.5, option.checksum_flag, (1, 2)), (0.3, option.content_size_flag, (0, 1)),
                                 (0.3, option.strategy, (1, 10)), (0.3, option.window_log, (10, 20)),
                                 (0.3, option.min_match, (3, 8)), (0.3, option.target_length, (0, 4096)),
                                 (0.2, option.enable_long_distance_matching, (1, 2))):
        if rng.random() < chance:
            options[name] = rng.randrange(*values)
    packer = zstd.ZstdCompressor(options=options)
    whole, block = zstd.ZstdCompressor.FLUSH_FRAME, zstd.ZstdCompressor.FLUSH_BLOCK
    how = rng.random()
    if how < 0.5:
        out = packer.compress(data, whole)
    else:  # in two blocks, or in two frames, or with a frame of something else between them
        cut = rng.randrange(len(data) + 1)
        out = packer.compress(data[:cut], block if how < 0.8 else whole)
        if how > 0.9:
            out += struct.pack("<II", 0x184D2A50 + rng.randrange(16), 5) + b"other"
        out += packer.compress(data[cut:], whole)
    return "Zstandard, " + ", ".join(f"{k.name}={v}" for k, v in options.items()), out


def pack(rng, data):
    """How it was compressed, and the contents of the section with its header."""
    method = 1 if zstd is None or rng.random() < 0.5 else 2
    how, out = (pack_zlib if method == 1 else pack_zstd)(rng, data)
    return how, struct.pack("<IIQQ", method, 0, len(data), 1) + out


def write_object(path, sections):
    path.write_bytes(make_object([(".text", SHF_ALLOC | SHF_EXECINSTR, b"\xc3")] + sections))


def link(source, output, *options):
    return subprocess.run([NPKLD, "-e", "0", *options, "-o", output, source], capture_output=True, text=True, timeout=60)


def what_is_wrong(section, data, method):
    """What's wrong with a section of the output that has to hold `data`, or None. `method` is
    the number of the format that debug sections are compressed in, or 0."""
    flags, offset, align, found = section
    if not flags & SHF_COMPRESSED:
        if found != data:
            return "other contents"
        easy = method and len(zlib.compress(data, 1)) < 0.9 * len(data) - 100
        return "could be shorter" if easy else None
    kind, zero, size, own_align = struct.unpack_from("<IIQQ", found)
    if (kind, zero, size, own_align, align, offset % 8) != (method, 0, len(data), 1, 8, 0):
        return f"wrong header: {kind}, {zero}, {size}, {own_align}; aligned to {align}, at {offset}"
    if len(found) >= len(data):
        return "not shorter than before"
    try:
        if kind == 1:
            unpacker = zlib.decompressobj()
            unpacked = unpacker.decompress(found[24:]) + unpacker.flush()
            whole = unpacker.eof and not unpacker.unused_data
        else:
            unpacker = zstd.ZstdDecompressor()
            unpacked = unpacker.decompress(found[24:])
            whole = unpacker.eof and not unpacker.unused_data
    except (zlib.error, zstd.ZstdError if zstd else zlib.error) as error:
        return f"can't be unpacked: {error}"
    return None if whole and unpacked == data else "other contents once it's unpacked"


def whole_object(task):
    """Link one object with intact sections in all ways. Returns what's wrong."""
    seed, folder = task
    rng = random.Random(seed)
    wanted, sections = {}, []
    for i in range(SECTIONS):
        data = sample(rng, random_size(rng))
        how, packed = pack(rng, data)
        wanted[f".debug_{i}"] = how, data
        sections.append((f".debug_{i}", SHF_COMPRESSED, packed))
    source, output = pathlib.Path(folder, f"whole{seed}.o"), pathlib.Path(folder, f"whole{seed}")
    write_object(source, sections)
    wrong = []
    for method, form in enumerate(("none", "zlib", "zstd") if zstd else ("none", "zlib")):
        r = link(source, output, f"--compress-debug-sections={form}")
        if r.returncode != 0:
            wrong.append(f"object {seed} to {form}: exit code {r.returncode}: {r.stderr.strip()[:300]}")
            continue
        found = sections_of(output)
        for name, (how, data) in wanted.items():
            fault = what_is_wrong(found[name], data, method) if name in found else "it's missing"
            if fault:
                wrong.append(f"object {seed} to {form}, {name}, {len(data)} bytes, from {how}: {fault}")
        output.unlink()
    source.unlink()
    return wrong


def damage(rng, packed, size):
    data = bytearray(packed)
    kind = rng.randrange(6)
    if kind == 0 and len(data) > 24:
        for _ in range(rng.randrange(1, 4)):
            data[rng.randrange(24, len(data))] ^= 1 << rng.randrange(8)
    elif kind == 1:
        del data[rng.randrange(24, len(data) + 1):]
    elif kind == 2 and len(data) > 24:  # where the tables of the codes are
        for _ in range(rng.randrange(1, 9)):
            data[rng.randrange(24, min(len(data), 64))] = rng.randrange(256)
    elif kind == 3:
        data[rng.randrange(len(data))] ^= 1 << rng.randrange(8)
    elif kind == 4:
        data += rng.randbytes(rng.randrange(1, 40))
    else:
        wrong = rng.choice((0, size + 1, max(0, size - 1), 1 << 31, 1 << 40, 1 << 47, (1 << 64) - 1))
        struct.pack_into("<Q", data, 8, wrong)
    return bytes(data)


def damaged_objects(task):
    """Link objects with one damaged section each. Returns what happened and what's wrong."""
    seed, folder = task
    rng = random.Random(1_000_000 + seed)
    seen, wrong = collections.Counter(), []
    source, output = pathlib.Path(folder, f"damaged{seed}.o"), pathlib.Path(folder, f"damaged{seed}")
    for i in range(DAMAGED_PER_TASK):
        data = sample(rng, rng.choice((0, 1, 40, 300, 4000, 20000)))
        how, packed = pack(rng, data)
        write_object(source, [(".debug_x", SHF_COMPRESSED, damage(rng, packed, len(data)))])
        r = link(source, output)
        if r.returncode == 0:
            seen["accepted"] += 1
        elif r.returncode == 1 and "NPKLD-ELF-007" in r.stderr:
            seen["refused"] += 1
        else:
            wrong.append(f"damaged {seed}/{i}, {how}: exit code {r.returncode}: {r.stderr.strip()[:200]}")
    return seen, wrong


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--objects", type=int, default=200)
    parser.add_argument("--damaged", type=int, default=10000)
    parser.add_argument("--workers", type=int, default=min(16, os.cpu_count() or 4))
    args = parser.parse_args()
    if zstd is None:
        print("this Python has no module compression.zstd, so only zlib is tested")
    seen, wrong = collections.Counter(), []
    tasks = -(-args.damaged // DAMAGED_PER_TASK)
    with tempfile.TemporaryDirectory() as folder, ProcessPoolExecutor(args.workers) as pool:
        for found in pool.map(whole_object, ((seed, folder) for seed in range(args.objects))):
            wrong += found
        for counts, found in pool.map(damaged_objects, ((seed, folder) for seed in range(tasks))):
            seen += counts
            wrong += found
    if wrong:
        print(f"AT-29 FAIL: {len(wrong)} wrong, the first of them:", *wrong[:10], sep="\n  ")
        sys.exit(1)
    print(f"AT-29 pass: {args.objects * SECTIONS} sections unpacked, and packed again in "
          f"{2 if zstd else 1} formats; of {tasks * DAMAGED_PER_TASK} damaged ones "
          f"{seen['refused']} refused, {seen['accepted']} accepted")


if __name__ == "__main__":
    main()
