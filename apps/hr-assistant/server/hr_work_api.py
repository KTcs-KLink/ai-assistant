"""Personal chat work, editable documents, and explicit approval requests."""
from dataclasses import asdict
import io
import hmac
from datetime import date, datetime, timedelta, timezone
import json
import os
from typing import Annotated, Literal
from xml.sax.saxutils import escape, quoteattr

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import hr_demo_cases, hr_form_fill, hr_identity, hr_payroll_investigation, hr_memo_report, hr_offboarding_reference, hr_preflight, hr_public_forms
from . import hr_report_document, hr_report_hwp, hr_report_word, hr_reference_forms, hr_runtime, hr_welfare
from . import hr_employee_work as work
from . import hr_work_catalog as catalog
from . import hr_work_media as media
from . import hr_work_store as store
from .benefits_api import current
from .hr_outreach_api import router as outreach_router
from .hr_report_profiles import PROFILES as MEMO_PROFILES


router = APIRouter(prefix='/api/benefits/hr/work',tags=['personal-employee-work'])
router.include_router(outreach_router)
ATTACHMENT_PATH = '/api/benefits/hr/work/attachment'
FORM_DRAFT_PATH = '/api/benefits/hr/work/form-draft'
MEMO_IMAGE_PATH = '/api/benefits/hr/work/memo-report/image'
UPLOAD_PATHS = {ATTACHMENT_PATH, FORM_DRAFT_PATH, MEMO_IMAGE_PATH, '/api/benefits/hr/documents',
                '/api/benefits/hr/work/recruitment/edit-media',
                '/api/benefits/hr/work/recruitment-review/documents', '/api/benefits/hr/careers/applications'}
UPLOAD_LIMIT = media.UPLOAD_LIMIT
MAX_PREVIEW_FIELDS = max(len(template.fields) for template in catalog.FORMS.values())
ItemId = Annotated[str,Field(pattern=r'^[0-9a-f]{32}$')]
Purpose = Literal['ocr','contract','allowance','tax','benefit','expense','leave','minutes','meeting_report','work_report']
Scope = Literal['unknown','non_regular','part_time']


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid',hide_input_in_errors=True)


class Preview(Strict):
    id: ItemId
    template: str = Field(pattern=r'^[a-z_]{2,30}$')
    revision: int = Field(ge=0)
    binding: str = Field(pattern=r'^[0-9a-f]{64}$')
    values: dict[str,str] = Field(max_length=MAX_PREVIEW_FIELDS)
    leave_text: str | None = Field(default=None,min_length=2,max_length=500)
    attendance_text: str | None = Field(default=None,min_length=2,max_length=500)


class Confirmation(Strict):
    revision: int = Field(ge=1)
    confirmed: Literal[True]


class PayrollInvestigationTurn(Strict):
    revision: int = Field(ge=1)
    answer: str | None = Field(default=None, min_length=1, max_length=50)
    want_draft: bool = False


class LeavePlanInput(Strict):
    month: str = Field(pattern=r'^20\d{2}-(0[1-9]|1[0-2])$')
    leave_days: int = Field(strict=True,ge=1,le=5)


class LeavePlanChoice(Strict):
    plan_token: str = Field(min_length=30,max_length=2048)
    option_id: str = Field(pattern=r'^[a-f0-9]{12}$')


class JourneyDraftInput(Strict):
    kind: Literal['return','handover']


class AppointmentTask(Strict):
    completed: bool


class AppointmentInquiry(Strict):
    submission: ItemId
    body: str = Field(min_length=5,max_length=1500)


class MemoReportRequest(Strict):
    profile: str = Field(default=hr_memo_report.AUTO_PROFILE, pattern=r'^[a-z_]{2,30}$')
    memo: str = Field(min_length=1, max_length=hr_memo_report.MEMO_LIMIT)
    use_ai: Literal[True]


def memo_report_owner(session):
    if session.get('personal_identity'):
        return hr_identity.principal(session)
    if session.get('mode') in {'demo', 'reference'} and os.getenv('KLINK_MEMO_REPORT_DEMO') == '1':
        return None
    raise HTTPException(403, '개인 계정으로 로그인하면 메모로 보고서를 작성할 수 있어요.')


@router.get('/memo-report/profiles')
def memo_profiles(session=Depends(current)):
    owner = memo_report_owner(session)
    return dict(access='personal' if owner else 'preview',
                profiles=[dict(id=key, **asdict(profile)) for key, profile in MEMO_PROFILES.items()])


