"""Public K:LINK chat exercises attendance without enabling a personal data channel."""
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from operations import meter, store
from server import benefits_api, hr_attendance_reference, hr_data_policy, hr_identity, hr_tools


ROUTE = '/api/benefits/hr/assistant-route'


@pytest.fixture
def client(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('Reference attendance must not read a personal store.')

    monkeypatch.setattr(hr_identity, 'connect', forbidden)
    app = FastAPI()
    app.include_router(benefits_api.router)
    app.include_router(hr_tools.router)
    hr_data_policy.install(app)
    with TestClient(app) as browser:
        assert browser.post('/api/benefits/session/reference').status_code == 200
        yield browser


def ask(client, question):
    return client.post(ROUTE, json={'question':question}).raise_for_status()


def test_reference_chat_calculates_original_times_without_personal_data(client):
    response = ask(client, hr_attendance_reference.DIRECT_EXAMPLE)
    assert response.headers['X-Klink-LLM-Calls'] == '0'
    reply = response.json()['result']
    assert reply['synthetic'] is False and reply['data_source'] == 'USER_INPUT' and reply['access_scope'] == 'REFERENCE'
    assert reply['tables'][0]['rows'][0][:2] == ['09:00', '18:00']
    assert reply['tables'][0]['rows'][0][-1] == '8시간 00분'
    assert 'draft' not in reply
    missing = ask(client, '근무시간 출근 09:00 퇴근 18:00 계산해줘').json()['result']
    assert missing['tables'] == [] and '휴게시간' in missing['text']


def test_what_if_requires_the_users_own_numbers(client):
    result = ask(client, hr_attendance_reference.WHAT_IF_EXAMPLE + ' 한도 52시간').json()['result']
    assert '예상 49시간 30분' in result['text'] and '2시간 30분 남습니다' in result['text']
    assert ask(client, '금요일 8시간 더 일하면 주간 합계는?').json()['action'] == 'clarification'
    no_limit = ask(client, hr_attendance_reference.WHAT_IF_EXAMPLE).json()['result']
    assert '52시간' not in no_limit['text']


def test_rules_stay_in_rag_and_reference_mode_blocks_the_ledger_and_approvals(client):
    assert ask(client, '취업규칙에서 근태 정정 절차와 원문을 찾아줘').json()['action'] == 'rag'
    close = ask(client, '이번 달 근태 마감 전에 내가 처리할 것만 알려줘').json()
    assert close['action'] == 'clarification' and '회사 직원 원장과 결재 연결' in close['text']
    assert client.get('/api/control/admin/attendance-close').status_code == 423
    assert client.post('/api/benefits/hr/work/preview', json={}).status_code == 423
    assert client.post('/api/benefits/session/personal-login', json={}).status_code == 410


@pytest.mark.parametrize('question', ['근무시간 정정해줘', '근로 시간을 수정해 주세요',
                                     '어제 퇴근 기록 고쳐줘', '근태 정정 신청서 작성해줘'])
def test_correction_requests_collect_fields_without_model_or_staff_records(client, question):
    response = ask(client, question)
    assert response.headers['X-Klink-LLM-Calls'] == '0'
    reply = response.json()['result']
    assert reply['title'] == '근태 정정 신청서 초안' and '정정 사유' in reply['text']
    assert 'draft' not in reply and not reply['synthetic']


def test_correction_fields_followup_edit_and_scope(client):
    def follow(question, prior):
        response = client.post(ROUTE, json={'question':question, 'attendance_correction':prior}).raise_for_status()
        assert response.headers['X-Klink-LLM-Calls'] == '0'
        return response.json()
    prior = ask(client, '근무시간 정정해줘').json()['result']['attendance_correction']
    reply = follow('11월 26일 퇴근 18:30', prior)['result']
    assert '정정 사유' in reply['text'] and '대상 근무일' not in reply['text']
    prior = reply['attendance_correction']
    reply = follow('사유는 퇴근 태그 누락', prior)['result']
    assert '초안을 작성했어요' in reply['text']
    assert reply['attendance_correction']['reason'] == '퇴근 태그 누락'
    prior = follow('퇴근 19:00으로 바꿔줘', reply['attendance_correction'])['result']['attendance_correction']
    assert prior['check_out'] == '19:00' and prior['reason'] == '퇴근 태그 누락'
    assert '회사 근태 시스템' in follow('이대로 제출해줘', prior)['result']['text']
    assert follow('근무시간 정정 절차와 규정은?', prior)['action'] == 'rag'
    assert follow('오늘 주간 근무시간 출근 09:00 퇴근 18:00 휴게 1시간 계산해줘', prior)['result']['title'] == '입력한 근무시간 계산'
    assert 'attendance_correction' not in follow('정정 취소', prior)
    assert ask(client, '근무시간 정정해줘').json()['result']['attendance_correction'] == {}


@pytest.mark.parametrize('previous_store', [False, True])
def test_reference_mode_new_and_existing_stores_can_meter_rule_answers(tmp_path, monkeypatch, previous_store):
    db = tmp_path/'operations.sqlite3'
    monkeypatch.setattr(store, 'DATA', tmp_path)
    monkeypatch.setattr(store, 'DB', db)
    if previous_store:
        with store.connect() as conn:
            conn.execute('CREATE TABLE requests (id TEXT PRIMARY KEY, started_at TEXT NOT NULL, day TEXT NOT NULL)')
    store.init()
    store.init()
    request_id, blocked = meter.start_request('fixture-owner')
    assert not blocked and request_id
    assert store.rows('SELECT owner_session FROM requests WHERE id=?', (request_id,)) == [
        {'owner_session': 'fixture-owner'}]
