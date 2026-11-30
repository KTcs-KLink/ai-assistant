from collections import Counter
from datetime import date
from io import BytesIO
from hashlib import sha256
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from server import benefits_api, hr_data_policy, hr_employee_work, hr_form_style, hr_public_forms, hr_reference_forms, hr_work_api


BASE = '/api/benefits/hr'
API = BASE + '/work/reference-form'
TRAINING = '교육 신청서로 정리해 줘. 12월 8일 정보보호 기본 교육을 들으려고 해.'
MEETING = (
    '회의록 써줘. 회의 제목은 운영 점검입니다. 회의일: 2026-12-11.\n회의 메모:\n'
    '기존 화면의 문제를 논의했음.\n새 화면은 다음 주에 공개하기로 했음.\n'
    '후속으로 운영팀이 12월 15일까지 안내문을 공유해야 함.'
)
PURCHASE = (
    '구매 품의서 작성해줘. 작성 부서: 운영팀, 작성자: 시연 직원, 작성일: 12월 1일, '
    '납품 희망일: 12월 18일, 구매 필요성: 기존 장비 교체 예정, 세부 내역: 노트북 2대 개당 800,000원.'
)
COOPERATION = (
    '업무 협조 요청서로 정리해 주세요. 작성 부서: 운영팀, 작성자: 시연 직원, 받는 부서: 총무팀, '
    '회신 기한: 12월 18일, 요청 내용은 월간 재고 현황 공유, 요청 배경은 재고 정리 일정 조율, '
    '필요한 결과물은 월간 재고 현황표.'
)


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr(hr_employee_work, 'today', lambda: date(2026, 11, 27))
    app = FastAPI()
    app.include_router(benefits_api.router)
    app.include_router(hr_work_api.router)
    hr_data_policy.install(app)
    with TestClient(app) as client:
        yield client


def fields(draft):
    return {field['key']: field['value'] for field in draft['fields']}


def chat(service, question):
    response = service.post(BASE + '/assistant-route', json={'question': question}).raise_for_status()
    assert response.headers['x-klink-llm-calls'] == '0'
    return response.json()


def download_xml(service, target, values):
    response = service.post(API + '/download', json={'target': target, 'values': values}).raise_for_status()
    assert 'wordprocessingml.document' in response.headers['content-type']
    assert response.headers['Cache-Control'] == 'no-store'
    with ZipFile(BytesIO(response.content)) as archive:
        return archive.read('word/document.xml').decode()


def sample_value(field):
    if field['kind'] == 'line_items':
        return '[{"item":"노트북","quantity":"2","unit_price":"800000"}]'
    if field['key'] == 'duration':
        return '1일'
    if field['kind'] == 'select':
        return field['options'][0]
    if field['kind'] == 'date':
        return '2026-12-04' if field['key'] in {'end', 'return_date'} else '2026-12-03'
    if field['kind'] == 'datetime-local':
        return '2026-12-03T18:00' if field['key'] == 'end' else '2026-12-03T09:00'
    return {'number': '1', 'time': '09:00', 'tel': '02-123-4567',
            'multiline': '자료를 확인했음'}.get(field['kind'], '시연 항목')


def test_all_registered_forms_can_be_chosen_reviewed_and_exported(service):
    assert service.post(API + '/prepare', json={'target': 'employee:minutes'}).status_code == 401
    service.post('/api/benefits/session/reference').raise_for_status()
    assert service.post(BASE + '/work/submit', json={}).status_code == 423
    picker = chat(service, '서식 목록 보여줘')['result']['reference_form']
    assert picker['kind'] == 'choose'
    assert Counter(row['group'] for row in picker['options']) == {'employee': 26, 'report': 4, 'approval': 15}
    other_entry_points = {'employee:payroll_inquiry','employee:memo_result','employee:memo_minutes'}
    assert {row['target'] for row in picker['options']} == set(hr_reference_forms.TITLES) - other_entry_points
    for row in picker['options']:
        target = row['target']
        draft = service.post(API + '/prepare', json={'target': target}).raise_for_status().json()
        assert draft['target'] == target and draft['title'] == row['title']
        assert draft['fields'] and all(field['value'] == '' for field in draft['fields'])
        required = {field['key']: sample_value(field) for field in draft['fields'] if field['required']}
        if target == 'employee:attendance_fix':
            required['check_out'] = '18:00'
        if target == 'employee:profile_change':
            required['phone'] = '02-123-4567'
        reviewed = service.post(API + '/review', json={'target': target, 'values': required}).raise_for_status().json()
        assert all(fields(reviewed)[key] for key in required)
        assert row['title'] in download_xml(service, target, fields(reviewed))


