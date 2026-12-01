from copy import deepcopy
from io import BytesIO
import json
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import numpy as np
from pypdf import PdfReader, PdfWriter
import pytest
from reportlab.pdfgen import canvas

from operations.pdf_runtime import korean_font
from server import benefits_api, hr_api, hr_answer, hr_identity, hr_pdf_api, hr_pdf_rag as pdf, hr_runtime


def pdf_bytes(pages=None):
    pages=pages or ['인사 휴가 규정\n제1조(연차 신청)\n직원은 연차 사용 3일 전에 신청해야 한다.\n다만 긴급한 사정이 있으면 사후 승인을 받을 수 있다.',
                    '제2조(근태 기록)\n직원은 출퇴근 기록을 확인하고 누락이 있으면 정정을 신청한다.']
    out=BytesIO();doc=canvas.Canvas(out,invariant=1);font=korean_font()
    for page in pages:
        doc.setFont(font,12)
        for i,line in enumerate(page.splitlines()):doc.drawString(45,790-i*26,line)
        doc.showPage()
    doc.save();return out.getvalue()


@pytest.fixture
def storage(tmp_path,monkeypatch):
    monkeypatch.setenv('KLINK_HR_PDF_DATA',str(tmp_path/'pdf-rag'))
    calls=[]
    def vector(text):
        calls.append(text)
        result=np.zeros(1024,dtype=np.float32);result[0]=1
        return result
    monkeypatch.setattr(pdf,'embed',vector)
    yield calls
    with pdf.LOCK:pdf.ACTIVE.clear()


def indexed(account='owner-a',data=None,name='인사규정.pdf'):
    row=pdf.register(account,name,data or pdf_bytes(),schedule=False)
    pdf.process_document(row['id'])
    assert pdf.get(account,row['id'])['status']=='ready',pdf.get(account,row['id'])
    return row['id']


def test_real_pdf_has_page_bound_sources_windows_and_idempotent_vectors(storage):
    data=pdf_bytes();document_id=indexed(data=data)
    rows,windows,vectors,_=pdf.snapshot('owner-a',document_id)
    assert len(rows)==3 and vectors.shape==(len(windows),1024)
    assert all(row['company']=='USER_UPLOAD' and row['access_scope']=='SELF' for row in rows)
    assert next(row for row in rows if '제1조' in row['section'])['page_start']==1
    assert next(row for row in rows if '제2조' in row['section'])['page_start']==2
    assert all(len(value)<=450 for value in storage)
    calls=len(storage)
    assert pdf.register('owner-a','다른이름.pdf',data)['id']==document_id
    assert len(storage)==calls
    other=indexed('owner-b',data=data)
    assert other!=document_id
    assert set(s['id'] for s in pdf.snapshot('owner-b',other)[0]).isdisjoint(s['id'] for s in rows)


def test_page_and_article_boundaries_survive_cross_page_article(storage):
    document_id=indexed(data=pdf_bytes(['인사 규정\n제1조(연차 신청)\n직원은 연차 사용 전에 신청한다.',
        '다만 긴급한 사정이면 사후 승인을 받을 수 있다.\n제2조(근태)\n출퇴근 기록 누락은 정정을 신청한다.']))
    rows,_,_,_=pdf.snapshot('owner-a',document_id)
    row=next(s for s in rows if '제1조' in s['section'])
    assert row['page_start']==1 and row['page_end']==2
    assert '사후 승인' in row['text'] and len(row['page_spans'])==2
    assert len(hr_answer.source_spans(row))==1


def test_indented_paragraph_markers_preserve_exact_source_spans():
    text='제1조(연차)\n  ① 연차 신청은 사전에 한다.\n  ② 긴급한 경우 사후 승인을 받을 수 있다.'
    spans=hr_answer.source_spans({'text':text})
    assert len(spans)==3 and ''.join(s['text'] for s in spans)==text


