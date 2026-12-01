"""Synthetic extraction failures, source gates, access and version transitions."""
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from operations import hr_document_review as engine, hr_document_review_api as api, service, store

FULL='''가상 예제 계약서
계약기간: 2026-12-01 ~ 2027-11-30
근로시간: 09:00 ~ 18:00
휴게시간: 12:00 ~ 13:00
임금 구성항목: 기본급 250만원
임금 계산항목: 기본급 + 고정수당
임금 지급방법: 매월 25일 본인 계좌
휴일: 일요일
휴가: 연차유급휴가
근무장소: 가상 사업소
담당업무: 사무보조
'''


def registry():
    return dict(version=engine.VERSION,sha256='a'*64,reference=dict(id=engine.SOURCE_ID,title='검증용 한전 규정',
        section='제13조',version='TEST',sha256=engine.SOURCE_SHA,text='\n'.join(r[3]for r in engine.FIELD_SPECS),company='KEPCO'))


def result(text=FULL,scope='non_regular'):
    return engine.analyze(engine.extract('가상예제.txt',text.encode()),scope,registry())


def test_identified_is_not_legal_or_human_approval():
    r=result()
    assert r['status']=='ready_for_reviewer'and not r['unresolved']
    assert not r['human_approved'] and not r['ktcs_applicable'] and not r['actual_hr_submission']
    assert r['llm_calls']==0 and not r['external_upload']
    assert len([x for x in r['checks']if x['status']=='identified'])==10


def test_blank_label_cannot_consume_next_line():
    r=result(FULL.replace('휴가: 연차유급휴가','휴가:'))
    c=next(x for x in r['checks']if x['id']=='leave')
    assert c['status']=='blank'and c['document_quotes']==['휴가:']


def test_unlabelled_content_is_unconfirmed_not_invented_missing():
    r=result('임금과 휴가는 담당 부서와 협의한다.')
    assert all(x['status']=='not_identified'for x in r['checks'][:10])


def test_part_time_condition_and_scope_unknown_are_not_ignored():
    assert {'days','daily_hours'}<=set(result(scope='part_time')['unresolved'])
    r=result(scope='unknown')
    assert r['status']=='needs_confirmation'and{'days','daily_hours'}<=set(r['unresolved'])
    full=FULL+'근로일: 월~금\n근로일별 근로시간: 월~금 각4시간\n'
    assert result(full,'part_time')['status']=='ready_for_reviewer'


def test_conflicting_values_require_manual_resolution():
    r=result(FULL+'근무장소: 다른 사업소\n')
    assert next(x for x in r['checks']if x['id']=='place')['status']=='conflict'


@pytest.mark.parametrize('filename,data',[
    ('bad.txt',b'\xff'),('bad.pdf',b'not pdf'),('bad.docx',b'not zip'),('x.hwp',b'unsupported'),
    ('x.txt',b''),('x.txt',b'x'*(engine.MAX_FILE+1)),('x.json',b'[]'),
    ('x.json',b'{"x": true}'),('x.txt',b'password: abc'),('x.txt',b'\x00')],
    ids=['utf8','pdf','docx','hwp','empty','oversize','json_array','json_bool','credentials','nul'])
def test_invalid_or_sensitive_files_are_rejected(filename,data):
    with pytest.raises(engine.ReviewInputError):engine.extract(filename,data)


def test_pdf_scan_and_partial_scan_cannot_be_called_missing():
    from pypdf import PdfWriter
    doc=PdfWriter();doc.add_blank_page(width=595,height=842);buffer=io.BytesIO();doc.write(buffer);blob=buffer.getvalue()
    parsed=engine.extract('scan.pdf',blob)
    assert parsed['unreadable_pages']==[1]
    r=engine.analyze(parsed,'non_regular',registry())
    assert all(c['status']=='unreadable'for c in r['checks'][:10])
    doc=PdfWriter()
    for _ in range(21):doc.add_blank_page(width=595,height=842)
    buffer=io.BytesIO();doc.write(buffer)
    with pytest.raises(engine.ReviewInputError):engine.extract('too-many.pdf',buffer.getvalue())


