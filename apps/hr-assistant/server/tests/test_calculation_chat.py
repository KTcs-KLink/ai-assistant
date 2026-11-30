from datetime import date
from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from server import calculation_chat as chat, leave_calculator as leave

TODAY=date(2026,11,14)
WORK='월 통상임금 313만5천원, 주 시작은 월요일, 2026-11-13 평일 총10시간 연장2시간 야간2시간 계산해줘'


def reply(*messages,kind='work'):
    return chat.reply(chat.ChatInput(kind=kind,messages=list(messages)),TODAY)


def test_complete_values_are_confirmed_before_any_engine_result():
    r=reply(WORK)
    assert r['status']=='confirmation' and 'result' not in r
    assert any('3,135,000' in row for row in r['summary'])
    assert r['llm_calls']==0 and r['input_storage']=='NONE'


def test_user_entered_ordinary_hourly_wage_survives_followup_and_calculates():
    question = '통상시급 20000원, 평일 연장근로 2시간 수당 계산해줘'
    working_hours = '2026-11-13 평일 총10시간 야간0시간, 주 시작은 월요일'
    initial = reply(question)
    assert initial['status'] == 'collecting'
    assert '통상시급: 20,000원' in initial['summary']
    assert not any('통상임금' in field for field in initial['missing'])
    assert reply(question, working_hours)['status'] == 'confirmation'

    result = reply(question, working_hours, '확인하고 계산')
    assert result['status'] == 'calculated'
    assert result['result']['reference_total_krw'] == 60000


def test_unspecified_hourly_wage_requires_ordinary_hourly_wage_confirmation():
    initial = reply('시급 20000원, 평일 연장근로 2시간 수당 계산해줘')
    assert initial['status'] == 'collecting'
    assert '입력 금액이 통상시급인지 확인' in initial['missing']


def test_overtime_and_overlapping_night_reuse_exact_engine():
    r=reply(WORK,'확인하고 계산')
    assert r['status']=='calculated'
    assert r['result']['reference_total_krw']==60000
    assert r['result']['components']['night']['minutes']==120
    assert not r['result']['payment_confirmed'] and not r['ktcs_applicable']


def test_missing_date_keeps_hours_and_wage_for_followup():
    first='월 통상임금 3135000원 평일 총10시간 연장2시간 야간2시간 계산해줘'
    assert reply(first)['status']=='collecting'
    r=reply(first,'근무일은 2026-11-13','월요일부터','확인하고 계산')
    assert r['result']['reference_total_krw']==60000


def test_ordinary_salary_cannot_automatically_become_ordinary_wage():
    first=WORK.replace('월 통상임금','월급')
    assert reply(first,'확인하고 계산')['status']=='collecting'
    assert reply(first,'통상임금 맞아요','확인하고 계산')['result']['reference_total_krw']==60000


def test_correcting_salary_requires_a_fresh_confirmation_and_uses_latest_value():
    r=reply(WORK,'확인하고 계산','월 통상임금 418만원으로 바꿔줘')
    assert r['status']=='confirmation' and 'result' not in r
    assert reply(WORK,'확인하고 계산','월 통상임금 418만원으로 바꿔줘','확인하고 계산')['result']['reference_total_krw']==80000


def test_bare_currency_and_leave_answers_fill_the_prompted_values():
    q='2026-11-13 평일 총10시간 연장2시간 야간2시간, 주 시작 월요일 계산해줘'
    assert reply(q,'3135000원','확인하고 계산')['result']['reference_total_krw']==60000
    assert reply('연차 계산해줘','15일','5일','확인하고 계산',kind='leave')['result']['remaining_days']=='10'


@pytest.mark.parametrize('question',['잔여 연차만 계산해줘','연차 계산해줘','연차수당 말고 남은 연차만 알려줘','남은 연차는 얼마나 되나요?'])
def test_leave_allowance_switches_to_balance_and_keeps_grant_and_usage(question):
    first='연차수당 계산해줘 부여15일 사용40시간 월 통상임금3135000원'
    cash=reply(first,'확인하고 계산',kind='leave')
    assert cash['result']['conversion_amount_krw']==1200000
    balance=reply(first,'확인하고 계산',question,'확인하고 계산',kind='leave')
    assert balance['result']['remaining_days']=='10'
    assert balance['result']['conversion_amount_krw'] is None


def test_balance_only_does_not_require_confirmation_of_an_unused_salary():
    result=reply('연차 계산해줘 월급300만원','15일','5일','확인하고 계산',kind='leave')
    assert result['result']['remaining_days']=='10'
    assert result['result']['conversion_amount_krw'] is None


