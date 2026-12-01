"""Verify a scheduled recruitment email receipt with an isolated synthetic Gmail message."""

import argparse
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import SMTP
from hashlib import sha256
import json
from pathlib import Path
import re
import time
from uuid import uuid4

import httpx

from configure_recruitment_inbox import MAILBOX, gmail_connection, recruitment_address
from configure_team_mail import registered_gmail, snapshot_directory
from prepare_local import read_json
from verify_portal import api
from verify_team_demo import SESSION, expect


def message(recipient, job, fake_email, content):
    mail = EmailMessage(policy=SMTP)
    mail["To"] = recipient
    mail["From"] = fake_email
    mail["Subject"] = "KLINK-APPLY " + job
    mail["Message-ID"] = "<klink-qa-" + uuid4().hex + "@example.test>"
    mail.set_content("시연 이름: 가상 지원자\n시연 이메일: " + fake_email + "\n")
    mail.add_attachment(content, maintype="application", subtype="pdf", filename="시연 지원서.pdf")
    return mail.as_bytes()


def append(settings, payload, mailbox_uids):
    with gmail_connection(settings) as box:
        status, _ = box.append(MAILBOX, None, None, payload)
        assert status == "OK"
        data = box.response("APPENDUID")[1][0]
        match = re.fullmatch(rb"(\d+) (\d+)", data)
        assert match is not None, "The synthetic message UID was not returned"
        value = (int(match[1]), int(match[2]))
        mailbox_uids.append(value)
        return value


def ensure_unread(settings, entry):
    with gmail_connection(settings) as box:
        assert box.select(MAILBOX, readonly=True)[0] == "OK"
        assert int(box.response("UIDVALIDITY")[1][0]) == entry[0]
        status, flags = box.uid("FETCH", str(entry[1]), "(FLAGS)")
        assert status == "OK" and flags and isinstance(flags[0], bytes) and b"\\Seen" not in flags[0]


def remove_synthetic(settings, entries):
    if not entries:
        return
    with gmail_connection(settings) as box:
        assert box.select(MAILBOX)[0] == "OK"
        validity = int(box.response("UIDVALIDITY")[1][0])
        for original_validity, uid in entries:
            if validity != original_validity:
                raise RuntimeError("The dedicated Gmail label UID changed")
            assert box.uid("STORE", str(uid), "+FLAGS.SILENT", r"(\Deleted)")[0] == "OK"
            assert box.uid("EXPUNGE", str(uid))[0] == "OK"
        box.unselect()


def login(client, account):
    response = expect(client.post(SESSION + "/personal-login", json={
        key: account[key] for key in ("username", "password")
    }), 200)
    assert response.json()["portal_role"] == account["role"]


def poll(owner):
    for _ in range(12):
        result = api(owner, "recruitment/inbox/poll", {"confirmed": True}).json()
        if not result.get("busy"):
            assert result.get("authenticated") and result.get("outcome") == "checked", result
            return result
        time.sleep(3)
    raise TimeoutError("The scheduled intake did not release its lease")


def wait_scheduled(owner, staff, route, after, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        run = api(owner, "recruitment/inbox").json().get("run") or {}
        receipts = api(staff, route + "/receipts").json()["items"]
        if receipts and (run.get("last_scheduled_finished") or 0) >= after:
            return run, receipts
        time.sleep(15)
    raise TimeoutError("The scheduled Worker did not receive the synthetic message within the allotted time")


def verify(snapshot, project, logs, seconds):
    directory, config = snapshot_directory(snapshot)
    settings = registered_gmail(project, logs)
    origin = "https://" + config["vars"]["KLINK_TEAM_HOST"]
    accounts = {item["role"]: item for item in read_json(directory / "local-accounts.json")}
    option = dict(base_url=origin, headers={"Origin": origin}, timeout=38, trust_env=False)
    ids = []
    with httpx.Client(**option) as ordinary, httpx.Client(**option) as staff, httpx.Client(**option) as owner:
        job = None
        try:
            login(ordinary, accounts["employee"])
            login(staff, accounts["hr_staff"])
            login(owner, read_json(directory / "mail-approval-account.json"))
            api(ordinary, "recruitment/inbox", status=403)
            api(staff, "recruitment/inbox/poll", {"confirmed": True}, 403)
            inbox = api(staff, "recruitment/inbox").json()
            assert inbox["configured"] and not inbox["can_poll"] and inbox["address"] == recruitment_address(settings.sender)
            date = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
            job = api(staff, "recruitment/publish", {"confirmed": True, "values": {
                "role": "채용 이메일 자동 접수 검증", "department": "가상 지원팀", "duties": "시연 PDF 접수",
                "requirements": "가상 서류", "employment": "시연", "start": date, "end": date,
                "apply": "시연 접수", "documents": "시연 지원서 PDF",
            }}, 201).json()["id"]
            route = "recruitment/" + job
            poll(owner)
            assert api(staff, route + "/receipts").json()["items"] == []
            print(json.dumps({"gmail_authenticated_from_worker": True, "automatic_receipt_pending": True}), flush=True)

            source = (directory / "cloud-certificate.pdf").read_bytes()
            fake = "qa-" + uuid4().hex + "@example.test"
            payload = message(inbox["address"], job, fake, source)
            after = int(time.time())
            accepted = append(settings, payload, ids)
            run, items = wait_scheduled(owner, staff, route, after, seconds)
            assert len(items) == 1 and items[0]["email"] == fake and items[0]["channel"] == "gmail"
            assert items[0]["hash"] == sha256(source).hexdigest()
            assert expect(staff.get(items[0]["path"]), 200).content == source
            ensure_unread(settings, accepted)
            print(json.dumps({"scheduled_receipt": True, "pdf_digest_unchanged": True}), flush=True)

            append(settings, message(inbox["address"], job, fake, source), ids)
            duplicate = poll(owner)
            assert duplicate["duplicate"] >= 1
            append(settings, message(inbox["address"], str(uuid4()), fake, source), ids)
            skipped = poll(owner)
            assert skipped["skipped"] >= 1
            assert len(api(staff, route + "/receipts").json()["items"]) == 1
            return {
                "origin": origin, "gmail_authenticated_from_worker": True,
                "scheduled_receipt": True, "last_scheduled_run": run["last_scheduled_finished"],
                "attachment_digest_match": True, "duplicate_rejected": True,
                "unmatched_job_rejected": True, "test_mail_remained_unread": True,
                "email_outbound_messages_sent": 0, "authorization_boundary_verified": True,
                "closed_qa_job": job,
            }
        finally:
            try:
                if job:
                    api(staff, "recruitment/" + job + "/close", {"confirmed": True})
            finally:
                try:
                    remove_synthetic(settings, ids)
                finally:
                    for client in (owner, staff, ordinary):
                        client.delete(SESSION)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("project", type=Path)
    parser.add_argument("live_logs", type=Path)
    parser.add_argument("--scheduled-wait", type=int, default=900)
    args = parser.parse_args()
    result = json.dumps(verify(args.snapshot, args.project, args.live_logs, args.scheduled_wait), ensure_ascii=False, indent=2)
    (args.snapshot / "recruitment-inbox-cloud-verification.json").write_text(result + "\n", encoding="utf-8")
    print(result)
