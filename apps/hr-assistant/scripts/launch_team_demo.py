"""Launch the team reproduction with versioned source files and a fresh demo DB."""
from argparse import ArgumentParser
from hashlib import sha256
import os
from pathlib import Path
import secrets
import subprocess
import sys

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
MODEL_SETTINGS = ('OPENAI_API_KEY','OPENAI_MODEL','KLINK_LLM_MODEL')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--assets', type=Path, required=True, help='Unpacked forms and RAG asset package')
    parser.add_argument('--model-env-file', type=Path, help='Private file containing only the model settings for this demo')
    parser.add_argument('--encoder-python', type=Path, help='Interpreter for a new local encoder if one is not running')
    parser.add_argument('--port', type=int, default=18890)
    parser.add_argument('--core-port', type=int, default=18892)
    parser.add_argument('--encoder-port', type=int, default=8841)
    parser.add_argument('--state-root', type=Path, default=ROOT/'.demo-logs/team-demo')
    args = parser.parse_args()

    ports = (args.port, args.core_port, args.encoder_port)
    if len(set(ports)) != 3 or any(not 1024 <= port <= 65535 for port in ports):
        parser.error('Use three different ports between 1024 and 65535.')

    assets = args.assets.resolve()
    forms, rag = assets/'forms', assets/'rag'
    originals = rag/'source-originals'
    if not forms.is_dir() or not originals.is_dir():
        parser.error('The assets directory must contain forms/ and rag/source-originals/.')
    if not (ROOT/'web/dist/index.html').is_file():
        parser.error('Build the web app before launching.')
    state = args.state_root.resolve()
    state.mkdir(parents=True, exist_ok=True)
    logs = state/('.demo-logs/unified' if args.port == 8870 else f'.demo-logs/unified-{args.port}')
    access = state/'onboarding-access.txt'
    try:
        with access.open('x',encoding='utf-8') as stream:
            stream.write(secrets.token_urlsafe(24))
        access.chmod(0o600)
    except FileExistsError:
        pass

    env = {name: value for name,value in os.environ.items()
           if not name.upper().startswith(('KLINK_','OPENAI_','SUPABASE_','GMAIL_','NAVER_'))}
    from_file = {}
    if args.model_env_file:
        if not args.model_env_file.is_file():
            parser.error('The model settings file does not exist.')
        from_file = dotenv_values(args.model_env_file)
    for name in MODEL_SETTINGS:
        value = from_file.get(name) or os.getenv(name)
        if value:
            env[name] = value
    if args.encoder_python:
        env['KLINK_HR_ENCODER_PYTHON'] = str(args.encoder_python.resolve())
    env.update(KLINK_ENV_FILE=os.devnull,KLINK_GMAIL_OUTREACH_ENV_FILE=os.devnull,
               KLINK_ONBOARDING_ENV_FILE=os.devnull,KLINK_ONBOARDING_DELIVERY='preview',
               KLINK_ONBOARDING_WELCOME_PROVIDER='gmail',KLINK_ONBOARDING_GMAIL_SENDER='onboarding@klink-demo.test',
               KLINK_ONBOARDING_ACCESS_SHA256=sha256(access.read_bytes()).hexdigest(),
               KLINK_HR_DATA_MODE='LOCAL_EMPLOYEE_DEMO',KLINK_HR_SEPARATE_PORTAL_LOGINS='1',
               KLINK_HR_WORKSPACE=str(rag),KLINK_HR_ORIGINALS_DIR=str(originals),
               KLINK_OPERATIONS_DATA=str(logs/'operations-data'),
               PYTHONIOENCODING='utf-8')

    subprocess.run([sys.executable,'scripts/install_reviewed_forms.py',str(forms)],cwd=ROOT,env=env,check=True)
    subprocess.run([sys.executable,'-m','scripts.seed_repository_onboarding'],cwd=ROOT,env=env,check=True)
    launch = [sys.executable,'scripts/launch_hr_integrated.py','--employee-db','--no-direct-rule-answers','--no-open',
              '--state-root',str(state),'--port',str(args.port),'--core-port',str(args.core_port),
              '--encoder-port',str(args.encoder_port)]
    subprocess.run(launch,cwd=ROOT,env=env,check=True)
    print(f'Local demo logins: {state / ".demo-logs/unified/personal/demo-access.json"}')
    print(f'Local onboarding access key: {access}')


if __name__ == '__main__':
    main()
