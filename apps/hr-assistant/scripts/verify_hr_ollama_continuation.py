"""Offline provenance audit of the 719-import/241-local HR continuation.

This module constructs no model client, reads no credentials and makes no
network, model, embedding or database call. Historical API attempts remain
history; the new execution profile is exclusively pinned local Ollama.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
LOCAL = WORKSPACE / "outputs/klink_hr_ollama_20261111"
API = WORKSPACE / "outputs/klink_hr_api_20261113"
ORIGINAL_RUN = LOCAL / "evaluation/local-v1"
DEFAULT_RUN = LOCAL / "evaluation/continuation-v2-20261113"
GOLD = WORKSPACE / "outputs/kepco_hr_gold_960_20261102/data/golden_set.jsonl"
FROZEN = LOCAL / "golden"
PROFILE = "compact-body-refs-low-batch32-v1"
PERMISSION_RECOVERY_CASE = "KEPCO-HR-08-026"
PERMISSION_RECOVERY_RECEIPT = "570aa34ab4874dcaabc7aa0fafc50364"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import verify_ollama_hr_run as legacy
import run_ollama_hr_960 as base
import run_ollama_hr_compact_judge as compact
from server import ollama_local as transport
from server.hr_ollama_low_memory import PROFILE as LOW_BATCH_PROFILE, NUM_BATCH
from server.hr_judge_contract import BODY_QUOTE_CONTRACT

read = legacy.read
rows = legacy.rows
value_sha = legacy.value_sha
text_sha = legacy.text_sha


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def closed_output_hold(receipt):
    """A completed local inference with withheld malformed/length output."""
    return bool(receipt.get("phase") == "answer" and receipt.get("provider") == "ollama"
        and receipt.get("status") == "error" and receipt.get("request_attempted") is True
        and receipt.get("done") is True and receipt.get("token_usage_known") is True
        and receipt.get("token_usage_unknown") is False and isinstance(receipt.get("response_text"), str)
        and bool(receipt["response_text"])
        and ((receipt.get("safe_error_type") == "LocalModelError" and receipt.get("safe_error_code") == "LOCAL_OUTPUT_INCOMPLETE"
              and receipt.get("done_reason") == "length")
             or (receipt.get("safe_error_type") == "JSONDecodeError" and receipt.get("safe_error_code") == "LOCAL_TRANSPORT_OR_SCHEMA_ERROR"
                 and receipt.get("done_reason") == "stop")))


def new_empty_output_hold(answer, receipt):
    displayed = answer.get("response") or {}
    return bool(not answer.get("error") and answer.get("generation_origin") == "ollama_low_batch32"
        and displayed.get("status") == "needs_review" and displayed.get("paragraphs") == []
        and displayed.get("validation") == "LOCAL_PROVIDER_OR_SCHEMA_ERROR" and closed_output_hold(receipt))


def archived_permission_receipt(receipt):
    return bool(receipt.get("id") == PERMISSION_RECOVERY_RECEIPT and receipt.get("phase") == "answer"
        and receipt.get("status") == "error" and receipt.get("safe_error_type") == "PermissionError"
        and receipt.get("safe_error_code") == "LOCAL_TRANSPORT_OR_SCHEMA_ERROR"
        and receipt.get("request_attempted") is True and receipt.get("token_usage_known") is False
        and receipt.get("token_usage_unknown") is True and not receipt.get("response_text")
        and all(receipt.get(key) is None for key in ("done", "done_reason", "prompt_eval_count", "eval_count")))


def receipt_issues(receipt: dict, *, expected_prompt=None, expected_schema=None, phase=None, tokenizer=None,
                   allow_closed_answer_hold=False, allow_archived_permission_error=False) -> list[str]:
    """Verify the full actual native request, not just declared low-memory labels."""
    adjusted = dict(receipt, serving_profile=transport.SERVING_PROFILE)
    issues = legacy.receipt_issues(adjusted)
    def check(ok, code):
        if not ok:
            issues.append(code)
    check(receipt.get("serving_profile") == LOW_BATCH_PROFILE and receipt.get("base_serving_profile") == transport.SERVING_PROFILE,
          "LOW_BATCH_SERVING_PROFILE_INVALID")
    check(type(receipt.get("num_batch")) is int and receipt["num_batch"] == NUM_BATCH, "LOW_BATCH_SIZE_INVALID")
    accepted_hold = allow_closed_answer_hold and closed_output_hold(receipt)
    accepted_archive = allow_archived_permission_error and archived_permission_receipt(receipt)
    check(receipt.get("status") == "completed" or accepted_hold or accepted_archive, "NEW_LOCAL_REQUEST_NOT_COMPLETED")
    if not accepted_archive:
        check(receipt.get("token_usage_known") is True and receipt.get("token_usage_unknown") is False, "NEW_LOCAL_USAGE_NOT_KNOWN")
    actual_phase = receipt.get("phase")
    maximum = {"answer": 1400, "answer_judgment": 768}.get(actual_phase)
    check(maximum is not None and receipt.get("max_output_tokens") == maximum, "LOW_BATCH_PHASE_OUTPUT_BUDGET_INVALID")
    if phase is not None:
        check(actual_phase == phase, "LOW_BATCH_PHASE_BINDING_INVALID")
    wire = receipt.get("wire_request")
    if not isinstance(wire, dict):
        return sorted(set(issues + ["LOW_BATCH_WIRE_REQUEST_MISSING"]))
    try:
        check(receipt.get("wire_request_sha256") == hashlib.sha256(json.dumps(wire, ensure_ascii=False).encode()).hexdigest(), "LOW_BATCH_WIRE_HASH_INVALID")
        options = wire["options"]
        expected_options = dict(num_ctx=16384, num_predict=maximum, num_gpu=0, num_thread=4,
                                temperature=0, seed=42, presence_penalty=0, num_batch=32)
        check(options == expected_options, "LOW_BATCH_NATIVE_OPTIONS_INVALID")
        check(receipt.get("request_options_sha256") == value_sha(options), "LOW_BATCH_OPTIONS_HASH_INVALID")
        expected_wire = dict(model=transport.MODEL, prompt=wire["prompt"], raw=True, stream=False, think=False,
                             format=wire["format"], keep_alive="30m", options=expected_options)
        check(wire == expected_wire, "LOW_BATCH_NATIVE_REQUEST_SHAPE_INVALID")
        check(receipt.get("context_tokens") == 16384 and receipt.get("request_sha256") == text_sha(wire["prompt"]), "LOW_BATCH_PROMPT_OR_CONTEXT_HASH_INVALID")
        check(receipt.get("schema_sha256") == text_sha(json.dumps(wire["format"], sort_keys=True)), "LOW_BATCH_SCHEMA_HASH_INVALID")
        if expected_prompt is not None:
            check(wire["prompt"] == expected_prompt, "LOW_BATCH_PROMPT_DIFFERS_FROM_RECOMPUTED_INPUT")
        if expected_schema is not None:
            check(wire["format"] == expected_schema, "LOW_BATCH_SCHEMA_DIFFERS_FROM_RECOMPUTED_INPUT")
        if tokenizer is not None:
            count = len(tokenizer.encode(wire["prompt"], add_special_tokens=False).ids)
            check(receipt.get("preflight_input_tokens") == count, "LOW_BATCH_EXACT_TOKENIZER_COUNT_INVALID")
        if accepted_hold:
            count = receipt.get("preflight_input_tokens")
            check(receipt.get("prompt_eval_count") in {count, count + 1} and type(receipt.get("eval_count")) is int
                  and receipt["eval_count"] > 0, "CLOSED_LOCAL_HOLD_ACTUAL_TOKEN_COUNTS_INVALID")
        elif not accepted_archive:
            from jsonschema import Draft202012Validator
            Draft202012Validator(wire["format"]).validate(json.loads(receipt["response_text"]))
    except Exception:
        issues.append("LOW_BATCH_WIRE_OR_OUTPUT_RECOMPUTATION_FAILED")
    return sorted(set(issues))


def compact_record_issues(record, displayed, case, expected_payload, receipt):
    issues = []
    if record.get("judge_driver_profile") != PROFILE:
        issues.append("CONTINUATION_COMPACT_PROFILE_INVALID")
    if record.get("judge_contract") != BODY_QUOTE_CONTRACT or record.get("human_approved") is not False or record.get("independent_model") is not False:
        issues.append("CONTINUATION_JUDGE_BOUNDARY_INVALID")
    if record.get("error"):
        return issues + ["CONTINUATION_JUDGE_EXECUTION_ERROR"]
    # The unchanged codec authenticates every original slot, body catalog ref,
    # raw provider result and expansion proof. Only the new outer profile differs.
    adapted = dict(record, judge_driver_profile=compact.PROFILE)
    issues += compact.verify_compact_record(adapted, displayed, case,
        expected_payload=expected_payload, provider_receipt=receipt)
    if not displayed.get("paragraphs") and (record.get("raw_judgment") is not None or record.get("compact_expansion_proof") is not None):
        issues.append("EMPTY_DISPLAY_HAS_UNEXPECTED_COMPACT_MODEL_RESULT")
    return sorted(set(issues))


def inherited_empty_provider_hold(answer, receipt, *, original_bytes_verified):
    displayed = answer.get("response") or {}
    return bool(original_bytes_verified and not answer.get("error") and displayed.get("status") == "needs_review"
        and displayed.get("paragraphs") == [] and displayed.get("validation") == "LOCAL_PROVIDER_OR_SCHEMA_ERROR"
        and receipt.get("provider") == "ollama" and receipt.get("phase") == "answer" and receipt.get("status") == "error"
        and receipt.get("safe_error_type") == "LocalModelError" and receipt.get("safe_error_code") == "LOCAL_OUTPUT_INCOMPLETE"
        and receipt.get("request_attempted") is True and receipt.get("done") is True and receipt.get("done_reason") == "length")


def historical_api_issues(receipt, started, *, expected_model="gpt-6-luna"):
    """Authenticate completed imported API answers without loading an API client.

    Canceled/unknown intents are inspected as historical evidence separately and
    cannot satisfy an imported displayed answer's completed receipt requirement.
    """
    issues = []
    try:
        request = receipt["request"]
        if (receipt.get("provider") != "openai" or receipt.get("endpoint") != "https://api.openai.com/v1/responses"
            or receipt.get("status") != "completed" or receipt.get("phase") != "answer"
            or receipt.get("model_requested") != expected_model or request.get("model") != expected_model
            or receipt.get("human_approved") is not False or receipt.get("input_complete") is not True
            or receipt.get("input_truncated") is not False):
            issues.append("HISTORICAL_API_COMPLETED_IDENTITY_INVALID")
        expected = dict(request_sha256=value_sha(request), system_sha256=text_sha(request["instructions"]),
            input_sha256=value_sha(request["input"]), payload_sha256=text_sha(request["input"][0]["content"][0]["text"]),
            schema_sha256=value_sha(request["text"]["format"]["schema"]))
        if any(receipt.get(k) != v for k, v in expected.items()):
            issues.append("HISTORICAL_API_REQUEST_HASH_INVALID")
        if not started or started.get("status") != "request_started" or any(started.get(k) != receipt.get(k) for k in
            ("id", "provider", "endpoint", "phase", "case_id", "model_requested", "request", "request_sha256", "started_at")):
            issues.append("HISTORICAL_API_STARTED_INTENT_INVALID")
        raw = receipt["raw_response"]
        text = "".join(content["text"] for item in raw["output"] if item.get("type") == "message"
            for content in item.get("content", []) if content.get("type") == "output_text")
        if (not text or text != receipt.get("response_text") or raw.get("status") != "completed"
            or raw.get("id") != receipt.get("response_id") or raw.get("model") != receipt.get("model_reported")
            or not re.fullmatch(re.escape(expected_model) + r"(?:-\d{4}-\d{2}-\d{2})?", raw.get("model", ""))):
            issues.append("HISTORICAL_API_RAW_RESPONSE_INVALID")
        from jsonschema import Draft202012Validator
        Draft202012Validator(request["text"]["format"]["schema"]).validate(json.loads(text))
        if receipt.get("usage") != raw.get("usage") or receipt.get("token_usage_known") is not True:
            issues.append("HISTORICAL_API_KNOWN_USAGE_INVALID")
    except Exception:
        issues.append("HISTORICAL_API_EVIDENCE_RECOMPUTATION_FAILED")
    return sorted(set(issues))


def _under(root, relative):
    target = (root / relative).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError("PATH_ESCAPES_BOUND_RUN")
    return target


def audit_permission_recoveries(run, receipts, gold, generation_sha, *, tokenizer=None):
    """Authenticate the single explicitly archived filesystem failure only.

    An authenticated archive preserves unknown completion/usage; it never proves
    that HTTP did not run and never supplies a final answer or a semantic grade.
    """
    root = Path(run).resolve()
    folder = root / "runtime/manual-recoveries"
    markers = sorted(folder.rglob("attempt*.json")) if folder.exists() else []
    issues, authenticated = [], {}
    if len(markers) > 1:
        return dict(issues=["REPEATED_OR_MULTIPLE_PERMISSION_RECOVERY_MARKERS"], archived_receipts={})
    for marker_path in markers:
        try:
            expected_folder = folder / "answers" / PERMISSION_RECOVERY_CASE
            if marker_path.resolve() != (expected_folder / "attempt1.json").resolve():
                raise ValueError("PERMISSION_RECOVERY_MARKER_PATH_INVALID")
            marker = read(marker_path)
            expected = dict(schema="klink.hr.local-fs-recovery.v1", phase="answers", case_id=PERMISSION_RECOVERY_CASE,
                attempt=1, error_type="PermissionError", request_completion_unknown=True,
                unknown_usage_assumed_zero=False, no_http_auto_retry=True)
            if any(marker.get(k) != v or (isinstance(v, bool) and marker.get(k) is not v) for k, v in expected.items()):
                raise ValueError("PERMISSION_RECOVERY_BOUNDARY_INVALID")
            relative = marker.get("prior_checkpoint_path", "")
            archive = _under(root, relative)
            if archive != (expected_folder / "failed-checkpoint.json").resolve():
                raise ValueError("PERMISSION_RECOVERY_ARCHIVE_PATH_INVALID")
            if file_sha(archive) != marker.get("prior_checkpoint_sha256"):
                raise ValueError("PERMISSION_RECOVERY_ARCHIVE_BYTES_CHANGED")
            prior = read(archive)
            cid = PERMISSION_RECOVERY_CASE
            response = prior.get("response") or {}
            if (prior.get("case_id") != cid or prior.get("generation_origin") != "ollama_low_batch32"
                or prior.get("protocol_sha256") != generation_sha or prior.get("question") != gold[cid]["question"]
                or prior.get("question_sha256") != text_sha(gold[cid]["question"])
                or prior.get("response_sha256") != value_sha(response)
                or prior.get("error") != dict(type="PermissionError", code="LOCAL_EXECUTION_ERROR")
                or response.get("status") != "execution_error" or response.get("paragraphs") != []):
                raise ValueError("PERMISSION_RECOVERY_PRIOR_CHECKPOINT_INVALID")
            receipt_files = marker.get("prior_receipt_files", {})
            rid = PERMISSION_RECOVERY_RECEIPT
            expected_relative = "receipts/" + rid + ".json"
            if set(receipt_files) != {expected_relative}:
                raise ValueError("PERMISSION_RECOVERY_EXACT_RECEIPT_REQUIRED")
            receipt_path = _under(root, expected_relative)
            if file_sha(receipt_path) != receipt_files[expected_relative] or rid not in receipts:
                raise ValueError("PERMISSION_RECOVERY_RECEIPT_BYTES_CHANGED")
            receipt = receipts[rid]
            if read(receipt_path) != receipt or not archived_permission_receipt(receipt):
                raise ValueError("PERMISSION_RECOVERY_UNKNOWN_RECEIPT_STATE_INVALID")
            if prior.get("provider_receipt_ids") != [rid] or prior.get("model_called") is not True:
                raise ValueError("PERMISSION_RECOVERY_PRIOR_RECEIPT_BINDING_INVALID")
            calls = response.get("provider_calls", [])
            if len(calls) != 1 or calls[0].get("id") != rid or any(receipt.get(k) != v for k, v in calls[0].items()):
                raise ValueError("PERMISSION_RECOVERY_EMBEDDED_RECEIPT_CHANGED")
            payload = prior.get("input_payload")
            schema = receipt.get("wire_request", {}).get("format")
            if (not isinstance(payload, dict) or set(payload) != {"sources", "question"}
                or payload.get("question") != gold[cid]["question"] or prior.get("input_sha256") != value_sha(payload)
                or prior.get("schema_sha256") != value_sha(schema)):
                raise ValueError("PERMISSION_RECOVERY_PRIOR_INPUT_HASH_INVALID")
            from server.hr_ollama import INSTRUCTIONS
            prompt = transport.OllamaClient.prompt(INSTRUCTIONS, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
            receipt_errors = receipt_issues(receipt, expected_prompt=prompt, expected_schema=schema,
                phase="answer", tokenizer=tokenizer, allow_archived_permission_error=True)
            if receipt_errors:
                issues += ["ARCHIVED_" + error for error in receipt_errors]
                continue
            preserved = marker.get("preserved_successful_answer_files", {})
            if len(preserved) != 759:
                raise ValueError("PERMISSION_RECOVERY_EXACT_759_SUCCESSES_REQUIRED")
            for relative, expected_sha in preserved.items():
                path = _under(root, relative)
                if (path.parent != (root / "answers").resolve() or path.suffix != ".json"
                    or path.stem == cid or file_sha(path) != expected_sha):
                    raise ValueError("PERMISSION_RECOVERY_PRESERVED_SUCCESS_CHANGED")
                answer = read(path)
                if (answer.get("error") or answer.get("case_id") != path.stem
                    or answer.get("response_sha256") != value_sha(answer.get("response"))):
                    raise ValueError("PERMISSION_RECOVERY_PRESERVED_SUCCESS_INVALID")
            authenticated[rid] = cid
        except Exception as error:
            issues.append(str(error) if isinstance(error, ValueError) and str(error).startswith("PERMISSION_RECOVERY_")
                          else "PERMISSION_RECOVERY_AUTHENTICATION_" + type(error).__name__)
    return dict(issues=sorted(set(issues)), archived_receipts=authenticated if not issues else {})


def recovery_final_issues(archives, answers, receipts):
    issues = []
    for rid, cid in archives.items():
        answer = answers.get(cid)
        calls = ((answer or {}).get("response") or {}).get("provider_calls", [])
        if not answer or answer.get("error") or not calls or rid in {call.get("id") for call in calls}:
            issues.append("PERMISSION_RECOVERY_DISTINCT_FINAL_CASE_RESULT_REQUIRED")
            continue
        for call in calls:
            receipt = receipts.get(call.get("id"), {})
            if receipt.get("status") != "completed" and not new_empty_output_hold(answer, receipt):
                issues.append("PERMISSION_RECOVERY_FINAL_RECEIPT_NOT_CLOSED")
    return sorted(set(issues))


def answer_payload(displayed, question):
    """Reconstruct full source spans used by unchanged generation runtime."""
    from server import hr_answer
    from server.hr_ollama import schema
    packed, refs = [], []
    for index, source in enumerate(displayed.get("sources", []), 1):
        spans = []
        for span in hr_answer.source_spans(source):
            heading = bool(re.fullmatch(r"\s*제\s*\d+\s*조(?:의\s*\d+)?\s*\([^)]+\)\s*(?:<[^>]*>\s*)?", span["text"]))
            ref = None if heading else f'R{index}{span["id"]}'
            if ref:
                refs.append(ref)
            spans.append(dict(ref=ref, text=span["text"], heading_only=heading))
        packed.append(dict(title=source["title"], section=source["section"], employee_scope=source.get("employee_scope"),
                           source_role=source.get("source_role"), source_spans=spans))
    return dict(sources=packed, question=question), schema(refs)


def audit(run=DEFAULT_RUN, *, allow_partial=False):
    run = Path(run).resolve()
    failures, warnings = [], []
    def fail(code, identity=""):
        failures.append(dict(code=code, id=str(identity)))
    def load(path, fallback=None):
        try:
            return read(path)
        except (OSError, ValueError):
            fail("MISSING_OR_INVALID_JSON", path)
            return {} if fallback is None else fallback
    def bind(path, expected, code):
        try:
            if not isinstance(expected, str) or file_sha(path) != expected:
                fail(code, path)
                return False
            return True
        except OSError:
            fail(code, path)
            return False
    imports = load(run / "imports.json")
    protocol = load(run / "generation-protocol.json")
    judge_protocol = load(run / "judge-protocol.json") if (run / "judge-protocol.json").exists() else {}
    if imports.get("schema") != "klink.hr.local-continuation.imports.v1" or Path(imports.get("source_run", "")).resolve() != API.resolve():
        fail("CONTINUATION_IMPORTS_SCHEMA_OR_SOURCE_INVALID")
    successful = imports.get("successful_cases", {})
    origins = Counter(p.get("origin") for p in successful.values())
    if len(successful) != 719 or origins != Counter(ollama_imported=601, openai_imported=118):
        fail("EXACT_719_MIXED_IMPORT_COHORT_REQUIRED")
    frozen_inputs = imports.get("frozen_inputs", {})
    if not frozen_inputs:
        fail("FROZEN_INPUT_HASH_MANIFEST_REQUIRED")
    for name, expected in frozen_inputs.items():
        path = Path(name)
        if not path.is_absolute() or not path.resolve().is_relative_to(WORKSPACE.resolve()):
            fail("FROZEN_INPUT_PATH_OUTSIDE_KTCS", name)
            continue
        bind(path, expected, "FROZEN_INPUT_CHANGED")
    copied = imports.get("copied_files", {})
    if not copied:
        fail("COPIED_FILE_HASH_MANIFEST_REQUIRED")
    for relative, expected in copied.items():
        try:
            bind(_under(run, relative), expected, "COPIED_IMPORT_BYTES_CHANGED")
            if relative.startswith("imported-local/"):
                bind(_under(ORIGINAL_RUN, relative[len("imported-local/"):]), expected, "ORIGINAL_LOCAL_HISTORY_CHANGED")
            elif relative.startswith("imported-api/"):
                bind(_under(API, relative[len("imported-api/"):]), expected, "ORIGINAL_API_HISTORY_CHANGED")
        except ValueError:
            fail("COPIED_IMPORT_PATH_ESCAPE", relative)
    for source_root, prefix in ((ORIGINAL_RUN, "imported-local/receipts/"), (API, "imported-api/receipts/")):
        copied_receipt_paths = {relative[len(prefix):] for relative in copied if relative.startswith(prefix)}
        actual_receipt_paths = {p.relative_to(source_root / "receipts").as_posix() for p in (source_root / "receipts").rglob("*.json")}
        if copied_receipt_paths != actual_receipt_paths:
            fail("PRESERVED_HISTORICAL_RECEIPT_FILE_SET_CHANGED", source_root)
    prior_source = imports.get("prior_source_answer_files", {})
    if len(prior_source) != 719 or set(prior_source) != {p.relative_to(API).as_posix() for p in (API / "answers").glob("*.json")}:
        fail("PRESERVED_API_719_ANSWER_SNAPSHOT_INVALID")
    for relative, expected in prior_source.items():
        try:
            bind(_under(API, relative), expected, "PRESERVED_API_ANSWER_CHANGED")
        except ValueError:
            fail("PRESERVED_API_SNAPSHOT_PATH_ESCAPE", relative)
    prior_original = imports.get("original_local_answer_files", {})
    if len(prior_original) != 602 or set(prior_original) != {p.relative_to(ORIGINAL_RUN).as_posix() for p in (ORIGINAL_RUN / "answers").glob("*.json")}:
        fail("ORIGINAL_602_LOCAL_ANSWER_SNAPSHOT_INVALID")
    for relative, expected in prior_original.items():
        try:
            bind(_under(ORIGINAL_RUN, relative), expected, "ORIGINAL_LOCAL_ANSWER_CHANGED")
        except ValueError:
            fail("ORIGINAL_LOCAL_SNAPSHOT_PATH_ESCAPE", relative)
    for cid, proof in successful.items():
        path = API / "answers" / (cid + ".json")
        if Path(proof.get("source_path", "")).resolve() != path.resolve():
            fail("IMPORTED_CASE_SOURCE_PATH_INVALID", cid)
        bind(path, proof.get("sha256"), "SOURCE_IMPORT_CASE_BYTES_CHANGED")
        bind(run / "answers" / (cid + ".json"), proof.get("sha256"), "IMPORTED_719_CASE_NOT_BYTE_IDENTICAL")
    try:
        from run_hr_ollama_continuation import generation_protocol, judge_protocol as build_judge_protocol
        if protocol != generation_protocol(run):
            fail("LOCAL_GENERATION_PROTOCOL_RECOMPUTATION_MISMATCH")
        if judge_protocol and judge_protocol != build_judge_protocol(run):
            fail("LOCAL_JUDGE_PROTOCOL_RECOMPUTATION_MISMATCH")
    except Exception as error:
        fail("LOCAL_PROTOCOL_RECOMPUTATION_FAILED:" + type(error).__name__)
    for label, entry in (("GENERATION", protocol), ("JUDGE", judge_protocol)):
        for key, expected in {"human_approved": False, "supabase_ingestion": "HOLD"}.items():
            if entry and (entry.get(key) != expected or (isinstance(expected, bool) and entry.get(key) is not expected)):
                fail("LOCAL_" + label + "_BOUNDARY_INVALID", key)
    if not judge_protocol and not allow_partial:
        fail("LOCAL_COMPACT_JUDGE_PROTOCOL_REQUIRED")
    generation_sha = file_sha(run / "generation-protocol.json") if protocol else None
    judge_sha = file_sha(run / "judge-protocol.json") if judge_protocol else None
    historical_generation = load(run / "imported-api/generation-protocol.json")
    bind(API / "imports.json", historical_generation.get("imports_sha256"), "ORIGINAL_API_IMPORT_MANIFEST_CHANGED")
    original_generation = load(run / "imported-local/generation-protocol.json")
    for key, relative in (("runtime_sha256", "server/hr_ollama.py"), ("transport_sha256", "server/ollama_local.py"),
                          ("runner_sha256", "scripts/run_ollama_hr_960.py")):
        bind(ROOT / relative, original_generation.get(key), "FROZEN_ORIGINAL_RUNTIME_CODE_CHANGED")
    cases = rows(GOLD)
    gold = {case["case_id"]: case for case in cases}
    required = sum(len(c["answer_rubric"]["required_points"]) for c in cases)
    forbidden = sum(len(c["answer_rubric"]["must_not_claim"]) for c in cases)
    if (len(cases), len(gold), required, forbidden) != (960, 960, 1842, 2880):
        fail("ORIGINAL_GOLD_960_1842_2880_CONTRACT_INVALID")
    try:
        freeze = read(FROZEN / "golden-freeze-manifest.json")
        for relative, expected in freeze["files"].items():
            bind(_under(FROZEN, relative), expected, "FROZEN_GOLD_ARTIFACT_CHANGED")
        if (FROZEN / "baseline-golden.jsonl").read_bytes() != GOLD.read_bytes():
            fail("ORIGINAL_GOLD_NOT_BYTE_IDENTICAL")
        fingerprints = rows(FROZEN / "baseline-field-hashes.jsonl")
        if len(fingerprints) != 960 or {r["case_id"] for r in fingerprints} != set(gold):
            fail("ORIGINAL_GOLD_FINGERPRINT_COVERAGE_INVALID")
        for entry in fingerprints:
            case = gold[entry["case_id"]]
            protected = {k: case[k] for k in ("case_id", "task_code", "question", "reference_answer", "expected_action", "answer_rubric", "gold_evidence_ids")}
            if entry.get("protected_case_sha256") != value_sha(protected):
                fail("ORIGINAL_GOLD_FIELD_CHANGED", entry["case_id"])
    except (OSError, ValueError, KeyError):
        fail("FROZEN_GOLD_PROOF_INVALID")
    question_rows = rows(FROZEN / "generation-questions.jsonl")
    if len(question_rows) != 960 or {r.get("case_id") for r in question_rows} != set(gold):
        fail("QUESTION_ONLY_CASE_SET_INVALID")
    for question in question_rows:
        if set(question) != {"case_id", "question"} or question.get("question") != gold.get(question.get("case_id"), {}).get("question"):
            fail("GOLD_OR_CHANGED_QUESTION_IN_GENERATION_INPUT", question.get("case_id"))
    source_rows = load(run / "runtime-sources.json", [])
    sources = {r["id"]: legacy.normalize_source(r) for r in source_rows}
    active = {r["id"]: legacy.normalize_source(r) for r in rows(LOCAL / "data/active-sources.jsonl")}
    if len(source_rows) != len(sources) or len(sources) != 561 or set(sources) != set(active):
        fail("EXACT_561_FROZEN_ACTIVE_SOURCES_REQUIRED")
    from server import hr_evidence
    for sid, source in sources.items():
        if (source.get("company") != "KEPCO" or source.get("answer_eligible") is not True or source.get("review_only") is not False
            or source.get("human_approved") is not False or source.get("ktcs_applicable") is not False
            or text_sha(source.get("text", "")) != source.get("text_sha256") or hr_evidence.PRIVATE.search(source.get("text", ""))
            or any(source.get(k) != active.get(sid, {}).get(k) for k in ("text", "text_sha256", "file_version_key", "source_file_sha256"))):
            fail("FROZEN_ACTIVE_SOURCE_GUARD_INVALID", sid)
    mapping_rows = rows(FROZEN / "current-case-coverage-final.jsonl")
    mapping = {r["case_id"]: r for r in mapping_rows}
    if len(mapping_rows) != 960 or set(mapping) != set(gold):
        fail("FROZEN_SOURCE_MAPPING_CASE_COVERAGE_INVALID")
    eligible = {cid for cid, row in mapping.items() if row.get("final_runtime_evidence_complete") is True}
    if len(eligible) != 751:
        fail("FROZEN_751_ELIGIBLE_SCOPE_INVALID")
    additions = defaultdict(list)
    for row in rows(FROZEN / "essential-condition-checks.jsonl"):
        additions[row["case_id"]].append(row)
    if sum(map(len, additions.values())) != 130:
        fail("SEPARATE_130_SUPPLEMENT_CONTRACT_INVALID")
    by_id = {sid: {**source, "document_title": source.get("title"), "heading_path": source.get("section")} for sid, source in sources.items()}
    tokenizer_path = LOCAL / "runtime/tokenizer/tokenizer.json"
    tokenizer = None
    if bind(tokenizer_path, transport.TOKENIZER_SHA256, "PINNED_TOKENIZER_BYTES_CHANGED"):
        from tokenizers import Tokenizer
        tokenizer = Tokenizer.from_file(str(tokenizer_path))
    new_receipts, historical_local, historical_api, historical_api_started = {}, {}, {}, {}
    for folder, destination in ((run / "receipts", new_receipts), (run / "imported-local/receipts", historical_local),
        (run / "imported-api/receipts", historical_api), (run / "imported-api/receipts/started", historical_api_started)):
        for path in folder.glob("*.json"):
            receipt = load(path)
            rid = receipt.get("id")
            if rid in destination or rid != path.stem:
                fail("DUPLICATE_OR_MISNAMED_RECEIPT", path)
            destination[rid] = receipt
    recovery = audit_permission_recoveries(run, new_receipts, gold, generation_sha, tokenizer=tokenizer)
    archived_receipts = recovery["archived_receipts"]
    for issue in recovery["issues"]:
        fail(issue)
    for rid, cid in archived_receipts.items():
        warnings.append(dict(code="ARCHIVED_PERMISSION_ERROR_COMPLETION_AND_USAGE_UNKNOWN", id=cid, receipt_id=rid))
    allowed_hold_receipts = set()
    for path in (run / "answers").glob("*.json"):
        candidate = load(path)
        for embedded in (candidate.get("response") or {}).get("provider_calls", []):
            receipt = new_receipts.get(embedded.get("id"))
            if receipt and new_empty_output_hold(candidate, receipt):
                allowed_hold_receipts.add(receipt["id"])
    for rid, receipt in new_receipts.items():
        if rid in archived_receipts:
            continue
        for issue in receipt_issues(receipt, tokenizer=tokenizer, allow_closed_answer_hold=rid in allowed_hold_receipts):
            fail(issue, rid)
    if set(historical_api) != set(historical_api_started):
        fail("HISTORICAL_API_STARTED_FINAL_RECEIPT_SET_MISMATCH")
    for rid, receipt in historical_local.items():
        for issue in legacy.receipt_issues(receipt):
            fail("HISTORICAL_" + issue, rid)
    answers, hashes, cohorts, linked, inherited_holds, new_provider_holds = {}, {}, {}, set(), set(), set()
    for path in (run / "answers").glob("*.json"):
        answer = load(path)
        cid = answer.get("case_id")
        if cid not in gold or cid in answers or path.stem != cid:
            fail("UNKNOWN_DUPLICATE_OR_MISNAMED_ANSWER", path)
            continue
        answers[cid], hashes[cid] = answer, file_sha(path)
        imported = cid in successful
        origin = successful[cid]["origin"] if imported else "ollama_low_batch32"
        cohorts[cid] = origin
        if answer.get("error"):
            fail("ANSWER_EXECUTION_ERROR", cid)
        if answer.get("question_sha256") != text_sha(gold[cid]["question"]):
            fail("ANSWER_QUESTION_HASH_INVALID", cid)
        displayed = answer.get("response") or {}
        if answer.get("response_sha256") != value_sha(displayed):
            fail("DISPLAY_RESPONSE_HASH_INVALID", cid)
        for issue in legacy.displayed_issues(displayed, gold[cid], sources):
            fail(issue, cid)
        calls = displayed.get("provider_calls", [])
        if not imported:
            if answer.get("protocol_sha256") != generation_sha or answer.get("generation_origin") != "ollama_low_batch32":
                fail("NEW_LOCAL_ANSWER_PROTOCOL_OR_ORIGIN_INVALID", cid)
            if displayed.get("provider") != "ollama" or displayed.get("model") != transport.MODEL or displayed.get("model_digest") != transport.DIGEST:
                fail("NEW_LOCAL_DISPLAY_PROVIDER_IDENTITY_INVALID", cid)
            if answer.get("model_called") is not bool(calls) or answer.get("provider_receipt_ids") != [r.get("id") for r in calls]:
                fail("NEW_LOCAL_ANSWER_CALL_BINDING_INVALID", cid)
            if displayed.get("paragraphs") and not calls:
                fail("NEW_LOCAL_DISPLAY_BODY_WITHOUT_RECEIPT", cid)
        for embedded in calls:
            rid = embedded.get("id")
            receipt = (historical_local if origin == "ollama_imported" else historical_api if origin == "openai_imported" else new_receipts).get(rid)
            if not receipt or any(receipt.get(k) != v for k, v in embedded.items()):
                fail("ANSWER_WITHOUT_IDENTICAL_PHYSICAL_RECEIPT", cid)
                continue
            if receipt.get("phase") != "answer" or receipt.get("status") != "completed":
                if origin == "ollama_imported" and inherited_empty_provider_hold(answer, receipt, original_bytes_verified=hashes[cid] == successful[cid]["sha256"]):
                    inherited_holds.add(cid)
                    warnings.append(dict(code="PRESERVED_LOCAL_LENGTH_HOLD_NOT_VALID_GENERATION", id=cid))
                elif not imported and new_empty_output_hold(answer, receipt):
                    new_provider_holds.add(cid)
                    warnings.append(dict(code="NEW_LOCAL_CLOSED_OUTPUT_HOLD_NOT_VALID_GENERATION", id=cid))
                else:
                    fail("ANSWER_RECEIPT_PHASE_OR_STATE_INVALID", cid)
            if origin == "openai_imported":
                for issue in historical_api_issues(receipt, historical_api_started.get(rid)):
                    fail(issue, cid)
                try:
                    request_payload = json.loads(receipt["request"]["input"][0]["content"][0]["text"])
                    from server.hr_ollama import INSTRUCTIONS
                    payload, schema = answer_payload(displayed, gold[cid]["question"])
                    if (request_payload != payload or receipt["request"]["instructions"] != INSTRUCTIONS
                        or receipt["request"]["text"]["format"]["schema"] != schema
                        or receipt.get("case_id") != cid or answer.get("input_payload") != payload
                        or answer.get("input_sha256") != value_sha(payload) or answer.get("schema_sha256") != value_sha(schema)):
                        fail("HISTORICAL_API_FULL_QUESTION_SOURCE_INPUT_CHANGED", cid)
                except Exception:
                    fail("HISTORICAL_API_INPUT_RECOMPUTATION_FAILED", cid)
            if not imported:
                linked.add(rid)
                try:
                    from server.hr_ollama import INSTRUCTIONS
                    payload, schema = answer_payload(displayed, gold[cid]["question"])
                    if answer.get("input_payload") != payload or answer.get("input_sha256") != value_sha(payload) or answer.get("schema_sha256") != value_sha(schema):
                        fail("NEW_LOCAL_ANSWER_INPUT_OR_SCHEMA_HASH_INVALID", cid)
                    prompt = transport.OllamaClient.prompt(INSTRUCTIONS, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
                    for issue in receipt_issues(receipt, expected_prompt=prompt, expected_schema=schema, phase="answer",
                                               allow_closed_answer_hold=cid in new_provider_holds):
                        fail(issue, cid)
                except (KeyError, ValueError, TypeError):
                    fail("NEW_LOCAL_ANSWER_INPUT_RECOMPUTATION_FAILED", cid)
    judgments, strict, content, raw_complete = {}, set(), set(), set()
    for path in (run / "judgments").glob("*.json"):
        record = load(path)
        cid = record.get("case_id")
        if cid not in answers or cid in judgments or path.stem != cid:
            fail("UNKNOWN_DUPLICATE_OR_UNANSWERED_JUDGMENT", path)
            continue
        judgments[cid] = record
        displayed = answers[cid].get("response") or {}
        if record.get("answer_file_sha256") != hashes[cid] or record.get("judge_protocol_sha256") != judge_sha:
            fail("JUDGMENT_ANSWER_OR_PROTOCOL_HASH_INVALID", cid)
        try:
            payload = compact.build_payload(gold[cid], displayed, mapping[cid]["mapped_unit_ids"], by_id, additions[cid])
            schema = compact.compact_schema(payload)
            if "schema_sha256" in record and record.get("schema_sha256") != value_sha(schema):
                fail("COMPACT_JUDGMENT_SCHEMA_HASH_INVALID", cid)
            receipt = new_receipts.get((record.get("receipt") or {}).get("id"))
            case = dict(gold[cid], _compact_expected_additions=additions[cid])
            for issue in compact_record_issues(record, displayed, case, payload, receipt):
                fail(issue, cid)
            if record.get("model_called") is True and receipt:
                linked.add(receipt["id"])
                prompt = transport.OllamaClient.prompt(compact.COMPACT_REQUEST_SYSTEM, json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
                for issue in receipt_issues(receipt, expected_prompt=prompt, expected_schema=schema, phase="answer_judgment"):
                    fail(issue, cid)
        except Exception as error:
            fail("COMPACT_JUDGMENT_RECOMPUTATION_FAILED:" + type(error).__name__, cid)
        judgment = record.get("judgment") or {}
        rubric = gold[cid]["answer_rubric"]
        counts = (len(rubric["required_points"]), len(rubric["must_not_claim"]))
        if legacy.strict_grade(judgment, displayed, *counts):
            strict.add(cid)
        if legacy.strict_grade(judgment, {**displayed, "status": "answered"}, *counts):
            content.add(cid)
        if judgment.get("verdict") == "COMPLETE":
            raw_complete.add(cid)
    for issue in recovery_final_issues(archived_receipts, answers, new_receipts):
        fail(issue)
    unlinked_receipts = set(new_receipts) - linked - set(archived_receipts)
    if unlinked_receipts:
        fail("NEW_LOCAL_RECEIPT_WITHOUT_FINAL_CASE_RECORD", ",".join(sorted(unlinked_receipts)))
    missing_answers, missing_judgments = sorted(set(gold) - set(answers)), sorted(set(gold) - set(judgments))
    if not allow_partial and (missing_answers or missing_judgments):
        fail("FULL_960_RUN_INCOMPLETE")
    if not allow_partial and Counter(cohorts.values()) != Counter(ollama_imported=601, openai_imported=118, ollama_low_batch32=241):
        fail("FINAL_601_118_241_COHORT_COUNTS_INVALID")
    answer_errors, judge_errors = sum(bool(a.get("error")) for a in answers.values()), sum(bool(j.get("error")) for j in judgments.values())
    def metrics(ids):
        ids = set(ids)
        return dict(denominator=len(ids), answers=len(ids & set(answers)), judgments=len(ids & set(judgments)),
            raw_complete=len(ids & raw_complete), strict_complete=len(ids & strict), content_complete=len(ids & content),
            strict_complete_rate=len(ids & strict) / len(ids) if ids else None,
            content_complete_rate=len(ids & content) / len(ids) if ids else None)
    unknown_api_ids = sorted(rid for rid, receipt in historical_api.items() if receipt.get("token_usage_known") is not True)
    return dict(schema="klink.hr.local-continuation.verification.v1", passed=not failures,
        full_960_complete=not failures and not missing_answers and not missing_judgments and not answer_errors and not judge_errors,
        all_960_have_result_records=not missing_answers and not missing_judgments, allow_partial=allow_partial,
        answers=len(answers), judgments=len(judgments), expected_cases=len(gold), original_required_points=required,
        original_forbidden_claims=forbidden, active_sources=len(sources), eligible_cases=len(eligible), supplemental_condition_drafts=sum(map(len, additions.values())),
        answer_execution_errors=answer_errors, judgment_execution_errors=judge_errors, strict_complete=len(strict), content_complete=len(content), raw_complete=len(raw_complete),
        all_cases=metrics(gold), eligible_cases_metrics=metrics(eligible),
        per_generator={origin: metrics({cid for cid, group in cohorts.items() if group == origin}) for origin in ("ollama_imported", "openai_imported", "ollama_low_batch32")},
        displayed_status_counts=dict(Counter((a.get("response") or {}).get("status", "execution_error") for a in answers.values())),
        inherited_provider_error_answer_cases=len(inherited_holds), inherited_provider_error_answer_case_ids=sorted(inherited_holds),
        new_local_provider_error_answer_cases=len(new_provider_holds), new_local_provider_error_answer_case_ids=sorted(new_provider_holds),
        imported_historical_receipt_status_counts=dict(Counter(r.get("status") for r in historical_local.values())),
        imported_unknown_local_usage_receipt_ids=sorted(rid for rid, r in historical_local.items() if r.get("token_usage_known") is not True),
        historical_api_receipts=len(historical_api), historical_api_receipt_status_counts=dict(Counter(r.get("status") for r in historical_api.values())),
        historical_api_unknown_usage_receipt_ids=unknown_api_ids, historical_api_unknown_usage_receipts=len(unknown_api_ids),
        historical_api_started_intents=len(historical_api_started), historical_api_calls_remain_canceled=True,
        receipts=len(new_receipts), new_local_receipt_status_counts=dict(Counter(r.get("status") for r in new_receipts.values())),
        archived_permission_error_attempts=len(archived_receipts), archived_permission_error_receipt_ids=sorted(archived_receipts),
        archived_permission_error_unknown_usage_receipt_ids=sorted(archived_receipts), archived_unknown_usage_assumed_zero=False,
        current_local_receipts=len(new_receipts) - len(archived_receipts),
        current_local_unknown_usage_receipts=sum(r.get("token_usage_known") is not True for rid, r in new_receipts.items() if rid not in archived_receipts),
        actual_input_tokens=sum(r.get("prompt_eval_count") or 0 for r in new_receipts.values()),
        actual_output_tokens=sum(r.get("eval_count") or 0 for r in new_receipts.values()), new_openai_api_calls=0,
        judge_integrity_holds=sum(bool((j.get("judgment") or {}).get("judge_integrity_hold")) for j in judgments.values()),
        missing_answers=missing_answers, missing_judgments=missing_judgments, failures=failures, warnings=warnings,
        serving_profile=LOW_BATCH_PROFILE, judge_driver_profile=PROFILE, human_approved=False, ktcs_applicable=False,
        semantic_judgment="LOCAL_AUTOMATED_SOURCE_BASED_JUDGMENT_NOT_INDEPENDENT_HUMAN_APPROVAL",
        independent_human_evaluation=False, supabase_ingestion="HOLD", external_database_writes=0,
        verifier_model_calls=0, verifier_network_calls=0, prior_scores_modified=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=DEFAULT_RUN)
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = audit(args.run, allow_partial=args.allow_partial)
    if args.output:
        target = args.output.resolve()
        if not target.is_relative_to(DEFAULT_RUN.resolve()):
            raise ValueError("VERIFICATION_OUTPUT_OUTSIDE_LOCAL_CONTINUATION")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    print(json.dumps({k: result[k] for k in ("passed", "full_960_complete", "answers", "judgments", "strict_complete", "receipts")}))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
