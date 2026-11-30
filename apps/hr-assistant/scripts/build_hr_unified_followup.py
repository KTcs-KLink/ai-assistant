"""Make actionable review queues without changing any runtime source gate."""
from collections import Counter
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from server.hr_unified_data import DATA, WORKSPACE, read_jsonl, file_sha


def main():
    classifications = {row["id"]: row for row in read_jsonl(WORKSPACE / "outputs/klink_five_domain_scope_20261109/unit-classification.jsonl")}
    proofs = {row["id"]: row for row in read_jsonl(WORKSPACE / "outputs/klink_hr_corpus_expansion_20261107/original-proofs.jsonl")}
    review_ledger = {row["id"]: row for row in read_jsonl(WORKSPACE / "outputs/klink_hr_corpus_expansion_20261107/review-final-ledger.jsonl")}
    items, conflicts = [], []
    for row in read_jsonl(DATA / "source-backlog.jsonl"):
        if row["unified_answer_allowed"]:
            if row["five_domain_scope"] in {"OUTSIDE_SCOPE", "REVIEW_REQUIRED"}:
                conflicts.append(row | dict(
                    issue="PRIOR_HR_REVIEW_AND_LATER_34_TASK_SCOPE_DISAGREE_OR_REMAIN_UNRESOLVED",
                    next_action="COMPARE_DIRECT_PERSONNEL_ACTION_SCOPE_AGAINST_BOTH_RETAINED_REVIEWS; DO_NOT_TREAT_SCOPE_LABEL_AS_HUMAN_APPROVAL",
                    active_source_gate_changed=False))
            continue
        if not row["hr_candidate"]:
            continue
        c = classifications[row["id"]]
        ledger = review_ledger.get(row["id"], {})
        reasons = set(row["held_reasons"]) | set(proofs.get(row["id"], {}).get("issues", []))
        if row["privacy_hold"]:
            reasons.add("PRIVACY_PATTERN_HOLD")
        if not row["existing_vector_windows"]:
            reasons.add("NO_EXISTING_SEARCH_VECTOR")
        if c.get("kind") != "ARTICLE":
            reasons.add("ORIGINAL_ARTICLE_BOUNDARY_NOT_VERIFIED")
        if c.get("contains_review_required_piece"):
            reasons.add("UNRESOLVED_CLASSIFICATION_PIECE")
        if not reasons:
            reasons.add("NO_RETAINED_COMPLETE_SOURCE_SCOPE_AND_LAYOUT_APPROVAL_FOR_ANSWER_USE")
        actions = []
        if row["privacy_hold"]:
            actions.append("KEEP_BODY_WITHHELD; SEPARATE_AUTHORIZED_PRIVACY_REVIEW")
        else:
            if any("MISMATCH" in reason or "OFFSET" in reason for reason in reasons):
                actions.append("COMPARE_ORIGINAL_PAGE_OR_HWP_RECORD_AND_REPAIR_ONLY_A_VERSIONED_SIDECAR_MAPPING")
            if any("TABLE" in reason or "LAYOUT" in reason or "MULTICOLUMN" in reason for reason in reasons):
                actions.append("RECONSTRUCT_CELL_OR_COLUMN_ORDER_AND_VERIFY_CONDITIONS_EXCEPTIONS_AGAINST_ORIGINAL")
            if any("ARTICLE" in reason or "CLAUSE" in reason for reason in reasons):
                actions.append("RECOVER_COMPLETE_ARTICLE_BOUNDARY_WITHOUT_TRIMMING_REQUIRED_TEXT")
            if any("SCOPE" in reason or "CLASSIFICATION" in reason for reason in reasons):
                actions.append("TARGETED_SOURCE_SUPPORTED_HR_SCOPE_REVIEW; NO_BULK_AUTOMATIC_PROMOTION")
            if "NO_EXISTING_SEARCH_VECTOR" in reasons:
                actions.append("REVIEW_FULL_TEXT_FIRST; EMBED_ONLY_AFTER_APPROVED_EXPERIMENT_SCOPE")
            if not actions:
                actions.append("SOURCE_AND_SCOPE_REVIEW_REQUIRED_BEFORE_ANSWER_USE")
        items.append(row | dict(reasons=sorted(reasons), prior_review_status=ledger.get("status"), next_actions=actions,
                                priority=0 if row["current_answer_allowed"] else 1 if row["hr_task_paths"] else 2,
                                answer_eligibility_changed=False))
    for name, rows in (("hr-review-queue.jsonl", items), ("source-scope-disagreements.jsonl", conflicts)):
        with (DATA / name).open("w", encoding="utf-8") as stream:
            for row in sorted(rows, key=lambda value: (value.get("priority", 0), value["id"])):
                stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    summary = dict(hr_review_queue=len(items), prior_current_sources_now_held=sum(row["current_answer_allowed"] for row in items),
                   reason_counts=dict(Counter(reason for row in items for reason in row["reasons"])),
                   scope_disagreements=len(conflicts), scope_disagreement_counts=dict(Counter(row["five_domain_scope"] for row in conflicts)),
                   semantic_correctness_not_resolved=True, native_layout_hold_releases=0, new_embeddings=0, model_calls=0,
                   active_source_gate_changed=False, human_approved=False, ktcs_applicable=False, supabase_ingestion="HOLD",
                   files={name:file_sha(DATA / name) for name in ("hr-review-queue.jsonl", "source-scope-disagreements.jsonl")})
    (DATA / "followup-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
