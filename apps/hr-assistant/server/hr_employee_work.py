"""Deterministic business tools for the employee's own local demo records."""
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from fractions import Fraction
import json
import re
import unicodedata
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import ValidationError

from . import calculation_chat, calculation_data, calculation_rules, hr_identity, hr_leave_balance, work_allowance
from . import hr_demo_cases, hr_attendance, hr_leave_sources, hr_profile_changes
from . import hr_work_catalog as catalog
from . import hr_work_store as store


KST = ZoneInfo('Asia/Seoul')
DATE_MENTION = re.compile(r'(?<![\d./-])(?:(20\d{2})\s*[-./년]\s*)?(\d{1,2})\s*(?:[-./]|월\s*)\s*(\d{1,2})(?:일|\b|(?=에|으?로|부터|까지|은|는))')
DATE_FORM = re.compile(r'20\d{2}-\d{2}-\d{2}\Z')
LEAVE_DATE = re.compile(
    rf'(?:{DATE_MENTION.pattern}(?:\s*(?:부터|[~∼–])\s*(\d{{1,2}})\s*일)?'
    r'|(?<![가-힣])(?:(이번|다음)\s*주\s*([월화수목금토일])요일|(오늘|내일|모레|어제)))'
    r'(?:부터|까지|에서|에|은|는)?'
)
LEAVE_REASON = re.compile(r'(?:^|[\s,.!?])(?:신청\s*)?(?:사유|이유)(?:\s*[:：=]\s*|\s*[은는이가를]?\s+)([^,.;!?\n]+)')
LEAVE_REASON_END = re.compile(r'\s*(?:으?로\s*(?:바꿔|변경|수정|적어|넣어).*$|이야|입니다|이에요|예요|이요)$')
LEAVE_REASON_BEFORE_ACTION = re.compile(
    r'(?:^|[,.!?\n])\s*(.+?)\s*(?:때문에|(?:이|가)\s*있어서|으?로)\s*(?:하루\s*)?(?=연차|연가|유급\s*휴가)'
)
FORM_SECRET = re.compile(r'\b\d{6}[- ]?[1-8]\d{6}\b|sk-[A-Za-z0-9_-]{12,}|(?:비밀번호|인증\s*토큰|api[_ -]?key)\s*[:=]\s*\S+', re.I)
LEAVE_TYPES = ('연차', '병가', '공가', '경조휴가', '출산휴가', '기타 휴가')
CHECKED_LEAVE_TYPES = {'병가', '공가', '경조휴가'}
DB = '본인 시연 DB'


def today():
    return datetime.now(KST).date()


def duration(minutes):
    return '미확인' if minutes is None else f'{minutes // 60}시간 {minutes % 60:02d}분'


def won(value):
    return '미확인' if value is None else f'{value:,}원'


def grid(title, columns, rows):
    return dict(title=title, columns=list(columns), rows=[[str(value) if value is not None else '미확인' for value in row] for row in rows])


def basis(title, path=None):
    return dict(title=title, path=path)


def answer(title, text, *, tables=(), sources=(), **extra):
    return dict(kind='employee_work', title=title, text=text, tables=list(tables), sources=list(sources),
                synthetic=True, access_scope='SELF', **extra)


def date_mentions(question, as_of):
    result = []
    for year, month, day in DATE_MENTION.findall(question):
        try:
            result.append(date(int(year or as_of.year), int(month), int(day)))
        except ValueError:
            raise HTTPException(422, '일정 날짜를 확인해 주세요. 예를 들어 2026-11-25로 입력해 주세요.') from None
    if not result:
        for word, offset in (('모레', 2), ('내일', 1), ('오늘', 0), ('어제', -1)):
            if word in question:
                result.append(as_of + timedelta(days=offset))
                break
    return result[:2]


@dataclass
class WorkContext:
    session: dict
    identity: dict
    question: str
    period: str
    as_of: date = field(default_factory=today)
    snapshots: dict = field(default_factory=dict)

    def records(self, kind, *, conn=None, default=None):
        return store.records(self.identity, kind, conn=conn, default=default)

    def raw(self, period=None, conn=None):
        period = period or self.period
        if period not in self.snapshots:
            query = hr_identity.own_query(self.session, period=period)
            self.snapshots[period] = hr_identity.fetch(self.session, query, connection=conn)
        return self.snapshots[period]

    def leave_balance(self, period=None, conn=None):
        query = hr_identity.own_query(self.session, period=period or self.period)
        return hr_leave_balance.summarize(query, self.raw(query.period,conn), self.as_of)


def schedules(context, conn=None):
    rows = {row['worked_on']: row for row in context.records('planned_schedules', conn=conn, default=[])
            if row['worked_on'].startswith(context.period)}
    try:
        approved = context.raw(conn=conn)['work_schedules']
    except hr_identity.PersonalPeriodMissing:
        approved = []
    rows.update((row['worked_on'], row) for row in approved if row['approval_status'] == 'approved')
    return hr_attendance.apply_shift_changes(rows, context.records('attendance_shift_changes', conn=conn, default=[]), context.period)


def scheduled_dates(context, days, conn, cache):
    result = {}
    for day in days:
        period = day.strftime('%Y-%m')
        if period not in cache:
            cache[period] = schedules(replace(context, period=period), conn)
        result[day] = cache[period].get(day.isoformat())
    return result


def clock_time(value):
    return datetime.fromisoformat(value).strftime('%m-%d %H:%M') if value else '미확인'


def show_schedule(context):
    rows = [row for _, row in sorted(schedules(context).items()) if row['day_type'] != 'off']
    leave = [row for entries in context.records('leave_attendance', default={}).values() for row in entries
             if row['day'].startswith(context.period)]
    leave_tables = [grid('휴가 근태 반영 내역', ('사용일', '사용 구분', '승인 휴가시간'),
                         [(row['day'], row['unit'], duration(row['minutes'])) for row in sorted(leave,key=lambda r:r['day'])])] if leave else []
    return answer('근무제도·근무표', f'{context.period} 본인 근무표에서 확인한 근무일은 {len(rows)}일입니다.',
                  tables=[grid('근무표', ('근무일', '구분', '예정 출근', '예정 퇴근', '휴게'),
                               [(row['worked_on'], '휴일 근무' if row['day_type']=='holiday' else '통상근무',
                                 clock_time(row['planned_start']), clock_time(row['planned_end']), duration(row['break_minutes'])) for row in rows]), *leave_tables],
                  sources=[basis(DB + ' · 승인 근무표와 보조 시연 일정')])


def attendance(context, conn=None):
    return hr_attendance.analyze(context, conn)


def attendance_adjustment(context, values, conn=None):
    return hr_attendance.adjustment(context, values, conn)


def attendance_range(context, rows):
    days = date_mentions(context.question, context.as_of)
    if days:
        if days[0] > days[-1] or any(day.strftime('%Y-%m') != context.period for day in days):
            raise HTTPException(422, '조회 날짜는 같은 월의 시작일과 종료일 순서로 입력해 주세요.')
        return [row for row in rows if days[0].isoformat() <= row['day'] <= days[-1].isoformat()]
    if re.search(r'(?:이번|지난)\s*주', context.question):
        monday = context.as_of - timedelta(days=context.as_of.weekday() + (7 if '지난' in context.question else 0))
        return [row for row in rows if monday.isoformat() <= row['day'] < (monday+timedelta(days=7)).isoformat()]
    return rows


