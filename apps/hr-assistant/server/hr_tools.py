"""HR tool routing. Employee reads are bound to the signed-in account."""
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
import re
from typing import ClassVar
from zoneinfo import ZoneInfo

from fastapi import APIRouter,Depends,HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel,ConfigDict,Field,field_validator
from pydantic_core import PydanticCustomError
from . import hr_preflight,hr_identity,hr_leave_balance,calculation_data,hr_runtime,hr_retrieval_rules,hr_rule_facts,hr_evidence,hr_scope
from . import calculation_chat, hr_appointments, hr_demo_cases, hr_employee_work, hr_welfare, hr_welfare_company, hr_payroll_investigation, hr_work_catalog, hr_work_store, hr_trace, hr_education
from . import hr_attendance_close, hr_attendance_close_tool
from .hr_intent import topics as policy_topics
from .benefits_api import current

router=APIRouter(prefix='/api/benefits/hr',tags=['personal-tools'])
HEADERS={'Cache-Control':'no-store','X-Klink-Execution-Mode':'authorized-tools'}
SELF_REFERENCE=re.compile(
    r'(?:^|[^\w])(?:내(?:가)?|나의|제|저의|본인(?:의)?)'
    r'(?=\s|급여|월급|통상임금|기준급|근태|출퇴근|출근|근무|근로|연차|연가|휴가|수당|$)'
    r'|(?:^|[^\w])(?:제가|저(?:한테|에게))(?=\s|$)|이번\s*달|지난\s*달')
PERSONAL_RECORD_REQUEST=re.compile(r'조회|내역|이력|기록|현황|명세서|실수령액|입금됐|받은\s*수당|\bdb\b', re.I)
MAX_STEPS=4
CLAUSE_JOIN=re.compile(
    r'(?P<verb>알려\s*주|보여\s*주|말해\s*주|조회|확인|설명|안내|계산|산정|환산|작성)'
    r'(?P<ending>고|하(?:고|면서)|(?:해|한)\s*(?:서|뒤|후))(?=\s|[,;])\s*[,;]?\s*'
    r'|[,;](?!\d)\s*|(?<=[?？])\s+(?=\S)|(?<!\S)(?:그리고|그\s*다음(?:에)?|이어서|아울러)\s+'
    r'|(?P<shared>이랑|랑|하고|과|와|\s및)\s+(?=(?:내(?:가\s|\s|연차|급여|근태)|나의\s|제\s|저의\s|본인\s'
    r'|연차|연가|병가|휴직|출산|채용|퇴직|퇴사|급여|정기\s*급여|근태|근로시간|근무\s*수당|출장|복리\s*후생|교육|증명서|인사\s*발령))')
REQUEST_END = re.compile(r'(?:[?？]|세요|요|까|줘|줄래|야|어때|싶어|있어|돼|맞아|해)[.!?？~]*$')
CONTINUATION_END = re.compile(r'(?:경우[와과]|이며|되며|하며|있으며|는데|은데|라면|다면|경우|때는|인\s*반면)$')
SHARED_POLICY = re.compile(r'(?:규정|절차|기준|요건|증빙|서류|현황|신청\s*조건)$')
COMPARISON = re.compile(r'각각|어떤\s*차이|구분되|비교|(?:같은|동일한)\s*(?:규정|제도|조건|절차)')
RELATED_REFERENCE = re.compile(r'^(?:(?:그|이|해당|같은)\s*(?:조건|경우|규정|기간|서류|기준|사유)|관련\s*규정)')
POLICY_SCOPE = re.compile(r'비정규직|정규직|계약직|기간제|일용직|단시간\s*근로|임원|\d\s*직급|미성년|연소자')
PAY_PERIOD = re.compile(r'(?:20\d{2}\s*년\s*\d{1,2}\s*월(?:분)?|20\d{2}-\d{2}(?!-\d)|(?:이번|지난)\s*달|전월)')
PAYROLL_MONTH = re.compile(rf'(?:{PAY_PERIOD.pattern}|(?<!\d)\d{{1,2}}\s*월(?:분)?|당월)')
PAYROLL_SELF = r'(?:(?:내|나의|제|저의|본인(?:의)?)\s*)?'
PAYROLL_PREFIX = rf'{PAYROLL_SELF}(?:{PAYROLL_MONTH.pattern}\s*)?{PAYROLL_SELF}'
ALLOWANCE_SUBJECT = (
    r'(?:(?:(?:연장|야간|휴일)(?:\s*[·/]\s*(?:연장|야간|휴일))*|야근|시간\s*외|초과)\s*)?'
    r'(?:(?:근무|근로)\s*)?수당')
PAYROLL_REQUEST_MODIFIER = r'(?:(?:좀|한\s*번)\s*)?'
PAYROLL_LOOK = (
    rf'{PAYROLL_REQUEST_MODIFIER}(?:(?:조회|확인|검토|점검)\s*{PAYROLL_REQUEST_MODIFIER}(?:해\s*)?'
    rf'|(?:봐|알아봐|살펴봐|보여|알려)\s*){PAYROLL_REQUEST_MODIFIER}'
    r'(?:줘(?:요)?|주세요|줄래(?:요)?|(?:줄|주실)\s*수\s*있(?:어(?:요)?|을까요|나요)'
    r'|부탁(?:해(?:요)?|드려요|드립니다)?|가능(?:해(?:요)?|할까요|한가요)?|요)?')
