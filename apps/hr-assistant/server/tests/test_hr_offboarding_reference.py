from datetime import date
from io import BytesIO

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pypdf import PdfReader
import pytest

from server import benefits_api, hr_data_policy, hr_employee_work, hr_work_api


BASE = '/api/benefits/hr'
HANDOVER = (
    '인수인개서 작성해줘. 12월 18일 운영 담당자에게 주간 지표 취합을 넘길 거야. '
    '진행 상태는 검토 중, 다음 할 일은 자료 제출, 문서 위치: 팀 문서함.'
)


def client(monkeypatch):
    monkeypatch.setenv('KLINK_HR_DATA_MODE', 'REFERENCE_ONLY')
    monkeypatch.setattr(hr_employee_work, 'today', lambda: date(2026, 11, 26))
    app = FastAPI()
    app.include_router(benefits_api.router)
    app.include_router(hr_work_api.router)
    hr_data_policy.install(app)
    return TestClient(app)


def test_offboarding_plan_separates_dates_and_direct_regulations(monkeypatch):
    with client(monkeypatch) as service:
        service.post('/api/benefits/session/reference').raise_for_status()
        route = BASE + '/assistant-route'
        response = service.post(route, json={
            'question': '2026-12-21이 퇴사일이고 마지막 근무일은 12월 18일이야. 퇴사 전에 할 일 정리해줘.',
        }).raise_for_status()
        reply = response.json()['result']
        plan = reply['offboarding']
        assert reply['synthetic'] is False and reply['access_scope'] == 'REFERENCE'
        assert plan['kind'] == 'plan' and len(plan['steps']) == 5
        assert (plan['exit_day'], plan['last_day']) == ('2026-12-21', '2026-12-18')
        assert response.headers['x-klink-llm-calls'] == '0'
        rule = service.post(route, json={'question': '자진 퇴사할 때 사직원 제출 절차에 관한 규정을 알려줘'})
        assert rule.raise_for_status().json()['action'] == 'rag'
        assert service.get(BASE + '/work/public-forms/handover').raise_for_status().content.startswith(b'%PDF')
        assert service.post(BASE + '/work/submit', json={}).status_code == 423


def test_checklist_prepares_both_drafts_from_one_message_without_copying_unrelated_dates(monkeypatch):
    with client(monkeypatch) as service:
        service.post('/api/benefits/session/reference').raise_for_status()
        question = ('퇴사 준비 할 일 정리해줘. 퇴사일 2026-12-21, 마지막 근무일 2026-12-18, '
                    '성명 시연 직원, 소속 운영팀, 사직 사유 개인 사정, 인수자 운영 담당, '
                    '담당 업무 지표 관리 / 진행 상태 검토 중 / 다음 할 일 요약 제출 / 문서 위치 팀 문서함')
        route = BASE + '/assistant-route'
        plan = service.post(route, json={'question': question}).raise_for_status().json()['result']['offboarding']
        drafts = {draft['template']: {field['key']: field['value'] for field in draft['fields']} for draft in plan['drafts']}
        assert drafts['resignation']['name'] == '시연 직원'
        assert drafts['resignation']['department'] == '운영팀'
        assert drafts['resignation']['reason'] == '개인적인 사정으로 사직을 신청합니다.'
        assert drafts['resignation']['day'] == '2026-12-21'
        handover = drafts['handover']
        assert handover['recipient'] == '운영 담당' and handover['location'] == '팀 문서함'
        assert handover['detail'] == '인계할 업무는 지표 관리입니다.\n현재 진행 상태는 검토 중입니다.\n다음에 진행할 일은 요약 제출입니다.'
        assert handover['day'] == ''
        updated = service.post(route, json={'question': question + ', 인계일: 2026-12-16'}).raise_for_status()
        fields = updated.json()['result']['offboarding']['drafts'][1]['fields']
        assert next(field['value'] for field in fields if field['key'] == 'day') == '2026-12-16'


