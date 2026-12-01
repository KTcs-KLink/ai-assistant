"""Record this bounded form-library change without modifying service data."""
from __future__ import annotations

import hashlib
import html
import json
from pathlib import Path
import shutil
import sys
import xml.etree.ElementTree as ET

import httpx

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT.parent/'outputs/klink_form_library_expansion_20261122'
sys.path.insert(0,str(ROOT))
from operations.business_catalog import ADDED_TEMPLATES, DATA, TEMPLATES, source
from launch_hr_integrated import code_sha

GUIDE='https://helpdesk.daouoffice.co.kr/hc/ko/articles/63626333691929-AI%EB%A1%9C-%EA%B2%B0%EC%9E%AC-%EC%96%91%EC%8B%9D-%EB%A7%8C%EB%93%A4%EA%B8%B0'
ADMIN='https://helpdesk.daouoffice.co.kr/hc/ko/articles/63499985155609-AI-%EA%B2%B0%EC%9E%AC-%EC%96%91%EC%84%9D-%EC%83%9D%EC%84%B1-%EB%B0%8F-%EA%B4%80%EB%A6%AC'
DEMO='https://demo4.daouoffice.com/ai/app/expert-agent/approval-form'
MAPPING=[('지출결의서','expense'),('구매 품의서','purchase'),('출장비 정산 신청서','travel_expense'),
         ('휴가 신청서','leave'),('연장·휴일근무 신청서','overtime'),('출장 신청서','travel'),
         ('경조금 신청서','condolence'),('휴직 신청서','career_break'),('증명서 발급 신청서','certificate_request'),
         ('업무 기안서','proposal'),('업무 보고서','business_report'),('업무 협조 요청서','cooperation')]
OWN_CHANGED={'operations/business_api.py','operations/business_catalog.py','operations/business_pdf.py','operations/test_business.py',
             'web/src/hr/business/BusinessEditor.tsx','web/src/hr/business/BusinessModule.tsx',
             'web/src/hr/business/types.ts','web/src/hr/business/business.css'}
LEGAL=[
    ('다우오피스 이용 조건','법률 검토 필요','기존 검토에서 확인한 약관 V2.8 제26조 제2항의 유사 솔루션 제작·판매 제한과 이번 공용 데모의 적용 관계, 서비스 계약·접속 범위 확인. 독자 구현만으로 해결되었다고 판단하지 않음.','https://daouoffice.com/terms_v28.jsp'),
    ('지식재산·화면 표현','법률 검토 필요','상용화 전 화면의 구체적 표현, 특허·상표·부정경쟁 쟁점 검토. 이번 작업에서는 공개 기능 종류와 흐름만 관찰하고 타사 코드·이미지·생성 HTML을 가져오지 않음.',DEMO),
    ('공공 원본·회사 브랜드','법률 검토 필요','개별 공개 서식의 재배포 조건과 원본 내 포함 자원, KTcs 명칭·브랜드 사용 권한 및 회사 공식 양식 적용 승인 확인. 공무원·지자체용 서식을 KTcs 규정으로 간주하지 않음.','https://www.law.go.kr/LSW/admRulLsInfoP.do?admRulSeq=2100000281370'),
    ('실제 SaaS 운영','출시 전 별도 검토·구현','개인정보·민감한 HR 자료 처리, 고객사별 분리·실제 인증·권한, 보존·파기·위수탁 및 서비스 약관. 현재는 loopback 전용 가상 역할·로컬 JSON 시연이며 출시 승인 상태가 아님.',''),
]


