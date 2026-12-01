"""Company welfare uses approved policy versions and the current employee's HR records."""

from dataclasses import dataclass
from datetime import date
import json
import os
import re

from fastapi import HTTPException

from . import hr_policy, supabase_bridge
from .benefit_rules import BenefitValues


REQUIRED_FACT = {
    "employment": "employment_type",
    "tenure": "hire_date",
    "children": "children_ages",
    "household": "household_size",
}
RECORD_STATUS = {
    "not_needed": "대조할 승인 규정이 없어 원장을 조회하지 않았어요.",
    "not_configured": "본인 인사 원장 조회 경로가 아직 연결되지 않았어요.",
    "not_found": "기준일에 해당하는 본인 인사정보가 조회되지 않았어요.",
    "unavailable": "본인 인사정보를 확인하지 못했어요.",
    "found": "기준일의 본인 인사 원장을 조회했어요.",
}
POLICY_STATUS = {
    "not_configured": "KTcs 복지 규정이 아직 연결되지 않았어요.",
    "approval_required": "적용할 수 있는 승인된 현행 KTcs 복지 규정이 확인되지 않았어요.",
    "available": "확인한 KTcs 승인 복지 규정을 기준으로 대조했어요.",
}
MATCH_LABEL = {
    "eligible": "조건 부합",
    "ineligible": "조건 차이",
    "needs_review": "추가 확인 필요",
}


def connection() -> dict:
    return {
        "employee_login_enabled": not os.getenv("KLINK_SHARE_ORIGIN")
        and supabase_bridge.welfare_read_enabled() and all(supabase_bridge.settings()),
        "policy_files_configured": bool(os.getenv("KLINK_HR_POLICIES_FILE") and os.getenv("KLINK_HR_APPROVALS_FILE")),
    }


def registry():
    try:
        policies, approvals = hr_policy.registry()
    except (OSError, ValueError, KeyError):
        raise HTTPException(503, "회사 복지 규정과 승인 기록을 확인하지 못했어요.") from None
    return [policy for policy in policies if policy.company == "KTCS"], approvals


@dataclass(frozen=True)
class Catalog:
    cards: list[dict]
    records_status: str
    policy_status: str
    as_of: date

    @property
    def profile_source(self):
        return "HR_RECORDS" if self.records_status == "found" else "NOT_CONNECTED"


def condition_columns(policies: list[hr_policy.Policy]) -> frozenset[str]:
    return frozenset(
        REQUIRED_FACT[condition.kind]
        for policy in policies
        for group in (policy.conditions, *policy.exclusions)
        for condition in group
    )


def read_records(session: dict, day: date, fields: frozenset[str]) -> tuple[BenefitValues, str]:
    empty = BenefitValues()
    if not fields:
        return empty, "not_needed"
    if not connection()["employee_login_enabled"]:
        return empty, "not_configured"
    if session.get("mode") != "supabase" or session.get("_invalidated"):
        return empty, "unavailable"
    try:
        row = supabase_bridge.get_own_welfare_facts(session["access_token"], session["uid"], day, fields)
        if row is None:
            return empty, "not_found"
        # Strict JSON parsing permits ISO dates without coercing numbers and booleans.
        values = BenefitValues.model_validate_json(json.dumps(row), strict=True)
        if values.hire_date and values.hire_date > day:
            return empty, "unavailable"
    except (supabase_bridge.IntegrationUnavailable, ValueError, KeyError, TypeError):
        return empty, "unavailable"
    return values, "found"


def catalog(session: dict, day: date | None = None) -> Catalog:
    day = day or hr_policy.today()
    policies, approvals = registry()
    approved = {policy.id: not hr_policy.approval_gates(policy, approvals, "KTCS", day) for policy in policies}
    approved_policies = [policy for policy in policies if approved[policy.id]]
    policy_status = "available" if approved_policies else "approval_required" if policies else "not_configured"
    values, record_status = read_records(session, day, condition_columns(approved_policies))
    cards = []
    for policy in policies:
        usable = approved[policy.id] and record_status == "found"
        card = hr_policy.evaluate(policy, values if usable else BenefitValues(), approvals, company="KTCS", as_of=day)
        if not usable:
            card["status"] = "needs_review"
            if approved[policy.id]:
                card["reasons"] = [RECORD_STATUS[record_status], *card["reasons"]]
        elif card["status"] == "eligible":
            card["reasons"] = [f'{check["label"]} · {check["reason"]}' for check in card["checks"]]
        card["production_verified"] = usable and card["status"] != "needs_review"
        card["personal_data_source"] = "HR_RECORDS" if usable else "NOT_CONNECTED"
        card["missing_information"] = [check["label"] for check in card["checks"] if check["state"] == "unknown"]
        cards.append(card)
    priority = {"eligible": 0, "needs_review": 1, "ineligible": 2}
    cards.sort(key=lambda card: (priority[card["status"]], card["deadline"] or "9999-12-31", card["title"], card["id"]))
    return Catalog(cards, record_status, policy_status, day)


