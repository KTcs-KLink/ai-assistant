"""Prepare an editable form from supplied text and local document extraction."""
from dataclasses import asdict, replace
from pathlib import PureWindowsPath
import json
import re
import unicodedata

from fastapi import HTTPException

from operations import business_catalog, hr_document_review
from operations.business_tables import canonical_items
from . import hr_appointments, hr_employee_work as work, hr_preflight, hr_work_catalog as catalog, hr_common
from . import hr_work_media as media, hr_work_store as store, hr_trace
from .calculation_chat import money


MAX_TEXT = media.REPORT_LIMIT
WRITE = re.compile(
    r'(?:작성|기안|써|만들어|채워|정리)\s*(?:해\s*)?(?:줘|주세요|줄래(?:요)?|부탁해(?:요)?)(?=[\s.,!?:;]|$)'
)
FORM_ALIASES = {
    'employee:job_post': ('채용공고',),
    'employee:candidate_files': ('지원 서류 체크리스트','지원서류 제출 확인표'),
    'employee:candidate_review': ('채용자격 검토표','채용 자격 심사표'),
    'employee:training_request': ('교육 참가 신청서','교육훈련 신청서'),
    'employee:evaluation': ('자기평가서','자기기술서'),
    'employee:trip_expense': ('직원 출장비 정산서','개인 출장비 정산서'),
    'employee:insurance': ('사회보험 준비서','사회보험 취득 신고서','사회보험 상실 신고서','4대보험 취득 신고서','4대보험 상실 신고서'),
    'approval:cooperation': ('업무 협조전','협조전'),
    'approval:certificate_request': ('제증명 발급 신청서',),
    'employee:onboarding': ('입사 체크리스트',),
    'employee:entry_form': ('입사 정보등록서','입사 신청서','입사 서약서'),
    'employee:resignation': ('사직원', '사직서', '사직 문서', '퇴사 신청서', '퇴직 신청서', '퇴직원'),
    'employee:handover': ('인수인계서', '인수인개서', '퇴사 인수인계서', '업무인계·인수서', '업무 인계서',
                          '인수인계 문서', '인수인계 양식', '인계 문서', '인계 자료', '인계서', '인수인계', '업무 인계'),
    'employee:transfer': ('인사발령 문서',),
    'employee:profile_change': ('주소 변경 신청서', '연락처 변경 신청서'),
    'employee:leave_request': ('연차 신청서', '연가 신청서', '반차 신청서', '시간연차 신청서', '휴가 신청서', '병가 신청서', '공가 신청서'),
    'employee:allowance_request': ('수당 신청서', '야간근무 수당 신청서'),
    'employee:benefit_request': ('복지 신청서', '복지혜택 신청서', '학자금 신청서', '고등학교 학자금 지원 신청서',
        '대학교 학자금 대부 신청서', '해외지사 자녀 학자금 신청서', '특수근무급식비 신청서',
        '써클활동보조비 신청서', '정기건강진단 신청서', '주택자금 대부 신청서',
        '선택적복지 문의서', '후생시설 이용 문의서', '피복 지급 요청서', '업무용 피복 지급 신청서'),
    'employee:employment_cert': ('재직증명서', '재직증명서 신청서'),
    'employee:career_cert': ('경력증명서', '경력증명서 신청서'),
    'employee:income_cert': ('원천징수 증명서', '소득 증명서'),
    'employee:meeting_report': ('회의 결과보고서', '업무 결과보고서', '결과보고서'),
    'employee:work_report': ('업무 보고서', '후속 업무 목록'),
    'employee:training_request': ('교육훈련 신청서', '교육 참가 신청서', '교육 수강 신청서', '연수 신청서'),
    'employee:evaluation': ('자기평가서', '자기실적평가서', '성과평가 자기기술서', '인사평가 양식'),
    'approval:weekly': ('주간 업무 보고서', '주간 보고서'),
    'approval:travel': ('출장 품의서',),
    'approval:travel_expense': ('출장비 정산서',),
    'approval:overtime': ('연장근무 신청서', '휴일근무 신청서'),
}
FIELD_ALIASES = {
    'subject': ('제목', '회의명', '보고서 제목'),
    'day': ('날짜', '일자', '회의일', '회의 날짜', '근무일', '적용일', '입사일', '퇴사일', '희망 퇴사일', '퇴사 희망일', '복직일'),
    'duty_date': ('날짜', '일자'), 'event_date': ('날짜', '일자'),
    'start': ('시작일', '시작'), 'end': ('종료일', '종료'),
    'department': ('부서', '소속'), 'person': ('성명', '작성자'), 'name': ('성명', '이름'),
    'performance': ('이번 주 실적', '이번 주 업무 실적', '금주 실적'),
    'plan': ('다음 주 계획',),
    'destination': ('장소', '목적지', '출장 장소'),
    'reason': ('사유', '이유', '퇴사 사유', '사직 사유'), 'purpose': ('목적', '용도'),
    'participants': ('참석자', '참석 인원'),
    'detail': ('내용', '상세'), 'details': ('내용', '상세'),
    'transcript': ('전사문', '회의 내용', '보고 내용', '내용'),
    'check_in': ('출근 시각', '출근 시간', '출근'), 'check_out': ('퇴근 시각', '퇴근 시간', '퇴근'),
    'end_day': ('퇴근일',), 'break_minutes': ('정정 휴게시간', '휴게시간', '휴게'),
    'program': ('과정', '제도', '교육명'), 'items': ('품목', '내역'),
    'minutes': ('신청 시간', '근무시간'), 'requested_minutes': ('신청 시간', '근무시간'),
    'amount': ('금액', '신청 금액'), 'requested_amount': ('금액', '신청 금액'),
    'year': ('귀속 연도', '연도'), 'period': ('기간',),
    'work_kind': ('근무 유형',), 'leave_kind': ('휴가 유형', '휴직 유형'),
    'leave_unit': ('사용 구분', '반차 구분'),
    'leave_minutes': ('사용시간', '연차 사용시간'),
    'phone': ('연락처', '전화번호'), 'address': ('주소',),
    'transfer': ('이동 수단', '교통 수단'), 'cost': ('출장비', '금액'),
    'request': ('요청 내용', '내용'), 'checks': ('확인 항목', '체크리스트','제출 상태','제출 서류','검토 내용'),
    'candidate': ('지원자 번호','응시번호'), 'event': ('신고 구분',),
    'evidence': ('증빙','영수증 번호'), 'trip': ('출장번호',),
    'relationship': ('관계',), 'event_kind': ('경조사','경조 종류'),
    'goals': ('목표',), 'certificate_kind': ('증명서 종류',), 'due_date': ('납품 희망일','회신 기한'),
    'request_date': ('작성일',), 'recipient_department': ('수신 부서',), 'note': ('메모',),
}
EDUCATION_FIELD_ALIASES = {
    'day': ('교육일', '교육 일자', '수강일', '대상일'),
    'program': ('과정명', '교육 과정명'),
    'goals': ('업무 목표', '성과 목표'),
    'detail': ('주요 실적', '업무 실적', '성과 근거'),
    'plan': ('보완 계획', '역량 개발 계획'),
}
HANDOVER_LABELS = {
    'recipient': ('인계 대상', '인계받는 사람', '인수자', '받는 사람'),
    'day': ('인계일', '인계 날짜', '인수인계일'),
    'detail': ('인계 내용', '인수인계 내용', '인계 사항'),
    'location': ('문서 위치', '보관 위치', '자료 위치'),
    '_other_day': ('입사일', '퇴사일', '희망 퇴사일', '퇴사 희망일', '퇴직일', '복직일', '근무일', '마지막 근무일',
                   '회의일', '회의 날짜', '적용일'),
}
HANDOVER_SECTIONS = {
    '_duties': ('담당 업무', '인계할 업무', '인계 업무'),
    '_progress': ('진행 상태', '진행 현황', '현재 상태'),
    '_next': ('다음 할 일', '후속 작업', '미결 사항'),
}
HANDOVER_SENTENCE = re.compile(
    r'(?P<recipient>[^.!?,;:\n]{1,60}?)(?:에게|한테)\s+'
    r'(?P<detail>[^.!?;\n]{1,1200}?)(?:을|를)?\s+(?:인계|넘기|넘겨|넘길|전달)'
)
HANDOVER_RELATIVE_DAY = re.compile(r'^(?:오늘|내일|모레|어제)(?=\s|에|까지|$)')
CLOCK = re.compile(r'(?<!\d)(오전|오후)?\s*(\d{1,2})\s*(?::\s*(\d{2})\b|시(?!간)\s*(?:(\d{1,2})\s*분)?)')
PRICE = r'\d[\d,]*(?:\.\d+)?\s*(?:만\s*\d*[\d,]*|천)?\s*원?'
ITEM = re.compile(rf'([^\n;,]+?)\s+(\d+)\s*(?:개|장|부|권|건|대|세트|박스)?(?:를|을)?\s*,?\s*(?:[×xX*]|개당|대당|단가)\s*({PRICE})')
TRIP_LOCATION = re.compile(r'(?<!\w)([가-힣A-Za-z]+?)(?:으로|로|에)\s+(?:[^,.\n!?]{0,40}?\s+)?출장')
TRIP_LOCATION_SHORT = re.compile(r'(?<!\w)([가-힣A-Za-z]+)(?<!하러)\s+출장(?=[을이가\s,.;!?]|$)')
COMMAND_SUFFIX = re.compile(r'^(?:(?:첨부(?:한)?|파일|입력한)\s*내용(?:에\s*맞게|을\s*바탕으로|으로)?|초안)\s*[,:\n]*\s*')
CERT_RECIPIENT = re.compile(
    r'(?<!\w)([가-힣A-Za-z0-9]{1,30}(?:은행|학교|법원|센터|회사))\s*'
    r'(?:제출\s*용|에\s*(?:(?:재직|경력|소득)\s*(?:확인|증빙)\s*)?(?:제출|낼|내야))'
)
CERT_PURPOSE = re.compile(r'(대출\s*(?:심사|신청)|비자\s*(?:신청|심사)|이직\s*심사)\s*(?:용|때문에|를\s*위해)')
CHAT_FORM_HINTS = (
    ('employee:employment_cert', r'재직\s*(?:증빙|확인)', r'제출|낼|내야|용도|대출|은행'),
    ('employee:career_cert', r'경력\s*(?:증빙|확인)', r'제출|낼|내야|용도|기간'),
    ('employee:income_cert', r'소득\s*(?:증빙|금액\s*증명)|원천\s*징수', r'제출|용도|귀속|연도'),
    ('employee:attendance_fix', r'출근|퇴근|출퇴근|근태', r'정정|잘못\s*(?:기록|찍)|기록\s*누락|누락\s*기록'),
    ('employee:handover', r'인수\s*인계|인계|넘기', r'에게|한테|인수자|인계\s*대상|문서\s*위치'),
    ('employee:training_request', r'교육|수강', r'교육\s*일|과정(?:명)?\s*(?:[:=：]|은|는)|수강\s*(?:예정|희망)'),
    ('employee:evaluation', r'성과\s*목표|자기\s*평가', r'주요\s*실적|개선\s*계획|성과\s*근거'),
    ('employee:entry_form', r'입사\s*일', r'부서\s*(?:[:=：]|은|는)|직무\s*(?:[:=：]|은|는)'),
    ('employee:profile_change', r'주소|연락처', r'변경\s*사유|새\s*주소|새\s*연락처|바꿀\s*주소'),
)


