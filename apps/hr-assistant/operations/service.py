from __future__ import annotations

import csv
import asyncio
import io
import json
import os
import re
import secrets
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from . import ai_observe, ai_prompts, ai_quality, automation, automation_api, corpus, meter, store, hr_document_review_api
from . import local_employee
from . import onboarding_api
from server import hr_preflight, hr_answer_cache, hr_work_store
from server import hr_attendance_close_admin, hr_employee_work, hr_recruitment, hr_recruitment_templates
from server.hr_appointment_sheet import MAX_BYTES as APPOINTMENT_XLSX_LIMIT
from server.hr_company_attendance_provider import configuration as attendance_configuration
from server.hr_recruitment_api import NoticeId, artwork_response
from server.hr_work_api import UPLOAD_PATHS, UPLOAD_LIMIT
from server.hr_work_media import mask as mask_work_text

UPSTREAM = os.getenv('KLINK_HR_UPSTREAM', 'http://127.0.0.1:8872').rstrip('/')
ORIGINS = {"http://127.0.0.1:8825", "http://localhost:8825", "http://127.0.0.1:8848", "http://testserver"} | set(os.getenv('KLINK_UNIFIED_ORIGINS','http://127.0.0.1:8870,http://localhost:8870,http://127.0.0.1:8871,http://127.0.0.1:8872').split(','))
ROLES = {
    "employee": {"cases_own"},
    "hr_admin": {"cases", "reviews", "sources", "health", "approvals"},
    "data_admin": {"sources", "jobs", "reviews", "health", "approvals", "ai_lab"},
    "analyst": {"usage", "audit", "health"},
    "owner": {"cases", "reviews", "sources", "jobs", "usage", "settings", "audit", "health", "approvals", "ai_lab"},
}
PRIVATE = re.compile(r"(?:sk-[A-Za-z0-9_-]{12,}|\b\d{6}[- ]?[1-4]\d{6}\b|(?:010|011)[- ]?\d{3,4}[- ]?\d{4}|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?:api[_ -]?key|access[_ -]?token|password)\s*[:=])", re.I)
RUNNER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="klink-local-ops")


@asynccontextmanager
async def lifespan(app):
    store.init()
    ai_observe.init()
    workers = []
    if not hr_data_policy.reference_only():
        automation.init()
        hr_document_review_api.init()
        ai_prompts.init()
        ai_quality.init()
        workers.append(automation.start_scheduler(lambda *args: RUNNER.submit(*args)))
    onboarding_worker = onboarding_api.start(app)
    if onboarding_worker:
        workers.append(onboarding_worker)
    lifecycle_worker = onboarding_api.start_lifecycle(app)
    if lifecycle_worker:
        workers.append(lifecycle_worker)
    worker = None
    if os.getenv('KLINK_HR_INTEGRATED') == '1':
        from .hr_appointment_api import process_appointments
        worker = asyncio.create_task(process_appointments())
    try:
        yield
    finally:
        if worker:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        for stop, thread in workers:
            stop.set()
            thread.join(timeout=1)


app = FastAPI(title="KLINK Local Operations", docs_url=None, redoc_url=None, lifespan=lifespan)
from server import hr_data_policy
hr_data_policy.install(app,layer='gateway')
app.include_router(onboarding_api.router)


@app.exception_handler(RequestValidationError)
async def invalid_chat_input(request: Request, exc: RequestValidationError):
    if request.url.path in hr_preflight.CHAT_PATHS:
        return JSONResponse(status_code=422,content=hr_preflight.invalid_response(exc.errors()),headers=hr_preflight.LOCAL_HEADERS)
    return JSONResponse(status_code=422,content={'detail':'입력 항목과 값의 범위를 확인해 주세요.'})


