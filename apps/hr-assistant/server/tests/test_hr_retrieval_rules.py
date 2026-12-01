"""Offline source-ranking boundaries; no model, encoder or external service."""
from copy import deepcopy
from types import SimpleNamespace
import socket

import pytest

from server import hr_evidence, hr_retrieval_rules as rules


def row(sid, heading, title='가상 인사관리규정', text='가상 규칙 문언을 보존한다.'):
    return dict(id=sid,title=title,section='가상 규정 > '+heading,text=text,
                version='synthetic-version',sha256='unchanged-source-hash')


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args,**kwargs):
        raise AssertionError('No network or model calls are permitted')
    monkeypatch.setattr(socket.socket,'connect',forbidden)
    monkeypatch.setattr(socket,'create_connection',forbidden)
    monkeypatch.setenv('KLINK_HR_LIVE_561','1')
    monkeypatch.setattr(hr_evidence,'query_source_allowed',lambda q,r:True)
    monkeypatch.setattr(hr_evidence,'lexical_search',lambda *args:[])


def install(monkeypatch, rows, original, supplemental=()):
    calls=[]
    monkeypatch.setattr(hr_evidence,'corpus',lambda:(rows,None,None,None,0))
    def base(q,limit=5):
        calls.append(q)
        return deepcopy(original if '검색 보조어:' not in q else supplemental)
    monkeypatch.setattr(hr_evidence,'_base_search',base)
    return calls


def test_legacy_search_does_not_load_or_run_supplement(monkeypatch):
    original=[dict(id='old',score=2)]
    monkeypatch.delenv('KLINK_HR_LIVE_561')
    monkeypatch.setattr(hr_evidence,'_base_search',lambda *a:original)
    monkeypatch.setattr(rules,'supplement',lambda *a:pytest.fail('legacy changed'))
    assert hr_evidence.search('연차 일수') is original


def test_unknown_or_ambiguous_followup_retains_existing_semantic_path(monkeypatch):
    original=[dict(id='semantic',score=1)]
    plan=object()
    seen=[]
    def semantic(q,p,limit):
        seen.append((q,p,limit));return original
    monkeypatch.setattr(hr_evidence,'semantic_search',semantic)
    monkeypatch.setattr(hr_evidence,'corpus',lambda:pytest.fail('followup expanded'))
    assert hr_evidence.search('그럼 언제까지요?',3,plan) is original
    assert seen==[('그럼 언제까지요?',plan,3)]


def test_known_heading_adds_candidates_without_erasing_original_facets(monkeypatch):
    timing=row('timing','제71조 신청시기')
    owner=row('owner','제72조 승인권자')
    direct=row('direct','제85조 복직')
    calls=install(monkeypatch,[timing,owner,direct],[dict(timing,score=8),dict(owner,score=7)],[direct])
    before=deepcopy([timing,owner,direct])
    result=hr_evidence.search('휴직 끝나기 전에 복직원은 언제 제출하나요?')
    assert [x['id']for x in result][:3]==['direct','timing','owner']
    assert result[1]['score']==8 and result[2]['score']==7
    assert all(set(x)==set(timing)|{'score'} for x in result)
    assert [timing,owner,direct]==before
    assert calls[0]=='휴직 끝나기 전에 복직원은 언제 제출하나요?'
    assert 1<len(calls)<=3


def test_expanded_scope_vocabulary_cannot_authorize_a_source(monkeypatch):
    general=row('general','제31조 퇴직금')
    special=row('special','제32조 퇴직금','가상 비정규직관리규정')
    q='계약직 퇴직금의 계속 근로 기준은?'
    calls=install(monkeypatch,[general,special],[general],[special])
    checked=[]
    def allowed(guarded,source):
        checked.append(guarded)
        return source['id']!='special'
    monkeypatch.setattr(hr_evidence,'query_source_allowed',allowed)
    result=hr_evidence.search(q)
    assert [x['id']for x in result]==['general']
    assert checked and set(checked)=={q}
    assert any('비정규직관리규정' in c for c in calls[1:])


def test_guarded_history_scope_filters_all_candidates_not_canonical_hints(monkeypatch):
    general=row('general','제52조 연차유급휴가')
    special=row('special','제53조 연차유급휴가','가상 기간제관리규정')
    q='연차 일수는요?'
    guard=q+'\n이전 사용자 질문의 조건: 기간제 직원'
    plan=SimpleNamespace(guarded_question=lambda value:guard)
    calls=install(monkeypatch,[general,special],[general],[special])
    semantic_calls=[]
    monkeypatch.setattr(hr_evidence,'semantic_search',lambda *a:semantic_calls.append(a) or [general])
    checked=[]
    monkeypatch.setattr(hr_evidence,'query_source_allowed',lambda text,r:checked.append(text) or (r['id']=='special'))
    result=hr_evidence.search(q,5,plan)
    assert [x['id']for x in result]==['special']
    assert len(semantic_calls)==1 and all(c.startswith(guard)for c in calls)
    assert set(checked)=={guard}


@pytest.mark.parametrize('target,other',[('9','13'),('12','4')])
def test_promotion_target_grade_changes_ranking_without_source_id_rules(monkeypatch,target,other):
    first=row('arbitrary-alpha',f'제17조 {other}직급에의 승진')
    requested=row('arbitrary-beta',f'제83조 {target}직급으로 승진')
    install(monkeypatch,[first,requested],[first],[requested])
    result=hr_evidence.search(f'{target}직급으로 승진하려면 무엇을 지원하나요?')
    assert result[0]['id']==requested['id']
    assert {x['id']for x in result}=={first['id'],requested['id']}


