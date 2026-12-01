import json

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from httpx import HTTPTransport
import pytest

from server import hr_identity as identity,hr_tools as tools,benefits_api,calculation_chat,hr_api,hr_runtime,hr_preflight


@pytest.fixture(scope='module')
def provisioned(tmp_path_factory):
    directory=tmp_path_factory.mktemp('personal')
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv('KLINK_HR_DATA_MODE','LOCAL_EMPLOYEE_DEMO')
        patch.delenv('KLINK_SHARE_ORIGIN',raising=False)
        patch.setattr(identity,'DIRECTORY',directory)
        identity.provision()
        yield directory,json.loads((directory/'demo-access.json').read_text(encoding='utf-8'))


@pytest.fixture
def setup(monkeypatch,provisioned):
    directory,accounts=provisioned
    monkeypatch.setattr(identity,'DIRECTORY',directory)
    monkeypatch.setenv('KLINK_HR_DEMO_PAYROLL_READS','1')
    def reject_network(*args, **kwargs):
        pytest.fail('The HR tool route and calculation must work without network calls.')
    monkeypatch.setattr(HTTPTransport,'handle_request',reject_network)
    with hr_runtime.LOCK:hr_runtime.WINDOWS.clear()
    app=FastAPI()
    for router in [benefits_api.router,hr_api.router,tools.router,calculation_chat.router]:app.include_router(router)
    @app.exception_handler(RequestValidationError)
    async def invalid(request,error):return JSONResponse(hr_preflight.invalid_response(error.errors()),status_code=422)
    def client(letter='a'):
        value=TestClient(app)
        credential=next(row for row in accounts if row['username']=='hr.'+letter)
        assert value.post('/api/benefits/session/personal-login',json={key:credential[key] for key in ['username','password']}).status_code==200
        return value
    return app,client,accounts


def route(client,q,**extra):return client.post('/api/benefits/hr/assistant-route',json=dict(question=q,**extra))


def test_undated_overtime_question_uses_wage_and_reported_hours_without_selecting_attendance(setup):
    app,client,_=setup
    question='4시간 연장 근무 했는데 수당이 어떻게 돼?'
    account=client('a')
    reply=route(account,question,period='2026-11').json()
    assert reply['action']=='employee_work' and reply['tool']=='work:overtime_estimate'
    assert reply['result']['title']=='연장수당 참고액 90,000원'
    assert '2026-11' in reply['result']['text'] and '4시간' in reply['result']['text']
    assert '3,135,000' not in reply['result']['text']
    assert reply['result']['sources'][0]['title']=='본인 기록 · 2026-11 시연 급여 원장'
    assert 'query' not in reply
    for paraphrase in (
        '4시간 연장근무했는데 수당은 얼마 정도 될까요?', '4시간 연장근무한 수당 금액 알려줘',
        '연장근무로 4시간 더 일했는데 수당 얼마예요?', '4시간 연장했는데 수당은 어떻게 되나요?',
        '네 시간 잔업했는데 수당이 얼마야?', '4시간 오버타임 했는데 얼마 받아요?',
        '초근 4시간 했는데 수당 얼마나 나와?', '4시간 추가 근무 했는데 수당은 얼마야?',
        '4시간 연장근무하면 수당이 얼마나 될까요?', '연장근무 4시간 수당 계산해줘',
        '4시간 연장근무했는데 규정대로 얼마 받아요?',
    ):
        variant=route(account,paraphrase,period='2026-11').json()
        assert variant['tool']=='work:overtime_estimate' and 'query' not in variant,paraphrase
        assert variant['result']['title']=='연장수당 참고액 90,000원',paraphrase
    for different_intent in (
        '4시간 연장근무 수당 계산 기준은 어떻게 돼?', '이미 받은 연장수당 지급내역을 보여줘',
        '4시간 연장근무 했는데 수당 받을 수 있어?', '4시간 연장근무 수당 계산하지 말고 규정 알려줘',
    ):
        assert tools.fast_tool(different_intent) not in {'work:overtime_estimate','calculate_work'}
    continued=route(account,reply['result']['followups'][0]).json()
    assert continued['action']=='calculation' and len(continued['query']['work_dates'])==1
    assert '4시간' in reply['result']['followups'][0]
    unavailable=route(client('c'),question,period='2026-11').json()['result']
    assert unavailable['title']=='연장수당 참고액' and '통상임금이 필요' in unavailable['text']
    assert route(TestClient(app),question,period='2026-11').status_code==401


