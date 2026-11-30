import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient

from server import hr_evidence, hr_welfare

from . import onboarding, onboarding_api, onboarding_welfare, service, store
from .onboarding_delivery import Outcome, Settings


BASE = '/api/benefits/hr/new-hires/chat'
KEY = 'master-onboarding-test-credential'
HEADERS = {'Origin': 'http://testserver'}
SOURCE = Path(__file__).resolve().parents[2] / 'outputs/klink_hr_review_expansion_20261119/data/active-sources.jsonl'


def test_reference_master_onboarding_authorizes_only_reviewed_mail(tmp_path, monkeypatch):
    settings = Settings(mode='live', welcome_provider='gmail', gmail_sender='sender@example.test',
                        gmail_app_password='testtesttesttest', access_code_sha256=hashlib.sha256(KEY.encode()).hexdigest())
    monkeypatch.setattr(store, 'DATA', tmp_path)
    monkeypatch.setattr(store, 'DB', tmp_path / 'operations.sqlite3')
    monkeypatch.setattr(onboarding_api, 'load_settings', lambda: settings)
    monkeypatch.setattr(onboarding, 'start_worker', lambda *_: None)
    monkeypatch.setattr(onboarding_api.hr_runtime, 'limit', lambda *_: None)
    rows = [json.loads(line) for line in SOURCE.read_text(encoding='utf-8').splitlines()]
    originals = [row for row in rows if row['id'] in hr_welfare.MAP['sources']]
    monkeypatch.setattr(hr_evidence, 'corpus', lambda: (originals,))

    def post(client, action, body):
        return client.post(BASE + action, json=body, headers=HEADERS)

    entries = [
        dict(hire_number='T-01', name='테스트 입사자', recipient='recipient@example.test',
             starts_on='2026-11-25', department='지원팀'),
        dict(hire_number='T-02', name='두 번째 입사자', recipient='second@example.test',
             starts_on='2026-11-25', department='기획, 운영팀', job_title='운영 담당'),
    ]
    with TestClient(service.app) as client:
        assert client.get('/api/runtime/data-policy').json()['synthetic_data_enabled'] is False
        assert client.get(BASE + '/access').json() == {'available': True, 'authorized': False}
        assert post(client, '/roster', {}).status_code == 401
        assert post(client, '/register', {'entries': entries}).status_code == 401
        day = '2026-11-25'
        first = {'starts_on': day, 'updates': [{'hire_number': 'T-01', 'first_day_time': '11월 30일 오전 9시',
                                               'first_day_place': '본사 1층 안내데스크'}]}
        assert post(client, '/welcome-details', first).status_code == 401
        assert post(client, '/access', {'code': 'different'}).status_code == 401
        assert client.post(BASE + '/access', json={'code': KEY}, headers={'Origin': 'https://elsewhere.example'}).status_code == 403
        assert post(client, '/access', {'code': KEY}).raise_for_status().json()['authorized'] is True
        access = client.get(BASE + '/access')
        history_key = access.json()['history_key']
        assert len(history_key) == 64 and access.headers['cache-control'] == 'no-store'
        assert client.post('/api/benefits/session/personal-login', json={}, headers=HEADERS).status_code == 410
        assert client.get('/api/control/admin/work-approvals').status_code == 423

        invalid = [entries[0], {**entries[1], 'recipient': 'invalid-address'}]
        assert post(client, '/register', {'entries': invalid}).status_code == 422
        assert store.rows('SELECT id FROM onboarding_new_hires') == []
        saved = post(client, '/register', {'entries': entries}).raise_for_status().json()
        assert saved == {'registered': 2, 'updated': 0, 'existing': 0}
        legacy_roster = 'T-01,테스트 입사자,recipient@example.test,2026-11-25,지원팀'
        assert post(client, '/register', {'roster': legacy_roster}).raise_for_status().json()['existing'] == 1
        roster_query = {'starts_on': day}
        incomplete = post(client, '/roster', roster_query).raise_for_status().json()
        assert incomplete['mail'] is None and incomplete['missing_recipients'] == []
        assert {row['hire_number']: row['fields'] for row in incomplete['first_day_needed']} == {
            entry['hire_number']: list(onboarding.FIRST_DAY_FIELDS) for entry in entries}
        wrong_day = {**first, 'starts_on': '2026-11-26'}
        assert post(client, '/welcome-details', wrong_day).status_code == 409
        mixed = {**first, 'updates': first['updates'] + [{'hire_number': 'T-99', 'preparation': '없음'}]}
        assert post(client, '/welcome-details', mixed).status_code == 409
        assert post(client, '/roster', roster_query).json()['first_day_needed'] == incomplete['first_day_needed']
        assert post(client, '/welcome-details', first).status_code == 204
        partial = post(client, '/roster', roster_query).raise_for_status().json()
        assert partial['mail'] is None
        assert next(entry['fields'] for entry in partial['first_day_needed'] if entry['hire_number'] == 'T-01') == ['preparation']
        finish = {'starts_on': day, 'updates': [
            {'hire_number': 'T-01', 'preparation': '준비 서류는 없습니다'},
            {'hire_number': 'T-02', 'first_day_time': '오전 10시', 'first_day_place': '온라인 안내 링크',
             'preparation': '사원증 사진을 첫 출근일에 제출'},
        ]}
        assert post(client, '/welcome-details', finish).status_code == 204
        result = post(client, '/roster', roster_query).raise_for_status().json()
        assert result['mode'] == 'live' and result['delivery']['sender'] == 'sender@example.test'
        assert result['first_day_needed'] == []
        drafts = result['mail']['drafts']
        assert [draft['recipient'] for draft in drafts] == ['recipient@example.test', 'second@example.test']
        assert '기획, 운영팀' in drafts[1]['body'] and '운영 담당' in drafts[1]['body']
        assert all(text in drafts[0]['body'] for text in ('11월 30일 오전 9시', '2026년 11월 25일', '본사 1층 안내데스크',
                                                          '별도로 준비하실 서류는 없습니다'))
        assert '접속 안내 온라인 안내 링크' in drafts[1]['body']
        for draft in drafts:
            assert 'KTcs의 운영 여부, 적용 대상' in draft['body']
            assert all(label not in draft['body'] for label in ('한전 원문 근거', '복지업무 실무지침', '제37조 건강진단'))
            assert all(title in draft['body'] for _, title, *_ in hr_welfare.PROGRAMS)
            assert '전력공로금' not in draft['body']
        assert store.rows('SELECT state FROM onboarding_welcome_mail') == []

        approved = {key: result['mail'][key] for key in ('entries', 'review')} | {'confirmed': True}
        adjusted = {'starts_on': day, 'updates': [{'hire_number': 'T-01', 'first_day_time': '11월 30일 오전 10시'}]}
        assert post(client, '/welcome-details', adjusted).status_code == 204
        assert post(client, '/confirm', approved).status_code == 409
        assert post(client, '/welcome-details', first).status_code == 204
        tampered = {**approved, 'entries': [{**approved['entries'][0], 'recipient': 'other@example.test'}, approved['entries'][1]]}
        assert post(client, '/confirm', tampered).status_code == 409
        reference = onboarding_welfare.reference_text()
        with monkeypatch.context() as changed:
            changed.setattr(onboarding_welfare, 'reference_text', lambda: reference + '\n확인 안내 변경')
            assert post(client, '/confirm', approved).status_code == 409
        with monkeypatch.context() as unavailable:
            unavailable.setattr(hr_evidence, 'corpus', lambda: (originals[1:],))
            result = post(client, '/roster', {'starts_on': '2026-11-25'}).raise_for_status().json()
            assert result['mail'] is None and '원문' in result['mail_error']
            assert post(client, '/confirm', approved).status_code == 503
        assert store.rows('SELECT state FROM onboarding_welcome_mail') == []
        assert post(client, '/confirm', approved).raise_for_status().json()['queued'] == 2
        assert post(client, '/confirm', approved).raise_for_status().json()['queued'] == 0
        assert post(client, '/welcome-details', adjusted).status_code == 409

        sent = []

        def mock_send(_, message):
            sent.append((message.recipient, message.subject, message.body))
            return Outcome('accepted')

        onboarding.run_once(settings, send_welcome=mock_send)
        assert sent == [(draft['recipient'], draft['subject'], draft['body']) for draft in drafts]
        status = client.get(BASE + '/status?starts_on=2026-11-25').raise_for_status().json()
        assert [entry['welcome']['state'] for entry in status['items']] == ['accepted', 'accepted']
        assert client.delete(BASE + '/access', headers=HEADERS).status_code == 204
        assert 'history_key' not in client.get(BASE + '/access').json()
        assert post(client, '/access', {'code': KEY}).raise_for_status().json()['authorized']
        assert client.get(BASE + '/access').json()['history_key'] != history_key
        assert client.delete(BASE + '/access', headers=HEADERS).status_code == 204
        assert post(client, '/roster', {}).status_code == 401
