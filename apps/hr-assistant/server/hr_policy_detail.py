"""Route questions about operational settings and check for relevant regulation text."""
import re

from .hr_preflight import normalize


# Each entry separates question wording from terms required in an approved source.
DETAILS = (
    (
        (r'연차|연가|휴가', r'결재|승인|상신', r'알림|알람|독촉|리마인드',
         r'주기|간격|몇\s*(?:시간|분|일)|언제|얼마나\s*자주'),
        (r'연차|연가|휴가', r'결재|승인|상신', r'알림|알람|독촉|리마인드'),
        '연차 결재 알림 주기',
    ),
    (
        (r'퇴사|퇴직|사직', r'메일함|이메일|전자우편|메일\s*계정',
         r'삭제|보관|보존|폐기|유지', r'며칠|언제|기간|만료|기한|얼마나'),
        (r'퇴사|퇴직|사직|면직', r'메일함|이메일|전자우편|메일\s*계정',
         r'삭제|보관|보존|폐기|유지'),
        '퇴사 후 사내 메일함의 삭제 시점이나 보관 기간',
    ),
    (
        (r'모바일|앱|gps|위치\s*인증', r'출근|출퇴근|근태',
         r'반경|거리|미터|위치\s*(?:기준|범위)|허용\s*범위'),
        (r'출근|출퇴근|근태', r'모바일|앱|gps|위치',
         r'반경|거리|미터|위치\s*(?:기준|범위)|허용\s*범위'),
        '모바일 출근 인정 거리나 위치 반경',
    ),
)


def requested(question):
    text = normalize(question).casefold()
    return next(((evidence, label) for intent, evidence, label in DETAILS
                 if all(re.search(term, text) for term in intent)), None)


def has_relevant_text(detail, sources):
    terms, _ = detail
    return any(all(re.search(term, (row['section'] + '\n' + row['text']).casefold())
                   for term in terms) for row in sources)
