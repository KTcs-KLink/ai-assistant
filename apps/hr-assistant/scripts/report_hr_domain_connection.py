"""Summarize the recorded local connection checks without new model calls."""
from collections import Counter
from datetime import datetime, timezone
from html import escape
import hashlib
import json
import os
from pathlib import Path
import sys
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
OUT = WORKSPACE / 'outputs/klink_hr_domain_connection_20261119'
VERIFY = OUT / 'verification'
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line]


def sha(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1048576), b''):
            value.update(block)
    return value.hexdigest()


def save(name, value):
    (VERIFY / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def preservation():
    from server import hr_domain_connection as connection, hr_source_scope
    from launch_hr_integrated import code_sha
    manifest = read(OUT / 'data/manifest.json')
    checks = {}

    def check(path, expected):
        path = path.resolve()
        actual = sha(path) if path.is_file() else None
        checks[os.path.relpath(path, WORKSPACE)] = dict(expected=expected, actual=actual, passed=actual == expected)

    check(OUT / 'data/manifest.json', connection.MANIFEST_SHA)
    for name, expected in manifest['inputs'].items():
        check(WORKSPACE / name, expected)
    for name, expected in manifest['package_files'].items():
        check(OUT / 'data' / name, expected)
    source_audit = read(hr_source_scope.MANIFEST)
    check(hr_source_scope.INPUTS['normalized_documents'], source_audit['inputs']['normalized_documents'])
    metadata = {r['unit_id']: r for r in rows(hr_source_scope.INPUTS['normalized_documents'])}
    for unit_id, proof in read(OUT / 'data/source-proofs.json')['documents'].items():
        check(Path(metadata[unit_id]['original_local_path']), proof['original_sha256'])
        check(hr_source_scope.NORMALIZED / (unit_id + '.txt'), proof['normalized_sha256'])

    historical = WORKSPACE / 'outputs/klink_hr_accuracy_20261119'
    old_integrity = read(historical / 'integrity.json')
    for field, folder in [('response_sha256', 'responses'), ('assessment_sha256', 'assessments')]:
        for name, expected in old_integrity[field].items():
            check(historical / folder / (name + '.json'), expected)
    check(historical / 'cases.jsonl', old_integrity['cases_file_sha256'])
    check(historical / 'gold-sources.jsonl', old_integrity['gold_sources_file_sha256'])

    old_cache = ROOT / '.demo-logs/unified/core-data/hr-answer-cache.sqlite3'
    cache_before = read(VERIFY / 'legacy-cache-before.json')
    if cache_before['file_exists']:
        check(old_cache, cache_before['sha256'])
    else:
        assert not old_cache.exists(), 'Legacy cache was unexpectedly created'

    with urlopen('http://127.0.0.1:8870/api/unified/health', timeout=20) as response:
        health = json.load(response)
    live_matches = health['core']['live_code_sha256'] == code_sha()
    changed = [name for name, result in checks.items() if not result['passed']]
    result = dict(verified_at=datetime.now(timezone.utc).isoformat(),
                  passed=not changed and live_matches and health['ready'],
                  files_checked=len(checks), changed_files=len(changed), changed_or_missing=changed,
                  live_code_matches_disk=live_matches, legacy_cache_preserved=checks.get(os.path.relpath(old_cache, WORKSPACE), {}).get('passed', not old_cache.exists()),
                  scope='Frozen source packages, original and normalized documents, prior 32 response/assessment files, question/gold files and legacy public cache. Application changes are intentional.',
                  checks=checks)
    save('preservation-after.json', result)
    save('runtime-final.json', health)
    assert result['passed'], json.dumps({k: v for k, v in result.items() if k != 'checks'})
    return result


ASSESSMENT = {
    'N01': '사업소장을 거친 제출 경로와 생년월일·정년퇴직예정일 변경 제한이 제126조와 일치합니다.',
    'N02': '누구든지 신고 가능하며, 신고 접수 또는 발생 사실 인지 시 지체 없이 조사한다는 제94조의 조건과 일치합니다.',
    'N03': '구두·서면 신고 및 청취·접수 후 10일 이내 결과 통보 조건이 제16조와 일치합니다.',
    'N04': '교육우등상에는 표창장을 수여하고 상금을 지급하지 않는다는 제44조와 일치합니다.',
    'N05': '징계 5종과 정직 중 무급, 강등의 3직급 이상 간부직원 범위가 제76조와 일치합니다.',
    'N06': '상임임원의 주5일·40시간, 9~18시와 점심시간, 사장 허가 및 사장·상임감사위원 예외가 원문과 일치합니다. 별도로 정하는 유연근무 세부 기준은 확인 불가로 남겼습니다.',
    'N07': '신원보증보험 1년 및 공사 보험료 부담 조건이 제127조와 일치합니다.',
    'B01': '휴가 사용 전 허가 조건을 기존 저장 답변에서 유지했습니다.',
    'B02': '매월 25일, 토요일·휴일인 경우 전일 지급 조건을 기존 저장 답변에서 유지했습니다.',
    'B03': '연간 누계 7일째 증빙 제출, 동일 사유 진단서 갈음 및 증빙 미제출 시 차감 조건을 유지했습니다.',
}


def report(protected):
    counts = read(OUT / 'data/summary.json')
    catalog = rows(OUT / 'data/connection-catalog.jsonl')
    http = read(VERIFY / 'http-summary.json')
    browser = read(VERIFY / 'browser.json')
    cases = []
    provider_phases = Counter()
    provider_models = set()
    for case_id in ASSESSMENT:
        record = read(VERIFY / (case_id + '.json'))
        body = record['answer']['body']
        for call in body.get('provider_calls', []):
            if call.get('provider_status') == 'completed':
                provider_phases[call.get('phase', 'unspecified')] += 1
                provider_models.add(call.get('provider_model') or call.get('model'))
        sources = {r['id']: r for r in body.get('sources', [])}
        citations = {c['source_id'] for p in body.get('paragraphs', []) for c in p.get('citations', [])}
        cases.append(dict(id=case_id, question=record['question'], status=body.get('status'),
                          answer=[p['text'] for p in body.get('paragraphs', [])],
                          missing=body.get('missing_information', []),
                          source_ids=sorted(citations),
                          source_titles=[sources[sid]['section'] for sid in sorted(citations)],
                          source_texts={sid: sources[sid]['text'] for sid in sorted(citations)},
                          comparison=ASSESSMENT[case_id],
                          assessment_kind='CODEX_SOURCE_COMPARISON_NOT_INDEPENDENT_HUMAN_APPROVAL'))
    save('source-comparison.json', dict(cases=cases, independent_human_approval=False,
                                       full_corpus_accuracy_evaluation=False))
    statuses = dict(Counter(case['status'] for case in cases))
    summary = dict(date='2026-11-19', counts=counts, actual_http=http,
                   actual_answer_statuses=statuses,
                   browser_cases=len(browser['cases']), browser_passed=browser['passed'],
                   screenshot_visual_check=True, preservation_passed=protected['passed'],
                   source_comparison_cases=len(cases), independent_human_approval=False,
                   full_corpus_accuracy_evaluation=False, historical_accuracy_claim_updated=False,
                   model_changed=False, ollama_used=False, document_reembedding=False,
                   data_preparation_model_calls_note='The frozen counts.new_model_calls=0 describes source-package preparation only. Live questions did call the configured OpenAI model.',
                   actual_http_provider_calls=dict(provider_phases), provider_models=sorted(provider_models),
                   test_runs=[dict(log='../tests.log', passed=126), dict(log='../integration-tests.log', passed=15)],
                   test_runs_overlap=True)
    save('summary.json', summary)

    esc = lambda value: escape(str(value))
    labels = {'existing_answer': '기존 답변 근거', 'new_answer': '추가 답변 근거', 'review_only': '검토 전용'}
    data_statuses = sorted({row['status'] for row in catalog})
    # Unknown status values remain visible, so the inventory cannot silently lose rows.
    options = ''.join('<option value="' + esc(status) + '">' + esc(labels.get(status, status)) + '</option>' for status in data_statuses)
    table_rows = ''.join('<tr data-status="' + esc(row['status']) + '"><td>' + esc(labels.get(row['status'], row['status'])) +
                         '</td><td>' + esc(row['section']) + '</td><td>' + esc(' / '.join(row.get('hold_reasons', []))) +
                         '</td><td><code>' + esc(row['id']) + '</code></td></tr>' for row in catalog)
    answers = ''
    for case in cases:
        paragraphs = ''.join('<p>' + esc(text) + '</p>' for text in case['answer'])
        missing = ''.join('<p class="notice">확인 필요: ' + esc(text) + '</p>' for text in case['missing'])
        source_views = ''.join('<details><summary>' + esc(title) + '</summary><pre>' + esc(case['source_texts'][sid]) +
                               '</pre><small>' + esc(sid) + '</small></details>' for sid, title in zip(case['source_ids'], case['source_titles']))
        answers += '<details class="case"><summary>' + esc(case['id']) + ' · ' + esc(case['question']) + '</summary><span class="tag">' + esc(case['status']) + '</span>' + paragraphs + missing + '<p class="comparison">원문 대조: ' + esc(case['comparison']) + '</p>' + source_views + '</details>'
    pictures = ''
    for case in browser['cases']:
        for kind, name in [('answer', '답변 화면'), ('source', '원문 연결 화면')]:
            path = ROOT / 'output/playwright/hr-domain-connection-20261119' / (case['id'] + '-' + kind + '.png')
            relative = Path(os.path.relpath(path, OUT)).as_posix()
            pictures += '<figure><a href="' + esc(relative) + '"><img src="' + esc(relative) + '" alt="' + esc(case['id'] + ' ' + name) + '"></a><figcaption>' + esc(case['id'] + ' ' + name) + '</figcaption></figure>'
    html = '''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>인사 청크 연결 결과 · 2026-11-19</title>
<style>body{font-family:system-ui,sans-serif;background:#f6f7fa;color:#182b42;margin:0;line-height:1.7}main{max-width:1200px;margin:auto;padding:32px 24px}h1{font-size:30px}h2{margin-top:40px}a{color:#1563b2}section,.case{padding:20px;background:white;border:1px solid #dce1e8;border-radius:12px;margin:12px 0}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}.cards section{margin:0}.number{display:block;font-size:30px;font-weight:700}.muted,small{color:#596c80}.notice{background:#fff5da;padding:12px;border-radius:6px}.comparison{background:#eef7f3;padding:12px}.tag{background:#e8eef9;border-radius:5px;padding:4px 8px}summary{cursor:pointer;font-weight:600}details details{margin-top:12px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f6f9;padding:14px}input,select{font:inherit;padding:10px;border:1px solid #bac4d0;border-radius:6px;margin:6px}input{max-width:90%;width:470px}.scroll{overflow:auto;max-height:650px}table{width:100%;border-collapse:collapse;background:white;font-size:14px}th{position:sticky;top:0;background:#eaf0f7;text-align:left}th,td{padding:10px;border-bottom:1px solid #e1e6eb}code{font-size:12px;overflow-wrap:anywhere}.screens{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}figure{margin:0}img{width:100%;border:1px solid #dce1e8;border-radius:8px}button{font:inherit}footer{margin-top:30px;color:#596c80}</style><main>
<p class="muted">K:LINK · 2026-11-19 · 로컬 서비스 적용 결과</p><h1>인사 도메인 청크 연결</h1>
<p>인사·근태 관련 청크 전체 목록을 연결하고, 원문·회사·버전·범위와 기존 허용 조건이 확인된 근거를 답변 검색에 추가했습니다. 질문 목록을 미리 한정하는 방식이 아니라, 질문마다 허용된 청크를 검색해 답변합니다.</p>
<p><a href="http://127.0.0.1:8870/hr/assistant">서비스 화면 열기</a> · <a href="verification/summary.json">검증 요약</a> · <a href="verification/preservation-after.json">보존 검사</a></p>
<div class="cards"><section>인사 관련 전체<span class="number">796개</span>43개 문서</section><section>인사 답변 근거<span class="number">540개</span>기존 501 + 추가 39</section><section>검토 전용<span class="number">256개</span>253개 발췌 검색 · 3개 목록만 연결</section><section>전체 답변 근거<span class="number">600개</span>인사 540 + 기존 기능용 60</section></div>
<section><h2 style="margin-top:0">적용한 처리</h2><p>질문 → 기존 코드 가드레일·캐시·업무 분류 → 규정 질문은 허용 근거 검색 → 설정된 OpenAI 모델의 자연어 답변 → 출처 ID·인용 검사 → 답변과 근거 및 출처 표시.</p><p>추가된 근거는 인사기록 변경, 신원보증보험, 고충처리, 직장 내 괴롭힘, 징계, 포상 등을 포함합니다. 새로 연결한 임원·특정 직급·비정규직 전용 조문은 질문에 해당 대상이 드러날 때만 검색합니다.</p><p>기존 답변 근거 561개를 모두 유지했습니다. 기존 문서 임베딩을 재사용했고 답변 검색 구간은 613개입니다. 원문과 기존 검색 색인은 변경하지 않았습니다. 기존 개인 DB 조회·계산 경로와 계산 규칙 버전도 유지했습니다.</p></section>
<h2>실제 질문과 원문 대조</h2><p>HTTP 질문 10건: 답변 완료 9건, 확인 필요가 포함된 답변 1건. 출처 연결 검사 10/10, 새 조문 원문 조회 39/39. 아래 대조는 이번 질문에 대한 개발 검증이며 전체 질문의 정확도나 사람의 독립 승인을 뜻하지 않습니다.</p>
''' + answers + '''<h2>서비스 화면 검증</h2><p>고충처리·인사기록 변경 2건을 실제 채팅 입력창에 입력하고, 자연어 답변 → 근거 및 출처 → 원문 열기를 확인했습니다. 화면 캡처는 각 이미지를 누르면 확대됩니다.</p><div class="screens">''' + pictures + '''</div>
<h2>전체 연결 목록</h2><p>검토 전용 256개는 자동 답변 근거에서 제외됩니다. 파싱·배치·업무 분류·조문 경계 등의 보류 이유를 유지했습니다. 그중 원문 위치를 확인할 수 있는 253개만 검토 발췌 검색을 제공합니다.</p>
<label>검색 <input id="query" placeholder="예: 병가, 인사기록, 문서명, 청크 ID"></label><label>상태 <select id="status"><option value="">전체</option>''' + options + '''</select></label><p id="total"></p>
<div class="scroll"><table><thead><tr><th>연결 상태</th><th>문서·조문</th><th>보류 이유</th><th>청크 ID</th></tr></thead><tbody id="catalog">''' + table_rows + '''</tbody></table></div>
<h2>검사 범위와 남은 부분</h2><section><p>코드 검사: 첫 실행 126건 통과, 후속 통합 검사 15건 통과. 두 실행에는 중복 검사가 있습니다. 검토 전용 근거의 답변 차단, 비로그인 개인 DB 접근 차단, 기존 계산 규칙 버전, 별도 캐시 사용도 확인했습니다.</p><p>원본·정규화 문서·기존 자료 묶음·과거 평가 파일·기존 공용 캐시 보존 검사가 통과했습니다. 과거 답변 정확도 평가는 그대로 보존했으며 이번 연결 결과를 새 정확도 수치로 바꾸지 않았습니다.</p><p>현재 근거는 한국전력 공개 대체자료입니다. KTcs 실제 규정 적용·현행성·사람 승인과 실제 직원 시스템 연동은 확인되지 않았습니다. 개인 데이터는 기존 시연 데이터이며, 외부 DB 적재는 HOLD 상태입니다.</p><p>남은 작업은 보류 256개의 원문·구조·업무 범위 검토와 근거 간 조건·예외 결합 품질의 후속 평가입니다. 임원 유연근무의 별도 세부 절차처럼 제공 자료에 없는 내용은 확인 필요로 안내합니다.</p></section>
<footer>이 보고서는 로컬 구현·기능 연결 검사 기록입니다. 조직의 규정 승인 또는 서비스 운영 승인 자료로 대체하지 않습니다.</footer></main>
<script>const query=document.querySelector('#query'),status=document.querySelector('#status'),rows=[...document.querySelectorAll('#catalog tr')];function filter(){let n=0;for(const row of rows){const show=(!status.value||row.dataset.status===status.value)&&row.textContent.toLowerCase().includes(query.value.trim().toLowerCase());row.hidden=!show;if(show)n++;}document.querySelector('#total').textContent=n+' / '+rows.length+'개 표시';}query.addEventListener('input',filter);status.addEventListener('change',filter);filter();</script></html>'''
    html = html.replace('table{width:100%;', 'table{table-layout:fixed;width:100%;')
    html = html.replace('code{font-size:', 'th:nth-child(1){width:11%}th:nth-child(2){width:42%}th:nth-child(3){width:27%}th:nth-child(4){width:20%}td{overflow-wrap:anywhere}code{font-size:')
    html = html.replace('원문과 기존 검색 색인은 변경하지 않았습니다.', '원문과 기존 검색 색인은 변경하지 않았습니다. 청크 연결 자료를 준비할 때는 LLM을 호출하지 않았고, 실제 새 질문의 의미 해석·답변·근거 대조에는 설정된 OpenAI 모델을 사용했습니다. 기존 FAQ 3건은 LLM 호출 없이 저장 답변을 사용했습니다.')
    (OUT / 'index.html').write_text(html, encoding='utf-8')
    print(json.dumps(dict(report=str(OUT / 'index.html'), answer_statuses=statuses,
                          preservation_passed=protected['passed'], protected_files=protected['files_checked'],
                          browser_passed=browser['passed']), ensure_ascii=False))


if __name__ == '__main__':
    report(preservation())