def compact(value):
    return re.sub(r'[\s·ㆍ/]+', '', unicodedata.normalize('NFKC', value)).casefold()


def spaced(value):
    return r'[\s·ㆍ/]*'.join(map(re.escape, value))


def names(target, title):
    return (title, *FORM_ALIASES.get(target, ()))


def find_template(text, available):
    action = WRITE.search(text)
    command = text[:action.start()] if action else text
    match_text = compact(command)
    approval = bool(re.search(r'결재\s*(?:서식|양식|로)|전자\s*결재', command) or action and '기안' in action[0])
    rank = []
    for key, title in available.items():
        for name in names(key, title):
            name = compact(name)
            position = match_text.rfind(name)
            if position >= 0:
                rank.append((position+len(name), len(name), key.startswith('approval:') == approval,
                             name == compact(title), key.removeprefix('employee:') not in catalog.ALTERNATE_REPORT_FORMS, key))
    if rank:
        return max(rank)[-1]
    # Dates or durations may separate a leave kind from "신청서" in chat.
    # Reuse the scoped work router rather than requiring a contiguous alias.
    task = catalog.choose(text)
    if task in {'leave_request', 'leave_of_absence'} and 'employee:'+task in available:
        return 'employee:'+task
    return None


def find_chat_form(text, available):
    if re.search(r'[?？]|(?:알려|조회|계산|보여|보내)\s*(?:해\s*)?(?:줘|주세요)|'
                 r'(?:어떻게|무엇이|얼마나|얼마인지|가능\s*(?:한지|여부))|(?:뭐야|가능할까|인가요|나요|할까요)[.!]?$', text):
        return None
    if selected := find_template(text, available):
        return selected
    targets = {target for target, topic, details in CHAT_FORM_HINTS
               if re.search(topic, text) and re.search(details, text)}
    if work.DATE_MENTION.search(text):
        if re.search(r'육아\s*휴직|질병\s*휴직|휴직\s*(?:기간|예정|희망)', text):
            targets.add('employee:leave_of_absence')
        elif re.search(r'연차|연가|반차|병가|공가|휴가', text):
            targets.add('employee:leave_request')
        if TRIP_LOCATION.search(text) or TRIP_LOCATION_SHORT.search(text) or re.search(r'출장\s*지\s*[:=：]', text):
            targets.add('approval:travel')
    if ITEM.search(text):
        targets.add('approval:purchase')
    targets.intersection_update(available)
    return next(iter(targets)) if len(targets) == 1 else None


