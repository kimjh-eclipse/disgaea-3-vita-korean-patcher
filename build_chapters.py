"""Replace the eight main-story chapter title cards in the USA background archive."""

import argparse
import struct
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from localize import GAME, member, read_archive


CHAPTERS = (
    ("제1화", "마계의 우등생"),
    ("제2화", "마오의 마음"),
    ("제3화", "신입생 대표!"),
    ("제4화", "용사 아르마스"),
    ("제5화", "대전쟁"),
    ("제6화", "결판"),
    ("제7화", "눈에는 눈"),
    ("최종화", "초결전"),
)


def clean_lettering(cards):
    # Each card uses the same frame and illustration. Recover unchanged pixels
    # from the other chapter cards and retouch where their letters overlap.
    x0, x1, y0, y1 = 168, 796, 218, 344
    crops = np.stack([card[y0:y1, x0:x1, :3] for card in cards])
    matches = np.count_nonzero(np.all(crops[:, None] == crops[None, :], axis=-1), axis=1)
    surface = np.take_along_axis(crops, matches.argmax(axis=0)[None, :, :, None], axis=0)[0]
    mask = np.uint8(matches.max(axis=0) <= 3) * 255
    # The last card has "Finale" in an otherwise identical first line.
    # Use its unchanged sides to remove the shared "Chapter" lettering.
    surface[:57] = crops[-1, :57]
    mask[:57] = 0
    mask[0:57, 403-x0:557-x0] = np.uint8(
        np.any(crops[-1, :57, 403-x0:557-x0] != crops[0, :57, 403-x0:557-x0], axis=-1)
    ) * 255
    mask[5:52, 410-x0:551-x0] = 255
    mask = cv2.dilate(mask, np.ones((3, 3), dtype=np.uint8))
    cleaned = cv2.inpaint(np.ascontiguousarray(surface), mask, 4, cv2.INPAINT_TELEA)
    return (slice(y0, y1), slice(x0, x1)), cleaned


def title_card(card, title, subtitle, font_path):
    canvas = Image.fromarray(card, "RGBA")
    glow = Image.new("RGBA", canvas.size)
    text = Image.new("RGBA", canvas.size)
    glow_draw = ImageDraw.Draw(glow)
    text_draw = ImageDraw.Draw(text)
    for string, center, size in ((title, (480, 245), 42), (subtitle, (480, 313), 48)):
        font = ImageFont.truetype(str(font_path), size)
        font.set_variation_by_name("Bold")
        glow_draw.text(center, string, anchor="mm", font=font, fill="#a8e3ff",
                       stroke_width=3, stroke_fill="#a8e3ff")
        text_draw.text(center, string, anchor="mm", font=font, fill="#252744",
                       stroke_width=1, stroke_fill="#93bdd6")
    canvas.alpha_composite(glow.filter(ImageFilter.GaussianBlur(3.2)))
    canvas.alpha_composite(text)
    return canvas


def build(source, output, font, preview):
    original = source.read_bytes()
    archive = read_archive(original)
    names = [f"bg{index:02d}00.txf" for index in range(1, len(CHAPTERS) + 1)]
    cards = []
    for name in names:
        data = member(original, archive, name)
        if len(data) != 16 + 960 * 544 * 4 or struct.unpack_from(">2H", data, 4) != (960, 544):
            raise ValueError(f"Unexpected chapter texture: {name}")
        cards.append(np.frombuffer(data, dtype=np.uint8, offset=16).reshape(544, 960, 4))
    region, cleaned = clean_lettering(cards)
    result = bytearray(original)
    for name, card, (title, subtitle) in zip(names, cards, CHAPTERS, strict=True):
        new_card = card.copy()
        new_card[region[0], region[1], :3] = cleaned
        rendered = title_card(new_card, title, subtitle, font)
        _, offset, size = archive[name]
        result[offset+16:offset+size] = rendered.tobytes()
        if preview and name == names[0]:
            rendered.save(preview)
    if len(result) != len(original) or read_archive(result) != archive:
        raise ValueError("Background archive layout changed")
    output.write_bytes(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=GAME.with_name("BG.dat"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--font", type=Path, default=Path("C:/Windows/Fonts/NotoSansKR-VF.ttf"))
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args()
    build(args.source, args.output, args.font, args.preview)


if __name__ == "__main__":
    main()
