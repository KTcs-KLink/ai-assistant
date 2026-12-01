"""Build missing-document notices and hand confirmed requests to the mail relay."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from hashlib import sha256
import os
import re
import smtplib
import ssl

from . import hr_work_store as store


SCHEMA = """CREATE TABLE IF NOT EXISTS hr_recruitment_supplement_email (
    application_id TEXT NOT NULL REFERENCES hr_recruitment_application(id),
    request_key TEXT NOT NULL,
    assessment_id TEXT REFERENCES hr_recruitment_assessment(id),
    recipient TEXT NOT NULL,
    draft TEXT NOT NULL,
    message_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('sending','accepted','failed','unknown')),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(application_id,request_key))"""

LOCAL_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
DOMAIN_LABEL = r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
MAILBOX = re.compile(rf'{LOCAL_ATOM}(?:\.{LOCAL_ATOM})*@{DOMAIN_LABEL}(?:\.{DOMAIN_LABEL})+')


def ensure_schema(conn):
    conn.execute(SCHEMA)

    def requires_migration():
        columns = conn.execute('PRAGMA table_info(hr_recruitment_supplement_email)')
        return any(column['name'] == 'assessment_id' and column['notnull'] for column in columns)

    if not requires_migration():
        return
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
        if not requires_migration():
            return
    # A batch confirms recipient and missing documents only. It has no individual assessment.
    conn.execute('ALTER TABLE hr_recruitment_supplement_email RENAME TO hr_recruitment_supplement_email_legacy')
    conn.execute(SCHEMA)
    conn.execute('INSERT INTO hr_recruitment_supplement_email SELECT * FROM hr_recruitment_supplement_email_legacy')
    conn.execute('DROP TABLE hr_recruitment_supplement_email_legacy')


@dataclass(frozen=True)
class SmtpSettings:
    host: str
    port: int
    security: str
    sender: str
    reply_to: str
    username: str
    password: str = field(repr=False)


def mailbox(value):
    address = value.strip(' ')
    if len(address) > 254 or not MAILBOX.fullmatch(address):
        raise ValueError('invalid mailbox')
    local, domain = address.rsplit('@', 1)
    if len(local) > 64:
        raise ValueError('invalid mailbox')
    return local + '@' + domain.lower()


def settings():
    host = os.getenv('KLINK_RECRUITMENT_SMTP_HOST', '').strip()
    sender = os.getenv('KLINK_RECRUITMENT_SMTP_FROM', '')
    if not host or not sender:
        return None
    security = os.getenv('KLINK_RECRUITMENT_SMTP_SECURITY', 'starttls')
    if security not in {'starttls', 'ssl'} and not (
        security == 'plain' and host in {'127.0.0.1', '::1'}
    ):
        return None
    username = os.getenv('KLINK_RECRUITMENT_SMTP_USERNAME', '')
    password = os.getenv('KLINK_RECRUITMENT_SMTP_PASSWORD', '')
    if bool(username) != bool(password):
        return None
    try:
        port = int(os.getenv('KLINK_RECRUITMENT_SMTP_PORT', '465' if security == 'ssl' else '587'))
        sender = mailbox(sender)
        reply_to = mailbox(os.getenv('KLINK_RECRUITMENT_SMTP_REPLY_TO') or sender)
    except ValueError:
        return None
    if 1 <= port <= 65535:
        return SmtpSettings(host, port, security, sender, reply_to, username, password)
    return None


def digest(value):
    return sha256(store.encode(value).encode()).hexdigest()


def draft(criteria, checks):
    missing = [
        dict(requirement_id=row['requirement_id'], document_type=row['document_type'])
        for row in checks if row['state'] == 'missing'
    ]
    if not missing:
        return None
    documents = '\n'.join('- ' + row['document_type'] for row in missing)
    body = (
        f"안녕하세요. {criteria['title']} 담당자입니다.\n\n"
        '지원서 접수 과정에서 아래 필수 서류의 제출이 확인되지 않았습니다.\n\n'
        f'{documents}\n\n'
        '위 서류만 첨부해 이 메일에 회신해 주세요.\n\n'
        '감사합니다.\n채용 담당자 드림'
    )
    return dict(subject='[채용] 제출서류 보완 요청', body=body, missing_documents=missing)


def delivery_key(criteria, message):
    return digest([criteria['criteria_sha256'], [row['requirement_id'] for row in message['missing_documents']]])


def delivery(conn, application_id, key):
    return conn.execute(
        'SELECT * FROM hr_recruitment_supplement_email WHERE application_id=? AND request_key=?',
        (application_id, key),
    ).fetchone()


def last_accepted_recipient(conn, application_id):
    row = conn.execute(
        """SELECT recipient FROM hr_recruitment_supplement_email
           WHERE application_id=? AND status='accepted' ORDER BY updated_at DESC,rowid DESC LIMIT 1""",
        (application_id,),
    ).fetchone()
    return row['recipient'] if row else None


def preview(conn, application, checks):
    if application.get('unassigned_documents'):
        return None
    criteria = application['criteria']
    message = draft(criteria, checks)
    if message is None:
        return None
    row = delivery(conn, application['application_id'], delivery_key(criteria, message))
    transport = settings()
    state = None
    if row:
        status = row['status']
        # A process can stop after the relay accepts the message. Never auto-retry that claim.
        if status == 'sending' and (
            datetime.now(timezone.utc) - datetime.fromisoformat(row['updated_at']) > timedelta(minutes=3)
        ):
            status = 'unknown'
        state = dict(status=status, recipient=row['recipient'], updated_at=row['updated_at'])
    message.update(sender=transport.sender if transport else None,
                   reply_to=transport.reply_to if transport else None)
    return dict(**message, draft_sha256=digest(message), delivery=state)


def reserve(conn, application_id, key, assessment_id, recipient, message, config):
    # The caller holds a SQLite write transaction while checking the latest documents.
    message_id = make_msgid(domain=config.sender.rsplit('@', 1)[1])
    conn.execute(
        """INSERT INTO hr_recruitment_supplement_email VALUES (?,?,?,?,?,?,'sending',?)
           ON CONFLICT(application_id,request_key) DO UPDATE SET
               assessment_id=excluded.assessment_id, recipient=excluded.recipient,
               draft=excluded.draft, message_id=excluded.message_id,
               status=excluded.status, updated_at=excluded.updated_at
           WHERE hr_recruitment_supplement_email.status='failed'""",
        (application_id, key, assessment_id, recipient,
         store.encode({name: value for name, value in message.items() if name != 'delivery'}),
         message_id, store.timestamp()),
    )
    return message_id


def record_delivery(conn, application_id, key, message_id, status):
    conn.execute(
        """UPDATE hr_recruitment_supplement_email SET status=?,updated_at=?
           WHERE application_id=? AND request_key=? AND message_id=? AND status='sending'""",
        (status, store.timestamp(), application_id, key, message_id),
    )


def deliver_reserved(config, application_id, key, message_id, recipient, draft):
    status = send(config, recipient, message_id, draft)
    with store.connection(write=True) as conn:
        record_delivery(conn, application_id, key, message_id, status)
    return status


def send(config, recipient, message_id, draft):
    """A positive SMTP reply means accepted by the relay, not delivery to the inbox."""
    mail = EmailMessage()
    mail['From'] = config.sender
    mail['Reply-To'] = config.reply_to
    mail['To'] = recipient
    mail['Subject'] = draft['subject']
    mail['Date'] = formatdate(usegmt=True)
    mail['Message-ID'] = message_id
    mail.set_content(draft['body'])
    client = None
    submitting = False
    try:
        if config.security == 'ssl':
            client = smtplib.SMTP_SSL(config.host, config.port, timeout=8, context=ssl.create_default_context())
        else:
            client = smtplib.SMTP(config.host, config.port, timeout=8)
            if config.security == 'starttls':
                client.starttls(context=ssl.create_default_context())
        if config.username:
            client.login(config.username, config.password)
        submitting = True
        client.send_message(mail, from_addr=config.sender, to_addrs=[recipient])
        return 'accepted'
    except (smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError):
        return 'failed'
    except (OSError, smtplib.SMTPException):
        return 'unknown' if submitting else 'failed'
    finally:
        if client:
            try:
                client.close()
            except OSError:
                pass
