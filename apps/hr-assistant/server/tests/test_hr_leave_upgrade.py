"""Goal plans, transactional effects and absence-to-return workflow boundaries."""
from datetime import date
import json
import sqlite3

from fastapi import HTTPException
import pytest

from server import hr_absence_journey, hr_leave_execution, hr_work_store as store
from server.tests.test_hr_leave_workflow import baseline, clients, ask, values, preview, WORK


def balance(client):
    return ask(client,'내 연차 몇 개 남았어?')['result']['totals']['remaining_minutes']


def submit(client, draft, reason='개인 일정'):
    checked = preview(client,draft,reason=reason)
    assert checked['submittable'],checked['issues']
    result = client.post(WORK+'/items/'+draft['id']+'/submit',json={
        'revision':checked['item']['revision'],'confirmed':True}).raise_for_status().json()
    return result


def make_annual(client, text='12월 17일 오전 반차 신청서 작성해줘. 사유는 개인 일정'):
    return ask(client,text)['result']['draft']


def approve(item):
    return store.review(item['id'],item['revision'],'approved')


def execution(client, item):
    return client.get(WORK+'/items/'+item['id']+'/execution').raise_for_status().json()


def test_approval_commits_three_real_local_records_and_receipt_once(clients):
    client, other = clients(), clients('hr.b')
    before, other_before = balance(client),balance(other)
    item = submit(client,make_annual(client))
    waiting = execution(client,item)
    assert waiting['status']=='awaiting_approval' and waiting['impact']['debit_minutes']==240
    assert balance(client)==before
    result = approve(item)
    receipt = execution(client,result)
    assert receipt['status']=='completed' and all(row['state']=='done' for row in receipt['steps'])
    assert receipt['impact']['before_minutes']==before and receipt['impact']['after_minutes']==before-240
    assert receipt['external_system_connected'] is False
    assert balance(client)==before-240 and balance(other)==other_before
    assert other.get(WORK+'/items/'+item['id']+'/execution').status_code==404
    with pytest.raises(HTTPException):
        approve(item)
    assert balance(client)==before-240


def test_failed_secondary_write_rolls_back_approval_and_ledger_then_can_retry(clients,monkeypatch):
    client=clients()
    before=balance(client)
    item=submit(client,make_annual(client))
    original=hr_leave_execution.write_secondary
    def fail(*args):
        original(*args)
        raise sqlite3.OperationalError('simulated local adapter failure')
    monkeypatch.setattr(hr_leave_execution,'write_secondary',fail)
    with pytest.raises(HTTPException) as held:
        approve(item)
    assert held.value.status_code==503
    assert balance(client)==before
    assert client.get(WORK+'/items/'+item['id']).json()['status']=='submitted'
    with store.connection() as conn:
        assert conn.execute('SELECT count(*) FROM hr_leave_execution WHERE item=?',(item['id'],)).fetchone()[0]==0
    monkeypatch.setattr(hr_leave_execution,'write_secondary',original)
    approve(item)
    assert execution(client,item)['status']=='completed' and balance(client)==before-240


def test_drift_is_detected_and_confirmed_repair_does_not_change_ledger(clients):
    client,other=clients(),clients('hr.b')
    item=approve(submit(client,make_annual(client)))
    before=balance(client)
    with store.connection(write=True) as conn:
        owner=conn.execute('SELECT owner FROM hr_work_item WHERE id=?',(item['id'],)).fetchone()['owner']
        record=conn.execute("SELECT body FROM hr_work_data WHERE owner=? AND kind='calendar'",(owner,)).fetchone()
        calendar=[row for row in json.loads(record['body']) if row.get('id')!='leave:'+item['id']]
        store.save_record(conn,owner,'calendar',calendar)
    drift=execution(client,item)
    assert drift['status']=='needs_repair' and drift['repair_available']
    path=WORK+'/items/'+item['id']+'/execution/repair'
    assert client.post(path,json={'revision':item['revision'],'confirmed':False}).status_code==422
    assert other.post(path,json={'revision':item['revision'],'confirmed':True}).status_code==404
    repaired=client.post(path,json={'revision':item['revision'],'confirmed':True}).raise_for_status().json()
    assert repaired['status']=='completed' and repaired['repair_count']==1 and balance(client)==before
    again=client.post(path,json={'revision':item['revision'],'confirmed':True}).raise_for_status().json()
    assert again['repair_count']==1 and balance(client)==before


