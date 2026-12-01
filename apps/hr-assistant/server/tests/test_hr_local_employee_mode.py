import json
from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import benefits_api, calculation_chat, hr_data_policy, hr_employee_work, hr_identity, hr_tools, hr_work_api, hr_work_catalog


def test_reference_guest_and_two_local_employees_share_only_public_rules(tmp_path, monkeypatch):
    monkeypatch.setenv('KLINK_HR_DATA_MODE', hr_data_policy.EMPLOYEE_MODE)
    monkeypatch.setenv('KLINK_HR_DEMO_PAYROLL_READS', '1')
    monkeypatch.delenv('KLINK_SHARE_ORIGIN', raising=False)
    monkeypatch.setattr(hr_identity, 'DIRECTORY', tmp_path)
    monkeypatch.setattr(hr_employee_work, 'today', lambda:date(2026,11,27))
    hr_identity.provision()
    credentials = json.loads((tmp_path/'demo-access.json').read_text(encoding='utf-8'))
    app = FastAPI()
    hr_data_policy.install(app)
    for router in (benefits_api.router, calculation_chat.router, hr_tools.router, hr_work_api.router):
        app.include_router(router)

    with TestClient(app) as client:
        assert client.get('/api/runtime/data-policy').json()['mode'] == 'LOCAL_EMPLOYEE_DEMO'
        reference = client.post('/api/benefits/session/reference').raise_for_status().json()
        assert (reference['portal_role'], reference['data_scope']) == ('reference', 'NONE')
        catalog = '/api/benefits/hr/work/catalog'
        payroll = '/api/benefits/hr/calculation-data/catalog'
        assert client.get(catalog).status_code == 403
        assert client.get(payroll).json()['enabled'] is False
        catalogs = {}
        for account in credentials:
            login = client.post('/api/benefits/session/personal-login', json={k: account[k] for k in ('username','password')})
            assert login.status_code == 200
            session = client.get('/api/benefits/session').raise_for_status().json()
            assert session['account_id'] == account['username']
            assert session['data_scope'] == 'SELF'
            assert session['portal_role'] == ('hr_staff' if account['username'] == 'hr.a' else 'employee')
            assert client.get(payroll).json()['access_scope'] == 'SELF'
            catalogs[account['username']] = client.get(catalog).raise_for_status().json()
            profile = client.get('/api/benefits/hr/work/welfare-profile').json()
            assert profile['source'] == 'LOCAL_EMPLOYEE_DB'
            assert profile['facts']['active'] is True
            expected_school = {'hr.a': 'high', 'hr.b': 'university'}.get(account['username'])
            assert profile['facts']['child_school'] == expected_school
            assert ('child_school' in profile['demo_fields']) == (expected_school is not None)
            values = {**profile['facts'], 'active':False, 'child_school':'high'}
            updated = client.put('/api/benefits/hr/work/welfare-profile', json={'facts':values,'consent':True}).json()
            assert updated['facts']['active'] is True and updated['facts']['child_school'] == 'high'
            assert client.delete('/api/benefits/session').status_code == 204
            assert client.get(catalog).status_code == 401
        staff = catalogs['hr.a']
        employee = catalogs['hr.b']
        assert catalogs['hr.c']['workspace_actions'] == employee['workspace_actions']
        assert {item['id'] for item in staff['features']} - {item['id'] for item in employee['features']} == hr_work_catalog.STAFF_FEATURES
        assert {item['id'] for item in staff['templates']} - {item['id'] for item in employee['templates']} == hr_work_catalog.STAFF_TEMPLATES
        assert 'weekly_meeting' in {item['id'] for item in employee['templates']}
        for domain, actions in employee['workspace_actions'].items():
            assert all(action in staff['workspace_actions'][domain] for action in actions)
        monkeypatch.setenv('KLINK_SHARE_ORIGIN','https://example.invalid')
        assert client.get('/api/runtime/data-policy').json()['mode'] == 'REFERENCE_ONLY'
        assert client.post('/api/benefits/session/personal-login',json={}).status_code == 410
