from copy import deepcopy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from server import hr_answer_cache as cache, hr_api, hr_answer, hr_conversation, hr_runtime, hr_intent, hr_evidence
from server.benefit_rules import BenefitProfile
from operations import service


def forbidden(*args, **kwargs):
    pytest.fail('A cache hit must not use models, embeddings or the AI meter')


@pytest.fixture
def prepared(tmp_path, monkeypatch):
    monkeypatch.setenv('KLINK_HR_INTEGRATED','1')
    rows = [json.loads(line) for line in (Path(__file__).resolve().parents[3]/'outputs/klink_hr_ollama_20261111/data/active-sources.jsonl').open(encoding='utf-8')]
    allowed = {row['id']:row for row in rows}
    for row in allowed.values():row['source_mapping_verified']=True
    clock = [1800000000.0]
    store = cache.AnswerCache(tmp_path/'cache.sqlite3', clock=lambda:clock[0])
    monkeypatch.setattr(cache,'sources',lambda:allowed)
    monkeypatch.setattr(cache,'scope',lambda:'a'*64)
    monkeypatch.setattr(cache,'CACHE',store)
    return SimpleNamespace(store=store, allowed=allowed, clock=clock)


def fresh_answer(f):
    row = next(s for s in f.allowed.values() if s['id']=='HF-494011cc5429922fc8d467d27746')
    return dict(company='KEPCO',human_approved=False,ktcs_applicable=False,employee_data_sent=False,
        status='answered',paragraphs=[dict(text=row['text'],citations=[dict(source_id=row['id'],quote=row['text'])])],
        sources=[deepcopy(row)],missing_information=[],validation='CURATED_FAQ_ORIGINAL_ARTICLE_CODE_CHECKED',
        answer_method='CURATED_ORIGINAL_ARTICLE',provider_calls=[dict(phase='fixture')])


def test_curated_questions_are_source_backed_and_zero_model(prepared,monkeypatch):
    monkeypatch.setattr('openai.OpenAI',forbidden)
    monkeypatch.setattr(hr_intent,'understand',forbidden)
    monkeypatch.setattr(hr_evidence,'search',forbidden)
    listing = prepared.store.catalog()
    assert len(listing['items'])==4 and all(row['ready'] for row in listing['items'])
    for item in cache.FAQ:
        result=prepared.store.lookup(item['question'])
        assert result['answer_method']==cache.METHOD and result['provider_calls']==[]
        assert result['cache']['model_api_calls']==0 and result['cache']['source_rechecked'] is True
        for paragraph in result['paragraphs']:
            assert paragraph['citations']
            for citation in paragraph['citations']:
                assert citation['quote'] in prepared.allowed[citation['source_id']]['text']
        assert 'retrieval' not in result and 'understanding' not in result


def test_faq_answers_are_natural_prose_with_full_original_only_in_evidence(prepared):
    for item in cache.FAQ:
        result=prepared.store.lookup(item['question'])
        assert result['cache']['origin_method']=='CURATED_FAQ_NATURAL_LANGUAGE'
        originals=[row['text'] for row in result['sources']]
        assert all(paragraph['text'] not in originals for paragraph in result['paragraphs'])
        assert all(not paragraph['text'].startswith(('제','①','②','③','④','⑤','⑥')) for paragraph in result['paragraphs'])
    sick=prepared.store.lookup(cache.FAQ[1]['question'])
    text=' '.join(paragraph['text'] for paragraph in sick['paragraphs'])
    assert '연간 누계 7일째부터' in text and '연간 누계 6일까지' in text
    assert '의료법 제17조' in text and '진단서 또는 의료비 영수증' in text
    assert '같은 사유' in text and '처음 제출한 진단서' in text
    assert '연차에서 차감' in text and '급여가 감액될 수' in text
    assert '60일' not in text and '180일' not in text and '①' not in text
    assert '연 60일' in sick['sources'][0]['text'] and '⑥' in sick['sources'][0]['text']
    assert len(text)<len(sick['sources'][0]['text'])/2
    assert not sick['condition_review_required']


def test_changed_source_body_never_reuses_a_pinned_prose_seed(prepared):
    item=cache.FAQ[1];source=prepared.allowed['HF-e8a98aa6c73d32ca427c18551e4e']
    source['text']=source['text'].replace('6일까지','5일까지')
    source['sha256']=hashlib.sha256(source['text'].encode()).hexdigest()
    assert not prepared.store.seed(item['question'])
    assert prepared.store.lookup(item['question']) is None


@pytest.mark.parametrize('faq',cache.FAQ,ids=lambda item:item['id'])
def test_cached_faq_routing_uses_no_tool_selection_model(prepared,monkeypatch,faq):
    from server import hr_tools,hr_identity
    monkeypatch.setattr(hr_identity,'fetch',forbidden)
    monkeypatch.setattr(hr_runtime,'limit',lambda *a:None)
    app=FastAPI();app.include_router(hr_tools.router)
    app.dependency_overrides[hr_tools.current]=lambda:dict(mode='demo',profile=BenefitProfile())
    response=TestClient(app).post('/api/benefits/hr/assistant-route',json=dict(question=faq['question']))
    assert response.status_code==200 and response.json()==dict(action='rag',tool='search_hr_rules',selection='code')