PAYROLL_TOPIC = re.compile(
    rf'{PAYROLL_PREFIX}(?:(?:오늘|이번)\s*)?'
    rf'(?:(?P<allowance>{ALLOWANCE_SUBJECT}|야근비)|급여|월급|보수|통상\s*임금)'
    r'\s*(?:은|는|이|가|을|를|도|에\s*대해(?:서)?)?\s*(?P<request>.*)')
UNSPECIFIED_PAYROLL_REQUEST = re.compile(
    rf'(?:{PAYROLL_LOOK}|얼마(?:나)?[^.!?？]*|어떻게\s*(?:돼\w*|되\w*|된\s*거\w*)'
    r'|궁금\w*|말인데(?:요)?)?')
ALLOWANCE_PAYMENT_LOOKUP = re.compile(
    rf'{PAYROLL_PREFIX}{ALLOWANCE_SUBJECT}(?:의)?\s*(?:지급\s*(?:내역|기록|액|금액)|내역)'
    rf'(?:은|는|이|가|을|를)?\s*(?:{PAYROLL_LOOK}|얼마[^.!?？]*)?[.!?？~\s]*')
PERIOD_READS = frozenset({'get_my_payroll','get_my_attendance','work:pay_stub','work:schedule',
                         'work:work_time','work:attendance_flags','work:mobile','work:allowance_check',
                         'work:allowance_payments','work:trips'})
LEAVE_CASH_FOLLOWUP=re.compile(
    r'^(?:(?:그\s*(?:연차|일수|걸|거)|남은\s*일수)(?:을|를)?\s+)?'
    r'(?:수당|보상금|금액)(?:도|으로|로|을|를)?\s+')
OVERTIME_RECORD_AND_RULES = re.compile(
    r'(?P<record>(?:(?:내|본인|지난\s*달|이번\s*달|전월|20\d{2}[-./년]\s*\d{1,2}월?)\s+){0,2}'
    r'(?:초과|연장|시간\s*외)\s*(?:근무|근로)\s*(?:현황|내역|기록|시간))'
    r'\s*(?:이랑|과|와|및|그리고)\s*(?:관련\s*)?(?:규정|기준)(?:을|를|도)?'
    r'\s*(?:(?:같이\s*|함께\s*)?(?:분석|정리|비교|설명|확인)(?:해\s*(?:줘|주세요)|해주세요)?'
    r'|알려\s*(?:줘|주세요)|보여\s*(?:줘|주세요))?[.?!？]*'
)


from . import hr_offboarding_intent


class Turn(BaseModel):
    model_config=ConfigDict(extra='forbid',hide_input_in_errors=True)
    question_limit: ClassVar[int] = hr_preflight.MAX_QUESTION_CHARS
    question:str=Field(min_length=2,max_length=question_limit)
    period:str|None=Field(default=None,pattern=r'^20\d{2}-(0[1-9]|1[0-2])$')
    offboarding_choice: hr_offboarding_intent.Choice | None = None
    attendance_correction: dict | None = None

    @field_validator('question')
    @classmethod
    def guard(cls,value):
        decision=hr_preflight.blocked(value,max_chars=cls.question_limit)
        if decision:raise PydanticCustomError('hr_guardrail',decision.text,{'rule_id':decision.rule_id})
        return value.strip()


DECLINES_CALCULATION=re.compile(r'(?:계산|환산|산출|산정|합산).{0,6}(?:하지\s*마|하지\s*말|말고|필요\s*없|안\s*해)')
CALCULATION_COMMAND=re.compile(
    r'(?:계산|환산|산출|산정|합산)\s*(?:을|를)?\s*(?:좀\s*|한\s*번(?:만)?\s*|다시\s*)*'
    r'(?:해|부탁|요청|원해|하자|할래|가능해|한\s*(?:뒤|후).{0,10}(?:알려|보여))'
    r'|계산기(?!간|준)\s*(?:를\s*)?(?:열어|켜|시작)|(?:수당|연차|연가)\s*계산\s*$'
    r'|(?:금액|수당|연차|연가|일수).{0,20}(?:구해|뽑아|따져)\s*(?:줘|주|줄|봐)')
OVERTIME_AMOUNT_QUESTION=re.compile(
    r'얼마(?:나)?\s*(?:정도\s*|쯤\s*)?(?:더\s*)?'
    r'(?:받|나(?:와|오)|붙|되|될|예요|에요|인가|인데|이나|야|예상|(?=[?？.!]|$))|몇\s*원'
    r'|수당\s*(?:은|는|이|가)?\s*어떻게\s*(?:돼|되|나오|나와|받)'
    r'|(?:수당(?:\s*금액)?|추가\s*(?:금액|급여))\s*(?:을|를|이|가|은|는)?\s*(?:알려|보여|말해)')
