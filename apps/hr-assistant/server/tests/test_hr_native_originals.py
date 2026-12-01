from datetime import date
from io import BytesIO
from xml.dom import minidom
from zipfile import ZipFile

from server import hr_form_fill as parser
from server import hr_public_forms as originals
from server.hr_native_forms import training_xlsx


def test_roster_preserves_course_rows_and_stores_input_as_text():
    course = '제2기 AI(고급)-생성형AI와 엑셀기반 업무자동화'
    fields = dict(program=course, day='2026-06-16', reason='=1+1')
    assert originals.public_form('chat','training_request',fields)['asset_status']=='fillable_xlsx'
    with ZipFile(BytesIO(training_xlsx(fields, dict(name='신청자',department='인사팀')))) as out:
        _, original = originals.public_file('training_application')
        with ZipFile(BytesIO(original)) as blank:
            sheet='xl/worksheets/sheet1.xml'
            assert all(out.read(n)==blank.read(n) for n in blank.namelist() if n!=sheet)
            def cells(archive):
                root=minidom.parseString(archive.read(sheet))
                return {cell.getAttribute('r'):cell for cell in root.getElementsByTagName('c')}
            old,new=cells(blank),cells(out)
            assert old.keys()==new.keys()
            assert {ref for ref in old if old[ref].toxml()!=new[ref].toxml()}=={'I8','K8','Q8'}
            assert new['Q8'].getAttribute('t')=='inlineStr'
            assert new['Q8'].getElementsByTagName('t')[0].firstChild.data=='=1+1'
    other=originals.public_form('chat','training_request',{**fields,'day':'2026-11-30'})
    assert other['original']['href'].endswith('/training_open_course')


def test_natural_candidate_number_and_explicit_payment_lines():
    _,fields=parser.extract_fields('employee:candidate_files','지원서류 확인표',
        '지원서류 확인표 작성해줘. DEMO-01은 응시원서 제출했고 자기소개서는 누락이야.',date(2026,11,27))
    assert fields['candidate']=='DEMO-01' and '누락' in fields['checks']
    _,fields=parser.extract_fields('approval:purchase','구매 품의서',
        '구매 품의서 작성해줘. 인사팀에서 키보드 2개를 개당 3만원에 구매하려고 해.',date(2026,11,27))
    import json
    row,=json.loads(fields['items'])
    assert fields['department']=='인사팀' and (row['item'],row['quantity'],row['unit_price'])==('키보드','2','30000')


def test_condition_specific_sources_do_not_cross_programs_or_years():
    assert originals.public_form('chat','insurance',dict(event='취득·상실'))['original'] is None
    assert originals.public_form('chat','tax_check',dict(year='2026'))['original'] is None
    assert originals.public_form('chat','allowance_request',dict(work_kind='야간'))['original'] is None
    assert originals.public_form('chat','benefit_request',dict(program='특수근무급식비')) is None
    assert originals.public_form('chat','benefit_request',dict(program='주택자금 대부'))['original']['href'].endswith('/bohun_housing_loan')
