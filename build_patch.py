"""Build a Korean preview START.dat from the original USA data."""

import argparse
import hashlib
import json
import re
import struct
import textwrap
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from localize import (
    DATABASE_FIELDS, GAME, HALF_WIDTH, HANGUL, ROOT, TALK_RECORD_SIZE, database_fields,
    decode_lzs, encode_lzs, member,
    normalize, parse_menu, parse_talk, read_archive, read_game, replace_members, talk_pages,
)
from translate import EXACT, FORMAT, read_jsonl, source_parts


FULL_WIDTH = {narrow: wide for wide, narrow in HALF_WIDTH.items()}
FULL_WIDTH[ord("'")] = ord("’")
WEAPON_TYPES = {
    "Fist": "격투", "Sword": "검", "Spear": "창", "Bow": "활", "Gun": "총",
    "Axe": "도끼", "Staff": "지팡이", "Monster": "마물", "None": "없음",
}
DISPLAY_ROWS = {
    17, 18, 19, 23, 272, 273, 289, *range(359, 366), 424, 515, 843,
    *range(872, 876), 909, 945, *range(1117, 1125), *range(1143, 1148),
    *range(1152, 1158), 2126,
}
SYSTEM_SAVE_ROWS = {*range(2150, 2157), *range(2162, 2181)}


def translated(text, cache):
    parts = source_parts(text)
    output = []
    for index, part in enumerate(parts):
        if index % 2 or not part.strip():
            output.append(part)
            continue
        key = part.strip()
        answer = cache.get(key, EXACT.get(key.casefold(), key))
        before = part[:len(part) - len(part.lstrip())]
        after = part[len(part.rstrip()):]
        output.append(before + answer + after)
    result = "".join(output)
    if not HANGUL.search(result) or FORMAT.findall(text) != FORMAT.findall(result):
        return None
    return result


def dialogue_lines(text, count):
    # Story dialogue has roughly 610 pixels of usable width at 960px.
    # The game's fixed 24-pixel glyph advance also applies to spaces.
    text = text.replace("...", "…")
    width = 23
    if "\n" in text:
        lines = text.splitlines()
        if len(lines) > count or any(len(line) > width for line in lines):
            return None
        return lines + ["\u3000"] * (count - len(lines))
    if count == 1:
        return [text] if len(text) <= width else None
    if len(text) <= width:
        return [text] + ["\u3000"] * (count - 1)
    lines = textwrap.wrap(text, width=width, break_long_words=False, break_on_hyphens=False)
    if len(lines) > count or any(len(line) > width for line in lines):
        return None
    return lines + ["\u3000"] * (count - len(lines))


def collect(catalog, cache_file, database_catalog, database_cache, mode):
    rows = read_jsonl(catalog)
    cache = {row["text"]: row["ko"] for row in read_jsonl(cache_file)}
    fixed_menu = json.loads((ROOT / "menu-ko.json").read_text(encoding="utf-8"))
    fixed_talk = json.loads((ROOT / "talk-ko.json").read_text(encoding="utf-8"))
    menu = {}
    talk = {}
    database = defaultdict(dict)
    for row in rows:
        category, *index = row["id"].split(":")
        if category == "menu":
            override = fixed_menu.get(index[0])
            value = override or (translated(row["text"], cache) if mode != "manual" else None)
            if value:
                menu[int(index[0])] = value
        elif mode == "full":
            override = fixed_talk.get(":".join(index))
            value = override or translated(row["text"], cache)
            checked = value.replace("\n", " ") if override else value
            if value and FORMAT.findall(row["text"]) != FORMAT.findall(checked):
                continue
            lines = dialogue_lines(value, row["lines"]) if value else None
            if lines:
                talk[tuple(map(int, index))] = lines
    if mode == "full":
        fixed_db = json.loads((ROOT / "db-ko.json").read_text(encoding="utf-8"))
        db_cache = {row["text"]: row["ko"] for row in read_jsonl(database_cache)}
        for row in read_jsonl(database_catalog):
            _, name, index, offset = row["id"].split(":")
            overrides = fixed_db.get(name, {})
            override = overrides.get(f"{index}:{offset}", overrides.get(row["text"]))
            value = translated(row["text"], db_cache)
            if name == "mitem.dat" and offset == "0" and value and ("⁇" in value or "�" in value):
                value = None
            if name == "charhelp.dat" and row["text"].startswith("Weapon Forte: "):
                weapons = row["text"].removeprefix("Weapon Forte: ").split(", ")
                value = "특기 무기: " + ", ".join(WEAPON_TYPES[weapon] for weapon in weapons)
            if name == "charhelp.dat" and row["text"].startswith("Magichange Type: "):
                weapon = row["text"].removeprefix("Magichange Type: ")
                if weapon in WEAPON_TYPES:
                    value = "마체인지: " + WEAPON_TYPES[weapon]
            if not override and name == "mitem.dat" and offset == "90":
                label, sep, description = row["text"].partition(":")
                if sep and label.startswith("Wpn-"):
                    weapon = label.removeprefix("Wpn-").strip()
                    if "(" in weapon:
                        weapon = weapon.rsplit("(", 1)[-1].rstrip(")")
                    if weapon in WEAPON_TYPES:
                        body = value or description.strip()
                        if re.match(r"^Wpn-", body, re.I):
                            body = body.partition(":")[-1].strip()
                        value = f"{WEAPON_TYPES[weapon]}: {body}"
            value = override or value
            if value:
                database[name][(int(index), int(offset))] = value
    for index, value in fixed_menu.items():
        menu.setdefault(int(index), value)
    return menu, talk, database


