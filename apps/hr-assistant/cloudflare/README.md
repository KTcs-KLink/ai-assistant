# K:LINK 8890 Workers 자료 이관 검증

8890 릴리스의 지문 목록으로 한전 근거, 연결 원문, 양식을 확인하고 로컬 Workers에 적재합니다. 기존 React 화면, 시연용 로그인과 역할 검사, D1 키워드 검색, 로그인 후 원본 다운로드 경로를 연결합니다.

## 재현

아래 명령은 apps/hr-assistant에서 실행합니다. snapshot에는 첫 명령이 출력한 폴더를 지정합니다.

```powershell
python cloudflare/prepare_local.py <bundle.zip> --web-dist <web/dist>
npx wrangler@4 d1 execute DB --local --config <snapshot/wrangler.json> --persist-to <snapshot/state> --file <snapshot/seed.sql>
npx wrangler@4 dev --local --ip 127.0.0.1 --port 19017 --config <snapshot/wrangler.json> --persist-to <snapshot/state>
python cloudflare/verify_local.py <snapshot>
python cloudflare/export_vectors.py <bundle.zip> <8890-source-workspace> <snapshot>
```

로컬 계정은 local-accounts.json에 생성됩니다. 원문, 데이터베이스, 시연 계정 파일, 검증 결과는 로컬 스냅샷에 저장됩니다. 팀 공유용 자료의 범위는 제공처별 사용 조건을 따릅니다.

## 이관 범위

- 양식 다운로드와 한전 본문·원문 연결은 기존 자료 지문을 검사합니다. 로그인 전 자료 요청 및 정적 파일 경로 직접 접근은 차단합니다.
- 8890의 고정 BGE-M3 벡터를 다시 생성하지 않고 내보냅니다. 클라우드의 질의 임베딩 버전과 검색·응답 결과 비교가 남아 있습니다.
- 8890의 업무 API, Word, OCR 및 답변 생성은 이 자료 검증 단계에 포함되지 않습니다.

## 클라우드 팀 시연판

prepare_team_demo.py는 등록된 Workers 하위 도메인과 시연 전용 D1 ID를 받아 클라우드 설정을 생성합니다. seed.sql에는 시연 계정 해시, 가상 인사 정보, 문서 검토용 테이블과 게시처 링크를 넣습니다. AUTH_PEPPER는 Worker 비밀값으로 등록합니다. 화면과 업무 API는 D1과 Workers 정적 파일 바인딩으로 동작합니다.

