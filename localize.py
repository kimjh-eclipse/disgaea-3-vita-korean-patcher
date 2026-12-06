"""Extract and rebuild the USA 1.00 menu and dialogue archives."""

import argparse
import hashlib
import json
import re
import struct
from collections import Counter
from pathlib import Path

ORIGINAL_HASH = "f1c474abc8a3a75ae992e5dcfd652282973a0626768ebd8cd898dad8c66f4627"
ROOT = Path(__file__).resolve().parent
GAME = ROOT / "input" / "Data" / "START.dat"
ENTRY = struct.Struct("<32sIII")
TALK_RECORD_SIZE = 56
LETTER = re.compile(r"[A-Za-z]{2}")
TEXT = re.compile(
    rb"(?<=\x01)((?:[\x20-\x7e]|[\xc2-\xdf][\x80-\xbf]|"
    rb"[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3})+)(?=\x00)"
)
HALF_WIDTH = str.maketrans({**{i + 0xFEE0: i for i in range(0x21, 0x7F)}, 0x3000: 32})
HANGUL = re.compile(r"[가-힣]")
DATABASE_FIELDS = {
    "char.dat": (438, 528),
    "nameplate.dat": (1,),
    "mitem.dat": (0, 90),
    "mskill.dat": (76, 136),
    "magic.dat": (132, 388, 448),
    "dungeon.dat": (84,),
    "charhelp.dat": (0, 128, 256),
    "zukan.dat": (2, 54, 204, 354, 504, 654, 804, 954, 1104),
    "HABIT.dat": (0, 60),
    "committee.dat": (8, 68, 131, 296, 461),
    "WISH.dat": (12, 108),
    "music.dat": (64,),
    "pirate.dat": (0,),
}
DATABASE_TEST = re.compile(r"^(?:test\s*)+$", re.IGNORECASE)


def read_archive(data):
    if data[:12] != b"NISPACK\x00\x00\x00\x00\x00":
        raise ValueError("Not a little-endian NISPACK archive")
    count = struct.unpack_from("<I", data, 12)[0]
    members = {}
    for i in range(count):
        pos = 16 + i * ENTRY.size
        name, offset, size, _ = ENTRY.unpack_from(data, pos)
        name = name.split(b"\x00", 1)[0].decode("cp932")
        if name in members or offset < 16 + count * ENTRY.size or offset + size > len(data):
            raise ValueError(f"Invalid archive member {name}")
        members[name] = (pos, offset, size)
    return members


def member(data, table, name):
    _, offset, length = table[name]
    return data[offset:offset + length]


def replace_members(data, members, changes, alignment):
    """Keep the original table order and member flags."""
    if not changes:
        return data
    first = min(offset for _, offset, _ in members.values())
    result = bytearray(data[:first])
    for name, (pos, offset, size) in sorted(members.items(), key=lambda item: item[1][1]):
        result.extend(b"\x00" * (-len(result) % alignment))
        content = changes.get(name, data[offset:offset + size])
        struct.pack_into("<II", result, pos + 32, len(result), len(content))
        result.extend(content)
    return bytes(result)


