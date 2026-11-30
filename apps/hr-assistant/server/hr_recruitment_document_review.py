"""D01-01: private submissions bound to an immutable approved notice.

These records belong to the existing local demonstration account. Automatic
checks and model suggestions never constitute a hiring decision or approval.
"""
from __future__ import annotations

from hashlib import sha256
import io
import json
from pathlib import PureWindowsPath
import re
from threading import RLock
from uuid import uuid4

from fastapi import HTTPException

from . import hr_recruitment as notices, hr_work_media as media, hr_work_store as store
from . import hr_recruitment_supplement_email as mail

BASE = '/api/benefits/hr/work/recruitment-review'
VERSION = 'recruitment-review-v1'
ASSESSMENT_LOCKS = tuple(RLock() for _ in range(64))
MAX_FILE = 5 * 1024 * 1024
MAX_TEXT = 40000
MAX_DOCUMENTS = 24
MAX_DOCUMENT_BYTES = 40 * 1024 * 1024
UNASSIGNED = 'UNASSIGNED'
SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS hr_recruitment_application (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id), tenant TEXT NOT NULL,
        notice_id TEXT NOT NULL, notice_revision INTEGER NOT NULL, criteria_sha256 TEXT NOT NULL,
        candidate_reference TEXT NOT NULL, created_at TEXT NOT NULL)''',
    '''CREATE TABLE IF NOT EXISTS hr_recruitment_document (
        id TEXT PRIMARY KEY, application_id TEXT NOT NULL REFERENCES hr_recruitment_application(id),
        requirement_id TEXT NOT NULL, filename TEXT NOT NULL, mime TEXT NOT NULL,
        source_sha256 TEXT NOT NULL, extraction TEXT NOT NULL, content BLOB NOT NULL,
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
        UNIQUE(application_id,requirement_id,source_sha256))''',
    '''CREATE TABLE IF NOT EXISTS hr_recruitment_assessment (
        id TEXT PRIMARY KEY, application_id TEXT NOT NULL REFERENCES hr_recruitment_application(id),
        input_fingerprint TEXT NOT NULL, result TEXT NOT NULL, human_reviewer TEXT,
        reviewed_at TEXT, created_at TEXT NOT NULL, UNIQUE(application_id,input_fingerprint))''',
    '''CREATE INDEX IF NOT EXISTS hr_recruitment_application_owner
        ON hr_recruitment_application(owner,created_at)''',
    '''CREATE INDEX IF NOT EXISTS hr_recruitment_application_notice
        ON hr_recruitment_application(owner,tenant,notice_id,notice_revision)''',
    '''CREATE TABLE IF NOT EXISTS hr_recruitment_intake_receipt (
        application_id TEXT PRIMARY KEY REFERENCES hr_recruitment_application(id),
        channel TEXT NOT NULL CHECK(channel IN ('website','email')),
        contact_email TEXT NOT NULL, received_at TEXT NOT NULL,
        bundle_sha256 TEXT NOT NULL UNIQUE)''',
    '''CREATE TABLE IF NOT EXISTS hr_recruitment_intake_mail (
        mailbox_key TEXT NOT NULL, uid_validity INTEGER NOT NULL, uid INTEGER NOT NULL,
        owner TEXT NOT NULL REFERENCES accounts(id), received_at TEXT NOT NULL,
        application_id TEXT REFERENCES hr_recruitment_application(id), hold_reason TEXT,
        CHECK((application_id IS NULL) != (hold_reason IS NULL)),
        PRIMARY KEY(mailbox_key,uid_validity,uid))''',
    '''CREATE INDEX IF NOT EXISTS hr_recruitment_intake_mail_holds
        ON hr_recruitment_intake_mail(owner,received_at) WHERE hold_reason IS NOT NULL''',
)


def digest(value):
    return sha256(store.encode(value).encode()).hexdigest()


def ensure_schema(conn):
    notices.ensure_schema(conn)
    for statement in SCHEMA:
        conn.execute(statement)
    mail.ensure_schema(conn)


def authorize(identity):
    if not notices.can_request_review(identity):
        raise HTTPException(403, '채용 담당 계정으로 로그인해 주세요.')


def criteria(conn, identity, notice_id, revision):
    """Read the requested approved revision, including retained older revisions."""
    authorize(identity)
    row = notices.find_owned(conn, identity, notice_id)
    approved = conn.execute('''SELECT * FROM hr_recruitment_approval
        WHERE notice_id=? AND revision=? AND state='approved' ''', (notice_id, revision)).fetchone()
    if not approved:
        raise HTTPException(409, '이 공고 버전은 담당자 승인 전이에요. 승인된 버전을 선택해 주세요.')
    fields, approved_digest, _ = notices.approved_content(conn, approved)
    if approved['digest'] != approved_digest:
        raise HTTPException(409, '승인 공고 원본이 달라 기준을 확인할 수 없어요.')
    requirements = [dict(criterion_id=key, text=fields[key])
                    for key in ('requirements', 'career', 'education') if fields.get(key)]
    raw = fields.get('documents', '').strip()
    # Optional/alternative document lists require an explicit criteria contract.
    confirmed = bool(raw) and not re.search(r'또는|선택|해당자|해당\s*시|필요\s*시|등(?:\s|$)', raw)
    none = raw in {'없음', '해당 없음', '필수서류 없음', '제출서류 없음'}
    documents = [] if none else [part.strip(' \t-*·') for part in re.split(r'[,，;\n]+', raw) if part.strip(' \t-*·')]
    if len(documents) > 12:
        confirmed = False
    result = dict(notice_id=notice_id, notice_revision=revision,
                  title=notices.notice_title(fields.get('role')), requirements=requirements,
                  required_documents=[dict(requirement_id=f'D{i}', document_type=text) for i, text in enumerate(documents, 1)],
                  documents_confirmed=confirmed, documents_text=raw,
                  source='approved_notice_snapshot', approved_at=approved['decided_at'],
                  source_company='LOCAL_DEMONSTRATION', synthetic=True)
    result['criteria_sha256'] = digest(result)
    return result


def owned_application(conn, identity, application_id):
    authorize(identity)
    row = conn.execute('''SELECT * FROM hr_recruitment_application
        WHERE id=? AND owner=? AND tenant=?''', (application_id, identity['id'], identity['tenant_id'])).fetchone()
    if not row:
        raise HTTPException(404, '담당하는 지원서를 찾지 못했어요.')
    return row


def application_view(conn, identity, row):
    snapshot = criteria(conn, identity, row['notice_id'], row['notice_revision'])
    application = application_inputs(conn, row, snapshot)
    last = conn.execute('SELECT id FROM hr_recruitment_assessment WHERE application_id=? ORDER BY created_at DESC,rowid DESC LIMIT 1', (row['id'],)).fetchone()
    return dict(**application, latest_assessment_id=last['id'] if last else None,
                synthetic=True, access_scope='assigned_recruitment_only')


def receipt(conn, application_id):
    row = conn.execute('''SELECT channel,received_at FROM hr_recruitment_intake_receipt
        WHERE application_id=?''', (application_id,)).fetchone()
    return dict(row) if row else None


def intake_contact(conn, application_id):
    row = conn.execute('SELECT contact_email FROM hr_recruitment_intake_receipt WHERE application_id=?',
                       (application_id,)).fetchone()
    return row['contact_email'] if row else None


def application_inputs(conn, row, snapshot):
    if snapshot['criteria_sha256'] != row['criteria_sha256']:
        raise HTTPException(409, '지원서에 연결한 승인 기준이 변경됐어요. 담당자 확인이 필요해요.')
    source = receipt(conn, row['id'])
    allowed_types = {item['requirement_id'] for item in snapshot['required_documents']} | {'OTHER'}
    if source and source['channel'] == 'email':
        allowed_types.add(UNASSIGNED)
    documents = []
    for document in conn.execute('''SELECT * FROM hr_recruitment_document
            WHERE application_id=? AND active=1 ORDER BY created_at,id''', (row['id'],)):
        try:
            extracted = json.loads(document['extraction'])
            pages = extracted['pages']
            valid = (document['requirement_id'] in allowed_types and extracted['masked'] is True
                     and isinstance(pages, list) and bool(pages)
                     and extraction_state(pages) == extracted['extraction_state']
                     and sha256(document['content']).hexdigest() == document['source_sha256']
                     and digest(pages) == extracted['extraction_sha256']
                     and all(sha256(page['text'].encode()).hexdigest() == page['text_sha256'] for page in pages))
        except (AttributeError, KeyError, TypeError, ValueError):
            valid = False
        if not valid:
            raise HTTPException(409, '보존된 서류 원본 또는 판독 본문이 변경됐어요.')
        documents.append(dict(document_id=document['id'], requirement_id=document['requirement_id'],
                              filename=document['filename'], source_file_sha256=document['source_sha256'],
                              extraction_state=extracted['extraction_state'], pages=pages, masked=True,
                              extraction_sha256=extracted['extraction_sha256'],
                              extraction_version=extracted.get('extraction_version'),
                              original_url=f'{BASE}/documents/{document["id"]}/original'))
    return dict(application_id=row['id'], candidate_reference=row['candidate_reference'],
                notice_id=row['notice_id'], notice_revision=row['notice_revision'],
                criteria=snapshot, documents=documents, receipt=source,
                unassigned_documents=sum(item['requirement_id'] == UNASSIGNED for item in documents))


def catalog(identity):
    authorize(identity)
    with store.connection() as conn:
        ensure_schema(conn)
        rows = conn.execute('''SELECT a.notice_id,a.revision FROM hr_recruitment_approval a
            JOIN hr_recruitment_notice n ON n.id=a.notice_id
            WHERE n.owner=? AND a.state='approved' ORDER BY a.decided_at DESC LIMIT 100''', (identity['id'],)).fetchall()
        applications = [dict(application_id=row['id'], candidate_reference=row['candidate_reference'],
                             notice_id=row['notice_id'], notice_revision=row['notice_revision'])
                        for row in conn.execute('''SELECT * FROM hr_recruitment_application
                            WHERE owner=? AND tenant=? ORDER BY created_at DESC,rowid DESC LIMIT 100''',
                                                (identity['id'], identity['tenant_id']))]
        # A current assignment may refer to an approval older than the recent notice list.
        versions = dict.fromkeys((row['notice_id'], row['revision']) for row in rows)
        versions.update(dict.fromkeys((app['notice_id'], app['notice_revision']) for app in applications))
        snapshots = []
        held = set()
        for version in versions:
            try:
                snapshots.append(criteria(conn, identity, *version))
            except HTTPException as error:
                if error.status_code not in (404, 409):
                    raise
                held.add(version)
        applications = [app for app in applications if (app['notice_id'], app['notice_revision']) not in held]
        email_holds = [dict(row) for row in conn.execute('''SELECT uid,received_at,hold_reason
            FROM hr_recruitment_intake_mail WHERE owner=? AND hold_reason IS NOT NULL
            ORDER BY received_at DESC,rowid DESC LIMIT 20''', (identity['id'],))]
    return dict(kind='recruitment_review', criteria=snapshots, applications=applications,
                held_notice_versions=len(held), synthetic=True,
                access_scope='assigned_recruitment_only', email_holds=email_holds)


def insert_application(conn, identity, snapshot, application_id, candidate):
    conn.execute('INSERT INTO hr_recruitment_application VALUES (?,?,?,?,?,?,?,?)',
                 (application_id, identity['id'], identity['tenant_id'], snapshot['notice_id'],
                  snapshot['notice_revision'], snapshot['criteria_sha256'], candidate, store.timestamp()))


def create_application(identity, notice_id, revision, expected_sha, candidate, confirmed):
    authorize(identity)
    if not confirmed:
        raise HTTPException(422, '공고 버전과 지원자 식별명을 확인해 주세요.')
    candidate = candidate.strip()
    if not candidate or media.mask(candidate) != candidate or len(candidate) > 60:
        raise HTTPException(422, '실명·연락처 대신 60자 이내의 비식별 지원자 번호를 입력해 주세요.')
    with store.connection(write=True) as conn:
        ensure_schema(conn)
        snapshot = criteria(conn, identity, notice_id, revision)
        if snapshot['criteria_sha256'] != expected_sha:
            raise HTTPException(409, '공고 기준이 달라졌어요. 승인 버전을 다시 선택해 주세요.')
        if not snapshot['documents_confirmed']:
            raise HTTPException(409, '승인 공고의 필수서류가 미입력 또는 조건부예요. 필수 목록을 확정한 공고가 필요해요.')
        prior = conn.execute('''SELECT * FROM hr_recruitment_application
            WHERE owner=? AND tenant=? AND notice_id=? AND notice_revision=? AND candidate_reference=?''',
                             (identity['id'], identity['tenant_id'], notice_id, revision, candidate)).fetchone()
        if not prior:
            count = conn.execute('''SELECT COUNT(*) FROM hr_recruitment_application a
                WHERE a.owner=? AND NOT EXISTS (SELECT 1 FROM hr_recruitment_intake_receipt r
                                               WHERE r.application_id=a.id)''', (identity['id'],)).fetchone()[0]
            if count >= 100:
                raise HTTPException(409, '채용 시연 지원서 100건 한도에 도달했어요.')
            application_id = uuid4().hex
            insert_application(conn, identity, snapshot, application_id, candidate)
            prior = owned_application(conn, identity, application_id)
        return application_view(conn, identity, prior)


def get_application(identity, application_id):
    with store.connection() as conn:
        ensure_schema(conn)
        return application_view(conn, identity, owned_application(conn, identity, application_id))


def extraction_state(pages):
    readable = sum(bool(page['text'].strip()) for page in pages)
    if not readable:
        return 'unreadable'
    return 'readable' if readable == len(pages) else 'partial'


def extract(filename, data):
    """Keep page evidence, partial reads and original/derived hashes separate."""
    if not data or len(data) > MAX_FILE:
        raise HTTPException(413, '서류는 파일당 5MB 이하로 올려 주세요.')
    ext = PureWindowsPath(filename).suffix.lower()
    supported = {'.pdf': 'application/pdf', '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                 '.txt': 'text/plain', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}
    if ext not in supported:
        raise HTTPException(422, 'PDF, DOCX, TXT, PNG, JPG 서류를 올려 주세요.')
    pages = []
    if ext == '.pdf':
        from operations.pdf_runtime import read_pdf, page_text
        try:
            reader = read_pdf(data, max_pages=20)
        except Exception:
            raise HTTPException(422, '암호·파일 형식과 20쪽 이하 PDF인지 확인해 주세요.') from None
        for index, page in enumerate(reader.pages, 1):
            try:
                text = page_text(page)
            except Exception:
                text = ''
            pages.append(dict(page=index, location=f'{index}쪽', text=media.mask(text), method='pdf_text'))
    elif ext == '.docx':
        # Reuse the bounded ZIP/format checks; paragraphs are not print pages.
        extracted = media.extract(filename, data, ext)
        pages = [dict(page=None, location='DOCX 본문 (인쇄 쪽 미확인)', text=extracted['text'], method='docx_text')]
    elif ext == '.txt':
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise HTTPException(422, 'TXT는 UTF-8 형식으로 저장해 주세요.') from None
        if '\x00' in text:
            raise HTTPException(422, '텍스트 파일 형식을 확인해 주세요.')
        pages = [dict(page=None, location='텍스트 본문', text=media.mask(text), method='text')]
    else:
        from PIL import Image
        try:
            with Image.open(io.BytesIO(data)) as image:
                image.verify()
        except Exception:
            raise HTTPException(422, '이미지 파일 형식을 확인해 주세요.') from None
        try:
            text = media.mask(media.windows_ocr(data, ext))
        except HTTPException:
            text = ''
        pages = [dict(page=1, location='이미지 1쪽 (OCR)', text=text, method='local_ocr')]
    total = sum(len(page['text']) for page in pages)
    if total > MAX_TEXT:
        raise HTTPException(422, '본문이 40,000자를 넘어요. 조건과 예외를 보존하여 파일을 나눠 주세요.')
    for page in pages:
        page['text_sha256'] = sha256(page['text'].encode()).hexdigest()
    return supported[ext], dict(extraction_state=extraction_state(pages), pages=pages, masked=True,
                               extraction_sha256=digest(pages), extraction_version=VERSION)


def add_document(identity, application_id, requirement_id, filename, data, confirmed):
    if not confirmed:
        raise HTTPException(422, '서류 종류와 등록 여부를 확인해 주세요.')
    # Validate ownership and the type before spending time on extraction.
    current = get_application(identity, application_id)
    allowed = {row['requirement_id'] for row in current['criteria']['required_documents']} | {'OTHER'}
    if requirement_id not in allowed:
        raise HTTPException(422, '승인 공고의 서류 종류를 선택해 주세요.')
    mime, extracted = extract(filename, data)
    with store.connection(write=True) as conn:
        ensure_schema(conn)
        row = owned_application(conn, identity, application_id)
        application_view(conn, identity, row)
        insert_document(conn, application_id, requirement_id, filename, data, mime, extracted)
        return application_view(conn, identity, row)


def insert_document(conn, application_id, requirement_id, filename, data, mime, extracted):
    source_sha = sha256(data).hexdigest()
    prior = conn.execute('''SELECT id FROM hr_recruitment_document
        WHERE application_id=? AND requirement_id=? AND source_sha256=?''',
                         (application_id, requirement_id, source_sha)).fetchone()
    if prior:
        conn.execute('UPDATE hr_recruitment_document SET active=1 WHERE id=?', (prior['id'],))
        return
    count, size = conn.execute('''SELECT COUNT(*),COALESCE(SUM(LENGTH(content)),0)
        FROM hr_recruitment_document WHERE application_id=?''', (application_id,)).fetchone()
    if count >= MAX_DOCUMENTS or size + len(data) > MAX_DOCUMENT_BYTES:
        raise HTTPException(409, '지원서당 보존 서류 24개·40MB 한도에 도달했어요.')
    # The public filename may include personal information. Retain only its extension.
    safe_name = f'제출서류-{requirement_id}{PureWindowsPath(filename).suffix.lower()}'
    conn.execute('INSERT INTO hr_recruitment_document VALUES (?,?,?,?,?,?,?,?,1,?)',
                 (uuid4().hex, application_id, requirement_id, safe_name, mime, source_sha,
                  store.encode(extracted), data, store.timestamp()))


def assign_document(identity, application_id, document_id, requirement_id, confirmed):
    if not confirmed:
        raise HTTPException(422, '원본을 확인한 뒤 서류 종류를 저장해 주세요.')
    with store.connection(write=True) as conn:
        ensure_schema(conn)
        row = owned_application(conn, identity, application_id)
        application = application_view(conn, identity, row)
        allowed = {item['requirement_id'] for item in application['criteria']['required_documents']} | {'OTHER'}
        if requirement_id not in allowed:
            raise HTTPException(422, '승인 공고의 서류 종류를 선택해 주세요.')
        document = next((item for item in application['documents'] if item['document_id'] == document_id), None)
        if not document:
            raise HTTPException(404, '지원서의 서류를 찾지 못했어요.')
        if document['requirement_id'] == requirement_id:
            return application
        if document['requirement_id'] != UNASSIGNED:
            raise HTTPException(409, '서류 종류가 이미 확인됐어요. 목록을 다시 불러와 주세요.')
        duplicate = conn.execute('''SELECT id FROM hr_recruitment_document
            WHERE application_id=? AND requirement_id=? AND source_sha256=?''',
            (application_id, requirement_id, document['source_file_sha256'])).fetchone()
        if duplicate:
            conn.execute('UPDATE hr_recruitment_document SET active=1 WHERE id=?', (duplicate['id'],))
            conn.execute('UPDATE hr_recruitment_document SET active=0 WHERE id=?', (document_id,))
        else:
            filename = f'제출서류-{requirement_id}{PureWindowsPath(document["filename"]).suffix}'
            conn.execute('UPDATE hr_recruitment_document SET requirement_id=?,filename=? WHERE id=?',
                         (requirement_id, filename, document_id))
        return application_view(conn, identity, row)


def remove_document(identity, application_id, document_id, confirmed):
    if not confirmed:
        raise HTTPException(422, '서류 제외를 확인해 주세요.')
    with store.connection(write=True) as conn:
        ensure_schema(conn)
        row = owned_application(conn, identity, application_id)
        document = conn.execute('SELECT id FROM hr_recruitment_document WHERE id=? AND application_id=?',
                                (document_id, application_id)).fetchone()
        if not document:
            raise HTTPException(404, '지원서의 서류를 찾지 못했어요.')
        conn.execute('UPDATE hr_recruitment_document SET active=0 WHERE id=?', (document_id,))
        return application_view(conn, identity, row)


def original(identity, document_id):
    with store.connection() as conn:
        ensure_schema(conn)
        row = conn.execute('SELECT * FROM hr_recruitment_document WHERE id=?', (document_id,)).fetchone()
        if not row:
            raise HTTPException(404, '제출서류를 찾지 못했어요.')
        owned_application(conn, identity, row['application_id'])
        if sha256(row['content']).hexdigest() != row['source_sha256']:
            raise HTTPException(409, '보존된 원본 파일이 변경됐어요.')
        return row['content'], row['mime']


def fingerprint(application, use_model):
    from . import benefit_explanation
    key, model = benefit_explanation.settings() if use_model else ('', '')
    return digest(dict(version=VERSION, criteria=application['criteria']['criteria_sha256'],
                       documents=[(row['document_id'], row['requirement_id'], row['source_file_sha256'],
                                   row['extraction_sha256']) for row in application['documents']],
                       use_model=use_model, model=model, configured=bool(key)))


def evidence(document, page, quote):
    if not quote or quote not in page['text'] or sha256(page['text'].encode()).hexdigest() != page['text_sha256']:
        raise ValueError('unverified quotation')
    return dict(document_id=document['document_id'], source_file_sha256=document['source_file_sha256'],
                page=page['page'], location=page['location'], quote=quote,
                quote_sha256=sha256(quote.encode()).hexdigest(), text_sha256=page['text_sha256'],
                method=page['method'], masked=True, access_scope='assigned_recruitment_only')


def check_documents(application):
    result = []
    for requirement in application['criteria']['required_documents']:
        documents = [row for row in application['documents'] if row['requirement_id'] == requirement['requirement_id']]
        states = {row['extraction_state'] for row in documents}
        state = 'missing' if not documents else 'unreadable' if states == {'unreadable'} else 'partial' if states != {'readable'} else 'received'
        reason = {'missing': '선택한 서류 종류로 등록된 파일이 없어요.', 'unreadable': '파일은 접수됐으나 본문을 읽지 못했어요.',
                  'partial': '판독하지 못한 서류 또는 페이지가 있어 확인이 필요해요.',
                  'received': '선택한 종류의 파일을 접수했어요. 실제 서류 종류·발급 진위는 담당자 확인이 필요해요.'}[state]
        result.append(dict(**requirement, state=state, document_ids=[row['document_id'] for row in documents],
                           reason=reason, type_verification='uploader_declared'))
    return result


def assess(identity, application_id, expected_sha, use_model=False):
    # The existing local core runs in one process. Bounded striped locks also
    # coalesce concurrent semantic requests before either invokes the model.
    lock = ASSESSMENT_LOCKS[sha256(application_id.encode()).digest()[0] % len(ASSESSMENT_LOCKS)]
    with lock:
        return assess_locked(identity, application_id, expected_sha, use_model)


def assess_locked(identity, application_id, expected_sha, use_model):
    application = get_application(identity, application_id)
    if application['criteria']['criteria_sha256'] != expected_sha:
        raise HTTPException(409, '검토할 공고 버전을 다시 확인해 주세요.')
    if application['unassigned_documents']:
        raise HTTPException(409, '첨부 원본을 확인하고 서류 종류를 먼저 저장해 주세요.')
    if use_model and application['receipt']:
        raise HTTPException(422, '자동 접수한 지원서는 저장된 자료로 검토해 주세요.')
    input_sha = fingerprint(application, use_model)
    with store.connection() as conn:
        prior = conn.execute('SELECT id FROM hr_recruitment_assessment WHERE application_id=? AND input_fingerprint=?',
                             (application_id, input_sha)).fetchone()
    if prior:
        return get_assessment(identity, prior['id'])
    items = code_items(application)
    generation = dict(status='not_requested', llm_calls=0)
    if use_model:
        from .hr_recruitment_review_model import propose
        items, generation = propose(application, items)
    checks = check_documents(application)
    result = dict(assessment_id=uuid4().hex, application_id=application_id,
                  notice_id=application['notice_id'], notice_revision=application['notice_revision'],
                  criteria_sha256=expected_sha, document_sha256s=[row['source_file_sha256'] for row in application['documents']],
                  items=items, human_review_status='pending')
    payload = dict(assessment_result=result, document_checks=checks, input_fingerprint=input_sha,
                   generation=generation, criteria=application['criteria'], use_model=use_model,
                   automatic_decision=False, notice='자동 검토는 채용 합격·불합격 결정이 아니에요.', synthetic=True)
    with store.connection(write=True) as conn:
        current = application_view(conn, identity, owned_application(conn, identity, application_id))
        if fingerprint(current, use_model) != input_sha:
            raise HTTPException(409, '검토 중 제출서류가 바뀌었어요. 최신 서류로 다시 검토해 주세요.')
        conn.execute('INSERT OR IGNORE INTO hr_recruitment_assessment VALUES (?,?,?,?,NULL,NULL,?)',
                     (result['assessment_id'], application_id, input_sha, store.encode(payload), store.timestamp()))
        saved = conn.execute('SELECT id FROM hr_recruitment_assessment WHERE application_id=? AND input_fingerprint=?',
                             (application_id, input_sha)).fetchone()
    return get_assessment(identity, saved['id'])


def code_items(application, *, include_evidence=True):
    """Only compare an explicitly labelled total career with a simple threshold.

    Domain-specific experience, alternatives, date ranges and qualifications
    remain review items; no missing statement is treated as a contradiction.
    """
    result = []
    for criterion in application['criteria']['requirements']:
        item = dict(**criterion, state='needs_review', evidence=[], reason='제출 본문과 요건의 의미 대조가 필요해요.')
        match = re.fullmatch(r'(?:총\s*)?경력\s*(\d{1,2})\s*년\s*이상[.。]?', criterion['text'].strip())
        values = []
        if match:
            for document in application['documents']:
                for page in document['pages']:
                    for found in re.finditer(r'(?m)^\s*(?:총\s*)?경력(?:\s*기간)?\s*[:：]\s*(\d{1,2})\s*년(?:\s*(\d{1,2})\s*개월)?\s*$', page['text']):
                        months = int(found[1]) * 12 + int(found[2] or 0)
                        if int(found[2] or 0) > 11:
                            continue
                        values.append(months)
                        if include_evidence:
                            item['evidence'].append(evidence(document, page, found[0].strip()))
            if values:
                incomplete = any(row['extraction_state'] != 'readable' for row in application['documents'])
                if len(set(values)) != 1 or incomplete:
                    item['reason'] = '경력 수치가 서로 다르거나 판독하지 못한 서류가 있어 확인이 필요해요.'
                else:
                    item['state'] = 'supported' if values[0] >= int(match[1]) * 12 else 'contradicted'
                    item['reason'] = f'본문에 표기된 총 경력 {values[0]}개월을 공고의 {int(match[1]) * 12}개월 이상 조건과 비교했어요. 경력의 진위·인정 범위는 담당자 확인이 필요해요.'
        result.append(item)
    return result


def assessment_view(conn, identity, row):
    application = application_view(conn, identity, owned_application(conn, identity, row['application_id']))
    result = json.loads(row['result'])
    result['freshness'] = 'current' if fingerprint(application, result['use_model']) == row['input_fingerprint'] else 'stale'
    result['assessment_result']['human_review_status'] = 'reviewed' if row['reviewed_at'] else 'pending'
    result['reviewed_at'] = row['reviewed_at']
    result['supplement_email'] = (
        mail.preview(conn, application, check_documents(application))
        if result['freshness'] == 'current' else None
    )
    if result['supplement_email'] is not None:
        result['supplement_email']['recipient_hint'] = intake_contact(conn, application['application_id'])
    return result


def assessment_row(conn, assessment_id):
    row = conn.execute('SELECT * FROM hr_recruitment_assessment WHERE id=?', (assessment_id,)).fetchone()
    if not row:
        raise HTTPException(404, '담당하는 검토 결과를 찾지 못했어요.')
    return row


def get_assessment(identity, assessment_id):
    with store.connection() as conn:
        ensure_schema(conn)
        return assessment_view(conn, identity, assessment_row(conn, assessment_id))


def current_assessment(conn, identity, assessment_id, expected_sha):
    row = assessment_row(conn, assessment_id)
    result = assessment_view(conn, identity, row)
    if result['freshness'] != 'current' or expected_sha != row['input_fingerprint']:
        raise HTTPException(409, '제출서류가 바뀌었어요. 현재 서류를 다시 검토해 주세요.')
    return result


def mark_reviewed(conn, identity, assessment_id):
    conn.execute('''UPDATE hr_recruitment_assessment SET human_reviewer=?,reviewed_at=?
        WHERE id=? AND reviewed_at IS NULL''', (identity['id'], store.timestamp(), assessment_id))


def record_human_review(identity, assessment_id, expected_sha, confirmed):
    if not confirmed:
        raise HTTPException(422, '기준·서류·근거를 직접 확인한 뒤 확인해 주세요.')
    with store.connection(write=True) as conn:
        ensure_schema(conn)
        current_assessment(conn, identity, assessment_id, expected_sha)
        mark_reviewed(conn, identity, assessment_id)
        return assessment_view(conn, identity, assessment_row(conn, assessment_id))


def send_supplement_email(identity, assessment_id, expected_sha, draft_sha, recipient, confirmed):
    if not confirmed:
        raise HTTPException(422, '지원자 이메일과 보완 요청 내용을 확인해 주세요.')
    try:
        recipient = mail.mailbox(recipient)
    except ValueError:
        raise HTTPException(422, '지원자 이메일 주소 한 개를 입력해 주세요.') from None

    with store.connection(write=True) as conn:
        ensure_schema(conn)
        result = current_assessment(conn, identity, assessment_id, expected_sha)
        draft = result['supplement_email']
        if draft is None:
            raise HTTPException(409, '보완을 요청할 미제출 서류가 없어요.')
        if draft['draft_sha256'] != draft_sha:
            raise HTTPException(409, '보완 요청 내용이 달라졌어요. 새로고침한 뒤 다시 확인해 주세요.')
        if draft['delivery'] and draft['delivery']['status'] != 'failed':
            return result
        config = mail.settings()
        if config is None:
            raise HTTPException(503, '메일 발송 서버 연결이 필요해요.')

        application_id = result['assessment_result']['application_id']
        key = mail.delivery_key(result['criteria'], draft)
        mark_reviewed(conn, identity, assessment_id)
        message_id = mail.reserve(conn, application_id, key, assessment_id, recipient, draft, config)

    mail.deliver_reserved(config, application_id, key, message_id, recipient, draft)
    return get_assessment(identity, assessment_id)
