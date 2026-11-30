"""Publish the bounded migration evidence and separate unresolved legal questions."""
from __future__ import annotations

import hashlib
import html
import json
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT.parent/'outputs/klink_saas_compatibility_20261122'

LEGAL=[
 dict(id='L01',topic='다우오피스 데모 이용계약',status='법률 검토 필요',
      finding='2026-07-29 개정 V2.8 제26조②에 이용자의 유사 솔루션 제작·판매 제한이 있다. 공개 공용 데모에서 이용계약이 성립했는지, 어떤 약관에 동의했는지, 조항의 적용·유효 범위는 확인되지 않았다.',
      action='관찰 당시 접속·동의 경위와 보존된 기록을 계약·지식재산 전문 변호사에게 검토받는다. 독자 코드 작성이나 화면 명칭 변경으로 이 문제가 해소됐다고 판단하지 않는다.',
      source='https://daouoffice.com/terms_v28.jsp'),
 dict(id='L02',topic='화면 표현·부정경쟁 관련 검토',status='법률 검토 필요',
      finding='신규 모듈의 코드·스타일과 로컬 자산을 점검했다. 다우오피스 도메인 호출, 화면 삽입, 로고·디자인 자산 참조는 발견되지 않았다. 보고 계획 화면을 K:LINK의 업무 목적·일정·담당자·열람 권한 순서로 정리했다. 이는 모든 보호 표현과의 비유사성을 입증하는 법적 감정은 아니다.',
      action='보존된 관찰 기록과 현재 화면을 비교해 창작적 배치·문구·이미지 및 성과 도용 관련 쟁점을 검토한다. 일반적인 순차 결재·임시저장 기능과 타사의 구체적 표현을 구분한다.',
      source='https://daouoffice.com/terms_v28.jsp'),
 dict(id='L03',topic='특허·상표·회사 지식재산권',status='법률 검토 필요',
      finding='특허 청구항 및 현재 권리 상태, K:LINK 상표와 KTcs 명칭·로고의 외부 판매 권한, 업무상 개발 결과의 권리 귀속은 조사·확정하지 않았다. 기존 빨간색 HR 화면은 유지했다.',
      action='판매 주체와 권리자를 확인하고 필요한 회사 승인을 확보한다. 독자 구현이라는 사실만으로 특허·상표 문제가 없다고 단정하지 않는다.',
      source='https://www.ktcs.co.kr/CI.do'),
 dict(id='L04',topic='공개 서식·기존 RAG 자료의 상업적 이용',status='권리·적용 범위 검토 필요',
      finding='사용 서식 3종은 국가공무원 복무규칙의 별지 1·3·6이며 원본 6파일과 해시를 보존했다. 주간보고는 자체 Mock 양식이다. 허락 조건이 있는 기업마당 양식은 계속 미수집·미포함이다. 공개 열람이나 검색 승인 상태는 모든 자료의 상업적 재배포 허락 또는 KTcs 적용 승인을 뜻하지 않는다.',
      action='저작권법 제7조의 법령·규칙 보호 제외와 개별 별지서식의 관계를 확인한다. KEPCO·KTis 등 기존 RAG 자료는 출처 회사·첨부 저작물·이용 조건별로 별도 확인한다.',
      source='https://www.law.go.kr/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1029423769'),
 dict(id='L05',topic='보존된 원본 PDF 안의 기존 글꼴',status='원본 문서 이용 조건 확인',
      finding='새로 기입·생성하는 한글은 OFL 나눔고딕으로 교체했다. 원본 서식 자체에 들어 있는 Dotum·DotumChe 글꼴 리소스는 원본 보존 때문에 남아 있다. 해당 TTF 파일을 추출하거나 서버 글꼴로 배포하지 않았다. CSS의 시스템 글꼴 이름 참조도 글꼴 파일 재배포와 구별된다.',
      action='원본 PDF의 문서 내 글꼴 포함·배포 조건을 확인한다. 원본 다운로드를 보존하면서 법적 근거 없이 원본까지 모든 글꼴을 OFL로 교체했다고 표시하지 않는다.',
      source='https://learn.microsoft.com/en-us/typography/fonts/font-faq'),
 dict(id='L06',topic='실제 HR 데이터를 다루는 SaaS 계약·개인정보',status='출시 전 법률·운영 검토 필요',
      finding='이번 검증은 가상 직원과 로컬 시연 기록이다. 실제 회사 인증·조직 권한, 고객사별 데이터 분리, 처리 위탁·보관·삭제 및 국외 처리 조건을 검증하지 않았다. 클릭 승인을 법적 전자서명·실제 회사의 승인으로 표시하지 않는다.',
      action='실제 데이터 처리와 SaaS 출시 전에 계약·개인정보 처리 구조 및 접근권한을 검토한다. 실제 DB 적재 HOLD를 유지한다.',
      source=None),
]