POLICY_QUESTION=re.compile(
    r'(?:계산|산정|지급)\s*(?:해\s*주는\s*|하는\s*)?'
    r'(?:방법|법(?!정)|기준|조건|요건|방식|원리|공식|산식)(?!\s*(?:대로|으?로|에\s*(?:따라|맞춰|맞게)))'
    r'|가산\s*(?:율|률|비율)\s*(?:은|는|이|가|을|를)?\s*(?:얼마|몇|알려|설명|어떻게|[?？]|$)'
    r'|통상\s*임금\s*에.{0,30}(?:포함|제외)\s*(?:되|돼|하|할|해)'
    r'|(?:어떤|무슨)\s*(?:원칙|기준)으로\s*(?:계산하|산정하|정하|정하며)'
    r'|채용\s*자격\s*제한\s*(?:사항|요건)'
    r'|어떤\s*확인과\s*절차가\s*필요'
    r'|언제까지\s*(?:신청|접수)해야|(?:어떤|어느)\s*(?:경우|조건).{0,14}(?:승인|허가)'
    r'|(?:근태|출퇴근)\s*정정.{0,18}어떻게')
OVERTIME_RULE_OR_RECORD=re.compile(
    r'규정(?!\s*(?:대로|에\s*(?:따라|맞춰|맞게)|을\s*기준으로))|절차'
    r'|조회|내역|명세서|기록|입금|받았|지급\s*(?:됐|된|되었)')


def overtime_estimate_request(text):
    # Require a concrete duration and a request for an amount. Regulations
    # and previously paid amounts stay in their original paths.
    return bool(calculation_chat.overtime_duration_match(text)
        and (OVERTIME_AMOUNT_QUESTION.search(text) or CALCULATION_COMMAND.search(text))
        and not DECLINES_CALCULATION.search(text)
        and not POLICY_QUESTION.search(text)
        and not OVERTIME_RULE_OR_RECORD.search(text))


def calculation_request(text):
    if DECLINES_CALCULATION.search(text) or POLICY_QUESTION.search(text):return False
    if re.search(r'(?:계산|산정|환산|산출).{0,12}(?:방법|방식|기준|원리).{0,12}(?:알려|설명)',text):return False
    return bool((calculation_chat.has_work_date(text) and overtime_estimate_request(text))
        or CALCULATION_COMMAND.search(text)
        or (re.search(r'\d+\s*(?:일|시간|분|원|만원)',text) and re.search(r'이면|라면|하면|쓰면|중.{0,25}(?:사용|썼)',text)
            and re.search(r'얼마|몇\s*(?:원|일|시간)|며칠',text) and not re.search(r'규정|기준|조건|받을\s*수|조회|내역',text)))


def vague_payroll_match(question):
    match = PAYROLL_TOPIC.fullmatch(question.rstrip('.!?？~ '))
    if match and UNSPECIFIED_PAYROLL_REQUEST.fullmatch(match['request']):
        return match
    return None


def fast_tool(question):
    q=hr_preflight.normalize(question)
    if recruitment_review_request(q):
        return 'recruitment_review'
    if hr_appointments.policy_question(q):
        return 'search_hr_rules'
    if (SELF_REFERENCE.search(q) and re.search(r'(?:근무|근로)\s*시간.{0,14}(?:확인|조회|알려|보여)', q)
            and not re.search(r'규정|기준|절차|방법|연장|야간|휴일|수당',q)):
        return 'work:work_time'
    if POLICY_QUESTION.search(q) or hr_education.choose(q) == 'rules':
        return 'search_hr_rules'
    employee_task=hr_work_catalog.choose(q)
    if employee_task:
        return 'work:'+employee_task
    if ALLOWANCE_PAYMENT_LOOKUP.fullmatch(q):
        return 'work:allowance_payments'
    if hr_demo_cases.selected_example(q):
        return 'calculate_work'
    if overtime_estimate_request(q):
        return 'calculate_work' if calculation_chat.has_work_date(q) else 'work:overtime_estimate'
    leave=bool(re.search(r'연차|연가|휴가\s*보상금',q))
    work=bool(re.search(r'연장|야간|야근|근무\s*수당|휴일|초과\s*근무|시간외|특근',q))
    if calculation_request(q):
        return ('calculate_work' if work else 'calculate_leave' if leave else 'clarify_request')
    if re.search(r'지급일|월급날',q):return 'search_hr_rules'
    if hr_retrieval_rules.compares_retirement_dates(q):return 'search_hr_rules'
    # A possessive must be a word or precede an HR item: '제외' is not '제 급여'.
    personal=bool(SELF_REFERENCE.search(q))
    if vague := vague_payroll_match(q):
        if vague['allowance'] or not (personal and re.search(r'조회|얼마|알려|보여', vague['request'])):
            return 'clarify_request'
    if personal and not re.search(r'규정|절차|방법|조건|제도',q):
        if re.search(r'급여|월급|통상임금|기준급',q) and re.search(r'조회|내역|보여|얼마|확인|알려',q):return 'get_my_payroll'
        if re.search(r'근태|출퇴근|출근\s*기록|근무\s*기록|근로\s*시간',q):return 'get_my_attendance'
    if hr_rule_facts.match(q):return 'search_hr_rules'
    if re.search(r'규정|기준|절차|방법|조건|제도|서류|지급일|언제\s*지급|월급날|이월|소멸|(?:계산|산정)\s*기간',q):return 'search_hr_rules'
    if leave and re.search(r'수당|보상금|돈|금액',q):
        if re.search(r'지급\s*내역|받은|명세|조회',q):return 'get_my_payroll'
        if re.search(r'얼마|몇\s*원',q):return 'clarify_request'
        return 'search_hr_rules'
    if hr_leave_balance.is_lookup(q):return 'get_my_leave_balance'
    if ((personal and re.search(r'급여|월급|통상임금|기준급',q)) or re.search(r'급여\s*(?:명세|내역)',q)) and re.search(r'조회|내역|보여|얼마|확인|알려',q):return 'get_my_payroll'
    if personal and re.search(r'근태|출퇴근|출근\s*기록|근무\s*기록|근로\s*시간',q):return 'get_my_attendance'
    return None


