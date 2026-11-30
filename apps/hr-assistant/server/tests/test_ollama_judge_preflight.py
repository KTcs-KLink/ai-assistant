"""Offline regressions for the final 960-answer judge input gate."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


REPO = Path(__file__).resolve().parents[2]


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def offline_gate(tmp_path, monkeypatch):
    # The real runner payload builder is used, but no provider is instantiated.
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    spec = importlib.util.spec_from_file_location(
        "ollama_judge_preflight_tests", REPO / "scripts/preflight_ollama_hr_judge.py"
    )
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    output = tmp_path / "task-output"
    run = output / "evaluation/local-fixture"
    answers = run / "answers"
    answers.mkdir(parents=True)
    cases = []
    for index in range(960):
        cid = f"KEPCO-HR-FIXTURE-{index:04}"
        cases.append(dict(
            case_id=cid, question="휴직의 조건은?", expected_action="ANSWER",
            answer_rubric=dict(required_points=["사전 승인이 필요하다."],
                               must_not_claim=["KTCS에도 자동 적용된다."]),
            evidence=[dict(evidence_id="E1", document_title="인사규정",
                           citation_label="제1조", quote="원문 전체. <개정 2025.1.1>")],
        ))
        write_json(answers / f"{cid}.json", dict(case_id=cid, response=dict(paragraphs=[])))
    gold = output / "fixture-gold.jsonl"
    gold.write_text("\n".join(json.dumps(case, ensure_ascii=False) for case in cases), encoding="utf-8")
    mapping = {case["case_id"]: dict(mapped_unit_ids=["S1"]) for case in cases}
    mapping_path = output / "golden/current-case-coverage-final.jsonl"
    mapping_path.parent.mkdir(parents=True)
    mapping_path.write_text("fixture mapping", encoding="utf-8")
    write_json(output / "golden/golden-freeze-manifest.json", dict(state="FIXTURE_ONLY"))
    write_json(run / "generation-protocol.json", dict(fixture=True))
    write_json(run / "runtime-sources.json", [])
    sources = [dict(id="S1", document_title="인사규정", heading_path="제1조",
                    text="사전 승인이 필요하다.\n예외도 유지한다. <개정 2025.1.1>")]
    addition = dict(case_id=cases[0]["case_id"], candidate_id="ADD0",
                    text="예외도 유지한다.",
                    source_support=[dict(source_id="S1", quote=sources[0]["text"])])
    additions_path = output / "golden/essential-condition-checks.jsonl"
    additions_path.write_text(json.dumps(addition, ensure_ascii=False) + "\n", encoding="utf-8")
    tokenizer_path = output / "runtime/tokenizer/tokenizer.json"
    tokenizer_path.parent.mkdir(parents=True)
    tokenizer_path.write_text("fixture tokenizer, not model weights", encoding="utf-8")
    calls = []

    def encode(prompt, **kwargs):
        calls.append(prompt)
        assert kwargs == dict(add_special_tokens=False)
        return SimpleNamespace(ids=[0] * 16384)

    tokenizer = SimpleNamespace(encode=encode)
    monkeypatch.setitem(sys.modules, "tokenizers", SimpleNamespace(
        Tokenizer=SimpleNamespace(from_file=lambda path: tokenizer)))
    monkeypatch.setattr(gate, "OUTPUT", output)
    monkeypatch.setattr(gate, "TOKENIZER_SHA256", hashlib.sha256(tokenizer_path.read_bytes()).hexdigest())
    monkeypatch.setattr(gate, "evaluation_mapping", lambda: (mapping, mapping_path))
    monkeypatch.setattr(gate, "iter_rows", lambda path: iter(sources))

    def no_provider(*args, **kwargs):
        raise AssertionError("Offline preflight must not instantiate or call a provider")

    monkeypatch.setattr(gate.OllamaClient, "__init__", no_provider)
    monkeypatch.setattr(gate.OllamaClient, "request", no_provider)
    args = SimpleNamespace(run=run, gold=gold, context=16384,
                           output=output / "preflight.json")
    return SimpleNamespace(gate=gate, args=args, cases=cases, answers=answers,
                           sources=sources, addition=addition, additions_path=additions_path,
                           calls=calls)


def test_preflight_rejects_missing_answer_and_filename_case_id_mismatch(offline_gate):
    f = offline_gate
    last = f.answers / f"{f.cases[-1]['case_id']}.json"
    saved = last.read_bytes()
    last.unlink()
    with pytest.raises(ValueError, match="ALL_960_FINAL_ANSWERS_REQUIRED"):
        f.gate.audit(f.args)
    assert not f.args.output.exists()
    last.write_bytes(saved)
    first = f.answers / f"{f.cases[0]['case_id']}.json"
    write_json(first, dict(case_id="ANOTHER_CASE", response=dict(paragraphs=[])))
    with pytest.raises(ValueError, match="ANSWER_CASE_ID_MISMATCH"):
        f.gate.audit(f.args)
    assert not f.calls and not f.args.output.exists()


def test_empty_display_uses_code_grade_without_payload_or_tokenization(offline_gate, monkeypatch):
    f = offline_gate

    def unexpected_builder(*args, **kwargs):
        raise AssertionError("An empty display must not create a model judge input")

    monkeypatch.setattr(f.gate, "build_judge_payload", unexpected_builder)
    assert f.gate.audit(f.args) is True
    result = json.loads(f.args.output.read_text(encoding="utf-8"))
    assert result["summary"]["model_judgment_candidates"] == 0
    assert result["summary"]["deterministic_empty_display_cases"] == 960
    assert result["summary"]["actual_model_or_network_calls"] == 0
    assert all(row["required_context_tokens"] == 0 for row in result["cases"])
    assert not f.calls


def test_exact_builder_keeps_full_sources_and_additions_when_over_budget(offline_gate, monkeypatch):
    f = offline_gate
    displayed = dict(status="ANSWER", paragraphs=[dict(
        text="사전 승인이 필요하다.",
        citations=[dict(source_id="S1", quote="인용은 답변 본문과 분리")],
    )], sources=[dict(id="S2", title="연결 원문", section="제2조",
                     text="추가 검색 원문 전체. <개정 2025.2.1>", employee_scope="EMPLOYEE")])
    answer_path = f.answers / f"{f.cases[0]['case_id']}.json"
    write_json(answer_path, dict(case_id=f.cases[0]["case_id"], response=displayed))
    preserved_files = {path: path.read_bytes() for path in
                       (answer_path, f.args.gold, f.additions_path)}
    sources_before = copy.deepcopy(f.sources)
    payloads = []
    real_builder = f.gate.build_judge_payload

    def capture(*args, **kwargs):
        payload = real_builder(*args, **kwargs)
        payloads.append(copy.deepcopy(payload))
        return payload

    monkeypatch.setattr(f.gate, "build_judge_payload", capture)
    assert f.gate.audit(f.args) is False
    result = json.loads(f.args.output.read_text(encoding="utf-8"))
    summary = result["summary"]
    assert summary["state"] == "STOPPED_INPUT_LIMIT_FULL_TEXT_PRESERVED"
    assert summary["over_context_case_ids"] == [f.cases[0]["case_id"]]
    assert summary["input_truncated"] is False
    assert summary["actual_model_or_network_calls"] == 0
    assert len(payloads) == len(f.calls) == 1
    payload = payloads[0]
    assert payload["original_sources"][0]["text"] == f.sources[0]["text"]
    assert payload["original_sources"][1]["text"] == displayed["sources"][0]["text"]
    assert payload["original_evidence"] == f.cases[0]["evidence"]
    assert payload["supplemental_condition_drafts"][0]["source_support"] == f.addition["source_support"]
    assert payload["candidate_displayed"]["paragraphs"] == [dict(
        text="사전 승인이 필요하다.", citation_source_ids=["S1"])]
    assert "<개정 2025.1.1>" in f.calls[0] and "<개정 2025.2.1>" in f.calls[0]
    assert result["cases"][0]["input_sha256"] == f.gate.value_sha(payload)
    assert result["cases"][0]["required_context_tokens"] == 16384 + 1600 + 32
    assert f.sources == sources_before
    assert all(path.read_bytes() == before for path, before in preserved_files.items())
