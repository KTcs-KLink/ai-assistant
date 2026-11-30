"""Exercise common audit dispatch with true compact raw receipts, offline only."""
import copy
import hashlib
import importlib.util
import json
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = load("compact_common_verifier_test", ROOT / "scripts/verify_ollama_hr_run.py")
authenticate_context = verify.compact_audit_context
fixtures = load("compact_common_fixtures", Path(__file__).with_name("test_ollama_compact_judge.py"))
compact = fixtures.compact


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def checkpoint(tmp_path, monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("Verifier must not invoke a model")
    monkeypatch.setattr(compact.OllamaClient, "__init__", blocked)
    monkeypatch.setattr(compact.OllamaClient, "complete", blocked)
    monkeypatch.setattr(compact.OllamaClient, "request", blocked)
    case, displayed, canonical, supplements, payload = fixtures.inputs()
    source = displayed["sources"][0]
    source.update(sha256=verify.text_sha(source["text"]), answer_eligible=True, review_only=False)
    payload = compact.build_compact_payload(case, displayed, ["S1"], canonical, supplements)
    row, receipt = fixtures.saved_record(case, displayed, payload)
    receipt.update(provider="ollama", model=verify.MODEL, cloud_fallback=False, openai_api_calls=0,
        input_truncated=False, input_complete=True, serving_profile="cpu-only-host-cache-zero-20261112",
        num_gpu=0, host_prompt_cache_mib=0, preflight_input_tokens=100, context_tokens=16384,
        max_output_tokens=768, request_attempted=True, done=True, done_reason="stop",
        prompt_eval_count=100, eval_count=50, tokenizer_count_verified=True)
    row["receipt"] = {k: v for k, v in receipt.items() if k != "response_text"}
    run = tmp_path / "run"
    protocol = dict(human_approved=False, supabase_ingestion="HOLD", openai_api_calls=0)
    write(run / "generation-protocol.json", protocol)
    answer = dict(case_id="C1", question_sha256=verify.text_sha(case["question"]),
        protocol_sha256=hashlib.sha256((run / "generation-protocol.json").read_bytes()).hexdigest(),
        response=displayed, response_sha256=verify.value_sha(displayed), error=None)
    write(run / "answers/C1.json", answer)
    judge_protocol = dict(judge_driver_profile=compact.PROFILE, judge_contract=verify.BODY_QUOTE_CONTRACT,
        judge_contract_code_sha256=hashlib.sha256((ROOT / "server/hr_judge_contract.py").read_bytes()).hexdigest())
    write(run / "judge-protocol.json", judge_protocol)
    row.update(judge_protocol_sha256=hashlib.sha256((run / "judge-protocol.json").read_bytes()).hexdigest(),
        answer_file_sha256=hashlib.sha256((run / "answers/C1.json").read_bytes()).hexdigest())
    write(run / "judgments/C1.json", row)
    write(run / "receipts/OFFLINE-JUDGE.json", receipt)
    cases = [dict(copy.deepcopy(case), case_id=f"C{i}") for i in range(1, 961)]
    gold = tmp_path / "gold.jsonl"
    gold.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in cases), encoding="utf-8")
    (run / "generation-questions.jsonl").write_text("\n".join(json.dumps(dict(case_id=c["case_id"], question=c["question"])) for c in cases), encoding="utf-8")
    sources = tmp_path / "sources.jsonl"
    sources.write_text(json.dumps(source, ensure_ascii=False), encoding="utf-8")
    context = dict(driver=compact, mapping={c["case_id"]: dict(mapped_unit_ids=["S1"]) for c in cases},
        by_id=canonical, additions=defaultdict(list, C1=supplements))
    monkeypatch.setattr(verify, "compact_audit_context", lambda *args: context)
    monkeypatch.setattr(verify, "displayed_issues", lambda *args, **kwargs: [])
    return run, gold, sources, row, receipt


def audit(checkpoint):
    run, gold, sources, _, _ = checkpoint
    return verify.audit(run, gold, sources, allow_partial=True)


def test_common_audit_accepts_true_compact_raw_and_exact_body_expansion(checkpoint):
    result = audit(checkpoint)
    assert result["passed"], result["failures"]
    assert result["judge_driver_profile"] == compact.PROFILE
    assert result["compact_frozen_context_verified"] is True
    assert result["strict_complete"] == 1
    assert result["body_quote_checks"] == 2
    assert not result["full_960_complete"]


