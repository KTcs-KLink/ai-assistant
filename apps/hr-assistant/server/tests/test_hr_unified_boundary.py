"""Integration-specific boundaries: HOLD, one entry point and no state leakage."""
import pytest
from fastapi.testclient import TestClient

from server import supabase_bridge


def test_hold_never_reads_settings_or_opens_any_network(monkeypatch):
    monkeypatch.setenv('KLINK_SUPABASE_HOLD','1')
    monkeypatch.setattr(supabase_bridge,'settings',lambda:pytest.fail('held cloud settings must not be read'))
    assert supabase_bridge.connection_status()['status']=='held'
    for method in ('GET','POST','PATCH','DELETE'):
        with pytest.raises(supabase_bridge.IntegrationUnavailable,match='보류'):
            supabase_bridge.call(method,'/rest/v1/example')


def test_unified_status_requires_an_actual_admin_session(tmp_path,monkeypatch):
    from operations import store,unified
    monkeypatch.setattr(store,'DATA',tmp_path)
    monkeypatch.setattr(store,'DB',tmp_path/'operations.sqlite3')
    with TestClient(unified.app) as client:
        assert client.get('/api/control/unified-status').status_code==401
        response=client.post('/api/control/session/demo',json={'role':'employee'},headers={'origin':'http://127.0.0.1:8870'})
        assert response.status_code==200
        assert client.get('/api/control/unified-status').status_code==401
        client.post('/api/control/session/demo',json={'role':'owner'},headers={'origin':'http://127.0.0.1:8870'})
        response=client.get('/api/control/unified-status')
        assert response.status_code==200
        assert response.json()['supabase_ingestion']=='HOLD'
        assert response.json()['human_approved'] is False


def test_unknown_api_is_not_a_frontend_success_page(tmp_path,monkeypatch):
    from operations import store,unified
    monkeypatch.setattr(store,'DATA',tmp_path)
    monkeypatch.setattr(store,'DB',tmp_path/'operations.sqlite3')
    with TestClient(unified.app) as client:
        assert client.get('/api/unknown').status_code==404
        assert client.get('/api/admin/settings').status_code==404
        assert client.post('/api/calculators/leave',json={},headers={'origin':'https://untrusted.example'}).status_code==403


def test_calculator_pages_share_the_same_fixed_upstream():
    from operations import unified
    assert unified.UPSTREAM.startswith('http://127.0.0.1:')
    paths={r.path for r in unified.app.routes}
    assert {'/leave-calculator','/work-allowance-calculator','/api/calculators/{rest:path}'} <= paths


def test_newly_held_material_can_be_read_but_never_becomes_answer_evidence(tmp_path,monkeypatch):
    import hashlib,json
    from server import hr_unified_review,hr_answer
    text='직원의 징계 절차는 추가 원문 대조가 필요합니다.'
    row=dict(id='held-test',document_title='가상 인사 자료',heading_path='가상 제1조 징계',text=text,
             text_sha256=hashlib.sha256(text.encode()).hexdigest())
    view=tmp_path/'view.jsonl';view.write_text(json.dumps(row,ensure_ascii=False)+'\n',encoding='utf-8')
    (tmp_path/'held-sources.jsonl').write_text(json.dumps({'id':row['id'],'held_reasons':['SCOPE_REVIEW']})+'\n',encoding='utf-8')
    monkeypatch.setattr(hr_unified_review.hr_unified_data,'load_verified_package',lambda:dict(
        source_view=view,allowed_ids=set(),candidate_ids={row['id']}))
    result=hr_unified_review.merge('징계 절차','hr_candidates',[])
    assert len(result)==1 and result[0]['answer_eligible'] is False and result[0]['review_only'] is True
    with pytest.raises(hr_answer.AnswerUnavailable,match='추가 검토'):
        hr_answer.validate(hr_answer.Draft(status='answered',paragraphs=[],missing_information=[]),result)
    assert hr_unified_review.merge('징계 절차','non_hr',[])==[]


def test_preflight_prepares_sources_before_advertising_ready(monkeypatch):
    from types import SimpleNamespace
    from server import hr_api,hr_evidence,hr_vectors
    monkeypatch.setenv('KLINK_HR_UNIFIED','1')
    monkeypatch.setattr(hr_api,'UNIFIED_PREPARED',False)
    monkeypatch.setattr(hr_evidence,'summary',lambda:{'source_count':1})
    monkeypatch.setattr(hr_evidence,'corpus',lambda:([{'id':'checked-source'}],None,None,None,0))
    monkeypatch.setattr(hr_vectors,'get_index',lambda *args:SimpleNamespace(ids=['checked-window']))
    assert hr_api.capabilities()['unified_prepared'] is False
    result=hr_api.unified_preflight()
    assert result['ready'] and result['source_count']==1 and result['new_model_calls']==0
    assert hr_api.capabilities()['unified_prepared'] is True


def test_preflight_failure_does_not_advertise_ready(monkeypatch):
    from fastapi import HTTPException
    from server import hr_api,hr_evidence
    monkeypatch.setenv('KLINK_HR_UNIFIED','1')
    monkeypatch.setattr(hr_api,'UNIFIED_PREPARED',True)
    def unavailable():raise ValueError('changed protected source')
    monkeypatch.setattr(hr_evidence,'summary',unavailable)
    with pytest.raises(HTTPException) as error:hr_api.unified_preflight()
    assert error.value.status_code==503 and not hr_api.capabilities()['unified_prepared']
