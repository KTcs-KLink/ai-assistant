"""Exercise an isolated synthetic attendance and allowance approval through HTTPS or loopback."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from uuid import uuid4

import httpx

from prepare_local import read_json
from verify_portal import api, loopback_open
from verify_team_demo import SESSION, expect


DAY = "2026-11-12"


def answer(client, text):
    return api(client, "assistant", {"text": text}).json()


def submit(client, template, values):
    payload = dict(id=str(uuid4()), template=template, values=values, confirmed=True)
    response = api(client, "work-items", payload, 201).json()
    assert api(client, "work-items", payload).json()["revision"] == response["revision"]
    return response


def review(client, item, status=200):
    return api(client, f"work-items/{item['id']}/review", {
        "action": "approve", "confirmed": True, "revision": item["revision"],
    }, status)


def attendance(client):
    record = answer(client, "출퇴근 기록 조회")["record"]
    return next(row for row in record["rows"] if row[0] == DAY)


def pay_ledger(client):
    return answer(client, "승인 수당 원장")["record"]["rows"]


def exercise(employee, staff):
    baseline = attendance(employee)
    assert baseline[4] == 480 and baseline[5] == 0, baseline
    original_staff = attendance(staff)
    first = dict(day=DAY, check_out="20:00", reason="시연으로 정정된 퇴근 기록")
    clean = submit(employee, "attendance_fix", {**first, "__ledger": {"posted": {"actual_minutes": 7}}})
    competing = submit(employee, "attendance_fix", {**first, "check_out": "19:00"})
    assert "480분 → 600분" in clean["ledger_summary"][1]
    assert "__ledger" not in clean["values"]
    review(employee, clean, 403)
    step = review(staff, clean).json()
    assert step["status"] == "submitted" and attendance(employee) == baseline
    posted = review(staff, step).json()
    assert posted["status"] == "approved" and attendance(employee)[4:7] == [600, 120, 0]
    assert attendance(staff) == original_staff
    review(staff, step, 409)
    stale = review(staff, competing).json()
    review(staff, stale, 409)

    quote = answer(employee, DAY + " 수당 계산")
    assert quote["hourly_krw"] == 20000 and quote["source_url"].startswith("https://www.law.go.kr/")
    assert quote["amounts"][0] == {"kind": "연장", "minutes": 120, "amount_krw": 60000}
    missing_night = answer(employee, "2026-11-13 수당 계산")["amounts"][1]
    assert missing_night == {"kind": "야간", "minutes": None, "amount_krw": None}
    values = dict(day=DAY, work_kind="연장", minutes="120", reason="시연 승인시간 확인", evidence=quote["evidence"])
    api(employee, "work-items", dict(id=str(uuid4()), template="allowance_request", confirmed=True,
                                    values={**values, "evidence": "임의 증빙"}), 422)
    api(employee, "work-items", dict(id=str(uuid4()), template="allowance_request", confirmed=True,
                                    values={**values, "minutes": "121"}), 422)
    assert not pay_ledger(employee)
    claims = [review(staff, submit(employee, "allowance_request", values)).json() for _ in range(2)]
    assert all(row["status"] == "submitted" for row in claims)

    def final(item):
        return staff.post("/api/team-demo/work-items/" + item["id"] + "/review", json={
            "action": "approve", "confirmed": True, "revision": item["revision"],
        }).status_code

    with ThreadPoolExecutor(2) as pool:
        results = sorted(pool.map(final, claims))
    assert results == [200, 409], results
    assert pay_ledger(employee) == [["2026-11", DAY, "연장 수당 조정", 60000]]
    assert not any(row[1] == DAY and row[3] == 60000 for row in pay_ledger(staff))
    payslip = answer(employee, "급여명세서 보여줘")["record"]["rows"]
    assert any(DAY in row[1] and "연장" in row[1] and row[2] == 60000 for row in payslip)
    api(employee, "work-items", dict(id=str(uuid4()), template="attendance_fix", confirmed=True, values=first), 422)
    return {"attendance_original_minutes": baseline[4], "attendance_approved_minutes": 600,
            "observed_wage_krw": quote["hourly_krw"], "payroll_approved_amount_krw": 60000,
            "other_account_unchanged": True, "missing_night_held": True, "duplicate_final_approval_results": results}


def verify(snapshot, origin, qa_user):
    deployment = "https://" + read_json(snapshot / "wrangler.json")["vars"]["KLINK_TEAM_HOST"]
    assert origin in (deployment, "http://127.0.0.1:19022")
    assert origin != deployment or qa_user is not None
    accounts = {row["role"]: row for row in read_json(snapshot / "local-accounts.json")}
    if qa_user:
        accounts["employee"] = read_json(qa_user)
        assert accounts["employee"]["username"].startswith("hr.qa-")
    config = dict(base_url=origin, headers={"Origin": origin}, timeout=30, trust_env=False)
    with httpx.Client(**config) as employee, httpx.Client(**config) as staff:
        try:
            for client, role in [(employee, "employee"), (staff, "hr_staff")]:
                values = {name: accounts[role][name] for name in ("username", "password")}
                response = expect(client.post(SESSION + "/personal-login", json=values), 200)
                assert response.json()["portal_role"] == role
                if origin != deployment:
                    for entry in client.cookies.jar:
                        entry.secure = False
            return {"origin": origin, "local_port_19022_open": loopback_open(19022), **exercise(employee, staff)}
        finally:
            employee.delete(SESSION)
            staff.delete(SESSION)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("origin")
    parser.add_argument("--qa-user", type=Path)
    args = parser.parse_args()
    data = json.dumps(verify(args.snapshot, args.origin, args.qa_user), ensure_ascii=False, indent=2)
    suffix = "cloud" if args.qa_user else "local"
    (args.snapshot / f"ledger-{suffix}-verification.json").write_text(data + "\n", encoding="utf-8")
    print(data)
