"""Resume a bounded, owner-scoped D01-06 allowance investigation."""
from dataclasses import dataclass
import re
from uuid import uuid4

from fastapi import HTTPException

from . import hr_employee_work as work, hr_identity, hr_payroll, hr_preflight, hr_work_store as store


TEMPLATE = 'payroll_inquiry'
TITLE = '근무수당 차이 조사'
RESUME_QUESTION = '수당 차이 조사 이어서 해줘'
START_QUESTION = '이번 달 근무수당 차이 조사해줘'
PREFIX = 'payroll_investigation:'
LATEST = 'payroll_investigation_latest'
DRAFT = 'payroll_investigation_draft:'
PAY = re.compile(r'수당|시간\s*외\s*근무\s*급여')
OUTSIDE = re.compile(r'연차|연가|휴가\s*보상|출장\s*수당|퇴직\s*수당|가족\s*수당')
POLICY = re.compile(r'(?:규정|기준|산식|가산율|방법|절차)(?:상|은|는|을|를|이|가)?\s*(?:알려|설명|어떻|뭐|무엇|어디)')
DIFFERENCE = re.compile(r'차이|차액|덜\s*(?:들어|받|지급)|적게\s*(?:들어|받|지급)|다르면|(?:금액|수당|지급액).{0,10}(?:달라|다르|이상해|안\s*맞)|누락|과소|과다')
INQUIRY = re.compile(r'문의(?:서|\s*초안)?(?:도|를|을)?\s*(?:만들|작성|준비|등록|제출|보내)|(?:초안|급여\s*확인\s*요청서)(?:도|를|을)?\s*(?:만들|작성|준비)')
NEGATED = re.compile(r'문의.{0,15}(?:하지\s*마|하지\s*말|빼|빼고|없이|말고|안\s*해)|초안.{0,12}(?:만들지|작성하지)')
RESUME = re.compile(r'(?:근무\s*)?수당\s*(?:차이\s*)?조사\s*(?:를\s*)?(?:이어서|계속|자료\s*다시\s*확인)(?:\s*(?:해\s*줘|해\s*주세요|해|요))?[.!?\s]*$')
MONTH = re.compile(r'(?<!\d)(?:(20\d{2})\s*(?:년\s*|[-./]\s*)(\d{1,2})(?:\s*월|(?![\d.]))|(\d{1,2})\s*월)(?!\d)')
RELATIVE = re.compile(r'지난\s*달|전월|이번\s*달|당월')
MINUTES = re.compile(
    r'(?:(?:야간|연장|실근무|실제\s*근무)(?:\s*근무)?\s*시간(?:은|이|는)?\s*[:：]?\s*)?'
    r'(?:(?P<hours>\d{1,2})\s*시간(?:\s*(?P<extra>\d{1,2})\s*분)?|(?P<minutes>\d{1,4})\s*분?)'
    r'(?:\s*(?:이야|이에요|예요|입니다|으로|로|정도))?[.!\s]*$')


@dataclass(frozen=True)
class Goal:
    period: str
    kinds: tuple[str, ...]
    want_draft: bool


def command(question):
    q = hr_preflight.normalize(question)
    if RESUME.fullmatch(q):
        return 'resume'
    if not PAY.search(q) or OUTSIDE.search(q) or POLICY.search(q):
        return None
    if '조사' in q or (DIFFERENCE.search(q) and (INQUIRY.search(q) or re.search(r'확인|검증|대조|알아봐|비교|적게|덜\s*들어', q))):
        return 'start'
    return None


