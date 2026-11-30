from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date
from threading import Event, Thread

from . import store
from .onboarding_delivery import CHANNELS, Digest, Outcome, Settings, WelcomeMail, deliver, deliver_welcome


BATCH_SECONDS = 60
POLL_SECONDS = 5
MAX_ATTEMPTS = 3
SEND_LEASE_SECONDS = 180
WELCOME_PER_POLL = 10
HIRE_FIELDS = ("hire_number", "name", "department", "job_title", "starts_on")
FIRST_DAY_FIELDS = ("first_day_time", "first_day_place", "preparation")
WELCOME_FIELDS = ("recipient", "subject", "body", "mode", "state", "provider")
logger = logging.getLogger(__name__)


def init() -> None:
    with store.connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS onboarding_batches (
          id TEXT PRIMARY KEY, mode TEXT NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS onboarding_new_hires (
          id TEXT PRIMARY KEY, hire_number TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
          department TEXT NOT NULL, job_title TEXT NOT NULL, starts_on TEXT NOT NULL,
          registered_at REAL NOT NULL, mode TEXT NOT NULL,
          batch_id TEXT REFERENCES onboarding_batches(id));
        CREATE INDEX IF NOT EXISTS onboarding_new_hires_due
          ON onboarding_new_hires(registered_at) WHERE batch_id IS NULL;
        CREATE INDEX IF NOT EXISTS onboarding_new_hires_batch ON onboarding_new_hires(batch_id);
        CREATE TABLE IF NOT EXISTS onboarding_deliveries (
          batch_id TEXT NOT NULL REFERENCES onboarding_batches(id), channel TEXT NOT NULL,
          state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, due_at REAL NOT NULL,
          claim_until REAL, reason TEXT NOT NULL DEFAULT '', PRIMARY KEY(batch_id, channel));
        CREATE TABLE IF NOT EXISTS onboarding_welcome_mail (
          hire_id TEXT PRIMARY KEY REFERENCES onboarding_new_hires(id),
          recipient TEXT NOT NULL COLLATE NOCASE, starts_on TEXT NOT NULL,
          subject TEXT NOT NULL, body TEXT NOT NULL, mode TEXT NOT NULL,
          provider TEXT NOT NULL DEFAULT 'graph', sender TEXT NOT NULL DEFAULT '',
          state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, due_at REAL NOT NULL,
          claim_until REAL, reason TEXT NOT NULL DEFAULT '', UNIQUE(recipient, starts_on));
        CREATE INDEX IF NOT EXISTS onboarding_welcome_due
          ON onboarding_welcome_mail(mode, due_at) WHERE state='queued';
        """)
        conn.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(onboarding_new_hires)")}
        if "employee_owner" not in columns:
            conn.execute("ALTER TABLE onboarding_new_hires ADD COLUMN employee_owner TEXT")
        if "recipient" not in columns:
            conn.execute("ALTER TABLE onboarding_new_hires ADD COLUMN recipient TEXT")
        for field in FIRST_DAY_FIELDS:
            if field not in columns:
                conn.execute(f"ALTER TABLE onboarding_new_hires ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")
        welcome_columns = {row["name"] for row in conn.execute("PRAGMA table_info(onboarding_welcome_mail)")}
        if "provider" not in welcome_columns:
            conn.execute("ALTER TABLE onboarding_welcome_mail ADD COLUMN provider TEXT NOT NULL DEFAULT 'graph'")
        if "sender" not in welcome_columns:
            conn.execute("ALTER TABLE onboarding_welcome_mail ADD COLUMN sender TEXT NOT NULL DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS onboarding_employee_owner ON onboarding_new_hires(employee_owner)")


class AlreadyRegistered(ValueError):
    pass


class WelcomeConflict(ValueError):
    pass


def _existing_hire(conn, data: dict[str, str], employee_owner: str | None):
    row = conn.execute("SELECT * FROM onboarding_new_hires WHERE hire_number=?", (data["hire_number"],)).fetchone()
    if row and ((employee_owner is not None and row["employee_owner"] != employee_owner)
                or any(row[key] != data[key] for key in HIRE_FIELDS)):
        raise AlreadyRegistered
    return row


def _insert_hire(conn, actor: str, data: dict[str, str], mode: str, now: float, employee_owner: str | None) -> str:
    hire_id = store.uid("hire")
    conn.execute("""INSERT INTO onboarding_new_hires
        (id, hire_number, name, department, job_title, starts_on, registered_at, mode, employee_owner, recipient)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (hire_id, *(data[key] for key in HIRE_FIELDS), now, mode, employee_owner, data.get("recipient")))
    store.audit(conn, actor, "onboarding.register", hire_id)
    return hire_id


