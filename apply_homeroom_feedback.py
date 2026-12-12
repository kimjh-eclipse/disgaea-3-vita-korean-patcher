"""Apply report 52923 to the verified PCSE00022 v0.1.11 resources."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import struct

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from apply_feedback import checked_read, update_menu
from apply_tutorial_feedback import add_font_glyphs, manual_dialogue, unpack_database, update_tutorial_dialogue
from build_intro import image_slot, to_palette
from build_patch import encode_display_text, font_mapping
from build_subtitles import rectangles
from localize import (
    HANGUL, ORIGINAL_HASH, ROOT, database_fields, decode_lzs, encode_lzs,
    member, normalize, read_archive, replace_members,
)


START_V0111 = "ecf3cc8276d0c19f1444f25f1b5c0ae749b23cb62f022161c41a74619f8d2af8"
FONT_V0111 = "96cd9f2050b753342d961a685e2f100bd6f4b6b2cdd1c8c0e071f452eada5411"
ANM_V0111 = "b049dca96720a2280ef1b2aefc9cacdc29f7dc09571b505e6057d83a6a643a54"
VOTE_ATLASES = {"anm0000.lzs": "303", "anm0003.lzs": "290"}
VOTE_LABELS = {1: "찬성", 3: "찬성", 5: "반대", 7: "반대", 9: "가결"}
FORMAT = re.compile(r"%%|%[-+#0.*0-9]*[diuoxXfFeEgGaAcspn]")


def read_field(data, row, offset):
    count = struct.unpack_from("<I", data)[0]
    stride = (len(data) - 8) // count
    start = 8 + row * stride + offset
    return data[start:data.index(0, start, 8 + (row + 1) * stride)].decode("utf-8")


def database_edits(edits, original, old_index, current, new_index, glyphs):
    def original_table(name):
        return member(original, old_index, name)

    def current_table(name):
        return member(current, new_index, name)

    species = {}
    characters = {}
    help_lines = {}
    for group, (kind, ranks, first, second) in enumerate(edits["monsters"]):
        first_row = 245 + 6 * group
        species[read_field(original_table("char.dat"), first_row, 438)] = kind
        for row, rank in enumerate(ranks.split("|"), first_row):
            characters[row, 528] = rank
        help_lines[109 + group, 0] = first
        help_lines[109 + group, 128] = second
    for row, offset, _, _, source in database_fields(original_table("char.dat"), (438, 528)):
        if offset == 438:
            kind = species.get(read_field(original_table("char.dat"), row, offset))
            if kind:
                characters[row, offset] = kind
        if source in {"Hero", "Super Hero", "Super Hero Aurum", "Overlord's Finger"}:
            characters[row, offset] = {"Hero": "용사", "Super Hero": "초용사",
                                       "Super Hero Aurum": "초용사 아우럼", "Overlord's Finger": "마왕의 손가락"}[source]
    for row, (name, adjective) in enumerate(zip(
        ("엄지", "검지", "중지", "약지", "새끼손가락"),
        ("당할 자가 없다.", "난폭하다.", "잔인하다.", "도를 넘었다.", "흉악하다."),
        strict=True,
    ), 20):
        characters[row, 438] = name
        help_lines[row + 1, 0] = "아버지의 " + name + "."
        help_lines[row + 1, 128] = "위풍당당하다. 그리고 " + adjective

    bestiary = {}
    for row, offset, _, _, _ in database_fields(original_table("zukan.dat"), (2,)):
        kind = species.get(read_field(original_table("zukan.dat"), row, offset))
        if kind:
            bestiary[row, offset] = kind

    senate = original_table("senator.dat")
    reps = {}
    for row, name in enumerate(name for group in edits["representatives"] for name in group.split("|")):
        source = normalize(read_field(senate, row, 1))
        title = " 위원" if source.startswith("Rep.") else (" 선생님" if row < 92 else "")
        reps[row, 1] = name + title
    if len(reps) != struct.unpack_from("<I", senate)[0]:
        raise ValueError("The board member list is incomplete")

    seats = {}
    seat_names = {key.casefold(): name for key, name in edits["seats"].items()}
    for row, offset, _, _, source in database_fields(original_table("seat.dat"), (27, 113)):
        if offset == 27:
            seats[row, offset] = seat_names[source.casefold()]

    # These help bars step through full-width characters. Normalize existing
    # Korean skill descriptions as well as the edited labels.
    decode_glyph = {ord(token): char for char, (token, _) in glyphs.items()}
    skills = {}
    old_skills = original_table("magic.dat")
    translated_skills = current_table("magic.dat")
    for row, offset, _, _, _ in database_fields(old_skills, (132, 388)):
        if offset != 132:
            continue
        source = read_field(old_skills, row, offset)
        translated = read_field(translated_skills, row, offset).translate(decode_glyph)
        if source.startswith("Ｍａｇｉｃ：Э") and 38 <= row <= 57:
            degree = (row - 38) % 5 + 1
            icon, element = (("α", "불"), ("β", "바람"), ("γ", "얼음"), ("δ", "별"))[(row - 38) // 5]
            translated = f"마법：Э{icon}{element} 속성 마법으로 공격.（{degree}단계）"
        if row == 9:
            translated = "검：π회오리로 베어 어지럼증을 일으킨다."
        translated = re.sub(r"(?<!%)%(?=\.|\s|$)", "％", translated)
        skills[row, offset] = translated

    bills = {}
    wishes = current_table("WISH.dat")
    for row, offset, _, _, _ in database_fields(original_table("WISH.dat"), (12, 108)):
        text = read_field(wishes, row, offset).translate(decode_glyph)
        if offset == 12 and len(text) > 8:
            text = text.removesuffix(" 창설")
        bills[row, offset] = text
    bills[14, 108] = "이중 던지기를 사용할 수 있다."
    clubs = {(2, 461): "이중 던지기를 사용할 수 있다.", (10, 8): "귀가부", (10, 68): "귀가부원"}
    abilities = {(141, 76): "일인 군단", (141, 136): "마지막 한 명으로 남으면 능력치가 %d％ 상승."}
    return {"char.dat": ((438, 528), characters), "charhelp.dat": ((0, 128, 256), help_lines),
            "zukan.dat": ((2, 54), bestiary), "senator.dat": ((1, 80), reps),
            "seat.dat": ((27, 113), seats), "committee.dat": ((8, 68, 131, 296, 461), clubs),
            "WISH.dat": ((12, 108), bills), "magic.dat": ((132, 388), skills),
            "mskill.dat": ((76, 136), abilities)}


def update_fields(source, current, offsets, edits, mapping):
    count, count_copy = struct.unpack_from("<II", source)
    stride, remainder = divmod(len(source) - 8, count)
    if count != count_copy or remainder or len(source) != len(current) or source[:8] != current[:8]:
        raise ValueError("Fixed-record database has changed")
    field_ends = dict(zip(offsets, (*offsets[1:], stride), strict=True))
    out = bytearray(current)
    for (row, offset), text in edits.items():
        start = 8 + row * stride + offset
        limit = 8 + row * stride + field_ends[offset]
        old_end = source.index(0, start, limit)
        current_end = current.index(0, start, limit)
        end = max(old_end, current_end) + 1
        while end < limit and source[end] == current[end] == 0:
            end += 1
        encoded = encode_display_text(text, mapping) + b"\0"
        if len(encoded) > end - start:
            raise ValueError(f"Row {row}:{offset} requires {len(encoded)} bytes, has {end - start}: {text}")
        if FORMAT.findall(source[start:old_end].decode()) != FORMAT.findall(encoded.decode()):
            raise ValueError(f"Format arguments changed in row {row}:{offset}: {text}")
        out[start:end] = encoded.ljust(end - start, b"\0")
    return bytes(out)


def lettering(text, source, font_path, banner):
    height, width = source.shape[:2]
    outer = Image.new("L", (width, height))
    inner = Image.new("L", (width, height))
    outside = ImageDraw.Draw(outer)
    inside = ImageDraw.Draw(inner)
    border = 4 if banner else 1
    for size in range(height - 3, 8, -1):
        font = ImageFont.truetype(str(font_path), size)
        font.set_variation_by_name("Bold")
        left, top, right, bottom = outside.textbbox((0, 0), text, font=font, stroke_width=border)
        if right - left <= width - 4 and bottom - top <= height - 4:
            position = ((width - right - left) // 2, (height - bottom - top) // 2)
            break
    else:
        raise ValueError(f"Vote label does not fit: {text}")
    outside.text(position, text, font=font, fill=255, stroke_width=border, stroke_fill=255)
    inside.text(position, text, font=font, fill=255)
    rgba = np.zeros_like(source)
    rgba[:, :, :3] = 10
    rgba[:, :, 3] = np.asarray(outer)
    if banner:
        white = Image.new("L", (width, height))
        ImageDraw.Draw(white).text(position, text, font=font, fill=255,
                                   stroke_width=border - 1, stroke_fill=255)
        rgba[:, :, :3] = np.asarray(white)[:, :, None]
    mask = np.asarray(inner).astype(np.float32)[:, :, None] / 255.0
    color = np.full((height, 1, 3), 255.0)
    if banner:
        opaque = source.reshape(-1, 4)
        strong = opaque[(opaque[:, 3] > 230) & (np.ptp(opaque[:, :3], axis=1) > 75)]
        if not len(strong):
            raise ValueError("The vote banner palette was not recognized")
        fill = np.median(strong[:, :3], axis=0)
        color = np.clip(fill[None, None, :] * np.linspace(1.2, 0.72, height)[:, None, None], 0, 255)
    rgba[:, :, :3] = (rgba[:, :, :3] * (1 - mask) + color * mask).astype(np.uint8)
    return rgba


def update_votes(raw, font):
    index = read_archive(raw)
    replacements = {}
    count = 0
    for name, section in VOTE_ATLASES.items():
        compressed = member(raw, index, name)
        data = bytearray(decode_lzs(compressed))
        specs = {int(key.split(":")[1]): (image, palette, rect)
                 for key, image, palette, rect in rectangles(data) if key.split(":")[0] == section}
        for entry, text in VOTE_LABELS.items():
            image, palette, (x, y, w, h) = specs[entry]
            offset, pixels, colors = image_slot(data, image, palette)
            pixels = pixels.copy()
            zone = pixels[y:y+h, x:x+w]
            if zone.shape != (h, w):
                raise ValueError("Vote label rectangle exceeds its texture")
            zone[:] = to_palette(lettering(text, colors[zone], font, entry == 9), colors)
            data[offset:offset + pixels.size] = pixels.tobytes()
            count += 1
        packed = encode_lzs(compressed, bytes(data))
        if decode_lzs(packed) != data:
            raise ValueError(f"Could not round-trip {name}")
        replacements[name] = packed
    return replace_members(raw, index, replacements, 2048), count


def build(args):
    edits = json.loads((ROOT / "feedback-0.1.12-ko.json").read_text(encoding="utf-8"))
    original = checked_read(args.original_start, ORIGINAL_HASH)
    current = checked_read(args.start, START_V0111)
    base_animation = checked_read(args.animation, ANM_V0111)
    pinned = json.loads(checked_read(args.font_map, FONT_V0111))
    oi, ci = map(read_archive, (original, current))
    _, orig_db, od = unpack_database(original, oi)
    compressed, curr_db, cd = unpack_database(current, ci)
    source_talk = member(original, oi, "talk.dat")
    tables = database_edits(edits, orig_db, od, curr_db, cd, pinned)
    counts = Counter(HANGUL.findall(json.dumps([edits["menu"], edits["talk"],
                                               [list(rows.values()) for _, rows in tables.values()]],
                                              ensure_ascii=False)))
    retained = set((orig_db + source_talk).decode("utf-8", "ignore"))
    mapping = font_mapping(member(current, ci, "font.ffm"), counts, retained, pinned)
    changes = add_font_glyphs(current, ci, {ch: code for ch, code in mapping.items() if ch not in pinned}, args.font)
    menu_name = "INPROGRAMTXTDB.dat"
    normalized = {key: encode_display_text(text, {}).decode() for key, text in edits["menu"].items()}
    menu, menu_count = update_menu(member(orig_db, od, menu_name), member(curr_db, cd, menu_name), normalized, mapping)
    updates = {menu_name: menu}
    for name, (offsets, fields) in tables.items():
        try:
            updates[name] = update_fields(member(orig_db, od, name), member(curr_db, cd, name),
                                          offsets, fields, mapping)
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from exc
    changes["database.lzs"] = encode_lzs(compressed, replace_members(curr_db, cd, updates, 2048))
    changes["talk.dat"], dialogue_count = update_tutorial_dialogue(
        source_talk, member(current, ci, "talk.dat"), manual_dialogue(edits["talk"]), {}, mapping)
    start = replace_members(current, ci, changes, 2048)
    animation, graphics = update_votes(base_animation, args.font)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "START.dat").write_bytes(start)
    (args.output / "ANM.dat").write_bytes(animation)
    (args.output / "save-font-map.json").write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"menu": menu_count, "database": {name: len(fields) for name, (_, fields) in tables.items()},
                      "dialogue": dialogue_count, "vote_labels": graphics, "glyphs_added": len(mapping) - len(pinned),
                      "start_sha256": hashlib.sha256(start).hexdigest(),
                      "animation_sha256": hashlib.sha256(animation).hexdigest()}, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("original-start", "start", "animation", "font-map", "font", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    build(parser.parse_args())
