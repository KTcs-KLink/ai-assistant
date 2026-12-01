"""Classify exit preparation, document drafting, and regulation questions."""

from dataclasses import dataclass
import re
from typing import Literal

from .hr_preflight import normalize


Task = Literal['plan', 'handover', 'resignation', 'exit_mail']
Choice = Literal['plan', 'handover', 'resignation', 'exit_mail', 'rules']
Kind = Literal['plan', 'handover', 'resignation', 'exit_mail', 'rules', 'records', 'ambiguous']
TASKS = ('plan', 'handover', 'resignation', 'exit_mail')
EXIT = re.compile(r'퇴\s*사|퇴\s*직|사\s*직|(?:회사|직장)\s*(?:를|을)?\s*그만두|(?:회사|직장)\s*(?:를|을)?\s*그만둘')
HANDOVER = re.compile(
    r'인수\s*인[계개](?:\s*(?:서|문서|양식|자료))?|(?:업무\s*)?인계\s*(?:[·ㆍ/]\s*인수\s*)?(?:서|문서|양식|자료|노트)'
    r'|업무\s*인계|(?:후임(?:자)?|인수자)(?:에게|한테).{0,12}(?:넘길|넘겨줄|인계할).{0,8}(?:업무|일|내용)'
)
RESIGNATION = re.compile(r'사직\s*(?:신청서|원|서|문서|의사)|(?:퇴사|퇴직)\s*(?:신청\s*서|신청\s*초안|서|원)')
CHECKLIST = re.compile(
    r'체크\s*리스트|체크\s*목록|준비\s*(?:물|목록|항목|사항|계획)|(?:할|해야\s*(?:할|하는))\s*(?:일|것|업무)'
    r'|뭘\s*(?:먼저|미리|준비|정리|챙)|뭐\s*(?:부터|먼저|해야|챙겨)|챙(?:겨|길|기)|빠뜨리'
    r'|마무리\s*(?:할|해야|순서)|어떤\s*것부터|해야\s*(?:해\s*\?|해요|돼요?|할까요)'
)
WRITE_END = (
    r'줘(?:요)?|주(?:라|세요|십시오|실래요?|실\s*수\s*있(?:나요|어요|을까요)|시겠(?:어요|습니까)|셨으면\s*해요)'
    r'|줄(?:래(?:요)?|\s*수\s*있(?:어(?:요)?|니|을까(?:요)?))|봐(?:요)?|달라'
)
WRITE_REQUEST = re.compile(
    rf'(?:작성|기안|정리|기입|생성|준비|완성)\s*(?:좀\s*)?(?:해\s*(?:{WRITE_END}|주시길\s*부탁드립니다)'
    r'|하고\s*싶(?:어요|어|습니다)?|(?:을|를)?\s*부탁(?:드립니다|합니다|해(?:요)?)?|(?:하는\s*거\s*)?도와\s*(?:줘|주세요))'
    rf'|(?:써|만들어|적어|채워|넣어|남겨|뽑아)\s*(?:{WRITE_END})'
    r'|(?:쓰|만들)고\s*싶(?:어요|어|습니다)?|초안\s*(?:을|를|이)?\s*(?:좀\s*)?(?:부탁(?:드립니다|합니다|해(?:요)?)?|필요(?:해요?|합니다))'
)
RULE_REQUEST = re.compile(
    r'규정(?!\s*(?:폴더|파일|문서함|자료실))|조문|원문|법적|법령|취업규칙|기준|요건|의무|절차|기한'
    r'|필수\s*(?:내용|사항|항목|서류)|(?:작성|제출|인계|반납)(?:하는|할\s*때|해야\s*하는)?\s*(?:방법|법(?!정)|요령|조건)'
    r'|(?:꼭|반드시).{0,24}(?:해야|내야|써야|필요)|(?:안\s*(?:내|써|해|하)|(?:내|쓰|하)지\s*않).{0,10}(?:돼|도|되)'
    r'|(?:언제|며칠|몇\s*일|누구(?:에게|한테)|어디)(?:까지|에|로|서)?\s*(?:제출|반납|내|써|해야|해야\s*되)'
    r'|(?:내야|써야|해야)\s*(?:하나요|하나\?|하는지|되는지)|(?:제출|반납)\s*(?:은|는).{0,18}(?:어디|언제|누구|어떻게)'
    r'|회사(?:가|에서|의)\s*(?:공식으로\s*)?(?:정한|정했|요구하는)|공식\s*(?:서식|양식).{0,12}(?:원본|어디)'
    r'|(?:어떤|무슨)\s*서류.{0,8}(?:제출|필요)|(?:제출|필요)\s*(?:할|한)\s*서류|구비\s*서류|서류가\s*(?:뭐|무엇|어떤)'
    r'|(?:서식|양식).{0,9}(?:어디서|구하는\s*방법)|(?:각각|둘)의?\s*차이|(?:같|다르)나요|어떻게\s*달라'
    r'|(?:미리|언제까지).{0,15}(?:알려야|말해야|통보해야|제출해야|내야|반납해야|끝내야)'
    r'|누가\s*(?:결재|승인)|(?:쓰는|만드는|보내는)\s*(?:방법|법|요령)|어떻게\s*(?:작성하|써야|인계하|보내)'
    r'|(?:승인|결재)(?:\s*(?:까지|도|을|를))?\s*(?:받아야|필요한가|필요해요)'
    r'|(?:누구|어디|어느\s*(?:부서|직책))(?:를|을)?\s*(?:거쳐|거치|경유)'
)
RECORD_OR_WRITE = re.compile(
    r'(?:제출|접수|상신|승인|취소|반납\s*(?:신청|등록|예약)|계정\s*(?:회수|삭제)|권한\s*(?:회수|해제))(?:\s*(?:을|를))?\s*'
    r'(?:좀\s*)?(?:해\s*(?:줘|주세요|주시겠어요)|해|부탁(?:드립니다)?)(?=[\s.!?,]|$)'
    r'|(?:결재|인사팀|회사)\s*(?:에|로|으로)?\s*(?:올려|보내)\s*(?:줘|주세요)'
    r'|(?:결재|처리|접수|승인|확정|입금)(?:\s*(?:가|이|은|는|이력|상태|현황|여부))?\s*(?:됐|되었|된\s*건지|완료됐|확인|조회|보여)'
    r'|(?:진행|처리|접수|신청|결재)\s*(?:상태|현황|이력|내역|결과)|(?:내|제|본인)\s*(?:퇴사일|퇴직일)(?:이|은|는)?\s*(?:언제|조회|확인|알려|보여)'
    r'|(?:퇴사자|퇴직자).{0,8}(?:명단|목록).{0,8}(?:보여|조회|알려)'
)
DECLINES_DRAFT = re.compile(r'(?:작성|초안|정리|준비|만들기).{0,6}(?:하지\s*마|하지\s*말|필요\s*없|말고)')
OTHER_CALCULATION = re.compile(r'연차|연가|휴가|수당|급여|퇴직금')
DATA_LABEL = re.compile(r'^(?:희망\s*)?(?:퇴사일|퇴직일|마지막\s*근무일|인계일|성명|소속|사유|문서\s*위치|다음\s*할\s*일)\s*[:=：]')
FORM_COMMAND = re.compile(r'(?:작성|기안)\s*[.!]*$')
DOCUMENT_REQUEST = re.compile(r'(?:문서|서류|글|서식|양식|초안).{0,8}(?:필요|부탁)')
RESIGNATION_CONTEXT = re.compile(r'(?:회사|인사팀)(?:에|에게)?\s*(?:낼|제출할|제출하는|전달할|제출용|알릴)|'
                                 r'(?:퇴사|퇴직|사직)\s*(?:의사|뜻|사유)|그만두(?:겠|려|는다는)')