def test_changed_ledger_is_not_restored_by_secondary_repair(clients):
    client=clients()
    item=approve(submit(client,make_annual(client)))
    with store.connection(write=True) as conn:
        owner=conn.execute('SELECT owner FROM hr_work_item WHERE id=?',(item['id'],)).fetchone()['owner']
        data=json.loads(conn.execute("SELECT body FROM hr_work_data WHERE owner=? AND kind='approved_leave'",(owner,)).fetchone()['body'])
        data[item['id']][0]['quantity_minutes']+=30
        store.save_record(conn,owner,'approved_leave',data)
    assert execution(client,item)['status']=='needs_repair'
    response=client.post(WORK+'/items/'+item['id']+'/execution/repair',json={'revision':item['revision'],'confirmed':True})
    assert response.status_code==409 and '임의로 차감' in response.json()['detail']


def test_synced_half_day_does_not_block_opposite_half_day(clients):
    client=clients()
    approve(submit(client,make_annual(client)))
    afternoon=make_annual(client,'12월 17일 오후 반차 신청서 작성해줘. 사유는 개인 일정')
    checked=preview(client,afternoon)
    assert checked['submittable'],checked['issues']


def test_four_leave_days_can_produce_nine_demo_rest_days_without_writing(clients):
    client=clients('hr.b')
    before=balance(client)
    route=ask(client,'12월에 연차 4일로 길게 쉬는 계획 추천해줘')
    assert route['tool']=='work:leave_planner'
    plan=route['result']['planner']
    assert plan['status']=='ready' and 1<=len(plan['options'])<=3
    best=plan['options'][0]
    assert best['rest_days']==9 and best['leave_days']==4
    assert sum(day['kind']=='leave' for day in best['days'])==4
    assert best['debit_minutes']==1920 and plan['before_minutes']==before
    assert balance(client)==before
    draft=client.post(WORK+'/leave-plans/draft',json={
        'plan_token':plan['plan_token'],'option_id':best['id']}).raise_for_status().json()['draft']
    assert values(draft)['start']=='2026-12-21' and values(draft)['end']=='2026-12-24'
    assert not values(draft)['reason']
    assert client.get(WORK+'/items/'+draft['id']).status_code==404


def test_plan_choice_is_bound_to_owner_signature_and_current_records(clients):
    client,other=clients(),clients('hr.b')
    plan=client.post(WORK+'/leave-plans',json={'month':'2026-12','leave_days':4}).raise_for_status().json()['planner']
    payload={'plan_token':plan['plan_token'],'option_id':plan['options'][0]['id']}
    assert other.post(WORK+'/leave-plans/draft',json=payload).status_code==403
    assert client.post(WORK+'/leave-plans/draft',json={**payload,'plan_token':'x'+payload['plan_token']}).status_code==422
    with store.connection(write=True) as conn:
        owner=conn.execute("SELECT id FROM accounts WHERE username='hr.a'").fetchone()['id']
        calendar=json.loads(conn.execute("SELECT body FROM hr_work_data WHERE owner=? AND kind='calendar'",(owner,)).fetchone()['body'])
        calendar.append(dict(start='2026-12-21',end='2026-12-21',title='새 일정',blocks=True))
        store.save_record(conn,owner,'calendar',calendar)
    assert client.post(WORK+'/leave-plans/draft',json=payload).status_code==409


def test_unknown_month_and_missing_budget_are_explicit(clients):
    client=clients()
    result=client.post(WORK+'/leave-plans',json={'month':'2027-01','leave_days':4}).raise_for_status().json()['planner']
    assert result['status']=='needs_review' and not result['options']
    assert ask(client,'휴가 플래너 열어줘')['result']['planner']['status']=='input_required'
    assert ask(client,'다음 달 연차를 4일 써서 길게 쉬고 싶어')['result']['planner']['month']=='2026-12'


