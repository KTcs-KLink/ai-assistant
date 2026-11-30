"""Generate synthetic PDF evidence with no database writes or model calls."""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from pypdf import PdfReader
from operations.business_catalog import TEMPLATES, source, validate_fields
from operations.business_pdf import render
from operations.pdf_runtime import render_page_png
from server.hr_work_api import certificate

OUT=ROOT.parent/'outputs/klink_saas_compatibility_20261122'


def main():
    target=OUT/'pdf-samples';target.mkdir(parents=True,exist_ok=True)
    samples={
        'weekly':dict(department='인사팀',person='김가상',start='2026-11-16',end='2026-11-22',
                      performance='공개 서식을 확인하고 문서 생성 흐름을 검증했습니다.',plan='담당자 의견을 반영하여 업무 계획을 보완합니다.',risks='실제 임직원 자료 미사용',help='서식 적용 범위 확인 요청'),
        'travel':dict(grade='사원',person='김가상',purpose='업무 협의',start='2026-11-23',end='2026-11-24',destination='서울',transfer='철도',cost='10000'),
        'attendance':dict(department='인사팀',grade='사원',person='김가상',kind='연가',start='2026-11-23T09:00',end='2026-11-23T18:00',duration='1일',reason='',contact='내선 0000'),
        'duty':{field['key']:('2026-11-22' if field['type']=='date' else '일직' if field['key']=='duty_type' else '09:00' if field['type']=='time' else '가상 기록') for field in TEMPLATES['duty']['fields']},
    }
    samples['duty'].update(person='김가상',grade='사원',department='인사팀',patrol_note='순찰 결과 이상 없음',contact_org='시연기관',anomaly='이상 없음')
    records=[]
    for key,values in samples.items():
        values=validate_fields(key,values,complete=True)
        document=dict(template_id=key,title=TEMPLATES[key]['title']+' · 가상 직원 검증',id='synthetic-'+key,
                      source=source(key),fields=values,status='draft',created_at='2026-11-22T12:00:00+09:00',
                      reviewers=['lead','hr'],approvals=[],attachments=[],submitted_versions=[])
        records.append(save(target,key,render(document),list(values.values())))
    records.append(save(target,'hr-certificate',certificate(['소득금액 증명 · 시연','가상 직원 김가상','대상 연도: 2025년',
                        '총 소득금액: 38,400,000원','실제 회사 발급 증명서가 아닙니다.']),['김가상','38,400,000원']))
    (OUT/'generated-pdf-verification.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(records,ensure_ascii=False,indent=2))


def save(target,key,blob,values):
    (target/(key+'.pdf')).write_bytes(blob)
    reader=PdfReader(io.BytesIO(blob));text=''.join(''.join((p.extract_text() or '').split()) for p in reader.pages)
    assert all(''.join(value.split()) in text for value in values if value),key
    images=[];fonts=set()
    for index,page in enumerate(reader.pages):
        png=target/f'{key}-{index+1}.png';png.write_bytes(render_page_png(blob,index,long_edge=1300));images.append(png.name)
        for ref in page['/Resources'].get('/Font',{}).values():
            fonts.add(str(ref.get_object().get('/BaseFont','')))
    return dict(template=key,pages=len(reader.pages),bytes=len(blob),all_input_values_found=True,fonts=sorted(fonts),images=images)


if __name__=='__main__':main()