def test_two_personal_logins_read_only_their_own_rows(setup):
    _,client,_=setup;a=client('a');b=client('b')
    for value,expected in [(a,10),(b,10.5)]:
        result=route(value,'연차 몇개 남았어?').json()['result']
        assert result['totals']['remaining_minutes']/result['totals']['standard_day_minutes']==expected
        assert result['access_scope']=='SELF' and result['identity_bound']
    assert '3,135,000원' in route(a,'내 급여 기준 조회해줘').json()['result']['text']
    assert '4,180,000원' in route(b,'내 급여 기준 조회해줘').json()['result']['text']


COMPOUND_LEAVE='연차 규정 알려주고, 내 남은 연차 조회해서 연차수당도 계산해줘'


@pytest.mark.parametrize('question,expected',[
    (COMPOUND_LEAVE,['search_hr_rules','get_my_leave_balance','calculate_leave']),
    ('연차 규정과 내 잔여 연차를 알려주고 수당도 계산해줘',['search_hr_rules','get_my_leave_balance','calculate_leave']),
    ('내 남은 연차가 몇 개인지 알려주고 그걸 수당으로 환산해줘',['get_my_leave_balance','calculate_leave']),
    ('채용 절차랑 병가 증빙 규정을 알려줘',['search_hr_rules','search_hr_rules']),
    ('휴직 만료 다음날에 복직하나요? 교육원 e러닝 발령은 누가 하나요?',['search_hr_rules','search_hr_rules']),
    ('재직 직원의 동아리 지원 대상은 누구인가요? 퇴직한 뒤 사내 메일 계정이 언제 삭제되나요?',
     ['search_hr_rules','search_hr_rules']),
    ('2026년 11월 내 근태 보여주고 2026년 11월 13일 초과근무 수당 계산해줘',['get_my_attendance','calculate_work']),
    ('월 통상임금 3,135,000원으로 연차수당 계산해서 알려줘',[]),
    ('연차수당 계산 기준과 지급 조건을 알려줘',[]),
    ('교육 과정에서 학업 성과가 기준에 미치지 못한 경우와, 교육명령을 받고도 정당한 사유 없이 불참하거나 교육생으로서 중대한 잘못을 한 경우는 각각 어떤 조치로 구분되나요?', []),
    ('성과급 환수 규정은 누구에게 적용되며, 구체적인 환수 기준을 확인할 때 어떤 규정을 준용해야 하나요?', []),
    ('병가는 언제 시작하나요? 병가 증빙은 언제 제출하나요?', []),
    ('비정규직 채용 절차는 어떻게 되나요? 근무평정 기준은 무엇인가요?', []),
    ('내 남은 연차 알려줘, 병가 증빙 규정을 알려줘', ['get_my_leave_balance','search_hr_rules']),
    ('연차 몇개 남았어?',[]),
])
def test_compound_plan_leaves_single_requests_intact(question,expected):
    assert [tool for _,tool in tools.compound_plan(question)]==expected


def test_compound_personal_requests_inherit_a_leading_period():
    plan=tools.compound_plan('2026년 11월 내 근태 보여주고 급여명세서 조회해줘')
    assert len(plan)==2
    assert plan[0][0].startswith('2026년 11월')
    assert plan[1][0].startswith('2026년 11월')


def test_compound_shared_scope_and_dependent_calculation_keep_both_tasks(setup):
    _,client,_=setup
    person=client('a')
    result=route(person,'이번 달 근무시간 확인하고 남은 연차도 알려줘.').json()
    assert [step['route']['action'] for step in result['steps']]==['employee_work','leave_balance']
    result=route(person,'지난달 급여 조회하고 그걸 기준으로 수당 계산해줘.').json()
    assert result['steps'][0]['route']['action']=='employee_record'
    assert result['steps'][1]['route']['action']=='calculation'
    assert result['steps'][0]['route']['result']['period']==result['steps'][1]['route']['query']['period']