def test_conversational_training_keeps_known_fields_asks_reason_and_exports_edits(service):
    service.post('/api/benefits/session/reference').raise_for_status()
    draft = chat(service, TRAINING)['result']['reference_form']
    target = draft['target']
    assert target == 'employee:training_request'
    values = fields(draft)
    assert values == {'program': '정보보호 기본 교육', 'day': '2026-12-08', 'reason': ''}
    missing = service.post(API + '/review', json={'target': target, 'values': values})
    assert missing.status_code == 422 and '사유' in missing.json()['detail']
    values['reason'] = '신규 업무에 활용하려고 해'
    review = service.post(API + '/review', json={'target': target, 'values': values}).raise_for_status().json()
    assert fields(review)['reason'] == '신규 업무에 활용할 예정입니다.'
    xml = download_xml(service, target, fields(review))
    assert all(text in xml for text in ('2026-12-08', '정보보호 기본 교육', '신규 업무에 활용할 예정입니다.'))


def test_reports_and_approval_forms_use_their_fields_and_keep_facts(service):
    service.post('/api/benefits/session/reference').raise_for_status()
    meeting = chat(service, MEETING)['result']['reference_form']
    assert meeting['target'] == 'employee:minutes'
    assert fields(meeting)['subject'] == '운영 점검'
    assert fields(meeting)['day'] == '2026-12-11'
    assert meeting['sections'] == [
        {'title': '주요 논의', 'lines': ['기존 화면의 문제를 논의했습니다.']},
        {'title': '결정 사항', 'lines': ['새 화면은 다음 주에 공개하기로 했습니다.']},
        {'title': '후속 업무', 'lines': ['후속으로 운영팀이 12월 15일까지 안내문을 공유해야 합니다.']},
    ]
    cooperation = chat(service, COOPERATION)['result']['reference_form']
    assert cooperation['target'] == 'approval:cooperation'
    values = fields(cooperation)
    assert values['recipient_department'] == '총무팀' and values['due_date'] == '2026-12-18'
    assert values['request'] == '월간 재고 현황을 공유해 주시기 바랍니다.'
    purchase = chat(service, PURCHASE)['result']['reference_form']
    assert purchase['target'] == 'approval:purchase'
    values = fields(purchase)
    assert values['items'] == '[{"item":"노트북","specification":"","quantity":"2","unit_price":"800000"}]'
    target = purchase['target']
    assert '합계 1,600,000원' in download_xml(service, target, fields(purchase))


def test_ambiguous_notes_keep_original_and_policy_routes_stay_available(service):
    service.post('/api/benefits/session/reference').raise_for_status()
    question = '교육 신청이랑 출장 관련 업무 문서로 정리해 줘.'
    choice = chat(service, question)['result']['reference_form']
    assert choice['kind'] == 'choose' and choice['text'] == question
    assert chat(service, '연차 신청 절차를 정리해줘')['action'] == 'rag'
    assert chat(service, '내 연차 몇 개 남았어?')['action'] == 'clarification'
    draft = chat(service, '교육 신청서 작성해줘. 퇴사일 12월 21일, 교육 과정: 정보보호 기본 교육.')['result']['reference_form']
    assert fields(draft)['day'] == ''
    travel = chat(service, '12월 15일부터 12월 16일까지 부산에 설비를 점검하러 출장 갈 거야. 출장신청서 써줘.')['result']['reference_form']
    assert travel['target'] == 'approval:travel'
    assert {key: fields(travel)[key] for key in ('start', 'end', 'destination')} == {
        'start': '2026-12-15', 'end': '2026-12-16', 'destination': '부산',
    }
    assert '설비를 점검' in fields(travel)['purpose']


def test_keyword_notes_and_long_prose_keep_the_draft_path(service):
    service.post('/api/benefits/session/reference').raise_for_status()
    keyword = chat(service, '재직증명서 발급 신청서, 메모: 금융기관 제출용')['result']['reference_form']
    assert '금융기관' in fields(keyword)['purpose']
    notes = '\n'.join(f'운영 자료 {index}건을 점검했음.' for index in range(1, 41))
    question = '회의록 써줘. 회의 제목: 운영 점검, 회의일: 2026-12-11.\n회의 메모:\n' + notes
    assert 500 < len(question) < 6000
    report = chat(service, question)['result']['reference_form']
    assert len(report['sections'][0]['lines']) == 40
    assert report['sections'][0]['lines'][-1] == '운영 자료 40건을 점검했습니다.'
    assert service.post(BASE + '/assistant-route', json={'question': '급여 기준을 알려줘. ' * 60}).status_code == 422


def test_formalizer_preserves_intent_condition_and_all_notes():
    assert hr_form_style.sentence('비용은 식비 포함', '비용') == '비용은 식비 포함입니다.'
    assert hr_form_style.sentence('확인되면 배포하기로 했음', '결정 사항') == '확인되면 배포하기로 했습니다.'
    lines = [f'자료 {index}건을 점검했음.' for index in range(1, 15)]
    sections = hr_form_style.report_sections('minutes', '\n'.join(lines))
    assert len(sections[0]['lines']) == len(lines)
    assert sections[0]['lines'][-1] == '자료 14건을 점검했습니다.'


def test_reference_can_download_only_catalogued_public_source_files(service):
    for key, record in hr_public_forms.CATALOG['files'].items():
        reply = service.get(hr_public_forms.FILE_ROUTE + key).raise_for_status()
        assert sha256(reply.content).hexdigest() == record['sha256']
    assert service.get(hr_public_forms.FILE_ROUTE + 'unregistered').status_code == 423
