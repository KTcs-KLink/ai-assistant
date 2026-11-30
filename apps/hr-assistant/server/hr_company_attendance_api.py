"""Company attendance endpoints used by the existing K:LINK assistant and console."""
import base64
import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass
from datetime import date, timedelta
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.routing import APIRoute
from pydantic import Field, StrictBool, model_validator
from typing import Literal

from . import hr_attendance, hr_attendance_reference, hr_preflight, hr_runtime
from . import hr_company_attendance_provider as connector
from . import hr_company_attendance_service as service
from .hr_company_attendance_contracts import Application, Contract, Key, Submission


PREFIX = connector.PREFIX
COOKIE = 'klink_attendance'
FLOW_COOKIE = 'klink_attendance_oauth'
HEADERS = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'}
LOCK = Lock()
FLOWS = {}
SESSIONS = {}
COMPANY_SCOPE_MESSAGE = '회사 SSO, 근태 원장·전자결재 MCP 연결이 필요합니다.'
DRAFT_LABELS = {**service.LABELS, 'schedule': '교대근무 초안', 'review': '회사 정정·근무 신청 검토'}


class CompanyRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                result = await handler(request)
            except RequestValidationError:
                return JSONResponse({'detail': '근태 신청의 날짜와 필수 입력값을 확인해 주세요.'},
                                    status_code=422, headers=HEADERS)
            except HTTPException as error:
                return JSONResponse({'detail': error.detail}, status_code=error.status_code,
                                    headers={**HEADERS, **(error.headers or {})})
            result.headers.update(HEADERS)
            return result

        return handle


router = APIRouter(prefix=PREFIX, tags=['company-attendance'], route_class=CompanyRoute)


@dataclass(frozen=True)
class Session:
    token: str
    subject: str
    binding: str
    expires: float
    signature_key: bytes


@dataclass(frozen=True)
class Flow:
    verifier: str
    server: dict
    binding: str
    expires: float


def cookie_key(value):
    return hashlib.sha256(value.encode()).hexdigest()


def clean(store):
    for key in [key for key, value in store.items() if value.expires <= time.time()]:
        store.pop(key, None)


def cookie(response, key, token, path, max_age):
    response.set_cookie(key, token, httponly=True, secure=True, samesite='lax', path=path, max_age=max_age)


def config_required():
    config = connector.configuration()
    if config is None:
        raise HTTPException(423, COMPANY_SCOPE_MESSAGE)
    return config


@router.get('/connection')
def connection(response: Response):
    response.headers.update(HEADERS)
    try:
        settings = connector.configuration()
    except HTTPException:
        settings = None
    return {'configured': bool(settings), 'writes_enabled': bool(settings and settings.writes),
            'protocol': connector.PROTOCOL}


@router.get('/authorize')
def authorize(request: Request):
    config = config_required()
    hr_runtime.limit('attendance_authorize', request.client.host if request.client else 'unknown', 8, 60)
    server = connector.metadata(config)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    with LOCK:
        clean(FLOWS)
        if len(FLOWS) >= 500:
            raise HTTPException(429, '잠시 뒤 회사 로그인을 다시 시도해 주세요.')
        FLOWS[cookie_key(state)] = Flow(verifier, server, config.binding, time.time() + 300)
    response = RedirectResponse(connector.login_url(config, server, state, challenge), headers=HEADERS)
    cookie(response, FLOW_COOKIE, state, PREFIX + '/callback', 300)
    return response


