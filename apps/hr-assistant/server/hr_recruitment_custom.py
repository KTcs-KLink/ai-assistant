"""Structured, source-bound input for the customized recruiting chat."""
import re
import unicodedata
from dataclasses import replace
from datetime import date

from fastapi import HTTPException

from . import hr_form_fill, hr_preflight, hr_work_catalog as catalog


MAX_JOBS = 50
ONE_JOB_MESSAGE = '공고 한 건에는 직무 하나만 작성할 수 있어요. ‘채용공고 작성해줘’를 보내 새 공고를 시작해 주세요.'
EDITOR_FIELDS = (
    catalog.Field('title', '공고 제목'),
    catalog.Field('company', '기업명'),
    catalog.Field('contact', '채용 문의처', required=False),
    catalog.Field('unmapped', '배치 확인이 필요한 문구', 'multiline', False),
)
JOB_REQUIRED = {'role', 'headcount', 'duties', 'requirements', 'employment', 'pay', 'hours', 'location'}
JOB_KEYS = ('role', 'department', 'headcount', 'duties', 'requirements', 'career', 'education', 'preferred',
            'employment', 'pay', 'workdays', 'hours', 'location', 'transport')
COMMON_REQUIRED = ('title', 'company', 'end', 'apply', 'steps')
EXTENDED_KEY = re.compile(r'job_([1-9]\d?)_([a-z_]+)\Z')
ROLE_BLOCK = re.compile(r'^\s*(?:[-*]\s*)?(?:직무|모집\s*직무|모집\s*분야)\s*(\d{1,3})\s*[:=]\s*(.*)$')
REVIEW = re.compile(r'^(?:이\s*공고\s*)?담당자(?:에게|한테)?\s*(?:승인|확인|검토|컨펌)\s*요청(?:해\s*(?:줘|주세요)|\s*부탁합니다)?[.!\s]*$')
EDIT_PREFIX = re.compile(r'^\s*(?:공고\s*(?:내용\s*)?(?:추가|수정)|채용\s*공고\s*수정)\s*[:：]\s*')
ROLE_CORRECTION = re.compile(r'^(?:(?:공고\s*(?:내용\s*)?|채용\s*공고\s*)수정\s*:|'
                             r'(?:모집\s*)?직무(?:명)?(?:을|를)\s+.+(?:바꿔|수정해)(?:\s*(?:줘|주세요))?[.!]*$)')
ANOTHER_ROLE = re.compile(r'^(?:(?:두|세|네)\s*번째|\d+\s*번째|다른|추가)\s*(?:채용\s*)?직무')
DATE = r'(?:20\d{2}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일|20\d{2}[-./]\d{1,2}[-./]\d{1,2})'
PAY = r'(?:연봉|월급|시급|일급|급여|보수)\s*(?:은|는|이|가)?\s*(?:[\d,]+(?:\.\d+)?\s*(?:억\s*(?:[\d,]+\s*)?)?(?:만\s*|천\s*)?원(?:\s*(?:이상|이하))?|회사\s*내규(?:에\s*따름)?|협의)'
HOURS = (r'(?:주\s*[1-7]\s*일(?:\s*근무)?(?:\s*[,，]?\s*)?)?(?:오전\s*|오후\s*)?'
         r'\d{1,2}(?::[0-5]\d|\s*시(?:\s*[0-5]?\d\s*분)?)\s*(?:부터|[~～–-])\s*(?:오전\s*|오후\s*)?'
         r'\d{1,2}(?::[0-5]\d|\s*시(?:\s*[0-5]?\d\s*분)?)(?:\s*까지)?')