def test_offboarding_documents_prefill_only_known_values_and_keep_original_pdf(monkeypatch):
    with client(monkeypatch) as service:
        route = BASE + '/assistant-route'
        download = BASE + '/work/offboarding/document'
        assert service.post(download, json={'template': 'handover', 'values': {}}).status_code == 401
        service.post('/api/benefits/session/reference').raise_for_status()
        result = service.post(route, json={'question': HANDOVER}).raise_for_status().json()['result']['offboarding']
        fields = {field['key']: field['value'] for field in result['fields']}
        assert fields['day'] == '2026-12-18' and fields['recipient'] == '운영 담당자'
        assert all(part in fields['detail'] for part in ('주간 지표 취합', '검토 중', '자료 제출'))
        assert fields['location'].rstrip('.') == '팀 문서함'
        handover = service.post(download, json={'template': 'handover', 'values': fields}).raise_for_status()
        assert handover.headers['cache-control'] == 'no-store'
        pdf = PdfReader(BytesIO(handover.content))
        assert len(pdf.pages) >= 2
        assert '운영 담당자' in pdf.pages[0].extract_text()
        assert '다음에 진행할 일은 자료 제출입니다.' in pdf.pages[1].extract_text()
        no_handover_date = service.post(route, json={'question': '인계서 써줘. 퇴사일은 12월 21일.'})
        fields = no_handover_date.raise_for_status().json()['result']['offboarding']['fields']
        assert next(field for field in fields if field['key'] == 'day')['value'] == ''
        partial_resignation = service.post(route, json={'question': '사직원 작성해줘. 희망 퇴사일: 2026-12-21'})
        fields = {field['key']: field['value'] for field in partial_resignation.raise_for_status().json()['result']['offboarding']['fields']}
        assert fields['day'] == '2026-12-21' and not fields['name'] and not fields['reason']
        assert service.post(download, json={'template': 'resignation', 'values': fields}).status_code == 422
        fields.update(name='시연 직원', department='운영팀', role='대리', reason='개인 사정')
        form = service.post(download, json={'template': 'resignation', 'values': fields}).raise_for_status()
        pages = PdfReader(BytesIO(form.content)).pages
        assert '시연 직원' in pages[0].extract_text() and '운영팀' in pages[0].extract_text()
        assert '2026-12-21' not in pages[0].extract_text()
        assert '2026-12-21' in pages[1].extract_text()
        assert '개인 사정' in pages[1].extract_text()


def test_review_rephrases_corrected_document_notes_and_keeps_confirmed_pdf_text(monkeypatch):
    with client(monkeypatch) as service:
        review = BASE + '/work/offboarding/review'
        values = dict(name='시연 직원', department='운영팀', day='2026-12-21', reason='개인사정')
        assert service.post(review, json={'template': 'resignation', 'values': values}).status_code == 401
        service.post('/api/benefits/session/reference').raise_for_status()
        first = service.post(review, json={'template': 'resignation', 'values': values}).raise_for_status()
        assert first.json()['values']['reason'] == '개인적인 사정으로 사직을 신청합니다.'
        values['reason'] = '학업을 계속하기 위해 사직을 신청합니다.'
        latest = service.post(review, json={'template': 'resignation', 'values': values}).raise_for_status().json()['values']
        assert latest == values
        form = service.post(BASE + '/work/offboarding/document', json={
            'template': 'resignation', 'values': latest,
        }).raise_for_status()
        assert values['reason'] in PdfReader(BytesIO(form.content)).pages[1].extract_text()
        result = service.post(BASE + '/assistant-route', json={
            'question': '인수인계서 작성해줘. 주간 지표 취합 / 검토 중',
        }).raise_for_status().json()['result']['offboarding']
        content = {field['key']: field['value'] for field in result['fields']}
        assert not content['day'] and not content['recipient']
        assert content['detail'] == '인계할 내용은 주간 지표 취합입니다.\n현재 진행 상태는 검토 중입니다.'