팀 Git에서 받은 코드와 공개 이용 자료를 로컬에서 실행할 때는 `python cloudflare/launch_git_demo.py`를 사용합니다. 화면, OCR, 로컬 D1과 시연 계정을 준비하고 18890에서 엽니다. [실행 안내](../README.md#팀-git만-받아서-시연하기)

앱 의존성이 설치된 Python으로 아래 명령을 실행합니다.

```powershell
npm ci --prefix cloudflare --ignore-scripts --no-audit --no-fund
npm install --ignore-scripts --no-audit --no-fund --prefix cloudflare/.local/ocr-deps-6 --save-exact tesseract.js@6.0.1 tesseract.js-core@6.0.0 @tesseract.js-data/eng@1.0.0 @tesseract.js-data/kor@1.0.0
python cloudflare/prepare_team_demo.py <workers-subdomain> <d1-database-id>
```

운영 중인 팀판에는 해당 스냅샷의 설정과 계정을 사용합니다. prepare_portal.py로 생성한 portal.sql을 적용하고, public 파일을 assets에 복사한 뒤 prepare_ocr.py로 OCR 파일을 준비합니다. 같은 스냅샷의 설정으로 Worker를 배포합니다.

채팅 전용 화면 `/hr/assistant`를 올릴 때는 `web`에서 `npm run build`를 실행하고 `python cloudflare/stage_team_chat.py <snapshot> web/dist`로 화면 파일을 추가합니다. 팀판 로그인, 시연 DB와 업무 API는 기존 Worker를 사용합니다.

8890 시연 조회 자료를 갱신하려면 `python cloudflare/stage_team_records.py <personal.sqlite3> <output>`을 실행합니다. 현재 팀 시연 계정 두 개의 지급·근태 스냅샷과 조회 자료를 검증한 후 `personal-views.sql`과 `ledger.sql`을 생성합니다. `ledger.sql`을 먼저 적용하면 현재 팀판 원장에 없는 시연 입력이 추가됩니다. `personal-views.sql`은 채팅에 표시할 본인 조회 자료를 갱신합니다.

- 기존 팀판을 갱신할 때는 prepare_portal.py가 생성한 ledger.sql과 mail_schema.sql, recruitment_schema.sql도 적용합니다. ledger.sql은 기존 원장에 없는 시연 초기 기록만 채웁니다.
- prepare_statutory_forms.py에 스냅샷과 8890 재현 ZIP을 넘기면 게시기관과 내용을 확인한 두 개의 별지 PDF를 지문 대조 후 준비합니다. 생성된 statutory-forms.sql을 적용한 뒤 해당 스냅샷의 Worker를 배포합니다.
- configure_team_mail.py는 팀판의 기존 계정과 분리된 메일 승인 계정을 준비합니다. 생성된 mail-approval-account.sql을 적용하고 개인용 접속 안내를 승인자가 보관합니다. 같은 명령에 `--connect-mail <project-root> <8890-logs>`를 지정하면 검증된 기존 Gmail 설정과 부서 주소록을 Worker 비밀값으로 등록합니다.
- 일반 사용자와 인사담당자 권한으로 복지 검토 요청·승인, 공개 법령 기반 수당 참고계산, 원본 게시처 연결 및 입사 안내 메일 미리보기를 제공합니다.
- 채팅에서 회의 메모를 주간회의 보고서, 회의록 또는 회의 결과보고서로 정리하고 Word로 내려받습니다. 사진은 보내기 전까지 대기하며, 보내면 브라우저가 한글과 영어를 읽습니다. 재판독이 필요한 사진은 상세 한글 모델로 읽습니다. 제목·회의일 등 필수 입력은 다운로드 전에 확인합니다.
- 8890에 정의된 업무 양식과 시연 인사 정보를 사용합니다. 접수한 문서는 시연 검토를 거치며, 승인된 증명서는 시연용 PDF로 내려받습니다. 검토 상태는 팀판 문서에 기록합니다.
- 인사담당자는 채팅에서 첫 출근 안내 대상자를 선택해 등록된 정보를 확인할 수 있습니다. 안내 정보를 입력하면 비어 있는 시간·장소·준비 서류 항목만 입력받습니다.
- 근태 정정과 수당 신청은 최종 승인을 받은 뒤 시연 원장에 함께 기록합니다. 같은 날짜의 최신 기록과 승인한 시간에 맞춰 원장에 반영합니다.
- 인사담당자가 채용공고를 작성하고 시연 접수 링크를 열면 PDF 제출, 접수 확인, 서류 다운로드와 마감을 운영할 수 있습니다. 이메일 접수는 configure_recruitment_inbox.py로 기존 Gmail의 채용 전용 주소와 라벨을 설정하고 recruitment_inbox_schema.sql을 적용한 뒤 배포합니다. 인사담당자 화면에서 해당 공고의 주소와 메일 제목을 확인합니다.
- 채용 이메일 확인은 5분 주기로 실행합니다. 지정된 주소와 공고 제목을 확인한 뒤 활성 공고의 시연 PDF만 저장합니다. 일반 사용자와 시연 인사담당자의 즉시 확인 요청은 권한 검사로 제한합니다.
- 부서 문의를 채팅에 쓰고 메일을 요청하면 편집 가능한 초안이 나옵니다. 전용 승인자 계정이 고정된 수신자·제목·본문을 최종 확인하면 Gmail에 전달합니다.
- prepare_publisher_pages.py는 먼저 대조한 보관본과 게시처 PDF의 일치 페이지를 링크로 등록합니다. 내려받은 파일 자체가 동일했던 원본과 구분하여 표시합니다.
- 기업마당 양식과 한전 인사관리지침, 원천징수영수증 신청서, NDSU 온보딩 체크리스트는 해당 게시처의 다운로드 목록으로 연결합니다. 협조전·내부결재·제증명 신청서는 일치하는 게시기관 PDF 페이지로 이동합니다.
- verify_team_demo.py는 실제 HTTPS 주소에서 권한, 시연 승인 이후 신청인 상태, 수당 결과, 게시기관 다운로드, 가상 입사자 미리보기를 확인합니다.
- `python cloudflare/verify_portal.py <snapshot> <origin>`은 두 역할의 보고서 및 양식 Word, 계정 정보 주입, 시연 기록 조회, 승인과 증명서 PDF를 검증합니다. 테스트용 가상 신청 두 건의 번호를 결과에 기록합니다.
- verify_ledger.py와 verify_team_operations.py는 승인 후 원장 반영, 공개 법령 조문과 별지 PDF, 시연 공고 PDF 접수를 확인합니다. verify_team_mail.py는 전용 승인 계정의 Gmail 인증과 승인·취소 경계를 발송 없이 확인합니다.
- verify_recruitment_inbox.py는 실제 Gmail 전용 라벨에 넣은 시연 메일을 예약 실행으로 접수하는지 확인합니다. 첨부 파일 일치, 중복 차단, 읽음 상태를 검증하고 해당 테스트 메일을 제거합니다.
- 외부 재사용 근거를 확인한 한전 원문과 보관 양식은 prepare_allowed_team_assets.py로 승인된 지문의 원본만 준비합니다. 근거 파일은 `forms`와 `sources` 배열을 가지며, 항목에 원본 `sha256`과 `reuse_reference`를 씁니다. 양식에는 목록의 `key`가 함께 필요합니다. 생성된 team-authorized-assets.sql을 적용한 뒤 같은 스냅샷을 배포합니다.
- 팀판에서 검색 결과와 원문 다운로드는 재사용 근거가 연결된 파일에 한해 제공합니다. 공개 법령의 기존 응답과 소관 기관의 허용 범위가 확인된 법령·규칙 서식은 팀판에서 별도로 볼 수 있습니다.
- 채팅에서 한전 규정 제목이나 업무를 입력하면 한전이 게시한 규정 목록에서 해당 제목을 열 수 있습니다. 게시처 링크에는 미리 확인한 문서 제목만 검색어로 사용합니다.
- 국가법령정보센터의 현행 조문 31개를 대조한 요약으로 근로조건·채용·근태·휴가·급여·퇴직급여·증명서 질문에 답합니다. 관련 한전 문의에는 공개 법령과 공식 사규 게시처를 함께 표시합니다.
