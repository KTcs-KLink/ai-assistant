"""Offline fixtures for the three-cohort Ollama continuation report."""
import importlib.util
import json
from pathlib import Path

import pytest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SPEC = importlib.util.spec_from_file_location("hr_ollama_continuation_report_test", SCRIPTS / "report_hr_ollama_continuation.py")
report = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(report)


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def fixture(tmp_path, monkeypatch):
    frozen = tmp_path / "local"
    out = frozen / "evaluation/continuation-v2-20261113"
    monkeypatch.setattr(report, "FROZEN", frozen)
    monkeypatch.setattr(report, "DEFAULT", out)
    monkeypatch.setattr(report, "API_SOURCE", tmp_path / "api")
    cases = [dict(case_id=cid, question="질문 " + cid, answer_rubric=dict(required_points=["필수 조건"], must_not_claim=[]))
             for cid in ("C1", "C2", "C3")]
    golden = frozen / "golden"
    golden.mkdir(parents=True)
    (golden / "baseline-golden.jsonl").write_text('\n'.join(json.dumps(row) for row in cases), encoding="utf-8")
    (golden / "generation-questions.jsonl").write_text('\n'.join(json.dumps(dict(case_id=row["case_id"], question=row["question"])) for row in cases), encoding="utf-8")
    dump(out / "generation-protocol.json", dict(model="qwen3.5:2b-q4_K_M", num_batch=32, num_gpu=0, context_tokens=16384))
    dump(out / "imports.json", dict(imported_case_ids=["C1", "C2"], successful_cases={
        "C1": dict(origin="ollama_imported"), "C2": dict(origin="openai_imported")}))
    return out, frozen


def test_empty_judgment_snapshot_is_pending_and_offline(tmp_path, monkeypatch):
    out, _ = fixture(tmp_path, monkeypatch)
    result = report.build(out)
    content = (out / "reports/index.html").read_text(encoding="utf-8")
    assert result["answers"] == result["judgments"] == 0
    assert "채점 대기 / 960" in content and "채점 대기 / 751" in content
    assert "기존 Ollama 601개 + 보존 API 118개 + 새 Ollama 241개" in content
    assert "이번 재개의 새 OpenAI 요청 기록은 0개" in content
    assert "모든 OpenAI 요청은 0" not in content
    assert "connect-src 'none'" in content and "fetch(" not in content
    assert "<script src=" not in content and "<link " not in content
    assert result["report_model_calls"] == result["report_network_calls"] == 0


def test_manifest_origins_and_saved_metrics_keep_three_cohorts_separate(tmp_path, monkeypatch):
    out, _ = fixture(tmp_path, monkeypatch)
    for identity, provider, origin in (("C1", "ollama", None), ("C2", "openai", None), ("C3", "ollama", "ollama_low_batch32")):
        dump(out / f"answers/{identity}.json", dict(generation_origin=origin,
            response=dict(provider=provider, status="needs_review", paragraphs=[], sources=[])))
        dump(out / f"judgments/{identity}.json", dict(model_called=identity != "C2", judgment=dict(verdict="COMPLETE")))
    dump(out / "summary.json", dict(passed=True, eligible_cases=751, active_sources=561, supplemental_condition_drafts=130,
        raw_complete=3, content_complete=2, strict_complete=0,
        eligible_cases_metrics=dict(raw_complete=2, content_complete=2, strict_complete=0),
        per_generator={name: dict(raw_complete=1, content_complete=int(name != "openai_imported"), strict_complete=0)
                       for name, _, _ in report.COHORTS}))
    value = report.collect(out)
    assert all(value["cohorts"][name]["answers"] == 1 for name, _, _ in report.COHORTS)
    assert value["cohorts"]["unknown"]["answers"] == 0
    assert value["model_graded_answers"] == 2 and value["deterministic_empty_answer_grades"] == 1
    content = report.render(value)
    assert "<dd>3 / 960</dd>" in content and "<dd>2 / 751</dd>" in content
    assert "<dd>0 / 960</dd>" in content and "<dd>2 / 1</dd>" in content
    assert "<dd>561 / 130</dd>" in content
    assert "strict 0을 본문 정확도 0으로 해석하지 않습니다" in content


