"""Opt-in daily company attendance jobs. Provider writes are idempotent and in-app."""
import asyncio
from datetime import datetime, time, timedelta
import logging
import os

from fastapi import HTTPException
from pydantic import Field

from . import hr_company_attendance_provider as connector
from . import hr_company_attendance_service as service
from .hr_company_attendance_contracts import Aggregate, Contract, Key, Label, Ledger
from .hr_company_attendance_hours import measures, summarize


logger = logging.getLogger(__name__)
RECIPIENTS = {1: ('employee',), 2: ('employee', 'manager'), 3: ('manager', 'hr')}


class Target(Contract):
    ledger: Ledger
    employee: Key
    manager: Key | None = None
    hr: Key | None = None


class Targets(Contract):
    tenant_id: Key
    targets: list[Target] = Field(max_length=80)
    next_cursor: Key | None = None


class ReportTargets(Contract):
    tenant_id: Key
    start: str
    end: str
    groups: list[Aggregate] = Field(max_length=100)


class Delivery(Contract):
    tenant_id: Key
    idempotency_key: Key
    status: Label


def deliver(work, name, key, **arguments):
    identity = 'att-' + service.digest([work.actor.tenant_id, name, key])[:50]
    result = work.call(name, Delivery, idempotency_key=identity, **arguments)
    if result.idempotency_key != identity or result.status not in {'delivered', 'already_delivered'}:
        raise HTTPException(502, '근태 알림 전달 상태를 확인해 주세요.')


def due_work(config, token, day, report_weekday=None):
    actor = connector.identity(config, token)
    work = service.CompanyAttendance(config, actor, token)
    work.require('attendance.schedule', {'scheduler'})
    if not config.writes:
        service.deny()
    service.audit(actor, 'attendance_scheduler_identity', 'completed')
    cursor, seen, subjects = None, set(), set()
    for _ in range(20):
        batch = work.call('list_attendance_alert_targets', Targets, as_at=str(day), cursor=cursor)
        for row in batch.targets:
            ledger = row.ledger
            policy = ledger.policy
            if (ledger.tenant_id != actor.tenant_id or ledger.department_id not in actor.department_ids
                    or ledger.employee_id in subjects or ledger.as_of > day or not policy.cycle_start <= day <= policy.cycle_end):
                service.deny('예약 근태 점검의 담당 범위를 확인해 주세요.')
            subjects.add(ledger.employee_id)
            totals = summarize(ledger, measures(ledger))
            for stage in range(1, totals['stage'] + 1):
                for role in RECIPIENTS[stage]:
                    recipient = getattr(row, role)
                    if not recipient:
                        service.audit(actor, 'attendance_alert_recipient', 'missing', [ledger.employee_id, stage, role])
                        continue
                    deliver(work, 'send_alert', [ledger.employee_id, str(policy.cycle_start), stage, role, recipient],
                            employee_id=ledger.employee_id, recipient=recipient, recipient_role=role, level=stage,
                            accumulated_minutes=totals['actual'], remaining_minutes=totals['remaining_minutes'],
                            remaining_workdays=totals['remaining_workdays'], unknown_days=totals['unknown_days'],
                            policy_revision=policy.revision, cycle_start=str(policy.cycle_start), cycle_end=str(policy.cycle_end))
        cursor = batch.next_cursor
        if cursor is None:
            break
        if cursor in seen:
            raise HTTPException(502, '예약 근태 점검의 조회 순서를 확인해 주세요.')
        seen.add(cursor)
    else:
        raise HTTPException(502, '예약 근태 점검 범위를 나눠 주세요.')

    if report_weekday is None or day.weekday() != report_weekday:
        return
    end = day - timedelta(days=1)
    start = str(end - timedelta(days=6))
    entries = work.call('get_periodic_attendance_report_targets', ReportTargets, start=start, end=str(end))
    if ((entries.start, entries.end) != (start, str(end))
            or any(entry.department_id not in actor.department_ids for entry in entries.groups)):
        service.deny()
    for group in entries.groups:
        if group.subject_count >= service.MIN_GROUP:
            summary = group.model_dump(mode='json', exclude={'weekdays', 'month_end', 'subject_count'})
            deliver(work, 'publish_attendance_report', [start, str(end), group.department_id],
                    start=start, end=str(end), report=summary)


def options():
    if os.getenv('KLINK_ATTENDANCE_SCHEDULER_ENABLED') != '1':
        return None
    token = os.getenv('KLINK_ATTENDANCE_SCHEDULER_TOKEN', '')
    clock = os.getenv('KLINK_ATTENDANCE_SCHEDULER_KST_TIME', '')
    weekday = os.getenv('KLINK_ATTENDANCE_REPORT_WEEKDAY', '')
    try:
        config = connector.configuration()
        run_at = time.fromisoformat(clock)
        report_weekday = int(weekday) if weekday else None
        if not config or not config.writes or not token or run_at.tzinfo or report_weekday not in {None, *range(7)}:
            raise ValueError
    except (ValueError, HTTPException):
        logger.warning('회사 근태 예약 작업에 승인된 연결과 실행 시간이 필요합니다.')
        return None
    return config, token, run_at, report_weekday


async def run_loop(config, token, run_at, report_weekday):
    completed = None
    while True:
        current = datetime.now(service.KST)
        if current.date() != completed and current.time() >= run_at:
            try:
                await asyncio.to_thread(due_work, config, token, current.date(), report_weekday)
                completed = current.date()
            except Exception:
                logger.warning('회사 근태 예약 작업을 완료하지 못했습니다. 감사 기록을 확인해 주세요.')
        await asyncio.sleep(300)