def test_explicit_work_date_correction_moves_the_original_day():
    r=reply(WORK,'근무일은 2026-11-12로 수정','확인하고 계산')['result']
    assert len(r['details'])==1 and r['details'][0]['worked_on']=='2026-11-12'


def test_unsupported_mixed_korean_money_is_not_silently_partially_parsed():
    assert reply(WORK.replace('313만5천원','313만오천원'),'확인하고 계산')['status']=='collecting'


def test_holiday_nine_hours_plus_seven_night_hours():
    q='월 통상임금 3135000원 주 시작 월요일 2026-11-13 휴일9시간 야간7시간 계산'
    assert reply(q,'확인하고 계산')['result']['reference_total_krw']==262500


def test_two_holidays_keep_daily_eight_hour_threshold():
    q='월 통상임금3135000원 주 시작 월요일, 2026-11-12 휴일6시간, 2026-11-13 휴일6시간 계산해줘'
    r=reply(q,'확인하고 계산')['result']
    assert r['reference_total_krw']==270000 and r['components']['holiday_over_8']['minutes']==0


@pytest.mark.parametrize('q',[
    WORK.replace('총10시간','총1시간'),
    WORK.replace('야간2시간','야간9시간'),
    WORK.replace('2026-11-13','2026-02-30'),
    WORK.replace('야간2시간','야간-2시간'),
    WORK.replace('연장2시간','연장2.333시간'),
])
def test_invalid_or_contradictory_values_do_not_generate_a_calculation(q):
    r=reply(q,'확인하고 계산')
    assert r['status'] in {'collecting','review_required'} and 'result' not in r


def test_unknown_week_start_and_future_work_are_not_inferred():
    assert reply(WORK.replace('주 시작은 월요일,',''),'확인하고 계산')['status']=='collecting'
    assert reply(WORK.replace('2026-11-13','2026-11-15'),'확인하고 계산')['status']=='review_required'


def test_weekly_excess_and_special_conditions_are_not_cut_or_silently_ignored():
    q='월 통상임금3135000원 주 시작 월요일 2026-11-12 휴일8시간 2026-11-13 휴일8시간 계산'
    assert reply(q,'확인하고 계산')['status']=='review_required'
    assert reply(WORK,'교대근무예요','확인하고 계산')['status']=='review_required'
    assert reply(WORK,'교대는 아니고 출장비를 받았어요','확인하고 계산')['status']=='review_required'


def test_aggregate_leave_balance_has_no_invented_usage_dates():
    r=reply('연차15일 받고 5일 사용했어요. 남은 연차 계산해줘','확인하고 계산',kind='leave')
    assert r['result']['remaining_days']=='10' and r['result']['remaining_hours']=='80'
    assert r['result']['usage_detail_scope']=='USER_SUPPLIED_TOTAL_NO_DATE_VALIDATION'


def test_leave_allowance_uses_same_formula_as_existing_calculator():
    q='연차15일 받고 5일 사용, 월 통상임금3135000원으로 연차수당 계산해줘'
    r=reply(q,'확인하고 계산',kind='leave')['result']
    assert r['conversion_amount_krw']==1200000 and r['compensation_estimate_krw'] is None
    assert r['conversion_amount_krw']==leave.balance_values(Decimal(15),Decimal(40),Decimal(3135000))['conversion_amount_krw']


def test_tenure_grant_and_short_first_year_use_existing_boundaries():
    q='입사일2023-11-14 출근율80% 이상, 사용한 연차 없음. 연차 계산해줘'
    assert reply(q,'확인하고 계산',kind='leave')['result']['remaining_days']=='16'
    q='입사일2026-01-10 개근5개월 사용한 연차 없음 연차 계산해줘'
    assert reply(q,'확인하고 계산',kind='leave')['result']['remaining_days']=='5'


def test_leap_hire_and_overused_leave_remain_review_cases():
    q='입사일2024-02-29 출근율80% 이상 사용한 연차 없음 연차 계산해줘'
    assert reply(q,'확인하고 계산',kind='leave')['status']=='review_required'
    assert reply('연차5일 받았고 6일 사용했어 남은 연차 계산','확인하고 계산',kind='leave')['status']=='review_required'


def test_cancel_and_bounded_private_input():
    assert reply(WORK,'계산 종료')['status']=='cancelled'
    for messages in [['x'*501],['010-1234-5678 계산'],['sk-' 'TEST_ONLY_ABCDEFGHIJKLMNOP 계산'],['x']*25]:
        with pytest.raises(ValidationError):chat.ChatInput(kind='work',messages=messages)


