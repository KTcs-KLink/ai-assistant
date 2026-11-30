"""Delegated Teams delivery to a verified existing one-to-one chat. Never auto-retry a POST."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from urllib.parse import quote

import httpx


GRAPH = 'https://graph.microsoft.com/v1.0'
CONNECTION_FILE = Path(__file__).resolve().parents[1]/'.demo-logs/teams-connection.json'
ADDRESS = re.compile(r'[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}\Z')


class NotSubmitted(Exception):
    """No message was accepted by Teams."""


class DeliveryUnknown(Exception):
    """Teams may have accepted the message; another POST is forbidden."""


def address(value):
    return isinstance(value, str) and len(value) <= 254 and bool(ADDRESS.fullmatch(value))


@dataclass(frozen=True, repr=False)
class Configuration:
    mode: str
    sender: str
    token: str
    accounts: frozenset[str]
    enabled: bool


@dataclass(frozen=True)
class Receipt:
    status: str
    message_id: str | None = None


def configuration():
    mode = os.getenv('KLINK_TEAMS_MODE', 'disabled')
    expected_account = ''
    if mode != 'demo':
        try:
            data = json.loads(CONNECTION_FILE.read_text(encoding='utf-8'))
            if isinstance(data, dict) and data.get('schema') == 'klink-teams-connection-v1' and address(data.get('expected_account')):
                expected_account = data['expected_account']
        except (OSError, ValueError, TypeError):
            pass
    return Configuration(mode, os.getenv('KLINK_TEAMS_ACCOUNT', 'demo@klink.invalid' if mode == 'demo' else expected_account),
        os.getenv('KLINK_TEAMS_ACCESS_TOKEN', ''),
        frozenset(name.strip() for name in os.getenv('KLINK_TEAMS_AUTHORIZED_ACCOUNTS', '').split(',') if name.strip()),
        os.getenv('KLINK_TEAMS_ENABLED') == '1')


def availability(identity, config=None):
    config = config or configuration()
    issues = []
    if config.mode == 'demo':
        if not address(config.sender):
            issues.append('시연 발신 계정을 확인해 주세요.')
    elif config.mode == 'graph':
        if not config.enabled or not config.token:
            issues.append('업무 계정의 Teams 전송 연결이 필요해요.')
        if identity['username'] not in config.accounts:
            issues.append('이 로그인 계정에는 해당 Teams 계정의 전송 권한이 등록되지 않았어요.')
        if not address(config.sender) or config.sender.endswith(('.invalid', '.test')):
            issues.append('연결할 실제 Teams 업무 계정을 확인해 주세요.')
    else:
        issues.append('Teams가 아직 연결되지 않았어요. 문의 초안을 먼저 확인할 수 있어요.')
    return dict(mode=config.mode if config.mode in {'demo', 'graph'} else 'disabled', channel='teams',
                sender=config.sender if address(config.sender) else None, ready=not issues, issues=issues)


def client(config):
    return httpx.Client(base_url=GRAPH, headers={'Authorization':'Bearer '+config.token},
                        trust_env=False, timeout=20, follow_redirects=False)


def bind(config, snapshot):
    if config.mode == 'demo':
        return dict(sender_user_id='demo', recipient_user_id=snapshot['recipient_user_id'])
    if config.mode != 'graph' or not config.enabled:
        raise NotSubmitted()
    try:
        chat_id = quote(snapshot['chat_id'], safe='')
        with client(config) as connection:
            me = connection.get('/me', params={'$select':'id,userPrincipalName,mail'}).raise_for_status().json()
            chat = connection.get('/chats/'+chat_id, params={'$select':'id,chatType'}).raise_for_status().json()
            members = connection.get('/chats/'+chat_id+'/members').raise_for_status().json()
        people = members['value']
        sender_accounts = {(me.get(key) or '').casefold() for key in ('userPrincipalName', 'mail')}
        targets = {person['userId'].casefold(): person for person in people}
        if (config.sender.casefold() not in sender_accounts or chat['chatType'] != 'oneOnOne'
                or members.get('@odata.nextLink') or len(people) != 2 or len(targets) != 2
                or set(targets) != {me['id'].casefold(), snapshot['recipient_user_id'].casefold()}):
            raise ValueError()
        recipient = targets[snapshot['recipient_user_id'].casefold()]
        if (recipient.get('email') or '').casefold() != snapshot['recipient'].casefold():
            raise ValueError()
        return dict(sender_user_id=me['id'], recipient_user_id=recipient['userId'])
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise NotSubmitted() from None


def deliver(config, snapshot, request_id):
    if config.mode == 'demo':
        return Receipt('demo_sent')
    if config.mode != 'graph' or not config.enabled:
        raise NotSubmitted()
    try:
        with client(config) as connection:
            response = connection.post('/chats/'+quote(snapshot['chat_id'], safe='')+'/messages',
                headers={'client-request-id':request_id},
                json={'body':{'contentType':'text', 'content':snapshot['subject']+'\n\n'+snapshot['body']}})
    except httpx.TransportError:
        raise DeliveryUnknown() from None
    if response.status_code in {400, 401, 403, 404, 405, 409, 413, 422, 429}:
        raise NotSubmitted()
    try:
        data = response.json()
        if response.status_code != 201 or not isinstance(data, dict) or not isinstance(data.get('id'), str) or not data['id']:
            raise ValueError()
    except ValueError:
        raise DeliveryUnknown() from None
    return Receipt('sent', data['id'])
