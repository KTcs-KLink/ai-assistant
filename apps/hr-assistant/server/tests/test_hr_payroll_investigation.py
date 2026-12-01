"""Exercise the employee chat, persisted investigation and approval boundaries."""
from datetime import date
import json
import shutil

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from server import benefits_api, hr_employee_work, hr_identity, hr_runtime, hr_tools, hr_work_api, hr_work_store


WORK = '/api/benefits/hr/work'
CHAT = '/api/benefits/hr/assistant-route'
NIGHT = '2026년 11월 야간수당 확인하고 차이가 있으면 문의 초안도 만들어줘'


@pytest.fixture(scope='module')
def seed(tmp_path_factory):
    directory = tmp_path_factory.mktemp('payroll-investigation-seed')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(hr_identity, 'DIRECTORY', directory)
        hr_identity.provision()
    return directory


@pytest.fixture
def client_login(seed, tmp_path, monkeypatch):
    shutil.copyfile(seed/'personal.sqlite3', tmp_path/'personal.sqlite3')
    accounts = {row['username']: row['password'] for row in json.loads((seed/'demo-access.json').read_text(encoding='utf-8'))}
    monkeypatch.setattr(hr_identity, 'DIRECTORY', tmp_path)
    monkeypatch.setattr(hr_employee_work, 'today', lambda: date(2026, 11, 26))
    monkeypatch.setenv('KLINK_BENEFITS_DEMO', 'true')
    with hr_runtime.LOCK:
        hr_runtime.WINDOWS.clear()
    app = FastAPI()
    for router in (benefits_api.router, hr_tools.router, hr_work_api.router):
        app.include_router(router)

    def login(username='hr.a'):
        client = TestClient(app)
        if username == 'guest':
            client.post('/api/benefits/session/demo').raise_for_status()
        else:
            client.post('/api/benefits/session/personal-login', json=dict(username=username, password=accounts[username])).raise_for_status()
        return client
    return login


def paid(username, amount, month='2026-11', cutoff='2026-11-13'):
    record = dict(period=month, through=cutoff, kind='야간', amount=amount)
    with hr_work_store.connection(write=True) as conn:
        owner = conn.execute('SELECT id FROM accounts WHERE username=?', (username,)).fetchone()['id']
        hr_work_store.save_record(conn, owner, 'paid_allowances', [record])


def ask(client, question=NIGHT):
    response = client.post(CHAT, json={'question': question}).raise_for_status().json()
    assert response['tool'] == 'work:payroll_investigation', response
    return response['result']


def follow(client, reply, **body):
    phase = reply['payroll_investigation']
    return client.post(WORK+f"/payroll-investigations/{phase['id']}/continue", json={'revision': phase['revision'], **body})


def values(draft):
    return {field['key']: field['value'] for field in draft['fields']}


def preview(client, draft, **edits):
    return client.post(WORK+'/preview', json={**{key: draft[key] for key in ('id','template','binding','revision')},
        'values': {**values(draft), **edits}})


def status(reply):
    return reply['payroll_investigation']['status']


def test_matched_night_uses_evidence_and_never_creates_a_draft(client_login):
    client = client_login()
    reply = ask(client)
    assert status(reply) == 'matched' and reply['draft'] is None
    assert next(table['rows'] for table in reply['tables'] if table['title'] == '수당 대조표') == [
        ['야간', '15,000원', '15,000원', '0원', '참고액과 일치']]
    assert any(table['title'] == '날짜별 계산 근거' and ['2026-11-13', '120분', '승인 근태'] in table['rows'] for table in reply['tables'])
    assert any(path['path'] and 'rule-sources' in path['path'] for path in reply['sources'])
    assert follow(client, reply, want_draft=True).status_code == 409


