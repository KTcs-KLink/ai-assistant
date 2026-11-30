"""Exercise the running loopback-only mock workflow after the PDF migration."""
from __future__ import annotations

import hashlib
import io
import json
from contextlib import contextmanager
from pathlib import Path
import sys

import httpx
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT.parent/'outputs/klink_saas_compatibility_20261122'
BASE='http://127.0.0.1:8890'
API='/api/control/business'


def checked(response,status=200):
    if response.status_code!=status:
        raise AssertionError(str(response.status_code)+': '+response.text[:300])
    return response.json()


@contextmanager
def client(actor):
    with httpx.Client(base_url=BASE,headers={'Origin':BASE},timeout=30) as result:
        checked(result.post(API+'/demo-session',json={'actor_id':actor}))
        yield result


def main():
    with client('writer') as writer,client('lead') as lead,client('hr') as hr,client('colleague') as other:
        catalog=checked(writer.get(API+'/catalog'))
        assert catalog['database_ingestion']=='HOLD' and catalog['external_database_writes']==0
        body=dict(title='[라이선스 교체 검증] 저장·첨부·순차 승인',template_id='weekly',kind='approval',
                  fields=dict(department='인사팀',person='김가상',start='2026-11-16',end='2026-11-22',
                              performance='새 PDF 엔진과 배포 폰트로 작성했습니다.',plan='권리 검토 후 상용화 범위를 결정합니다.',risks='법률 검토 전',help='출처 확인 요청'),
                  reviewers=['lead','hr'],references=['observer'],visibility='participants')
        doc=checked(writer.post(API+'/documents',json=body),201)
        key=doc['id'];steps=['draft_saved']
        def change(actor,action,note=''):
            nonlocal doc
            doc=checked(actor.post(API+f'/documents/{key}/actions',json=dict(revision=doc['revision'],action=action,note=note,confirmed=True)))
            steps.append(action+':'+doc['status'])
        def save():
            nonlocal doc
            update={name:doc[name] for name in ['title','fields','reviewers','references','visibility','revision']}
            doc=checked(writer.put(API+f'/documents/{key}',json=update))
        blob=(OUT/'pdf-samples/weekly.pdf').read_bytes()
        attached=checked(writer.post(API+f'/documents/{key}/attachments',data={'revision':doc['revision']},files={'file':('nanum-font-sample.pdf',blob,'application/pdf')}))
        doc=attached
        attachment=doc['attachments'][0]
        downloaded=writer.get(API+f'/documents/{key}/attachments/'+attachment['id'])
        assert downloaded.content==blob
        assert other.get(API+f'/documents/{key}').status_code==404
        steps.extend(['attachment_pdf_validated_and_bytes_preserved','draft_private'])
        change(writer,'submit')
        change(lead,'return','검토 의견을 본문에 반영해 주세요.')
        doc['fields']['performance']+=' 담당자 검토 의견을 반영했습니다.';save();steps.append('revised_and_saved')
        change(writer,'submit');change(lead,'approve','1차 검토 완료');change(hr,'approve','최종 시연 승인')
        pdf=writer.get(API+f'/documents/{key}/pdf');assert pdf.status_code==200
        text=''.join(p.extract_text() or '' for p in PdfReader(io.BytesIO(pdf.content)).pages)
        assert doc['status']=='approved' and len(doc['submitted_versions'])==2
        assert '담당자 검토 의견을 반영했습니다.' in text and '가상 계정' in text
        (OUT/'pdf-samples/live-approved-weekly.pdf').write_bytes(pdf.content)
        result=dict(url=BASE+'/hr/business?view=approvals&doc='+key,document_id=key,steps=steps,
                    pdf_sha256=hashlib.sha256(pdf.content).hexdigest(),submitted_versions=2,
                    status=doc['status'],attachment_bytes_matched=True,unrelated_actor_denied=True,
                    data_kind='LOCAL_MOCK',database_ingestion='HOLD',external_database_writes=0,
                    real_company_approval=False,model_calls=0)
        (OUT/'live-api-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
