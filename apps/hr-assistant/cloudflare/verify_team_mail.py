"""Verify live Gmail authentication and the approval gates without sending any mail."""

import argparse
import json
from pathlib import Path
from uuid import uuid4

import httpx

from prepare_local import read_json
from verify_portal import api
from verify_team_demo import SESSION, expect


def verify(snapshot):
    origin = "https://" + read_json(snapshot / "wrangler.json")["vars"]["KLINK_TEAM_HOST"]
    staff_login = next(row for row in read_json(snapshot / "local-accounts.json") if row["role"] == "hr_staff")
    employee_login = read_json(snapshot / "ledger-qa-account.json")
    approver_login = read_json(snapshot / "mail-approval-account.json")
    config = dict(base_url=origin, headers={"Origin": origin}, timeout=30, trust_env=False)
    with httpx.Client(**config) as employee, httpx.Client(**config) as staff, httpx.Client(**config) as approver:
        row = None
        path = None
        cancelled = False
        try:
            for client, account in ((employee, employee_login), (staff, staff_login), (approver, approver_login)):
                response = expect(client.post(SESSION + "/personal-login", json={
                    key: account[key] for key in ("username", "password")
                }), 200)
                assert response.json()["portal_role"] == account["role"]
            assert not api(employee, "mail").json()["can_review"]
            assert not api(staff, "mail").json()["can_review"]
            assert api(approver, "mail").json()["can_review"]
            api(staff, "mail/connection", {}, 403)
            connection = api(approver, "mail/connection", {}).json()
            assert connection["configured"] and not connection["delivery_attempted"] and connection["departments"] > 0
            draft = api(employee, "assistant", {
                "text": "메일 보내줘", "mail_context": "연차 잔여 시간을 확인하는 절차 문의",
            }).json()
            assert draft["department"] == "hr_operations" and "연차" in draft["body"]
            body = {"id": str(uuid4()), "department": draft["department"], "subject": "시연 검증용 · 발송하지 않음",
                    "body": draft["body"], "recipient": "outside@example.test"}
            api(employee, "mail", {**body, "confirmed": False}, 422)
            row = api(employee, "mail", {**body, "confirmed": True}, 201).json()
            path = "mail/" + row["id"]
            assert row["recipient"] == next(entry["email"] for entry in draft["departments"] if entry["id"] == draft["department"])
            assert row["status"] == "awaiting_approval"
            decision = {"confirmed": True, "revision": row["revision"], "digest": row["digest"]}
            assert not any(entry["id"] == row["id"] for entry in api(staff, "mail").json()["items"])
            assert any(entry["id"] == row["id"] for entry in api(approver, "mail").json()["items"])
            api(employee, path + "/approve", decision, 403)
            api(staff, path + "/approve", decision, 403)
            api(approver, path + "/approve", {**decision, "confirmed": False}, 422)
            api(approver, path + "/approve", {**decision, "digest": "0" * 64}, 409)
            cancelled = api(employee, path + "/cancel", {"confirmed": True, "revision": row["revision"]}).json()["status"] == "cancelled"
            assert cancelled
            api(approver, path + "/approve", decision, 409)
        finally:
            if row and not cancelled:
                api(employee, path + "/cancel", {"confirmed": True, "revision": row["revision"]})
            for client in (employee, staff, approver):
                client.delete(SESSION)
    return {"origin": origin, "gmail_authentication_from_worker": connection["authenticated"],
            "verified_department_count": connection["departments"], "non_approvers_denied": True,
            "modified_approval_denied": True, "draft_cancelled": True, "messages_sent": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    result = json.dumps(verify(args.snapshot), ensure_ascii=False, indent=2)
    (args.snapshot / "mail-cloud-verification.json").write_text(result + "\n", encoding="utf-8")
    print(result)
