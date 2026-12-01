"""COMMON intent boundaries and source-preserving document helpers."""
import re


FORM_KEYS = frozenset({'employment_cert', 'career_cert', 'income_cert',
                       'minutes', 'meeting_report', 'work_report'})
SUBJECT = re.compile(r'증명서|원천\s*징수|회의\s*록|(?:회의|업무)?\s*결과\s*보고서')
POLICY = re.compile(
    r'규정|절차|기준|요건|조건|필요\s*서류|필수\s*항목|보관\s*기간|수수료'
    r'|(?:신청|발급|작성)\s*(?:방법|대상|가능|하려면)|어떻게\s*(?:신청|발급|작성)')
DECLINED = re.compile(r'(?:신청|발급|작성|제출).{0,5}(?:하지\s*마|하지\s*말|말고|안\s*해)')
REQUEST = re.compile(r'신청|발급\s*해|떼\s*(?:줘|주세)|작성|만들|정리|초안')
FIELD_INPUT = re.compile(
    r'^(?:회의\s*제목|보고\s*제목|제목|회의명|대상일|날짜|일자|회의일|회의\s*날짜|참석자|참석\s*인원'
    r'|전사문|회의\s*전사문|회의\s*내용|보고\s*내용|내용|용도|목적|제출처|제출\s*기관|시작일|종료일|귀속\s*연도|연도)'
    r'\s*(?:[:=：]|은|는)')


def policy_question(text):
    # A pasted transcript may contain policy words. Inspect the request line only.
    header = text.split('\n', 1)[0]
    return not FIELD_INPUT.match(header.strip()) and bool(SUBJECT.search(header) and POLICY.search(header))


def declined(text):
    return bool(SUBJECT.search(text) and DECLINED.search(text.split('\n', 1)[0]))


def task(text):
    header = text.split('\n', 1)[0]
    if SUBJECT.search(header) and re.search(r'상태|이력|진행|현황|신청\s*내역', header):
        return 'statuses'
    if not REQUEST.search(header):
        return None
    for key, pattern in (
        ('employment_cert', r'재직\s*증명서'), ('career_cert', r'경력\s*증명서'),
        ('income_cert', r'소득\s*(?:금액\s*)?증명|원천\s*징수'),
        ('meeting_report', r'(?:(?:회의|업무)\s*)?결과\s*보고서'),
        ('minutes', r'회의\s*록'),
    ):
        if re.search(pattern, header):
            # Other domains keep their own result-report routes.
            if key == 'meeting_report' and re.search(r'교육|출장|채용|평가', header):
                return None
            return key
    if re.search(r'증명서', header):
        return 'certificates'
    return None


def report_metadata(text, purpose, as_of):
    from dataclasses import asdict
    from . import hr_form_fill, hr_work_catalog

    fields = [asdict(row) for row in hr_work_catalog.FORMS[purpose].fields
              if row.key in {'subject', 'day', 'participants'}]
    found, _ = hr_form_fill.label_values(text, fields, hr_form_fill.field_labels(fields))
    return {field['key']: value for field in fields
            if field['key'] in found
            and (value := hr_form_fill.normalize_field(field, found[field['key']], as_of))}


def report_note(grouped):
    """Keep whole quoted lines; make any shortened projection visible in the file."""
    from .hr_work_media import REPORT_GROUPS

    sections = []
    for key, label in REPORT_GROUPS.items():
        lines = grouped[key]
        sections.append(label + '\n' + ('\n'.join('- ' + line for line in lines)
                                        if lines else '- 전사문에서 미확인'))
    note = '\n\n'.join(sections)
    if len(note) <= 1600:
        return note
    warning = '\n\n[작성 결과 일부 표시 · 전체 내용은 회의 전사문에서 확인해 주세요.]'
    kept = []
    for line in note.splitlines():
        if len('\n'.join([*kept, line])) + len(warning) > 1600:
            break
        kept.append(line)
    return '\n'.join(kept) + warning


def action_rows(lines):
    rows = []
    for line in lines:
        owner = re.search(r'담당(?:자)?\s*[:：=]\s*(.+?)(?=\s+(?:기한|마감)\s*[:：=]|[,;\n·]|$)', line)
        due = re.search(r'(?:기한|마감)\s*[:：=]\s*(.+?)(?=\s+담당(?:자)?\s*[:：=]|[,;\n·]|$)', line)
        # Only labelled statements are bound; no person/date is guessed from prose.
        rows.append((line, owner[1].strip() if owner else '미확인',
                     due[1].strip() if due else '미확인'))
    return rows