def test_appendix_and_amendment_articles_do_not_override_primary_rules(storage):
    document_id=indexed(data=pdf_bytes(['인사 규정\n제1조(휴가)\n직원은 연차를 사전에 신청한다.',
        '부칙\n제1조(휴가)\n직원의 과거 휴가 적용 경과를 정한다.',
        '별표 1 임금 표\n직원 임금 항목 100 200']))
    rows,windows,_,_=pdf.snapshot('owner-a',document_id)
    held={s['id'] for s in rows if s['review_only']}
    assert held and all(w['source_id'] not in held for w in windows)
    assert all(s['page_start']==1 for s in pdf.Evidence('owner-a',[document_id]).rows)


def test_two_column_pdf_uses_sequential_native_reading_order(storage):
    out=BytesIO();doc=canvas.Canvas(out,invariant=1);doc.setFont(korean_font(),11)
    for i,line in enumerate(['인사 규정','제1조(연차 신청)','직원은 연차 사용 전에 신청한다.']):doc.drawString(40,790-i*25,line)
    for i,line in enumerate(['제2조(근태 정정)','직원은 누락된 근태를 정정한다.']):doc.drawString(325,790-i*25,line)
    doc.showPage();doc.save()
    document_id=indexed(data=out.getvalue())
    rows,_,_,_=pdf.snapshot('owner-a',document_id)
    leave=next(s for s in rows if '제1조' in s['section'])
    assert '연차 사용 전에' in leave['text'] and '근태 정정' not in leave['text']


def test_external_regulation_reference_does_not_resolve_to_same_number_in_this_pdf():
    target=dict(id='own-9',section='자료 > 제9조(근태)',uploaded_document_id='own',answer_eligible=True)
    source=dict(text='임금은 규정 제9조 및 근로기준법 제9조에 따른다.',uploaded_document_id='own')
    assert pdf.self_reference_ids(source,[target])==[]
    source['text']='제9조 및 이 세칙 제9조에 따른다.'
    assert pdf.self_reference_ids(source,[target])==['own-9']
    other={**target,'id':'other-9','uploaded_document_id':'other'}
    assert pdf.self_reference_ids(source,[other])==[]


@pytest.mark.parametrize('case',['non_hr','encrypted','too_many_pages','unreadable'])
def test_unreadable_or_outside_scope_pdf_never_becomes_an_answer_source(storage,monkeypatch,case):
    name='인사규정.pdf'
    if case=='non_hr':data=pdf_bytes(['Weather forecast\nThe weather today is clear.']);name='weather.pdf'
    elif case=='too_many_pages':data=pdf_bytes(['인사 규정 직원 휴가']*21)
    elif case=='unreadable':
        data=pdf_bytes([' ']);monkeypatch.setattr(pdf.hr_work_media,'windows_ocr',lambda *a,**kw:'')
    else:
        writer=PdfWriter();writer.append(PdfReader(BytesIO(pdf_bytes())));writer.encrypt('test-password')
        out=BytesIO();writer.write(out);data=out.getvalue()
    row=pdf.register('owner-a',name,data,schedule=False)
    pdf.process_document(row['id'])
    status=pdf.get('owner-a',row['id'])
    assert status['status']=='needs_review' and status['error']
    assert not storage
    with pytest.raises(HTTPException):pdf.snapshot('owner-a',row['id'])


def test_source_and_vector_tampering_fail_closed(storage):
    document_id=indexed()
    evidence=pdf.Evidence('owner-a',[document_id])
    selected=evidence.search('연차는 언제 신청해야 해?')
    changed=deepcopy(selected);changed[0]['text']+=' 변경'
    with pytest.raises(ValueError):evidence.verify('연차 신청',changed)
    with pdf.connect() as db:
        db.execute('UPDATE windows SET embedding=? WHERE document_id=? AND ordinal=0',
                   (np.zeros(1024,dtype=np.float32).tobytes(),document_id))
    with pytest.raises(ValueError):evidence.verify('연차 신청',selected)


def test_original_hash_change_cannot_reuse_ready_index(storage):
    document_id=indexed()
    pdf.path_for(document_id).write_bytes(pdf_bytes(['인사 규정\n변경된 연차 내용']))
    with pytest.raises(ValueError):pdf.Evidence('owner-a',[document_id])


