"""Build an offline report for the separate mixed Ollama/OpenAI HR evaluation.

Only whitelisted display fields enter HTML. This module never imports a provider,
reads credentials, sends a request, or writes to frozen/local experiment outputs.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import html
import importlib.util
import json
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT.parent / "outputs/klink_hr_api_20261113"
FROZEN = ROOT.parent / "outputs/klink_hr_ollama_20261111"
EXPECTED = 960


def esc(value):
    return html.escape("미확인" if value is None else str(value), quote=True)


def choose(value, *keys):
    for key in keys:
        current = value
        for part in key.split("."):
            current = current.get(part) if isinstance(current, dict) else None
        if current is not None:
            return current
    return None


class Reader:
    def __init__(self, out):
        self.roots = (out.resolve(), FROZEN.resolve())
        self.errors = []

    def raw(self, path):
        try:
            if not any(path.resolve().is_relative_to(root) for root in self.roots):
                raise ValueError("REPORT_INPUT_OUTSIDE_ALLOWED_ROOTS")
            return path.read_bytes()
        except (OSError, ValueError) as error:
            self.errors.append(dict(file=path.name, error=type(error).__name__))
            return None

    def read(self, path, default=None):
        if not path.is_file():
            return {} if default is None else default
        raw = self.raw(path)
        try:
            return json.loads(raw.decode("utf-8-sig")) if raw is not None else ({} if default is None else default)
        except (ValueError, UnicodeError) as error:
            self.errors.append(dict(file=path.name, error=type(error).__name__))
            return {} if default is None else default

    def rows(self, path):
        if not path.is_file():
            return []
        raw = self.raw(path)
        try:
            return [json.loads(line) for line in raw.decode("utf-8-sig").splitlines() if line.strip()] if raw else []
        except (ValueError, UnicodeError) as error:
            self.errors.append(dict(file=path.name, error=type(error).__name__))
            return []


def api_usage(out, reader):
    """Root receipts are terminal/current observations; started files are backups.

    An orphan immutable intent remains unknown. A backup never adds an API call.
    No raw request, response, or arbitrary provider field leaves this function.
    """
    groups = {}
    files = list((out / "receipts").glob("*.json")) + list((out / "receipts/started").glob("*.json"))
    for path in sorted(files):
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
        usage = row.get("usage") if isinstance(row.get("usage"), dict) else {}
        tokens = {}
        for name, nested in (("input_tokens", "input_tokens"), ("output_tokens", "output_tokens"),
                             ("cached_input_tokens", "input_tokens_details.cached_tokens"),
                             ("reasoning_tokens", "output_tokens_details.reasoning_tokens")):
            number = row.get(name)
            if type(number) is not int or number < 0:
                number = choose(usage, nested)
            tokens[name] = number if type(number) is int and number >= 0 else None
        item = dict(id=row["id"], phase=row.get("phase"), case_id=row.get("case_id"), status=row.get("status"),
                    request_attempted=row.get("request_attempted"), provider=row.get("provider"),
                    model=choose(row, "model_reported", "model_requested", "model"), tokens=tokens,
                    path=path.relative_to(out).as_posix(), sha256=hashlib.sha256(raw).hexdigest(),
                    started=path.parent.name == "started", request_sha256=row.get("request_sha256"))
        groups.setdefault(item["id"], []).append(item)
    records, conflicts = [], []
    backup_count = 0
    for identity, observations in sorted(groups.items()):
        terminal = [row for row in observations if not row["started"]]
        selected = terminal[0] if terminal else observations[0]
        backup_count += len(observations) - 1
        incompatible = len({row["sha256"] for row in terminal}) > 1
        if terminal:
            incompatible |= any(row["request_sha256"] != selected["request_sha256"] for row in observations)
        if incompatible:
            conflicts.append(identity)
            selected = dict(selected, status="conflict", tokens={key: None for key in selected["tokens"]})
        records.append({key: value for key, value in selected.items() if key not in {"sha256", "request_sha256", "started"}})
    attempted = [row for row in records if row["request_attempted"] is not False]
    token_fields = {}
    for name in ("input_tokens", "output_tokens", "cached_input_tokens", "reasoning_tokens"):
        known = [row["tokens"][name] for row in attempted if row["tokens"][name] is not None]
        token_fields[name] = dict(known_sum=sum(known), known_records=len(known), unknown_records=len(attempted) - len(known))
    return dict(request_records=len(attempted), unique_receipt_ids=len(groups), receipt_files=len(files),
                backup_observations=backup_count, conflicts=conflicts, fields=token_fields, records=records,
                unknown_usage_records=sum(any(row["tokens"][key] is None for key in ("input_tokens", "output_tokens")) for row in attempted),
                active_started=sum(row["status"] == "request_started" for row in attempted),
                status_counts=dict(Counter(row["status"] for row in attempted)), snapshot_at=datetime.now(timezone.utc).isoformat())


def frozen_section(reader):
    # Reuse only the old report's pure source/golden diagnostics, with links
    # rewritten to the frozen sibling directory. Never call its collect/build.
    helper_inputs = ("data/literal-repairs.jsonl", "data/baseline-structure-holds.jsonl", "data/newly-active-sources.jsonl",
                     "verification/frozen-golden-gap-audit-20261112.json")
    if any(not (FROZEN / name).resolve().is_relative_to(FROZEN.resolve()) for name in helper_inputs):
        reader.errors.append(dict(file="frozen-source-diagnostics", error="PATH_OUTSIDE_FROZEN_INPUTS"))
        return '<section><h2>기존 데이터·골든셋 보완 기록</h2><p>원본 폴더 경계를 확인하지 못해 미확인으로 남깁니다.</p></section>'
    spec = importlib.util.spec_from_file_location("hr_frozen_report_helpers", ROOT / "scripts/report_ollama_hr_run.py")
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    value = dict(improvements=helper.improvement_evidence(FROZEN), data=reader.read(FROZEN / "data/summary.json"),
                 preparation=reader.read(FROZEN / "data/preparation.json"), data_manifest=reader.read(FROZEN / "data/manifest.json"))
    reader.errors.extend(dict(file=Path(row["file"]).name, error=row["error"]) for row in helper.READ_ERRORS)
    return helper.improvements_section(value).replace('href="../', 'href="../../' + quote(FROZEN.name, safe="") + '/')


def collect(out=DEFAULT):
    out = out.resolve()
    reader = Reader(out)
    summary = reader.read(out / "summary.json")
    imports = reader.read(out / "imports.json")
    generation = reader.read(out / "generation-protocol.json")
    judging = reader.read(out / "judge-protocol.json")
    baseline = {row["case_id"]: row for row in reader.rows(FROZEN / "golden/baseline-golden.jsonl") if isinstance(row, dict) and row.get("case_id")}
    questions = {row["case_id"]: row.get("question") for row in reader.rows(FROZEN / "golden/generation-questions.jsonl") if isinstance(row, dict) and row.get("case_id")}
    answers, judgments = {}, {}
    for name, destination in (("answers", answers), ("judgments", judgments)):
        for path in sorted((out / name).glob("*.json")):
            row = reader.read(path)
            if isinstance(row, dict):
                destination[path.stem] = row
    cases = []
    for identity in sorted(set(baseline) | set(questions) | set(answers) | set(judgments)):
        answer, judged, original = answers.get(identity, {}), judgments.get(identity, {}), baseline.get(identity, {})
        response = answer.get("response") or {}
        judgment = judged.get("judgment") or {}
        sources = {row["id"]: row for row in response.get("sources", []) if isinstance(row, dict) and row.get("id")}
        paragraphs = []
        for paragraph in response.get("paragraphs", []):
            citations = []
            for citation in paragraph.get("citations", []):
                source = sources.get(citation.get("source_id"), {})
                citations.append(dict(source_id=citation.get("source_id"), quote=citation.get("quote"),
                                      title=source.get("title"), section=source.get("section"), version=source.get("version")))
            paragraphs.append(dict(text=paragraph.get("text"), citations=citations))
        provider = choose(response, "provider") or choose(answer, "generator_provider", "provider")
        cohort = "ollama" if str(provider).lower() == "ollama" else "openai" if str(provider).lower() == "openai" else "unknown"
        checks = {row.get("point_index"): row for row in judgment.get("point_checks", []) if isinstance(row, dict)}
        points = []
        for index, text in enumerate(original.get("answer_rubric", {}).get("required_points", [])):
            points.append(dict(index=index, text=text, **{key: checks.get(index, {}).get(key) for key in
                          ("result", "effective_result", "reason", "answer_quote", "answer_quote_verified")}))
        cases.append(dict(id=identity, question=questions.get(identity) or original.get("question") or answer.get("question") or "질문 기록 대기",
            cohort=cohort, model=response.get("model"), status=response.get("status", "pending"), validation=response.get("validation"),
            has_answer=identity in answers, has_judgment=identity in judgments, verdict=judgment.get("verdict", "pending"),
            strict_complete=choose(judged, "strict_complete"), content_complete=choose(judged, "source_checked_content_complete"),
            model_called=judged.get("model_called"), judge_integrity_hold=judgment.get("judge_integrity_hold"),
            paragraphs=paragraphs, missing_information=response.get("missing_information", []), points=points,
            prohibitions=[{key: row.get(key) for key in ("constraint_index", "violated", "reason")} for row in judgment.get("must_not_claim_checks", [])],
            answer_error=bool(answer.get("error")), judge_error=bool(judged.get("error"))))
    answer_count, judgment_count = len(answers), len(judgments)
    state = "채점 대기" if not judgment_count else "채점 진행 중"
    if answer_count == judgment_count == EXPECTED and (summary.get("full_960_complete") is True or summary.get("state") == "COMPLETED"):
        state = "960문항 처리 기록 수집 완료"
    elif summary.get("full_960_complete") is True or summary.get("state") == "COMPLETED":
        state = "집계와 개별 기록 불일치 · 확인 필요"
    usage = api_usage(out, reader)
    improvements = frozen_section(reader)
    cohorts = {name: dict(answers=sum(case["has_answer"] and case["cohort"] == name for case in cases),
                         judgments=sum(case["has_judgment"] and case["cohort"] == name for case in cases))
               for name in ("ollama", "openai", "unknown")}
    return dict(state=state, expected=EXPECTED, answers=answer_count, judgments=judgment_count,
                cases=cases, summary=summary, imports=imports, generation=generation, judging=judging,
                cohorts=cohorts, usage=usage, improvements=improvements, read_errors=reader.errors,
                model_graded_answers=sum(row.get("model_called") is True for row in judgments.values()),
                deterministic_empty_answer_grades=sum(row.get("model_called") is False for row in judgments.values()),
                generated_at=datetime.now(timezone.utc).isoformat(), human_approved=False,
                ktcs_applicable=None, supabase_ingestion="HOLD")


CSS = """
:root{--ink:#17323c;--muted:#607580;--line:#dce6eb;--teal:#087d7c}*{box-sizing:border-box}body{margin:0;background:#f2f6f8;color:var(--ink);font:15px/1.65 system-ui,'Malgun Gothic',sans-serif}header{padding:30px max(24px,calc((100vw - 1200px)/2));background:#123540;color:white}h1{font-size:30px;letter-spacing:-.04em;margin:5px 0}h2{font-size:22px;margin:0 0 16px}h3{font-size:17px;margin:20px 0 10px}main{max-width:1248px;margin:auto;padding:24px}section,.card,.boundary{background:white;border:1px solid var(--line);border-radius:14px;padding:22px;margin-bottom:20px}.boundary{background:#fff8e9;border-color:#e8d4a6}.sub,small{color:var(--muted)}header small{color:#b6e6e3}.cards,.columns{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.card strong{display:block;font-size:28px}.metrics{margin:0}.metrics>div{display:grid;grid-template-columns:minmax(0,2fr) minmax(100px,1fr);gap:12px;border-bottom:1px solid var(--line);padding:9px 0}dt{color:var(--muted)}dd{margin:0;overflow-wrap:anywhere}table{width:100%;border-collapse:collapse}th,td{text-align:left;border-bottom:1px solid var(--line);padding:10px;font-size:13px}th{white-space:nowrap}a{color:var(--teal);overflow-wrap:anywhere}.links{display:flex;gap:14px;flex-wrap:wrap;margin-top:14px}details{margin:14px 0}summary{cursor:pointer;font-weight:650}blockquote{margin:10px 0;padding:12px;border-left:3px solid var(--teal);background:#f0f8f7;white-space:pre-wrap;overflow-wrap:anywhere}.browser{display:grid;grid-template-columns:320px minmax(0,1fr);gap:24px}input,select,button{font:inherit}input,select{width:100%;padding:9px;border:1px solid var(--line);border-radius:8px;margin:5px 0 12px}#case-list{max-height:650px;overflow:auto}#case-list button{display:block;width:100%;text-align:left;border:1px solid var(--line);border-radius:8px;background:#fff;padding:12px;margin:8px 0;cursor:pointer}#case-list button.active{background:#e5f4f2;border-color:var(--teal)}#case-list small{display:block}.point{border-top:1px solid var(--line);padding:12px 0}.bodytext{white-space:pre-wrap;overflow-wrap:anywhere}.source-meta{font-size:13px;color:var(--muted);overflow-wrap:anywhere}footer{color:var(--muted);font-size:13px;padding:8px}@media(max-width:760px){.browser,.cards,.columns{grid-template-columns:1fr}main{padding:14px}header{padding:24px}h1{font-size:25px}#case-list{max-height:270px}}
"""

JS = """
const D=JSON.parse(document.getElementById('report-data').textContent),list=document.getElementById('case-list'),detail=document.getElementById('case-detail');
function el(tag,text,cls){const n=document.createElement(tag);if(text!==undefined&&text!==null)n.textContent=String(text);if(cls)n.className=cls;return n}
function label(v){return v===true?'충족':v===false?'미충족':'미확인'}
function show(id){const c=D.cases.find(x=>x.id===id);if(!c)return;detail.replaceChildren(el('small',c.id+' · '+c.cohort),el('h2',c.question));
detail.append(el('p','표시 상태: '+c.status+' · 판정: '+c.verdict+(c.strict_complete===null?'':' · 원래 strict: '+label(c.strict_complete)),'source-meta'));
if(c.validation)detail.append(el('p',c.validation,'source-meta'));if(c.answer_error||c.judge_error)detail.append(el('p','실행 오류 기록 포함'));
detail.append(el('h3','실제 표시 답변'));if(!c.paragraphs.length)detail.append(el('p',c.has_answer?'표시 본문이 없습니다.':'답변 처리 기록 대기','sub'));
for(const p of c.paragraphs){detail.append(el('p',p.text,'bodytext'));for(const s of p.citations){detail.append(el('p',(s.title||s.source_id||'출처')+' · '+(s.section||'')+' · '+(s.version||''),'source-meta'),el('blockquote',s.quote))}}
if(c.missing_information.length){detail.append(el('h3','추가 확인 사항'));for(const text of c.missing_information)detail.append(el('p',text,'bodytext'))}
detail.append(el('h3','원래 필수 기준과 본문 증거'));if(!c.has_judgment)detail.append(el('p','채점 대기','sub'));
for(const p of c.points){const box=el('div',null,'point');box.append(el('p',(p.index+1)+'. '+p.text),el('p',(p.effective_result||p.result||'채점 대기')+' · '+(p.reason||''),'sub'));if(p.answer_quote)box.append(el('p','답변 본문 구절 확인: '+label(p.answer_quote_verified),'sub'),el('blockquote',p.answer_quote));detail.append(box)}
const prohibitions=el('details');prohibitions.append(el('summary','금지 주장 검사'));for(const p of c.prohibitions)prohibitions.append(el('p','#'+(p.constraint_index+1)+' · '+(p.violated?'위반':'위반 기록 없음')+' · '+(p.reason||'')));detail.append(prohibitions);
if(c.has_judgment)detail.append(el('p',c.model_called===false?'빈 답변에 대한 결정적 코드 판정':c.model_called===true?'모델 자동 채점':'채점 실행 방식 미확인','source-meta'));
if(c.judge_integrity_hold)detail.append(el('p','채점 본문 증거 확인 보류','sub'));
for(const b of list.querySelectorAll('button'))b.classList.toggle('active',b.dataset.id===id);history.replaceState(null,'','#'+encodeURIComponent(id))}
function filter(){const q=document.getElementById('query').value.toLowerCase(),g=document.getElementById('cohort-filter').value;list.replaceChildren();const cases=D.cases.filter(c=>(c.id+' '+c.question).toLowerCase().includes(q)&&(!g||c.cohort===g));document.getElementById('shown-count').textContent=cases.length+' / '+D.cases.length+'문항';for(const c of cases){const b=el('button');b.type='button';b.dataset.id=c.id;b.append(el('small',c.id+' · '+c.cohort+' · '+c.status),el('strong',c.question));b.addEventListener('click',()=>show(c.id));list.append(b)}if(!cases.length)list.append(el('p','검색 결과 없음','sub'))}
document.getElementById('query').addEventListener('input',filter);document.getElementById('cohort-filter').addEventListener('change',filter);filter();let id='';try{id=decodeURIComponent(location.hash.slice(1))}catch{}if(D.cases.some(c=>c.id===id))show(id);else if(D.cases.length)show(D.cases[0].id);
"""


def metrics(rows):
    return '<dl class="metrics">' + ''.join('<div><dt>' + esc(label) + '</dt><dd>' + esc(value) + '</dd></div>' for label, value in rows) + '</dl>'


def ratio(number, denominator, ready):
    return (str(number) if number is not None else "미확인") + " / " + str(denominator) if ready else "채점 대기 / " + str(denominator)


def render(value):
    score, usage = value["summary"], value["usage"]
    ready = value["judgments"] > 0
    eligible = choose(score, "source_eligible", "eligible_questions", "eligible_cases")
    eligible = 751 if eligible is None else eligible
    raw = choose(score, "raw_complete", "raw_complete_all960", "raw_judgments.COMPLETE")
    body = choose(score, "source_checked_content_complete_all960", "body_content_complete_all960", "content_complete")
    strict = choose(score, "strict_complete_all960", "status_gated_strict_all960", "strict_complete")
    scores = metrics([
        ("보존·무결성 검사", "통과" if score.get("passed") is True else "확인 필요" if score.get("passed") is False else "검사 대기"),
        ("검사 실패 항목", len(score["failures"]) if isinstance(score.get("failures"), list) else None),
        ("모델 원시 COMPLETE / 전체 960", ratio(raw, 960, ready)),
        ("본문 내용 대조 통과 / 전체 960", ratio(body, 960, ready)),
        ("상태 조건을 포함한 원래 strict / 전체 960", ratio(strict, 960, ready)),
        ("모델 원시 COMPLETE / 근거 완비 문항", ratio(choose(score, "raw_complete_eligible", "eligible_cases_metrics.raw_complete"), eligible, ready)),
        ("본문 내용 대조 통과 / 근거 완비 문항", ratio(choose(score, "source_checked_content_complete_eligible", "body_content_complete_eligible", "eligible_cases_metrics.content_complete"), eligible, ready)),
        ("원래 strict / 근거 완비 문항", ratio(choose(score, "strict_complete_eligible", "eligible_cases_metrics.strict_complete"), eligible, ready)),
        ("실제 모델 채점 / 빈 답변 코드 판정", str(value["model_graded_answers"]) + " / " + str(value["deterministic_empty_answer_grades"]) if ready else "채점 대기"),
        ("답변 실행 오류 / 채점 오류", str(choose(score, "answer_execution_errors")) + " / " + str(choose(score, "judge_errors", "judgment_execution_errors"))),
    ])
    cohort_scores = choose(score, "generator_cohorts", "per_generator", "cohorts") or {}
    cohort_rows = []
    for name, label in (("ollama", "보존한 Ollama 답변"), ("openai", "새 OpenAI 답변"), ("unknown", "생성 방식 미확인")):
        observed = value["cohorts"][name]
        if name == "unknown" and not observed["answers"]:
            continue
        row = (cohort_scores.get(name) or cohort_scores.get("ollama_imported" if name == "ollama" else name) or {}) if isinstance(cohort_scores, dict) else {}
        cohort_rows.append('<tr>' + ''.join('<td>' + esc(item) + '</td>' for item in (
            label, observed["answers"], observed["judgments"],
            ratio(choose(row, "raw_complete", "raw_complete_all960"), observed["answers"], ready),
            ratio(choose(row, "source_checked_content_complete", "source_checked_content_complete_all960", "body_content_complete", "content_complete"), observed["answers"], ready),
            ratio(choose(row, "strict_complete", "strict_complete_all960"), observed["answers"], ready))) + '</tr>')
    token_rows = []
    for name, label in (("input_tokens", "입력 토큰"), ("output_tokens", "출력 토큰"), ("cached_input_tokens", "캐시된 입력 토큰"), ("reasoning_tokens", "추론 토큰")):
        field = usage["fields"][name]
        token_rows.append((label + " · 확인 합계 / 사용량 미확인 기록", str(field["known_sum"]) + " / " + str(field["unknown_records"]) if usage["request_records"] else "요청 기록 대기"))
    usage_metrics = metrics([("새 OpenAI 요청 시도 기록", usage["request_records"]),
        ("고유 receipt / 원본 시작 기록 사본", str(usage["unique_receipt_ids"]) + " / " + str(usage["backup_observations"])),
        ("입력·출력 사용량 미확인 / 시작 상태", str(usage["unknown_usage_records"]) + " / " + str(usage["active_started"])),
        ("내용 충돌 receipt ID", len(usage["conflicts"]))] + token_rows)
    usage_rows = ''.join('<tr>' + ''.join('<td>' + esc(row.get(key)) + '</td>' for key in ("id", "phase", "status", "case_id", "model")) + '</tr>' for row in usage["records"])
    warnings = '<div class="boundary">읽지 못했거나 형식이 맞지 않는 파일 ' + str(len(value["read_errors"])) + '개가 있습니다. 해당 값은 미확인입니다.</div>' if value["read_errors"] else ""
    payload = json.dumps(dict(cases=value["cases"]), ensure_ascii=False, separators=(",", ":")).replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    generation_model = choose(value["generation"], "model") or choose(score, "generation_model", "model") or "설정 확인 대기"
    judge_model = choose(value["judging"], "model") or choose(score, "judge_model") or "설정 확인 대기"
    return f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'"><title>K:LINK · 혼합 생성 960문항 평가</title><style>{CSS}</style></head><body>
<header><small>K:LINK / MIXED HR EVALUATION</small><h1>Ollama 601개 보존 + OpenAI 359개 추가 생성</h1><p>{esc(value['state'])} · 전체 960문항 완료 목표</p><p>추가 생성: {esc(generation_model)} · 채점: {esc(judge_model)} · Supabase HOLD</p></header>
<main>{warnings}<div class="boundary">한국전력 공개 대체자료의 별도 평가입니다. 사람의 독립 승인은 없으며 KTCS 적용·현행성은 확인되지 않았습니다. OpenAI 생성 답변은 같은 설정 모델로 채점합니다. Ollama 답변의 OpenAI 채점도 사람 승인이나 최종 정책 적용 승인에 해당하지 않습니다.</div>
<div class="cards"><div class="card">보존한 Ollama 답변 기록<strong>{value['cohorts']['ollama']['answers']} / 601</strong></div><div class="card">새 OpenAI 답변 기록<strong>{value['cohorts']['openai']['answers']} / 359</strong></div><div class="card">전체 답변 처리 기록<strong>{value['answers']} / 960</strong></div><div class="card">채점 처리 기록<strong>{value['judgments']} / 960</strong></div></div>
<section><h2>원시 판정·본문 완전성·상태 조건 분리</h2>{scores}<p class="sub">strict는 answered 상태도 요구합니다. needs_review 초안은 본문 대조를 통과해도 strict에 포함되지 않으므로 strict 0을 본문 정확도 0으로 해석하지 않습니다. 진행 중 값은 저장된 기록 기준이며 전체·근거 완비 분모에 미채점 문항이 포함될 수 있습니다. 자동채점은 독립된 사람의 정확도 검증이 아닙니다.</p><div class="links"><a href="../summary.json">평가 요약</a><a href="../imports.json">보존 답변 인계 기록</a><a href="../generation-protocol.json">생성 설정</a><a href="../judge-protocol.json">채점 설정</a></div></section>
<section><h2>생성 모델별 문항 집계</h2><div style="overflow-x:auto"><table><thead><tr><th>답변 생성 방식</th><th>답변 기록</th><th>채점 기록</th><th>원시 COMPLETE</th><th>본문 대조 통과</th><th>원래 strict</th></tr></thead><tbody>{''.join(cohort_rows)}</tbody></table></div><p class="sub">각 생성 방식의 실제 답변 기록 수를 분모로 표시합니다. 전체 혼합 결과를 단일 생성 모델의 정확도로 해석하지 않습니다.</p></section>
<section><h2>새 OpenAI 요청과 실제 사용량 기록</h2>{usage_metrics}<p class="sub">이 새 평가 폴더의 요청 기록만 집계했습니다. 입력·출력·캐시·추론 값은 API가 반환한 값이 있는 기록의 합계입니다. 캐시 토큰은 입력의 일부이고 추론 토큰은 출력의 일부이므로 다시 더하지 않습니다. 미확인 사용량을 0으로 가정하지 않습니다. 이 표는 청구 금액을 확정하지 않습니다.</p><details><summary>요청별 상태와 모델 확인</summary><div style="overflow-x:auto"><table><thead><tr><th>ID</th><th>단계</th><th>상태</th><th>문항</th><th>모델</th></tr></thead><tbody>{usage_rows}</tbody></table></div></details><p class="sub">사용량 스냅샷(UTC): {esc(usage['snapshot_at'])}</p><div class="links"><a href="../../{quote(FROZEN.name,safe='')}/reports/index.html">기존 Ollama 검토·토큰 사용량 기록</a></div><p class="sub">기존 로컬 검토 사용량과 새 API 사용량은 별도로 보존합니다.</p></section>
{value['improvements']}
<section><h2>문항별 실제 답변·인용·채점 근거</h2><div class="browser"><div><label for="query">문항 ID 또는 질문 검색</label><input id="query" placeholder="예: 휴가, 급여"><label for="cohort-filter">답변 생성 방식</label><select id="cohort-filter"><option value="">전체</option><option value="ollama">보존한 Ollama 답변</option><option value="openai">새 OpenAI 답변</option><option value="unknown">생성 방식 미확인</option></select><p id="shown-count" class="sub"></p><nav id="case-list" aria-label="문항 목록"></nav></div><article id="case-detail"><p class="sub">기록 대기</p></article></div></section>
<footer>생성 시각(UTC): {esc(value['generated_at'])}. 파일을 다시 생성할 때의 스냅샷이며 외부 요청이나 자동 새로고침은 하지 않습니다. 보고서 생성 자체의 모델 호출·네트워크 요청은 0입니다.</footer></main><script id="report-data" type="application/json">{payload}</script><script>{JS}</script></body></html>'''


def build(out=DEFAULT):
    out = out.resolve()
    if out != DEFAULT.resolve():
        raise ValueError("NEW_API_EXPERIMENT_OUTPUT_ONLY")
    value = collect(out)
    folder = out / "reports"
    if not folder.resolve().is_relative_to(out) or any(not (folder / name).resolve().is_relative_to(out)
            for name in ("index.html", "index.html.tmp", "build.json")):
        raise ValueError("REPORT_OUTPUT_OUTSIDE_NEW_API_EXPERIMENT")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "index.html"
    temporary = folder / "index.html.tmp"
    temporary.write_text(render(value), encoding="utf-8")
    temporary.replace(target)
    metadata = dict(state=value["state"], answers=value["answers"], judgments=value["judgments"],
                    expected=EXPECTED, generator_cohorts=value["cohorts"], api_usage=value["usage"], output=str(target),
                    report_model_calls=0, report_network_calls=0, previous_outputs_written=False,
                    human_approved=False, ktcs_applicable=None, supabase_ingestion="HOLD")
    (folder / "build.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT)
    args = parser.parse_args()
    result = build(args.out)
    print(json.dumps({key: result[key] for key in ("state", "answers", "judgments", "output")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