def register(actor: str, data: dict[str, str], settings: Settings, *, employee_owner: str | None = None,
             now: float | None = None) -> dict:
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = _existing_hire(conn, data, employee_owner)
        if existing:
            return {"id": existing["id"], "created": False}
        hire_id = _insert_hire(conn, actor, data, settings.mode, time.time() if now is None else now, employee_owner)
        return {"id": hire_id, "created": True}


@dataclass(frozen=True)
class WelcomePlan:
    hire: dict[str, str]
    hire_id: str | None
    message: WelcomeMail
    state: str | None
    mode: str | None


def welcome_message(entry: dict[str, str], *, welfare_reference: str = "") -> WelcomeMail:
    name = entry["name"]
    start = date.fromisoformat(entry["starts_on"])
    lines = [f"{name}님, 안녕하세요.", "", "입사를 환영합니다."]
    if all(entry.get(field) for field in FIRST_DAY_FIELDS):
        place = entry["first_day_place"]
        place_label = "접속 안내" if place.startswith(("온라인 ", "온라인(", "화상 접속", "https://", "http://")) else "출근 장소"
        lines.extend(("", "첫 출근 안내", f"- 출근 시간 {entry['first_day_time']}", f"- {place_label} {place}",
                      "", "입사 전 준비 사항"))
        preparation = entry["preparation"]
        if preparation == "없음":
            lines.append("첫 출근에 맞춰 별도로 준비하실 서류는 없습니다.")
        else:
            lines.extend(f"- {line.strip()}" for line in preparation.splitlines() if line.strip())
    lines.extend(("", "입사 정보", f"- 입사일 {start.year}년 {start.month}월 {start.day}일",
                  f"- 소속 부서 {entry['department']}"))
    if entry["job_title"]:
        lines.append(f"- 직무 {entry['job_title']}")
    if welfare_reference:
        lines.extend(("", welfare_reference))
    lines.extend(("", "첫 출근이나 입사 준비에 관해 궁금하신 점은 인사 담당자에게 문의해 주세요.",
                  "", "감사합니다.", "인사 담당자 드림"))
    return WelcomeMail(entry["recipient"], f"[K:LINK] {name}님 입사 안내", "\n".join(lines))