@router.get('/callback')
def callback(request: Request):
    config = config_required()
    params = request.query_params
    state, code = params.get('state', ''), params.get('code', '')
    issuer = params.get('iss')
    if (not state or len(state) > 120 or not code or len(code) > 2048 or 'error' in params
            or not hmac.compare_digest(state, request.cookies.get(FLOW_COOKIE, ''))):
        raise HTTPException(401, '회사 로그인 확인을 처음부터 다시 진행해 주세요.')
    with LOCK:
        clean(FLOWS)
        flow = FLOWS.pop(cookie_key(state), None)
    if (not flow or flow.binding != config.binding
            or issuer is not None and issuer != config.issuer
            or flow.server.get('authorization_response_iss_parameter_supported') is True and not issuer):
        raise HTTPException(401, '회사 로그인 확인을 처음부터 다시 진행해 주세요.')
    token, expires = connector.exchange(config, flow.server['token_endpoint'], code, flow.verifier)
    actor = connector.identity(config, token)
    if actor.role == 'scheduler' or 'attendance.read' not in actor.grants:
        service.deny('활성 회사 계정의 근태 권한을 확인해 주세요.')
    handle = secrets.token_urlsafe(36)
    with LOCK:
        clean(SESSIONS)
        SESSIONS.pop(cookie_key(request.cookies.get(COOKIE, '')), None)
        if len(SESSIONS) >= 1000:
            raise HTTPException(503, '잠시 뒤 회사 로그인을 다시 시도해 주세요.')
        SESSIONS[cookie_key(handle)] = Session(token, actor.subject, config.binding, time.time() + expires,
                                              secrets.token_bytes(32))
    service.audit(actor, 'attendance_login', 'completed')
    response = RedirectResponse('/hr/assistant', status_code=303, headers=HEADERS)
    response.delete_cookie(FLOW_COOKIE, path=PREFIX + '/callback', secure=True, httponly=True, samesite='lax')
    cookie(response, COOKIE, handle, PREFIX, expires)
    return response


def credentials(request: Request):
    config = config_required()
    with LOCK:
        clean(SESSIONS)
        session = SESSIONS.get(cookie_key(request.cookies.get(COOKIE, '')))
    if session is None or session.binding != config.binding:
        raise HTTPException(401, '회사 계정으로 다시 로그인해 주세요.')
    return config, session


def verified(request: Request):
    config, session = credentials(request)
    hr_runtime.limit('company_attendance', cookie_key(session.subject), 50, 60)
    try:
        actor = connector.identity(config, session.token)
    except HTTPException as error:
        service.audit(None, 'attendance_whoami', f'http_{error.status_code}')
        raise
    if actor.subject != session.subject or actor.role == 'scheduler' or 'attendance.read' not in actor.grants:
        service.audit(actor, 'attendance_whoami', 'forbidden')
        service.deny('현재 로그인 계정의 근태 접근 권한을 확인해 주세요.')
    service.audit(actor, 'attendance_whoami', 'completed')
    return service.CompanyAttendance(config, actor, session.token), session


def valid_origin(request, config):
    # The unified reverse proxy forwards its configured core origin to these paths.
    origin = request.headers.get('origin')
    if origin != config.public_origin and origin != app_origin(request):
        service.deny('K:LINK 회사 화면에서 요청해 주세요.')


def app_origin(request):
    from os import getenv
    return getenv('KLINK_HR_UPSTREAM', '') or str(request.base_url).rstrip('/')


@router.get('/session')
def session_state(response: Response, authentication=Depends(verified)):
    work, _ = authentication
    response.headers.update(HEADERS)
    return {'role': work.actor.role, 'teams': work.actor.team_ids if work.actor.role in {'hr', 'manager'} else [],
            'grants': sorted(work.actor.grants), 'writes_enabled': work.config.writes}


@router.delete('/session', status_code=204)
def logout(request: Request):
    with LOCK:
        SESSIONS.pop(cookie_key(request.cookies.get(COOKIE, '')), None)
    response = Response(status_code=204, headers=HEADERS)
    response.delete_cookie(COOKIE, path=PREFIX, secure=True, httponly=True, samesite='lax')
    return response


class Turn(Contract):
    question: str = Field(min_length=2, max_length=500)


def requested(question):
    return bool(re.search(r'근태|근[무로]\s*시간|출퇴근|출근|퇴근|초과\s*근무|연장\s*근무|'
                          r'출\s*장|재택|유연근무|교대|52\s*시간|근무\s*알림|일하면', question)
                and not re.search(r'급여|수당|출장\s*(?:복명서|비용)|출장비\s*정산', question))


