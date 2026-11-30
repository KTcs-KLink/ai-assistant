from base64 import b64decode
from io import BytesIO
from types import SimpleNamespace
from xml.etree import ElementTree
from zipfile import ZipFile

from fastapi import HTTPException
from PIL import Image
from pypdf import PdfReader
import pytest

from server import hr_identity, hr_memo_report as report, hr_report_hwp, hr_report_word
from server.hr_report_profiles import PROFILES
from server.tests.test_hr_employee_work import WORK, client, demo, save


WORD = {'w': hr_report_word.WORD_NAMESPACE}


def word_body(package):
    return ElementTree.fromstring(package.read('word/document.xml')).find('w:body', WORD)


def word_text(element):
    return ''.join(node.text or '' for node in element.findall('.//w:t', WORD))


API = WORK + '/memo-report'
MEMO = '\n'.join((
    '11월 25일 고객지원 주간회의',
    '금요일 배포 확정이라는 얘기도 나왔지만 아직 미정',
    '운영팀에 문구 검토 요청하기',
    '이번 주 기능 검증 8건 완료',
    '다음 주 권한 오류 재현 테스트 예정',
    '수정안을 먼저 반영하기로 합의했다',
    '초안 공유는 지민이 11월 27일까지 맡기로 했다',
))


def quote(segments, index, text=None):
    key = f'M{index}'
    return report.Quote(source_id=key, quote=segments[key] if text is None else text)


def row(section, text, source, *, owner=None, due=None, **cells):
    return report.Row(section=section, text=text, owner=owner, due=due, sources=[source],
                      cells=[report.Cell(key=key, value=value) for key, value in cells.items()])


def extraction(segments):
    return report.Extraction(
        subject=report.Detail(value='고객지원 주간회의', source=quote(segments, 1)),
        day=report.Detail(value='11월 25일', source=quote(segments, 1)),
        participants=[], details=[],
        rows=[
            row('decisions', '금요일 배포 확정', quote(segments, 2, '금요일 배포 확정')),
            row('actions', '운영팀에 문구 검토 요청', quote(segments, 3, '운영팀'), owner='운영팀'),
            row('performance', '기능 검증 8건 완료', quote(segments, 4), task='기능 검증'),
            row('plan', '권한 오류 재현 테스트 예정', quote(segments, 5)),
            row('decisions', '수정안 선반영 합의', quote(segments, 6)),
            row('actions', '초안 공유', quote(segments, 7), owner='지민', due='11월 27일'),
        ],
        checks=[],
    )


@pytest.fixture
def model_stub(monkeypatch):
    def fake(profile, segments):
        assert profile is PROFILES['weekly_meeting']
        return extraction(segments), {'calls': 0}
    monkeypatch.setattr(report, 'extract', fake)


def prepare(browser, memo=MEMO, **changes):
    return browser.post(API + '/draft', json={
        'profile': 'weekly_meeting', 'memo': memo, 'use_ai': True, **changes,
    })


