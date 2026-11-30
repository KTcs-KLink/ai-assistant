from datetime import date
from fractions import Fraction

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from server.leave_api import router
from server.leave_calculator import LeaveInput, ReviewNeeded, calculate, rounded_won


def tenure(**changes):
    return dict(mode="tenure", hire_date="2023-11-09", as_of="2026-11-09",
                standard_work=True, active_on_reference_date=True, attendance="at_least_80") | changes


def manual(**changes):
    return dict(mode="manual", as_of="2026-11-09", standard_work=True, granted_days="5.5",
        period_start="2026-01-01", period_end="2026-12-31", monthly_ordinary_wage="3135000",
        wage_reference_month="2026-11", ordinary_wage_confirmed=True) | changes


@pytest.mark.parametrize("years,expected", [(1,15),(2,15),(3,16),(4,16),(5,17),(20,24),(21,25),(30,25)])
def test_annual_thresholds_and_cap(years, expected):
    result = calculate(LeaveInput(**tenure(hire_date=f"{2026-years}-11-09")))
    assert result["granted_days"] == str(expected)
    assert result["period_start"] == "2026-11-09"
    assert result["period_end"] == "2027-11-08"


def test_anniversary_previous_day_and_first_anniversary():
    before = calculate(LeaveInput(**tenure(hire_date="2025-11-10", full_attendance_months=11)))
    after = calculate(LeaveInput(**tenure(hire_date="2025-11-09")))
    assert before["granted_days"] == "11" and after["granted_days"] == "15"


@pytest.mark.parametrize("as_of,months", [("2026-02-09",0),("2026-02-10",1),("2026-11-10",10)])
def test_first_year_completed_month_boundaries(as_of, months):
    result = calculate(LeaveInput(**tenure(hire_date="2026-01-10", as_of=as_of, full_attendance_months=months)))
    assert result["granted_days"] == str(months)


def test_month_count_cannot_exceed_elapsed_months():
    with pytest.raises(ValueError, match="개근 개월수"):
        calculate(LeaveInput(**tenure(hire_date="2026-10-10", full_attendance_months=1)))


def test_below_80_uses_declared_full_months_without_tenure_bonus():
    result = calculate(LeaveInput(**tenure(hire_date="2000-11-09", attendance="below_80", full_attendance_months=6)))
    assert result["granted_days"] == "6"


def test_balance_partial_day_and_no_automatic_payout():
    result = calculate(LeaveInput(**manual(used_leave=[dict(used_on="2026-10-01",hours="4"),dict(used_on="2026-10-02",hours="0.5")])))
    assert result["remaining_hours"] == "39.5"
    assert result["remaining_days"] == "4.9375"
    assert result["conversion_amount_krw"] == 592500
    assert result["compensation_estimate_krw"] is None
    assert result["rules"]["ktcs_applicable"] is False
    assert result["rules"]["input_storage"] == "NONE"


def test_known_hourly_rate_and_declared_compensation_assumption():
    result = calculate(LeaveInput(**manual(compensation="eligible_assumption")))
    assert result["conversion_amount_krw"] == 660000
    assert result["compensation_estimate_krw"] == 660000


@pytest.mark.parametrize("amount,expected", [(Fraction(0),0),(Fraction(4999,1000),0),(Fraction(5),10),(Fraction(14999,1000),10),(Fraction(15),20)])
def test_exact_final_ten_won_half_up(amount, expected):
    assert rounded_won(amount) == expected


def test_no_early_hourly_rounding():
    result = calculate(LeaveInput(**manual(granted_days="2.5", monthly_ordinary_wage="2000000")))
    assert result["conversion_amount_krw"] == 191390


@pytest.mark.parametrize("changes", [
    dict(standard_work=False), dict(special_periods=True), dict(active_on_reference_date=False),
    dict(attendance="unknown"), dict(hire_date="2024-02-29"),
    dict(hire_date="2026-01-31",full_attendance_months=9),
])
def test_uncertain_conditions_withhold_calculation(changes):
    with pytest.raises(ReviewNeeded):
        calculate(LeaveInput(**tenure(**changes)))


def test_unconfirmed_ordinary_wage_is_not_treated_as_total_salary():
    with pytest.raises(ReviewNeeded, match="통상임금"):
        calculate(LeaveInput(**manual(ordinary_wage_confirmed=False)))


@pytest.mark.parametrize("used", [
    [dict(used_on="2025-12-31",hours=8)],
    [dict(used_on="2026-11-10",hours=8)],
    [dict(used_on="2026-10-01",hours=6),dict(used_on="2026-10-01",hours=4)],
    [dict(used_on=f"2026-10-{day:02}",hours=8) for day in range(1,7)],
])
def test_impossible_or_out_of_period_usage_is_rejected(used):
    with pytest.raises(ValueError):
        calculate(LeaveInput(**manual(used_leave=used)))


@pytest.mark.parametrize("changes", [dict(monthly_ordinary_wage="NaN"),dict(monthly_ordinary_wage="Infinity"),
    dict(monthly_ordinary_wage="-1"),dict(monthly_ordinary_wage="0"),dict(wage_reference_month="2026-13"),
    dict(wage_reference_month="2026-12"),dict(granted_days="0.03"),dict(employee_id="not-accepted"),
    dict(used_leave=[dict(used_on="2026-10-01",hours="0.25")]),
    dict(used_leave=[dict(used_on="2026-10-01",hours="8.5")]),
    dict(used_leave=[dict(used_on="2026-10-01",hours="1")] * 121)])
def test_schema_and_numeric_limits(changes):
    with pytest.raises(ValidationError):
        LeaveInput(**manual(**changes))


def test_expired_bucket_is_not_displayed_as_current_leave():
    result = calculate(LeaveInput(**manual(period_start="2025-01-01",period_end="2025-12-31",compensation="promotion_expired_assumption")))
    assert result["use_period_expired"] is True
    assert result["conversion_amount_krw"] == 660000
    assert result["compensation_estimate_krw"] == 0
    with pytest.raises(ValueError, match="사용기간"):
        calculate(LeaveInput(**manual(compensation="promotion_expired_assumption")))


def test_manual_period_can_represent_externally_verified_entitlement():
    data = manual(hire_date="2024-02-29", special_periods=True, active_on_reference_date=False)
    assert calculate(LeaveInput(**data))["granted_days"] == "5.5"


def test_router_success_review_failure_and_no_auth_or_llm_dependency():
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        result = client.post("/api/calculators/leave",json=manual())
        assert result.status_code == 200
        assert result.json()["conversion_amount_krw"] == 660000
        assert result.headers["cache-control"] == "no-store"
        assert not result.cookies
        assert client.post("/api/calculators/leave",json=tenure(attendance="unknown")).json()["status"] == "REVIEW_REQUIRED"
        assert client.post("/api/calculators/leave",json=manual(monthly_ordinary_wage=-1)).status_code == 422
        assert client.post("/api/calculators/leave",json=manual(),headers={"sec-fetch-site":"cross-site"}).status_code == 403
        assert client.get("/api/calculators/leave/rules").json()["llm_calls"] == 0
        page = client.get("/leave-calculator")
        assert page.status_code == 200 and "form-action 'none'" in page.headers["content-security-policy"]
        assert client.get("/leave-calculator.js").status_code == 200
