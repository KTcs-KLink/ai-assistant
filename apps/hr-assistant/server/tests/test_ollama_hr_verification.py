"""Offline integrity regressions; no provider, environment or model is invoked."""
import copy
import importlib.util
import json
from pathlib import Path


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parents[2] / "scripts" / filename)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


verify = module("verify_ollama_hr_run_test", "verify_ollama_hr_run.py")
preserve = module("hr_ollama_preservation_test", "hr_ollama_preservation.py")


def receipt():
    return dict(id="R1", provider="ollama", endpoint="http://127.0.0.1:11536/api/generate",
                model=verify.MODEL, model_digest=verify.MODEL_DIGEST, phase="draft", request_sha256="a" * 64,
                cloud_fallback=False, openai_api_calls=0, input_truncated=False, input_complete=True,
                serving_profile="cpu-only-host-cache-zero-20261112", num_gpu=0, host_prompt_cache_mib=0,
                human_approved=False, preflight_input_tokens=100, context_tokens=16384, max_output_tokens=1000,
                request_attempted=True, status="completed", done=True, done_reason="stop",
                prompt_eval_count=100, eval_count=10, tokenizer_count_verified=True)


def grade():
    return dict(verdict="COMPLETE", factual_support=True, conditions_preserved=True,
                wrong_scope_or_company=False, unsupported_claims=[], rubric_valid=True,
                point_checks=[dict(point_index=0, result="met", reason="source supports the point")],
                must_not_claim_checks=[dict(constraint_index=0, violated=False, reason="no forbidden claim")])


def test_raw_complete_does_not_override_missing_condition_or_withheld_display():
    displayed = dict(status="answered", paragraphs=[dict(text="a")])
    assert verify.strict_grade(grade(), displayed, 1, 1)
    for field, value in [("conditions_preserved", False), ("factual_support", False),
                         ("wrong_scope_or_company", True), ("unsupported_claims", ["unproven"]),
                         ("rubric_valid", False)]:
        changed = {**grade(), field: value}
        assert not verify.strict_grade(changed, displayed, 1, 1)
    missing = grade()
    missing["point_checks"][0]["result"] = "not_met"
    assert not verify.strict_grade(missing, displayed, 1, 1)
    violated = grade()
    violated["must_not_claim_checks"][0]["violated"] = True
    assert not verify.strict_grade(violated, displayed, 1, 1)
    assert not verify.strict_grade(grade(), dict(status="needs_review", paragraphs=[]), 1, 1)


def test_receipts_fail_closed_for_cloud_identity_context_or_truncation():
    assert verify.receipt_issues(receipt()) == []
    for field, value, expected in [
        ("endpoint", "https://api.openai.com/v1/responses", "NON_LOOPBACK_GENERATION_ENDPOINT"),
        ("model_digest", "b" * 64, "PROVIDER_MODEL_IDENTITY_MISMATCH"),
        ("input_truncated", True, "RECEIPT_BOUNDARY_INPUT_TRUNCATED"),
        ("prompt_eval_count", 50, "ACTUAL_PROMPT_TOKEN_COUNT_MISMATCH"),
        ("done_reason", "length", "INCOMPLETE_OUTPUT_MARKED_COMPLETED"),
        ("context_tokens", 1000, "CONTEXT_BUDGET_EXCEEDED")]:
        assert expected in verify.receipt_issues({**receipt(), field: value})
    assert not verify.receipt_issues({**receipt(), "status": "input_limit", "request_attempted": False,
                                      "context_tokens": 1000})


def test_historical_gpu_receipts_cannot_satisfy_cpu_evaluation():
    prior = {**receipt(), "endpoint": "http://127.0.0.1:11434/api/generate"}
    assert "NON_LOOPBACK_GENERATION_ENDPOINT" in verify.receipt_issues(prior)
    assert verify.receipt_issues(prior, profile="historical_gpu") == []
    assert "NON_LOOPBACK_GENERATION_ENDPOINT" in verify.receipt_issues(receipt(), profile="historical_gpu")
    assert "CPU_SERVING_PROFILE_MISMATCH" in verify.receipt_issues({**receipt(), "num_gpu": 1})


