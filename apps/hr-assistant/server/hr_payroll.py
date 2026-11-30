"""D01-06 local payroll checks. No model calls, tax decisions or ledger writes."""
from datetime import date
from fractions import Fraction
import hashlib
import re

from pydantic import ValidationError

from . import calculation_data, calculation_rules, hr_identity, hr_work_store as store, work_allowance
from . import hr_employee_work as work


KINDS = ('연장', '야간', '휴일')
NIGHT_RULE_QUESTION = re.compile(
    r'(?:(?:한전|한국전력(?:공사)?)(?:의)?\s*)?야간\s*(?:근무\s*)?수당(?:의)?\s*'
    r'(?:지급\s*(?:기준|조건|시간대?)|(?:시간\s*당\s*)?단가|가산\s*(?:율|률))'
    r'(?:은|는|이|가|을|를)?\s*(?:알려\s*(?:줘|주세요)|설명\s*해\s*(?:줘|주세요)|뭐(?:야|예요))?')
YEAR = re.compile(r'(?<!\d)(20\d{2})\s*(?:년|귀속)')
DOCUMENT_YEAR = re.compile(r'(?:귀속\s*(?:연도|년도|년)|정산\s*연도)\s*[:：]?\s*(20\d{2})|(?<!\d)(20\d{2})\s*년?\s*귀속')
TAX_ITEMS = {
    '근로소득 기본자료': ('근로소득 기본자료', '근로소득 원천징수영수증', '원천징수영수증'),
    '공제 신청 내역': ('공제 신청 내역', '소득·세액공제신고서', '소득세액공제신고서', '공제신고서'),
    '의료비 증빙': ('의료비', '의료비 증빙', '의료비 영수증', '의료비 추가 증빙'),
    '기부금 영수증': ('기부금', '기부금 영수증'),
    '교육비 증빙': ('교육비', '교육비 증빙', '교육비 영수증'),
    '보험료 증빙': ('보험료', '보험료 증빙', '보험료 납입증명서'),
    '주택자금 증빙': ('주택자금', '주택자금 증빙'),
    '신용카드 사용자료': ('신용카드', '신용카드 사용자료'),
    '부양가족 증빙': ('부양가족', '부양가족 증빙'),
}
RECEIVED = {'제출', '제출완료', '첨부', '수령', '접수', '접수완료'}
MISSING = {'미제출', '미첨부', '누락', '없음'}
TAX_FOLLOWUP = '연말정산 공제 항목과 제출 절차에 관한 규정을 알려줘'


def night_allowance_reference(question):
    """Use the verified calculator originals for a standalone allowance rule."""
    if not NIGHT_RULE_QUESTION.fullmatch(question.rstrip('.!?？~ ')):
        return None
    try:
        policy = calculation_rules.load()
        window = policy['sources']['night_window']
        table = policy['sources']['allowance_table']
        start = policy['parameters']['night_start_hour']
        end = policy['parameters']['night_end_hour']
        formula = table['native']['rows'][2][1]
    except calculation_rules.RulesUnavailable:
        return dict(status='needs_review', paragraphs=[], sources=[], provider_calls=[],
                    missing_information=['야간근무수당 지급 시간과 단가의 원문·버전을 확인해야 해요.'],
                    validation='CALCULATION_RULE_REFERENCE_UNAVAILABLE')
    basis = dict(version=policy['version'], revision=policy['revision'],
                 source_mode='VERIFIED_CHUNKS', status='VERIFIED', parameters=[],
                 application_note='한국전력 원문의 야간근무수당 지급 시간과 시간당 단가를 안내합니다.',
                 sources=[calculation_rules.public_source(window), calculation_rules.public_source(table)])
    paragraphs = [
        f'시행세칙 제13조는 당일 {start}시부터 다음 날 {end}시까지의 시간에 근무한 사람에게 야간근무수당을 지급하도록 정합니다.',
        f'연봉 및 복리후생관리규정 별표 4의 야간근무수당 1시간 단가는 {formula}입니다.',
    ]
    return dict(status='answered', paragraphs=[dict(text=text, citations=[]) for text in paragraphs],
                missing_information=[], sources=[], source_conditions=[], condition_review_required=[],
                provider_calls=[], answer_method='VERIFIED_CALCULATION_RULE_REFERENCE',
                validation='CALCULATION_RULE_SOURCE_CHECKED_NOT_HUMAN_APPROVAL',
                quote_method='VERBATIM_CALCULATION_RULE_REFERENCE',
                calculation_reference=dict(scope='CALCULATION_RULE_REFERENCE_ONLY', topic='night_allowance',
                                           general_rag_eligibility_changed=False, basis=basis),
                semantic_review=dict(method='code_extracted_calculation_conditions',
                                     independent=False, human_approved=False))