def test_isolated_preview_uses_draft_only_without_granting_save_access(client, model_stub, monkeypatch):
    monkeypatch.delenv('KLINK_MEMO_REPORT_DEMO', raising=False)
    guest = client('guest')
    assert guest.get(API + '/profiles').status_code == 403
    assert prepare(guest).status_code == 403
    monkeypatch.setenv('KLINK_MEMO_REPORT_DEMO', '1')
    catalog = guest.get(API + '/profiles').raise_for_status().json()
    assert catalog['access'] == 'preview'
    assert len({profile['role'] for profile in catalog['profiles']}) == 3
    assert all(profile['source_url'].startswith('https://www.bizinfo.go.kr/') for profile in catalog['profiles'])
    assert prepare(guest, use_ai=False).status_code == 422
    assert prepare(guest, profile='other_report').status_code == 404
    result = prepare(guest).raise_for_status().json()
    assert result['draft'] is None
    assert guest.get(WORK + '/templates/weekly_meeting').status_code == 403
    fields = {field['key']: field['value'] for field in result['fields']}
    assert list(fields) == ['period', 'department', 'author', 'subject', 'day', 'participants',
                            'performance', 'risks', 'plan', 'directions', 'decisions', 'actions', 'review']
    assert fields['day'] == '11월 25일' and not fields['participants']
    assert '금요일' not in fields['decisions'] and '수정안 선반영 합의' in fields['decisions']
    assert '결정 여부 확인 · 금요일 배포 확정' in fields['review']
    assert '기능 검증 8건 완료' in fields['performance']
    assert '업무명: 기능 검증' in fields['performance'] and '진행률:' not in fields['performance']
    assert '운영팀에 문구 검토 요청 · 담당자: 확인 필요 · 기한: 확인 필요' in fields['actions']
    assert '초안 공유 · 담당자: 지민 · 기한: 11월 27일' in fields['actions']


def test_personal_report_saves_edits_and_exports_without_duplicating_raw_notes(client, model_stub):
    owner, other = client('hr.a'), client('hr.b')
    result = prepare(owner).raise_for_status().json()
    draft = result['draft']
    values = {field['key']: field['value'] for field in draft['fields']}
    path = WORK + '/items/' + draft['id']
    assert owner.get(path).status_code == 404
    assert other.post(WORK + '/preview', json={
        **{key: draft[key] for key in ('id', 'template', 'binding', 'revision')}, 'values': values,
    }).status_code == 403
    values['performance'] = '기능 검증 8건을 완료함.'
    checked = save(owner, draft, values)
    assert not checked['issues'] and not checked['submittable']
    assert owner.get(path).json()['values']['performance'] == values['performance']
    response = owner.get(path + '/download').raise_for_status()
    with ZipFile(BytesIO(response.content)) as doc:
        body = word_body(doc)
    tables = body.findall('w:tbl', WORD)
    assert len(tables) == 2 and len(tables[1].findall('w:tr', WORD)) == 15
    word = word_text(body)
    assert '주간 업무실적보고서' in word and '누적진행률' in word
    assert '기능 검증 8건을 완료함.' in word and '회의 전사문' not in word
    assert checked['item']['memo_original_word'] and checked['original_word']['status'] == 'ready'
    pdf = owner.get(path + '/download', params={'format': 'pdf'}).raise_for_status().content
    text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
    assert '주간회의 보고서' in text and '지민' in text and '기능 검증 8건' in text
    assert other.get(path + '/download').status_code == 404