def date_parameter(question):
    from .hr_employee_work import date_mentions
    supplied = date_mentions(question, service.today())
    if supplied:
        return supplied[0]
    return service.today() - timedelta(days=7) if re.search(r'지난\s*주', question) else service.today()


def month_parameter(question, day):
    match = re.search(r'\b(20\d\d)[-년]\s*(0?[1-9]|1[0-2])월?(?![\d-])', question)
    if match:
        return f'{match[1]}-{int(match[2]):02d}'
    if re.search(r'지난\s*달|전월', question):
        day = day.replace(day=1) - timedelta(days=1)
    return day.strftime('%Y-%m')


def summarize_queue(work, managed):
    rows = work.approvals(managed)
    items = [dict(id=key, status=row.approval.status, title=service.LABELS[row.approval.kind],
                  person=row.subject_label, start=str(row.approval.start), end=str(row.approval.end),
                  reflected=row.approval.reflected_work_type)
             for key, row in rows.items()]
    return service.answer('회사 근태 결재', f'확인한 결재 {len(items)}건입니다.', approvals=items,
                          can_review=managed and work.config.writes)


def form_for(question, day, work):
    kind = next((kind for kind, pattern in (
        ('schedule', r'교대.{0,10}(?:초안|편성|작성|스케줄)'),
        ('correction', r'(?:근태|출퇴근|출근|퇴근).{0,12}정정|(?:출근|퇴근).{0,16}못\s*했'),
        ('remote', r'재택.{0,12}(?:신청|초안)'),
        ('flex', r'유연\s*근무.{0,12}(?:신청|초안)'),
        ('trip', r'출장.{0,12}(?:신청|초안)'),
    ) if re.search(pattern, question)), None)
    if not kind:
        return None
    if kind == 'schedule':
        work.require('attendance.plan', {'manager', 'hr'})
        return service.answer(DRAFT_LABELS[kind], '팀과 대상 기간을 골라 교대근무 초안을 검토해 주세요.',
                              form={'kind': kind, 'date': str(day), 'teams': work.actor.team_ids})
    work.require('attendance.submit', {'employee', 'manager', 'hr'})
    values = hr_attendance.chat_values(question, service.today(), {'day': str(day)}) if kind == 'correction' else {}
    return service.answer(DRAFT_LABELS[kind] + ' 신청', '신청 내용을 입력해 결재 전에 확인해 주세요.',
                          form={'kind': kind, 'date': values.get('day', ''), 'values': values})


@router.post('/query')
def query(payload: Turn, request: Request):
    text = hr_preflight.normalize(payload.question)
    if not requested(text) or hr_preflight.decide(text) or re.search(r'규정|조문|원문|법령', text):
        return JSONResponse({'handled': False}, headers=HEADERS)
    calculation = hr_attendance_reference.route(text) if '정정' not in text else None
    if calculation and calculation.get('action') == 'employee_work':
        return JSONResponse({'handled': False}, headers=HEADERS)
    work, _ = verified(request)
    valid_origin(request, work.config)
    day = date_parameter(text)
    service.audit(work.actor, 'attendance_query', 'started', [payload.question])
    try:
        if work.actor.role == 'executive' or re.search(r'부서.{0,8}(?:리포트|추이|분석|집계)|초과근무.{0,8}리포트', text):
            result = work.report(month_parameter(text, day), trend=bool(re.search(r'추이|추세', text)))
        elif re.search(r'근태\s*알림|근무\s*알림', text):
            result = work.alert_inbox()
        elif re.search(r'(?:결재|신청).{0,9}(?:상태|목록|대기)|(?:결재|신청)\s*검토', text):
            managed = work.actor.role in {'manager', 'hr'} and not re.search(r'^내\s*|본인|나의|저의', text)
            result = summarize_queue(work, managed)
        elif work.actor.role in {'manager', 'hr'} and re.search(r'팀|담당|인사', text) and '교대' not in text:
            result = work.managed_summary(day, only_issues='마감' in text or '이상' in text,
                                          warnings_only=bool(re.search(r'52\s*시간|임박|한도|경고', text)))
        elif re.search(r'가정|더\s*(?:일|근무)|시뮬레이션', text):
            match = re.search(r'(\d{1,3})\s*(시간|분)(?:\s*(\d{1,2})\s*분)?\s*(?:더|추가)', text)
            extra = (int(match[1]) * (60 if match[2] == '시간' else 1) + int(match[3] or 0)) if match else None
            if extra is not None and (not 0 <= extra <= 10080 or int(match[3] or 0) >= 60):
                raise HTTPException(422, '추가 근무 가정은 0~168시간을 입력해 주세요.')
            result = work.personal(day, 'simulate', extra)
        else:
            operation = 'close' if re.search(r'마감|근태.{0,8}(?:이상|누락)', text) else 'hours'
            result = form_for(text, day, work) or work.personal(day, operation)
    except HTTPException as error:
        service.audit(work.actor, 'attendance_query', f'http_{error.status_code}')
        raise
    service.audit(work.actor, 'attendance_query', 'completed', result)
    return JSONResponse({'handled': True, 'result': result}, headers=HEADERS)