def requested_allowance_kinds(question):
    kinds = [name for name in KINDS if name in question]
    if '연장' not in kinds and re.search(r'시간\s*외|초과\s*(?:근무|근로|수당)', question):
        kinds.insert(0, '연장')
    if '야간' not in kinds and '야근' in question:
        kinds.append('야간')
    return tuple(kinds)


class PaymentRecordsInvalid(ValueError):
    def __init__(self, message, missing=()):
        super().__init__(message)
        self.missing = missing


def payment_records(context, *, conn=None):
    records = context.records('paid_allowances', conn=conn, default=[])
    if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
        raise PaymentRecordsInvalid('지급내역의 날짜·종류·금액을 확인해야 해요.')
    paid = [row for row in records if row.get('period') == context.period]
    try:
        for row in paid:
            cutoff = date.fromisoformat(row['through'])
            if cutoff.strftime('%Y-%m') != context.period or cutoff > context.as_of:
                raise ValueError()
        invalid = (any(row['kind'] not in KINDS or type(row['amount']) is not int or row['amount'] < 0
                       or row.get('start', context.period + '-01') != context.period + '-01' for row in paid)
                   or len({row['kind'] for row in paid}) != len(paid))
    except (KeyError, TypeError, ValueError):
        raise PaymentRecordsInvalid('지급내역의 날짜·종류·금액을 확인해야 해요.') from None
    if invalid:
        raise PaymentRecordsInvalid('지급 종류·금액·기간 또는 중복 기록을 확인해야 해요.',
                                    [('지급내역', '연장·야간·휴일별 한 건의 동일 기간 지급액')])
    return paid


def allowance_payments(context):
    source = work.basis(work.DB + ' · 근무수당 지급내역')
    title = '본인 근무수당 지급내역'
    kinds = requested_allowance_kinds(context.question) or KINDS
    try:
        paid = {row['kind']: row for row in payment_records(context)}
    except PaymentRecordsInvalid as error:
        return work.answer(title, str(error), sources=[source], review_status='needs_confirmation')
    rows = [(kind, work.won(paid[kind]['amount']), paid[kind]['through']) if kind in paid
            else (kind, '미확인', '미확인') for kind in kinds]
    detail = ('시연 지급 원장의 기록입니다.' if any(kind in paid for kind in kinds)
              else '선택한 수당의 지급내역은 미확인입니다.')
    return work.answer(title, f'{context.period} {detail}',
                       tables=[work.grid('원장에 기록된 지급내역', ('수당', '기록된 지급액', '마감일'), rows)],
                       sources=[source])


def allowance_hold(message, missing=(), sources=()):
    return work.answer('수당 지급내역 검증', message,
        tables=[work.grid('확인할 값', ('항목', '확인 사항'), missing)] if missing else [],
        sources=[work.basis(work.DB + ' · 승인 근태·통상임금·수당 지급내역'), *sources],
        followups=['근무수당 계산해줘', '연장·야간·휴일수당 지급 기준을 알려줘'],
        review_status='needs_confirmation')


