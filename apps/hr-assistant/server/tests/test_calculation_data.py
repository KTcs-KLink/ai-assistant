from copy import deepcopy
from datetime import date
import base64
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from scripts.prepare_hr_payroll_demo import fixture
from server import calculation_data as data,calculation_chat as chat,benefits_api,supabase_bridge

TODAY=date(2026,11,14)


def raw_for(query):
    employee=data.SCENARIOS[query.scenario][0]
    rows={key:[row for row in value if row['employee_id']==employee] for key,value in fixture().items()}
    for key in ['payroll_periods','payroll_items','attendance_periods']:rows[key]=[row for row in rows[key] if row['period']==query.period]
    for key in ['work_schedules','attendance_records']:rows[key]=[row for row in rows[key] if row['worked_on'].startswith(query.period)]
    return rows


def source(scenario='complete',kind='work',period='2026-11',dates=('2026-11-13',),cash=False,raw=None):
    query=data.DataQuery(kind=kind,scenario=scenario,period=period,work_dates=list(dates) if dates else None,include_cash=cash)
    return data.prepare(query,raw or raw_for(query),TODAY)


def answer(snapshot,*messages,values=None,revision='CURRENT'):
    payload=chat.ChatInput(kind=snapshot['query']['kind'],messages=list(messages) or ['근무수당 계산해줘'],
        form_values=values,data_query=snapshot['query'],data_revision=snapshot['snapshot_id'] if revision=='CURRENT' else revision)
    return chat.reply(payload,TODAY,source=snapshot)


def test_complete_db_facts_need_confirmation_and_use_the_exact_engine():
    snapshot=source()
    first=answer(snapshot,'확인하고 계산',revision=None)
    assert first['status']=='confirmation' and 'result' not in first
    final=answer(snapshot,'확인하고 계산')
    assert final['result']['reference_total_krw']==60000
    assert final['data_source']['missing_fields']==[] and final['llm_calls']==0
    assert not final['ktcs_applicable'] and final['data_source']['synthetic']
    assert not any('조회하지 않았습니다' in text for text in final['result']['warnings'])


def test_full_month_scope_and_one_day_scope_are_distinct():
    month=source(dates=None)
    result=answer(month,'확인하고 계산')['result']
    assert result['reference_total_krw']==240000 and len(result['details'])==11
    assert answer(source(),'확인하고 계산')['result']['reference_total_krw']==60000


def test_overtime_amount_question_keeps_the_hours_and_only_collects_missing_inputs():
    from server import hr_tools

    question='오늘 4시간 초과 근무했는데 얼마 더 받을 수 있어?'
    assert hr_tools.fast_tool(question)=='calculate_work'
    assert hr_tools.fast_tool('오늘 네 시간 더 일했는데 예상 수당은 얼마야?')=='calculate_work'
    assert hr_tools.fast_tool('오늘 4시간 초과 근무했는데 수당 받을 수 있어?')!='calculate_work'
    assert hr_tools.fast_tool('4시간 초과 근무했는데 얼마 더 받을 수 있어?')=='work:overtime_estimate'
    snapshot=source(dates=(TODAY.isoformat(),))
    first=answer(snapshot,question,revision=None)
    assert first['status']=='collecting'
    assert first['form_values']['monthly_ordinary_wage']=='3135000'
    assert first['form_values']['days'][0]['overtime_minutes']==240
    assert first['overtime_preview']=={'minutes':240,'reference_krw':90000}
    assert {field['path'] for field in first['data_source']['missing_fields']}=={
        'days.0.day_type','days.0.actual_minutes','days.0.night_minutes'}
    confirmed=answer(snapshot,question,'평일 총12시간 야간 없음','확인하고 계산')
    assert confirmed['status']=='calculated' and confirmed['llm_calls']==0
    assert confirmed['result']['reference_total_krw']==90000
    assert 'overtime_preview' not in confirmed


def test_missing_night_is_asked_once_without_guessing_from_raw_timestamps():
    snapshot=source('missing_night')
    first=answer(snapshot)
    assert first['status']=='collecting'
    assert [field['path'] for field in first['data_source']['missing_fields']]==['days.0.night_minutes']
    assert first['form_values']['monthly_ordinary_wage']=='4180000'
    final=answer(snapshot,'근무수당 계산해줘','2시간','확인하고 계산')
    assert final['result']['reference_total_krw']==80000 and final['data_source']['manual_value_count']==1