@pytest.mark.parametrize(('template', 'section', 'department_at', 'author_at'), [
    ('weekly_meeting', 'performance', 16, 18),
    ('memo_minutes', 'discussion', 4, 6),
    ('memo_result', 'outcomes', 11, 11),
])
def test_report_identity_comes_from_the_logged_in_person_and_survives_save(
        client, monkeypatch, template, section, department_at, author_at):
    def choose(profile, segments):
        assert profile is None
        return report.AutomaticExtraction(
            profile=template,
            subject=report.Detail(value='서비스 점검 회의', source=quote(segments, 1)),
            day=report.Detail(value='11월 27일', source=quote(segments, 1)),
            participants=[],
            details=[
                report.LabeledDetail(key='department', value='메모 부서', source=quote(segments, 2)),
                report.LabeledDetail(key='author', value='메모 작성자', source=quote(segments, 3)),
            ],
            rows=[row(section, '점검 8건 완료', quote(segments, 4))],
            checks=[report.Check(section='author', text='작성자 확인', sources=[quote(segments, 3)])],
        ), {'calls': 0}

    monkeypatch.setattr(report, 'extract', choose)
    owner, other = client('hr.a'), client('hr.b')
    with hr_identity.connect() as conn:
        names = dict(conn.execute('SELECT username, display_name FROM accounts'))
    memo = '11월 27일 서비스 점검 회의\n부서명 메모 부서\n작성자 메모 작성자\n점검 8건 완료'
    other_result = prepare(other, memo, profile='auto').raise_for_status().json()
    other_values = {field['key']: field['value'] for field in other_result['fields']}
    assert (other_values['department'], other_values['author']) == ('운영지원팀', names['hr.b'])

    result = prepare(owner, memo, profile='auto').raise_for_status().json()
    draft = result['draft']
    values = {field['key']: field['value'] for field in draft['fields']}
    assert result['profile'] == template
    assert (values['department'], values['author']) == ('업무지원팀', names['hr.a'])
    assert not any(ref['field'] in {'department', 'author'} for ref in result['evidence'] + result['checks'])
    saved = save(owner, draft, {**values, 'department': '다른 부서', 'author': names['hr.b']})
    assert not saved['issues']
    assert saved['item']['values'] == {key: value for key, value in values.items() if value}
    resume = owner.get(WORK + '/items/' + draft['id'] + '/draft').raise_for_status().json()
    assert {field['key']: field['value'] for field in resume['fields']} == values

    if hr_report_hwp.available(template):
        from hwpkit import HwpFile

        for take in (result, saved):
            document = b64decode(take['original_hwp']['content'], validate=True)
            paragraphs = dict(HwpFile.open(BytesIO(document)).paragraphs())
            assert '업무지원팀' in paragraphs[department_at] and names['hr.a'] in paragraphs[author_at]


def test_incomplete_report_is_saved_but_full_document_waits_for_required_facts(client, model_stub):
    owner = client('hr.a')
    draft = prepare(owner).raise_for_status().json()['draft']
    values = {field['key']: field['value'] for field in draft['fields']}
    values['day'] = '미정'
    saved = save(owner, draft, values)
    path = WORK + '/items/' + draft['id'] + '/download'
    assert '회의일을 입력해 주세요.' in saved['issues']
    assert owner.get(path).status_code == 409
    assert owner.get(path, params={'format': 'pdf'}).status_code == 409
    assert owner.get(path, params={'format': 'source-hwp'}).status_code == 409
    values['day'] = '11월 25일'
    draft['revision'] = saved['item']['revision']
    assert not save(owner, draft, values)['issues']
    assert owner.get(path).status_code == 200


def test_confirmed_memo_report_downloads_filled_original_hwp_for_its_owner(client, model_stub, tmp_path):
    if not hr_report_hwp.available('weekly_meeting'):
        pytest.skip('Locally retained HWP original and hwpkit are required')
    from hwpkit import HwpFile

    owner, other, guest = client('hr.a'), client('hr.b'), client('guest')
    response = prepare(owner).raise_for_status()
    assert response.headers['cache-control'] == 'no-store'
    created = response.json()
    draft = created['draft']
    values = {field['key']: field['value'] for field in draft['fields']}
    path = WORK + '/items/' + draft['id'] + '/download'
    assert owner.get(path, params={'format': 'source-hwp'}).status_code == 404
    hwp = tmp_path / 'filled.hwp'
    hwp.write_bytes(b64decode(created['original_hwp']['content'], validate=True))
    assert dict(HwpFile.open(str(hwp)).paragraphs())[30] == '기능 검증 8건 완료'
    values['performance'] = '기능 검증 8건 완료 · 업무명: 서비스 검증'
    checked = save(owner, draft, values)
    assert not checked['issues'] and checked['item']['memo_original_hwp']
    hwp.write_bytes(b64decode(checked['original_hwp']['content'], validate=True))
    assert dict(HwpFile.open(str(hwp)).paragraphs())[29] == '서비스 검증'
    response = owner.get(path, params={'format': 'source-hwp'}).raise_for_status()
    assert response.headers['content-type'] == 'application/x-hwp'
    assert response.headers['cache-control'] == 'no-store'
    assert 'original.hwp' in response.headers['content-disposition']
    hwp.write_bytes(response.content)
    actual = dict(HwpFile.open(str(hwp)).paragraphs())
    assert actual[29] == '서비스 검증'
    assert actual[30] == '기능 검증 8건 완료'
    assert '지민' in actual[92] and '11월 27일' in actual[92]
    assert other.get(path, params={'format': 'source-hwp'}).status_code == 404
    assert guest.get(path, params={'format': 'source-hwp'}).status_code == 403


