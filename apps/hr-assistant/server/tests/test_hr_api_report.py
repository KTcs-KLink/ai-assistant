"""Exercise the mixed evaluation report with offline, credential-free fixtures."""
import importlib.util
import json
from pathlib import Path

import pytest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SPEC = importlib.util.spec_from_file_location("hr_api_report_test", SCRIPTS / "report_hr_api_run.py")
report = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(report)


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def fixture(tmp_path, monkeypatch):
    out, frozen = tmp_path / "api", tmp_path / "frozen"
    monkeypatch.setattr(report, "DEFAULT", out)
    monkeypatch.setattr(report, "FROZEN", frozen)
    case = dict(case_id="C1", question="휴가 일수?", answer_rubric=dict(required_points=["15일"], must_not_claim=["회사 전체 적용"]))
    path = frozen / "golden/baseline-golden.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(case), encoding="utf-8")
    (frozen / "golden/generation-questions.jsonl").write_text(json.dumps(dict(case_id="C1", question=case["question"])), encoding="utf-8")
    dump(out / "generation-protocol.json", dict(model="gpt-6-luna"))
    dump(out / "judge-protocol.json", dict(model="gpt-6-luna"))
    return out, frozen


def test_initial_snapshot_is_pending_and_has_no_external_requests(tmp_path, monkeypatch):
    out, _ = fixture(tmp_path, monkeypatch)
    result = report.build(out)
    content = (out / "reports/index.html").read_text(encoding="utf-8")
    assert result["judgments"] == result["answers"] == 0
    assert result["report_model_calls"] == result["report_network_calls"] == 0
    assert "Ollama 601개 보존 + OpenAI 359개 추가 생성" in content
    assert "채점 대기 / 960" in content and "채점 대기 / 751" in content
    assert "gpt-6-luna" in content and "Supabase HOLD" in content
    assert "<dd>0 / 960</dd>" not in content
    assert "connect-src 'none'" in content and "fetch(" not in content
    assert "<script src=" not in content and "<link " not in content


def test_verifier_metrics_and_generator_cohorts_use_the_real_schema(tmp_path, monkeypatch):
    out, _ = fixture(tmp_path, monkeypatch)
    for identity, provider in (("C1", "ollama"), ("C2", "openai")):
        dump(out / f"answers/{identity}.json", dict(response=dict(provider=provider, status="needs_review", paragraphs=[], sources=[])))
        dump(out / f"judgments/{identity}.json", dict(model_called=identity == "C1", judgment=dict(verdict="COMPLETE")))
    dump(out / "summary.json", dict(full_960_complete=False, passed=True, eligible_cases=751,
        raw_complete=2, content_complete=1, strict_complete=0,
        eligible_cases_metrics=dict(raw_complete=1, content_complete=1, strict_complete=0),
        per_generator=dict(ollama_imported=dict(raw_complete=1, content_complete=1, strict_complete=0),
                           openai=dict(raw_complete=1, content_complete=0, strict_complete=0))))
    value = report.collect(out)
    content = report.render(value)
    assert value["cohorts"]["ollama"]["answers"] == value["cohorts"]["openai"]["answers"] == 1
    assert value["model_graded_answers"] == value["deterministic_empty_answer_grades"] == 1
    assert "<dd>2 / 960</dd>" in content and "<dd>1 / 960</dd>" in content
    assert "<dd>0 / 960</dd>" in content and "<dd>1 / 751</dd>" in content
    assert "<td>1 / 1</td>" in content and "<dd>1 / 1</dd>" in content
    assert "strict 0을 본문 정확도 0으로 해석하지 않습니다" in content


def test_usage_counts_attempt_ids_not_immutable_started_copies(tmp_path, monkeypatch):
    out, _ = fixture(tmp_path, monkeypatch)
    started = dict(id="R1", provider="openai", phase="answer", request_attempted=True, status="request_started",
                   request_sha256="same-request", model_requested="gpt-6-luna", request=dict(credential="HIDDEN_CREDENTIAL"))
    dump(out / "receipts/started/R1.json", started)
    dump(out / "receipts/R1.json", dict(started, status="completed", input_tokens=10, output_tokens=7,
        cached_input_tokens=4, reasoning_tokens=3, raw_response=dict(secret="HIDDEN_RAW_RESPONSE"), response_text="HIDDEN_RAW_TEXT"))
    dump(out / "receipts/started/R2.json", dict(started, id="R2"))
    # Local imported receipts must not enter API usage or cost counts.
    dump(out / "imported-local/receipts/local.json", dict(started, id="LOCAL", input_tokens=999))
    value = report.collect(out)
    usage = value["usage"]
    assert usage["request_records"] == 2 and usage["backup_observations"] == 1
    assert usage["active_started"] == usage["unknown_usage_records"] == 1
    assert usage["fields"]["input_tokens"] == dict(known_sum=10, known_records=1, unknown_records=1)
    assert usage["fields"]["cached_input_tokens"]["known_sum"] == 4
    assert usage["fields"]["reasoning_tokens"]["known_sum"] == 3
    content = report.render(value)
    for hidden in ("HIDDEN_CREDENTIAL", "HIDDEN_RAW_RESPONSE", "HIDDEN_RAW_TEXT"):
        assert hidden not in content and hidden not in json.dumps(usage)
    assert "<dt>새 OpenAI 요청 시도 기록</dt><dd>2</dd>" in content
    assert "캐시 토큰은 입력의 일부이고 추론 토큰은 출력의 일부" in content


