"""Build a standalone, offline HTML snapshot from NEW local HR experiment files.

No server, provider, network client, credentials or prior-output writer is used.
Regenerate while jobs run; missing results remain pending rather than complete.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT.parent / "outputs/klink_hr_ollama_20261111"
READ_ERRORS = []


def read(path: Path, default=None):
    if not path.is_file():
        return {} if default is None else default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        READ_ERRORS.append(dict(file=str(path), error=type(error).__name__))
        return {} if default is None else default


def rows(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    except (OSError, ValueError) as error:
        READ_ERRORS.append(dict(file=str(path), error=type(error).__name__))
        return []


def choose(value: dict, *keys):
    for key in keys:
        current = value
        for part in key.split("."):
            current = current.get(part) if isinstance(current, dict) else None
        if current is not None:
            return current
    return None


def fmt(value) -> str:
    if value is None:
        return "미확인"
    if isinstance(value, bool):
        return "예" if value else "아니요"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def esc(value) -> str:
    return html.escape(fmt(value), quote=True)


def counts_text(value):
    return ' · '.join(f'{name}: {count}' for name,count in sorted(value.items())) if isinstance(value,dict) else None


def table(metrics: list[tuple[str, object]]) -> str:
    return '<dl class="metrics">' + "".join(f"<div><dt>{html.escape(label)}</dt><dd>{esc(value)}</dd></div>" for label, value in metrics) + "</dl>"


def optional_rows(path: Path):
    """Distinguish an absent/unreadable input from a verified empty list."""
    if not path.is_file():
        return None
    errors_before = len(READ_ERRORS)
    value = rows(path)
    return value if len(READ_ERRORS) == errors_before else None


def usage_ledger(root: Path) -> dict:
    """Read receipt metadata only; never treat an unclosed attempt as zero usage.

    Receipt IDs identify attempts. Request hashes can repeat across retries.
    The sole allowed different-content copy is an authenticated host-restart
    observation beside its original byte backup. Other conflicts stay unresolved.
    """
    root = root.resolve()
    issues, groups, historical = [], {}, []
    lifecycle_fields = {"status", "token_usage_known", "token_usage_unknown", "completion_unknown",
                        "recovery_observation", "recovery_original_receipt_sha256", "original_status"}

    def load(path):
        try:
            if not path.resolve().is_relative_to(root):
                raise ValueError("PATH_OUTSIDE_NEW_EXPERIMENT")
            raw = path.read_bytes()
            row = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(row, dict):
                raise ValueError("OBJECT_RECORD_REQUIRED")
            return row, hashlib.sha256(raw).hexdigest()
        except (OSError, ValueError) as error:
            READ_ERRORS.append(dict(file=str(path), error=type(error).__name__))
            issues.append(dict(path=path.relative_to(root).as_posix(), code="USAGE_INPUT_UNREADABLE"))
            return None, None

    patterns = ("data/receipts/*.json", "golden/receipts/*.json", "evaluation/**/receipts/*.json",
                "pilot-*/receipts/*.json", "runtime/receipts/*.json", "runtime/cache-off-probe-receipts/*.json",
                "smoke/receipts/*.json", "verification/host-restart-recovery-*/request-started-original.json")
    paths = sorted({path for pattern in patterns for path in root.glob(pattern)})
    for path in paths:
        row, digest = load(path)
        if row is None:
            continue
        identity = row.get("id")
        if not isinstance(identity, str) or not identity:
            issues.append(dict(path=path.relative_to(root).as_posix(), code="RECEIPT_ID_MISSING"))
            continue
        # Do not retain prompts, response_text, or arbitrary provider fields.
        item = {key: row.get(key) for key in ("id", "phase", "status", "request_attempted", "prompt_eval_count",
                "eval_count", "request_sha256", "model_digest", "original_status", "recovery_observation",
                "recovery_original_receipt_sha256")}
        stable = {key: value for key, value in row.items() if key not in lifecycle_fields}
        item.update(path=path.relative_to(root).as_posix(), sha256=digest,
                    stable_sha256=hashlib.sha256(json.dumps(stable, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                    attempt_flag_missing="request_attempted" not in row,
                    backup=path.name == "request-started-original.json" and path.parent.parent == root / "verification")
        groups.setdefault(identity, []).append(item)

    canonical, conflicts = [], []
    identical_copies = lifecycle_backups = 0
    for identity, observations in sorted(groups.items()):
        by_hash = {}
        for item in observations:
            by_hash.setdefault(item["sha256"], []).append(item)
        identical_copies += sum(len(copies) - 1 for copies in by_hash.values())
        distinct = [copies[0] for copies in by_hash.values()]
        selected = distinct[0]
        if len(distinct) > 1:
            backups = [item for item in distinct if item["backup"]]
            terminal = [item for item in distinct if not item["backup"]]
            allowed = len(backups) == len(terminal) == 1
            if allowed:
                backup, final = backups[0], terminal[0]
                observation_path = root / backup["path"]
                observation_path = observation_path.with_name("observation.json")
                evidence, _ = load(observation_path)
                allowed = bool(evidence and backup["status"] == "request_started"
                    and final["status"] == "interrupted_host_restart" and final["original_status"] == "request_started"
                    and backup["stable_sha256"] == final["stable_sha256"]
                    and final["recovery_original_receipt_sha256"] == backup["sha256"]
                    and evidence.get("interrupted_receipt_id") == identity
                    and evidence.get("original_receipt_sha256") == backup["sha256"]
                    and Path(final.get("recovery_observation") or "").resolve() == observation_path.resolve())
            if allowed:
                selected = final
                lifecycle_backups += 1
            else:
                conflicts.append(dict(id=identity, observations=[dict(path=item["path"], sha256=item["sha256"],
                    status=item["status"]) for item in observations]))
                selected = dict(selected, status="conflict", prompt_eval_count=None, eval_count=None,
                                request_attempted=None)
        elif selected["backup"]:
            issues.append(dict(path=selected["path"], code="RESTART_TERMINAL_RECEIPT_MISSING"))
            selected = dict(selected, status="historical_start_backup")
        canonical.append(selected)

    for path in sorted((root / "data/attempts").glob("*.json")):
        row, _ = load(path)
        if row and row.get("attempt_state") == "INTERRUPTED_RESPONSE_UNKNOWN":
            historical.append(dict(path=path.relative_to(root).as_posix(), phase="data_scope_review",
                id=row.get("id"), status=row["attempt_state"]))
    for path in sorted((root / "golden/local-reviews/interrupted-checkpoints").glob("*-attempt*.json")):
        row, _ = load(path)
        if row and row.get("status") == "planned":
            historical.append(dict(path=path.relative_to(root).as_posix(), phase="golden_source_review",
                id=row.get("case_id"), status="planned"))

    def known(value):
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    def unknown(item):
        return item["request_attempted"] is not False and not (known(item["prompt_eval_count"]) and known(item["eval_count"]))

    phases = []
    for phase in sorted({str(item.get("phase") or "UNSPECIFIED") for item in canonical + historical}):
        selected = [item for item in canonical if str(item.get("phase") or "UNSPECIFIED") == phase]
        prior = [item for item in historical if item["phase"] == phase]
        phases.append(dict(phase=phase, receipt_ids=len(selected),
            known_input_tokens=sum(item["prompt_eval_count"] for item in selected if known(item["prompt_eval_count"])),
            known_output_tokens=sum(item["eval_count"] for item in selected if known(item["eval_count"])),
            unknown_token_receipts=sum(unknown(item) for item in selected), historical_attempts_without_receipt=len(prior)))
    unknown_receipts = [dict(id=item["id"], phase=item["phase"], status=item["status"], path=item["path"])
                        for item in canonical if unknown(item)]
    active = [dict(id=item["id"], path=item["path"]) for item in canonical if item["status"] == "request_started"]
    interrupted = [dict(id=item["id"], path=item["path"]) for item in canonical if item["status"] == "interrupted_host_restart"]
    return dict(snapshot_at=datetime.now(timezone.utc).isoformat(), receipt_files_observed=len(paths),
        unique_receipt_ids=len(groups), identical_archived_copy_count=identical_copies,
        lifecycle_backup_observation_count=lifecycle_backups, receipt_conflicts=conflicts,
        known_input_tokens=sum(item["known_input_tokens"] for item in phases),
        known_output_tokens=sum(item["known_output_tokens"] for item in phases),
        unknown_token_receipts=unknown_receipts, historical_attempts_without_receipt=historical,
        unknown_request_observations=len(unknown_receipts) + len(historical), active_started=active,
        terminal_interrupted=interrupted, receipts_missing_request_attempt_flag=sum(item["attempt_flag_missing"] for item in canonical),
        issues=issues, phases=phases, unknown_usage_assumed_zero=False,
        usage_totals_complete=bool(groups) and not (unknown_receipts or historical or conflicts or issues or active))


def usage_section(value: dict) -> str:
    ledger = value["usage_ledger"]
    totals = table([
        ("확인 가능한 입력 토큰 합계", ledger["known_input_tokens"]),
        ("확인 가능한 출력 토큰 합계", ledger["known_output_tokens"]),
        ("관측 receipt 파일 / 고유 ID", count_expression(ledger["receipt_files_observed"], ledger["unique_receipt_ids"])),
        ("동일한 사본 / 증거가 있는 재부팅 원본 백업", count_expression(ledger["identical_archived_copy_count"], ledger["lifecycle_backup_observation_count"])),
        ("사용량 미확인 receipt / receipt 없는 과거 중단 기록", count_expression(len(ledger["unknown_token_receipts"]), len(ledger["historical_attempts_without_receipt"]))),
        ("사용량 미확인 요청 관측 합계", ledger["unknown_request_observations"]),
        ("현재 시작 상태 / 종료된 재부팅 중단 기록", count_expression(len(ledger["active_started"]), len(ledger["terminal_interrupted"]))),
        ("내용 충돌 ID / 읽기·형식 문제", count_expression(len(ledger["receipt_conflicts"]), len(ledger["issues"]))),
        ("요청 시도 여부 필드가 없는 과거 receipt", ledger["receipts_missing_request_attempt_flag"]),
    ])
    labels = {"answer": "답변 · 본 실행과 pilot 포함", "answer_judgment": "답변 채점 · pilot 포함",
              "data_scope_review": "데이터 검토", "golden_source_review": "골든셋 검토",
              "cache_off_transition_probe": "캐시 전환 확인", "raw_tokenizer_probe": "토큰 집계 확인"}
    phase_rows = ''.join('<tr>' + ''.join('<td>' + esc(item) + '</td>' for item in (
        labels.get(row["phase"], row["phase"]), row["receipt_ids"], row["known_input_tokens"], row["known_output_tokens"],
        row["unknown_token_receipts"], row["historical_attempts_without_receipt"])) + '</tr>' for row in ledger["phases"])

    def records(items):
        return '<ul>' + ''.join('<li>' + esc(item.get("id")) + ' · ' + esc(item.get("status"))
            + ' · <a href="../' + quote(item["path"], safe="/") + '">' + esc(item["path"]) + '</a></li>' for item in items) + '</ul>' if items else '<p class="sub">해당 기록 없음</p>'

    conflict_rows = [dict(id=item["id"], **observation) for item in ledger["receipt_conflicts"] for observation in item["observations"]]
    return f'''<section id="usage"><h2>로컬 사용량과 미확인 요청 기록</h2>{totals}
<p class="sub">새 실험 폴더의 데이터·골든셋 검토, 본 실행, pilot, 확인 요청을 함께 집계했습니다. 같은 receipt ID의 사본은 한 번만 셉니다. 재시도는 요청 내용이 같아도 별도 ID로 보존합니다. 서로 다른 내용이 충돌하면 해당 ID의 토큰은 합계에서 제외합니다.</p>
<p class="sub">토큰 값이 남은 기록의 합계입니다. 미확인 사용량을 0으로 가정하지 않으며 전체 소비량을 확정하지 않습니다. receipt 없는 planned 기록은 실제 전송·생성 완료 여부가 불명확합니다. 미확인 요청 관측 합계는 확정 모델 호출 수가 아닙니다. 과거 transport 재시도 요약은 receipt와 겹칠 수 있어 다시 더하지 않습니다.</p>
<div style="overflow-x:auto"><table><thead><tr><th>단계</th><th>고유 receipt</th><th>확인 입력 토큰</th><th>확인 출력 토큰</th><th>사용량 미확인 receipt</th><th>receipt 없는 과거 중단</th></tr></thead><tbody>{phase_rows}</tbody></table></div>
<details><summary>사용량 미확인 receipt와 과거 중단 기록</summary>{records(ledger['unknown_token_receipts'])}{records(ledger['historical_attempts_without_receipt'])}</details>
<details><summary>현재 시작 상태와 종료된 재부팅 중단 기록</summary><h3>현재 시작 상태</h3>{records([dict(item, status='request_started') for item in ledger['active_started']])}<h3>종료된 재부팅 중단</h3>{records([dict(item, status='interrupted_host_restart') for item in ledger['terminal_interrupted']])}</details>
<details><summary>내용 충돌과 읽기·형식 문제</summary>{records(conflict_rows)}{records([dict(item, id=item['code'], status='확인 필요') for item in ledger['issues']])}</details>
<p class="sub">사용량 스냅샷(UTC): {esc(ledger['snapshot_at'])}. 보고서를 다시 생성할 때 다시 집계하며 외부 요청이나 자동 갱신은 하지 않습니다.</p></section>'''


def improvement_evidence(root: Path) -> dict:
    repairs = optional_rows(root / "data/literal-repairs.jsonl")
    repaired = [row for row in repairs if row.get("repaired_quote") is not None] if repairs is not None else None
    structure_holds = optional_rows(root / "data/baseline-structure-holds.jsonl")
    newly_active = optional_rows(root / "data/newly-active-sources.jsonl")
    # Never embed source bodies, model candidates, or arbitrary record fields.
    metadata = [{key: row.get(key) for key in ("id", "title", "section", "employee_scope", "human_approved", "ktcs_applicable")}
                for row in newly_active] if newly_active is not None else None
    return dict(
        gap_audit=read(root / "verification/frozen-golden-gap-audit-20261112.json"),
        repair_quotes=len(repaired) if repaired is not None else None,
        repair_sources=len({row["id"] for row in repaired}) if repaired is not None else None,
        title_only_baseline_holds=sum(row.get("hold_reason") == "BASELINE_SOURCE_HAS_NO_SUBSTANTIVE_BODY" for row in structure_holds)
                                  if structure_holds is not None else None,
        newly_active=metadata,
        newly_active_human_approved=sum(row.get("human_approved") is True for row in metadata)
                                   if metadata is not None and all(isinstance(row.get("human_approved"), bool) for row in metadata) else None,
    )


def count_expression(*values, separator=" / ") -> str:
    return separator.join(fmt(value) for value in values)


def improvements_section(value: dict) -> str:
    evidence = value.get("improvements", {})
    audit = evidence.get("gap_audit", {})
    data = value.get("data") or choose(value.get("data_manifest", {}), "counts") or {}
    prep = value.get("preparation", {})
    kept, added, active = (choose(data, name) for name in ("kept_baseline_sources", "new_active_sources", "active_sources"))
    inactive = choose(data, "remaining_inactive")
    structure = choose(prep, "code_blocked_sources")
    reviewed = choose(data, "final_effective_decision_counts.REVIEW_REQUIRED")
    partition_known = all(isinstance(number, int) and not isinstance(number, bool) for number in (inactive, structure, reviewed))
    partition_state = "집계 일치" if partition_known and inactive == structure + reviewed else "집계 불일치" if partition_known else "미확인"
    data_metrics = table([
        ("기존 유지 + 신규 연결 = 활성 원문", count_expression(kept, added, separator=" + ") + " = " + fmt(active)),
        ("제목만 남아 보류한 기존 원문", evidence.get("title_only_baseline_holds")),
        ("인용 좌표 복구가능 인용 / 해당 원문", count_expression(evidence.get("repair_quotes"), evidence.get("repair_sources"))),
        ("남은 비활성 = 구조 보류 + 로컬 검토 후 보류", fmt(inactive) + " = " + count_expression(structure, reviewed, separator=" + ")),
        ("비활성 분모 대조", partition_state),
        ("새 연결 원문 중 사람 승인", evidence.get("newly_active_human_approved")),
        ("원문 본문 수정", choose(data, "source_body_modified")),
        ("데이터의 사람 승인 / KTCS 적용 승인", count_expression(choose(data, "human_approved"), choose(data, "ktcs_applicable"))),
    ])
    draft = choose(audit, "draft_status") or {}
    gaps = choose(audit, "remaining_gaps") or {}
    supplements = choose(audit, "supplement_denominators") or {}
    gold_metrics = table([
        ("기존 유지 + 조건부 정리 → 준비 초안", count_expression(choose(draft, "prior_ready_preserved"), choose(draft, "prior_held_conditionally_resolved_to_draft_ready"), separator=" + ") + " → " + fmt(choose(draft, "final_draft_ready"))),
        ("남은 골든셋 보류 문항", choose(gaps, "total_unique_held_cases")),
        ("원 조건초안 개수 / 문항", count_expression(choose(supplements, "original_condition_draft_rows"), choose(supplements, "original_condition_draft_cases"))),
        ("현재 정규화 원문 좌표 완료 / 미해소", count_expression(choose(supplements, "current_normalized_coordinate_complete_rows"), choose(supplements, "current_normalized_coordinate_unresolved_rows"))),
        ("코드 앵커를 통과한 로컬 판정 / 원 조건초안", count_expression(choose(supplements, "accepted_code_anchored_local_decision_rows"), choose(supplements, "original_condition_draft_rows"))),
        ("ESSENTIAL 제안 개수 / 문항", count_expression(choose(supplements, "essential_draft_checks"), choose(supplements, "essential_draft_cases"))),
        ("그중 지정 근거 전체 가용 · 조건 개수 / 문항", count_expression(choose(supplements, "essential_checks_in_cases_with_all_original_gold_evidence_available"), choose(supplements, "essential_cases_with_all_original_gold_evidence_available"))),
        ("개발 감사의 사람 승인 / 독립 정확도 인증", count_expression(choose(audit, "human_approved"), choose(audit, "independent_answer_quality_certification"))),
    ])
    nonexclusive = table([(label, choose(gaps, "reason_counts_nonexclusive." + key)) for label, key in (
        ("지정 근거 전체 가용성 미충족", "CURRENT_RUNTIME_EVIDENCE_INCOMPLETE"),
        ("원래 필수기준 원문 지지 미해소", "LOCAL_ORIGINAL_POINT_SUPPORT_HOLD"),
        ("출력·인용구간 등 코드검사 보류", "LOCAL_MODEL_OR_SOURCE_CHECK_HOLD"),
        ("참조답변 지지 미해소", "LOCAL_REFERENCE_ANSWER_SUPPORT_HOLD"),
        ("질문 명료성 보류", "LOCAL_QUESTION_CLARITY_HOLD"),
        ("추가조건 의미 판정 불명", "LOCAL_CONDITION_REVIEW_HOLD"),
    )])
    exclusive = table([(label, choose(gaps, "exclusive_partition_of_same_300." + key)) for label, key in (
        ("원문 가용성만 보류", "source_availability_only"),
        ("원문 가용성과 다른 사유가 함께 있음", "source_availability_and_other_reasons"),
        ("원문 가용성 이외 사유만 있음", "other_reasons_without_source_availability"),
    )])
    sources = evidence.get("newly_active")
    if sources is None:
        source_html = '<p class="sub">새 연결 원문 메타데이터 미확인</p>'
    elif not sources:
        source_html = '<p class="sub">새로 연결한 원문 기록이 없습니다.</p>'
    else:
        source_html = '<ul>' + ''.join(
            '<li><strong>' + esc(source.get("title")) + '</strong><div class="source-meta">' + esc(source.get("id")) + '</div>'
            '<p>' + esc(source.get("section")) + '</p><p class="sub">대상 메타데이터: ' + esc(source.get("employee_scope"))
            + ' · 사람 승인: ' + esc(source.get("human_approved")) + ' · KTCS 적용 승인: ' + esc(source.get("ktcs_applicable")) + '</p></li>'
            for source in sources) + '</ul>'
    audit_notice = '동결된 개발 감사의 기록입니다. 준비 초안과 의미·사람 승인은 구분합니다.' if audit else '동결 골든셋 보류 감사 파일이 없어 세부 수치는 미확인입니다.'
    return f'''<section id="improvements"><h2>실제 보완된 내용과 남은 미비</h2>
<div class="columns"><div><h3>데이터 연결과 보류</h3>{data_metrics}<p class="sub">인용 좌표 복구가능 건수는 인용문과 원문 수를 구분한 진단이며, 해당 원문 전체의 해결·활성화 수가 아닙니다. 원문 본문 수정 여부와 활성화는 별도 기록입니다.</p></div>
<div><h3>골든셋 보완과 남은 미비</h3>{gold_metrics}<p class="sub">{html.escape(audit_notice)} ESSENTIAL은 평가용 보완 제안이며 원래 기준을 대체하지 않습니다. 가용 개수는 해당 문항의 원래 지정 근거 전체가 활성원문에서 충족되는 조건 수로, 정답 수나 사람 승인 수가 아닙니다. 정규화 좌표 미해소와 보존된 원문 인용 앵커는 별개입니다.</p></div></div>
<h3>골든셋 보류 사유 · 비배타적</h3><p class="sub">한 문항에 여러 사유가 겹칩니다. 아래 사유별 수치를 합산해 보류 문항 수로 사용하지 않습니다.</p>{nonexclusive}
<h3>같은 보류 문항의 배타적 구분</h3>{exclusive}
<h3>새로 연결한 원문의 역할·대상 표기</h3>{source_html}<p class="sub">조문명과 대상 메타데이터를 표시했습니다. 추가 근거의 적용 대상·조건은 해당 원문에 한정되며, 메타데이터만으로 임직원 전체에 확대하거나 세부 절차 전반의 검증 완료로 보지 않습니다.</p>
<div class="links"><a href="../data/newly-active-sources.jsonl">추가 원문의 실제 조문·대상 확인</a><a href="../verification/frozen-golden-gap-audit-20261112.json">동결 골든셋 보류·분모 감사 JSON</a></div></section>'''


def collect(root: Path, run_name: str = "local-v1") -> dict:
    from verify_ollama_hr_run import strict_grade
    READ_ERRORS.clear()
    evaluation = root / "evaluation" / run_name
    summary = read(evaluation / "summary.json")
    data_summary = read(root / "data/summary.json")
    preparation = read(root / "data/preparation.json")
    golden_summary = read(root / "golden/summary.json")
    local_review = read(root / "golden/local-review-summary.json")
    baseline = rows(root / "golden/baseline-golden.jsonl")
    questions = rows(root / "golden/generation-questions.jsonl")
    question_map = {row["case_id"]: row for row in questions}
    gold = {row["case_id"]: row for row in baseline}
    answers = {path.stem: read(path) for path in sorted((evaluation / "answers").glob("*.json"))}
    judgments = {path.stem: read(path) for path in sorted((evaluation / "judgments").glob("*.json"))}
    results = {row["case_id"]: row for row in read(evaluation / "results.json", [])}
    retrieval = {row["case_id"]: row for row in read(evaluation / "retrieval.json", [])}
    all_ids = sorted(set(question_map) | set(gold) | set(answers) | set(judgments))
    cases = []
    for identity in all_ids:
        answer = answers.get(identity, {})
        response = answer.get("response") or {}
        judged = judgments.get(identity, {})
        judgment = judged.get("judgment") or {}
        original = gold.get(identity, {})
        rubric = original.get("answer_rubric", {})
        strict = strict_grade(judgment, response, len(rubric.get("required_points", [])), len(rubric.get("must_not_claim", []))) if original else False
        checks = {point.get("point_index"): point for point in judgment.get("point_checks", [])}
        sources = {source["id"]: source for source in response.get("sources", [])}
        paragraphs = []
        for paragraph in response.get("paragraphs", []):
            citations = []
            for citation in paragraph.get("citations", []):
                source = sources.get(citation.get("source_id"), {})
                citations.append(dict(source_id=citation.get("source_id"), quote=citation.get("quote"),
                    title=source.get("title"), section=source.get("section"), version=source.get("version")))
            paragraphs.append(dict(text=paragraph.get("text"), citations=citations))
        cases.append(dict(id=identity, question=question_map.get(identity, {}).get("question", original.get("question", answer.get("question", "질문 기록 없음"))),
            status=response.get("status", "pending"), validation=response.get("validation"), strict=strict,
            verdict=judgment.get("verdict", "pending"), answer_error=bool(answer.get("error")), judge_error=bool(judged.get("error")),
            judge_integrity_hold=bool(judgment.get("judge_integrity_hold")),
            task_code=original.get("task_code"), source_eligible=results.get(identity, {}).get("source_eligible"),
            paragraphs=paragraphs, missing_information=response.get("missing_information", []),
            top5=retrieval.get(identity, {}).get("top5", []),
            points=[dict(index=index, text=point, **{key: checks.get(index, {}).get(key) for key in ("result", "reason", "answer_quote", "effective_result", "answer_quote_verified")})
                    for index, point in enumerate(rubric.get("required_points", []))],
            prohibitions=judgment.get("must_not_claim_checks", []),
            augmented=dict(checks=judgment.get("addition_checks", []),
                           drafts=(judged.get("input_payload") or {}).get("supplemental_condition_drafts", [])),
            provider_calls=[{key: call.get(key) for key in ("id", "phase", "status", "request_attempted", "prompt_eval_count", "eval_count")}
                            for call in response.get("provider_calls", [])],
            links=dict(answer=f"../evaluation/{quote(run_name, safe='')}/answers/{quote(identity, safe='')}.json" if identity in answers else None,
                       judgment=f"../evaluation/{quote(run_name, safe='')}/judgments/{quote(identity, safe='')}.json" if identity in judgments else None)))
    expected = 960
    actual_answers = len(answers)
    actual_judgments = len(judgments)
    if not actual_answers and not actual_judgments:
        state = "960 답변 평가 시작 전"
    elif actual_answers == actual_judgments == expected:
        state = "960 개별 기록 수집 · 집계 대기" if summary.get("state") != "COMPLETED" else "960 문항 처리 완료"
        if summary.get("judge_errors", 0) or summary.get("answer_execution_errors", 0):
            state += " · 실행 오류 포함"
    else:
        state = "960 답변 평가 진행 중"
        if summary.get("state") == "COMPLETED":
            state = "집계와 개별 기록 불일치 · 확인 필요"
    verification = []
    for path in sorted((root / "verification").glob("*.json")):
        value = read(path)
        verification.append(dict(name=path.name, passed=value.get("passed"),
            link="../verification/" + quote(path.name, safe="")))
    before = read(root / "preservation-before.json")
    after_path = root / "preservation-after.json"
    if not after_path.is_file():
        final_checks = sorted((root / "verification").glob("preservation-final-*.json"))
        if final_checks:
            after_path = final_checks[-1]
    after = read(after_path)
    return dict(cases=cases, state=state, expected=expected, answers=actual_answers, judgments=actual_judgments,
                strict=sum(case["strict"] for case in cases), raw_complete=sum(case["verdict"] == "COMPLETE" for case in cases),
                answer_statuses=dict(Counter(case["status"] for case in cases)), summary=summary,
                data=data_summary, preparation=preparation, golden=golden_summary, local_review=local_review,
                data_progress=read(root / "data/progress.json"), golden_progress=read(root / "golden/local-review-progress.json"),
                pipeline_state=read(root / "pipeline/state.json"),
                data_manifest=read(root / "data/manifest.json"),
                generation_protocol=read(evaluation / "generation-protocol.json"), judge_protocol=read(evaluation / "judge-protocol.json"),
                improvements=improvement_evidence(root),
                usage_ledger=usage_ledger(root),
                content_complete_eligible=sum(row["source_checked_content_complete"] for row in results.values() if row["source_eligible"])
                    if results and all(isinstance(row.get("source_checked_content_complete"), bool)
                                       and isinstance(row.get("source_eligible"), bool) for row in results.values()) else None,
                before=before, after=after, preservation_after_link="../" + after_path.relative_to(root).as_posix(), verification=verification,
                read_errors=list(READ_ERRORS), generated_at=datetime.now(timezone.utc).isoformat(), run_name=run_name)


CSS = """
#usage table{width:100%;border-collapse:collapse;font-size:13px}#usage th,#usage td{padding:10px;text-align:left;border-bottom:1px solid var(--line)}#usage th{white-space:nowrap}
:root{color-scheme:light;--ink:#16313a;--muted:#5d727a;--line:#dce6e9;--teal:#087f80;--paper:#f3f7f8}*{box-sizing:border-box}body{margin:0;color:var(--ink);background:var(--paper);font:15px/1.6 system-ui,'Malgun Gothic',sans-serif}header{background:#102f3c;color:#fff;padding:36px max(24px,calc((100vw - 1240px)/2))}header small{letter-spacing:.12em;color:#9edcdb}h1{font-size:32px;margin:4px 0 10px;letter-spacing:-.04em}h2{font-size:21px;margin:0 0 16px}h3{font-size:17px;margin:22px 0 10px}p{margin:8px 0}.sub{color:var(--muted);font-size:13px}.header-sub{color:#c8dce1}.wrap{max-width:1288px;margin:auto;padding:24px}.boundary{border-left:4px solid #bd7a19;background:#fff5df;padding:14px 18px;margin-bottom:24px}.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:16px}.card,section{background:#fff;border:1px solid var(--line);border-radius:14px;padding:22px}.card .value{font-size:34px;font-weight:750;letter-spacing:-.04em;color:var(--teal)}.card .label{font-size:13px;color:var(--muted)}.columns{display:grid;grid-template-columns:1fr 1fr;gap:18px;margin:20px 0}section{margin-bottom:20px}a{color:#006f82;text-underline-offset:3px}code{font-size:12px;overflow-wrap:anywhere}.metrics{margin:0}.metrics>div{display:flex;justify-content:space-between;gap:22px;border-bottom:1px solid #edf1f3;padding:9px 0}.metrics dt{color:var(--muted)}.metrics dd{margin:0;text-align:right;font-weight:650}.pill{border-radius:20px;padding:4px 10px;background:#e6f3f2;font-size:12px;display:inline-block}.pending{background:#fff2d7;color:#8b5c16}.bad{color:#a12e34;background:#fff0f0}.browser{display:grid;grid-template-columns:350px 1fr;gap:22px}.filters{display:flex;gap:8px;flex-wrap:wrap}input,select{font:inherit;padding:10px;border:1px solid #beced3;border-radius:8px;max-width:100%}input{width:100%}#case-list{height:720px;overflow:auto;border:1px solid var(--line);border-radius:10px;margin-top:14px}#case-list button{width:100%;text-align:left;display:block;border:0;border-bottom:1px solid #e8eef0;background:white;padding:13px;cursor:pointer;color:inherit;font:inherit}#case-list button:hover,#case-list button.active{background:#eaf5f4}#case-list button small{display:block;color:var(--muted);font-size:11px}#case-list button strong{display:block;font-size:13px;font-weight:550}.detail{min-width:0;padding:4px}blockquote{margin:8px 0 16px;padding:12px 16px;background:#f4f8f9;border-left:3px solid #70a6af;white-space:pre-wrap;overflow-wrap:anywhere;font-size:13px}.bodytext{white-space:pre-wrap}.point{padding:12px 0;border-bottom:1px solid #e5edef}.point .result{font-size:12px;font-weight:700}.point .reason{font-size:13px;color:var(--muted)}details{border:1px solid var(--line);border-radius:8px;padding:12px;margin:10px 0}summary{cursor:pointer;font-weight:650}.links{display:flex;gap:14px;flex-wrap:wrap}.empty{padding:24px;color:var(--muted);background:#f8fafb;border-radius:8px}.source-meta{font-size:12px;color:var(--muted);overflow-wrap:anywhere}.verification{display:flex;gap:8px;flex-wrap:wrap}.verification a{border:1px solid var(--line);border-radius:8px;padding:6px 10px;font-size:12px}footer{color:var(--muted);font-size:12px;padding:12px 0 24px}@media(max-width:900px){.cards{grid-template-columns:repeat(2,1fr)}.columns,.browser{grid-template-columns:1fr}#case-list{height:320px}h1{font-size:27px}}@media print{header{color:#000;background:#fff}.browser{display:block}#case-list,.filters{display:none}section,.card{break-inside:avoid}.wrap{padding:0}.cards{grid-template-columns:repeat(4,1fr)}}
"""


JS = r"""
const D=JSON.parse(document.getElementById('report-data').textContent);
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined&&text!==null)n.textContent=String(text);if(cls)n.className=cls;return n};
const list=document.getElementById('case-list'), detail=document.getElementById('case-detail');
const statusName=s=>({pending:'미실행',answered:'답변 표시',needs_review:'추가 검토',execution_error:'실행 오류'}[s]||s);
function link(label,url){const a=el('a',label);a.href=url;return a}
function show(id){const c=D.cases.find(x=>x.id===id);if(!c)return;detail.replaceChildren();
 detail.append(el('div',c.id+' · '+(c.task_code||'업무 미확인'),'sub'),el('h2',c.question));
 detail.append(el('span',statusName(c.status)+' · 원래 기준 strict '+(c.strict?'통과':'미통과/대기'),'pill '+(c.strict?'':'pending')));
 detail.append(el('p','원시 자동 판정: '+c.verdict+(c.judge_integrity_hold?' · 반영: 본문 근거 확인 보류':'')+' · 검증: '+(c.validation||'대기'),'source-meta'));
 const links=el('div',null,'links');if(c.links.answer)links.append(link('답변 기록 JSON',c.links.answer));if(c.links.judgment)links.append(link('판정 기록 JSON',c.links.judgment));detail.append(links);
 if(c.answer_error||c.judge_error)detail.append(el('p','실행 오류 기록 있음 · 성공 응답으로 집계하지 않습니다.','pill bad'));
 if(c.judge_integrity_hold)detail.append(el('p','자동채점 본문 근거 확인 보류 · 원시 판정은 보존하고 strict 통과에서 제외합니다.','pill pending'));
 detail.append(el('h3','실제 표시 답변'));
 if(!c.paragraphs.length)detail.append(el('p',c.status==='pending'?'아직 실행하지 않은 문항입니다.':'표시된 답변 본문이 없습니다. 원시 모델 후보는 사용자 답변으로 포함하지 않습니다.','empty'));
 c.paragraphs.forEach((p,i)=>{detail.append(el('p',p.text,'bodytext'));p.citations.forEach((s,j)=>{detail.append(el('div','['+(i+1)+'.'+(j+1)+'] '+(s.title||s.source_id)+' · '+(s.section||'')+' · '+(s.version||''),'source-meta'),el('blockquote',s.quote))})});
 if(c.missing_information.length){detail.append(el('h3','추가 확인 사항'));c.missing_information.forEach(m=>detail.append(el('p',m,'bodytext')))}
 const retrieval=el('details');retrieval.append(el('summary','검색 결과 · '+c.top5.length+'개'));retrieval.append(el('p',c.top5.join(' / ')||'검색 결과 기록 대기','source-meta'));detail.append(retrieval);
 detail.append(el('h3','원래 골든셋 필수 기준'));
 if(!c.points.length)detail.append(el('p','기준 기록 없음','sub'));
 c.points.forEach(p=>{const box=el('div',null,'point');const label=(p.result||'채점 대기')+(p.effective_result&&p.effective_result!==p.result?' → 반영 '+p.effective_result:'');box.append(el('div',(p.index+1)+'. '+p.text),el('div',label,'result'),el('div',p.reason||'판정 결과가 아직 없습니다.','reason'));if(p.answer_quote){box.append(el('div','답변 본문 구절 · 기계 대조 '+(p.answer_quote_verified?'통과':'보류'),'sub'),el('blockquote',p.answer_quote))}detail.append(box)});
 const forbidden=el('details');forbidden.append(el('summary','금지 주장 검사 · '+c.prohibitions.length+'개'));c.prohibitions.forEach(p=>forbidden.append(el('p','#'+(p.constraint_index+1)+' '+(p.violated?'위반':'위반 기록 없음')+' · '+p.reason)));detail.append(forbidden);
 const aug=el('details');aug.append(el('summary','보완 조건 초안 평가 · 원래 점수와 별도'));aug.append(el('p','보완 조건은 자동 검토 초안입니다. 원래 골든셋 기준을 덮어쓰거나 사람의 승인으로 표시하지 않습니다.','sub'));if(c.augmented&&c.augmented.checks.length){c.augmented.checks.forEach(ch=>{const draft=c.augmented.drafts[ch.addition_index]||{};aug.append(el('p','#'+(ch.addition_index+1)+' '+(draft.text||'조건 초안')+' · '+ch.result+(ch.effective_result&&ch.effective_result!==ch.result?' → 반영 '+ch.effective_result:'')),el('p',ch.reason,'sub'))})}else{aug.append(el('p','보완 조건 판정 기록 대기','source-meta'))}detail.append(aug);
 const receipts=el('details');receipts.append(el('summary','실제 로컬 제공자 단계 기록 · '+c.provider_calls.length+'개'));c.provider_calls.forEach(r=>receipts.append(el('p',[r.id,r.phase,r.status,'input '+r.prompt_eval_count,'output '+r.eval_count].join(' · '),'source-meta')));detail.append(receipts);
 for(const b of list.querySelectorAll('button'))b.classList.toggle('active',b.dataset.id===id);
 history.replaceState(null,'','#'+encodeURIComponent(id));
}
function filter(){const q=document.getElementById('query').value.toLowerCase(),s=document.getElementById('status-filter').value;list.replaceChildren();
 const cases=D.cases.filter(c=>(c.id+' '+c.question).toLowerCase().includes(q)&&(!s||c.status===s||s==='strict'&&c.strict||s==='error'&&(c.answer_error||c.judge_error)));
 document.getElementById('shown-count').textContent=cases.length+' / '+D.cases.length+' 문항';
 for(const c of cases){const b=el('button');b.type='button';b.dataset.id=c.id;b.append(el('small',c.id+' · '+statusName(c.status)+(c.strict?' · strict 통과':'')),el('strong',c.question));b.addEventListener('click',()=>show(c.id));list.append(b)}
 if(!cases.length)list.append(el('p','검색 결과가 없습니다.','empty'));
}
document.getElementById('query').addEventListener('input',filter);document.getElementById('status-filter').addEventListener('change',filter);filter();
let selected='';try{selected=decodeURIComponent(location.hash.slice(1))}catch{}if(D.cases.some(c=>c.id===selected))show(selected);else if(D.cases.length)show(D.cases[0].id);
"""


def render(value: dict) -> str:
    data = value["data"]
    prep = value["preparation"]
    golden = value["golden"]
    local = value["local_review"]
    data_progress = value["data_progress"]
    golden_progress = value["golden_progress"]
    score = value["summary"]
    search = score.get("retrieval", {})
    baseline_count = choose(value["before"], "baseline_rows")
    preserved = choose(value["after"], "protected_files_checked")
    preserved_state = "검증 대기" if not value["after"] else "통과" if value["after"].get("passed") is True else "확인 필요"
    data_metrics = table([
        ("현재 데이터 상태", choose(data, "state") or choose(prep, "state")),
        ("로컬 검토 실행 상태", choose(data_progress, "state")),
        ("새 프로필 활성 원문", choose(data, "active_sources", "allowed_sources", "runtime_active_sources", "final_active_sources")),
        ("기존 활성 원문", choose(prep, "baseline_active_sources")),
        ("기존 원문 중 새 프로필 유지", choose(data, "kept_baseline_sources", "baseline_kept_for_new_profile") if data else choose(prep, "baseline_kept_for_new_profile")),
        ("새 프로필에서 추가 구조 보류", choose(prep, "baseline_new_structure_holds")),
        ("새로 연결한 원문", choose(data, "new_active_sources", "newly_active_sources", "newly_activated_sources", "newly_connected_sources")),
        ("검토 대상 / 로컬 의미 검토 대상", fmt(choose(prep, "target_sources")) + " / " + fmt(choose(prep, "new_local_review_queue"))),
        ("로컬 의미 검토 처리 기록", fmt(choose(data_progress, "completed_records")) + " / " + fmt(choose(data_progress, "queue"))),
        ("코드 구조 검사 보류", choose(prep, "code_blocked_sources")),
        ("활성화되지 않은 자료", choose(data, "remaining_inactive", "held_sources", "remaining_holds", "total_held_sources")),
    ])
    gold_metrics = table([
        ("원래 문항 / 필수 기준", fmt(choose(golden, "questions")) + " / " + fmt(choose(golden, "original_required_points"))),
        ("기존 코드 앵커 통과 초안", choose(golden, "code_checked_draft_ready_cases")),
        ("로컬 의미 검토 진행", fmt(choose(golden_progress, "processed_cases") if golden_progress else choose(local, "processed_cases")) + " / " + fmt(choose(golden_progress, "total_cases") if golden_progress else choose(local, "semantic_review_cases"))),
        ("로컬 검토 후 준비 초안 / 남은 보류", fmt(choose(local, "local_review_draft_ready_cases")) + " / " + fmt(choose(local, "remaining_draft_hold_cases"))),
        ("보완 조건 초안 / 현재 원문 좌표 연결", fmt(choose(golden, "original_condition_addition_drafts")) + " / " + fmt(choose(golden, "source_linked_condition_addition_drafts"))),
        ("추가 조건 자동 승인", "없음 · 원래 기준과 별도"),
    ])
    score_metrics = table([
        ("검색 처리 문항 / 전체 960", fmt(choose(search, "questions_searched")) + " / 960"),
        ("지정 근거 모두 Top5 / 검색된 근거 완비 문항", fmt(choose(search, "all_designated_top5")) + " / " + fmt(choose(search, "eligible_questions_searched"))),
        ("지정 근거 일부 Top5 / 동일 문항", fmt(choose(search, "any_designated_top5")) + " / " + fmt(choose(search, "eligible_questions_searched"))),
        ("원래 기준 strict / 전체 960", f"{value['strict']:,} / 960" if value["judgments"] else "채점 대기 / 960"),
        ("본문 내용 대조 통과 / 전체 960", count_expression(choose(score, "source_checked_content_complete_all960"), 960) if value["judgments"] else "채점 대기 / 960"),
        ("본문 내용 대조 통과 / 근거 완비 문항", count_expression(value["content_complete_eligible"], choose(score, "source_eligible")) if value["judgments"] else "채점 대기 / " + fmt(choose(score, "source_eligible"))),
        ("실제 모델 채점 / 빈 답변 코드 판정", fmt(choose(score, "model_graded_answers")) + " / " + fmt(choose(score, "deterministic_empty_answer_grades"))),
        ("허용 근거 완비 문항", choose(score, "source_eligible")),
        ("원래 기준 strict / 근거 완비 문항", fmt(choose(score, "strict_complete_eligible")) + " / " + fmt(choose(score, "source_eligible"))),
        ("모델 원시 COMPLETE", value["raw_complete"] if value["judgments"] else None),
        ("답변 실행 오류 / 채점 오류", fmt(choose(score, "answer_execution_errors")) + " / " + fmt(choose(score, "judge_errors"))),
        ("채점 본문 근거 확인 보류", choose(score, "judge_integrity_holds")),
        ("답변 검증·보류 사유별 집계", counts_text(choose(score, "answer_validation_counts"))),
        ("모델 응답 형식·통신 오류 유형", counts_text(choose(score, "answer_provider_error_types"))),
        ("보완 조건 초안 지표", "별도 집계 · 원래 strict에 합산하지 않음"),
        ("보완 조건 충족 / 평가한 초안 조건", fmt(choose(score, "supplemental_conditions_met")) + " / " + fmt(choose(score, "supplemental_conditions"))),
        ("보완 조건이 있는 문항", choose(score, "supplemental_condition_cases")),
        ("원래 strict와 보완 초안 모두 충족", choose(score, "augmented_draft_strict_complete")),
    ])
    links = []
    for item in value["verification"]:
        state = "PASS" if item["passed"] is True else "확인 필요" if item["passed"] is False else "결과 확인"
        links.append(f'<a href="{html.escape(item["link"], quote=True)}">{html.escape(item["name"])} · {state}</a>')
    payload = json.dumps(dict(cases=value["cases"]), ensure_ascii=False, separators=(",", ":")).replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    protocol = value["generation_protocol"]
    read_warning = f'<div class="boundary">생성 도중 읽지 못한 파일 {len(value["read_errors"])}개가 있습니다. 해당 값은 미확인으로 표시하며 완료 검증으로 사용하지 않습니다.</div>' if value["read_errors"] else ""
    return f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'"><title>K:LINK · 로컬 HR 데이터·960 평가</title><style>{CSS}</style></head><body>
<header><small>K:LINK / LOCAL HR QUALITY</small><h1>인사 데이터 보완과 960 답변 평가</h1><p class="header-sub">{html.escape(value['state'])}</p><p class="header-sub">Ollama · {esc(choose(protocol,'model') or choose(local,'model'))} · Supabase HOLD</p></header>
<main class="wrap">{read_warning}<div class="boundary">한국전력 공개 대체자료를 사용하는 별도 로컬 실험입니다. KTCS 적용·현행성·사람의 독립 승인은 확인되지 않았습니다. 자동 원문 검사와 같은 모델의 채점은 사람 승인에 해당하지 않습니다.</div>
<div class="cards"><div class="card"><div class="label">답변 처리 기록</div><div class="value">{value['answers']:,}<small> / 960</small></div></div><div class="card"><div class="label">원래 기준 채점 기록</div><div class="value">{value['judgments']:,}<small> / 960</small></div></div><div class="card"><div class="label">원래 기준 strict</div><div class="value">{value['strict'] if value['judgments'] else '—'}<small> / 960</small></div></div><div class="card"><div class="label">기존 파일 보존 검증</div><div class="value">{html.escape(preserved_state)}</div><div class="sub">{esc(preserved)}개 · 최초 원본 inventory {esc(baseline_count)}개</div></div></div>
<div class="columns"><section><h2>데이터 정리·활성 범위</h2>{data_metrics}<p class="sub">원본·이전 활성 목록은 보존하고, 새 실험 프로필의 연결 및 보류 상태를 따로 기록합니다. 구조·텍스트·인용 가드를 통과하지 못한 자료는 답변 근거로 승격하지 않습니다.</p><div class="links"><a href="../data/preparation.json">준비 현황</a><a href="../data/summary.json">동결 데이터 요약</a><a href="../data/manifest.json">데이터 manifest</a></div></section>
<section><h2>골든셋 보완 초안</h2>{gold_metrics}<p class="sub">질문·참조답변·원래 필수 조건·금지 주장·기대 동작을 보존합니다. 보완 초안의 출처 연결과 모델 의미 검토 결과를 원래 정답이나 최종 승인으로 바꾸지 않습니다.</p><div class="links"><a href="../golden/summary.json">골든셋 준비 요약</a><a href="../golden/local-review-summary.json">로컬 의미 검토 현황</a></div></section></div>
{improvements_section(value)}
<section><h2>답변 점수와 검색 범위</h2>{score_metrics}<p class="sub">본문 내용 대조와 원래 strict는 답변 상태 조건이 다릅니다. strict는 answered 상태도 요구하므로 needs_review 초안은 본문 대조를 통과해도 strict에 포함되지 않습니다. strict 0을 본문 정확도 0으로 해석하지 않습니다. 진행 중 수치는 저장된 집계 기록 기준이며 미채점 문항을 포함한 전체·근거 완비 분모와 함께 표시합니다.</p><p class="sub">원질문 → 기존 BGE-m3·어휘 Hybrid 검색 → Ollama 답변 → 기존 원문·수치·조건 검사 → 표시 답변에 대한 별도 자동 채점입니다. 이전 OpenAI의 질문 의미 분석 22개 의도 및 3단계 답변 흐름을 평가하지 않으므로 이전 점수와 직접적인 개선율 비교는 하지 않습니다. 검색 성공과 최종 답변 점수는 별개입니다.</p><div class="links"><a href="../evaluation/{quote(value['run_name'],safe='')}/summary.json">평가 요약</a><a href="../evaluation/{quote(value['run_name'],safe='')}/generation-protocol.json">생성 protocol</a><a href="../evaluation/{quote(value['run_name'],safe='')}/judge-protocol.json">채점 protocol</a></div></section>
{usage_section(value)}
<section><h2>문항별 답변·인용·판정</h2><div class="browser"><div><div class="filters"><label for="query" class="sub">문항 ID 또는 질문 검색</label><input id="query" placeholder="예: 급여, 휴가, KEPCO-HR"><label for="status-filter" class="sub">처리 상태</label><select id="status-filter"><option value="">모든 문항</option value="answered">답변 표시</option><option value="needs_review">추가 검토</option><option value="pending">미실행</option><option value="strict">원래 strict 통과</option><option value="error">실행 오류</option></select></div><p id="shown-count" class="sub"></p><nav id="case-list" aria-label="문항 목록"></nav></div><article id="case-detail" class="detail"><p class="empty">문항 기록이 아직 없습니다.</p></article></div></section>
<section><h2>보존·무결성 검증 증거</h2><p>기존 파일 보존: <strong>{html.escape(preserved_state)}</strong>. 보고서 생성 자체의 모델 호출·네트워크 요청은 0입니다.</p><div class="links"><a href="../preservation-before.json">보존 시작 manifest</a><a href="{html.escape(value['preservation_after_link'],quote=True)}">보존 종료 검사</a></div><div class="verification">{''.join(links) or '<p class="sub">검증 결과 파일 대기</p>'}</div></section>
<footer>생성 시각(UTC): {html.escape(value['generated_at'])} · 파일을 다시 생성할 때의 스냅샷입니다. 실행 중인 작업의 자동 새로고침이나 외부 요청은 하지 않습니다.</footer></main>
<script id="report-data" type="application/json">{payload}</script><script>{JS}</script></body></html>'''


def build(root: Path, run_name: str = "local-v1") -> dict:
    if Path(run_name).name != run_name or run_name in {".", ".."}:
        raise ValueError("Run name must be one directory name")
    value = collect(root, run_name)
    output = root / "reports/index.html"
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".html.tmp")
    temporary.write_text(render(value), encoding="utf-8")
    temporary.replace(output)
    result = dict(state=value["state"], answers=value["answers"], judgments=value["judgments"], strict=value["strict"],
                  output=str(output.resolve()), model_calls=0, network_calls=0, writes_prior_outputs=False,
                  usage_ledger=value["usage_ledger"])
    (root / "reports/build.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT)
    parser.add_argument("--run-name", default="local-v1")
    args = parser.parse_args()
    if args.root.resolve() != DEFAULT.resolve():
        raise SystemExit("NEW_OLLAMA_EXPERIMENT_ROOT_ONLY")
    print(json.dumps(build(args.root, args.run_name), ensure_ascii=False))


if __name__ == "__main__":
    main()
