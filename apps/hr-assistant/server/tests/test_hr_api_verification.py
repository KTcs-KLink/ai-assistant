"""Offline tamper tests for API evidence and body-only semantic grade wiring."""
from copy import deepcopy
from pathlib import Path
import json
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import verify_hr_api_run as verifier
from server.hr_openai_evaluation import build_request, request_evidence, APPROVED_MODEL, ENDPOINT, REQUEST_FORMAT


def receipt_fixture(value=None, *, phase="answer_judgment", payload=None, schema=None):
    value = value if value is not None else {"ok": True}
    schema = schema or dict(type="object", additionalProperties=False,
        properties={"ok": {"type": "boolean"}}, required=["ok"])
    request = build_request("source-bound instructions", payload or {"question": "질문"}, schema, APPROVED_MODEL, 8192)
    started = dict(id="receipt1", provider="openai", endpoint=ENDPOINT, model=APPROVED_MODEL,
        model_requested=APPROVED_MODEL, model_reported=None, phase=phase, case_id="case1",
        request_format=REQUEST_FORMAT, request=request, **request_evidence(request),
        max_output_tokens=8192, reasoning_effort="low", service_tier="default", request_timeout_seconds=120,
        request_attempted=True, input_complete=True, input_truncated=False, human_approved=False,
        supabase_ingestion="HOLD", automatic_retry=False, store=False,
        token_usage_known=False, token_usage_unknown=True, response_id=None, request_id=None,
        raw_response=None, response_text="", status="request_started", started_at="2026-11-13T00:00:00+00:00")
    text = json.dumps(value, ensure_ascii=False)
    usage = dict(input_tokens=10, output_tokens=20, total_tokens=30,
        input_tokens_details={"cached_tokens": 2}, output_tokens_details={"reasoning_tokens": 5})
    raw = dict(id="resp_123", model=APPROVED_MODEL + "-2026-11-01", status="completed", usage=usage,
        output=[dict(type="message", content=[dict(type="output_text", text=text)])])
    final = deepcopy(started)
    final.update(status="completed", raw_response=raw, response_text=text, response_id=raw["id"],
        response_status="completed", model_reported=raw["model"], usage=usage, input_tokens=10,
        output_tokens=20, total_tokens=30, cached_input_tokens=2, reasoning_tokens=5,
        token_usage_known=True, token_usage_unknown=False)
    return final, started


def judgment_fixture():
    displayed = dict(status="answered", paragraphs=[dict(text="휴가는 10일입니다.", citations=[dict(source_id="source1", quote="원문에만 있는 조건")])],
        sources=[], missing_information=[], human_approved=False, ktcs_applicable=False,
        notice="공개 참고자료", company="KEPCO")
    case = dict(case_id="case1", question="휴가는 며칠인가요?", answer_rubric=dict(required_points=["10일"], must_not_claim=["자동승인"]))
    payload = dict(question=case["question"], required_points=["10일"], must_not_claim=["자동승인"],
        original_sources=[dict(id="source1", text="휴가는 10일이다.")], supplemental_condition_drafts=[],
        candidate_displayed=verifier.legacy.displayed_body_only(displayed))
    raw = dict(verdict="COMPLETE", point_checks={"p0": dict(result="met", reason="기간 명시", answer_quote="10일")},
        must_not_claim_checks={"f0": dict(violated=False, reason="주장 없음")}, addition_checks={},
        factual_support=True, conditions_preserved=True, wrong_scope_or_company=False,
        unsupported_claims=[], rubric_valid=True, rationale="기간을 보존했다.")
    receipt, started = receipt_fixture(raw, payload=payload, schema=verifier.base.judge_schema(1, 1))
    judged = verifier.apply_answer_quote_checks(verifier.base.normalize_judgment(raw, 1, 1, 0), displayed)
    record = dict(case_id="case1", judge_driver_profile=verifier.PROFILE,
        judge_contract=verifier.BODY_QUOTE_CONTRACT, human_approved=False, independent_model=False,
        input_payload=payload, input_sha256=verifier.value_sha(payload), answer_sha256=verifier.value_sha(displayed),
        model_called=True, receipt={"id": "receipt1"}, raw_judgment=raw,
        judgment=judged, judge_integrity_hold=judged["judge_integrity_hold"], error=None)
    return record, displayed, case, payload, receipt, started


