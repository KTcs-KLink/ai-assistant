"""Chat onboarding authorized independently of payroll and sample employee accounts."""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass, replace
from datetime import date, datetime
from threading import Lock
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator, model_validator

from server import hr_data_policy, hr_runtime

from . import lifecycle_mail, local_employee, offboarding_notice, onboarding, onboarding_welfare, store
from .onboarding_delivery import Settings, is_mailbox, load_settings


CHAT_PATH = "/api/benefits/hr/new-hires/chat"
router = APIRouter(prefix=CHAT_PATH)
SESSION_SECONDS = 3600
PRIVATE = re.compile(r"(?:sk-[A-Za-z0-9_-]{12,}|\b\d{6}[- ]?[1-4]\d{6}\b|(?:010|011)[- ]?\d{3,4}[- ]?\d{4}|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?:api[_ -]?key|access[_ -]?token|password)\s*[:=])", re.I)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


@dataclass(frozen=True)
class OnboardingAccess:
    actor: str
    session_id: str
    settings: Settings


class AccessInput(Strict):
    code: str = Field(min_length=1, max_length=128)


class OperatorSessions:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.lock = Lock()
        self.logins: dict[str, tuple[float, str | None]] = {}

    @property
    def enabled(self) -> bool:
        return self.settings.welcome_provider == "gmail" and bool(
            self.settings.gmail_sender and self.settings.access_code_sha256
        )

    def issue(self, employee_login: str | None = None) -> str:
        token = secrets.token_urlsafe(36)
        now = time.time()
        with self.lock:
            self.logins = {key: login for key, login in self.logins.items() if login[0] > now}
            self.logins[store.hash_token(token)] = (now + SESSION_SECONDS, employee_login)
        return token

    def current(self, request: Request) -> str:
        token = request.cookies.get(cookie_name(request), "")
        if not self.enabled or not re.fullmatch(r"[A-Za-z0-9_-]{48}", token):
            return ""
        key = store.hash_token(token)
        employee_login = getattr(request.state, 'employee_login', None)
        with self.lock:
            expires, bound_login = self.logins.get(key, (0, None))
            return key if expires > time.time() and bound_login == employee_login else ""


def cookie_name(request: Request) -> str:
    # Cookies on localhost are shared across ports unless their names differ.
    return f"klink_onboarding_{request.url.port or 80}"


def sessions(request: Request) -> OperatorSessions:
    if getattr(request.state, "share_access", False) or request.url.hostname not in {"127.0.0.1", "localhost", "testserver"}:
        raise HTTPException(403, "로컬 직원 화면에서 입사 안내에 접속해 주세요.")
    if not hr_data_policy.reference_only():
        local_employee.staff_account(request)
    return request.app.state.onboarding_sessions


def require_access(request: Request) -> OnboardingAccess:
    operator = sessions(request)
    session_id = operator.current(request)
    if not session_id:
        raise HTTPException(401, "입사 안내 접속 키로 로그인해 주세요.")
    settings = operator.settings
    if settings.mode == "live" and not settings.welcome_ready:
        settings = replace(settings, mode="preview")
    return OnboardingAccess(settings.gmail_sender.lower(), session_id, settings)


def start(app):
    settings = replace(load_settings(), recipients=(), teams_url="")
    app.state.onboarding_sessions = operator = OperatorSessions(settings)
    if operator.enabled:
        onboarding.init()
        return onboarding.start_worker(settings)
    return None


def start_lifecycle(app):
    operator = app.state.onboarding_sessions
    lifecycle = lifecycle_mail.LifecycleMail(lifecycle_mail.Connection.from_environment(), operator.settings)
    app.state.lifecycle_mail = lifecycle
    if operator.enabled and lifecycle.connection.configured:
        lifecycle_mail.init()
        return lifecycle.start()
    return None


@router.get("/access")
def access_status(request: Request, response: Response):
    operator = sessions(request)
    actor_session = operator.current(request)
    response.headers["Cache-Control"] = "no-store"
    history_key = hashlib.sha256(("chat-history:" + actor_session).encode()).hexdigest() if actor_session else None
    result = {"available": operator.enabled, "authorized": bool(actor_session)}
    if history_key:
        result["history_key"] = history_key
    return result


