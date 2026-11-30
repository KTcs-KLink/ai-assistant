import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("ollama_hr_data", Path(__file__).resolve().parents[2] / "scripts/ollama_hr_data.py")
data = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(data)


def test_heading_is_not_a_substantive_citation_and_merges_into_actual_first_clause():
    text = "제23조(휴가의 승인) \n① 상임이사는 사전에 사장의 승인을 받아 휴가를 사용할 수 있다.\n② 사장은 휴가일수 내 자의로 사용할 수 있다.\n"
    spans = data.source_spans(text)
    assert len(spans) == 2 and spans[0]["text"].startswith("제23조")
    assert all(s["citation_eligible"] for s in spans)
    assert "".join(s["text"] for s in spans) == text
    assert not data.substantive("제23조(휴가의 승인) \n")


def test_deleted_article_never_becomes_a_source():
    assert not data.substantive("제2조(직원 교육) 삭제 <개정 2020.1.1>\n")


def test_literal_repair_preserves_numbers_negation_and_exception_words():
    source = "① 직원은 6개월 이상 휴직할 수 있다. 다만, 출산 후에는 3개월 이상이다."
    result = data.literal_repair("직원은 6개월 이상\n휴직할 수 있다.", source)
    assert result["quote"] == "직원은 6개월 이상 휴직할 수 있다."
    assert data.literal_repair("직원은 3개월 이상 휴직할 수 있다.", source) is None
    assert data.literal_repair("직원은 6개월 이하 휴직할 수 있다.", source) is None


def test_repeated_support_is_not_silently_positioned():
    assert data.literal_repair("직원은 사전에 승인을 받아야 한다", "직원은 사전에 승인을 받아야 한다. 직원은 사전에 승인을 받아야 한다.") is None


def test_incomplete_numbered_items_and_native_holds_are_not_released():
    text = "제5조(파견자의 임금)\n① 대내파견자의 임금은 다음 각 호에 따라 지급한다.\n"
    source = dict(text=text, text_sha256=data.text_sha(text), source_file_sha256="a", kind="ARTICLE", quality_flags=[])
    proof = dict(source_text_sha256=source["text_sha256"], source_file_sha256="a", original_text_layer_verified=True, source_structure_verified=True, issues=[])
    errors = data.structural_errors(source, proof, True)
    assert "DANGLING_ENUMERATION_REQUIRED_ITEMS_MISSING" in errors
    assert "ORIGINAL_NATIVE_HOLD_RETAINED" in errors


def test_local_review_must_select_substantive_real_spans_and_correct_task_cues():
    text = "제1조(근로시간)\n① 직원의 근로시간은 1일 8시간이다.\n"
    packet = dict(source_id="R1", spans=data.source_spans(text), text_sha256=data.text_sha(text), source_file_sha256="a", file_version_key="v1")
    proposal = dict(source_id="R1", decision="HR_SUPPORTED", task_codes=["01.04"], employee_scope="직원", quote_span_ids=["S0"], context_sufficient=True, missing_information="", reason="직원의 근무시간")
    assert data.validate_proposal(proposal, packet)["quotes"][0]["quote"] == text
    with pytest.raises(ValueError, match="QUOTE_SPAN"):
        data.validate_proposal(proposal | dict(quote_span_ids=["made-up"]), packet)
    with pytest.raises(ValueError, match="TASK_HAS_NO_LITERAL"):
        data.validate_proposal(proposal | dict(task_codes=["01.07"]), packet)


def test_inherited_parent_font_flag_is_not_an_actual_child_glyph_error():
    text = "제1조(근로시간) 직원의 근로시간은 하루 8시간이다."
    source = dict(text=text, text_sha256=data.text_sha(text), source_file_sha256="a", kind="ARTICLE", quality_flags=["PRIVATE_USE_GLYPHS_UNMAPPED"])
    proof = dict(source_text_sha256=source["text_sha256"], source_file_sha256="a", original_text_layer_verified=True, source_structure_verified=True, issues=[])
    assert "UNRESOLVED_PRIVATE_USE_GLYPH" not in data.structural_errors(source, proof)
    source["text"] += chr(0xE000)
    source["text_sha256"] = data.text_sha(source["text"])
    proof["source_text_sha256"] = source["text_sha256"]
    assert "UNRESOLVED_PRIVATE_USE_GLYPH" in data.structural_errors(source, proof)


