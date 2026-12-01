"""Create the review ledger and report from saved verification, without LLM calls."""
from collections import Counter
from datetime import datetime,timezone
from html import escape
import hashlib,json,os,sys
from pathlib import Path
from urllib.request import urlopen
ROOT=Path(__file__).resolve().parents[1];WORKSPACE=ROOT.parent
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts'))
from server import hr_review_expansion as profile,hr_source_scope
from launch_hr_integrated import code_sha
OUT=profile.OUT;VERIFY=OUT/'verification'

def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def write(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def rows(path):return profile.previous.rows(path)
def sha(path):return profile.previous.file_sha(path)

REASONS={'SOURCE_RANGE_MAPPING_FAILED':'원문 위치 연결 미확정','ORIGINAL_BLOCK_UNMAPPED':'원본 문단 위치 미확정',
 'NATIVE_SOURCE_RECHECK_REQUIRED':'원본 파일의 문자·좌표 추가 확인 필요','ARTICLE_OR_FORM_BOUNDARY_UNRESOLVED':'조문·서식 경계 미확정',
 'APPENDIX_GLYPH_OR_DISCONTIGUOUS_RANGE':'부칙·미복원 글자·불연속 원문 포함','ARTICLE_TITLE_INCOMPLETE':'조문 제목 경계 미확정',
 'PARAGRAPH_ORDER_INCOMPLETE':'항 순서·누락 확인 필요','ARTICLE_BODY_MISSING':'조문 본문 누락',
 'NESTED_TABLE_READING_ORDER_UNRESOLVED':'표 셀의 읽기 순서 확인 필요','PDF_TEXT_ORDER_OR_COMPLETENESS_NOT_CONFIRMED':'PDF 읽기 순서·내용 완결성 미확정',
 'MIXED_TECHNICAL_ENFORCEMENT_NOT_HR_ANSWER_SCOPE':'기술업무·철거·법적 조치와 인사 내용 혼재','NON_HR_SCOPE_NOT_RELEASED':'인사 답변 범위 미확정',
 'ARTICLE_HEADING_MISMATCH':'조문 번호와 제목 경로 불일치'}

def preservation():
    prior=read(profile.previous.OUT/'verification/preservation-after.json')
    expected={WORKSPACE/name:value['expected'] for name,value in prior['checks'].items()}
    manifest=read(profile.DATA/'manifest.json')
    expected.update({WORKSPACE/name:value for name,value in manifest['inputs'].items()})
    expected.update({profile.DATA/name:value for name,value in manifest['package_files'].items()})
    expected[profile.DATA/'manifest.json']=profile.MANIFEST_SHA
    for name,value in read(VERIFY/'prior-caches-before.json').items():
        if value['exists']:expected[ROOT/'.demo-logs/unified/core-data'/name]=value['sha256']
    checks={}
    for path,wanted in expected.items():
        actual=sha(path) if path.is_file() else None
        checks[os.path.relpath(path,WORKSPACE)]=dict(expected=wanted,actual=actual,passed=wanted==actual)
    with urlopen('http://127.0.0.1:8870/api/unified/health',timeout=20) as r:health=json.load(r)
    live_matches=health['core']['live_code_sha256']==code_sha()
    changed=[name for name,r in checks.items() if not r['passed']]
    result=dict(verified_at=datetime.now(timezone.utc).isoformat(),passed=not changed and live_matches and health['ready'],
        files_checked=len(checks),changed_files=len(changed),changed_or_missing=changed,
        live_code_matches_disk=live_matches,scope='Source files, frozen 600/561 packages, former evaluation and caches. Intentional application changes excluded.',checks=checks)
    write(VERIFY/'preservation-after.json',result);write(VERIFY/'runtime-final.json',health)
    assert result['passed'],json.dumps({k:v for k,v in result.items() if k!='checks'})
    return result

def main():
    protected=preservation();audit=read(profile.DATA/'review-audit.json');counts=read(profile.DATA/'summary.json')
    http=read(VERIFY/'http-summary.json');assert http['cases']==11
    ui=read(VERIFY/'browser.json');active={r['id']:r for r in rows(profile.DATA/'active-sources.jsonl')}
    for r in ui['cases']:
        source=active[r['source_id']]
        compact=lambda s:__import__('re').sub(r'\s','',s)
        r['source_text_matches']=compact(r['source_text'])==compact(source['text'])
        r['matching_active_source_ids']=[sid for sid,s in active.items() if compact(s['text'])==compact(r['source_text'])]
        r['source_id_binding_verified']=r['matching_active_source_ids']==[source['id']]
        # AX reads are diffs and may say "no change". Bind the actual DOM text
        # to a unique canonical source; do not pretend that a diff is a full AX dump.
        r['verification_method']='ACTUAL_DOM_ORIGINAL_TEXT_MATCH_UNIQUE_CANONICAL_SOURCE_AND_HTTP_SOURCE_CHECK'
        r['passed']=r['source_text_matches'] and r['source_id_binding_verified'] and bool(r['answer_text'])
    ui['passed']=all(r['passed'] for r in ui['cases']);write(VERIFY/'browser-checked.json',ui);assert ui['passed']
    cases=[]
    for ref in read(VERIFY/'cases.json'):
        r=read(VERIFY/(ref['id']+'.json'));body=r['answer']['body']
        used={c['source_id'] for p in body.get('paragraphs',[]) for c in p.get('citations',[])}
        cases.append(dict(id=ref['id'],question=r['question'],status=body.get('status'),
            answer=[p['text'] for p in body.get('paragraphs',[])],missing=body.get('missing_information',[]),
            source_checks_passed=r['source_checks_passed'],source_ids=sorted(used),
            sources=[s for s in body.get('sources',[]) if s['id'] in used]))
    statuses=dict(Counter(c['status'] for c in cases))
    summary=dict(date='2026-11-19',counts=counts,http=http,answer_statuses=statuses,
        browser_cases=len(ui['cases']),browser_passed=ui['passed'],preservation_passed=protected['passed'],
        http_runtime_code_sha256=read(VERIFY/'runtime.json')['core']['live_code_sha256'],
        final_runtime_code_sha256=read(VERIFY/'runtime-final.json')['core']['live_code_sha256'],
        http_suite_preceded_topic_memory_fix=True,browser_suite_after_topic_memory_fix=True,
        tests=[dict(file='tests.log',passed=145),dict(file='preflight-tests.log',passed=92),dict(file='memory-tests.log',passed=86)],
        test_runs_overlap=True,full_accuracy_evaluation=False,independent_human_approval=False,
        memory_topic_failure_reproduced_and_fixed=True,model_changed=False,ollama_used=False,
        original_sources_modified=False,document_reembedding=0,new_document_embeddings=1)
    write(VERIFY/'summary.json',summary)
    esc=lambda x:escape(str(x))
    ledger=''
    for r in audit['records']:
        is_released=r['status']=='release';label='답변 연결' if is_released else '검토 유지'
        reason='문단·원문·조문 경계·적용 대상 확인' if is_released else ' / '.join(REASONS.get(s,s) for s in r['reasons'])
        ledger+='<tr data-status="'+r['status']+'"><td>'+label+'</td><td>'+esc(r['section'])+'</td><td>'+esc(reason)+'</td><td><code>'+esc(r['id'])+'</code></td></tr>'
    cards=''
    for c in cases:
        contents=''.join('<p>'+esc(s)+'</p>' for s in c['answer'])
        contents+='<p class="tag">원문 대조: '+esc(read(VERIFY/'source-comparison.json')['notes'][c['id']])+'</p>'
        contents+=''.join('<p class="notice">확인 필요: '+esc(s)+'</p>' for s in c['missing'])
        for s in c['sources']:contents+='<details><summary>'+esc(s['section'])+'</summary><pre>'+esc(s['text'])+'</pre><small>'+esc(s['id'])+'</small></details>'
        cards+='<details class="card"><summary>'+esc(c['id']+' · '+c['question'])+'</summary><p class="tag">'+esc(c['status'])+'</p>'+contents+'</details>'
    screenshots=''
    for c in ui['cases']:
        for kind,title in [('answer','답변'),('source','연결된 원문')]:
            p=ROOT/'output/playwright/hr-review-expansion-20261119'/(c['id']+'-'+kind+'.jpg');assert p.is_file()
            link=Path(os.path.relpath(p,OUT)).as_posix()
            screenshots+='<figure><a href="'+esc(link)+'"><img src="'+esc(link)+'" alt="'+esc(c['id']+' '+title)+'"></a><figcaption>'+esc(c['id']+' '+title)+'</figcaption></figure>'
    html='''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>검토 전용 인사 청크 256개 재검토 결과</title><style>
body{margin:0;background:#f6f8fb;color:#173048;font:16px/1.75 system-ui,sans-serif}main{max-width:1200px;margin:auto;padding:32px 24px}h1{font-size:30px}h2{margin-top:36px}a{color:#1164ad}.metrics,.screens{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px}.metric,.card,section{background:white;border:1px solid #d9e1e9;border-radius:12px;padding:20px;margin:12px 0}.metric strong{display:block;font-size:32px}summary{cursor:pointer;font-weight:600}.notice{background:#fff3d5;padding:10px}.tag{color:#536981}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f3f5f8;padding:14px}small{color:#596c80}input,select{font:inherit;padding:10px;margin:8px;border:1px solid #aebdca;border-radius:6px}input{width:450px;max-width:90%}table{table-layout:fixed;width:100%;border-collapse:collapse;font-size:14px;background:white}th{position:sticky;top:0;background:#e5edf5;text-align:left}td,th{padding:10px;border-bottom:1px solid #dce4ec;overflow-wrap:anywhere}th:nth-child(1){width:10%}th:nth-child(2){width:35%}th:nth-child(3){width:35%}th:nth-child(4){width:20%}.scroll{max-height:650px;overflow:auto}code{font-size:12px}.screens figure{margin:0}img{width:100%;border:1px solid #dae0e8;border-radius:6px}.muted{color:#576f85}</style><main>
<p class="muted">K:LINK · 2026-11-19 · 로컬 서비스 적용 기록</p><h1>검토 전용 인사 청크 256개 재검토</h1>
<p>원본 파일의 문단·문자·좌표, 조문 경계와 적용 대상을 확인해 답변 근거를 추가했습니다. 부칙 혼입·표 읽기 순서·누락 문제가 남은 자료는 검토 상태를 유지합니다.</p>
<p><a href="http://127.0.0.1:8870/hr/assistant">서비스 열기</a> · <a href="verification/summary.json">검증 결과</a> · <a href="data/review-audit.json">256개 원문 대조 기록</a> · <a href="data/connection-catalog.jsonl">전체 796개 연결 목록</a></p>
<div class="metrics"><div class="metric">이번에 답변 연결<strong>105개</strong>기존 보류 256개 중 원문·범위 확인</div><div class="metric">계속 검토 필요<strong>151개</strong>149개 검토 검색 · 2개 목록만 연결</div><div class="metric">서비스 전체 답변 근거<strong>600 → 705개</strong>인사 관련 645개 + 기존 기능용 60개</div></div>
<section><h2 style="margin-top:0">무엇이 달라졌나요?</h2><p>징계 항고·말소, 포상 절차, 사원증 재발급, 당직 후 휴무, 청원경찰 근무·징계, 사내 봉사활동 근태, 5직급 채용 등의 근거를 추가했습니다. 특정 대상의 조문은 해당 대상을 묻는 질문에만 검색하도록 제한합니다.</p><p>HWP는 원본 파일의 문단 레코드를 다시 읽어 본문과 대조했습니다. 본문에 실제 표가 없는 조문은 부모 문서에 붙은 표 경고와 구분했습니다. PDF는 원본 좌표의 문자와 대조하고, 연결 대상의 본문·완결성을 확인했습니다. 표 셀과 두 단의 내용이 섞인 조문은 제외했습니다. 개인정보 보류 자료는 승격하지 않았습니다.</p><p>기존 벡터 718개를 재사용하고, 기존 색인에서 빠졌던 당직 정의 조문 1개만 같은 BAAI/bge-m3 모델로 추가 임베딩했습니다. 기존 원문·자료 묶음·색인은 보존했습니다. 청크 준비에는 LLM을 호출하지 않았으며, 실제 질문의 의미 해석·자연어 답변·근거 대조에는 설정된 OpenAI 모델을 사용했습니다. Ollama는 사용하지 않았습니다.</p></section>
<h2>서비스 화면에서 확인한 결과</h2><p>사원증 재발급, 당직 후 휴무, 청원경찰 정직 질문을 채팅창에 직접 입력하고 답변 → 근거 및 출처 → 원문 열기를 확인했습니다.</p><div class="screens">'''+screenshots+'''</div>
<section><h2 style="margin-top:0">대화 중 발견한 문제도 수정했습니다</h2><p>사원증 질문 다음에 명확한 당직 질문을 넣었을 때, 기존 대화 분류가 당직을 새 업무 주제로 인식하지 못해 불필요하게 되물었습니다. 당직·징계·사원증·포상 등 연결된 업무의 주제 표현을 추가해, 현재 질문이 새 주제를 밝히면 이전 질문과 구분하도록 수정했습니다. 기존 실패 기록은 보존하고 같은 순서를 다시 시연했습니다.</p><p><a href="../..\\klink-hr-unified-20261110/output/playwright/hr-review-expansion-20261119/UI02-before-fix.jpg">수정 전 화면</a> · <a href="verification/browser-checked.json">수정 후 화면·원문 대조 기록</a></p></section>
<h2>실제 질문별 답변과 출처</h2><p>'''+str(http['cases'])+'건 입력, 출처 연결 검사 '+str(http['source_checks_passed'])+'/'+str(http['cases'])+'건 통과. 답변 상태: '+esc(statuses)+'''. 새 조문 원문 조회 105/105건, 비로그인 개인 DB 차단과 기존 계산 규칙 버전도 확인했습니다. 확인 불가 안내를 포함한 답변은 아래에 그대로 보존했습니다. 이는 기능 연결 검사이며 전체 정확도 평가나 독립된 사람 승인을 뜻하지 않습니다.</p>'''+cards+'''
<h2>256개 전체 판단 목록</h2><label>검색<input id="q" placeholder="예: 징계, 사원증, 누락, 청크 ID"></label><label>상태<select id="status"><option value="">전체</option><option value="release">답변 연결 105개</option><option value="hold">검토 유지 151개</option></select></label><p id="count"></p><div class="scroll"><table><thead><tr><th>결과</th><th>문서·조문</th><th>판단·보류 사유</th><th>청크 ID</th></tr></thead><tbody>'''+ledger+'''</tbody></table></div>
<h2>검사와 적용 범위</h2><section><p>코드 검사 145건, 준비 검사 보완 후 92건, 대화 분류 회귀 검사 86건이 각각 통과했습니다. 실행 간 중복이 있어 합산하지 않습니다. 기존 600개·561개 자료 묶음, 이전 평가 응답과 원문, 이전 캐시는 보존 검사를 통과했습니다.</p><p>현재는 한국전력 공개 대체자료와 기존 시연 DB 기준입니다. KTcs 적용·현행성·사람 승인과 실제 직원 시스템 연동은 확인 전이며 외부 DB 적재는 HOLD입니다. 나머지 151개는 원문 복원·표·조문 경계를 해결한 뒤 추가 연결해야 합니다.</p></section></main><script>
const query=document.querySelector('#q'),status=document.querySelector('#status'),rows=[...document.querySelectorAll('tbody tr')];function filter(){let n=0;for(const row of rows){const show=(!status.value||row.dataset.status===status.value)&&row.textContent.toLowerCase().includes(query.value.trim().toLowerCase());row.hidden=!show;if(show)n++;}document.querySelector('#count').textContent=n+' / '+rows.length+'개 표시';}query.addEventListener('input',filter);status.addEventListener('change',filter);filter();</script></html>'''
    html=html.replace('../..\\klink-hr-unified-20261110/','../../klink-hr-unified-20261110/')
    (OUT/'index.html').write_text(html,encoding='utf-8')
    print(json.dumps(dict(report=str(OUT/'index.html'),statuses=statuses,browser_passed=ui['passed'],preserved_files=protected['files_checked']),ensure_ascii=False))

if __name__=='__main__':main()
