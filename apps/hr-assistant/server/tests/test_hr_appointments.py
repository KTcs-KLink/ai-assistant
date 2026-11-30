"""D01-03 chat forms, authority and existing local approval boundaries."""
from io import BytesIO

from httpx import HTTPTransport
from pypdf import PdfReader
import pytest

from server import hr_retrieval_rules, hr_tools
from server.tests.test_hr_employee_work import (  # Reuse the existing isolated HR demo fixtures.
    WORK, ROUTE, ask, save, confirm, demo, client, recruitment_operator, recruit_login,
)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def reject(*args, **kwargs):
        pytest.fail('D01-03 form and authorization checks must not call a model or external system.')
    monkeypatch.setattr(HTTPTransport, 'handle_request', reject)


def prepare(owner, text, target='employee:profile_change'):
    return owner.post(WORK+'/form-draft', data=dict(text=text, target=target))


def values(draft):
    return {row['key']: row['value'] for row in draft['fields'] if row['value']}


def profile(owner):
    reply = ask(owner, '내 인사정보 조회해줘')['result']
    return dict(reply['tables'][0]['rows'])


def test_profile_draft_reports_conditional_missing_fields_without_inventing_values(client):
    owner = client('hr.a')
    result = ask(owner, '인사정보 변경 신청서 작성해줘')['result']
    assert result['draft']['template'] == 'profile_change'
    assert values(result['draft']) == {}
    assert all(label in result['text'] for label in ('새 주소 또는 새 연락처', '신청 사유', '시연 승인'))
    assert result['draft']['approval_line'] == ['인사정보 담당']
    assert '시연 인사정보 변경 양식' in result['sources'][0]['title']
    prepared = prepare(owner, '인사정보 변경 신청서 작성해줘').raise_for_status().json()
    assert '새 주소 또는 새 연락처' in prepared['result']['text']


@pytest.mark.parametrize('text, expected', [
    ('새 주소: 시연시 예시로 24\n신청 사유: 이사', {'address': '시연시 예시로 24', 'reason': '이사'}),
    ('새 연락처: 010-0000-0000\n신청 사유: 연락처 변경', {'phone': '010-0000-0000', 'reason': '연락처 변경'}),
    ('주소는 시연시 예시로 25입니다\n연락처는 010-0000-0001\n사유는 이사예요',
     {'address': '시연시 예시로 25', 'phone': '010-0000-0001', 'reason': '이사'}),
    ('새 주소: 시연로 26, 새 연락처: 02-000-0000, 변경 사유: 등록 정보 정정',
     {'address': '시연로 26', 'phone': '02-000-0000', 'reason': '등록 정보 정정'}),
])
def test_labelled_profile_fields_stay_in_local_form_without_masking(client, text, expected):
    result = prepare(client('hr.a'), text).raise_for_status().json()
    assert result['kind'] == 'employee' and result['fields'] == expected
    assert values(result['result']['draft']) == expected


@pytest.mark.parametrize('text', [
    '새 연락처: 전화번호를 나중에 알려줄게',
    '새 연락처: 010-0000-0000\n새 연락처: 010-0000-0001',
    '새 주소: 시연로 1\n부서: 임의부서\n사유: 변경',
    '새 주소: 시연로 1\n사유: 비밀번호=do-not-store',
    '새 주소: 시연로 1\n사유: 010-0000-0000',
    '새 연락처: 010-0000-0000\n사유: user@example.test',
])
def test_ambiguous_or_unsupported_profile_fields_are_rejected(client, text):
    assert prepare(client('hr.a'), text).status_code == 422


def test_profile_only_accepts_authenticated_owner_and_keeps_phone_out_of_rag(client):
    owner, guest = client('hr.a'), client('guest')
    assert prepare(guest, '새 주소: 시연로 1').status_code == 403
    for text in ('hr.b 인사정보 변경 신청서 작성해줘', '동료의 주소 변경 신청서 작성해줘'):
        assert prepare(owner, text).status_code == 403
    assert owner.post(ROUTE, json={'question': '새 연락처: 010-0000-0000'}).status_code == 422
    assert prepare(owner, '새 연락처: 010-0000-0000').status_code == 200


