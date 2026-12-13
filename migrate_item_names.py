"""Reconcile saved USA item names with the currently installed Korean item table."""

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from localize import GAME, ORIGINAL_HASH, ROOT, decode_lzs, member, normalize, read_archive, read_game


ARMY_STARTS = (0x13F, 0x7177F)
UNIT_SIZE = 0x2C40
ITEM_SIZE = 432
FIRST_BAG_NAME = 0xC8F97
NAME_CAPACITY = 90
DEFAULT_CLUB = 0x3D064
DEFAULT_CLUB_MARKER = b'\x01\x0b\x00'
DEFAULT_CLUB_FIELDS = (
    (0, 80, 'Ｇｏｉｎｇ　Ｈｏｍｅｒｓ', '귀가부'),
    (80, 60, 'Ｓｋｉｐｐｅｒ', '귀가부원'),
)
SAVE_FILE = re.compile(r'data(?P<slot>[0-9]{4})_(?P<part>[0-2])\.bin', re.I)
NAME_BYTES = re.compile(rb'(?<=\x00)[\x20-\x7e\xc2-\xf4][\x20-\x7e\x80-\xfe]{0,89}(?=\x00)')
STRIDE = 396


def names(start):
    archive = start.read_bytes()
    table = read_archive(archive)
    db = decode_lzs(member(archive, table, 'database.lzs'))
    mitem = member(db, read_archive(db), 'mitem.dat')
    count, same = struct.unpack_from('<II', mitem)
    if count != same or count != 780 or len(mitem) != 8 + count * STRIDE:
        raise ValueError(f'Unexpected item table in {start.name}')
    rows = {}
    for pos in range(8, len(mitem), STRIDE):
        item_id = struct.unpack_from('<H', mitem, pos + 380)[0]
        icon = struct.unpack_from('<H', mitem, pos + 390)[0]
        category = mitem[pos + 382]
        name = mitem[pos:pos + NAME_CAPACITY].split(b'\x00', 1)[0]
        if item_id in rows or not name or len(name) >= NAME_CAPACITY:
            raise ValueError(f'Bad item definition {item_id} in {start.name}')
        rows[item_id] = ((icon, category), name)
    return rows


def find_save_paths(directory):
    groups = {}
    for path in directory.iterdir():
        model = SAVE_FILE.fullmatch(path.name)
        if not model or not path.is_file() or path.is_symlink():
            continue
        groups.setdefault(model['slot'], {})[int(model['part'])] = path
    for slot, paths in sorted(groups.items()):
        if sorted(paths) != [0, 1, 2]:
            raise ValueError(f'Slot {slot} does not contain all three data files')
        yield slot, [paths[part] for part in range(3)]


def is_equipment(offset):
    return any(offset >= start and (offset - start) % UNIT_SIZE in range(0, 4 * ITEM_SIZE, ITEM_SIZE)
               for start in ARMY_STARTS)


def find_items(data, current):
    # Match the save structure and the template's ID, icon and resident/category byte.
    for match in NAME_BYTES.finditer(data):
        offset = match.start()
        if offset < ARMY_STARTS[0]:
            continue
        group = 'bag/storage' if offset >= FIRST_BAG_NAME else 'equipment'
        if group == 'equipment' and not is_equipment(offset):
            continue
        raw = match[0]
        try:
            raw.decode('utf-8')
        except UnicodeDecodeError:
            continue
        item_id = struct.unpack_from('<H', data, offset - 63)[0]
        icon = struct.unpack_from('<H', data, offset - 57)[0]
        if item_id in current and current[item_id][0] == (icon, data[offset - 29]):
            yield offset, item_id, group, raw


def plan(data, current, aliases, decode, original_hashes):
    edits, items = [], []
    for pos, item_id, group, raw in find_items(data, current):
        target = current[item_id][1]
        label = 'current'
        if raw != target:
            digest = hashlib.sha256(raw).hexdigest()
            label = 'original' if digest == original_hashes[item_id] else 'old-patch'
            if digest not in aliases[item_id]:
                label = 'unknown-or-custom'
            else:
                end = pos + max(len(raw), len(target)) + 1
                if not any(data[pos + len(raw):end]):
                    edits.append((pos, end, target.ljust(end - pos, b'\x00')))
                else:
                    label = 'unexpected-padding'
        items.append({'offset': pos, 'item_id': item_id, 'group': group, 'status': label,
                      'previous': decode(raw), 'current': decode(target)})
    out = bytearray(data)
    for start, end, new in edits:
        out[start:end] = new
    return bytes(out), items, len(edits)


