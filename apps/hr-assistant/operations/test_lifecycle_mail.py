import hashlib
import json
import sqlite3
import time
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from . import lifecycle_mail, onboarding, onboarding_api, service, store
from .onboarding_delivery import Outcome, Settings


BASE = "/api/benefits/hr/new-hires/chat"
ORIGIN = {"Origin": "http://testserver"}
KEY = "lifecycle-operator-test-only"


def local_time(day, hour):
    return datetime(2026, 11, day, hour, tzinfo=ZoneInfo("Asia/Seoul")).timestamp()


@pytest.fixture
def company(tmp_path, monkeypatch):
    source = tmp_path / "hris.sqlite3"
    templates = tmp_path / "company-mail.json"
    office = json.dumps({"department": "서비스팀", "site": "서울 사무실"}, ensure_ascii=False)
    exit_fields = json.dumps({"asset_return": "IT 데스크", "contact": "인사 담당자"}, ensure_ascii=False)
    policy = {
        "company_id": "example",
        "company_name": "시연 회사",
        "timezone": "Asia/Seoul",
        "allowed_fields": ["department", "site", "asset_return", "contact"],
        "templates": {
            "hire": {"version": "hire-v1", "subject": "{{ company_name }} {{ employee_name }}님 입사 안내",
                     "body": "입사일 {{ effective_date }}\n부서 {{ department }}\n근무지 {{ site }}",
                     "offset_days": -1, "send_at": "09:00"},
            "exit": {"version": "exit-v3", "subject": "{{ employee_name }}님 퇴사 안내",
                     "body": "퇴사일 {{ effective_date }}\n자산 반납 {{ asset_return }}\n문의 {{ contact }}",
                     "offset_days": 0, "send_at": "16:00"},
        },
    }
    templates.write_text(json.dumps(policy, ensure_ascii=False), encoding="utf-8")
    with closing(sqlite3.connect(source)) as db:
        db.execute("""CREATE TABLE hr_lifecycle_mail_source(company_id TEXT, event_id TEXT, employee_key TEXT,
            event_type TEXT, effective_date TEXT, status TEXT, employee_name TEXT, email TEXT,
            source_version TEXT, fields_json TEXT)""")
        db.executemany("INSERT INTO hr_lifecycle_mail_source VALUES (?,?,?,?,?,?,?,?,?,?)", [
            ("example", "hire-1", "employee-1", "hire", "2026-11-26", "confirmed", "시연 입사자",
             "hire@example.test", "1", office),
            ("example", "exit-1", "employee-2", "exit", "2026-11-25", "confirmed", "시연 퇴사자",
             "exit@example.test", "1", exit_fields),
            ("example", "hire-2", "employee-3", "hire", "2026-11-26", "confirmed", "원장 값 누락",
             "missing@example.test", "1", '{"department":"서비스팀"}'),
            ("other", "hire-1", "employee-1", "hire", "2026-11-26", "confirmed", "다른 회사 직원",
             "other@example.test", "1", office),
        ])
        db.commit()
    operations = tmp_path / "operations"
    monkeypatch.setattr(store, "DATA", operations)
    monkeypatch.setattr(store, "DB", operations / "operations.sqlite3")
    monkeypatch.setenv("KLINK_LIFECYCLE_SOURCE_DB", str(source))
    monkeypatch.setenv("KLINK_LIFECYCLE_TEMPLATES", str(templates))
    monkeypatch.setenv("KLINK_LIFECYCLE_DELIVERY", "live")
    settings = Settings(mode="live", welcome_provider="gmail", gmail_sender="hr@example.test",
                        gmail_app_password="testtesttesttest",
                        access_code_sha256=hashlib.sha256(KEY.encode()).hexdigest())
    monkeypatch.setattr(onboarding_api, "load_settings", lambda: settings)
    monkeypatch.setattr(onboarding, "start_worker", lambda *_: None)
    monkeypatch.setattr(lifecycle_mail.LifecycleMail, "start", lambda _: None)
    monkeypatch.setattr(onboarding_api.hr_runtime, "limit", lambda *_: None)
    return source, templates, policy, settings


