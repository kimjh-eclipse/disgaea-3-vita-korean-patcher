"""Localize the US opening narration and comic in their original animation slots."""

import argparse
import hashlib
import json
import struct
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from localize import GAME, ROOT, member, read_archive

ANIMATION_ARCHIVE = GAME.parent / "ANM.dat"


def image_slot(data, image_id, palette_id):
    last_header, _, image_count, palette_count = struct.unpack_from("<4I", data)
    pixels_base = last_header + 16
    headers = pixels_base - (image_count + palette_count) * 16
    if not 0 <= image_id < image_count or not 0 <= palette_id < palette_count:
        raise ValueError("Invalid animation image or palette index")
    image_header = headers + image_id * 16
    palette_header = headers + (image_count + palette_id) * 16
    width, height = struct.unpack_from("<HH", data, image_header + 4)
    image_start = pixels_base + struct.unpack_from("<I", data, image_header + 12)[0]
    palette_start = pixels_base + struct.unpack_from("<I", data, palette_header + 12)[0]
    if data[image_header] != 9 or data[palette_header] != 0:
        raise ValueError("Expected an indexed 8-bit animation texture")
    indices = np.frombuffer(data, dtype=np.uint8, count=width * height, offset=image_start)
    indices = indices.reshape(height, width)
    palette = np.frombuffer(data, dtype=np.uint8, count=1024, offset=palette_start).reshape(256, 4)
    return image_start, indices, palette[:, [3, 2, 1, 0]]


def find_runs(row_mask):
    starts = np.flatnonzero(row_mask & ~np.r_[False, row_mask[:-1]])
    ends = np.flatnonzero(row_mask & ~np.r_[row_mask[1:], False]) + 1
    return [(int(x), int(y)) for x, y in zip(starts, ends, strict=True)]


