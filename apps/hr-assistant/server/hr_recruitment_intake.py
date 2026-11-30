"""Receive files against the published copy of an approved recruitment notice."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import PureWindowsPath
import re
from unicodedata import normalize
from uuid import uuid4

from fastapi import HTTPException

from . import hr_recruitment as notices
from . import hr_recruitment_document_review as review
from . import hr_work_store as store
from .hr_recruitment_supplement_email import mailbox


MAX_WEB_BYTES = 8 * 1024 * 1024
MAIL_CODE = re.compile(r'\[KLINK-([a-f0-9]{32})-V([1-9][0-9]{0,8})\]', re.IGNORECASE)


@dataclass(frozen=True)
class InboxSettings:
    host: str
    port: int
    username: str
    password: str
    folder: str
    owner_username: str
    address: str


@dataclass(frozen=True)
class Attachment:
    filename: str
    content: bytes
    requirement_id: str | None = None


@dataclass(frozen=True)
class MailReceipt:
    mailbox_key: str
    uid_validity: int
    uid: int
    owner_id: str
    received_at: str


class RequiredAttachmentMissing(HTTPException):
    def __init__(self):
        super().__init__(422, '지원 서류 파일을 하나 이상 첨부해 주세요.')


def inbox_settings():
    prefix = 'KLINK_RECRUITMENT_IMAP_'
    host = os.getenv(prefix + 'HOST', '').strip()
    username = os.getenv(prefix + 'USERNAME', '').strip()
    password = os.getenv(prefix + 'PASSWORD', '')
    folder = os.getenv(prefix + 'FOLDER', 'INBOX').strip()
    owner = os.getenv(prefix + 'OWNER', '').strip()
    if not all((host, username, password, folder, owner)):
        return None
    try:
        address = mailbox(os.getenv(prefix + 'ADDRESS', ''))
        port = int(os.getenv(prefix + 'PORT', '993'))
    except ValueError:
        return None
    if not 1 <= port <= 65535 or not folder.isascii() or any(ord(c) < 32 for c in folder):
        return None
    return InboxSettings(host, port, username, password, folder, owner, address)


def published_criteria(conn, notice_id, as_of, *, owner_id=None):
    row = conn.execute('''SELECT n.*,a.username,a.tenant_id FROM hr_recruitment_notice n
        JOIN accounts a ON a.id=n.owner WHERE n.id=? AND n.status='published' AND a.active=1''',
        (notice_id,)).fetchone()
    if not row or (owner_id is not None and row['owner'] != owner_id):
        raise HTTPException(404, '게시된 채용공고를 찾지 못했어요.')
    account = dict(id=row['owner'], username=row['username'], tenant_id=row['tenant_id'])
    approved = notices.current_review(conn, row)
    if (not approved or approved['state'] != 'approved'
            or any(row[key] != approved[key] for key in ('fields', 'theme', 'design', 'image_id'))):
        raise HTTPException(409, '공개 공고에서 승인된 지원 기준을 확인하지 못했어요.')
    fields = json.loads(approved['fields'])
    today = as_of.isoformat()
    if not fields.get('start') or not fields.get('end') or not fields['start'] <= today <= fields['end']:
        raise HTTPException(409, '이 공고의 지원서 접수 기간을 확인해 주세요.')
    snapshot = review.criteria(conn, account, notice_id, row['revision'])
    if not snapshot['documents_confirmed']:
        raise HTTPException(409, '공고의 필수 서류 목록을 확인 중이에요. 공고의 지원 안내를 확인해 주세요.')
    return account, snapshot


def application_form(notice_id, as_of):
    with store.connection() as conn:
        review.ensure_schema(conn)
        account, snapshot = published_criteria(conn, notice_id, as_of)
    config = inbox_settings()
    email = None
    if config and config.owner_username == account['username']:
        email = dict(address=config.address, subject=f'[KLINK-{notice_id}-V{snapshot["notice_revision"]}] 채용 지원')
    return dict(notice_id=notice_id, notice_revision=snapshot['notice_revision'],
                criteria_sha256=snapshot['criteria_sha256'], required_documents=snapshot['required_documents'],
                max_files=review.MAX_DOCUMENTS, max_file_bytes=review.MAX_FILE, max_total_bytes=MAX_WEB_BYTES,
                email=email, synthetic=True)


def matched_requirement(filename, requirements):
    # A filename may give a useful label. Leave overlap, ambiguity and generic names for the recruiter.
    name = normalize('NFKC', PureWindowsPath(filename).stem).casefold()
    words = re.findall(r'[^\W_]+', name)[:32]
    names = {''.join(words[start:end]) for start in range(len(words)) for end in range(start + 1, len(words) + 1)}
    matches = set()
    for item in requirements:
        label = re.sub(r'[\W_]+', '', normalize('NFKC', item['document_type']).casefold())
        code = item['requirement_id']
        if label in names or code.casefold() in words:
            matches.add(code)
    return matches.pop() if len(matches) == 1 else review.UNASSIGNED


def write_mail_receipt(conn, delivery, *, application_id=None, hold_reason=None):
    conn.execute('''INSERT INTO hr_recruitment_intake_mail
        (mailbox_key,uid_validity,uid,owner,received_at,application_id,hold_reason)
        VALUES (?,?,?,?,?,?,?) ON CONFLICT(mailbox_key,uid_validity,uid) DO NOTHING''',
        (delivery.mailbox_key, delivery.uid_validity, delivery.uid, delivery.owner_id,
         delivery.received_at, application_id, hold_reason))


def receive(notice_id, revision, as_of, contact, files, *, expected_sha=None, delivery=None):
    channel = 'email' if delivery else 'website'
    owner_id = delivery.owner_id if delivery else None
    try:
        address = mailbox(contact)
    except ValueError:
        raise HTTPException(422, '회신받을 이메일 주소를 확인해 주세요.') from None
    total_limit = review.MAX_DOCUMENT_BYTES if delivery else MAX_WEB_BYTES
    if len(files) > review.MAX_DOCUMENTS or sum(len(file.content) for file in files) > total_limit:
        raise HTTPException(413, '지원 서류 개수 또는 전체 용량 한도를 확인해 주세요.')
    with store.connection() as conn:
        review.ensure_schema(conn)
        owner, snapshot = published_criteria(conn, notice_id, as_of, owner_id=owner_id)
    snapshot_sha = snapshot['criteria_sha256']
    if snapshot['notice_revision'] != revision or (not delivery and snapshot_sha != expected_sha):
        raise HTTPException(409, '공고 버전이 바뀌었어요. 현재 게시된 공고에서 다시 지원해 주세요.')
    requirements = snapshot['required_documents']
    if requirements and not files:
        raise RequiredAttachmentMissing()
    allowed = {item['requirement_id'] for item in requirements} | {'OTHER'}
    attachments = {}
    for file in files:
        requirement = matched_requirement(file.filename, requirements) if delivery else file.requirement_id
        if not delivery and requirement not in allowed:
            raise HTTPException(422, '공고에 표시된 서류 종류를 선택해 주세요.')
        attachments.setdefault((requirement, sha256(file.content).hexdigest()), file)
    bundle = review.digest([owner['id'], owner['tenant_id'], snapshot_sha, address, sorted(attachments)])

    prepared = []
    for (requirement, _), file in attachments.items():
        mime, extracted = review.extract(file.filename, file.content)
        prepared.append((requirement, file.filename, file.content, mime, extracted))

    with store.connection(write=True) as conn:
        review.ensure_schema(conn)
        if delivery and conn.execute('''SELECT 1 FROM hr_recruitment_intake_mail
            WHERE mailbox_key=? AND uid_validity=? AND uid=?''',
            (delivery.mailbox_key, delivery.uid_validity, delivery.uid)).fetchone():
            return None
        owner, current = published_criteria(conn, notice_id, as_of, owner_id=owner['id'])
        if current['criteria_sha256'] != snapshot_sha:
            raise HTTPException(409, '공고 버전이 바뀌었어요. 현재 게시된 공고에서 다시 지원해 주세요.')
        old = conn.execute('''SELECT a.id,a.candidate_reference,r.received_at FROM hr_recruitment_intake_receipt r
            JOIN hr_recruitment_application a ON a.id=r.application_id WHERE r.bundle_sha256=?''', (bundle,)).fetchone()
        if old:
            application_id, reference, received_at = old
        else:
            application_id = uuid4().hex
            reference = '지원-' + application_id[:16].upper()
            received_at = delivery.received_at if delivery else store.timestamp()
            review.insert_application(conn, owner, snapshot, application_id, reference)
            conn.execute('INSERT INTO hr_recruitment_intake_receipt VALUES (?,?,?,?,?)',
                         (application_id, channel, address, received_at, bundle))
            for document in prepared:
                review.insert_document(conn, application_id, *document)
        if delivery:
            write_mail_receipt(conn, delivery, application_id=application_id)
    return dict(receipt_number=reference, received_at=received_at, file_count=len(prepared), duplicate=old is not None)
