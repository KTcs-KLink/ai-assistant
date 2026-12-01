"""Verify public and email intake through the existing private review workflow."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from email import policy
from email.message import EmailMessage

from fastapi import HTTPException
import pytest

from server import hr_employee_work, hr_recruitment, hr_work_store
from server import hr_recruitment_document_review as review
from server import hr_recruitment_inbound as inbound
from server import hr_recruitment_intake as intake
from server.tests.test_recruitment_document_review import (
    BASE, make_notice, qualification_evidence_request, seed, system, triage_request,
)


CAREERS = '/api/benefits/hr/careers'
NOW = date(2026, 12, 2)
CAREER = '상담 운영 경력: 2년 6개월'
CERTIFICATE = '자격증명: 정보처리기사'


@pytest.fixture
def notice(system, monkeypatch):
    for key, value in {
        'HOST': 'imap.example.test', 'PORT': '993', 'USERNAME': 'recruit@example.test',
        'PASSWORD': 'synthetic-password', 'OWNER': 'hr.a', 'ADDRESS': 'recruit@example.test',
        'FOLDER': 'Applications',
    }.items():
        monkeypatch.setenv('KLINK_RECRUITMENT_IMAP_' + key, value)
    value = make_notice(system, documents='경력기술서, 자격증 사본',
                        requirements='상담 운영 경력 2년 이상 및 정보처리기사 자격증 보유')
    monkeypatch.setattr(hr_employee_work, 'today', lambda: NOW)
    return value


def application_form(guest, notice):
    return guest.get(f"{CAREERS}/{notice['id']}/application").raise_for_status().json()


def submit(guest, form, files, **overrides):
    payload = dict(notice_id=form['notice_id'], notice_revision=str(form['notice_revision']),
                   criteria_sha256=form['criteria_sha256'], contact_email='web@example.test', confirmed='true')
    parts = [(key, (None, value)) for key, value in (payload | overrides).items()]
    for requirement, filename, text in files:
        parts.extend([('requirement_ids', (None, requirement)), ('files', (filename, text.encode(), 'text/plain'))])
    return guest.post(CAREERS + '/applications', files=parts)


def mail_message(subject, sender, files, *, reply=False):
    message = EmailMessage(policy=policy.SMTP)
    message['Subject'] = subject
    message['From'] = sender
    message['To'] = 'recruit@example.test'
    if reply:
        message['In-Reply-To'] = '<original@example.test>'
    message.set_content('지원 서류를 첨부했습니다.')
    for filename, text in files:
        message.add_attachment(text.encode(), maintype='application', subtype='octet-stream', filename=filename)
    return message.as_bytes()


class Inbox:
    def __init__(self, messages, *, validity=42, internal_date='02-Dec-2026 14:00:00 +0900'):
        self.messages = messages
        self.validity = validity
        self.internal_date = internal_date
        self.bodies_read = []

    def select(self, folder, readonly):
        assert folder == '"Applications"' and readonly
        return 'OK', [str(len(self.messages)).encode()]

    def response(self, name):
        assert name == 'UIDVALIDITY'
        return name, [str(self.validity).encode()]

    def uid(self, command, *args):
        if command == 'SEARCH':
            assert args[:2] == (None, 'UID')
            start = int(args[2].split(':')[0])
            # IMAP's a:* range may include the last UID even when a is larger.
            matching = [uid for uid in sorted(self.messages) if uid >= start]
            matching = matching or (sorted(self.messages)[-1:] if self.messages else [])
            return 'OK', [' '.join(map(str, matching)).encode()]
        assert command == 'FETCH'
        uid, fields = int(args[0]), args[1]
        raw = self.messages[uid]
        declared_size = len(raw) if isinstance(raw, bytes) else raw
        if fields == '(UID RFC822.SIZE INTERNALDATE)':
            return 'OK', [f'1 (UID {uid} RFC822.SIZE {declared_size} INTERNALDATE "{self.internal_date}")'.encode()]
        assert fields == f'(UID BODY.PEEK[]<0.{declared_size}>)' and isinstance(raw, bytes)
        self.bodies_read.append(uid)
        return 'OK', [(f'1 (UID {uid} BODY[]<0> {{{declared_size}}}'.encode(), raw), b')']


def triage(owner, criteria):
    path, query = triage_request(criteria)
    return owner.get(path, params=query).raise_for_status().json()


def test_website_receipt_flows_into_existing_weighted_chat(system, notice):
    owner, other, guest, _ = system
    form = application_form(guest, notice)
    assert form['email']['address'] == 'recruit@example.test'
    assert [item['document_type'] for item in form['required_documents']] == ['경력기술서', '자격증 사본']
    files = [('D1', '개인-경력기술서.txt', CAREER), ('D2', '자격증 사본.txt', CERTIFICATE)]
    result = submit(guest, form, files)
    assert result.status_code == 201 and result.headers['cache-control'] == 'no-store'
    receipt = result.json()
    assert set(receipt) == {'receipt_number', 'received_at', 'file_count', 'duplicate'}
    assert receipt['file_count'] == 2 and not receipt['duplicate']
    again = submit(guest, form, list(reversed(files)))
    assert again.status_code == 200 and again.json() == (receipt | {'duplicate': True})

    route = owner.post('/api/benefits/hr/assistant-route',
                       json={'question': '지원자 경력 자격증 점수 매겨서 일괄 분류해줘'}).raise_for_status().json()
    assert route['action'] == 'recruitment_review' and route['result']['initial_view'] == 'triage'
    catalog = owner.get(BASE + '/catalog').raise_for_status().json()
    assert len(catalog['applications']) == 1
    criteria = next(item for item in catalog['criteria'] if item['notice_id'] == notice['id'])
    scored = triage(owner, criteria)
    path = f"{BASE}/notices/{notice['id']}/versions/{notice['revision']}/qualification-weights"
    weights = scored['qualification_weights']
    owner.post(path, json=dict(criteria_sha256=criteria['criteria_sha256'], rule_set_sha256=weights['rule_set_sha256'],
                               expected_revision=0, points=[{'rule_id': 'Q1', 'points': 75}, {'rule_id': 'Q2', 'points': 25}],
                               confirmed=True)).raise_for_status()
    row, = triage(owner, criteria)['rows']
    assert row['candidate_reference'] == receipt['receipt_number'] and row['receipt']['channel'] == 'website'
    assert (row['queue'], row['readiness_score'], row['qualification']['score']) == ('ready_for_review', 100, 100)
    application_path = BASE + '/applications/' + row['application_id']
    application = owner.get(application_path).raise_for_status().json()
    assert 'web@example.test' not in str(application)
    assert all('개인' not in document['filename'] for document in application['documents'])
    assert guest.get(application_path).status_code == 401
    assert other.get(application_path).status_code == 403
    evidence_url, params = qualification_evidence_request(application, row['qualification'])
    checks = owner.get(evidence_url, params=params).raise_for_status().json()['checks']
    assert [(check['weight'], check['evidence'][0]['quote']) for check in checks] == [(75, CAREER), (25, CERTIFICATE)]
    assert owner.post(application_path + '/assessments', json={
        'criteria_sha256': criteria['criteria_sha256'], 'use_model': True,
    }).status_code == 422


def test_inbox_collects_with_receipt_dates_deduplication_and_staff_confirmation(system, notice, monkeypatch):
    owner, other, guest, _ = system
    form = application_form(guest, notice)
    subject = form['email']['subject']
    only_career = [('이름_경력기술서.txt', CAREER)]
    full_application = only_career + [('자격증 사본.txt', CERTIFICATE)]
    web_receipt = submit(guest, form, [('D1', '경력기술서.txt', CAREER)]).raise_for_status().json()
    messages = {
        10: mail_message(subject, 'web@EXAMPLE.TEST', only_career),
        11: mail_message(subject, 'complete@example.test', full_application),
        12: mail_message(subject, 'unclear@example.test', only_career + [('scan1.txt', CERTIFICATE)]),
        13: mail_message('공고 코드 없음', 'unrouted@example.test', full_application),
        14: mail_message(subject, 'broken@example.test', only_career + [('서류.hwp', '가상 파일')]),
        15: inbound.MAX_MESSAGE_BYTES + 1,
        16: mail_message(subject, 'reply@example.test', full_application, reply=True),
        17: mail_message(subject, 'empty@example.test', []),
    }
    monkeypatch.setattr(hr_employee_work, 'today', lambda: date(2026, 12, 16))
    client = Inbox(messages)
    assert inbound.collect(client, intake.inbox_settings()) == {'received': 2, 'duplicate': 1, 'held': 5}
    assert client.bodies_read == [10, 11, 12, 13, 14, 16, 17]
    assert inbound.collect(client, intake.inbox_settings()) == {'received': 0, 'duplicate': 0, 'held': 0}
    assert client.bodies_read.count(11) == 1
    catalog = owner.get(BASE + '/catalog').raise_for_status().json()
    assert len(catalog['applications']) == 3
    assert {row['uid']: row['hold_reason'] for row in catalog['email_holds']} == {
        13: 'notice_code', 14: 'files', 15: 'size', 16: 'thread_reply', 17: 'no_files',
    }
    assert other.get(BASE + '/catalog').status_code == 403
    criteria = catalog['criteria'][0]
    rows = {row['queue']: row for row in triage(owner, criteria)['rows']}
    assert rows['ready_for_review']['qualification']['score'] == 100
    assert rows['ready_for_review']['receipt']['received_at'] == '2026-12-02T05:00:00+00:00'
    assert rows['missing_documents']['candidate_reference'] == web_receipt['receipt_number']
    assert rows['missing_documents']['readiness_score'] == 50
    partial = rows['assignment_check']
    assert partial['unassigned_documents'] == 1 and partial['readiness_score'] is None
    assert partial['qualification']['score'] is None and partial['qualification']['group'] == 'needs_review'
    preview = owner.post(f"{BASE}/notices/{notice['id']}/versions/{notice['revision']}/supplement-email-batch/preview",
                         json={'criteria_sha256': criteria['criteria_sha256'],
                               'application_ids': [partial['application_id'], rows['missing_documents']['application_id']]}
                         ).raise_for_status().json()['rows']
    assert preview[0]['status'] == 'record_check' and preview[0]['draft'] is None
    assert preview[1]['recipient_hint'] == 'web@example.test'
    assert [item['document_type'] for item in preview[1]['draft']['missing_documents']] == ['자격증 사본']
    app_path = BASE + '/applications/' + partial['application_id']
    application = owner.get(app_path).raise_for_status().json()
    unassigned, = [doc for doc in application['documents'] if doc['requirement_id'] == review.UNASSIGNED]
    assert owner.get(unassigned['original_url']).content == CERTIFICATE.encode()
    assert guest.get(unassigned['original_url']).status_code == 401
    assignment_path = app_path + '/documents/' + unassigned['document_id'] + '/assign'
    assert other.post(assignment_path, json={'requirement_id': 'D2', 'confirmed': True}).status_code == 403
    assert owner.post(assignment_path, json={'requirement_id': 'D2', 'confirmed': False}).status_code == 422
    assigned = owner.post(assignment_path, json={'requirement_id': 'D2', 'confirmed': True}).raise_for_status().json()
    assert assigned['unassigned_documents'] == 0
    row = next(row for row in triage(owner, criteria)['rows'] if row['application_id'] == partial['application_id'])
    assert (row['queue'], row['readiness_score'], row['qualification']['score']) == ('ready_for_review', 100, 100)

    # UIDVALIDITY can change after a mailbox restore. Receiving the same files still yields one application.
    restored = Inbox({1: messages[11]}, validity=43)
    assert inbound.collect(restored, intake.inbox_settings()) == {'received': 0, 'duplicate': 1, 'held': 0}
    assert len(owner.get(BASE + '/catalog').json()['applications']) == 3


def test_intake_validates_the_current_approval_and_saves_submissions_atomically(system, notice, monkeypatch):
    owner, _, guest, account = system
    form = application_form(guest, notice)
    files = [('D1', '경력기술서.txt', CAREER)]
    assert submit(guest, form, files, criteria_sha256='a' * 64).status_code == 409
    assert submit(guest, form, files, confirmed='false').status_code == 422
    assert submit(guest, form, [('D80', '경력기술서.txt', CAREER)]).status_code == 422
    assert submit(guest, form, files + [('D2', '자격증.hwp', CERTIFICATE)]).status_code == 422

    insert_document = review.insert_document

    def interruption(conn, *document):
        insert_document(conn, *document)
        raise HTTPException(503, 'temporary failure')

    monkeypatch.setattr(review, 'insert_document', interruption)
    assert submit(guest, form, files).status_code == 503
    inbox = Inbox({2: mail_message(form['email']['subject'], 'email@example.test', [('경력기술서.txt', CAREER)])})
    with pytest.raises(HTTPException) as error:
        inbound.collect(inbox, intake.inbox_settings())
    assert error.value.status_code == 503
    with hr_work_store.connection() as conn:
        assert all(conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0 for table in (
            'hr_recruitment_intake_receipt', 'hr_recruitment_intake_mail',
            'hr_recruitment_document', 'hr_recruitment_application',
        ))
    monkeypatch.setattr(review, 'insert_document', insert_document)
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert sorted(pool.map(lambda _: submit(guest, form, files).status_code, range(3))) == [200, 200, 201]
    assert inbound.collect(inbox, intake.inbox_settings()) == {'received': 1, 'duplicate': 0, 'held': 0}
    assert len(owner.get(BASE + '/catalog').json()['applications']) == 2

    hr_recruitment.withdraw(account, NOW, notice['id'], notice['revision'])
    assert submit(guest, form, files).status_code == 404
    assert guest.get(f"{CAREERS}/{notice['id']}/application").status_code == 404
    too_late = Inbox({3: inbox.messages[2]})
    assert inbound.collect(too_late, intake.inbox_settings()) == {'received': 0, 'duplicate': 0, 'held': 1}
