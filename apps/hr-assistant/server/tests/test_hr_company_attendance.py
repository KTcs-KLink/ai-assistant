"""Company flow through the real routes, OAuth transport and MCP request contracts."""
import base64
from copy import deepcopy
from datetime import date
import hashlib
import json
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from server import hr_company_attendance_api as api, hr_company_attendance_jobs as jobs
from server import hr_company_attendance_provider as provider, hr_company_attendance_service as service
from server import hr_data_policy, hr_runtime
from server.hr_company_attendance_contracts import Ledger
from server.hr_company_attendance_hours import measures, summarize


DAY = date(2026, 11, 26)
ORIGIN, ISSUER, MCP = 'https://klink.example.test', 'https://sso.example.test', 'https://mcp.example.test/attendance'
TENANT = 'test-tenant'


def stamp(day, clock):
    return f'{day}T{clock}:00+09:00'


def span(day, start, end, end_day=None):
    return dict(start=stamp(day, start), end=stamp(end_day or day, end))


def week(employee_id='ea', team='team-a', department='dept-a'):
    return dict(tenant_id=TENANT, employee_id=employee_id, subject_label=f'시험 {employee_id}',
        team_id=team, department_id=department, as_of=str(DAY),
        policy=dict(policy_id='p1', revision='v1', approved_ref='approval-p1', title='시험 회사 근무 규칙',
                    article='제1조', source_url='https://policy.example.test/p1', effective_from='2026-01-01',
                    timezone='Asia/Seoul', regime='standard', cycle_start='2026-11-23', cycle_end='2026-11-29',
                    ordinary_daily_minutes=480, ordinary_cycle_minutes=2400, limit_minutes=3120,
                    warning_minutes=[480, 720, 960], night_start='22:00', night_end='06:00',
                    minimum_breaks=[[240, 30], [480, 60]], max_consecutive_minutes=420,
                    max_consecutive_days=6, rest_between_minutes=660, repeat_late_count=2),
        schedules=[dict(day=f'2026-11-{i}', kind='work' if i in {23, 25, 26, 27} else 'off',
                        shift=span(f'2026-11-{i}', '09:00', '18:00') if i in {23, 25, 26, 27} else None)
                   for i in range(23, 30)],
        records=[dict(id=f'punch-{i}', revision='r1', day=f'2026-11-{i}',
                      **span(f'2026-11-{i}', '09:00', '18:00'),
                      breaks=[span(f'2026-11-{i}', '12:00', '13:00')], status='approved', work_type='office')
                 for i in (23, 25)] + [
                     dict(id='punch-26', revision='r1', day=str(DAY), start=stamp(DAY, '09:00'), end=None,
                          breaks=[span(DAY, '12:00', '13:00')], status='pending', work_type='office')],
        approvals=[], exceptions=[])


def aggregate(department, people, month=None):
    return dict(department_id=department, label=department + '-집계', subject_count=people,
                regular_minutes=2000, overtime_minutes=300, night_minutes=60, holiday_minutes=40,
                late_count=3, unknown_days=0, weekdays=[
                    dict(weekday=0, subject_count=people, late_count=1, overtime_minutes=80),
                    dict(weekday=1, subject_count=2, late_count=70, overtime_minutes=50),
                ], month_end=dict(start=month + '-25', subject_count=people, overtime_minutes=50) if month else None)


def identities():
    return {
        'employee': dict(employee_id='ea', team_ids=['team-a'], department_ids=['dept-a'],
                         grants=['attendance.read', 'attendance.submit']),
        'manager': dict(employee_id='em', team_ids=['team-a'], department_ids=['dept-a'],
                        grants=['attendance.read', 'attendance.review', 'attendance.plan']),
        'other': dict(employee_id='ec', role='manager', team_ids=['team-b'], department_ids=['dept-b'],
                      grants=['attendance.read', 'attendance.review', 'attendance.plan']),
        'hr': dict(employee_id='eh', team_ids=['team-a'], department_ids=['dept-a'],
                   grants=['attendance.read', 'attendance.review', 'attendance.plan']),
        'executive': dict(employee_id=None, team_ids=[], department_ids=['dept-a', 'dept-b'], grants=['attendance.read']),
        'scheduler': dict(employee_id=None, team_ids=[], department_ids=['dept-a'], grants=['attendance.schedule']),
    }