@router.post('/memo-report/draft')
async def memo_report(payload: MemoReportRequest, response: Response, session=Depends(current)):
    owner = memo_report_owner(session)
    if payload.profile != hr_memo_report.AUTO_PROFILE and payload.profile not in MEMO_PROFILES:
        raise HTTPException(404, '메모로 작성할 보고서 양식을 찾지 못했어요.')
    hr_runtime.limit('memo_report', owner['id'] if owner else 'isolated-preview', 12, 300)
    account_fields = await run_in_threadpool(store.memo_report_identity, owner) if owner else None
    result = await run_in_threadpool(hr_memo_report.draft, payload.profile, payload.memo,
                                     account_fields=account_fields)
    profile = result['profile']
    values = work.verify_fields(profile, result.pop('values'))
    draft = store.make_draft(profile, values)
    original_word = await run_in_threadpool(hr_report_word.prepare, profile, values)
    original_hwp = await run_in_threadpool(hr_report_hwp.prepare, profile, values)
    response.headers['Cache-Control'] = 'no-store'
    return dict(**result, title=draft['title'], fields=draft['fields'],
                draft=store.bound_draft(owner, draft) if owner else None,
                original_word=original_word, original_hwp=original_hwp)


@router.post('/memo-report/image')
async def read_memo_image(file: Annotated[UploadFile, File()], session=Depends(current)):
    owner = memo_report_owner(session)
    hr_runtime.limit('memo_report_image', owner['id'] if owner else 'isolated-preview', 12, 300)
    try:
        data = await file.read(media.MAX_DOC + 1)
        if len(data) > media.MAX_DOC:
            raise HTTPException(413, '메모 이미지는 5MB 이하로 올려 주세요.')
        return await run_in_threadpool(hr_memo_report.image_memo, file.filename or '', data)
    finally:
        await file.close()


def context(session):
    as_of=work.today()
    return work.WorkContext(session,hr_identity.principal(session),'',as_of.strftime('%Y-%m'),as_of)


class WelfareProfile(Strict):
    consent: bool = Field(strict=True)
    facts: hr_welfare.Facts


@router.get('/welfare-profile')
def get_welfare_profile(session=Depends(current)):
    hr_identity.principal(session)
    return hr_welfare.profile(session)


@router.put('/welfare-profile')
def put_welfare_profile(payload: WelfareProfile, session=Depends(current)):
    return hr_welfare.save_profile(session, payload.facts, payload.consent)


@router.get('/catalog')
def get_catalog(session=Depends(current)):
    identity = hr_identity.principal(session)
    from . import hr_data_policy
    staff = hr_data_policy.demo_reviewer(identity['username'])
    return {**catalog.catalog(staff=staff), 'workspace_actions': catalog.workspace_actions(staff=staff),
            'calculation_examples': hr_demo_cases.catalog(identity)}


@router.post('/leave-plans')
def plan_leave(payload: LeavePlanInput, session=Depends(current)):
    from . import hr_leave_planner
    ctx = context(session)
    hr_runtime.limit('leave_planner',ctx.identity['id'],30,60)
    return hr_leave_planner.reply(ctx,payload.month,payload.leave_days)


@router.post('/leave-plans/draft')
def plan_leave_draft(payload: LeavePlanChoice, session=Depends(current)):
    from . import hr_leave_planner
    return hr_leave_planner.draft(context(session),payload.plan_token,payload.option_id)


@router.get('/templates/{template}')
def get_template(template: str, response: Response, session=Depends(current)):
    ctx=context(session)
    if template not in catalog.FORMS:
        raise HTTPException(404,'작성 양식을 찾지 못했어요.')
    if template == hr_payroll_investigation.TEMPLATE:
        raise HTTPException(422, '수당 차이 조사를 시작한 뒤 결과에서 급여 확인 요청서를 열어 주세요.')
    if template in catalog.MEMO_REPORTS:
        response.headers['Cache-Control'] = 'no-store'
    return store.bound_draft(ctx.identity,work.template_draft(ctx,template)['draft'])


@router.post('/payroll-investigations/{investigation_id}/continue')
def continue_payroll_investigation(investigation_id: ItemId, payload: PayrollInvestigationTurn, session=Depends(current)):
    ctx = context(session)
    hr_runtime.limit('payroll_investigation', ctx.identity['id'], 30, 60)
    if payload.answer is not None and payload.want_draft:
        raise HTTPException(422, '먼저 확인할 시간을 입력한 다음 조사 결과를 검토해 주세요.')
    result = hr_payroll_investigation.continue_investigation(ctx, investigation_id, payload.revision,
                                                          answer=payload.answer, want_draft=payload.want_draft)
    return store.bind_reply(ctx.identity, result)


