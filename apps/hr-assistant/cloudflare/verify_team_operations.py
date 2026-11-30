"""Verify public rules, pinned PDF downloads, and a closed synthetic career posting."""

import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx

from prepare_local import APP, read_json
from prepare_statutory_forms import VERIFIED
from verify_portal import api, loopback_open
from verify_team_demo import FORMS, SESSION, expect


def verify(snapshot, origin):
    worker = "https://" + read_json(snapshot / "wrangler.json")["vars"]["KLINK_TEAM_HOST"]
    assert origin in (worker, "http://127.0.0.1:19022")
    accounts = {item["role"]: item for item in read_json(snapshot / "local-accounts.json")}
    config = dict(base_url=origin, headers={"Origin": origin}, timeout=25, trust_env=False)
    before = loopback_open(19022)
    today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    fields = {"role": "운영 지원 시연 모집", "department": "가상 지원팀", "duties": "업무 절차 확인",
              "requirements": "시연 해외 인프라 이해", "employment": "시연용 정규직",
              "start": today, "end": today, "apply": "시연 페이지", "documents": "시연 지원서 PDF"}
    test_file = (snapshot / "cloud-certificate.pdf").read_bytes()
    pending = None
    with httpx.Client(**config) as applicant, httpx.Client(**config) as employee, httpx.Client(**config) as staff:
        for role, client in (("employee", employee), ("hr_staff", staff)):
            credentials = {name: accounts[role][name] for name in ("username", "password")}
            expect(client.post(SESSION + "/personal-login", json=credentials), 200)
            if origin != worker:
                for cookie in client.cookies.jar:
                    cookie.secure = False
        try:
            articles = []
            for act, numbers in (("근로기준법", [17, 36, 43, 50, 54, 56, 60]), ("채용절차법", [11])):
                for number in numbers:
                    rule = api(employee, "assistant", {"text": f"{act} 제{number}조"}).json()["rules"][0]
                    assert f"제{number}조" in rule["title"] and rule["url"].startswith("https://www.law.go.kr/")
                    articles.append(rule["title"])
            files = read_json(APP / "server/data/public_forms/catalog.json")["files"]
            publisher_board = files["kepco_personnel_guidelines"]["source"]
            linked_rules = []
            for client, question, expected in (
                (employee, "한전 연차 유급휴가 규정의 기준 알려줘", ["취업규칙", "취업관리시행세칙"]),
                (staff, "한전 인사 관리지침 원문", ["인사관리지침"]),
                (employee, "한전 확인 예시 지침", []),
            ):
                answer = api(client, "assistant", {"text": question}).json()
                assert answer["kind"] == "kepco_publisher_links" and "sources" not in answer
                assert answer["publisher_url"] == publisher_board
                assert [link["title"] for link in answer["links"]] == expected
                for link in answer["links"]:
                    url = urlsplit(link["url"])
                    assert url._replace(query="").geturl() == publisher_board
                    assert parse_qs(url.query) == {"s_word": [link["title"]], "s_field": ["ALL"]}
                linked_rules.extend(expected)
            for key in VERIFIED:
                expect(applicant.get(FORMS + key), 401)
                raw = expect(employee.get(FORMS + key), 200).content
                assert sha256(raw).hexdigest() == files[key]["sha256"]

            api(employee, "recruitment/publish", {"values": fields, "confirmed": True}, 403)
            api(staff, "recruitment/publish", {"values": fields, "confirmed": False}, 422)
            pending = api(staff, "recruitment/publish", {"values": fields, "confirmed": True}, 201).json()
            page = expect(applicant.get(pending["path"]), 200)
            assert "시연 지원서 접수" in page.text
            endpoint = "/api/open-recruitment/" + pending["id"]
            assert expect(applicant.get(endpoint), 200).json()["accepting"]
            form = {"name": "가상 지원자", "email": "qa-" + uuid4().hex + "@example.test", "confirmed": "yes"}
            expect(applicant.post(endpoint, data=form, files={"documents": ("sample.pdf", b"wrong", "application/pdf")}), 422)
            multipart = {"documents": ("시연 지원서.pdf", test_file, "application/pdf")}
            result = expect(applicant.post(endpoint, data=form, files=multipart), 201).json()
            assert result["synthetic"] and result["documents"] == 1
            expect(applicant.post(endpoint, data=form, files=multipart), 409)
            path = "recruitment/" + pending["id"]
            api(employee, path + "/receipts", status=403)
            receipts = api(staff, path + "/receipts").json()["items"]
            assert len(receipts) == 1 and receipts[0]["id"] == result["id"]
            expect(applicant.get(receipts[0]["path"]), 401)
            assert expect(staff.get(receipts[0]["path"]), 200).content == test_file
            api(staff, path + "/close", {"confirmed": True})
            expect(applicant.get(endpoint), 404)
            closed_id = pending["id"]
            pending = None
        finally:
            if pending:
                api(staff, "recruitment/" + pending["id"] + "/close", {"confirmed": True})
            employee.delete(SESSION)
            staff.delete(SESSION)
    return {"origin": origin, "local_port_19022_open": before, "verified_public_law_articles": articles,
            "verified_kepco_publisher_links": linked_rules,
            "verified_original_rule_files": list(VERIFIED), "site_received_demo_pdf": True,
            "duplicate_reception_blocked": True, "unauthorized_attachment_access_blocked": True,
            "closed_synthetic_job": closed_id}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("origin")
    args = parser.parse_args()
    result = json.dumps(verify(args.snapshot, args.origin), ensure_ascii=False, indent=2)
    suffix = "cloud" if args.origin.startswith("https:") else "local"
    (args.snapshot / f"operations-{suffix}-verification.json").write_text(result + "\n", encoding="utf-8")
    print(result)