@app.middleware("http")
async def boundary(request: Request, call_next):
    if request.client and request.client.host not in {"127.0.0.1", "::1", "testclient"}:
        return JSONResponse({"detail": "로컬 체험 서비스입니다."}, status_code=403)
    try:
        company = attendance_configuration()
    except HTTPException:
        company = None
    company_origin = company.public_origin if company else None
    company_host = urlsplit(company_origin).netloc.lower() if company_origin else None
    on_company_host = company_host == request.headers.get("host", "").lower()
    if (not getattr(request.state, "share_access", False) and
            not on_company_host and request.headers.get("host", "").split(":")[0] not in {"127.0.0.1", "localhost", "testserver"}):
        return JSONResponse({"detail": "허용된 접속 주소가 아닙니다."}, status_code=403)
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        if origin not in ORIGINS and not (on_company_host and origin == company_origin):
            return JSONResponse({"detail": "같은 화면에서 요청해 주세요."}, status_code=403)
    length = request.headers.get("content-length", "0")
    if not length.isdigit():
        return JSONResponse({"detail": "요청 크기를 확인할 수 없습니다."}, status_code=400)
    document_upload = request.method == "POST" and (request.url.path == "/api/control/document-reviews" or
        request.url.path.startswith("/api/control/document-reviews/") and request.url.path.endswith("/resubmit"))
    work_upload = request.method == 'POST' and request.url.path in UPLOAD_PATHS
    business_upload = request.method == 'POST' and re.fullmatch(r'/api/control/business/documents/[a-f0-9]{32}/attachments', request.url.path)
    appointment_upload = request.method == 'POST' and request.url.path == '/api/control/admin/appointments/batch-preview'
    if (document_upload or work_upload or business_upload or appointment_upload) and "content-length" not in request.headers:
        return JSONResponse({"detail": "파일 크기가 확인되는 방식으로 다시 올려 주세요."}, status_code=411)
    attendance_request = request.url.path.startswith('/api/benefits/hr/attendance/draft/')
    if int(length) > (UPLOAD_LIMIT if work_upload else APPOINTMENT_XLSX_LIMIT+65536 if appointment_upload
                      else 5 * 1024 * 1024 + 65536 if document_upload or business_upload
                      else 256 * 1024 if attendance_request else 32768):
        return JSONResponse({"detail": "요청 한도를 넘었습니다."}, status_code=413)
    path = request.url.path
    control_api = path.startswith('/api/control/')
    onboarding_api_path = path.startswith(onboarding_api.CHAT_PATH + '/')
    if not hr_data_policy.reference_only() and (control_api or onboarding_api_path):
        try:
            await local_employee.identify(request, UPSTREAM)
            if control_api and not getattr(request.state, 'employee_account', None):
                if path=='/api/control/session' and request.method=='GET' and request.query_params.get('admin')!='true':
                    return JSONResponse(dict(role='reference',actor='규정 조회',permissions=[],mode='REFERENCE_ONLY'),headers={'Cache-Control':'no-store'})
                if (path,request.method)!=('/api/control/session','DELETE'):
                    local_employee.account(request)
        except HTTPException as error:
            return JSONResponse({'detail':error.detail},status_code=error.status_code,headers={'Cache-Control':'no-store'})
    trace_kind = ai_observe.kind_for(request.url.path, request.method)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        if trace_kind:
            await run_in_threadpool(ai_observe.save,trace_kind,round((time.perf_counter()-started)*1000),request,Response(status_code=500))
        raise
    if trace_kind:
        await run_in_threadpool(ai_observe.save,trace_kind,round((time.perf_counter()-started)*1000),request,response)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Demo(Strict):
    role: Literal["employee", "hr_admin", "data_admin", "analyst", "owner"] = "employee"


def public(session):
    return dict(role=session["role"], actor=session["actor"], permissions=sorted(ROLES[session["role"]]),
                mode="LOCAL_DEMO", sso_connected=False, production_authorized=False)


def session_cookie(admin=False):
    namespace = os.getenv('KLINK_SESSION_NAMESPACE', '')
    if namespace and (not namespace.isascii() or not namespace.replace('_','').isalnum() or len(namespace)>32):
        raise ValueError('INVALID_SESSION_NAMESPACE')
    prefix = ('klink_'+namespace+'_ops_') if namespace else 'klink_hr561_ops_' if os.getenv('KLINK_HR_LIVE_561') == '1' else 'klink_ops_'
    return prefix + ('admin' if admin else 'employee')


def session_for(request, admin=False):
    token = request.cookies.get(session_cookie(admin), "")
    employee_mode = not hr_data_policy.reference_only()
    if employee_mode:
        if not admin:
            username = local_employee.account(request)
            return dict(id='local:'+username,role='employee',actor=username)
        local_employee.staff_account(request)
        token += ':' + request.state.employee_login
    key = store.hash_token(token)
    rows = store.rows("SELECT * FROM sessions WHERE id=? AND expires>?", (key, time.time()))
    if not rows:
        raise HTTPException(401, "관리자 체험을 시작해 주세요." if admin else "문의 기능의 직원 체험을 시작해 주세요.")
    session = rows[0]
    if admin and (session["role"] == "employee" or (employee_mode and session["role"] != "hr_admin")):
        raise HTTPException(403, "관리자 권한이 필요합니다.")
    return session


def permission(name):
    def check(request: Request):
        session = session_for(request, admin=True)
        if name not in ROLES[session["role"]]:
            raise HTTPException(403, "현재 체험 역할에는 이 작업 권한이 없습니다.")
        return session
    return check


class WorkReview(Strict):
    revision: int = Field(ge=1)
    decision: Literal['approved','returned']
    confirmed: Literal[True]


@app.get('/api/control/admin/attendance-close')
def attendance_close(period: str | None = Query(default=None, pattern=r'^20\d{2}-(0[1-9]|1[0-2])$'),
                     s=Depends(permission('cases'))):
    hr_data_policy.require_employee_database()
    return hr_attendance_close_admin.review_month(period, hr_employee_work.today())


