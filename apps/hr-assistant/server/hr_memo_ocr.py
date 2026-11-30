"""Compare local OCR readings of a meeting note and keep unresolved text visible."""
from collections import Counter
from difflib import SequenceMatcher
from io import BytesIO
from math import ceil, floor
import re

from PIL import Image, ImageFilter, ImageOps

from . import hr_trace, hr_work_media as media


REVIEW_PREFIX = '[이미지 판독 확인] '
LINE_VARIANTS = ((0, 0.95, 0.85), (0, 0.95, 1.24), (4, 0.85, 0.85))
MAX_LINES = 24
MAX_WORDS = 18
REPORT_VERB = re.compile(r'[가-힣]{2,6}(?:하기로|했다|한다|하였다|했습니다|함|했음|됨)')
NUMERIC = re.compile(r'[+-]?\d+(?:[.,:/-]\d+)*')


def comparison_text(text):
    return re.sub(r'\s+', '', text).rstrip('.。．')


def agree_on_line(original, reads):
    original_key = comparison_text(original)
    comparable = {}
    for reading in reads:
        key = comparison_text(reading)
        if key and SequenceMatcher(None, original_key, key, autojunk=False).ratio() >= 0.78:
            comparable.setdefault(key, []).append(reading)
    if not comparable or set(comparable) == {original_key}:
        return original, False
    votes = Counter({key: len(entries) for key, entries in comparable.items()})
    votes[original_key] += 1
    (choice, count), (_, second) = votes.most_common(2)
    if count <= second or count < 2:
        return original, True
    if choice == original_key:
        return original, False
    if NUMERIC.findall(choice) != NUMERIC.findall(original_key):
        return original, True
    return comparable[choice][0], False


def bounds(words):
    return (min(word['x'] for word in words), min(word['y'] for word in words),
            max(word['x'] + word['width'] for word in words), max(word['y'] + word['height'] for word in words))


def crop(image, area, margin):
    left, top, right, bottom = area
    return image.crop((max(0, floor(left) - margin), max(0, floor(top) - margin),
                       min(image.width, ceil(right) + margin), min(image.height, ceil(bottom) + margin)))


def resize(image, sx, sy):
    width, height = min(3000, max(1, round(image.width * sx))), min(3000, max(1, round(image.height * sy)))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def word_crops(image, word, previous):
    left, top, right, bottom = bounds([word])
    size = len(comparison_text(word['text']))
    prefix_width = (right - left) * 2 / size
    whole = resize(crop(image, (left, top, right, bottom), 4), 0.9, 1.2)
    prefix = resize(crop(image, (left, top, left + prefix_width * 0.95, bottom), 2), 1.9, 1)
    context_left = previous['x'] if previous else left
    context = resize(crop(image, (context_left, top, left + prefix_width, bottom), 2), 1.9, 1)
    return [ImageOps.expand(item.filter(ImageFilter.MinFilter(3)), border=26, fill=255)
            for item in (whole, prefix)] + [ImageOps.expand(context, border=26, fill=255)]


def agree_on_word(original, reads):
    key = comparison_text(original)
    alternative = comparison_text(reads[0])
    if (len(alternative) != len(key) or alternative[2:] != key[2:]
            or sum(a != b for a, b in zip(alternative[:2], key[:2])) != 1
            or not REPORT_VERB.fullmatch(alternative)):
        return original, False
    if any(comparison_text(reading).endswith(alternative[:2]) for reading in reads[1:]):
        return alternative + original[len(key):], False
    return original, True


@hr_trace.timed('document_read')
def read(data, extension, image_format):
    words = media.windows_ocr(data, extension, positions=True)
    rows = media.ocr_layout_rows(words)
    if not rows:
        return ''
    with Image.open(BytesIO(data), formats=[image_format]) as source:
        image = ImageOps.grayscale(source)
    lines = [media.ocr_line(row) for row in rows]
    crops, lines_to_read, words_to_read = [], [], []
    for index, row in enumerate(rows[:MAX_LINES]):
        if '\t' in lines[index]:
            continue
        area = bounds(row)
        lines_to_read.append((index, len(crops)))
        crops.extend(resize(ImageOps.expand(crop(image, area, margin), border=28, fill=255), sx, sy)
                     for margin, sx, sy in LINE_VARIANTS)
        for position, word in enumerate(row):
            if len(words_to_read) == MAX_WORDS or not REPORT_VERB.fullmatch(comparison_text(word['text'])):
                continue
            words_to_read.append((index, position, len(crops)))
            previous = row[position - 1] if position else None
            crops.extend(word_crops(image, word, previous))
    reads = media.windows_ocr_crops(crops) if crops else []
    uncertain = set()
    for index, offset in lines_to_read:
        lines[index], review = agree_on_line(lines[index], reads[offset:offset + len(LINE_VARIANTS)])
        if review:
            uncertain.add(index)
    corrected_rows = {}
    for index, position, offset in words_to_read:
        if index in uncertain or comparison_text(lines[index]) != comparison_text(media.ocr_line(rows[index])):
            continue
        word = rows[index][position]
        replacement, review = agree_on_word(word['text'], reads[offset:offset + 3])
        if review:
            uncertain.add(index)
        if replacement != word['text']:
            row = corrected_rows.setdefault(index, list(rows[index]))
            row[position] = {**word, 'text': replacement}
    for index, row in corrected_rows.items():
        if index not in uncertain:
            lines[index] = media.ocr_line(row)
    return media.mask('\n'.join(REVIEW_PREFIX + line if index in uncertain else line
                                for index, line in enumerate(lines)))
