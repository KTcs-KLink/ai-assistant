"""Expanded forms, exact integer tables, blank downloads and source provenance."""
import hashlib
import io
import json

import pytest
from pypdf import PdfReader

from server import hr_public_forms, hr_report_word, hr_work_catalog
from operations.business_catalog import ADDED_TEMPLATES, PUBLIC_LIBRARY_PDFS, TEMPLATES, can_fill_original, source, validate_fields
from operations.business_tables import line_items
from operations.test_business import P, action, client, draft, login


def values(key):
    result={}
    for field in TEMPLATES[key]['fields']:
        kind=field['type'];name=field['key']
        if kind=='line_items':
            rows=[dict(item='가상 사무용품',quantity='2',unit_price='1250'),dict(item='가상 자료 제작',quantity='3',unit_price='3000')]
            if key=='purchase':
                for row in rows:row['specification']='시연 규격'
            result[name]=json.dumps(rows,ensure_ascii=False)
        elif kind=='select':result[name]=field['options'][0]
        elif kind=='date':result[name]='2026-11-23' if name=='return_date' else '2026-11-22'
        elif kind=='datetime-local':result[name]='2026-11-22T18:00' if name=='end' else '2026-11-22T09:00'
        elif kind=='number':result[name]='2' if name=='copies' else '120' if name=='requested_minutes' else '10000'
        else:result[name]='김가상' if name=='person' else '인사팀' if name=='department' else '1일' if name=='duration' else '가상 업무 검토'
    return result


def test_catalog_has_fifteen_distinct_forms_and_explicit_reference_role(client):
    catalog=client.get(P+'/catalog').json()
    assert len(catalog['templates'])==15 and len(ADDED_TEMPLATES)==11
    assert len({row['id'] for row in catalog['templates']})==15
    for key in ADDED_TEMPLATES:
        record=source(key)
        assert record['provenance']=='KLINK_ORIGINAL_MOCK' and record['ktcs_approved'] is False
    record=source('expense')
    assert record['reference_only'] is True and set(record['files'])=={'pdf','hwpx'}
    for extension,row in record['files'].items():
        response=client.get(P+'/templates/expense/original/'+extension)
        assert response.status_code==200
        assert hashlib.sha256(response.content).hexdigest()==row['sha256']
    assert catalog['database_ingestion']=='HOLD'


def test_catalog_lists_employee_documents_without_draft_details(client):
    rows=client.get(P+'/catalog').raise_for_status().json()['chat_templates']
    reports=set(hr_work_catalog.REPORTS) | {'weekly_meeting'}
    assert len(rows)==len(set(hr_work_catalog.TEMPLATES) | reports)
    assert {row['id'] for row in rows if row['kind']=='employee'}==set(hr_work_catalog.TEMPLATES)
    assert {row['id'] for row in rows if row['kind']=='report'}==reports
    for row in rows:
        form=hr_work_catalog.FORMS[row['id']]
        assert row['title']==form.title and row['category']==hr_work_catalog.DOMAINS[form.domain]
        if row['id'] == 'benefit_request':
            assert row['public_form']['original'] is None
            assert row['public_form']['asset_status']=='conditional_original'
            assert any('주택' in link['title'] for link in row['public_form']['links'])
        elif row['id'] == 'weekly_meeting':
            assert row['public_form'] is None and hr_report_word.available('weekly_meeting')
        else:
            assert row['public_form']['links']


@pytest.mark.parametrize('key',list(TEMPLATES))
def test_blank_download_returns_verified_original_or_unavailable(client,key):
    response=client.get(P+f'/templates/{key}/blank/pdf')
    original_key = hr_public_forms.CATALOG['library'].get(key, {}).get('original')
    public_key = (original_key if original_key and hr_public_forms.CATALOG['files'][original_key]['filename'].endswith('.pdf') else PUBLIC_LIBRARY_PDFS.get(key))
    original = hr_public_forms.CATALOG['files'][public_key] if public_key else source(key)['files'].get('pdf')
    if original:
        assert response.status_code==200 and response.content.startswith(b'%PDF-')
        assert hashlib.sha256(response.content).hexdigest()==original['sha256']
    else:
        assert response.status_code==404


@pytest.mark.parametrize('key',list(ADDED_TEMPLATES))
def test_new_forms_save_submit_approve_and_require_original_for_export(client,key):
    login(client);doc=draft(client,key,fields=values(key))
    assert validate_fields(key,doc['fields'],True)
    doc=action(client,doc,'submit').json();assert doc['status']=='pending'
    login(client,'lead');doc=action(client,doc,'approve').json();assert doc['status']=='pending'
    login(client,'hr');doc=action(client,doc,'approve').json();assert doc['status']=='approved'
    response=client.get(P+f'/documents/{doc["id"]}/pdf')
    if can_fill_original(key):
        assert response.status_code==200
        pages=PdfReader(io.BytesIO(response.content)).pages
        assert '김가상' in pages[0].extract_text()
        assert any('로컬 시연 승인 완료' in page.extract_text() for page in pages[1:])
    else:
        assert response.status_code==404


@pytest.mark.parametrize('bad',[
    '[{"item":"x","quantity":"2","unit_price":"100","amount":"1"}]',
    '[{"item":"x","quantity":"0","unit_price":"100"}]',
    '[{"item":"x","quantity":"2.5","unit_price":"100"}]',
    '[{"item":"x","quantity":"2","unit_price":"-1"}]',
    '[{"item":"x","quantity":"2","unit_price":"999999999999"}]',
    '[{"item":"x","quantity":true,"unit_price":"1"}]',
    '[{"item":"\\u0039\\u0030\\u0030\\u0031\\u0030\\u0031-1234567","quantity":"1","unit_price":"1"}]',
    json.dumps([dict(item='x',quantity='1',unit_price='1')]*21),
])
def test_amount_tampering_limits_and_decoded_sensitive_cells_rejected(client,bad):
    login(client)
    body=dict(title='가상 검증',template_id='expense',fields={**values('expense'),'items':bad},reviewers=['lead'])
    assert client.post(P+'/documents',json=body).status_code==422


def test_exact_maximum_total_and_partial_draft_vs_submission():
    field=next(row for row in TEMPLATES['expense']['fields'] if row['type']=='line_items')
    rows,amounts,total=line_items(field,json.dumps([dict(item='한도 경계',quantity='1',unit_price='999999999999')]),True)
    assert amounts==[999999999999] and total==999999999999
    values_={**values('expense'),'items':'[{"item":"작성 중","quantity":"1","unit_price":""}]'}
    assert validate_fields('expense',values_)
    with pytest.raises(Exception):validate_fields('expense',values_,True)


def test_unknown_template_rejected_and_work_duration_cannot_exceed_interval(client):
    login(client)
    assert client.post(P+'/documents',json=dict(title='검증',template_id='unregistered',fields={})).status_code==422
    with pytest.raises(Exception):validate_fields('overtime',{**values('overtime'),'start':'2026-11-22T17:30','requested_minutes':'120'},True)
    with pytest.raises(Exception):validate_fields('certificate_request',{**values('certificate_request'),'copies':'0'},True)