class EmployeeWorkReview(WorkReview):
    return_note: str | None = Field(default=None, max_length=800)
    return_fields: list[Literal['address', 'phone', 'reason']] = Field(default_factory=list, max_length=3)


@app.get('/api/control/admin/work-approvals')
def work_approvals(s=Depends(permission('cases'))):
    return dict(items=hr_work_store.reviewer_queue(),synthetic=True)


@app.get('/api/control/admin/work-approvals/{item_id}')
def work_approval_details(item_id: str,s=Depends(permission('cases'))):
    return dict(fields=[dict(label=row['label'],value='[개인정보 마스킹]' if row['private'] and row['value'] else mask_work_text(row['value']))
                        for row in hr_work_store.reviewer_detail(item_id)], tasks=hr_work_store.offboarding_tasks(item_id),
                profile_change=hr_work_store.reviewer_profile_change(item_id))


@app.post('/api/control/admin/work-approvals/{item_id}')
def work_approval(item_id: str,payload: EmployeeWorkReview,s=Depends(permission('cases'))):
    return hr_work_store.review(item_id,payload.revision,payload.decision,s['actor'],
                                return_note=payload.return_note, return_fields=payload.return_fields)


class RecruitmentReview(WorkReview):
    note: str = Field(default='',max_length=800)
    publish_to_site: bool = True


class RecruitmentTemplate(Strict):
    code: str = Field(pattern='^'+hr_recruitment_templates.CODE+'$')
    name: str = Field(min_length=1,max_length=80)
    html: str = Field(min_length=1,max_length=hr_recruitment_templates.MAX_HTML)
    mapping: dict[str,str] = Field(default_factory=dict,max_length=40)


@app.get('/api/control/admin/recruitment-templates')
def recruitment_templates(s=Depends(permission('cases'))):
    return dict(items=hr_recruitment_templates.list_versions(latest_only=False))


@app.post('/api/control/admin/recruitment-templates')
def register_recruitment_template(payload: RecruitmentTemplate,s=Depends(permission('cases'))):
    return hr_recruitment_templates.register(payload.code,payload.name,payload.html,payload.mapping,s['actor'])


@app.get('/api/control/admin/recruitment-approvals')
def recruitment_approvals(s=Depends(permission('cases'))):
    return dict(items=hr_recruitment.review_queue(hr_employee_work.today()),synthetic=True)


@app.get('/api/control/admin/recruitment-approvals/{notice_id}')
def recruitment_approval_detail(notice_id: NoticeId,s=Depends(permission('cases'))):
    return hr_recruitment.review_notice(hr_employee_work.today(),notice_id)


@app.get('/api/control/admin/recruitment-approvals/{notice_id}/image/{image_id}')
def recruitment_approval_image(notice_id: NoticeId,image_id: NoticeId,download: bool = False,s=Depends(permission('cases'))):
    return artwork_response(notice_id,image_id,download=download,reviewer=True,approved_only=download)


@app.post('/api/control/admin/recruitment-approvals/{notice_id}')
def recruitment_approval_decision(notice_id: NoticeId,payload: RecruitmentReview,s=Depends(permission('cases'))):
    return hr_recruitment.decide_review(hr_employee_work.today(),notice_id,payload.revision,
                                       payload.decision,s['actor'],payload.note,publish_to_site=payload.publish_to_site)


class OffboardingConfirmation(Strict):
    task: str = Field(min_length=1,max_length=80)
    confirmed: Literal[True]


@app.post('/api/control/admin/work-approvals/{item_id}/offboarding')
def complete_offboarding(item_id: str,payload: OffboardingConfirmation,s=Depends(permission('cases'))):
    return dict(tasks=hr_work_store.offboarding_tasks(item_id,payload.task,s['actor']),synthetic=True)


def safe_text(text):
    value = unicodedata.normalize("NFKC", text).strip()
    if PRIVATE.search(value):
        raise HTTPException(422, "개인정보나 키 없이 일반적인 업무 내용만 입력해 주세요.")
    return value


@app.get("/api/control/health")
def health():
    return dict(app="KLINK_LOCAL_OPERATIONS", version="2026-11-09", mode="LOCAL_DEMO", upstream=UPSTREAM,
                supabase_ingestion="HOLD", production_ready=False)