@pytest.mark.parametrize("tamper,expected", [
    ("expanded_raw", "RAW_JUDGMENT_DIFFERS_FROM_PROVIDER_RECEIPT"),
    ("source", "COMPACT_FULL_EXPECTED_PAYLOAD_MISMATCH"),
    ("proof", "COMPACT_EXPANSION_PROOF_MISMATCH"),
    ("flags", "COMPACT_NORMALIZED_JUDGMENT_MISMATCH"),
    ("answer_file", "COMPACT_JUDGMENT_ANSWER_FILE_HASH_MISMATCH"),
    ("record_profile", "JUDGMENT_DRIVER_PROFILE_MISMATCH")])
def test_common_audit_rejects_compact_tampering(checkpoint, tamper, expected):
    run, _, _, row, _ = checkpoint
    if tamper == "expanded_raw":
        row["raw_judgment"] = row["judgment"]
    elif tamper == "source":
        row["input_payload"]["original_sources"][0]["text"] = "changed source"
        row["input_sha256"] = verify.value_sha(row["input_payload"])
    elif tamper == "proof":
        row["compact_expansion_proof"]["counts"]["points"] = 99
    elif tamper == "flags":
        row["judgment"]["judge_integrity_issues"] = [dict(code="hidden contradiction")]
        row["judgment"]["judge_integrity_hold"] = row["judge_integrity_hold"] = True
    elif tamper == "answer_file":
        path = run / "answers/C1.json"
        path.write_bytes(path.read_bytes() + b"\n")
    else:
        row["judge_driver_profile"] = "fake-compact"
    write(run / "judgments/C1.json", row)
    result = audit(checkpoint)
    assert not result["passed"]
    assert expected in {f["code"] for f in result["failures"]}


def test_unknown_protocol_cannot_take_legacy_path(checkpoint):
    run, _, _, _, _ = checkpoint
    protocol = json.loads((run / "judge-protocol.json").read_text(encoding="utf-8"))
    protocol["judge_driver_profile"] = "untrusted-driver"
    write(run / "judge-protocol.json", protocol)
    assert "UNKNOWN_JUDGE_DRIVER_PROFILE" in {f["code"] for f in audit(checkpoint)["failures"]}


def test_context_authentication_failure_never_falls_back_to_legacy(checkpoint, monkeypatch):
    def rejected(*args):
        raise ValueError("COMPACT_DRIVER_CODE_BINDING_INVALID")
    monkeypatch.setattr(verify, "compact_audit_context", rejected)
    result = audit(checkpoint)
    assert not result["passed"] and result["compact_frozen_context_verified"] is False
    assert "COMPACT_CONTEXT_REJECTED:COMPACT_DRIVER_CODE_BINDING_INVALID" in {f["code"] for f in result["failures"]}


def test_empty_display_uses_verified_deterministic_expansion_without_receipt(checkpoint):
    run, _, _, row, _ = checkpoint
    answer_path = run / "answers/C1.json"
    answer = json.loads(answer_path.read_text(encoding="utf-8"))
    displayed = answer["response"]
    displayed.update(status="needs_review", paragraphs=[])
    answer["response_sha256"] = verify.value_sha(displayed)
    write(answer_path, answer)
    payload = row["input_payload"]
    payload.update(candidate_displayed=verify.displayed_body_only(displayed), body_catalog=[])
    judgment = compact.empty_judgment(payload, displayed)
    row.update(model_called=False, receipt=None, judgment=judgment,
        judge_integrity_hold=judgment["judge_integrity_hold"], answer_sha256=verify.value_sha(displayed),
        answer_file_sha256=hashlib.sha256(answer_path.read_bytes()).hexdigest(),
        input_sha256=verify.value_sha(payload))
    row.pop("raw_judgment")
    row.pop("compact_expansion_proof")
    write(run / "judgments/C1.json", row)
    result = audit(checkpoint)
    assert result["passed"], result["failures"]
    assert result["strict_complete"] == 0