def plan(question, period, today):
    q = hr_preflight.normalize(question)
    candidates = set()
    for year, month, single_month in MONTH.findall(q):
        target_month = int(month or single_month)
        if not 1 <= target_month <= 12:
            raise HTTPException(422, '조회 기준월은 1월부터 12월까지 입력해 주세요.')
        candidates.add(f'{int(year or today.year):04d}-{target_month:02d}')
    for relative in RELATIVE.findall(q):
        if re.search(r'지난|전월', relative):
            month, year = (today.month - 1, today.year) if today.month > 1 else (12, today.year - 1)
            candidates.add(f'{year:04d}-{month:02d}')
        else:
            candidates.add(today.strftime('%Y-%m'))
    if len(candidates) > 1:
        raise HTTPException(422, '수당 차이 조사는 지급 기준월을 한 달씩 알려 주세요.')
    selected = next(iter(candidates), period or today.strftime('%Y-%m'))
    kinds = hr_payroll.requested_allowance_kinds(q) or hr_payroll.KINDS
    return Goal(selected, kinds, bool(INQUIRY.search(q) and not NEGATED.search(q)))


def parse_minutes(text, pending):
    q = hr_preflight.normalize(text)
    value = MINUTES.fullmatch(q)
    if not value or (value['extra'] and int(value['extra']) > 59):
        raise HTTPException(422, '확인할 시간만 입력해 주세요. 예: 120분, 2시간 30분.')
    for prefix, field in (('야간', 'night_minutes'), ('연장', 'overtime_minutes'), ('실', 'actual_minutes')):
        if q.startswith(prefix) and not pending['key'].endswith(field):
            raise HTTPException(422, '현재 확인 중인 항목은 ' + pending['label'] + '입니다.')
    result = int(value['minutes'] or 0) + 60 * int(value['hours'] or 0) + int(value['extra'] or 0)
    if not pending['min'] <= result <= pending['max']:
        raise HTTPException(422, f"{pending['label']}은 {pending['min']}~{pending['max']}분 범위로 확인해 주세요.")
    return result


def with_period(context, period):
    return work.WorkContext(context.session, context.identity, '', period, context.as_of)


def load(context, investigation_id, conn):
    return store.records(context.identity, PREFIX + investigation_id, conn=conn, default={})


def latest(context, conn):
    return store.records(context.identity, LATEST, conn=conn, default='')


def item_row(context, draft_id, conn):
    if not draft_id:
        return None
    return conn.execute('SELECT * FROM hr_work_item WHERE owner=? AND id=? AND template=?',
                        (context.identity['id'], draft_id, TEMPLATE)).fetchone()


def inspect(context, state, conn):
    ctx = with_period(context, state['period'])
    reply = hr_payroll.allowance_check(ctx, investigation=True, provided=state.get('provided'),
                                      basis_revision=state.get('basis_revision'), conn=conn)
    return reply, reply.pop('_inspection', {})


def disposition(inspection, kinds):
    if 'compare' not in inspection:
        return 'waiting_input' if inspection.get('pending') else 'waiting_record'
    selected = [inspection['compare'][kind] for kind in kinds]
    if any(row['payment'] is None for row in selected):
        return 'waiting_record'
    return 'difference' if any(row['delta'] for row in selected) else 'matched'


def draft_values(inspection, kinds):
    facts = []
    for kind in kinds:
        row = inspection['compare'][kind]
        facts.append(f"{kind}수당 · 참고액 {work.won(row['estimate'])} / 시연 지급액 {work.won(row['payment'])} / 차이 {work.won(row['delta'])}")
    if inspection['inputs']:
        facts.append('본인 입력 참고값 · ' + ', '.join(f"{row['label']} {row['minutes']}분" for row in inspection['inputs']))
    facts.append('한전 공개 규정 참고 계산 · 급여 처리 내역과 차이 원인 확인을 요청합니다.')
    return dict(start=inspection['start'], end=inspection['end'], work_kind='·'.join(kinds), comparison='\n'.join(facts))


def differences_table(reply, inspection, kinds):
    if 'compare' not in inspection:
        return
    reply['tables'][-1]['rows'] = [row for row in reply['tables'][-1]['rows'] if row[0] in kinds]
    rows = []
    for day in inspection['days']:
        counts = {'연장': day['overtime'], '야간': day['night'], '휴일': day['holiday_within_8'] + day['holiday_over_8']}
        typed = any(row['label'].startswith(day['worked_on']) for row in inspection['inputs'])
        if any(counts[kind] for kind in kinds) or typed:
            rows.append([day['worked_on'], *(str(counts[kind]) + '분' for kind in kinds), '본인 입력 포함' if typed else '승인 근태'])
    if rows:
        reply['tables'].append(work.grid('날짜별 계산 근거', ('근무일', *kinds, '입력 출처'), rows))


