"""Prepare employee offboarding tasks and drafts from current chat input."""

from dataclasses import replace
import re
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import (
    hr_employee_work as work, hr_form_fill, hr_offboarding_intent as intents,
    hr_offboarding_natural as natural, hr_offboarding_writing as writing, hr_public_forms,
)
from .hr_attendance_reference import ReferenceTurn as Turn
from .hr_work_catalog import FORMS, Field as WorkField


Template = Literal['handover', 'resignation']
TITLES = {'handover': '업무 인수인계서', 'resignation': '사직원'}
PLAN_QUESTION = '퇴사 준비 할 일 정리해줘'
REGULATION_QUESTION = '자진 퇴사할 때 사직원 제출 절차에 관한 규정을 알려줘'
PAY_QUESTION = '퇴직월 보수 지급 기준에 관한 규정을 알려줘'
ACTION_LABELS = {'plan': '퇴사 준비 목록 만들기', 'handover': '인수인계서 작성',
                 'resignation': '사직원 초안 작성', 'exit_mail': '퇴사 안내 메일 작성'}
RULE_QUESTIONS = {
    'plan': REGULATION_QUESTION,
    'handover': '퇴사할 때 업무 인수인계에 관한 규정과 인계 항목을 알려줘',
    'resignation': REGULATION_QUESTION,
}
RULE_LABELS = {'plan': '퇴사 관련 규정 확인', 'handover': '인수인계 규정 확인', 'resignation': '사직원 제출 규정 확인'}
DATE_LABELS = {
    '퇴사일': 'exit_day', '퇴직일': 'exit_day',
    '마지막근무일': 'last_day', '최종근무일': 'last_day',
}
DATE_BEFORE_LABEL = re.compile(
    r'(?<![\d./-])(?P<day>(?:(?:20\d{2})\s*[-./년]\s*)?'
    r'\d{1,2}\s*(?:[-./]|월\s*)\s*\d{1,2}(?:일)?|오늘|내일|모레|어제)'
    r'\s*(?:이|가)?\s*(?P<label>퇴사일|퇴직일|마지막\s*근무일|최종\s*근무일)'
)
RESIGNATION_FIELDS = (
    WorkField('name', '성명'),
    WorkField('department', '소속'),
    WorkField('role', '직급', required=False),
)
PLAN_DRAFT_LABELS = {
    '성명': 'name', '이름': 'name', '소속': 'department', '부서': 'department', '직급': 'role',
    '사직사유': 'reason', '퇴사사유': 'reason', '신청사유': 'reason', '사유': 'reason',
    '인수자': 'recipient', '인계대상': 'recipient', '인계인수자': 'recipient', '인계일': 'handover_day',
    '인계날짜': 'handover_day', '담당업무': 'duties', '인계할업무': 'duties', '인계업무': 'duties', '인계내용': 'duties',
    '진행상태': 'progress', '진행현황': 'progress', '다음할일': 'next', '후속작업': 'next', '미결사항': 'next',
    '문서위치': 'location', '자료위치': 'location', '문서보관위치': 'location',
    '희망퇴사일': 'exit_day', **DATE_LABELS,
}
STEPS = (
    {'key': 'dates', 'title': '퇴사일과 마지막 근무일 확인',
     'detail': '회사와 날짜 및 사직원 제출 경로를 확인합니다.'},
    {'key': 'handover', 'title': '담당 업무와 자료 인계',
     'detail': '인수자, 진행 중인 일, 미결 사항, 문서 위치를 정리합니다.'},
    {'key': 'assets', 'title': '회사 물품과 계정 처리 확인',
     'detail': '장비·출입증 반납 대상과 장소, 업무 계정·공유 자료 권한 처리 일정을 확인합니다.'},
    {'key': 'settlement', 'title': '최종 근태와 정산 내역 확인',
     'detail': '출퇴근 누락, 남은 연차와 급여 정산을 담당자에게 확인합니다.', 'prompt': PAY_QUESTION},
    {'key': 'documents', 'title': '퇴사 후 필요한 서류 확인',
     'detail': '경력증명서, 원천징수영수증과 사회보험 처리 내역이 필요한지 정리합니다.'},
)