@router.post('/form-draft')
async def fill_form(text: Annotated[str,Form(max_length=hr_form_fill.MAX_TEXT)]='',
                    target: Annotated[str,Form(max_length=64)]='',
                    previous: Annotated[str,Form(max_length=24000)]='',
                    automatic: Annotated[bool,Form()]=False,
                    file: Annotated[UploadFile | None,File()]=None,
                    session=Depends(current)):
    if automatic and (target or previous or file is not None):
        raise HTTPException(422, '자동 작성에는 채팅에 입력한 내용을 보내 주세요.')
    if session["mode"] == "supabase" and file is None and target in {"", "employee:benefit_request"} and hr_welfare.choose(text) == "benefit_request":
        from . import hr_tools
        if blocked := hr_preflight.blocked(text):
            raise HTTPException(422, blocked.text)
        hr_runtime.limit("work_form_draft", str(id(session)), 30, 60)
        outcome = await run_in_threadpool(hr_tools.execute_tool, session, text, None, "work:benefit_request")
        return dict(kind="employee", target="employee:benefit_request", fields={}, result=outcome["result"])
    ctx=context(session)
    hr_runtime.limit('work_form_draft',ctx.identity['id'],30,60)
    prior = None
    if previous:
        try:
            prior = json.loads(previous)
        except (ValueError, RecursionError):
            raise HTTPException(422, '이전 작성 내용을 확인하지 못했어요. 양식을 다시 열어 주세요.') from None
        if not isinstance(prior, dict):
            raise HTTPException(422, '이전 작성 내용을 확인하지 못했어요. 양식을 다시 열어 주세요.')
    if file is None:
        return await run_in_threadpool(hr_form_fill.prepare,ctx,text,target,previous=prior,automatic=automatic)
    try:
        data=await file.read(media.MAX_DOC+1)
        if len(data)>media.MAX_DOC:
            raise HTTPException(413,'문서와 이미지는 5MB 이하로 올려 주세요.')
        return await run_in_threadpool(hr_form_fill.prepare,ctx,text,target,file.filename or '',data,previous=prior)
    finally:
        await file.close()


