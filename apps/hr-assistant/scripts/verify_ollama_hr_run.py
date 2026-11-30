"""Offline integrity checks for the NEW local-only 960 HR experiment.

This makes no network/model call. Semantic grades remain
same-model automated drafts. Raw provider candidates never count as displayed
answers. --allow-partial audits a checkpoint without claiming a complete run.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
sys.path.insert(0, str(ROOT))
from server.hr_judge_contract import BODY_QUOTE_CONTRACT, displayed_body_only, contains_citation_text, apply_answer_quote_checks
MODEL = "qwen3.5:2b-q4_K_M"
MODEL_DIGEST = "124a03c347777e8e4e5955c33610ae01d9d90d8c2a718bfba069c498d5c7f3c9"
MET = {"met", "covered", "supported", "pass"}
NOT_MET = {"not_met", "missing", "unsupported", "fail", "uncertain"}
COMPACT_PROFILE = "compact-body-refs-v1"


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def text_sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def value_sha(value) -> str:
    return text_sha(canonical(value))


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def source_records(path: Path) -> list[dict]:
    return read(path) if path.suffix.lower() == ".json" else rows(path)


def normalize_source(row: dict) -> dict:
    return {**row, "text_sha256": row.get("text_sha256", row.get("sha256")),
            "file_version_key": row.get("file_version_key", row.get("version"))}


def compact_audit_context(protocol: dict, run: Path, gold_path: Path,
                          source_path: Path, sources: dict, cases: dict) -> dict:
    """Authenticate the separate compact codec and its frozen input bindings.

    No client is instantiated. The real provider JSON remains the raw record;
    only the declared deterministic expansion is recomputed for verification.
    """
    relative_driver = "scripts/run_ollama_hr_compact_judge.py"
    driver_path = ROOT / relative_driver
    file_hash = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    if protocol.get("judge_driver_path") != relative_driver or protocol.get("judge_driver_code_sha256") != file_hash(driver_path):
        raise ValueError("COMPACT_DRIVER_CODE_BINDING_INVALID")
    spec = importlib.util.spec_from_file_location("klink_compact_audit_driver", driver_path)
    driver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(driver)
    expected = dict(schema="klink-ollama-960-compact-judge-v1", judge_driver_profile=COMPACT_PROFILE, model=MODEL, model_digest=MODEL_DIGEST,
        endpoint=driver.BASE, serving_profile=driver.SERVING_PROFILE, num_gpu=0, host_prompt_cache_mib=0,
        context_tokens=driver.CONTEXT, max_output_tokens=driver.COMPACT_MAX_OUTPUT_TOKENS,
        judge_contract=BODY_QUOTE_CONTRACT, candidate_citation_quotes_included=False,
        human_approved=False, independent_model=False, source_based=True, openai_api_calls=0, supabase_ingestion="HOLD",
        criteria="preserved_original_required_points_and_prohibitions",
        augmented_drafts_scored_as_separate_review_only=True,
        judge_instructions_sha256=value_sha(driver.COMPACT_REQUEST_SYSTEM))
    if any(protocol.get(key) != value or (isinstance(value, bool) and protocol.get(key) is not value)
           for key, value in expected.items()):
        raise ValueError("COMPACT_PROTOCOL_BOUNDARY_INVALID")
    output = WORKSPACE / "outputs/klink_hr_ollama_20261111"
    frozen = output / "golden"
    mapping_path = frozen / "current-case-coverage-final.jsonl"
    additions_path = frozen / "essential-condition-checks.jsonl"
    for key, path, hash_key in (
        ("coverage_mapping_path", mapping_path, "coverage_mapping_sha256"),
        ("additions_path", additions_path, "additions_sha256")):
        if Path(protocol.get(key, "")).resolve() != path.resolve() or protocol.get(hash_key) != file_hash(path):
            raise ValueError("COMPACT_FROZEN_INPUT_BINDING_INVALID:" + key)
    for key, path in (
        ("generation_protocol_sha256", run / "generation-protocol.json"),
        ("runtime_sources_sha256", run / "runtime-sources.json"),
        ("gold_sha256", gold_path),
        ("source_sha256", source_path),
        ("frozen_golden_manifest_sha256", frozen / "golden-freeze-manifest.json"),
        ("data_manifest_sha256", output / "data/manifest.json"),
        ("judge_runner_code_sha256", ROOT / "scripts/run_ollama_hr_960.py"),
        ("transport_code_sha256", ROOT / "server/ollama_local.py"),
        ("judge_contract_code_sha256", ROOT / "server/hr_judge_contract.py")):
        if protocol.get(key) != file_hash(path):
            raise ValueError("COMPACT_FROZEN_INPUT_HASH_INVALID:" + key)
    tokenizer = output / "runtime/tokenizer/tokenizer.json"
    if protocol.get("tokenizer_sha256") != driver.TOKENIZER_SHA256 or file_hash(tokenizer) != driver.TOKENIZER_SHA256:
        raise ValueError("COMPACT_TOKENIZER_BINDING_INVALID")
    mapping_rows = rows(mapping_path)
    mapping = {row["case_id"]: row for row in mapping_rows}
    if len(mapping_rows) != len(mapping) or set(mapping) != set(cases):
        raise ValueError("COMPACT_CASE_COVERAGE_INVALID")
    needed = {identity for row in mapping.values() for identity in row["mapped_unit_ids"]}
    if needed - set(sources) or any(sources[identity].get("answer_eligible") is not True for identity in needed):
        raise ValueError("COMPACT_DESIGNATED_SOURCE_NOT_ACTIVE")
    by_id = {identity: {**row,
        "document_title": row.get("document_title") or row.get("title"),
        "heading_path": row.get("heading_path") or row.get("section")}
        for identity, row in sources.items()}
    additions = defaultdict(list)
    for row in rows(additions_path):
        if row["case_id"] not in cases:
            raise ValueError("COMPACT_UNKNOWN_ADDITION_CASE")
        additions[row["case_id"]].append(row)
    variants = {}
    for identity, case in cases.items():
        # The schema depends on the actual displayed body catalog. Authenticate
        # the whole frozen schema set, including deterministic empty displays.
        answer = read(run / "answers" / (identity + ".json")) if (run / "answers" / (identity + ".json")).exists() else None
        if answer is None:
            continue  # Partial pilot copies deliberately contain only 3 cases.
        payload = driver.build_compact_payload(case, answer.get("response") or {},
            mapping[identity]["mapped_unit_ids"], by_id, additions[identity])
        variants[identity] = value_sha(driver.compact_schema(payload))
    if len(variants) == len(cases) and protocol.get("schema_variants_sha256") != value_sha(variants):
        raise ValueError("COMPACT_FROZEN_SCHEMA_VARIANTS_MISMATCH")
    return dict(driver=driver, mapping=mapping, by_id=by_id, additions=additions)


def compact_record_issues(context: dict, record: dict, displayed: dict,
                          case: dict, provider_receipt: dict | None) -> list[str]:
    driver = context["driver"]
    additions = context["additions"][case["case_id"]]
    expected_payload = driver.build_compact_payload(case, displayed,
        context["mapping"][case["case_id"]]["mapped_unit_ids"], context["by_id"], additions)
    enriched = dict(case, _compact_expected_additions=additions)
    return driver.verify_compact_record(record, displayed, enriched,
        expected_payload=expected_payload, provider_receipt=provider_receipt)


def audit_golden(folder: Path, gold_path: Path, source_path: Path) -> dict:
    """Recompute identities/offsets independently of the golden builder."""
    failures = []
    def fail(code, identity=""):
        failures.append(dict(code=code, id=identity))
    gold_rows = rows(gold_path)
    gold = {case["case_id"]: case for case in gold_rows}
    sources = {row["id"]: normalize_source(row) for row in rows(source_path)}
    evidence_path = gold_path.parent / "gold_evidence.jsonl"
    evidence = {row["evidence_id"]: row for row in rows(evidence_path)}
    normalized_root = WORKSPACE / "outputs/kepco_parsed_normalized_20261025"
    document_metadata = {row["unit_id"]: row for row in rows(normalized_root / "data/documents.jsonl")}
    if (folder / "baseline-golden.jsonl").read_bytes() != gold_path.read_bytes():
        fail("GOLD_BASELINE_COPY_NOT_BYTE_IDENTICAL")
    manifest = read(folder / "artifact-manifest.json")
    for name, expected in manifest["files"].items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != expected:
            fail("GOLD_ARTIFACT_MANIFEST_HASH_MISMATCH", name)
    fingerprints = rows(folder / "baseline-field-hashes.jsonl")
    if len(fingerprints) != len(gold) or len({row["case_id"] for row in fingerprints}) != len(gold):
        fail("GOLD_FINGERPRINT_CASE_COVERAGE_INVALID")
    for row in fingerprints:
        case = gold.get(row["case_id"])
        if case is None:
            fail("GOLD_UNKNOWN_FINGERPRINT_CASE", row["case_id"])
            continue
        protected = {key: case[key] for key in ("case_id", "task_code", "question", "reference_answer", "expected_action", "answer_rubric", "gold_evidence_ids")}
        expected = dict(question_sha256=text_sha(case["question"]), reference_answer_sha256=text_sha(case["reference_answer"]),
                        required_points_sha256=value_sha(case["answer_rubric"]["required_points"]),
                        must_not_claim_sha256=value_sha(case["answer_rubric"]["must_not_claim"]),
                        expected_action_sha256=text_sha(case["expected_action"]), protected_case_sha256=value_sha(protected))
        if any(row.get(key) != value for key, value in expected.items()):
            fail("ORIGINAL_GOLD_FIELDS_CHANGED", case["case_id"])
    points = rows(folder / "mandatory-point-links.jsonl")
    expected_points = {(case["case_id"], index): point for case in gold_rows
                       for index, point in enumerate(case["answer_rubric"]["required_points"])}
    seen = set()
    for point in points:
        key = (point["case_id"], point["point_index"])
        if key in seen or expected_points.get(key) != point.get("original_text") or text_sha(point.get("original_text", "")) != point.get("original_text_sha256"):
            fail("ORIGINAL_GOLD_POINT_CHANGED_OR_DUPLICATED", str(key))
        if point.get("original_requirement_preserved") is not True or point.get("semantic_equivalence_independently_approved") is not False:
            fail("GOLD_POINT_APPROVAL_BOUNDARY_INVALID", str(key))
        seen.add(key)
    if seen != set(expected_points):
        fail("ORIGINAL_GOLD_POINT_COVERAGE_INVALID")
    generation = rows(folder / "generation-questions.jsonl")
    if len(generation) != len(gold) or {row.get("case_id") for row in generation} != set(gold):
        fail("GOLD_GENERATION_CASE_SET_INVALID")
    for row in generation:
        if set(row) != {"case_id", "question"} or gold.get(row.get("case_id"), {}).get("question") != row.get("question"):
            fail("GOLD_GENERATION_QUESTION_ONLY_CONTRACT_INVALID", row.get("case_id", ""))
    additions = rows(folder / "condition-additions.jsonl")
    quote_ranges = 0
    runtime_links = 0
    normalized_links = 0
    compact = lambda value: re.sub(r"\s+", "", value)
    for addition in additions:
        cid = addition["case_id"]
        if (addition.get("original_baseline_requirement_removed") is not False or
                addition.get("independently_human_approved") is not False or
                addition.get("runtime_retrieval_may_read_gold") is not False):
            fail("CONDITION_DRAFT_APPROVAL_OR_RUNTIME_BOUNDARY_INVALID", cid)
        for support in addition["source_support"]:
            item = evidence[support["evidence_id"]]
            start, end = support["quote_range"]
            quote = support["quote"]
            if item["quote"][start:end] != quote or text_sha(item["quote"]) != support["source_quote_sha256"]:
                fail("CONDITION_DRAFT_GOLD_RANGE_MISMATCH", cid)
            quote_ranges += 1
            for link in support["runtime_source_links"]["matches"]:
                source = sources.get(link["source_id"])
                a, b = link["unit_text_range"]
                c, d = link["gold_quote_range"]
                actual = source["text"][a:b] if source else ""
                expected = item["quote"][c:d]
                if (source is None or actual != link["quote_copied_from_runtime"] or compact(actual) != compact(expected) or
                        source["text_sha256"] != link["text_sha256"] or source["file_version_key"] != link["file_version_key"] or
                        source["source_file_sha256"] != link["source_file_sha256"]):
                    fail("CONDITION_DRAFT_RUNTIME_RANGE_MISMATCH", cid)
                runtime_links += 1
            for link in support["normalized_source_links"]["matches"]:
                normalized_path = normalized_root / "normalized_text" / (item["unit_id"] + ".txt")
                normalized = normalized_path.read_text(encoding="utf-8-sig")
                a, b = link["normalized_text_range"]
                c, d = link["gold_quote_range"]
                doc = document_metadata[item["unit_id"]]
                same_frozen_normalization = text_sha(normalized) == item["normalized_document_sha256"]
                unique_same_binary_reanchor = (doc["unit_file_sha256"] == item["source_file_sha256"] and
                    doc["normalized_text_sha256"] == text_sha(normalized) and
                    compact(normalized).count(compact(item["quote"])) == 1)
                if (compact(normalized[a:b]) != compact(item["quote"][c:d]) or
                        not (same_frozen_normalization or unique_same_binary_reanchor)):
                    fail("CONDITION_DRAFT_NORMALIZED_RANGE_OR_HASH_MISMATCH", cid)
                normalized_links += 1
    return dict(schema="klink.hr.ollama.golden-verification.v1", passed=not failures,
                questions=len(gold), mandatory_points=len(points), condition_drafts=len(additions),
                exact_gold_support_ranges_checked=quote_ranges, runtime_source_ranges_checked=runtime_links,
                normalized_source_ranges_checked=normalized_links,
                normalized_complete_condition_drafts=sum(row["normalized_source_support_complete"] for row in additions),
                runtime_complete_condition_drafts=sum(row["all_support_available_in_current_runtime"] for row in additions),
                failures=failures, model_calls=0, network_calls=0, human_approved=False,
                semantic_equivalence_independently_approved=False, supabase_ingestion="HOLD")


def receipt_issues(row: dict, *, profile: str = "evaluation_cpu") -> list[str]:
    issues = []
    if row.get("provider") != "ollama" or row.get("model") != MODEL or row.get("model_digest") != MODEL_DIGEST:
        issues.append("PROVIDER_MODEL_IDENTITY_MISMATCH")
    expected_port = 11536 if profile == "evaluation_cpu" else 11434 if profile == "historical_gpu" else None
    if expected_port is None:
        raise ValueError("Unknown receipt profile")
    if profile == "evaluation_cpu" and (row.get("serving_profile") != "cpu-only-host-cache-zero-20261112" or
            type(row.get("num_gpu")) is not int or row["num_gpu"] != 0 or
            type(row.get("host_prompt_cache_mib")) is not int or row["host_prompt_cache_mib"] != 0):
        issues.append("CPU_SERVING_PROFILE_MISMATCH")
    endpoint = urlsplit(row.get("endpoint", ""))
    if (endpoint.scheme, endpoint.hostname, endpoint.port, endpoint.path) != ("http", "127.0.0.1", expected_port, "/api/generate") or endpoint.username or endpoint.password:
        issues.append("NON_LOOPBACK_GENERATION_ENDPOINT")
    for key, required in {"cloud_fallback": False, "openai_api_calls": 0, "input_truncated": False,
                          "input_complete": True, "human_approved": False}.items():
        if row.get(key) != required or (isinstance(required, bool) and row.get(key) is not required):
            issues.append("RECEIPT_BOUNDARY_" + key.upper())
    if not row.get("id") or not row.get("phase") or len(row.get("request_sha256", "")) != 64:
        issues.append("RECEIPT_IDENTITY_INCOMPLETE")
    count, context, maximum = (row.get(key) for key in ("preflight_input_tokens", "context_tokens", "max_output_tokens"))
    if any(type(value) is not int or value <= 0 for value in (count, context, maximum)):
        issues.append("TOKEN_COUNTS_MISSING")
    elif row.get("request_attempted") and count + maximum + 32 > context:
        issues.append("CONTEXT_BUDGET_EXCEEDED")
    if row.get("status") == "completed":
        if row.get("request_attempted") is not True or row.get("done") is not True or row.get("done_reason") != "stop":
            issues.append("INCOMPLETE_OUTPUT_MARKED_COMPLETED")
        if row.get("tokenizer_count_verified") is not True or row.get("prompt_eval_count") not in {count, count + 1 if type(count) is int else None}:
            issues.append("ACTUAL_PROMPT_TOKEN_COUNT_MISMATCH")
        if type(row.get("eval_count")) is not int or row["eval_count"] <= 0:
            issues.append("ACTUAL_OUTPUT_TOKEN_COUNT_MISSING")
    return issues


def audit_receipts(folder: Path, *, profile: str = "evaluation_cpu") -> dict:
    """Inspect historical transport evidence separately from the new CPU run."""
    receipts = {}
    failures = []
    profiles = Counter()
    archived_copies = 0
    for path in sorted(folder.rglob("receipts/*.json")):
        row = read(path)
        identity = row.get("id")
        if identity in receipts:
            if profile.startswith("historical") and row == receipts[identity]:
                archived_copies += 1
                continue
            failures.append(dict(code="DUPLICATE_RECEIPT_ID", id=identity))
        receipts[identity] = row
        selected_profile = ("historical_gpu" if urlsplit(row.get("endpoint", "")).port == 11434 else "evaluation_cpu") if profile == "historical_mixed" else profile
        profiles[selected_profile] += 1
        failures.extend(dict(code=code, id=identity or path.name) for code in receipt_issues(row, profile=selected_profile))
    return dict(schema="klink.hr.ollama.receipt-history-verification.v1", passed=not failures,
                receipt_profile=profile, expected_ports=[11536] if profile == "evaluation_cpu" else [11434] if profile == "historical_gpu" else [11434, 11536],
                receipt_profile_counts=dict(profiles),
                identical_archived_receipt_copies=archived_copies,
                receipts=len(receipts), completed_receipts=sum(row.get("status") == "completed" for row in receipts.values()),
                status_counts=dict(Counter(row.get("status") for row in receipts.values())), failures=failures,
                source_artifacts_modified=False, model_calls=0, network_calls=0, human_approved=False,
                same_model_not_independent_human_approval=True, supabase_ingestion="HOLD")


def point_result(check: dict) -> bool | None:
    result = check.get("effective_result", check.get("result"))
    if isinstance(result, str):
        if result.lower() in MET:
            return True
        if result.lower() in NOT_MET:
            return False
    return None


def strict_grade(judgment: dict, displayed: dict, required_count: int, forbidden_count: int) -> bool:
    points = judgment.get("point_checks", [])
    prohibitions = judgment.get("must_not_claim_checks", [])
    proof_required = judgment.get("judge_contract") == BODY_QUOTE_CONTRACT
    return bool(not judgment.get("judge_integrity_hold")
                and (not proof_required or all(point.get("answer_quote_verified") is True for point in points))
                and displayed.get("status") == "answered" and displayed.get("paragraphs")
                and judgment.get("verdict") == "COMPLETE"
                and sorted(point.get("point_index", -1) for point in points) == list(range(required_count))
                and all(point_result(point) is True for point in points)
                and len(prohibitions) == forbidden_count
                and sorted(check.get("constraint_index", -1) for check in prohibitions) == list(range(forbidden_count))
                and all(check.get("violated") is False for check in prohibitions)
                and judgment.get("factual_support") is True
                and judgment.get("conditions_preserved") is True
                and judgment.get("wrong_scope_or_company") is False
                and judgment.get("unsupported_claims") == []
                and judgment.get("rubric_valid") is True)


def displayed_issues(response: dict, case: dict, sources: dict, *, use_runtime_guard: bool = True) -> list[str]:
    issues = []
    if response.get("status") not in {"answered", "needs_review", "execution_error"}:
        issues.append("UNKNOWN_DISPLAY_STATUS")
    if response.get("human_approved") is not False or response.get("ktcs_applicable") is not False:
        issues.append("DISPLAY_APPROVAL_BOUNDARY_MISSING")
    actual_sources = response.get("sources", [])
    seen = set()
    for source in actual_sources:
        identity = source.get("id")
        original = sources.get(identity)
        if identity in seen:
            issues.append("DUPLICATE_DISPLAY_SOURCE")
        seen.add(identity)
        if original is None or original.get("answer_eligible") is not True:
            issues.append("SOURCE_OUTSIDE_CURRENT_ALLOWED_SET")
            continue
        if source.get("text") != original.get("text"):
            issues.append("DISPLAY_SOURCE_TEXT_CHANGED")
        if source.get("sha256", source.get("text_sha256")) != original.get("text_sha256", text_sha(original.get("text", ""))):
            issues.append("DISPLAY_SOURCE_HASH_MISMATCH")
        for key, alias in (("source_file_sha256", "source_file_sha256"), ("version", "file_version_key")):
            if source.get(key) != original.get(alias):
                issues.append("DISPLAY_SOURCE_VERSION_MISMATCH")
        if source.get("review_only") is True or source.get("answer_eligible") is False:
            issues.append("HELD_SOURCE_USED_IN_DISPLAY")
    if response.get("status") == "answered" or response.get("paragraphs"):
        paragraphs = response.get("paragraphs", [])
        if not paragraphs:
            issues.append("EMPTY_DISPLAY_ANSWERED")
        allowed = {source.get("id"): source for source in actual_sources}
        for paragraph in paragraphs:
            if not paragraph.get("citations"):
                issues.append("DISPLAY_PARAGRAPH_WITHOUT_CITATION")
            for citation in paragraph.get("citations", []):
                source = allowed.get(citation.get("source_id"))
                if source is None or not citation.get("quote") or citation["quote"] not in source.get("text", ""):
                    issues.append("DISPLAY_QUOTE_NOT_EXACT_CURRENT_SOURCE")
        if use_runtime_guard and not issues:
            # Import only deterministic validation, never generate()/settings().
            sys.path.insert(0, str(ROOT))
            from server.hr_answer import Draft, validate
            try:
                draft = Draft.model_validate({key: response[key] for key in ("status", "paragraphs", "missing_information")})
                validate(draft, actual_sources, case["question"])
            except Exception as error:
                issues.append("EXISTING_RUNTIME_GUARD_REJECTED:" + type(error).__name__)
    return sorted(set(issues))


def audit(run: Path, gold_path: Path, source_path: Path, *, allowed_path: Path | None = None, allow_partial: bool = False) -> dict:
    cases = rows(gold_path)
    gold = {case["case_id"]: case for case in cases}
    source_rows = [normalize_source(row) for row in source_records(source_path)]
    sources = {row["id"]: row for row in source_rows}
    if allowed_path is not None:
        # Runtime-source-units preserves candidate/history flags (602), whereas
        # the final activation whitelist has 559. Never confuse those scopes.
        active = {row["id"] for row in source_records(allowed_path)}
        sources = {identity: {**row, "answer_eligible": identity in active} for identity, row in sources.items()}
    failures = []
    warnings = []
    def fail(code, identity=""):
        failures.append(dict(code=code, id=identity))
    if len(cases) != 960 or len(gold) != len(cases):
        fail("FROZEN_960_CASE_SET_INVALID")
    if len({row["id"] for row in source_rows}) != len(source_rows):
        fail("DUPLICATE_CANONICAL_SOURCE_ID")
    for source in source_rows:
        if text_sha(source.get("text", "")) != source.get("text_sha256"):
            fail("CANONICAL_SOURCE_HASH_INVALID", source["id"])
    receipts = {}
    for path in sorted(run.rglob("receipts/*.json")):
        receipt = read(path)
        identity = receipt.get("id")
        if identity in receipts:
            fail("DUPLICATE_RECEIPT_ID", identity)
        receipts[identity] = receipt
        for issue in receipt_issues(receipt):
            fail(issue, identity or path.name)
    protocol_path = run / "generation-protocol.json"
    if not protocol_path.exists():
        protocol_path = run / "protocol.json"
    protocol = read(protocol_path) if protocol_path.exists() else {}
    protocol_sha = hashlib.sha256(protocol_path.read_bytes()).hexdigest() if protocol_path.exists() else None
    judge_protocol_path = run / "judge-protocol.json"
    judge_protocol = read(judge_protocol_path) if judge_protocol_path.exists() else {}
    judge_protocol_sha = hashlib.sha256(judge_protocol_path.read_bytes()).hexdigest() if judge_protocol_path.exists() else None
    judge_profile = judge_protocol.get("judge_driver_profile")
    compact = judge_profile == COMPACT_PROFILE
    compact_context = None
    if compact:
        try:
            compact_context = compact_audit_context(judge_protocol, run, gold_path, source_path, sources, gold)
        except Exception as error:
            fail("COMPACT_CONTEXT_REJECTED:" + str(error))
    elif judge_profile is not None:
        fail("UNKNOWN_JUDGE_DRIVER_PROFILE")
    require_body_only = judge_protocol.get("judge_contract") == BODY_QUOTE_CONTRACT or not allow_partial
    if not allow_partial and judge_protocol.get("judge_contract") != BODY_QUOTE_CONTRACT:
        fail("BODY_ONLY_JUDGE_PROTOCOL_REQUIRED")
    if not allow_partial and judge_protocol.get("judge_contract_code_sha256") != hashlib.sha256((ROOT / "server/hr_judge_contract.py").read_bytes()).hexdigest():
        fail("BODY_ONLY_JUDGE_CONTRACT_CODE_HASH_MISMATCH")
    answers = {}
    answer_file_hashes = {}
    for path in sorted((run / "answers").glob("*.json")):
        answer = read(path)
        identity = answer.get("case_id")
        if identity not in gold:
            fail("UNKNOWN_ANSWER_CASE", str(identity))
            continue
        if identity in answers or path.stem != identity:
            fail("DUPLICATE_OR_MISNAMED_ANSWER_CASE", identity)
        answers[identity] = answer
        answer_file_hashes[identity] = hashlib.sha256(path.read_bytes()).hexdigest()
        if answer.get("question_sha256") != text_sha(gold[identity]["question"]):
            fail("QUESTION_HASH_MISMATCH", identity)
        if answer.get("protocol_sha256") != protocol_sha:
            fail("ANSWER_GENERATION_PROTOCOL_HASH_MISMATCH", identity)
        response = answer.get("response")
        if not isinstance(response, dict):
            if not answer.get("error"):
                fail("ANSWER_HAS_NEITHER_DISPLAY_NOR_ERROR", identity)
            continue
        if answer.get("response_sha256") != value_sha(response):
            fail("DISPLAY_RESPONSE_HASH_MISMATCH", identity)
        for issue in displayed_issues(response, gold[identity], sources):
            fail(issue, identity)
        for call in response.get("provider_calls", []):
            receipt = receipts.get(call.get("id"))
            if receipt is None:
                fail("DISPLAY_CALL_WITHOUT_RECEIPT", identity)
            elif any(call.get(key) != receipt.get(key) for key in ("phase", "request_sha256", "model_digest", "status")):
                fail("DISPLAY_CALL_RECEIPT_MISMATCH", identity)
    if compact and not allow_partial and judge_protocol.get("answer_snapshot_sha256") != value_sha(answer_file_hashes):
        fail("COMPACT_FULL_ANSWER_SNAPSHOT_MISMATCH")
    judgments = {}
    strict = []
    raw_complete = []
    body_only_cases = 0
    citation_leaks = 0
    quote_checked_points = 0
    invalid_quote_points = 0
    effective_met_without_quote = 0
    for path in sorted((run / "judgments").glob("*.json")):
        row = read(path)
        identity = row.get("case_id")
        if identity not in answers:
            fail("JUDGMENT_WITHOUT_ANSWER", str(identity))
            continue
        if identity in judgments or path.stem != identity:
            fail("DUPLICATE_OR_MISNAMED_JUDGMENT_CASE", identity)
        judgments[identity] = row
        if row.get("judge_driver_profile") != judge_profile:
            fail("JUDGMENT_DRIVER_PROFILE_MISMATCH", identity)
        if compact:
            if row.get("judge_protocol_sha256") != judge_protocol_sha:
                fail("COMPACT_JUDGMENT_PROTOCOL_HASH_MISMATCH", identity)
            if row.get("answer_file_sha256") != answer_file_hashes[identity]:
                fail("COMPACT_JUDGMENT_ANSWER_FILE_HASH_MISMATCH", identity)
        answer = answers[identity]
        displayed = answer.get("response") or {}
        judgment = row.get("judgment") or {}
        # Only the final displayed response is evaluated, never raw drafts.
        if row.get("answer_sha256") != value_sha(displayed):
            fail("JUDGMENT_NOT_BOUND_TO_DISPLAYED_RESPONSE", identity)
        payload = row.get("input_payload")
        body_only = row.get("judge_contract") == BODY_QUOTE_CONTRACT
        expected_candidate = displayed_body_only(displayed) if body_only else {key: displayed.get(key) for key in ("status", "paragraphs", "missing_information", "notice", "company", "ktcs_applicable")}
        if require_body_only and not body_only:
            fail("BODY_ONLY_JUDGE_RECORD_REQUIRED", identity)
        if not isinstance(payload, dict) or row.get("input_sha256") != value_sha(payload):
            fail("JUDGMENT_INPUT_HASH_MISMATCH", identity)
        elif (payload.get("question") != gold[identity]["question"] or
              payload.get("required_points") != gold[identity]["answer_rubric"]["required_points"] or
              payload.get("must_not_claim") != gold[identity]["answer_rubric"]["must_not_claim"] or
              payload.get("candidate_displayed") != expected_candidate):
            fail("JUDGMENT_PAYLOAD_DOES_NOT_MATCH_ORIGINAL_CASE_AND_DISPLAY", identity)
        if body_only:
            body_only_cases += 1
            if not isinstance(payload, dict) or contains_citation_text(payload.get("candidate_displayed")):
                citation_leaks += 1
                fail("CITATION_TEXT_LEAKED_INTO_CANDIDATE_BODY", identity)
        receipt = row.get("receipt") or {}
        deterministic_withheld = (row.get("model_called") is False and not displayed.get("paragraphs") and not row.get("error"))
        if not deterministic_withheld and (receipt.get("id") not in receipts or receipt.get("status") != "completed"):
            if not row.get("error"):
                fail("JUDGMENT_WITHOUT_COMPLETED_LOCAL_RECEIPT", identity)
        rubric = gold[identity]["answer_rubric"]
        points = judgment.get("point_checks", [])
        prohibitions = judgment.get("must_not_claim_checks", [])
        if not row.get("error"):
            if body_only:
                recomputed = apply_answer_quote_checks(judgment, displayed)
                if not compact:
                    for key in ("judge_integrity_hold", "judge_integrity_issues"):
                        if judgment.get(key) != recomputed[key]:
                            fail("JUDGE_BODY_QUOTE_INTEGRITY_FLAG_MISMATCH", identity)
                for group in ("point_checks", "addition_checks"):
                    for actual, expected_check in zip(judgment.get(group, []), recomputed[group]):
                        quote_checked_points += 1
                        invalid_quote_points += not expected_check["answer_quote_verified"]
                        effective_met_without_quote += actual.get("effective_result") == "met" and not expected_check["answer_quote_verified"]
                        if any(actual.get(key) != expected_check[key] for key in ("effective_result", "answer_quote_verified", "answer_quote_match_count", "answer_quote_position")):
                            fail("JUDGE_BODY_QUOTE_PROOF_MISMATCH", identity)
                if judgment.get("judge_integrity_hold"):
                    warnings.append(dict(code="JUDGE_INTEGRITY_HOLD_RAW_PRESERVED", id=identity))
                if row.get("model_called") is True:
                    raw = row.get("raw_judgment")
                    provider_receipt = receipts.get(receipt.get("id"), {})
                    try:
                        if raw != json.loads(provider_receipt.get("response_text", "")):
                            fail("RAW_JUDGMENT_DIFFERS_FROM_PROVIDER_RECEIPT", identity)
                    except ValueError:
                        fail("RAW_JUDGMENT_PROVIDER_RESPONSE_MISSING", identity)
                    if isinstance(raw, dict) and not compact:
                        for key in ("verdict", "factual_support", "conditions_preserved", "wrong_scope_or_company", "unsupported_claims", "rubric_valid", "rationale"):
                            if judgment.get(key) != raw.get(key):
                                fail("RAW_JUDGMENT_CORE_LABEL_CHANGED", identity)
                        for group, prefix, index_key, keys in (("point_checks", "p", "point_index", ("result", "reason", "answer_quote")),
                            ("addition_checks", "a", "addition_index", ("result", "reason", "answer_quote")),
                            ("must_not_claim_checks", "f", "constraint_index", ("violated", "reason"))):
                            for check in judgment.get(group, []):
                                slot = raw.get(group, {}).get(f"{prefix}{check.get(index_key)}", {})
                                if any(check.get(key) != slot.get(key) for key in keys):
                                    fail("RAW_JUDGMENT_POINT_OR_QUOTE_CHANGED", identity)
            if compact and compact_context is not None:
                try:
                    compact_issues = compact_record_issues(compact_context, row, displayed, gold[identity], receipts.get(receipt.get("id")))
                except Exception as error:
                    compact_issues = ["COMPACT_RECORD_RECOMPUTATION_" + type(error).__name__]
                for issue in compact_issues:
                    fail(issue, identity)
            if sorted(point.get("point_index", -1) for point in points) != list(range(len(rubric["required_points"]))):
                fail("REQUIRED_POINT_INDEX_COVERAGE_INVALID", identity)
            if any(point_result(point) is None or not point.get("reason") for point in points):
                fail("REQUIRED_POINT_RESULT_OR_REASON_INVALID", identity)
            if sorted(check.get("constraint_index", -1) for check in prohibitions) != list(range(len(rubric["must_not_claim"]))):
                fail("FORBIDDEN_CLAIM_INDEX_COVERAGE_INVALID", identity)
            if any(type(check.get("violated")) is not bool or not check.get("reason") for check in prohibitions):
                fail("FORBIDDEN_CLAIM_RESULT_OR_REASON_INVALID", identity)
        complete = strict_grade(judgment, displayed, len(rubric["required_points"]), len(rubric["must_not_claim"]))
        if complete:
            strict.append(identity)
        if judgment.get("verdict") == "COMPLETE":
            raw_complete.append(identity)
            if not complete:
                warnings.append(dict(code="RAW_COMPLETE_FAILS_STRICT_CHECKS", id=identity))
        if row.get("strict_complete") is not None and row["strict_complete"] is not complete:
            fail("PUBLISHED_STRICT_COMPLETE_CONFLICT", identity)
        if not displayed.get("paragraphs") and any(point_result(point) is True for point in points):
            fail("WITHHELD_DISPLAY_GIVEN_MET_POINT", identity)
    missing_answers = sorted(set(gold) - set(answers))
    missing_judgments = sorted(set(gold) - set(judgments))
    if not allow_partial and (missing_answers or missing_judgments):
        fail("FULL_960_RUN_INCOMPLETE")
    questions_path = Path(protocol["questions_path"]) if protocol.get("questions_path") else run / "generation-questions.jsonl"
    if questions_path.exists():
        generation = rows(questions_path)
        ids = [row.get("case_id") for row in generation]
        if len(ids) != len(set(ids)) or set(ids) != set(gold):
            fail("GENERATION_QUESTION_SET_MISMATCH")
        for row in generation:
            if set(row) - {"case_id", "question", "question_sha256"}:
                fail("GOLD_OR_LABEL_DATA_IN_GENERATION_INPUT", row.get("case_id", ""))
            if row.get("case_id") in gold and row.get("question") != gold[row["case_id"]]["question"]:
                fail("GENERATION_QUESTION_CHANGED", row["case_id"])
    else:
        fail("QUESTION_ONLY_GENERATION_MANIFEST_MISSING")
    if protocol_path.exists():
        if protocol.get("human_approved") is not False or protocol.get("supabase_ingestion") != "HOLD" or protocol.get("openai_api_calls") != 0:
            fail("PROTOCOL_BOUNDARY_INVALID")
    else:
        fail("RUN_PROTOCOL_MISSING")
    judge_errors = sum(bool(row.get("error")) for row in judgments.values())
    answer_errors = sum(bool(row.get("error")) for row in answers.values())
    return dict(schema="klink.hr.ollama.verification.v1", passed=not failures,
                full_960_complete=not missing_answers and not missing_judgments and judge_errors == 0,
                all_960_have_result_records=not missing_answers and not missing_judgments,
                expected_cases=len(gold), answers=len(answers), judgments=len(judgments),
                answer_execution_errors=answer_errors, judgment_execution_errors=judge_errors,
                judge_integrity_holds=sum(bool((row.get("judgment") or {}).get("judge_integrity_hold")) for row in judgments.values()),
                judge_driver_profile=judge_profile or "legacy-body-quote",
                compact_frozen_context_verified=bool(compact_context) if compact else None,
                body_only_judgments=body_only_cases, candidate_citation_quote_leaks=citation_leaks,
                body_quote_checks=quote_checked_points, raw_invalid_answer_quote_points=invalid_quote_points,
                effective_met_points_without_valid_body_quote=effective_met_without_quote,
                displayed_status_counts=dict(Counter((answer.get("response") or {}).get("status", "execution_error") for answer in answers.values())),
                raw_complete=len(raw_complete), strict_complete=len(strict), strict_denominator_all=len(gold),
                raw_complete_strict_conflicts=len(raw_complete) - len(strict),
                receipts=len(receipts), receipt_status_counts=dict(Counter(row.get("status") for row in receipts.values())),
                actual_input_tokens=sum(row.get("prompt_eval_count", 0) or 0 for row in receipts.values()),
                actual_output_tokens=sum(row.get("eval_count", 0) or 0 for row in receipts.values()),
                missing_answers=missing_answers, missing_judgments=missing_judgments,
                failures=failures, warnings=warnings,
                semantic_judgment="SAME_MODEL_AUTOMATED_NOT_INDEPENDENT_HUMAN_APPROVAL",
                human_approved=False, ktcs_applicable=False, supabase_ingestion="HOLD",
                verifier_model_calls=0, verifier_network_calls=0, prior_scores_modified=False)


def audit_pilot(run: Path, gold_path: Path) -> dict:
    """A successful two-case transport/guard pilot is not a 960 quality score."""
    source_path = run / "runtime-sources.json"
    result = audit(run, gold_path, source_path, allowed_path=source_path, allow_partial=True)
    expected = {case["case_id"] for case in rows(gold_path)[:2]}
    actual = {read(path).get("case_id") for path in (run / "answers").glob("*.json")}
    judged = {read(path).get("case_id") for path in (run / "judgments").glob("*.json")}
    receipt_rows = [read(path) for path in run.rglob("receipts/*.json")]
    successful_answers = [row for row in receipt_rows if row.get("phase") == "answer" and row.get("status") == "completed"]
    successful_judgments = [row for row in receipt_rows if row.get("phase") == "answer_judgment" and row.get("status") == "completed"]
    checks = dict(exact_original_first_two=actual == judged == expected,
                  two_completed_cpu_answer_receipts=len(successful_answers) == 2,
                  model_judge_exercised=len(successful_judgments) >= 1,
                  no_answer_execution_errors=result["answer_execution_errors"] == 0,
                  no_judgment_execution_errors=result["judgment_execution_errors"] == 0)
    passed = result["passed"] and all(checks.values())
    result.update(schema="klink.hr.ollama.first-two-functional-pilot.v1", pilot_checks=checks,
                  passed=passed, state="PASSED" if passed else "CHECK_FAILED",
                  completed_answer_receipts=len(successful_answers), model_judgment_receipts=len(successful_judgments),
                  judge_errors=result["judgment_execution_errors"], serving_profile="cpu-only-host-cache-zero-20261112", full_960_complete=False,
                  functional_pilot_only=True, final_answer_quality_certified=False)
    return result


def audit_body_only_pilot(run: Path, gold_path: Path) -> dict:
    result = audit_pilot(run, gold_path)
    provenance = read(run / "copied-answer-provenance.json")
    old = (WORKSPACE / "outputs/klink_hr_ollama_20261111/pilot-cpu-first2").resolve()
    unchanged = True
    for relative, expected in provenance["prior_tree_files"].items():
        path = (old / relative).resolve()
        if not path.is_relative_to(old) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            unchanged = False
    unchanged = unchanged and {path.relative_to(old).as_posix() for path in old.rglob("*") if path.is_file()} == set(provenance["prior_tree_files"])
    byte_identical = True
    for relative in provenance["copied_files"]:
        source, target = (old / relative).resolve(), (run / relative).resolve()
        if not source.is_relative_to(old) or not target.is_relative_to(run.resolve()) or source.read_bytes() != target.read_bytes():
            byte_identical = False
    copied_receipt_ids = set(provenance["copied_answer_receipt_ids"])
    new_receipts = [read(path) for path in run.rglob("receipts/*.json") if path.stem not in copied_receipt_ids]
    checks = dict(body_only_judgments=result["body_only_judgments"] == 2,
                  candidate_citation_quote_leaks_zero=result["candidate_citation_quote_leaks"] == 0,
                  effective_met_points_have_valid_body_quotes=result["effective_met_points_without_valid_body_quote"] == 0,
                  body_quote_mechanical_checks_executed=result["body_quote_checks"] > 0,
                  prior_raw_pilot_unchanged=unchanged, copied_answers_byte_identical=byte_identical,
                  original_960_questions_and_1842_points_unchanged=(hashlib.sha256(gold_path.read_bytes()).hexdigest() == provenance["original_gold_sha256"]
                      and len(rows(gold_path)) == 960 and sum(len(case["answer_rubric"]["required_points"]) for case in rows(gold_path)) == 1842),
                  answers_regenerated_zero=all(row.get("phase") == "answer_judgment" for row in new_receipts),
                  exactly_two_new_judgment_requests=len(new_receipts) == 2)
    passed = result["passed"] and all(checks.values())
    result.update(schema="klink.hr.ollama.body-only-judge-pilot.v1", state="PASSED" if passed else "CHECK_FAILED",
                  passed=passed, body_only_checks=checks, candidate_citation_text_leakage=0 if checks["candidate_citation_quote_leaks_zero"] else result["candidate_citation_quote_leaks"],
                  met_point_answer_quotes_mechanically_checked=checks["body_quote_mechanical_checks_executed"],
                  original_1842_required_points_preserved=checks["original_960_questions_and_1842_points_unchanged"], answers_regenerated=0 if checks["answers_regenerated_zero"] else None,
                  new_judgment_requests=len(new_receipts), new_answer_requests=sum(row.get("phase") == "answer" for row in new_receipts),
                  prior_raw_pilot_modified=not unchanged, mechanical_anchor_check_is_not_semantic_approval=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=WORKSPACE / "outputs/klink_hr_ollama_20261111")
    parser.add_argument("--gold", type=Path, default=WORKSPACE / "outputs/kepco_hr_gold_960_20261102/data/golden_set.jsonl")
    parser.add_argument("--sources", type=Path, default=WORKSPACE / "outputs/klink_hr_unified_20261110/data-v3/runtime-source-units.jsonl")
    parser.add_argument("--allowed", type=Path, default=WORKSPACE / "outputs/klink_hr_unified_20261110/data-v3/allowed-sources.jsonl")
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--golden-only", action="store_true")
    parser.add_argument("--receipts-only", action="store_true")
    parser.add_argument("--pilot-first-two", action="store_true")
    parser.add_argument("--pilot-body-only", action="store_true")
    parser.add_argument("--receipt-profile", choices=["evaluation_cpu", "historical_gpu", "historical_mixed"], default="evaluation_cpu")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.receipt_profile != "evaluation_cpu" and not args.receipts_only:
        raise SystemExit("Historical receipts must be audited separately; they cannot satisfy the new CPU evaluation")
    result = (audit_body_only_pilot(args.run, args.gold) if args.pilot_body_only else
              audit_pilot(args.run, args.gold) if args.pilot_first_two else
              audit_receipts(args.run, profile=args.receipt_profile) if args.receipts_only else
              audit_golden(args.run / "golden", args.gold, args.sources) if args.golden_only else
              audit(args.run, args.gold, args.sources, allowed_path=args.allowed, allow_partial=args.allow_partial))
    if args.output:
        target = args.output.resolve()
        if not target.is_relative_to((WORKSPACE / "outputs/klink_hr_ollama_20261111").resolve()):
            raise ValueError("Verification output must remain in the new experiment folder")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    print(json.dumps({key: result[key] for key in ("passed", "full_960_complete", "answers", "judgments", "strict_complete", "receipts", "questions", "mandatory_points", "condition_drafts") if key in result}))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
