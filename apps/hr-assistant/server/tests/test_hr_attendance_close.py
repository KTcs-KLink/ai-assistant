"""Attendance close combines real approval states before offering a correction."""
from datetime import date
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import openai
import pytest

from scripts.prepare_hr_attendance_close_demo import seed_cases
from server import benefits_api, hr_attendance, hr_attendance_close, hr_attendance_close_tool as tool
from server import hr_data_policy, hr_employee_work, hr_identity, hr_runtime, hr_tools, hr_work_api, hr_work_store
from server.tests.test_hr_attendance_d01_04 import fixture_session


ROUTE = '/api/benefits/hr/assistant-route'
WORK = '/api/benefits/hr/work'
OPEN = '2026-11-16 근태 마감 정정 열어줘'
TODAY = date(2026, 11, 25)


@pytest.fixture
def clients(tmp_path, monkeypatch):
    # In-memory component app with an isolated synthetic store. The live reference gate is tested separately.
    monkeypatch.setattr(hr_data_policy, 'require_employee_database', lambda: None)
    monkeypatch.setattr(hr_identity, 'DIRECTORY', tmp_path)
    monkeypatch.setattr(hr_employee_work, 'today', lambda: TODAY)
    monkeypatch.setattr(tool.benefit_explanation, 'settings', lambda: ('', ''))
    hr_runtime.WINDOWS.clear()
    hr_identity.provision()
    seed_cases()
    access = json.loads((tmp_path/'demo-access.json').read_text(encoding='utf-8'))
    app = FastAPI()
    for router in (benefits_api.router, hr_tools.router, hr_work_api.router):
        app.include_router(router)
    app.dependency_overrides[benefits_api.current] = fixture_session

    def login(username):
        client = TestClient(app)
        if username == 'guest':
            client.post('/api/benefits/session/demo').raise_for_status()
        else:
            row = next(row for row in access if row['username'] == username)
            client.post('/api/benefits/session/personal-login', json={k: row[k] for k in ('username', 'password')}).raise_for_status()
        return client

    return login


def ask(client, question):
    return client.post(ROUTE, json={'question': question}).raise_for_status().json()


def save(client, draft, values, text):
    fields = {key: draft[key] for key in ('id', 'template', 'binding', 'revision')}
    return client.post(WORK+'/preview', json=dict(fields, values=values, attendance_text=text)).raise_for_status().json()


def test_only_employee_actions_are_returned_after_all_sources_are_checked(clients):
    person = clients('hr.a')
    reply = ask(person, tool.QUICK_PROMPT)
    result = reply['result']
    assert reply['tool'] == tool.TOOL_NAME
    assert result['close_review']['actionable_days'] == 1
    assert result['close_review']['reconciled'] == {
        'pending_correction': 1, 'applied_correction': 1, 'half_day': 1, 'shift_change': 1, 'trip': 1}
    assert [row[:2] for row in result['tables'][0]['rows']] == [['2026-11-16', '퇴근 누락']]
    assert result['followups'] == [OPEN] and 'draft' not in result
    assert 'draft' not in ask(person, '2026-11-17 근태 마감 정정 열어줘')['result']
    assert ask(person, '지난주 화요일 근태 마감 점검해줘')['result']['close_review']['start_day'] == '2026-11-17'
    assert 'draft' not in ask(clients('hr.b'), OPEN)['result']
    assert clients('guest').post(ROUTE, json={'question': tool.QUICK_PROMPT}).status_code == 403
    assert person.post(ROUTE, json={'question': 'hr.b 근태 마감 확인해줘'}).status_code == 403