def test_failed_embeddings_are_not_marked_ready(storage,monkeypatch):
    monkeypatch.setattr(pdf,'embed',lambda text:(_ for _ in ()).throw(ValueError('검색 모델 연결 확인 필요')))
    row=pdf.register('owner-a','인사규정.pdf',pdf_bytes(),schedule=False)
    pdf.process_document(row['id'])
    assert pdf.get('owner-a',row['id'])['status']=='needs_review'
    with pdf.connect() as db:assert not db.execute('SELECT * FROM windows').fetchall()


@pytest.fixture
def clients(tmp_path,storage,monkeypatch):
    monkeypatch.setattr(hr_identity,'DIRECTORY',tmp_path/'personal')
    hr_identity.provision()
    credentials=json.loads((hr_identity.DIRECTORY/'demo-access.json').read_text(encoding='utf-8'))
    monkeypatch.setenv('KLINK_HR_DEMO_PAYROLL_READS','1')
    monkeypatch.setattr(pdf,'enqueue',pdf.process_document)
    with hr_runtime.LOCK:hr_runtime.WINDOWS.clear()
    app=FastAPI()
    for router in (benefits_api.router,hr_api.router,hr_pdf_api.router):app.include_router(router)
    def client(user):
        browser=TestClient(app)
        if user is None:browser.post('/api/benefits/session/demo')
        else:
            account=next(a for a in credentials if a['username']==user)
            browser.post('/api/benefits/session/personal-login',json={k:account[k] for k in ('username','password')}).raise_for_status()
        return browser
    return client


def test_upload_status_sources_original_and_answer_are_all_owner_scoped(clients,monkeypatch):
    a,b,guest=clients('hr.a'),clients('hr.b'),clients(None)
    path='/api/benefits/hr/documents'
    assert guest.post(path,files={'file':('인사규정.pdf',pdf_bytes())}).status_code==403
    result=a.post(path,files={'file':('인사규정.pdf',pdf_bytes(),'application/pdf')})
    assert result.status_code==202
    document_id=result.json()['id']
    assert a.get(path+'/'+document_id).json()['status']=='ready'
    source_id=a.get('/api/benefits/hr/documents').json()['items'][0]['id']
    with pdf.connect() as db:account=db.execute('SELECT owner FROM documents WHERE id=?',(source_id,)).fetchone()[0]
    source=pdf.snapshot(account,document_id)[0][1]
    for browser in (b,guest):
        assert browser.get(path+'/'+document_id).status_code in {403,404}
        assert browser.get(path+'/'+document_id+'/original').status_code in {403,404}
        assert browser.get('/api/benefits/hr/sources/'+source['id']).status_code in {403,404}
        assert browser.post('/api/benefits/hr/answer',json={'question':'연차 신청 시기는?','document_ids':[document_id]}).status_code in {403,404}
    assert not b.get(path).json()['items']
    assert a.get(path+'/'+document_id+'/original').content==pdf_bytes()
    assert a.get('/api/benefits/hr/sources/'+source['id']).json()['text']==source['text']
    monkeypatch.setattr(hr_api.hr_answer_cache.CACHE,'lookup',lambda *a:pytest.fail('No public cache for uploaded PDF'))
    assert a.post('/api/benefits/hr/answer-cache/lookup',json={'question':'병가 때 진단서는 언제 제출해야 하나요?','document_ids':[document_id]}).json()['hit'] is False


