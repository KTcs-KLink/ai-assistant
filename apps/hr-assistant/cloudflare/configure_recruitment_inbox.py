"""Prepare Gmail recruitment-only intake and a five-minute Workers schedule."""

import argparse
from contextlib import contextmanager
import imaplib
import json
from pathlib import Path
import re
import ssl

from configure_team_mail import registered_gmail, snapshot_directory


MAILBOX = "KLINK-Recruitment"
CRON = "*/5 * * * *"


def recruitment_address(sender):
    match = re.fullmatch(r"([a-z0-9][a-z0-9.]{0,62})@((?:gmail|googlemail)\.com)", sender, re.I)
    if not match:
        raise ValueError("Gmail recruitment addressing requires the configured Gmail account")
    return f"{match[1]}+klink-recruitment@{match[2]}".lower()


@contextmanager
def gmail_connection(settings):
    with imaplib.IMAP4_SSL("imap.gmail.com", 993, ssl_context=ssl.create_default_context(), timeout=20) as mailbox:
        mailbox.login(settings.sender, settings.app_password)
        yield mailbox


def configure(snapshot, project, logs):
    directory, config = snapshot_directory(snapshot)
    settings = registered_gmail(project, logs)
    recruitment_address(settings.sender)
    with gmail_connection(settings) as mailbox:
        status, rows = mailbox.list('""', MAILBOX)
        if status != "OK":
            raise RuntimeError("The dedicated Gmail label could not be checked")
        if not any(isinstance(row, bytes) and row.endswith((MAILBOX.encode(), ('"' + MAILBOX + '"').encode())) for row in rows):
            if mailbox.create(MAILBOX)[0] != "OK":
                raise RuntimeError("The dedicated Gmail label could not be created")
    config["vars"]["KLINK_RECRUITMENT_MAIL_ENABLED"] = "true"
    schedule = config.setdefault("triggers", {}).setdefault("crons", [])
    if CRON not in schedule:
        schedule.append(CRON)
    target = directory / "wrangler.json"
    temporary = directory / "wrangler.inbox-update.json"
    temporary.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    temporary.replace(target)
    return {"imap_authenticated": True, "dedicated_label_ready": True, "scheduled_minutes": 5, "messages_read": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("project", type=Path)
    parser.add_argument("live_logs", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(configure(args.snapshot, args.project, args.live_logs)))
    except (imaplib.IMAP4.error, OSError) as error:
        raise SystemExit("Unable to configure the existing Gmail connection.") from error
