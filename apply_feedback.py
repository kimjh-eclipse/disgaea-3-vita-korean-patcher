"""Update the verified USA 1.00 v0.1.8 archives with the v0.1.9 corrections."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import struct

import numpy as np

from build_intro import image_slot
from build_patch import encode_display_text, encode_text, font_mapping, hangul_font, replace_talk
from localize import (
    DATABASE_FIELDS, HANGUL, ORIGINAL_HASH, ROOT, database_fields, decode_lzs,
    encode_lzs, member, parse_menu, parse_talk, read_archive, replace_members, talk_pages,
)
from translate import FORMAT


START_V018 = "fde85f4d765b14ffcc7a0bfd68dc7dacedfde5aa48cb26eb27d24a54542ead50"
ANM_V018 = "c5dcfd130593b02391dc86540a9a8b36babf52fc9dd9ca264e7cc6deaf379a42"
PRINTF = re.compile(r"%[%dius]")
PERCENT = re.compile(r"%(?:[%dius]|(?=\Z))|%")
COMIC_RECT = (5, 1584, 377, 1637)
COMIC_PALETTES = (0, 1, 2, 3, 4)


def checked_read(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Unexpected input hash: {path}")
    return data


def game_percent(source, target):
    """The Vita formatter needs a full-width glyph for a literal percent sign."""
    if b"\xef\xbc\x85" not in source or b"%" not in target:
        return target
    source_text = source.decode("utf-8")
    if not PRINTF.search(source_text):
        return target
    text = target.decode("utf-8")
    if PRINTF.findall(text) != PRINTF.findall(source_text):
        raise ValueError("A translated format string changed its arguments")
    return PERCENT.sub(lambda match: "％" if match[0] == "%" else match[0], text).encode()


def update_menu(source, current, overrides, mapping):
    reference, _ = parse_menu(source)
    entries, tail = parse_menu(current)
    assert len(entries) == len(reference)
    count = 0
    for i, (original, current) in enumerate(zip(reference, entries, strict=True)):
        old = current.rstrip(b"\0")
        terminators = current[len(old):]
        if b"\0" in old or b"\0" in original.rstrip(b"\0"):
            if str(i) in overrides:
                raise ValueError(f"Binary menu entry: {i}")
            continue
        new = encode_text(overrides[str(i)], mapping) if str(i) in overrides else old
        try:
            new = game_percent(original, new)
            if str(i) in overrides and PRINTF.findall(original.decode()) != PRINTF.findall(new.decode()):
                raise ValueError("Menu format arguments changed")
        except (ValueError, UnicodeDecodeError):
            if str(i) in overrides:
                raise
            continue
        if new != old:
            entries[i] = new + terminators
            count += 1
    data = struct.pack("<H", len(entries))
    data += b"".join(struct.pack("<H", len(value)) + value for value in entries) + tail
    assert parse_menu(data) == (entries, tail)
    return data, count


def update_database(name, source, current, overrides, mapping):
    assert len(source) == len(current)
    data = bytearray(current)
    touched = set()
    count = 0
    for row, offset, start, end, _ in database_fields(source, DATABASE_FIELDS[name]):
        key = f"{row}:{offset}"
        old = current[start:current.index(0, start, end + 1)]
        new = old
        if key in overrides:
            touched.add(key)
            new = encode_text(overrides[key], mapping)
            if name in {"char.dat", "mitem.dat"} and (name != "mitem.dat" or offset == 0):
                new = encode_display_text(overrides[key], mapping)
        try:
            new = game_percent(source[start:end], new)
            if key in overrides and PRINTF.findall(source[start:end].decode()) != PRINTF.findall(new.decode()):
                raise ValueError(f"Database format arguments changed in {name} {key}")
        except (ValueError, UnicodeDecodeError):
            if key in overrides:
                raise
            continue
        if len(new) > end - start:
            if key in overrides:
                raise ValueError(f"Text exceeds original field size in {name} {key}")
            continue
        if new != old:
            data[start:end] = new.ljust(end - start, b"\0")
            count += 1
    if touched != overrides.keys():
        raise ValueError(f"Missing database fields in {name}: {overrides.keys() - touched}")
    return data, count


def update_talk(source, current, overrides, mapping):
    requested = defaultdict(dict)
    for key, value in overrides.items():
        record, page = map(int, key.split(":"))
        requested[record][page] = value.split("|")
    source_base, source_ends = parse_talk(source)
    current_base, current_ends = parse_talk(current)
    changes = {}
    for record, (start, end) in enumerate(zip(source_ends, source_ends[1:])):
        before = list(talk_pages(source[source_base + start:source_base + end]))
        choices = [i for i, page in enumerate(before) if len(page) == 1 and page[0][2] == "・Exit"]
        if record not in requested and not choices:
            continue
        after = list(talk_pages(current[current_base + current_ends[record]:current_base + current_ends[record + 1]]))
        if [len(p) for p in before] != [len(p) for p in after]:
            raise ValueError(f"Dialogue page boundaries differ in record {record}")
        pages = {i: ["・뒤로"] for i in choices} | requested.pop(record, {})
        for i, lines in pages.items():
            if FORMAT.findall(" ".join(p[2] for p in before[i])) != FORMAT.findall(" ".join(lines)):
                raise ValueError(f"Original dialogue formatting changed in {record}:{i}")
            if len(lines) > len(before[i]) or max(map(len, lines)) > 23:
                raise ValueError(f"Dialogue exceeds the available space in {record}:{i}")
            changes[record, i] = lines + ["\u3000"] * (len(before[i]) - len(lines))
    if requested:
        raise ValueError(f"Missing dialogue records: {requested.keys()}")
    return replace_talk(current, changes, mapping), len(changes)


def update_comic(data):
    table = read_archive(data)
    _, offset, _ = table["anm0101.dat"]
    comic = member(data, table, "anm0101.dat")
    image_offset, pixels, _ = image_slot(comic, 2, 3)
    palettes = np.stack([image_slot(comic, 2, n)[2] for n in COMIC_PALETTES])
    # The old patch's ink index was almost transparent in three live palettes.
    usable = np.flatnonzero(np.min(palettes[:, :, 3], axis=0) == 255)
    scores = np.max(np.sum(palettes[:, usable, :3], axis=2), axis=0)
    ink = int(usable[scores.argmin()])
    x0, y0, x1, y1 = COMIC_RECT
    updated = pixels.copy()
    region = updated[y0:y1, x0:x1]
    if set(np.unique(region)) != {1, 2} or ink in {1, 2}:
        raise ValueError("Unexpected comic lettering pixels")
    region[region == 2] = ink
    start = offset + image_offset
    output = data[:start] + updated.tobytes() + data[start + pixels.size:]
    assert read_archive(output) == table and len(data) == len(output)
    return output, ink


def build(args):
    overrides = json.loads((ROOT / "feedback-0.1.9-ko.json").read_text(encoding="utf-8"))
    base = checked_read(args.start, START_V018)
    original = checked_read(args.original_start, ORIGINAL_HASH)
    animation = checked_read(args.animation, ANM_V018)
    table = read_archive(base)
    original_table = read_archive(original)
    zipped_db = member(base, table, "database.lzs")
    database = decode_lzs(zipped_db)
    db_table = read_archive(database)
    orig_db = decode_lzs(member(original, original_table, "database.lzs"))
    orig_db_table = read_archive(orig_db)
    pinned = json.loads(args.font_map.read_text(encoding="utf-8"))
    requested = Counter(HANGUL.findall(json.dumps(overrides, ensure_ascii=False) + "뒤로"))
    # Keep every previously assigned cell and avoid the original kanji in the text tables.
    retained = set((orig_db + member(original, original_table, "talk.dat")).decode("utf-8", "ignore"))
    mapping = font_mapping(member(base, table, "font.ffm"), requested, retained, pinned)
    additional = {char: value for char, value in mapping.items() if char not in pinned}
    edits = {}
    if additional:
        font = member(base, table, "font.txp")
        edits["font.txp"] = hangul_font(font, additional, args.font)
        zipped_font = member(base, table, "font.lzs")
        edits["font.lzs"] = encode_lzs(zipped_font, hangul_font(decode_lzs(zipped_font), additional, args.font))
        zipped_textures = member(base, table, "texture.lzs")
        textures = decode_lzs(zipped_textures)
        _, offset, size = read_archive(textures)["font.txp"]
        if font != textures[offset:offset + size]:
            raise ValueError("Unexpected nested font")
        edits["texture.lzs"] = encode_lzs(zipped_textures, textures[:offset] + edits["font.txp"] + textures[offset + size:])

    name = "INPROGRAMTXTDB.dat"
    menu, menu_count = update_menu(member(orig_db, orig_db_table, name), member(database, db_table, name),
                                   overrides["menu"], mapping)
    db_edits = {name: menu}
    counts = {}
    for name in DATABASE_FIELDS:
        data = member(database, db_table, name)
        updated, count = update_database(name, member(orig_db, orig_db_table, name), data,
                                         overrides["database"].get(name, {}), mapping)
        if count:
            db_edits[name] = updated
            counts[name] = count
    edits["database.lzs"] = encode_lzs(zipped_db, replace_members(database, db_table, db_edits, 2048))
    edits["talk.dat"], talk_count = update_talk(member(original, original_table, "talk.dat"),
                                                member(base, table, "talk.dat"), overrides["talk"], mapping)
    start = replace_members(base, table, edits, 2048)
    start_table = read_archive(start)
    for name in table:
        assert member(start, start_table, name) == edits.get(name, member(base, table, name))
    anm, ink = update_comic(animation)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "START.dat").write_bytes(start)
    (args.output / "ANM.dat").write_bytes(anm)
    (args.output / "save-font-map.json").write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n",
                                                   encoding="utf-8")
    print(json.dumps({"menu": menu_count, "talk": talk_count, "database": counts,
                      "added_glyphs": sorted(additional), "comic_ink": ink}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("original-start", "start", "animation", "font-map", "font", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    build(parser.parse_args())
