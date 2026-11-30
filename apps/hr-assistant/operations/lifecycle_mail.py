"""Prepare and deliver reviewed messages from a read-only HR lifecycle source."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time as wall_time, timedelta
from pathlib import Path
from threading import Event, RLock, Thread
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import dotenv_values
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, ValidationError, field_validator

from server import hr_offboarding_writing

from . import offboarding_notice, onboarding, store
from .onboarding_delivery import Outcome, Settings, WelcomeMail, deliver_welcome, is_mailbox


FIELD = re.compile(r"\{\{\s*([a-z][a-z0-9_]*)\s*\}\}")
KEY = re.compile(r"[a-z][a-z0-9_]{0,63}")
SENSITIVE_KEY = re.compile(r"password|secret|token|resident|bank_account|ssn|private_key")
BUILTINS = {"company_name", "employee_name", "employee_email", "effective_date"}
NOTICE_FIELDS = {"notice_label", "notice_details"}
TERMINAL = ("accepted", "preview", "uncertain")
POLL_SECONDS = 30
PUBLIC_DEMO_COMPANY_ID = "public-ko-demo"
TEST_SUBJECT_PREFIX = "[K:LINK 시연] "
TEST_BODY_HEADER = "K:LINK 테스트 메일입니다. 아래 내용은 시연 기록에서 생성했습니다.\n\n"
logger = logging.getLogger(__name__)


class Unavailable(Exception):
    """A company source or its approved template cannot be used."""


class ReviewConflict(Exception):
    """The material shown for approval is no longer current."""


class PublicTemplateSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    publisher: str = Field(min_length=1, max_length=150)
    title: str = Field(min_length=1, max_length=180)
    url: AnyHttpUrl
    original_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("url")
    @classmethod
    def public_url(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if url.scheme != "https" or url.username or url.password:
            raise ValueError("Use the public HTTPS source page.")
        return url


class MailTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(min_length=1, max_length=80)
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20000)
    public_source: PublicTemplateSource | None = None


class Template(MailTemplate):
    offset_days: int = Field(ge=-365, le=365)
    send_at: wall_time

    @field_validator("send_at")
    @classmethod
    def local_time(cls, value: wall_time) -> wall_time:
        if value.tzinfo is not None:
            raise ValueError("Use local company time.")
        return value


class NoticeTemplate(MailTemplate):
    @field_validator("body")
    @classmethod
    def keeps_entered_instructions(cls, body: str) -> str:
        if "notice_details" not in FIELD.findall(body):
            raise ValueError("The notice template needs a field for the instructions.")
        return body


class CompanyPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,80}$")
    company_name: str = Field(min_length=1, max_length=120)
    timezone: str
    allowed_fields: set[str] = Field(default_factory=set)
    templates: dict[Literal["hire", "exit"], Template]
    exit_notice_template: NoticeTemplate | None = None

    @field_validator("allowed_fields")
    @classmethod
    def safe_fields(cls, values: set[str]) -> set[str]:
        if any(not KEY.fullmatch(value) or SENSITIVE_KEY.search(value) for value in values):
            raise ValueError("Use approved business fields.")
        return values


@dataclass(frozen=True)
class Connection:
    source: Path | None
    templates: Path | None
    mode: str = "preview"
    test_recipient: str = ""

    @classmethod
    def from_environment(cls) -> Connection:
        if os.getenv("KLINK_SHARE_ORIGIN"):
            return cls(None, None)
        env_file = os.getenv("KLINK_LIFECYCLE_ENV_FILE")
        values = dotenv_values(env_file) if env_file else {}
        source = os.getenv("KLINK_LIFECYCLE_SOURCE_DB", values.get("KLINK_LIFECYCLE_SOURCE_DB") or "")
        templates = os.getenv("KLINK_LIFECYCLE_TEMPLATES", values.get("KLINK_LIFECYCLE_TEMPLATES") or "")
        return cls(Path(source).resolve() if source else None, Path(templates).resolve() if templates else None,
                   os.getenv("KLINK_LIFECYCLE_DELIVERY", values.get("KLINK_LIFECYCLE_DELIVERY") or "preview"),
                   os.getenv("KLINK_LIFECYCLE_TEST_RECIPIENT", values.get("KLINK_LIFECYCLE_TEST_RECIPIENT") or "").strip())

    @property
    def configured(self) -> bool:
        return self.source is not None and self.templates is not None


def _plain(value) -> str:
    if not isinstance(value, (str, int, float, bool)):
        return ""
    return str(value).strip().replace("\r\n", "\n")


def _policy(connection: Connection, settings: Settings) -> CompanyPolicy:
    if not connection.configured:
        raise Unavailable("읽기 전용 인사 DB와 회사 입·퇴사 메일 양식을 연결해 주세요.")
    if connection.mode not in {"preview", "test", "live"}:
        raise Unavailable("입·퇴사 메일 발송 모드를 확인해 주세요.")
    try:
        policy = CompanyPolicy.model_validate_json(connection.templates.read_text(encoding="utf-8-sig"))
        ZoneInfo(policy.timezone)
    except (OSError, UnicodeError, ValidationError, ZoneInfoNotFoundError, ValueError):
        raise Unavailable("회사 메일 양식의 버전, 발송 시간 또는 자동 입력 항목을 확인해 주세요.") from None
    if connection.mode == "test":
        if (policy.company_id != PUBLIC_DEMO_COMPANY_ID or not policy.templates
                or any(not template.public_source for template in policy.templates.values())
                or not is_mailbox(connection.test_recipient)):
            raise Unavailable("테스트 발송에는 한국어 시연 양식과 테스트용 수신 주소가 필요합니다.")
        if settings.mode != "preview" or settings.welcome_provider != "gmail" or not settings.welcome_ready:
            raise Unavailable("테스트 발송용 Gmail 연결을 확인해 주세요.")
    elif connection.mode == "live":
        if (policy.company_id == PUBLIC_DEMO_COMPANY_ID or any(template.public_source for template in policy.templates.values())
                or (policy.exit_notice_template and policy.exit_notice_template.public_source)):
            raise Unavailable("회사 직원에게 발송하려면 회사 승인 양식이 필요합니다.")
        if settings.mode != "live" or not settings.welcome_ready:
            raise Unavailable("회사 발신 계정의 실제 발송 연결을 확인해 주세요.")
    return policy


def _read_source(connection: Connection, company: str, event_id: str | None = None) -> list[sqlite3.Row]:
    try:
        with closing(sqlite3.connect(connection.source.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            select = """SELECT event_id, employee_key, event_type, effective_date, status, employee_name,
                               email, source_version, fields_json
                        FROM hr_lifecycle_mail_source WHERE company_id=?"""
            if event_id is not None:
                return db.execute(select + " AND event_id=?", (company, event_id)).fetchall()
            return db.execute(select, (company,)).fetchall()
    except (OSError, sqlite3.Error, ValueError):
        raise Unavailable("읽기 전용 인사 DB에서 입·퇴사 정보를 확인하지 못했습니다.") from None


def _render(text: str, values: dict[str, str], permitted: set[str], missing: list[str]) -> str:
    def substitute(match: re.Match) -> str:
        name = match[1]
        if name not in permitted or not values.get(name):
            missing.append(name)
            return match[0]
        return values[name]

    unfilled = FIELD.sub("", text)
    if "{{" in unfilled or "}}" in unfilled:
        missing.append("양식의 변수 표기")
    return FIELD.sub(substitute, text)


def _mail_problems(subject: str, body: str) -> list[str]:
    missing = []
    if len(subject) > 300 or not subject.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in subject):
        missing.append("메일 제목")
    if not body.strip() or len(body) > 20000 or "\x00" in body:
        missing.append("메일 본문")
    return missing


def _snapshot(row: sqlite3.Row, policy: CompanyPolicy, settings: Settings, connection: Connection,
              notice: offboarding_notice.StoredNotice | None = None) -> tuple[dict, str]:
    kind, date_text = _plain(row["event_type"]), _plain(row["effective_date"])
    template = (policy.exit_notice_template if kind == "exit" else None) if notice else policy.templates.get(kind)
    missing: list[str] = []
    name, email = _plain(row["employee_name"]), _plain(row["email"])
    employee_key, source_version = _plain(row["employee_key"]), _plain(row["source_version"])
    if not name:
        missing.append("직원 이름")
    if not is_mailbox(email):
        missing.append("수신 이메일")
    if not employee_key or not source_version:
        missing.append("인사 원장 식별 정보 또는 버전")
    if not template:
        missing.append("회사 메일 양식")
    if row["status"] != "confirmed":
        missing.append("입·퇴사 확정 상태")
    scheduled_at, scheduled_epoch = None, None
    try:
        effective = date.fromisoformat(date_text)
        if effective.isoformat() != date_text:
            raise ValueError
        if notice:
            scheduled = datetime.fromtimestamp(notice.prepared_at, ZoneInfo(policy.timezone))
            scheduled_epoch = scheduled.timestamp()
            scheduled_at = scheduled.isoformat()
        elif template:
            scheduled = datetime.combine(effective + timedelta(days=template.offset_days), template.send_at,
                                         tzinfo=ZoneInfo(policy.timezone))
            scheduled_epoch = scheduled.timestamp()
            scheduled_at = scheduled.isoformat()
    except (ValueError, OverflowError, OSError):
        missing.append("확정 입·퇴사일")

    fields = {}
    try:
        source_fields = json.loads(row["fields_json"] or "{}")
        if not isinstance(source_fields, dict):
            raise ValueError
        fields = {key: _plain(source_fields.get(key)) for key in policy.allowed_fields}
    except (TypeError, ValueError):
        missing.append("DB 자동 입력 항목")
    values = fields | {"employee_name": name, "employee_email": email, "effective_date": date_text,
                       "company_name": policy.company_name}
    permitted = BUILTINS | policy.allowed_fields
    if notice:
        text = hr_offboarding_writing.notice(notice.topic, notice.details) if notice.rephrase else notice.details
        values.update(notice_label=offboarding_notice.TITLES[notice.topic], notice_details=text)
        permitted |= NOTICE_FIELDS
    subject = _render(template.subject, values, permitted, missing) if template else ""
    body = _render(template.body, values, permitted, missing) if template else ""
    recipient = email
    if connection.mode == "test":
        if not email.lower().partition("@")[2].endswith(".test"):
            missing.append("시연 원장의 테스트 이메일")
        recipient = connection.test_recipient
        if template:
            subject = TEST_SUBJECT_PREFIX + subject
            body = TEST_BODY_HEADER + body
    if template:
        missing.extend(_mail_problems(subject, body))
    details = dict(kind=kind, employee_name=name, effective_date=date_text, sender=settings.welcome_sender,
                   recipient=recipient, subject=subject, body=body, mode=connection.mode,
                   template_version=template.version if template else None, source_version=source_version,
                   scheduled_at=scheduled_at, scheduled_epoch=scheduled_epoch,
                   missing=list(dict.fromkeys(missing)))
    if template and template.public_source:
        details["public_source"] = template.public_source.model_dump(mode="json")
    if notice:
        details["notice_label"] = values["notice_label"]
    revision = hashlib.sha256(json.dumps([policy.company_id, row["event_id"], employee_key, _plain(row["status"]),
                                          details], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return details, revision


def _apply_review_edit(payload: dict, source_revision: str, edit: dict) -> tuple[dict, str]:
    values = {"subject": edit["subject"], "body": edit["body"], "review_edited": True}
    version = json.dumps([source_revision, edit["id"], values], ensure_ascii=False, sort_keys=True)
    return payload | values, hashlib.sha256(version.encode()).hexdigest()


def init() -> None:
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS lifecycle_mail (
            id TEXT PRIMARY KEY, company_id TEXT NOT NULL, event_id TEXT NOT NULL,
            revision TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL, due_at REAL,
            next_attempt REAL, attempts INTEGER NOT NULL DEFAULT 0, claim_until REAL,
            approved_by TEXT, approved_at REAL, notice TEXT, review_edit TEXT, UNIQUE(company_id,event_id))""")
        columns = {column["name"] for column in db.execute("PRAGMA table_info(lifecycle_mail)")}
        if "notice" not in columns:
            db.execute("ALTER TABLE lifecycle_mail ADD COLUMN notice TEXT")
        if "review_edit" not in columns:
            db.execute("ALTER TABLE lifecycle_mail ADD COLUMN review_edit TEXT")
        db.execute("""CREATE INDEX IF NOT EXISTS lifecycle_mail_due
                      ON lifecycle_mail(company_id,state,due_at,next_attempt)""")


