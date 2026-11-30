"""Fill the cells of the three retained business-report HWP originals."""
from base64 import b64encode
from datetime import date
from hashlib import sha256
from importlib.util import find_spec
from io import BytesIO
import os
from pathlib import Path
import re
from struct import pack_into, unpack_from
from tempfile import TemporaryDirectory

from .hr_report_document import item_lines, table_rows
from .hr_report_profiles import PROFILES
from .hr_paths import WORKSPACE


TRANSCRIPT_PROFILES = {'minutes': 'memo_minutes', 'meeting_report': 'memo_result'}

SOURCE_FILES = {
    'weekly_meeting': ('기업마당_주간업무실적보고서.hwp',
                       'abfa8efe9268774cccf982cbe52e09f5c4ad25e931e634f7eb74d7bd7f576e21'),
    'memo_minutes': ('기업마당_회의록_기본서식.hwp',
                     '4082bd5663be0fcbe05b80fc6ee873aebf97bfd27cbc5500f15b6a941e8bcc96'),
    'memo_result': ('기업마당_회의결과보고서.hwp',
                    '3cc2b7b258b0c44e265161f3bf1b4f37c072e486cb5828a455ed73385893417d'),
}
DEFAULT_DIRECTORY = WORKSPACE/'outputs/klink_corporate_meeting_forms_20261125'
MISSING = '미기재'
WEEKDAY = re.compile(r'\(([월화수목금토일])\)|([월화수목금토일])요일')
FULL_DATE = re.compile(r'\s*(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?\s*')
SHORT_DATE = re.compile(r'\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?\s*')


class OriginalFormUnavailable(ValueError):
    pass


def template_path(profile):
    configured = os.getenv('KLINK_MEMO_HWP_DIR')
    directory = Path(configured) if configured else DEFAULT_DIRECTORY
    return directory / SOURCE_FILES[profile][0]


def available(profile):
    return profile in SOURCE_FILES and find_spec('hwpkit') is not None and template_path(profile).is_file()


def bullets(values, key):
    return '\n'.join('• ' + line for line in item_lines(values.get(key, '')))


def joined(*blocks):
    return '\n'.join(block for block in blocks if block) or MISSING


def titled(label, content):
    return f'[{label}]\n{content}' if content else ''


def report_rows(profile, key, values):
    section = next(section for section in PROFILES[profile].sections if section.key == key)
    return table_rows(section, item_lines(values.get(key, '')))[1:]


def weekday(value, reference_dates=''):
    if explicit := WEEKDAY.search(value):
        return '월화수목금토일'.index(explicit[1] or explicit[2])
    if numeric := FULL_DATE.fullmatch(value):
        year, month, day = map(int, numeric.groups())
    elif short := SHORT_DATE.fullmatch(value):
        month, day = map(int, short.groups())
        years = {int(match[1]) for match in FULL_DATE.finditer(reference_dates) if int(match[2]) == month}
        if len(years) != 1:
            return None
        year = years.pop()
    else:
        return None
    try:
        return date(year, month, day).weekday()
    except ValueError:
        return None


def weekly_cells(values):
    # The original has five merged date cells, each spanning two task rows.
    cells = {14: values.get('period') or MISSING, 16: values.get('department') or MISSING,
             18: values.get('author') or MISSING}
    by_date = {}
    for date_text, *task in report_rows('weekly_meeting', 'performance', values):
        by_date.setdefault(date_text, []).append(task)
    date_paragraphs = (27, 39, 51, 63, 75)
    assigned, undated, overflow = {}, [], []
    reference_dates = '\n'.join(filter(None, (values.get('period'), values.get('day'))))
    for date_text, tasks in by_date.items():
        day = weekday(date_text, reference_dates)
        if day is None:
            undated.extend((date_text, tasks[start:start + 2]) for start in range(0, len(tasks), 2))
        elif day < len(date_paragraphs) and day not in assigned:
            assigned[day] = (date_text, tasks[:2], not WEEKDAY.search(date_text))
            overflow.extend((date_text, task) for task in tasks[2:])
        else:
            overflow.extend((date_text, task) for task in tasks)
    remaining_days = [day for day in range(len(date_paragraphs)) if day not in assigned]
    for day, (date_text, tasks) in zip(remaining_days, undated):
        assigned[day] = (date_text, tasks, False)
    for date_text, tasks in undated[len(remaining_days):]:
        overflow.extend((date_text, task) for task in tasks)
    for day, (date_text, tasks, keep_weekday) in assigned.items():
        date_paragraph = date_paragraphs[day]
        cells[date_paragraph] = date_text
        if not keep_weekday:
            cells[date_paragraph + 1] = ' '
        for row, task in enumerate(tasks):
            start = date_paragraph + 2 + 5 * row
            cells.update((start + column, value) for column, value in enumerate(task))
    continuation = [
        f'• {date_text} / {name} / {content} / 평가 {assessment} / 진행률 {progress} / 누적 진행률 {cumulative}'
        for date_text, (name, content, assessment, progress, cumulative) in overflow
    ]
    cells[90] = joined(bullets(values, 'risks'), titled('확인 필요', bullets(values, 'review')))
    cells[91] = joined(bullets(values, 'plan'))
    cells[92] = joined(bullets(values, 'directions'), titled('결정 사항', bullets(values, 'decisions')),
                       titled('후속 조치', bullets(values, 'actions')),
                       titled('추가 진행 업무', '\n'.join(continuation)))
    return cells