class Broker:
    def __init__(self):
        self.calls = []
        self.writes = {}
        self.applications = {}
        self.application_details = {}
        self.employee_week = week()
        self.identities = identities()
        self.challenges = {}
        self.bad_scope = False

    def __call__(self, request):
        url = str(request.url)
        if '/.well-known/oauth-protected-resource' in url:
            return httpx.Response(200, json={'resource': MCP, 'authorization_servers': [ISSUER]})
        if url == ISSUER + '/.well-known/oauth-authorization-server':
            return httpx.Response(200, json={'issuer': ISSUER, 'authorization_endpoint': ISSUER + '/authorize',
                'token_endpoint': ISSUER + '/token', 'code_challenge_methods_supported': ['S256'],
                'authorization_response_iss_parameter_supported': True})
        if url == ISSUER + '/token':
            form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
            assert form['resource'] == MCP and form['redirect_uri'] == ORIGIN + api.PREFIX + '/callback'
            assert form['grant_type'] == 'authorization_code'
            challenge = base64.urlsafe_b64encode(hashlib.sha256(form['code_verifier'].encode()).digest()).decode().rstrip('=')
            assert challenge == self.challenges.pop(form['code'])
            return httpx.Response(200, json={'access_token': 'fixture-delegated-' + form['code'],
                                            'expires_in': 3600, 'token_type': 'Bearer'})
        assert url == MCP and request.headers['Mcp-Method'] == 'tools/call'
        assert request.headers['MCP-Protocol-Version'] == provider.PROTOCOL
        body = json.loads(request.content)
        tool, args = body['params']['name'], body['params']['arguments']
        assert request.headers['Mcp-Name'] == tool
        assert body['params']['_meta']['io.modelcontextprotocol/protocolVersion'] == provider.PROTOCOL
        role = request.headers['Authorization'].removeprefix('Bearer fixture-delegated-')
        self.calls.append((role, tool, args))
        status, data = self.result(role, tool, args)
        envelope = {'jsonrpc': '2.0', 'id': body['id'], 'result': {'structuredContent': {'tenant_id': TENANT, **data}}}
        if tool == 'get_overtime_report':
            return httpx.Response(status, headers={'Content-Type': 'text/event-stream'},
                                  content=': ping\n\ndata: ' + json.dumps(envelope) + '\n\n')
        return httpx.Response(status, json=envelope)

    def result(self, role, tool, args):
        actor = self.identities[role]
        if tool == 'attendance_whoami':
            return 200, {'subject': 'login-' + role, 'role': role, **actor}
        if tool == 'get_attendance_bundle':
            scope = args['scope']
            assert 'requested_by' not in args
            ledger = self.employee_week if role == 'employee' or scope['kind'] != 'self' else week(actor['employee_id'])
            if self.bad_scope:
                ledger = week('elsewhere', 'team-out', 'dept-out')
            ledgers = [deepcopy(ledger)]
            ledgers[0]['approvals'] = [item for item in self.applications.values() if item['employee_id'] == ledger['employee_id']]
            return 200, {'ledgers': ledgers}
        if tool == 'get_overtime_report':
            groups = [aggregate('dept-a', 5, args['month'])]
            if 'dept-b' in args['departments']:
                groups.append(aggregate('dept-b', 4, args['month']))
            return 200, {'month': args['month'], 'as_of': str(DAY), 'groups': groups, 'basis': '시험 인사 원장 월마감'}
        if tool == 'check_team_calendar':
            assert args['team_id'] == 'team-a'
            return 200, {**args, 'revision': 'calendar-v1', 'conflicts': [[args['start'], '팀 회의 일정 확인']]}
        if tool == 'list_attendance_approvals':
            return 200, {'rows': [dict(approval=item, team_id='team-a', department_id='dept-a', subject_label='시험 직원',
                                      application=self.application_details[item['id']]) for item in self.applications.values()]}
        if tool == 'get_schedule_inputs':
            return 200, {**args, 'revision': 'schedule-v1', 'policy_ref': '회사 근무편성 기준 시험본',
                'cycle_start': '2026-11-23', 'cycle_end': '2026-11-29', 'max_work_minutes': 900,
                'rest_between_minutes': 600, 'max_consecutive_days': 3, 'max_consecutive_minutes': 420,
                'minimum_breaks': [[480, 60]], 'holiday_staffing_allowed': False,
                'demands': [dict(id='d1', day=args['start'], label='아침', interval=span(args['start'], '09:00', '18:00'),
                                 kind='work', breaks=[span(args['start'],'12:00','13:00')], work_minutes=480, people=2)],
                'roster': [dict(employee_id='ea', label='시험 직원 1', unavailable=[], commitments=[], preferred=['d1']),
                           dict(employee_id='eb', label='시험 직원 2', unavailable=[span(args['start'],'09:00','12:00')],
                                commitments=[], preferred=[])]}
        if tool == 'list_attendance_alert_targets':
            return 200, {'targets': [dict(ledger=self.employee_week, employee='login-employee',
                                           manager='login-manager', hr='login-hr')], 'next_cursor': None}
        if tool == 'get_periodic_attendance_report_targets':
            return 200, {**args, 'groups': [aggregate('dept-a', 5)]}
        if tool == 'list_attendance_alerts':
            return 200, {'subject': 'login-' + role, 'events': [[str(DAY), '근무시간 확인', '시험 누적 시간 알림']]}
        key = args['idempotency_key']
        if key in self.writes:
            return 200, self.writes[key]
        result = {'employee_id': actor['employee_id'], 'idempotency_key': key}
        if tool in service.APPLICATION_TOOLS.values():
            application = args['application']
            approval_id = 'case-' + str(len(self.applications) + 1)
            result.update(approval_id=approval_id, status='submitted')
            assert args['basis']['policy_revision'] == 'v1'
            if tool == 'submit_attendance_correction':
                assert args['basis']['record_revision'] == 'r1'
            else:
                assert args['basis']['calendar_revision'] == 'calendar-v1'
            self.applications[approval_id] = dict(id=approval_id, revision='request-v1', kind=application['kind'],
                employee_id=actor['employee_id'], start=application['start'], end=application['end'],
                status='submitted', reason=application['reason'])
            self.application_details[approval_id] = application
        elif tool == 'review_attendance_request':
            assert actor['team_ids'] == ['team-a'] and args['expected_revision'] == 'request-v1'
            application = self.applications[args['approval_id']]
            application.update(status=args['decision'], revision='request-v2')
            if application['kind'] == 'correction' and args['decision'] == 'approved':
                self.employee_week['records'][-1].update(end=stamp(DAY, '18:00'), status='approved', revision='r2')
            result.update(approval_id=args['approval_id'], status=args['decision'], employee_id=application['employee_id'])
        elif tool == 'save_schedule_draft':
            assert args['expected_revision'] == 'schedule-v1'
            assert args['draft']['assignments'] == {'d1': ['ea']}
            result.update(approval_id='draft-1', status='saved_draft')
        elif tool in {'send_alert', 'publish_attendance_report'}:
            result = dict(idempotency_key=key, status='delivered')
        else:
            raise AssertionError(tool)
        self.writes[key] = result
        return 200, result


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    broker = Broker()
    for key, value in {'MCP_URL': MCP, 'OAUTH_ISSUER': ISSUER, 'OAUTH_CLIENT_ID': 'klink-fixture',
                       'PUBLIC_ORIGIN': ORIGIN, 'TENANT_ID': TENANT, 'ALLOW_WRITES': '1'}.items():
        monkeypatch.setenv('KLINK_ATTENDANCE_' + key, value)
    monkeypatch.setenv('KLINK_DATA_DIR', str(tmp_path))
    monkeypatch.setattr(service, 'today', lambda: DAY)
    monkeypatch.setattr(provider, 'network', lambda: httpx.Client(transport=httpx.MockTransport(broker), trust_env=False))
    with api.LOCK:
        api.FLOWS.clear()
        api.SESSIONS.clear()
    with hr_runtime.LOCK:
        hr_runtime.WINDOWS.clear()
    app = FastAPI()
    app.include_router(api.router)
    hr_data_policy.install(app)

    def login(role):
        client = TestClient(app, base_url=ORIGIN, headers={'Origin': ORIGIN}, follow_redirects=False)
        response = client.get(api.PREFIX + '/authorize')
        assert response.status_code == 307
        params = parse_qs(urlparse(response.headers['Location']).query)
        assert params['resource'] == [MCP] and params['code_challenge_method'] == ['S256']
        broker.challenges[role] = params['code_challenge'][0]
        state = params['state'][0]
        before = client.get(api.PREFIX + '/callback', params=dict(state=state, code=role, iss='https://wrong.example.test'))
        assert before.status_code == 401
        response = client.get(api.PREFIX + '/authorize')
        params = parse_qs(urlparse(response.headers['Location']).query)
        state = params['state'][0]
        broker.challenges[role] = params['code_challenge'][0]
        callback = dict(state=state, code=role, iss=ISSUER)
        response = client.get(api.PREFIX + '/callback', params=callback)
        assert response.status_code == 303 and response.headers['Location'] == '/hr/assistant'
        assert 'fixture-delegated-' not in client.cookies[api.COOKIE]
        assert client.get(api.PREFIX + '/callback', params=callback).status_code == 401
        assert client.get(api.PREFIX + '/session').raise_for_status().json()['role'] == broker.identities[role].get('role', role)
        return client

    return broker, login


