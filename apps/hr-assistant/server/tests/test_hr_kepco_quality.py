"""Measured retrieval/context failures; no model or external database calls."""
import hashlib
from copy import deepcopy

import pytest

from server import hr_evidence, hr_intent, hr_template_context


def row(sid, section, text='가상 원문'):
    return dict(id=sid, title='가상 인사규정', section='가상 인사규정 > '+section,
                text=text, version='test-only-v1', sha256=hashlib.sha256(text.encode()).hexdigest(),
                referenced_source_ids=[])


@pytest.mark.parametrize('question',[
    '직원이 희망한 보직을 반드시 반영해야 하나요? 보직 결정 기준은?',
    '보직을 부여할 때의 원칙은?',
])
def test_assignment_principle_is_not_displaced_by_special_position_rules(monkeypatch,question):
    rows=[row('special','제1조 특수직위 보직기간'),row('change','제2조 보직변경'),
          row('principle','제3조 보직의 원칙')]
    monkeypatch.setattr(hr_evidence,'lexical_search',lambda *args:rows)
    actual=hr_evidence.select_facets(question,['special','change','principle'],rows)
    assert 'principle' in actual[:2]


def test_education_order_question_retrieves_the_order_article(monkeypatch):
    rows=[row('scope','제1조 교육훈련'),row('score','제2조 교육낙제 및 퇴교'),
          row('order','제3조 교육발령')]
    monkeypatch.setattr(hr_evidence,'lexical_search',lambda *args:rows)
    actual=hr_evidence.select_facets('사내외 교육과 교육원 e러닝 발령은 누가 하나요?',
                                    ['scope','score','order'],rows)
    assert 'order' in actual[:2]


@pytest.mark.parametrize('intent,question,term',[
    ('position_assignment','희망 보직의 배치 원칙은?','보직의 원칙'),
    ('education_assignment','교육발령은 누가 하나요?','교육발령'),
    ('salary_structure','기준급 구성과 연간 계산기간은?','기준급'),
])
def test_distinct_business_purpose_uses_only_checked_catalog_vocabulary(intent,question,term):
    proposal=hr_intent.Proposal(status='ready',intents=[intent],employment='unspecified',
        condition_quotes=[],clarifying_question='')
    plan=hr_intent.accept(proposal,question,'test-only')
    assert term in plan.canonical_query
    assert plan.queries(question)[0]==question
    assert 'HF-' not in plan.canonical_query and 'KEPCO-HR-' not in plan.canonical_query


def test_contract_context_cannot_be_reused_for_a_different_body_or_version():
    sid,expected=next(iter(hr_template_context.TEXT_HASHES.items()))
    source=dict(id=sid,sha256=expected,source_file_sha256=hr_template_context.FILE_SHA,
        version='K-163-A01:'+hr_template_context.FILE_SHA,text='fixture identity only',
        answer_eligible=True,review_only=False,human_approved=False,ktcs_applicable=False)
    before=deepcopy(source)
    annotated=hr_template_context.annotate(source)
    assert source==before and annotated['text']==source['text']
    assert annotated['source_role']=='contract_template' and '별표 3-2' in annotated['source_context']
    assert annotated['answer_eligible'] and annotated['human_approved'] is False
    for changes in [dict(sha256='0'*64),dict(source_file_sha256='0'*64),dict(version='other')]:
        with pytest.raises(ValueError,match='SOURCE_IDENTITY_CHANGED'):
            hr_template_context.annotate(source|changes)
    unrelated=source|dict(id='unrelated')
    assert hr_template_context.annotate(unrelated) is unrelated


def history(*questions):
    return dict(history=[dict(question=q) for q in questions])


def test_sick_leave_period_ellipsis_survives_a_change_to_occupational_injury():
    question='업무상 공상인 경우에도 같은 기간인가요?'
    previous=history('취업규칙상 일반 병가를 쓸 수 있는 기간은?',
                     '그럼 같은 사유로 다시 병가를 쓰면요?')
    prepared=hr_intent.prepare_context(question,previous)
    assert prepared.status=='follow_up' and [t['turn'] for t in prepared.history]==[1,2]
    assert all('일반 병가' not in turn['allowed_condition_quotes'] for turn in prepared.history)
    proposed=hr_intent.ContextProposal(status='ready',intents=['sick_leave'],employment='unspecified',
        condition_quotes=['업무상','공상'],clarifying_question='',
        topic_quotes=[dict(origin='history',turn=2,quote='병가')],context_condition_quotes=[])
    plan=hr_intent.accept_context(proposed,question,'test-only',prepared)
    assert '병가' in plan.canonical_query and '공상' in plan.canonical_query
    assert '일반 병가' not in plan.canonical_query and plan.context_metadata['used_turns']==[2]
    assert not plan.context_metadata['assistant_answers_used']


def test_explicit_injury_compensation_question_does_not_inherit_sick_leave():
    prepared=hr_intent.prepare_context('공상 보상금 청구도 같은 기간 안에 하나요?',history('일반 병가 기간은?'))
    assert prepared.status=='new_topic' and not prepared.history


