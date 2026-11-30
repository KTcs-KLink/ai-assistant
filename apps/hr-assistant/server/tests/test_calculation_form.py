from copy import deepcopy
from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from server import calculation_chat as chat

TODAY=date(2026,11,14)
WORK=dict(kind='work',as_of='2026-11-14',monthly_ordinary_wage='3135000',ordinary_wage_confirmed=True,
    wage_reference_month='2026-11',week_start_weekday=0,
    days=[dict(worked_on='2026-11-13',day_type='workday',actual_minutes=600,overtime_minutes=120,night_minutes=120)])
LEAVE=dict(kind='leave',as_of='2026-11-14',monthly_ordinary_wage='3135000',ordinary_wage_confirmed=True,
    mode='manual',granted_days='15',used_hours='40',wants_cash=True)


def answer(values,*messages):
    return chat.reply(chat.ChatInput(kind=values['kind'],messages=list(messages) or ['계산 입력표를 확인해줘'],form_values=values),TODAY)


def test_initial_table_has_no_invented_employee_values():
    r=chat.reply(chat.ChatInput(kind='work',messages=['근무수당 계산해줘']),TODAY)
    form=r['form_values']
    assert form['monthly_ordinary_wage'] is None and form['week_start_weekday'] is None
    assert form['days']==[dict(worked_on=None,day_type=None,actual_minutes=None,overtime_minutes=None,night_minutes=None)]


def test_chat_values_prefill_the_table_even_before_a_work_date_is_known():
    r=chat.reply(chat.ChatInput(kind='work',messages=['월 통상임금3135000원 평일 총10시간 연장2시간 야간1시간 계산해줘']),TODAY)
    assert r['form_values']['monthly_ordinary_wage']=='3135000'
    assert r['form_values']['days'][0]==dict(worked_on=None,day_type='workday',actual_minutes=600,overtime_minutes=120,night_minutes=60)


def test_table_submit_then_confirmation_uses_existing_exact_work_engine():
    assert answer(WORK)['status']=='confirmation'
    r=answer(WORK,'확인하고 계산')
    assert r['result']['reference_total_krw']==60000 and r['llm_calls']==0
    assert r['input_storage']=='NONE' and not r['ktcs_applicable']
    assert r['form_values']['days'][0]['night_minutes']==120


def test_later_chat_correction_overrides_the_table_seed():
    r=answer(WORK,'계산 입력표를 확인해줘','월 통상임금418만원으로 수정','확인하고 계산')
    assert r['result']['reference_total_krw']==80000
    assert r['form_values']['monthly_ordinary_wage']=='4180000'


def test_missing_night_is_not_silently_filled_with_zero():
    values=deepcopy(WORK);values['days'][0]['night_minutes']=None
    r=answer(values,'확인하고 계산')
    assert r['status']=='collecting' and 'result' not in r
    assert r['form_values']['days'][0]['night_minutes'] is None


def test_holiday_rows_keep_daily_eight_hour_boundaries():
    values=deepcopy(WORK)
    values['days']=[dict(worked_on=day,day_type='holiday',actual_minutes=360,overtime_minutes=0,night_minutes=0) for day in ['2026-11-12','2026-11-13']]
    r=answer(values,'확인하고 계산')['result']
    assert r['reference_total_krw']==270000 and r['components']['holiday_over_8']['minutes']==0


def test_manual_leave_table_and_cash_conversion():
    r=answer(LEAVE,'확인하고 계산')
    assert r['result']['remaining_days']=='10' and r['result']['conversion_amount_krw']==1200000
    assert r['result']['usage_detail_scope']=='USER_SUPPLIED_TOTAL_NO_DATE_VALIDATION'


@pytest.mark.parametrize('hired,attendance,months,expected',[
    ('2023-11-14','at_least_80',None,'16'),('2026-01-10','unknown',5,'5'),
])
def test_tenure_table_uses_existing_grant_rules(hired,attendance,months,expected):
    values=dict(LEAVE,mode='tenure',granted_days=None,hire_date=hired,used_hours='0',attendance=attendance,full_attendance_months=months)
    assert answer(values,'확인하고 계산')['result']['remaining_days']==expected


def test_inconsistent_work_and_leap_hire_keep_editable_values_without_a_result():
    values=deepcopy(WORK);values['days'][0]['actual_minutes']=60
    r=answer(values,'확인하고 계산')
    assert r['status']=='collecting' and r['form_values']['days'][0]['actual_minutes']==60 and 'result' not in r
    values=dict(LEAVE,mode='tenure',granted_days=None,hire_date='2024-02-29',attendance='at_least_80')
    assert answer(values,'확인하고 계산')['status']=='review_required'


def test_invalid_typed_chat_preserves_the_prior_table_seed_for_retry():
    r=answer(WORK,'계산 입력표를 확인해줘','야간-2시간')
    assert r['input_accepted'] is False and r['form_values']['monthly_ordinary_wage']=='3135000'


def test_form_api_rejects_duplicate_dates_mismatch_and_extra_fields():
    app=FastAPI();app.include_router(chat.router);client=TestClient(app)
    duplicate=deepcopy(WORK);duplicate['days']*=2
    for kind,values in [('work',duplicate),('leave',WORK),('work',dict(WORK,employee_id='not-allowed'))]:
        r=client.post('/api/benefits/hr/calculation-chat',json=dict(kind=kind,messages=['확인하고 계산'],form_values=values))
        assert r.status_code==422
    good=client.post('/api/benefits/hr/calculation-chat',json=dict(kind='work',messages=['확인하고 계산'],form_values=WORK))
    assert good.status_code==200 and good.json()['result']['reference_total_krw']==60000
    assert good.headers['cache-control']=='no-store'


@pytest.mark.parametrize('field,value',[('night_minutes',481),('actual_minutes',0),('overtime_minutes',-1)])
def test_invalid_structured_minutes_are_rejected(field,value):
    data=deepcopy(WORK);data['days'][0][field]=value
    with pytest.raises(ValidationError):chat.ChatInput(kind='work',messages=['확인하고 계산'],form_values=data)