def minutes_cells(values):
    people = report_rows('memo_minutes', 'participants', values)
    if len(people) == 1 and people[0][0] == people[0][1] == people[0][3] == MISSING:
        # Earlier saved minutes stored an unstructured comma-separated list.
        names = [name.strip() for name in people[0][2].split(',') if name.strip()]
        people = [(MISSING, MISSING, name, MISSING) for name in names]
    cells = {
        4: ': ' + (values.get('department') or MISSING),
        6: ': ' + (values.get('author') or MISSING),
        11: values.get('day') or MISSING,
        13: values.get('time') or MISSING,
        15: values.get('place') or MISSING,
        17: values.get('subject') or MISSING,
        19: '■ 회의참석자 ' + (f'({len(people)}명)' if people else '(미기재)'),
        52: joined(bullets(values, 'discussion'), titled('확인 필요', bullets(values, 'review'))),
        56: joined(bullets(values, 'decisions'), titled('후속 조치', bullets(values, 'actions'))),
    }
    if company := values.get('company'):
        cells[58] = company
    # Keep the original six rows. A longer list continues within the last row.
    if len(people) > 6:
        people = people[:5] + [tuple('\n'.join(column) for column in zip(*people[5:]))]
    for start, row in zip((25, 29, 33, 37, 41, 45), people):
        cells.update((start + column, value) for column, value in enumerate(row))
    return cells


def result_cells(values):
    cells = {
        11: '• 회의일자 : ' + (values.get('day') or MISSING),
        12: '• 회의장소 : ' + (values.get('place') or MISSING),
        13: '• 회의참석자 : ' + (values.get('participants') or MISSING),
        16: values.get('subject') or MISSING,
        18: joined(titled('회의 목적', bullets(values, 'purpose')), bullets(values, 'activities')),
        20: joined(bullets(values, 'opinions')),
        24: joined(bullets(values, 'outcomes'), titled('결정 사항', bullets(values, 'decisions')),
                   titled('후속 조치', bullets(values, 'actions')), titled('미결 사항', bullets(values, 'risks'))),
        26: joined(bullets(values, 'materials')),
        28: joined(bullets(values, 'remarks'), titled('확인 필요', bullets(values, 'review'))),
    }
    department, author = values.get('department'), values.get('author')
    if department or author:
        cells[11] = (f'• 부서명 : {department or MISSING}    작성자 : {author or MISSING}\n'
                     + cells[11])
    if reported_on := values.get('reported_on'):
        cells[30] = reported_on
    if company := values.get('company'):
        cells[33] = company
    return cells


CELL_VALUES = {'weekly_meeting': weekly_cells, 'memo_minutes': minutes_cells, 'memo_result': result_cells}


def compound_file_bytes(data):
    # CFB v3 reserves its directory-sector count. hwpkit 1.0.0 writes the
    # physical count there, which Hancom 2010 rejects.
    if unpack_from('<H', data, 26)[0] == 3 and unpack_from('<I', data, 40)[0]:
        header = bytearray(data[:512])
        pack_into('<I', header, 40, 0)
        return bytes(header) + data[512:]
    return data