def test_plain_education_topic_can_continue_to_attendance_and_grades():
    question='그럼 교육 출석이나 성적이 미달되면요?'
    prepared=hr_intent.prepare_context(question,history('사내외 교육발령은 누가 하나요?'))
    assert hr_intent.topics('교육') and prepared.history
    proposed=hr_intent.ContextProposal(status='ready',intents=['education_evaluation'],
        employment='unspecified',condition_quotes=[],clarifying_question='',
        topic_quotes=[dict(origin='history',turn=1,quote='교육')],context_condition_quotes=[])
    plan=hr_intent.accept_context(proposed,question,'test-only',prepared)
    assert plan.proposal.status=='ready' and plan.context_metadata['used_turns']==[1]


def test_new_employment_scope_drops_old_grade_but_preserves_separate_age_condition():
    prepared=hr_intent.prepare_context('그럼 비정규직 채용이라면요?',
        history('일반 직원의 면접위원 기준은?', '그럼 6직급 직원을 채용하는 경우에는요?'))
    assert prepared.employment('그럼 비정규직 채용이라면요?')=='non_regular'
    assert all('6직급' not in turn['allowed_condition_quotes'] for turn in prepared.history)
    assert hr_intent.conflicts_current('6직급','그럼 비정규직이라면?')
    assert not hr_intent.conflicts_current('17세','그럼 비정규직이라면?')


def test_only_actual_standard_form_bodies_receive_the_runtime_context(monkeypatch):
    from server import hr_live_data
    if not hr_live_data.CORPUS.is_file():
        pytest.skip('Preserved KEPCO source package unavailable')
    monkeypatch.setenv('KLINK_HR_LIVE_561','1')
    monkeypatch.setenv('KLINK_SUPABASE_HOLD','1')
    rows=hr_live_data.corpus()[0]
    annotated=[r for r in rows if r.get('source_context_version')==hr_template_context.VERSION]
    assert {r['id'] for r in annotated}==set(hr_template_context.TEXT_HASHES)
    assert len(rows)==561 and all(r['source_role']=='contract_template' for r in annotated)
    assert all(hashlib.sha256(r['text'].encode()).hexdigest()==r['sha256'] for r in rows)
    assert all(r['human_approved'] is False and r['ktcs_applicable'] is False for r in annotated)


def test_server_intent_catalog_and_browser_acceptance_list_are_identical():
    import json
    import re
    from pathlib import Path
    source=(Path(__file__).resolve().parents[2]/'web/src/hr/api.ts').read_text(encoding='utf-8')
    values=re.search(r'const intents = new Set\(\[([\s\S]*?)\]\)',source).group(1)
    allowed=set(json.loads('['+values.rstrip().rstrip(',')+']'))
    assert allowed==set(hr_intent.CATALOG)


def test_verified_form_number_is_not_treated_as_a_benefit_amount():
    from server import hr_answer
    sid='HF-5c390853de6b8856d5d1b4331b19'
    text='제6조(근로계약) 사업주는 계약서 사본을 근로자에게 교부한다.'
    source=dict(id=sid,text=text,title='검사용 문서',section='제6조 근로계약',
        version='K-163-A01:'+hr_template_context.FILE_SHA,
        source_file_sha256=hr_template_context.FILE_SHA,sha256=hr_template_context.TEXT_HASHES[sid],
        source_role='contract_template',source_context_version=hr_template_context.VERSION)
    def draft(prose):
        return hr_answer.Draft(status='answered',paragraphs=[hr_answer.Paragraph(text=prose,
            citations=[hr_answer.Citation(source_id=sid,quote=text)])],missing_information=[])
    assert hr_answer.validate(draft('별표 3-2 표준 양식에서는 계약서 사본을 교부합니다.'),[source]).paragraphs
    for prose in ['별표 3-2 양식은 3만원을 지급합니다.','별표 3-2 양식은 2일의 유급휴가를 줍니다.']:
        with pytest.raises(hr_answer.AnswerUnavailable,match='인용에 없는 수치'):
            hr_answer.validate(draft(prose),[source])


@pytest.mark.parametrize('changes',[
    dict(id='unrelated'),dict(source_role=None),dict(source_context_version='other'),dict(sha256='0'*64),
])
def test_form_identifier_allowance_requires_the_exact_verified_identity(changes):
    sid=next(iter(hr_template_context.TEXT_HASHES))
    source=dict(id=sid,sha256=hr_template_context.TEXT_HASHES[sid],
        source_file_sha256=hr_template_context.FILE_SHA,version='K-163-A01:'+hr_template_context.FILE_SHA,
        source_role='contract_template',source_context_version=hr_template_context.VERSION)|changes
    text='별표 3-2의 금액은 3만원입니다.'
    if 'sha256' in changes:
        with pytest.raises(ValueError,match='SOURCE_IDENTITY_CHANGED'):
            hr_template_context.without_form_identifier(text,source)
    else:
        assert hr_template_context.without_form_identifier(text,source)==text
