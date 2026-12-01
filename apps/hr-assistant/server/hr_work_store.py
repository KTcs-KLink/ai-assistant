"""Owner-scoped persistence for the local HRIS and approval demonstrations."""
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta, timezone
import hmac
import json
import secrets
import sqlite3
from uuid import uuid4

from fastapi import HTTPException

from . import hr_data_policy, hr_identity, hr_profile_changes, hr_report_hwp
from .hr_work_catalog import FORMS, CERTIFICATES, STAFF_TEMPLATES, require_template_access


SCHEMA = (
    hr_identity.WORK_DATA_SCHEMA,
    '''CREATE TABLE IF NOT EXISTS hr_work_item (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id), template TEXT NOT NULL,
        fields TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('draft','submitted','approved','returned','issued','cancelled')),
        revision INTEGER NOT NULL CHECK(revision > 0), updated_at TEXT NOT NULL)''',
    '''CREATE INDEX IF NOT EXISTS hr_work_by_owner ON hr_work_item(owner,updated_at)''',
    '''CREATE TABLE IF NOT EXISTS hr_work_event (
        id INTEGER PRIMARY KEY, item TEXT NOT NULL REFERENCES hr_work_item(id), state TEXT NOT NULL, at TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS hr_work_evidence (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id), kind TEXT NOT NULL,
        digest TEXT NOT NULL, verified INTEGER NOT NULL CHECK(verified IN (0,1)), updated_at TEXT NOT NULL, claims TEXT NOT NULL,
        UNIQUE(owner, kind, digest))''',
    hr_profile_changes.SCHEMA,
    hr_profile_changes.RETURN_SCHEMA,
)

STATUS = {'draft': '작성 중', 'submitted': '시연 접수·검토 대기', 'approved': '시연 승인',
          'returned': '보완 요청', 'issued': '시연 발급 완료', 'cancelled': '취소'}
_DRAFT_KEY = secrets.token_bytes(32)


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


@contextmanager
def connection(write=False):
    from .hr_leave_execution import SCHEMA as LEAVE_EXECUTION_SCHEMA
    from . import hr_appointment_ops

    try:
        with hr_identity.connect() as conn:
            for statement in (*SCHEMA, LEAVE_EXECUTION_SCHEMA, *hr_appointment_ops.SCHEMA):
                conn.execute(statement)
            if write:
                conn.execute('BEGIN IMMEDIATE')
            yield conn
    except sqlite3.Error:
        raise HTTPException(503, '시연 업무 저장소를 열지 못했어요. 잠시 뒤 다시 시도해 주세요.') from None


