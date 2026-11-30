"""Approval, effective-dated postings, and notices for the local HR demo."""

from collections import Counter
from datetime import date
import json
import re
from uuid import uuid4

from fastapi import HTTPException

from . import calculation_data, hr_preflight, hr_work_store as store


DEPARTMENTS = ('경영지원팀', '업무지원팀', '운영지원팀', '고객지원팀', '데이터운영팀', '인재개발팀')
ASSIGNMENT_KEYS = ('department', 'position', 'role')
ASSIGNMENT_LABELS = ('부서', '직책', '직무')
EMPLOYEE_TASKS = {
    'read_notice': '내 발령 내용 확인',
    'prepare_handover': '인수인계할 업무 정리',
}
MAX_ROWS = 100
ACCOUNT_COLUMNS = 'id, username, tenant_id, employee_id, scenario, display_name AS name'
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS hr_appointment_batch (
        id TEXT PRIMARY KEY, creator TEXT NOT NULL, created_at TEXT NOT NULL,
        plans TEXT NOT NULL, submitted_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS hr_appointment_plan (
        item TEXT PRIMARY KEY REFERENCES hr_work_item(id),
        batch TEXT REFERENCES hr_appointment_batch(id), source_row INTEGER,
        effective_on TEXT NOT NULL, previous TEXT NOT NULL, target TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('pending','scheduled','applied','held','cancelled')),
        approved_at TEXT, applied_at TEXT, issue TEXT,
        notice_scope TEXT CHECK (notice_scope IN ('self','staff')), notice_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS hr_appointment_due ON hr_appointment_plan(state,effective_on)",
    """CREATE TABLE IF NOT EXISTS hr_appointment_event (
        id INTEGER PRIMARY KEY, item TEXT NOT NULL REFERENCES hr_appointment_plan(item),
        event TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS hr_appointment_employee_task (
        item TEXT NOT NULL REFERENCES hr_appointment_plan(item),
        task TEXT NOT NULL, completed_at TEXT NOT NULL, PRIMARY KEY (item,task))""",
)


def employees(conn):
    return {row['employee_id']: dict(row) for row in conn.execute(
        f'SELECT {ACCOUNT_COLUMNS} FROM accounts WHERE tenant_id=? AND active=1 ORDER BY employee_id',
        (calculation_data.TENANT,))}


def roster(as_of):
    with store.connection() as conn:
        rows = [dict(employee_id=person['employee_id'], name=person['name'],
                     current=snapshot(conn, person, as_of.isoformat()))
                for person in employees(conn).values()]
    return dict(employees=rows, departments=DEPARTMENTS, max_rows=MAX_ROWS, as_of=as_of.isoformat())


def snapshot(conn, identity, day):
    profile = store.records(identity, 'profile', conn=conn)
    assignments = store.records(identity, 'assignments', conn=conn, default=[])
    dated = [item for item in assignments if item['day'] <= day]
    source = max(dated, key=lambda item: item['day'], default=profile)
    return {key: source[key] for key in ASSIGNMENT_KEYS}


def projected(conn, identity, day):
    plan = conn.execute("""SELECT p.target,p.effective_on FROM hr_appointment_plan p
        JOIN hr_work_item w ON w.id=p.item WHERE w.owner=? AND p.state='scheduled'
        AND p.effective_on<? ORDER BY p.effective_on DESC LIMIT 1""", (identity['id'], day)).fetchone()
    actual = store.records(identity, 'assignments', conn=conn, default=[])
    if plan and all(row['day'] < plan['effective_on'] or row['day'] > day for row in actual):
        return json.loads(plan['target'])
    return snapshot(conn, identity, day)


def exists_on(conn, identity, day, exclude=''):
    if any(row['day'] == day for row in store.records(identity, 'assignments', conn=conn, default=[])):
        return True
    return conn.execute("""SELECT 1 FROM hr_appointment_plan p JOIN hr_work_item w ON w.id=p.item
        WHERE w.owner=? AND p.effective_on=? AND p.state!='cancelled' AND p.item!=?
        AND w.status IN ('submitted','approved') LIMIT 1""", (identity['id'], day, exclude)).fetchone() is not None