def test_mixed_history_audit_keeps_gpu_and_cpu_receipts_separate(tmp_path):
    folder = tmp_path / "receipts"
    folder.mkdir()
    prior = {**receipt(), "id": "OLD", "endpoint": "http://127.0.0.1:11434/api/generate"}
    current = {**receipt(), "id": "CPU"}
    (folder / "old.json").write_text(json.dumps(prior), encoding="utf-8")
    (folder / "cpu.json").write_text(json.dumps(current), encoding="utf-8")
    result = verify.audit_receipts(tmp_path, profile="historical_mixed")
    assert result["passed"] and result["receipt_profile_counts"] == {"evaluation_cpu": 1, "historical_gpu": 1}
    assert not verify.audit_receipts(tmp_path)["passed"]


def test_two_case_pilot_requires_real_model_judgment_without_claiming_accuracy(tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "audit", lambda *args, **kwargs: dict(passed=True, answer_execution_errors=0, judgment_execution_errors=0))
    gold = tmp_path / "gold.jsonl"
    gold.write_text('\n'.join(json.dumps(dict(case_id=identity)) for identity in ["C1", "C2"]), encoding="utf-8")
    for directory in ["answers", "judgments", "receipts"]:
        (tmp_path / directory).mkdir()
    for index, identity in enumerate(["C1", "C2"]):
        for directory in ["answers", "judgments"]:
            (tmp_path / directory / (identity + ".json")).write_text(json.dumps(dict(case_id=identity)), encoding="utf-8")
        (tmp_path / "receipts" / (identity + ".json")).write_text(json.dumps(dict(id=identity, phase="answer", status="completed")), encoding="utf-8")
    result = verify.audit_pilot(tmp_path, gold)
    assert not result["passed"] and result["model_judgment_receipts"] == 0
    (tmp_path / "receipts/judge.json").write_text(json.dumps(dict(id="J1", phase="answer_judgment", status="completed")), encoding="utf-8")
    result = verify.audit_pilot(tmp_path, gold)
    assert result["passed"] and result["state"] == "PASSED"
    assert result["completed_answer_receipts"] == 2 and result["model_judgment_receipts"] == 1
    assert result["full_960_complete"] is False and result["final_answer_quality_certified"] is False


def test_body_only_pilot_marker_requires_old_raw_files_and_original_1842_points_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "WORKSPACE", tmp_path)
    monkeypatch.setattr(verify, "audit_pilot", lambda *args: dict(passed=True, body_only_judgments=2,
        candidate_citation_quote_leaks=0, effective_met_points_without_valid_body_quote=0, body_quote_checks=4))
    old = tmp_path / "outputs/klink_hr_ollama_20261111/pilot-cpu-first2"
    old.mkdir(parents=True)
    original = old / "answer.json"
    original.write_text("old raw result", encoding="utf-8")
    run = tmp_path / "new"
    (run / "receipts").mkdir(parents=True)
    (run / "answer.json").write_bytes(original.read_bytes())
    gold = tmp_path / "gold.jsonl"
    cases = [dict(case_id=f"C{i}", answer_rubric=dict(required_points=["p", "condition"] if i < 882 else ["p"])) for i in range(960)]
    gold.write_text('\n'.join(json.dumps(case) for case in cases), encoding="utf-8")
    digest = lambda path: __import__("hashlib").sha256(path.read_bytes()).hexdigest()
    provenance = dict(prior_tree_files={"answer.json": digest(original)}, copied_files={"answer.json": digest(original)},
        copied_answer_receipt_ids=[], original_gold_sha256=digest(gold))
    (run / "copied-answer-provenance.json").write_text(json.dumps(provenance), encoding="utf-8")
    for identity in ["J1", "J2"]:
        (run / "receipts" / (identity + ".json")).write_text(json.dumps(dict(id=identity, phase="answer_judgment", status="completed")), encoding="utf-8")
    result = verify.audit_body_only_pilot(run, gold)
    assert result["passed"] and result["answers_regenerated"] == 0 and result["original_1842_required_points_preserved"]
    original.write_text("changed prior raw result", encoding="utf-8")
    result = verify.audit_body_only_pilot(run, gold)
    assert not result["passed"] and result["prior_raw_pilot_modified"] is True


