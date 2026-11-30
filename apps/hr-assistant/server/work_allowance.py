"""Exact manual-input work allowance arithmetic for verified KEPCO source versions."""
from datetime import date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from typing import Literal

from pydantic import Field, model_validator

try:
    from .leave_calculator import Strict, ReviewNeeded, rounded_won, policy
    from . import calculation_rules, hr_data_policy
except ImportError:
    from leave_calculator import Strict, ReviewNeeded, rounded_won, policy
    import calculation_rules, hr_data_policy

VERSION = "kepco-work-allowance-reference-20261109-v1"
STATUTE_MODE = 'PUBLIC_STATUTE_DEMO'
STATUTE_VERSION = '근로기준법 2026-10-08 시행본'
STATUTE_SOURCES = {
    'standard_hours': ('제50조 근로시간', '일반 근로시간은 1주 40시간, 1일 8시간입니다.', 50),
    'weekly_limit': ('제53조 연장 근로의 제한', '합의에 따라 일반적으로 1주 12시간을 한도로 연장할 수 있습니다.', 53),
    'allowance_table': ('제56조 연장·야간 및 휴일 근로', '연장과 휴일 8시간 이내에는 50% 이상, 휴일 8시간 초과에는 100% 이상을 가산합니다.', 56),
    'night_window': ('제56조 제3항 야간근로', '오후 10시부터 오전 6시 사이의 근로에는 50% 이상을 가산합니다.', 56),
}
STATUTE_PARAMETERS = dict(standard_day_hours=8, standard_week_hours=40, weekly_extra_hours=12,
    holiday_boundary_hours=8, overtime_rate='3/2', holiday_over_rate='2', night_rate='1/2',
    night_start_hour=22, night_end_hour=6, hourly_divisor=209, rounding_unit=1)


def work_policy():
    if not hr_data_policy.team_public_demo():
        return policy()
    revision = sha256(json.dumps([STATUTE_VERSION, STATUTE_PARAMETERS, STATUTE_SOURCES],
                                sort_keys=True).encode()).hexdigest()
    return dict(source_mode=STATUTE_MODE, version=STATUTE_VERSION, revision=revision,
                parameters=STATUTE_PARAMETERS)


def statute_catalog(verified):
    parameters = []
    for key, (label, unit, source_ids) in calculation_rules.PARAMETERS.items():
        if key not in verified['parameters']:
            continue
        value = verified['parameters'][key]
        parameters.append(dict(key=key,label=label,value=float(Fraction(value)) if key.endswith('_rate') else value,
                               unit=unit,source_ids=[sid for sid in source_ids if sid in STATUTE_SOURCES and key != 'hourly_divisor']))
    sources = [dict(id=key,title='근로기준법',section=title,summary=summary,
                    source_url=f'https://www.law.go.kr/법령/근로기준법/제{article}조')
               for key, (title,summary,article) in STATUTE_SOURCES.items()]
    return dict(version=verified['version'],revision=verified['revision'],source_mode=STATUTE_MODE,
                status='VERIFIED',parameters=parameters,sources=sources,company='대한민국 법령',ktcs_applicable=False,
                independent_human_approval=False,policy_currency='PUBLIC_STATUTE_SNAPSHOT',llm_calls=0)