def log(conn, item, event, actor):
    conn.execute('INSERT INTO hr_appointment_event(item,event,actor,at) VALUES (?,?,?,?)',
                 (item, event, actor, store.timestamp()))


def inspect_rows(conn, raw_rows, as_of):
    from . import hr_employee_work as work

    accounts = employees(conn)
    rows = []
    for raw in raw_rows:
        employee_id = raw.get('employee_id', '').strip().upper()
        identity = accounts.get(employee_id)
        errors = list(raw.get('issues', ()))
        # Do not reuse raw input in responses when it failed the coded field checks.
        fields = {}
        if not identity:
            errors.append('등록된 시연 사번을 입력해 주세요.')
        try:
            fields = work.verify_fields('transfer', {key: raw.get(key, '') for key in ('day', *ASSIGNMENT_KEYS, 'reason')})
        except HTTPException as error:
            errors.append(str(error.detail))
        missing = work.missing_fields('transfer', fields)
        if 'position' not in fields:
            missing.append('새 직책')
        if missing and not errors:
            errors.append('누락 항목: ' + ', '.join(missing))
        if fields.get('department') and fields['department'] not in DEPARTMENTS:
            errors.append('시연 조직 목록에 있는 새 부서를 선택해 주세요.')
        if any(hr_preflight.PRIVATE.search(value) for value in fields.values()):
            fields = {}
            errors.append('발령 항목에는 개인정보나 인증정보를 입력할 수 없어요.')
        if fields.get('day') and date.fromisoformat(fields['day']) < as_of:
            errors.append('발령일은 오늘 이후로 지정해 주세요.')
        rows.append(dict(row=raw['row'], employee_id=identity['employee_id'] if identity else '',
                         employee=identity['name'] if identity else '', fields=fields, issues=errors))

    counts = Counter((row['employee_id'], row['fields']['day']) for row in rows
                     if row['employee_id'] and row['fields'].get('day'))
    earlier_in_batch = {}
    for row in sorted(rows, key=lambda item: item['fields'].get('day', '')):
        if row['issues']:
            continue
        fields = row['fields']
        identity = accounts[row['employee_id']]
        day = fields['day']
        if counts[row['employee_id'], day] > 1:
            row['issues'].append('같은 직원과 발령일이 파일에 중복돼요.')
        elif exists_on(conn, identity, day):
            row['issues'].append('같은 직원과 발령일의 진행 중인 요청 또는 발령이 있어요.')
        else:
            preceding = earlier_in_batch.get(row['employee_id'])
            before = projected(conn, identity, day)
            if preceding and preceding[0] != before:
                row['issues'].append('기존 예약 발령 사이에 추가된 건이에요. 날짜별로 나눠 확인해 주세요.')
                continue
            target = {key: fields[key] for key in ASSIGNMENT_KEYS}
            previous = preceding[1] if preceding else before
            if previous == target:
                row['issues'].append('발령일 기준 정보와 변경값이 같아요.')
            else:
                row.update(previous=previous, target=target)
                earlier_in_batch[row['employee_id']] = (before, target)
    return rows


def prepare_batch(raw_rows, actor, as_of):
    if not 1 <= len(raw_rows) <= MAX_ROWS:
        raise HTTPException(422, f'발령 명단은 1건부터 {MAX_ROWS}건까지 작성해 주세요.')
    with store.connection(write=True) as conn:
        rows = inspect_rows(conn, raw_rows, as_of)
        issues = sum(bool(row['issues']) for row in rows)
        identifier = None
        if issues == 0:
            conn.execute("""DELETE FROM hr_appointment_batch
                WHERE submitted_at IS NULL AND datetime(created_at)<datetime('now','-1 day')""")
            conn.execute("DELETE FROM hr_appointment_batch WHERE creator=? AND submitted_at IS NULL", (actor,))
            identifier = uuid4().hex
            conn.execute('INSERT INTO hr_appointment_batch VALUES (?,?,?,?,NULL)',
                         (identifier, actor, store.timestamp(), store.encode(rows)))
    return dict(id=identifier, rows=rows, invalid_count=issues, valid_count=len(rows)-issues)


