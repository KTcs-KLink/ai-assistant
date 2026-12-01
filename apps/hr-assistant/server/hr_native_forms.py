"""Fill cells in the original institution-published HWP and training roster."""
from io import BytesIO
import re
from xml.dom import minidom
from zipfile import ZipFile

from fastapi import HTTPException

from .hr_original_report import fill_cells
from .hr_public_forms import public_file


def labelled(label, text):
    return f'{label} {text}' if text else ''


def native_hwp(key, values, name='', department=''):
    v = values
    if key == 'candidate_review':
        # The sheet's first data row has eight columns. Scores require a reviewer.
        cells = {75: v.get('candidate'), 82: '\n'.join(filter(None, (v.get('checks'), v.get('note'))))}
        return fill_cells('candidate_scoring', cells)
    if key == 'entry_form':
        cells = {8: f'성  명 : {name}       한  자 :                 영  문 :',
                 14: labelled('소  속 :', v.get('department') or department),
                 57: v.get('day'), 111: labelled('직무', v.get('role')),
                 112: labelled('제출 서류', v.get('checks'))}
        return fill_cells('personnel_record_card', cells)
    if key == 'condolence':
        event, relation = v.get('event_kind'), v.get('relationship')
        cells = {3: v.get('department'), 7: v.get('person')}
        mark = {('결혼', '본인'): 14, ('사망', '본인'): 16, ('사망', '배우자'): 20}.get((event, relation))
        if event == '출산' and relation == '본인':
            mark = 18
        if mark:
            cells[mark] = '○'
        fields = [('경조 구분','event_kind'), ('관계','relationship'), ('경조일','event_date'),
                  ('요청 금액(원)','requested_amount'), ('휴가 요청','leave_request'), ('확인사항','evidence_note')]
        cells[63] = '\n'.join(labelled(label, v[k]) for label, k in fields if v.get(k))
        return fill_cells('condolence_application', cells)
    if key == 'tax_check':
        cells = {3: labelled('성명:', name), 4: labelled('귀속연도', v.get('year')),
                 7: '\n'.join(filter(None, (v.get('checks'), v.get('note'))))}
        return fill_cells('year_end_checklist_2025', cells)
    raise HTTPException(404, '기입할 한글 원본이 없습니다.')


def roster_data():
    _, original = public_file('training_application')
    with ZipFile(BytesIO(original)) as package:
        strings = minidom.parseString(package.read('xl/sharedStrings.xml'))
        names = [''.join(t.firstChild.data for t in si.getElementsByTagName('t') if t.firstChild)
                 for si in strings.getElementsByTagName('si')]
        sheet = minidom.parseString(package.read('xl/worksheets/sheet1.xml'))
    cells = {cell.getAttribute('r'):cell for cell in sheet.getElementsByTagName('c')}
    return original, sheet, names, cells


def training_row(program, day=''):
    if not program:
        return None
    _, _, strings, cells = roster_data()
    def value(ref):
        return strings[int(cells[ref].getElementsByTagName('v')[0].firstChild.data)]
    for row in range(3, 16):
        if ''.join(program.split()).casefold() != ''.join(value('B'+str(row)).split()).casefold():
            continue
        dates = re.findall(r'(\d{1,2})\.(\d{1,2})',value('D'+str(row)))
        if day and (not dates or day != '2026-%02d-%02d' % tuple(map(int, dates[0]))):
            return None
        return row
    return None


def training_xlsx(values, employee):
    row = training_row(values.get('program'), values.get('day'))
    if row is None:
        raise HTTPException(422, '교육명과 일정을 확인해 주세요.')
    original, sheet, strings, cells = roster_data()
    # All course titles, dates, data validation, other sheets and styles are retained.
    for col, value in {'I':employee['department'], 'K':employee['name'], 'Q':values.get('reason')}.items():
        if not value:
            continue
        cell = cells[col+str(row)]
        # Some rows contain a publisher's routing note in Q. Keep it with the request.
        if col == 'Q' and cell.getAttribute('t') == 's':
            index = cell.getElementsByTagName('v')[0].firstChild.data
            old = strings[int(index)]
            value = old + '\n' + value
        for child in list(cell.childNodes):
            cell.removeChild(child)
        cell.setAttribute('t','inlineStr')
        inline = sheet.createElement('is')
        text = sheet.createElement('t')
        text.setAttribute('xml:space','preserve')
        text.appendChild(sheet.createTextNode(value))
        inline.appendChild(text)
        cell.appendChild(inline)
    out = BytesIO()
    with ZipFile(BytesIO(original)) as source, ZipFile(out, 'w') as filled:
        for meta in source.infolist():
            filled.writestr(meta, sheet.toxml(encoding='UTF-8') if meta.filename=='xl/worksheets/sheet1.xml' else source.read(meta))
    return out.getvalue()