def _welcome_plan(conn, entries: list[dict[str, str]], employee_owner: str | None, *,
                  welfare_reference: str = "", check_first_day: bool = False) -> list[WelcomePlan]:
    plans = []
    numbers = set()
    deliveries = set()
    for index, entry in enumerate(entries, 1):
        number = entry["hire_number"]
        recipient_date = (entry["recipient"].lower(), entry["starts_on"])
        label = f"명단 {index}번째 입사자"
        unavailable = f"{label}의 관리번호·이메일·입사일을 다시 확인해 주세요."
        if number in numbers or recipient_date in deliveries:
            raise WelcomeConflict(f"{label}의 관리번호 또는 이메일과 입사일 조합이 명단에 중복됩니다.")
        numbers.add(number)
        deliveries.add(recipient_date)
        try:
            hire = _existing_hire(conn, entry, employee_owner)
        except AlreadyRegistered:
            message = unavailable if employee_owner is not None else f"{label}의 관리번호가 기존 명단의 다른 정보에 연결되어 있습니다."
            raise WelcomeConflict(message) from None
        if hire and hire["recipient"] and hire["recipient"].lower() != recipient_date[0]:
            raise WelcomeConflict(f"{label}의 이메일이 등록된 주소와 다릅니다.")
        hire_id = hire["id"] if hire else None
        previous = conn.execute("SELECT * FROM onboarding_welcome_mail WHERE hire_id=?", (hire_id,)).fetchone()
        if previous:
            if previous["recipient"].lower() != recipient_date[0]:
                raise WelcomeConflict(f"{label}의 입사 안내가 기존 수신자에게 이미 등록되어 있습니다.")
            stored = WelcomeMail(previous["recipient"], previous["subject"], previous["body"])
            plans.append(WelcomePlan(entry, hire_id, stored, previous["state"], previous["mode"]))
            continue
        if check_first_day and (not hire or any(not entry.get(field) or hire[field] != entry[field]
                                                for field in FIRST_DAY_FIELDS)):
            raise WelcomeConflict("첫 출근 안내가 비어 있거나 바뀌었어요. 명단에서 메일을 다시 확인해 주세요.")
        same_recipient = conn.execute("SELECT 1 FROM onboarding_welcome_mail WHERE recipient=? AND starts_on=?",
                                      recipient_date).fetchone()
        roster_recipient = conn.execute("""SELECT 1 FROM onboarding_new_hires
            WHERE recipient=? COLLATE NOCASE AND starts_on=? AND hire_number<>?""", (*recipient_date, number)).fetchone()
        if same_recipient or roster_recipient:
            message = unavailable if employee_owner is not None else f"{label}의 이메일과 입사일 조합으로 이미 안내가 등록되어 있습니다."
            raise WelcomeConflict(message)
        plans.append(WelcomePlan(entry, hire_id, welcome_message(entry, welfare_reference=welfare_reference), None, None))
    return plans


def preview_welcome(entries: list[dict[str, str]], *, employee_owner: str | None = None,
                    welfare_reference: str = "") -> list[dict]:
    with store.connect() as conn:
        conn.execute("BEGIN")
        plans = _welcome_plan(conn, entries, employee_owner, welfare_reference=welfare_reference, check_first_day=True)
        return [{"hire_number": plan.hire["hire_number"], "name": plan.hire["name"],
                 "recipient": plan.message.recipient, "subject": plan.message.subject, "body": plan.message.body,
                 "state": plan.state, "mode": plan.mode} for plan in plans]


def register_employee_roster(actor: str, entries: list[dict[str, str]], *, now: float | None = None) -> dict:
    registered, updated = 0, 0
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        at = time.time() if now is None else now
        for plan in _welcome_plan(conn, entries, actor):
            if plan.hire_id is None:
                _insert_hire(conn, actor, plan.hire, "preview", at, actor)
                registered += 1
            elif plan.state is None:
                changed = conn.execute("""UPDATE onboarding_new_hires SET recipient=?
                    WHERE id=? AND recipient IS NULL AND employee_owner=?""", (plan.message.recipient, plan.hire_id, actor))
                if changed.rowcount:
                    store.audit(conn, actor, "onboarding.address_added", plan.hire_id)
                    updated += 1
    return {"registered": registered, "updated": updated, "existing": len(entries) - registered - updated}


def save_first_day(actor: str, day: str, entries: list[dict[str, str]]) -> None:
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for entry in entries:
            hire = conn.execute("""
                SELECT h.*, w.state AS welcome_state FROM onboarding_new_hires h
                LEFT JOIN onboarding_welcome_mail w ON w.hire_id=h.id
                WHERE h.hire_number=? AND h.employee_owner=? AND h.starts_on=?
            """, (entry["hire_number"], actor, day)).fetchone()
            if not hire or hire["welcome_state"] is not None:
                raise WelcomeConflict("입사일과 관리번호를 확인한 뒤 안내 정보를 다시 입력해 주세요.")
            values = {field: entry.get(field) or hire[field] for field in FIRST_DAY_FIELDS}
            changed = [field for field in FIRST_DAY_FIELDS if values[field] != hire[field]]
            if changed:
                conn.execute("""UPDATE onboarding_new_hires
                    SET first_day_time=?, first_day_place=?, preparation=? WHERE id=?""",
                    (*(values[field] for field in FIRST_DAY_FIELDS), hire["id"]))
                store.audit(conn, actor, "onboarding.first_day_updated", hire["id"], {"fields": changed})