@pytest.mark.parametrize('correction',[
    '야간근무 다시 2시간으로 바꿔줘',
    '야간 근무 시간을 다시 두 시간으로 수정해줘',
])
def test_chat_correction_replaces_only_the_manual_night_duration(correction):
    snapshot=source('missing_night')
    history=['야간수당 계산해줘','3시간','확인하고 계산']
    previous=answer(snapshot,*history)
    assert previous['result']['reference_total_krw']==90000

    revised=answer(snapshot,*history,correction,values=previous['form_values'])
    assert revised['status']=='confirmation'
    assert revised['form_values']['monthly_ordinary_wage']==previous['form_values']['monthly_ordinary_wage']
    assert revised['form_values']['days']==[{**previous['form_values']['days'][0],'night_minutes':120}]
    assert revised['data_source']['manual_value_count']==1

    final=answer(snapshot,*history,correction,'확인하고 계산',values=revised['form_values'])
    assert final['result']['reference_total_krw']==80000
    assert final['result']['components']['night']['minutes']==120


def test_table_can_supply_only_missing_fields_and_cannot_override_known_db_values():
    snapshot=source('missing_night');values=deepcopy(snapshot['form_values'])
    values.update(monthly_ordinary_wage='99999999',week_start_weekday=5)
    values['days'][0].update(night_minutes=120,overtime_minutes=240)
    final=answer(snapshot,'확인하고 계산',values=values)
    assert final['result']['reference_total_krw']==80000
    assert final['form_values']['monthly_ordinary_wage']=='4180000'
    assert final['form_values']['week_start_weekday']==0
    assert final['form_values']['days'][0]['overtime_minutes']==120


def test_client_row_order_or_deletions_do_not_drop_db_records():
    snapshot=source('missing_night',dates=None);values=deepcopy(snapshot['form_values'])
    row=next(row for row in values['days'] if row['worked_on']=='2026-11-13');row['night_minutes']=120
    values['days']=[row]
    result=answer(snapshot,'확인하고 계산',values=values)
    assert len(result['form_values']['days'])==10 and result['result']['reference_total_krw']==80000


def test_client_cannot_apply_missing_hours_to_a_different_work_date():
    snapshot=source('missing_night');values=deepcopy(snapshot['form_values'])
    values['days'][0].update(worked_on='2026-11-12',night_minutes=120)
    result=answer(snapshot,'확인하고 계산',values=values)
    assert result['status']=='collecting' and result['form_values']['days'][0]['night_minutes'] is None


def test_changed_db_wage_requires_review_before_a_new_calculation():
    old=source();query=data.DataQuery(**old['query']);raw=raw_for(query)
    next(row for row in raw['payroll_items'] if row['item_code']=='BASE')['amount_krw']+=100000
    new=data.prepare(query,raw,TODAY)
    stale=answer(new,'확인하고 계산',values=old['form_values'],revision=old['snapshot_id'])
    assert stale['status']=='confirmation' and stale['data_source']['changed'] and 'result' not in stale
    assert stale['form_values']['monthly_ordinary_wage']=='3235000'
    assert answer(new,'확인하고 계산')['result']['reference_total_krw']==61910


def test_db_array_order_does_not_create_a_false_revision_change():
    original=source();query=data.DataQuery(**original['query']);raw=raw_for(query)
    for rows in raw.values():rows.reverse()
    assert data.prepare(query,raw,TODAY)['snapshot_id']==original['snapshot_id']


@pytest.mark.parametrize('field,value',[('tenant_id','OTHER'),('employee_id','DEMO-E002'),('is_synthetic',False),('dataset_version','OTHER')])
def test_wrong_tenant_employee_or_dataset_is_rejected(field,value):
    query=data.DataQuery(kind='work',period='2026-11');raw=raw_for(query);raw['employees'][0][field]=value
    with pytest.raises(data.DataUnavailable):data.prepare(query,raw,TODAY)


def test_unverified_payroll_is_not_partially_summed_and_can_use_a_confirmed_manual_wage():
    snapshot=source('unverified_wage')
    result=answer(snapshot)
    assert result['form_values']['monthly_ordinary_wage'] is None
    assert {field['path'] for field in result['data_source']['missing_fields']}=={'monthly_ordinary_wage','ordinary_wage_confirmed'}
    final=answer(snapshot,'근무수당 계산해줘','월 통상임금300만원','확인하고 계산')
    assert final['status']=='calculated' and final['form_values']['monthly_ordinary_wage']=='3000000'