def recruitment_review_request(question):
    if not re.search(r'지원자|채용|응시자|입사\s*지원|^지원\s*서류', question):
        return False
    if POLICY_QUESTION.search(question) or re.search(r'규정|절차|방법|무슨|어떤\s*서류|응시\s*연령|결격\s*사유', question):
        return False
    # Named worksheets and an assigned candidate's existing record have their own tools.
    task = hr_work_catalog.choose(question)
    if task and task not in {'candidate_files', 'candidate_review'}:
        return False
    if hr_employee_work.CANDIDATE_REFERENCE.search(question) and task:
        return False
    return bool(re.search(r'서류|자격|요건', question)
                and (re.search(r'검토|누락|확인|대조', question) or recruitment_triage_request(question)))


def recruitment_triage_request(question):
    return bool(re.search(r'서류|지원자', question)
                and re.search(r'일괄|한꺼번에|한\s*번에|스코어링|점수|채점|분류', question))


def fallback_tool(question):
    q=hr_preflight.normalize(question)
    if vague_payroll_match(q) or (SELF_REFERENCE.search(q) and PERSONAL_RECORD_REQUEST.search(q)):
        return 'clarify_request'
    return 'search_hr_rules'


def policy_subjects(question):
    subjects=policy_topics(question)
    if re.search(r'동아리|사내\s*동호회',question):
        subjects.update(policy_topics('복리후생'))
    if re.search(r'퇴직|퇴사',question):
        subjects.add('retirement')
    return subjects


@hr_trace.timed("planning")
def compound_plan(question):
    """Split complete requests and preserve comparisons and shared scope."""
    clauses=[]
    start=0
    normalized=hr_preflight.normalize(question)
    normalized=re.sub(r'출장\s*일정과\s*근태', '출장 일정·근태', normalized)
    if overtime := OVERTIME_RECORD_AND_RULES.fullmatch(normalized):
        return (
            (overtime['record'], 'work:mobile'),
            (hr_rule_facts.OVERTIME_POLICY_QUESTION, 'search_hr_rules'),
        )
    for match in CLAUSE_JOIN.finditer(normalized):
        verb=match['verb']
        end=match.end('verb') if verb else match.start()
        clause=normalized[start:end].strip(' ,;')
        if verb and clause:
            clause+='세요' if verb.endswith('주') else '해줘'
        if clause:clauses.append((clause,bool(match['shared'])))
        start=match.end()
    tail=normalized[start:].strip(' ,;')
    if tail:clauses.append((tail,False))
    if len(clauses)<2:return ()
    steps=[]
    leave_context=False
    shared_period=PAY_PERIOD.search(clauses[0][0])
    for clause,shared in clauses:
        # Conjunctive particles often repeat an action word, as in "확인하고".
        clause = re.sub(r'(확인|조회|계산|작성)하고$', r'\1해줘', clause)
        if steps and re.match(r'^(?:그걸|그\s*결과|조회한\s*(?:값|자료))(?:을|를)?(?:\s*기준으로|\s*로)?\s*', clause):
            clause = re.sub(r'^(?:그걸|그\s*결과|조회한\s*(?:값|자료))(?:을|를)?(?:\s*기준으로|\s*로)?\s*', '', clause)
            if '수당' in clause and steps[-1][1] in {'get_my_payroll','get_my_attendance','work:mobile','work:pay_stub','work:work_time'}:
                clause = '근무'+clause
        if CONTINUATION_END.search(clause) or RELATED_REFERENCE.match(clause):
            return ()
        if shared and SHARED_POLICY.search(clause) and REQUEST_END.search(tail):
            clause+=' 알려줘'
        if (shared and not REQUEST_END.search(clause) and re.search(r'근태|급여|연차|출장|근무표|교육',clause)
                and not re.search(r'규정|기준|절차',clause)):
            clause+=' 규정 알려줘' if re.search(r'규정|기준|절차',tail) else ' 조회해줘'
        if not REQUEST_END.search(clause):
            return ()
        clause = re.sub(r'(연차|연가)(?:도)(?=\s*(?:알려|보여|조회|확인))', r'\1', clause)
        if (steps and SELF_REFERENCE.search(clauses[0][0]) and re.match(r'^(?:근태|급여|근무표|교육)',clause)
                and not re.search(r'규정|기준|절차|방법',clause)):
            clause='내 '+clause
        tool=fast_tool(clause)
        if tool=='clarify_request' and leave_context and LEAVE_CASH_FOLLOWUP.match(clause) and calculation_request(clause):
            clause='연차 '+clause
            tool='calculate_leave'
        if (tool is None and hr_evidence.is_hr_question(clause) and not SELF_REFERENCE.search(clause)
                and re.search(r'(?:[?？]|(?:요|까|줘|주세요)\s*[.!]?)$', clause)):
            tool=fallback_tool(clause)
        payroll_choice = tool == 'clarify_request' and vague_payroll_match(clause)
        if len(clause)<2 or not tool or (tool=='clarify_request' and not payroll_choice):return ()
        if (shared_period and (tool in PERIOD_READS or tool.startswith('calculate_') or payroll_choice)
                and not PAY_PERIOD.search(clause) and not calculation_chat.has_work_date(clause)):
            clause=shared_period.group()+' '+clause
        steps.append((clause,tool))
        leave_context=bool(re.search(r'연차|연가',clause))
    policy_steps=[clause for clause,tool in steps if tool=='search_hr_rules']
    if len(policy_steps)>3:
        return ()
    scoped_steps=sum(bool(POLICY_SCOPE.search(clause)) for clause in policy_steps)
    if 0<scoped_steps<len(policy_steps):
        # An omitted employee type or grade may qualify the following clause.
        return ()
    previous_subjects=set()
    for clause in policy_steps:
        subjects=policy_subjects(clause)
        if len(policy_steps)>1 and (not subjects or subjects & previous_subjects or COMPARISON.search(normalized)):
            return ()
        previous_subjects.update(subjects)
    return tuple(steps)