def decode_lzs(data):
    size, packed_size, marker = struct.unpack_from("<IIB", data, 4)
    if packed_size + 4 != len(data):
        raise ValueError("Invalid NIS LZS size")
    out = bytearray()
    i = 16
    while len(out) < size:
        value = data[i]
        i += 1
        if value != marker:
            out.append(value)
            continue
        distance = data[i]
        i += 1
        if distance == marker:
            out.append(marker)
            continue
        distance -= distance > marker
        length = data[i]
        i += 1
        if not 0 < distance <= len(out) or not length:
            raise ValueError("Invalid NIS LZS backreference")
        if length <= distance:
            start = len(out) - distance
            out.extend(out[start:start + length])
        else:
            pattern = bytes(out[-distance:])
            out.extend((pattern * ((length + distance - 1) // distance))[:length])
    if len(out) != size or i != len(data):
        raise ValueError("NIS LZS stream length mismatch")
    return bytes(out)


def encode_lzs(original, data):
    marker = original[12]
    out = bytearray()
    last = {}
    i = 0
    while i < len(data):
        key = data[i:i + 3]
        best_length, best_distance = 0, 0
        if len(key) == 3:
            recent = last.get(key, -1)
            # All three shipped archives keep source and destination disjoint.
            # The earliest hit lets runs reuse a larger, disjoint source range.
            far = data.find(key, max(0, i - 254), max(0, i - 1))
            for prior in (recent, far):
                distance = i - prior
                if prior < 0 or not 4 <= distance <= 254:
                    continue
                length = 3
                limit = min(distance, len(data) - i)
                while length < limit and data[prior + length] == data[i + length]:
                    length += 1
                if length > best_length:
                    best_length, best_distance = length, distance
        if best_length >= 4:
            out.extend((marker, best_distance + (best_distance >= marker), best_length))
            for at in range(i, i + best_length):
                last[data[at:at + 3]] = at
            i += best_length
            continue
        last[key] = i
        out.append(data[i])
        if data[i] == marker:
            out.append(marker)
        i += 1
    packed = original[:4] + struct.pack("<IIB", len(data), len(out) + 12, marker)
    packed += original[13:16] + out
    if decode_lzs(packed) != data:
        raise ValueError("NIS LZS round trip failed")
    return packed


def parse_menu(data):
    count = struct.unpack_from("<H", data)[0]
    pos = 2
    values = []
    for _ in range(count):
        size = struct.unpack_from("<H", data, pos)[0]
        values.append(data[pos + 2:pos + 2 + size])
        pos += 2 + size
    if pos > len(data) or data[pos:].strip(b"\x00"):
        raise ValueError("Invalid menu table tail")
    return values, data[pos:]


def parse_talk(data):
    count, count_copy = struct.unpack_from("<II", data)
    base = 8 + count * TALK_RECORD_SIZE
    offsets = [struct.unpack_from("<I", data, 8 + TALK_RECORD_SIZE * i)[0] for i in range(count)]
    offsets.append(len(data) - base)
    if count != count_copy or offsets[0] or offsets != sorted(offsets):
        raise ValueError("Invalid dialogue table offsets")
    return base, offsets


def normalize(text):
    return text.translate(HALF_WIDTH).replace("’", "'").replace("“", '"').replace("”", '"')


def database_fields(data, offsets):
    count, count_copy = struct.unpack_from("<II", data)
    stride, remainder = divmod(len(data) - 8, count)
    if count != count_copy or remainder or offsets[-1] >= stride:
        raise ValueError("Invalid fixed-record database member")
    for row in range(count):
        start = 8 + row * stride
        for offset, limit in zip(offsets, (*offsets[1:], stride)):
            position = start + offset
            end = data.find(b"\x00", position, start + limit)
            if end <= position:
                continue
            raw = data[position:end]
            try:
                text = normalize(raw.decode("utf-8"))
            except UnicodeDecodeError:
                continue
            if any(ord(character) < 0x20 for character in text):
                continue
            if LETTER.search(text) and not DATABASE_TEST.fullmatch(text):
                yield row, offset, position, end, text


def talk_pages(record):
    group = []
    for match in TEXT.finditer(record):
        try:
            line = normalize(match[1].decode("utf-8"))
        except UnicodeDecodeError:
            continue
        item = (match.start(), match.end(), line)
        if group and record[group[-1][1]:item[0]] != b"\x00\x00\x00\x01":
            yield group
            group = []
        group.append(item)
    if group:
        yield group


def read_game(path):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != ORIGINAL_HASH:
        raise ValueError("Expected the unmodified USA 1.00 START.dat")
    table = read_archive(data)
    database = decode_lzs(member(data, table, "database.lzs"))
    database_table = read_archive(database)
    return data, table, database, database_table


def extract(path, output, database_only=False):
    data, table, database, database_table = read_game(path)
    rows = []
    if database_only:
        for name, positions in DATABASE_FIELDS.items():
            original = member(database, database_table, name)
            for row, offset, _, _, text in database_fields(original, positions):
                rows.append({"id": f"db:{name}:{row}:{offset}", "text": text})
        write_catalog(output, rows)
        return
    values, _ = parse_menu(member(database, database_table, "INPROGRAMTXTDB.dat"))
    for index, raw in enumerate(values):
        body = raw.rstrip(b"\x00")
        if b"\x00" in body:
            continue
        try:
            text = normalize(body.decode("utf-8"))
        except UnicodeDecodeError:
            continue
        if LETTER.search(text):
            rows.append({"id": f"menu:{index}", "text": text})
    talk = member(data, table, "talk.dat")
    base, offsets = parse_talk(talk)
    for index, (start, end) in enumerate(zip(offsets, offsets[1:])):
        record = talk[base + start:base + end]
        for page, group in enumerate(talk_pages(record)):
            text = " ".join(line for _, _, line in group)
            if LETTER.search(text):
                rows.append({"id": f"talk:{index}:{page}", "text": text, "lines": len(group)})
    write_catalog(output, rows)


def write_catalog(output, rows):
    with output.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(Counter(row["id"].split(":")[0] for row in rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("extract", "extract-database"))
    parser.add_argument("--source", type=Path, default=GAME)
    parser.add_argument("--catalog", type=Path, default=ROOT / "catalog.local.jsonl")
    args = parser.parse_args()
    extract(args.source, args.catalog, database_only=args.mode == "extract-database")


if __name__ == "__main__":
    main()