def test_repeated_public_question_is_eligible_on_third_request_and_persists(prepared):
    f=prepared;q='정규직 직원의 정기 보수 지급 규정은 무엇인가요?'
    assert cache.descriptor(q)[1] is None
    assert f.store.lookup(q) is None
    assert f.store.observe(q)==1 and f.store.remember(q,fresh_answer(f))
    assert f.store.lookup(q) is None
    assert f.store.observe(q)==2
    hit=f.store.lookup(q)
    assert hit['cache']['match']=='normalized_exact' and hit['cache']['frequency']==3
    reopened=cache.AnswerCache(f.store.path,clock=lambda:f.clock[0])
    assert reopened.lookup(q)['paragraphs']==hit['paragraphs']
    with f.store.connect() as db:
        text=db.execute('SELECT body FROM answers WHERE key=?',(cache.descriptor(q)[0],)).fetchone()[0]
        assert q not in text and 'provider_calls' not in text and 'conversation_id' not in text


@pytest.mark.parametrize('question',[
    '내 연차는 며칠 남았어?', '직원 급여명세서 조회해줘', '이번 달 월급 입금일은?',
    '2026년 급여 지급일은?', '통상임금 300만원으로 수당 계산해줘', 'KTcs 급여 기준은?',
    'person@example.test', '안녕', '씨발', '대한민국의 수도는 어디야?',
])
def test_personal_time_sensitive_calculation_and_general_inputs_are_not_cached(prepared,question):
    assert prepared.store.lookup(question) is None
    assert prepared.store.observe(question)==0
    assert not prepared.store.remember(question,fresh_answer(prepared))


def test_different_conditions_and_followups_do_not_receive_generic_cached_faq(prepared):
    q=cache.FAQ[0]['question']
    assert prepared.store.lookup(q,dict(history=[dict(question='계약직 급여 기준은?')])) is None
    assert prepared.store.lookup(q,dict(history=[dict(question='병가 증빙은 언제 필요한가요?')])) is not None
    assert prepared.store.lookup('그날이 휴일이면요?',dict(history=[dict(question=q)])) is None
    assert prepared.store.lookup('정기 급여 지급일은 언제인가요? 임원 기준으로요') is None


@pytest.mark.parametrize('field,value',[('sha256','0'*64),('version','changed'),('review_only',True),('answer_eligible',False),('company','KTCS')])
def test_changed_source_identity_or_permission_invalidates_cache(prepared,field,value):
    q=cache.FAQ[0]['question'];assert prepared.store.lookup(q)
    source=prepared.allowed['HF-494011cc5429922fc8d467d27746'];source[field]=value
    assert prepared.store.lookup(q) is None


def test_expiry_scope_and_incomplete_responses_are_not_reused(prepared,monkeypatch):
    f=prepared;q='직원 정기 보수 지급 규정은 무엇인가요?';answer=fresh_answer(f)
    f.store.observe(q);f.store.observe(q);assert f.store.remember(q,answer)
    f.clock[0]+=cache.TTL+1;assert f.store.lookup(q) is None
    f.clock[0]-=cache.TTL+1;monkeypatch.setattr(cache,'scope',lambda:'b'*64)
    assert f.store.lookup(q) is None
    for change in [dict(status='needs_review'),dict(missing_information=['확인 필요']),dict(employee_data_sent=True),
                   dict(human_approved=True),dict(condition_review_required=['남은 조건']),dict(generated_text_withheld=True),
                   dict(answer_method='GENERAL_CONVERSATION'),dict(validation='unverified')]:
        assert not f.store.remember(q,answer|change)
    assert cache.checked_payload(q, [], f.allowed) is None
    assert cache.checked_payload(q, answer|dict(sources=None), f.allowed) is None


def test_unverified_prose_cannot_enter_public_cache_even_with_exact_citation(prepared):
    answer=fresh_answer(prepared)
    q='직원 정기 보수 지급 규정은 무엇인가요?'
    answer['paragraphs'][0]['text']='급여는 개인이 원하는 날짜에 받을 수 있습니다.'
    assert not prepared.store.remember(q,answer)
    answer['validation']='AUTOMATIC_SOURCE_COMPARISON_ID_QUOTE_NUMBER_CHECKS_NOT_HUMAN_APPROVAL'
    answer['answer_method']='VERIFIED_SOURCE_ANSWER'
    assert not prepared.store.remember(q,answer)


