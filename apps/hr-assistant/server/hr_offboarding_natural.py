"""Read explicit facts in Korean offboarding requests without guessing field values."""

import re
import unicodedata

from .hr_employee_work import date_mentions


START = r'(?:^|[,.!?;\n]\s*)'
DATE = (r'(?<![\d./-])(?:(?:20\d{2}\s*[-./년]\s*)?\d{1,2}\s*(?:[-./]|월\s*)'
        r'\d{1,2}(?:일)?|오늘|내일|모레|어제)')
DAY = rf'(?P<day>{DATE})'
EXIT = r'(?:퇴사|퇴직|사직|(?:회사(?:를)?\s*)?그만(?:두|둘))'
STAFF = r'(?:(?:시연|예시|테스트)\s+직원|[가-힣]{2,5})'
UNIT = r'[가-힣A-Za-z0-9·]{1,24}?(?:사업부|사업소|본부|센터|부서|지점|팀|실|파트|부)'
DEPT = rf'{UNIT}(?:\s+{UNIT})?'
RANK = r'사원|주임|대리|과장|차장|부장|팀장|선임|책임'
INTRO_END = r'(?:입니다|이구요|이고|이에요|예요|인데|이야)(?=[\s,.!?;]|$)'
PERSON_AT_UNIT = re.compile(
    rf'{START}(?:저는\s+|제가\s+)?(?P<department>{DEPT})\s+(?:소속(?:의)?\s+|에서\s+(?:일|근무)하는\s+)?'
    rf'(?P<name>{STAFF})(?:\s+(?P<role>{RANK}))?\s*{INTRO_END}')
PERSON = re.compile(rf'(?:{START}(?:저는\s+|제가\s+)?|(?<!\w)(?:제\s*)?이름은\s+)(?P<name>{STAFF})\s*{INTRO_END}')
DEPARTMENT = re.compile(rf'(?<!\w)(?P<department>{DEPT})(?:\s*소속|에서\s*(?:일하|일해|근무)|(?:이구요|이고|입니다))')
EXIT_DAY = re.compile(rf'{DAY}\s*(?:을\s*기준으로|자로|부로|부터|에)?\s*(?:회사(?:를)?\s*)?{EXIT}')
EXIT_DAY_LABEL = re.compile(rf'(?:희망\s*)?(?:퇴직일|퇴사일|퇴사하는\s*날)(?:은|는|이|을|를)?\s+{DAY}')
REASON = re.compile(
    rf'(?:{START}|이고\s+)(?:저는\s+)?(?P<reason>[^,.!?;\n]{{2,80}}?)\s*(?:때문에|을\s*위해|를\s*위해|을\s*사유로|를\s*사유로)'
    rf'(?=\s*(?:{DATE}\s*(?:자로|부로|부터|에)?\s*)?(?:회사(?:를)?\s*)?{EXIT})')
COMMON_REASON = re.compile(
    rf'(?P<reason>개인(?:적인)?\s*사정|일신상의\s*사유|건강상(?:의)?\s*사유|이직|학업|가족\s*돌봄|거주지\s*이전)'
    rf'\s*(?:으?로|으로\s*인해)\s*(?=(?:{DATE}\s*(?:자로|부로|에)?\s*)?(?:회사(?:를)?\s*)?{EXIT})')
BARE_DAY = re.compile(rf'{DAY}[.!]?')

TRANSFER = re.compile(
    rf'{START}(?:퇴사\s*전에?\s+)?(?:(?P<first_day>{DATE})\s*(?:에|자로)?\s+)?'
    rf'(?P<recipient>[^,.!?;\n:\d]{{2,45}}?)(?:에게|한테|께)\s+'
    rf'(?:(?P<second_day>{DATE})\s*(?:에|자로)?\s+)?'
    r'(?P<detail>[^.!?;\n]{2,650}?)(?:을|를)?\s+(?:넘길|넘겨줄|넘겨주|넘기|인계하|전달하|이어받도록)')
TRANSFER_DAY = re.compile(rf'{DAY}\s*(?:에|자로)?\s*(?:업무\s*)?(?:인계|인수인계)(?:할|하|를)')
TRANSFER_DAY_LABEL = re.compile(rf'(?:인계일|인수인계일|인계하는\s*날)(?:은|는|이)?\s+{DAY}')
LOCATION = re.compile(
    r'(?:자료|파일|문서)(?:는|은|가|를|을)(?:\s*지금)?\s+(?P<location>[^,.!?;\n]{2,100}?)'
    r'(?:에다가|에)\s*(?:있|올려|올렸|보관|저장|넣어|넣었|두었|뒀)')
PROGRESS = re.compile(
    r'(?<!\w)(?:현재|지금|아직)(?:는|은|도)?\s+(?P<progress>[^,.!?;\n]{0,100}?'
    r'(?:진행\s*중|검토\s*중|완료|미완료|대기\s*중))(?=\s*(?:이에요|예요|입니다|이야|이고|됐|[,.!?;]|$))')
NEXT = re.compile(rf'{START}(?:다음에는|남은\s*일은|후속으로)\s+(?P<next>[^.!?;\n]{{2,160}})')


def _unique(text: str, patterns: tuple[re.Pattern, ...], key: str) -> str:
    candidates = {match[key].strip() for pattern in patterns for match in pattern.finditer(text) if match[key]}
    return candidates.pop() if len(candidates) == 1 else ''


def _day(text: str, patterns: tuple[re.Pattern, ...], as_of) -> str:
    days = {day for pattern in patterns for match in pattern.finditer(text) for day in date_mentions(match['day'], as_of)}
    return next(iter(days)).isoformat() if len(days) == 1 else ''


def declared_person(text: str) -> dict[str, str]:
    text = unicodedata.normalize('NFKC', text)
    name = _unique(text, (PERSON_AT_UNIT, PERSON), 'name')
    return dict(name='' if re.fullmatch(DEPT, name) else name,
                department=_unique(text, (PERSON_AT_UNIT, DEPARTMENT), 'department'),
                role=_unique(text, (PERSON_AT_UNIT,), 'role'))


def resignation(text: str, as_of) -> dict[str, str]:
    text = unicodedata.normalize('NFKC', text)
    day = _day(text, (EXIT_DAY, EXIT_DAY_LABEL), as_of)
    if not day and BARE_DAY.fullmatch(text.strip()):
        day = _day(text.strip(), (BARE_DAY,), as_of)
    return dict(**declared_person(text), day=day, reason=_unique(text, (REASON, COMMON_REASON), 'reason'))


def handover(text: str, as_of) -> dict[str, str]:
    text = unicodedata.normalize('NFKC', text)
    matches = list(TRANSFER.finditer(text))
    days = {day for pattern in (TRANSFER_DAY, TRANSFER_DAY_LABEL) for match in pattern.finditer(text)
            for day in date_mentions(match['day'], as_of)}
    for match in matches:
        for group in ('first_day', 'second_day'):
            if match[group]:
                days.update(date_mentions(match[group], as_of))
    recipients = {match['recipient'].strip() for match in matches}
    details = list(dict.fromkeys(match['detail'].strip() for match in matches)) if len(recipients) <= 1 else []
    for pattern, key, label in ((PROGRESS, 'progress', '진행 상태'), (NEXT, 'next', '다음 할 일')):
        if value := _unique(text, (pattern,), key):
            details.append(f'{label}: {value}')
    return dict(day=next(iter(days)).isoformat() if len(days) == 1 else '',
                recipient=next(iter(recipients)) if len(recipients) == 1 else '',
                detail='\n'.join(details), location=_unique(text, (LOCATION,), 'location'))
