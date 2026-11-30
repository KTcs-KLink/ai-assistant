"""Recheck every held HR unit against original binary records and source ranges.

The explicit release list records Codex's source reading, not human approval.
Nested tables, broken boundaries and incomplete text keep their holds.
"""
from collections import Counter
import hashlib,json,re,struct,sys,unicodedata,zlib
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1];WORKSPACE=ROOT.parent
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts'))
from server import hr_source_scope as scope
from server.hr_preflight import PRIVATE
from audit_hr_source_expansion import mapping_errors
OUT=WORKSPACE/'outputs/klink_hr_review_expansion_20261119'
PREVIOUS=WORKSPACE/'outputs/klink_hr_domain_connection_20261119/data'
PDF_RELEASE_INDICES={0,1,2,3,4,5,6,7,8,139,140,152,153,154,199,201,202,203,205,207}

def read(p):return json.loads(p.read_text(encoding='utf-8'))
def rows(p):
    with p.open(encoding='utf-8') as f:
        for line in f:
            if line.strip():yield json.loads(line)
def write(p,value):p.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def compact(t):return re.sub(r'\s','',t)
def normalize(t):
    t=unicodedata.normalize('NFC',t).replace('\r\n','\n').replace('\r','\n')
    t=t.translate({**{ord(c):' ' for c in '\u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u202f\u205f\u3000'},**{ord(c):None for c in '\u200b\u2060\ufeff'},**{ord(c):'\n' for c in '\u0085\u2028\u2029'}})
    return re.sub(r'[ \t]+(?=\n|$)','',re.sub('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]','',t))
def para_text(data):
    out=bytearray();offset=0
    while offset+2<=len(data):
        code=struct.unpack_from('<H',data,offset)[0]
        if 1<=code<=23 and code not in (10,13):
            if code==9:out.extend(' '.encode('utf-16le'))
            offset+=16
        else:
            if code>=32:out.extend(data[offset:offset+2])
            elif code in (10,13):out.extend('\n'.encode('utf-16le'))
            elif code in (30,31):out.extend(' '.encode('utf-16le'))
            offset+=2
    return out.decode('utf-16le',errors='replace').strip()
def hwp_records(path):
    # Read-only use of the original parser dependency; no project code is imported.
    sys.path.insert(0,str(path.parents[3]/'work/python_packages'))
    import olefile
    records={}
    with olefile.OleFileIO(path) as ole:
        flags=struct.unpack_from('<I',ole.openstream('FileHeader').read(),36)[0]
        if flags&(2|4|16):raise ValueError('Protected HWP')
        for stream in ole.listdir():
            if len(stream)!=2 or stream[0]!='BodyText' or not stream[1].startswith('Section'):continue
            body=ole.openstream(stream).read()
            if flags&1:body=zlib.decompress(body,-15)
            offset=0
            while offset+4<=len(body):
                start=offset;header=struct.unpack_from('<I',body,offset)[0];offset+=4
                tag=header&1023;level=(header>>10)&1023;size=header>>20
                if size==4095:size=struct.unpack_from('<I',body,offset)[0];offset+=4
                if offset+size>len(body):raise ValueError('Malformed HWP record')
                if tag==67:records[('/'.join(stream),start)]=(normalize(para_text(body[offset:offset+size])),level)
                offset+=size
    return records

def scope_guard(row):
    if row['unit_id']=='K-170-A01' or row['unit_id']=='K-082-A01' or '> 제2장 임원연봉' in row['heading_path']:return 'executive'
    if row['unit_id']=='K-167-A01':return 'audit_staff'
    if row['unit_id']=='K-132-A01':return 'grade5'
    if row['unit_id']=='K-161-A01' and '> 제4절 경비운영' in row['heading_path']:return 'security_police'
    if row['unit_id']=='K-004-A01':return 'discipline_request'
    if row['unit_id']=='K-011-A01':return 'volunteer'
    if row['unit_id']=='K-085-A01':return 'safety_staff'
    return 'general_hr'