def ask(client, text):
    return client.post(api.PREFIX + '/query', json={'question': text})


def preview(client, payload):
    return client.post(api.PREFIX + '/draft/preview', json=payload)


def confirm(client, draft, confirmed=True):
    return client.post(api.PREFIX + '/draft/confirm', json={'preview': draft, 'confirmed': confirmed})


def test_household_reference_path_uses_no_company_data_without_configuration(monkeypatch):
    monkeypatch.delenv('KLINK_ATTENDANCE_MCP_URL', raising=False)
    app = FastAPI()
    app.include_router(api.router)
    hr_data_policy.install(app)
    client = TestClient(app)
    assert client.get(api.PREFIX + '/connection').json()['configured'] is False
    assert ask(client, '이번 주 근무시간 확인해줘').status_code == 423
    assert client.get('/api/control/admin/attendance-close').status_code == 423


def test_employee_preview_confirmation_retry_and_human_approval(fixture):
    broker, login = fixture
    employee = login('employee')
    assert '퇴근 누락' in ask(employee, '내가 처리할 근태 마감 보여줘').text
    application = dict(kind='correction', start=str(DAY), end=str(DAY), check_out='18:00',
                       evidence_status='none', reason='퇴근 시각이 누락된 시험 신청')
    missing = preview(employee, dict(kind='application', application={**application, 'evidence_status': None}))
    assert missing.status_code == 422 and application['reason'] not in missing.text
    draft = preview(employee, dict(kind='application', application=application)).raise_for_status().json()['preview']
    assert not broker.writes
    assert confirm(employee, draft, False).status_code == 422
    assert confirm(employee, draft, 1).status_code == 422
    modified = deepcopy(draft)
    modified['draft']['application']['check_out'] = '19:00:00'
    assert confirm(employee, modified).status_code == 409
    assert not broker.writes
    submitted = confirm(employee, draft).raise_for_status().json()
    assert submitted['status'] == 'submitted'
    assert confirm(employee, draft).raise_for_status().json() == submitted
    assert len(broker.writes) == 1 and broker.employee_week['records'][-1]['end'] is None
    assert submitted['approval_id'] not in ask(employee, '내가 처리할 근태 마감 보여줘').text
    manager = login('manager')
    other = login('other')
    review = dict(kind='review', approval_id=submitted['approval_id'], decision='approved')
    assert preview(employee, review).status_code == 403
    assert preview(other, review).status_code == 403
    review_result = preview(manager, review).raise_for_status().json()
    assert review_result['details']['review']['application']['check_out'] == '18:00:00'
    broker.identities['manager']['team_ids'] = ['team-b']
    assert confirm(manager, review_result['preview']).status_code == 403
    broker.identities['manager']['team_ids'] = ['team-a']
    assert confirm(manager, review_result['preview']).raise_for_status().json()['status'] == 'approved'
    assert '24시간 00분' in ask(employee, '이번 주 근무시간 보여줘').text
    assert broker.employee_week['records'][-1]['end'] == stamp(DAY,'18:00')