def test_company_db_fields_approval_and_scheduled_delivery(company):
    with TestClient(service.app) as client:
        assert client.get(BASE + "/lifecycle-mail").status_code == 401
        client.post(BASE + "/access", json={"code": KEY}, headers=ORIGIN).raise_for_status()
        listed = client.get(BASE + "/lifecycle-mail").raise_for_status()
        assert listed.headers["Cache-Control"] == "no-store"
        items = {item["employee_name"]: item for item in listed.json()["items"]}
        assert set(items) == {"시연 입사자", "시연 퇴사자", "원장 값 누락"}
        assert items["원장 값 누락"]["missing"] == ["site"]
        queue = service.app.state.lifecycle_mail
        sent = []

        def send(_, message):
            sent.append(message)
            return Outcome("accepted")

        queue.tick(now=local_time(25, 17), send=send)
        assert sent == []
        approved = []
        for name, expected_date, expected, recipient in (
            ("시연 입사자", "2026-11-25T09:00:00+09:00", "근무지 서울 사무실", "hire@example.test"),
            ("시연 퇴사자", "2026-11-25T16:00:00+09:00", "자산 반납 IT 데스크", "exit@example.test"),
        ):
            job_id = items[name]["id"]
            draft = client.post(BASE + "/lifecycle-mail/review", json={"job_id": job_id},
                                headers=ORIGIN).raise_for_status().json()
            assert expected in draft["body"] and draft["recipient"] == recipient
            assert draft["scheduled_at"] == expected_date and "{{" not in draft["body"]
            action = {"job_id": job_id, "revision": draft["revision"], "review": draft["review"], "decision": "approve"}
            assert client.post(BASE + "/lifecycle-mail/decision", json={**action, "review": "0" * 64},
                               headers=ORIGIN).status_code == 409
            assert client.post(BASE + "/lifecycle-mail/decision", json=action,
                               headers={"Origin": "https://example.test"}).status_code == 403
            assert client.post(BASE + "/lifecycle-mail/decision", json=action,
                               headers=ORIGIN).raise_for_status().json() == {"state": "approved"}
            assert client.post(BASE + "/lifecycle-mail/decision", json=action, headers=ORIGIN).status_code == 409
            approved.append(draft)
        for day, hour, sent_count in [(25, 8, 0), (25, 9, 1), (25, 16, 2), (26, 17, 2)]:
            queue.tick(now=local_time(day, hour), send=send)
            assert len(sent) == sent_count
        assert [(mail.recipient, mail.subject, mail.body) for mail in sent] == [
            (draft["recipient"], draft["subject"], draft["body"]) for draft in approved]