def create_plan(conn, item, day, previous, target, *, batch=None, row=None):
    conn.execute("""INSERT INTO hr_appointment_plan(item,batch,source_row,effective_on,previous,target,state)
        VALUES (?,?,?,?,?,?,'pending')""",
        (item, batch, row, day, store.encode(previous), store.encode(target)))


def submit_batch(identifier, actor, as_of):
    with store.connection(write=True) as conn:
        batch = conn.execute('SELECT * FROM hr_appointment_batch WHERE id=? AND creator=?',
                             (identifier, actor)).fetchone()
        if batch is None:
            raise HTTPException(404, '이 접속에서 검토한 명단을 찾지 못했어요. 다시 미리 확인해 주세요.')
        if batch['submitted_at']:
            return batch_view(conn, identifier)
        original = json.loads(batch['plans'])
        checked = inspect_rows(conn, [dict(row=row['row'], employee_id=row['employee_id'], **row['fields'])
                                      for row in original], as_of)
        if checked != original:
            raise HTTPException(409, '명단을 확인한 뒤 발령 기준이 바뀌었어요. 다시 미리 확인해 주세요.')
        accounts = employees(conn)
        for plan in checked:
            owner = accounts[plan['employee_id']]['id']
            item = uuid4().hex
            store.insert_draft(conn, item, owner, 'transfer', plan['fields'])
            create_plan(conn, item, plan['fields']['day'], plan['previous'], plan['target'],
                        batch=identifier, row=plan['row'])
            record = conn.execute('SELECT * FROM hr_work_item WHERE id=?', (item,)).fetchone()
            store.move(conn, record, 'submitted')
            log(conn, item, '결재 요청', actor)
        conn.execute("UPDATE hr_appointment_batch SET submitted_at=? WHERE id=?", (store.timestamp(), identifier))
        return batch_view(conn, identifier)


def schedule_approved(conn, identity, item, values, reviewer, as_of):
    if identity['tenant_id'] != calculation_data.TENANT:
        raise HTTPException(403, '시연 인사 원장의 발령만 처리할 수 있어요.')
    day = values['day']
    if day < str(as_of) or exists_on(conn, identity, day, exclude=item['id']):
        raise HTTPException(409, '발령일이 지났거나 같은 날짜에 다른 발령이 있어요.')
    before = projected(conn, identity, day)
    target = dict(department=values['department'], role=values['role'],
                  position=values.get('position') or before['position'])
    plan = conn.execute('SELECT * FROM hr_appointment_plan WHERE item=?', (item['id'],)).fetchone()
    if plan is not None:
        if (plan['state'] != 'pending' or json.loads(plan['previous']) != before
                or json.loads(plan['target']) != target or plan['effective_on'] != day):
            raise HTTPException(409, '예정된 인사정보가 달라졌어요. 명단을 다시 작성하거나 보완을 요청해 주세요.')
    else:
        if before == target:
            raise HTTPException(422, '발령 전후 정보가 같아요.')
        create_plan(conn, item['id'], day, before, target)
    conn.execute("UPDATE hr_appointment_plan SET state='scheduled',approved_at=? WHERE item=?",
                 (store.timestamp(), item['id']))
    log(conn, item['id'], '시연 승인 · 반영 예약', reviewer)


def add_followups(conn, identity, plan, before, target):
    actions = store.records(identity, 'local_actions', conn=conn, default={})
    tasks = [
        ('access', '발령 부서 권한 변경 확인', 'IT 권한 담당'),
        ('handover', '담당 업무 인수인계 확인', '신·구 소속 부서'),
    ]
    if before['department'] != target['department']:
        tasks.append(('equipment', '장비·출입 권한 변경 확인', '총무·자산 담당'))
    for key, title, team in tasks:
        actions.setdefault(plan['item'] + ':' + key, dict(
            title=title, team=team, day=plan['effective_on'], state='시연 처리 대기', request_id=plan['item']))
    actions.setdefault(plan['item'] + ':applied', dict(
        title='인사발령 반영 완료', day=plan['effective_on'], state='시연 반영 완료'))
    store.save_record(conn, identity['id'], 'local_actions', actions)


