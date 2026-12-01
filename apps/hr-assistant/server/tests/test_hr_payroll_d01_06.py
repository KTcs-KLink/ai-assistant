"""D01-06 integration regressions using isolated accounts and preserved rule sources."""
from datetime import date
import json
import shutil

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from server import benefits_api, calculation_rules, hr_employee_work, hr_identity, hr_payroll
from server import hr_runtime, hr_tools, hr_work_api, hr_work_media, hr_work_store

WORK = '/api/benefits/hr/work'
ROUTE = '/api/benefits/hr/assistant-route'
TAX = '귀속연도: 2025\n신청 항목: 의료비, 기부금\n근로소득 기본자료: 제출\n공제 신청 내역: 제출\n의료비 증빙: 제출\n기부금 영수증: 미제출\n'


@pytest.fixture(scope='module')
def seed(tmp_path_factory):
    folder = tmp_path_factory.mktemp('payroll-seed')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(hr_identity, 'DIRECTORY', folder)
        patch.setenv('KLINK_HR_DATA_MODE', 'LOCAL_EMPLOYEE_DEMO')
        patch.delenv('KLINK_SHARE_ORIGIN', raising=False)
        hr_identity.provision()
    return folder


@pytest.fixture
def clients(seed, tmp_path, monkeypatch):
    shutil.copyfile(seed/'personal.sqlite3', tmp_path/'personal.sqlite3')
    accounts = {row['username']: row for row in json.loads((seed/'demo-access.json').read_text(encoding='utf-8'))}
    monkeypatch.setattr(hr_identity, 'DIRECTORY', tmp_path)
    monkeypatch.setattr(benefits_api, 'SESSIONS', {})
    monkeypatch.setattr(hr_employee_work, 'today', lambda: date(2026, 11, 24))
    monkeypatch.setenv('KLINK_HR_DATA_MODE', 'LOCAL_EMPLOYEE_DEMO')
    monkeypatch.delenv('KLINK_SHARE_ORIGIN', raising=False)
    monkeypatch.delenv('KLINK_HR_SINGLE_ACCOUNT', raising=False)
    monkeypatch.setenv('KLINK_HR_DEMO_PAYROLL_READS', '1')
    monkeypatch.setenv('KLINK_SUPABASE_HOLD', '1')
    monkeypatch.setenv('KLINK_HR_LIVE_561', '1')
    with hr_runtime.LOCK:
        hr_runtime.WINDOWS.clear()
    app = FastAPI()
    for router in (benefits_api.router, hr_tools.router, hr_work_api.router):
        app.include_router(router)
    def sign_in(name='hr.a'):
        client = TestClient(app)
        if name == 'reference':
            client.post('/api/benefits/session/reference').raise_for_status()
        elif name != 'anonymous':
            client.post('/api/benefits/session/personal-login', json={key: accounts[name][key] for key in ('username', 'password')}).raise_for_status()
        return client
    return sign_in


def ask(client, question):
    return client.post(ROUTE, json={'question': question}).raise_for_status().json()


def upload(client, text=TAX, purpose='tax', **fields):
    return client.post(WORK+'/attachment', data={'purpose': purpose, **fields}, files={'file': ('sample.txt', text.encode(), 'text/plain')})


def replace_record(kind, value, username='hr.a'):
    with hr_work_store.connection(write=True) as conn:
        owner = conn.execute('SELECT id FROM accounts WHERE username=?', (username,)).fetchone()['id']
        hr_work_store.save_record(conn, owner, kind, value)


