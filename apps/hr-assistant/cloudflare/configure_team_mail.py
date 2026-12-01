"""Provision a private approval login and transfer the existing Gmail setup as a Worker secret."""

import argparse
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys

from prepare_local import APP, HERE, insert, read_json, seed


def snapshot_directory(snapshot):
    directory = snapshot.resolve()
    if not directory.is_relative_to(HERE / ".local"):
        raise ValueError("Use the dedicated team snapshot")
    config = read_json(directory / "wrangler.json")
    if config["vars"]["KLINK_RUNTIME_SCOPE"] != "TEAM_CLOUD_DEMO":
        raise ValueError("Use the dedicated team snapshot")
    return directory, config


def accounts(directory, config, ledger_qa):
    content = (directory / ".dev.vars").read_text(encoding="ascii")
    auth = next(line.partition("=")[2] for line in content.splitlines() if line.startswith("AUTH_PEPPER="))
    if not re.fullmatch(r"[0-9a-f]{64}", auth):
        raise ValueError("Invalid team account configuration")
    if ledger_qa:
        username, label, role, source = f"hr.qa-{secrets.token_hex(6)}", "시연 검증 전용", "employee", "hr.b"
        tag = "ledger-qa-account"
    else:
        username, label, role, source = "hr.mail", "메일 전용 승인자", "hr_staff", "hr.a"
        tag = "mail-approval-account"
    private = directory / f"{tag}.json"
    if private.is_file():
        account = read_json(private)
        username, password = account["username"], account["password"]
    else:
        password = secrets.token_urlsafe(32)
        private.write_text(json.dumps(dict(username=username, password=password, role=role)), encoding="utf-8")
    username_pattern = r"hr\.qa-[0-9a-f]{12}" if ledger_qa else r"hr\.mail"
    if not re.fullmatch(username_pattern, username) or not re.fullmatch(r"[A-Za-z0-9_-]{24,64}", password):
        raise ValueError("Invalid prepared account")
    digest = hmac.digest(auth.encode(), f"password:{username}:{password}".encode(), "sha256").hex()
    commands = seed(insert("demo_accounts", username, label, role, digest))
    commands += "INSERT OR IGNORE INTO team_work_profiles SELECT " + f"'{username}',author,department,employee_id FROM team_work_profiles WHERE username='{source}';\n"
    if ledger_qa:
        commands += f"""INSERT OR IGNORE INTO team_personal_views SELECT '{username}',kind,content FROM team_personal_views WHERE owner='{source}';
INSERT OR IGNORE INTO team_attendance_current
  SELECT '{username}',day,day_type,standard_minutes,check_in_at,check_out_at,break_minutes,actual_minutes,overtime_minutes,night_minutes,revision
  FROM team_attendance_current WHERE owner='{source}' AND revision=1;
INSERT OR IGNORE INTO team_payroll_basis
  SELECT '{username}',period,ordinary_monthly_krw,standard_month_minutes,source_revision FROM team_payroll_basis WHERE owner='{source}';
"""
    else:
        guide = directory / "KLINK-메일-전용승인자-개인용.txt"
        site = config["vars"]["KLINK_TEAM_HOST"]
        guide.write_text(f"K:LINK 메일 전용 승인 계정\nhttps://{site}/\n\n계정 {username}\n비밀번호 {password}\n"
                         "\n이 계정으로만 최종 승인 후 Gmail 발송을 실행할 수 있습니다.\n", encoding="utf-8")
    target = directory / f"{tag}.sql"
    target.write_text(commands, encoding="utf-8")
    return {"account_prepared": True, "schema_file": target.name}


def registered_gmail(canonical_workspace, live_logs):
    workspace = canonical_workspace.resolve()
    logs = live_logs.resolve()
    if not logs.is_relative_to(workspace):
        raise ValueError("The mail configuration must belong to the canonical project")
    os.environ["KLINK_HR_WORKSPACE"] = str(workspace)
    os.environ["KLINK_ONBOARDING_ENV_FILE"] = str(logs / ".env.onboarding")
    os.environ["KLINK_GMAIL_OUTREACH_ENV_FILE"] = str(logs / ".env.gmail-outreach")
    os.environ["WRANGLER_SEND_METRICS"] = "false"
    sys.path.insert(0, str(APP))
    from server.hr_gmail_mail_transport import configuration
    local = configuration()
    if local.mode != "smtp" or not local.sender or not local.app_password:
        raise ValueError("The existing Gmail settings are unavailable")
    return local


def copy_mail_secret(directory, canonical_workspace, live_logs):
    local = registered_gmail(canonical_workspace, live_logs)
    from server.hr_outreach import directory as verified_directory
    book = verified_directory(local)
    if book["synthetic"]:
        raise ValueError("The verified department directory is unavailable")
    departments = [{name: row[name] for name in ("id", "name", "email")} for row in book["entries"]
                   if row["verified"] and not row["email"].casefold().endswith((".invalid", ".test"))]
    if not departments:
        raise ValueError("No verified department addresses are available")
    secret = json.dumps(dict(sender=local.sender, password=local.app_password, revision=book["revision"],
                             departments=departments), ensure_ascii=True, separators=(",", ":"))
    if len(secret.encode("ascii")) > 5_000:
        raise ValueError("The selected directory does not fit the Worker secret")
    cli = shutil.which("npx.cmd") or shutil.which("npx")
    if not cli:
        raise ValueError("The Workers deployment command is unavailable")
    result = subprocess.run([cli, "--yes", "wrangler@4", "secret", "put", "TEAM_GMAIL_OUTREACH",
                             "--config", str(directory / "wrangler.json")],
                            input=(secret + "\n").encode("ascii"), capture_output=True, cwd=HERE, timeout=60, check=False)
    if result.returncode:
        raise RuntimeError("Gmail secret could not be transferred to the team Worker")
    return {"worker_secret_configured": True, "verified_departments": len(departments)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--ledger-qa", action="store_true")
    parser.add_argument("--connect-mail", nargs=2, type=Path, metavar=("PROJECT", "LIVE_LOGS"))
    args = parser.parse_args()
    snapshot, configuration = snapshot_directory(args.snapshot)
    print(json.dumps(copy_mail_secret(snapshot, *args.connect_mail) if args.connect_mail
                     else accounts(snapshot, configuration, args.ledger_qa)))
