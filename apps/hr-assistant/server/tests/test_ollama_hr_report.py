"""Check static report boundaries and in-progress states without a browser/API."""
import importlib.util
import hashlib
import json
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SPEC = importlib.util.spec_from_file_location("hr_ollama_report_test", SCRIPTS / "report_ollama_hr_run.py")
report = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(report)


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def fixture(tmp_path):
    case = dict(case_id="C1", question="휴가 일수?", task_code="01.05",
                answer_rubric=dict(required_points=["15일"], must_not_claim=["KTCS 승인"]))
    golden = tmp_path / "golden"
    golden.mkdir()
    (golden / "baseline-golden.jsonl").write_text(json.dumps(case), encoding="utf-8")
    (golden / "generation-questions.jsonl").write_text(json.dumps(dict(case_id="C1", question=case["question"])), encoding="utf-8")
    return case, tmp_path / "evaluation/local-v1"


def test_empty_run_reports_pending_and_no_external_assets(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    fixture(tmp_path)
    result = report.build(tmp_path)
    content = (tmp_path / "reports/index.html").read_text(encoding="utf-8")
    assert result["state"] == "960 답변 평가 시작 전"
    assert result["answers"] == result["judgments"] == 0
    assert " / 960" in content and "connect-src 'none'" in content
    assert "<script src=" not in content and "<link " not in content
    assert "fetch(" not in content and "XMLHttpRequest" not in content
    assert result["model_calls"] == result["network_calls"] == 0


def test_partial_run_never_becomes_completed_from_summary_claim(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    case, evaluation = fixture(tmp_path)
    dump(evaluation / "answers/C1.json", dict(case_id="C1", response=dict(status="needs_review", paragraphs=[], sources=[])))
    dump(evaluation / "judgments/C1.json", dict(case_id="C1", judgment=dict(verdict="INCOMPLETE")))
    dump(evaluation / "summary.json", dict(state="COMPLETED", answers=960, judgments=960))
    value = report.collect(tmp_path)
    assert value["answers"] == value["judgments"] == 1
    assert value["state"] == "집계와 개별 기록 불일치 · 확인 필요"
    assert value["strict"] == 0 and value["expected"] == 960


def test_untrusted_text_is_script_safe_and_raw_candidate_not_displayed(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    case, evaluation = fixture(tmp_path)
    dump(evaluation / "answers/C1.json", dict(case_id="C1", raw_candidate="HIDDEN_UNCHECKED_MODEL_DRAFT",
         response=dict(status="answered", paragraphs=[dict(text="</script><script>window.BAD=1</script>", citations=[])], sources=[])))
    report.build(tmp_path)
    content = (tmp_path / "reports/index.html").read_text(encoding="utf-8")
    assert "HIDDEN_UNCHECKED_MODEL_DRAFT" not in content
    assert "</script><script>window.BAD=1" not in content
    assert r"\u003c/script\u003e" in content
    assert "n.textContent=String(text)" in content


def test_report_marks_temporarily_unreadable_metadata(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    fixture(tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data/summary.json").write_text("{", encoding="utf-8")
    value = report.collect(tmp_path)
    assert len(value["read_errors"]) == 1
    assert "읽지 못한 파일 1개" in report.render(value)


def test_report_uses_timestamped_final_preservation_check(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    fixture(tmp_path)
    dump(tmp_path / "verification/preservation-final-20261112-090000.json", dict(passed=True, protected_files_checked=1279))
    value = report.collect(tmp_path)
    assert value["after"]["passed"] is True
    assert value["preservation_after_link"] == "../verification/preservation-final-20261112-090000.json"
    assert 'href="../verification/preservation-final-20261112-090000.json"' in report.render(value)


def write_rows(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(value) for value in values), encoding="utf-8")


def test_improvements_read_actual_denominators_and_exclude_source_bodies(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    fixture(tmp_path)
    dump(tmp_path / "data/summary.json", dict(kept_baseline_sources=7, new_active_sources=2,
        active_sources=9, remaining_inactive=8, final_effective_decision_counts=dict(REVIEW_REQUIRED=3),
        human_approved=False, ktcs_applicable=False, source_body_modified=False))
    dump(tmp_path / "data/preparation.json", dict(code_blocked_sources=5))
    write_rows(tmp_path / "data/literal-repairs.jsonl", [
        dict(id="S1", repaired_quote="one"), dict(id="S1", repaired_quote="two"),
        dict(id="S2", repaired_quote="three"), dict(id="S3", repaired_quote=None)])
    write_rows(tmp_path / "data/baseline-structure-holds.jsonl", [
        dict(hold_reason="BASELINE_SOURCE_HAS_NO_SUBSTANTIVE_BODY"), dict(hold_reason="OTHER_HOLD")])
    write_rows(tmp_path / "data/newly-active-sources.jsonl", [dict(id="S2", title="인사 <규정>",
        section="교육계획 </script><script>BAD_SCOPE</script>", employee_scope="지정 대상",
        human_approved=False, ktcs_applicable=False, text="SOURCE_BODY_DO_NOT_EXPORT",
        raw_candidate="HIDDEN_SOURCE_CANDIDATE", hidden_body="HIDDEN_SOURCE_BODY")])
    dump(tmp_path / "verification/frozen-golden-gap-audit-20261112.json", dict(
        human_approved=False, independent_answer_quality_certification=False,
        draft_status=dict(prior_ready_preserved=11, prior_held_conditionally_resolved_to_draft_ready=2,
                          final_draft_ready=13),
        remaining_gaps=dict(total_unique_held_cases=9,
            reason_counts_nonexclusive=dict(CURRENT_RUNTIME_EVIDENCE_INCOMPLETE=6,
                LOCAL_ORIGINAL_POINT_SUPPORT_HOLD=4, LOCAL_MODEL_OR_SOURCE_CHECK_HOLD=3,
                LOCAL_REFERENCE_ANSWER_SUPPORT_HOLD=2, LOCAL_QUESTION_CLARITY_HOLD=1,
                LOCAL_CONDITION_REVIEW_HOLD=1),
            exclusive_partition_of_same_300=dict(source_availability_only=4,
                source_availability_and_other_reasons=2, other_reasons_without_source_availability=3)),
        supplement_denominators=dict(original_condition_draft_rows=8, original_condition_draft_cases=7,
            current_normalized_coordinate_complete_rows=5, current_normalized_coordinate_unresolved_rows=3,
            accepted_code_anchored_local_decision_rows=6, essential_draft_checks=4, essential_draft_cases=3,
            essential_checks_in_cases_with_all_original_gold_evidence_available=2,
            essential_cases_with_all_original_gold_evidence_available=1)))
    value = report.collect(tmp_path)
    section = report.improvements_section(value)
    assert "7 + 2 = 9" in section and "8 = 5 + 3" in section
    assert "11 + 2 → 13" in section and "집계 일치" in section
    assert "<dt>인용 좌표 복구가능 인용 / 해당 원문</dt><dd>3 / 2</dd>" in section
    assert "<dt>제목만 남아 보류한 기존 원문</dt><dd>1</dd>" in section
    assert "<dt>현재 정규화 원문 좌표 완료 / 미해소</dt><dd>5 / 3</dd>" in section
    assert "<dt>ESSENTIAL 제안 개수 / 문항</dt><dd>4 / 3</dd>" in section
    assert "<dt>그중 지정 근거 전체 가용 · 조건 개수 / 문항</dt><dd>2 / 1</dd>" in section
    assert "비배타적" in section and "합산해 보류 문항 수로 사용하지 않습니다" in section
    assert "인사 &lt;규정&gt;" in section and "&lt;/script&gt;" in section
    assert "</script><script>BAD_SCOPE" not in section
    for hidden in ("SOURCE_BODY_DO_NOT_EXPORT", "HIDDEN_SOURCE_CANDIDATE", "HIDDEN_SOURCE_BODY"):
        assert hidden not in section and hidden not in json.dumps(value["improvements"])
    assert "임직원 전체에 확대" in section and "사람 승인: 아니요" in section


def test_missing_gap_audit_stays_unknown_while_evaluation_is_partial(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    _, evaluation = fixture(tmp_path)
    dump(evaluation / "answers/C1.json", dict(case_id="C1", response=dict(status="needs_review", paragraphs=[], sources=[])))
    dump(tmp_path / "golden/local-review-summary.json", dict(local_review_draft_ready_cases=660, remaining_draft_hold_cases=300))
    dump(tmp_path / "data/preparation.json", dict(literal_repairs_found=99))
    value = report.collect(tmp_path)
    section = report.improvements_section(value)
    assert value["state"] == "960 답변 평가 진행 중"
    assert value["improvements"]["repair_quotes"] is None
    assert value["improvements"]["repair_sources"] is None
    assert "감사 파일이 없어 세부 수치는 미확인" in section
    assert "미확인 + 미확인 → 미확인" in section
    assert "660" not in section and "300" not in section and "99" not in section
    assert "<dt>지정 근거 전체 가용성 미충족</dt><dd>미확인</dd>" in section
    content = report.render(value)
    assert "이전 점수와 직접적인 개선율 비교는 하지 않습니다" in content
    assert "connect-src 'none'" in content and "n.textContent=String(text)" in content


def receipt(identity, **changes):
    return dict(id=identity, phase="answer", status="completed", request_attempted=True,
                prompt_eval_count=10, eval_count=2, request_sha256="same-request",
                model_digest="frozen-model", response_text="HIDDEN_PROVIDER_RESPONSE", **changes)


def restarted_receipt(root, *, valid=True):
    original = receipt("restart")
    original.update(status="request_started", prompt_eval_count=None, eval_count=None,
                    token_usage_known=False, token_usage_unknown=True)
    folder = root / "verification/host-restart-recovery-test"
    backup = folder / "request-started-original.json"
    dump(backup, original)
    digest = hashlib.sha256(backup.read_bytes()).hexdigest()
    observation = folder / "observation.json"
    dump(observation, dict(interrupted_receipt_id="restart", original_receipt_sha256=digest if valid else "bad"))
    final = dict(original, status="interrupted_host_restart", original_status="request_started",
                 completion_unknown=True, recovery_original_receipt_sha256=digest,
                 recovery_observation=str(observation.resolve()))
    dump(root / "evaluation/local-v1/receipts/restart.json", final)
    return backup


def test_usage_deduplicates_ids_and_separates_unknown_observations(tmp_path):
    # Identical pilot copies represent one attempt; equal request hashes can
    # still represent distinct attempts with different receipt IDs.
    first = receipt("first")
    dump(tmp_path / "pilot-cpu-first2/receipts/first.json", first)
    dump(tmp_path / "pilot-cpu-judge-body-only/receipts/first.json", first)
    dump(tmp_path / "evaluation/local-v1/receipts/retry.json", dict(receipt("retry"), prompt_eval_count=20, eval_count=3))
    dump(tmp_path / "evaluation/local-v1/receipts/active.json", dict(receipt("active"),
         status="request_started", prompt_eval_count=None, eval_count=None))
    restarted_receipt(tmp_path)
    unknown = dict(receipt("legacy"), phase="data_scope_review", status="error", prompt_eval_count=None, eval_count=None)
    unknown.pop("request_attempted")
    dump(tmp_path / "data/receipts/legacy.json", unknown)
    dump(tmp_path / "pilot-cpu-first2/receipts/conflict.json", receipt("conflict"))
    dump(tmp_path / "pilot-cpu-judge-body-only/receipts/conflict.json", dict(receipt("conflict"), eval_count=90))
    dump(tmp_path / "data/attempts/before-cache-interrupted.json", dict(id="source", attempt_state="INTERRUPTED_RESPONSE_UNKNOWN"))
    for identity in ("C1", "C2", "C3"):
        dump(tmp_path / f"golden/local-reviews/interrupted-checkpoints/{identity}-attempt0.json", dict(case_id=identity, status="planned"))
    # These transport archives describe receipts already counted elsewhere.
    dump(tmp_path / "golden/local-reviews/transport-failure-checkpoints/C4-attempt0.json", dict(status="hold"))
    value = report.usage_ledger(tmp_path)
    assert value["receipt_files_observed"] == 9 and value["unique_receipt_ids"] == 6
    assert value["identical_archived_copy_count"] == value["lifecycle_backup_observation_count"] == 1
    assert value["known_input_tokens"] == 30 and value["known_output_tokens"] == 5
    assert len(value["unknown_token_receipts"]) == 4
    assert len(value["historical_attempts_without_receipt"]) == 4
    assert value["unknown_request_observations"] == 8
    assert value["receipts_missing_request_attempt_flag"] == 1
    assert [item["id"] for item in value["active_started"]] == ["active"]
    assert [item["id"] for item in value["terminal_interrupted"]] == ["restart"]
    assert [item["id"] for item in value["receipt_conflicts"]] == ["conflict"]
    assert value["unknown_usage_assumed_zero"] is value["usage_totals_complete"] is False
    assert "HIDDEN_PROVIDER_RESPONSE" not in json.dumps(value)
    content = report.usage_section(dict(usage_ledger=value))
    assert "확정 모델 호출 수가 아닙니다" in content
    assert "전체 소비량을 확정하지 않습니다" in content
    assert "<dd>30</dd>" in content and "<dd>4 / 4</dd>" in content


def test_usage_rejects_unauthenticated_restart_transition(tmp_path):
    restarted_receipt(tmp_path, valid=False)
    value = report.usage_ledger(tmp_path)
    assert value["lifecycle_backup_observation_count"] == 0
    assert len(value["receipt_conflicts"]) == 1
    assert value["active_started"] == value["terminal_interrupted"] == []
    assert value["unknown_request_observations"] == 1


def test_usage_raw_backup_alone_is_historical_and_rescans_new_files(tmp_path):
    backup = restarted_receipt(tmp_path)
    (tmp_path / "evaluation/local-v1/receipts/restart.json").unlink()
    before = report.usage_ledger(tmp_path)
    assert before["active_started"] == []
    assert before["issues"][0]["code"] == "RESTART_TERMINAL_RECEIPT_MISSING"
    dump(tmp_path / "smoke/receipts/later.json", receipt("later"))
    after = report.usage_ledger(tmp_path)
    assert after["unique_receipt_ids"] == before["unique_receipt_ids"] + 1
    assert after["known_input_tokens"] == 10
    assert backup.is_file()


def test_usage_confines_reads_and_escapes_untrusted_metadata(tmp_path, monkeypatch):
    escaped = dict(receipt("</script><script>LEDGER_BAD</script>"), status="request_started", eval_count=None)
    dump(tmp_path / "smoke/receipts/untrusted.json", escaped)
    outside = tmp_path.parent / "not-this-experiment.json"
    blocked = tmp_path / "data/receipts/blocked.json"
    dump(blocked, receipt("blocked"))
    resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda path, *args, **kwargs: outside if path == blocked else resolve(path, *args, **kwargs))
    value = report.usage_ledger(tmp_path)
    assert value["unique_receipt_ids"] == 1
    assert value["issues"][0]["code"] == "USAGE_INPUT_UNREADABLE"
    content = report.usage_section(dict(usage_ledger=value))
    assert "</script><script>LEDGER_BAD" not in content
    assert "&lt;/script&gt;" in content
    assert "fetch(" not in content and "<script src=" not in content


def test_content_denominators_do_not_change_strict_or_input_files(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    _, evaluation = fixture(tmp_path)
    dump(evaluation / "answers/C1.json", dict(response=dict(status="needs_review", paragraphs=[], sources=[])))
    dump(evaluation / "judgments/C1.json", dict(judgment=dict(verdict="COMPLETE")))
    dump(evaluation / "summary.json", dict(source_eligible=751, source_checked_content_complete_all960=2))
    dump(evaluation / "results.json", [dict(case_id="C1", source_eligible=True, source_checked_content_complete=True),
         dict(case_id="C2", source_eligible=False, source_checked_content_complete=True)])
    protected = [tmp_path / "golden/baseline-golden.jsonl", evaluation / "summary.json", evaluation / "results.json"]
    before = {path: path.read_bytes() for path in protected}
    value = report.collect(tmp_path)
    assert value["content_complete_eligible"] == 1 and value["strict"] == 0
    content = report.render(value)
    assert "<dd>2 / 960</dd>" in content and "<dd>1 / 751</dd>" in content
    assert "strict 0을 본문 정확도 0으로 해석하지 않습니다" in content
    assert before == {path: path.read_bytes() for path in protected}
