"""Local employee lifecycle rules for the fictional HR system."""
from datetime import date, timedelta
from . import hr_work_store as store

TRANSITIONS = {'leave_of_absence', 'return_to_work', 'resignation'}
LEAVE_TYPES = {'개인휴직', '질병휴직', '육아휴직', '가족돌봄휴직'}
OFFBOARDING_TASKS = (('업무 계정 회수', 'IT 권한 담당'), ('지급 장비·출입증 반납', '총무·자산 담당'),
                     ('인수인계 확인', '소속 부서'))


def ledger(context, conn=None):
    return context.records('lifecycle', conn=conn, default={})


def absences(context, conn=None):
    return ledger(context, conn).get('absences', [])


def effective_end(row):
    return (date.fromisoformat(row['return_on'])-timedelta(days=1)).isoformat() if row.get('return_on') else row['end']


def return_target(records, kind, day):
    return next((row for row in records if row['kind']==kind and not row.get('return_on')
                 and row['start']<day<=str(date.fromisoformat(row['end'])+timedelta(days=1))),None)


def conflicts(context, start, end, conn=None):
    return [dict(start=row['start'],end=effective_end(row),title=row['kind'])
            for row in absences(context,conn) if row['start']<=end and effective_end(row)>=start]


def validate(context, template, values, conn=None, *, exclude_item=''):
    if conn is None:
        with store.connection() as reader:
            return validate(context,template,values,reader,exclude_item=exclude_item)
    from .hr_employee_work import active_leave

    state=ledger(context,conn)
    today=str(context.as_of)
    resignation=state.get('resignation')
    records=state.get('absences',[])
    if template=='resignation':
        day=values['day']
        if resignation or day<today:
            return '이미 승인된 사직 내역이 있거나, 퇴사 예정일이 지났어요.'
        if any(effective_end(row)>=day for row in records):
            return '퇴사 예정일 이후와 겹치는 휴직 기록을 먼저 정리해 주세요.'
        if any(row['end']>=day for row in active_leave(context,conn,exclude_item)):
            return '퇴사 예정일과 겹치는 기존 휴가 신청을 먼저 확인해 주세요.'
        return None
    kind=values['leave_kind'].replace(' ','')
    if kind not in LEAVE_TYPES:
        return '시연 휴직 유형은 개인휴직·질병휴직·육아휴직·가족돌봄휴직 중에서 선택해 주세요.'
    if template=='return_to_work':
        if values['day']<today or not return_target(records,kind,values['day']):
            return '복직일에 해당하는 본인의 승인된 휴직 기록을 확인해 주세요.'
        return None
    start,end=values['start'],values['end']
    if start<today or (resignation and resignation['day']<=end):
        return '휴직 기간이 지났거나 퇴사 예정일과 겹쳐요.'
    if conflicts(context,start,end,conn):
        return '승인된 휴직 기간과 겹쳐요.'
    if any(row['start']<=end and row['end']>=start for row in active_leave(context,conn,exclude_item)):
        return '기존 휴가 또는 휴직 신청과 날짜가 겹쳐요.'
    return None


def apply(context, template, values, item_id, conn):
    state=ledger(context,conn)
    records=state.setdefault('absences',[])
    if template=='resignation':
        state['resignation']=dict(day=values['day'],request_id=item_id,
            tasks=[dict(task=task,team=team,state='시연 업무 요청 등록') for task,team in OFFBOARDING_TASKS])
    elif template=='leave_of_absence':
        records.append(dict(kind=values['leave_kind'].replace(' ',''),start=values['start'],end=values['end'],request_id=item_id))
    else:
        row=return_target(records,values['leave_kind'].replace(' ',''),values['day'])
        row.update(return_on=values['day'],return_request_id=item_id)
    store.save_record(conn,context.identity['id'],'lifecycle',state)