def test_unrequested_dedicated_title_does_not_reenter_filler_slots(monkeypatch):
    narrow=row('narrow','제93조 근무시간','가상 단시간근로자규정')
    general=row('general','제11조 통상근무시간','가상 취업규칙')
    install(monkeypatch,[narrow,general],[narrow],[general,narrow])
    assert [x['id']for x in hr_evidence.search('통상 근무시간은 몇 시간인가요?')]==['general']


def test_explicit_dedicated_scope_and_its_general_companion_are_retained(monkeypatch):
    narrow=row('narrow','제93조 근무시간','가상 단시간근로자규정')
    general=row('general','제11조 통상근무시간','가상 취업규칙')
    install(monkeypatch,[narrow,general],[narrow],[general])
    assert {x['id']for x in hr_evidence.search('단시간 직원 근무시간은 통상 근무와 어떻게 다른가요?')}=={'general','narrow'}


def test_named_article_reference_keeps_priority_over_broad_topic_anchor(monkeypatch):
    named=row('named','제77조 신청시기','가상취업규칙')
    broad=row('broad','제13조 질병휴가','가상취업규칙')
    install(monkeypatch,[named,broad],[named],[broad])
    assert hr_evidence.search('가상취업규칙 제77조 병가 신청시기는?')[0]['id']=='named'


def test_honorary_retirement_timing_keeps_canonical_rule_next_to_operating_guidance(monkeypatch):
    operating = row('operating', '제57조 명예퇴직 심의', '인사관리지침',
                    '명예퇴직은 매월 시행함을 원칙으로 한다.')
    unrelated = row('wrong', '제61조 시기', '다른 규정', '명예퇴직시기 관련 문구')
    timing = row('timing', '제61조 시기', '취업규칙',
                 '① 제60조의 규정에 따른 퇴직시기는 4월 1일 및 10월 1일자로 한다.\n'
                 '③ 제60조의3의 규정에 의한 명예퇴직시기는 회장이 따로 정한다.')
    regular = row('regular', '제60조 정년퇴직', '취업규칙')
    install(monkeypatch, [operating, unrelated, timing, regular], [operating, unrelated])
    question = '명예퇴직 시기도 정년퇴직처럼 3월 31일과 9월 30일로 고정인가요?'
    assert [r['id'] for r in hr_evidence.search(question)][:3] == ['timing', 'regular', 'operating']
    assert rules.compares_retirement_dates(question)
    assert not rules.compares_retirement_dates('퇴직 종류를 비교하고 2027년 명예퇴직 시기도 알려줘')
    assert hr_evidence.search('명예퇴직 대상자는 언제 결정되나요?')[0]['id'] == 'operating'
    monkeypatch.setattr(hr_evidence, 'query_source_allowed', lambda q, r: r['id'] != 'timing')
    assert not any(r['id'] == 'timing' for r in hr_evidence.search(question))


def test_candidates_are_canonical_and_foreign_ids_are_discarded(monkeypatch):
    original=row('original','제82조 사적외출',text='외출 규칙의 원문이다.')
    forged=dict(original,text='변경된 문언')
    foreign=row('not-in-corpus','제99조 사적외출')
    install(monkeypatch,[original],[forged],[foreign,forged])
    result=hr_evidence.search('사적인 외출을 허용하나요?')
    assert [x['id']for x in result]==['original']
    assert result[0]['text']==original['text']


def test_lexical_heading_companion_outside_hybrid_top_hits_is_retained(monkeypatch):
    first=row('first','제12조 일반규칙')
    evidence=row('evidence','제94조 질병휴가',text='가상 진단서 제출과 미제출 결과를 함께 규정한다.')
    foreign=row('foreign','제95조 질병휴가')
    install(monkeypatch,[first,evidence],[first],[])
    monkeypatch.setattr(hr_evidence,'lexical_search',lambda *a:[foreign,evidence])
    result=hr_evidence.search('병가 진단서 제출은 언제 하나요?')
    assert [x['id']for x in result]==['evidence','first']
    assert result[0]['text']==evidence['text']


def test_at_most_two_known_topic_queries_and_result_limit_are_preserved(monkeypatch):
    rows=[row(str(i),h)for i,h in enumerate(['제11조 근무시간','제12조 사적외출','제13조 사무인계','제14조 복직'])]
    calls=install(monkeypatch,rows,rows,rows)
    assert len(hr_evidence.search('근무시간, 외출, 사무인계와 복직 기준은?',2))==2
    assert len(calls)==3 and sum('검색 보조어:' in q for q in calls)==2


def test_nested_hint_query_never_expands_again(monkeypatch):
    original=[dict(id='existing',score=1)]
    monkeypatch.setattr(hr_evidence,'_base_search',lambda *a:original)
    monkeypatch.setattr(hr_evidence,'corpus',lambda:pytest.fail('nested expansion'))
    assert hr_evidence.search('연차\n검색 보조어: 연차유급휴가') is original


def test_bounded_long_question_retains_original_without_truncation(monkeypatch):
    original=[dict(id='existing',score=1)]
    q='연차 '+('조건 '*160)
    assert len(q)<=500
    monkeypatch.setattr(hr_evidence,'_base_search',lambda *a:original)
    monkeypatch.setattr(hr_evidence,'corpus',lambda:pytest.fail('conditions truncated'))
    assert hr_evidence.search(q) is original