@router.post("/access")
def open_access(payload: AccessInput, request: Request, response: Response):
    operator = sessions(request)
    if not operator.enabled:
        raise HTTPException(503, "입사 안내 담당자 접속이 아직 설정되지 않았어요.")
    hr_runtime.limit("master_onboarding_login", request.client.host if request.client else "local", 5, 60)
    if not hmac.compare_digest(hashlib.sha256(payload.code.encode()).hexdigest(), operator.settings.access_code_sha256):
        raise HTTPException(401, "입사 안내 접속 키를 확인해 주세요.")
    previous = operator.current(request)
    if previous:
        with operator.lock:
            operator.logins.pop(previous, None)
    token = operator.issue(getattr(request.state, 'employee_login', None))
    response.set_cookie(cookie_name(request), token, max_age=SESSION_SECONDS, httponly=True,
                        samesite="strict", secure=request.url.scheme == "https", path=CHAT_PATH)
    return {"available": True, "authorized": True}


@router.delete("/access", status_code=204)
def close_access(request: Request, response: Response):
    operator = sessions(request)
    session_id = operator.current(request)
    with operator.lock:
        operator.logins.pop(session_id, None)
    response.delete_cookie(cookie_name(request), path=CHAT_PATH, httponly=True, samesite="strict")


class NewHire(Strict):
    hire_number: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=80)
    department: str = Field(min_length=1, max_length=80)
    job_title: str = Field(default="", max_length=80)
    starts_on: date

    @model_validator(mode="after")
    def validate_fields(self):
        self.hire_number = self.hire_number.strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,31}", self.hire_number) or PRIVATE.search(self.hire_number):
            raise ValueError("Invalid hire number")
        for field_name in ("name", "department", "job_title"):
            value = unicodedata.normalize("NFC", getattr(self, field_name))
            if PRIVATE.search(value) or any(unicodedata.category(char).startswith("C") for char in value):
                raise ValueError("Invalid roster text")
            value = value.strip()
            if field_name != "job_title" and not value:
                raise ValueError("Missing roster text")
            setattr(self, field_name, value)
        return self


class WelcomeRoster(Strict):
    roster: str = Field(min_length=1)


class WelcomeConfirmation(WelcomeRoster):
    review: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed: Literal[True]


_WELCOME_REVIEW_KEY = secrets.token_bytes(32)
_WELCOME_HEADER = ("관리번호", "이름", "이메일", "입사일", "부서", "직무")
_WELCOME_COLUMN_LABELS = dict(hire_number="관리번호", name="이름", starts_on="입사일", department="부서", job_title="직무")


class LifecycleReviewInput(Strict):
    job_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")


class LifecycleReviewedInput(LifecycleReviewInput):
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    review: str = Field(pattern=r"^[0-9a-f]{64}$")


class LifecycleDecision(LifecycleReviewedInput):
    decision: Literal["approve", "reject"]


class LifecycleEdit(LifecycleReviewedInput):
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20000)
    rephrase: bool = False


def _lifecycle_review(scope: OnboardingAccess, job_id: str, revision: str) -> str:
    data = json.dumps(["lifecycle-mail", scope.session_id, job_id, revision]).encode()
    return hmac.digest(_WELCOME_REVIEW_KEY, data, "sha256").hex()


def _reviewable_lifecycle_draft(scope: OnboardingAccess, draft: dict) -> dict:
    if draft["state"] == "awaiting_review":
        draft["review"] = _lifecycle_review(scope, draft["id"], draft["revision"])
    return draft


def _check_lifecycle_review(scope: OnboardingAccess, payload: LifecycleReviewedInput):
    if not hmac.compare_digest(payload.review, _lifecycle_review(scope, payload.job_id, payload.revision)):
        raise HTTPException(409, "현재 접속에서 메일 미리보기를 다시 확인해 주세요.")


class LifecycleNoticeQuestion(Strict):
    question: str = Field(min_length=2, max_length=6000)


@router.post("/lifecycle-mail/notice-options")
def lifecycle_notice_options(payload: LifecycleNoticeQuestion, request: Request, response: Response,
                             scope: OnboardingAccess = Depends(require_access)):
    response.headers["Cache-Control"] = "no-store"
    try:
        return request.app.state.lifecycle_mail.notice_options(payload.question)
    except lifecycle_mail.Unavailable as error:
        raise HTTPException(503, str(error)) from None


