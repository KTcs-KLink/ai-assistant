"""Check HR staff and employee boundaries through both signed-in APIs."""
from functools import partial
from hashlib import sha256
import secrets
from types import SimpleNamespace
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
import pytest

from operations import business_store, local_employee, onboarding_api, store, unified
from operations.onboarding_delivery import Settings
from server import hr_data_policy, hr_identity, hr_work_store
from server.tests.test_hr_employee_work import client, demo


WORK = '/api/benefits/hr/work'
ADMIN = '/api/control/admin'
ONBOARDING = onboarding_api.CHAT_PATH
OPERATIONS_LOGIN = '/api/control/session/demo'


@pytest.fixture
def portals(client, tmp_path, monkeypatch):
    people = {username: client(username) for username in ('hr.a', 'hr.b')}
    core = people['hr.a'].app
    call_core = partial(httpx.AsyncClient, transport=httpx.ASGITransport(app=core))
    monkeypatch.setattr(local_employee, 'httpx', SimpleNamespace(AsyncClient=call_core, HTTPError=httpx.HTTPError))
    monkeypatch.setattr(store, 'DATA', tmp_path / 'operations')
    monkeypatch.setattr(store, 'DB', tmp_path / 'operations' / 'operations.sqlite3')
    store.init()
    code = secrets.token_urlsafe(24)
    settings = Settings('preview', '', '', '', '', (), '', welcome_provider='gmail',
                        gmail_sender='demo@klink.invalid', access_code_sha256=sha256(code.encode()).hexdigest())
    monkeypatch.setattr(unified.app.state, 'onboarding_sessions', onboarding_api.OperatorSessions(settings), raising=False)
    operators = {}
    for username, person in people.items():
        operator = TestClient(unified.app, headers={'Origin': 'http://testserver'})
        operator.cookies.update(person.cookies)
        operators[username] = operator
    return people, operators, code


def test_staff_permissions_and_onboarding_bind_to_the_employee_login(portals, client):
    _, operators, code = portals
    staff, employee = operators['hr.a'], operators['hr.b']
    for path in ('work-approvals', 'attendance-close', 'recruitment-approvals', 'cases'):
        assert employee.get(f'{ADMIN}/{path}').status_code == 403
    assert employee.post(OPERATIONS_LOGIN, json={'role': 'hr_admin'}).status_code == 403
    assert staff.post(OPERATIONS_LOGIN, json={'role': 'owner'}).status_code == 403
    assert staff.get(f'{ADMIN}/work-approvals').status_code == 401
    assert staff.post(OPERATIONS_LOGIN, json={'role': 'hr_admin'}).raise_for_status().json()['role'] == 'hr_admin'
    assert staff.get(f'{ADMIN}/work-approvals').status_code == 200
    assert staff.get(f'{ADMIN}/recruitment-approvals').status_code == 200
    assert staff.get(f'{ADMIN}/settings').status_code == 200
    assert staff.get(f'{ADMIN}/audit').status_code == 403

    path = ONBOARDING + '/access'
    assert employee.get(path).status_code == 403
    assert employee.post(path, json={'code': code}).status_code == 403
    assert staff.post(path, json={'code': code}).raise_for_status().json()['authorized'] is True
    assert staff.get(path).json()['authorized'] is True
    staff.cookies.update(client('hr.a').cookies)
    assert staff.get(path).json()['authorized'] is False
    assert staff.get(f'{ADMIN}/work-approvals').status_code == 401


def test_employee_keeps_personal_drafts_and_cannot_open_staff_work(portals):
    people, _, _ = portals
    staff, employee = people['hr.a'], people['hr.b']
    for username, browser in people.items():
        dashboard = browser.get(WORK + '/dashboard').raise_for_status().json()
        assert dashboard['account_id'] == username
        assert browser.get(WORK + '/templates/weekly_meeting').status_code == 200
        assert browser.get(WORK + '/templates/employment_cert').status_code == 200
    assert employee.post(WORK + '/recruitment', json={'prompt': '채용공고 작성해줘'}).status_code == 403
    assert employee.get(WORK + '/templates/candidate_files').status_code == 403
    assert employee.post(WORK + '/form-draft', data={'target': 'employee:job_post'}).status_code == 403
    assert staff.get(WORK + '/recruitment').status_code == 200

    # A previously saved staff form must obey the current role too.
    item = uuid4().hex
    with hr_work_store.connection(write=True) as conn:
        account = conn.execute("SELECT id FROM accounts WHERE username='hr.b'").fetchone()['id']
        hr_work_store.insert_draft(conn, item, account, 'candidate_files', {'candidate': 'TEST'})
    assert employee.get(WORK + f'/items/{item}/draft').status_code == 403
    assert staff.get(WORK + f'/items/{item}').status_code == 404


