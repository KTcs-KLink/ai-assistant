"""Exercise the Workers chat and document paths with the fictional demo accounts."""

import argparse
from io import BytesIO
import json
from pathlib import Path
import socket
from urllib.parse import urlsplit
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

import httpx

from prepare_local import read_json
from verify_team_demo import SESSION, TEAM, expect


MEMOS = {
    "weekly_meeting": (
        "서비스 운영 점검\n회의일 2026년 11월 30일\n이번 주 기능 검증 8건을 완료했다. "
        "권한 문제 2건은 검토 중이다.\n다음 주에는 로그인 회귀 테스트를 진행한다.",
        ("금주 진행 업무", "8건", "금주 미결 사항", "2건", "다음 주 예정 사항"),
    ),
    "memo_minutes": (
        "안건은 포털 접근성 개선\n회의일 2026년 11월 30일, 장소 회의실 A\n참석자 정수빈, 김지후\n"
        "정수빈이 글자 대비 개선을 제안했다. 버튼 글자 대비 우선 개선을 찬성 2명으로 확정했다. "
        "김지후가 12월 3일까지 수정한다.",
        ("회의 참석자", "정수빈", "회의 내용", "의결 사항", "후속 조치", "회의실 A"),
    ),
    "memo_result": (
        "2026년 11월 30일 포털 응답 속도 개선 점검\n목적은 조회 화면 지연 원인 확인\n"
        "캐시 적용을 마쳤다. 응답 시간이 5초에서 2초로 단축되었다. "
        "로그를 하루 더 확인하기로 확정했다.",
        ("회의 목적", "회의 결과", "5초에서 2초로 단축", "결정 사항"),
    ),
}
RECORDS = {
    "D01-01": ("지원서류 접수 목록 조회", "채용 시연 지원자 자료"),
    "D01-02": ("내 온보딩 현황", "내 입사 체크리스트"),
    "D01-03": ("인사발령 이력 보여줘", "내 인사발령 이력"),
    "D01-04": ("출퇴근 기록 조회", "내 출퇴근 기록"),
    "D01-05": ("연차 잔여 조회", "연차 잔여 현황"),
    "D01-06": ("급여명세서 보여줘", "내 급여명세서"),
    "D01-08": ("교육 이수 현황", "내 교육 이수 및 마감일"),
}


def api(client, path, payload=None, status=200):
    url = TEAM + "/" + path
    response = client.get(url) if payload is None else client.post(url, json=payload)
    return expect(response, status)


def word(response):
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats")
    with ZipFile(BytesIO(response.content)) as doc:
        assert doc.testzip() is None
        ElementTree.fromstring(doc.read("[Content_Types].xml"))
        ElementTree.fromstring(doc.read("_rels/.rels"))
        root = ElementTree.fromstring(doc.read("word/document.xml"))
    return " ".join(root.itertext())


def form_values(spec):
    examples = {"date": "2026-11-30", "number": "60", "time": "10:00", "tel": "010-0000-0091"}
    return {field["key"]: examples.get(field["kind"], "Workers 시연 " + field["label"])
            for field in spec["fields"] if field["required"]}


def submit_and_review(employee, staff, spec, key, *, certificate=False):
    document_id = str(uuid4())
    path = f"work-items/{document_id}"
    packet = dict(id=document_id, template=key, values=form_values(spec), confirmed=True)
    api(employee, "work-items", {**packet, "confirmed": False}, 422)
    row = api(employee, "work-items", packet, 201).json()
    assert api(employee, "work-items", packet).json()["revision"] == row["revision"]
    api(staff, path + "/download", status=404)
    api(employee, path + "/download?format=pdf", status=409)
    review = dict(confirmed=True, revision=row["revision"])
    api(employee, path + "/review", {**review, "action": "approve"}, 403)
    assert any(item["id"] == document_id for item in api(staff, "review-queue").json()["items"])

    if not certificate:
        returned = api(staff, path + "/review", {**review, "action": "return", "note": "시연 보완 요청"}).json()
        assert returned["status"] == "returned"
        api(staff, path + "/review", {**review, "action": "approve"}, 409)
        row = api(employee, "work-items", {**packet, "revision": returned["revision"]}).json()
        assert row["status"] == "submitted"

    for _ in spec["reviewers"]:
        row = api(staff, path + "/review", dict(action="approve", confirmed=True, revision=row["revision"])).json()
    assert row["status"] == "approved"
    own = api(employee, "work-items").json()["items"]
    assert any(item["id"] == document_id and item["status"] == "approved" for item in own)
    assert spec["title"] in word(api(employee, path + "/download"))
    if certificate:
        pdf = api(employee, path + "/download?format=pdf")
        assert pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF-1.4")
        assert "시연용 증명서".encode("utf-16-be").hex().encode() in pdf.content
        return document_id, pdf.content
    return document_id, None


def loopback_open(port):
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def verification_port(origin, deployment, default):
    if origin == deployment:
        return default
    port = urlsplit(origin).port
    if port is None or not 1024 <= port <= 65535 or origin != f"http://127.0.0.1:{port}":
        raise ValueError("Use the configured deployment or an exact loopback origin")
    return port


