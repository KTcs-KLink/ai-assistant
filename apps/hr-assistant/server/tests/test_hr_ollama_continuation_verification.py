"""Focused offline evidence tests for the low-batch continuation profile."""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import verify_hr_ollama_continuation as verifier


def receipt_fixture(value=None, *, system="instructions", payload=None, schema=None, phase="answer"):
    value = value if value is not None else {"ok": True}
    payload = payload if payload is not None else {"question": "질문"}
    schema = schema or dict(type="object", properties={"ok": dict(type="boolean")}, required=["ok"], additionalProperties=False)
    maximum = 1400 if phase == "answer" else 768
    prompt = verifier.transport.OllamaClient.prompt(system, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    options = dict(num_ctx=16384, num_predict=maximum, num_gpu=0, num_thread=4,
        temperature=0, seed=42, presence_penalty=0, num_batch=32)
    wire = dict(model=verifier.transport.MODEL, prompt=prompt, raw=True, stream=False, think=False,
        format=schema, keep_alive="30m", options=options)
    return dict(id="local1", provider="ollama", endpoint=verifier.transport.BASE + "/api/generate",
        model=verifier.transport.MODEL, model_digest=verifier.transport.DIGEST, phase=phase,
        request_sha256=verifier.text_sha(prompt), schema_sha256=verifier.text_sha(json.dumps(schema, sort_keys=True)),
        preflight_input_tokens=10, context_tokens=16384, max_output_tokens=maximum,
        cloud_fallback=False, openai_api_calls=0, input_truncated=False, input_complete=True,
        human_approved=False, serving_profile=verifier.LOW_BATCH_PROFILE,
        base_serving_profile=verifier.transport.SERVING_PROFILE, num_batch=32, num_gpu=0, host_prompt_cache_mib=0,
        request_attempted=True, status="completed", done=True, done_reason="stop", prompt_eval_count=10,
        eval_count=20, tokenizer_count_verified=True, token_usage_known=True, token_usage_unknown=False,
        response_text=json.dumps(value, ensure_ascii=False), wire_request=wire,
        wire_request_sha256=hashlib.sha256(json.dumps(wire, ensure_ascii=False).encode()).hexdigest(),
        request_options_sha256=verifier.value_sha(options))


def compact_fixture():
    displayed = dict(status="answered", paragraphs=[dict(text="휴가는 10일입니다.", citations=[dict(source_id="source1", quote="원문")])],
        missing_information=[], notice="공개 참고자료", company="KEPCO", ktcs_applicable=False)
    case = dict(case_id="case1", question="휴가는 며칠인가요?", expected_action="answer", evidence=[],
        answer_rubric=dict(required_points=["10일"], must_not_claim=["자동승인"]), _compact_expected_additions=[])
    by_id = {"source1": dict(document_title="규정", heading_path="휴가", text="휴가는 10일이다.")}
    payload = verifier.compact.build_payload(case, displayed, ["source1"], by_id, [])
    raw = dict(v="COMPLETE", p={"p0": dict(r="met", b="B0", c="S")},
        f={"f0": dict(v=False, b="NONE", c="N")}, a={}, fs=True, cp=True, ws=False, rv=True, u=[])
    schema = verifier.compact.compact_schema(payload)
    receipt = receipt_fixture(raw, system=verifier.compact.COMPACT_REQUEST_SYSTEM, payload=payload, schema=schema, phase="answer_judgment")
    judgment, proof = verifier.compact.expand_compact(raw, payload, displayed)
    record = dict(case_id="case1", judge_driver_profile=verifier.PROFILE, judge_contract=verifier.BODY_QUOTE_CONTRACT,
        human_approved=False, independent_model=False, input_payload=payload, input_sha256=verifier.value_sha(payload),
        answer_sha256=verifier.value_sha(displayed), model_called=True,
        receipt={k: v for k, v in receipt.items() if k != "response_text"}, raw_judgment=raw,
        compact_expansion_proof=proof, judgment=judgment, judge_integrity_hold=judgment["judge_integrity_hold"], error=None)
    return record, displayed, case, payload, receipt


def test_actual_native_wire_and_closed_receipt_are_validated():
    receipt = receipt_fixture()
    assert verifier.receipt_issues(receipt, expected_prompt=receipt["wire_request"]["prompt"], expected_schema=receipt["wire_request"]["format"], phase="answer") == []


@pytest.mark.parametrize("field,value,code", [
    ("serving_profile", "cpu-only-host-cache-zero-20261112", "LOW_BATCH_SERVING_PROFILE_INVALID"),
    ("num_batch", 512, "LOW_BATCH_SIZE_INVALID"),
    ("model_digest", "other", "PROVIDER_MODEL_IDENTITY_MISMATCH"),
    ("status", "request_started", "NEW_LOCAL_REQUEST_NOT_COMPLETED"),
    ("openai_api_calls", 1, "RECEIPT_BOUNDARY_OPENAI_API_CALLS"),
    ("token_usage_unknown", True, "NEW_LOCAL_USAGE_NOT_KNOWN"),
])
def test_new_receipt_fails_closed_for_old_profile_other_model_unclosed_attempt_or_cloud(field, value, code):
    receipt = receipt_fixture()
    receipt[field] = value
    assert code in verifier.receipt_issues(receipt)


def test_rehashing_a_changed_wire_cannot_hide_large_batch_gpu_or_shortened_context():
    for key, value in (("num_batch", 512), ("num_gpu", 1), ("num_ctx", 8192)):
        receipt = receipt_fixture()
        receipt["wire_request"]["options"][key] = value
        receipt["wire_request_sha256"] = hashlib.sha256(json.dumps(receipt["wire_request"], ensure_ascii=False).encode()).hexdigest()
        receipt["request_options_sha256"] = verifier.value_sha(receipt["wire_request"]["options"])
        assert "LOW_BATCH_NATIVE_OPTIONS_INVALID" in verifier.receipt_issues(receipt)


def test_answer_and_judge_keep_their_separate_frozen_output_budgets():
    receipt = receipt_fixture(phase="answer_judgment")
    assert verifier.receipt_issues(receipt) == []
    receipt["max_output_tokens"] = 1400
    assert "LOW_BATCH_PHASE_OUTPUT_BUDGET_INVALID" in verifier.receipt_issues(receipt)


def test_exact_prompt_binding_prevents_question_or_source_text_tamper():
    receipt = receipt_fixture()
    assert "LOW_BATCH_PROMPT_DIFFERS_FROM_RECOMPUTED_INPUT" in verifier.receipt_issues(receipt, expected_prompt="different")
    receipt["wire_request"]["prompt"] += "changed"
    assert "LOW_BATCH_WIRE_HASH_INVALID" in verifier.receipt_issues(receipt)


def test_compact_raw_receipt_and_body_expansion_proof_are_recomputed():
    record, displayed, case, payload, receipt = compact_fixture()
    assert verifier.compact_record_issues(record, displayed, case, payload, receipt) == []
    record["compact_expansion_proof"]["refs"][0]["answer_quote"] = "원문에만 있는 조건"
    assert "COMPACT_EXPANSION_PROOF_MISMATCH" in verifier.compact_record_issues(record, displayed, case, payload, receipt)


def test_compact_candidate_citation_text_and_forged_raw_result_cannot_count_as_body():
    record, displayed, case, payload, receipt = compact_fixture()
    record["input_payload"] = deepcopy(payload)
    record["input_payload"]["candidate_displayed"]["paragraphs"][0]["citations"] = ["원문"]
    assert "COMPACT_CANDIDATE_CITATION_LEAK" in verifier.compact_record_issues(record, displayed, case, payload, receipt)
    record["raw_judgment"]["v"] = "INCOMPLETE"
    assert "COMPACT_RAW_PROVIDER_RECEIPT_MISMATCH" in verifier.compact_record_issues(record, displayed, case, payload, receipt)


def test_historical_local_length_hold_exception_never_accepts_new_local_or_api_failure():
    answer = dict(error=None, response=dict(status="needs_review", paragraphs=[], validation="LOCAL_PROVIDER_OR_SCHEMA_ERROR"))
    receipt = dict(provider="ollama", phase="answer", status="error", safe_error_type="LocalModelError",
        safe_error_code="LOCAL_OUTPUT_INCOMPLETE", request_attempted=True, done=True, done_reason="length")
    assert verifier.inherited_empty_provider_hold(answer, receipt, original_bytes_verified=True)
    assert not verifier.inherited_empty_provider_hold(answer, receipt, original_bytes_verified=False)
    receipt["provider"] = "openai"
    assert not verifier.inherited_empty_provider_hold(answer, receipt, original_bytes_verified=True)


def test_empty_body_requires_deterministic_incomplete_without_a_model_receipt():
    record, displayed, case, payload, _ = compact_fixture()
    displayed["paragraphs"] = []
    payload = verifier.compact.build_payload(case, displayed, [], {}, [])
    judgment = verifier.compact.empty_judgment(payload, displayed)
    record.update(input_payload=payload, input_sha256=verifier.value_sha(payload), answer_sha256=verifier.value_sha(displayed),
        judgment=judgment, judge_integrity_hold=False, model_called=False, receipt=None, raw_judgment=None, compact_expansion_proof=None)
    assert verifier.compact_record_issues(record, displayed, case, payload, None) == []
    record["model_called"] = True
    assert "COMPACT_EMPTY_BODY_MODEL_CALLED" in verifier.compact_record_issues(record, displayed, case, payload, None)


def historical_api_fixture():
    request = dict(model="gpt-6-luna", instructions="instructions",
        input=[dict(role="user", content=[dict(type="input_text", text='{"question":"질문"}')])],
        text=dict(format=dict(type="json_schema", strict=True, schema=dict(type="object", properties={"ok": dict(type="boolean")}, required=["ok"], additionalProperties=False))))
    usage = dict(input_tokens=10, output_tokens=10)
    response = dict(id="resp1", model="gpt-6-luna", status="completed", usage=usage,
        output=[dict(type="message", content=[dict(type="output_text", text='{"ok":true}')])])
    started = dict(id="api1", provider="openai", endpoint="https://api.openai.com/v1/responses", phase="answer",
        case_id="case1", model_requested="gpt-6-luna", request=request, status="request_started", started_at="2026-11-13",
        request_sha256=verifier.value_sha(request))
    receipt = deepcopy(started)
    receipt.update(status="completed", human_approved=False, input_complete=True, input_truncated=False,
        system_sha256=verifier.text_sha(request["instructions"]), input_sha256=verifier.value_sha(request["input"]),
        payload_sha256=verifier.text_sha(request["input"][0]["content"][0]["text"]),
        schema_sha256=verifier.value_sha(request["text"]["format"]["schema"]), raw_response=response,
        response_id="resp1", model_reported="gpt-6-luna", response_text='{"ok":true}', usage=usage, token_usage_known=True)
    return receipt, started


def test_completed_historical_api_answer_requires_its_original_started_intent_and_raw_output():
    receipt, started = historical_api_fixture()
    assert verifier.historical_api_issues(receipt, started) == []
    receipt["response_text"] = '{"ok":false}'
    assert "HISTORICAL_API_RAW_RESPONSE_INVALID" in verifier.historical_api_issues(receipt, started)
    receipt, started = historical_api_fixture()
    started["request_sha256"] = "changed"
    assert "HISTORICAL_API_STARTED_INTENT_INVALID" in verifier.historical_api_issues(receipt, started)


def test_canceled_historical_api_intent_cannot_satisfy_a_completed_answer_receipt():
    receipt, started = historical_api_fixture()
    receipt.update(status="request_started", token_usage_known=False)
    issues = verifier.historical_api_issues(receipt, started)
    assert "HISTORICAL_API_COMPLETED_IDENTITY_INVALID" in issues
    assert "HISTORICAL_API_KNOWN_USAGE_INVALID" in issues


@pytest.mark.parametrize("kind", ["length", "json"])
def test_closed_new_local_output_hold_keeps_raw_failure_and_requires_empty_display(kind):
    receipt = receipt_fixture()
    receipt.update(status="error", response_text='{"ok":', tokenizer_count_verified=False,
        safe_error_type="LocalModelError" if kind == "length" else "JSONDecodeError",
        safe_error_code="LOCAL_OUTPUT_INCOMPLETE" if kind == "length" else "LOCAL_TRANSPORT_OR_SCHEMA_ERROR",
        done_reason="length" if kind == "length" else "stop")
    answer = dict(generation_origin="ollama_low_batch32", error=None,
        response=dict(status="needs_review", paragraphs=[], validation="LOCAL_PROVIDER_OR_SCHEMA_ERROR"))
    assert verifier.new_empty_output_hold(answer, receipt)
    assert verifier.receipt_issues(receipt, allow_closed_answer_hold=True) == []
    assert "NEW_LOCAL_REQUEST_NOT_COMPLETED" in verifier.receipt_issues(receipt)
    assert receipt["status"] == "error"
    answer["response"]["paragraphs"] = [{"text": "본문"}]
    assert not verifier.new_empty_output_hold(answer, receipt)


def test_closed_hold_exception_never_allows_transport_unknown_or_judge_failure():
    receipt = receipt_fixture()
    receipt.update(status="error", safe_error_type="URLError", safe_error_code="LOCAL_TRANSPORT_OR_SCHEMA_ERROR")
    assert not verifier.closed_output_hold(receipt)
    assert "NEW_LOCAL_REQUEST_NOT_COMPLETED" in verifier.receipt_issues(receipt, allow_closed_answer_hold=True)
    receipt.update(phase="answer_judgment", safe_error_type="LocalModelError", safe_error_code="LOCAL_OUTPUT_INCOMPLETE", done_reason="length")
    assert not verifier.closed_output_hold(receipt)
    receipt.update(phase="answer", status="request_started", token_usage_known=False, token_usage_unknown=True)
    assert not verifier.closed_output_hold(receipt)


def permission_recovery_fixture(tmp_path):
    from server.hr_ollama import INSTRUCTIONS
    cid, rid = verifier.PERMISSION_RECOVERY_CASE, verifier.PERMISSION_RECOVERY_RECEIPT
    payload = dict(sources=[], question="평정 전 절차는 무엇인가요?")
    receipt = receipt_fixture(system=INSTRUCTIONS, payload=payload)
    receipt.update(id=rid, status="error", safe_error_type="PermissionError",
        safe_error_code="LOCAL_TRANSPORT_OR_SCHEMA_ERROR", token_usage_known=False, token_usage_unknown=True)
    for key in ("done", "done_reason", "prompt_eval_count", "eval_count", "response_text", "tokenizer_count_verified"):
        receipt.pop(key, None)
    receipt_path = tmp_path / "receipts" / (rid + ".json")
    receipt_path.parent.mkdir()
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    safe_receipt = {k: v for k, v in receipt.items() if k != "wire_request"}
    response = dict(status="execution_error", paragraphs=[], provider_calls=[safe_receipt])
    generation_sha = "a" * 64
    prior = dict(case_id=cid, generation_origin="ollama_low_batch32", protocol_sha256=generation_sha,
        question=payload["question"], question_sha256=verifier.text_sha(payload["question"]),
        error=dict(type="PermissionError", code="LOCAL_EXECUTION_ERROR"), response=response,
        response_sha256=verifier.value_sha(response), provider_receipt_ids=[rid], model_called=True,
        input_payload=payload, input_sha256=verifier.value_sha(payload), schema_sha256=verifier.value_sha(receipt["wire_request"]["format"]))
    folder = tmp_path / "runtime/manual-recoveries/answers" / cid
    folder.mkdir(parents=True)
    archive = folder / "failed-checkpoint.json"
    archive.write_text(json.dumps(prior), encoding="utf-8")
    answers = tmp_path / "answers"
    answers.mkdir()
    preserved = {}
    for number in range(759):
        identity = "KEPCO-HR-TEST-" + str(number).zfill(4)
        result = dict(case_id=identity, error=None, response=dict(status="needs_review", paragraphs=[]))
        result["response_sha256"] = verifier.value_sha(result["response"])
        path = answers / (identity + ".json")
        path.write_text(json.dumps(result), encoding="utf-8")
        preserved[path.relative_to(tmp_path).as_posix()] = verifier.file_sha(path)
    marker = dict(schema="klink.hr.local-fs-recovery.v1", phase="answers", case_id=cid, attempt=1,
        error_type="PermissionError", prior_checkpoint_path=archive.relative_to(tmp_path).as_posix(),
        prior_checkpoint_sha256=verifier.file_sha(archive),
        prior_receipt_files={receipt_path.relative_to(tmp_path).as_posix(): verifier.file_sha(receipt_path)},
        preserved_successful_answer_files=preserved, request_completion_unknown=True,
        unknown_usage_assumed_zero=False, no_http_auto_retry=True)
    marker_path = folder / "attempt1.json"
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    return marker_path, marker, {rid: receipt}, {cid: dict(question=payload["question"])}, generation_sha


def test_permission_archive_preserves_unknown_attempt_and_requires_a_distinct_final_receipt(tmp_path):
    _, _, receipts, gold, generation_sha = permission_recovery_fixture(tmp_path)
    result = verifier.audit_permission_recoveries(tmp_path, receipts, gold, generation_sha)
    assert result["issues"] == []
    assert result["archived_receipts"] == {verifier.PERMISSION_RECOVERY_RECEIPT: verifier.PERMISSION_RECOVERY_CASE}
    assert receipts[verifier.PERMISSION_RECOVERY_RECEIPT]["token_usage_unknown"] is True
    assert "PERMISSION_RECOVERY_DISTINCT_FINAL_CASE_RESULT_REQUIRED" in verifier.recovery_final_issues(result["archived_receipts"], {}, receipts)
    final = dict(error=None, response=dict(provider_calls=[{"id": "new-local-receipt"}]))
    closed = dict(id="new-local-receipt", status="completed")
    assert verifier.recovery_final_issues(result["archived_receipts"], {verifier.PERMISSION_RECOVERY_CASE: final}, dict(receipts, **{"new-local-receipt": closed})) == []
    final["response"]["provider_calls"] = [{"id": verifier.PERMISSION_RECOVERY_RECEIPT}]
    assert "PERMISSION_RECOVERY_DISTINCT_FINAL_CASE_RESULT_REQUIRED" in verifier.recovery_final_issues(result["archived_receipts"], {verifier.PERMISSION_RECOVERY_CASE: final}, receipts)


def test_permission_archive_rejects_missing_bytes_hash_tamper_changed_success_and_second_marker(tmp_path):
    marker_path, marker, receipts, gold, generation_sha = permission_recovery_fixture(tmp_path)
    def check(code):
        result = verifier.audit_permission_recoveries(tmp_path, receipts, gold, generation_sha)
        assert code in result["issues"]
        assert result["archived_receipts"] == {}
    marker["prior_checkpoint_sha256"] = "changed"
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    check("PERMISSION_RECOVERY_ARCHIVE_BYTES_CHANGED")
    archive = tmp_path / marker["prior_checkpoint_path"]
    marker["prior_checkpoint_sha256"] = verifier.file_sha(archive)
    marker_path.write_text(json.dumps(marker), encoding="utf-8")
    success = tmp_path / next(iter(marker["preserved_successful_answer_files"]))
    original = success.read_bytes()
    success.write_bytes(b"changed")
    check("PERMISSION_RECOVERY_PRESERVED_SUCCESS_CHANGED")
    success.write_bytes(original)
    archived_bytes = archive.read_bytes()
    archive.unlink()
    check("PERMISSION_RECOVERY_AUTHENTICATION_FileNotFoundError")
    archive.write_bytes(archived_bytes)
    second = marker_path.with_name("attempt2.json")
    second.write_text(json.dumps(dict(marker, attempt=2)), encoding="utf-8")
    check("REPEATED_OR_MULTIPLE_PERMISSION_RECOVERY_MARKERS")
