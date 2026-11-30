"""Read-only, session-scoped access to the explicitly fictional payroll dataset.

No credentials or employee facts enter GPT. This adapter may call only one
security-invoker RPC whose tables reject non-synthetic records.
"""
from copy import deepcopy
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal
import base64
import calendar
import hashlib
import json
import os
from typing import Literal

import httpx
from pydantic import Field,model_validator

from . import calculation_form,supabase_bridge
from .leave_calculator import Strict

TENANT='KLINK_HR_DEMO'
VERSION='hr-payroll-synthetic-20261114-v1'
RPC='/rest/v1/rpc/klink_hr_demo_calculation_snapshot'
SCENARIOS={
 'complete':('DEMO-E001','시연 직원 A · 데이터 완비'),
 'missing_night':('DEMO-E002','시연 직원 B · 야간시간 누락'),
 'unverified_wage':('DEMO-E003','시연 직원 C · 통상임금 미확인'),
}
TABLES=('employees','payroll_periods','payroll_items','attendance_periods','work_schedules','attendance_records','leave_ledger')


class DataUnavailable(Exception):pass


class DataQuery(Strict):
    kind: Literal['work','leave']
    scenario: Literal['complete','missing_night','unverified_wage']='complete'
    period: str=Field(pattern=r'^(19[6-9]\d|20\d\d|2100)-(0[1-9]|1[0-2])$')
    work_dates: list[date] | None=Field(default=None,max_length=62)
    include_cash: bool=False

    @model_validator(mode='after')
    def dates_in_month(self):
        if self.work_dates and (len(set(self.work_dates))!=len(self.work_dates) or any(day.strftime('%Y-%m')!=self.period for day in self.work_dates)):
            raise ValueError('근무일은 중복 없이 같은 임금 기준월 안에서 선택해 주세요.')
        return self


def enabled():return os.getenv('KLINK_HR_DEMO_PAYROLL_READS')=='1'


def catalog():
    return dict(enabled=enabled(),provider='SUPABASE_SYNTHETIC',synthetic=True,
        scenarios=[dict(value=key,label=value[1]) for key,value in SCENARIOS.items()],
        message='실무형 시연 데이터입니다. 실제 직원 정보나 KTcs 급여 원본이 아닙니다.')


def fetch(query:DataQuery):
    if not enabled():raise DataUnavailable('급여·근태 시연 DB 조회가 활성화되지 않았어요.')
    url,key=supabase_bridge.settings()
    if not url or not key:raise DataUnavailable('급여·근태 DB 서버 연결 설정을 확인해 주세요.')
    if key.startswith('eyJ'):
        try:role=json.loads(base64.urlsafe_b64decode(key.split('.')[1]+'==='))['role']
        except (ValueError,KeyError,IndexError):raise DataUnavailable('공개 조회 키 형식을 확인해 주세요.') from None
        if role!='anon':raise DataUnavailable('시연 DB 조회에는 공개 조회 키만 사용할 수 있어요.')
    headers={'apikey':key,'Content-Type':'application/json'}
    if key.startswith('eyJ'):headers['Authorization']='Bearer '+key
    try:
        with httpx.Client(timeout=18,follow_redirects=False) as client:
            response=client.post(url+RPC,headers=headers,json=dict(p_employee_id=SCENARIOS[query.scenario][0],p_month=query.period+'-01'))
        if response.status_code!=200:raise DataUnavailable('급여·근태 DB에 연결하지 못했어요. 연결 상태를 확인한 뒤 다시 조회해 주세요.')
        raw=response.json()
    except (httpx.HTTPError,ValueError):raise DataUnavailable('급여·근태 DB 조회가 지연되고 있어요. 다시 조회해 주세요.') from None
    return raw


def checked_rows(raw,query):
    if not isinstance(raw,dict) or set(raw)!=set(TABLES):raise DataUnavailable('시연 데이터 구조가 연결 계약과 일치하지 않아요.')
    for table in TABLES:
        rows=raw[table]
        if not isinstance(rows,list) or len(rows)>200:raise DataUnavailable('시연 데이터 범위를 확인해야 해요.')
        for row in rows:
            if row.get('tenant_id')!=TENANT or row.get('is_synthetic') is not True or row.get('dataset_version')!=VERSION or row.get('employee_id')!=SCENARIOS[query.scenario][0]:
                raise DataUnavailable('회사·시연 여부·직원 범위가 맞지 않아 데이터를 사용하지 않았어요.')
    if len(raw['employees'])!=1 or not raw['employees'][0]['active']:raise DataUnavailable('선택한 시연 직원의 재직 정보를 확인하지 못했어요.')
    if any(len(raw[table])>1 for table in ['payroll_periods','attendance_periods']):raise DataUnavailable('동일 기준월의 데이터가 여러 건이어서 확인이 필요해요.')


