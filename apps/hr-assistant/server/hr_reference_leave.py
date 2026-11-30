"""Prepare and check D01-05 drafts using only the user's inputs and public sources."""
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from operations import public_form_pdf

from . import calculation_rules, hr_leave_workflow, hr_public_forms, hr_runtime, hr_work_catalog
from . import hr_employee_work as work
from .benefits_api import current
from .hr_work_api import certificate


Template = Literal['leave_request', 'leave_of_absence', 'return_to_work']
Intent = Literal['check', 'draft']
TEMPLATES = {'leave_request', 'leave_of_absence', 'return_to_work'}
UNITS = {'종일': '종일', '오전반차': '오전 반차', '오후반차': '오후 반차', '시간연차': '시간 연차'}
UNVERIFIED = {
    'leave_request': ['실제 근무일과 기존 신청·일정의 충돌', '휴가 유형별 자격·증빙과 회사 규정 적용'],
    'leave_of_absence': ['재직 상태와 기존 휴가·휴직 신청', '휴직 사유별 자격·기간 한도·증빙'],
    'return_to_work': ['승인된 휴직 내역', '복직일과 회사에서 요구하는 절차·증빙'],
}
BASE = '/api/benefits/hr/reference-leave'
router = APIRouter(prefix=BASE, tags=['reference-leave'])


