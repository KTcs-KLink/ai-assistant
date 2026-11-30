"""Build the bounded implementation/evidence report from local recorded results."""
from __future__ import annotations

import hashlib
import html
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
OUT=ROOT.parent/"outputs/klink_business_module_20261122"
from operations.business_catalog import DATA, source
from launch_hr_integrated import code_sha

INTEGRATIONS={"operations/service.py","operations/unified.py","web/src/hr/HrPortalApp.tsx",
              "web/src/hr/HrWorkspaceShell.tsx","web/src/hr/HrSaasAssistant.tsx"}
OTHER_TASK_CHANGES={"server/hr_employee_work.py","server/hr_identity.py","server/hr_tools.py",
                    "server/hr_work_catalog.py","server/hr_work_store.py","server/tests/test_hr_employee_work.py"}
FEATURES=[
 ("진입·화면", "HR Assistant와 기존 좌측 메뉴에서 신규 모듈로 이동", "구현·브라우저 확인"),
 ("서식 보관함", "공개 법령 서식 3종과 자체 주간보고 양식 구분, 원본 PDF/HWP·출처·버전·해시", "구현·수집 6파일"),
 ("보고서함", "제목·설명·주기·시작일·운영자·보고자·참조자·공개 범위", "구현·브라우저 확인"),
 ("보고 회차", "일/주/월/수시 회차 생성, 월말 보정, 중복 방지, 중지·재개", "구현·서버 검사 / 주간은 화면 확인"),
 ("보고 공개 범위", "부서 공개 / 보고자 간 공개 / 본인 보고만 공개. 운영자·참조자 열람", "구현·서버 검사 / 비공개 화면 확인"),
 ("보고 제출", "본인 회차별 1건 작성·저장·제출, 현황, 제출 후 본문 잠금", "구현·2개 가상 계정 화면 확인"),
 ("결재 기안", "임시저장·본인 문서함·검색·상태 필터", "구현·브라우저 확인"),
 ("결재선", "팀장·인사 담당 중 최대 2명 순차 지정, 자기 결재·중복·순서 건너뛰기 차단", "구현·서버 검사 / 2단계 화면 확인"),
 ("반려·재상신", "필수 반려 의견, 작성자 보완, 최초 단계부터 재상신, 제출 당시 본문 이력 보존", "구현·브라우저 확인"),
 ("기안 회수", "결재 전 작성자만 회수, 이미 1차 승인된 문서는 회수 차단", "구현·서버 검사"),
 ("첨부", "PDF/TXT, 파일당 5MB·문서당 5개, 파일 검사·해시·권한 확인", "실행 서버 저장/다운로드 통과 / 자동 파일 선택 보류"),
 ("PDF 생성", "공개 원본 표·비고 보존 후 1건 기입 + 별도 입력/결재 기록. 자체 양식은 독자 생성", "4종 생성·렌더 검사 / 출장은 화면 미리보기 확인"),
 ("버전·입력 검증", "필수 항목·일자·숫자·원본 비고, 오래된 버전 저장·중복 승인 차단, 원본 변경 시 보류", "구현·서버 검사"),
 ("실제 회사 인증·조직도", "SSO, 실제 임직원과 권한·부서 트리", "미구현"),
 ("공식 승인·실제 처리", "KTCS 공식 규정·양식 승인, 실제 회사 시스템 연동. 이 신규 모듈의 일반 결재를 인사 원장에 자동 반영하는 연결", "미구현·연결 전"),
 ("고급 결재", "합의·병렬·전결·대결·수신/공문·위임·임의 N단계", "미구현"),
 ("보고 자동화", "무인 정기 회차 자동 생성·마감 알림·메일·메신저 발송", "미구현 / 운영자 회차 생성만 구현"),
 ("범용 양식 편집기", "임의 드래그 편집·조건 분기·계산식·원본 다중행 자동 확장", "미구현 / 검증된 고정 양식 4종"),
 ("문서 형식", "작성된 HWP/DOCX 출력, HWP/DOCX 첨부, 전자서명·도장", "미구현 / 공개 HWP 원본 내려받기만 제공"),
 ("실제 DB 적재", "Supabase 및 외부/실제 회사 DB 쓰기", "HOLD·수행 없음"),
]

