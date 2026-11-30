"""Launch one HR service with live regulation memory and chunk calculators."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit
from urllib.request import urlopen
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = Path(os.environ.get('KLINK_HR_WORKSPACE') or ROOT.parent).expanduser().resolve()
INSTANCE = hashlib.sha256(str(ROOT.resolve()).encode()).hexdigest()[:20]
PROFILE = 'integrated-561-calculation-memory-v1'
MANIFEST_SHA = 'b75f713e891534652ca2c824dfa09b63921883388251b7bb059b2538b9c6bb97'
RULES_REVISION = 'c4a18e40c6e519510a05d24783acb24cab22f8ab42b580f858e4905270085dad'


def code_sha():
    digest = hashlib.sha256()
    paths = [ROOT/'scripts/launch_hr_unified.py', ROOT/'scripts/launch_hr_integrated.py']
    dist = os.getenv('KLINK_UNIFIED_DIST_NAME', 'dist')
    if not re.fullmatch(r'dist(?:-[a-z0-9-]{1,48})?', dist):
        raise SystemExit('기존 화면과 분리된 빌드 경로를 확인해야 해요.')
    web_dist = 'web/' + dist
    for folder in ['server', 'operations', web_dist]:
        paths.extend(p for p in (ROOT/folder).rglob('*') if p.is_file()
                     and 'tests' not in p.parts and '__pycache__' not in p.parts
                     and '.venv' not in p.parts and (folder==web_dist or p.suffix in {'.py','.txt','.json','.ps1'}))
    for path in sorted(paths):
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def read(url, timeout=4):
    try:
        with urlopen(url, timeout=timeout) as response:
            return json.load(response)
    except (OSError, ValueError):
        return {}


def listening(port):
    with socket.socket() as sock:
        sock.settimeout(.3)
        return sock.connect_ex(('127.0.0.1', port)) == 0


def main():
    parser = argparse.ArgumentParser(description='K:LINK 규정·후속 질문·DB·계산 통합 서비스')
    parser.add_argument('--port', type=int, default=8890)
    parser.add_argument('--core-port', type=int, default=8892)
    parser.add_argument('--encoder-port', type=int, default=8841)
    parser.add_argument('--no-open', action='store_true')
    parser.add_argument('--state-root', type=Path,
                        help='기존 로컬 업무 상태를 재사용할 체크아웃 경로입니다.')
    parser.add_argument('--source-profile',choices=['hr-reviewed','hr-domain','legacy-561'],default='hr-reviewed')
    parser.add_argument('--direct-rule-answers', action=argparse.BooleanOptionalAction, default=None,
                        help='규정 직접 답변 사용 여부. 8890 기본값은 해제입니다.')
    parser.add_argument('--isolated-demo', action='store_true', help='별도 저장소와 접속 코드로 시연본을 실행합니다.')
    parser.add_argument('--employee-db', action=argparse.BooleanOptionalAction, default=None,
                        help='로컬 직원 시연 DB를 사용합니다. 8890에서는 기본으로 켜집니다.')
    parser.add_argument('--share-origin', help='별도 시연본에 연결할 공개 HTTPS 주소입니다.')
    args = parser.parse_args()
    share_demo = args.isolated_demo or bool(args.share_origin)
    employee_db = args.employee_db if args.employee_db is not None else args.port == 8890 and not share_demo
    if employee_db and share_demo:
        parser.error('직원 시연 DB는 로컬 인사 서비스에서 사용합니다.')
    prior_state = WORKSPACE/'klink-hr-lovable-20261120'
    default_state = prior_state if employee_db and args.port == 8890 and (prior_state/'.demo-logs/unified/personal/personal.sqlite3').is_file() else ROOT
    state_root = (args.state_root or default_state).resolve()
    data_mode = 'LOCAL_EMPLOYEE_DEMO' if employee_db else 'REFERENCE_ONLY'
    if args.share_origin:
        try:
            public = urlsplit(args.share_origin)
            if public.scheme != 'https' or not public.hostname or args.share_origin != f'https://{public.hostname}':
                raise ValueError
        except ValueError:
            parser.error('경로나 포트 없이 공개 HTTPS 주소를 입력해 주세요.')
    if share_demo and {args.port, args.core_port} & {8870, 8872, 8890, 8892}:
        parser.error('별도 시연본에는 기존 서비스와 다른 포트가 필요해요.')
    direct_rule_answers = args.direct_rule_answers
    if direct_rule_answers is None:
        direct_rule_answers = args.port != 8890
    if len({args.port,args.core_port,args.encoder_port})!=3 or any(not 1024<=p<=65535 for p in (args.port,args.core_port,args.encoder_port)):
        raise SystemExit('서로 다른 유효한 로컬 포트가 필요해요.')
    if not (ROOT/'web/dist/index.html').is_file():
        raise SystemExit('화면 빌드가 필요해요. web 폴더에서 npm run build를 실행해 주세요.')
    data = WORKSPACE/'outputs/klink_hr_ollama_20261111/data'
    golden = WORKSPACE/'outputs/klink_hr_ollama_20261111/golden'
    # This historical folder name identifies preserved source files only.
    # Runtime generation remains the configured OpenAI API; no Ollama is started.
    if hashlib.sha256((data/'manifest.json').read_bytes()).hexdigest()!=MANIFEST_SHA:
        raise SystemExit('고정된 규정 자료 목록이 달라 실행하지 않았어요.')
    if not (golden/'local-review-summary.json').is_file():
        raise SystemExit('규정 자료의 검토 기록을 확인해야 해요.')
    profile=PROFILE;manifest_sha=MANIFEST_SHA;expected_sources=561;expected_windows=574
    domain_enabled=args.source_profile!='legacy-561'
    reviewed_enabled=args.source_profile=='hr-reviewed'
    if domain_enabled:
        sys.path.insert(0,str(ROOT))
        from server import hr_domain_connection
        data=hr_domain_connection.DATA;profile=hr_domain_connection.PROFILE;manifest_sha=hr_domain_connection.MANIFEST_SHA
        expected_sources=600;expected_windows=613
        if hashlib.sha256((data/'manifest.json').read_bytes()).hexdigest()!=manifest_sha:
            raise SystemExit('인사 도메인 연결 자료의 검증된 버전을 확인해야 해요.')
    if reviewed_enabled:
        from server import hr_review_expansion
        data=hr_review_expansion.DATA;profile=hr_review_expansion.PROFILE;manifest_sha=hr_review_expansion.MANIFEST_SHA
        expected_sources=705;expected_windows=719
        if hashlib.sha256((data/'manifest.json').read_bytes()).hexdigest()!=manifest_sha:
            raise SystemExit('인사 원문 재검토 자료의 고정 버전을 확인해야 해요.')
    interpreter = ROOT/'server/.venv/Scripts/python.exe'
    if not interpreter.is_file():
        interpreter = WORKSPACE/'klink-demo-ui/server/.venv/Scripts/python.exe'
    if not interpreter.is_file():
        interpreter = Path(sys.executable)
    from launch_hr_domain import ensure_encoder
    encoder = ensure_encoder(args.encoder_port)
    # Default paths retain existing employee inquiries, settings and audit rows.
    if share_demo:
        logs = state_root/f'.demo-logs/share-{args.port}'
    else:
        logs = state_root/('.demo-logs/unified' if args.port==8870 else f'.demo-logs/unified-{args.port}')
    logs.mkdir(parents=True, exist_ok=True)
    origin, core = f'http://127.0.0.1:{args.port}', f'http://127.0.0.1:{args.core_port}'
    origins = ','.join((origin, core, f'http://localhost:{args.port}'))
    if args.share_origin:
        origins += ',' + args.share_origin
    runtime_sha = code_sha()
    namespace = 'integrated_'+hashlib.sha256((str(state_root)+':'+str(args.port)).encode()).hexdigest()[:12]
    env = os.environ.copy()
    env.update(KLINK_ENV_FILE=os.getenv('KLINK_ENV_FILE',str(WORKSPACE/'.env')), KLINK_DATA_DIR=str(logs/'core-data'),
        KLINK_OPERATIONS_DATA=str(logs/'operations-data'), KLINK_BENEFITS_DEMO='false',
        KLINK_HR_RETRIEVAL='hybrid', KLINK_HR_ENCODER_URL=encoder, KLINK_HR_INTENT_MODE='llm',
        KLINK_HR_SCOPE_PROFILE='expanded', KLINK_HR_SOURCE_SCOPE='expanded', KLINK_HR_REVIEW_DOMAINS='reclassified',
        KLINK_HR_UNIFIED='1', KLINK_HR_LIVE_561='1', KLINK_HR_INTEGRATED='1',
        KLINK_HR_DIRECT_RULE_ANSWERS='1' if direct_rule_answers else '0',
        KLINK_SUPABASE_HOLD='1', KLINK_HR_DATA_MODE=data_mode,
        KLINK_HR_SINGLE_ACCOUNT='0',
        KLINK_HR_SEPARATE_PORTAL_LOGINS=os.getenv('KLINK_HR_SEPARATE_PORTAL_LOGINS', '1' if args.port == 8890 else '0')
        if employee_db and not share_demo else '0',
        KLINK_HR_DEMO_PAYROLL_READS='1' if employee_db else '0', KLINK_UNIFIED_INSTANCE=INSTANCE,
        KLINK_LIVE_CODE_SHA=runtime_sha, KLINK_SESSION_NAMESPACE=namespace,
        KLINK_UNIFIED_DATA_DIR=str(data), KLINK_UNIFIED_GOLD_DIR=str(golden),
        KLINK_UNIFIED_PROFILE=profile, KLINK_UNIFIED_DATA_SHA=manifest_sha,
        KLINK_HR_DOMAIN_CONNECTION='1' if domain_enabled else '0',
        KLINK_HR_REVIEW_EXPANSION='1' if reviewed_enabled else '0',
        KLINK_HR_UPSTREAM=core, KLINK_UNIFIED_ORIGINS=origins, KLINK_ALLOWED_ORIGINS=origins,
        KLINK_LOCAL_REVIEWED_UNITS=str(WORKSPACE/'outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl'),
        OPENBLAS_NUM_THREADS='2', OMP_NUM_THREADS='2', MKL_NUM_THREADS='2', PYTHONIOENCODING='utf-8')
    if share_demo:
        env.update(KLINK_SHARE_ORIGIN=args.share_origin or origin, KLINK_SHARE_LOCAL_ORIGIN=origin,
                   KLINK_HR_PERSONAL_DIRECTORY=str(logs/'personal'), KLINK_BUSINESS_DATA=str(logs/'business-data'),
                   KLINK_HR_PDF_DATA=str(logs/'pdf-knowledge'), KLINK_HR_FORMS_DIR='', KLINK_HR_FORMS_FILE='',
                   KLINK_HR_POLICIES_FILE='', KLINK_HR_APPROVALS_FILE='',
                   KLINK_SECURE_COOKIE='true')
    else:
        env.pop('KLINK_SHARE_ORIGIN', None)
        env.pop('KLINK_SHARE_LOCAL_ORIGIN', None)
        onboarding_config = logs/'.env.onboarding'
        if onboarding_config.is_file():
            env.setdefault('KLINK_ONBOARDING_ENV_FILE', str(onboarding_config))
        outreach_config = logs/'.env.gmail-outreach'
        if outreach_config.is_file():
            env.setdefault('KLINK_GMAIL_OUTREACH_ENV_FILE', str(outreach_config))
        if state_root != ROOT:
            env.setdefault('KLINK_BUSINESS_DATA',str(state_root/'.demo-logs/business-module'))
            env.setdefault('KLINK_HR_PERSONAL_DIRECTORY',str(state_root/'.demo-logs/unified/personal'))
    if employee_db:
        personal_dir = Path(env.setdefault('KLINK_HR_PERSONAL_DIRECTORY',str(state_root/'.demo-logs/unified/personal')))
        setup = [str(interpreter),str(ROOT/'scripts/prepare_hr_personal_demo.py')]
        if (personal_dir/'personal.sqlite3').is_file():
            setup.append('--upgrade')
        subprocess.run(setup,cwd=ROOT,env=env,check=True)
    for name, port, module, health in [
        ('core',args.core_port,'server.app:app',core+'/api/benefits/hr/capabilities'),
        ('gateway',args.port,'operations.unified:app',origin+'/api/unified/health')]:
        state = read(health)
        identity = state.get('unified_instance') if name=='core' else state.get('instance')
        if listening(port):
            capability = state if name=='core' else state.get('core',{})
            if identity!=INSTANCE:
                raise SystemExit(f'{port}번은 다른 프로그램이 사용 중이에요. 기존 프로그램은 종료하지 않았어요.')
            if (capability.get('live_code_sha256')!=runtime_sha or capability.get('quality_version')!='hr-integrated-20261116'
                    or capability.get('unified_profile')!=profile or capability.get('data_mode')!=data_mode
                    or capability.get('direct_rule_answers_enabled') is not direct_rule_answers):
                raise SystemExit('기존 통합본의 코드·자료 구성이 달라요. 이 통합본만 종료한 뒤 다시 실행해 주세요.')
        else:
            with (logs/f'{name}.log').open('ab') as stream:
                command = [str(interpreter),'-m','uvicorn',module,'--host','127.0.0.1','--port',str(port),'--no-access-log']
                if share_demo:
                    command.append('--no-proxy-headers')
                process = subprocess.Popen(command,
                    cwd=ROOT,env=env,stdout=stream,stderr=stream,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            record = dict(pid=process.pid,port=port,module=module,instance=INSTANCE,root=str(ROOT),started=time.time())
            (logs/f'{name}-process.json').write_text(json.dumps(record),encoding='utf-8')
            deadline = time.monotonic()+55
            while time.monotonic()<deadline:
                state = read(health)
                identity = state.get('unified_instance') if name=='core' else state.get('instance')
                if identity==INSTANCE:
                    break
                if process.poll() is not None:
                    raise SystemExit(f'{name} 실행 기록을 확인해야 해요.')
                time.sleep(.3)
            else:
                raise SystemExit(f'{name} 준비 시간을 초과했어요. 실행 기록을 확인해 주세요.')
        if name=='core':
            print('규정 원문·검색 파일·청크 계산 기준을 확인하고 있어요.',flush=True)
            prepared = read(core+'/api/benefits/hr/unified-preflight',timeout=180)
            if (prepared.get('ready') is not True or prepared.get('source_count')!=expected_sources
                    or prepared.get('vector_windows')!=expected_windows or prepared.get('data_manifest_sha256')!=manifest_sha):
                raise SystemExit('규정 자료·검색 파일 준비 검사를 완료하지 못했어요.')
            for kind in ['leave','work-allowance']:
                rules = read(core+f'/api/calculators/{kind}/rules',timeout=60)
                if rules.get('revision')!=RULES_REVISION or rules.get('source_mode')!='VERIFIED_CHUNKS' or rules.get('status')!='VERIFIED':
                    raise SystemExit('청크 계산 기준 검증을 완료하지 못했어요.')
        elif (state.get('ready') is not True or state.get('core',{}).get('live_code_sha256')!=runtime_sha
              or state.get('core',{}).get('direct_rule_answers_enabled') is not direct_rule_answers):
            raise SystemExit('통합 화면과 규정·계산 서버의 연결을 확인해야 해요.')
    ready = dict(url=(args.share_origin or origin)+'/hr/assistant',instance=INSTANCE,profile=profile,live_code_sha256=runtime_sha,
        sources=expected_sources,vector_windows=expected_windows,calculation_rules_revision=RULES_REVISION,conversation_memory=True,
        direct_rule_answers_enabled=direct_rule_answers,payroll_demo_reads=employee_db, data_mode=data_mode, synthetic_data_enabled=employee_db,company='KEPCO',
        ktcs_applicable=False,human_approved=False,supabase_ingestion='HOLD')
    (logs/'ready.json').write_text(json.dumps(ready,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(ready,ensure_ascii=False),flush=True)
    if not args.no_open:
        webbrowser.open(ready['url'])


if __name__=='__main__':
    main()
