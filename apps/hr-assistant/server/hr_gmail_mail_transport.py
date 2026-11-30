"""Send an individually approved department inquiry through Gmail."""
from dataclasses import dataclass, field
import os
from pathlib import Path

from dotenv import dotenv_values

from operations import onboarding_delivery as onboarding
from . import hr_recruitment_supplement_email as smtp


CHANNEL = 'gmail_email'
ENV_FILE = 'KLINK_GMAIL_OUTREACH_ENV_FILE'
ENV_PREFIX = 'KLINK_GMAIL_OUTREACH_'


class NotSubmitted(Exception):
    """The relay did not accept the inquiry."""


class DeliveryUnknown(Exception):
    """The relay may have accepted the inquiry."""


@dataclass(frozen=True)
class Configuration:
    mode: str
    sender: str
    app_password: str = field(repr=False)
    accounts: frozenset[str]
    directory: str


@dataclass(frozen=True)
class Receipt:
    status: str
    message_id: str | None = None


def address(value):
    if not isinstance(value, str) or value != value.strip():
        return False
    try:
        smtp.mailbox(value)
    except ValueError:
        return False
    return True


def configuration():
    values = {}
    for key in ('KLINK_ENV_FILE', ENV_FILE):
        path = os.getenv(key)
        if path:
            try:
                if Path(path).is_file():
                    values.update(dotenv_values(path, interpolate=False))
            except (OSError, UnicodeError):
                return Configuration('disabled', '', '', frozenset(), '')

    def setting(key, default=''):
        name = ENV_PREFIX + key
        return (os.getenv(name) if name in os.environ else values.get(name) or default).strip()

    mode = setting('MODE', 'disabled')
    if mode not in {'demo', 'smtp'}:
        mode = 'disabled'
    sender = setting('SENDER', 'requester@klink.invalid') if mode == 'demo' else ''
    password = ''
    if mode == 'smtp':
        try:
            settings = onboarding.load_settings()
        except (OSError, UnicodeError):
            return Configuration(mode, '', '', frozenset(), '')
        if settings.welcome_provider == 'gmail' and address(settings.gmail_sender):
            sender, password = settings.gmail_sender, settings.gmail_app_password
    return Configuration(mode, sender, password,
                         frozenset(account.strip() for account in setting('AUTHORIZED_ACCOUNTS').split(',') if account.strip()),
                         setting('DIRECTORY'))


def availability(identity, config=None):
    config = config or configuration()
    issues = []
    if config.mode == 'demo':
        if not address(config.sender):
            issues.append('시연 발신 주소를 확인해 주세요.')
    elif config.mode == 'smtp':
        if not address(config.sender) or not config.app_password:
            issues.append('8890에 등록된 Gmail 발신 계정과 앱 비밀번호를 확인해 주세요.')
        if identity['username'] not in config.accounts:
            issues.append('이 계정의 Gmail 발송 권한이 등록되지 않았어요.')
    else:
        issues.append('Gmail 발송 설정을 확인해 주세요. 문의 초안을 먼저 확인할 수 있어요.')
    return dict(mode=config.mode, channel=CHANNEL, sender=config.sender if address(config.sender) else None,
                ready=not issues, issues=issues)


def deliver(config, snapshot, request_id):
    if snapshot.get('channel') != CHANNEL or snapshot.get('sender') != config.sender:
        raise NotSubmitted()
    if config.mode == 'demo':
        return Receipt('demo_sent')
    recipient = snapshot.get('recipient')
    if (config.mode != 'smtp' or not address(config.sender) or not config.app_password
            or not address(recipient) or recipient.casefold().endswith(('.invalid', '.test'))):
        raise NotSubmitted()
    relay = smtp.SmtpSettings(onboarding.GMAIL_SMTP_HOST, onboarding.GMAIL_SMTP_PORT, 'ssl',
                              config.sender, config.sender, config.sender, config.app_password)
    message_id = f'<{request_id}@{config.sender.rsplit("@", 1)[1]}>'
    status = smtp.send(relay, recipient, message_id, snapshot)
    if status == 'accepted':
        return Receipt('sent', message_id)
    if status == 'failed':
        raise NotSubmitted()
    raise DeliveryUnknown()