def verify(snapshot, origin):
    deployment = "https://" + read_json(snapshot / "wrangler.json")["vars"]["KLINK_TEAM_HOST"]
    port = verification_port(origin, deployment, 19018)
    local_worker = loopback_open(port)
    accounts = {account["role"]: account for account in read_json(snapshot / "local-accounts.json")}
    config = dict(base_url=origin, headers={"Origin": origin}, timeout=25, trust_env=False)
    with httpx.Client(**config) as employee, httpx.Client(**config) as staff:
        health = expect(employee.get("/api/unified/health"), 200).json()
        assert health["runtime"] == "cloudflare-worker"
        api(employee, "catalog", status=401)
        for role, client in (("employee", employee), ("hr_staff", staff)):
            credentials = accounts[role]
            response = expect(client.post(SESSION + "/personal-login", json={
                key: credentials[key] for key in ("username", "password")
            }), 200)
            assert response.json()["portal_role"] == role
            if origin != deployment:
                for entry in client.cookies.jar:
                    entry.secure = False  # Allow the secure cookie in this loopback-only test.
        try:
            expect(employee.get("/__private/team-work-catalog.json"), 404)
            ordinary = api(employee, "catalog").json()
            admin = api(staff, "catalog").json()
            assert len(admin["domains"]) == 9 and set(MEMOS) == {row["key"] for row in admin["reports"]}
            assert "job_post" in {row["key"] for row in admin["forms"]} - {row["key"] for row in ordinary["forms"]}
            api(employee, "assistant", {"text": "채용공고 초안 작성해줘"}, 403)
            api(employee, "review-queue", status=403)
            api(employee, "assistant", {"text": "첫 출근 안내 이메일"}, 403)
            hires = api(staff, "assistant", {"text": "첫 출근 안내 이메일"}).json()
            assert hires["kind"] == "onboarding_choices" and len(hires["choices"]) == 10
            preview = api(staff, "assistant", {
                "text": "첫 출근 안내", "hire_number": hires["choices"][0]["hire_number"]
            }).json()
            assert preview["kind"] == "onboarding_preview" and preview["sent"] == 0 and not preview["missing"]
            assert preview["recipient"].endswith(".test") and all(preview["values"].values()) and "준비 서류" in preview["body"]
            followup = api(staff, "assistant", {"text": "첫 출근 안내\n출근 시간: 09:00\n출근 장소: 시연 교육장"}).json()
            assert followup["missing"] == ["준비 서류"] and not followup["body"]
            assert api(employee, "assistant", {"text": "보고서 작성해줘"}).json()["kind"] == "report_choices"
            missing = api(employee, "assistant", {"text": "이번 주 기능 검증 8건 완료"}).json()
            assert missing["missing"]
            api(employee, "documents", {"profile": missing["profile"], "values": missing["values"]}, 422)
            reports = {}
            for role, client, department in (("employee", employee, "운영지원팀"), ("hr_staff", staff, "업무지원팀")):
                reports[role] = []
                for profile, (memo, markers) in MEMOS.items():
                    result = api(client, "assistant", {"text": memo}).json()
                    assert result["profile"] == profile and not result["missing"], (profile, result.get("missing"))
                    assert result["values"]["department"] == department
                    values = {**result["values"], "author": "신원 덮어쓰기 시연", "department": "신원 덮어쓰기 시연"}
                    blob = word(api(client, "documents", {"profile": profile, "values": values}))
                    assert all(marker in blob for marker in (*markers, department, result["values"]["author"]))
                    assert "신원 덮어쓰기 시연" not in blob
                    reports[role].append(profile)
            for domain, (question, marker) in RECORDS.items():
                client = staff if domain in {"D01-01", "D01-03"} else employee
                record = api(client, "assistant", {"text": question}).json()["record"]
                assert marker in record["title"] and record["rows"] and record["synthetic"] is True
            api(employee, "assistant", {"text": RECORDS["D01-01"][0]}, 403)
            forms = {}
            for form in admin["forms"]:
                selected = api(staff, "assistant", {"text": "", "template": form["key"]}).json()
                spec = selected["specification"]
                filled = form_values(spec)
                document = word(api(staff, "documents", {"template": form["key"], "values": filled}))
                assert form["title"] in document
                assert all(value in document for value in filled.values())
                forms[form["key"]] = spec
            draft = api(employee, "assistant", {"text": "재직증명서 발급 신청해줘\n용도: 기관 확인"}).json()
            assert draft["template"] == "employment_cert" and draft["values"]["purpose"] == "기관 확인"
            leave, _ = submit_and_review(employee, staff, forms["leave_request"], "leave_request")
            certificate, data = submit_and_review(employee, staff, forms["employment_cert"], "employment_cert", certificate=True)
            (snapshot / ("cloud-certificate.pdf" if origin == deployment else "local-certificate.pdf")).write_bytes(data)
        finally:
            employee.delete(SESSION)
            staff.delete(SESSION)
    return {
        "origin": origin, "cloudflare_worker": True, f"local_port_{port}_open": local_worker,
        f"local_port_{port}_open_after": loopback_open(port), "role_specific_reports": reports,
        "verified_template_exports": list(forms), "verified_synthetic_record_groups": list(RECORDS),
        "leave_review_return_and_two_approvals": True, "issued_demo_certificate_pdf": True,
        "onboarding_choices": len(hires["choices"]), "onboarding_only_missing_item_prompted": True,
        "real_emails_sent": preview["sent"],
        "verification_record_ids": [leave, certificate],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("origin")
    args = parser.parse_args()
    result = verify(args.snapshot, args.origin)
    output = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    target = "portal-local-verification.json" if args.origin.startswith("http:") else "portal-cloud-verification.json"
    (args.snapshot / target).write_text(output, encoding="utf-8")
    print(output)
