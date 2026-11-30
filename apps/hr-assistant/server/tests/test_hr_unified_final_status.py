import importlib.util
from pathlib import Path
import pytest

script = Path(__file__).resolve().parents[2] / "scripts/build_hr_unified_final_status.py"
spec = importlib.util.spec_from_file_location("hr_unified_final_status_test", script)
status = importlib.util.module_from_spec(spec)
spec.loader.exec_module(status)


def row(key, candidate=True):
    return dict(id=key, unit_id="doc", document_title="document", text_sha256="body", source_file_sha256="binary", file_version_key="version",
                hr_candidate=candidate, five_domain_scope="IN_SCOPE", privacy_hold=False)


def fixture():
    source = [row("active"), row("scope"), row("native"), row("old"), row("other", False)]
    return (source, [row("active")], [row("active"),row("scope")], [row("native")],
            [dict(id="active",active=True),dict(id="scope",active=False,decision="OTHER_DOMAIN")], [row("active"),row("scope")])


def test_status_preserves_all_ids_and_keeps_queue_denominators_separate():
    inputs = fixture()
    rows, counts = status.derive_final_status(*inputs)
    assert {row["id"] for row in rows} == {row["id"] for row in inputs[0]}
    assert counts["initial_hr_review_queue"] == 2
    assert counts["new_scope_held"] == 1
    assert counts["initial_review_overlap_with_new_scope_held"] == 0
    assert counts["initial_review_also_original_native_held"] == 1
    assert counts["outside_original_eight_tasks"] == 1
    assert counts["remaining_hr_candidates_needing_review_or_privacy_handling"] == 2
    assert next(row for row in rows if row["id"] == "scope")["final_status"] == "OUTSIDE_ORIGINAL_EIGHT_HR_TASKS"
    invalid_inputs = list(fixture())
    invalid_inputs[4] = [dict(id="active",active=True),dict(id="scope",active=False,decision="REVIEW_REQUIRED",missing_or_invalid_proposal=True)]
    invalid_rows, _ = status.derive_final_status(*invalid_inputs)
    assert next(row for row in invalid_rows if row["id"] == "scope")["final_status"] == "MODEL_PROPOSAL_NOT_ACCEPTED_BY_SOURCE_CHECKS"


def test_duplicate_ids_and_overlapping_active_native_holds_fail_closed():
    inputs = list(fixture())
    inputs[0] = inputs[0] + [inputs[0][0]]
    with pytest.raises(ValueError,match="Duplicate"):
        status.derive_final_status(*inputs)
    inputs = list(fixture())
    inputs[3] = [row("active")]
    with pytest.raises(ValueError,match="Inconsistent"):
        status.derive_final_status(*inputs)