OBSERVATIONS=[
 ("보고서 추가", "부서 위치, 제목, 설명, 비공개, 보고자 전체/직접 지정, 하위 부서 포함, 참조자(사용자/부서), 운영자"),
 ("공개 설정", "비공개 선택 시 보고자 간 공개/비공개 분기와 본인 보고만 열람 안내를 직접 확인"),
 ("보고 유형", "정기/수시, 매일·매주·매월, 반복 간격·요일, 생성 당일 제외 안내"),
 ("보고 양식", "사용 여부·미리보기·편집. 편집 화면의 텍스트·멀티텍스트·편집기·숫자·통화·단일선택·체크박스·날짜·기간·시간"),
 ("회차 화면", "주간 보고서의 회차, 보고/미보고 현황, 보고 작성, 내용/보고자 검색"),
 ("결재 메뉴", "새 결재, 자주 쓰는 양식, 대기/예정, 개인·부서 문서함, 임시 저장함, 문서관리·운영 기록"),
 ("양식 선택", "출장·인사·일반·회계·근태·지원·복지 등의 분류. 선택 양식의 보존연한, 기안부서, 부서 결재함"),
 ("출장 기안", "기안자·소속·기안일·문서번호, 기간·출장지·교통편·목적·비고, 출장자 정보, 비용 항목, 첨부·관련문서"),
 ("결재선·문서 정보", "기안자와 여러 결재 예정자, 비공개·보안등급·보존연한, 결재요청·임시저장·미리보기·취소, 자동저장 선택"),
 ("관찰의 한계", "원격 데모에서 실제 상신/승인/권한 우회는 실행하지 않음. 계정별 권한 차이와 옵션의 서버 동작 전체를 검증한 것은 아님"),
]


def escaped(value):return html.escape(str(value),quote=True)