def test_conversation_cannot_silently_change_pdf_or_fall_back_to_public_sources(clients,monkeypatch):
    monkeypatch.setenv('KLINK_HR_LIVE_561','1')
    browser=clients('hr.a')
    path='/api/benefits/hr/documents'
    first=browser.post(path,files={'file':('인사규정.pdf',pdf_bytes())}).json()['id']
    second=browser.post(path,files={'file':('근태규정.pdf',pdf_bytes(['인사 근태 규정\n직원은 출퇴근을 기록한다.']))}).json()['id']
    def generate(question,conversation_context=None,*,evidence_provider):
        source=evidence_provider.rows[0]
        return dict(company='USER_UPLOAD',human_approved=False,ktcs_applicable=False,employee_data_sent=False,
            status='answered',paragraphs=[dict(text='업로드한 자료에서 연차 신청을 확인했습니다.',citations=[dict(source_id=source['id'],quote=source['text'])])],
            sources=[source],missing_information=[],retrieval=evidence_provider.summary())
    monkeypatch.setattr(hr_answer,'generate',generate)
    result=browser.post('/api/benefits/hr/answer',json={'question':'연차 신청 규정은?','document_ids':[first]})
    assert result.status_code==200,result.text
    conversation_id=result.json()['conversation_id']
    for docs in ([],[second]):
        rejected=browser.post('/api/benefits/hr/answer',json={'question':'그럼 신청 시기는?','document_ids':docs,'conversation_id':conversation_id})
        assert rejected.status_code==409


@pytest.mark.parametrize('kind',['supported','invented_number','missing_evidence','changed_during_generation'])
def test_existing_generator_reuses_quote_number_review_gates_for_uploaded_sources(storage,monkeypatch,kind):
    document_id=indexed()
    provider=pdf.Evidence('owner-a',[document_id])
    primary=next(s for s in provider.rows if '제1조' in s['section'])
    monkeypatch.delenv('KLINK_HR_INTENT_MODE',raising=False)
    monkeypatch.setattr(hr_api.hr_answer_cache.CACHE,'remember',lambda *a:pytest.fail('No public cache for upload'))
    monkeypatch.setattr(hr_answer.hr_evidence,'search',lambda *a,**kw:pytest.fail('No KEPCO fallback for upload'))
    monkeypatch.setattr(hr_answer.hr_evidence,'summary',lambda:pytest.fail('No fixed corpus summary for upload'))
    monkeypatch.setattr(hr_answer.benefit_explanation,'settings',lambda:('test-key','test-model'))
    class Fake:
        def __init__(self,**kw):
            self.responses=SimpleNamespace(input_tokens=SimpleNamespace(count=lambda **kw:SimpleNamespace(input_tokens=100)),create=self.create)
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def create(self,**request):
            packet=json.loads(request['input'])
            assert packet['reference_scope']['company']=='USER_UPLOAD'
            assert all(s['id'].startswith('UP-') for s in packet['sources'])
            assert '사용자가 업로드한 PDF' in request['instructions']
            if request['text']['format']['name']=='hr_grounded_source_review':result={'verdict':'supported'}
            else:
                text='업로드한 자료 기준으로, 연차는 사용하기 3일 전에 신청해야 합니다. 긴급한 사정이면 사후 승인을 받을 수 있습니다.'
                if kind=='invented_number':text=text.replace('3일','99일')
                result=dict(status='answered',paragraphs=[dict(text=text,citations=[dict(source_id=primary['id'],span_ids=['S0'])])],missing_information=[])
                if kind=='missing_evidence':result=dict(status='needs_review',paragraphs=[],missing_information=['지급액은 원문에서 확인되지 않아요.'])
                if kind=='changed_during_generation':pdf.path_for(document_id).write_bytes(b'%PDF-tampered')
            return SimpleNamespace(status='completed',output_text=json.dumps(result),usage=None)
    monkeypatch.setattr('openai.OpenAI',Fake)
    answer=hr_answer.generate('연차 신청 시기와 긴급한 경우를 알려줘',evidence_provider=provider)
    assert answer['company']=='USER_UPLOAD' and answer['retrieval']['document_ids']==[document_id]
    if kind=='supported':
        assert answer['status']=='answered' and answer['paragraphs']
        assert {c['source_id'] for p in answer['paragraphs'] for c in p['citations']}=={primary['id']}
        assert all(c['quote'] in primary['text'] for p in answer['paragraphs'] for c in p['citations'])
    else:assert answer['status']=='needs_review' and not answer['paragraphs']