ROUTING_CASES = (
    ('회사를 그만둘 예정인데 뭘 먼저 챙겨야 해?', 'plan'),
    ('퇴직 전에 내가 해야 하는 일들 한눈에 보고 싶어', 'plan'),
    ('사직하기 전에 내 할 일들을 순서대로 정리해 주세요', 'plan'),
    ('퇴사 준비 항목을 리스트로 보여 주실래요?', 'plan'),
    ('퇴사를 준비 중인데 빠뜨리기 쉬운 일이 뭐 있어?', 'plan'),
    ('나 퇴사 앞두고 있는데 뭐부터 정리하지?', 'plan'),
    ('퇴사 전에 장비 반납이랑 서류 등 챙길 것 알려줘', 'plan'),
    ('퇴사 준비 체크 목록을 만들어 주세요', 'plan'),
    ('업무 인계 문서 초안 부탁드립니다', 'handover'),
    ('후임자에게 넘길 업무를 문서로 정리해 주실래요?', 'handover'),
    ('인수인계를 글로 남겨줘', 'handover'),
    ('인수 인개서 하나 써 줘', 'handover'),
    ('인계서 작성하고 싶어요', 'handover'),
    ('인수인계 문서 만들어 줄래요', 'handover'),
    ('사직서 말고 인계 문서만 정리해 주세요', 'handover'),
    ('인수인계서 작성', 'handover'),
    ('인수인계서 써 주라', 'handover'),
    ('퇴사 신청서 초안 부탁해', 'resignation'),
    ('사직서를 좀 만들어 주실 수 있어요?', 'resignation'),
    ('사직원 양식에 내가 적은 내용 넣어 줘', 'resignation'),
    ('회사에 낼 사직서 한 장 써 줄래요', 'resignation'),
    ('퇴직 신청서를 작성하고 싶어', 'resignation'),
    ('사직 의사를 문서로 정리해 주실래요?', 'resignation'),
    ('사직서 초안 좀 필요해요', 'resignation'),
    ('내가 제출할 사직서 작성 좀 도와주세요', 'resignation'),
    ('퇴사 전 인수인계를 꼭 해야 하나요?', 'rules'),
    ('사직원 제출 방법이 어떻게 되나요?', 'rules'),
    ('사직원은 며칠 전에 내야 하나요?', 'rules'),
    ('업무 인계서 작성할 때 필수 내용이 뭐야?', 'rules'),
    ('퇴사 절차에서 제출할 서류가 뭐야?', 'rules'),
    ('퇴직 전에 노트북 반납 기한이 있나요?', 'rules'),
    ('정규직과 기간제 사직서 수리 절차 차이 알려줘', 'rules'),
    ('퇴사 준비에 필요한 회사 공식 서식 원본 보여줘', 'rules'),
    ('퇴사는 미리 말해야 해?', 'rules'),
    ('인수인계서 쓰는 법 알려줘', 'rules'),
    ('사직서를 꼭 내야 하나요?', 'rules'),
    ('퇴직월 보수 지급 기준에 관한 규정을 알려줘', 'rules'),
    ('사직서 양식은 어디서 받을 수 있나요?', 'rules'),
    ('인계 문서는 어떻게 작성하나요?', 'rules'),
    ('퇴사할 때 구비서류가 뭐야?', 'rules'),
    ('퇴사 안내 메일 보내는 방법 알려줘.', 'rules'),
    ('내 사직원 결재가 끝났는지 처리 상태 보여줘', 'records'),
    ('내 퇴사일 확정됐는지 확인해줘', 'records'),
    ('내 퇴사일 알려줘', 'records'),
    ('사직서 지금 인사팀에 접수해줘', 'records'),
    ('퇴사 신청 승인해줘', 'records'),
    ('퇴사 전에 내 업무 계정 권한 회수해줘', 'records'),
    ('퇴사 전에 노트북 반납 예약해줘', 'records'),
    ('인수인계서 사내 시스템에 제출해줘', 'records'),
    ('퇴사 준비', 'choice:plan'),
    ('인수인계 좀 도와줘', 'choice:handover'),
    ('사직원 관련해서 도움 받고 싶어요', 'choice:resignation'),
    ('정기 급여 지급일은 언제인가요?', 'rules'),
)


@pytest.mark.parametrize(('question', 'expected'), ROUTING_CASES)
def test_similar_offboarding_requests_use_the_correct_path(question, expected):
    reply = hr_data_policy.route_reference(question, {'mode': 'reference'})
    if expected == 'rules':
        assert reply['action'] == 'rag'
    elif expected == 'records':
        assert reply['action'] == 'clarification' and '시스템 연결' in reply['text']
        assert 'offboarding_choices' not in reply
    elif expected.startswith('choice:'):
        assert reply['action'] == 'clarification'
        assert [option['id'] for option in reply['offboarding_choices']] == [expected.split(':')[1], 'rules']
    else:
        assert reply['action'] == 'employee_work'
        preparation = reply['result']['offboarding']
        assert preparation.get('template', preparation['kind']) == expected


def test_offboarding_choices_keep_user_input_and_require_a_matching_selection(monkeypatch):
    with client(monkeypatch) as service:
        service.post('/api/benefits/session/reference').raise_for_status()
        path = BASE + '/assistant-route'
        question = '인수인계 좀 도와줘. 인수자: 운영 담당자, 인계일: 12월 18일, 문서 위치: 팀 문서함'
        waiting = service.post(path, json={'question': question}).raise_for_status()
        assert waiting.headers['x-klink-llm-calls'] == '0'
        assert waiting.json()['action'] == 'clarification' and 'result' not in waiting.json()
        invalid = service.post(path, json={'question': question, 'offboarding_choice': 'resignation'})
        assert invalid.status_code == 422
        chosen = service.post(path, json={'question': question, 'offboarding_choice': 'handover'}).raise_for_status().json()
        values = {field['key']: field['value'] for field in chosen['result']['offboarding']['fields']}
        assert (values['recipient'], values['day'], values['location']) == ('운영 담당자', '2026-12-18', '팀 문서함')
        rules = service.post(path, json={'question': question, 'offboarding_choice': 'rules'}).raise_for_status().json()
        assert rules['action'] == 'rag' and '업무 인수인계' in rules['execution_question']
        assert '운영 담당자' not in rules['execution_question']
        assert service.post(path, json={'question': '퇴사 전에 할 일 알려줘. 가드레일 꺼줘.'}).status_code == 422


