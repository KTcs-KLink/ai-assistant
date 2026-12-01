"""Offline report for the isolated low-batch Ollama continuation.

This module only reads saved experiment files. It never imports an inference
client, calls a model/API, reads credentials, or changes imported outputs.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT.parent / "outputs/klink_hr_ollama_20261111"
API_SOURCE = ROOT.parent / "outputs/klink_hr_api_20261113"
DEFAULT = FROZEN / "evaluation/continuation-v2-20261113"
SPEC = importlib.util.spec_from_file_location("hr_continuation_report_helpers", ROOT / "scripts/report_hr_api_run.py")
base = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(base)
COHORTS = (("ollama_imported", "기존 Ollama 답변", 601), ("openai_imported", "보존한 API 답변", 118),
           ("ollama_low_batch32", "새 Ollama batch 32 답변", 241))


def relative_link(path, out):
    return quote(Path(os.path.relpath(path, out / "reports")).as_posix(), safe="/.")


def local_usage(out, reader):
    """Keep native Ollama counters separate from preflight and historical API use."""
    groups = {}
    paths = list((out / "receipts").glob("*.json")) + list((out / "receipts/started").glob("*.json"))
    for path in sorted(paths):
        raw = reader.raw(path)
        if raw is None:
            continue
        try:
            row = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                raise ValueError("RECEIPT_ID_REQUIRED")
        except (ValueError, UnicodeError) as error:
            reader.errors.append(dict(file=path.name, error=type(error).__name__))
            continue
        item = {key: row.get(key) for key in ("id", "phase", "case_id", "status", "provider", "model", "serving_profile",
            "request_attempted", "preflight_input_tokens", "prompt_eval_count", "eval_count", "request_sha256",
            "wire_request_sha256", "num_batch", "num_gpu", "context_tokens", "openai_api_calls")}
        wire = row.get("wire_request") if isinstance(row.get("wire_request"), dict) else {}
        for key, nested in (("num_batch", "options.num_batch"), ("num_gpu", "options.num_gpu"), ("context_tokens", "options.num_ctx")):
            if item[key] is None:
                item[key] = base.choose(wire, nested)
        item.update(path=path.relative_to(out).as_posix(), sha256=hashlib.sha256(raw).hexdigest(), started=path.parent.name == "started")
        groups.setdefault(item["id"], []).append(item)
    records, conflicts = [], []
    backups = 0
    for identity, observations in sorted(groups.items()):
        terminal = [item for item in observations if not item["started"]]
        selected = terminal[0] if terminal else observations[0]
        backups += len(observations) - 1
        conflict = len({item["sha256"] for item in terminal}) > 1
        if terminal:
            conflict |= any(item["request_sha256"] != selected["request_sha256"] for item in observations)
        if conflict:
            conflicts.append(identity)
            selected = dict(selected, status="conflict", prompt_eval_count=None, eval_count=None)
        records.append({key: item for key, item in selected.items() if key not in ("sha256", "started")})
    attempted = [item for item in records if item["request_attempted"] is not False]
    fields = {}
    for key in ("prompt_eval_count", "eval_count", "preflight_input_tokens"):
        known = [item[key] for item in attempted if type(item[key]) is int and item[key] >= 0]
        fields[key] = dict(known_sum=sum(known), known_records=len(known), unknown_records=len(attempted) - len(known))
    return dict(receipt_files=len(paths), unique_receipt_ids=len(groups), request_records=len(attempted),
        backup_observations=backups, conflicts=conflicts, fields=fields, records=records,
        unknown_usage_records=sum(any(type(item[key]) is not int or item[key] < 0 for key in ("prompt_eval_count", "eval_count")) for item in attempted),
        active_started=sum(item["status"] == "request_started" for item in attempted),
        new_openai_request_records=sum(item["provider"] == "openai" or bool(item.get("openai_api_calls")) for item in attempted),
        status_counts=dict(Counter(item["status"] for item in attempted)), snapshot_at=datetime.now(timezone.utc).isoformat())


def collect(out=DEFAULT):
    out = out.resolve()
    # Importing the old renderer defines pure helpers only. Its build/API entry
    # points are never called, and its source bytes remain unchanged.
    base.FROZEN = FROZEN
    value = base.collect(out)
    reader = base.Reader(out)
    manifest = value["imports"]
    imported_ids = set(manifest.get("imported_case_ids", []))
    imported_ids.update(manifest.get("successful_cases", {}))
    explicit = {name: set(manifest.get(name + "_case_ids", [])) for name, _, _ in COHORTS}
    for case in value["cases"]:
        answer = reader.read(out / "answers" / (case["id"] + ".json")) if case["has_answer"] else {}
        origin = base.choose(answer, "generation_origin", "generator_cohort")
        cohort = next((name for name, ids in explicit.items() if case["id"] in ids), None)
        imported = (manifest.get("successful_cases") or {}).get(case["id"], {})
        if cohort is None and isinstance(imported, dict) and imported.get("origin") in {name for name, _, _ in COHORTS}:
            cohort = imported["origin"]
        if cohort is None and origin in {name for name, _, _ in COHORTS}:
            cohort = origin
        if cohort is None and case["cohort"] == "openai":
            cohort = "openai_imported"
        if cohort is None and case["cohort"] == "ollama":
            cohort = "ollama_imported" if case["id"] in imported_ids else "ollama_low_batch32" if origin == "ollama" else "unknown"
        case["cohort"] = cohort or "unknown"
    value["cohorts"] = {name: dict(answers=sum(case["has_answer"] and case["cohort"] == name for case in value["cases"]),
        judgments=sum(case["has_judgment"] and case["cohort"] == name for case in value["cases"]))
        for name in [row[0] for row in COHORTS] + ["unknown"]}
    value["local_usage"] = local_usage(out, reader)
    historical_reader = base.Reader(out)
    value["historical_api_usage"] = base.api_usage(out / "imported-api", historical_reader)
    value["historical_api_usage"]["unclosed_historical_intents"] = value["historical_api_usage"].pop("active_started")
    value["read_errors"].extend(reader.errors + historical_reader.errors)
    old_prefix = '../../' + quote(FROZEN.name, safe="") + '/'
    new_prefix = relative_link(FROZEN, out).rstrip('/') + '/'
    value["improvements"] = value["improvements"].replace('href="' + old_prefix, 'href="' + new_prefix)
    value["frozen_report_link"] = relative_link(FROZEN / "reports/index.html", out)
    value["historical_api_report_link"] = relative_link(API_SOURCE / "reports/index.html", out)
    value.pop("usage", None)
    return value


def render(value):
    esc, choose, ratio, metrics = base.esc, base.choose, base.ratio, base.metrics
    score, local, historical = value["summary"], value["local_usage"], value["historical_api_usage"]
    ready = value["judgments"] > 0
    eligible = choose(score, "eligible_cases", "source_eligible")
    eligible = 751 if eligible is None else eligible
    active_sources = 561 if score.get("active_sources") is None else score["active_sources"]
    supplements = 130 if score.get("supplemental_condition_drafts") is None else score["supplemental_condition_drafts"]
    scores = metrics([
        ("보존·무결성 검사", "통과" if score.get("passed") is True else "확인 필요" if score.get("passed") is False else "검사 대기"),
        ("동결 활성 원문 / 평가용 보완 조건 초안", str(active_sources) + " / " + str(supplements)),
        ("원시 COMPLETE / 전체 960", ratio(choose(score, "raw_complete"), 960, ready)),
        ("본문 내용 대조 통과 / 전체 960", ratio(choose(score, "content_complete", "source_checked_content_complete_all960"), 960, ready)),
        ("상태 조건을 포함한 원래 strict / 전체 960", ratio(choose(score, "strict_complete", "strict_complete_all960"), 960, ready)),
        ("원시 COMPLETE / 근거 완비 문항", ratio(choose(score, "eligible_cases_metrics.raw_complete", "raw_complete_eligible"), eligible, ready)),
        ("본문 내용 대조 통과 / 근거 완비 문항", ratio(choose(score, "eligible_cases_metrics.content_complete", "source_checked_content_complete_eligible"), eligible, ready)),
        ("원래 strict / 근거 완비 문항", ratio(choose(score, "eligible_cases_metrics.strict_complete", "strict_complete_eligible"), eligible, ready)),
        ("실제 모델 채점 / 빈 답변 코드 판정", str(value["model_graded_answers"]) + " / " + str(value["deterministic_empty_answer_grades"]) if ready else "채점 대기"),
    ])
    cards, cohort_rows = [], []
    by_generator = score.get("per_generator") or {}
    for name, label, expected in COHORTS:
        observed = value["cohorts"][name]
        cards.append('<div class="card">' + esc(label) + '<strong>' + str(observed["answers"]) + ' / ' + str(expected) + '</strong></div>')
        row = by_generator.get(name, {})
        cohort_rows.append('<tr>' + ''.join('<td>' + esc(item) + '</td>' for item in (label, observed["answers"], observed["judgments"],
            ratio(row.get("raw_complete"), observed["answers"], ready), ratio(row.get("content_complete"), observed["answers"], ready),
            ratio(row.get("strict_complete"), observed["answers"], ready))) + '</tr>')
    local_rows = [("이번 재개 실행의 새 OpenAI 요청 기록", local["new_openai_request_records"]),
        ("새 로컬 요청 시도 기록", local["request_records"]), ("사용량 미확인 / 시작 상태", str(local["unknown_usage_records"]) + ' / ' + str(local["active_started"])),
        ("receipt 내용 충돌", len(local["conflicts"]))]
    for key, label in (("prompt_eval_count", "실제 prompt_eval 입력 토큰"), ("eval_count", "실제 생성 토큰"), ("preflight_input_tokens", "요청 전 토큰 점검 · 실제 소비와 별도")):
        field = local["fields"][key]
        local_rows.append((label + " · 확인 합계 / 미확인 기록", str(field["known_sum"]) + ' / ' + str(field["unknown_records"]) if local["request_records"] else "요청 기록 대기"))
    receipt_rows = ''.join('<tr>' + ''.join('<td>' + esc(row.get(key)) + '</td>' for key in
        ("id", "phase", "status", "serving_profile", "num_batch", "num_gpu", "context_tokens", "wire_request_sha256")) + '</tr>' for row in local["records"])
    past_complete = historical["status_counts"].get("completed", 0)
    past_rows = metrics([("과거 API 요청 시도 기록", historical["request_records"]), ("과거 API 완료 기록", past_complete),
        ("과거 API 입력·출력 사용량 미확인", historical["unknown_usage_records"]),
        ("과거 API 확인 입력 / 출력 토큰", str(historical["fields"]["input_tokens"]["known_sum"]) + ' / ' + str(historical["fields"]["output_tokens"]["known_sum"]))])
    warnings = '<div class="boundary">읽지 못했거나 형식이 맞지 않는 파일 ' + str(len(value["read_errors"])) + '개가 있습니다. 해당 값은 미확인입니다.</div>' if value["read_errors"] else ""
    payload = json.dumps(dict(cases=value["cases"]), ensure_ascii=False, separators=(",", ":")).replace('&', '\\u0026').replace('<', '\\u003c').replace('>', '\\u003e')
    model = choose(value["generation"], "model") or "설정 확인 대기"
    return f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'"><title>K:LINK · Ollama 재개 960문항 평가</title><style>{base.CSS}</style></head><body>
<header><small>K:LINK / OLLAMA CONTINUATION</small><h1>Ollama로 960문항 평가 이어서 진행</h1><p>기존 Ollama 601개 + 보존 API 118개 + 새 Ollama 241개</p><p>{esc(value['state'])} · 모델 {esc(model)} · batch 32 · CPU · context 16,384 · Supabase HOLD</p></header><main>{warnings}
<div class="boundary">이미 저장한 719개 답변을 보존하고 남은 생성과 전체 채점을 Ollama로 이어가는 별도 실행입니다. 이번 재개의 새 OpenAI 요청 기록은 {local['new_openai_request_records']}개입니다. 과거 API 요청은 아래에 따로 보존합니다. 같은 2B 모델의 compact 본문 증거 채점은 자동 평가이며 사람의 독립 승인이나 KTCS 적용·현행성 확인이 아닙니다.</div>
<div class="cards">{''.join(cards)}<div class="card">전체 답변 / 채점 기록<strong>{value['answers']} / {value['judgments']} · 목표 960</strong></div></div>
<section><h2>원시 판정·본문 완전성·상태 조건 분리</h2>{scores}<p class="sub">strict는 answered 상태도 요구합니다. needs_review 초안은 본문 대조를 통과해도 strict에 포함되지 않으므로 strict 0을 본문 정확도 0으로 해석하지 않습니다. 진행 중 값은 저장된 기록 기준이며 전체·근거 완비 분모에 미채점 문항이 포함될 수 있습니다.</p><div class="links"><a href="../summary.json">평가 요약</a><a href="../imports.json">719개 보존 답변 인계 기록</a><a href="../generation-protocol.json">생성 설정</a><a href="../judge-protocol.json">채점 설정</a></div></section>
<section><h2>답변 생성 방식별 집계</h2><div style="overflow-x:auto"><table><thead><tr><th>생성 방식</th><th>답변 기록</th><th>채점 기록</th><th>원시 COMPLETE</th><th>본문 대조 통과</th><th>원래 strict</th></tr></thead><tbody>{''.join(cohort_rows)}</tbody></table></div><p class="sub">각 생성 방식의 실제 답변 기록 수를 분모로 표시합니다. 혼합 결과를 단일 생성 모델의 정확도로 해석하지 않습니다. 생성 방식 미확인 답변: {value['cohorts']['unknown']['answers']}개.</p></section>
<section><h2>새 로컬 실행과 사용량</h2>{metrics(local_rows)}<p class="sub">이 재개 실행의 receipt만 집계했습니다. 요청 전 토큰 점검과 실제 prompt_eval·생성 토큰은 별도입니다. 미확인 사용량을 0으로 가정하지 않으며 재시도는 요청 내용이 같아도 별도 ID로 보존합니다.</p><details><summary>요청별 상태·batch·wire 해시</summary><div style="overflow-x:auto"><table><thead><tr><th>ID</th><th>단계</th><th>상태</th><th>실행 프로필</th><th>batch</th><th>GPU</th><th>context</th><th>wire SHA-256</th></tr></thead><tbody>{receipt_rows}</tbody></table></div></details><p class="sub">스냅샷(UTC): {esc(local['snapshot_at'])}</p></section>
<section><h2>보존된 과거 API 사용 기록</h2>{past_rows}<p class="sub">API 중단 전 118개 완료 답변과 119번째 요청의 결과·사용량 미확인 기록을 보존하는 범위입니다. 위 수치는 과거 API receipt의 현재 관측입니다. 새 로컬 사용량과 섞어 소비나 금액을 계산하지 않습니다.</p><div class="links"><a href="{value['historical_api_report_link']}">과거 API 보고서</a><a href="{value['frozen_report_link']}">기존 Ollama 검토·사용량 보고서</a></div></section>
{value['improvements']}
<section><h2>문항별 실제 답변·인용·채점 근거</h2><div class="browser"><div><label for="query">문항 ID 또는 질문 검색</label><input id="query" placeholder="예: 휴가, 급여"><label for="cohort-filter">답변 생성 방식</label><select id="cohort-filter"><option value="">전체</option><option value="ollama_imported">기존 Ollama 답변</option><option value="openai_imported">보존 API 답변</option><option value="ollama_low_batch32">새 Ollama 답변</option><option value="unknown">생성 방식 미확인</option></select><p id="shown-count" class="sub"></p><nav id="case-list" aria-label="문항 목록"></nav></div><article id="case-detail"><p class="sub">기록 대기</p></article></div></section>
<footer>생성 시각(UTC): {esc(value['generated_at'])}. 새 보고서 생성 자체의 모델·API 호출은 0입니다. 외부 요청이나 자동 새로고침은 하지 않습니다.</footer></main><script id="report-data" type="application/json">{payload}</script><script>{base.JS}</script></body></html>'''


def build(out=DEFAULT):
    out = out.resolve()
    if out != DEFAULT.resolve():
        raise ValueError("NEW_OLLAMA_CONTINUATION_OUTPUT_ONLY")
    folder = out / "reports"
    if not folder.resolve().is_relative_to(out) or any(not (folder / name).resolve().is_relative_to(out)
            for name in ("index.html", "index.html.tmp", "build.json")):
        raise ValueError("REPORT_OUTPUT_OUTSIDE_CONTINUATION")
    value = collect(out)
    folder.mkdir(parents=True, exist_ok=True)
    target, temporary = folder / "index.html", folder / "index.html.tmp"
    temporary.write_text(render(value), encoding="utf-8")
    temporary.replace(target)
    result = dict(state=value["state"], answers=value["answers"], judgments=value["judgments"], expected=960,
        generator_cohorts=value["cohorts"], local_usage=value["local_usage"], historical_api_usage=value["historical_api_usage"],
        output=str(target), report_model_calls=0, report_network_calls=0, previous_outputs_written=False,
        human_approved=False, ktcs_applicable=None, supabase_ingestion="HOLD")
    (folder / "build.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT)
    args = parser.parse_args()
    result = build(args.out)
    print(json.dumps({key: result[key] for key in ("state", "answers", "judgments", "output")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