def test_browser_exports_displayed_answer_and_body_proof_only(tmp_path, monkeypatch):
    out, _ = fixture(tmp_path, monkeypatch)
    dump(out / "answers/C1.json", dict(raw_response="HIDDEN_ANSWER_RAW", input_payload=dict(secret="HIDDEN_PROMPT"),
        response=dict(provider="ollama", status="needs_review", paragraphs=[dict(text="</script><script>BAD</script>",
            citations=[dict(source_id="S1", quote="정확한 인용")])], sources=[dict(id="S1", title="한전 규정", section="제1조", version="v1")])))
    dump(out / "judgments/C1.json", dict(model_called=True, raw_judgment=dict(hidden="HIDDEN_JUDGE_RAW"),
        input_payload=dict(secret="HIDDEN_JUDGE_PROMPT"), judgment=dict(verdict="INCOMPLETE", point_checks=[dict(point_index=0,
            result="met", effective_result="not_met", reason="본문 확인 보류", answer_quote="실제 본문 증거", answer_quote_verified=False)],
            must_not_claim_checks=[dict(constraint_index=0, violated=False, reason="금지 주장 없음")])))
    value = report.collect(out)
    content = report.render(value)
    assert value["cases"][0]["paragraphs"][0]["citations"][0]["title"] == "한전 규정"
    assert value["cases"][0]["points"][0]["answer_quote"] == "실제 본문 증거"
    assert "</script><script>BAD" not in content and r"\u003c/script\u003e" in content
    assert "n.textContent=String(text)" in content
    for hidden in ("HIDDEN_ANSWER_RAW", "HIDDEN_PROMPT", "HIDDEN_JUDGE_RAW", "HIDDEN_JUDGE_PROMPT"):
        assert hidden not in content


def test_output_boundary_and_old_diagnostic_links_preserve_inputs(tmp_path, monkeypatch):
    out, frozen = fixture(tmp_path, monkeypatch)
    dump(frozen / "data/summary.json", dict(active_sources=561, kept_baseline_sources=558, new_active_sources=3))
    protected = {path: path.read_bytes() for path in frozen.rglob("*") if path.is_file()}
    report.build(out)
    content = (out / "reports/index.html").read_text(encoding="utf-8")
    assert 'href="../../frozen/data/newly-active-sources.jsonl"' in content
    assert 'href="../../frozen/verification/frozen-golden-gap-audit-20261112.json"' in content
    assert protected == {path: path.read_bytes() for path in protected}
    with pytest.raises(ValueError, match="NEW_API_EXPERIMENT_OUTPUT_ONLY"):
        report.build(frozen)
    assert not (frozen / "reports").exists()


def test_claimed_complete_and_unreadable_metadata_fail_closed(tmp_path, monkeypatch):
    out, _ = fixture(tmp_path, monkeypatch)
    dump(out / "summary.json", dict(full_960_complete=True, answers=960, judgments=960))
    (out / "imports.json").write_text("{", encoding="utf-8")
    value = report.collect(out)
    assert value["state"] == "집계와 개별 기록 불일치 · 확인 필요"
    assert len(value["read_errors"]) == 1
    assert "읽지 못했거나 형식이 맞지 않는 파일 1개" in report.render(value)


def test_conflicting_receipt_usage_is_unknown_and_new_snapshots_rescan(tmp_path, monkeypatch):
    out, _ = fixture(tmp_path, monkeypatch)
    first = dict(id="CONFLICT", provider="openai", status="completed", request_attempted=True, input_tokens=20, output_tokens=4)
    dump(out / "receipts/a.json", first)
    dump(out / "receipts/b.json", dict(first, output_tokens=90))
    before = report.collect(out)["usage"]
    assert before["conflicts"] == ["CONFLICT"]
    assert before["fields"]["output_tokens"]["known_sum"] == 0
    assert before["unknown_usage_records"] == 1
    dump(out / "receipts/c.json", dict(first, id="NEW", input_tokens=3, output_tokens=2))
    after = report.collect(out)["usage"]
    assert after["request_records"] == 2 and after["fields"]["output_tokens"]["known_sum"] == 2
