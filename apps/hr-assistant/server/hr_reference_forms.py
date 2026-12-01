"""Draft every registered form from supplied facts in reference sessions."""

from dataclasses import asdict
from functools import lru_cache
import re
import unicodedata

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from operations import business_catalog
from operations.business_tables import line_items
from . import (
    hr_employee_work as work, hr_form_fill as fill, hr_form_style as style,
    hr_offboarding_intent as offboarding, hr_offboarding_natural, hr_offboarding_writing, hr_public_forms,
    hr_work_catalog as employee, hr_work_media as media,
)


TARGET_PATTERN = r'^(?:employee|approval):[a-z_]{2,40}$'
TITLES = fill.form_titles()
LIST_REQUEST = re.compile(r'^(?:(?:등록된|전체|인사|업무|작성|지원하는)\s*)*(?:서식|양식)(?:\s*(?:보관함|목록|전체))?'
                          r'(?:을|를)?\s*(?:보여|알려|열어)\s*(?:줘|주세요|줄래요?)[.!?]*$')
REQUEST = re.compile(r'(?:신청|품의|기안|보고|문서로\s*정리)(?:을|를)?\s*(?:하려고|하고\s*싶|할래|하는\s*문서)|'
                     r'(?:서류|양식|서식|문서|신청서|초안)(?:이|가|을|를)?\s*(?:좀\s*)?(?:필요|부탁)')
NAMED_ACTION = re.compile(r'(?:작성|기안|초안)\s*[.!]*$')
POLICY = re.compile(r'(?:규정|절차|기준|방법|요건|원문)[^.!?\n]{0,14}(?:알려|보여|찾아|설명|정리|궁금|어떻게|뭐)|'
                    r'(?:어떻게|언제|누가).{0,22}(?:신청|제출|승인)|(?:작성|신청|제출)(?:하는|할)?\s*법\b')
