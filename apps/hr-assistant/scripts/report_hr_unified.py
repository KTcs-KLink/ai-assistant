"""Publish local, evidence-backed integration results without changing inputs."""
from pathlib import Path
import html
import json
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT.parent/'outputs/klink_hr_unified_20261110'


def read(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {'status':'NOT_COMPLETED'}


def main():
    tests=ROOT/'.demo-logs/unified/regression-final.xml'
    test_summary={'status':'NOT_COMPLETED'}
    if tests.is_file():
        cases={}
        runs=0
        for path in (tests,ROOT/'.demo-logs/unified/final-status.xml'):
            if not path.is_file():continue
            runs+=1
            for case in ET.parse(path).getroot().findall('.//testcase'):
                cases[(case.get('classname'),case.get('name'))]=case
        test_summary=dict(tests=len(cases),failures=sum(c.find('failure') is not None for c in cases.values()),
            errors=sum(c.find('error') is not None for c in cases.values()),
            skipped=sum(c.find('skipped') is not None for c in cases.values()),
            verification_runs=runs,duplicate_cases_counted_once=True)
    final_retrieval=OUT/'evaluation/unified-v3-appraisal-fix/summary.json'
    if not final_retrieval.is_file():final_retrieval=OUT/'evaluation/unified-v3/summary.json'
    comparison=OUT/'evaluation/comparison-final.json'
    if not comparison.is_file():comparison=OUT/'evaluation/comparison.json'
    report=dict(as_of='2026-11-10',workspace=str(ROOT),url='http://127.0.0.1:8870/hr',
        company='KEPCO',ktcs_applicable=False,human_approved=False,supabase_ingestion='HOLD',
        data=read(OUT/'data-v3/summary.json'),golden=read(OUT/'golden-v3/summary.json'),
        retrieval=read(final_retrieval),retrieval_comparison=read(comparison),
        live_answers=read(OUT/'live-v3/summary.json'),browser=read(OUT/'verification/browser-ui.json'),
        live_appraisal_followup=read(OUT/'live-v3-appraisal-followup/summary.json'),
        final_source_status=read(OUT/'review/summary.json'),
        ready_session=read(OUT/'verification/browser-ready-session.json'),
        browser_live=read(OUT/'verification/browser-live-answer.json'),
        tests=test_summary,preservation=read(OUT/'verification/preservation-final.json'),
        secret_scan=read(OUT/'verification/secret-scan.json'))
    (OUT/'result-summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    def table(value):
        if not isinstance(value,dict):return '<pre>'+html.escape(str(value))+'</pre>'
        rows=[]
        labels={'active_sources':'현재 답변용 원문','candidate_sources':'보존한 확장 후보','scope_held_candidates':'업무 범위 검토 보류',
            'original_native_holds':'원문 구조 검토 보류','original_current_sources':'이전 앱 답변용 원문','newly_connected_to_current':'새로 연결한 원문',
            'removed_from_current':'검토 전용으로 전환한 기존 원문','human_approved':'사람 최종 승인','ktcs_applicable':'KTCS 적용 확인',
            'supabase_ingestion':'Supabase 적재','question_count':'질문 수','answered':'답변 제공','needs_review':'추가 확인 안내',
            'cases_with_mechanical_errors':'인용·조건·원문 연결 오류','answer_http_requests':'실제 질문 요청',
            'shared_eligible':'같은 조건으로 비교한 질문','baseline_shared_all5':'기존 필수 근거 검색 성공',
            'unified_shared_all5':'통합 후 필수 근거 검색 성공','new_embeddings':'새 문서 임베딩'}
        for key,item in value.items():
            if isinstance(item,(dict,list)) or key in {'input_paths','paths'}:continue
            rows.append('<tr><th>'+html.escape(labels.get(key,key))+'</th><td>'+html.escape(str(item))+'</td></tr>')
        return '<table>'+''.join(rows)+'</table>'
    sections=[('인사 자료 보완',report['data']),('전체 원문·최종 검토 큐',report['final_source_status']),('골든셋 보완',report['golden']),
        ('960문항 검색 비교',report['retrieval_comparison']),('새 실제 답변 검사',report['live_answers']),
        ('평정 검색 수정 후 실제 1건',report['live_appraisal_followup']),
        ('실제 화면 검사',report['browser']),('화면의 실제 GPT 답변',report['browser_live']),
        ('시작 준비 및 정상 접속 후속 검사',report['ready_session']),
        ('자동 검사',report['tests']),('자료 보존',report['preservation']),('비밀값 비노출 검사',report['secret_scan'])]
    content=''.join('<section><h2>'+title+'</h2>'+table(data)+'</section>' for title,data in sections)
    links='<nav><a href="golden-v3/comparison.html">문항별 골든셋·원문 비교</a><a href="live-v3/live-report.html">실제 답변·원문 대조</a><a href="data-v3/summary.json">자료 보완 집계</a><a href="evaluation/comparison.json">검색 비교 상세</a></nav>'
    page='''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>K:LINK 인사 통합 검증</title><style>body{font:16px/1.65 system-ui,sans-serif;color:#172333;background:#f4f6f8;margin:0}main{max-width:1080px;margin:auto;padding:36px 20px}header,section{background:white;border:1px solid #dde3e9;border-radius:14px;padding:24px;margin:16px 0}h1{font-size:28px;margin:0}h2{font-size:21px}p{max-width:84ch}nav{display:flex;gap:14px;flex-wrap:wrap;margin-top:18px}a{color:#075b72}table{border-collapse:collapse;width:100%;overflow-wrap:anywhere}th,td{padding:9px;text-align:left;border-bottom:1px solid #e4e9ee}th{font-weight:500;width:55%}small{color:#516375}</style><main><header><small>2026-11-10 · 로컬 검증 기록</small><h1>인사 자료·골든셋 보완과 챗봇 통합</h1><p>한 주소에서 실제 규정 질문·원문 확인·계산·문의·관리 기능을 사용합니다. 원본·벡터·골든셋·이전 평가 결과를 보존하며 Supabase 적재는 HOLD입니다.</p><p>한국전력 공개 참고자료입니다. 자동 검사와 같은 모델의 원문 대조는 독립적인 사람 승인, 규정 현행성 또는 KTCS 적용 승인이 아닙니다. 검색 검사와 최종 답변 의미 평가는 별도로 기록합니다.</p>'''+links+'</header>'+content+'</main></html>'
    (OUT/'index.html').write_text(page,encoding='utf-8')
    print(json.dumps({'report':str(OUT/'index.html'),'tests':test_summary},ensure_ascii=True))


if __name__=='__main__':main()