@router.get('/public-forms/{key}')
def download_public_form(key: str):
    try:
        path, content = hr_public_forms.public_file(key)
    except HTTPException as error:
        if error.status_code == 503 and (source := hr_public_forms.publisher_download(key)):
            return RedirectResponse(source,headers={'Cache-Control':'no-store'})
        raise
    media_type = {
        '.pdf': 'application/pdf', '.hwp': 'application/x-hwp', '.hwpx': 'application/hwp+zip',
        '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    }[path.suffix]
    return Response(content, media_type=media_type, headers={
        'Content-Disposition': f'attachment; filename="{path.name}"',
        'X-Content-Type-Options': 'nosniff',
    })


@router.post('/preview')
def preview(payload: Preview,response: Response,session=Depends(current)):
    ctx=context(session)
    if payload.template not in catalog.FORMS:
        raise HTTPException(404,'작성 양식을 찾지 못했어요.')
    catalog.require_template_access(payload.template, ctx.identity)
    if not hmac.compare_digest(payload.binding,store.draft_binding(ctx.identity,payload.id,payload.template)):
        raise HTTPException(403,'로그인한 계정에서 연 작성표만 저장할 수 있어요. 작성표를 다시 열어 주세요.')
    inputs=payload.values
    if payload.attendance_text is not None:
        if payload.template != 'attendance_fix' or payload.leave_text is not None:
            raise HTTPException(422,'근태 정정 신청서에서만 출퇴근 시각을 보완할 수 있어요.')
        if blocked := hr_preflight.blocked(payload.attendance_text):
            raise HTTPException(422,blocked.text)
        from . import hr_attendance
        fields=hr_attendance.chat_values(payload.attendance_text,ctx.as_of,inputs)
        if not fields:
            raise HTTPException(422,'대상일, 출근·퇴근 시각, 휴게시간 또는 신청 사유를 알려 주세요. 예: 퇴근 18:00')
        inputs={**inputs, **fields}
    if payload.leave_text is not None:
        if payload.template != 'leave_request' or inputs.get('leave_kind','').strip() != '연차':
            raise HTTPException(422,'연차 신청서에서만 채팅으로 날짜와 사유를 바꿀 수 있어요.')
        if blocked := hr_preflight.blocked(payload.leave_text):
            raise HTTPException(422,blocked.text)
        fields=work.leave_chat_values(payload.leave_text,ctx.as_of)
        if not fields or not any(fields.values()):
            raise HTTPException(422,'날짜는 ‘11월 26일’, 사유는 ‘사유는 개인 일정’처럼 알려 주세요.')
        inputs={**inputs, **fields}
    memo_report = payload.template in catalog.MEMO_REPORTS
    if memo_report:
        inputs = {**inputs, **store.memo_report_identity(ctx.identity)}
    values=work.verify_fields(payload.template,inputs)
    if payload.template in catalog.REPORTS and values.get('transcript'):
        report = media.report_reply(ctx, payload.template, values['transcript'])
        generated = {row['key']: row['value'] for row in report['draft']['fields']}
        values.update(transcript=generated['transcript'], note=generated['note'])
        for key in ('subject', 'day', 'participants'):
            if generated.get(key):
                values.setdefault(key, generated[key])
    issues = (hr_report_document.requirements(payload.template, values)
              if memo_report else work.validation(ctx, payload.template, values,exclude_item=payload.id,item_id=payload.id))
    if payload.template == hr_payroll_investigation.TEMPLATE and issues:
        raise HTTPException(422, ' '.join(issues))
    item=store.preview(ctx.identity,payload.id,payload.template,values,payload.revision)
    result = dict(item=item, issues=issues, submittable=not issues and bool(item['approval_line']))
    if memo_report:
        response.headers['Cache-Control'] = 'no-store'
        result['original_word'] = hr_report_word.prepare(payload.template, item['values'])
        result['original_hwp'] = hr_report_hwp.prepare(payload.template, item['values'])
    return result


@router.get('/items/{item_id}')
def item(item_id: str,session=Depends(current)):
    return store.get(hr_identity.principal(session),item_id)


@router.get('/items/{item_id}/draft')
def resume(item_id: str,response: Response,session=Depends(current)):
    identity=hr_identity.principal(session)
    value=store.get(identity,item_id)
    if value['status'] not in {'draft','returned'}:
        raise HTTPException(409,'작성 중이거나 보완 요청된 문서만 수정할 수 있어요.')
    template, values = value['template'], value['values']
    if template in catalog.MEMO_REPORTS:
        values = {**values, **store.memo_report_identity(identity)}
        response.headers['Cache-Control'] = 'no-store'
    draft = dict(store.make_draft(template,values),id=value['id'],revision=value['revision'])
    if 'return_feedback' in value:
        draft['return_feedback'] = value['return_feedback']
    return store.bound_draft(identity,draft)


@router.get('/items/{item_id}/execution')
def leave_execution(item_id: str, session=Depends(current)):
    from . import hr_leave_execution
    return hr_leave_execution.inspect(context(session), item_id)


@router.get('/items/{item_id}/journey')
def absence_journey(item_id: str,session=Depends(current)):
    from . import hr_absence_journey
    return hr_absence_journey.inspect(context(session),item_id)


@router.post('/items/{item_id}/journey/draft')
def absence_journey_draft(item_id: str,payload: JourneyDraftInput,session=Depends(current)):
    from . import hr_absence_journey
    return hr_absence_journey.linked_draft(context(session),item_id,payload.kind)


@router.post('/items/{item_id}/execution/repair')
def repair_leave_execution(item_id: str, payload: Confirmation, session=Depends(current)):
    from . import hr_leave_execution
    ctx = context(session)
    hr_runtime.limit('leave_execution_repair',ctx.identity['id'],12,60)
    return hr_leave_execution.repair(ctx,item_id,payload.revision)


@router.post('/items/{item_id}/submit')
def submit(item_id: str,payload: Confirmation,session=Depends(current)):
    ctx=context(session)

    def confirm(template,values,conn):
        try:
            issues=work.validation(ctx,template,work.verify_fields(template,values),conn,exclude_item=item_id,item_id=item_id)
        except work.calculation_data.DataUnavailable as error:
            raise HTTPException(422,str(error)) from None
        if issues:
            raise HTTPException(422,' '.join(issues))

    return store.submit(ctx.identity,item_id,payload.revision,confirm)


@router.post('/items/{item_id}/cancel')
def cancel(item_id: str,payload: Confirmation,session=Depends(current)):
    return store.cancel(hr_identity.principal(session),item_id,payload.revision)


@router.get('/alerts')
def alerts(session=Depends(current)):
    return dict(items=work.alerts_for(context(session)),synthetic=True)


@router.get('/appointments')
def appointments(session=Depends(current)):
    from . import hr_appointment_ops
    return hr_appointment_ops.employee_board(hr_identity.principal(session))


@router.get('/appointments/inquiries')
def appointment_inquiries(session=Depends(current)):
    from operations import hr_appointment_cases

    return dict(items=hr_appointment_cases.listing(hr_identity.principal(session)),synthetic=True)


@router.post('/appointments/{item_id}/inquiries',status_code=201)
def appointment_inquiry(item_id: ItemId,payload: AppointmentInquiry,session=Depends(current)):
    from operations import hr_appointment_cases
    from . import hr_appointment_ops

    identity = hr_identity.principal(session)
    return hr_appointment_cases.create(identity,hr_appointment_ops.employee_plan(identity,item_id),
                                       payload.submission,payload.body)


@router.put('/appointments/{item_id}/tasks/{task}')
def appointment_task(item_id: ItemId,task: Literal['read_notice','prepare_handover'],payload: AppointmentTask,
                     session=Depends(current)):
    from . import hr_appointment_ops

    return dict(tasks=hr_appointment_ops.set_employee_task(hr_identity.principal(session),item_id,task,payload.completed))


def approved_appointment(session, item_id):
    from . import hr_appointment_ops

    plan = hr_appointment_ops.employee_plan(hr_identity.principal(session),item_id)
    if not hr_appointment_ops.approved_posting(plan):
        raise HTTPException(409,'승인된 후 반영이 예약됐거나 반영된 발령만 저장할 수 있어요.')
    return plan


@router.get('/appointments/{item_id}/document')
def appointment_document(item_id: ItemId,session=Depends(current)):
    from operations.public_form_pdf import render_appointment

    plan = approved_appointment(session,item_id)
    return Response(render_appointment(plan), media_type='application/pdf',
                    headers={'Content-Disposition':'attachment; filename="my-appointment-notice.pdf"',
                             'Cache-Control':'no-store'})


@router.get('/appointments/{item_id}/calendar')
def appointment_calendar(item_id: ItemId,
                         handover_on: Annotated[str | None,Query(pattern=r'^[0-9]{4}-[0-9]{2}-[0-9]{2}$')]=None,
                         session=Depends(current)):
    plan = approved_appointment(session,item_id)
    events = [('effective','인사발령일',date.fromisoformat(plan['effective_on']))]
    if handover_on is not None:
        try:
            events.append(('handover','인수인계 예정일',date.fromisoformat(handover_on)))
        except ValueError:
            raise HTTPException(422,'인수인계 예정일을 확인해 주세요.') from None
    if any(day == date.max for _,_,day in events):
        raise HTTPException(422,'캘린더에 저장할 수 있는 날짜를 입력해 주세요.')
    stamp = datetime.fromisoformat(plan['approved_at']).astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    lines = ['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//KTCS//KLINK HR Demo//KO','CALSCALE:GREGORIAN']
    for key,title,day in events:
        start = day.isoformat().replace('-','')
        end = (day + timedelta(days=1)).isoformat().replace('-','')
        lines.extend(['BEGIN:VEVENT',f'UID:{item_id}-{key}@klink.local',f'DTSTAMP:{stamp}',
                      f'DTSTART;VALUE=DATE:{start}',f'DTEND;VALUE=DATE:{end}',
                      f'SUMMARY:{title} · K:LINK 시연','CLASS:PRIVATE','TRANSP:TRANSPARENT','END:VEVENT'])
    return Response('\r\n'.join(lines + ['END:VCALENDAR','']),media_type='text/calendar',
                    headers={'Content-Disposition':'attachment; filename="my-appointment.ics"',
                             'Cache-Control':'no-store'})


@router.get('/dashboard')
def dashboard(response: Response, session=Depends(current)):
    response.headers['Cache-Control'] = 'no-store'
    ctx = context(session)
    items = store.listing(ctx.identity)
    leave = None
    try:
        balance = ctx.leave_balance()
    except work.calculation_data.DataUnavailable:
        pass
    else:
        if totals := balance['totals']:
            leave = dict(as_of=balance['as_of'], days=work.hr_leave_balance.days_text(
                totals['remaining_minutes'], totals['standard_day_minutes']))
    return dict(
        account_id=ctx.identity['username'], leave=leave,
        pending=sum(item['status']=='submitted' for item in items),
        returned=sum(item['status']=='returned' for item in items),
        alerts=work.alerts_for(ctx, items=items, actionable_only=True)[:4],
        recent=[{key: item[key] for key in ('id', 'title', 'status_label', 'updated_at')} for item in items[:4]],
    )


@router.post('/attachment')
async def attachment(file: Annotated[UploadFile,File()], purpose: Annotated[Purpose,Form()],
                     scope: Annotated[Scope,Form()]='unknown', consent: Annotated[Literal['yes','no'],Form()]='no',
                     analysis_consent: Annotated[Literal['yes','no'],Form()]='no', session=Depends(current)):
    ctx=context(session)
    hr_runtime.limit('work_attachment',ctx.identity['id'],10,300)
    try:
        data=await file.read(media.MAX_AUDIO+1)
        if len(data)>media.MAX_AUDIO:
            raise HTTPException(413,'첨부 파일 크기 한도를 넘었어요.')
        result=await run_in_threadpool(media.process,ctx,file.filename or '',data,purpose,scope,consent=='yes',analysis_consent=='yes')
        return store.bind_reply(ctx.identity,result)
    finally:
        await file.close()


def document_lines(value,identity,issued=False,include_fields=True):
    spec=catalog.FORMS[value['template']]
    form=hr_public_forms.public_form('chat', value['template']) if not issued else None
    lines=[spec.title.replace(' 발급 신청서','')+' 발급 처리 내역' if issued else value['title'] if value['template']=='benefit_request' else spec.title,
           'K:Link 로컬 시연 처리 기록' if issued else '별첨 · 작성자가 입력한 내용',
           '작성 계정: '+identity['username'], '문서번호: '+value['id'], '상태: '+value['status_label'],'']
    if form:
        label = '공개 서식 기반' if form['kind'] == 'adapted' else '공개 서식 참고'
        lines.extend([label+' · '+form['title'], form['links'][0]['href'], ''])
    if issued:
        profile=store.records(identity,'profile')
        lines.extend(['성명: '+identity['name'],'소속: '+profile['department'],'입사일: '+profile['joined']])
        if value['template']=='income_cert':
            year=int(value['values']['year'])
            income=next((row for row in store.records(identity,'annual_income') if row['year']==year),None)
            if not income:
                raise HTTPException(503,'시연 발급본의 원장을 다시 확인해야 해요.')
            lines.extend(['귀속 연도: '+str(year),'총 지급액: '+work.won(income['gross']),'원천징수액: '+work.won(income['withholding'])])
    if value['template']=='benefit_request':
        lines.extend(['한전 원문 참고 · 직원 시연 DB 검토 기록' if value.get('local_review_enabled') else '한전 원문 참고 작성 초안',
                      '회사 적용·공식 서식·실제 접수 경로 확인 필요', ''])
    elif spec.reviewers:
        lines.extend(['시연 결재선: '+' → '.join(spec.reviewers),''])
    fields=value['values']
    if value['template'] in catalog.REPORTS and fields.get('transcript'):
        grouped=media.classify_lines(media.source_lines(fields['transcript']))
        lines.append('논의 및 후속 업무')
        for key,label in media.REPORT_GROUPS.items():
            lines.extend([label,*('- '+entry for entry in grouped[key])])
            if not grouped[key]:
                lines.append('전사문에서 미확인')
        lines.append('')
    if include_fields:
        for part in spec.fields:
            if part.key == 'note' and value['template'] in catalog.REPORTS and fields.get('transcript'):
                continue  # The full report projection is already printed above.
            values=fields.get(part.key,'미입력').splitlines() or ['']
            lines.extend([part.label+': '+values[0],*values[1:]])
    return lines


def certificate(lines, title='K:LINK 시연 증명서', *, source_links=()):
    from operations.pdf_runtime import korean_font
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

    try:font=korean_font()
    except ValueError as error:raise HTTPException(503,str(error)) from None
    output=io.BytesIO()
    document=SimpleDocTemplate(output,pagesize=(595,842),leftMargin=52,rightMargin=52,topMargin=60,bottomMargin=52,
                              title=title,author='K:LINK')
    normal=ParagraphStyle('certificate',fontName=font,fontSize=11,leading=19,wordWrap='CJK')
    title=ParagraphStyle('certificate-title',parent=normal,fontSize=20,leading=28,spaceAfter=12)
    story=[Paragraph(escape(line),title if index==0 else normal) if line else Spacer(1,19)
           for index,line in enumerate(lines)]
    if source_links:
        story.extend([Spacer(1, 19), Paragraph('공개 서식 출처', normal)])
        for link in source_links:
            if link['href'].startswith(('https://', 'http://')):
                href, label = quoteattr(link['href']), escape(link['title'])
                story.append(Paragraph(f'<link href={href} color="#17476B">{label}</link>', normal))
    document.build(story)
    return output.getvalue()


@router.post('/offboarding/review', dependencies=[Depends(current)])
def review_offboarding_document(payload: hr_offboarding_reference.Document, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    values = hr_offboarding_reference.document_values(payload)
    return {'values': hr_offboarding_reference.rephrase_values(payload.template, values)}


def reference_session(session=Depends(current)):
    if session['mode'] != 'reference':
        raise HTTPException(403, '공개 자료 이용 화면에서 작성 양식을 열어 주세요.')
    return session


@router.post('/reference-form/prepare', dependencies=[Depends(reference_session)])
def prepare_reference_form(payload: hr_reference_forms.Selection, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return hr_reference_forms.prepare(payload.target, payload.text)


@router.post('/reference-form/review', dependencies=[Depends(reference_session)])
def review_reference_form(payload: hr_reference_forms.Values, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    return hr_reference_forms.review(payload.target, payload.values)


@router.post('/reference-form/download', dependencies=[Depends(reference_session)])
def download_reference_form(payload: hr_reference_forms.Values):
    draft = hr_reference_forms.review(payload.target, payload.values, rephrase=False)
    lines = [draft['title'], 'K:LINK 작성 초안', '채팅과 작성표에서 확인한 내용', '']
    if form := draft['public_form']:
        lines.extend([form['title'], form['note'], *[link['href'] for link in form['links']], ''])
    for section in draft['sections']:
        lines.extend([section['title'], *section['lines'], ''])
    groups: dict[str, list[tuple[str, str]]] = {}
    for row in draft['fields']:
        if row['value'] and row['key'] != 'transcript':
            groups.setdefault(row['section'] or '기재 사항', []).append((row['label'], hr_reference_forms.text_value(row)))
    body = [hr_report_document.word_paragraph(line, kind='title' if i == 0 else 'body')
            for i, line in enumerate(lines)]
    for title, rows in groups.items():
        body.append(hr_report_document.word_paragraph(title, kind='heading'))
        body.append(hr_report_document.word_table(rows, (2600, 6600)))
    content = hr_report_document.word_package(''.join(body))
    return Response(content, media_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document', headers={
        'Content-Disposition': f'attachment; filename="klink-{payload.target.split(":")[1]}-draft.docx"',
        'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
    })


@router.post('/offboarding/document', dependencies=[Depends(current)])
def download_offboarding_document(payload: hr_offboarding_reference.Document):
    from operations.public_form_pdf import render

    values, employee, lines = hr_offboarding_reference.validated_document(payload)
    form = hr_public_forms.public_form('chat', payload.template)
    annex = certificate(lines, title=hr_offboarding_reference.TITLES[payload.template], source_links=form['links'])
    content = render(payload.template, values, employee, annex,
                     caption='K:LINK 작성 초안 · 공개 원본 · 별첨 작성 내역 포함')
    filename = f'klink-offboarding-{payload.template}.pdf'
    return Response(content, media_type='application/pdf', headers={
        'Content-Disposition': f'attachment; filename="{filename}"',
        'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
    })


@router.get('/items/{item_id}/download')
def download(item_id: str, session=Depends(current),
             format: Literal['default', 'public-pdf', 'source-pdf','pdf','source-hwp', 'receipt'] = 'default'):
    identity = hr_identity.principal(session)
    value = store.get(identity, item_id)
    template = value['template']
    transcript_profile = hr_report_hwp.TRANSCRIPT_PROFILES.get(template)
    if transcript_profile and value['values'].get('transcript') and format in {'default', 'source-hwp'}:
        values = dict(value['values'], **store.memo_report_identity(identity))
        grouped = media.classify_lines(media.source_lines(values['transcript']))
        discussion_key = 'activities' if template == 'meeting_report' else 'discussion'
        values[discussion_key] = '\n'.join(grouped['discussion'])
        values['decisions'] = '\n'.join(grouped['decisions'])
        values['actions'] = '\n'.join(grouped['actions'])
        try:
            content = hr_report_hwp.render(transcript_profile, values)
        except hr_report_hwp.OriginalFormUnavailable as error:
            raise HTTPException(503, str(error)) from None
        return Response(content, media_type='application/x-hwp', headers={
            'Content-Disposition': f'attachment; filename="klink-{template}-original.hwp"',
            'Cache-Control': 'no-store',
        })
    if format == 'source-hwp':
        if template not in catalog.MEMO_REPORTS:
            raise HTTPException(404, '원본 한글 양식 기입본을 제공하는 보고서만 받을 수 있어요.')
        issues = hr_report_document.requirements(template, value['values'])
        if issues:
            raise HTTPException(409, ' '.join(issues))
        try:
            content = hr_report_hwp.render(template, value['values'])
        except hr_report_hwp.OriginalFormUnavailable as error:
            raise HTTPException(503, str(error)) from None
        return Response(content, media_type='application/x-hwp', headers={
            'Content-Disposition': f'attachment; filename="klink-{template}-original.hwp"',
            'Cache-Control': 'no-store',
        })
    if template in catalog.MEMO_REPORTS and format in {'default', 'pdf'}:
        issues = hr_report_document.requirements(template, value['values'])
        if issues:
            raise HTTPException(409, ' '.join(issues))
        is_pdf = format == 'pdf'
        try:
            content = (hr_report_document.pdf_report if is_pdf else hr_report_word.render)(
                template, value['values'])
        except hr_report_word.WordFormUnavailable as error:
            raise HTTPException(503, str(error)) from None
        except ValueError:
            raise HTTPException(503, '보고서에 사용할 글꼴을 확인해 주세요.') from None
        kind = 'application/pdf' if is_pdf else hr_report_word.WORD_MIME
        extension = 'pdf' if is_pdf else 'docx'
        return Response(content, media_type=kind, headers={
            'Content-Disposition': f'attachment; filename="klink-{template}.{extension}"',
            'Cache-Control': 'no-store',
        })
    if format == 'pdf':
        raise HTTPException(404, '메모로 작성한 보고서에 제공하는 PDF입니다.')
    form = hr_public_forms.public_form('chat', template, value['values']) or {}
    status = form.get('asset_status')
    if format == 'receipt' or (format == 'default' and value['status'] == 'issued' and (template == 'income_cert' or not form.get('original'))):
        if value['status'] != 'issued':
            raise HTTPException(404, '발급 처리 내역이 없습니다.')
        content = certificate(document_lines(value, identity, issued=True), title='시연 발급 처리 내역')
        name = f'{template}-processing-receipt.pdf'
        content_type = 'application/pdf'
    elif status == 'unavailable':
        raise HTTPException(503, '보관 원본의 파일 또는 버전을 확인해 주세요.')
    elif status == 'fillable_original':
        from operations.public_form_pdf import render

        profile = store.records(identity, 'profile', default={})
        employee = dict(name=identity['name'], department=profile.get('department',''), role=profile.get('role',''))
        annex = certificate(document_lines(value, identity), title=value['title']+' · 별첨', source_links=form['links'])
        if template in hr_public_forms.CHAT_PDF_CELLS:
            from operations.original_form_pdf import render as render_cells
            key = form['original']['href'].removeprefix(hr_public_forms.FILE_ROUTE)
            content = render_cells(key, value['values'], employee, annex)
        else:
            content = render(template, value['values'], employee, annex)
        name, content_type = f'{template}-filled.pdf', 'application/pdf'
    elif format != 'default':
        raise HTTPException(404, '이 업무에서 기입할 수 있는 공개 원본 PDF를 확인하지 못했어요.')
    elif status == 'fillable_hwp':
        from .hr_original_report import render_report

        profile = store.records(identity, 'profile', default={})
        if template in hr_public_forms.NATIVE_CHAT_HWP:
            from .hr_native_forms import native_hwp
            content = native_hwp(template,value['values'],identity['name'],profile.get('department',''))
        else:
            content = render_report(template, value['values'], identity['name'], profile.get('department', ''))
        name, content_type = f'{template}-filled.hwp', 'application/x-hwp'
    elif status == 'fillable_xlsx':
        from .hr_native_forms import training_xlsx
        profile = store.records(identity, 'profile', default={})
        content = training_xlsx(value['values'], dict(name=identity['name'],department=profile.get('department','')))
        name = f'{template}-filled.xlsx'
        content_type = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    elif status == 'retained_original':
        return download_public_form(form['original']['href'].removeprefix(hr_public_forms.FILE_ROUTE))
    else:
        raise HTTPException(404, '이 업무와 용도가 일치하는 배포 원본을 확인하지 못했어요.')
    return Response(content, media_type=content_type, headers={
        'Content-Disposition': f'attachment; filename="{name}"', 'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff'})