def source_link(card: dict) -> dict:
    source = card["source"]
    return {
        "title": f'{source["title"]} · {source["section"]} · {source["version"]}',
        "path": f'/api/benefits/hr/welfare/company-sources/{card["id"]}/{card["policy_sha256"]}',
    }


def company_source(policy_id: str, policy_sha256: str) -> str:
    day = hr_policy.today()
    policies, approvals = registry()
    policy = next((policy for policy in policies if policy.id == policy_id), None)
    if not policy or policy.digest() != policy_sha256 or hr_policy.approval_gates(policy, approvals, "KTCS", day):
        raise HTTPException(404, "해당 버전의 승인 복지 규정을 확인하지 못했어요.")
    return f"{policy.source.title}\n{policy.source.section}\n버전 {policy.version}\n\n{policy.source.quote}"


def reply(title: str, text: str, catalog_result: Catalog, *, tables=(), sources=(), **extra) -> dict:
    return dict(
        kind="employee_work", title=title, text=text, tables=list(tables), sources=list(sources),
        access_scope="SELF", synthetic=False, company="KTCS", data_source="COMPANY_POLICY_REGISTRY",
        profile_source=catalog_result.profile_source, records_as_of=catalog_result.as_of.isoformat()
        if catalog_result.records_status == "found" else None,
        actual_submission_enabled=False, llm_calls=0, **extra,
    )


def recommend(result: Catalog) -> dict:
    from .hr_employee_work import grid

    rows = [
        (
            card["title"], MATCH_LABEL[card["status"]], " / ".join(card["reasons"]),
            ", ".join(card["missing_information"]) or "—",
            (card["deadline"] or "미확인") if card["policy_approval_verified"] else "미확인",
        )
        for card in result.cards
    ]
    approved_cards = [card for card in result.cards if card["policy_approval_verified"]]
    return reply(
        "내 복지 확인",
        f"{result.as_of.isoformat()} 기준으로 확인했어요. "
        f"{RECORD_STATUS[result.records_status]} {POLICY_STATUS[result.policy_status]}",
        result,
        tables=[grid("본인 조건과 회사 복지 규정 대조", ("제도", "조건 대조", "추천·확인 이유", "확인할 정보", "신청 마감"), rows)] if rows else [],
        sources=[source_link(card) for card in approved_cards],
        followups=[card["title"] + " 복지 신청서 작성해줘" for card in approved_cards if card["status"] != "ineligible"][:8],
    )


def draft(result: Catalog, question: str) -> dict:
    from . import hr_forms
    from .hr_employee_work import grid

    # Match only the exact approved program name. A generic request opens the chooser.
    name = re.split(r"\s*(?:복지\s*)?(?:신청서|신청\s*초안|요청서|문의서)", question, maxsplit=1)[0].strip()
    approved = [card for card in result.cards if card["policy_approval_verified"]]
    matches = [card for card in approved if card["title"] == name]
    if len(matches) != 1:
        return reply(
            "복지 신청서 작성",
            "목록에서 작성할 제도를 선택해 주세요." if approved else POLICY_STATUS[result.policy_status],
            result,
            followups=[card["title"] + " 복지 신청서 작성해줘" for card in approved][:8],
        )
    card = matches[0]
    form_path = None
    form_id = card["form_id"]
    if form_id and hr_forms.is_welfare_form(form_id):
        try:
            if form_id in hr_forms.verified():
                form_path = f"/api/benefits/hr/forms/{form_id}/download"
        except (OSError, ValueError):
            pass
    checks = [(check["label"], check["reason"]) for check in card["checks"]]
    return reply(
        "복지 신청 초안",
        f'{card["title"]}의 확인 결과와 준비 항목입니다. 초안의 사유와 요청 내용을 작성할 수 있어요.',
        result,
        tables=[
            grid("조건 확인", ("항목", "결과"), checks),
            grid("준비 항목", ("확인할 내용",), [(item,) for item in card["checklist"]]),
        ],
        sources=[source_link(card)],
        welfare_application={"program": card["title"], "official_form_path": form_path},
    )