def test_cached_faq_reuses_only_the_pinned_natural_language_summary(prepared):
    question=cache.FAQ[0]['question']
    trusted=cache.hr_faq_prose.draft('payday',prepared.allowed['HF-494011cc5429922fc8d467d27746'])
    assert prepared.store.remember(question,trusted)
    trusted['paragraphs'][0]['text']='급여는 원하는 날짜에 받을 수 있습니다.'
    assert not prepared.store.remember(question,trusted)
    assert prepared.store.lookup(question)['paragraphs'][0]['text'].startswith('급여는 매월 25일')


@pytest.fixture
def cache_api(prepared,monkeypatch):
    monkeypatch.setenv('KLINK_HR_LIVE_561','1')
    monkeypatch.setattr(hr_runtime,'limit',lambda *a:None)
    monkeypatch.setattr(hr_conversation,'STORE',hr_conversation.ConversationStore())
    monkeypatch.setattr(hr_answer,'generate',forbidden)
    selected=[dict(mode='demo',profile=BenefitProfile())]
    app=FastAPI();app.include_router(hr_api.router)
    app.dependency_overrides[hr_api.current]=lambda:selected[0]
    with TestClient(app) as client:yield SimpleNamespace(client=client,selected=selected,cache=prepared)


def test_cache_api_preserves_question_memory_and_ownership_without_model(cache_api):
    f=cache_api;first=f.client.post('/api/benefits/hr/answer',json=dict(question=cache.FAQ[0]['question'])).json()
    assert first['answer_method']==cache.METHOD and first['conversation_memory']['stored_turns']==1
    cid=first['conversation_id']
    hit=f.client.post('/api/benefits/hr/answer-cache/lookup',json=dict(question=cache.FAQ[1]['question'],conversation_id=cid))
    assert hit.status_code==200 and hit.json()['hit'] is True
    assert hit.json()['answer']['conversation_memory']['stored_turns']==2
    hello=f.client.post('/api/benefits/hr/answer',json=dict(question='안녕',conversation_id=cid)).json()
    assert hello['conversation_memory']['stored_turns']==2
    f.selected[0]=dict(mode='demo',profile=BenefitProfile())
    assert f.client.post('/api/benefits/hr/answer-cache/lookup',json=dict(question=cache.FAQ[0]['question'],conversation_id=cid)).status_code==404


def test_core_automatically_uses_cached_answer_on_third_identical_question(cache_api,monkeypatch):
    f=cache_api;calls=[];q='정규직 직원의 정기 보수 지급 규정은 무엇인가요?'
    def generate(*a,**kw):calls.append(1);return fresh_answer(f.cache)
    monkeypatch.setattr(hr_answer,'generate',generate)
    cid=None
    for i in range(3):
        payload=dict(question=q)
        if cid:payload['conversation_id']=cid
        response=f.client.post('/api/benefits/hr/answer',json=payload)
        assert response.status_code==200
        body=response.json();cid=body['conversation_id']
        assert body['conversation_memory']['stored_turns']==i+1
    assert len(calls)==2 and body['answer_method']==cache.METHOD and body['provider_calls']==[]


def test_cache_respects_inflight_answers_and_calculation_guardrails(cache_api):
    f=cache_api;hr_runtime.state(f.selected[0])['answering']=True
    response=f.client.post('/api/benefits/hr/answer-cache/lookup',json=dict(question=cache.FAQ[0]['question']))
    assert response.status_code==429
    gate=f.client.post('/api/benefits/hr/chat-preflight',json=dict(question='씨발 10시간 계산'))
    assert gate.status_code==200 and gate.json()['answer']['local_response']['rule_id']=='BLOCK_PROFANITY'
    assert gate.json()['answer']['provider_calls']==[]
    assert f.client.post('/api/benefits/hr/chat-preflight',json=dict(question='네')).json()['hit'] is False


def test_gateway_cache_hit_works_without_ai_budget_or_meter(prepared,monkeypatch):
    result=prepared.store.lookup(cache.FAQ[0]['question']);calls=[]
    class Upstream:
        def __init__(self,**kw):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*a):pass
        async def get(self,*a,**kw):return httpx.Response(200,json=dict(mode='demo'))
        async def post(self,url,**kw):
            calls.append(url);assert url.endswith('/answer-cache/lookup')
            return httpx.Response(200,json=dict(hit=True,answer=result))
    monkeypatch.setattr(service,'httpx',SimpleNamespace(AsyncClient=Upstream,HTTPError=httpx.HTTPError))
    monkeypatch.setattr(service.meter,'start_request',forbidden);monkeypatch.setattr(service.meter,'finish',forbidden)
    app=FastAPI();app.add_api_route('/api/benefits/hr/answer',service.metered_answer,methods=['POST'])
    with TestClient(app) as client:
        response=client.post('/api/benefits/hr/answer',json=dict(question=cache.FAQ[0]['question']))
    assert response.status_code==200 and response.headers['X-Klink-Answer-Cache']=='HIT'
    assert response.headers['X-Klink-LLM-Calls']=='0' and 'X-Klink-Meter-Id' not in response.headers
    assert len(calls)==1
