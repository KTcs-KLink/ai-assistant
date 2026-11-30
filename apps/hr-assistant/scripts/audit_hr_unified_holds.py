"""Targeted native-file recheck of 18 quarantined sources; never promotes them."""
from __future__ import annotations

from collections import Counter
import importlib.util
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parent
sys.path.insert(0, str(REPO))
from server.hr_unified_data import DATA, read_jsonl, file_sha


def main():
    held = {row["id"]: row for row in read_jsonl(DATA / "held-sources.jsonl")}
    source = WORKSPACE / "outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl"
    rows = [row for row in read_jsonl(source) if row["id"] in held]
    assert len(rows) == len(held) == 18
    audit_file = WORKSPACE / "klink-hr-corpus-expansion-20261107/scripts/hr_source_audit.py"
    spec = importlib.util.spec_from_file_location("retained_hr_original_audit", audit_file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    audit = module.OriginalAudit({row["unit_id"] for row in rows})
    results = []
    for index, row in enumerate(rows, 1):
        proof = audit.audit(row)
        prior = held[row["id"]]["issues"]
        # Native equality alone cannot clear a prior full-article/context hold.
        required = sorted(set(prior) | set(proof["issues"]))
        results.append(dict(id=row["id"], unit_id=row["unit_id"], title=row["document_title"],
                            section=row["heading_path"], prior_issues=prior, fresh_native_proof=proof,
                            prior_reasons_not_reproduced_by_native_check=sorted(set(prior) - set(proof["issues"])),
                            retained_hold_reasons=required, answer_eligible=False,
                            native_check_does_not_grant_semantic_or_current_policy_approval=True,
                            human_approved=False, ktcs_applicable=False))
        print(json.dumps(dict(stage="held_native_recheck", checked=index, total=18, issues=proof["issues"])), flush=True)
    with (DATA / "held-native-recheck.jsonl").open("w", encoding="utf-8") as stream:
        for result in results:
            stream.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")
    summary = dict(held_sources_rechecked=18, fresh_native_blocks=sum(row["fresh_native_proof"]["original_blocks_checked"] for row in results),
                   source_documents=len(audit.documents), current_binary_files_verified=len(audit.file_proofs),
                   fresh_issues=dict(Counter(reason for row in results for reason in row["fresh_native_proof"]["issues"])),
                   prior_hold_reasons_not_reproduced=sum(bool(row["prior_reasons_not_reproduced_by_native_check"]) for row in results),
                   source_hold_releases=0, new_answer_sources=0, new_embeddings=0, model_calls=0,
                   audit_code_sha256=file_sha(audit_file), native_recheck_sha256=file_sha(DATA / "held-native-recheck.jsonl"),
                   human_approved=False, ktcs_applicable=False, supabase_ingestion="HOLD")
    (DATA / "held-native-recheck-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