def test_exact_source_quote_version_and_current_activation_are_enforced():
    text = "제1조 휴가는 연간 15일이다."
    source = dict(id="S1", text=text, text_sha256=verify.text_sha(text), source_file_sha256="a" * 64,
                  file_version_key="V1", answer_eligible=True)
    shown = dict(id="S1", text=text, sha256=source["text_sha256"], source_file_sha256="a" * 64,
                 version="V1", answer_eligible=True, review_only=False)
    response = dict(status="answered", human_approved=False, ktcs_applicable=False, sources=[shown],
                    paragraphs=[dict(text="휴가는 15일이다.", citations=[dict(source_id="S1", quote=text)])])
    assert verify.displayed_issues(response, {"question": "휴가?"}, {"S1": source}, use_runtime_guard=False) == []
    invalid = copy.deepcopy(response)
    invalid["paragraphs"][0]["citations"][0]["quote"] = "휴가는 20일이다."
    assert "DISPLAY_QUOTE_NOT_EXACT_CURRENT_SOURCE" in verify.displayed_issues(invalid, {}, {"S1": source}, use_runtime_guard=False)
    assert "SOURCE_OUTSIDE_CURRENT_ALLOWED_SET" in verify.displayed_issues(response, {}, {"S1": {**source, "answer_eligible": False}}, use_runtime_guard=False)
    changed = copy.deepcopy(response)
    changed["sources"][0]["version"] = "V2"
    assert "DISPLAY_SOURCE_VERSION_MISMATCH" in verify.displayed_issues(changed, {}, {"S1": source}, use_runtime_guard=False)


def test_preservation_detects_changed_removed_and_added_prior_files(tmp_path):
    prior = tmp_path / "old"
    (prior / "data-v3").mkdir(parents=True)
    original = tmp_path / "original.bin"
    original.write_bytes(b"original")
    artifact = prior / "result.json"
    artifact.write_text("{}", encoding="utf-8")
    (prior / "data-v3/baseline-inventory.json").write_text(json.dumps(dict(files=[dict(path=str(original), sha256=preserve.sha256(original))])), encoding="utf-8")
    manifest = preserve.capture(prior)
    assert manifest["passed"] and preserve.verify(manifest)["passed"]
    original.write_bytes(b"changed")
    artifact.unlink()
    (prior / "new.json").write_text("{}", encoding="utf-8")
    result = preserve.verify(manifest)
    assert not result["passed"]
    assert str(original) in result["changed_files"]
    assert str(artifact) in result["missing_files"]
    assert len(result["added_prior_tree_files"]) == 1


def test_partial_audit_still_detects_duplicate_question_and_gold_leak(tmp_path):
    cases = [dict(case_id=f"C{i}", question=f"question{i}", answer_rubric=dict(required_points=["point"], must_not_claim=["claim"])) for i in range(960)]
    gold = tmp_path / "gold.jsonl"
    gold.write_text("\n".join(json.dumps(case) for case in cases), encoding="utf-8")
    sources = tmp_path / "sources.jsonl"
    sources.write_text("", encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    (run / "protocol.json").write_text(json.dumps(dict(human_approved=False, supabase_ingestion="HOLD", openai_api_calls=0)), encoding="utf-8")
    questions = [dict(case_id=case["case_id"], question=case["question"]) for case in cases]
    (run / "generation-questions.jsonl").write_text("\n".join(json.dumps(row) for row in questions), encoding="utf-8")
    result = verify.audit(run, gold, sources, allow_partial=True)
    assert result["passed"] and not result["full_960_complete"] and len(result["missing_answers"]) == 960
    questions.append({**questions[0], "reference_answer": "leaked gold"})
    (run / "generation-questions.jsonl").write_text("\n".join(json.dumps(row) for row in questions), encoding="utf-8")
    result = verify.audit(run, gold, sources, allow_partial=True)
    assert {row["code"] for row in result["failures"]} >= {"GENERATION_QUESTION_SET_MISMATCH", "GOLD_OR_LABEL_DATA_IN_GENERATION_INPUT"}