@app.post("/api/control/session/demo")
def start_demo(payload: Demo, response: Response, request: Request):
    token = secrets.token_urlsafe(32)
    actor = ("직원 체험 " if payload.role == "employee" else "관리자 체험 ") + secrets.token_hex(2)
    session_key = token
    if not hr_data_policy.reference_only():
        actor = local_employee.account(request)
        if payload.role == 'employee':
            return public(session_for(request))
        local_employee.staff_account(request)
        if payload.role != 'hr_admin':
            raise HTTPException(403, '직원 계정에 지정된 인사담당자 권한만 사용할 수 있어요.')
        session_key += ':' + request.state.employee_login
    with store.connect() as c:
        c.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
        if c.execute("SELECT count(*) FROM sessions").fetchone()[0] >= 100:
            raise HTTPException(429, "활성 체험 접속 수 한도에 도달했습니다.")
        c.execute("INSERT INTO sessions VALUES(?,?,?,?,?)", (store.hash_token(session_key), payload.role, actor, time.time(), time.time()+28800))
        store.audit(c, actor, "demo_session_started", detail=dict(role=payload.role, production_authorized=False))
    cookie = session_cookie(payload.role != "employee")
    if payload.role == "employee":
        response.delete_cookie(cookie, path="/api/control")
    response.set_cookie(cookie, token, httponly=True, samesite="strict", max_age=28800,
                        secure=os.getenv('KLINK_SECURE_COOKIE') == 'true',
                        path="/api" if payload.role == "employee" else "/api/control")
    return public(dict(role=payload.role, actor=actor))


@app.get("/api/control/session")
def me(request: Request, response: Response, admin: bool = False):
    session = session_for(request, admin)
    if not admin and hr_data_policy.reference_only():
        # Move legacy cookies without extending the session's server-side expiry.
        cookie = session_cookie()
        token = request.cookies.get(cookie, "")
        response.delete_cookie(cookie, path="/api/control")
        response.set_cookie(cookie, token, httponly=True, samesite="strict",
                            secure=os.getenv('KLINK_SECURE_COOKIE') == 'true',
                            max_age=max(0, int(session["expires"]-time.time())), path="/api")
    return public(session)


@app.delete("/api/control/session", status_code=204)
def logout(request: Request, response: Response, admin: bool = False):
    cookie = session_cookie(admin)
    token=request.cookies.get(cookie, "")
    if admin and getattr(request.state,'employee_login',None):
        token += ':' + request.state.employee_login
    with store.connect() as c:
        c.execute("DELETE FROM sessions WHERE id=?", (store.hash_token(token),))
    response.delete_cookie(cookie, path="/api/control")
    if not admin:
        response.delete_cookie(cookie, path="/api")


class CaseIn(Strict):
    title: str = Field(min_length=2, max_length=100)
    category: Literal["규정 문의", "양식 문의", "AI 답변 확인", "서비스 이용"]
    body: str = Field(min_length=5, max_length=1500)


@app.get("/api/control/cases")
def own_cases(request: Request):
    s = session_for(request)
    return dict(items=case_rows(s["id"]), mode="LOCAL_DEMO", actual_hr_submission=False)


@app.post("/api/control/cases", status_code=201)
def create_case(payload: CaseIn, request: Request):
    s = session_for(request)
    title, body = safe_text(payload.title), safe_text(payload.body)
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        case_id = automation.insert_case(c, s["id"], s["actor"], title, payload.category, body)
        automation.route_case(c, case_id)
    automation.reconcile()
    return dict(id=case_id, state="received", actual_hr_submission=False)


@app.post("/api/control/cases/{case_id}/cancel")
def cancel_case(case_id: str, request: Request):
    s = session_for(request)
    with store.connect() as c:
        item = c.execute("SELECT state FROM cases WHERE id=? AND owner=?", (case_id, s["id"])).fetchone()
        if not item:
            raise HTTPException(404, "본인의 문의를 찾을 수 없습니다.")
        if item[0] in {"resolved", "cancelled"}:
            raise HTTPException(409, "이미 종료된 문의입니다.")
        c.execute("UPDATE cases SET state='cancelled',revision=revision+1,updated_at=? WHERE id=?", (store.now(), case_id))
        store.audit(c, s["actor"], "case_cancelled", case_id)
    automation.reconcile()
    return dict(id=case_id, state="cancelled")


@app.get("/api/control/admin/cases")
def cases(s=Depends(permission("cases"))):
    return dict(items=case_rows(), mode="LOCAL_DEMO", actual_hr_submission=False)


def case_rows(owner=None):
    return store.rows("""SELECT k.id,k.title,k.category,k.body,k.state,k.reply,k.created_at,k.updated_at,k.revision,
        k.team,k.agent_id,k.assignment_reason,k.due_at,k.routing_locked,a.name AS agent_name,
        i.item AS appointment_id,i.applicant AS appointment_applicant
        FROM cases k LEFT JOIN agents a ON a.id=k.agent_id LEFT JOIN appointment_inquiries i ON i.case_id=k.id""" +
        (" WHERE k.owner=?" if owner else "") + " ORDER BY k.updated_at DESC LIMIT 300", (owner,) if owner else ())


class CaseUpdate(Strict):
    state: Literal["received", "in_review", "awaiting_info", "resolved"]
    reply: str = Field(max_length=1500)
    revision: int = Field(ge=1)


