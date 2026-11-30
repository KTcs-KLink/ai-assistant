"""Read a configured recruitment inbox without changing the mailbox."""
import argparse
from datetime import datetime, timezone
from email import policy
from email.errors import MessageError
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
import imaplib
import logging
import os
from pathlib import Path
import re
import ssl
import time

from dotenv import load_dotenv
from fastapi import HTTPException

from . import hr_employee_work as work
from . import hr_recruitment_document_review as review
from . import hr_recruitment_intake as intake
from . import hr_work_store as store
from .hr_recruitment_supplement_email import mailbox


LOGGER = logging.getLogger(__name__)
MAX_MESSAGE_BYTES = 58 * 1024 * 1024
MAX_MESSAGES_PER_POLL = 50


class HeldMessage(Exception):
    """The original remains in the inbox for review."""


def parse_mail(raw):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    if message.get('In-Reply-To') or message.get('References') or message.get('Auto-Submitted', 'no').lower() != 'no':
        raise HeldMessage('thread_reply')
    codes = intake.MAIL_CODE.findall(str(message.get('Subject', '')))
    if len(codes) != 1:
        raise HeldMessage('notice_code')
    notice_id, revision = codes[0]
    senders = message.get_all('From', [])
    if len(senders) != 1 or senders[0].defects or len(senders[0].addresses) != 1:
        raise HeldMessage('sender')
    try:
        sender = mailbox(senders[0].addresses[0].addr_spec)
    except ValueError:
        raise HeldMessage('sender') from None
    if message.defects:
        raise HeldMessage('files')
    parts = [message]
    attachments = []
    size = 0
    while parts:
        part = parts.pop()
        if part.get_content_maintype() == 'multipart':
            if part.defects or not part.is_multipart():
                raise HeldMessage('files')
            parts.extend(reversed(part.get_payload()))
            continue
        filename = part.get_filename()
        disposition = part.get_content_disposition()
        if (not filename and disposition != 'attachment') or (disposition == 'inline' and part['Content-ID']):
            continue
        data = part.get_payload(decode=True)
        if not filename or not data or part.defects or len(filename) > 255:
            raise HeldMessage('files')
        size += len(data)
        if len(attachments) >= review.MAX_DOCUMENTS or len(data) > review.MAX_FILE or size > review.MAX_DOCUMENT_BYTES:
            raise HeldMessage('size')
        attachments.append(intake.Attachment(filename, data))
    return notice_id.lower(), int(revision), sender, attachments


def fetch_metadata(client, uid):
    status, rows = client.uid('FETCH', str(uid), '(UID RFC822.SIZE INTERNALDATE)')
    if status != 'OK':
        raise imaplib.IMAP4.error('FETCH failed')
    metadata = b' '.join(row for row in rows if isinstance(row, bytes))
    if not metadata:
        return None
    size = re.search(rb'\bRFC822\.SIZE (\d+)\b', metadata)
    received = re.search(rb'\bINTERNALDATE "([^"]+)"', metadata)
    fetched_uid = re.search(rb'\bUID (\d+)\b', metadata)
    if not size or not received or not fetched_uid or int(fetched_uid[1]) != uid:
        raise imaplib.IMAP4.error('Incomplete FETCH metadata')
    try:
        received_at = parsedate_to_datetime(received[1].decode('ascii').replace('-', ' ', 2))
        if received_at.tzinfo is None:
            raise ValueError
    except ValueError:
        raise imaplib.IMAP4.error('Invalid INTERNALDATE') from None
    return int(size[1]), received_at


def read_mail(client, uid, size):
    status, rows = client.uid('FETCH', str(uid), f'(UID BODY.PEEK[]<0.{size}>)')
    if status != 'OK':
        raise imaplib.IMAP4.error('FETCH failed')
    parts = [row for row in rows if isinstance(row, tuple)]
    if not parts:
        raise HeldMessage('message_missing')
    fetched_uid = re.search(rb'\bUID (\d+)\b', parts[0][0])
    if len(parts) != 1 or len(parts[0][1]) != size or not fetched_uid or int(fetched_uid[1]) != uid:
        raise imaplib.IMAP4.error('Incomplete message')
    return parts[0][1]


