"""D01-08 chat contracts: grounded routing, supplied form values, owner-bound writes."""
from datetime import date
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import HTTPTransport
import pytest

from server import benefits_api, hr_employee_work, hr_identity, hr_runtime, hr_tools
from server import hr_work_api, hr_work_store


WORK = '/api/benefits/hr/work'
ROUTE = '/api/benefits/hr/assistant-route'


@pytest.fixture(scope='module')
def directory(tmp_path_factory):
    folder = tmp_path_factory.mktemp('education')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(hr_identity, 'DIRECTORY', folder)
        hr_identity.provision()
    return folder


@pytest.fixture
def clients(directory, monkeypatch):
    monkeypatch.setattr(hr_identity, 'DIRECTORY', directory)
    monkeypatch.setattr(hr_employee_work, 'today', lambda: date(2026, 11, 24))
    def reject_network(*args, **kwargs):
        pytest.fail('Personal education records and form operations must not call a model or external service.')
    monkeypatch.setattr(HTTPTransport, 'handle_request', reject_network)
    with hr_runtime.LOCK:
        hr_runtime.WINDOWS.clear()
    app = FastAPI()
    for router in (benefits_api.router, hr_tools.router, hr_work_api.router):
        app.include_router(router)
    credentials = json.loads((directory / 'demo-access.json').read_text(encoding='utf-8'))
    def login(username='hr.a'):
        client = TestClient(app)
        if username == 'guest':
            client.post('/api/benefits/session/demo').raise_for_status()
        else:
            account = next(row for row in credentials if row['username'] == username)
            client.post('/api/benefits/session/personal-login', json={
                key: account[key] for key in ('username', 'password')}).raise_for_status()
        return client
    return login


def ask(client, question):
    return client.post(ROUTE, json={'question': question}).raise_for_status().json()


def fill(client, text, target=''):
    return client.post(WORK + '/form-draft', data={'text': text, 'target': target}).raise_for_status().json()


def preview(client, draft, values):
    return client.post(WORK + '/preview', json={
        **{key: draft[key] for key in ('id', 'template', 'revision', 'binding')}, 'values': values,
    })


@pytest.mark.parametrize('question', [
    '교육훈련 규정과 불참 시 조치를 알려줘', '필수 교육은 누가 정하나요?',
    '교육 신청서 작성 방법을 알려줘', '내 교육 이수 기준과 의무를 알려줘',
    '교육 이수 계획 수립 절차는 무엇인가요?', '근무성적평정 기준과 절차를 알려줘',
    '인사평가 자기기술서는 어떻게 작성하나요?', '자기평가서 작성 기준 알려줘',
    '교육 신청서를 작성하지 말고 규정만 알려줘',
])
def test_rules_keep_existing_source_checked_rag(question):
    assert hr_tools.fast_tool(question) == 'search_hr_rules'


@pytest.mark.parametrize('question, expected', [
    ('내 교육 이수 현황 보여줘', 'training'), ('내 필수 교육 마감일 언제야?', 'training'),
    ('내 교육 이수 계획 만들어줘', 'training_plan'), ('교육훈련 신청서 작성해줘', 'training_request'),
    ('교육 참가 신청서 만들어줘', 'training_request'), ('자기평가서 작성해줘', 'evaluation'),
    ('자기실적평가서 작성해줘', 'evaluation'), ('내 인사평가 결과 조회해줘', 'evaluation_status'),
    ('내 평가 점수 계산해줘', 'evaluation_status'),
])
def test_education_tasks_are_explicit_code_tools(question, expected):
    assert hr_tools.fast_tool(question) == 'work:' + expected


def test_rule_and_form_requests_use_the_existing_compound_flow(clients):
    result = ask(clients(), '교육훈련 규정 알려주고 교육 신청서 작성해줘')
    assert result['action'] == 'compound'
    assert result['steps'][0]['route']['action'] == 'rag'
    assert result['steps'][1]['route']['result']['draft']['template'] == 'training_request'


def test_training_draft_reports_missing_then_uses_only_supplied_fields(clients):
    owner = clients()
    empty = fill(owner, '교육훈련 신청서 작성해줘')
    assert empty['target'] == 'employee:training_request'
    assert empty['fields'] == {}
    assert '교육 과정, 교육일, 신청 사유' in empty['result']['text']
    complete = fill(owner, '교육훈련 신청서 작성해줘\n교육 과정명: 업무 자동화 입문\n교육일: 12월 3일\n사유: 반복 업무 개선')
    assert complete['fields'] == {'program': '업무 자동화 입문', 'day': '2026-12-03', 'reason': '반복 업무 개선'}
    assert complete['result']['draft']['approval_line'] == ['소속 부서', '교육 담당']
    assert '실제 일정·정원·비용' in complete['result']['text']
    assert complete['result']['draft']['public_form']['kind'] == 'adapted'


