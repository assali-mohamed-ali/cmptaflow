"""Conservative local glyph matching for isolated Arabic-Indic printed monetary tokens."""
from functools import lru_cache
from itertools import groupby
from math import log
import re

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat


def _ink(text, font):
    mask = Image.new("L", (max(120, len(text) * 80), 110))
    ImageDraw.Draw(mask).text((5, 5), text, font=font, fill=255)
    mask = mask.point(lambda value: 255 if value >= 128 else 0)
    return mask.crop(mask.getbbox()) if mask.getbbox() else None


def _distance(left, right):
    aspect = abs(log((left.width / left.height) / (right.width / right.height)))
    size = (24, 32)
    diff = ImageChops.difference(left.resize(size), right.resize(size))
    return ImageStat.Stat(diff).mean[0] / 255 + .25 * aspect


@lru_cache(maxsize=1)
def _alphabets():
    result = []
    for name in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            font = ImageFont.truetype(name, 48)
        except OSError:
            continue
        alphabet = {char: _ink(char, font) for char in "٠١٢٣٤٥٦٧٨٩٫"}
        if all(alphabet.values()):
            result.append((font, alphabet))
    return result


def read_amount(crop):
    ink = crop.convert("L").point(lambda value: 255 if value < 128 else 0)
    bounds = ink.getbbox()
    if not bounds or ink.width > 650 or ink.height > 140:
        return None
    ink = ink.crop(bounds)
    glyphs = []
    x = 0
    for present, columns in groupby(ink.getprojection()[0]):
        end = x + sum(1 for _ in columns)
        if present:
            piece = ink.crop((x, 0, end, ink.height))
            glyphs.append(piece.crop(piece.getbbox()))
        x = end
    if not 5 <= len(glyphs) <= 16:
        return None
    candidates = set()
    for font, alphabet in _alphabets():
        chars = []
        for glyph in glyphs:
            scores = sorted((_distance(glyph, template), char) for char, template in alphabet.items())
            if scores[0][0] > .27 or scores[1][0] - scores[0][0] < .035:
                break
            chars.append(scores[0][1])
        text = "".join(chars)
        if len(chars) == len(glyphs) and re.fullmatch("[٠-٩]+٫[٠-٩]{3}", text):
            if _distance(ink, _ink(text, font)) < .16:
                candidates.add(text)
    return candidates.pop() if len(candidates) == 1 else None