def record_reply(session,query,tool,question=''):
    raw=hr_identity.fetch(session,query)
    label=raw['employees'][0]['display_label']
    if tool=='get_my_payroll':
        period=raw['payroll_periods']
        items=raw['payroll_items']
        confirmed=bool(period and period[0]['ordinary_wage_confirmed'] and period[0]['items_complete'])
        included=[item for item in items if item['ordinary_wage_included'] is True]
        wage=sum(item['amount_krw'] for item in included) if confirmed else None
        text=f'{query.period} 월 통상임금은 {wage:,}원입니다.' if wage is not None else f'{query.period} 통상임금은 미확인입니다.'
        fields=[dict(label=item['item_label'],value=f"{item['amount_krw']:,}원",detail='통상임금 포함' if item['ordinary_wage_included'] is True else '포함 여부 미확인' if item['ordinary_wage_included'] is None else '통상임금 제외') for item in items]
        source='급여 기준·급여 항목 원장'
        note='저장된 급여 기준입니다. 실제 지급 확정액·급여명세서는 연결 전입니다.'
        if re.search(r'연차.*수당|휴가.*보상금',question):
            text='연차수당 지급 확정 내역은 연결 전이므로 미확인입니다.';fields=[]
    else:
        rows=raw['attendance_records']
        fields=[dict(label=item['worked_on'],value='실근무 미확인' if item['actual_minutes'] is None else f"실근무 {item['actual_minutes']//60}시간 {item['actual_minutes']%60}분",detail='야간 미확인' if item['night_minutes'] is None else f"야간 {item['night_minutes']}분") for item in rows]
        text=f'{query.period} 본인 근태 기록 {len(rows)}건입니다.' if rows else '해당 월의 본인 근태 기록은 미확인입니다.'
        source='근태 기록 원장';note='저장된 시연 근태 기록을 조회했습니다.'
        as_of = hr_employee_work.today()
        context = hr_employee_work.WorkContext(session, hr_identity.principal(session), question, query.period, as_of)
        context.snapshots[query.period] = raw
        dates = hr_employee_work.date_mentions(question, as_of)
        adjusted = context.records('attendance_corrections', default={})
        if dates or any(day.startswith(query.period) for day in adjusted):
            details, _ = hr_employee_work.attendance(context)
            selected = (hr_employee_work.attendance_range(context, details) if dates
                        else [row for row in details if row['authority'] == '정정 승인 원장'])
            lines = [
                f"{row['day']} 출근 {hr_employee_work.clock_time(row['start'])} · "
                f"퇴근 {hr_employee_work.clock_time(row['end'])} · "
                f"실근로 {hr_employee_work.duration(row['minutes'])} · {row['authority']}"
                for row in selected
            ]
            shown = ' / '.join(lines[:3])
            if len(lines) > 3:
                shown += f' 외 {len(lines)-3}건'
            if dates:
                text = shown or '해당 날짜의 본인 출퇴근 기록은 미확인입니다.'
                fields = [dict(label=row['day'], value=line, detail=row['authority'])
                          for row, line in zip(selected, lines)]
            elif lines:
                text += f' 승인된 근태 정정 {len(lines)}건을 반영했습니다. {shown}'
            source = '시연 근태 원장·정정 승인 기록'
    return dict(kind='employee_record',tool=tool,employee_label=label,period=query.period,text=text,
        fields=fields,source=source,note=note,synthetic=True,access_scope='SELF',llm_calls=0)