class DraftInput(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    template: Template
    intent: Intent = 'draft'
    values: dict[str, Annotated[str, Field(max_length=1600)]] = Field(max_length=8)


def evaluate(data: DraftInput) -> dict:
    template = data.template
    spec = hr_work_catalog.FORMS[template]
    raw_unit = data.values.get('leave_unit', '').strip()
    values = {**data.values}
    if raw_unit.replace(' ', '') in UNITS:
        values['leave_unit'] = UNITS[raw_unit.replace(' ', '')]
    values = work.verify_fields(template, values)
    kind, unit, minutes = (values.get(key, '') for key in ('leave_kind', 'leave_unit', 'leave_minutes'))
    first, last = values.get('start'), values.get('end')
    missing = [field.label for field in spec.fields if field.required and not values.get(field.key)
               and (data.intent == 'draft' or field.key != 'reason')]
    checked, issues = [], []
    if first and last:
        days = (date.fromisoformat(last) - date.fromisoformat(first)).days + 1
        checked.append(f'입력한 기간은 양 끝 날짜를 포함해 {days}일입니다. 근무일 수는 별도 확인이 필요합니다.')
    elif values.get('day'):
        checked.append(f"입력한 복직일은 {values['day']}입니다.")

    unverified = list(UNVERIFIED[template])
    if template == 'leave_request' and kind == '연차':
        unverified.insert(0, '본인 연차 잔여분과 사용 기한')
        if not unit:
            missing.append('연차 사용 구분')
        elif unit not in UNITS.values():
            issues.append('연차 사용 구분에서 종일·오전 반차·오후 반차·시간 연차 중 선택해 주세요.')
        elif unit != '종일' and first and last and first != last:
            issues.append('반차나 시간 연차를 쓸 날짜는 하루씩 입력해 주세요.')
        if unit == '시간 연차':
            unverified.append('하루 소정근로시간과 시간 연차 사용 가능 여부')
            if not minutes:
                missing.append('시간 연차 사용시간(분)')
            else:
                try:
                    increment = calculation_rules.load()['parameters']['leave_unit_minutes']
                except calculation_rules.RulesUnavailable:
                    unverified.append('한전 참고 규정의 시간 연차 사용 단위')
                else:
                    if int(minutes) % increment:
                        issues.append(f'한전 참고 규정의 시간 연차 사용 단위는 {increment}분입니다. 입력 시간을 확인해 주세요.')
                    else:
                        checked.append(f'{minutes}분은 한전 참고 규정의 {increment}분 사용 단위에 맞습니다.')
        elif unit and minutes:
            issues.append('시간 연차를 선택했을 때만 사용시간(분)을 입력해 주세요.')
    elif unit or minutes:
        issues.append('연차 사용 구분과 시간 입력은 휴가 유형이 연차일 때 작성해 주세요.')

    source_template = 'leave_of_absence' if template == 'return_to_work' else template
    labels = hr_public_forms.section_labels('chat', template)
    fields = [
        dict(key=field.key, label='연차 사용 구분' if field.key == 'leave_unit' else '복직일' if field.key == 'day' else field.label,
             kind=field.kind, required=field.required, value=values.get(field.key, ''), section=labels.get(field.key))
        for field in spec.fields
    ]
    return dict(template=template, intent=data.intent, title=spec.title, fields=fields, missing=missing, issues=issues,
                checked=checked, unverified=unverified,
                sources=hr_leave_workflow.references(kind, source_template),
                public_form=hr_public_forms.public_form('chat', template),
                employee_records_used=False, eligibility_verified=False, submitted=False)


def from_question(question: str, task: str) -> dict:
    intent = 'check' if task == 'leave_check' else 'draft'
    if intent == 'check':
        template = ('return_to_work' if '복직' in question else
                    'leave_of_absence' if '휴직' in question and '휴가·휴직' not in question else 'leave_request')
    else:
        template = task
    try:
        if template == 'return_to_work':
            values = work.upper_fields(question, hr_work_catalog.FORMS[template].fields)
            extracted = work.leave_chat_values(question, work.today())
            if not values.get('day') and extracted.get('start') and extracted.get('start') == extracted.get('end'):
                values['day'] = extracted['start']
            kind = hr_leave_workflow.leave_kind(question, 'leave_of_absence')
            if kind:
                values.setdefault('leave_kind', kind)
            if extracted.get('reason'):
                values.setdefault('reason', extracted['reason'])
        else:
            values = hr_leave_workflow.chat_values(question, work.today(), template)
        result = evaluate(DraftInput(template=template, intent=intent, values=values))
    except HTTPException as error:
        if error.status_code != 422:
            raise
        result = evaluate(DraftInput(template=template, intent=intent, values={}))
        result['issues'] = [str(error.detail)]
    return dict(action='reference_leave', result=result)


def require_reference(session: dict):
    if session['mode'] != 'reference':
        raise HTTPException(403, '자료 이용 접속을 확인해 주세요.')
    hr_runtime.limit('reference_leave', str(id(session)), 30, 60)


@router.post('/check')
def check_draft(data: DraftInput, session=Depends(current)):
    require_reference(session)
    return evaluate(data)


@router.post('/download/{format}')
def download_draft(format: Literal['docx', 'pdf'], data: DraftInput, session=Depends(current)):
    require_reference(session)
    draft = evaluate(data.model_copy(update={'intent': 'draft'}))
    if draft['issues']:
        raise HTTPException(422, ' '.join(draft['issues']))

    title = draft['title'] + ' 초안'
    form = draft['public_form']
    lines = [title, '작성 초안 · 미제출', '성명·소속·직위는 직접 기입할 수 있도록 비워 두었습니다.']
    if form:
        lines.extend(['공개 서식 출처 – ' + form['title'], form['links'][0]['href']])
    if draft['missing']:
        lines.append('미입력 필수 항목 – ' + ', '.join(draft['missing']))
    fields = {field['key']: field['value'] for field in draft['fields']}
    sections = {'신청자': [('성명', ''), ('소속', ''), ('직위', '')]}
    for field in draft['fields']:
        if data.template == 'leave_request' and fields['leave_kind'] != '연차' and field['key'] in {'leave_unit', 'leave_minutes'}:
            continue
        sections.setdefault(field['section'] or '신청 내용', []).append((field['label'], field['value']))
    if format != 'pdf':
        raise HTTPException(404, '작성 가능한 배포 원본은 PDF입니다.')
    for section, rows in sections.items():
        lines.extend(['', section, *(label + '  ' + value for label, value in rows)])
    annex = certificate(lines, title=title, source_links=form['links'] if form else [])
    content = public_form_pdf.render(data.template, fields, dict(name='', department='', role=''), annex,
                                     caption='K:LINK 작성 초안 · 미제출 · 공개 원본에 기입')
    media_type = 'application/pdf'
    return Response(content, media_type=media_type, headers={
        'Cache-Control': 'no-store',
        'Content-Disposition': f'attachment; filename="klink-{data.template}-draft.{format}"',
        'X-Content-Type-Options': 'nosniff',
    })