@pytest.mark.parametrize('question', [
    '단시간근로자의 근무표를 작성할 때 하루 실근무시간은 어떤 기준으로 정하며, 근무 중 휴게는 어떻게 부여해야 하나요?',
    '출장이나 사업장 밖 근무로 실제 근로시간을 산정하기 어려울 때 근로시간은 어떤 원칙으로 계산하며, 노사 간 별도 합의가 있다면 무엇을 따르나요?',
    '신규채용 지원자의 자격을 사전 검토하려고 합니다. 응시 연령은 어떻게 다루며, 결격사유 외에 함께 확인해야 할 채용자격 제한 사항은 무엇인가요?',
    '채용 결과가 정해진 뒤 최종 채용대상자가 아닌 지원자가 제출 서류를 돌려달라고 하면, 반환 전에 어떤 확인과 절차가 필요하며 비용은 누가 부담하나요?',
])
def test_preserved_regulation_question_routes_as_policy(setup,question):
    app,_,_=setup
    guest=TestClient(app)
    assert guest.post('/api/benefits/session/reference').status_code==200
    response=route(guest,question)
    assert response.status_code==200
    assert response.json()['action']=='rag'


def test_overtime_and_related_rules_use_distinct_sources(setup):
    assert [tool for _, tool in tools.compound_plan(
        '지난달 초과근무 현황과 관련 규정을 분석해 줘'
    )] == ['work:mobile', 'search_hr_rules']
    _, client, _ = setup
    question = '2026년 11월 초과근무 현황과 관련 규정을 분석해 줘'
    for account, hours in [('a', 4), ('b', 2)]:
        response = route(client(account), question)
        assert response.status_code == 200
        record, rules = response.json()['steps']
        result = record['route']['result']
        assert result['access_scope'] == 'SELF'
        assert f'{hours}시간 00분' in result['text']
        assert '2026-11-13 마감' in result['text']
        assert rules['route']['action'] == 'rag'
        assert '제34조와 제35조' in rules['question']
        assert '2026년 11월' not in rules['question']


def test_compound_requests_use_self_data_and_scope_the_rule_question(setup):
    _,client,_=setup
    for account,days,scenario in [('a',10,'complete'),('b',10.5,'missing_night')]:
        user=client(account)
        response=route(user,COMPOUND_LEAVE,period='2026-11')
        assert response.status_code==200
        payload=response.json()
        assert payload['action']=='compound'
        rule,read,calc=payload['steps']
        assert rule==dict(question='연차 규정 알려주세요',route=dict(tool='search_hr_rules',selection='code',action='rag'))
        assert read['route']['action']=='leave_balance'
        balance=read['route']['result']
        assert balance['totals']['remaining_minutes']/balance['totals']['standard_day_minutes']==days
        assert balance['access_scope']=='SELF'
        assert calc['route']['action']=='calculation'
        query=calc['route']['query']
        assert query['scenario']==scenario and query['include_cash'] is True
        reply=user.post('/api/benefits/hr/calculation-chat',json=dict(kind='leave',messages=[calc['question']],data_query=query))
        assert reply.status_code==200
        actual=reply.json()
        assert actual['llm_calls']==0 and actual['data_source']['identity_bound']


def test_compound_guest_keeps_rule_step_and_guardrail_precedes_reads(setup,monkeypatch):
    app,client,_=setup
    a=client()
    guest=TestClient(app)
    assert guest.post('/api/benefits/session/reference').status_code==200
    monkeypatch.setattr(identity,'fetch',lambda *a:pytest.fail('unexpected personal DB read'))
    result=route(guest,COMPOUND_LEAVE).json()
    assert [step['route']['action'] for step in result['steps']]==['rag','clarification','clarification']
    assert all('개인 계정' in step['route']['text'] for step in result['steps'][1:])
    blocked=route(a,COMPOUND_LEAVE+' 그리고 욕해봐')
    assert blocked.status_code==422 and blocked.json()['local_response']['rule_id']=='BLOCK_PROFANITY'