def test_absence_approval_registers_tasks_and_return_follows_authoritative_ledger(clients):
    client,other=clients(),clients('hr.b')
    before=balance(client)
    draft=ask(client,'12월 1일부터 3일까지 육아휴직 준비부터 복직까지 도와줘. 사유는 가족 돌봄')['result']['draft']
    pending=submit(client,draft,'가족 돌봄')
    path=WORK+'/items/'+pending['id']+'/journey'
    assert client.get(path).json()['tasks']==[]
    approved=approve(pending)
    journey=client.get(path).raise_for_status().json()
    assert journey['can_return'] and journey['planned_return']=='2026-12-04'
    assert len(journey['tasks'])==5 and journey['eligibility_verified'] is False
    assert other.get(path).status_code==404
    assert len(store.offboarding_tasks(approved['id']))==5
    assert client.post(WORK+'/items/'+pending['id']+'/execution/repair',
                       json={'revision':approved['revision'],'confirmed':True}).status_code==409
    returning=client.post(path+'/draft',json={'kind':'return'}).raise_for_status().json()['draft']
    assert values(returning)['day']=='2026-12-04' and not values(returning)['reason']
    returned=approve(submit(client,returning,'업무 복귀'))
    final=client.get(path).raise_for_status().json()
    assert final['status']=='return_approved' and final['actual_return_on']=='2026-12-04'
    assert len(final['tasks'])==8 and not final['can_return']
    assert len(store.offboarding_tasks(returned['id']))==3
    task=store.offboarding_tasks(returned['id'])[0]['task']
    store.offboarding_tasks(returned['id'],task)
    assert any(row['state']=='시연 처리 완료' for row in client.get(path).json()['tasks'])
    assert balance(client)==before
    assert client.post(path+'/draft',json={'kind':'return'}).status_code==409


def test_early_return_shortens_calendar_and_preserves_annual_leave_on_return_day(clients):
    client=clients()
    absence=approve(submit(client,ask(client,'12월 1일부터 10일까지 개인휴직 신청서 작성해줘. 사유는 개인 사유')['result']['draft']))
    draft=ask(client,'12월 4일 복직 신청서 작성해줘')['result']['draft']
    approve(submit(client,draft))
    journey=client.get(WORK+'/items/'+absence['id']+'/journey').json()
    assert next(step for step in journey['steps'] if step['key']=='calendar')['state']=='done'
    annual=make_annual(client,'12월 4일 연차 신청서 작성해줘. 사유는 개인 일정')
    assert preview(client,annual)['submittable']


def test_linked_return_resumes_draft_and_blocks_another_pending_application(clients):
    client,other=clients(),clients('hr.b')
    absence=approve(submit(client,ask(client,'12월 1일부터 3일까지 개인휴직 신청서 작성해줘. 사유는 개인 사유')['result']['draft']))
    path=WORK+'/items/'+absence['id']+'/journey'
    draft=client.post(path+'/draft',json={'kind':'return'}).raise_for_status().json()['draft']
    saved=preview(client,draft,reason='업무 복귀')['item']
    resumed=client.post(path+'/draft',json={'kind':'return'}).raise_for_status().json()['draft']
    assert resumed['id']==saved['id'] and resumed['revision']==saved['revision']
    assert values(resumed)['reason']=='업무 복귀'
    pending=submit(client,resumed,'업무 복귀')
    journey=client.get(path).raise_for_status().json()
    assert not journey['can_return']
    assert '검토 대기' in next(step for step in journey['steps'] if step['key']=='return')['detail']
    assert client.post(path+'/draft',json={'kind':'return'}).status_code==409
    assert other.post(path+'/draft',json={'kind':'return'}).status_code==404
    approve(pending)
    assert client.get(path).json()['status']=='return_approved'


def test_absence_followup_failure_rolls_back_lifecycle_and_tasks(clients,monkeypatch):
    client=clients()
    item=submit(client,ask(client,'12월 1일부터 3일까지 개인휴직 신청서 작성해줘. 사유는 개인 사유')['result']['draft'])
    original=hr_absence_journey.apply
    def fail(*args):
        original(*args)
        raise sqlite3.OperationalError('simulated absence follow-up failure')
    monkeypatch.setattr(hr_absence_journey,'apply',fail)
    with pytest.raises(HTTPException) as held:
        approve(item)
    assert held.value.status_code==503
    journey=client.get(WORK+'/items/'+item['id']+'/journey').json()
    assert journey['application_status']=='submitted' and not journey['tasks'] and not journey['can_return']
    assert next(step for step in journey['steps'] if step['key']=='calendar')['state']=='waiting'
    monkeypatch.setattr(hr_absence_journey,'apply',original)
    approve(item)
    assert len(client.get(WORK+'/items/'+item['id']+'/journey').json()['tasks'])==5


@pytest.mark.parametrize('question',['휴직 준비에 필요한 서류 규정을 알려줘','연차 사용 계획 관련 규정을 알려줘'])
def test_policy_requests_still_use_checked_rag(clients,question):
    assert ask(clients(),question)['action']=='rag'
