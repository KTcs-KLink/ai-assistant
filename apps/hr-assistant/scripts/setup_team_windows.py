"""Prepare and start the K:LINK team demo on Windows."""

from argparse import ArgumentParser
from getpass import getpass
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


ROOT = Path(__file__).resolve().parents[1]
ASSET_MANIFEST = ROOT / 'demo-data/team-assets-manifest.json'
MANIFEST_NAME = 'asset-manifest.json'
MODEL_CHECK = """
from dotenv import dotenv_values
import os
import sys

values = dotenv_values(sys.argv[1])
def configured(name):
    return (values.get(name) or os.environ.get(name, '')).strip()

if not configured('OPENAI_API_KEY') or not any(configured(name) for name in ('OPENAI_MODEL', 'KLINK_LLM_MODEL')):
    sys.exit(1)
"""
DIRECTML_CHECK = """
import torch_directml
if not any('NVIDIA' in torch_directml.device_name(i) for i in range(torch_directml.device_count())):
    raise SystemExit('DirectML에서 NVIDIA GPU를 찾지 못했습니다.')
"""


def verify_assets_directory(directory, expected):
    directory = directory.resolve()
    manifest = json.loads((directory / MANIFEST_NAME).read_bytes())
    if manifest != expected:
        raise ValueError('설치 자료의 목록이 이 Git 버전과 일치하지 않습니다.')
    for name, spec in expected['files'].items():
        path = directory / name
        if not path.resolve().is_relative_to(directory) or not path.is_file() or path.stat().st_size != spec['bytes']:
            raise ValueError(f'설치 자료를 확인해 주세요. {name}')
        with path.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != spec['sha256']:
                raise ValueError(f'설치 자료의 SHA-256이 다릅니다. {name}')


def copy_verified_asset(archive, entry, spec, destination):
    if entry.file_size != spec['bytes'] or stat.S_ISLNK(entry.external_attr >> 16):
        raise ValueError(f'ZIP 항목이 자료 목록과 다릅니다. {entry.filename}')
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = sha256()
    size = 0
    with archive.open(entry) as source, destination.open('xb') as output:
        while chunk := source.read(1024 * 1024):
            size += len(chunk)
            if size > spec['bytes']:
                raise ValueError(f'ZIP 항목의 크기가 다릅니다. {entry.filename}')
            digest.update(chunk)
            output.write(chunk)
    if size != spec['bytes'] or digest.hexdigest() != spec['sha256']:
        raise ValueError(f'ZIP 항목의 SHA-256이 다릅니다. {entry.filename}')


def prepare_assets(source, state, expected):
    if source.is_dir():
        verify_assets_directory(source, expected)
        return source

    files = expected['files']
    with ZipFile(source) as archive:
        entries = [entry for entry in archive.infolist() if not entry.is_dir()]
        by_name = {entry.filename: entry for entry in entries}
        if len(entries) != len(by_name) or set(by_name) != set(files) | {MANIFEST_NAME}:
            raise ValueError('forms, rag, asset-manifest.json이 들어 있는 자료 ZIP을 선택해 주세요.')
        if by_name[MANIFEST_NAME].file_size > 256 * 1024:
            raise ValueError('자료 ZIP의 파일 목록이 너무 큽니다.')
        manifest = archive.read(MANIFEST_NAME)
        if json.loads(manifest) != expected:
            raise ValueError('자료 ZIP의 버전이 이 Git 버전과 일치하지 않습니다.')

        destination = state / 'assets'
        if destination.exists():
            verify_assets_directory(destination, expected)
            return destination
        state.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(state).free < sum(item['bytes'] for item in files.values()) + len(manifest):
            raise ValueError('자료 ZIP을 풀 공간이 부족합니다. 이미 풀어 둔 자료 폴더를 지정할 수도 있습니다.')
        with TemporaryDirectory(dir=state, prefix='assets-') as temporary:
            unpacked = Path(temporary) / 'verified'
            for name, spec in files.items():
                copy_verified_asset(archive, by_name[name], spec, unpacked / name)
            (unpacked / MANIFEST_NAME).write_bytes(manifest)
            try:
                unpacked.rename(destination)
            except FileExistsError:
                verify_assets_directory(destination, expected)
        return destination


def run(*args, env=None):
    subprocess.run([str(arg) for arg in args], cwd=ROOT, env=env, check=True)