def work_time(context, flags_only=False, with_draft=False):
    if not flags_only and not with_draft and (supplied := hr_attendance.supplied_calculation(context)):
        return supplied
    data, closed = attendance(context)
    rows = attendance_range(context, data)
    flagged = [row for row in rows if row['flags']]
    missing = [row for row in flagged if not row['start'] or not row['end']]
    total = sum(row['minutes'] for row in rows if row['confirmed'])
    unconfirmed = sum(row['minutes'] or 0 for row in rows if not row['confirmed'])
    summary = []
    if rows:
        if any(row['confirmed'] for row in rows):
            summary.append(f'마감 실근로 합계 {duration(total)}')
        if any(not row['confirmed'] and row['minutes'] is not None for row in rows):
            summary.append(f'미마감 관측 합계 {duration(unconfirmed)}')
    text = f'{context.period} 근태 확인 대상은 {len(rows)}일이며, 확인할 기록이 {len(flagged)}건 있습니다.'
    if summary and not flags_only:
        text += ' ' + ' · '.join(summary) + '.'
    unknown = sum(row['minutes'] is None for row in rows)
    if rows:
        text += (f' 조회 범위 {rows[0]["day"]} ~ {rows[-1]["day"]}, 시간 미확인 {unknown}일입니다. '
                 '실근로는 출퇴근 간격에서 휴게시간을 뺀 값이며, 미확인 시간은 합계에서 제외했어요. '
                 '이상 표시는 확인 후보이며 지각·결근·법 위반을 확정하지 않습니다.')
        if re.search(r'(?:이번|지난)\s*주|주별', context.question):
            text += ' 주별 집계는 조회한 월의 기록만 포함해요. 월 경계의 나머지 날짜는 해당 월을 따로 확인해 주세요.'
    if not rows:
        text = '요청한 날짜에 조회 가능한 근태 기록이 없어요.'
    selected = flagged if flags_only else rows
    tables = [grid('근태 확인표', ('근무일', '출근', '퇴근', '실근로', '기록 출처', '휴게', '확인 사항'),
                   [(row['day'], clock_time(row['start']), clock_time(row['end']), duration(row['minutes']), row['authority'],
                     duration(row['break_minutes']) if type(row['break_minutes']) is int and row['break_minutes'] >= 0 else '미확인',
                     ' · '.join(row['flags']) or '특이사항 없음') for row in selected])]
    chart = []
    if not flags_only and rows:
        weeks = {}
        for row in rows:
            day = date.fromisoformat(row['day'])
            monday = (day-timedelta(days=day.weekday())).isoformat()
            bucket = weeks.setdefault(monday, [0, 0, 0, 0])
            if row['minutes'] is None:
                bucket[2] += 1
            else:
                bucket[0 if row['confirmed'] else 1] += row['minutes']
                bucket[3] += int(row['confirmed'])
        tables.insert(0, grid('주별 실근로 집계', ('주 시작일', '마감 합계', '미마감 관측 합계', '시간 미확인'),
                              [(day, duration(values[0]) if values[3] else '자료 없음',
                                duration(values[1]) if values[1] else '자료 없음', f'{values[2]}일') for day, values in weeks.items()]))
        chart = [dict(label=day, minutes=values[0], value=duration(values[0])) for day, values in weeks.items() if values[3]]
    extras = dict(chart=chart, followups=['근태 정정 절차와 관련된 규정을 알려줘'],
                  attendance_summary=dict(closed_through=closed, confirmed_minutes=total,
                      observation_minutes=unconfirmed, unknown_days=unknown, flagged_days=len(flagged)))
    if with_draft and flagged:
        row = (missing or flagged)[0]
        extras['draft'] = store.make_draft('attendance_fix', dict(day=row['day']))
        text += (f" 확인 후보 {len(flagged)}건 중 {row['day']}의 정정 신청서 초안을 준비했어요. "
                 '실제 출퇴근 시각과 신청 사유를 알려 주세요. 자정을 넘겼다면 퇴근일도 입력해 주세요.')
        extras['followups'] += [f"{candidate['day']} 근태 정정 신청서 작성해줘" for candidate in flagged if candidate is not row][:3]
    elif with_draft:
        text += ' 정정 초안을 만들 만한 누락 기록은 발견되지 않았어요.'
    return answer('근태 이상 확인' if flags_only else '근무시간·근태 분석', text, tables=tables,
                  sources=[basis(f'{DB} · 승인 근태 원장 (마감 {closed or "미확인"})'), basis('모바일 근태 시연 보조 내역')], **extras)


def mobile_records(context):
    if '모바일' not in context.question:
        raw = context.raw()
        closed = next((period['complete_through'] for period in raw['attendance_periods']
                       if period['status'] == 'closed_to_date'), None)
        schedules = {row['worked_on']: row['day_type'] for row in raw['work_schedules']
                     if row['approval_status'] == 'approved'}
        approved = {row['worked_on']: row for row in raw['attendance_records']
                    if row['approval_status'] == 'approved' and (closed is None or row['worked_on'] <= closed)}
        rows = [(day, duration(row['overtime_minutes']), duration(row['night_minutes']),
                 duration(row['actual_minutes']) if schedules.get(day) == 'holiday' else '해당 없음')
                for day, row in sorted(approved.items())]
        counted = {day: row['overtime_minutes'] for day, row in approved.items()
                   if row['overtime_minutes'] is not None}
        expected = {day for day, kind in schedules.items() if closed and day <= closed and kind != 'off'}
        missing = len((expected | approved.keys()) - counted.keys())
        if counted:
            text = f'{context.period} 승인 근태에서 확인한 연장근무 합계는 {duration(sum(counted.values()))}입니다.'
            if closed:
                text += f' {closed} 마감 기준이에요.'
            if missing:
                text += f' 시간이 미확인인 {missing}일은 합계에서 제외했어요.'
        else:
            text = f'{context.period} 승인 근태에서 확인할 수 있는 연장근무 시간이 없어요.'
        return answer('연장·야간·휴일 근무 기록', text,
                      tables=[grid('수당 근태', ('날짜', '연장', '야간', '휴일 실근무'), rows)] if rows else [],
                      sources=[basis(DB + ' · 승인 근태 원장')])
    rows = [row for row in context.records('mobile') if row['day'].startswith(context.period)]
    return answer('모바일 근태', f'인증된 본인 시연 계정의 모바일 연동 예시 기록은 {len(rows)}건입니다.',
                  tables=[grid('모바일 관측 기록', ('날짜','출근','퇴근','휴게'),
                               [(row['day'],row['start'],row['end'],duration(row['break_minutes'])) for row in rows])],
                  sources=[basis(DB + ' · 모바일 연동 시연 자료')])