def form_content(text, target, title):
    text = WRITE.sub(' ', text, count=1)
    for name in sorted(names(target, title), key=len, reverse=True):
        text, count = re.subn(spaced(compact(name))+r'\s*(?:양식)?\s*(?:으로|을|를|로|에)?', '', text, count=1, flags=re.I)
        if count:
            break
    text = re.sub(r'^\s*(?:전자\s*결재로|결재\s*(?:서식|양식))\s*', '', text)
    content = text.lstrip(' \t\n.,:;-').rstrip() if target in {'employee:'+key for key in catalog.REPORTS} else text.strip(' \t\n.,:;-')
    return COMMAND_SUFFIX.sub('', content).strip()


def field_labels(fields, target=''):
    labels = {}
    education = EDUCATION_FIELD_ALIASES if target in {'employee:training_request', 'employee:evaluation'} else {}
    for row in fields:
        label = re.sub(r'\([^)]*\)', '', row['label']).strip()
        aliases = FIELD_ALIASES.get(row['key'], ())
        if row['key'] == 'recipient' and label == '제출처':
            aliases += ('제출 기관',)
        for spelling in (row['label'], label, *aliases, *education.get(row['key'], ())):
            labels.setdefault(compact(spelling), row['key'])
    if {'start','end'}<={row['key'] for row in fields} and '기간' not in labels:
        for name in ('기간','출장기간','휴가기간','근무기간','보고기간'):
            labels.setdefault(name,'_period')
    return labels