def query_period(question,period):
    match=re.search(r'(20\d{2})\s*[-./년]\s*(\d{1,2})(?:\s*월|\b)',question)
    if match:
        month=int(match[2])
        if not 1<=month<=12:raise HTTPException(422,'조회 기준월은 1월부터 12월까지 입력해 주세요.')
        period=f'{match[1]}-{month:02d}'
    elif re.search(r'지난\s*달|전월',question):
        today=datetime.now(ZoneInfo('Asia/Seoul'));period=f'{today.year if today.month>1 else today.year-1}-{today.month-1 if today.month>1 else 12:02d}'
    return period


def clarify_request(question, period=None):
    q = hr_preflight.normalize(question)
    if match := vague_payroll_match(q):
        mentioned = PAYROLL_MONTH.search(q)
        selected = mentioned.group() if mentioned else period
        if selected and (month := re.fullmatch(r'(\d{1,2})\s*월(?:분)?', selected)):
            selected = f'{hr_employee_work.today().year}년 {month[1]}월'
        prefix = f'{selected} ' if selected else ''
        if not match['allowance']:
            return '내 급여 자료를 조회할까요, 급여 지급 규정을 확인할까요?', [
                f'{prefix}내 급여 기준 조회해줘', '급여 지급 기준을 알려줘',
            ]
        from .hr_payroll import requested_allowance_kinds
        kinds = requested_allowance_kinds(match['allowance']) if match['allowance'] != '야근비' else ()
        subject = ('·'.join(kinds) if kinds else '근무') + '수당'
        return '내 지급내역을 조회할까요, 예상 수당을 계산할까요, 지급 기준을 확인할까요?', [
            f'{prefix}내 {subject} 지급내역 조회해줘',
            f'{prefix}{subject} 계산해줘',
            f'{subject} 지급 기준을 알려줘',
        ]
    if re.search(r'수당|보상금',question):
        if re.search(r'연차|연가|휴가\s*보상금',question):
            choices=['지급된 연차수당 내역 조회해줘','연차수당 계산해줘']
        else:
            choices=['근무수당 지급내역 검증해줘','근무수당 계산해줘']
        return '저장된 지급내역을 확인할까요, 조건을 입력해 예상 수당을 계산할까요?',choices
    if re.search(r'급여|보수|월급|통상임금',question):
        return '내 급여 자료를 조회할까요, 급여 지급 규정을 확인할까요?',['내 급여 기준 조회해줘','급여 지급 기준을 알려줘']
    return '어떤 자료나 계산이 필요한지 업무 이름을 넣어 다시 질문해 주세요.',[]