def main():
    import pymupdf
    OUT.mkdir(exist_ok=True)
    old_catalog=list(rows(PREVIOUS/'connection-catalog.jsonl'))
    held_ids={r['id'] for r in old_catalog if r['status']=='review_only'}
    cohort=[r for r in rows(scope.INPUTS['reviewed_units']) if r['id'] in held_ids]
    assert len(cohort)==len(held_ids)==256 and all(not PRIVATE.search(r['text']) for r in cohort)
    docs={r['unit_id']:r for r in rows(scope.INPUTS['normalized_documents'])}
    parents={r['parent_id']:r for r in rows(scope.INPUTS['parents']) if r['parent_id'] in {s['parent_id'] for s in cohort}}
    blocks={u:[] for u in {r['unit_id'] for r in cohort}}
    with (scope.NORMALIZED_ROOT/'data/block_map.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            b=json.loads(line)
            if b['unit_id'] in blocks:blocks[b['unit_id']].append(b)
    documents={};native={};normalized={};pdfs={}
    for uid in blocks:
        doc=docs[uid];path=Path(doc['original_local_path']);norm_path=scope.NORMALIZED/f'{uid}.txt'
        assert scope.file_sha(path)==doc['unit_file_sha256'] and scope.file_sha(norm_path)==doc['normalized_text_sha256']
        normalized[uid]=norm_path.read_text(encoding='utf-8')
        if doc['format']=='hwp':native[uid]=hwp_records(path)
        else:pdfs[uid]=pymupdf.open(path)
        documents[uid]=dict(original_sha256=doc['unit_file_sha256'],normalized_sha256=doc['normalized_text_sha256'],format=doc['format'])
    records=[]
    for index,row in enumerate(cohort):
        uid=row['unit_id'];text=row['text'];flags=set(row['quality_flags']);reasons=[]
        errors=mapping_errors(row,parents.get(row['parent_id']),normalized[uid])
        ranges=[p['source_normalized_range'] for p in row['source_parts']]
        selected=[b for b in blocks[uid] if any(b['normalized_start']<end and b['normalized_end']>start for start,end in ranges)]
        native_checks=[]
        for b in selected:
            source=normalized[uid][b['normalized_start']:b['normalized_end']]
            if docs[uid]['format']=='hwp':
                actual,level=native[uid].get((b['section'],b['record_offset']),('',-1))
                ok=actual==source and level==b['record_level']
                native_checks.append(dict(block_id=b['block_id'],passed=ok,record_offset=b['record_offset'],record_level=level))
            else:
                m=re.search(r'p\.(\d+).*bbox=(\[[^\]]+\])',b['source_location'])
                if not m:native_checks.append(dict(block_id=b['block_id'],passed=False));continue
                page=int(m[1]);rect=pymupdf.Rect(json.loads(m[2]));rect=rect+(-2,-2,2,2)
                direct=pdfs[uid][page-1].get_textbox(rect)
                expected_chars=Counter(compact(source));actual_chars=Counter(compact(normalize(direct)))
                ok=not (expected_chars-actual_chars)
                native_checks.append(dict(block_id=b['block_id'],passed=ok,page=page,bbox=json.loads(m[2]),method='NATIVE_PDF_REGION_CHARACTER_COVERAGE_NOT_READING_ORDER_APPROVAL'))
        if errors:reasons.append('SOURCE_RANGE_MAPPING_FAILED')
        if not selected:reasons.append('ORIGINAL_BLOCK_UNMAPPED')
        if native_checks and not all(c['passed'] for c in native_checks):reasons.append('NATIVE_SOURCE_RECHECK_REQUIRED')
        if row['kind']!='ARTICLE':reasons.append('ARTICLE_OR_FORM_BOUNDARY_UNRESOLVED')
        if flags&{'ARTICLE_UNDER_APPENDIX_REVIEW','PRIVATE_USE_GLYPHS_UNMAPPED','NONCONTIGUOUS_SOURCE_RANGES','ORIGINAL_LAYOUT_LOCATION_UNVERIFIED'}:reasons.append('APPENDIX_GLYPH_OR_DISCONTIGUOUS_RANGE')
        if not re.match(r'^제\s*\d+\s*조(?:의\s*\d+)?\s*[（(][^\n]*[)）]',text):reasons.append('ARTICLE_TITLE_INCOMPLETE')
        marks=[ord(c)-9311 for c in re.findall(r'(?m)^\s*([①-⑳])',text)]
        if marks and marks!=list(range(1,len(marks)+1)):reasons.append('PARAGRAPH_ORDER_INCOMPLETE')
        if len(text)<30:reasons.append('ARTICLE_BODY_MISSING')
        if any(b.get('record_level',1)>1 for b in selected):reasons.append('NESTED_TABLE_READING_ORDER_UNRESOLVED')
        if docs[uid]['format']=='pdf' and index not in PDF_RELEASE_INDICES:reasons.append('PDF_TEXT_ORDER_OR_COMPLETENESS_NOT_CONFIRMED')
        if index==192:reasons.append('MIXED_TECHNICAL_ENFORCEMENT_NOT_HR_ANSWER_SCOPE')
        # Duty terminology is needed to explain attendance rules. The original
        # classifier excluded definitions; this explicit source reading corrects
        # only that one HR-adjacent false negative, not arbitrary NON_HR units.
        if row['decision']=='NON_HR' and row['id']!='HF-6c59cff262bbf9907bc4b8be2b24':reasons.append('NON_HR_SCOPE_NOT_RELEASED')
        actual=re.match(r'^제\s*(\d+)\s*조(?:의\s*(\d+))?',text)
        declared=re.match(r'^제\s*(\d+)\s*조(?:의\s*(\d+))?',row['heading_path'].rsplit(' > ',1)[-1])
        if not actual or not declared or actual.groups()!=declared.groups():reasons.append('ARTICLE_HEADING_MISMATCH')
        reasons=sorted(set(reasons))
        records.append(dict(id=row['id'],index=index,unit_id=uid,section=row['heading_path'],text_sha256=row['text_sha256'],
            source_file_sha256=row['source_file_sha256'],version=row['file_version_key'],prior_decision=row['decision'],
            prior_flags=row['quality_flags'],status='hold' if reasons else 'release',reasons=reasons,
            scope_guard=scope_guard(row),mapping_errors=errors,native_checks=native_checks,
            codex_source_content_review=not reasons,independent_human_approval=False,
            review_note='Exact source ranges and native body records verified. Plain article content and scope read by Codex; inherited parent flags are retained in this record.' if not reasons else 'Original source and structural checks recorded; answer eligibility remains withheld.'))
    for pdf in pdfs.values():pdf.close()
    write(OUT/'review-audit.json',dict(schema='hr-held-source-native-review-v1',cohort=256,documents=documents,records=records,
        source_block_map_sha256=scope.file_sha(scope.NORMALIZED_ROOT/'data/block_map.jsonl'),
        protected_inputs={str(p.relative_to(WORKSPACE)):scope.file_sha(p) for p in [PREVIOUS/'manifest.json',PREVIOUS/'active-sources.jsonl',PREVIOUS/'connection-catalog.jsonl',scope.INPUTS['reviewed_units'],scope.INPUTS['parents'],scope.INPUTS['normalized_documents']]},
        code_checks_are_not_semantic_or_human_approval=True))
    print(json.dumps(dict(cohort=len(records),released=sum(r['status']=='release' for r in records),held=sum(r['status']=='hold' for r in records),
        release_indices=[r['index'] for r in records if r['status']=='release'],native_failures=[r['index'] for r in records if 'NATIVE_SOURCE_RECHECK_REQUIRED' in r['reasons']]),ensure_ascii=False))

if __name__=='__main__':main()