APPROVAL_CONTEXT = re.compile(r'전자\s*결재|결재\s*(?:용|로|서식|양식)|품의|결의서|기안')
FORM_CONTEXT = re.compile(r'신청|품의|기안|보고|회의록|증명서|업무|서류|양식|서식|출퇴근|채용|교육|복직|출장|휴가|연차|휴직|복지|부서')
OFFBOARDING_FORMS = {'employee:exit_checklist', 'employee:resignation', 'employee:handover'}
IMPLICIT = (
    ('approval:purchase', r'(?:장비|물품|비품|구매).{0,40}(?:구매|사야|구입|품의)'),
    ('approval:cooperation', r'(?:협조|자료.{0,12}(?:공유|회신|제출)|부서.{0,18}(?:협조|요청))'),
    ('approval:travel_expense', r'출장.{0,22}(?:경비|여비|정산)'),
    ('employee:trip_report', r'출장.{0,26}(?:다녀왔|결과|복명|수행)'),
    ('approval:travel', r'출장|협력사.{0,18}방문|현장\s*(?:점검|방문)'),
    ('employee:return_to_work', r'복직|업무로\s*복귀'),
    ('employee:leave_of_absence', r'휴직|육아로.{0,18}쉬'),
    ('employee:leave_request', r'연차|반차|휴가|병가'),
    ('employee:training_request', r'(?:교육|연수|과정).{0,20}(?:듣|들으|들을|참가|신청|수강)'),
    ('employee:employment_cert', r'(?:재직을\s*증명|근무\s*중인\s*걸\s*증명)'),
    ('employee:minutes', r'(?:회의.{0,24}(?:논의|결정|회의\s*내용)|회의\s*메모)'),
    ('approval:weekly', r'(?:이번\s*주|금주).{0,28}(?:다음\s*주|차주)|(?:주간|한\s*주).{0,15}(?:실적|보고)'),
)
IMPLICIT = tuple((key, re.compile(pattern)) for key, pattern in IMPLICIT)
ALIASES = {
    'person': ('성명', '이름', '작성자'), 'grade': ('직급', '직위'),
    'department': ('소속', '작성부서'), 'purpose': ('목적', '용도', '출장 목적'),
    'reason': ('사유', '이유', '변경 이유'), 'subject': ('제목', '회의명', '회의 제목', '보고 제목'),
    'transcript': ('회의 메모', '업무 메모', '논의 내용', '기록'),
    'performance': ('이번 주 실적', '금주 실적', '이번 주 업무'), 'plan': ('다음 주 계획', '앞으로 할 일'),
    'details': ('진행 내용', '구체적인 내용', '실행 계획'), 'results': ('결과', '확인 결과'),
    'next_steps': ('다음 할 일', '후속 조치'), 'request': ('요청', '요청 내용', '협조 내용'),
    'recipient_department': ('받는 부서', '요청할 부서'), 'due_date': ('기한', '납기', '회신 기한'),
    'deliverable': ('결과물', '받을 자료'), 'start': ('시작일',), 'end': ('종료일',),
    'items': ('품목', '물품', '항목별 내역'), 'checks': ('확인 사항', '확인 항목', '점검 사항'),
}
DAY_LABELS = {
    'onboarding': ('입사일',), 'entry_form': ('입사일',), 'exit_checklist': ('퇴사일', '퇴직일', '희망 퇴사일'),
    'resignation': ('퇴사일', '퇴직일', '희망 퇴사일', '퇴사 희망일'),
    'handover': ('인계일', '인계 날짜', '인수인계일'), 'insurance': ('변동일', '자격 취득일', '자격 상실일'),
    'transfer': ('발령일', '적용일'), 'access_change': ('적용일', '변경일'),
    'attendance_fix': ('근무일', '정정일'), 'return_to_work': ('복직일',),
    'allowance_request': ('근무일',), 'training_request': ('교육일', '교육 날짜'),
    'minutes': ('회의일', '회의 날짜'), 'meeting_report': ('회의일', '회의 날짜'),
    'work_report': ('보고일', '보고일자'),
}
ALL_DAY_NAMES = {*fill.FIELD_ALIASES['day'], '마지막 근무일', *(label for names in DAY_LABELS.values() for label in names)}
MEMO = r'(?<!\w)(?:메모|키워드|원문)\s*[:：]\s*'
PURPOSE_TEXT = re.compile(r'(?:^|[.!?,;\n]\s*)(?P<value>[^.!?,;\n]{2,100}?)(?:에\s*제출할|에\s*제출하려|에\s*내려고|\s*제출용)')
TRIP_PURPOSE = re.compile(r'[가-힣A-Za-z0-9-]{2,18}(?:으로|로|에)\s+(?P<value>[^.!?,;\n]{2,70}?)\s*(?:하러|을\s*위해)\s*출장')
TRAINING_PROGRAM = re.compile(rf'(?:^|[.!?,;\n]\s*)(?:{work.DATE_MENTION.pattern}(?:에)?\s+)?'
                              r'(?P<value>[^.!?,;\n]{2,80}?(?:교육|연수|과정))\s*(?:을|를)?\s*(?:듣|들으|들을|수강|신청|참가)')
CASUAL_REASON = re.compile(r'(?:^|[,.!?;\n]\s*)(?P<value>[^,.!?;\n]{2,80}?)(?:\s*때문에|\s*때문이라서)\s*')


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    target: str = Field(pattern=TARGET_PATTERN)
    text: str = Field(default='', max_length=fill.MAX_TEXT)