def test_every_scope_decision_including_other_requires_an_actual_source_span():
    text = "제1조(시행세칙) 세부적인 사항은 별도의 시행세칙에 따른다."
    packet = dict(source_id="R1", spans=data.source_spans(text), text_sha256=data.text_sha(text), source_file_sha256="a", file_version_key="v1")
    proposal = dict(source_id="R1", decision="OTHER_DOMAIN", task_codes=[], employee_scope="", quote_span_ids=[], context_sufficient=False, missing_information="세칙", reason="직접 업무가 명시되지 않음")
    assert data.schema(packet)["properties"]["quote_span_ids"]["minItems"] == 1
    with pytest.raises(ValueError, match="LITERAL_SOURCE_SUPPORT_REQUIRED"):
        data.validate_proposal(proposal, packet)


def test_review_packet_must_preserve_the_complete_source_and_version():
    text = "제1조(근로시간)\n① 직원의 근로시간은 1일 8시간이다.\n② 다만, 교대근무자는 별도로 정한다.\n"
    source = dict(id="R1", text=text, text_sha256=data.text_sha(text), source_file_sha256="original", file_version_key="v1")
    packet = dict(source_id="R1", text_sha256=source["text_sha256"], source_file_sha256="original", file_version_key="v1",
                  spans=data.source_spans(text), all_article_text_supplied=True)
    data.verify_packet(packet, source)
    with pytest.raises(ValueError, match="COMPLETE_UNMODIFIED_ARTICLE"):
        data.verify_packet(packet | dict(spans=packet["spans"][:1]), source)
    with pytest.raises(ValueError, match="IDENTITY_MISMATCH"):
        data.verify_packet(packet | dict(file_version_key="v2"), source)


def test_transport_hold_stops_but_semantic_hold_does_not_trigger_retries():
    assert data.transport_failure(dict(error_class="TimeoutError"))
    assert data.transport_failure(dict(error_class="URLError"))
    assert not data.transport_failure(dict(error_class="ValueError", code="REQUIRED_CONTEXT_NOT_RESOLVED"))


def test_contradictory_other_label_is_review_hold_without_rewriting_raw_response():
    proposal = dict(decision="OTHER_DOMAIN", missing_information="별표 3 필요", reason="대상이 없어 REVIEW_REQUIRED로 처리")
    assert data.scope_consistency_errors(proposal) == ["OTHER_DOMAIN_HAS_UNRESOLVED_REQUIRED_CONTEXT", "DECISION_CONTRADICTS_EXPLICIT_REASON_LABEL"]
    assert proposal["decision"] == "OTHER_DOMAIN"
    assert not data.scope_consistency_errors(dict(decision="OTHER_DOMAIN", missing_information="", reason="외부 용역 계약의 대금 지급 절차"))


def test_frozen_marker_detects_artifact_mutation_without_rewriting_it(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "OUT", tmp_path)
    data.writel(tmp_path / "active-sources.jsonl", [dict(id="R1")])
    data.write(tmp_path / "preparation.json", dict(original_checks={}))
    data.write(tmp_path / "manifest.json", dict(package_files={"active-sources.jsonl": data.sha(tmp_path / "active-sources.jsonl")}))
    data.write(tmp_path / "ready-for-evaluation.json", dict(state="FROZEN_FOR_960", openai_api_calls=0, supabase_ingestion="HOLD",
               manifest_sha256=data.sha(tmp_path / "manifest.json"), active_sources_sha256=data.sha(tmp_path / "active-sources.jsonl")))
    data.verify_frozen_package()
    (tmp_path / "active-sources.jsonl").write_text('changed', encoding="utf-8")
    with pytest.raises(ValueError, match="HASH_MISMATCH"):
        data.verify_frozen_package()
    assert (tmp_path / "active-sources.jsonl").read_text(encoding="utf-8") == 'changed'


def test_freeze_cannot_race_an_unfinished_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "OUT", tmp_path)
    data.write(tmp_path / "review-process.json", dict(pid=1))
    with pytest.raises(ValueError, match="WORKER_AND_LAUNCHER_EXIT_REQUIRED"):
        data.freeze()
    assert not (tmp_path / "ready-for-evaluation.json").exists()