@router.post("/lifecycle-mail/notice")
def prepare_lifecycle_notice(payload: offboarding_notice.NoticeInput, request: Request, response: Response,
                             scope: OnboardingAccess = Depends(require_access)):
    response.headers["Cache-Control"] = "no-store"
    try:
        return _reviewable_lifecycle_draft(scope, request.app.state.lifecycle_mail.prepare_notice(payload, scope.actor))
    except lifecycle_mail.Unavailable as error:
        raise HTTPException(503, str(error)) from None
    except lifecycle_mail.ReviewConflict as error:
        raise HTTPException(409, str(error)) from None


@router.get("/lifecycle-mail")
def list_lifecycle_mail(request: Request, response: Response, scope: OnboardingAccess = Depends(require_access)):
    response.headers["Cache-Control"] = "no-store"
    service = request.app.state.lifecycle_mail
    try:
        return service.list()
    except lifecycle_mail.Unavailable as error:
        return {"enabled": False, "mode": service.connection.mode, "message": str(error), "items": []}


@router.post("/lifecycle-mail/review")
def review_lifecycle_mail(payload: LifecycleReviewInput, request: Request, response: Response,
                          scope: OnboardingAccess = Depends(require_access)):
    response.headers["Cache-Control"] = "no-store"
    try:
        draft = request.app.state.lifecycle_mail.review(payload.job_id)
    except lifecycle_mail.Unavailable as error:
        raise HTTPException(503, str(error)) from None
    except lifecycle_mail.ReviewConflict as error:
        raise HTTPException(409, str(error)) from None
    return _reviewable_lifecycle_draft(scope, draft)


@router.post("/lifecycle-mail/edit")
def edit_lifecycle_mail(payload: LifecycleEdit, request: Request, response: Response,
                        scope: OnboardingAccess = Depends(require_access)):
    response.headers["Cache-Control"] = "no-store"
    _check_lifecycle_review(scope, payload)
    try:
        draft = request.app.state.lifecycle_mail.edit(payload.job_id, payload.revision, scope.actor,
                                                     subject=payload.subject, body=payload.body, rephrase=payload.rephrase)
    except lifecycle_mail.Unavailable as error:
        raise HTTPException(503, str(error)) from None
    except lifecycle_mail.ReviewConflict as error:
        raise HTTPException(409, str(error)) from None
    return _reviewable_lifecycle_draft(scope, draft)


@router.post("/lifecycle-mail/decision")
def decide_lifecycle_mail(payload: LifecycleDecision, request: Request, response: Response,
                          scope: OnboardingAccess = Depends(require_access)):
    response.headers["Cache-Control"] = "no-store"
    _check_lifecycle_review(scope, payload)
    try:
        return {"state": request.app.state.lifecycle_mail.decide(
            payload.job_id, payload.revision, scope.actor, approved=payload.decision == "approve")}
    except lifecycle_mail.Unavailable as error:
        raise HTTPException(503, str(error)) from None
    except lifecycle_mail.ReviewConflict as error:
        raise HTTPException(409, str(error)) from None


def _welcome_entries(roster: str) -> list[dict[str, str]]:
    text = roster.lstrip("\ufeff")
    first = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = "\t" if "\t" in first else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, skipinitialspace=delimiter == ",", strict=True)
    entries = []
    first_row = True
    try:
        for row in reader:
            cells = [cell.strip() for cell in row]
            if not any(cells):
                continue
            if first_row and tuple(cells) in (_WELCOME_HEADER, _WELCOME_HEADER[:-1]):
                first_row = False
                continue
            first_row = False
            label = f"{reader.line_num}행"
            if len(cells) not in (5, 6):
                raise HTTPException(422, f"{label}의 열 순서를 확인해 주세요. 관리번호, 이름, 이메일, 입사일, 부서, 직무 순서입니다.")
            number, name, recipient, starts_on, department, *job = cells
            if not is_mailbox(recipient):
                raise HTTPException(422, f"{label}의 이메일 주소를 확인해 주세요.")
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", starts_on):
                raise HTTPException(422, f"{label}의 입사일을 YYYY-MM-DD 형식으로 입력해 주세요.")
            try:
                hire = NewHire(hire_number=number, name=name, department=department, job_title=job[0] if job else "",
                               starts_on=starts_on)
            except ValidationError as exc:
                location = exc.errors(include_input=False)[0]["loc"]
                field = _WELCOME_COLUMN_LABELS.get(location[0], "관리번호, 이름, 부서, 직무") if location else "관리번호, 이름, 부서, 직무"
                raise HTTPException(422, f"{label}의 {field} 값을 확인해 주세요.") from None
            entries.append({**hire.model_dump(mode="json"), "recipient": recipient})
    except csv.Error:
        raise HTTPException(422, f"{reader.line_num}행의 따옴표나 구분 기호를 확인해 주세요.") from None
    if not entries:
        raise HTTPException(422, "명단에 입사자를 한 명 이상 입력해 주세요.")
    return entries


