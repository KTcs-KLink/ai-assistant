"""Seed only the isolated local attendance-close preview with fictional records."""
from pathlib import Path
from uuid import uuid4

from server import hr_identity, hr_work_store as store


ROOT = Path(__file__).resolve().parents[1]


def seed_cases():
    with hr_identity.connect() as conn:
        identity = dict(conn.execute('SELECT * FROM accounts WHERE username=?', ('hr.a',)).fetchone())

    with store.connection(write=True) as conn:
        if store.records(identity, 'attendance_close_scenario', conn=conn, default={}):
            return
        owner = identity['id']

        def document(template, status, fields):
            item = uuid4().hex
            conn.execute('INSERT INTO hr_work_item VALUES (?,?,?,?,?,?,?)',
                         (item, owner, template, store.encode(fields), status, 2 if status == 'submitted' else 3, store.timestamp()))
            states = ('draft', 'submitted') if status == 'submitted' else ('draft', 'submitted', 'approved')
            for state in states:
                store.event(conn, item, state)
            return item

        document('attendance_fix', 'submitted', dict(day='2026-11-17', check_in='09:00', reason='시연 출근 기록 정정'))
        applied = document('attendance_fix', 'approved', dict(day='2026-11-18', check_out='18:00', reason='시연 퇴근 기록 정정'))
        document('leave_request', 'approved', dict(start='2026-11-19', end='2026-11-19',
                 leave_kind='연차', leave_unit='오후 반차', reason='시연 승인 반차'))
        store.save_record(conn, owner, 'attendance_corrections', {'2026-11-18': dict(
            start='2026-11-18T09:00:00+09:00', end='2026-11-18T18:00:00+09:00', minutes=480,
            break_minutes=60, request_id=applied)})

        observations = {row['day']: row for row in store.records(identity, 'mobile', conn=conn)}
        for day, start, end in [('2026-11-19','09:00','13:00'), ('2026-11-20','10:00','19:00'),
                                ('2026-11-24','09:00','18:00')]:
            observations[day] = dict(day=day, start=start, end=end, break_minutes=0 if day == '2026-11-19' else 60)
        store.save_record(conn, owner, 'mobile', list(observations.values()))
        trips = store.records(identity, 'trips', conn=conn)
        store.save_record(conn, owner, 'trips', [dict(trip, attendance_coverage='full_day')
                          if trip['id'] == 'TRIP-DEMO-01' else trip for trip in trips])
        store.save_record(conn, owner, 'attendance_shift_changes', [dict(worked_on='2026-11-20',
                          approval_status='approved', day_type='workday', planned_start='2026-11-20T10:00:00+09:00',
                          planned_end='2026-11-20T19:00:00+09:00', break_minutes=60, source_revision='close-demo-shift-v1')])
        store.save_record(conn, owner, 'attendance_close_scenario', {'version': 1})


def main():
    directory = hr_identity.DIRECTORY.resolve()
    if not directory.is_relative_to((ROOT/'.demo-logs').resolve()) or directory.name != 'attendance-close-personal':
        raise SystemExit('근태 마감 전용 시연 저장소 경로를 확인해 주세요.')
    hr_identity.provision()
    seed_cases()
    print('근태 마감 전용 시연 기록을 준비했습니다.')


if __name__ == '__main__':
    main()