def check_standard_work(employee, parameters):
    if employee['standard_day_minutes']!=parameters['standard_day_hours']*60 or employee['standard_week_minutes']!=parameters['standard_week_hours']*60:
        raise DataUnavailable('이 직원은 현재 계산기의 1일8시간·주40시간 범위와 달라 별도 검토가 필요해요.')


def confirmed_ordinary_wage(raw):
    payroll=raw['payroll_periods'][0] if raw['payroll_periods'] else {}
    items=raw['payroll_items']
    if (payroll.get('status')=='basis_verified' and payroll.get('ordinary_wage_confirmed') and payroll.get('items_complete')
        and items and all(type(row['amount_krw']) is int and row['amount_krw']>=0 and row['ordinary_wage_included'] is not None for row in items)):
        return sum(row['amount_krw'] for row in items if row['ordinary_wage_included'])
    return None


def prepare(query:DataQuery,raw,today=None):
    from .calculation_rules import load as rule_policy
    rule_parameters=rule_policy()['parameters']
    standard_minutes=rule_parameters['standard_day_hours']*60
    today=today or datetime.now(timezone(timedelta(hours=9))).date()
    if query.period>today.strftime('%Y-%m'):raise DataUnavailable('아직 도래하지 않은 임금 기준월은 DB에서 계산하지 않아요.')
    checked_rows(raw,query)
    year,month=map(int,query.period.split('-'));as_of=min(today,date(year,month,calendar.monthrange(year,month)[1]))
    if query.work_dates and any(day>as_of for day in query.work_dates):raise DataUnavailable('아직 근무하지 않은 미래 날짜는 DB에서 계산하지 않아요.')
    employee=raw['employees'][0];warnings=[]
    check_standard_work(employee,rule_parameters)
    items=raw['payroll_items'];confirmed_wage=confirmed_ordinary_wage(raw)
    wage=str(confirmed_wage) if confirmed_wage is not None else None
    if wage is None and (query.kind=='work' or query.include_cash):warnings.append('통상임금 산정 항목이 미확인 또는 미승인 상태여서 합계를 추정하지 않았어요. 확인한 월 통상임금만 직접 입력해 주세요.')
    base=dict(kind=query.kind,as_of=str(as_of),monthly_ordinary_wage=wage if query.kind=='work' or query.include_cash else None,
              ordinary_wage_confirmed=wage is not None and (query.kind=='work' or query.include_cash))
    coverage=raw['attendance_periods'][0] if raw['attendance_periods'] else {}
    through=min(as_of,date.fromisoformat(coverage['complete_through'])) if coverage else as_of
    attendance={row['worked_on']:row for row in raw['attendance_records'] if row['worked_on']<=str(as_of)}
    schedules={row['worked_on']:row for row in raw['work_schedules'] if row['worked_on']<=str(as_of)}
    ledger=[row for row in raw['leave_ledger'] if row['effective_date']<=str(as_of)<=row['expires_at'] and row['approval_status']=='approved']
    ledger_period=None
    if query.kind=='work':
        dates=sorted(str(day) for day in query.work_dates) if query.work_dates else sorted(set(attendance)|set(schedules))
        if not dates:raise DataUnavailable('해당 기준월의 근무 내역이 없어요. 근무일을 지정하거나 직접 입력으로 계산해 주세요.')
        rows=[]
        for day in dates:
            record=attendance.get(day,{})
            schedule=schedules.get(day,{})
            approved=record.get('approval_status')=='approved'
            rows.append(dict(worked_on=day,day_type=schedule.get('day_type') if schedule.get('approval_status')=='approved' else None,
                actual_minutes=record.get('actual_minutes') if approved else None,
                overtime_minutes=record.get('overtime_minutes') if approved else None,
                night_minutes=record.get('night_minutes') if approved else None))
            if record and not approved:warnings.append(day+' 근태가 승인 전이어서 인정시간을 자동으로 가져오지 않았어요.')
        base.update(wage_reference_month=query.period,week_start_weekday=employee.get('week_start_weekday'),days=rows)
        values=calculation_form.WorkForm(**base).model_dump(mode='json')
        if not query.work_dates and through<as_of:warnings.append(f'근태는 {through.isoformat()}까지 마감된 조회 내역입니다. 이후 내역과 실제 지급액을 포함한 월 전체 정산은 아닙니다.')
    else:
        batches={row['grant_batch_id'] for row in ledger}
        grant=used=None
        if len(batches)==1 and any(row['event_type']=='grant' for row in ledger):
            grant=str(Decimal(sum(row['quantity_minutes'] for row in ledger if row['event_type']=='grant'))/standard_minutes)
            used=str(Decimal(sum(row['quantity_minutes']*(1 if row['event_type']=='use' else -1 if row['event_type']=='cancel_use' else 0) for row in ledger))/60)
            ledger_period=dict(start=min(row['effective_date'] for row in ledger if row['event_type']=='grant'),end=max(row['expires_at'] for row in ledger))
        else:warnings.append('유효한 한 부여분의 연차 원장을 특정하지 못해 부여·사용 합계를 자동으로 정하지 않았어요.')
        base.update(mode='manual',granted_days=grant,used_hours=used,hire_date=None,attendance='unknown',full_attendance_months=None,wants_cash=query.include_cash)
        values=calculation_form.LeaveForm(**base).model_dump(mode='json')
    canonical={table:sorted(rows,key=lambda row:json.dumps(row,sort_keys=True,ensure_ascii=False)) for table,rows in raw.items()}
    encoded=json.dumps(dict(query=query.model_dump(mode='json'),as_of=str(as_of),data=canonical),sort_keys=True,separators=(',',':'),ensure_ascii=False)
    return dict(form_values=values,query=query.model_dump(mode='json'),snapshot_id=hashlib.sha256(encoded.encode()).hexdigest(),
        provider='SUPABASE_SYNTHETIC',synthetic=True,employee_label=employee['display_label'],dataset_version=VERSION,
        fetched_at=datetime.now(timezone(timedelta(hours=9))).isoformat(),through=str(through),warnings=warnings,
        payroll_components=[dict(label=row['item_label'],amount_krw=row['amount_krw'],included=row['ordinary_wage_included']) for row in items],
        record_counts={table:len(rows) for table,rows in raw.items()},ledger_period=ledger_period,
        notice='실제 Supabase DB에서 조회한 실무형 시연 데이터입니다. 실제 직원 급여·근태 원본이 아닙니다.')