@pytest.mark.parametrize(('template', 'section', 'paragraph', 'tables'), [
    ('weekly_meeting', 'performance', 30, [(2, 5), (15, 11)]),
    ('memo_minutes', 'discussion', 52, [(2, 3), (3, 4), (7, 4), (1, 1), (1, 1)]),
    ('memo_result', 'outcomes', 24, [(2, 5), (6, 2)]),
])
def test_memo_alone_returns_selected_original_without_a_save(
        client, monkeypatch, tmp_path, template, section, paragraph, tables):
    if not hr_report_hwp.available(template):
        pytest.skip('Locally retained HWP original and hwpkit are required')
    from hwpkit import HwpFile
    from olefile import DEFECT_INCORRECT, OleFileIO

    def choose(profile, segments):
        assert profile is None
        return report.AutomaticExtraction(
            profile=template, subject=None, day=None, participants=[], details=[], checks=[],
            rows=[row(section, '점검 8건 완료', quote(segments, 1))],
        ), {'calls': 0}

    monkeypatch.setattr(report, 'extract', choose)
    monkeypatch.setenv('KLINK_MEMO_REPORT_DEMO', '1')
    guest = client('guest')
    response = guest.post(API + '/draft', json={'memo': '점검 8건 완료', 'use_ai': True}).raise_for_status()
    result = response.json()
    assert result['profile'] == template and result['draft'] is None
    assert response.headers['cache-control'] == 'no-store'
    word = result['original_word']
    assert word['status'] == 'ready' and word['filename'] == hr_report_word.filename(template)
    registered = hr_report_word.TEMPLATE_DIRECTORY / hr_report_word.WORD_TEMPLATES[template][0]
    with ZipFile(BytesIO(b64decode(word['content'], validate=True))) as filled, ZipFile(registered) as source:
        assert set(filled.namelist()) == set(source.namelist())
        for part in source.namelist():
            if part != 'word/document.xml':
                assert filled.read(part) == source.read(part)
        word_tables = word_body(filled).findall('w:tbl', WORD)
        assert [len(table.findall('w:tr', WORD)) for table in word_tables] == [rows for rows, _ in tables]
        assert any('점검 8건 완료' in word_text(cell)
                   for table in word_tables for cell in table.findall('.//w:tc', WORD))
    native = result['original_hwp']
    assert native['status'] == 'ready' and native['filename'].endswith('-original.hwp')
    native_tables = [item for item in native['layout'] if item['kind'] == 'table']
    assert [(len(item['rows']), item['columns']) for item in native_tables] == tables
    filled = [cell['text'] for item in native_tables for line in item['rows'] for cell in line if cell['filled']]
    assert any('점검 8건 완료' in value for value in filled)
    native_file = tmp_path / 'filled.hwp'
    native_file.write_bytes(b64decode(native['content'], validate=True))
    with OleFileIO(str(native_file), raise_defects=DEFECT_INCORRECT) as compound:
        assert compound.openstream('FileHeader').read(17) == b'HWP Document File'
    assert '점검 8건 완료' in dict(HwpFile.open(str(native_file)).paragraphs())[paragraph]


