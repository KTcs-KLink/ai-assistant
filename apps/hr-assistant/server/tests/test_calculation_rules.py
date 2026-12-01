"""Source integrity, arithmetic dependency and HTTP source-link checks."""
from copy import deepcopy
from datetime import date
from decimal import Decimal
import hashlib
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from server import calculation_rules as rules,leave_calculator as leave,work_allowance as work,calculation_chat as chat
from server.leave_api import router

def test_existing_chunks_supply_numeric_parameters_and_layout_proof():
    data=rules.load();p=data['parameters']
    assert (p['hourly_divisor'],p['overtime_rate'],p['night_rate'],p['holiday_over_rate'])==(209,'3/2','1/2','2')
    assert (p['leave_base_days'],p['leave_cap_days'],p['bonus_interval_years'],p['rounding_unit'])==(15,25,2,10)
    assert (p['standard_day_hours'],p['weekly_extra_hours'],p['night_start_hour'],p['night_end_hour'])==(8,12,22,6)
    assert len(data['sources'])==9
    assert data['sources']['allowance_table']['native']['page']==8
    assert data['sources']['allowance_table']['origin_refs'][0]['chunk_id']=='HF-3d159488797fb36b4c8d3bd0058c'
    assert all(s['general_rag_eligibility_changed'] is False for s in data['sources'].values())

def test_caller_cannot_mutate_cached_policy():
    data=rules.load();data['parameters']['hourly_divisor']=1
    assert rules.load()['parameters']['hourly_divisor']==209

def test_table_values_are_extracted_from_all_cells_and_mismatched_denominators_fail():
    source={s['id']:s for s in json.loads(rules.BUNDLE.read_text(encoding='utf-8'))['sources']}
    for row in source['allowance_table']['native']['rows'][1:]:row[1]=row[1].replace('209','210')
    assert rules.extract_parameters(source)['hourly_divisor']==210
    source['allowance_table']['native']['rows'][1][1]='통상임금 × 1.5/211'
    with pytest.raises(rules.RulesUnavailable):rules.extract_parameters(source)

def work_request():
    return work.WorkInput(as_of='2026-11-15',period_start='2026-11-13',period_end='2026-11-13',
        monthly_ordinary_wage=3135000,wage_reference_month='2026-11',week_start_weekday=0,
        standard_cash_scope_confirmed=True,ordinary_wage_confirmed=True,classification_confirmed=True,
        days=[dict(worked_on='2026-11-13',day_type='workday',actual_minutes=600,overtime_minutes=120,night_minutes=120)])

def test_engines_use_the_loaded_divisor_instead_of_209_constants(monkeypatch):
    data=rules.load();data['parameters']['hourly_divisor']=210
    monkeypatch.setattr(rules,'load',lambda:deepcopy(data))
    assert work.calculate(work_request())['reference_total_krw']==59710
    result=leave.calculate_balance(leave.BalanceInput(granted_days=15,used_hours=40,monthly_ordinary_wage=3135000,standard_work=True,ordinary_wage_confirmed=True))
    assert result['conversion_amount_krw']==1194290
    assert '210' in result['allowance_formula']

def test_engines_use_the_loaded_premium_and_annual_days(monkeypatch):
    data=rules.load();data['parameters'].update(overtime_rate='2',leave_base_days=14)
    monkeypatch.setattr(rules,'load',lambda:deepcopy(data))
    assert work.calculate(work_request())['reference_total_krw']==75000
    result=leave.calculate(leave.LeaveInput(hire_date='2025-11-15',as_of='2026-11-15',standard_work=True,active_on_reference_date=True,attendance='at_least_80'))
    assert result['granted_days']=='14'

@pytest.mark.parametrize('missing',[False,True])
def test_missing_or_changed_bindings_never_fall_back_to_old_constants(monkeypatch,tmp_path,missing):
    path=tmp_path/'bindings.json'
    if not missing:path.write_text('{}',encoding='utf-8')
    monkeypatch.setattr(rules,'BUNDLE',path)
    with pytest.raises(rules.RulesUnavailable):rules.load()
    with pytest.raises(leave.ReviewNeeded):leave.calculate_balance(leave.BalanceInput(granted_days=15,used_hours=40,standard_work=True))
    response=chat.reply(chat.ChatInput(kind='leave',messages=['연차15일 사용5일','확인하고 계산']),date(2026,11,15))
    assert response['status']=='review_required' and 'result' not in response
    assert leave.rules()['status']=='UNAVAILABLE'

def test_edited_or_unreviewed_layout_source_is_rejected():
    source=rules.load()['sources']['allowance_table']
    source['review_status']='REVIEW_REQUIRED'
    with pytest.raises(rules.RulesUnavailable):rules.validate_source(source,{},set(),{})

def test_unsupported_standard_work_rule_is_not_silently_applied():
    sources={s['id']:s for s in json.loads(rules.BUNDLE.read_text(encoding='utf-8'))['sources']};sources['standard_hours']['text']=sources['standard_hours']['text'].replace('1일 8시간','1일 7시간')
    with pytest.raises(rules.RulesUnavailable):rules.extract_parameters(sources)

def test_rules_revision_change_requires_reconfirmation():
    question='월 통상임금3135000원 주 시작 월요일 2026-11-13 평일 총10시간 연장2시간 야간2시간'
    result=chat.reply(chat.ChatInput(kind='work',messages=[question,'확인하고 계산'],rules_revision='0'*64),date(2026,11,15))
    assert result['status']=='confirmation' and 'result' not in result
    assert '버전이 변경' in result['text']
    current=chat.reply(chat.ChatInput(kind='work',messages=[question,'확인하고 계산'],rules_revision=result['rules_revision']),date(2026,11,15))
    assert current['status']=='calculated' and current['result']['reference_total_krw']==60000

def test_balance_does_not_claim_it_recomputed_db_or_user_supplied_grants():
    result=chat.reply(chat.ChatInput(kind='leave',messages=['연차15일 사용5일','확인하고 계산']),date(2026,11,15))
    keys={row['key'] for row in result['rule_basis']['parameters']}
    assert 'leave_base_days' not in keys and 'hourly_divisor' not in keys
    assert '입력한 값' in result['rule_basis']['application_note']
    assert result['result']['remaining_days']=='10'

def test_tenure_uses_annual_chunk_criteria_and_reports_accrual():
    result=chat.reply(chat.ChatInput(kind='leave',messages=['입사일2023-11-15 출근율80% 이상 사용한 연차 없음 연차 계산해줘','확인하고 계산']),date(2026,11,15))
    assert result['status']=='calculated' and result['result']['remaining_days']=='16'
    assert next(r for r in result['rule_basis']['parameters'] if r['key']=='leave_base_days')['value']==15

def test_source_http_reopen_hashes_pdf_and_unknown_id():
    app=FastAPI();app.include_router(router);client=TestClient(app)
    for source in rules.load()['sources'].values():
        response=client.get('/api/calculators/rule-sources/'+source['id'])
        assert response.status_code==200
        body=response.json()
        assert hashlib.sha256(body['text'].encode()).hexdigest()==body['text_sha256']
        assert body['origin_chunk_ids']==[r['chunk_id'] for r in source['origin_refs']]
    response=client.get('/api/calculators/rule-sources/allowance_table/original')
    assert response.status_code==200 and response.content.startswith(b'%PDF-')
    assert hashlib.sha256(response.content).hexdigest()==rules.load()['sources']['allowance_table']['source_file_sha256']
    assert client.get('/api/calculators/rule-sources/unknown').status_code==404
    assert client.get('/api/calculators/rule-sources/annual/original').status_code==404
