"""Repair the chapter two report and neighboring USA 1.00 resources."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from apply_feedback import checked_read, update_menu
from apply_homeroom_feedback import read_field, update_fields
from apply_tutorial_feedback import (
    FORMAT, add_font_glyphs, full_width_percent, manual_dialogue,
    unpack_database, update_tutorial_dialogue,
)
from build_patch import encode_display_text, font_mapping
from localize import (
    DATABASE_FIELDS, HANGUL, ORIGINAL_HASH, ROOT, database_fields, encode_lzs,
    member, normalize, read_archive, replace_members,
)

START_V0112 = "4359f9a7e056da7bd1885091c0814e5125d87f6b90dcc1b4f816a3347df1c133"
FONT_V0112 = "8bf28dba2569045eac234f6b178af38590f1f0a034c60f7c8b7fcddbe89c5044"
EBOOT_ORIGINAL = "3a3dba639c8c77e42c9877a51f5c6e2fca05499e60259376d17899b3a9ca6b93"
EBOOT_LABELS = {
    "Evilities Equipped": "장착 마빌리티",
    "Evilities Possessed": "보유 마빌리티",
    "Specials Equipped": "장착 특수기",
    "Specials Possessed": "보유 특수기",
}
EFFECTS = {
    "α": "불", "β": "바람", "γ": "얼음", "δ": "별",
    "ω": "독", "ξ": "수면", "〃": "마비", "Д": "망각", "ж": "타락",
}
SKILL_KINDS = {
    "Unique": "고유", "Magichange": "마체인지", "Bonus": "보너스", "Bonus-Gun": "보너스 총",
    "Special": "특수", "Magic": "마법", "Support": "보조", "Heal": "회복",
}
STATEMENT_ICONS = "αβγδπヾελΞЭДжωξ〃"


def per_field(values):
    return {tuple(map(int, key.split(":"))): text for key, text in values.items()}


def localized_tables(edits, catalog, original, current, decode):
    def fields(name, offsets):
        return database_fields(original(name), offsets)

    skills = per_field(catalog["magic"])
    for (row, offset), text in list(skills.items()):
        if offset != 132:
            continue
        original_text = normalize(read_field(original("magic.dat"), row, offset))
        head, separator, tail = original_text.partition(":")
        if separator and head in SKILL_KINDS:
            leading = tail[:1] if tail[:1] in STATEMENT_ICONS and tail else ""
            status = [glyph + name for glyph, name in EFFECTS.items()
                      if glyph in tail[len(leading):]]
            if status:
                text = text.rstrip(".") + "（" + "·".join(status) + "）"
            text = SKILL_KINDS[head] + "：" + leading + text
        if FORMAT.findall(original_text) != FORMAT.findall(text):
            text = decode(read_field(current("magic.dat"), row, offset))
        skills[row, offset] = full_width_percent(text)
    skills.update(per_field(edits["magic"]))

    help_lines = per_field(catalog["charhelp"])
    help_lines.update(per_field(edits["help"]))

    stages = per_field(catalog["dungeon"])
    stage_names = edits["stages"]
    stage_by_source = {source: stages[row, offset] for row, offset, _, _, source
                       in fields("dungeon.dat", (84,)) if (row, offset) in stages}
    stage_by_source.update(stage_names)
    for row, offset, _, _, source in fields("dungeon.dat", (84,)):
        if source in stage_by_source:
            stages[row, offset] = stage_by_source[source]
    stages[4, 84], stages[5, 84] = "축제 학원", "낙서투성이 학원"

    abilities = {}
    drafts = per_field(catalog["mskill"])
    for row, offset, _, _, original_text in fields("mskill.dat", (76, 136)):
        if offset != 136:
            continue
        text = decode(read_field(current("mskill.dat"), row, offset))
        draft = drafts.get((row, offset))
        if draft and FORMAT.findall(original_text) == FORMAT.findall(draft):
            text = draft
        if re.search(r"[\u3040-\u30ff\u3400-\u9fff]", normalize(text)):
            continue
        text = re.sub(r"\.?\s*\(within turn\)", "（이번 턴）", normalize(text), flags=re.I)
        if FORMAT.findall(original_text) == FORMAT.findall(text):
            abilities[row, offset] = full_width_percent(text)
    abilities.update(per_field(edits["evility"]))

    residents = {}
    for row, name in enumerate(edits["habitNames"]):
        if row == 0 or row >= 16:
            residents[row, 0] = name
    residents.update({(int(row), 60): text for row, text in edits["habits"].items()})

    clubs = {(row, offset): decode(read_field(current("committee.dat"), row, offset))
             for row in range(24) for offset in (8, 68)}
    icons = {(row, 8): text for row, text in enumerate(edits["saveIcons"])}
    return {
        "magic.dat": (DATABASE_FIELDS["magic.dat"], skills),
        "charhelp.dat": (DATABASE_FIELDS["charhelp.dat"], help_lines),
        "dungeon.dat": ((84,), stages),
        "mskill.dat": (DATABASE_FIELDS["mskill.dat"], abilities),
        "HABIT.dat": (DATABASE_FIELDS["HABIT.dat"], residents),
        "committee.dat": (DATABASE_FIELDS["committee.dat"], clubs),
        "saveicon.dat": ((8,), icons),
    }


def update_eboot(original, mapping):
    result = bytearray(original)
    for english, korean in EBOOT_LABELS.items():
        pattern = encode_display_text(english, {}) + b"\0"
        if original.count(pattern) != 1:
            raise ValueError(f"Unexpected native label: {english}")
        offset = original.index(pattern)
        label = encode_display_text(korean, mapping) + b"\0"
        if len(label) > len(pattern):
            raise ValueError(f"Native label is too long: {korean}")
        result[offset:offset + len(pattern)] = label.ljust(len(pattern), b"\0")
    return bytes(result)


def build(args):
    edits = json.loads((ROOT / "feedback-0.1.13-ko.json").read_text(encoding="utf-8"))
    catalog = json.loads((ROOT / "feedback-0.1.13-catalog-ko.json").read_text(encoding="utf-8"))
    source = checked_read(args.original_start, ORIGINAL_HASH)
    current = checked_read(args.start, START_V0112)
    eboot = checked_read(args.eboot, EBOOT_ORIGINAL)
    pinned = json.loads(checked_read(args.font_map, FONT_V0112))
    oi, ci = map(read_archive, (source, current))
    _, odb, odi = unpack_database(source, oi)
    compressed, cdb, cdi = unpack_database(current, ci)
    reverse = {ord(code): char for char, (code, _) in pinned.items()}
    source_talk = member(source, oi, "talk.dat")
    tables = localized_tables(edits, catalog, lambda n: member(odb, odi, n),
                              lambda n: member(cdb, cdi, n), lambda t: t.translate(reverse))
    counts = Counter(HANGUL.findall(json.dumps(
        [edits["menu"], edits["talk"], list(EBOOT_LABELS.values()),
         [list(rows.values()) for _, rows in tables.values()]], ensure_ascii=False)))
    retained = set((odb + source_talk).decode("utf-8", "ignore"))
    mapping = font_mapping(member(current, ci, "font.ffm"), counts, retained, pinned)
    changes = add_font_glyphs(current, ci, {g: v for g, v in mapping.items() if g not in pinned}, args.font)
    entries = {k: encode_display_text(t, {}).decode() for k, t in edits["menu"].items()}
    menu = "INPROGRAMTXTDB.dat"
    updated_menu, count = update_menu(member(odb, odi, menu), member(cdb, cdi, menu), entries, mapping)
    updates = {menu: updated_menu}
    for name, (offsets, rows) in tables.items():
        try:
            updates[name] = update_fields(member(odb, odi, name), member(cdb, cdi, name),
                                          offsets, rows, mapping)
        except ValueError as error:
            raise ValueError(f"{name}: {error}") from error
    changes["database.lzs"] = encode_lzs(compressed, replace_members(cdb, cdi, updates, 2048))
    changes["talk.dat"], talk_count = update_tutorial_dialogue(
        source_talk, member(current, ci, "talk.dat"), manual_dialogue(edits["talk"]), {}, mapping)
    start = replace_members(current, ci, changes, 2048)
    binary = update_eboot(eboot, mapping)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "START.dat").write_bytes(start)
    (args.output / "eboot.bin").write_bytes(binary)
    (args.output / "save-font-map.json").write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"menu": count, "database": {n: len(v) for n, (_, v) in tables.items()},
                      "talk": talk_count, "added_glyphs": len(mapping) - len(pinned),
                      "native_titles": len(EBOOT_LABELS), "start_hash": hashlib.sha256(start).hexdigest(),
                      "eboot_hash": hashlib.sha256(binary).hexdigest()}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("original-start", "start", "eboot", "font-map", "font", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    build(parser.parse_args())
