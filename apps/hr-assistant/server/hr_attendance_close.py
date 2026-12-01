"""Reconcile attendance close actions using only the signed-in employee's records."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import calculation_data, hr_attendance, hr_attendance_close_tool, hr_employee_work as work
from . import hr_work_store as store


TITLE = '근태 마감 도우미'
PUNCH_FLAGS = {'출근 누락', '퇴근 누락', '출퇴근 모두 누락·결근 여부 확인', '지각 가능', '조퇴 가능'}
CORRECTABLE = PUNCH_FLAGS | {'출퇴근 순서·24시간 이내 여부 확인', '휴게시간이 출퇴근 간격 이상',
                            '휴게시간 미확인·범위 확인'}


@dataclass
class Action:
    day: str
    flags: list[str]
    start: str | None = None
    end: str | None = None
    basis: str = ''
    draft_allowed: bool = False
    document: dict | None = None

    @property
    def next_step(self):
        if self.document:
            return '신청서 보완' if self.document['status'] == 'returned' else '작성 계속'
        return '실제 시각을 확인하고 정정 신청' if self.draft_allowed else '근태 담당자에게 확인'


def approved_leave_by_day(documents, window):
    units = defaultdict(set)
    for doc in documents:
        if doc['template'] != 'leave_request' or doc['status'] != 'approved':
            continue
        values = doc['values']
        unit = values.get('leave_unit', '').replace(' ', '') or '종일'
        if unit not in {'오전반차', '오후반차', '종일'}:
            continue
        first, last = values.get('start', ''), values.get('end', '')
        for offset in range((window.end - window.start).days + 1):
            day = str(window.start + timedelta(days=offset))
            if first <= day <= last:
                units[day].add(unit)
    return units


def correction_documents(documents):
    latest = {}
    for doc in documents:
        if doc['template'] != 'attendance_fix' or doc['status'] == 'cancelled':
            continue
        day = doc['values'].get('day')
        if not day:
            continue
        previous = latest.get(day)
        if (previous is None
                or doc['status'] == 'submitted' and previous['status'] != 'submitted'
                or doc['status'] == 'returned' and previous['status'] == 'draft'):
            latest[day] = doc
    return latest


def apply_exceptions(row, schedule, leave, trips):
    flags = [flag for flag in row['flags'] if flag != '근태 승인 대기']
    day = row['day']
    if schedule.get('shift_change_unverified'):
        return ['승인 교대 변경 시각 확인'], None
    if not flags:
        return flags, None

    approved_trips = [trip for trip in trips if trip.get('status') == '승인'
                      and trip.get('start', '') <= day <= trip.get('end', '')]
    full_trip = any(trip.get('attendance_coverage') == 'full_day' for trip in approved_trips)
    if '종일' in leave or full_trip:
        # Full-day authorized absence accounts for missing office punches. Keep unrelated integrity issues.
        if not row['start'] and not row['end']:
            return [flag for flag in flags if flag not in PUNCH_FLAGS], 'trip' if full_trip else 'leave'
    elif approved_trips and any(flag in PUNCH_FLAGS for flag in flags):
        return ['출장 승인 기록 있음 · 출퇴근 예외 적용 시간 확인'], None

    planned_in, planned_out = (hr_attendance.stamp(schedule.get(key)) for key in ('planned_start', 'planned_end'))
    observed_in, observed_out = (hr_attendance.stamp(row[key]) for key in ('start', 'end'))
    uncovered = False
    cleared = False
    for unit, flag, boundary_key, recorded in (
        ('오전반차', '지각 가능', 'am_leave_end', observed_in),
        ('오후반차', '조퇴 가능', 'pm_leave_start', observed_out),
    ):
        if unit not in leave or flag not in flags:
            continue
        boundary = hr_attendance.stamp(schedule.get(boundary_key))
        if not (planned_in and planned_out and boundary and planned_in < boundary < planned_out):
            flags[flags.index(flag)] = '반차 승인 기록 있음 · 복귀 또는 퇴근 기준 시각 확인'
            uncovered = True
        elif recorded and (recorded <= boundary if unit == '오전반차' else recorded >= boundary):
            flags.remove(flag)
            cleared = True
    return flags, 'half_day' if cleared and not uncovered else None


def collect(context, window):
    # Read all records together so an approval and its applied correction cannot be observed separately.
    periods = sorted({(window.start + timedelta(days=offset)).strftime('%Y-%m')
                      for offset in range((window.end - window.start).days + 1)})
    contexts = (work.WorkContext(context.session, context.identity, context.question, period, context.as_of)
                for period in periods)
    with store.connection(write=True) as conn:
        documents = store.attendance_close_documents(context.identity, conn)
        return reconcile(context.identity, contexts, window, conn, documents)


def reconcile(identity, contexts, window, conn, documents):
    """Apply identical record and approval rules in employee and reviewer views."""
    stats = Counter()
    actions = []
    reviewed = []
    unavailable = []
    now = datetime.now(hr_attendance.KST)
    leave = approved_leave_by_day(documents, window)
    corrections = correction_documents(documents)
    applied = store.records(identity, 'attendance_corrections', conn=conn, default={})
    trips = store.records(identity, 'trips', conn=conn, default=[])
    for ctx in contexts:
        try:
            ctx.raw(conn=conn)
            schedules = work.schedules(ctx, conn)
            rows, _ = hr_attendance.analyze(ctx, conn, planned=schedules)
        except calculation_data.DataUnavailable:
            unavailable.append(ctx.period)
            continue
        for row in rows:
            day = row['day']
            if not str(window.start) <= day <= str(window.end):
                continue
            schedule = schedules.get(day, {})
            scheduled_end = hr_attendance.stamp(schedule.get('planned_end'))
            if scheduled_end and scheduled_end > now:
                continue
            reviewed.append(day)
            known_shift = schedule.get('approved_shift_change', False)
            if known_shift:
                stats['shift_change'] += 1
            doc = corrections.get(day)
            if doc and doc['status'] == 'submitted':
                stats['pending_correction'] += 1
                continue
            flags, covered = apply_exceptions(row, schedule, leave[day], trips)
            if covered:
                stats[covered] += 1
            if doc and doc['status'] == 'approved':
                if applied.get(day, {}).get('request_id') != doc['id']:
                    flags = ['시연 승인 기록과 근태 원장 반영 확인']
                elif not flags:
                    stats['applied_correction'] += 1
            editable = doc if doc and (doc['status'] == 'returned' or doc['status'] == 'draft' and flags) else None
            if editable and editable['status'] == 'returned':
                flags = ['정정 신청 보완 요청', *flags]
            if flags:
                source = '승인된 교대 변경' if known_shift else '본인 근무표'
                actions.append(Action(day, flags, row['start'], row['end'], f"{row['authority']} · {source}",
                                      all(reason in CORRECTABLE for reason in flags), editable))
    reviewed_set = set(reviewed)
    for day, document in corrections.items():
        if str(window.start) <= day <= str(window.end) and day not in reviewed_set and document['status'] == 'returned':
            actions.append(Action(day, ['정정 신청 보완 요청'], basis='본인 정정 결재 내역', document=document))
    actions.sort(key=lambda item: item.day)
    return actions, stats, reviewed, unavailable


def open_prompt(day):
    return f'{day} 근태 마감 정정 열어줘'


def result_for(context, window, selected=None):
    actions, stats, days, unavailable = collect(context, window)
    sources = [work.basis(work.DB + ' · 출퇴근 원장과 확정 근무표'),
               work.basis(work.DB + ' · 승인 반차·출장·교대 변경'),
               work.basis(work.DB + ' · 정정 신청 결재 상태와 반영 원장')]
    if selected:
        chosen = next((item for item in actions if item.day == str(selected)), None)
        if chosen and chosen.document:
            doc = chosen.document
            draft = dict(store.make_draft('attendance_fix', doc['values']), id=doc['id'], revision=doc['revision'])
            return work.answer('근태 정정 신청서', '저장한 신청서를 열었어요. 보완한 내용을 확인한 뒤 제출해 주세요.', draft=draft, sources=sources)
        if chosen and chosen.draft_allowed:
            if set(chosen.flags) == {'퇴근 누락'}:
                instruction = '실제 퇴근 시각과 신청 사유를 알려 주세요.'
            elif set(chosen.flags) == {'출근 누락'}:
                instruction = '실제 출근 시각과 신청 사유를 알려 주세요.'
            else:
                instruction = '실제 기록을 확인하고 정정할 시각 또는 휴게시간과 신청 사유를 알려 주세요.'
            return work.answer('근태 정정 신청서', f'{selected} 기록에서 확인한 항목은 {", ".join(chosen.flags)}입니다. {instruction}',
                               draft=store.make_draft('attendance_fix', {'day': str(selected)}), sources=sources)
        message = ('확인 가능한 정정 항목이 바뀌었어요. 최근 결재 상태와 근태 기록을 다시 확인해 주세요.' if days
                   else '이 날짜에 대조할 근태 자료를 확인하지 못했어요.')
        return work.answer(TITLE, message, sources=sources, followups=[hr_attendance_close_tool.QUICK_PROMPT])

    text = (f'{days[0]}부터 {days[-1]}까지 조회한 기록에서 직접 처리할 항목은 {len(actions)}건입니다.' if days
            else '이 기간에 대조할 본인 근태 자료를 확인하지 못했어요.')
    if not days and actions:
        text += f' 결재 내역에서 보완할 신청 {len(actions)}건을 찾았어요.'
    if unavailable:
        text += ' ' + ', '.join(unavailable) + ' 기준월 자료는 미확인입니다.'
    if days and days[-1] < str(window.end):
        text += f' {days[-1]} 이후 기록은 확인 범위 밖이에요.'
    if days and not actions:
        text += ' 조회한 범위에서 지금 할 일은 없어요.'
    checked_exceptions = stats['half_day'] + stats['leave'] + stats['trip']
    notes = []
    if checked_exceptions:
        notes.append(f'승인 반차·출장 등 예외 대조 {checked_exceptions}건')
    if stats['shift_change']:
        notes.append(f'승인 교대 변경 적용 {stats["shift_change"]}건')
    if stats['pending_correction'] or stats['applied_correction']:
        notes.append(f'결재 중 {stats["pending_correction"]}건, 반영 완료 {stats["applied_correction"]}건 확인')
    if notes:
        text += ' ' + ' · '.join(notes) + '.'
    table = work.grid('내가 처리할 근태', ('대상일', '확인할 내용', '출근', '퇴근', '기록 출처', '다음 행동'),
        [(item.day, ' · '.join(item.flags), work.clock_time(item.start), work.clock_time(item.end), item.basis, item.next_step)
         for item in actions])
    return work.answer(TITLE, text, tables=[table] if actions else [], sources=sources,
        followups=[open_prompt(item.day) for item in actions if item.draft_allowed or item.document],
        close_review=dict(start_day=str(window.start), end_day=str(window.end), days_checked=len(days),
                          actionable_days=len(actions), sources_checked=['attendance', 'approved_leave', 'approved_trips',
                          'approved_shift_changes', 'correction_status'], reconciled=dict(stats)))