@pytest.mark.parametrize(('profile', 'values', 'expected'), [
    ('weekly_meeting', {
        'period': '2026년 11월 23일 ~ 11월 27일',
        'department': '고객지원팀',
        'author': '민서',
        'performance': '- 상담 화면 점검 8건 완료 · 일자: 2026년 11월 25일 · 업무명: 상담 화면 점검 · '
                       '업무 평가: 검증 통과 · 진행률: 80% · 누적 진행률: 64%',
        'plan': '- 오류 재현 검증',
    }, {14: '2026년 11월 23일 ~ 11월 27일', 16: '고객지원팀', 18: '민서',
        27: '○월 ○일', 51: '2026년 11월 25일', 52: '(수)', 53: '상담 화면 점검',
        54: '상담 화면 점검 8건 완료', 55: '검증 통과', 56: '80%', 57: '64%', 91: '• 오류 재현 검증'}),
    ('memo_minutes', {
        'day': '2026년 11월 25일', 'time': '14:00~15:00', 'place': '3층 회의실',
        'subject': '서비스 점검 회의', 'participants': '- 민서 · 소속: 고객지원팀 · 직위: 팀장',
        'discussion': '- 로그인 지연 원인 논의', 'company': '가상회사',
    }, {11: '2026년 11월 25일', 13: '14:00~15:00', 15: '3층 회의실', 17: '서비스 점검 회의',
        19: '■ 회의참석자 (1명)', 25: '고객지원팀', 26: '팀장', 27: '민서', 52: '• 로그인 지연 원인 논의', 58: '가상회사'}),
    ('memo_result', {
        'day': '2026년 11월 25일', 'place': '3층 회의실', 'subject': '서비스 점검 회의',
        'participants': '민서, 지민', 'materials': '- 점검 목록', 'opinions': '- 검증 범위 확대 제안',
        'outcomes': '- 문구 수정안 도출', 'reported_on': '2026년 11월 26일',
    }, {11: '• 회의일자 : 2026년 11월 25일', 13: '• 회의참석자 : 민서, 지민', 16: '서비스 점검 회의',
        20: '• 검증 범위 확대 제안', 24: '• 문구 수정안 도출', 26: '• 점검 목록', 30: '2026년 11월 26일'}),
])
def test_filled_hwp_keeps_original_table_geometry_and_puts_values_in_real_cells(profile, values, expected, tmp_path):
    if not hr_report_hwp.available(profile):
        pytest.skip('Locally retained HWP original and hwpkit are required')
    from hwpkit import HwpFile, decompress, file_header_compressed, parse, section0_sid
    from hwpkit.cfb import load
    from olefile import DEFECT_INCORRECT, OleFileIO

    def table_descriptors(path):
        entries = load(str(path))
        body = entries[section0_sid(entries)].data
        records = parse(decompress(body) if file_header_compressed(entries) else body)
        return [record['body'] for record in records if record['tag'] in (72, 77)]

    original = hr_report_hwp.template_path(profile)
    initial = original.read_bytes()
    filled = tmp_path / 'filled.hwp'
    filled.write_bytes(hr_report_hwp.render(profile, values))
    with OleFileIO(str(filled), raise_defects=DEFECT_INCORRECT) as compound:
        assert compound.openstream('FileHeader').read(17) == b'HWP Document File'
    paragraphs = dict(HwpFile.open(str(filled)).paragraphs())
    assert {index: paragraphs[index] for index in expected} == expected
    assert original.read_bytes() == initial
    assert table_descriptors(filled) == table_descriptors(original)


def test_word_rejects_template_version_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(hr_report_word, 'TEMPLATE_DIRECTORY', tmp_path)
    file, _ = hr_report_word.WORD_TEMPLATES['weekly_meeting']
    (tmp_path / file).write_bytes(b'unregistered document')
    assert hr_report_word.prepare('weekly_meeting', {})['status'] == 'unavailable'


def test_original_hwp_rejects_template_version_changes(tmp_path, monkeypatch):
    pytest.importorskip('hwpkit')
    monkeypatch.setenv('KLINK_MEMO_HWP_DIR', str(tmp_path))
    path = hr_report_hwp.template_path('weekly_meeting')
    path.write_bytes(b'different template')
    with pytest.raises(hr_report_hwp.OriginalFormUnavailable, match='버전'):
        hr_report_hwp.render('weekly_meeting', {})
    assert hr_report_hwp.prepare('weekly_meeting', {})['status'] == 'unavailable'