def test_api_is_stateless_no_store_and_rejects_cross_site():
    app=FastAPI();app.include_router(chat.router)
    client=TestClient(app)
    first=client.post('/api/benefits/hr/calculation-chat',json=dict(kind='work',messages=[WORK]))
    assert first.status_code==200 and first.json()['status']=='confirmation'
    assert first.headers['cache-control']=='no-store'
    empty=client.post('/api/benefits/hr/calculation-chat',json=dict(kind='work',messages=['확인하고 계산']))
    assert empty.json()['status']=='collecting'
    assert client.post('/api/benefits/hr/calculation-chat',json=dict(kind='work',messages=[WORK]),headers={'Sec-Fetch-Site':'cross-site'}).status_code==403


def test_guided_night_calculation_asks_only_the_next_missing_input():
    messages=['야간수당 계산해줘','313만5천원','어제','평일','8시간','2시간','월요일']
    fields=['wage','worked_on','day_type','actual_minutes','night_minutes','week_start']
    for length,field in enumerate(fields,1):
        r=reply(*messages[:length])
        assert r['status']=='collecting' and r['next_field']==field
        assert r['question'] and 'result' not in r
    assert reply(*messages)['status']=='confirmation'
    result=reply(*messages,'네')['result']
    assert result['reference_total_krw']==15000
    assert result['details'][0]['worked_on']=='2026-11-13'


def test_guided_overtime_keeps_missing_overtime_separate_from_total_hours():
    messages=['연장수당 계산해줘','3135000원','2026-11-13','평일','10시간']
    r=reply(*messages)
    assert r['next_field']=='overtime_minutes' and 'result' not in r
    r=reply(*messages,'2','월요일','확인하고 계산')
    assert r['result']['reference_total_krw']==45000


def test_guided_night_none_is_an_explicit_zero():
    messages=['야간수당 계산해줘','3135000원','어제','평일','8시간']
    assert reply(*messages)['next_field']=='night_minutes'
    r=reply(*messages,'없음','월요일','네')
    assert r['result']['reference_total_krw']==0


def test_guided_generic_salary_requires_a_separate_ordinary_wage_answer():
    messages=['연장수당 계산해줘','월급3135000원']
    assert reply(*messages)['next_field']=='wage_confirmation'
    assert reply(*messages,'네')['next_field']=='worked_on'


def test_guided_leave_grant_usage_and_tenure_are_not_confused():
    assert reply('연차 계산해줘',kind='leave')['next_field']=='grant_or_hire'
    assert reply('연차 계산해줘','15일',kind='leave')['next_field']=='used_hours'
    assert reply('연차 계산해줘','15일','없음','네',kind='leave')['result']['remaining_days']=='15'
    messages=['연차 계산해줘','몰라요','2023-11-14']
    assert reply(*messages[:2],kind='leave')['next_field']=='hire_date'
    assert reply(*messages,kind='leave')['next_field']=='used_hours'
    assert reply(*messages,'5일',kind='leave')['next_field']=='attendance'
    assert reply(*messages,'5일','80% 이상','네',kind='leave')['result']['remaining_days']=='11'


def test_guided_first_year_asks_completed_attendance_months():
    messages=['연차 계산해줘','입사일2026-01-10','없음']
    assert reply(*messages,kind='leave')['next_field']=='full_months'
    assert reply(*messages,'5개월','네',kind='leave')['result']['remaining_days']=='5'


@pytest.mark.parametrize('hours',['-2시간','2.333시간','-2','0'])
def test_invalid_short_work_answers_never_produce_a_result(hours):
    messages=['연장수당 계산해줘','3135000원','어제','평일',hours,'2시간','월요일','네']
    r=reply(*messages)
    assert r['status'] in {'collecting','review_required'} and 'result' not in r


def test_rejected_input_can_be_corrected_without_losing_earlier_values():
    messages=['야간수당 계산해줘','3135000원','어제','평일','8시간']
    r=reply(*messages,'-2시간')
    assert r['input_accepted'] is False and r['next_field']=='night_minutes'
    r=reply(*messages,'2시간','월요일','네')
    assert r['result']['reference_total_krw']==15000


def test_completed_attendance_months_are_not_silently_truncated():
    r=reply('연차 계산해줘','입사일2026-01-10','없음','5.5개월','네',kind='leave')
    assert r['status']=='collecting' and 'result' not in r
