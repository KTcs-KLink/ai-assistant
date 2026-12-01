"""D01-04: exact intervals, missing data, ownership and approval transitions."""
from copy import deepcopy
from datetime import date
import hashlib
import json
from shutil import copyfile
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
import pytest

from server import benefits_api, hr_attendance, hr_data_policy, hr_employee_work as work, hr_identity, hr_runtime
from server import hr_tools, hr_work_api, hr_work_store


ROUTE = '/api/benefits/hr/assistant-route'
WORK = '/api/benefits/hr/work'


def fixture_session(request: Request):
    # Accept the component app's synthetic cookies while retaining account binding and expiry checks.
    key = hashlib.sha256(request.cookies.get(benefits_api.COOKIE, '').encode()).hexdigest()
    with benefits_api.LOCK:
        session = benefits_api.SESSIONS.get(key)
    if not session or session.get('_invalidated') or session['expires'] <= time.time():
        raise HTTPException(401, 'Fixture session has expired')
    if session.get('personal_identity'):
        hr_identity.principal(session)
    return session


class Context:
    period = '2026-10'
    as_of = date(2026, 10, 31)

    def __init__(self):
        self.data = dict(work_schedules=[dict(worked_on='2026-10-01', day_type='workday',
            planned_start='2026-10-01T09:00:00+09:00', planned_end='2026-10-01T18:00:00+09:00',
            break_minutes=60, approval_status='approved')], attendance_records=[dict(worked_on='2026-10-01',
            check_in_at='2026-10-01T09:00:00+09:00', check_out_at='2026-10-01T18:00:00+09:00',
            break_minutes=60, actual_minutes=480, approval_status='approved')],
            attendance_periods=[dict(period='2026-10', status='closed_to_date', complete_through='2026-10-01')])
        self.extra = dict(mobile=[], attendance_corrections={})

    def raw(self, conn=None):
        return self.data

    def records(self, kind, **kwargs):
        return self.extra.get(kind, kwargs.get('default', []))


def test_exact_work_break_and_zero_break():
    ctx = Context()
    row = hr_attendance.analyze(ctx)[0][0]
    assert (row['minutes'], row['elapsed_minutes'], row['break_minutes'], row['confirmed']) == (480, 540, 60, True)
    ctx.data['attendance_records'][0].update(break_minutes=0, actual_minutes=540)
    assert hr_attendance.analyze(ctx)[0][0]['minutes'] == 540


@pytest.mark.parametrize('change, flag', [
    ({'check_out_at': None}, '퇴근 누락'),
    ({'check_out_at': '2026-10-01T08:00:00+09:00'}, '출퇴근 순서'),
    ({'check_out_at': '2026-10-03T18:00:00+09:00'}, '24시간'),
    ({'check_out_at': '2026-10-01T18:00:00'}, '시간대'),
    ({'check_in_at': '2026-10-02T09:00:00+09:00'}, '출근일'),
    ({'break_minutes': None}, '휴게시간 미확인'),
    ({'break_minutes': -1}, '휴게시간 미확인'),
    ({'break_minutes': 600}, '휴게시간이'),
    ({'actual_minutes': 500}, '승인시간·출퇴근 계산 불일치'),
])
def test_invalid_or_incomplete_records_never_enter_confirmed_total(change, flag):
    ctx = Context()
    ctx.data['attendance_records'][0].update(change)
    row = hr_attendance.analyze(ctx)[0][0]
    assert row['minutes'] is None and not row['confirmed']
    assert flag in ' · '.join(row['flags'])


def test_duplicate_ledger_does_not_select_arbitrary_record():
    ctx = Context()
    ctx.data['attendance_records'].append(deepcopy(ctx.data['attendance_records'][0]))
    row = hr_attendance.analyze(ctx)[0][0]
    assert row['minutes'] is None and '근태 원장 중복 확인' in row['flags']


def test_approved_outside_close_and_pending_records_are_provisional():
    ctx = Context()
    ctx.data['attendance_periods'] = []
    row = hr_attendance.analyze(ctx)[0][0]
    assert row['minutes'] == 480 and not row['confirmed'] and row['authority'] == '승인 원장·미마감'
    ctx.data['attendance_records'][0]['approval_status'] = 'pending'
    row = hr_attendance.analyze(ctx)[0][0]
    assert row['minutes'] == 480 and not row['confirmed'] and '근태 승인 대기' in row['flags']


