"""Stateless, deterministic calculator for frozen KEPCO reference rules.

No employee lookup, persistence, LLM call or KTCS applicability decision occurs here.
Amounts are exact rational arithmetic; only the final aggregate is rounded.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
try:
    from . import calculation_rules
except ImportError:
    import calculation_rules

VERSION = "kepco-leave-reference-20261109-v1"
SOURCE_META = {
    "K-137-A01": ("취업규칙", "제29조 제2·3·4·6·8·9·10항", "9900d4bc8b30116835377992e6dc41eb45aa6e4bf677c6fad0fa20dd3c99921b"),
    "K-135-A01": ("취업관리시행세칙", "제8조 · 원본 PDF 3쪽", "a9f9d6642dd701b2bcdb60f4f4866dc3b8d6f4b498f65de22e60757d9edc5389"),
    "K-146-A01": ("연봉 및 복리후생관리규정", "제19조·제23조·별표4 · 원본 PDF 3·8쪽", "0d7276dc5fae13ceec4eb02e3e50c1f462f7c9f4d3217ee5716f07b9d95c2fb7"),
    "K-160-A01": ("연봉 및 복리후생관리규정 시행세칙", "제2조 · 원본 PDF 1쪽", "52f130dc138c84e712373697e4bafff86a437bf80e30528be1be0ff003c4ad89"),
}
QUOTES = {
    "K-137-A01": "1년간 80퍼센트 이상 출근한 직원에게는 15일의 연차유급휴가를 준다. 3년 이상 근속하면 최초 1년을 초과하는 근속년수 매2년에 1일을 가산하며 총 25일이 한도이다. 1년 미만 또는 연간 80퍼센트 미만 출근자는 1개월 개근 시 1일이 원칙이며, 제외기간·출근 간주기간·비례산정 예외를 별도로 확인해야 한다. 적법한 사용촉진 후 미사용 소멸한 연차는 보상 의무가 없다는 조건이 있다.",
    "K-135-A01": "15일 + (근속년수(만)-1)일 ÷ 2 ≤ 25일(소숫점 이하 절사)",
    "K-146-A01": "별표4: 휴가보상금의 1일보상액 = 통상임금 × 1/209 × 8H. 제19조의 통상임금 포함 항목과 별도로 정하는 제외대상을 확인해야 한다.",
    "K-160-A01": "제2조: 임금의 일할액은 월력(月曆)에 따라 계산하고 모든 급여의 10원미만 단수는 반올림한다.",
}


def policy():
    try:return calculation_rules.load()
    except calculation_rules.RulesUnavailable as exc:raise ReviewNeeded(str(exc)) from None


def rules(verified=None):
    try:verified=verified or calculation_rules.load()
    except calculation_rules.RulesUnavailable:return calculation_rules.unavailable_catalog()
    p=verified['parameters']
    return dict(**calculation_rules.catalog('leave',verified),input_storage="NONE",
        notice="한국전력 공개 규정의 특정 수집본을 사용한 참고 계산입니다. KTCS 지급 기준이나 실제 지급 확정액이 아닙니다.",
        supported_scope="입사일 기준 · 통상 근로 1일 8시간/주 40시간 · 현재 부여분 또는 직접 입력한 한 부여기간",
        formulae=dict(annual=f"min({p['leave_cap_days']}, {p['leave_base_days']} + floor((만 근속년수 - {p['initial_years']}) / {p['bonus_interval_years']}) × {p['bonus_days']})",
            allowance=f"월 통상임금 ÷ {p['hourly_divisor']} × 잔여시간 (1일 = {p['standard_day_hours']}시간)",
            rounding=f"시간급을 먼저 반올림하지 않고 최종 합계만 {p['rounding_unit']}원 단위 반올림"))


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Use(Strict):
    used_on: date
    hours: Decimal = Field(gt=0, le=8, max_digits=3, decimal_places=1)

    @model_validator(mode="after")
    def half_hours(self):
        if self.hours % Decimal("0.5"):
            raise ValueError("사용시간은 30분(0.5시간) 단위로 입력해 주세요.")
        return self


class LeaveInput(Strict):
    mode: Literal["tenure", "manual"] = "tenure"
    as_of: date
    hire_date: date | None = None
    standard_work: bool = False
    active_on_reference_date: bool = False
    attendance: Literal["at_least_80", "below_80", "unknown"] = "unknown"
    full_attendance_months: int | None = Field(default=None, strict=True, ge=0, le=12)
    special_periods: bool = False
    granted_days: Decimal | None = Field(default=None, ge=0, le=60, max_digits=6, decimal_places=4)
    period_start: date | None = None
    period_end: date | None = None
    used_leave: list[Use] = Field(default_factory=list, max_length=120)
    monthly_ordinary_wage: Decimal | None = Field(default=None, gt=0, le=100_000_000, max_digits=11, decimal_places=2)
    wage_reference_month: str | None = Field(default=None, pattern=r"^(19[6-9]\d|20\d\d|2100)-(0[1-9]|1[0-2])$")
    ordinary_wage_confirmed: bool = False
    compensation: Literal["unknown", "eligible_assumption", "promotion_expired_assumption"] = "unknown"

    @model_validator(mode="after")
    def consistent(self):
        for value in (self.as_of, self.hire_date, self.period_start, self.period_end):
            if value and not date(1960, 1, 1) <= value <= date(2100, 12, 31):
                raise ValueError("날짜는 1960~2100년 범위로 입력해 주세요.")
        if self.mode == "tenure":
            if self.hire_date is None or self.hire_date > self.as_of:
                raise ValueError("기준일 이전의 입사일이 필요합니다.")
            if any(x is not None for x in (self.granted_days, self.period_start, self.period_end)):
                raise ValueError("근속 계산과 직접 부여일수 입력을 동시에 사용할 수 없습니다.")
        else:
            if self.granted_days is None or not self.period_start or not self.period_end:
                raise ValueError("직접 입력할 부여일수와 사용기간을 확인해 주세요.")
            if self.period_start > self.period_end or self.period_start > self.as_of:
                raise ValueError("부여기간과 기준일의 순서를 확인해 주세요.")
            if (self.granted_days * 8) % Decimal("0.5"):
                raise ValueError("부여일수는 30분 단위로 환산 가능한 값이어야 합니다.")
        if (self.monthly_ordinary_wage is None) != (self.wage_reference_month is None):
            raise ValueError("월 통상임금과 그 금액의 산정 기준월을 함께 입력해 주세요.")
        if self.wage_reference_month and self.wage_reference_month > self.as_of.strftime("%Y-%m"):
            raise ValueError("급여 기준월은 계산 기준월 이후일 수 없습니다.")
        return self


class ReviewNeeded(ValueError):
    pass


def number(value):
    return format(Decimal(value).normalize(), "f")


def rounded_won(amount: Fraction, unit=None):
    # nonnegative amounts only. Exact nearest ten, ties upwards.
    unit=policy()['parameters']['rounding_unit'] if unit is None else unit
    return int(amount / unit + Fraction(1, 2)) * unit


def balance_values(granted_days: Decimal, used_hours: Decimal, monthly_wage: Decimal | None = None, verified=None):
    """Shared arithmetic for dated inputs and explicitly supplied chat totals."""
    verified=verified or policy();p=verified['parameters'];day=p['standard_day_hours'];divisor=p['hourly_divisor']
    remaining = granted_days * day - used_hours
    if remaining < 0:
        raise ValueError("사용시간이 부여시간보다 많습니다. 이월·선사용과 입력값을 확인해 주세요.")
    cash = rounded_won(Fraction(monthly_wage) * Fraction(remaining) / divisor,p['rounding_unit']) if monthly_wage is not None else None
    formula = (f"{number(monthly_wage)}원 ÷ {divisor} × {number(remaining)}시간 → 최종 {p['rounding_unit']}원 단위 반올림 = {cash}원"
               if monthly_wage is not None else None)
    return dict(granted_days=number(granted_days),used_hours=number(used_hours),remaining_hours=number(remaining),
        remaining_days=number(remaining/day),balance_formula=f"{number(granted_days)}일 × {day}시간 − {number(used_hours)}시간 = {number(remaining)}시간",
        conversion_amount_krw=cash,allowance_formula=formula)


class BalanceInput(Strict):
    granted_days: Decimal = Field(ge=0,le=60,max_digits=6,decimal_places=4)
    used_hours: Decimal = Field(ge=0,le=480,max_digits=5,decimal_places=1)
    monthly_ordinary_wage: Decimal | None = Field(default=None,gt=0,le=100_000_000,max_digits=11,decimal_places=2)
    standard_work: bool = False
    ordinary_wage_confirmed: bool = False


def calculate_balance(data: BalanceInput):
    verified=policy();p=verified['parameters'];step=Decimal(p['leave_unit_minutes'])/60
    if not data.standard_work:raise ReviewNeeded("1일 8시간 기준인지 확인해 주세요.")
    if (data.granted_days*p['standard_day_hours'])%step or data.used_hours%step:
        raise ValueError("부여·사용시간은 30분 단위로 입력해 주세요.")
    if data.monthly_ordinary_wage is not None and not data.ordinary_wage_confirmed:
        raise ReviewNeeded("월 통상임금인지 확인해 주세요.")
    return dict(status='REFERENCE_ESTIMATE',rules=rules(verified),**balance_values(data.granted_days,data.used_hours,data.monthly_ordinary_wage,verified),
        compensation_estimate_krw=None,payment_confirmed=False,usage_detail_scope='USER_SUPPLIED_TOTAL_NO_DATE_VALIDATION',
        warnings=['입력한 한 부여분의 부여·사용 합계로 계산했습니다. 부여기간·사용일과 실제 직원 잔액을 조회·검증하지 않았습니다.'])


def calculate(data: LeaveInput):
    verified=policy();p=verified['parameters'];day=p['standard_day_hours']
    if not data.standard_work:
        raise ReviewNeeded("이 산식은 1일 8시간·주 40시간 통상 근로 기준입니다. 단시간·교대 등 다른 근로조건은 별도 산식 확인이 필요해요.")
    warnings = ["입력한 급여·근태의 진위와 KTCS 적용 여부는 검증하지 않습니다.",
                "전년도 이월·첫해 월별 연차·선사용을 이번 부여분에 자동 합산하지 않습니다."]
    if data.mode == "manual":
        grant = data.granted_days
        start, end = data.period_start, data.period_end
        grant_formula = "사용자가 입력한 부여일수 (발생 요건은 재판정하지 않음)"
        completed_years = None
    else:
        hired = data.hire_date
        if data.special_periods:
            raise ReviewNeeded("휴직·비례산정·출근 간주기간이 있으면 발생일수를 자동 확정하지 않아요. 확인된 부여일수 직접 입력을 사용해 주세요.")
        if not data.active_on_reference_date:
            raise ReviewNeeded("퇴직·계약종료일의 발생 여부는 별도 확인이 필요해요. 확인된 부여일수 직접 입력을 사용해 주세요.")
        if hired.month == 2 and hired.day == 29:
            raise ReviewNeeded("2월 29일 입사자의 연차 기준일은 별도 확인 후 부여일수를 직접 입력해 주세요.")
        completed_years = data.as_of.year - hired.year - ((data.as_of.month, data.as_of.day) < (hired.month, hired.day))
        if completed_years == 0:
            if hired.day >= 29:
                raise ReviewNeeded("월말 입사자의 첫해 월별 발생일은 별도 확인 후 부여일수를 직접 입력해 주세요.")
            completed_months = (data.as_of.year - hired.year) * 12 + data.as_of.month - hired.month - (data.as_of.day < hired.day)
            if data.full_attendance_months is None or data.full_attendance_months > min(11, completed_months):
                raise ValueError("개근 개월수는 기준일까지 완료된 근무 개월수 이내(최대 11)로 입력해 주세요.")
            grant = Decimal(data.full_attendance_months*p['monthly_leave_days'])
            start, end = hired, hired.replace(year=hired.year + 1) - timedelta(days=1)
            grant_formula = f"첫해 완료한 개근 개월수 {data.full_attendance_months} × {p['monthly_leave_days']}일"
        else:
            start = hired.replace(year=hired.year + completed_years)
            end = start.replace(year=start.year + 1) - timedelta(days=1)
            if data.attendance == "unknown":
                raise ReviewNeeded("직전 산정기간의 출근 조건을 확인하거나 부여일수를 직접 입력해 주세요.")
            if data.attendance == "below_80":
                if data.full_attendance_months is None:
                    raise ValueError("직전 1년간의 개근 개월수를 입력해 주세요.")
                grant = Decimal(data.full_attendance_months*p['monthly_leave_days'])
                grant_formula = f"직전 1년 개근 개월수 {data.full_attendance_months} × {p['monthly_leave_days']}일 (근속 가산 제외)"
            else:
                bonus=max(0,(completed_years-p['initial_years'])//p['bonus_interval_years'])*p['bonus_days'] if completed_years>=p['bonus_start_years'] else 0
                grant = Decimal(min(p['leave_cap_days'],p['leave_base_days']+bonus))
                grant_formula = f"min({p['leave_cap_days']}, {p['leave_base_days']} + floor(({completed_years} - {p['initial_years']}) ÷ {p['bonus_interval_years']}) × {p['bonus_days']}) = {grant}일"
    assert grant is not None and start is not None and end is not None
    used = Decimal(0)
    daily = {}
    for entry in data.used_leave:
        if not start <= entry.used_on <= min(end, data.as_of):
            raise ValueError("사용 내역은 해당 부여기간 안이며 기준일까지 실제 사용한 날짜여야 합니다.")
        daily[entry.used_on] = daily.get(entry.used_on, Decimal(0)) + entry.hours
        if daily[entry.used_on] > day:
            raise ValueError("같은 날짜의 사용시간 합계가 8시간을 초과합니다.")
        used += entry.hours
    balance = balance_values(grant,used,data.monthly_ordinary_wage,verified)
    remaining = Decimal(balance['remaining_hours'])
    cash = None
    assumed_payment = None
    money_formula = None
    if data.monthly_ordinary_wage is not None:
        if not data.ordinary_wage_confirmed:
            raise ReviewNeeded("총급여나 기본급을 통상임금으로 자동 간주하지 않아요. 입력액이 산정 기준월의 월 통상임금인지 확인해 주세요.")
        cash = balance['conversion_amount_krw']
        money_formula = balance['allowance_formula']
        warnings.append("수당은 세전 참고액입니다. 산정 기준월·통상임금 포함/제외 항목과 실제 보상 요건을 별도로 확인하세요.")
        if data.compensation == "eligible_assumption":
            assumed_payment = cash
            warnings.append("보상 대상이라는 사용자 가정에 따른 예상액이며 실제 지급 확정이 아닙니다.")
        elif data.compensation == "promotion_expired_assumption":
            if data.as_of <= end:
                raise ValueError("사용기간이 끝나기 전에는 사용촉진 후 미사용 소멸을 가정할 수 없습니다.")
            assumed_payment = 0
            warnings.append("적법한 사용촉진 후 미사용 소멸했다는 사용자 가정으로 보상액을 0원 처리했습니다. 절차 적법성을 판정한 것은 아닙니다.")
        else:
            warnings.append("보상 요건 미확인: 환산액을 표시하며 지급 예상액은 확정하지 않습니다.")
    if data.as_of > end:
        warnings.append("이 부여분은 사용기간이 지났습니다. 잔여시간은 미사용분이며 현재 사용 가능한 연차를 뜻하지 않습니다.")
    return dict(status="REFERENCE_ESTIMATE", rules=rules(verified), completed_years=completed_years,
        period_start=start.isoformat(), period_end=end.isoformat(), as_of=data.as_of.isoformat(),
        granted_days=number(grant), used_hours=number(used), remaining_hours=number(remaining),
        remaining_days=number(remaining / day), use_period_expired=data.as_of > end,
        grant_formula=grant_formula, balance_formula=f"{number(grant)}일 × {day}시간 − {number(used)}시간 = {number(remaining)}시간",
        conversion_amount_krw=cash, compensation_estimate_krw=assumed_payment,
        compensation_basis=data.compensation, wage_reference_month=data.wage_reference_month,
        allowance_formula=money_formula, warnings=warnings)
