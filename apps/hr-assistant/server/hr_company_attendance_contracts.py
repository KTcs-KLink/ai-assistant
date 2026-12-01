"""Company attendance connector contracts. Company values have no demo defaults."""
from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


Key = Annotated[str, Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$')]
Label = Annotated[str, Field(min_length=1, max_length=120)]
Note = Annotated[str, Field(min_length=1, max_length=600)]
Minute = Annotated[int, Field(ge=0, le=1440)]
Role = Literal['employee', 'manager', 'hr', 'executive', 'scheduler']
ApplicationKind = Literal['correction', 'remote', 'flex', 'trip']


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True, str_strip_whitespace=True)


class Actor(Contract):
    tenant_id: Key
    subject: Key
    employee_id: Key | None = None
    role: Role
    team_ids: list[Key] = Field(default_factory=list, max_length=100)
    department_ids: list[Key] = Field(default_factory=list, max_length=100)
    grants: set[Literal['attendance.read', 'attendance.submit', 'attendance.review',
                        'attendance.plan', 'attendance.schedule']] = Field(default_factory=set)

    @model_validator(mode='after')
    def scoped(self):
        if self.role in {'employee', 'manager', 'hr'} and not self.employee_id:
            raise ValueError('employee binding required')
        if self.role == 'manager' and not self.team_ids:
            raise ValueError('team scope required')
        if self.role in {'hr', 'executive'} and not self.department_ids:
            raise ValueError('department scope required')
        return self


class Span(Contract):
    start: datetime
    end: datetime

    @field_validator('start', 'end')
    @classmethod
    def minute_stamp(cls, value):
        if value.utcoffset() is None or value.second or value.microsecond:
            raise ValueError('timezone and whole minutes required')
        return value

    @model_validator(mode='after')
    def ordered(self):
        if self.end <= self.start or self.end - self.start > timedelta(days=1):
            raise ValueError('invalid attendance interval')
        return self


class Policy(Contract):
    policy_id: Key
    revision: Key
    approved_ref: Key
    title: Label
    article: Label
    source_url: Annotated[str, Field(pattern=r'^https://[^\s]+$', max_length=500)] | None = None
    effective_from: date
    effective_to: date | None = None
    timezone: Label
    regime: Literal['standard', 'flexible', 'averaging']
    cycle_start: date
    cycle_end: date
    ordinary_daily_minutes: Minute | None
    ordinary_cycle_minutes: int = Field(ge=1, le=527040)
    limit_minutes: int = Field(ge=1, le=527040)
    warning_minutes: tuple[int, int, int]
    night_start: time
    night_end: time
    minimum_breaks: list[tuple[Minute, Minute]] = Field(max_length=12)
    max_consecutive_minutes: Minute
    max_consecutive_days: int = Field(ge=1, le=31)
    rest_between_minutes: Minute
    repeat_late_count: int = Field(ge=2, le=31)

    @model_validator(mode='after')
    def configured(self):
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError('unknown company time zone') from None
        days = (self.cycle_end - self.cycle_start).days + 1
        a, b, c = self.warning_minutes
        if (not 1 <= days <= 366 or self.regime == 'standard' and days != 7
                or self.effective_from > self.cycle_start
                or self.effective_to and self.effective_to < self.cycle_end
                or not 0 < a < b < c <= self.limit_minutes <= days * 1440
                or self.ordinary_cycle_minutes > self.limit_minutes
                or self.night_start == self.night_end or self.max_consecutive_minutes == 0):
            raise ValueError('company rules are inconsistent')
        for value in (self.night_start, self.night_end):
            if value.tzinfo or value.second or value.microsecond:
                raise ValueError('night boundary must be a local whole-minute time')
        if len({threshold for threshold, _ in self.minimum_breaks}) != len(self.minimum_breaks):
            raise ValueError('duplicate break thresholds')
        return self


class ScheduleDay(Contract):
    day: date
    kind: Literal['work', 'holiday', 'off']
    shift: Span | None = None


class Punch(Contract):
    id: Key
    revision: Key
    day: date
    start: datetime | None
    end: datetime | None
    breaks: list[Span] | None = Field(max_length=24)
    status: Literal['approved', 'pending', 'rejected']
    work_type: Literal['office', 'remote', 'flex', 'trip']

    @field_validator('start', 'end')
    @classmethod
    def whole_minutes(cls, value):
        return Span.minute_stamp(value) if value is not None else None


class ExceptionDay(Contract):
    day: date
    kind: Literal['half_day', 'leave', 'trip', 'shift_change', 'remote', 'flex']
    status: Literal['approved', 'pending', 'returned']
    covers_day: bool = False
    adjusted_shift: Span | None = None


