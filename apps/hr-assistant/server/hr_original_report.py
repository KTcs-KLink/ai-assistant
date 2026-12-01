"""Write employee meeting notes into version-pinned, published HWP tables."""
from io import BytesIO
from pathlib import Path
from struct import pack_into, unpack_from
from tempfile import TemporaryDirectory

from fastapi import HTTPException

from . import hr_public_forms, hr_work_media


def render_report(template, values, author, department):
    key = hr_public_forms.CATALOG['chat'][template]['original']
    groups = hr_work_media.classify_lines(hr_work_media.source_lines(values.get('transcript', '')))
    def lines(name):
        return '\n'.join(groups[name])
    subject, day, note = (values.get(field, '') for field in ('subject', 'day', 'note'))
    decisions = '\n'.join(filter(None, (lines('decisions'), lines('actions'))))
    if template == 'minutes':
        cells = {4: ': ' + department, 6: ': ' + author, 11: day, 17: subject,
                 52: '\n'.join(filter(None, (lines('discussion'), note))), 56: decisions}
    else:
        cells = {11: '• 회의일자 : ' + day, 16: subject,
                 18: lines('discussion'), 24: decisions, 28: note}
    return fill_cells(key, cells)


def weekly_report(values):
    period = ' ~ '.join(filter(None, (values.get('start'), values.get('end'))))
    cells = {14: period, 16: values.get('department'), 18: values.get('person'),
             90: values.get('risks'), 91: values.get('plan'), 92: values.get('help')}
    if values.get('performance'):
        # A free-text weekly summary need not belong to a particular weekday.
        cells.update({27: '일자 미지정', 28: ' ', 29: '주간 실적', 30: values['performance']})
    return fill_cells('weekly_business', cells)


def fill_cells(key, cells):
    from hwpkit import compress, decompress, extract_text, file_header_compressed, index_paragraphs
    from hwpkit import parse, replace_text, section0_sid, serialize
    from hwpkit.cfb import dump, find_entry, load

    _, original = hr_public_forms.public_file(key)
    try:
        entries = load(BytesIO(original))
        section = entries[section0_sid(entries)]
        compressed = file_header_compressed(entries)
        records = parse(decompress(section.data) if compressed else section.data)
        for index, text in cells.items():
            if not text:
                continue
            text = text.replace('\t', ' ').replace('\r\n', '\n').replace('\r', '\n')
            replace_text(records, index, text)
            # HWP counts UTF-16 code units, including the paragraph terminator.
            paragraph = records[index_paragraphs(records)[index]]
            body = bytearray(paragraph['body'])
            count = len(text.encode('utf-16-le')) // 2 + 1
            pack_into('<I', body, 0, (unpack_from('<I', body)[0] & 0x80000000) | count)
            paragraph['body'] = bytes(body)
        preview = find_entry(entries, 'PrvText')
        if preview is not None:
            full = extract_text(records).replace('\n', '\r\n').encode('utf-16-le')
            entries[preview].data = full[:2048].decode('utf-16-le', errors='ignore').encode('utf-16-le')
        raw = serialize(records)
        section.data = compress(raw) if compressed else raw
        with TemporaryDirectory(prefix='klink-report-') as folder:
            output = Path(folder) / 'filled.hwp'
            dump(entries, output)
            data = bytearray(output.read_bytes())
        # hwpkit 1.0.0 writes a nonzero reserved sector count for CFB v3.
        if unpack_from('<H', data, 26)[0] == 3:
            pack_into('<I', data, 40, 0)
        return bytes(data)
    except (OSError, ValueError, RuntimeError, IndexError) as error:
        raise HTTPException(503, '등록된 원본 한글 서식에 기입하지 못했어요.') from error