def test_docx_tables_and_json_preserve_label_values():
    blob=io.BytesIO()
    with zipfile.ZipFile(blob,'w')as z:
        z.writestr('word/document.xml','''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:tbl><w:tr><w:tc><w:p><w:r><w:t>계약기간</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>2026-12-01 ~ 2027-11-30</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>''')
    assert engine.find_values(engine.extract('a.docx',blob.getvalue())['text'],['계약기간'])[0]['value']=='2026-12-01 ~ 2027-11-30'
    j=engine.extract('a.json',json.dumps({'계약기간':'2026-12-01 ~ 2027-11-30'},ensure_ascii=False).encode())
    assert '계약기간: 2026' in j['text']


def test_docx_entity_and_duplicate_part_rejected():
    for values in [[b'<!DOCTYPE x><x/>'],[b'<x/>',b'<x/>']]:
        blob=io.BytesIO()
        with zipfile.ZipFile(blob,'w')as z:
            for v in values:z.writestr('word/document.xml',v)
        with pytest.raises(engine.ReviewInputError):engine.extract('a.docx',blob.getvalue())


@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'DATA',tmp_path)
    monkeypatch.setattr(store,'DB',tmp_path/'ops.sqlite3')
    monkeypatch.setattr(engine,'policy',lambda:dict(registry(),scopes=engine.SCOPES))
    store.init();service.automation.init();api.init()
    with TestClient(service.app,headers={'origin':'http://testserver'})as c:
        c.post('/api/control/session/demo',json={'role':'employee'})
        yield c


def new(client,text=FULL):
    response=client.post('/api/control/document-reviews',data={'title':'가상 계약서 검토','scope':'non_regular'},files={'file':('sample.txt',text.encode(),'text/plain')})
    assert response.status_code==201,response.text
    return response.json()


def post(client,path,row,**payload):
    return client.post(path,json={'revision':row['revision'],**payload})


def test_admin_can_precheck_a_new_document_and_replace_only_admin_uploads(client):
    admin = '/api/control/admin/document-reviews'
    base = '/api/control/document-reviews'
    inputs = {'title': '담당자 가상 계약서', 'scope': 'non_regular'}
    employee = new(client)
    assert client.post(admin, data=inputs, files={'file': ('a.txt', FULL.encode())}).status_code == 401
    assert client.post('/api/control/session/demo', json={'role': 'hr_admin'}).status_code == 200
    assert client.get(admin + '/policy').status_code == 200
    response = client.post(admin, data=inputs, files={'file': ('a.txt', FULL.encode())})
    assert response.status_code == 201, response.text
    item = response.json()
    assert item['state'] == 'submitted'
    assert item['events'][0]['kind'] == 'reviewer_created'
    assert client.get(base + '/' + item['id']).status_code == 404
    assert client.post(admin + '/' + employee['id'] + '/resubmit',
                       data={'revision': employee['revision']},
                       files={'file': ('updated.txt', (FULL + '\n별도 메모').encode())}).status_code == 403
    path = admin + '/' + item['id']
    response = client.post(path + '/resubmit', data={'revision': item['revision']},
                           files={'file': ('updated.txt', (FULL + '\n별도 메모').encode())})
    assert response.status_code == 200, response.text
    item = response.json()
    assert item['version'] == 2 and item['state'] == 'submitted'
    assert post(client, path + '/complete', item, note='원본과 적용 범위를 확인했습니다.', original_checked=True).json()['state'] == 'completed'