def test_scoped_reports_and_zero_model_clock_calculations(fixture):
    broker, login = fixture
    employee, manager, executive = login('employee'), login('manager'), login('executive')
    assert ask(employee, '부서 근태 리포트 보여줘').status_code == 403
    assert '시험 ea' in ask(manager, '팀 근태 현황을 보여줘').text
    broker.bad_scope = True
    assert ask(manager, '팀 근태 현황을 보여줘').status_code == 403
    assert ask(employee, '내 근무시간 보여줘').status_code == 403
    broker.bad_scope = False
    before = len(broker.calls)
    result = ask(executive, '부서 근태 리포트 보여줘').raise_for_status()
    assert 'dept-a-집계' in result.text and 'dept-b' not in result.text and '시험 ea' not in result.text
    patterns = next(table for table in result.json()['result']['tables'] if table['title'] == '요일별 근태 패턴')
    assert '화' not in ''.join(str(row) for row in patterns['rows'])
    assert '월말 초과근무' in result.text
    assert [name for _, name, _ in broker.calls[before:]] == ['attendance_whoami','get_overtime_report']
    trend = ask(executive, '부서 근태 추이를 보여줘').raise_for_status().json()['result']
    assert [row[0] for row in trend['tables'][0]['rows']] == ['2026-09','2026-10','2026-11']
    assert '18시간 00분' in ask(employee, '이번 주 2시간 더 일하면 근무시간 합계는?').text
    assert ask(employee, '근무시간 출근 09:00 퇴근 18:00 휴게 1시간 계산해줘').json() == {'handled':False}