class LifecycleMail:
    def __init__(self, connection: Connection, settings: Settings):
        self.connection = connection
        self.settings = settings
        self.sync_lock = RLock()

    def synchronize(self) -> CompanyPolicy:
        with self.sync_lock:
            policy = _policy(self.connection, self.settings)
            source = _read_source(self.connection, policy.company_id)
            drafts = {}
            source_rows = {}
            for row in source:
                event = row["event_id"]
                if not isinstance(event, str) or not event.strip() or event in drafts:
                    raise Unavailable("인사 DB의 입·퇴사 식별 정보가 누락되었거나 중복되었습니다.")
                drafts[event] = _snapshot(row, policy, self.settings, self.connection)
                source_rows[event] = row
            with store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                prior = {row["event_id"]: row for row in db.execute(
                    "SELECT * FROM lifecycle_mail WHERE company_id=?", (policy.company_id,))}
                for event, job in prior.items():
                    if job["notice"]:
                        if event in source_rows:
                            raise Unavailable("인사 원장의 식별 정보가 안내 메일 식별 정보와 중복되었습니다.")
                        notice = offboarding_notice.StoredNotice.model_validate_json(job["notice"])
                        original = source_rows.get(notice.source_event_id)
                        if original and policy.exit_notice_template and original["event_type"] == "exit":
                            drafts[event] = _snapshot(original, policy, self.settings, self.connection, notice)
                for event, (payload, revision) in drafts.items():
                    existing = prior.get(event)
                    if existing and existing["state"] in (*TERMINAL, "sending"):
                        continue
                    edit_text = existing["review_edit"] if existing else None
                    if edit_text:
                        edit = json.loads(edit_text)
                        if edit["source_revision"] == revision and not payload["missing"]:
                            payload, revision = _apply_review_edit(payload, revision, edit)
                        else:
                            edit_text = None
                    if existing and existing["revision"] == revision and existing["state"] != "withdrawn":
                        continue
                    content = json.dumps(payload, ensure_ascii=False)
                    state = "needs_data" if payload["missing"] else "awaiting_review"
                    if existing:
                        db.execute("""UPDATE lifecycle_mail SET revision=?,payload=?,state=?,due_at=?,review_edit=?,next_attempt=NULL,
                                    attempts=0,claim_until=NULL,approved_by=NULL,approved_at=NULL WHERE id=?""",
                                   (revision, content, state, payload["scheduled_epoch"], edit_text, existing["id"]))
                        store.audit(db, "lifecycle-mail", "lifecycle_mail.updated", existing["id"], {"state": state})
                    else:
                        db.execute("""INSERT INTO lifecycle_mail(id,company_id,event_id,revision,payload,state,due_at)
                                      VALUES (?,?,?,?,?,?,?)""",
                                   (store.uid("lifecycle_mail"), policy.company_id, event, revision, content, state,
                                    payload["scheduled_epoch"]))
                for event, row in prior.items():
                    if event not in drafts and row["state"] not in (*TERMINAL, "sending", "withdrawn"):
                        db.execute("""UPDATE lifecycle_mail SET state='withdrawn',approved_by=NULL,approved_at=NULL,review_edit=NULL,
                                      next_attempt=NULL WHERE id=?""", (row["id"],))
                        store.audit(db, "lifecycle-mail", "lifecycle_mail.withdrawn", row["id"])
            return policy

    def list(self) -> dict:
        policy = self.synchronize()
        with store.connect() as db:
            rows = db.execute("""SELECT * FROM lifecycle_mail WHERE company_id=?
                ORDER BY CASE state WHEN 'awaiting_review' THEN 0 WHEN 'needs_data' THEN 1 WHEN 'approved' THEN 2 ELSE 3 END,
                         due_at, id LIMIT 100""", (policy.company_id,)).fetchall()
        items = []
        for row in rows:
            payload = json.loads(row["payload"])
            item = {"id": row["id"], "state": row["state"], **{key: payload[key] for key in (
                "kind", "employee_name", "effective_date", "scheduled_at", "missing")}}
            if "notice_label" in payload:
                item["notice_label"] = payload["notice_label"]
            items.append(item)
        return {"enabled": True, "mode": self.connection.mode, "company_name": policy.company_name, "items": items}

    def notice_options(self, question: str) -> dict:
        policy = _policy(self.connection, self.settings)
        if not policy.exit_notice_template:
            raise Unavailable("퇴사자 추가 안내용 회사 메일 양식을 연결해 주세요.")
        employees = [dict(source_event_id=row["event_id"], employee_name=_plain(row["employee_name"]),
                          effective_date=_plain(row["effective_date"]))
                     for row in _read_source(self.connection, policy.company_id)
                     if row["event_type"] == "exit" and row["status"] == "confirmed"
                     and _plain(row["employee_name"]) and _plain(row["event_id"])]
        employees.sort(key=lambda row: (row["employee_name"], row["effective_date"]))
        return dict(employees=employees, topics=offboarding_notice.TITLES, **offboarding_notice.interpret(question, employees))

    def prepare_notice(self, supplied: offboarding_notice.NoticeInput, actor: str, *, now: float | None = None) -> dict:
        policy = self.synchronize()
        if not policy.exit_notice_template:
            raise Unavailable("퇴사자 추가 안내용 회사 메일 양식을 연결해 주세요.")
        source = _read_source(self.connection, policy.company_id, supplied.source_event_id)
        if len(source) != 1 or source[0]["event_type"] != "exit":
            raise ReviewConflict("인사 원장에서 확인한 퇴사자를 선택해 주세요.")
        key = hashlib.sha256(supplied.model_dump_json().encode()).hexdigest()
        event = "notice:" + key
        notice = offboarding_notice.StoredNotice(**supplied.model_dump(), prepared_at=time.time() if now is None else now, rephrase=True)
        draft, revision = _snapshot(source[0], policy, self.settings, self.connection, notice)
        if draft["missing"]:
            raise ReviewConflict("발송 전에 확인할 항목이 있어요. " + " · ".join(draft["missing"]))
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT id,notice FROM lifecycle_mail WHERE company_id=? AND event_id=?",
                                  (policy.company_id, event)).fetchone()
            if existing and not existing["notice"]:
                raise ReviewConflict("인사 원장과 안내 메일 식별 정보가 중복되었습니다.")
            job_id = existing["id"] if existing else store.uid("lifecycle_mail")
            if not existing:
                db.execute("""INSERT INTO lifecycle_mail(id,company_id,event_id,revision,payload,state,due_at,notice)
                    VALUES(?,?,?,?,?,'awaiting_review',?,?)""",
                           (job_id, policy.company_id, event, revision, json.dumps(draft, ensure_ascii=False),
                            draft["scheduled_epoch"], notice.model_dump_json()))
                store.audit(db, actor, "lifecycle_mail.notice_prepared", job_id, {"topic": notice.topic})
        return self.review(job_id)

    def review(self, job_id: str) -> dict:
        policy = self.synchronize()
        with store.connect() as db:
            row = db.execute("SELECT * FROM lifecycle_mail WHERE company_id=? AND id=?",
                             (policy.company_id, job_id)).fetchone()
        if not row or row["state"] == "withdrawn":
            raise ReviewConflict("현재 인사 DB에서 해당 건을 확인할 수 없습니다.")
        return {"id": row["id"], "state": row["state"], "revision": row["revision"], **json.loads(row["payload"])}

    def edit(self, job_id: str, revision: str, actor: str, *, subject: str, body: str, rephrase: bool) -> dict:
        policy = self.synchronize()
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT * FROM lifecycle_mail WHERE company_id=? AND id=? AND revision=?
                              AND state='awaiting_review'""", (policy.company_id, job_id, revision)).fetchone()
            if not row:
                raise ReviewConflict("메일 또는 인사 정보가 변경되었습니다. 현재 초안을 다시 확인해 주세요.")
            payload = json.loads(row["payload"])
            subject, body = subject.strip(), body.strip()
            if payload["mode"] == "test":
                subject = subject.removeprefix(TEST_SUBJECT_PREFIX.rstrip()).strip()
                body = body.removeprefix(TEST_BODY_HEADER.rstrip()).strip()
            if offboarding_notice.has_private_input(subject) or offboarding_notice.has_private_input(body):
                raise ReviewConflict("인증정보나 주민등록번호를 지운 뒤 작성해 주세요.")
            if rephrase:
                notice = offboarding_notice.StoredNotice.model_validate_json(row["notice"]) if row["notice"] else None
                body = hr_offboarding_writing.notice(notice.topic if notice else 'general', body)
            problems = _mail_problems(subject, body)
            if payload["mode"] == "test" and not problems:
                subject, body = TEST_SUBJECT_PREFIX + subject, TEST_BODY_HEADER + body
                problems = _mail_problems(subject, body)
            if problems:
                raise ReviewConflict("입력 내용을 확인해 주세요. " + " · ".join(problems))
            if (subject, body) != (payload["subject"], payload["body"]):
                prior_edit = json.loads(row["review_edit"]) if row["review_edit"] else None
                source_revision = prior_edit["source_revision"] if prior_edit else revision
                edit = dict(source_revision=source_revision, id=secrets.token_hex(16), subject=subject, body=body)
                payload, revision = _apply_review_edit(payload, source_revision, edit)
                db.execute("UPDATE lifecycle_mail SET revision=?,payload=?,review_edit=? WHERE id=?",
                           (revision, json.dumps(payload, ensure_ascii=False), json.dumps(edit, ensure_ascii=False), job_id))
                store.audit(db, actor, "lifecycle_mail.edited", job_id, {"revision": revision})
        return {"id": job_id, "state": "awaiting_review", "revision": revision, **payload}

    def decide(self, job_id: str, revision: str, actor: str, *, approved: bool, now: float | None = None) -> str:
        policy = self.synchronize()
        state = "approved" if approved else "rejected"
        at = time.time() if now is None else now
        with store.connect() as db:
            result = db.execute("""UPDATE lifecycle_mail SET state=?, approved_by=?, approved_at=?
                WHERE company_id=? AND id=? AND revision=? AND state='awaiting_review'""",
                                (state, actor if approved else None, at if approved else None, policy.company_id,
                                 job_id, revision))
            if result.rowcount != 1:
                raise ReviewConflict("메일 또는 인사 정보가 변경되었습니다. 현재 초안을 다시 확인해 주세요.")
            store.audit(db, actor, "lifecycle_mail." + state, job_id, {"revision": revision})
        return state

    def _claim(self, company: str, at: float) -> sqlite3.Row | None:
        with store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""UPDATE lifecycle_mail SET state='uncertain',claim_until=NULL
                          WHERE company_id=? AND state='sending' AND claim_until<=?""", (company, at))
            row = db.execute("""SELECT * FROM lifecycle_mail WHERE company_id=? AND state='approved'
                AND approved_at IS NOT NULL AND due_at<=? AND (next_attempt IS NULL OR next_attempt<=?)
                ORDER BY due_at,id LIMIT 1""", (company, at, at)).fetchone()
            if row:
                db.execute("UPDATE lifecycle_mail SET state='sending',attempts=attempts+1,claim_until=? WHERE id=?",
                           (at + onboarding.SEND_LEASE_SECONDS, row["id"]))
            return row

    def _finish(self, row: sqlite3.Row, state: str, retry_at: float | None = None, *, attempted: bool = True):
        with store.connect() as db:
            result = db.execute("""UPDATE lifecycle_mail SET state=?,next_attempt=?,claim_until=NULL,attempts=?
                WHERE id=? AND state='sending' AND revision=? AND attempts=?""",
                                (state, retry_at, row["attempts"] + int(attempted),
                                 row["id"], row["revision"], row["attempts"] + 1))
            if result.rowcount:
                store.audit(db, "lifecycle-mail", "lifecycle_mail.delivery", row["id"], {"state": state})

    def tick(self, *, now: float | None = None, send=deliver_welcome) -> None:
        policy = self.synchronize()
        for _ in range(onboarding.WELCOME_PER_POLL):
            at = time.time() if now is None else now
            row = self._claim(policy.company_id, at)
            if not row:
                return
            try:
                latest_policy = _policy(self.connection, self.settings)
                notice = offboarding_notice.StoredNotice.model_validate_json(row["notice"]) if row["notice"] else None
                current = _read_source(self.connection, policy.company_id, notice.source_event_id if notice else row["event_id"])
            except Unavailable:
                self._finish(row, "approved", at + POLL_SECONDS, attempted=False)
                return
            if latest_policy.company_id != policy.company_id or len(current) != 1:
                self._finish(row, "withdrawn")
                continue
            draft, revision = _snapshot(current[0], latest_policy, self.settings, self.connection, notice)
            if row["review_edit"]:
                edit = json.loads(row["review_edit"])
                if edit["source_revision"] == revision and not draft["missing"]:
                    draft, revision = _apply_review_edit(draft, revision, edit)
            if revision != row["revision"] or draft["missing"]:
                self._finish(row, "withdrawn")
                continue
            if self.connection.mode == "preview":
                self._finish(row, "preview")
                continue
            try:
                outcome = send(self.settings, WelcomeMail(draft["recipient"], draft["subject"], draft["body"]))
            except Exception:
                outcome = Outcome("uncertain", "provider_result_unconfirmed")
            attempts = row["attempts"] + 1
            if outcome.state == "retry" and attempts < onboarding.MAX_ATTEMPTS:
                self._finish(row, "approved", at + max(outcome.retry_after, POLL_SECONDS))
            else:
                self._finish(row, "failed" if outcome.state == "retry" else outcome.state)

    def start(self) -> tuple[Event, Thread]:
        stop = Event()

        def run():
            while not stop.is_set():
                try:
                    self.tick()
                except Unavailable:
                    pass
                except Exception as error:
                    logger.warning("Lifecycle mail cycle stopped (%s)", type(error).__name__)
                stop.wait(POLL_SECONDS)

        thread = Thread(target=run, name="klink-lifecycle-mail", daemon=True)
        thread.start()
        return stop, thread
