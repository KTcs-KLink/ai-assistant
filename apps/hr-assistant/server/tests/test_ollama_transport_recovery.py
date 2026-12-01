"""Explicit transport-only checkpoint recovery; every provider is a test double."""
import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

TESTS = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("recovery_runtime_fixture", TESTS / "test_ollama_hr_runtime.py")
fixture = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixture)
runner = fixture.runner


def receipt(identity, phase, kind="TimeoutError", http_status=None):
    row = dict(id=identity, provider="ollama", endpoint=runner.BASE + "/api/generate", model_digest=runner.DIGEST,
        phase=phase, status="error", safe_error_type=kind, request_attempted=True,
        token_usage_known=False, token_usage_unknown=True, prompt_eval_count=None, eval_count=None)
    if http_status is not None:
        row["http_status"] = http_status
    return row


def failed_record(row):
    return dict(case_id="C1", error=dict(type=row["safe_error_type"]), response=dict(status="execution_error", provider_calls=[row]))


@pytest.mark.parametrize("kind,status,expected", [
    ("TimeoutError", None, True), ("URLError", None, True), ("RemoteDisconnected", None, True),
    ("ConnectionResetError", None, True), ("HTTPError", 503, True), ("HTTPError", 429, True),
    ("HTTPError", None, True), ("HTTPError", 400, False), ("HTTPError", 404, False),
    ("LocalModelError", None, False), ("ValidationError", None, False), ("JSONDecodeError", None, False)])
def test_transport_classifier_excludes_model_schema_and_nonretryable_http(kind, status, expected):
    record = failed_record(receipt("R1", "answer", kind, status))
    assert bool(runner.transport_receipts(record, "answers")) is expected


def setup_answers(monkeypatch, tmp_path, fail_count):
    args, base = fixture.setup_generation(monkeypatch, tmp_path)
    args.out = tmp_path / "ollama-output/evaluation/new-full-run"
    args.recover_transport_once = False
    calls = []
    class Client:
        context = 16384

        def __init__(self, receipts):
            self.receipts = Path(receipts)
            self.last_receipt = None
    class Runtime(base):
        def __init__(self, client, **kwargs):
            self.client = client

        def answer(self, question):
            calls.append(question)
            identity = "A" + str(len(calls))
            row = receipt(identity, "answer")
            if len(calls) <= fail_count:
                self.client.last_receipt = row
                runner.write_json(self.client.receipts / (identity + ".json"), row)
                raise TimeoutError()
            row.update(status="completed", token_usage_known=True, token_usage_unknown=False, prompt_eval_count=30, eval_count=10)
            row.pop("safe_error_type")
            self.client.last_receipt = row
            runner.write_json(self.client.receipts / (identity + ".json"), row)
            return dict(status="needs_review", paragraphs=[], sources=[], provider_calls=[row],
                missing_information=["source review"], human_approved=False, ktcs_applicable=False)
    monkeypatch.setattr(runner, "OllamaClient", Client)
    monkeypatch.setattr(fixture.hr_ollama, "HRRuntime", Runtime)
    return args, calls


def test_answer_failure_requires_flag_then_archives_once_and_keeps_success_hash(monkeypatch, tmp_path):
    args, calls = setup_answers(monkeypatch, tmp_path, fail_count=1)
    with pytest.raises(RuntimeError, match="LOCAL_TRANSPORT_FAILED"):
        runner.generation(args)
    path = next((args.out / "answers").glob("*.json"))
    failed = path.read_bytes()
    old_receipt = (args.out / "receipts/A1.json").read_bytes()
    protocol = (args.out / "generation-protocol.json").read_bytes()
    with pytest.raises(RuntimeError, match="REQUIRES_EXPLICIT"):
        runner.generation(args)
    assert len(calls) == 1 and path.read_bytes() == failed
    args.recover_transport_once = True
    runner.generation(args)
    assert len(calls) == 2 and (args.out / "generation-protocol.json").read_bytes() == protocol
    record = runner.read(path)
    assert record["error"] is None and record["transport_recovery"]["prior_token_usage_unknown"] is True
    assert record["transport_recovery"]["prior_observed_usage"][0]["eval_count"] is None
    archive = args.out / record["transport_recovery"]["archive"]
    assert (archive / "failed-checkpoint.json").read_bytes() == failed
    assert (archive / "prior-receipt-A1.json").read_bytes() == old_receipt
    assert (args.out / "receipts/A1.json").read_bytes() == old_receipt
    success = path.read_bytes()
    runner.generation(args)
    assert len(calls) == 2 and path.read_bytes() == success
    record["response"]["status"] = "answered"
    runner.write_json(path, record)
    with pytest.raises(ValueError, match="ANSWER_RESUME_IDENTITY_MISMATCH"):
        runner.generation(args)
    assert len(calls) == 2
    assert len(list((args.out / "transport-recovery-claims").rglob("*.json"))) == 1
    stats = runner.recovery_summary(args.out, [runner.read(archive / "retry-result-checkpoint.json")], {})
    assert stats["archived_transport_attempts"] == stats["recovered_cases"] == 1
    assert stats["archived_transport_attempts_with_unknown_usage"] == 1