def confirm_welcome(actor: str, entries: list[dict[str, str]], settings: Settings, *, employee_owner: str | None = None,
                    existing_only: bool = False, welfare_reference: str = "", now: float | None = None) -> dict:
    registered, queued = 0, 0
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        at = time.time() if now is None else now
        for plan in _welcome_plan(conn, entries, employee_owner, welfare_reference=welfare_reference,
                                  check_first_day=existing_only):
            if plan.state is not None:
                continue
            hire_id = plan.hire_id
            if hire_id is None:
                if existing_only:
                    raise WelcomeConflict("등록 명단이 바뀌었습니다. 입사자 명단을 다시 조회해 주세요.")
                hire_id = _insert_hire(conn, actor, plan.hire, settings.mode, at, employee_owner)
                registered += 1
            message = plan.message
            conn.execute("""INSERT INTO onboarding_welcome_mail
                (hire_id, recipient, starts_on, subject, body, mode, provider, sender, state, due_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)""",
                (hire_id, message.recipient, plan.hire["starts_on"], message.subject, message.body, settings.mode,
                 settings.welcome_provider, settings.welcome_sender, at))
            store.audit(conn, actor, "onboarding.welcome_confirmed", hire_id, {"mode": settings.mode})
            queued += 1
    return {"registered": registered, "queued": queued, "existing": len(entries) - queued}


def _digest(rows) -> Digest:
    first, last = rows[0]["starts_on"], rows[-1]["starts_on"]
    dates = first if first == last else f"{first} ~ {last}"
    subject = f"[K:LINK] 신규 입사자 {len(rows)}명"
    lines = [f"입사 예정일 {dates}", ""]
    for row in rows:
        job = f" / {row['job_title']}" if row["job_title"] else ""
        lines.append(f"- {row['starts_on']} · {row['name']} · {row['department']}{job}")
    return Digest(subject, "\n".join(lines), len(rows), dates)


def _digest_for(conn, batch_id: str, employee_owner: str | None = None) -> Digest:
    return _digest(conn.execute("""SELECT starts_on, name, department, job_title
        FROM onboarding_new_hires WHERE batch_id=? AND (? IS NULL OR employee_owner=?)
        ORDER BY starts_on, hire_number""", (batch_id, employee_owner, employee_owner)).fetchall())


def _roster_items(conn, employee_owner: str | None, starts_on: str | None = None) -> list[dict]:
    rows = conn.execute("""
            SELECT h.id, h.hire_number, h.name, h.department, h.job_title, h.starts_on,
                   h.first_day_time, h.first_day_place, h.preparation,
                   COALESCE(w.recipient, h.recipient) AS recipient,
                   COALESCE(m.state, 'waiting') AS mail_state, COALESCE(t.state, 'waiting') AS teams_state,
                   w.recipient AS welcome_recipient, w.subject AS welcome_subject, w.body AS welcome_body,
                   w.mode AS welcome_mode, w.state AS welcome_state, w.provider AS welcome_provider
            FROM onboarding_new_hires h
            LEFT JOIN onboarding_deliveries m ON m.batch_id=h.batch_id AND m.channel='mail'
            LEFT JOIN onboarding_deliveries t ON t.batch_id=h.batch_id AND t.channel='teams'
            LEFT JOIN onboarding_welcome_mail w ON w.hire_id=h.id
            WHERE (? IS NULL OR h.employee_owner=?) AND (? IS NULL OR h.starts_on=?)
            ORDER BY h.starts_on DESC, h.registered_at DESC, h.hire_number""",
        (employee_owner, employee_owner, starts_on, starts_on))
    items = []
    for row in rows:
        item = dict(row)
        welcome = {field: item.pop(f"welcome_{field}") for field in WELCOME_FIELDS}
        items.append({**item, "welcome": welcome if welcome["state"] is not None else None})
    return items