@pytest.mark.parametrize('question, expected', [
    ('2026년 11월 내 수당 검증해줘', 'employee_work'),
    ('이번 달 근무수당 계산과 지급내역 검증해줘', 'employee_work'),
    ('수당 지급내역 점검해줘', 'employee_work'),
    ('2025년 연말정산 서류 점검해줘', 'employee_work'),
    ('2025년 연말정산 증빙 검토해줘', 'employee_work'),
    ('노무 규정 검토해줘', 'rag'),
    ('연장·야간·휴일수당 지급 기준을 알려줘', 'rag'),
    ('야간수당 가산율 알려줘', 'rag'),
    ('야간수당 주말에도 받을 수 있어?', 'rag'),
    ('내 야간수당 지급내역 확인 한번 부탁해', 'employee_work'),
    ('연말정산 제출 서류는 어떤 서류가 필요한가요?', 'rag'),
    ('연말정산 제출 절차를 알려줘', 'rag'),
    ('연말정산 공제 항목 규정을 알려줘', 'rag'),
    ('근로계약서와 근로시간·휴게·수당 기준을 비교해줘', 'employee_work'),
    ('연장·야간·휴일 근무수당 계산해줘', 'calculation'),
    ('연차수당 검증해줘', 'rag'),
    ('연차수당 계산해줘', 'calculation'),
])
def test_d01_06_routes(clients, question, expected):
    assert ask(clients(), question)['action'] == expected


def test_night_rule_reply_uses_the_verified_window_and_table(monkeypatch):
    from server import hr_answer, hr_evidence, hr_intent

    monkeypatch.setenv('KLINK_HR_INTEGRATED', '1')
    monkeypatch.setenv('KLINK_HR_INTENT_MODE', 'llm')
    monkeypatch.setenv('KLINK_HR_DIRECT_RULE_ANSWERS', '0')

    def unexpected(*args, **kwargs):
        pytest.fail('The calculator-only sources must not enter ordinary retrieval or GPT')

    monkeypatch.setattr(hr_intent, 'understand', unexpected)
    monkeypatch.setattr(hr_evidence, 'search', unexpected)
    result = hr_answer.generate('야간수당 지급 기준을 알려줘')
    assert result['status'] == 'answered'
    assert '당일 22시부터 다음 날 6시까지' in result['paragraphs'][0]['text']
    assert '통상임금 × 0.5/209' in result['paragraphs'][1]['text']
    assert result['provider_calls'] == result['sources'] == []
    assert result['employee_data_sent'] is result['ktcs_applicable'] is result['human_approved'] is False
    reference = result['calculation_reference']
    assert reference['scope'] == 'CALCULATION_RULE_REFERENCE_ONLY'
    assert reference['topic'] == 'night_allowance' and reference['general_rag_eligibility_changed'] is False
    assert [(source['id'], source['native_layout']['page']) for source in reference['basis']['sources']] == [
        ('night_window', 3), ('allowance_table', 8),
    ]
    assert all(source['origin_type'] == 'CALCULATION_ONLY_LAYOUT_REVIEW'
               and source['original_url'].endswith(f"/{source['id']}/original")
               for source in reference['basis']['sources'])


@pytest.mark.parametrize('question', [
    '야간수당 확인 가능해?',
    '내 야간수당 지급내역 조회해줘',
    '야간수당 계산해줘',
    '단시간 근로자 야간수당 지급 기준 알려줘',
    '연장·야간·휴일수당 지급 기준 알려줘',
])
def test_night_reference_does_not_take_over_other_tasks(question):
    assert hr_payroll.night_allowance_reference(question) is None


def test_night_reference_withholds_when_original_is_unavailable(monkeypatch):
    def unavailable():
        raise calculation_rules.RulesUnavailable('source unavailable')

    monkeypatch.setattr(calculation_rules, 'load', unavailable)
    reply = hr_payroll.night_allowance_reference('야간수당 지급 기준을 알려줘')
    assert reply['status'] == 'needs_review'
    assert reply['paragraphs'] == reply['sources'] == reply['provider_calls'] == []
    assert 'calculation_reference' not in reply


@pytest.mark.parametrize('question, subject, prefix', [
    ('야간수당 좀 봐줘', '야간수당', ''),
    ('야간 수당 좀 봐줄래?', '야간수당', ''),
    ('수당 확인해줘', '근무수당', ''),
    ('야간수당 확인 한번 부탁해', '야간수당', ''),
    ('야간수당 확인 가능해?', '야간수당', ''),
    ('지난달 야간수당 좀 봐줄 수 있어?', '야간수당', '지난달 '),
    ('야근비 확인 좀 해줘', '근무수당', ''),
])
def test_short_allowance_question_asks_what_to_do(clients, question, subject, prefix):
    owner = clients()
    reply = ask(owner, question)
    assert reply['action'] == 'clarification'
    assert reply['choices'] == [
        f'{prefix}내 {subject} 지급내역 조회해줘',
        f'{prefix}{subject} 계산해줘',
        f'{subject} 지급 기준을 알려줘',
    ]
    assert 'result' not in reply
    lookup = ask(owner, reply['choices'][0])
    assert lookup['tool'] == 'work:allowance_payments' and lookup['result']['access_scope'] == 'SELF'
    assert ask(owner, reply['choices'][2])['action'] == 'rag'