def allowance_check(context, *, investigation=False, provided=None, basis_revision=None, conn=None):
    try:
        paid = payment_records(context, conn=conn)
    except PaymentRecordsInvalid as error:
        return allowance_hold(str(error), error.missing)
    if not paid:
        return allowance_hold('같은 기간의 본인 시연 지급내역이 없어 차액은 미확인입니다.',
                              [('지급내역', context.period + ' 지급 종류·금액·마감일')])
    cutoffs = {row['through'] for row in paid}
    if len(cutoffs) != 1:
        return allowance_hold('지급내역의 마감일이 달라 같은 기간으로 대조할 수 없어요.',
                              [('지급기간', '종류별 동일한 마감일')])
    cutoff = date.fromisoformat(cutoffs.pop())

    try:
        raw = context.raw(conn=conn)
        # Do not silently use the older payroll snapshot after an attendance correction.
        corrections = context.records('attendance_corrections', conn=conn, default={})
        if any(context.period + '-01' <= day <= str(cutoff) for day in corrections):
            return allowance_hold('승인된 근태 정정을 반영한 정산 원장을 확인해야 해요.',
                                  [('정정 반영', '수당 인정시간·야간시간·지급기간 재확인')])
        for table, key in (('work_schedules', 'worked_on'), ('attendance_records', 'worked_on'), ('payroll_items', 'item_code')):
            keys = [row[key] for row in raw[table]]
            if len(keys) != len(set(keys)):
                return allowance_hold('원장에 중복 항목이 있어 합계를 계산하지 않았어요.')
        if any(row['period'] != context.period for table in ('payroll_periods', 'payroll_items', 'attendance_periods') for row in raw[table]):
            return allowance_hold('임금 기준월과 원장 기간이 달라 대조하지 않았어요.')
        if any(not row['worked_on'].startswith(context.period + '-') for table in ('work_schedules', 'attendance_records') for row in raw[table]):
            return allowance_hold('다른 기준월의 근무일이 포함돼 있어 확인이 필요해요.')
        if investigation and not any(row.get('status') == 'closed_to_date' for row in raw['attendance_periods']):
            return allowance_hold('승인된 근태 마감 기록을 확인해 주세요.', [('근태 마감', '지급기간까지 마감된 근태 원장')])
        query = hr_identity.own_query(context.session, kind='work', period=context.period)
        snapshot = calculation_data.prepare(query, raw, today=cutoff if investigation else context.as_of)
        values = dict(snapshot['form_values'])
        values['days'] = [row for row in values['days'] if row['worked_on'] <= str(cutoff)]
        form = {**snapshot, 'form_values': values}
        available = calculation_data.describe(form, values)['missing_fields']
        review = {}
        if investigation:
            rules = calculation_rules.catalog('work')
            revision = hashlib.sha256(store.encode([snapshot['snapshot_id'], sorted(paid, key=lambda row: row['kind']),
                                                   rules['revision']]).encode()).hexdigest()
            approved_days = {row['worked_on'] for row in raw['attendance_records'] if row['approval_status'] == 'approved'}
            fields = reference_fields(available, values, approved_days)
            inputs = provided if basis_revision == revision and provided else {}
            used = {key: inputs[key] for key, spec in fields.items() if key in inputs
                    and type(inputs[key]) is int and spec['min'] <= inputs[key] <= spec['max']}
            for key, value in used.items():
                calculation_data.put_path(values, fields[key]['path'], value)
            available = [field for field in available if field['path'] not in {fields[key]['path'] for key in used}]
            pending = next((spec for key, spec in fields.items() if key not in used), None)
            review = dict(revision=revision, used=used, inputs=[dict(label=fields[key]['label'], minutes=value)
                          for key, value in used.items()], pending=pending if len(available) == len(fields) - len(used) else None)
        missing = [(field['label'], '승인된 원장 값 확인') for field in available]
        if snapshot['through'] < str(cutoff):
            missing.append(('근태 마감', f"{snapshot['through']} 이후부터 {cutoff}까지 승인된 인정시간"))
        if not values['days']:
            missing.append(('근무내역', '지급기간에 해당하는 승인 근태'))
        if missing:
            if review and (snapshot['through'] < str(cutoff) or not values['days']):
                review['pending'] = None
            reply = allowance_hold('누락값을 확인하기 전에는 예상액이나 차액을 계산하지 않아요.', missing)
            return {**reply, '_inspection': review} if investigation else reply
        result = work_allowance.calculate(work_allowance.WorkInput(
            as_of=context.as_of, period_start=date.fromisoformat(context.period + '-01'), period_end=cutoff,
            monthly_ordinary_wage=values['monthly_ordinary_wage'], wage_reference_month=context.period,
            week_start_weekday=values['week_start_weekday'], days=values['days'],
            standard_cash_scope_confirmed=True, ordinary_wage_confirmed=True, classification_confirmed=True))
        rules = calculation_rules.catalog('work')
        round_unit = calculation_rules.load()['parameters']['rounding_unit']
    except (calculation_rules.RulesUnavailable, calculation_data.DataUnavailable, work_allowance.ReviewNeeded) as error:
        return allowance_hold(str(error) or '원장 또는 계산 기준을 확인해야 해요.')
    except (ValidationError, KeyError, TypeError, ValueError):
        return allowance_hold('인정시간·근무 구분·통상임금의 적용 범위를 확인해야 해요.',
                              [('계산 범위', '1일·주 기준, 승인 시간, 야간·휴일 구분')])

    amounts = {key: Fraction(int(value['amount']['numerator']), int(value['amount']['denominator']))
               for key, value in result['components'].items()}
    expected = {'연장': amounts['overtime'], '야간': amounts['night'],
                '휴일': amounts['holiday_within_8'] + amounts['holiday_over_8']}
    payments = {row['kind']: row['amount'] for row in paid}
    rows, compare = [], {}
    for kind in KINDS:
        estimate = work_allowance.rounded_won(expected[kind], round_unit)
        payment = payments.get(kind)
        delta = payment - estimate if payment is not None else None
        compare[kind] = dict(estimate=estimate, payment=payment, delta=delta)
        rows.append((kind, work.won(estimate), work.won(payment), work.won(delta),
                     '지급내역 미확인' if payment is None else '참고액과 일치' if not delta else '차이 확인 · 담당자 검토'))
    reply = work.answer('수당 지급내역 검증',
        f'{context.period}-01부터 {cutoff}까지 같은 기간을 대조했어요. 한전 공개 규정의 참고 계산이며 실제 지급 확정은 급여 담당자 확인이 필요합니다.',
        tables=[work.grid('확인한 계산 입력', ('항목', '값'), [
                    ('월 통상임금', work.won(int(values['monthly_ordinary_wage']))),
                    ('근태 마감', snapshot['through']), ('대조 종료일', str(cutoff)),
                    ('반올림 가정', f'수당 종류별 {round_unit}원 반올림')]),
                work.grid('수당 대조표', ('분류', '원문 기준 참고액', '기록된 지급', '차이(지급−계산)', '확인 결과'), rows)],
        sources=[work.basis(work.DB + ' · 승인 근태·통상임금·수당 지급내역'), *work.rule_links(rules)],
        review_status='reference_compared', snapshot_id=snapshot['snapshot_id'],
        company='KEPCO', ktcs_applicable=False, human_approved=False,
        followups=['야간근무 수당 신청서 작성해줘', '연장·야간·휴일수당 지급 기준을 알려줘'])
    if investigation:
        reply['_inspection'] = {**review, 'compare': compare, 'start': context.period + '-01',
                                'end': str(cutoff), 'days': result['details'], 'rule_revision': rules['revision']}
    return reply


