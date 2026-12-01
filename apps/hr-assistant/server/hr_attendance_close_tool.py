"""One read-only model tool for an explicitly requested attendance close check."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
import json
import re

from fastapi import HTTPException

from . import benefit_explanation, hr_preflight, hr_trace


TOOL_NAME = 'review_my_attendance_close'
QUICK_PROMPT = '이번 달 근태 마감 전에 내가 처리할 것만 알려줘'
WEEK = re.compile(r'(이번|지난)\s*주(?:\s*([월화수목금토일])요일)?')
MONTH = re.compile(r'(?:(20\d{2})\s*년\s*)?(?<!\d)(\d{1,2})\s*월(?!\s*\d+\s*일)'
                   r'|(?<!\d)(20\d{2})-(\d{2})(?![-\d])')
OPEN = re.compile(r'^(20\d{2}-\d{2}-\d{2})\s+근태\s*마감\s*정정(?:\s*신청서)?\s*열어\s*(?:줘|주세요)[.!?]*$')
TOOL = dict(type='function', name=TOOL_NAME, strict=True,
    description='Compare the current employee’s attendance and approved exceptions for an inclusive date range.',
    parameters=dict(type='object', additionalProperties=False, required=['start_day', 'end_day'],
        properties={'start_day': {'type': 'string', 'description': 'First calendar day in YYYY-MM-DD'},
                    'end_day': {'type': 'string', 'description': 'Last calendar day in YYYY-MM-DD'}}))


@dataclass(frozen=True)
class Window:
    start: date
    end: date
    clue: str


def requested(question):
    text = hr_preflight.normalize(question)
    if OPEN.fullmatch(text):
        return True
    if re.search(r'규정|어떤\s*기준|절차|방법|마감일.{0,10}언제', text):
        return False
    return bool(re.search(r'(?:근태|출퇴근|근무\s*기록)\s*마감', text)
                or (not re.search(r'급여|연말정산|연차|경비|비용|평가', text)
                    and re.search(r'마감.{0,24}(?:내가|내\s*근태|처리할|정정할|할\s*일)', text))
                or re.search(r'(?:반차|출장|교대\s*변경).{0,30}정정.{0,6}(?:해야|필요)', text))


def open_day(question):
    match = OPEN.fullmatch(hr_preflight.normalize(question))
    if not match:
        return None
    try:
        return date.fromisoformat(match[1])
    except ValueError:
        raise HTTPException(422, '정정할 날짜를 확인해 주세요.') from None


def period_window(question, as_of, period=None):
    from . import hr_employee_work as work

    text = hr_preflight.normalize(question)
    mentions = list(work.DATE_MENTION.finditer(text))
    try:
        if len(mentions) > 2:
            raise ValueError
        if mentions:
            days = [date(int(match[1] or as_of.year), int(match[2]), int(match[3])) for match in mentions]
            start, end = days[0], days[-1]
            clue = str(start) if start == end else f'{start} ~ {end}'
        elif week := WEEK.search(text):
            start = as_of - timedelta(days=as_of.weekday() + (7 if week[1] == '지난' else 0))
            if week[2]:
                start += timedelta(days='월화수목금토일'.index(week[2]))
                end = start
            else:
                end = start + timedelta(days=6)
            clue = week[0]
        elif month := MONTH.search(text):
            year = int(month[1] or month[3] or as_of.year)
            number = int(month[2] or month[4])
            start = date(year, number, 1)
            end = date(year, number, monthrange(year, number)[1])
            clue = start.strftime('%Y-%m')
        elif relative := re.search(r'(?<![가-힣])(어제|오늘)(?![가-힣])', text):
            start = end = as_of - timedelta(days=relative[1] == '어제')
            clue = relative[1]
        else:
            start = as_of.replace(day=1)
            if re.search(r'지난\s*달|전월', text):
                start = (start - timedelta(days=1)).replace(day=1)
            elif period:
                start = date.fromisoformat(period + '-01')
            end = start.replace(day=monthrange(start.year, start.month)[1])
            clue = start.strftime('%Y-%m')
        if not date(2000, 1, 1) <= start <= min(end, as_of) or (end-start).days > 30:
            raise ValueError
    except ValueError:
        raise HTTPException(422, '조회 기간은 오늘까지 31일 이내로 입력해 주세요.') from None
    return Window(start, min(end, as_of), clue)


@hr_trace.timed('attendance_close_tool_selection')
def choose_window(window, as_of):
    """Send only the date clue, never HR records, questions, IDs or form content."""
    trace = dict(selection='code', model_requested=False, model_completed=False, input_tokens=None)
    key, model = benefit_explanation.settings()
    if not key or not model:
        return window, dict(trace, reason='model_configuration_missing')
    from openai import OpenAI

    payload = dict(model=model, tools=[TOOL], tool_choice={'type': 'function', 'name': TOOL_NAME},
        parallel_tool_calls=False, truncation='disabled',
        instructions=('Use the tool to get the signed-in employee’s due items. Resolve the given Korean date clue '
                      'to an inclusive range. A year-month means the full calendar month. Weeks begin on Monday. '
                      'Cap the end at today, in Asia/Seoul. Input contains a date clue only.'),
        input=json.dumps({'today': str(as_of), 'date_clue': window.clue}, ensure_ascii=False))
    try:
        with OpenAI(api_key=key, timeout=12, max_retries=0) as client:
            tokens = client.responses.input_tokens.count(**payload).input_tokens
            if not 0 < tokens <= 1536:
                return window, dict(trace, reason='input_token_limit')
            trace.update(input_tokens=tokens, model_requested=True)
            response = client.responses.create(**payload, store=False, max_output_tokens=600)
        calls = [item for item in response.output if item.type == 'function_call']
        if response.status == 'completed' and len(calls) == 1 and calls[0].name == TOOL_NAME:
            args = json.loads(calls[0].arguments)
            if args == {'start_day': str(window.start), 'end_day': str(window.end)}:
                dates = Window(date.fromisoformat(args['start_day']), date.fromisoformat(args['end_day']), window.clue)
                return dates, dict(trace, selection='model_tool_call', model_completed=True)
        return window, dict(trace, reason='tool_arguments_unverified')
    except Exception as error:
        # Provider errors can contain request content and credentials. Report a bounded status only.
        status = getattr(error, 'status_code', None)
        if getattr(error, 'code', None) == 'insufficient_quota':
            reason = 'insufficient_quota'
        else:
            reason = f'http_{status}' if type(status) is int else 'model_unavailable'
        return window, dict(trace, reason=reason)
