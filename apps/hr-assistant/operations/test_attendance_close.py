"""Regression coverage for HR roster permissions and the existing decision path."""
from datetime import date
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from operations import service, store
from operations.test_operations import login
from scripts.prepare_hr_attendance_close_demo import seed_cases
from server import hr_attendance_close_tool, hr_data_policy, hr_employee_work, hr_identity, hr_work_store


CLOSE = '/api/control/admin/attendance-close'
APPROVALS = '/api/control/admin/work-approvals'


@pytest.fixture
def demo(tmp_path, monkeypatch):
    monkeypatch.setattr(hr_identity, 'DIRECTORY', tmp_path)
    monkeypatch.setattr(hr_data_policy, 'require_employee_database', lambda: None)
    monkeypatch.setattr(hr_employee_work, 'today', lambda: date(2026, 11, 25))

    def avoid_model(*args):
        pytest.fail('The roster review must use local reconciliation without a model.')

    monkeypatch.setattr(hr_attendance_close_tool, 'choose_window', avoid_model)
    hr_identity.provision()
    seed_cases()
    with hr_work_store.connection(write=True) as conn:
        employee = conn.execute("SELECT id FROM accounts WHERE username='hr.b'").fetchone()['id']
        hr_work_store.save_record(conn, employee, 'mobile', [
            dict(day='2026-11-16', start='09:00', end=None, break_minutes=60)])
        draft = uuid4().hex
        conn.execute('INSERT INTO hr_work_item VALUES(?,?,?,?,?,?,?)', (
            draft, employee, 'attendance_fix', hr_work_store.encode(dict(day='2026-11-16', reason='PRIVATE_DRAFT')),
            'draft', 1, hr_work_store.timestamp()))
    return draft


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Exercise the existing review role and transaction in a fixture-only app.
    monkeypatch.setattr(store, 'DATA', tmp_path / 'ops')
    monkeypatch.setattr(store, 'DB', tmp_path / 'ops' / 'operations.sqlite3')
    store.init()
    app = FastAPI()
    app.middleware('http')(service.boundary)
    app.include_router(service.app.router)
    with TestClient(app, headers={'Origin': 'http://testserver'}) as browser:
        yield browser


def test_reviewer_access_and_queue_only_show_needed_staff_actions(client, demo):
    assert client.get(CLOSE).status_code == 401
    login(client, 'employee')
    assert client.get(CLOSE).status_code == 401
    login(client, 'data_admin')
    assert client.get(CLOSE).status_code == 403
    login(client, 'hr_admin')
    with hr_identity.connect() as conn:
        reads_before = conn.execute('SELECT count(*) FROM access_audit').fetchone()[0]
    response = client.get(CLOSE).raise_for_status()
    report = response.json()
    assert response.headers['cache-control'] == 'no-store'
    assert report['period'] == '2026-11' and report['employees_in_scope'] == 3
    assert report['counts']['pending_review'] == 1
    assert report['reconciled']['half_day'] == report['reconciled']['trip'] == report['reconciled']['shift_change'] == 1
    assert report['reconciled']['applied_correction'] == 1
    related = {(item['applicant'], item['day'], item['status']) for item in report['items']}
    assert {('hr.a', '2026-11-17', 'pending_review'), ('hr.b', '2026-11-16', 'not_submitted')} <= related
    assert not related.intersection({('hr.a', day, status) for day in ('2026-11-18', '2026-11-19', '2026-11-20', '2026-11-23')
                                     for status in report['counts']})
    assert all('approval' not in row for row in report['items'] if row['status'] != 'pending_review')
    assert 'PRIVATE_DRAFT' not in response.text and demo not in response.text
    with hr_identity.connect() as conn:
        assert conn.execute('SELECT count(*) FROM access_audit').fetchone()[0] == reads_before
    october = client.get(CLOSE, params={'period': '2026-10'}).raise_for_status().json()
    assert october['period'] == '2026-10' and october['counts']['pending_review'] == 0
    assert all(item['day'] is None or item['day'].startswith('2026-10-') for item in october['items'])
    assert client.get(CLOSE, params={'period': '2026-12'}).status_code == 422


@pytest.mark.parametrize('decision', ['approved', 'returned'])
def test_existing_decision_updates_the_close_queue(client, demo, decision):
    login(client, 'hr_admin')
    pending = next(item for item in client.get(CLOSE).raise_for_status().json()['items']
                   if item['status'] == 'pending_review')
    approval = pending['approval']
    path = f"{APPROVALS}/{approval['id']}"
    fields = client.get(path).raise_for_status().json()['fields']
    assert {'label': '정정 출근 시각', 'value': '09:00'} in fields
    body = dict(decision=decision, revision=approval['revision'], confirmed=True)
    assert client.post(path, json={**body, 'confirmed': False}).status_code == 422
    assert client.post(path, json=body).raise_for_status().json()['status'] == decision
    assert client.post(path, json=body).status_code == 409
    report = client.get(CLOSE).raise_for_status().json()
    assert report['counts']['pending_review'] == 0
    matched = [item for item in report['items'] if item['applicant'] == 'hr.a' and item['day'] == '2026-11-17']
    with hr_work_store.connection() as conn:
        owner = conn.execute("SELECT id FROM accounts WHERE username='hr.a'").fetchone()['id']
        applied = hr_work_store.records({'id': owner}, 'attendance_corrections', conn=conn)
    if decision == 'approved':
        assert not matched and report['reconciled']['applied_correction'] == 2
        assert applied['2026-11-17']['start'].endswith('09:00:00+09:00')
        assert applied['2026-11-17']['minutes'] == 480
    else:
        assert len(matched) == 1 and matched[0]['status'] == 'awaiting_employee'
        assert '2026-11-17' not in applied