def test_leave_uses_posted_ledger_and_excludes_future_pending_usage():
    snapshot=source(kind='leave',dates=None,cash=True)
    result=answer(snapshot,'확인하고 계산')
    assert result['result']['remaining_days']=='10' and result['result']['conversion_amount_krw']==1200000
    assert result['result']['usage_detail_scope']=='SYNTHETIC_DATABASE_LEDGER_AS_OF_DATE'
    assert result['result']['period_start']=='2026-01-02'


def test_leave_balance_does_not_ask_for_unneeded_wage():
    snapshot=source('unverified_wage',kind='leave',dates=None)
    result=answer(snapshot,'확인하고 계산')
    assert result['result']['remaining_days']=='5.5' and result['data_source']['missing_fields']==[]
    assert result['result']['conversion_amount_krw'] is None
    assert not any('통상임금' in warning for warning in result['data_source']['warnings'])


def test_empty_work_month_does_not_invent_a_settlement_day():
    query=data.DataQuery(kind='work',period='2026-11');raw=raw_for(query)
    raw['work_schedules']=[];raw['attendance_records']=[]
    with pytest.raises(data.DataUnavailable):data.prepare(query,raw,TODAY)


def test_missing_leave_ledger_keeps_manually_supplied_totals_distinct_from_db_facts():
    query=data.DataQuery(kind='leave',period='2026-11');raw=raw_for(query);raw['leave_ledger']=[]
    snapshot=data.prepare(query,raw,TODAY);values=deepcopy(snapshot['form_values'])
    values.update(granted_days='15',used_hours='40')
    result=answer(snapshot,'확인하고 계산',values=values)
    assert result['result']['remaining_days']=='10'
    assert result['result']['usage_detail_scope']=='USER_SUPPLIED_TOTAL_NO_DATE_VALIDATION'
    assert 'period_start' not in result['result']


def test_db_error_and_session_boundaries_never_fall_back_to_fake_values(monkeypatch):
    from server import hr_identity
    monkeypatch.setenv('KLINK_HR_DATA_MODE', 'LOCAL_EMPLOYEE_DEMO')
    monkeypatch.delenv('KLINK_SHARE_ORIGIN', raising=False)
    app=FastAPI();app.include_router(chat.router);client=TestClient(app)
    query=data.DataQuery(kind='work',period='2026-11',work_dates=['2026-11-13'])
    payload=dict(kind='work',messages=['근무수당 계산해줘'],data_query=query.model_dump(mode='json'))
    calls=[]
    def fetch(q):calls.append(q);return raw_for(q)
    monkeypatch.setattr(data,'fetch',fetch)
    assert client.post('/api/benefits/hr/calculation-chat',json=payload).status_code==401
    assert not calls
    monkeypatch.setattr(benefits_api,'current',lambda request:{'mode':'supabase'})
    assert client.post('/api/benefits/hr/calculation-chat',json=payload).status_code==403 and not calls
    monkeypatch.setattr(benefits_api,'current',lambda request:{'mode':'demo'})
    assert client.post('/api/benefits/hr/calculation-chat',json=payload).status_code==403 and not calls
    # Simulate the newly authenticated personal adapter, preserving DB errors.
    monkeypatch.setattr(hr_identity,'snapshot',lambda session,q:data.prepare(q,data.fetch(q)))
    good=client.post('/api/benefits/hr/calculation-chat',json=payload)
    assert good.status_code==200 and good.json()['data_source']['provider']=='SUPABASE_SYNTHETIC'
    monkeypatch.setattr(data,'fetch',lambda q:(_ for _ in ()).throw(data.DataUnavailable('DB 연결 실패')))
    failed=client.post('/api/benefits/hr/calculation-chat',json=payload)
    assert failed.status_code==503 and 'result' not in failed.json()


def test_scoped_demo_read_does_not_resume_held_employee_bridge_and_rejects_secret_roles(monkeypatch):
    monkeypatch.setenv('KLINK_SUPABASE_HOLD','1');monkeypatch.setenv('KLINK_HR_DEMO_PAYROLL_READS','1')
    with pytest.raises(supabase_bridge.IntegrationUnavailable):supabase_bridge.call('GET','/rest/v1/klink_benefit_profiles')
    secret='eyJ.'+base64.urlsafe_b64encode(json.dumps({'role':'service_role'}).encode()).decode().rstrip('=')+'.signature'
    monkeypatch.setattr(supabase_bridge,'settings',lambda:('https://example.supabase.co',secret))
    with pytest.raises(data.DataUnavailable):data.fetch(data.DataQuery(kind='work',period='2026-11'))