def rasterize(text, width, height, font_path, size_cap, *, outline=0, shaded=False):
    canvas = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(canvas)
    for size in range(size_cap, 11, -1):
        font = ImageFont.truetype(str(font_path), size)
        font.set_variation_by_name("Bold")
        gap = max(3, size // 10)
        box = draw.multiline_textbbox((0, 0), text, font=font, spacing=gap,
                                     align="center", stroke_width=outline)
        x0, y0, x1, y1 = box
        if x1 - x0 <= width - 4 and y1 - y0 <= height - 4:
            x = (width - x1 + x0) // 2 - x0
            y = (height - y1 + y0) // 2 - y0
            draw.multiline_text(
                (x, y), text, font=font, align="center", spacing=gap,
                fill=(8, 0, 0, 255), stroke_width=outline,
                stroke_fill=(255, 255, 255, 173) if shaded else (255, 255, 255, 255),
            )
            return np.asarray(canvas)
    raise ValueError(f"Cannot fit text in {width}x{height}: {text}")


def to_palette(rgba, palette):
    colors, inverse = np.unique(rgba.reshape(-1, 4), axis=0, return_inverse=True)

    def premultiply(values):
        values = values.astype(np.float32)
        values[:, :3] *= values[:, 3:] / 255
        values[:, 3] *= 1.5
        return values

    distances = premultiply(colors)[:, None, :] - premultiply(palette)[None, :, :]
    matches = np.sum(distances * distances, axis=2).argmin(axis=1)
    return matches[inverse].reshape(rgba.shape[:2]).astype(np.uint8)


def write_narration(data, translations, font_path):
    offset, original, palette = image_slot(data, 0, 0)
    alpha = palette[original, 3]
    spans = find_runs(np.any(alpha > 12, axis=1))
    if len(spans) != len(translations) or original.shape != (1920, 1280):
        raise ValueError("Opening narration does not match the US sprite layout")
    patched = original.copy()
    for (top, bottom), text in zip(spans, translations, strict=True):
        visible = np.flatnonzero(np.any(alpha[top:bottom] > 12, axis=0))
        right = int(visible[-1] + 1)
        rgba = rasterize(text, right, bottom - top, font_path, 46, outline=3, shaded=True)
        patched[top:bottom, :right] = to_palette(rgba, palette)
    data[offset:offset + original.size] = patched.tobytes()
    return patched, palette


def modal_index(indices, accepted):
    counts = np.bincount(indices[accepted], minlength=256)
    if not counts.max():
        raise ValueError("No matching original color in comic rectangle")
    return int(counts.argmax())


def patch_comic(original, palette, edits, font_path):
    patched = original.copy()
    for rect, style, text in edits:
        x0, y0, x1, y1 = rect
        target = patched[y0:y1, x0:x1]
        colors = palette[target]
        brightness = colors[:, :, :3].mean(axis=2)
        solid = colors[:, :, 3] > 145
        if style == "bubble":
            paper = modal_index(target, solid & (brightness > 210))
            ink = modal_index(target, solid & (brightness < 125))
            outside = Image.new("L", (solid.shape[1] + 2, solid.shape[0] + 2))
            outside.paste(Image.fromarray(np.uint8(solid) * 255), (1, 1))
            ImageDraw.floodfill(outside, (0, 0), 128)
            boundary = (np.asarray(outside)[1:-1, 1:-1] == 128)
            exterior = Image.fromarray(np.uint8(boundary) * 255)
            interior = np.asarray(exterior.filter(ImageFilter.MaxFilter(5))) == 0
            for size in (60, 38, 32, 28, 24, 20, 16):
                mask = rasterize(text, x1 - x0, y1 - y0, font_path, size)[:, :, 3] > 106
                if np.all(interior[mask]):
                    break
            else:
                raise ValueError(f"Localized lettering would overlap a bubble edge: {text}")
            target[interior] = paper
            target[mask] = ink
        else:
            transparent = modal_index(target, ~solid & (colors[:, :, 3] < 9))
            if style == "clear":
                target[:, :] = transparent
                continue
            if style == "black":
                opaque = np.flatnonzero(palette[:, 3] == 255)
                ink = int(opaque[palette[opaque, :3].sum(axis=1).argmin()])
            else:
                ink = modal_index(target, solid & (brightness > (170 if style == "light" else 38)))
            outline = 2 if style == "color" else 0
            edge = modal_index(target, solid & (brightness < 90)) if outline else ink
            target[:, :] = transparent
            rgba = rasterize(text, x1 - x0, y1 - y0, font_path, 59, outline=outline)
            target[(rgba[:, :, 3] > 100) & (rgba[:, :, 0] < 100)] = ink
            target[(rgba[:, :, 3] > 100) & (rgba[:, :, 0] >= 100)] = edge
    return patched


def write_comic(data, edits, font_path):
    previews = {}
    for image_id in sorted({edit[0] for edit in edits}):
        group = [edit for edit in edits if edit[0] == image_id]
        palettes = {edit[1] for edit in group}
        if len(palettes) != 1:
            raise ValueError("Each comic atlas must use one reference palette")
        start, original, palette = image_slot(data, image_id, palettes.pop())
        patched = patch_comic(original, palette, [edit[2:] for edit in group], font_path)
        data[start:start + original.size] = patched.tobytes()
        previews[image_id] = (patched, palette)
    return previews


def save_preview(path, preview):
    pixels, palette = preview
    rendered = Image.fromarray(palette[pixels], "RGBA")
    rendered.thumbnail((1000, 1200))
    background = Image.new("RGBA", rendered.size, (70, 83, 103, 255))
    background.alpha_composite(rendered)
    background.save(path)


def build(source, output, font_path, previews):
    original = source.read_bytes()
    table = read_archive(original)
    texts = json.loads((ROOT / "intro-ko.json").read_text(encoding="utf-8"))
    result = bytearray(original)
    for entry, operation, messages in (
        ("anm0102.dat", write_narration, texts["narration"]),
        ("anm0101.dat", write_comic, texts["comic"]),
    ):
        _, offset, size = table[entry]
        data = bytearray(member(original, table, entry))
        preview = operation(data, messages, font_path)
        if len(data) != size:
            raise ValueError("Animation payload changed size")
        result[offset:offset + size] = data
        if previews:
            sheets = preview if isinstance(preview, dict) else {0: preview}
            for index, sheet in sheets.items():
                save_preview(previews / f"{entry}-{index}.png", sheet)
    if len(result) != len(original) or read_archive(result) != table:
        raise ValueError("Animation archive layout changed")
    output.write_bytes(result)
    print(f"Narration lines: {len(texts['narration'])}; comic lettering regions: {len(texts['comic'])}")
    print(f"SHA-256: {hashlib.sha256(result).hexdigest()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ANIMATION_ARCHIVE)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--previews", type=Path)
    parser.add_argument("--font", type=Path, default=Path("C:/Windows/Fonts/NotoSansKR-VF.ttf"))
    args = parser.parse_args()
    if args.previews:
        args.previews.mkdir(parents=True, exist_ok=True)
    build(args.source, args.output, args.font, args.previews)


if __name__ == "__main__":
    main()
