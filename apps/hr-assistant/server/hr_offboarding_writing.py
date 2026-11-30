"""Turn supplied offboarding notes into Korean sentences without adding facts."""

import re


COMPLETE = re.compile(r'(?:습니다|합니다|드립니다|입니다|됩니다|세요|시오|해요|돼요|이다|한다|된다|했다|하다|있다|없다)[.!?。]?\s*$')
SPLIT_NOTES = re.compile(r'\r?\n+|\s+/\s+|;\s*')
REASON_PHRASES = {
    '개인사정': '개인적인 사정',
    '개인적인사정': '개인적인 사정',
    '일신상의사유': '일신상의 사유',
    '건강상사유': '건강상의 사유',
    '건강상의사유': '건강상의 사유',
}
HANDOVER_LABELS = {
    '담당업무': '인계할 업무', '인계내용': '인계할 업무',
    '진행상태': '현재 진행 상태', '다음할일': '다음에 진행할 일',
    '남은작업': '남은 작업', '미결사항': '남은 작업', '주의사항': '유의 사항',
    '문서위치': '자료 위치', '자료위치': '자료 위치',
}
NOTICE_LABELS = {
    '기한': '기한', '반납기한': '반납 기한', '인계기한': '인계 기한', '제출기한': '제출 기한',
    '기준일': '기준일', '일정': '일정', '지급일': '지급일', '정산일': '정산일', '정산일정': '정산 일정',
    '장소': '장소', '반납장소': '반납 장소', '인계장소': '인계 장소', '제출처': '제출처',
    '반납물품': '반납할 물품', '반납품목': '반납할 물품', '제출서류': '제출할 서류',
    '필요서류': '준비할 서류', '문의처': '문의처', '담당자': '담당자', '제출방법': '제출 방법',
}
ITEM = r'(?:노트북|전원\s*어댑터|어댑터|충전기|출입증|사원증|보안\s*카드|모니터|키보드|마우스|태블릿|업무용\s*휴대폰|법인\s*카드)'
ITEMS = re.compile(rf'{ITEM}(?:(?:\s*(?:[·,]|및|과|와|이랑|랑|하고)\s*|\s+){ITEM})*')
DATE_NOTE = re.compile(r'(?:(?:20\d{2}[-./])?\d{1,2}[-./]\d{1,2}|\d{1,2}월\s*\d{1,2}일|[월화수목금토일]요일|오늘|내일|모레)'
                       r'(?:\s*(?:오전|오후)?\s*\d{1,2}(?:시(?:\s*\d{1,2}분)?|:\d{2}))?(?:\s*까지)?')
PLACE_NOTE = re.compile(r'[\w\- ]{0,48}(?:데스크|사무실|창구|안내실|보안실|회의실)')
ASSET_NOTE = re.compile(rf'({ITEMS.pattern})\s+({DATE_NOTE.pattern})\s+({PLACE_NOTE.pattern})')


def _compact(text: str) -> str:
    return re.sub(r'\s+', '', text)


def _known_labels(labels: dict[str, str]) -> str:
    return '|'.join(r'[ \t]*'.join(map(re.escape, key)) for key in sorted(labels, key=lambda key: (-len(key), key)))


def normalize_labels(text: str, labels: dict[str, str]) -> str:
    """Accept memo lines like '인계일 12월 16일' along with explicit labels."""
    known = _known_labels(labels)
    separators = re.compile(rf'\s+/\s+(?=(?:{known})(?:\s+|[:=：]))')
    text = separators.sub('; ', text)
    explicit = rf'(?:{known})(?:[ \t]*[:=：]|(?:은|는)[ \t]+)'
    start = re.compile(rf'(^|[,.!?;\n][ \t]*)(?!{explicit})({known})[ \t]+(?=[^\s:=：])')
    return start.sub(r'\1\2: ', text)


def _notes(text: str) -> list[str]:
    return [line for piece in SPLIT_NOTES.split(text)
            if (line := re.sub(r'^(?:[-*•]|\d+[.)])\s+', '', piece.strip()))]


def _labeled_notes(text: str, labels: dict[str, str]) -> list[str]:
    text = normalize_labels(text.replace('：', ':'), labels)
    return _notes(re.sub(rf',\s*(?=(?:{_known_labels(labels)})\s*:)', '\n', text))


def _topic(topic: str, value: str) -> str:
    if COMPLETE.search(value) or not value.rstrip('. '):
        return value
    last = ord(topic[-1]) - 0xAC00
    particle = '은' if 0 <= last <= 11171 and last % 28 else '는'
    return f'{topic}{particle} {value.rstrip(". ")}입니다.'


def _label(line: str, labels: dict[str, str]) -> tuple[str, str]:
    label, separator, value = line.partition(':')
    if separator and (key := _compact(label.strip())) in labels and value.strip():
        return labels[key], value.strip()
    return '', line


def resignation(text: str) -> str:
    text = text.strip()
    if not text or COMPLETE.search(text):
        return text
    key = _compact(text.rstrip('. '))
    if key in REASON_PHRASES:
        reason = REASON_PHRASES[key]
        return f'{reason}{"로" if reason.endswith("유") else "으로"} 사직을 신청합니다.'
    if key == '이직':
        return '이직을 사유로 사직을 신청합니다.'
    return _topic('사직 사유', text)


def handover(text: str) -> str:
    drafted = []
    for line in _labeled_notes(text, HANDOVER_LABELS):
        label, value = _label(line, HANDOVER_LABELS)
        if not label and re.fullmatch(r'(?:(?:검토|진행|작성|처리)\s*중|(?:\w+\s+)*(?:완료|미완료|확인\s*대기))', value):
            label = '현재 진행 상태'
        drafted.append(_topic(label or '인계할 내용', value))
    return '\n'.join(drafted)


def notice(topic: str, text: str) -> str:
    lines = _labeled_notes(text, NOTICE_LABELS)
    if topic == 'assets' and len(lines) == 1 and (asset := ASSET_NOTE.fullmatch(lines[0])):
        lines = list(asset.groups())
    drafted = []
    for line in lines:
        label, value = _label(line, NOTICE_LABELS)
        if not label and topic == 'assets':
            if ITEMS.fullmatch(value):
                label = '반납할 물품'
                value = '·'.join(re.findall(ITEM, value))
            elif PLACE_NOTE.fullmatch(value):
                label = '반납 장소'
        if not label and DATE_NOTE.fullmatch(value):
            label = '기한' if value.endswith('까지') else '일정'
        if label in {'기한', '장소', '일정'}:
            prefix = {'assets': '반납 ', 'handover': '인계 ', 'settlement': '정산 '}.get(topic, '')
            label = prefix + label
        if label.endswith('기한'):
            value = re.sub(r'\s*까지$', '', value).strip()
        drafted.append(_topic(label or '안내 사항', value))
    return '\n'.join(drafted)
