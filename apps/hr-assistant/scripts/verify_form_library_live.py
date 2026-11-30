"""Loopback mock verification; no database ingestion or paid model calls."""
import hashlib
import io
import json
from pathlib import Path
import sys

import httpx
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from operations.business_catalog import TEMPLATES, source
from operations.business_pdf import render
from operations.business_tables import line_items
from operations.pdf_runtime import render_page_png
from operations.test_business_forms import values

OUT=ROOT.parent/'outputs/klink_form_library_expansion_20261122'
BASE='http://127.0.0.1:8890';API='/api/control/business'


def checked(response,status=200):
    assert response.status_code==status,(response.status_code,response.text[:250])
    return response.json()


def digest_records():
    state=json.loads((ROOT/'.demo-logs/business-module/state.json').read_text(encoding='utf-8'))
    return {name:{row['id']:hashlib.sha256(json.dumps(row,sort_keys=True,ensure_ascii=False).encode()).hexdigest() for row in state[name]} for name in ['documents','folders']}


def main():
    with httpx.Client(base_url=BASE,headers={'Origin':BASE},timeout=35) as client:
        checked(client.post(API+'/demo-session',json={'actor_id':'writer'}))
        if sys.argv[1]=='prepare':
            catalog=checked(client.get(API+'/catalog'));assert len(catalog['templates'])==15
            (OUT/'live-catalog.json').write_text(json.dumps(catalog,ensure_ascii=False,indent=2),encoding='utf-8')
            (OUT/'business-records-before.json').write_text(json.dumps(digest_records(),indent=2),encoding='utf-8')
            downloads=[]
            for key in TEMPLATES:
                response=client.get(API+f'/templates/{key}/blank/pdf');assert response.status_code==200
                data=response.content;reader=PdfReader(io.BytesIO(data))
                assert '빈 양식' in ''.join(page.extract_text() for page in reader.pages)
                (OUT/'pdfs'/f'{key}-blank.pdf').write_bytes(data)
                downloads.append(dict(template=key,pages=len(reader.pages),bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
            (OUT/'blank-pdfs.json').write_text(json.dumps(downloads,indent=2),encoding='utf-8')
            for key in ['expense','purchase','travel_expense']:
                doc=dict(template_id=key,fields=values(key),source=source(key),title=TEMPLATES[key]['title']+' · 가상 검증',status='draft',reviewers=[])
                data=render(doc);(OUT/'pdfs'/f'{key}-filled.pdf').write_bytes(data)
                for index in range(len(PdfReader(io.BytesIO(data)).pages)):
                    (OUT/'pdfs'/f'{key}-filled-{index+1}.png').write_bytes(render_page_png(data,index,long_edge=1300))
            doc=checked(client.post(API+'/documents',json=dict(title='[서식 확장 검증] 지출결의',template_id='expense',kind='approval',
                    fields=values('expense'),reviewers=['lead','hr'],references=['observer'],visibility='participants')),201)
            result=dict(document_id=doc['id'],url=BASE+'/hr/business?view=approvals&doc='+doc['id'],mode='LOCAL_MOCK')
            (OUT/'live-draft.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps(result,ensure_ascii=False))
        else:
            key=json.loads((OUT/'live-draft.json').read_text(encoding='utf-8'))['document_id']
            doc=checked(client.get(API+'/documents/'+key));assert doc['revision']>=2,'Save the table in the UI first'
            table=next(field for field in TEMPLATES['expense']['fields'] if field['type']=='line_items')
            assert line_items(table,doc['fields']['items'],True)[2]==11500
            for actor,action in [('writer','submit'),('lead','approve'),('hr','approve')]:
                checked(client.post(API+'/demo-session',json={'actor_id':actor}))
                doc=checked(client.post(API+f'/documents/{key}/actions',json=dict(revision=doc['revision'],action=action,note='가상 서식 검증',confirmed=True)))
            pdf=client.get(API+f'/documents/{key}/pdf');assert pdf.status_code==200 and doc['status']=='approved'
            text=''.join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
            assert '11,500 원' in text and '로컬 시연 승인 완료' in text
            (OUT/'pdfs/expense-approved.pdf').write_bytes(pdf.content)
            before=json.loads((OUT/'business-records-before.json').read_text(encoding='utf-8'));after=digest_records()
            assert all(after[section].get(identifier)==digest for section,rows in before.items() for identifier,digest in rows.items())
            result=dict(document_id=key,status=doc['status'],ui_save_revision_verified=True,total_krw=11500,
                        preexisting_documents_and_folders_unchanged=True,blank_pdf_downloads=15,
                        database_ingestion='HOLD',external_database_writes=0,model_calls=0,real_company_approval=False)
            (OUT/'live-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
