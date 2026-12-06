"""Replace text in the game's original indexed subtitle rectangles."""

import argparse
import hashlib
import json
import struct
from pathlib import Path

import numpy as np
from PIL import Image

from audit_localization import STORY_ATLASES
from build_intro import image_slot, rasterize, to_palette
from localize import ROOT, member, read_archive


def rectangles(data):
    _, _, images, palettes, sections = struct.unpack_from('<5I', data)
    base = 32
    first_image = first_palette = 0
    for section in range(sections):
        size = struct.unpack_from('<I', data, base)[0]
        offsets = struct.unpack_from('<10I', data, base + 28)
        palette_table, image_table, uv_table, uv_end = offsets[3:7]
        image_count = (uv_table - image_table) // 12
        palette_count = (image_table - palette_table) // 8
        for index, pos in enumerate(range(uv_table, uv_end, 16)):
            image, palette, _, _, x, y, width, height = struct.unpack_from('<8H', data, base + pos)
            if width and height and image < image_count and palette < palette_count:
                yield f'{section}:{index}', first_image + image, first_palette + palette, (x, y, width, height)
        first_image += image_count
        first_palette += palette_count
        base += size
    if (first_image, first_palette) != (images, palettes):
        raise ValueError('Animation subsection texture counts did not match the archive')


def extract_crops(data, name, output):
    textures = {}
    seen = set()
    for key, image, palette, rect in rectangles(data):
        if (image, palette, rect) in seen:
            continue
        seen.add((image, palette, rect))
        if (image, palette) not in textures:
            _, indices, colors = image_slot(data, image, palette)
            textures[image, palette] = Image.fromarray(colors[indices])
        x, y, w, h = rect
        sheet = textures[image, palette]
        if x + w > sheet.width or y + h > sheet.height:
            continue
        piece = sheet.crop((x, y, x + w, y + h))
        background = Image.new('RGBA', (w, h), 'white')
        background.alpha_composite(piece)
        background.convert('RGB').save(output / f"{name}-{key.replace(':', '-')}.png")


def localize_atlas(data, table, font, credits=False):
    specs = {key: (image, palette, box) for key, image, palette, box in rectangles(data)}
    textures = {}
    written = {}
    for key, text in table.items():
        image, palette, rect = specs[key]
        x, y, w, h = rect
        if image not in textures:
            offset, indices, _ = image_slot(data, image, palette)
            textures[image] = offset, indices.copy()
        _, indices = textures[image]
        _, _, colors = image_slot(data, image, palette)
        if x + w > indices.shape[1] or y + h > indices.shape[0]:
            raise ValueError(f'Invalid image rectangle {key}')
        destination = indices[y:y+h, x:x+w]
        if (image, rect) in written:
            if written[image, rect] != text:
                raise ValueError(f'Conflicting text for shared image rectangle {key}')
            continue
        written[image, rect] = text
        rgba = rasterize(text, w, h, font, min(h, 46), outline=3 if h >= 45 else 2, shaded=not credits)
        if credits:
            rgba = rgba.copy()
            rgba[:, :, :3] = 255 - rgba[:, :, :3]
        destination[:, :] = to_palette(rgba, colors)
    for offset, indices in textures.values():
        data[offset:offset + indices.size] = indices.tobytes()
    return len(written)


def build(source, translation, output, font):
    result = bytearray(source.read_bytes())
    table = read_archive(result)
    translations = json.loads(translation.read_text(encoding='utf-8'))
    count = 0
    for name, subtitles in translations.items():
        _, offset, size = table[name]
        data = bytearray(member(result, table, name))
        applied = localize_atlas(data, subtitles, font, credits=name == 'anm1100.dat')
        if len(data) != size:
            raise ValueError(f'Atlas length changed for {name}')
        result[offset:offset + size] = data
        print(f'{name}: {applied} subtitle rectangles', flush=True)
        count += applied
    if read_archive(result) != table:
        raise ValueError('Subtitle patch changed the archive index')
    output.write_bytes(result)
    print(f'{count} total; SHA-256: {hashlib.sha256(result).hexdigest()}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--scan', type=Path)
    parser.add_argument('--translations', type=Path, default=ROOT / 'subtitles-ko.json')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--font', type=Path, default=Path('C:/Windows/Fonts/NotoSansKR-VF.ttf'))
    args = parser.parse_args()
    if args.scan:
        args.scan.mkdir(parents=True, exist_ok=True)
        archive = args.source.read_bytes()
        table = read_archive(archive)
        for name in STORY_ATLASES:
            if name not in ('anm0101.dat', 'anm0102.dat'):
                extract_crops(member(archive, table, name), Path(name).stem, args.scan)
    else:
        if not args.output:
            parser.error('--output is required when building the patch')
        build(args.source, args.translations, args.output, args.font)


if __name__ == '__main__':
    main()