def test_night_mobile_and_duplicates():
    ctx = Context()
    ctx.data['attendance_records'] = []
    ctx.data['work_schedules'][0].update(planned_start='2026-10-01T22:00:00+09:00', planned_end='2026-10-02T06:00:00+09:00')
    ctx.extra['mobile'] = [dict(day='2026-10-01', start='22:00', end='06:00', break_minutes=60)]
    row = hr_attendance.analyze(ctx)[0][0]
    assert row['minutes'] == 420 and row['end'].startswith('2026-10-02') and not row['confirmed']
    ctx.extra['mobile'].append(deepcopy(ctx.extra['mobile'][0]))
    row = hr_attendance.analyze(ctx)[0][0]
    assert row['minutes'] is None and '모바일 관측 중복 확인' in row['flags']


def test_unplanned_work_and_conflicting_close_cannot_be_confirmed():
    ctx = Context()
    ctx.data['work_schedules'][0]['day_type'] = 'off'
    assert hr_attendance.analyze(ctx)[0][0]['minutes'] is None
    ctx.data['work_schedules'][0]['day_type'] = 'workday'
    ctx.data['attendance_periods'].append(dict(period='2026-10', status='closed_to_date', complete_through='2026-10-02'))
    row, closed = hr_attendance.analyze(ctx)
    assert closed is None and not row[0]['confirmed']


def test_chat_values_use_explicit_clock_and_overnight_date():
    values = hr_attendance.chat_values('대상일 2026-11-16 출근 오전 9시 퇴근 오후 6시 휴게 0분 사유는 기록 누락', date(2026,11,24))
    assert values == dict(day='2026-11-16', check_in='09:00', check_out='18:00', break_minutes='0', reason='기록 누락')
    assert hr_attendance.chat_values('다음날 퇴근 06:00', date(2026,11,24), {'day':'2026-11-16'}) == dict(check_out='06:00', end_day='2026-11-17')
    assert hr_attendance.chat_values('퇴근일 2026-11-17', date(2026,11,24)) == dict(end_day='2026-11-17')
    assert hr_attendance.chat_values('대상일 2026-11-16', date(2026,11,24)) == dict(day='2026-11-16')


@pytest.mark.parametrize('text', ['퇴근 25:00', '출근 오전 13시', '퇴근 18:00 또는 퇴근 19:00', '다음날 퇴근 06:00'])
def test_ambiguous_or_invalid_chat_time_is_rejected(text):
    with pytest.raises(HTTPException) as error:
        hr_attendance.chat_values(text, date(2026,11,24))
    assert error.value.status_code == 422


@pytest.fixture(scope='module')
def seed(tmp_path_factory):
    directory = tmp_path_factory.mktemp('d01-04-seed')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(hr_identity, 'DIRECTORY', directory)
        patch.setattr(hr_data_policy, 'require_employee_database', lambda: None)
        hr_identity.provision()
    return directory, json.loads((directory/'demo-access.json').read_text(encoding='utf-8'))


@pytest.fixture
def clients(seed, tmp_path, monkeypatch):
    directory, access = seed
    copyfile(directory/'personal.sqlite3', tmp_path/'personal.sqlite3')
    monkeypatch.setattr(hr_identity, 'DIRECTORY', tmp_path)
    monkeypatch.setattr(hr_data_policy, 'require_employee_database', lambda: None)
    monkeypatch.setattr(work, 'today', lambda:date(2026,11,24))
    hr_runtime.WINDOWS.clear()
    app = FastAPI()
    for router in (benefits_api.router, hr_tools.router, hr_work_api.router):
        app.include_router(router)
    app.dependency_overrides[benefits_api.current] = fixture_session

    def login(username):
        browser = TestClient(app)
        if username == 'guest':
            browser.post('/api/benefits/session/demo').raise_for_status()
        else:
            row = next(row for row in access if row['username']==username)
            browser.post('/api/benefits/session/personal-login', json={key:row[key] for key in ('username','password')}).raise_for_status()
        return browser
    return login


