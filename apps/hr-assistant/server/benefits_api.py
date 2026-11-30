"""Isolated employee-benefit BFF. Production identities cannot enter the legacy shared chat."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from threading import RLock
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

try:
    from . import hr_runtime, hr_conversation
except ImportError:
    import hr_runtime, hr_conversation

try:
    from .benefit_rules import BenefitProfile
    from . import local_evidence, benefit_explanation, supabase_bridge as supabase
except ImportError:
    from benefit_rules import BenefitProfile
    import local_evidence
    import benefit_explanation
    import supabase_bridge as supabase

from . import hr_data_policy

router = APIRouter(prefix="/api/benefits", tags=["benefits"])
_NAMESPACE = os.getenv('KLINK_SESSION_NAMESPACE', '')
if _NAMESPACE and (not _NAMESPACE.isascii() or not _NAMESPACE.replace('_','').isalnum() or len(_NAMESPACE)>32):
    raise ValueError('INVALID_SESSION_NAMESPACE')
COOKIE = ('klink_'+_NAMESPACE+'_benefits_session') if _NAMESPACE else "klink_hr561_benefits_session" if os.getenv('KLINK_HR_LIVE_561') == '1' else "klink_benefits_session"
SESSIONS: dict[str, dict] = {}
LOCK = RLock()


def _discard_session(key):
    with LOCK:
        session = SESSIONS.pop(key, None)
        owner = None
        if session is not None:
            session["_invalidated"] = True
            owner = session.pop("hr_conversation_owner", None)
    if owner is not None:
        hr_conversation.STORE.delete_owner(owner)
    return session


def purge_expired_sessions():
    with LOCK:
        expired = [k for k, v in SESSIONS.items() if v["expires"] <= time.time()]
    for key in expired:
        _discard_session(key)


def _cookie(response, token):
    response.headers["Cache-Control"] = "no-store"
    path = "/api/benefits" if hr_data_policy.reference_only() else "/api"
    if path == "/api":
        response.delete_cookie(COOKIE, path="/api/benefits")
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=os.getenv("KLINK_SECURE_COOKIE") == "true", max_age=3600, path=path)


def _create_session(response: Response, **attributes):
    token = secrets.token_urlsafe(36)
    purge_expired_sessions()
    with LOCK:
        if len(SESSIONS) >= 1000:
            raise HTTPException(503, "현재 접속자가 많아요. 잠시 후 다시 시도해 주세요.")
        session = dict(profile=BenefitProfile(), saved=set(), prepared=set(), explanations={}, explaining=set(),
                       chat_history_key=secrets.token_hex(32), expires=time.time() + 3600, **attributes)
        SESSIONS[hashlib.sha256(token.encode()).hexdigest()] = session
    _cookie(response, token)
    return session


def session_record(request: Request):
    key = hashlib.sha256(request.cookies.get(COOKIE, "").encode()).hexdigest()
    with LOCK:
        session = SESSIONS.get(key)
    if not session or session["expires"] <= time.time():
        _discard_session(key)
        return key, None
    return key, session


def has_welfare_company_session(request: Request):
    _, session = session_record(request)
    return bool(session and session['mode'] == 'supabase' and session.get('company_welfare'))


def current(request: Request):
    key, session = session_record(request)
    if not session:
        raise HTTPException(401, "혜택 화면에 다시 로그인해 주세요.")
    if session['mode'] == 'supabase' and session.get('company_welfare'):
        from . import hr_welfare_company
        if not hr_data_policy.welfare_company_request(request.url.path.rstrip('/'), request.method):
            raise HTTPException(403, '회사 복지의 본인 조회와 신청서 안내만 사용할 수 있어요.')
        try:
            if not hr_welfare_company.connection()['employee_login_enabled']:
                raise supabase.IntegrationUnavailable()
            token, uid = session['access_token'], session['uid']
            if (supabase.identity(token, welfare_read=True) != uid
                    or not supabase.employee_authorized(token, uid, welfare_read=True)):
                raise supabase.IntegrationUnavailable()
        except supabase.IntegrationUnavailable:
            _discard_session(key)
            raise HTTPException(401, "직원 계정 인증을 다시 진행해 주세요.") from None
        return session
    local_employee = not hr_data_policy.reference_only() and session['mode'] == 'demo' and session.get('personal_identity')
    if session['mode'] != 'reference' and not local_employee:
        _discard_session(key)
        raise HTTPException(401, '가상 접속을 종료했습니다. 한전 자료 이용을 다시 시작해 주세요.')
    if session.get('personal_identity'):
        from . import hr_identity
        hr_identity.principal(session)
    return session


def public_session(session):
    identity=session.get('personal_identity')
    return dict(mode=session["mode"], name="한전 원문·청크" if session["mode"] == "reference" else (identity['username'] if identity else "자료 조회 접속" if session["mode"] == "demo" else "로그인한 직원"), expires_in=3600,
                chat_history_key=session["chat_history_key"], chat_history_expires_at=session["expires"],
                identity_provider='LOCAL_PERSONAL_DEMO' if identity else None,
                account_id=identity['username'] if identity else None,
                portal_role=hr_data_policy.portal_role(identity['username'] if identity else None),
                data_scope='SELF' if identity else 'NONE', data_scenario=identity['scenario'] if identity else None,
                company_welfare=session.get('company_welfare') is True,
                company_session_key=session.get("company_session_key"),
                production_eligibility_verified=False)


def staff_identity(session=Depends(current)):
    from . import hr_identity
    identity = hr_identity.principal(session)
    hr_data_policy.require_hr_staff(identity['username'])
    return identity


@router.get("/config")
def config():
    policy = hr_data_policy.public()
    return dict(demo_enabled=policy['demo_login_enabled'], catalog="collected_reference_documents", data_mode=policy['mode'],
                production_eligibility_verified=False, supabase={"status":"HOLD"},
                local_evidence_configured=bool(local_evidence.corpus_path()), llm_configured=all(benefit_explanation.settings()))


def _disabled_legacy_config():
    return dict(demo_enabled=os.getenv("KLINK_BENEFITS_DEMO", "true") == "true",
                catalog="KEPCO_ORIGINAL", production_eligibility_verified=False,
                supabase=supabase.connection_status(), local_evidence_configured=bool(local_evidence.corpus_path()),
                llm_configured=all(benefit_explanation.settings()))


@router.post("/session/demo")
def start_demo(response: Response):
    hr_data_policy.require_employee_database()
    if os.getenv("KLINK_BENEFITS_DEMO", "true") != "true":
        raise HTTPException(404, "시연 모드가 비활성화되어 있어요.")
    return public_session(_create_session(response, mode="demo"))


@router.post("/session/reference")
def start_reference(response: Response, request: Request):
    _discard_session(hashlib.sha256(request.cookies.get(COOKIE,"").encode()).hexdigest())
    response.headers["Cache-Control"]="no-store"
    return public_session(_create_session(response, mode="reference"))


class EmployeeLogin(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    scope: Literal["welfare"] | None = None


class PersonalLogin(BaseModel):
    model_config=ConfigDict(extra='forbid',hide_input_in_errors=True)
    username: str=Field(min_length=3,max_length=40)
    password: str=Field(min_length=1,max_length=256)


@router.post('/session/personal-login')
def personal_login(payload:PersonalLogin,response:Response,request:Request):
    hr_data_policy.require_employee_database()
    from . import hr_identity
    hr_runtime.limit('personal_login_ip',request.client.host if request.client else 'unknown',6,60)
    hr_runtime.limit('personal_login_account',payload.username.strip().lower(),6,60)
    identity=hr_identity.authenticate(payload.username,payload.password)
    # Rotate identity and invalidate all conversation data from the old cookie.
    _discard_session(hashlib.sha256(request.cookies.get(COOKIE,'').encode()).hexdigest())
    session=_create_session(response,mode='demo',personal_identity=identity)
    response.headers['Cache-Control']='no-store'
    return public_session(session)


@router.post("/session/login")
def employee_login(payload: EmployeeLogin, response: Response, request: Request):
    hr_runtime.limit("employee_login", request.client.host if request.client else "unknown", 6, 60)
    company_welfare = payload.scope == "welfare"
    if getattr(request.state, 'welfare_login_only', False) and not company_welfare:
        raise HTTPException(403, '회사 복지 조회 범위의 로그인만 사용할 수 있어요.')
    if company_welfare:
        from . import hr_welfare_company
        if not hr_welfare_company.connection()["employee_login_enabled"]:
            raise HTTPException(503, "회사 계정의 본인 인사정보 조회가 아직 연결되지 않았어요.")
    auth_options = {"welfare_read": True} if company_welfare else {}
    try:
        result = supabase.login(payload.email, payload.password, **auth_options)
        uid = supabase.identity(result["access_token"], **auth_options)
        if not supabase.employee_authorized(result["access_token"], uid, **auth_options):
            raise supabase.IntegrationUnavailable()
        # Only load through the employee's JWT and RLS. No service-role fallback.
        stored = supabase.get_profile(result["access_token"], uid) if not company_welfare else None
        validated = BenefitProfile(**stored).consented() if stored else BenefitProfile()
        _discard_session(hashlib.sha256(request.cookies.get(COOKIE, "").encode()).hexdigest())
        session = _create_session(response, mode="supabase", uid=uid, access_token=result["access_token"],
                                  company_welfare=company_welfare, company_session_key=secrets.token_urlsafe(12))
        session["profile"] = validated
        response.headers["Cache-Control"] = "no-store"
        return public_session(session)
    except (supabase.IntegrationUnavailable, KeyError, ValueError):
        hr_runtime.record("login_rejected")
        raise HTTPException(503, "직원 로그인 또는 개인 조건 저장소가 준비되지 않았어요. 계정·키·DB 권한을 확인해 주세요.") from None


@router.get("/session")
def me(response: Response, session=Depends(current)):
    response.headers["Cache-Control"] = "no-store"
    return public_session(session)


@router.delete("/session", status_code=204)
def logout(request: Request, response: Response):
    key = hashlib.sha256(request.cookies.get(COOKIE, "").encode()).hexdigest()
    session = _discard_session(key)
    if session and session["mode"] == "supabase":
        try:
            auth_options = {"welfare_read": True} if session.get("company_welfare") else {}
            supabase.logout(session["access_token"], **auth_options)
        except supabase.IntegrationUnavailable:
            pass  # The local session is already invalid. Provider diagnostics are never returned.
    hr_runtime.record("logout")
    response.delete_cookie(COOKIE, path="/api/benefits")
    if not hr_data_policy.reference_only():
        response.delete_cookie(COOKIE, path="/api")


@router.get("/profile")
def profile(session=Depends(current)):
    return session["profile"].consented()


@router.put("/profile")
def update_profile(payload: BenefitProfile, session=Depends(current)):
    if session.get("company_welfare"):
        raise HTTPException(403, "회사 복지는 본인 인사 원장을 조회해 확인합니다.")
    profile = payload.consented()
    if session["mode"] == "supabase":
        try:
            supabase.put_profile(session["access_token"], session["uid"], profile.model_dump(mode="json"))
        except supabase.IntegrationUnavailable:
            raise HTTPException(503, "조건을 저장하지 못했어요. 이전 조건을 유지하고 있어요.") from None
    session["profile"] = profile
    session["prepared"].clear()
    hr_runtime.record("profile_saved")
    return profile


@router.post("/profile/example")
def load_example(session=Depends(current)):
    raise HTTPException(410, '예시 직원 조건은 제거했습니다. 실제로 제공할 조건만 직접 입력해 주세요.')


@router.delete("/profile", status_code=204)
def revoke(session=Depends(current)):
    if session.get("company_welfare"):
        raise HTTPException(403, "회사 복지는 본인 인사 원장을 조회해 확인합니다.")
    if session["mode"] == "supabase":
        try:
            supabase.delete_profile(session["access_token"], session["uid"])
        except supabase.IntegrationUnavailable:
            raise HTTPException(503, "서버에서 동의 정보를 삭제하지 못했어요. 다시 시도해 주세요.") from None
    if session.get('personal_identity'):
        from . import hr_welfare
        hr_welfare.save_profile(session, hr_welfare.Facts(), False)
    session["profile"] = BenefitProfile()
    session["prepared"].clear()
    session["saved"].clear()
    session.pop("hr", None)
    hr_runtime.record("consent_revoked")


@router.get("/recommendations")
def recommendations(session=Depends(current)):
    from . import hr_welfare
    result = hr_welfare.catalog_response(session)
    for card in result['cards']:
        card.update(saved=card['id'] in session['saved'], prepared=False)
    return result


def real_catalog_item(session, benefit_id):
    from . import hr_welfare
    return next((card for card in hr_welfare.catalog(session) if card['id']==benefit_id), None)


class Bookmark(BaseModel):
    saved: bool


@router.put("/{benefit_id}/bookmark")
def bookmark(benefit_id: str, payload: Bookmark, session=Depends(current)):
    if not real_catalog_item(session, benefit_id):
        raise HTTPException(404, "혜택을 찾을 수 없어요.")
    if payload.saved:
        session["saved"].add(benefit_id)
    else:
        session["saved"].discard(benefit_id)
    return dict(saved=payload.saved)


@router.post("/{benefit_id}/prepare")
def prepare(benefit_id: str, session=Depends(current)):
    if not real_catalog_item(session, benefit_id):
        raise HTTPException(404, '원문에서 확인된 복지 제도를 찾지 못했어요.')
    raise HTTPException(409, '원문 조건·현행성·회사 적용·공식 서식과 실제 제출 경로 확인이 필요합니다.')


@router.post("/{benefit_id}/explanation")
def explain(benefit_id: str, session=Depends(current)):
    if session['mode'] != 'demo':
        raise HTTPException(409, '회사 규정 설명은 승인된 자료 접근 경로 연결 후 이용할 수 있어요.')
    card = real_catalog_item(session, benefit_id)
    if card is None:
        raise HTTPException(404, '원문에서 확인된 복지 제도를 찾지 못했어요.')
    return dict(explanation='\n\n'.join(row['quote'] for row in card['sources']), sources=card['sources'],
                company='KEPCO', synthetic=False, production_verified=False, llm_calls=0)


@router.get("/evidence/search")
def evidence_search(q: str = "복지", session=Depends(current)):
    if not 2 <= len(q.strip()) <= 100:
        raise HTTPException(400, "검색어는 2~100자로 입력해 주세요.")
    # The local corpus is a research demo, never a live employee's authorized knowledge base.
    if session["mode"] not in {"reference", "demo"}:
        raise HTTPException(403, "직원 계정의 자료 접근 범위가 아직 연결되지 않았어요.")
    return local_evidence.search(q)


@router.get("/evidence/{source_id}")
def evidence_source(source_id: str, session=Depends(current)):
    if session["mode"] not in {"reference", "demo"}:
        raise HTTPException(403, "자료 접근 범위를 확인해 주세요.")
    row = local_evidence.source(source_id)
    if not row:
        raise HTTPException(404, "허용된 원문이 아니거나 원문 해시가 일치하지 않아요.")
    return row