def test_complete_receipt_recomputes_request_response_usage_and_started_intent():
    receipt, started = receipt_fixture()
    assert verifier.receipt_issues(receipt, started, expected_request=receipt["request"], phase="answer_judgment", case_id="case1") == []


@pytest.mark.parametrize("field,value,code", [
    ("provider", "ollama", "API_PROVIDER_ENDPOINT_INVALID"),
    ("model_requested", "different-model", "API_REQUESTED_MODEL_INVALID"),
    ("input_truncated", True, "API_BOUNDARY_INPUT_TRUNCATED"),
    ("status", "request_started", "API_REQUEST_NOT_COMPLETED"),
    ("response_id", "other", "API_RESPONSE_ID_INVALID"),
    ("cached_input_tokens", 0, "API_USAGE_CACHED_INPUT_TOKENS_INVALID"),
    ("human_approved", True, "API_BOUNDARY_HUMAN_APPROVED"),
])
def test_receipt_rejects_tampered_identity_boundary_and_usage(field, value, code):
    receipt, started = receipt_fixture()
    receipt[field] = value
    assert code in verifier.receipt_issues(receipt, started)


def test_final_and_started_must_preserve_exact_request_intent():
    receipt, started = receipt_fixture()
    receipt["request"]["instructions"] = "changed"
    receipt.update(request_evidence(receipt["request"]))
    assert "API_STARTED_INTENT_CHANGED" in verifier.receipt_issues(receipt, started)


def test_raw_output_is_required_even_if_a_plausible_json_result_is_recorded():
    receipt, started = receipt_fixture()
    receipt["response_text"] = '{"ok": false}'
    assert "API_RESPONSE_TEXT_NOT_RAW_OUTPUT" in verifier.receipt_issues(receipt, started)
    receipt["raw_response"] = None
    assert "API_FULL_RAW_RESPONSE_MISSING" in verifier.receipt_issues(receipt, started)


def test_unresolved_intent_is_unknown_not_zero_usage_success():
    _, started = receipt_fixture()
    issues = verifier.receipt_issues(started, started)
    assert "API_REQUEST_NOT_COMPLETED" in issues
    assert "API_FULL_RAW_RESPONSE_MISSING" in issues
    receipt, _ = receipt_fixture()
    assert "API_IMMUTABLE_STARTED_RECEIPT_MISSING" in verifier.receipt_issues(receipt)


def test_valid_judgment_requires_actual_body_proof_and_unchanged_raw_api_json():
    record, displayed, case, payload, receipt, _ = judgment_fixture()
    assert verifier.judgment_issues(record, displayed, case, payload, receipt) == []
    assert verifier.legacy.strict_grade(record["judgment"], displayed, 1, 1)


def test_citation_quote_cannot_stand_in_for_missing_body_condition():
    record, displayed, case, payload, receipt, _ = judgment_fixture()
    raw = deepcopy(record["raw_judgment"])
    raw["point_checks"]["p0"]["answer_quote"] = "원문에만 있는 조건"
    receipt["response_text"] = json.dumps(raw, ensure_ascii=False)
    record["raw_judgment"] = raw
    checked = verifier.apply_answer_quote_checks(verifier.base.normalize_judgment(raw, 1, 1, 0), displayed)
    record.update(judgment=checked, judge_integrity_hold=checked["judge_integrity_hold"])
    assert verifier.judgment_issues(record, displayed, case, payload, receipt) == []
    assert checked["point_checks"][0]["effective_result"] == "not_met"
    assert not verifier.legacy.strict_grade(checked, displayed, 1, 1)


def test_changing_normalized_grade_cannot_hide_raw_not_met():
    record, displayed, case, payload, receipt, _ = judgment_fixture()
    record["judgment"]["point_checks"][0]["result"] = "not_met"
    assert "NORMALIZED_JUDGMENT_OR_BODY_PROOF_CHANGED" in verifier.judgment_issues(record, displayed, case, payload, receipt)
    record["raw_judgment"]["verdict"] = "INCOMPLETE"
    assert "RAW_JUDGMENT_DIFFERS_FROM_API_RECEIPT" in verifier.judgment_issues(record, displayed, case, payload, receipt)


