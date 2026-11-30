"""Bounded chat calculations, optionally prefilled by a verified synthetic DB snapshot.

Only user-written or authorized DB values are extracted. Missing values stay missing; the user
confirms the displayed assumptions before the existing exact engines run.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field, field_validator, model_validator, ValidationError
from pydantic_core import PydanticCustomError

from . import leave_calculator as leave, work_allowance as work
from .leave_api import HEADERS
from . import hr_trace
from . import calculation_form
from . import calculation_data
from . import calculation_rules
from . import hr_preflight

router=APIRouter(tags=['calculation-chat'])
Kind=Literal['work','leave']
NUMBER=r'(?:\d+(?:\.\d+)?|열두|열한|다섯|여섯|일곱|여덟|아홉|한|두|세|네|열)'
KOREAN=dict(zip(['한','두','세','네','다섯','여섯','일곱','여덟','아홉','열','열한','열두'],range(1,13)))
MONEY=r'\d[\d,]*(?:\.\d+)?(?:\s*[억만천백십](?:\s*\d[\d,]*(?:\.\d+)?)?)*(?:\s*원)?'
DATE=re.compile(r'(?<!\d)(\d{4})[./년-]\s*(\d{1,2})[./월-]\s*(\d{1,2})일?|(?<!\d)(\d{1,2})월\s*(\d{1,2})일|오늘|어제|그제')
TIME=rf'(?P<h>{NUMBER})\s*시간(?:(?:\s*(?P<m>\d+)\s*분)|(?P<half>\s*반))?|(?P<minutes>\d+)\s*분'
OVERTIME_TERMS=r'잔업|초근|오버\s*타임'
OVERTIME_LABEL=rf'연장|시간\s*외|(?:초과|추가)\s*근(?:무|로)|{OVERTIME_TERMS}'
OVERTIME_AFTER_TIME=re.compile(
    rf'(?<![\d.])(?:{TIME})\s*(?:(?:초과|연장|추가)\s*근(?:무|로)|시간\s*외\s*근(?:무|로)'
    rf'|연장\s*(?:했|하|한)|{OVERTIME_TERMS}|더\s*(?:근무|일했|일하|일한))')
BASIS_DATE_PREFIX=re.compile(r'기준일\s*(?:은|는|[:=])?\s*$')
CONFIRM=re.compile(r'^(?:네[,.! ]*|예[,.! ]*)?(?:확인(?:했어요|했습니다|하고)?\s*)?(?:계산해\s*(?:줘|주세요)|계산|맞아요|맞아|네|예|응)[.! ]*$')
CANCEL=re.compile(r'^(?:계산\s*)?(?:취소|종료|그만|중지)(?:할게요|해줘|할래|해주세요)?[.! ]*$')


class ChatInput(leave.Strict):
    kind: Kind
    messages: list[str] = Field(min_length=1,max_length=24)
    form_values: calculation_form.FormValues | None = None
    data_query: calculation_data.DataQuery | None = None
    data_revision: str | None = Field(default=None,pattern=r'^[0-9a-f]{64}$')
    rules_revision: str | None = Field(default=None,pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def matching_form(self):
        if self.form_values is not None and self.form_values.kind!=self.kind:
            raise ValueError('계산 종류와 입력표가 일치하지 않습니다.')
        if self.data_query is not None and self.data_query.kind!=self.kind:
            raise ValueError('DB 조회와 계산 종류가 일치하지 않습니다.')
        return self

    @field_validator('messages')
    @classmethod
    def bounded(cls,values):
        if any(not 1<=len(v.strip())<=500 for v in values) or sum(map(len,values))>6000:
            raise ValueError('계산 대화를 줄여 새 계산으로 시작해 주세요.')
        for value in values:
            decision=hr_preflight.blocked(value)
            if decision:
                raise PydanticCustomError('hr_guardrail',decision.text,{'rule_id':decision.rule_id})
        return values


def dec(value):
    return Decimal(KOREAN[value]) if value in KOREAN else Decimal(value)


def money(value):
    units={'억':100_000_000,'만':10000,'천':1000,'백':100,'십':10,'':1}
    parts=re.findall(r'(\d[\d,]*(?:\.\d+)?)\s*([억만천백십]?)',value.removesuffix('원'))
    return sum((dec(n.replace(',',''))*units[u] for n,u in parts),Decimal(0))


def duration_match(text,label):
    field_suffix=r'(?:\s*(?:은|는|이|가|을|를|으로|로|시간|근무|근로|수당|인정|합계|총|[:=]))*'
    return re.search(rf'(?:{label}){field_suffix}(?:\s*다시)?\s*(?:{TIME})',text)


def duration_minutes(found):
    if not found:return None
    value=(dec(found['h'])*60 if found['h'] else Decimal(0)) + (Decimal(found['m']) if found['m'] else 0)
    if found['half']:value+=30
    if found['minutes']:value+=Decimal(found['minutes'])
    if value!=value.to_integral_value():raise ValueError('시간을 분 단위로 정확히 입력해 주세요. 소수 분은 반올림하지 않았어요.')
    return int(value)


def duration(text,label):
    return duration_minutes(duration_match(text,label))


def overtime_duration_match(text):
    return duration_match(text,OVERTIME_LABEL) or OVERTIME_AFTER_TIME.search(text)


def is_basis_date(text,start):
    return bool(BASIS_DATE_PREFIX.search(text[max(0,start-12):start]))


def has_work_date(text):
    return any(not is_basis_date(text,match.start()) for match in DATE.finditer(text))


def dates(text,today):
    result=[]
    for match in DATE.finditer(text):
        value=match.group()
        if value in {'오늘','어제','그제'}:day=today-timedelta(days={'오늘':0,'어제':1,'그제':2}[value])
        elif match[1]:day=date(int(match[1]),int(match[2]),int(match[3]))
        else:day=date(today.year,int(match[4]),int(match[5]))
        result.append((match.start(),match.end(),day))
    return result


def next_input(slots,kind,today):
    """One missing input, derived from already supplied values, never a guess."""
    if slots.get('wage') is not None and not 0<slots['wage']<=100_000_000:return 'wage',None
    if (kind=='work' or slots['wants_cash']) and slots.get('wage') is not None and not slots['wage_confirmed']:
        return ('hourly_wage_confirmation' if slots.get('wage_is_hourly') else 'wage_confirmation'),None
    if kind=='work':
        if slots.get('wage') is None:return 'wage',None
        if not slots['days']:return 'worked_on',None
        for day,values in sorted(slots['days'].items()):
            if not values.get('day_type'):return 'day_type',day
            actual=values.get('actual_minutes')
            if actual is None:return 'actual_minutes',day
            if values['day_type']=='workday' and 'overtime_minutes' not in values and (actual>480 or slots.get('ask_overtime')):
                return 'overtime_minutes',day
            if slots.get('ask_night') and 'night_minutes' not in values:return 'night_minutes',day
        if 'week_start' not in slots:return 'week_start',None
    else:
        if slots.get('grant') is None and not slots.get('hire_date'):
            return ('hire_date' if slots.get('grant_unknown') else 'grant_or_hire'),None
        if slots['used_hours'] is None:return 'used_hours',None
        if slots.get('hire_date') and 'grant' not in slots:
            hired=slots['hire_date'];as_of=slots.get('as_of',today)
            years=as_of.year-hired.year-((as_of.month,as_of.day)<(hired.month,hired.day))
            if years==0 and 'full_months' not in slots:return 'full_months',None
            if years>0 and slots['attendance']=='unknown':return 'attendance',None
            if slots['attendance']=='below_80' and 'full_months' not in slots:return 'full_months',None
        if slots.get('wants_cash') and slots.get('wage') is None:return 'wage',None
    return None,None


def followup(need,day,fallback):
    prefix=f'{day.isoformat()}의 ' if day else ''
    questions={
        'wage':'월 통상임금은 얼마인가요? 예: 313만5천원. 총급여와 다르면 확인된 통상임금을 알려주세요.',
        'wage_confirmation':'입력하신 임금이 월 통상임금으로 확인된 금액인가요?',
        'hourly_wage_confirmation':'입력하신 시급이 통상시급으로 확인된 금액인가요?',
        'worked_on':'언제 근무하셨나요? 예: 2026-11-13 또는 어제. 먼저 입력한 시간은 유지하고 있어요.',
        'day_type':prefix+'근무는 통상근무일인가요, 휴일근무인가요?',
        'actual_minutes':prefix+'실제 총근무시간은 몇 시간인가요? 예: 10시간. 휴게시간은 빼 주세요.',
        'overtime_minutes':prefix+'인정된 연장근무시간은 몇 시간인가요? 예: 2시간. 없으면 없음이라고 답해 주세요.',
        'night_minutes':prefix+'22시~다음날 6시에 해당하는 야간근무시간은 몇 시간인가요? 없으면 없음이라고 답해 주세요.',
        'week_start':'회사에서 정한 1주 기산 요일은 무엇인가요? 예: 월요일. 모르면 기준을 먼저 확인해 주세요.',
        'grant_or_hire':'확인한 연차 부여일수는 몇 일인가요? 모르면 입사일을 알려주세요.',
        'hire_date':'입사일이 언제인가요? 예: 2023-01-01.',
        'used_hours':'이번 부여분에서 사용한 연차는 얼마나 되나요? 예: 5일 또는 4시간. 사용하지 않았다면 없음이라고 답해 주세요.',
        'attendance':'직전 산정기간의 출근율은 80% 이상인가요, 미만인가요?',
        'full_months':'완료한 개근 개월수는 몇 개월인가요? 예: 5개월.',
    }
    choices={'day_type':['평일','휴일'],'wage_confirmation':['통상임금 맞아요'],
             'hourly_wage_confirmation':['통상시급 맞아요'],
             'attendance':['출근율80% 이상','출근율80% 미만'],
             'used_hours':['사용한 연차 없음'],'night_minutes':['야간 없음'],'overtime_minutes':['연장 없음']}
    return questions.get(need,fallback),choices.get(need,[])+['계산 종료']


def leave_cash_mode(text):
    if (re.search(r'(?:연차\s*수당|휴가\s*보상금|환산액?)\s*(?:은|는|을|를)?\s*(?:말고|빼고|제외|없이|계산하지)',text)
        or re.search(r'(?:잔여\s*연차|남은\s*연차|연차|일수|잔여)\s*만',text)):return False
    if re.search(r'연차\s*수당|휴가\s*보상금|환산|금액|원으로',text):return True
    if re.search(r'잔여\s*연차|남은\s*연차|남은\s*일수|연차\s*(?:잔여|일수|(?:를|도)?\s*계산)',text):return False
    return True if '얼마' in text else None


def parse(data,today,source=None):
    slots={'days':{},'used_hours':None,'attendance':'unknown','wage_confirmed':False,'special':False,'wants_cash':False}
    values=data.form_values
    if source:
        merged=calculation_data.merge(source,values)
        values=(calculation_form.WorkForm if data.kind=='work' else calculation_form.LeaveForm)(**merged)
    calculation_form.seed(slots,values)
    special_flags={}
    last_day=max(slots['days']) if slots['days'] else None
    for text in data.messages:
        pending,target_day=next_input(slots,data.kind,today)
        stripped=text.strip()
        if pending in {'wage_confirmation','hourly_wage_confirmation'} and re.fullmatch(r'(?:네|예|맞아요|맞아|응)[.! ]*',stripped):slots['wage_confirmed']=True
        if pending=='grant_or_hire' and re.search(r'모르|몰라|미확인',text):slots['grant_unknown']=True
        if re.search(r'(?<!\d)-\s*\d+(?:\.\d+)?\s*(?:시간|분|일|원|만원)',text):raise ValueError('음수 입력')
        cash_mode=leave_cash_mode(text) if data.kind=='leave' else None
        if cash_mode is not None:slots['wants_cash']=cash_mode
        if re.search(OVERTIME_LABEL,text):slots['ask_overtime']=True
        if '야간' in text:slots['ask_night']=True
        wage_labels=r'월\s*통상임금|통상임금|월급|총급여|기본급|급여'
        if data.kind=='work' and not source:
            wage_labels=r'통상\s*시급|시간(?:당)?\s*통상\s*임금|시급|'+wage_labels
        wage=re.search(r'('+wage_labels+r')\s*(?:은|는|이|가|[:=])?\s*('+MONEY+r')',text)
        if wage:
            if re.match(r'[\d.억만천백십]|[일이삼사오육칠팔구영]+(?:억|만|천|백|십)',text[wage.end():]):raise ValueError('금액 단위 형식')
            slots['wage']=money(wage[2])
            label=re.sub(r'\s','',wage[1])
            slots['wage_is_hourly']=label in {'통상시급','시간통상임금','시간당통상임금','시급'}
            slots['wage_confirmed']='통상임금' in label or label=='통상시급'
        bare_money=re.fullmatch(r'\s*('+MONEY+r')\s*',text)
        if bare_money and (re.search(r'[원만천억]',text) or money(bare_money[1])>=10000):
            slots['wage']=money(bare_money[1])
            slots['wage_confirmed']=slots.get('wage_confirmed',False) if wage is not None or 'wage_was_generic' in slots else True
        if wage and not slots['wage_confirmed']:slots['wage_was_generic']=True
        elif wage:slots.pop('wage_was_generic',None)
        if re.search(r'통상(?:임금|시급)\s*(?:맞|으로\s*확인|입니다|이에요)',text):slots['wage_confirmed']=True
        month=re.search(r'(?:임금|급여|통상임금)\s*기준월\s*(?:은|는|[:=])?\s*(\d{4})[-년.]\s*(\d{1,2})',text)
        if month:slots['wage_month']=f'{int(month[1]):04}-{int(month[2]):02}'
        if re.search(r'주\s*(?:기산|시작)|기산\s*요일',text) or re.fullmatch(r'[월화수목금토일]요일(?:부터)?[.! ]*',text.strip()):
            weekday=re.search(r'([월화수목금토일])요일',text)
            if weekday:slots['week_start']='월화수목금토일'.index(weekday[1])
        for match in re.finditer(r'교대|휴일대체|보상휴가|출장비|관리자',text):
            suffix=re.split(r'[,./]|교대|휴일대체|보상휴가|출장비|관리자',text[match.end():match.end()+20])[0]
            special_flags[match.group()]=not bool(re.search(r'없|아니|해당하지',suffix))
        slots['special']=any(special_flags.values())
        found_dates=dates(text,today)
        for start,end,day in found_dates:
            prefix=text[max(0,start-12):start]
            if re.search(r'기준일\s*(?:은|는|[:=])?\s*$',prefix):slots['as_of']=day
            if data.kind=='leave' and re.search(r'입사(?:일)?\s*(?:은|는|[:=])?\s*$',prefix):slots['hire_date']=day
            if data.kind=='leave' and re.search(r'입사',text[end:end+8]):slots['hire_date']=day
            if data.kind=='leave' and pending in {'grant_or_hire','hire_date'} and not re.search(r'기준일',prefix):slots['hire_date']=day
        if data.kind=='work':
            actual=duration(text,r'실제\s*근무|실근무|총\s*근무|총|전체')
            overtime=duration_minutes(overtime_duration_match(text))
            night=duration(text,r'야간')
            holiday=duration(text,r'휴일')
            day_type='holiday' if re.search(r'휴일\s*(?:근무|근로)?',text) else 'workday' if re.search(r'평일|통상근무일|정상근무일|연장',text) else None
            working_dates=[(a,b,d) for a,b,d in found_dates if not is_basis_date(text,a)]
            if len(working_dates)>1:
                for index,(a,b,d) in enumerate(working_dates):
                    section=text[b:working_dates[index+1][0] if index+1<len(working_dates) else len(text)]
                    one=parse(ChatInput(kind='work',messages=[d.isoformat()+' '+section]),today)
                    slots['days'].update(one['days'])
                last_day=working_dates[-1][2]
                continue
            if working_dates:
                new_date=working_dates[0][2]
                if len(slots['days'])==1 and re.search(r'날짜|근무일',text) and re.search(r'바꿔|수정|변경|아니',text):
                    values_to_move=next(iter(slots['days'].values()))
                    slots['days']={new_date:values_to_move}
                last_day=new_date
            values={}
            if day_type:values['day_type']=day_type
            if actual is not None:values['actual_minutes']=actual
            if holiday is not None:values.update(day_type='holiday',actual_minutes=holiday)
            if overtime is not None:values['overtime_minutes']=overtime
            if night is not None:values['night_minutes']=night
            if not working_dates and pending in {'day_type','actual_minutes','overtime_minutes','night_minutes'} and target_day:
                last_day=target_day
            if pending in {'actual_minutes','overtime_minutes','night_minutes'}:
                bare=duration('총'+stripped,'총') if re.fullmatch(TIME,stripped) else None
                if re.fullmatch(NUMBER,stripped):
                    amount=dec(stripped)*60
                    if amount!=amount.to_integral_value():raise ValueError('분 단위 시간')
                    bare=int(amount)
                if re.fullmatch(r'(?:없(?:음|어|어요)?|0)[.! ]*',stripped):bare=0
                if bare is not None:values[pending]=bare
            if re.search(r'연장\s*(?:없|안)',text):values['overtime_minutes']=0
            if re.search(r'야간\s*(?:없|안)',text):values['night_minutes']=0
            if not last_day and values:slots.setdefault('pending_day',{}).update(values)
            if last_day and (working_dates or values):
                day=slots['days'].setdefault(last_day,{})
                day.update(slots.pop('pending_day',{}))
                day.update(values)
        else:
            grant=re.search(r'(?:부여(?:받은)?\s*(?:연차)?|받은\s*연차|연차|부여일수)\s*(?:는|가|은|이|[:=])?\s*('+NUMBER+r')\s*일',text)
            if grant:slots['grant']=dec(grant[1])
            used=re.search(r'(?:사용(?:한|한\s*연차|시간|일수)?|썼(?:던|어요)?)\s*(?:은|는|[:=])?\s*('+NUMBER+r')\s*(일|시간)',text)
            if not used:used=re.search(r'('+NUMBER+r')\s*(일|시간)\s*(?:을|를)?\s*(?:사용|썼)',text)
            if used:slots['used_hours']=dec(used[1])*(8 if used[2]=='일' else 1)
            bare_leave=re.fullmatch(r'\s*('+NUMBER+r')\s*(일|시간)\s*',text)
            if bare_leave:
                if pending in {'grant_or_hire','hire_date'} and bare_leave[2]=='일':slots['grant']=dec(bare_leave[1])
                elif pending=='used_hours':slots['used_hours']=dec(bare_leave[1])*(8 if bare_leave[2]=='일' else 1)
            if re.search(r'(?:사용|쓴)[^.!?]{0,10}(?:없|안\s*했)|미사용',text):slots['used_hours']=Decimal(0)
            if pending=='used_hours' and re.fullmatch(r'없(?:음|어|어요)?[.! ]*',stripped):slots['used_hours']=Decimal(0)
            if re.search(r'출근율\s*(?:은|는)?\s*(?:80|팔십)\s*(?:%|퍼센트)\s*이상',text):slots['attendance']='at_least_80'
            if re.search(r'출근율\s*(?:은|는)?\s*(?:80|팔십)\s*(?:%|퍼센트)\s*미만',text):slots['attendance']='below_80'
            if pending=='attendance' and re.fullmatch(r'80\s*(?:%|퍼센트)\s*이상[.! ]*',stripped):slots['attendance']='at_least_80'
            if pending=='attendance' and re.fullmatch(r'80\s*(?:%|퍼센트)\s*미만[.! ]*',stripped):slots['attendance']='below_80'
            months=re.search(r'개근\s*('+NUMBER+r')\s*개월',text)
            bare_months=re.fullmatch(r'('+NUMBER+r')\s*개월[.! ]*',stripped)
            if months or (pending=='full_months' and bare_months):
                count=dec((months or bare_months)[1])
                if count!=count.to_integral_value():raise ValueError('완료한 개근 개월수는 정수로 입력해 주세요.')
                slots['full_months']=int(count)
    if source:
        merged=calculation_data.merge(source,calculation_form.snapshot(slots,data.kind,today))
        normalized={'days':{},'used_hours':None,'attendance':'unknown','wage_confirmed':False,'special':slots['special'],'wants_cash':False}
        calculation_form.seed(normalized,(calculation_form.WorkForm if data.kind=='work' else calculation_form.LeaveForm)(**merged))
        return normalized
    return slots


@hr_trace.timed("calculation")
def reply(data,today=None,source=None):
    today=today or datetime.now(timezone(timedelta(hours=9))).date()
    last=data.messages[-1].strip()
    base=dict(kind=data.kind,company='KEPCO',ktcs_applicable=False,human_approved=False,llm_calls=0,input_storage='NONE',
        notice='한전 공개 참고 규정에 따른 세전 참고 계산입니다. KTcs 지급 기준·실제 지급액은 별도 확인이 필요합니다.')
    if CANCEL.fullmatch(last):return dict(**base,status='cancelled',text='계산을 마쳤어요. 다른 질문을 입력해 주세요.',choices=[],summary=[],missing=[])
    try:verified=work.work_policy() if data.kind=='work' else calculation_rules.load()
    except (calculation_rules.RulesUnavailable,work.ReviewNeeded) as exc:
        return dict(**base,status='review_required',text=str(exc),choices=['계산 종료'],summary=[],missing=[])
    statute = verified.get('source_mode') == work.STATUTE_MODE
    if statute:
        basis = work.rules(verified)
        base.update(company=basis['company'],notice=basis['notice'],rule_basis=basis)
    else:
        base['rule_basis']=calculation_rules.catalog(data.kind,verified)
    base['rules_revision']=verified['revision']
    try:slots=parse(data,today,source)
    except (ValueError,ValidationError):
        # The client keeps earlier accepted inputs and discards this rejected turn.
        # A typo must not remain in the replayed history and block every retry.
        need=None;day=None
        try:
            previous=parse(ChatInput(kind=data.kind,messages=data.messages[:-1] or ['계산 입력표'],form_values=data.form_values),today,source)
            need,day=next_input(previous,data.kind,today)
            base['form_values']=calculation_form.snapshot(previous,data.kind,today)
            if source:base['data_source']=calculation_data.describe(source,base['form_values'],data.data_revision)
        except (ValueError,ValidationError):pass
        question,choices=followup(need,day,'날짜·시간·금액을 다시 입력해 주세요.')
        return dict(**base,status='collecting',input_accepted=False,next_field=need,question=question,
            text='방금 입력은 반영하지 않았어요. 날짜·시간·금액 형식과 음수 여부를 확인해 다시 입력해 주세요.',
            missing=['날짜·시간·금액 형식'],choices=choices,summary=[])
    as_of=slots.get('as_of',today)
    if data.kind=='leave':
        mode='balance' if slots.get('grant') is not None else 'tenure'
        base['rule_basis']=calculation_rules.catalog('leave',verified,mode,slots['wants_cash'])
        base['rule_basis']['application_note']=('부여일수는 DB 원장의 값을 사용하고 잔여시간·수당 환산에 청크 기준을 적용합니다.' if source else '부여일수는 입력한 값을 사용하고 잔여시간·수당 환산에 청크 기준을 적용합니다.') if mode=='balance' else '입사일·출근율 조건에 따라 청크의 기본일수·근속 가산·상한을 적용해 발생일수를 계산합니다.'
    if source:base['data_source']=calculation_data.describe(source,calculation_form.snapshot(slots,data.kind,today),data.data_revision)
    missing=[];summary=[f'계산 기준일: {as_of.isoformat()}']
    wage=slots.get('wage') if data.kind=='work' or slots['wants_cash'] else None
    hourly=bool(slots.get('wage_is_hourly'))
    wage_unit='통상시급' if hourly else '월 통상임금'
    if wage is not None:
        if not 0<wage<=100_000_000:missing.append(f'{wage_unit}: 0원 초과~1억원 범위')
        summary.append(f"{wage_unit}: {wage:,}원" if slots['wage_confirmed'] else
                       f"입력 임금: {wage:,}원 ({wage_unit} 확인 필요)")
        if not slots['wage_confirmed']:missing.append(f'입력 금액이 {wage_unit}인지 확인')
    if slots['special']:
        return dict(**base,status='review_required',text='교대·휴일대체·보상휴가 등 별도 기준이 필요한 조건이 있어 현재 산식으로 금액을 확정하지 않았어요.',summary=summary,missing=[],choices=['계산 종료'])
    base['form_values']=calculation_form.snapshot(slots,data.kind,today)
    if data.kind=='work':
        if source and wage and slots['wage_confirmed'] and len(slots['days'])==1:
            day,values=next(iter(slots['days'].items()))
            overtime=values.get('overtime_minutes',0)
            actual=values.get('actual_minutes')
            standard=verified['parameters']['standard_day_hours']*60
            if (day<=min(as_of,today) and values.get('day_type') in {None,'workday'} and overtime
                and (actual is None or max(0,actual-standard)<=overtime<=actual)):
                try:
                    base['overtime_preview']=dict(minutes=overtime,reference_krw=work.overtime_reference_krw(wage,overtime,verified))
                except work.ReviewNeeded:
                    pass
        if wage is None:missing.append('월 통상임금 또는 통상시급 (예: 통상시급 20,000원)')
        if not slots['days']:
            if slots.get('pending_day'):
                missing.append('근무일 (예: 2026-11-13 또는 어제). 입력한 근무시간은 유지하고 있어요.')
            else:missing.append('근무일과 실제 총근무·연장·야간·휴일 시간 (예: 2026-11-13 평일 총10시간 연장2시간 야간1시간)')
        days=[]
        for day,values in sorted(slots['days'].items()):
            if not values.get('day_type'):missing.append(f'{day}: 통상근무일인지 휴일근무인지')
            if 'actual_minutes' not in values:missing.append(f'{day}: 실제 총근무시간 (예: 총10시간)')
            if (values.get('day_type')=='workday' and 'overtime_minutes' not in values and
                (values.get('actual_minutes',0)>480 or slots.get('ask_overtime'))):missing.append(f'{day}: 인정 연장근무시간')
            if slots.get('ask_night') and 'night_minutes' not in values:missing.append(f'{day}: 야간근무시간')
            # Keep missing slots intact so the next question cannot skip them.
            summary.append(f"{day}: {'휴일' if values.get('day_type')=='holiday' else '통상근무일' if values.get('day_type')=='workday' else '근무일 구분 미입력'}, 총 {values.get('actual_minutes','미입력')}분 / 연장 {values.get('overtime_minutes',0)}분 / 야간 {values.get('night_minutes',0)}분")
            requires_overtime=(values.get('day_type')=='workday' and
                (values.get('actual_minutes',0)>480 or slots.get('ask_overtime')))
            ready=('actual_minutes' in values and values.get('day_type') and
                (not requires_overtime or 'overtime_minutes' in values) and
                (not slots.get('ask_night') or 'night_minutes' in values))
            if ready:
                try:days.append(work.WorkDay(worked_on=day,**values))
                except ValueError as exc:missing.append(str(exc.errors()[0]['msg']) if isinstance(exc,ValidationError) else str(exc))
        if 'week_start' not in slots:missing.append('회사에서 정한 주 기산 요일 (예: 주 시작은 월요일)')
        else:summary.append('주 기산: '+'월화수목금토일'[slots['week_start']]+'요일')
        month=slots.get('wage_month',as_of.strftime('%Y-%m'))
        summary.append('임금 기준월: '+month+' (다르면 임금 기준월을 입력해 주세요)')
        basis = '입력한 통상시급' if hourly else '월급제'
        summary.append(f'확인할 계산 가정: 1일8시간·주40시간 {basis} / 현금수당 별도 지급 / 입력시간은 인정시간 / 야간은 22~06시 / 별도 운영조건 없음')
        def compute():
            return work.calculate(work.WorkInput(as_of=as_of,period_start=min(d.worked_on for d in days),period_end=max(d.worked_on for d in days),
                monthly_ordinary_wage=None if hourly else wage,hourly_ordinary_wage=wage if hourly else None,
                wage_reference_month=month,week_start_weekday=slots['week_start'],days=days,
                standard_cash_scope_confirmed=True,ordinary_wage_confirmed=slots['wage_confirmed'],classification_confirmed=True))
    else:
        if slots.get('grant') is None and not slots.get('hire_date'):missing.append('확인한 부여일수 또는 입사일 (예: 연차15일 받았어요 / 입사일 2023-01-01)')
        if slots['used_hours'] is None:missing.append('이번 부여분의 사용 합계 (예: 5일 사용 / 사용한 연차 없음)')
        if 'grant' in slots:summary.append(f"입력한 한 부여분: {slots['grant']}일")
        if slots.get('hire_date'):
            summary.append('입사일: '+str(slots['hire_date']))
            hired=slots['hire_date']
            first_year=(as_of.year-hired.year-((as_of.month,as_of.day)<(hired.month,hired.day)))==0
            if 'grant' not in slots and slots['attendance']=='unknown' and not (first_year and 'full_months' in slots):missing.append('직전 출근율 조건 또는 개근 개월수 (예: 출근율80% 이상 / 개근5개월)')
            if slots['attendance']=='below_80' and 'full_months' not in slots:missing.append('직전 1년의 개근 개월수')
        if slots['used_hours'] is not None:summary.append(f"같은 부여분 사용 합계: {slots['used_hours']}시간 (사용일·부여기간은 조회하지 않음)")
        if slots['wants_cash'] and wage is None:missing.append('수당 환산에 사용할 월 통상임금')
        summary.append('확인할 계산 가정: 1일8시간·주40시간 통상근로 / 입력한 한 부여분 / 입사일 산정은 기준일 재직·특별 산정기간 없음')
        def compute():
            grant=slots.get('grant')
            tenure=None
            if grant is None:
                tenure=leave.calculate(leave.LeaveInput(as_of=as_of,hire_date=slots['hire_date'],standard_work=True,
                    active_on_reference_date=True,attendance=slots['attendance'],full_attendance_months=slots.get('full_months')))
                grant=Decimal(tenure['granted_days'])
            result=leave.calculate_balance(leave.BalanceInput(granted_days=grant,used_hours=slots['used_hours'],
                monthly_ordinary_wage=wage,ordinary_wage_confirmed=slots['wage_confirmed'],standard_work=True))
            if tenure:result.update({k:tenure[k] for k in ['period_start','period_end','grant_formula','completed_years']})
            return result
    if missing:
        need,day=next_input(slots,data.kind,today)
        question,choices=followup(need,day,missing[0])
        return dict(**base,status='collecting',text='빠진 값부터 하나씩 확인할게요.',question=question,next_field=need,
            missing=missing,summary=summary,choices=choices)
    rules_changed=data.rules_revision is not None and data.rules_revision!=verified['revision']
    if not CONFIRM.fullmatch(last) or (source and data.data_revision!=source['snapshot_id']) or rules_changed:
        text='규정 계산 기준의 버전이 변경됐어요. 새 기준과 입력값을 확인한 뒤 다시 계산해 주세요.' if rules_changed else 'DB 값이 변경되어 최신값을 다시 가져왔어요. 아래 값을 확인한 뒤 다시 계산해 주세요.' if source and base['data_source']['changed'] else '아래 입력과 계산 가정이 맞으면 확인하고 계산해 주세요. 값을 바꾸려면 채팅에 다시 적어 주세요.'
        return dict(**base,status='confirmation',text=text,missing=[],summary=summary,choices=['확인하고 계산','계산 종료'])
    base.pop('overtime_preview',None)
    try:result=compute()
    except (ValueError,ValidationError) as exc:
        message=exc.errors()[0]['msg'] if isinstance(exc,ValidationError) else str(exc)
        return dict(**base,status='review_required',text=message,missing=[],summary=summary,choices=['계산 종료'])
    if source:
        result['warnings']=[warning for warning in result['warnings'] if not warning.startswith(('근무일 구분과 입력시간은 사용자','입력한 한 부여분의 부여·사용 합계로'))]
        result['warnings'].insert(0,'실제 DB에서 조회한 실무형 시연 기록과 누락 항목의 직접 입력값으로 계산했습니다. 실제 직원 정보나 실제 지급 확정액이 아닙니다.')
        if data.kind=='leave' and source.get('ledger_period'):
            result['usage_detail_scope']='SYNTHETIC_DATABASE_LEDGER_AS_OF_DATE'
            result.update(period_start=source['ledger_period']['start'],period_end=source['ledger_period']['end'])
    return dict(**base,status='calculated',text='입력한 조건으로 계산한 결과입니다.',missing=[],summary=summary,result=result,
        choices=['계산 종료'])


@router.post('/api/benefits/hr/calculation-chat')
def chat_calculation(data:ChatInput,request:Request):
    if request.headers.get('sec-fetch-site')=='cross-site':raise HTTPException(403,'허용되지 않은 계산 요청입니다.')
    source=None
    if data.data_query and not CANCEL.fullmatch(data.messages[-1].strip()):
        from .benefits_api import current,COOKIE
        from . import hr_runtime
        session=current(request)
        if session['mode']!='demo':raise HTTPException(403,'실무형 시연 DB는 예시 직원 접속에서만 조회할 수 있어요.')
        hr_runtime.limit('calculation_db',request.cookies.get(COOKIE,''),60,60)
        from . import hr_identity
        try:source=hr_identity.snapshot(session,data.data_query)
        except calculation_rules.RulesUnavailable as error:raise HTTPException(503,str(error)) from None
        except calculation_data.DataUnavailable as error:raise HTTPException(503,str(error)) from None
        except (ValueError,KeyError,TypeError):raise HTTPException(503,'급여·근태 DB의 값과 자료형을 확인해야 해요. 임의로 계산하지 않았어요.') from None
    return JSONResponse(reply(data,source=source),headers=HEADERS)


@router.get('/api/benefits/hr/calculation-data/catalog')
def calculation_data_catalog(request:Request):
    from .benefits_api import current
    session=current(request)
    if session['mode']!='demo':raise HTTPException(403,'예시 직원 접속에서만 시연 데이터를 조회할 수 있어요.')
    from . import hr_identity
    identity=hr_identity.principal(session)
    return JSONResponse({**calculation_data.catalog(),'provider':'LOCAL_PERSONAL_SYNTHETIC','access_scope':'SELF','scenario':identity['scenario'],
        'scenarios':[],'employee_label':identity['name']},headers=HEADERS)