def rules(verified=None, *, supplied_hourly=False):
    try:verified=verified or work_policy()
    except ReviewNeeded:return calculation_rules.unavailable_catalog()
    p=verified['parameters']
    base = '입력한 통상시급' if supplied_hourly else f"월 통상임금 ÷ {p['hourly_divisor']}"
    statute = verified.get('source_mode') == STATUTE_MODE
    catalogue = statute_catalog(verified) if statute else calculation_rules.catalog('work',verified)
    notice = ('근로기준법 공개 조문에 따른 팀 시연 참고 계산입니다. 월 통상임금은 주 40시간·유급주휴 8시간 가정으로 209시간 환산하며, 표시 금액은 1원 단위로 반올림합니다.'
              if statute else '보존 청크와 원본 표를 대조해 읽은 한국전력 공개 규정의 참고 계산입니다. 실제 지급 대상이나 지급액의 확정이 아닙니다.')
    return dict(**catalogue,input_storage="NONE",notice=notice,
        scope="1일 8시간·주 40시간 월급제, 현금 수당 별도 지급 가정, 확인된 정산 근무일별 인정시간",
        formulae=dict(overtime=f"{base} × {float(Fraction(p['overtime_rate'])):g} × 인정 연장시간",
            holiday=f"{base} × (근무일별 휴일 {p['holiday_boundary_hours']}시간 이내 × {float(Fraction(p['overtime_rate'])):g} + 초과분 × {float(Fraction(p['holiday_over_rate'])):g})",
            night=f"{base} × {float(Fraction(p['night_rate'])):g} × {p['night_start_hour']}시~{p['night_end_hour']:02}시 실제 야간시간 (다른 수당과 별도 가산)",
            rounding=f"중간 시간급을 반올림하지 않음. 최종 총합과 수당 항목별 {p['rounding_unit']}원 반올림 가정을 함께 비교"),
        supplementary_sources=[dict(title="근로기준법 제56조",url="https://www.law.go.kr/LSW/lsLinkCommonInfo.do?chrClsCd=010202&lsJoLnkSeq=1025590459"),
            dict(title="고용노동부 휴일·야간 중복 가산 예시(2026.03.18)",url="https://1350.moel.go.kr/rtmview.do?id=1000124642")])


class WorkDay(Strict):
    worked_on: date
    day_type: Literal["workday", "holiday", "unknown"] = "unknown"
    actual_minutes: int = Field(strict=True, gt=0, le=1440)
    overtime_minutes: int = Field(default=0, strict=True, ge=0, le=1440)
    night_minutes: int = Field(default=0, strict=True, ge=0, le=480)

    @model_validator(mode="after")
    def valid_minutes(self):
        if self.overtime_minutes > self.actual_minutes or self.night_minutes > self.actual_minutes:
            raise ValueError("연장·야간 인정시간 각각은 실근무시간을 초과할 수 없습니다. 겹치는 야간시간은 별도 가산하므로 두 시간의 합으로 검사하지 않습니다.")
        if self.day_type == "holiday" and self.overtime_minutes:
            raise ValueError("휴일근무는 실근무시간에서 8시간 초과분을 자동 구분합니다. 연장시간을 중복 입력하지 마세요.")
        if self.day_type=='workday' and self.overtime_minutes<max(0,self.actual_minutes-work_policy()['parameters']['standard_day_hours']*60):
            raise ValueError("통상 근무일의 1일 8시간 초과분보다 인정 연장시간이 적습니다. 근무일과 시간 분류를 확인해 주세요.")
        return self


class WorkInput(Strict):
    as_of: date
    period_start: date
    period_end: date
    monthly_ordinary_wage: Decimal | None = Field(default=None, gt=0, le=100_000_000, max_digits=11, decimal_places=2)
    hourly_ordinary_wage: Decimal | None = Field(default=None, gt=0, le=100_000_000, max_digits=11, decimal_places=2)
    wage_reference_month: str = Field(pattern=r"^(19[6-9]\d|20\d\d|2100)-(0[1-9]|1[0-2])$")
    week_start_weekday: int | None = Field(default=None, strict=True, ge=0, le=6)
    standard_cash_scope_confirmed: bool = False
    ordinary_wage_confirmed: bool = False
    classification_confirmed: bool = False
    special_conditions: bool = False
    days: list[WorkDay] = Field(min_length=1, max_length=62)

    @model_validator(mode="after")
    def valid_period(self):
        if (self.monthly_ordinary_wage is None) == (self.hourly_ordinary_wage is None):
            raise ValueError("월 통상임금과 통상시급 중 계산에 사용할 금액 하나를 입력해 주세요.")
        for value in (self.as_of, self.period_start, self.period_end):
            if not date(1960,1,1) <= value <= date(2100,12,31):
                raise ValueError("날짜는 1960~2100년으로 입력해 주세요.")
        if self.period_start > min(self.period_end, self.as_of) or (self.period_end-self.period_start).days > 61:
            raise ValueError("계산기간의 순서를 확인해 주세요. 한 번에 최대 62일의 동일 통상임금 적용분을 계산합니다.")
        if self.wage_reference_month > self.as_of.strftime("%Y-%m"):
            raise ValueError("임금 기준월은 계산 기준월 이후일 수 없습니다.")
        dates = set()
        for day in self.days:
            if not self.period_start <= day.worked_on <= min(self.period_end,self.as_of):
                raise ValueError("근무일은 계산기간 안이며 기준일까지 실제 근무한 날짜여야 합니다.")
            if day.worked_on in dates:
                raise ValueError("같은 정산 근무일은 한 줄로 합산해 입력하세요. 휴일 8시간 구간을 중복 적용할 수 없습니다.")
            dates.add(day.worked_on)
        return self


