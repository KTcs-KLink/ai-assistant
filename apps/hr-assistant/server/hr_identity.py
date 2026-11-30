"""Local personal logins and private, owner-scoped SYNTHETIC HR snapshots.

No hosted writes, public enrollment, arbitrary employee selector, or real SSO.
Only provisioning code can bind an account to an employee. Passwords are PBKDF2
hashes; cookies contain opaque tokens managed by benefits_api, never identities.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
from contextlib import contextmanager, nullcontext

from fastapi import HTTPException
from . import calculation_data as data
from . import hr_demo_cases, hr_trace
from .hr_data_policy import personal_login_allowed

DIRECTORY=Path(os.environ.get('KLINK_HR_PERSONAL_DIRECTORY') or
               Path(__file__).resolve().parents[1]/'.demo-logs/unified/personal')
ITERATIONS=600_000
WORK_DATA_SCHEMA = '''CREATE TABLE IF NOT EXISTS hr_work_data (
    owner TEXT NOT NULL REFERENCES accounts(id), kind TEXT NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY(owner, kind))'''


@contextmanager
def connect():
    conn=sqlite3.connect(DIRECTORY/'personal.sqlite3',timeout=10)
    conn.row_factory=sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:conn.close()


def password_hash(password,salt):
    return hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),ITERATIONS).hex()


def save_snapshot(conn, account, period, scoped):
    data.checked_rows(scoped, data.DataQuery(kind='leave', scenario=account['scenario'], period=period))
    body = json.dumps(scoped, ensure_ascii=False, sort_keys=True)
    conn.execute('INSERT OR IGNORE INTO snapshots VALUES(?,?,?,?,?)',
                 (account['id'], account['tenant_id'], period, body, hashlib.sha256(body.encode()).hexdigest()))


def provision():
    """Idempotent local provisioning from the project's preserved fictional seed."""
    from .hr_data_policy import require_employee_database
    require_employee_database()
    from .hr_work_store import provision_personal
    from scripts.prepare_hr_payroll_demo import fixture
    DIRECTORY.mkdir(parents=True,exist_ok=True)
    raw=fixture();credentials=[]
    with connect() as conn:
        conn.executescript('''
        CREATE TABLE IF NOT EXISTS accounts(
          id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE, salt TEXT NOT NULL,
          password_hash TEXT NOT NULL, tenant_id TEXT NOT NULL,
          employee_id TEXT NOT NULL UNIQUE, scenario TEXT NOT NULL UNIQUE,
          display_name TEXT NOT NULL, active INTEGER NOT NULL CHECK(active IN (0,1)));
        CREATE TABLE IF NOT EXISTS snapshots(
          account_id TEXT NOT NULL REFERENCES accounts(id), tenant_id TEXT NOT NULL,
          period TEXT NOT NULL, body TEXT NOT NULL, sha256 TEXT NOT NULL,
          PRIMARY KEY(account_id,tenant_id,period));
        CREATE TABLE IF NOT EXISTS access_audit(
          id INTEGER PRIMARY KEY, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
          account_id TEXT NOT NULL, action TEXT NOT NULL, period TEXT NOT NULL,
          outcome TEXT NOT NULL);
        ''')
        conn.execute(WORK_DATA_SCHEMA)
        for letter,scenario in zip('abc',data.SCENARIOS):
            username='hr.'+letter
            row=conn.execute('SELECT * FROM accounts WHERE username=?',(username,)).fetchone()
            if not row:
                account=secrets.token_hex(16);salt=secrets.token_hex(32);password=secrets.token_urlsafe(18)
                employee,label=data.SCENARIOS[scenario]
                conn.execute('INSERT INTO accounts VALUES(?,?,?,?,?,?,?,?,1)',
                    (account,username,salt,password_hash(password,salt),data.TENANT,employee,scenario,label))
                if personal_login_allowed(username):
                    credentials.append(dict(username=username,password=password,label=label))
                row=conn.execute('SELECT * FROM accounts WHERE id=?',(account,)).fetchone()
            provision_personal(conn, row)
            for period in ['2026-10','2026-11']:
                scoped={table:[item for item in rows if item['employee_id']==row['employee_id']]
                        for table,rows in raw.items()}
                for table in ['payroll_periods','payroll_items','attendance_periods']:
                    scoped[table]=[item for item in scoped[table] if item['period']==period]
                for table in ['work_schedules','attendance_records']:
                    scoped[table]=[item for item in scoped[table] if item['worked_on'].startswith(period)]
                save_snapshot(conn, row, period, scoped)
                if period == '2026-11' and hr_demo_cases.available_to(row):
                    for example_period, example_rows in hr_demo_cases.snapshots(scoped):
                        save_snapshot(conn, row, example_period, example_rows)
    if credentials:
        # Private local access instructions; never served by the web server.
        path=DIRECTORY/'demo-access.json'
        previous=json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
        path.write_text(json.dumps(previous+credentials,ensure_ascii=False,indent=2),encoding='utf-8')
        try:os.chmod(path,0o600)
        except OSError:pass


def upgrade_personal():
    from .hr_data_policy import require_employee_database
    from .hr_work_store import provision_personal, retire_reference_fixtures
    require_employee_database()
    with connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(WORK_DATA_SCHEMA)
        retire_reference_fixtures(conn, DIRECTORY)
        for row in conn.execute('SELECT * FROM accounts WHERE active=1 AND tenant_id=?', (data.TENANT,)):
            if row['scenario'] in data.SCENARIOS:
                provision_personal(conn, row)


