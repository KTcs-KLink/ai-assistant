"""Fail-closed, read-only loader for the audited local HR sidecar package.

This package reuses source reviews; it never grants human/company approval.
"""
from __future__ import annotations

from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path

from .hr_paths import WORKSPACE
DATA = WORKSPACE / "outputs/klink_hr_unified_20261110/data"
CORPUS = WORKSPACE / "outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl"
SCHEMA = "klink-hr-unified-data-v1"


def package_directory():
    root = WORKSPACE / "outputs/klink_hr_unified_20261110"
    configured = os.getenv("KLINK_UNIFIED_DATA_DIR")
    directory = Path(configured).resolve() if configured else ((root / "data-v2") if (root / "data-v2/manifest.json").is_file() else DATA).resolve()
    if not directory.is_relative_to(root.resolve()) or directory == root.resolve():
        raise ValueError("통합 원문 패키지는 지정한 KTCS 결과 폴더 안에서만 읽어요.")
    return directory


def file_sha(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def read_jsonl(path):
    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def source_signature(row):
    return (row.get("id", row.get("source_id")), row.get("text_sha256", row.get("source_text_sha256")),
            row["source_file_sha256"], row.get("file_version_key", row.get("version")))


def validate_memberships(allowed, held, proposals):
    """An excluded current source may not leak back through a naive union."""
    allowed_ids = {row["id"] for row in allowed}
    held_ids = {row["id"] for row in held}
    if len(allowed_ids) != len(allowed) or allowed_ids & held_ids:
        raise ValueError("허용·보류 원문의 중복 상태가 일치하지 않아요.")
    proposed_allowed = {key for key, row in proposals.items() if row.get("action", "include") != "hold"}
    if proposed_allowed != allowed_ids or set(proposals) != allowed_ids | held_ids:
        raise ValueError("검토 제안과 실제 허용 원문이 일치하지 않아요.")
    for row in allowed:
        if source_signature(row) != source_signature(proposals[row["id"]]):
            raise ValueError("허용 원문의 본문·파일·버전이 검토 기록과 달라요.")
    return allowed_ids


def validate_activation_decision(decision, source):
    if not decision["active"] or not decision.get("semantic_review_is_new"):
        return
    proposal = decision.get("proposal") or {}
    codes = proposal.get("task_codes", [])
    if (proposal.get("decision") != "HR_SUPPORTED" or not codes
            or any(code not in {f"01.{value:02}" for value in range(1, 9)} for code in codes)
            or not proposal.get("employee_scope", "").strip()
            or proposal.get("source_id") != source["id"]
            or source_signature(source) != source_signature(proposal)
            or not proposal.get("quotes")):
        raise ValueError("활성 인사 원문의 업무·적용대상·출처 검토가 일치하지 않아요.")
    for quote in proposal["quotes"]:
        start, end = quote["start"], quote["end"]
        if not (0 <= start < end <= len(source["text"]) and source["text"][start:end] == quote["quote"]):
            raise ValueError("활성 인사 원문의 근거 인용과 위치가 달라요.")


@lru_cache(maxsize=3)
def _fingerprint_paths(directory_text, pointer_stamps):
    """Resolve the immutable manifest's path list once, not on every search.

    A changed manifest/inventory/map rebuilds this list. Every protected file is
    still stat-checked by fingerprint(), and any change triggers full SHA checks.
    """
    directory=Path(directory_text)
    manifest=directory/'manifest.json'
    inventory=directory/'baseline-inventory.json'
    paths=[manifest,inventory]
    if inventory.is_file():
        baseline = json.loads(inventory.read_text(encoding="utf-8"))
        paths.extend(Path(row["path"]) for row in baseline["files"])
    if manifest.is_file():
        names = json.loads(manifest.read_text(encoding="utf-8"))["package_files"]
        if any(Path(name).name != name for name in names):
            raise ValueError("통합 패키지 파일 경로가 올바르지 않아요.")
        paths.extend(directory / name for name in names if directory / name not in paths)
        snapshot_map = directory / "original_source_map.json"
        if "original_source_map.json" in names:
            snapshot_root=(directory/'original-snapshot').resolve()
            for row in json.loads(snapshot_map.read_text(encoding="utf-8"))["files"]:
                snapshot = (directory / row["snapshot_relative_path"]).resolve()
                if not snapshot.is_relative_to(snapshot_root):
                    raise ValueError("보존 원본 사본의 경로가 올바르지 않아요.")
                paths.append(snapshot)
    return tuple(paths)


def fingerprint(corpus_path=None):
    if Path(corpus_path or CORPUS).resolve() != CORPUS.resolve():
        raise ValueError("통합 인사는 보존된 한전 원문만 사용해요.")
    directory=package_directory()
    pointers=[]
    for name in ('manifest.json','baseline-inventory.json','original_source_map.json'):
        path=directory/name
        if path.is_file():
            stat=path.stat()
            pointers.append((str(path),stat.st_mtime_ns,stat.st_size))
    stamps=[]
    for path in _fingerprint_paths(str(directory),tuple(pointers)):
        stat=path.stat()
        stamps.append((str(path),stat.st_mtime_ns,stat.st_size))
    return tuple(stamps)


@lru_cache(maxsize=2)
def _load(stamps):
    directory = Path(stamps[0][0]).parent
    expected=os.getenv('KLINK_UNIFIED_DATA_SHA')
    if expected and file_sha(directory/'manifest.json')!=expected:
        raise ValueError('실행할 때 고정한 통합 자료 버전과 현재 파일이 달라요.')
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    v2 = manifest.get("schema") in {"klink-hr-unified-data-v2", "klink-hr-unified-data-v3"}
    if (manifest.get("schema") not in {SCHEMA, "klink-hr-unified-data-v2", "klink-hr-unified-data-v3"} or manifest.get("company") != "KEPCO"
            or manifest.get("human_approved") is not False or manifest.get("ktcs_applicable") is not False
            or manifest.get("source_currentness_verified") is not False or manifest.get("supabase_ingestion") != "HOLD"):
        raise ValueError("통합 원문 검토의 회사·승인 상태가 일치하지 않아요.")
    for name, expected in manifest["package_files"].items():
        if Path(name).name != name or file_sha(directory / name) != expected:
            raise ValueError("통합 원문 패키지의 내용이 달라졌어요.")
    if "original_source_map.json" in manifest["package_files"]:
        snapshots = json.loads((directory / "original_source_map.json").read_text(encoding="utf-8"))
        if snapshots["source_documents"] != 203 or len(snapshots["files"]) != 203:
            raise ValueError("보존 원본 사본의 수가 달라졌어요.")
        for row in snapshots["files"]:
            if file_sha(directory / row["snapshot_relative_path"]) != row["sha256"]:
                raise ValueError("보존 원본 사본의 해시가 달라졌어요.")
    inventory = json.loads((directory / "baseline-inventory.json").read_text(encoding="utf-8"))
    for row in inventory["files"]:
        if file_sha(row["path"]) != row["sha256"]:
            raise ValueError("보존된 원본·청크·벡터·평가 자료가 달라졌어요.")
    if file_sha(CORPUS) != manifest["source_corpus_sha256"]:
        raise ValueError("통합 원문의 기준 청크가 달라졌어요.")
    overlay = json.loads((directory / "clean-overlay.json").read_text(encoding="utf-8"))
    rows = overlay["promotions"] + overlay["existing_source_reviews"]
    proposals = {row["id"]: row for row in rows}
    if len(proposals) != len(rows):
        raise ValueError("통합 원문 검토 ID가 중복됐어요.")
    allowed = list(read_jsonl(directory / "allowed-sources.jsonl"))
    candidate = list(read_jsonl(directory / ("candidate-sources.jsonl" if v2 else "allowed-sources.jsonl")))
    original_held = list(read_jsonl(directory / ("original-held-sources.jsonl" if v2 else "held-sources.jsonl")))
    candidate_ids = validate_memberships(candidate, original_held, proposals)
    allowed_ids = {row["id"] for row in allowed}
    if not allowed_ids <= candidate_ids or len(allowed_ids) != len(allowed):
        raise ValueError("실제 답변 허용 원문이 검토 후보 범위를 벗어났어요.")
    if len(candidate_ids) != 873 or len(original_held) != 18:
        raise ValueError("검증된 통합 원문의 수가 달라졌어요.")
    if v2:
        decisions = {row["id"]: row for row in read_jsonl(directory / "activation-decisions.jsonl")}
        if set(decisions) != candidate_ids or {key for key, row in decisions.items() if row["active"]} != allowed_ids:
            raise ValueError("업무 범위 재검토와 실제 활성 원문이 일치하지 않아요.")
        for row in allowed:
            if source_signature(row) != source_signature(proposals[row["id"]]):
                raise ValueError("활성 원문의 본문·파일·버전이 달라요.")
    view_rows = list(read_jsonl(directory / "runtime-source-units.jsonl"))
    if len(view_rows) != len(proposals) or {row["id"] for row in view_rows} != set(proposals):
        raise ValueError("통합 원문의 실제 본문 목록이 일치하지 않아요.")
    for row in view_rows:
        if hashlib.sha256(row["text"].encode()).hexdigest() != row["text_sha256"]:
            raise ValueError("통합 원문의 본문 해시가 달라졌어요.")
        if source_signature(row) != source_signature(proposals[row["id"]]):
            raise ValueError("통합 원문과 검토 기록의 버전이 달라졌어요.")
        if v2 and row["id"] in decisions:
            validate_activation_decision(decisions[row["id"]], row)
    return dict(source_view=directory / "runtime-source-units.jsonl", proposals=proposals,
                allowed_ids=allowed_ids, candidate_ids=candidate_ids, manifest=manifest)


def load_verified_package(corpus_path=None):
    return _load(fingerprint(corpus_path))
