"""Build an evaluation-only, source-checked HR golden v2 draft.

The frozen 960 questions, original rubric and scores remain authoritative for
baseline comparisons. Existing GPT proposals are rechecked against the actual
question/source strings and exported as a separate candidate rubric, never as
human-approved truth. This module is not imported by runtime retrieval.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
import hashlib
import html
import json
from pathlib import Path
import re
from typing import Any


REQUIRED = {"DIRECT_REQUIREMENT", "ESSENTIAL_CONDITION"}
CLASSES = REQUIRED | {"OPTIONAL_BACKGROUND", "UNSUPPORTED_OR_AMBIGUOUS"}
ACTIONS = {"ANSWER_FROM_SOURCE", "EXPLAIN_SOURCE_LIMITATION", "CLARIFY_REQUIRED", "UNVERIFIABLE"}
CONDITIONS = re.compile(r"다만|경우|때에는|한하여|제외|이상|이하|이내|초과|미만|아니|않|별도|따로|별표|제\s*\d+\s*조")
TASKS = {f"01.{i:02d}" for i in range(1, 9)}


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def rows(path: Path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


def write_rows(path: Path, records):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(canonical(record) + "\n")


def coverage(text: str, ranges: list[list[int]]) -> bool:
    covered = bytearray(len(text))
    for a, b in ranges:
        if not isinstance(a, int) or not isinstance(b, int) or not 0 <= a <= b <= len(text):
            return False
        covered[a:b] = b"\x01" * (b - a)
    return all(char.isspace() or covered[i] for i, char in enumerate(text))


def validate_support(items, case, evidence) -> list[str]:
    errors = []
    if not isinstance(items, list):
        return ["SUPPORT_NOT_ARRAY"]
    for support in items:
        eid = support.get("evidence_id")
        if eid not in case["gold_evidence_ids"] or eid not in evidence:
            errors.append("SUPPORT_ID_OUTSIDE_CASE")
            continue
        source = evidence[eid]
        quote = support.get("quote")
        if not isinstance(quote, str) or not quote.strip() or quote not in source["quote"]:
            errors.append("SUPPORT_QUOTE_NOT_EXACT")
            continue
        start = source["quote"].find(quote)
        if support.get("quote_range") != [start, start + len(quote)]:
            errors.append("SUPPORT_RANGE_NOT_EXACT")
        if support.get("source_quote_sha256") != source["quote_sha256"]:
            errors.append("SUPPORT_SOURCE_HASH_MISMATCH")
    return sorted(set(errors))


def validate_atom(atom, case, evidence) -> list[str]:
    errors = validate_support(atom.get("source_support"), case, evidence)
    cls = atom.get("classification")
    if cls not in CLASSES:
        errors.append("UNKNOWN_ATOM_CLASSIFICATION")
    anchor = atom.get("question_quote")
    if not isinstance(anchor, str) or anchor not in case["question"]:
        errors.append("QUESTION_ANCHOR_NOT_EXACT")
    elif cls in REQUIRED and not anchor.strip():
        errors.append("REQUIRED_QUESTION_ANCHOR_EMPTY")
    if cls != "UNSUPPORTED_OR_AMBIGUOUS" and not atom.get("source_support"):
        errors.append("SOURCE_SUPPORT_EMPTY")
    if not isinstance(atom.get("text"), str) or not atom["text"].strip():
        errors.append("ATOM_TEXT_EMPTY")
    if not isinstance(atom.get("rationale"), str) or not atom["rationale"].strip():
        errors.append("ATOM_RATIONALE_EMPTY")
    return sorted(set(errors))


def build_rubric(case, proposal, evidence):
    """Revalidate every original point and atom; never silently drop a point."""
    problems, point_checks, required, optional, review = [], [], [], [], []
    originals = case["answer_rubric"]["required_points"]
    if proposal is None:
        return dict(status="HOLD", hold_reasons=["SEMANTIC_PROPOSAL_MISSING"],
                    required_atoms=[], optional_background=[], review_atoms=[], point_checks=[])
    if (proposal.get("question") != case["question"]
            or proposal.get("question_sha256") != text_sha(case["question"])
            or proposal.get("original_required_points") != originals
            or proposal.get("original_reference_answer") != case["reference_answer"]
            or proposal.get("original_expected_action") != case["expected_action"]
            or proposal.get("original_must_not_claim") != case["answer_rubric"]["must_not_claim"]
            or proposal.get("original_conditions_and_exceptions_required") != case["answer_rubric"].get("conditions_and_exceptions_required")
            or proposal.get("task_code") != case.get("task_code")):
        problems.append("PROPOSAL_ORIGINAL_INPUT_MISMATCH")
    audit = proposal.get("audit", {})
    action = proposal.get("suggested_expected_action")
    if action not in ACTIONS or audit.get("suggested_expected_action") != action:
        problems.append("SUGGESTED_ACTION_INVALID")
    problems.extend(validate_support(audit.get("expected_action_source_support"), case, evidence))
    action_anchor = audit.get("expected_action_question_quote")
    if not isinstance(action_anchor, str) or not action_anchor.strip() or action_anchor not in case["question"]:
        problems.append("ACTION_QUESTION_ANCHOR_NOT_EXACT")
    constraints = audit.get("must_not_claim_reviews", [])
    if sorted(p.get("constraint_index", -1) for p in constraints) != list(range(len(case["answer_rubric"]["must_not_claim"]))):
        problems.append("ORIGINAL_PROHIBITION_COVERAGE_INVALID")
    for constraint in constraints:
        problems.extend(validate_support(constraint.get("source_support"), case, evidence))
        index = constraint.get("constraint_index", -1)
        if isinstance(index, int) and 0 <= index < len(case["answer_rubric"]["must_not_claim"]):
            text = case["answer_rubric"]["must_not_claim"][index]
            if constraint.get("original_constraint") != text or constraint.get("original_constraint_sha256") != text_sha(text):
                problems.append("ORIGINAL_PROHIBITION_CHANGED")
    reviews = audit.get("point_reviews", [])
    if sorted(p.get("point_index", -1) for p in reviews) != list(range(len(originals))):
        problems.append("ORIGINAL_POINT_COVERAGE_INVALID")
    for point in reviews:
        index = point.get("point_index", -1)
        errs = []
        if not isinstance(index, int) or not 0 <= index < len(originals):
            problems.append("POINT_INDEX_INVALID")
            continue
        if (point.get("original_point") != originals[index]
                or point.get("original_point_sha256") != text_sha(originals[index])):
            errs.append("ORIGINAL_POINT_CHANGED")
        errs.extend(validate_support(point.get("source_support"), case, evidence))
        anchor = point.get("question_quote")
        if not isinstance(anchor, str) or anchor not in case["question"]:
            errs.append("POINT_QUESTION_ANCHOR_NOT_EXACT")
        atoms = point.get("proposed_atoms", [])
        if [a.get("atom_index") for a in atoms] != list(range(len(atoms))):
            errs.append("ATOM_INDEX_COVERAGE_INVALID")
        if not atoms:
            errs.append("ORIGINAL_POINT_HAS_NO_REPLACEMENT_ATOMS")
        for atom in atoms:
            atom_errs = validate_atom(atom, case, evidence)
            enriched = dict(atom, original_point_index=index, code_errors=atom_errs,
                            human_approved=False)
            if atom_errs:
                review.append(enriched)
            elif atom["classification"] in REQUIRED:
                required.append(enriched)
            elif atom["classification"] == "OPTIONAL_BACKGROUND":
                optional.append(enriched)
            else:
                review.append(enriched)
            errs.extend(atom_errs)
        decision = point.get("condition_exception_decision")
        if decision == "UNVERIFIABLE":
            errs.append("CONDITION_OR_EXCEPTION_UNVERIFIABLE")
        if decision == "PRESERVE_REQUIRED" and not any(a.get("classification") in REQUIRED for a in atoms):
            errs.append("ESSENTIAL_CONDITION_NOT_PRESERVED")
        if point.get("classification") == "UNSUPPORTED_OR_AMBIGUOUS":
            errs.append("ORIGINAL_POINT_SOURCE_SCOPE_UNRESOLVED")
        point_checks.append(dict(point_index=index, original_point=originals[index],
                                 proposed_classification=point.get("classification"),
                                 condition_exception_decision=decision,
                                 scope_overreach_candidate=point.get("scope_overreach") is True,
                                 errors=sorted(set(errs))))
        problems.extend(errs)
    for issue in audit.get("case_issues", []):
        issue_errors = validate_support(issue.get("source_support"), case, evidence)
        if issue_errors:
            problems.append("ISSUE_SUPPORT_INVALID")
        if issue.get("code") in {"ESSENTIAL_CONDITION_MISSING", "QUESTION_AMBIGUOUS", "UNVERIFIABLE_FROM_GOLD"}:
            problems.append(issue["code"])
    if proposal.get("status") != "AUTO_REVIEWED_DRAFT":
        problems.append("PRIOR_SEMANTIC_REVIEW_HELD")
    if audit.get("question_clarity", {}).get("status") != "CLEAR":
        problems.append("QUESTION_CLARITY_UNRESOLVED")
    if audit.get("reference_answer_assessment", {}).get("status") != "SOURCE_SUPPORTED":
        problems.append("REFERENCE_ANSWER_SUPPORT_UNRESOLVED")
    problems.extend(validate_support(audit.get("reference_answer_assessment", {}).get("source_support"), case, evidence))
    if not required:
        problems.append("NO_SOURCE_ANCHORED_REQUIRED_ATOMS")
    # The actual original requirements/action/prohibitions stay in answer_rubric.
    return dict(status="SOURCE_ANCHORED_DRAFT" if not problems else "HOLD",
                hold_reasons=sorted(set(problems)), required_atoms=required,
                optional_background=optional, review_atoms=review, point_checks=point_checks,
                suggested_expected_action=proposal.get("suggested_expected_action"),
                suggested_action_is_advisory_only=True,
                original_requirements_retained=True, automatic_adoption_approved=False,
                prior_model=proposal.get("provenance", {}).get("model"),
                prior_response_id=proposal.get("provenance", {}).get("response_id"),
                human_approved=False)


def validate_evidence(source, source_spans, normalized_cache, workspace):
    """Check frozen gold's own coordinates, not a different PDF extraction's."""
    errors, methods = [], []
    quote = source["quote"]
    if text_sha(quote) != source["quote_sha256"]:
        errors.append("GOLD_QUOTE_HASH_MISMATCH")
    if source.get("source_file_version_key") != f"{source['unit_id']}:{source['source_file_sha256']}":
        errors.append("SOURCE_VERSION_IDENTITY_MISMATCH")
    candidates = [s for s in source_spans.get(source["unit_id"], [])
                  if s.get("source_file_sha256") == source["source_file_sha256"]
                  and s.get("chunk_id") == source["chunk_id"]]
    if any(quote.strip() in s["text"] and text_sha(s["text"]) == s.get("text_sha256") for s in candidates):
        methods.append("FROZEN_SOURCE_SPAN_EXACT_NONWHITESPACE_BOUNDARY")
    uid = source["unit_id"]
    if uid not in normalized_cache:
        path = workspace / "outputs/kepco_parsed_normalized_20261025/normalized_text" / f"{uid}.txt"
        normalized_cache[uid] = path.read_text(encoding="utf-8") if path.is_file() else None
    normalized = normalized_cache[uid]
    if normalized is not None and text_sha(normalized) == source.get("normalized_document_sha256"):
        intervals, valid = [], True
        for seg in source.get("source_normalized_segments", []):
            qa, qb = seg["quote_text_range"]
            na, nb = seg["normalized_text_range"]
            if quote[qa:qb] != normalized[na:nb]:
                valid = False
            intervals.append([qa, qb])
        if valid and intervals and coverage(quote, intervals):
            methods.append("NORMALIZED_SOURCE_COORDINATES_EXACT")
    if not methods:
        errors.append("FROZEN_SOURCE_TRACE_REQUIRES_REVIEW")
    return dict(evidence_id=source["evidence_id"], quote_hash_verified="GOLD_QUOTE_HASH_MISMATCH" not in errors,
                trace_methods=methods, errors=errors, source_file_sha256=source["source_file_sha256"],
                effective_status=source.get("effective_status", "UNVERIFIED"), human_approved=False)


def map_runtime(source, prior_map, runtime):
    """Use immutable identity plus exact ranges; never approve a source via gold."""
    quote, matches, invalid = source["quote"], [], []
    for match in (prior_map or {}).get("matches", []):
        unit = runtime.get(match["id"])
        if unit is None:
            continue
        if (unit.get("source_file_sha256") != source["source_file_sha256"]
                or unit.get("file_version_key") != source["source_file_version_key"]
                or text_sha(unit["text"]) != unit.get("text_sha256")):
            invalid.append(match["id"])
            continue
        a, b = match["unit_text_range"]
        qa, qb = match["quote_range"]
        candidate, target = unit["text"][a:b], quote[qa:qb]
        exact = candidate == target
        whitespace = "".join(candidate.split()) == "".join(target.split())
        if not (exact or match.get("whitespace_only_alignment") is True and whitespace):
            invalid.append(match["id"])
            continue
        final_allowed = unit.get("unified_answer_allowed", unit.get("answer_eligible"))
        if final_allowed is not True or unit.get("searchable") is not True:
            continue
        matches.append(dict(source_id=unit["id"], quote_range=[qa, qb], unit_text_range=[a, b],
                            exact_match=exact, whitespace_only_alignment=not exact,
                            source_file_sha256=unit["source_file_sha256"], text_sha256=unit["text_sha256"]))
    alternatives = (prior_map or {}).get("duplicate_occurrences_are_alternatives") is True
    complete = any(m["quote_range"] == [0, len(quote)] for m in matches) if alternatives else coverage(quote, [m["quote_range"] for m in matches])
    return dict(evidence_id=source["evidence_id"], current_runtime_evidence_complete=bool(matches and complete),
                matches=matches, changed_or_invalid_source_ids=sorted(set(invalid)),
                legacy_layout_mapping_unresolved=(prior_map or {}).get("source_present") is not True,
                gold_used_to_approve_source=False)


def condition_register(case, evidence, rubric):
    result = []
    supports = defaultdict(list)
    for atom in rubric["required_atoms"]:
        for support in atom["source_support"]:
            supports[support["evidence_id"]].append(support["quote_range"])
    for eid in case["gold_evidence_ids"]:
        source = evidence[eid]
        for match in re.finditer(r"[^\n]+", source["quote"]):
            if CONDITIONS.search(match.group()):
                touched = any(a < match.end() and b > match.start() for a, b in supports[eid])
                result.append(dict(evidence_id=eid, quote=match.group(), quote_range=[match.start(), match.end()],
                                   source_quote_sha256=source["quote_sha256"],
                                   required_atom_support_overlaps=touched,
                                   status="SOURCE_CONDITION_CANDIDATE_NOT_AUTOMATIC_REQUIREMENT"))
    return result


def condition_repairs(case, proposal, evidence):
    """Make a concrete, cited addition draft for every previously found gap.

    A proposed omission is not silently marked resolved. It remains a review
    item, with the exact question/source anchor available for adjudication.
    """
    repairs = []
    for issue in (proposal or {}).get("audit", {}).get("case_issues", []):
        if issue.get("code") != "ESSENTIAL_CONDITION_MISSING":
            continue
        errors = validate_support(issue.get("source_support"), case, evidence)
        anchor = issue.get("question_quote")
        if not isinstance(anchor, str) or not anchor.strip() or anchor not in case["question"]:
            errors.append("MISSING_CONDITION_QUESTION_ANCHOR_UNCONFIRMED")
        supports = issue.get("source_support") or []
        if not supports:
            errors.append("MISSING_CONDITION_HAS_NO_SOURCE_SUPPORT")
        repairs.append(dict(classification="ESSENTIAL_CONDITION_CANDIDATE",
            text=" ".join(s.get("quote", "") for s in supports),
            question_quote=anchor, source_support=supports,
            rationale=issue.get("rationale", ""), original_point_indexes=issue.get("point_indexes", []),
            code_anchor_checks_passed=not errors, code_errors=sorted(set(errors)),
            status="SOURCE_ANCHORED_ADDITION_DRAFT" if not errors else "HOLD",
            original_baseline_requirement_removed=False, independently_human_approved=False))
    return repairs


def duplicate_report(cases):
    exact_q, exact_a, normalized_q = defaultdict(list), defaultdict(list), defaultdict(list)
    grams, inverted, intersections = {}, defaultdict(list), Counter()
    for case in cases:
        cid = case["case_id"]
        exact_q[case["question"]].append(cid)
        exact_a[case["reference_answer"]].append(cid)
        key = re.sub(r"[\W_]+", "", case["question"]).lower()
        normalized_q[key].append(cid)
        tokens = {key[i:i+3] for i in range(max(0, len(key)-2))}
        grams[cid] = tokens
        for token in tokens:
            for other in inverted[token]:
                intersections[(other, cid)] += 1
            inverted[token].append(cid)
    near = []
    for (a, b), n in intersections.items():
        union = len(grams[a]) + len(grams[b]) - n
        if union and n / union >= .82:
            near.append(dict(case_ids=[a, b], trigram_jaccard=round(n / union, 6),
                             status="REVIEW_CANDIDATE_NOT_AUTOMATIC_DUPLICATE"))
    groups = lambda values: [v for v in values.values() if len(v) > 1]
    return dict(exact_question_groups=groups(exact_q), exact_reference_answer_groups=groups(exact_a),
                normalized_question_groups=groups(normalized_q), near_question_candidates=near,
                semantic_duplicate_absence_guaranteed=False, human_approved=False)


def build(workspace: Path, out: Path, runtime_path: Path):
    gold_dir = workspace / "outputs/kepco_hr_gold_960_20261102/data"
    source_paths = {"golden": gold_dir / "golden_set.jsonl", "evidence": gold_dir / "gold_evidence.jsonl",
                    "audit": workspace / "outputs/kepco_hr_rubric_audit_20261102/final_snapshot/data/audit_reviews.jsonl",
                    "prior_mapping": workspace / "outputs/kepco_hr_full_eval_960_20261102/data/evidence_map.jsonl",
                    "runtime_sources": runtime_path}
    for name in ("approved_sources", "additional_draft_sources", "layout_sources"):
        source_paths[name] = gold_dir / f"{name}.jsonl"
    for name, relative in (("frozen_llm_score_summary", "outputs/kepco_hr_llm_eval_960_20261102/summary.json"),
                           ("frozen_full_hr_score_summary", "outputs/kepco_hr_full_eval_960_20261102/evaluation/report_summary.json")):
        if (workspace / relative).is_file():
            source_paths[name] = workspace / relative
    package_manifest = runtime_path.parent / "manifest.json"
    package_allowed = runtime_path.parent / "allowed-sources.jsonl"
    if package_manifest.is_file() and package_allowed.is_file():
        source_paths["runtime_manifest"] = package_manifest
        source_paths["runtime_allowed_ids"] = package_allowed
    safe_root = (workspace / "outputs/klink_hr_unified_20261110").resolve()
    if not out.resolve().is_relative_to(safe_root) or out.resolve() == safe_root:
        raise ValueError("Output must be inside the isolated unified output directory")
    out.mkdir(parents=True, exist_ok=True)
    if (out / "summary.json").exists():
        raise ValueError("Golden output already exists; use a new version subdirectory")
    # Every normalized text file actually read is in the preservation inventory.
    for uid in {e["unit_id"] for e in rows(source_paths["evidence"])}:
        path = workspace / "outputs/kepco_parsed_normalized_20261025/normalized_text" / f"{uid}.txt"
        if path.is_file():
            source_paths[f"normalized_{uid}"] = path
    before = {name: file_sha(path) for name, path in source_paths.items()}
    cases = list(rows(source_paths["golden"]))
    evidence = {e["evidence_id"]: e for e in rows(source_paths["evidence"])}
    proposals = {p["case_id"]: p for p in rows(source_paths["audit"])}
    prior = {m["evidence_id"]: m for m in rows(source_paths["prior_mapping"])}
    runtime_rows = list(rows(runtime_path))
    runtime = {r["id"]: r for r in runtime_rows}
    if len(runtime) != len(runtime_rows) or any(text_sha(r["text"]) != r["text_sha256"] for r in runtime.values()):
        raise ValueError("Runtime source IDs or text hashes are invalid")
    allowed_ids = None
    if "runtime_manifest" in source_paths:
        manifest = json.loads(package_manifest.read_text(encoding="utf-8-sig"))
        expected = manifest.get("package_files", {})
        if (expected.get(runtime_path.name) != before["runtime_sources"]
                or expected.get(package_allowed.name) != before["runtime_allowed_ids"]
                or manifest.get("human_approved") is not False
                or manifest.get("supabase_ingestion") != "HOLD"):
            raise ValueError("Unified source package identity or HOLD boundary is invalid")
        allowed_rows = list(rows(package_allowed))
        allowed_ids = {r["id"] for r in allowed_rows if r.get("unified_answer_allowed") is True}
        if len(allowed_ids) != len(allowed_rows) or not allowed_ids.issubset(runtime):
            raise ValueError("Unified source allowlist is incomplete or invalid")
        for allowed in allowed_rows:
            actual = runtime[allowed["id"]]
            if any(allowed.get(key) != actual.get(key) for key in ("text_sha256", "source_file_sha256", "file_version_key")):
                raise ValueError("Unified allowlist and actual source identity differ")
        # This flag comes exclusively from the separately verified source package,
        # never from a question, rubric, designated gold ID or evaluation score.
        runtime = {sid: dict(row, unified_answer_allowed=sid in allowed_ids) for sid, row in runtime.items()}
    if len(cases) != 960 or len({c["case_id"] for c in cases}) != 960:
        raise ValueError("The frozen 960 case set is required")
    task_counts = Counter(c["task_code"] for c in cases)
    if task_counts != Counter({task: 120 for task in TASKS}):
        raise ValueError("The original eight HR tasks must remain unchanged")
    source_spans = defaultdict(list)
    for name in ("approved_sources", "additional_draft_sources", "layout_sources"):
        for span in rows(source_paths[name]):
            source_spans[span["unit_id"]].append(span)
    cache = {}
    echecks = {eid: validate_evidence(e, source_spans, cache, workspace) for eid, e in evidence.items()}
    emaps = {eid: map_runtime(e, prior.get(eid), runtime) for eid, e in evidence.items()}
    duplicates = duplicate_report(cases)
    duplicate_ids = {cid for group in duplicates["normalized_question_groups"] for cid in group}
    enriched, changes, holds, repair_ledger = [], [], [], []
    for case in cases:
        original = json.loads(canonical(case))
        errors = []
        ids = case["gold_evidence_ids"]
        if set(ids) != {e["evidence_id"] for e in case["evidence"]} or any(eid not in evidence for eid in ids):
            raise ValueError(f"Case evidence IDs differ: {case['case_id']}")
        for item in case["evidence"]:
            if canonical(item) != canonical(evidence[item["evidence_id"]]):
                raise ValueError(f"Embedded evidence changed: {case['case_id']}")
        if any(echecks[eid]["errors"] for eid in ids):
            errors.append("GOLD_SOURCE_TRACE_REQUIRES_REVIEW")
        if any(not emaps[eid]["current_runtime_evidence_complete"] for eid in ids):
            errors.append("CURRENT_RUNTIME_EVIDENCE_INCOMPLETE")
        if case["case_id"] in duplicate_ids:
            errors.append("NORMALIZED_QUESTION_DUPLICATE_REVIEW")
        rubric = build_rubric(case, proposals.get(case["case_id"]), evidence)
        errors.extend(rubric["hold_reasons"])
        condition_candidates = condition_register(case, evidence, rubric)
        repairs = condition_repairs(case, proposals.get(case["case_id"]), evidence)
        rubric["additional_essential_condition_candidates"] = repairs
        for repair in repairs:
            repair["all_support_available_in_current_runtime"] = bool(repair["source_support"]) and all(
                s["evidence_id"] in emaps and emaps[s["evidence_id"]]["current_runtime_evidence_complete"]
                for s in repair["source_support"])
            repair_ledger.append(dict(case_id=case["case_id"], **repair))
        original["schema_version"] = "klink-hr-golden-v2-draft-20261110"
        original["v2"] = dict(dataset_status="SOURCE_ANCHORED_REVIEW_DRAFT_NOT_HUMAN_APPROVAL",
            baseline_case_sha256=text_sha(canonical(case)), baseline_schema_version=case.get("schema_version"),
            original_question_reference_rubric_action_preserved=True,
            rubric_candidate=rubric, condition_exception_register=condition_candidates,
            source_backed_reference_answer_candidate=" ".join(
                [a["text"].rstrip(".。") + "." for a in rubric["required_atoms"]]
                + [r["text"] for r in repairs if r["code_anchor_checks_passed"]]),
            reference_answer_candidate_status="DRAFT_REQUIRES_SEMANTIC_AND_HUMAN_REVIEW",
            evidence_mapping=[emaps[eid] for eid in ids],
            current_runtime_evidence_complete=all(emaps[eid]["current_runtime_evidence_complete"] for eid in ids),
            code_checked_draft_ready=not errors, hold_reasons=sorted(set(errors)),
            independent_human_approval=False, new_model_calls=0, evaluation_only=True,
            automatic_score_replacement_approved=False, runtime_retrieval_may_read_gold=False)
        enriched.append(original)
        changes.append(dict(case_id=case["case_id"], question_changed=False, baseline_rubric_changed=False,
            original_required_points=len(case["answer_rubric"]["required_points"]),
            source_anchored_required_atoms=len(rubric["required_atoms"]),
            optional_background_candidates=len(rubric["optional_background"]),
            unresolved_atoms=len(rubric["review_atoms"]), condition_candidates=len(condition_candidates),
            missing_condition_addition_drafts=len(repairs),
            prior_change_candidate=proposals.get(case["case_id"], {}).get("audit", {}).get("overall_recommendation") != "KEEP_ORIGINAL",
            status="CODE_CHECKED_DRAFT" if not errors else "HOLD", hold_reasons=sorted(set(errors))))
        if errors:
            holds.append(dict(case_id=case["case_id"], question=case["question"], reasons=sorted(set(errors)),
                              original_points_retained=True, human_approval_required=True))
    after = {name: file_sha(path) for name, path in source_paths.items()}
    if before != after:
        raise ValueError("Read-only input changed during the golden audit")
    summary = dict(state="COMPLETED_SOURCE_AND_RUBRIC_DRAFT_AUDIT_WITH_DOCUMENTED_HOLDS",
        generated_at=datetime.now(timezone(timedelta(hours=9))).isoformat(), questions=960,
        original_required_points=sum(len(c["answer_rubric"]["required_points"]) for c in cases),
        source_evidence=len(evidence), evidence_trace_checked=sum(not e["errors"] for e in echecks.values()),
        runtime_source_units=len(runtime), runtime_allowed_source_units=len(allowed_ids) if allowed_ids is not None else sum(r.get("answer_eligible") is True for r in runtime.values()),
        current_runtime_complete_evidence=sum(m["current_runtime_evidence_complete"] for m in emaps.values()),
        current_runtime_complete_cases=sum(c["v2"]["current_runtime_evidence_complete"] for c in enriched),
        code_checked_draft_ready_cases=sum(c["v2"]["code_checked_draft_ready"] for c in enriched),
        held_cases=len(holds), hold_reason_counts=dict(Counter(reason for h in holds for reason in h["reasons"])),
        source_anchored_required_atoms=sum(len(c["v2"]["rubric_candidate"]["required_atoms"]) for c in enriched),
        optional_background_candidates=sum(len(c["v2"]["rubric_candidate"]["optional_background"]) for c in enriched),
        condition_exception_candidates=sum(len(c["v2"]["condition_exception_register"]) for c in enriched),
        missing_condition_addition_drafts=len(repair_ledger),
        source_anchored_condition_addition_drafts=sum(r["code_anchor_checks_passed"] for r in repair_ledger),
        missing_condition_cases=len({r["case_id"] for r in repair_ledger}),
        source_anchored_condition_addition_cases=len({r["case_id"] for r in repair_ledger if r["code_anchor_checks_passed"]}),
        semantic_condition_gaps_automatically_marked_resolved=0,
        task_counts=dict(sorted(task_counts.items())), original_questions_reference_answers_rubrics_actions_unchanged=True,
        originals_and_previous_results_preserved=before == after, input_hashes=before,
        preservation_scope="Listed input files and frozen score summaries; full corpus preservation is recorded by the separate data package",
        inventoried_input_files=len(before),
        input_paths={name: str(path) for name, path in source_paths.items()},
        independent_human_approval=False, ktcs_applicable=False, policy_currentness="UNVERIFIED",
        new_model_calls=0, new_embeddings=0, old_scores_recalculated=False, runtime_reads_gold=False,
        source_scope_changed_by_gold=False, supabase_ingestion="HOLD", external_database_writes=0,
        builder_code_sha256=file_sha(Path(__file__)),
        limitations=["String/range/hash validation does not certify semantic necessity or correctness.",
            "Candidate rubric atoms reuse the historical configured GPT review; this is not a new independent review.",
            "Original mandatory requirements remain in answer_rubric; optional candidates do not relax the baseline.",
            "A condition register preserves relevant source paragraphs without making every clause mandatory.",
            "Current runtime source completeness is an evidence-availability measure, not a retrieval or answer accuracy score."])
    for name, records in (("golden_set_v2_draft.jsonl", enriched), ("change-ledger.jsonl", changes),
                          ("hold-cases.jsonl", holds), ("evidence-validation.jsonl", echecks.values()),
                          ("current-evidence-map.jsonl", emaps.values()),
                          ("condition-repair-drafts.jsonl", repair_ledger)):
        write_rows(out / name, records)
    (out / "duplicate-review.json").write_text(json.dumps(duplicates, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    render_report(out, summary, enriched)
    manifest = {p.name: file_sha(p) for p in out.iterdir() if p.is_file() and p.name != "artifact-manifest.json"}
    (out / "artifact-manifest.json").write_text(json.dumps(dict(files=manifest, evaluation_only=True,
        independent_human_approval=False, runtime_reads_gold=False), ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def render_report(out, summary, cases):
    escape = html.escape
    items = []
    for case in cases:
        v2 = case["v2"]
        rubric = v2["rubric_candidate"]
        points = "".join(f"<li>{escape(p)}</li>" for p in case["answer_rubric"]["required_points"])
        atoms = "".join(f"<li>{escape(a['text'])}<small>{escape(a['classification'])} · "
                        f"{escape('; '.join(s['quote'] for s in a['source_support']))}</small></li>" for a in rubric["required_atoms"])
        optional = "".join(f"<li>{escape(a['text'])}</li>" for a in rubric["optional_background"])
        repairs = "".join(f"<li>{escape(a['text'])}<small>{escape(a['rationale'])} · {escape(a['status'])}</small></li>"
                          for a in rubric["additional_essential_condition_candidates"])
        sources = "".join(f"<details><summary>{escape(e['document_title'])} · {escape(e['citation_label'])}</summary>"
                          f"<pre>{escape(e['quote'])}</pre></details>" for e in case["evidence"])
        state = "코드 대조 통과 초안" if v2["code_checked_draft_ready"] else "추가 검토"
        items.append(f"<details class='case' data-search='{escape(case['case_id']+' '+case['question'], quote=True)}'>"
            f"<summary><b>{escape(case['case_id'])}</b> · {state}<br>{escape(case['question'])}</summary>"
            f"<div class='columns'><section><h3>보존한 기존 필수 기준</h3><ul>{points}</ul></section>"
            f"<section><h3>원문·질문 위치를 확인한 필수 항목 초안</h3><ul>{atoms}</ul></section></div>"
            f"<h3>선택 배경 후보 — 기존 기준을 자동 삭제하지 않음</h3><ul>{optional}</ul>"
            f"<h3>누락 필수조건 추가 초안 — 검토 후 반영</h3><ul>{repairs}</ul>"
            f"<p>보류: {escape(', '.join(v2['hold_reasons']) or '코드 검사상 없음; 의미·사람 승인 미완료')}</p>{sources}</details>")
    document = f"""<!doctype html><html lang='ko'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>인사 골든셋 v2 검토·비교</title><style>body{{font:16px/1.65 system-ui,sans-serif;max-width:1180px;margin:32px auto;padding:0 20px;background:#f5f7fb;color:#172438}}h1{{font-size:28px}}.notice{{padding:18px;background:#fff2ce;border-radius:12px}}input{{box-sizing:border-box;width:100%;padding:14px;margin:20px 0;font:inherit}}.case{{padding:16px;background:white;margin:10px 0;border:1px solid #d8e0ec;border-radius:12px}}summary{{cursor:pointer}}.columns{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}small{{display:block;color:#53667c}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#f3f6fa;padding:14px}}li{{margin:8px 0}}@media(max-width:700px){{.columns{{grid-template-columns:1fr}}}}</style>
<h1>인사 골든셋 960문항 · v2 보완 초안</h1><p class='notice'>한전 공개 참고자료. 기존 질문·정답·필수 기준·점수는 보존했습니다. 기존 GPT 제안을 원문·질문·위치·해시에 다시 대조한 검토 초안이며, 독립적인 사람 승인이나 KTCS 적용 승인이 아닙니다.</p>
<p>960문항 · 원문 근거 연결 확인 {summary['evidence_trace_checked']}/{summary['source_evidence']} · 현재 답변 자료에 지정 근거가 모두 있는 문항 {summary['current_runtime_complete_cases']} · 코드 대조 통과 초안 {summary['code_checked_draft_ready_cases']} · 보류 {summary['held_cases']}</p>
<input id='search' aria-label='문항 검색' placeholder='문항 번호 또는 질문 검색'><main>{''.join(items)}</main>
<script>document.getElementById('search').addEventListener('input',function(){{const q=this.value.toLowerCase();document.querySelectorAll('.case').forEach(e=>e.hidden=!e.dataset.search.toLowerCase().includes(q));}});</script></html>"""
    (out / "comparison.html").write_text(document, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Read-only original audit and isolated evaluation-only golden v2 draft")
    parser.add_argument("--workspace", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--out", type=Path)
    parser.add_argument("--runtime-sources", type=Path)
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    runtime_path = args.runtime_sources or workspace / "outputs/klink_hr_unified_20261110/data/runtime-source-units.jsonl"
    out = args.out or workspace / "outputs/klink_hr_unified_20261110/golden"
    result = build(workspace, out, runtime_path)
    print(json.dumps({k: result[k] for k in ("state", "questions", "current_runtime_complete_cases", "code_checked_draft_ready_cases", "held_cases", "new_model_calls")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
