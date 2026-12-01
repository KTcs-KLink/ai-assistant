"""Deterministic attendance calculation using the company ledger and approved settings."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .hr_company_attendance_contracts import Ledger


DAY = timedelta(days=1)


def days(start, end):
    while start <= end:
        yield start
        start += DAY


def minutes(start, end):
    return int((end.astimezone(timezone.utc) - start.astimezone(timezone.utc)).total_seconds() // 60)


def local(day, clock, zone):
    return datetime.combine(day, clock, zone).astimezone(timezone.utc)


def overlap(start, end, left, right):
    return max(0, minutes(max(start, left), min(end, right)))


def intervals_after_breaks(first, last, breaks):
    if first is None or last is None or breaks is None:
        return None
    start = first.astimezone(timezone.utc)
    end = last.astimezone(timezone.utc)
    if not 0 < minutes(start, end) <= 1440:
        return None
    intervals, cursor = [], start
    for pause in sorted(breaks, key=lambda item: item.start):
        first, last = pause.start.astimezone(timezone.utc), pause.end.astimezone(timezone.utc)
        if not cursor <= first < last <= end:
            return None
        if first > cursor:
            intervals.append((cursor, first))
        cursor = last
    if cursor < end:
        intervals.append((cursor, end))
    return intervals or None


def required_break(bands, gross):
    return max((pause for threshold, pause in bands if gross >= threshold), default=0)


@dataclass
class DayResult:
    regular: int = 0
    overtime: int = 0
    holiday: int = 0
    night: int = 0
    actual: int = 0
    gross: int = 0
    break_minutes: int = 0
    flags: list[str] = field(default_factory=list)
    start: datetime | None = None
    end: datetime | None = None
    unknown: bool = False
    work_type: str | None = None


def measures(ledger: Ledger):
    policy = ledger.policy
    zone = ZoneInfo(policy.timezone)
    last_day = min(ledger.as_of, policy.cycle_end)
    results = {day: DayResult() for day in days(policy.cycle_start, last_day)}
    schedules = {row.day: row for row in ledger.schedules}
    exceptions = defaultdict(list)
    records = defaultdict(list)
    for row in ledger.exceptions:
        if row.status == 'approved':
            exceptions[row.day].append(row)
    for record in ledger.records:
        if record.status != 'rejected':
            records[record.day].append(record)
    adjustment = {day: [row.adjusted_shift for row in items if row.adjusted_shift]
                  for day, items in exceptions.items()}
    for day, result in results.items():
        schedule = schedules.get(day)
        entries = records[day]
        if schedule is None:
            result.unknown = True
            result.flags.append('회사 근무표 확인')
        if len(entries) > 1:
            result.flags.append('근태 원장 중복 확인')
            result.unknown = True
        elif not entries and schedule and schedule.kind == 'work':
            if not any(row.covers_day for row in exceptions[day]):
                result.flags.append('출퇴근 기록 누락')
                result.unknown = True

    # The previous local day can contribute work after midnight at the start of this cycle.
    coverage_start = local(policy.cycle_start, time.min, zone)
    coverage_end = local(last_day + DAY, time.min, zone)
    latest_end = None
    daily_actual = defaultdict(int)
    for day, entries in sorted(records.items()):
        if not policy.cycle_start - DAY <= day <= last_day or len(entries) != 1:
            continue
        record = entries[0]
        result = results.get(day)
        if result is not None:
            result.start, result.end, result.work_type = record.start, record.end, record.work_type
        intervals = intervals_after_breaks(record.start, record.end, record.breaks)
        issues = []
        if record.status != 'approved':
            issues.append('근태 승인 확인')
        if record.start is None:
            issues.append('출근 누락')
        if record.end is None:
            issues.append('퇴근 누락')
        if record.breaks is None:
            issues.append('휴게시간 미확인')
        if record.start and record.start.astimezone(zone).date() != day:
            issues.append('근무일과 출근일 확인')
        if intervals is None and not issues:
            issues.append('출퇴근·휴게 구간 확인')
        if issues:
            if result is not None:
                result.flags.extend(issues)
                result.unknown = True
            continue
        assert record.start is not None and record.end is not None and intervals is not None
        first, last = record.start.astimezone(timezone.utc), record.end.astimezone(timezone.utc)
        if latest_end is not None and first < latest_end:
            if result is not None:
                result.flags.append('근무 구간 겹침 확인')
                result.unknown = True
            continue
        if result is not None:
            gross = minutes(first, last)
            pause = gross - sum(minutes(a, b) for a, b in intervals)
            result.gross, result.break_minutes = gross, pause
            minimum = required_break(policy.minimum_breaks, gross)
            if pause < minimum:
                result.flags.append('설정된 휴게시간 확인')
            if any(minutes(a, b) > policy.max_consecutive_minutes for a, b in intervals):
                result.flags.append('연속 근무시간 확인')
            if latest_end is not None and minutes(latest_end, first) < policy.rest_between_minutes:
                result.flags.append('근무 간 휴식 확인')
            approved_shifts = adjustment.get(day, [])
            if len(approved_shifts) > 1:
                result.flags.append('승인 근무 일정 중복 확인')
            elif len(approved_shifts) == 1 or day in schedules and schedules[day].shift:
                expected = approved_shifts[0] if approved_shifts else schedules[day].shift
                if first > expected.start:
                    result.flags.append('지각 가능')
                if last < expected.end:
                    result.flags.append('조퇴 가능')
        latest_end = last
        for start, end in intervals:
            start, end = max(start, coverage_start), min(end, coverage_end)
            while start < end:
                local_day = start.astimezone(zone).date()
                stop = min(end, local(local_day + DAY, time.min, zone))
                amount = minutes(start, stop)
                daily_actual[local_day] += amount
                target = results[local_day]
                target.actual += amount
                schedule = schedules.get(local_day)
                if schedule is None:
                    target.unknown = True
                elif schedule.kind == 'holiday':
                    target.holiday += amount
                elif schedule.kind == 'off':
                    target.overtime += amount
                    if '비근무일 원장 확인' not in target.flags:
                        target.flags.append('비근무일 원장 확인')
                else:
                    target.regular += amount
                for night_day in (local_day - DAY, local_day):
                    night_end = night_day + DAY if policy.night_end < policy.night_start else night_day
                    target.night += overlap(start, stop, local(night_day, policy.night_start, zone),
                                            local(night_end, policy.night_end, zone))
                start = stop

    remaining = policy.ordinary_cycle_minutes
    streak, late_days = 0, defaultdict(list)
    for day, result in results.items():
        tentative = result.regular
        allowance = tentative if policy.ordinary_daily_minutes is None else min(tentative, policy.ordinary_daily_minutes)
        result.regular = min(allowance, remaining)
        result.overtime += tentative - result.regular
        remaining -= result.regular
        streak = streak + 1 if daily_actual[day] else 0
        if streak > policy.max_consecutive_days:
            result.flags.append('연속 근무일 확인')
        if '지각 가능' in result.flags:
            late_days[day.weekday()].append(day)
    for repeated in late_days.values():
        if len(repeated) >= policy.repeat_late_count:
            for day in repeated:
                results[day].flags.append('같은 요일 반복 지각 가능')
    return results


def summarize(ledger: Ledger, results):
    policy = ledger.policy
    totals = {key: sum(getattr(day, key) for day in results.values())
              for key in ('actual', 'regular', 'overtime', 'night', 'holiday')}
    rung = sum(totals['actual'] >= value for value in policy.warning_minutes)
    remaining_days = sum(ledger.as_of < row.day <= policy.cycle_end and row.kind == 'work'
                         for row in ledger.schedules)
    return dict(totals, unknown_days=sum(row.unknown for row in results.values()), stage=rung,
                remaining_minutes=max(0, policy.limit_minutes - totals['actual']),
                remaining_workdays=remaining_days, limit_minutes=policy.limit_minutes)


def close_items(ledger: Ledger, results):
    blocked = {day for approval in ledger.approvals if approval.kind == 'correction'
               and approval.status in {'submitted', 'approved', 'applied'} and approval.employee_id == ledger.employee_id
               for day in days(approval.start, approval.end)}
    returned = {day for approval in ledger.approvals if approval.kind == 'correction'
                and approval.status == 'returned' and approval.employee_id == ledger.employee_id
                for day in days(approval.start, approval.end)}
    return [(day, ['정정 신청 보완 요청', *row.flags] if day in returned else row.flags)
            for day, row in results.items() if day not in blocked and (row.flags or day in returned)]
