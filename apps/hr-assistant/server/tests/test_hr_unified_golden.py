"""Protect source identity, mandatory conditions and separation from runtime."""
import copy
import importlib.util
from pathlib import Path


SPEC = importlib.util.spec_from_file_location("unified_golden", Path(__file__).resolve().parents[2] / "scripts/build_hr_unified_golden.py")
gold = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gold)


def fixture():
    quote = "일반 육아휴직은 6개월 이상이며, 출산휴가 직후에는 3개월 이상이다."
    evidence = {"E1": dict(evidence_id="E1", quote=quote, quote_sha256=gold.text_sha(quote),
                unit_id="K1", source_file_sha256="a" * 64, source_file_version_key="K1:" + "a" * 64)}
    case = dict(case_id="C1", task_code="01.05", question="일반 육아휴직과 출산휴가 직후의 기간은?", gold_evidence_ids=["E1"],
                reference_answer="일반은 6개월, 출산휴가 직후는 3개월 이상이다.", expected_action="ANSWER_FROM_SOURCE",
                answer_rubric=dict(required_points=["일반은 6개월 이상, 출산휴가 직후는 3개월 이상"], must_not_claim=["KTCS 승인 규정"], conditions_and_exceptions_required=True))
    support = dict(evidence_id="E1", quote=quote, quote_range=[0, len(quote)], source_quote_sha256=gold.text_sha(quote))
    atom = dict(atom_index=0, text=case["answer_rubric"]["required_points"][0], classification="ESSENTIAL_CONDITION",
                question_quote="기간", source_support=[support], rationale="두 조건의 기간을 구분한다.")
    point = dict(point_index=0, original_point=case["answer_rubric"]["required_points"][0],
                 original_point_sha256=gold.text_sha(case["answer_rubric"]["required_points"][0]),
                 classification="ESSENTIAL_CONDITION", question_quote="기간", source_support=[support],
                 proposed_atoms=[atom], condition_exception_decision="PRESERVE_REQUIRED")
    proposal = dict(status="AUTO_REVIEWED_DRAFT", task_code=case["task_code"], question=case["question"], question_sha256=gold.text_sha(case["question"]),
                    original_required_points=case["answer_rubric"]["required_points"], original_reference_answer=case["reference_answer"],
                    original_expected_action=case["expected_action"], original_must_not_claim=case["answer_rubric"]["must_not_claim"],
                    original_conditions_and_exceptions_required=True, suggested_expected_action="ANSWER_FROM_SOURCE",
                    audit=dict(point_reviews=[point], case_issues=[], question_clarity=dict(status="CLEAR"),
                        suggested_expected_action="ANSWER_FROM_SOURCE", expected_action_question_quote="기간", expected_action_source_support=[support],
                        must_not_claim_reviews=[dict(constraint_index=0, original_constraint="KTCS 승인 규정", original_constraint_sha256=gold.text_sha("KTCS 승인 규정"), source_support=[])],
                        reference_answer_assessment=dict(status="SOURCE_SUPPORTED", source_support=[support])), provenance=dict(model="configured-model"))
    return case, evidence, proposal


def test_rejects_forged_question_or_evidence_anchor():
    case, evidence, proposal = fixture()
    atom = proposal["audit"]["point_reviews"][0]["proposed_atoms"][0]
    atom["question_quote"] = "질문에 없는 자녀 나이"
    atom["source_support"][0]["evidence_id"] = "OUTSIDE"
    result = gold.build_rubric(case, proposal, evidence)
    assert result["status"] == "HOLD"
    assert "QUESTION_ANCHOR_NOT_EXACT" in result["hold_reasons"]
    assert "SUPPORT_ID_OUTSIDE_CASE" in result["hold_reasons"]


def test_missing_condition_cannot_become_optional_background():
    case, evidence, proposal = fixture()
    proposal["audit"]["point_reviews"][0]["proposed_atoms"][0]["classification"] = "OPTIONAL_BACKGROUND"
    result = gold.build_rubric(case, proposal, evidence)
    assert "ESSENTIAL_CONDITION_NOT_PRESERVED" in result["hold_reasons"]
    assert result["status"] == "HOLD"


def test_preserves_original_baseline_when_exporting_candidate_atoms():
    case, evidence, proposal = fixture()
    before = copy.deepcopy(case)
    result = gold.build_rubric(case, proposal, evidence)
    assert result["status"] == "SOURCE_ANCHORED_DRAFT"
    assert case == before
    assert result["automatic_adoption_approved"] is False
    assert result["human_approved"] is False