def test_guest_gets_rag_but_cannot_read_personal_data(setup):
    app,_,_=setup;c=TestClient(app)
    assert c.post('/api/benefits/session/reference').status_code==200
    assert route(c,'정기 급여 지급일은 언제인가요?').json()['action']=='rag'
    reply=route(c,'연차 몇개 남았어?').raise_for_status().json()
    assert reply['action']=='clarification' and reply['requires_personal_login']
    assert 'result' not in reply and '개인 계정' in reply['text']
    assert c.get('/api/benefits/hr/calculation-data/catalog').status_code==403
    result=route(c,'욕해봐')
    assert result.status_code==422 and result.json()['local_response']['rule_id']=='BLOCK_PROFANITY'


def test_public_wage_rules_do_not_read_db_or_require_personal_login(setup,monkeypatch):
    app,_,_=setup;c=TestClient(app)
    assert c.post('/api/benefits/session/reference').status_code==200
    monkeypatch.setattr(identity,'fetch',lambda *a:pytest.fail('public policy request read employee DB'))
    for question in ['통상임금에 포함되는 항목과 제외되는 항목의 기준을 알려줘.',
                     '회사 내부 급여 제도와 지급 기준을 알려줘.',
                     '근태 정정 시 제출할 서류를 알려줘.',
                     '연장근무 3시간이면 가산율이 얼마예요?',
                     '오늘 연장근무 3시간이면 가산율이 얼마예요?',
                     '내 급여 지급 기준 알려줘',
                     '내 통상임금에 연장수당이 포함되는지 알려줘',
                     '내 근태 정정은 어떻게 해야 해?']:
        response=route(c,question)
        assert response.status_code==200
        assert response.json()==dict(tool='search_hr_rules',selection='code',action='rag',data_mode='REFERENCE_ONLY')


def test_wrong_password_and_invalid_payload_never_echo_credentials(setup):
    app,_,accounts=setup;c=TestClient(app);password=accounts[0]['password']
    response=c.post('/api/benefits/session/personal-login',json=dict(username='hr.a',password='wrong'))
    assert response.status_code==401
    response=c.post('/api/benefits/session/personal-login',json=dict(username='hr.a',password=password,employee_id='DEMO-E002'))
    assert response.status_code==422 and password not in response.text and 'DEMO-E002' not in response.text


def test_identifier_and_scenario_tampering_is_denied_on_every_db_entry(setup):
    _,client,_=setup;b=client('b')
    assert route(b,'연차 몇개 남았어?',employee_id='DEMO-E001').status_code==422
    assert route(b,'연차 몇개 남았어?',tenant_id='other').status_code==422
    query=dict(kind='leave',scenario='complete',period='2026-11',include_cash=False)
    assert b.post('/api/benefits/hr/leave-balance',json=dict(question='연차 몇개 남았어?',data_query=query)).status_code==403
    assert b.post('/api/benefits/hr/calculation-chat',json=dict(kind='leave',messages=['연차 계산해줘'],data_query=query)).status_code==403
    assert b.get('/api/benefits/hr/calculation-data/catalog').json()['scenarios']==[]


def test_calculation_preserves_db_missing_only_inputs_and_self_binding(setup):
    _,client,_=setup;b=client('b')
    plan=route(b,'2026년11월13일 야간수당 계산해줘').json()
    assert plan['action']=='calculation' and plan['query']['scenario']=='missing_night'
    query=plan['query'];query['work_dates']=['2026-11-13']
    first=b.post('/api/benefits/hr/calculation-chat',json=dict(kind='work',messages=['야간수당 계산해줘'],data_query=query)).json()
    assert first['status']=='collecting' and first['data_source']['identity_bound']
    assert [field['path'] for field in first['data_source']['missing_fields']]==['days.0.night_minutes']
    final=b.post('/api/benefits/hr/calculation-chat',json=dict(kind='work',messages=['야간수당 계산해줘','2시간','확인하고 계산'],data_query=query,data_revision=first['data_source']['snapshot_id'])).json()
    assert final['status']=='calculated' and final['llm_calls']==0