def employee_roster(employee_owner: str, starts_on: str | None) -> list[dict]:
    with store.connect() as conn:
        return _roster_items(conn, employee_owner, starts_on)


def snapshot(settings: Settings, *, employee_owner: str | None = None) -> dict:
    with store.connect() as conn:
        conn.execute("BEGIN")
        items = _roster_items(conn, employee_owner)
        batch = conn.execute("""SELECT b.id, b.mode, b.created_at FROM onboarding_batches b
            WHERE ? IS NULL OR EXISTS (SELECT 1 FROM onboarding_new_hires h WHERE h.batch_id=b.id AND h.employee_owner=?)
            ORDER BY b.created_at DESC, b.rowid DESC LIMIT 1""", (employee_owner, employee_owner)).fetchone()
        latest = None
        if batch:
            digest = _digest_for(conn, batch["id"], employee_owner)
            deliveries = conn.execute("SELECT channel, state FROM onboarding_deliveries WHERE batch_id=?", (batch["id"],))
            latest = {**dict(batch), "count": digest.count, "subject": digest.subject, "body": digest.body,
                      "states": {row["channel"]: row["state"] for row in deliveries}}
    return {"items": items, "latest": latest, "mode": settings.mode, "batch_seconds": BATCH_SECONDS,
            "configured": {channel: settings.configured(channel) for channel in CHANNELS},
            "welcome_mail_configured": settings.welcome_ready}


def _batch_due(now: float) -> None:
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        first = conn.execute("""SELECT mode, registered_at FROM onboarding_new_hires
            WHERE batch_id IS NULL AND registered_at<=? ORDER BY registered_at LIMIT 1""",
            (now - BATCH_SECONDS,)).fetchone()
        if not first:
            return
        batch_id = store.uid("hire-digest")
        conn.execute("INSERT INTO onboarding_batches VALUES (?, ?, ?)", (batch_id, first["mode"], now))
        updated = conn.execute("""UPDATE onboarding_new_hires SET batch_id=?
            WHERE batch_id IS NULL AND mode=? AND registered_at<=?""",
            (batch_id, first["mode"], first["registered_at"] + BATCH_SECONDS))
        initial_state = "preview" if first["mode"] == "preview" else "queued"
        conn.executemany("INSERT INTO onboarding_deliveries (batch_id, channel, state, due_at) VALUES (?, ?, ?, ?)",
                         ((batch_id, channel, initial_state, now) for channel in CHANNELS))
        store.audit(conn, "onboarding-worker", "onboarding.digest", batch_id,
                    {"count": updated.rowcount, "mode": first["mode"]})


def _claim(channel: str, now: float) -> tuple[str, int, Digest] | None:
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT batch_id, attempts FROM onboarding_deliveries
            WHERE channel=? AND state='queued' AND due_at<=? ORDER BY due_at, batch_id LIMIT 1""",
            (channel, now)).fetchone()
        if not row:
            return None
        batch_id, attempts = row["batch_id"], row["attempts"] + 1
        conn.execute("""UPDATE onboarding_deliveries SET state='sending', attempts=?, claim_until=?
            WHERE batch_id=? AND channel=?""", (attempts, now + SEND_LEASE_SECONDS, batch_id, channel))
        return batch_id, attempts, _digest_for(conn, batch_id)


def _next_delivery(result: Outcome, attempts: int, now: float) -> tuple[str, float]:
    state = result.state
    due_at = now
    if state == "retry":
        state = "failed" if attempts >= MAX_ATTEMPTS else "queued"
        due_at += max(30 * 2 ** (attempts - 1), result.retry_after)
    return state, due_at


def _finish(channel: str, batch_id: str, attempts: int, result: Outcome, now: float) -> None:
    state, due_at = _next_delivery(result, attempts, now)
    with store.connect() as conn:
        changed = conn.execute("""UPDATE onboarding_deliveries SET state=?, reason=?, due_at=?, claim_until=NULL
            WHERE batch_id=? AND channel=? AND state='sending' AND attempts=?""",
            (state, result.reason, due_at, batch_id, channel, attempts))
        if changed.rowcount:
            store.audit(conn, "onboarding-worker", "onboarding.delivery", batch_id,
                        {"channel": channel, "state": state, "attempts": attempts, "reason": result.reason})


def _claim_welcome(settings: Settings, now: float) -> tuple[str, int, WelcomeMail] | None:
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT * FROM onboarding_welcome_mail
            WHERE mode='live' AND state='queued' AND provider=? AND (sender='' OR sender=? COLLATE NOCASE)
              AND due_at<=? ORDER BY due_at, rowid LIMIT 1""", (settings.welcome_provider, settings.welcome_sender, now)).fetchone()
        if row is None:
            return None
        attempts = row["attempts"] + 1
        conn.execute("""UPDATE onboarding_welcome_mail SET state='sending', attempts=?, claim_until=?
            WHERE hire_id=?""", (attempts, now + SEND_LEASE_SECONDS, row["hire_id"]))
        return row["hire_id"], attempts, WelcomeMail(row["recipient"], row["subject"], row["body"])