@app.patch("/api/control/admin/cases/{case_id}")
def update_case(case_id: str, payload: CaseUpdate, s=Depends(permission("cases"))):
    reply = safe_text(payload.reply)
    if payload.state in {"awaiting_info", "resolved"} and len(reply) < 5:
        raise HTTPException(422, "처리 안내를 다섯 글자 이상 작성해 주세요.")
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        changed = c.execute("UPDATE cases SET state=?,reply=?,updated_at=?,revision=revision+1 WHERE id=? AND revision=? AND state!='cancelled'",
                            (payload.state, reply, store.now(), case_id, payload.revision)).rowcount
        if not changed:
            raise HTTPException(409, "문의 상태가 변경됐습니다. 다시 불러온 뒤 처리해 주세요.")
        store.audit(c, s["actor"], "case_updated", case_id, dict(state=payload.state, actual_hr_submission=False))
        row = c.execute("SELECT owner,title FROM cases WHERE id=?", (case_id,)).fetchone()
        automation.notify(c, row["owner"], f"case:{case_id}:{payload.revision+1}", "문의 처리 안내",
                          row["title"] + " · " + reply, automation.case_target(c, case_id))
    automation.reconcile()
    return dict(id=case_id, state=payload.state)


@app.get("/api/control/admin/sources")
def sources(q: str = Query("", max_length=100), scope: Literal["all", "answer", "review"] = "all", s=Depends(permission("sources"))):
    try:
        data = corpus.load()
    except (OSError, ValueError, KeyError):
        raise HTTPException(503, "검증된 원문 목록을 확인하지 못했습니다. 기존 서비스는 변경하지 않았습니다.") from None
    items = [d for d in data["documents"] if q.casefold() in d["title"].casefold() and (scope == "all" or d[scope+"_count"] > 0)]
    return dict(items=items, total=len(data["documents"]), answer_units=sum(d["answer_count"] for d in data["documents"]),
                review_units=sum(d["review_count"] for d in data["documents"]), excluded_units=sum(d["excluded_count"] for d in data["documents"]),
                manifest_sha256=corpus.MANIFEST_SHA, production_approved=False)


@app.get("/api/control/admin/sources/{document_id}/excerpts")
def source_excerpts(document_id: str, s=Depends(permission("sources"))):
    try:
        data, docs = corpus.selected([document_id])
    except (ValueError, OSError, KeyError):
        raise HTTPException(404, "허용된 원문을 찾을 수 없습니다.") from None
    candidates = [r for r in data["manifest"]["units"] if r["unit_id"] == document_id and r["structural_verified"]]
    candidates.sort(key=lambda row: not row["answer_eligible"])
    items = []
    for meta in candidates[:3]:
        row = data["units"][meta["id"]]
        items.append(dict(id=row["id"], text=row["text"], section=" > ".join(row["heading_path"]) if isinstance(row["heading_path"], list) else row["heading_path"],
                          sha256=row["text_sha256"], answer_eligible=bool(meta["answer_eligible"]), human_approved=False, ktcs_applicable=False))
    return dict(items=items, document=docs[0], used_for_generation=False)


class JobIn(Strict):
    kind: Literal["verify", "recollect", "reindex"]
    documents: list[str] = Field(min_length=1, max_length=5)


def queue_job(payload, s, retry_of=None):
    with store.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        job_id = automation.enqueue(c, payload.kind, payload.documents, s["actor"], retry_of)
    RUNNER.submit(automation.run_job, job_id, payload.kind, payload.documents)
    return dict(id=job_id, state="queued", active_service_changed=False)


@app.post("/api/control/admin/jobs", status_code=202)
def create_job(payload: JobIn, s=Depends(permission("jobs"))):
    return queue_job(payload, s)


@app.get("/api/control/admin/jobs")
def jobs(s=Depends(permission("jobs"))):
    items = store.rows("SELECT * FROM jobs ORDER BY created_at DESC LIMIT 100")
    for item in items:
        item["documents"] = json.loads(item["documents"])
        item["report"] = json.loads(item["report"]) if item["report"] else None
    return dict(items=items, scope="STAGING_ONLY", supabase_ingestion="HOLD")


@app.post("/api/control/admin/jobs/{job_id}/cancel")
def cancel_job(job_id: str, s=Depends(permission("jobs"))):
    with store.connect() as c:
        if not c.execute("UPDATE jobs SET state='cancelled',message='사용자가 중지 요청 · 기존 서비스 유지',updated_at=? WHERE id=? AND state IN ('queued','running')", (store.now(), job_id)).rowcount:
            raise HTTPException(409, "중지할 수 있는 진행 중 작업이 아닙니다.")
        store.audit(c, s["actor"], "job_cancelled", job_id)
    return dict(id=job_id, state="cancelled")


@app.post("/api/control/admin/jobs/{job_id}/retry", status_code=202)
def retry_job(job_id: str, s=Depends(permission("jobs"))):
    records = store.rows("SELECT * FROM jobs WHERE id=? AND state IN ('failed','cancelled','interrupted')", (job_id,))
    if not records:
        raise HTTPException(409, "실패·중단된 작업만 새 버전으로 재시도할 수 있습니다.")
    row = records[0]
    return queue_job(JobIn(kind=row["kind"], documents=json.loads(row["documents"])), s, job_id)


