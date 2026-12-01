"""D01-05 chat, record boundaries and the preserved explicit demo approval flow."""
from datetime import date
from io import BytesIO
import json
import shutil
from zipfile import ZipFile

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from httpx import HTTPTransport
import pytest

from server import benefits_api, calculation_chat, hr_employee_work as work, hr_identity
from server import hr_leave_workflow, hr_runtime, hr_tools, hr_work_api, hr_work_store as store


ROUTE = '/api/benefits/hr/assistant-route'
WORK = '/api/benefits/hr/work'


@pytest.fixture(scope='module')
def baseline(tmp_path_factory):
    directory = tmp_path_factory.mktemp('d01-05-baseline')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(hr_identity, 'DIRECTORY', directory)
        hr_identity.provision()
    return directory


@pytest.fixture
def clients(baseline, tmp_path, monkeypatch):
    shutil.copy2(baseline/'personal.sqlite3', tmp_path/'personal.sqlite3')
    credentials = json.loads((baseline/'demo-access.json').read_text(encoding='utf-8'))
    monkeypatch.setattr(hr_identity, 'DIRECTORY', tmp_path)
    monkeypatch.setattr(work, 'today', lambda: date(2026, 11, 24))
    monkeypatch.setenv('KLINK_HR_DEMO_PAYROLL_READS', '1')
    monkeypatch.setattr(HTTPTransport, 'handle_request',
                        lambda *a, **k: pytest.fail('D01-05 code tools must not call an external service.'))
    with hr_runtime.LOCK:
        hr_runtime.WINDOWS.clear()
    app = FastAPI()
    for router in (benefits_api.router, hr_tools.router, hr_work_api.router, calculation_chat.router):
        app.include_router(router)

    def login(username='hr.a'):
        client = TestClient(app)
        if username == 'guest':
            client.post('/api/benefits/session/demo').raise_for_status()
        else:
            account = next(row for row in credentials if row['username'] == username)
            client.post('/api/benefits/session/personal-login',
                        json={key: account[key] for key in ('username', 'password')}).raise_for_status()
        return client
    return login


def ask(client, question):
    return client.post(ROUTE, json={'question': question}).raise_for_status().json()


def values(draft):
    return {row['key']: row['value'] for row in draft['fields']}


def preview(client, draft, **changes):
    return client.post(WORK+'/preview', json={
        **{key: draft[key] for key in ('id', 'template', 'binding', 'revision')},
        'values': {**values(draft), **changes},
    }).raise_for_status().json()


@pytest.mark.parametrize('usage,expected', [('오전 반차', '0.5일'), ('오후 반차', '0.5일'),
                                          ('시간 연차 90분', '0.1875일'), ('연차', '1일')])
def test_check_uses_requested_usage_unit_without_writing(clients, usage, expected):
    client = clients()
    before = ask(client, '내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes']
    result = ask(client, f'12월 17일 {usage} 신청 가능 여부 확인해줘')['result']
    assert expected in result['text'] and '시연 조건 충족' in result['text']
    draft = result['draft']
    assert draft['template'] == 'leave_request' and values(draft)['leave_kind'] == '연차'
    assert client.get(WORK+'/items/'+draft['id']).status_code == 404
    assert ask(client, '내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes'] == before
    assert 'KTcs 적용·현행성' in result['text']


@pytest.mark.parametrize('question,missing', [
    ('휴가 신청 가능 여부 확인해줘', ('휴가 유형', '시작일', '종료일')),
    ('12월 17일 반차 신청 가능 여부 확인해줘', ('오전 또는 오후',)),
    ('12월 17일 시간 연차 신청 가능 여부 확인해줘', ('분 단위',)),
    ('휴직 신청 가능 여부 확인해줘', ('휴직 유형', '시작일', '종료일')),
])
def test_check_explains_missing_values_without_assuming_them(clients, question, missing):
    result = ask(clients(), question)['result']
    assert all(item in result['text'] for item in missing)
    assert '시연 조건 충족' not in result['text']


@pytest.mark.parametrize('question', [
    '12월 17일부터 연차 신청 가능 여부 확인해줘',
    '12월 17일과 21일 연차 신청 가능 여부 확인해줘',
    '12월 17일부터 16일까지 육아휴직 신청서 작성해줘',
    '12월 17일 -1시간 시간 연차 신청 가능 여부 확인해줘',
    '12월 17일 1.5시간 시간 연차 신청 가능 여부 확인해줘',
])
def test_incomplete_disjoint_or_invalid_period_is_not_silently_shortened(clients, question):
    response = clients().post(ROUTE, json={'question': question})
    assert response.status_code == 422, response.text


