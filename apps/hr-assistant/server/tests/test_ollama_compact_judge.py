"""Offline compact serialization/proof regression; no local model client is used."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, ValidationError

from server.hr_judge_contract import BODY_QUOTE_CONTRACT, contains_citation_text, displayed_body_only


SPEC = importlib.util.spec_from_file_location(
    "compact_hr_judge_test", Path(__file__).resolve().parents[2] / "scripts/run_ollama_hr_compact_judge.py")
compact = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compact)


@pytest.fixture(autouse=True)
def no_local_provider(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Offline compact tests must not construct or call a model provider")
    monkeypatch.setattr(compact.OllamaClient, "__init__", forbidden)
    monkeypatch.setattr(compact.OllamaClient, "request", forbidden)
    monkeypatch.setattr(compact.OllamaClient, "complete", forbidden)


def inputs(*, points=1, forbidden=1, additions=1, paragraphs=None):
    source_text = "SOURCE_ONLY_QUOTE_NOT_A_DISPLAYED_ANSWER " + "원문 조건 보존 " * 450
    paragraphs = paragraphs if paragraphs is not None else ["직원에게 연차휴가 15일을 부여하며 예외는 별도 승인을 받아야 합니다."]
    displayed = dict(status="answered", paragraphs=[dict(text=text, citations=[dict(source_id="S1", quote=source_text)]) for text in paragraphs],
        missing_information=[], notice="한국전력 공개 참고자료", company="KEPCO", ktcs_applicable=False,
        human_approved=False, sources=[dict(id="S1", title="휴가규정", section="제1조", text=source_text,
            employee_scope="일반 직원", version="V1", source_file_sha256="a" * 64)])
    supplements = [dict(candidate_id=f"C1:ADD{i}", text=f"별도 보완조건{i}",
        source_support=[dict(evidence_id="E1", quote="원문 조건 보존")]) for i in range(additions)]
    case = dict(case_id="C1", question="연차휴가와 예외는?", expected_action="ANSWER_FROM_SOURCE",
        answer_rubric=dict(required_points=[f"원래 필수기준{i}" for i in range(points)],
            must_not_claim=[f"금지주장{i}" for i in range(forbidden)]),
        evidence=[dict(evidence_id="E1", document_title="휴가규정", citation_label="제1조", quote=source_text)],
        _compact_expected_additions=supplements)
    canonical = {"S1": dict(document_title="휴가규정", heading_path="제1조", text=source_text)}
    payload = compact.build_compact_payload(case, displayed, ["S1"], canonical, supplements)
    return case, displayed, canonical, supplements, payload


def raw_result(payload):
    ref = payload["body_catalog"][0]["id"] if payload["body_catalog"] else "NONE"
    return dict(v="COMPLETE",
        p={f"p{i}": dict(r="met", b=ref, c="S") for i in range(len(payload["required_points"]))},
        f={f"f{i}": dict(v=False, b="NONE", c="N") for i in range(len(payload["must_not_claim"]))},
        a={f"a{i}": dict(r="met", b=ref, c="S") for i in range(len(payload["supplemental_condition_drafts"]))},
        fs=True, cp=True, ws=False, rv=True, u=[])


def saved_record(case, displayed, payload, raw=None):
    raw = raw_result(payload) if raw is None else raw
    judgment, proof = compact.expand_compact(raw, payload, displayed)
    prompt = compact.OllamaClient.prompt(compact.COMPACT_REQUEST_SYSTEM,
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    receipt = dict(id="OFFLINE-JUDGE", status="completed", phase="answer_judgment",
        endpoint=compact.BASE + "/api/generate", model_digest=compact.DIGEST,
        request_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
        schema_sha256=hashlib.sha256(json.dumps(compact.compact_schema(payload), sort_keys=True).encode()).hexdigest(),
        response_text=json.dumps(raw, ensure_ascii=False), human_approved=False)
    record = dict(case_id=case["case_id"], answer_sha256=compact.base.value_sha(displayed),
        input_payload=copy.deepcopy(payload), input_sha256=compact.base.value_sha(payload),
        judge_contract=BODY_QUOTE_CONTRACT, judge_driver_profile=compact.PROFILE,
        model_called=True, receipt={k: v for k, v in receipt.items() if k != "response_text"},
        raw_judgment=copy.deepcopy(raw), judgment=judgment, compact_expansion_proof=proof,
        judge_integrity_hold=judgment["judge_integrity_hold"], error=None, human_approved=False)
    return record, receipt


def test_payload_preserves_full_original_sources_criteria_and_body_only_candidate():
    case, displayed, canonical, supplements, payload = inputs(points=4, forbidden=3, additions=3)
    before = copy.deepcopy((case, displayed, canonical, supplements))
    original = compact.base.build_judge_payload(case, displayed, ["S1"], canonical, supplements)
    assert {k: v for k, v in payload.items() if k != "body_catalog"} == original
    assert payload["candidate_displayed"] == displayed_body_only(displayed)
    assert not contains_citation_text(payload["candidate_displayed"])
    assert "SOURCE_ONLY_QUOTE_NOT_A_DISPLAYED_ANSWER" not in json.dumps(payload["candidate_displayed"])
    assert payload["original_sources"][0]["text"] == canonical["S1"]["text"]
    assert len(payload["original_sources"][0]["text"]) > 4000
    assert (case, displayed, canonical, supplements) == before


def test_catalog_uses_unique_contiguous_short_body_ranges_and_small_prefix_only():
    long_body = "".join(f"항목{i:03d}의 실제 조건을 확인합니다. " for i in range(30))
    _, displayed, _, _, payload = inputs(paragraphs=[long_body, "별도의 독립된 실제 표시 문단입니다."])
    bodies = [p["text"] for p in displayed["paragraphs"]]
    assert len(long_body) > 240 and payload["candidate_displayed"]["paragraphs"][0]["text"] == long_body
    assert payload["body_catalog"]
    for row in payload["body_catalog"]:
        assert set(row) == {"id", "paragraph_index", "start", "end", "prefix"}
        quote = bodies[row["paragraph_index"]][row["start"]:row["end"]]
        matches = [(i, j) for i, body in enumerate(bodies) for j in range(len(body)) if body.startswith(quote, j)]
        assert quote.strip() and 0 < len(quote) <= 240
        assert matches == [(row["paragraph_index"], row["start"])]
        assert row["prefix"] == quote[:24]
        assert len(row["prefix"]) <= 24
    repeated = dict(paragraphs=[dict(text="완전히 같은 실제 표시 문단입니다."), dict(text="완전히 같은 실제 표시 문단입니다.")])
    assert compact.body_catalog(repeated) == []


def test_valid_expansion_preserves_all_slots_raw_values_and_mechanically_binds_quotes():
    _, displayed, _, _, payload = inputs(points=3, forbidden=3, additions=3)
    raw = raw_result(payload)
    original = copy.deepcopy(raw)
    judgment, proof = compact.expand_compact(raw, payload, displayed)
    assert raw == original
    assert not judgment["judge_integrity_hold"]
    assert proof["counts"] == dict(points=3, forbidden=3, additions=3)
    for group, key in [("point_checks", "point_index"), ("addition_checks", "addition_index")]:
        assert [r[key] for r in judgment[group]] == [0, 1, 2]
        for row in judgment[group]:
            assert row["result"] == row["effective_result"] == "met"
            assert row["answer_quote_verified"] and row["answer_quote_match_count"] == 1
            position = row["answer_quote_position"]
            assert displayed["paragraphs"][position["paragraph_index"]]["text"][position["start"]:position["end"]] == row["answer_quote"]
    assert [r["constraint_index"] for r in judgment["must_not_claim_checks"]] == [0, 1, 2]
    assert all(not r["violated"] for r in judgment["must_not_claim_checks"])


def test_met_none_is_integrity_hold_not_execution_error_and_raw_met_is_preserved():
    _, displayed, _, _, payload = inputs()
    raw = raw_result(payload)
    raw["p"]["p0"]["b"] = "NONE"
    original = copy.deepcopy(raw)
    judgment, _ = compact.expand_compact(raw, payload, displayed)
    assert raw == original
    assert judgment["judge_integrity_hold"]
    assert judgment["point_checks"][0]["result"] == "met"
    assert judgment["point_checks"][0]["effective_result"] == "not_met"
    assert not judgment["point_checks"][0]["answer_quote_verified"]


def test_prohibition_violation_none_is_integrity_hold_with_raw_violation_retained():
    _, displayed, _, _, payload = inputs()
    raw = raw_result(payload)
    raw.update(v="INCORRECT", fs=False)
    raw["f"]["f0"] = dict(v=True, b="NONE", c="V")
    judgment, proof = compact.expand_compact(raw, payload, displayed)
    assert judgment["judge_integrity_hold"]
    assert judgment["must_not_claim_checks"][0]["violated"] is True
    assert any(r["code"] == "COMPACT_VIOLATION_SUPPORT_CONFLICT" for r in proof["compact_integrity_issues"])


@pytest.mark.parametrize("field,value", [("fs", False), ("cp", False), ("ws", True), ("rv", False)])
def test_complete_semantic_flag_contradictions_hold_without_rewriting_point_labels(field, value):
    _, displayed, _, _, payload = inputs()
    raw = raw_result(payload)
    raw[field] = value
    judgment, _ = compact.expand_compact(raw, payload, displayed)
    assert judgment["verdict"] == "COMPLETE"
    assert judgment["judge_integrity_hold"]
    assert judgment["point_checks"][0]["result"] == judgment["point_checks"][0]["effective_result"] == "met"


def test_addition_only_not_met_does_not_change_original_strict_or_create_integrity_hold():
    _, displayed, _, _, payload = inputs()
    raw = raw_result(payload)
    raw["a"]["a0"] = dict(r="not_met", b="NONE", c="M")
    judgment, _ = compact.expand_compact(raw, payload, displayed)
    from scripts.verify_ollama_hr_run import strict_grade
    assert not judgment["judge_integrity_hold"]
    assert judgment["addition_checks"][0]["effective_result"] == "not_met"
    assert strict_grade(judgment, displayed, 1, 1)


def test_schema_requires_every_original_slot_and_rejects_unknown_body_references():
    _, displayed, _, _, payload = inputs(points=4, forbidden=3, additions=3)
    schema = compact.compact_schema(payload)
    raw = raw_result(payload)
    Draft202012Validator(schema).validate(raw)
    missing = copy.deepcopy(raw)
    del missing["p"]["p3"]
    with pytest.raises(ValidationError):
        compact.expand_compact(missing, payload, displayed)
    invalid_ref = copy.deepcopy(raw)
    invalid_ref["p"]["p0"]["b"] = "SOURCE_S1"
    with pytest.raises(ValidationError):
        compact.expand_compact(invalid_ref, payload, displayed)


def test_record_verification_recomputes_expansion_and_preserves_actual_raw_receipt():
    case, displayed, _, _, payload = inputs()
    record, receipt = saved_record(case, displayed, payload)
    assert compact.verify_compact_record(record, displayed, case, expected_payload=payload, provider_receipt=receipt) == []
    assert record["raw_judgment"] == json.loads(receipt["response_text"])
    assert "answer_quote" not in record["raw_judgment"]["p"]["p0"]
    assert "response_text" not in record["receipt"]


@pytest.mark.parametrize("tamper", ["catalog", "source", "proof", "normalized_quote", "unknown_profile", "receipt_raw", "receipt_request", "receipt_schema"])
def test_record_verification_rejects_rehashed_payload_and_provenance_tampering(tamper):
    case, displayed, _, _, expected = inputs()
    record, receipt = saved_record(case, displayed, expected)
    if tamper == "catalog":
        record["input_payload"]["body_catalog"][0]["start"] += 1
    elif tamper == "source":
        record["input_payload"]["original_sources"][0]["text"] = "대체된 원문"
    elif tamper == "proof":
        record["compact_expansion_proof"]["counts"]["points"] = 999
    elif tamper == "normalized_quote":
        record["judgment"]["point_checks"][0]["answer_quote"] = "원문에서만 가져온 주장"
    elif tamper == "unknown_profile":
        record["judge_driver_profile"] = "unrecognized-profile"
    elif tamper == "receipt_raw":
        receipt["response_text"] = json.dumps(dict(v="COMPLETE"))
    elif tamper == "receipt_request":
        receipt["request_sha256"] = record["receipt"]["request_sha256"] = "0" * 64
    elif tamper == "receipt_schema":
        receipt["schema_sha256"] = record["receipt"]["schema_sha256"] = "0" * 64
    record["input_sha256"] = compact.base.value_sha(record["input_payload"])
    assert compact.verify_compact_record(record, displayed, case, expected_payload=expected, provider_receipt=receipt)


def test_output_bound_is_finite_canonical_ascii_with_all_largest_joint_slots_retained():
    _, _, _, _, payload = inputs(points=3, forbidden=3, additions=3)
    class ByteTokenizer:
        def encode(self, text, **kwargs):
            return SimpleNamespace(ids=list(text.encode("utf-8")))
    bound = compact.output_bound(payload, ByteTokenizer())
    raw = raw_result(payload)
    assert bound["canonical_ascii_byte_upper_bound"] >= len(compact.base.canonical(raw).encode("ascii"))
    assert bound["exact_pinned_tokenizer_count_of_max_length_canonical_output"] == bound["canonical_ascii_byte_upper_bound"]
    assert bound["within_budget"] and bound["max_output_tokens"] == 768
    assert bound["arbitrary_JSON_whitespace_not_bounded"] is True
    assert bound["semantic_correctness_guaranteed"] is False


def test_duplicate_nonempty_paragraphs_have_valid_empty_catalog_schema_and_met_none_holds():
    _, displayed, _, _, payload = inputs(paragraphs=["동일한 실제 표시 본문입니다.", "동일한 실제 표시 본문입니다."])
    assert displayed["paragraphs"] and payload["body_catalog"] == []
    schema = compact.compact_schema(payload)
    Draft202012Validator.check_schema(schema)
    def no_empty_enums(node):
        if isinstance(node, dict):
            assert node.get("enum", ["not-an-enum"]) != []
            for value in node.values():
                no_empty_enums(value)
        elif isinstance(node, list):
            for value in node:
                no_empty_enums(value)
    no_empty_enums(schema)
    raw = raw_result(payload)
    assert raw["u"] == [] and raw["p"]["p0"]["b"] == "NONE"
    Draft202012Validator(schema).validate(raw)
    judgment, _ = compact.expand_compact(raw, payload, displayed)
    assert judgment["judge_integrity_hold"]
    assert judgment["point_checks"][0]["effective_result"] == "not_met"
    invalid = copy.deepcopy(raw)
    invalid["u"] = ["B0"]
    with pytest.raises(ValidationError):
        Draft202012Validator(schema).validate(invalid)


def test_compact_prompt_retains_explicit_independent_human_approval_boundary():
    assert "이 자동 평가는 사람의 독립 승인이 아니다" in compact.COMPACT_REQUEST_SYSTEM


def test_pilot_selection_uses_slots_input_then_lexical_order_and_ignores_semantic_scores():
    details = [dict(case_id="C-A", model_required=True, slots=1, input_tokens=100, verdict="COMPLETE", strict_complete=True),
        dict(case_id="C-B", model_required=True, slots=9, input_tokens=50, verdict="INCOMPLETE", strict_complete=False),
        dict(case_id="C-C", model_required=True, slots=2, input_tokens=500, verdict="UNVERIFIABLE", strict_complete=False),
        dict(case_id="C-D", model_required=True, slots=3, input_tokens=500, verdict="COMPLETE", strict_complete=True),
        dict(case_id="C-EMPTY", model_required=False, slots=99, input_tokens=9000, verdict="COMPLETE", strict_complete=True)]
    assert compact.select_pilot(dict(details=details)) == ["C-B", "C-C", "C-A"]
    changed = copy.deepcopy(details)
    for row in changed:
        row.update(verdict="INCORRECT", strict_complete=not row["strict_complete"], semantic_complete=False)
    assert compact.select_pilot(dict(details=changed)) == ["C-B", "C-C", "C-A"]


def test_incomplete_actual960_answers_fail_closed_before_model_or_frozen_input_loading(tmp_path):
    gold = tmp_path / "gold.jsonl"
    gold.write_text("\n".join(json.dumps(dict(case_id=f"C{i:03d}")) for i in range(960)), encoding="utf-8")
    args = SimpleNamespace(gold=gold, out=tmp_path / "unfinished-run")
    with pytest.raises(ValueError, match="ALL_960_FINAL_ANSWERS_REQUIRED"):
        compact.load_context(args)


def test_grade_success_resume_performs_no_provider_call_preserves_bytes_and_rejects_answer_tamper(monkeypatch, tmp_path):
    case, displayed, _, supplements, payload = inputs()
    output = tmp_path / "new-compact-run"
    answer_path = output / "answers/C1.json"
    answer_path.parent.mkdir(parents=True)
    answer = dict(case_id="C1", response=displayed, provider_receipt_ids=[])
    answer_path.write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
    context = dict(cases=[case], answers={"C1": answer}, payloads={"C1": payload},
        additions={"C1": supplements}, provenance=dict(offline_test=True))
    args = SimpleNamespace(out=output, gold=tmp_path / "gold.jsonl", recover_transport_once=False)
    observed = []
    prompt = compact.OllamaClient.prompt

    class OfflineClient:
        last_receipt = None
        def __init__(self, receipts):
            observed.append("constructor")
            self.receipts = receipts
        def complete(self, system, supplied_payload, schema, *, phase, max_tokens):
            observed.append("complete")
            assert system == compact.COMPACT_REQUEST_SYSTEM
            assert supplied_payload == payload
            assert phase == "answer_judgment" and max_tokens == 768
            _, receipt = saved_record(case, displayed, payload)
            self.receipts.mkdir(parents=True, exist_ok=True)
            (self.receipts / (receipt["id"] + ".json")).write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
            self.last_receipt = receipt
            return raw_result(payload), {k: v for k, v in receipt.items() if k != "response_text"}
    OfflineClient.prompt = staticmethod(prompt)
    monkeypatch.setattr(compact, "OllamaClient", OfflineClient)
    compact.grade(args, context, {"C1"})
    assert observed == ["constructor", "complete"]
    checkpoint = output / "judgments/C1.json"
    saved = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert saved["error"] is None and saved["model_called"] is True
    before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in output.rglob("*") if path.is_file()}

    def forbidden(*unused_args, **unused_kwargs):
        raise AssertionError("A valid saved checkpoint must resume without constructing or calling the model")
    monkeypatch.setattr(OfflineClient, "__init__", forbidden)
    monkeypatch.setattr(OfflineClient, "complete", forbidden)
    compact.grade(args, context, {"C1"})
    assert {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in output.rglob("*") if path.is_file()} == before
    assert observed == ["constructor", "complete"]

    # A changed file cannot be hidden by leaving the cached displayed object unchanged.
    answer_path.write_text(answer_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="COMPACT_RESUME_IDENTITY_MISMATCH"):
        compact.grade(args, context, {"C1"})
    assert hashlib.sha256(checkpoint.read_bytes()).hexdigest() == before[checkpoint]


def test_complete_with_uncertain_original_prohibition_holds_but_supplement_only_uncertainty_does_not():
    _, displayed, _, _, payload = inputs()
    raw = raw_result(payload)
    raw["f"]["f0"]["c"] = "Q"
    original = copy.deepcopy(raw)
    judgment, proof = compact.expand_compact(raw, payload, displayed)
    assert raw == original and judgment["verdict"] == "COMPLETE"
    assert judgment["judge_integrity_hold"]
    assert judgment["point_checks"][0]["effective_result"] == "met"
    assert any(issue["code"] == "COMPACT_COMPLETE_WITH_UNCERTAIN_ORIGINAL_PROHIBITION" for issue in proof["compact_integrity_issues"])

    raw["f"]["f0"]["c"] = "N"
    raw["a"]["a0"] = dict(r="not_met", b="NONE", c="Q")
    judgment, _ = compact.expand_compact(raw, payload, displayed)
    from scripts.verify_ollama_hr_run import strict_grade
    assert not judgment["judge_integrity_hold"]
    assert judgment["addition_checks"][0]["effective_result"] == "not_met"
    assert strict_grade(judgment, displayed, 1, 1)
