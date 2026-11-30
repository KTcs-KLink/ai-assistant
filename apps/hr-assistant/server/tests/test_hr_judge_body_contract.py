"""Citation evidence must not become displayed-answer content during judging."""
import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

from server.hr_judge_contract import BODY_QUOTE_CONTRACT, displayed_body_only, contains_citation_text, apply_answer_quote_checks

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SPEC = importlib.util.spec_from_file_location("body_only_judge_runner_test", SCRIPTS / "run_ollama_hr_960.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def displayed():
    return dict(status="answered", paragraphs=[dict(text="채용은 공개경쟁을 원칙으로 한다.", citations=[
        dict(source_id="S1", quote="불합리한 조건을 두거나 임직원의 가족을 우대하여 채용하지 않는다.")])],
        missing_information=[], notice="한전 참고자료", company="KEPCO", ktcs_applicable=False,
        sources=[dict(id="S1", title="채용", section="제1조", text="불합리한 조건을 두거나 임직원의 가족을 우대하여 채용하지 않는다.")])


def grade(quote):
    return dict(verdict="COMPLETE", factual_support=True, conditions_preserved=True, wrong_scope_or_company=False,
        unsupported_claims=[], rubric_valid=True, rationale="raw grade",
        point_checks=[dict(point_index=0, result="met", reason="raw reason", answer_quote=quote)],
        addition_checks=[], must_not_claim_checks=[])


def test_projection_keeps_only_actual_body_and_citation_source_ids():
    source = displayed()
    candidate = displayed_body_only(source)
    assert candidate["paragraphs"] == [dict(text=source["paragraphs"][0]["text"], citation_source_ids=["S1"])]
    assert not contains_citation_text(candidate)
    assert "가족" not in json.dumps(candidate, ensure_ascii=False)
    assert "가족" in source["sources"][0]["text"]
    assert contains_citation_text({**candidate, "paragraphs": source["paragraphs"]})


def test_citation_only_met_quote_is_preserved_but_held_and_not_strict(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    from verify_ollama_hr_run import strict_grade
    raw = grade("임직원의 가족을 우대하여 채용하지 않는다.")
    before = copy.deepcopy(raw)
    checked = apply_answer_quote_checks(raw, displayed())
    assert raw == before and checked["verdict"] == "COMPLETE"
    assert checked["point_checks"][0]["result"] == "met"
    assert checked["point_checks"][0]["effective_result"] == "not_met"
    assert checked["judge_integrity_hold"] is True
    assert not strict_grade(checked, displayed(), 1, 0)


def test_unique_body_quote_passes_but_duplicate_and_cross_paragraph_quotes_hold():
    original = displayed()
    valid = apply_answer_quote_checks(grade("공개경쟁을 원칙으로 한다."), original)
    point = valid["point_checks"][0]
    assert valid["judge_contract"] == BODY_QUOTE_CONTRACT and valid["judge_integrity_hold"] is False
    assert point["answer_quote_verified"] is True and point["answer_quote_match_count"] == 1
    duplicate = copy.deepcopy(original)
    duplicate["paragraphs"].append(copy.deepcopy(original["paragraphs"][0]))
    assert apply_answer_quote_checks(grade("공개경쟁을 원칙으로 한다."), duplicate)["judge_integrity_hold"]
    split = copy.deepcopy(original)
    split["paragraphs"] = [dict(text="채용은 공개경쟁"), dict(text="원칙을 따른다.")]
    assert apply_answer_quote_checks(grade("공개경쟁 원칙"), split)["judge_integrity_hold"]
    not_met = grade("")
    not_met["point_checks"][0]["result"] = "not_met"
    assert not apply_answer_quote_checks(not_met, original)["judge_integrity_hold"]
    assert apply_answer_quote_checks(grade(" "), dict(paragraphs=[dict(text="채용 원칙")]))["judge_integrity_hold"]


def test_schema_preserves_every_original_slot_and_requires_answer_quote():
    schema = runner.judge_schema(4, 3, 2)
    assert schema["properties"]["point_checks"]["required"] == ["p0", "p1", "p2", "p3"]
    assert schema["properties"]["addition_checks"]["required"] == ["a0", "a1"]
    assert "answer_quote" in schema["properties"]["point_checks"]["properties"]["p0"]["required"]
    assert schema["properties"]["point_checks"]["properties"]["p0"]["properties"]["reason"]["maxLength"] == 80
    assert schema["properties"]["rationale"]["maxLength"] == 160


def test_runner_uses_body_only_input_and_keeps_invalid_support_as_integrity_hold(tmp_path, monkeypatch):
    cases = [dict(case_id=f"C{i}", question=f"question{i}", evidence=[], expected_action="ANSWER_FROM_SOURCE",
                  answer_rubric=dict(required_points=["불합리한 조건 및 가족 우대 채용 금지"], must_not_claim=[])) for i in range(960)]
    gold = tmp_path / "gold.jsonl"
    gold.write_text('\n'.join(json.dumps(case) for case in cases), encoding="utf-8")
    out = tmp_path / "run"
    (out / "answers").mkdir(parents=True)
    (out / "generation-protocol.json").write_text("{}", encoding="utf-8")
    response = displayed()
    (out / "answers/C0.json").write_text(json.dumps(dict(response=response)), encoding="utf-8")
    source = tmp_path / "outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl"
    source.parent.mkdir(parents=True)
    source.write_text("", encoding="utf-8")
    mapping_file = tmp_path / "mapping.json"
    mapping_file.write_text("{}", encoding="utf-8")
    inputs = []
    raw = dict(verdict="COMPLETE", factual_support=True, conditions_preserved=True, wrong_scope_or_company=False,
        unsupported_claims=["임직원의 가족을 우대하여 채용하지 않는다."], rubric_valid=True, rationale="raw reason",
        point_checks={"p0": dict(result="met", reason="가족 우대 금지가 본문에 있다", answer_quote="임직원의 가족을 우대하여 채용하지 않는다.")},
        must_not_claim_checks={}, addition_checks={})
    class FakeClient:
        context = 16384

        def __init__(self, **kwargs):
            pass

        def complete(self, system, user, schema, **kwargs):
            inputs.append(copy.deepcopy(user))
            return copy.deepcopy(raw), dict(id="R1", status="completed")
    monkeypatch.setattr(runner, "WORKSPACE", tmp_path)
    monkeypatch.setattr(runner, "OUTPUT", tmp_path / "ollama")
    monkeypatch.setattr(runner, "OllamaClient", FakeClient)
    monkeypatch.setattr(runner, "evaluation_mapping", lambda: ({case["case_id"]: dict(mapped_unit_ids=[]) for case in cases}, mapping_file))
    runner.judging(SimpleNamespace(gold=gold, out=out, limit=1))
    result = runner.read(out / "judgments/C0.json")
    assert result["error"] is None and result["raw_judgment"] == raw
    assert result["judgment"]["judge_integrity_hold"] is True
    assert result["judgment"]["point_checks"][0]["effective_result"] == "not_met"
    assert any(issue["code"] == "UNSUPPORTED_CLAIM_NOT_IN_DISPLAYED_BODY" for issue in result["judgment"]["judge_integrity_issues"])
    assert result["judgment"]["unsupported_claims"] == raw["unsupported_claims"]
    assert inputs[0]["required_points"] == cases[0]["answer_rubric"]["required_points"]
    assert "가족" not in json.dumps(inputs[0]["candidate_displayed"], ensure_ascii=False)
    assert "가족" in inputs[0]["original_sources"][0]["text"]
