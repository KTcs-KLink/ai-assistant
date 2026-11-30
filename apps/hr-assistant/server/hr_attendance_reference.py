"""Attendance tools that use only values explicitly supplied in K:LINK chat."""
import re
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import hr_attendance, hr_attendance_close_tool, hr_employee_work, hr_preflight
from .hr_tools import Turn


INPUT_SOURCE = '사용자가 채팅에 입력한 시간'
DIRECT_EXAMPLE = '근무시간 출근 09:00 퇴근 18:00 휴게 1시간 계산해줘'
WHAT_IF_EXAMPLE = '주간 누적 41시간 30분, 금요일 8시간 더 일하면 주간 합계는?'
NORMATIVE = re.compile(r'규정|조문|원문|절차|취업규칙|근로기준법|법적|위반|징계|가산\s*기준')
WORK_HOURS = re.compile(r'(?:실\s*)?(?:근무|근로)\s*시간|출퇴근')
WHAT_IF = re.compile(r'(?:주간|이번\s*주).{0,65}(?:더\s*(?:일|근무)|가정|시뮬레이션)'
                     r'|(?:더\s*(?:일|근무)|가정).{0,30}(?:주간|이번\s*주)')
HOURS = r'(\d{1,3})\s*시간(?:\s*(\d{1,2})\s*분)?'