def fields(values):
    result={key:value for key,value in values.items() if key not in ['kind','days','hourly_ordinary_wage']}
    for index,row in enumerate(values.get('days',[])):
        result.update({f'days.{index}.{key}':value for key,value in row.items()})
    return result


def get_path(values,path):
    node=values
    for part in path.split('.'):node=node[int(part)] if isinstance(node,list) else node.get(part)
    return node


def put_path(values,path,value):
    parts=path.split('.');node=values
    for part in parts[:-1]:node=node[int(part)] if isinstance(node,list) else node[part]
    if isinstance(node,list):node[int(parts[-1])]=value
    else:node[parts[-1]]=value


def editable_paths(snapshot):
    values=snapshot['form_values'];result=[]
    for path,value in fields(values).items():
        if path in ['hire_date','attendance','full_attendance_months','mode','wants_cash']:continue
        if path=='monthly_ordinary_wage' and values['kind']=='leave' and not values['wants_cash']:continue
        if path=='ordinary_wage_confirmed':
            if values['monthly_ordinary_wage'] is None and (values['kind']=='work' or values['wants_cash']):result.append(path)
        elif value is None:result.append(path)
    return result


def merge(snapshot,candidate):
    result=deepcopy(snapshot['form_values'])
    if candidate is None:return result
    if hasattr(candidate,'model_dump'):candidate=candidate.model_dump(mode='json')
    if candidate.get('kind')!=result['kind']:raise DataUnavailable('DB 조회와 계산 종류가 일치하지 않아요.')
    # Row identity comes from the query, never from a client-supplied row index.
    rows={row.get('worked_on'):row for row in candidate.get('days',[])}
    for path in editable_paths(snapshot):
        if path.startswith('days.'):
            _,index,key=path.split('.');day=result['days'][int(index)]['worked_on']
            value=rows.get(day,{}).get(key)
        else:value=candidate.get(path)
        if value is not None:put_path(result,path,value)
    return result


def describe(snapshot,values,previous_revision=None):
    paths=editable_paths(snapshot)
    labels={'monthly_ordinary_wage':'월 통상임금','ordinary_wage_confirmed':'통상임금 확인','week_start_weekday':'주 기산 요일',
        'granted_days':'부여 연차','used_hours':'사용 연차시간','day_type':'근무 구분','actual_minutes':'실제 총근무시간','overtime_minutes':'인정 연장시간','night_minutes':'야간근무시간'}
    editable=[]
    for path in paths:
        key=path.split('.')[-1];label=labels.get(key,key)
        if path.startswith('days.'):label=values['days'][int(path.split('.')[1])]['worked_on']+' '+label
        editable.append(dict(path=path,label=label,type='boolean' if key=='ordinary_wage_confirmed' else 'minutes' if key.endswith('_minutes') else 'weekday' if key=='week_start_weekday' else 'day_type' if key=='day_type' else 'number',maximum=480 if key=='night_minutes' else 1440))
    missing=[field for field in editable if get_path(values,field['path']) is None or (field['path']=='ordinary_wage_confirmed' and not get_path(values,field['path']))]
    return {**{key:value for key,value in snapshot.items() if key!='form_values'},'editable_fields':editable,'missing_fields':missing,
        'changed':bool(previous_revision and previous_revision!=snapshot['snapshot_id']),
        'db_value_count':len(fields(snapshot['form_values']))-len(paths),'manual_value_count':len(editable)-len(missing)}