def test_profile_chat_draft_preview_submit_return_resume_and_approval(client, recruitment_operator):
    owner, other = client('hr.a'), client('hr.b')
    operator = recruitment_operator
    before, other_before = profile(owner), profile(other)
    draft = prepare(owner, '인사정보 변경 신청서 작성해줘').json()['result']['draft']
    reason_only = prepare(owner, '신청 사유: 이사').json()['fields']
    preview = save(owner, draft, reason_only)
    assert preview['issues'] == ['새 주소 또는 새 연락처'] and not preview['submittable']
    assert confirm(owner, preview['item']).status_code == 422
    draft['revision'] = preview['item']['revision']
    incoming = prepare(owner, '새 주소: 시연로 31\n새 연락처: 010-0000-0031').json()['fields']
    complete = {**reason_only, **incoming}
    ready = save(owner, draft, complete)
    assert ready['submittable'] and not ready['issues']
    assert profile(owner) == before
    body = {k: draft[k] for k in ('id', 'template', 'binding', 'revision')}
    assert other.post(WORK+'/preview', json={**body, 'values': complete}).status_code == 403
    assert owner.post(WORK+'/items/'+draft['id']+'/submit', json={
        'revision': ready['item']['revision'], 'confirmed': False}).status_code == 422
    assert other.get(WORK+'/items/'+draft['id']).status_code == 404
    doc = owner.get(WORK+'/items/'+draft['id']+'/download').raise_for_status()
    assert doc.headers['content-type'] == 'application/pdf'
    pages = PdfReader(BytesIO(doc.content)).pages
    assert '공무원 인사기록 변경신청서' in pages[0].extract_text()
    text = '\n'.join(page.extract_text() for page in pages)
    assert all(value in text for value in complete.values())
    assert other.get(WORK+'/items/'+draft['id']+'/download').status_code == 404
    submitted = confirm(owner, ready['item']).raise_for_status().json()
    assert submitted['status'] == 'submitted' and profile(owner) == before
    assert confirm(owner, ready['item']).json()['revision'] == submitted['revision']
    path = '/api/control/admin/work-approvals/'+draft['id']
    decision = dict(revision=submitted['revision'], confirmed=True, decision='returned')
    assert operator.post(path, json=decision).status_code == 401
    assert operator.post('/api/control/session/demo', json={'role': 'data_admin'}).status_code == 403
    assert operator.post(path, json=decision).status_code == 401
    recruit_login(operator)
    assert operator.post(path, json=decision).json()['status'] == 'returned'
    assert profile(owner) == before
    reopened = owner.get(WORK+'/items/'+draft['id']+'/draft').raise_for_status().json()
    assert values(reopened) == complete
    ready = save(owner, reopened, {**complete, 'address': '시연로 32'})
    stale = {k: reopened[k] for k in ('id', 'template', 'binding', 'revision')}
    assert owner.post(WORK+'/preview', json={**stale, 'values': complete}).status_code == 409
    submitted = confirm(owner, ready['item']).raise_for_status().json()
    approved = operator.post(path, json=dict(revision=submitted['revision'], confirmed=True, decision='approved'))
    assert approved.raise_for_status().json()['status'] == 'approved'
    after = profile(owner)
    assert after['주소'] == '시연로 32' and after['연락처'] == '010-0000-0031'
    assert all(after[key] == before[key] for key in ('부서', '직책', '직무'))
    assert profile(other) == other_before


def test_cancelled_profile_request_does_not_change_profile(client):
    owner = client('hr.a')
    before = profile(owner)
    draft = prepare(owner, '새 주소: 시연로 41\n사유: 등록 정보 정정').json()['result']['draft']
    saved = save(owner, draft, values(draft))
    submitted = confirm(owner, saved['item']).raise_for_status().json()
    assert confirm(owner, submitted, 'cancel').json()['status'] == 'cancelled'
    assert profile(owner) == before


@pytest.mark.parametrize('question', [
    '인사발령 절차와 기준은 무엇인가요?', '인사발령의 종류와 구분을 설명해줘',
    '발령일자는 사무 인계인수 기간을 어떻게 고려하나요?', '사업소 인사발령 보고 기한은 며칠인가요?',
    '인사정보 변경 신청 방법과 필요 서류를 알려줘', '주소 변경 신청 조건을 알려줘',
    '인사발령안 작성 기준을 알려줘',
])
def test_appointment_policy_stays_on_source_checked_regulation_route(question):
    assert hr_tools.fast_tool(question) == 'search_hr_rules'


@pytest.mark.parametrize('question, topic', [
    ('인사발령의 종류를 알려줘', 'appointment'),
    ('발령일자를 정할 때 인계인수 기간을 고려하나요?', 'appointment_date'),
    ('사업소 인사발령을 본사에 언제 보고하나요?', 'appointment_report'),
    ('정기 인사이동 시기와 수시 이동 기준은 무엇인가요?', 'personnel_transfer'),
])
def test_appointment_search_reuses_bounded_vocabulary_and_preserves_question(question, topic):
    plan = hr_retrieval_rules.retrieval_plan(question)
    assert plan['queries'][0] == question and topic in plan['topics']
    assert len(plan['queries']) <= 3 and plan['llm_planner_calls'] == 0


@pytest.mark.parametrize('question, topic', [
    ('사내 교육 발령일자 규정을 알려줘', 'education_assignment'),
    ('예정대로 복직 발령일자를 정하는 규정을 알려줘', 'reinstatement'),
    ('승진 발령일자 기준을 알려줘', 'promotion'),
])
def test_other_domains_keep_their_existing_search_topics(question, topic):
    plan = hr_retrieval_rules.retrieval_plan(question)
    assert topic in plan['topics']
    assert not {'appointment', 'appointment_date', 'appointment_report', 'personnel_transfer'} & set(plan['topics'])
