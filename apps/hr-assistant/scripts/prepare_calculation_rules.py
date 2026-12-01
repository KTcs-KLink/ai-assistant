"""Build bounded calculation evidence from existing chunks and checked PDF cells.

Run with the bundled PDF Python runtime. Does not change RAG eligibility, source
files, vectors or any database. Native layout was visually checked on 2026-11-15.
"""
from pathlib import Path
import hashlib
import json
import re
import pdfplumber

ROOT=Path(__file__).resolve().parents[1]
WORKSPACE=ROOT.parent
PACKAGE=WORKSPACE/'outputs/klink_hr_unified_20261110/data-v3'
CORPUS=WORKSPACE/'outputs/kepco_hr_full_20261102/data/reviewed_units.jsonl'
DESTINATION=ROOT/'server/data/hr-calculation-rules-20261115.json'

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def rows(path):return [json.loads(l) for l in path.read_text(encoding='utf-8').splitlines() if l.strip()]
def compact(text):return re.sub(r'\s+','',text)

def fragment(source,quote):
    after=None
    if isinstance(quote,tuple):quote,after=quote
    positions=[i for i,c in enumerate(source['text']) if not c.isspace()]
    text=compact(source['text']); target=compact(quote)
    search_from=text.index(compact(after))+len(compact(after)) if after else 0
    start=text.find(target,search_from)
    if start<0 or (not after and text.find(target,start+1)>=0):raise ValueError((source['id'],quote,'missing or ambiguous source fragment'))
    a,b=positions[start],positions[start+len(target)-1]+1
    return dict(start=a,end=b,quote=source['text'][a:b])

