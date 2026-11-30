from __future__ import annotations

import ctypes
import logging
import os
import re
import smtplib
import ssl
from contextlib import closing
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import quote, urlsplit
from uuid import UUID

import httpx
from dotenv import dotenv_values


CHANNELS = ("mail", "teams")
ENV_PREFIX = "KLINK_ONBOARDING_"
GMAIL_SMTP_HOST = "smtp.gmail.com"
GMAIL_SMTP_PORT = 465


@dataclass(frozen=True)
class Settings:
    mode: Literal["preview", "live"] = "preview"
    tenant_id: str = ""
    client_id: str = ""
    client_secret: str = field(default="", repr=False)
    sender: str = ""
    recipients: tuple[str, ...] = ()
    teams_url: str = field(default="", repr=False)
    staff_welcome_accounts: tuple[str, ...] = ()
    welcome_provider: Literal["graph", "gmail"] = "graph"
    gmail_sender: str = ""
    gmail_app_password: str = field(default="", repr=False)
    access_code_sha256: str = field(default="", repr=False)

    @property
    def graph_ready(self) -> bool:
        return bool(self.tenant_id and self.client_id and self.client_secret and self.sender)

    @property
    def welcome_sender(self) -> str:
        return self.gmail_sender if self.welcome_provider == "gmail" else self.sender

    @property
    def welcome_ready(self) -> bool:
        if self.welcome_provider == "gmail":
            return bool(self.gmail_sender and self.gmail_app_password)
        return self.graph_ready

    def configured(self, channel: str) -> bool:
        if channel == "mail":
            return self.graph_ready and bool(self.recipients)
        return bool(self.teams_url)


def _uuid(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError:
        return ""


def _workflow_host(host: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9.-]+", host) and host.endswith((".logic.azure.com", ".api.powerplatform.com")))


def _hide_workflow_url(record: logging.LogRecord) -> bool:
    # HTTPX's INFO request log includes the full URL and its signing token.
    return not isinstance(record.args, tuple) or not any(
        isinstance(arg, httpx.URL) and _workflow_host(arg.host) for arg in record.args)


logging.getLogger("httpx").addFilter(_hide_workflow_url)


def _verified_workflow_url(value: str) -> str:
    try:
        url = urlsplit(value)
        valid = url.scheme == "https" and _workflow_host(url.hostname or "") and url.port in (None, 443)
        return value if valid and not (url.username or url.password or url.fragment) and url.path else ""
    except ValueError:
        return ""


def is_mailbox(value: str) -> bool:
    if len(value) > 254 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", value):
        return False
    local, domain = value.split("@")
    return (len(local) <= 64 and not (local.startswith(".") or local.endswith(".") or ".." in local)
            and all(label and len(label) <= 63 and not (label.startswith("-") or label.endswith("-"))
                    for label in domain.split(".")))


def _settings_file(name: str) -> dict:
    path = os.getenv(name)
    return dotenv_values(Path(path)) if path and Path(path).is_file() else {}


def _windows_app_password(path: str) -> str:
    if not path or os.name != "nt":
        return ""
    class DataBlob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    try:
        encrypted = bytes.fromhex(Path(path).read_text(encoding="ascii"))
    except (OSError, ValueError):
        return ""
    buffer = ctypes.create_string_buffer(encrypted)
    source = DataBlob(len(encrypted), ctypes.addressof(buffer))
    plaintext = DataBlob()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(plaintext)):
        return ""
    try:
        return ctypes.string_at(plaintext.data, plaintext.size).decode("utf-16-le")
    except UnicodeError:
        return ""
    finally:
        ctypes.memset(plaintext.data, 0, plaintext.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(plaintext.data))


def gmail_app_password(value: str) -> str:
    normalized = value.replace(" ", "")
    return normalized if re.fullmatch(r"[A-Za-z0-9]{16}", normalized) else ""


def load_settings() -> Settings:
    values = _settings_file("KLINK_ENV_FILE") | _settings_file("KLINK_ONBOARDING_ENV_FILE")

    def setting(key: str) -> str:
        name = ENV_PREFIX + key
        return (os.getenv(name, values.get(name) or "")).strip()

    sender = setting("GRAPH_SENDER")
    recipients = tuple(dict.fromkeys(item.strip() for item in setting("GRAPH_RECIPIENTS").split(",") if item.strip()))
    provider = "gmail" if setting("WELCOME_PROVIDER") == "gmail" else "graph"
    gmail_sender = setting("GMAIL_SENDER")
    gmail_secret = ""
    if provider == "gmail" and is_mailbox(gmail_sender):
        gmail_secret = setting("GMAIL_APP_PASSWORD") or _windows_app_password(setting("GMAIL_APP_PASSWORD_FILE"))
    access_code_hash = setting("ACCESS_SHA256")
    return Settings(
        mode="live" if setting("DELIVERY") == "live" else "preview",
        tenant_id=_uuid(setting("GRAPH_TENANT_ID")), client_id=_uuid(setting("GRAPH_CLIENT_ID")),
        client_secret=setting("GRAPH_CLIENT_SECRET"), sender=sender if is_mailbox(sender) else "",
        recipients=recipients if len(recipients) <= 50 and all(map(is_mailbox, recipients)) else (),
        teams_url=_verified_workflow_url(setting("TEAMS_WORKFLOW_URL")),
        staff_welcome_accounts=tuple(account.strip() for account in setting("STAFF_WELCOME_ACCOUNTS").split(",")
                                     if re.fullmatch(r"[a-z0-9_.-]{1,64}", account.strip())),
        welcome_provider=provider, gmail_sender=gmail_sender if is_mailbox(gmail_sender) else "",
        gmail_app_password=gmail_app_password(gmail_secret),
        access_code_sha256=access_code_hash if re.fullmatch(r"[0-9a-f]{64}", access_code_hash) else "",
    )


