"""Source-only access and the explicitly enabled local employee database."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re

from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse


from .hr_paths import WORKSPACE

POLICY_FILE = WORKSPACE/'klink-data-policy.json'
MODE = 'REFERENCE_ONLY'
EMPLOYEE_MODE = 'LOCAL_EMPLOYEE_DEMO'
LOCAL_HR_STAFF_ACCOUNT = 'hr.a'
LOCAL_HR_EMPLOYEE_ACCOUNT = 'hr.b'
HEADERS = {'Cache-Control':'no-store','X-Klink-Data-Mode':MODE,'X-Klink-Synthetic-Data':'disabled'}
MISSING = ['actual_employee_identity','actual_employee_records','actual_approval_connection']


def reference_only():
    return os.getenv('KLINK_HR_DATA_MODE') != EMPLOYEE_MODE or bool(os.getenv('KLINK_SHARE_ORIGIN'))


def team_public_demo():
    return not reference_only() and os.getenv('KLINK_UNIFIED_PROFILE') == 'team-online-public-sources'


def personal_login_accounts():
    if reference_only():
        return ()
    if os.getenv('KLINK_HR_SEPARATE_PORTAL_LOGINS') == '1':
        return LOCAL_HR_EMPLOYEE_ACCOUNT, LOCAL_HR_STAFF_ACCOUNT
    if os.getenv('KLINK_HR_SINGLE_ACCOUNT') == '1':
        return (LOCAL_HR_STAFF_ACCOUNT,)
    return ()


def single_login_account():
    accounts = personal_login_accounts()
    return accounts[0] if len(accounts) == 1 else None


def personal_login_allowed(username):
    accounts = personal_login_accounts()
    return not accounts or username in accounts


def portal_role(username):
    if reference_only() or not username:
        return 'reference'
    return 'hr_staff' if username == LOCAL_HR_STAFF_ACCOUNT else 'employee'


def demo_reviewer(username):
    return portal_role(username) == 'hr_staff'


def require_hr_staff(username):
    if not demo_reviewer(username):
        raise HTTPException(403, '인사담당자 계정으로 로그인해 주세요.')


def public():
    local = not reference_only()
    accounts = [dict(username=username, role=portal_role(username)) for username in personal_login_accounts()]
    return dict(mode=EMPLOYEE_MODE if local else MODE,synthetic_data_enabled=local,demo_login_enabled=local,
                personal_login_account=single_login_account(),personal_login_accounts=accounts,
                role_simulation_enabled=local,synthetic_record_writes_enabled=local,
                employee_data_provider='LOCAL_PERSONAL_SYNTHETIC' if local else None,
                employee_db_usage=['본인 인사·급여·근태·연차 기록','배정된 업무·제출 기록','신청·승인 상태'] if local else [],
                rule_provider='PROJECT_VERIFIED_CHUNKS', calculation_policy_provider='PROJECT_VERIFIED_RULE_BUNDLE',
                form_provider='PROJECT_FORM_CATALOG', recruitment_reference_provider='PROJECT_ARCHIVED_PUBLIC_NOTICES',
                missing_source_behavior='REPORT_UNCONFIRMED',
                employee_records_connected=False,approval_connected=False,
                source_documents=['한전 청크','한전 원문','추가 수집 참고자료'],
                source_allowlist_and_hash_checks_required=True,
                user_supplied_calculation_inputs_enabled=True,reference_leave_drafts_enabled=True,
                missing_connections=MISSING,
                ktcs_applicable=False,human_approved=False,external_database_writes=0)


def require_employee_database():
    if reference_only():
        raise HTTPException(423,'이 서비스에서는 직원 DB 조회가 꺼져 있습니다.')


def disabled(path):
    retired = '/session/demo' in path or path.endswith('/personal-login') or path in {'/api/auth/login','/api/auth/me'}
    return JSONResponse(dict(code='SYNTHETIC_DATA_DISABLED' if retired else 'ACTUAL_DATA_REQUIRED',
        detail='가상 계정·예시 인사자료·역할 선택형 결재 사용을 중지했습니다. 한전 원문·청크와 수집 자료는 계속 이용할 수 있습니다.',
        data_mode=MODE,synthetic=False,missing_connections=MISSING),status_code=410 if retired else 423,headers=HEADERS)


WELFARE_LOGIN = '/api/benefits/session/login'
WELFARE_ASSISTANT = '/api/benefits/hr/assistant-route'
WELFARE_COMPANY_READS = {
    ('GET', '/api/benefits/session'), ('DELETE', '/api/benefits/session'),
    ('GET', '/api/benefits/recommendations'), ('GET', '/api/benefits/hr/catalog'),
    ('POST', '/api/benefits/hr/work/form-draft'), ('POST', WELFARE_ASSISTANT),
}


def welfare_company_request(path, method):
    return (method, path) in WELFARE_COMPANY_READS or (
        method == 'GET' and path.startswith('/api/benefits/hr/welfare/company-sources/')
    )


READ = {
    '/api/unified/health','/api/benefits/config','/api/benefits/session',
    '/api/benefits/hr/capabilities','/api/benefits/hr/unified-preflight',
    '/api/benefits/hr/domain-connection','/api/benefits/hr/evidence',
    '/api/benefits/hr/review-evidence','/api/benefits/hr/forms','/api/benefits/hr/readiness','/api/benefits/hr/catalog',
    '/api/benefits/hr/chat-guardrails','/api/benefits/hr/answer-cache',
    '/api/benefits/evidence/search','/api/benefits/hr/documents',
    '/api/benefits/hr/welfare/connection',
    '/api/calculators/leave/rules','/api/calculators/work-allowance/rules',
}
WRITE = {
    '/api/benefits/session/reference','/api/benefits/hr/assistant-route',
    '/api/benefits/hr/chat-preflight','/api/benefits/hr/answer',
    '/api/benefits/hr/answer-cache/lookup','/api/benefits/hr/calculation-chat',
    '/api/calculators/leave','/api/calculators/work-allowance','/api/benefits/hr/catalog',
    '/api/benefits/hr/documents',
    '/api/benefits/hr/reference-leave/check',
    '/api/benefits/hr/reference-leave/download/docx',
    '/api/benefits/hr/reference-leave/download/pdf',
    '/api/benefits/hr/work/offboarding/document','/api/benefits/hr/work/offboarding/review',
    '/api/benefits/hr/work/reference-form/prepare','/api/benefits/hr/work/reference-form/review',
    '/api/benefits/hr/work/reference-form/download',
}

_ONBOARDING_CHAT = '/api/benefits/hr/new-hires/chat'
_ONBOARDING_GATEWAY = {
    ('GET', _ONBOARDING_CHAT + '/access'), ('POST', _ONBOARDING_CHAT + '/access'),
    ('DELETE', _ONBOARDING_CHAT + '/access'), ('GET', _ONBOARDING_CHAT + '/status'),
    ('POST', _ONBOARDING_CHAT + '/register'), ('POST', _ONBOARDING_CHAT + '/roster'),
    ('POST', _ONBOARDING_CHAT + '/welcome-details'),
    ('POST', _ONBOARDING_CHAT + '/confirm'),
    ('GET', _ONBOARDING_CHAT + '/lifecycle-mail'),
    ('POST', _ONBOARDING_CHAT + '/lifecycle-mail/review'),
    ('POST', _ONBOARDING_CHAT + '/lifecycle-mail/edit'),
    ('POST', _ONBOARDING_CHAT + '/lifecycle-mail/decision'),
    ('POST', _ONBOARDING_CHAT + '/lifecycle-mail/notice-options'),
    ('POST', _ONBOARDING_CHAT + '/lifecycle-mail/notice'),
}


def allowed(path,method):
    company = '/api/benefits/hr/attendance'
    if path.startswith(company + '/'):
        return path.removeprefix(company) in {
            'GET': {'/connection', '/authorize', '/callback', '/session'},
            'HEAD': {'/connection'}, 'POST': {'/query', '/draft/preview', '/draft/confirm'},
            'DELETE': {'/session'},
        }.get(method, set())
    if method in {'GET','HEAD'}:
        from .hr_public_forms import CATALOG, FILE_ROUTE
        if path.startswith(FILE_ROUTE):
            return path.removeprefix(FILE_ROUTE) in CATALOG['files']
        return path in READ or path.startswith(('/api/benefits/hr/sources/','/api/benefits/evidence/',
            '/api/calculators/rule-sources/','/api/benefits/hr/documents/')) or (
            path.startswith('/api/benefits/hr/forms/') and path.endswith('/download')) or bool(
            re.fullmatch(r'/api/benefits/hr/work/public-forms/[a-z_]+', path))
    if method=='POST':
        return path in WRITE or (path.startswith('/api/benefits/hr/documents/') and path.endswith('/retry'))
    if method=='DELETE':
        return path in {'/api/benefits/session','/api/control/session'} or path.startswith('/api/benefits/hr/conversations/')
    return False


def reference_record_guidance():
    if reference_only():
        return dict(action='clarification', text='이 요청에는 본인 직원 기록 연결이 필요합니다.',
                    choices=[], data_mode=MODE, synthetic=False, missing_connections=MISSING)
    return dict(action='clarification', text='이 업무는 개인 계정으로 로그인한 뒤 본인 자료로 이용할 수 있어요.',
                choices=[], data_mode=MODE, synthetic=False, requires_personal_login=True)


def reference_compound_records(question):
    from . import hr_tools
    plan = hr_tools.compound_plan(question)
    reads = hr_tools.PERIOD_READS | {'get_my_leave_balance'}
    if not any(tool in reads for _, tool in plan):
        return None
    if not all(tool in reads or tool in {'search_hr_rules', 'calculate_leave', 'calculate_work'} for _, tool in plan):
        return None
    if len(plan) > hr_tools.MAX_STEPS:
        return dict(action='clarification', text=f'요청을 {hr_tools.MAX_STEPS}개 이하로 나누어 보내 주세요.', choices=[])
    steps = []
    seen_reads = set()
    for part, tool in plan:
        if tool in reads:
            seen_reads.add(tool)
            route = reference_record_guidance()
        elif tool == 'search_hr_rules':
            route = dict(action='rag', tool=tool, selection='code', data_mode=MODE)
        else:
            leave = tool == 'calculate_leave'
            uses_record = ('get_my_leave_balance' in seen_reads if leave else bool(seen_reads & hr_tools.PERIOD_READS))
            manual = re.search(r'직접\s*입력|가정|가령|\d+\s*(?:시간|만원|원|일분)', part)
            route = (reference_record_guidance() if uses_record and not manual else
                     dict(action='calculation', kind='leave' if leave else 'work', selection='code', data_mode=MODE))
        steps.append(dict(question=part, route=route))
    return dict(action='compound', steps=steps, data_mode=MODE)


def route_reference(question,session=None,attendance_correction=None,*,offboarding_choice=None):
    from . import hr_preflight, hr_reference_leave, hr_tools
    gate=hr_preflight.decide(question)
    if gate and gate.kind=='out_of_scope':
        return dict(action='clarification',text=gate.text,choices=[])
    if not gate and not attendance_correction and not offboarding_choice and len(question) <= 500:
        if compound := reference_compound_records(question):
            return compound
    if session and session.get('mode')=='reference':
        from . import hr_offboarding_reference, hr_reference_forms, hr_welfare
        draft = None if offboarding_choice else hr_reference_forms.route(question, only_named=True)
        if not draft:
            if offboarding := hr_offboarding_reference.route(question, offboarding_choice):
                return offboarding
            draft = hr_reference_forms.route(question)
        if draft:
            reply = draft['result']
            if reply['reference_form'].get('target') == 'employee:benefit_request' and hr_welfare.mentioned_programs(question):
                try:
                    preparation = hr_welfare.reference_preparation(session, question)
                except HTTPException as error:
                    if error.status_code != 503:
                        raise
                    reply['text'] += ' 연결된 복지 원문을 확인하지 못했어요.'
                else:
                    reply.update(tables=preparation['tables'], sources=preparation['sources'], actual_submission_enabled=False)
            return draft
        if len(question) > 500:
            raise HTTPException(422, '규정 질문은 500자 이내로 입력해 주세요.')
        welfare=hr_welfare.choose(question)
        if welfare in {'benefits','benefit_request'}:
            from . import hr_runtime
            hr_runtime.limit('welfare_reference_chat',str(id(session)),30,60)
            result=(hr_welfare.recommendation(session,question) if welfare=='benefits'
                    else hr_welfare.reference_preparation(session,question))
            return dict(action='employee_work',result=result,data_mode=MODE)
    tool = hr_tools.fast_tool(question)
    if tool == 'search_hr_rules' and not attendance_correction:
        return dict(action='rag', tool=tool, selection='code', data_mode=MODE)
    from . import hr_attendance_reference
    if attendance := hr_attendance_reference.route(question, attendance_correction):
        return attendance
    if gate:
        return dict(action='rag',tool='search_hr_rules',selection='code',data_mode=MODE)
    if re.search(r'(?:제출|접수|상신)\s*해\s*(?:줘|주세요)|결재(?:에|로)?\s*올려\s*(?:줘|주세요)', question):
        return dict(action='clarification',text='제출·결재에는 회사 업무 시스템 연결이 필요합니다. 신청서는 초안으로 작성하고 내려받을 수 있어요.',
                    choices=['휴가 신청서 작성해줘','휴직 신청서 작성해줘'],missing_connections=MISSING,
                    data_mode=MODE,synthetic=False)
    planning=bool(re.search(r'(?:연차|휴가).{0,48}(?:플래너|계획|길게\s*쉬|일정\s*추천)',question))
    normative=bool(re.search(r'규정|조문|원문|근거|절차|방법|기준',question))
    tool='work:leave_planner' if planning and not normative else tool or hr_tools.fallback_tool(question)
    task = tool.removeprefix('work:').removeprefix('draft:')
    if (task == 'leave_check' and not normative) or task in hr_reference_leave.TEMPLATES:
        return hr_reference_leave.from_question(question, task)
    if task == 'absence_journey' and re.search(r'준비.{0,12}복직까지', question):
        return dict(action='clarification',text='휴직 유형과 기간을 확인해 초안을 작성하세요. 복직을 준비할 때는 승인된 휴직 내역을 확인한 뒤 복직일을 직접 입력할 수 있어요.',
                    choices=['휴직 신청서 작성해줘','복직 신청서 작성해줘','휴직과 복직 절차를 알려줘'],
                    missing_connections=MISSING,data_mode=MODE,synthetic=False)
    if task == 'leave_check' and normative:
        tool = 'search_hr_rules'
    if tool=='search_hr_rules':
        return dict(action='rag',tool='search_hr_rules',selection='code',data_mode=MODE)
    if tool.startswith('calculate_'):
        if hr_tools.hr_demo_cases.selected_example(question):
            return dict(action='clarification',text='가상 직원 계산 예시는 껐습니다. 실제 조건을 직접 입력해 계산할 수 있습니다.',
                        choices=['연차 계산해줘','근무수당 계산해줘'])
        return dict(action='calculation',kind='work' if tool=='calculate_work' else 'leave',
                    selection='code',data_mode=MODE)
    if not reference_only() and (tool.startswith(('get_my_', 'work:')) or tool == 'recruitment_review'):
        return reference_record_guidance()
    if 'leave' in tool or 'absence' in tool or task == 'lifecycle_status':
        text='본인 연차 잔액·맞춤 휴가 계획·처리 상태를 확인하려면 실제 직원 기록과 근무표를 연결해야 합니다. 입력값으로 계산하거나 신청서 초안을 작성할 수 있어요.'
        choices=['연차 계산해줘','휴가 신청 조건 확인해줘','휴가 신청서 작성해줘']
    else:
        text='현재 연결된 실자료는 한전 청크·원문과 추가 수집 참고자료입니다. 이 요청에는 실제 직원 정보·업무 기록 또는 결재 연결이 더 필요합니다. 가상 값과 가상 처리 결과를 대신 제공하지 않습니다.'
        choices=['관련 규정과 원문을 찾아줘']
    return dict(action='clarification',text=text,choices=choices,data_mode=MODE,
                missing_connections=MISSING,synthetic=False)


class ReferenceDataMiddleware:
    def __init__(self,app,layer='core'):
        self.app,self.layer=app,layer

    async def __call__(self,scope,receive,send):
        if scope['type']!='http':
            return await self.app(scope,receive,send)
        path,method=scope['path'].rstrip('/') or '/',scope['method']
        if method=='OPTIONS':
            return await self.app(scope,receive,send)
        if path=='/api/runtime/data-policy' and method=='GET':
            policy = public()
            return await JSONResponse(policy,headers={'Cache-Control':'no-store','X-Klink-Data-Mode':policy['mode']})(scope,receive,send)
        welfare_login = method == 'POST' and path == WELFARE_LOGIN
        if welfare_login or welfare_company_request(path, method):
            from . import hr_welfare_company
            if hr_welfare_company.connection()['employee_login_enabled']:
                if welfare_login:
                    scope.setdefault('state', {})['welfare_login_only'] = True
                if self.layer == 'gateway' or path != WELFARE_ASSISTANT:
                    return await self.app(scope,receive,send)
                from .benefits_api import has_welfare_company_session
                if has_welfare_company_session(Request(scope)):
                    return await self.app(scope,receive,send)
        if not reference_only():
            if self.layer=='gateway' and path.startswith('/api/control/'):
                return await self.app(scope,receive,send)
            if path.startswith(('/api/benefits/', '/api/calculators/')) and path not in {
                    '/api/benefits/session/demo','/api/benefits/session/login'}:
                # A guest retains the source-only chat and manual calculations. The
                # employee handlers resolve each record owner from the server session.
                scoped_chat = path in {'/api/benefits/hr/assistant-route','/api/benefits/hr/calculation-chat',
                                       '/api/benefits/hr/calculation-data/catalog'}
                if self.layer=='core' and scoped_chat:
                    from .benefits_api import current
                    try:
                        is_employee = bool(current(Request(scope)).get('personal_identity'))
                    except HTTPException:
                        is_employee = False
                    if is_employee:
                        return await self.app(scope,receive,send)
                else:
                    return await self.app(scope,receive,send)
        if path=='/api/control/session' and method=='GET':
            return await JSONResponse(dict(role='reference',actor='수집 자료 이용',permissions=[],
                mode=MODE,sso_connected=False,production_authorized=False),headers=HEADERS)(scope,receive,send)
        if path=='/api/benefits/hr/calculation-data/catalog' and method=='GET':
            return await JSONResponse(dict(enabled=False,synthetic=False,scenarios=[],
                provider='USER_INPUT_ONLY',data_mode=MODE),headers=HEADERS)(scope,receive,send)
        onboarding_request = self.layer == 'gateway' and (method, path) in _ONBOARDING_GATEWAY
        if path.startswith('/api/') and not onboarding_request and not allowed(path,method):
            return await disabled(path)(scope,receive,send)
        if self.layer=='core' and not path.startswith('/api/') and path!='/favicon.ico':
            return await JSONResponse(dict(detail='이 주소는 자료·계산 API 전용입니다. 인사 업무 화면에서 한전 원문과 청크를 이용하세요.',
                                           data_mode=MODE),status_code=410,headers=HEADERS)(scope,receive,send)
        if self.layer=='core' and method=='POST' and path in {'/api/benefits/hr/assistant-route', '/api/benefits/hr/calculation-chat'}:
            request=Request(scope,receive)
            raw=await request.body()
            try:
                if len(raw)>65536:raise ValueError()
                body=json.loads(raw)
                if not isinstance(body,dict):raise ValueError()
            except (ValueError,UnicodeError):
                return await JSONResponse(dict(detail='입력 형식을 확인해 주세요.'),status_code=422,headers=HEADERS)(scope,receive,send)
            if path.endswith('/assistant-route'):
                try:
                    from .benefits_api import current
                    from .hr_offboarding_reference import ReferenceTurn
                    from pydantic import ValidationError
                    session=current(request)
                    payload=ReferenceTurn.model_validate(body)
                    prior = payload.attendance_correction
                    result=route_reference(payload.question,session,prior.model_dump(mode='json', exclude_none=True) if prior is not None else None,offboarding_choice=payload.offboarding_choice)
                except HTTPException as error:
                    return await JSONResponse(dict(detail=error.detail),status_code=error.status_code,headers=HEADERS)(scope,receive,send)
                except ValidationError:
                    return await JSONResponse(dict(detail='질문 입력을 확인해 주세요.'),status_code=422,headers=HEADERS)(scope,receive,send)
                return await JSONResponse(result,headers={**HEADERS,'X-Klink-LLM-Calls':'0'})(scope,receive,send)
            if body.get('data_query') or body.get('data_revision'):
                from pydantic import ValidationError
                from . import hr_preflight
                from .calculation_chat import ChatInput
                try:
                    ChatInput.model_validate(body)
                except ValidationError as error:
                    return await JSONResponse(hr_preflight.invalid_response(error.errors()), status_code=422,
                                              headers={**HEADERS, 'X-Klink-LLM-Calls':'0'})(scope,receive,send)
                return await disabled(path)(scope,receive,send)
            pending=True
            original_receive=receive
            async def replay():
                nonlocal pending
                if pending:
                    pending=False
                    return dict(type='http.request',body=raw,more_body=False)
                return await original_receive()
            receive=replay
        return await self.app(scope,receive,send)


def install(app,layer='core'):
    app.add_middleware(ReferenceDataMiddleware,layer=layer)