@pytest.mark.parametrize('question, lookup', [
    ('급여 좀 봐줘', '내 급여 기준 조회해줘'),
    ('제 지난달 월급 확인 좀 해주세요', '지난달 내 급여 기준 조회해줘'),
])
def test_vague_salary_does_not_select_a_record_or_policy(clients, question, lookup):
    reply = ask(clients(), question)
    assert reply['action'] == 'clarification'
    assert reply['choices'] == [lookup, '급여 지급 기준을 알려줘']
    assert 'result' not in reply


def test_mixed_request_asks_only_for_the_ambiguous_payroll_part(clients):
    reply = ask(clients(), '2026년 10월 야간수당 확인하고, 급여 지급일도 알려줘')
    assert reply['action'] == 'compound'
    allowance, payday = reply['steps']
    assert allowance['route']['action'] == 'clarification'
    assert allowance['route']['choices'][0] == '2026년 10월 내 야간수당 지급내역 조회해줘'
    assert payday['question'] == '급여 지급일도 알려줘' and payday['route']['action'] == 'rag'


def test_allowance_lookup_uses_named_month_kind_and_logged_in_owner(clients, monkeypatch):
    replace_record('paid_allowances', [
        dict(period='2026-10', through='2026-10-31', kind='야간', amount=5000),
        dict(period='2026-10', through='2026-10-30', kind='연장', amount=10000),
    ])
    monkeypatch.setattr(calculation_rules, 'load', lambda: pytest.fail('a DB read does not load calculation rules'))
    owner = clients()
    choices = ask(owner, '10월 야간수당 좀 봐줘')['choices']
    assert choices[0] == '2026년 10월 내 야간수당 지급내역 조회해줘'
    reply = ask(owner, choices[0])
    assert reply['tool'] == 'work:allowance_payments'
    result = reply['result']
    assert result['access_scope'] == 'SELF' and result['synthetic'] is True
    assert result['tables'][0]['rows'] == [['야간', '5,000원', '2026-10-31']]
    assert result['sources'][0]['title'] == '본인 시연 DB · 근무수당 지급내역'
    other = ask(clients('hr.b'), choices[0])['result']
    assert other['tables'][0]['rows'] == [['야간', '미확인', '미확인']]
    previous_year = ask(owner, '2025 년 10 월 내 야간수당 지급내역 조회해줘')['result']
    assert previous_year['tables'][0]['rows'] == [['야간', '미확인', '미확인']]
    assert previous_year['text'].startswith('2025-10 ')
    calculation = ask(owner, choices[1])
    assert calculation['action'] == 'calculation' and calculation['query']['period'] == '2026-10'


def test_allowance_comparison_uses_verified_sources_and_same_cutoff(clients):
    reply = ask(clients(), '2026년 11월 근무수당 지급내역 검증해줘')['result']
    assert reply['review_status'] == 'reference_compared'
    assert not reply['ktcs_applicable'] and not reply['human_approved']
    table = reply['tables'][-1]
    assert table['rows'] == [
        ['연장', '90,000원', '90,000원', '0원', '참고액과 일치'],
        ['야간', '15,000원', '15,000원', '0원', '참고액과 일치'],
        ['휴일', '135,000원', '135,000원', '0원', '참고액과 일치'],
    ]
    assert '2026-11-13' in reply['text']
    assert len(reply['snapshot_id']) == 64
    assert any(source['path'] and '/rule-sources/' in source['path'] for source in reply['sources'])


def test_missing_payment_kind_is_unknown_instead_of_zero(clients):
    replace_record('paid_allowances', [dict(period='2026-11', through='2026-11-13', kind='연장', amount=80000)])
    reply = ask(clients(), '수당 지급내역 검증해줘')['result']
    assert reply['tables'][-1]['rows'][0][3] == '-10,000원'
    assert reply['tables'][-1]['rows'][1][2:] == ['미확인', '미확인', '지급내역 미확인']


