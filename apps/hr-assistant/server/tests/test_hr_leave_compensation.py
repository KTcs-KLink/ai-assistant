"""Leave payout explanations preserve the existing calculation-only boundary."""
import hashlib
import json

import pytest

from server import calculation_rules, hr_answer, hr_evidence, hr_intent, hr_leave_compensation


QUESTION = "연차를 급여로 바꿀 수 있어?"


def plan(question=QUESTION, *, employment="unspecified", intents=None):
    proposal = hr_intent.Proposal(status="ready", intents=intents or ["annual_leave_compensation"],
        employment=employment, condition_quotes=[], clarifying_question="")
    return hr_intent.accept(proposal, question, "configured-test-model",
        dict(phase="question_understanding"))


def test_compensation_meaning_is_distinct_from_accrual_and_payday():
    canonical = plan().canonical_query
    for question in [QUESTION, "남은 연차 돈으로 받을 수 있어?", "연차수당 받을 수 있나요?"]:
        meaning = plan(question)
        assert meaning.canonical_query == canonical
        assert meaning.queries(question)[0] == question
    assert "휴가보상금" in canonical and "사용촉진" in canonical
    accrual = plan("연차 발생일수는?", intents=["annual_leave_entitlement"])
    assert canonical != accrual.canonical_query


def test_rule_explanation_preserves_principle_exception_and_original_pdf():
    result = hr_leave_compensation.explain(QUESTION, plan())
    assert result["status"] == "answered"
    assert result["sources"] == []  # Never promote layout evidence into RAG.
    reference = result["calculation_reference"]
    assert reference["scope"] == "CALCULATION_RULE_REFERENCE_ONLY"
    assert reference["general_rag_eligibility_changed"] is False
    source, = reference["basis"]["sources"]
    assert source["id"] == "cash_conditions" and source["native_layout"]["page"] == 3
    assert hashlib.sha256(source["text"].encode()).hexdigest() == source["text_sha256"]
    assert source["original_url"].endswith("/cash_conditions/original")
    assert source["human_approved"] is False and source["ktcs_applicable"] is False
    text = "\n".join(p["text"] for p in result["paragraphs"])
    assert "미사용 시에도 보상하지 않는" in text
    assert "퇴직 전 1년 이내에 발생한" in text
    assert "미사용 일수에 한하여 보상할 수 있다" in text
    assert "무조건 지급" in text and "아닙니다" in text
    assert "제23조" in text and "개인별 지급 승인" in text


@pytest.mark.parametrize("question,employment", [
    ("계약직의 연차를 급여로 바꿀 수 있어?", "non_regular"),
    ("임원의 연차를 급여로 바꿀 수 있어?", "executive"),
    ("시간제 직원은 연차를 돈으로 받을 수 있어?", "unspecified"),
    ("청원경찰의 연차를 급여로 바꿀 수 있어?", "unspecified"),
    ("연차수당 5일 금액은 얼마야?", "unspecified"),
])
def test_other_scopes_and_amount_requests_do_not_receive_a_general_payout_result(question, employment):
    assert hr_leave_compensation.explain(question, plan(question, employment=employment)) is None


def test_mixed_questions_are_not_reported_as_fully_answered():
    question = "연차를 돈으로 받을 수 있고 급여일은 언제야?"
    meaning = plan(question, intents=["annual_leave_compensation", "regular_payday"])
    assert hr_leave_compensation.explain(question, meaning) is None


@pytest.mark.parametrize("old,new", [
    ("보상하지 아니한다", "보상한다"),
    ("보상할 수 있다", "보상한다"),
    ("퇴직 전 1년 이내", "퇴직 이후"),
    ("규정 제23조에 의하되", "다른 기준에 의하되"),
])
def test_changed_conditions_never_use_fallback_answer_constants(old, new):
    source = calculation_rules.load()["sources"]["cash_conditions"]
    text = " ".join(source["text"].split())
    assert old in text
    with pytest.raises(calculation_rules.RulesUnavailable):
        hr_leave_compensation.conditions(text.replace(old, new))


def test_unavailable_original_withholds_the_rule_explanation(monkeypatch):
    def unavailable():
        raise calculation_rules.RulesUnavailable("test source unavailable")
    monkeypatch.setattr(calculation_rules, "load", unavailable)
    result = hr_leave_compensation.explain(QUESTION, plan())
    assert result["status"] == "needs_review" and result["paragraphs"] == []
    assert result["sources"] == [] and "calculation_reference" not in result
    assert result["validation"] == "CALCULATION_RULE_REFERENCE_UNAVAILABLE"


def test_integrated_answer_does_not_send_calculation_only_text_to_a_model(monkeypatch):
    monkeypatch.setenv("KLINK_HR_INTEGRATED", "1")
    monkeypatch.setenv("KLINK_HR_INTENT_MODE", "llm")
    monkeypatch.setattr(hr_evidence, "summary", lambda: dict(source_count=561))
    monkeypatch.setattr(hr_intent, "understand", lambda q: plan(q))
    from server import hr_source_scope
    monkeypatch.setattr(hr_source_scope, "held_named_documents", lambda *args: [])
    def forbidden(*args, **kwargs):
        raise AssertionError("No document embedding, extra model or ordinary RAG source promotion")
    monkeypatch.setattr(hr_evidence, "search", forbidden)
    monkeypatch.setattr(hr_answer.benefit_explanation, "settings", forbidden)
    result = hr_answer.generate(QUESTION)
    assert result["status"] == "answered" and result["answer_method"] == hr_leave_compensation.METHOD
    assert [call["phase"] for call in result["provider_calls"]] == ["question_understanding"]
    assert result["ktcs_applicable"] is False and result["human_approved"] is False
    assert result["employee_data_sent"] is False
    assert result["retrieval"]["source_count"] == 561