def _process_welcome(settings: Settings, now: float | None, send) -> None:
    at = time.time() if now is None else now
    with store.connect() as conn:
        conn.execute("""UPDATE onboarding_welcome_mail SET state='preview'
            WHERE mode='preview' AND state='queued' AND due_at<=?""", (at,))
        conn.execute("""UPDATE onboarding_welcome_mail SET state='uncertain', reason='claim_expired', claim_until=NULL
            WHERE state='sending' AND claim_until<=?""", (at,))
    if settings.mode != "live" or not settings.welcome_ready:
        return
    for _ in range(WELCOME_PER_POLL):
        claim = _claim_welcome(settings, time.time() if now is None else now)
        if claim is None:
            break
        hire_id, attempts, message = claim
        try:
            result = send(settings, message)
        except Exception as exc:
            logger.warning("Onboarding welcome call stopped (%s)", type(exc).__name__)
            result = Outcome("uncertain", "unexpected_provider_error")
        state, due_at = _next_delivery(result, attempts, time.time() if now is None else now)
        with store.connect() as conn:
            changed = conn.execute("""UPDATE onboarding_welcome_mail SET state=?, reason=?, due_at=?, claim_until=NULL
                WHERE hire_id=? AND state='sending' AND attempts=?""", (state, result.reason, due_at, hire_id, attempts))
            if changed.rowcount:
                store.audit(conn, "onboarding-worker", "onboarding.welcome_delivery", hire_id,
                            {"state": state, "attempts": attempts, "reason": result.reason})
        if result.reason == "throttled":
            break


def run_once(settings: Settings, *, now: float | None = None, send=deliver, send_welcome=deliver_welcome) -> None:
    at = time.time() if now is None else now
    _batch_due(at)
    with store.connect() as conn:
        conn.execute("""UPDATE onboarding_deliveries SET state='uncertain', reason='claim_expired', claim_until=NULL
            WHERE state='sending' AND claim_until<=?""", (at,))
    _process_welcome(settings, now, send_welcome)
    if settings.mode != "live":
        return
    for channel in CHANNELS:
        if not settings.configured(channel):
            continue
        claimed = _claim(channel, time.time() if now is None else now)
        if claimed:
            batch_id, attempts, digest = claimed
            try:
                result = send(settings, channel, digest)
            except Exception as exc:
                logger.warning("Onboarding provider call stopped (%s)", type(exc).__name__)
                result = Outcome("uncertain", "unexpected_provider_error")
            _finish(channel, batch_id, attempts, result, time.time() if now is None else now)


def start_worker(settings: Settings) -> tuple[Event, Thread]:
    stop = Event()

    def run() -> None:
        while not stop.is_set():
            try:
                run_once(settings)
            except Exception as exc:
                logger.warning("Onboarding worker could not advance (%s)", type(exc).__name__)
            stop.wait(POLL_SECONDS)

    thread = Thread(target=run, name="klink-onboarding-delivery", daemon=True)
    thread.start()
    return stop, thread
