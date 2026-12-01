"""Typed manual table input for the existing chat calculation engines."""
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .leave_calculator import Strict


class Common(Strict):
    as_of: date
    monthly_ordinary_wage: Decimal | None = Field(default=None,gt=0,le=100_000_000,max_digits=11,decimal_places=2)
    ordinary_wage_confirmed: bool = False


class WorkDay(Strict):
    worked_on: date | None = None
    day_type: Literal['workday','holiday'] | None = None
    actual_minutes: int | None = Field(default=None,strict=True,gt=0,le=1440)
    overtime_minutes: int | None = Field(default=None,strict=True,ge=0,le=1440)
    night_minutes: int | None = Field(default=None,strict=True,ge=0,le=480)


class WorkForm(Common):
    kind: Literal['work'] = 'work'
    hourly_ordinary_wage: Decimal | None = Field(default=None,gt=0,le=100_000_000,max_digits=11,decimal_places=2)
    wage_reference_month: str = Field(pattern=r'^(19[6-9]\d|20\d\d|2100)-(0[1-9]|1[0-2])$')
    week_start_weekday: int | None = Field(default=None,strict=True,ge=0,le=6)
    days: list[WorkDay] = Field(min_length=1,max_length=62)

    @model_validator(mode='after')
    def distinct_dates(self):
        if self.monthly_ordinary_wage is not None and self.hourly_ordinary_wage is not None:
            raise ValueError('월 통상임금과 통상시급 중 사용할 금액 하나를 입력해 주세요.')
        dates=[day.worked_on for day in self.days if day.worked_on]
        if len(dates)!=len(set(dates)):
            raise ValueError('같은 근무일은 한 행에 합쳐 입력해 주세요.')
        if len(self.days)>1 and len(dates)!=len(self.days):
            raise ValueError('여러 행을 입력할 때에는 각 근무일을 입력해 주세요.')
        return self


class LeaveForm(Common):
    kind: Literal['leave'] = 'leave'
    mode: Literal['manual','tenure'] = 'manual'
    granted_days: Decimal | None = Field(default=None,ge=0,le=60,max_digits=6,decimal_places=4)
    used_hours: Decimal | None = Field(default=None,ge=0,le=480,max_digits=6,decimal_places=2)
    hire_date: date | None = None
    attendance: Literal['at_least_80','below_80','unknown'] = 'unknown'
    full_attendance_months: int | None = Field(default=None,strict=True,ge=0,le=12)
    wants_cash: bool = False


FormValues=Annotated[WorkForm | LeaveForm,Field(discriminator='kind')]


def seed(slots,values):
    """Start from the table; subsequent chat messages may correct its values."""
    if values is None:return
    slots.update(as_of=values.as_of,wage_confirmed=values.ordinary_wage_confirmed)
    if values.monthly_ordinary_wage is not None:slots['wage']=values.monthly_ordinary_wage
    if isinstance(values,WorkForm):
        if values.hourly_ordinary_wage is not None:
            slots.update(wage=values.hourly_ordinary_wage,wage_is_hourly=True)
        slots.update(wage_month=values.wage_reference_month,ask_overtime=True,ask_night=True)
        if values.week_start_weekday is not None:slots['week_start']=values.week_start_weekday
        for day in values.days:
            provided=day.model_dump(exclude={'worked_on'},exclude_none=True)
            if day.worked_on:slots['days'][day.worked_on]=provided
            else:slots['pending_day']=provided
    else:
        slots.update(wants_cash=values.wants_cash,used_hours=values.used_hours)
        if values.mode=='manual':
            if values.granted_days is not None:slots['grant']=values.granted_days
        else:
            slots['grant_unknown']=True
            if values.hire_date:slots['hire_date']=values.hire_date
            slots['attendance']=values.attendance
            if values.full_attendance_months is not None:slots['full_months']=values.full_attendance_months


def snapshot(slots,kind,today):
    """Expose supplied values only. Missing values remain null, including zero hours."""
    def number(value):return str(value) if value is not None else None
    def day(value):return value.isoformat() if value else None
    as_of=slots.get('as_of',today)
    hourly=kind=='work' and slots.get('wage_is_hourly',False)
    common=dict(kind=kind,as_of=day(as_of),monthly_ordinary_wage=None if hourly else number(slots.get('wage')),
                ordinary_wage_confirmed=slots['wage_confirmed'])
    if kind=='work':
        rows=[dict(worked_on=day(worked_on),**values) for worked_on,values in sorted(slots['days'].items())]
        if not rows:rows=[dict(worked_on=None,**slots.get('pending_day',{}))]
        fields=['worked_on','day_type','actual_minutes','overtime_minutes','night_minutes']
        return dict(**common,hourly_ordinary_wage=number(slots.get('wage')) if hourly else None,
            wage_reference_month=slots.get('wage_month',as_of.strftime('%Y-%m')),
            week_start_weekday=slots.get('week_start'),days=[{key:row.get(key) for key in fields} for row in rows])
    return dict(**common,mode='tenure' if (slots.get('hire_date') or slots.get('grant_unknown')) and 'grant' not in slots else 'manual',
        granted_days=number(slots.get('grant')),used_hours=number(slots.get('used_hours')),
        hire_date=day(slots.get('hire_date')),attendance=slots['attendance'],
        full_attendance_months=slots.get('full_months'),wants_cash=slots['wants_cash'])
