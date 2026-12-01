"""Owner-scoped absence preparation and actual local follow-up task records.

Task registration is not a notice sent to a department or a change to accounts,
payroll, benefits or real employee systems. Eligibility remains HR review work.
"""
from datetime import date, timedelta
import json
import re

from fastapi import HTTPException

from . import hr_lifecycle, hr_leave_workflow, hr_work_store as store


TEMPLATES = {'leave_of_absence', 'return_to_work'}
NOTICE = '로컬 시연 업무입니다. 휴직 자격·증빙 효력·급여·실제 권한 변경은 인사 및 담당 부서 확인이 필요합니다.'


def apply(context, item, values, conn):
    key = item['id']
    actions = context.records('local_actions', conn=conn, default={})
    calendar = context.records('calendar', conn=conn)
    if item['template'] == 'leave_of_absence':
        start, end = date.fromisoformat(values['start']), date.fromisoformat(values['end'])
        definitions = [('handover', '휴직 전 인수인계 확인', '소속 부서', start-timedelta(days=1), 'prepare'),
                       ('hr-proof', '휴직 요건·증빙 최종 확인', '인사 담당', start, 'prepare'),
                       ('payroll', '휴직 기간 급여·복지 처리 확인', '급여 담당', start, 'prepare'),
                       ('access', '휴직 중 권한 유지·변경 검토', 'IT 권한 담당', start, 'prepare'),
                       ('return-plan', '복직 예정일 사전 확인', '인사 담당', max(start,end-timedelta(days=7)), 'return_prepare')]
        event = dict(id='absence:'+key, start=values['start'], end=values['end'], title='휴직 · 시연 승인',
                     blocks=True, source='ABSENCE_APPROVAL', request_id=key)
        calendar = [row for row in calendar if row.get('id') != event['id']]+[event]
    else:
        record = next((row for row in hr_lifecycle.absences(context,conn) if row.get('return_request_id') == key), None)
        if not record:
            raise HTTPException(409, '복직 승인과 연결된 본인 휴직 기록을 확인하지 못했어요.')
        day = date.fromisoformat(values['day'])
        definitions = [('access-return', '복직 권한 복구 요청 확인', 'IT 권한 담당', day, 'return_followup'),
                       ('team-return', '업무 복귀·담당 업무 확인', '소속 부서', day, 'return_followup'),
                       ('education-return', '복직 후 변경사항·교육 확인', '교육 담당', day, 'return_followup')]
        for row in calendar:
            if row.get('id') == 'absence:'+record['request_id']:
                row['end'] = hr_lifecycle.effective_end(record)
        event = dict(id='return:'+key,start=str(day),end=str(day),title='복직일 · 시연 승인',
                     blocks=False,source='RETURN_APPROVAL',request_id=key)
        calendar = [row for row in calendar if row.get('id') != event['id']]+[event]
    for suffix, title, team, day, phase in definitions:
        actions[key+':'+suffix] = dict(title=title,team=team,day=str(day),phase=phase,
                                     state='시연 업무 요청 등록',request_id=key)
    store.save_record(conn,context.identity['id'],'local_actions',actions)
    store.save_record(conn,context.identity['id'],'calendar',calendar)


def parent_for(context, row, conn):
    if row['template'] == 'leave_of_absence':
        return row
    values = json.loads(row['fields'])
    records = hr_lifecycle.absences(context,conn)
    target = next((record for record in records if record.get('return_request_id') == row['id']), None)
    if target is None and values.get('day') and values.get('leave_kind'):
        target = hr_lifecycle.return_target(records,values['leave_kind'].replace(' ',''),values['day'])
    if not target:
        return None
    return store.owned(conn,context.identity,target['request_id'])