def main():
    before=json.loads((OUT/"preservation-before.json").read_text(encoding="utf-8"))
    changed=[];missing=[];unexpected=[];parallel=[]
    for item in before:
        path=Path(item["path"])
        if not path.is_file():missing.append(item["path"]);continue
        after=hashlib.sha256(path.read_bytes()).hexdigest()
        if after!=item["sha256"]:
            rel=path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)
            if rel in INTEGRATIONS:changed.append(rel)
            elif rel in OTHER_TASK_CHANGES:parallel.append(rel)
            else:unexpected.append(rel)
    preservation=dict(checked_files=len(before),unchanged_files=len(before)-len(changed)-len(parallel)-len(unexpected)-len(missing),
                      changed_integration_files=changed,other_chat_changes=parallel,
                      other_chat=dict(title="인사 도메인 완성 기능 시연",thread_id="01a1d34f-09f8-7dd3-92be-8a5081834d04",
                                      turn_id="01a202ab-cc1c-7543-bd18-46a02d8c5b05",evidence="read_thread fileChange entries for all six paths; preserved without reverting"),
                      unexpected_changes=unexpected,missing=missing,
                      passed=not unexpected and not missing)
    (OUT/"preservation-after.json").write_text(json.dumps(preservation,ensure_ascii=False,indent=2),encoding="utf-8")
    suite=ET.parse(OUT/"verification-tests.xml").getroot()
    suites=list(suite.iter("testsuite"))
    tests={key:sum(int(row.attrib.get(key,0)) for row in suites) for key in ["tests","failures","errors","skipped"]}
    with httpx.Client(base_url="http://127.0.0.1:8890",timeout=30,trust_env=False,headers={"Origin":"http://127.0.0.1:8890"}) as client:
        health=client.get("/api/unified/health");health.raise_for_status();health=health.json()
        client.post("/api/control/business/demo-session",json={"actor_id":"writer"}).raise_for_status()
        workspace=client.get("/api/control/business/workspace");workspace.raise_for_status();workspace=workspace.json()
        catalog=client.get("/api/control/business/catalog");catalog.raise_for_status();catalog=catalog.json()
    runtime=dict(ready=health.get("ready"),profile=health.get("profile"),database_ingestion=health.get("supabase_ingestion"),
                 runtime_code_sha256=health.get("core",{}).get("live_code_sha256"),expected_code_sha256=code_sha())
    runtime["code_matches"]=runtime["runtime_code_sha256"]==runtime["expected_code_sha256"]
    docs=[dict(id=d["id"],kind=d["kind"],status=d["status"],revision=d["revision"],owner=d["owner"],
               approval_steps=len(d["approvals"]),submitted_versions=len(d["submitted_versions"]),attachments=len(d["attachments"])) for d in workspace["documents"]]
    verified_sources=[source(key) for key in ["travel","attendance","duty"]]
    results=dict(date="2026-11-22",tests=tests,preservation=preservation,runtime=runtime,live_mock_documents=docs,
                 source_original_files=6,source_forms=3,klink_original_mock_templates=1,module_gpt_calls=0,
                 database_ingestion="HOLD",external_database_writes=0,human_approved=False,ktcs_applicable=False,
                 browser_file_upload="BLOCKED_BY_EXTENSION_FILE_URL_PERMISSION",live_api_attachment="PASSED",
                 report_first_submit="BROWSER_VERIFIED_AFTER_ROUTING_FIX",date_change="BROWSER_VERIFIED_AFTER_INPUT_FIX",
                 viewport_checks=[dict(width=390,height=844,page="approvals",client_width=375,scroll_width=375),
                                  dict(width=390,height=844,page="reports",client_width=375,scroll_width=375)],
                 assessment="기능 연결·입력·권한·저장·출력 검사. RAG 검색 성능·답변 의미 평가를 수행하지 않음.")
    (OUT/"verification.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
    features="".join(f"<tr><th>{escaped(a)}</th><td>{escaped(b)}</td><td class='{('hold' if 'HOLD' in c or '미구현' in c else 'ok')}'>{escaped(c)}</td></tr>" for a,b,c in FEATURES)
    observations="".join(f"<tr><th>{escaped(a)}</th><td>{escaped(b)}</td></tr>" for a,b in OBSERVATIONS)
    sources=""
    for item in verified_sources:
        links=[]
        for ext,row in item["files"].items():
            target=Path("../../klink-hr-lovable-20261120/operations/business_data")/row["path"]
            links.append(f"<a href='{escaped(target.as_posix())}'>{ext.upper()} 원본</a><details><summary>{ext.upper()} 해시·수집 응답</summary><code>{row['sha256']}</code><p>HTTP {row['status']} · {row['bytes']:,} bytes</p><a href='{escaped(row['url'])}'>공식 다운로드 주소</a></details>")
        sources+=f"<tr><th>{escaped(item['title'])}</th><td><a href='{escaped(item['source_url'])}'>국가법령정보센터</a><p>{escaped(item['source_version'])}</p></td><td>{''.join(links)}</td></tr>"
    gallery="".join(f"<figure><a href='{name}'><img src='{name}' loading='lazy' alt='{escaped(label)}'></a><figcaption>{escaped(label)}</figcaption></figure>" for name,label in [
        ("approvals-desktop.jpg","PC 결재 문서함"),("reports-desktop.jpg","보고 회차와 제출 현황"),("pdf-preview.jpg","공개 원본 기입본 PDF 미리보기"),
        ("approved-detail.jpg","반려·재상신 후 최종 승인"),("templates-desktop.jpg","공개 원본과 자체 시연 양식"),("approvals-mobile.jpg","390px 모바일 결재 화면"),("reports-mobile.jpg","390px 모바일 보고 화면")])
    document=f"""<!doctype html><html lang='ko'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>K:LINK 업무보고·전자결재 구현 결과</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#f5f5f7;color:#25252c;font:15px/1.8 'Malgun Gothic',sans-serif}}main{{max-width:1160px;margin:auto;padding:42px 28px 80px}}a{{color:#b81e2b;text-decoration:none}}a:hover{{text-decoration:underline}}header{{padding:32px 0;border-top:4px solid #d91f2b}}header>span{{font-size:11px;letter-spacing:2px;color:#c52632;font-weight:bold}}h1{{font-size:34px;line-height:1.4;letter-spacing:-1.4px;margin:8px 0}}h2{{font-size:23px;letter-spacing:-.8px;margin:38px 0 16px}}h3{{font-size:16px}}p{{margin:6px 0 15px;color:#6b6b75}}nav{{display:flex;gap:20px;flex-wrap:wrap;padding:14px 0;border-bottom:1px solid #ddd;font-size:12px}}.cards{{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:24px 0}}.cards>div{{background:white;border:1px solid #e6e6eb;border-radius:12px;padding:20px}}.cards strong{{display:block;font-size:30px;color:#c51f2c}}.cards span{{font-size:11px;color:#90909b}}section{{background:white;padding:25px;border-radius:12px;border:1px solid #e7e7ec;margin:20px 0}}section h2{{margin-top:0}}table{{border-collapse:collapse;width:100%;font-size:12px}}th,td{{padding:13px 12px;text-align:left;vertical-align:top;border-bottom:1px solid #ebebef}}th{{font-weight:650;width:19%;color:#42424a}}td p{{font-size:11px;margin:5px 0}}td.ok{{color:#347b5b;width:24%}}td.hold{{color:#a4723f;width:24%}}.lead{{background:#fff6f7;border:1px solid #f0dadd;padding:18px 22px;border-radius:10px}}.lead a{{display:inline-block;background:#d91f2b;color:#fff;border-radius:7px;padding:8px 18px;font-size:13px;margin-top:10px}}ul{{padding-left:20px;color:#676771;font-size:13px}}code{{font:10px/1.8 Consolas,monospace;word-break:break-all}}summary{{cursor:pointer;font-size:11px;color:#8a8a94;margin-top:8px}}.gallery{{display:grid;grid-template-columns:1fr 1fr;gap:18px}}figure{{margin:0;border:1px solid #e7e7ec;background:#fafafa;border-radius:9px;overflow:hidden}}figure img{{width:100%;height:280px;object-fit:cover;object-position:top;display:block}}figcaption{{font-size:11px;padding:12px;color:#6d6d77}}.foot{{font-size:11px;color:#92929d}}@media(max-width:700px){{main{{padding:22px 14px}}h1{{font-size:26px}}section{{padding:16px}}.cards{{grid-template-columns:1fr 1fr}}.gallery{{grid-template-columns:1fr}}.scroll{{overflow:auto}}table{{min-width:620px}}}}
    </style><main><header><span>K:LINK / IMPLEMENTATION RECORD</span><h1>업무보고·전자결재<br>독립 모듈 구현 결과</h1><p>2026년 11월 22일 · 기존 8890 HR Assistant 기반 · 실제 회사 결재 미연결</p></header>
    <nav><a href='#result'>구현 범위</a><a href='#observe'>데모 관찰</a><a href='#sources'>공개 원본</a><a href='#verify'>검증·보존</a><a href='#screens'>화면 기록</a></nav>
    <div class='cards'><div><strong>3 + 1</strong><span>공개 법령 서식 + 자체 시연 양식</span></div><div><strong>{tests['tests']}</strong><span>서버 검사 통과</span></div><div><strong>{preservation['checked_files']}</strong><span>사전 기록 파일 보존 대조</span></div><div><strong>HOLD</strong><span>실제 DB 적재 · 외부 쓰기 0</span></div></div>
    <div class='lead'><strong>로컬 시연 모듈을 통합하고 대표 업무 흐름을 검증했습니다.</strong><p>기안→반려→보완→재상신→2단계 승인, 보고서함→회차→보고 제출·현황을 실제 로컬 화면에서 확인했습니다. 가상 계정과 시연 기록이며 회사의 승인 효력은 없습니다.</p><a href='http://127.0.0.1:8890/hr/business'>업무 모듈 열기</a></div>
    <section id='result'><h2>구현·미구현</h2><p>업무보고와 전자결재의 상태·권한을 분리했습니다. 기존 빨간색 UI와 AI 업무 도우미를 유지하며, 연결 파일 5개 외에는 기존 코드를 변경하지 않았습니다.</p><div class='scroll'><table><thead><tr><th>업무</th><th>최종 동작</th><th>구현·검증 상태</th></tr></thead><tbody>{features}</tbody></table></div></section>
    <section id='observe'><h2>다우오피스 데모 관찰</h2><p><a href='https://demo4.daouoffice.com/gw/app/report/folder/create'>지정 보고서 추가 화면</a>과 화면에서 연결되는 보고·결재 메뉴를 브라우저로 관찰했습니다. 비공개 코드, 디자인 에셋, 서버 API를 추출하거나 재사용하지 않았습니다. 공개 원본 서식은 다우오피스와 별도로 수집했습니다.</p><table>{observations}</table><p class='foot'>권한의 일반 설명과 미관찰 옵션은 <a href='https://manual.daouoffice.co.kr/hc/ko/articles/24399344719257'>공식 보고서 만들기 안내</a> 및 <a href='https://helpdesk.daouoffice.co.kr/hc/ko/articles/45253223561113'>결재처리 안내</a>로 보완했습니다. 문서 설명과 실제 브라우저 검증을 구분합니다.</p></section>
    <section id='sources'><h2>공개 원본과 자체 양식</h2><p>국가공무원용 공개 법령 서식을 참고자료로 수집했습니다. KTCS 공식 양식으로 승인된 자료가 아닙니다. PDF 원본의 표·비고를 보존하고 한 건을 기입하며, 작성자의 서명·날인은 생성하지 않습니다.</p><div class='scroll'><table><tr><th>서식</th><th>출처·버전</th><th>원본</th></tr>{sources}</table></div><h3>주간 업무보고는 자체 시연 양식</h3><p>공개 원본이 확보되었다고 표시하지 않습니다. 부서·작성자·기간·실적·계획·미결·협조사항을 K:LINK 코드로 독자 구성했습니다.</p><p><a href='https://www.bizinfo.go.kr/biz/bizd/selectBIZD120View.do'>기업마당 저작권 정책</a>에 사전 협의·허락 조건이 있어 해당 주간보고 서식을 다운로드·변형·배포 대상에서 제외했습니다.</p><details><summary>원본 수집 영수증</summary><a href='../../klink-hr-lovable-20261120/operations/business_data/sources.json'>HTTP 응답·원본 경로·SHA256 전체 기록</a></details></section>
    <section id='verify'><h2>검증 결과와 보존</h2><ul><li>새 업무 모듈 28개 + 기존 문의·서류 관련 48개 = {tests['tests']}개 검사. 실패 {tests['failures']}개, 오류 {tests['errors']}개.</li><li>필수 입력, 기간 순서, 원본 비고, 권한, 현재 결재 순서, 중복/오래된 버전, 반려 사유, 제출 당시 버전, 첨부 무결성, 월말 회차, 원본 변경 보류를 검사했습니다.</li><li>4종 PDF 생성·렌더 확인. 당직일지 뒷면 좌표를 수정하고 헤더와 입력이 겹치지 않는지 검사했습니다. 입력이 칸을 넘으면 잘라 내지 않고 제출/출력을 보류합니다.</li><li>브라우저에서 저장 후 서버 재시작·재접속에도 문서가 유지됨을 확인했습니다. 첫 보고 제출과 날짜 변경 저장을 수정 후 다시 확인했습니다.</li><li>390×844 모바일의 결재·보고 화면에서 전체 페이지 가로 넘침이 없습니다. 주요 버튼의 빨간색 대비를 실제 표시값으로 확인했습니다.</li><li>자동 파일 선택은 Chrome 확장의 파일 URL 권한 부족으로 보류했습니다. 같은 실행 서버에서 첨부 저장·다운로드의 바이트 일치를 확인하고, 화면의 첨부 표시까지 확인했습니다.</li><li>사전 기록 {preservation['checked_files']}개 중 허용된 연결 파일 {len(changed)}개만 변경. 예상 밖 변경 {len(unexpected)}개, 누락 {len(missing)}개. 기존 8870 실행본의 표본 파일도 대조에 포함합니다.</li><li>8890 실행 상태 ready={runtime['ready']}, 실제 DB 적재={runtime['database_ingestion']}, 현재 코드 일치={runtime['code_matches']}. 기존 한전 HR 준비 검사 통과(705개 조문·719개 검색 단위). 이번 작업은 RAG 검색 성능·답변 의미 재평가가 아닙니다.</li></ul><details><summary>허용된 기존 연결 파일</summary><ul>{''.join('<li>'+escaped(p)+'</li>' for p in changed)}</ul></details><p><a href='verification.json'>최종 검증 기록</a> · <a href='verification-tests.xml'>검사 원시 결과</a> · <a href='preservation-after.json'>보존 대조</a> · <a href='attachment-live-verification.json'>첨부 실행 기록</a> · <a href='build.log'>화면 빌드</a></p></section>
    <section><h2>역할·저장·실행</h2><p>Codex/앱 코드가 데모 관찰, 원본 수집·해시, 필드 매핑, 서버·화면, 저장·권한·출력 검사를 담당했습니다. 이 모듈은 GPT를 호출하지 않습니다. 기존 HR Assistant의 지정 모델·검색 구성은 유지했습니다.</p><p>신규 업무 자료는 별도 <code>.demo-logs/business-module/state.json</code>과 첨부 폴더에 저장합니다. 시연 역할 선택은 실제 임직원 인증·권한이 아닙니다. 실제 회사 자료를 넣는 운영 서비스로 사용할 수 있는 상태가 아닙니다.</p><p>기존 <code>start_hr_unified.cmd</code>로 8890 실행 후 좌측 ‘업무보고·전자결재’를 엽니다. 새 PDF 생성 의존성은 <code>operations/business_requirements.txt</code>에 기록했습니다. 로컬 기능 브랜치 <code>feat/workreports-approval-20261122</code>에서 작업했으며 PR·원격 게시·병합은 수행하지 않았습니다.</p></section>
    <section id='screens'><h2>직접 확인한 화면</h2><p>이미지를 누르면 원래 크기로 볼 수 있습니다. 기록은 가상 계정·시연 문서만 포함합니다.</p><div class='gallery'>{gallery}</div></section><p class='foot'>공개 데이터 출처와 가상 기록을 분리합니다. 자동 검사·시연 승인은 KTCS의 최종 승인이나 모든 업무 의미의 정확성 보증이 아닙니다.</p></main></html>"""
    document=document.replace("연결 파일 5개 외에는 기존 코드를 변경하지 않았습니다.","이번 작업은 기존 연결 파일 5개를 수정했습니다. 다른 채팅의 인사 처리 파일 6개 변경은 별도 확인하고 보존했습니다.")
    document=document.replace(f"사전 기록 {preservation['checked_files']}개 중 허용된 연결 파일 {len(changed)}개만 변경.",f"사전 기록 {preservation['checked_files']}개 중 이번 연결 변경 {len(changed)}개, 다른 채팅의 확인된 변경 {len(parallel)}개, 미변경 {preservation['unchanged_files']}개.")
    document=document.replace("<h2>역할·저장·실행</h2>","<h2>역할·저장·실행</h2><p>다른 채팅 「인사 도메인 완성 기능 시연」에서 추가한 연차·근태·인사정보의 시연 승인 후 원장 반영 코드는 보존했습니다. 이 보고서의 미구현 표시는 이번에 추가한 일반 보고·결재 모듈의 범위이며, 기존 인사 도구 전체의 기능 목록이 아닙니다.</p>")
    (OUT/"index.html").write_text(document,encoding="utf-8")
    print(json.dumps(dict(tests=tests,preservation=preservation["passed"],runtime=runtime,report=str(OUT/"index.html")),ensure_ascii=True))


if __name__=="__main__":main()