def amount(value: Fraction):
    with localcontext() as ctx:
        ctx.prec=40
        display = format((Decimal(value.numerator)/Decimal(value.denominator)).quantize(Decimal("0.000001")),"f")
    return dict(numerator=str(value.numerator),denominator=str(value.denominator),display_krw=display)


def allowance_by_minutes(hourly, minutes, rate):
    return hourly * minutes * Fraction(rate) / 60


def overtime_reference_krw(wage, overtime_minutes, verified):
    """Reference component for an ordinary workday, before other premiums."""
    params=verified['parameters']
    if not 0<overtime_minutes<=params['weekly_extra_hours']*60 or not 0<wage<=100_000_000:
        raise ReviewNeeded('인정 연장시간과 월 통상임금의 적용 범위를 확인해 주세요.')
    hourly=Fraction(wage)/params['hourly_divisor']
    return rounded_won(allowance_by_minutes(hourly,overtime_minutes,params['overtime_rate']),params['rounding_unit'])


def calculate(data: WorkInput):
    verified=work_policy();p=verified['parameters'];boundary=p['holiday_boundary_hours']*60
    statute = verified.get('source_mode') == STATUTE_MODE
    if not data.standard_cash_scope_confirmed:
        raise ReviewNeeded("1일 8시간·주 40시간 월급제의 현금 수당 별도 지급 가정인지 확인해 주세요. 단시간·시급제·수당 포함 임금은 별도 확인이 필요합니다.")
    if not data.ordinary_wage_confirmed:
        raise ReviewNeeded("계산기간에 적용할 금액이 확인된 월 통상임금 또는 통상시급인지 기준월과 함께 확인해 주세요.")
    if not data.classification_confirmed or any(d.day_type=="unknown" for d in data.days):
        raise ReviewNeeded("근무명령·인정 연장시간·실근무·야간시간·휴일 여부를 확인해 주세요. 토요일·일요일이라는 이유만으로 휴일근무로 자동 분류하지 않습니다.")
    if data.special_conditions:
        raise ReviewNeeded("교대·휴일대체·보상휴가·출장비 지급·관리자 등 별도 운영기준이 필요한 경우입니다. 지급대상과 산식을 확인하기 전에는 금액을 확정하지 않습니다.")
    if data.week_start_weekday is None:
        raise ReviewNeeded("회사에서 정한 1주 기산 요일을 입력해 주세요. 주간 기본 범위를 임의의 요일로 검사하지 않습니다.")
    weekly = {}
    for day in data.days:
        start=day.worked_on-timedelta(days=(day.worked_on.weekday()-data.week_start_weekday)%7)
        weekly[start]=weekly.get(start,0)+(day.actual_minutes if day.day_type=="holiday" else day.overtime_minutes)
    if any(minutes>p['weekly_extra_hours']*60 for minutes in weekly.values()):
        raise ReviewNeeded(f"입력한 주간 연장·휴일 합계가 원문의 일반 범위인 {p['weekly_extra_hours']}시간을 초과합니다. 시간을 잘라 계산하지 않았습니다. 별도 운영·예외 기준을 확인해 주세요.")
    hourly=(Fraction(data.hourly_ordinary_wage) if data.hourly_ordinary_wage is not None else
            Fraction(data.monthly_ordinary_wage)/p['hourly_divisor'])
    minute_totals=dict(overtime=0,holiday_within_8=0,holiday_over_8=0,night=0)
    details=[]
    for day in sorted(data.days,key=lambda d:d.worked_on):
        parts=dict(overtime=day.overtime_minutes if day.day_type=="workday" else 0,
            holiday_within_8=min(day.actual_minutes,boundary) if day.day_type=="holiday" else 0,
            holiday_over_8=max(0,day.actual_minutes-boundary) if day.day_type=="holiday" else 0,
            night=day.night_minutes)
        for key,minutes in parts.items():minute_totals[key]+=minutes
        details.append(dict(worked_on=day.worked_on.isoformat(),day_type=day.day_type,
            actual_minutes=day.actual_minutes,**parts))
    rates=dict(overtime=Fraction(p['overtime_rate']),holiday_within_8=Fraction(p['overtime_rate']),holiday_over_8=Fraction(p['holiday_over_rate']),night=Fraction(p['night_rate']))
    amounts={key:allowance_by_minutes(hourly,minutes,rates[key]) for key,minutes in minute_totals.items()}
    total=sum(amounts.values(),Fraction(0))
    total_once=rounded_won(total,p['rounding_unit'])
    by_item=rounded_won(amounts['overtime'],p['rounding_unit'])+rounded_won(amounts['holiday_within_8']+amounts['holiday_over_8'],p['rounding_unit'])+rounded_won(amounts['night'],p['rounding_unit'])
    rounding_review=total_once!=by_item
    warnings=["근무일 구분과 입력시간은 사용자 확인값입니다. 인사·근태·급여 시스템이나 근무명령을 조회하지 않았습니다.",
        "야간시간은 실근무시간의 일부입니다. 연장·휴일시간과 겹쳐도 0.5배를 별도로 더하며 근무시간 합계에는 다시 더하지 않습니다.",
        "월급에 포함된 정상근로·유급휴일 임금을 다시 더하지 않은 세전 추가수당 산식입니다. 고정수당·이미 지급된 금액·개별 운영 한도는 반영하지 않았습니다.",
        "주간 합계는 입력한 내역만을 대상으로 합니다. 전체 근태의 적법성·지급 가능 여부를 인증하지 않습니다.",
        "자정·휴일 경계를 넘는 근무는 회사에서 확인한 정산 근무일과 시간 분류를 입력해야 합니다. 달력 날짜나 일요일 여부로 추정하지 않습니다."]
    if statute:
        warnings.append('시연에서는 1원 단위로 반올림합니다. 실제 회사의 환산·반올림 기준과 지급액은 담당자에게 확인해 주세요.')
    elif rounding_review:
        warnings.append("원문에 수당 항목 사이의 반올림 순서가 명확하지 않습니다. 두 가정의 결과가 달라 실제 급여 정산 순서를 확인해야 합니다. 두 값이 실제 지급액의 상·하한이라는 뜻은 아닙니다.")
    else:
        warnings.append("표시한 두 반올림 가정의 결과가 같습니다. 회사의 실제 정산 절차와 지급액을 확정한 것은 아닙니다.")
    if data.hourly_ordinary_wage is not None:
        warnings.insert(0, "입력한 통상시급으로 수당을 계산했습니다.")
    return dict(status="ROUNDING_REVIEW_REQUIRED" if rounding_review else "REFERENCE_ESTIMATE",
        rules=rules(verified,supplied_hourly=data.hourly_ordinary_wage is not None),
        as_of=data.as_of.isoformat(),period_start=data.period_start.isoformat(),period_end=data.period_end.isoformat(),
        wage_reference_month=data.wage_reference_month,weekly_input_only=True,
        weekly=[dict(start=start.isoformat(),overtime_holiday_minutes=minutes) for start,minutes in sorted(weekly.items())],
        details=details,components={k:dict(minutes=minute_totals[k],rate=str(rates[k]),amount=amount(v)) for k,v in amounts.items()},
        reference_total_krw=total_once,per_allowance_rounding_total_krw=by_item,rounding_review_required=rounding_review,
        exact_total=amount(total),payment_confirmed=False,warnings=warnings)