def install_python(directory, requirements):
    python = directory / 'Scripts/python.exe'
    if not python.is_file():
        run(sys.executable, '-m', 'venv', directory)
    run(python, '-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', requirements)
    return python


def model_environment(python, config):
    if config:
        result = subprocess.run([str(python), '-c', MODEL_CHECK, str(config)], cwd=ROOT)
        if result.returncode != 0:
            raise ValueError('GPT 설정 파일에 OPENAI_API_KEY와 모델 이름을 입력해 주세요.')
        return None
    env = os.environ.copy()
    if not env.get('OPENAI_API_KEY', '').strip():
        if not sys.stdin.isatty():
            raise ValueError('비공개 GPT 설정 파일을 --model-env-file로 지정해 주세요.')
        key = getpass('OpenAI API 키를 입력하세요. 입력 내용은 표시되지 않습니다. ').strip()
        if not key:
            raise ValueError('OpenAI API 키가 필요합니다.')
        env['OPENAI_API_KEY'] = key
    if not any(env.get(name, '').strip() for name in ('OPENAI_MODEL', 'KLINK_LLM_MODEL')):
        env['OPENAI_MODEL'] = 'gpt-6-luna'
    return env


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--assets', type=Path, help='전체 시연에 사용할 승인된 자료 ZIP 또는 자료 폴더')
    parser.add_argument('--model-env-file', type=Path, help='서버에만 연결할 비공개 GPT 설정 파일')
    parser.add_argument('--state-root', type=Path, default=ROOT / '.demo-logs/team-windows')
    parser.add_argument('--port', type=int, default=18890)
    parser.add_argument('--core-port', type=int, default=18892)
    parser.add_argument('--encoder-port', type=int, default=8841)
    args = parser.parse_args()
    if sys.platform != 'win32' or sys.version_info[:2] != (3, 11):
        parser.error('Windows에서 py -3.11로 이 명령을 실행해 주세요.')
    node, npm = shutil.which('node.exe'), shutil.which('npm.cmd')
    if not node or not npm:
        parser.error('Node.js 22.12 이상을 설치해 주세요.')
    if not args.assets and args.model_env_file:
        parser.error('--model-env-file은 --assets와 함께 사용합니다.')
    ports = (args.port, args.core_port, args.encoder_port) if args.assets else (args.port,)
    if len(set(ports)) != len(ports) or any(not 1024 <= port <= 65535 for port in ports):
        parser.error('서로 다른 1024~65535 포트를 지정해 주세요.')

    try:
        version = subprocess.check_output([node, '--version'], text=True).strip().removeprefix('v')
        if tuple(map(int, version.split('.')[:2])) < (22, 12):
            raise ValueError('Node.js 22.12 이상을 설치해 주세요.')
        state = args.state_root.resolve()
        model_file = args.model_env_file.resolve() if args.model_env_file else None
        if model_file and not model_file.is_file():
            raise ValueError('비공개 GPT 설정 파일 경로를 확인해 주세요.')
        data = prepare_assets(args.assets.resolve(), state, json.loads(ASSET_MANIFEST.read_bytes())) if args.assets else None
        python = install_python(ROOT / '.venv', 'server/requirements.txt')
        if data is None:
            run(python, 'cloudflare/launch_git_demo.py', '--port', args.port)
            return

        print('재현 자료의 파일 목록과 SHA-256을 확인했습니다.', flush=True)
        env = model_environment(python, model_file)
        encoder = install_python(ROOT / '.demo-logs/team-encoder-venv', 'server/requirements-team-encoder.txt')
        run(encoder, '-c', DIRECTML_CHECK)
        run(encoder, 'scripts/prepare_team_encoder.py')
        run(npm, '--prefix', 'web', 'ci', '--no-audit', '--no-fund')
        run(npm, '--prefix', 'web', 'run', 'build')
        command = [
            python, 'scripts/launch_team_demo.py', '--assets', data, '--encoder-python', encoder,
            '--port', args.port, '--core-port', args.core_port, '--encoder-port', args.encoder_port,
            '--state-root', state,
        ]
        if model_file:
            command.extend(('--model-env-file', model_file))
        run(*command, env=env)
    except (BadZipFile, OSError, ValueError) as error:
        parser.exit(1, f'{error}\n')
    except subprocess.CalledProcessError as error:
        parser.exit(error.returncode, '설치 또는 실행 단계에서 오류가 발생했습니다. 위의 오류 내용을 확인해 주세요.\n')


if __name__ == '__main__':
    main()