@app.get("/api/control/admin/jobs/{job_id}/report")
def report(job_id: str, s=Depends(permission("jobs"))):
    row = store.rows("SELECT report FROM jobs WHERE id=?", (job_id,))
    if not row or not row[0]["report"]:
        raise HTTPException(404, "완료된 작업 보고서가 없습니다.")
    return JSONResponse(json.loads(row[0]["report"]), headers={"Content-Disposition": f'attachment; filename="{job_id}.json"'})


class ReviewIn(Strict):
    document_id: str = Field(max_length=100)
    state: Literal["in_review", "held", "reviewed"]
    note: str = Field(min_length=5, max_length=1000)
    revision: int = Field(ge=0)


@app.get("/api/control/admin/reviews")
def reviews(s=Depends(permission("reviews"))):
    return dict(items=store.rows("SELECT * FROM reviews ORDER BY updated_at DESC"), answer_eligibility_changed=False, human_approval=False)


@app.put("/api/control/admin/reviews")
def save_review(payload: ReviewIn, s=Depends(permission("reviews"))):
    try:
        corpus.selected([payload.document_id])
    except (ValueError, OSError, KeyError):
        raise HTTPException(422, "허용된 원문 목록에서 선택해 주세요.") from None
    note = safe_text(payload.note)
    with store.connect() as c:
        existing = c.execute("SELECT revision FROM reviews WHERE id=?", (payload.document_id,)).fetchone()
        if (existing[0] if existing else 0) != payload.revision:
            raise HTTPException(409, "다른 검토 기록이 저장됐습니다. 다시 확인해 주세요.")
        c.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state,note=excluded.note,reviewer=excluded.reviewer,updated_at=excluded.updated_at,revision=excluded.revision",
                  (payload.document_id, payload.state, note, s["actor"], store.now(), payload.revision+1))
        store.audit(c, s["actor"], "review_recorded", payload.document_id, dict(state=payload.state, answer_eligibility_changed=False))
    return dict(document_id=payload.document_id, revision=payload.revision+1, answer_eligibility_changed=False, human_approval=False)


@app.get("/api/control/admin/usage")
def usage(days: int = Query(7, ge=1, le=90), s=Depends(permission("usage"))):
    if days not in {1, 7, 30, 90}:
        raise HTTPException(422, "1·7·30·90일 중 선택해 주세요.")
    return meter.summary(days)


@app.get("/api/control/admin/usage/requests/{request_id}")
def usage_detail(request_id: str, s=Depends(permission("usage"))):
    rows = store.rows("SELECT * FROM requests WHERE id=?", (request_id,))
    if not rows:
        raise HTTPException(404, "집계된 요청을 찾을 수 없습니다.")
    rows[0].pop("owner_session", None)
    return dict(request=rows[0], generations=store.rows("SELECT phase,model,input_tokens,output_tokens,cached_tokens,write_tokens,cost_usd,rate_snapshot FROM generations WHERE request_id=? ORDER BY id", (request_id,)),
                questions_stored=False, answers_stored=False, cost_is_invoice=False)


@app.get("/api/control/admin/usage/export")
def export_usage(s=Depends(permission("usage"))):
    rows = store.rows("SELECT started_at,status,latency_ms,call_count,usage_complete,input_tokens,output_tokens,cached_tokens,cost_usd,model FROM requests ORDER BY started_at DESC LIMIT 10000")
    stream = io.StringIO()
    writer = csv.writer(stream)
    columns = ["started_at", "status", "latency_ms", "call_count", "usage_complete", "input_tokens", "output_tokens", "cached_tokens", "cost_usd", "model"]
    writer.writerow(columns)
    for row in rows:
        writer.writerow([("'"+v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v) for v in (row[k] for k in columns)])
    return Response("\ufeff" + stream.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="klink-usage.csv"'})


class PolicyIn(Strict):
    monthly_budget_usd: Decimal = Field(ge=Decimal("0.01"), le=100000)
    budget_action: Literal["observe", "block"]
    maintenance: bool
    revision: int = Field(ge=1)

    @model_validator(mode="before")
    @classmethod
    def remove_legacy_daily_limit(cls, data):
        if isinstance(data, dict) and "daily_request_limit" in data:
            data = data.copy()
            del data["daily_request_limit"]
        return data


@app.get("/api/control/admin/settings")
def settings(s=Depends(permission("health"))):
    return dict(policy=store.setting("policy"), rates=store.setting("rates"), permissions={key: sorted(v) for key, v in ROLES.items()},
                integrations=[dict(id="hr", name="한전 원문·AI 답변", state="local", detail="통합 인사 검색·지정 모델 유지"),
                              dict(id="db", name="운영 기록 저장소", state="local", detail="로컬 SQLite · 체험 문의·작업·사용량·감사 기록"),
                              dict(id="sso", name="조직 인증·SSO", state="unconnected", detail="실제 직원 권한 연결 전 · 현재 역할 체험"),
                              dict(id="supabase", name="Supabase 적재", state="held", detail="HOLD · 클라우드 쓰기·SQL 미실행"),
                              dict(id="activation", name="검색 버전 서비스 반영", state="held", detail="스테이징 검사 후 별도 반영 연결 필요"),
                              dict(id="billing", name="공급자 청구서 대조", state="unconnected", detail="응답 토큰×단가 추정 · 실제 청구 API 미연결")])


@app.put("/api/control/admin/settings")
def save_settings(payload: PolicyIn, s=Depends(permission("settings"))):
    with store.connect() as c:
        current = json.loads(c.execute("SELECT value FROM settings WHERE id='policy'").fetchone()[0])
        if current["revision"] != payload.revision:
            raise HTTPException(409, "설정이 변경됐습니다. 최신 설정을 불러와 주세요.")
        current.update(payload.model_dump(mode="json"), revision=current["revision"]+1, updated_at=store.now())
        c.execute("UPDATE settings SET value=? WHERE id='policy'", (json.dumps(current),))
        store.audit(c, s["actor"], "policy_saved", detail=current)
    return current


class RateIn(Strict):
    model: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,80}$")
    input: Decimal = Field(ge=0, le=100000)
    cached: Decimal = Field(ge=0, le=100000)
    write: Decimal = Field(ge=0, le=100000)
    output: Decimal = Field(ge=0, le=100000)