def test_frozen_context_authenticates_sources_schema_set_and_driver_code(checkpoint, monkeypatch):
    run, gold, source_path, row, _ = checkpoint
    workspace = run.parent
    monkeypatch.setattr(verify, "WORKSPACE", workspace)
    output = workspace / "outputs/klink_hr_ollama_20261111"
    frozen = output / "golden"
    frozen.mkdir(parents=True)
    case, displayed, canonical, supplements, _ = fixtures.inputs()
    # A one-case authenticated context exercises the complete binding path;
    # common audit separately enforces the original 960-case boundary.
    cases = {"C1": case}
    mapping = frozen / "current-case-coverage-final.jsonl"
    mapping.write_text(json.dumps(dict(case_id="C1", mapped_unit_ids=["S1"])), encoding="utf-8")
    additions = frozen / "essential-condition-checks.jsonl"
    additions.write_text("\n".join(json.dumps(dict(a, case_id="C1"), ensure_ascii=False) for a in supplements), encoding="utf-8")
    write(frozen / "golden-freeze-manifest.json", {})
    write(output / "data/manifest.json", {})
    write(run / "runtime-sources.json", [])
    tokenizer = output / "runtime/tokenizer/tokenizer.json"
    write(tokenizer, dict(offline_fixture=True))
    sha = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setattr(compact, "TOKENIZER_SHA256", sha(tokenizer))
    # Import interception keeps the authenticated codec pure and retains the
    # real on-disk driver SHA check; no tokenizer/model client is loaded.
    monkeypatch.setattr(verify.importlib.util, "spec_from_file_location", lambda *args: SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module: None)))
    monkeypatch.setattr(verify.importlib.util, "module_from_spec", lambda spec: compact)
    source = verify.normalize_source(json.loads(source_path.read_text(encoding="utf-8")))
    source.update(document_title=canonical["S1"]["document_title"], heading_path=canonical["S1"]["heading_path"])
    payload = compact.build_compact_payload(case, displayed, ["S1"], {"S1": source}, supplements)
    protocol = dict(schema="klink-ollama-960-compact-judge-v1", judge_driver_path="scripts/run_ollama_hr_compact_judge.py",
        judge_driver_profile=compact.PROFILE, model=verify.MODEL, model_digest=verify.MODEL_DIGEST,
        endpoint=compact.BASE, serving_profile=compact.SERVING_PROFILE, num_gpu=0, host_prompt_cache_mib=0,
        context_tokens=compact.CONTEXT, max_output_tokens=compact.COMPACT_MAX_OUTPUT_TOKENS,
        judge_contract=verify.BODY_QUOTE_CONTRACT, candidate_citation_quotes_included=False,
        human_approved=False, independent_model=False, source_based=True, openai_api_calls=0,
        supabase_ingestion="HOLD", criteria="preserved_original_required_points_and_prohibitions",
        augmented_drafts_scored_as_separate_review_only=True,
        judge_instructions_sha256=verify.value_sha(compact.COMPACT_REQUEST_SYSTEM),
        coverage_mapping_path=str(mapping), coverage_mapping_sha256=sha(mapping),
        additions_path=str(additions), additions_sha256=sha(additions), tokenizer_sha256=sha(tokenizer),
        schema_variants_sha256=verify.value_sha({"C1": verify.value_sha(compact.compact_schema(payload))}))
    bindings = {
        "judge_driver_code_sha256": ROOT / "scripts/run_ollama_hr_compact_judge.py",
        "generation_protocol_sha256": run / "generation-protocol.json", "runtime_sources_sha256": run / "runtime-sources.json",
        "gold_sha256": gold, "source_sha256": source_path,
        "frozen_golden_manifest_sha256": frozen / "golden-freeze-manifest.json", "data_manifest_sha256": output / "data/manifest.json",
        "judge_runner_code_sha256": ROOT / "scripts/run_ollama_hr_960.py", "transport_code_sha256": ROOT / "server/ollama_local.py",
        "judge_contract_code_sha256": ROOT / "server/hr_judge_contract.py"}
    protocol.update({key: sha(path) for key, path in bindings.items()})
    assert authenticate_context(protocol, run, gold, source_path, {"S1": source}, cases)["mapping"]["C1"]["mapped_unit_ids"] == ["S1"]
    for field, message in [("schema_variants_sha256", "COMPACT_FROZEN_SCHEMA_VARIANTS_MISMATCH"),
                           ("judge_driver_code_sha256", "COMPACT_DRIVER_CODE_BINDING_INVALID")]:
        with pytest.raises(ValueError, match=message):
            authenticate_context({**protocol, field: "0" * 64}, run, gold, source_path, {"S1": source}, cases)