def test_changed_templates_recipients_and_cancellation_require_review(company):
    source, templates, policy, settings = company
    lifecycle_mail.init()
    store.init()
    queue = lifecycle_mail.LifecycleMail(lifecycle_mail.Connection.from_environment(), settings)
    items = {item["employee_name"]: item for item in queue.list()["items"]}
    job_id = items["시연 입사자"]["id"]
    original = queue.review(job_id)
    policy["templates"]["hire"]["body"] += "\n입사 문의는 인사 담당자에게 연락해 주세요."
    policy["templates"]["hire"]["version"] = "hire-v2"
    templates.write_text(json.dumps(policy, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(lifecycle_mail.ReviewConflict):
        queue.decide(job_id, original["revision"], "operator", approved=True)
    draft = queue.review(job_id)
    assert draft["template_version"] == "hire-v2"
    assert queue.decide(job_id, draft["revision"], "operator", approved=True) == "approved"
    exit_id = items["시연 퇴사자"]["id"]
    rejection = queue.review(exit_id)
    assert queue.decide(exit_id, rejection["revision"], "operator", approved=False) == "rejected"
    with closing(sqlite3.connect(source)) as db:
        db.execute("UPDATE hr_lifecycle_mail_source SET email=?,source_version=? WHERE event_id=? AND company_id=?",
                   ("updated@example.test", "2", "hire-1", "example"))
        db.commit()
    queue.tick(now=local_time(25, 17), send=lambda *_: pytest.fail("A changed draft must not send."))
    changed = queue.review(job_id)
    assert changed["state"] == "awaiting_review" and changed["recipient"] == "updated@example.test"
    queue.decide(job_id, changed["revision"], "operator", approved=True)
    with closing(sqlite3.connect(source)) as db:
        db.execute("DELETE FROM hr_lifecycle_mail_source WHERE event_id=? AND company_id=?", ("hire-1", "example"))
        db.commit()
    queue.tick(now=local_time(25, 17), send=lambda *_: pytest.fail("A removed event must not send."))
    with pytest.raises(lifecycle_mail.ReviewConflict):
        queue.review(job_id)
    assert queue.review(exit_id)["state"] == "rejected"


def test_preview_delivery_cannot_promote_and_uncertain_delivery_does_not_retry(company):
    _, _, _, settings = company
    store.init()
    lifecycle_mail.init()
    connection = lifecycle_mail.Connection.from_environment()
    preview = lifecycle_mail.LifecycleMail(
        lifecycle_mail.Connection(connection.source, connection.templates, "preview"), settings)
    hire = next(item for item in preview.list()["items"] if item["employee_name"] == "시연 입사자")
    draft = preview.review(hire["id"])
    preview.decide(hire["id"], draft["revision"], "operator", approved=True)
    preview.tick(now=local_time(25, 17), send=lambda *_: pytest.fail("Preview used a live provider."))
    live = lifecycle_mail.LifecycleMail(connection, settings)
    assert live.review(hire["id"])["state"] == "preview"
    exit_item = next(item for item in live.list()["items"] if item["employee_name"] == "시연 퇴사자")
    exit_draft = live.review(exit_item["id"])
    live.decide(exit_item["id"], exit_draft["revision"], "operator", approved=True)
    live.tick(now=local_time(25, 17), send=lambda *_: Outcome("uncertain"))
    live.tick(now=local_time(26, 17), send=lambda *_: pytest.fail("An ambiguous delivery must not resend."))
    assert live.review(exit_item["id"])["state"] == "uncertain"


def test_source_is_rechecked_after_worker_claims_an_approved_mail(company, monkeypatch):
    source, _, _, settings = company
    store.init()
    lifecycle_mail.init()
    queue = lifecycle_mail.LifecycleMail(lifecycle_mail.Connection.from_environment(), settings)
    item = next(item for item in queue.list()["items"] if item["employee_name"] == "시연 퇴사자")
    draft = queue.review(item["id"])
    queue.decide(item["id"], draft["revision"], "operator", approved=True)
    claim = queue._claim

    def claim_then_cancel(company_id, at):
        row = claim(company_id, at)
        if row:
            with closing(sqlite3.connect(source)) as db:
                db.execute("UPDATE hr_lifecycle_mail_source SET status='cancelled' WHERE event_id='exit-1'")
                db.commit()
        return row

    monkeypatch.setattr(queue, "_claim", claim_then_cancel)
    queue.tick(now=local_time(25, 17), send=lambda *_: pytest.fail("A cancellation after claim must not send."))
    changed = queue.review(item["id"])
    assert changed["state"] == "needs_data"
    assert "입·퇴사 확정 상태" in changed["missing"]


def test_korean_public_mail_templates_fill_source_fields_and_stay_in_preview(company, monkeypatch):
    source, _, _, settings = company
    templates = Path(__file__).resolve().parents[1] / "server/data/lifecycle-mail-public-ko-preview.json"
    monkeypatch.setenv("KLINK_LIFECYCLE_TEMPLATES", str(templates))
    monkeypatch.setenv("KLINK_LIFECYCLE_DELIVERY", "preview")
    with closing(sqlite3.connect(source)) as db:
        for event, employee_fields in (
            ("hire-1", {"department": "서비스팀", "office": "서울 업무센터", "first_day_agenda": "첫날 오리엔테이션",
                        "hr_contact": "입사 담당자"}),
            ("exit-1", {"last_working_day": "2026-11-24", "asset_return": "IT 안내 데스크", "hr_contact": "퇴사 담당자"}),
        ):
            db.execute("UPDATE hr_lifecycle_mail_source SET company_id=?, fields_json=? WHERE company_id=? AND event_id=?",
                       ("public-ko-demo", json.dumps(employee_fields, ensure_ascii=False), "example", event))
        db.commit()

    with TestClient(service.app) as client:
        client.post(BASE + "/access", json={"code": KEY}, headers=ORIGIN).raise_for_status()
        queue = service.app.state.lifecycle_mail
        items = {item["kind"]: item for item in client.get(BASE + "/lifecycle-mail").raise_for_status().json()["items"]}
        assert set(items) == {"hire", "exit"}
        for kind, source_url, body_parts in (
            ("hire", "https://www.cmu.edu/hr/career/managers/onboarding.html",
             ("서울 업무센터", "첫날 오리엔테이션", "입사 담당자")),
            ("exit", "https://www.csuchico.edu/hr/employment/separation/department-responsibility.shtml",
             ("퇴사일 2026-11-25", "마지막 근무일 2026-11-24", "IT 안내 데스크", "퇴사 담당자")),
        ):
            preview = client.post(BASE + "/lifecycle-mail/review", json={"job_id": items[kind]["id"]},
                                  headers=ORIGIN).raise_for_status().json()
            assert all(part in preview["body"] for part in body_parts)
            assert not preview["missing"] and "{{" not in preview["body"]
            assert preview["public_source"]["url"] == source_url and preview["mode"] == "preview"
            approval = {"job_id": preview["id"], "review": preview["review"],
                        "revision": preview["revision"], "decision": "approve"}
            client.post(BASE + "/lifecycle-mail/decision", json=approval, headers=ORIGIN).raise_for_status()
        live = lifecycle_mail.LifecycleMail(lifecycle_mail.Connection(source, templates, "live"), settings)
        with pytest.raises(lifecycle_mail.Unavailable, match="회사 승인 양식"):
            live.tick(now=local_time(25, 17), send=lambda *_: pytest.fail("A public template sent in live mode."))
        queue.tick(now=local_time(25, 17), send=lambda *_: pytest.fail("A preview used a live provider."))
        assert {item["state"] for item in queue.list()["items"]} == {"preview"}


def test_public_demo_test_mail_sends_reviewed_content_to_the_configured_inbox_once(company, monkeypatch):
    source, _, _, settings = company
    settings = replace(settings, mode="preview")
    templates = Path(__file__).resolve().parents[1] / "server/data/lifecycle-mail-public-ko-preview.json"
    test_inbox = "test-inbox@example.test"
    monkeypatch.setattr(onboarding_api, "load_settings", lambda: settings)
    monkeypatch.setenv("KLINK_LIFECYCLE_TEMPLATES", str(templates))
    monkeypatch.setenv("KLINK_LIFECYCLE_DELIVERY", "test")
    monkeypatch.setenv("KLINK_LIFECYCLE_TEST_RECIPIENT", test_inbox)
    exit_fields = json.dumps({"last_working_day": "2026-11-24", "asset_return": "IT 안내 데스크",
                              "hr_contact": "인사 운영팀"}, ensure_ascii=False)
    with closing(sqlite3.connect(source)) as db:
        db.execute("UPDATE hr_lifecycle_mail_source SET company_id=?,fields_json=? WHERE company_id=? AND event_id=?",
                   ("public-ko-demo", exit_fields, "example", "exit-1"))
        db.execute("INSERT INTO hr_lifecycle_mail_source VALUES (?,?,?,?,?,?,?,?,?,?)",
                   ("public-ko-demo", "exit-real-address", "employee-4", "exit", "2026-11-25",
                    "confirmed", "직원 주소", "staff@example.com", "1", exit_fields))
        db.commit()

    with TestClient(service.app) as client:
        client.post(BASE + "/access", json={"code": KEY}, headers=ORIGIN).raise_for_status()
        queue = service.app.state.lifecycle_mail
        queue.tick(now=local_time(25, 17), send=lambda *_: pytest.fail("A draft sent without approval."))
        listing = client.get(BASE + "/lifecycle-mail").raise_for_status().json()
        assert listing["mode"] == "test"
        ready, on_hold = listing["items"]
        assert on_hold["state"] == "needs_data" and on_hold["missing"] == ["시연 원장의 테스트 이메일"]
        draft = client.post(BASE + "/lifecycle-mail/review", json={"job_id": ready["id"]},
                            headers=ORIGIN).raise_for_status().json()
        assert draft["recipient"] == test_inbox
        assert draft["subject"].startswith("[K:LINK 시연]")
        assert draft["body"].startswith("K:LINK 테스트 메일입니다.")
        assert "IT 안내 데스크" in draft["body"] and draft["public_source"]["url"]
        changed = lifecycle_mail.LifecycleMail(replace(queue.connection, test_recipient="other@example.test"), settings)
        with pytest.raises(lifecycle_mail.ReviewConflict):
            changed.decide(draft["id"], draft["revision"], "operator", approved=True)
        draft = client.post(BASE + "/lifecycle-mail/review", json={"job_id": ready["id"]},
                            headers=ORIGIN).raise_for_status().json()
        approval = {"job_id": draft["id"], "revision": draft["revision"], "review": draft["review"], "decision": "approve"}
        path = BASE + "/lifecycle-mail/decision"
        edit_path = BASE + "/lifecycle-mail/edit"
        changes = {key: approval[key] for key in ("job_id", "revision", "review")}
        changes.update(subject="장비 반납 장소 확인", body="반납 장소: 인사 데스크", rephrase=True)
        assert client.post(edit_path, json={**changes, "review": "0" * 64}, headers=ORIGIN).status_code == 409
        revised = client.post(edit_path, json=changes, headers=ORIGIN).raise_for_status().json()
        assert revised["id"] == draft["id"] and revised["revision"] != draft["revision"] and revised["review_edited"]
        assert revised["recipient"] == test_inbox and revised["subject"] == "[K:LINK 시연] 장비 반납 장소 확인"
        assert revised["body"] == lifecycle_mail.TEST_BODY_HEADER + "반납 장소는 인사 데스크입니다."
        assert client.post(path, json=approval, headers=ORIGIN).status_code == 409
        assert client.post(edit_path, json=changes, headers=ORIGIN).status_code == 409
        queue.tick(now=local_time(25, 17), send=lambda *_: pytest.fail("An edited draft sent without approval."))
        draft = revised
        approval.update(revision=draft["revision"], review=draft["review"])
        assert client.post(path, json=approval, headers=ORIGIN).raise_for_status().json()["state"] == "approved"
        sent = []

        def send(sender_settings, message):
            assert sender_settings.mode == "preview"
            sent.append((message.recipient, message.subject, message.body))
            return Outcome("accepted")

        queue.tick(now=local_time(25, 17), send=send)
        queue.tick(now=local_time(25, 18), send=send)
        assert sent == [(test_inbox, draft["subject"], draft["body"])]
        assert queue.review(draft["id"])["state"] == "accepted"


@pytest.mark.parametrize('question', (
    '시연 퇴사자에게 장비 반납 안내 메일 작성해줘. 메모: 노트북·출입증 / 12월 18일 오후 3시까지 / IT 데스크',
    '시연 퇴사자분께 12월 18일 오후 3시까지 IT 데스크에 노트북이랑 출입증을 반납해 달라고 이메일로 알려주세요.',
    '시연 퇴사자한테 이메일로 12월 18일 오후 3시까지 IT 데스크에 노트북과 출입증을 반납하라고 알려줘.',
))
def test_staff_exit_notice_uses_the_existing_approval_queue_and_rechecks_recipient(company, question):
    source, templates, policy, _ = company
    policy["exit_notice_template"] = {
        "version": "notice-v1", "subject": "{{ notice_label }}",
        "body": "{{ employee_name }}님\n퇴사일 {{ effective_date }}\n\n{{ notice_details }}",
    }
    templates.write_text(json.dumps(policy, ensure_ascii=False), encoding="utf-8")
    prefix = BASE + "/lifecycle-mail"
    with TestClient(service.app) as client:
        assert client.post(prefix + "/notice-options", json={"question": question}, headers=ORIGIN).status_code == 401
        client.post(BASE + "/access", json={"code": KEY}, headers=ORIGIN).raise_for_status()
        options = client.post(prefix + "/notice-options", json={"question": question}, headers=ORIGIN).raise_for_status().json()
        assert [person["source_event_id"] for person in options["employees"]] == ["exit-1"]
        assert options["source_event_id"] == "exit-1" and options["topic"] == "assets"
        alternate = client.post(prefix + "/notice-options", json={
            "question": "시연 퇴사자한테 장비 반납 메일 초안 부탁드립니다: 금요일까지 반납해 주세요.",
        }, headers=ORIGIN).raise_for_status().json()
        assert alternate["source_event_id"] == "exit-1" and alternate["details"] == "금요일까지 반납해 주세요."
        undetermined = client.post(prefix + "/notice-options", json={
            "question": "퇴사 서류 안내 메일 써 주세요. 내용: 시연 퇴사자에게 제출처를 확인해 주세요.",
        }, headers=ORIGIN).raise_for_status().json()
        assert not undetermined["source_event_id"] and undetermined["topic"] == "documents"
        missing_recipient = client.post(prefix + "/notice-options", json={
            "question": "퇴사자한테 노트북을 금요일까지 IT 데스크에 반납하라고 메일 보내줘.",
        }, headers=ORIGIN).raise_for_status().json()
        assert not missing_recipient["source_event_id"] and missing_recipient["topic"] == "assets"
        assert "반납 기한: 금요일까지" in missing_recipient["details"]
        contact_in_body = client.post(prefix + "/notice-options", json={
            "question": "퇴사자에게 노트북을 시연 퇴사자에게 넘기라고 이메일로 전달해줘.",
        }, headers=ORIGIN).raise_for_status().json()
        assert not contact_in_body["source_event_id"] and '시연 퇴사자에게' in contact_in_body['details']
        supplied = {key: options[key] for key in ("source_event_id", "topic", "details")}
        assert client.post(prefix + "/notice", json=dict(supplied, source_event_id="hire-1"), headers=ORIGIN).status_code == 409
        draft = client.post(prefix + "/notice", json=supplied, headers=ORIGIN).raise_for_status().json()
        duplicate = client.post(prefix + "/notice", json=supplied, headers=ORIGIN).raise_for_status().json()
        assert duplicate["id"] == draft["id"] and duplicate["revision"] == draft["revision"]
        assert draft["state"] == "awaiting_review" and draft["recipient"] == "exit@example.test"
        assert draft["subject"] == "장비·출입증 반납 안내"
        assert "시연 퇴사자님" in draft["body"] and "퇴사일 2026-11-25" in draft["body"]
        assert "반납할 물품은 노트북·출입증입니다." in draft["body"]
        assert "반납 기한은 12월 18일 오후 3시입니다.\n반납 장소는 IT 데스크입니다." in draft["body"]
        editing = client.post(prefix + "/edit", json={
            "job_id": draft["id"], "revision": draft["revision"], "review": draft["review"],
            "subject": "장비 반납 확인", "body": "노트북과 출입증을 반납해 주세요.",
        }, headers=ORIGIN).raise_for_status().json()
        assert editing["review_edited"] and editing["body"] == "노트북과 출입증을 반납해 주세요."
        queue = service.app.state.lifecycle_mail
        queue.tick(now=time.time() + 1, send=lambda *_: pytest.fail("The notice sent without staff approval."))
        with closing(sqlite3.connect(source)) as db:
            db.execute("UPDATE hr_lifecycle_mail_source SET email=?,source_version=? WHERE company_id=? AND event_id=?",
                       ("updated@example.test", "2", "example", "exit-1"))
            db.commit()

        def approve(item):
            return client.post(prefix + "/decision", json={
                "job_id": item["id"], "revision": item["revision"], "review": item["review"], "decision": "approve",
            }, headers=ORIGIN)

        assert approve(draft).status_code == approve(editing).status_code == 409
        updated = client.post(prefix + "/review", json={"job_id": draft["id"]}, headers=ORIGIN).raise_for_status().json()
        assert updated["recipient"] == "updated@example.test" and updated["state"] == "awaiting_review"
        assert "review_edited" not in updated and updated["body"] == draft["body"]
        assert approve(updated).raise_for_status().json() == {"state": "approved"}
        transmitted = []

        def send(_, mail):
            transmitted.append((mail.recipient, mail.subject, mail.body))
            return Outcome("accepted")

        queue.tick(now=time.time() + 1, send=send)
        queue.tick(now=time.time() + 2, send=send)
        assert transmitted == [(updated["recipient"], updated["subject"], updated["body"])]
        final = client.post(prefix + "/notice", json=supplied, headers=ORIGIN).raise_for_status().json()
        assert final["id"] == updated["id"] and final["state"] == "accepted" and "review" not in final
        assert any(item["kind"] == "exit" and "notice_label" not in item for item in queue.list()["items"])