def font_mapping(table, character_counts, retained, pinned):
    lookup = struct.unpack_from("<" + "H" * ((len(table) - 16) // 2), table, 16)
    candidates = {}
    for codepoint in range(0x4E00, 0xA000):
        character = chr(codepoint)
        if character in retained:
            continue
        try:
            first, second = character.encode("cp932")
        except (UnicodeEncodeError, ValueError):
            continue
        lead = first - (0x81 if first <= 0x9F else 0xC1)
        index = 95 + lead * 192 + second - 0x40
        if not 0 <= index < len(lookup):
            continue
        tile = lookup[index]
        if tile >= 620:
            candidates.setdefault(tile, character)
    occupied = {tile for _, tile in pinned.values()}
    glyphs = sorted(((tile, token) for tile, token in candidates.items() if tile not in occupied),
                    reverse=True)
    additional = character_counts.copy()
    for character in pinned:
        additional.pop(character, None)
    if len(additional) > len(glyphs):
        raise ValueError(f"{len(additional)} new Hangul glyphs exceed {len(glyphs)} free font slots")
    return pinned | {
        hangul: (token, tile)
        for (hangul, _), (tile, token) in zip(additional.most_common(), glyphs)
    }


def hangul_font(source, mapping, font_path):
    width, height, colors, _, palette_width, palettes, tiled, _ = struct.unpack_from("<8H", source)
    if colors != 256 or palette_width != 256 or palettes != 1 or not tiled or width % 16 or height % 8:
        raise ValueError("Unexpected font texture format")
    palette_end = 16 + 4 * colors
    data = bytearray(source)
    closest = bytes(
        min(range(colors), key=lambda index: (
            abs(source[16 + 4 * index + 3] - alpha), index,
        ))
        for alpha in range(256)
    )
    font = ImageFont.truetype(str(font_path), 23)
    columns = width // 24
    for character, (_, index) in mapping.items():
        x, y = (index % columns) * 24, (index // columns) * 24
        if y + 24 > height:
            raise ValueError("Glyph outside the font texture")
        glyph = Image.new("L", (24, 24))
        draw = ImageDraw.Draw(glyph)
        left, top, right, bottom = draw.textbbox((0, 0), character, font=font)
        draw.text(((24 - right + left) // 2 - left, (24 - bottom + top) // 2 - top),
                  character, 255, font=font)
        pixels = glyph.tobytes().translate(closest)
        for yi in range(24):
            for xi in range(24):
                px, py = x + xi, y + yi
                offset = ((py // 8) * (width // 16) + px // 16) * 128
                offset += (py % 8) * 16 + px % 16
                data[palette_end + offset] = pixels[yi * 24 + xi]
    return bytes(data)


def encode_text(text, mapping):
    return "".join(mapping.get(character, (character, None))[0] for character in text).encode("utf-8")


def encode_display_text(text, mapping):
    # Option and dialogue text use full-width Latin and punctuation in the USA data.
    # Leave formatting placeholders and game control sequences in their original form.
    text = "".join(part if index % 2 else part.translate(FULL_WIDTH)
                   for index, part in enumerate(FORMAT.split(text)))
    return encode_text(text, mapping)


def replace_menu(original, menu, mapping):
    records, tail = parse_menu(original)
    for index, text in menu.items():
        raw = records[index]
        nul = len(raw) - len(raw.rstrip(b"\x00"))
        if index in SYSTEM_SAVE_ROWS:
            encoded = text.encode("utf-8")
        elif 76 <= index <= 185 or index in DISPLAY_ROWS:
            encoded = encode_display_text(text, mapping)
        else:
            encoded = encode_text(text, mapping)
        records[index] = encoded + b"\x00" * nul
    out = struct.pack("<H", len(records))
    out += b"".join(struct.pack("<H", len(value)) + value for value in records) + tail
    assert parse_menu(out) == (records, tail)
    return out


def replace_talk(original, pages, mapping):
    base, offsets = parse_talk(original)
    out = bytearray(original[:base])
    for index, (start, end) in enumerate(zip(offsets, offsets[1:])):
        struct.pack_into("<I", out, 8 + index * TALK_RECORD_SIZE, len(out) - base)
        record = original[base + start:base + end]
        cursor = 0
        for page, group in enumerate(talk_pages(record)):
            lines = pages.get((index, page))
            if not lines:
                continue
            source_tags = FORMAT.findall(" ".join(text for _, _, text in group))
            if source_tags != FORMAT.findall(" ".join(lines)):
                raise ValueError(f"Dialogue formatting changed in {index}:{page}")
            for (before, after, _), line in zip(group, lines, strict=True):
                out.extend(record[cursor:before])
                out.extend(encode_display_text(line, mapping))
                cursor = after
        out.extend(record[cursor:])
    parse_talk(out)
    return bytes(out)


def replace_database_fields(original, fields, records, mapping, full_width):
    out = bytearray(original)
    applied = 0
    for row, offset, start, end, _ in database_fields(original, fields):
        text = records.get((row, offset))
        if not text:
            continue
        value = encode_display_text(text, mapping) if full_width else encode_text(text, mapping)
        if full_width and len(value) > end - start:
            value = encode_text(text, mapping)
        if len(value) > end - start:
            continue
        out[start:end] = value.ljust(end - start, b"\x00")
        applied += 1
    return bytes(out), applied


def replace_random_names(original, names, mapping):
    counts = struct.unpack_from("<5H", original)
    count = sum(counts)
    base = 10 + count * 2
    offsets = struct.unpack_from(f"<{count}H", original, 10)
    pool = bytearray()
    new_offsets = {}
    last_end = base
    for offset in sorted(set(offsets)):
        start = base + offset
        end = original.index(b"\x00", start)
        if start != last_end:
            raise ValueError("Unexpected padding or overlap in random name pool")
        new_offsets[offset] = len(pool)
        value = original[start:end]
        name = normalize(value.decode("cp932"))
        if name in names:
            value = "".join(mapping.get(character, (character.translate(FULL_WIDTH),))[0]
                            for character in names[name]).encode("cp932")
        pool.extend(value + b"\x00")
        last_end = end + 1
    if last_end != len(original) or new_offsets.keys() != set(offsets):
        raise ValueError("Random name pool has unindexed data")
    return original[:10] + struct.pack(f"<{count}H", *(new_offsets[offset] for offset in offsets)) + pool


def build(source, catalog, cache, output, mode, font_path, database_catalog, database_cache,
          dialogue_overrides=None, font_map_output=None, font_map_input=None):
    outer, outer_table, database, database_table = read_game(source)
    menu, talk, database_text = collect(catalog, cache, database_catalog, database_cache, mode)
    if dialogue_overrides:
        talk.update({tuple(map(int, key.split(":"))): text
                     for key, text in json.loads(dialogue_overrides.read_text(encoding="utf-8")).items()})
    if not menu:
        raise ValueError("No translated menu entries")
    random_names = json.loads((ROOT / "names-ko.json").read_text(encoding="utf-8")) if mode == "full" else {}
    korean = Counter(
        HANGUL.findall(
            "".join(menu.values()) + "".join(line for lines in talk.values() for line in lines)
            + "".join(text for records in database_text.values() for text in records.values())
            + "".join(random_names.values())
        )
    )
    retained = Counter(
        character for row in read_jsonl(catalog) for character in row["text"]
        if "\u4e00" <= character <= "\u9fff"
    )
    ffm = member(outer, outer_table, "font.ffm")
    pinned = json.loads((font_map_input or ROOT / "font-map.json").read_text(encoding="utf-8"))
    mapping = font_mapping(ffm, korean, retained, pinned)
    font_data = member(outer, outer_table, "font.txp")
    font_new = hangul_font(font_data, mapping, font_path)
    changes = {"font.txp": font_new}
    zipped_font = member(outer, outer_table, "font.lzs")
    alternate_font = decode_lzs(zipped_font)
    changes["font.lzs"] = encode_lzs(zipped_font, hangul_font(alternate_font, mapping, font_path))

    zipped_textures = member(outer, outer_table, "texture.lzs")
    textures = decode_lzs(zipped_textures)
    texture_table = read_archive(textures)
    if member(textures, texture_table, "font.txp") != font_data:
        raise ValueError("Nested font copy differs")
    _, texture_off, texture_size = texture_table["font.txp"]
    if texture_size != len(font_new):
        raise ValueError("Font replacement changed size")
    textures_new = textures[:texture_off] + font_new + textures[texture_off + texture_size:]
    changes["texture.lzs"] = encode_lzs(zipped_textures, textures_new)

    menu_data = member(database, database_table, "INPROGRAMTXTDB.dat")
    database_changes = {"INPROGRAMTXTDB.dat": replace_menu(menu_data, menu, mapping)}
    if random_names:
        original_names = member(database, database_table, "name.dat")
        database_changes["name.dat"] = replace_random_names(original_names, random_names, mapping)
    db_applied = 0
    for name, records in database_text.items():
        original = member(database, database_table, name)
        full_width = name in {"char.dat", "charhelp.dat", "mitem.dat", "HABIT.dat", "nameplate.dat"}
        localized, count = replace_database_fields(
            original, DATABASE_FIELDS[name], records, mapping, full_width,
        )
        if count:
            database_changes[name] = localized
            db_applied += count
    database_new = replace_members(database, database_table, database_changes, 2048)
    changes["database.lzs"] = encode_lzs(member(outer, outer_table, "database.lzs"), database_new)
    if talk:
        changes["talk.dat"] = replace_talk(member(outer, outer_table, "talk.dat"), talk, mapping)

    result = replace_members(outer, outer_table, changes, 2048)
    new_table = read_archive(result)
    for name in outer_table:
        expected = changes.get(name, member(outer, outer_table, name))
        if member(result, new_table, name) != expected:
            raise ValueError(f"Archive round trip changed {name}")
    output.write_bytes(result)
    if font_map_output:
        font_map_output.write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Menu: {len(menu)}; dialogue pages: {len(talk)}; database fields: {db_applied}; "
          f"Hangul glyphs: {len(mapping)}")
    print(f"SHA-256: {hashlib.sha256(result).hexdigest()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=GAME)
    parser.add_argument("--catalog", type=Path, default=ROOT / "catalog.local.jsonl")
    parser.add_argument("--cache", type=Path, default=ROOT / "mt.local.jsonl")
    parser.add_argument("--database-catalog", type=Path, default=ROOT / "catalog.db.local.jsonl")
    parser.add_argument("--database-cache", type=Path, default=ROOT / "mt.db.local.jsonl")
    parser.add_argument("--dialogue-overrides", type=Path)
    parser.add_argument("--font-map-input", type=Path)
    parser.add_argument("--font-map-output", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--font", type=Path, default=Path("C:/Windows/Fonts/NotoSansKR-VF.ttf"))
    parser.add_argument("--mode", choices=("manual", "menu", "full"), default="full")
    args = parser.parse_args()
    build(args.source, args.catalog, args.cache, args.output, args.mode, args.font,
          args.database_catalog, args.database_cache, args.dialogue_overrides, args.font_map_output,
          args.font_map_input)


if __name__ == "__main__":
    main()
