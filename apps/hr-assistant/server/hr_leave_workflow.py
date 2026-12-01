"""D01-05 chat preparation and read-only checks over the existing local tools.

No eligibility is inferred from a request reason. Policy explanations continue
through the source-checked RAG route; these checks concern the demo records.
"""
import re

from . import calculation_rules, hr_evidence, hr_leave_sources, hr_lifecycle, hr_source_verification
from . import hr_work_catalog as catalog, hr_work_store as store


TEMPLATES = {'leave_request', 'leave_of_absence'}
REVIEW_NOTE = ('본인 시연 기록의 일정·잔여량 점검입니다. 한전 공개 규정은 참고자료이며 '
               'KTcs 적용·현행성과 휴가·휴직별 자격·증빙의 최종 판단은 인사 담당 검토가 필요합니다.')


def leave_kind(question, template):
    from . import hr_employee_work as work

    text = re.sub(r'\s+', '', question)
    kinds = hr_lifecycle.LEAVE_TYPES if template == 'leave_of_absence' else work.LEAVE_TYPES
    found = [kind for kind in kinds if kind.replace(' ', '') in text]
    if len(found) == 1:
        return found[0]
    if found:
        return ''  # Several kinds need separate applications.
    if template == 'leave_request' and re.search(r'연가|반차|시간연차', text):
        return '연차'
    return ''


def chat_values(question, as_of, template):
    from . import hr_employee_work as work

    values = work.leave_chat_values(question, as_of)
    kind = leave_kind(question, template)
    if kind:
        values['leave_kind'] = kind
    if template == 'leave_of_absence' or kind != '연차':
        values.pop('leave_unit', None)
        values.pop('leave_minutes', None)
    values.update(work.upper_fields(question, catalog.FORMS[template].fields))
    return values


def references(kind, template):
    """Expose checked source links only, never turn search results into rules."""
    from . import hr_employee_work as work

    if kind == '연차':
        try:
            return work.rule_links(calculation_rules.catalog('leave', include_cash=False))
        except calculation_rules.RulesUnavailable:
            return []
    heading = '휴직' if template == 'leave_of_absence' else kind
    if not heading:
        return []
    question = ('인사관리규정 ' if template == 'leave_of_absence' else '취업규칙 ') + heading
    try:
        rows = [row for row in hr_evidence.lexical_search(question, limit=5)
                if heading in hr_evidence.section_heading(row['section'])]
        if not rows:
            return []
        rows = hr_source_verification.verify(question, rows)
        return [work.basis('한전 참고 · '+row['title']+' · '+row['section'],
                           '/api/benefits/hr/sources/'+row['id']) for row in rows]
    except (OSError, ValueError, KeyError):
        return []


def draft(context, template):
    from . import hr_employee_work as work

    values = work.verify_fields(template, chat_values(context.question, context.as_of, template))
    missing = work.missing_fields(template, values)
    text = ('확인할 항목은 '+', '.join(missing)+'입니다.' if missing
            else '말씀하신 날짜·유형·사유로 신청서를 작성했어요. 작성 내용을 확인해 주세요.')
    kind = values.get('leave_kind', '')
    if template == 'leave_request' and kind in work.CHECKED_LEAVE_TYPES:
        row = hr_leave_sources.article(kind, context.question)
        sources = [hr_leave_sources.citation(row)] if row else []
        if kind == '병가' and (rule := hr_leave_sources.sick_rule(row)):
            text += f' 한전 참고 규정에서 일반 병가는 연간 누계 {rule.evidence_from}일째부터 증빙이 필요해요. 동일 사유라면 최초 제출한 진단서를 사용할 수 있어요.'
        elif kind == '공가' and row:
            text += ' 담당자가 공가 사유와 기간을 연결된 원문과 대조합니다.'
        else:
            text += f' 연결된 원문에서 이 {kind}의 세부 기준을 확인할 수 없어요.'
    else:
        sources = references(kind, template)
    return work.answer(catalog.FORMS[template].title, text+' '+REVIEW_NOTE,
                       draft=store.make_draft(template, values), sources=sources)


def check(context):
    from datetime import date
    from . import hr_employee_work as work

    template = 'leave_of_absence' if '휴직' in context.question.replace(' ', '') else 'leave_request'
    values = chat_values(context.question, context.as_of, template)
    # Format validation shares the preview/submit contract. This path never saves.
    values = work.verify_fields(template, values)
    missing = [label for key, label in (('leave_kind', '휴직 유형' if template == 'leave_of_absence' else '휴가 유형'),
                                       ('start', '시작일'), ('end', '종료일')) if not values.get(key)]
    state, note, rows = '입력 확인 필요', '', []
    if missing:
        note = '확인할 항목: '+', '.join(missing)+'. 유형과 사용할 기간을 알려 주세요.'
    elif values['leave_kind'] == '연차':
        state, rows, note, _ = work.leave_assessment(
            context, date.fromisoformat(values['start']), date.fromisoformat(values['end']),
            leave_unit=values.get('leave_unit', ''), leave_minutes=values.get('leave_minutes', ''))
    elif template == 'leave_of_absence':
        issue = hr_lifecycle.validate(context, template, values)
        state = '일정 확인 필요' if issue else '시연 일정 점검 통과 · 자격 검토 필요'
        note = issue or '휴직 사유별 대상·기간 한도·증빙은 확인되지 않았습니다. 신청서는 인사 검토를 위한 초안입니다.'
    elif values['leave_kind'] in work.CHECKED_LEAVE_TYPES:
        issue = work.special_leave_issue(context, values)
        state = '조건 확인 필요' if issue else '시연 기록 점검 통과 · 자격 검토 필요'
        note = issue or '시연 일정과 등록 증빙을 점검했어요. 규정별 자격과 증빙의 실제 효력은 인사 담당이 확인해야 합니다.'
    else:
        state, note = '인사 검토 필요', '이 휴가 유형의 신청 요건 검증은 연결 전입니다. 적용 규정과 증빙을 확인해 주세요.'
    sources = [work.basis(work.DB+' · 연차 원장·근무표·일정·휴직 및 신청 기록'),
               *references(values.get('leave_kind', ''), template)]
    tables = [work.grid('신청 조건 점검', ('항목', '확인 내용'),
                        [('휴가·휴직 유형', values.get('leave_kind') or '미확인'),
                         ('신청 기간', (values.get('start') or '미확인')+' ~ '+(values.get('end') or '미확인')),
                         ('사용 구분', values.get('leave_unit') or ('종일' if values.get('leave_kind') == '연차' else '해당 없음')),
                         ('점검 결과', state)])]
    if rows:
        tables.append(work.grid('기간 확인', ('시작일', '종료일', '일정'), rows))
    extra = {'attachment': 'leave'} if values.get('leave_kind') in work.CHECKED_LEAVE_TYPES else {}
    return work.answer('휴직 신청 검증' if template == 'leave_of_absence' else '휴가 신청 검증',
                       state+'. '+note+' '+REVIEW_NOTE, tables=tables, sources=sources,
                       draft=store.make_draft(template, values), **extra)
