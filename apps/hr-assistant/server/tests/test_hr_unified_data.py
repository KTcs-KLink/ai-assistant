"""Contract checks for the fail-closed source package boundary."""
import pytest

from server import hr_unified_data as data


def allowed(key="allowed"):
    return dict(id=key, text_sha256="body", source_file_sha256="binary", file_version_key="version")


def proposal(key="allowed", **changes):
    return dict(id=key, source_text_sha256="body", source_file_sha256="binary", version="version") | changes


def test_current_only_held_source_cannot_be_reintroduced_by_union():
    rows = [allowed()]
    held = [dict(id="current-only")]
    proposals = {"allowed": proposal(), "current-only": proposal("current-only", action="hold")}
    assert data.validate_memberships(rows, held, proposals) == {"allowed"}
    with pytest.raises(ValueError):
        data.validate_memberships(rows + [allowed("current-only")], held, proposals)


@pytest.mark.parametrize("change", [dict(source_text_sha256="changed"), dict(source_file_sha256="changed"), dict(version="changed")])
def test_same_id_does_not_authorize_changed_body_binary_or_version(change):
    with pytest.raises(ValueError):
        data.validate_memberships([allowed()], [], {"allowed": proposal(**change)})


def test_missing_or_duplicate_source_fails_closed():
    with pytest.raises(ValueError):
        data.validate_memberships([allowed(), allowed()], [], {"allowed": proposal()})
    with pytest.raises(ValueError):
        data.validate_memberships([], [], {"allowed": proposal()})


def test_different_corpus_is_rejected_before_reading_package(tmp_path):
    with pytest.raises(ValueError):
        data.load_verified_package(tmp_path / "substitute.jsonl")


def test_unified_profile_cannot_escape_ktcs_output_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("KLINK_UNIFIED_DATA_DIR", str(tmp_path))
    with pytest.raises(ValueError):
        data.package_directory()


def scope_module():
    import importlib.util
    from pathlib import Path
    script = Path(__file__).resolve().parents[2] / "scripts/review_hr_unified_scope.py"
    spec = importlib.util.spec_from_file_location("unified_scope_review_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def scope_source(text="공사 직원의 휴가 신청은 사전에 승인을 받아야 한다."):
    return dict(id="source", text=text, text_sha256="body", source_file_sha256="file", file_version_key="version")


def scope_proposal(quote="직원의 휴가 신청은 사전에 승인을 받아야 한다."):
    return dict(source_id="source", decision="HR_SUPPORTED", task_codes=["01.05"], employee_scope="공사 직원",
                reason="직원 휴가의 사전 승인 절차", quotes=[dict(quote=quote, start=0, end=len(quote))])


def test_provider_offset_is_repaired_only_for_unique_exact_source_quote():
    module = scope_module()
    result = module.validate(scope_proposal(), scope_source())
    assert result["quotes"][0]["start"] == 3
    assert result["quotes"][0]["offset_corrected_from_unique_exact_quote"] is True
    quote = scope_proposal()["quotes"][0]["quote"]
    with pytest.raises(ValueError, match="AMBIGUOUS"):
        module.validate(scope_proposal(), scope_source("공사 " + quote + " 또 " + quote))


def test_new_task_code_or_invented_quote_cannot_activate_source():
    module = scope_module()
    item = scope_proposal()
    item["task_codes"] = ["01.09"]
    with pytest.raises(ValueError, match="TASK_CODE"):
        module.validate(item, scope_source())
    with pytest.raises(ValueError, match="QUOTE_MISMATCH"):
        module.validate(scope_proposal("직원의 휴가는 승인 없이 사용할 수 있다."), scope_source())


def test_hr_proposal_requires_applicability_scope_and_task():
    module = scope_module()
    for changes in (dict(task_codes=[]), dict(employee_scope="")):
        with pytest.raises(ValueError, match="HR_SCOPE"):
            module.validate(scope_proposal() | changes, scope_source())


def test_runtime_rechecks_new_scope_quote_and_original_eight_tasks():
    source = scope_source()
    proposal = scope_module().validate(scope_proposal(), source)
    decision = dict(active=True, semantic_review_is_new=True, proposal=proposal)
    data.validate_activation_decision(decision, source)
    changed = proposal | dict(task_codes=["01.09"])
    with pytest.raises(ValueError):
        data.validate_activation_decision(decision | dict(proposal=changed), source)
    changed = proposal | dict(quotes=[dict(quote="휴가는 승인 없이 사용할 수 있다.", start=3, end=20)])
    with pytest.raises(ValueError):
        data.validate_activation_decision(decision | dict(proposal=changed), source)


def fixed_span_module():
    import importlib.util
    from pathlib import Path
    script = Path(__file__).resolve().parents[2] / "scripts/review_hr_unified_quote_spans.py"
    spec = importlib.util.spec_from_file_location("unified_fixed_span_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixed_span_proposal(span_id):
    return dict(source_id="source", decision="HR_SUPPORTED", task_codes=["01.05"], employee_scope="공사 직원",
                support_span_ids=[span_id], needs_missing_context=False, reason="직원 휴가의 승인 조건")


def test_fixed_spans_preserve_amendment_note_and_code_copies_exact_text():
    module = fixed_span_module()
    source = scope_source("공사 직원의 휴가 신청은 사전에 승인을 받아야 한다.\n<개정 2025.1.1>\n")
    spans = module.spans(source)
    assert "".join(row["text"] for row in spans) == source["text"]
    proposal = module.copy_support(fixed_span_proposal(spans[0]["id"]), source, spans)
    assert proposal["quotes"][0]["quote"] == source["text"]
    assert "<개정 2025.1.1>" in proposal["quotes"][0]["quote"]
    assert proposal["quotes"][0]["copied_by_code"] is True


def test_fixed_spans_reject_other_source_and_missing_dependency_context():
    module = fixed_span_module()
    source = scope_source()
    spans = module.spans(source)
    with pytest.raises(ValueError, match="CROSS_SOURCE"):
        module.copy_support(fixed_span_proposal("different-source:S0"), source, spans)
    with pytest.raises(ValueError, match="CONTEXT_UNCONFIRMED"):
        module.copy_support(fixed_span_proposal(spans[0]["id"]) | dict(needs_missing_context=True), source, spans)
