"""Invite gate for the isolated HR demo. Absent from the regular local service."""
from __future__ import annotations

import json
from pathlib import Path
import secrets
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

INVITE_COOKIE = '__Host-klink-hr-demo'
ENTRY = '/demo-access'
SESSION_AGE = 3600
CONTROL_PATHS = {
    '/api/control/session', '/api/control/session/demo', '/api/control/health',
    '/api/control/unified-status',
}
CONTROL_PREFIXES = (
    '/api/control/admin/work-approvals', '/api/control/admin/recruitment-approvals',
    '/api/control/business', '/api/control/document-reviews', '/api/control/cases',
)


def invite_page(message='', status=200):
    feedback = f'<p role="alert">{message}</p>' if message else ''
    return HTMLResponse(f'''<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>K:LINK 인사 시연</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f5f5f6;color:#18191b;font:16px system-ui,sans-serif;min-height:100vh;display:grid;place-items:center;padding:24px}}
main{{width:min(100%,410px);padding:32px;border:1px solid #dedee1;border-radius:16px;background:#fff}}
h1{{font-size:25px;margin:0 0 12px}}p{{margin:0 0 24px;color:#52535b;line-height:1.6}}
label{{display:block;font-weight:600;margin-bottom:8px}}input,button{{display:block;width:100%;font:inherit;padding:12px;border-radius:8px}}
input{{border:1px solid #babac0}}button{{margin-top:12px;background:#c91425;color:white;border:0;font-weight:600;cursor:pointer}}
[role=alert]{{color:#a41121;margin-bottom:14px}}
</style></head><body><main><h1>K:LINK 인사 시연</h1>
<p>시연용 접속 코드를 입력해 주세요. 참여자와 공유하는 시연 환경이므로 실제 개인정보를 입력하지 마세요.</p>
{feedback}<form method="post" action="{ENTRY}"><label for="code">접속 코드</label>
<input id="code" name="code" type="password" required maxlength="128" autofocus autocomplete="current-password">
<button type="submit">시연 시작</button></form></main></body></html>''', status_code=status,
        headers={'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'"})


def protected(response):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Robots-Tag'] = 'noindex, nofollow'
    response.headers['Referrer-Policy'] = 'same-origin'
    return response


def install(app, origin, local_origin, upstream, personal_directory):
    credential_path = Path(personal_directory) / 'demo-access.json'
    accounts = json.loads(credential_path.read_text(encoding='utf-8'))
    code = next(row['password'] for row in accounts if row['username'] == 'hr.a')
    token = secrets.token_urlsafe(32)
    host = urlsplit(origin).netloc
    local_host = urlsplit(local_origin).netloc

    async def start_session(request):
        length = request.headers.get('content-length', '')
        if not length.isascii() or not length.isdecimal() or int(length) > 512:
            return invite_page('접속 코드 길이를 확인해 주세요.', 400)
        if request.headers.get('content-type') != 'application/x-www-form-urlencoded':
            return invite_page('접속 코드를 화면에서 입력해 주세요.', 400)
        try:
            supplied = parse_qs((await request.body()).decode('ascii'), max_num_fields=1).get('code', [''])[0]
        except (UnicodeError, ValueError):
            return invite_page('접속 코드를 확인해 주세요.', 400)
        if not secrets.compare_digest(supplied.encode(), code.encode()):
            return invite_page('접속 코드를 확인해 주세요.', 401)
        try:
            async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
                login = await client.post(upstream + '/api/benefits/session/personal-login',
                    headers={'Origin': upstream},
                    json={'username': 'hr.a', 'password': code})
            cookies = login.headers.get_list('set-cookie')
            if login.status_code == 429:
                return invite_page('잠시 후 다시 시도해 주세요.', 429)
            if login.status_code != 200 or not cookies:
                return invite_page('시연 계정에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.', 503)
        except httpx.HTTPError:
            return invite_page('시연 서비스에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.', 503)
        response = RedirectResponse('/hr/assistant', status_code=303)
        for cookie in cookies:
            response.headers.append('set-cookie', cookie)
        response.set_cookie(INVITE_COOKIE, token, max_age=SESSION_AGE, secure=True, httponly=True, samesite='strict', path='/')
        return response

    @app.middleware('http')
    async def share_boundary(request: Request, call_next):
        request_host = request.headers.get('host', '').lower()
        path = request.url.path
        method = request.method
        if request_host == local_host and path == '/api/unified/health' and method == 'GET' and 'cf-ray' not in request.headers:
            return await call_next(request)
        if request_host != host:
            return protected(JSONResponse({'detail': '허용된 시연 주소가 아닙니다.'}, status_code=403))
        if method not in {'GET', 'HEAD', 'OPTIONS'} and request.headers.get('origin') != origin:
            return protected(JSONResponse({'detail': '시연 화면에서 다시 요청해 주세요.'}, status_code=403))
        if path == ENTRY:
            if method == 'GET':
                return protected(invite_page())
            if method == 'POST':
                return protected(await start_session(request))
            return protected(JSONResponse({'detail': '지원하지 않는 요청입니다.'}, status_code=405))
        if not secrets.compare_digest(request.cookies.get(INVITE_COOKIE, '').encode(), token.encode()):
            if method == 'GET' and not path.startswith('/api/'):
                return protected(RedirectResponse(ENTRY, status_code=303))
            return protected(JSONResponse({'detail': '접속 코드를 입력해 주세요.'}, status_code=401))
        if path == '/api/benefits/session/login' or not (
            path in {'/', '/hr', '/careers', '/favicon.svg'} or path in CONTROL_PATHS or
            path.startswith(('/hr/', '/careers/', '/assets/', '/fonts/', '/notices/pdf-runtime/', '/api/benefits/', '/api/calculators/')) or
            any(path == prefix or path.startswith(prefix + '/') for prefix in CONTROL_PREFIXES)
        ):
            return protected(JSONResponse({'detail': '공유 시연에서 지원하지 않는 주소입니다.'}, status_code=404))
        request.state.share_access = True
        response = await call_next(request)
        if path == '/api/benefits/session' and method == 'DELETE' and response.status_code == 204:
            response.delete_cookie(INVITE_COOKIE, secure=True, httponly=True, samesite='strict', path='/')
        return protected(response)