def show(context, state, reply, inspection, conn, *, refreshed_input=False):
    status = state['status']
    item = item_row(context, state['draft_id'], conn)
    draft = None
    tables = []
    text = reply['text']
    if status == 'matched':
        text = '선택한 수당의 참고액과 시연 지급액이 일치해요.'
    elif status == 'difference':
        text = '참고액과 기록된 지급액에 차이가 있어요. 아래 기간과 계산에 포함한 근무일을 확인해 주세요.'
        if state['draft_id']:
            text += ' 급여 담당자에게 보낼 확인 요청 초안을 준비했어요.'
            values = state['fields']
            if item:
                stored = store.view(item, conn, fields=True)
                values = {**values, 'note': stored['values'].get('note', '')}
            draft = store.make_draft(TEMPLATE, values)
            draft.update(id=state['draft_id'], revision=item['revision'] if item else 0)
    elif status == 'waiting_input':
        text = f"{state['pending']['label']}이 빠져 있어요. 확인한 시간을 알려주면 본인 입력 참고값으로 계산을 이어갈게요."
    elif inspection.get('compare'):
        unknown = '·'.join(kind for kind in state['kinds'] if inspection['compare'][kind]['payment'] is None)
        text = f'{unknown}수당의 지급 기록을 확인해야 차액을 비교할 수 있어요. 기록을 확인한 후 다시 조회해 주세요.'
    if inspection.get('inputs'):
        text += ' 본인 입력 참고값이 포함돼 있어요. 급여 담당자가 인정 여부를 확인해야 합니다.'
        tables.append(work.grid('본인 입력 참고값', ('항목', '입력 시간'),
                                [(row['label'], str(row['minutes']) + '분') for row in inspection['inputs']]))
    if refreshed_input:
        text = '자료가 갱신되어 방금 입력 대신 최신 기록을 다시 확인했어요. ' + text
    differences_table(reply, inspection, state['kinds'])
    pending = state['pending']
    return work.answer(TITLE, text, tables=[*tables, *reply['tables']], sources=reply['sources'], draft=draft,
        payroll_investigation=dict(id=state['id'], revision=state['revision'], period=state['period'], kinds=state['kinds'],
            status='draft_ready' if draft else status, pending={k: pending[k] for k in ('label', 'min', 'max')} if pending else None),
        company='KEPCO', ktcs_applicable=False, human_approved=False, llm_calls=0)


def filed(context, state, conn):
    row = item_row(context, state.get('draft_id'), conn)
    if row and row['status'] in {'submitted', 'approved', 'cancelled'}:
        return work.answer(TITLE, '기존 급여 확인 요청의 시연 처리 상태를 불러왔어요.',
            payroll_investigation=dict(id=state['id'], revision=state['revision'], period=state['period'], kinds=state['kinds'],
                                       status='filed', pending=None), items=[store.view(row, conn, fields=False)], llm_calls=0)
    return None


