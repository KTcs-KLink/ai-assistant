"""Explain only the already verified leave-calculator compensation reference.

The layout-reviewed clause remains calculation-only. It is never inserted into
the general RAG source list, embedding index, or GPT evidence. Original text and
PDF links travel in a separate, scoped reference checked again by the client.
"""
from __future__ import annotations

import re

from . import calculation_rules


METHOD = "VERIFIED_CALCULATION_RULE_REFERENCE"
VALIDATION = "CALCULATION_RULE_SOURCE_CHECKED_NOT_HUMAN_APPROVAL"


def conditions(text):
    """Fail closed if the principle, exception or dependency has changed."""
    compact = calculation_rules.compact(text)
    principle = r"부여된휴가일수는전부사용촉진하여의무사용토록하며,미사용시에도보상하지아니한다\."
    exception = r"단,퇴직전(\d+)년이내에발생한연차휴가의미사용일수에한하여보상할수있다\."
    dependency = r"휴가보상금의1일단가는규정제(\d+)조에의하되,"
    if len(re.findall(principle, compact)) != 1:
        raise calculation_rules.RulesUnavailable(calculation_rules.MESSAGE)
    years, = calculation_rules.capture(text, exception)
    article, = calculation_rules.capture(text, dependency)
    return years, article


def explain(question, plan):
    """Return a bounded rule explanation, or None for a different HR purpose."""
    if (plan is None or plan.proposal.status != "ready"
            or "annual_leave_compensation" not in plan.proposal.intents
            or set(plan.proposal.intents) - {"annual_leave_compensation", "general_hr"}
            or plan.proposal.employment not in {"unspecified", "regular"}):
        return None
    guarded = plan.guarded_question(question)
    if (not re.search(r"연차|연가|휴가\s*보상금", guarded)
            or re.search(r"단시간|시간제|시간선택제|아르바이트|알바|청원경찰|경비인력", guarded)
            or re.search(r"얼마|금액|산식|공식|계산해|계산\s*해|환산\s*해", question)):
        return None
    try:
        policy = calculation_rules.load()
        source = policy["sources"]["cash_conditions"]
        years, article = conditions(source["text"])
        basis = dict(version=policy["version"], revision=policy["revision"],
            source_mode="VERIFIED_CHUNKS", status="VERIFIED", parameters=[],
            application_note="연차수당 보상 조건을 설명하기 위한 참고자료입니다. 개인별 실제 지급 여부는 별도 확인이 필요합니다.",
            sources=[calculation_rules.public_source(source)])
    except (calculation_rules.RulesUnavailable, KeyError, TypeError, ValueError):
        return dict(status="needs_review", paragraphs=[], sources=[],
            missing_information=["연차수당 보상 조건의 원문·버전을 확인하지 못했어요. 확인 전에는 지급 가능 여부를 단정하지 않습니다."],
            validation="CALCULATION_RULE_REFERENCE_UNAVAILABLE")
    paragraphs = [
        "계산에 연결된 한전 참고규정에서는 연차를 원할 때 급여로 바꾸는 일반적인 선택권을 정하고 있지 않습니다. 부여된 휴가는 전부 사용을 촉진해 의무 사용하도록 하며, 미사용 시에도 보상하지 않는 것이 원칙입니다.",
        f"다만 퇴직 전 {years}년 이내에 발생한 연차휴가의 미사용 일수에 한하여 보상할 수 있다고 정합니다. 퇴직하면 무조건 지급한다는 의미는 아닙니다.",
        f"휴가보상금의 1일 단가는 규정 제{article}조를 따릅니다. 여기서는 보상 조건을 안내하며, 개인별 지급 승인이나 금액 산정은 하지 않습니다.",
    ]
    return dict(status="answered", paragraphs=[dict(text=text, citations=[]) for text in paragraphs],
        missing_information=[], sources=[], source_conditions=[], condition_review_required=[],
        answer_method=METHOD, validation=VALIDATION,
        quote_method="VERBATIM_CALCULATION_RULE_REFERENCE",
        calculation_reference=dict(scope="CALCULATION_RULE_REFERENCE_ONLY",
            general_rag_eligibility_changed=False, basis=basis),
        semantic_review=dict(method="code_extracted_calculation_conditions", independent=False, human_approved=False))