@hr_trace.timed("personal_tool")
def execute_tool(session,question,period,tool):
    demo = hr_demo_cases.selected_example(hr_preflight.normalize(question)) if tool == 'calculate_work' else None
    if tool.startswith('calculate_') and not demo and not calculation_request(question):tool='clarify_request'
    base=dict(tool=tool,selection='code')
    if tool=='search_hr_rules':return dict(**base,action='rag')
    if tool=='clarify_request':
        message,choices=clarify_request(question,period)
        return dict(**base,action='clarification',text=message,choices=choices)
    if session.get('mode')=='supabase' and tool in {'work:benefits', 'work:benefit_request', 'work:draft:benefit_request'}:
        if re.search(r'다른\s*직원|타인|동료의|남의|전체\s*직원|\b(?:hr\.[a-z0-9_]+|demo-e\d+)\b', question, re.I):
            raise HTTPException(403,'로그인한 본인의 복지 정보만 확인할 수 있어요.')
        company_catalog = hr_welfare_company.catalog(session)
        result = (hr_welfare_company.recommend(company_catalog) if tool == 'work:benefits'
                  else hr_welfare_company.draft(company_catalog, question))
        return dict(**base, action='employee_work', result=result)
    # Tool selection cannot supply an owner, employee id, or tenant.
    identity=hr_identity.principal(session)
    targets=re.findall(r'\b(?:hr\.[a-z0-9_]+|demo-e\d+)\b',question,re.I)
    if any(target.lower() not in {identity['username'],identity['employee_id'].lower()} for target in targets):
        raise HTTPException(403,'로그인한 본인의 업무 자료만 조회할 수 있어요.')
    if tool == 'work:attendance_close':
        as_of = hr_employee_work.today()
        window = hr_attendance_close_tool.period_window(question, as_of, period)
        selected = hr_attendance_close_tool.open_day(question)
        trace = dict(selection='code', model_requested=False)
        if selected is None:
            hr_runtime.limit('attendance_close_tool', identity['id'], 8, 60)
            window, trace = hr_attendance_close_tool.choose_window(window, as_of)
        context = hr_employee_work.WorkContext(session, identity, question, window.start.strftime('%Y-%m'), as_of)
        result = hr_attendance_close.result_for(context, window, selected)
        return dict(tool=hr_attendance_close_tool.TOOL_NAME, selection=trace['selection'],
            action='employee_work', result=hr_work_store.bind_reply(identity, result),
            tool_execution=trace, llm_calls=int(trace['model_requested']))
    if tool == 'recruitment_review':
        from . import hr_recruitment_document_review
        catalog = hr_recruitment_document_review.catalog(identity)
        if recruitment_triage_request(question):
            catalog['initial_view'] = 'triage'
        return dict(**base, action='recruitment_review', result=catalog)
    if demo:
        if not hr_demo_cases.available_to(identity):
            raise HTTPException(404, '이 계정에는 해당 수당 시연 자료가 없어요.')
        question = demo.question
    period=query_period(question,period)
    if tool.startswith('work:'):
        as_of=hr_employee_work.today()
        if tool not in {'work:leave_request', 'work:draft:leave_request'}:
            days=hr_employee_work.date_mentions(question,as_of)
            if not period and days:
                period=days[0].strftime('%Y-%m')
            if not period and (match:=re.search(r'(?<!\d)(\d{1,2})\s*월(?!\s*\d+\s*일)',question)):
                month=int(match[1])
                if not 1<=month<=12:
                    raise HTTPException(422,'조회 기준월은 1월부터 12월까지 입력해 주세요.')
                period=f'{as_of.year}-{month:02d}'
        context=hr_employee_work.WorkContext(session,identity,question,period or as_of.strftime('%Y-%m'),as_of)
        try:
            result=hr_employee_work.execute(tool[5:],context)
        except calculation_data.DataUnavailable as error:
            result=hr_employee_work.answer('본인 업무 자료 확인',str(error))
        return dict(**base,action='employee_work',result=hr_work_store.bind_reply(identity,result))
    if tool == 'get_my_attendance' and not period:
        dates = hr_employee_work.date_mentions(question, hr_employee_work.today())
        if dates:
            period = dates[0].strftime('%Y-%m')
    kind='work' if tool=='calculate_work' else 'leave'
    work_dates=None
    if kind=='work' and calculation_chat.has_work_date(question):
        try:
            day_now=datetime.now(ZoneInfo('Asia/Seoul')).date()
            work_dates=list(dict.fromkeys(day for start,_,day in calculation_chat.dates(question,day_now)
                                         if not calculation_chat.is_basis_date(question,start)))
            period=work_dates[0].strftime('%Y-%m')
            if any(day.strftime('%Y-%m')!=period for day in work_dates):
                raise HTTPException(422,'임금 기준월이 다른 근무는 월별로 나눠 계산해 주세요.')
        except ValueError:
            raise HTTPException(422,'근무 날짜를 확인해 주세요.') from None
    query=hr_identity.own_query(session,kind=kind,period=period,
        include_cash=tool=='calculate_leave' and bool(re.search(r'수당|보상금|돈|금액|환산',question)),work_dates=work_dates)
    if tool.startswith('calculate_'):
        result = dict(**base,action='calculation',kind=kind,query=query.model_dump(mode='json'))
        if demo:
            result['execution_question'] = demo.question
        return result
    try:
        if tool=='get_my_leave_balance':
            result=hr_leave_balance.summarize(query,hr_identity.fetch(session,query))
            result.update(provider='LOCAL_PERSONAL_SYNTHETIC',access_scope='SELF',identity_bound=True)
            action='leave_balance'
        else:result=record_reply(session,query,tool,question);action='employee_record'
    except calculation_data.DataUnavailable as error:
        raise HTTPException(503,str(error)) from None
    return dict(**base,action=action,result=result)


def execute_compound(session,plan,period):
    for question,_ in plan:
        decision=hr_preflight.blocked(question)
        if decision:return dict(action='clarification',text=decision.text,choices=[])
    if len(plan)>MAX_STEPS:
        return dict(action='clarification',text=f'한 메시지에서 최대 {MAX_STEPS}개 업무를 처리할 수 있어요. 요청을 나눠서 보내 주세요.',choices=[])
    def run(step):
        question,tool=step
        try:
            result=execute_tool(session,question,period,tool)
        except HTTPException as error:
            if error.status_code == 403:
                message=error.detail
            elif error.status_code == 401:
                message='이 업무는 개인 계정으로 로그인한 뒤 이용할 수 있어요.'
            elif error.status_code==422:
                message='조회 기준월이나 계산 조건을 다시 확인해 주세요.'
            elif error.status_code==503:
                message='본인 자료를 불러오지 못했어요. 잠시 뒤 다시 시도해 주세요.'
            else:
                raise
            result=dict(action='clarification',text=message,choices=[])
        return dict(question=question,route=result)

    independent=all(tool.startswith(('get_my_','work:')) and tool not in {'work:attendance_flow'} for _,tool in plan)
    sequential_words=r'(?:그\s*다음|이어서|위\s*(?:결과|값)|그걸|기준으로|있으면)'
    if independent and not any(re.search(sequential_words,question) for question,_ in plan):
        with ThreadPoolExecutor(max_workers=min(len(plan),MAX_STEPS)) as executor:
            steps=list(executor.map(run,plan))
    else:
        steps=[]
        has_calculation=False
        for question,tool in plan:
            if tool.startswith('calculate_') and has_calculation:
                route=dict(action='clarification',text='진행 중인 계산을 마친 뒤 이 계산을 시작해 주세요.',choices=[question] if len(question)<=100 else [])
                step=dict(question=question,route=route)
            else:
                step=run((question,tool))
                has_calculation=has_calculation or step['route']['action']=='calculation'
            steps.append(step)
    return dict(action='compound',steps=steps)


