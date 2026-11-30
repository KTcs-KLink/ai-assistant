"""Pinned company SSO and attendance MCP transport. Delegated tokens stay on the server."""
from dataclasses import dataclass
import hashlib
import json
import os
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import httpx
from fastapi import HTTPException
from pydantic import ValidationError

from .hr_company_attendance_contracts import Actor


PROTOCOL = '2026-07-28'
PREFIX = '/api/benefits/hr/attendance'
MAX_BODY = 2_000_000
TOOLS = frozenset({
    'attendance_whoami', 'get_attendance_bundle', 'get_overtime_report',
    'check_team_calendar', 'get_schedule_inputs', 'list_attendance_approvals',
    'submit_attendance_correction', 'submit_remote_work_request', 'submit_flexible_work_request',
    'submit_business_trip_request', 'save_schedule_draft', 'review_attendance_request',
    'list_attendance_alerts', 'list_attendance_alert_targets', 'send_alert',
    'get_periodic_attendance_report_targets', 'publish_attendance_report',
})


def https_url(value, *, origin_only=False):
    try:
        parts = urlsplit(value)
        if (parts.scheme != 'https' or not parts.hostname or parts.username or parts.password
                or parts.fragment or parts.query or origin_only and parts.path not in {'', '/'}):
            raise ValueError
        _ = parts.port
    except (TypeError, ValueError):
        raise HTTPException(503, '회사 연동의 HTTPS 설정을 확인해 주세요.') from None
    return parts


@dataclass(frozen=True)
class Config:
    resource: str
    issuer: str
    client_id: str
    public_origin: str
    tenant_id: str
    client_secret: str = ''
    writes: bool = False
    scopes: str = ''

    @property
    def callback(self):
        return self.public_origin + PREFIX + '/callback'

    @property
    def binding(self):
        material = '\0'.join((self.resource, self.issuer, self.client_id, self.public_origin, self.tenant_id))
        return hashlib.sha256(material.encode()).hexdigest()


def configuration():
    values = [os.getenv('KLINK_ATTENDANCE_' + key, '').strip() for key in
              ('MCP_URL', 'OAUTH_ISSUER', 'OAUTH_CLIENT_ID', 'PUBLIC_ORIGIN', 'TENANT_ID')]
    if not all(values):
        return None
    https_url(values[0])
    https_url(values[1])
    https_url(values[3], origin_only=True)
    values[3] = values[3].rstrip('/')
    return Config(*values, client_secret=os.getenv('KLINK_ATTENDANCE_OAUTH_CLIENT_SECRET', ''),
                  writes=os.getenv('KLINK_ATTENDANCE_ALLOW_WRITES') == '1',
                  scopes=os.getenv('KLINK_ATTENDANCE_OAUTH_SCOPES', '').strip())


def network():
    return httpx.Client(timeout=httpx.Timeout(12, connect=4), follow_redirects=False, trust_env=False)


def parse_object(content):
    data = json.loads(content)
    if not isinstance(data, dict):
        raise ValueError('JSON object required')
    return data


def raw_object(response):
    chunks, size = [], 0
    for chunk in response.iter_bytes():
        size += len(chunk)
        if size > MAX_BODY:
            raise ValueError('response too large')
        chunks.append(chunk)
    return parse_object(b''.join(chunks))


def read_rpc(response, request_id):
    content_type = response.headers.get('content-type', '').split(';')[0].strip().lower()
    if content_type == 'application/json':
        return raw_object(response)
    if content_type != 'text/event-stream':
        raise ValueError('unexpected MCP content type')
    size, lines = 0, []
    for line in response.iter_lines():
        size += len(line.encode()) + 1
        if size > MAX_BODY:
            raise ValueError('response too large')
        if line.startswith('data:'):
            lines.append(line[5:].removeprefix(' '))
        elif not line and lines:
            message = parse_object('\n'.join(lines))
            if message.get('id') == request_id:
                return message
            lines.clear()
    raise ValueError('MCP result missing')


def remote_json(method, url, **kwargs):
    with network() as client, client.stream(method, url, **kwargs) as response:
        response.raise_for_status()
        return raw_object(response)


