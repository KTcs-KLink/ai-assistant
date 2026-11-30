"""Read-only attendance close queue for the existing demo HR reviewers."""
from collections import Counter

from . import calculation_data, hr_attendance_close, hr_attendance_close_tool
from . import hr_employee_work as work
from . import hr_identity, hr_work_store as store


STATUSES = ('pending_review', 'verify', 'not_submitted', 'awaiting_employee')


def review_month(period, as_of):
    period = period or as_of.strftime('%Y-%m')
    window = hr_attendance_close_tool.period_window('', as_of, period)
    first, last = str(window.start), str(window.end)
    items = []
    departments = set()
    employees_checked = 0
    counts = dict.fromkeys(STATUSES, 0)
    reconciled = Counter()

    with store.connection() as conn:
        conn.execute('BEGIN')
        roster = conn.execute('''SELECT id, username, tenant_id, employee_id, scenario
            FROM accounts WHERE tenant_id=? AND active=1 ORDER BY username''', (calculation_data.TENANT,)).fetchall()
        for account in roster:
            identity = dict(account)
            profile = store.records(identity, 'profile', conn=conn, default={})
            documents = store.attendance_close_documents(identity, conn, include_drafts=False)
            contexts = []
            department = profile.get('department')
            try:
                raw = hr_identity.attendance_review_snapshot(conn, identity, period)
            except calculation_data.DataUnavailable:
                pass
            else:
                if not department:
                    department = raw['employees'][0].get('department_id')
                contexts.append(work.WorkContext({}, identity, '', period, as_of, snapshots={period: raw}))
            department = department or '부서 미확인'
            departments.add(department)
            employee = dict(applicant=identity['username'], department=department)
            actions, stats, days, _ = hr_attendance_close.reconcile(identity, contexts, window, conn, documents)
            reconciled.update(stats)
            employees_checked += bool(days)

            pending = [(doc['values'].get('day', ''), doc) for doc in documents
                       if doc['template'] == 'attendance_fix' and doc['status'] == 'submitted']
            same_day = Counter(day for day, _ in pending)
            for day, doc in pending:
                if not isinstance(day, str) or not first <= day <= last:
                    continue
                approval = dict(id=doc['id'], revision=doc['revision'], status=doc['status'],
                                title=doc['title'], status_label=doc['status_label'])
                reason = '같은 날짜의 정정 신청 중복 확인' if same_day[day] > 1 else '근태 정정 신청 접수'
                items.append(dict(employee, day=day, status='pending_review', reasons=[reason],
                                  basis='정정 결재 내역', approval=approval))

            for action in actions:
                if action.document and action.document['status'] == 'returned':
                    status = 'awaiting_employee'
                else:
                    status = 'not_submitted' if action.draft_allowed else 'verify'
                items.append(dict(employee, day=action.day, status=status, reasons=action.flags, basis=action.basis))

            if not days:
                items.append(dict(employee, day=None, status='verify', reasons=['이 기준월에 대조할 근태 자료 미확인'],
                                  basis='출퇴근 원장과 근무표'))

    items.sort(key=lambda row: (STATUSES.index(row['status']), row['day'] or '', row['applicant']))
    for row in items:
        counts[row['status']] += 1
    return dict(period=period, through=last, employees_in_scope=len(roster), employees_checked=employees_checked,
                departments=sorted(departments), counts=counts, items=items, reconciled=dict(reconciled), synthetic=True)
