# K:LINK 인사 AI Assistant 통합 시연

2026년 11월 30일 8890 통합판을 기준으로 한 인사 업무 화면과 서버 소스입니다. 일반 사용자 업무와 인사담당자 운영 화면, 채용·입퇴사·발령·근태·휴가·급여·복지·교육·공통 업무를 포함합니다. [업무별 기능과 확인 결과](../../docs/hr-assistant-feature-inventory.md)

| 폴더 | 내용 |
| --- | --- |
| `web/` | 한국어 인사 채팅, 사원 화면, 인사 운영 콘솔, 공개채용, 화면 자산 |
| `server/` | 규정 검색·인용, 개인 조회, 계산·문서 작성, 채용 및 메일 서비스 |
| `operations/` | 인사 업무 결재, 운영 화면 API, 입사 안내, 업무 서식 처리 |
| `scripts/` | 로컬 실행, 시연 데이터 준비, 기존 검사 |
| `licenses/` | 글꼴과 문서 처리 라이브러리 고지 |

## 팀 Git만 받아서 시연하기

Windows에서는 저장소 최상위의 `START-KLINK.cmd`를 실행할 수 있습니다.
Python 3.11과 Node.js 22.12 이상이 설치되어 있으면 서버 패키지와 화면을 준비해 로컬 시연을 시작합니다.

Python 3.11과 Node.js 22.12 이상에서 `apps/hr-assistant` 폴더를 열고 실행합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r server/requirements.txt
.\.venv\Scripts\python.exe cloudflare/launch_git_demo.py
```

일반 의존성 설치와 화면 빌드를 마치면 [로컬 인사 채팅](http://127.0.0.1:18890/hr/assistant)이 열립니다. 초기 가상 데이터, 일반 사용자와 인사담당자 시연 계정은 실행 시 생성됩니다. 계정 안내 파일과 시연 폴더 경로는 콘솔에 표시됩니다. 저장한 시연 상태를 다시 열려면 같은 실행 명령에 `--snapshot <시연 폴더>`를 붙입니다.

이 환경에서 공개 법령 31개 조문의 답변과 근거, 한전 게시처 링크, K:LINK Word 양식, 법규 별지 PDF 2개를 이용할 수 있습니다. 보호된 한전 문서 본문·검색 색인과 제3자 양식 보관본은 별도 이용 근거가 있는 환경에서 연결합니다. 회사 DB와 실제 메일은 운영 계정으로 별도 연결합니다. [포함 PDF 및 게시기관](demo-data/statutory-forms/README.md)

## 저장소에서 시연하기

Python 3.11과 Node.js 22.12 이상으로 `apps/hr-assistant`에서 실행합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r server/requirements.txt
npm --prefix web ci
npm --prefix web run build
.\.venv\Scripts\python.exe scripts/launch_repository_demo.py
```

