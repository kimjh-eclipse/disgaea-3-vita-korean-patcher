"""Render Korean captions from a local copy of the original opening movie."""

import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from localize import GAME, ROOT


CARDS = (
    (4, 38, None, '니폰이치 소프트웨어 제공', 34),
    (93, 138, 11.45, '화면 앞의 여러분께…\n조명을 어둡게 하고\n잠은 최대한 줄이세요!', 50),
    (138, 149, None, '농담입니다!', 90),
    (149, 195, 11.45, '게임은 밝은 곳에서 즐기고\n플레이 중에는\n틈틈이 쉬어 주세요♪', 50),
)


def title_card(text, point, background, font_path):
    picture = background.copy() if background else Image.new('RGBA', (960, 544), 'black')
    if background:
        picture.alpha_composite(Image.new('RGBA', picture.size, (16, 11, 29, 82)))
    paint_title(picture, text, point, font_path)
    return picture, 0, 0


def paint_title(picture, text, point, font_path):
    font = ImageFont.truetype(str(font_path), point)
    font.set_variation_by_name('Bold')
    draw = ImageDraw.Draw(picture)
    spacing = point // 2
    box = draw.multiline_textbbox((0, 0), text, font=font, spacing=spacing, align='center', stroke_width=2)
    left, top, right, bottom = box
    x = (picture.width - left - right) / 2
    y = (picture.height - top - bottom) / 2
    draw.multiline_text((x, y), text, font=font, fill=(254, 237, 252), spacing=spacing, align='center',
                        stroke_width=2, stroke_fill=(39, 22, 42))


def caption(text, bounds, font_path):
    x0, y0, x1, y1 = bounds
    # OCR coordinates are relative to a crop starting at scan line 409.
    x0, y0 = max(0, x0 - 10) & ~1, (409 + y0 - 5) & ~1
    x1, y1 = min(960, x1 + 10) & ~1, (409 + y1 + 5) & ~1
    size = x1 - x0, y1 - y0
    picture = Image.new('RGBA', size, (27, 17, 25, 255))
    draw = ImageDraw.Draw(picture)
    for point in range(34, 16, -1):
        font = ImageFont.truetype(str(font_path), point)
        font.set_variation_by_name('Bold')
        left, top, right, bottom = draw.multiline_textbbox((0, 0), text, font=font, spacing=4, align='center')
        if right - left <= size[0] - 18 and bottom - top <= size[1] - 10:
            draw.multiline_text(((size[0] - right - left) / 2, (size[1] - bottom - top) / 2),
                                text, font=font, fill=(252, 246, 248, 255), spacing=4, align='center')
            return picture, x0, y0
    raise ValueError(f'Caption does not fit {size}: {text}')


def build(source, output, font, cues):
    if source.resolve() == output.resolve():
        raise ValueError('Choose a separate output path for the localized movie')
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory(prefix='d3-opening-') as stage:
        inputs, filters = [], []
        edits = []
        for start, end, reference, text, point in CARDS:
            background = None
            if reference is not None:
                frame = subprocess.run([ffmpeg, '-v', 'error', '-ss', str(reference), '-i', str(source),
                                        '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-'],
                                       check=True, capture_output=True)
                background = Image.frombytes('RGBA', (960, 544), frame.stdout)
            edits.append((start, end, title_card(text, point, background, font)))
        edits.extend((start, end, caption(text, box, font)) for start, end, box, text in cues)
        previous_end = 0
        for idx, (start, end, (picture, x, y)) in enumerate(edits, 1):
            if not previous_end <= start < end:
                raise ValueError('Caption cues out of order')
            previous_end = end
            path = Path(stage) / f'caption-{idx}.png'
            picture.save(path)
            inputs.extend(['-i', str(path)])
            previous = '0:v' if idx == 1 else f'v{idx - 1}'
            filters.append(f"[{previous}][{idx}:v]overlay={x}:{y}:enable='gte(t,{start / 8})*lt(t,{end / 8})'[v{idx}]")
        subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'warning', '-y', '-i', str(source), *inputs,
                        '-filter_complex', ';'.join(filters), '-map', '0:a:0', '-map', f'[v{len(edits)}]',
                        '-c:a', 'copy', '-c:v', 'libx264', '-profile:v', 'main', '-level:v', '3.1',
                        '-pix_fmt', 'yuv420p', '-preset', 'fast', '-crf', '17', '-color_primaries', 'bt709',
                        '-colorspace', 'bt709', '-color_trc', 'bt709', '-movflags', '+faststart',
                        '-video_track_timescale', '2997', '-brand', 'mp42', str(output)], check=True)
    with output.open('rb') as handle:
        print(f'{len(edits)} opening cues; SHA-256: {hashlib.file_digest(handle, "sha256").hexdigest()}')


def bake_layers(output, font):
    """Package lettering only. Illustrated backdrops come from the installed video."""
    cues = json.loads((ROOT / 'opening-ko.json').read_text(encoding='utf-8'))
    output.mkdir(parents=True)
    layers = []
    for start, end, reference, text, point in CARDS:
        if reference is None:
            graphic = title_card(text, point, None, font)[0]
        else:
            graphic = Image.new('RGBA', (960, 544), (16, 11, 29, 82))
            paint_title(graphic, text, point, font)
        layers.append((start, end, reference, graphic, 0, 0))
    for start, end, bounds, text in cues:
        layers.append((start, end, None, *caption(text, bounds, font)))
    recipe = []
    for index, (start, end, reference, graphic, x, y) in enumerate(layers):
        filename = f'caption-{index:02}.png'
        graphic.save(output / filename, optimize=True)
        recipe.append(dict(start=start / 8, end=end / 8, sample=reference, layer=filename, x=x, y=y))
    (output / 'recipe.json').write_text(json.dumps(recipe, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=GAME.with_name('dis3.mp4'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--font', type=Path, default=Path('C:/Windows/Fonts/NotoSansKR-VF.ttf'))
    args = parser.parse_args()
    build(args.source, args.output, args.font, json.loads((ROOT / 'opening-ko.json').read_text(encoding='utf-8')))
