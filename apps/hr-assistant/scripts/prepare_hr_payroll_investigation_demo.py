"""Install fictional payment lines in this checkout's private demo store."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from server import calculation_data, hr_identity, hr_work_store


SCENARIOS = (
    ('hr.a', 'complete', dict(period='2026-10', through='2026-10-31', kind='야간', amount=10000)),
    ('hr.b', 'missing_night', dict(period='2026-11', through='2026-11-13', kind='야간', amount=5000)),
)


def main():
    if (hr_identity.DIRECTORY.resolve() != (ROOT/'.demo-logs/unified/personal').resolve()
            or not ROOT.name.startswith('klink-hr-payroll-agent-')):
        raise SystemExit('수당 조사 전용 로컬 작업 폴더에서만 시연 자료를 준비해 주세요.')
    hr_identity.provision()
    for username, scenario, record in SCENARIOS:
        with hr_identity.connect() as conn:
            row = conn.execute('SELECT * FROM accounts WHERE username=? AND tenant_id=? AND scenario=? AND active=1',
                               (username, calculation_data.TENANT, scenario)).fetchone()
            if not row or row['employee_id'] != calculation_data.SCENARIOS[scenario][0]:
                raise SystemExit('시연 계정 범위를 확인할 수 없어요.')
            identity = dict(row)
        with hr_work_store.connection(write=True) as conn:
            paid = hr_work_store.records(identity, 'paid_allowances', conn=conn)
            existing = [item for item in paid if item['period'] == record['period'] and item['kind'] == record['kind']]
            if existing and existing != [record]:
                raise SystemExit('이미 작성된 시연 지급 기록이 있어 변경을 중단했어요.')
            if not existing:
                hr_work_store.save_record(conn, identity['id'], 'paid_allowances', [*paid, record])
    print('수당 일치, 차액, 누락 시간 세 가지 시연을 준비했어요.')


if __name__ == '__main__':
    main()
