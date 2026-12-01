"""COMMON chat flows: no external writes or model experiments."""
import json
from io import BytesIO

import pytest

from server import hr_common, hr_form_fill, hr_tools, hr_work_media
from server.tests.test_hr_employee_work import client, demo, ask, save, confirm, WORK


def prepare(browser, text, target='', previous=None, *, automatic=False):
    data = {'text': text, 'target': target}
    if previous is not None:
        data['previous'] = json.dumps(previous, ensure_ascii=False)
    if automatic:
        data['automatic'] = 'true'
    response = browser.post(WORK + '/form-draft', data=data)
    assert response.status_code == 200, response.text
    return response.json()


def values(reply):
    return {field['key']: field['value'] for field in reply['result']['draft']['fields']}


@pytest.mark.parametrize(('memo', 'target', 'expected'), [
    ('국민은행에 재직 증빙 낼 거야. 용도는 대출 심사', 'employment_cert',
     {'recipient': '국민은행', 'purpose': '대출 심사'}),
    ('2026-12-03 연차, 사유는 개인 일정', 'leave_request',
     {'leave_kind': '연차', 'start': '2026-12-03', 'end': '2026-12-03', 'reason': '개인 일정'}),
    ('교육 과정: 데이터 분석 입문, 사유: 월간 업무 개선', 'training_request',
     {'program': '데이터 분석 입문', 'reason': '월간 업무 개선'}),
])
def test_chat_notes_select_and_fill_an_employee_form(client, memo, target, expected):
    reply = prepare(client('hr.a'), memo, automatic=True)
    assert reply['target'] == 'employee:'+target
    assert reply['result']['draft']['review_on_open'] is False
    assert {field: values(reply)[field] for field in expected} == expected


def test_chat_followup_keeps_previous_values_and_fills_missing_training_date(client):
    browser = client('hr.a')
    first = prepare(browser, '교육 과정: 데이터 분석 입문, 사유: 월간 업무 개선', automatic=True)
    assert '교육일: 내용' in first['result']['text']
    filled = prepare(browser, '교육일: 2026-12-03', first['target'], previous=values(first))
    assert values(filled) == {**values(first), 'day': '2026-12-03'}


def test_chat_purchase_notes_open_draft_and_leave_questions_to_chat(client):
    browser = client('hr.a')
    reply = prepare(browser, '키보드 2개 개당 30000원', automatic=True)
    assert reply['target'] == 'approval:purchase' and '키보드' in reply['fields']['items']
    for query in ('12월 3일 연차 가능한지 확인해 줘', '재직증명서 발급 절차를 알려줘', '제출처: 국민은행'):
        assert prepare(browser, query, automatic=True) == {'kind': 'unmatched'}


def test_generic_certificate_request_offers_types_without_writing(client):
    browser = client('hr.a')
    before = ask(browser, '내 증명서 신청 상태 조회해줘')['result']['items']
    reply = ask(browser, '증명서 신청해줘')['result']
    assert len(reply['followups']) == 3 and 'draft' not in reply
    assert ask(browser, '내 증명서 신청 상태 조회해줘')['result']['items'] == before


@pytest.mark.parametrize('question,template', [
    ('재직증명서 떼 줘', 'employment_cert'),
    ('경력증명서 신청할래', 'career_cert'),
    ('원천징수 증명서 발급해줘', 'income_cert'),
    ('결과보고서 작성해줘', 'meeting_report'),
])
def test_common_routes_reuse_signed_in_forms(client, question, template):
    reply = ask(client('hr.a'), question)
    assert reply['action'] == 'employee_work'
    assert reply['result']['draft']['template'] == template


@pytest.mark.parametrize('question', [
    '재직증명서 신청 방법과 필요 서류를 알려줘',
    '경력증명서 발급 조건을 정리해줘',
    '원천징수 증명서 발급 관련 규정을 알려줘',
    '회의록 작성 기준을 정리해줘',
    '회의 결과보고서 보관 기간 규정을 알려줘',
])
def test_common_policy_stays_in_source_checked_rule_route(question):
    assert hr_common.policy_question(question)
    assert hr_tools.fast_tool(question) == 'search_hr_rules'


def test_certificate_followup_preserves_inputs_and_requires_confirmation(client):
    owner, other, guest = client('hr.a'), client('hr.b'), client('guest')
    initial = prepare(owner, '재직증명서 작성해줘\n용도: 대출 심사\n제출처: 시연은행')
    changed = prepare(owner, '제출처는 시연저축은행이야', initial['target'], values(initial))
    fields = values(changed)
    assert fields['purpose'] == '대출 심사' and fields['recipient'] == '시연저축은행'
    draft = changed['result']['draft']
    preview = save(owner, draft, fields)
    item = preview['item']
    assert preview['submittable'] and item['status'] == 'draft'
    assert owner.post(WORK + f'/items/{item["id"]}/submit', json={
        'revision': item['revision'], 'confirmed': False}).status_code == 422
    assert confirm(other, item).status_code == 404
    assert guest.get(WORK + '/templates/employment_cert').status_code == 403
    issued = confirm(owner, item).raise_for_status().json()
    assert issued['status'] == 'issued'
    assert issued['values']['recipient'] == '시연저축은행'
    download = WORK + f'/items/{issued["id"]}/download'
    assert other.get(download).status_code == 404
    assert owner.get(download).content.startswith(b'%PDF')