def apply_due(as_of):
    results = Counter()
    with store.connection(write=True) as conn:
        plans = conn.execute("""SELECT p.*, w.owner FROM hr_appointment_plan p
            JOIN hr_work_item w ON w.id=p.item WHERE p.state='scheduled' AND w.status='approved'
            AND p.effective_on<=? ORDER BY p.effective_on,p.item LIMIT 50""", (str(as_of),)).fetchall()
        for plan in plans:
            account = conn.execute(f'SELECT {ACCOUNT_COLUMNS} FROM accounts WHERE id=? AND tenant_id=? AND active=1',
                                   (plan['owner'], calculation_data.TENANT)).fetchone()
            identity = dict(account) if account else None
            previous, target = json.loads(plan['previous']), json.loads(plan['target'])
            why = None
            if not identity:
                why = '발령 대상의 시연 계정이 비활성 상태예요.'
            else:
                try:
                    actual = snapshot(conn, identity, plan['effective_on'])
                except HTTPException as error:
                    if error.status_code != 404:
                        raise
                    why = '발령 대상의 시연 인사정보를 조회할 수 없어요.'
                else:
                    assignments = store.records(identity, 'assignments', conn=conn, default=[])
                    if any(row['day'] == plan['effective_on'] for row in assignments):
                        why = '발령일에 이미 다른 발령이 반영됐어요.'
                    elif actual != previous:
                        why = '현재 인사정보가 결재 당시의 변경 전 정보와 달라요.'
            if why:
                conn.execute("UPDATE hr_appointment_plan SET state='held',issue=? WHERE item=?", (why, plan['item']))
                log(conn, plan['item'], '반영 보류', '시연 인사 원장')
                results['held'] += 1
                continue
            assignments.append(dict(day=plan['effective_on'], request_id=plan['item'], **target))
            store.save_record(conn, identity['id'], 'assignments', assignments)
            if snapshot(conn, identity, plan['effective_on']) != target:
                raise HTTPException(409, '발령값 재조회가 일치하지 않아 반영을 다시 시도합니다.')
            add_followups(conn, identity, plan, previous, target)
            conn.execute("UPDATE hr_appointment_plan SET state='applied',applied_at=?,issue=NULL WHERE item=?",
                         (store.timestamp(), plan['item']))
            log(conn, plan['item'], '발령 반영 · 원장 재조회 일치', '시연 인사 원장')
            results['applied'] += 1
    return dict(results)


PLAN_SELECT = """SELECT p.*,w.owner,w.status AS approval,w.revision,w.fields,
                        a.employee_id,a.display_name AS employee
                 FROM hr_appointment_plan p JOIN hr_work_item w ON w.id=p.item
                 JOIN accounts a ON a.id=w.owner"""


def plan_view(conn, row, *, full=False, admin=False):
    previous, target = json.loads(row['previous']), json.loads(row['target'])
    result = dict(id=row['item'], batch_id=row['batch'], row=row['source_row'], employee=row['employee'],
                  employee_id=row['employee_id'], effective_on=row['effective_on'],
                  approval=row['approval'], state=row['state'], revision=row['revision'],
                  previous=previous, target=target, applied_at=row['applied_at'], approved_at=row['approved_at'],
                  issue=row['issue'], notice_scope=row['notice_scope'], notice_at=row['notice_at'])
    if full:
        identity = {'id': row['owner']}
        assignments = store.records(identity, 'assignments', conn=conn, default=[])
        applied = next((entry for entry in assignments if entry.get('request_id') == row['item']), None)
        result['ledger_verified'] = (applied is not None and applied['day'] == row['effective_on']
                                     and all(applied.get(key) == target[key] for key in ASSIGNMENT_KEYS))
        actions = store.records(identity, 'local_actions', conn=conn, default={})
        result['tasks'] = [dict(task=entry['title'], team=entry['team'], state=entry['state'])
                           for entry in actions.values() if entry.get('request_id') == row['item']]
        if admin:
            result['reason'] = json.loads(row['fields'])['reason']
            result['events'] = [dict(entry) for entry in conn.execute(
                'SELECT event,actor,at FROM hr_appointment_event WHERE item=? ORDER BY id', (row['item'],))]
    return result