@pytest.mark.parametrize('kind,template', [('병가', 'leave_request'), ('공가', 'leave_request'),
                                       ('육아 휴직', 'leave_of_absence'), ('질병휴직', 'leave_of_absence')])
def test_chat_and_form_entry_preserve_period_kind_and_stated_reason(clients, kind, template):
    client = clients()
    question = f'12월 17일부터 18일까지 {kind} 신청서 작성해줘. 사유는 개인 사유'
    direct = ask(client, question)['result']['draft']
    prepared = client.post(WORK+'/form-draft', data={'text': question}).raise_for_status().json()['result']['draft']
    for draft in (direct, prepared):
        fields = values(draft)
        assert draft['template'] == template
        assert fields['start'] == '2026-12-17' and fields['end'] == '2026-12-18'
        assert fields['leave_kind'] == kind.replace(' ', '') and fields['reason'] == '개인 사유'
        assert client.get(WORK+'/items/'+draft['id']).status_code == 404


def test_absence_check_marks_eligibility_unknown_and_draft_lists_missing_reason(clients):
    client = clients()
    result = ask(client, '12월 17일부터 18일까지 육아휴직 신청 조건 검증해줘')['result']
    assert result['draft']['template'] == 'leave_of_absence'
    assert '자격 검토 필요' in result['text'] and '기간 한도·증빙' in result['text']
    checked = preview(client, result['draft'])
    assert checked['issues'] == ['신청 사유'] and not checked['submittable']


@pytest.mark.parametrize('kind', ['가족돌봄휴가', '보건휴가', '휴가'])
def test_unspecified_or_unsupported_kind_is_never_changed_to_annual_leave(clients, kind):
    draft = ask(clients(), f'12월 17일 {kind} 신청서 작성해줘')['result']['draft']
    assert not values(draft)['leave_kind']


def test_sick_leave_requires_registered_owned_evidence_at_threshold(clients):
    client, other = clients(), clients('hr.b')
    question = '12월 1일부터 9일까지 병가 신청 가능 여부 확인해줘'
    reply = ask(client, question)['result']
    assert values(reply['draft'])['leave_kind'] == '병가'
    assert '본인 휴가 증빙' in reply['text'] and reply['attachment'] == 'leave'
    proof = client.post(WORK+'/attachment', data={'purpose': 'leave'}, files={
        'file': ('proof.txt', '진단서\n시작일: 2026-12-01\n종료일: 2026-12-09'.encode(), 'text/plain'),
    }).raise_for_status().json()['draft']
    code = values(proof)['evidence']
    own = preview(client, reply['draft'], evidence=code, reason='개인 사유')
    assert own['submittable']
    other_draft = ask(other, '병가 신청서 작성해줘')['result']['draft']
    checked = preview(other, other_draft, leave_kind='병가', start='2026-12-01', end='2026-12-09',
                      reason='개인 사유', evidence=code)
    assert not checked['submittable']


@pytest.mark.parametrize('kind', ['출산휴가', '기타 휴가'])
def test_unconnected_eligibility_cannot_be_marked_submittable(clients, kind):
    client = clients()
    draft = ask(client, f'12월 17일 {kind} 신청서 작성해줘. 사유는 개인 사유')['result']['draft']
    checked = preview(client, draft)
    assert not checked['submittable'] and '검증은 연결 전' in checked['issues'][0]


def test_past_special_leave_cannot_be_submitted(clients):
    client = clients()
    draft = ask(client, '11월 23일 병가 신청서 작성해줘. 사유는 개인 사유')['result']['draft']
    checked = preview(client, draft)
    assert not checked['submittable'] and '이미 지난 날짜' in checked['issues'][0]


def test_approved_absence_ledger_blocks_overlapping_annual_and_absence_requests(clients):
    client = clients()
    with store.connection(write=True) as conn:
        owner = conn.execute("SELECT id FROM accounts WHERE username='hr.a'").fetchone()['id']
        store.save_record(conn, owner, 'lifecycle', {'absences': [
            dict(kind='육아휴직', start='2026-12-14', end='2026-12-18', request_id='imported-demo-record'),
        ]})
    for kind in ('연차', '개인휴직'):
        reply = ask(client, f'12월 17일 {kind} 신청 가능 여부 확인해줘')['result']
        assert '충돌' in reply['text'] or '겹쳐' in reply['text']
        draft = ask(client, f'12월 17일 {kind} 신청서 작성해줘. 사유는 개인 사유')['result']['draft']
        assert not preview(client, draft)['submittable']