def read(name):return json.loads((OUT/name).read_text(encoding='utf-8'))
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def esc(value):return html.escape(str(value))


def main():
    runtime=read('pdf-runtime-verification.json');live=read('live-api-verification.json');browser=read('browser-verification.json')
    before=read('preservation-before.json')['files']
    changed=[name for name,digest in before.items() if not (ROOT/name).is_file() or sha(ROOT/name)!=digest]
    ui=[name for name in before if name.startswith('web/src/hr/') and '/business/' not in name]
    logic=[name for name in before if name.startswith('server/hr_') and name not in ['server/hr_work_api.py','server/hr_work_media.py']]
    originals=[name for name in before if name.startswith('operations/business_data/')]
    cache=read('cache-after-test-isolation.json')
    preservation=dict(baseline_files=len(before),changed_existing_files=changed,
                      protected_hr_ui_files=len(ui),hr_ui_unchanged=all(name not in changed for name in ui),
                      protected_hr_logic_files=len(logic),hr_logic_unchanged=all(name not in changed for name in logic),
                      source_inventory_and_originals_unchanged=all(name not in changed for name in originals),
                      original_pdf_hwp_files_preserved=6,
                      development_faq_cache_touched_before_test_isolation=True,
                      development_faq_cache_unchanged_after_isolated_rerun=sha(ROOT/cache['path'])==cache['sha256'])
    assert preservation['hr_ui_unchanged'] and preservation['hr_logic_unchanged'] and preservation['source_inventory_and_originals_unchanged']
    suites=ET.parse(OUT/'final-tests.xml').getroot().findall('testsuite')
    tests={key:sum(int(suite.attrib.get(key,0)) for suite in suites) for key in ['tests','failures','errors','skipped']}
    assert tests['tests']==171 and tests['failures']==tests['errors']==0
    (OUT/'legal-review-required.json').write_text(json.dumps(dict(checked_on='2026-11-22',legal_clearance=False,items=LEGAL),ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'preservation-after.json').write_text(json.dumps(preservation,ensure_ascii=False,indent=2),encoding='utf-8')
    result=dict(technical_pdf_migration_passed=runtime['technical_checks_passed'],tests=tests,preservation=preservation,
                live_api=live,browser=browser,commercial_release_approved=False,legal_review='REQUIRED',
                database_ingestion='HOLD',new_model_calls=0,new_embeddings=0,existing_corpus_reingested=False,
                scope='PDF/font replacement and bounded review of the report/approval reference implementation')
    (OUT/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    legal=''.join('<tr><td><strong>'+esc(row['id']+' · '+row['topic'])+'</strong><p class="badge legal">'+esc(row['status'])+'</p></td><td>'+esc(row['finding'])+'</td><td>'+esc(row['action'])+(f'<p><a href="{esc(row["source"])}">공식 근거</a></p>' if row['source'] else '')+'</td></tr>' for row in LEGAL)
    generated=read('generated-pdf-verification.json')
    pdfs=''.join(f'<article><h3>{esc(item["template"])}</h3><p>{item["pages"]}쪽 · 전체 입력값 확인 · <a href="pdf-samples/{item["template"]}.pdf">PDF</a></p><a href="pdf-samples/{item["images"][0]}"><img src="pdf-samples/{item["images"][0]}" alt="{esc(item["template"])} PDF 렌더"></a></article>' for item in generated)
    changes=''.join('<li><code>'+esc(name)+'</code></li>' for name in changed if not name.endswith('.sqlite3'))
    page='''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>K:LINK SaaS 준비 · PDF·폰트 교체 및 참고 구현 점검</title>
<style>:root{font:15px/1.8 system-ui,sans-serif;color:#30313c;background:#f6f6f8}*{box-sizing:border-box}body{margin:0}main{max-width:1240px;margin:auto;padding:42px 26px 80px}h1{font-size:32px;line-height:1.35;letter-spacing:-1px}h2{font-size:22px}h3{font-size:16px}.top{border-top:5px solid #ed2024;padding-top:22px}.eyebrow{color:#b91f32;font-size:12px;font-weight:700;letter-spacing:1px}.notice{padding:20px 24px;border-left:4px solid #b77a1e;background:#fff5df}.cards,.pdfs{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}.cards article,.pdfs article,section{padding:22px;background:white;border:1px solid #e3e3e9;border-radius:12px;margin:18px 0}.cards strong{display:block;font-size:29px;color:#a21e30}.cards p{margin:6px 0;font-size:13px}.badge{display:inline-block;padding:3px 9px;border-radius:5px;font-size:12px;background:#e8f4ee;color:#346c51}.legal{background:#fff0d5;color:#8b5d16}.muted,small{color:#747581}a{color:#a31c31;text-underline-offset:3px}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;min-width:750px}td,th{border-bottom:1px solid #e7e7ed;padding:15px;text-align:left;vertical-align:top}th{font-size:13px;background:#fafafa}td{font-size:13px}td:first-child{min-width:180px}li{margin:7px 0}code{font-size:12px;overflow-wrap:anywhere}img{width:100%;border:1px solid #e5e5eb}.screens{display:grid;grid-template-columns:repeat(2,1fr);gap:18px}.screens img{max-height:520px;object-fit:contain;object-position:top}.pdfs img{max-height:370px;object-fit:contain;object-position:top}.links{display:flex;flex-wrap:wrap;gap:12px}@media(max-width:760px){main{padding:25px 15px}.cards,.pdfs,.screens{grid-template-columns:1fr}h1{font-size:25px}section{padding:17px}}@media print{.scroll{overflow:visible}.screens img{max-height:400px}.notice{background:white}section{break-inside:avoid}}</style></head><body><main><header class="top"><span class="eyebrow">KTCS / K:LINK · 2026-11-22</span><h1>PDF·폰트 교체 완료<br>상용 출시에는 별도 권리·운영 검토가 남아 있습니다.</h1><p>Codex/코드가 구현·실행·원본 및 라이선스 검증을 담당했습니다. 이 작업에서 GPT API 호출·새 임베딩·원문 재적재는 실행하지 않았습니다.</p></header>
<div class="notice"><strong>현재 상태: 로컬 Mock 검증 완료 · 실제 DB 적재 HOLD · 법률 검토 미완료</strong><br>기술 검사 통과를 상업적 이용권, KTcs의 승인 또는 실제 회사의 결재 효력으로 해석하지 않습니다. 배포·상용 출시·PR 작성은 수행하지 않았습니다.</div>
<div class="cards"><article><strong>171건 통과</strong><p>격리된 환경에서 API·문서·기존 HR 회귀 검사</p></article><article><strong>PyMuPDF 없음</strong><p>서비스 전용 실행 환경과 서버·업무 모듈 실행 경로 확인</p></article><article><strong>HOLD 유지</strong><p>가상 직원·로컬 저장으로 검증, 실제 DB 적재 미실행</p></article></div>
<section><h2>구현에서 바꾼 부분</h2><div class="scroll"><table><thead><tr><th>항목</th><th>현재 구현</th><th>범위·조건</th></tr></thead><tbody>
<tr><td>PDF 읽기·합성</td><td>pypdf 7.1.1 · BSD-3-Clause<br>ReportLab 4.5.1 · BSD</td><td>업무 서식 생성, 첨부 검사, HR 문서 사전검토·PDF 업로드 추출·증명서 출력 교체</td></tr>
<tr><td>스캔 PDF 렌더</td><td>pypdfium2 5.15.2 · Apache-2.0/BSD-3-Clause 계열</td><td>PDFium 및 포함된 라이선스 원문 보관. 스레드 동시 호출을 잠금으로 직렬화. 실제 배포 OS·빌드가 달라지면 고지 수집기를 다시 실행해야 함.</td></tr>
<tr><td>새 한글 기입·생성</td><td>나눔고딕 원본 TTF · SIL OFL 1.1</td><td>공식 저장소의 고정 커밋에서 수집하고 파일·라이선스 해시 검증. Windows 글꼴 읽기와 묵시적 대체를 제거. 글꼴·고지 누락 시 생성 보류.</td></tr>
<tr><td>기존 HR 웹 글꼴</td><td>Pretendard · SIL OFL 1.1 유지</td><td>기존 UI와 글꼴 파일은 변경하지 않음. 시스템 글꼴 이름 참조는 해당 OS 파일을 복사·배포하는 기능이 아님.</td></tr>
<tr><td>보고 계획 화면</td><td>목적 → 양식·일정 → 작성 담당자 → 제출 후 열람 권한</td><td>K:LINK의 기존 빨간색 화면과 컴포넌트를 사용. 역할별 인원수와 열람 결과를 명시. 명칭 변경을 법률 문제 해결로 표현하지 않음.</td></tr>
<tr><td>이용 조건 고지</td><td>실제 설치된 PDF 관련 5개 패키지의 고지 42파일과 한글 폰트 2종 원문 보관</td><td><a href="http://127.0.0.1:8890/notices/pdf-runtime/index.html">실행 화면의 PDF·폰트 이용 조건</a> · 전체 제품 의존성에 대한 법률 감사 완료를 뜻하지 않음.</td></tr>
</tbody></table></div></section>
<section><h2>다우오피스 참고 구현 점검과 법률 검토 목록</h2><p>기존 관찰 기록을 바탕으로 자체 코드·화면·자산을 점검했습니다. 추가 데모 접근이나 타사 코드·디자인 파일 수집은 하지 않았습니다. 아래 항목은 코드 검사로 승인할 수 없습니다.</p><div class="scroll"><table><thead><tr><th>검토 항목</th><th>확인 사실과 한계</th><th>필요한 확인</th></tr></thead><tbody>'''+legal+'''</tbody></table></div></section>
<section><h2>보존·검증 결과</h2><ul>
<li>기존 HR 화면 파일 60개와 PDF 교체 대상 외 HR 로직 45개의 해시가 작업 시작 시점과 일치합니다. 출처 목록과 공개 PDF/HWP 원본 6파일도 보존했습니다.</li>
<li>서비스를 이 프로젝트 전용 새 실행 환경으로 다시 시작했습니다. 기존 주요 HR 패키지 버전을 고정하고, 서비스 실행 환경에 PyMuPDF가 없는 것을 확인했습니다. 다른 프로젝트와 공유하던 과거 환경은 삭제하거나 변경된 패키지를 제거하지 않았습니다.</li>
<li>가상 직원 문서 저장·첨부 원본 바이트 확인·작성 중 비공개·반려·수정·재상신·순차 승인·제출 당시 버전 2개 보존·승인본 PDF 생성이 실제 실행 서버에서 통과했습니다.</li>
<li>데스크톱 PDF 미리보기와 390px 모바일 화면을 확인했습니다. 모바일 문서 폭과 화면 폭은 모두 390px이며 가로 넘침이 없었습니다. 기존 승인 문서도 다시 열람했습니다.</li>
<li>업무 서식 4종과 HR 증명서를 생성해 전체 입력값과 전체 페이지의 한글·배치를 확인했습니다. 출장 서식은 별도 Poppler 렌더도 확인했습니다.</li>
<li>기존 테스트가 첫 실행에서 개발용 FAQ 빈도 캐시를 갱신한 사실을 발견했습니다. 해당 테스트와 재실행 환경을 임시 저장소로 격리했고, 격리 후 171건 재검사에서는 공용 캐시 해시가 유지됐습니다. 원래 캐시 값을 추정 복원하지 않았습니다.</li>
<li>브라우저 로그에는 규정 체험 계정의 기존 401/403 권한 응답과 서비스 재시작 중 연결 오류가 기록돼 있습니다. 무오류 콘솔로 보고하지 않습니다. 신규 업무 API와 고지문 경로는 정상 응답했습니다.</li>
</ul><div class="links"><a href="verification.json">종합 검증 JSON</a><a href="final-tests.xml">최종 171건 검사 기록</a><a href="pdf-runtime-verification.json">PDF·폰트 검사</a><a href="live-api-verification.json">실행 서버 흐름</a><a href="browser-verification.json">화면 검사</a><a href="preservation-after.json">보존 검사</a><a href="legal-review-required.json">법률 검토 목록</a></div></section>
<section><h2>화면 확인</h2><div class="screens"><article><h3>독자 보고 계획 화면</h3><a href="browser/saas-report-plan-desktop.png"><img src="browser/saas-report-plan-desktop.png" alt="보고 계획 설정"></a></article><article><h3>교체 후 실제 PDF 미리보기</h3><a href="browser/saas-pdf-preview.png"><img src="browser/saas-pdf-preview.png" alt="PDF 미리보기"></a></article><article><h3>승인 기록과 첨부</h3><a href="browser/saas-approved-desktop.png"><img src="browser/saas-approved-desktop.png" alt="승인 기록"></a></article><article><h3>390px 모바일</h3><a href="browser/saas-approved-mobile.png"><img src="browser/saas-approved-mobile.png" alt="모바일 승인 문서"></a></article></div></section>
<section><h2>가상 데이터 PDF 검증본</h2><p>공개 원본을 유지한 기입본에는 원본의 기존 글꼴 리소스가 남습니다. 새 기입·기록·증명서의 한글 글꼴은 나눔고딕입니다. 서명·날인은 생성하지 않았습니다.</p><div class="pdfs">'''+pdfs+'''</div><p><a href="pdf-samples/live-approved-weekly.pdf">실행 서버에서 순차 승인한 가상 문서 PDF</a></p></section>
<section><h2>아직 구현·검토되지 않은 부분</h2><ul><li>실제 회사 인증·조직 권한·고객사별 데이터 분리와 SaaS 운영 보안, 개인정보 처리 계약 및 실제 승인·전자서명 연동</li><li>실제 DB 적재, 무인 회차 생성·알림, 일반 서식 편집기, 병렬·대결, 기입 HWP/DOCX 출력</li><li>PDF 추출기 변경 후 전체 과거 문서의 재파싱·재임베딩·검색 성능 및 답변 의미 재평가</li><li>과거 원문 감사 스크립트 2개(audit_hr_review_expansion.py, review_table_body_links.py)는 재현용으로 보존했으며 PyMuPDF 호출이 남아 있습니다. 서비스 실행 경로 및 새 환경의 의존성에 포함하지 않았습니다. 전체 작업 폴더를 그대로 SaaS 배포물로 사용하지 않습니다.</li><li>전체 제품의 모든 간접 의존성·자료·상표·특허에 대한 상용화 권리 감사와 사람의 최종 승인</li></ul></section>
<section><h2>변경 파일</h2><p>기존 변경 사항이 많은 작업 브랜치를 유지하고 이 요청에 필요한 부분만 수정했습니다. 새 PDF 공통 도구·폰트·라이선스 고지와 재현 가능한 검증 스크립트도 추가했습니다.</p><ul>'''+changes+'''</ul><p class="muted">이 보고서는 기능·출처·라이선스 조건 확인 기록입니다. 법률 의견서나 상용 출시 승인서가 아닙니다.</p></section></main></body></html>'''
    (OUT/'index.html').write_text(page,encoding='utf-8')
    print(json.dumps(dict(report=str(OUT/'index.html'),tests=tests,preservation=preservation),ensure_ascii=False,indent=2))


if __name__=='__main__':main()
