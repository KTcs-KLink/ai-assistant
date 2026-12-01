"""Reconcile final v3 source status without changing any existing package."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parent
ROOT = WORKSPACE / "outputs/klink_hr_unified_20261110"


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def readl(path):
    with Path(path).open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda:stream.read(1048576), b""):
            digest.update(block)
    return digest.hexdigest()


def indexed(rows, label):
    result = {row["id"]:row for row in rows}
    if len(result) != len(rows):
        raise ValueError("Duplicate IDs: " + label)
    return result


def signature(row):
    return tuple(row.get(key) for key in ("id", "text_sha256", "source_file_sha256", "file_version_key"))


def derive_final_status(backlog_rows, active_rows, candidate_rows, native_held_rows, decision_rows, initial_allowed_rows, span_rejections=None):
    source = indexed(backlog_rows, "full source backlog")
    active = indexed(active_rows, "v3 active")
    candidates = indexed(candidate_rows, "retained candidates")
    native_held = indexed(native_held_rows, "original native holds")
    decisions = indexed(decision_rows, "activation decisions")
    initial_allowed = indexed(initial_allowed_rows, "initial allowed")
    hr_ids = {key for key,row in source.items() if row["hr_candidate"]}
    if (not set(active) <= set(candidates) or set(candidates) & set(native_held)
            or not (set(candidates) | set(native_held)) <= hr_ids
            or set(decisions) != set(candidates)
            or {key for key,row in decisions.items() if row["active"]} != set(active)
            or not set(initial_allowed) <= hr_ids):
        raise ValueError("Inconsistent candidate, activation, or original hold membership")
    for collection in (active, candidates, native_held, initial_allowed):
        if any(signature(row) != signature(source[key]) for key,row in collection.items()):
            raise ValueError("Source identity, body hash, or version changed")
    old_review_ids = hr_ids - set(initial_allowed)
    new_scope_hold_ids = set(candidates) - set(active)
    if old_review_ids & new_scope_hold_ids or not set(native_held) <= old_review_ids:
        raise ValueError("Initial review queue and new scope holds were conflated")
    span_rejections = span_rejections or {}
    result = []
    for key, row in source.items():
        decision = decisions.get(key, {})
        reasons = list(row.get("held_reasons", []))
        if key in active:
            status, action = "ACTIVE_SOURCE_559_PROFILE", "AVAILABLE_FOR_LOCAL_SOURCE_BOUND_ANSWERS_WITH_EXISTING_RUNTIME_GATES"
        elif key in native_held:
            status, action = "ORIGINAL_NATIVE_STRUCTURE_OR_LAYOUT_HOLD", "REPAIR_VERSIONED_SOURCE_MAPPING_OR_LAYOUT_AND_REVIEW_BEFORE_USE"
            reasons = native_held[key].get("issues", reasons)
        elif key in new_scope_hold_ids:
            if decision.get("decision") == "OTHER_DOMAIN":
                status, action = "OUTSIDE_ORIGINAL_EIGHT_HR_TASKS", "KEEP_OUTSIDE_CURRENT_EIGHT_TASK_SCOPE; NOT_A_GENERAL_NON_HR_DETERMINATION"
            elif span_rejections.get(key) == "HR_CONTEXT_UNCONFIRMED":
                status, action = "MISSING_REQUIRED_CONTEXT", "VERIFY_NEEDED_DOCUMENT_OR_PROVISION_BEFORE_ANSWER_USE"
            elif decision.get("missing_or_invalid_proposal"):
                status, action = "MODEL_PROPOSAL_NOT_ACCEPTED_BY_SOURCE_CHECKS", "RESOLVE_LITERAL_SOURCE_SUPPORT_OR_FORMAT_FAILURE_BEFORE_USE"
            elif decision.get("decision") == "REVIEW_REQUIRED":
                status, action = "EIGHT_TASK_SEMANTIC_REVIEW_REQUIRED", "REVIEW_DIRECT_PERSONNEL_ACTION_AND_REQUIRED_DEPENDENCIES_AGAINST_SOURCE"
            else:
                status, action = "MODEL_PROPOSAL_NOT_ACCEPTED_BY_SOURCE_CHECKS", "RESOLVE_LITERAL_SOURCE_SUPPORT_OR_FORMAT_FAILURE_BEFORE_USE"
        elif key in old_review_ids:
            if row.get("privacy_hold"):
                status, action = "PRIVACY_PATTERN_HOLD", "KEEP_BODY_WITHHELD_FOR_AUTHORIZED_PRIVACY_REVIEW"
            else:
                status, action = "PRIOR_HR_CANDIDATE_REVIEW_REQUIRED", "FOLLOW_EXISTING_SOURCE_AND_SCOPE_REVIEW_QUEUE_WITHOUT_AUTOMATIC_PROMOTION"
        elif row.get("privacy_hold"):
            status, action = "PRIVACY_PATTERN_HOLD", "KEEP_BODY_WITHHELD_FOR_AUTHORIZED_PRIVACY_REVIEW"
        else:
            status, action = "NOT_IN_RETAINED_HR_CANDIDATE_SET_OR_UNRESOLVED_SCOPE", "RETAIN_EXISTING_FIVE_DOMAIN_CLASSIFICATION_AND_REVIEW_HOLDS"
        result.append(dict(id=key, unit_id=row["unit_id"], document_title=row["document_title"],
                           text_sha256=row["text_sha256"], source_file_sha256=row["source_file_sha256"], file_version_key=row["file_version_key"],
                           original_hr_candidate=row["hr_candidate"], original_v1_answer_candidate=key in initial_allowed,
                           original_review_queue_member=key in old_review_ids, v3_answer_candidate=key in candidates,
                           final_active=key in active, final_status=status, original_eight_task_decision=decision.get("decision"),
                           final_task_codes=decision.get("task_codes", []), retained_five_domain_scope=row["five_domain_scope"],
                           original_native_hold=key in native_held, new_scope_hold=key in new_scope_hold_ids,
                           retained_hold_reasons=reasons, next_action=action, body_included=False,
                           human_approved=False, ktcs_applicable=False, source_currentness_verified=False))
    inactive_hr_ids = hr_ids - set(active)
    outside_eight_ids = {row["id"] for row in result if row["final_status"] == "OUTSIDE_ORIGINAL_EIGHT_HR_TASKS"}
    further_review_ids = inactive_hr_ids - outside_eight_ids
    counts = dict(full_source_units=len(source), original_hr_candidate_units=len(hr_ids), final_active_sources=len(active),
                  v3_candidate_sources=len(candidates), original_native_held=len(native_held), new_scope_held=len(new_scope_hold_ids),
                  all_v3_held=len(native_held)+len(new_scope_hold_ids), initial_hr_review_queue=len(old_review_ids),
                  initial_review_also_original_native_held=len(old_review_ids & set(native_held)),
                  initial_review_overlap_with_new_scope_held=len(old_review_ids & new_scope_hold_ids),
                  initial_review_not_in_v3_original_native_holds=len(old_review_ids-set(native_held)),
                  inactive_original_hr_candidates=len(inactive_hr_ids), outside_original_eight_tasks=len(outside_eight_ids),
                  remaining_hr_candidates_needing_review_or_privacy_handling=len(further_review_ids),
                  remaining_hr_candidates_excluding_privacy=sum(not source[key].get("privacy_hold") for key in further_review_ids),
                  remaining_hr_candidate_privacy_holds=sum(source[key].get("privacy_hold", False) for key in further_review_ids))
    counts["full_source_status_counts"] = dict(Counter(row["final_status"] for row in result))
    counts["hr_candidate_status_counts"] = dict(Counter(row["final_status"] for row in result if row["original_hr_candidate"]))
    return result, counts


def write_new(path, text):
    if path.exists():
        if path.read_text(encoding="utf-8") != text:
            raise ValueError("Existing final review differs; preserve it before a new revision")
        return
    path.write_text(text, encoding="utf-8")


def main():
    v3, review = ROOT / "data-v3", ROOT / "review"
    manifest = read(v3 / "manifest.json")
    manifest_sha = sha(v3 / "manifest.json")
    required = ("allowed-sources.jsonl", "candidate-sources.jsonl", "original-held-sources.jsonl", "activation-decisions.jsonl", "held-sources.jsonl", "fixed-span-review-call.json")
    for name in required:
        if sha(v3 / name) != manifest["package_files"][name]:
            raise ValueError("v3 package changed: " + name)
    span_rejections = {row["id"]:row["safe_code"] for row in read(v3 / "fixed-span-review-call.json").get("rejected_proposals", [])}
    rows, counts = derive_final_status(readl(ROOT / "data/source-backlog.jsonl"), readl(v3 / "allowed-sources.jsonl"),
                                       readl(v3 / "candidate-sources.jsonl"), readl(v3 / "original-held-sources.jsonl"),
                                       readl(v3 / "activation-decisions.jsonl"), readl(ROOT / "data/allowed-sources.jsonl"), span_rejections)
    assert counts["full_source_units"] == 10205 and counts["original_hr_candidate_units"] == 1204
    assert counts["final_active_sources"] == 559 and counts["all_v3_held"] == 332
    assert counts["outside_original_eight_tasks"] == 213
    held_ids = {row["id"] for row in readl(v3 / "held-sources.jsonl")}
    if held_ids != {row["id"] for row in rows if row["original_native_hold"] or row["new_scope_hold"]}:
        raise ValueError("Final v3 hold set mismatch")
    review.mkdir(parents=True, exist_ok=True)
    target = review / "final-source-status.jsonl"
    write_new(target, "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":"))+"\n" for row in rows))
    summary = dict(schema="klink-hr-unified-final-source-status-v1", final_profile="data-v3", v3_manifest_sha256=manifest_sha,
                   counts=counts, final_status_sha256=sha(target),
                   denominator_notes=["10,205 retained source IDs include 1,204 previously identified HR candidates; this is not a complete new semantic classification of all documents.",
                                      "The old 331 review queue is within the 1,204 HR candidates but outside the old 873 allowed candidates.",
                                      "The new 314 scope holds are within the old 873 candidates and are disjoint from the old 331 queue.",
                                      "The original 18 native holds are a subset of the old 331 queue. The final 332 v3 holds equal 314 scope holds plus 18 native holds.",
                                      "The 645 inactive HR candidates equal the old 331 queue plus 314 new scope holds. 213 are outside the original eight HR tasks, not a determination that they are outside HR generally.",
                                      "The remaining 432 comprise review/structure/support/context/privacy holds within the retained HR candidate set; 431 exclude the one privacy hold."],
                   model_calls=0, external_api_calls=0, new_embeddings=0, source_body_modified=False, v3_package_modified=False,
                   human_approved=False, ktcs_applicable=False, source_currentness_verified=False, supabase_ingestion="HOLD")
    if sha(v3 / "manifest.json") != manifest_sha or any(sha(v3 / name) != manifest["package_files"][name] for name in required):
        raise ValueError("v3 package changed while compiling final status")
    write_new(review / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2)+"\n")
    print(json.dumps(counts, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