@dataclass(frozen=True)
class Digest:
    subject: str
    body: str
    count: int
    start_dates: str


@dataclass(frozen=True)
class WelcomeMail:
    recipient: str
    subject: str
    body: str


@dataclass(frozen=True)
class Outcome:
    state: Literal["accepted", "retry", "failed", "uncertain"]
    reason: str = ""
    retry_after: float = 0


def _response_failure(response: httpx.Response, *, token_request: bool = False) -> Outcome:
    status = response.status_code
    if status == 429:
        retry_after = response.headers.get("Retry-After", "")
        seconds = int(retry_after) if retry_after.isascii() and retry_after.isdecimal() and len(retry_after) <= 9 else 0
        return Outcome("retry", "throttled", seconds)
    if status >= 500 or status == 408:
        return Outcome("retry" if token_request else "uncertain", "provider_unavailable")
    return Outcome("failed", "provider_rejected")


def _mail(client: httpx.Client, settings: Settings, subject: str, body: str, recipients: tuple[str, ...]) -> Outcome:
    try:
        token_response = client.post(
            f"https://login.microsoftonline.com/{settings.tenant_id}/oauth2/v2.0/token",
            data={"client_id": settings.client_id, "client_secret": settings.client_secret,
                  "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"},
        )
    except httpx.RequestError:
        return Outcome("retry", "token_unavailable")
    if not token_response.is_success:
        return _response_failure(token_response, token_request=True)
    try:
        token = token_response.json().get("access_token")
    except (AttributeError, ValueError):
        return Outcome("failed", "invalid_token_response")
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]+", token):
        return Outcome("failed", "invalid_token_response")

    response = client.post(
        f"https://graph.microsoft.com/v1.0/users/{quote(settings.sender, safe='')}/sendMail",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": {"subject": subject, "body": {"contentType": "Text", "content": body},
                          "toRecipients": [{"emailAddress": {"address": address}} for address in recipients]},
              "saveToSentItems": True},
    )
    return Outcome("accepted") if response.status_code == 202 else _response_failure(response)


def _teams(client: httpx.Client, settings: Settings, digest: Digest) -> Outcome:
    content = {
        "type": "AdaptiveCard", "version": "1.2",
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "body": [
            {"type": "TextBlock", "text": digest.subject, "weight": "Bolder", "wrap": True},
            {"type": "TextBlock", "text": f"입사 예정일 {digest.start_dates}\n\n상세 목록은 K:LINK 관리자 화면에서 확인해 주세요.",
             "wrap": True},
        ],
    }
    response = client.post(settings.teams_url, json={"type": "message", "attachments": [{
        "contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None, "content": content,
    }]})
    return Outcome("accepted") if response.is_success else _response_failure(response)


def _request(operation: Callable[[httpx.Client], Outcome], transport: httpx.BaseTransport | None) -> Outcome:
    with httpx.Client(transport=transport, timeout=10, follow_redirects=False, trust_env=False) as client:
        try:
            return operation(client)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            return Outcome("retry", "connection_unavailable")
        except httpx.RequestError:
            return Outcome("uncertain", "response_unconfirmed")


def deliver(settings: Settings, channel: str, digest: Digest, *, transport: httpx.BaseTransport | None = None) -> Outcome:
    if channel == "mail":
        return _request(lambda client: _mail(client, settings, digest.subject, digest.body, settings.recipients), transport)
    return _request(lambda client: _teams(client, settings, digest), transport)


def _gmail_connection():
    return smtplib.SMTP_SSL(GMAIL_SMTP_HOST, GMAIL_SMTP_PORT, timeout=10, context=ssl.create_default_context())


def gmail_login_ready(sender: str, password: str) -> bool:
    if not is_mailbox(sender) or not gmail_app_password(password):
        return False
    try:
        with closing(_gmail_connection()) as smtp:
            smtp.login(sender, gmail_app_password(password))
        return True
    except OSError:
        return False


def _smtp_rejection(code: int, reason: str) -> Outcome:
    return Outcome("retry" if 400 <= code < 500 else "failed", reason)


def _gmail_welcome(settings: Settings, welcome: WelcomeMail) -> Outcome:
    message = EmailMessage()
    message["From"] = settings.gmail_sender
    message["To"] = welcome.recipient
    message["Subject"] = welcome.subject
    message.set_content(welcome.body)
    try:
        smtp = _gmail_connection()
    except OSError:
        return Outcome("retry", "connection_unavailable")
    with closing(smtp):
        try:
            smtp.login(settings.gmail_sender, settings.gmail_app_password)
        except smtplib.SMTPResponseException as error:
            return _smtp_rejection(error.smtp_code, "gmail_auth_rejected")
        except OSError:
            return Outcome("retry", "connection_unavailable")
        try:
            smtp.send_message(message, from_addr=settings.gmail_sender, to_addrs=[welcome.recipient])
        except smtplib.SMTPRecipientsRefused as error:
            return _smtp_rejection(error.recipients[welcome.recipient][0], "recipient_rejected")
        except (smtplib.SMTPSenderRefused, smtplib.SMTPDataError) as error:
            return _smtp_rejection(error.smtp_code, "provider_rejected")
        except OSError:
            return Outcome("uncertain", "response_unconfirmed")
    return Outcome("accepted")


def deliver_welcome(settings: Settings, message: WelcomeMail, *, transport: httpx.BaseTransport | None = None) -> Outcome:
    if settings.welcome_provider == "gmail":
        return _gmail_welcome(settings, message)
    return _request(lambda client: _mail(client, settings, message.subject, message.body, (message.recipient,)), transport)
