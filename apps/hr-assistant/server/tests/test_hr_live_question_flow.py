"""Measured general-query failures; synthetic sources, no provider calls/gold."""
import hashlib

import pytest

from server import hr_answer, hr_evidence


def row(sid, section, text='', version='test-v1'):
    return dict(id=sid,title='가상 인사규정',section='가상 인사규정 > '+section,
                text=text,version=version,sha256=hashlib.sha256(text.encode()).hexdigest(),referenced_source_ids=[])


def test_original_chapter_topic_survives_generic_intent_expansion(monkeypatch):
    rows=[row('generic','제1장 일반 > 제1조 복지'),
          row('meal','제2장 가상근무급식비 > 제2조 지급기준'),
          row('education','제3장 가상학자금 > 제3조 지급대상')]
    monkeypatch.setattr(hr_evidence,'lexical_search',lambda *a:rows)
    for term,expected in [('가상근무급식비','meal'),('가상학자금','education')]:
        actual=hr_evidence.select_facets('복리후생 지원 대상 기준', ['generic','education','meal'],rows,
                                        original_question=term+'는 누가 받나요?')
        assert actual[0]==expected


def test_related_short_heading_terms_are_not_replaced_by_broad_intent(monkeypatch):
    rows=[row('special','제2장 보직 > 제2조 특수 보직'),row('principle','제2장 보직 > 제3조 보직의 원칙')]
    monkeypatch.setattr(hr_evidence,'lexical_search',lambda *a:list(reversed(rows)))
    assert hr_evidence.select_facets('보직을 줄 때 어떤 원칙을 적용하나요?', ['special','principle'],rows)[0]=='principle'


def test_reverse_reference_exception_is_same_document_and_version_only(monkeypatch):
    base=row('base','제1조 채용원칙','제1조 공개경쟁으로 한다.')
    exception=row('exception','제2조 특별채용','제2조 제1조 제1항에도 불구하고 별도로 정한 경우 채용할 수 있다.')
    wrong=exception|dict(id='wrong',version='test-v2')
    for r in [exception,wrong]:r['referenced_source_ids']=['base']
    fillers=[row(f'f{i}',f'제{i+3}조 채용 절차') for i in range(5)]
    rows=[base,*fillers,exception,wrong]
    monkeypatch.setattr(hr_evidence,'lexical_search',lambda *a:rows)
    found=hr_evidence.select_facets('직원 채용의 기본 방식과 예외는?', [r['id'] for r in rows],rows)
    assert 'exception' in found[:5] and 'wrong' not in found[:5]


def test_generic_employee_words_do_not_create_topic_anchors(monkeypatch):
    rows=[row('employee','제1장 임직원 채용 > 제1조 가족 우대'),row('generic','제2장 직원 > 제2조 직급 및 직위')]
    monkeypatch.setattr(hr_evidence,'lexical_search',lambda *a:rows)
    assert not hr_evidence.literal_topic_anchors('임직원 가족을 우대해 채용해도 되나요?', ['employee','generic'],rows)


def test_matching_heading_prioritizes_explicit_employment_scope(monkeypatch):
    rows=[row('grade','제1조 구비서류')|dict(title='가상직급관리규정'),
          row('contract','제2조 구비서류')|dict(title='가상비정규직관리규정')]
    monkeypatch.setattr(hr_evidence,'lexical_search',lambda *a:rows)
    assert hr_evidence.literal_topic_anchors('비정규직 채용 구비서류는?', ['grade','contract'],rows)[0]=='contract'


def test_generic_basic_principle_heading_cannot_replace_the_requested_topic(monkeypatch):
    rows=[row('travel','제1장 출장 > 제1조 기본원칙'),row('position','제2장 보직 > 제2조 보직의 원칙')]
    monkeypatch.setattr(hr_evidence,'lexical_search',lambda *a:rows)
    assert hr_evidence.literal_topic_anchors('직원 보직을 정할 때 지켜야 할 기본 원칙은?', ['travel','position'],rows)==['position']


def transition_source():
    return row('transition','제8조 직장 및 직군 전환',
               '제8조(직장 및 직군 전환)\n① 7직급 이상 직원의 직장 및 직군은 전환할 수 없다. '
               '다만, 불가피한 경우 3직급 이하 직원에 대하여 전환위원회를 거쳐 담당이사가 전환할 수 있다.\n'
               '② 위원회 운영은 따로 정한다.')


def draft(text,quote):
    return hr_answer.Draft(status='answered',paragraphs=[hr_answer.Paragraph(text=text,
        citations=[hr_answer.Citation(source_id='transition',quote=quote)])],missing_information=[])


def test_citing_a_heading_or_secondary_paragraph_cannot_replace_primary_rule():
    source=transition_source()
    answer=draft('전환위원회 운영은 따로 정합니다.',source['text'].split('\n')[2])
    with pytest.raises(hr_answer.AnswerUnavailable) as caught:
        hr_answer.finalize(answer,[source],'직장이나 직군을 전환하는 기준은?')
    assert caught.value.code=='CRITICAL_CONDITION_OMISSION'


def test_source_ranges_are_checked_without_fixed_rank_numbers_or_hierarchy():
    source=transition_source()
    text='7직급 이상 직원의 직장 및 직군은 전환할 수 없습니다. 다만 불가피한 경우 3직급 이하 직원은 전환위원회를 거쳐 담당이사가 전환할 수 있습니다.'
    answer,info=hr_answer.finalize(draft(text,source['text']),[source],'직장과 직군의 전환 기준은?')
    assert answer.paragraphs and not info['partial_verified_text']


def test_failed_summary_can_show_the_actual_primary_rule_without_inferred_ranks():
    source=transition_source()
    excerpt=hr_answer.source_transition_excerpt('직장·직군 전환 기준은?',[source])
    final,_=hr_answer.finalize(excerpt,[source],'직장·직군 전환 기준은?')
    assert final.status=='needs_review' and '7직급 이상' in final.paragraphs[0].text
    assert '3직급 이하' in final.paragraphs[0].text
    assert final.paragraphs[0].citations[0].quote in source['text']
    assert hr_answer.source_transition_excerpt('보직 부여 원칙은?',[source]) is None
    assert hr_answer.source_transition_excerpt('직군 전환 기준은?',[source,source|dict(id='other',text=source['text'].replace('3직급','2직급'))]) is None


def test_ambiguous_exception_is_not_marked_complete_by_model_status():
    source=row('transition','제9조 교육중지',
        '교육중지자는 지정한 기일까지 귀임하여야 하며 경비를 회수한다. 다만 보직 변경 시 그러하지 아니한다.')
    answer,_=hr_answer.finalize(draft('교육중지자는 지정한 기일까지 귀임하여야 하며 경비를 회수합니다.',source['text']),[source],'교육중지 시 처리는?')
    assert answer.status=='needs_review' and any('단서' in m for m in answer.missing_information)