def get_plan(conn, item):
    row = conn.execute(PLAN_SELECT + ' WHERE p.item=? AND a.tenant_id=?', (item, calculation_data.TENANT)).fetchone()
    if row is None:
        raise HTTPException(404, '인사발령 내역을 찾지 못했어요.')
    return row


def own_plan(conn, identity, item):
    row = get_plan(conn, item)
    if row['owner'] != identity['id'] or row['state'] == 'pending':
        raise HTTPException(404, '본인의 인사발령 내역을 찾지 못했어요.')
    return row


def approved_posting(row):
    return row['approval'] == 'approved' and row['state'] in {'scheduled', 'applied'}


def employee_plan(identity, item):
    with store.connection() as conn:
        return plan_view(conn, own_plan(conn, identity, item))


def employee_tasks(conn, row):
    if not approved_posting(row):
        return []
    completed = dict(conn.execute(
        'SELECT task,completed_at FROM hr_appointment_employee_task WHERE item=?', (row['item'],)).fetchall())
    return [dict(id=key, title=label, completed_at=completed.get(key)) for key, label in EMPLOYEE_TASKS.items()]


def set_employee_task(identity, item, task, completed):
    with store.connection(write=True) as conn:
        row = own_plan(conn, identity, item)
        if not approved_posting(row):
            raise HTTPException(409, '승인된 발령에서만 할 일을 변경할 수 있어요.')
        if task not in EMPLOYEE_TASKS:
            raise HTTPException(404, '내 발령에 연결된 할 일을 찾지 못했어요.')
        if completed:
            conn.execute("""INSERT INTO hr_appointment_employee_task VALUES (?,?,?)
                ON CONFLICT(item,task) DO NOTHING""", (item, task, store.timestamp()))
        else:
            conn.execute('DELETE FROM hr_appointment_employee_task WHERE item=? AND task=?', (item, task))
        return employee_tasks(conn, row)


def detail(item):
    with store.connection() as conn:
        return plan_view(conn, get_plan(conn, item), full=True, admin=True)


def batch_view(conn, batch_id):
    batch = conn.execute('SELECT * FROM hr_appointment_batch WHERE id=? AND submitted_at IS NOT NULL',
                         (batch_id,)).fetchone()
    if batch is None:
        raise HTTPException(404, '결재를 요청한 명단을 찾지 못했어요.')
    rows = conn.execute(PLAN_SELECT + ' WHERE p.batch=? ORDER BY p.source_row', (batch_id,)).fetchall()
    return dict(id=batch_id, submitted_at=batch['submitted_at'], creator=batch['creator'],
                items=[dict(plan_view(conn, row, full=True), reason=json.loads(row['fields'])['reason']) for row in rows])


def get_batch(batch_id):
    with store.connection() as conn:
        return batch_view(conn, batch_id)


def board():
    with store.connection() as conn:
        rows = conn.execute(PLAN_SELECT + ''' WHERE a.tenant_id=?
            AND w.status IN ('submitted','approved','returned','cancelled')
            ORDER BY w.updated_at DESC,p.effective_on LIMIT 200''', (calculation_data.TENANT,)).fetchall()
        batches = conn.execute("""SELECT b.id,b.submitted_at,count(p.item) AS count FROM hr_appointment_batch b
            JOIN hr_appointment_plan p ON p.batch=b.id GROUP BY b.id ORDER BY b.submitted_at DESC LIMIT 30""").fetchall()
        return dict(items=[plan_view(conn, row) for row in rows], batches=[dict(row) for row in batches], synthetic=True)


