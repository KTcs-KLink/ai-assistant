"""Build a source-preserving HR audit sidecar; no API calls or embeddings."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parent
sys.path.insert(0, str(REPO))
from server.hr_unified_data import SCHEMA, file_sha, read_jsonl, source_signature, validate_memberships

DATA = WORKSPACE / "outputs/klink_hr_unified_20261110/data"
EXPANDED = WORKSPACE / "outputs/klink_hr_corpus_expansion_20261107"
BASE = WORKSPACE / "outputs/kepco_hr_full_20261102"
NORMALIZED = WORKSPACE / "outputs/kepco_parsed_normalized_20261025"
CORPUS = BASE / "data/reviewed_units.jsonl"
CURRENT = WORKSPACE / "outputs/klink_hr_source_expansion_20261107/source-manifest-v2.json"
CLASSIFICATION = WORKSPACE / "outputs/klink_five_domain_scope_20261109/unit-classification.jsonl"


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(name, value):
    (DATA / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def writel(name, rows):
    with (DATA / name).open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def inventory_paths():
    paths = {}
    docs = list(read_jsonl(NORMALIZED / "data/documents.jsonl"))
    assert len(docs) == 203
    for row in docs:
        for role, path, expected in (
            ("original", Path(row["original_local_path"]), row["unit_file_sha256"]),
            ("normalized", NORMALIZED / row["normalized_text_path"], row["normalized_text_sha256"]),
            ("raw_text", NORMALIZED / row["raw_text_path"], row["raw_text_sha256"]),
        ):
            paths[str(path.resolve())] = dict(path=str(path.resolve()), role=role, expected_sha256=expected)
    core = [CORPUS, BASE / "data/units.jsonl", BASE / "data/documents.jsonl", BASE / "data/parents.jsonl",
            BASE / "indexes/windows.jsonl", NORMALIZED / "data/documents.jsonl", NORMALIZED / "data/block_map.jsonl",
            WORKSPACE / "outputs/kepco_hr_full_eval_960_20261102/indexes/windows.npy",
            WORKSPACE / "outputs/kepco_hr_full_eval_960_20261102/indexes/windows_vectors.json", CURRENT, CLASSIFICATION]
    for folder in ("kepco_hr_gold_960_20261102", "kepco_hr_gold_240_20261026"):
        core.extend((WORKSPACE / "outputs" / folder / "data").glob("*"))
    for name in ("review-overlay.json", "original-proofs.jsonl", "review-protocol.json", "runtime-source-units.jsonl", "review-final-ledger.jsonl"):
        core.append(EXPANDED / name)
    for name in ("table-review.jsonl", "table-body-links.jsonl", "verification.json"):
        core.append(WORKSPACE / "outputs/klink_table_body_review_20261109" / name)
    for path in core:
        if path.is_file():
            paths[str(path.resolve())] = dict(path=str(path.resolve()), role="frozen_input")
    for index, item in enumerate(paths.values(), 1):
        digest = file_sha(item["path"])
        if item.get("expected_sha256") and digest != item["expected_sha256"]:
            raise ValueError("Original inventory mismatch: " + item["path"])
        item["sha256"] = digest
        item["bytes"] = Path(item["path"]).stat().st_size
        if index % 100 == 0:
            print(json.dumps(dict(stage="baseline_hashes", checked=index, total=len(paths))), flush=True)
    return list(paths.values()), {row["unit_id"]: row for row in docs}


@lru_cache(maxsize=8)
def normalized(uid):
    return (NORMALIZED / "normalized_text" / (uid + ".txt")).read_text(encoding="utf-8")


def verify_mapping(row):
    source = normalized(row["unit_id"])
    if hashlib.sha256(row["text"].encode()).hexdigest() != row["text_sha256"]:
        raise ValueError("Source body hash mismatch: " + row["id"])
    spans = row.get("source_parts", [])
    if not spans:
        raise ValueError("Missing source mapping: " + row["id"])
    for part in spans:
        a, b = part["excerpt_text_range"]
        x, y = part["source_normalized_range"]
        if not (0 <= a < b <= len(row["text"]) and 0 <= x < y <= len(source) and row["text"][a:b] == source[x:y]):
            raise ValueError("Source offset mismatch: " + row["id"])
    if any(row["text"][a:b].strip() for a, b in row.get("source_mapping_uncovered_ranges", [])):
        raise ValueError("Unmapped policy text: " + row["id"])


def verify_preserved():
    baseline = read(DATA / "baseline-inventory.json")
    changed = [row["path"] for row in baseline["files"] if file_sha(row["path"]) != row["sha256"]]
    result = dict(files_checked=len(baseline["files"]), originals_checked=sum(row["role"] == "original" for row in baseline["files"]),
                  changed_files=changed, passed=not changed, source_action="PRESERVE", supabase_ingestion="HOLD")
    write("preservation-after.json", result)
    if changed:
        raise ValueError("Preserved inputs changed")
    print(json.dumps(result), flush=True)


def build():
    if (DATA / "manifest.json").exists():
        raise SystemExit("Existing audit package is immutable; use --verify-preserved.")
    DATA.mkdir(parents=True, exist_ok=True)
    inventory, documents = inventory_paths()
    write("baseline-inventory.json", dict(recorded_at=datetime.now(timezone.utc).isoformat(), files=inventory, original_documents=203))
    overlay = read(EXPANDED / "review-overlay.json")
    assert overlay["source_corpus_sha256"] == file_sha(CORPUS)
    assert overlay["original_proof_sha256"] == file_sha(EXPANDED / "original-proofs.jsonl")
    assert overlay["semantic_review_protocol_sha256"] == file_sha(EXPANDED / "review-protocol.json")
    assert overlay["runtime_view_sha256"] == file_sha(EXPANDED / "runtime-source-units.jsonl")
    assert overlay["human_approved"] is False and overlay["ktcs_applicable"] is False
    proposals = {row["id"]: row for row in overlay["promotions"] + overlay["existing_source_reviews"]}
    assert len(proposals) == 891
    allowed_ids = {key for key, row in proposals.items() if row.get("action", "include") != "hold"}
    current_ids = {row["id"] for row in read(CURRENT)["units"] if row["answer_eligible"]}
    proofs = {row["id"]: row for row in read_jsonl(EXPANDED / "original-proofs.jsonl")}
    view = {row["id"]: row for row in read_jsonl(EXPANDED / "runtime-source-units.jsonl")}
    classes = {row["id"]: row for row in read_jsonl(CLASSIFICATION)}
    ledger = {row["id"]: row for row in read_jsonl(EXPANDED / "review-final-ledger.jsonl")}
    allowed, held, backlog, anchors, versions = [], [], [], [], {}
    fresh_rows = {}
    for index, row in enumerate(read_jsonl(CORPUS), 1):
        key = row["id"]
        c = classes[key]
        hr_paths = [code for code in c.get("direct_paths", []) + c.get("related_paths", []) if code.startswith("01.")]
        candidate = bool(hr_paths or key in proposals or row.get("decision") in {"HR", "MIXED"})
        entry = dict(id=key, unit_id=row["unit_id"], document_title=row["document_title"],
                     text_sha256=row["text_sha256"], source_file_sha256=row["source_file_sha256"], file_version_key=row["file_version_key"],
                     current_answer_allowed=key in current_ids, unified_answer_allowed=key in allowed_ids,
                     five_domain_scope=c["scope_decision"], hr_task_paths=sorted(set(hr_paths)),
                     hr_candidate=candidate, privacy_hold=c.get("privacy_hold", False),
                     existing_vector_windows=c.get("existing_search_windows", 0),
                     held_reasons=proposals.get(key, {}).get("issues", []) or ledger.get(key, {}).get("reasons", []),
                     human_approved=False, ktcs_applicable=False)
        if entry["privacy_hold"]:
            entry["status"] = "PRIVACY_HOLD"
        elif key in allowed_ids:
            entry["status"] = "REVALIDATED_PRIOR_AUTOMATIC_SOURCE_REVIEW"
        elif key in proposals:
            entry["status"] = "ORIGINAL_STRUCTURE_OR_LAYOUT_HOLD"
        elif candidate:
            entry["status"] = "HR_CANDIDATE_REVIEW_NOT_ANSWER_AUTHORIZED"
        else:
            entry["status"] = "OUTSIDE_HR_CANDIDATE_SET_OR_UNRESOLVED_CLASSIFICATION"
        backlog.append(entry)
        if key not in proposals:
            continue
        fresh_rows[key] = row
        assert source_signature(row) == source_signature(proposals[key])
        assert row["source_file_sha256"] == documents[row["unit_id"]]["unit_file_sha256"]
        assert all(row[field] == view[key][field] for field in view[key])
        proof = proofs[key]
        assert proof["source_text_sha256"] == row["text_sha256"] and proof["source_file_sha256"] == row["source_file_sha256"]
        if key in allowed_ids:
            verify_mapping(row)
            assert proof["issues"] == [] and proof["original_text_layer_verified"] is True and proof["source_structure_verified"] is True
            proposal = proposals[key]
            for span in proposal.get("support_ranges", []):
                assert hashlib.sha256(row["text"][span["start"]:span["end"]].encode()).hexdigest() == span["sha256"]
            record = entry | dict(original_proof_sha256=hashlib.sha256(json.dumps(proof, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                                 fresh_normalized_offsets_verified=True, original_binary_hash_revalidated=True,
                                 native_text_layer_review="RETAINED_VERIFIED_PROOF_WITH_FRESH_IDENTICAL_BINARY_HASH",
                                 recovered_structure=proposal.get("recovered_structure"), source_role=proposal.get("source_role", "policy_article"))
            allowed.append(record)
            anchors.append(dict(id=key, unit_id=row["unit_id"], source_file_sha256=row["source_file_sha256"], file_version_key=row["file_version_key"],
                                source_parts=row["source_parts"], source_mapping_uncovered_ranges=row.get("source_mapping_uncovered_ranges", []),
                                recovered_structure=proposal.get("recovered_structure"), human_approved=False))
            title_key = re.sub(r"\s", "", re.sub(r"[_ -]+\d{6,8}$", "", row["document_title"]))
            versions.setdefault(title_key, set()).add(row["file_version_key"])
        else:
            held.append(entry | dict(issues=proposals[key]["issues"]))
        if len(fresh_rows) % 100 == 0:
            print(json.dumps(dict(stage="source_revalidation", checked=len(fresh_rows), total=891)), flush=True)
    assert len(classes) == len(backlog) == 10205 and set(fresh_rows) == set(proposals)
    assert len(allowed) == 873 and len(held) == 18 and len(current_ids) == 528
    validate_memberships(allowed, held, proposals)
    writel("allowed-sources.jsonl", sorted(allowed, key=lambda row: row["id"]))
    writel("held-sources.jsonl", sorted(held, key=lambda row: row["id"]))
    writel("source-backlog.jsonl", backlog)
    writel("source-anchors.jsonl", anchors)
    shutil.copyfile(EXPANDED / "runtime-source-units.jsonl", DATA / "runtime-source-units.jsonl")
    write("clean-overlay.json", overlay)
    hr_documents = {row["unit_id"] for row in backlog if row["hr_candidate"] and not row["privacy_hold"]}
    table_assets = {row["asset_id"]: row for row in read_jsonl(WORKSPACE / "outputs/klink_table_body_review_20261109/table-review.jsonl")}
    table_candidates = []
    for occurrence in read_jsonl(WORKSPACE / "outputs/klink_table_body_review_20261109/table-body-links.jsonl"):
        if occurrence["unit_id"] not in hr_documents:
            continue
        asset = table_assets[occurrence["asset_id"]]
        table_candidates.append(dict(id=occurrence["id"], asset_id=occurrence["asset_id"], unit_id=occurrence["unit_id"],
                                     document_title=occurrence["title"], page=occurrence["page"], source_file_sha256=occurrence["source_file_sha256"],
                                     image_sha256=occurrence["image_sha256"], prior_label=asset["label"],
                                     scope="DOCUMENT_OVERLAP_WITH_HR_CANDIDATE_ONLY_NOT_TABLE_HR_CLASSIFICATION",
                                     next_action="REVIEW_TABLE_CELLS_CONDITIONS_AND_HR_APPLICABILITY_BEFORE_STRUCTURED_INGESTION",
                                     answer_eligible=False, new_embeddings=0, human_approved=False, ktcs_applicable=False))
    writel("hr-table-candidates.jsonl", table_candidates)
    counts = dict(previous_current_allowed=528, expanded_allowed=873, common= len(current_ids & allowed_ids),
                  newly_connected_to_current=len(allowed_ids - current_ids), removed_from_current=len(current_ids - allowed_ids),
                  quarantined_existing_eligible=18, full_source_units=10205,
                  hr_candidate_units=sum(row["hr_candidate"] for row in backlog),
                  hr_candidates_not_answer_allowed=sum(row["hr_candidate"] and not row["unified_answer_allowed"] for row in backlog),
                  hr_table_candidate_assets=len({row["asset_id"] for row in table_candidates}), hr_table_candidate_occurrences=len(table_candidates),
                  revalidated_source_anchors=len(anchors), reused_recovered_structure=sum(bool(row["recovered_structure"]) for row in allowed),
                  unresolved_multiple_source_versions=sum(len(value) > 1 for value in versions.values()))
    write("summary.json", dict(counts=counts, statuses=dict(Counter(row["status"] for row in backlog)),
                               held_reasons=dict(Counter(reason for row in held for reason in row["issues"])),
                               version_ambiguities={key: sorted(value) for key, value in versions.items() if len(value) > 1},
                               new_semantic_reviews=0, newly_resolved_prior_native_layout_holds=0,
                               native_text_layer_reexecution=False, prior_verified_native_proof_reused=True,
                               new_document_embeddings=0, human_approved=False, ktcs_applicable=False, supabase_ingestion="HOLD"))
    names = ["baseline-inventory.json", "clean-overlay.json", "runtime-source-units.jsonl", "allowed-sources.jsonl", "held-sources.jsonl",
             "source-backlog.jsonl", "source-anchors.jsonl", "hr-table-candidates.jsonl", "summary.json"]
    write("manifest.json", dict(schema=SCHEMA, created_at=datetime.now(timezone.utc).isoformat(), company="KEPCO", counts=counts,
                                source_corpus_sha256=file_sha(CORPUS), package_files={name: file_sha(DATA / name) for name in names},
                                source_currentness_verified=False, human_approved=False, ktcs_applicable=False, supabase_ingestion="HOLD",
                                original_policy="PRESERVE", new_document_embeddings=0, source_action="READ_ONLY_ORIGINALS_NEW_SIDECAR_ONLY"))
    verify_preserved()
    print(json.dumps(dict(stage="complete", counts=counts), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify-preserved", action="store_true")
    args = parser.parse_args()
    verify_preserved() if args.verify_preserved else build()
