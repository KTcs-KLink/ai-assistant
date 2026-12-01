"""Read-only live-profile checks; no model, embedding, or database calls."""
from collections import defaultdict
import hashlib
import json

import pytest

from server import hr_live_data as live


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv("KLINK_HR_LIVE_561", "1")
    monkeypatch.setenv("KLINK_SUPABASE_HOLD", "1")


@pytest.fixture
def real_profile(enabled):
    if not live.CORPUS.is_file() or not (live.DATA / "manifest.json").is_file():
        pytest.skip("Pinned read-only KTCS source package is not present in this environment")
    return live.corpus()[0]


def test_profile_requires_explicit_opt_in_and_database_hold(monkeypatch):
    for opt_in, hold in (("0", "1"), ("1", "0"), ("", "")):
        monkeypatch.setenv("KLINK_HR_LIVE_561", opt_in)
        monkeypatch.setenv("KLINK_SUPABASE_HOLD", hold)
        with pytest.raises(ValueError, match="LIVE_PROFILE_REQUIRES_EXPLICIT_HOLD"):
            live.corpus()


def test_real_scope_preserves_558_adds_only_three_and_excludes_header_and_remaining_holds(real_profile):
    actual = {row["id"] for row in real_profile}
    baseline = {row["id"] for row in live.rows(live.DATA / "baseline-source-view.jsonl")}
    header_holds = {row["id"] for row in live.rows(live.DATA / "baseline-structure-holds.jsonl")}
    inactive = {row["id"] for row in live.rows(live.DATA / "remaining-sources.jsonl")}
    assert len(real_profile) == len(actual) == 561
    # This frozen baseline view already excludes its one structure/header hold.
    assert len(baseline) == 558 and len(baseline | header_holds) == 559 and len(header_holds) == 1
    assert len(actual & baseline) == 558 and actual - baseline == live.NEW_IDS
    assert actual == (baseline - header_holds) | live.NEW_IDS
    assert not actual & (header_holds | inactive) and len(inactive) == 428
    assert all(row["company"] == "KEPCO" and row["human_approved"] is False
        and row["ktcs_applicable"] is False and row["answer_eligible"] is True
        and row["review_only"] is False and row["source_scope_reviewed"] is True for row in real_profile)
    missing_scope = {row["id"] for row in live.rows(live.DATA / "active-sources.jsonl") if not row.get("employee_scope")}
    assert all("적용 대상 확인 필요" in row["employee_scope"] for row in real_profile if row["id"] in missing_scope)


def test_real_active_sources_have_complete_canonical_window_coverage_without_reembedding(real_profile):
    allowed = {row["id"]: row for row in real_profile}
    windows_path = live.WORKSPACE / "outputs/kepco_hr_full_20261102/indexes/windows.jsonl"
    metadata_path = live.WORKSPACE / "outputs/kepco_hr_full_eval_960_20261102/indexes/windows_vectors.json"
    if not windows_path.is_file() or not metadata_path.is_file():
        pytest.skip("Pinned canonical vector metadata is not present")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    assert metadata["source_sha256"] == live.sha(live.CORPUS)
    assert metadata["windows_sha256"] == live.sha(windows_path)
    assert metadata["truncation"] is False and metadata["normalized"] is True
    intervals = defaultdict(list)
    all_ids, selected = [], 0
    with windows_path.open(encoding="utf-8") as stream:
        for line in stream:
            window = json.loads(line)
            all_ids.append(window["id"])
            source = allowed.get(window["unit_record_id"])
            if source is None:
                continue
            selected += 1
            start, end = window["start"], window["end"]
            assert window["retrieval_only"] is True
            assert 0 <= start < end <= len(source["text"])
            assert window["source_file_sha256"] == source["source_file_sha256"]
            assert hashlib.sha256(source["text"][start:end].encode()).hexdigest() == window["text_sha256"]
            intervals[source["id"]].append((start, end))
    assert metadata["ids"] == all_ids and len(all_ids) == len(set(all_ids))
    assert selected == 574 and set(intervals) == set(allowed)
    for identity, spans in intervals.items():
        cursor = 0
        text = allowed[identity]["text"]
        for start, end in sorted(spans):
            assert start <= cursor or not text[cursor:start].strip(), identity
            cursor = max(cursor, end)
        assert not text[cursor:].strip(), identity


