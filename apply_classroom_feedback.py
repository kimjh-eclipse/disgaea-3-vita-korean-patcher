"""Apply the v0.1.11 classroom, Geo Block, and ending corrections to USA Vita assets."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct

from apply_feedback import checked_read, update_menu
from apply_tutorial_feedback import (
    FORMAT, ICONS, add_font_glyphs, manual_dialogue, unpack_database, update_tutorial_dialogue,
)
from build_patch import encode_text, font_mapping
from localize import DATABASE_FIELDS, HANGUL, ORIGINAL_HASH, ROOT, encode_lzs, member, read_archive, replace_members


START_V0110 = "29f6acd69481047d9e8c248f03f4d8fdb88f36ed636ca0062f2a885d86e47220"
FONT_V0110 = "ce876cc80383c8e4451f3c089c2ed1eca44cf027058ea65469c1fe07dad253f4"
FIELDS = DATABASE_FIELDS | {"ge.dat": (0, 90)}
STATS = ("HP", "SP", "ATK", "DEF", "INT", "RES", "HIT", "SPD")


def add_row(fields, row, offsets, values):
    for offset, value in zip(offsets, values, strict=True):
        fields[f"{row}:{offset}"] = value


def build_fields(edits):
    menu = edits["menu"].copy()
    tables = {name: fields.copy() for name, fields in edits["db"].items()}
    assert len(edits["geo"]) == 57 and len(edits["clubs"]) == 24 and len(edits["billsClasses"]) == 18

    geo = tables["ge.dat"] = {}
    for row, values in enumerate(edits["geo"]):
        add_row(geo, row, FIELDS["ge.dat"], values)
        menu[str(1577 + row)] = values[0]

    clubs = tables["committee.dat"] = {}
    for row, values in enumerate(edits["clubs"]):
        add_row(clubs, row, FIELDS["committee.dat"], values)

    bills = edits["bills"].copy()
    for row, club in enumerate(range(24), start=12):
        if club == 10:
            continue
        # The default Going Homers club is available without a bill.
        bill = row - (club > 10)
        name, _, _, _, effect = edits["clubs"][club]
        if club == 12:
            effect = "거점·아이템계·학급계의 배경 음악을 바꿉니다."
        bills[str(bill)] = [f"{name} 창설", effect]
    for row, job in enumerate(edits["billsClasses"], start=35):
        bills[str(row)] = [f"{job} 해금", f"{job} 캐릭터를 만들 수 있습니다."]
    for row, stat in enumerate(STATS, start=83):
        bills[str(row)] = [f"{stat} 성장 소폭 증가", f"아이템이 레벨업할 때 {stat}가 조금 더 오릅니다."]
        bills[str(row + 8)] = [f"{stat} 성장 증가", f"아이템이 레벨업할 때 {stat}가 더 오릅니다."]
    if set(map(int, bills)) != set(range(109)):
        raise ValueError("The Homeroom bill list is incomplete")
    wishes = tables["WISH.dat"] = {}
    for row, values in bills.items():
        add_row(wishes, row, FIELDS["WISH.dat"], values)

    residents = tables["HABIT.dat"] = {}
    for row, stat in enumerate(("HP", "SP", "ATK", "DEF", "INT", "SPD", "HIT", "RES",
                                "ATK·HP", "ATK·SPD", "INT·SP", "ATK·INT",
                                "DEF·RES", "ATK·HIT", "HIT·SPD"), start=1):
        label = f"{stat} 증가" if row <= 8 else f"{stat}+"
        add_row(residents, row, FIELDS["HABIT.dat"], (label, f"아이템의 {stat} 수치가 오릅니다."))
    return menu, tables


def edit_fields(name, original, current, overrides, mapping):
    count, count_copy = struct.unpack_from("<II", original)
    stride, leftover = divmod(len(original) - 8, count)
    if leftover or count != count_copy or len(current) != len(original) or current[:8] != original[:8]:
        raise ValueError(f"Database layout changed in {name}")
    offsets = FIELDS[name]
    limits = dict(zip(offsets, (*offsets[1:], stride), strict=True))
    data = bytearray(current)
    changed = 0
    for key, text in overrides.items():
        row, offset = map(int, key.split(":"))
        if not 0 <= row < count or offset not in limits:
            raise ValueError(f"Invalid field {name}:{key}")
        start = 8 + row * stride + offset
        limit = start - offset + limits[offset]
        old_end = original.index(0, start, limit)
        current_end = current.index(0, start, limit)
        # Strings can have stale nonzero bytes beyond their terminator. Keep
        # those bytes and any later fixed fields intact.
        end = max(old_end, current_end) + 1
        while end < limit and original[end] == current[end] == 0:
            end += 1
        source_text = original[start:old_end].decode()
        if not source_text or FORMAT.findall(source_text) != FORMAT.findall(text):
            raise ValueError(f"Unexpected format in {name}:{key}")
        if ICONS.findall(source_text) != ICONS.findall(text):
            raise ValueError(f"Icon sequence changed in {name}:{key}")
        encoded = encode_text(text.replace("%", "％") if not FORMAT.search(text) else text, mapping) + b"\0"
        if len(encoded) > end - start:
            raise ValueError(f"{name}:{key} needs {len(encoded)} bytes with {end-start} available: {text}")
        replacement = encoded.ljust(end - start, b"\0")
        if current[start:end] != replacement:
            data[start:end] = replacement
            changed += 1
    return bytes(data), changed


def build(args):
    edits = json.loads((ROOT / "feedback-0.1.11-ko.json").read_text(encoding="utf-8"))
    base = checked_read(args.start, START_V0110)
    original = checked_read(args.original_start, ORIGINAL_HASH)
    pinned = json.loads(checked_read(args.font_map, FONT_V0110))
    table, original_table = map(read_archive, (base, original))
    _, orig_db, orig_members = unpack_database(original, original_table)
    packed_db, db, db_members = unpack_database(base, table)
    source_talk = member(original, original_table, "talk.dat")
    menu, tables = build_fields(edits)
    requested = Counter(HANGUL.findall(json.dumps([menu, tables, edits["talk"]], ensure_ascii=False)))
    retained = set((orig_db + source_talk).decode("utf-8", "ignore"))
    mapping = font_mapping(member(base, table, "font.ffm"), requested, retained, pinned)
    added = {glyph: value for glyph, value in mapping.items() if glyph not in pinned}
    changes = add_font_glyphs(base, table, added, args.font)
    menu_name = "INPROGRAMTXTDB.dat"
    translated, menu_count = update_menu(member(orig_db, orig_members, menu_name),
                                         member(db, db_members, menu_name), menu, mapping)
    db_changes = {menu_name: translated}
    counts = {}
    for name, fields in tables.items():
        db_changes[name], counts[name] = edit_fields(
            name, member(orig_db, orig_members, name), member(db, db_members, name), fields, mapping)
    changes["database.lzs"] = encode_lzs(packed_db, replace_members(db, db_members, db_changes, 2048))
    changes["talk.dat"], talks = update_tutorial_dialogue(
        source_talk, member(base, table, "talk.dat"), manual_dialogue(edits["talk"]), {}, mapping)
    result = replace_members(base, table, changes, 2048)
    result_table = read_archive(result)
    for name in table:
        assert member(result, result_table, name) == changes.get(name, member(base, table, name))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "START.dat").write_bytes(result)
    (args.output / "save-font-map.json").write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + "\n",
                                                   encoding="utf-8")
    print(json.dumps({"menu": menu_count, "database": counts, "dialogue": talks, "new_glyphs": sorted(added),
                      "sha256": hashlib.sha256(result).hexdigest()}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("original-start", "start", "font-map", "font", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    build(parser.parse_args())