def test_native_local_usage_and_historical_unknown_api_intent_are_separate(tmp_path, monkeypatch):
    out, _ = fixture(tmp_path, monkeypatch)
    native = dict(id="L1", provider="ollama", phase="answer", status="completed", request_attempted=True,
        preflight_input_tokens=12, prompt_eval_count=10, eval_count=3, num_batch=32, num_gpu=0,
        context_tokens=16384, serving_profile="cpu-batch32", wire_request_sha256="wire-hash", request_sha256="prompt-hash",
        wire_request=dict(secret="HIDDEN_WIRE_PROMPT"), response_text="HIDDEN_RAW_LOCAL")
    dump(out / "receipts/L1.json", native)
    dump(out / "receipts/L2.json", dict(native, id="L2", status="request_started", prompt_eval_count=None, eval_count=None))
    api = dict(id="A1", provider="openai", phase="answer", status="completed", request_attempted=True,
        input_tokens=200, output_tokens=20, cached_input_tokens=0, reasoning_tokens=2, request_sha256="api-hash")
    dump(out / "imported-api/receipts/A1.json", api)
    dump(out / "imported-api/receipts/started/A1.json", dict(api, status="request_started"))
    dump(out / "imported-api/receipts/A2.json", dict(api, id="A2", status="request_started", input_tokens=None, output_tokens=None,
         request=dict(secret="HIDDEN_API_PROMPT"), raw_response="HIDDEN_API_RAW"))
    dump(out / "imported-local/receipts/old.json", dict(native, id="OLD", prompt_eval_count=9999))
    value = report.collect(out)
    local, past = value["local_usage"], value["historical_api_usage"]
    assert local["request_records"] == 2 and local["new_openai_request_records"] == 0
    assert local["fields"]["prompt_eval_count"] == dict(known_sum=10, known_records=1, unknown_records=1)
    assert local["fields"]["preflight_input_tokens"]["known_sum"] == 24
    assert past["request_records"] == 2 and past["unknown_usage_records"] == 1
    assert past["unclosed_historical_intents"] == 1 and "active_started" not in past
    assert past["fields"]["input_tokens"]["known_sum"] == 200
    content = report.render(value)
    assert "wire-hash" in content and "cpu-batch32" in content
    for hidden in ("HIDDEN_WIRE_PROMPT", "HIDDEN_RAW_LOCAL", "HIDDEN_API_PROMPT", "HIDDEN_API_RAW"):
        assert hidden not in content and hidden not in json.dumps(local)


def test_imports_source_bytes_and_prior_code_remain_unchanged(tmp_path, monkeypatch):
    out, frozen = fixture(tmp_path, monkeypatch)
    dump(out / "answers/C1.json", dict(response=dict(provider="ollama", status="needs_review", paragraphs=[], sources=[])))
    protected = {path: path.read_bytes() for path in frozen.rglob('*') if path.is_file()}
    api_code = SCRIPTS / "report_hr_api_run.py"
    before_api_code = api_code.read_bytes()
    report.build(out)
    assert protected == {path: path.read_bytes() for path in protected}
    assert api_code.read_bytes() == before_api_code
    content = (out / "reports/index.html").read_text(encoding="utf-8")
    assert 'href="../../../data/newly-active-sources.jsonl"' in content
    assert 'href="../../../reports/index.html"' in content
    with pytest.raises(ValueError, match="NEW_OLLAMA_CONTINUATION_OUTPUT_ONLY"):
        report.build(frozen)
    assert not (frozen / "reports").exists()


def test_displayed_answer_and_body_proof_are_script_safe(tmp_path, monkeypatch):
    out, _ = fixture(tmp_path, monkeypatch)
    dump(out / "answers/C1.json", dict(input_payload=dict(hidden="HIDDEN_PAYLOAD"), raw_response="HIDDEN_CANDIDATE",
        response=dict(provider="ollama", status="needs_review", paragraphs=[dict(text="</script><script>BAD</script>",
            citations=[dict(source_id="S1", quote="인용 본문")])], sources=[dict(id="S1", title="원문", section="제1조")])) )
    dump(out / "judgments/C1.json", dict(model_called=True, raw_judgment=dict(secret="HIDDEN_JUDGE"),
        judgment=dict(verdict="INCOMPLETE", point_checks=[dict(point_index=0, result="met", effective_result="not_met",
            reason="본문 대조 보류", answer_quote="표시 답변 구절", answer_quote_verified=False)])))
    value = report.collect(out)
    content = report.render(value)
    assert value["cases"][0]["points"][0]["answer_quote"] == "표시 답변 구절"
    assert "</script><script>BAD" not in content and r"\u003c/script\u003e" in content
    assert "n.textContent=String(text)" in content
    for hidden in ("HIDDEN_PAYLOAD", "HIDDEN_CANDIDATE", "HIDDEN_JUDGE"):
        assert hidden not in content


def test_local_receipt_conflicts_stay_unknown_and_snapshots_rescan(tmp_path, monkeypatch):
    out, _ = fixture(tmp_path, monkeypatch)
    first = dict(id="R", provider="ollama", request_attempted=True, status="completed", prompt_eval_count=10, eval_count=2)
    dump(out / "receipts/a.json", first)
    dump(out / "receipts/b.json", dict(first, eval_count=99))
    before = report.collect(out)["local_usage"]
    assert before["conflicts"] == ["R"] and before["unknown_usage_records"] == 1
    assert before["fields"]["eval_count"]["known_sum"] == 0
    dump(out / "receipts/c.json", dict(first, id="NEW", eval_count=3))
    after = report.collect(out)["local_usage"]
    assert after["request_records"] == 2 and after["fields"]["eval_count"]["known_sum"] == 3