@router.post('/assistant-route')
def dispatch(payload:Turn,session=Depends(current)):
    hr_runtime.limit('tool_route',str(id(session)),30,60)
    if session['mode'] == 'reference':
        from . import hr_data_policy
        from .hr_attendance_reference import CorrectionInputs
        prior = (CorrectionInputs.model_validate(payload.attendance_correction).model_dump(mode='json', exclude_none=True)
                 if payload.attendance_correction else None)
        return JSONResponse(hr_data_policy.route_reference(payload.question, session, prior, offboarding_choice=payload.offboarding_choice),
                            headers={**hr_data_policy.HEADERS, 'X-Klink-LLM-Calls': '0'})
    gate=hr_preflight.decide(payload.question)
    if gate and gate.kind=='out_of_scope':
        return JSONResponse(dict(action='clarification',text=gate.text,choices=[]),headers=hr_preflight.LOCAL_HEADERS)
    if gate:return JSONResponse(dict(action='rag',tool='search_hr_rules',selection='code'),headers=HEADERS)
    question=hr_scope.employee_question(payload.question)
    if session.get('mode')=='supabase':
        welfare_task = hr_welfare.choose(question)
        if (welfare_task is None and re.search(r'복리\s*후생|복지', question)
                and re.search(r'본인\s*인사|내\s*(?:인사|db)|나의\s*인사', question, re.I)
                and re.search(r'대조|분석|추천|정리', question)):
            welfare_task = 'benefits'
        if welfare_task in {'benefits', 'benefit_request'}:
            return JSONResponse(execute_tool(session,question,None,'work:'+welfare_task),headers=HEADERS)
        if session.get('company_welfare'):
            return JSONResponse(dict(action='clarification',text='회사 복지 조회나 신청 초안을 요청해 주세요.',
                choices=['내 인사정보로 복지혜택을 정리해줘']),headers=HEADERS)
    from . import hr_policy_detail
    if not payload.offboarding_choice and hr_policy_detail.requested(question):
        return JSONResponse(dict(action='rag',tool='search_hr_rules',selection='code'),headers=HEADERS)
    exit_intent = hr_offboarding_intent.classify(question) if session.get('personal_identity') else None
    if session.get('personal_identity') and (payload.offboarding_choice or exit_intent):
        from . import hr_offboarding_reference
        if (exit_intent and not payload.offboarding_choice and exit_intent.kind not in {'rules', 'exit_mail'}
                and not hr_offboarding_intent.independent_requests(question)
                and not re.search(r'초안\s*만|내려받|다운로드|공개\s*서식|원본\s*(?:양식|서식)', question)):
            task = hr_work_catalog.choose(question)
            personal_draft = {'resignation': 'resignation', 'handover': 'handover', 'exit_checklist': 'plan'}
            if (personal_draft.get(task) == exit_intent.kind
                    or task == 'offboarding' and re.search(r'상태|현황|내역|조회', question)):
                return JSONResponse(execute_tool(session, question, payload.period, 'work:' + task), headers=HEADERS)
        if preparation := hr_offboarding_reference.route(question, payload.offboarding_choice):
            return JSONResponse(preparation, headers=HEADERS)
    if hr_attendance_close_tool.requested(question):
        return JSONResponse(execute_tool(session,question,payload.period,'work:attendance_close'),headers=HEADERS)
    if action := hr_payroll_investigation.command(question):
        identity = hr_identity.principal(session)
        targets = re.findall(r'\b(?:hr\.[a-z0-9_]+|demo-e\d+)\b', question, re.I)
        if (any(target.lower() not in {identity['username'], identity['employee_id'].lower()} for target in targets)
                or re.search(r'다른\s*(?:직원|사람|계정)|동료의|타인', question)):
            raise HTTPException(403, '로그인한 본인의 업무 자료만 조회할 수 있어요.')
        as_of = hr_employee_work.today()
        ctx = hr_employee_work.WorkContext(session, identity, question, as_of.strftime('%Y-%m'), as_of)
        goal = hr_payroll_investigation.plan(question, payload.period, as_of) if action == 'start' else None
        result = hr_payroll_investigation.start(ctx, goal)
        return JSONResponse(dict(action='employee_work', tool='work:payroll_investigation', selection='code',
                                 result=hr_work_store.bind_reply(identity, result)), headers=HEADERS)
    if hr_work_catalog.choose(question)=='attendance_flow':
        return JSONResponse(execute_tool(session,question,payload.period,'work:attendance_flow'),headers=HEADERS)
    plan=compound_plan(question)
    if plan:return JSONResponse(execute_compound(session,plan,payload.period),headers=HEADERS)
    tool=fast_tool(question) or fallback_tool(question)
    return JSONResponse(execute_tool(session,question,payload.period,tool),headers=HEADERS)
