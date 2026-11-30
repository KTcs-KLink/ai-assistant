"""D01-04 calculations and correction inputs for owner-scoped demo records.

This module does not infer pay, absences or legal violations. Approved records,
observations and missing values remain distinct throughout the calculation.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta
import re
import unicodedata
from zoneinfo import ZoneInfo

from fastapi import HTTPException


KST = ZoneInfo('Asia/Seoul')
CLOCK = r'(?:(오전|오후)\s*)?(\d{1,2})\s*(?::\s*(\d{2})(?!\d)|시(?!간)\s*(?:(\d{1,2})\s*분)?)'


def correction_requested(text):
    subject = r'(?:근태|출퇴근|출근|퇴근|(?:근무|근로|휴게)\s*(?:시간|기록))'
    action = r'(?:정정|수정|고쳐|고치고|바꿔|바꾸고)'
    if re.search(r'규정|근거|원문|절차|방법|기준|어떻게|상태|현황|신청\s*내역|취소|하지\s*마|말고|근무표|유연\s*근무', text):
        return False
    return bool(re.search(subject + r'.{0,32}' + action, text)
                or re.search(action + r'할\s*' + subject, text))


def stamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None or parsed.second or parsed.microsecond:
            return None
        return parsed.astimezone(KST)
    except (TypeError, ValueError):
        return None


def interval(start, end, pause, day):
    """Return exact whole minutes only when every required input is known."""
    first, last = stamp(start), stamp(end)
    issues = []
    if (start and not first) or (end and not last):
        issues.append('출퇴근 시각 형식·시간대 확인')
    if type(pause) is not int or not 0 <= pause < 1440:
        issues.append('휴게시간 미확인·범위 확인')
    if first and first.date().isoformat() != day:
        issues.append('출근일·근무일 불일치')
    elapsed = int((last-first).total_seconds()//60) if first and last else None
    if elapsed is not None and not 0 < elapsed <= 1440:
        issues.append('출퇴근 순서·24시간 이내 여부 확인')
    if elapsed is not None and type(pause) is int and pause >= elapsed:
        issues.append('휴게시간이 출퇴근 간격 이상')
    minutes = elapsed-pause if first and last and not issues else None
    return first, last, elapsed, minutes, issues


def mobile_times(day, observation, schedule):
    start = f"{day}T{observation['start']}:00+09:00" if observation.get('start') else None
    end = f"{day}T{observation['end']}:00+09:00" if observation.get('end') else None
    # Only a known overnight schedule can disambiguate a clock-only observation.
    planned_end = stamp(schedule.get('planned_end'))
    first, last = stamp(start), stamp(end)
    if first and last and last < first and planned_end and planned_end.date().isoformat() > day:
        end = (last+timedelta(days=1)).isoformat()
    return start, end


def apply_shift_changes(planned, records, period):
    approved = defaultdict(list)
    for row in records:
        day = row.get('worked_on')
        if row.get('approval_status') == 'approved' and isinstance(day, str) and day.startswith(period + '-'):
            approved[day].append(row)

    schedules = dict(planned)
    for day, changes in approved.items():
        row = changes[0]
        start, end = row.get('planned_start'), row.get('planned_end')
        day_type, pause = row.get('day_type'), row.get('break_minutes')
        _, _, _, minutes, _ = interval(start, end, pause, day)
        valid = (day_type in ('workday', 'holiday') and minutes is not None
                 or day_type == 'off' and start is None and end is None and pause == 0)
        if len(changes) != 1 or not valid or not row.get('source_revision'):
            schedules[day] = dict(schedules.get(day, dict(worked_on=day, day_type='unknown',
                planned_start=None, planned_end=None, break_minutes=None)), shift_change_unverified=True)
            continue
        # An approved change replaces the schedule, including its break and half-day boundaries.
        schedules[day] = dict(row, approved_shift_change=True)
    return schedules


def analyze(context, conn=None, *, planned=None):
    from . import hr_employee_work as work

    raw = context.raw(conn=conn)
    if planned is None:
        planned = work.schedules(context, conn)
    actual, mobile = defaultdict(list), defaultdict(list)
    for row in raw['attendance_records']:
        if row['worked_on'].startswith(context.period):
            actual[row['worked_on']].append(row)
    for row in context.records('mobile', conn=conn, default=[]):
        if row['day'].startswith(context.period):
            mobile[row['day']].append(row)
    corrections = {day: row for day, row in context.records('attendance_corrections', conn=conn, default={}).items()
                   if day.startswith(context.period)}
    closed_days = {row['complete_through'] for row in raw['attendance_periods']
                   if row['period'] == context.period and row['status'] == 'closed_to_date' and row.get('complete_through')}
    closed = next(iter(closed_days)) if len(closed_days) == 1 else None
    through = min(context.as_of.isoformat(), max((closed or '', *actual, *mobile, *corrections)))
    result = []
    for day in sorted(set(planned) | set(actual) | set(mobile) | set(corrections)):
        if day > through:
            continue
        schedule = planned.get(day, {})
        has_evidence = day in actual or day in mobile or day in corrections
        if schedule.get('day_type') == 'off' and not has_evidence:
            continue
        records, observations = actual[day], mobile[day]
        correction = corrections.get(day)
        record = records[0] if len(records) == 1 else None
        observation = observations[0] if len(observations) == 1 else None
        flags = []
        if not schedule or schedule.get('day_type') == 'off':
            flags.append('근무표·근무일 구분 확인')
        if len(records) > 1 and not correction:
            flags.append('근태 원장 중복 확인')
        if len(observations) > 1:
            flags.append('모바일 관측 중복 확인')
        if len(closed_days) > 1:
            flags.append('마감 기준 중복 확인')
        start = end = approved_minutes = None
        pause = schedule.get('break_minutes')
        approved = False
        authority = '확인 대기'
        if correction:
            start, end = correction.get('start'), correction.get('end')
            pause, approved_minutes = correction.get('break_minutes'), correction.get('minutes')
            authority, approved = '정정 승인 원장', True
        elif record:
            start, end = record.get('check_in_at'), record.get('check_out_at')
            pause = record.get('break_minutes')
            approved = record.get('approval_status') == 'approved'
            approved_minutes = record.get('actual_minutes') if approved else None
            authority = '마감 원장' if approved and closed and day <= closed else '승인 원장·미마감' if approved else '근태 승인 대기'
            if not approved:
                flags.append('근태 승인 대기')
        elif not records and observation:
            start, end = mobile_times(day, observation, schedule)
            pause = observation.get('break_minutes')
            authority = '모바일 시연 관측'
        first, last, elapsed, calculated, issues = interval(start, end, pause, day)
        flags.extend(issues)
        if not start and not end and len(records) <= 1 and len(observations) <= 1:
            flags.append('출퇴근 모두 누락·결근 여부 확인')
        elif not start or not end:
            flags.append('출근 누락' if not start else '퇴근 누락')
        planned_start, planned_end = stamp(schedule.get('planned_start')), stamp(schedule.get('planned_end'))
        if schedule.get('shift_change_unverified'):
            flags.append('승인 교대 변경 시각 확인')
        elif first and planned_start and first > planned_start:
            flags.append('지각 가능')
        if last and planned_end and last < planned_end and not schedule.get('shift_change_unverified'):
            flags.append('조퇴 가능')
        minutes = calculated
        if approved and (type(approved_minutes) is not int or approved_minutes < 0):
            flags.append('승인 실근로시간 미확인')
        elif approved and calculated is not None and approved_minutes != calculated:
            flags.append('승인시간·출퇴근 계산 불일치')
            minutes = None
        if not schedule or schedule.get('day_type') == 'off':
            minutes = None
        confirmed = bool(approved and minutes is not None and type(approved_minutes) is int
                         and approved_minutes == minutes and closed and day <= closed)
        result.append(dict(day=day, start=first.isoformat() if first else None, end=last.isoformat() if last else None,
                           minutes=minutes, calculated_minutes=calculated, elapsed_minutes=elapsed,
                           break_minutes=pause, authority=authority, confirmed=confirmed, flags=flags))
    return result, closed


def adjustment(context, values, conn=None):
    from . import hr_employee_work as work

    day = values['day']
    if day > str(context.as_of):
        raise HTTPException(422, '근태 정정은 오늘까지의 근무일을 입력해 주세요.')
    ctx = work.WorkContext(context.session, context.identity, '', day[:7], context.as_of)
    schedule = work.schedules(ctx, conn).get(day)
    if not schedule or schedule['day_type'] not in {'workday','holiday'} or schedule.get('shift_change_unverified'):
        raise HTTPException(422, '해당 날짜의 승인 근무표 또는 시연 근무표를 먼저 확인해 주세요.')
    rows, _ = analyze(ctx, conn)
    previous = next((row for row in rows if row['day'] == day), {})
    start, end = previous.get('start'), previous.get('end')
    if values.get('check_in'):
        start = f"{day}T{values['check_in']}:00+09:00"
    if values.get('check_out'):
        end_day = values.get('end_day')
        if not end_day:
            end_day = end[:10] if end else (schedule.get('planned_end') or day)[:10]
            if end_day != day:
                first = stamp(start)
                same_day_end = stamp(f"{day}T{values['check_out']}:00+09:00")
                if first and same_day_end and same_day_end > first:
                    end_day = day
        end = f"{end_day}T{values['check_out']}:00+09:00"
    elif values.get('end_day') and end:
        end = f"{values['end_day']}T{end[11:]}"
    if not start or not end:
        raise HTTPException(422, '기존 기록으로 채울 수 없는 출근·퇴근 시각을 모두 입력해 주세요.')
    if end[:10] not in {day, (date.fromisoformat(day)+timedelta(days=1)).isoformat()}:
        raise HTTPException(422, '퇴근일은 대상 근무일 또는 다음 날로 확인해 주세요.')
    if end[:10] > str(context.as_of):
        raise HTTPException(422, '미래 날짜의 퇴근 기록은 정정할 수 없어요.')
    pause = int(values['break_minutes']) if 'break_minutes' in values else previous.get('break_minutes', schedule.get('break_minutes'))
    first, last, _, minutes, issues = interval(start, end, pause, day)
    if issues or minutes is None:
        raise HTTPException(422, '출퇴근 순서와 휴게시간을 확인해 주세요. 자정을 넘겼다면 퇴근일도 입력해 주세요. ' + ' · '.join(issues))
    return dict(start=first.isoformat(), end=last.isoformat(), minutes=minutes, break_minutes=pause)


def chat_values(text, as_of, existing=None):
    """Extract only explicit attendance fields; never invent missing clock values."""
    from . import hr_employee_work as work

    text = unicodedata.normalize('NFKC', text).strip()
    values = {}
    dates = work.date_mentions(text, as_of)
    # A date following 퇴근일 belongs to that field, not to the target workday.
    end_label = re.search(r'퇴근일\s*(?:[:=：]|은|는)?\s*([^,;\n]+)', text)
    if end_label:
        end_dates = work.date_mentions(end_label[1], as_of)
        if end_dates:
            values['end_day'] = str(end_dates[0])
        dates = work.date_mentions(text[:end_label.start()], as_of)
    if dates:
        values['day'] = str(dates[0])
    for key, label in (('check_in', '출근'), ('check_out', '퇴근')):
        pattern = rf'(?:정정\s*)?{label}(?:\s*(?:시각|시간))?\s*(?:[:=：]|은|는|을|를)?\s*{CLOCK}'
        matches = list(re.finditer(pattern, text))
        if not matches:
            continue
        normalized = set()
        for match in matches:
            meridiem, hour, colon, korean = match.groups()
            hour, minute = int(hour), int(colon or korean or 0)
            if meridiem:
                if not 1 <= hour <= 12:
                    raise HTTPException(422, '오전·오후 시각은 1시부터 12시까지 입력해 주세요.')
                hour = hour % 12 + (12 if meridiem == '오후' else 0)
            if not 0 <= hour <= 23 or not 0 <= minute <= 59:
                raise HTTPException(422, '출퇴근 시각을 확인해 주세요. 예: 퇴근 18:00')
            normalized.add(f'{hour:02d}:{minute:02d}')
        if len(normalized) != 1:
            raise HTTPException(422, '출근과 퇴근은 각각 하나의 정정 시각을 입력해 주세요.')
        values[key] = normalized.pop()
    pauses = set()
    for pause in re.finditer(r'(?:정정\s*)?휴게(?:\s*시간)?\s*(?:[:=：]|은|는)?\s*(?:(\d+)\s*시간(?:\s*(\d+)\s*분)?|(\d+)\s*분)', text):
        pauses.add(int(pause[1])*60+int(pause[2] or 0) if pause[1] is not None else int(pause[3]))
    if len(pauses) > 1:
        raise HTTPException(422, '정정할 휴게시간은 하나의 값으로 입력해 주세요.')
    if pauses:
        values['break_minutes'] = str(pauses.pop())
    if reason := re.search(r'(?:신청\s*)?(?:사유|이유)\s*(?:[:=：]|은|는)?\s+([^\n]+)', text):
        values['reason'] = re.sub(r'(?:입니다|이에요|예요|이야)[.! ]*$', '', reason[1]).strip()
    elif reason := re.search(r'(?:신청\s*)?(?:사유|이유)\s*[:=：]\s*([^\n]+)', text):
        values['reason'] = reason[1].strip()
    day = values.get('day') or (existing or {}).get('day')
    if re.search(r'다음\s*날|익일', text) and values.get('check_out'):
        if not day:
            raise HTTPException(422, '다음 날 퇴근을 기록할 대상 근무일을 먼저 알려 주세요.')
        values['end_day'] = str(date.fromisoformat(day)+timedelta(days=1))
    return values


def supplied_calculation(context):
    """Calculate explicitly supplied times without substituting any ledger values."""
    from . import hr_employee_work as work

    text = context.question
    if not re.search(CLOCK, text) or not re.search(r'출근|퇴근|[~∼]|부터', text):
        return None
    values = chat_values(text, context.as_of, {'day':str(context.as_of)})
    if not values.get('check_in') and not values.get('check_out'):
        match = re.search(rf'({CLOCK})\s*[~∼]\s*({CLOCK})', text)
        if match:
            values.update(chat_values('출근 '+match[1]+' 퇴근 '+match[6], context.as_of))
    missing = [label for key, label in (('check_in','출근 시각'), ('check_out','퇴근 시각'), ('break_minutes','휴게시간')) if key not in values]
    next_day = bool(re.search(r'다음\s*날|익일', text))
    if not values.get('day') and (context.period != context.as_of.strftime('%Y-%m')
            or (values.get('end_day') and not next_day)):
        missing.append('대상일')
    source = [work.basis('사용자가 입력한 출퇴근·휴게시간')]
    if missing:
        return work.answer('근무시간 계산에 필요한 값', ', '.join(missing)+'을 알려 주세요. 출근·퇴근·휴게를 한 문장에 함께 보내 주세요. 예: 근무시간 출근 09:00 퇴근 18:00 휴게 1시간 계산해줘.', sources=source)
    day = values.get('day', str(context.as_of))
    end_day = values.get('end_day', day)
    start, end = f"{day}T{values['check_in']}:00+09:00", f"{end_day}T{values['check_out']}:00+09:00"
    _, _, elapsed, minutes, issues = interval(start, end, int(values['break_minutes']), day)
    if issues:
        return work.answer('근무시간 입력 확인', ' · '.join(issues)+'. 자정을 넘긴 근무는 대상일과 다음 날 퇴근 여부를 함께 알려 주세요.', sources=source)
    start_display, end_display = values['check_in'], values['check_out']
    if values.get('day'):
        start_display, end_display = f'{day} {start_display}', f'{end_day} {end_display}'
    elif day != end_day:
        end_display = f'다음 날 {end_display}'
    return work.answer('입력한 근무시간 계산',
        f"출퇴근 간격 {work.duration(elapsed)} − 휴게 {work.duration(int(values['break_minutes']))} = 실근로 {work.duration(minutes)}입니다.",
        sources=source, tables=[work.grid('입력시간 계산', ('출근일·시각','퇴근일·시각','출퇴근 간격','휴게','실근로'),
            [(start_display,end_display,work.duration(elapsed),
              work.duration(int(values['break_minutes'])),work.duration(minutes))])])
