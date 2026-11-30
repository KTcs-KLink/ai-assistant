"""Owner-bound what-if leave plans over the already supported demo calendar."""
import base64
from calendar import monthrange
from dataclasses import replace
from datetime import date, timedelta
import hashlib
import hmac
import json
import re
import secrets
import time

from fastapi import HTTPException

from . import hr_employee_work as work, hr_lifecycle, hr_leave_workflow
from . import hr_work_store as store


_KEY = secrets.token_bytes(32)
KNOWN_MONTHS = {'2026-11', '2026-12'}
NOTICE = '본인 시연 원장과 근무표로 비교합니다. 회사 시스템·팀 인원·실제 공휴일 전체를 조회한 결과가 아닙니다.'


def owner_key(context):
    return hashlib.sha256(context.identity['id'].encode()).hexdigest()


def sign(payload):
    body = base64.urlsafe_b64encode(store.encode(payload).encode()).decode().rstrip('=')
    return body+'.'+hmac.new(_KEY, body.encode(), hashlib.sha256).hexdigest()


def decode(context, token):
    try:
        body, signature = token.split('.')
        if not hmac.compare_digest(signature, hmac.new(_KEY, body.encode(), hashlib.sha256).hexdigest()):
            raise ValueError()
        payload = json.loads(base64.urlsafe_b64decode(body+'='*(-len(body)%4)))
        if payload['owner'] != owner_key(context):
            raise HTTPException(403, '로그인한 본인의 휴가 계획만 선택할 수 있어요.')
        if payload['expires'] < time.time():
            raise HTTPException(409, '계획 확인 시간이 지나 다시 비교해 주세요.')
        return payload
    except HTTPException:
        raise
    except (ValueError, KeyError, TypeError):
        raise HTTPException(422, '선택한 휴가 계획을 확인하지 못했어요. 다시 비교해 주세요.') from None


def generate(context, month, budget, conn=None):
    if conn is None:
        with store.connection() as reader:
            return generate(context, month, budget, reader)
    base = dict(month=month, leave_days=budget, options=[], plan_token='', notice=NOTICE,
                synthetic=True, external_system_connected=False)
    if month not in KNOWN_MONTHS:
        return dict(base, status='needs_review', text='이 달의 근무표는 연결 전입니다. 확인되지 않은 휴무일을 추정하지 않았어요.')
    year, number = map(int, month.split('-'))
    first, last = max(date(year, number, 1), context.as_of), date(year, number, monthrange(year, number)[1])
    if first > last:
        return dict(base, status='needs_review', text='지난 기간의 신규 휴가 계획은 만들지 않습니다.')
    try:
        current = context.leave_balance(context.as_of.strftime('%Y-%m'), conn)
    except work.calculation_data.DataUnavailable as error:
        return dict(base,status='needs_review',text=str(error))
    if not current['totals']:
        return dict(base, status='needs_review', text='유효한 본인 연차 잔여량을 먼저 확인해 주세요.')
    planned = work.schedules(replace(context, period=month), conn)
    dates = [first+timedelta(days=n) for n in range((last-first).days+1)]
    if any(str(day) not in planned for day in dates):
        return dict(base, status='needs_review', text='계획에 필요한 근무표 일부가 미확인입니다.')
    requests = work.active_leave(context, conn, '')
    calendar = context.records('calendar',conn=conn)
    trips = [row for row in context.records('trips',conn=conn) if row['status']=='승인']
    lifecycle = hr_lifecycle.ledger(context,conn)
    fingerprint = hashlib.sha256(store.encode(dict(balance=current, schedules=planned, requests=requests,
                                                  calendar=calendar, trips=trips, lifecycle=lifecycle)).encode()).hexdigest()
    working = {day: planned[str(day)]['day_type'] != 'off' for day in dates}
    blocked = set()
    intervals = [row for row in calendar if row.get('blocks',True)
                 and row.get('source') not in {'LEAVE_APPROVAL','ABSENCE_APPROVAL'}]+trips+requests
    intervals += [dict(start=row['start'],end=hr_lifecycle.effective_end(row)) for row in lifecycle.get('absences',[])]
    resignation = lifecycle.get('resignation')
    for day in dates:
        if any(row['start'] <= str(day) <= row['end'] for row in intervals) or (resignation and resignation['day'] <= str(day)):
            blocked.add(day)
    candidates = {}
    for start_index in range(len(dates)):
        for end_index in range(start_index, min(len(dates), start_index+16)):
            period = dates[start_index:end_index+1]
            used = [day for day in period if working[day]]
            if len(used) != budget or any(day in blocked for day in period):
                continue
            key = tuple(map(str,used))
            if key in candidates and candidates[key]['rest_days'] >= len(period):
                continue
            candidates[key] = dict(start=str(used[0]), end=str(used[-1]),
                                   rest_start=str(period[0]), rest_end=str(period[-1]), rest_days=len(period),
                                   leave_days=budget, days=[dict(date=str(day), kind='leave' if working[day] else 'off') for day in period])
    ordered = sorted(candidates.values(), key=lambda row: (-row['rest_days'],row['rest_start']))
    options = []
    for candidate in ordered:
        state, _, _, allocation = work.leave_assessment(context, date.fromisoformat(candidate['start']),
                                                         date.fromisoformat(candidate['end']), conn)
        if state != '시연 조건 충족' or sum(part[3] for part in allocation) != budget*current['totals']['standard_day_minutes']:
            continue
        # Keep genuinely different alternatives rather than showing the same plan shifted by one off-day.
        if any(abs((date.fromisoformat(candidate['rest_start'])-date.fromisoformat(row['rest_start'])).days)<3 for row in options):
            continue
        candidate['id'] = hashlib.sha256(store.encode(candidate).encode()).hexdigest()[:12]
        candidate['debit_minutes'] = sum(part[3] for part in allocation)
        candidate['remaining_after_minutes'] = current['totals']['remaining_minutes']-candidate['debit_minutes']
        options.append(candidate)
        if len(options) == 3:
            break
    token = sign(dict(owner=owner_key(context), month=month, budget=budget, fingerprint=fingerprint,
                      expires=int(time.time())+900)) if options else ''
    return dict(base, status='ready' if options else 'no_match', options=options, plan_token=token,
                before_minutes=current['totals']['remaining_minutes'],
                standard_day_minutes=current['totals']['standard_day_minutes'],
                text='확인된 일정과 잔여량으로 연속 휴식 후보를 비교했어요.' if options else
                     '이 조건에 맞는 후보가 없습니다. 일수를 줄이거나 다른 달을 선택해 주세요.',
                fingerprint=fingerprint)