def test_report_has_no_invented_date_people_decisions_or_due_dates(client, monkeypatch):
    monkeypatch.setattr(hr_work_media, 'select_lines', lambda *args: pytest.fail('unrequested model call'))
    reply = prepare(client('hr.a'), '회의록 작성해줘\n전사문: 시연 화면의 가독성을 논의했다.')
    fields = values(reply)
    assert fields['day'] == '' and fields['participants'] == ''
    assert '대상일' in reply['result']['text']
    assert '결정 사항\n- 전사문에서 미확인' in fields['note']
    assert '후속 업무\n- 전사문에서 미확인' in fields['note']
    assert not hr_common.policy_question('전사문: 회의록 작성 기준을 논의했다.')
    assert hr_common.action_rows(['후속 업무: 문구 정리 담당자: 인사 담당 기한: 2026-11-25'])[0][1:] == ('인사 담당', '2026-11-25')


def test_report_continues_and_regenerates_before_download(client):
    owner, other = client('hr.a'), client('hr.b')
    initial = prepare(owner, '회의 결과보고서 작성해줘\n회의 제목: 시연 점검\n회의일: 2026-11-19\n참석자: 인사 담당, 개발 담당\n'
                            '전사문: 주요 논의: 안내 문구를 검토했다.\n결정: 기존 안을 유지한다.\n후속 업무: 안내 문구 정리')
    fields = values(initial)
    assert fields['subject'] == '시연 점검' and fields['day'] == '2026-11-19'
    assert fields['participants'] == '인사 담당, 개발 담당'
    assert initial['result']['tables'][1]['rows'][0][1:] == ['미확인', '미확인']
    changed = prepare(owner, '전사문: 결정: 수정안을 채택한다.\n후속 업무: 수정안 공유 · 담당자: 개발 담당 · 기한: 2026-11-25',
                      initial['target'], fields)
    fields = values(changed)
    assert fields['day'] == '2026-11-19' and fields['subject'] == '시연 점검'
    assert '수정안을 채택' in fields['note'] and '기존 안을 유지' not in fields['note']
    assert changed['result']['tables'][1]['rows'][0][1:] == ['개발 담당', '2026-11-25']
    # Direct edits in the form also regenerate the file body at the review boundary.
    fields['transcript'] = '결정: 최종 시연안을 선택했다.'
    fields['note'] = '조작한 오래된 결과'
    preview = save(owner, changed['result']['draft'], fields)
    assert not preview['issues'] and not preview['submittable']
    assert '최종 시연안' in preview['item']['values']['note']
    assert '조작한' not in preview['item']['values']['note']
    path = WORK + f'/items/{preview["item"]["id"]}/download'
    document = owner.get(path).raise_for_status().content
    from hwpkit import HwpFile
    paragraphs = dict(HwpFile.open(BytesIO(document)).paragraphs())
    assert '최종 시연안' in paragraphs[24] and '시연 점검' in paragraphs[16]
    assert all('조작한' not in text for text in paragraphs.values())
    assert other.get(path).status_code == 404


def test_report_projection_keeps_all_input_and_exposes_any_shortening(client):
    text = '\n'.join(f'논의 {i:03d}: ' + '입력된 안건을 확인했습니다. ' * 3 for i in range(40))
    reply = prepare(client('hr.a'), '회의록 작성해줘\n전사문: ' + text)
    fields = values(reply)
    assert fields['transcript'] == text.strip()
    assert len(fields['note']) <= 1600 and '전체 내용은 회의 전사문' in fields['note']
    assert len(reply['result']['tables'][0]['rows']) >= 40
    assert hr_work_media.source_lines('후속 1\n후속 2') == ['후속 1', '후속 2']
    with pytest.raises(Exception) as error:
        hr_work_media.source_lines('\n'.join('내용' for _ in range(201)))
    assert error.value.status_code == 422


@pytest.mark.parametrize('prior', ['null', '[]', '{"sql":"select *"}', '{"purpose": 2}'])
def test_continuation_rejects_unregistered_or_malformed_values(client, prior):
    response = client('hr.a').post(WORK + '/form-draft', data={
        'text': '용도: 시연', 'target': 'employee:employment_cert', 'previous': prior})
    assert response.status_code == 422


def test_common_report_forms_are_discoverable(client):
    templates = client('hr.a').get(WORK + '/catalog').json()['templates']
    assert {'minutes', 'meeting_report', 'work_report'} <= {row['id'] for row in templates}
