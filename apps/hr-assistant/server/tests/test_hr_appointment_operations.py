"""Verify D01-03 operations using only the seeded local HR data."""

from datetime import date
from io import BytesIO
from openpyxl import Workbook
from pypdf import PdfReader

from operations import unified  # Registers the demo routes on the existing operations app.
from server import hr_appointment_ops as ops, hr_appointment_sheet as sheet, hr_employee_work as work, hr_work_store
from server.tests.test_hr_employee_work import WORK, ask, client, confirm, demo, recruit_login, recruitment_operator, save


ADMIN = '/api/control/admin/appointments'
APPROVAL = '/api/control/admin/work-approvals'
NOW = date(2026, 11, 25)
DAY = '2026-12-04'


def operator(recruitment_operator):
    assert recruitment_operator.app is unified.app
    recruit_login(recruitment_operator)
    return recruitment_operator


def profile(owner):
    return dict(ask(owner, '내 인사정보 조회해줘')['result']['tables'][0]['rows'])


def profile_request(owner, address):
    draft = ask(owner, '인사정보 변경 신청서 작성해줘')['result']['draft']
    return save(owner, draft, {'address': address, 'reason': '시연 변경 검증'})


def decide(admin, item, decision='approved'):
    return admin.post(f'{APPROVAL}/{item["id"]}', json={
        'revision': item['revision'], 'decision': decision, 'confirmed': True,
    })


def xlsx(rows):
    book = Workbook()
    book.active.append(sheet.HEADERS)
    try:
        for row_index, row in enumerate(rows, start=2):
            for column, value in enumerate(row, start=1):
                book.active.cell(row_index, column, value)
        buffer = BytesIO()
        book.save(buffer)
        return buffer.getvalue()
    finally:
        book.close()