def advance(context, state, conn, *, answer=None, want_draft=False):
    if result := filed(context, state, conn):
        return result
    reply, inspection = inspect(context, state, conn)
    refreshed = False
    if answer is not None:
        if not state.get('pending'):
            raise HTTPException(409, '현재 조사에 입력을 기다리는 시간이 없어요. 조사 상태를 다시 확인해 주세요.')
        if state['pending'] != inspection.get('pending') or state.get('basis_revision') != inspection.get('revision'):
            refreshed = True
        else:
            minutes = parse_minutes(answer, state['pending'])
            state = {**state, 'provided': {**state['provided'], state['pending']['key']: minutes}}
            reply, inspection = inspect(context, state, conn)
            if minutes != inspection.get('used', {}).get(state['pending']['key']):
                raise HTTPException(422, '입력한 시간이 승인된 실근무 범위와 맞는지 확인해 주세요.')
    status = disposition(inspection, state['kinds'])
    wants = state['want_draft'] or want_draft
    fields = draft_values(inspection, state['kinds']) if status == 'difference' and wants else {}
    basis = inspection.get('revision')
    draft_id = None
    if fields:
        unchanged = fields == state.get('fields') and basis == state.get('basis_revision')
        draft_id = state.get('draft_id') if unchanged else None
        draft_id = draft_id or uuid4().hex
    updated = {**state, 'basis_revision': basis, 'provided': inspection.get('used', {}), 'pending': inspection.get('pending'),
               'status': status, 'want_draft': wants, 'draft_id': draft_id, 'fields': fields}
    if updated != load(context, state['id'], conn):
        updated['revision'] += 1
        store.save_record(conn, context.identity['id'], PREFIX + state['id'], updated)
        if draft_id and draft_id != state.get('draft_id'):
            store.save_record(conn, context.identity['id'], DRAFT + draft_id, state['id'])
    store.save_record(conn, context.identity['id'], LATEST, state['id'])
    return show(context, updated, reply, inspection, conn, refreshed_input=refreshed)


def start(context, goal=None):
    with store.connection(write=True) as conn:
        if goal is None:
            investigation_id = latest(context, conn)
            if not investigation_id:
                return work.answer(TITLE, '이어갈 조사가 없어요. 확인할 수당과 기준월을 알려 주세요.', followups=[START_QUESTION])
            return advance(context, load(context, investigation_id, conn), conn)
        key = 'payroll_investigation_goal:' + goal.period + ':' + '-'.join(goal.kinds)
        investigation_id = store.records(context.identity, key, conn=conn, default='')
        state = load(context, investigation_id, conn) if investigation_id else {}
        if not state:
            investigation_id = uuid4().hex
            state = dict(id=investigation_id, period=goal.period, kinds=list(goal.kinds), want_draft=goal.want_draft,
                         revision=0, provided={})
            store.save_record(conn, context.identity['id'], key, investigation_id)
        return advance(context, state, conn, want_draft=goal.want_draft)


def continue_investigation(context, investigation_id, revision, *, answer=None, want_draft=False):
    with store.connection(write=True) as conn:
        state = load(context, investigation_id, conn)
        if not state:
            raise HTTPException(404, '로그인한 본인의 수당 조사를 찾지 못했어요.')
        if state['revision'] != revision:
            raise HTTPException(409, '조사 내용이 바뀌었어요. ‘수당 차이 조사 이어서 해줘’로 확인해 주세요.')
        if want_draft and state['status'] != 'difference':
            raise HTTPException(409, '차액을 확인한 뒤 급여 확인 요청 초안을 준비할 수 있어요.')
        return advance(context, state, conn, answer=answer, want_draft=want_draft)


def validate_draft(context, item_id, values, conn=None):
    if conn is None:
        with store.connection() as reader:
            return validate_draft(context, item_id, values, reader)
    investigation_id = store.records(context.identity, DRAFT + item_id, conn=conn, default='')
    state = load(context, investigation_id, conn)
    if not state or state.get('draft_id') != item_id or state.get('status') != 'difference':
        return ['현재 조사 결과에서 연 본인 초안을 다시 확인해 주세요.']
    if any(values.get(key) != value for key, value in state['fields'].items()):
        return ['비교 기간·종류·계산 근거는 조사 결과와 같아야 해요. 보완 내용은 비고에 적어 주세요.']
    _, inspection = inspect(context, state, conn)
    if (inspection.get('revision') != state['basis_revision'] or disposition(inspection, state['kinds']) != 'difference'
            or draft_values(inspection, state['kinds']) != state['fields']):
        return ['사용한 급여·근태 자료나 계산 기준이 바뀌었어요. 조사를 이어서 최신 초안을 확인해 주세요.']
    return []