def test_minute_leave_requires_confirmation_and_debits_once_only_after_demo_approval(clients):
    client, other = clients(), clients('hr.b')
    before = ask(client, '내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes']
    other_before = ask(other, '내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes']
    draft = ask(client, '12월 17일 시간 연차 90분 신청서 작성해줘. 사유는 개인 사유')['result']['draft']
    assert values(draft)['leave_minutes'] == '90'
    payload = {**{key: draft[key] for key in ('id', 'template', 'binding', 'revision')}, 'values': values(draft)}
    assert other.post(WORK+'/preview', json=payload).status_code == 403
    checked = preview(client, draft)
    assert checked['submittable']
    path = WORK+'/items/'+draft['id']+'/submit'
    assert client.post(path, json={'revision': checked['item']['revision'], 'confirmed': False}).status_code == 422
    submitted = client.post(path, json={'revision': checked['item']['revision'], 'confirmed': True}).raise_for_status().json()
    assert ask(client, '내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes'] == before
    store.review(submitted['id'], submitted['revision'], 'approved')
    with pytest.raises(HTTPException):
        store.review(submitted['id'], submitted['revision'], 'approved')
    assert ask(client, '내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes'] == before-90
    assert ask(other, '내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes'] == other_before


def test_time_leave_word_and_pdf_keep_usage_unit_and_minutes(clients):
    from pypdf import PdfReader

    client = clients()
    draft = ask(client, '12월 17일 시간 연차 90분 신청서 작성해줘. 사유는 개인 일정')['result']['draft']
    item = preview(client, draft)['item']
    path = WORK+'/items/'+item['id']+'/download'
    document = client.get(path).raise_for_status()
    with ZipFile(BytesIO(document.content)) as archive:
        xml = archive.read('word/document.xml').decode()
    assert '시간 연차' in xml and '90' in xml and '사용 구분 및 시간' in xml
    pdf = client.get(path, params={'format': 'source-pdf'}).raise_for_status()
    first_page = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
    assert '90분' in first_page and '개인 일정' in first_page


def test_browser_form_entry_accepts_duration_between_kind_and_application_name(clients):
    client = clients()
    question = '12월 17일 시간 연차 90분 신청서 작성해줘. 사유는 개인 일정'
    prepared = client.post(WORK+'/form-draft', data={'text': question}).raise_for_status().json()
    assert prepared['kind'] == 'employee'
    assert prepared['target'] == 'employee:leave_request'
    assert 'KTcs 적용·현행성' in prepared['result']['text']
    assert any(source['path'] and source['path'].startswith('/api/calculators/rule-sources/')
               for source in prepared['result']['sources'])
    draft = prepared['result']['draft']
    assert values(draft)['leave_minutes'] == '90' and values(draft)['reason'] == '개인 일정'
    assert preview(client, draft)['submittable']


@pytest.mark.parametrize('question', ['휴직 신청 조건을 알려줘', '병가 신청 기준과 증빙 규정을 알려줘',
                                      '연차를 30분 단위로 쓸 수 있나요?', '휴직과 복직 절차를 알려줘'])
def test_general_policy_questions_keep_source_checked_rag_route(clients, question):
    route = ask(clients(), question)
    assert route['action'] == 'rag'


def test_guest_and_other_employee_requests_are_blocked(clients):
    assert clients('guest').post(ROUTE, json={'question': '12월 17일 연차 신청 가능 여부 확인해줘'}).status_code == 403
    assert clients().post(ROUTE, json={'question': 'hr.b 12월 17일 연차 신청 가능 여부 확인해줘'}).status_code == 403


def test_reference_failure_does_not_invent_a_source(monkeypatch):
    monkeypatch.setattr(hr_leave_workflow.calculation_rules, 'catalog',
                        lambda *a, **k: (_ for _ in ()).throw(hr_leave_workflow.calculation_rules.RulesUnavailable('held')))
    assert hr_leave_workflow.references('연차', 'leave_request') == []