def reference_fields(missing, values, approved_days):
    """Accept missing minutes from the employee as reference values on approved days."""
    supported = {'actual_minutes', 'night_minutes', 'overtime_minutes'}
    fields = {}
    for field in missing:
        parts = field['path'].split('.')
        if len(parts) != 3 or parts[-1] not in supported:
            continue
        key = parts[-1]
        day = values['days'][int(parts[1])]
        if day['worked_on'] not in approved_days or day['day_type'] not in {'workday', 'holiday'}:
            continue
        if key == 'actual_minutes':
            low = max(1, day['night_minutes'] or 0, day['overtime_minutes'] or 0)
            high = field['maximum']
        else:
            if day['actual_minutes'] is None:
                continue
            low = 0
            high = 0 if day['day_type'] == 'holiday' and key == 'overtime_minutes' else min(field['maximum'], day['actual_minutes'])
        code = day['worked_on'] + ':' + key
        fields[code] = dict(key=code, path=field['path'], label=field['label'], min=low, max=high)
    return fields


def tax_check(context):
    years = {int(match) for match in YEAR.findall(context.question)}
    if len(years) > 1:
        return work.answer('연말정산 제출자료 확인', '귀속연도를 하나씩 지정해 주세요.', attachment='tax')
    year = next(iter(years), context.as_of.year - 1)
    submissions = context.records('tax_submissions', default={})
    rows = submissions.get(str(year), context.records('tax') if year == 2025 else [])
    if not rows:
        return work.answer('연말정산 제출자료 확인', f'{year}년 귀속 접수 내역은 미확인입니다. 서류를 첨부하면 읽은 항목과 누락 상태를 점검할 수 있어요.',
            sources=[work.basis(work.DB + ' · 연도별 접수 기록')], attachment='tax',
            followups=[TAX_FOLLOWUP], review_status='needs_confirmation')
    return work.answer('연말정산 제출자료 확인',
        f'{year}년 귀속 항목별 시연 접수 상태입니다. 첨부 점검은 접수 상태를 변경하지 않으며 공제 가능 여부·세액·진위는 담당자 확인이 필요합니다.',
        tables=[work.grid('공제 자료 확인', ('항목', '상태', '확인 사항'), rows)],
        sources=[work.basis(work.DB + ' · 연도별 시연 연말정산 자료 목록')],
        draft=store.make_draft('tax_check', dict(year=year, checks='\n'.join(' · '.join(row) for row in rows))),
        attachment='tax', followups=[TAX_FOLLOWUP], review_status='needs_confirmation')


