"""Resolve portal users for the local workflow and approval APIs."""
import hashlib
import httpx
from fastapi import HTTPException

from server.benefits_api import COOKIE
from server.hr_data_policy import demo_reviewer, personal_login_accounts, personal_login_allowed, require_hr_staff
from .business_catalog import ACCOUNT_ROLES, ACTORS


async def identify(request, upstream):
    token = request.cookies.get(COOKIE)
    if not token:
        return
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=5, cookies={COOKIE:token}) as client:
            response = await client.get(upstream+'/api/benefits/session')
    except httpx.HTTPError:
        raise HTTPException(503, '직원 로그인 상태를 확인하지 못했습니다.') from None
    if response.status_code == 401:
        return
    if response.status_code != 200:
        raise HTTPException(503, '직원 로그인 상태를 확인하지 못했습니다.')
    session = response.json()
    if session.get('identity_provider') == 'LOCAL_PERSONAL_DEMO' and session.get('data_scope') == 'SELF':
        request.state.employee_account = session['account_id']
        request.state.employee_login = hashlib.sha256(token.encode()).hexdigest()


def account(request):
    username = getattr(request.state, 'employee_account', None)
    if not username:
        raise HTTPException(401, '직원 계정으로 로그인해 주세요.')
    return username


def staff_account(request):
    username = account(request)
    require_hr_staff(username)
    return username


def business_roles(username):
    if not personal_login_allowed(username):
        return ()
    if personal_login_accounts() and demo_reviewer(username):
        return tuple(ACTORS)
    return ACCOUNT_ROLES.get(username, ())
