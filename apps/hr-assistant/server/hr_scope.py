"""Conservative, code-only scope screening for employee chat."""
from dataclasses import dataclass
import re
import unicodedata


HR_TOPIC = re.compile(
    r'인사|연차|연가|휴가|병가|휴직|복직|공가|경조|근태|출퇴근|출근|퇴근|지각|조퇴|결근|'
    r'근무|근로|시간외|급여|월급|임금|연봉|수당|명세서|퇴직|퇴사|사직|입사|'
    r'채용|면접|지원자|전형|재직|증명서|보직|발령|출장|복지|복리후생|학자금|'
    r'4대\s*보험|연말정산|원천징수|교육|평가|결재|신청\s*상태|업무\s*문의'
)

# These phrases have a concrete subject outside the assistant's remit.
# Unrecognized requests stay on the normal path, including contextual follow-ups.
OUTSIDE_TOPIC = re.compile(
    r'날씨(?:가|는|도|를|\s|$)|기온\s*예보|코스피|코스닥|나스닥|'
    r'주가\s*(?:전망|예측|시세)|주식\s*(?:추천|매수|투자)|비트코인\s*(?:시세|가격|전망)|'
    r'환율\s*(?:전망|예측)|스포츠\s*경기|프로야구|프리미어리그|월드컵|야구\s*경기|'
    r'맛집(?:도|을|\s|$)|레시피|(?:여행|관광)\s*(?:코스|명소|일정)|렌터카\s*가격|'
    r'영화\s*(?:추천|한\s*편)|웹툰\s*추천|드라마\s*추천|그림\s*그려|'
    r'(?<![가-힣])시를\s*(?:써|지어)|소설\s*써|퀴즈\s*내|'
    r'공유기\s*(?:설정|초기화)|그래픽카드\s*추천|스마트폰\s*추천|'
    r'법인\s*카드\s*(?:를\s*)?(?:분실|한도)|거래처\s*대금|세금\s*계산서\s*발행|'
    r'장비\s*구매\s*발주|회의실\s*예약|프린터\s*(?:고장|설치)|상품\s*홍보\s*문구'
)

BOUNDARY = re.compile(
    r'(?<=[?!？！])\s*(?=[^\s?!？！])|(?<=[.。])\s+|[;；\n]+\s*|[,，](?!\d)\s*|'
    r'\s+(?:그리고|그런데|아울러)\s+'
)
REQUEST_CONNECTOR = re.compile(r'(알려|보여|말해|추천해)\s*주고\s+(?:그리고\s+)?')
LEADING_CONNECTOR = re.compile(r'^(?:그리고|그런데|아울러)\s+')
GREETING_FRAGMENT = re.compile(r'(?:안녕(?:하세요)?|반갑습니다|hello|hi)[.!?~。？！ ]*')
DEPENDENT_FRAGMENT = re.compile(
    r'(?:때문(?:에|이라서|인데)|(?:으)?니|(?:으)면|(?:으)?므로|인데|는데|은데|아서|어서|해서)$'
)


@dataclass(frozen=True)
class Scope:
    outside: bool = False
    hr_question: str | None = None


def screen(question: str) -> Scope:
    # Preserve original retained text, including capitalization, values and punctuation.
    pieces = [LEADING_CONNECTOR.sub('', part.strip()) for part in BOUNDARY.split(
        REQUEST_CONNECTOR.sub(r'\1줘; ', question).strip()) if part.strip()]
    if not pieces:
        return Scope()
    normalized = [unicodedata.normalize('NFKC', part).lower() for part in pieces]
    has_hr = [bool(HR_TOPIC.search(part)) for part in normalized]
    outside = [
        not hr and bool(OUTSIDE_TOPIC.search(part)) and not DEPENDENT_FRAGMENT.search(part)
        for hr, part in zip(has_hr, normalized)
    ]
    if any(outside) and all(marked or GREETING_FRAGMENT.fullmatch(part) for marked, part in zip(outside, normalized)):
        return Scope(outside=True)
    if any(outside) and any(has_hr):
        # Keep unclassified fragments for HR context, such as dates or follow-up values.
        retained = ' 그리고 '.join(part for part, remove in zip(pieces, outside) if not remove)
        if 2 <= len(retained) <= 500:
            return Scope(hr_question=retained)
    return Scope()


def employee_question(question: str) -> str:
    return screen(question).hr_question or question