def example_data(identity):
    """Supplemental fictional facts. The preserved payroll and leave ledgers are read separately."""
    first = identity['scenario'] == 'complete'
    return {
        'profile': dict(department='업무지원팀' if first else '운영지원팀', role='업무 운영' if first else '현장 지원',
                        position='담당' if first else '사원', employment='정규·전일제',
                        joined='2024-01-02' if first else '2025-07-01' if identity['scenario'] == 'missing_night' else '2026-04-01',
                        notice='시연 인사기록'),
        'assignments': [dict(day='2026-08-03', department='업무지원팀', position='담당', role='업무 운영'),
                        dict(day='2024-01-02', department='경영지원팀', position='사원', role='운영 지원')] if first else [],
        'candidates': [dict(number='DEMO-01', received=['입사지원서', '경력기술서'], observations=['경력기술서에 18개월 기재']),
                       dict(number='DEMO-02', received=['입사지원서', '경력기술서', '경력증명서'], observations=['제출된 증명서에 10개월 기재'])] if first else [],
        'onboarding': [['입사 정보 확인', '완료'], ['필요 서류 목록 확인', '완료'], ['계정·장비 수령', '완료'],
                       ['보안·필수 교육 수강', '교육 현황에서 확인']],
        'offboarding': [['업무 계정 회수 요청', 'IT 접수 전'], ['지급 노트북', '반납 확인 대기'],
                        ['출입증', '반납 확인 대기'], ['인수인계 확인', '담당자 확인 전']],
        'insurance': [['국민연금', '가입 기록 있음', '취득·상실일과 재직 상태 확인'],
                      ['건강보험', '가입 기록 있음', '자격 구분과 입·퇴사일 확인'],
                      ['고용보험', '가입 기록 있음', '근로계약 및 근무시간 확인'],
                      ['산재보험', '사업장 적용 기록 있음', '대상 업무와 취득·상실 자료 확인']],
        'mobile': [dict(day='2026-11-16', start='09:00', end=None, break_minutes=60),
                   dict(day='2026-11-17', start='09:18', end='18:00', break_minutes=60),
                   dict(day='2026-11-19', start='09:00', end='17:25', break_minutes=60)] if first else [],
        'trips': [dict(id='TRIP-DEMO-01', start='2026-11-23', end='2026-11-23', destination='대전 시연 사업소',
                       purpose='운영 점검 회의', status='승인', attendance='출장 근태 등록 예정', expense=None),
                  dict(id='TRIP-DEMO-02', start='2026-11-09', end='2026-11-09', destination='서울 시연 사업소',
                       purpose='운영 자료 점검', status='완료', attendance='출장 근태 확인', expense=36000)] if first else [],
        'calendar': [dict(start='2026-11-24', end='2026-11-24', title='운영 점검 회의', blocks=True)] if first else [],
        'pay_statements': [dict(period='2026-11', status='중간 확인', tax=None, social=None, net=None),
                           dict(period='2026-10', status='시연 정산 완료', tax=185000, social=262000,
                                net=2753000 if first else 3933000 if identity['scenario']=='missing_night' else None)],
        'annual_income': [dict(year=2025,gross=38_400_000,withholding=2_220_000)] if first else
                         [dict(year=2025,gross=26_280_000,withholding=1_110_000)] if identity['scenario']=='missing_night' else [],
        'paid_allowances': [dict(period='2026-11', through='2026-11-13', kind='연장', amount=90000),
                            dict(period='2026-11', through='2026-11-13', kind='야간', amount=15000),
                            dict(period='2026-11', through='2026-11-13', kind='휴일', amount=135000)] if first else [],
        'tax': [['근로소득 기본자료', '수령', '내부 소득 자료 대조'], ['공제 신청 내역', '검토 중', '본인 신청 항목 확인'],
                ['의료비 추가 증빙', '확인 필요', '자동 수집 내역 누락 시 추가 제출 여부 확인'],
                ['기부금 영수증', '미제출', '해당 항목을 신청한 경우 증빙 확인']],
        'training': [dict(name='정보보호 기본교육', required=True, due='2026-11-30', state='미이수', recommended=False),
                     dict(name='개인정보보호 교육', required=True, due='2026-11-25', state='이수', recommended=False),
                     dict(name='업무 자동화 입문', required=False, due='2026-12-10', state='신청 가능', recommended=first),
                     dict(name='운영 안전 실무', required=False, due='2026-12-12', state='신청 가능', recommended=not first),
                     dict(name='문서 작성 기본', required=False, due='2026-11-27', state='신청 완료', recommended=False)],
    }