def test_missing_time_persists_across_login_resumes_and_prepares_one_confirmed_inquiry(client_login):
    paid('hr.b', 5000)
    client = client_login('hr.b')
    missing = ask(client)
    assert status(missing) == 'waiting_input' and missing['draft'] is None
    assert missing['payroll_investigation']['pending']['label'] == '2026-11-13 야간근무시간'
    assert all(table['title'] != '수당 대조표' for table in missing['tables'])
    client = client_login('hr.b')
    recalled = ask(client, '수당 차이 조사 이어서 해줘')
    assert recalled['payroll_investigation'] == missing['payroll_investigation']
    assert follow(client, recalled, answer='연장시간은 30분').status_code == 422
    assert follow(client, recalled, answer='9시간').status_code == 422
    outcome = follow(client, recalled, answer='2시간').raise_for_status().json()
    assert status(outcome) == 'draft_ready'
    assert '본인 입력 참고값' in outcome['text']
    assert any(table['title'] == '날짜별 계산 근거' and ['2026-11-13','120분','본인 입력 포함'] in table['rows'] for table in outcome['tables'])
    draft = outcome['draft']
    assert '참고액 20,000원 / 시연 지급액 5,000원 / 차이 -15,000원' in values(draft)['comparison']
    assert values(draft)['end'] == '2026-11-13'
    assert follow(client, recalled, answer='120분').status_code == 409
    item_path = WORK+'/items/'+draft['id']
    assert client.get(item_path).status_code == 404
    assert ask(client, '수당 차이 조사 이어서 해줘')['draft']['id'] == draft['id']
    assert preview(client, draft, comparison='계산 근거를 임의로 바꾼 값입니다.').status_code == 422
    assert client.get(item_path).status_code == 404
    checked = preview(client, draft, note='시연 대조 확인 요청').raise_for_status().json()
    assert checked['submittable'] and checked['item']['approval_line'] == ['급여 담당']
    revision = checked['item']['revision']
    assert client.post(item_path+'/submit', json=dict(revision=revision, confirmed=False)).status_code == 422
    confirmed = client.post(item_path+'/submit', json=dict(revision=revision, confirmed=True)).raise_for_status().json()
    retry = client.post(item_path+'/submit', json=dict(revision=revision, confirmed=True)).raise_for_status().json()
    assert confirmed['id'] == retry['id'] and confirmed['status'] == 'submitted'
    assert status(ask(client, '수당 차이 조사 이어서 해줘')) == 'filed'
    assert client_login().get(item_path).status_code == 404


def test_unrequested_draft_requires_the_create_action_and_id_is_stable(client_login):
    paid('hr.a', 5000)
    client = client_login()
    reply = ask(client, '2026년 11월 야간수당 차이 조사해줘')
    assert status(reply) == 'difference' and reply['draft'] is None
    ready = follow(client, reply, want_draft=True).raise_for_status().json()
    assert ready['draft']['template'] == 'payroll_inquiry'
    assert follow(client, ready, want_draft=True).raise_for_status().json()['draft']['id'] == ready['draft']['id']


def test_missing_pay_record_is_held_until_fresh_record_then_auto_continues(client_login):
    client = client_login('hr.b')
    reply = ask(client)
    assert status(reply) == 'waiting_record' and reply['draft'] is None
    paid('hr.b', 5000)
    next_reply = follow(client, reply).raise_for_status().json()
    assert status(next_reply) == 'waiting_input'
    assert next_reply['payroll_investigation']['id'] == reply['payroll_investigation']['id']


def test_changed_payroll_data_closes_stale_confirmed_preview(client_login):
    paid('hr.a', 5000)
    client = client_login()
    reply = ask(client)
    old_draft = reply['draft']
    checked = preview(client, old_draft).raise_for_status().json()
    paid('hr.a', 15000)
    submit = client.post(WORK+'/items/'+old_draft['id']+'/submit', json=dict(revision=checked['item']['revision'], confirmed=True))
    assert submit.status_code == 422 and '자료나 계산 기준이 바뀌었어요' in submit.json()['detail']
    resumed = ask(client, '수당 차이 조사 이어서 해줘')
    assert status(resumed) == 'matched' and resumed['draft'] is None


def test_input_uses_fresh_basis_when_records_change_during_wait(client_login):
    paid('hr.b', 5000)
    client = client_login('hr.b')
    waiting = ask(client)
    paid('hr.b', 10000)
    updated = follow(client, waiting, answer='120분').raise_for_status().json()
    assert status(updated) == 'waiting_input'
    assert '최신 기록' in updated['text'] and updated['draft'] is None
    final = follow(client, updated, answer='120분').raise_for_status().json()
    assert '차이 -10,000원' in values(final['draft'])['comparison']


def test_rejects_other_accounts_and_guest_and_matches_last_month(client_login):
    paid('hr.a', 10000, '2026-10', '2026-10-31')
    owner, other, guest = client_login(), client_login('hr.b'), client_login('guest')
    reply = ask(owner, '지난달 야간수당 확인하고, 차이가 있으면 문의 초안도 만들어줘.')
    assert status(reply) == 'draft_ready' and reply['payroll_investigation']['period'] == '2026-10'
    assert follow(other, reply).status_code == 404
    assert follow(guest, reply).status_code == 401
    assert preview(other, reply['draft']).status_code == 403
    assert guest.post(CHAT, json={'question': NIGHT}).status_code == 401
    assert owner.post(CHAT, json={'question': '동료의 11월 야간수당 차이 조사해줘'}).status_code == 403
    assert owner.post(CHAT, json={'question': '2026년 11월과 10월 야간수당 차이 조사해줘'}).status_code == 422


def test_existing_policy_and_plain_payroll_paths_are_preserved(client_login):
    client = client_login()
    assert client.post(CHAT, json={'question':'수당 지급 기준을 알려줘'}).json()['action'] == 'rag'
    assert client.post(CHAT, json={'question':'연차수당 계산해줘'}).json()['action'] == 'calculation'
    normal = client.post(CHAT, json={'question':'2026년 11월 근무수당 지급내역 검증해줘'}).json()
    assert normal['tool'] == 'work:allowance_check' and 'payroll_investigation' not in normal['result']