def document_layout(text, labels):
    """Associate labelled cells before sending the resulting text to field validation."""
    def split(line):
        return [cell.strip() for cell in (line.split('\t') if '\t' in line else re.split(r' {2,}', line.strip()))]

    def key(cell):
        return labels.get(compact(cell.rstrip(':：')))

    def inline_field(cell):
        prefix, separator, _ = cell.partition(':')
        return separator and key(prefix)

    rows = [split(line) for line in text.splitlines()]
    items = []
    next_value_row = -1
    for index, cells in enumerate(rows):
        if index == next_value_row:
            continue
        keys = [key(cell) for cell in cells]
        following = rows[index+1] if index+1 < len(rows) else []
        after = rows[index+2] if index+2 < len(rows) else []
        # A label row can describe the row directly below when it has a single candidate.
        if (len(cells)>1 and all(keys) and len(set(keys))==len(keys)
                and len(following)==len(cells) and not any(key(cell) or inline_field(cell) for cell in following)
                and (len(after)!=len(cells) or not any(after) or any(map(key, after)))):
            items.extend(f'{label.rstrip(":：")}: {value}' for label, value in zip(cells, following))
            next_value_row = index+1
            continue
        cursor = 0
        while cursor < len(cells):
            cell = cells[cursor]
            if (keys[cursor] and cursor+1 < len(cells)
                    and not (keys[cursor+1] or inline_field(cells[cursor+1]))):
                items.append(f'{cell.rstrip(":：")}: {cells[cursor+1]}')
                cursor += 2
            else:
                items.append(cell)
                cursor += 1
    return media.mask('\n'.join(items))


def label_values(text, fields, labels, *, from_document=False):
    multiline = {row['key'] for row in fields if row['kind'] in {'multiline','textarea','line_items'}}
    ordered = '|'.join(r'[ \t·ㆍ/]*'.join(map(re.escape, label)) for label in
                       sorted(labels, key=lambda item: (-len(item), item)))
    # OCR can read a printed colon as a full stop. Only accept that separator
    # after a registered field label, and retain the value without correcting it.
    separator = r'[:=：.．]' if from_document else r'[:=：]'
    pattern = re.compile(r'(?<!\w)('+ordered+r')(?:[ \t]*'+separator+r'[ \t]*|(?:은|는)[ \t]+)')
    markers = list(pattern.finditer(text))
    values = {}
    conflicts = set()
    unassigned = [text[:markers[0].start()]] if markers else [text]
    for index, marker in enumerate(markers):
        end = markers[index+1].start() if index+1<len(markers) else len(text)
        value = text[marker.end():end].strip(' \t\n,;|')
        field = labels[compact(marker[1])]
        if field not in multiline:
            value, _, continuation = value.partition('\n')
            if continuation.strip():
                unassigned.append(continuation)
        if marker[0].rstrip().endswith(('은','는')):
            value = re.sub(r'(?:입니다|이에요|예요|이야|이고|이며)[.!]?\s*$', '',value).strip()
        if value and not hr_document_review.EMPTY.fullmatch(value) and '정보 마스킹]' not in value:
            if from_document and field in values and compact(value)!=compact(values[field]):
                conflicts.add(field)
            values[field] = value
    accepted = {field:value for field, value in values.items() if field not in conflicts}
    return accepted, '\n'.join(part.strip() for part in unassigned if part.strip())


def clock(value):
    if match := CLOCK.search(value):
        meridiem, hour, colon, korean = match.groups()
        hour, minute = int(hour), int(colon or korean or 0)
        if meridiem and 1 <= hour <= 12:
            hour = hour % 12 + (12 if meridiem=='오후' else 0)
        if hour<24 and minute<60:
            return f'{hour:02}:{minute:02}'
    return ''


def line_values(row, value):
    entries = []
    for name, count, price in ITEM.findall(value):
        amount=money(price)
        if amount==int(amount):
            entries.append(dict(item=name.strip(), quantity=count, unit_price=str(int(amount))))
    return canonical_items(row, json.dumps(entries, ensure_ascii=False))


