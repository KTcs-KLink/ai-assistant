"""D01-01 flow checks with private temporary accounts and fictional documents."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from io import BytesIO
import json
import shutil
from socketserver import StreamRequestHandler, ThreadingTCPServer
from threading import Event, Thread
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from server import benefits_api, hr_identity, hr_employee_work, hr_runtime, hr_tools, hr_recruitment, hr_recruitment_api
from server import hr_recruitment_document_review as review
from server import hr_recruitment_document_review_api as api
from server import hr_recruitment_supplement_email as mail
from server.hr_recruitment_review_model import Proposal, validate

TODAY = date(2026, 11, 24)
BASE = review.BASE
NOTICE = '/api/benefits/hr/work/recruitment'


@pytest.fixture(scope='module')
def seed(tmp_path_factory):
    path = tmp_path_factory.mktemp('recruitment-seed')
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv('KLINK_HR_DATA_MODE', 'LOCAL_EMPLOYEE_DEMO')
        patch.setattr(hr_identity, 'DIRECTORY', path)
        hr_identity.provision()
    return path


@pytest.fixture
def system(seed, tmp_path, monkeypatch):
    directory = tmp_path / 'personal'
    monkeypatch.setenv('KLINK_HR_DATA_MODE', 'LOCAL_EMPLOYEE_DEMO')
    shutil.copytree(seed, directory)
    monkeypatch.setattr(hr_identity, 'DIRECTORY', directory)
    monkeypatch.setattr(hr_employee_work, 'today', lambda: TODAY)
    monkeypatch.setenv('KLINK_RECRUITMENT_IMAGES', '0')
    hr_runtime.WINDOWS.clear()
    app = FastAPI()
    for router in (benefits_api.router, hr_recruitment_api.router, api.router, hr_tools.router):
        app.include_router(router)
    credentials = json.loads((directory / 'demo-access.json').read_text(encoding='utf-8'))
    clients = {}
    for username in ('hr.a', 'hr.b'):
        browser = TestClient(app)
        row = next(row for row in credentials if row['username'] == username)
        browser.post('/api/benefits/session/personal-login', json={key: row[key] for key in ('username', 'password')}).raise_for_status()
        clients[username] = browser
    with hr_identity.connect() as conn:
        account = dict(conn.execute('SELECT * FROM accounts WHERE username=?', ('hr.a',)).fetchone())
    return clients['hr.a'], clients['hr.b'], TestClient(app), account


def make_notice(system, documents='이력서, 경력증명서', approved=True, *, requirements='경력 2년 이상', career=None):
    browser = system[0]
    conditions = '지원 자격: ' + requirements
    if career:
        conditions += '\n경력 요건: ' + career
    notice = browser.post(NOTICE, json={'prompt': '채용공고 작성해줘\n직무: 상담 운영 담당자\n부서: 채용팀\n고용 형태: 정규직\n주요 업무: 상담 업무\n'
        + conditions + '\n접수 기간: 2026-12-01 ~ 2026-12-15\n지원 방법: 온라인 접수\n제출 서류: ' + documents}).raise_for_status().json()
    if approved:
        hr_recruitment.decide_review(TODAY, notice['id'], notice['revision'], 'approved', 'TEST-REVIEWER')
    return notice


def application(system, documents='이력서, 경력증명서', **conditions):
    notice = make_notice(system, documents, **conditions)
    snapshots = system[0].get(BASE + '/catalog').raise_for_status().json()['criteria']
    criteria = next(row for row in snapshots if row['notice_id'] == notice['id']
                    and row['notice_revision'] == notice['revision'])
    payload = dict(notice_id=notice['id'], notice_revision=notice['revision'], criteria_sha256=criteria['criteria_sha256'],
                   candidate_reference='지원자-A01', confirmed=True)
    return system[0].post(BASE + '/applications', json=payload).raise_for_status().json(), payload


def test_catalog_holds_only_the_changed_approved_snapshot(system):
    browser = system[0]
    affected, payload = application(system)
    good = make_notice(system, documents='입사지원서')
    with review.store.connection(write=True) as conn:
        conn.execute('UPDATE hr_recruitment_approval SET digest=? WHERE notice_id=? AND revision=?',
                     ('0'*64, payload['notice_id'], payload['notice_revision']))
    catalog = browser.get(BASE+'/catalog').raise_for_status().json()
    assert {row['notice_id'] for row in catalog['criteria']} == {good['id']}
    assert catalog['held_notice_versions'] == 1
    assert affected['application_id'] not in {row['application_id'] for row in catalog['applications']}
    assert browser.post(BASE+'/applications', json=payload).status_code == 409


def upload(browser, app, text='총 경력: 3년', requirement='D1', filename='candidate.txt'):
    data = text.encode() if isinstance(text, str) else text
    return browser.post(BASE + '/documents', data={'application_id': app['application_id'], 'requirement_id': requirement, 'confirmed': 'true'},
                        files={'file': (filename, data, 'application/octet-stream')})


def assess(browser, app):
    return browser.post(BASE + '/applications/' + app['application_id'] + '/assessments',
                        json={'criteria_sha256': app['criteria']['criteria_sha256']}).raise_for_status().json()


def email_request(result, **changes):
    path = BASE + '/assessments/' + result['assessment_result']['assessment_id'] + '/supplement-email'
    payload = dict(input_fingerprint=result['input_fingerprint'],
                   draft_sha256=result['supplement_email']['draft_sha256'],
                   recipient='candidate@example.test', confirmed=True)
    return path, {**payload, **changes}


def configure_mail(monkeypatch, port=2525):
    for key, value in {
        'HOST': '127.0.0.1', 'PORT': str(port), 'SECURITY': 'plain',
        'FROM': 'notice@example.test', 'REPLY_TO': 'recruiting@example.test',
        'USERNAME': '', 'PASSWORD': '',
    }.items():
        monkeypatch.setenv('KLINK_RECRUITMENT_SMTP_' + key, value)


@pytest.fixture
def smtp_receiver(monkeypatch):
    messages = []

    class Receiver(StreamRequestHandler):
        def handle(self):
            self.wfile.write(b'220 recruitment-test ESMTP\r\n')
            recipients = []
            for line in self.rfile:
                verb = line.split()[0].upper()
                if verb == b'RCPT':
                    recipients.append(line.strip())
                if verb == b'DATA':
                    self.wfile.write(b'354 End with a period\r\n')
                    body = []
                    while chunk := self.rfile.readline():
                        if chunk == b'.\r\n':
                            messages.append((recipients, BytesParser(policy=policy.default).parsebytes(b''.join(body))))
                            break
                        body.append(chunk)
                self.wfile.write(b'250 accepted\r\n')

    with ThreadingTCPServer(('127.0.0.1', 0), Receiver) as relay:
        worker = Thread(target=relay.serve_forever, daemon=True)
        worker.start()
        configure_mail(monkeypatch, relay.server_address[1])
        try:
            yield messages
        finally:
            relay.shutdown()
            worker.join()


def test_confirmed_email_sends_only_missing_documents_and_is_not_duplicated(system, smtp_receiver):
    owner, other, guest, _ = system
    app, _ = application(system, '이력서, 경력증명서, 학위증명서')
    upload(owner, app, requirement='D1').raise_for_status()
    upload(owner, app, text='\n', requirement='D3').raise_for_status()
    result = assess(owner, app)
    assert [check['state'] for check in result['document_checks']] == ['received', 'missing', 'unreadable']
    draft = result['supplement_email']
    assert draft['missing_documents'] == [dict(requirement_id='D2', document_type='경력증명서')]
    assert smtp_receiver == []

    path, payload = email_request(result)
    assert other.post(path, json=payload).status_code == 403
    assert guest.post(path, json=payload).status_code == 401
    assert owner.post(path, json={**payload, 'confirmed': False}).status_code == 422
    for bad in ('a@example.test, b@example.test', 'a@example.test\r\nBcc: b@example.test'):
        assert owner.post(path, json={**payload, 'recipient': bad}).status_code == 422
    assert owner.post(path, json={**payload, 'draft_sha256': '0'*64}).status_code == 409
    assert smtp_receiver == []

    approved = owner.post(path, json=payload).raise_for_status().json()
    assert approved['assessment_result']['human_review_status'] == 'reviewed'
    delivery = approved['supplement_email']['delivery']
    assert delivery['status'] == 'accepted'
    assert len(smtp_receiver) == 1
    recipients, sent = smtp_receiver[0]
    assert recipients == [b'rcpt TO:<candidate@example.test>']
    assert sent['To'] == 'candidate@example.test' and sent['Reply-To'] == 'recruiting@example.test'
    assert sent['Subject'] == draft['subject'] and sent.get_content().strip() == draft['body']
    assert '- 경력증명서' in sent.get_content()
    for excluded in ('이력서', '학위증명서', '총 경력'):
        assert excluded not in sent.get_content()
    assert not list(sent.iter_attachments())

    # An older client can retry, and a new assessment with the same omissions reuses the delivery.
    assert owner.post(path, json=payload).json()['supplement_email']['delivery'] == delivery
    upload(owner, app, text='참고', requirement='OTHER').raise_for_status()
    new = assess(owner, app)
    new_path, new_payload = email_request(new)
    assert owner.post(new_path, json=new_payload).json()['supplement_email']['delivery'] == delivery
    assert len(smtp_receiver) == 1


def test_changed_documents_or_a_complete_application_cannot_send_old_mail(system, smtp_receiver):
    owner = system[0]
    app, _ = application(system, '경력증명서')
    before = assess(owner, app)
    path, payload = email_request(before)
    upload(owner, app, requirement='D1').raise_for_status()
    assert owner.post(path, json=payload).status_code == 409
    assert owner.get(path.removesuffix('/supplement-email')).json()['supplement_email'] is None
    after = assess(owner, app)
    assert after['supplement_email'] is None
    new_path = BASE + '/assessments/' + after['assessment_result']['assessment_id'] + '/supplement-email'
    assert owner.post(new_path, json={**payload, 'input_fingerprint': after['input_fingerprint']}).status_code == 409
    assert smtp_receiver == []


def test_mail_without_relay_remains_a_preview_and_preserves_review_action(system, monkeypatch):
    monkeypatch.delenv('KLINK_RECRUITMENT_SMTP_HOST', raising=False)
    owner = system[0]
    app, _ = application(system)
    result = assess(owner, app)
    assert result['supplement_email']['sender'] is None
    path, payload = email_request(result)
    assert owner.post(path, json=payload).status_code == 503
    review_path = path.removesuffix('supplement-email') + 'review'
    checked = owner.post(review_path, json={'input_fingerprint': result['input_fingerprint'], 'confirmed': True}).json()
    assert checked['assessment_result']['human_review_status'] == 'reviewed'
    assert checked['supplement_email']['delivery'] is None


def test_failed_mail_can_retry_but_unknown_delivery_is_not_sent_again(system, monkeypatch):
    configure_mail(monkeypatch)
    outcomes = iter(['failed', 'unknown'])
    monkeypatch.setattr(mail, 'send', lambda *_: next(outcomes))
    owner = system[0]
    app, _ = application(system)
    path, payload = email_request(assess(owner, app))
    for status in ('failed', 'unknown', 'unknown'):
        result = owner.post(path, json=payload).raise_for_status().json()
        assert result['supplement_email']['delivery']['status'] == status


def test_concurrent_send_claim_only_contacts_relay_once(system, monkeypatch):
    configure_mail(monkeypatch)
    started, finish = Event(), Event()
    calls = []

    def send(*args):
        calls.append(args[2])
        started.set()
        assert finish.wait(10)
        return 'accepted'

    monkeypatch.setattr(mail, 'send', send)
    owner, _, _, identity = system
    app, _ = application(system)
    result = assess(owner, app)
    path, payload = email_request(result)
    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(review.send_supplement_email, identity, result['assessment_result']['assessment_id'],
                                result['input_fingerprint'], payload['draft_sha256'], payload['recipient'], True)
        try:
            assert started.wait(10)
            during_send = owner.post(path, json=payload).raise_for_status().json()
            assert during_send['supplement_email']['delivery']['status'] == 'sending'
        finally:
            finish.set()
        assert first.result(timeout=10)['supplement_email']['delivery']['status'] == 'accepted'
    assert len(calls) == 1


def test_real_login_scope_and_no_unapproved_or_forged_criteria(system):
    owner, other, guest, _ = system
    assert guest.get(BASE + '/catalog').status_code == 401
    assert other.get(BASE + '/catalog').status_code == 403
    notice = make_notice(system, approved=False)
    payload = dict(notice_id=notice['id'], notice_revision=notice['revision'], criteria_sha256='0'*64,
                   candidate_reference='지원자-A01', confirmed=True)
    assert owner.post(BASE + '/applications', json=payload).status_code == 409
    app, payload = application(system)
    assert owner.post(BASE + '/applications', json={**payload, 'owner': 'other'}).status_code == 422
    assert owner.post(BASE + '/applications', json={**payload, 'confirmed': False}).status_code == 422
    assert owner.post(BASE + '/applications', json={**payload, 'criteria_sha256': '0'*64}).status_code == 409
    assert owner.post(BASE + '/applications', json=payload).json()['application_id'] == app['application_id']
    assert other.get(BASE + '/applications/' + app['application_id']).status_code == 403
    assert owner.get(BASE + '/applications/' + 'f'*32).status_code == 404


def test_missing_required_documents_must_be_explicit_in_approved_notice(system):
    for raw in ('', '이력서 또는 지원서', '경력증명서 (해당자)'):
        notice = make_notice(system, raw)
        snapshot = next(row for row in system[0].get(BASE + '/catalog').json()['criteria'] if row['notice_id'] == notice['id'])
        assert snapshot['documents_confirmed'] is False
        result = system[0].post(BASE + '/applications', json=dict(notice_id=notice['id'], notice_revision=notice['revision'],
                               criteria_sha256=snapshot['criteria_sha256'], candidate_reference='지원자-누락', confirmed=True))
        assert result.status_code == 409


def test_submission_missing_quote_hash_and_manual_review_are_separate(system):
    owner, _, _, _ = system
    app, _ = application(system)
    result = assess(owner, app)
    assert [row['state'] for row in result['document_checks']] == ['missing', 'missing']
    assert result['assessment_result']['items'][0]['state'] == 'needs_review'
    response = upload(owner, app, '총 경력: 3년\n이름: 테스트 성명\n연락처: 010-0000-0000')
    app = response.raise_for_status().json()
    document = app['documents'][0]
    assert '테스트 성명' not in json.dumps(document, ensure_ascii=False)
    assert document['original_url'].startswith(BASE)
    assert upload(owner, app, '총 경력: 3년\n이름: 테스트 성명\n연락처: 010-0000-0000').json()['documents'] == app['documents']
    result = assess(owner, app)
    item = result['assessment_result']['items'][0]
    assert item['state'] == 'supported'
    quote = item['evidence'][0]
    assert quote['quote'] == '총 경력: 3년' and quote['page'] is None
    assert quote['quote_sha256'] == sha256(quote['quote'].encode()).hexdigest()
    assert result['document_checks'][1]['state'] == 'missing'
    assert result['assessment_result']['human_review_status'] == 'pending' and result['automatic_decision'] is False
    path = BASE + '/assessments/' + result['assessment_result']['assessment_id'] + '/review'
    assert owner.post(path, json={'confirmed': False, 'input_fingerprint': result['input_fingerprint']}).status_code == 422
    confirmed = owner.post(path, json={'confirmed': True, 'input_fingerprint': result['input_fingerprint']}).raise_for_status().json()
    assert confirmed['assessment_result']['human_review_status'] == 'reviewed'
    assert owner.post(path, json={'confirmed': True, 'input_fingerprint': result['input_fingerprint']}).json()['reviewed_at'] == confirmed['reviewed_at']


def test_document_change_preserves_old_result_and_blocks_old_confirmation(system):
    owner = system[0]
    app, _ = application(system)
    app = upload(owner, app).json()
    old = assess(owner, app)
    changed = upload(owner, app, '총 경력: 1년', requirement='D2').json()
    current = assess(owner, changed)
    assert current['assessment_result']['items'][0]['state'] == 'needs_review'
    assert len(current['assessment_result']['items'][0]['evidence']) == 2
    assert current['input_fingerprint'] != old['input_fingerprint']
    path = BASE + '/assessments/' + old['assessment_result']['assessment_id']
    assert owner.get(path).json()['freshness'] == 'stale'
    assert owner.post(path + '/review', json={'confirmed': True, 'input_fingerprint': old['input_fingerprint']}).status_code == 409
    doc = next(document for document in changed['documents'] if document['requirement_id'] == 'D1')
    removed = owner.post(BASE + '/applications/' + app['application_id'] + '/documents/' + doc['document_id'] + '/remove', json={'confirmed':True}).json()
    assert assess(owner, removed)['assessment_result']['items'][0]['state'] == 'contradicted'


def test_file_types_limits_private_original_and_tampering(system):
    owner, other, guest, account = system
    app, _ = application(system)
    assert upload(owner, app, filename='a.exe').status_code == 422
    assert upload(owner, app, requirement='D99').status_code == 422
    assert upload(owner, app, b'not a pdf', filename='a.pdf').status_code == 422
    assert upload(owner, app, b'x'*(review.MAX_FILE + 1)).status_code == 413
    app = upload(owner, app).json()
    document = app['documents'][0]
    assert owner.get(document['original_url']).content == '총 경력: 3년'.encode()
    assert other.get(document['original_url']).status_code == 403
    assert guest.get(document['original_url']).status_code == 401
    with review.store.connection(write=True) as conn:
        conn.execute('UPDATE hr_recruitment_document SET content=? WHERE id=?', (b'changed', document['document_id']))
    assert owner.get(document['original_url']).status_code == 409
    with pytest.raises(HTTPException) as error:
        review.get_application(account, app['application_id'])
    assert error.value.status_code == 409


def test_partial_pdf_keeps_real_page_and_cannot_claim_whole_file_readable(system):
    from reportlab.pdfgen import canvas
    from operations.pdf_runtime import korean_font
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.setFont(korean_font(), 12)
    pdf.drawString(50, 700, '총 경력: 3년')
    pdf.showPage(); pdf.showPage(); pdf.save()
    app, _ = application(system)
    app = upload(system[0], app, buffer.getvalue(), filename='proof.pdf').raise_for_status().json()
    document = app['documents'][0]
    assert document['extraction_state'] == 'partial' and [p['page'] for p in document['pages']] == [1, 2]
    result = assess(system[0], app)
    assert result['document_checks'][0]['state'] == 'partial'
    item = result['assessment_result']['items'][0]
    assert item['state'] == 'needs_review' and item['evidence'][0]['page'] == 1


def test_unreadable_file_is_received_and_not_missing(system):
    from pypdf import PdfWriter
    writer = PdfWriter(); writer.add_blank_page(width=300, height=300)
    buffer = BytesIO(); writer.write(buffer)
    app, _ = application(system)
    app = upload(system[0], app, buffer.getvalue(), filename='scan.pdf').json()
    result = assess(system[0], app)
    assert result['document_checks'][0]['state'] == 'unreadable'
    assert result['document_checks'][1]['state'] == 'missing'


def test_approved_old_revision_is_not_replaced_by_latest_notice(system):
    app, _ = application(system)
    hr_recruitment.withdraw(system[3], TODAY, app['notice_id'], app['notice_revision'])
    loaded = system[0].get(BASE + '/applications/' + app['application_id']).raise_for_status().json()
    assert loaded['criteria'] == app['criteria'] and loaded['notice_revision'] == 1


def test_concurrent_identical_checks_reuse_one_assessment(system):
    app, _ = application(system)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: review.assess(system[3], app['application_id'], app['criteria']['criteria_sha256']), range(2)))
    assert results[0]['assessment_result']['assessment_id'] == results[1]['assessment_result']['assessment_id']


def test_concurrent_semantic_requests_invoke_model_only_once(system, monkeypatch):
    from server import hr_recruitment_review_model
    calls = []
    def propose(application, fallback):
        calls.append(application['application_id'])
        return fallback, dict(status='citation_checked', llm_calls=1)
    monkeypatch.setattr(hr_recruitment_review_model, 'propose', propose)
    app, _ = application(system)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: review.assess(system[3], app['application_id'], app['criteria']['criteria_sha256'], True), range(2)))
    assert len(calls) == 1
    assert results[0]['assessment_result']['assessment_id'] == results[1]['assessment_result']['assessment_id']


def test_semantic_proposals_reject_fabricated_quotes_ids_and_numbers(system):
    app, _ = application(system)
    app = upload(system[0], app, 'SQL 사용 경험: 3년').json()
    fallback = review.code_items(app)
    item = dict(criterion_id='requirements', state='supported', reason='경력 3년 표기를 확인했습니다.',
                evidence=[dict(document_id=app['documents'][0]['document_id'], page_index=1, quote='SQL 사용 경험: 3년')])
    assert validate(app, Proposal(items=[item]), fallback)[0]['state'] == 'supported'
    for change in ('quote', 'document_id', 'page_index', 'number'):
        value = json.loads(json.dumps(item))
        if change == 'number': value['reason'] = '경력 99년입니다.'
        else: value['evidence'][0][change] = {'quote': '경력 99년', 'document_id': 'f'*32, 'page_index': 99}[change]
        with pytest.raises(ValueError): validate(app, Proposal(items=[value]), fallback)


def test_chat_routes_review_to_approved_notice_selector_and_rules_to_existing_rag(system):
    owner = system[0]
    for question in ('채용 제출서류 검토해줘', '지원자 제출서류와 누락 항목 확인해줘', '지원자의 채용 자격을 검토해줘'):
        route = owner.post('/api/benefits/hr/assistant-route', json={'question':question}).raise_for_status().json()
        assert route['action'] == 'recruitment_review' and route['result']['kind'] == 'recruitment_review'
    assert hr_tools.fast_tool('채용 규정의 제출서류 기준을 알려줘') == 'search_hr_rules'
    assert hr_tools.fast_tool('채용 결격사유 규정을 알려줘') == 'search_hr_rules'


def triage_request(criteria):
    return (f"{BASE}/notices/{criteria['notice_id']}/versions/{criteria['notice_revision']}/triage",
            {'criteria_sha256': criteria['criteria_sha256']})


def test_bulk_review_scores_only_receipt_and_reading_and_exposes_criterion_differences(system):
    owner = system[0]
    missing, payload = application(system)
    upload(owner, missing).raise_for_status()
    upload(owner, missing, text='총 경력: 3년\n추가 본문', requirement='D1').raise_for_status()

    app_tests = (
        ('B 판독', '총 경력: 3년', '\n', 'reading_check', 75, 'needs_review'),
        ('C 요건', '업무 정보만 있음', '발급 확인', 'criteria_check', 100, 'needs_review'),
        ('D 수치', '총 경력: 1년', '발급 확인', 'criteria_check', 100, 'contradicted'),
        ('E 검토', '총 경력: 3년', '발급 확인', 'ready_for_review', 100, 'supported'),
    )
    for candidate, first, second, *_ in app_tests:
        app = owner.post(BASE + '/applications', json={**payload, 'candidate_reference': candidate}).raise_for_status().json()
        upload(owner, app, text=first).raise_for_status()
        upload(owner, app, text=second, requirement='D2').raise_for_status()

    path, params = triage_request(missing['criteria'])
    response = owner.get(path, params=params).raise_for_status()
    assert response.headers['cache-control'] == 'no-store'
    result = response.json()
    assert result['automatic_decision'] is False and result['criteria']['notice_revision'] == missing['notice_revision']
    rows = result['rows']
    assert (rows[0]['queue'], rows[0]['readiness_score']) == ('missing_documents', 50)
    assert rows[0]['document_checks'] == [
        {'requirement_id':'D1', 'state':'received'}, {'requirement_id':'D2', 'state':'missing'},
    ]
    assert [(row['candidate_reference'], row['queue'], row['readiness_score'], row['criterion_checks'][0]['state'])
            for row in rows[1:]] == [(candidate, queue, score, state) for candidate, _, _, queue, score, state in app_tests]
    assert set(row['review_status'] for row in rows) == {'not_started'}
    assert '총 경력:' not in response.text
    with review.store.connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM hr_recruitment_assessment').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM hr_recruitment_supplement_email').fetchone()[0] == 0


def test_bulk_review_uses_only_one_approved_revision_and_rejects_unassigned_access(system):
    owner, other, guest, _ = system
    current, _ = application(system)
    unrelated, _ = application(system, '자격증 사본')
    path, params = triage_request(current['criteria'])
    assert guest.get(path, params=params).status_code == 401
    assert other.get(path, params=params).status_code == 403
    assert owner.get(path, params={'criteria_sha256':'0'*64}).status_code == 409
    assert owner.get(path.replace('/versions/1/', '/versions/2/'), params=params).status_code == 409
    rows = owner.get(path, params=params).raise_for_status().json()['rows']
    assert [row['application_id'] for row in rows] == [current['application_id']]
    assert rows[0]['readiness_score'] == 0
    assert unrelated['application_id'] not in {row['application_id'] for row in rows}


def test_bulk_review_rechecks_updates_and_flags_bad_sources_without_zero_score(system):
    owner = system[0]
    app, payload = application(system)
    upload(owner, app).raise_for_status()
    result = assess(owner, app)
    review_path = BASE + '/assessments/' + result['assessment_result']['assessment_id'] + '/review'
    owner.post(review_path, json={'input_fingerprint':result['input_fingerprint'], 'confirmed':True}).raise_for_status()
    path, params = triage_request(app['criteria'])
    assert owner.get(path, params=params).json()['rows'][0]['review_status'] == 'reviewed'

    clean = upload(owner, app, text='증명서 확인', requirement='D2').raise_for_status().json()
    latest = owner.get(path, params=params).raise_for_status().json()['rows'][0]
    assert (latest['queue'], latest['readiness_score'], latest['review_status']) == ('ready_for_review', 100, 'stale')

    other = owner.post(BASE + '/applications', json={**payload, 'candidate_reference':'서류 확인 후보'}).raise_for_status().json()
    doc_id = next(document['document_id'] for document in clean['documents'] if document['requirement_id'] == 'D1')
    with review.store.connection(write=True) as conn:
        conn.execute("UPDATE hr_recruitment_document SET extraction='invalid' WHERE id=?", (doc_id,))
    bad, healthy = owner.get(path, params=params).raise_for_status().json()['rows']
    assert (bad['queue'], bad['readiness_score'], bad['criterion_checks']) == ('record_check', None, [])
    assert healthy['application_id'] == other['application_id'] and healthy['readiness_score'] == 0


def test_bulk_review_returns_all_scoped_applications_and_marks_no_required_docs(system):
    owner, _, _, identity = system
    app, _ = application(system, '없음')
    with review.store.connection(write=True) as conn:
        conn.executemany('INSERT INTO hr_recruitment_application VALUES (?,?,?,?,?,?,?,?)', [
            (uuid4().hex, identity['id'], identity['tenant_id'], app['notice_id'], app['notice_revision'],
             app['criteria']['criteria_sha256'], f'일괄-{index:03}', review.store.timestamp())
            for index in range(99)
        ])
    path, params = triage_request(app['criteria'])
    rows = owner.get(path, params=params).raise_for_status().json()['rows']
    assert len(rows) == 100
    assert all(row['readiness_score'] is None and not row['document_checks'] for row in rows)
    route = owner.post('/api/benefits/hr/assistant-route', json={'question':'지원자 서류 점수 매겨서 일괄 분류해줘'}).raise_for_status().json()
    assert route['action'] == 'recruitment_review' and route['result']['initial_view'] == 'triage'


def qualification_evidence_request(app, score):
    return (BASE + '/applications/' + app['application_id'] + '/qualification-evidence',
            dict(criteria_sha256=app['criteria']['criteria_sha256'], input_fingerprint=score['input_fingerprint']))


def test_qualification_scores_career_and_certificate_with_candidate_evidence(system):
    owner, other, guest, _ = system
    first, payload = application(system, requirements='상담 운영 경력 2년 이상 및 정보처리기사 자격증 보유')
    candidates = [first]
    for number in range(2, 6):
        candidates.append(owner.post(BASE + '/applications', json={
            **payload, 'candidate_reference': f'지원자-Q{number:02}'
        }).raise_for_status().json())
    career_texts = ('상담 운영 경력: 2년 6개월', '상담 운영 경력: 18개월', '총 경력: 8년', '상담 운영 경력: 2년', '상담 운영 경력: 3년')
    certificate_texts = ('자격증명: 정보처리기사', '자격증: 정보처리기사', '자격증: 정보처리산업기사', None, '\n')
    for app, career_text, certificate_text in zip(candidates, career_texts, certificate_texts):
        upload(owner, app, text=career_text).raise_for_status()
        if certificate_text is not None:
            upload(owner, app, text=certificate_text, requirement='D2').raise_for_status()

    path, params = triage_request(first['criteria'])
    response = owner.get(path, params=params).raise_for_status()
    payload = response.json()
    assert [(rule['kind'], rule['text']) for rule in payload['qualification_rules']] == [
        ('career', '상담 운영 경력 2년 이상'), ('certificate', '정보처리기사 자격증 보유')]
    assert all(quote not in response.text for quote in career_texts)
    row_by_id = {row['application_id']: row for row in payload['rows']}
    rows = [row_by_id[app['application_id']] for app in candidates]
    scores = [row['qualification'] for row in rows]
    assert [(row['readiness_score'], row['queue']) for row in rows] == [
        (100, 'ready_for_review'), (100, 'criteria_check'), (100, 'criteria_check'),
        (50, 'missing_documents'), (75, 'reading_check'),
    ]
    assert [(score['score'], score['maximum_score'], score['group']) for score in scores] == [
        (100, 100, 'matched'), (50, 50, 'differences_found'), (None, None, 'needs_review'),
        (50, 100, 'needs_review'), (None, None, 'needs_review'),
    ]
    assert scores[1]['checks'][0]['state'] == 'contradicted'
    assert all(check['state'] == 'needs_review' for check in scores[2]['checks'])

    path, params = qualification_evidence_request(first, scores[0])
    assert guest.get(path, params=params).status_code == 401
    assert other.get(path, params=params).status_code == 403
    assert owner.get(path, params={**params, 'input_fingerprint': scores[1]['input_fingerprint']}).status_code == 409
    evidence_response = owner.get(path, params=params).raise_for_status()
    assert evidence_response.headers['cache-control'] == 'no-store'
    checks = evidence_response.json()['checks']
    assert [check['evidence'][0]['quote'] for check in checks] == [career_texts[0], certificate_texts[0]]
    assert [check['evidence'][0]['requirement_id'] for check in checks] == ['D1', 'D2']
    for check in checks:
        source = check['evidence'][0]
        assert source['page'] is None and source['location'] and source['masked'] is True
        assert sha256(source['quote'].encode()).hexdigest() == source['quote_sha256']
    upload(owner, first, text='상담 운영 경력: 1년', requirement='OTHER').raise_for_status()
    assert owner.get(path, params=params).status_code == 409


def test_qualification_preserves_alternatives_conflicting_claims_and_uncertain_certificates(system):
    owner = system[0]
    app, _ = application(system, requirements='자격증: SQLD; 정보처리기사 또는 전기기사 자격증 보유',
                         career='2년 이상')
    upload(owner, app, text='총 경력: 3년\n보유 자격증: sqld').raise_for_status()
    upload(owner, app, text='총 경력: 2년\n미보유 자격증: SQLD', requirement='D2').raise_for_status()
    path, params = triage_request(app['criteria'])
    result = owner.get(path, params=params).raise_for_status().json()
    # The text contains an alternative whose scope is uncertain. Keep the source together.
    assert [(rule['kind'], rule['criterion_id']) for rule in result['qualification_rules']] == [
        ('manual', 'requirements'), ('career', 'career')]
    score = result['rows'][0]['qualification']
    assert (score['score'], score['group']) == (None, 'needs_review')
    path, params = qualification_evidence_request(app, score)
    checks = owner.get(path, params=params).raise_for_status().json()['checks']
    assert checks[0]['evidence'] == [] and len(checks[1]['evidence']) == 2

    negative, create = application(system, '이력서', requirements='자격증: SQLD')
    upload(owner, negative, text='미보유 자격증: SQLD').raise_for_status()
    unclear = owner.post(BASE + '/applications', json={**create, 'candidate_reference': '지원자-만료'}).raise_for_status().json()
    upload(owner, unclear, text='자격증: sqld\n자격증 상태: 만료').raise_for_status()
    conflicting = owner.post(BASE + '/applications', json={**create, 'candidate_reference': '지원자-불일치'}).raise_for_status().json()
    upload(owner, conflicting, text='보유 자격증: SQLD\n미보유 자격증: SQLD').raise_for_status()
    path, params = triage_request(negative['criteria'])
    scores = {row['application_id']: row['qualification']
              for row in owner.get(path, params=params).raise_for_status().json()['rows']}
    assert (scores[negative['application_id']]['score'], scores[negative['application_id']]['group']) == (0, 'differences_found')
    for candidate in (unclear, conflicting):
        score = scores[candidate['application_id']]
        assert (score['score'], score['group']) == (None, 'needs_review')
        path, params = qualification_evidence_request(candidate, score)
        checks = owner.get(path, params=params).raise_for_status().json()['checks']
        assert len(checks[0]['evidence']) == 2


def test_qualification_weights_recalculate_scores_and_bind_evidence_to_the_saved_plan(system):
    owner, other, guest, _ = system
    app, create = application(system, requirements='상담 운영 경력 2년 이상 및 정보처리기사 자격증 보유')
    upload(owner, app, text='상담 운영 경력: 18개월').raise_for_status()
    upload(owner, app, text='자격증명: 정보처리기사', requirement='D2').raise_for_status()
    pending = owner.post(BASE + '/applications', json={**create, 'candidate_reference': '지원자-A02'}).raise_for_status().json()
    upload(owner, pending, text='상담 운영 경력: 3년').raise_for_status()

    path, params = triage_request(app['criteria'])
    save_path = path.removesuffix('/triage') + '/qualification-weights'
    original = owner.get(path, params=params).raise_for_status().json()
    default = original['qualification_weights']
    assert default['revision'] == 0 and default['points'] is None
    old_rows = {row['application_id']: row for row in original['rows']}
    old_score = old_rows[app['application_id']]['qualification']
    assert old_score['score'] == 50 and [item['weight'] for item in old_score['checks']] == [1, 1]
    body = dict(**params, expected_revision=0, rule_set_sha256=default['rule_set_sha256'], confirmed=True,
                points=[dict(rule_id='Q2', points=30), dict(rule_id='Q1', points=70)])
    assert guest.post(save_path, json=body).status_code == 401
    assert other.post(save_path, json=body).status_code == 403
    assert owner.post(save_path, json={**body, 'confirmed': False}).status_code == 422
    assert owner.post(save_path, json={**body, 'criteria_sha256': '0' * 64}).status_code == 409
    assert owner.post(save_path, json={**body, 'rule_set_sha256': '0' * 64}).status_code == 409
    for invalid in ([dict(rule_id='Q2', points=30), dict(rule_id='Q1', points=69)],
                    [dict(rule_id='Q2', points=30), dict(rule_id='Q2', points=70)],
                    [dict(rule_id='Q2', points=30), dict(rule_id='Q3', points=70)]):
        assert owner.post(save_path, json={**body, 'points': invalid}).status_code == 422
    assert owner.get(path, params=params).json()['qualification_weights'] == default

    saved = owner.post(save_path, json=body).raise_for_status()
    assert saved.headers['cache-control'] == 'no-store'
    assert saved.json() == {**default, 'revision': 1, 'points': list(reversed(body['points']))}
    assert owner.post(save_path, json=body).status_code == 409
    assert owner.post(save_path, json={**body, 'expected_revision': 1}).json() == saved.json()
    current = owner.get(path, params=params).raise_for_status().json()
    new_rows = {row['application_id']: row for row in current['rows']}
    score = new_rows[app['application_id']]['qualification']
    pending_score = new_rows[pending['application_id']]['qualification']
    assert current['qualification_weights'] == saved.json()
    assert new_rows[app['application_id']]['readiness_score'] == 100
    assert (score['score'], score['maximum_score'], score['weight_total'], score['group']) == (30, 30, 100, 'differences_found')
    assert (pending_score['score'], pending_score['maximum_score'], pending_score['group']) == (70, 100, 'needs_review')

    evidence_path, old_query = qualification_evidence_request(app, old_score)
    _, new_query = qualification_evidence_request(app, score)
    assert owner.get(evidence_path, params=old_query).status_code == 409
    checked = owner.get(evidence_path, params=new_query).raise_for_status().json()
    assert checked['weight_total'] == 100
    assert [(item['weight'], item['state'], item['evidence'][0]['quote']) for item in checked['checks']] == [
        (70, 'contradicted', '상담 운영 경력: 18개월'), (30, 'supported', '자격증명: 정보처리기사')]

    only_certificate = [dict(rule_id='Q1', points=0), dict(rule_id='Q2', points=100)]
    owner.post(save_path, json={**body, 'expected_revision': 1, 'points': only_certificate}).raise_for_status()
    result = owner.get(path, params=params).raise_for_status().json()
    scores = {row['application_id']: row['qualification'] for row in result['rows']}
    assert scores[app['application_id']]['score'] == 100
    assert scores[app['application_id']]['group'] == 'differences_found'
    assert scores[pending['application_id']]['score'] is None


def test_qualification_weights_are_scoped_to_each_approved_notice(system):
    owner = system[0]
    app, _ = application(system, requirements='경력 2년 이상 및 정보처리기사 자격증 보유')
    old_path, old_params = triage_request(app['criteria'])
    old_plan = owner.get(old_path, params=old_params).raise_for_status().json()['qualification_weights']
    saved_points = [dict(rule_id='Q1', points=75), dict(rule_id='Q2', points=25)]
    old_save = old_path.removesuffix('/triage') + '/qualification-weights'
    owner.post(old_save, json=dict(**old_params, rule_set_sha256=old_plan['rule_set_sha256'],
                                   expected_revision=0, points=saved_points, confirmed=True)).raise_for_status()
    assert owner.post(old_save.replace('/versions/1/', '/versions/2/'), json=dict(
        **old_params, rule_set_sha256=old_plan['rule_set_sha256'],
        expected_revision=0, points=saved_points, confirmed=True,
    )).status_code == 409
    next_notice = make_notice(system, '이력서, 자격증 사본', requirements='경력 2년 이상 및 정보처리기사 자격증 보유')
    criteria = owner.get(BASE + '/catalog').raise_for_status().json()['criteria']
    newest = next(row for row in criteria if row['notice_id'] == next_notice['id'])
    new_path, new_params = triage_request(newest)
    new_result = owner.get(new_path, params=new_params).raise_for_status().json()
    assert new_result['rows'] == [] and new_result['qualification_weights']['points'] is None
    new_plan = new_result['qualification_weights']
    new_points = [dict(rule_id='Q1', points=20), dict(rule_id='Q2', points=80)]
    new_save = new_path.removesuffix('/triage') + '/qualification-weights'
    owner.post(new_save, json=dict(**new_params, rule_set_sha256=new_plan['rule_set_sha256'],
                                   expected_revision=0, points=new_points, confirmed=True)).raise_for_status()
    assert owner.get(old_path, params=old_params).json()['qualification_weights']['points'] == saved_points
    assert owner.get(new_path, params=new_params).json()['qualification_weights']['points'] == new_points


def batch_mail_request(app, applications):
    path = f"{BASE}/notices/{app['notice_id']}/versions/{app['notice_revision']}/supplement-email-batch"
    return path, dict(criteria_sha256=app['criteria']['criteria_sha256'],
                      application_ids=[row['application_id'] for row in applications])


def mail_entry(row, recipient):
    return dict(application_id=row['application_id'], input_fingerprint=row['input_fingerprint'],
                draft_sha256=row['draft']['draft_sha256'], recipient=recipient)


def test_batch_sends_only_each_confirmed_recipient_and_omission_once(system, smtp_receiver):
    owner, other, guest, _ = system
    first, payload = application(system)
    second = owner.post(BASE + '/applications', json={**payload, 'candidate_reference': '지원자-A02'}).raise_for_status().json()
    upload(owner, first).raise_for_status()
    upload(owner, second, text='\n', requirement='D2').raise_for_status()

    path, params = batch_mail_request(first, [first, second])
    assert guest.post(path + '/preview', json=params).status_code == 401
    assert other.post(path + '/preview', json=params).status_code == 403
    unrelated, _ = application(system, '자격증 사본')
    bad_scope = {**params, 'application_ids': [first['application_id'], unrelated['application_id']]}
    assert owner.post(path + '/preview', json=bad_scope).status_code == 404
    response = owner.post(path + '/preview', json=params).raise_for_status()
    assert response.headers['cache-control'] == 'no-store'
    rows = response.json()['rows']
    assert [row['status'] for row in rows] == ['ready', 'ready']
    assert [row['recipient_hint'] for row in rows] == [None, None]
    assert [row['draft']['missing_documents'] for row in rows] == [
        [dict(requirement_id='D2', document_type='경력증명서')],
        [dict(requirement_id='D1', document_type='이력서')],
    ]
    entries = [mail_entry(rows[0], 'first@example.test'), mail_entry(rows[1], 'second@example.test')]
    send = dict(criteria_sha256=params['criteria_sha256'], entries=entries, confirmed=True)
    assert guest.post(path + '/send', json=send).status_code == 401
    assert other.post(path + '/send', json=send).status_code == 403
    assert owner.post(path + '/send', json={**send, 'confirmed': False}).status_code == 422
    invalid = {**entries[1], 'recipient': 'second@example.test,other@example.test'}
    assert owner.post(path + '/send', json={**send, 'entries': [entries[0], invalid]}).status_code == 422
    unrelated_entry = {**entries[1], 'application_id': unrelated['application_id']}
    assert owner.post(path + '/send', json={**send, 'entries': [entries[0], unrelated_entry]}).status_code == 404
    duplicate = {**entries[1], 'application_id': entries[0]['application_id']}
    assert owner.post(path + '/send', json={**send, 'entries': [entries[0], duplicate]}).status_code == 422
    assert smtp_receiver == []
    with review.store.connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM hr_recruitment_supplement_email').fetchone()[0] == 0

    response = owner.post(path + '/send', json=send).raise_for_status()
    assert response.headers['cache-control'] == 'no-store'
    outcomes = response.json()['rows']
    assert [(row['application_id'], row['recipient'], row['status']) for row in outcomes] == [
        (entry['application_id'], entry['recipient'], 'accepted') for entry in entries
    ]
    assert len(smtp_receiver) == 2
    sent_messages = {str(sent['To']): (envelope, sent) for envelope, sent in smtp_receiver}
    for row, entry in zip(rows, entries):
        address = entry['recipient']
        envelope, sent = sent_messages[address]
        assert envelope == [f'rcpt TO:<{address}>'.encode()]
        assert sent['Subject'] == row['draft']['subject']
        assert sent['Reply-To'] == 'recruiting@example.test'
        assert sent.get_content().strip() == row['draft']['body']
        assert not list(sent.iter_attachments())
    with review.store.connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM hr_recruitment_assessment').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM hr_recruitment_supplement_email WHERE assessment_id IS NULL').fetchone()[0] == 2

    assert [row['status'] for row in owner.post(path + '/send', json=send).json()['rows']] == ['already_sent'] * 2
    after = owner.post(path + '/preview', json=params).json()['rows']
    assert [(row['status'], row['recipient_hint']) for row in after] == [
        ('already_sent', entry['recipient']) for entry in entries
    ]
    single_path, single_send = email_request(assess(owner, first))
    assert owner.post(single_path, json=single_send).raise_for_status().json()['supplement_email']['delivery']['recipient'] == entries[0]['recipient']
    assert len(smtp_receiver) == 2


def test_batch_rechecks_latest_submissions_and_does_not_swap_candidate_previews(system, smtp_receiver):
    owner = system[0]
    first, payload = application(system)
    upload(owner, first).raise_for_status()
    candidates = [first]
    for number in range(2, 6):
        candidates.append(owner.post(BASE + '/applications', json={
            **payload, 'candidate_reference': f'지원자-A0{number}'
        }).raise_for_status().json())
    path, params = batch_mail_request(first, candidates)
    previews = owner.post(path + '/preview', json=params).raise_for_status().json()['rows']
    assert previews[2]['draft']['draft_sha256'] == previews[3]['draft']['draft_sha256']
    assert previews[2]['input_fingerprint'] != previews[3]['input_fingerprint']

    upload(owner, first, requirement='D2').raise_for_status()
    upload(owner, candidates[1], requirement='D1').raise_for_status()
    upload(owner, candidates[4], text='\n', requirement='D2').raise_for_status()
    with review.store.connection(write=True) as conn:
        conn.execute("UPDATE hr_recruitment_document SET extraction='invalid' WHERE application_id=?",
                     (candidates[4]['application_id'],))
    entries = [mail_entry(row, f'candidate-{index}@example.test') for index, row in enumerate(previews)]
    entries[2]['input_fingerprint'] = previews[3]['input_fingerprint']
    results = owner.post(path + '/send', json=dict(criteria_sha256=params['criteria_sha256'], entries=entries,
                         confirmed=True)).raise_for_status().json()['rows']
    assert [row['status'] for row in results] == ['no_missing', 'changed', 'changed', 'accepted', 'record_check']
    assert [envelope for envelope, _ in smtp_receiver] == [[b'rcpt TO:<candidate-3@example.test>']]
    current = owner.post(path + '/preview', json=params).raise_for_status().json()['rows']
    assert [row['status'] for row in current] == ['no_missing', 'ready', 'ready', 'already_sent', 'record_check']
    assert current[1]['draft']['missing_documents'] == [dict(requirement_id='D2', document_type='경력증명서')]


def test_batch_migrates_existing_single_mail_history_and_reuses_its_recipient(system, smtp_receiver):
    owner = system[0]
    app, _ = application(system)
    single_path, single_send = email_request(assess(owner, app))
    owner.post(single_path, json=single_send).raise_for_status()
    with review.store.connection(write=True) as conn:
        stored = dict(conn.execute('SELECT * FROM hr_recruitment_supplement_email').fetchone())
        conn.execute('ALTER TABLE hr_recruitment_supplement_email RENAME TO batch_test_current')
        conn.execute(mail.SCHEMA.replace('assessment_id TEXT REFERENCES', 'assessment_id TEXT NOT NULL REFERENCES'))
        conn.execute('INSERT INTO hr_recruitment_supplement_email SELECT * FROM batch_test_current')
        conn.execute('DROP TABLE batch_test_current')

    path, params = batch_mail_request(app, [app])
    before = owner.post(path + '/preview', json=params).raise_for_status().json()['rows'][0]
    assert before['status'] == 'already_sent' and before['recipient_hint'] == single_send['recipient']
    with review.store.connection() as conn:
        assert dict(conn.execute('SELECT * FROM hr_recruitment_supplement_email').fetchone()) == stored
    upload(owner, app, requirement='D1').raise_for_status()
    after = owner.post(path + '/preview', json=params).raise_for_status().json()['rows'][0]
    assert after['status'] == 'ready' and after['recipient_hint'] == single_send['recipient']
    assert after['draft']['missing_documents'] == [dict(requirement_id='D2', document_type='경력증명서')]
    assert len(smtp_receiver) == 1
