"""Preflight and judging share the unchanged payload and actual prompt budget."""
import copy
import importlib.util
from pathlib import Path

import pytest

from server.hr_judge_contract import displayed_body_only

SPEC = importlib.util.spec_from_file_location("judge_payload_runner_test", Path(__file__).resolve().parents[2] / "scripts/run_ollama_hr_960.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def test_shared_builder_matches_previous_complete_payload_without_mutating_inputs(monkeypatch):
    case = dict(question="기간과 예외는?", expected_action="ANSWER_FROM_SOURCE",
        answer_rubric=dict(required_points=["기간", "예외"], must_not_claim=["KTCS 승인"]),
        evidence=[dict(evidence_id="E1", document_title="원문", citation_label="제1조", quote="원래 규정 전체")])
    displayed = dict(status="needs_review", paragraphs=[dict(text="본문은 기간을 설명한다.", citations=[dict(source_id="S1", quote="원래 규정 전체")])],
        missing_information=["예외 확인 필요"], notice="한전 공개 참고", company="KEPCO", ktcs_applicable=False,
        sources=[dict(id="S1", title="중복제외", section="제1조", text="동일 원문", employee_scope="직원"),
                 dict(id="S2", title="추가 출처", section="제2조", text="추가 원문", employee_scope="임원")])
    mapped = ["S1"]
    by_id = {"S1": dict(document_title="원문", heading_path="제1조", text="원래 규정 전체")}
    additions = [dict(candidate_id="C1:ADD0", text="보완 조건", source_support=[dict(evidence_id="E1", quote="원래 규정 전체")])]
    before = copy.deepcopy((case, displayed, mapped, by_id, additions))
    # Former inline construction retained as a comparison oracle for this extraction.
    full = [dict(id=sid, title=by_id[sid]["document_title"], section=by_id[sid]["heading_path"], text=by_id[sid]["text"]) for sid in mapped if sid in by_id]
    designated = {source["id"] for source in full}
    full += [{key: source.get(key) for key in ("id", "title", "section", "text", "employee_scope")} for source in displayed["sources"] if source["id"] not in designated]
    expected = dict(original_sources=full, original_evidence=[{key: evidence.get(key) for key in ("evidence_id", "document_title", "citation_label", "quote")} for evidence in case["evidence"]],
        question=case["question"], required_points=case["answer_rubric"]["required_points"], must_not_claim=case["answer_rubric"]["must_not_claim"], expected_action=case["expected_action"],
        candidate_displayed=displayed_body_only(displayed), supplemental_condition_drafts=[dict(addition_index=i, candidate_id=addition["candidate_id"], text=addition["text"], source_support=addition["source_support"], supplement_only=True, human_approved=False) for i, addition in enumerate(additions)])
    def forbidden(*args, **kwargs):
        raise AssertionError("Pure payload building must not perform I/O or create a model client")
    monkeypatch.setattr(runner, "read", forbidden)
    monkeypatch.setattr(runner, "OllamaClient", forbidden)
    actual = runner.build_judge_payload(case, displayed, mapped, by_id, additions)
    assert runner.canonical(actual) == runner.canonical(expected)
    assert (case, displayed, mapped, by_id, additions) == before
    assert "quote" not in actual["candidate_displayed"]["paragraphs"][0]
    assert actual["original_sources"][0]["text"] == "원래 규정 전체"


def test_actual_request_system_and_1600_budget_are_unchanged_and_shared():
    assert runner.JUDGE_REQUEST_SYSTEM == runner.JUDGE_SYSTEM + " 추가조건 초안은 addition_checks에서 별도로 원문과 대조하고 원래 point_checks의 항목을 삭제하거나 바꾸지 마라."
    assert runner.JUDGE_MAX_OUTPUT_TOKENS == 1600


def test_missing_designated_canonical_source_fails_closed_before_payload_counting():
    with pytest.raises(ValueError, match="CANONICAL_DESIGNATED_SOURCE_MISSING"):
        runner.build_judge_payload({}, {}, ["MISSING"], {}, [])


def test_provider_failure_breakdown_keeps_input_limit_and_model_format_separate():
    answers = [dict(response=dict(provider_calls=[dict(status="input_limit", request_attempted=False)])),
        dict(response=dict(provider_calls=[dict(status="error", safe_error_type="LocalModelError", safe_error_code="LOCAL_OUTPUT_INCOMPLETE")])),
        dict(response=dict(provider_calls=[dict(status="error", safe_error_type="ValidationError", safe_error_code="LOCAL_TRANSPORT_OR_SCHEMA_ERROR")])),
        dict(response=dict(provider_calls=[dict(status="error", safe_error_type="HTTPError", http_status=500)])),
        dict(response=dict(status="needs_review", validation="NO_ALLOWED_SOURCES", provider_calls=[]))]
    kinds, codes = runner.answer_provider_error_counts(answers)
    assert kinds == {"LocalModelError": 2, "ValidationError": 1, "HTTPError": 1}
    assert codes["LocalModelError:LOCAL_CONTEXT_LIMIT_FULL_INPUT_PRESERVED"] == 1
    assert codes["LocalModelError:LOCAL_OUTPUT_INCOMPLETE"] == 1
    assert codes["HTTPError:HTTP_500"] == 1