def test_evaluation_draft_accepts_aliases_and_never_invents_performance(clients):
    owner = clients()
    initial = fill(owner, '자기실적평가서 작성해줘\n기간: 2026년 하반기\n업무 목표: 안내 문서 개선')
    assert initial['fields'] == {'period': '2026년 하반기', 'goals': '안내 문서 개선'}
    assert '주요 실적·근거, 개선 계획' in initial['result']['text']
    followup = fill(owner, '주요 실적: 안내 문서 3건 정리\n보완 계획: 월 1회 내용 검토', 'employee:evaluation')
    assert followup['fields'] == {'detail': '안내 문서 3건 정리', 'plan': '월 1회 내용 검토'}
    assert all(not row['value'] for row in followup['result']['draft']['fields'] if row['key'] in {'period', 'goals'})
    assert '점수·등급' in followup['result']['text']
    assert followup['result']['draft']['approval_line'] == ['소속 부서', '평가 담당']
    result = ask(owner, '내 인사평가 결과 조회해줘')['result']
    assert '연결돼 있지 않아요' in result['text'] and 'draft' not in result


@pytest.mark.parametrize('program, day, issue', [
    ('없는 과정', '2026-12-03', '과정명'), ('업무 자동화 입문', '2026-11-23', '교육일'),
    ('업무 자동화 입문', '2026-12-11', '교육일'), ('개인정보보호 교육', '2026-11-25', '이수'),
])
def test_training_conditions_are_checked_without_fabricating_eligibility(clients, program, day, issue):
    owner = clients()
    draft = owner.get(WORK + '/templates/training_request').raise_for_status().json()
    result = preview(owner, draft, dict(program=program, day=day, reason='신청')).raise_for_status().json()
    assert not result['submittable'] and issue in ' '.join(result['issues'])
    rejected = owner.post(WORK + '/items/' + draft['id'] + '/submit', json={
        'revision': result['item']['revision'], 'confirmed': True})
    assert rejected.status_code == 422


def test_training_submission_rechecks_duplicates_and_owner_access(clients):
    owner, other, guest = clients(), clients('hr.b'), clients('guest')
    assert guest.get(WORK + '/templates/training_request').status_code == 401
    first = owner.get(WORK + '/templates/training_request').raise_for_status().json()
    second = owner.get(WORK + '/templates/training_request').raise_for_status().json()
    values = dict(program='업무 자동화 입문', day='2026-12-03', reason='업무 역량 개선')
    one = preview(owner, first, values).raise_for_status().json()
    two = preview(owner, second, values).raise_for_status().json()
    assert one['submittable'] and two['submittable']
    assert preview(other, first, values).status_code == 403
    path = WORK + '/items/' + first['id']
    assert other.get(path).status_code == 404
    assert owner.post(path + '/submit', json={'revision': one['item']['revision']}).status_code == 422
    accepted = owner.post(path + '/submit', json={
        'revision': one['item']['revision'], 'confirmed': True}).raise_for_status().json()
    assert accepted['status'] == 'submitted'
    rejected = owner.post(WORK + '/items/' + second['id'] + '/submit', json={
        'revision': two['item']['revision'], 'confirmed': True})
    assert rejected.status_code == 422 and '이미' in rejected.json()['detail']
    other_draft = other.get(WORK + '/templates/training_request').raise_for_status().json()
    assert preview(other, other_draft, values).raise_for_status().json()['submittable']
    state = ask(owner, '내 교육 이수 현황 보여줘')['result']['tables'][0]['rows']
    assert next(row for row in state if row[0] == values['program'])[3] == '신청 가능'
    # Final reviewer processing remains separate; submission alone is not course completion.
    approved = hr_work_store.review(first['id'], accepted['revision'], 'approved')
    assert approved['status'] == 'approved'
    state = ask(owner, '내 교육 이수 현황 보여줘')['result']['tables'][0]['rows']
    assert next(row for row in state if row[0] == values['program'])[3] == '신청 완료'


def test_evaluation_preview_download_and_explicit_demo_submission(clients):
    owner, other = clients(), clients('hr.b')
    prepared = fill(owner, '자기평가서 작성해줘\n평가 기간: 2026년 하반기\n목표: 업무 문서 개선\n'
                    '주요 실적: 안내서 3건 정리\n개선 계획: 월 1회 점검')
    draft = prepared['result']['draft']
    values = {row['key']: row['value'] for row in draft['fields']}
    checked = preview(owner, draft, values).raise_for_status().json()
    assert checked['submittable']
    path = WORK + '/items/' + draft['id']
    assert other.get(path + '/download').status_code == 404
    download = owner.get(path + '/download').raise_for_status()
    from io import BytesIO
    from pypdf import PdfReader
    assert download.headers['Content-Type'].startswith('application/pdf')
    original_page = ''.join(PdfReader(BytesIO(download.content)).pages[0].extract_text().split())
    assert '안내서3건정리' in original_page
    item = owner.post(path + '/submit', json={
        'revision': checked['item']['revision'], 'confirmed': True}).raise_for_status().json()
    assert item['status'] == 'submitted' and item['approval_line'] == ['소속 부서', '평가 담당']
    assert '미연결' in ask(owner, '내 평가 등급 결과 조회해줘')['result']['sources'][0]['title']