def reply(context, month, budget):
    plan = generate(context, month, budget)
    return work.answer('나의 휴가 플래너', plan['text'], planner=plan,
                       sources=[work.basis(work.DB+' · 승인 연차·근무표·일정·신청 기록'),
                                *hr_leave_workflow.references('연차','leave_request')])


def from_question(context):
    match = re.search(r'(?:연차|휴가)(?:를|는|은|가|도)?\s*(\d{1,2})\s*일|(?<!\d)(\d{1,2})\s*일(?:의|만|로|을|짜리)?\s*(?:연차|휴가)',context.question)
    budget = int(next(value for value in match.groups() if value)) if match else None
    month = context.period
    if re.search(r'다음\s*달',context.question) and not re.search(r'\d+\s*월',context.question):
        next_month = context.as_of.replace(day=28)+timedelta(days=4)
        month = next_month.strftime('%Y-%m')
    if budget is not None and not 1 <= budget <= 5:
        raise HTTPException(422, '비교할 연차는 1~5일로 입력해 주세요.')
    if budget is None:
        plan = dict(status='input_required', month=month, leave_days=None, options=[], plan_token='',
                    notice=NOTICE, text='대상 월과 비교할 연차 일수를 선택해 주세요.', synthetic=True, external_system_connected=False)
        return work.answer('나의 휴가 플래너',plan['text'],planner=plan)
    return reply(context,month,budget)


def draft(context, token, option_id):
    payload = decode(context, token)
    current = generate(context, payload['month'], payload['budget'])
    if current.get('fingerprint') != payload['fingerprint']:
        raise HTTPException(409, '잔여량이나 일정이 바뀌었어요. 최신 기록으로 계획을 다시 비교해 주세요.')
    option = next((row for row in current['options'] if row['id'] == option_id), None)
    if not option:
        raise HTTPException(422, '현재 선택할 수 있는 계획이 아닙니다. 다시 비교해 주세요.')
    prepared = store.bound_draft(context.identity, store.make_draft('leave_request',dict(
        leave_kind='연차',leave_unit='종일',start=option['start'],end=option['end'])))
    return work.answer('선택한 휴가 계획 신청서',
                       f"연차 {option['leave_days']}일로 {option['rest_days']}일의 연속 휴식 후보를 선택했어요. "
                       '신청 사유를 입력하고 내용을 확인하면 기존 시연 결재로 이어집니다. '+NOTICE,
                       draft=prepared, sources=[work.basis(work.DB+' · 선택 시점의 일정·잔여량 재검증'),
                                               *hr_leave_workflow.references('연차','leave_request')])