def inspect(context, item_id, conn=None):
    from . import hr_employee_work as work
    if conn is None:
        with store.connection() as reader:
            return inspect(context,item_id,reader)
    current = store.owned(conn,context.identity,item_id)
    if current['template'] not in TEMPLATES:
        raise HTTPException(404, '휴직·복직 신청에서 제공하는 진행 화면입니다.')
    parent = parent_for(context,current,conn)
    base = dict(kind='absence_journey',item_id=item_id,revision=current['revision'],application_status=current['status'],synthetic=True,
                access_scope='SELF',external_system_connected=False,eligibility_verified=False,
                notice=NOTICE,steps=[],tasks=[],can_return=False,can_handover=False)
    if parent is None:
        return dict(base,status='needs_review',text='신청한 복직일과 연결되는 본인의 승인 휴직을 확인해 주세요.')
    values = json.loads(parent['fields'])
    approved = parent['status'] == 'approved'
    record = next((row for row in hr_lifecycle.absences(context,conn) if row['request_id'] == parent['id']), None)
    actions = context.records('local_actions',conn=conn,default={})
    related = {parent['id']}
    returning = None
    if record and record.get('return_request_id'):
        related.add(record['return_request_id'])
        returning = conn.execute('SELECT * FROM hr_work_item WHERE id=? AND owner=?',
                                 (record['return_request_id'],context.identity['id'])).fetchone()
    elif record:
        for candidate in conn.execute("SELECT * FROM hr_work_item WHERE owner=? AND template='return_to_work' AND status IN ('draft','submitted','returned') ORDER BY updated_at DESC,rowid DESC",(context.identity['id'],)):
            supplied = json.loads(candidate['fields'])
            if supplied.get('day') and supplied.get('leave_kind') and hr_lifecycle.return_target([record],supplied['leave_kind'].replace(' ',''),supplied['day']):
                returning = candidate
                break
    tasks = [dict(id=key,**task) for key,task in actions.items() if task.get('request_id') in related]
    pending = sum(task['state'] != '시연 처리 완료' for task in tasks)
    calendar = context.records('calendar',conn=conn)
    calendar_ok = bool(record) and any(row.get('id') == 'absence:'+parent['id']
                        and row['start'] == record['start'] and row['end'] == hr_lifecycle.effective_end(record) for row in calendar)
    missing = work.missing_fields('leave_of_absence',values)
    state = 'return_approved' if returning and returning['status'] == 'approved' else 'approved' if approved else parent['status']
    steps = [dict(key='prepare',title='신청 정보 준비',state='waiting' if missing else 'done',
                  detail='확인할 항목: '+', '.join(missing) if missing else '유형·기간·명시한 신청 사유 확인'),
             dict(key='approval',title='인사 시연 검토·승인',state='done' if approved else 'waiting',
                  detail='시연 승인 · 조직의 최종 자격 승인과 구분' if approved else store.STATUS[parent['status']]),
             dict(key='tasks',title='담당 부서 후속 업무',state='done' if tasks and not pending else 'waiting',
                  detail=f'등록 {len(tasks)}건 · 처리 대기 {pending}건' if tasks else '시연 승인 후 준비·복직 업무 등록'),
             dict(key='calendar',title='휴직 일정 반영',state='done' if calendar_ok else 'error' if approved else 'waiting',
                  detail='승인 휴직 기간과 개인 일정 대조 완료' if calendar_ok else '승인 기록과 일정 대조 필요' if approved else '승인 후 시연 개인 일정 반영'),
             dict(key='return',title='복직 신청·시연 승인',state='done' if returning and returning['status']=='approved' else 'waiting',
                  detail=('승인 복직일: '+record['return_on']+' (미래 날짜는 예정일)' if returning and returning['status']=='approved'
                          else '복직 신청: '+store.STATUS[returning['status']] if returning else '승인 휴직 종료일을 확인해 복직 신청서를 준비합니다.'))]
    planned_return = str(date.fromisoformat(values['end'])+timedelta(days=1)) if values.get('end') else None
    return dict(base,status=state,parent_id=parent['id'],kind_label=values.get('leave_kind','미확인'),
                start=values.get('start'),end=values.get('end'),planned_return=planned_return,
                actual_return_on=record.get('return_on') if record else None,
                text='준비부터 복직까지 실제 저장한 시연 상태입니다.',steps=steps,tasks=tasks,
                can_return=bool(approved and record and not record.get('return_on') and not(returning and returning['status']=='submitted')),
                can_handover=approved,missing=missing)