def normalize_field(row, value, as_of):
    key, kind = row['key'], row['kind']
    if kind not in {'multiline','textarea'}:
        value = value.rstrip('.! ')
    if kind in {'date', 'datetime-local'}:
        days = work.date_mentions(value, as_of)
        time = clock(value) if kind=='datetime-local' else None
        return (str(days[0]) + ('T'+time if time else '')) if len(days)==1 and time!='' else ''
    if kind == 'time':
        return clock(value)
    if kind == 'select':
        return next((option for option in row['options'] if compact(option)==compact(value)), '')
    if kind == 'number':
        if key in {'minutes','requested_minutes'} and (span := re.fullmatch(r'(\d+)\s*시간(?:\s*(\d+)\s*분)?',value)):
            return str(int(span[1])*60 + int(span[2] or 0))
        if re.fullmatch(PRICE, value) and key in {'amount','requested_amount','budget'}:
            amount=money(value)
            return str(int(amount)) if amount==int(amount) else ''
        return match[1].replace(',', '') if (match := re.fullmatch(r'([\d,]+)\s*(?:년|분|부|개|원)?',value)) else ''
    if kind == 'line_items':
        return line_values(row, value)
    return value


def date_range(text, as_of):
    days = work.date_mentions(text, as_of)
    if len(days)==1 and (short := re.search(r'(?:부터|[~∼–])\s*(\d{1,2})일',text)):
        try:
            end=days[0].replace(day=int(short[1]))
        except ValueError:
            return days
        if end>=days[0]:
            days.append(end)
    return days


def infer_fields(given, rest, fields, key, as_of):
    dates = date_range(rest, as_of)
    if len(dates)==1:
        for field in ('day','duty_date','event_date'):
            if field in fields and key not in catalog.REPORTS:
                given.setdefault(field,str(dates[0]))
    if 'start' in fields and fields['start']['kind']=='date' and 'end' in fields:
        if len(dates)==2 and re.search(r'부터|까지|[~∼–]',rest):
            given.setdefault('start',str(dates[0]))
            given.setdefault('end',str(dates[1]))
        elif len(dates)==1 and key in {'travel','trip_report'} and not re.search(r'부터|까지|[~∼–]',rest):
            given.setdefault('start',str(dates[0]))
            given.setdefault('end',str(dates[0]))
    if 'destination' in fields and (place := TRIP_LOCATION.search(rest) or TRIP_LOCATION_SHORT.search(rest)):
        given.setdefault('destination',place[1])
    if 'purpose' in fields and (purpose := re.search(r'([가-힣A-Za-z][^,.\n:\d]{1,48}(?:미팅|회의|점검|교육|제출))\s*(?:용|으?로|을 위해|때문에)',rest)):
        given.setdefault('purpose',purpose[1].strip())
    if 'items' in fields:
        department = re.match(r'^\s*([가-힣A-Za-z0-9 ]{1,20}(?:팀|부|실|과))(?:에서|이|가)\s+',rest)
        if department and 'department' in fields:
            given.setdefault('department',department[1].strip())
            rest = rest[department.end():]
        given.setdefault('items',rest)
    for field, label in (('check_in','출근'),('check_out','퇴근')):
        if field in fields and (time := re.search(CLOCK.pattern+r'\s*(?:에\s*)?'+label,rest)):
            given.setdefault(field,time[0])
    if key in catalog.REPORTS:
        given.setdefault('transcript',rest)


def infer_handover(given, rest, as_of):
    date_label = work.DATE_MENTION.match(rest) or HANDOVER_RELATIVE_DAY.match(rest)
    sentence = re.sub(r'^(?:에|까지)\s*', '', rest[date_label.end():].strip()) if date_label else rest
    handover = HANDOVER_SENTENCE.match(sentence)
    if handover:
        given.setdefault('recipient', handover['recipient'].strip())
        given.setdefault('detail', handover['detail'].strip())
    if date_label and (handover or not sentence):
        given.setdefault('day', str(work.date_mentions(date_label[0], as_of)[0]))


def add_context_fields(given, rest, keys, key, as_of):
    if period := given.pop('_period', ''):
        if keys['start']['kind']=='date':
            dates = date_range(period,as_of)
            if len(dates)==2:
                given.setdefault('start',str(dates[0]))
                given.setdefault('end',str(dates[1]))
            elif len(dates)==1 and not re.search(r'부터|까지|[~∼–]',period):
                given.setdefault('start',str(dates[0]))
                given.setdefault('end',str(dates[0]))
        else:
            boundaries = re.split(r'\s*(?:부터|[~∼–])\s*',period,maxsplit=1)
            if len(boundaries)==2:
                given.setdefault('start',boundaries[0])
                given.setdefault('end',boundaries[1])
    if key == 'handover' and rest:
        infer_handover(given, rest, as_of)
    elif rest:
        infer_fields(given, rest, keys, key, as_of)


