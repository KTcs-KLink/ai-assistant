"""Verifiable local leave effects, committed with the existing demo approval.

These adapters write this checkout's synthetic store. They never call an HRIS,
external calendar, or hosted database. Durable receipts record actual effects.
"""
from datetime import date
import json

from fastapi import HTTPException

from . import hr_work_store as store


SCHEMA = '''CREATE TABLE IF NOT EXISTS hr_leave_execution (
    item TEXT PRIMARY KEY REFERENCES hr_work_item(id), owner TEXT NOT NULL REFERENCES accounts(id),
    receipt TEXT NOT NULL, updated_at TEXT NOT NULL)'''
PROVIDER = 'LOCAL_PERSONAL_SYNTHETIC'


def supported(row):
    return row['template'] == 'leave_request' and json.loads(row['fields']).get('leave_kind') == '연차'


def apply(context, item, values, allocation, before, conn):
    debit = sum(row[3] for row in allocation)
    by_day = {}
    for day, _, _, minutes in allocation:
        key = str(day)
        by_day[key] = by_day.get(key, 0)+minutes
    rows = [dict(day=day, minutes=minutes, unit=values.get('leave_unit') or '종일',
                 request_id=item['id'], classification='승인 연차', actual_work_minutes=None)
            for day, minutes in sorted(by_day.items())]
    entry = dict(id='leave:'+item['id'], start=values['start'], end=values['end'],
                 title='연차 · '+(values.get('leave_unit') or '종일')+' · 시연 승인',
                 blocks=True, source='LEAVE_APPROVAL', request_id=item['id'],
                 unit=values.get('leave_unit') or '종일', minutes=debit,
                 time_of_day_verified=False)
    receipt = dict(request_id=item['id'], approved_revision=item['revision']+1,
                   applied_at=store.timestamp(), provider=PROVIDER, synthetic=True,
                   external_system_connected=False, standard_day_minutes=before['standard_day_minutes'],
                   before_minutes=before['remaining_minutes'], debit_minutes=debit,
                   after_minutes=before['remaining_minutes']-debit,
                   ledger_entries=context.records('approved_leave',conn=conn,default={})[item['id']],
                   attendance=rows, calendar=entry, repair_count=0)
    write_secondary(context, receipt, conn)
    conn.execute('INSERT INTO hr_leave_execution VALUES (?,?,?,?)',
                 (item['id'], context.identity['id'], store.encode(receipt), receipt['applied_at']))


def write_secondary(context, receipt, conn):
    records = context.records('leave_attendance', conn=conn, default={})
    records[receipt['request_id']] = receipt['attendance']
    store.save_record(conn, context.identity['id'], 'leave_attendance', records)
    calendar = context.records('calendar', conn=conn)
    entry = receipt['calendar']
    calendar = [row for row in calendar if row.get('id') != entry['id']]
    calendar.append(entry)
    store.save_record(conn, context.identity['id'], 'calendar', calendar)


def actual_checks(context, receipt, conn):
    key = receipt['request_id']
    ledger = context.records('approved_leave', conn=conn, default={}).get(key, [])
    ledger_ok = bool(ledger) and ledger == receipt['ledger_entries']
    attendance = context.records('leave_attendance', conn=conn, default={}).get(key)
    calendar = [row for row in context.records('calendar', conn=conn) if row.get('id') == receipt['calendar']['id']]
    return dict(ledger=ledger_ok, attendance=attendance == receipt['attendance'],
                calendar=len(calendar) == 1 and calendar[0] == receipt['calendar'])


def step(key, title, state, detail):
    return dict(key=key, title=title, state=state, detail=detail)