@app.put("/api/control/admin/rates")
def save_rate(payload: RateIn, s=Depends(permission("settings"))):
    with store.connect() as c:
        rates = json.loads(c.execute("SELECT value FROM settings WHERE id='rates'").fetchone()[0])
        prior = next((r for r in rates if r["model"] == payload.model), None)
        row = dict(**payload.model_dump(mode="json"), revision=(prior or {}).get("revision", 0)+1,
                   reference="관리자 입력", checked_at=store.now(), tier="Administrator configured estimate")
        rates = [r for r in rates if r["model"] != row["model"]] + [row]
        c.execute("UPDATE settings SET value=? WHERE id='rates'", (json.dumps(rates),))
        store.audit(c, s["actor"], "rate_saved_future_requests_only", payload.model, row)
    return dict(rate=row, historical_costs_changed=False)


@app.get("/api/control/admin/audit")
def audit_log(s=Depends(permission("audit"))):
    return dict(items=store.rows("SELECT * FROM audit ORDER BY id DESC LIMIT 300"), scope="LOCAL_OPERATIONS_ONLY_NOT_PROVIDER_ACCOUNT_AUDIT")


@app.get("/api/control/admin/overview")
def overview(s=Depends(permission("health"))):
    data = corpus.load()
    return dict(source_count=sum(d["answer_count"] for d in data["documents"]), review_count=sum(d["review_count"] for d in data["documents"]),
                document_count=len(data["documents"]), approved_count=0, ktcs_applicable=False,
                cases=store.rows("SELECT state,count(*) AS count FROM cases GROUP BY state") if "cases" in ROLES[s["role"]] else [],
                jobs=store.rows("SELECT id,kind,state,progress,message,created_at FROM jobs ORDER BY created_at DESC LIMIT 5") if "jobs" in ROLES[s["role"]] else [],
                usage=meter.summary(7) if "usage" in ROLES[s["role"]] else None,
                mode="LOCAL_DEMO", production_ready=False, metering_scope="Since gateway start, not entire provider account")


@app.post("/api/control/admin/diagnostics")
async def diagnostics(s=Depends(permission("health"))):
    result = dict(database=True, corpus=False, upstream=False, supabase_checked=False, credentials_exposed=False, at=store.now())
    try:
        corpus.load()
        result["corpus"] = True
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            response = await client.get(UPSTREAM + "/api/benefits/hr/capabilities")
            caps = response.json()
            result["upstream"] = response.status_code == 200 and caps.get("source_scope") == "expanded"
            result["capabilities"] = caps
    except (OSError, ValueError, httpx.HTTPError):
        pass
    with store.connect() as c:
        store.audit(c, s["actor"], "diagnostics_run", detail=result)
    return result


class Question(Strict):
    question: str = Field(min_length=2, max_length=500)
    conversation_id: str | None = Field(default=None,min_length=36,max_length=36)
    document_ids: list[Annotated[str,Field(pattern=r'^[a-f0-9]{32}$')]] = Field(default_factory=list,max_length=3)