class CorrectionInputs(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    day: date | None = None
    end_day: date | None = None
    check_in: str | None = Field(None, pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    check_out: str | None = Field(None, pattern=r'^([01]\d|2[0-3]):[0-5]\d$')
    break_minutes: int | None = Field(None, ge=0, le=1440)
    reason: str | None = Field(None, min_length=1, max_length=500)


class ReferenceTurn(Turn):
    attendance_correction: CorrectionInputs | None = None


CORRECTION_LABELS = {'day':'대상 근무일', 'check_in':'정정 출근 시각', 'check_out':'정정 퇴근 시각',
                     'end_day':'퇴근일', 'break_minutes':'정정 휴게시간(분)', 'reason':'정정 사유'}
CORRECTION_FIELDS = re.compile(r'^(?:대상일|근무일|출근|퇴근|휴게|(?:정정|신청)\s*(?:사유|이유)|사유|이유|어제|오늘|(?:\d{4}[-./년]\s*)?\d{1,2}[-./월])')
CORRECTION_SUBMIT = re.compile(r'^(?:(?:이대로|그대로|신청서(?:를)?)\s*)*(?:제출|결재\s*(?:요청|상신)|신청)(?:해\s*(?:줘|주세요|줄래요?)?)?[.!?]*$')


def correction_reply(question, previous):
    text = hr_preflight.normalize(question)
    if previous is not None and re.fullmatch(r'(?:정정\s*)?(?:초안\s*)?(?:취소|종료|그만)(?:해\s*(?:줘|주세요))?[.!?]*', text):
        return dict(action='clarification', text='정정 초안 작성을 종료했어요.', choices=[])
    if previous is not None and CORRECTION_SUBMIT.fullmatch(text):
        return input_receipt(hr_employee_work.answer('근태 정정 신청서 초안',
            '이 화면에서는 초안까지 작성할 수 있어요. 실제 제출은 회사 근태 시스템에서 진행해 주세요.',
            attendance_correction=previous))
    new_request = hr_attendance.correction_requested(text)
    if not new_request:
        if previous is None or not CORRECTION_FIELDS.match(text):
            return None
        if re.search(r'규정|절차|방법|기준|무엇|언제|얼마|왜|보여|조회|계산|\?|연차|급여|교육', text) and not re.match(r'^(?:정정\s*|신청\s*)?(?:사유|이유)', text):
            return None
    values = dict(previous or {})
    if new_request and re.search(r'새(?:로운)?\s*(?:신청|정정)|다른\s*(?:날|건)', text):
        values.clear()
    try:
        day = hr_employee_work.today()
        reason = re.search(r'(?:신청\s*|정정\s*)?(?:사유|이유)\s*(?:[:=：]|은|는)?\s*', question)
        field_text = question[:reason.start()] if reason else question
        if len(hr_employee_work.date_mentions(field_text, day)) > 1 and '퇴근일' not in field_text:
            raise HTTPException(422, '근무일은 한 번에 하루씩 입력해 주세요.')
        entered = hr_attendance.chat_values(field_text, day, values)
        if reason and (detail := question[reason.end():].strip()):
            entered['reason'] = detail
        if 'break_minutes' in entered and int(entered['break_minutes']) > 1440:
            raise HTTPException(422, '휴게시간은 하루 범위에서 분 단위로 입력해 주세요.')
        if 'day' in entered and values.get('day') != entered['day']:
            values.pop('end_day', None)
        values.update(entered)
        if not values.get('day') or not any(k in values for k in ('check_in', 'check_out', 'break_minutes')) or not values.get('reason'):
            missing = [label for label, present in (
                ('대상 근무일', values.get('day')),
                ('바꿀 출근·퇴근 시각 또는 휴게시간', any(k in values for k in ('check_in','check_out','break_minutes'))),
                ('정정 사유', values.get('reason'))) if not present]
            message = '근태 정정 신청서 초안을 작성할게요. ' + ', '.join(missing) + ' 정보를 알려 주세요.'
            if not values:
                message += ' 예를 들어 “11월 26일, 퇴근 18:30, 사유는 퇴근 태그 누락”처럼 입력하세요.'
            message += ' 실제 제출은 회사 근태 시스템에서 진행해 주세요.'
        else:
            message = '입력하신 내용으로 정정 신청서 초안을 작성했어요. 변경할 항목은 채팅에 다시 적어 주세요. 실제 제출은 회사 근태 시스템에서 진행해 주세요.'
            if values.get('end_day') and (date.fromisoformat(values['end_day']) - date.fromisoformat(values['day'])).days not in (0, 1):
                raise HTTPException(422, '퇴근일은 대상 근무일 또는 그 다음 날로 입력해 주세요.')
            if values.get('check_in') and values.get('check_out'):
                start = datetime.fromisoformat(values['day'] + 'T' + values['check_in'])
                end = datetime.fromisoformat(values.get('end_day', values['day']) + 'T' + values['check_out'])
                if end <= start:
                    message = '퇴근 시각이 출근보다 이르거나 같아요. 자정을 넘겼다면 퇴근일도 알려 주세요.'
                elif timedelta(minutes=int(values.get('break_minutes', 0))) > end - start:
                    message = '휴게시간이 입력한 출퇴근 간격보다 길어요. 휴게시간을 다시 알려 주세요.'
    except HTTPException as error:
        message = str(error.detail)
        values = dict(previous or {})
    rows = [(label, str(values[key])) for key,label in CORRECTION_LABELS.items() if key in values]
    return input_receipt(hr_employee_work.answer('근태 정정 신청서 초안', message,
        tables=[hr_employee_work.grid('입력한 정정 내용', ('항목','입력값'), rows)] if rows else [],
        sources=[hr_employee_work.basis('이 대화에서 직접 입력한 정정 내용')] if rows else [],
        attendance_correction=values))


def input_receipt(reply):
    return dict(action='employee_work', data_mode='REFERENCE_ONLY', selection='code',
                result=dict(reply, synthetic=False, access_scope='REFERENCE', data_source='USER_INPUT'))


def read_minutes(match):
    if not match:
        return None
    hours, remainder = int(match[1]), int(match[2] or 0)
    if not 0 <= hours <= 168 or remainder >= 60 or hours * 60 + remainder > 168 * 60:
        raise HTTPException(422, '주간 시간은 0시간부터 168시간까지 입력해 주세요.')
    return hours * 60 + remainder


def calculate_what_if(text):
    total = read_minutes(re.search(r'(?:현재|누적|지금까지)(?:\s*(?:주간|근무|합계|시간|은|는|이|가|:))*\s*' + HOURS, text))
    extra = read_minutes(re.search(HOURS + r'\s*(?:을|를)?\s*(?:더\s*(?:일|근무)|추가)', text))
    cap = read_minutes(re.search(r'(?:한도|상한)(?:\s*(?:를|을|이|가|는|은|\s*:))*\s*' + HOURS, text))
    if total is None or extra is None:
        return dict(action='clarification', text='현재 주간 누적시간과 추가로 근무할 시간을 함께 입력해 주세요.',
                    choices=[WHAT_IF_EXAMPLE], data_mode='REFERENCE_ONLY')
    projection = total + extra
    if projection > 168 * 60:
        raise HTTPException(422, '주간 예상 합계가 168시간을 넘어요. 입력 시간을 확인해 주세요.')
    duration = hr_employee_work.duration
    message = f'누적 {duration(total)} + 추가 {duration(extra)} = 예상 {duration(projection)}입니다.'
    if cap is not None:
        difference = cap - projection
        message += (f' 입력한 한도까지 {duration(difference)} 남습니다.' if difference >= 0
                    else f' 입력한 한도보다 {duration(-difference)} 많습니다.')
    return input_receipt(hr_employee_work.answer('주간 근무시간 가정 계산', message,
                         sources=[hr_employee_work.basis(INPUT_SOURCE + ' · 가정 계산')]))


def route(question, correction=None):
    text = hr_preflight.normalize(question)
    if reply := correction_reply(question, correction):
        return reply
    if NORMATIVE.search(text) or re.search(r'급여|수당|연차수당', text):
        return None
    if WHAT_IF.search(text):
        return calculate_what_if(text)
    if WORK_HOURS.search(text) and re.search(r'계산|합계|얼마|몇\s*시간', text):
        as_of = hr_employee_work.today()
        supplied = hr_attendance.supplied_calculation(
            SimpleNamespace(question=text, as_of=as_of, period=as_of.strftime('%Y-%m')))
        if supplied:
            return input_receipt(supplied)
    if (hr_attendance_close_tool.requested(text)
            or re.search(r'(?:근태|출퇴근).{0,20}(?:이상|정정|누락|신청|결재|기록\s*조회)|'
                         r'(?:출근|퇴근).{0,12}(?:태그|기록).{0,14}(?:못\s*했|누락)', text)):
        return dict(action='clarification', text='본인 근태 조회와 정정 신청에는 회사 직원 원장과 결재 연결이 필요합니다. '
                    '직접 입력한 시간 계산과 한전 원문에서의 근태 규정 조회를 이용할 수 있어요.',
                    choices=[DIRECT_EXAMPLE, '근태 정정 관련 규정과 원문을 찾아줘'],
                    data_mode='REFERENCE_ONLY', synthetic=False)
    return None