def upload(admin, rows):
    return admin.post(ADMIN + '/batch-preview', files={
        'file': ('test.xlsx', xlsx(rows), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
    })


def send(admin, preview):
    return admin.post(ADMIN + '/batches/' + preview['id'] + '/submit', json={'confirmed': True})


def batch_decision(admin, batch, revisions=None):
    revisions = revisions or {item['id']: item['revision'] for item in batch['items']}
    return admin.post(ADMIN + '/batches/' + batch['id'] + '/review',
                      json={'revisions': revisions, 'decision': 'approved', 'confirmed': True})


def get_plan(admin, item):
    return admin.get(ADMIN + '/items/' + item['id']).raise_for_status().json()


def test_profile_approval_checks_baseline_and_reports_fresh_receipt(client, recruitment_operator):
    owner, other = client('hr.a'), client('hr.b')
    admin = operator(recruitment_operator)
    before, other_before = profile(owner), profile(other)
    first, second, third = [profile_request(owner, '시연시 대조로 ' + str(number)) for number in (91, 92, 93)]
    check = first['item']['profile_change']
    assert check['state'] == 'pending' and check['changes'][0]['before'] == ''
    first_sent, second_sent = [confirm(owner, item['item']).raise_for_status().json() for item in (first, second)]
    assert profile(owner) == before
    accepted = decide(admin, second_sent).raise_for_status().json()
    assert accepted['status'] == 'approved'
    assert decide(admin, first_sent).status_code == 409
    assert confirm(owner, third['item']).status_code == 409
    assert decide(admin, first_sent, 'returned').raise_for_status().json()['status'] == 'returned'
    other_url = WORK+'/items/'+second_sent['id']
    assert other.get(other_url).status_code == 404
    sensitive = admin.get(APPROVAL+'/'+second_sent['id']).raise_for_status().json()['profile_change']
    assert sensitive['state'] == 'verified'
    assert not {'before', 'requested', 'current'} & sensitive['changes'][0].keys()
    receipt = owner.get(other_url).raise_for_status().json()['profile_change']
    assert receipt['applied_at'] and receipt['state'] == 'verified' and receipt['changes'][0]['matches_now']
    assert receipt['changes'][0]['current'] == '시연시 대조로 92'
    pdf_url = other_url + '/download'
    assert other.get(pdf_url).status_code == 404
    pdf = owner.get(pdf_url).raise_for_status()
    assert pdf.headers['content-type'] == 'application/pdf'
    first_page = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
    assert '공무원 인사기록 변경신청서' in first_page and '시연시 대조로 92' in first_page
    assert profile(other) == other_before
    reopened = owner.get(WORK+'/items/'+first_sent['id']+'/draft').raise_for_status().json()
    fixed = save(owner, reopened, {'address': '시연시 대조로 91', 'reason': '반려 후 원장 확인'})
    assert fixed['item']['profile_change']['changes'][0]['before'] == '시연시 대조로 92'
    assert decide(admin, confirm(owner, fixed['item']).raise_for_status().json()).status_code == 200
    assert owner.get(other_url).json()['profile_change']['state'] == 'changed_since'
    no_op = profile_request(owner, '시연시 대조로 91')
    assert not no_op['submittable'] and '같은 값' in no_op['issues'][0]


def test_xlsx_validation_checks_source_rows_and_never_creates_partial_queue(client, recruitment_operator, monkeypatch):
    monkeypatch.setattr(work, 'today', lambda: NOW)
    anon = recruitment_operator
    assert anon.get(ADMIN).status_code == 401
    assert anon.post('/api/control/session/demo', json={'role': 'data_admin'}).status_code == 403
    assert anon.get(ADMIN+'/roster').status_code == 401
    admin = operator(recruitment_operator)
    assert admin.get(ADMIN+'/template').status_code == 404
    original = client('hr.a').get(WORK+'/public-forms/incheon_appointment_register').raise_for_status()
    assert original.content.startswith(bytes.fromhex('d0cf11e0a1b11ae1'))
    before = admin.get(ADMIN).json()['items']
    sample = ('DEMO-E001', DAY, '고객지원팀', '책임', '상담 운영', '시연 명단')
    result = upload(admin, [sample, sample, ('DEMO-E002', DAY, '없음', '', '=1+1', '이동'),
                            ('UNKNOWN', DAY, '운영지원팀', '담당', '운영', '이동')]).raise_for_status().json()
    assert result['id'] is None and result['invalid_count'] == 4
    assert any('중복' in problem for problem in result['rows'][0]['issues'])
    assert any('수식' in problem for problem in result['rows'][2]['issues'])
    assert result['rows'][3]['employee_id'] == ''
    assert admin.get(ADMIN).json()['items'] == before


def test_batch_schedules_applies_reconciles_and_publishes_to_chosen_audience(client, recruitment_operator, monkeypatch):
    admin, owner, other, guest = operator(recruitment_operator), client('hr.a'), client('hr.b'), client('guest')
    monkeypatch.setattr(work, 'today', lambda: NOW)
    before = profile(owner)
    excel_date = date.fromisoformat(DAY)
    preview = upload(admin, [
        ('DEMO-E001', excel_date, '고객지원팀', '책임', '고객 운영', '시연 조직 이동'),
        ('DEMO-E002', excel_date, '데이터운영팀', '담당', '데이터 운영', '시연 조직 이동'),
    ]).raise_for_status().json()
    assert preview['valid_count'] == 2
    assert admin.post(ADMIN+'/batches/'+preview['id']+'/submit', json={'confirmed': False}).status_code == 422
    batch = send(admin, preview).raise_for_status().json()
    assert send(admin, preview).raise_for_status().json() == batch
    first, second = batch['items']
    assert first['effective_on'] == second['effective_on'] == DAY
    assert owner.get(WORK+'/items/'+first['id']).status_code == 404
    assert not owner.get(WORK+'/appointments').json()['mine']
    assert guest.get(WORK+'/appointments').status_code == 403
    wrong_revisions = {first['id']: first['revision'], second['id']: second['revision']+1}
    assert batch_decision(admin, batch, wrong_revisions).status_code == 409
    assert get_plan(admin, first)['approval'] == 'submitted'
    scheduled = batch_decision(admin, batch).raise_for_status().json()
    assert all(item['state'] == 'scheduled' for item in scheduled['items'])
    url = ADMIN+'/items/'+first['id']
    assert admin.post(url+'/notice', json={'scope': 'staff', 'confirmed': True}).status_code == 409
    assert not ops.apply_due(NOW)
    assert profile(owner) == before
    assert get_plan(admin, first)['tasks'] == []
    notice = admin.get(url+'/document').raise_for_status()
    assert notice.headers['content-type'] == 'application/pdf'
    text = PdfReader(BytesIO(notice.content)).pages[0].extract_text()
    assert '고객지원팀' in text and DAY in text and '공개 서식 기입본' in text
    assert ops.apply_due(excel_date) == {'applied': 2}
    assert not ops.apply_due(excel_date)
    monkeypatch.setattr(work, 'today', lambda: excel_date)
    assert profile(owner)['부서'] == '고객지원팀' and profile(owner)['직책'] == '책임'
    assert profile(other)['부서'] == '데이터운영팀'
    reconciled = admin.get(ADMIN+'/batches/'+batch['id']).json()['items']
    assert len(reconciled) == 2 and all(item['ledger_verified'] for item in reconciled)
    assert len(get_plan(admin, first)['tasks']) == 3
    assert any(row['title'] == '인사발령 반영 완료' for row in owner.get(WORK+'/alerts').json()['items'])
    task = reconciled[0]['tasks'][0]['task']
    task_url = APPROVAL+'/'+first['id']+'/offboarding'
    assert admin.post(task_url, json={'task': task, 'confirmed': True}).status_code == 200
    assert any(entry['state'] == '시연 처리 완료' for entry in get_plan(admin, first)['tasks'])
    for scope in ('self', 'staff', 'withdraw'):
        if scope == 'staff':
            admin.post(url+'/notice', json={'scope': 'withdraw', 'confirmed': True}).raise_for_status()
        admin.post(url+'/notice', json={'scope': scope, 'confirmed': True}).raise_for_status()
        own_notices = owner.get(WORK+'/appointments').json()['notices']
        other_notices = other.get(WORK+'/appointments').json()['notices']
        assert any(item['id'] == first['id'] for item in own_notices) == (scope != 'withdraw')
        assert any(item['id'] == first['id'] for item in other_notices) == (scope == 'staff')
        assert all(not {'reason', 'employee_id', 'revision', 'tasks'} & item.keys() for item in other_notices)


def test_single_schedule_is_held_when_ledger_differs_and_can_be_cancelled(client, recruitment_operator, monkeypatch):
    admin = operator(recruitment_operator)
    owner = client('hr.c')
    monkeypatch.setattr(work, 'today', lambda: NOW)
    draft = dict(employee_id='DEMO-E003', day=DAY, department='인재개발팀',
                 position='담당', role='과정 운영', reason='시연 부서 변경')
    preview = admin.post(ADMIN+'/draft', json=draft).raise_for_status().json()
    batch = send(admin, preview).raise_for_status().json()
    item = batch['items'][0]
    assert decide(admin, item).status_code == 200
    # Another approved operation changes the register after the scheduled review.
    with hr_work_store.connection(write=True) as conn:
        identity = ops.employees(conn)['DEMO-E003']
        profile_data = hr_work_store.records(identity, 'profile', conn=conn)
        profile_data['position'] = '현장책임'
        hr_work_store.save_record(conn, identity['id'], 'profile', profile_data)
    assert ops.apply_due(date.fromisoformat(DAY)) == {'held': 1}
    result = get_plan(admin, item)
    assert result['state'] == 'held' and not result['ledger_verified'] and not result['tasks']
    assert profile(owner)['직책'] == '현장책임'
    assert admin.post(ADMIN+'/items/'+item['id']+'/cancel', json={'confirmed': True}).json()['state'] == 'cancelled'
    assert not ops.apply_due(date.fromisoformat(DAY))