def _welcome_review(session_id: str, settings: Settings, entries: list[dict[str, str]], welfare_reference: str) -> str:
    messages = [onboarding.welcome_message(entry, welfare_reference=welfare_reference) for entry in entries]
    drafts = [(message.recipient, message.subject, message.body) for message in messages]
    reviewed = json.dumps(
        ["staff-chat", session_id, settings.mode, settings.welcome_provider, settings.welcome_sender.lower(), entries, drafts],
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
    return hmac.digest(_WELCOME_REVIEW_KEY, reviewed, "sha256").hex()


class StaffRosterQuery(Strict):
    starts_on: Literal["today", "all"] | date = "today"
    recipients: dict[str, str] = Field(default_factory=dict)


class WelcomeRecipient(NewHire):
    recipient: str = Field(max_length=254)

    @model_validator(mode="after")
    def validate_recipient(self):
        if not is_mailbox(self.recipient):
            raise ValueError("Invalid roster email")
        return self


class RegistrationForm(Strict):
    entries: list[WelcomeRecipient] = Field(min_length=1)


class FirstDayValues(Strict):
    first_day_time: str = Field(default="", max_length=120)
    first_day_place: str = Field(default="", max_length=500)
    preparation: str = Field(default="", max_length=1600)

    @field_validator(*onboarding.FIRST_DAY_FIELDS)
    @classmethod
    def normalize_first_day(cls, value: str, info: ValidationInfo) -> str:
        value = unicodedata.normalize("NFC", value.replace("\r\n", "\n")).strip()
        if not value:
            return ""
        if any(unicodedata.category(char).startswith("C") and char not in {"\n", "\t"} for char in value):
            raise ValueError("Invalid first-day text")
        compact = re.sub(r"[\s.!。]+", "", value)
        if info.field_name == "preparation" and re.fullmatch(
                r"(?:별도)?(?:(?:준비|제출|지참)(?:할)?)?(?:서류(?:는|가)?)?(?:필요)?없(?:음|어요|습니다)", compact):
            return "없음"
        if compact in {"", "미정", "미확인", "확인중", "확인필요", "추후안내", "없음", "없어요"}:
            raise ValueError("First-day details must be confirmed")
        if info.field_name != "preparation" and "\n" in value:
            raise ValueError("Use one line for the time and place")
        return value


class FirstDayUpdate(FirstDayValues):
    hire_number: str = Field(pattern=r"^[A-Z0-9][A-Z0-9-]{0,31}$")

    @model_validator(mode="after")
    def require_one_value(self):
        if not any(getattr(self, field) for field in onboarding.FIRST_DAY_FIELDS):
            raise ValueError("Provide at least one first-day field")
        return self


class StaffFirstDayEdits(Strict):
    starts_on: date
    updates: list[FirstDayUpdate] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_hires(self):
        if len({update.hire_number for update in self.updates}) != len(self.updates):
            raise ValueError("Duplicate first-day update")
        return self


class ReviewedWelcomeRecipient(WelcomeRecipient, FirstDayValues):
    @model_validator(mode="after")
    def require_all_values(self):
        if not all(getattr(self, field) for field in onboarding.FIRST_DAY_FIELDS):
            raise ValueError("Review requires complete first-day details")
        return self


class StaffWelcomeConfirmation(Strict):
    entries: list[ReviewedWelcomeRecipient] = Field(min_length=1)
    review: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed: Literal[True]


def _seoul_today() -> date:
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


@router.post("/register")
def register_staff_chat_roster(payload: RegistrationForm | WelcomeRoster, scope: OnboardingAccess = Depends(require_access)):
    entries = ([entry.model_dump(mode="json") for entry in payload.entries]
               if isinstance(payload, RegistrationForm) else _welcome_entries(payload.roster))
    try:
        return onboarding.register_employee_roster(scope.actor, entries)
    except onboarding.WelcomeConflict as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("/roster")
def staff_chat_roster(payload: StaffRosterQuery, scope: OnboardingAccess = Depends(require_access)):
    starts_on = _seoul_today() if payload.starts_on == "today" else payload.starts_on
    day = starts_on.isoformat() if isinstance(starts_on, date) else None
    settings = scope.settings
    items = onboarding.employee_roster(scope.actor, day)
    pending = [item for item in items if item["welcome"] is None] if day else []
    missing = {item["hire_number"] for item in pending if not item["recipient"]}
    if payload.recipients.keys() - missing or not all(map(is_mailbox, payload.recipients.values())):
        raise HTTPException(422, "이메일이 비어 있는 입사자의 관리번호와 주소를 확인해 주세요.")
    for item in pending:
        if item["hire_number"] in payload.recipients:
            item["recipient"] = payload.recipients[item["hire_number"]]
    result = {"date": day, "mode": settings.mode, "items": items, "mail": None, "mail_error": None,
              "missing_recipients": sorted(missing - payload.recipients.keys()),
              "first_day_needed": [],
              "delivery": {"provider": settings.welcome_provider, "sender": settings.welcome_sender,
                           "configured": settings.welcome_ready}}
    for item in pending:
        fields = [field for field in onboarding.FIRST_DAY_FIELDS if not item[field]]
        if fields:
            result["first_day_needed"].append({"hire_number": item["hire_number"], "name": item["name"], "fields": fields})
    if not pending or result["missing_recipients"] or result["first_day_needed"]:
        return result
    fields = (*onboarding.HIRE_FIELDS, "recipient", *onboarding.FIRST_DAY_FIELDS)
    entries = [{field: item[field] for field in fields} for item in pending]
    try:
        welfare_reference = onboarding_welfare.for_delivery(settings.mode)
        drafts = onboarding.preview_welcome(entries, employee_owner=scope.actor, welfare_reference=welfare_reference)
    except HTTPException as exc:
        return {**result, "mail_error": str(exc.detail)}
    except onboarding.WelcomeConflict as exc:
        return {**result, "mail_error": str(exc)}
    approved_entries = [entry for entry, draft in zip(entries, drafts) if draft["state"] is None]
    if approved_entries:
        result["mail"] = {"entries": approved_entries, "drafts": [draft for draft in drafts if draft["state"] is None],
                          "review": _welcome_review(scope.session_id, settings, approved_entries, welfare_reference)}
    return result


@router.post("/welcome-details", status_code=204)
def save_staff_first_day(payload: StaffFirstDayEdits, scope: OnboardingAccess = Depends(require_access)):
    try:
        onboarding.save_first_day(scope.actor, payload.starts_on.isoformat(),
                                  [entry.model_dump() for entry in payload.updates])
    except onboarding.WelcomeConflict as exc:
        raise HTTPException(409, str(exc)) from None
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/confirm")
def confirm_staff_chat_welcome(payload: StaffWelcomeConfirmation,
                               scope: OnboardingAccess = Depends(require_access)):
    settings = scope.settings
    entries = [entry.model_dump(mode="json") for entry in payload.entries]
    welfare_reference = onboarding_welfare.for_delivery(settings.mode)
    review = _welcome_review(scope.session_id, settings, entries, welfare_reference)
    if not hmac.compare_digest(payload.review, review):
        raise HTTPException(409, "명단·안내 내용 또는 접속 상태가 바뀌었습니다. 입사자 명단을 다시 조회해 주세요.")
    try:
        return onboarding.confirm_welcome(scope.actor, entries, settings, employee_owner=scope.actor,
                                          existing_only=True, welfare_reference=welfare_reference)
    except onboarding.WelcomeConflict as exc:
        raise HTTPException(409, str(exc)) from None


@router.get("/status")
def staff_chat_welcome_status(starts_on: date, scope: OnboardingAccess = Depends(require_access)):
    return {"items": onboarding.employee_roster(scope.actor, starts_on.isoformat())}