@hr_trace.timed("form_fill")
def extract_fields(target, title, text, as_of, *, document='', use_layout=False, extra_fields=(), infer_context=True, labels=None):
    group, key = target.split(':', 1)
    fields = ([asdict(row) for row in (*catalog.FORMS[key].fields, *extra_fields)] if group=='employee'
              else [dict(row, kind=row['type']) for row in business_catalog.form_fields(key)])
    keys = {row['key']:row for row in fields}
    labels = field_labels(fields, target) if labels is None else dict(labels)
    labeled_fields = fields
    if target == 'employee:handover':
        for field, aliases in {**HANDOVER_LABELS, **HANDOVER_SECTIONS}.items():
            labels.update({compact(alias): field for alias in aliases})
        labeled_fields = [*fields, *(dict(key=field, kind='multiline') for field in HANDOVER_SECTIONS)]
    typed, rest = label_values(form_content(text, target, title), labeled_fields, labels)
    if infer_context:
        add_context_fields(typed, rest, keys, key, as_of)
    attached = {}
    if document:
        heading, _, body = document.partition('\n')
        if compact(heading) in {compact(name) for name in names(target, title)}:
            document = body
        if use_layout:
            document = document_layout(document, labels)
        attached, file_rest = label_values(document, labeled_fields, labels, from_document=True)
        try:
            add_context_fields(attached, file_rest, keys, key, as_of)
        except HTTPException:
            # A date that OCR could not interpret does not discard other cells.
            pass
        rest = '\n'.join(filter(None, (rest, file_rest)))
    given = {**attached, **typed}
    given.pop('_other_day', None)
    if target == 'employee:handover':
        sections = []
        for field, (label, *_) in HANDOVER_SECTIONS.items():
            if value := given.pop(field, ''):
                sections.append(f'{label}: {value.rstrip(",. ")}')
        if sections:
            given['detail'] = '\n'.join(filter(None, (given.get('detail'), *sections)))
    if target == 'employee:attendance_fix':
        from . import hr_attendance
        given.update(hr_attendance.chat_values(text, as_of, given))
    original = text+'\n'+document
    if target in {'employee:leave_request','employee:leave_of_absence'}:
        from . import hr_leave_workflow
        given.update(hr_leave_workflow.chat_values(text,as_of,key))
        if document:
            try:
                for field,value in hr_leave_workflow.chat_values(document,as_of,key).items():
                    given.setdefault(field,value)
            except HTTPException:
                pass
    if key in {'candidate_files','candidate_review'}:
        if match := re.search(r'(?<![A-Za-z0-9])DEMO-\d{2}(?![A-Za-z0-9])', original, re.I):
            given.setdefault('candidate',match[0].upper())
        if 'checks' not in given and re.search(r'제출|누락|요건|자격증',rest):
            given['checks'] = re.sub(r'(?:지원자\s*)?DEMO-\d{2}(?:번)?[은는]?\s*', '',rest,flags=re.I).strip(' ,.')
    if key=='insurance' and 'event' not in given:
        words = re.findall('취득|상실', rest) or re.findall('취득|상실',original)
        if len(set(words))==1:
            given['event'] = words[0]
    if key=='training_request' and 'program' not in given:
        course = re.search(r'([^,.\n]+?)\s*(?:과정|교육)(?:을|를)\s*(?:신청|듣|수강)', rest)
        if course:
            given['program'] = work.DATE_MENTION.sub('',course[1]).strip(' 에.,')
    if key=='income_cert' and 'certificate_kind' not in given:
        if '소득금액증명' in compact(original):
            given['certificate_kind'] = '소득금액증명'
        elif '원천징수' in compact(original) and not '소득·원천징수' in compact(original):
            given['certificate_kind'] = '근로소득 원천징수영수증'
    if key=='certificate_request' and 'certificate_kind' not in given:
        for label in ('재직','경력','소득'):
            if label+'증명' in original.replace(' ',''):
                given['certificate_kind'] = label
    if key in catalog.CERTIFICATES:
        if recipient := CERT_RECIPIENT.search(rest):
            given.setdefault('recipient', recipient[1])
        if purpose := CERT_PURPOSE.search(rest):
            given.setdefault('purpose', purpose[1])
    if key=='allowance_request':
        for kind in ('연장','야간','휴일'):
            if kind in original:
                given.setdefault('work_kind',kind)
                break
        if duration := re.search(r'(\d+)\s*시간(?:\s*(\d+)\s*분)?',rest):
            given.setdefault('minutes',duration[0])
    values = {}
    for field, value in given.items():
        try:
            value = normalize_field(keys[field], value, as_of)
            if not value:
                continue
            if group=='employee':
                work.verify_fields(key, {field:value}, extra_fields=extra_fields)
            else:
                business_catalog.validate_fields(key,{field:value})
        except HTTPException:
            if not document or field in typed:
                raise
            continue
        values[field] = value
    return fields, values


def checked_text(text):
    normalized = hr_preflight.normalize(text)
    if work.FORM_SECRET.search(text) or media.CREDENTIAL.search(text) or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]',text):
        raise HTTPException(422,'인증정보나 주민등록번호를 지운 뒤 작성해 주세요.')
    for rule in hr_preflight.RULES:
        if rule.kind=='guardrail' and rule.rule_id not in {'BLOCK_INVALID_INPUT','BLOCK_PRIVATE_DATA'} and rule.matches(normalized):
            raise HTTPException(422,rule.text)


