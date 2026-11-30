"""Write validated report fields into the three registered Word forms."""
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import os
import re
from xml.dom import minidom
from xml.parsers.expat import ExpatError
from zipfile import BadZipFile, ZipFile

from .hr_report_document import MISSING
from .hr_report_hwp import CELL_VALUES


WORD_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
WORD_NAMESPACE = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
XML_NAMESPACE = 'http://www.w3.org/XML/1998/namespace'
DOCUMENT_PART = 'word/document.xml'
SIGN_OFF_GAP_TWIPS = '180'
TEMPLATE_DIRECTORY = Path(os.environ.get('KLINK_MEMO_WORD_DIR') or
                          Path(__file__).with_name('data')/'memo_word_templates')
WORD_TEMPLATES = {
    'weekly_meeting': ('weekly-meeting.docx', '4bf71764a46166f12d5c905f0ff10c45dac9a12a15f8863a099504337faab1b7'),
    'memo_minutes': ('minutes.docx', '465dd243bf7f8f318c1125f17d7be7a87a72b41d62a3db534e66ae723099f722'),
    'memo_result': ('meeting-result.docx', '72ac5088968d9d1803ea2ba68a3aa9f5ad20e2a98a3c3a16a9618e6254b136a7'),
}
INVALID_XML_TEXT = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')


class WordFormUnavailable(ValueError):
    pass


def children(node, name):
    return [child for child in node.childNodes if child.nodeName == f'w:{name}']


def table_cell(table, row, cell, paragraph=0):
    row_node = children(table, 'tr')[row]
    cell_node = children(row_node, 'tc')[cell]
    return children(cell_node, 'p')[paragraph]


def weekly_targets(tables, _paragraphs):
    table = tables[1]
    targets = {
        14: table_cell(table, 0, 1),
        16: table_cell(table, 0, 3),
        18: table_cell(table, 0, 5),
        90: table_cell(table, 14, 0),
        91: table_cell(table, 14, 1),
        92: table_cell(table, 14, 2),
    }
    for week_day, source_index in enumerate((27, 39, 51, 63, 75)):
        first_row = 3 + 2 * week_day
        targets[source_index] = table_cell(table, first_row, 0)
        targets[source_index + 1] = table_cell(table, first_row, 0, 1)
        for task in range(2):
            for column in range(5):
                targets[source_index + 2 + 5 * task + column] = table_cell(
                    table, first_row + task, column + 1
                )
    return targets


def minutes_targets(tables, paragraphs):
    heading, details, attendees, discussion, decisions = tables
    targets = {
        4: table_cell(heading, 0, 2),
        6: table_cell(heading, 1, 2),
        11: table_cell(details, 0, 1),
        13: table_cell(details, 0, 3),
        15: table_cell(details, 1, 1),
        17: table_cell(details, 2, 1),
        19: paragraphs[3],
        52: table_cell(discussion, 0, 0),
        56: table_cell(decisions, 0, 0),
        58: paragraphs[9],
    }
    for row, source_index in enumerate((25, 29, 33, 37, 41, 45), start=1):
        for column in range(4):
            targets[source_index + column] = table_cell(attendees, row, column)
    return targets


def result_targets(tables, paragraphs):
    fields = tables[1]
    return {
        11: paragraphs[1],
        12: paragraphs[2],
        13: paragraphs[3],
        16: table_cell(fields, 0, 1),
        18: table_cell(fields, 1, 1),
        20: table_cell(fields, 2, 1),
        24: table_cell(fields, 3, 1),
        26: table_cell(fields, 4, 1),
        28: table_cell(fields, 5, 1),
        30: paragraphs[5],
        33: paragraphs[7],
    }


WORD_TARGETS = {'weekly_meeting': weekly_targets, 'memo_minutes': minutes_targets, 'memo_result': result_targets}