def metadata(config):
    resource = https_url(config.resource)
    issuer = https_url(config.issuer)
    resource_base = f'{resource.scheme}://{resource.netloc}'
    issuer_base = f'{issuer.scheme}://{issuer.netloc}'
    try:
        resource_metadata = remote_json('GET', resource_base + '/.well-known/oauth-protected-resource' + resource.path.rstrip('/'))
        if (resource_metadata.get('resource') != config.resource
                or config.issuer not in resource_metadata.get('authorization_servers', [])):
            raise ValueError('untrusted authorization server')
        try:
            server = remote_json('GET', issuer_base + '/.well-known/oauth-authorization-server' + issuer.path.rstrip('/'))
        except httpx.HTTPStatusError as error:
            if error.response.status_code not in {404, 405}:
                raise
            server = remote_json('GET', config.issuer.rstrip('/') + '/.well-known/openid-configuration')
        if server.get('issuer') != config.issuer or 'S256' not in server.get('code_challenge_methods_supported', []):
            raise ValueError('issuer or PKCE mismatch')
        for key in ('authorization_endpoint', 'token_endpoint'):
            endpoint = https_url(server.get(key, ''))
            if endpoint.netloc != issuer.netloc:
                raise ValueError('untrusted issuer endpoint origin')
        return server
    except (ValueError, TypeError, httpx.HTTPError):
        raise HTTPException(503, '회사 SSO의 승인 서버 정보와 PKCE 지원을 확인해 주세요.') from None


def login_url(config, server, state, challenge):
    params = dict(client_id=config.client_id, response_type='code', redirect_uri=config.callback,
                  state=state, code_challenge=challenge, code_challenge_method='S256',
                  resource=config.resource)
    if config.scopes:
        params['scope'] = config.scopes
    return server['authorization_endpoint'] + '?' + urlencode(params)


def exchange(config, endpoint, code, verifier):
    form = dict(grant_type='authorization_code', client_id=config.client_id, code=code,
                code_verifier=verifier, redirect_uri=config.callback, resource=config.resource)
    try:
        options = {'auth': (config.client_id, config.client_secret)} if config.client_secret else {}
        result = remote_json('POST', endpoint, data=form, **options)
        token, expiry = result.get('access_token'), result.get('expires_in')
        if (not isinstance(token, str) or not 12 <= len(token) <= 8192 or any(char.isspace() for char in token)
                or str(result.get('token_type', '')).lower() != 'bearer'
                or type(expiry) is not int or expiry < 1):
            raise ValueError('invalid grant')
        return token, min(expiry, 3600)
    except (ValueError, httpx.HTTPError):
        raise HTTPException(401, '회사 계정 인증을 다시 진행해 주세요.') from None


def rpc(config, token, name, arguments):
    if name not in TOOLS:
        raise ValueError('unregistered company attendance tool')
    request_id = uuid4().hex
    payload = {'jsonrpc': '2.0', 'id': request_id, 'method': 'tools/call',
               'params': {'name': name, 'arguments': arguments, '_meta': {
                   'io.modelcontextprotocol/protocolVersion': PROTOCOL,
                   'io.modelcontextprotocol/clientInfo': {'name': 'KLINK-Attendance', 'version': '1.0'},
                   'io.modelcontextprotocol/clientCapabilities': {},
               }}}
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/json, text/event-stream',
               'MCP-Protocol-Version': PROTOCOL, 'Mcp-Method': 'tools/call', 'Mcp-Name': name}
    try:
        with network() as client, client.stream('POST', config.resource, json=payload, headers=headers) as response:
            if response.status_code in {401, 403, 409}:
                raise HTTPException(response.status_code, '회사 시스템에서 이 요청의 권한 또는 상태를 확인해 주세요.')
            response.raise_for_status()
            envelope = read_rpc(response, request_id)
        result = envelope.get('result')
        if (envelope.get('jsonrpc') != '2.0' or envelope.get('id') != request_id or 'error' in envelope
                or not isinstance(result, dict) or result.get('isError') or result.get('resultType') == 'input_required'
                or not isinstance(result.get('structuredContent'), dict)):
            raise ValueError('invalid structured MCP result')
        return result['structuredContent']
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, '회사 근태·결재 도구의 연결 또는 응답을 확인해 주세요.') from None


def validated(model, result):
    try:
        return model.model_validate(result)
    except ValidationError:
        raise HTTPException(502, '회사 시스템 응답이 근태 연결 계약과 일치하는지 확인해 주세요.') from None


def identity(config, access_token):
    actor = validated(Actor, rpc(config, access_token, 'attendance_whoami', {}))
    if actor.tenant_id != config.tenant_id:
        raise HTTPException(403, '이 회사의 근태 접근 권한을 확인해 주세요.')
    return actor
