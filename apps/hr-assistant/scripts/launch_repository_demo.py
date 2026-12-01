"""Run the repository's loopback-only employee demo with fresh fictional data."""
from argparse import ArgumentParser
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
PROFILE = 'repository-demo'
LOOPBACK = '127.0.0.1'
HTTP = build_opener(ProxyHandler({}))


def available(port):
    with socket.socket() as listener:
        try:
            listener.bind((LOOPBACK, port))
        except OSError:
            return False
    return True


def wait_for_service(process, url, key, expected):
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline and process.poll() is None:
        try:
            with HTTP.open(url, timeout=1) as response:
                if json.load(response).get(key) == expected:
                    return
        except (OSError, ValueError):
            pass
        time.sleep(0.25)
    raise SystemExit('시연 서버를 시작하지 못했습니다. 상태 폴더의 서버 로그를 확인해 주세요.')


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18890)
    parser.add_argument('--core-port', type=int, default=18892)
    parser.add_argument('--state-directory', type=Path, default=ROOT/'.demo-logs/repository-demo')
    args = parser.parse_args()
    ports = (args.port, args.core_port)
    if len(set(ports)) != 2 or any(not 1024 <= port <= 65535 or not available(port) for port in ports):
        parser.error('현재 사용하지 않는 서로 다른 로컬 포트를 지정해 주세요.')
    if not (ROOT/'web/dist/index.html').is_file():
        parser.error('web 폴더의 화면을 먼저 빌드해 주세요.')

    state = args.state_directory.resolve()
    state.mkdir(parents=True, exist_ok=True)
    personal = state/'personal'
    onboarding_access = state/'onboarding-access.txt'
    if not onboarding_access.exists():
        with onboarding_access.open('x', encoding='utf-8') as output:
            output.write(secrets.token_urlsafe(24))
        onboarding_access.chmod(0o600)
    access_hash = sha256(onboarding_access.read_bytes()).hexdigest()
    origin, core = (f'http://{LOOPBACK}:{port}' for port in ports)
    instance = secrets.token_hex(10)
    origins = f'{origin},{core}'
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(('KLINK_', 'OPENAI_', 'SUPABASE_', 'GMAIL_', 'NAVER_'))}
    for name in ('KLINK_MEMO_WORD_DIR', 'KLINK_MEMO_HWP_DIR'):
        if name in os.environ:
            env[name] = os.environ[name]
    env.update(KLINK_ENV_FILE=os.devnull, KLINK_ONBOARDING_ENV_FILE=os.devnull,
               KLINK_GMAIL_OUTREACH_ENV_FILE=os.devnull, KLINK_DATA_DIR=str(state/'core'),
               KLINK_ONBOARDING_DELIVERY='preview', KLINK_ONBOARDING_WELCOME_PROVIDER='gmail',
               KLINK_ONBOARDING_GMAIL_SENDER='onboarding@klink-demo.test', KLINK_ONBOARDING_ACCESS_SHA256=access_hash,
               KLINK_OPERATIONS_DATA=str(state/'operations'), KLINK_BUSINESS_DATA=str(state/'business'),
               KLINK_HR_PERSONAL_DIRECTORY=str(personal), KLINK_HR_PDF_DATA=str(state/'pdf'),
               KLINK_BENEFITS_DEMO='false', KLINK_HR_DATA_MODE='LOCAL_EMPLOYEE_DEMO',
               KLINK_HR_SEPARATE_PORTAL_LOGINS='1', KLINK_HR_DEMO_PAYROLL_READS='1',
               KLINK_HR_UNIFIED='1', KLINK_SUPABASE_HOLD='1', KLINK_UNIFIED_PROFILE=PROFILE,
               KLINK_UNIFIED_INSTANCE=instance, KLINK_SESSION_NAMESPACE='repo_'+instance,
               KLINK_HR_UPSTREAM=core, KLINK_UNIFIED_ORIGINS=origins, KLINK_ALLOWED_ORIGINS=origins,
               PYTHONIOENCODING='utf-8')
    setup = [sys.executable, str(ROOT/'scripts/prepare_hr_personal_demo.py')]
    if (personal/'personal.sqlite3').is_file():
        setup.append('--upgrade')
    subprocess.run(setup, cwd=ROOT, env=env, check=True)
    subprocess.run([sys.executable, '-m', 'scripts.seed_repository_onboarding'], cwd=ROOT, env=env, check=True)

    with ExitStack() as cleanup:
        services = []
        for name, port, module, health, field, value in (
            ('core', args.core_port, 'server.app:app', core+'/api/benefits/hr/capabilities', 'unified_profile', PROFILE),
            ('gateway', args.port, 'operations.unified:app', origin+'/api/unified/health', 'instance', instance),
        ):
            log = cleanup.enter_context((state/f'{name}.log').open('ab'))
            process = subprocess.Popen(
                [sys.executable, '-m', 'uvicorn', module, '--host', LOOPBACK, '--port', str(port),
                 '--no-access-log', '--no-proxy-headers'],
                cwd=ROOT, env=env, stdout=log, stderr=log,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            services.append(process)
            cleanup.callback(stop, process)
            wait_for_service(process, health, field, value)

        print(f'채팅 화면 {origin}/hr/assistant', flush=True)
        print(f'시연 계정 안내 파일 {personal / "demo-access.json"}', flush=True)
        print(f'시연 입사 안내 접속 키 파일 {onboarding_access}', flush=True)
        try:
            while all(process.poll() is None for process in services):
                time.sleep(1)
        except KeyboardInterrupt:
            return
        raise SystemExit('시연 서버가 종료되었습니다. 상태 폴더의 서버 로그를 확인해 주세요.')


if __name__ == '__main__':
    main()