def mobile_sync(context):
    """Import this user's provider observations without changing the approved ledger."""
    feed = context.records('mobile_feed',default=context.records('mobile'))
    valid = []
    for row in feed:
        if not DATE_FORM.fullmatch(row.get('day','')) or not row['day'].startswith(context.period):
            continue
        try:
            date.fromisoformat(row['day'])
        except ValueError:
            continue
        if type(row.get('break_minutes')) is not int or not 0<=row['break_minutes']<=1440:
            continue
        if any(value and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',value) for value in (row.get('start'),row.get('end'))):
            continue
        valid.append({key:row.get(key) for key in ('day','start','end','break_minutes')})
    with store.connection(write=True) as conn:
        current = {row['day']:row for row in context.records('mobile',conn=conn)}
        changed = sum(current.get(row['day'])!=row for row in valid)
        current.update({row['day']:row for row in valid})
        store.save_record(conn,context.identity['id'],'mobile',list(current.values()))
        store.save_record(conn,context.identity['id'],'mobile_sync',
                          dict(provider='LOCAL_DEMO_MOBILE',period=context.period,imported=len(valid),changed=changed))
    return answer('모바일 근태 동기화',
        f'{context.period} 본인 모바일 시연 기록 {len(valid)}건을 확인했고 {changed}건을 갱신했어요.',
        tables=[grid('동기화 결과',('날짜','출근','퇴근'),[(r['day'],r['start'] or '미확인',r['end'] or '미확인') for r in valid])],
        sources=[basis(DB+' · 로컬 모바일 시연 Provider')],followups=['이번 달 근태 누락 확인해줘'])


def payroll(context):
    raw = context.raw()
    items = raw['payroll_items']
    period = next((row for row in context.records('pay_statements') if row['period']==context.period), None)
    total = sum(item['amount_krw'] for item in items) if items and raw['payroll_periods'] and raw['payroll_periods'][0]['items_complete'] else None
    records = [(item['item_label'], won(item['amount_krw']),
                '월 통상임금 포함 기준 항목' if item['ordinary_wage_included'] is True else
                '월 통상임금 제외 항목' if item['ordinary_wage_included'] is False else '포함 여부 미확인') for item in items]
    if period:
        records.extend([('지급 항목 합계', won(total), period['status']), ('세금 공제', won(period['tax']), '시연 공제 기록'),
                        ('사회보험 공제', won(period['social']), '시연 공제 기록'), ('실수령액', won(period['net']), period['status'])])
    return answer('급여명세서', f'{context.period} 본인 급여 항목을 조회했어요. 실수령액은 {won(period["net"] if period else None)}입니다.',
                  tables=[grid('지급·공제 항목', ('항목', '금액', '설명'), records)], sources=[basis(DB + ' · 급여 원장 및 시연 정산 내역')])


def rule_links(rules):
    return [basis(f"{row['title']} · {row['section']}", row['original_url'] or row['source_url']) for row in rules.get('sources', [])]


def overtime_estimate(context):
    title='연장수당 참고액'
    try:
        slots=calculation_chat.parse(calculation_chat.ChatInput(kind='work',messages=[context.question]),context.as_of)
    except ValueError:
        return answer(title,'연장근무시간을 확인해 주세요.')
    supplied=slots.get('pending_day',{})
    minutes=supplied.get('overtime_minutes',0)
    actual=supplied.get('actual_minutes')
    if (slots['special'] or supplied.get('day_type')=='holiday' or slots['days'] or not minutes
        or (actual is not None and minutes>actual)):
        return answer(title,'근무일과 통상근무·휴일 구분, 인정 연장시간을 확인해 주세요.')
    if context.period>context.as_of.strftime('%Y-%m'):
        return answer(title,'조회할 수 있는 임금 기준월을 확인해 주세요.')
    hours=duration(minutes).removesuffix(' 00분') if minutes>=60 else f'{minutes}분'
    followups=[f'{day} 초과 근무 {hours} 수당 계산해줘' for day in ('오늘','어제')]
    try:
        verified=calculation_rules.load()
        query=hr_identity.own_query(context.session,kind='work',period=context.period)
        raw=hr_identity.fetch(context.session,query)
        calculation_data.check_standard_work(raw['employees'][0],verified['parameters'])
        wage=calculation_data.confirmed_ordinary_wage(raw)
        if wage is None:
            return answer(title,f'{context.period}에 확인된 통상임금이 필요해요. 근무일을 선택해 계산을 이어갈 수 있어요.',followups=followups)
        krw=work_allowance.overtime_reference_krw(wage,minutes,verified)
    except (calculation_data.DataUnavailable,calculation_rules.RulesUnavailable,work_allowance.ReviewNeeded) as error:
        return answer(title,str(error))
    rules=work_allowance.rules(verified)
    return answer(f'{title} {won(krw)}',
        f'{context.period} 시연 DB 기준으로 통상근무일에 인정된 연장근무 {hours}의 세전 참고액이에요. '
        '근무일과 야간·휴일 여부를 확인하면 전체 수당을 계산할 수 있어요.',
        sources=[basis(f'본인 기록 · {context.period} 시연 급여 원장'),
                 basis('규정 산식 · '+rules['formulae']['overtime']),*rule_links(rules)],followups=followups)


def leave_expiry(context):
    result = context.leave_balance()
    rows = []
    for grant in result['entries']:
        if grant['event_type'] != 'grant':
            continue
        rows.append((grant['effective_date'], grant['expires_at'], duration(grant['quantity_minutes'])))
    return answer('연차 사용 기한', f"{result['as_of']} 기준 {result['text']} 승인된 부여 건의 사용 기한입니다.",
                  tables=[grid('승인 연차 부여 기록', ('부여일','사용 기한','부여 시간'), rows)], sources=[basis(DB + ' · 연차 원장')])


def overlap(start, end, other_start, other_end):
    return start.isoformat() <= other_end and end.isoformat() >= other_start


def leave_assessment(context, start, end, conn=None, *, exclude_item='', leave_unit='', leave_minutes=''):
    from . import hr_lifecycle
    unit = leave_unit.replace(' ','') or '종일'
    if unit not in {'종일','오전반차','오후반차','시간연차'}:
        return '사용 구분 확인', [], '반차를 사용할 오전 또는 오후를 알려 주세요.', []
    if unit != '종일' and start != end:
        return '사용 기간 확인', [], '반차는 하루의 오전 또는 오후로 신청해 주세요.', []
    if not 0 <= (end-start).days <= 31:
        return '기간 확인 필요', [], '연차 검증은 시작일부터 종료일까지 32일 이내로 입력해 주세요.', []
    if start < context.as_of:
        return '과거 일정', [], '이미 지난 날짜는 시연 휴가 신청 대상에서 제외됩니다.', []
    balance = context.leave_balance(context.as_of.strftime('%Y-%m'),conn)
    if not balance['totals']:
        return '연차 미확인', [], '유효한 부여분과 잔여 시간을 먼저 확인해 주세요.', []
    trips = [dict(row, title='출장 · '+row['destination']) for row in context.records('trips', conn=conn) if row['status']=='승인']
    calendar = [row for row in context.records('calendar', conn=conn) if row.get('blocks',True)
                and row.get('source') not in {'LEAVE_APPROVAL','ABSENCE_APPROVAL'}]
    # Approved leave events mirror active_leave; that path also understands opposite half-days.
    conflicts = [row for row in trips+calendar if overlap(start,end,row['start'],row['end'])]
    if conn is None:
        with store.connection() as reader:
            requests = active_leave(context, reader, exclude_item)
    else:
        requests = active_leave(context, conn, exclude_item)
    conflicts.extend(hr_lifecycle.conflicts(context, str(start), str(end), conn))
    conflicts.extend(row for row in requests if overlap(start,end,row['start'],row['end'])
                     and not (unit in {'오전반차','오후반차'}
                              and row.get('leave_unit','').replace(' ','') in {'오전반차','오후반차'}
                              and row['leave_unit'].replace(' ','') != unit))
    resignation=hr_lifecycle.ledger(context,conn).get('resignation')
    if resignation and resignation['day']<=str(end):
        return '재직 기간 확인', [], '퇴사 예정일과 겹치는 기간은 신청할 수 없어요.', []
    if conflicts:
        return '일정 충돌', [(row['start'],row['end'],row['title']) for row in conflicts], '겹치는 일정이나 신청을 확인해 주세요.', []
    days = [start+timedelta(days=n) for n in range((end-start).days+1)]
    schedule_cache = {}
    plan = scheduled_dates(context, days, conn, schedule_cache)
    if any(not row or row['day_type'] not in {'workday','off','holiday'} for row in plan.values()):
        return '근무표 미확인', [], '입력한 기간의 시연 근무표가 연결돼 있지 않아요.', []
    working_days = [day for day, row in plan.items() if row['day_type'] == 'workday']
    if not working_days:
        return '근무일 없음', [], '선택한 기간에는 신청할 근무일이 없어요.', []
    applied = context.records('approved_leave', conn=conn, default={})
    reserved = []
    standard = balance['totals']['standard_day_minutes']
    minutes = standard if unit=='종일' else standard//2
    if unit=='시간연차':
        from . import calculation_rules
        if not str(leave_minutes).isdigit():
            return '사용시간 확인', [], '시간 연차로 사용할 시간을 분 단위로 입력해 주세요.', []
        try:
            increment=calculation_rules.load()['parameters']['leave_unit_minutes']
        except calculation_rules.RulesUnavailable:
            return '사용 기준 확인', [], '청크의 연차 사용 단위를 확인한 뒤 다시 신청해 주세요.', []
        minutes=int(leave_minutes)
        if not 0<minutes<=standard or minutes%increment:
            return '사용시간 확인', [], f'시간 연차는 청크 기준 {increment}분 단위이며 하루 근로시간 이내로 입력해 주세요.', []
    for request in requests:
        if request.get('leave_kind')!='연차' or request['item_id'] in applied:
            continue
        first=max(date.fromisoformat(request['start']),context.as_of)
        last=date.fromisoformat(request['end'])
        reserved_unit=request.get('leave_unit','').replace(' ','')
        reserved_minutes = (int(request['leave_minutes']) if reserved_unit=='시간연차'
                            else standard//2 if reserved_unit in {'오전반차','오후반차'} else standard)
        booked = scheduled_dates(context, (first+timedelta(days=n) for n in range(min(32,(last-first).days+1))),
                                 conn, schedule_cache)
        if any(not row or row['day_type'] not in {'workday','off','holiday'} for row in booked.values()):
            return '근무표 미확인', [], '기존 신청 기간의 본인 근무표를 확인해 주세요.', []
        reserved.extend((day,reserved_minutes) for day,row in booked.items() if row['day_type']=='workday')
    allocation = allocate_leave(balance, sorted(reserved+[(day,minutes) for day in working_days]))
    if allocation is None:
        return '잔여 연차·사용 기한 확인', [], '부여분의 잔여 시간으로 기존 신청과 선택한 기간을 모두 충당하지 못했어요.', []
    remaining = {day:minutes for day in working_days}
    selected = []
    for day, expires, batch, amount in reversed(allocation):
        used = min(remaining.get(day,0),amount)
        if used:
            selected.append((day,expires,batch,used))
            remaining[day]-=used
    return ('시연 조건 충족', [(day,day,leave_unit or '종일 연차 사용 예정') for day in working_days],
            f'충돌이 없고 연차 차감 예상은 {len(working_days)*minutes/standard:g}일입니다.',
            list(reversed(selected)))


def allocate_leave(balance, days):
    grants={}
    used={}
    for row in balance['entries']:
        batch=row['grant_batch_id']
        if row['event_type']=='grant':
            key=(row['expires_at'],batch)
            grants[key]=grants.get(key,0)+row['quantity_minutes']
        else:
            used[batch]=used.get(batch,0)+row['quantity_minutes']*(1 if row['event_type']=='use' else -1)
    ordered=sorted(grants)
    for key in ordered:
        consume=min(grants[key],used.get(key[1],0))
        grants[key]-=consume
        used[key[1]]=used.get(key[1],0)-consume
    allocation = []
    for request in days:
        day,unpaid=request if isinstance(request,tuple) else (request,balance['totals']['standard_day_minutes'])
        for key in ordered:
            if key[0]>=day.isoformat():
                consume=min(grants[key],unpaid)
                grants[key]-=consume
                unpaid-=consume
                if consume:
                    allocation.append((day, key[0], key[1], consume))
        if unpaid:
            return None
    return allocation


def active_leave(context, conn, exclude_item):
    from . import hr_lifecycle
    applied={r['request_id']:hr_lifecycle.effective_end(r) for r in hr_lifecycle.absences(context,conn)}
    rows = conn.execute('''SELECT id,fields FROM hr_work_item WHERE owner=? AND id<>?
        AND template IN ('leave_request','leave_of_absence') AND status IN ('submitted','approved')''',
                        (context.identity['id'], exclude_item))
    return [dict(values,end=applied.get(row['id'],values['end']),item_id=row['id'],title='기존 휴가·휴직 신청') for row in rows
            if (values:=json.loads(row['fields'])).get('start') and values.get('end')]


def leave_check(context):
    from . import hr_leave_workflow
    return hr_leave_workflow.check(context)


CANDIDATE_REFERENCE = re.compile(r'\bdemo-[0-9]+\b', re.I)


def candidates(context, qualification):
    from . import hr_recruitment
    assigned = context.records('candidates', default=[])
    selected = CANDIDATE_REFERENCE.search(context.question)
    if selected:
        assigned = [row for row in assigned if row['number'] == selected[0].upper()]
    if not assigned:
        return answer('채용 검토', '이 계정에 배정된 해당 시연 지원자 자료가 없어요.', sources=[basis(DB + ' · 시연 채용 검토 배정')])
    rows, sources = [], [basis(DB + ' · 배정된 지원자의 제출 기록')]
    missing = False
    for row in assigned:
        notice = None
        if row.get('notice_id'):
            try:
                notice = hr_recruitment.public_notices(context.as_of, row['notice_id'])
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise
        field = 'requirements' if qualification else 'documents'
        criterion = (notice or {}).get('values', {}).get(field)
        if criterion:
            sources.append(basis(notice['title'], notice['url']))
        else:
            missing = True
        cells = [row['number'], ', '.join(row['received']) or '제출 기록 없음']
        if qualification:
            cells.append(' / '.join(row.get('observations', [])) or '미확인')
        rows.append((*cells, criterion or '공고 기준 미확인'))
    columns = ('지원자', '제출 기록', '서류 기재 사항', '공고 지원 자격') if qualification else ('지원자','제출 기록','공고 제출 요건')
    title = '채용 요건 검토표' if qualification else '지원 서류 확인표'
    draft_id = 'candidate_review' if qualification else 'candidate_files'
    message = f'배정된 지원자 {len(assigned)}명의 제출 기록을 확인했어요.'
    if missing:
        message += ' 연결된 공고에 기준이 없는 항목은 자격 충족이나 누락 여부를 확인할 수 없어요. 해당 공고의 요건을 첨부해 주세요.'
    return answer(title, message, tables=[grid(title,columns,rows)], sources=sources,
                  draft=store.make_draft(draft_id, dict(candidate=', '.join(row['number'] for row in assigned),
                                             checks='\n'.join(' / '.join(row) for row in rows))))


def benefit_programs(context, conn=None):
    from . import hr_welfare
    return hr_welfare.programs(context, conn)


def benefit_tenure(context, conn=None):
    from . import hr_welfare
    return hr_welfare.tenure(context, conn)


def benefits(context):
    from . import hr_welfare
    return hr_welfare.recommend(context)


def training(context):
    records = context.records('training')
    rows = [(row['name'],'필수' if row['required'] else '선택',row['due'],row['state'],
             '추천' if row['recommended'] else '—') for row in records]
    required = [row for row in records if row['required'] and row['state']!='이수']
    next_due = min((row['due'] for row in required),default=None)
    text = f'미이수 필수 교육이 {len(required)}건 있어요.' + (f' 가장 가까운 마감은 {next_due}입니다.' if next_due else '')
    return answer('교육 신청·이수 현황', text, tables=[grid('본인 교육 과정',('과정','구분','마감','상태','개인 추천'),rows)],
                  sources=[basis(DB + ' · 교육 등록 및 이수 원장')], followups=['교육 신청서 작성해줘'])


def training_plan(context):
    courses = sorted((row for row in context.records('training') if row['state']!='이수'
                      and (row['required'] or row.get('recommended'))),key=lambda row:(not row['required'],row['due']))
    rows = [(row['name'],'필수' if row['required'] else '추천',row['due'],
             '마감 경과 · 담당자 확인' if row['due']<str(context.as_of) else '기한 내 신청·이수',
             row['state']) for row in courses]
    content = '\n'.join(' · '.join(row) for row in rows)
    return answer('개인 교육 이수 계획','본인 교육 원장의 필수 여부와 마감일 순서로 준비했어요.',
        tables=[grid('이수 계획',('교육 과정','구분','마감일','할 일','현재 상태'),rows)],
        draft=store.make_draft('work_report',dict(subject='개인 교육 이수 계획',day=str(context.as_of),
                                                transcript=content or '계획할 미이수 과정이 없습니다.')),
        sources=[basis(DB+' · 본인 교육 과정·마감 원장')],followups=['교육 신청서 작성해줘'])


def evaluation_status(context):
    return answer('본인 인사평가 자료 확인',
        '현재 시연 계정에는 개인 평가 결과·점수·등급 원장이 연결돼 있지 않아요. '
        '교육 이수 기록이나 공개 규정으로 평가 결과를 추정할 수 없어요. 평가 담당자에게 확인해 주세요. '
        '직접 제공한 목표와 실적으로 자기기술서 초안은 작성할 수 있어요.',
        sources=[basis('개인 평가 결과 원장 · 미연결')],
        followups=['인사평가 자기기술서 작성해줘', '근무성적평정의 기준과 절차를 알려줘'])


def show_profile(context):
    from . import hr_lifecycle
    profile = context.records('profile', default={})
    if not profile:
        return answer('본인 인사정보', '본인 DB에서 인사정보를 확인할 수 없어요.', sources=[basis(DB + ' · 인사 기록')])
    fields = (('부서', 'department'), ('직책', 'position'), ('직무', 'role'),
              ('주소', 'address'), ('연락처', 'phone'))
    state=hr_lifecycle.ledger(context)
    today=str(context.as_of)
    assignments=[row for row in context.records('assignments') if row.get('request_id') and row['day']<=today]
    if assignments:
        current=max(assignments,key=lambda row:row['day'])
        profile.update({key:current[key] for key in ('department','position','role')})
    resignation=state.get('resignation')
    status=('시연 퇴사' if resignation['day']<=today else '시연 퇴사 예정') if resignation else (
        '시연 휴직' if any(row['start']<=today<=hr_lifecycle.effective_end(row) for row in state.get('absences',[])) else '시연 재직')
    tables=[grid('본인 인사정보', ('항목', '등록 내용'), [(label, profile.get(key)) for label,key in fields]+[('재직 상태',status)])]
    if state.get('absences'):
        tables.append(grid('휴직·복직 기록',('유형','시작일','승인 종료일','복직일'),
            [(r['kind'],r['start'],r['end'],r.get('return_on') or '—') for r in state['absences']]))
    return answer('내 인사정보', '등록된 본인 인사정보입니다.',
                  tables=tables,
                  sources=[basis(DB + ' · 인사정보 원장')])


def lifecycle_status(context):
    from . import hr_lifecycle
    state=hr_lifecycle.ledger(context)
    rows=[(row['kind'],row['start'],hr_lifecycle.effective_end(row),row.get('return_on') or '—')
          for row in state.get('absences',[])]
    return answer('내 휴직·복직 이력',f'승인된 시연 휴직 기록 {len(rows)}건입니다.',
        tables=[grid('휴직·복직 원장',('유형','시작일','적용 종료일','복직일'),rows)],
        sources=[basis(DB+' · 휴직·복직 승인 원장')])


def key_domain(question):
    categories = (('COMMON',r'증명서|원천\s*징수|출장비'),('D01-06',r'수당|급여'),('D01-04',r'근태|출장'),('D01-05',r'연차|휴가|휴직|복직'),
                  ('D01-07',r'복리\s*후생|복지|학자금|급식비|후생\s*시설|업무용\s*피복'),('D01-08',r'교육|인사\s*평가'),('D01-03',r'주소|연락처|발령|인사\s*정보'),
                  ('D01-02',r'입사|퇴사|사회보험|4대 보험'))
    return next((key for key,pattern in categories if re.search(pattern,question)),None)


def status(context, issued=False):
    items = store.listing(context.identity, None if issued else key_domain(context.question), issued)
    title = '발급된 시연 증명서' if issued else '내 업무 진행 상태'
    text = f'{len(items)}건을 찾았어요.' if items else '표시할 내 업무 문서가 없어요.'
    tables = []
    if '알림' in context.question:
        alerts = alerts_for(context)
        tables.append(grid('업무 알림',('항목','일자','상태'),[(row['title'],row['due'],row['status']) for row in alerts]))
        text = f'업무 알림 {len(alerts)}건과 최근 업무 문서 {len(items)}건을 확인했어요.'
    if re.search(r'권한|정산',context.question) and not issued:
        records=context.records('local_actions',default={})
        if records:
            tables.append(grid('승인 후 시연 처리',('업무','처리','기준일'),
                [(row['title'],row['state'],row['day']) for row in records.values()]))
    if not issued and key_domain(context.question) == 'D01-07':
        from . import hr_welfare
        return hr_welfare.reply(title,text,tables=tables,sources=[basis('본인 복지 신청·문의 처리 이력 · 직원 시연 DB')],items=items)
    return answer(title,text,tables=tables,sources=[basis(DB + ' · 신청 처리 이력 및 교육 알림')],items=items)


def alerts_for(context, *, items=None, actionable_only=False):
    days=context.as_of.isoformat()
    early=(context.as_of+timedelta(days=14)).isoformat()
    if items is None:
        items=store.listing(context.identity)
    alerts=[dict(key='training:'+row['name'],title=row['name'],due=row['due'],status='마감 지남' if row['due']<days else '이수 필요')
            for row in context.records('training') if row['required'] and row['state']!='이수' and row['due']<=early]
    visible_statuses = {'returned'} if actionable_only else {'returned','issued','approved'}
    alerts.extend(dict(key=row['id'],title=row['title'],due=row['updated_at'][:10],status=row['status_label'])
                  for row in items if row['status'] in visible_statuses)
    for id,row in context.records('local_actions',default={}).items():
        if not actionable_only or '완료' not in row['state']:
            alerts.append(dict(key='action:'+id,title=row['title'],due=row['day'],status=row['state']))
    from . import hr_lifecycle
    if resignation:=hr_lifecycle.ledger(context).get('resignation'):
        pending=sum(row['state']!='시연 처리 완료' for row in resignation['tasks'])
        if pending or not actionable_only:
            alerts.append(dict(key='offboarding:'+resignation['request_id'],title='사직 후속 업무',due=resignation['day'],
                status=f'시연 요청 {pending}건 처리 대기' if pending else '시연 처리 완료'))
    try:
        rows,_=attendance(context)
        alerts.extend(dict(key='attendance:'+row['day'],title='근태 확인',due=row['day'],status=' · '.join(row['flags']))
                      for row in rows if row['flags'])
    except calculation_data.DataUnavailable:
        pass
    try:
        balance=context.leave_balance()
        expiry={row['expires_at'] for row in balance['entries'] if row['event_type']=='grant'
                and days<=row['expires_at']<=early}
        alerts.extend(dict(key='leave-expiry:'+day,title='연차 사용 기한',due=day,status='부여분 잔여일 확인')
                      for day in sorted(expiry))
    except calculation_data.DataUnavailable:
        pass
    from . import hr_absence_journey
    alerts.extend(hr_absence_journey.alerts(context))
    return alerts[:30]


def upper_fields(text, field_list):
    """Bind a labelled chat input only when it names a form field explicitly."""
    values = {}
    for field in field_list:
        match = re.search(r'(?:^|[\s,])'+re.escape(field.label)+r'\s*[:：]\s*([^\n,;]+)',text)
        if match:
            values[field.key] = match[1].strip()
    return values


def leave_chat_values(question, as_of):
    """Extract one stated leave period, usage unit and reason without guessing."""
    text = unicodedata.normalize('NFKC', question).strip()
    values = {}
    reason = LEAVE_REASON.search(text)
    if reason:
        values['reason'] = LEAVE_REASON_END.sub('', reason[1].strip()).strip()
        text = text[:reason.start()] + ' ' + text[reason.end():]

    matches = list(LEAVE_DATE.finditer(text))
    without_dates = LEAVE_DATE.sub(' ', text)
    if 'reason' not in values and (reason := LEAVE_REASON_BEFORE_ACTION.search(without_dates)):
        values['reason'] = reason[1].strip()
    if re.search(r'반차|(?:오전|오후)\s*연차', text):
        segment = re.search(r'(오전|오후)\s*(?:반차|연차)',text)
        values['leave_unit'] = segment[1]+' 반차' if segment else '반차'
    if re.search(r'종일|전일', text):
        values['leave_unit']='종일'
    if re.search(r'시간\s*단위|시간\s*연차|\d+\s*(?:시간|분)\s*(?:연차|휴가)', text):
        values['leave_unit']='시간 연차'
        if re.search(r'[+-]\s*\d+\s*(?:시간|분)|\d+[.]\d+\s*(?:시간|분)',text):
            raise HTTPException(422,'사용시간은 양의 정수 분으로 알려 주세요. 예: 시간 연차 90분.')
        if duration:=re.search(r'(?<![\d.+-])(\d+)\s*시간(?:\s*(\d+)\s*분)?',text):
            values['leave_minutes']=str(int(duration[1])*60+int(duration[2] or 0))
        elif duration:=re.search(r'(?<![\d.+-])(\d+)\s*분',text):
            values['leave_minutes']=duration[1]

    dates = []
    try:
        for match in matches:
            year, month, day, short_end, week, weekday, relative = match.groups()
            if day:
                dates.append(date(int(year or as_of.year), int(month), int(day)))
                if short_end:
                    dates.append(dates[-1].replace(day=int(short_end)))
            elif weekday:
                offset = '월화수목금토일'.index(weekday) - as_of.weekday() + (7 if week == '다음' else 0)
                dates.append(as_of + timedelta(days=offset))
            else:
                offset = {'오늘': 0, '내일': 1, '모레': 2, '어제': -1}[relative]
                dates.append(as_of + timedelta(days=offset))
    except ValueError:
        raise HTTPException(422, '연차 날짜를 11월 26일 또는 11월 26일부터 27일까지처럼 입력해 주세요.') from None

    if len(matches) == 2:
        separator = text[matches[0].end():matches[1].start()]
        if not (matches[0][0].endswith(('부터', '에서')) or re.search(r'[~∼–-]|종료일', separator)):
            raise HTTPException(422, '연속된 사용 기간을 알려 주세요. 서로 다른 날짜는 한 건씩 신청해 주세요.')
    multi_day = re.search(r'(?<!\d)(?:[2-9]|\d{2,})\s*일|이틀|사흘|나흘', without_dates)
    open_range = matches and (matches[0][0].endswith(('부터', '까지', '에서'))
                              or re.search(r'[~∼–]', without_dates))
    if len(dates) > 2 or (len(dates) < 2 and (multi_day or open_range)):
        raise HTTPException(422, '11월 26일부터 27일까지처럼 시작일과 종료일을 함께 알려 주세요.')
    if dates:
        field = re.match(r'\s*(?:(?:연차|휴가|사용)\s*)?(시작일|종료일)', text)
        if field and len(dates) == 1:
            values['start' if field[1] == '시작일' else 'end'] = dates[0].isoformat()
        else:
            values.update(start=dates[0].isoformat(), end=dates[-1].isoformat())
    return values


def template_draft(context, key, *, leave_kind=None):
    catalog.require_template_access(key, context.identity)
    if key == 'benefit_request':
        from . import hr_welfare
        return hr_welfare.draft(context)
    if key in {'leave_request','leave_of_absence'}:
        from . import hr_leave_workflow
        return hr_leave_workflow.draft(context,key)
    spec = catalog.FORMS[key]
    days = date_mentions(context.question,context.as_of) if key not in {'leave_request', 'attendance_fix'} and key not in catalog.REPORTS else []
    values = {}
    sources = []
    profile = context.records('profile', default={}) if key in {'entry_form', 'onboarding', 'transfer', 'career_cert'} else {}
    if key in {'entry_form','onboarding'}:
        values.update(department=profile.get('department',''), role=profile.get('role',''), day=profile.get('joined',''),
                      checks='\n'.join(' · '.join(row) for row in context.records('onboarding', default=[])))
        sources.append(basis(DB + ' · 입사 기록 및 준비 목록'))
    if key == 'exit_checklist':
        values['checks'] = '\n'.join(' · '.join(row) for row in context.records('offboarding'))
        sources.append(basis(DB + ' · 퇴사 업무 준비 목록'))
    if key == 'return_to_work':
        from . import hr_lifecycle
        values['leave_kind']=next((kind for kind in sorted(hr_lifecycle.LEAVE_TYPES) if kind in context.question),'')
        if key=='return_to_work':
            active=[row for row in hr_lifecycle.absences(context) if not row.get('return_on')]
            if len(active)==1:
                values['leave_kind']=active[0]['kind']
    if key == 'transfer':
        values['department'] = profile.get('department','')
    if key in {'trip_report','trip_expense'}:
        trip_id = re.search(r'\btrip-demo-\d{2}\b',context.question,re.I)
        trip = next((row for row in context.records('trips') if row['id']==trip_id[0].upper()),None) if trip_id else next(
            (row for row in context.records('trips') if row['status']=='완료'),None)
        if trip:
            values.update(start=trip['start'],end=trip['end'],destination=trip['destination'],purpose=trip['purpose'],
                          trip=trip['id'],amount=trip['expense'] if trip['expense'] is not None else '')
            sources.append(basis(DB + ' · 출장 일정과 시연 정산 기록'))
    if key == 'career_cert':
        values.update(start=profile.get('joined',''),end=str(context.as_of))
    if key in catalog.CERTIFICATES:
        sources.append(basis(DB + ' · 본인 인사정보·소득 원장 (실제 증명서 발급기관 연결 전)'))
    if key in {'income_cert','tax_check'}:
        values['year'] = context.as_of.year-1
    if key == 'leave_request':
        values['leave_kind'] = (leave_kind if leave_kind in LEAVE_TYPES else
                                next((name for name in LEAVE_TYPES if name in context.question),'연차'))
        if values['leave_kind'] != '연차':
            days = date_mentions(context.question,context.as_of)
    if key == 'allowance_request':
        for work_kind in ('연장','야간','휴일'):
            if work_kind in context.question:
                values['work_kind'] = work_kind
                break
    if key == 'attendance_fix':
        values.update(hr_attendance.chat_values(context.question, context.as_of))
    if days:
        values.update(day=days[0],start=days[0],end=days[-1])
    values.update(upper_fields(context.question,spec.fields))
    if key in {'handover', 'resignation'}:
        from . import hr_offboarding_reference
        supplied = hr_offboarding_reference.draft_values(key, context.question, context.as_of)
        values.update({field.key: supplied[field.key] for field in spec.fields if supplied.get(field.key)})
    if key in catalog.MEMO_REPORTS:
        values.update(store.memo_report_identity(context.identity))
        sources.append(basis(DB + ' · 작성자와 소속 부서'))
    text = '필요한 항목을 입력하고 작성 내용을 확인해 주세요.'
    if key == 'profile_change':
        from . import hr_appointments
        values.update(hr_appointments.profile_values(context.question, context.identity))
        text = hr_appointments.profile_message(missing_fields(key, values))
        sources.append(basis('K:LINK 시연 인사정보 변경 양식 · 주소·연락처 변경 · 인사정보 담당 결재'))
    if key == 'attendance_fix':
        text = '대상일, 정정할 출근 또는 퇴근 시각, 신청 사유를 알려 주세요. 휴게시간도 정정할 수 있고, 자정을 넘겼다면 퇴근일을 입력해 주세요.'
        sources.append(basis(DB + ' · 근무표·출퇴근 기록과 대조 후 시연 결재'))
    if key in {'training_request', 'evaluation'}:
        from . import hr_education
        text = hr_education.draft_note(key, missing_fields(key, values))
    return answer(spec.title,text,draft=store.make_draft(key,values),sources=sources)


def verify_fields(template, fields, *, extra_fields=()):
    spec = catalog.FORMS[template]
    known = {item.key:item for item in (*spec.fields,*extra_fields)}
    if fields.keys()-known.keys():
        raise HTTPException(422,'양식에 없는 입력 항목이 있어요.')
    clean = {key:value.strip() for key,value in fields.items() if value.strip()}
    for key,value in clean.items():
        item = known[key]
        if len(value) > (6000 if key=='transcript' else 1600 if item.kind=='multiline' else 250) or FORM_SECRET.search(value) or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]',value):
            raise HTTPException(422,f'{item.label} 입력 내용과 길이를 확인해 주세요.')
        try:
            if item.kind=='date' and not (DATE_FORM.fullmatch(value) and date.fromisoformat(value)):
                raise ValueError()
            if item.kind=='time' and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',value):
                raise ValueError()
            if item.kind=='number' and not (re.fullmatch(r'[0-9]{1,9}',value) and (int(value)>=0 if template=='attendance_fix' and key=='break_minutes' else int(value)>0)):
                raise ValueError()
            if item.kind=='tel' and not re.fullmatch(r'0\d{1,2}[- ]?\d{3,4}[- ]?\d{4}',value):
                raise ValueError()
        except ValueError:
            raise HTTPException(422,f'{item.label} 형식을 확인해 주세요.') from None
    if clean.get('start') and clean.get('end') and clean['start']>clean['end']:
        raise HTTPException(422,'종료일은 시작일과 같거나 이후여야 해요.')
    return clean


def missing_fields(template, values):
    missing = [item.label for item in catalog.FORMS[template].fields if item.required and not values.get(item.key)]
    if template=='profile_change' and not (values.get('address') or values.get('phone')):
        missing.append('새 주소 또는 새 연락처')
    if template=='attendance_fix' and not (values.get('check_in') or values.get('check_out')
                                          or values.get('end_day') or 'break_minutes' in values):
        missing.append('정정할 출근 또는 퇴근 시각')
    return missing


def special_leave_issue(context, values, conn=None, *, exclude_item=''):
    from . import hr_lifecycle

    if conn is None:
        with store.connection() as reader:
            return special_leave_issue(context,values,reader,exclude_item=exclude_item)
    kind,start,end=values['leave_kind'],values['start'],values['end']
    first,last=date.fromisoformat(start),date.fromisoformat(end)
    if first<context.as_of:
        return '이미 지난 날짜는 시연 휴가 신청 대상에서 제외됩니다.'
    if last<first:
        return '시작일과 종료일의 순서를 확인해 주세요.'
    state=hr_lifecycle.ledger(context,conn)
    resignation=state.get('resignation')
    if resignation and resignation['day']<=end:
        return '퇴사 예정일과 겹치는 기간은 신청할 수 없어요.'
    if hr_lifecycle.conflicts(context,start,end,conn):
        return '승인된 휴직 기간과 겹쳐요.'
    requests=active_leave(context,conn,exclude_item)
    if any(overlap(first,last,row['start'],row['end']) for row in requests):
        return '기존 휴가 신청과 날짜가 겹쳐요.'
    if kind in {'공가','경조휴가'} and not values.get('leave_basis','').strip():
        return f'담당자가 근거와 대조할 수 있도록 {kind}의 구체적인 사유를 적어 주세요.'
    if kind=='공가' and not hr_leave_sources.article(kind, context.question):
        return '연결된 공가 조문을 확인할 수 없어 적용 여부를 검증할 수 없어요.'
    requires_evidence=False
    if kind=='병가':
        rule=hr_leave_sources.sick_rule(hr_leave_sources.article(kind, context.question))
        if not rule:
            return '연결된 질병휴가 원문에서 계산 기준을 확인할 수 없어요.'
        if re.search(r'공상|업무상\s*(?:질병|부상|재해)', values.get('reason','')):
            return '공상은 일반 병가와 적용 조건이 달라 담당자의 확인이 필요해요.'
        grants={}
        for entry in context.raw(conn=conn)['leave_ledger']:
            if entry['approval_status']=='approved' and entry['event_type']=='grant':
                grants.setdefault((entry['grant_batch_id'], entry['expires_at']), []).append(entry['effective_date'])
        cycles=[(min(starts),expiry) for (_,expiry),starts in grants.items() if min(starts)<=start<=end<=expiry]
        if len(cycles)!=1:
            return '본인 연차 원장에서 이 신청에 해당하는 산정 기간을 확인할 수 없어요.'
        cycle_start,cycle_end=map(date.fromisoformat,cycles[0])
        periods=[(first,last)]+[(date.fromisoformat(row['start']),date.fromisoformat(row['end']))
                                for row in requests if row.get('leave_kind')=='병가']
        spans=[]
        for begin,finish in sorted(periods):
            if spans and begin<=spans[-1][1]+timedelta(days=1):
                spans[-1]=(spans[-1][0],max(spans[-1][1],finish))
            else:
                spans.append((begin,finish))
        calendar=context.records('calendar_days',conn=conn,default={})
        total=set()
        for begin,finish in spans:
            long_spell=(finish-begin).days+1>=rule.continuous_days
            day=max(begin,cycle_start)
            while day<=min(finish,cycle_end):
                if long_spell:
                    total.add(day)
                elif day.weekday()!=5:
                    if calendar.get(day.isoformat()) not in {'ordinary','holiday'}:
                        return '이 기간의 공휴일 여부를 본인 근무 달력에서 확인할 수 없어요.'
                    if calendar[day.isoformat()]=='ordinary':
                        total.add(day)
                day+=timedelta(days=1)
        if not any(first<=day<=last for day in total):
            return '선택한 기간에 원문 기준으로 산입할 병가 일수가 없어요.'
        if len(total)>rule.annual_limit:
            return f'취업규칙상 일반 병가 한도인 연 {rule.annual_limit}일을 초과해요.'
        requires_evidence=len(total)>=rule.evidence_from
    if requires_evidence or values.get('evidence'):
        proof=store.evidence_claims(context.identity,'leave',values.get('evidence',''),conn)
        same_document = (kind=='병가' and proof and proof.get('diagnosis_document') and
            conn.execute("""SELECT 1 FROM hr_work_item WHERE owner=? AND template='leave_request' AND status='approved'
                AND json_extract(fields,'$.leave_kind')='병가' AND json_extract(fields,'$.end')<?
                AND json_extract(fields,'$.evidence')=? AND json_extract(fields,'$.reason')=? LIMIT 1""",
                (context.identity['id'], start, values.get('evidence'), values.get('reason'))).fetchone())
        if not proof or proof.get('leave_kind')!=kind or (not same_document and
                (proof.get('start','')>start or proof.get('end','')<end)):
            return ('본인 휴가 증빙을 첨부하고 문서 번호를 입력해 주세요. 동일 사유로 앞서 낸 진단서는 담당자에게 대조를 요청할 수 있어요.'
                    if kind=='병가' else '사용 기간을 포함하는 본인 휴가 증빙을 첨부하고 문서 번호를 입력해 주세요.')
    return None


def validation(context, template, values, conn=None, *, exclude_item='', item_id=''):
    missing = missing_fields(template,values)
    if missing:
        return missing
    if template == 'payroll_inquiry':
        from . import hr_payroll_investigation
        return hr_payroll_investigation.validate_draft(context, item_id, values, conn)
    if template == 'profile_change':
        changes = hr_profile_changes.requested(values)
        profile = context.records('profile', conn=conn)
        if all(profile.get(key, '') == value for key, value in changes.items()):
            return ['등록된 정보와 같은 값이에요. 변경할 값으로 작성해 주세요.']
    if template=='leave_request':
        if values['leave_kind'] not in LEAVE_TYPES:
            return ['휴가 유형은 연차·병가·공가·경조휴가·출산휴가·기타 휴가 중에서 입력해 주세요.']
        if values['leave_kind']=='연차':
            state, _, note, _ = leave_assessment(context,date.fromisoformat(values['start']),date.fromisoformat(values['end']),
                                                  conn,leave_unit=values.get('leave_unit',''),leave_minutes=values.get('leave_minutes',''))
            if state!='시연 조건 충족':
                return [note]
        elif values['leave_kind'] in CHECKED_LEAVE_TYPES:
            if issue:=special_leave_issue(context,values,conn):
                return [issue]
        else:
            return ['이 휴가 유형의 신청 요건·증빙 검증은 연결 전입니다. 인사 담당 검토가 필요해요.']
    from . import hr_lifecycle
    if template in hr_lifecycle.TRANSITIONS:
        if issue:=hr_lifecycle.validate(context,template,values,conn):
            return [issue]
    if template == 'attendance_fix':
        try:
            attendance_adjustment(context, values, conn)
        except HTTPException as error:
            if error.status_code != 422:
                raise
            return [str(error.detail)]
        except calculation_data.DataUnavailable as error:
            return [str(error)]
    if template=='career_cert':
        if values['start']<context.records('profile')['joined'] or values['end']>str(context.as_of):
            return ['신청 기간은 시연 입사일과 오늘 사이로 입력해 주세요.']
    if template=='income_cert' and not any(row['year']==int(values['year']) and row['year']<context.as_of.year
                                           for row in context.records('annual_income')):
        return ['시연 귀속연도 소득 원장이 확인되는 연도를 입력해 주세요.']
    if template == 'training_request':
        from . import hr_education
        if issues := hr_education.training_issues(context, values, conn, exclude_item=exclude_item):
            return issues
    if template=='transfer' and (values['day']<str(context.as_of) or
            any(row['day']==values['day'] for row in context.records('assignments',conn=conn))):
        return ['발령일이 지났거나 같은 날짜에 발령이 등록돼 있어요.']
    if template=='benefit_request':
        from . import hr_welfare
        return hr_welfare.issues(context, values, conn)
    if template=='trip_expense' and not any(row['id']==values['trip'] and row['status']=='완료' for row in context.records('trips')):
        return ['완료된 본인 시연 출장 번호를 확인해 주세요.']
    if template=='allowance_request' and (int(values['minutes'])>1440 or values['work_kind'] not in {'연장','야간','휴일'}):
        return ['근무 구분은 연장·야간·휴일 중 하나이며 신청 시간은 하루 1,440분 이하여야 해요.']
    evidence_kind = {'allowance_request':'allowance','trip_expense':'expense'}.get(template)
    if evidence_kind:
        proof=store.evidence_claims(context.identity,evidence_kind,values['evidence'],conn)
        if proof is None:
            return ['첨부에서 항목을 확인한 본인 증빙 문서 번호가 필요해요.']
        if any(values.get(key)!=claim for key,claim in proof.items()):
            return ['신청한 값과 증빙에 기재된 값이 달라요. 날짜·시간·금액을 확인해 주세요.']
    return []


def apply_approved_change(conn, identity, item, *, reviewer='시연 인사 담당'):
    """Apply the confirmed application in the same transaction as its approval."""
    template = item['template']
    values = verify_fields(template, json.loads(item['fields']))
    if issues := missing_fields(template, values):
        raise HTTPException(409, '신청에서 확인할 항목이 있어요. ' + ', '.join(issues))
    as_of = today()
    # The reviewer supplies only the item. Its stored owner authorizes these record reads.
    context = WorkContext({'personal_identity': identity}, identity, '', as_of.strftime('%Y-%m'), as_of)
    try:
        from . import hr_lifecycle
        if template in hr_lifecycle.TRANSITIONS:
            if issue:=hr_lifecycle.validate(context,template,values,conn,exclude_item=item['id']):
                raise HTTPException(409,issue)
            hr_lifecycle.apply(context,template,values,item['id'],conn)
            if template in {'leave_of_absence','return_to_work'}:
                from . import hr_absence_journey
                hr_absence_journey.apply(context,item,values,conn)
        elif template=='leave_request' and values['leave_kind'] in CHECKED_LEAVE_TYPES:
            if issue:=special_leave_issue(context,values,conn,exclude_item=item['id']):
                raise HTTPException(409,issue)
        elif template=='leave_request' and values['leave_kind']!='연차':
            raise HTTPException(409,'이 휴가 유형의 신청 요건·증빙 검증은 연결 전입니다. 인사 담당 검토가 필요해요.')
        elif template == 'profile_change':
            hr_profile_changes.apply(conn, identity, item, values, reviewer)
        elif template == 'attendance_fix':
            correction = attendance_adjustment(context, values, conn)
            previous = context.records('attendance_corrections', conn=conn, default={})
            previous[values['day']] = dict(correction, request_id=item['id'])
            store.save_record(conn, identity['id'], 'attendance_corrections', previous)
        elif template == 'transfer':
            from . import hr_appointment_ops
            hr_appointment_ops.schedule_approved(conn, identity, item, values, reviewer, as_of)
        elif template in {'access_change','training_request','trip_expense','benefit_request'}:
            if issues:=validation(context,template,values,conn,exclude_item=item['id']):
                raise HTTPException(409,' '.join(issues))
            if template=='training_request':
                rows=context.records('training',conn=conn)
                next(row for row in rows if row['name']==values['program'])['state']='신청 완료'
                store.save_record(conn,identity['id'],'training',rows)
            elif template in {'access_change','trip_expense'}:
                actions=context.records('local_actions',conn=conn,default={})
                actions[item['id']]=dict(title=catalog.FORMS[template].title,day=values.get('day',str(as_of)),
                    state='시연 권한 변경 요청 등록' if template=='access_change' else '시연 정산 요청 승인')
                store.save_record(conn,identity['id'],'local_actions',actions)
        elif template=='onboarding':
            actions=context.records('local_actions',conn=conn,default={})
            for index,(task,team) in enumerate((('입사정보·서류 확인','인사 담당'),('장비·출입증 지급','총무·자산 담당'),
                                               ('업무 계정·권한 발급','IT 권한 담당'),('필수 교육 등록','교육 담당'))):
                actions[f"{item['id']}:{index}"]=dict(title=task,team=team,day=values['day'],
                    state='시연 업무 요청 등록',request_id=item['id'])
            store.save_record(conn,identity['id'],'local_actions',actions)
        elif template == 'leave_request' and values['leave_kind'] == '연차':
            state, _, note, allocation = leave_assessment(
                context, date.fromisoformat(values['start']), date.fromisoformat(values['end']),
                conn, exclude_item=item['id'], leave_unit=values.get('leave_unit',''),leave_minutes=values.get('leave_minutes',''))
            if state != '시연 조건 충족':
                raise HTTPException(409, note)
            before = context.leave_balance(as_of.strftime('%Y-%m'), conn)['totals']
            applied = context.records('approved_leave', conn=conn, default={})
            by_grant = {}
            for _, expires, batch, minutes in allocation:
                key = (expires, batch)
                by_grant[key] = by_grant.get(key, 0) + minutes
            applied[item['id']] = [
                dict(entry_id=f"APPROVAL-{item['id']}-{index}", tenant_id=identity['tenant_id'],
                     employee_id=identity['employee_id'], dataset_version=calculation_data.VERSION, is_synthetic=True,
                     grant_batch_id=batch, event_type='use', quantity_minutes=minutes,
                     effective_date=str(as_of), expires_at=expires, approval_status='approved',
                     source_system='LOCAL_HR_APPROVAL', source_revision=item['id'])
                for index, ((expires, batch), minutes) in enumerate(by_grant.items(), 1)
            ]
            store.save_record(conn, identity['id'], 'approved_leave', applied)
            from . import hr_leave_execution
            hr_leave_execution.apply(context, item, values, allocation, before, conn)
    except calculation_data.DataUnavailable as error:
        raise HTTPException(409, str(error)) from None


def insurance(context):
    rows = context.records('insurance')
    event = '자격 상실' if '상실' in context.question and '취득' not in context.question else '자격 취득·상실'
    return answer('사회보험 연결 자료', '시연 가입 상태와 관련 업무에 확인할 자료를 불러왔어요.',
                  tables=[grid('사회보험 확인 항목',('보험','저장된 상태','확인 자료'),rows)],
                  sources=[basis(DB + ' · 시연 사회보험 기록')],
                  draft=store.make_draft('insurance',dict(event=event,checks='\n'.join(f'{row[0]}: {row[2]}' for row in rows))),
                  followups=['4대 보험 적용 조건에 관한 인사 규정을 알려줘'])


def tax_check(context):
    from . import hr_payroll
    return hr_payroll.tax_check(context)


def hiring_calendar(context):
    from . import hr_recruitment
    local = bool(re.search(r'시연\s*(?:채용|공고|사이트)|(?:우리|사내|이)\s*채용\s*사이트|(?:승인|게시|등록)(?:해|되어|돼)?\s*(?:올린|놓은|한|된)\s*(?:채용\s*)?공고',
                           context.question))
    saved = hr_recruitment.references() if not local or re.search(r'잡코리아|외부\s*공고',context.question) else []
    selected_ids = set(re.findall(r'(?<!\d)\d{8}(?!\d)', context.question))
    if selected_ids:
        saved = [row for row in saved if row['id'] in selected_ids]
    else:
        matches = [row for row in saved if row['name'] in context.question or row['title'] in context.question]
        if matches:
            saved = matches
    tables, sources = [], []
    if saved:
        tables.append(grid('저장한 KTcs 공개 공고', ('공고', '게시일', '수집 당시 마감일', '확인일'),
                           [(r['title'], r['posted_on'], r['closes_on'], r['checked_on']) for r in saved]))
        sources.extend(basis(row['title'] + ' · 잡코리아 공고 ' + row['id'], row['source_url']) for row in saved)
    published = hr_recruitment.public_notices(context.as_of) if local and not selected_ids else []
    if published:
        tables.append(grid('K:LINK 시연 채용 사이트 게시본', ('공고', '접수 시작', '접수 마감', '면접 일정'), [
            (row['title'], *(row['values'].get(field) or '미확인' for field in ('start','end','interview')))
            for row in published]))
        sources.extend(basis(row['title'] + ' · 게시본', row['url']) for row in published)
    message = ('저장한 공고에서 확인한 게시일과 마감일입니다. 외부 공고의 면접일과 이후 변경 사항은 원 게시처에서 확인해 주세요.'
               if saved else '시연 채용 사이트에 게시된 일정입니다.' if published else '저장한 자료에서 해당 공고의 일정을 확인할 수 없어요.')
    result = answer('채용 일정·전형', message, tables=tables, sources=sources)
    result.update(synthetic=local, access_scope='SELF' if local else 'REFERENCE', data_source='RECRUITMENT_NOTICES')
    return result


def operations_info(context, task):
    if task == 'hiring_calendar':
        return hiring_calendar(context)
    if task=='offboarding':
        from . import hr_lifecycle
        if resignation:=hr_lifecycle.ledger(context).get('resignation'):
            return answer('퇴사 계정·자산 업무',f"사직 승인 기록의 퇴사 예정일은 {resignation['day']}입니다.",
                tables=[grid('시연 처리 요청',('업무','담당','상태'),[(t['task'],t['team'],t['state']) for t in resignation['tasks']])],
                sources=[basis(DB+' · 승인된 사직 및 후속 요청 기록')])
    title, kind, columns, keys = {
        'transfer_history': ('본인 인사발령 이력','assignments',('발령일','부서','직책','직무'),('day','department','position','role')),
        'trips': ('본인 출장 일정·근태','trips',('출장 번호','시작일','종료일','출장지','목적','상태','근태'),
                  ('id','start','end','destination','purpose','status','attendance')),
        'offboarding': ('퇴사 계정·자산 업무','offboarding',('업무','연동 상태'),()),
    }[task]
    data = context.records(kind)
    rows = [[row[key] for key in keys] if keys else row for row in data]
    followups = {'trips':['출장복명서 작성해줘','출장비 정산서 초안 작성해줘'],
                 'offboarding':['퇴사 체크리스트 만들어줘','시스템 권한 회수 요청서 작성해줘','업무 인수인계서 작성해줘']}.get(task,[])
    return answer(title,f'조회한 시연 업무 기록은 {len(rows)}건입니다.',tables=[grid(title,columns,rows)],
                  sources=[basis(DB+' · '+title)],followups=followups)


def draft_with_attachments(context, task):
    result = template_draft(context, task)
    if task in catalog.REPORTS:
        result.update(attachment=task,text='회의 녹음이나 전사문을 첨부하거나, 작성표에 전사문을 입력해 주세요.')
    evidence = {'allowance_request':'allowance','trip_expense':'expense','benefit_request':'benefit'}.get(task)
    if task=='leave_request':
        if any(f['key']=='leave_kind' and f['value'] in CHECKED_LEAVE_TYPES for f in result['draft']['fields']):
            evidence='leave'
    if evidence:
        result.update(attachment=evidence)
    return result


CHAT_WORKSPACES = {
    'inquiry_create': ('문의 등록', '문의 분야와 제목, 내용을 입력한 뒤 등록해 주세요.'),
    'inquiry_list': ('내 문의', '문의 제목을 선택하면 내용과 처리 상태를 확인할 수 있어요.'),
    'inquiry_cancel': ('문의 취소', '진행 중인 문의를 선택하고 취소를 확인해 주세요.'),
    'inbox': ('내 할 일', '원문 점검 요청 상태와 문의 처리 안내를 확인할 수 있어요.'),
    'document_review': ('내 서류 제출', '근로계약서를 제출하거나 기존 서류의 검토 상태와 보완 요청을 확인하세요.'),
}


def execute(task, context):
    catalog.require_template_access(task.removeprefix('draft:'), context.identity)
    if task == 'evaluation_status':
        return evaluation_status(context)
    if task == 'leave_planner':
        from . import hr_leave_planner
        return hr_leave_planner.from_question(context)
    if task == 'absence_journey':
        from . import hr_absence_journey
        return hr_absence_journey.from_question(context)
    if task == 'leave_execution':
        items = [row for row in store.listing(context.identity) if row.get('leave_execution_available')][:5]
        return answer('내 휴가 처리 결과','신청별 승인과 원장·근태·일정의 실제 반영 상태를 확인하세요.',items=items,
                      sources=[basis(DB+' · 승인 및 반영 기록')])
    from . import hr_common, hr_form_fill
    if task == 'certificates':
        return answer('증명서 신청', '신청할 증명서 종류를 선택해 주세요. 본인 시연 기록으로 초안을 열고, 내용 확인 후 시연 발급을 진행합니다.',
                      followups=['재직증명서 발급 신청해줘', '경력증명서 발급 신청해줘', '원천징수 증명서 발급 신청해줘'])
    if task.removeprefix('draft:') in hr_common.FORM_KEYS:
        return hr_form_fill.prepare(context, context.question, 'employee:' + task.removeprefix('draft:'))['result']
    if task in CHAT_WORKSPACES:
        title, text = CHAT_WORKSPACES[task]
        return answer(title,text,workspace_action=task)
    if task=='calculation_demos':
        examples = hr_demo_cases.catalog(context.identity)
        if not examples:
            return answer('수당 계산', '이 계정에는 별도의 누락값 시연 자료가 없습니다.',
                          followups=['이번 달 근무수당 계산해줘'])
        return answer('수당 계산 시연', '확인할 시연을 선택하면 필요한 값만 묻고 계산을 이어갑니다.',
                      followups=[example['title'] + ' 시연해줘' for example in examples])
    if task in {'statuses','issued'}:
        return status(context,issued=task=='issued')
    if task=='overtime_estimate':
        return overtime_estimate(context)
    if task=='profile_lookup':
        return show_profile(context)
    if task=='lifecycle_status':
        return lifecycle_status(context)
    if task in {'allowance_check', 'allowance_payments'}:
        from . import hr_payroll
        handler = hr_payroll.allowance_check if task == 'allowance_check' else hr_payroll.allowance_payments
        return handler(context)
    if task in {'schedule','mobile','mobile_sync','leave_expiry','leave_check','pay_stub','benefits','training','training_plan','tax_check','insurance'}:
        handler = {'schedule':show_schedule,'mobile':mobile_records,'leave_expiry':leave_expiry,'leave_check':leave_check,
                   'pay_stub':payroll,'benefits':benefits,'training':training,
                   'tax_check':tax_check,'insurance':insurance,'mobile_sync':mobile_sync,'training_plan':training_plan}[task]
        return handler(context)
    if task in {'attendance_flow','attendance_flags','work_time'}:
        return work_time(context,flags_only=task=='attendance_flags',with_draft=task=='attendance_flow')
    if task in {'candidate_files','candidate_review'}:
        catalog.require_template_access(task, context.identity)
        return candidates(context,task=='candidate_review')
    if task in {'hiring_calendar','transfer_history','trips','offboarding'}:
        return operations_info(context,task)
    if task=='approval':
        return answer('전자결재 기안', '기안할 업무 양식을 골라 주세요. 작성 내용을 확인하면 업무에 맞는 시연 결재선이 표시됩니다.',
                      followups=['휴가 신청서 작성해줘','인사정보 변경 신청서 작성해줘','업무 작성 양식 목록 보여줘'])
    if task in {'labor_check','attachment'}:
        return answer('근로계약·규정 비교' if task=='labor_check' else '첨부 서류 검토',
                      '파일을 첨부하면 읽을 수 있는 내용을 추출하고 개인정보 패턴을 마스킹해 보여드려요.',
                      attachment='contract' if task=='labor_check' else 'ocr',
                      followups=['근로계약·근로시간·휴게시간·수당에 관한 규정을 알려줘'] if task=='labor_check' else [])
    if task=='work_catalog':
        return answer('인사 업무 목록', '업무 분류를 고르고 질문을 선택하면 이 대화에서 실행합니다.',catalog='examples')
    if task=='forms':
        return answer('인사 작성 양식',f'작성할 양식 {len(catalog.TEMPLATES)}종을 준비했어요.',catalog='forms')
    if task in catalog.FORMS:
        return draft_with_attachments(context, task)
    if task.startswith('draft:') and task[6:] in catalog.FORMS:
        return draft_with_attachments(context, task[6:])
    raise HTTPException(404,'이 업무 도구를 찾지 못했어요.')