class Values(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    target: str = Field(pattern=TARGET_PATTERN)
    values: dict[str, str] = Field(max_length=40)


@lru_cache(maxsize=len(TITLES))
def schema(target: str) -> tuple[dict, ...]:
    if target not in TITLES:
        raise HTTPException(422, '등록된 작성 양식을 선택해 주세요.')
    group, key = target.split(':')
    if group == 'approval':
        return tuple({**row, 'kind': 'multiline' if row['type'] == 'textarea' else row['type']}
                     for row in business_catalog.form_fields(key))
    sections = hr_public_forms.section_labels('chat', key)
    return tuple({**asdict(row), 'type': row.kind, 'max_length': media.REPORT_LIMIT if row.key == 'transcript' else 1600 if row.kind == 'multiline' else 250,
                  'section': sections.get(row.key, ''), 'options': []} for row in employee.FORMS[key].fields)


def choices() -> list[dict]:
    rows = [dict(target='employee:'+row['id'], title=row['title'], group=row['kind'], category=row['category'])
            for row in employee.library_templates()]
    return rows + [dict(target='approval:'+key, title=row['title'], group='approval', category=row['category'])
                   for key, row in business_catalog.TEMPLATES.items()]


def _choice(text='') -> dict:
    return dict(kind='choose', options=choices(), text=text)


def _reply(title: str, text: str, result: dict) -> dict:
    return dict(action='employee_work', selection='code', data_mode='REFERENCE_ONLY', result=dict(
        kind='employee_work', title=title, text=text, synthetic=False, access_scope='REFERENCE',
        data_source='USER_INPUT', tables=[], sources=[], reference_form=result))


def route(question: str, *, only_named=False) -> dict | None:
    question = unicodedata.normalize('NFKC', question).strip()
    if LIST_REQUEST.fullmatch(question):
        return _reply('작성 양식', '양식을 고르고 작성할 글이나 메모를 입력하세요.', _choice())
    action = offboarding.WRITE_REQUEST.search(question) or fill.WRITE.search(question)
    header = question[:action.end()] if action else question
    if POLICY.search(header) or offboarding.DECLINES_DRAFT.search(header):
        return None
    picked = fill.find_template(header, TITLES)
    if not (action or REQUEST.search(header) or NAMED_ACTION.search(header) or picked and re.search(MEMO, header)):
        return None
    if only_named and (not picked or picked in OFFBOARDING_FORMS):
        return None
    if not picked and not FORM_CONTEXT.search(header):
        return None
    fill.checked_text(question)
    if picked and APPROVAL_CONTEXT.search(header):
        picked = fill.find_template(question, {key: title for key, title in TITLES.items() if key.startswith('approval:')}) or picked
    if not picked:
        task = employee.choose(header)
        if task:
            key = 'employee:' + task.removeprefix('draft:')
            picked = key if key in TITLES else None
    if not picked:
        candidates = [key for key, pattern in IMPLICIT if pattern.search(header)]
        if 'approval:travel' in candidates and any(key in candidates for key in ('employee:trip_report', 'approval:travel_expense')):
            candidates.remove('approval:travel')
        picked = candidates[0] if len(candidates) == 1 else None
    if picked:
        draft = prepare(picked, question)
        return _reply(draft['title'], '작성 내용을 확인해 주세요.', draft)
    return _reply('작성할 양식 선택', '어떤 양식으로 작성할까요?', _choice(question))


def _labels(key: str, fields: tuple[dict, ...]) -> dict[str, str]:
    labels = fill.field_labels(fields)
    for row in fields:
        labels.update({fill.compact(alias): row['key'] for alias in ALIASES.get(row['key'], ())})
    if any(row['key'] == 'day' for row in fields):
        valid = {'날짜', '일자', '대상일', *DAY_LABELS.get(key, ())}
        for alias in ALL_DAY_NAMES | valid:
            compact = fill.compact(alias)
            if labels.get(compact) in (None, 'day'):
                labels[compact] = 'day' if alias in valid else '_other_day'
    return labels


def _safe_values(target: str, values: dict[str, str]) -> dict[str, str]:
    group, key = target.split(':')
    for value in values.values():
        fill.checked_text(value)
    if group == 'approval':
        return {name: value for name, value in business_catalog.validate_fields(key, values).items() if value}
    return work.verify_fields(key, values)


def _draft(target: str, values: dict[str, str]) -> dict:
    fields = schema(target)
    group, key = target.split(':')
    form = hr_public_forms.public_form('library' if group == 'approval' else 'chat', key)
    return dict(kind='draft', target=target, title=TITLES[target], public_form=form,
                fields=[{**row, 'label': '회의·업무 메모' if row['key'] == 'transcript' else row['label'],
                         'value': values.get(row['key'], '')} for row in fields],
                sections=style.report_sections(key, values.get('transcript', '')))


def prepare(target: str, text: str) -> dict:
    fields = schema(target)
    text = unicodedata.normalize('NFKC', text).strip()
    if not text:
        return _draft(target, {})
    fill.checked_text(text)
    group, key = target.split(':')
    as_of = work.today()
    labels = _labels(key, fields)
    required_fields = [row for row in fields if row['required']]
    note_fields = [row['key'] for row in required_fields if row['kind'] == 'multiline']
    if len(required_fields) == 1 and required_fields[0]['kind'] == 'text':
        note_fields = [required_fields[0]['key']]
    if key in employee.REPORTS:
        note_fields = ['transcript']
    if len(note_fields) == 1:
        label = next(row['label'] for row in fields if row['key'] == note_fields[0])
        text = re.sub(MEMO, '\n' + label + ': ', text, count=1)
    text = offboarding.WRITE_REQUEST.sub('작성해줘', text, count=1)
    text = hr_offboarding_writing.normalize_labels(text, labels)
    _, values = fill.extract_fields(target, TITLES[target], text, as_of, labels=labels)
    content = fill.form_content(text, target, TITLES[target])
    known = {row['key'] for row in fields}
    person = hr_offboarding_natural.declared_person(content)
    for name, source in (('person', 'name'), ('department', 'department'), ('grade', 'role')):
        if name in known and name not in values and person[source]:
            values[name] = person[source]
    for name, pattern in (('purpose', PURPOSE_TEXT), ('reason', CASUAL_REASON)):
        if name in known and name not in values and (match := pattern.search(content)):
            values[name] = match['value'].strip()
    if key == 'training_request' and 'program' not in values and (program := TRAINING_PROGRAM.search(content)):
        values['program'] = program['value'].strip()
    if key == 'benefit_request' and 'program' not in values:
        from .hr_welfare import mentioned_programs
        candidates = mentioned_programs(text)
        if len(candidates) == 1:
            values['program'] = candidates[0]
    if key in {'travel', 'trip_report'} and 'purpose' not in values and (purpose := TRIP_PURPOSE.search(content)):
        values['purpose'] = purpose['value'].strip()
    if key in employee.REPORTS and 'transcript' not in values and content.strip() and not fill.WRITE.search(content):
        values['transcript'] = content
    if group == 'employee' and key == 'leave_request' and 'leave_kind' in values:
        if not re.search(r'연차|연가|반차|병가|공가|경조', content) and '연차·휴가 신청서' in text:
            values.pop('leave_kind', None)
    return _draft(target, _safe_values(target, style.rewrite(list(fields), values)))


def review(target: str, values: dict[str, str], *, rephrase=True) -> dict:
    fields = schema(target)
    checked = _safe_values(target, values)
    group, key = target.split(':')
    if group == 'approval':
        checked = business_catalog.validate_fields(key, checked, complete=True)
    elif missing := work.missing_fields(key, checked):
        raise HTTPException(422, '입력이 필요한 항목은 ' + ' · '.join(missing) + '입니다.')
    values = style.rewrite(list(fields), checked) if rephrase else checked
    return _draft(target, values)


def text_value(field: dict) -> str:
    if field['kind'] == 'line_items':
        rows, amounts, total = line_items(field, field['value'])
        lines = [' · '.join([*(row[column['key']] for column in field['columns']), f'{amount:,}원'])
                 for row, amount in zip(rows, amounts)]
        return '\n'.join([*lines, f'합계 {total:,}원'])
    return field['value'].replace('T', ' ', 1) if field['kind'] == 'datetime-local' else field['value']