@pytest.mark.parametrize('records', [
    [dict(period='2026-11', through='2026-10-31', kind='연장', amount=1)],
    [dict(period='2026-11', through='2026-11-25', kind='연장', amount=1)],
    [dict(period='2026-11', through='2026-11-13', kind='미분류', amount=1)],
    [dict(period='2026-11', through='2026-11-13', kind='연장', amount=True)],
    [dict(period='2026-11', through='2026-11-13', kind='연장', amount=-1)],
    [dict(period='2026-11', through='2026-11-13', kind='연장', amount=1)] * 2,
    [dict(period='2026-11', through=cutoff, kind=kind, amount=1) for cutoff, kind in [('2026-11-12', '연장'), ('2026-11-13', '야간')]],
])
def test_invalid_payment_records_hold_without_partial_amounts(clients, records):
    replace_record('paid_allowances', records)
    reply = ask(clients(), '수당 지급내역 검증해줘')['result']
    assert reply['review_status'] == 'needs_confirmation'
    assert all(table['title'] != '수당 대조표' for table in reply['tables'])


@pytest.mark.parametrize('username, label', [('hr.b', '2026-11-13 야간근무시간'), ('hr.c', '월 통상임금')])
def test_missing_inputs_are_named_without_guessing(clients, username, label):
    replace_record('paid_allowances', [dict(period='2026-11', through='2026-11-13', kind='연장', amount=10000)], username)
    reply = ask(clients(username), '수당 지급내역 검증해줘')['result']
    assert reply['review_status'] == 'needs_confirmation'
    assert label in json.dumps(reply, ensure_ascii=False)
    assert all(table['title'] != '수당 대조표' for table in reply['tables'])


def test_rules_unavailable_and_corrected_attendance_hold(clients, monkeypatch):
    browser = clients()
    def unavailable():
        raise calculation_rules.RulesUnavailable('원문 검증 보류')
    monkeypatch.setattr(calculation_rules, 'load', unavailable)
    assert '원문 검증 보류' in ask(browser, '수당 지급내역 검증해줘')['result']['text']
    replace_record('attendance_corrections', {'2026-11-13': {'minutes': 480}})
    assert '정정' in ask(browser, '수당 지급내역 검증해줘')['result']['text']


def test_year_specific_registered_tax_status_is_preserved(clients):
    replace_record('tax_submissions', {'2024': [['교육비 증빙', '미제출', '영수증 확인']]})
    reply = ask(clients(), '2024년 연말정산 서류 점검해줘')['result']
    assert reply['tables'][0]['rows'] == [['교육비 증빙', '미제출', '영수증 확인']]
    assert reply['attachment'] == 'tax'
    assert next(field['value'] for field in reply['draft']['fields'] if field['key'] == 'year') == '2024'


def test_tax_upload_reports_missing_without_marking_received_or_calling_model(clients, monkeypatch):
    owner = clients()
    # The document processor does not use the report/LLM analysis path.
    monkeypatch.setattr(hr_work_media, 'report_reply', lambda *a, **k: pytest.fail('unexpected model/report call'))
    before = ask(owner, '2025년 연말정산 서류 점검해줘')['result']['tables']
    response = upload(owner, TAX + '성명: 시연 이름\n주민등록번호: 900101-1234567\n')
    reply = response.raise_for_status().json()
    rows = {row[0]: row[1] for row in reply['tables'][-1]['rows']}
    assert rows['기부금 영수증'] == '미제출 표기' and rows['의료비 증빙'] == '제출 표기 확인'
    assert reply['review_status'] == 'needs_confirmation'
    assert '900101-1234567' not in response.text and '시연 이름' not in response.text
    assert before == ask(owner, '2025년 연말정산 서류 점검해줘')['result']['tables']
    draft = reply['draft']
    preview = owner.post(WORK+'/preview', json={**{key: draft[key] for key in ('id', 'template', 'revision', 'binding')},
        'values': {field['key']: field['value'] for field in draft['fields']}}).raise_for_status().json()
    assert not preview['submittable']
    path = WORK+'/items/'+draft['id']+'/download'
    assert owner.get(path).status_code == 200
    assert clients('hr.b').get(path).status_code == 404


