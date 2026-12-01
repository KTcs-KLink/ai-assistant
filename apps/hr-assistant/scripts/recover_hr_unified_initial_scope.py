"""One low-effort retry of the initial default-reasoning incomplete batch.

Earlier receipts and the initial compiled v2 revision remain intact.
"""
from collections import Counter
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from server.hr_unified_data import DATA, WORKSPACE, read_jsonl, file_sha
from server import benefit_explanation

OUT = DATA.parent / "data-v2"


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def writel(path, rows):
    with Path(path).open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def main():
    manifest_path = OUT / "manifest.json"
    manifest = read(manifest_path)
    if manifest.get("initial_incomplete_recovery_finalized"):
        raise SystemExit("Recovery already finalized; preserve its receipts.")
    ids = read(OUT / "initial-pass-interruption.json")["exhausted_source_ids"]
    sources = {row["id"]:row for row in read_jsonl(OUT / "runtime-source-units.jsonl")}
    spec = importlib.util.spec_from_file_location("retained_scope_review", REPO / "scripts/review_hr_unified_scope.py")
    review = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(review)
    os.environ.setdefault("KLINK_ENV_FILE", str(WORKSPACE / ".env"))
    key, model = benefit_explanation.settings()
    payload = dict(model=model, instructions=review.INSTRUCTIONS,
                   input=json.dumps(dict(tasks=review.TASKS, sources=[dict(source_id=value, title=sources[value]["document_title"], section=sources[value]["heading_path"],
                                                                          source_file_sha256=sources[value]["source_file_sha256"], version=sources[value]["file_version_key"], text=sources[value]["text"]) for value in ids]), ensure_ascii=False),
                   text={"format":dict(type="json_schema", name="hr_original_eight_task_scope", strict=True, schema=review.schema(ids))}, truncation="disabled")
    receipt_path = OUT / "initial12-low-recovery-call.json"
    if receipt_path.exists():
        receipt = read(receipt_path)
        if receipt.get("status") == "request_in_flight":
            raise SystemExit("Prior recovery request has unknown status; do not blindly retry.")
    else:
        from openai import OpenAI
        receipt = dict(ids=ids, model=model, reasoning_effort="low", maximum_generation_attempts=1, generation_attempted=False, usage=None,
                       status="planned", full_articles_preserved=True, gold_inputs=False, human_approved=False)
        try:
            with OpenAI(api_key=key, timeout=110, max_retries=0) as client:
                receipt["input_token_count"] = client.responses.input_tokens.count(**payload).input_tokens
                if not 0 < receipt["input_token_count"] <= review.INPUT_LIMIT:
                    raise ValueError("INPUT_LIMIT")
                receipt.update(status="request_in_flight", generation_attempted=True)
                write(receipt_path, receipt)
                response = client.responses.create(**payload, store=False, max_output_tokens=review.OUTPUT_LIMIT, reasoning={"effort":"low"})
            receipt.update(provider_response_id=response.id, response_status=response.status, usage=response.usage.model_dump() if response.usage else None)
            if response.status != "completed":
                raise ValueError("INCOMPLETE_RESPONSE")
            raw = json.loads(response.output_text)["items"]
            if len(raw) != len(ids) or {item["source_id"] for item in raw} != set(ids):
                raise ValueError("SOURCE_ID_COVERAGE")
            items, rejected = [], []
            for item in raw:
                try:
                    items.append(review.validate(item, sources[item["source_id"]]))
                except (KeyError, TypeError, ValueError) as error:
                    rejected.append(dict(id=item.get("source_id"), code=str(error) if isinstance(error, ValueError) else type(error).__name__))
            receipt.update(status="completed", items=items, rejected_proposals=rejected, raw_proposals=raw)
        except Exception as error:
            receipt.update(status="failed", safe_error_type=type(error).__name__, safe_code=str(error) if isinstance(error, ValueError) else None, items=[])
        write(receipt_path, receipt)
    backup = OUT / "revisions/pre-initial12-low-recovery"
    backup.mkdir(parents=True, exist_ok=True)
    for name in ("manifest.json", "allowed-sources.jsonl", "held-sources.jsonl", "activation-decisions.jsonl", "summary.json"):
        if (backup / name).exists():
            raise ValueError("Recovery revision already exists; do not overwrite.")
        shutil.copyfile(OUT / name, backup / name)
    candidates = {row["id"]:row for row in read_jsonl(OUT / "candidate-sources.jsonl")}
    decisions = {row["id"]:row for row in read_jsonl(OUT / "activation-decisions.jsonl")}
    for proposal in receipt.get("items", []):
        key = proposal["source_id"]
        decisions[key] = dict(id=key, active=proposal["decision"] == "HR_SUPPORTED", method="NEW_CONFIGURED_MODEL_SCOPE_PROPOSAL_PLUS_CODE_VALIDATION",
                              decision=proposal["decision"], task_codes=proposal["task_codes"], proposal=proposal, missing_or_invalid_proposal=False,
                              semantic_review_is_new=True, recovered_after_initial_default_reasoning_limit=True, human_approved=False, ktcs_applicable=False)
    active = [candidates[key] | dict(activation_method=decisions[key]["method"]) for key in sorted(candidates) if decisions[key]["active"]]
    held = list(read_jsonl(OUT / "original-held-sources.jsonl")) + [candidates[key] | dict(issues=["ORIGINAL_EIGHT_TASK_SCOPE_NOT_CONFIRMED"], activation_decision=decisions[key]) for key in sorted(candidates) if not decisions[key]["active"]]
    writel(OUT / "allowed-sources.jsonl", active)
    writel(OUT / "held-sources.jsonl", held)
    writel(OUT / "activation-decisions.jsonl", [decisions[key] for key in sorted(decisions)])
    summary = read(OUT / "summary.json")
    validated = [row["proposal"] for row in decisions.values() if row.get("proposal")]
    current_ids = {row["id"] for row in read_jsonl(DATA / "allowed-sources.jsonl") if row["current_answer_allowed"]}
    current_ids.update(row["id"] for row in read_jsonl(DATA / "held-sources.jsonl") if row["current_answer_allowed"])
    active_ids = {row["id"] for row in active}
    summary.update(active_sources=len(active), scope_held_candidates=873-len(active), new_proposals_validated=len(validated),
                   new_proposal_decisions=dict(Counter(row["decision"] for row in validated)), initial_default_incomplete_recovery_attempts=1,
                   initial_default_incomplete_recovery_sources=len(ids), original_current_sources=528,
                   active_shared_with_current=len(active_ids & current_ids), newly_connected_to_current=len(active_ids-current_ids), removed_from_current=len(current_ids-active_ids),
                   snapshot_original_documents=203, snapshot_original_bytes=read(OUT / "original_source_map.json")["total_bytes"],
                   unique_exact_quote_offset_repairs=sum(q["offset_corrected_from_unique_exact_quote"] for item in validated for q in item["quotes"]),
                   runtime_source_paths_switched_to_snapshot=False)
    summary["recorded_generation_attempts"] += int(receipt["generation_attempted"])
    summary["token_count_requests"] += 1
    for field in ("input_tokens", "output_tokens", "total_tokens"):
        summary["usage"][field] += (receipt.get("usage") or {}).get(field, 0)
    write(OUT / "summary.json", summary)
    files = set(manifest["package_files"]) | {"initial12-low-recovery-call.json", "original_source_map.json"}
    manifest.update(package_files={name:file_sha(OUT / name) for name in sorted(files)}, counts=summary, initial_incomplete_recovery_finalized=True)
    temporary = manifest_path.with_suffix(".tmp")
    write(temporary, manifest)
    temporary.replace(manifest_path)
    print(json.dumps(dict(stage="initial12_recovery_complete", **summary), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