@app.post("/api/benefits/hr/answer")
async def metered_answer(payload: Question, request: Request):
    local = hr_preflight.decide(payload.question)
    if not local:
        safe_text(payload.question)
        payload = payload.model_copy(update={'question': hr_preflight.hr_scope.employee_question(payload.question)})
    cookie = "; ".join(part.strip() for part in request.headers.get("cookie", "").split(";")
                       if part.strip() and part.strip().split("=", 1)[0] not in {session_cookie(), session_cookie(True), "klink_ops_employee", "klink_ops_admin"})
    headers = {"cookie": cookie, "origin": UPSTREAM}
    forwarded_question = payload.model_dump(exclude_none=True,exclude_unset=True)
    async with httpx.AsyncClient(timeout=540, trust_env=False) as client:
        try:
            auth = await client.get(UPSTREAM + "/api/benefits/session", headers=headers, timeout=10)
            if auth.status_code != 200 or auth.json().get("mode") not in {"reference", "demo"}:
                raise HTTPException(401, "한전 자료 이용 접속을 다시 시작해 주세요.")
            session = auth.json()
            if not hr_data_policy.reference_only() and session.get('data_scope') == 'SELF':
                request.state.employee_account = session['account_id']
        except httpx.HTTPError:
            raise HTTPException(503, "기존 인사 서비스 연결을 확인해 주세요.") from None
        if local:
            # Authentication, conversation ownership and a separate local rate
            # limit still apply; an AI budget/meter is unnecessary for no-model replies.
            try:
                upstream = await client.post(UPSTREAM + '/api/benefits/hr/answer', json=forwarded_question, headers=headers)
                body = upstream.json()
            except (httpx.HTTPError, ValueError):
                raise HTTPException(502, '기본 응답 연결을 확인해 주세요.') from None
            if upstream.status_code == 200 and (body.get('answer_method') != hr_preflight.METHOD or
                    body.get('provider_calls') != [] or body.get('local_response') != local.response()['local_response'] or
                    body.get('paragraphs') != local.response()['paragraphs']):
                raise HTTPException(503, '모델 미호출 응답을 확인하지 못했어요.')
            response_headers = {'X-Klink-Execution-Mode':'local', 'X-Klink-LLM-Calls':'0'}
            ai_observe.capture_response(request,upstream.headers,body)
            if 'X-Klink-Conversation-Error' in upstream.headers:
                response_headers['X-Klink-Conversation-Error'] = upstream.headers['X-Klink-Conversation-Error']
            return JSONResponse(body, status_code=upstream.status_code, headers=response_headers)
        # The core checks source identity and conversation ownership before
        # serving a cached public answer. A hit never starts an AI budget item.
        try:
            probe = await client.post(UPSTREAM + '/api/benefits/hr/answer-cache/lookup', json=forwarded_question, headers=headers)
            cached = probe.json()
            if probe.status_code != 200:
                forwarded = {name:probe.headers[name] for name in ('X-Klink-Conversation-Error',) if name in probe.headers}
                return JSONResponse(cached, status_code=probe.status_code, headers=forwarded)
            if cached.get('hit') is True:
                body = cached.get('answer') or {}
                info = body.get('cache') or {}
                if (body.get('answer_method') != hr_answer_cache.METHOD or body.get('validation') != hr_answer_cache.VALIDATION or
                    body.get('provider_calls') != [] or info.get('model_api_calls') != 0 or info.get('source_rechecked') is not True):
                    raise HTTPException(503, '저장 답변의 원문 검사를 확인하지 못했어요.')
                ai_observe.capture_response(request,probe.headers,body)
                return JSONResponse(body, headers={'X-Klink-Execution-Mode':'cache','X-Klink-LLM-Calls':'0','X-Klink-Answer-Cache':'HIT'})
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, '저장 답변 연결을 확인해 주세요.') from None
        try:
            owner = session_for(request)["id"]
        except HTTPException:
            owner = None
        request_id, blocked = meter.start_request(owner)
        if blocked:
            raise HTTPException(*blocked)
        started = time.monotonic()
        try:
            upstream = await client.post(UPSTREAM + "/api/benefits/hr/answer", json=forwarded_question, headers=headers)
            body = upstream.json()
            meter.finish(request_id, upstream.status_code, round((time.monotonic()-started)*1000), body)
            ai_observe.capture_response(request,upstream.headers,body)
            automation.refresh_safely()
            response_headers = {"X-Klink-Meter-Id": request_id}
            for name in ('X-Klink-Conversation-Error','X-Klink-RAG-Failure'):
                if name in upstream.headers:response_headers[name] = upstream.headers[name]
            return JSONResponse(body, status_code=upstream.status_code, headers=response_headers)
        except (httpx.HTTPError, ValueError):
            meter.finish(request_id, 502, round((time.monotonic()-started)*1000))
            automation.refresh_safely()
            raise HTTPException(502, "답변 연결이 완료되지 않았습니다. 이미 시작한 모델 처리의 사용량은 미확인으로 남겼습니다.") from None


app.include_router(automation_api.create_router(permission, session_for, safe_text, lambda *args: RUNNER.submit(*args)))
app.include_router(hr_document_review_api.create_router(session_for, permission, safe_text))
app.include_router(ai_observe.router(permission, safe_text))
app.include_router(ai_prompts.router(permission, safe_text))
app.include_router(ai_quality.router(permission, safe_text))