HANDOVER_CONTEXT = re.compile(r'(?:후임|담당자|인수자|업무|자료|파일|보고서|기록)[^.!?]{0,58}(?:넘겨|넘길|넘기|인계|이어받|물려주)')
MAIL_DETAILS = re.compile(r'(?:^|[\s.!?])(?:(?:안내\s*)?내용|메모|키워드)\s*[:：]\s*')
MAIL_COMMAND = re.compile(
    rf'(?:이\s*)?메일\s*(?:을|를|로|에)?\s*(?:(?:본문|내용|초안|문구)\s*(?:을|를)?\s*)?(?:좀\s*)?'
    rf'(?:(?:작성|정리|준비|발송|안내|전달|공지)\s*(?:해\s*(?:{WRITE_END})|부탁(?:해요?|드립니다)?|하고\s*싶(?:어|어요))'
    rf'|(?:써|만들어|보내|알려|담아|적어|전해|미리\s*보여)\s*(?:{WRITE_END})'
    r'|미리\s*보기|부탁(?:해요?|드립니다)?|(?:작성|발송)\s*(?=[.!?]|$))'
)
MAIL_WITH_DETAILS = re.compile(
    rf'(?:이\s*)?메일\s*(?:로|에)\s+(?P<inline_details>[^!?]{{3,1200}}?)\s+'
    rf'(?:알려|전해|담아|적어|안내해|전달해|공지해)\s*(?:{WRITE_END})'
)
MAIL_CONTEXT = re.compile(r'반납|인수\s*인계|업무\s*인계|퇴사|퇴직|사직')
MAIL_POLICY = re.compile(r'(?:규정|조문|법령|법적\s*기준|원문)(?:을|를)?\s*(?:좀\s*)?(?:이?메일|찾아|알려|설명)')
EXPLICIT_RULE_LOOKUP = re.compile(r'(?:규정|절차|원문|제출\s*(?:방법|기한))[^.!?]{0,18}(?:알려|찾아|설명|궁금|어떻게)')
BREAK = re.compile(
    r'(?<!\S)(?:그리고|그\s*다음(?:에)?|이어서|아울러)\s+'
    r'|(?P<joined>알려\s*주|보여\s*주|만들어\s*주|써\s*주|작성하|설명하|확인하|정리하)고\s*[,;]?\s+'
)
SENTENCE = re.compile(r'[.!?？。]\s+')
DEPENDENT = re.compile(r'^(?:그(?:걸|대로)|그\s*(?:규정|내용|기준|결과)|위\s*(?:규정|내용)|그에\s*맞춰)')
FOLLOWUP_RULE = re.compile(r'^(?:제출|서류|인계|작성)(?:\s*[은는이가])?')
FORM_TOPICS = {'handover': '업무 인수인계서', 'resignation': '사직원'}