class DraftAction(Contract):
    kind: Literal['application', 'schedule', 'review']
    application: Application | None = None
    team_id: Key | None = None
    start: date | None = None
    end: date | None = None
    assignments: dict[Key, list[Key]] | None = Field(default=None, max_length=150)
    approval_id: Key | None = None
    decision: Literal['approved', 'returned', 'rejected'] | None = None
    reviewer_note: str | None = Field(default=None, min_length=1, max_length=400)

    @model_validator(mode='after')
    def contents(self):
        fields = self.model_fields_set - {'kind'}
        allowed = {'application': {'application'}, 'schedule': {'team_id', 'start', 'end', 'assignments'},
                   'review': {'approval_id', 'decision', 'reviewer_note'}}[self.kind]
        if any(getattr(self, name) is not None for name in fields - allowed):
            raise ValueError('draft fields do not match kind')
        if self.kind == 'application' and not self.application:
            raise ValueError('application required')
        if self.kind == 'schedule' and not (self.team_id and self.start and self.end):
            raise ValueError('team and dates required')
        if self.kind == 'review' and (not self.approval_id or not self.decision
                or self.decision in {'returned', 'rejected'} and not self.reviewer_note):
            raise ValueError('approval, decision and a reason for returning or rejecting required')
        if self.assignments and any(len(rows) > 60 for rows in self.assignments.values()):
            raise ValueError('too many scheduling assignments')
        return self


class DraftSeal(Contract):
    draft: DraftAction
    key: Key
    expires: int
    basis: dict[str, Key | None] = Field(max_length=8)
    signature: str = Field(pattern=r'^[a-f0-9]{64}$')


class Confirmation(Contract):
    preview: DraftSeal
    confirmed: StrictBool


def build_draft(work, draft):
    if draft.kind == 'application':
        basis, notices = work.preview_application(draft.application)
        return draft, basis, notices, {}
    if draft.kind == 'schedule':
        bundle, assignments, warnings = work.plan(draft.team_id, draft.start, draft.end, draft.assignments)
        draft = draft.model_copy(update={'assignments': assignments})
        rows = [dict(id=row.id, date=str(row.day), label=row.label, people=row.people, selected=assignments[row.id],
                     start=row.interval.start.isoformat(), end=row.interval.end.isoformat()) for row in bundle.demands]
        return draft, {'schedule_revision': bundle.revision}, warnings, {
            'shifts': rows, 'roster': [{'id': row.employee_id, 'label': row.label} for row in bundle.roster],
            'policy': bundle.policy_ref,
        }
    existing = work.approvals(managed=True).get(draft.approval_id)
    if not existing or existing.approval.status != 'submitted':
        raise HTTPException(409, '이 결재의 현재 상태와 담당 권한을 확인해 주세요.')
    if existing.application is None:
        raise HTTPException(409, '검토할 결재 원본의 전체 신청 내용을 확인해 주세요.')
    return draft, {'revision': existing.approval.revision, 'employee_id': existing.approval.employee_id,
                   'team_id': existing.team_id, 'department_id': existing.department_id}, [], {
        'review': {'person': existing.subject_label, 'reason': existing.approval.reason,
                   'kind': service.LABELS[existing.approval.kind], 'start': str(existing.approval.start),
                   'end': str(existing.approval.end), 'application': existing.application.model_dump(mode='json')},
    }