def provision_personal(conn, identity):
    """Seed personal fixtures only at account setup, preserving subsequently missing or edited values."""
    from .hr_welfare import provision_demo_facts

    owner = identity['id']
    conn.execute('CREATE TABLE IF NOT EXISTS hr_personal_setup(owner TEXT PRIMARY KEY REFERENCES accounts(id))')
    if not conn.execute('INSERT OR IGNORE INTO hr_personal_setup(owner) VALUES (?)', (owner,)).rowcount:
        provision_demo_facts(conn, identity)
        return
    if not conn.execute('SELECT 1 FROM hr_work_data WHERE owner=? LIMIT 1', (owner,)).fetchone():
        conn.executemany('INSERT OR IGNORE INTO hr_work_data VALUES (?,?,?)',
                         [(owner, key, encode(value)) for key, value in example_data(identity).items()])
    provision_demo_facts(conn, identity)
    planned = []
    day = date(2026, 11, 14)
    while day <= date(2026, 12, 31):
        key = day.isoformat()
        working = day.weekday() < 5 and day != date(2026, 12, 25)
        planned.append(dict(worked_on=key, day_type='workday' if working else 'off',
                            planned_start=f'{key}T09:00:00+09:00' if working else None,
                            planned_end=f'{key}T18:00:00+09:00' if working else None,
                            am_leave_end=f'{key}T14:00:00+09:00' if working else None,
                            pm_leave_start=f'{key}T13:00:00+09:00' if working else None,
                            break_minutes=60 if working else 0, source_revision='demo-plan-v1'))
        day += timedelta(days=1)
    conn.execute('INSERT OR IGNORE INTO hr_work_data VALUES (?,?,?)', (owner, 'planned_schedules', encode(planned)))
    # This is the calendar delivered with the November/December demo roster.
    # Dates outside its coverage must be confirmed before counting short sick leave.
    calendar_days = {}
    day = date(2026, 11, 1)
    while day <= date(2026, 12, 31):
        calendar_days[day.isoformat()] = 'holiday' if day.weekday() == 6 or day == date(2026, 12, 25) else 'ordinary'
        day += timedelta(days=1)
    conn.execute('INSERT OR IGNORE INTO hr_work_data VALUES (?,?,?)', (owner, 'calendar_days', encode(calendar_days)))


def candidate_facts(candidate):
    facts = {key: value for key,value in candidate.items() if key not in {'required','checks'}}
    if 'checks' in candidate and 'observations' not in facts:
        facts['observations'] = [row[1] for row in candidate['checks'] if isinstance(row,list) and len(row)>1 and isinstance(row[1],str)]
    return facts


def retire_reference_fixtures(conn, directory):
    """Keep a reversible private copy of retired fixture rows outside the employee service database."""
    rows = conn.execute("""SELECT d.owner,d.kind,d.body FROM hr_work_data d JOIN accounts a ON a.id=d.owner
        WHERE d.kind IN ('hiring','benefits','candidates') AND a.tenant_id=?""", (hr_identity.data.TENANT,)).fetchall()
    attached = False
    for owner,kind,body in rows:
        if kind=='candidates':
            original=json.loads(body)
            personal=[candidate_facts(row) for row in original]
            if personal==original:
                continue
        if not attached:
            conn.execute('ATTACH DATABASE ? AS retired', (str(directory/'retired-reference-fixtures.sqlite3'),))
            conn.execute('CREATE TABLE IF NOT EXISTS retired.fixtures(owner TEXT, kind TEXT, body TEXT, PRIMARY KEY(owner,kind,body))')
            attached=True
        conn.execute('INSERT OR IGNORE INTO retired.fixtures VALUES (?,?,?)', (owner,kind,body))
        if kind=='candidates':
            save_record(conn,owner,kind,personal)
        else:
            conn.execute('DELETE FROM hr_work_data WHERE owner=? AND kind=?', (owner,kind))


def records(identity, kind, *, conn=None, default=None):
    if kind in {'hiring', 'benefits'}:
        raise HTTPException(404, '공고와 제도 기준은 연결된 원본에서 확인해 주세요.')
    with (connection() if conn is None else nullcontext(conn)) as reader:
        row = reader.execute('SELECT body FROM hr_work_data WHERE owner=? AND kind=?', (identity['id'], kind)).fetchone()
    if not row:
        if default is not None:
            return default
        raise HTTPException(404, '본인의 시연 업무 자료를 찾지 못했어요.')
    value = json.loads(row['body'])
    if kind == 'candidates':
        # Old store versions included invented requirements beside the assigned applicant's facts.
        return [candidate_facts(candidate) for candidate in value]
    return value


