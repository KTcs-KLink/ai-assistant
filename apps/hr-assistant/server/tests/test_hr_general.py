"""General chat is source-free and cannot relax the HR evidence path."""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from server import hr_general, hr_answer, hr_api, hr_intent, hr_evidence, hr_source_scope, hr_prompts, hr_conversation, hr_runtime
from server.benefit_rules import BenefitProfile


def general_result():
    return dict(status='answered',paragraphs=[dict(text='안녕하세요! 궁금한 내용을 편하게 질문해 주세요.',citations=[])],
        sources=[],missing_information=[],answer_method=hr_general.METHOD,validation=hr_general.VALIDATION,
        general_response=dict(basis='MODEL_KNOWLEDGE_NO_RETRIEVAL',live_information_verified=False,employee_data_used=False),
        notice=hr_general.NOTICE,provider_calls=[dict(phase='general_response')])


def plan(question):
    return hr_intent.accept(hr_intent.Proposal(status='out_of_scope',intents=[],employment='unspecified',
        condition_quotes=[],clarifying_question=''),question,'test-model',dict(phase='question_understanding'))


def isolate(monkeypatch,question):
    monkeypatch.setenv('KLINK_HR_INTENT_MODE','llm')
    monkeypatch.setattr(hr_evidence,'summary',lambda: {'source_count':561})
    monkeypatch.setattr(hr_source_scope,'held_named_documents',lambda *a: [])
    monkeypatch.setattr(hr_intent,'understand',lambda *a,**kw:plan(question))


def test_outside_question_gets_general_answer_without_hr_sources(monkeypatch):
    question='대한민국의 수도는 어디야?';isolate(monkeypatch,question)
    monkeypatch.delenv('KLINK_HR_INTEGRATED',raising=False)
    monkeypatch.setattr(hr_general,'generate',lambda q:general_result())
    monkeypatch.setattr(hr_evidence,'search',lambda *a,**kw:pytest.fail('General chat must not retrieve HR evidence'))
    answer=hr_answer.generate(question,{'history':[]})
    assert answer['paragraphs'] and answer['sources']==[]
    assert answer['answer_method']==hr_general.METHOD and answer['employee_data_sent'] is False
    assert [c['phase'] for c in answer['provider_calls']]==['question_understanding','general_response']
    assert 'retrieval' not in answer and 'understanding' not in answer


def test_misclassified_hr_question_cannot_bypass_document_rules(monkeypatch):
    question='직원의 연차 규정은 무엇인가요?';isolate(monkeypatch,question)
    monkeypatch.setattr(hr_general,'generate',lambda *a:pytest.fail('An HR question needs verified documents'))
    answer=hr_answer.generate(question)
    assert answer['status']=='needs_review' and not answer['paragraphs']


@pytest.mark.parametrize('question',[
    '사원증을 분실했을 때 어디에 신고하나요?',
    '대한민국의 수도는 어디야?',
])
def test_integrated_chat_holds_outside_classification_without_general_answers(monkeypatch,question):
    isolate(monkeypatch,question)
    monkeypatch.setenv('KLINK_HR_INTEGRATED','1')
    monkeypatch.setattr(hr_general,'generate',lambda *a:pytest.fail('Missing evidence fell through to general generation'))
    answer=hr_answer.generate(question)
    assert answer['status']=='needs_review'
    assert answer['paragraphs']==answer['sources']==[]
    assert answer['missing_information']==[hr_answer.NO_APPROVED_EVIDENCE]
    assert answer['validation']=='NO_APPROVED_SOURCE_NO_GENERATION'


def test_integrated_clarification_cannot_publish_model_generated_facts(monkeypatch):
    question='연차 규정 알려줘'
    isolate(monkeypatch,question)
    monkeypatch.setenv('KLINK_HR_INTEGRATED','1')
    proposal=hr_intent.Proposal(status='needs_clarification',intents=[],employment='unspecified',
        condition_quotes=[],clarifying_question='자동 승인되는 연차 유형을 말씀하시는 건가요?')
    monkeypatch.setattr(hr_intent,'understand',lambda *a,**kw:hr_intent.accept(proposal,question,'test-model'))
    answer=hr_answer.generate(question)
    assert answer['paragraphs']==answer['sources']==[]
    assert answer['understanding']['clarification'] == answer['missing_information'][0]
    assert '자동 승인' not in json.dumps(answer,ensure_ascii=False)