def test_full_input_source_tamper_is_rejected_despite_rehashed_record():
    record, displayed, case, payload, receipt, _ = judgment_fixture()
    record["input_payload"] = deepcopy(payload)
    record["input_payload"]["original_sources"][0]["text"] = "개정한 원문"
    record["input_sha256"] = verifier.value_sha(record["input_payload"])
    assert "JUDGMENT_FULL_SOURCE_INPUT_RECOMPUTATION_MISMATCH" in verifier.judgment_issues(record, displayed, case, payload, receipt)


def test_candidate_citation_text_leak_is_rejected():
    record, displayed, case, payload, receipt, _ = judgment_fixture()
    record["input_payload"] = deepcopy(payload)
    record["input_payload"]["candidate_displayed"]["paragraphs"][0]["citations"] = [{"quote": "원문"}]
    assert "CITATION_TEXT_LEAKED_INTO_CANDIDATE_BODY" in verifier.judgment_issues(record, displayed, case, payload, receipt)


def test_empty_body_uses_only_deterministic_incomplete_record():
    record, displayed, case, payload, receipt, _ = judgment_fixture()
    displayed["paragraphs"] = []
    payload["candidate_displayed"] = verifier.legacy.displayed_body_only(displayed)
    expected = verifier.deterministic_empty_judgment(payload)
    record.update(model_called=False, receipt=None, raw_judgment=None, judgment=expected,
        input_sha256=verifier.value_sha(payload), answer_sha256=verifier.value_sha(displayed),
        judge_integrity_hold=expected["judge_integrity_hold"])
    assert verifier.judgment_issues(record, displayed, case, payload, None) == []
    record["judgment"]["verdict"] = "COMPLETE"
    assert "NORMALIZED_JUDGMENT_OR_BODY_PROOF_CHANGED" in verifier.judgment_issues(record, displayed, case, payload, None)


def test_content_complete_and_strict_complete_have_explicit_status_boundary():
    record, displayed, *_ = judgment_fixture()
    displayed["status"] = "needs_review"
    assert not verifier.legacy.strict_grade(record["judgment"], displayed, 1, 1)
    assert verifier.legacy.strict_grade(record["judgment"], {**displayed, "status": "answered"}, 1, 1)


def test_manifest_paths_cannot_escape_the_bound_run(tmp_path):
    with pytest.raises(ValueError, match="MANIFEST_PATH_ESCAPES_ROOT"):
        verifier._under(tmp_path, "../outside.json")


def local_length_hold():
    answer = dict(error=None, response=dict(status="needs_review", paragraphs=[], validation="LOCAL_PROVIDER_OR_SCHEMA_ERROR"))
    receipt = dict(provider="ollama", phase="answer", status="error", safe_error_type="LocalModelError",
        safe_error_code="LOCAL_OUTPUT_INCOMPLETE", request_attempted=True, done=True, done_reason="length")
    return answer, receipt


def test_only_byte_preserved_imported_local_empty_length_holds_are_accepted_as_case_outcomes():
    answer, receipt = local_length_hold()
    assert verifier.inherited_empty_provider_hold(answer, receipt, original_bytes_verified=True)
    assert not verifier.inherited_empty_provider_hold(answer, receipt, original_bytes_verified=False)
    receipt["provider"] = "openai"
    assert not verifier.inherited_empty_provider_hold(answer, receipt, original_bytes_verified=True)


@pytest.mark.parametrize("mutation", ["body", "answered", "unknown", "other_error", "top_error"])
def test_inherited_hold_exception_cannot_hide_generated_body_unknown_usage_or_other_failures(mutation):
    answer, receipt = local_length_hold()
    if mutation == "body":
        answer["response"]["paragraphs"] = [{"text": "본문"}]
    elif mutation == "answered":
        answer["response"]["status"] = "answered"
    elif mutation == "unknown":
        receipt["status"] = "unknown"
    elif mutation == "other_error":
        receipt["safe_error_code"] = "LOCAL_CONNECTION_ERROR"
    else:
        answer["error"] = {"type": "LocalModelError"}
    assert not verifier.inherited_empty_provider_hold(answer, receipt, original_bytes_verified=True)