def emulator_running():
    if os.name != 'nt':
        return False
    check = subprocess.run(['tasklist.exe', '/FI', 'IMAGENAME eq Vita3K.exe', '/FO', 'CSV', '/NH'],
                           capture_output=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return b'"vita3k.exe"' in check.stdout.lower()


def backup_and_replace(directory, backup, updates):
    if emulator_running():
        raise RuntimeError('Close Vita3K before updating saves')
    for path, before, _ in updates:
        if path.read_bytes() != before:
            raise RuntimeError(f'Save changed during inspection: {path.name}')
    backup.mkdir(parents=True, exist_ok=False)
    for path in directory.iterdir():
        if path.is_file() and not path.is_symlink():
            shutil.copy2(path, backup / path.name)
    with tempfile.TemporaryDirectory(prefix='.item-names-', dir=directory) as stage:
        stage = Path(stage)
        for path, before, after in updates:
            if (backup / path.name).read_bytes() != before:
                raise RuntimeError(f'Save changed during backup: {path.name}')
            (stage / path.name).write_bytes(after)
        written = []
        try:
            if emulator_running():
                raise RuntimeError('Vita3K started during backup')
            for path, before, after in updates:
                if path.read_bytes() != before:
                    raise RuntimeError(f'Save changed before replacement: {path.name}')
                os.replace(stage / path.name, path)
                written.append(path)
                if path.read_bytes() != after:
                    raise RuntimeError(f'Could not verify {path.name}')
        except BaseException:
            for path in reversed(written):
                source = stage / path.name
                shutil.copy2(backup / path.name, source)
                os.replace(source, path)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--save-dir', required=True, type=Path)
    parser.add_argument('--installed', required=True, type=Path)
    parser.add_argument('--font-map', type=Path, default=ROOT / 'font-map.0.1.8.local.json')
    parser.add_argument('--legacy', action='append', type=Path, default=[])
    parser.add_argument('--backup', type=Path, help='Create a backup and apply the changes')
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    read_game(GAME)
    alias_index = build_alias_index(GAME, [args.installed, *args.legacy])
    report = reconcile(args.save_dir, args.installed, alias_index,
                       json.loads(args.font_map.read_text(encoding='utf-8')), args.backup)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    for slot, info in report['slots'].items():
        print(f"{slot}: {len(info['entries'])} saved item entries, {info['needs_update']} need updated names")


def build_alias_index(original, other_versions):
    initial = names(original)
    variants = [names(path) for path in other_versions]
    for variant in variants:
        if variant.keys() != initial.keys() or any(variant[i][0] != row[0] for i, row in initial.items()):
            raise ValueError('An item table has different record IDs or attributes')
    return {str(item): list(dict.fromkeys(hashlib.sha256(table[item][1]).hexdigest()
                                        for table in (initial, *variants))) for item in initial}


def update_default_club(part, font_map):
    """Rename only the original default club fields in the USA save layout."""
    if part[DEFAULT_CLUB - 4:DEFAULT_CLUB - 1] != DEFAULT_CLUB_MARKER:
        return part, 0
    result = bytearray(part)
    updated = 0
    for offset, capacity, english, korean in DEFAULT_CLUB_FIELDS:
        start = DEFAULT_CLUB + offset
        original = english.encode('utf-8') + b'\x00'
        if part[start:start + len(original)] != original:
            continue
        if any(character not in font_map for character in korean):
            continue
        encoded = ''.join(font_map[character][0] for character in korean).encode('utf-8')
        if len(encoded) >= capacity or len(encoded) >= len(original):
            raise ValueError('The default club name does not fit the save field')
        result[start:start + len(original)] = encoded.ljust(len(original), b'\x00')
        updated += 1
    return bytes(result), updated


def world_name_aliases(start):
    original = start.with_name(start.name + '.pre-korean')
    if not original.is_file():
        return (), {}
    original_data = original.read_bytes()
    if hashlib.sha256(original_data).hexdigest() != ORIGINAL_HASH:
        return (), {}

    def table(archive, name, count, stride, offset):
        db = decode_lzs(member(archive, read_archive(archive), 'database.lzs'))
        records = member(db, read_archive(db), name)
        if len(records) != 8 + count * stride or struct.unpack_from('<II', records) != (count, count):
            raise ValueError(f'Unexpected saved world name table: {name}')
        return tuple(records[pos + offset:pos + stride].split(b'\0', 1)[0]
                     for pos in range(8, len(records), stride))

    current = start.read_bytes()
    reps = tuple(zip(table(original_data, 'senator.dat', 98, 98, 1),
                     table(current, 'senator.dat', 98, 98, 1), strict=True))
    stages = {}
    for old, new in zip(table(original_data, 'dungeon.dat', 287, 152, 84),
                        table(current, 'dungeon.dat', 287, 152, 84), strict=True):
        if old and old != new:
            if old in stages and stages[old] != new:
                raise ValueError('A stage has conflicting names in the patch')
            stages[old] = new
    return reps, stages


def update_world_names(part, reps, stages):
    out = bytearray(part)
    count = 0

    def replace_name(pos, old, new, capacity):
        if not old or old == new or max(len(old), len(new)) >= capacity:
            return 0
        end = pos + max(len(old), len(new)) + 1
        if part[pos:pos + len(old)] != old or any(part[pos + len(old):end]):
            return 0
        out[pos:end] = new.ljust(end - pos, b'\0')
        return 1

    for row, (old, new) in enumerate(reps):
        pos = 0xB1041 + row * 78
        if part[pos - 1] == row:
            count += replace_name(pos, old, new, 60)
    for pos in range(0xB3773, 0xB3773 + 288 * 172, 172):
        if part[pos - 1] != 1:
            continue
        old = part[pos:pos + 68].split(b'\0', 1)[0]
        if old in stages:
            count += replace_name(pos, old, stages[old], 68)
    return bytes(out), count


def reconcile(save_dir, installed, alias_index, font_map, backup=None):
    if backup and emulator_running():
        raise RuntimeError('Vita3K를 종료한 뒤 세이브를 갱신하세요.')
    current = names(installed)
    reps, stages = world_name_aliases(installed)
    aliases = {int(key): frozenset(values) for key, values in alias_index.items()}
    original = {int(key): values[0] for key, values in alias_index.items()}
    if current.keys() != aliases.keys():
        raise ValueError('게임의 아이템 목록과 패처의 지원 목록이 일치하지 않습니다.')
    reverse = str.maketrans({glyph: ko for ko, (glyph, _) in font_map.items()})

    def decode(value):
        return normalize(value.decode('utf-8')).translate(reverse)

    updates, report = [], {'slots': {}, 'database_items': len(current), 'applied': False}
    for slot, paths in find_save_paths(save_dir):
        parts = [p.read_bytes() for p in paths]
        if any(len(part) != 1048576 for part in parts):
            raise ValueError(f'Unexpected save file size for slot {slot}')
        data = b''.join(parts)
        changed, items, count = plan(data, current, aliases, decode, original)
        part_size = len(parts[0])
        world_part, changed_world = update_world_names(changed[:part_size], reps, stages)
        club_part, changed_club = update_default_club(changed[part_size:2 * part_size], font_map)
        if changed_club or changed_world:
            changed = world_part + club_part + changed[2 * part_size:]
        report['slots'][slot] = {'entries': items, 'needs_update': count,
                                 'default_club_fields_updated': changed_club,
                                 'world_names_updated': changed_world}
        if count or changed_club or changed_world:
            for i, (path, before) in enumerate(zip(paths, parts, strict=True)):
                after = changed[i * len(before):(i + 1) * len(before)]
                if before != after:
                    updates.append((path, before, after))
    if not report['slots']:
        raise ValueError('No PCSE00022 save data found')
    if backup and updates:
        backup_and_replace(save_dir, backup, updates)
        report['applied'] = True
        report['backup'] = str(backup.resolve())
        report['updated_sha256'] = {p.name: hashlib.sha256(after).hexdigest() for p, _, after in updates}
    return report


if __name__ == '__main__':
    main()