def memo_report_identity(identity):
    with connection() as conn:
        account = conn.execute('''SELECT display_name FROM accounts
            WHERE id=? AND tenant_id=? AND employee_id=? AND active=1''',
            (identity['id'], identity['tenant_id'], identity['employee_id'])).fetchone()
        if not account:
            raise HTTPException(401, '개인 계정 연결이 변경됐어요. 다시 로그인해 주세요.')
        profile = records(identity, 'profile', conn=conn, default={})
    department = profile.get('department') if isinstance(profile, dict) else None
    return dict(department=department.strip() if isinstance(department, str) else '',
                author=account['display_name'].strip())


def save_record(conn, owner, kind, value):
    conn.execute('''INSERT INTO hr_work_data(owner,kind,body) VALUES (?,?,?)
        ON CONFLICT(owner,kind) DO UPDATE SET body=excluded.body''', (owner, kind, encode(value)))


def event(conn, item_id, state):
    conn.execute('INSERT INTO hr_work_event(item,state,at) VALUES (?,?,?)', (item_id, state, timestamp()))


def owned(conn, identity, item_id):
    row = conn.execute("""SELECT w.* FROM hr_work_item w WHERE w.id=? AND w.owner=? AND NOT EXISTS (
        SELECT 1 FROM hr_appointment_plan p WHERE p.item=w.id AND p.batch IS NOT NULL)""",
        (item_id, identity['id'])).fetchone()
    if not row:
        raise HTTPException(404, '본인의 업무 문서를 찾지 못했어요.')
    require_template_access(row['template'], identity)
    return row


def view(row, conn, fields=False):
    from .hr_public_forms import public_form

    template = FORMS[row['template']]
    state = row['status']
    source_form = public_form('chat', row['template'], json.loads(row['fields']))
    kind = {'fillable_original': 'filled_pdf', 'fillable_hwp': 'filled_hwp', 'fillable_xlsx': 'filled_xlsx',
            'retained_original': 'original'}.get((source_form or {}).get('asset_status'))
    transcript_profile = hr_report_hwp.TRANSCRIPT_PROFILES.get(row['template'])
    if transcript_profile and json.loads(row['fields']).get('transcript') and hr_report_hwp.available(transcript_profile):
        kind = 'filled_hwp'
    result = dict(id=row['id'], template=row['template'], title=template.title, domain=template.domain,
                  status=state, status_label=STATUS[state], revision=row['revision'], updated_at=row['updated_at'],
                  approval_line=list(template.reviewers),
                  download_kind=kind,
                  download_path=f'/api/benefits/hr/work/items/{row["id"]}/download' if kind else None,
                  public_form_pdf=bool(source_form and source_form['asset_status']=='fillable_original'),
                  source_pdf_available=kind == 'filled_pdf',
                  cancellable=state in {'submitted', 'returned'}, synthetic=row['template']!='benefit_request')
    if row['template']=='benefit_request':
        from .hr_welfare import form_title
        local_review = not hr_data_policy.reference_only()
        result.update(title=form_title(json.loads(row['fields']).get('program')),
                      approval_line=list(template.reviewers) if local_review else [], synthetic=local_review,
                      data_source='TEAM_DEMO' if hr_data_policy.team_public_demo() else 'KEPCO_ORIGINAL',
                      local_review_enabled=local_review, actual_submission_enabled=False)
    if row['template'] == 'leave_request' and json.loads(row['fields']).get('leave_kind') == '연차':
        result['leave_execution_available'] = True
    if row['template'] in {'leave_of_absence','return_to_work'}:
        result['leave_journey_available'] = True
    if row['template'] == 'profile_change' and (feedback := hr_profile_changes.return_feedback(conn, row)):
        result['return_feedback'] = feedback
    if row['template'] in hr_report_hwp.SOURCE_FILES:
        from . import hr_report_document, hr_report_word

        template = row['template']
        result['memo_original_hwp'] = hr_report_hwp.available(template)
        result['memo_original_word'] = (hr_report_word.available(template)
                                        and not hr_report_document.requirements(template, json.loads(row['fields'])))
    if fields:
        result['values'] = json.loads(row['fields'])
        result['events'] = [dict(status=event_row['state'], label=STATUS[event_row['state']], at=event_row['at'])
                            for event_row in conn.execute('SELECT state,at FROM hr_work_event WHERE item=? ORDER BY id', (row['id'],))]
        if row['template'] == 'profile_change':
            if receipt := hr_profile_changes.result(conn, row, employee=True):
                result['profile_change'] = receipt
    return result