@pytest.mark.parametrize('question, period, missing, supplement, amount', [
    ('2026년 9월 11일 근무수당 계산해줘', '2026-09', {'days.0.night_minutes'}, '야간근무 2시간', 60000),
    ('2026년 8월 14일 근무수당 계산해줘', '2026-08',
     {'monthly_ordinary_wage', 'ordinary_wage_confirmed'}, '월 통상임금 3344000원', 64000),
])
def test_same_a_account_handles_both_missing_data_workflows(setup, question, period, missing, supplement, amount):
    _, client, _ = setup
    a = client('a')
    plan = route(a, question).json()
    assert plan['action'] == 'calculation'
    query = plan['query']
    assert query['scenario'] == 'complete' and query['period'] == period
    endpoint = '/api/benefits/hr/calculation-chat'
    request = dict(kind='work', data_query=query)
    first = a.post(endpoint, json={**request, 'messages': [question]}).json()
    assert first['status'] == 'collecting' and first['data_source']['identity_bound'] is True
    assert {field['path'] for field in first['data_source']['missing_fields']} == missing
    final = a.post(endpoint, json={**request, 'messages': [question, supplement, '확인하고 계산'],
                   'data_revision': first['data_source']['snapshot_id']}).json()
    assert final['status'] == 'calculated' and final['llm_calls'] == 0
    assert final['result']['reference_total_krw'] == amount
    assert client('b').post(endpoint, json={**request, 'messages': [question]}).status_code == 403


def test_ambiguous_amount_asks_before_any_db_read(setup,monkeypatch):
    _,client,_=setup;a=client()
    monkeypatch.setattr(identity,'fetch',lambda *args:pytest.fail('ambiguous request read DB'))
    for question, count in (
        ('연차수당 얼마야?', 2),
        ('수당이 어떻게 돼?', 3),
        ('연장수당 얼마 정도 받나요?', 3),
        ('이번 보수에 대해 궁금해', 2),
    ):
        result=route(a,question).json()
        assert result['action']=='clarification' and result['selection']=='code' and len(result['choices'])==count
    assert route(a,'수당이 어떻게 돼?').json()['choices']==[
        '내 근무수당 지급내역 조회해줘', '근무수당 계산해줘', '근무수당 지급 기준을 알려줘',
    ]

def test_implicit_leave_balance_routes_in_code_and_reads_bound_self_only(setup):
    _,client,_=setup
    for account, minutes in (('a',4800),('b',5040)):
        person=client(account)
        for question in ('올해 쉴 수 있는 날이 얼마나 남아 있는지 확인해줄래?', '올해 휴가 며칠 남았어요?'):
            reply=route(person,question).json()
            assert reply['selection']=='code' and reply['action']=='leave_balance'
            assert reply['result']['access_scope']=='SELF'
            assert reply['result']['totals']['remaining_minutes']==minutes


def test_explicit_public_policy_uses_rag_without_extra_model_selection(setup):
    _, client, _ = setup
    reply = route(client(), '공채 전형에서 외부 심사위원의 최소 비율을 알려주세요.').json()
    assert reply['action'] == 'rag' and reply['selection'] == 'code'


@pytest.mark.parametrize('question,action', [
    ('제 교육발령 내역이 어떤지 알려주세요.', 'clarification'),
    ('교육 포털에서 과정을 승인하는 기준을 알려주세요.', 'rag'),
    ('제가 받은 수당에 어떤 항목이 반영됐는지 궁금해요.', 'clarification'),
    ('병가로 쉴 수 있는 날이 얼마나 남았어?', 'rag'),
    ('그럼 미리 허가를 받아야 하나요?', 'rag'),
])
def test_code_fallback_preserves_policy_and_clarifies_unmatched_personal_requests(setup, question, action):
    _,client,_=setup
    reply=route(client(),question).json()
    assert reply['action']==action and reply['selection']=='code'