EMPLOYMENT = r'정규직|계약직|기간제|인턴(?:십)?|파견직|시간제|아르바이트'
STEP = r'(?:서류(?:\s*(?:전형|심사|검토))?|인적성(?:검사)?|필기(?:시험)?|코딩\s*테스트|(?:\d차\s*)?면접|실기(?:시험)?|과제(?:\s*전형)?|건강검진|(?:최종\s*)?합격(?:\s*발표)?)'
STEPS = re.compile(rf'{STEP}(?:\s*(?:[,،，→]|->|후|및)\s*{STEP})+(?:\s*순서(?:로)?)?')
APPLICATION = re.compile(r'((?:자사\s*|채용\s*)?홈페이지|잡코리아|사람인|온라인|방문|이메일)(?:에서|를?\s*통해|로)?\s*(?:접수|지원)')
WORK_LOCATION = re.compile(r'(.{1,40}?)에서\s*근무(?:합니다|해요|할\s*예정이에요)?')
NEW_ROLE = re.compile(r'^(?:(?P<location>[가-힣\w][가-힣\w .·-]{0,30}?)에서\s+)?'
                      r'(?P<role>[A-Za-z가-힣0-9][A-Za-z가-힣0-9 /·+.#()_-]{1,70}?)\s*'
                      r'(?P<headcount>\d{1,9})\s*명(?:을|를)?\s*(?:채용|모집|뽑)', re.I)
MULTIPLE_ROLE_COUNTS = re.compile(r'\d+\s*명(?:을|를)?\s*(?:[,;/]|과|이랑|하고|및|그리고)\s*'
                                  r'[A-Za-z가-힣][A-Za-z가-힣0-9 /·+.#()_-]{0,70}?\s*\d+\s*명(?:을|를)?'
                                  r'(?=\s*(?:채용|모집|뽑|$|[,;]))', re.I)
COMPANY = re.compile(r'^(?:기업명|회사명|고용주)(?:은|는|이|가|\s+|\s*[:=])\s*(.+?)(?:이고|이며|입니다|이에요|예요|이야)?$')
FIELD_FACTS = (
    ('pay', re.compile(PAY)),
    ('hours', re.compile(HOURS)),
    ('employment', re.compile(rf'(?<![가-힣])(?:{EMPLOYMENT})(?![은는이가용]?\s*(?:전환|아니))')),
    ('headcount', re.compile(r'(?<![\d-])(\d{1,9})\s*명(?!\s*(?:이상|이하|미만))')),
)
RESPONSIBILITY = re.compile(r'(.+?)(?:\s*(?:업무(?:를\s*맡아|를\s*담당|입니다|야|예요)?|담당(?:해요|합니다)?))$')
QUALIFICATION = re.compile(r'(.+?)\s*(필수|우대)(?:입니다|예요|야|로)?$')
REQUEST_FILLER = re.compile(r'(?:(?:채용|모집|구인)\s*공고(?:를|을)?\s*)?(?:맞춤\s*)?'
                            r'(?:작성해|만들어|써|생성해|해)\s*(?:줘|주세요|주라)[.!]*$')
TRAILING = re.compile(r'(?:입니다|이에요|예요|이야|이고|이며|할\s*거야|할\s*예정이에요|합니다|해요|(?:으?로)?\s*(?:바꿔|수정해|해)\s*(?:줘|주세요))$')
REVIEW_WORDS = re.compile(r'남성\s*만|여성\s*만|남자\s*만|여자\s*만|미혼|외모\s*우수|나이\s*제한|\d+세\s*(?:이하|미만)')


def job_key(number, key):
    return key if number == 1 else f'job_{number}_{key}'


def job_count(values):
    return max((int(match[1]) for key in values if (match := EXTENDED_KEY.fullmatch(key))), default=1)


def extra_fields(fields, values):
    by_key = {field.key: field for field in fields}
    return (*EDITOR_FIELDS, *(replace(by_key[match[2]], key=key)
        for key in values if (match := EXTENDED_KEY.fullmatch(key))
        and 2 <= int(match[1]) <= MAX_JOBS and match[2] in JOB_KEYS))