def get(identity, item_id):
    with connection() as conn:
        return view(owned(conn, identity, item_id), conn, fields=True)


def listing(identity, domain=None, issued=False):
    staff = hr_data_policy.demo_reviewer(identity['username'])
    with connection() as conn:
        rows = conn.execute("""SELECT w.* FROM hr_work_item w WHERE w.owner=? AND NOT EXISTS (
            SELECT 1 FROM hr_appointment_plan p WHERE p.item=w.id AND p.batch IS NOT NULL)
            ORDER BY w.updated_at DESC,w.rowid DESC LIMIT 100""",
                            (identity['id'],))
        return [view(row, conn) for row in rows if (staff or row['template'] not in STAFF_TEMPLATES)
                and (domain is None or FORMS[row['template']].domain == domain)
                and (not issued or row['status'] == 'issued')]


def attendance_close_documents(identity, conn, *, include_drafts=True):
    statuses = ('draft', 'submitted', 'approved', 'returned') if include_drafts else ('submitted', 'approved', 'returned')
    placeholders = ','.join('?' for _ in statuses)
    rows = conn.execute(f'''SELECT * FROM hr_work_item WHERE owner=? AND (
        (template='attendance_fix' AND status IN ({placeholders})) OR (template='leave_request' AND status='approved'))
        ORDER BY updated_at DESC, rowid DESC''', (identity['id'], *statuses))
    return [dict(view(row, conn), values=json.loads(row['fields'])) for row in rows]


def profile_change_listing(conn, identity):
    rows = conn.execute("""SELECT * FROM hr_work_item WHERE owner=? AND template='profile_change'
        AND status IN ('returned','draft','submitted','approved')
        ORDER BY (status='returned') DESC,updated_at DESC,rowid DESC LIMIT 100""", (identity['id'],))
    return [view(row, conn) for row in rows]


def preview(identity, item_id, template, fields, revision):
    serialized = encode(fields)
    with connection(write=True) as conn:
        row = conn.execute('SELECT * FROM hr_work_item WHERE id=?', (item_id,)).fetchone()
        before = (hr_profile_changes.current(conn, identity['id'], hr_profile_changes.requested(fields))
                  if template == 'profile_change' else None)
        if row:
            if row['owner'] != identity['id'] or row['template'] != template:
                raise HTTPException(404, '본인의 업무 문서를 찾지 못했어요.')
            if row['status'] not in {'draft', 'returned'}:
                raise HTTPException(409, '이미 처리 중인 업무는 상태에서 확인해 주세요.')
            saved = hr_profile_changes.snapshot(conn, item_id) if before is not None else None
            same_baseline = before is None or (saved is not None and json.loads(saved['before_values']) == before)
            if row['fields'] == serialized and row['status'] == 'draft' and same_baseline:
                return view(row, conn, fields=True)
            if revision != row['revision']:
                raise HTTPException(409, '작성 내용이 바뀌었어요. 새로 불러온 뒤 다시 저장해 주세요.')
            conn.execute("UPDATE hr_work_item SET fields=?,status='draft',revision=revision+1,updated_at=? WHERE id=?",
                         (serialized, timestamp(), item_id))
        else:
            if revision:
                raise HTTPException(409, '저장한 문서를 찾지 못했어요. 새 초안을 열어 주세요.')
            insert_draft(conn, item_id, identity['id'], template, fields)
        if before is not None:
            hr_profile_changes.remember(conn, item_id, before)
        if row:
            event(conn, item_id, 'draft')
        return view(owned(conn, identity, item_id), conn, fields=True)


