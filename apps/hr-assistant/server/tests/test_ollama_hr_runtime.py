"""Exercise the local runtime/runner contracts with deterministic provider doubles.

No constructor of OllamaClient is used, and no model or HTTP request is made.
"""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from server import hr_answer, hr_evidence, hr_ollama, hr_source_scope, hr_vectors


SPEC = importlib.util.spec_from_file_location("ollama_hr_runner_test", Path(__file__).resolve().parents[2] / "scripts/run_ollama_hr_960.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def source():
    text = "제1조(연차휴가) 연차휴가는 15일로 한다."
    return dict(id="S1", title="휴가규정", section="제1조 연차휴가", text=text,
                sha256=hashlib.sha256(text.encode()).hexdigest(), source_file_sha256="a" * 64,
                version="V1", company="KEPCO", employee_scope="일반 직원", source_role="policy_article",
                source_context="", review_status="AUTOMATIC", human_approved=False, ktcs_applicable=False,
                effective_status="UNVERIFIED", answer_eligible=True, review_only=False)


class FakeClient:
    model = "local-model"
    model_digest = "digest"
    context = 16384
    last_receipt = None

    def __init__(self, number=15, **kwargs):
        self.number = number
        self.calls = []

    def complete(self, system, user, schema, **kwargs):
        self.calls.append(copy.deepcopy(user))
        receipt = dict(id="LOCAL-TEST", phase="answer", status="completed")
        self.last_receipt = receipt
        return dict(status="answered", paragraphs=[dict(text=f"연차휴가는 {self.number}일로 한다.", citations=["R1S0"])], missing_information=[]), receipt


def runtime(monkeypatch, number=15):
    value = object.__new__(hr_ollama.HRRuntime)
    value.client = FakeClient(number)
    monkeypatch.setattr(hr_evidence, "search", lambda *args, **kwargs: [source()])
    monkeypatch.setattr(hr_evidence, "ambiguous_versions", lambda *args: [])
    monkeypatch.setattr(hr_source_scope, "held_named_documents", lambda *args: [])
    return value


def test_only_question_and_sources_reach_local_answer_provider(monkeypatch):
    value = runtime(monkeypatch)
    result = value.answer("연차휴가 일수는?")
    assert result["status"] == "answered"
    assert len(value.client.calls) == 1
    assert set(value.client.calls[0]) == {"question", "sources"}
    assert result["paragraphs"][0]["citations"][0]["quote"] == source()["text"]
    assert result["human_approved"] is False and result["ktcs_applicable"] is False
    invalid = value.answer(dict(question="연차휴가?", reference_answer="injected"))
    assert invalid["status"] == "needs_review" and len(value.client.calls) == 1


def test_existing_numeric_guard_withholds_raw_local_candidate(monkeypatch):
    value = runtime(monkeypatch, number=16)
    result = value.answer("연차휴가 일수는?")
    assert len(value.client.calls) == 1
    assert result["status"] == "needs_review" and result["paragraphs"] == []
    assert result["generated_text_withheld"] is True
    assert result["provider_calls"][0]["id"] == "LOCAL-TEST"


def setup_generation(monkeypatch, tmp_path):
    cases = [dict(case_id=f"KEPCO-HR-01-{i:03d}", question=f"question{i}") for i in range(960)]
    question_file = tmp_path / "questions.jsonl"
    question_file.write_text("\n".join(json.dumps(case) for case in cases), encoding="utf-8")
    vector_root = tmp_path / "outputs/kepco_hr_full_eval_960_20261102/indexes"
    vector_root.mkdir(parents=True)
    vectors = np.zeros((960, 1024), dtype=np.float32)
    vectors[:, 0] = 1
    np.save(vector_root / "queries.npy", vectors)
    dump(vector_root / "queries_vectors.json", dict(model=hr_vectors.MODEL, revision=hr_vectors.REVISION,
         ids=[case["case_id"] for case in cases], questions=[case["question"] for case in cases],
         vectors_sha256=runner.file_sha(vector_root / "queries.npy")))
    class FakeRuntime:
        sources = []
        source_manifest = {"profile": "test", "sources": 0}
        calls = 0

        def __init__(self, *args, **kwargs):
            pass

        def answer(self, question):
            FakeRuntime.calls += 1
            return dict(status="needs_review", paragraphs=[], sources=[], provider_calls=[],
                        missing_information=["no source"], human_approved=False, ktcs_applicable=False)
    monkeypatch.setattr(runner, "WORKSPACE", tmp_path)
    monkeypatch.setattr(runner, "OUTPUT", tmp_path / "ollama-output")
    fake_repo = tmp_path / "repo"
    (fake_repo / "server").mkdir(parents=True)
    (fake_repo / "server/hr_ollama.py").write_text("# frozen test profile", encoding="utf-8")
    (fake_repo / "server/ollama_local.py").write_text("# frozen test transport", encoding="utf-8")
    monkeypatch.setattr(runner, "REPO", fake_repo)
    monkeypatch.setattr(runner, "OllamaClient", FakeClient)
    monkeypatch.setattr(hr_ollama, "HRRuntime", FakeRuntime)
    monkeypatch.setattr(hr_evidence, "corpus", lambda: ([], [], {}, [], 0))
    monkeypatch.setattr(hr_evidence, "search", lambda *args, **kwargs: [])
    monkeypatch.setattr(hr_vectors, "VectorIndex", lambda *args: SimpleNamespace())
    args = SimpleNamespace(questions=question_file, out=tmp_path / "run", sources=None, limit=1)
    return args, FakeRuntime


def test_two_field_questions_execute_and_resume_without_new_model_call(monkeypatch, tmp_path):
    args, fake_runtime = setup_generation(monkeypatch, tmp_path)
    runner.generation(args)
    assert fake_runtime.calls == 1
    answer_path = next((args.out / "answers").glob("*.json"))
    answer = runner.read(answer_path)
    assert answer["question_sha256"] == hashlib.sha256(answer["question"].encode()).hexdigest()
    assert answer["response_sha256"] == runner.value_sha(answer["response"])
    runner.generation(args)
    assert fake_runtime.calls == 1
    answer["response"]["status"] = "answered"
    dump(answer_path, answer)
    with pytest.raises(ValueError, match="ANSWER_RESUME_IDENTITY_MISMATCH"):
        runner.generation(args)


def test_960_question_loader_rejects_gold_and_duplicate_case_ids(tmp_path):
    cases = [dict(case_id=f"C{i}", question=f"q{i}") for i in range(960)]
    path = tmp_path / "questions.jsonl"
    def save():
        path.write_text("\n".join(json.dumps(case) for case in cases), encoding="utf-8")
    save()
    assert len(runner.questions(path)) == 960
    cases[0]["reference_answer"] = "leak"
    save()
    with pytest.raises(ValueError, match="NON_QUESTION_DATA"):
        runner.questions(path)
    del cases[0]["reference_answer"]
    cases[1]["case_id"] = cases[0]["case_id"]
    save()
    with pytest.raises(ValueError, match="960_UNIQUE"):
        runner.questions(path)


def test_retrieval_counts_equivalent_whole_sources_as_alternatives():
    cases=[dict(case_id='C1',gold_evidence_ids=['E1','E2'])]
    evidence={'E1':dict(complete_source_unit_sets=[['S1','S2'],['S3']]),
              'E2':dict(complete_source_unit_sets=[['S4']])}
    summary,details=runner.retrieval_metrics(cases,{'C1':['S3','S4']},{},{'C1'},evidence)
    assert summary['all_designated_top5']==1
    assert details[0]['all_designated_at5'] is True


def test_retrieval_partial_evidence_is_not_all_evidence():
    cases=[dict(case_id='C1',gold_evidence_ids=['E1'])]
    evidence={'E1':dict(complete_source_unit_sets=[['S1','S2'],['S3']])}
    summary,details=runner.retrieval_metrics(cases,{'C1':['S1']},{},{'C1'},evidence)
    assert summary['all_designated_top5']==0 and summary['any_designated_top5']==1


def test_retrieval_excludes_ineligible_cases_from_success_denominator():
    cases=[dict(case_id='C1'),dict(case_id='C2')]
    mapping={'C1':dict(mapped_unit_ids=['S1']),'C2':dict(mapped_unit_ids=['S2'])}
    summary,details=runner.retrieval_metrics(cases,{'C1':['S1'],'C2':['S2']},mapping,{'C1'})
    assert summary['questions_searched']==2 and summary['source_eligible']==1
    assert summary['all_designated_top5']==1


def test_withheld_judge_uses_no_model_and_partial_report_keeps_960_denominator(monkeypatch, tmp_path):
    cases = [dict(case_id=f"KEPCO-HR-01-{i:03d}", task_code="01.01", question=f"question{i}",
                  evidence=[], expected_action="ANSWER_FROM_SOURCE",
                  answer_rubric=dict(required_points=["required condition"], must_not_claim=["KTCS approved"])) for i in range(960)]
    gold = tmp_path / "gold.jsonl"
    gold.write_text("\n".join(json.dumps(case) for case in cases), encoding="utf-8")
    out = tmp_path / "run"
    dump(out / "generation-protocol.json", {"profile": "test"})
    dump(out / "runtime-sources.json", [])
    response = dict(status="needs_review", paragraphs=[], sources=[], missing_information=["source review"],
                    human_approved=False, ktcs_applicable=False)
    answer_path = out / "answers" / (cases[0]["case_id"] + ".json")
    dump(answer_path, dict(case_id=cases[0]["case_id"], response=response, error=None))
    mapping = tmp_path / "outputs/kepco_hr_full_eval_960_20261102/data/gold_map.jsonl"
    mapping.parent.mkdir(parents=True)
    mapping.write_text(json.dumps(dict(case_id=cases[0]["case_id"], mapped_unit_ids=[])), encoding="utf-8")
    reviewed = tmp_path / "outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl"
    reviewed.parent.mkdir(parents=True)
    reviewed.write_text("", encoding="utf-8")
    monkeypatch.setattr(runner, "WORKSPACE", tmp_path)
    monkeypatch.setattr(runner, "OUTPUT", tmp_path / "ollama-output")
    class NoModelClient(FakeClient):
        calls = 0

        def complete(self, *args, **kwargs):
            NoModelClient.calls += 1
            raise AssertionError("Withheld empty display must not invoke a judge model")
    monkeypatch.setattr(runner, "OllamaClient", NoModelClient)
    args = SimpleNamespace(gold=gold, out=out, limit=1)
    runner.judging(args)
    judgment_path = out / "judgments" / (cases[0]["case_id"] + ".json")
    result = runner.read(judgment_path)
    assert result["model_called"] is False and NoModelClient.calls == 0
    assert result["judgment"]["point_checks"][0]["result"] == "not_met"
    assert result["judgment"]["verdict"] != "COMPLETE"
    assert result["answer_sha256"] == runner.value_sha(response)
    assert result["input_sha256"] == runner.value_sha(result["input_payload"])
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    runner.report(args)
    summary = runner.read(out / "summary.json")
    assert summary["total_questions"] == 960 and summary["answers"] == summary["judgments"] == 1
    assert summary["strict_complete_all960"] == 0 and summary["state"] == "IN_PROGRESS"
    runner.judging(args)
    assert NoModelClient.calls == 0
    result["answer_sha256"] = "tampered"
    dump(judgment_path, result)
    with pytest.raises(ValueError, match="JUDGE_RESUME_IDENTITY_MISMATCH"):
        runner.judging(args)