def test_second_transport_failure_cannot_be_retried_again_even_with_flag(monkeypatch, tmp_path):
    args, calls = setup_answers(monkeypatch, tmp_path, fail_count=99)
    args.recover_transport_once = True
    with pytest.raises(RuntimeError, match="LOCAL_TRANSPORT_FAILED"):
        runner.generation(args)
    assert len(calls) == 1  # A flag never retries a NEW failure in the same process.
    with pytest.raises(RuntimeError, match="LOCAL_TRANSPORT_FAILED"):
        runner.generation(args)
    assert len(calls) == 2
    with pytest.raises(RuntimeError, match="ONCE_ALREADY_USED"):
        runner.generation(args)
    assert len(calls) == 2
    assert len(list((args.out / "transport-recovery-archive").rglob("retry-result-checkpoint.json"))) == 1
    assert len(list((args.out / "transport-recovery-archive").rglob("retry-receipt-A2.json"))) == 1
    stats = runner.recovery_summary(args.out, [runner.read(next((args.out / "answers").glob("*.json")))], {})
    assert stats["archived_transport_attempts"] == stats["archived_transport_attempts_with_unknown_usage"] == 2
    assert stats["recovered_cases"] == 0


def test_interruption_after_durable_claim_cannot_generate_an_untracked_retry(monkeypatch, tmp_path):
    args, calls = setup_answers(monkeypatch, tmp_path, fail_count=1)
    with pytest.raises(RuntimeError):
        runner.generation(args)
    path = next((args.out / "answers").glob("*.json"))
    prior = runner.read(path)
    args.recover_transport_once = True
    runner.prepare_transport_recovery(args, "answers", prior["case_id"], path, prior)
    assert not path.exists()
    with pytest.raises(RuntimeError, match="INTERRUPTED_WITHOUT_RESULT"):
        runner.generation(args)
    assert len(calls) == 1


def test_semantic_schema_and_integrity_holds_are_never_archived_or_retried(tmp_path):
    for kind in ["LocalModelError", "ValidationError", "JSONDecodeError"]:
        record = failed_record(receipt("R1", "answer", kind))
        record["response"]["status"] = "needs_review"
        args = SimpleNamespace(out=tmp_path, recover_transport_once=True)
        assert runner.prepare_transport_recovery(args, "answers", "C1", tmp_path / "C1.json", record) is None
    assert not (tmp_path / "transport-recovery-claims").exists()