def insert_draft(conn, item_id, owner, template, values):
    count = conn.execute('SELECT count(*) FROM hr_work_item WHERE owner=?', (owner,)).fetchone()[0]
    if count >= 100:
        raise HTTPException(409, '대상자의 시연 저장소에 문서 100건이 저장되어 있어요.')
    conn.execute('INSERT INTO hr_work_item VALUES (?,?,?,?,?,?,?)',
                 (item_id, owner, template, encode(values), 'draft', 1, timestamp()))
    event(conn, item_id, 'draft')


def move(conn, row, state):
    conn.execute('UPDATE hr_work_item SET status=?,revision=revision+1,updated_at=? WHERE id=?',
                 (state, timestamp(), row['id']))
    event(conn, row['id'], state)


def submit(identity, item_id, revision, validate):
    with connection(write=True) as conn:
        row = owned(conn, identity, item_id)
        template = row['template']
        if row['status'] in {'submitted', 'issued', 'approved'} and revision < row['revision']:
            return view(row, conn, fields=True)
        if row['status'] != 'draft' or row['revision'] != revision or not FORMS[template].reviewers:
            raise HTTPException(409, '작성 내용을 다시 확인한 뒤 제출해 주세요.')
        values = json.loads(row['fields'])
        if template == 'attendance_fix' and conn.execute('''SELECT 1 FROM hr_work_item
                WHERE owner=? AND template='attendance_fix' AND status='submitted' AND id<>?
                AND json_extract(fields,'$.day')=?''', (identity['id'], item_id, values.get('day'))).fetchone():
            raise HTTPException(409, '같은 날짜의 근태 정정 신청이 이미 결재 중이에요.')
        validate(template, values, conn=conn)
        if template == 'profile_change':
            hr_profile_changes.verify_baseline(conn, row, hr_profile_changes.requested(values))
        move(conn, row, 'submitted')
        if template in CERTIFICATES:
            # Fixture-only document issuer; the material is watermarked and never leaves localhost.
            move(conn, row, 'approved')
            move(conn, row, 'issued')
        return view(owned(conn, identity, item_id), conn, fields=True)


def cancel(identity, item_id, revision):
    with connection(write=True) as conn:
        row = owned(conn, identity, item_id)
        if row['status'] == 'cancelled' and revision < row['revision']:
            return view(row, conn, fields=True)
        if row['revision'] != revision or row['status'] not in {'submitted', 'returned'}:
            raise HTTPException(409, '현재 상태가 바뀌었어요. 다시 조회한 뒤 취소해 주세요.')
        move(conn, row, 'cancelled')
        return view(owned(conn, identity, item_id), conn, fields=True)


def register_evidence(identity, kind, digest, verified, claims):
    with connection(write=True) as conn:
        row = conn.execute('SELECT id FROM hr_work_evidence WHERE owner=? AND kind=? AND digest=?',
                           (identity['id'], kind, digest)).fetchone()
        if row:
            conn.execute('UPDATE hr_work_evidence SET verified=?,claims=? WHERE id=?', (int(verified),encode(claims),row['id']))
            return row['id']
        count = conn.execute('SELECT count(*) FROM hr_work_evidence WHERE owner=?', (identity['id'],)).fetchone()[0]
        if count >= 100:
            raise HTTPException(409, '개인 시연 증빙 저장 한도에 도달했어요.')
        key = 'EV-' + uuid4().hex[:12].upper()
        conn.execute('INSERT INTO hr_work_evidence VALUES (?,?,?,?,?,?,?)',
                     (key, identity['id'], kind, digest, int(verified), timestamp(),encode(claims)))
        return key