@pytest.mark.parametrize('kind, fields', [
    ('remote', {'location':'자택'}), ('flex', {'work_start':'10:00','work_end':'19:00'}),
    ('trip', {'destination':'시험 사업소','cost_krw':0}),
])
def test_application_types_check_calendar_and_submit_only_after_confirmation(fixture, kind, fields):
    broker, login = fixture
    employee = login('employee')
    application = dict(kind=kind, start='2026-11-27', end='2026-11-27', reason='업무 확인', **fields)
    preview_result = preview(employee, dict(kind='application', application=application)).raise_for_status().json()
    assert preview_result['warnings'] and not broker.writes
    assert confirm(employee, preview_result['preview']).raise_for_status().json()['status'] == 'submitted'
    assert len(broker.writes) == 1


def test_shift_schedule_respects_leave_and_saves_a_draft(fixture):
    broker, login = fixture
    manager = login('manager')
    query = dict(kind='schedule', team_id='team-a', start='2026-11-27', end='2026-11-27')
    assert preview(manager, {**query, 'team_id':'team-b'}).status_code == 403
    result = preview(manager, query).raise_for_status().json()
    assert result['details']['shifts'][0]['selected'] == ['ea']
    assert '1명 배정 필요' in result['warnings'][0]
    edited = preview(manager, {**query, 'assignments':{'d1':['ea','eb']}}).raise_for_status().json()
    assert any('휴무·일정 충돌' in issue for issue in edited['warnings'])
    assert not broker.writes
    assert confirm(manager, edited['preview']).raise_for_status().json()['status'] == 'saved_draft'


def test_hr_scope_and_read_only_company_connection(fixture, monkeypatch):
    broker, login = fixture
    hr, employee = login('hr'), login('employee')
    assert '시험 ea' in ask(hr, '담당 직원 근태 이상 보여줘').text
    assert broker.calls[-1][2]['scope'] == {'kind':'departments', 'ids':['dept-a']}
    monkeypatch.delenv('KLINK_ATTENDANCE_ALLOW_WRITES')
    draft = preview(employee, dict(kind='application', application=dict(kind='remote',
        start='2026-11-27', end='2026-11-27', location='자택', reason='시험 요청'))).raise_for_status().json()
    assert not draft['writes_enabled'] and confirm(employee, draft['preview']).status_code == 423
    assert not broker.writes


def test_scheduler_routes_thresholds_and_weekly_report_without_duplicate_delivery(fixture):
    broker, _ = fixture
    for _ in range(2):
        jobs.due_work(provider.configuration(), 'fixture-delegated-scheduler', DAY, DAY.weekday())
    issues = [args for _, tool, args in broker.calls if tool == 'send_alert']
    assert [(item['level'], item['recipient_role']) for item in issues[:5]] == [
        (1,'employee'), (2,'employee'), (2,'manager'), (3,'manager'), (3,'hr')]
    assert len(broker.writes) == 6
    assert all(item['accumulated_minutes'] == 960 for item in issues)
    assert any(tool == 'publish_attendance_report' for _, tool, _ in broker.calls)


def test_exact_night_holiday_and_break_overlap_uses_company_settings():
    raw = week()
    raw['schedules'][1]['kind'] = 'holiday'
    raw['records'] = [dict(id='night', revision='r1', day='2026-11-23',
                           **span('2026-11-23','21:00','07:00','2026-11-24'),
                           breaks=[span('2026-11-23','23:00','00:00','2026-11-24')],
                           status='approved', work_type='office')]
    ledger = Ledger.model_validate(raw)
    totals = summarize(ledger, measures(ledger))
    assert (totals['actual'], totals['regular'], totals['holiday'], totals['night']) == (540,120,420,420)
