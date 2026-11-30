from fractions import Fraction

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from server.work_allowance import WorkInput, ReviewNeeded, calculate
from server.work_allowance_api import router


def entry(**changes):
    return dict(worked_on="2026-11-02",day_type="workday",actual_minutes=600,overtime_minutes=120,night_minutes=120)|changes


def request(**changes):
    return dict(as_of="2026-11-09",period_start="2026-11-01",period_end="2026-11-30",
        monthly_ordinary_wage="3135000",wage_reference_month="2026-11",week_start_weekday=0,
        standard_cash_scope_confirmed=True,ordinary_wage_confirmed=True,classification_confirmed=True,
        days=[entry()])|changes


def compute(**changes):
    return calculate(WorkInput(**request(**changes)))


def test_overtime_plus_night_overlap_adds_premium_without_duplicate_hours():
    r=compute()
    assert r['reference_total_krw']==60000 # 15,000 * (2 * 1.5 + 2 * 0.5)
    assert r['weekly'][0]['overtime_holiday_minutes']==120
    assert r['payment_confirmed'] is False and r['rules']['company']=='KEPCO'


def test_regular_night_work_only_adds_half_not_another_full_wage():
    r=compute(days=[entry(actual_minutes=480,overtime_minutes=0,night_minutes=120)])
    assert r['reference_total_krw']==15000


@pytest.mark.parametrize('minutes,amount,extra',[(479,179630,0),(480,180000,0),(481,180500,1),(600,240000,120),(720,300000,240)])
def test_holiday_eight_hour_boundary(minutes,amount,extra):
    r=compute(days=[entry(day_type='holiday',actual_minutes=minutes,overtime_minutes=0,night_minutes=0)])
    assert r['reference_total_krw']==amount
    assert r['components']['holiday_over_8']['minutes']==extra


def test_holiday_nine_hours_plus_seven_night_hours_matches_official_example():
    r=compute(days=[entry(day_type='holiday',actual_minutes=540,overtime_minutes=0,night_minutes=420)])
    assert r['reference_total_krw']==262500 # 15,000 * (8*1.5 + 1*2 + 7*.5)


def test_holiday_daily_threshold_is_not_applied_to_monthly_sum():
    r=compute(days=[entry(day_type='holiday',actual_minutes=360,overtime_minutes=0,night_minutes=0),
                    entry(worked_on='2026-11-03',day_type='holiday',actual_minutes=360,overtime_minutes=0,night_minutes=0)])
    assert r['reference_total_krw']==270000
    assert r['components']['holiday_over_8']['minutes']==0


def test_combined_twelve_hour_week_and_holiday_night():
    r=compute(days=[entry(),entry(worked_on='2026-11-07',day_type='holiday',actual_minutes=600,overtime_minutes=0,night_minutes=120)])
    assert r['reference_total_krw']==315000
    assert r['weekly'][0]['overtime_holiday_minutes']==720


def test_rounding_order_ambiguity_is_disclosed_instead_of_fabricated_certainty():
    r=compute(monthly_ordinary_wage='2000000',days=[entry(actual_minutes=6,overtime_minutes=6,night_minutes=6)])
    assert r['reference_total_krw']==1910
    assert r['per_allowance_rounding_total_krw']==1920
    assert r['rounding_review_required'] is True
    assert r['status']=='ROUNDING_REVIEW_REQUIRED'
    assert Fraction(int(r['exact_total']['numerator']),int(r['exact_total']['denominator']))==Fraction(4000000,2090)


@pytest.mark.parametrize('changes',[dict(standard_cash_scope_confirmed=False),dict(ordinary_wage_confirmed=False),
    dict(classification_confirmed=False),dict(special_conditions=True),dict(week_start_weekday=None),
    dict(days=[entry(day_type='unknown')])])
def test_unconfirmed_or_special_conditions_withhold(changes):
    with pytest.raises(ReviewNeeded):compute(**changes)


def test_weekly_over_limit_withholds_without_truncation():
    days=[entry(actual_minutes=720,overtime_minutes=240),entry(worked_on='2026-11-03',day_type='holiday',actual_minutes=540,overtime_minutes=0,night_minutes=0)]
    with pytest.raises(ReviewNeeded,match='12시간'):compute(days=days)


def test_week_start_is_user_supplied_not_assumed_monday():
    days=[entry(worked_on='2026-11-01',day_type='holiday',actual_minutes=480,overtime_minutes=0,night_minutes=0),
          entry(worked_on='2026-11-02',day_type='holiday',actual_minutes=480,overtime_minutes=0,night_minutes=0)]
    assert compute(days=days,week_start_weekday=0)['reference_total_krw']==360000
    with pytest.raises(ReviewNeeded,match='12시간'):compute(days=days,week_start_weekday=6)


@pytest.mark.parametrize('day',[entry(actual_minutes=0),entry(actual_minutes=1441),entry(actual_minutes=480,overtime_minutes=481),
    entry(night_minutes=481),entry(actual_minutes=120,overtime_minutes=120,night_minutes=121),
    entry(day_type='holiday',overtime_minutes=1),entry(actual_minutes=600,overtime_minutes=0),
    entry(night_minutes=-1),entry(overtime_minutes=0.5),entry(actual_minutes=True)])
def test_impossible_minutes_and_double_counting_are_rejected(day):
    with pytest.raises(ValidationError):WorkInput(**request(days=[day]))


@pytest.mark.parametrize('changes',[dict(monthly_ordinary_wage='NaN'),dict(monthly_ordinary_wage='Infinity'),dict(monthly_ordinary_wage='-1'),
    dict(monthly_ordinary_wage='0'),dict(wage_reference_month='2026-12'),dict(wage_reference_month='2026-13'),
    dict(period_start='2026-12-01'),dict(period_start='2026-01-01'),dict(employee_id='not-accepted'),
    dict(days=[]),dict(days=[entry(),entry()]),dict(days=[entry(worked_on='2026-11-10')]),
    dict(days=[entry(worked_on='2026-10-31')]),dict(week_start_weekday=7),dict(week_start_weekday=True)])
def test_schema_period_duplicates_and_numeric_limits(changes):
    with pytest.raises(ValidationError):WorkInput(**request(**changes))


def test_stateless_routes_rules_and_failure_paths():
    app=FastAPI();app.include_router(router)
    with TestClient(app) as client:
        response=client.post('/api/calculators/work-allowance',json=request())
        assert response.status_code==200 and response.json()['reference_total_krw']==60000
        assert response.headers['cache-control']=='no-store' and not response.cookies
        assert client.post('/api/calculators/work-allowance',json=request(special_conditions=True)).json()['status']=='REVIEW_REQUIRED'
        assert client.post('/api/calculators/work-allowance',json=request(days=[])).status_code==422
        assert client.post('/api/calculators/work-allowance',json=request(),headers={'sec-fetch-site':'cross-site'}).status_code==403
        assert client.get('/api/calculators/work-allowance/rules').json()['llm_calls']==0
        assert client.get('/work-allowance-calculator').status_code==200
        assert client.get('/work-allowance-calculator.js').status_code==200