def test_frozen_reuse_rechecks_current_protected_input_and_source_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "OUT", tmp_path)
    original = tmp_path / "source.pdf"
    original.write_bytes(b"original-source")
    protected = tmp_path / "prior-gold.jsonl"
    protected.write_bytes(b"frozen-gold")
    data.writel(tmp_path / "active-sources.jsonl", [dict(id="R1")])
    data.write(tmp_path / "preparation.json", dict(original_checks={"source":dict(path=str(original), expected_sha256=data.sha(original))}))
    data.write(tmp_path / "manifest.json", dict(package_files={}, input_hashes={str(protected):data.sha(protected)}))
    data.write(tmp_path / "ready-for-evaluation.json", dict(state="FROZEN_FOR_960", openai_api_calls=0, supabase_ingestion="HOLD",
               manifest_sha256=data.sha(tmp_path / "manifest.json"), active_sources_sha256=data.sha(tmp_path / "active-sources.jsonl")))
    data.verify_frozen_package()
    protected.write_bytes(b"changed-gold")
    with pytest.raises(ValueError, match="PROTECTED_INPUT_CHANGED"):
        data.verify_frozen_package()
    protected.write_bytes(b"frozen-gold")
    original.write_bytes(b"changed-source")
    with pytest.raises(ValueError, match="ORIGINAL_SNAPSHOT_CHANGED"):
        data.verify_frozen_package()


def test_existing_completed_review_with_task_label_scope_becomes_effective_hold_without_raw_mutation(tmp_path, monkeypatch):
    # Actual source shape: a source-only safety-training clause includes hiring
    # training but the old model put the task name in the employee-scope field.
    text = "제21조(근로자에 대한 안전보건교육)\n① 근로자에 대한 안전보건교육은 정기교육, 채용 시 교육, 작업내용 변경 시 교육, 특별교육, 물질안전·보건교육 등으로 구분한다.\n② 근로자에 대한 안전보건교육별 교육 대상과 시간은 규칙 [별표 4]에 따른다.\n"
    source = dict(id="source-fixture", text=text, text_sha256=data.text_sha(text), source_file_sha256="original-fixture", file_version_key="version-fixture")
    packet = dict(source_id=source["id"], text_sha256=source["text_sha256"], source_file_sha256=source["source_file_sha256"],
                  file_version_key=source["file_version_key"], spans=data.source_spans(text), all_article_text_supplied=True)
    proposal = dict(source_id=source["id"], decision="HR_SUPPORTED", task_codes=["01.01"], employee_scope="채용",
                    quote_span_ids=["S0", "S1"], context_sufficient=True, missing_information="", reason="채용 시 교육에 대한 조문")
    for label in ("채용", "01.01", "HR_SUPPORTED"):
        with pytest.raises(ValueError, match="EMPLOYEE_SCOPE_IS_TASK_LABEL"):
            data.validate_proposal(proposal | dict(employee_scope=label), packet)
    # The narrow guard must not introduce a guessed list of permitted people.
    data.validate_proposal(proposal | dict(employee_scope="채용지원자"), packet)
    monkeypatch.setattr(data, "OUT", tmp_path)
    baseline = tmp_path / "baseline"
    monkeypatch.setattr(data, "BASE", baseline)
    data.write(baseline / "manifest.json", dict(fixture=True))
    prepared = dict(protected_input_hashes={}, baseline_new_structure_holds=0)
    monkeypatch.setattr(data, "prepare", lambda: prepared)
    data.write(tmp_path / "preparation.json", prepared)
    data.writel(tmp_path / "source-records.jsonl", [source])
    data.writel(tmp_path / "semantic-review-inputs.jsonl", [packet])
    data.writel(tmp_path / "data-repair-ledger.jsonl", [dict(id=source["id"], code_blockers=[])])
    for name in ("baseline-source-view.jsonl", "literal-repairs.jsonl", "baseline-structure-holds.jsonl"):
        data.writel(tmp_path / name, [])
    record = dict(id=source["id"], status="completed", proposal=proposal, raw_proposal=proposal,
                  receipt=dict(id="receipt-fixture", status="completed"))
    record_path = tmp_path / "reviews" / "source-fixture.json"
    data.write(record_path, record)
    before = record_path.read_bytes()
    summary = data.finalize()  # The fresh freeze child calls this revalidation.
    after = next(data.rows(tmp_path / "source-status-after.jsonl"))
    assert after["local_raw_decision"] == "HR_SUPPORTED"
    assert after["local_decision"] is None and after["newly_active"] is False
    assert after["final_review_code_blockers"] == ["EMPLOYEE_SCOPE_IS_TASK_LABEL"]
    assert summary["new_active_sources"] == 0
    assert record_path.read_bytes() == before