class Document(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    template: Template
    values: dict[str, str] = Field(max_length=6)


class ReferenceTurn(Turn):
    question_limit = hr_form_fill.MAX_TEXT
    question: str = Field(min_length=2, max_length=question_limit)
    offboarding_choice: intents.Choice | None = None


def plan_dates(question, as_of):
    labels = [dict(key=key, kind='date') for key in ('exit_day', 'last_day')]
    typed, _ = hr_form_fill.label_values(question, labels, DATE_LABELS)
    values = {'exit_day': '', 'last_day': ''}
    for key, value in typed.items():
        days = work.date_mentions(value, as_of)
        if len(days) == 1:
            values[key] = days[0].isoformat()
    # A chat question can put the date before its label.
    for mention in DATE_BEFORE_LABEL.finditer(question):
        key = DATE_LABELS[hr_form_fill.compact(mention['label'])]
        if not values[key]:
            values[key] = work.date_mentions(mention['day'], as_of)[0].isoformat()
    return values


def field_definitions(template):
    fields = FORMS[template].fields
    if template == 'resignation':
        return RESIGNATION_FIELDS + tuple(replace(field, label='희망 퇴사일') if field.key == 'day' else field for field in fields)
    return tuple(replace(field, label='인계일' if field.key == 'day' else '인수자') if field.key in {'day', 'recipient'} else field
                 for field in fields)


def reply(title, text, preparation, forms, followups=()):
    return dict(action='employee_work', data_mode='REFERENCE_ONLY', selection='code', result=dict(
        kind='employee_work', title=title, text=text, synthetic=False, access_scope='REFERENCE',
        data_source='PUBLIC_FORM_REFERENCE', tables=[], sources=[], followups=list(followups),
        offboarding=dict(preparation, forms=[hr_public_forms.public_form('chat', key) for key in forms])))


def document_fields(template, values):
    return [dict(key=field.key, label=field.label, kind=field.kind,
                 required=field.required, value=values.get(field.key, '')) for field in field_definitions(template)]


def rephrase_values(template, values):
    field, render = ('reason', writing.resignation) if template == 'resignation' else ('detail', writing.handover)
    if value := values.get(field):
        sentence = render(value)
        if len(sentence) <= 1600:
            return {**values, field: sentence}
    return values


def plan_preparation(question, as_of):
    question = writing.normalize_labels(question, PLAN_DRAFT_LABELS)
    labels = [dict(key=key, kind='multiline' if key in {'duties', 'reason', 'progress', 'next'} else 'text')
              for key in dict.fromkeys(PLAN_DRAFT_LABELS.values())]
    given, _ = hr_form_fill.label_values(question, labels, PLAN_DRAFT_LABELS)
    dates = plan_dates(question, as_of)
    for key in dates:
        days = work.date_mentions(given.get(key, ''), as_of)
        if len(days) == 1:
            dates[key] = days[0].isoformat()
    handover_dates = work.date_mentions(given.get('handover_day', ''), as_of)
    detail_lines = [f"담당 업무: {given['duties']}"] if 'duties' in given else []
    detail_lines.extend(label + ': ' + given[key] for key, label in (('progress', '진행 상태'), ('next', '다음 할 일')) if key in given)
    handover = dict(recipient=given.get('recipient', ''), detail='\n'.join(filter(None, detail_lines)),
                    day=handover_dates[0].isoformat() if len(handover_dates) == 1 else '', location=given.get('location', ''))
    resignation = {key: given[key] for key in ('name', 'department', 'role', 'reason') if key in given}
    resignation['day'] = dates['exit_day']
    drafts = [dict(template=key, fields=document_fields(key, rephrase_values(key, values)))
              for key, values in (('resignation', resignation), ('handover', handover))]
    return dict(kind='plan', steps=STEPS, drafts=drafts, **dates)


def draft_values(template, question, as_of):
    extra = RESIGNATION_FIELDS if template == 'resignation' else ()
    target, title = 'employee:' + template, TITLES[template]
    provided = intents.WRITE_REQUEST.sub('작성해줘', question, count=1)
    content = hr_form_fill.form_content(provided, target, title)
    inferred = natural.resignation(content, as_of) if template == 'resignation' else natural.handover(content, as_of)
    memo = '사직 사유' if template == 'resignation' else '인계 내용'
    labels = PLAN_DRAFT_LABELS | {'메모': memo, '문서보관위치': 'location'}
    provided = writing.normalize_labels(provided, labels)
    provided = re.sub(r'(?<!\w)메모\s*[:=：]', memo + ':', provided)
    _, explicit = hr_form_fill.extract_fields(target, title, provided, as_of, extra_fields=extra, infer_context=False)
    # The generic form parser recognizes other kinds of dates. Only use a labelled date for this event.
    date_name = ('희망퇴사일', '퇴사희망일', '퇴사일', '퇴직일') if template == 'resignation' else ('인계일', '인계날짜', '인수인계일')
    allowed_dates = {label: 'day' for label in (*date_name, '날짜', '일자')}
    dates, _ = hr_form_fill.label_values(provided, [dict(key='day', kind='date')], allowed_dates)
    explicit.pop('day', None)
    if dates.get('day'):
        days = work.date_mentions(dates['day'], as_of)
        if len(days) == 1:
            explicit['day'] = days[0].isoformat()
    if template == 'handover' and explicit.get('detail') and inferred.get('detail'):
        entered = explicit['detail'].splitlines()
        sections = ('진행 상태:', '다음 할 일:')
        if all(line.startswith(sections) for line in entered):
            supplied = tuple(line.partition(':')[0] + ':' for line in entered)
            combined = [line for line in inferred['detail'].splitlines() if not line.startswith(supplied)] + entered
            explicit['detail'] = '\n'.join(combined)
    # Free prose after '이름은 ...' can include the next clause. Keep the bounded fact unless it was entered as a field.
    for key in ('name', 'department', 'recipient', 'location'):
        if inferred.get(key) and explicit.get(key):
            anchors = '|'.join(hr_form_fill.spaced(label) for label, target_key in labels.items() if target_key == key)
            if anchors and not re.search(rf'(?<!\w)(?:{anchors})\s*[:=：]', provided):
                explicit[key] = inferred[key]
    values = {key: value for key, value in inferred.items() if value} | explicit
    if template == 'resignation' and not values.get('reason'):
        content = hr_form_fill.form_content(provided, target, title)
        reason = re.match(r'^\s*((?:개인(?:적인)?\s*사정|일신상의\s*사유|건강상(?:의)?\s*사유|이직))(?=[,.;\n]|\s*$)', content)
        if reason:
            values['reason'] = reason[1]
    if template == 'handover' and not values.get('detail'):
        content = hr_form_fill.form_content(provided, target, title)
        fields = [dict(key=key, kind='text') for key in dict.fromkeys(labels.values())]
        _, unlabelled = hr_form_fill.label_values(content, fields, labels)
        if len(unlabelled) <= 1600 and re.search(r'(?:업무|인계|보고|자료|취합|정리|처리|점검|진행|상태|검토|제출|완료|대기|관리)', unlabelled):
            values['detail'] = unlabelled
    return rephrase_values(template, work.verify_fields(template, values, extra_fields=extra))


def draft_reply(template, question):
    fields = document_fields(template, draft_values(template, question, work.today()))
    needs_info = any(field['required'] and not field['value'] for field in fields)
    text = '확인된 내용을 채웠어요. 필요한 항목을 입력해 주세요.' if needs_info else '작성한 내용을 확인해 주세요.'
    return reply(TITLES[template] + ' 초안', text,
                 dict(kind='document', template=template, fields=fields), (template,), (PLAN_QUESTION,))


def execute(question, intent, *, selected=False):
    hr_form_fill.checked_text(question)
    if intent.kind == 'rules':
        result = dict(action='rag', tool='search_hr_rules', selection='code', data_mode='REFERENCE_ONLY')
        if selected:
            result['execution_question'] = RULE_QUESTIONS[intent.topic]
        return result
    if intent.kind == 'records':
        return dict(action='clarification', text='본인 기록의 조회나 공식 처리는 회사 인사·결재 시스템 연결이 필요합니다.',
                    choices=[RULE_QUESTIONS[intent.topic]], data_mode='REFERENCE_ONLY')
    if intent.kind == 'ambiguous':
        options = [dict(id=key, label=ACTION_LABELS[key]) for key in (intent.choices or (intent.topic,))]
        if not intent.choices:
            options.append(dict(id='rules', label=RULE_LABELS[intent.topic]))
        return dict(action='clarification', text='어떤 도움을 원하세요?', choices=[], offboarding_choices=options,
                    data_mode='REFERENCE_ONLY')
    if intent.kind == 'exit_mail':
        return dict(action='offboarding_mail', tool='prepare_offboarding_mail', data_mode='REFERENCE_ONLY')
    if intent.kind == 'plan':
        return reply('내 퇴사 준비', '퇴사 체크리스트와 입력한 내용을 바탕으로 두 서류 초안을 준비했습니다.',
                     plan_preparation(question, work.today()),
                     ('handover', 'resignation'), (REGULATION_QUESTION,))
    return draft_reply(intent.kind, question)


def route(question, choice: intents.Choice | None = None):
    if choice is not None:
        intent = intents.classify(question)
        if not intent or intent.kind != 'ambiguous' or choice not in (intent.choices or (intent.topic, 'rules')):
            raise HTTPException(422, '처음 질문에서 제시된 선택지를 골라 주세요.')
        return execute(question, intents.Intent(choice, intent.topic), selected=True)
    if len(question) > 500:
        intent = intents.classify(question)
        return execute(question, intent) if intent and intent.kind in intents.TASKS else None
    if steps := intents.independent_requests(question):
        return dict(action='compound', steps=[dict(question=part, route=execute(part, intent))
                                             for part, intent in steps], data_mode='REFERENCE_ONLY')
    if intent := intents.classify(question):
        return execute(question, intent)
    return None


def document_values(document):
    template = document.template
    extra = RESIGNATION_FIELDS if template == 'resignation' else ()
    fields = field_definitions(template)
    values = work.verify_fields(template, document.values, extra_fields=extra)
    missing = [field.label for field in fields if field.required and not values.get(field.key)]
    if missing:
        raise HTTPException(422, '입력이 필요한 항목은 ' + ' · '.join(missing) + '입니다.')
    for value in values.values():
        hr_form_fill.checked_text(value)
    return values


def validated_document(document):
    template = document.template
    fields = field_definitions(template)
    values = document_values(document)
    lines = [TITLES[template] + ' 작성 내역', '공개 참고 서식에 기입한 제출 전 초안', '']
    for field in fields:
        if value := values.get(field.key):
            lines.extend([field.label, *value.splitlines(), ''])
    employee = {key: values.get(key, '') for key in ('name', 'department', 'role')}
    return values, employee, lines
