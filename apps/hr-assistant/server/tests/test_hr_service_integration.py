"""Regulation memory and exact arithmetic coexist without sharing inputs."""
from copy import deepcopy

from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import hr_api, hr_conversation, hr_runtime, calculation_chat, leave_api, work_allowance_api
from operations import service
from server.benefit_rules import BenefitProfile


def test_calculation_between_regulation_turns_cannot_enter_question_memory(monkeypatch,tmp_path):
    # FAQ observation must not update the checkout's shared development cache.
    monkeypatch.setenv('KLINK_DATA_DIR',str(tmp_path))
    monkeypatch.setenv('KLINK_HR_LIVE_561','1')
    monkeypatch.setenv('KLINK_HR_INTEGRATED','1')
    monkeypatch.setenv('KLINK_HR_DEMO_PAYROLL_READS','1')
    monkeypatch.setattr(hr_conversation,'STORE',hr_conversation.ConversationStore())
    monkeypatch.setattr(hr_runtime,'limit',lambda *a: None)
    selected=dict(mode='demo',profile=BenefitProfile())
    calls=[]
    def generate(question, *, conversation_context=None):
        calls.append((question,deepcopy(conversation_context)))
        return dict(company='KEPCO',human_approved=False,ktcs_applicable=False,employee_data_sent=False,
            status='needs_review',paragraphs=[],sources=[],provider_calls=[],
            validation='QUESTION_CLARIFICATION_REQUIRED',missing_information=['검증용 응답'])
    monkeypatch.setattr(hr_api.hr_answer,'generate',generate)
    app=FastAPI()
    for router in [hr_api.router,calculation_chat.router,leave_api.router,work_allowance_api.router]:
        app.include_router(router)
    app.dependency_overrides[hr_api.current]=lambda: selected
    with TestClient(app) as client:
        first=client.post('/api/benefits/hr/answer',json=dict(question='병가의 증빙 기준은?')).json()
        cid=first['conversation_id']
        salary='월 통상임금 313만5천원, 주 시작은 월요일, 2026-11-13 평일 총10시간 연장2시간 야간2시간 계산해줘'
        calc=client.post('/api/benefits/hr/calculation-chat',json=dict(kind='work',messages=[salary,'확인하고 계산']))
        assert calc.status_code==200
        assert calc.json()['result']['reference_total_krw']==60000 and calc.json()['llm_calls']==0
        second=client.post('/api/benefits/hr/answer',json=dict(question='그럼 같은 사유면요?',conversation_id=cid)).json()
        assert second['conversation_id']==cid and second['conversation_memory']['stored_turns']==2
        assert calls[1][1]['history']==[dict(question='병가의 증빙 기준은?')]
        assert len(calls)==2 and '313' not in str(calls)
        owner=hr_api.conversation_owner(selected)
        assert hr_conversation.STORE.context(owner,cid)[1]['history']==[
            dict(question='병가의 증빙 기준은?'),dict(question='그럼 같은 사유면요?')]
        caps=client.get('/api/benefits/hr/capabilities').json()
        assert caps['quality_version']=='hr-integrated-20261116'
        assert caps['conversation_memory']['enabled'] and caps['payroll_demo_reads']
        for path in ['/api/calculators/leave/rules','/api/calculators/work-allowance/rules']:
            rules=client.get(path).json()
            assert rules['source_mode']=='VERIFIED_CHUNKS' and rules['status']=='VERIFIED'
        assert client.delete('/api/benefits/hr/conversations/'+cid).status_code==204
        assert client.post('/api/benefits/hr/answer',json=dict(question='그럼 같은 사유면요?',conversation_id=cid)).status_code==404


def test_legacy_calculator_routes_and_owner_checks_are_kept():
    from server.app import app
    methods={(route.path,method) for route in app.routes for method in getattr(route,'methods',[])}
    required={('/api/benefits/hr/calculation-chat','POST'),('/api/benefits/hr/answer','POST'),
        ('/api/benefits/hr/conversations/{conversation_id}','DELETE'),
        ('/api/benefits/hr/calculation-data/catalog','GET'),
        ('/api/calculators/leave','POST'),('/api/calculators/work-allowance','POST'),
        ('/api/calculators/rule-sources/{source_id}','GET'),
        ('/api/calculators/rule-sources/{source_id}/original','GET')}
    assert required<=methods


def test_parallel_local_instances_have_distinct_operations_sessions(monkeypatch):
    monkeypatch.setenv('KLINK_HR_LIVE_561','1')
    monkeypatch.delenv('KLINK_SESSION_NAMESPACE',raising=False)
    previous=service.session_cookie()
    monkeypatch.setenv('KLINK_SESSION_NAMESPACE','integrated_8870')
    main=service.session_cookie()
    monkeypatch.setenv('KLINK_SESSION_NAMESPACE','integrated_8884')
    staging=service.session_cookie()
    assert len({previous,main,staging})==3
    assert service.session_cookie(True)!=staging