def set_paragraph_text(paragraph, value):
    document = paragraph.ownerDocument
    runs = children(paragraph, 'r')
    if runs:
        run = runs[0]
        for extra in runs[1:]:
            paragraph.removeChild(extra)
        for child in list(run.childNodes):
            if child.nodeName != 'w:rPr':
                run.removeChild(child)
    else:
        run = document.createElementNS(WORD_NAMESPACE, 'w:r')
        paragraph.appendChild(run)

    text = INVALID_XML_TEXT.sub('', value.replace('\r\n', '\n').replace('\r', '\n'))
    lines = text.split('\n')
    for index, line in enumerate(lines):
        if index:
            run.appendChild(document.createElementNS(WORD_NAMESPACE, 'w:br'))
        part = document.createElementNS(WORD_NAMESPACE, 'w:t')
        part.setAttributeNS(XML_NAMESPACE, 'xml:space', 'preserve')
        part.appendChild(document.createTextNode(line))
        run.appendChild(part)

    for spacing in paragraph.getElementsByTagName('w:spacing'):
        if spacing.getAttribute('w:lineRule') == 'exact':
            spacing.setAttributeNS(WORD_NAMESPACE, 'w:lineRule', 'atLeast')


def filename(profile):
    return f'klink-{profile}-original.docx'


def fill_weekly_meeting_heading(paragraph, values):
    entries = [(label, (values.get(key) or '').strip())
               for key, label in (('subject', '회의명'), ('day', '회의일'))]
    heading = ' · '.join(f'{label} {value}' for label, value in entries if value not in MISSING)
    if heading:
        # The registered form has a blank separator with a 1pt run above the work-period table.
        set_paragraph_text(paragraph, heading)
        run = children(paragraph, 'r')[0]
        size = children(children(run, 'rPr')[0], 'sz')[0]
        size.setAttributeNS(WORD_NAMESPACE, 'w:val', '18')


def render(profile, values):
    name, expected_hash = WORD_TEMPLATES[profile]
    try:
        source = (TEMPLATE_DIRECTORY / name).read_bytes()
    except OSError:
        raise WordFormUnavailable('등록된 Word 양식 파일을 확인해 주세요.') from None
    if sha256(source).hexdigest() != expected_hash:
        raise WordFormUnavailable('등록된 Word 양식의 버전을 확인해 주세요.')

    try:
        output = BytesIO()
        with ZipFile(BytesIO(source)) as package, ZipFile(output, 'w') as filled:
            document = minidom.parseString(package.read(DOCUMENT_PART))
            body = document.getElementsByTagName('w:body')[0]
            paragraphs = children(body, 'p')
            targets = WORD_TARGETS[profile](children(body, 'tbl'), paragraphs)
            for key, value in CELL_VALUES[profile](values).items():
                set_paragraph_text(targets[key], value)
            if profile == 'weekly_meeting':
                fill_weekly_meeting_heading(paragraphs[0], values)
            if profile in {'memo_minutes', 'memo_result'}:
                # The converted form has an oversized empty paragraph above the company line.
                # Leave the populated text and table heights expandable for longer reports.
                props = children(paragraphs[-3], 'pPr')[0]
                children(props, 'spacing')[0].setAttributeNS(WORD_NAMESPACE, 'w:line', SIGN_OFF_GAP_TWIPS)
            for member in package.infolist():
                content = document.toxml(encoding='utf-8') if member.filename == DOCUMENT_PART else package.read(member)
                filled.writestr(member, content)
        return output.getvalue()
    except (BadZipFile, ExpatError, IndexError, KeyError, UnicodeError, ValueError):
        raise WordFormUnavailable('등록된 Word 양식에 보고서를 작성하지 못했어요.') from None


def available(profile):
    return profile in WORD_TEMPLATES and (TEMPLATE_DIRECTORY / WORD_TEMPLATES[profile][0]).is_file()


def prepare(profile, values):
    try:
        content = render(profile, values)
    except WordFormUnavailable as error:
        return dict(status='unavailable', message=str(error))
    return dict(status='ready', filename=filename(profile), content=b64encode(content).decode('ascii'))