def collect(client, config):
    # EXAMINE and BODY.PEEK keep flags, including unread status, intact.
    folder = '"' + config.folder.replace('\\', '\\\\').replace('"', '\\"') + '"'
    if client.select(folder, readonly=True)[0] != 'OK':
        raise imaplib.IMAP4.error('EXAMINE failed')
    _, values = client.response('UIDVALIDITY')
    if not values or not values[-1] or not values[-1].isdigit() or int(values[-1]) < 1:
        raise imaplib.IMAP4.error('Missing UIDVALIDITY')
    uid_validity = int(values[-1])
    with store.connection() as conn:
        owner = conn.execute('SELECT id,username FROM accounts WHERE username=? AND active=1',
                             (config.owner_username,)).fetchone()
        if not owner:
            raise HTTPException(403, '채용 메일함 담당 계정의 권한을 확인해 주세요.')
        review.authorize(owner)
        review.ensure_schema(conn)
        mailbox_key = review.digest([config.host.lower(), config.port, config.username, config.folder, owner['id']])
        cursor = conn.execute('''SELECT COALESCE(MAX(uid),0) FROM hr_recruitment_intake_mail
            WHERE mailbox_key=? AND uid_validity=?''', (mailbox_key, uid_validity)).fetchone()[0]

    status, rows = client.uid('SEARCH', None, 'UID', f'{cursor + 1}:*')
    if status != 'OK':
        raise imaplib.IMAP4.error('UID SEARCH failed')
    uids = sorted({int(uid) for row in rows if row for uid in row.split() if int(uid) > cursor})
    counts = dict(received=0, duplicate=0, held=0)
    for uid in uids[:MAX_MESSAGES_PER_POLL]:
        metadata = fetch_metadata(client, uid)
        size, received_at = metadata if metadata else (0, datetime.now(timezone.utc))
        delivery = intake.MailReceipt(mailbox_key, uid_validity, uid, owner['id'],
                                      received_at.astimezone(timezone.utc).isoformat(timespec='seconds'))
        try:
            if not metadata:
                raise HeldMessage('message_missing')
            if not 0 < size <= MAX_MESSAGE_BYTES:
                raise HeldMessage('size')
            raw = read_mail(client, uid, size)
            try:
                notice_id, revision, sender, attachments = parse_mail(raw)
            except (IndexError, TypeError, ValueError, RecursionError, MessageError):
                raise HeldMessage('files') from None
            result = intake.receive(notice_id, revision, received_at.astimezone(work.KST).date(),
                                    sender, attachments, delivery=delivery)
        except intake.RequiredAttachmentMissing:
            reason = 'no_files'
        except HTTPException as error:
            if error.status_code >= 500:
                raise
            reason = 'notice' if error.status_code in {403, 404, 409} else 'size' if error.status_code == 413 else 'files'
        except HeldMessage as error:
            reason = str(error)
        else:
            counts['duplicate' if not result or result['duplicate'] else 'received'] += 1
            continue
        with store.connection(write=True) as conn:
            intake.write_mail_receipt(conn, delivery, hold_reason=reason)
        counts['held'] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description='Collect applications from the configured recruitment inbox.')
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--interval', type=int, default=60, help='Polling interval in seconds')
    arguments = parser.parse_args()
    if arguments.interval < 10:
        parser.error('The interval must be at least 10 seconds.')
    load_dotenv(os.getenv('KLINK_ENV_FILE', str(Path(__file__).with_name('.env'))))
    config = intake.inbox_settings()
    if not config:
        parser.error('Configure the KLINK_RECRUITMENT_IMAP settings before starting the worker.')
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    context = ssl.create_default_context()
    while True:
        try:
            with imaplib.IMAP4_SSL(config.host, config.port, ssl_context=context, timeout=30) as client:
                client.login(config.username, config.password)
                counts = collect(client, config)
            if arguments.once or any(counts.values()):
                LOGGER.info('Recruitment inbox: %d received, %d duplicates, %d held.', *counts.values())
        except (imaplib.IMAP4.error, OSError, HTTPException) as error:
            # Server error replies can include addresses. Log only the type.
            LOGGER.error('Recruitment inbox poll failed (%s).', type(error).__name__)
            if arguments.once:
                return 1
        if arguments.once:
            return 0
        time.sleep(arguments.interval)


if __name__ == '__main__':
    raise SystemExit(main())