def test_uncertain_image_text_goes_to_review_instead_of_filling_meeting_cells(monkeypatch):
    def select(profile, segments):
        assert profile is None
        assert segments == {'M3': '로그인 지연 원인 논의'}
        return report.AutomaticExtraction(
            profile='memo_minutes', subject=None, day=None, participants=[], details=[], checks=[],
            rows=[row('discussion', '로그인 지연 원인 논의', quote(segments, 3))],
        ), {'calls': 0}

    monkeypatch.setattr(report, 'extract', select)
    notes = '\n'.join((report.OCR_REVIEW_PREFIX + '참석자 민세 지민. 회의 날짜 30일',
                       report.OCR_REVIEW_PREFIX + '장소 3증 회의실',
                       '로그인 지연 원인 논의'))
    result = report.draft('auto', notes)
    assert 'participants' not in result['values'] and 'place' not in result['values']
    assert '로그인 지연 원인 논의' in result['values']['discussion']
    assert '이미지 판독 확인 · 참석자 민세 지민. 회의 날짜 30일' in result['values']['review']
    assert '이미지 판독 확인 · 장소 3증 회의실' in result['values']['review']


def test_image_upload_uses_only_local_ocr_and_rejects_mislabeled_files(client, monkeypatch):
    guest = client('guest')
    monkeypatch.delenv('KLINK_MEMO_REPORT_DEMO', raising=False)
    with BytesIO() as output:
        Image.new('RGB', (60, 60), 'white').save(output, format='PNG')
        data = output.getvalue()
    api = API + '/image'
    assert guest.post(api, files={'file': ('notes.png', data, 'image/png')}).status_code == 403
    monkeypatch.setenv('KLINK_MEMO_REPORT_DEMO', '1')
    monkeypatch.setattr(report, 'extract', lambda *args: pytest.fail('upload invoked the drafting model'))
    calls = []

    def local_ocr(payload, suffix, *, positions):
        calls.append((payload == data, suffix, positions))
        return [dict(text='이번 주 기능 검증 8건 완료', x=1, y=4, width=56, height=10)]

    monkeypatch.setattr(report.hr_work_media, 'windows_ocr', local_ocr)
    monkeypatch.setattr(report.hr_work_media, 'windows_ocr_crops',
                        lambda crops: ['이번 주 기능 검증 8건 완료'] * len(crops))
    assert guest.post(api, files={'file': ('notes.jpg', data, 'image/jpeg')}).status_code == 422
    response = guest.post(api, files={'file': ('notes.png', data, 'image/png')}).raise_for_status()
    assert response.json() == {'name': 'notes.png', 'memo': '이번 주 기능 검증 8건 완료'}
    assert calls == [(True, '.png', True)]


def test_image_corrections_require_agreement_and_do_not_replace_numbers():
    ocr = report.hr_memo_ocr
    original = '안내 문구를 는의했다'
    confirmed = '안내 문구를 논의했다.'
    assert ocr.agree_on_line(original, [confirmed, confirmed, '']) == (confirmed, False)
    count = '안내문 수정 3건 완료'
    assert ocr.agree_on_line(count, ['안내문 수정 8건 완료'] * 3) == (count, True)
    decision = '교제하기로'
    corrected = '교체하기로'
    assert ocr.agree_on_word(decision, [corrected, '', '문구를 교체']) == (corrected, False)
    assert ocr.agree_on_word(decision, [corrected, '교제', '']) == (decision, True)