def test_closing_action_opens_and_submits_real_draft_and_refreshes_close_list(clients):
    person = clients('hr.a')
    draft = ask(person, OPEN)['result']['draft']
    alternate = ask(person, OPEN)['result']['draft']
    assert person.get(f"{WORK}/items/{draft['id']}").status_code == 404
    first = save(person, draft, {'day': '2026-11-16'}, '퇴근 18:00')
    assert first['issues'] == ['신청 사유'] and not first['submittable']
    draft['revision'] = first['item']['revision']
    assert ask(person, OPEN)['result']['draft']['id'] == draft['id']
    full = save(person, draft, first['item']['values'], '신청 사유는 퇴근 기록 누락 시연')
    second = save(person, alternate, full['item']['values'], '퇴근 18:00')
    assert full['submittable'] and second['submittable']
    item = full['item']
    path = f"{WORK}/items/{item['id']}/submit"
    assert person.post(path, json={'confirmed': False, 'revision': item['revision']}).status_code == 422
    submitted = person.post(path, json={'confirmed': True, 'revision': item['revision']}).raise_for_status().json()
    assert submitted['status'] == 'submitted'
    assert ask(person, tool.QUICK_PROMPT)['result']['close_review']['actionable_days'] == 0
    assert person.post(f"{WORK}/items/{alternate['id']}/submit", json={'confirmed': True,
                       'revision': second['item']['revision']}).status_code == 409
    hr_work_store.review(item['id'], submitted['revision'], 'returned')
    reopened = ask(person, OPEN)['result']['draft']
    assert reopened['id'] == item['id'] and reopened['revision'] > submitted['revision']


@pytest.mark.parametrize('end, boundary, expected', [
    ('13:00', '13:00', []), ('12:45', '13:00', ['조퇴 가능']),
    ('13:00', None, ['반차 승인 기록 있음 · 복귀 또는 퇴근 기준 시각 확인'])])
def test_half_day_only_covers_its_confirmed_boundary(end, boundary, expected):
    def stamp(clock):
        return f'2026-11-19T{clock}:00+09:00' if clock else None

    row = {'day': '2026-11-19', 'start': stamp('09:00'), 'end': stamp(end), 'flags': ['조퇴 가능']}
    schedule = {'planned_start': stamp('09:00'), 'planned_end': stamp('18:00'), 'pm_leave_start': stamp(boundary)}
    assert hr_attendance_close.apply_exceptions(row, schedule, {'오후반차'}, [])[0] == expected
    assert hr_attendance_close.apply_exceptions(row, schedule, set(), [])[0] == ['조퇴 가능']


def test_pending_shift_and_incomplete_trip_are_not_mistaken_for_confirmed_exceptions():
    day = '2026-11-23'
    schedule = {'day_type': 'workday', 'planned_start': day+'T09:00:00+09:00'}
    shift = dict(worked_on=day, approval_status='submitted', day_type='off', break_minutes=0)
    assert hr_attendance.apply_shift_changes({day: schedule}, [shift], '2026-11')[day] == schedule
    trip = {'status': '승인', 'start': day, 'end': day}
    row = {'day': day, 'start': None, 'end': None, 'flags': ['출퇴근 모두 누락·결근 여부 확인']}
    flags, covered = hr_attendance_close.apply_exceptions(row, schedule, set(), [trip])
    assert flags == ['출장 승인 기록 있음 · 출퇴근 예외 적용 시간 확인'] and covered is None


@pytest.mark.parametrize('args, selection', [
    ({'start_day':'2026-11-01','end_day':'2026-11-25'}, 'model_tool_call'),
    ({'start_day':'2026-10-01','end_day':'2026-11-25','employee_id':'other'}, 'code')])
def test_function_call_uses_only_a_date_clue_and_rejects_expanded_scope(args, selection, monkeypatch):
    monkeypatch.setattr(tool.benefit_explanation, 'settings', lambda: ('fake', 'configured-model'))

    class Provider:
        def __init__(self, **kwargs):
            self.responses = SimpleNamespace(input_tokens=SimpleNamespace(count=self.count), create=self.create)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def count(self, **payload):
            assert json.loads(payload['input']) == {'today':'2026-11-25','date_clue':'2026-11'}
            return SimpleNamespace(input_tokens=140)

        def create(self, **payload):
            assert payload['store'] is False and payload['tools'] == [tool.TOOL]
            assert payload['tool_choice']['name'] == tool.TOOL_NAME and payload['parallel_tool_calls'] is False
            call = SimpleNamespace(type='function_call', name=tool.TOOL_NAME, arguments=json.dumps(args))
            return SimpleNamespace(status='completed', output=[call])

    monkeypatch.setattr(openai, 'OpenAI', Provider)
    window = tool.period_window('김시연 이번 달 근태 마감에서 처리할 것만 보여줘', TODAY)
    selected, trace = tool.choose_window(window, TODAY)
    assert trace['selection'] == selection and selected == window