@pytest.mark.parametrize('question',['파이썬 기초 교육을 해줘','인사말을 반갑게 해줘','어떤 인사 업무를 도와줄 수 있어?'])
def test_general_words_are_not_forced_into_company_policy(question):
    assert not hr_general.requires_hr_sources(question)


@pytest.mark.parametrize('text',['person@example.test','ｐｅｒｓｏｎ＠ｅｘａｍｐｌｅ．ｔｅｓｔ'])
def test_general_output_still_rejects_private_patterns(text):
    with pytest.raises(hr_general.GeneralUnavailable):
        hr_general.validate(hr_general.GeneralDraft(status='answered',paragraphs=[text],missing_information=[]))


def test_general_request_uses_the_system_prompt_and_only_current_public_question(monkeypatch):
    monkeypatch.setattr(hr_general.benefit_explanation,'settings',lambda:('test-only-key','test-model'))
    class Fake:
        def __init__(self,**kw):self.responses=SimpleNamespace(input_tokens=SimpleNamespace(count=lambda **kw:SimpleNamespace(input_tokens=500)),create=self.create)
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def create(self,**payload):
            assert '인사 업무 범위 밖 질문에도 반갑게, 그렇지만 정확하게 답변한다.' in payload['instructions']
            data=json.loads(payload['input'])
            assert set(data)=={'question','source_basis','live_information_available','employee_data_available'}
            assert data['question']=='안녕' and data['employee_data_available'] is False
            assert payload['store'] is False and payload['truncation']=='disabled'
            return SimpleNamespace(status='completed',usage=None,id='test-response',model='test-model',
                output_text=json.dumps(dict(status='answered',paragraphs=['안녕하세요!'],missing_information=[])))
    monkeypatch.setattr('openai.OpenAI',Fake)
    answer=hr_general.generate('안녕')
    assert answer['sources']==[] and answer['paragraphs'][0]['citations']==[]


def test_general_chat_does_not_consume_or_replace_regulation_memory(monkeypatch):
    monkeypatch.setenv('KLINK_HR_LIVE_561','1')
    monkeypatch.setattr(hr_conversation,'STORE',hr_conversation.ConversationStore())
    monkeypatch.setattr(hr_runtime,'limit',lambda *a:None)
    session=dict(mode='demo',profile=BenefitProfile());calls=[]
    def generate(question,*,conversation_context=None):
        calls.append((question,deepcopy(conversation_context)))
        base=dict(company='KEPCO',human_approved=False,ktcs_applicable=False,employee_data_sent=False)
        if question=='안녕':return dict(**base,**general_result())
        return dict(**base,status='needs_review',paragraphs=[],sources=[],provider_calls=[],
            validation='QUESTION_CLARIFICATION_REQUIRED',missing_information=['검사용 확인'])
    monkeypatch.setattr(hr_api.hr_answer,'generate',generate)
    app=FastAPI();app.include_router(hr_api.router);app.dependency_overrides[hr_api.current]=lambda:session
    with TestClient(app) as client:
        first=client.post('/api/benefits/hr/answer',json={'question':'급여 지급일은?'}).json();cid=first['conversation_id']
        general=client.post('/api/benefits/hr/answer',json={'question':'안녕','conversation_id':cid}).json()
        assert general['conversation_memory']['stored_turns']==1
        assert general['conversation_memory']['current_question_stored'] is False
        second=client.post('/api/benefits/hr/answer',json={'question':'그날이 휴일이면요?','conversation_id':cid}).json()
        assert second['conversation_memory']['stored_turns']==2
        assert calls[-1][1]['history']==[dict(question='급여 지급일은?')]


def test_general_system_prompt_has_a_published_file_digest():
    assert hr_prompts.metadata()['general_prompt_sha256']==hashlib.sha256(hr_prompts.read('general').encode()).hexdigest()
    assert set(hr_prompts.metadata()['prompts'])=={'intent','answer','review','memory'}