def original_layout(records, filled):
    from hwpkit import TAG_PARA_HEADER, extract_text, index_paragraphs

    table_tag, cell_tag = 77, 72
    paragraphs = index_paragraphs(records)
    ends = paragraphs[1:] + [len(records)]
    text_at = {
        start: (index, extract_text(records[start:end]).strip())
        for index, (start, end) in enumerate(zip(paragraphs, ends))
    }
    blocks = []
    table = cell = None
    remaining = 0
    for position, record in enumerate(records):
        tag, level, data = record['tag'], record['level'], record['body']
        if tag == TAG_PARA_HEADER:
            index, value = text_at[position]
            if level == 0:
                table = cell = None
                remaining = 0
                # The sample templates contain a hidden layout marker.
                if value and value != 'y':
                    blocks.append(dict(kind='paragraph', text=value))
            elif level == 2 and cell is not None and remaining:
                cell['filled'] |= index in filled
                if value:
                    cell['text'] = '\n'.join(part for part in (cell['text'], value) if part)
                remaining -= 1
        elif tag == table_tag and level == 2:
            rows, columns = unpack_from('<2H', data, 4)
            table = dict(kind='table', columns=columns, rows=[[] for _ in range(rows)])
            blocks.append(table)
        elif tag == cell_tag and level == 2 and table is not None:
            # The pinned originals use the same HWP 5.0 cell descriptor.
            remaining = unpack_from('<H', data)[0]
            column, row, colspan, rowspan = unpack_from('<4H', data, 8)
            cell = dict(column=column, colspan=colspan, rowspan=rowspan, text='', filled=False)
            table['rows'][row].append(cell)
    for block in blocks:
        if block['kind'] == 'table':
            for row in block['rows']:
                row.sort(key=lambda cell: cell['column'])
    return blocks


def _render(profile, values, *, with_layout=False):
    if not available(profile):
        raise OriginalFormUnavailable('원본 한글 양식 파일과 HWP 처리 라이브러리를 확인해 주세요.')
    from hwpkit import compress, decompress, extract_text, file_header_compressed, index_paragraphs
    from hwpkit import parse, replace_text, section0_sid, serialize
    from hwpkit.cfb import dump, find_entry, load

    try:
        template = template_path(profile).read_bytes()
        if sha256(template).hexdigest() != SOURCE_FILES[profile][1]:
            raise OriginalFormUnavailable('등록한 원본 한글 양식의 버전을 확인해 주세요.')
        entries = load(BytesIO(template))
        section = entries[section0_sid(entries)]
        compressed = file_header_compressed(entries)
        records = parse(decompress(section.data) if compressed else section.data)
        filled = CELL_VALUES[profile](values)
        for index, value in filled.items():
            # Text positions belong to the exact original version checked above.
            text = value.replace('\t', ' ').replace('\r\n', '\n').replace('\r', '\n')
            replace_text(records, index, text)
            length = len(text.encode('utf-16-le')) // 2 + 1
            if length != len(text) + 1:
                # HWP counts UTF-16 code units, including the paragraph end.
                paragraph = records[index_paragraphs(records)[index]]
                body = bytearray(paragraph['body'])
                pack_into('<I', body, 0, (unpack_from('<I', body)[0] & 0x80000000) | length)
                paragraph['body'] = bytes(body)
        preview = find_entry(entries, 'PrvText')
        if preview is not None:
            summary = extract_text(records).replace('\n', '\r\n').encode('utf-16-le', errors='surrogatepass')
            entries[preview].data = summary[:2048].decode('utf-16-le', errors='ignore').encode('utf-16-le')
        body = serialize(records)
        section.data = compress(body) if compressed else body
        layout = original_layout(records, filled) if with_layout else None
        with TemporaryDirectory(prefix='klink-memo-hwp-') as folder:
            output = Path(folder) / 'filled.hwp'
            dump(entries, output)
            return compound_file_bytes(output.read_bytes()), layout
    except OriginalFormUnavailable:
        raise
    except (OSError, ValueError, RuntimeError, IndexError) as error:
        raise OriginalFormUnavailable('원본 한글 양식에 보고서를 작성하지 못했어요.') from error


def render(profile, values):
    return _render(profile, values)[0]


def prepare(profile, values):
    try:
        document, layout = _render(profile, values, with_layout=True)
    except OriginalFormUnavailable as error:
        return dict(status='unavailable', message=str(error))
    return dict(status='ready', filename=f'klink-{profile}-original.hwp',
                content=b64encode(document).decode('ascii'), layout=layout)
