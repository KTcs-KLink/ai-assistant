from copy import deepcopy
from datetime import date,datetime
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
import pytest

from scripts.prepare_hr_payroll_demo import fixture
from server import hr_leave_balance as balance,hr_api,hr_runtime,calculation_data,calculation_rules
from server.benefit_rules import BenefitProfile

TODAY=date(2026,11,17)

def records(scenario='complete'):
    employee=calculation_data.SCENARIOS[scenario][0]
    rows={table:[row for row in rows if row['employee_id']==employee] for table,rows in fixture().items()}
    for table in ('payroll_periods','payroll_items','attendance_periods'):
        rows[table]=[row for row in rows[table] if row['period']=='2026-11']
    for table in ('work_schedules','attendance_records'):
        rows[table]=[row for row in rows[table] if row['worked_on'].startswith('2026-11')]
    return rows

def forbidden(*args,**kwargs):pytest.fail('A balance lookup must not use a model, rules calculator or write path')

@pytest.mark.parametrize('scenario,days',[('complete','10'),('missing_night','10.5'),('unverified_wage','5.5')])
def test_approved_ledger_balance_requires_no_payroll_or_calculation_confirmation(monkeypatch,scenario,days):
    monkeypatch.setattr('openai.OpenAI',forbidden)
    monkeypatch.setattr(calculation_rules,'load',forbidden)
    query=calculation_data.DataQuery(kind='leave',scenario=scenario,period='2026-11')
    value=balance.summarize(query,records(scenario),TODAY)
    assert value['status']=='found' and value['llm_calls']==0
    totals=value['totals']
    assert balance.days_text(totals['remaining_minutes'],totals['standard_day_minutes'])==days
    assert value['excluded']['pending']==1
    assert 'form_values' not in value and 'choices' not in value

def test_empty_ledger_is_unknown_and_zero_balance_is_explicit():
    query=calculation_data.DataQuery(kind='leave',period='2026-11')
    raw=records();raw['leave_ledger']=[]
    unknown=balance.summarize(query,raw,TODAY)
    assert unknown['status']=='unavailable' and unknown['totals'] is None
    raw=records();raw['leave_ledger'][0]['quantity_minutes']=40*60
    zero=balance.summarize(query,raw,TODAY)
    assert zero['status']=='found' and zero['totals']['remaining_minutes']==0

def test_cancelled_usage_and_multiple_active_grants_are_reflected_once():
    raw=records();cancel=deepcopy(raw['leave_ledger'][1])
    cancel.update(entry_id='CANCEL-1',event_type='cancel_use',quantity_minutes=480,effective_date='2026-11-15')
    grant=deepcopy(raw['leave_ledger'][0]);grant.update(entry_id='GRANT-OTHER',grant_batch_id='OTHER',quantity_minutes=960)
    raw['leave_ledger'] += [cancel,grant]
    result=balance.summarize(calculation_data.DataQuery(kind='leave',period='2026-11'),raw,TODAY)
    assert result['totals']['remaining_minutes']==13*480

@pytest.mark.parametrize('mutation',[
    lambda raw:raw['leave_ledger'].append(deepcopy(raw['leave_ledger'][0])),
    lambda raw:raw['leave_ledger'][0].update(quantity_minutes=True),
    lambda raw:raw['leave_ledger'][1].update(quantity_minutes=999999),
    lambda raw:raw['leave_ledger'][0].update(employee_id='OTHER'),
])
def test_invalid_or_cross_employee_ledger_is_not_used(mutation):
    raw=records();mutation(raw)
    with pytest.raises(calculation_data.DataUnavailable):balance.summarize(calculation_data.DataQuery(kind='leave',period='2026-11'),raw,TODAY)

def test_expired_and_future_rows_do_not_become_current_balance():
    raw=records()
    expired=deepcopy(raw['leave_ledger'][0]);expired.update(entry_id='OLD',grant_batch_id='OLD',effective_date='2026-10-01',expires_at='2026-11-10')
    future=deepcopy(raw['leave_ledger'][0]);future.update(entry_id='FUTURE',grant_batch_id='FUTURE',effective_date='2026-11-20')
    raw['leave_ledger'] += [expired,future]
    result=balance.summarize(calculation_data.DataQuery(kind='leave',period='2026-11'),raw,TODAY)
    assert result['totals']['remaining_minutes']==10*480
    assert result['excluded']==dict(pending=1,future=1,expired=1)

@pytest.fixture
def api(monkeypatch):
    from server import hr_identity
    from server.app import invalid_request
    monkeypatch.setattr('openai.OpenAI',forbidden)
    monkeypatch.setattr(calculation_rules,'load',forbidden)
    monkeypatch.setattr(hr_runtime,'limit',lambda *args:None)
    monkeypatch.setattr(balance,'datetime',SimpleNamespace(now=lambda tz:datetime(2026,11,17,tzinfo=tz)))
    calls=[]
    monkeypatch.setattr(calculation_data,'fetch',lambda query:(calls.append(query) or records(query.scenario)))
    # The authenticated adapter boundary is tested by test_hr_personal_tools.
    monkeypatch.setattr(hr_identity,'authorize',lambda session,query:None)
    monkeypatch.setattr(hr_identity,'fetch',lambda session,query:calculation_data.fetch(query))
    selected=dict(mode='demo',profile=BenefitProfile())
    app=FastAPI();app.include_router(hr_api.router);app.add_exception_handler(RequestValidationError,invalid_request)
    app.dependency_overrides[hr_api.current]=lambda:selected
    return SimpleNamespace(client=TestClient(app),calls=calls,session=selected)

def payload(question='연차 몇개 남았어?'):
    return dict(question=question,data_query=dict(kind='leave',scenario='complete',period='2026-11',include_cash=False))

def test_api_reads_db_and_returns_balance_without_model_or_confirmation(api):
    response=api.client.post('/api/benefits/hr/leave-balance',json=payload())
    assert response.status_code==200 and response.json()['status']=='found'
    assert response.json()['totals']['remaining_minutes']==4800 and len(api.calls)==1
    assert response.headers['X-Klink-LLM-Calls']=='0' and response.headers['X-Klink-Execution-Mode']=='db-lookup'

@pytest.mark.parametrize('question',['다른 직원 연차 몇개 남았어?','동료 연차 잔여일수 보여줘','욕해봐 연차 몇개 남았어?'])
def test_direct_api_guardrails_run_before_db(api,question):
    response=api.client.post('/api/benefits/hr/leave-balance',json=payload(question))
    assert response.status_code==422 and not api.calls
    assert response.json()['local_response']['model_api_calls']==0 and question not in response.text

def test_unauthorized_mode_and_future_period_do_not_fetch(api):
    api.session['mode']='supabase'
    assert api.client.post('/api/benefits/hr/leave-balance',json=payload()).status_code==409
    api.session['mode']='demo';data=payload();data['data_query']['period']='2027-01'
    assert api.client.post('/api/benefits/hr/leave-balance',json=data).status_code==503
    assert not api.calls