def main():
    originals={r['id']:r for r in rows(CORPUS)}
    active={r['id']:r for r in rows(PACKAGE/'runtime-source-units.jsonl')}
    allowed={r['id'] for r in rows(PACKAGE/'allowed-sources.jsonl')}
    original_map={r['unit_id']:r for r in json.loads((PACKAGE/'original_source_map.json').read_text(encoding='utf-8'))['files']}
    result=[]
    def make(key,title,section,origins,text,kind='ACTIVE_HR_CHUNK',native=None):
        refs=[]
        for source,quotes in origins:
            uid=source.get('unit_id') or next(uid for uid,r in original_map.items() if r['sha256']==source['source_file_sha256'])
            refs.append(dict(chunk_id=source['id'],unit_id=uid,text_sha256=source['text_sha256'],source_file_sha256=source['source_file_sha256'],
                file_version_key=source['file_version_key'],fragments=[fragment(source,q) for q in quotes]))
        doc=original_map[refs[0]['unit_id']]
        assert sha(PACKAGE/doc['snapshot_relative_path'])==doc['sha256']
        result.append(dict(id=key,title=title,section=section,origin_type=kind,origin_refs=refs,text=text,
            text_sha256=hashlib.sha256(text.encode()).hexdigest(),native=native,
            snapshot_relative_path=doc['snapshot_relative_path'],source_file_sha256=doc['sha256'],
            review_status='CODE_AND_NATIVE_LAYOUT_CHECKED' if native else 'EXISTING_ACTIVE_SOURCE_REVIEW',
            general_rag_eligibility_changed=False,human_approved=False,ktcs_applicable=False))
    for key,source_id in [('annual','HF-bb7439fc6232cea5cbec60e0df1f'),('standard_hours','HF-fa7ea03a64dce296927acc65deac'),
        ('rounding','HF-ecd90f3c0d120844b4aced94dc7f'),('wage_scope','HF-86675726db904ac026b224645767'),('annual_example','HF-95e19321e3bfcf0e64faf6cc3454')]:
        assert source_id in allowed
        source=active[source_id]
        make(key,source['document_title'],source['heading_path'],[(source,[source['text']])],source['text'])
    table_source=originals['HF-3d159488797fb36b4c8d3bd0058c']
    with pdfplumber.open(PACKAGE/'original-snapshot/K-146-A01.pdf') as pdf:
        table=next(t for t in pdf.pages[7].find_tables() if '209' in str(t.extract()))
        cells=table.extract()
        assert len(cells)==5 and len(cells[0])==2
        quotes=[cell for row in cells[1:] for cell in row]
        make('allowance_table','연봉 및 복리후생관리규정','별표4 법정수당 지급액 · 원본 PDF 8쪽',[(table_source,quotes)],
            '\n'.join(' | '.join(row) for row in cells),'CALCULATION_ONLY_LAYOUT_REVIEW',
            dict(method='PDF_NATIVE_GRID_CELLS',page=8,bbox=list(table.bbox),rows=cells,visually_checked_at='2026-11-15',
                visual_evidence='output/playwright/hr-chunk-calculations-20261115/allowance-source-p8.png'))
    with pdfplumber.open(PACKAGE/'original-snapshot/K-160-A01.pdf') as pdf:
        page=pdf.pages[2]
        bbox=(40,525,290,588);text=page.crop(bbox).extract_text()
        first=originals['HF-daf52c7b6accdbaae536ad0b8c60'];second=originals['HF-d8afa0aba63003e7d7e850fa8ef3']
        make('weekly_limit','연봉 및 복리후생관리규정 시행세칙','제12조 연장·휴일근무수당 · 원본 PDF 3쪽',
            [(first,[text.splitlines()[0]]),(second,text.splitlines()[1:])],text,'CALCULATION_ONLY_LAYOUT_REVIEW',
            dict(method='PDF_NATIVE_COLUMN_CROP',page=3,bbox=list(bbox),visually_checked_at='2026-11-15'))
        bbox=(300,190,550,223);text=page.crop(bbox).extract_text()
        make('night_window','연봉 및 복리후생관리규정 시행세칙','제13조 야간근무수당 · 원본 PDF 3쪽',
            [(originals['HF-e4770c31dd9a22ac117d3c5c0868'],text.splitlines())],text,'CALCULATION_ONLY_LAYOUT_REVIEW',
            dict(method='PDF_NATIVE_COLUMN_CROP',page=3,bbox=list(bbox),visually_checked_at='2026-11-15'))
        bbox=(300,223,550,328);text=page.crop(bbox).extract_text()
        quotes=[]
        for line in text.splitlines():
            if '부여된 휴가' in line:
                left,right=line.split('부여된 휴가');quotes.extend([left,'부여된 휴가'+right])
            elif line=='2026.1.5.>':quotes.append((line,'2017.12.19,'))
            else:quotes.append(line)
        make('cash_conditions','연봉 및 복리후생관리규정 시행세칙','제14조 휴가보상금 · 원본 PDF 3쪽',
            [(originals['HF-06efef91d9b6ac1e02b8281b5a41'],quotes)],text,'CALCULATION_ONLY_LAYOUT_REVIEW',
            dict(method='PDF_NATIVE_COLUMN_CROP',page=3,bbox=list(bbox),visually_checked_at='2026-11-15'))
    inputs={str(p.relative_to(WORKSPACE)).replace('\\','/'):sha(p) for p in [CORPUS,PACKAGE/'manifest.json',PACKAGE/'runtime-source-units.jsonl',PACKAGE/'allowed-sources.jsonl']}
    data=dict(schema='klink-calculation-source-bindings-v1',version='kepco-chunk-calculation-20261115-v1',company='KEPCO',
        application_scope='CALCULATION_REFERENCE_ONLY',source_currentness_verified=False,ktcs_applicable=False,human_approved=False,
        supabase_ingestion='HOLD',new_model_calls=0,new_embeddings=0,inputs=inputs,sources=result,
        limitations=['통상 근로 기준의 참고 계산이며 회사 지급 확정이 아니다.','원문·버전·허용 상태가 달라지면 계산을 중단하고 재검토한다.',
            '표의 행·열과 분리된 조문은 원본 PDF를 대조한 계산 전용 연결이다. 일반 RAG의 허용 범위는 변경하지 않는다.'])
    DESTINATION.parent.mkdir(exist_ok=True)
    DESTINATION.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(sources=len(result),bundle_sha256=sha(DESTINATION),destination=str(DESTINATION)),ensure_ascii=False))

if __name__=='__main__':main()