@pytest.mark.parametrize('model_group', [False, True])
def test_result_report_carries_explicit_group_attendance_into_word(monkeypatch, model_group):
    notes = ('사내 안내 점검\n참석자 운영팀 3명\n' + report.OCR_REVIEW_PREFIX + '참석자 운영팀 8명')
    result = report.AutomaticExtraction(
        profile='memo_result', subject=None, day=None, details=[], rows=[], checks=[],
        participants=[report.Attendee(value='운영팀', cells=[], source=report.Quote(
            source_id='M2', quote='참석자 운영팀 3명'))] if model_group else [],
    )
    monkeypatch.setattr(report, 'extract', lambda *_: (result, {'calls': 0}))
    draft = report.draft('auto', notes)
    assert draft['values']['participants'] == '운영팀 3명'
    group = next(row for row in draft['evidence'] if row['field'] == 'participants')
    assert group['sources'] == [{'source_id': 'M2', 'quote': '운영팀 3명'}]
    assert '운영팀 8명' in draft['values']['review']
    with ZipFile(BytesIO(hr_report_word.render('memo_result', draft['values']))) as doc:
        header = word_body(doc).findall('w:p', WORD)[3]
    assert word_text(header) == '• 회의참석자 : 운영팀 3명'


@pytest.mark.parametrize('invalid', ['section', 'quote', 'number', 'owner', 'percentage', 'progress'])
def test_review_withholds_unverifiable_model_rows(invalid):
    segments, _ = report.memo_segments(MEMO)
    output = extraction(segments)
    row_to_break = output.rows[2]
    if invalid == 'section':
        row_to_break.section = 'other'
    elif invalid == 'quote':
        row_to_break.sources[0].source_id = 'M99'
    elif invalid == 'number':
        row_to_break.text = '기능 검증 80건 완료'
    elif invalid == 'percentage':
        row_to_break.text = '기능 검증 8% 완료'
    elif invalid == 'progress':
        row_to_break.cells.append(report.Cell(key='progress', value='8건'))
    else:
        output.rows[-1].owner = '유진'
    with pytest.raises(HTTPException) as failure:
        report.project(PROFILES['weekly_meeting'], output, segments)
    assert failure.value.status_code == 502


def test_conflicting_dates_do_not_fill_in_the_meeting_date():
    segments, _ = report.memo_segments('회의일 11월 25일\n회의일 11월 26일')
    output = report.Extraction(subject=None, day=report.Detail(value='11월 25일', source=quote(segments, 1)),
        participants=[], details=[], rows=[], checks=[report.Check(section='day', text='회의일은 11월 25일과 11월 26일 중 확인',
                                                        sources=[quote(segments, 1), quote(segments, 2)])])
    draft = report.project(PROFILES['weekly_meeting'], output, segments)
    assert 'day' not in draft['values']
    assert '11월 25일과 11월 26일' in draft['values']['review']


def test_explicit_pending_item_is_kept_when_the_model_does_not_include_it():
    segments, _ = report.memo_segments('안내 문구 2건 교체 완료\n금요일 배포 일정은 미정.')
    output = report.Extraction(subject=None, day=None, participants=[], details=[], checks=[],
        rows=[row('outcomes', '안내 문구 2건 교체 완료.', quote(segments, 1))])
    draft = report.project(PROFILES['memo_result'], output, segments)
    assert draft['values']['risks'] == '- 금요일 배포 일정은 미정.'
    assert draft['evidence'][-1]['sources'] == [{'source_id': 'M2', 'quote': segments['M2']}]
    assert not draft['remaining']


def test_redundant_primary_cell_does_not_replace_verified_table_text():
    segments, _ = report.memo_segments(MEMO)
    output = extraction(segments)
    output.rows[2].cells.append(report.Cell(key='text', value='근거 없는 100% 완료'))
    draft = report.project(PROFILES['weekly_meeting'], output, segments)
    assert draft['values']['performance'] == '- 기능 검증 8건 완료 · 업무명: 기능 검증'


