import copy
import importlib.util
from pathlib import Path
import pytest

script=Path(__file__).resolve().parents[2]/"scripts/ollama_hr_golden.py"
spec=importlib.util.spec_from_file_location("ollama_hr_golden_tests",script)
gold=importlib.util.module_from_spec(spec)
spec.loader.exec_module(gold)


def source(text):
    return dict(evidence_id="E1",document_title="reference",citation_label="article",quote=text,quote_sha256=gold.text_sha(text),
                source_file_sha256="binary",source_file_version_key="doc:binary",unit_id="doc",normalized_document_sha256=gold.text_sha(text),
                source_normalized_segments=[dict(quote_text_range=[0,len(text)],normalized_text_range=[0,len(text)])])


def test_whitespace_mapping_preserves_amendment_notes_and_rejects_missing_words():
    text="사전 승인이 필요하다. <개정 2025.1.1>"
    original=source(text)
    actual="사전승인이 필요하다.\n<개정 2025.1.1>"
    runtime={"R":dict(id="R",text=actual,text_sha256=gold.text_sha(actual),source_file_sha256="binary",file_version_key="doc:binary")}
    mapping=dict(matches=[dict(source_id="R",quote_range=[0,len(text)],unit_text_range=[0,len(actual)],whitespace_only_alignment=True)])
    result=gold.runtime_support_links(original,[0,len(text)],mapping,runtime)
    assert result["support_complete_in_current_runtime"] is True
    assert "<개정 2025.1.1>" in result["matches"][0]["quote_copied_from_runtime"]
    runtime["R"]["text"]="사전승인이 필요하다."
    with pytest.raises(ValueError,match="substantive"):
        gold.runtime_support_links(original,[0,len(text)],mapping,runtime)


def review_fixture():
    evidence=source("일반 육아휴직은 6개월 이상이다.\n<개정 2025.1.1>\n")
    sources=gold.full_spans([evidence])
    payload=dict(case_id="C",question="일반 육아휴직 기간은?",original_required_points=[dict(index=0,text="6개월 이상")],
                 condition_addition_candidates=[dict(candidate_id="C:ADD0")],sources=sources)
    sid=sources[0]["spans"][0]["span_id"]
    result=dict(case_id="C",preserve_all_original_requirements=True,preserve_must_not_claim=True,preserve_original_expected_action=True,
                point_reviews=[dict(point_index=0,disposition="SOURCE_SUPPORTED",support_span_ids=[sid],reason="원문 기간")],
                condition_additions=[dict(candidate_id="C:ADD0",disposition="ESSENTIAL_FOR_QUESTION",question_quote="기간",support_span_ids=[sid],reason="필수 기간")])
    return payload,result


def test_local_review_cannot_drop_original_points_or_relax_prohibitions():
    payload,result=review_fixture()
    for changed in (dict(point_reviews=[]),dict(preserve_must_not_claim=False),dict(preserve_original_expected_action=False)):
        with pytest.raises(ValueError):
            gold.validate_local_review(result|changed,payload)


def test_local_review_copies_exact_source_and_rejects_foreign_spans():
    payload,result=review_fixture()
    before=copy.deepcopy(payload)
    checked=gold.validate_local_review(result,payload)
    assert payload==before
    assert "<개정 2025.1.1>" in checked["checked_items"][0]["source_support"][0]["quote"]
    assert checked["original_baseline_changed"] is False
    changed=copy.deepcopy(result)
    changed["condition_additions"][0]["support_span_ids"]=["OTHER-CASE"]
    with pytest.raises(ValueError,match="OUTSIDE_CASE"):
        gold.validate_local_review(changed,payload)


def test_normalized_coordinate_links_reject_changed_source_hash():
    original=source("휴가는 사전에 승인한다.")
    assert gold.normalized_support_links(original,[0,len(original["quote"])],original["quote"])["normalized_support_complete"] is True
    with pytest.raises(ValueError,match="hash"):
        gold.normalized_support_links(original,[0,len(original["quote"])],"휴가는 승인 없이 사용한다.")