def review_batch(batch_id, revisions, decision, actor):
    with store.connection(write=True) as conn:
        batch = batch_view(conn, batch_id)
        pending = {row['id']: row['revision'] for row in batch['items'] if row['approval'] == 'submitted'}
        if not pending or pending != revisions:
            raise HTTPException(409, '결재할 명단이 바뀌었어요. 다시 조회해 주세요.')
        for row in sorted(batch['items'], key=lambda item: item['effective_on']):
            if row['id'] in pending:
                store.review_locked(conn, row['id'], row['revision'], decision, actor)
        return batch_view(conn, batch_id)


def set_notice(item, scope, actor):
    with store.connection(write=True) as conn:
        row = get_plan(conn, item)
        if row['state'] != 'applied' or row['approval'] != 'approved':
            raise HTTPException(409, '시연 원장에 반영된 발령만 공지할 수 있어요.')
        if scope:
            plan = plan_view(conn, row, full=True)
            if not plan['ledger_verified']:
                raise HTTPException(409, '시연 원장의 발령값을 다시 확인해 주세요.')
            announcement = [plan['employee'], *plan['previous'].values(), *plan['target'].values()]
            if any(hr_preflight.PRIVATE.search(value) for value in announcement):
                raise HTTPException(422, '공지에 포함될 인사정보를 확인해 주세요.')
        if row['notice_scope'] != scope:
            conn.execute('UPDATE hr_appointment_plan SET notice_scope=?,notice_at=? WHERE item=?',
                         (scope, store.timestamp() if scope else None, item))
            log(conn, item, '사내 공지 게시' if scope else '사내 공지 내림', actor)
        return plan_view(conn, get_plan(conn, item), full=True, admin=True)


def cancel_schedule(item, actor):
    with store.connection(write=True) as conn:
        row = get_plan(conn, item)
        if row['state'] == 'cancelled':
            return plan_view(conn, row, full=True, admin=True)
        if row['state'] not in {'scheduled', 'held'}:
            raise HTTPException(409, '예약되거나 보류된 발령만 취소할 수 있어요.')
        conn.execute("UPDATE hr_appointment_plan SET state='cancelled' WHERE item=?", (item,))
        store.move(conn, conn.execute('SELECT * FROM hr_work_item WHERE id=?', (item,)).fetchone(), 'cancelled')
        log(conn, item, '반영 예약 취소', actor)
        return plan_view(conn, get_plan(conn, item), full=True, admin=True)


def employee_board(identity):
    with store.connection() as conn:
        mine = conn.execute(PLAN_SELECT + ''' WHERE w.owner=? AND a.tenant_id=? AND p.state!='pending'
            ORDER BY CASE p.state WHEN 'scheduled' THEN 0 WHEN 'held' THEN 1 WHEN 'applied' THEN 2 ELSE 3 END,
            CASE WHEN p.state='scheduled' THEN p.effective_on END,p.effective_on DESC,p.item LIMIT 100''',
                            (identity['id'], identity['tenant_id'])).fetchall()
        notices = conn.execute(PLAN_SELECT + ''' WHERE p.state='applied' AND a.tenant_id=? AND a.active=1
            AND (p.notice_scope='staff' OR (p.notice_scope='self' AND w.owner=?))
            ORDER BY p.notice_at DESC LIMIT 100''', (identity['tenant_id'], identity['id'])).fetchall()
        public_fields = ('id', 'employee', 'effective_on', 'previous', 'target', 'notice_scope', 'notice_at')
        published = [{key: result[key] for key in public_fields} for result in (plan_view(conn, row) for row in notices)]
        managed = {row['item'] for row in conn.execute("""SELECT p.item FROM hr_appointment_plan p
            JOIN hr_work_item w ON w.id=p.item WHERE w.owner=?""", (identity['id'],))}
        old_rows = (row for row in store.records(identity, 'assignments', conn=conn, default=[])
                    if row.get('request_id') not in managed)
        history = [dict(day=row['day'], assignment={key: row[key] for key in ASSIGNMENT_KEYS})
                   for row in sorted(old_rows, key=lambda row: row['day'], reverse=True)[:100]]
        return dict(mine=[dict(plan_view(conn, row, full=True), employee_tasks=employee_tasks(conn, row)) for row in mine],
                    history=history, notices=published, profile_changes=store.profile_change_listing(conn, identity),
                    synthetic=True)