def test_full_correction_resubmission_and_completion_keeps_history(client):
    base='/api/control/document-reviews';admin='/api/control/admin/document-reviews'
    first=new(client,FULL.replace('담당업무: 사무보조','담당업무:'))
    id=first['id'];path=base+'/'+id;ap=admin+'/'+id
    submitted=post(client,path+'/submit',first).json()
    assert submitted['state']=='submitted'
    assert client.post('/api/control/session/demo',json={'role':'hr_admin'}).status_code==200
    response=post(client,ap+'/request-correction',submitted,note='담당 업무를 구체적으로 작성해 주세요.',checks=['duties'])
    assert response.status_code==200,response.text
    correction=response.json();assert correction['state']=='needs_info'
    assert client.get(path).json()['events'][-1]['kind']=='correction_requested'
    stale=post(client,ap+'/complete',submitted,note='원본 검토를 마쳤습니다.',original_checked=True)
    assert stale.status_code==409
    assert post(client,path+'/submit',correction).status_code==409
    assert client.post(path+'/resubmit',data={'revision':correction['revision']},files={'file':('same.txt',FULL.replace('담당업무: 사무보조','담당업무:').encode())}).status_code==409
    response=client.post(path+'/resubmit',data={'revision':correction['revision']},files={'file':('corrected.txt',FULL.encode())})
    assert response.status_code==200,response.text
    second=response.json();assert second['version']==2 and second['state']=='resubmitted'
    assert second['result']['unresolved']==[]
    submitted=post(client,path+'/submit',second).json()
    assert post(client,ap+'/complete',submitted,note='원본 검토를 마쳤습니다.',original_checked=False).status_code==422
    response=post(client,ap+'/complete',submitted,note='원본과 적용 대상을 확인했습니다.',original_checked=True)
    assert response.status_code==200,response.text
    complete=response.json();assert complete['state']=='completed'and not complete['result']['human_approved']
    assert len(complete['versions'])==2 and complete['events'][2]['version']==1
    third=client.post(path+'/resubmit',data={'revision':complete['revision']},files={'file':('updated.txt',(FULL+'\n별도 메모').encode())}).json()
    assert third['state']=='resubmitted'and third['version']==3
    assert client.get(path+'/file?version=1').content==FULL.replace('담당업무: 사무보조','담당업무:').encode()


def test_ownership_role_and_request_binding(client):
    first=new(client);path='/api/control/document-reviews/'+first['id'];ap='/api/control/admin/document-reviews/'+first['id']
    assert client.get(ap).status_code==401
    client.post('/api/control/session/demo',json={'role':'analyst'})
    assert client.get(ap).status_code==403
    client.post('/api/control/session/demo',json={'role':'employee'})
    assert client.get(path).status_code==404
    assert client.get(path+'/file').status_code==404
    assert client.post(path+'/resubmit',data={'revision':1},files={'file':('a.txt',FULL.encode())}).status_code==404


def test_unresolved_cannot_complete_and_policy_change_blocks_old_completion(client,monkeypatch):
    row=new(client,FULL.replace('휴가: 연차유급휴가','휴가:'))
    path='/api/control/document-reviews/'+row['id'];ap='/api/control/admin/document-reviews/'+row['id']
    row=post(client,path+'/submit',row).json();client.post('/api/control/session/demo',json={'role':'hr_admin'})
    assert post(client,ap+'/complete',row,note='원본과 조건을 확인했습니다.',original_checked=True).status_code==409
    assert post(client,ap+'/request-correction',row,note='기재 내용을 확인해 주세요.',checks=['invented']).status_code==422
    second=new(client);sp='/api/control/document-reviews/'+second['id'];sa='/api/control/admin/document-reviews/'+second['id']
    second=post(client,sp+'/submit',second).json()
    monkeypatch.setattr(engine,'policy',lambda:dict(registry(),sha256='b'*64))
    assert post(client,sa+'/complete',second,note='원본과 조건을 확인했습니다.',original_checked=True).status_code==409


def test_cancel_and_origin_limits_preserve_existing_controls(client):
    row=new(client);path='/api/control/document-reviews/'+row['id']
    assert client.post(path+'/cancel',json={'revision':row['revision']},headers={'origin':'https://example.invalid'}).status_code==403
    row=post(client,path+'/cancel',row).json();assert row['state']=='cancelled'
    assert client.post(path+'/resubmit',data={'revision':row['revision']},files={'file':('a.txt',FULL.encode())}).status_code==409
    assert client.post('/api/control/cases',json={'title':'일반 문의','category':'규정 문의','body':'기존 문의 저장 확인'}).status_code==201
    assert client.get('/api/control/cases').json()['items'][0]['title']=='일반 문의'


def test_fail_closed_when_source_identity_changes(monkeypatch):
    from server import hr_live_data
    monkeypatch.setattr(hr_live_data,'verified_active_sources',lambda:[dict(id=engine.SOURCE_ID,sha256='b'*64)])
    with pytest.raises(engine.ReviewInputError):engine.reference()