def test_every_original_point_requires_replacement_coverage():
    case, evidence, proposal = fixture()
    proposal["audit"]["point_reviews"] = []
    assert "ORIGINAL_POINT_COVERAGE_INVALID" in gold.build_rubric(case, proposal, evidence)["hold_reasons"]


def test_runtime_mapping_rejects_changed_text_and_same_id_different_version():
    _, evidence, _ = fixture()
    source = evidence["E1"]
    text = source["quote"]
    prior = dict(source_present=True, matches=[dict(id="R1", unit_text_range=[0, len(text)], quote_range=[0, len(text)], whitespace_only_alignment=False)])
    row = dict(id="R1", text=text, text_sha256=gold.text_sha(text), source_file_sha256="a" * 64,
               file_version_key="K1:" + "b" * 64, answer_eligible=True, searchable=True)
    result = gold.map_runtime(source, prior, {"R1": row})
    assert result["current_runtime_evidence_complete"] is False
    assert result["changed_or_invalid_source_ids"] == ["R1"]
    row["file_version_key"] = source["source_file_version_key"]
    row["text"] += "추가"
    assert not gold.map_runtime(source, prior, {"R1": row})["current_runtime_evidence_complete"]


def test_runtime_mapping_does_not_promote_review_only_source():
    _, evidence, _ = fixture()
    source = evidence["E1"]
    text = source["quote"]
    prior = dict(source_present=True, matches=[dict(id="R1", unit_text_range=[0, len(text)], quote_range=[0, len(text)])])
    row = dict(id="R1", text=text, text_sha256=gold.text_sha(text), source_file_sha256=source["source_file_sha256"],
               file_version_key=source["source_file_version_key"], answer_eligible=False, searchable=True)
    assert not gold.map_runtime(source, prior, {"R1": row})["current_runtime_evidence_complete"]
    assert row["answer_eligible"] is False


def test_all_partitioned_source_evidence_must_be_present():
    _, evidence, _ = fixture()
    source = evidence["E1"]
    text = source["quote"]
    half = len(text) // 2
    row = dict(id="R1", text=text[:half], text_sha256=gold.text_sha(text[:half]),
               source_file_sha256=source["source_file_sha256"], file_version_key=source["source_file_version_key"],
               answer_eligible=True, searchable=True)
    prior = dict(source_present=True, matches=[dict(id="R1", unit_text_range=[0, half], quote_range=[0, half])])
    assert not gold.map_runtime(source, prior, {"R1": row})["current_runtime_evidence_complete"]


def test_source_conditions_are_preserved_without_becoming_automatic_requirements():
    case, evidence, proposal = fixture()
    rubric = gold.build_rubric(case, proposal, evidence)
    register = gold.condition_register(case, evidence, rubric)
    assert register[0]["quote"] == evidence["E1"]["quote"]
    assert register[0]["status"] == "SOURCE_CONDITION_CANDIDATE_NOT_AUTOMATIC_REQUIREMENT"


def test_normalized_duplicates_are_reviewed_not_removed():
    cases = [dict(case_id="A", question="휴가 기간은?", reference_answer="일수 확인"),
             dict(case_id="B", question="휴가기간은", reference_answer="기간 확인")]
    result = gold.duplicate_report(cases)
    assert result["normalized_question_groups"] == [["A", "B"]]
    assert len(cases) == 2
    assert result["semantic_duplicate_absence_guaranteed"] is False


def test_missing_condition_gets_a_cited_addition_without_claiming_resolution():
    case, evidence, proposal = fixture()
    support = copy.deepcopy(proposal["audit"]["point_reviews"][0]["source_support"])
    proposal["audit"]["case_issues"] = [dict(code="ESSENTIAL_CONDITION_MISSING", point_indexes=[0],
        question_quote="기간", source_support=support, rationale="일반과 특례의 기간을 함께 보존해야 한다.")]
    additions = gold.condition_repairs(case, proposal, evidence)
    assert additions[0]["text"] == evidence["E1"]["quote"]
    assert additions[0]["code_anchor_checks_passed"] is True
    assert additions[0]["independently_human_approved"] is False
    assert "ESSENTIAL_CONDITION_MISSING" in gold.build_rubric(case, proposal, evidence)["hold_reasons"]
