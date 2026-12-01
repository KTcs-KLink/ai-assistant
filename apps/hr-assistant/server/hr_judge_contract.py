"""Pure evaluation contract: separate displayed prose from citation evidence.

An exact answer quote is a mechanical anchor, not proof of semantic coverage.
Invalid anchors remain in the raw judgment and become review holds, not model
transport errors. This module never loads sources, rubrics, providers or secrets.
"""
from __future__ import annotations

BODY_QUOTE_CONTRACT = "display-body-only-unique-answer-quotes-v1"
MAX_ANSWER_QUOTE = 240


def displayed_body_only(displayed: dict) -> dict:
    paragraphs = []
    for paragraph in displayed.get("paragraphs", []):
        ids = list(dict.fromkeys(citation.get("source_id") for citation in paragraph.get("citations", []) if citation.get("source_id")))
        paragraphs.append(dict(text=paragraph.get("text", ""), citation_source_ids=ids))
    return {**{key: displayed.get(key) for key in ("status", "missing_information", "notice", "company", "ktcs_applicable")},
            "paragraphs": paragraphs}


def contains_citation_text(candidate: dict) -> bool:
    """Catch structural leakage; source text belongs outside candidate_displayed."""
    if not isinstance(candidate, dict):
        return True
    if set(candidate) - {"status", "paragraphs", "missing_information", "notice", "company", "ktcs_applicable"}:
        return True
    paragraphs = candidate.get("paragraphs", [])
    return not isinstance(paragraphs, list) or any(not isinstance(p, dict) or set(p) != {"text", "citation_source_ids"} for p in paragraphs)


def apply_answer_quote_checks(judgment: dict, displayed: dict) -> dict:
    bodies = [paragraph.get("text", "") for paragraph in displayed.get("paragraphs", [])]
    checked = dict(judgment)
    issues = []
    for group, index_key in (("point_checks", "point_index"), ("addition_checks", "addition_index")):
        values = []
        for item in judgment.get(group, []):
            current = dict(item)
            quote = current.get("answer_quote")
            errors = []
            matches = []
            if not isinstance(quote, str):
                errors.append("ANSWER_QUOTE_FIELD_REQUIRED")
            elif quote:
                if not quote.strip():
                    errors.append("ANSWER_QUOTE_HAS_NO_BODY_CONTENT")
                if len(quote) > MAX_ANSWER_QUOTE:
                    errors.append("ANSWER_QUOTE_TOO_LONG")
                for paragraph_index, text in enumerate(bodies):
                    start = 0
                    while True:
                        offset = text.find(quote, start)
                        if offset < 0:
                            break
                        matches.append(dict(paragraph_index=paragraph_index, start=offset, end=offset + len(quote)))
                        start = offset + 1
                if len(matches) != 1:
                    errors.append("ANSWER_QUOTE_NOT_UNIQUE_IN_DISPLAYED_BODY")
            elif current.get("result") == "met":
                errors.append("MET_POINT_REQUIRES_DISPLAYED_BODY_QUOTE")
            if errors:
                issues.extend(dict(group=group, index=current.get(index_key), code=code, answer_quote=quote) for code in errors)
            current.update(answer_quote_verified=not errors, answer_quote_match_count=len(matches),
                           answer_quote_position=matches[0] if len(matches) == 1 else None,
                           effective_result="not_met" if errors else current.get("result"))
            values.append(current)
        checked[group] = values
    for index, claim in enumerate(judgment.get("unsupported_claims", [])):
        if not isinstance(claim, str) or not claim or not any(claim in body for body in bodies):
            issues.append(dict(group="unsupported_claims", index=index, code="UNSUPPORTED_CLAIM_NOT_IN_DISPLAYED_BODY", answer_quote=claim))
    checked.update(judge_contract=BODY_QUOTE_CONTRACT, judge_integrity_hold=bool(issues), judge_integrity_issues=issues)
    return checked