def ask(browser, question):
    return browser.post(ROUTE, json={'question':question}).raise_for_status().json()


def preview(browser, draft, text, values=None):
    return browser.post(WORK+'/preview', json={**{key:draft[key] for key in ('id','template','binding','revision')},
        'values':values or {row['key']:row['value'] for row in draft['fields']}, 'attendance_text':text})


def test_full_chat_flow_only_approved_request_changes_own_record(clients):
    owner, other = clients('hr.a'), clients('hr.b')
    result = ask(owner, '이번 달 근무시간 확인하고 누락된 기록 있으면 정정 신청서 작성해줘')['result']
    assert result['attendance_summary']['unknown_days'] > 0
    assert '미확인 시간은 합계에서 제외' in result['text']
    draft = result['draft']
    assert not any(row['value'] for row in draft['fields'] if row['key'] in {'check_in','check_out','reason'})
    partial = preview(owner, draft, '퇴근 18:00').raise_for_status().json()
    assert not partial['submittable'] and '신청 사유' in partial['issues']
    draft['revision'] = partial['item']['revision']
    full = preview(owner, draft, '신청 사유는 모바일 퇴근 기록 누락', partial['item']['values']).raise_for_status().json()
    assert full['submittable']
    assert preview(other, draft, '퇴근 18:00').status_code == 403
    item = full['item']
    path = f"{WORK}/items/{item['id']}/submit"
    assert owner.post(path,json={'revision':item['revision'],'confirmed':False}).status_code == 422
    assert other.post(path,json={'revision':item['revision'],'confirmed':True}).status_code == 404
    submitted = owner.post(path,json={'revision':item['revision'],'confirmed':True}).raise_for_status().json()
    lookup = '2026-11-16 근무시간 합계 계산해줘'
    assert '퇴근 누락' in json.dumps(ask(owner,lookup),ensure_ascii=False)
    assert hr_work_store.review(submitted['id'],submitted['revision'],'approved')['status'] == 'approved'
    after = ask(owner,lookup)['result']
    assert after['attendance_summary']['observation_minutes'] == 480
    assert after['attendance_summary']['confirmed_minutes'] == 0
    assert '정정 승인 원장' in json.dumps(after,ensure_ascii=False)
    assert '정정 승인 원장' not in json.dumps(ask(other,lookup),ensure_ascii=False)
    with pytest.raises(HTTPException):
        hr_work_store.review(submitted['id'],submitted['revision'],'approved')


def test_correction_requires_time_and_cannot_silently_roll_to_next_day(clients):
    owner = clients('hr.a')
    draft = ask(owner, '2026-11-16 근태 정정 신청서 작성해줘')['result']['draft']
    incomplete = preview(owner,draft,'사유는 기록 누락').raise_for_status().json()
    assert '정정할 출근 또는 퇴근 시각' in incomplete['issues']
    draft['revision'] = incomplete['item']['revision']
    invalid = preview(owner,draft,'퇴근 06:00', incomplete['item']['values']).raise_for_status().json()
    assert not invalid['submittable'] and '자정' in invalid['issues'][0]
    draft['revision'] = invalid['item']['revision']
    night = preview(owner,draft,'출근 22:00 다음날 퇴근 06:00 휴게 60분', invalid['item']['values']).raise_for_status().json()
    assert night['submittable'] and night['item']['values']['end_day'] == '2026-11-17'
    future = ask(owner, '2026-11-24 근태 정정 신청서 작성해줘')['result']['draft']
    tomorrow = preview(owner,future,'출근 22:00 다음날 퇴근 06:00 휴게 60분 사유는 기록 누락').raise_for_status().json()
    assert not tomorrow['submittable'] and '미래 날짜' in tomorrow['issues'][0]