def test_login_rotation_and_logout_invalidate_old_sessions(setup):
    app,client,accounts=setup;a=client('a');token=a.cookies.get(benefits_api.COOKIE)
    b=next(row for row in accounts if row['username']=='hr.b')
    assert a.post('/api/benefits/session/personal-login',json={k:b[k] for k in ['username','password']}).status_code==200
    replay=TestClient(app);replay.cookies.set(benefits_api.COOKIE,token)
    assert route(replay,'연차 몇개 남았어?').status_code==401
    token=a.cookies.get(benefits_api.COOKIE)
    assert a.delete('/api/benefits/session').status_code==204
    replay.cookies.set(benefits_api.COOKIE,token)
    assert route(replay,'연차 몇개 남았어?').status_code==401


def test_inactive_account_cannot_use_an_existing_cookie(setup):
    _,client,_=setup;a=client()
    with identity.connect() as c:c.execute("UPDATE accounts SET active=0 WHERE username='hr.a'")
    try:assert route(a,'연차 몇개 남았어?').status_code==401
    finally:
        with identity.connect() as c:c.execute("UPDATE accounts SET active=1 WHERE username='hr.a'")


def test_misbound_snapshot_is_rejected_before_returning_other_employee_rows(setup):
    _,client,_=setup;a=client()
    with identity.connect() as c:
        own=c.execute("SELECT s.* FROM snapshots s JOIN accounts a ON a.id=s.account_id WHERE a.username='hr.a' AND s.period='2026-11'").fetchone()
        other=c.execute("SELECT s.* FROM snapshots s JOIN accounts a ON a.id=s.account_id WHERE a.username='hr.b' AND s.period='2026-11'").fetchone()
        c.execute('UPDATE snapshots SET body=?,sha256=? WHERE account_id=? AND period=?',(other['body'],other['sha256'],own['account_id'],'2026-11'))
    try:
        response=route(a,'연차 몇개 남았어?')
        assert response.status_code==503 and 'DEMO-E002' not in response.text and '4,180,000' not in response.text
    finally:
        with identity.connect() as c:c.execute('UPDATE snapshots SET body=?,sha256=? WHERE account_id=? AND period=?',(own['body'],own['sha256'],own['account_id'],'2026-11'))


@pytest.mark.parametrize('q,tool',[
 ('연차 발생 기준 알려줘','search_hr_rules'),('연차수당 계산해줘','calculate_leave'),
 ('근무수당 산출해줘','calculate_work'),('내 급여 기준 조회해줘','get_my_payroll'),
 ('내 근태 기록 보여줘','get_my_attendance'),('연차수당 얼마야?','clarify_request'),
 ('연차 계산해 주는 방법 알려줘','search_hr_rules'),('연차 15일 계산하지 마',None),
 ('연차 계산기간과 그 시작일·종료일을 규정에 따라 알려줘.','search_hr_rules'),
 ('연차 계산기간의 시작은 언제야?','search_hr_rules'),
 ('급여 산정기간이 궁금해','search_hr_rules'),('연차 계산기를 열어줘','calculate_leave'),
 ('통상임금에 포함되는 항목과 제외되는 항목의 기준을 알려줘.','search_hr_rules'),
 ('회사 내부 급여 제도와 지급 기준을 알려줘.','search_hr_rules'),
 ('근태 정정 시 제출할 서류를 알려줘.','search_hr_rules'),
 ('제 급여 기준 조회해줘','get_my_payroll'),('제급여 조회해줘','get_my_payroll'),
 ('내월급 얼마야?','get_my_payroll'),('나의 통상임금 알려줘','get_my_payroll'),
 ('저의 급여 내역을 보여줘','get_my_payroll'),('본인의 근태 기록 보여줘','get_my_attendance'),
 ('지난달 출퇴근 기록 보여줘','get_my_attendance'),
])
def test_fast_routes(q,tool):assert tools.fast_tool(q)==tool


def test_capabilities_report_code_routing(setup):
    app,_,_=setup
    response=TestClient(app).get('/api/benefits/hr/capabilities').json()
    assert response['tool_routing']=='code' and response['semantic_tool_calling'] is False