def evidence_claims(identity, kind, code, conn=None):
    if conn is None:
        with connection() as reader:
            return evidence_claims(identity, kind, code, reader)
    row = conn.execute('SELECT verified,claims FROM hr_work_evidence WHERE owner=? AND kind=? AND id=?',
                       (identity['id'], kind, code.upper())).fetchone()
    return json.loads(row['claims']) if row and row['verified'] else None


def reviewer_queue():
    with connection() as conn:
        rows = conn.execute("SELECT w.*,a.username FROM hr_work_item w JOIN accounts a ON a.id=w.owner "
                            "WHERE w.status IN ('submitted','approved','returned') ORDER BY w.updated_at DESC LIMIT 100")
        return [dict(view(row, conn), applicant=row['username']) for row in rows]


def reviewer_detail(item_id):
    with connection() as conn:
        row=conn.execute("SELECT * FROM hr_work_item WHERE id=? AND status IN ('submitted','approved','returned')",(item_id,)).fetchone()
        if not row:
            raise HTTPException(404,'접수된 업무 문서를 찾지 못했어요.')
        values=json.loads(row['fields'])
        template=FORMS[row['template']]
        return [dict(label=field.label,value=values.get(field.key,''),private=field.key in {'address','phone'}) for field in template.fields]


def reviewer_profile_change(item_id):
    with connection() as conn:
        row = conn.execute("""SELECT * FROM hr_work_item WHERE id=? AND template='profile_change'
            AND status IN ('submitted','approved','returned')""", (item_id,)).fetchone()
        return hr_profile_changes.result(conn, row, employee=False) if row else None


def offboarding_tasks(item_id, task=None, actor='시연 인사 담당'):
    with connection(write=task is not None) as conn:
        document=conn.execute("SELECT owner,template FROM hr_work_item WHERE id=? AND template IN ('resignation','onboarding','transfer','leave_of_absence','return_to_work') AND status='approved'",
                              (item_id,)).fetchone()
        if not document:
            if task is None:
                return []
            raise HTTPException(404,'후속 업무가 연결된 승인 문서를 찾지 못했어요.')
        if document['template'] in {'onboarding','transfer','leave_of_absence','return_to_work'}:
            row=conn.execute("SELECT body FROM hr_work_data WHERE owner=? AND kind='local_actions'",(document['owner'],)).fetchone()
            actions=json.loads(row['body']) if row else {}
            selected=[value for value in actions.values() if value.get('request_id')==item_id]
            if task is not None:
                target=next((entry for entry in selected if entry['title']==task),None)
                if target is None:
                    raise HTTPException(404,'문서에 연결된 후속 업무를 찾지 못했어요.')
                if target['state'] != '시연 처리 완료':
                    target.update(state='시연 처리 완료',completed_at=timestamp())
                    save_record(conn,document['owner'],'local_actions',actions)
                    if document['template'] == 'transfer' and conn.execute(
                            'SELECT 1 FROM hr_appointment_plan WHERE item=?', (item_id,)).fetchone():
                        from . import hr_appointment_ops
                        hr_appointment_ops.log(conn, item_id, task + ' 완료', actor)
            return [dict(task=entry['title'],team=entry.get('team','담당자'),state=entry['state']) for entry in selected]
        row=conn.execute("SELECT body FROM hr_work_data WHERE owner=? AND kind='lifecycle'",(document['owner'],)).fetchone()
        state=json.loads(row['body']) if row else {}
        resignation=state.get('resignation',{})
        tasks=resignation.get('tasks',[]) if resignation.get('request_id')==item_id else []
        if task is not None:
            target=next((entry for entry in tasks if entry['task']==task),None)
            if not target:
                raise HTTPException(404,'사직과 연결된 시연 업무를 찾지 못했어요.')
            if target['state']!='시연 처리 완료':
                target.update(state='시연 처리 완료',completed_at=timestamp())
                save_record(conn,document['owner'],'lifecycle',state)
        return tasks


