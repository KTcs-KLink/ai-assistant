"""Offline, fail-closed provenance audit for the separate mixed-generator HR run.

No credential/configuration is read and no provider, embedding, or database call
is made. Missing checkpoints are allowed only with --allow-partial. Automated
body/source judgments are never represented as human or KTCS policy approval.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
DEFAULT_RUN = WORKSPACE / "outputs/klink_hr_api_20261113"
ORIGINAL_OUTPUT = WORKSPACE / "outputs/klink_hr_ollama_20261111"
GOLD = WORKSPACE / "outputs/kepco_hr_gold_960_20261102/data/golden_set.jsonl"
FROZEN = ORIGINAL_OUTPUT / "golden"
PROFILE = "openai-verbose-body-quotes-v1"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import verify_ollama_hr_run as legacy
import run_ollama_hr_960 as base
from server.hr_judge_contract import BODY_QUOTE_CONTRACT, apply_answer_quote_checks, contains_citation_text
from server.hr_openai_evaluation import APPROVED_MODEL, ENDPOINT, REQUEST_FORMAT, build_request, request_evidence

canonical = legacy.canonical
value_sha = legacy.value_sha
text_sha = legacy.text_sha
read = legacy.read
rows = legacy.rows


def file_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def receipt_issues(receipt: dict, started: dict | None = None, *, expected_request: dict | None = None,
                   phase: str | None = None, case_id: str | None = None) -> list[str]:
    """Recompute request, response, usage and immutable attempt evidence."""
    issues = []
    def check(ok, code):
        if not ok:
            issues.append(code)
    check(receipt.get("provider") == "openai" and receipt.get("endpoint") == ENDPOINT, "API_PROVIDER_ENDPOINT_INVALID")
    check(receipt.get("model") == receipt.get("model_requested") == APPROVED_MODEL, "API_REQUESTED_MODEL_INVALID")
    check(receipt.get("request_format") == REQUEST_FORMAT, "API_REQUEST_FORMAT_INVALID")
    check(isinstance(receipt.get("id"), str) and bool(re.fullmatch(r"[A-Za-z0-9_-]+", receipt["id"])), "API_RECEIPT_ID_INVALID")
    check(receipt.get("phase") in {"answer", "answer_judgment"}, "API_RECEIPT_PHASE_INVALID")
    if phase is not None:
        check(receipt.get("phase") == phase, "API_PHASE_BINDING_INVALID")
    if case_id is not None:
        check(receipt.get("case_id") == case_id, "API_CASE_BINDING_INVALID")
    for key, required in {"request_attempted": True, "input_complete": True, "input_truncated": False,
                          "human_approved": False, "supabase_ingestion": "HOLD", "automatic_retry": False,
                          "store": False}.items():
        check(receipt.get(key) == required and (not isinstance(required, bool) or receipt.get(key) is required), "API_BOUNDARY_" + key.upper())
    request = receipt.get("request")
    try:
        evidence = request_evidence(request)
        check(all(receipt.get(key) == expected for key, expected in evidence.items()), "API_REQUEST_HASH_INVALID")
        check(request == build_request(request["instructions"], request["input"][0]["content"][0]["text"],
              request["text"]["format"]["schema"], APPROVED_MODEL, request["max_output_tokens"]), "API_REQUEST_SHAPE_INVALID")
    except Exception:
        issues.append("API_REQUEST_EVIDENCE_INVALID")
    if expected_request is not None:
        check(request == expected_request, "API_REQUEST_DIFFERS_FROM_RECOMPUTED_INPUT")
    if started is None:
        issues.append("API_IMMUTABLE_STARTED_RECEIPT_MISSING")
    else:
        check(started.get("status") == "request_started" and started.get("raw_response") is None and
              started.get("response_text") == "" and started.get("response_id") is None, "API_STARTED_STATE_INVALID")
        immutable_keys = ("id", "provider", "endpoint", "model", "model_requested", "phase", "case_id", "request_format",
            "request", "request_sha256", "system_sha256", "input_sha256", "payload_sha256", "schema_sha256",
            "started_at", "max_output_tokens", "reasoning_effort", "service_tier", "request_timeout_seconds",
            "request_attempted", "input_complete", "input_truncated", "human_approved", "supabase_ingestion", "automatic_retry", "store")
        check(all(key in started and started.get(key) == receipt.get(key) for key in immutable_keys), "API_STARTED_INTENT_CHANGED")
    check(receipt.get("status") == "completed", "API_REQUEST_NOT_COMPLETED")
    raw = receipt.get("raw_response")
    if not isinstance(raw, dict):
        issues.append("API_FULL_RAW_RESPONSE_MISSING")
        return sorted(set(issues))
    check(raw.get("status") == receipt.get("response_status") == "completed", "API_RAW_RESPONSE_NOT_COMPLETED")
    check(isinstance(raw.get("id"), str) and bool(re.fullmatch(r"[A-Za-z0-9_.:/-]{1,200}", raw["id"]))
          and raw["id"] == receipt.get("response_id"), "API_RESPONSE_ID_INVALID")
    reported = raw.get("model")
    check(isinstance(reported, str) and bool(re.fullmatch(re.escape(APPROVED_MODEL) + r"(?:-\d{4}-\d{2}-\d{2})?", reported))
          and reported == receipt.get("model_reported"), "API_REPORTED_MODEL_INVALID")
    try:
        output = raw["output"]
        if not isinstance(output, list):
            raise ValueError("output")
        pieces = [content["text"] for item in output if item.get("type") == "message"
                  for content in item.get("content", []) if content.get("type") == "output_text"]
        refusal = any(content.get("type") == "refusal" for item in output if item.get("type") == "message" for content in item.get("content", []))
        check(bool(pieces) and all(isinstance(piece, str) for piece in pieces) and not refusal and
              "".join(pieces) == receipt.get("response_text"), "API_RESPONSE_TEXT_NOT_RAW_OUTPUT")
        candidate = json.loads(receipt["response_text"])
        from jsonschema import Draft202012Validator
        Draft202012Validator(request["text"]["format"]["schema"]).validate(candidate)
    except Exception:
        issues.append("API_RESPONSE_SCHEMA_OR_TEXT_INVALID")
    usage = raw.get("usage")
    if not isinstance(usage, dict) or usage != receipt.get("usage"):
        issues.append("API_RAW_USAGE_MISMATCH")
    else:
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            check(type(usage.get(key)) is int and usage[key] >= 0 and receipt.get(key) == usage[key], "API_USAGE_" + key.upper() + "_INVALID")
        for key, group, field in (("cached_input_tokens", "input_tokens_details", "cached_tokens"), ("reasoning_tokens", "output_tokens_details", "reasoning_tokens")):
            details = usage.get(group)
            value = details.get(field) if isinstance(details, dict) else None
            check(type(value) is int and value >= 0 and receipt.get(key) == value, "API_USAGE_" + key.upper() + "_INVALID")
        check(receipt.get("token_usage_known") is True and receipt.get("token_usage_unknown") is False, "API_KNOWN_USAGE_FLAGS_INVALID")
        if all(type(usage.get(k)) is int for k in ("input_tokens", "output_tokens", "total_tokens")):
            check(usage["input_tokens"] + usage["output_tokens"] == usage["total_tokens"], "API_USAGE_TOTAL_INCONSISTENT")
        if all(type(receipt.get(k)) is int for k in ("input_tokens", "output_tokens", "cached_input_tokens", "reasoning_tokens")):
            check(receipt["cached_input_tokens"] <= receipt["input_tokens"] and receipt["reasoning_tokens"] <= receipt["output_tokens"], "API_USAGE_DETAILS_EXCEED_TOTAL")
    return sorted(set(issues))


def deterministic_empty_judgment(payload: dict) -> dict:
    result = dict(verdict="INCOMPLETE", point_checks=[dict(point_index=i, result="not_met", reason="표시 답변 없음", answer_quote="") for i in range(len(payload["required_points"]))],
        must_not_claim_checks=[dict(constraint_index=i, violated=False, reason="표시 주장 없음") for i in range(len(payload["must_not_claim"]))],
        factual_support=False, conditions_preserved=False, wrong_scope_or_company=False, unsupported_claims=[], rubric_valid=False,
        rationale="실제 표시 답변이 없어 완전답변 점수에 포함하지 않음; 보류 적절성은 별도 검토",
        addition_checks=[dict(addition_index=i, result="not_met", reason="표시 답변 없음", answer_quote="") for i in range(len(payload["supplemental_condition_drafts"]))])
    return apply_answer_quote_checks(result, {})


def inherited_empty_provider_hold(answer: dict, receipt: dict, *, original_bytes_verified: bool) -> bool:
    """Recognize preserved local length holds, never new API failures or answers.

    These existing empty case outcomes remain visible and receive deterministic
    INCOMPLETE grades. Their provenance is accepted; their failed provider calls
    are reported explicitly rather than relabeled successful generations.
    """
    displayed = answer.get("response") or {}
    return bool(original_bytes_verified and not answer.get("error")
        and displayed.get("status") == "needs_review" and displayed.get("paragraphs") == []
        and displayed.get("validation") == "LOCAL_PROVIDER_OR_SCHEMA_ERROR"
        and receipt.get("provider") == "ollama" and receipt.get("phase") == "answer"
        and receipt.get("status") == "error" and receipt.get("safe_error_type") == "LocalModelError"
        and receipt.get("safe_error_code") == "LOCAL_OUTPUT_INCOMPLETE"
        and receipt.get("request_attempted") is True and receipt.get("done") is True
        and receipt.get("done_reason") == "length")


def judgment_issues(record: dict, displayed: dict, case: dict, expected_payload: dict,
                    receipt: dict | None) -> list[str]:
    """Preserve API JSON and deterministically recompute every effective grade."""
    issues = []
    if record.get("judge_driver_profile") != PROFILE or record.get("judge_contract") != BODY_QUOTE_CONTRACT:
        issues.append("API_JUDGE_PROFILE_OR_BODY_CONTRACT_INVALID")
    if record.get("human_approved") is not False or record.get("independent_model") is not False:
        issues.append("API_JUDGE_APPROVAL_BOUNDARY_INVALID")
    if record.get("input_payload") != expected_payload or record.get("input_sha256") != value_sha(expected_payload):
        issues.append("JUDGMENT_FULL_SOURCE_INPUT_RECOMPUTATION_MISMATCH")
    if contains_citation_text((record.get("input_payload") or {}).get("candidate_displayed")):
        issues.append("CITATION_TEXT_LEAKED_INTO_CANDIDATE_BODY")
    if record.get("answer_sha256") != value_sha(displayed):
        issues.append("JUDGMENT_DISPLAY_HASH_INVALID")
    if record.get("error"):
        return issues + ["JUDGMENT_EXECUTION_ERROR"]
    try:
        if not displayed.get("paragraphs"):
            if record.get("model_called") is not False or record.get("receipt") is not None or record.get("raw_judgment") is not None:
                issues.append("EMPTY_BODY_UNEXPECTED_MODEL_CALL")
            expected = deterministic_empty_judgment(expected_payload)
        else:
            if record.get("model_called") is not True or not receipt:
                return issues + ["JUDGMENT_WITHOUT_COMPLETED_API_RECEIPT"]
            raw = json.loads(receipt["response_text"])
            if raw != record.get("raw_judgment"):
                issues.append("RAW_JUDGMENT_DIFFERS_FROM_API_RECEIPT")
            expected = apply_answer_quote_checks(base.normalize_judgment(raw,
                len(expected_payload["required_points"]), len(expected_payload["must_not_claim"]),
                len(expected_payload["supplemental_condition_drafts"])), displayed)
        if record.get("judgment") != expected:
            issues.append("NORMALIZED_JUDGMENT_OR_BODY_PROOF_CHANGED")
        if record.get("judge_integrity_hold") is not expected["judge_integrity_hold"]:
            issues.append("JUDGE_INTEGRITY_HOLD_FLAG_MISMATCH")
    except (TypeError, KeyError, ValueError):
        issues.append("API_JUDGMENT_RECOMPUTATION_FAILED")
    return sorted(set(issues))


def _under(root: Path, relative: str) -> Path:
    result = (root / relative).resolve()
    if not result.is_relative_to(root.resolve()):
        raise ValueError("MANIFEST_PATH_ESCAPES_ROOT")
    return result


def audit(run: Path = DEFAULT_RUN, *, allow_partial: bool = False) -> dict:
    run = Path(run).resolve()
    failures, warnings = [], []
    def fail(code, identity=""):
        failures.append(dict(code=code, id=str(identity)))
    def load(path, fallback=None):
        try:
            return read(path)
        except (OSError, ValueError):
            fail("MISSING_OR_INVALID_JSON", path.name)
            return {} if fallback is None else fallback
    def hash_binding(path, expected, code):
        try:
            if not isinstance(expected, str) or file_sha(path) != expected:
                fail(code, path)
        except OSError:
            fail(code, path)
    imports = load(run / "imports.json")
    protocol = load(run / "generation-protocol.json")
    judge_protocol = load(run / "judge-protocol.json") if (run / "judge-protocol.json").exists() else {}
    if imports.get("schema") != "klink.hr.api-imports.v1":
        fail("API_IMPORTS_SCHEMA_INVALID")
    original_run = Path(imports.get("source_run", str(ORIGINAL_OUTPUT / "evaluation"))).resolve()
    if not original_run.is_relative_to(ORIGINAL_OUTPUT.resolve()):
        fail("IMPORTED_LOCAL_RUN_OUTSIDE_ORIGINAL_OUTPUT")
    successful = imports.get("successful_cases", {})
    if not isinstance(successful, dict) or len(successful) != 601:
        fail("EXACT_601_IMPORTED_SUCCESSES_REQUIRED")
        successful = successful if isinstance(successful, dict) else {}
    frozen_inputs = imports.get("frozen_inputs", {})
    if not frozen_inputs:
        fail("FROZEN_INPUT_HASH_MANIFEST_MISSING")
    for name, expected in frozen_inputs.items():
        path = Path(name)
        if not path.is_absolute() or not (path.resolve().is_relative_to((WORKSPACE / "outputs").resolve()) or path.resolve().is_relative_to(ROOT.resolve())):
            fail("FROZEN_INPUT_OUTSIDE_TASK", name)
            continue
        hash_binding(path, expected, "FROZEN_INPUT_CHANGED")
    prior_files = imports.get("prior_local_answer_files", {})
    if len(prior_files) != 602:
        fail("ORIGINAL_602_ANSWER_SNAPSHOT_REQUIRED")
    actual_prior = {p.relative_to(original_run).as_posix() for p in (original_run / "answers").glob("*.json")}
    if set(prior_files) != actual_prior:
        fail("ORIGINAL_ANSWER_FILE_SET_CHANGED")
    for relative, expected in prior_files.items():
        try:
            hash_binding(_under(original_run, relative), expected, "ORIGINAL_LOCAL_ANSWER_CHANGED")
        except ValueError:
            fail("ORIGINAL_SNAPSHOT_PATH_ESCAPE", relative)
    for relative, expected in imports.get("copied_files", {}).items():
        try:
            hash_binding(_under(run, relative), expected, "IMPORTED_COPY_BYTES_CHANGED")
        except ValueError:
            fail("IMPORTED_COPY_PATH_ESCAPE", relative)
    for cid, proof in successful.items():
        source = Path(proof.get("source_path", ""))
        if source.resolve() != (original_run / "answers" / (cid + ".json")).resolve():
            fail("IMPORTED_ANSWER_SOURCE_PATH_INVALID", cid)
        hash_binding(source, proof.get("sha256"), "IMPORTED_ORIGINAL_ANSWER_CHANGED")
        hash_binding(run / "answers" / (cid + ".json"), proof.get("sha256"), "IMPORTED_601_NOT_BYTE_IDENTICAL")
    for rid, proof in imports.get("local_receipts", {}).items():
        source = Path(proof.get("source_path", ""))
        if not source.resolve().is_relative_to(original_run):
            fail("IMPORTED_RECEIPT_SOURCE_PATH_INVALID", rid)
        hash_binding(source, proof.get("sha256"), "IMPORTED_ORIGINAL_RECEIPT_CHANGED")
        hash_binding(run / "imported-local/receipts" / (rid + ".json"), proof.get("sha256"), "IMPORTED_RECEIPT_BYTES_CHANGED")
    if not protocol:
        fail("API_GENERATION_PROTOCOL_MISSING")
    else:
        hash_binding(run / "imports.json", protocol.get("imports_sha256"), "API_IMPORTS_PROTOCOL_HASH_INVALID")
        for key, expected in {"model": APPROVED_MODEL, "human_approved": False, "supabase_ingestion": "HOLD",
                              "generation_input_contains_gold_answers": False, "generation_input_contains_rubrics": False,
                              "new_document_embeddings": 0, "external_database_writes": 0}.items():
            if protocol.get(key) != expected or (isinstance(expected, bool) and protocol.get(key) is not expected):
                fail("API_GENERATION_BOUNDARY_INVALID", key)
    gold_path = Path(judge_protocol.get("gold_path", str(GOLD)))
    if gold_path.resolve() != GOLD.resolve():
        fail("ORIGINAL_GOLD_PATH_REQUIRED")
    try:
        cases = rows(gold_path)
        gold = {c["case_id"]: c for c in cases}
    except (OSError, ValueError, KeyError):
        fail("ORIGINAL_GOLD_UNREADABLE")
        cases, gold = [], {}
    required = sum(len(c["answer_rubric"]["required_points"]) for c in cases)
    forbidden = sum(len(c["answer_rubric"]["must_not_claim"]) for c in cases)
    if len(cases) != len(gold) or (len(cases), required, forbidden) != (960, 1842, 2880):
        fail("ORIGINAL_960_1842_2880_CONTRACT_INVALID")
    try:
        freeze_manifest = read(FROZEN / "golden-freeze-manifest.json")
        for relative, expected in freeze_manifest["files"].items():
            hash_binding(_under(FROZEN, relative), expected, "FROZEN_GOLD_ARTIFACT_CHANGED")
        if (FROZEN / "baseline-golden.jsonl").read_bytes() != gold_path.read_bytes():
            fail("ORIGINAL_GOLD_NOT_BYTE_IDENTICAL")
        fingerprint = rows(FROZEN / "baseline-field-hashes.jsonl")
        for entry in fingerprint:
            case = gold[entry["case_id"]]
            protected = {key: case[key] for key in ("case_id", "task_code", "question", "reference_answer", "expected_action", "answer_rubric", "gold_evidence_ids")}
            if entry.get("protected_case_sha256") != value_sha(protected):
                fail("ORIGINAL_GOLD_FIELDS_CHANGED", entry["case_id"])
        if len(fingerprint) != 960 or len({e["case_id"] for e in fingerprint}) != 960:
            fail("GOLD_FINGERPRINT_COVERAGE_INVALID")
    except (OSError, ValueError, KeyError):
        fail("FROZEN_GOLD_PROOF_INVALID")
    source_path = run / "runtime-sources.json"
    source_rows = load(source_path, [])
    sources = {r["id"]: legacy.normalize_source(r) for r in source_rows}
    if len(source_rows) != len(sources) or len(sources) != 561:
        fail("EXACT_561_ACTIVE_SOURCES_REQUIRED")
    from server import hr_evidence
    for sid, row in sources.items():
        if (text_sha(row.get("text", "")) != row.get("text_sha256") or row.get("company") != "KEPCO"
            or row.get("answer_eligible") is not True or row.get("review_only") is not False
            or row.get("human_approved") is not False or row.get("ktcs_applicable") is not False or hr_evidence.PRIVATE.search(row.get("text", ""))):
            fail("ACTIVE_SOURCE_GUARD_INVALID", sid)
    active_path = ORIGINAL_OUTPUT / "data/active-sources.jsonl"
    try:
        active = {r["id"]: legacy.normalize_source(r) for r in rows(active_path)}
        if set(active) != set(sources) or any(any(active[sid].get(k) != row.get(k) for k in ("text", "text_sha256", "file_version_key", "source_file_sha256")) for sid, row in sources.items()):
            fail("RUNTIME_SOURCE_DIFFERS_FROM_FROZEN_ACTIVE_SOURCE")
    except (OSError, ValueError):
        fail("ACTIVE_SOURCE_INPUT_UNREADABLE")
    mapping_path = FROZEN / "current-case-coverage-final.jsonl"
    additions_path = FROZEN / "essential-condition-checks.jsonl"
    try:
        mapping_rows = rows(mapping_path)
        mapping = {r["case_id"]: r for r in mapping_rows}
        additions = defaultdict(list)
        for addition in rows(additions_path):
            additions[addition["case_id"]].append(addition)
        if len(mapping_rows) != len(mapping) or set(mapping) != set(gold):
            fail("FROZEN_CASE_MAPPING_COVERAGE_INVALID")
        if sum(len(v) for v in additions.values()) != 130:
            fail("SEPARATE_130_SUPPLEMENT_CONTRACT_INVALID")
    except (OSError, ValueError, KeyError):
        mapping, additions = {}, defaultdict(list)
        fail("FROZEN_CASE_MAPPING_OR_ADDITIONS_INVALID")
    eligible = {cid for cid, row in mapping.items() if row.get("final_runtime_evidence_complete") is True}
    if len(eligible) != 751:
        fail("FROZEN_751_ELIGIBLE_SCOPE_INVALID")
    by_id = {sid: {**s, "document_title": s.get("document_title") or s.get("title"),
                     "heading_path": s.get("heading_path") or s.get("section")} for sid, s in sources.items()}
    questions_path = Path(protocol.get("questions_path", str(FROZEN / "generation-questions.jsonl")))
    try:
        question_rows = rows(questions_path)
        if len(question_rows) != 960 or {q.get("case_id") for q in question_rows} != set(gold):
            fail("QUESTION_ONLY_CASE_COVERAGE_INVALID")
        for q in question_rows:
            if set(q) - {"case_id", "question", "question_sha256"} or q.get("question") != gold.get(q.get("case_id"), {}).get("question"):
                fail("GOLD_OR_CHANGED_QUESTION_IN_GENERATION_INPUT", q.get("case_id", ""))
        hash_binding(questions_path, protocol.get("questions_sha256"), "QUESTION_INPUT_PROTOCOL_HASH_INVALID")
    except (OSError, ValueError):
        fail("QUESTION_ONLY_MANIFEST_UNREADABLE")
    generation_sha = file_sha(run / "generation-protocol.json") if protocol else None
    old_protocol_path = run / "imported-local/generation-protocol.json"
    old_protocol_sha = file_sha(old_protocol_path) if old_protocol_path.exists() else None
    if not old_protocol_sha:
        fail("IMPORTED_LOCAL_PROTOCOL_MISSING")
    if judge_protocol:
        if judge_protocol.get("judge_driver_profile") != PROFILE:
            fail("API_JUDGE_PROTOCOL_PROFILE_INVALID")
        for key, expected in {"model": APPROVED_MODEL, "human_approved": False, "independent_model": False,
            "source_based": True, "supabase_ingestion": "HOLD", "judge_contract": BODY_QUOTE_CONTRACT,
            "candidate_citation_quotes_included": False, "criteria": "preserved_original_required_points_and_prohibitions",
            "augmented_drafts_scored_as_separate_review_only": True,
            "judge_instructions_sha256": value_sha(base.JUDGE_REQUEST_SYSTEM)}.items():
            if judge_protocol.get(key) != expected or (isinstance(expected, bool) and judge_protocol.get(key) is not expected):
                fail("API_JUDGE_PROTOCOL_BOUNDARY_INVALID", key)
        for key, path in (("generation_protocol_sha256", run / "generation-protocol.json"), ("gold_sha256", gold_path),
            ("coverage_mapping_sha256", mapping_path), ("additions_sha256", additions_path),
            ("judge_contract_code_sha256", ROOT / "server/hr_judge_contract.py")):
            hash_binding(path, judge_protocol.get(key), "API_JUDGE_PROTOCOL_INPUT_HASH_INVALID:" + key)
    elif not allow_partial:
        fail("API_JUDGE_PROTOCOL_REQUIRED")
    judge_protocol_sha = file_sha(run / "judge-protocol.json") if judge_protocol else None
    try:
        from run_hr_api_960 import generation_protocol, judge_protocol as expected_judge_protocol
        if protocol != generation_protocol(run, model=APPROVED_MODEL):
            fail("API_GENERATION_PROTOCOL_RECOMPUTATION_MISMATCH")
        if judge_protocol and judge_protocol != expected_judge_protocol(run, model=APPROVED_MODEL):
            fail("API_JUDGE_PROTOCOL_RECOMPUTATION_MISMATCH")
    except Exception as error:
        fail("API_PROTOCOL_RECOMPUTATION_FAILED:" + type(error).__name__)
    # All declared code/data/path digests are checked, not merely trusted labels.
    for label, entry in (("GENERATION", protocol), ("JUDGE", judge_protocol)):
        for key, value in entry.items():
            if key.endswith("_path") and isinstance(value, str) and key[:-5] + "_sha256" in entry:
                hash_binding(Path(value), entry[key[:-5] + "_sha256"], "API_" + label + "_PATH_HASH_INVALID")
    api_receipts, started_receipts, local_receipts = {}, {}, {}
    for folder, target in ((run / "receipts", api_receipts), (run / "receipts/started", started_receipts), (run / "imported-local/receipts", local_receipts)):
        for path in sorted(folder.glob("*.json")):
            receipt = load(path)
            rid = receipt.get("id")
            if not rid or path.stem != rid or rid in target:
                fail("DUPLICATE_OR_MISNAMED_RECEIPT", path.name)
            target[rid] = receipt
    if set(api_receipts) != set(started_receipts):
        fail("API_STARTED_FINAL_RECEIPT_SET_MISMATCH")
    for rid, receipt in api_receipts.items():
        for issue in receipt_issues(receipt, started_receipts.get(rid)):
            fail(issue, rid)
    if set(local_receipts) != set(imports.get("local_receipts", {})):
        fail("IMPORTED_LOCAL_RECEIPT_SET_MISMATCH")
    for rid, receipt in local_receipts.items():
        for issue in legacy.receipt_issues(receipt):
            fail("IMPORTED_" + issue, rid)
    answers, answer_hashes, generators, linked_receipts = {}, {}, {}, set()
    inherited_error_cases = set()
    for path in sorted((run / "answers").glob("*.json")):
        answer = load(path)
        cid = answer.get("case_id")
        if cid not in gold or cid in answers or path.stem != cid:
            fail("UNKNOWN_DUPLICATE_OR_MISNAMED_ANSWER", path.name)
            continue
        answers[cid], answer_hashes[cid] = answer, file_sha(path)
        imported = cid in successful
        generators[cid] = "ollama_imported" if imported else "openai"
        if answer.get("question_sha256") != text_sha(gold[cid]["question"]):
            fail("ANSWER_QUESTION_HASH_INVALID", cid)
        if answer.get("protocol_sha256") != (old_protocol_sha if imported else generation_sha):
            fail("ANSWER_GENERATION_PROTOCOL_HASH_INVALID", cid)
        if answer.get("error"):
            fail("ANSWER_EXECUTION_ERROR", cid)
        displayed = answer.get("response")
        if not isinstance(displayed, dict):
            fail("DISPLAY_RESPONSE_MISSING", cid)
            continue
        if answer.get("response_sha256") != value_sha(displayed):
            fail("DISPLAY_RESPONSE_HASH_INVALID", cid)
        for issue in legacy.displayed_issues(displayed, gold[cid], sources):
            fail(issue, cid)
        if not imported and displayed.get("provider") != "openai":
            fail("NEW_API_ANSWER_MISLABELED_PROVIDER", cid)
        calls = displayed.get("provider_calls", [])
        if not imported:
            if answer.get("generation_origin") != "openai" or answer.get("model_called") is not bool(calls):
                fail("API_ANSWER_GENERATION_ORIGIN_OR_CALL_FLAG_INVALID", cid)
            if answer.get("provider_receipt_ids") != [call.get("id") for call in calls]:
                fail("API_ANSWER_RECEIPT_ID_LIST_INVALID", cid)
            if displayed.get("paragraphs") and not calls:
                fail("API_DISPLAYED_BODY_WITHOUT_GENERATION_RECEIPT", cid)
            if not calls and any(answer.get(key) is not None for key in ("input_payload", "input_sha256", "schema_sha256")):
                fail("UNCALLED_API_ANSWER_HAS_GENERATION_PAYLOAD", cid)
        for call in calls:
            rid = call.get("id")
            physical = (local_receipts if imported else api_receipts).get(rid)
            if not physical:
                fail("ANSWER_CALL_WITHOUT_PHYSICAL_RECEIPT", cid)
                continue
            if any(call.get(k) != physical.get(k) for k in call):
                fail("ANSWER_SAFE_RECEIPT_DIFFERS_FROM_PHYSICAL_RECEIPT", cid)
            if physical.get("phase") != "answer" or physical.get("status") != "completed":
                bytes_verified = imported and answer_hashes[cid] == successful[cid].get("sha256")
                if imported and inherited_empty_provider_hold(answer, physical, original_bytes_verified=bytes_verified):
                    inherited_error_cases.add(cid)
                    warnings.append(dict(code="PRESERVED_IMPORTED_LOCAL_LENGTH_HOLD_NOT_VALID_GENERATION", id=cid))
                else:
                    fail("ANSWER_RECEIPT_PHASE_OR_STATE_INVALID", cid)
            if not imported:
                linked_receipts.add(rid)
                try:
                    request_payload = json.loads(physical["request"]["input"][0]["content"][0]["text"])
                    if (answer.get("input_payload") != request_payload or answer.get("input_sha256") != value_sha(request_payload)
                        or answer.get("schema_sha256") != value_sha(physical["request"]["text"]["format"]["schema"])):
                        fail("API_ANSWER_INPUT_OR_SCHEMA_HASH_INVALID", cid)
                    if set(request_payload) != {"sources", "question"} or request_payload["question"] != gold[cid]["question"]:
                        fail("API_GENERATION_CONTAINS_NON_QUESTION_INPUT", cid)
                    packed = request_payload["sources"]
                    from server import hr_answer
                    from server.hr_ollama import INSTRUCTIONS, schema
                    expected_pack, refs = [], []
                    for i, source in enumerate(displayed.get("sources", []), 1):
                        spans = []
                        for span in hr_answer.source_spans(source):
                            heading = bool(re.fullmatch(r"\s*제\s*\d+\s*조(?:의\s*\d+)?\s*\([^)]+\)\s*(?:<[^>]*>\s*)?", span["text"]))
                            ref = None if heading else f'R{i}{span["id"]}'
                            if ref:
                                refs.append(ref)
                            spans.append(dict(ref=ref, text=span["text"], heading_only=heading))
                        expected_pack.append(dict(title=source["title"], section=source["section"], employee_scope=source.get("employee_scope"), source_role=source.get("source_role"), source_spans=spans))
                    if packed != expected_pack:
                        fail("API_ANSWER_FULL_SOURCE_SPANS_DIFFER_FROM_DISPLAY_SOURCES", cid)
                    expected = build_request(INSTRUCTIONS, dict(sources=expected_pack, question=gold[cid]["question"]), schema(refs), APPROVED_MODEL, physical["max_output_tokens"])
                    for issue in receipt_issues(physical, started_receipts.get(rid), expected_request=expected, phase="answer", case_id=cid):
                        fail(issue, cid)
                except (TypeError, KeyError, ValueError):
                    fail("API_ANSWER_INPUT_RECOMPUTATION_FAILED", cid)
    judgments, strict, content, raw_complete = {}, set(), set(), set()
    quote_checks = invalid_quotes = 0
    for path in sorted((run / "judgments").glob("*.json")):
        record = load(path)
        cid = record.get("case_id")
        if cid not in answers or cid in judgments or path.stem != cid:
            fail("UNKNOWN_DUPLICATE_OR_UNANSWERED_JUDGMENT", path.name)
            continue
        judgments[cid] = record
        displayed = answers[cid].get("response") or {}
        if record.get("answer_file_sha256") != answer_hashes[cid] or record.get("judge_protocol_sha256") != judge_protocol_sha:
            fail("JUDGMENT_ANSWER_OR_PROTOCOL_HASH_INVALID", cid)
        try:
            payload = base.build_judge_payload(gold[cid], displayed, mapping[cid]["mapped_unit_ids"], by_id, additions[cid])
        except (KeyError, ValueError):
            fail("JUDGMENT_CANONICAL_PAYLOAD_UNAVAILABLE", cid)
            continue
        schema = base.judge_schema(len(payload["required_points"]), len(payload["must_not_claim"]), len(payload["supplemental_condition_drafts"]))
        if record.get("schema_sha256") != value_sha(schema):
            fail("JUDGMENT_SCHEMA_HASH_INVALID", cid)
        rid = (record.get("receipt") or {}).get("id")
        receipt = api_receipts.get(rid)
        for issue in judgment_issues(record, displayed, gold[cid], payload, receipt):
            fail(issue, cid)
        if record.get("model_called") is True and receipt:
            linked_receipts.add(rid)
            safe_receipt = record.get("receipt") or {}
            if any(safe_receipt.get(key) != receipt.get(key) for key in safe_receipt):
                fail("JUDGE_SAFE_RECEIPT_DIFFERS_FROM_PHYSICAL_RECEIPT", cid)
            expected_request = build_request(base.JUDGE_REQUEST_SYSTEM, payload,
                schema,
                APPROVED_MODEL, receipt["max_output_tokens"])
            for issue in receipt_issues(receipt, started_receipts.get(rid), expected_request=expected_request, phase="answer_judgment", case_id=cid):
                fail(issue, cid)
        j = record.get("judgment") or {}
        rubric = gold[cid]["answer_rubric"]
        args = (len(rubric["required_points"]), len(rubric["must_not_claim"]))
        if legacy.strict_grade(j, displayed, *args):
            strict.add(cid)
        if legacy.strict_grade(j, {**displayed, "status": "answered"}, *args):
            content.add(cid)
        if j.get("verdict") == "COMPLETE":
            raw_complete.add(cid)
        for group in ("point_checks", "addition_checks"):
            for check in j.get(group, []):
                quote_checks += 1
                invalid_quotes += not check.get("answer_quote_verified", False)
    missing_answers = sorted(set(gold) - set(answers))
    missing_judgments = sorted(set(gold) - set(judgments))
    if not allow_partial and (missing_answers or missing_judgments):
        fail("FULL_960_RUN_INCOMPLETE")
    orphan_receipts = sorted(set(api_receipts) - linked_receipts)
    if orphan_receipts:
        fail("API_RECEIPT_WITHOUT_FINAL_CASE_RECORD", ",".join(orphan_receipts))
    answer_errors = sum(bool(a.get("error")) for a in answers.values())
    judgment_errors = sum(bool(j.get("error")) for j in judgments.values())
    def metrics(ids):
        ids = set(ids)
        judged = ids & set(judgments)
        return dict(answers=len(ids & set(answers)), judgments=len(judged), denominator=len(ids),
            raw_complete=len(raw_complete & ids), strict_complete=len(strict & ids), content_complete=len(content & ids),
            strict_complete_rate=len(strict & ids) / len(ids) if ids else None,
            content_complete_rate=len(content & ids) / len(ids) if ids else None)
    generator_stats = {name: metrics({cid for cid, generator in generators.items() if generator == name}) for name in ("ollama_imported", "openai")}
    if not allow_partial and (generator_stats["ollama_imported"]["answers"], generator_stats["openai"]["answers"]) != (601, 359):
        fail("MIXED_GENERATOR_601_359_SCOPE_INVALID")
    complete = not missing_answers and not missing_judgments and not answer_errors and not judgment_errors
    return dict(schema="klink.hr.api.verification.v1", passed=not failures, full_960_complete=complete and not failures,
        all_960_have_result_records=not missing_answers and not missing_judgments, allow_partial=allow_partial,
        expected_cases=len(gold), original_required_points=required, original_forbidden_claims=forbidden,
        active_sources=len(sources), eligible_cases=len(eligible), supplemental_condition_drafts=sum(map(len, additions.values())),
        answers=len(answers), judgments=len(judgments), answer_execution_errors=answer_errors, judgment_execution_errors=judgment_errors,
        strict_complete=len(strict), content_complete=len(content), raw_complete=len(raw_complete),
        all_cases=metrics(gold), eligible_cases_metrics=metrics(eligible), per_generator=generator_stats,
        displayed_status_counts=dict(Counter((a.get("response") or {}).get("status", "execution_error") for a in answers.values())),
        judge_integrity_holds=sum(bool((j.get("judgment") or {}).get("judge_integrity_hold")) for j in judgments.values()),
        body_only_judgments=len(judgments), candidate_citation_quote_leaks=sum(f["code"] == "CITATION_TEXT_LEAKED_INTO_CANDIDATE_BODY" for f in failures),
        body_quote_checks=quote_checks, raw_invalid_answer_quote_points=invalid_quotes,
        receipts=len(api_receipts), imported_local_receipts=len(local_receipts), api_receipt_status_counts=dict(Counter(r.get("status") for r in api_receipts.values())),
        inherited_provider_error_answer_cases=len(inherited_error_cases), inherited_provider_error_answer_case_ids=sorted(inherited_error_cases),
        imported_historical_receipt_status_counts=dict(Counter(r.get("status") for r in local_receipts.values())),
        imported_unknown_usage_receipts=sum(r.get("token_usage_known") is not True for r in local_receipts.values()),
        imported_unknown_usage_receipt_ids=sorted(rid for rid, r in local_receipts.items() if r.get("token_usage_known") is not True),
        actual_input_tokens=sum(r.get("input_tokens") or 0 for r in api_receipts.values()), actual_output_tokens=sum(r.get("output_tokens") or 0 for r in api_receipts.values()),
        cached_input_tokens=sum(r.get("cached_input_tokens") or 0 for r in api_receipts.values()), reasoning_tokens=sum(r.get("reasoning_tokens") or 0 for r in api_receipts.values()),
        unknown_usage_receipts=sum(r.get("token_usage_known") is not True for r in api_receipts.values()),
        missing_answers=missing_answers, missing_judgments=missing_judgments, failures=failures, warnings=warnings,
        human_approved=False, ktcs_applicable=False, independent_human_evaluation=False,
        semantic_judgment="AUTOMATED_SOURCE_BASED_MODEL_JUDGMENT_NOT_INDEPENDENT_HUMAN_APPROVAL",
        supabase_ingestion="HOLD", external_database_writes=0, prior_scores_modified=False, verifier_model_calls=0, verifier_network_calls=0)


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
            raise ValueError("API_VERIFICATION_OUTPUT_OUTSIDE_NEW_RUN")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    print(json.dumps({key: result[key] for key in ("passed", "full_960_complete", "answers", "judgments", "strict_complete", "content_complete", "receipts")}))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
