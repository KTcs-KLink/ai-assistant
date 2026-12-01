"""Verify the Cloudflare HTTPS demo without an origin server."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import socket

import httpx

from prepare_local import APP, publisher_keys, read_json
from prepare_team_demo import MATCHED_FORM_PAGES, publisher_catalogs


TEAM = "/api/team-demo"
SESSION = "/api/benefits/session"
FORMS = "/api/benefits/hr/work/public-forms/"


def expect(response, status):
    if response.status_code != status:
        raise RuntimeError(f"{response.request.method} {response.request.url.path}: "
                           f"expected {status}, got {response.status_code}")
    return response


def local_worker_running():
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", 19017)) == 0


def verify(snapshot):
    configuration = read_json(snapshot / "wrangler.json")
    assert configuration["vars"]["KLINK_RUNTIME_SCOPE"] == "TEAM_CLOUD_DEMO"
    host = configuration["vars"]["KLINK_TEAM_HOST"]
    assert host.endswith(".workers.dev")
    origin = "https://" + host
    local_before = local_worker_running()
    accounts = {account["role"]: account for account in read_json(snapshot / "local-accounts.json")}
    config = dict(base_url=origin, headers={"Origin": origin}, trust_env=False, timeout=25)
    with httpx.Client(**config) as user, httpx.Client(**config) as staff:
        home = expect(user.get("/", follow_redirects=True), 200)
        assert "K:LINK 팀 포털" in home.text and 'id="login"' not in home.text
        hr = expect(user.get("/hr", follow_redirects=True), 200)
        assert 'id="login"' in hr.text and "복지 검토 요청" in hr.text
        assert 'href="/hr/assistant"' in home.text and 'href="/hr/assistant"' in hr.text
        assistant = expect(user.get("/hr/assistant"), 200)
        assert 'id="root"' in assistant.text and '/assets/index-' in assistant.text
        assert expect(user.get("/hr/login"), 200).text == assistant.text
        campus = "https://klink-work-campus.skkuaws0229.chatgpt.site"
        for page in (home, hr):
            assert 'id="campus-open"' in page.text and ">3D 온보딩</button>" in page.text
            assert '<dialog id="campus-panel"' in page.text and 'src="/work-campus.js"' in page.text
            policy = page.headers["Content-Security-Policy"].split(";")
            assert f"frame-src {campus}" in {directive.strip() for directive in policy}
        assert campus + "/?view=campus" in expect(user.get("/work-campus.js"), 200).text
        expect(user.get("/cloud-demo.js"), 200)
        expect(user.get("/cloud-demo.css"), 200)
        health = expect(user.get("/api/unified/health"), 200).json()
        assert health["runtime"] == "cloudflare-worker" and not health["full_parity_verified"]
        expect(user.get(TEAM + "/forms"), 401)
        expect(user.get(FORMS + "handover"), 401)
        for role, client in (("employee", user), ("hr_staff", staff)):
            account = accounts[role]
            login = expect(client.post(SESSION + "/personal-login",
                                       json={key: account[key] for key in ("username", "password")}), 200)
            assert login.json()["portal_role"] == role
            assert "httponly" in login.headers["set-cookie"].lower()
            assert "secure" in login.headers["set-cookie"].lower()
        try:
            expected_files = read_json(APP / "server/data/public_forms/catalog.json")["files"]
            form_items = expect(user.get(TEAM + "/forms"), 200).json()["items"]
            form_chat = expect(user.post(TEAM + "/assistant", json={"text": "원본 양식 목록 보여줘"}), 200).json()
            assert form_chat == {"kind": "form_sources", "items": form_items}
            for client in (user, staff):
                annual = expect(client.post(TEAM + "/assistant", json={"text": "2025년 연간 소득 보여줘"}), 200).json()
                assert annual["kind"] == "record" and annual["record"]["synthetic"]
                assert len(annual["record"]["rows"]) == 1 and annual["record"]["rows"][0][0] == 2025
            links = [row for row in form_items if row["kind"] == "publisher_original"]
            pages = [row for row in form_items if row["kind"] == "publisher_page"]
            verified_files = [row for row in form_items if row["kind"] == "verified_rule_file"]
            catalog_links = [row for row in form_items if row["kind"] == "publisher_catalog"]
            authorized_files = {row["path"].rsplit("/", 1)[-1]: row
                                for row in form_items if row["kind"] == "authorized_file"}
            assert len(links) + len(publisher_keys() & authorized_files.keys()) == health["forms"] == 27
            assert len(authorized_files) == health["additional_original_files"]
            catalogs = publisher_catalogs()
            assert {row["title"]: row["path"] for row in catalog_links} == {
                title: target for key, (title, target) in catalogs.items() if key not in authorized_files
            }
            if not authorized_files:
                assert len(form_items) == len(expected_files)
                assert len(pages) + len(verified_files) == health["publisher_pages"]
            for key, expected_pages in MATCHED_FORM_PAGES.items():
                if key not in authorized_files:
                    row = next(row for row in pages if row["path"].endswith("/" + key))
                    assert row["page_label"] == ", ".join(map(str, expected_pages))
            for key in (catalogs.keys() | MATCHED_FORM_PAGES.keys()) - authorized_files.keys():
                expect(user.get(FORMS + key), 404)
            evidence = expect(user.get("/api/benefits/hr/evidence", params={"q": "연차"}), 200).json()
            assert evidence["mode"] == "AUTHORIZED_KEPCO_EVIDENCE"
            if not health["kepco_source_documents"]:
                assert evidence["sources"] == []

            def source_link(key):
                response = expect(user.get(FORMS + key), 307)
                return response.headers.get("location") == expected_files[key]["source"]

            with ThreadPoolExecutor(max_workers=6) as pool:
                assert all(pool.map(source_link, publisher_keys() - authorized_files.keys()))
            for row in pages:
                key = row["path"].rsplit("/", 1)[-1]
                target = expect(user.get(row["path"]), 307).headers["location"]
                assert target == expected_files[key]["source"] + "#page=" + row["page_label"].split(",")[0]
            for row in verified_files:
                key = row["path"].rsplit("/", 1)[-1]
                raw = expect(user.get(row["path"]), 200).content
                assert sha256(raw).hexdigest() == expected_files[key]["sha256"]
                assert expect(user.get(row["publisher_path"]), 307).headers["location"].startswith(expected_files[key]["source"] + "#page=")
            for key, row in authorized_files.items():
                raw = expect(user.get(row["path"]), 200).content
                assert sha256(raw).hexdigest() == expected_files[key]["sha256"]
                assert row["publisher_path"] == expected_files[key]["source"]
            with httpx.Client(trust_env=False, follow_redirects=True, timeout=15) as publisher:
                raw = expect(publisher.get(expected_files["handover"]["source"]), 200).content
                assert sha256(raw).hexdigest() == expected_files["handover"]["sha256"]
            result = expect(user.post(TEAM + "/work-allowance", json={
                "wage": "20000", "kind": "workday", "actual": 600, "overtime": 120, "night": 0, "verified": True,
            }), 200).json()
            assert result["reference_total_krw"] == 60000 and not result["payment_confirmed"]

            case = {"program": "Workers 시연 복지 검토", "reason": "시연 접수와 승인 상태 확인"}
            expect(user.post(TEAM + "/welfare", json={**case, "confirmed": False}), 422)
            item = expect(user.post(TEAM + "/welfare", json={**case, "confirmed": True}), 201).json()
            url = TEAM + "/welfare/" + item["id"]
            expect(user.post(url, json={"confirmed": True}), 403)
            expect(staff.post(url, json={"confirmed": True}), 200)
            rows = expect(user.get(TEAM + "/welfare"), 200).json()["items"]
            assert any(row["id"] == item["id"] and row["status"] == "approved" for row in rows)
            expect(user.get(TEAM + "/onboarding"), 403)
            mail = expect(staff.get(TEAM + "/onboarding"), 200).json()
            assert mail["mode"] == "preview" and mail["sent"] == 0 and len(mail["items"]) == health["onboarding"] == 10
            assert all("첫 출근" in row["body"] and row["recipient"].endswith(".test") for row in mail["items"])
        finally:
            user.delete(SESSION)
            staff.delete(SESSION)
    return {
        "origin": origin, "runtime": health["runtime"], "full_8890_parity": False,
        "local_worker_running_before_test": local_before,
        "local_worker_running_after_test": local_worker_running(),
        "https_portal": True, "roles": ["employee", "hr_staff"], "owner_and_staff_controls": True,
        "welfare_submitted_approved_and_visible": True,
        "statute_allowance_reference_krw": 60000, "publisher_original_links": len(links),
        "matched_publisher_page_links": len(pages),
        "publisher_catalog_links": len(catalog_links),
        "original_form_entries": len(form_items),
        "verified_statutory_form_files": len(verified_files),
        "representative_original_digest_match": True,
        "onboarding_mail_previews": len(mail["items"]), "real_emails_sent": mail["sent"],
        "authorized_kepco_source_documents": health["kepco_source_documents"],
        "additional_original_files_verified": len(authorized_files),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    output = json.dumps(verify(args.snapshot), ensure_ascii=False, indent=2) + "\n"
    (args.snapshot / "cloud-verification.json").write_text(output, encoding="utf-8")
    print(output)