def test_break_only_correction_uses_known_clocks_and_can_be_zero(clients):
    owner = clients('hr.a')
    draft = ask(owner, '2026-11-02 근태 정정 신청서 작성해줘')['result']['draft']
    changed = preview(owner,draft,'휴게 0분 사유는 휴게시간 입력 오류').raise_for_status().json()
    assert changed['submittable']
    item = changed['item']
    submitted = owner.post(f"{WORK}/items/{item['id']}/submit",json={'revision':item['revision'],'confirmed':True}).raise_for_status().json()
    hr_work_store.review(submitted['id'],submitted['revision'],'approved')
    result = ask(owner,'2026-11-02 근무시간 합계 계산해줘')['result']
    assert result['attendance_summary']['confirmed_minutes'] == 540


def test_correcting_an_existing_overnight_record_can_end_on_the_workday(clients):
    owner = clients('hr.a')
    draft = ask(owner, '2026-11-13 근태 정정 신청서 작성해줘')['result']['draft']
    values = {'day': '2026-11-13', 'check_in': '09:00', 'check_out': '18:00',
              'break_minutes': '60', 'reason': '당일 근무 시각 보완'}
    same_day = preview(owner, draft, None, values).raise_for_status().json()
    assert same_day['submittable'], same_day['issues']

    draft['revision'] = same_day['item']['revision']
    next_day = preview(owner, draft, None, {**values, 'end_day': '2026-11-14'}).raise_for_status().json()
    assert not next_day['submittable']
    assert '24시간' in next_day['issues'][0]

    draft['revision'] = next_day['item']['revision']
    overnight = preview(owner, draft, None, {**values, 'check_in': '22:00', 'check_out': '06:00'}).raise_for_status().json()
    assert overnight['submittable'], overnight['issues']


@pytest.mark.parametrize('question', ['근태 이상 탐지 기준을 알려줘', '근무시간 계산 방법을 알려줘',
    '근태 정정 시 제출할 서류를 알려줘', '근로시간과 휴게시간 규정을 알려줘'])
def test_attendance_policy_questions_keep_source_checked_rag(clients, question):
    assert ask(clients('hr.a'),question)['action'] == 'rag'


def test_ownership_and_invalid_date_ranges(clients):
    owner, guest = clients('hr.a'), clients('guest')
    assert guest.post(ROUTE,json={'question':'근무시간 합계 계산해줘'}).status_code == 403
    assert owner.post(ROUTE,json={'question':'hr.b 근무시간 합계 계산해줘'}).status_code == 403
    for question in ['2026-11-19부터 2026-11-16까지 근무시간 합계 계산해줘',
                     '2026-10-30부터 2026-11-02까지 근무시간 합계 계산해줘']:
        assert owner.post(ROUTE,json={'question':question}).status_code == 422


def test_initial_form_fill_keeps_attendance_times_and_zero_break(clients):
    browser = clients('hr.a')
    response = browser.post(WORK+'/form-draft',data={'text':'2026-11-16 근태 정정 신청서 작성해줘. 출근 09:00 퇴근 18:00 휴게 0분 사유는 기록 누락'})
    value = response.raise_for_status().json()
    assert value['kind'] == 'employee'
    fields = {row['key']:row['value'] for row in value['result']['draft']['fields']}
    assert fields['check_out'] == '18:00' and fields['break_minutes'] == '0' and fields['day'] == '2026-11-16'


@pytest.mark.parametrize('question, expected', [
    ('근무시간 출근 09:00 퇴근 18:00 휴게 1시간 계산해줘', '8시간 00분'),
    ('근무시간 09:00~18:00 휴게 1시간 15분 계산해줘', '7시간 45분'),
    ('근무시간 출근 22:00 다음날 퇴근 06:00 휴게 60분 계산해줘', '7시간 00분'),
    ('근무시간 출근 09:00 퇴근 18:00 계산해줘', '휴게시간을 알려'),
    ('근무시간 출근 22:00 퇴근 06:00 휴게 0분 계산해줘', '자정을 넘긴 근무'),
])
def test_supplied_time_calculation_never_substitutes_personal_record(clients, monkeypatch, question, expected):
    def no_ledger(*args, **kwargs):
        pytest.fail('Supplied-time calculation must not read the attendance ledger.')

    monkeypatch.setattr(hr_attendance, 'analyze', no_ledger)
    result = ask(clients('hr.a'), question)['result']
    assert expected in result['text']
    assert result['sources'] == [work.basis('사용자가 입력한 출퇴근·휴게시간')]