def _temporary_manifest(tmp_path, monkeypatch, *, mutate=None, repin=False):
    if not (live.DATA / "manifest.json").is_file():
        pytest.skip("Pinned source manifest is not present")
    original = (live.DATA / "manifest.json").read_bytes()
    manifest = json.loads(original)
    if mutate:
        mutate(manifest)
        original = json.dumps(manifest, ensure_ascii=False).encode()
    (tmp_path / "manifest.json").write_bytes(original)
    for name in manifest["package_files"]:
        (tmp_path / name).write_bytes(b"tampered fixture bytes")
    monkeypatch.setattr(live, "DATA", tmp_path)
    if repin:
        # Isolate the semantic gate even when a hypothetical new manifest hash
        # is accepted. Production's hardcoded manifest remains unchanged.
        monkeypatch.setattr(live, "MANIFEST_SHA", hashlib.sha256(original).hexdigest())
    live._load.cache_clear()


def test_changed_manifest_is_rejected_before_loading_any_source_body(tmp_path, monkeypatch, enabled):
    _temporary_manifest(tmp_path, monkeypatch, mutate=lambda m: m.update(company="KTCS"))
    with pytest.raises(ValueError, match="LIVE_SOURCE_MANIFEST_CHANGED"):
        live.corpus()


def test_even_rehashed_manifest_cannot_claim_human_approval(tmp_path, monkeypatch, enabled):
    _temporary_manifest(tmp_path, monkeypatch, mutate=lambda m: m["counts"].update(human_approved=True), repin=True)
    with pytest.raises(ValueError, match="LIVE_SOURCE_SCOPE_INVALID"):
        live.corpus()


def test_same_manifest_cannot_hide_modified_package_file(tmp_path, monkeypatch, enabled):
    _temporary_manifest(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="LIVE_SOURCE_PACKAGE_CHANGED"):
        live.corpus()


def test_canonical_body_drift_is_rejected_without_changing_real_files(real_profile, monkeypatch):
    canonical_sources = live.canonical_sources
    identity = real_profile[0]["id"]
    def changed(allowed):
        records = canonical_sources(allowed)
        records[identity] = dict(records[identity], text=records[identity]["text"] + "changed")
        return records
    monkeypatch.setattr(live, "canonical_sources", changed)
    live._load.cache_clear()
    with pytest.raises(ValueError, match="LIVE_SOURCE_IDENTITY_OR_GATE_INVALID"):
        live.corpus()
    live._load.cache_clear()


@pytest.mark.parametrize("identity,narrow,other", [
    ("HF-16bebd935324b984ffdea497cb8f", "청원경찰 병가 기준", "내부회계 교육 기준"),
    ("HF-256139bb4f8135e6fc5a7366bbed", "경비인력 휴가 기준", "회계관리 교육 기준"),
    ("HF-c6e1eb7ab255ac0224136a37c0b2", "내부회계관리제도 교육 기준", "청원경찰 교육 기준"),
])
def test_only_three_additions_require_their_specialized_scope(identity, narrow, other):
    row = dict(id=identity)
    assert live.scope_matches("일반 직원 병가와 교육 기준을 알려 주세요", row) is False
    assert live.scope_matches(narrow, row) is True
    assert live.scope_matches(other, row) is False
    assert live.scope_matches("일반 직원 병가와 교육 기준", dict(id="ordinary-preserved-source")) is True


@pytest.mark.parametrize("identity", sorted(live.NEW_IDS))
def test_ambiguous_article_number_in_other_policy_cannot_unlock_specialized_source(identity):
    for question in ("취업규칙 제12조 병가와 교육 기준", "제111조 휴가 기준", "제117조 병가 기준"):
        assert live.scope_matches(question, dict(id=identity)) is False


@pytest.mark.parametrize("identity,question", [
    ("HF-16bebd935324b984ffdea497cb8f", "총무규정 제117조 병가 기준"),
    ("HF-256139bb4f8135e6fc5a7366bbed", "총무규정 제111조 휴가 기준"),
])
def test_named_policy_article_can_select_its_correct_specialized_addition(identity, question):
    assert live.scope_matches(question, dict(id=identity)) is True


def test_streamed_canonical_lookup_keeps_only_allowed_rows(tmp_path, monkeypatch):
    path = tmp_path / "canonical.jsonl"
    path.write_text('\n'.join(json.dumps(row) for row in [dict(id="ignored", text="not retained"), dict(id="allowed", text="original")]), encoding="utf-8")
    monkeypatch.setattr(live, "CORPUS", path)
    assert live.canonical_sources({"allowed"}) == {"allowed": dict(id="allowed", text="original")}


def test_streamed_canonical_lookup_rejects_duplicate_allowed_id(tmp_path, monkeypatch):
    path = tmp_path / "canonical.jsonl"
    path.write_text('\n'.join(json.dumps(dict(id="allowed", text=value)) for value in ("first", "different")), encoding="utf-8")
    monkeypatch.setattr(live, "CORPUS", path)
    with pytest.raises(ValueError, match="LIVE_CANONICAL_ID_DUPLICATE"):
        live.canonical_sources({"allowed"})
