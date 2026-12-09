"""Build the USA Vita v0.1.10 tutorial and research center text corrections."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import struct

from apply_feedback import checked_read, update_database, update_menu
from build_patch import encode_display_text, font_mapping, hangul_font
from localize import (
    HANGUL, ORIGINAL_HASH, ROOT, TALK_RECORD_SIZE, decode_lzs, encode_lzs, member,
    parse_talk, read_archive, replace_members, talk_pages,
)


START_V019 = "53b1d48fa24f396baff40ef7781d6d6315a5a44bc0899f68fe7f9f48fb36a489"
FONT_V019 = "e511d91a014d1241deedbf9913031e859ef2dcb088f04c4d948aa766457b27b5"
FORMAT = re.compile(r"%%|%[-+#0.*0-9]*[diuoxXfFeEgGaAcspn]")
LITERAL_PERCENT = re.compile(FORMAT.pattern + r"|%")
ICONS = re.compile(r"[○△□×χφψ㌔㍉бъэыю☆★※ωξ〃ДжКЖЗИЙЛαβγδπヾελΞ]")
HELP_RECORDS = {*range(2360, 2367), 1516, 1530}
MAX_DIALOGUE_CELLS = 23


def full_width_percent(text):
    return LITERAL_PERCENT.sub(lambda match: "％" if match[0] == "%" else match[0], text)


def normalize_percent(original_lines, current_lines):
    source_text = " ".join(original_lines)
    target_text = " ".join(current_lines)
    if "％" not in source_text or "%" not in target_text:
        return current_lines
    if FORMAT.findall(source_text) != FORMAT.findall(target_text):
        return current_lines
    return [full_width_percent(line) for line in current_lines]


def manual_dialogue(data):
    edits = {}
    for key, text in data.items():
        if isinstance(text, list):
            edits.update({(int(key), page): lines.split("|") for page, lines in enumerate(text)})
        else:
            record, page = map(int, key.split(":"))
            edits[record, page] = text.split("|")
    return edits


def update_tutorial_dialogue(source, current, manual, choices, mapping):
    source_base, source_offsets = parse_talk(source)
    current_base, offsets = parse_talk(current)
    if len(source_offsets) != len(offsets):
        raise ValueError("Dialogue table length changed")
    out = bytearray(current[:current_base])
    remaining = set(manual)
    count = Counter()
    for index, (start, end) in enumerate(zip(offsets, offsets[1:])):
        struct.pack_into("<I", out, 8 + index * TALK_RECORD_SIZE, len(out) - current_base)
        before = source[source_base + source_offsets[index]:source_base + source_offsets[index + 1]]
        record = current[current_base + start:current_base + end]
        originals = list(talk_pages(before))
        localized = list(talk_pages(record))
        if [len(page) for page in originals] != [len(page) for page in localized]:
            if index in HELP_RECORDS or any(key[0] == index for key in remaining):
                raise ValueError(f"Cannot align dialogue pages in record {index}")
            out.extend(record)
            continue
        cursor = 0
        for page, (original, translated) in enumerate(zip(originals, localized, strict=True)):
            source_raw = [before[a:b].decode() for a, b, _ in original]
            current_raw = [record[a:b].decode() for a, b, _ in translated]
            key = index, page
            lines = manual.get(key)
            if lines is None and index in HELP_RECORDS and len(original) == 1:
                option = choices.get(original[0][2])
                if option:
                    lines = [option]
            if lines is None:
                repaired = normalize_percent(source_raw, current_raw)
                if repaired == current_raw:
                    continue
                encoded = [line.encode() for line in repaired]
                count["percent"] += 1
            else:
                if len(lines) > len(original) or max(map(len, lines)) > MAX_DIALOGUE_CELLS:
                    raise ValueError(f"Dialogue exceeds the available space at {index}:{page}: {lines}")
                if original[0][2].startswith("・") != lines[0].startswith("・"):
                    raise ValueError(f"Choice marker changed at {index}:{page}")
                if ICONS.findall(" ".join(source_raw)) != ICONS.findall(" ".join(lines)):
                    raise ValueError(f"Dialogue icons changed at {index}:{page}: {lines}")
                lines = normalize_percent(source_raw, lines)
                old_format = " ".join(source_raw)
                new_format = " ".join(lines)
                if FORMAT.findall(old_format) != FORMAT.findall(new_format):
                    raise ValueError(f"Dialogue format arguments changed at {index}:{page}")
                if old_format.count("％") != new_format.count("％"):
                    raise ValueError(f"Dialogue percent count changed at {index}:{page}")
                lines += ["\u3000"] * (len(original) - len(lines))
                encoded = [encode_display_text(line, mapping) for line in lines]
                count["edited"] += 1
                remaining.discard(key)
            for (a, b, _), new_line in zip(translated, encoded, strict=True):
                out.extend(record[cursor:a])
                out.extend(new_line)
                cursor = b
        out.extend(record[cursor:])
    if remaining:
        raise ValueError(f"Unmatched manual dialogue pages: {sorted(remaining)}")
    parse_talk(out)
    return bytes(out), dict(count)


def skill_fields(overrides):
    weapons = [("격투", "ヾ"), ("검", "π"), ("창", "π"), ("활", "ε"), ("총", "λ"), ("도끼", "π")]
    fields = {}
    for row, (first, second, description) in enumerate(overrides["weapon_skills"], start=2):
        name, icon = weapons[(row - 2) // 6]
        fields[f"{row}:132"] = f"{name}:{icon}{description}"
        fields[f"{row}:388"] = first
        fields[f"{row}:448"] = second
    spells = overrides["spells"].copy()
    for start, school, element in (
        (38, "파이어", "α불"), (43, "윈드", "β바람"), (48, "아이스", "γ얼음"),
        (53, "스타", "δ별"), (58, "힐", ""),
    ):
        for number, rank in enumerate((school, "메가", "기가", "오메가", "테라"), start=1):
            row = start + number - 1
            spells[str(row)] = (rank, school)
            if element:
                fields[f"{row}:132"] = f"마법:Э적을 공격한다. ({number}단계/{element})"
            else:
                fields[f"{row}:132"] = f"회복:Ξ대상의 HP 회복 ({number}단계)"
    for row, (first, second) in spells.items():
        fields[f"{row}:388"] = first
        fields[f"{row}:448"] = second
    for row, stat in enumerate(("ATK", "DEF", "INT", "RES", "SPD", "HIT") * 2, start=64):
        effect = "상승" if row < 70 else "하락"
        fields[f"{row}:132"] = f"보조:대상의 {stat} {effect} (3턴)"
    fields.update({f"{row}:132": description for row, description in overrides["spell_descriptions"].items()})
    return fields


def add_font_glyphs(base, table, new_glyphs, font_path):
    if not new_glyphs:
        return {}
    font = member(base, table, "font.txp")
    rendered = hangul_font(font, new_glyphs, font_path)
    zipped_font = member(base, table, "font.lzs")
    alt = hangul_font(decode_lzs(zipped_font), new_glyphs, font_path)
    zipped_textures = member(base, table, "texture.lzs")
    textures = decode_lzs(zipped_textures)
    _, offset, size = read_archive(textures)["font.txp"]
    if font != textures[offset:offset + size]:
        raise ValueError("Unexpected nested font")
    return {
        "font.txp": rendered,
        "font.lzs": encode_lzs(zipped_font, alt),
        "texture.lzs": encode_lzs(zipped_textures, textures[:offset] + rendered + textures[offset + size:]),
    }


def unpack_database(raw, table):
    packed = member(raw, table, "database.lzs")
    data = decode_lzs(packed)
    return packed, data, read_archive(data)


def build(args):
    edits = json.loads((ROOT / "feedback-0.1.10-ko.json").read_text(encoding="utf-8"))
    base = checked_read(args.start, START_V019)
    original = checked_read(args.original_start, ORIGINAL_HASH)
    pinned = json.loads(checked_read(args.font_map, FONT_V019))
    table = read_archive(base)
    source = read_archive(original)
    _, orig_db, orig_members = unpack_database(original, source)
    packed_db, db, db_members = unpack_database(base, table)
    source_talk = member(original, source, "talk.dat")
    spells = skill_fields(edits)
    resistances = {}
    for row, condition in enumerate(("독", "수면", "마비", "망각", "타락"), start=347):
        resistances[f"{row}:76"] = f"{condition} 내성"
        resistances[f"{row}:136"] = f"{condition} 효과를 피할 확률 %d％ 상승"
    requested = Counter(HANGUL.findall(json.dumps([edits, spells, resistances], ensure_ascii=False)))
    retained = set((orig_db + source_talk).decode("utf-8", "ignore"))
    mapping = font_mapping(member(base, table, "font.ffm"), requested, retained, pinned)
    added = {glyph: value for glyph, value in mapping.items() if glyph not in pinned}
    changes = add_font_glyphs(base, table, added, args.font)
    tables = {}
    menu_name = "INPROGRAMTXTDB.dat"
    tables[menu_name], menu_count = update_menu(member(orig_db, orig_members, menu_name),
                                                member(db, db_members, menu_name), edits["menu"], mapping)
    database_counts = {}
    for name, rows in (("magic.dat", spells), ("mskill.dat", resistances)):
        tables[name], database_counts[name] = update_database(
            name, member(orig_db, orig_members, name), member(db, db_members, name), rows, mapping)
    changes["database.lzs"] = encode_lzs(packed_db, replace_members(db, db_members, tables, 2048))
    changes["talk.dat"], talk_count = update_tutorial_dialogue(
        source_talk, member(base, table, "talk.dat"), manual_dialogue(edits["talk"]), edits["choices"], mapping)
    output = replace_members(base, table, changes, 2048)
    result_table = read_archive(output)
    for name in table:
        assert member(output, result_table, name) == changes.get(name, member(base, table, name))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "START.dat").write_bytes(output)
    (args.output / "save-font-map.json").write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n",
                                                  encoding="utf-8")
    print(json.dumps({"menu": menu_count, "database": database_counts, "dialogue": talk_count,
                      "glyphs": sorted(added), "sha256": hashlib.sha256(output).hexdigest()}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("original-start", "start", "font-map", "font", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    build(parser.parse_args())