def editor_fields(fields, values):
    by_key = {field.key: field for field in (*fields, *EDITOR_FIELDS)}
    common_keys = ('title', 'company', 'introduction', 'start', 'end', 'apply', 'steps', 'documents', 'benefits',
                   'screening_result', 'screening_notice', 'interview', 'interview_notice', 'onboarding', 'contact', 'notes', 'unmapped')
    return [*(replace(by_key[key], required=key in COMMON_REQUIRED, label='접수 마감일' if key=='end' else by_key[key].label)
              for key in common_keys), *(
        replace(by_key[key], key=job_key(number,key), required=key in JOB_REQUIRED)
        for number in range(1,job_count(values)+1) for key in JOB_KEYS)]


def missing_information(fields, values, as_of):
    labels = {field.key:field.label for field in (*fields,*EDITOR_FIELDS)}
    labels['end'] = '접수 마감일'
    missing = [labels[key] for key in COMMON_REQUIRED if not values.get(key)]
    count = job_count(values)
    missing.extend((f'직무 {number} · ' if count > 1 else '') + labels[key]
                   for number in range(1,count+1) for key in JOB_KEYS
                   if key in JOB_REQUIRED and not values.get(job_key(number,key)))
    issues = []
    if values.get('end','9999') < as_of.isoformat():
        issues.append('이미 접수가 끝난 일정이에요. 접수 마감일을 확인해 주세요.')
    for number in range(1,count+1):
        pay = values.get(job_key(number,'pay'),'')
        if re.fullmatch(r'(?:연봉|월급|시급|일급|급여)?\s*(?:0(?:\.0+)?)\s*(?:만\s*)?원',pay) or re.match(r'(?:연봉|월급|시급|일급|급여)?\s*-\s*\d',pay):
            issues.append(f'직무 {number}의 급여 금액을 확인해 주세요.')
    return missing, issues


def warnings(values):
    if any(REVIEW_WORDS.search(value) for key,value in values.items()
           if key != 'unmapped' and not key.endswith(('notes','contact'))):
        return ['지원 조건이나 문구에 차별 소지가 있는지 담당자가 확인해 주세요.']
    return []


