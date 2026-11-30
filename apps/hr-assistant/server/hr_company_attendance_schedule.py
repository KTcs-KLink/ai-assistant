"""Reviewable shift drafts using the company roster, demand and scheduling rules."""
from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from .hr_company_attendance_contracts import Contract, Key, Label, Minute, Span
from .hr_company_attendance_hours import DAY, intervals_after_breaks, minutes, required_break


class Demand(Contract):
    id: Key
    day: date
    label: Label
    interval: Span
    kind: Literal['work', 'holiday']
    breaks: list[Span] = Field(max_length=24)
    work_minutes: Minute
    people: int = Field(ge=1, le=60)

    @model_validator(mode='after')
    def check_work_minutes(self):
        intervals = intervals_after_breaks(self.interval.start, self.interval.end, self.breaks)
        if not intervals or self.work_minutes != sum(minutes(start, end) for start, end in intervals):
            raise ValueError('invalid shift minutes')
        return self


class Commitment(Contract):
    day: date
    interval: Span
    work_minutes: Minute


class Member(Contract):
    employee_id: Key
    label: Label
    unavailable: list[Span] = Field(max_length=120)
    commitments: list[Commitment] = Field(max_length=120)
    preferred: list[Key] = Field(max_length=120)


class PlanningBundle(Contract):
    tenant_id: Key
    team_id: Key
    start: date
    end: date
    revision: Key
    policy_ref: Label
    cycle_start: date
    cycle_end: date
    max_work_minutes: int = Field(ge=1, le=527040)
    rest_between_minutes: Minute
    max_consecutive_minutes: int = Field(ge=1, le=1440)
    minimum_breaks: list[tuple[Minute, Minute]] = Field(max_length=12)
    holiday_staffing_allowed: bool
    max_consecutive_days: int = Field(ge=1, le=31)
    demands: list[Demand] = Field(max_length=150)
    roster: list[Member] = Field(max_length=80)

    @model_validator(mode='after')
    def validate_inputs(self):
        if not self.cycle_start <= self.start <= self.end <= self.cycle_end:
            raise ValueError('schedule crosses a settlement window')
        if len({row.id for row in self.demands}) != len(self.demands):
            raise ValueError('duplicate demand')
        if not all(self.start <= row.day <= self.end for row in self.demands):
            raise ValueError('shift outside selected period')
        if len({row.employee_id for row in self.roster}) != len(self.roster):
            raise ValueError('duplicate roster member')
        return self


def conflicts(bundle, member, demand, commitments):
    for item in member.unavailable:
        if demand.interval.start < item.end and demand.interval.end > item.start:
            return '휴무·일정 충돌'
    for item in commitments:
        rest = (minutes(item.interval.end, demand.interval.start) if item.interval.end <= demand.interval.start
                else minutes(demand.interval.end, item.interval.start))
        if rest < bundle.rest_between_minutes or (demand.interval.start < item.interval.end
                                                 and demand.interval.end > item.interval.start):
            return '근무 겹침·근무 간 휴식 확인'
    cycle_minutes = sum(item.work_minutes for item in commitments if bundle.cycle_start <= item.day <= bundle.cycle_end)
    if cycle_minutes + demand.work_minutes > bundle.max_work_minutes:
        return '정산 기간 한도 확인'
    occupied = {item.day for item in commitments} | {demand.day}
    start = end = demand.day
    while start - DAY in occupied:
        start -= DAY
    while end + DAY in occupied:
        end += DAY
    if (end - start).days + 1 > bundle.max_consecutive_days:
        return '연속 근무일 확인'
    return None


def draft_schedule(bundle: PlanningBundle, selected: dict[str, list[str]] | None = None):
    """Fill available slots in order of eligibility. Keep gaps for a human reviewer."""
    commitments = {row.employee_id: list(row.commitments) for row in bundle.roster}
    by_employee = {row.employee_id: row for row in bundle.roster}
    valid_demands = {row.id for row in bundle.demands}
    if selected is not None and not selected.keys() <= valid_demands:
        raise ValueError('unknown schedule slot')
    chosen, issues = {}, []
    for shift in sorted(bundle.demands, key=lambda row: (row.interval.start, row.id)):
        gross = minutes(shift.interval.start, shift.interval.end)
        intervals = intervals_after_breaks(shift.interval.start, shift.interval.end, shift.breaks)
        if ((shift.kind == 'holiday' and not bundle.holiday_staffing_allowed)
                or gross - shift.work_minutes < required_break(bundle.minimum_breaks, gross)
                or any(minutes(start, end) > bundle.max_consecutive_minutes for start, end in intervals)):
            issues.append(f'{shift.day} {shift.label} · 회사 휴일·휴게·연속 근무시간 기준 확인')
            chosen[shift.id] = []
            continue
        rows = []
        if selected is None:
            candidates = sorted(bundle.roster, key=lambda item: (
                shift.id not in item.preferred, sum(row.work_minutes for row in commitments[item.employee_id]), item.employee_id))
            identities = [member.employee_id for member in candidates]
        else:
            identities = selected.get(shift.id, [])
        if len(set(identities)) != len(identities) or selected is not None and len(identities) > shift.people:
            raise ValueError('duplicate or excess assignments')
        for employee_id in identities:
            if len(rows) == shift.people:
                break
            member = by_employee.get(employee_id)
            if not member:
                raise ValueError('assignment outside team roster')
            violation = conflicts(bundle, member, shift, commitments[employee_id])
            if violation:
                if selected is not None:
                    issues.append(f'{shift.day} {shift.label} · {member.label} · {violation}')
                continue
            rows.append(employee_id)
            commitments[employee_id].append(Commitment(day=shift.day, interval=shift.interval,
                                                        work_minutes=shift.work_minutes))
        if len(rows) < shift.people:
            issues.append(f'{shift.day} {shift.label} · 필요 {shift.people}명 중 {shift.people - len(rows)}명 배정 필요')
        chosen[shift.id] = rows
    return chosen, issues
