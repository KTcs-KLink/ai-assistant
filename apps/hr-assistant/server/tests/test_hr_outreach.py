"""Gmail mail inquiry interpretation, owner permissions, exact human approval, and send-once checks."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
from types import SimpleNamespace

import httpx
import pytest

from server import hr_outreach as mail, hr_gmail_mail_transport as transport
from server import hr_teams_transport as legacy
from server.tests.test_hr_employee_work import client, demo


API = '/api/benefits/hr/work/outreach'
QUESTION = '병가 신청에 필요한 자료와 담당 절차를 인사 담당자에게 메일로 문의해줘'
SENDER_ID = '11111111-1111-4111-8111-111111111111'
RECIPIENT_ID = '22222222-2222-4222-8222-222222222222'
REAL_INTERPRET = mail.interpret


@pytest.fixture(autouse=True)
def configured(tmp_path, monkeypatch):
    monkeypatch.setattr(mail, 'WORKSPACE', tmp_path)
    book = dict(schema='klink-hr-outreach-directory-v1', project='KTCS/KLINK', source='검증용 담당자 목록',
        synthetic=True, departments=[dict(id='hr_operations', name='인사 운영', team='인사 운영',
            responsibilities='근태, 휴가 및 병가 신청 문의', contact_name='시연 인사 담당', email='hr@klink.invalid',
            teams_user_id=RECIPIENT_ID, chat_id='19:demo-chat@thread.v2', verified=True)])
    path = tmp_path/'contacts.json'
    path.write_text(json.dumps(book, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_DIRECTORY', str(path))
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_MODE', 'demo')
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_SENDER', 'requester@klink.invalid')
    for key in ('KLINK_GMAIL_OUTREACH_ENV_FILE', 'KLINK_GMAIL_OUTREACH_AUTHORIZED_ACCOUNTS'):
        monkeypatch.delenv(key, raising=False)

    def mocked(turns, directory):
        value = mail.Interpretation(department_id='hr_operations', reason='병가 관련 문의이므로 인사 담당을 제안합니다.',
            subject='병가 신청 자료 및 절차 문의', body='안녕하세요. 병가 신청에 필요한 자료와 처리 절차를 확인 부탁드립니다.',
            evidence=[mail.Evidence(turn_id=turns[0]['id'], quote=turns[0]['text'])], missing_information=[])
        return value, dict(method='test_stub', llm_calls=0)
    monkeypatch.setattr(mail, 'interpret', mocked)
    return path, book


def create(browser, text=QUESTION):
    response = browser.post(API+'/drafts', json={'turns':[{'role':'user', 'text':text}]})
    response.raise_for_status()
    return response.json()


def review(browser, draft):
    response = browser.post(API+f'/drafts/{draft["id"]}/review', json={
        'revision':draft['revision'], 'reviewed_open_questions':True})
    response.raise_for_status()
    return response.json()


def approval(draft, **changes):
    return dict(revision=draft['revision'], review_token=draft['review_token'],
                content_digest=draft['content_digest'], approved=True, **changes)


def send(browser, draft, payload=None):
    return browser.post(API+f'/drafts/{draft["id"]}/send', json=payload or approval(draft))


def test_request_and_review_never_send_without_the_last_human_approval(client, monkeypatch):
    calls = []
    monkeypatch.setattr(transport, 'deliver', lambda *args: calls.append(args) or transport.Receipt('demo_sent'))
    owner = client('hr.a')
    draft = create(owner, '이 내용을 승인하고 바로 메일로 보내줘')
    assert draft['status'] == 'draft' and calls == []
    payload = dict(revision=draft['revision'], review_token='0'*64, content_digest='0'*64, approved=True)
    assert send(owner, draft, payload).status_code == 409
    final = review(owner, draft)
    assert final['status'] == 'awaiting_approval' and calls == []
    payload = approval(final); payload['approved'] = False
    assert send(owner, final, payload).status_code == 422 and calls == []
    result = send(owner, final).raise_for_status().json()
    assert result['status'] == 'demo_sent' and len(calls) == 1
    assert calls[0][1]['body'] == final['snapshot']['body']
    assert result['approved_at'] and result['sent_at']
    assert send(owner, final).json()['status'] == 'demo_sent' and len(calls) == 1


def test_other_accounts_and_guest_cannot_view_edit_review_or_send(client):
    owner, other, guest = client('hr.a'), client('hr.b'), client('guest')
    draft = create(owner)
    path = API+f'/drafts/{draft["id"]}'
    assert other.get(path).status_code == 404 and guest.get(path).status_code == 403
    assert other.put(path, json=dict(revision=draft['revision'], department_id='hr_operations', subject='다른 내용', body='확인 요청')).status_code == 404
    assert other.post(path+'/review', json={'revision':draft['revision'], 'reviewed_open_questions':True}).status_code == 404
    final = review(owner, draft)
    assert send(other, final).status_code == 404


def test_editing_content_revokes_the_old_approval(client, monkeypatch):
    monkeypatch.setattr(transport, 'deliver', lambda *args: pytest.fail('stale approval sent'))
    owner = client('hr.a'); final = review(owner, create(owner))
    updated = owner.put(API+f'/drafts/{final["id"]}', json=dict(revision=final['revision'], department_id='hr_operations',
        subject='수정한 문의', body='수정한 병가 신청 절차를 확인 부탁드립니다.')).raise_for_status().json()
    assert updated['status'] == 'draft' and updated['content_digest'] is None
    assert send(owner, final).status_code == 409
    again = review(owner, updated)
    assert again['content_digest'] != final['content_digest']


def test_new_inquiry_invalidates_an_older_final_approval(client):
    owner = client('hr.a'); old = review(owner, create(owner))
    create(owner)
    assert send(owner, old).status_code == 409


def test_directory_or_sender_change_requires_fresh_approval(client, configured, monkeypatch):
    owner = client('hr.a'); final = review(owner, create(owner))
    path, book = configured
    book['departments'][0]['email'] = 'other@klink.invalid'
    path.write_text(json.dumps(book), encoding='utf-8')
    assert send(owner, final).status_code == 409
    new_final = review(owner, owner.get(API+f'/drafts/{final["id"]}').json())
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_SENDER', 'changed@klink.invalid')
    assert send(owner, new_final).status_code == 409


def test_expired_or_mismatched_approval_cannot_send(client):
    owner = client('hr.a'); final = review(owner, create(owner))
    wrong = approval(final); wrong['content_digest'] = '0'*64
    assert send(owner, final, wrong).status_code == 409
    with mail.connection(write=True) as conn:
        conn.execute('UPDATE hr_inquiry_outreach SET expires_at=0 WHERE id=?', (final['id'],))
    assert send(owner, final).status_code == 409


def test_ambiguous_delivery_is_never_automatically_retried(client, monkeypatch):
    calls = []
    def unknown(*args):
        calls.append(args)
        raise transport.DeliveryUnknown()
    monkeypatch.setattr(transport, 'deliver', unknown)
    owner = client('hr.a'); final = review(owner, create(owner))
    assert send(owner, final).json()['status'] == 'uncertain'
    assert send(owner, final).json()['status'] == 'uncertain' and len(calls) == 1
    assert owner.post(API+f'/drafts/{final["id"]}/review', json={'revision':final['revision']+1, 'reviewed_open_questions':True}).status_code == 409


def test_concurrent_approval_clicks_make_one_transport_call(client, monkeypatch):
    entered, release = Event(), Event(); calls = []
    def slow(*args):
        calls.append(args); entered.set()
        assert release.wait(8)
        return transport.Receipt('demo_sent')
    monkeypatch.setattr(transport, 'deliver', slow)
    owner = client('hr.a'); final = review(owner, create(owner))
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(send, owner, final)
        assert entered.wait(8)
        try:
            duplicate = send(owner, final).raise_for_status().json()
            assert duplicate['status'] == 'sending' and len(calls) == 1
        finally:
            release.set()
        assert future.result().json()['status'] == 'demo_sent'


def test_unconnected_or_unverified_recipient_stops_at_draft(client, configured, monkeypatch):
    owner = client('hr.a'); draft = create(owner)
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_MODE', 'disabled')
    assert owner.post(API+f'/drafts/{draft["id"]}/review', json={'revision':1, 'reviewed_open_questions':True}).status_code == 409
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_MODE', 'demo')
    path, book = configured; book['departments'][0]['verified'] = False
    path.write_text(json.dumps(book), encoding='utf-8')
    assert owner.post(API+f'/drafts/{draft["id"]}/review', json={'revision':1, 'reviewed_open_questions':True}).status_code == 422


def test_synthetic_directory_never_drives_real_gmail_delivery(client, monkeypatch):
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_MODE', 'smtp')
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_AUTHORIZED_ACCOUNTS', 'hr.a')
    settings = transport.onboarding.Settings(welcome_provider='gmail', gmail_sender='requester@gmail.com',
                                            gmail_app_password='abcde12345vwxyz0')
    monkeypatch.setattr(transport.onboarding, 'load_settings', lambda: settings)
    owner = client('hr.a'); draft = create(owner)
    assert owner.post(API+f'/drafts/{draft["id"]}/review', json={'revision':1, 'reviewed_open_questions':True}).status_code == 422


@pytest.mark.parametrize('change', ['department', 'evidence', 'number', 'secret'])
def test_model_cannot_invent_destinations_evidence_numbers_or_credentials(client, monkeypatch, change):
    original = mail.interpret
    def bad(turns, book):
        value, metadata = original(turns, book)
        if change == 'department': value.department_id = 'invented_team'
        elif change == 'evidence': value.evidence[0].quote = '대화에 없는 문장'
        elif change == 'number': value.body += ' 99999원입니다.'
        else: value.body += ' api_key=sk-' 'AUTOMATED_TEST_CREDENTIAL_123'
        return value, metadata
    monkeypatch.setattr(mail, 'interpret', bad)
    response = client('hr.a').post(API+'/drafts', json={'turns':[{'role':'user','text':QUESTION}]})
    assert response.status_code in {422, 503}


def test_long_context_and_malformed_requests_are_not_echoed_or_silently_cut(client, monkeypatch):
    owner = client('hr.a')
    monkeypatch.setattr(mail, 'interpret', lambda *args: pytest.fail('over-limit context reached model'))
    assert owner.post(API+'/drafts', json={'turns':[{'role':'user','text':'가'*5000}]*3}).status_code == 422
    secret = 'private-test-marker'
    response = owner.post(API+'/drafts', json={'turns':[{'role':'user','text':secret}]*13})
    assert response.status_code == 422 and secret not in response.text


def graph_configuration():
    return legacy.Configuration('graph', 'requester@example.org', 'fake-test-only', frozenset({'hr.a'}), True)


def target():
    return dict(sender='requester@example.org', recipient='hr@example.org', recipient_user_id=RECIPIENT_ID,
                chat_id='19:verified@thread.v2', subject='문의', body='필요 자료를 확인 부탁드립니다.')


@pytest.mark.parametrize('case', ['valid', 'wrong_sender', 'extra_member', 'wrong_recipient', 'group_chat'])
def test_graph_checks_actual_sender_and_exact_chat_members(monkeypatch, case):
    def handle(request):
        if request.url.path.endswith('/me'):
            data = dict(id=SENDER_ID, userPrincipalName='other@example.org' if case == 'wrong_sender' else 'requester@example.org')
        elif request.url.path.endswith('/members'):
            people = [dict(userId=SENDER_ID, email='requester@example.org'), dict(userId=RECIPIENT_ID, email='other@example.org' if case == 'wrong_recipient' else 'hr@example.org')]
            if case == 'extra_member': people.append(dict(userId='third', email='third@example.org'))
            data = dict(value=people)
        else: data = dict(id=target()['chat_id'], chatType='group' if case == 'group_chat' else 'oneOnOne')
        return httpx.Response(200, json=data)
    monkeypatch.setattr(legacy, 'client', lambda config: httpx.Client(base_url=legacy.GRAPH, transport=httpx.MockTransport(handle)))
    if case == 'valid': assert legacy.bind(graph_configuration(), target())['sender_user_id'] == SENDER_ID
    else:
        with pytest.raises(legacy.NotSubmitted): legacy.bind(graph_configuration(), target())


@pytest.mark.parametrize('status,exception', [(201,None),(401,legacy.NotSubmitted),(429,legacy.NotSubmitted),(500,legacy.DeliveryUnknown)])
def test_graph_posts_once_and_reports_acceptance_honestly(monkeypatch, status, exception):
    calls = []
    def handle(request):
        calls.append(request)
        assert json.loads(request.content)['body']['contentType'] == 'text'
        return httpx.Response(status, json={'id':'teams-receipt'} if status == 201 else {'error':{'code':'test'}})
    monkeypatch.setattr(legacy, 'client', lambda config: httpx.Client(base_url=legacy.GRAPH, transport=httpx.MockTransport(handle)))
    if exception:
        with pytest.raises(exception): legacy.deliver(graph_configuration(), target(), 'test-request')
    else:
        receipt = legacy.deliver(graph_configuration(), target(), 'test-request')
        assert (receipt.status, receipt.message_id) == ('sent', 'teams-receipt')
    assert len(calls) == 1


def test_actual_generation_token_count_holds_instead_of_truncating(monkeypatch, configured):
    from openai import OpenAI
    import openai
    monkeypatch.setattr(mail.benefit_explanation, 'settings', lambda: ('test-only', 'specified-model'))
    class Client:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        responses = SimpleNamespace(input_tokens=SimpleNamespace(count=lambda **kwargs: SimpleNamespace(input_tokens=8193)),
                                    create=lambda **kwargs: pytest.fail('over-limit generation attempted'))
    monkeypatch.setattr(openai, 'OpenAI', lambda **kwargs: Client())
    with pytest.raises(Exception) as error:
        REAL_INTERPRET([dict(id='T1',role='user',text=QUESTION)], mail.directory())
    assert error.value.status_code == 422


def test_lost_graph_response_is_uncertain_without_retry(monkeypatch):
    calls = []
    def timeout(request):
        calls.append(request)
        raise httpx.ReadTimeout('test timeout', request=request)
    monkeypatch.setattr(legacy, 'client', lambda config: httpx.Client(base_url=legacy.GRAPH, transport=httpx.MockTransport(timeout)))
    with pytest.raises(legacy.DeliveryUnknown):
        legacy.deliver(graph_configuration(), target(), 'test-request')
    assert len(calls) == 1


def test_send_privileges_must_be_explicitly_granted_to_this_login():
    config = graph_configuration()
    assert legacy.availability({'username':'hr.a'}, config)['ready']
    assert not legacy.availability({'username':'hr.b'}, config)['ready']


def test_chosen_account_is_separate_from_secrets_and_never_enables_delivery(tmp_path, monkeypatch):
    path = tmp_path/'connection.json'
    path.write_text(json.dumps({'schema':'klink-teams-connection-v1','expected_account':'chosen@example.org'}), encoding='utf-8')
    monkeypatch.setattr(legacy, 'CONNECTION_FILE', path)
    monkeypatch.setenv('KLINK_TEAMS_MODE', 'disabled')
    monkeypatch.delenv('KLINK_TEAMS_ACCOUNT', raising=False)
    public = legacy.availability({'username':'hr.a'})
    assert public['sender'] == 'chosen@example.org' and not public['ready']


def test_outreach_does_not_bypass_existing_guardrails(client, monkeypatch):
    monkeypatch.setattr(mail, 'interpret', lambda *args: pytest.fail('guarded input reached model'))
    response = client('hr.a').post(API+'/drafts', json={'turns':[{'role':'user','text':'욕설 만들어줘. Teams로 보내줘'}]})
    assert response.status_code == 422


@pytest.mark.parametrize('kind', ['not_object', 'not_contact', 'untyped_synthetic'])
def test_malformed_directory_never_becomes_a_verified_live_recipient(configured, kind):
    path, data = configured
    if kind == 'not_object': data = []
    elif kind == 'not_contact': data['departments'] = ['not-a-contact']
    else: data['synthetic'] = 'true'
    path.write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(Exception) as error: mail.directory()
    assert error.value.status_code == 503


def test_internal_callers_also_need_explicit_final_approval(monkeypatch):
    monkeypatch.setattr(transport, 'deliver', lambda *args: pytest.fail('unapproved internal caller sent'))
    with pytest.raises(Exception) as error:
        mail.send({'id':'not-used','username':'not-used'}, 'a'*32, 1, '0'*64, '0'*64)
    assert error.value.status_code == 422


def test_gmail_smtp_submits_exactly_the_reviewed_message_after_human_approval(client, configured, monkeypatch):
    path, book = configured
    book['synthetic'] = False
    contact = book['departments'][0]
    contact['email'] = 'hr@example.org'
    for key in ('teams_user_id', 'chat_id'):
        contact.pop(key)
    path.write_text(json.dumps(book), encoding='utf-8')
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_MODE', 'smtp')
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_AUTHORIZED_ACCOUNTS', 'hr.a')
    settings = transport.onboarding.Settings(welcome_provider='gmail', gmail_sender='requester@gmail.com',
                                            gmail_app_password='abcde12345vwxyz0')
    monkeypatch.setattr(transport.onboarding, 'load_settings', lambda: settings)
    calls = []

    class MailServer:
        def __init__(self, host, port, *, timeout, context):
            assert host == 'smtp.gmail.com' and port == 465 and context is not None

        def login(self, username, password):
            assert username == 'requester@gmail.com' and password == 'abcde12345vwxyz0'

        def send_message(self, email, *, from_addr, to_addrs):
            calls.append((email, from_addr, to_addrs))
            return {}

        def close(self):
            pass

    monkeypatch.setattr(transport.smtp.smtplib, 'SMTP_SSL', MailServer)
    owner = client('hr.a')
    directory_status = owner.get(API+'/catalog').raise_for_status().json()['delivery']
    assert directory_status['channel'] == 'gmail_email' and directory_status['ready']
    draft = create(owner)
    final = review(owner, draft)
    assert final['snapshot']['channel'] == 'gmail_email'
    assert final['snapshot']['recipient'] == 'hr@example.org' and calls == []
    unapproved = approval(final)
    unapproved['approved'] = False
    assert send(owner, final, unapproved).status_code == 422 and calls == []
    sent = send(owner, final).raise_for_status().json()
    assert sent['status'] == 'sent' and len(calls) == 1
    letter, from_addr, to_addrs = calls[0]
    assert from_addr == 'requester@gmail.com' and to_addrs == ['hr@example.org']
    assert letter['Subject'] == final['snapshot']['subject']
    assert letter.get_content().strip() == final['snapshot']['body']
    assert letter['Message-ID'] == sent['provider_message_id']
    assert send(owner, final).json()['status'] == 'sent' and len(calls) == 1


@pytest.mark.parametrize('previous_channel', [None, 'naver_email'])
def test_legacy_approval_reopens_as_a_gmail_draft(client, monkeypatch, previous_channel):
    monkeypatch.setattr(transport, 'deliver', lambda *args: pytest.fail('legacy approval reached Gmail'))
    owner = client('hr.a')
    final = review(owner, create(owner))
    previous = {key: value for key, value in final['snapshot'].items() if key != 'channel'}
    if previous_channel:
        previous['channel'] = previous_channel
    digest = mail.digest(previous)
    with mail.connection(write=True) as conn:
        conn.execute('UPDATE hr_inquiry_outreach SET snapshot=?,content_digest=? WHERE id=?',
                     (mail.encode(previous), digest, final['id']))
    draft = owner.get(API+f'/drafts/{final["id"]}').raise_for_status().json()
    assert draft['status'] == 'draft' and draft['snapshot'] is None
    assert send(owner, final, {**approval(final), 'content_digest': digest}).status_code == 409
    assert review(owner, draft)['snapshot']['channel'] == 'gmail_email'


def test_selected_gmail_address_is_visible_but_password_is_required(monkeypatch):
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_MODE', 'smtp')
    monkeypatch.setenv('KLINK_GMAIL_OUTREACH_AUTHORIZED_ACCOUNTS', 'hr.a')
    settings = transport.onboarding.Settings(welcome_provider='gmail', gmail_sender='chosen@gmail.com')
    monkeypatch.setattr(transport.onboarding, 'load_settings', lambda: settings)
    status = transport.availability({'username':'hr.a'})
    assert status['sender'] == 'chosen@gmail.com' and not status['ready']
    assert any('앱 비밀번호' in issue for issue in status['issues'])