def test_changed_normalization_is_reanchored_only_to_unique_same_binary_source():
    original=source("휴가는 사전에 승인한다. <개정 2025.1.1>")
    normalized="제5조\n휴가는사전에 승인한다.\n<개정 2025.1.1>\n"
    metadata=dict(unit_file_sha256="binary",normalized_text_sha256=gold.text_sha(normalized))
    result=gold.normalized_support_links(original,[0,len(original["quote"])],normalized,metadata)
    assert result["normalized_support_complete"] is True
    assert "<개정 2025.1.1>" in result["matches"][0]["quote_copied_from_normalized"]
    repeated=normalized+normalized
    metadata["normalized_text_sha256"]=gold.text_sha(repeated)
    assert gold.normalized_support_links(original,[0,len(original["quote"])],repeated,metadata)["normalized_support_complete"] is False


def test_compact_local_request_keeps_full_evidence_and_all_original_constraints():
    payload,_=review_fixture()
    payload.update(original_reference_answer="6개월 이상",original_expected_action="ANSWER_FROM_SOURCE",original_must_not_claim=["KTCS 규정"])
    payload["condition_addition_candidates"][0].update(text="일반 육아휴직 6개월 이상",question_quote="기간")
    request=gold.compact_review_request(dict(case_id="C",payload=payload))
    assert request["prohibitions"]==["KTCS 규정"]
    assert request["expected_action"]=="ANSWER_FROM_SOURCE"
    assert "".join(row["text"]for row in request["evidence"][0]["spans"])==payload["sources"][0]["full_text"]


def test_local_schema_requires_every_point_slot_and_code_never_fills_missing_support():
    payload,_=review_fixture()
    payload["condition_addition_candidates"][0]["question_quote"]="기간"
    payload["original_required_points"].append(dict(index=1,text="출산 직후 예외도 구분"))
    review_input=dict(case_id="C",payload=payload)
    schema=gold.compact_review_schema(review_input)
    assert schema["properties"]["p"]["required"]==["0","1"]
    value=dict(case_id="C",q="C",a="S",p={"0":dict(d="S",s=["E0-P0"])},c={"0":dict(d="E",s=["E0-P0"])},why="원문 기간")
    expanded=gold.expand_compact_review(value,review_input)
    with pytest.raises(ValueError,match="ORIGINAL_POINT_COVERAGE"):
        gold.validate_local_review(expanded,review_input)


def test_final_runtime_profile_accepts_directory_or_active_source_file(tmp_path):
    directory=tmp_path/"data"
    assert gold.runtime_data_directory(directory)==directory.resolve()
    assert gold.runtime_data_directory(directory/"active-sources.jsonl")==directory.resolve()
    with pytest.raises(ValueError,match="runtime data"):
        gold.runtime_data_directory(directory/"unrelated.jsonl")


def test_review_prompt_must_match_frozen_case_and_preserve_amendment_span():
    evidence=source("휴가는 사전에 승인한다.\n<개정 2025.1.1>\n")
    case=dict(case_id="C",question="휴가 승인 시점은?",reference_answer="사전 승인",expected_action="ANSWER_FROM_SOURCE",gold_evidence_ids=["E1"],evidence=[evidence],
              answer_rubric=dict(required_points=["사전 승인"],must_not_claim=["KTCS 규정"]))
    payload=dict(case_id="C",question=case["question"],original_reference_answer=case["reference_answer"],original_expected_action=case["expected_action"],
                 original_must_not_claim=case["answer_rubric"]["must_not_claim"],original_required_points=[dict(index=0,text="사전 승인",sha256=gold.text_sha("사전 승인"))],sources=gold.full_spans([evidence]))
    wrapped=dict(case_id="C",payload=payload,input_sha256=gold.text_sha(gold.canonical(payload)))
    assert gold.validate_review_inputs([wrapped],[case]) is True
    altered=copy.deepcopy(wrapped)
    altered["payload"]["question"]="휴가를 승인 없이 써도 되나요?"
    altered["input_sha256"]=gold.text_sha(gold.canonical(altered["payload"]))
    with pytest.raises(ValueError,match="BASELINE_CHANGED"):
        gold.validate_review_inputs([altered],[case])
    altered=copy.deepcopy(wrapped)
    altered["payload"]["sources"][0]["spans"][0]["text"]="휴가는 사전에 승인한다.\n"
    altered["input_sha256"]=gold.text_sha(gold.canonical(altered["payload"]))
    with pytest.raises(ValueError,match="SOURCE_TEXT_OR_VERSION"):
        gold.validate_review_inputs([altered],[case])