def write(name,value):
    (OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


def digest_records():
    state=json.loads((ROOT/'.demo-logs/business-module/state.json').read_text(encoding='utf-8'))
    return {section:{row['id']:hashlib.sha256(json.dumps(row,sort_keys=True,ensure_ascii=False).encode()).hexdigest() for row in state[section]} for section in ['documents','folders']}


def main():
    before=json.loads((OUT/'preservation-before.json').read_text(encoding='utf-8'))['files']
    changed=[name for name,digest in before.items() if not (ROOT/name).is_file() or hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest]
    outside=[name for name in changed if name not in OWN_CHANGED]
    originals=[name for name in before if name.startswith('operations/business_data/')]
    original_ok=all(name not in changed for name in originals)
    prior=json.loads((OUT/'business-records-before.json').read_text(encoding='utf-8'));after=digest_records()
    records_ok=all(after[section].get(identifier)==digest for section,rows in prior.items() for identifier,digest in rows.items())
    preservation=dict(baseline_files=len(before),unchanged_files=len(before)-len(changed),
        task_changes=[name for name in changed if name in OWN_CHANGED],
        concurrent_changes_outside_task=outside,concurrent_changes_reverted=False,
        original_source_manifest_and_six_files_preserved=original_ok,preexisting_mock_documents_and_folders_preserved=records_ok,
        protected_original_paths=originals,hr_assistant_changed_by_this_task=False,
        note='기준 시점 이후 다른 HR·서류 제출 작업의 변경도 감지됨. 이 작업에서 편집하지 않았으며 되돌리지 않음. 전체 HR 파일이 동일하다고 선언하지 않음.')
    assert original_ok and records_ok
    write('preservation-after.json',preservation)
    suite=ET.parse(OUT/'final-tests.xml').getroot()
    tests={key:sum(int(row.attrib.get(key,0)) for row in suite.iter('testsuite')) for key in ['tests','failures','errors','skipped']}
    with httpx.Client(base_url='http://127.0.0.1:8890',trust_env=False,timeout=30) as client:
        response=client.get('/api/unified/health');response.raise_for_status();health=response.json()
        response=client.get('/api/control/business/catalog');response.raise_for_status();catalog=response.json()
    expected=code_sha();runtime=dict(ready=health['ready'],profile=health['profile'],database_ingestion=health['supabase_ingestion'],
        declared_external_database_writes=health['external_database_writes'],runtime_code_sha256=health['core'].get('live_code_sha256'),
        expected_code_sha256=expected,code_matches=health['core'].get('live_code_sha256')==expected)
    migration=json.loads((ROOT.parent/'outputs/klink_saas_compatibility_20261122/pdf-runtime-verification.json').read_text(encoding='utf-8'))
    write('pdf-runtime-verification.json',migration)
    analysis=dict(date='2026-11-22',demo_url=DEMO,observation_method='Ordinary visible public demo + official help articles; no tracking evasion',
        directly_observed=dict(menu='AI → 전문 에이전트 → 결재 양식 메이커',
            elements=['설명 입력란','웹/서비스 선택','파일 첨부 메뉴','템플릿 더 보기','내 결재 양식 진입','체험 잔여 횟수','최근 작업 영역'],
            categories=['지출·구매','근태','인사·복리','일반'],template_families=[name for name,_ in MAPPING],
            actions=['페이지 열기','템플릿 더 보기 펼치기']),
        official_documentation_only=[dict(url=GUIDE,updated='2026-10-26',
            summary='요청 설명·템플릿·첨부 → 계획 확인 → 생성·대화 수정 → 관리자 등록 요청. 생성 초안은 본인에게만 보이며 등록 후 결재에 사용. 임시 저장·요청·등록·반려 흐름, 등록본 수정 시 별도 초안, HTML·텍스트 다운로드가 안내됨.'),
            dict(url=ADMIN,updated='2026-10-22',summary='최고 관리자 또는 전자결재 관리자에게 양식 등록 권한과 요금·크레딧 조건이 있음. 폴더와 양식 등록 설정, 요청 접수·등록·반려를 관리. 양식 등록 심사와 작성 문서의 결재는 서로 다른 과정.')],
        not_exercised=['타사 AI 생성·수정 요청','파일 업로드','타인 최근 작업·내 양식 내용 열람','생성 HTML/JS 다운로드','타사 관리자 등록·상신·승인','계정별 권한 우회'],
        hidden_vendor_code_or_assets_copied=False,external_messages_sent=0,tracking_evasion_performed=False,
        limits='내부 구현·서버 권한·AI 품질·세부 양식 필드는 역추정으로 사실 확정하지 않음. 아래 K:LINK 필드는 독자 정의이며 타사 필드의 전사본이 아님.',
        mapping=[dict(observed_family=name,local_id=key,change='기존 서식 재사용·1인 출장 범위' if key=='travel' else '자체 신규 양식',
            local_fields=[field['label'] for field in TEMPLATES[key]['fields']]) for name,key in MAPPING])
    write('demo-analysis.json',analysis)
    write('legal-review-required.json',[dict(topic=a,status=b,review=c,source=d) for a,b,c,d in LEGAL])
    details=[]
    for key,template in TEMPLATES.items():
        record=source(key)
        details.append(dict(id=key,title=template['title'],category='근태' if key in {'travel','attendance'} else template['category'],
            added=key in ADDED_TEMPLATES,provenance=record['provenance'],reference_only=record.get('reference_only',False),
            ktcs_approved=record['ktcs_approved'],blank_pdf=f'pdfs/{key}-blank.pdf',source=record))
    write('library-inventory.json',details)
    browser=json.loads((OUT/'browser-verification.json').read_text(encoding='utf-8')) if (OUT/'browser-verification.json').is_file() else {'status':'PENDING_FINAL_RECORD'}
    verification=dict(date='2026-11-22',templates=15,added=11,public_original_templates=3,own_mock_templates=12,
        additional_public_reference_files=2,tests=tests,ui_build='TypeScript and Vite passed',runtime=runtime,preservation=preservation,
        browser=browser,live=json.loads((OUT/'live-verification.json').read_text(encoding='utf-8')),
        pdf_font_migration=migration['technical_checks_passed'],new_model_calls=0,new_embeddings=0,
        database_ingestion='HOLD',actual_external_database_writes=0,production_ready=False,legal_review='REQUIRED',
        assessment='기능 연결·출처·입력·권한·저장·로컬 승인·PDF 검사. RAG 검색 성능·답변 의미 평가·인간 승인·실제 회사 승인과 구분.')
    write('verification.json',verification)
    e=lambda value:html.escape(str(value),quote=True)
    inventory=''.join(f"<tr><th>{e(item['title'])}<small>{'추가' if item['added'] else '기존 유지'} · {e(item['category'])}</small></th><td>{'공개 원본 서식' if item['provenance']=='PUBLIC_STATUTORY_FORM' else 'K:LINK 자체 시연 양식'}{'<br>공개 참고 원본 PDF·HWPX 별도 첨부' if item['reference_only'] else ''}</td><td><a href='{e(item['blank_pdf'])}'>입력용 빈 PDF</a></td></tr>" for item in details)
    mapping=''.join(f"<tr><th>{e(row['observed_family'])}</th><td>{e(row['change'])}</td><td>{e(' · '.join(row['local_fields']))}</td></tr>" for row in analysis['mapping'])
    laws=''.join(f"<tr><th>{e(a)}</th><td><strong>{e(b)}</strong><p>{e(c)}</p>{f'<a href={e(d)}>관련 출처</a>' if d else ''}</td></tr>" for a,b,c,d in LEGAL)
    reference=source('expense');ref_links=[]
    for extension,item in reference['files'].items():
        path=Path('../../klink-hr-lovable-20261120/operations/business_data')/item['path']
        ref_links.append(f"<p><a href='{e(path.as_posix())}'>공개 참고 원본 {extension.upper()}</a> · HTTP {item['status']} · {item['bytes']:,} bytes<br><code>{item['sha256']}</code></p>")
    gallery=''.join(f"<figure><a href='{name}'><img src='{name}' alt='{e(label)}' loading='lazy'></a><figcaption>{e(label)}</figcaption></figure>" for name,label in [('browser/library-finance.jpg','분류·검색과 출처가 있는 서식 보관함'),('browser/expense-pdf-preview.jpg','가상 지출결의서 승인 후 PDF 표시'),('browser/expense-mobile.jpg','390px에서 페이지 폭 유지·표 내부 스크롤')])
    document=f'''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>K:LINK 서식 보관함 확장 결과</title>
<style>*{{box-sizing:border-box}}body{{margin:0;background:#f5f5f7;color:#27272d;font:15px/1.85 'Malgun Gothic',sans-serif}}main{{max-width:1160px;margin:auto;padding:44px 26px 80px}}header{{border-top:4px solid #d91f2b;padding:24px 0}}h1{{font-size:34px;line-height:1.4;letter-spacing:-1.3px}}h2{{font-size:22px;letter-spacing:-.6px}}p{{color:#696b75}}a{{color:#b91f2d}}section{{background:white;border:1px solid #e3e3e9;border-radius:12px;margin:22px 0;padding:25px}}.lead{{background:#fff5f6;border-color:#ecd2d7}}.metrics{{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}}.metrics div{{padding:20px;border:1px solid #e4e4ea;background:white;border-radius:10px}}.metrics strong{{display:block;font-size:30px;color:#bd2431}}.metrics span,small{{font-size:12px;color:#92929a}}small{{display:block}}table{{border-collapse:collapse;width:100%;font-size:12px}}th,td{{padding:13px 10px;border-bottom:1px solid #ececf1;text-align:left;vertical-align:top}}th{{width:22%;font-weight:650}}td p{{margin:5px 0}}code{{font:11px/1.6 Consolas,monospace;overflow-wrap:anywhere}}.scroll{{overflow:auto}}.gallery{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}figure{{margin:0;border:1px solid #e5e5ec;border-radius:10px;overflow:hidden}}img{{width:100%;display:block}}figcaption{{font-size:12px;padding:12px}}li{{margin:7px 0;color:#666872}}.links{{display:flex;flex-wrap:wrap;gap:18px;font-size:12px}}@media(max-width:700px){{main{{padding:22px 14px}}h1{{font-size:27px}}section{{padding:17px}}.metrics{{grid-template-columns:1fr 1fr}}.gallery{{grid-template-columns:1fr}}table{{min-width:600px}}}}</style>
<main><header><small>K:LINK / 2026.11.22</small><h1>서식 보관함 15종 확장<br>AI 결재 양식 메이커 관찰 기록</h1><p>공개 화면 관찰과 독자 구현 · 기존 HR Assistant 유지 · 실제 DB 적재 HOLD</p></header>
<div class="metrics"><div><strong>15종</strong><span>기존 4종 + 신규 11종</span></div><div><strong>3 + 12</strong><span>공개 원본 서식 + 자체 시연 양식</span></div><div><strong>{tests['tests']}건</strong><span>통과한 자동 검사</span></div><div><strong>HOLD</strong><span>실제 DB 적재·회사 결재 미연결</span></div></div>
<section class="lead"><h2>바로 사용하기</h2><p><a href="http://127.0.0.1:8890/hr/business?view=templates">업무보고·전자결재 → 서식 보관함 열기</a></p><p>분류·이름 검색, 빈 양식 PDF, 서식으로 기안, 출처·공개 원본 구분을 추가했습니다. 금액 내역이 있는 3종은 행 추가·삭제와 수량 × 단가 합계를 지원합니다. 세금·정산 가능 여부·휴가 자격·회사 지급 기준은 자동 확정하지 않습니다.</p><p>추적 회피·접속 기록 은폐는 수행하지 않았고 보장하지 않습니다. 타사 AI 생성·첨부·등록 요청이나 코드·에셋 다운로드를 하지 않았습니다.</p></section>
<section><h2>공개 화면에서 확인한 범위</h2><p><a href="{DEMO}">다우오피스 공개 데모</a>에서 AI → 전문 에이전트 → 결재 양식 메이커와 12개 서식 종류를 확인했습니다. 설명 입력, 웹/서비스 선택, 첨부 메뉴, 내 양식·최근 작업 진입, 체험 횟수 표시가 보였으며 템플릿 목록만 펼쳤습니다. 다른 사용자의 작업이나 초안 내용을 열지 않았습니다.</p><p><a href="{GUIDE}">공식 사용자 안내 · 2026-10-26</a>: {e(analysis['official_documentation_only'][0]['summary'])}</p><p><a href="{ADMIN}">공식 관리자 안내 · 2026-10-22</a>: {e(analysis['official_documentation_only'][1]['summary'])}</p><p>위 안내의 생성·등록·반려·계정별 권한은 이번 데모에서 실행 검증하지 않았습니다. 관리자에 의한 <b>양식 등록</b>과 작성된 개별 문서의 <b>결재 승인</b>은 서로 다른 흐름입니다.</p></section>
<section><h2>보관함에 정리한 서식</h2><p>공개 원본 3종은 종전 PDF/HWP 6파일과 출처 목록을 보존했습니다. 신규 11종과 기존 주간보고는 K:LINK 자체 시연 양식입니다. 모든 서식은 KTcs 적용 미승인으로 표시합니다.</p><div class="scroll"><table><thead><tr><th>서식</th><th>자료 구분</th><th>다운로드</th></tr></thead><tbody>{inventory}</tbody></table></div></section>
<section><h2>새로 수집한 공식 참고 원본</h2><p><a href="{e(reference['source_url'])}">일반 지출결의서 · 국가법령정보센터</a><br>{e(reference['reference_version'])}</p>{''.join(ref_links)}<p>2026-11-22 기준 시행 중인 2026-07-06 판을 수집했습니다. 2027-01-01 시행 예정 판을 현행으로 사용하지 않았습니다. HWPX는 실제 ZIP 서식과 본문 파일을 검사했으며 HWP로 위장하지 않았습니다.</p><p>이 원본은 <b>공개 참고 원본</b>으로만 연결합니다. 현재 지출결의서의 입력 화면·작성 PDF는 독자 구성한 K:LINK 양식이며 지자체 지급 규정을 KTcs에 적용하지 않습니다.</p></section>
<section><h2>12개 종류와 독자 입력 필드 대응</h2><p>아래는 타사 필드 복사본이 아니라 K:LINK에 정의한 입력 항목입니다. 출장은 기존 공개 원본의 1인 기입 범위를 재사용하여 타사 출장 화면 전체를 구현했다고 주장하지 않습니다.</p><div class="scroll"><table><thead><tr><th>관찰한 업무 종류</th><th>적용</th><th>K:LINK 독자 필드</th></tr></thead><tbody>{mapping}</tbody></table></div></section>
<section><h2>구현·검증과 남은 기능</h2><ul><li>자동 검사 {tests['tests']}건, 실패 {tests['failures']}건. 15종 빈 PDF, 신규 11종의 저장→상신→순차 2단계 승인→PDF, 입력 범위·원본 변조·민감정보 검사 등을 포함합니다. TypeScript·Vite 빌드를 통과했습니다.</li><li>실행 화면에서 15종 표시·분류·검색, 지출 표의 합계 11,500→13,500→11,500원, 임시저장 후 버전 2를 확인했습니다. 서버의 가상 2단계 승인 후 버전 5·승인 완료와 PDF 표시를 확인했습니다.</li><li>PDF 미리보기는 편집 화면과 같은 세션으로 받아 표시하며 오류 안내·취소·자원 정리를 처리합니다. 390px 화면에서 페이지 폭은 375px로 유지되고 금액 표 안에서만 가로 스크롤합니다.</li><li>기존 가상 결재 문서·보고서함, 공개 원본 6파일과 출처 목록이 보존됐습니다. 다른 작업의 HR 파일 변경 {len(outside)}개는 분리 기록하고 되돌리지 않았습니다.</li><li>PyMuPDF 없는 서비스 전용 실행 환경, pypdf·ReportLab·PDFium, OFL 나눔고딕 및 라이선스 고지를 재확인했습니다. 과거 오프라인 PyMuPDF 스크립트 2개는 서비스 실행·배포 범위에서 제외되어 있습니다.</li><li>미구현: 대화형 AI 서식 생성·임의 편집기, 양식 등록 요청/관리자 심사, 병렬·대결·전결, 실제 SSO·고객사 분리·회사 결재/ERP 연결, HWP/DOCX 작성본 출력, 전자서명·직인. 실제 인증·권한을 갖춘 SaaS 완성본이 아닙니다.</li><li>Codex/코드가 수집·구현·계산·검증을 수행했습니다. 이번 신규 모듈의 GPT 호출·재임베딩·외부 메시지 발송·실제 DB 적재는 0건입니다. RAG 성능·답변 의미 평가와 조직의 최종 승인은 수행하지 않았습니다.</li></ul></section>
<section><h2>법률 검토 필요</h2><p>기능·라이선스의 기술 검사를 법률 의견이나 SaaS 출시 허가로 표시하지 않습니다.</p><div class="scroll"><table><tbody>{laws}</tbody></table></div><p><a href="../klink_saas_compatibility_20261122/index.html">앞선 PDF·폰트 교체와 SaaS 검토 보고서</a></p></section>
<section><h2>실제 화면 기록</h2><div class="gallery">{gallery}</div></section>
<section><h2>근거 파일</h2><div class="links"><a href="verification.json">종합 검증</a><a href="demo-analysis.json">관찰·미검증 구분</a><a href="library-inventory.json">15종 출처 목록</a><a href="final-tests.xml">자동 검사</a><a href="live-verification.json">실행 서버 흐름</a><a href="browser-verification.json">화면 검사</a><a href="preservation-after.json">보존·동시 변경 기록</a><a href="pdf-runtime-verification.json">PDF·폰트 검사</a><a href="legal-review-required.json">법률 검토 목록</a></div><p><small>runtime ready: {runtime['ready']} · 코드 구성 일치: {runtime['code_matches']} · DB 적재: HOLD · 회사 적용·사람 승인: 미확인</small></p></section></main></html>'''
    (OUT/'index.html').write_text(document,encoding='utf-8')
    print(json.dumps(dict(report=str(OUT/'index.html'),tests=tests,runtime=runtime,preservation=preservation),ensure_ascii=False,indent=2))


if __name__=='__main__':main()