def test_single_login_keeps_the_employee_roster_and_rejects_old_sessions(portals, client, demo, monkeypatch):
    people, operators, _ = portals
    people['hr.c'] = client('hr.c')
    with hr_identity.connect() as conn:
        snapshots = conn.execute('SELECT account_id,period,sha256 FROM snapshots ORDER BY account_id,period').fetchall()
    monkeypatch.setenv('KLINK_HR_SINGLE_ACCOUNT', '1')
    assert hr_data_policy.public()['personal_login_account'] == 'hr.a'
    for username in ('hr.b', 'hr.c'):
        old_session = people[username]
        assert old_session.get('/api/benefits/session').status_code == 401
        assert old_session.get(WORK + '/dashboard').status_code == 401
        assert old_session.post('/api/benefits/session/personal-login', json=demo[1][username]).status_code == 401
    assert operators['hr.b'].get('/api/control/business/catalog').status_code == 401
    own = people['hr.a'].get('/api/benefits/session').raise_for_status().json()
    assert (own['account_id'], own['data_scope'], own['portal_role']) == ('hr.a', 'SELF', 'hr_staff')
    with hr_identity.connect() as conn:
        assert conn.execute('SELECT account_id,period,sha256 FROM snapshots ORDER BY account_id,period').fetchall() == snapshots
        assert conn.execute('SELECT COUNT(*) FROM accounts WHERE active=1').fetchone()[0] == 3
    monkeypatch.setenv('KLINK_SHARE_ORIGIN', 'https://example.invalid')
    assert hr_data_policy.public()['personal_login_account'] is None


def test_all_five_roles_in_one_login_keep_private_documents_and_approval_order(portals, monkeypatch, tmp_path):
    from operations.test_business import P, action, draft, folder, login

    _, operators, _ = portals
    staff, colleague = operators['hr.a'], operators['hr.b']
    monkeypatch.setattr(business_store, 'DATA', tmp_path / 'business')
    login(colleague, 'colleague')
    original_draft = draft(colleague, 'weekly')
    original_folder = folder(colleague, reporters=['colleague'])

    monkeypatch.setenv('KLINK_HR_SINGLE_ACCOUNT', '1')
    roles = staff.get(P + '/catalog').raise_for_status().json()['switchable_actors']
    assert set(roles) == {'writer', 'colleague', 'lead', 'hr', 'observer'}
    login(staff, 'colleague')
    assert staff.get(f"{P}/documents/{original_draft['id']}").status_code == 404
    assert staff.post(f"{P}/folders/{original_folder['id']}/generate", json={
        'revision': original_folder['revision'], 'through': original_folder['start_date'],
    }).status_code == 404
    doc = draft(staff, 'weekly')
    assert doc['demo_account'] == 'hr.a'
    path = f"{P}/documents/{doc['id']}"
    login(staff, 'observer')
    assert staff.get(path).status_code == 404
    login(staff, 'colleague')
    doc = action(staff, doc, 'submit').raise_for_status().json()
    login(staff, 'observer')
    reference = staff.get(path).raise_for_status().json()
    assert not reference['can_edit'] and not reference['can_approve']
    assert action(staff, doc, 'approve').status_code == 403
    login(staff, 'hr')
    assert action(staff, doc, 'approve').status_code == 403
    login(staff, 'lead')
    doc = action(staff, doc, 'approve').raise_for_status().json()
    login(staff, 'hr')
    assert action(staff, doc, 'approve').raise_for_status().json()['status'] == 'approved'
    monkeypatch.delenv('KLINK_HR_SINGLE_ACCOUNT')
    assert colleague.get(f"{P}/documents/{original_draft['id']}").status_code == 200
    assert colleague.get(path).status_code == 404


def test_separate_portal_logins_keep_staff_and_employee_boundaries(portals, client, demo, monkeypatch):
    people, operators, _ = portals
    retired_session = client('hr.c')
    monkeypatch.setenv('KLINK_HR_SEPARATE_PORTAL_LOGINS', '1')
    policy = hr_data_policy.public()
    assert policy['personal_login_account'] is None
    assert policy['personal_login_accounts'] == [
        {'username': 'hr.b', 'role': 'employee'},
        {'username': 'hr.a', 'role': 'hr_staff'},
    ]
    for username, role in [('hr.a', 'hr_staff'), ('hr.b', 'employee')]:
        person = people[username]
        signed_in = person.post('/api/benefits/session/personal-login', json=demo[1][username]).raise_for_status().json()
        assert (signed_in['account_id'], signed_in['portal_role'], signed_in['data_scope']) == (username, role, 'SELF')
        operators[username].cookies.update(person.cookies)
        assert person.get(WORK + '/templates/employment_cert').status_code == 200
    assert retired_session.get('/api/benefits/session').status_code == 401
    assert retired_session.post('/api/benefits/session/personal-login', json=demo[1]['hr.c']).status_code == 401

    staff, employee = operators['hr.a'], operators['hr.b']
    business = '/api/control/business'
    assert set(staff.get(business + '/catalog').raise_for_status().json()['switchable_actors']) == {
        'writer', 'lead', 'hr', 'colleague', 'observer',
    }
    assert employee.get(business + '/catalog').raise_for_status().json()['switchable_actors'] == ['colleague']
    assert employee.post(business + '/demo-session', json={'actor_id': 'hr'}).status_code == 403
    assert employee.post(OPERATIONS_LOGIN, json={'role': 'hr_admin'}).status_code == 403
    assert people['hr.b'].get(WORK + '/recruitment').status_code == 403
    assert people['hr.a'].get(WORK + '/recruitment').status_code == 200
