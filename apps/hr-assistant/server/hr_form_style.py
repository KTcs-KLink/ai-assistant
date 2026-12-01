"""Rewrite supplied form prose while keeping dates, identities and amounts intact."""

import re

from . import hr_work_media as media


FORMAL = re.compile(r'(?:습니다|합니다|됩니다|입니다|드립니다|바랍니다|십시오|주세요)[.!?。]?$')
ENDINGS = (
    (r'(?:해야\s*됨|해야\s*함|해야\s*해(?:요)?|해야\s*한다)', '해야 합니다'),
    (r'(?:하지\s*않음|하지\s*않아(?:요)?|하지\s*않는다)', '하지 않습니다'),
    (r'(?:하기로\s*했음|하기로\s*했어요?|하기로\s*함)', '하기로 했습니다'),
    (r'(?:할\s*예정임|할\s*예정이야|할\s*예정이에요|할\s*예정|하려고\s*해(?:요)?)', '할 예정입니다'),
    (r'(?:했음|했어요?|하였다|했다)', '했습니다'),
    (r'(?:하였음|하였습니다)', '했습니다'),
    (r'(?:되어\s*있음|돼\s*있음)', '되어 있습니다'),
    (r'(?:진행|검토|수정|대기|작성|논의)\s*중', None),
    (r'(?:해요|한다)', '합니다'),
    (r'(?:있음|있어요|있다)', '있습니다'),
    (r'(?:없음|없어요|없다)', '없습니다'),
    (r'(?:이에요|이야|이다)', '입니다'),
)
VERB_REQUEST = re.compile(r'(.+?)\s+(검토|공유|확인|회신|제출|전달|협조|제공|승인|지원)\s*(?:부탁(?:해요?)?|요청)?$')
MEMO_VERB = re.compile(r'(검토|공유|확인|접수|회신|제출|전달|협조|제공|승인|지원|진행|점검|작성|정리|배포|참석|포함|결정)\s*함$')
COMPLETED = re.compile(r'(.+?)\s+완료$')
REQUEST_FIELDS = {'request', 'help', 'deliverable'}
PROSE_TEXT_FIELDS = {'purpose', 'leave_request'}
REPORT_LABELS = {
    'minutes': ('주요 논의', '결정 사항', '후속 업무'),
    'meeting_report': ('검토 내용', '회의 결과', '후속 조치'),
    'work_report': ('업무 내용', '확정 사항', '후속 업무'),
}
IGNORABLE_LABEL_SUFFIX = re.compile(r'\s*\([^)]*\)')
COMPILED_ENDINGS = tuple((re.compile(pattern + r'$'), ending) for pattern, ending in ENDINGS)


def _particle(word: str, pair: tuple[str, str]) -> str:
    last = ord(word[-1]) - 0xAC00
    return pair[0] if 0 <= last <= 11171 and last % 28 else pair[1]


def sentence(text: str, heading: str, *, request=False) -> str:
    text = text.strip().rstrip('.。 ')
    if not text:
        return ''
    if text.endswith(('?', '？', '!', '！')):
        return text
    if FORMAL.search(text):
        return text + '.'
    if match := MEMO_VERB.search(text):
        return text[:match.start()] + match[1] + '합니다.'
    if match := COMPLETED.fullmatch(text):
        action = match[1]
        return action + _particle(action, ('을', '를')) + ' 완료했습니다.'
    for pattern, ending in COMPILED_ENDINGS:
        if match := pattern.search(text):
            if ending is None:
                return text + '입니다.'
            return text[:match.start()] + ending + '.'
    if request and (match := VERB_REQUEST.fullmatch(text)):
        item, action = match.groups()
        if not item.endswith(('을', '를')):
            item += _particle(item, ('을', '를'))
        return f'{item} {action}해 주시기 바랍니다.'
    label = IGNORABLE_LABEL_SUFFIX.sub('', heading).strip() or '기재 내용'
    topic = label + _particle(label, ('은', '는'))
    return text + '입니다.' if text.startswith(topic + ' ') else f'{topic} {text}입니다.'


def rewrite(fields: list[dict], values: dict[str, str]) -> dict[str, str]:
    result = dict(values)
    for field in fields:
        key = field['key']
        value = result.get(key, '')
        if not value or key == 'transcript' or (field['kind'] != 'multiline' and key not in PROSE_TEXT_FIELDS):
            continue
        lines = re.split(r'\n+|(?<=[.!?。])\s+|\s+/\s+', value)
        written = '\n'.join(sentence(line, field['label'], request=key in REQUEST_FIELDS) for line in lines if line.strip())
        if written and len(written) <= field['max_length']:
            result[key] = written
    return result


def report_sections(template: str, transcript: str) -> list[dict]:
    if template not in REPORT_LABELS or not transcript:
        return []
    grouped = media.classify_lines(media.source_lines(transcript, limit=None), limit=None)
    return [dict(title=label, lines=[sentence(line.lstrip('-• '), label) for line in group])
            for label, group in zip(REPORT_LABELS[template], grouped.values()) if group]
