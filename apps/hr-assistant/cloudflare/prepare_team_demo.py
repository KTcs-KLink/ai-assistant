"""Prepare the cloud demo using synthetic records and publisher links."""

import argparse
import hmac
import json
from pathlib import Path
import re
import secrets
import shutil
import tempfile
from urllib.parse import urlsplit
from uuid import UUID

from prepare_local import APP, HERE, insert, publisher_keys, read_json, seed
from prepare_ocr import stage_ocr
from prepare_portal import prepare as prepare_portal


def publisher_catalogs(output):
    forms = read_json(APP / "server/data/public_forms/catalog.json")["files"]
    titles = {"minutes_business": "회의록(기본서식)", "meeting_result_business": "회의결과보고서",
              "weekly_business": "주간 업무실적 보고서"}
    for key, title in titles.items():
        publisher = forms[key]["source"]
        if urlsplit(publisher).scheme != "https" or urlsplit(publisher).hostname != "www.bizinfo.go.kr":
            raise ValueError("The verified Business Info listing changed")
        output.write(seed(insert("team_form_catalog_refs", key, title, publisher)))


def linked_forms(output):
    forms = read_json(APP / "server/data/public_forms/catalog.json")["files"]
    for key in sorted(publisher_keys()):
        item = forms[key]
        url = urlsplit(item["source"])
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError(f"Invalid publisher link: {key}")
        title = item.get("title") or item["filename"]
        output.write(seed(insert("team_form_links", key, title, item["source"], item["sha256"])))


def onboarding(output):
    fixture = read_json(APP / "demo-data/new-hires.json")
    if fixture["synthetic"] is not True:
        raise ValueError("Choose the synthetic repository onboarding fixture")
    for number, row in enumerate(fixture["entries"], 1):
        body = (
            f"{row['name']}님, 반갑습니다.\n\n첫 출근 안내\n"
            f"시간 {row['first_day_time']}\n장소 {row['first_day_place']}\n"
            f"준비 서류 {row['preparation']}\n\n"
            f"입사일 {fixture['starts_on']}\n배치 부서 {row['department']}\n"
            "이용할 수 있는 복지 제도와 신청 방법은 인사 담당자에게 확인해 주세요."
        )
        output.write(seed(insert("team_onboarding_previews", row["hire_number"], fixture["starts_on"],
                                 row["name"], row["department"], f"newhire-{number:02d}@klink-demo.test",
                                 "[K:LINK 시연] 첫 출근 안내", body)))


def build(subdomain, database_id, ocr_dependencies):
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", subdomain):
        raise ValueError("Use the registered Workers account subdomain")
    database_id = str(UUID(database_id))
    host = f"hr-demo.{subdomain}.workers.dev"
    local_root = HERE / ".local"
    local_root.mkdir(exist_ok=True)
    snapshot = Path(tempfile.mkdtemp(prefix="team-", dir=local_root))
    shutil.copytree(HERE / "public", snapshot / "assets")
    pepper = secrets.token_hex(32)
    accounts = []
    with (snapshot / "seed.sql").open("w", encoding="utf-8", newline="\n") as output:
        for filename in ("schema.sql", "team_schema.sql", "mail_schema.sql", "recruitment_schema.sql",
                         "recruitment_inbox_schema.sql", "team_authorized_assets.sql"):
            output.write((HERE / filename).read_text(encoding="utf-8") + "\n")
        linked_forms(output)
        publisher_catalogs(output)
        onboarding(output)
        for username, label, role in (("hr.b", "일반 사용자", "employee"), ("hr.a", "인사담당자", "hr_staff")):
            password = secrets.token_urlsafe(24)
            digest = hmac.digest(pepper.encode(), f"password:{username}:{password}".encode(), "sha256").hex()
            output.write(seed(insert("demo_accounts", username, label, role, digest)))
            accounts.append(dict(username=username, password=password, role=role))
    (snapshot / ".dev.vars").write_text(f"AUTH_PEPPER={pepper}\n", encoding="ascii")
    (snapshot / "local-accounts.json").write_text(json.dumps(accounts), encoding="utf-8")
    configuration = {
        "name": "hr-demo", "main": "../../worker.mjs", "compatibility_date": "2026-11-30",
        "workers_dev": True, "preview_urls": False,
        "vars": {"KLINK_RUNTIME_SCOPE": "TEAM_CLOUD_DEMO", "KLINK_TEAM_HOST": host},
        "assets": {"directory": "./assets", "binding": "ASSETS", "run_worker_first": True},
        "d1_databases": [{"binding": "DB", "database_name": "klink-hr-team-demo", "database_id": database_id}],
        "observability": {"enabled": False},
    }
    (snapshot / "wrangler.json").write_text(json.dumps(configuration, indent=2), encoding="utf-8")
    prepare_portal(snapshot)
    with (snapshot / "seed.sql").open("a", encoding="utf-8", newline="\n") as output:
        for filename in ("portal.sql", "ledger.sql"):
            output.write((snapshot / filename).read_text(encoding="utf-8"))
    stage_ocr(ocr_dependencies, snapshot)
    guide = [f"K:LINK Workers 팀 시연\nhttps://{host}/", ""]
    for account in accounts:
        label = "인사담당자" if account["role"] == "hr_staff" else "일반 사용자"
        guide.extend([label, f"계정 {account['username']}", f"비밀번호 {account['password']}", ""])
    (snapshot / "KLINK-Workers-팀-접속안내.txt").write_text("\n".join(guide), encoding="utf-8")
    return {"directory": str(snapshot), "host": host}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("subdomain")
    parser.add_argument("database_id")
    parser.add_argument("--ocr-dependencies", type=Path, default=HERE / ".local/ocr-deps-6")
    args = parser.parse_args()
    print(json.dumps(build(args.subdomain, args.database_id, args.ocr_dependencies)))