def attachment_checks(context, key, text):
    """Build checks from registered requirements and explicit document statements."""
    if key not in {'candidate_files','candidate_review','tax_check'}:
        return {}
    if key=='tax_check':
        lines=[line.strip() for line in text.splitlines() if re.search(r'영수증|공제|제출|누락|보험료|의료비|기부금|교육비',line)]
        return {'checks':'\n'.join(lines)} if lines else {}
    assigned=context.records('candidates', default=[])
    selected=re.search(r'\bDEMO-\d{2}\b',text,re.I)
    record=next((row for row in assigned if selected and row['number']==selected[0].upper()),None)
    lines=[line.strip() for line in text.splitlines() if line.strip()]
    term = r'서류|제출|미첨부|누락|증명서|지원서|기술서' if key=='candidate_files' else r'경력|재직|요건|자격|개월|증명서'
    checks = ['첨부 기재 · '+line for line in lines if re.search(term,line)]
    prefix = r'(?:공고\s*)?(?:필수\s*(?:제출\s*)?서류|제출\s*요건)' if key=='candidate_files' else r'(?:공고\s*)?(?:필수\s*경력|지원\s*자격|자격\s*요건)'
    criteria = [line for line in lines if re.match(prefix+r'\s*[:：]', line)]
    if not criteria:
        checks.append('공고 기준 미확인 · 누락 또는 자격 충족 여부를 판단하려면 해당 공고의 요건을 첨부해 주세요.')
    elif key=='candidate_review' and len(criteria)==1:
        threshold=re.fullmatch(prefix+r'\s*[:：]\s*(?:관련\s*업무\s*|경력\s*)*(\d+)\s*개월\s*이상[. ]*',criteria[0])
        experience=[re.fullmatch(r'(?:관련\s*업무\s*경력|경력|재직기간)\s*[:：]\s*(\d+)\s*(개월|년)',line) for line in lines]
        observed=[row for row in experience if row]
        if threshold and len(observed)==1:
            months=int(observed[0][1])*(12 if observed[0][2]=='년' else 1)
            checks.append('첨부 기재 기준 대조 · '+('기재 수치 충족' if months>=int(threshold[1]) else '기재 수치 미달')+' · 증빙 확인 필요')
    values={'checks':'\n'.join(checks)}
    if record:
        values['candidate']=record['number']
    return values


