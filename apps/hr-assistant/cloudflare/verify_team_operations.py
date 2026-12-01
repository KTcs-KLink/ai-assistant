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
from verify_portal import api, loopback_open, verification_port
from verify_team_demo import FORMS, SESSION, expect


def verify(snapshot, origin):
    worker = "https://" + read_json(snapshot / "wrangler.json")["vars"]["KLINK_TEAM_HOST"]
    port = verification_port(origin, worker, 19022)
    accounts = {item["role"]: item for item in read_json(snapshot / "local-accounts.json")}
    config = dict(base_url=origin, headers={"Origin": origin}, timeout=25, trust_env=False)
    before = loopback_open(port)
    today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    fields = {"role": "운영 지원 시연 모집", "department": "가상 지원팀", "duties": "업무 절차 확인",
              "requirements": "시연 해외 인프라 이해", "employment": "시연용 정규직",
              "start": today, "end": today, "apply": "시연 페이지", "documents": "시연 지원서 PDF"}
    certificate = snapshot / ("cloud-certificate.pdf" if origin == worker else "local-certificate.pdf")
    test_file = (certificate if certificate.is_file() else snapshot / "cloud-certificate.pdf").read_bytes()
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
            for act, sections in (
                ("근로기준법", "11조 17조 18조 26조 27조 36조 39조 43조 48조 50조 53조 54조 55조 56조 60조 61조 74조 76조의3"),
                ("채용절차법", "3조 4조의3 10조 11조"),
                ("퇴직급여법", "4조 8조 9조"),
                ("남녀고용평등법", "18조의2 18조의3 19조 19조의2 19조의4 22조의2"),
            ):
                for section in sections.split():
                    rule = api(employee, "assistant", {"text": f"{act} 제{section}"}).json()["rules"][0]
                    assert f"제{section} · " in rule["title"]
                    link = urlsplit(rule["url"])
                    assert link.scheme == "https" and link.netloc == "www.law.go.kr"
                    assert parse_qs(link.query)["joLnkStr"] == [f"제{section}"]
                    articles.append(rule["title"])
            assert len(set(articles)) == 31
            questions = {
                "4시간 일하면 휴게시간 몇 분이야?": ("54조", "30분"),
                "연장근로 주 최대 몇 시간 가능해?": ("53조", "12시간"),
                "야간수당 기준 알려줘": ("56조", "50%"),
                "급여명세서 필수 항목 뭐야?": ("48조", "교부"),
                "퇴직금은 1년 미만도 대상이야?": ("4조", "15시간"),
                "퇴직금 계산할 때 평균임금 기준": ("8조", "30일분"),
                "배우자 출산전후휴가 며칠이야?": ("18조의2", "50일 전"),
                "육아휴직 자녀 나이 기준": ("19조", "만 8세"),
                "가족돌봄휴가 연간 며칠?": ("22조의2", "10일"),
                "출산전후휴가 미숙아 며칠?": ("74조", "100일"),
                "채용서류 반환 어떻게 해?": ("11조", "홈페이지·이메일"),
                "퇴사 후 경력증명서 발급 의무": ("39조", "즉시"),
                "주 14시간 근무인데 주휴수당이 있나요?": ("18조", "15시간 미만"),
                "임신 33주인데 하루 2시간 줄일 수 있나요?": ("74조", "32주 이후"),
                "난임치료휴가 며칠이 유급이야?": ("18조의3", "4일은 유급"),
                "육아휴직은 몇 번 나눠 쓸 수 있어?": ("19조의4", "세 번"),
            }
            for question, (section, term) in questions.items():
                answer = api(employee, "assistant", {"text": question}).json()
                assert answer["kind"] == "public_rules", question
                assert any(f"제{section} · " in rule["title"] and term in rule["summary"] for rule in answer["rules"]), question
            mixed = api(staff, "assistant", {"text": "근로기준법 제60조, 채용절차법 제11조"}).json()
            assert len(mixed["rules"]) == 2 and "근로기준법 제60조" in mixed["rules"][0]["title"]
            assert "채용절차의 공정화에 관한 법률 제11조" in mixed["rules"][1]["title"]
            ambiguous = api(staff, "assistant", {"text": "제11조 알려줘"}).json()
            assert ambiguous["kind"] == "message" and "법률 이름" in ambiguous["text"]
            files = read_json(APP / "server/data/public_forms/catalog.json")["files"]
            publisher_board = files["kepco_personnel_guidelines"]["source"]
            linked_rules = []
            for client, question, expected, statute in (
                (employee, "한전 연차 규정", ["취업규칙", "취업관리시행세칙"], "60조"),
                (staff, "한전 배우자 출산휴가 며칠이야?", ["취업규칙", "취업관리시행세칙"], "18조의2"),
                (employee, "한전 야간수당 계산 기준", ["연봉 및 복리후생관리규정", "연봉 및 복리후생관리규정 시행세칙", "복지업무 실무지침"], "56조"),
                (staff, "한전 인사 관리지침 원문", ["인사관리지침"], None),
                (employee, "한전 경조사비 지급 기준", ["연봉 및 복리후생관리규정", "연봉 및 복리후생관리규정 시행세칙", "복지업무 실무지침"], None),
                (employee, "한전 취업규칙 제60조", ["취업규칙"], None),
                (employee, "한전 확인 예시 지침", [], None),
            ):
                answer = api(client, "assistant", {"text": question}).json()
                assert answer["kind"] == "kepco_publisher_links" and "sources" not in answer
                assert answer["publisher_url"] == publisher_board
                assert [link["title"] for link in answer["links"]] == expected
                if statute:
                    assert len(answer["statute_rules"]) == 1 and f"제{statute} · " in answer["statute_rules"][0]["title"]
                    assert answer["statute_rules"][0]["url"].startswith("https://www.law.go.kr/")
                else:
                    assert answer["statute_rules"] == [], question
                for link in answer["links"]:
                    url = urlsplit(link["url"])
                    assert url._replace(query="").geturl() == publisher_board
                    assert parse_qs(url.query) == {"s_word": [link["title"]], "s_field": ["ALL"]}
                linked_rules.extend(expected)
            dated_quote = api(employee, "assistant", {"text": "2026-11-13 수당 계산"}).json()
            assert dated_quote["kind"] == "allowance_quote"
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
    return {"origin": origin, f"local_port_{port}_open": before, "verified_public_law_articles": articles,
            "natural_language_law_checks": len(questions),
            "verified_kepco_publisher_links": list(dict.fromkeys(linked_rules)),
            "company_rules_and_statutory_baseline_checked": True,
            "allowance_calculation_and_standards_routed_separately": True,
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
