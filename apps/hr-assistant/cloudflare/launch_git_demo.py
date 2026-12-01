"""Run the repository's shareable HR demo with a fresh local database."""

from argparse import ArgumentParser
import os
from pathlib import Path
from shutil import which
import socket
import subprocess
from uuid import uuid4

from prepare_local import APP, HERE, read_json
from prepare_ocr import RELEASES
from prepare_statutory_forms import stage as stage_statutory_forms
from prepare_team_demo import build
from stage_team_chat import stage as stage_chat


LOCAL = HERE / ".local"
READY = "git-demo-ready"
WRANGLER = "wrangler@4.169.1"


def run(*args):
    env = {
        key: value for key, value in os.environ.items()
        if not key.upper().startswith(("CLOUDFLARE_", "CF_", "KLINK_", "GMAIL_", "OPENAI_", "SUPABASE_"))
    }
    env["CLOUDFLARE_INCLUDE_PROCESS_ENV"] = "false"
    subprocess.run([str(arg) for arg in args], cwd=HERE, env=env, check=True)


def prepare(npm, npx):
    web = APP / "web"
    dependencies = LOCAL / "ocr-deps-6"
    dependencies.mkdir(parents=True, exist_ok=True)
    run(npm, "--prefix", web, "ci", "--no-audit", "--no-fund")
    run(npm, "--prefix", web, "run", "build")
    run(npm, "--prefix", HERE, "ci", "--ignore-scripts", "--no-audit", "--no-fund")
    run(npm, "--prefix", dependencies, "install", "--save-exact", "--ignore-scripts", "--no-audit", "--no-fund",
        *(f"{name}@{version}" for name, version in RELEASES.items()))

    snapshot = Path(build("git-local", str(uuid4()), dependencies, local_only=True)["directory"])
    stage_chat(snapshot, web / "dist")
    stage_statutory_forms(snapshot)
    seed = snapshot / "seed.sql"
    with seed.open("a", encoding="utf-8", newline="\n") as output:
        output.write("\n" + (snapshot / "statutory-forms.sql").read_text(encoding="utf-8"))
    run(npx, "--yes", WRANGLER, "d1", "execute", "DB", "--local", "--config", snapshot / "wrangler.json",
        "--persist-to", snapshot / "state", "--file", seed)
    (snapshot / READY).touch()
    return snapshot


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18890)
    parser.add_argument("--snapshot", type=Path, help="이전에 실행한 로컬 시연 폴더")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("1024 이상 65535 이하의 로컬 포트를 지정해 주세요.")
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", args.port))
        except OSError:
            parser.error("사용 중인 포트입니다. --port에 다른 포트를 지정해 주세요.")
    suffix = ".cmd" if os.name == "nt" else ""
    npm, npx = which("npm" + suffix), which("npx" + suffix)
    if not npm or not npx:
        parser.error("Node.js에 포함된 npm과 npx가 필요합니다.")
    if args.snapshot:
        snapshot = args.snapshot.resolve()
        if not snapshot.is_relative_to(LOCAL) or not (snapshot / READY).is_file():
            parser.error("이 명령으로 생성한 로컬 시연 폴더를 입력해 주세요.")
        config = read_json(snapshot / "wrangler.json")
        if config["name"] != "klink-hr-git-local" or config["workers_dev"] is not False:
            parser.error("로컬 시연 설정을 확인해 주세요.")
    else:
        snapshot = prepare(npm, npx)
    print(f"채팅 화면 http://127.0.0.1:{args.port}/hr/assistant", flush=True)
    print(f"시연 계정 {snapshot / 'local-accounts.json'}", flush=True)
    print(f"시연 폴더 {snapshot}", flush=True)
    try:
        run(npx, "--yes", WRANGLER, "dev", "--local", "--ip", "127.0.0.1", "--port", args.port,
            "--config", snapshot / "wrangler.json", "--persist-to", snapshot / "state")
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