@dataclass(frozen=True)
class Intent:
    kind: Kind
    topic: Task
    choices: tuple[Choice, ...] = ()


def mail_command(text: str) -> re.Match | None:
    return MAIL_COMMAND.search(text) or MAIL_WITH_DETAILS.search(text)


def classify(question: str) -> Intent | None:
    text = normalize(question)
    if not text or DATA_LABEL.match(text):
        return None

    writing = WRITE_REQUEST.search(text)
    detail_label = MAIL_DETAILS.search(text)
    mail_request = text[:detail_label.start()] if detail_label else text
    if (mail_command(mail_request) and MAIL_CONTEXT.search(mail_request)
            and not MAIL_POLICY.search(mail_request) and not DECLINES_DRAFT.search(mail_request)):
        return Intent('exit_mail', 'exit_mail')
    directive = text[:writing.end()] if writing else text
    forms = [(match.start(), topic) for pattern, topic in ((HANDOVER, 'handover'), (RESIGNATION, 'resignation'))
             for match in pattern.finditer(directive)]
    draft_requested = bool(writing or DOCUMENT_REQUEST.search(directive))
    candidates = tuple(dict.fromkeys(topic for _, topic in sorted(forms)))
    if not candidates and draft_requested:
        if HANDOVER_CONTEXT.search(directive):
            candidates = ('handover',)
        if EXIT.search(directive) and RESIGNATION_CONTEXT.search(directive):
            candidates += ('resignation',)
    topic = candidates[-1] if candidates else 'plan'
    if not candidates and not EXIT.search(text):
        return None
    if (RULE_REQUEST.search(directive) and (not draft_requested or EXPLICIT_RULE_LOOKUP.search(directive))) or (
        DECLINES_DRAFT.search(directive) and re.search(r'알려|설명|보여', directive)
    ):
        return Intent('rules', topic)
    if RECORD_OR_WRITE.search(directive) or (
        writing and re.match(r'\s*(?:[,.]\s*)?(?:하고|해서|한\s*뒤|바로|그대로)?\s*(?:인사팀에\s*)?(?:제출|접수|상신|승인)', text[writing.end():])
        and RECORD_OR_WRITE.search(text[writing.end():])
    ):
        return Intent('records', topic)
    if candidates and (draft_requested or FORM_COMMAND.search(directive)) and not DECLINES_DRAFT.search(directive):
        if len(candidates) > 1 and not re.search(r'말고|대신', directive):
            return Intent('ambiguous', topic, candidates)
        return Intent(topic, topic)
    if EXIT.search(text) and CHECKLIST.search(directive) and not DECLINES_DRAFT.search(directive):
        return Intent('plan', 'plan')
    if not forms and OTHER_CALCULATION.search(text):
        return None
    if draft_requested and not candidates and not DECLINES_DRAFT.search(directive):
        return Intent('ambiguous', 'plan', ('resignation', 'handover', 'exit_mail'))
    return Intent('ambiguous', topic)


def independent_requests(question: str) -> tuple[tuple[str, Intent], ...]:
    """Identify two complete requests without cutting field values at commas."""
    for boundary in (*BREAK.finditer(question), *SENTENCE.finditer(question)):
        lead = question[:boundary.start()].strip()
        tail = question[boundary.end():].strip()
        if not lead or not tail or DEPENDENT.match(tail):
            continue
        if 'joined' in boundary.re.groupindex and (verb := boundary['joined']):
            command = verb[:-1] + '해줘' if verb.endswith('하') else verb + '세요'
            lead += ' ' + command
        first, second = classify(lead), classify(tail)
        if first and first.topic in FORM_TOPICS and not second and FOLLOWUP_RULE.match(tail) and RULE_REQUEST.search(tail):
            tail = FORM_TOPICS[first.topic] + ' ' + tail
            second = Intent('rules', first.topic)
        if (first and second and first.kind in (*TASKS, 'rules') and second.kind in (*TASKS, 'rules')
                and (first.kind in TASKS or second.kind in TASKS)):
            return ((lead, first), (tail, second))
    return ()