@pytest.mark.parametrize(('template', 'expected'), [
    ('memo_minutes', ('회의 참석자', '소속', '직위', '회의 내용', '의결 사항')),
    ('memo_result', ('회의 주제', '회의 내용', '의견 사항', '회의 결과', '회의 자료', '비고')),
])
def test_enterprise_meeting_templates_save_and_export_their_own_fields(client, monkeypatch, template, expected):
    notes = ('11월 25일 서비스 점검 회의, 장소 3층 회의실\n'
             '참석자 고객지원팀 팀장 민서\n'
             '로그인 지연 원인을 논의했다\n'
             '민서가 검증 범위 확대를 제안했다\n'
             '안내 문구 수정안을 먼저 반영하기로 합의했다\n'
             '공유 자료는 점검 목록')

    def model(profile, segments):
        minutes = template == 'memo_minutes'
        assert profile is PROFILES[template]
        source = lambda index: quote(segments, index)
        rows = [row('discussion' if minutes else 'activities', '로그인 지연 원인 논의', source(3)),
                row('decisions', '안내 문구 수정안 선반영 합의', source(5))]
        if not minutes:
            rows += [row('opinions', '민서가 검증 범위 확대 제안', source(4)),
                     row('materials', '점검 목록', source(6))]
        return report.Extraction(
            subject=report.Detail(value='서비스 점검 회의', source=source(1)),
            day=report.Detail(value='11월 25일', source=source(1)),
            details=[report.LabeledDetail(key='place', value='3층 회의실', source=source(1))],
            participants=[report.Attendee(value='민서', source=source(2), cells=[
                report.Cell(key='department', value='고객지원팀'),
                report.Cell(key='position', value='팀장'),
            ] if minutes else [])],
            rows=rows, checks=[],
        ), {'calls': 0}

    monkeypatch.setattr(report, 'extract', model)
    owner = client('hr.a')
    draft = prepare(owner, notes, profile=template).raise_for_status().json()['draft']
    values = {field['key']: field['value'] for field in draft['fields']}
    assert values['place'] == '3층 회의실'
    assert not save(owner, draft, values)['issues']
    path = WORK + '/items/' + draft['id'] + '/download'
    with ZipFile(BytesIO(owner.get(path).raise_for_status().content)) as doc:
        word = word_text(word_body(doc))
    pdf = owner.get(path, params={'format': 'pdf'}).raise_for_status().content
    text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
    assert all(label in text for label in expected)
    assert '3층 회의실' in word and '민서' in word and '로그인 지연 원인 논의' in word
    assert '3층 회의실' in text and '민서' in text
    if template == 'memo_minutes':
        assert '고객지원팀' in text and '팀장' in text
    else:
        assert '점검 목록' in text and '검증 범위 확대' in text


def test_model_counts_masked_prompt_and_rejects_over_budget_before_generation(monkeypatch):
    calls = []

    def tokens(**payload):
        calls.append(payload)
        return SimpleNamespace(input_tokens=report.TOKEN_LIMIT + 1)

    class OpenAI:
        def __init__(self, **options):
            self.responses = SimpleNamespace(input_tokens=SimpleNamespace(count=tokens),
                create=lambda **payload: pytest.fail('generation beyond token budget'))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    monkeypatch.setattr('openai.OpenAI', OpenAI)
    monkeypatch.setattr(report.benefit_explanation, 'settings', lambda: ('mock-key', 'configured-model'))
    memo = '이번 주 기능 검증 8건 완료\n이메일 example@klink.invalid'
    with pytest.raises(HTTPException) as failure:
        report.draft('weekly_meeting', memo)
    assert failure.value.status_code == 422
    assert len(calls) == 1 and calls[0]['model'] == 'configured-model'
    assert calls[0]['truncation'] == 'disabled'
    assert 'example@klink.invalid' not in calls[0]['input']
    assert '기능 검증 8건 완료' in calls[0]['input']
    assert '"key": "text"' not in calls[0]['input']