macOS와 Linux에서는 `.venv/bin/python`을 사용합니다. 실행이 끝나면 브라우저에서 [로컬 인사 채팅](http://127.0.0.1:18890/hr/assistant)을 엽니다. 새로 생성된 두 역할의 시연 계정은 콘솔에 표시되는 상태 폴더의 `personal/demo-access.json`에서 확인할 수 있습니다. 같은 상태 폴더를 다시 사용하면 시연 기록과 계정을 보존합니다. 프로세스를 닫을 때는 Ctrl+C를 사용합니다.

시연은 이 컴퓨터에서만 접속할 수 있으며 생성된 가상 직원 DB를 사용합니다. 기본 포트는 화면 18890, API 18892입니다. 한전 자료나 AI 키 연결 전에도 역할별 화면, 시연 조회·신청, 채용공고 편집 등 로컬 업무 흐름을 확인할 수 있습니다. 규정 검색과 외부 서비스는 아래 연결이 있어야 동작합니다.

## 원문과 외부 연결

- **규정 검색 및 인용**은 사용 권한이 확인된 검색 자료와 원문이 필요합니다. 자료 워크스페이스를 `KLINK_HR_WORKSPACE`로 지정하고, 그 아래 `outputs/`에 검토된 자료를 배치해 `python scripts/launch_hr_integrated.py --port 18890 --core-port 18892 --employee-db --no-direct-rule-answers --no-open`을 실행합니다. 필요한 자료와 지문은 실행 스크립트 및 서버의 데이터 검증 모듈에서 확인합니다. AI 설정은 서버의 비공개 환경 파일을 사용합니다. `KLINK_ENV_FILE`로 위치를 지정할 수 있습니다.
- **회의 문서 Word 완성본**은 승인된 `weekly-meeting.docx`, `minutes.docx`, `meeting-result.docx`를 `KLINK_MEMO_WORD_DIR`에 연결하면 내려받을 수 있습니다. 현재 등록 양식은 입력에 앞서 버전과 파일 지문을 검사합니다. HWP 원본 경로는 `KLINK_MEMO_HWP_DIR`로 지정합니다. [기업마당 양식 출처](https://www.bizinfo.go.kr/biz/bizb/selectBIZB100View.do?cpage=168&rows=5) · [기업마당 저작권 정책](https://www.bizinfo.go.kr/biz/bizd/selectBIZD120View.do)
- **등록된 기타 원본 서식**의 파일명·출처·지문은 `server/data/public_forms/catalog.json`과 `operations/business_data/`의 출처 목록을 따릅니다. 사용 권한을 확인한 파일을 해당 폴더에 배치하면 기존 양식 미리보기와 다운로드 경로에서 읽습니다.
- **실제 직원 데이터·결재·메일**은 각각 승인된 회사 연결과 운영 계정이 필요합니다. 메일 발송은 화면에서 수신자와 본문을 확인하고 사람이 최종 승인하는 절차를 거칩니다. 저장소 시연에서는 외부 메일과 회사 연결을 끈 상태로 실행합니다.

## 시연 DB와 동일 버전 자료

- `scripts/prepare_hr_personal_demo.py`와 기존 가상 직원 시드로 개인 인사·급여·연차·근태 자료를 생성합니다. 계정 비밀번호는 실행할 때 로컬에서 새로 생성됩니다. 운영·결재·대화 DB와 검색 캐시는 각 서비스가 상태 폴더에 생성합니다.
- `demo-data/new-hires.json`에는 2026년 11월 30일자 가상 입사자 10명의 등록 항목과 첫 출근 정보가 들어 있습니다. 저장소 시연 시작 시 운영 DB에 등록합니다. 입사 안내는 로컬 접속 키를 사용하고 메일은 시연 모드로 처리합니다.
- K:LINK 자체 양식의 항목과 출력 로직은 `server/hr_work_catalog.py`, `operations/business_catalog.py`, `server/hr_form_style.py`에 있습니다. 외부 기관 양식은 `demo-data/release-assets.json`에 파일명과 지문이 있습니다. 사용 권한이 있는 같은 배치의 58개 파일을 기존과 같은 디렉터리 구조로 확보한 후 `python scripts/install_reviewed_forms.py <자료_폴더>`를 실행하면 지문 검사를 거쳐 연결합니다.
- RAG는 `integrated-hr-reviewed-20261119-v2` 기준으로 근거 705건과 검색 구간 719개를 사용합니다. `demo-data/release-assets.json`의 색인 목록과 인코더 기준 파일을 확인한 뒤, 각 목록에 연결된 자료 묶음과 원문을 승인된 작업 폴더에 배치합니다. 의미 검색에는 해당 버전의 BAAI/bge-m3와 검증된 검색 인코더가 필요합니다. 이미 준비된 인코더의 로컬 포트를 `--encoder-port`로 지정하거나 `KLINK_HR_ENCODER_PYTHON`으로 검증 환경의 Python 경로를 지정할 수 있습니다.
- 별도 포트에서 두 역할을 표시하려면 통합 실행 전에 `KLINK_HR_SEPARATE_PORTAL_LOGINS=1`을 설정합니다. 기존 시연 DB를 재사용하는 경우 통합 실행의 `--state-root`에 그 시연 상태 폴더의 상위 디렉터리를 지정합니다.

### 팀 복제본에서 동일 구동

다른 PC에 필요한 Git 파일, 자료 ZIP, 모델 파일은 [재현 파일 목록](../../docs/klink-8890-reproduction-files.xlsx)에서 확인할 수 있습니다.

Windows에서 사용 권한이 확인된 자료 ZIP과 비공개 설정 파일을 준비한 뒤 저장소 최상위에서 실행합니다.

```powershell
./START-KLINK.cmd --assets "C:/KLINK-assets/KLINK-8890-local-reproduction-assets.zip" --model-env-file "C:/KLINK-settings/.env"
```

- ZIP 또는 이미 풀어 둔 자료 폴더를 지정할 수 있습니다. 실행기가 파일 목록과 SHA-256을 대조합니다.
- [GPT 설정 예시](demo-data/.env.example)에서 키 이름과 모델을 확인할 수 있습니다. 본인 계정의 키를 비공개 파일에 입력하거나 콘솔의 숨김 입력을 사용합니다.
- 실행기가 서버와 DirectML 패키지를 설치하고, 검증된 BGE-M3 모델 파일을 준비한 뒤 로컬 시연을 시작합니다. 전체 시연에는 DirectML에서 인식되는 NVIDIA GPU가 필요합니다.
- 팀이 공유할 수 있는 기본 시연은 자료 ZIP 없이 `START-KLINK.cmd`를 실행합니다. 공개 법령과 법규 별지 PDF 2개, K:LINK 양식, 가상 직원 데이터를 사용할 수 있습니다.

아래는 같은 설정을 단계별로 실행하는 방법입니다.

1. 팀 Git의 이 브랜치를 받고 `apps/hr-assistant`에서 위의 Python 패키지 설치와 화면 빌드를 진행합니다.
2. 사용 권한이 확인된 자료 묶음을 풀어 같은 상위 폴더에 `forms/`와 `rag/`를 둡니다. 규정 원본은 `rag/source-originals/`에 파일의 SHA-256을 이름으로 보관합니다.
3. 자신의 권한으로 사용할 수 있는 모델 설정 파일에 `OPENAI_API_KEY`와 `OPENAI_MODEL`을 지정합니다. 가상 직원·근태·급여·입사자 기록과 로그인은 각자의 PC에서 생성합니다.

새 Windows PC에서 검증된 NVIDIA DirectML 인코더를 시작하려면 아래 명령으로 패키지와 공식 BGE-M3 파일을 준비합니다. 가중치는 약 2.27 GB이며, 설치 도구는 리비전·크기·파일 지문을 검사합니다. 이미 준비한 캐시는 `--verify-only`로 확인할 수 있습니다.

```powershell
py -3.11 -m venv .demo-logs/team-encoder-venv
./.demo-logs/team-encoder-venv/Scripts/python.exe -m pip install -r server/requirements-team-encoder.txt
./.demo-logs/team-encoder-venv/Scripts/python.exe scripts/prepare_team_encoder.py
```

Git에 인코더 코드와 검증 벡터, 기존 기준 질문 3건이 들어 있습니다. 검사 입력과 벡터 순서는 보존됩니다. 화면·업무 데이터와 모델을 다음과 같이 연결합니다.

```powershell
./.venv/Scripts/python.exe scripts/launch_team_demo.py --assets "C:/KLINK/assets" --model-env-file "C:/KLINK/model.env" --encoder-python "./.demo-logs/team-encoder-venv/Scripts/python.exe"
```

예시의 자료와 설정 경로를 자신의 파일 경로로 바꿉니다. 검증된 인코더가 8841에서 이미 실행 중이면 `--encoder-python`을 생략할 수 있습니다. 시연 화면은 [이 PC의 18890](http://127.0.0.1:18890/hr/assistant)에서 열리고, 입사 안내는 시연 모드로 동작합니다.

[자료 파일 목록과 지문](demo-data/team-assets-manifest.json)에는 동일 시연에 쓰는 473개 파일의 경로와 SHA-256이 기록되어 있습니다. 통합판의 기존 DB 기록은 별도이며, 이 절차에서는 가상 시연 기록을 새로 만듭니다.