def authenticate(username,password):
    username=username.strip().lower()
    if not re.fullmatch(r'[a-z0-9._-]{3,40}',username):
        raise HTTPException(401,'아이디 또는 비밀번호를 확인해 주세요.')
    try:
        with connect() as conn:
            row=conn.execute('SELECT * FROM accounts WHERE username=?',(username,)).fetchone()
        actual=password_hash(password,row['salt'] if row else '00'*32)
        if (not row or not row['active'] or not hmac.compare_digest(actual,row['password_hash'])
                or not personal_login_allowed(username)):
            raise HTTPException(401,'아이디 또는 비밀번호를 확인해 주세요.')
        return dict(id=row['id'],username=row['username'],scenario=row['scenario'],
                    employee_id=row['employee_id'],tenant_id=row['tenant_id'],name=row['display_name'])
    except sqlite3.Error:
        raise HTTPException(503,'개인 로그인 저장소를 확인해 주세요.') from None


def principal(session):
    from .hr_data_policy import require_employee_database
    require_employee_database()
    binding=session.get('personal_identity')
    if not binding or session.get('_invalidated'):
        raise HTTPException(403,'개인 아이디로 로그인한 뒤 본인 자료를 조회해 주세요.')
    try:
        with connect() as conn:
            row=conn.execute('SELECT * FROM accounts WHERE id=? AND active=1',(binding.get('id'),)).fetchone()
        if (not row or not personal_login_allowed(row['username'])
                or any(binding.get(key)!=row[key] for key in ['username','scenario','tenant_id','employee_id'])):
            raise HTTPException(401,'개인 계정 연결이 변경됐어요. 다시 로그인해 주세요.')
        return binding
    except sqlite3.Error:
        raise HTTPException(503,'개인 자료 접근권한을 확인하지 못했어요.') from None


def authorize(session,query):
    identity=principal(session)
    if query.scenario!=identity['scenario']:
        with connect() as conn:
            conn.execute('INSERT INTO access_audit(account_id,action,period,outcome) VALUES(?,?,?,?)',
                (identity['id'],query.kind,query.period,'denied'))
        raise HTTPException(403,'로그인한 본인의 자료만 조회할 수 있어요.')
    return identity


def own_query(session,kind='leave',period=None,include_cash=False,*,work_dates=None):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    identity=principal(session)
    return data.DataQuery(kind=kind,scenario=identity['scenario'],work_dates=work_dates,
        period=period or datetime.now(ZoneInfo('Asia/Seoul')).strftime('%Y-%m'),include_cash=include_cash)


def _snapshot_row(conn, identity, period):
    return conn.execute('''SELECT s.body,s.sha256 FROM snapshots s JOIN accounts a
        ON a.id=s.account_id AND a.tenant_id=s.tenant_id
        WHERE a.id=? AND a.tenant_id=? AND a.employee_id=? AND a.active=1 AND s.period=?''',
        (identity['id'], identity['tenant_id'], identity['employee_id'], period)).fetchone()


def latest_own_snapshot_period(session, through, *, connection):
    identity = principal(session)
    return connection.execute(
        """SELECT max(period) FROM snapshots
           WHERE account_id=? AND tenant_id=? AND period<=?""",
        (identity['id'], identity['tenant_id'], through),
    ).fetchone()[0]


class PersonalPeriodMissing(data.DataUnavailable):
    pass


def _snapshot_body(row):
    if not row:
        raise PersonalPeriodMissing('해당 기준월의 본인 자료가 없어 미확인입니다.')
    if hashlib.sha256(row['body'].encode()).hexdigest() != row['sha256']:
        raise data.DataUnavailable('개인 자료의 무결성을 확인하지 못했어요.')
    return json.loads(row['body'])


def attendance_review_snapshot(conn, identity, period):
    """Read one snapshot for the server-selected demo roster on the admin path."""
    query = data.DataQuery(kind='work', scenario=identity['scenario'], period=period)
    try:
        raw = _snapshot_body(_snapshot_row(conn, identity, period))
        data.checked_rows(raw, query)
        return raw
    except (ValueError, KeyError, TypeError):
        raise data.DataUnavailable('근태 자료의 저장 상태를 확인하지 못했어요.') from None


@hr_trace.timed("employee_db")
def fetch(session,query,*,connection=None):
    identity=authorize(session,query)
    try:
        with (connect() if connection is None else nullcontext(connection)) as conn:
            # Owner binding comes exclusively from the validated server session.
            row=_snapshot_row(conn,identity,query.period)
            conn.execute('INSERT INTO access_audit(account_id,action,period,outcome) VALUES(?,?,?,?)',
                (identity['id'],query.kind,query.period,'found' if row else 'unavailable'))
            usage = conn.execute(
                "SELECT body FROM hr_work_data WHERE owner=? AND kind='approved_leave'",
                (identity['id'],)).fetchone() if row and query.kind == 'leave' else None
        raw=_snapshot_body(row)
        if usage:
            raw['leave_ledger'].extend(
                entry for request in json.loads(usage['body']).values() for entry in request)
        data.checked_rows(raw,query)
        return raw
    except (sqlite3.Error,ValueError,KeyError):
        raise data.DataUnavailable('본인 자료의 저장 상태를 확인하지 못했어요.') from None


def snapshot(session,query):
    raw=fetch(session,query)
    result=data.prepare(query,raw)
    return {**result,'provider':'LOCAL_PERSONAL_SYNTHETIC','access_scope':'SELF','identity_bound':True,
        'notice':'로그인한 본인의 개인 시연 DB에서 조회했습니다. 실제 직원 원본은 아닙니다.'}
