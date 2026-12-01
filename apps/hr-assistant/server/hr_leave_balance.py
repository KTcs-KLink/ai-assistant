"""Read approved leave ledger balances; no LLM, payroll calculation or confirmation."""
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
import calendar
import hashlib
import json
import re
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator
from pydantic_core import PydanticCustomError
from . import calculation_data, hr_preflight
from .hr_policy import StrictModel


def is_lookup(question):
    balance=re.search(r'잔여|잔량|남은|남았|남아|보유|며칠\s*(?:남|있)',question)
    if not re.search(r'연차|연가',question):
        if not balance or not re.search(r'휴가|쉴\s*수\s*있는\s*(?:날|일수)',question):return False
        if re.search(r'병가|경조|공가|대체휴가|출산|육아|휴직|공휴일|주말|휴무',question):return False
    if re.search(r'계산|환산|수당|보상금|발생|부여|입사|출근율|가정|만약|쓰면|사용하면|수정|바꿔|변경|입력|규정|조건|기준|방법|절차|이월|소멸|기한',question):return False
    if re.search(r'\d+\s*(?:개|시간)|(?:연차|연가|사용|쓴|받은).{0,10}\d+\s*일|\d+\s*일\s*(?:사용|썼|받)',question):return False
    return bool(balance or re.search(r'몇\s*(?:개|일|시간)|조회',question))


class Query(StrictModel):
    question: str=Field(min_length=2,max_length=500)
    data_query: calculation_data.DataQuery

    @field_validator('question')
    @classmethod
    def safe_question(cls,value):
        decision=hr_preflight.blocked(value)
        if decision:raise PydanticCustomError('hr_guardrail',decision.text,{'rule_id':decision.rule_id})
        if not is_lookup(value):raise ValueError('잔여 연차 조회 질문을 입력해 주세요.')
        return value

    @model_validator(mode='after')
    def leave_only(self):
        if self.data_query.kind!='leave' or self.data_query.include_cash or self.data_query.work_dates:
            raise ValueError('잔여 연차 조회에는 연차 원장 조회 조건만 사용할 수 있어요.')
        return self


def days_text(minutes,day_minutes):
    return format(Decimal(minutes)/Decimal(day_minutes),'.4f').rstrip('0').rstrip('.')


def summarize(query,raw,today=None):
    calculation_data.checked_rows(raw,query)
    today=today or datetime.now(ZoneInfo('Asia/Seoul')).date()
    year,month=map(int,query.period.split('-'))
    if query.period>today.strftime('%Y-%m'):raise calculation_data.DataUnavailable('미래 기준월의 연차 잔여 내역은 조회할 수 없어요.')
    as_of=min(today,date(year,month,calendar.monthrange(year,month)[1]))
    employee=raw['employees'][0]
    day_minutes=employee.get('standard_day_minutes')
    if type(day_minutes) is not int or not 0<day_minutes<=1440:
        raise calculation_data.DataUnavailable('직원의 1일 연차 차감시간을 확인하지 못했어요.')
    entries=[];excluded=dict(pending=0,future=0,expired=0);seen=set()
    for row in raw['leave_ledger']:
        key=row.get('entry_id');quantity=row.get('quantity_minutes')
        if not isinstance(key,str) or not key or key in seen or type(quantity) is not int or quantity<0:
            raise calculation_data.DataUnavailable('연차 원장의 중복·수량을 확인해야 해요.')
        seen.add(key)
        try:effective=date.fromisoformat(row['effective_date']);expires=date.fromisoformat(row['expires_at'])
        except (KeyError,TypeError,ValueError):raise calculation_data.DataUnavailable('연차 원장의 적용 기간을 확인해야 해요.') from None
        if effective>expires or row.get('event_type') not in {'grant','use','cancel_use'} or row.get('approval_status') not in {'approved','pending'} or not row.get('grant_batch_id'):
            raise calculation_data.DataUnavailable('연차 원장의 상태와 부여분 연결을 확인해야 해요.')
        if row['approval_status']!='approved':excluded['pending']+=1;continue
        if effective>as_of:excluded['future']+=1;continue
        if expires<as_of:excluded['expired']+=1;continue
        entries.append({key:row[key] for key in ('entry_id','grant_batch_id','event_type','quantity_minutes','effective_date','expires_at','source_revision')})
    entries.sort(key=lambda row:(row['effective_date'],row['entry_id']))
    payload=dict(query=query.model_dump(mode='json'),as_of=str(as_of),day_minutes=day_minutes,entries=entries,excluded=excluded)
    base=dict(kind='leave_balance',provider='SUPABASE_SYNTHETIC',synthetic=True,llm_calls=0,
        employee_label=employee['display_label'],as_of=str(as_of),dataset_version=calculation_data.VERSION,
        entries=entries,excluded=excluded,snapshot_id=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest())
    batches=defaultdict(list)
    for row in entries:batches[row['grant_batch_id']].append(row)
    if not batches or any(not any(row['event_type']=='grant' for row in rows) for rows in batches.values()):
        return dict(**base,status='unavailable',totals=None,text='DB에서 유효한 연차 부여 내역을 확인하지 못해 잔여 연차는 미확인입니다.')
    granted=used=0
    for rows in batches.values():
        grant=sum(row['quantity_minutes'] for row in rows if row['event_type']=='grant')
        usage=sum(row['quantity_minutes']*(1 if row['event_type']=='use' else -1 if row['event_type']=='cancel_use' else 0) for row in rows)
        if usage<0 or usage>grant:raise calculation_data.DataUnavailable('연차 사용·취소 내역이 부여량과 맞지 않아 잔여일수를 확정하지 않았어요.')
        granted+=grant;used+=usage
    remaining=granted-used
    return dict(**base,status='found',text=f'남은 연차는 {days_text(remaining,day_minutes)}일입니다.',
        totals=dict(granted_minutes=granted,used_minutes=used,remaining_minutes=remaining,standard_day_minutes=day_minutes))


def lookup(payload,fetcher=None):
    today=datetime.now(ZoneInfo('Asia/Seoul')).date()
    if payload.data_query.period>today.strftime('%Y-%m'):
        raise calculation_data.DataUnavailable('미래 기준월의 연차 잔여 내역은 조회할 수 없어요.')
    return summarize(payload.data_query,(fetcher or calculation_data.fetch)(payload.data_query),today)