def linked_draft(context, item_id, kind):
    from . import hr_employee_work as work
    with store.connection() as conn:
        row = store.owned(conn,context.identity,item_id)
        if row['template'] != 'leave_of_absence' or row['status'] != 'approved':
            raise HTTPException(409, '본인의 승인된 휴직 신청을 먼저 확인해 주세요.')
        values = json.loads(row['fields'])
        record = next((entry for entry in hr_lifecycle.absences(context,conn) if entry['request_id'] == item_id), None)
        if not record:
            raise HTTPException(409, '연결된 승인 휴직 원장이 없습니다.')
        if kind == 'return':
            if record.get('return_on'):
                raise HTTPException(409, '이미 복직 승인 기록이 있어요. 진행 상태를 확인해 주세요.')
            for candidate in conn.execute("SELECT * FROM hr_work_item WHERE owner=? AND template='return_to_work' AND status IN ('draft','submitted','returned') ORDER BY updated_at DESC,rowid DESC",(context.identity['id'],)):
                supplied = json.loads(candidate['fields'])
                if supplied.get('day') and supplied.get('leave_kind') and hr_lifecycle.return_target([record],supplied['leave_kind'].replace(' ',''),supplied['day']):
                    if candidate['status']=='submitted':
                        raise HTTPException(409, '연결된 복직 신청이 검토 대기 중입니다. 진행 상태를 확인해 주세요.')
                    draft = store.bound_draft(context.identity,dict(store.make_draft('return_to_work',supplied),id=candidate['id'],revision=candidate['revision']))
                    return work.answer('작성 중인 복직 신청서','기존에 작성하던 복직 신청서를 이어서 확인해 주세요. '+NOTICE,draft=draft,
                                       sources=[work.basis(work.DB+' · 본인의 승인 휴직 및 작성 기록')])
            template = 'return_to_work'
            supplied = dict(leave_kind=record['kind'],day=str(date.fromisoformat(record['end'])+timedelta(days=1)))
            text = '승인된 휴직 종료일의 다음 날을 시연 기본값으로 넣었습니다. 복직일과 사유를 확인한 뒤 기존 결재로 제출하세요.'
        else:
            template = 'handover'
            supplied = dict(day=str(date.fromisoformat(values['start'])-timedelta(days=1)))
            text = '인수인계 대상과 실제 담당 업무를 입력해 주세요. 내용과 완료 여부는 담당자가 확인합니다.'
    draft = store.bound_draft(context.identity,store.make_draft(template,supplied))
    return work.answer('복직 준비' if kind=='return' else '휴직 전 인수인계 준비',text+' '+NOTICE,draft=draft,
                       sources=[work.basis(work.DB+' · 본인의 승인 휴직 원장')])


def from_question(context):
    from . import hr_employee_work as work
    records = [row for row in store.listing(context.identity) if row['template'] == 'leave_of_absence'][:3]
    explicit = bool(work.date_mentions(context.question,context.as_of) or re.search(r'시작|신청서|도와|새로',context.question))
    if records and not explicit:
        return work.answer('휴직·복직 준비 현황','휴직 신청을 선택해 준비 업무와 복직 상태를 확인하세요. '+NOTICE,
                           items=records,followups=['새로 휴직 준비부터 복직까지 도와줘'])
    reply = work.template_draft(context,'leave_of_absence')
    reply['title'] = '휴직 준비부터 복직까지'
    reply['text'] += ' 휴직 내용 확인 → 시연 승인 → 부서 준비 업무 → 복직 신청 → 복직 후속 업무 순서로 이어집니다. '+NOTICE
    return reply


def alerts(context):
    tasks = context.records('local_actions',default={})
    cutoff = str(context.as_of+timedelta(days=14))
    return [dict(key='absence-task:'+key,title=task['title'],due=task['day'],status='시연 담당 업무 확인 필요')
            for key,task in tasks.items() if task.get('phase') in {'prepare','return_prepare','return_followup'}
            and task['state'] != '시연 처리 완료' and task['day'] <= cutoff]