@pytest.mark.parametrize('text, state, draft', [
    (TAX.replace('기부금 영수증: 미제출', '기부금 영수증: 제출'), 'ready_for_reviewer', True),
    (TAX.replace('귀속연도: 2025\n', ''), 'needs_confirmation', False),
    (TAX + '귀속연도: 2024\n', 'needs_confirmation', False),
    (TAX.replace('2025', '2027'), 'needs_confirmation', False),
    (TAX.replace('신청 항목: 의료비, 기부금\n', ''), 'needs_confirmation', True),
    (TAX + '의료비 증빙: 미제출\n', 'needs_confirmation', True),
    (TAX.replace('의료비 증빙: 제출', '의료비 증빙: 해당 없음'), 'needs_confirmation', True),
    ('귀속연도: 2025\n기부금 영수증이 있어요.', 'needs_confirmation', True),
])
def test_tax_labels_years_and_conflicts(clients, text, state, draft):
    reply = upload(clients(), text).raise_for_status().json()
    assert reply['review_status'] == state
    assert bool(reply['draft']) == draft
    assert '공제 가능 여부' in reply['text']


def test_unreadable_tax_document_holds_whole_checklist(clients, monkeypatch):
    monkeypatch.setattr(hr_work_media, 'extract', lambda *a: dict(text=TAX, sha256='a'*64,
        extraction_complete=False, unreadable_pages=[2]))
    reply = upload(clients()).raise_for_status().json()
    assert reply['review_status'] == 'needs_confirmation' and reply['draft'] is None
    assert '읽지 못한 페이지' in json.dumps(reply, ensure_ascii=False)


def test_contract_comparison_preserves_original_sources_and_scope(clients):
    response = upload(clients(), '근로시간: 1일 10시간, 주 40시간\n연장수당: 1.0배\n성명: 시연 직원',
                      purpose='contract', scope='unknown')
    reply = response.raise_for_status().json()
    assert reply['review_status'] == 'needs_confirmation'
    assert any(row[-1].startswith('차이 확인') for table in reply['tables'] for row in table['rows'])
    assert len(reply['sources']) >= 2 and all(row['path'] for row in reply['sources'])
    assert not reply['human_approved'] and not reply['ktcs_applicable']
    assert '시연 직원' not in reply.get('excerpt', '')


def test_allowance_form_keeps_owner_binding_and_explicit_confirmation(clients):
    owner, other = clients(), clients('hr.b')
    proof = upload(owner, '근무일: 2026-11-13\n야간: 120분', purpose='allowance').raise_for_status().json()
    draft = proof['draft']
    values = {field['key']: field['value'] for field in draft['fields']}
    values['reason'] = 'D01-06 시연 확인'
    payload = {**{key: draft[key] for key in ('id', 'template', 'revision', 'binding')}, 'values': values}
    assert other.post(WORK+'/preview', json=payload).status_code == 403
    preview = owner.post(WORK+'/preview', json=payload).raise_for_status().json()
    assert preview['submittable']
    path = WORK+'/items/'+draft['id']+'/submit'
    revision = preview['item']['revision']
    assert owner.post(path, json={'revision': revision, 'confirmed': False}).status_code == 422
    assert owner.post(path, json={'revision': revision, 'confirmed': True}).json()['status'] == 'submitted'


def test_guest_and_other_employee_cannot_access_payroll_tools(clients):
    anonymous, reference = clients('anonymous'), clients('reference')
    question = '수당 지급내역 검증해줘'
    assert anonymous.post(ROUTE, json={'question': question}).status_code == 401
    assert upload(anonymous).status_code == 401
    assert ask(reference, question)['action'] == 'clarification'
    assert upload(reference).status_code == 403
    assert clients().post(ROUTE, json={'question': 'hr.b 수당 지급내역 검증해줘'}).status_code == 403


def test_compound_payroll_and_regulation_keeps_both_paths(clients):
    route = ask(clients(), '이번 달 급여명세서 보여줘 그리고 야간수당 지급 기준을 알려줘')
    assert route['action'] == 'compound'
    assert [step['route']['action'] for step in route['steps']] == ['employee_work', 'rag']
