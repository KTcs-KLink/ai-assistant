"""Preview and send individually addressed supplement requests for one approved notice."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from fastapi import HTTPException

from . import hr_recruitment_document_review as review
from . import hr_recruitment_supplement_email as mail
from . import hr_work_store as store


MAX_BATCH = 20


def scoped_applications(conn, identity, notice_id, revision, expected_sha, ids):
    if len(ids) != len(set(ids)) or not 1 <= len(ids) <= MAX_BATCH:
        raise HTTPException(422, '중복 없이 보완 메일을 보낼 지원서를 선택해 주세요.')
    snapshot = review.criteria(conn, identity, notice_id, revision)
    if snapshot['criteria_sha256'] != expected_sha or not snapshot['documents_confirmed']:
        raise HTTPException(409, '확정된 필수서류가 있는 승인 공고 버전을 다시 선택해 주세요.')
    placeholders = ','.join('?' for _ in ids)
    rows = {
        row['id']: row for row in conn.execute(
            f'''SELECT id, criteria_sha256, notice_id, notice_revision, candidate_reference
                FROM hr_recruitment_application
                WHERE owner=? AND tenant=? AND notice_id=? AND notice_revision=? AND id IN ({placeholders})''',
            (identity['id'], identity['tenant_id'], notice_id, revision, *ids),
        )
    }
    if len(rows) != len(ids):
        raise HTTPException(404, '이 승인 공고에서 담당하는 지원서만 발송 대상으로 선택해 주세요.')
    return snapshot, [rows[application_id] for application_id in ids]


def current_mail(conn, row, snapshot):
    application = review.application_inputs(conn, row, snapshot)
    if application['unassigned_documents']:
        raise HTTPException(409, '첨부 서류 종류를 확인한 뒤 보완 메일을 다시 준비해 주세요.')
    # Without the application id, two candidates with no files could share a fingerprint.
    input_fingerprint = review.digest([row['id'], review.fingerprint(application, False)])
    draft = mail.preview(conn, application, review.check_documents(application))
    return input_fingerprint, draft


def duplicate_status(draft):
    delivery = draft['delivery']
    if not delivery or delivery['status'] == 'failed':
        return None
    return 'already_sent' if delivery['status'] == 'accepted' else delivery['status']


def preview_row(conn, row, snapshot):
    result = dict(application_id=row['id'], candidate_reference=row['candidate_reference'],
                  input_fingerprint=None, draft=None, recipient_hint=None)
    try:
        input_fingerprint, draft = current_mail(conn, row, snapshot)
    except HTTPException as error:
        if error.status_code != 409:
            raise
        return dict(**result, status='record_check')
    if draft is None:
        return dict(**result, status='no_missing')
    prior = draft['delivery']
    recipient = prior['recipient'] if prior else (
        mail.last_accepted_recipient(conn, row['id']) or review.intake_contact(conn, row['id'])
    )
    result.update(input_fingerprint=input_fingerprint, draft=draft,
                  recipient_hint=recipient)
    return dict(**result, status=duplicate_status(draft) or 'ready')


def preview(identity, notice_id, revision, expected_sha, application_ids):
    with store.connection() as conn:
        review.ensure_schema(conn)
        if not conn.in_transaction:
            conn.execute('BEGIN')
        snapshot, applications = scoped_applications(conn, identity, notice_id, revision, expected_sha, application_ids)
        rows = [preview_row(conn, row, snapshot) for row in applications]
    return dict(criteria_sha256=expected_sha, rows=rows)


def send_one(identity, notice_id, revision, expected_sha, config, entry):
    application_id = entry['application_id']
    recipient = entry['recipient']
    result = dict(application_id=application_id, recipient=recipient)
    try:
        with store.connection(write=True) as conn:
            snapshot, (application,) = scoped_applications(
                conn, identity, notice_id, revision, expected_sha, [application_id],
            )
            input_fingerprint, draft = current_mail(conn, application, snapshot)
            if draft is None:
                return dict(**result, status='no_missing')
            if (input_fingerprint != entry['input_fingerprint'] or draft['draft_sha256'] != entry['draft_sha256']
                    or draft['sender'] != config.sender or draft['reply_to'] != config.reply_to):
                return dict(**result, status='changed')
            previous = duplicate_status(draft)
            if previous:
                return dict(application_id=application_id, status=previous, recipient=draft['delivery']['recipient'])
            key = mail.delivery_key(snapshot, draft)
            reserved = dict(**draft, input_fingerprint=input_fingerprint, notice_revision=revision)
            message_id = mail.reserve(conn, application_id, key, None, recipient, reserved, config)
    except HTTPException as error:
        if error.status_code not in (404, 409, 503):
            raise
        return dict(**result, status='record_check')

    try:
        status = mail.deliver_reserved(config, application_id, key, message_id, recipient, draft)
    except HTTPException:
        # The relay may have accepted the mail even if saving the outcome failed.
        status = 'unknown'
    return dict(**result, status=status)


def send(identity, notice_id, revision, expected_sha, entries, confirmed):
    if not confirmed:
        raise HTTPException(422, '지원자별 이메일 주소와 누락 서류를 확인해 주세요.')
    try:
        checked_entries = [{**entry, 'recipient': mail.mailbox(entry['recipient'])} for entry in entries]
    except ValueError:
        raise HTTPException(422, '발송 대상마다 올바른 이메일 주소 한 개를 입력해 주세요.') from None

    # Check access to every selection before any message can be reserved.
    with store.connection() as conn:
        review.ensure_schema(conn)
        scoped_applications(conn, identity, notice_id, revision, expected_sha,
                            [entry['application_id'] for entry in checked_entries])
    config = mail.settings()
    if config is None:
        raise HTTPException(503, '메일 발송 서버 연결이 필요해요.')
    dispatch = partial(send_one, identity, notice_id, revision, expected_sha, config)
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix='klink-recruitment-mail') as pool:
        rows = list(pool.map(dispatch, checked_entries))
    return dict(criteria_sha256=expected_sha, rows=rows)
