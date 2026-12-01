"""Prepare the cloud demo using synthetic records and publisher links."""

import argparse
import hmac
import json
from pathlib import Path
import re
import secrets
import shutil
import tempfile
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from prepare_local import APP, HERE, insert, publisher_keys, read_json, seed
from prepare_ocr import stage_ocr
from prepare_portal import prepare as prepare_portal


MATCHED_FORM_PAGES = {
    "acrc_recruitment_notice": (41, 42, 43, 44, 45, 46, 47, 48),
    "attendance_correction": (27,),
    "bohun_housing_loan": (728,),
    "candidate_submissions": (8,),
    "cooperation_letter": (14,),
    "domestic_travel_expense": (645,),
    "employee_certificate_request": (465,),
    "exit_clearance": (53,),
    "kocca_internal_report": (14, 15),
    "public_trip_report": (17,),
    "purchase_requisition": (10,),
    "staff_self_evaluation": (4, 5),
    "system_access": (11,),
    "training_open_course": (31,),
}


def publisher_catalogs():
    forms = read_json(APP / "server/data/public_forms/catalog.json")["files"]
    catalogs = {
        "minutes_business": ("회의록(기본서식)", forms["minutes_business"]["source"]),
        "meeting_result_business": ("회의결과보고서", forms["meeting_result_business"]["source"]),
        "weekly_business": ("주간 업무실적 보고서", forms["weekly_business"]["source"]),
        "kepco_personnel_guidelines": ("한국전력공사 인사관리지침 HWP", forms["kepco_personnel_guidelines"]["source"]
                                       + "?" + urlencode({"s_word": "인사관리지침", "s_field": "ALL"})),
        "withholding_request": (forms["withholding_request"]["title"],
                                "https://www.kims.re.kr/v17/bbx/board.php?bx_table=05_02&wr_id=1041"),
        "ndsu_onboarding": (forms["ndsu_onboarding"]["title"],
                            "https://www.ndsu.edu/hr/prospective_employee_resources/onboarding"),
    }
    for key, (_, publisher) in catalogs.items():
        url = urlsplit(publisher)
        if url.scheme != "https" or url.hostname != urlsplit(forms[key]["source"]).hostname or url.username or url.password:
            raise ValueError(f"The verified publisher listing changed: {key}")
    return catalogs


def publisher_references(output):
    forms = read_json(APP / "server/data/public_forms/catalog.json")["files"]
    for key, (title, publisher) in publisher_catalogs().items():
        output.write(seed(insert("team_form_catalog_refs", key, title, publisher)))
    for key, pages in MATCHED_FORM_PAGES.items():
        record = forms[key]
        url = urlsplit(record["source"])
        if url.scheme != "https" or not url.hostname or url.username or url.password:
            raise ValueError(f"Invalid form publisher link: {key}")
        target = url._replace(fragment=f"page={pages[0]}").geturl()
        page_label = ", ".join(map(str, pages))
        output.write(seed(insert("team_form_pages", key, record["title"], target, page_label)))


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


def build(subdomain, database_id, ocr_dependencies, *, local_only=False):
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
        publisher_references(output)
        onboarding(output)
        for username, label, role in (("hr.b", "일반 사용자", "employee"), ("hr.a", "인사담당자", "hr_staff")):
            password = secrets.token_urlsafe(24)
            digest = hmac.digest(pepper.encode(), f"password:{username}:{password}".encode(), "sha256").hex()
            output.write(seed(insert("demo_accounts", username, label, role, digest)))
            accounts.append(dict(username=username, password=password, role=role))
    (snapshot / ".dev.vars").write_text(f"AUTH_PEPPER={pepper}\n", encoding="ascii")
    (snapshot / "local-accounts.json").write_text(json.dumps(accounts), encoding="utf-8")
    configuration = {
        "name": "klink-hr-git-local" if local_only else "hr-demo",
        "main": "../../worker.mjs", "compatibility_date": "2026-11-30",
        "workers_dev": not local_only, "preview_urls": False,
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
