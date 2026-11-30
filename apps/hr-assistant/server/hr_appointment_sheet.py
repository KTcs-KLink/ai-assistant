"""Read the small, single-sheet appointment import format."""

from datetime import date, datetime
from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException

from .hr_appointment_ops import MAX_ROWS


MAX_BYTES = 1024 * 1024
MAX_UNPACKED_BYTES = 8 * MAX_BYTES
HEADERS = ('사번', '발령일', '새 부서', '새 직책', '새 직무', '발령 사유')
FIELDS = ('employee_id', 'day', 'department', 'position', 'role', 'reason')


def check_container(data):
    from defusedxml.ElementTree import fromstring

    with ZipFile(BytesIO(data)) as archive:
        entries = archive.infolist()
        names = [entry.filename.lower() for entry in entries]
        if (len(entries) > 96 or len(names) != len(set(names))
                or sum(entry.file_size for entry in entries) > MAX_UNPACKED_BYTES):
            raise ValueError('WORKBOOK_LIMIT')
        for entry, name in zip(entries, names):
            if any(part in name for part in ('vbaproject', 'externallinks/', 'connections.xml', 'embeddings/')):
                raise ValueError('UNSUPPORTED_CONTENT')
            if name.endswith(('.xml', '.rels')):
                root = fromstring(archive.read(entry), forbid_dtd=True)
                if any(node.get('TargetMode', '').lower() == 'external' for node in root.iter()):
                    raise ValueError('EXTERNAL_RELATIONSHIP')
                if name.startswith('xl/worksheets/') and name.rsplit('/', 1)[-1].endswith('.xml'):
                    for cell in root.iter('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c'):
                        if not len(cell):
                            continue  # Ignore empty cells that carry formatting only.
                        ref = re.fullmatch(r'([A-F])([1-9]\d{0,6})', cell.get('r', ''))
                        if not ref or int(ref[2]) > MAX_ROWS + 1:
                            raise ValueError('WORKSHEET_DIMENSION')


def workbook_rows(filename, data):
    from defusedxml.common import DefusedXmlException
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException
    from xml.etree.ElementTree import ParseError

    if not data or not filename.lower().endswith('.xlsx'):
        raise HTTPException(422, '엑셀 .xlsx 명단을 올려 주세요.')
    if len(data) > MAX_BYTES:
        raise HTTPException(413, '엑셀 명단은 1MB 이하로 올려 주세요.')
    try:
        check_container(data)
        book = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
        try:
            if len(book.sheetnames) != 1 or len(book.worksheets) != 1:
                raise ValueError('ONE_WORKSHEET_REQUIRED')
            grid = book.worksheets[0].iter_rows(min_row=1, max_row=MAX_ROWS+1, max_col=len(HEADERS))
            if tuple(cell.value for cell in next(grid)) != HEADERS:
                raise HTTPException(422, '첫 줄의 열 이름과 순서를 내려받은 양식과 같게 맞춰 주세요.')
            result = []
            for number, cells in enumerate(grid, start=2):
                if all(cell.value is None for cell in cells):
                    continue
                row = dict(row=number, issues=[])
                for field, label, cell in zip(FIELDS, HEADERS, cells):
                    value = cell.value
                    if cell.data_type in {'f', 'e'}:
                        row['issues'].append(f'{label} 셀은 수식이나 오류 대신 값을 입력해 주세요.')
                    elif isinstance(value, str):
                        row[field] = value
                    elif field == 'day' and isinstance(value, date):
                        row[field] = value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
                    elif value is not None:
                        row['issues'].append(f'{label} 셀은 양식에 맞는 값으로 입력해 주세요.')
                result.append(row)
            return result
        finally:
            book.close()
    except (BadZipFile, InvalidFileException, DefusedXmlException, ParseError,
            KeyError, IndexError, OverflowError, RuntimeError, TypeError, ValueError, OSError) as error:
        raise HTTPException(422, f'한 시트에 A~F열의 명단을 최대 {MAX_ROWS}건까지 입력한 .xlsx를 올려 주세요.') from error