def compact(value):
    return re.sub(r'\s+', '', value)


def tax_document_reply(context, extracted, requested_year=None):
    """Inspect explicit filing labels only; a mentioned receipt is not a verified filing."""
    text = extracted['text']
    years = {int(a or b) for a, b in DOCUMENT_YEAR.findall(text)}
    issues = []
    if not extracted['extraction_complete']:
        issues.append(('읽기 상태', '읽지 못한 페이지가 있어 전체 서류 확인 필요'))
    if len(years) != 1:
        issues.append(('귀속연도', '서류에 귀속연도를 하나로 기재해 주세요.'))
    year = next(iter(years)) if len(years) == 1 else None
    if requested_year is not None:
        if year is not None and year != requested_year:
            issues.append(('귀속연도 불일치', f'선택 {requested_year}년 · 서류 {year}년'))
        elif not years:
            year = requested_year
            issues = [row for row in issues if row[0] != '귀속연도']
    if year is not None and not 2000 <= year <= context.as_of.year:
        issues.append(('귀속연도', '확인 가능한 귀속연도를 입력해 주세요.'))

    aliases = {compact(alias): label for label, entries in TAX_ITEMS.items() for alias in entries}
    claims = set()
    claims_seen = False
    observations = {}
    for line in text.splitlines():
        match = re.fullmatch(r'\s*([^:：]+)\s*[:：]\s*(.*?)\s*', line)
        if not match:
            continue
        label, value = compact(match[1]), match[2]
        if label in {'신청항목', '공제신청항목'}:
            claims_seen = True
            for item in re.split(r'[,，·、/;]|\s+및\s+', value):
                item = compact(item)
                if item in {'없음', '해당없음'}:
                    continue
                if item in aliases:
                    claims.add(aliases[item])
                elif item:
                    issues.append(('신청 항목', '알아보지 못한 항목은 담당자 확인 필요: ' + item[:60]))
        elif label in aliases:
            observations.setdefault(aliases[label], set()).add(compact(value))
    if not claims_seen:
        issues.append(('신청 항목', '신청 항목: 의료비, 기부금처럼 확인할 항목을 기재해 주세요.'))
    rows = []
    for label in TAX_ITEMS:
        states = observations.get(label, set())
        required = label in {'근로소득 기본자료', '공제 신청 내역'} or label in claims
        if not states and not required:
            continue
        if len(states) > 1:
            state, note = '상충 표기', '동일 항목의 제출 상태가 여러 개입니다.'
        elif not states:
            state, note = '기재 미확인', '신청 항목의 자료와 제출 상태를 확인해 주세요.'
        else:
            value = next(iter(states))
            if value in RECEIVED:
                state, note = '제출 표기 확인', '서류의 표기만 확인 · 원본·진위·접수 원장 별도 확인'
            elif value in MISSING:
                state, note = '미제출 표기', '해당 항목 신청 시 보완할 자료를 확인해 주세요.'
            elif value in {'해당없음', '비대상'}:
                state, note = ('신청과 표기 불일치', '신청 항목인데 해당 없음으로 표기됐습니다.') if required else ('해당 없음 표기', '신청 대상 여부는 담당자 확인')
            else:
                state, note = '상태 미확인', '제출·미제출·해당 없음 등 제출 상태를 확인해 주세요.'
        rows.append((label, state, note))
    unresolved = issues or any(row[1] not in {'제출 표기 확인', '해당 없음 표기'} for row in rows)
    summary = [('귀속연도', str(year) if year is not None else '미확인'), *issues]
    can_draft = year is not None and not any('귀속연도' in label or label == '읽기 상태' for label, _ in issues)
    checks = '\n'.join(' · '.join(row) for row in rows)
    if issues:
        checks += '\n' + '\n'.join(label + ': ' + note for label, note in issues)
    if len(checks) > 1600:
        can_draft = False
        unresolved = True
        summary.append(('확인표 분량', '점검 내용을 줄이지 않았습니다. 신청 항목별로 파일을 나눠 주세요.'))
    return work.answer('연말정산 서류 점검',
        ('보완하거나 담당자에게 확인할 항목이 있어요.' if unresolved else '제출 상태의 기재를 확인했어요. 담당자 검토를 진행해 주세요.')
        + ' 기재 내용 점검용이며 공제 가능 여부·세액·진위·공식 접수는 담당자 확인이 필요합니다.',
        tables=[work.grid('점검 기준', ('항목', '확인 사항'), summary),
                work.grid('첨부 서류의 제출 표기', ('항목', '상태', '확인 사항'), rows)],
        sources=[work.basis('첨부 파일 · 로컬 추출·개인정보 마스킹 · 접수 원장 미변경')],
        draft=store.make_draft('tax_check', dict(year=year, checks=checks,
                    note='기재 내용 점검용입니다. 공제 요건·세액·서류 진위·공식 접수는 담당자 확인이 필요합니다.')) if can_draft else None,
        attachment='tax', excerpt=text[:6000], followups=[TAX_FOLLOWUP],
        review_status='needs_confirmation' if unresolved else 'ready_for_reviewer',
        document_sha256=extracted['sha256'])