def inspect(context, item_id, conn=None):
    if conn is None:
        with store.connection() as reader:
            return inspect(context, item_id, reader)
    row = store.owned(conn, context.identity, item_id)
    if not supported(row):
        raise HTTPException(404, '이 실행 내역은 연차 신청에서 제공해요.')
    base = dict(kind='leave_execution', item_id=item_id, revision=row['revision'],
                provider=PROVIDER, synthetic=True, access_scope='SELF', external_system_connected=False,
                application_status=row['status'], repair_available=False, impact=None)
    record = conn.execute('SELECT receipt FROM hr_leave_execution WHERE item=? AND owner=?',
                          (item_id, context.identity['id'])).fetchone()
    if row['status'] != 'approved':
        values = json.loads(row['fields'])
        impact, issues = None, []
        if row['status'] in {'draft', 'submitted'} and values.get('start') and values.get('end'):
            from . import hr_employee_work as work
            try:
                state, _, note, allocation = work.leave_assessment(
                    context, date.fromisoformat(values['start']), date.fromisoformat(values['end']), conn,
                    exclude_item=item_id, leave_unit=values.get('leave_unit',''), leave_minutes=values.get('leave_minutes',''))
                if state == '시연 조건 충족':
                    totals = context.leave_balance(context.as_of.strftime('%Y-%m'), conn)['totals']
                    debit = sum(part[3] for part in allocation)
                    impact = dict(before_minutes=totals['remaining_minutes'], debit_minutes=debit,
                                  after_minutes=totals['remaining_minutes']-debit,
                                  standard_day_minutes=totals['standard_day_minutes'], projected=True)
                else:
                    issues.append(note)
            except (ValueError, work.calculation_data.DataUnavailable):
                issues.append('현재 잔여량과 신청 조건을 다시 확인해 주세요.')
        received = row['status'] == 'submitted'
        terminal = row['status'] in {'returned', 'cancelled'}
        return dict(base, status='stopped' if terminal else 'awaiting_approval', impact=impact, issues=issues,
                    steps=[step('submission', '신청 내용 확인·접수', 'done' if received else 'waiting', store.STATUS[row['status']]),
                           step('approval', '인사 시연 승인', 'waiting', '승인 전에는 원장·근태·일정을 반영하지 않습니다.'),
                           *[step(key, title, 'waiting', '시연 승인 후 반영 예정') for key, title in
                             [('ledger', '연차 원장'), ('attendance', '휴가 근태기록'), ('calendar', '개인 일정')]]])
    if not record:
        return dict(base, status='not_recorded', issues=['이 기능 도입 전 승인 기록으로 자동반영 영수증이 없습니다.'],
                    steps=[step('approval', '인사 시연 승인', 'done', '기존 승인 상태'),
                           step('receipt', '자동반영 기록', 'waiting', '이 기능에서 새로 승인한 신청부터 기록합니다.')])
    receipt = json.loads(record['receipt'])
    checks = actual_checks(context, receipt, conn)
    completed = all(checks.values())
    return dict(base, status='completed' if completed else 'needs_repair',
                repair_available=checks['ledger'] and not completed,
                impact={key: receipt[key] for key in ('before_minutes','debit_minutes','after_minutes','standard_day_minutes')},
                applied_at=receipt['applied_at'], repair_count=receipt['repair_count'],
                issues=[] if completed else ['반영 기록을 대조한 결과 일부 항목이 맞지 않습니다.'],
                steps=[step('submission', '신청 내용 확인·접수', 'done', '확인한 신청 접수'),
                       step('approval', '인사 시연 승인', 'done', '기존 인사 검토 경로에서 승인'),
                       *[step(key, title, 'done' if checks[key] else 'error',
                              '실제 저장 기록 대조 완료' if checks[key] else '저장 기록 불일치 · 확인 필요')
                         for key, title in [('ledger','연차 원장'),('attendance','휴가 근태기록'),('calendar','개인 일정')]]])


def repair(context, item_id, revision):
    with store.connection(write=True) as conn:
        row = store.owned(conn, context.identity, item_id)
        if not supported(row) or row['status'] != 'approved' or row['revision'] != revision:
            raise HTTPException(409, '현재 승인 상태와 문서 버전을 다시 확인해 주세요.')
        record = conn.execute('SELECT receipt FROM hr_leave_execution WHERE item=? AND owner=?',
                              (item_id, context.identity['id'])).fetchone()
        if not record:
            raise HTTPException(409, '복구에 필요한 원래 반영 기록이 없습니다. 인사 검토가 필요해요.')
        receipt = json.loads(record['receipt'])
        checks = actual_checks(context, receipt, conn)
        if not checks['ledger']:
            raise HTTPException(409, '연차 원장이 달라 재승인 검토가 필요해요. 임의로 차감·복원하지 않았습니다.')
        if not all(checks.values()):
            write_secondary(context, receipt, conn)
            receipt['repair_count'] += 1
            conn.execute('UPDATE hr_leave_execution SET receipt=?,updated_at=? WHERE item=? AND owner=?',
                         (store.encode(receipt), store.timestamp(), item_id, context.identity['id']))
        return inspect(context, item_id, conn)
