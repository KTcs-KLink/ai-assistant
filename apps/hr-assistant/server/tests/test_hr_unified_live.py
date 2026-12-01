"""Mechanical live-report checks must not certify semantics or hide receipts."""
import importlib.util
from pathlib import Path


SPEC = importlib.util.spec_from_file_location("unified_live", Path(__file__).resolve().parents[2] / "scripts/verify_hr_unified_live.py")
live = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(live)


def fixture():
    text = "정기 지급일은 휴일이면 그 전일로 한다."
    source = dict(id="R1", text=text, sha256=live.text_sha(text), version="K1:v1", title="시험 규정", section="제1조")
    active = {"R1": dict(text_sha256=source["sha256"], file_version_key=source["version"])}
    result = dict(status="answered", company="KEPCO", ktcs_applicable=False, employee_data_sent=False, human_approved=False,
        sources=[source], paragraphs=[dict(text="휴일에는 전일에 지급합니다.", citations=[dict(source_id="R1", quote=text)])])
    return source, active, result


def test_current_source_version_is_verified_and_quote_match_is_not_semantic_approval():
    source, active, result = fixture()
    audit = live.audit_answer(result, active, {"R1": source})
    assert not audit["mechanical_errors"]
    assert audit["semantic_accuracy_certified"] is False
    changed = dict(source, version="K1:v2")
    assert "REOPENED_SOURCE_VERSION_OR_TEXT_MISMATCH" in live.audit_answer(result, active, {"R1": changed})["mechanical_errors"]


def test_quote_outside_source_and_held_id_are_reported():
    source, _, result = fixture()
    result["paragraphs"][0]["citations"][0]["quote"] = "규정에 없는 수당"
    issues = live.audit_answer(result, {}, {"R1": source})["mechanical_errors"]
    assert "SOURCE_OUTSIDE_ACTIVE_ALLOWLIST" in issues
    assert "PARAGRAPH_CITATION_NOT_EXACT_ALLOWED_SOURCE" in issues


def test_missing_provider_receipt_is_not_counted_as_a_response():
    results = [dict(response=dict(provider_calls=[dict(phase="draft", token_count=99, usage=None)]))]
    count = live.call_totals(results)
    assert count["provider_call_records"] == 1
    assert count["provider_generation_responses_with_receipt"] == 0
    assert count["query_embedding_requests"] == "NOT_COUNTED_BY_THIS_API_REPORT"


def test_session_or_key_fields_are_not_preserved():
    assert live.safe(dict(access_token="private", token_count=7, nested=dict(password="private"))) == dict(token_count=7, nested={})


def test_followup_selects_only_the_failed_topic_and_preserves_the_original_cohort():
    selected = live.select_cases(["HR-LIVE-APPRAISAL"])
    assert len(selected) == 1 and selected[0]["id"] == "HR-LIVE-APPRAISAL"
    assert len(live.COHORT) == 9
