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

prepare_team_demo.py는 등록된 Workers 하위 도메인과 시연 전용 D1 ID를 받아 클라우드 설정을 생성합니다. seed.sql은 가상 입사자, 시연 계정 해시와 게시처 링크로 구성됩니다. AUTH_PEPPER는 Worker 비밀값으로 등록합니다. 화면과 업무 API는 D1과 Workers 정적 파일 바인딩으로 동작합니다.

- 일반 사용자와 인사담당자 권한으로 복지 검토 요청·승인, 공개 법령 기반 수당 참고계산, 원본 게시처 연결 및 입사 안내 메일 미리보기를 제공합니다.
- prepare_publisher_pages.py는 먼저 대조한 보관본과 게시처 PDF의 일치 페이지를 링크로 등록합니다. 내려받은 파일 자체가 동일했던 원본과 구분하여 표시합니다.
- verify_team_demo.py는 실제 HTTPS 주소에서 권한, 시연 승인 이후 신청인 상태, 수당 결과, 게시기관 다운로드, 가상 입사자 미리보기를 확인합니다.
- 한전 근거와 8890 보관 양식 원본은 로컬 Workers 검증판에서 확인합니다. 외부 배치에는 제공처의 허용 범위와 클라우드 검색·업무 API에 대한 추가 검증이 필요합니다.