def seal_signature(session, key, expires, basis, draft):
    message = service.canonical([key, expires, basis, draft.model_dump(mode='json')]).encode()
    return hmac.new(session.signature_key, message, hashlib.sha256).hexdigest()


@router.post('/draft/preview')
def preview(draft: DraftAction, request: Request, authentication=Depends(verified)):
    work, session = authentication
    valid_origin(request, work.config)
    confirmed_draft, basis, warnings, details = build_draft(work, draft)
    expires = int(min(time.time() + 900, session.expires))
    key = 'att-' + service.digest([work.actor.tenant_id, work.actor.subject,
                                  confirmed_draft.model_dump(mode='json'), basis])[:50]
    signature = seal_signature(session, key, expires, basis, confirmed_draft)
    service.audit(work.actor, 'attendance_draft_preview', 'completed', [key, draft.kind])
    return JSONResponse({'preview': DraftSeal(draft=confirmed_draft, key=key, expires=expires,
                              basis=basis, signature=signature).model_dump(mode='json'),
                         'warnings': warnings, 'details': details, 'writes_enabled': work.config.writes}, headers=HEADERS)


@router.post('/draft/confirm')
def confirm(payload: Confirmation, request: Request, authentication=Depends(verified)):
    work, session = authentication
    valid_origin(request, work.config)
    if not payload.confirmed:
        raise HTTPException(422, '미리보기 내용을 확인한 뒤 요청해 주세요.')
    receipt = payload.preview
    seal = seal_signature(session, receipt.key, receipt.expires, receipt.basis, receipt.draft)
    if receipt.expires <= time.time() or not hmac.compare_digest(receipt.signature, seal):
        raise HTTPException(409, '미리보기가 만료됐거나 변경됐습니다. 내용을 다시 확인해 주세요.')
    if not work.config.writes:
        raise HTTPException(423, '회사 전자결재나 교대 초안 저장이 연결된 뒤 확인할 수 있어요.')
    draft = receipt.draft
    # The provider revalidates the same expected revision atomically with its idempotency key.
    if draft.kind == 'application':
        if receipt.basis['employee_id'] != work.actor.employee_id:
            service.deny()
        result = work.submit(draft.application, receipt.basis, receipt.key)
    elif draft.kind == 'schedule':
        work.require('attendance.plan', {'manager', 'hr'})
        if draft.team_id not in work.actor.team_ids:
            service.deny()
        result = work.call('save_schedule_draft', Submission, draft=draft.model_dump(mode='json'),
                           expected_revision=receipt.basis['schedule_revision'], idempotency_key=receipt.key)
        if result.status != 'saved_draft':
            raise HTTPException(502, '교대근무 초안 저장 상태를 확인해 주세요.')
    else:
        work.require('attendance.review', {'manager', 'hr'})
        if (not work.scoped(receipt.basis['team_id'], receipt.basis['department_id'])
                or receipt.basis['employee_id'] == work.actor.employee_id):
            service.deny()
        result = work.call('review_attendance_request', Submission, approval_id=draft.approval_id,
                           decision=draft.decision, note=draft.reviewer_note, expected_revision=receipt.basis['revision'],
                           idempotency_key=receipt.key)
        if (result.status != draft.decision or result.approval_id != draft.approval_id
                or result.employee_id != receipt.basis['employee_id']):
            raise HTTPException(502, '회사 결재가 요청한 상태와 일치하는지 확인해 주세요.')
    if result.idempotency_key != receipt.key:
        raise HTTPException(502, '회사 접수 응답의 확인 번호가 일치하는지 확인해 주세요.')
    service.audit(work.actor, 'attendance_user_confirmed', 'completed', [receipt.key, result.status])
    return JSONResponse({'approval_id': result.approval_id, 'status': result.status,
                         'label': service.STATUS[result.status]}, headers=HEADERS)