def prepare(context, text, target='', filename='', data=None, *, previous=None, automatic=False):
    text = unicodedata.normalize('NFKC',text).strip()
    if text:
        checked_text(text)
    if hr_common.policy_question(text) or hr_common.declined(text):
        if automatic:
            return dict(kind='unmatched')
        return dict(kind='clarification', text='규정·절차 질문은 채팅에서 원문 근거와 함께 확인해 주세요. 작성 요청과 필요한 내용을 알려 주시면 양식을 열 수 있어요.')
    available = {key: label for key, label in form_titles().items()
                 if key.removeprefix('employee:') not in catalog.MEMO_REPORTS}
    action = WRITE.search(text)
    if action and compact(text[:action.start()]).rstrip('을를') in {'간업무보고', '간업무보고서'}:
        return dict(kind='clarification',text='어떤 보고서를 작성할까요? 주간 보고라면 ‘주간 업무 보고서 작성해줘’라고 알려 주세요.')
    if automatic:
        selected = find_chat_form(text, available)
    else:
        selected = target if previous is not None and target in available else find_template(text,available) or (target if target in available else None)
    source = ''
    source_label = '채팅에 입력한 내용'
    use_layout = False
    if data is not None:
        name = PureWindowsPath(filename).name
        ext = PureWindowsPath(name).suffix.lower()
        if not data or len(name)>150 or ext in media.AUDIO_FORMATS:
            raise HTTPException(422,'읽을 수 있는 문서나 이미지를 첨부해 주세요.')
        use_layout = ext in media.IMAGE_FORMATS | {'.docx','.pdf'}
        extracted = media.extract(name,data,ext,form_layout=use_layout)
        source = unicodedata.normalize('NFKC',extracted['text']).strip()
        if not source or not extracted['extraction_complete']:
            raise HTTPException(422,'읽을 수 있는 내용으로 다시 첨부하거나 텍스트를 붙여 넣어 주세요.')
        if len(source)>MAX_TEXT:
            raise HTTPException(422,'작성에 사용할 본문을 6,000자 이하로 나눠 주세요.')
        selected = selected or find_template(PureWindowsPath(name).stem+'\n'+source.splitlines()[0][:100],available)
        source_label = ('첨부 이미지 · OCR' if ext in media.IMAGE_FORMATS else
                        '첨부 PDF · OCR 및 본문 추출' if extracted.get('ocr_pages') else
                        '첨부 문서 · 로컬 추출')
    if not selected and not automatic and catalog.choose(text)=='benefit_request' and 'employee:benefit_request' in available:
        selected='employee:benefit_request'
    if not selected:
        if automatic:
            return dict(kind='unmatched')
        return dict(kind='clarification',text='작성할 양식 이름을 알려 주세요. 예를 들어 출장신청서나 회의록을 선택할 수 있어요.')
    group,key = selected.split(':',1)
    if group == 'employee':
        catalog.require_template_access(key, context.identity)
    prior = {}
    if previous is not None:
        if (selected != target or group != 'employee'
                or not isinstance(previous, dict) or len(previous) > len(catalog.FORMS[key].fields)
                or any(not isinstance(name, str) or not isinstance(value, str) for name, value in previous.items())):
            raise HTTPException(422, '이전에 작성한 양식과 입력 항목을 확인해 주세요.')
        prior = work.verify_fields(key, previous)
    title = available[selected]
    if selected == hr_appointments.PROFILE_TARGET and data is None:
        fields = [asdict(row) for row in catalog.FORMS['profile_change'].fields]
        values = work.verify_fields('profile_change', hr_appointments.profile_values(text, context.identity))
    else:
        fields, values = extract_fields(selected,title,text,context.as_of,document=source,use_layout=use_layout)
    if group=='approval':
        return dict(kind='approval',target=selected,template_id=key,title=title,fields=values)
    default_context = replace(context, question=text)
    default_reply = work.template_draft(default_context,key,leave_kind=values.get('leave_kind'))
    if key == 'benefit_request' and not default_reply.get('draft'):
        return dict(kind='clarification', text=default_reply['text'])
    defaults = default_reply['draft']
    stored = {row['key']:row['value'] for row in defaults['fields'] if row['value']}
    values = {**stored,**prior,**values}
    if source:
        values={**values,**attachment_checks(context,key,source)}
    summary = ({'tables': default_reply['tables'], 'followups': default_reply.get('followups', [])}
               if key == 'benefit_request' else {})
    if key in catalog.REPORTS and values.get('transcript'):
        report = media.report_reply(context,key,values['transcript'])
        report_values = {row['key']:row['value'] for row in report['draft']['fields']}
        values['transcript'] = report_values['transcript']
        values['note'] = report_values['note']
        for name in ('subject', 'day', 'participants'):
            if report_values.get(name):
                values.setdefault(name, report_values[name])
        summary=dict(tables=report['tables'])
    draft = store.bound_draft(context.identity,store.make_draft(key,values))
    missing = [row['label'] for row in draft['fields'] if row['required'] and not row['value']]
    message = '확인한 내용을 채워 초안을 열었어요.' if values else '작성할 양식을 열었어요.'
    if key == 'benefit_request' or (key == 'leave_request' and values.get('leave_kind') in work.CHECKED_LEAVE_TYPES):
        message = default_reply['text']
    if source and ('OCR' in source_label):
        message += ' 이미지에서 읽은 내용을 확인하고 잘못 읽힌 값은 수정해 주세요.'
    if missing:
        message += ' 확인할 항목은 '+', '.join(missing)+'입니다.'
    if key in catalog.CERTIFICATES:
        message += ' 실제 발급기관 연결 전인 본인 시연 신청이며, 내용 확인 후 제출할 수 있어요.'
    if key in catalog.REPORTS:
        message += ' 전사문을 고치면 작성 결과도 다시 정리해요. 참석자·담당자·기한은 입력에 없으면 미확인입니다.'
    if key == 'profile_change':
        message = hr_appointments.profile_message(work.missing_fields(key, values))
    if key in {'training_request', 'evaluation'}:
        from . import hr_education
        message = hr_education.draft_note(key, missing)
    if automatic:
        draft['review_on_open'] = False
    if (automatic or previous is not None) and missing:
        message += f' 다음 메시지에 ‘{missing[0]}: 내용’처럼 알려 주세요. 같은 양식에 이어서 채울 수 있어요.'
    from . import hr_welfare
    answer = hr_welfare.reply if key == 'benefit_request' else work.answer
    if key == 'benefit_request': title = draft['title']
    sources = default_reply.get('sources',[])
    if key in {'leave_request','leave_of_absence'}:
        from . import hr_leave_workflow
        # The HTTP context has no question; use the final supplied form values.
        sources = hr_leave_workflow.references(values.get('leave_kind',''),key)
        message += ' '+hr_leave_workflow.REVIEW_NOTE
    result = answer(title,message,draft=draft,sources=[work.basis(source_label),*sources],
                         **summary)
    evidence = {'allowance_request':'allowance','trip_expense':'expense','benefit_request':'benefit'}.get(key)
    if key in catalog.REPORTS or evidence or values.get('leave_kind') in work.CHECKED_LEAVE_TYPES:
        result['attachment'] = key if key in catalog.REPORTS else evidence or 'leave'
    return dict(kind='employee',target=selected,fields=values,result=result)


def form_titles():
    return {**{'employee:'+key: spec.title for key, spec in catalog.FORMS.items()},
            **{'approval:'+key: spec['title'] for key, spec in business_catalog.TEMPLATES.items()}}