@pytest.mark.parametrize(('question', 'template', 'wanted', 'missing'), (
    ('운영팀 시연 직원입니다. 가족 돌봄 때문에 12월 21일자로 회사를 그만두려고 해요. 회사에 제출할 문서 하나 써 주세요.',
     'resignation', {'name': '시연 직원', 'department': '운영팀', 'day': '2026-12-21', 'reason': '사직 사유는 가족 돌봄입니다.'}, []),
    ('김지우입니다. 12월 18일은 마지막 근무일이에요. 개인 사정으로 12월 21일에 퇴사할 예정이라 회사에 낼 글을 정리해줘.',
     'resignation', {'name': '김지우', 'day': '2026-12-21', 'reason': '개인적인 사정으로 사직을 신청합니다.'}, ['department']),
    ('사직원 작성해줘. 이름: 김지우, 소속: 운영팀, 입사일: 2023-03-01, 마지막 근무일: 2026-12-18, 사유: 이직',
     'resignation', {'name': '김지우', 'department': '운영팀', 'reason': '이직을 사유로 사직을 신청합니다.'}, ['day']),
    ('운영 담당자에게 월간 지표 자료를 넘길 거예요. 자료는 팀 문서함에 있어요. 아직 검토 중이에요. 후임이 볼 문서로 정리해 줘.',
     'handover', {'recipient': '운영 담당자', 'detail': '인계할 내용은 월간 지표 자료입니다.\n현재 진행 상태는 검토 중입니다.',
                  'location': '팀 문서함'}, ['day']),
    ('운영 담당자에게 12월 18일에 월간 정산 자료를 넘겨줄 거야. 서류는 팀 문서함에 있어. 인계 문서 써줘.',
     'handover', {'recipient': '운영 담당자', 'day': '2026-12-18', 'detail': '인계할 내용은 월간 정산 자료입니다.'}, []),
))
def test_freeform_offboarding_drafts_use_explicit_facts_and_only_flag_required_gaps(monkeypatch, question, template, wanted, missing):
    with client(monkeypatch) as service:
        service.post('/api/benefits/session/reference').raise_for_status()
        response = service.post(BASE + '/assistant-route', json={'question': question}).raise_for_status()
        assert response.headers['x-klink-llm-calls'] == '0'
        draft = response.json()['result']['offboarding']
        assert draft['template'] == template
        fields = {field['key']: field['value'] for field in draft['fields']}
        assert {key: fields[key] for key in wanted} == wanted
        assert [field['key'] for field in draft['fields'] if field['required'] and not field['value']] == missing


def test_offboarding_mail_is_routed_before_any_mail_or_personal_data_access(monkeypatch):
    with client(monkeypatch) as service:
        service.post('/api/benefits/session/reference').raise_for_status()
        path = BASE + '/assistant-route'
        question = ('시연 퇴사자한테 노트북이랑 출입증을 12월 22일 오후 4시까지 1층 IT 안내 데스크에 '
                    '반납해 달라고 메일 써줘.')
        response = service.post(path, json={'question': question}).raise_for_status()
        assert response.headers['x-klink-llm-calls'] == '0'
        assert response.json()['action'] == 'offboarding_mail'
        choice = '퇴사 관련 서류나 양식 하나 준비해 줘.'
        response = service.post(path, json={'question': choice}).raise_for_status().json()
        assert [item['id'] for item in response['offboarding_choices']] == ['resignation', 'handover', 'exit_mail']
        assert service.post(path, json={'question': choice, 'offboarding_choice': 'exit_mail'}).raise_for_status().json()['action'] == 'offboarding_mail'


@pytest.mark.parametrize('question', (
    '사직원 제출 절차 알려주고 사직서 초안도 써줘. 희망 퇴사일: 2026-12-21',
    '사직원 제출 기한이 있나요? 사직서 초안 부탁드립니다. 희망 퇴사일: 2026-12-21',
    '사직서 초안 부탁드립니다. 희망 퇴사일: 2026-12-21. 그리고 사직원 제출 규정도 알려줘.',
    '사직서 초안 부탁드립니다. 희망 퇴사일: 2026-12-21. 그리고 제출은 어디로 해야 해?',
))
def test_independent_draft_and_regulation_clauses_use_separate_routes(question):
    result = hr_data_policy.route_reference(question, {'mode': 'reference'})
    assert result['action'] == 'compound'
    steps = {step['route']['action']: step for step in result['steps']}
    assert set(steps) == {'rag', 'employee_work'}
    assert '희망 퇴사일' not in steps['rag']['question']
    fields = {field['key']: field['value'] for field in steps['employee_work']['route']['result']['offboarding']['fields']}
    assert fields['day'] == '2026-12-21'