def test_judge_transport_failure_recovers_once_without_regenerating_answer(monkeypatch, tmp_path):
    gold = tmp_path / "gold.jsonl"
    cases = [dict(case_id=f"C{i}", question=f"q{i}", evidence=[], expected_action="ANSWER_FROM_SOURCE",
        answer_rubric=dict(required_points=["required condition"], must_not_claim=["KTCS approval"])) for i in range(960)]
    gold.write_text('\n'.join(json.dumps(case) for case in cases), encoding="utf-8")
    out = tmp_path / "ollama-output/evaluation/new-run"
    fixture.dump(out / "generation-protocol.json", {})
    answer = dict(response=dict(status="needs_review", paragraphs=[dict(text="추가 확인이 필요합니다.", citations=[])],
        sources=[], missing_information=["확인 필요"], notice="한전 참고자료", company="KEPCO", ktcs_applicable=False))
    fixture.dump(out / "answers/C0.json", answer)
    answer_bytes = (out / "answers/C0.json").read_bytes()
    source = tmp_path / "outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl"
    source.parent.mkdir(parents=True)
    source.write_text("", encoding="utf-8")
    mapping_file = tmp_path / "mapping.json"
    mapping_file.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(runner, "WORKSPACE", tmp_path)
    monkeypatch.setattr(runner, "OUTPUT", tmp_path / "ollama-output")
    monkeypatch.setattr(runner, "evaluation_mapping", lambda: ({"C0": dict(mapped_unit_ids=[])}, mapping_file))
    calls = []
    raw = dict(verdict="INCOMPLETE", point_checks={"p0": dict(result="not_met", reason="조건 없음", answer_quote="")},
        must_not_claim_checks={"f0": dict(violated=False, reason="승인 주장 없음")}, addition_checks={},
        factual_support=False, conditions_preserved=False, wrong_scope_or_company=False, unsupported_claims=[], rubric_valid=True, rationale="보류")
    class Client:
        context = 16384

        def __init__(self, receipts):
            self.receipts = Path(receipts)

        def complete(self, *arguments, **kwargs):
            calls.append(1)
            identity = "J" + str(len(calls))
            row = receipt(identity, "answer_judgment")
            if len(calls) == 1:
                runner.write_json(self.receipts / (identity + ".json"), row)
                error = TimeoutError()
                error.receipt = row
                raise error
            row.update(status="completed", response_text=json.dumps(raw), token_usage_known=True, token_usage_unknown=False)
            row.pop("safe_error_type")
            runner.write_json(self.receipts / (identity + ".json"), row)
            return copy.deepcopy(raw), {k:v for k,v in row.items() if k!="response_text"}
    monkeypatch.setattr(runner, "OllamaClient", Client)
    args = SimpleNamespace(out=out, gold=gold, limit=1, recover_transport_once=False)
    with pytest.raises(RuntimeError, match="LOCAL_JUDGE_TRANSPORT_FAILED"):
        runner.judging(args)
    old = (out / "judgments/C0.json").read_bytes()
    protocol = (out / "judge-protocol.json").read_bytes()
    with pytest.raises(RuntimeError, match="REQUIRES_EXPLICIT"):
        runner.judging(args)
    args.recover_transport_once = True
    runner.judging(args)
    result = runner.read(out / "judgments/C0.json")
    assert result["error"] is None and len(calls) == 2
    assert (out / "judge-protocol.json").read_bytes() == protocol
    assert (out / "answers/C0.json").read_bytes() == answer_bytes
    archived = out / result["transport_recovery"]["archive"] / "failed-checkpoint.json"
    assert archived.read_bytes() == old
    result_bytes = (out / "judgments/C0.json").read_bytes()
    runner.judging(args)
    assert len(calls) == 2 and (out / "judgments/C0.json").read_bytes() == result_bytes


def test_recovery_cli_refuses_preserved_pilot_outputs_before_provider_initialization(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "OUTPUT", tmp_path)
    monkeypatch.setattr(runner.sys, "argv", ["runner", "--phase", "answers", "--out", str(tmp_path / "pilot-frozen"), "--recover-transport-once"])
    with pytest.raises(SystemExit, match="ONLY_NEW_FULL_EVALUATION_OUTPUT"):
        runner.main()


def test_unresolved_started_receipt_blocks_both_phases_even_with_manual_recovery_flag(monkeypatch, tmp_path):
    out = tmp_path / "evaluation/new-run"
    path = out / "receipts/interrupted.json"
    fixture.dump(path, dict(id="interrupted", status="request_started", request_attempted=True, token_usage_unknown=True))
    original = path.read_bytes()
    monkeypatch.setattr(runner, "OUTPUT", tmp_path)
    monkeypatch.setattr(runner, "enforce_local_only", lambda: None)
    def forbidden(*args):
        raise AssertionError("An unresolved request must block before phase/model initialization")
    monkeypatch.setattr(runner, "generation", forbidden)
    monkeypatch.setattr(runner, "judging", forbidden)
    for phase in ["answers", "judge"]:
        for flag in [[], ["--recover-transport-once"]]:
            monkeypatch.setattr(runner.sys, "argv", ["runner", "--phase", phase, "--out", str(out), *flag])
            with pytest.raises(RuntimeError, match="UNRESOLVED_INTERRUPTED_LOCAL_REQUEST"):
                runner.main()
            assert path.read_bytes() == original
    assert not (out / "transport-recovery-claims").exists()
    reported = []
    monkeypatch.setattr(runner, "report", lambda args: reported.append(args.phase))
    monkeypatch.setattr(runner.sys, "argv", ["runner", "--phase", "report", "--out", str(out)])
    runner.main()
    assert reported == ["report"] and path.read_bytes() == original
