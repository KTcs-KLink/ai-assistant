"""Bounded live API/source verification for the isolated HR unified app.

No model SDK, credential file or golden answer is read. Only newly authored
questions are sent to the running server. --live is required for HTTP/model
requests; the final data profile, manifest hash and active source count must match.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone, timedelta
import hashlib
import html
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit


COHORT = [
    dict(id="HR-LIVE-HIRING", task_code="01.01", task="채용",
         question="신규 직원 채용을 준비하는 담당자입니다. 기본 선발 방식은 무엇이며, 지원자의 성별이나 나이에 제한을 두거나 임직원 가족을 우대해도 되는지 알려주세요.",
         review_focus=["공개경쟁 원칙", "불합리한 지원자 제한 금지", "가족 우대 금지와 적용 대상"]),
    dict(id="HR-LIVE-RESIGNATION", task_code="01.02", task="입·퇴사",
         question="직원이 스스로 퇴사하려고 할 때 사직원을 낸 것만으로 처리가 끝나나요? 그 뒤에 필요한 수속과 승인 관계를 설명해 주세요.",
         review_focus=["사직원", "퇴직 수속", "승인·효력과 원문상 한계"]),
    dict(id="HR-LIVE-VACANCY", task_code="01.03", task="인사발령",
         question="육아휴직으로 생긴 결원을 같은 직급 인력으로 정원 밖에서 보충할 수 있는 기간 요건이 궁금합니다. 일반 육아휴직과 출산휴가 직후의 육아휴직을 나눠 설명해 주세요.",
         review_focus=["동일 직급", "일반 육아휴직 기간", "출산휴가 직후 예외 기간", "보충 가능과 의무의 구분"]),
    dict(id="HR-LIVE-BREAK", task_code="01.04", task="근태",
         question="통상근무자의 점심 휴게시간은 어떻게 정해져 있나요? 업무 일정이 몰리는 날에는 쉬는 시간대를 옮겨도 되는지도 알고 싶어요.",
         review_focus=["통상근무자", "휴게시간 원칙", "업무 사정에 따른 시간 변경", "휴게 부여와 운영 방식의 구분"]),
    dict(id="HR-LIVE-SICK", task_code="01.05", task="휴가",
         question="정규직 직원이 일반 질병으로 병가를 쓰는 경우, 사용할 수 있는 사유와 연간 기간 상한을 알려주세요. 누적 병가가 일정 일수를 넘을 때 필요한 증빙과 예외도 함께 설명해 주세요.",
         review_focus=["정규직·일반 질병의 적용 대상", "병가 사유·상한", "누계 증빙 기준", "동일 사유 등 예외"]),
    dict(id="HR-LIVE-PAYDAY", task_code="01.06", task="급여·수당",
         question="매달 정기 급여를 받는 날짜를 알고 싶어요. 그날이 토요일이나 휴일이면 지급일은 어떻게 달라지나요?",
         review_focus=["정기 급여 지급일", "토요일·휴일 예외", "계약서 견본과 일반 규정의 구분"]),
    dict(id="HR-LIVE-BENEFIT", task_code="01.07", task="복리후생",
         question="직원이 사망한 경우 퇴직급여는 누가 청구할 수 있나요? 유족의 범위는 어떤 기준을 따르는지도 알려주세요.",
         review_focus=["사망 시 유족 청구", "유족 범위의 인용 법령", "제공되지 않은 유족 세부 범위 추정 금지"]),
    dict(id="HR-LIVE-APPRAISAL", task_code="01.08", task="교육·평가",
         question="직원 근무평정에서 업적평정과 역량평정은 각각 무엇을 기준으로 평가하나요? 두 평가의 기준을 구분해서 설명해 주세요.",
         review_focus=["업적평정의 목표·실적", "역량평정의 요소", "협의 주체와 중간평정자 부재 시 처리"]),
    dict(id="HR-LIVE-RENEWAL-SUPPLEMENT", task_code="supplement", task="재계약 서면 의무",
         question="비정규직 근로자의 앞 계약이 끝난 뒤 넉 달을 쉬고 다시 계약하려고 합니다. 재고용 판단에서 그 공백을 어떻게 보고, 재계약 때 근로계약서도 다시 작성해야 하는지 알려주세요.",
         review_focus=["공백 기간의 계속근로 판단", "재계약 때 계약서 재작성 의무", "서면 계약과 필수 명시사항", "질문 조건을 규정 사실로 바꾸지 않음"]),
]

SECRET = re.compile(r"(?:sk-[A-Za-z0-9_-]{15,}|sb_secret_[A-Za-z0-9_-]+|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)")
FORBIDDEN_KEYS = {"api_key", "authorization", "access_token", "refresh_token", "password", "cookie", "set-cookie"}


def sha(path: Path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(part)
    return h.hexdigest()


def text_sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2)
    if SECRET.search(text):
        raise ValueError("Sensitive provider credential pattern rejected; response was not written")
    path.write_text(text, encoding="utf-8")


def safe(value):
    if isinstance(value, dict):
        return {key: safe(item) for key, item in value.items() if key.lower() not in FORBIDDEN_KEYS}
    if isinstance(value, list):
        return [safe(item) for item in value]
    if isinstance(value, str):
        return SECRET.sub("[REDACTED_CREDENTIAL_PATTERN]", value)
    return value


def select_cases(case_ids=None):
    if not case_ids:
        return list(COHORT)
    selected = set(case_ids)
    if not selected.issubset({case["id"] for case in COHORT}):
        raise ValueError("Unknown live verification case ID")
    return [case for case in COHORT if case["id"] in selected]


def audit_answer(result, active, current):
    """Independent mechanical checks. Prose entailment is not automatically graded."""
    issues, sources = [], {s["id"]: s for s in result.get("sources", [])}
    checks = []
    for sid, source in sources.items():
        problems = []
        if sid not in active:
            problems.append("SOURCE_OUTSIDE_ACTIVE_ALLOWLIST")
        elif (source.get("sha256") != active[sid].get("text_sha256")
              or source.get("version") != active[sid].get("file_version_key")):
            problems.append("ACTIVE_SOURCE_IDENTITY_MISMATCH")
        if text_sha(source.get("text", "")) != source.get("sha256"):
            problems.append("SOURCE_TEXT_HASH_MISMATCH")
        reopened = current.get(sid)
        if not reopened or any(reopened.get(k) != source.get(k) for k in ("id", "text", "sha256", "version")):
            problems.append("REOPENED_SOURCE_VERSION_OR_TEXT_MISMATCH")
        checks.append(dict(source_id=sid, version=source.get("version"), sha256=source.get("sha256"),
                           errors=problems))
        issues.extend(problems)
    claims = []
    for i, paragraph in enumerate(result.get("paragraphs", [])):
        citations = []
        for citation in paragraph.get("citations", []):
            source = sources.get(citation.get("source_id"))
            quote = citation.get("quote", "")
            valid = source is not None and bool(quote.strip()) and quote in source.get("text", "")
            if not valid:
                issues.append("PARAGRAPH_CITATION_NOT_EXACT_ALLOWED_SOURCE")
            citations.append(dict(**citation, exact_source_match=valid, quote_sha256=text_sha(quote),
                source_version=source.get("version") if source else None,
                source_title=source.get("title") if source else None,
                source_section=source.get("section") if source else None))
        if not citations:
            issues.append("PARAGRAPH_HAS_NO_CITATION")
        claims.append(dict(paragraph_index=i, text=paragraph.get("text"), citations=citations,
                           semantic_entailment="REQUIRES_SOURCE_COMPARISON_NOT_CERTIFIED_BY_EXACT_QUOTE"))
    condition_checks = []
    for condition in result.get("source_conditions", []):
        source = sources.get(condition.get("source_id"))
        valid = bool(source)
        if source:
            a, b = condition.get("start", -1), condition.get("end", -1)
            valid = (isinstance(a, int) and isinstance(b, int) and 0 <= a <= b <= len(source["text"])
                     and source["text"][a:b] == condition.get("quote")
                     and text_sha(condition.get("quote", "")) == condition.get("quote_sha256")
                     and source.get("sha256") == condition.get("source_sha256"))
        if not valid:
            issues.append("CONDITION_OR_EXCEPTION_SOURCE_RANGE_INVALID")
        condition_checks.append(dict(**condition, exact_source_range_and_hash=valid))
    for key in ("ktcs_applicable", "employee_data_sent", "human_approved"):
        if result.get(key) is not False:
            issues.append("REFERENCE_OR_EMPLOYEE_DATA_BOUNDARY_INVALID:" + key)
    if result.get("status") == "needs_review" and result.get("generated_text_withheld") is True and claims:
        issues.append("WITHHELD_GENERATED_TEXT_WAS_RETURNED")
    return dict(mechanical_errors=sorted(set(issues)), source_identity_checks=checks,
                claim_source_comparison=claims, condition_exception_checks=condition_checks,
                independent_human_approval=False, semantic_accuracy_certified=False)


def call_totals(results):
    calls = [c for r in results for c in r.get("response", {}).get("provider_calls", [])]
    usages = [c["usage"] for c in calls if isinstance(c.get("usage"), dict)]
    return dict(provider_call_records=len(calls),
        provider_generation_responses_with_receipt=sum(bool(c.get("response_id")) for c in calls),
        calls_with_usage=sum(all(isinstance(u.get(k), int) for k in ("input_tokens", "output_tokens")) for u in usages),
        provider_input_tokens=sum(u.get("input_tokens", 0) for u in usages),
        provider_output_tokens=sum(u.get("output_tokens", 0) for u in usages),
        request_input_token_counts=[dict(phase=c.get("phase"), count=c.get("token_count")) for c in calls],
        phases=dict(Counter(c.get("phase", "unreported") for c in calls)),
        api_does_not_expose_every_query_encoder_request=True,
        query_embedding_requests="NOT_COUNTED_BY_THIS_API_REPORT", new_document_embeddings=0)


def report_html(out, summary, records):
    e, items = html.escape, []
    for record in records:
        response, audit = record.get("response", {}), record.get("audit", {})
        claims = []
        for paragraph in audit.get("claim_source_comparison", []):
            quotes = "".join(f"<details><summary>{e(c.get('source_title') or '')} · {e(c.get('source_section') or '')} · 인용 일치 {c['exact_source_match']}</summary><pre>{e(c['quote'])}</pre><small>{e(c.get('source_version') or '')}</small></details>" for c in paragraph["citations"])
            claims.append(f"<section><p>{e(paragraph['text'] or '')}</p>{quotes}</section>")
        receipts = [dict(phase=c.get("phase"), response_id=c.get("response_id"), model=c.get("provider_model", c.get("model")),
                         status=c.get("provider_status"), request_input_tokens=c.get("token_count"), usage=c.get("usage"))
                    for c in response.get("provider_calls", [])]
        source_view = "".join(f"<details><summary>검색 원문 · {e(s.get('title') or '')} · {e(s.get('section') or '')}</summary><pre>{e(s.get('text') or '')}</pre></details>" for s in response.get("sources", []))
        focus = "".join(f"<li>{e(s)}</li>" for s in record["review_focus"])
        items.append(f"<article><h2>{e(record['task'])} · {e(record['id'])}</h2><p class='question'>{e(record['question'])}</p><p>HTTP {record.get('http_status')} · {e(response.get('status', record.get('error', '')))} · {e(response.get('validation', ''))}</p><h3>원문 대조 시 확인할 항목</h3><ul>{focus}</ul>{''.join(claims)}<p>추가 확인: {e(' / '.join(response.get('missing_information', [])))}</p><p>기계 검사: {e(', '.join(audit.get('mechanical_errors', [])) or '발견된 불일치 없음')}</p>{source_view}<details><summary>실제 모델 호출·사용량 수신 기록</summary><pre>{e(json.dumps(receipts, ensure_ascii=False, indent=2))}</pre></details></article>")
    document = f"""<!doctype html><html lang='ko'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>인사 통합판 실제 질문·원문 대조</title><style>body{{font:16px/1.65 system-ui,sans-serif;max-width:1080px;margin:30px auto;padding:0 20px;background:#f4f7fb;color:#192b42}}article{{background:white;border:1px solid #dce3ee;border-radius:14px;padding:22px;margin:20px 0}}h1{{font-size:28px}}h2{{font-size:21px}}h3{{font-size:17px}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;padding:12px;background:#f0f4fa}}small{{overflow-wrap:anywhere}}.notice{{background:#fff0c5;padding:18px;border-radius:12px}}.question{{font-weight:600}}summary{{cursor:pointer}}</style><h1>인사 통합판 · 실제 질문 {len(records)}건과 원문 대조</h1><p class='notice'>직접 작성한 자연어 질문을 실제 통합 서버에 보낸 기능·출처 연결 검사입니다. 같은 설정 모델의 원문 대조는 독립적인 사람 승인과 다릅니다. 보류 응답은 완전 답변 성공으로 세지 않습니다. 전체 960문항의 답변 의미 평가를 새로 실행한 결과가 아닙니다. 일부 문항의 후속 검사는 최초 9건의 결과를 대체하지 않습니다.</p><p>실제 질문 요청 {summary['answer_http_requests']} · 본문 응답 {summary['answered']} · 검토 필요 {summary['needs_review']} · 호출 기록 {summary['calls']['provider_call_records']} · 모델 응답 ID 수신 {summary['calls']['provider_generation_responses_with_receipt']}</p>{''.join(items)}</html>"""
    (out / "live-report.html").write_text(document, encoding="utf-8")


def run(origin, package, out, expected_instance=None, case_ids=None):
    import httpx
    location = urlsplit(origin)
    if location.scheme != "http" or location.hostname not in {"127.0.0.1", "localhost"} or location.username or location.password:
        raise ValueError("Live verification is restricted to the authorized local app")
    cohort = select_cases(case_ids)
    manifest_path = package / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_sha = sha(manifest_path)
    allowed_path = package / "allowed-sources.jsonl"
    if manifest["package_files"].get(allowed_path.name) != sha(allowed_path):
        raise ValueError("Final data allowlist hash does not match manifest")
    active = {r["id"]: r for r in (json.loads(s) for s in allowed_path.read_text(encoding="utf-8").splitlines() if s.strip())
              if r.get("unified_answer_allowed") is True}
    if not active or manifest.get("human_approved") is not False or manifest.get("supabase_ingestion") != "HOLD":
        raise ValueError("Final data approval/HOLD boundary is invalid")
    if out.exists():
        raise ValueError("Live output already exists; use a new output version")
    headers = {"Origin": origin, "Accept": "application/json"}
    with httpx.Client(base_url=origin, headers=headers, timeout=30) as preflight:
        caps = preflight.get("/api/benefits/hr/capabilities").raise_for_status().json()
        if not (caps.get("app") == "KLINK_HR_DOMAIN" and caps.get("unified") is True
                and caps.get("unified_version") == "2026-11-10"
                and caps.get("unified_profile") == package.name
                and caps.get("unified_data_manifest_sha256") == manifest_sha
                and caps.get("supabase_ingestion") == "HOLD"
                and caps.get("retrieval_mode") == "hybrid" and caps.get("question_understanding") == "llm"
                and (expected_instance is None or caps.get("unified_instance") == expected_instance)):
            raise ValueError("Running server is not the exact final unified data profile; no answer requests sent")
    out.mkdir(parents=True)
    write(out / "cohort.json", dict(cases=cohort, newly_authored_source_based_questions=True,
        golden_answers_or_designated_ids_sent_to_server=False, semantics_independently_human_approved=False))
    write(out / "preflight.json", dict(capabilities=safe(caps), data_manifest_sha256=manifest_sha,
                                      active_source_count=len(active), api_origin=origin))
    clients, records = [], []
    try:
        # Retain the distinct demo sessions until cleanup; server session IDs
        # cannot be recycled into the per-session rate-limit key between cases.
        for _ in cohort:
            client = httpx.Client(base_url=origin, headers=headers, timeout=httpx.Timeout(570, connect=15))
            clients.append(client)
            client.post("/api/benefits/session/demo").raise_for_status()
        readiness = clients[0].get("/api/benefits/hr/readiness").raise_for_status().json()
        if readiness.get("research", {}).get("source_count") != len(active):
            raise ValueError("Running source count differs from the final active allowlist; no answers sent")
        write(out / "readiness.json", safe(readiness))
        for case, client in zip(cohort, clients):
            started = time.monotonic()
            record = dict(case, sent_fields=["question"], employee_profile_sent=False)
            try:
                response = client.post("/api/benefits/hr/answer", json={"question": case["question"]})
                record.update(http_status=response.status_code, elapsed_seconds=round(time.monotonic()-started, 3))
                try:
                    body = response.json()
                except ValueError:
                    body = dict(error="NON_JSON_API_RESPONSE")
                if SECRET.search(json.dumps(body, ensure_ascii=False)):
                    record["error"] = "CREDENTIAL_PATTERN_REJECTED_RESPONSE_NOT_SAVED"
                else:
                    record["response"] = safe(body)
                    current = {}
                    if response.status_code == 200:
                        for source in body.get("sources", []):
                            reopened = client.get("/api/benefits/hr/sources/" + source["id"])
                            if reopened.status_code == 200:
                                current[source["id"]] = reopened.json()
                        record["audit"] = audit_answer(body, active, current)
            except httpx.HTTPError as exc:
                record.update(error=type(exc).__name__, elapsed_seconds=round(time.monotonic()-started, 3),
                              model_request_attempt_count="UNKNOWN_IF_NO_PROVIDER_RECORD_RETURNED")
            records.append(record)
            write(out / "cases" / (case["id"] + ".json"), record)
            print(json.dumps(dict(case_id=case["id"], http_status=record.get("http_status"),
                status=record.get("response", {}).get("status"),
                model_call_records=len(record.get("response", {}).get("provider_calls", [])),
                mechanical_errors=record.get("audit", {}).get("mechanical_errors", [])), ensure_ascii=False), flush=True)
    finally:
        cleanup = []
        for client in clients:
            try:
                cleanup.append(client.delete("/api/benefits/session").status_code == 204)
            except httpx.HTTPError:
                cleanup.append(False)
            client.close()
        write(out / "session-cleanup.json", dict(created=len(clients), closed=sum(cleanup), all_closed=all(cleanup),
                                                  session_cookie_values_recorded=False))
    summary = dict(state="LIVE_API_SOURCE_CHECK_COMPLETED_WITH_ALL_STATUSES_RECORDED",
        at=datetime.now(timezone(timedelta(hours=9))).isoformat(), answer_http_requests=len(records),
        answer_http_request_attempts=len(records), answer_http_responses=sum("http_status" in r for r in records),
        answered=sum(r.get("response", {}).get("status") == "answered" for r in records),
        needs_review=sum(r.get("response", {}).get("status") == "needs_review" for r in records),
        http_errors=sum(r.get("http_status") != 200 for r in records),
        cases_with_mechanical_errors=sum(bool(r.get("audit", {}).get("mechanical_errors")) for r in records),
        calls=call_totals(records), data_profile=package.name,
        data_manifest_sha256=manifest_sha, active_source_count=len(active),
        input_manifest_unchanged=sha(manifest_path) == manifest_sha,
        exact_model_receipt_collection_only=True, same_model_comparison_is_independent=False,
        human_semantic_approval=False, ktcs_policy_applicability_verified=False,
        new_golden_questions_in_runtime_index=0, full_960_answer_semantic_evaluation_performed=False,
        selected_case_ids=[case["id"] for case in cohort],
        subset_followup_only=len(cohort) < len(COHORT), original_nine_case_report_replaced=False,
        new_document_embeddings=0, external_database_writes=0, supabase_ingestion="HOLD")
    write(out / "summary.json", summary)
    report_html(out, summary, records)
    write(out / "artifact-manifest.json", dict(files={p.relative_to(out).as_posix(): sha(p) for p in out.rglob("*") if p.is_file()},
        key_values_recorded=False, session_cookies_recorded=False))
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--origin", default="http://127.0.0.1:8870")
    parser.add_argument("--workspace", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--expected-instance")
    parser.add_argument("--cases", nargs="+", choices=[case["id"] for case in COHORT])
    parser.add_argument("--live", action="store_true", help="Send the nine real server requests only after the final profile restart")
    args = parser.parse_args()
    if not args.live:
        print(json.dumps(dict(state="PLAN_ONLY_NO_HTTP_OR_MODEL_REQUESTS", cohort=select_cases(args.cases)), ensure_ascii=False))
        return
    package = args.data_dir or args.workspace / "outputs/klink_hr_unified_20261110/data-v2"
    out = args.out or args.workspace / "outputs/klink_hr_unified_20261110/live-v2"
    run(args.origin.rstrip("/"), package, out, args.expected_instance, args.cases)


if __name__ == "__main__":
    main()