def parse(prompt, previous, aliases, fields, as_of, role_from_reply, preserve_pay_unit):
    normalized = unicodedata.normalize('NFKC',prompt).strip()
    role_correction = bool(ROLE_CORRECTION.match(normalized))
    text = EDIT_PREFIX.sub('',normalized)
    hr_form_fill.checked_text(text)
    if hr_preflight.PRIVATE.search(hr_preflight.normalize(text)):
        raise HTTPException(422,'개인 연락처나 인증정보를 제외하고 채용공고 내용을 다시 입력해 주세요.')
    labels = {**aliases, '공고제목':'title', '제목':'title', '공고명':'title', '기업명':'company', '회사명':'company',
              '기업소개':'introduction', '회사소개':'introduction', '모집직무':'role', '모집분야':'role',
              '담당업무':'duties', '지원자격':'requirements', '채용문의처':'contact', '문의처':'contact',
              '전형절차':'steps', '전형방법':'steps', '접수방법':'apply', '접수마감':'end',
              '연봉':'pay', '월급':'pay', '시급':'pay', '일급':'pay', '보수':'pay', '인원':'headcount',
              '배치확인이필요한문구':'unmapped', '미분류문구':'unmapped'}
    label_pattern = re.compile(r'(?:^|[,;]\s*)\s*(?:[-*]\s*)?(' + '|'.join(
        hr_form_fill.spaced(label) for label in sorted(labels,key=len,reverse=True)) + r')\s*[:=]\s*')
    stated_field = re.compile(r'^(' + '|'.join(
        hr_form_fill.spaced(label) for label in sorted(labels,key=len,reverse=True)) + r')(?:은|는|이|가|을|를)\s+(.+)$')
    by_key = {field.key:field for field in (*fields,*EDITOR_FIELDS)}
    values = {}
    unmatched = []
    existing_jobs = job_count(previous)
    number = existing_jobs
    issues = []

    def set_field(key, value, label=''):
        value = value.strip(' \t,.!')
        if key in {'_period','start','end'}:
            if not value and key != '_period':
                values[key] = ''
                return
            matches = re.findall(DATE,value)
            try:
                days = [date(*map(int,re.findall(r'\d+', item))).isoformat() for item in matches]
                if key == '_period' and len(days) == 2 and days[0] <= days[1]:
                    values.update(start=days[0],end=days[1])
                elif len(days) == 1:
                    if key != '_period' or re.search(r'까지|마감',value):
                        values['end' if key == '_period' else key] = days[0]
                    else:
                        raise ValueError()
                else:
                    raise ValueError()
            except ValueError:
                issues.append('접수 일정을 연도와 함께 확인해 주세요. 예: 마감일: 2030-12-15')
                unmatched.append(f'{label or "접수 일정"}: {value}')
            return
        if key == 'headcount':
            value = re.sub(r'\s*명$', '', value)
            if value and (not re.fullmatch(r'\d{1,9}',value) or int(value)<=0):
                issues.append(f'직무 {number}의 모집 인원을 양의 정수로 입력해 주세요.')
                return
        if key == 'pay':
            if label in {'연봉','월급','시급','일급'} and value and not re.match(r'연봉|월급|시급|일급',value):
                value = label + ' ' + value
            value = preserve_pay_unit(value,text)
        field = by_key[key]
        try:
            clean = hr_form_fill.normalize_field(vars(field),value,as_of) if value else ''
        except HTTPException:
            clean = ''
        if value and not clean:
            issues.append(f'{field.label} 입력 형식을 확인해 주세요.')
            unmatched.append(f'{field.label}: {value}')
            return
        target = job_key(number,key) if key in JOB_KEYS else key
        if key=='role' and clean:
            stated = values.get(target)
            stored = previous.get(target)
            if (stated and stated.casefold()!=clean.casefold()) or (
                stored and stored.casefold()!=clean.casefold() and not role_correction
            ):
                raise HTTPException(422,ONE_JOB_MESSAGE)
        values[target] = clean

    def narrative(line):
        line = REQUEST_FILLER.sub('',line).strip()
        if not line:
            return
        if ANOTHER_ROLE.match(line) or MULTIPLE_ROLE_COUNTS.search(line):
            raise HTTPException(422,ONE_JOB_MESSAGE)
        if match := STEPS.search(line):
            set_field('steps',' → '.join(re.findall(STEP,match[0])))
            line = line[:match.start()] + ' ' + line[match.end():]
        for clause in re.split(r'[,;](?!\d)',line):
            clause = clause.strip()
            if match := NEW_ROLE.match(clause):
                for key,value in match.groupdict().items():
                    if value:
                        set_field(key,value)
                clause = clause[match.end():].strip()
            if match := COMPANY.fullmatch(clause):
                set_field('company',match[1])
                continue
            if match := stated_field.fullmatch(clause):
                label = hr_form_fill.compact(match[1])
                key = labels[label]
                value = TRAILING.sub('',match[2]).strip()
                if key != '_period' or re.findall(DATE,value):
                    set_field(key,value,label)
                    continue
            if match := WORK_LOCATION.fullmatch(clause):
                set_field('location',match[1])
                continue
            if match := QUALIFICATION.fullmatch(clause):
                set_field('preferred' if match[2]=='우대' else 'requirements',clause)
                continue
            if match := RESPONSIBILITY.fullmatch(clause):
                set_field('duties',match[1])
                continue
            if match := APPLICATION.search(clause):
                set_field('apply',match[1]+' 접수')
                clause = clause[:match.start()] + ' ' + clause[match.end():]
            if match := re.search(rf'{DATE}\s*(?:부터|[~～∼–-])\s*{DATE}(?:\s*까지)?',clause):
                set_field('_period',match[0])
                clause = clause[:match.start()] + ' ' + clause[match.end():]
            if match := re.search(rf'(?:접수\s*)?(?:마감일?\s*(?:은|이|는)?\s*)?({DATE})(\s*까지|\s*마감)?',clause):
                if match[2] or re.search(r'마감',match[0]):
                    set_field('end',match[1])
                    clause = clause[:match.start()] + ' ' + clause[match.end():]
            for key,pattern in FIELD_FACTS:
                if match := pattern.search(clause):
                    set_field(key,match[0])
                    tail = re.sub(r'^\s*(?:이고|이며|이야|입니다|이에요|예요|으로|로)(?=\s|$)', '', clause[match.end():])
                    clause = clause[:match.start()] + ' ' + tail
            remainder = clause.strip(' ,.?!')
            if remainder and not re.fullmatch(r'(?:할\s*거야|할\s*예정(?:이에요)?|합니다|해요|로|하고|이고|이며|까지|순서로)',remainder):
                unmatched.append(remainder)

    first_line, _, remainder = text.partition('\n')
    heading = first_line.strip().rstrip('.!').strip()
    details = text
    if (heading and not previous.get(job_key(number,'role')) and not label_pattern.search(heading)
            and not ROLE_BLOCK.fullmatch(heading) and not stated_field.fullmatch(heading)
            and not ANOTHER_ROLE.match(heading) and not MULTIPLE_ROLE_COUNTS.search(heading)
            and not (WORK_LOCATION.fullmatch(heading) or APPLICATION.fullmatch(heading)
                     or RESPONSIBILITY.fullmatch(heading) or QUALIFICATION.fullmatch(heading)
                     or any(pattern.search(heading) for _,pattern in FIELD_FACTS))):
        if role := role_from_reply(heading):
            set_field('role',role)
            details = remainder
    meaningful_lines = [line.strip() for line in re.split(r'\n|[。]|(?<!\d)\.(?=\s|$)',details) if line.strip()]
    last_multiline = None
    for line in meaningful_lines:
        if block := ROLE_BLOCK.fullmatch(line):
            number = int(block[1])
            last_multiline = None
            if not 1 <= number <= existing_jobs:
                raise HTTPException(422,ONE_JOB_MESSAGE)
            if block[2]:
                set_field('role',block[2])
            continue
        matches = list(label_pattern.finditer(line))
        if matches:
            if prefix := line[:matches[0].start()].strip():
                narrative(prefix)
            for i,match in enumerate(matches):
                label = hr_form_fill.compact(match[1])
                key = labels[label]
                end = matches[i+1].start() if i+1 < len(matches) else len(line)
                set_field(key,line[match.end():end],label)
                last_multiline = job_key(number,key) if key in JOB_KEYS else key
                if key == '_period' or by_key[key].kind != 'multiline':
                    last_multiline = None
        elif last_multiline and re.match(r'^[-*]\s+',line):
            values[last_multiline] = '\n'.join(filter(None,[values.get(last_multiline),line]))
        else:
            last_multiline = None
            narrative(line)

    combined = {**previous,**values}
    if combined.get('role') and 'title' not in values:
        def suggested_title(fields):
            names = [fields[job_key(n,'role')] for n in range(1,job_count(fields)+1) if fields.get(job_key(n,'role'))]
            title = ' · '.join(names)
            return title+' 채용' if len(title) <= 244 else names[0][:244]+' 등 채용'

        if not previous.get('title') or previous['title']==suggested_title(previous):
            values['title'] = suggested_title(combined)
    if unmatched:
        previous_notes = combined.get('unmapped','').splitlines()
        notes = '\n'.join(dict.fromkeys([*previous_notes,*unmatched]))
        if len(notes) > 1600:
            raise HTTPException(422,'배치하지 못한 문구가 많아요. 직무명이나 항목명을 붙여 나눠서 입력해 주세요.')
        values['unmapped'] = notes
    return values, list(dict.fromkeys(issues))