class Approval(Contract):
    id: Key
    revision: Key
    employee_id: Key
    kind: ApplicationKind
    start: date
    end: date
    status: Literal['submitted', 'approved', 'rejected', 'returned', 'applied']
    reason: Note | None = None
    reflected_work_type: Literal['remote', 'flex', 'trip'] | None = None

    @model_validator(mode='after')
    def valid_period(self):
        if not 0 <= (self.end - self.start).days <= 30:
            raise ValueError('invalid approval period')
        return self


class Ledger(Contract):
    tenant_id: Key
    employee_id: Key
    subject_label: Label
    team_id: Key
    department_id: Key
    as_of: date
    policy: Policy
    schedules: list[ScheduleDay] = Field(max_length=370)
    records: list[Punch] = Field(max_length=400)
    exceptions: list[ExceptionDay] = Field(default_factory=list, max_length=400)
    approvals: list[Approval] = Field(default_factory=list, max_length=400)

    @model_validator(mode='after')
    def verify_keys(self):
        if len({row.day for row in self.schedules}) != len(self.schedules):
            raise ValueError('duplicate company schedule day')
        if len({row.id for row in self.records}) != len(self.records):
            raise ValueError('duplicate company record')
        return self


class WeekdayAggregate(Contract):
    weekday: int = Field(ge=0, le=6)
    subject_count: int = Field(ge=0)
    late_count: int = Field(ge=0)
    overtime_minutes: int = Field(ge=0)


class MonthEndAggregate(Contract):
    start: date
    subject_count: int = Field(ge=0)
    overtime_minutes: int = Field(ge=0)


class LedgerSet(Contract):
    tenant_id: Key
    ledgers: list[Ledger] = Field(max_length=80)


class Aggregate(Contract):
    department_id: Key
    label: Label
    subject_count: int = Field(ge=0)
    regular_minutes: int = Field(ge=0)
    overtime_minutes: int = Field(ge=0)
    night_minutes: int = Field(ge=0)
    holiday_minutes: int = Field(ge=0)
    late_count: int = Field(ge=0)
    unknown_days: int = Field(ge=0)
    weekdays: list[WeekdayAggregate] = Field(default_factory=list, max_length=7)
    month_end: MonthEndAggregate | None = None


class AggregateReport(Contract):
    tenant_id: Key
    month: Annotated[str, Field(pattern=r'^20\d\d-(0[1-9]|1[0-2])$')]
    as_of: date
    groups: list[Aggregate] = Field(max_length=100)
    basis: Label


class Application(Contract):
    kind: ApplicationKind
    start: date
    end: date
    reason: Note
    check_in: time | None = None
    check_out: time | None = None
    check_out_day: date | None = None
    evidence_status: Literal['available', 'none'] | None = None
    evidence_ref: Key | None = None
    location: Label | None = None
    work_start: time | None = None
    work_end: time | None = None
    destination: Label | None = None
    cost_krw: int | None = Field(default=None, ge=0, le=1_000_000_000)

    @model_validator(mode='after')
    def required_fields(self):
        if not 0 <= (self.end - self.start).days <= 30:
            raise ValueError('check application dates')
        for value in (self.check_in, self.check_out, self.work_start, self.work_end):
            if value is not None and (value.tzinfo or value.second or value.microsecond):
                raise ValueError('application times must be local whole-minute values')
        group = {
            'correction': {'check_in', 'check_out', 'check_out_day', 'evidence_status', 'evidence_ref'},
            'remote': {'location'}, 'flex': {'work_start', 'work_end'}, 'trip': {'destination', 'cost_krw'},
        }
        if any(getattr(self, field) is not None for kind, fields in group.items()
               if kind != self.kind for field in fields):
            raise ValueError('application field does not match its type')
        if self.kind == 'correction':
            if self.start != self.end or not (self.check_in or self.check_out) or not self.evidence_status:
                raise ValueError('date, corrected time and evidence status required')
            if bool(self.evidence_ref) != (self.evidence_status == 'available'):
                raise ValueError('evidence reference must match evidence status')
            if self.check_out_day and (not self.check_out or self.check_out_day not in
                                       {self.start, self.start + timedelta(days=1)}):
                raise ValueError('check-out date does not match correction')
        if self.kind == 'remote' and not self.location:
            raise ValueError('work location required')
        if self.kind == 'flex' and not (self.work_start and self.work_end and self.work_start < self.work_end):
            raise ValueError('work schedule required')
        if self.kind == 'trip' and (not self.destination or self.cost_krw is None):
            raise ValueError('destination and expense required')
        return self


class Calendar(Contract):
    tenant_id: Key
    team_id: Key
    start: date
    end: date
    revision: Key
    conflicts: list[tuple[date, Label]] = Field(max_length=100)


class Submission(Contract):
    tenant_id: Key
    employee_id: Key
    idempotency_key: Key
    approval_id: Key
    status: Literal['submitted', 'saved_draft', 'approved', 'returned', 'rejected']