def review_locked(conn, item_id, revision, decision, reviewer, *, return_note=None, return_fields=()):
    from . import hr_employee_work

    row = conn.execute('SELECT * FROM hr_work_item WHERE id=?', (item_id,)).fetchone()
    if not row or row['status'] != 'submitted' or row['revision'] != revision:
        raise HTTPException(409, '접수 상태가 바뀌었어요. 목록을 다시 조회해 주세요.')
    profile_return = row['template'] == 'profile_change' and decision == 'returned'
    if profile_return:
        hr_profile_changes.record_return(conn, item_id, return_note, return_fields, timestamp())
    elif return_note is not None or return_fields:
        raise HTTPException(422, '인사정보 변경 신청을 보완 요청할 때만 사유와 항목을 보낼 수 있어요.')
    if decision == 'approved' and row['template'] in {
        'leave_request','attendance_fix','profile_change','leave_of_absence','return_to_work','resignation',
        'transfer','access_change','training_request','trip_expense','benefit_request',
        'onboarding',
    }:
        account = conn.execute('''SELECT id, username, tenant_id, employee_id, scenario, display_name AS name
            FROM accounts WHERE id=? AND active=1''', (row['owner'],)).fetchone()
        if not account:
            raise HTTPException(409, '신청자의 시연 계정 상태를 확인해 주세요.')
        hr_employee_work.apply_approved_change(conn, dict(account), row, reviewer=reviewer)
    move(conn, row, decision)
    if (row['template'] == 'transfer' and decision == 'returned' and conn.execute(
            'SELECT 1 FROM hr_appointment_plan WHERE item=?', (item_id,)).fetchone()):
        from . import hr_appointment_ops
        hr_appointment_ops.log(conn, item_id, '보완 요청', reviewer)
    return view(conn.execute('SELECT * FROM hr_work_item WHERE id=?', (item_id,)).fetchone(), conn)


def review(item_id, revision, decision, reviewer='시연 인사 담당', *, return_note=None, return_fields=()):
    with connection(write=True) as conn:
        return review_locked(conn, item_id, revision, decision, reviewer,
                             return_note=return_note, return_fields=return_fields)


def make_draft(template, values=None):
    from .hr_public_forms import public_form, section_labels

    spec = FORMS[template]
    values = values or {}
    fields=spec.fields
    if template=='leave_request' and values.get('leave_kind')=='연차':
        fields=[field for field in fields if field.key not in {'leave_basis','evidence'}]
    if template=='benefit_request' and hr_data_policy.team_public_demo():
        fields=[field for field in fields if field.key!='evidence']
    sections = section_labels('chat', template)
    if sections:
        active = {field.key: field for field in fields}
        fields = [active[key] for key in sections if key in active] + [field for field in fields if field.key not in sections]
    title=spec.title
    if template=='benefit_request':
        from .hr_welfare import form_title
        title=form_title(values.get('program'))
    return dict(id=uuid4().hex, template=template, title=title, revision=0,
                fields=[dict(key=field.key, label=field.label, kind=field.kind, required=field.required,
                             value=str(values.get(field.key, '')), section=sections.get(field.key)) for field in fields],
                approval_line=[] if template=='benefit_request' and hr_data_policy.reference_only() else list(spec.reviewers), public_form=public_form('chat', template, values))


def draft_binding(identity, item_id, template):
    return hmac.digest(_DRAFT_KEY, f"{identity['id']}:{item_id}:{template}".encode(), 'sha256').hex()


def bound_draft(identity, draft):
    return dict(draft,binding=draft_binding(identity,draft['id'],draft['template']))


def bind_reply(identity, reply):
    if reply.get('draft'):
        return dict(reply,draft=bound_draft(identity,reply['draft']))
    return reply
